"""The import pipeline on the 4.0 store (M.8c, issue #110; design 5.2, 6.5, 3.8): one `pipeline` job per Add, six steps.

A job is a row of `job` (source `import`, kind `item`, `item_id` the item) with one `job_step` per step name; the order and the
step names come from the setting `import_order:<kind>` (the migration carries it, kind words), default `STEPS`. The job survives a
restart and is run by `core.drainer` beside `store4.jobs` (which runs only its own two fetch kinds and ignores this one).

What a step does until the source handlers return (M.8f):

- `identity`, `inventory`, `matching` finish locally from the catalogue and the collection; no network. A step that finds nothing to
  work with ends `done` with the code `unidentified` (the item has no number from any provider, or no BrickLink number for
  `matching`) or `not_found` (an identified set or figure with no part list); a finding is not a failure, so the job finishes.
- `pictures`, `metadata` and `market_price` need a source handler. Handlers are registered with `register(step, source, handler)`
  (M.8f does that). A step with no handler for any of its sources ends `done` with `error` = `SKIPPED`, count 0 and no source, so
  the job finishes and a screen can say the step was skipped; it is not `failed` and `queue_retry` leaves it alone. A handler
  registered later runs for new jobs; steps already skipped stay skipped (a pictures refresh is queued explicitly).

A handler is `handler(db, job, step)`; it returns normally (step done), raises `StepDone(code, message)` (done with a finding, such as
`unidentified` for an item with no number the source knows), `StepWait(retry_at, why)` (waiting for budget) or `StepFailed(code, message)`
(failed). The job is `done` when no step failed or waits, `waiting_for_budget` with the earliest
`retry_at` while one waits, else `failed`; `queue_retry` puts failed steps back.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import re

from ..store4.audit import Events
from ..store4.connect import has_catalogue, now
from . import custom_items, errors, items
from .connect import connect
from .transaction import transaction

OPTIONAL_STEPS = ('instructions', 'omr', 'convert')
STEPS = ('identity', 'inventory', 'matching', 'pictures', 'metadata', 'market_price')
TYPES = set(items.KINDS)                        # the keys of `import_order:<kind>` and of the per-kind source lists
KIND, SOURCE = 'item', 'import'                  # design 5.2 and the user journey: `job(source=import, kind=item, item_id)` + six `job_step`
LOCAL = ('identity', 'inventory', 'matching')
SKIPPED = 'skipped: no source handler is registered for this step'
DEFAULT_PRIORITY = {                            # design 6.8 for the pictures; single place, `core.pictures.DEFAULT_ORDER` is its `pictures` entry, use it rather than a copy
    'pictures': {'part': ['rebrickable_dump', 'bricklink', 'rebrickable_api'], '*': ['bricklink', 'rebrickable_dump']},
    'metadata': {'set': ['brickset']}, 'market_price': {'*': ['bricklink']},
}
LABELS = {'identity': 'Checking identity', 'inventory': 'Checking the part list', 'matching': 'Matching ids',
          'pictures': 'Downloading images', 'metadata': 'Fetching set metadata', 'market_price': 'Fetching market price',
          'omr': 'Looking up 3D models', 'convert': 'Converting the 3D model', 'scan': 'Scanning the instruction folder'}
NAMES = {'bricklink': 'BrickLink', 'rebrickable': 'Rebrickable', 'rebrickable_dump': 'Rebrickable', 'rebrickable_api': 'Rebrickable',
         'brickset': 'Brickset', 'catalogue': 'Catalogue', 'picture_refresh': 'Pictures'}
LEGACY_PICTURE_SOURCES = {'rebrickable': ('rebrickable_dump', 'rebrickable_api')}


def translate_picture_sources(names):
    """The picture source ids of `names` without a suffix, 3.3's `rebrickable` translated, repeats dropped. Single place, use it rather than writing a copy."""
    bare = [n.split(':')[0] for n in names]
    return list(dict.fromkeys(n for s in bare for n in LEGACY_PICTURE_SOURCES.get(s, (s,))))


HANDLERS = {}                                   # (step, source) -> handler(db, job, step); filled by `core.source_ops.register_handlers`
_CLAIMED_JOBS = set()                           # (pid, path, job) this process is running
# A job that may run now (one `?` bound to now()); the single place for this predicate, use it rather than writing a copy.
RUNNABLE_SQL = "(state IN ('queued','running') OR (state IN ('waiting_for_budget','failed') AND retry_at IS NOT NULL AND retry_at<=?))"
# The states of a job (or step) that has not finished; the single place for this tuple, use it rather than writing a copy.
LIVE_STATES = ('queued', 'running', 'waiting_for_budget')


def _claim_key(path, job):
    # The key of a job in `_CLAIMED_JOBS`; the single place for it, use it rather than writing a copy.
    return (os.getpid(), str(Path(path).resolve()), job)


