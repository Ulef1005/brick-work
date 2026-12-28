"""Run a sync run (#519) as a durable `job` in the shared queue rather than inside one web request."""
from datetime import datetime, timezone
import json
import logging
import os
import sqlite3

from ...store4 import jobs
from .. import errors, sync
from ..admin import audit
from ..sources.base import WaitingForBudget, now
from ..transaction import transaction
from . import lost_parts_send, run as sync_run

KIND = 'sync_run'
STAGES = ('pull', 'parts', 'fields', 'send', 'lost_out')
VALID_VIA = ('app', 'cli', 'api', 'import', 'migration')
INTERRUPTED_MESSAGE = sync_run.INTERRUPTED_MESSAGE
CUT_OFF_TRIES = 5
CUT_OFF_LOST_MESSAGE = 'A record of this run could not be written to the sync log'
LOG = logging.getLogger(__name__)

_STAGE_NOW = {
    'pull': 'Pulling sets and wishes',
    'parts': 'Pulling loose stock',
    'fields': 'Pulling notes, flags, rating and priority',
    'send': 'Sending changes',
    'lost_out': 'Sending Lost Parts',
}


def _via(via):
    return via if via in VALID_VIA else 'app'


def _total_pull(run, plans, form_data):
    if not plans['pull']:
        return 0
    lists = sum(1 for v in form_data['lists'].values() if v not in ('keep', 'skip'))
    return (len(sync_run.pull_wanted(form_data)) + len(form_data['lost'] or []) + lists
            + len(sync_run.pull_placements(plans, form_data) or {}))      # a placement is work too (#522 slice 6)


def _total_parts(run, plans, form_data):
    return len(form_data['part']) + len(sync_run.placed_pieces(plans, form_data)) if plans['parts'] else 0


def _total_fields(run, plans, form_data):
    return sum(1 for k, v in form_data['chosen'].items() if v in ('pull', 'take') and sync_run.is_field_key(k)) if plans.get('fields') else 0


def _total_send(run, plans, form_data):
    return sum(1 for v in form_data['chosen'].values() if v in ('send', 'remove')) if plans['send'] else 0


def _total_lost_out(run, plans, form_data):
    return len(form_data['lostsend']) if sync_run.lost_out(run) else 0


_STAGE_TOTALS = dict(pull=_total_pull, parts=_total_parts, fields=_total_fields, send=_total_send, lost_out=_total_lost_out)


def _stage_total(run, plans, form_data, name):
    # one counter per stage in _STAGE_TOTALS: a new stage or branch goes into its own counter, not back into this body
    return _STAGE_TOTALS[name](run, plans, form_data) if name in _STAGE_TOTALS else 0


def _has_work(form_data, name, total):
    """A stage with changes to make, or a pull that only marks the rows that already match (its total stays 0: nothing changes)."""
    return total > 0 or (name == 'pull' and bool(form_data.get('marks')))


def _interrupted(db, run, plans, form_data, name):
    """A stage left `started` that is not run again: failed (`done` when every send's result was already saved). A Lost Parts stage ends here only
    when its send is locked or an unexpected error stopped it (else `_run_one` enters it again and settles it); its marked rows are named in
    `failed`. For the send stage the rows get the result the send plan kept. The row in
    flight is the one the worker recorded before its call (`job_progress.in_flight`, cleared after the call; Brickset: one call per set number, so
    that set's rows together): its result is `unknown`, because Brick Work cannot tell whether the call arrived. Rows with no kept result are
    `failed`, they did not go. `run.retry_send` sends again the `failed` ones, and an `unknown` one only when the person asks for that row."""
    # one branch per stage in its own helper (_interrupted_lost_out, _interrupted_send): new cases go into the helpers, not back into this body
    stage = {'status': 'failed', 'message': INTERRUPTED_MESSAGE}
    if name == 'lost_out':
        return _interrupted_lost_out(run, form_data) or stage
    if name == 'send' and plans.get('send'):
        return _interrupted_send(db, run, plans, form_data)
    return stage


def _interrupted_lost_out(run, form_data):
    """The `done` stage when the restart came after the last Lost Part was saved (nothing is left to check), the `failed` or (some went)
    `partial` one that names the marked rows, None when nothing went and nothing is marked."""
    wanted = set(form_data.get('lostsend') or ())
    saved = [r for r in (run.get('lost_out') or {}).get('rows', ()) if r.get('key') in wanted and r.get('outcome') == 'sent']
    if wanted and len(saved) == len(wanted):
        return dict(status='done', counts=dict(sent=len(saved), failed=0, waiting=0))
    chosen = form_data.get('lostsend') or ()
    if not saved and not sync_run.cut_off_rows(run, chosen):
        return None
    sync_run._fail_tried(run, chosen)
    rows = sync_run._chosen_rows(run, chosen)
    unsent = sync_run._fail_unsent(rows, INTERRUPTED_MESSAGE)      # the stage does not go on: nothing of it waits
    counts = sync_run._lost_counts(rows)
    return dict(status=sync_run._lost_status(counts), message=INTERRUPTED_MESSAGE, counts=counts, failed=sync_run.failed_entries(unsent))


