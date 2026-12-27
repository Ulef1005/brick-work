"""#685 slice 1: a sync run as a durable `sync_run` job: queue, the drainer, per-call progress, stop, budget wait and takeover."""
from contextlib import closing
import json
import os
import sqlite3

import pytest
from werkzeug.datastructures import MultiDict

from brickwork.core import drainer, errors, sync
from brickwork.core.connect import connect
from brickwork.core.sources.base import SourceError, WaitingForBudget
from brickwork.core.sync import adapters
from brickwork.core.sync import run as sync_run
from brickwork.core.sync import run_job
from brickwork.store4 import jobs
from tests.app4 import Coll, app4, client  # noqa: F401
from tests.test_sync_rebrickable_page import connected, db_of, pair, remote, start, token  # noqa: F401
from brickwork.core.sync import lost_parts_send
from brickwork.core.sources.base import KeyRejected

@pytest.fixture(autouse=True)
def _lost_parts_send_unlocked(monkeypatch):
    """The send is locked for now (#469); these tests cover the code behind the lock. `test_lost_parts_send_lock.py` covers the lock."""
    monkeypatch.setattr(lost_parts_send, 'SEND_LOCKED', False)


def sends(db, run_id):
    """The keys of the rows this run could send, from the preview."""
    run, plans = sync_run.load(db, run_id)
    return [r['key'] for r in sync_run.rows(db, run, plans) if any(o['id'] == 'send' for o in r['options'])]


def form_for(db, run_id, *, send=True):
    """What the preview posts by default, with every sendable row set to send (or left on keep)."""
    run, plans = sync_run.load(db, run_id)
    fields = []
    for row in sync_run.rows(db, run, plans):
        ids = [o['id'] for o in row['options']]
        if send and 'send' in ids:
            fields.append(('choice:' + row['key'], 'send'))
        elif row['default']:
            fields.append(('choice:' + row['key'], row['default']))
    return MultiDict(fields)


@pytest.fixture
def three_sends(client, remote, pair):  # noqa: F811
    """A connected run whose preview has several rows that can be sent: a set only here and two that differ."""
    csrf = connected(client, pair)
    with db_of(pair) as db:
        for number in ('1000-4', '2070-1', '2070-1', '1000-2', '1000-2'):
            Coll(db).add_copy(number)
    run_id = start(client, csrf)
    with db_of(pair) as db:
        keys = sends(db, run_id)
    assert len(keys) >= 3, keys
    return pair, run_id, keys


def test_queue_makes_one_job_with_a_step_per_stage(three_sends, remote):
    pair, run_id, keys = three_sends
    with db_of(pair) as db:
        with pytest.raises(errors.ValidationFailed, match='Choose one of the offered changes'):
            run_job.queue(db, run_id, MultiDict([('choice:' + keys[0], 'bogus')]))
        form = form_for(db, run_id)
        job_id = run_job.queue(db, run_id, form, via='unexpected', actor='tester')
        job = db.execute('SELECT * FROM job WHERE id=?', (job_id,)).fetchone()
        assert (job['kind'], job['via'], job['actor'], job['state']) == ('sync_run', 'app', 'tester', 'queued')
        steps = {s['name']: s for s in db.execute('SELECT * FROM job_step WHERE job_id=?', (job_id,))}
        assert steps['send']['total'] == len(keys) and steps['send']['count'] == 0
        assert run_job.queue(db, run_id, form) == job_id
        assert db.execute("SELECT count(*) FROM job WHERE kind='sync_run'").fetchone()[0] == 1


def test_the_job_applies_what_run_apply_applies(client, remote, pair):  # noqa: F811
    csrf = connected(client, pair)
    with db_of(pair) as db:
        Coll(db).add_copy('1000-4')
    run_id = start(client, csrf)
    with db_of(pair) as db:
        form = form_for(db, run_id, send=False)
        job_id = run_job.queue(db, run_id, form)
        assert run_job.drain(db)
        run = sync_run.load(db, run_id)[0]
        assert run['applied'] and 'applying' not in run
        assert db.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'done'
        assert db.execute('SELECT count(*) FROM job_owner').fetchone()[0] == 0
        assert len(db.execute("SELECT 1 FROM event WHERE entity_kind='sync' AND field='run'").fetchall()) == 1
        assert run['stages']['pull']['status'] in ('done', 'none')
        events = run['applied']['events']
        assert run_job.progress(db, run_id)['state'] == 'done'
        if events:
            sync_run.undo_run(db, events[0])


def test_progress_rises_per_send_call(three_sends, monkeypatch):
    pair, run_id, keys = three_sends
    seen = []
    real = adapters.RebrickableUser.send

    def watch(self, row, link, state):
        with closing(connect(pair)) as probe:
            seen.append(run_job.progress(probe, run_id))
        return real(self, row, link, state)

    monkeypatch.setattr(adapters.RebrickableUser, 'send', watch)
    with db_of(pair) as db:
        run_job.queue(db, run_id, form_for(db, run_id))
        first = run_job.progress(db, run_id)
        assert first['state'] == 'queued' and first['done'] == 0 and first['requests_per_second'] is None
        run_job.drain(db)
        last = run_job.progress(db, run_id)
    sent = [s for s in seen if s['stages'] and any(st['name'] == 'send' for st in st_list(s))]
    assert [next(st['done'] for st in st_list(s) if st['name'] == 'send') for s in sent] == list(range(len(keys)))
    assert all(s['now'] for s in sent) and last['state'] == 'done' and last['done'] == last['total']


def st_list(snapshot):
    return snapshot['stages']


def test_stop_after_this_one_leaves_the_rest_unsent(three_sends, monkeypatch):
    pair, run_id, keys = three_sends
    calls = []
    real = adapters.RebrickableUser.send

    def first_then_stop(self, row, link, state):
        calls.append(row['key'])
        if len(calls) == 1:
            with closing(connect(pair)) as other:
                assert run_job.request_stop(other, run_id)
        return real(self, row, link, state)

    monkeypatch.setattr(adapters.RebrickableUser, 'send', first_then_stop)
    with db_of(pair) as db:
        run_job.queue(db, run_id, form_for(db, run_id))
        run_job.drain(db)
        run = sync_run.load(db, run_id)[0]
        job = db.execute("SELECT state, error FROM job WHERE kind='sync_run'").fetchone()
    assert len(calls) == 1
    assert run['stages']['send']['status'] == 'stopped' and run['applied']
    assert tuple(job) == ('done', 'Stopped at your request')


def test_a_stage_that_was_started_is_never_run_again_after_a_takeover_but_can_be_retried(three_sends, monkeypatch):
    pair, run_id, keys = three_sends
    real, gate = adapters.RebrickableUser.send, {'open': False}

    def guarded(self, row, link, state):
        assert gate['open'], 'a send ran again'
        return real(self, row, link, state)

    monkeypatch.setattr(adapters.RebrickableUser, 'send', guarded)
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id))
        run = sync_run.load(db, run_id)[0]
        run['stages']['send'] = {'status': 'started'}
        run.setdefault('job_progress', {})['in_flight'] = next(k for k, v in run['job_form']['chosen'].items() if v in ('send', 'remove'))
        sync._store_plan(db, run)
        db.execute("UPDATE job SET state='running' WHERE id=?", (job_id,))
        db.execute('INSERT INTO job_owner(job_id, pid, claimed_at) VALUES(?, 999999999, ?)', (job_id, '2026-01-01T00:00:00.000Z'))
        db.commit()
        run_job.drain(db)
        run = sync_run.load(db, run_id)[0]
        stage = run['stages']['send']
        assert stage['status'] == 'failed' and stage['message'] == run_job.INTERRUPTED_MESSAGE and run['applied']
        assert {r['key'] for r in stage['results']} == set(sends(db, run_id)) and sorted(r['result'] for r in stage['results']) == ['failed'] * (len(stage['results']) - 1) + ['unknown']
        gate['open'] = True
        unknown = [r['key'] for r in stage['results'] if r['result'] == 'unknown']
        assert sync_run.retry_send(db, run_id)['stages']['send']['status'] == 'failed'            # the row that was in flight is left unless asked for
        retried = sync_run.retry_send(db, run_id, also=unknown)
        assert retried['stages']['send']['status'] == 'done'


