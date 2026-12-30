"""#1874: the server part of the Add screens of a custom set."""
import html as html_lib
import io
import json
from pathlib import Path
import re

from PIL import Image
import pytest

from brickwork import limits
from brickwork.core import custom_items, errors
from brickwork.core.media import media_root
from brickwork.web import custom_set_views
from tests.api2 import app4, call, coll, pair, v2, world  # noqa: F401
from tests.model3d_helpers import _require_temp_media_root
from tests.test_own_model_view import web  # noqa: F401

AS = {'via': 'app', 'actor': None}
PAGE = '/manage/add/custom'
PDF = b'%PDF-1.4\n% synthetic booklet\n%%EOF\n'
HEADER = 'part_num,minifig_num,color_id,quantity,Is Spare'
# matched, two to confirm (linked numbers), not matched
CSV = '\n'.join((HEADER, '3001,,4,2,False', '2456x,,4,3,False', 'old77,,4,1,False', 'no-such,,4,5,False', '')).encode()
WAY_IN = ('Not in the catalogue? Add a custom set', 'A MOC, your own design or a published one, with its parts list')


def _png():
    buffer = io.BytesIO()
    Image.new('RGB', (40, 30), 'red').save(buffer, 'PNG')
    return buffer.getvalue()


@pytest.fixture
def env(web, coll, monkeypatch):  # noqa: F811
    started = []
    monkeypatch.setattr(custom_set_views, '_start_worker', lambda: started.append(True))
    coll.link(coll.item('parts', '3001'), '2456x')
    coll.link(coll.item('parts', '3023'), 'old77')
    result = {**web, 'started': started, 'root': Path(media_root(coll.db))}
    _require_temp_media_root(result['root'])
    page = result['client'].get(PAGE).get_data(as_text=True)
    result['token'] = re.search(r'data-csrf="([^"]*)"', page).group(1)
    result['key'] = re.search(r'data-request="([^"]*)"', page).group(1)
    return result


def _post(env, tail='', *, token=None, headers=None, files=None, **fields):
    data = dict(fields, csrf_token=env['token'] if token is None else token)
    for name, (content, file_name) in (files or {}).items():
        data[name] = (io.BytesIO(content), file_name)
    return env['client'].post(PAGE + tail, data=data, headers=headers, content_type='multipart/form-data')


def _add(env, *, files=None, **fields):
    data = dict(request=env['key'], name='Dock', number='MOC-200', own_design='', designer='', link='', licence='')
    return _post(env, files=files, **{**data, **fields})


def _ok(response):
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.json


def _item_id(answer):
    return int(re.search(r'/(\d+)$', answer['url']).group(1))


def _state(env):
    folder = env['root'] / 'data'
    files = {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob('*') if path.is_file()}
    return list(env['db'].iterdump()), files


def _rows(env, sql, *params):
    return [dict(row) for row in env['db'].execute(sql, params)]


def _created(env):
    return _rows(env, "SELECT * FROM event WHERE entity_kind='custom_set' AND field='create' ORDER BY id")


def _text(markup):
    return ' '.join(html_lib.unescape(re.sub(r'<[^>]+>', ' ', markup)).split())


# ---------- the pages ----------

def test_the_way_in_is_on_the_add_page(env):
    page = env['client'].get('/manage/add').get_data(as_text=True)
    assert f'href="{PAGE}"' in page and 'bw-custom-set.css' in page
    for words in WAY_IN:
        assert words in _text(page)


def test_the_sub_navigation_marks_add(env):
    page = env['client'].get(PAGE).get_data(as_text=True)
    current = [_text(link) for link in re.findall(r'<a\b[^>]*aria-current="[^"]*"[^>]*>(.*?)</a>', page, flags=re.S)]
    assert 'Add' in current
    assert 'Tools & Admin' not in current


@pytest.mark.parametrize('tail', ['/details', '/parts', '', '/undo'])
def test_a_read_only_installation_refuses_every_write(env, tail, monkeypatch):
    made = _ok(_add(env))
    monkeypatch.setattr('brickwork.api.read_only', lambda: True)
    before = _state(env)
    response = _post(env, tail, request='r' * 24, name='Other', number='MOC-201', event_id=str(made['event_id']),
                     files={'parts_file': (CSV, 'a.csv')})
    assert response.status_code == 403
    assert _state(env) == before