def _interrupted_send(db, run, plans, form_data):
    plan = sync.load_plan(db, plans['send']['id'], 'send')
    kept = plan.get('results') or {}
    wanted = [k for k, v in form_data['chosen'].items() if v in ('send', 'remove')]
    flight = (run.get('job_progress') or {}).get('in_flight')
    in_flight = {flight} if flight in wanted else set()
    if in_flight:
        by_key = {r['key']: r for r in plan['rows']}
        units = [{r['key'] for r in unit} for unit in sync.send_units(plan.get('source'), [by_key.get(k, dict(key=k)) for k in wanted])]
        in_flight = next(unit for unit in units if flight in unit)
    in_flight = {k for k in in_flight if kept.get(k, {}).get('result') not in sync.WENT}     # the call was made and its result saved before the restart: that is known
    rows = [dict(key=k, **(dict(result='unknown', detail=INTERRUPTED_MESSAGE) if k in in_flight else kept[k] if k in kept else dict(result='failed', detail=INTERRUPTED_MESSAGE))) for k in wanted]
    stage = {'status': 'failed', 'message': INTERRUPTED_MESSAGE, 'counts': sync._result_counts(rows), 'rows': len(rows), 'results': rows}
    if all(r['result'] in sync.WENT for r in rows):      # the restart came after the last result was saved: nothing is left to check
        stage = dict(stage, status='done')
        stage.pop('message')
    return stage


def _record_cut_off(db, job, run, plans, name):
    """The sync-log record of a send or Lost Parts stage that was cut off: an unfinished one reads Interrupted in Last runs, with a way back to
    its page."""
    stage = run['stages'][name]
    if name == 'send' and stage.get('counts'):
        record = dict(plan=run['send'], counts=stage['counts'])      # from the run file: a takeover reads no sub-plan (#892)
    elif name == 'lost_out':      # counted from the rows known to have gone out
        gone_out = sum(1 for r in (run.get('lost_out') or {}).get('rows', ()) if r.get('outcome') == 'sent')
        record = dict(plan=run['id'], kind='lost_parts', counts=dict(sent=gone_out))
    else:
        return
    if stage.get('status') != 'done':
        record.update(interrupted=True, run=run['id'], pulls=sync_run.pull_events(run))
    with transaction(db):
        # #892: a stop between this write and the run file's makes the takeover record again; the same record is written once
        written = db.execute("SELECT new_value FROM event WHERE entity_kind='sync' AND field='send' AND new_value IS NOT NULL")
        if any(json.loads(value) == record for (value,) in written):
            return
        audit(db, 'sync:' + run.get('source', sync_run.SOURCE), 'send', None, record, via=job['via'], actor=job['actor'])


def _drop_cut_off(run, name):
    run['cut_off'] = [n for n in run['cut_off'] if n != name]
    if not run['cut_off']:
        run.pop('cut_off', None)


def _flush_cut_off(db, job, run, plans, *, count=False):
    """Record each pending cut-off sync-log entry once, removing it from `run['cut_off']` after each success. Returns the first error if any.
    Only `_fail_unexpected`, which ends every failed pass, passes `count=True`: one failed pass uses one of CUT_OFF_TRIES (#1410)."""
    first_err = None
    for name in list(run.get('cut_off') or ()):
        try:
            _record_cut_off(db, job, run, plans, name)
        except Exception as exc:
            tries = run.setdefault('cut_off_tries', {})
            tries[name] = tries.get(name, 0) + int(count)
            if tries[name] >= CUT_OFF_TRIES:
                _drop_cut_off(run, name)
                run['cut_off_lost'] = True
                LOG.warning('sync_run job %s: cut-off record %s lost', job['id'], name)
            else:
                first_err = first_err or exc
                LOG.warning('sync_run job %s: cut-off record %s failed: %s', job['id'], name, type(exc).__name__)
            sync._store_plan(db, run)
        else:
            _drop_cut_off(run, name)
            sync._store_plan(db, run)
        if run['stages'].get(name, {}).get('status') == 'done':      # every result was saved before the error
            with transaction(db):
                db.execute("UPDATE job_step SET state='done', count=total, error=NULL, error_code=NULL WHERE job_id=? AND name=?", (job['id'], name))
    return first_err


def _flush_cut_off_steps(db, job, run, plans, names, *, retry_later=False):
    """Flush pending cut-off entries and set each stage's `job_step` as done or interrupted. With `retry_later` (an entry left by an earlier
    pass) a failure does not stop the stages still to run: `_settle_done` tries again (#1410)."""
    err = _flush_cut_off(db, job, run, plans)
    if err is not None and not retry_later:
        raise err
    with transaction(db):
        for name in names:
            if (run['stages'].get(name) or {}).get('status') == 'done':
                _set_step(db, job['id'], name, 'done')
                db.execute('UPDATE job_step SET count=total WHERE job_id=? AND name=?', (job['id'], name))
            else:
                _set_step(db, job['id'], name, 'failed', error=INTERRUPTED_MESSAGE)
            if name == 'lost_out':
                db.execute('UPDATE job_step SET count=? WHERE job_id=? AND name=?', (_lost_sent(run), job['id'], name))


