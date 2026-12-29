"""#1974: the band of site builds on the set page, its Load route and that the page does not fetch the list. Invented builds only, no network."""
import html as html_lib
import json
import re
from types import SimpleNamespace

from markupsafe import escape
import pytest

from brickwork.core import collection, model_parts, models3d, omr_list, omr_source, own_models, site_builds
from brickwork.store4.omr import OmrHttpStatus
from brickwork.web import model_views
from tests.api2 import app4, call, coll, pair, v2, world  # noqa: F401
from tests.test_api2_reads import full  # noqa: F401
from tests.test_own_model_page import OTHER, _locked_io, _page, _post, _removed, _rows, _section, env  # noqa: F401
from tests.test_own_model_view import AS, CASTLE, NUMBER, _add, _convert, real, web  # noqa: F401
from tests.test_site_build_load import _io, _seed, _use
from tests.test_site_builds import Source, _build, _file, _refuse_network

SITE = 'https://www.backoftheboxbuilds.com'
PAGE = f'{SITE}/builds/invented-tower'
FILE = f'{SITE}/files/invented-tower.io'
MB = 1024 * 1024
BAND = '<div class="bm-site" data-bm-site>'
LINK_TEXT = 'Its page on Back of the Box Builds'
CREDIT = 'Shown with the permission of Back of the Box Builds: credit, no money made.'
PREPARING = 'The 3D model is being prepared.'
FIXED = 'The builder and the link of this model stay: it comes from Back of the Box Builds.'
NO_ANSWER = 'Back of the Box Builds did not answer. Nothing was loaded.'
FLASH = 'Queued. Run the import worker'


@pytest.fixture(autouse=True)
def guard(monkeypatch):
    """Fetching on, nothing held, and any real opener fails the test."""
    omr_list.reset()
    monkeypatch.setattr(site_builds, 'ADAPTER', None)
    monkeypatch.setattr(site_builds, 'SITE_ADAPTER', None)
    monkeypatch.setattr(omr_source, 'build_opener', lambda *args: SimpleNamespace(open=_refuse_network))
    monkeypatch.setenv('BW_OMR_FETCH', '1')
    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    monkeypatch.delenv('BW_EMBEDDED_WORKER', raising=False)
    yield
    omr_list.reset()


def _listed(slug='invented-tower', **changes):
    return _build(slug, sets=['1000-1'], **changes)


def _store(monkeypatch, env, *builds):
    """Store a list with these builds, and leave no write open on the test's connection: the web client writes with its own."""
    env['db'].commit()
    _seed(monkeypatch, SimpleNamespace(db=env['db'], root=env['root']), *builds)
    env['db'].commit()


def _load(env, page=PAGE, **fields):
    return _post(env, '/site', page=page, **fields)


def _loaded(monkeypatch, env, *builds):
    """Store these builds (one invented tower when none) and load the tower over the route."""
    _store(monkeypatch, env, *(builds or [_listed()]))
    _use(monkeypatch, _io(CASTLE))
    response = _load(env)
    assert response.status_code == 200, response.get_data(as_text=True)
    return _rows(env)[-1]['id']


def _note(env, **states):
    pages = {f'{SITE}/builds/{slug}': {'state': state, 'lastmod': '2026-12-01'} for slug, state in states.items()}
    (env['root'] / 'data' / 'site-builds' / 'refused.json').write_text(json.dumps({'format': 1, 'pages': pages}))


def _chunks(page):
    """The HTML of each build's row, in the page's order."""
    return [chunk.split('<details')[0] for chunk in _section(page).split('<div class="bm-site-row"')[1:]]


def _row_of(page, name):
    [found] = [chunk for chunk in _chunks(page) if f'<span class="bm-site-name">{name}</span>' in chunk]
    return found


def _words(chunk):
    """The visible texts of a row's HTML."""
    body = chunk.split('>', 1)[1]
    return [text for text in (html_lib.unescape(part).strip() for part in re.sub(r'<[^>]*>', '\n', body).split('\n')) if text]


def _names(page):
    return re.findall(r'<span class="bm-site-name">(.*?)</span>', page)


def _key(page):
    found = re.search(r'<span class="bw-fold-key">([^<]*)</span>', _section(page))
    return found.group(1) if found else None


