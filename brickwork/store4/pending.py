"""A copy waiting for BrickLink's part list (design 4.3 decision F as amended; issue #108, M.6c).

`copies.create_copy` puts a copy on Rebrickable's list with `inventory_pending='bricklink'` and a queued `bricklink_subsets` job.
Nothing is added to the schema: the state is read from the copy and its job (Ulf's decision 1).

- `settle_pending` runs after the job (`jobs.run` calls it): a `done` job switches each copy on it automatically, but only while
  nothing on the copy is checked or marked; a marked copy stays pending, which with a `done` job IS the offer "BrickLink list
  ready, switch now?". A job that ended `failed` for good releases its copies (the copy stays on Rebrickable's list).
- `pending_offer` reads the state for a screen; `accept_pending` is the M.6b switch; `cancel_pending` declines.

Every write is its own transaction with one event on the copy: `part_list_switch` (receipt `trigger`), `pending_failed` or
`pending_cancel`."""
import json

from . import copies, identity, jobs
from .audit import Events, need_transaction, transaction
from .connect import now
from .custom_items import REFUSED, is_custom
from .errors import Store4Error

FAILED, CANCEL = 'pending_failed', 'pending_cancel'
BRICKLINK = {'source': 'bricklink'}


class NotPending(Store4Error):
    """The copy is not waiting for a BrickLink list."""


class NotReady(Store4Error):
    """The copy's BrickLink list is not fetched yet, so there is nothing to switch to."""


def _job(db, job_id):
    row = db.execute('SELECT id, state, error_code, error, retry_at, attempts FROM main.job WHERE id=?', (job_id,)).fetchone()
    return None if row is None else dict(row)


def _final_failure(job):
    """A failed job with no retry left or due; a failed job with a `retry_at` is still waiting."""
    return job['state'] == 'failed' and job['retry_at'] is None


has_marks = copies.has_marks


def _fetched(db, item_id):
    return copies._latest_fetched(db, item_id, 'bricklink')


def _state(db, copy, job):
    """'ready' (job done, list fetched), 'failed' (failed for good) or 'waiting'. The single Python place for this; jobs.LEFTOVERS repeats the done-or-final rule in SQL, so change both together."""
    if job['state'] == 'done' and _fetched(db, copy['item_id']) is not None:
        return 'ready'
    return 'failed' if _final_failure(job) else 'waiting'


def pending_offer(db, copy_id):
    """None when the copy is not pending, else what a screen says about it:

    - `{'state': 'waiting', 'job': {...}}`: "BrickLink list pending"; the job is queued, running, waiting for budget or retrying.
    - `{'state': 'ready', 'job': {...}, 'marked': bool, 'preview': preview_switch(...)}`: "BrickLink list ready, switch now?";
      `preview['not_carried_over']` lists what the switch would not carry over. A copy with no marks is switched by
      `settle_pending` on its own; `ready` is what a marked copy shows. `preview` is None once the BrickLink key is removed (the
      switch is no longer offered; the read itself still works).
    - `{'state': 'failed', 'job': {...}}`: the job failed for good and `settle_pending` has not released the copy yet."""
    copy = copies._copy_row(db, copy_id)
    if copy['inventory_pending'] is None:
        return None
    job = _job(db, copy['pending_job_id'])
    state = _state(db, copy, job)
    if state == 'ready':
        offered = jobs._configured('bricklink')                # without the key BrickLink's list is not offered: no preview, the read still works
        return {'state': 'ready', 'job': job, 'marked': has_marks(db, copy_id),
                'preview': copies.preview_switch(db, copy_id, BRICKLINK) if offered else None}
    return {'state': state, 'job': job}


def pending_preference(db, copy):
    """The `{'old', 'new'}` preference a pending request remembered for this copy's waiting job, or None."""
    for row in db.execute("""SELECT new_value FROM main.event WHERE entity_kind='copy' AND entity_id=? AND field='pending_request'
                           ORDER BY id DESC""", (copy['id'],)):
        value = json.loads(row['new_value'])
        if value.get('pending_job_id') == copy['pending_job_id']:
            return value.get('preference')
    return None


def accept_pending(db, copy_id, *, via, actor=None):
    """The user accepts the offer: the M.6b switch to BrickLink's fetched list, receipt `trigger` `{'accepted': True, 'job_id'}`.
    Refused (`NotPending`, `NotReady`) unless the copy is pending and its job is done with a list stored. Returns the receipt."""
    with transaction(db, 'accepting a pending BrickLink list'):
        return accept_pending_in(db, copy_id, via=via, actor=actor)