def _mark_cut_off_lost(db, job_id):
    """Set the job error when a cut-off sync-log entry was dropped (inside the caller's transaction)."""
    db.execute('UPDATE job SET error=?, updated_at=? WHERE id=?', (CUT_OFF_LOST_MESSAGE, jobs._stamp(now()), job_id))


def _has_plan(run, plans, name):
    return bool(sync_run.lost_out(run)) if name == 'lost_out' else bool(plans.get(name))


def queue(db, run_id, form, *, via='app', actor=None, refused=None):
    """Queue a durable `sync_run` job for `run_id` and return its job id. A run that already has a job returns that job's id and a run
    applied or being applied in a request returns None; neither queues anything. A Brick Owl placement that cannot be made (#522 slice 6) is
    left out and appended to `refused` as `(row key, reason)` when a list is given, and raises when none is."""
    with sync_run._Claim(db, run_id):
        run = sync.load_plan(db, run_id, 'run')      # the run record alone first: a run already queued or applied answers even when a sub-plan has expired
        if run.get('job') or run.get('applied') or run.get('applying'):
            return run.get('job')
        plans = sync_run.load_plans(db, run)
        chosen = sync_run.validate_choices(db, run, plans, form, refused=refused)
        form_data = sync_run._extract_form(run, plans, form, chosen)
        form_data['marks'] = sync_run.marked_rows(db, run, plans) > 0     # #531: a pull with no change to make can still have rows to mark
        steps = [(name, _stage_total(run, plans, form_data, name)) for name in STAGES]
        active_steps = [(name, total) for name, total in steps if _has_work(form_data, name, total)]
        t = now()
        stamp = jobs._stamp(t)
        source = run.get('source', sync_run.SOURCE)
        via = _via(via)
        with transaction(db):
            job_id = db.execute(
                '''INSERT INTO job(source, kind, item_id, state, payload, via, actor, created_at, updated_at)
                   VALUES(?, ?, NULL, 'queued', ?, ?, ?, ?, ?)''',
                (source, KIND, json.dumps({'run': run_id}), via, actor, stamp, stamp),
            ).lastrowid
            for pos, (name, total) in enumerate(active_steps):
                db.execute(
                    '''INSERT INTO job_step(job_id, name, position, sources, source, state, count, total, updated_at)
                       VALUES(?, ?, ?, ?, ?, 'queued', 0, ?, ?)''',
                    (job_id, name, pos, json.dumps([source]), source, total, stamp),
                )
        run['job_form'] = form_data
        run['job'] = job_id
        run['applying'] = t.isoformat()
        run['queued'] = t.isoformat()
        sync._store_plan(db, run)
        return job_id


def _job_for_run(db, run_id):
    try:
        run = sync.load_plan(db, run_id, 'run')
    except errors.ValidationFailed:
        row = db.execute("SELECT id FROM job WHERE kind=? AND json_extract(payload, '$.run')=? ORDER BY id DESC LIMIT 1", (KIND, run_id)).fetchone()
        return row['id'] if row else None
    return run.get('job')


def request_stop(db, run_id):
    """Ask the worker to stop after the call in flight by setting `stop` on `job.payload`."""
    sync_run._checked(run_id)
    job_id = _job_for_run(db, run_id)
    if job_id is None:
        return False
    stamp = jobs._stamp(now())
    with transaction(db):
        db.execute("UPDATE job SET payload=json_set(coalesce(payload, '{}'), '$.stop', 1), updated_at=? WHERE id=?", (stamp, job_id))
        db.execute("UPDATE job SET retry_at=? WHERE id=? AND state='waiting_for_budget'", (stamp, job_id))     # a waiting job is claimed at once, to stop
    return True


def _stop_requested(db, job_id):
    row = db.execute('SELECT payload FROM job WHERE id=?', (job_id,)).fetchone()
    if not row or not row['payload']:
        return False
    return bool(json.loads(row['payload']).get('stop'))


def _refresh_plans(db, run, t=None):
    stamp = (t or now()).isoformat()
    run['created_at'] = stamp
    sync._store_plan(db, run)
    for name in ('pull', 'send', 'parts', 'fields'):
        plan_id = run.get(name)
        if not plan_id:
            continue
        try:
            plan = sync.load_plan(db, plan_id)
            plan['created_at'] = stamp
            sync._store_plan(db, plan)
        except errors.ValidationFailed:
            pass


def _retry_stamp(retry_at, t):
    if not retry_at:
        return jobs._stamp(jobs._midnight(t))
    if isinstance(retry_at, datetime):
        dt = retry_at if retry_at.tzinfo else retry_at.replace(tzinfo=timezone.utc)
        return jobs._stamp(dt)
    dt = datetime.fromisoformat(str(retry_at).replace('Z', '+00:00'))
    if not dt.tzinfo:
        dt = dt.replace(tzinfo=timezone.utc)
    return jobs._stamp(dt)


