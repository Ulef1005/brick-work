"""P143 #1082: the Jobs page marks a job interrupted only when it is running and its owner is not alive."""
from brickwork.core import pipeline
from brickwork.web import admin_ops
from tests.app4 import coll, pair  # noqa: F401  (the fixtures)


def _job(coll, state, owner=None):
    stamp = '2026-11-04T10:00:00.000Z'
    coll.sql("INSERT INTO job(source,kind,state,via,created_at,updated_at) VALUES('rebrickable','rebrickable_set',?,'app',?,?)", (state, stamp, stamp))
    job = coll.db.execute('SELECT max(id) FROM job').fetchone()[0]
    if owner:
        coll.sql("INSERT INTO job_owner(job_id, pid, claimed_at, boot_id, start_ticks) VALUES(?, 1, ?, 'boot-a', 5000)", (job, stamp))
    return job


def test_the_jobs_page_marks_only_a_running_job_without_a_live_owner_as_interrupted(coll, pair, monkeypatch):
    monkeypatch.setattr(admin_ops, 'brickwork_path', lambda: pair)
    alive = {}
    monkeypatch.setattr(pipeline, 'owner_pid_alive', lambda pid, boot, ticks, path=None, job=None: alive.get(job, False))
    running_live = _job(coll, 'running', owner=True)
    running_none = _job(coll, 'running')
    running_dead = _job(coll, 'running', owner=True)
    waiting_owned = _job(coll, 'waiting_for_budget', owner=True)
    waiting_none = _job(coll, 'waiting_for_budget')
    alive.update({running_live: True, waiting_owned: False})
    flags = {job['id']: job['interrupted'] for job in admin_ops.tools_read('jobs')['jobs']}
    assert flags[running_live] is False
    assert flags[running_none] is True
    assert flags[running_dead] is True      # a killed worker: the owner row is left, its process is gone
    assert flags[waiting_owned] is False
    assert flags[waiting_none] is False


def test_a_claim_committed_while_the_page_reads_does_not_flag_the_job_interrupted(coll, pair, monkeypatch):
    # #1250 (item 12): owners and jobs come from one read snapshot, so a worker's claim landing between the two reads is not seen half.
    from contextlib import closing
    from brickwork.core import admin
    from brickwork.core.connect import connect
    monkeypatch.setattr(admin_ops, 'brickwork_path', lambda: pair)
    monkeypatch.setattr(pipeline, 'owner_pid_alive', lambda pid, boot, ticks, path=None, job=None: True)
    queued = _job(coll, 'queued')
    real_jobs = admin.jobs

    def claim_then_read(db, *args, **kwargs):
        with closing(connect(pair)) as other:                     # the worker's claim commits after the owners were read
            other.execute("UPDATE job SET state='running' WHERE id=?", (queued,))
            other.execute("INSERT INTO job_owner(job_id, pid, claimed_at) VALUES(?, 1, '2026-11-04T10:00:01.000Z')", (queued,))
            other.commit()
        return real_jobs(db, *args, **kwargs)
    monkeypatch.setattr(admin, 'jobs', claim_then_read)
    flags = {job['id']: (job['state'], job['interrupted']) for job in admin_ops.tools_read('jobs')['jobs']}
    assert flags[queued] == ('queued', False)


def test_a_job_that_finishes_while_the_page_reads_is_not_flagged_interrupted(coll, pair, monkeypatch):
    # #1250 review round 3: the worker finishes and exits after the snapshot, before its liveness is checked.
    from contextlib import closing
    from brickwork.core.connect import connect
    monkeypatch.setattr(admin_ops, 'brickwork_path', lambda: pair)
    running = _job(coll, 'running', owner=True)

    def finished_meanwhile(pid, boot, ticks, path=None, job=None):
        with closing(connect(pair)) as other:
            other.execute("UPDATE job SET state='done' WHERE id=?", (job,))
            other.execute('DELETE FROM job_owner WHERE job_id=?', (job,))
            other.commit()
        return False
    monkeypatch.setattr(pipeline, 'owner_pid_alive', finished_meanwhile)
    flags = {job['id']: job['interrupted'] for job in admin_ops.tools_read('jobs')['jobs']}
    assert flags[running] is False
