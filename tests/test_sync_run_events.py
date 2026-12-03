"""The events a run reports are the pull events in order, once, whether the job settles normally or fails unexpectedly."""
import json

from brickwork.core import sync
from brickwork.core.sync import run as sync_run
from brickwork.core.sync import run_job
from tests.app4 import app4, client  # noqa: F401
from tests.test_sync_rebrickable_page import db_of, pair, remote  # noqa: F401
from tests.test_sync_run_job import form_for, three_sends  # noqa: F401


def _queued_run_with_events(db, run_id):
    job_id = run_job.queue(db, run_id, form_for(db, run_id))
    run = sync_run.load(db, run_id)[0]
    run['stages'] = {'pull': dict(status='done', event=9001), 'fields': dict(status='done', event=9002)}
    sync._store_plan(db, run)
    return job_id


def _run_entries(db):
    return [json.loads(r[0]) for r in db.execute("SELECT new_value FROM event WHERE entity_kind='sync' AND field='run'")]


def test_a_failed_job_reports_the_pull_and_fields_events_once(three_sends):  # noqa: F811
    pair, run_id, keys = three_sends
    with db_of(pair) as db:
        job_id = _queued_run_with_events(db, run_id)
        run_job._fail_unexpected(db, job_id)
        run = sync_run.load(db, run_id)[0]
        assert run['applied']['events'] == [9001, 9002]
        assert [e['events'] for e in _run_entries(db)] == [[9001, 9002]]


def test_a_settled_job_reports_the_same_events(three_sends):  # noqa: F811
    pair, run_id, keys = three_sends
    with db_of(pair) as db:
        job_id = _queued_run_with_events(db, run_id)
        job = db.execute('SELECT * FROM job WHERE id=?', (job_id,)).fetchone()
        run_job._settle_done(db, job, sync_run.load(db, run_id)[0])
        assert sync_run.load(db, run_id)[0]['applied']['events'] == [9001, 9002]
        assert [e['events'] for e in _run_entries(db)] == [[9001, 9002]]