def test_the_synchronous_paths_leave_a_queued_run_alone(three_sends, monkeypatch):
    pair, run_id, keys = three_sends
    monkeypatch.setattr(adapters.RebrickableUser, 'send', lambda *a, **k: pytest.fail('a send ran'))
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id))
        assert sync_run.apply(db, run_id, form_for(db, run_id))['job'] == job_id
        with pytest.raises(errors.ValidationFailed, match='already run'):
            sync_run.save_pick(db, run_id, [])
        with pytest.raises(errors.ValidationFailed, match='still running'):
            sync_run.retry_send(db, run_id)


def test_stop_reaches_a_job_waiting_for_the_budget(three_sends, monkeypatch):
    pair, run_id, keys = three_sends
    monkeypatch.setattr(adapters.RebrickableUser, 'send', lambda *a, **k: (_ for _ in ()).throw(WaitingForBudget('rebrickable', '2099-01-01T00:00:00+00:00')))
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id))
        run_job.drain(db)
        assert db.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'waiting_for_budget'
        assert run_job.request_stop(db, run_id)
        run_job.drain(db)
        job = db.execute('SELECT state, error FROM job WHERE id=?', (job_id,)).fetchone()
        assert tuple(job) == ('done', 'Stopped at your request') and sync_run.load(db, run_id)[0]['applied']


def test_a_budget_wait_ends_the_job_waiting_and_a_later_drain_resumes_unsent_rows(three_sends, monkeypatch):
    pair, run_id, keys = three_sends
    real = adapters.RebrickableUser.send
    sent, mode = [], {'wait': True}

    def limited(self, row, link, state):
        if mode['wait'] and len(sent) == 1:
            raise WaitingForBudget('rebrickable', '2099-01-01T00:00:00+00:00')
        sent.append(row['key'])
        return real(self, row, link, state)

    monkeypatch.setattr(adapters.RebrickableUser, 'send', limited)
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id))
        run_job.drain(db)
        job = db.execute('SELECT state, error_code, retry_at FROM job WHERE id=?', (job_id,)).fetchone()
        assert job['state'] == 'waiting_for_budget' and job['error_code'] == 'budget' and job['retry_at']
        assert db.execute('SELECT count(*) FROM job_owner').fetchone()[0] == 0
        assert run_job.drain(db) == []
        db.execute("UPDATE job SET retry_at='2000-01-01T00:00:00.000Z' WHERE id=?", (job_id,))
        db.commit()
        mode['wait'] = False
        run_job.drain(db)
        assert db.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'done'
    assert sorted(sent) == sorted(set(sent)) and len(sent) == len(keys)


def test_the_embedded_drainer_runs_a_queued_run_and_the_job_body_names_a_dead_owner(three_sends, client):  # noqa: F811
    pair, run_id, keys = three_sends
    from flask import g
    from brickwork.api2 import jobs as api_jobs
    reader = {'name': 'test', 'scopes': ['read'], 'expires_at': None}         # who asks: a request sets it when it signs in
    with client.application.app_context(), db_of(pair) as db:
        g.api_identity = reader
        job_id = run_job.queue(db, run_id, form_for(db, run_id))
        db.execute("UPDATE job SET state='running' WHERE id=?", (job_id,))
        db.execute('INSERT INTO job_owner(job_id, pid, claimed_at) VALUES(?, 999999999, ?)', (job_id, '2026-01-01T00:00:00.000Z'))
        db.commit()
        body = api_jobs.job_body(db, job_id)
        assert body['kind'] == 'sync_run' and body['interrupted'] is True
    drainer.drain_once(str(pair))
    with client.application.app_context(), db_of(pair) as db:
        g.api_identity = reader
        assert db.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'done'
        assert api_jobs.job_body(db, job_id)['interrupted'] is False


def test_the_plan_does_not_expire_while_the_job_works(three_sends, monkeypatch):
    from datetime import datetime, timedelta, timezone
    pair, run_id, keys = three_sends
    monkeypatch.setattr(sync, 'PLAN_TTL', timedelta(hours=1))
    old = (datetime.now(timezone.utc) - timedelta(minutes=50)).isoformat()
    with db_of(pair) as db:
        run = sync_run.load(db, run_id)[0]
        run['created_at'] = old
        sync._store_plan(db, run)
        run_job.queue(db, run_id, form_for(db, run_id))
        run_job.drain(db)
        assert sync_run.load(db, run_id)[0]['created_at'] > old


def test_stop_on_a_waiting_job_keeps_the_rows_for_retry(three_sends, monkeypatch):
    pair, run_id, keys = three_sends
    real, state = adapters.RebrickableUser.send, {'sent': 0, 'mode': 'wait'}

    def send(self, row, link, st):
        if state['sent'] >= 1 and state['mode'] == 'wait':
            raise WaitingForBudget('rebrickable', '2099-01-01T00:00:00+00:00')
        state['sent'] += 1
        return real(self, row, link, st)

    monkeypatch.setattr(adapters.RebrickableUser, 'send', send)
    with db_of(pair) as db:
        run_job.queue(db, run_id, form_for(db, run_id))
        run_job.drain(db)
        assert run_job.request_stop(db, run_id)
        run_job.drain(db)
        stage = sync_run.load(db, run_id)[0]['stages']['send']
        assert stage['status'] == 'stopped' and len(stage['results']) == len(keys)
        state['mode'] = 'go'
        state['sent'] = 0
        assert sync_run.retry_send(db, run_id)['stages']['send']['status'] == 'done'


def test_an_unexpected_error_fails_the_job_and_the_run_still_shows_what_happened(three_sends, monkeypatch):
    pair, run_id, keys = three_sends
    real, state = adapters.RebrickableUser.send, {'n': 0, 'crash': True}

    def send(self, row, link, st):
        state['n'] += 1
        if state['n'] == 2 and state['crash']:
            raise RuntimeError('boom')
        return real(self, row, link, st)

    monkeypatch.setattr(adapters.RebrickableUser, 'send', send)
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id))
        run_job.drain(db)
        job = db.execute('SELECT state, error_code FROM job WHERE id=?', (job_id,)).fetchone()
        assert tuple(job) == ('failed', 'source_error')
        run = sync_run.load(db, run_id)[0]
        assert run['applied'] and 'applying' not in run and run['stages']['send']['status'] == 'failed'
        assert db.execute("SELECT count(*) FROM event WHERE entity_kind='sync' AND field='run'").fetchone()[0] == 1       # undo finds the run
        state['crash'] = False
        unknown = [r['key'] for r in run['stages']['send']['results'] if r['result'] == 'unknown']
        assert sync_run.retry_send(db, run_id, also=unknown)['stages']['send']['status'] == 'done'