def _own(db, job, stamp):
    # Write this process as the job's owner; the single place for the owner row, use it rather than writing a copy.
    from ..store4.jobs import owner_identity
    db.execute('INSERT OR REPLACE INTO main.job_owner(job_id, pid, claimed_at, boot_id, start_ticks) VALUES(?, ?, ?, ?, ?)',
               (job, os.getpid(), stamp, *owner_identity()))


def _settled(step):
    # A step the run leaves alone (done, failed, or waiting for a retry still ahead); the single place for it, use it rather than writing a copy.
    return step['state'] in ('done', 'failed') or step['state'] == 'waiting_for_budget' and step['retry_at'] and step['retry_at'] > now()


class StepWait(Exception):
    """Raised by a handler: the step waits for a budget or a rate pause until `retry_at` (an ISO stamp)."""

    def __init__(self, retry_at, why='waiting for budget'):
        super().__init__(why)
        self.retry_at, self.why = retry_at, why


class StepNeedsKey(Exception):
    """Raised by a handler: the source has no key (#139). Not a failure: the step ends done with `source_not_configured` and its reason,
    and storing the key puts it back in the queue (`requeue_for_key`). A key the source refused is a failure (StepFailed)."""

    def __init__(self, message):
        super().__init__(message)
        self.message = message


class StepDone(Exception):
    """Raised by a handler that found nothing to work with: the step ends done with the finding (`unidentified`, `not_found`)."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


class StepFailed(Exception):
    """Raised by a handler: the step failed with one of the job_step error codes."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def register(step, source, handler):
    """Run `handler(db, job, step)` for `step` when `source` is the one being tried (M.8f)."""
    if step not in STEPS:
        raise ValueError(f'{step!r} is not a pipeline step')
    HANDLERS[step, source] = handler


def yield_worker(db):
    """Never switch greenlets while this connection holds a transaction."""
    if db.in_transaction:
        return
    import sys
    monkey = sys.modules.get('gevent.monkey')
    if monkey and monkey.is_module_patched('time'):
        sys.modules['gevent'].sleep(0)


def cooperative(db, rows):
    """Cooperate after each unit unless a transaction is still open."""
    for row in rows:
        try:
            yield row
        finally:
            yield_worker(db)


def owner_pid_alive(pid, boot_id=None, start_ticks=None, *, path=None, job=None):
    """A same-pid row is live only when this process holds its job claim; another pid only when it is the process that claimed:
    same kernel boot id and same start ticks, NULL identity counting as dead where /proc answers (#167, `store4.jobs.pid_alive`).
    Where /proc cannot answer (macOS) the pid alone decides."""
    if pid is None:
        return False
    if pid == os.getpid():
        return _claim_key(path, job) in _CLAIMED_JOBS if path is not None else False
    from ..store4.jobs import pid_alive
    return pid_alive(pid, boot_id, start_ticks)


def validate_priority(value):
    """A `source_priority` value: some of the six steps, each `{kind or '*': [source ids]}`."""
    if not isinstance(value, dict) or not set(value) <= set(STEPS):
        raise ValueError('source_priority names only the pipeline steps')
    for step, kinds in value.items():
        if not isinstance(kinds, dict) or not kinds or any(k not in TYPES | {'*'} for k in kinds):
            raise ValueError('invalid item kind')
        for sources in kinds.values():
            if (not isinstance(sources, list) or not sources
                    or any(not isinstance(s, str) or not re.fullmatch('[a-z][a-z0-9_:]*', s) for s in sources)
                    or len(sources) != len(set(sources))):
                raise ValueError('invalid source priority')
    return value


def setting(db, key):
    # The single place the app reads a raw setting value; use it rather than writing a copy.
    row = db.execute('SELECT value FROM main.setting WHERE key=?', (key,)).fetchone()
    return row[0] if row else None


def order_for(db, kind):
    """The steps to run for an item of `kind`: `import_order:<kind>`, else every step in `STEPS` order."""
    raw = setting(db, 'import_order:' + kind)
    order = json.loads(raw) if raw else list(STEPS)
    if not isinstance(order, list) or len(order) != len(STEPS) or set(order) != set(STEPS):
        raise ValueError('Check the import order in Tools & Admin')
    return order


def sources_for(db, step, kind):
    """The source ids a step tries, in order: the local steps use the catalogue; pictures take `pictures.order_from` (the kind's list, else
    `*`, else the default, legacy names translated, unknown sources kept); the others the kind's list of `source_priority`
    (the setting when it names the step, else `DEFAULT_PRIORITY`)."""
    if step in LOCAL:
        return ['catalogue']
    if step == 'pictures':
        from . import pictures
        stored = setting(db, 'source_priority')
        table = json.loads(stored).get('pictures') if stored else None
        return pictures.order_from(table, kind, known_only=False)
    stored = setting(db, 'source_priority')
    table = json.loads(stored).get(step) if stored else None
    table = table or DEFAULT_PRIORITY.get(step) or {}
    return list(table.get(kind, table.get('*', [])))