def _call_label(name, run, plans, key):
    if name == 'send':
        for row in (plans.get('send') or {}).get('rows', ()):
            if row['key'] == key:
                return f"Sending {row.get('number') or row.get('name') or key}"
    if name == 'lost_out':
        for row in (run.get('lost_out') or {}).get('rows', ()):
            if row['key'] == key:
                return f"Sending Lost Part {row.get('set_no')} {row.get('part_no')}"
    return _STAGE_NOW.get(name)


# single place for "a job a worker may take" (parameter: the stamp now), used by `drain` and `_claim`: use it rather than writing a copy
_RUNNABLE = "(state IN ('queued', 'running') OR (state='waiting_for_budget' AND retry_at IS NOT NULL AND retry_at<=?))"


def _release(db, job_id):
    """Single place for dropping the owner of a job (inside the caller's transaction): use it rather than writing a copy."""
    db.execute('DELETE FROM job_owner WHERE job_id=?', (job_id,))


def _claim(db, job_id, t):
    stamp = jobs._stamp(t)
    with transaction(db):
        if db.execute('SELECT 1 FROM job WHERE id=? AND kind=? AND ' + _RUNNABLE, (job_id, KIND, stamp)).fetchone() is None:
            return None
        owner = db.execute('SELECT pid, boot_id, start_ticks FROM job_owner WHERE job_id=?', (job_id,)).fetchone()
        if owner and jobs._alive(db, owner[0], job_id, owner[1], owner[2]):
            return None
        db.execute('INSERT OR REPLACE INTO job_owner(job_id, pid, claimed_at, boot_id, start_ticks) VALUES(?, ?, ?, ?, ?)',
                   (job_id, os.getpid(), stamp, *jobs.owner_identity()))
        db.execute("UPDATE job SET state='running', attempts=attempts+1, retry_at=NULL, error=NULL, error_code=NULL, updated_at=? WHERE id=?",
                   (stamp, job_id))
        jobs._CLAIMED.add((os.getpid(), jobs._path(db), job_id))
        return dict(db.execute('SELECT * FROM job WHERE id=?', (job_id,)).fetchone())


def _set_step(db, job_id, name, state, *, count=None, error=None, error_code=None, retry_at=None):
    stamp = jobs._stamp(now())
    if count is None:
        db.execute('UPDATE job_step SET state=?, error=?, error_code=?, retry_at=?, updated_at=? WHERE job_id=? AND name=?',
                   (state, error, error_code, retry_at, stamp, job_id, name))
    else:
        db.execute('UPDATE job_step SET state=?, count=?, error=?, error_code=?, retry_at=?, updated_at=? WHERE job_id=? AND name=?',
                   (state, count, error, error_code, retry_at, stamp, job_id, name))


def _lost_sent(run):
    """How many of the chosen Lost Parts were sent: the count of the job's `lost_out` step, whatever its status."""
    wanted = set((run.get('job_form') or {}).get('lostsend') or ())
    return sum(1 for r in (run.get('lost_out') or {}).get('rows', ()) if r.get('key') in wanted and r.get('outcome') == 'sent')


def _lost_note(run):
    """What the job says of chosen Lost Parts that did not all go while the send is locked, else None."""
    wanted = (run.get('job_form') or {}).get('lostsend') or ()
    if not lost_parts_send.SEND_LOCKED or _lost_sent(run) >= len(wanted):
        return None
    if (run['stages'].get('lost_out') or {}).get('status') == 'stopped':
        return 'Some Lost Parts were not sent; see the result' if _lost_sent(run) else 'Lost Parts were not sent; see the result'
    return 'Some Lost Parts failed or may be gone; see the result'


def _job_error(db, job_id, run, error):
    """The error of a job that closes as done: `error`, and with a Lost Parts note also the note and a Stop that was asked for."""
    note = _lost_note(run)
    if not note:
        return error
    stopped = 'Stopped at your request' if _stop_requested(db, job_id) else None
    return '. '.join(dict.fromkeys(filter(None, (stopped, error, note))))


def _close_open_steps(db, job_id, run):
    """Close the steps a crash left open on a job that ends as done, each from its stage (inside the caller's transaction)."""
    steps = db.execute("SELECT name, total FROM job_step WHERE job_id=? AND state IN ('queued', 'running', 'waiting_for_budget')", (job_id,)).fetchall()
    for step in steps:
        name = step['name']
        stage = run['stages'].get(name) or {}
        status = stage.get('status')
        if name == 'lost_out':
            count = _lost_sent(run)
        elif name == 'send':
            count = sum(1 for r in stage.get('results') or () if r.get('result') in sync.WENT)
        else:
            count = step['total'] if status == 'done' else None
        failed = status == 'failed' or (status == 'partial' and stage.get('message') == INTERRUPTED_MESSAGE)      # as `_flush_cut_off_steps` closes it
        _set_step(db, job_id, name, 'failed' if failed else 'done', count=count, error=stage.get('message') if failed or status == 'stopped' else None)


