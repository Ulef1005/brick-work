"""API v2 and MCP tests for fetching the list of builds of Back of the Box Builds (#1975) and for listing and loading them (#1974).
Invented builds only, no network."""
import json
from pathlib import Path
import socket
from types import SimpleNamespace

import jsonschema
import pytest

from brickwork.core import model_parts, omr_list, omr_source, own_models, site_builds
from brickwork.core.mcp import Adapter
from brickwork.core.mcp.client import InProcessClient
from brickwork.core.media import media_root
from brickwork.store4.omr import OmrHttpStatus
from tests.api2 import BOOTSTRAP, CLOSED, app4, call, coll, events, pair, rows, stored_token, v2, validate, write  # noqa: F401
from tests.test_model_parts import _set_flag_bit
from tests.test_own_models import AS, LINK, MODELS, NUMBER, PATCH, _io, api_set  # noqa: F401
from tests.test_site_build_load import FILE, FIXED, GONE, MB, NO_ANSWER, PAGE, UNREADABLE, _seed, _use
from tests.test_site_builds import SITE, Source, _build, _file, _refuse_network

LIST_OP = 'post_site_builds_list'
LIST_PATH = '/site-builds/list'
GET_OP = 'get_sets_by_number_by_no_site_builds'
POST_OP = 'post_sets_by_number_by_no_site_builds'
SITE_BUILDS = f'/sets/by-number/{NUMBER}/site-builds'
OWN_EVENTS = "entity_kind='set_model'"
BUILD_KEYS = {'page', 'name', 'builder', 'pdf', 'state', 'model_id', 'can_load'}
PROBLEM_VALIDATOR = jsonschema.Draft202012Validator(
    {**CLOSED['components']['responses']['Problem']['content']['application/problem+json']['schema'],
     'components': CLOSED['components']},
    format_checker=jsonschema.FormatChecker(),
)


@pytest.fixture(autouse=True)
def guard(monkeypatch):
    """Fetching on, nothing cached, and any real network call fails the test."""
    omr_list.reset()
    monkeypatch.setattr(site_builds, 'ADAPTER', None)
    monkeypatch.setattr(site_builds, 'SITE_ADAPTER', None)
    monkeypatch.setattr(omr_source, 'build_opener', lambda *args: SimpleNamespace(open=_refuse_network))
    monkeypatch.setattr(socket.socket, 'connect', _refuse_network)
    monkeypatch.setattr(socket, 'create_connection', _refuse_network)
    monkeypatch.setenv('BW_OMR_FETCH', '1')
    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    monkeypatch.delenv('BW_MEDIA_PATH', raising=False)
    yield
    omr_list.reset()


@pytest.fixture
def api_site(api_set, coll, pair, monkeypatch):  # noqa: F811
    """The API set NUMBER with a stored list holding one build."""
    coll.db.commit()
    root = Path(media_root(coll.db))
    found = SimpleNamespace(db=coll.db, root=root, item=api_set, pair=pair, coll=coll)
    _seed(monkeypatch, found, _build(sets=[NUMBER]))
    return found


def _assert_no_file_address(response, *addresses, check_io_url=True):
    text = response.get_data(as_text=True)
    if check_io_url:
        assert 'io_url' not in text
    assert '/files/' not in text
    for address in (FILE, *addresses):
        assert address not in text


def _assert_problem(response, status, code, detail=None):
    assert response.status_code == status, response.get_data(as_text=True)[:500]
    assert response.mimetype == 'application/problem+json'
    issues = list(PROBLEM_VALIDATOR.iter_errors(response.json))
    assert not issues, '\n'.join(f"{list(e.absolute_path)}: {e.message}" for e in issues[:8])
    assert response.json['status'] == status
    assert response.json['code'] == code
    if detail is not None:
        assert response.json['detail'] == detail
    return response


def _state_snapshot(pair):  # noqa: F811
    return rows(pair, 'SELECT * FROM main.set_model ORDER BY id'), events(pair, OWN_EVENTS)


def _post_build(client, body=None, key=True, token=BOOTSTRAP, path=SITE_BUILDS):
    return write(client, path, 'post', body={'page': PAGE} if body is None else body, key=key, token=token)


def _list_source(monkeypatch, *replies):
    """A fake source of the list, with nothing held from earlier requests."""
    source = Source(*replies)
    monkeypatch.setattr(site_builds, 'ADAPTER', source)
    omr_list.reset()
    return source