def test_the_job_sends_lost_parts_out_one_call_with_one_audit_entry(client, remote, pair):  # noqa: F811
    from brickwork.core.sync import lost_parts_send
    from tests.test_bw_sync_lost_parts import copy_of, raw
    csrf = connected(client, pair)
    with db_of(pair) as db:
        copy_of(db, '1000-1', marks=[('3001', '4', 3)])
    remote.lists[1] = {'1000-1': 1}
    remote.lost = [raw('1000-1', '3001', 4, 1, number=1)]
    run_id = start(client, csrf, lost_dir='to', owned_dir='off', wishlist_dir='off', send_rule='per_part')
    key = lost_parts_send.row_key('1000-1', '3001', 4, False)
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, MultiDict([('lostsend', key)]))
        assert [s['name'] for s in db.execute('SELECT name FROM job_step WHERE job_id=?', (job_id,))] == ['lost_out']
        run_job.drain(db)
        stage = sync_run.load(db, run_id)[0]['stages']['lost_out']
        assert stage['status'] == 'done' and stage['counts'] == dict(sent=1, failed=0, waiting=0)
        step = db.execute('SELECT count, total, state FROM job_step WHERE job_id=?', (job_id,)).fetchone()
        assert tuple(step) == (1, 1, 'done')
        assert len(db.execute("SELECT 1 FROM event WHERE entity_kind='sync' AND field='send'").fetchall()) == 1
    assert [(m, d) for m, p, d in remote.lost_writes] == [('DELETE', ''), ('POST', 'inv_part_id=1&lost_quantity=3')]


def test_a_run_that_never_began_is_released_when_the_job_fails_at_once(three_sends, monkeypatch):
    pair, run_id, keys = three_sends
    monkeypatch.setattr(run_job, '_run_one', lambda *a, **k: (_ for _ in ()).throw(OSError('disk full')))
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id))
        run_job.drain(db)
        assert db.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'failed'
        assert {r[0] for r in db.execute('SELECT state FROM job_step WHERE job_id=?', (job_id,))} == {'failed'}
        run = sync_run.load(db, run_id)[0]
        assert not run.get('applied') and not run.get('job') and 'applying' not in run
        assert 'write_failed' not in run      # nothing ran: the next try of this run carries no warning over
        assert run_job.queue(db, run_id, form_for(db, run_id)) != job_id


def test_a_failing_send_unit_keeps_the_rows_the_plan_holds(three_sends, monkeypatch):
    import sqlite3
    pair, run_id, keys = three_sends
    real, state = adapters.RebrickableUser.send, {'n': 0}

    def send(self, row, link, st):
        state['n'] += 1
        if state['n'] == 2:
            raise sqlite3.OperationalError('database is locked')
        return real(self, row, link, st)

    monkeypatch.setattr(adapters.RebrickableUser, 'send', send)
    with db_of(pair) as db:
        run_job.queue(db, run_id, form_for(db, run_id))
        run_job.drain(db)
        stage = sync_run.load(db, run_id)[0]['stages']['send']
        assert stage['status'] == 'failed' and len(stage['results']) == len(keys)
        assert stage['counts'].get('failed') and sync_run.retry_send(db, run_id)['stages']['send']['status'] == 'done'


def test_a_run_settled_before_its_job_closed_ends_done_when_a_sub_plan_is_gone(client, remote, pair):  # noqa: F811
    """Round 3 of the #1205 review: the crash-recovery branch reads the run record alone; a missing sub-plan does not fail the job."""
    csrf = connected(client, pair)
    with db_of(pair) as db:
        Coll(db).add_copy('1000-4')
    run_id = start(client, csrf)
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id, send=False))
        run = sync.load_plan(db, run_id, 'run')
        run['applied'] = dict(at=sync_run.now().isoformat(), events=[])      # settled in the run, the process stopped before the job
        sync._store_plan(db, run)
        sub = next(run[name] for name in ('pull', 'send', 'parts', 'fields') if run.get(name))
        (sync._root(db) / (sub + '.json')).unlink()
        assert run_job.drain(db)
        assert db.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'done'


def test_queue_on_an_applied_run_returns_as_before_when_a_sub_plan_is_gone(client, remote, pair):  # noqa: F811
    csrf = connected(client, pair)
    run_id = start(client, csrf, wishlist_dir='off', owned_dir='into')
    with db_of(pair) as db:
        applied = sync_run.apply(db, run_id, form_for(db, run_id, send=False))
        sub = next(applied[name] for name in ('pull', 'send', 'parts', 'fields') if applied.get(name))
        (sync._root(db) / (sub + '.json')).unlink()
        assert run_job.queue(db, run_id, MultiDict()) is None


def test_an_applied_run_comes_back_even_when_a_sub_plan_has_expired(client, remote, pair):  # noqa: F811
    """Round 2 of the #1205 review: the run record decides first; its sub-plans are loaded only for a run still to apply."""
    csrf = connected(client, pair)
    first = start(client, csrf, wishlist_dir='off', owned_dir='into')
    with db_of(pair) as db:
        applied = sync_run.apply(db, first, form_for(db, first, send=False))
        assert applied.get('applied')
        sub = next(applied[name] for name in ('pull', 'send', 'parts', 'fields') if applied.get(name))
        (sync._root(db) / (sub + '.json')).unlink()
        again = sync_run.apply(db, first, MultiDict())
        assert again['applied'] == applied['applied']


@pytest.mark.parametrize('by_job', [True, False])
def test_a_run_with_nothing_to_add_still_marks_the_rows_that_match(client, remote, pair, by_job):  # noqa: F811
    """#531: the first run after the upgrade, when the copies here already match the site."""
    csrf = connected(client, pair)
    first = start(client, csrf, wishlist_dir='off', owned_dir='into')
    with db_of(pair) as db:
        sync_run.apply(db, first, form_for(db, first, send=False))        # now the copies here match
        db.execute('DELETE FROM main.synced_from')
        db.commit()
    run_id = start(client, csrf, wishlist_dir='off', owned_dir='into')
    nothing = MultiDict()
    with db_of(pair) as db:
        copies = db.execute('SELECT count(*) FROM main.copy WHERE archived_at IS NULL').fetchone()[0]
        if by_job:
            job_id = run_job.queue(db, run_id, nothing)
            assert [tuple(r) for r in db.execute('SELECT name, total FROM job_step WHERE job_id=?', (job_id,))] == [('pull', 0)]
            run_job.drain(db)
            assert db.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'done'
        else:
            sync_run.apply(db, run_id, nothing)
        stage = sync_run.load(db, run_id)[0]['stages']['pull']
        assert stage['status'] == 'done' and not any(stage['counts'].values()), stage
        marked = db.execute('SELECT count(DISTINCT copy_id) FROM main.synced_from WHERE copy_id IS NOT NULL').fetchone()[0]
        assert marked > 0 and db.execute('SELECT count(*) FROM main.copy WHERE archived_at IS NULL').fetchone()[0] == copies
        sync_run.undo_run(db, stage['event'])
        assert db.execute('SELECT count(*) FROM main.synced_from').fetchone()[0] == 0