def accept_pending_in(db, copy_id, *, via, actor=None):
    """`accept_pending` inside the caller's open write transaction (it opens none and commits nothing)."""
    need_transaction(db, 'accept_pending_in', 'accept_pending()')
    copy = copies._copy_row(db, copy_id)
    if copy['inventory_pending'] is None:
        raise NotPending(f'copy {copy_id} is not waiting for a BrickLink list')
    job = _job(db, copy['pending_job_id'])
    if _state(db, copy, job) != 'ready':
        raise NotReady(f'the BrickLink list for copy {copy_id} is not fetched yet (job {job["id"]} is {job["state"]})')
    return copies.switch_part_list_in(db, copy_id, BRICKLINK, via=via, actor=actor, while_pending_on=job['id'],
                                      trigger={'accepted': True, 'job_id': job['id']}, carry_preference=pending_preference(db, copy))


def request_bricklink(db, copy_id, *, via, actor=None, remember=False):
    """A copy that already exists moves to BrickLink's list (design 4.3 decision F, for an existing copy): with a fetched BrickLink
    list for the set it switches at once (`switch_part_list`, one receipt); without one it queues the `bricklink_subsets` job the way
    Add does for a new copy and waits (`inventory_pending='bricklink'`, `pending_job_id`, one `pending_request` event), staying on its
    Rebrickable list until `settle_pending` switches it. Needs a BrickLink key. Returns `{'switched': True, 'receipt': ...}` or
    `{'switched': False, 'pending': {'source', 'job_id', 'job_reused'}}`. A copy already waiting, or not on a Rebrickable list, is refused."""
    with transaction(db, 'requesting BrickLink\'s list'):
        return request_bricklink_in(db, copy_id, via=via, actor=actor, remember=remember)


def request_bricklink_in(db, copy_id, *, via, actor=None, remember=False):
    """`request_bricklink` inside the caller's open write transaction (it opens none and commits nothing)."""
    need_transaction(db, 'request_bricklink_in', 'request_bricklink()')
    copy = copies._copy_row(db, copy_id)
    if is_custom(db, copy['item_id']):
        raise Store4Error(REFUSED['choice'])
    if copy['archived_at'] is not None:
        raise Store4Error(f'copy {copy_id} is archived')
    if not jobs._configured('bricklink'):
        raise Store4Error("BrickLink's list is not offered without a BrickLink key")
    if copy['inventory_pending'] is not None:
        raise Store4Error(f'copy {copy_id} is already waiting for a BrickLink list')
    copies.refuse_lent(db, copy_id, Store4Error)
    if _fetched(db, copy['item_id']) is not None:          # also a copy already on BrickLink's list: a newer fetched list is a switch; the same one is refused
        return {'switched': True, 'receipt': copies.switch_part_list_in(db, copy_id, BRICKLINK, via=via, actor=actor, remember=remember)}
    if copy['inventory_source'] == 'bricklink':
        raise copies.NothingToSwitch(f'copy {copy_id} already uses BrickLink\'s list')
    if copy['inventory_source'] != 'rebrickable':
        raise Store4Error(f'copy {copy_id} is not on a Rebrickable list, which a copy waiting for BrickLink\'s list stays on')
    identity.project(db, copy['item_id'])
    number = db.execute('SELECT born_key FROM main.item WHERE id=?', (copy['item_id'],)).fetchone()['born_key']
    wanted = copies.remembered_choice(db, copy['item_id'], BRICKLINK) if remember else None
    job, created = jobs.queue_in(db, 'bricklink_subsets', item_id=copy['item_id'], payload=number, via=via, actor=actor)
    kept = None
    if remember:                                           # the old value stays with the request: the settling switch carries it, Cancel restores it
        kept = copies.remember_part_list_preference_in(db, copy['item_id'], wanted, via=via, actor=actor)
    db.execute('UPDATE main.copy SET inventory_pending=\'bricklink\', pending_job_id=?, updated_at=? WHERE id=?', (job, now(), copy_id))
    Events(db, via, actor).write('copy', copy_id, 'pending_request', old={'inventory_pending': None, 'pending_job_id': None},
                                 new={'inventory_pending': 'bricklink', 'pending_job_id': job, 'job_reused': not created,
                                      **({'preference': kept} if kept else {})})
    return {'switched': False, 'pending': {'source': 'bricklink', 'job_id': job, 'job_reused': not created}}


def cancel_pending(db, copy_id, *, via, actor=None):
    """The user declines (or gives up waiting): pending and its job id are cleared in one transaction with one event (`copy`,
    field `pending_cancel`). Rebrickable's lines are not touched. The job is left alone: `jobs` has no cancel path and no state
    for one, and a fetched list is useful to the set's next copy anyway. Returns the event's `new_value`."""
    with transaction(db, 'cancelling a pending BrickLink list'):
        return cancel_pending_in(db, copy_id, via=via, actor=actor)