def _copy(env):
    copy_id = env['coll'].add_copy(NUMBER, condition='used')
    env['db'].commit()
    return copy_id


def _sheet(page):
    return re.search(r'<dialog id="bw-site-load".*?</dialog>', page, re.DOTALL).group(0)


# ---------- the refresh ----------

@pytest.mark.parametrize('old', [False, True], ids=['no list', 'old list'])
def test_opening_the_page_does_not_fetch_the_list_or_start_the_worker(env, monkeypatch, old):  # noqa: F811
    if old:
        _store(monkeypatch, env, _listed())
        path = env['root'] / 'data' / 'site-builds' / 'list.json'
        data = json.loads(path.read_text())
        data['checked_at'] = '2020-01-01T00:00:00.000Z'
        path.write_text(json.dumps(data))
        omr_list.reset()
    started = []
    monkeypatch.setenv('BW_EMBEDDED_WORKER', '1')
    monkeypatch.setattr(model_views, '_start_worker', lambda: started.append(True))
    source = Source(_file(_listed()))
    monkeypatch.setattr(site_builds, 'ADAPTER', source)
    pages = _page(env), _page(env)
    assert started == [] and source.calls == []
    assert all(FLASH not in page for page in pages)
    if not old:
        assert all(BAND not in page for page in pages)
    else:
        assert all(BAND in page for page in pages)


# ---------- the states ----------

@pytest.mark.parametrize('changes, note, line', [
    ({}, None, 'Studio file for a 3D model'),
    ({'io_url': None}, None, 'Instructions on its page'),
    ({'io_url': None, 'pdf': False}, None, 'No instructions yet'),
    ({}, 'locked', 'The Studio file is locked. The instructions are on its page.'),
    ({'pdf': False}, 'locked', 'The Studio file is locked.'),
    ({}, 'gone', 'The file is no longer on the site.'),
])
def test_the_words_buttons_and_links_of_each_state(env, monkeypatch, changes, note, line):  # noqa: F811
    _store(monkeypatch, env, _listed(**changes))
    if note:
        _note(env, **{'invented-tower': note})
    page = _page(env)
    [row] = _chunks(page)
    none = line == 'No instructions yet'
    load = line == 'Studio file for a 3D model'
    expected = ['Invented Tower', line, 'Built by Testa Builder', LINK_TEXT]
    expected += ['Submit instructions there'] if none else []
    expected += ['Load in 3D'] if load else []
    assert _words(row) == expected
    assert re.findall(r'<a [^>]*href="([^"]*)"', row) == ([PAGE, f'{SITE}/'] if none else [PAGE])
    assert row.count('<button') == (1 if load else 0)
    assert ('aria-label="Load in 3D: Invented Tower"' in row) is load
    assert ('data-bm-site-refusal' in row) is load
    assert ('id="bw-site-load"' in page) is load and ('bw-site-builds.js' in page) is load
    assert 'bw-site-builds.css' in page and 'bw-model3d.css' in page


@pytest.mark.parametrize('path, hint', [
    ('wp-content/uploads/2019/01/a.io', True), ('wp-content/uploads/2023/12/a.io', True), ('wp-content/uploads/2024/01/a.io', False),
    ('files/2019.io', False), ('uploads/19/01/a.io', False),
])
def test_an_old_file_may_be_locked_and_can_still_be_loaded(env, monkeypatch, path, hint):  # noqa: F811
    _store(monkeypatch, env, _listed(io_url=f'{SITE}/{path}'))
    [row] = _chunks(_page(env))
    assert _words(row)[-1] == ('may be locked' if hint else 'Load in 3D') and 'Load in 3D' in _words(row)
    assert ('aria-label="Load in 3D: Invented Tower, may be locked"' in row) is hint
    assert 'data-bm-site-load' in row and 'disabled' not in row


def test_the_hint_goes_with_the_button(env, monkeypatch):  # noqa: F811
    _store(monkeypatch, env, _listed(io_url=f'{SITE}/wp-content/uploads/2019/01/a.io'))
    _note(env, **{'invented-tower': 'locked'})
    assert 'may be locked' not in _page(env)