class Pipeline:
    kind = KIND

    def __init__(self, db, *, handlers=None):
        self.db = db
        self.path = Path(db.execute('PRAGMA database_list').fetchone()['file'])
        self.handlers = handlers or {}            # per instance, tried before the module registry

    # ---- queue ----

    def queue_steps(self, item_id, steps=None, *, via, actor=None, refresh=False, batch=None, auto=False):
        """Queue a job for the item and return its id. Writes inside the caller's open write transaction (Add's). `refresh` asks the
        steps to fetch again what they already have (a picture refresh of every held item). `batch` (#127) names the bulk action the job
        belongs to: the drain runs interactive jobs ahead of batch jobs, and Jobs shows a batch as one row.

        A custom set has no number at a provider: with `steps` None nothing is written and None is returned; named steps other than
        exactly `convert` (local) raise `errors.Conflict`."""
        if not self.db.in_transaction:
            raise ValueError('queue_steps needs the caller\'s open write transaction')
        if via not in ('app', 'cli', 'api', 'import'):
            raise ValueError('invalid import origin')
        items.ensure(self.db, item_id)
        kind = self.db.execute('SELECT kind FROM main.item WHERE id=?', (item_id,)).fetchone()['kind']
        if kind == 'set' and custom_items.is_custom(self.db, item_id):
            if steps is None:
                return None
            steps = list(steps)
            if steps != ['convert']:
                raise errors.Conflict(custom_items.REFUSED['fetch'])
        auto = auto or steps is None
        if steps is None:   # the automatic paths (Add, imports): a picture not found lately is not asked for again (#1671)
            from .pictures import recently_not_found
            steps = order_for(self.db, kind)
            if recently_not_found(self.db, [item_id]):
                steps = [s for s in steps if s != 'pictures'] or steps
        steps = list(steps)
        if not steps or any(s not in STEPS + OPTIONAL_STEPS for s in steps) or len(set(steps)) != len(steps):
            raise ValueError('invalid refresh steps')
        stamp, actor = now(), actor if via == 'api' else None
        job = self.db.execute('''INSERT INTO main.job(source, kind, item_id, state, payload, via, actor, created_at, updated_at)
                                 VALUES(?, ?, ?, 'queued', ?, ?, ?, ?, ?)''',
                              (SOURCE, self.kind, item_id, json.dumps({'steps': steps, **({'refresh': True} if refresh else {}), **({'auto': True} if auto else {}), **({'batch': batch} if batch else {})}), via, actor, stamp, stamp)).lastrowid
        for position, step in enumerate(steps):
            self.db.execute('INSERT INTO main.job_step(job_id, name, position, sources, total, updated_at) VALUES(?, ?, ?, ?, 1, ?)',
                            (job, step, position, json.dumps(sources_for(self.db, step, kind)), stamp))
        Events(self.db, via, actor).write('job', job, 'queued', new={'kind': KIND, 'item_id': item_id, 'steps': steps})
        return job

    def status(self, job):
        row = self.db.execute('SELECT * FROM main.job WHERE id=? AND kind=?', (job, self.kind)).fetchone()
        if not row:
            raise ValueError('unknown import job')
        return {**dict(row), 'steps': [dict(s) for s in self.db.execute('SELECT * FROM main.job_step WHERE job_id=? ORDER BY position', (job,))]}

    def list_jobs(self, failed=False):
        return [self.status(r[0]) for r in self.db.execute(
            "SELECT id FROM main.job WHERE kind=? AND (?=0 OR state='failed' OR EXISTS "
            "(SELECT 1 FROM main.job_step WHERE job_id=job.id AND state='failed')) ORDER BY id DESC", (self.kind, int(failed)))]

    def queue_retry(self, job, step=None):
        """Put the failed steps (or the named failed step) back to queued, and the job with them."""
        with transaction(self.db):
            snapshot = self.status(job)
            if self.owner_alive(job):
                raise ValueError('import job is running')
            if step is not None and step not in {s['name'] for s in snapshot['steps']}:
                raise ValueError('unknown import step')
            stamp, by_hand, omr_requeued = now(), False, False
            for saved in snapshot['steps']:
                if saved['state'] != 'failed' or step is not None and saved['name'] != step:
                    continue
                self.db.execute('''UPDATE main.job_step SET state='queued', source_index=0, error=NULL, error_code=NULL, retry_at=NULL,
                                   updated_at=? WHERE job_id=? AND name=?''', (stamp, job, saved['name']))
                by_hand = by_hand or saved['name'] == 'pictures'
                omr_requeued = omr_requeued or saved['name'] == 'omr'
            self.db.execute("UPDATE main.job SET state='queued', error=NULL, error_code=NULL, retry_at=NULL, updated_at=? WHERE id=?", (stamp, job))
            if by_hand:   # pictures retried by hand are asked for again, however lately they were not found (#1671)
                self.db.execute("UPDATE main.job SET payload=json_remove(payload, '$.auto') WHERE id=?", (job,))
            if omr_requeued:   # an OMR step retried by hand gets a fresh count of Retry-After waits (#1748)
                self.db.execute("UPDATE main.job SET payload=json_remove(payload, '$.waits') WHERE id=?", (job,))
        return job

    def retry(self, job, step=None):
        self.queue_retry(job, step)
        return self.run(job)

    # ---- run ----

    def owner_alive(self, job):
        owner = self.db.execute('SELECT pid, boot_id, start_ticks FROM main.job_owner WHERE job_id=?', (job,)).fetchone()
        return owner_pid_alive(*owner, path=self.path, job=job) if owner else False

    def _claim(self, job):
        """Take the job if it may run now: its snapshot, or None (not runnable, finished, or another process has it)."""
        with transaction(self.db):
            snapshot = self.status(job)
            due = snapshot['state'] in ('waiting_for_budget', 'failed') and snapshot['retry_at'] and snapshot['retry_at'] <= now()
            if not (snapshot['state'] in ('queued', 'running') or due) or self.owner_alive(job):
                return None
            stamp = now()
            _own(self.db, job, stamp)
            counted = self._counts_a_try(snapshot)
            self.db.execute("UPDATE main.job SET state='running', attempts=attempts+?, retry_at=NULL, updated_at=? WHERE id=?",
                            (int(counted), stamp, job))
            _CLAIMED_JOBS.add(_claim_key(self.path, job))
            return {**self.status(job), 'try_counted': counted}         # the convert step acts on this decision (#1497)

    def _counts_a_try(self, snapshot):
        # #1497: a run whose next step is `convert` while the parts library is missing only waits, so the claim does not count it;
        # decided before the count, so a run cut short keeps no try either. The step squares a library that came or went since.
        pending = [s['name'] for s in snapshot['steps'] if not _settled(s)]
        if not pending:                                                 # a convert run cut off before `_finish`: not a try, and the
            return not any(s['name'] == 'convert' for s in snapshot['steps'])   # step counts one if it runs after all; others count as before
        if pending[0] != 'convert':
            return True
        from .model_convert import waits_for_library
        return not waits_for_library(self.db)

    def _put(self, job, step, state, *, source=None, error=None, code=None, retry_at=None, count=0, total=1):
        with transaction(self.db):
            self.db.execute('''UPDATE main.job_step SET state=?, source=?, error=?, error_code=?, retry_at=?, count=?, total=?, updated_at=?
                               WHERE job_id=? AND name=?''', (state, source, error, code, retry_at, count, total, now(), job, step))

    def run(self, job):
        snapshot = self._claim(job)
        if snapshot is None:
            return self.status(job)
        try:
            for saved in cooperative(self.db, snapshot['steps']):
                if _settled(saved):
                    continue
                current = next(s for s in self.status(job)['steps'] if s['name'] == saved['name'])
                if _settled(current):
                    continue
                self._step(snapshot, current)
            self._finish(job)
        except BaseException:
            if self.db.in_transaction:
                self.db.rollback()
            with transaction(self.db):                       # an interrupted job waits for the next pass
                self.db.execute("UPDATE main.job SET state='queued', updated_at=? WHERE id=? AND state='running'", (now(), job))
            raise
        finally:
            if self.db.in_transaction:
                self.db.rollback()
            with transaction(self.db):
                self.db.execute('DELETE FROM main.job_owner WHERE job_id=?', (job,))
            _CLAIMED_JOBS.discard(_claim_key(self.path, job))
        return self.status(job)

    def _finish(self, job):
        # The job's final state from its steps; the single place for it, use it rather than writing a copy.
        steps = self.status(job)['steps']
        waits = [s['retry_at'] for s in steps if s['state'] == 'waiting_for_budget' and s['retry_at']]
        failures = [s for s in steps if s['state'] == 'failed']
        state = 'waiting_for_budget' if waits else 'failed' if failures else 'done'
        with transaction(self.db):
            self.db.execute('UPDATE main.job SET state=?, error=?, error_code=?, retry_at=?, updated_at=? WHERE id=?',
                            (state, failures[0]['error'] if failures else None, failures[0]['error_code'] if failures else None,
                             min(waits) if waits else None, now(), job))

    def _step(self, job, saved):
        name, sources = saved['name'], json.loads(saved['sources'])
        if name == 'instructions':
            from .instructions import find
            message = find(self.db, job)
            self._put(job['id'], name, 'done', error=message, count=1)
            return
        if name == 'omr':                                               # #1099: the OMR lookup and the model download
            from .model_fetch import ASKED_TO_WAIT, run as fetch_models
            self._put(job['id'], name, 'running')
            state, message, code, retry_at = fetch_models(self.db, job)
            with transaction(self.db):                                  # a Retry-After wait is not a try
                self._put(job['id'], name, state, error=message, code=code, retry_at=retry_at, count=1)
                if (state, message) == ('waiting_for_budget', ASKED_TO_WAIT) and job.get('try_counted'):
                    self.db.execute('UPDATE main.job SET attempts=attempts-1 WHERE id=? AND attempts>0', (job['id'],))
            return
        if name == 'convert':                                           # #1168: convert one downloaded set model to GLB
            from .model_convert import run_step as convert_model
            self._put(job['id'], name, 'running')
            from .model_convert import BUSY_MESSAGE, CAME_BACK_MESSAGE, MISSING_LIBRARY_MESSAGE, came_back
            state, message, code, retry_at = convert_model(self.db, job)
            with transaction(self.db):                                  # the library went since the claim counted, or another conversion runs: the wait is not a try
                if state == 'done' and came_back(self.db, job, message):        # the next pass converts it; only a new download leads here
                    state, message, retry_at = 'waiting_for_budget', CAME_BACK_MESSAGE, now()
                self._put(job['id'], name, state, error=message, code=code, retry_at=retry_at, count=1)
                waits = (MISSING_LIBRARY_MESSAGE, BUSY_MESSAGE, CAME_BACK_MESSAGE)
                if (state, code) == ('waiting_for_budget', None) and message in waits and job.get('try_counted'):
                    self.db.execute('UPDATE main.job SET attempts=attempts-1 WHERE id=? AND attempts>0', (job['id'],))
            return
        self._put(job['id'], name, 'running', source=sources[saved['source_index']] if saved['source_index'] < len(sources) else None)
        if name in LOCAL:
            with transaction(self.db):                                   # the step's own writes and its state commit together
                code, message = LOCAL_STEPS[name](self.db, job['item_id'])
                self._put(job['id'], name, 'done', source='catalogue', error=message, code=code, count=1, total=1)
            return
        failed = None                                                   # (failure, source): the most telling provider failure so far
        needs_key = None                                                # (reason, source): a source without a key (#139)
        for index in range(saved['source_index'], len(sources)):
            source = sources[index]
            handler = self.handlers.get((name, source)) or HANDLERS.get((name, source))
            if handler is None:
                continue
            with transaction(self.db):
                self.db.execute('UPDATE main.job_step SET source_index=? WHERE job_id=? AND name=?', (index, job['id'], name))
            try:
                handler(self.db, job, saved)
            except StepDone as finding:
                self._put(job['id'], name, 'done', source=source, error=finding.message, code=finding.code, count=1, total=1)
                return
            except StepWait as wait:
                self._put(job['id'], name, 'waiting_for_budget', source=source, error=wait.why, code='budget', retry_at=wait.retry_at)
                return
            except StepNeedsKey as need:
                needs_key = needs_key or (need.message, source)
                continue
            except StepFailed as failure:
                if failed is None or failure.code != 'not_found':       # a source that only cannot name the item never hides a real error
                    failed = (failure, source)
                continue
            self._put(job['id'], name, 'done', source=source, count=1, total=1)
            return
        if failed is not None:                                          # a fallback without a handler does not erase the failure
            failure, source = failed
            self._put(job['id'], name, 'failed', source=source, error=failure.message, code=failure.code)
            return
        if needs_key is not None:                                       # #139: only a key is missing: done, waiting for it, not failed
            reason, source = needs_key
            self._put(job['id'], name, 'done', source=source, error=reason, code='source_not_configured', count=0, total=1)
            return
        self._put(job['id'], name, 'done', error=SKIPPED if sources else 'skipped: no source is set for this step and kind', count=0, total=0)

    def drain(self, limit=100):
        """Run the pipeline jobs that may run now: queued ones, claims that died, and waiting or failed ones whose retry is due.

        #127: the next job is chosen one at a time, interactive jobs (an Add's, a single Update) before batch jobs (a bulk refresh), oldest
        first within each. Before a batch job, a runnable fetch job (an Add's part list) ends the pass, so the drainer runs it next; a bulk
        refresh of thousands of items never keeps a new set waiting for more than the job in hand."""
        ran, seen = [], []
        while len(seen) < limit:
            row = self.db.execute(f'''SELECT id, {BATCH_SQL} IS NOT NULL batch FROM main.job WHERE kind=? AND {RUNNABLE_SQL}
                AND id NOT IN (SELECT value FROM json_each(?)) ORDER BY {BATCH_SQL} IS NOT NULL, id LIMIT 1''',
                                  (self.kind, now(), json.dumps(seen))).fetchone()
            if row is None:
                break
            if row['batch'] and fetch_waiting(self.db):
                break
            seen.append(row['id'])
            if not self.owner_alive(row['id']):
                ran.append(self.run(row['id']))
            yield_worker(self.db)
        return ran


