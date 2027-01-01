"""#2053: duplicate sets in API v2 and the MCP: the list and "keep both". Every answer is validated against `openapi-v2.yaml`. Invented data."""
import json

import pytest

from brickwork.core.mcp import Adapter
from brickwork.core.mcp.client import InProcessClient
from tests.api2 import BOOTSTRAP, PREFIX, call, events, row, stored_token, v2, validate, write  # noqa: F401
from tests.api2 import app4, coll, pair, world  # noqa: F401

ONE_COPY = 'This set has only one copy'
COPY_KEYS = {'id', 'label', 'build_state', 'parts_check', 'condition', 'storage_id', 'storage_name', 'purchase_location_id',
             'purchase_location_name', 'purchase_price', 'purchase_currency', 'purchase_date', 'note', 'created_at'}
CHECK_KEYS = {'completeness', 'checked', 'unfinished', 'missing_parts', 'missing_figures', 'damaged', 'lent', 'found', 'total'}


@pytest.fixture
def adapter(app4, v2, world):
    return Adapter(InProcessClient(app4, BOOTSTRAP), allow_write=True)


def stored(pair, copy_id):
    return row(pair, 'SELECT * FROM main.copy WHERE id=?', (copy_id,))


def all_stored(pair, w):
    return [stored(pair, i) for i in (w.copy_a, w.copy_b, w.copy_c)]


def newest(pair):
    return row(pair, 'SELECT coalesce(max(id), 0) AS id FROM main.event')['id']


def since(pair, event_id):
    """The events after `event_id` but the API's own replay records."""
    return [e for e in events(pair, 'id>?', (event_id,)) if e['entity_kind'] != 'bw_api']


def undo(v2, response):
    assert response.json['undo_url'] == f"{PREFIX}/events/{response.json['event_id']}/undo"
    undone = write(v2, response.json['undo_url'].removeprefix(PREFIX))
    validate(undone, 'post_events_by_id_undo')


def payload(result):
    return json.loads(result.content[0].text)


def single(pair, w):
    """The item id of the set with one copy."""
    return row(pair, 'SELECT item_id FROM main.copy WHERE id=?', (w.copy_c,))['item_id']


def listed(v2, **query):
    response = call(v2, '/duplicates', query_string=query)
    validate(response, 'get_duplicates')
    return response.json['data']


def keep_path(item_id):
    return f'/duplicates/{item_id}/keep'


def kept(v2, item_id, **kwargs):
    response = write(v2, keep_path(item_id), **kwargs)
    validate(response, 'post_duplicates_by_id_keep')
    return response


# ---------- the list ----------

def test_the_list_names_the_set_and_both_copies(v2, world):
    response = call(v2, '/duplicates')
    validate(response, 'get_duplicates')
    [found] = response.json['data']
    assert set(found) == {'item', 'live_copies', 'kept', 'copies'}
    assert (found['item']['id'], found['live_copies'], found['kept']) == (world.keep, 2, False)
    copies = {c['id']: c for c in found['copies']}
    assert set(copies) == {world.copy_a, world.copy_b}
    assert all(set(c) == COPY_KEYS and set(c['parts_check']) == CHECK_KEYS for c in found['copies'])
    a, b = copies[world.copy_a], copies[world.copy_b]
    assert (a['condition'], a['storage_id'], a['storage_name'], a['purchase_location_id'], a['purchase_location_name']) == (
        'used', world.shelf, 'Shelf A', world.shop, 'Shop')
    assert (a['purchase_price'], a['purchase_currency'], a['purchase_date'], a['note']) == ('12.50', 'EUR', '2024-05-01', 'Flea market')
    assert (a['parts_check']['completeness'], a['parts_check']['missing_parts']) == ('incomplete', 1)
    assert (b['condition'], b['build_state']) == ('new', 'sealed')
    assert 'kept_copies' not in response.get_data(as_text=True)


def test_a_copy_of_the_list_says_what_the_copy_itself_says(v2, world):
    [found] = listed(v2)
    for copy in found['copies']:
        one = call(v2, f"/copies/{copy['id']}")
        validate(one, 'get_copies_by_id')
        for name in ('condition', 'storage_id', 'purchase_location_id', 'purchase_price', 'purchase_currency', 'purchase_date', 'note'):
            assert copy[name] == one.json['data'][name], name


