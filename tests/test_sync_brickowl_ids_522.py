"""#522: Brick Owl set IDs are looked up in batches and stored as `item_link` rows; a start that runs out of budget keeps its answers and pauses.
Invented data against the Brick Owl fake of test_sync_brickowl_run."""
from contextlib import closing
from datetime import datetime, timezone
import json

import pytest

from brickwork.core import sync
from brickwork.core.sync import SLOWED, UNANSWERED, brickowl_run, run as sync_run
from brickwork.core.connect import connect
from brickwork.core.sources import base
from brickwork.store4 import fetched
from tests.api2 import app4, call, coll, v2, validate, wire, world, write  # noqa: F401
from tests.app4 import Coll
from tests.test_sync_brickowl_run import LINK, count, db, have, pair, remote, rows_by  # noqa: F401

SETS = ('1000-2', '1000-4', '2070-1')


def batch_numbers(form):
    requests = json.loads(form['requests'])['requests']
    return [request['params'][0]['id'] for request in requests]


@pytest.fixture
def batch_entries(remote):
    """Per-number overrides of the fake's `bulk/batch` entries."""
    return remote.batch_entries


def lookup_batches(remote):
    return [batch_numbers(form) for path, form in remote.calls if path == 'bulk/batch']


def lookups(remote):
    return [number for chunk in lookup_batches(remote) for number in chunk]


def links(db):
    return {r['evidence_json']: r['provider_key'] for r in db.execute("SELECT provider_key, evidence_json FROM main.item_link WHERE provider='brickowl'")}


def ready(db, remote, numbers=SETS):
    remote.lots = {'owned': [], 'wanted': []}
    for number in numbers:
        have(db, number, 1)
    sync_run.save_choices(db, dict(owned_dir='to', wishlist_dir='off', wish_list='default', wishlist_id='8101'), 'brickowl')


def ready_many(db, remote, monkeypatch, count):
    ready(db, remote, numbers=())
    numbers = [f'522{i:04d}-1' for i in range(count)]
    owned = {}
    for i, number in enumerate(reversed(numbers)):
        item_id = fetched.create_local_item(db, kind='set', born_provider='bricklink', born_namespace='S', born_key=number, name=number)
        owned[item_id] = 1
        remote.boids[number] = str(5220000 + i)
    db.commit()  # End fixture setup so each lookup can commit its link in its own transaction.
    monkeypatch.setattr(sync, '_here_owned', lambda db, held=(): owned)
    return numbers


def limit_to_one_lookup(db, monkeypatch):
    # A full three-set plan just spent one read per number; leave room for only the fetch and one lookup.
    used = base.budget_used(db, 'brickowl', base.day_of())
    db.execute('DELETE FROM main.item_link WHERE provider=?', ('brickowl',))
    db.execute('DELETE FROM main.source_budget')
    db.commit()
    monkeypatch.setenv('BW_BRICKOWL_DAILY_BUDGET', str(used - 2))


def test_a_looked_up_id_is_linked_to_the_item_sent_not_to_a_refused_twin(db, remote):      # #1232
    remote.lots = {'owned': [], 'wanted': []}
    coll = Coll(db)
    twin = coll.local('gear', 'Syn local twin', born_key='1000-1')      # the number is the catalogue set's: its row is refused
    coll.add_stock('gear', twin)
    have(db, '1000-1', 3)
    plan = sync.plan_send(db, 'brickowl')
    sent = next(r for r in plan['rows'] if r['tickable'] and r['remote_no'] == '1000-1')
    assert sent['item_id'] != twin
    owners = {r[0] for r in db.execute("SELECT item_id FROM main.item_link WHERE provider='brickowl'")}
    assert owners == {sent['item_id']}