def test_the_band_and_a_builder_that_is_not_stated(env, monkeypatch):  # noqa: F811
    _store(monkeypatch, env, _listed(builder=None))
    page = _page(env)
    section = _section(page)
    assert section.index('Add a model from a file') < section.index(BAND)
    assert 'alt="In partnership with Back of the Box Builds"' in section
    assert '<b aria-hidden="true">In partnership with Back of the Box Builds</b>' in section
    assert 'Builds for this set on Back of the Box Builds, shown with the site’s permission.' in section
    assert 'backoftheboxbuilds.png' in section
    assert 'builder not stated' in _words(_chunks(page)[0]) and 'Built by' not in section


@pytest.mark.parametrize('with_copy', [False, True])
def test_the_words_of_the_sheet(env, monkeypatch, with_copy):  # noqa: F811
    if with_copy:
        _copy(env)
    _store(monkeypatch, env, _listed())
    sheet = html_lib.unescape(_sheet(_page(env)))
    for words in (
        'Load this build in 3D?', 'Close', 'Cancel', 'Load in 3D',
        'Brick Work downloads the Studio file from the site to your own server, makes the 3D model and compares its parts'
        + (' with your copy.' if with_copy else '.'),
        'Back of the Box Builds allows this with credit to the builder and the site, and as long as nobody makes money with it.',
        'The site sees your server’s address and which build you load.',
    ):
        assert f'>{words}<' in sheet, words
    assert 'alt="In partnership with Back of the Box Builds"' in sheet and LINK_TEXT in sheet


def test_a_loaded_build_that_is_pending_stands_once_and_only_in_the_band(env, monkeypatch):  # noqa: F811
    _loaded(monkeypatch, env)
    page = _page(env)
    assert _names(page) == ['Invented Tower']
    assert '<span class="bm-section-row-t">Invented Tower' not in page and 'My file' not in page
    [row] = _chunks(page)
    assert _words(row) == ['Invented Tower', PREPARING, 'Built by Testa Builder', LINK_TEXT, CREDIT, 'Edit']
    assert 'data-fixed="1"' in row and 'aria-label="Edit Invented Tower"' in row
    assert 'data-bm-site-load' not in page and 'id="bw-site-load"' not in page


@pytest.mark.parametrize('with_copy', [False, True])
def test_a_loaded_build_that_is_ready(env, monkeypatch, with_copy):  # noqa: F811
    copy_id = _copy(env) if with_copy else None
    model_id = _loaded(monkeypatch, env)
    _convert(env, model_id)
    page = _page(env)
    [entry] = models3d.other_models(env['db'], env['set_id'], copy_id=copy_id)
    line, notes = models3d.other_model_text(entry)
    [row] = _chunks(page)
    assert _words(row) == ['Invented Tower', *([line] if line is not None else []), *notes, 'This file has no building steps.',
                           'Built by Testa Builder', LINK_TEXT, CREDIT, 'Open in 3D', 'Edit']
    if line is not None:
        assert f'<span class="bm-site-line bm-site-result">{escape(line)}</span>' in row
    assert 'aria-label="Open in 3D: Invented Tower"' in row and f'model={model_id}' in row


def test_a_loaded_build_that_failed_or_was_cancelled(env, monkeypatch):  # noqa: F811
    model_id = _loaded(monkeypatch, env)
    with monkeypatch.context() as patch:
        patch.setattr(model_views, '_cancelled_converts', lambda _db: {model_id})
        row = _row_of(_page(env), 'Invented Tower')
        assert 'Converting this 3D model was cancelled.' in _words(row)
        assert re.search(r'<form method="post" action="[^"]*/3d/convert-again">.*?>Convert again</button></form>', row, re.DOTALL)
        assert 'The 3D model could not be queued · try again' in _row_of(_page(env, '?convert_failed=1'), 'Invented Tower')
    env['db'].execute("UPDATE set_model SET state='failed' WHERE id=?", (model_id,))
    env['db'].commit()
    row = _row_of(_page(env), 'Invented Tower')
    assert any(text.startswith('The 3D model could not be converted') for text in _words(row))
    assert 'Convert again' not in row and 'Open in 3D' not in row


def test_a_loaded_build_whose_3d_files_cannot_be_read_can_still_be_removed(env, monkeypatch):  # noqa: F811
    model_id = _loaded(monkeypatch, env)
    _convert(env, model_id)
    glb = env['db'].execute('SELECT glb_path FROM set_model WHERE id=?', (model_id,)).fetchone()['glb_path']
    (env['root'] / glb).with_suffix('.bw.json').write_text('[]')
    page = _page(env)
    [row] = _chunks(page)
    assert any(text.startswith('The 3D model could not be converted') for text in _words(row))
    assert PREPARING not in page and 'Open in 3D' not in row
    assert f'/models/{model_id}/remove' in row and 'Edit' in _words(row)