def _fetch(client, key=True, token=BOOTSTRAP):
    return write(client, LIST_PATH, 'post', key=key, token=token)


def test_fetching_the_list_answers_fetched_then_unchanged(v2, api_site, monkeypatch):  # noqa: F811
    source = _list_source(monkeypatch, _file(_build(), _build('invented-gate')), None)

    first = validate(_fetch(v2), LIST_OP, '200')
    data = first.json['data']
    assert (data['result'], data['message'], data['builds']) == ('fetched', 'The list has 2 builds.', 2)
    assert first.json['event_id'] is None and first.json['undo_url'] is None
    assert len(source.calls) == 1

    second = validate(_fetch(v2), LIST_OP, '200')
    data = second.json['data']
    assert (data['result'], data['message'], data['builds']) == ('unchanged', 'The list is up to date.', 2)
    assert len(source.calls) == 2


@pytest.mark.parametrize('reply, stored, detail', [
    (OmrHttpStatus(500), True, 'GitHub did not answer. The stored list stays.'),
    (OmrHttpStatus(500), False, 'GitHub did not answer. There is no list yet.'),
    (OmrHttpStatus(404), False, 'There is no list yet.'),
])
def test_a_failed_fetch_is_502_and_keeps_the_stored_list(v2, api_site, monkeypatch, reply, stored, detail):  # noqa: F811
    path = api_site.root / site_builds.LIST_FILE
    if not stored:
        path.unlink()
    before = path.read_bytes() if stored else None
    source = _list_source(monkeypatch, reply)

    response = validate(_fetch(v2), LIST_OP, '502')
    _assert_problem(response, 502, 'source_error', detail)
    assert len(source.calls) == 1
    assert (path.read_bytes() if path.exists() else None) == before


def test_fetching_the_list_switched_off_is_424_and_read_only_is_403_without_request(v2, api_site, monkeypatch):  # noqa: F811
    source = _list_source(monkeypatch)

    monkeypatch.setenv('BW_OMR_FETCH', '0')
    _assert_problem(_fetch(v2), 424, 'source_disabled', site_builds.FETCH_OFF)

    monkeypatch.setenv('BW_OMR_FETCH', '1')
    monkeypatch.setenv('BW_READ_ONLY', '1')
    _assert_problem(validate(_fetch(v2), LIST_OP, '403'), 403, 'read_only_instance')

    assert source.calls == []


def test_a_read_token_cannot_fetch_the_list(v2, api_site, pair, monkeypatch):  # noqa: F811
    source = _list_source(monkeypatch)
    response = validate(_fetch(v2, token=stored_token(pair, ['read'])), LIST_OP, '403')
    _assert_problem(response, 403, 'forbidden')
    assert source.calls == []


def test_the_same_key_fetches_the_list_once(v2, api_site, monkeypatch):  # noqa: F811
    source = _list_source(monkeypatch, _file(_build()))
    first = validate(_fetch(v2, key='site-list-once'), LIST_OP, '200')
    again = validate(_fetch(v2, key='site-list-once'), LIST_OP, '200')
    assert again.json == dict(first.json, idempotent_replay=True)
    assert len(source.calls) == 1


def test_mcp_fetches_the_list_without_an_address(app4, v2, api_site, monkeypatch):  # noqa: F811
    source = _list_source(monkeypatch, _file(_build(), _build('invented-gate')))
    adapter = Adapter(InProcessClient(app4, BOOTSTRAP), allow_write=True)
    result = adapter.call_tool('fetch_site_builds', {})
    assert not result.is_error, result.content
    text = result.content[0].text
    assert 'http' not in text and 'io_url' not in text and '/files/' not in text
    data = json.loads(text)['data']
    assert (data['result'], data['builds']) == ('fetched', 2)
    assert len(source.calls) == 1


def test_get_site_builds_of_a_set_sends_no_request_for_the_list(v2, api_site, monkeypatch):  # noqa: F811
    source = _list_source(monkeypatch)
    response = validate(call(v2, SITE_BUILDS), GET_OP, '200')
    assert len(response.json['data']['builds']) == 1
    assert source.calls == []