def test_a_second_start_asks_for_no_id_it_already_has(db, remote):
    ready(db, remote)
    first = sync_run.start(db, source='brickowl')
    assert lookup_batches(remote) == [sorted(SETS)]
    assert len(links(db)) == 3
    remote.calls.clear()
    second = sync_run.start(db, source='brickowl')
    assert lookup_batches(remote) == []
    _, plans = sync_run.load(db, second['id'])
    assert {r['remote_no'] for r in plans['send']['rows'] if r['tickable']} == set(SETS)
    assert sync.load_plan(db, first['id'], 'run')['send']


def test_a_start_cut_off_by_the_budget_keeps_what_it_got_and_says_so(db, remote, pair, monkeypatch):
    numbers = ready_many(db, remote, monkeypatch, 51)
    remote.fail['bulk/batch'] = [None, {'error': {'status': 'Rate limit exceeded'}}]
    with pytest.raises(sync_run.LookupsPaused) as stop:
        sync_run.start(db, source='brickowl')
    assert str(stop.value) == 'Looked up 50 of 51 sets; the budget resets tomorrow, then Run continues.'
    assert lookup_batches(remote) == [numbers[:50], numbers[50:]]
    with closing(connect(pair)) as other:          # another connection: the answers were committed, not just held
        assert {json.loads(evidence)['set_number'] for evidence in links(other)} == set(numbers[:50])
    remote.calls.clear()
    db.execute('DELETE FROM main.source_budget')
    db.commit()
    _, plans = sync_run.load(db, sync_run.start(db, source='brickowl')['id'])
    assert lookup_batches(remote) == [numbers[50:]]
    assert len(links(db)) == 51 and {r['remote_no'] for r in plans['send']['rows'] if r['tickable']} == set(numbers)


def test_the_daily_budget_running_out_ends_the_start_with_the_notice(db, remote, monkeypatch):
    ready(db, remote)
    sync.plan_send(db, 'brickowl')
    limit_to_one_lookup(db, monkeypatch)
    with pytest.raises(sync_run.LookupsPaused) as stop:
        sync_run.start(db, source='brickowl')
    assert str(stop.value) == 'Looked up 1 of 3 sets; the budget resets tomorrow, then Run continues.'
    assert len(links(db)) == 1


def test_a_rate_limit_reply_ends_the_lookups_the_same_way(db, remote):
    ready(db, remote)
    remote.fail['bulk/batch'] = [{'error': {'status': 'Rate limit exceeded'}}]
    with pytest.raises(sync_run.LookupsPaused) as stop:
        sync_run.start(db, source='brickowl')
    assert str(stop.value).startswith('Looked up 0 of 3 sets;')
    assert links(db) == {}


def test_undo_of_a_run_leaves_the_links(db, remote):
    ready(db, remote)
    remote.lots['owned'] = [['1', '1000-1', 1]]
    sync_run.save_choices(db, dict(owned_dir='both', wishlist_dir='off', wish_list='default', wishlist_id='8101'), 'brickowl')
    run, plans = sync_run.load(db, sync_run.start(db, source='brickowl')['id'])
    form = {'choice:' + r['key']: r['default'] for r in sync_run.rows(db, run, plans) if r['default']}
    done = sync_run.apply(db, run['id'], form)
    assert count(db, 'copy', '1000-1') == 1
    sync_run.undo_run(db, done['stages']['pull']['event'])
    assert len(links(db)) == 3


@pytest.mark.parametrize('boids', [[], ['9111', '9222'], ['  '], ['-1']])
def test_an_empty_or_ambiguous_reply_is_answered_but_not_stored(db, remote, batch_entries, boids):
    ready(db, remote)
    batch_entries['2070-1'] = dict(code=200, body={'boids': boids})
    plan = sync.plan_send(db, 'brickowl')
    assert plan['complete'] is True and plan['unasked'] == 0
    assert lookups(remote).count('2070-1') == 1
    assert len(links(db)) == 2
    row = rows_by(plan)[('owned', '2070-1')]
    assert row['state'] == 'unmatched' and row['reason'] == 'Brick Owl does not know this set number'
    remote.calls.clear()
    del batch_entries['2070-1']
    sync.plan_send(db, 'brickowl')
    assert lookups(remote) == ['2070-1']              # a later run may ask again, the others are kept


