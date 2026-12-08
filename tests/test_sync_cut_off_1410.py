"""#1410: cut-off sync-log entries survive non-started takeovers and stop blocking jobs after 5 failures."""
import json

from brickwork.core import sync
from brickwork.core.sync import adapters
from brickwork.core.sync import run as sync_run
from brickwork.core.sync import run_job
from tests.app4 import app4, client  # noqa: F401
from tests.test_sync_rebrickable_page import db_of, pair, remote  # noqa: F401
from tests.test_sync_run_job import form_for, three_sends  # noqa: F401


def _cut_off_send_events(db, run_id):
    rows = db.execute("SELECT new_value FROM event WHERE entity_kind='sync' AND field='send' AND new_value IS NOT NULL").fetchall()
    return [e for e in (json.loads(r[0]) for r in rows) if e.get('run') == run_id and e.get('interrupted') is True]


def _run_events(db, run_id):
    rows = db.execute("SELECT new_value FROM event WHERE entity_kind='sync' AND field='run' AND new_value IS NOT NULL").fetchall()
    return [e for e in (json.loads(r[0]) for r in rows) if e.get('run') == run_id]


def test_cut_off_non_started_failed_stage_flushes_on_takeover(three_sends):
    """Point 1: a stored cut_off entry whose stage is already failed (not started) is flushed once and updates job_step."""
    pair, run_id, keys = three_sends
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id))
        run = sync_run.load(db, run_id)[0]
        run['stages'] = {'send': {'status': 'failed', 'message': run_job.INTERRUPTED_MESSAGE, 'counts': {'sent': 1, 'failed': 2}}}
        run['cut_off'] = ['send']
        sync._store_plan(db, run)

        run_job.drain(db)
        assert not sync_run.load(db, run_id)[0].get('cut_off')
        assert len(_cut_off_send_events(db, run_id)) == 1
        state, error = db.execute("SELECT state, error FROM job_step WHERE job_id=? AND name='send'", (job_id,)).fetchone()
        assert state == 'failed' and error == run_job.INTERRUPTED_MESSAGE
        assert db.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'done'


def test_cut_off_non_started_done_stage_flushes_on_takeover(three_sends):
    """Point 1: a stored cut_off entry whose stage is already done sets job_step done with count=total."""
    pair, run_id, keys = three_sends
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id))
        run = sync_run.load(db, run_id)[0]
        send_id = run['send']
        run['stages'] = {'send': {'status': 'done', 'counts': {'sent': 3, 'failed': 0, 'waiting': 0}}}
        run['cut_off'] = ['send']
        sync._store_plan(db, run)

        run_job.drain(db)
        assert not sync_run.load(db, run_id)[0].get('cut_off')
        rows = db.execute("SELECT new_value FROM event WHERE entity_kind='sync' AND field='send' AND new_value IS NOT NULL").fetchall()
        assert len([e for e in (json.loads(r[0]) for r in rows) if e.get('plan') == send_id]) == 1
        state, count, total, error = db.execute("SELECT state, count, total, error FROM job_step WHERE job_id=? AND name='send'", (job_id,)).fetchone()
        assert state == 'done' and count == total and error is None