def test_get_returns_every_state_in_list_order_without_requests_or_writes(v2, api_site, pair, monkeypatch):  # noqa: F811
    builds = [
        _build('loaded-b', name='Loaded', sets=[NUMBER]),
        _build('file-b', name='File', sets=[NUMBER]),
        _build('locked-b', name='Locked', sets=[NUMBER]),
        _build('gone-b', name='Gone', sets=[NUMBER]),
        _build('pdf-b', name='Pdf', io_url=None, pdf=True, sets=[NUMBER]),
        _build('none-b', name='None', io_url=None, pdf=False, builder=None, sets=[NUMBER]),
        _build('elsewhere', name='Elsewhere', sets=['1000-2']),
    ]
    _seed(monkeypatch, api_site, *builds)
    _use(monkeypatch, _io(), _set_flag_bit(_io()), OmrHttpStatus(404))
    model_id = validate(_post_build(v2, {'page': f'{SITE}/builds/loaded-b'}), POST_OP, '201').json['data']['id']
    validate(_post_build(v2, {'page': f'{SITE}/builds/locked-b'}), POST_OP, '422')
    validate(_post_build(v2, {'page': f'{SITE}/builds/gone-b'}), POST_OP, '422')

    files = _use(monkeypatch)
    before = _state_snapshot(pair)
    response = validate(call(v2, SITE_BUILDS), GET_OP, '200')
    _assert_no_file_address(response, *(b['io_url'] for b in builds if b['io_url']))
    assert files.calls == []
    assert _state_snapshot(pair) == before

    data = response.json['data']
    assert data['credit'] == site_builds.CREDIT
    assert [set(item) for item in data['builds']] == [BUILD_KEYS] * 6
    assert [(item['name'], item['state'], item['model_id'], item['can_load']) for item in data['builds']] == [
        ('Loaded', 'loaded', model_id, False),
        ('File', 'file', None, True),
        ('Locked', 'locked', None, False),
        ('Gone', 'gone', None, False),
        ('Pdf', 'pdf', None, False),
        ('None', 'none', None, False),
    ]


def test_get_returns_empty_list_without_builds_or_list(v2, api_site, monkeypatch):  # noqa: F811
    _seed(monkeypatch, api_site, _build('elsewhere', sets=['1000-2']))
    files = _use(monkeypatch)
    response = validate(call(v2, SITE_BUILDS), GET_OP, '200')
    _assert_no_file_address(response)
    assert response.json['data'] == {'builds': [], 'credit': site_builds.CREDIT}

    omr_list.reset()
    (api_site.root / 'data' / 'site-builds' / 'list.json').unlink()
    response = validate(call(v2, SITE_BUILDS), GET_OP, '200')
    assert response.json['data'] == {'builds': [], 'credit': site_builds.CREDIT}
    assert files.calls == []


def test_unknown_set_is_404_on_get_and_post(v2, api_site, monkeypatch):  # noqa: F811
    files = _use(monkeypatch)
    path = '/sets/by-number/999999-1/site-builds'
    _assert_no_file_address(validate(call(v2, path), GET_OP, '404'))
    _assert_no_file_address(validate(_post_build(v2, path=path), POST_OP, '404'))
    assert files.calls == []


@pytest.mark.parametrize('name, value', [('BW_OMR_FETCH', '0'), ('BW_READ_ONLY', '1')])
def test_can_load_is_false_when_fetching_off_or_read_only_and_asked_once(v2, api_site, monkeypatch, name, value):  # noqa: F811
    _seed(monkeypatch, api_site, _build('one', sets=[NUMBER]), _build('two', sets=[NUMBER]))
    files = _use(monkeypatch)
    calls = []
    real = site_builds.loading_allowed

    def spy():
        result = real()
        calls.append(result)
        return result

    monkeypatch.setattr(site_builds, 'loading_allowed', spy)
    monkeypatch.setenv(name, value)
    response = validate(call(v2, SITE_BUILDS), GET_OP, '200')
    _assert_no_file_address(response)
    assert calls == [False]
    assert [(item['state'], item['can_load']) for item in response.json['data']['builds']] == [('file', False), ('file', False)]
    assert files.calls == []


