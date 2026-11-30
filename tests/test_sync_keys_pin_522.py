"""#522 slice 4 pin: the row keys and the stored baseline of Rebrickable and Brickset do not change when Brick Owl learns several wishlists.

Written first, green on the tree before the slice. A row key is `<kind>:<item id>` and a baseline is `{at, here: {owned, wanted}, remote: {owned,
wanted}}` (plus `kept`); neither gets a wishlist suffix or a bucket per list for these two sites."""
import json

from brickwork.core import sync
from tests.test_bw_sync import Brickset, Rebrickable, SETS, key, rebrickable_ready, store, pair  # noqa: F401
import tests.test_bw_sync as base


def baseline(db, source):
    value = json.loads(db.execute('SELECT baseline_json FROM sync_state WHERE source=?', (source,)).fetchone()[0])
    value.pop('at')
    return value


def test_rebrickable_keys_and_baseline_json_are_pinned(store):
    remote = rebrickable_ready(store)
    plan = sync.plan_pull(store, 'rebrickable', http=remote)
    ids = {n: key(store, n) for n in ('1000-1', '1000-2', '2070-1', '1000-3', base.GEAR)}
    assert sorted(r['key'] for r in plan['rows']) == sorted([
        f"owned:{ids['1000-1']}", f"owned:{ids['2070-1']}", f"owned:{ids[base.GEAR]}", f"owned:{ids['1000-2']}", f"wanted:{ids['1000-3']}"])
    assert not [r for r in plan['rows'] if 'wishlist_id' in r or 'wish_list' in r]
    sync.apply_pull(store, plan['id'])
    got = baseline(store, 'rebrickable')
    assert sorted(got) == ['here', 'remote']
    assert sorted(got['here']) == ['owned', 'wanted'] and sorted(got['remote']) == ['owned', 'wanted']
    assert got['remote']['wanted'] == {str(ids['1000-3']): 1}
    assert got['here']['wanted'] == {str(ids['1000-3']): 1}
    assert got['remote']['owned'] == {str(ids['1000-1']): 2, str(ids['1000-2']): 1, str(ids['2070-1']): 1, str(ids[base.GEAR]): 1}
    assert got['here']['owned'] == {str(ids['1000-1']): 2, str(ids['1000-2']): 1, str(ids['2070-1']): 2, str(ids[base.GEAR]): 1}
    send = sync.plan_send(store, 'rebrickable', http=remote)
    assert all(r['key'] == f"{r['kind']}:{r['item_id']}" for r in send['rows'])


def test_brickset_keys_and_baseline_json_are_pinned(store):
    sync.paste(store, 'brickset', base.HASH)
    remote = Brickset()
    plan = sync.plan_pull(store, 'brickset', http=remote)
    ids = {n: key(store, n) for n in ('1000-1', '1000-2', '2070-1', '1000-4')}
    assert sorted(r['key'] for r in plan['rows']) == sorted([
        f"owned:{ids['1000-1']}", f"owned:{ids['1000-4']}", f"owned:{ids['2070-1']}", f"wanted:{ids['1000-2']}"])
    sync.apply_pull(store, plan['id'])
    got = baseline(store, 'brickset')
    assert sorted(got) == ['here', 'remote'] and sorted(got['remote']) == ['owned', 'wanted']
    assert got['remote']['wanted'] == {str(ids['1000-2']): 1} and got['here']['wanted'] == {str(ids['1000-2']): 1}
    assert got['remote']['owned'] == {str(ids['1000-1']): 1, str(ids['1000-4']): 3}