def test_a_read_only_installation_has_no_page_and_no_way_in(env, monkeypatch):
    monkeypatch.setattr('brickwork.api.read_only', lambda: True)
    assert env['client'].get(PAGE).status_code == 403
    page = env['client'].get('/manage/add').get_data(as_text=True)
    assert f'href="{PAGE}"' not in page and WAY_IN[0] not in page


@pytest.mark.parametrize('tail', ['/details', '/parts', '', '/undo'])
def test_every_write_needs_the_token_and_the_own_origin(env, tail):
    made = _ok(_add(env))
    before = _state(env)
    fields = dict(request='r' * 24, name='Other', number='MOC-201', event_id=str(made['event_id']))
    assert _post(env, tail, token='wrong', **fields).status_code == 400
    assert _post(env, tail, headers={'Origin': 'https://elsewhere.example'}, **fields).status_code == 403
    assert _state(env) == before


def test_the_page_carries_the_words_and_the_ids(env):
    response = env['client'].get(PAGE)
    assert response.headers['Cache-Control'] == 'no-store'
    page = response.get_data(as_text=True)
    text = _text(page)
    for words in (
        'Manage · Add', 'Custom set', 'Add a MOC: your own design or a published one. Nothing is saved before the last step.', 'The model',
        'Kind', 'My own design', 'Published', 'Name', 'Number', 'Designer (optional)', 'Link to its page (optional)',
        'Licence or terms (optional)', 'Photo (optional)', 'MOC- and the number at Rebrickable. A design of your own gets the next BW- number.',
        'A photo of the model. It stays on your own server.', 'No photo yet', 'Choose photo', 'Next: parts list', 'The file', 'Choose file',
        'BrickLink XML, Rebrickable CSV, LDraw (.ldr, .mpd) or BrickLink Studio (.io).', 'Skip, add parts later', 'Next: instructions',
        "You can change quantities and lines later on the set's page.", 'Format', 'Lines', 'Parts', 'Building instructions (optional)',
        'The PDF stays on your own server. It is never part of an export, a sync or the demo. Keep your own copy of the file.',
        'What is added', 'Parts list', 'Not matched', 'Copies', '1 owned', 'One Undo takes everything back.', 'Add custom set',
        'This add was undone.',
    ):
        assert words in text, words
    ids = ['cs-lead', 'cs-steps', 'cs-pstep', 'cs-pseg', 'cs-status', 'cs-done', 'cs-open', 'cs-undo', 'cs-undone', 'cs-none', 'cs-skip',
           'cs-add', 'cs-next-1', 'cs-next-2', 'cs-back-2', 'cs-back-3', 'cs-kind-own', 'cs-kind-published', 'cs-title-done']
    ids += [f'cs-step-{n}' for n in (1, 2, 3)] + [f'cs-title-{n}' for n in (1, 2, 3)]
    ids += [f'cs-{name}' for name in ('name', 'number', 'designer', 'link', 'licence')]
    ids += [f'cs-photo-{name}' for name in ('file', 'choose', 'remove', 'box', 'none', 'image', 'name')]
    ids += [f'cs-parts-{name}' for name in ('file', 'pick', 'choose', 'chosen', 'name', 'change', 'facts', 'format', 'lines', 'parts', 'note')]
    ids += [f'cs-check{name}' for name in ('', '-title', '-text', '-rows', '-more', '-all')]
    ids += [f'cs-matched{name}' for name in ('', '-title', '-rows', '-more', '-text')]
    ids += [f'cs-unmatched{name}' for name in ('', '-title', '-text', '-rows', '-more')]
    ids += [f'cs-pdf-{name}' for name in ('file', 'choose', 'chosen', 'name', 'size', 'change', 'remove', 'note')]
    ids += [f'cs-sum-{name}{row}' for name in ('set', 'parts', 'unmatched', 'copies') for row in ('', '-row')]
    ids += [f'cs-error-{name}' for name in ('name', 'number', 'designer', 'link', 'licence', 'photo', 'parts', 'pdf', 'add', '1', '2', 'undo')]
    for name in ids:
        assert page.count(f' id="{name}"') == 1, name
    for name in ('parts', 'pdf'):
        assert re.search(rf'<p[^>]*id="cs-{name}-note"[^>]*\shidden', page), name
    assert not re.search(r'<form[^>]*id="cs-step-1"[^>]*\shidden', page)
    for step in (2, 3):
        assert re.search(rf'<form[^>]*id="cs-step-{step}"[^>]*\shidden', page)
    assert 'data-next-number="BW-1"' in page and re.fullmatch(r'[A-Za-z0-9_-]{20,64}', env['key'])
    assert f'data-bad-file="{custom_items.BAD_FILE}"' in html_lib.unescape(page)
    assert 'data-bad-photo=""' not in page and 'data-bad-pdf=""' not in page
    assert 'bw-custom-set.js' in page and 'bw-custom-set.css' in page