def _matching(client, remote, pair, **directions):
    """A run whose copies here already match the site and carry no Last synced from yet."""
    csrf = connected(client, pair)
    first = start(client, csrf, wishlist_dir='off', owned_dir='into')
    with db_of(pair) as db:
        sync_run.apply(db, first, form_for(db, first, send=False))
        db.execute('DELETE FROM main.synced_from')
        db.commit()
    return start(client, csrf, **{'wishlist_dir': 'off', 'owned_dir': 'into', **directions})


def test_stopping_a_queued_mark_only_run_leaves_no_step_waiting(client, remote, pair):  # noqa: F811
    run_id = _matching(client, remote, pair)
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, MultiDict())
        assert run_job.request_stop(db, run_id)
        run_job.drain(db)
        assert not db.execute("SELECT 1 FROM job_step WHERE job_id=? AND state='queued'", (job_id,)).fetchall()
        assert db.execute('SELECT count(*) FROM main.synced_from').fetchone()[0] == 0


def test_a_kind_that_does_not_come_in_is_not_marked(client, remote, pair):  # noqa: F811
    run_id = _matching(client, remote, pair, owned_dir='off', wishlist_dir='into')
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        assert sync_run.marked_rows(db, run, plans) == 0
        sync_run.apply(db, run_id, MultiDict())
        assert db.execute('SELECT count(*) FROM main.synced_from WHERE copy_id IS NOT NULL').fetchone()[0] == 0


def test_a_mark_only_pull_runs_no_lost_parts_step_and_renames_no_list(client, remote, pair, monkeypatch):  # noqa: F811
    from brickwork.core.sync import lost_parts
    run_id = _matching(client, remote, pair, lost_dir='into')
    monkeypatch.setattr(lost_parts, 'apply', lambda *a, **k: pytest.fail('the Lost Parts step ran'))
    monkeypatch.setattr(sync, '_apply_lists', lambda *a, **k: pytest.fail('list names were changed'))
    with db_of(pair) as db:
        plan = sync.load_plan(db, sync_run.load(db, run_id)[0]['pull'])
        plan['lists'] = dict(plan['lists'], preview=[dict(key='1', action='rename', sets=2, choices=['rename', 'keep'])])      # a list renamed there
        sync._store_plan(db, plan)
        sync_run.apply(db, run_id, MultiDict())
        stage = sync_run.load(db, run_id)[0]['stages']['pull']
        assert stage['status'] == 'done' and stage['lists_changed'] == 0, stage


def test_a_released_run_runs_every_stage_chosen_on_the_next_try(three_sends, monkeypatch):
    """A failure after a stage recorded `none` and before the next began releases the run; the record must not make the next try skip it."""
    pair, run_id, keys = three_sends
    real = run_job._run_one

    def records_none_then_fails(db, job, http):
        run = sync_run.load(db, run_id)[0]
        run['stages'] = {'pull': {'status': 'none'}}
        sync._store_plan(db, run)
        raise RuntimeError('boom')

    monkeypatch.setattr(run_job, '_run_one', records_none_then_fails)
    with db_of(pair) as db:
        run_job.queue(db, run_id, form_for(db, run_id, send=False))
        run_job.drain(db)
        released = sync_run.load(db, run_id)[0]
        assert not released.get('job') and released['stages'] == {}
        monkeypatch.setattr(run_job, '_run_one', real)
        job_id = run_job.queue(db, run_id, form_for(db, run_id, send=False))       # the second try, with rows chosen to come in
        run_job.drain(db)
        assert sync_run.load(db, run_id)[0]['stages']['pull']['status'] == 'done'
        assert not db.execute("SELECT 1 FROM job_step WHERE job_id=? AND state='queued'", (job_id,)).fetchall()


@pytest.mark.parametrize('owned,wished', [('into', 'off'), ('off', 'into'), ('to', 'into'), ('off', 'off')])
def test_a_pull_marks_only_the_kinds_that_come_in(client, remote, pair, owned, wished):  # noqa: F811
    from brickwork.core.sync import run as runs
    csrf = connected(client, pair)
    run_id = start(client, csrf, owned_dir='into', wishlist_dir='into')
    ways = dict(owned=owned, wishlist=wished)
    with db_of(pair) as db:
        plan_id = sync_run.load(db, run_id)[0]['pull']
        sync.apply_pull(db, plan_id, None, incoming=runs.kinds_in(ways))      # a pull that takes rows in
        copies = db.execute('SELECT count(*) FROM main.synced_from WHERE copy_id IS NOT NULL OR stock_id IS NOT NULL').fetchone()[0]
        wishes = db.execute('SELECT count(*) FROM main.synced_from WHERE wish_id IS NOT NULL').fetchone()[0]
    assert (copies > 0, wishes > 0) == (owned in ('into', 'both'), wished in ('into', 'both')), (copies, wishes)


def _matching_set_and_wish(pair, remote):
    """A copy and a wish here that already match the site, and one more wish there that a pull would add."""
    remote.lists = {1: {'1000-2': 1}, 2: {}, 9: {'1000-3': 1, '1000-4': 1}}
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-2')
        coll.add_wish(coll.item('sets', '1000-3'))


def _marked(db, copy_number='1000-2', wish_number='1000-3'):
    """Whether the matching copy and the matching wish carry Last synced from."""
    coll = Coll(db)
    copy = db.execute('SELECT 1 FROM main.synced_from s JOIN main.copy c ON c.id=s.copy_id WHERE c.item_id=?', (coll.item('sets', copy_number),)).fetchone()
    wish = db.execute('SELECT 1 FROM main.synced_from s JOIN main.wish w ON w.id=s.wish_id WHERE w.item_id=?', (coll.item('sets', wish_number),)).fetchone()
    return bool(copy), bool(wish)


@pytest.mark.parametrize('takes_a_wish', [False, True])
def test_a_pull_outside_a_run_follows_the_saved_directions_and_what_it_takes_in(client, remote, pair, takes_a_wish):  # noqa: F811
    _matching_set_and_wish(pair, remote)
    csrf = connected(client, pair)
    run_id = start(client, csrf, owned_dir='into', wishlist_dir='off')
    with db_of(pair) as db:
        plan = sync.load_plan(db, sync_run.load(db, run_id)[0]['pull'])
        wish_rows = [r['key'] for r in plan['rows'] if r['kind'] == 'wanted' and r['tickable']]
        assert wish_rows
        sync.apply_pull(db, plan['id'], wish_rows if takes_a_wish else [])
        assert _marked(db) == (True, takes_a_wish)


def test_a_run_marks_by_its_own_directions_not_by_those_saved_later(client, remote, pair):  # noqa: F811
    _matching_set_and_wish(pair, remote)
    csrf = connected(client, pair)
    run_id = start(client, csrf, owned_dir='into', wishlist_dir='off')
    start(client, csrf, owned_dir='into', wishlist_dir='into')      # the saved directions now take wishes in too
    with db_of(pair) as db:
        sync_run.apply(db, run_id, MultiDict())
        assert sync_run.load(db, run_id)[0]['stages']['pull']['status'] == 'done'
        assert _marked(db) == (True, False)


def test_a_lost_parts_only_run_marks_no_set_whose_direction_is_off(client, remote, pair):  # noqa: F811
    """#531: Owned sets and the wishlist are Off, only Lost Parts come in: the pull records no Last synced from."""
    run_id = _matching(client, remote, pair, owned_dir='off', wishlist_dir='off', lost_dir='into')
    with db_of(pair) as db:
        plan_id = sync_run.load(db, run_id)[0]['pull']
        sync.apply_pull(db, plan_id, None, incoming=sync_run.kinds_in(sync_run.load(db, run_id)[0]['directions']))
        assert db.execute('SELECT count(*) FROM main.synced_from').fetchone()[0] == 0