# ---- one call for several jobs (#194): a handler that asks a source about many items at once takes the other jobs' step too ----

def claim_batchmates(db, step, source, *, exclude, limit, accept=lambda item_id: True):
    """Claim up to `limit` other jobs whose NEXT pending step is `step` on `source` (the earlier steps all done or failed), so a handler can
    ask for them in one call. Not running, not cancelled, no live owner. Each claim is the worker's own (see `Pipeline._claim`): a
    `job_owner` row and `state='running'` written in one transaction after re-checking the job, so a concurrent worker finds it owned and
    skips it. A waiting job counts whether or not its retry is due: the caller's own run just proved the budget allows the call. Returns
    the claims for `finish_batchmate` / `release_batchmate`; `accept(item_id)` lets the caller leave a job out."""
    sql = """SELECT j.id, j.item_id FROM main.job j
        JOIN main.job_step s ON s.job_id=j.id AND s.name=? AND s.state NOT IN ('done','failed')
             AND json_extract(s.sources, '$[' || s.source_index || ']')=?
        WHERE j.kind=? AND j.state IN ('queued','waiting_for_budget') AND j.id!=? {only}
          AND NOT EXISTS (SELECT 1 FROM main.job_step p WHERE p.job_id=j.id AND p.position<s.position AND p.state NOT IN ('done','failed'))
        ORDER BY j.id"""
    candidates = db.execute(sql.format(only=''), (step, source, KIND, exclude)).fetchall()
    pipeline, claims = Pipeline(db), []
    try:
        for row in candidates:
            if len(claims) >= limit:
                break
            if not accept(row['item_id']):
                continue
            with transaction(db):
                seen = db.execute('SELECT state, retry_at, attempts FROM main.job WHERE id=?', (row['id'],)).fetchone()
                # the whole eligibility again, in the claim's own transaction: the job may have moved on since the selection
                if (db.execute(sql.format(only='AND j.id=?'), (step, source, KIND, exclude, row['id'])).fetchone() is None
                        or pipeline.owner_alive(row['id'])):
                    continue
                stamp = now()
                _own(db, row['id'], stamp)
                db.execute("UPDATE main.job SET state='running', updated_at=? WHERE id=?", (stamp, row['id']))
            _CLAIMED_JOBS.add(_claim_key(pipeline.path, row['id']))
            claims.append({'job': row['id'], 'item_id': row['item_id'], 'prior': tuple(seen)})
    except BaseException:
        release_batchmates(db, claims)                  # a claim that fails part-way never strands the ones already taken
        raise
    return claims


