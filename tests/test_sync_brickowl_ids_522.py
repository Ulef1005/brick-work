"""#522: the Brick Owl id of a set is asked once and kept as an `item_link` row of the set's item; an answer is kept as it arrives, and a start
that runs out of the day's budget ends with a notice instead of failing. Invented data against the Brick Owl fake of test_sync_brickowl_run."""
from contextlib import closing
import json

import pytest

from brickwork.core import sync
from brickwork.core.sync import brickowl_run, run as sync_run
from brickwork.core.connect import connect
from tests.api2 import app4, call, coll, v2, validate, wire, world, write  # noqa: F401
from tests.test_sync_brickowl_run import LINK, count, db, have, pair, remote, rows_by  # noqa: F401

SETS = ('1000-2', '1000-4', '2070-1')


def lookups(remote):
    return [form['id'] for path, form in remote.calls if path == 'catalog/id_lookup']


def links(db):
    return {r['evidence_json']: r['provider_key'] for r in db.execute("SELECT provider_key, evidence_json FROM main.item_link WHERE provider='brickowl'")}


def ready(db, remote):
    remote.lots = {'owned': [], 'wanted': []}
    for number in SETS:
        have(db, number, 1)
    sync_run.save_choices(db, dict(owned_dir='to', wishlist_dir='off', wish_list='default', wishlist_id='8101'), 'brickowl')


def test_a_second_start_asks_for_no_id_it_already_has(db, remote):
    ready(db, remote)
    first = sync_run.start(db, source='brickowl')
    assert sorted(lookups(remote)) == sorted(SETS)
    assert len(links(db)) == 3
    remote.calls.clear()
    second = sync_run.start(db, source='brickowl')
    assert lookups(remote) == []
    run, plans = sync_run.load(db, second['id'])
    assert {r['remote_no'] for r in plans['send']['rows'] if r['tickable']} == set(SETS)
    assert sync.load_plan(db, first['id'], 'run')['send']


def test_a_start_cut_off_by_the_budget_keeps_what_it_got_and_says_so(db, remote, pair):
    ready(db, remote)
    remote.fail['catalog/id_lookup'] = [None, {'error': {'status': 'Rate limit exceeded'}}]
    with pytest.raises(sync_run.LookupsPaused) as stop:
        sync_run.start(db, source='brickowl')
    assert str(stop.value) == 'Looked up 1 of 3 sets; the budget resets tomorrow, then Run continues.'
    asked = lookups(remote)
    with closing(connect(pair)) as other:          # another connection: the answer was committed, not just held
        kept = links(other)
    assert len(kept) == 1 and asked[0] in next(iter(kept))
    remote.calls.clear()
    remote.fail.clear()
    db.execute('DELETE FROM main.source_budget')
    db.commit()
    run, plans = sync_run.load(db, sync_run.start(db, source='brickowl')['id'])
    assert sorted(lookups(remote)) == sorted(set(SETS) - {asked[0]})
    assert len(links(db)) == 3 and {r['remote_no'] for r in plans['send']['rows'] if r['tickable']} == set(SETS)


def test_the_daily_budget_running_out_ends_the_start_with_the_notice(db, remote, monkeypatch):
    ready(db, remote)
    sync.plan_send(db, 'brickowl')
    used = db.execute('SELECT sum(used) FROM main.source_budget').fetchone()[0]
    db.execute('DELETE FROM main.item_link WHERE provider=?', ('brickowl',))
    db.execute('DELETE FROM main.source_budget')
    db.commit()
    monkeypatch.setenv('BW_BRICKOWL_DAILY_BUDGET', str(used - 2))        # the reads, then one lookup
    with pytest.raises(sync_run.LookupsPaused) as stop:
        sync_run.start(db, source='brickowl')
    assert str(stop.value) == 'Looked up 1 of 3 sets; the budget resets tomorrow, then Run continues.'
    assert len(links(db)) == 1


def test_a_rate_limit_reply_ends_the_lookups_the_same_way(db, remote):
    ready(db, remote)
    remote.fail['catalog/id_lookup'] = [{'error': {'status': 'Rate limit exceeded'}}]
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