def _drop_unsent_lost_parts(db, job_id, run):
    """A job queued before the send was locked still has Lost Parts out: nothing more of it is sent, so its stage waits for nothing, the chosen
    rows that did not go are failed and its step is closed. A stage that already has an outcome keeps it."""
    if not run.get('lost_out') or sync_run.lost_out(run) is not None:
        return
    stage = run['stages'].get('lost_out') or {}
    if stage.get('status') in ('done', 'failed', 'partial', 'stopped', 'none'):
        return
    # a stage that had begun keeps its counts, failures and what may be gone; it is stopped, not erased
    run['stages']['lost_out'] = stage = sync_run.lost_out_unavailable(run, stage)
    _refresh_plans(db, run)
    with transaction(db):
        db.execute("UPDATE job_step SET state='done', count=?, error=?, error_code=NULL, retry_at=NULL, updated_at=? WHERE job_id=? AND name='lost_out'",
                   (_lost_sent(run), stage.get('message'), jobs._stamp(now()), job_id))


def _finish_stopped(db, job, run, plans, form_data, start_idx):
    _drop_unsent_lost_parts(db, job['id'], run)
    for name in STAGES[start_idx:]:
        existing = run['stages'].get(name)
        if existing and existing.get('status') in ('done', 'none', 'failed', 'partial', 'stopped'):
            continue
        if not _has_plan(run, plans, name):
            continue
        if not _has_work(form_data, name, _stage_total(run, plans, form_data, name)):
            run['stages'][name] = dict(status='none')
        else:
            stage = dict(existing or {}, status='stopped')       # a waiting stage keeps its rows for retry_send
            if name == 'lost_out':
                stage = sync_run.lost_out_stopped(run, form_data['lostsend'], stage)
            run['stages'][name] = stage
            with transaction(db):
                _set_step(db, job['id'], name, 'done', count=_lost_sent(run) if name == 'lost_out' else None, error='Stopped at your request')
    _settle_done(db, job, run, error='Stopped at your request')


def _settle_done(db, job, run, *, error=None):
    if run.get('cut_off'):      # a record an earlier pass could not write: the job does not close as done without it (#1410)
        err = _flush_cut_off(db, job, run, None)
        if err is not None:
            raise err
    events = sync_run.pull_events(run)
    t = now()
    stamp = jobs._stamp(t)
    if error is None and any(st.get('status') in ('failed', 'partial') or (st.get('counts') or {}).get('key_rejected') for st in run['stages'].values()):
        error = 'Some changes were not made; see the result'
    error = _job_error(db, job['id'], run, error)
    run['applied'] = dict(at=t.isoformat(), events=events, calls=list(sync_run.run_calls(db, run)))       # the run first: a crash between the two leaves a done run, which a takeover settles
    run.pop('applying', None)
    if 'job_progress' in run:
        run['job_progress']['now'] = None
    _refresh_plans(db, run, t)
    with transaction(db):
        sync_run.audit_run(db, run, events, job['via'], job['actor'])
        db.execute("UPDATE job SET state='done', error=?, error_code=NULL, retry_at=NULL, updated_at=? WHERE id=?",
                   (error, stamp, job['id']))
        _close_open_steps(db, job['id'], run)
        if run.get('cut_off_lost'):
            _mark_cut_off_lost(db, job['id'])
        _release(db, job['id'])


def _ensure_run_event(db, job, run):
    """A settled run always has its audit event (#1304): the run file says applied before the event is written, so a failed or interrupted audit
    write leaves a settled run without it. The settled branches call this; it writes the event only when none names the run. The caller owns the transaction."""
    marked = db.execute("SELECT 1 FROM event WHERE entity_kind='sync' AND field='run' "
                        "AND CASE WHEN json_valid(new_value) THEN json_extract(new_value, '$.run') END=? LIMIT 1", (run['id'],)).fetchone()
    if marked is None:
        sync_run.audit_run(db, run, (run.get('applied') or {}).get('events', []), job['via'], job['actor'])


def _settle_budget(db, job, run, stage_name, stage_msg, retry_at):
    t = now()
    stamp = jobs._stamp(t)
    retry_stamp = _retry_stamp(retry_at, t)
    if 'job_progress' in run:
        run['job_progress']['now'] = None
    _refresh_plans(db, run, t)
    with transaction(db):
        _set_step(db, job['id'], stage_name, 'waiting_for_budget', error=stage_msg, error_code='budget', retry_at=retry_stamp)
        db.execute("UPDATE job SET state='waiting_for_budget', error_code='budget', error=?, retry_at=?, updated_at=? WHERE id=?",
                   (stage_msg, retry_stamp, stamp, job['id']))
        _release(db, job['id'])