def _unclaim(db, claim, step=None, **done):
    key = _claim_key(db.execute('PRAGMA database_list').fetchone()['file'], claim['job'])
    with transaction(db):
        if step is not None:                                                          # the step ends done with its own result
            db.execute('''UPDATE main.job_step SET state='done', error=?, error_code=?, retry_at=NULL, count=1, total=1, source=?, updated_at=?
                          WHERE job_id=? AND name=?''', (done.get('message'), done.get('code'), done['source'], now(), claim['job'], step))
            db.execute("UPDATE main.job SET state='queued', retry_at=NULL, updated_at=? WHERE id=?", (now(), claim['job']))   # its next step is the drain's
        else:                                                                         # as before the claim
            state, retry_at, attempts = claim['prior']
            db.execute('UPDATE main.job SET state=?, retry_at=?, attempts=?, updated_at=? WHERE id=?', (state, retry_at, attempts, now(), claim['job']))
        db.execute('DELETE FROM main.job_owner WHERE job_id=?', (claim['job'],))
    _CLAIMED_JOBS.discard(key)


def finish_batchmate(db, claim, step, source, code=None, message=None):
    """The claimed job's `step` ends done (with a finding `code`, as a handler's `StepDone`) and the job goes back to the queue."""
    _unclaim(db, claim, step, source=source, code=code, message=message)