def test_the_checks_store_nothing(env):
    before = _state(env)
    assert env['client'].get(PAGE).status_code == 200
    assert _ok(_post(env, '/details', name='Dock', number='MOC-200', files={'photo': (_png(), 'dock.png')})) == {'ok': True}
    preview = _ok(_post(env, '/parts', files={'parts_file': (CSV, 'dock.csv')}))
    assert set(preview) == {'format', 'digest', 'matched', 'to_confirm', 'not_matched'}
    assert preview['format'] == 'Rebrickable CSV'
    assert [(preview[g]['lines'], preview[g]['parts']) for g in ('matched', 'to_confirm', 'not_matched')] == [(1, 2), (2, 4), (1, 5)]
    assert [entry['position'] for entry in preview['to_confirm']['entries']] == [1, 2]
    for group in ('matched', 'to_confirm', 'not_matched'):              # the counts and the lists say the same
        entries = preview[group]['entries']
        assert (len(entries), sum(entry['quantity'] for entry in entries)) == (preview[group]['lines'], preview[group]['parts'])
    assert _state(env) == before


# ---------- the write and its Undo ----------

def test_add_with_everything_and_undo(env):
    digest = _ok(_post(env, '/parts', files={'parts_file': (CSV, 'dock.csv')}))['digest']
    choices = json.dumps([{'position': 1, 'answer': 'confirm'}, {'position': 2, 'answer': 'refuse'}])
    answer = _ok(_add(env, parts_digest=digest, choices=choices, files={
        'parts_file': (CSV, 'dock.csv'), 'photo': (_png(), 'dock.png'), 'instructions': (PDF, 'dock.pdf')}))
    assert set(answer) == {'name', 'number', 'url', 'event_id'}
    assert (answer['name'], answer['number']) == ('Dock', 'MOC-200')
    item_id = _item_id(answer)
    assert env['started'] == [True]
    assert [event['id'] for event in _created(env)] == [answer['event_id']]
    [copy] = _rows(env, 'SELECT * FROM copy WHERE item_id=?', item_id)
    assert (copy['condition'], copy['note'], copy['archived_at']) == (None, None, None)
    [version] = _rows(env, 'SELECT * FROM custom_item_version WHERE item_id=?', item_id)
    lines = _rows(env, 'SELECT state FROM custom_item_line WHERE version_id=? ORDER BY position', version['id'])
    assert [line['state'] for line in lines] == ['matched', 'matched', 'unmatched', 'unmatched']
    assert len(_rows(env, 'SELECT * FROM photo WHERE item_id=?', item_id)) == 1
    assert len(_rows(env, 'SELECT * FROM instruction_file WHERE item_id=?', item_id)) == 1

    undone = _ok(_post(env, '/undo', event_id=str(answer['event_id'])))
    assert undone == {'message': 'This add was undone.'}
    for table in ('copy', 'custom_item', 'photo', 'instruction_file'):
        [row] = _rows(env, f'SELECT archived_at FROM {table} WHERE item_id=?', item_id)
        assert row['archived_at'], table
    before = _state(env)
    assert _ok(_post(env, '/undo', event_id=str(answer['event_id']))) == undone
    assert _state(env) == before


def test_add_without_a_parts_list_and_an_own_design_without_a_number(env):
    answer = _ok(_add(env, own_design='1', number=''))
    assert answer['number'] == 'BW-1'
    item_id = _item_id(answer)
    assert _rows(env, 'SELECT * FROM custom_item_version WHERE item_id=?', item_id) == []
    assert len(_rows(env, 'SELECT * FROM copy WHERE item_id=?', item_id)) == 1
    assert env['started'] == []                                   # no PDF, no job


def test_an_empty_number_gets_the_number_the_page_showed(env):
    given = []
    for _ in range(3):
        page = env['client'].get(PAGE).get_data(as_text=True)
        shown = re.search(r'data-next-number="([^"]*)"', page).group(1)
        answer = _ok(_add(env, request=re.search(r'data-request="([^"]*)"', page).group(1), own_design='1', number=''))
        assert answer['number'] == shown
        given.append(shown)
        _ok(_post(env, '/undo', event_id=str(answer['event_id'])))              # an undone number is not given again
    assert len(set(given)) == 3