def test_records_already_written_stay_after_a_pull_whose_direction_is_off(client, remote, pair):  # noqa: F811
    run_id = _matching(client, remote, pair)
    with db_of(pair) as db:
        sync_run.apply(db, run_id, MultiDict())
        written = [tuple(r) for r in db.execute('SELECT * FROM main.synced_from ORDER BY id')]
        assert written
    csrf = connected(client, pair)
    later = start(client, csrf, owned_dir='into', wishlist_dir='off')      # it has a pull plan; the pull below runs as if Owned sets were Off
    with db_of(pair) as db:
        sync.apply_pull(db, sync_run.load(db, later)[0]['pull'], None, incoming=())
        assert [tuple(r) for r in db.execute('SELECT * FROM main.synced_from ORDER BY id')] == written


def test_undo_removes_exactly_the_records_a_run_wrote_under_the_rule(client, remote, pair):  # noqa: F811
    run_id = _matching(client, remote, pair)
    with db_of(pair) as db:
        sync_run.apply(db, run_id, MultiDict())
        written = db.execute('SELECT count(*) FROM main.synced_from').fetchone()[0]
        assert written and db.execute('SELECT count(*) FROM main.synced_from WHERE wish_id IS NOT NULL').fetchone()[0] == 0
        db.execute("INSERT INTO main.synced_from(copy_id, site, list_key, list_name, synced_at) "
                   "SELECT id, 'brickset', '', NULL, '2026-01-01T00:00:00' FROM main.copy WHERE archived_at IS NULL LIMIT 1")
        db.commit()
        sync_run.undo_run(db, sync_run.load(db, run_id)[0]['stages']['pull']['event'])
        left = [tuple(r) for r in db.execute('SELECT site FROM main.synced_from')]
        assert left == [('brickset',)]


def _jobs_by_state(db):
    """One job per state x retry_at case; returns {case: id}."""
    from datetime import datetime, timedelta, timezone
    t = datetime.now(timezone.utc)
    past, future = jobs._stamp(t - timedelta(hours=1)), jobs._stamp(t + timedelta(hours=1))
    cases = {
        'queued': ('sync_run', 'queued', None), 'running': ('sync_run', 'running', None),
        'waiting_due': ('sync_run', 'waiting_for_budget', past), 'waiting_not_due': ('sync_run', 'waiting_for_budget', future),
        'waiting_null': ('sync_run', 'waiting_for_budget', None), 'failed_retry': ('sync_run', 'failed', past),
        'done': ('sync_run', 'done', None), 'other_kind': ('other', 'queued', None),
    }
    ids = {}
    for case, (kind, state, retry_at) in cases.items():
        ids[case] = db.execute(
            "INSERT INTO job(source, kind, state, retry_at, via, created_at, updated_at) VALUES(?, ?, ?, ?, 'app', ?, ?)",
            (sync_run.SOURCE, kind, state, retry_at, jobs._stamp(t), jobs._stamp(t))).lastrowid
    db.commit()
    return ids


RUNNABLE = {'queued', 'running', 'waiting_due'}


def test_drain_takes_the_runnable_jobs_by_state_and_retry_time(pair, monkeypatch):
    ran = []
    monkeypatch.setattr(run_job, '_run_one', lambda db, job, http: ran.append(job['id']))
    with db_of(pair) as db:
        ids = _jobs_by_state(db)
        run_job.drain(db)
    assert sorted(ran) == sorted(ids[c] for c in RUNNABLE)


def test_claim_takes_the_runnable_jobs_by_state_and_retry_time(pair):
    from datetime import datetime, timezone
    with db_of(pair) as db:
        ids = _jobs_by_state(db)
        got = {case: run_job._claim(db, job_id, datetime.now(timezone.utc)) is not None for case, job_id in ids.items()}
        assert run_job._claim(db, 99999, datetime.now(timezone.utc)) is None
        for job_id in ids.values():
            jobs._CLAIMED.discard((os.getpid(), jobs._path(db), job_id))
    assert {c for c, ok in got.items() if ok} == RUNNABLE


def test_claim_takes_a_waiting_job_whose_retry_time_is_now(pair):
    from datetime import datetime, timedelta, timezone
    t = datetime(2030, 1, 1, tzinfo=timezone.utc)
    with db_of(pair) as db:
        job_id = db.execute("INSERT INTO job(source, kind, state, retry_at, via, created_at, updated_at) VALUES(?, ?, 'waiting_for_budget', ?, 'app', ?, ?)",
                            (sync_run.SOURCE, run_job.KIND, jobs._stamp(t), jobs._stamp(t), jobs._stamp(t))).lastrowid
        db.commit()
        assert run_job._claim(db, job_id, t - timedelta(seconds=1)) is None
        assert run_job._claim(db, job_id, t) is not None
        jobs._CLAIMED.discard((os.getpid(), jobs._path(db), job_id))


def test_a_restarted_send_counts_as_done_only_when_no_row_failed_or_is_unknown():
    assert not {'failed', 'unknown'} & set(sync.WENT)     # the restart check reads "every row went" as "none failed or unknown"


def test_a_stage_total_counts_its_own_work_per_stage():
    plans = dict(pull={'source': 'brickowl', 'unmatched': [{'key': 'u1'}]}, parts={'source': 'brickowl'}, fields={'x': 1}, send={'id': 1})
    form_data = dict(
        chosen={'a': 'pull', 'b': 'take', 'c': 'removehere', 'note:1': 'pull', 'rating:2': 'take', 'd': 'keep', 'u1': 'place:5',
                'e': 'send', 'f': 'remove', 'piece:k1': 'place:3'},
        lost=['x', 'y'], lists={'l1': 'keep', 'l2': 'skip', 'l3': 'rename', 'l4': 'other'}, part=['p1', 'p2'], lostsend=['k1', 'k2', 'k3'])
    run = {'lost_out': {'rows': [{'item_id': 1}]}}
    totals = {name: run_job._stage_total(run, plans, form_data, name) for name in run_job.STAGES}
    assert totals == dict(pull=3 + 2 + 2 + 1, parts=2 + 1, fields=2, send=2, lost_out=3)
    assert run_job._stage_total(run, plans, form_data, 'nope') == 0
    none = dict(pull=None, parts=None, fields=None, send=None)
    assert [run_job._stage_total({}, none, form_data, n) for n in run_job.STAGES] == [0] * 5
    assert run_job._stage_total(run, dict(none, pull={}), form_data, 'pull') == 0


def test_progress_reports_the_rate_and_the_time_left_from_one_clock_read(three_sends, monkeypatch):
    from datetime import datetime, timedelta, timezone
    pair, run_id, keys = three_sends
    fixed = datetime(2030, 1, 1, tzinfo=timezone.utc)
    ts = fixed.timestamp()
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id))
        run = sync_run.load(db, run_id)[0]
        reads = []
        monkeypatch.setattr(run_job, 'now', lambda: reads.append(1) or fixed)

        def shown(calls, started_at, count):
            run['job_progress'] = dict(calls=calls, started_at=started_at)
            sync._store_plan(db, run)
            db.execute("UPDATE job_step SET count=? WHERE job_id=? AND name='send'", (count, job_id))
            reads.clear()
            got = run_job.progress(db, run_id)
            assert len(reads) == 1
            return got

        first = shown([ts - 5, ts - 1], (fixed - timedelta(seconds=10)).isoformat(), 0)
        assert first['requests_per_second'] == 2 / 30.0 and first['seconds_left'] is None
        assert shown([ts - 1, ts - 45], None, 0)['requests_per_second'] is None
        later = shown([ts - 5], (fixed - timedelta(seconds=10)).isoformat(), 1)
        assert later['requests_per_second'] is None and later['done'] == 1
        assert later['seconds_left'] == pytest.approx(10 * (later['total'] - 1))