def test_the_order_and_the_rest_behind_more_builds(env, monkeypatch):  # noqa: F811
    builds = [
        _listed('none', name='None', io_url=None, pdf=False), _listed('pdf', name='Pdf', io_url=None), _listed('file', name='File'),
        _listed(name='Loaded'), _listed('locked', name='Locked'),
    ]
    _loaded(monkeypatch, env, *builds)
    _note(env, locked='locked')
    _add(env, OTHER, name='By hand', link=f'{SITE}/builds/by-hand')
    env['db'].commit()
    page = _page(env)
    assert _names(page) == ['Loaded', 'By hand', 'File', 'None', 'Pdf', 'Locked']
    section = _section(page)
    assert '<summary>+ 4 more builds</summary>' in section
    before, after = section.split('<summary>+ 4 more builds</summary>')
    assert _names(before) == ['Loaded', 'By hand'] and _names(after) == ['File', 'None', 'Pdf', 'Locked']


@pytest.mark.parametrize('number, summary', [(2, None), (3, '+ 1 more build'), (4, '+ 2 more builds')])
def test_two_rows_then_more(env, monkeypatch, number, summary):  # noqa: F811
    _store(monkeypatch, env, *(_listed(f'b{i}', name=f'B{i}') for i in range(number)))
    found = re.findall(r'<summary>([^<]*)</summary>', _section(_page(env)))
    assert found == ([summary] if summary else [])


@pytest.mark.parametrize('builds, models, key', [(0, 1, '1 model'), (1, 0, '1 build'), (5, 0, '5 builds'), (1, 1, '1 model · 1 build'),
                                                 (5, 2, '2 models · 5 builds')])
def test_the_key_of_the_fold(env, monkeypatch, builds, models, key):  # noqa: F811
    _copy(env)
    for content in (CASTLE, OTHER)[:models]:
        _add(env, content)
    _store(monkeypatch, env, *(_listed(f'b{i}', name=f'B{i}') for i in range(builds)))
    assert _key(_page(env)) == key


def test_an_own_model_with_a_site_link_stands_in_the_band_also_without_a_list(env):  # noqa: F811
    _add(env, name='By hand', builder='Ben', link=f'{SITE}/builds/by-hand')
    _add(env, OTHER, name='Elsewhere', link='https://example.test/x')
    env['db'].commit()
    page = _page(env)
    assert _names(page) == ['By hand']
    assert '<span class="bm-section-row-t">By hand' not in page
    assert '<span class="bm-section-row-t">Elsewhere <span class="bm-flag">My file</span>' in page
    assert page.count('<span class="bm-flag">My file</span>') == 1
    assert _words(_row_of(page, 'By hand')) == ['By hand', PREPARING, 'Built by Ben', LINK_TEXT, CREDIT, 'Edit']
    edits = re.findall(r'<button [^>]*data-bm-own-edit[^>]*>', page)
    assert [('data-fixed="1"' in button, 'data-name="By hand"' in button) for button in edits] == [(False, False), (True, True)]


@pytest.mark.parametrize('with_copy', [False, True])
def test_without_builds_nothing_changes(env, monkeypatch, with_copy):  # noqa: F811
    if with_copy:
        _copy(env)

    def page():
        text = re.sub(r'[\w.-]{40,}', 'TOKEN', _page(env))      # the form tokens carry the time
        return re.sub(r'\d+ms</span>', '0ms</span>', text)      # and the footer carries the render time

    without = page()
    _store(monkeypatch, env)
    empty = page()
    _store(monkeypatch, env, _build(sets=['1000-2']))
    others = page()
    assert empty == without
    assert others == without
    assert 'bm-site' not in without and 'bw-site-builds' not in without


# ---------- loading ----------