def release_batchmates(db, claims):
    """Release every claim in `claims` (best effort: one that cannot be released does not stop the others; it is raised after)."""
    failure = None
    for claim in claims:
        try:
            release_batchmate(db, claim)
        except BaseException as error:
            failure = failure or error
    if failure is not None:
        raise failure


def release_batchmate(db, claim):
    """The call failed: the job is exactly as it was before the claim."""
    _unclaim(db, claim)


# ---- the local steps: each returns (error code, message) for a finished step, (None, None) when all is well ----

def _item(db, item_id):
    row = db.execute('SELECT id, kind, born_provider, born_key FROM main.item WHERE id=?', (item_id,)).fetchone()
    if row is None:
        raise ValueError(f'item {item_id} is not in the collection')
    return row


def _identity(db, item_id):
    if not items.identified(db, item_id):
        return 'unidentified', 'The item has no number from any provider'
    return None, None


def _inventory(db, item_id):
    row = _item(db, item_id)
    if row['kind'] not in ('set', 'minifigure'):
        return None, None
    if row['born_key'] is None:
        return 'unidentified', 'The item has no number from any provider, so no part list is known'
    lists = ['SELECT 1 FROM main.fetched_inventory WHERE item_id=:i']
    if has_catalogue(db):
        lists.append('SELECT 1 FROM catalogue.inventory WHERE item_id=:i AND retired_at IS NULL')
    if db.execute(' UNION ALL '.join(lists) + ' LIMIT 1', {'i': item_id}).fetchone():
        return None, None
    return 'not_found', 'No part list is known for this item'