def _stage_inputs(source):
    run = dict(source=source, stages={}, directions=dict(owned='into', wishlist='into'), candidates=[], unpicked_lists=[])
    plans = dict(pull=dict(id='p', lists={'preview': []}), parts=dict(id='q'),
                 fields=dict(id='f', rows=[dict(key='note:1', state='add', options=())]))
    form = dict(chosen={'1000-2': 'pull', 'note:1': 'pull'}, lost={}, copies={}, lists={}, part={'a': 1}, lots={})
    return run, plans, form


def _raiser(exc):
    def raise_it(*args, **kwargs):
        raise exc
    return raise_it


def test_a_stage_turns_a_budget_wait_or_a_source_error_into_waiting_or_failed_and_stores_the_plan(monkeypatch):
    stored = []
    monkeypatch.setattr(sync, '_store_plan', lambda db, run, **kw: stored.append(json.loads(json.dumps(run['stages']))))
    stages = (('pull', sync_run.stage_pull), ('parts', sync_run.stage_parts), ('fields', sync_run.stage_fields))
    for name, stage in stages:
        for exc, status in ((WaitingForBudget(retry_at='2026-12-03T10:00:00'), 'waiting'), (sync_run.SourceError('x'), 'failed')):
            for raise_budget in (False, True):
                run, plans, form = _stage_inputs('brickset')
                monkeypatch.setattr(sync, 'apply_pull', _raiser(exc))
                monkeypatch.setattr(sync_run.part_lists, 'apply', _raiser(exc))
                monkeypatch.setattr(sync_run.set_fields, 'apply', _raiser(exc))
                stored.clear()
                reraised = isinstance(exc, WaitingForBudget) and raise_budget
                if reraised:
                    with pytest.raises(WaitingForBudget):
                        stage(None, run, plans, form, raise_budget=True)
                else:
                    assert stage(None, run, plans, form, raise_budget=raise_budget) is run['stages'][name]
                assert run['stages'][name]['status'] == (status if raise_budget else 'failed')
                label = 'Brickset' if name == 'pull' else 'Rebrickable'
                expected = (label + ' is paused: the daily budget is used up. Try again after 2026-12-03 10:00 UTC.' if isinstance(exc, WaitingForBudget)
                            else label + ' could not be reached. Nothing more was changed there.')
                assert run['stages'][name]['message'] == expected
                assert stored == [{name: run['stages'][name]}]
    run, plans, form = _stage_inputs('brickset')
    run['directions'] = dict(owned='off', wishlist='off')
    form = dict(form, chosen={}, part={})
    for name, stage in stages:
        assert stage(None, run, plans, form) == dict(status='none')
        assert run['stages'][name] == dict(status='none')
    assert stored[-1] == {name: dict(status='none') for name, _ in stages}


def _lost_out_run(gone=None):
    rows = [dict(key=k, set_no='1000-1', part_no=p, item_id=1, **({'gone': gone} if k == 'k2' and gone else {})) for k, p in (('k1', 'a'), ('k2', 'b'), ('k3', 'c'))]
    return dict(source='rebrickable', stages={}, lost_out=dict(rows=rows))


def _fake_lost_calls(monkeypatch, replies):
    """`replies[key]` is the (result, meta) the call for that key returns; a call that did not fail also settles its row,
    unless its meta says `settle=False`."""
    calls = []

    def calls_for(db, run, wanted, http):
        key = wanted[0]
        calls.append(key)
        result, meta = replies[key]
        meta = dict(meta)
        settle = meta.pop('settle', True)
        if result['status'] != 'failed' and settle:
            for row in run['lost_out']['rows']:
                if row['key'] == key:
                    row['outcome'] = 'failed' if meta['key_rejected'] else 'sent'
        return result, meta
    monkeypatch.setattr(sync_run, '_lost_out_calls', calls_for)
    monkeypatch.setattr(sync_run, '_audit_lost_out', lambda db, run, counts: None)
    monkeypatch.setattr(sync, '_store_plan', lambda db, run, **kw: None)
    return calls


def test_a_per_key_lost_out_send_refused_at_the_first_key_fails_the_later_rows_with_the_refusal_and_their_gone_text(monkeypatch):
    run = _lost_out_run(gone='it had 1')
    done = dict(status='done', counts=dict(sent=0, failed=1, waiting=0), message='Rebrickable rejected the key.', failed=[])
    calls = _fake_lost_calls(monkeypatch, dict(k1=(done, dict(retry_at=None, key_rejected=True, budget_error=False))))
    seen = []
    stage = sync_run.stage_lost_out(None, run, dict(lostsend=['k1', 'k2', 'k3']), per_key=True, on_call=lambda *a, **kw: seen.append(a))
    by_key = {r['key']: r for r in run['lost_out']['rows']}
    assert calls == ['k1'] and seen == [('before', 'k1', 0), ('after', 'k1', 3)]
    assert [by_key[k].get('outcome') for k in ('k1', 'k2', 'k3')] == ['failed', 'failed', 'failed']
    assert by_key['k2']['reason'] == 'Rebrickable rejected the key. it had 1' and by_key['k3']['reason'] == 'Rebrickable rejected the key.'
    assert 'reason' not in by_key['k1']
    assert stage is run['stages']['lost_out'] and stage['status'] == 'failed' and stage['counts'] == dict(sent=0, failed=3, waiting=0)
    assert stage['message'] == 'Rebrickable rejected the key.'
    assert [f['reason'] for f in stage['failed']] == [None, 'Rebrickable rejected the key. it had 1', 'Rebrickable rejected the key.']


def test_a_per_key_lost_out_send_paused_at_the_second_key_marks_that_key_and_the_later_ones_waiting(monkeypatch):
    run = _lost_out_run()
    sent = (dict(status='done', counts=dict(sent=1, failed=0, waiting=0), message=None, failed=[]), dict(retry_at=None, key_rejected=False, budget_error=False))
    paused = (dict(status='failed', message='Rebrickable is paused.'), dict(retry_at='2026-12-04T00:00:00', key_rejected=False, budget_error=True))
    calls = _fake_lost_calls(monkeypatch, dict(k1=sent, k2=paused))
    seen = []
    stage = sync_run.stage_lost_out(None, run, dict(lostsend=['k1', 'k2', 'k3']), per_key=True, on_call=lambda *a, **kw: seen.append((a, kw)))
    assert calls == ['k1', 'k2']
    assert seen == [(('before', 'k1', 0), {}), (('after', 'k1', 1), {}), (('before', 'k2', 1), {}), (('paused', 'k2', 1), dict(retry_at='2026-12-04T00:00:00'))]
    assert [r.get('outcome') for r in run['lost_out']['rows']] == ['sent', 'waiting', 'waiting']
    assert stage['status'] == 'waiting' and stage['counts'] == dict(sent=1, failed=0, waiting=2) and stage['failed'] == []
    assert stage['message'].startswith('Rebrickable is paused: the daily budget is used up. 2 Lost Parts wait.')