def test_post_loads_model_undoes_returns_200_when_loaded_and_replays_same_key(v2, api_site, pair, monkeypatch):  # noqa: F811
    files = _use(monkeypatch, _io())
    created = validate(_post_build(v2, key='site-build-first'), POST_OP, '201')
    _assert_no_file_address(created)
    entry = created.json['data']
    model_id = entry['id']
    event_id = created.json['event_id']
    assert entry == {
        'id': model_id, 'name': 'Invented Tower', 'builder': 'Testa Builder', 'licence': 'CC BY 4.0',
        'link': PAGE, 'file_name': 'invented-tower.io', 'state': 'pending', 'removed': False,
    }
    assert event_id == events(pair, OWN_EVENTS)[-1]['id']
    assert created.json['undo_url'] == f'/api/v2/events/{event_id}/undo'
    assert files.calls == [(FILE, 5 * MB)]

    replayed = validate(_post_build(v2, key='site-build-first'), POST_OP, '201')
    _assert_no_file_address(replayed)
    assert replayed.json['idempotent_replay'] is True
    assert replayed.json['data']['id'] == model_id
    assert replayed.json['event_id'] == event_id

    again = validate(_post_build(v2, key='site-build-second'), POST_OP, '200')
    _assert_no_file_address(again)
    assert again.json['data'] == entry
    assert again.json['event_id'] is None
    assert again.json['undo_url'] is None
    assert len(files.calls) == 1
    assert len(events(pair, OWN_EVENTS)) == 1
    assert len(rows(pair, 'SELECT id FROM main.set_model')) == 1

    undone = write(v2, created.json['undo_url'].removeprefix('/api/v2'))
    assert undone.status_code == 200 and undone.json['data']['already_undone'] is False
    listed = validate(call(v2, SITE_BUILDS), GET_OP, '200').json['data']['builds']
    assert [(item['state'], item['model_id'], item['can_load']) for item in listed] == [('file', None, True)]


@pytest.mark.parametrize('page', [f'{SITE}/builds/elsewhere', f'{SITE}/builds/unknown', f'{SITE}/builds/pdf-only'])
def test_wrong_page_is_404_without_request(v2, api_site, pair, monkeypatch, page):  # noqa: F811
    _seed(monkeypatch, api_site, _build(sets=[NUMBER]), _build('elsewhere', sets=['1000-2']), _build('pdf-only', io_url=None, sets=[NUMBER]))
    files = _use(monkeypatch)
    before = _state_snapshot(pair)
    response = validate(_post_build(v2, {'page': page}), POST_OP, '404')
    _assert_no_file_address(response)
    assert files.calls == []
    assert _state_snapshot(pair) == before


def test_missing_page_is_422_without_request(v2, api_site, pair, monkeypatch):  # noqa: F811
    files = _use(monkeypatch)
    before = _state_snapshot(pair)
    response = validate(_post_build(v2, {}), POST_OP, '422')
    _assert_no_file_address(response)
    assert response.json['code'] == 'validation_failed'
    assert files.calls == []
    assert _state_snapshot(pair) == before


def test_extra_address_field_is_422_without_request(v2, api_site, pair, monkeypatch):  # noqa: F811
    files = _use(monkeypatch)
    before = _state_snapshot(pair)
    response = validate(_post_build(v2, {'page': PAGE, 'io_url': 'https://evil.test/other.io'}), POST_OP, '422')
    # The validation error names the rejected request field itself, never any stored address.
    _assert_no_file_address(response, 'https://evil.test/other.io', check_io_url=False)
    assert response.json['code'] == 'validation_failed'
    assert files.calls == []
    assert _state_snapshot(pair) == before


@pytest.mark.parametrize('reply, status, code, text', [
    (_set_flag_bit(_io()), 422, 'site_build_locked', site_builds.LOCKED_WITH_PDF),
    (omr_source.OverLimit('Response exceeds the download limit'), 422, 'site_build_too_large', site_builds.TOO_LARGE),
    (b'not a zip', 422, 'site_build_unreadable', UNREADABLE),
    (OmrHttpStatus(404), 422, 'site_build_gone', GONE),
    (OmrHttpStatus(500), 502, 'site_build_no_answer', NO_ANSWER),
])
def test_refused_downloads_return_status_and_code_without_file_address(v2, api_site, pair, monkeypatch, reply, status, code, text):  # noqa: F811
    files = _use(monkeypatch, reply)
    before = _state_snapshot(pair)
    response = _post_build(v2)
    if status == 422:
        validate(response, POST_OP, '422')
    _assert_problem(response, status, code, text)
    _assert_no_file_address(response)
    assert files.calls == [(FILE, 5 * MB)]
    assert _state_snapshot(pair) == before


