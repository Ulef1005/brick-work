"""Which jobs the drainer may run now (`Pipeline.drain`) and which fetch jobs let a batch job wait (`fetch_waiting`): one job per state
combination. Invented data, no network."""
from datetime import datetime, timedelta, timezone

from brickwork.core import items, pipeline
from brickwork.core.pipeline import Pipeline, fetch_waiting
from brickwork.store4 import jobs
from tests.app4 import coll, pair  # noqa: F401 (fixtures)

PAST = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()   # far enough that no test run crosses it
FUTURE = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()   # far enough that no test run crosses it
CASES = [('queued', None), ('running', None), ('waiting_for_budget', PAST), ('waiting_for_budget', FUTURE),
         ('failed', PAST), ('failed', None), ('done', None)]
RUNNABLE = {('queued', None), ('running', None), ('waiting_for_budget', PAST), ('failed', PAST)}


def insert(db, kind, state, retry_at, item=None):
    db.execute('BEGIN IMMEDIATE')
    if item is not None:
        items.ensure(db, item)
    job = db.execute("""INSERT INTO main.job(source, kind, item_id, state, retry_at, via, created_at, updated_at)
                        VALUES('import', ?, ?, ?, ?, 'app', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')""",
                     (kind, item, state, retry_at)).lastrowid
    db.commit()
    return job


def test_the_drain_runs_exactly_the_item_jobs_that_may_run_now(coll):
    db = coll.db
    item = coll.item('sets', '1000-1')
    ids = {case: insert(db, pipeline.KIND, *case, item=item) for case in CASES}
    ran = [r['id'] for r in Pipeline(db).drain(limit=1000)]
    assert sorted(ran) == sorted(ids[case] for case in RUNNABLE)
    assert ran == sorted(ran)


def test_the_drain_leaves_a_fetch_job_to_its_own_runner(coll):
    db = coll.db
    for case in CASES:
        insert(db, 'rebrickable_set', *case)
    assert Pipeline(db).drain(limit=1000) == []


def test_a_fetch_job_is_waiting_only_in_a_state_that_may_run_now(coll):
    db = coll.db
    for kind in jobs.KINDS:
        for case in CASES:
            job = insert(db, kind, *case)
            assert fetch_waiting(db) is (case in RUNNABLE), (kind, case)
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM main.job WHERE id=?', (job,))
            db.commit()
    insert(db, pipeline.KIND, 'queued', None)
    assert fetch_waiting(db) is False