def test_a_per_key_lost_out_send_that_pauses_after_a_call_that_went_through_leaves_the_current_key_as_it_was(monkeypatch):
    run = _lost_out_run()
    waiting = (dict(status='partial', counts=dict(sent=0, failed=0, waiting=1), message=None, failed=[]), dict(retry_at='2026-12-04T00:00:00', key_rejected=False, budget_error=False, settle=False))
    _fake_lost_calls(monkeypatch, dict(k1=waiting))
    stage = sync_run.stage_lost_out(None, run, dict(lostsend=['k1', 'k2', 'k3']), per_key=True)
    assert [r.get('outcome') for r in run['lost_out']['rows']] == [None, 'waiting', 'waiting']   # only the keys after the current one
    assert stage['status'] == 'waiting' and stage['counts'] == dict(sent=0, failed=0, waiting=2)


def test_a_per_key_brickset_send_that_pauses_in_the_second_unit_pauses_its_keys_and_the_later_ones(monkeypatch):
    rows = [dict(key=k, remote_no=n) for k, n in (('k1', 'A'), ('k2', 'A'), ('k3', 'B'), ('k5', 'B'), ('k4', 'C'))]
    plan = dict(id='s', rows=rows, results={})
    asked = []

    def apply_send(db, plan_id, unit, http=None):
        asked.append(list(unit))
        if unit[0] == 'k3':
            raise WaitingForBudget(None, '2026-12-03T10:00:00')
        for k in unit:
            plan['results'][k] = dict(result='sent', detail=None)
        return dict(rows=[dict(key=k, result='sent') for k in unit])
    monkeypatch.setattr(sync, 'apply_send', apply_send)
    monkeypatch.setattr(sync, 'load_plan', lambda db, plan_id, kind: plan)
    monkeypatch.setattr(sync, '_store_plan', lambda db, run, **kw: None)
    run = dict(source='brickset', stages={})
    seen = []
    stage = sync_run.stage_send(None, run, dict(send=dict(id='s')), dict(chosen=dict(k1='send', k2='send', k3='remove', k5='remove', k4='send')), per_key=True,
                                on_call=lambda *a, **kw: seen.append((a, kw)))
    assert asked == [['k1', 'k2'], ['k3', 'k5']]
    assert seen == [(('before', 'k1', 0), {}), (('after', 'k1', 2), {}), (('before', 'k3', 2), {}), (('paused', 'k3', 2), dict(retry_at='2026-12-03T10:00:00'))]
    message = 'Brickset is paused: the daily budget is used up. Try again after 2026-12-03 10:00 UTC.'
    assert stage is run['stages']['send'] and stage['status'] == 'waiting' and stage['message'] == message and stage['rows'] == 5
    assert stage['counts'] == dict(sent=2, paused=3)
    assert stage['results'] == [dict(key='k1', result='sent', detail=None), dict(key='k2', result='sent', detail=None),
                                dict(key='k3', result='paused', detail=message, retry_at='2026-12-03T10:00:00'),
                                dict(key='k5', result='paused', detail=message, retry_at='2026-12-03T10:00:00'), dict(key='k4', result='paused', detail=None)]


def test_a_real_per_key_lost_out_send_marks_a_failing_later_key_and_sends_the_keys_after_it(monkeypatch):
    """#1249: the real `_lost_out_calls` with a client whose call fails for k2 only. `lost_parts_send.apply` turns the error into a failed
    row, so k1 and k3 are sent, k2 is failed with the reason and the stage is partial."""
    rows = [dict(key=k, set_no='1000-1', part_no=p, item_id=1, state='add', inv_part_id=n, after=1, ticked=True)
            for k, p, n in (('k1', 'a', 11), ('k2', 'b', 12), ('k3', 'c', 13))]
    run = dict(id='r' * 32, source='rebrickable', stages={}, lost_out=dict(rows=rows))

    class Client:
        def lost_part_add(self, inv_part_id, quantity):
            if inv_part_id == 12:
                raise SourceError('Rebrickable could not be reached.')
            return dict(id=inv_part_id * 10)

    monkeypatch.setattr(lost_parts_send, 'SEND_LOCKED', False)
    monkeypatch.setattr(adapters, 'adapter', lambda db, source, http: Client())
    monkeypatch.setattr(sync_run, '_audit_lost_out', lambda db, run, counts: None)
    monkeypatch.setattr(sync, '_store_plan', lambda db, run, **kw: None)
    stage = sync_run.stage_lost_out(None, run, dict(lostsend=['k1', 'k2', 'k3']), per_key=True)
    by_key = {r['key']: r for r in run['lost_out']['rows']}
    assert [by_key[k].get('outcome') for k in ('k1', 'k2', 'k3')] == ['sent', 'failed', 'sent']
    assert 'Rebrickable could not be reached.' in by_key['k2']['reason']
    assert stage['status'] == 'partial' and stage['counts'] == dict(sent=2, failed=1, waiting=0)


def run_events(db, run_id):
    return db.execute("SELECT count(*) FROM event WHERE entity_kind='sync' AND field='run' AND json_extract(new_value, '$.run')=?", (run_id,)).fetchone()[0]


def test_an_audit_write_that_fails_once_after_the_applied_state_still_leaves_the_run_its_event(three_sends, monkeypatch):
    """#1304: the run file says applied before the event is written; a failed audit write must not leave the settled run without it."""
    pair, run_id, keys = three_sends
    real, state = sync_run.audit_run, {'failed': False}

    def audit_run(db, run, events, via, actor):
        if not state['failed']:
            state['failed'] = True
            raise sqlite3.OperationalError('database is locked')
        return real(db, run, events, via, actor)

    monkeypatch.setattr(sync_run, 'audit_run', audit_run)
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id))
        run_job.drain(db)
        assert state['failed'] and sync_run.load(db, run_id)[0]['applied']
        assert db.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'done'
        assert run_events(db, run_id) == 1
        run_job.drain(db)                                                  # a later pass writes nothing twice
        assert run_events(db, run_id) == 1


def test_a_takeover_of_a_settled_run_writes_the_event_it_lacks_once(three_sends):
    """#1304: the process died after the run file said applied: the settled branch of the takeover writes the missing event, and only one."""
    pair, run_id, keys = three_sends
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id, send=False))
        run = sync.load_plan(db, run_id, 'run')
        run['applied'] = dict(at=sync_run.now().isoformat(), events=[])      # settled in the run, no event, the job still open
        sync._store_plan(db, run)
        assert run_events(db, run_id) == 0
        run_job.drain(db)
        assert db.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'done'
        assert run_events(db, run_id) == 1
        db.execute("UPDATE job SET state='queued' WHERE id=?", (job_id,))      # taken over again: the event is there, nothing is added
        db.commit()
        run_job.drain(db)
        assert run_events(db, run_id) == 1


