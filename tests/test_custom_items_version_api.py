"""#1876: over the API, a new version of a custom set's parts list is compared and imported."""
import io
from pathlib import Path

import pytest

from brickwork import limits
from brickwork.core import custom_items, custom_version
from tests.api2 import (app4, call, coll, events, pair, row, rows, stored_token, v2, validate,  # noqa: F401
                        wire, world, write, PREFIX)

IMPORT = 'post_custom_sets_by_id_versions'
COMPARE = 'post_custom_sets_by_id_versions_preview'
# one line that is found (3001 in red), one that nobody knows
OLD = b'Part,Color,Quantity\n3001,4,5\nnothing-1,4,3\n'
NEW = b'Part,Color,Quantity\n3001,4,2\nnothing-1,4,3\n'
OTHER = b'Part,Color,Quantity\n3001,4,7\nnothing-1,4,3\n'
SAME = 'This is the parts list Harbour already has. Nothing was changed.'


# ---------- helpers ----------

def _create(client, parts=OLD, name='Harbour', number='MOC-100'):
    """A custom set, with a parts list unless `parts` is None: `dict(item, copy, event)`."""
    data = {'name': name, 'number': number}
    if parts is not None:
        data['parts_file'] = (io.BytesIO(parts), 'parts.csv')
    response = call(client, '/custom-sets', 'post', data=data, content_type='multipart/form-data')
    assert response.status_code == 201, response.get_data(as_text=True)
    found = response.json['data']
    return dict(item=found['item_id'], copy=found['copy_id'], event=response.json['event_id'])


@pytest.fixture
def made(v2, world):  # noqa: F811
    return _create(v2)


def _send(client, path, content=NEW, name='parts.csv', key=True, **fields):
    """A multipart post under an Idempotency-Key; `content=None` sends no file. A field that is None is left out."""
    data = {k: str(v) for k, v in fields.items() if v is not None}
    if content is not None:
        data['parts_file'] = (io.BytesIO(content), name)
    return write(client, path, key=key, data=data, content_type='multipart/form-data')


def _import(client, item, content=NEW, **kwargs):
    return _send(client, f'/custom-sets/{item}/versions', content, **kwargs)


def _compare(client, item, content=NEW, **kwargs):
    return _send(client, f'/custom-sets/{item}/versions/preview', content, **kwargs)


def _ok(response, status=200):
    assert response.status_code == status, response.get_data(as_text=True)[:500]
    return response


def _latest(pair, item):  # noqa: F811
    found = row(pair, 'SELECT id FROM main.custom_item_version WHERE item_id=? AND is_latest=1', (item,))
    return None if found is None else found['id']


def _all(pair):  # noqa: F811
    """Every table of the collection; the tokens are left out, their use is noted on each request."""
    names = [r['name'] for r in rows(pair, "SELECT name FROM main.sqlite_master WHERE type='table' ORDER BY name")]
    return {name: rows(pair, f'SELECT * FROM main."{name}"') for name in names
            if name != 'api_token' and not name.startswith('sqlite_')}


def _pieces(pair, world, copy_id):  # noqa: F811
    return row(pair, '''SELECT coalesce(sum(quantity), 0) AS n FROM main.copy_part
                        WHERE copy_id=? AND item_id=? AND color_id=? AND retired_at IS NULL''', (copy_id, world.brick, world.red))['n']


def _loose(pair, world):  # noqa: F811
    return row(pair, '''SELECT coalesce(sum(quantity), 0) AS n FROM main.stock
                        WHERE item_id=? AND color_id=? AND archived_at IS NULL''', (world.brick, world.red))['n']


# ---------- compare and import ----------

