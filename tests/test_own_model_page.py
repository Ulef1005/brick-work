"""#1865 part A: the routes of a set's own models and what the set page shows of them."""
import html as html_lib
import io
import re
import zipfile

import pytest

from brickwork.core import collection, io_file, own_models
from brickwork.core.transaction import transaction
from brickwork.web import model_views
from tests.api2 import app4, call, coll, pair, v2, world  # noqa: F401
from tests.test_api2_reads import full  # noqa: F401
from tests.test_own_model_view import (  # noqa: F401
    AS, CASTLE, HEADING_ID, NUMBER, _add, _convert, _model, _place, _seed, real, web,
)

ADD = 'Add a model from a file'
MY_FILE = '<span class="bm-flag">My file</span>'
PREPARING = 'The 3D model is being prepared.'
FAILED = 'The 3D model could not be converted'
NO_STEPS = 'This file has no building steps.'
ANCHOR = '#bm-others-title'
OTHER = _model(_place(0), _place(200))


@pytest.fixture
def env(real, web, monkeypatch):  # noqa: F811
    monkeypatch.setattr(model_views, '_start_worker', lambda: None)      # no background conversion under the test
    result = {**real, **web}
    result['token'] = re.search(r'data-csrf="([^"]*)"', _page(result)).group(1)
    return result


def _page(env, query=''):
    response = env['client'].get(f'/collection/item/{env["set_id"]}{query}')
    assert response.status_code == 200
    return response.get_data(as_text=True)


def _section(html):
    return re.search(r'<section class="bm-others.*?</section>', html, re.DOTALL).group(0)


def _post(env, tail, *, content=None, file_name='castle.ldr', item_id=None, token=True, **fields):
    data = dict(fields)
    if token:
        data['csrf_token'] = env['token']
    if content is not None:
        data['file'] = (io.BytesIO(content), file_name)
    return env['client'].post(f'/collection/item/{item_id or env["set_id"]}/models{tail}', data=data, content_type='multipart/form-data')


def _rows(env):
    return [dict(row) for row in env['db'].execute("SELECT * FROM set_model WHERE origin='own' ORDER BY id")]


def _state(env):
    folder = env['root'] / own_models.FOLDER
    files = {path.name: path.read_bytes() for path in folder.rglob('*')} if folder.is_dir() else {}
    return list(env['db'].iterdump()), files


def _removed(env, model_id, **fields):
    response = _post(env, f'/{model_id}/remove', **fields)
    assert response.status_code == 200, response.get_data(as_text=True)
    url = response.json['url']
    assert url.endswith(ANCHOR)
    return url, int(re.search(r'removed=(\d+)', url).group(1))