def _matching(db, item_id):
    """The item has a confirmed BrickLink number, or the collection records that none is known (`item_provider_status`, design 3.8) and
    the step ends `unidentified`: prices, exports and order matching skip the item."""
    row = _item(db, item_id)
    try:
        items.bricklink_key(db, item_id)
    except items.Unidentified:
        if row['born_key'] is not None:
            evidence = json.dumps({row['born_provider']: row['born_key']}, sort_keys=True)
            db.execute("""INSERT INTO main.item_provider_status(item_id, provider, status, reason, evidence_json, checked_at)
                          VALUES(?, 'bricklink', 'unmatched', 'no_match', ?, ?)
                          ON CONFLICT(item_id, provider, reason) DO UPDATE SET evidence_json=excluded.evidence_json, checked_at=excluded.checked_at""",
                       (item_id, evidence, now()))
        return 'unidentified', 'The item has no BrickLink number, so prices and exports skip it'
    return None, None


LOCAL_STEPS = {'identity': _identity, 'inventory': _inventory, 'matching': _matching}


# ---- module-level seams the app and the drainer use ----

def database_path(path=None):
    # The single place for the path of the collection file: use it rather than resolving BW_DB_PATH again.
    if path is not None:
        return Path(path)
    if os.environ.get('BW_DB_PATH'):
        return Path(os.environ['BW_DB_PATH'])
    from flask import current_app, has_app_context
    if has_app_context():
        configured = current_app.config.get('BRICKWORK_DB_PATH')
        if configured:
            return Path(configured)
    return Path('data/brickwork.db')


BATCH_SQL = "(CASE WHEN json_valid(payload) THEN json_extract(payload, '$.batch') END)"       # only the listing and the count read a malformed payload as no batch; the pipeline still stops on such a row elsewhere


def fetch_waiting(db):
    """A fetch job (store4's kinds: an Add's Rebrickable set or BrickLink part list) may run now: a batch job lets it go first."""
    from ..store4 import jobs as fetch_jobs
    return db.execute(f'''SELECT 1 FROM main.job WHERE kind IN {fetch_jobs.OWN_KINDS} AND {RUNNABLE_SQL} LIMIT 1''', (now(),)).fetchone() is not None


def requeue_for_key(db, source):
    """#139: the pipeline steps that ended waiting for `source`'s key go back in the queue, with their jobs. Inside the caller's open
    write transaction (the key's save); returns how many steps."""
    rows = db.execute("""SELECT s.job_id, s.name FROM main.job_step s JOIN main.job j ON j.id=s.job_id WHERE j.kind=? AND s.state='done'
        AND s.error_code='source_not_configured' AND s.source=?""", (KIND, source)).fetchall()
    stamp = now()
    for job, step in rows:
        db.execute("""UPDATE main.job_step SET state='queued', source_index=0, source=NULL, error=NULL, error_code=NULL, retry_at=NULL,
            count=0, updated_at=? WHERE job_id=? AND name=?""", (stamp, job, step))
        db.execute("UPDATE main.job SET state='queued', error=NULL, error_code=NULL, retry_at=NULL, updated_at=? WHERE id=?", (stamp, job))
    return len(rows)


def new_batch(name):
    """A batch id for one bulk action (#127): its name and a random tail, such as `pictures-3f9a1c2b`."""
    import uuid
    return f'{name}-{uuid.uuid4().hex[:8]}'