def test_the_comparison_writes_nothing_and_its_copies_are_those_of_the_import(v2, pair, made):  # noqa: F811
    before = _all(pair)
    compared = _compare(v2, made['item'])
    validate(compared, COMPARE)
    assert _all(pair) == before
    found = compared.json['data']
    assert found['base_version_id'] == _latest(pair, made['item'])
    assert [x['copy_id'] for x in found['copies']] == [made['copy']]
    imported = _import(v2, made['item'], base_version_id=found['base_version_id'])
    validate(imported, IMPORT, '201')
    assert imported.json['data']['copies'] == found['copies']


def test_an_import_brings_the_copy_along_and_its_undo_puts_it_back(v2, world, pair, made):  # noqa: F811
    old, last = _latest(pair, made['item']), events(pair)[-1]['id']
    had, loose = _pieces(pair, world, made['copy']), _loose(pair, world)
    assert had == 5
    response = _import(v2, made['item'], base_version_id=old)
    validate(response, IMPORT, '201')
    data = response.json['data']
    assert data['item_id'] == made['item'] and data['version_id'] == _latest(pair, made['item']) != old
    [copy] = data['copies']
    assert (copy['copy_id'], copy['usable'], copy['damaged']) == (made['copy'], 3, 0)
    assert _pieces(pair, world, made['copy']) == 2
    assert _loose(pair, world) == loose + 3
    [event] = events(pair, "entity_kind<>'bw_api' AND id>?", (last,))
    assert response.json['event_id'] == event['id']
    assert response.json['undo_url'] == f"{PREFIX}/events/{event['id']}/undo"
    _ok(write(v2, response.json['undo_url'].removeprefix(PREFIX)))
    assert _latest(pair, made['item']) == old
    assert _pieces(pair, world, made['copy']) == had
    assert _loose(pair, world) == loose


def test_a_set_without_a_list_takes_one_without_a_base_version(v2, world, pair):  # noqa: F811
    bare = _create(v2, parts=None)
    compared = _compare(v2, bare['item'], OLD)
    validate(compared, COMPARE)
    assert compared.json['data']['base_version_id'] is None
    response = _import(v2, bare['item'], OLD)
    validate(response, IMPORT, '201')
    assert response.json['data']['version_id'] == _latest(pair, bare['item'])
    assert _pieces(pair, world, bare['copy']) == 5


def test_a_set_with_a_list_needs_the_base_version(v2, pair, made):  # noqa: F811
    before = _all(pair)
    response = _import(v2, made['item'])
    assert response.status_code == 409, response.get_data(as_text=True)
    assert _all(pair) == before


def test_a_comparison_that_is_stale_is_409(v2, pair, made):  # noqa: F811
    base = _ok(_compare(v2, made['item'])).json['data']['base_version_id']
    _ok(_import(v2, made['item'], OTHER, base_version_id=base), 201)
    before = _all(pair)
    response = _import(v2, made['item'], base_version_id=base)
    assert response.status_code == 409, response.get_data(as_text=True)
    assert 'Compare again' in response.get_data(as_text=True)
    assert _all(pair) == before


@pytest.mark.parametrize('send', [_import, _compare])
def test_the_same_file_is_409(v2, pair, made, send):  # noqa: F811
    base = _latest(pair, made['item']) if send is _import else None
    before = _all(pair)
    response = send(v2, made['item'], OLD, base_version_id=base)
    assert response.status_code == 409, response.get_data(as_text=True)
    assert SAME in response.get_data(as_text=True)
    assert _all(pair) == before


@pytest.mark.parametrize('send', [_import, _compare])
def test_a_sealed_copy_that_would_change_is_409(v2, pair, made, send):  # noqa: F811
    [copy] = _ok(_compare(v2, made['item'])).json['data']['copies']      # its label is the one the refusal names
    label = copy['label']
    _ok(call(v2, f"/copies/{made['copy']}", 'patch', json={'completeness': 'sealed'}))
    base = _latest(pair, made['item']) if send is _import else None
    before = _all(pair)
    response = send(v2, made['item'], base_version_id=base)
    assert response.status_code == 409, response.get_data(as_text=True)
    assert custom_version.SEALED.format(copy=label) in response.get_data(as_text=True)
    assert _all(pair) == before