def _run_one(db, job, http):
    job_id = job['id']
    run_id = json.loads(job['payload'])['run']
    with sync_run._Claim(db, run_id):        # `queue` stores the form under this lock, after it commits the job
        run = sync.load_plan(db, run_id, 'run')
        plans = None if run.get('applied') else sync_run.load_plans(db, run)      # a settled run closes its job without its sub-plans
    form_data = run.get('job_form')
    if form_data is None:
        raise ValueError('Run has no job_form')
    if run.get('applied'):                   # settled in the run, the process stopped before the job: close the job (and write the event it may lack, #1304)
        if run.get('cut_off'):
            with transaction(db):
                _ensure_run_event(db, job, run)      # a record that keeps failing does not hold back the run's event (#1304, #892)
            err = _flush_cut_off(db, job, run, None)
            if err is not None:
                raise err
        with transaction(db):
            _ensure_run_event(db, job, run)
            if run.get('job_failed'):      # the failure path stored the run and could not close the job (#1321)
                _close_unexpected(db, job_id, run, failed=True)
            else:
                db.execute("UPDATE job SET state='done', updated_at=? WHERE id=?", (jobs._stamp(now()), job_id))
                _close_open_steps(db, job_id, run)
                error = _job_error(db, job_id, run, None)
                if error:
                    db.execute('UPDATE job SET error=? WHERE id=?', (error, job_id))
                _release(db, job_id)
            if run.get('cut_off_lost'):
                _mark_cut_off_lost(db, job_id)
        return
    run['applying'] = now().isoformat()
    prog = run.setdefault('job_progress', {})
    prog.setdefault('started_at', now().isoformat())
    prog.setdefault('calls', [])
    prog['now'] = None
    _refresh_plans(db, run)
    if run.get('cut_off'):
        _flush_cut_off_steps(db, job, run, plans, list(run['cut_off']), retry_later=True)

    if not run['stages']:        # the first pass only: a resume would write the Keep choices of an older preview over newer ones
        if _stop_requested(db, job_id):      # stopped before it started: nothing is done, not even the Keep choices
            _finish_stopped(db, job, run, plans, form_data, 0)
            return
        sync_run.remember_choices(db, run, plans, form_data)
    for idx, name in enumerate(STAGES):
        existing = run['stages'].get(name)
        if existing and existing.get('status') in ('done', 'none', 'failed', 'partial', 'stopped'):
            continue
        # a cut-off Lost Parts stage that may still send is entered again: its marked rows are settled first
        if existing and existing.get('status') == 'started' and not (name == 'lost_out' and _has_plan(run, plans, name)):
            run['stages'][name] = _interrupted(db, run, plans, form_data, name)
            run['cut_off'] = list(dict.fromkeys([*(run.get('cut_off') or ()), name]))      # stored before the record, so a failing one is written later (#892)
            _refresh_plans(db, run)
            _flush_cut_off_steps(db, job, run, plans, [name])
            continue
        if not _has_plan(run, plans, name):
            if name == 'lost_out':
                _drop_unsent_lost_parts(db, job_id, run)
            continue
        total = _stage_total(run, plans, form_data, name)
        if not _has_work(form_data, name, total):
            run['stages'][name] = dict(status='none')
            _refresh_plans(db, run)
            continue
        if _stop_requested(db, job_id):
            _finish_stopped(db, job, run, plans, form_data, idx)
            return

        run['stages'][name] = {'status': 'started'}
        prog['now'] = _STAGE_NOW.get(name)
        _refresh_plans(db, run)
        with transaction(db):
            _set_step(db, job_id, name, 'running')

        paused_holder = {'retry_at': None}
        done_holder = {'count': 0}

        def on_call(event, key, count, *, retry_at=None, _name=name, _holder=paused_holder, _done=done_holder):
            _done['count'] = count
            if event == 'before':
                prog['now'] = _call_label(_name, run, plans, key)
                prog['in_flight'] = key if _name == 'send' else None     # written down before the call: a restart then knows which send was cut off
                _refresh_plans(db, run)
            elif event == 'after':
                prog['in_flight'] = None
                ts = now().timestamp()
                prog['calls'] = [c for c in prog.get('calls', []) if c >= ts - 60.0] + [ts]
                _refresh_plans(db, run)
                with transaction(db):
                    db.execute('UPDATE job_step SET count=?, updated_at=? WHERE job_id=? AND name=?',
                               (count, jobs._stamp(now()), job_id, _name))
            elif event == 'paused':
                prog['in_flight'] = None
                _holder['retry_at'] = retry_at
                _refresh_plans(db, run)
                with transaction(db):
                    db.execute('UPDATE job_step SET count=?, updated_at=? WHERE job_id=? AND name=?',
                               (count, jobs._stamp(now()), job_id, _name))

        try:
            if name == 'pull':
                stage = sync_run.stage_pull(db, run, plans, form_data, via=job['via'], actor=job['actor'], raise_budget=True)
            elif name == 'parts':
                stage = sync_run.stage_parts(db, run, plans, form_data, via=job['via'], actor=job['actor'], raise_budget=True)
            elif name == 'fields':
                stage = sync_run.stage_fields(db, run, plans, form_data, via=job['via'], actor=job['actor'], raise_budget=True)
            elif name == 'send':
                stage = sync_run.stage_send(db, run, plans, form_data, http=http, per_key=True,
                                            should_stop=lambda: _stop_requested(db, job_id), on_call=on_call)
            else:
                stage = sync_run.stage_lost_out(db, run, form_data, http=http, per_key=True,
                                                should_stop=lambda: _stop_requested(db, job_id), on_call=on_call)
        except WaitingForBudget as exc:
            stage = run['stages'][name]
            _settle_budget(db, job, run, name, stage.get('message'), exc.retry_at)
            return

        _refresh_plans(db, run)
        status = (stage or {}).get('status')
        if status == 'waiting':
            if name == 'lost_out':
                with transaction(db):
                    db.execute('UPDATE job_step SET count=? WHERE job_id=? AND name=?', (_lost_sent(run), job_id, name))
            _settle_budget(db, job, run, name, stage.get('message'), paused_holder['retry_at'])
            return
        if status == 'stopped':
            with transaction(db):
                _set_step(db, job_id, name, 'done', count=_lost_sent(run) if name == 'lost_out' else done_holder['count'], error='Stopped at your request')
            _finish_stopped(db, job, run, plans, form_data, idx + 1)
            return
        done = sum(1 for r in (stage or {}).get('results') or () if r.get('result') in sync.WENT) if name == 'send' else total
        if name == 'lost_out':
            done = _lost_sent(run)
        with transaction(db):
            if status == 'failed':
                refused = name == 'send' and (stage.get('counts') or {}).get('key_rejected')      # a refused key fills the progress bar: count what went
                _set_step(db, job_id, name, 'failed', count=done if refused or name == 'lost_out' else done_holder['count'], error=stage.get('message'))
            else:
                _set_step(db, job_id, name, 'done', count=done)

    _settle_done(db, job, run)