def test_a_reply_with_two_boids_is_not_stored_or_asked_twice_in_one_start(db, remote):
    ready(db, remote)
    original = remote.__class__.__call__

    def two(self, request):
        reply = original(self, request)
        if isinstance(reply, dict) and 'boids' in reply and self.calls[-1][1]['id'] == '2070-1':
            return {'boids': ['9111', '9222']}
        return reply
    remote.__class__.__call__ = two
    try:
        plan = sync.plan_send(db, 'brickowl')
    finally:
        remote.__class__.__call__ = original
    assert lookups(remote).count('2070-1') == 1
    assert len(links(db)) == 2
    row = rows_by(plan)[('owned', '2070-1')]
    assert row['state'] == 'unmatched' and row['reason'] == 'Brick Owl does not know this set number'
    remote.calls.clear()
    sync.plan_send(db, 'brickowl')
    assert lookups(remote) == ['2070-1']              # a later run may ask again, the others are kept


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
    from brickwork.store4 import fetched
    loser, survivor = (fetched.create_local_item(db, kind='set', born_provider='bricklink', born_namespace='S', born_key=k, name=k) for k in ('9901-1', '9902-1'))
    db.execute('UPDATE main.item SET merged_into=? WHERE id=?', (survivor, loser))      # a merge while the lookups were out
    db.commit()
    brickowl_run._store_id(db, loser, 'merged-1', '910002')
    assert db.execute("SELECT 1 FROM main.item_link WHERE provider='brickowl' AND provider_key='910002'").fetchone() is None


def test_a_start_cut_off_by_a_failure_keeps_the_first_answer(db, remote, pair):
    ready(db, remote)
    remote.fail['catalog/id_lookup'] = [None, OSError('cut off')]
    with pytest.raises(sync_run.FAILURES):
        sync_run.start(db, source='brickowl')
    with closing(connect(pair)) as other:
        assert len(links(other)) == 1


def test_an_item_with_a_boid_link_still_serves_its_links_and_a_paused_plan_validates(v2, db, remote, pair):
    ready(db, remote)
    assert write(v2, '/sync/brickowl/link', 'put', LINK).status_code == 200
    remote.fail['catalog/id_lookup'] = [None, {'error': {'status': 'Rate limit exceeded'}}]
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


def test_a_partial_plan_says_so_and_applying_it_sends_only_the_ticked_rows(v2, db, remote):
    ready(db, remote)
    assert write(v2, '/sync/brickowl/link', 'put', LINK).status_code == 200
    full = write(v2, '/sync/brickowl/send/plan')
    assert (full.json['data']['complete'], full.json['data']['unasked'], full.json['data']['resets_at']) == (True, 0, None)
    db.execute('DELETE FROM main.item_link WHERE provider=?', ('brickowl',))
    db.execute('DELETE FROM main.source_budget')
    db.commit()
    remote.fail['catalog/id_lookup'] = [None, {'error': {'status': 'Rate limit exceeded'}}]
    plan = write(v2, '/sync/brickowl/send/plan')
    validate(plan, 'post_sync_by_source_send_plan', '201')
    data = plan.json['data']
    assert data['complete'] is False and data['unasked'] == 2 and data['resets_at']
    ticked = [r for r in data['rows'] if r['tickable']]
    assert len(ticked) == 1 and len([r for r in data['rows'] if not r['tickable']]) == 2
    db.execute('DELETE FROM main.source_budget')          # the pause the rate limit set is over
    db.commit()
    remote.calls.clear()
    applied = write(v2, '/sync/brickowl/send/apply', body={'plan_id': data['id'], 'ticked': [r['key'] for r in ticked]})
    assert applied.status_code == 200, applied.json
    created = [form for path, form in remote.calls if path == 'collection/create_lot']
    assert len(created) == 1 and created[0]['boid'] == remote.boids[ticked[0]['remote_no']]
    assert len(remote.lots['owned']) == 1
    refused = write(v2, '/sync/brickowl/send/apply', body={'plan_id': data['id'], 'ticked': [r['key'] for r in data['rows'] if not r['tickable']]})
    assert refused.status_code == 422


def test_plan_send_itself_says_when_it_is_partial_and_saves_the_fields(db, remote):
    ready(db, remote)
    full = sync.plan_send(db, 'brickowl')
    assert (full['complete'], full['unasked'], full['resets_at']) == (True, 0, None)
    saved = sync.load_plan(db, full['id'], 'send')
    assert (saved['complete'], saved['unasked'], saved['resets_at']) == (True, 0, None)
    db.execute('DELETE FROM main.item_link WHERE provider=?', ('brickowl',))
    db.execute('DELETE FROM main.source_budget')
    db.commit()
    remote.fail['catalog/id_lookup'] = [None, {'error': {'status': 'Rate limit exceeded'}}]
    plan = sync.plan_send(db, 'brickowl')
    assert plan['complete'] is False and plan['unasked'] == 2 and plan['resets_at']
    saved = sync.load_plan(db, plan['id'], 'send')
    assert saved['complete'] is False and saved['unasked'] == 2 and saved['resets_at']