def test_an_archived_copy_does_not_count(v2, world):
    assert write(v2, f'/copies/{world.copy_b}', 'delete').status_code == 200
    assert listed(v2) == []
    assert listed(v2, include_kept='true') == []


# ---------- keep ----------

def test_keep_is_one_event_takes_the_set_off_the_list_and_undo_brings_it_back(v2, world, pair):
    before, last = all_stored(pair, world), newest(pair)
    done = kept(v2, world.keep, body={})
    data = done.json['data']
    assert (data['item']['id'], data['live_copies'], data['changed'], data['dry_run']) == (world.keep, 2, [world.copy_a, world.copy_b], False)
    assert done.json['event_id'] and [e['id'] for e in since(pair, last)] == [done.json['event_id']]
    assert listed(v2) == []
    [found] = listed(v2, include_kept='true')
    assert (found['item']['id'], found['kept']) == (world.keep, True)
    undo(v2, done)
    assert all_stored(pair, world) == before
    assert [s['item']['id'] for s in listed(v2)] == [world.keep]


def test_another_copy_brings_a_kept_set_back(v2, coll, world):
    kept(v2, world.keep)
    assert listed(v2) == []
    coll.add_copy('1000-1')
    [found] = listed(v2)
    assert (found['item']['id'], found['live_copies'], found['kept']) == (world.keep, 3, False)


def test_a_set_that_is_kept_already_writes_nothing(v2, world, pair):
    kept(v2, world.keep)
    before, last = all_stored(pair, world), newest(pair)
    again = kept(v2, world.keep)
    assert again.json['event_id'] is None and again.json['undo_url'] is None and again.json['data']['changed'] == []
    assert since(pair, last) == [] and all_stored(pair, world) == before


def test_the_same_key_replays(v2, world, pair):
    first = kept(v2, world.keep, key='keep-1')
    after, count = all_stored(pair, world), len(events(pair))
    again = kept(v2, world.keep, key='keep-1')
    assert first.json['idempotent_replay'] is False and again.json['idempotent_replay'] is True
    assert again.json['data'] == first.json['data'] and again.json['event_id'] == first.json['event_id']
    assert all_stored(pair, world) == after and len(events(pair)) == count


def test_a_dry_run_names_the_copies_and_writes_nothing(v2, world, pair):
    before, last, count = all_stored(pair, world), newest(pair), len(events(pair))
    preview = kept(v2, world.keep, body={'dry_run': True})
    assert preview.json['event_id'] is None and preview.json['undo_url'] is None
    assert preview.json['data']['changed'] == [world.copy_a, world.copy_b] and preview.json['data']['dry_run'] is True
    assert all_stored(pair, world) == before and since(pair, last) == [] and len(events(pair)) == count     # no replay record either
    assert [s['item']['id'] for s in listed(v2)] == [world.keep]


def test_no_body_is_fine_and_an_unknown_member_is_422(v2, world, pair):
    before, count = all_stored(pair, world), len(events(pair))
    assert write(v2, keep_path(world.keep), body={'nope': True}).status_code == 422
    assert all_stored(pair, world) == before and len(events(pair)) == count
    assert kept(v2, world.keep).json['data']['dry_run'] is False


# ---------- refusals ----------

def test_a_set_with_one_copy_or_none_is_422(v2, world, pair):
    before, count = all_stored(pair, world), len(events(pair))
    refused = write(v2, keep_path(single(pair, world)))
    assert refused.status_code == 422 and ONE_COPY in refused.json['detail']
    assert write(v2, keep_path(world.gate)).status_code == 422
    assert all_stored(pair, world) == before and len(events(pair)) == count


@pytest.mark.parametrize('item', ['99999999', '0', 'abc', '9' * 30])
def test_an_id_that_names_no_item_is_404(v2, world, pair, item):
    before, count = all_stored(pair, world), len(events(pair))
    assert write(v2, keep_path(item)).status_code == 404
    assert all_stored(pair, world) == before and len(events(pair)) == count


def test_keep_needs_an_idempotency_key(v2, world, pair):
    before, count = all_stored(pair, world), len(events(pair))
    refused = write(v2, keep_path(world.keep), key=False)
    assert refused.status_code == 428 and refused.json['code'] == 'idempotency_key_required'
    assert all_stored(pair, world) == before and len(events(pair)) == count