def test_the_same_key_replays_and_another_file_under_it_is_409(v2, pair, made):  # noqa: F811
    base = _latest(pair, made['item'])
    first = _ok(_import(v2, made['item'], key='k-version-once', base_version_id=base), 201)
    before = _all(pair)
    again = _ok(_import(v2, made['item'], key='k-version-once', base_version_id=base), 201)
    assert again.json == {**first.json, 'idempotent_replay': True}
    assert _all(pair) == before
    other = _import(v2, made['item'], OTHER, key='k-version-once', base_version_id=base)
    assert other.status_code == 409 and other.json['code'] == 'idempotency_conflict', other.get_data(as_text=True)
    assert _all(pair) == before


# ---------- choices ----------

def _inferred(monkeypatch):
    """No number counts as the item's own, so the one item found is a suggestion to confirm."""
    monkeypatch.setattr(custom_items, '_own_number', lambda *args: False)


def test_a_confirmed_line_reaches_the_copy(v2, world, pair, monkeypatch):  # noqa: F811
    bare = _create(v2, parts=None)
    _inferred(monkeypatch)
    found = _ok(_compare(v2, bare['item'], OLD)).json['data']
    [line] = found['to_confirm']['entries']
    choices = f'[{{"position": {line["position"]}, "answer": "confirm"}}]'
    assert _pieces(pair, world, bare['copy']) == 0
    _ok(_import(v2, bare['item'], OLD, choices=choices, parts_digest=found['digest']), 201)
    assert _pieces(pair, world, bare['copy']) == 5


@pytest.mark.parametrize('send', [_import, _compare])
@pytest.mark.parametrize('digest, status', [(None, 422), ('0' * 64, 409)])
def test_choices_need_the_digest_of_this_file(v2, pair, monkeypatch, send, digest, status):  # noqa: F811
    bare = _create(v2, parts=None)
    _inferred(monkeypatch)
    before = _all(pair)
    response = send(v2, bare['item'], OLD, choices='[{"position": 0, "answer": "confirm"}]', parts_digest=digest)
    assert response.status_code == status, response.get_data(as_text=True)
    assert _all(pair) == before


# ---------- what is refused ----------

@pytest.mark.parametrize('value', ['abc', '0', '-1', '1.5', '1' * 30])
def test_a_wrong_base_version_is_422(v2, pair, made, value):  # noqa: F811
    before = _all(pair)
    response = _import(v2, made['item'], base_version_id=value)
    assert response.status_code == 422, response.get_data(as_text=True)
    assert _all(pair) == before


@pytest.mark.parametrize('send', [_import, _compare])
def test_an_unknown_field_and_a_missing_file_are_422(v2, pair, made, send):  # noqa: F811
    before = _all(pair)
    unknown = send(v2, made['item'], colour='red')
    assert unknown.status_code == 422, unknown.get_data(as_text=True)
    missing = send(v2, made['item'], None, parts_digest='x')
    assert missing.status_code == 422, missing.get_data(as_text=True)
    assert _all(pair) == before


@pytest.mark.parametrize('action', ['versions', 'versions/preview'])
def test_a_json_body_is_415(v2, pair, made, action):  # noqa: F811
    before = _all(pair)
    response = write(v2, f"/custom-sets/{made['item']}/{action}", body={'base_version_id': 1})
    assert response.status_code == 415, response.get_data(as_text=True)
    assert _all(pair) == before


@pytest.mark.parametrize('send', [_import, _compare])
@pytest.mark.parametrize('content, name', [(NEW, 'parts.csv'), (b'junk', 'parts.txt')])
def test_another_set_is_404_whatever_is_sent(v2, world, pair, send, content, name):  # noqa: F811
    removed = _create(v2)
    _ok(write(v2, f"/events/{removed['event']}/undo"))
    before = _all(pair)
    for item in (999999999, world.keep, removed['item']):
        response = send(v2, item, content, name=name)
        assert response.status_code == 404, (item, response.get_data(as_text=True))
    assert _all(pair) == before