def test_a_hyphenated_boid_is_stored(db, remote, batch_entries):
    ready(db, remote)
    batch_entries['2070-1'] = dict(code=200, body={'boids': ['737117-39']})
    plan = sync.plan_send(db, 'brickowl')
    assert plan['complete'] is True and plan['unasked'] == 0
    assert len(links(db)) == 3
    assert links(db)[json.dumps({'set_number': '2070-1'}, sort_keys=True)] == '737117-39'


def test_a_link_for_another_number_is_not_used(db, remote):
    ready(db, remote)
    sync.plan_send(db, 'brickowl')
    db.execute("""UPDATE main.item_link SET evidence_json='{"set_number": "9999-1"}' WHERE provider='brickowl'""")
    db.commit()
    remote.calls.clear()
    sync.plan_send(db, 'brickowl')
    assert sorted(lookups(remote)) == sorted(SETS)
    remote.calls.clear()
    sync.plan_send(db, 'brickowl')
    assert lookups(remote) == []
    assert links(db) == {json.dumps({'set_number': n}, sort_keys=True): remote.boids[n] for n in SETS}


def test_a_catalogue_only_item_does_not_fail_or_write_a_link(db):
    row = db.execute(
        "SELECT id, born_key FROM catalogue.item WHERE kind='set' AND retired_at IS NULL AND id NOT IN (SELECT id FROM main.item) LIMIT 1"
    ).fetchone()
    assert row is not None
    brickowl_run._store_id(db, row['id'], row['born_key'], '910001')
    assert db.execute('SELECT 1 FROM main.item_link WHERE item_id=?', (row['id'],)).fetchone() is None


def test_an_item_merged_since_the_plan_read_it_does_not_fail_or_write_a_link(db):
    loser, survivor = (fetched.create_local_item(db, kind='set', born_provider='bricklink', born_namespace='S', born_key=k, name=k) for k in ('9901-1', '9902-1'))
    db.execute('UPDATE main.item SET merged_into=? WHERE id=?', (survivor, loser))      # a merge while the lookups were out
    db.commit()
    brickowl_run._store_id(db, loser, 'merged-1', '910002')
    assert db.execute("SELECT 1 FROM main.item_link WHERE provider='brickowl' AND provider_key='910002'").fetchone() is None


def test_a_start_cut_off_by_a_failure_keeps_the_first_batch(db, remote, pair, monkeypatch):
    numbers = ready_many(db, remote, monkeypatch, 51)
    remote.fail['bulk/batch'] = [None, OSError('cut off')]
    with pytest.raises(sync_run.FAILURES):
        sync_run.start(db, source='brickowl')
    assert lookup_batches(remote) == [numbers[:50], numbers[50:]]
    with closing(connect(pair)) as other:
        assert len(links(other)) == 50


def test_an_item_with_a_boid_link_still_serves_its_links_and_a_paused_plan_validates(v2, db, remote, monkeypatch):
    ready(db, remote)
    assert write(v2, '/sync/brickowl/link', 'put', LINK).status_code == 200
    sync.plan_send(db, 'brickowl')
    limit_to_one_lookup(db, monkeypatch)
    plan = write(v2, '/sync/brickowl/send/plan')
    assert plan.status_code == 201, plan.json
    validate(plan, 'post_sync_by_source_send_plan', '201')
    assert {k: plan.json['data']['state']['lookups'][k] for k in ('total', 'done')} == dict(total=3, done=1)
    assert [r['reason'] for r in plan.json['data']['rows'] if not r['tickable']] != []
    item = db.execute("SELECT item_id FROM main.item_link WHERE provider='brickowl'").fetchone()[0]
    reply = call(v2, f'/items/{item}/links')
    validate(reply, 'get_items_by_id_links')
    assert ('brickowl', 'matched') in [(l['provider'], l['status']) for l in reply.json['data']]
    assert call(v2, f'/items/{item}').status_code == 200


