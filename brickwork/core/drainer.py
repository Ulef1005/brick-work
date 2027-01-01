"""The embedded job drainer loop, shared by the web app and the API."""
from contextlib import closing
import logging
import os
from pathlib import Path
import sqlite3
import threading
import time

from datetime import datetime, timezone

from ..store4 import build_child, jobs, reconcile_job, reconciling, swap
from . import (add, errors, model_convert, models3d, move_files, part_prepare, part_search, pictures, pipeline, source_ops, instructions,
               instruction_scan, instruction_thumbnails)
from .admin import begin_operation, end_operation, sweep_instruction_parts
from .connect import NoCatalogue, catalogue_path, connect
from .media import media_root
from .read_only import read_only
from .sources.base import audit_origin
from .sync import run_job

logger = logging.getLogger(__name__)
BUSY_TRIES = 1800               # the headless worker's, at least half an hour of a busy database or a waiting reconcile: its run must end
AWAY_WAIT = 5                                       # seconds to the next look while a rebuild has the catalogue moved aside

# Two runners share the `job` table and each ignores the other's kinds: `store4.jobs` runs the two fetch kinds, `core.pipeline` the
# app's own `item` jobs (M.8c). Both are looked at here: one poll, one stop.
PENDING_SQL = (f"SELECT state, retry_at FROM job WHERE (kind IN {jobs.OWN_KINDS} OR kind IN ('{pipeline.KIND}', '{reconcile_job.KIND}', '{instructions.DOWNLOAD_KIND}', '{instruction_thumbnails.KIND}', '{instruction_scan.KIND}', '{run_job.KIND}')) "
               f"AND {jobs.ACTIVE}")


_POSTPONED = set()              # database paths whose start left the file work to a drain


def _resolved(path):
    return str(Path(path).resolve())


def _take_postponed(path):
    """Was the file work of this database postponed; true once only, also for two threads."""
    try:
        _POSTPONED.remove(_resolved(path))
    except KeyError:
        return False
    return True


def _rebuild_left(path):
    """Is a rebuild's marker beside the catalogue; never on a read-only instance, which puts nothing right."""
    return not read_only() and swap.marker_path(catalogue_path(path)).exists()


def poll_delay(db):
    """None when nothing is queued, running, waiting or due for a retry; else seconds to the next look (at most 60)."""
    rows = db.execute(PENDING_SQL).fetchall()
    if not rows:
        return None   # not jobs.has_leftovers: a copy offered the switch stays pending on a done job until the user answers
    if any(r['state'] in ('queued', 'running') for r in rows):
        return 1
    now = datetime.now(timezone.utc)
    waits = []
    for r in rows:
        if r['retry_at']:
            due = datetime.strptime(r['retry_at'], '%Y-%m-%dT%H:%M:%S.%fZ').replace(tzinfo=timezone.utc)
            waits.append(max(0, (due - now).total_seconds()))
    return min(60, min(waits)) if waits else 60


def pending(db):
    """Is there work for the drainer at start-up: an active job, or copies still pending on a finished one (`jobs.has_leftovers`;
    the process stopped before settling them). One drain settles what can be settled, then `poll_delay` lets the worker stop.
    A due look for files missing after a move is work too, and so is file work the start postponed, and a rebuild's marker."""
    path = db.execute('PRAGMA database_list').fetchone()[2]
    return (db.execute(PENDING_SQL + ' LIMIT 1').fetchone() is not None or jobs.has_leftovers(db) or add.has_unsettled_fetches(db)
            or move_files.due(db) or _resolved(path) in _POSTPONED or _rebuild_left(path))


def queue_file_work(db):
    """Queue what follows from the collection's files. It waits only while the look for missing files after a move is due, as that look
    decides first what is fetched again. A look that cannot run or gave up must not hold ordinary work back, so the functions called
    here leave out missing files themselves."""
    try:
        instruction_thumbnails.queue_missing(db)
    except Exception:
        logger.warning('Could not queue instruction thumbnails', exc_info=True)
    try:
        models3d.queue_due(db)
    except Exception:
        logger.warning('Could not queue due 3D model lookups at start-up', exc_info=True)
    try:
        model_convert.queue_stale(db)                              # the caller asks `pending` afterwards, which sees these jobs
    except Exception:
        logger.warning('Could not queue 3D model conversions at start-up', exc_info=True)