def cancel_pending_in(db, copy_id, *, via, actor=None):
    """The user declines (or gives up waiting): pending and its job id are cleared in one transaction with one event (`copy`,
    field `pending_cancel`). Rebrickable's lines are not touched. The job is left alone: `jobs` has no cancel path and no state
    for one, and a fetched list is useful to the set's next copy anyway. Returns the event's `new_value`.

    `cancel_pending` inside the caller's open write transaction (it opens none and commits nothing)."""
    need_transaction(db, 'cancel_pending_in', 'cancel_pending()')
    return _release(db, copy_id, CANCEL, via, actor)


def _release(db, copy_id, field, via, actor, *, job_id=None):
    copy = copies._copy_row(db, copy_id)
    if copy['inventory_pending'] is None or (job_id is not None and copy['pending_job_id'] != job_id):
        raise NotPending(f'copy {copy_id} is not waiting for a BrickLink list' + (f' from job {job_id}' if job_id else ''))
    job = _job(db, copy['pending_job_id'])
    if field == FAILED and not _final_failure(job):         # the decision to release was taken before this transaction: a requeue since makes it stale
        raise NotPending(f'copy {copy_id} is waiting for job {job["id"]} again ({job["state"]})')
    if field == CANCEL:                                    # cancelling puts back the preference the request remembered (unless it was changed since)
        kept = pending_preference(db, copy)
        if kept and copies.preference_still_ours(db, copy['item_id'], kept):
            copies.restore_part_list_preference_in(db, copy['item_id'], kept['old'], via=via, actor=actor)
    db.execute('UPDATE main.copy SET inventory_pending=NULL, pending_job_id=NULL, updated_at=? WHERE id=?', (now(), copy_id))
    new = {'job_id': job['id'], 'job_state': job['state'], 'inventory_source': copy['inventory_source'],
           'inventory_version': copy['inventory_version']}
    if field == FAILED:
        new.update(error_code=job['error_code'], error=job['error'])
    Events(db, via, actor).write('copy', copy_id, field, old={'inventory_pending': 'bricklink', 'pending_job_id': job['id']}, new=new)
    return new


def settle_pending(db, job_id=None, *, via, actor=None):
    """Settle the copies waiting on `job_id` (all pending copies when None) and return one entry per copy that was acted on or
    deliberately left, `{'copy_id', 'job_id', 'outcome'}`:

    - `switched`: the job is done with a BrickLink list stored and nothing on the copy is checked or marked; the copy switched
      (receipt `trigger` `{'automatic': True, 'job_id'}`, `event_id` added here).
    - `offered`: done, but the copy has marks; it stays pending, `pending_offer` says what would not carry over.
    - `released`: the job failed for good (not_found, invalid_reply, unidentified, source_not_configured, retries used up); pending
      is cleared with a `pending_failed` event naming the job's error code, the copy stays on its Rebrickable list.
    - `error`: the switch itself was refused (`error` has the text); the copy stays pending and usable.

    A queued, running, waiting or retrying job leaves its copies pending and is not reported. Each copy is its own transaction."""
    args = () if job_id is None else (job_id,)
    ids = [r[0] for r in db.execute(f"""SELECT id FROM main.copy WHERE inventory_pending='bricklink'
                                        {'' if job_id is None else 'AND pending_job_id=?'} ORDER BY created_at, id""", args)]
    out = []
    for copy_id in ids:
        copy = copies._copy_row(db, copy_id)
        if copy['inventory_pending'] is None:                       # settled by an earlier step of this loop
            continue
        job = _job(db, copy['pending_job_id'])
        entry = {'copy_id': copy_id, 'job_id': job['id']}
        state = _state(db, copy, job)                               # new branches go into _state and the helpers
        if state == 'ready':
            try:
                receipt = copies.switch_part_list(db, copy_id, BRICKLINK, via=via, actor=actor, unless_marked=True,
                                                  while_pending_on=job['id'], trigger={'automatic': True, 'job_id': job['id']},
                                                  carry_preference=pending_preference(db, copy))
            except copies.PendingChanged:                           # cancelled or settled by another connection meanwhile
                continue
            except copies.CopyMarked:
                out.append({**entry, 'outcome': 'offered'})
            except Store4Error as exc:
                out.append({**entry, 'outcome': 'error', 'error': str(exc)})
            else:
                out.append({**entry, 'outcome': 'switched', 'event_id': receipt['event_id']})
        elif state == 'failed':
            try:
                with transaction(db, 'releasing a pending copy'):
                    _release(db, copy_id, FAILED, via, actor, job_id=job['id'])
            except NotPending:                                      # cancelled or settled by another connection meanwhile
                continue
            out.append({**entry, 'outcome': 'released', 'error_code': job['error_code']})
    return out
