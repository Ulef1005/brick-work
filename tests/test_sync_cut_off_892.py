"""#892: a cut-off send stage's sync-log entry is persisted on the run and written once on takeover."""
import json

from brickwork.core.sync import adapters
from brickwork.core.sync import run as sync_run
from brickwork.core.sync import run_job
from tests.app4 import app4, client  # noqa: F401
from tests.test_sync_rebrickable_page import db_of, pair, remote  # noqa: F401
from tests.test_sync_run_job import form_for, three_sends  # noqa: F401


def _cut_off_send_events(db, run_id):
    rows = db.execute("SELECT new_value FROM event WHERE entity_kind='sync' AND field='send'").fetchall()
    return [e for e in (json.loads(r[0]) for r in rows if r[0]) if e.get('run') == run_id and e.get('interrupted') is True]


def test_a_cut_off_send_entry_that_fails_once_is_written_once_on_takeover(three_sends, monkeypatch):
    pair, run_id, keys = three_sends
    real_send, send_state = adapters.RebrickableUser.send, {'n': 0}

    def crash_second_send(self, row, link, st):
        send_state['n'] += 1
        if send_state['n'] == 2:
            raise RuntimeError('boom')
        return real_send(self, row, link, st)

    real_record, record_state = run_job._record_cut_off, {'calls': 0}

    def fail_once_record(db, job, run, plans, name):
        record_state['calls'] += 1
        if record_state['calls'] == 1:
            raise OSError('disk full')
        return real_record(db, job, run, plans, name)

    monkeypatch.setattr(adapters.RebrickableUser, 'send', crash_second_send)
    monkeypatch.setattr(run_job, '_record_cut_off', fail_once_record)
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id))
        run_job.drain(db)
        assert record_state['calls'] == 1
        assert db.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] not in ('done', 'failed')
        run = sync_run.load(db, run_id)[0]
        assert run['applied'] and run.get('cut_off') == ['send']
        assert _cut_off_send_events(db, run_id) == []

        db.execute("UPDATE job SET state='queued' WHERE id=?", (job_id,))
        db.commit()
        run_job.drain(db)
        assert record_state['calls'] == 2
        assert db.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'failed'
        assert not sync_run.load(db, run_id)[0].get('cut_off')
        assert len(_cut_off_send_events(db, run_id)) == 1

        db.execute("UPDATE job SET state='queued' WHERE id=?", (job_id,))
        db.commit()
        run_job.drain(db)
        assert len(_cut_off_send_events(db, run_id)) == 1


def test_the_same_cut_off_record_is_written_once(three_sends):
    """#892: a stop between the record and the run file's write leaves the name pending; the next try adds no second entry."""
    pair, run_id, keys = three_sends
    with db_of(pair) as db:
        run = sync_run.load(db, run_id)[0]
        run['stages'] = {'send': {'status': 'failed', 'counts': {'sent': 1}}}
        job = dict(id='j', via='app', actor=None)
        plans = sync_run.load_plans(db, run)
        run_job._record_cut_off(db, job, run, plans, 'send')
        run_job._record_cut_off(db, job, run, plans, 'send')
        assert len(_cut_off_send_events(db, run_id)) == 1


def test_a_takeover_of_a_started_send_whose_record_fails_writes_it_later(three_sends, monkeypatch):
    """#892: the owner died mid-send; the record fails in the takeover and in its failure path, and the next try writes it once."""
    from brickwork.core import sync
    pair, run_id, keys = three_sends
    real_record, calls = run_job._record_cut_off, {'n': 0}

    def fail_twice(*args):
        calls['n'] += 1
        if calls['n'] < 3:
            raise OSError('disk full')
        return real_record(*args)

    monkeypatch.setattr(run_job, '_record_cut_off', fail_twice)
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id))
        run = sync_run.load(db, run_id)[0]
        run['stages'] = {'send': {'status': 'started'}}
        sync._store_plan(db, run)
        run_job.drain(db)
        assert sync_run.load(db, run_id)[0].get('cut_off') == ['send']
        assert db.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] not in ('done', 'failed')
        db.execute("UPDATE job SET state='queued' WHERE id=?", (job_id,))
        db.commit()
        run_job.drain(db)
        assert not sync_run.load(db, run_id)[0].get('cut_off')
        assert len(_cut_off_send_events(db, run_id)) == 1