def _locked_io():
    """A .io archive whose one entry is marked as encrypted."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('model.ldr', CASTLE)
    data = bytearray(buffer.getvalue())
    data[data.index(b'PK\x03\x04') + 6] |= 1
    data[data.index(b'PK\x01\x02') + 8] |= 1
    return bytes(data)


# ---------- the routes ----------

def test_read_tells_what_the_file_holds_and_stores_nothing(env):
    _add(env)
    before = _state(env)
    response = _post(env, '/read', content=OTHER)
    assert response.status_code == 200, response.get_data(as_text=True)
    assert set(response.json) == {'name', 'builder', 'licence', 'pieces', 'matched', 'steps'}
    assert response.json['name']
    assert response.json['pieces'] == 2 and response.json['matched'] <= 2
    assert _state(env) == before


@pytest.mark.parametrize('tail', ['/read', ''])
@pytest.mark.parametrize('content, file_name, sentence', [
    (CASTLE, 'castle.txt', own_models.NOT_A_MODEL),
    (b'0' * (own_models.MAX_UPLOAD_BYTES + 1), 'castle.ldr', own_models.TOO_LARGE),
    (b'0 Nothing\n', 'castle.ldr', own_models.NO_PARTS),
])
def test_a_refused_file_says_why(env, tail, content, file_name, sentence):
    before = _state(env)
    response = _post(env, tail, content=content, file_name=file_name)
    assert response.status_code == 400
    assert response.json == {'error': sentence}
    assert _state(env) == before


@pytest.mark.parametrize('tail', ['/read', ''])
def test_a_locked_file_says_why(env, tail):
    content = _locked_io()
    with pytest.raises(ValueError) as refused:
        io_file.model_text(content)
    response = _post(env, tail, content=content, file_name='castle.io')
    assert response.status_code == 400
    assert response.json == {'error': str(refused.value)}


@pytest.mark.parametrize('tail', ['/read', ''])
def test_a_file_already_on_the_set_says_so(env, tail):
    _add(env)
    title = _rows(env)[0]['title']
    response = _post(env, tail, content=CASTLE)
    assert response.status_code == 400
    assert response.json == {'error': f'This file is already on this set as "{title}". Nothing was added.'}


def test_add_edit_remove_and_undo(env):
    response = _post(env, '', content=CASTLE, name='Keep', builder='Anna', licence='CC BY 4.0', link='https://example.test/x', copy='7')
    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.json['url'].endswith(ANCHOR) and 'copy=7' in response.json['url']
    [row] = _rows(env)
    model_id = row['id']
    assert (row['title'], row['author'], row['licence'], row['link'], row['state']) == ('Keep', 'Anna', 'CC BY 4.0', 'https://example.test/x', 'pending')

    response = _post(env, f'/{model_id}/edit', name='Tower', builder='', licence='', link='')
    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.json['url'].endswith(ANCHOR)
    assert (_rows(env)[0]['title'], _rows(env)[0]['author']) == ('Tower', None)

    url, event_id = _removed(env, model_id)
    assert _rows(env)[0]['removed_at'] is not None
    page = _page(env, '?' + url.split('?', 1)[1].split('#')[0])
    assert 'role="status"' in _section(page)
    assert 'Tower was removed.' in page and '>Undo</button>' in page

    response = _post(env, '/undo', event_id=str(event_id), copy='7')
    assert response.status_code == 302
    assert response.headers['Location'].endswith(ANCHOR) and 'copy=7' in response.headers['Location']
    assert _rows(env)[0]['removed_at'] is None
    assert 'was removed.' not in _page(env, f'?removed={event_id}')


@pytest.mark.parametrize('value', ['', 'x', '999999', '9' * 30, '-1'])
def test_an_unknown_removed_parameter_shows_nothing(env, value):
    _add(env)
    assert 'was removed.' not in _page(env, f'?removed={value}')


def test_undo_of_another_set_or_another_kind_is_404(env):
    model_id, _ = _add(env)
    _url, event_id = _removed(env, model_id)
    assert _post(env, '/undo', event_id=str(event_id), item_id=env['set_id'] + 100000).status_code == 404
    db = env['db']
    with transaction(db), own_models._audit_as(**AS):
        other = collection.receipt(db, [('set_model', [], collection.snapshot(db, 'set_model', [model_id]))], 'add', entity=f'item:{env["set_id"]}')
    assert _post(env, '/undo', event_id=str(other)).status_code == 404
    assert _post(env, '/undo', event_id='999999').status_code == 404
    assert _rows(env)[0]['removed_at'] is not None


@pytest.mark.parametrize('action', ['edit', 'remove'])
def test_a_model_of_another_set_is_404(env, action):
    model_id, _ = _add(env)
    before = _rows(env)
    assert _post(env, f'/{model_id}/{action}', item_id=env['set_id'] + 100000, name='x').status_code == 404
    assert _rows(env) == before


TAILS = ['/read', '', '/{id}/edit', '/{id}/remove', '/undo']


@pytest.mark.parametrize('tail', TAILS)
def test_every_route_needs_the_form_token(env, tail):
    model_id, event_id = _add(env)
    before = _state(env)
    response = _post(env, tail.format(id=model_id), content=OTHER, token=False, name='x', event_id=str(event_id))
    assert response.status_code in (400, 403)
    assert _state(env) == before


@pytest.mark.parametrize('tail', TAILS)
def test_a_read_only_installation_refuses_every_route(env, tail, monkeypatch):
    model_id, event_id = _add(env)
    monkeypatch.setattr(model_views, '_is_read_only', lambda: True)
    before = _state(env)
    response = _post(env, tail.format(id=model_id), content=OTHER, name='x', event_id=str(event_id))
    assert response.status_code == 403
    assert _state(env) == before


# ---------- the set page ----------

def test_a_read_only_page_has_no_button_and_no_edit(env, monkeypatch):
    monkeypatch.setattr(model_views, '_is_read_only', lambda: True)
    assert HEADING_ID not in _page(env)                  # an empty list shows no section
    model_id, _ = _add(env)
    page = _page(env)
    assert page.count(HEADING_ID) == 1
    assert PREPARING in page and MY_FILE in page
    assert ADD not in page and 'data-bm-own-edit' not in page
    removed = own_models.remove(env['db'], env['set_id'], model_id, **AS)
    assert 'was removed.' not in _page(env, f'?removed={removed}')


@pytest.mark.parametrize('with_copy', [False, True])
@pytest.mark.parametrize('repository', [None, 'ready', 'pending', 'none'])
def test_the_section_shows_once_with_its_button(env, with_copy, repository):
    if repository:
        _seed(env, repository)                           # None: a set that was never looked up
    if with_copy:
        env['coll'].add_copy(NUMBER, condition='used')
    page = _page(env)
    assert page.count(HEADING_ID) == 1
    assert page.count('data-bm-own-add') == 1
    section = _section(page)
    assert ADD in section
    assert 'bw-fold-key' not in section                  # no count for an empty list
    if with_copy:
        assert section.index('id="bw-box-other-models"') < section.index(ADD)


@pytest.mark.parametrize('state, line', [('pending', PREPARING), ('failed', FAILED)])
def test_an_own_model_that_is_not_ready_is_listed(env, state, line):
    model_id, _ = _add(env)
    env['db'].execute('UPDATE set_model SET state=? WHERE id=?', (state, model_id))
    env['db'].commit()
    section = _section(_page(env))
    assert line in section and MY_FILE in section
    assert f'model={model_id}' not in section
    title = _rows(env)[0]['title']
    assert f'aria-label="Edit {title}"' in section
    assert 'bm-own-btn' in section and '>Edit</button>' in section


@pytest.mark.parametrize('content, noted', [(CASTLE, True), (_model(_place(0), '0 STEP', _place(100, -24), '0 STEP'), False)])
def test_the_note_of_a_file_without_steps(env, content, noted):
    model_id, _ = _add(env, content)
    _convert(env, model_id)
    section = _section(_page(env))
    assert f'model={model_id}' in section and MY_FILE in section
    assert (NO_STEPS in section) is noted
    assert not re.search(r'<a class="bm-section-row"[^>]*>(?:(?!</a>).)*<button', section, re.DOTALL)


def test_hostile_names_are_escaped(env):
    name = '<script>alert("x")</script>\''
    model_id, _ = _add(env, name=name, builder='"><b>', licence="' onx='1")
    page = _page(env)
    assert '<script>alert' not in page and '"><b>' not in page
    assert html_lib.unescape(re.search(r'data-name="([^"]*)"', page).group(1)) == name
    assert html_lib.unescape(re.search(r'data-builder="([^"]*)"', page).group(1)) == '"><b>'
    assert html_lib.unescape(re.search(r'data-licence="([^"]*)"', page).group(1)) == "' onx='1"
    _url, event_id = _removed(env, model_id)
    page = _page(env, f'?removed={event_id}')
    assert 'was removed.' in page and '<script>alert' not in page


def test_a_set_that_was_never_looked_up_has_the_hero_of_the_wish_page(env):
    page = _page(env)
    assert 'bm-hero' in page and 'bm-split' in page
    assert page.index('class="bc-detail-main"') < page.index(HEADING_ID)


def test_the_sheet_without_the_parts_library(env, monkeypatch):
    assert 'id="bw-own-file"' in _page(env)
    setup = {'missing': ['library'], 'can_start': True, 'running': False, 'step': None, 'failed': False, 'failed_step': None,
             'sizes': [], 'read_only': False, 'fetching_off': False}
    monkeypatch.setattr(model_views, 'setup3d_state', lambda _paths: setup)
    page = _page(env)
    sheet = re.search(r'<dialog id="bw-own-add".*?</dialog>', page, re.DOTALL).group(0)
    assert 'the LDraw parts library is not on this server' in sheet and 'Set up 3D models' in sheet
    assert 'After that you can add your file.' in sheet
    assert 'id="bw-own-file"' not in sheet and 'No file chosen' not in sheet
    assert re.search(r'<button type="submit" id="bw-own-add-submit"[^>]* disabled>Add model', sheet)


def test_a_blocked_undo_is_a_page_and_another_field_is_404(env):
    model_id, added = _add(env)
    assert _post(env, '/undo', event_id=str(added)).status_code == 404      # only a removal is undone here
    _url, first = _removed(env, model_id)
    own_models.restore(env['db'], env['set_id'], model_id, **AS)
    own_models.change(env['db'], env['set_id'], model_id, name='Later', **AS)
    own_models.remove(env['db'], env['set_id'], model_id, **AS)
    response = _post(env, '/undo', event_id=str(first))
    assert response.status_code == 400 and response.mimetype == 'text/html'


def test_a_cancelled_conversion_offers_convert_again(env, monkeypatch):
    model_id, _ = _add(env)
    monkeypatch.setattr(model_views, '_cancelled_converts', lambda _db: {model_id})
    section = _section(_page(env))
    assert 'Converting this 3D model was cancelled.' in section and PREPARING not in section
    form = re.search(r'<form method="post" action="([^"]*)">(?:(?!</form>).)*>Convert again</button>', section, re.DOTALL)
    assert form.group(1).endswith(f'/collection/item/{env["set_id"]}/3d/convert-again')
    assert 'name="csrf_token"' in form.group(0)
    assert 'could not be queued' not in section
    assert 'The 3D model could not be queued · try again' in _section(_page(env, '?convert_failed=1'))
    monkeypatch.setattr(model_views, '_is_read_only', lambda: True)
    assert '>Convert again</button>' not in _section(_page(env))


def test_the_sheets_carry_the_approved_words_and_their_files(env):
    env['coll'].add_copy(NUMBER, condition='used')
    page = html_lib.unescape(_page(env))
    assert 'bw-own-model.js' in page and 'bw-own-model.css' in page and 'bw-model3d.css' in page
    for words in (
        'Another model you can build from this set. Brick Work shows it in 3D with its building steps and compares its parts with your copy.',
        'Choose file', 'No file chosen', 'LDraw (.ldr, .mpd) or BrickLink Studio (.io), up to 5 MB.', 'The file stays on your own server.', 'Change',
        'Pieces', 'Building steps', 'Matched', 'The comparison with your copy follows when the 3D model is ready.', 'Name', 'Builder (optional)',
        'Licence (optional)', 'Link to where you found it (optional)', 'From the file.', 'Cancel', 'Add model', 'Edit model', 'Save', 'Remove model',
    ):
        assert f'>{words}<' in page, words
    assert f'data-not-a-model="{own_models.NOT_A_MODEL}"' in page and f'data-too-large="{own_models.TOO_LARGE}"' in page