def batches(db, limit=20):
    """The newest bulk actions, newest first: each batch's steps, its counts by outcome and its failures (item, reason) for the Jobs row."""
    rows = db.execute(f'''SELECT {BATCH_SQL} batch, min(created_at) created_at, max(updated_at) updated_at, count(*) total,
        count(*) FILTER (WHERE state='done') done, count(*) FILTER (WHERE state='failed' AND error=?) cancelled,
        count(*) FILTER (WHERE state='failed' AND (error IS NULL OR error!=?)) failed,
        count(*) FILTER (WHERE state IN ('queued','running')) open, count(*) FILTER (WHERE state='waiting_for_budget') waiting,
        min(retry_at) FILTER (WHERE state='waiting_for_budget') retry_at, json_extract(min(payload), '$.steps') steps
        FROM main.job WHERE kind=? AND {BATCH_SQL} IS NOT NULL GROUP BY 1 ORDER BY max(id) DESC LIMIT ?''',
                      (CANCELLED, CANCELLED, KIND, limit)).fetchall()
    out = []
    for r in rows:
        failures = [dict(f) for f in db.execute(f'''SELECT j.id, j.item_id, coalesce(j.error, (SELECT s.error FROM main.job_step s WHERE s.job_id=j.id
            AND s.state='failed' LIMIT 1)) error FROM main.job j WHERE j.kind=? AND {BATCH_SQL}=? AND j.state='failed' AND
            (j.error IS NULL OR j.error!=?) ORDER BY j.id LIMIT 50''', (KIND, r['batch'], CANCELLED))]
        out.append({**dict(r), 'steps': json.loads(r['steps'] or '[]'), 'failures': failures,
                    'state': 'running' if r['open'] else 'waiting_for_budget' if r['waiting'] else 'cancelled' if r['cancelled'] else
                             'failed' if r['failed'] else 'done'})
    return out


CANCELLED = 'Cancelled'


def cancelled_last(db, step, key="item_id"):
    """The keys (`key` is an SQL expression over `job`: the item, or a payload field) whose latest `step` was cancelled in Jobs.
    Latest is the step changed last (its `updated_at`; in the same millisecond one not cancelled, then the higher job id): a Retry
    of an older job, or a new job queued by hand, wins over a cancel. A start does not queue these keys again (#1499)."""
    return {r[0] for r in db.execute(f'''SELECT k FROM (SELECT {key} k, s.state, s.error, row_number() OVER (PARTITION BY {key}
        ORDER BY s.updated_at DESC, s.state='failed' AND s.error IS ? ASC, j.id DESC) n FROM main.job j JOIN main.job_step s
        ON s.job_id=j.id AND s.name=? WHERE j.kind=? AND {key} IS NOT NULL) WHERE n=1 AND state='failed' AND error=?''',
                                    (CANCELLED, step, KIND, CANCELLED))}


def cancel_batch(db, batch, *, via='app', actor=None):
    """Stop what is left of a batch: its jobs not started yet, or waiting for budget, end as failed with `Cancelled` and no retry.
    A job running right now finishes. Returns how many were cancelled. One event for the batch."""
    with transaction(db):
        ids = [r[0] for r in db.execute(f'''SELECT id FROM main.job j WHERE kind=? AND {BATCH_SQL}=? AND (state='waiting_for_budget' OR
            (state='queued' AND NOT EXISTS (SELECT 1 FROM main.job_owner o WHERE o.job_id=j.id)))''', (KIND, batch))]
        if not ids:
            return 0
        stamp, listed = now(), json.dumps(ids)
        db.execute(f"UPDATE main.job SET state='failed', error=?, error_code=NULL, retry_at=NULL, updated_at=? WHERE id IN (SELECT value FROM json_each(?))",
                   (CANCELLED, stamp, listed))
        db.execute(f"""UPDATE main.job_step SET state='failed', error=?, error_code=NULL, retry_at=NULL, updated_at=? WHERE job_id IN
            (SELECT value FROM json_each(?)) AND state IN ('queued','waiting_for_budget')""", (CANCELLED, stamp, listed))
        Events(db, via, actor).write('job', ids[0], 'cancelled', new={'batch': batch, 'jobs': len(ids)})
    return len(ids)


def drain(db, limit=100):
    """Run the pipeline jobs that may run now; the results of the jobs this call ran."""
    return Pipeline(db).drain(limit)


def retry(job, step=None, *, path=None, **options):
    with closing(connect(database_path(path))) as db:
        return Pipeline(db, **options).retry(job, step)


def status(job, *, path=None):
    with closing(connect(database_path(path))) as db:
        return Pipeline(db).status(job)


def queue_new_items(db, item_ids):
    """Queue the normal import for items that are new to this store and have no job yet (Add's rule, for imports and sync).
    Custom sets get none."""
    pipeline, queued = Pipeline(db), []
    for item_id in custom_items.without(db, sorted(set(item_ids))):
        if db.execute('SELECT 1 FROM main.job WHERE item_id=? AND kind=? LIMIT 1', (item_id, KIND)).fetchone():
            continue
        queued.append(pipeline.queue_steps(item_id, via='app'))
    return queued