def _close_unexpected(db, job_id, run, *, failed):
    """Close the job of an unexpected error (inside the caller's transaction): `failed`, or `done` for a run that settled by itself."""
    stamp = jobs._stamp(now())
    msg = jobs._safe('Sync run failed unexpectedly') if failed else 'The result was recorded, but the last step of the job failed'
    db.execute("UPDATE job SET state=?, error_code=?, error=?, retry_at=NULL, updated_at=? WHERE id=?",
               ('failed' if failed else 'done', 'source_error' if failed else None, msg, stamp, job_id))
    if run:
        db.execute("UPDATE job_step SET count=? WHERE job_id=? AND name='lost_out' AND state IN ('running', 'queued')", (_lost_sent(run), job_id))
    finished = [n for n, st in (run['stages'] if run else {}).items() if st.get('status') in ('done', 'none')]      # saved before the error: not failed
    for name in finished:
        db.execute("UPDATE job_step SET state='done', count=total, updated_at=? WHERE job_id=? AND name=? AND state IN ('running', 'queued')",
                   (stamp, job_id, name))
    db.execute("UPDATE job_step SET state='failed', error_code='source_error', error=?, updated_at=? WHERE job_id=? AND state IN ('running', 'queued')",
               (msg, stamp, job_id))
    _release(db, job_id)


def _fail_unexpected(db, job_id, *, write_failed=False):
    """An unexpected error in the worker. The job ends failed (done, when the run was already settled). A run that had begun shows its stages as
    they stand, with the run's audit entry, so the result page, undo and `retry_send` work; a run that never began is released to be queued again."""
    if db.in_transaction:
        db.rollback()
    job = run = plans = None
    try:
        job = db.execute('SELECT * FROM job WHERE id=?', (job_id,)).fetchone()
        run = sync.load_plan(db, json.loads(job['payload'])['run'], 'run')
        plans = None if run.get('applied') else sync_run.load_plans(db, run)
    except Exception as exc:
        run = plans = None      # a run whose plans could not be read is not half-read
        LOG.warning('sync_run job %s: its run could not be read: %s', job_id, type(exc).__name__)
    settled = bool(run and run.get('applied'))
    began = bool(run and any(st.get('status') != 'none' for st in run['stages'].values()))        # a `none` record is written before any work
    failed = not settled or bool(run.get('job_failed'))      # `job_failed`: this path stored the run, and its job could not be closed then
    closed = False
    if (settled and not run.get('cut_off')) or not began:      # a run that had begun (or still has cut-off entries) is closed below, together with its audit event (#1321)
        with transaction(db):
            _close_unexpected(db, job_id, run, failed=failed)
            if run and run.get('cut_off_lost'):
                _mark_cut_off_lost(db, job_id)
            if settled:      # in the same transaction as the close: a failing event write rolls the close back and the job stays takeover-able (#1304)
                _ensure_run_event(db, job, run)
        closed = True
    if run is None:
        return
    stored = False
    try:
        run.pop('applying', None)
        if 'job_progress' in run:
            run['job_progress']['now'] = None
        if not began and not settled:      # nothing ran: the run can be queued again
            for key in ('job', 'job_form', 'job_progress', 'cut_off'):
                run.pop(key, None)
            run['stages'] = {}      # only `none` records here: kept, the next try would skip those stages whatever is chosen then
        elif not settled:
            if write_failed:      # the data folder or database refused a write: what is stored may lack what went out, and the run page warns of that
                run['write_failed'] = True
            cut_off = []
            for name, stage in run['stages'].items():
                if stage.get('status') == 'started':
                    run['stages'][name] = dict(_interrupted(db, run, plans, run['job_form'], name), cause='error')      # no restart: the run page says so
                    cut_off.append(name)
            pending = list(dict.fromkeys([*(run.get('cut_off') or ()), *cut_off]))
            if pending:
                run['cut_off'] = pending
            run['applied'] = dict(at=now().isoformat(), events=sync_run.pull_events(run), calls=list(sync_run.run_calls(db, run)))
            run['job_failed'] = True
        sync._store_plan(db, run)             # the run first: a failing audit below must not leave it stuck as running
        stored = True
        _flush_cut_off(db, job, run, plans, count=True)
        if not closed and not run.get('cut_off'):      # one transaction: a failing event write leaves the job open, and the takeover of an applied run writes the event
            with transaction(db):
                _close_unexpected(db, job_id, run, failed=failed)
                if run.get('cut_off_lost'):
                    _mark_cut_off_lost(db, job_id)
                _ensure_run_event(db, job, run)
    except Exception as exc:
        LOG.warning('sync_run job %s: the failed run could not be stored: %s', job_id, type(exc).__name__)
        if began and not settled and not stored:      # the run does not read as applied: an open job would be resumed and send again
            with transaction(db):
                _close_unexpected(db, job_id, run, failed=True)