@pytest.mark.parametrize('fields, files, field, sentence', [
    ({'name': ''}, {}, 'name', custom_items.NO_NAME),
    ({'name': 'x' * 121}, {}, 'name', None),
    ({'number': ''}, {}, 'number', 'Enter the number of the design.'),
    ({'number': 'MOC-100'}, {}, 'number', 'You already have MOC-100, Harbour. To change its parts list, import a new version there.'),
    ({'link': 'javascript:alert(1)'}, {}, 'link', None),
    ({'designer': 'x' * 500}, {}, 'designer', None),
    ({'licence': 'x' * 500}, {}, 'licence', None),
    ({}, {'photo': (b'not a picture', 'a.png')}, 'photo', None),
    ({}, {'instructions': (b'not a booklet', 'a.pdf')}, 'pdf', None),
    ({}, {'parts_file': (CSV, 'a.txt')}, 'parts', custom_items.BAD_FILE),
    ({'parts_digest': '0' * 64}, {'parts_file': (CSV, 'a.csv')}, 'parts', custom_items.CHANGED_FILE),
    ({'choices': '['}, {'parts_file': (CSV, 'a.csv')}, 'parts', custom_items.CHANGED_FILE),
    ({'choices': '{}'}, {'parts_file': (CSV, 'a.csv')}, 'parts', custom_items.CHANGED_FILE),
    ({'choices': '[{"position": true, "answer": "confirm"}]'}, {'parts_file': (CSV, 'a.csv')}, 'parts', custom_items.CHANGED_FILE),
    ({'choices': '[{"position": 1, "answer": 1}]'}, {'parts_file': (CSV, 'a.csv')}, 'parts', custom_items.CHANGED_FILE),
])
def test_a_refusal_is_at_its_field_and_writes_nothing(env, fields, files, field, sentence):
    custom_items.add(env['db'], name='Harbour', number='MOC-100', **AS)
    before = _state(env)
    files = {'instructions': (PDF, 'dock.pdf'), **files}           # a good PDF leaves no file behind either
    response = _add(env, files=files, **fields)
    assert response.status_code == 400, response.get_data(as_text=True)
    assert set(response.json['refusals']) == {field}
    assert response.json['error'] == response.json['refusals'][field]
    if sentence:
        assert response.json['refusals'][field] == sentence
    assert _state(env) == before


@pytest.mark.parametrize('tail', ['/details', ''])
def test_refusals_of_one_press_come_back_together(env, tail):
    response = _post(env, tail, request=env['key'], name='', number='MOC-200', files={'photo': (b'not a picture', 'a.png')})
    assert response.status_code == 400
    assert set(response.json['refusals']) == {'name', 'photo'}


@pytest.mark.parametrize('content, name, sentence', [
    (None, None, custom_items.BAD_FILE),
    (CSV, 'a.txt', custom_items.BAD_FILE),
    ((HEADER + '\n').encode(), 'a.csv', None),
])
def test_an_unreadable_parts_file_is_refused_by_the_check(env, content, name, sentence):
    response = _post(env, '/parts', files={} if content is None else {'parts_file': (content, name)})
    assert response.status_code == 400
    assert set(response.json['refusals']) == {'parts'}
    if sentence:
        assert response.json['refusals']['parts'] == sentence


def test_a_number_taken_after_the_check_is_at_the_number(env, monkeypatch):
    custom_items.add(env['db'], name='Harbour', number='MOC-200', **AS)
    monkeypatch.setattr(custom_items, 'detail_refusals', lambda db, **details: {})
    response = _add(env)
    assert response.status_code == 400
    assert set(response.json['refusals']) == {'number'}


def test_the_same_request_key_gives_one_set(env):
    first = _ok(_add(env))
    events = _rows(env, 'SELECT count(*) AS n FROM event')
    assert _ok(_add(env)) == first                                 # its number is taken by now
    assert _rows(env, 'SELECT count(*) AS n FROM event') == events
    assert len(_created(env)) == 1
    second = _ok(_add(env, request='s' * 24, number='MOC-201'))
    assert _item_id(second) != _item_id(first)
    assert len(_created(env)) == 2