def test_same_file_is_409_without_file_address(v2, api_site, pair, monkeypatch):  # noqa: F811
    content = _io()
    own_models.add(api_site.db, api_site.root, api_site.item, content, 'castle.io', link=LINK, **AS)
    files = _use(monkeypatch, content)
    before = _state_snapshot(pair)
    response = validate(_post_build(v2), POST_OP, '409')
    _assert_problem(response, 409, 'site_build_same_file', 'This file is already on this set as "Castle".')
    _assert_no_file_address(response)
    assert len(files.calls) == 1
    assert _state_snapshot(pair) == before


def test_missing_parts_library_is_422_without_request(v2, api_site, pair, monkeypatch):  # noqa: F811
    monkeypatch.setattr(model_parts.ldraw_library, 'current', lambda paths: None)
    files = _use(monkeypatch, _io())
    before = _state_snapshot(pair)
    response = validate(_post_build(v2), POST_OP, '422')
    _assert_problem(response, 422, 'parts_library_missing', site_builds.NO_PARTS_LIBRARY)
    _assert_no_file_address(response)
    assert files.calls == []
    assert _state_snapshot(pair) == before


def test_fetching_off_is_424_and_read_only_is_403_without_request(v2, api_site, pair, monkeypatch):  # noqa: F811
    files = _use(monkeypatch, _io())
    before = _state_snapshot(pair)

    monkeypatch.setenv('BW_OMR_FETCH', '0')
    response = _post_build(v2)
    _assert_problem(response, 424, 'source_disabled', site_builds.SWITCHED_OFF)
    _assert_no_file_address(response)

    monkeypatch.setenv('BW_OMR_FETCH', '1')
    monkeypatch.setenv('BW_READ_ONLY', '1')
    response = validate(_post_build(v2), POST_OP, '403')
    _assert_problem(response, 403, 'read_only_instance')
    _assert_no_file_address(response)

    assert files.calls == []
    assert _state_snapshot(pair) == before


def test_read_token_gets_403_on_post(v2, api_site, pair, monkeypatch):  # noqa: F811
    files = _use(monkeypatch, _io())
    before = _state_snapshot(pair)
    response = validate(_post_build(v2, token=stored_token(pair, ['read'])), POST_OP, '403')
    _assert_no_file_address(response)
    assert files.calls == []
    assert _state_snapshot(pair) == before


def test_patch_refuses_builder_and_link_changes_but_allows_name_and_licence(v2, api_site, monkeypatch):  # noqa: F811
    _use(monkeypatch, _io())
    model_id = validate(_post_build(v2), POST_OP, '201').json['data']['id']
    path = f'{MODELS}/{model_id}'

    for body in ({'builder': 'Ben'}, {'link': LINK}):
        refused = validate(write(v2, path, 'patch', body=body), PATCH, '422')
        assert refused.json['detail'] == FIXED

    same = validate(write(v2, path, 'patch', body={'builder': 'Testa Builder', 'link': PAGE}), PATCH, '200')
    assert same.json['event_id'] is None

    changed = validate(write(v2, path, 'patch', body={'name': 'New Gate', 'licence': 'Own words'}), PATCH, '200')
    assert changed.json['data']['name'] == 'New Gate'
    assert changed.json['data']['licence'] == 'Own words'
    assert changed.json['data']['builder'] == 'Testa Builder'
    assert changed.json['data']['link'] == PAGE


def test_mcp_tools_list_and_load_site_build(app4, v2, api_site, monkeypatch):  # noqa: F811
    files = _use(monkeypatch, _io())
    adapter = Adapter(InProcessClient(app4, BOOTSTRAP), allow_write=True)

    listed = adapter.call_tool('get_set_site_builds', {'no': NUMBER})
    assert not listed.is_error, listed.content
    text = listed.content[0].text
    assert 'io_url' not in text and FILE not in text and '/files/' not in text
    data = json.loads(text)
    assert data['credit'] == site_builds.CREDIT
    assert [(item['page'], item['state'], item['can_load']) for item in data['builds']] == [(PAGE, 'file', True)]
    assert files.calls == []

    loaded = adapter.call_tool('load_site_build', {'no': NUMBER, 'page': PAGE})
    assert not loaded.is_error, loaded.content
    text = loaded.content[0].text
    assert 'io_url' not in text and FILE not in text and '/files/' not in text
    body = json.loads(text)
    assert body['event_id'] is not None
    assert body['data']['builder'] == 'Testa Builder'
    assert body['data']['link'] == PAGE
    assert files.calls == [(FILE, 5 * MB)]