def test_failing_cut_off_closes_job_after_five_tries(three_sends, monkeypatch):
    """Point 2: after 5 failed tries, cut_off is dropped, cut_off_lost is set, the job closes with the exact error and the run event is written."""
    pair, run_id, keys = three_sends
    real_send, send_state = adapters.RebrickableUser.send, {'n': 0}

    def crash_second_send(self, row, link, st):
        send_state['n'] += 1
        if send_state['n'] == 2:
            raise RuntimeError('boom')
        return real_send(self, row, link, st)

    def always_fail(*args):
        raise OSError('disk full')

    monkeypatch.setattr(adapters.RebrickableUser, 'send', crash_second_send)
    monkeypatch.setattr(run_job, '_record_cut_off', always_fail)
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id))
        run_job.drain(db)        # the pass that breaks is try 1
        assert sync_run.load(db, run_id)[0].get('cut_off_tries') == {'send': 1}
        for tries in range(2, 5):
            assert db.execute('SELECT state, error FROM job WHERE id=?', (job_id,)).fetchone()[1] is None
            db.execute("UPDATE job SET state='queued' WHERE id=?", (job_id,))
            db.commit()
            run_job.drain(db)        # one try per pass
            run = sync_run.load(db, run_id)[0]
            assert run.get('cut_off') == ['send'] and run.get('cut_off_tries') == {'send': tries}
            assert not run.get('cut_off_lost')
        db.execute("UPDATE job SET state='queued' WHERE id=?", (job_id,))
        db.commit()
        run_job.drain(db)        # try 5
        run = sync_run.load(db, run_id)[0]
        assert not run.get('cut_off') and run.get('cut_off_lost') is True
        state, error = db.execute('SELECT state, error FROM job WHERE id=?', (job_id,)).fetchone()
        assert state == 'failed'
        assert error == 'A record of this run could not be written to the sync log'
        assert len(_run_events(db, run_id)) == 1


def test_failing_cut_off_before_fifth_try_stays_open_and_fifth_in_applied_closes(three_sends, monkeypatch):
    """Point 2: before try 5 the job stays open with no error; try 5 in the applied branch closes it and stays idempotent."""
    pair, run_id, keys = three_sends

    def always_fail(*args):
        raise OSError('disk full')

    monkeypatch.setattr(run_job, '_record_cut_off', always_fail)
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id))
        run = sync_run.load(db, run_id)[0]
        run['stages'] = {'send': {'status': 'started'}}
        sync._store_plan(db, run)

        for tries in range(1, 5):
            run_job.drain(db)        # one try per pass
            run = sync_run.load(db, run_id)[0]
            assert run.get('cut_off') == ['send'] and run.get('cut_off_tries') == {'send': tries}
            assert not run.get('cut_off_lost')
            state, error = db.execute('SELECT state, error FROM job WHERE id=?', (job_id,)).fetchone()
            assert state not in ('done', 'failed') and error is None
            db.execute("UPDATE job SET state='queued' WHERE id=?", (job_id,))
            db.commit()
        run_job.drain(db)        # try 5 closes the job
        run = sync_run.load(db, run_id)[0]
        assert not run.get('cut_off')
        assert run.get('cut_off_lost') is True
        assert run.get('cut_off_tries') == {'send': 5}
        state, error = db.execute('SELECT state, error FROM job WHERE id=?', (job_id,)).fetchone()
        assert state == 'failed'
        assert error == 'A record of this run could not be written to the sync log'
        assert len(_run_events(db, run_id)) == 1

        db.execute("UPDATE job SET state='queued' WHERE id=?", (job_id,))
        db.commit()
        run_job.drain(db)        # already closed pass still keeps the exact error
        state, error = db.execute('SELECT state, error FROM job WHERE id=?', (job_id,)).fetchone()
        assert state == 'failed'
        assert error == 'A record of this run could not be written to the sync log'


def test_record_failing_on_resume_does_not_skip_the_stages_still_to_run(three_sends, monkeypatch):
    """A record left by an earlier pass fails once: the send still runs, and the record is written before the job closes."""
    pair, run_id, keys = three_sends
    real, calls = run_job._record_cut_off, []

    def fail_once(*args):
        calls.append(1)
        if len(calls) == 1:
            raise OSError('database is locked')
        return real(*args)

    monkeypatch.setattr(run_job, '_record_cut_off', fail_once)
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id))
        run = sync_run.load(db, run_id)[0]
        run['stages'] = {'parts': {'status': 'failed'}}
        run['cut_off'] = ['parts']
        sync._store_plan(db, run)

        run_job.drain(db)
        run = sync_run.load(db, run_id)[0]
        assert run['stages']['send']['status'] == 'done'
        assert not run.get('cut_off') and len(calls) == 2
        assert db.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'done'