def test_a_partial_plan_says_so_and_applying_it_sends_only_the_ticked_rows(v2, db, remote, monkeypatch):
    ready(db, remote)
    assert write(v2, '/sync/brickowl/link', 'put', LINK).status_code == 200
    full = write(v2, '/sync/brickowl/send/plan')
    assert (full.json['data']['complete'], full.json['data']['unasked'], full.json['data']['resets_at']) == (True, 0, None)
    limit_to_one_lookup(db, monkeypatch)
    plan = write(v2, '/sync/brickowl/send/plan')
    validate(plan, 'post_sync_by_source_send_plan', '201')
    data = plan.json['data']
    assert data['complete'] is False and data['unasked'] == 2 and data['resets_at']
    ticked = [r for r in data['rows'] if r['tickable']]
    assert len(ticked) == 1 and len([r for r in data['rows'] if not r['tickable']]) == 2
    db.execute('DELETE FROM main.source_budget')          # give the apply step a fresh budget
    db.commit()
    remote.calls.clear()
    applied = write(v2, '/sync/brickowl/send/apply', body={'plan_id': data['id'], 'ticked': [r['key'] for r in ticked]})
    assert applied.status_code == 200, applied.json
    created = [form for path, form in remote.calls if path == 'collection/create_lot']
    assert len(created) == 1 and created[0]['boid'] == remote.boids[ticked[0]['remote_no']]
    assert len(remote.lots['owned']) == 1
    refused = write(v2, '/sync/brickowl/send/apply', body={'plan_id': data['id'], 'ticked': [r['key'] for r in data['rows'] if not r['tickable']]})
    assert refused.status_code == 422


def test_plan_send_itself_says_when_it_is_partial_and_saves_the_fields(db, remote, monkeypatch):
    ready(db, remote)
    full = sync.plan_send(db, 'brickowl')
    assert (full['complete'], full['unasked'], full['resets_at']) == (True, 0, None)
    saved = sync.load_plan(db, full['id'], 'send')
    assert (saved['complete'], saved['unasked'], saved['resets_at']) == (True, 0, None)
    limit_to_one_lookup(db, monkeypatch)
    plan = sync.plan_send(db, 'brickowl')
    assert plan['complete'] is False and plan['unasked'] == 2 and plan['resets_at']
    saved = sync.load_plan(db, plan['id'], 'send')
    assert saved['complete'] is False and saved['unasked'] == 2 and saved['resets_at']


def test_a_run_looks_up_120_sets_in_three_batches(db, remote, monkeypatch):
    numbers = ready_many(db, remote, monkeypatch, 120)
    _, plans = sync_run.load(db, sync_run.start(db, source='brickowl')['id'])
    assert lookup_batches(remote) == [numbers[:50], numbers[50:100], numbers[100:]]
    assert len(links(db)) == 120
    assert {row['remote_no'] for row in plans['send']['rows'] if row['tickable']} == set(numbers)


def test_an_inner_non_200_is_left_unasked_and_retried_next_run(db, remote, batch_entries):
    ready(db, remote)
    number = SETS[1]
    batch_entries[number] = dict(code=503, body={'error': 'Temporary failure'})
    plan = sync.plan_send(db, 'brickowl')
    assert lookup_batches(remote) == [sorted(SETS)]
    assert (plan['complete'], plan['unasked'], plan['resets_at']) == (False, 1, None)
    assert {row['remote_no'] for row in plan['rows'] if not row['tickable']} == {number}
    assert {row['reason'] for row in plan['rows'] if not row['tickable']} == {UNANSWERED}
    assert links(db) == {json.dumps({'set_number': n}, sort_keys=True): remote.boids[n] for n in SETS if n != number}
    remote.calls.clear()
    del batch_entries[number]
    assert sync.plan_send(db, 'brickowl')['complete'] is True
    assert lookup_batches(remote) == [[number]]
    assert len(links(db)) == 3


