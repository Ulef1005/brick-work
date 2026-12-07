"""#892: a committed sync pull must not fail when writing the plan file afterwards raises."""
from brickwork.core import sync
from tests.test_bw_sync import Rebrickable, rebrickable_ready, store  # noqa: F401
from tests.test_bw_sync import pair  # noqa: F401


def test_a_pull_that_committed_is_not_failed_when_its_plan_file_write_raises_after_the_commit(store, monkeypatch):
    remote = rebrickable_ready(store)
    plan = sync.plan_pull(store, 'rebrickable', http=remote)
    original_store_plan = sync._store_plan
    calls = 0

    def fail_first_store_plan(db, p):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError('simulated plan file write failure')
        return original_store_plan(db, p)

    monkeypatch.setattr(sync, '_store_plan', fail_first_store_plan)
    result = sync.apply_pull(store, plan['id'])
    assert calls == 1
    assert not result['already_applied']
    assert result['event_id'] is not None
    assert result['counts'] == dict(copies=3, stock=1, wishes_added=1, wishes_changed=0)
    again = sync.apply_pull(store, plan['id'])
    assert again['already_applied'] and again['event_id'] == result['event_id']
    undone = sync.undo(store, result['event_id'])
    assert not undone['already_undone']
    assert store.execute("SELECT count(*) FROM copy WHERE archived_at IS NULL").fetchone()[0] == 2
    assert not store.execute("SELECT 1 FROM stock WHERE archived_at IS NULL").fetchone()
    assert not store.execute("SELECT 1 FROM wish WHERE archived_at IS NULL").fetchone()
