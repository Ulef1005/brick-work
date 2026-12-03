"""P099 #1052: the whole receipt of apply_pull, pinned before it is split into helpers (synthetic values only).

The golden files hold the receipt with every id and timestamp replaced by a name in order of first appearance."""
import json
from pathlib import Path
import re

from brickwork.core import sync
from tests.test_bw_sync import rebrickable_ready, store  # noqa: F401
from tests.test_bw_sync_lost_parts import Remote, two_copies_line
from tests.test_sync_brickowl_place_522 import LINK, Coll, db, pair, remote  # noqa: F401

GOLDEN = Path(__file__).with_name('golden_apply_pull_1052')
STAMP = re.compile(r'^\d{4}-\d\d-\d\dT[\d:.]+(Z|\+00:00)$')
IDENT = re.compile(r'^([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{32}|[0-9a-f]{64})$')


def shape(value, names):
    """The value with timestamps as 'TS' and ids as 'ID<n>', n by first appearance (keys included)."""
    if isinstance(value, dict):
        return {shape(k, names): shape(v, names) for k, v in value.items()}
    if isinstance(value, list):
        return [shape(v, names) for v in value]
    if isinstance(value, str):
        if STAMP.match(value):
            return 'TS'
        if IDENT.match(value):
            return names.setdefault(value, f'ID{len(names) + 1}')
    return value


def receipt_of(db, event_id):
    raw = json.loads(db.execute('SELECT new_value FROM main.event WHERE id=?', (event_id,)).fetchone()[0])
    return shape(raw, {})


def same_as_golden(name, result, receipt):
    path = GOLDEN / (name + '.json')
    seen = dict(result=shape(result, {}), receipt=receipt)
    assert seen == json.loads(path.read_text())


def test_brickowl_pull_with_placements_one_lot_terms_and_several_lots(db, remote):
    items = Coll(db)
    placed_owned = items.local('set', 'Syn placed owned', born_key='8888-2')
    placed_wanted = items.local('set', 'Syn placed wanted', born_key='8890-2')
    remote.lots = {'owned': [['1', '1000-1', 2], ['2', '8888-1', 2]],
                   'wanted': [['201', '1000-3', 1], ['202', '1000-4', 1], ['203', '1000-4', 2], ['204', '8890-1', 1]]}
    remote.boids.update({'8888-1': '988881', '8890-1': '989901'})
    prices = {'201': '1.255', '202': '2.00', '203': '3.00', '204': '4.50'}
    original = type(remote).__call__

    def priced(self, request):
        reply = original(self, request)
        if request.full_url.find('wishlist/lots') >= 0:
            for lot in reply:
                lot['price'], lot['con'] = prices[lot['lot_id']], 'new'
        return reply
    type(remote).__call__ = priced
    try:
        sync.link(db, 'brickowl', LINK)
        plan = sync.plan_pull(db, 'brickowl')
        keys = {e['remote_no']: e['key'] for e in plan['unmatched']}
        result = sync.apply_pull(db, plan['id'], placements={keys['8888-1']: placed_owned, keys['8890-1']: placed_wanted})
    finally:
        type(remote).__call__ = original
    same_as_golden('brickowl', result, receipt_of(db, result['event_id']))


def test_rebrickable_pull_with_a_removal_and_a_lost_parts_pick(store):
    copies, row = two_copies_line(store)
    store.execute("UPDATE copy SET archived_at='2026-01-01' WHERE id=?", (copies[1],))
    store.commit()
    remote = Remote([row])
    rebrickable_ready(store, remote)
    remote.lists = {1: {'2070-1': 2}, 2: {}, 9: {}}
    sync.apply_pull(store, sync.plan_pull(store, 'rebrickable', http=remote, lost_parts_switch=False)['id'], [])
    store.execute('UPDATE copy SET archived_at=NULL WHERE id=?', (copies[1],))
    store.commit()
    remote.lists[1]['2070-1'] = 1
    plan = sync.plan_pull(store, 'rebrickable', http=remote, lost_parts_switch=True)
    removing = next(r for r in plan['rows'] if r['number'] == '2070-1' and r.get('removable'))
    result = sync.apply_pull(store, plan['id'], [removing['key']], picks={'2070-1': copies[0]})
    assert result['counts']['removed'] == 1
    same_as_golden('rebrickable', result, receipt_of(store, result['event_id']))