def test_a_merged_item_is_409_with_the_survivor(v2, coll, world, pair):
    loser = coll.local('set', 'Doubled', born_key='7001-1')
    assert write(v2, f'/items/{loser}/merge', body={'survivor': {'id': world.keep}}).status_code == 200
    before, count = all_stored(pair, world), len(events(pair))
    refused = write(v2, keep_path(loser))
    assert refused.status_code == 409 and refused.json['code'] == 'merged' and refused.json['survivor'] == world.keep
    assert all_stored(pair, world) == before and len(events(pair)) == count


# ---------- paging ----------

def test_the_list_is_paged_and_reversed(v2, coll, world, pair):
    coll.add_copy('2070-1')
    whole = [s['item']['id'] for s in listed(v2)]
    assert sorted(whole) == sorted([world.keep, single(pair, world)])
    first = call(v2, '/duplicates?limit=1')
    validate(first, 'get_duplicates')
    cursor = first.json['page']['next_cursor']
    assert cursor
    second = listed(v2, limit=1, cursor=cursor)
    assert [s['item']['id'] for s in first.json['data'] + second] == whole
    assert [s['item']['id'] for s in listed(v2, direction='desc')] == whole[::-1]


@pytest.mark.parametrize('direction', ['asc', 'desc'])
def test_a_set_kept_between_two_pages_hides_no_other_set(v2, coll, world, direction):
    coll.add_copy('2070-1')
    first, second = [s['item']['id'] for s in listed(v2, direction=direction)]
    page = call(v2, f'/duplicates?limit=1&direction={direction}')
    assert [s['item']['id'] for s in page.json['data']] == [first]
    kept(v2, first)
    assert [s['item']['id'] for s in listed(v2, limit=1, direction=direction, cursor=page.json['page']['next_cursor'])] == [second]


@pytest.mark.parametrize('query', ['include_kept=maybe', 'synthetic_unknown=x'])
def test_a_wrong_query_is_400(v2, world, query):
    refused = call(v2, '/duplicates?' + query)
    assert refused.status_code == 400 and refused.json['code'] == 'unknown_filter'


# ---------- who may ----------

def test_a_read_token_lists_but_cannot_keep_and_no_token_gets_nothing(v2, world, pair):
    reader = stored_token(pair, ['read'])
    before, count = all_stored(pair, world), len(events(pair))
    assert call(v2, '/duplicates', token=reader).status_code == 200
    assert write(v2, keep_path(world.keep), token=reader).status_code == 403
    assert call(v2, '/duplicates', token=None).status_code == 401
    assert write(v2, keep_path(world.keep), token=None).status_code == 401
    assert all_stored(pair, world) == before and len(events(pair)) == count


def test_a_read_only_instance_refuses_keep(v2, world, pair, monkeypatch):
    monkeypatch.setenv('BW_READ_ONLY', '1')
    before, count = all_stored(pair, world), len(events(pair))
    refused = write(v2, keep_path(world.keep))
    assert refused.status_code == 403 and refused.json['code'] == 'read_only_instance'
    assert all_stored(pair, world) == before and len(events(pair)) == count


# ---------- the MCP ----------

def test_the_tools_list_preview_keep_and_undo(adapter, world, pair):
    found = adapter.call_tool('list_duplicates', {})
    assert not found.is_error, payload(found)
    assert [s['item']['id'] for s in payload(found)['data']] == [world.keep]
    before = all_stored(pair, world)
    preview = adapter.call_tool('keep_duplicates', {'kind': 'set', 'no': '1000-1', 'dry_run': True})
    assert not preview.is_error, payload(preview)
    assert payload(preview)['event_id'] is None and payload(preview)['data']['changed'] == [world.copy_a, world.copy_b]
    assert all_stored(pair, world) == before
    done = adapter.call_tool('keep_duplicates', {'kind': 'set', 'no': '1000-1'})
    assert not done.is_error, payload(done)
    assert payload(done)['event_id'] and payload(adapter.call_tool('list_duplicates', {}))['data'] == []
    undone = adapter.call_tool('undo_event', {'id': payload(done)['event_id']})
    assert not undone.is_error, payload(undone)
    assert all_stored(pair, world) == before