def queue_startup_work(path):
    """At start (the embedded drainer's and `brickwork worker`'s): a catalogue swapped in but not reconciled yet becomes one reconcile job
    (design 6.2), run by the drain like any other. Returns the reconcile job id, or None when no reconcile is due."""
    move_files.forget(path)
    with closing(connect(path, require_catalogue=False)) as db:          # no catalogue file: nothing to reconcile, and the first-run page must still load
        if move_files.due(db):
            _POSTPONED.add(_resolved(path))             # kept, as another process may finish the look before our drain
        else:
            _POSTPONED.discard(_resolved(path))
            queue_file_work(db)
        requeue_configured_keys(db)
        try:
            sweep_instruction_parts(media_root(db))
        except Exception:
            logger.warning('Could not sweep stale instruction .part files at start-up', exc_info=True)
        return reconcile_job.queue_if_due(db, via='app')


def requeue_configured_keys(db):
    """#139: a key set in the environment takes effect at a start: the steps that waited for one of the configured sources run again."""
    from . import keys
    from .transaction import transaction
    try:
        with transaction(db):
            for source in keys.ENV:
                if keys.state(db, source)['configured']:
                    pipeline.requeue_for_key(db, source)
    except (sqlite3.Error, ValueError):
        pass                                                            # a collection without its tables yet: nothing waits


def drain_once(path, *, prepare=True, run=None):
    """One pass of both runners. The fetch jobs go first: a BrickLink or Rebrickable list a pipeline job looks for may have landed.
    Then the copies a finished Fetch from Rebrickable asked for are made (`add.settle_fetches`); their pipeline job runs on the next pass.
    Then, with the collection closed so that no lock is held, a due part search index is built and, when no job can run now, one common
    part's 3D shape is prepared."""
    with closing(connect(path)) as db:
        postponed = _take_postponed(path)
        looking = move_files.due(db)
        if looking:                                                 # first: the runners then serve what it queued
            move_files.look(db)                                     # one that gave up is tried again at the next start only
        if looking or postponed:
            queue_file_work(db)
        fetched = jobs.drain(db)
        # #217: a copy that switched to its BrickLink list by itself has new lines; queue the pictures they lack
        switched = [s['copy_id'] for r in fetched for s in r.get('settled') or () if s.get('outcome') == 'switched']
        ran = fetched + pipeline.drain(db) + instructions.Downloads(db).drain() + instruction_scan.Scans(db).drain() + instruction_thumbnails.Thumbnails(db).drain() + run_job.drain(db)    # a sync run takes minutes: after the quick runners
        reconcile_job.drain(db, run=run)
        add.settle_fetches(db)
        pictures.queue_for_copies(db, switched)
        delay = poll_delay(db)
    try:
        part_search.refresh_if_due(path)
    except Exception:
        logger.warning('Could not refresh the part search', exc_info=True)
    if prepare and (delay is None or delay > 1):
        try:
            part_prepare.step(path)
        except Exception:
            logger.warning('Could not prepare a 3D part shape', exc_info=True)
    return ran