def test_the_core_looks_the_key_up_before_it_writes(env):
    made = custom_items.add(env['db'], name='Dock', number='MOC-200', request_key='k' * 24, **AS)
    before = _state(env)
    again = custom_items.add(env['db'], name='Dock', number='MOC-200', instructions=PDF, request_key='k' * 24, **AS)
    assert again == made == custom_items.added_by(env['db'], 'k' * 24)
    assert _state(env) == before                                   # the unused PDF file is gone too


def test_a_press_after_the_undo_does_not_say_it_was_added(env):
    made = _ok(_add(env))
    _ok(_post(env, '/undo', event_id=str(made['event_id'])))
    before = _state(env)
    response = _add(env, files={'instructions': (PDF, 'dock.pdf')})
    assert response.status_code == 400
    assert response.json['refusals'] == {'add': 'Reload the page and try again.'}
    with pytest.raises(ValueError, match='Reload the page'):
        custom_items.add(env['db'], name='Dock', number='MOC-300', instructions=PDF, request_key=env['key'], **AS)
    assert _state(env) == before                                   # no second set, no PDF left behind


@pytest.mark.parametrize('key', ['', 'k' * 19, 'k' * 65, 'not a key ' * 3])
def test_a_bad_request_key_is_refused(env, key):
    before = _state(env)
    response = _add(env, request=key)
    assert response.status_code == 400
    assert set(response.json['refusals']) == {'add'}
    assert _state(env) == before


def test_undo_takes_only_a_creation(env):
    made = _ok(_add(env))
    changed = custom_items.change(env['db'], _item_id(made), name='Pier', **AS)
    before = _state(env)
    for value in (str(changed['event_id']), '999999', 'x', '9' * 30):
        assert _post(env, '/undo', event_id=value).status_code == 404, value
    assert _state(env) == before
    response = _post(env, '/undo', event_id=str(made['event_id']))       # changed since: refused
    assert response.status_code == 400 and response.json['error']
    assert _state(env) == before


def test_the_page_script_writes_text_only():
    script = (Path(custom_set_views.__file__).parents[2] / 'static/web/toni/bw-custom-set.js').read_text()
    assert not re.search(r'innerHTML|outerHTML|insertAdjacentHTML|document\.write', script)


def test_hostile_names_stay_data(env):
    hostile = '<script>alert(1)</script>'
    content = ('<INVENTORY><ITEM><ITEMTYPE>P</ITEMTYPE><ITEMID>zz999</ITEMID><COLOR>5</COLOR>'
               f'<ITEMNAME>{html_lib.escape(hostile)}</ITEMNAME><QTY>1</QTY></ITEM></INVENTORY>').encode()
    response = _post(env, '/parts', files={'parts_file': (content, '<script>.xml')})
    assert response.mimetype == 'application/json'
    assert _ok(response)['not_matched']['entries'][0]['raw_name'] == hostile
    made = _ok(_add(env, files={'parts_file': (content, '<script>.xml')}))
    for url in (PAGE, made['url']):
        page = env['client'].get(url).get_data(as_text=True)
        assert '<script>alert' not in page and '<script>.xml' not in page, url


@pytest.mark.parametrize('path, megabytes', [(PAGE + '/details', 15), (PAGE + '/parts', 5), (PAGE, 45)])
def test_the_body_limits(app4, path, megabytes):  # noqa: F811
    with app4.test_request_context(path, method='POST', content_type='multipart/form-data; boundary=x'):
        assert limits.body_limit() == megabytes * limits.MB + limits.FRAMING


@pytest.mark.parametrize('field, value', [
    ('name', ''), ('name', 'x' * 121), ('designer', 'x' * 500), ('licence', 'x' * 500), ('link', 'javascript:alert(1)'),
    ('number', None), ('number', 'x' * 41), ('number', 5), ('number', 'MOC-100'),
])
def test_detail_refusals_and_add_say_the_same(env, field, value):
    custom_items.add(env['db'], name='Harbour', number='MOC-100', **AS)
    details = {**dict(name='Dock', number='MOC-200', own_design=False, designer=None, link=None, licence=None), field: value}
    before = _state(env)
    refused = custom_items.detail_refusals(env['db'], **details)
    assert set(refused) == {field}
    with pytest.raises((ValueError, errors.BrickWorkError)) as raised:
        custom_items.add(env['db'], **details, **AS)
    assert str(raised.value) == refused[field]
    assert _state(env) == before