def test_a_load_ignores_other_addresses_keeps_the_copy_and_happens_once(env, monkeypatch):  # noqa: F811
    _store(monkeypatch, env, _listed())
    files = _use(monkeypatch, _io(CASTLE))
    response = _load(env, copy='7', io_url='https://evil.test/x.io', link='https://evil.test/', name='Evil')
    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.json['url'].endswith('#bm-others-title') and 'copy=7' in response.json['url']
    assert _load(env).status_code == 200
    [row] = _rows(env)
    assert (row['title'], row['link'], row['author']) == ('Invented Tower', PAGE, 'Testa Builder')
    assert files.calls == [(FILE, 5 * MB)]


@pytest.mark.parametrize('reply, changes, text', [
    pytest.param(_locked_io(), {}, 'The Studio file is locked. The instructions are on its page.', id='locked with PDF'),
    pytest.param(_locked_io(), {'pdf': False}, 'The Studio file is locked.', id='locked'),
    pytest.param(omr_source.OverLimit('too long'), {}, 'This Studio file is too large for Brick Work. You can open it on its page.',
                 id='too large'),
    pytest.param(b'not a zip', {}, 'Brick Work cannot read this Studio file. You can open it on its page.', id='unreadable'),
    pytest.param(OmrHttpStatus(404), {}, 'The file is no longer on the site.', id='gone'),
])
def test_a_refusal_of_the_download(env, monkeypatch, reply, changes, text):  # noqa: F811
    _store(monkeypatch, env, _listed(**changes))
    _use(monkeypatch, reply)
    response = _load(env)
    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.json == {'error': text}
    assert _rows(env) == []


def test_no_answer_can_be_tried_again(env, monkeypatch):  # noqa: F811
    _store(monkeypatch, env, _listed())
    _use(monkeypatch, OSError('down'))
    response = _load(env)
    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.json == {'error': NO_ANSWER, 'retry': True}
    assert _rows(env) == []


def test_the_same_file_a_missing_library_and_fetching_off(env, monkeypatch):  # noqa: F811
    _store(monkeypatch, env, _listed())
    own_models.add(env['db'], env['root'], env['set_id'], _io(CASTLE), 'castle.io', name='Mine', **AS)
    env['db'].commit()
    _use(monkeypatch, _io(CASTLE))
    response = _load(env)
    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.json == {'error': 'This file is already on this set as "Mine".'}
    with monkeypatch.context() as patch:
        patch.setattr(model_parts.ldraw_library, 'current', lambda paths: None)
        response = _load(env)
    assert (response.status_code, response.json) == (400, {'error': '3D models are not set up yet. Set them up first, then load this build.'})
    monkeypatch.setenv('BW_OMR_FETCH', '0')
    response = _load(env)
    assert (response.status_code, response.json) == (400, {'error': 'Loading builds is switched off on this installation.'})
    assert len(_rows(env)) == 1


def test_read_only_no_token_and_an_unknown_page(env, monkeypatch):  # noqa: F811
    _store(monkeypatch, env, _listed(), _listed('pdf', io_url=None))
    files = _use(monkeypatch)
    assert _load(env, token=False).status_code in (400, 403)
    for page in (f'{SITE}/builds/unknown', f'{SITE}/builds/pdf', FILE):
        response = _load(env, page)
        assert response.status_code == 404, (page, response.get_data(as_text=True))
    assert _post(env, '/site').status_code == 404
    monkeypatch.setattr(model_views, '_is_read_only', lambda: True)
    assert _load(env).status_code == 403
    assert files.calls == [] and _rows(env) == []


# ---------- edit, remove, undo ----------

def test_edit_keeps_the_credit_and_remove_undo_and_loading_again_work(env, monkeypatch):  # noqa: F811
    _store(monkeypatch, env, _listed())
    _use(monkeypatch, _io(CASTLE), _io(CASTLE))
    response = _load(env)
    assert response.status_code == 200, response.get_data(as_text=True)
    model_id = _rows(env)[0]['id']
    before = _rows(env)
    for fields in ({'builder': 'Ben'}, {'link': 'https://example.test/x'}):
        response = _post(env, f'/{model_id}/edit', name='Gate', **fields)
        assert (response.status_code, response.json) == (400, {'error': FIXED})
    assert _rows(env) == before
    assert _post(env, f'/{model_id}/edit', name='Gate', licence='CC BY 4.0').status_code == 200
    [row] = _rows(env)
    assert (row['title'], row['licence'], row['author'], row['link']) == ('Gate', 'CC BY 4.0', 'Testa Builder', PAGE)
    shown = _row_of(_page(env), 'Gate')
    assert '<a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noopener noreferrer">CC BY 4.0</a>' in shown
    assert CREDIT not in shown

    url, event_id = _removed(env, model_id)
    page = _page(env, '?' + url.split('?', 1)[1].split('#')[0])
    assert 'Gate was removed.' in page
    assert _words(_row_of(page, 'Invented Tower'))[-1] == 'Load in 3D'
    assert _post(env, '/undo', event_id=str(event_id)).status_code == 302
    page = _page(env)
    assert _names(page) == ['Gate'] and 'data-bm-site-load' not in page

    _removed(env, model_id)
    assert _load(env).status_code == 200
    assert _names(_page(env)) == ['Invented Tower'] and len(_rows(env)) == 1