def loop(path, sleep, *, stop=None, prepare=True, busy_tries=None, run=None):
    """Drain due jobs, then sleep until the next deadline (including a busy part search build or part shape preparation); return when nothing
    is pending and nothing is left to prepare. It waits while a reconcile child writes the collection, and tries a busy database again,
    at most `busy_tries` times in a row when that is given. `run` runs a queued reconcile in a child (`reconcile_job.drain`).

    A rebuild that stopped is put right when its build lock is free (`swap.recover_now`). While a rebuild has the catalogue moved
    aside, that counts as a busy try. Without `busy_tries` the loop does not end while the rebuild's marker is there.

    With `busy_tries`, a pass that ran nothing and left a reconcile job queued is a busy try too; at the limit the loop returns and the job
    stays queued. A reconcile that runs in another process is waited for without a limit."""
    with audit_origin('app'):
        begin_operation()
        try:
            busy = 0
            logged = False
            while stop is None or not stop.is_set():
                if reconciling.reconciling():
                    sleep(1)
                    continue
                left, again = False, AWAY_WAIT
                if _rebuild_left(path):
                    try:
                        left = swap.recover_now(catalogue_path(path))
                    except OSError:
                        left, again = True, 60
                        if not logged:
                            logger.warning('What an unfinished catalogue build left was not cleaned up', exc_info=True)
                            logged = True
                try:
                    ran = drain_once(path, prepare=prepare, run=run)
                    with closing(connect(path)) as db:
                        # before poll_delay: a job queued in between must not meet a delay of None
                        waiting = busy_tries is not None and not ran and reconcile_job.is_queued(db)
                        delay = poll_delay(db)
                except NoCatalogue:
                    if not (left or _rebuild_left(path)) or (busy_tries is not None and busy >= busy_tries):
                        raise
                    if not busy:
                        logger.info('A rebuild has the catalogue moved aside; the background jobs are tried again')
                    busy += 1
                    sleep(again if busy_tries is None else AWAY_WAIT)
                    continue
                except sqlite3.OperationalError as exc:
                    if not errors.is_busy(exc) or (busy_tries is not None and busy >= busy_tries):
                        raise
                    if not busy:
                        logger.info('The database is busy; the background jobs are tried again')
                    busy += 1
                    sleep(1)
                    continue
                if not waiting:
                    busy = 0
                elif busy < busy_tries:
                    busy += 1
                else:
                    logger.warning('The reconcile still waits for a catalogue build and stays queued')
                    return
                for wait in (part_search.wait(path), part_prepare.wait(path) if prepare else None):
                    if wait is not None:
                        wait = max(1, wait)
                        delay = wait if delay is None else min(delay, wait)
                if left and busy_tries is None:
                    delay = again if delay is None else min(delay, again)
                if delay is None:
                    return
                sleep(delay)
        finally:
            end_operation()


def spawn(target):
    """Seam for the embedded drainer's thread; tests replace it."""
    threading.Thread(target=target, name='brickwork-drainer', daemon=True).start()


def sleep(seconds):
    """Looked up at call time, so gevent's patching applies and tests can replace it."""
    time.sleep(seconds)


def enabled():
    """BW_EMBEDDED_WORKER=0 leaves draining to `brickwork worker` on headless installs."""
    return os.environ.get('BW_EMBEDDED_WORKER', '1').lower() not in ('0', 'false', 'no', 'off')


LOCK = threading.Lock()


def start(app, path, fallback=None):
    """One drainer per app; a daemon thread is the standalone default.

    The active flag is set and cleared under a lock (#68), and the drainer checks for due work once more
    before it clears the flag, so a job queued while it was stopping is not left waiting.
    """
    if not enabled():
        return False
    source_ops.register_handlers()                  # the pipeline runs the source steps only where a worker runs (a test's pipeline skips them)
    with LOCK:
        if app.extensions.get('bw_import_worker_active'):
            return True
        app.extensions['bw_import_worker_active'] = True
    launch = fallback or spawn

    def pending_work():
        if _rebuild_left(path):                     # first: without the catalogue the `connect` below would fail
            return True
        try:
            with closing(connect(path)) as db:
                queued = poll_delay(db) is not None or move_files.due(db) or _resolved(path) in _POSTPONED
            # a catalogue job may have ended while this drainer was stopping
            return queued or part_search.due(path) or part_prepare.due(path)
        except NoCatalogue:
            if _rebuild_left(path):                 # a rebuild moved the catalogue aside after the check above
                return True
            raise

    def run():
        try:
            with app.app_context():
                while True:
                    loop(path, sleep, run=build_child.run)          # in the web app a queued reconcile must not hold the worker
                    with LOCK:
                        if not pending_work():
                            app.extensions['bw_import_worker_active'] = False
                            return
        except BaseException:
            with LOCK:
                app.extensions['bw_import_worker_active'] = False
            raise
    try:
        launch(run)
    except Exception:
        with LOCK:
            app.extensions['bw_import_worker_active'] = False
        raise
    return True


def worker(*, path, stop=None, poll_seconds=None):
    """`brickwork worker`: drain the queue in this process until nothing is pending (the headless counterpart of the embedded drainer).
    It prepares no 3D shapes of common parts, so a run that is waited for ends with its queue."""
    source_ops.register_handlers()
    queue_startup_work(path)
    loop(path, sleep, stop=stop, prepare=False, busy_tries=BUSY_TRIES)      # a run that is waited for must end
