"""#1819: the build state of a copy in API v2 and the MCP: PATCH of one copy, POST of several, the reads, the filter and the sort. Every
answer is validated against `openapi-v2.yaml`. Invented data."""
import json

import pytest

from brickwork.core.mcp import Adapter
from brickwork.core.mcp.client import InProcessClient
from tests.api2 import BOOTSTRAP, CONTRACT, PREFIX, call, events, row, stored_token, v2, validate, write  # noqa: F401
from tests.api2 import app4, coll, pair, world  # noqa: F401

SEALED = 'This copy is sealed'
CHOOSE = 'Choose built, in progress or disassembled'
SETTABLE = ['built', 'in_progress', 'disassembled']
MANY = '/copies/build-state'


@pytest.fixture
def adapter(app4, v2, world):
    return Adapter(InProcessClient(app4, BOOTSTRAP), allow_write=True)


@pytest.fixture
def states(coll, world):
    """`{shown state: copy ids}`: one copy in each state beside the world's sealed copy B and its A and C, which have none."""
    made = {state: [coll.add_copy('1000-2', build_state=state)] for state in ('parted_out', 'built', 'disassembled', 'in_progress')}
    return {**made, 'sealed': [world.copy_b], None: [world.copy_a, world.copy_c]}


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


def listed(v2, **query):
    response = call(v2, '/copies', query_string=query)
    validate(response, 'get_copies')
    return response.json['data']


def payload(result):
    return json.loads(result.content[0].text)


# ---------- one copy ----------

@pytest.mark.parametrize('state', SETTABLE)
def test_a_patch_sets_the_state_the_reads_show_it_and_one_undo_takes_it_back(v2, world, pair, state):
    path = f'/copies/{world.copy_a}'
    before, last = stored(pair, world.copy_a), newest(pair)
    saved = write(v2, path, 'patch', {'build_state': state})
    validate(saved, 'patch_copies_by_id')
    assert saved.json['data']['build_state'] == state
    one = call(v2, path)
    validate(one, 'get_copies_by_id')
    assert one.json['data']['build_state'] == state
    assert {c['id']: c['build_state'] for c in listed(v2)} == {world.copy_a: state, world.copy_b: 'sealed', world.copy_c: None}
    assert [e['id'] for e in since(pair, last)] == [saved.json['event_id']]
    undo(v2, saved)
    assert stored(pair, world.copy_a) == before and call(v2, path).json['data']['build_state'] is None


def test_a_patch_with_null_clears_the_state(v2, coll, world, pair):
    coll.sql("UPDATE copy SET build_state='built' WHERE id=?", (world.copy_a,))
    cleared = write(v2, f'/copies/{world.copy_a}', 'patch', {'build_state': None})
    validate(cleared, 'patch_copies_by_id')
    assert cleared.json['data']['build_state'] is None and stored(pair, world.copy_a)['build_state'] is None
    undo(v2, cleared)
    assert stored(pair, world.copy_a)['build_state'] == 'built'


@pytest.mark.parametrize('name,body,words', [
    ('copy_a', {'build_state': 'sealed'}, CHOOSE),
    ('copy_a', {'build_state': 'parted_out'}, CHOOSE),
    ('copy_a', {'build_state': 'x'}, CHOOSE),
    ('copy_a', {'build_state': 'x', 'note': 'Not kept', 'rating': 5}, CHOOSE),
    ('copy_a', {'build_state': 'built', 'completeness': 'sealed'}, SEALED),
    ('copy_b', {'build_state': 'built'}, SEALED),
    ('copy_b', {'build_state': None}, SEALED),
    ('copy_b', {'build_state': 'built', 'note': 'Not kept', 'rating': 5}, SEALED)])
def test_a_refused_patch_says_why_and_writes_nothing(v2, world, pair, name, body, words):
    copy_id = getattr(world, name)
    before, count = stored(pair, copy_id), len(events(pair))
    refused = write(v2, f'/copies/{copy_id}', 'patch', body)
    assert refused.status_code == 422 and words in refused.json['detail']
    assert stored(pair, copy_id) == before and len(events(pair)) == count


def test_a_sealed_copy_is_opened_and_given_a_state_in_one_patch(v2, world, pair):
    before, last = stored(pair, world.copy_b), newest(pair)
    opened = write(v2, f'/copies/{world.copy_b}', 'patch', {'completeness': 'complete', 'build_state': 'in_progress'})
    validate(opened, 'patch_copies_by_id')
    assert (opened.json['data']['completeness'], opened.json['data']['build_state']) == ('complete', 'in_progress')
    assert len(since(pair, last)) == 1
    undo(v2, opened)
    assert stored(pair, world.copy_b) == before