# ---------- scopes and read-only ----------

def test_both_routes_need_the_write_scope(v2, pair, made):  # noqa: F811
    # making a token records an event of its own, so both are made before the state is taken
    reader = stored_token(pair, ['read'], 'synthetic-read')
    writer = stored_token(pair, ['write'], 'synthetic-write')
    base = _latest(pair, made['item'])
    before = _all(pair)
    for action in ('versions', 'versions/preview'):
        response = write(v2, f"/custom-sets/{made['item']}/{action}", token=reader, content_type='multipart/form-data',
                         data={'parts_file': (io.BytesIO(NEW), 'parts.csv')})
        assert response.status_code == 403, (action, response.get_data(as_text=True))
    assert _all(pair) == before
    for action, fields, status in (('versions/preview', {}, 200), ('versions', {'base_version_id': str(base)}, 201)):
        _ok(write(v2, f"/custom-sets/{made['item']}/{action}", token=writer, content_type='multipart/form-data',
                  data={'parts_file': (io.BytesIO(NEW), 'parts.csv'), **fields}), status)


def test_a_read_only_instance_refuses_the_import(v2, pair, made, monkeypatch):  # noqa: F811
    base = _latest(pair, made['item'])
    monkeypatch.setenv('BW_READ_ONLY', '1')
    before = _all(pair)
    response = _import(v2, made['item'], base_version_id=base)
    assert response.status_code == 403 and response.json['code'] == 'read_only_instance', response.get_data(as_text=True)
    of_a_new_set = _send(v2, '/custom-sets/preview')
    of_a_version = _compare(v2, made['item'])
    for preview in (of_a_new_set, of_a_version):
        assert preview.status_code == 403 and preview.json['code'] == 'read_only_instance', preview.get_data(as_text=True)
    assert _all(pair) == before


# ---------- hostile input ----------

# a backslash is doubled here: the name stands quoted in the part's header, where the server reads two as one
@pytest.mark.parametrize('sent, kept', [('../../<script>alert(1)</script>.csv', 'script>.csv'),
                                        (r'..\\..\\<script>alert(1)</script>.csv', 'script>.csv'),
                                        (r'..\\..\\harbour<b>.csv', 'harbour<b>.csv')])
def test_a_hostile_file_name_is_only_a_name(v2, pair, made, sent, kept):  # noqa: F811
    folder = Path(pair).parent

    def files():
        return sorted(str(p) for p in folder.rglob('*') if not p.name.endswith(('-wal', '-shm', '-journal')))

    base, before = _latest(pair, made['item']), files()
    compared = _compare(v2, made['item'], name=sent)
    validate(compared, COMPARE)
    assert compared.json['data']['file_name'] == kept
    response = _import(v2, made['item'], name=sent, base_version_id=base)
    validate(response, IMPORT, '201')
    stored = row(pair, 'SELECT file_name FROM main.custom_item_version WHERE id=?', (response.json['data']['version_id'],))
    assert stored['file_name'] == kept
    assert files() == before
    assert not [p for above in (folder.parent, folder.parent.parent) for p in above.glob('*.csv')]


@pytest.mark.parametrize('action', ['versions', 'versions/preview'])
def test_the_size_cap(app4, v2, action):  # noqa: F811
    cap = 5 * limits.MB + limits.FRAMING
    for path in (f'{PREFIX}/custom-sets/1/{action}', f'{PREFIX}/custom-sets/1/{action}/'):
        with app4.test_request_context(path, method='POST', content_type='multipart/form-data; boundary=x'):
            assert limits.body_limit() == cap
    response = call(v2, f'/custom-sets/1/{action}', 'post', data=b'x', content_type='multipart/form-data; boundary=x',
                    environ_overrides={'CONTENT_LENGTH': str(cap + 1)})
    assert response.status_code == 413, response.get_data(as_text=True)