def test_a_settled_run_is_not_closed_done_without_its_event_when_the_failure_path_cannot_write_it(three_sends, monkeypatch):
    """#1304 round 1: `_fail_unexpected` closes the job and writes the event in one transaction; a failing write leaves the job open."""
    pair, run_id, keys = three_sends
    real, state = sync_run.audit_run, {'calls': 0}

    def audit_run(db, run, events, via, actor):
        state['calls'] += 1
        if state['calls'] <= 2:                                            # the worker's write and the failure path's both fail
            raise sqlite3.OperationalError('database is locked')
        return real(db, run, events, via, actor)

    monkeypatch.setattr(sync_run, 'audit_run', audit_run)
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id, send=False))
        run = sync.load_plan(db, run_id, 'run')
        run['applied'] = dict(at=sync_run.now().isoformat(), events=[])      # settled in the run, no event
        sync._store_plan(db, run)
        run_job.drain(db)      # the pass goes on: the job that could not be closed stays open
        assert db.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] != 'done'
        assert run_events(db, run_id) == 0
        db.execute("UPDATE job SET state='queued' WHERE id=?", (job_id,))      # the dead owner's job is taken over
        db.commit()
        run_job.drain(db)
        assert db.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'done'
        assert run_events(db, run_id) == 1


def test_a_begun_run_that_fails_keeps_its_job_open_until_its_event_is_written(three_sends, monkeypatch):
    """#1321: the failure path stores a begun run as applied; if the event write then fails, the job stays open and its takeover writes the event."""
    pair, run_id, keys = three_sends
    real, state = sync_run.audit_run, {'failed': False}

    def audit_run(db, run, events, via, actor):
        if not state['failed']:
            state['failed'] = True
            raise sqlite3.OperationalError('database is locked')
        return real(db, run, events, via, actor)

    monkeypatch.setattr(sync_run, 'audit_run', audit_run)
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id, send=False))
        run = sync.load_plan(db, run_id, 'run')
        run['stages'] = {'pull': dict(status='done', event=9001)}      # begun, not settled
        sync._store_plan(db, run)
        state_of = lambda: db.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0]
        run_job._fail_unexpected(db, job_id)
        assert state['failed'] and sync_run.load(db, run_id)[0]['applied']
        assert state_of() not in ('done', 'failed') and run_events(db, run_id) == 0
        db.execute("UPDATE job SET state='queued' WHERE id=?", (job_id,))      # the dead owner's job is taken over
        db.commit()
        run_job.drain(db)
        assert state_of() == 'failed' and run_events(db, run_id) == 1      # ended as the first close would have ended it
        assert db.execute("SELECT count(*) FROM job_step WHERE job_id=? AND state IN ('running', 'queued')", (job_id,)).fetchone()[0] == 0


def test_a_begun_run_that_cannot_be_stored_still_ends_its_job(three_sends, monkeypatch):
    """#1321: a job whose run could not be stored as applied is not left open: a takeover would resume it."""
    pair, run_id, keys = three_sends
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id, send=False))
        run = sync.load_plan(db, run_id, 'run')
        run['stages'] = {'pull': dict(status='done', event=9001)}
        sync._store_plan(db, run)

        def refuse(db, run):
            raise OSError('disk full')

        monkeypatch.setattr(sync, '_store_plan', refuse)
        run_job._fail_unexpected(db, job_id)
        assert db.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'failed'


def test_a_job_that_cannot_be_closed_does_not_end_the_pass_for_the_jobs_after_it(three_sends, client, monkeypatch):  # noqa: F811
    """#1304 round 2: `_fail_unexpected` can raise now; one such job leaves itself open and the next job still runs in the same drain."""
    pair, run_id, keys = three_sends
    real = sync_run.audit_run

    def audit_run(db, run, events, via, actor):
        if run['id'] == run_id:
            raise sqlite3.OperationalError('database is locked')
        return real(db, run, events, via, actor)

    monkeypatch.setattr(sync_run, 'audit_run', audit_run)
    second = start(client, token(client))
    with db_of(pair) as db:
        first_job = run_job.queue(db, run_id, form_for(db, run_id, send=False))
        run = sync.load_plan(db, run_id, 'run')
        run['applied'] = dict(at=sync_run.now().isoformat(), events=[])      # settled in the run, no event: its close always fails
        sync._store_plan(db, run)
        second_job = run_job.queue(db, second, form_for(db, second, send=False))
        run_job.drain(db)
        state = lambda job: db.execute('SELECT state FROM job WHERE id=?', (job,)).fetchone()[0]
        assert state(first_job) != 'done'
        assert state(second_job) == 'done'


@pytest.mark.parametrize('reject_at,expected_status,expected_counts', [
    ('k1', 'failed', dict(key_rejected=3)),
    ('k2', 'partial', dict(sent=1, key_rejected=2)),
])
def test_a_per_key_send_rejected_key_sets_stage_status_and_message(monkeypatch, reject_at, expected_status, expected_counts):
    rows = [dict(key=k, remote_no=n) for k, n in (('k1', 'A'), ('k2', 'B'), ('k3', 'C'))]
    plan = dict(id='s', rows=rows, results={})
    message = 'Rebrickable rejected the key.'

    def apply_send(db, plan_id, unit, http=None):
        result = 'key_rejected' if unit[0] == reject_at else 'sent'
        detail = message if result == 'key_rejected' else None
        for k in unit:
            plan['results'][k] = dict(result=result, detail=detail)
        return dict(rows=[dict(key=k, result=result, detail=detail) for k in unit])

    monkeypatch.setattr(sync, 'apply_send', apply_send)
    monkeypatch.setattr(sync, 'load_plan', lambda db, plan_id, kind: plan)
    monkeypatch.setattr(sync, '_store_plan', lambda db, run, **kw: None)
    run = dict(source='rebrickable', stages={})
    stage = sync_run.stage_send(None, run, dict(send=dict(id='s')), dict(chosen=dict(k1='send', k2='send', k3='send')), per_key=True)
    assert stage['status'] == expected_status
    assert stage['message'] == message
    assert stage['counts'] == expected_counts


def test_a_job_whose_first_send_is_refused_counts_nothing_as_sent(three_sends, monkeypatch):
    """#1310: the refusal ends the stage as failed; its job step must not read as if every row had gone."""
    pair, run_id, keys = three_sends

    def refused(self, row, link, state):
        raise KeyRejected('rebrickable')

    monkeypatch.setattr(adapters.RebrickableUser, 'send', refused)
    with db_of(pair) as db:
        job_id = run_job.queue(db, run_id, form_for(db, run_id))
        run_job.drain(db)
        step = db.execute("SELECT state, count, error FROM job_step WHERE job_id=? AND name='send'", (job_id,)).fetchone()
        assert (step['state'], step['count']) == ('failed', 0) and 'refused the' in step['error']


@pytest.mark.parametrize('first_goes,again_refused,status', [(0, True, 'failed'), (1, True, 'partial'), (0, False, 'done')])
def test_send_again_names_a_key_that_is_still_refused(three_sends, monkeypatch, first_goes, again_refused, status):
    """#1382: Send again follows the first send's rule for a refused key."""
    pair, run_id, keys = three_sends
    real, calls = adapters.RebrickableUser.send, []

    def refused(self, row, link, state):
        calls.append(row['key'])
        if len(calls) <= first_goes:
            return real(self, row, link, state)
        raise KeyRejected('rebrickable')

    monkeypatch.setattr(adapters.RebrickableUser, 'send', refused)
    with db_of(pair) as db:
        run_job.queue(db, run_id, form_for(db, run_id))
        run_job.drain(db)
        if not again_refused:
            monkeypatch.setattr(adapters.RebrickableUser, 'send', real)
        stage = sync_run.retry_send(db, run_id)['stages']['send']
        assert stage['status'] == status
        assert ('refused the' in (stage.get('message') or '')) is again_refused
        assert sum(1 for r in stage['results'] if r['result'] in sync.WENT) == (len(keys) if status == 'done' else first_goes)