def test_a_sealed_copy_reads_as_sealed(v2, world, pair):
    assert stored(pair, world.copy_b)['build_state'] is None
    one = call(v2, f'/copies/{world.copy_b}')
    validate(one, 'get_copies_by_id')
    assert one.json['data']['build_state'] == 'sealed'
    assert {c['id']: c['build_state'] for c in listed(v2)}[world.copy_b] == 'sealed'


# ---------- several copies ----------

def test_several_copies_are_set_under_one_event_and_a_sealed_one_is_skipped(v2, world, pair):
    before, last = all_stored(pair, world), newest(pair)
    done = write(v2, MANY, body={'copy_ids': [world.copy_c, world.copy_b, world.copy_a], 'build_state': 'built'})
    validate(done, 'post_copies_build_state')
    assert done.json['data'] == {'changed': [world.copy_c, world.copy_a], 'skipped': [{'copy_id': world.copy_b, 'reason': SEALED}]}
    assert done.json['idempotent_replay'] is False
    assert [r['build_state'] for r in all_stored(pair, world)] == ['built', None, 'built']
    assert [e['id'] for e in since(pair, last)] == [done.json['event_id']]
    undo(v2, done)
    assert all_stored(pair, world) == before


def test_null_clears_several_copies(v2, coll, world, pair):
    coll.sql("UPDATE copy SET build_state='disassembled' WHERE id IN (?, ?)", (world.copy_a, world.copy_c))
    cleared = write(v2, MANY, body={'copy_ids': [world.copy_a, world.copy_c], 'build_state': None})
    validate(cleared, 'post_copies_build_state')
    assert cleared.json['data'] == {'changed': [world.copy_a, world.copy_c], 'skipped': []}
    assert [r['build_state'] for r in all_stored(pair, world)] == [None, None, None]


def test_nothing_to_change_is_an_answer_without_an_event(v2, coll, world, pair):
    coll.sql("UPDATE copy SET build_state='built' WHERE id IN (?, ?)", (world.copy_a, world.copy_c))
    before = all_stored(pair, world)
    for ids, skipped in (([world.copy_a, world.copy_c], []), ([world.copy_b], [{'copy_id': world.copy_b, 'reason': SEALED}])):
        last = newest(pair)
        same = write(v2, MANY, body={'copy_ids': ids, 'build_state': 'built'})
        validate(same, 'post_copies_build_state')
        assert same.json['data'] == {'changed': [], 'skipped': skipped}
        assert same.json['event_id'] is None and same.json['undo_url'] is None
        assert [e['entity_kind'] for e in events(pair, 'id>?', (last,))] == ['bw_api']                 # the replay record only
    assert all_stored(pair, world) == before


@pytest.mark.parametrize('state', ['sealed', 'parted_out', 'x'])
def test_a_state_nobody_can_set_is_refused_in_words(v2, world, pair, state):
    before, count = all_stored(pair, world), len(events(pair))
    refused = write(v2, MANY, body={'copy_ids': [world.copy_a, world.copy_c], 'build_state': state})
    assert refused.status_code == 422 and CHOOSE in refused.json['detail']
    assert all_stored(pair, world) == before and len(events(pair)) == count


@pytest.mark.parametrize('body', [
    lambda w: {'copy_ids': [w.copy_a, 'no-such-copy'], 'build_state': 'built'},
    lambda w: {'copy_ids': [w.copy_a, w.copy_a], 'build_state': 'built'},
    lambda w: {'copy_ids': [], 'build_state': 'built'},
    lambda w: {'copy_ids': [w.copy_a]},
    lambda w: {'copy_ids': [w.copy_a], 'build_state': 'built', 'note': 'x'}], ids=['unknown', 'twice', 'empty', 'no-state', 'extra'])
def test_a_wrong_request_is_refused_whole(v2, world, pair, body):
    before, count = all_stored(pair, world), len(events(pair))
    assert write(v2, MANY, body=body(world)).status_code == 422
    assert all_stored(pair, world) == before and len(events(pair)) == count


def test_the_key_is_required_and_replays(v2, world, pair):
    body = {'copy_ids': [world.copy_a, world.copy_b], 'build_state': 'built'}
    count = len(events(pair))
    assert write(v2, MANY, body=body, key=False).status_code == 428
    assert len(events(pair)) == count and stored(pair, world.copy_a)['build_state'] is None
    first = write(v2, MANY, body=body, key='build-state-1')
    after, count = all_stored(pair, world), len(events(pair))
    again = write(v2, MANY, body=body, key='build-state-1')
    validate(again, 'post_copies_build_state')
    assert first.json['idempotent_replay'] is False and again.json['idempotent_replay'] is True
    assert again.json['data'] == first.json['data'] and again.json['event_id'] == first.json['event_id']
    assert all_stored(pair, world) == after and len(events(pair)) == count


