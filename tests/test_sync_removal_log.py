"""#798: removal-only pulls are reported without creating an import flag."""
import json

import pytest

from brickwork.core import sync
from brickwork.core.admin import audit
from brickwork.core.transaction import transaction
from tests.app4 import Coll, app4  # noqa: F401
from tests.test_bw_sync import live_copies, pair, rebrickable_ready, store  # noqa: F401


@pytest.mark.parametrize('removed, words', [(1, '1 copy removed'), (2, '2 copies removed')])
def test_sync_log_reports_removals(app4, store, removed, words):  # noqa: F811
    from brickwork.web.sync_views import _log

    with transaction(store):
        audit(store, 'sync:rebrickable', 'receipt', None, dict(source='rebrickable', counts={'removed': removed}))
    assert _log(store, limit=1)[0]['what'] == words


def receipt_flag(db, result):
    row = db.execute('SELECT new_value FROM event WHERE id=?', (result['event_id'],)).fetchone()
    return json.loads(row[0])['flag']


def test_removal_only_pull_does_not_create_an_import_flag(store):  # noqa: F811
    remote = rebrickable_ready(store)
    remote.lists = {1: {'1000-1': 2}, 2: {'2070-1': 2}, 9: {}}
    coll = Coll(store)
    coll.add_copy('1000-1')
    plan = sync.plan_pull(store, 'rebrickable', http=remote, lost_parts_switch=False)
    sync.apply_pull(store, plan['id'], [])  # Record the baseline without importing anything.
    coll.add_copy('1000-1')
    remote.lists[1]['1000-1'] = 1  # Both sides changed, so the preview offers Take 1 from Rebrickable.

    plan = sync.plan_pull(store, 'rebrickable', http=remote)
    row = next(r for r in plan['rows'] if r['number'] == '1000-1' and r.get('removable'))
    result = sync.apply_pull(store, plan['id'], [row['key']])

    assert result['counts']['removed'] == 1 and len(live_copies(store, '1000-1')) == 1
    assert receipt_flag(store, result) is None
    assert not store.execute("SELECT 1 FROM flag WHERE name='imported from Rebrickable'").fetchone()


def test_add_pull_still_creates_an_import_flag(store):  # noqa: F811
    remote = rebrickable_ready(store)
    plan = sync.plan_pull(store, 'rebrickable', http=remote, lost_parts_switch=False)
    row = next(r for r in plan['rows'] if r['kind'] == 'owned' and r['number'] == '1000-1')
    result = sync.apply_pull(store, plan['id'], [row['key']])

    flag = store.execute("SELECT id FROM flag WHERE name='imported from Rebrickable'").fetchone()
    assert result['counts']['copies'] == 2
    assert flag is not None and receipt_flag(store, result) == flag[0]