def drain(db, http=None):
    """Run every runnable `sync_run` job (queued, dead-owner running, or due waiting_for_budget)."""
    stamp = jobs._stamp(now())
    ids = [r[0] for r in db.execute(
        'SELECT id FROM job WHERE kind=? AND ' + _RUNNABLE + ' ORDER BY id',
        (KIND, stamp),
    ).fetchall()]
    ran = []
    path = jobs._path(db)
    for job_id in ids:
        try:
            job = _claim(db, job_id, now())
        except sqlite3.OperationalError as exc:          # the collection is busy: this pass leaves the job, the next one takes it
            LOG.warning('sync_run job %s not claimed: %s', job_id, type(exc).__name__)
            continue
        if job is None:
            continue
        try:
            _run_one(db, job, http)
            ran.append(dict(db.execute('SELECT * FROM job WHERE id=?', (job_id,)).fetchone()))
        except Exception as exc:
            LOG.warning('sync_run job %s failed unexpectedly: %s', job_id, type(exc).__name__)
            try:
                _fail_unexpected(db, job_id, write_failed=isinstance(exc, (OSError, sqlite3.Error)))
            except Exception as again:      # the close could not be written (#1304): the job stays open, the next pass takes it, the other jobs go on
                LOG.warning('sync_run job %s could not be closed after its failure: %s', job_id, type(again).__name__)
        except BaseException:
            if db.in_transaction:
                db.rollback()
            with transaction(db):
                _release(db, job_id)
            raise
        finally:
            jobs._CLAIMED.discard((os.getpid(), path, job_id))
    return ran


def _rate(calls, now_ts):
    """Requests per second over the last 30 s, None under two calls."""
    recent = [ts for ts in calls if ts >= now_ts - 30.0]
    return len(recent) / 30.0 if len(recent) >= 2 else None


def _seconds_left(started_at, done, total, now_ts):
    """Seconds to go at the pace so far, None before the first step is done."""
    if not (started_at and done > 0):
        return None
    elapsed = now_ts - datetime.fromisoformat(started_at).timestamp()
    return max(0, total - done) / (done / elapsed) if elapsed > 0 else None


def _stage_rows(steps, run_stages, current_now):
    """One progress row per job step; the stage shows what is happening now while it is `started`."""
    rows = []
    for step in steps:
        st = (run_stages.get(step['name']) or {}).get('status') or step['state']
        rows.append(dict(name=step['name'], status=st, done=step['count'], total=step['total'], now=current_now if st == 'started' else None))
    return rows


def progress(db, run_id):
    """Read-only progress snapshot of a `sync_run` job for the page and API."""
    # the reads and the returned dict only: the calculations go into _rate, _seconds_left and _stage_rows, new ones too
    run = sync.load_plan(db, run_id, 'run')
    job_id = run.get('job')
    job_row = db.execute('SELECT * FROM job WHERE id=?', (job_id,)).fetchone() if job_id is not None else None
    steps = db.execute('SELECT * FROM job_step WHERE job_id=? ORDER BY position', (job_id,)).fetchall() if job_id is not None else []
    payload = json.loads(job_row['payload'] or '{}') if job_row and job_row['payload'] else {}
    prog = run.get('job_progress') or {}
    current_now = prog.get('now')
    stage_list = _stage_rows(steps, run.get('stages') or {}, current_now)
    done = sum(s['done'] for s in stage_list)
    total = sum(s['total'] for s in stage_list)
    current_ts = now().timestamp()
    started_at = prog.get('started_at')
    source = run.get('source', sync_run.SOURCE)
    state = job_row['state'] if job_row else ('done' if run.get('applied') else None)
    return {
        'job': job_id,
        'state': state,
        'done': done,
        'total': total,
        'stages': stage_list,
        'now': current_now,
        'started_at': started_at,
        'requests_per_second': _rate(prog.get('calls') or [], current_ts),
        'seconds_left': _seconds_left(started_at, done, total, current_ts),
        'budget': sync_run.budget(db, source),
        'stop_requested': bool(payload.get('stop')),
        'retry_at': job_row['retry_at'] if job_row else None,
        'error': job_row['error'] if job_row else None,
        'result': run.get('applied'),
    }