def test_a_number_brick_owl_never_answers_does_not_hold_the_start(db, remote, batch_entries):
    ready(db, remote)
    batch_entries[SETS[1]] = dict(code=404, body={'error': 'Not found'})
    for _ in range(2):      # asked again on every start, and the start goes on each time
        run, plans = sync_run.load(db, sync_run.start(db, source='brickowl')['id'])
        row = next(r for r in plans['send']['rows'] if r['remote_no'] == SETS[1])
        assert (row['tickable'], row['reason']) == (False, UNANSWERED)
        assert {r['remote_no'] for r in plans['send']['rows'] if r['tickable']} == set(SETS) - {SETS[1]}
    assert [n for chunk in lookup_batches(remote) for n in chunk].count(SETS[1]) == 2
    assert len(links(db)) == 2


@pytest.fixture
def lookup_day(monkeypatch):
    moment = datetime(2026, 10, 27, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(base, 'now', lambda: moment)
    monkeypatch.setattr(brickowl_run.BrickOwlUser, 'minimum_spacing', 0)
    monkeypatch.setenv('BW_BRICKOWL_DAILY_BUDGET', '2000')
    return moment


def test_a_run_cuts_the_batch_to_the_30_reads_left(db, remote, monkeypatch, lookup_day):
    numbers = ready_many(db, remote, monkeypatch, 60)
    fetched_remote = sync._fetch(db, 'brickowl', None)
    client = fetched_remote[0]
    day = base.day_of(lookup_day)
    # Count the preliminary collection reads toward the 1970 already used at lookup time.
    client.reserve(charged=1970 - base.budget_used(db, 'brickowl', day))
    plan = sync.plan_send(db, 'brickowl', fetched=fetched_remote)
    assert lookup_batches(remote) == [numbers[:30]]
    assert base.budget_used(db, 'brickowl', day) == 2000
    assert (plan['complete'], plan['unasked'], plan['resets_at']) == (False, 30, '2026-10-28T00:00:00.000Z')
    assert {row['remote_no'] for row in plan['rows'] if not row['tickable']} == set(numbers[30:])
    assert len(links(db)) == 30


def test_lookup_with_no_reads_left_makes_no_request(db, remote, lookup_day):
    ready(db, remote)
    client = brickowl_run.BrickOwlUser(db, http=remote)
    client.reserve(charged=2000)
    remote.calls.clear()
    assert client.lookup_ids(sync.translate(db, SETS)) == ({}, sorted(SETS), '2026-10-28T00:00:00.000Z', [], [])
    assert remote.calls == []
    assert links(db) == {}


def test_an_inner_429_stops_further_batches_without_pausing_and_retries_next_run(db, remote, monkeypatch, batch_entries):
    numbers = ready_many(db, remote, monkeypatch, 120)
    batch_entries[numbers[29]] = dict(code=429, body={'error': 'Too many requests'})
    _, plans = sync_run.load(db, sync_run.start(db, source='brickowl')['id'])
    assert lookup_batches(remote) == [numbers[:50]]
    stored = links(db)
    assert len(stored) == 49
    assert {json.loads(evidence)['set_number'] for evidence in stored} == set(numbers[:50]) - {numbers[29]}
    throttled = {numbers[29]} | set(numbers[50:])
    assert {r['remote_no'] for r in plans['send']['rows'] if not r['tickable']} == throttled
    assert all(
        (r['tickable'], r['reason']) == (False, SLOWED)
        for r in plans['send']['rows'] if r['remote_no'] in throttled
    )
    remote.calls.clear()
    del batch_entries[numbers[29]]
    _, plans = sync_run.load(db, sync_run.start(db, source='brickowl')['id'])
    expected = sorted(throttled)
    assert lookup_batches(remote) == [expected[:50], expected[50:]]
    assert len(links(db)) == 120
    assert {r['remote_no'] for r in plans['send']['rows'] if r['tickable']} == set(numbers)


def test_after_an_inner_429_a_lots_read_still_goes_out_and_nothing_blocks(db, remote, monkeypatch, batch_entries):
    numbers = ready_many(db, remote, monkeypatch, 50)
    batch_entries[numbers[29]] = dict(code=429, body={'error': 'Too many requests'})
    sync_run.start(db, source='brickowl')
    assert db.execute("SELECT 1 FROM source_budget WHERE source='brickowl' AND blocked_until IS NOT NULL").fetchone() is None
    remote.calls.clear()
    brickowl_run.BrickOwlUser(db, http=remote).collection_lots()
    assert [path for path, _ in remote.calls] == ['collection/lots']
    assert db.execute("SELECT 1 FROM source_budget WHERE source='brickowl' AND blocked_until IS NOT NULL").fetchone() is None


@pytest.mark.parametrize('error', ['Access denied', 'Invalid key'])
def test_an_inner_403_with_key_error_text_leaves_that_number_unanswered(db, remote, monkeypatch, batch_entries, error):
    numbers = ready_many(db, remote, monkeypatch, 120)
    failed = numbers[10]
    batch_entries[failed] = dict(code=403, body={'error': error})
    _, plans = sync_run.load(db, sync_run.start(db, source='brickowl')['id'])
    assert lookup_batches(remote) == [numbers[:50], numbers[50:100], numbers[100:]]
    assert len(links(db)) == 119
    row = next(r for r in plans['send']['rows'] if r['remote_no'] == failed)
    assert (row['tickable'], row['reason']) == (False, UNANSWERED)


def test_an_inner_403_without_key_error_leaves_that_number_unanswered(db, remote, monkeypatch, batch_entries):
    numbers = ready_many(db, remote, monkeypatch, 120)
    failed = numbers[10]
    batch_entries[failed] = dict(code=403, body={'error': 'Temporary failure'})
    _, plans = sync_run.load(db, sync_run.start(db, source='brickowl')['id'])
    assert lookup_batches(remote) == [numbers[:50], numbers[50:100], numbers[100:]]
    assert len(links(db)) == 119
    row = next(r for r in plans['send']['rows'] if r['remote_no'] == failed)
    assert (row['tickable'], row['reason']) == (False, UNANSWERED)


def test_an_inner_404_in_a_multi_batch_run_leaves_that_number_unanswered(db, remote, monkeypatch, batch_entries):
    numbers = ready_many(db, remote, monkeypatch, 120)
    missing = numbers[10]
    batch_entries[missing] = dict(code=404, body={'error': 'Not found'})
    _, plans = sync_run.load(db, sync_run.start(db, source='brickowl')['id'])
    assert lookup_batches(remote) == [numbers[:50], numbers[50:100], numbers[100:]]
    assert len(links(db)) == 119
    row = next(r for r in plans['send']['rows'] if r['remote_no'] == missing)
    assert (row['tickable'], row['reason']) == (False, UNANSWERED)


def test_an_inner_500_in_a_multi_batch_run_leaves_that_number_unanswered(db, remote, monkeypatch, batch_entries):
    numbers = ready_many(db, remote, monkeypatch, 120)
    failed = numbers[10]
    batch_entries[failed] = dict(code=500, body={'error': 'Server error'})
    _, plans = sync_run.load(db, sync_run.start(db, source='brickowl')['id'])
    assert lookup_batches(remote) == [numbers[:50], numbers[50:100], numbers[100:]]
    assert len(links(db)) == 119
    row = next(r for r in plans['send']['rows'] if r['remote_no'] == failed)
    assert (row['tickable'], row['reason']) == (False, UNANSWERED)