# ---------- which pages ----------

@pytest.mark.parametrize('case', ['read-only', 'fetching off', 'headless worker'])
def test_the_band_on_an_installation_that_cannot_load_or_drain(env, monkeypatch, case):  # noqa: F811
    _store(monkeypatch, env, _listed())
    if case == 'read-only':
        monkeypatch.setattr(model_views, '_is_read_only', lambda: True)
    elif case == 'fetching off':
        monkeypatch.setenv('BW_OMR_FETCH', '0')
    else:
        monkeypatch.setenv('BW_EMBEDDED_WORKER', '0')
    page = _page(env)
    assert BAND in page and 'bm-hero' in page              # a set nobody owns has the wish page's layout, also without any LDraw model
    loads = case == 'headless worker'
    assert ('data-bm-site-load' in page) is loads and ('id="bw-site-load"' in page) is loads
    assert ('bw-site-builds.js' in page) is loads and 'bw-site-builds.css' in page and 'bw-model3d.css' in page


def test_a_wished_set_has_the_band_without_load_edit_and_remove(env, monkeypatch):  # noqa: F811
    _store(monkeypatch, env, _listed(), _listed('other', name='Other'))
    _add(env, name='By hand', link=f'{SITE}/builds/by-hand')
    env['db'].commit()
    detail = dict(collection.detail(env['db'], env['set_id']), wish=True)
    with env['client'].application.test_request_context():
        model = model_views.set_page_model(detail, {})
    assert [build['name'] for build in model['builds']] == ['By hand', 'Invented Tower', 'Other']
    assert model['can_add'] is False and model['load_url'] is None
    assert not any(build['can_load'] for build in model['builds'])
    assert 'edit_url' not in model['builds'][0]['view'] and 'remove_url' not in model['builds'][0]['view']


# ---------- links, addresses, escaping ----------

def test_links_and_addresses(env, monkeypatch):  # noqa: F811
    builds = [_listed(), _listed('none', name='None', io_url=None, pdf=False), _listed('pdf', name='Pdf', io_url=None),
              _listed('file', name='File')]
    _loaded(monkeypatch, env, *builds)
    response = env['client'].get(f'/collection/item/{env["set_id"]}')
    assert response.headers['Referrer-Policy'] == 'same-origin'
    page = response.get_data(as_text=True)
    links = [tag for tag in re.findall(r'<a [^>]*>', page) if 'backoftheboxbuilds.com' in tag]
    assert len(links) >= 6
    for tag in links:
        assert 'target="_blank"' in tag and 'rel="noopener noreferrer"' in tag, tag
    assert '.pdf' not in page.lower() and '/files/' not in page
    addresses = re.findall(r'(?:href|src|action|data-[a-z-]+)="([^"]*)"', page)
    assert not [value for value in addresses if value.split('?')[0].lower().endswith(('.io', '.pdf'))]
    assert page.count('autofocus') <= 1


def test_hostile_names_of_the_list_are_escaped(env, monkeypatch):  # noqa: F811
    name, builder = '<script>alert("x")</script>\'', '"><script>b</script>'
    _store(monkeypatch, env, _listed(name=name, builder=builder))
    page = _page(env)
    assert '<script>alert' not in page and '<script>b' not in page
    row = _chunks(page)[0]
    assert html_lib.unescape(re.search(r'data-name="([^"]*)"', row).group(1)) == name
    assert html_lib.unescape(re.search(r'data-builder="([^"]*)"', row).group(1)) == builder
    assert name in _words(row) and f'Built by {builder}' in _words(row)
