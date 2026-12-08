"""#1410: retry_send refuses while a run with cut_off has an unfinished job."""

import pytest
from werkzeug.datastructures import MultiDict

from brickwork.core import errors, sync
from brickwork.core.sync import run as sync_run
from brickwork.core.sync import run_job
from tests.test_sync_brickowl_run import LINK, BrickOwl, db, have, pair, remote  # noqa: F401

CUT_OFF_MESSAGE = "This run's record is still being written. Try again in a moment"


def _queued_run(db, remote, *, fail=None):
    remote.lots = {'owned': [], 'wanted': []}
    for number in ('1000-1', '1000-2'):
        have(db, number, 1)
    sync.link(db, 'brickowl', LINK)
    sync_run.save_choices(db, dict(owned_dir='to', wishlist_dir='off', wish_list='default', wishlist_id='8101'), 'brickowl')
    run_id = sync_run.start(db, source='brickowl')['id']
    run, plans = sync_run.load(db, run_id)
    form = {f"choice:{r['key']}": r['default'] for r in sync_run.rows(db, run, plans) if r['default']}
    if fail is not None:
        remote.fail['collection/create_lot'] = fail
    job_id = run_job.queue(db, run_id, MultiDict(form))
    return run_id, job_id


@pytest.mark.parametrize('state', ('queued', 'running', 'waiting_for_budget'))
def test_cut_off_with_unfinished_job_is_refused(db, remote, monkeypatch, state):
    run_id, job_id = _queued_run(db, remote, fail=[None, OSError('cut off')])
    run_job.drain(db)
    run = sync_run.load(db, run_id)[0]
    run['cut_off'] = {'at': '2026-12-08T00:00:00'}
    sync._store_plan(db, run)
    db.execute('UPDATE main.job SET state=? WHERE id=?', (state, job_id))
    db.commit()
    monkeypatch.setattr(sync, 'apply_send', lambda *a, **kw: pytest.fail('apply_send must not be called'))

    with pytest.raises(errors.ValidationFailed) as exc:
        sync_run.retry_send(db, run_id)
    assert str(exc.value) == CUT_OFF_MESSAGE


@pytest.mark.parametrize('state', ('done', 'failed'))
def test_cut_off_with_finished_job_is_not_refused(db, remote, state):
    run_id, job_id = _queued_run(db, remote, fail=[None, OSError('cut off')])
    run_job.drain(db)
    run = sync_run.load(db, run_id)[0]
    run['cut_off'] = {'at': '2026-12-08T00:00:00'}
    sync._store_plan(db, run)
    db.execute('UPDATE main.job SET state=? WHERE id=?', (state, job_id))
    db.commit()

    retried = sync_run.retry_send(db, run_id)
    assert retried['stages']['send']['status'] == 'done'


def test_cut_off_with_done_job_and_nothing_to_retry_raises_other_error(db, remote):
    run_id, _ = _queued_run(db, remote)
    run_job.drain(db)
    run = sync_run.load(db, run_id)[0]
    run['cut_off'] = {'at': '2026-12-08T00:00:00'}
    sync._store_plan(db, run)

    with pytest.raises(errors.ValidationFailed) as exc:
        sync_run.retry_send(db, run_id)
    assert str(exc.value) != CUT_OFF_MESSAGE
    assert str(exc.value) == 'Everything this run sent went through'


def test_no_cut_off_with_unfinished_job_keeps_still_running_refusal(db, remote, monkeypatch):
    run_id, _ = _queued_run(db, remote)
    monkeypatch.setattr(sync, 'apply_send', lambda *a, **kw: pytest.fail('apply_send must not be called'))

    with pytest.raises(errors.ValidationFailed) as exc:
        sync_run.retry_send(db, run_id)
    assert str(exc.value) == 'This run is still running'


def test_cut_off_missing_job_row_refuses_but_missing_job_id_does_not(db, remote, monkeypatch):
    run_id, _ = _queued_run(db, remote, fail=[None, OSError('cut off')])
    run_job.drain(db)
    run = sync_run.load(db, run_id)[0]
    run['cut_off'] = {'at': '2026-12-08T00:00:00'}
    run['job'] = 'missing-job-id'
    sync._store_plan(db, run)
    with monkeypatch.context() as mp:
        mp.setattr(sync, 'apply_send', lambda *a, **kw: pytest.fail('apply_send must not be called'))
        with pytest.raises(errors.ValidationFailed) as exc:
            sync_run.retry_send(db, run_id)
        assert str(exc.value) == CUT_OFF_MESSAGE

    run.pop('job', None)
    sync._store_plan(db, run)
    retried = sync_run.retry_send(db, run_id)
    assert retried['stages']['send']['status'] == 'done'