def test_a_read_token_cannot_set_a_state(v2, world, pair):
    reader = stored_token(pair, ['read'])
    count = len(events(pair))
    refused = write(v2, MANY, body={'copy_ids': [world.copy_a], 'build_state': 'built'}, token=reader)
    assert refused.status_code == 403
    assert stored(pair, world.copy_a)['build_state'] is None and len(events(pair)) == count


# ---------- the filter and the sort ----------

def test_the_list_is_filtered_by_what_a_copy_shows(v2, states):
    for value in ('sealed', 'built', 'in_progress', 'disassembled', 'parted_out'):
        found = listed(v2, build_state=value)
        assert [c['id'] for c in found] == states[value] and found[0]['build_state'] == value
    assert {c['id'] for c in listed(v2, build_state='backlog')} == {*states['sealed'], *states['disassembled']}
    unset = listed(v2, build_state='not_set')
    assert {c['id'] for c in unset} == set(states[None]) and all(c['build_state'] is None for c in unset)


def test_an_unknown_filter_value_and_a_list_without_the_filter_are_refused(v2, world):
    wrong = call(v2, '/copies?build_state=nonsense')
    assert wrong.status_code == 400 and wrong.json['code'] == 'unknown_filter'
    assert call(v2, '/stock?build_state=built').status_code == 400


def resolved(node):
    """A contract node, or the one its `$ref` names."""
    while '$ref' in node:
        target = CONTRACT
        for name in node['$ref'].removeprefix('#/').split('/'):
            target = target[name]
        node = target
    return node


def descending():
    """The query of a descending sort by build state, in the parameter the contract declares for the direction."""
    parameters = [resolved(p) for p in CONTRACT['paths']['/copies']['get']['parameters']]
    direction = [p['name'] for p in parameters if 'desc' in resolved(p.get('schema', {})).get('enum', [])]
    return {'sort': 'build_state', direction[0]: 'desc'} if direction else {'sort': '-build_state'}


def test_the_list_is_sorted_by_build_state(v2, states):
    order = ['sealed', 'in_progress', 'built', 'disassembled', 'parted_out']
    assert [c['build_state'] for c in listed(v2, sort='build_state')] == [*order, None, None]
    down = [c['build_state'] for c in listed(v2, **descending())]
    assert [s for s in down if s] == order[::-1]
    assert None in (down[0], down[-1]) and down.count(None) == 2 and down[down.index(None) + 1] is None         # the copies without a state stay together


def test_paging_through_the_sort_gives_every_copy_once_in_the_same_order(v2, states):
    whole = [c['id'] for c in listed(v2, sort='build_state')]
    assert len(whole) == len(set(whole)) == 7
    seen, query = [], {'sort': 'build_state', 'limit': 1}
    for _ in range(len(whole) + 1):                                         # a cursor that never ends fails below, it does not hang
        response = call(v2, '/copies', query_string=query)
        validate(response, 'get_copies')
        seen += [c['id'] for c in response.json['data']]
        cursor = next((v for k, v in response.json['page'].items() if 'cursor' in k and v), None)
        if cursor is None:
            break
        query['cursor'] = cursor
    assert seen == whole


# ---------- the MCP ----------

def test_the_tool_sets_skips_and_clears(adapter, world, pair):
    done = adapter.call_tool('set_copies_build_state', {'copy_ids': [world.copy_a, world.copy_b], 'build_state': 'built'})
    assert not done.is_error, payload(done)
    assert payload(done)['data'] == {'changed': [world.copy_a], 'skipped': [{'copy_id': world.copy_b, 'reason': SEALED}]}
    assert payload(done)['event_id'] and stored(pair, world.copy_a)['build_state'] == 'built'
    cleared = adapter.call_tool('set_copies_build_state', {'copy_ids': [world.copy_a], 'build_state': None})
    assert not cleared.is_error, payload(cleared)
    assert payload(cleared)['data']['changed'] == [world.copy_a] and stored(pair, world.copy_a)['build_state'] is None


def test_the_tool_refuses_a_state_nobody_can_set(adapter, world, pair):
    count = len(events(pair))
    refused = adapter.call_tool('set_copies_build_state', {'copy_ids': [world.copy_a], 'build_state': 'parted_out'})
    assert refused.is_error and CHOOSE in payload(refused)['detail']
    assert stored(pair, world.copy_a)['build_state'] is None and len(events(pair)) == count


def test_update_copy_writes_the_state_and_list_copies_filters_by_it(adapter, world):
    saved = adapter.call_tool('update_copy', {'id': world.copy_a, 'fields': {'build_state': 'built'}})
    assert not saved.is_error and payload(saved)['data']['build_state'] == 'built'
    for value, copy_id in (('built', world.copy_a), ('sealed', world.copy_b), ('not_set', world.copy_c)):
        found = adapter.call_tool('list_copies', {'build_state': value})
        assert not found.is_error and [c['id'] for c in payload(found)['data']] == [copy_id], value
