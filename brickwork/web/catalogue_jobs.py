"""The catalogue jobs of Tools & Admin (design 6.1, 6.2, 6.6; M.10c): Re-download, Rebuild, Reconcile and loading the BrickLink item lists.

One job at a time per data folder, run on a thread of the web process through the same core calls as `python -m brickwork.store4 catalogue ...`
(`cli.download`, `builder.build`, `cli.do_rebuild`, `cli.import_bricklink`, `cli.activate_and_reconcile`). The heavy steps (build, lists,
reconcile) each run in a child process (`store4.build_child`, #2042); this process holds the build lock for them. The job's state is one small JSON
file beside the collection (`catalogue-job.json`), so any worker of the app can show it and a restart cannot leave a running job showing
forever: a state whose process is gone reads as interrupted. The builds hold their own file locks, so a second job from the command line
is refused by the core, not by this file. `setup3d` runs the planned subset of catalogue, LDraw library and 3D model-queue steps."""
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
import fcntl
import json
import logging
import os
from pathlib import Path
import itertools
import threading

from . import models_setup
from ..core import admin, model_convert, model_fetch
from ..store4 import build_child, cli, ldraw, ldraw_library, reconcile_job, status, swap
from ..store4 import jobs as fetch_jobs
from ..store4.connect import connect
from ..store4.errors import Store4Error, public_text

FILE = 'catalogue-job.json'
KINDS = {'first': 'First import', 'redownload': 'Re-download', 'rebuild': 'Rebuild', 'reconcile': 'Reconcile', 'lists': 'Load BrickLink item lists',
         'ldraw': 'Download LDraw parts library', 'setup3d': 'Set up 3D models'}
LDRAW_STEP = 'Downloading the LDraw parts library'        # the last step of First import and Re-download (read() adds it), the only one of kind ldraw
NOT_CLEANED = ('What an earlier catalogue build left could not be cleaned up, so nothing was built. '
               'Check that Brick Work may write to the data folder and that the disk is not full.')
STEPS = {'first': ('Downloading the Rebrickable files', 'Building the catalogue', 'Setting up your collection'),
         'redownload': ('Downloading the Rebrickable files', 'Building the catalogue', 'Reconciling the collection'),
         'rebuild': ('Rebuilding the catalogue from the downloaded files', 'Reconciling the collection'),
         'reconcile': ('Reconciling the collection',),
         'lists': ('Building the catalogue with the lists', 'Reconciling the collection'),
         'ldraw': (LDRAW_STEP,)}
WAKES = ('first', 'redownload', 'rebuild', 'ldraw', 'setup3d')     # kinds after which the drainer has work: the part search, the 3D models
_PARTS = itertools.count()
FETCH = None                                              # tests and frames put a fetch function here; None is the real download
LDRAW_TEXT = None                                         # the LDraw library's fetch_text for tests; None is ldraw_library's own
LDRAW_FILE = None                                         # the LDraw library's fetch_file for tests; None is ldraw_library's own
STEP_RUNNER = None                                        # tests put a runner of the heavy steps here; None is the real child process
logger = logging.getLogger(__name__)


class Busy(Store4Error):
    """A catalogue job is already running."""


def _now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _path(paths):
    return Path(paths.data) / FILE


def _alive(state):
    """The job's process is alive and is the one that started it: its pid, the kernel boot id and the process start ticks recorded with it
    all match (#167: after a container restart the pid can name another process, this one included; `store4.jobs.pid_alive`). A state
    written before schema 4.2 has no identity and is dead where /proc answers; where it cannot (macOS) the pid alone decides."""
    pid = int(state.get('pid') or 0)
    if pid <= 0:
        return False
    return fetch_jobs.pid_alive(pid, state.get('boot_id'), state.get('start_ticks'))


def read(paths):
    """The last job's state, or None. A job marked running whose process is gone is returned as `interrupted`."""
    try:
        state = json.loads(_path(paths).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict) or state.get('kind') not in KINDS:
        return None
    if state.get('state') == 'running' and not _alive(state):
        kind, step = state['kind'], state.get('step') or 0
        swap = {'first': 2, 'redownload': 2, 'rebuild': 1, 'lists': 1}
        tails = {'ldraw': 'Run Download LDraw parts library again.',
                 'setup3d': 'The steps that finished are kept. Run Set up 3D models again to continue.',
                 'rebuild': 'The catalogue that was moved aside is put back unless the new one was finished. Run Rebuild again.'}
        if kind in swap and step >= swap[kind]:
            if step < len(STEPS[kind]):
                if kind == 'rebuild' and state.get('lists_pending'):
                    tail = 'The catalogue is updated, but the BrickLink item lists were not reloaded. Run Load BrickLink item lists.'
                else:
                    tail = 'The catalogue is updated. The reconcile did not finish. Run Reconcile to finish it.'
                    if kind in ('first', 'redownload') and state.get('ldraw_step'):
                        tail += ' Then run Download LDraw parts library to get the parts library.'
            elif kind in ('first', 'redownload') and state.get('ldraw_step'):
                tail = 'The catalogue is updated. Run Download LDraw parts library to get the parts library.'
            else:
                tail = 'The catalogue is updated.'
        else:
            tail = tails.get(kind, 'Nothing was half written: the old catalogue is still in place.')
        state = dict(state, state='interrupted', error=f'Brick Work stopped while this was running. {tail}')
    state['label'] = KINDS[state['kind']]
    if state['kind'] == 'setup3d':
        state['steps'] = list(state.get('plan') or [])
    else:
        # First import and Re-download end with the library step; a state written before it existed (no `ldraw_step`) keeps its own steps
        state['steps'] = list(STEPS[state['kind']]) + ([LDRAW_STEP] if state.get('ldraw_step') else [])
    return state


def _write(paths, state):
    target = _path(paths)
    part = target.with_name(f'{FILE}.{os.getpid()}.{threading.get_ident()}.{next(_PARTS)}.part')      # one name per writer: two never share a file
    part.write_text(json.dumps(state, sort_keys=True), encoding='utf-8')
    os.replace(part, target)


@contextmanager
def _admission(paths):
    """One admission at a time across processes: the check that no job runs and the write of the new state happen under `catalogue-job.lock`
    (flock, so it also holds between threads of one process). The app runs one gunicorn worker today; the lock keeps that true if it changes."""
    lock = open(Path(paths.data) / (FILE.removesuffix('.json') + '.lock'), 'a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield
    finally:
        lock.close()                                          # closing releases the flock


def _running(paths):
    """A job of this data folder runs now."""
    try:
        state = json.loads(_path(paths).read_text(encoding='utf-8'))
        return state.get('state') == 'running' and _alive(state)
    except (OSError, ValueError, AttributeError):
        return False


def start(paths, kind, *, folder=None, background=True, operation_key=None):
    """Start a job. Raises `Busy` while another one runs, `Store4Error` when its inputs are missing. With `background=False` it runs
    here and returns the final state (tests); otherwise it returns the first state at once. `operation_key` (an API write's own) is carried
    by the events the activation and the reconcile write."""
    if kind not in KINDS:
        raise Store4Error(f'unknown catalogue job {kind!r}')
    # Before the checks, which look for the catalogue file. Outside the admission lock: `recover` may sleep, and a second start waiting
    # on that flock would stop the whole gevent worker.
    if not _running(paths):
        try:
            swap.recover(paths.catalogue)
        except OSError:                                       # as at the app's start: the job's own checks decide
            logger.warning('What an unfinished catalogue build left was not cleaned up', exc_info=True)
    with _admission(paths):
        current = read(paths)
        if current and current['state'] == 'running':
            raise Busy(f"{current['label']} is running already; wait for it to finish")
        directory = None
        if kind == 'rebuild' and cli.newest_download(paths) is None:
            raise Store4Error('there is no complete Rebrickable download to rebuild from; run Re-download first')
        if kind == 'first' and paths.catalogue.exists():
            raise Store4Error('there is a catalogue file already; use Re-download on Tools & Admin to update it')
        if kind == 'reconcile' and not paths.catalogue.exists():
            raise Store4Error('there is no catalogue file yet; run Re-download first')
        if kind == 'lists':
            names = [d.name for d in paths.lists.iterdir() if d.is_dir()] if paths.lists.is_dir() else []
            if not names:
                raise Store4Error(f'there is no folder of BrickLink lists under {paths.lists}')
            folder = folder or sorted(names)[-1]
            if folder not in names:                      # a folder name from the list only, never a typed path
                raise Store4Error('choose one of the folders listed')
            if not paths.catalogue.exists():
                raise Store4Error('build the catalogue first: the lists are added to it')
            directory = paths.lists / folder
        plan = None
        if kind == 'setup3d':
            need = models_setup.missing(paths)
            plan = []
            if 'catalogue' in need:
                plan.extend(['Downloading the Rebrickable files', 'Building the catalogue', 'Reconciling the collection'])
            elif paths.collection.exists() and paths.catalogue.exists():
                with closing(connect(paths.collection, paths.catalogue, read_only=True)) as db:
                    if reconcile_job.reconcile_due(db):
                        plan.append('Reconciling the collection')
            if 'library' in need:
                plan.append(LDRAW_STEP)
            plan.append('Queueing the 3D models')
        boot_id, start_ticks = fetch_jobs.owner_identity()
        state = dict(kind=kind, state='running', pid=os.getpid(), boot_id=boot_id, start_ticks=start_ticks, started_at=_now(), finished_at=None, step=0, folder=folder, error=None, result=None)
        if kind in ('first', 'redownload'):
            state['ldraw_step'] = True                       # the library is their last, optional step
        if plan is not None:
            state['plan'] = plan
        _write(paths, state)
    if not background:
        return _run(paths, state, directory, operation_key)
    from flask import current_app, has_app_context
    app = current_app._get_current_object() if has_app_context() else None
    threading.Thread(target=_run, args=(paths, state, directory, operation_key, app), daemon=True, name='catalogue-job').start()
    return read(paths)


def _step(paths, state, index):
    state['step'] = index
    _write(paths, state)


def _run(paths, state, directory, operation_key=None, app=None):
    kind = state['kind']
    try:
        result = {}
        if kind in ('first', 'redownload'):
            got = cli.download(paths, fetch=FETCH or cli.http_fetch, say=lambda *_: None)
            result['download'] = dict(downloaded=got['downloaded'], files=got['files'])
            _step(paths, state, 1)
            admin.ensure_collection(paths.collection)             # a fresh install has no collection file yet; the build seeds its ids from it (design 6.1)
            result['build'] = _build(_build_step(paths, cli.pick_source(paths, None)))
            _step(paths, state, 2)
            result['reconcile'] = _reconcile(paths, operation_key)
            _step(paths, state, len(STEPS[kind]))
            result['ldraw'] = _ldraw_optional(paths)          # last and optional: a failure is named in the result, the job stays done
        elif kind == 'ldraw':
            result['ldraw'] = _ldraw(paths)                   # only the library: no catalogue, no collection, no reconcile
        elif kind == 'rebuild':
            def on_built():
                state['lists_pending'] = cli.newest_lists(paths) is not None
                _step(paths, state, 1)

            def on_lists():
                state['lists_pending'] = False
                _write(paths, state)

            out = cli.do_rebuild(paths, on_built=on_built, on_lists=on_lists, run=_run_step)
            result['build'] = _build(out['build'])
            result['moved_aside'] = Path(out['moved_aside']).name if out.get('moved_aside') else None
            result['reconcile'] = cli.summary(out['reconcile']) if out.get('reconcile') else None
            _step(paths, state, 1)
        elif kind == 'lists':
            app_version = cli.app_version()
            with _locked(paths) as lock:
                out = _run_step('lists', dict(target=paths.catalogue, directory=directory, collection=paths.collection_if_any(),
                                              app_version=app_version, now=None, locked=True), lock=lock)
            result['lists'] = dict(counts={k: v for k, v in out['counts'].items() if isinstance(v, (int, str))}, files=[f['name'] for f in out['files']])
            _step(paths, state, 1)
            result['reconcile'] = _reconcile(paths, operation_key)
        elif kind == 'setup3d':
            result['setup3d'] = _setup3d(paths, state, operation_key)
        else:
            admin.ensure_collection(paths.collection)
            result['reconcile'] = _reconcile(paths, operation_key)
        state.update(state='done', result=result)
    except Exception as exc:                              # shown on the page in words; the details stay in the log
        state.update(state='failed', error=_words(exc, paths))
    state['finished_at'] = _now()
    _write(paths, state)
    if kind in WAKES and app is not None:
        _wake_drainer(app)
    return read(paths)


def _wake_drainer(app):
    """Start the background drainer after a job of `WAKES` (done or failed: jobs or a new catalogue may already be committed); best effort."""
    try:
        from .views import bw_start_worker
        with app.app_context():
            bw_start_worker()
    except Exception as exc:
        logger.warning('The background worker was not started (%s)', type(exc).__name__, exc_info=True)


def _words(exc, paths):
    known = [paths.data, paths.collection, paths.catalogue, paths.downloads, paths.lists, paths.mappings, paths.ldraw]
    return public_text(exc, what='the catalogue job', known=known)


def _ldraw(paths):
    """Download the LDraw parts library (`store4.ldraw_library.download`) with this module's fetch hooks: the release and whether it was fetched."""
    hooks = {name: hook for name, hook in (('fetch_text', LDRAW_TEXT), ('fetch_file', LDRAW_FILE)) if hook is not None}
    got = ldraw_library.download(paths, **hooks)
    return dict(release=got['release'], downloaded=bool(got['downloaded']))


def _ldraw_optional(paths):
    """The library step of First import and Re-download: any failure of it is logged and named in the result; the job still succeeds."""
    try:
        return _ldraw(paths)
    except Exception as exc:
        logger.warning('The LDraw parts library was not downloaded (%s)', type(exc).__name__, exc_info=True)
        return dict(error=_words(exc, paths))


def _build(built):
    counts = built.get('counts') or {}
    return {k: counts[k] for k in ('live_items', 'items', 'colours', 'new_items', 'new_colours', 'retired_items', 'retired_colours',
                                   'retired_inventories', 'adopted', 'sets', 'parts', 'minifigs') if k in counts}


def _run_step(step, request, *, lock=None):
    return (STEP_RUNNER or build_child.run)(step, request, lock=lock)


@contextmanager
def _locked(paths):
    """The build lock, held here for a child. What a child that did not finish left half written goes while the lock is still held.
    What an earlier build left is put right first, and nothing is built when that fails: a build without the old file would seed no ids
    from it."""
    with swap.build_lock(paths.catalogue) as lock:
        try:
            swap.recover_locked(paths.catalogue)
        except OSError:
            logger.warning('What an unfinished catalogue build left was not cleaned up; nothing is built', exc_info=True)
            raise Store4Error(NOT_CLEANED) from None
        try:
            yield lock
        except BaseException:
            swap.remove_new(swap.new_path(paths.catalogue))
            raise


def _build_step(paths, source):
    request = dict(source=source, target=paths.catalogue, collection=paths.collection_if_any(), app_version=cli.app_version(), now=None,
                   mappings_dir=cli.MAPPINGS_DIR, local_dir=paths.local_dir(), locked=True)
    with _locked(paths) as lock:
        return _run_step('build', request, lock=lock)


def _reconcile(paths, operation_key=None):
    done = _run_step('reconcile', dict(data=paths.data, collection=paths.collection, catalogue=paths.catalogue, operation_key=operation_key))
    return done['summary']


def _setup3d_catalogue(paths, state, operation_key, i, plan, out):
    """Download Rebrickable files (forcing mappings if missing today), build, reconcile and check LDraw rows."""
    today = date.today().isoformat()
    try:
        manifest = cli.check_download(paths.downloads / today)
        force = not cli.has_mappings(manifest)
    except cli.DownloadError:
        force = False
    got = cli.download(paths, force=force, fetch=FETCH or cli.http_fetch, say=lambda *_: None)
    out['download'] = dict(downloaded=got['downloaded'], files=got['files'])
    _step(paths, state, i + 1)
    if i + 1 < len(plan) and plan[i + 1] == 'Building the catalogue':
        i += 1
    admin.ensure_collection(paths.collection)
    out['build'] = _build(_build_step(paths, Path(got['directory'])))
    _step(paths, state, i + 1)
    if i + 1 < len(plan) and plan[i + 1] == 'Reconciling the collection':
        i += 1
    out['reconcile'] = _reconcile(paths, operation_key)
    with closing(connect(paths.collection, paths.catalogue)) as db:
        if not ldraw.has_rows(db):
            raise Store4Error(ldraw.last_error(db) or 'the build has no LDraw numbers')
    return i


def _setup3d(paths, state, operation_key):
    """Run the planned `setup3d` steps in order, updating progress after each finished step."""
    plan = state.get('plan') or []
    out = {}
    i = 0
    while i < len(plan):
        label = plan[i]
        if label == 'Downloading the Rebrickable files':
            i = _setup3d_catalogue(paths, state, operation_key, i, plan, out)
        elif label == 'Reconciling the collection':
            out['reconcile'] = _reconcile(paths, operation_key)
        elif label == LDRAW_STEP:
            out['ldraw'] = _ldraw(paths)
        elif label == 'Queueing the 3D models':
            with closing(connect(paths.collection, paths.catalogue)) as db:
                _, jobs = model_fetch.queue_missing(db, via='app')
                converted = model_convert.queue_stale(db, include_cancelled=True)
            out['models'] = dict(queued=len(jobs), converted=converted)
        _step(paths, state, i + 1)
        i += 1
    return out


def result_view(paths, state):
    """What a finished job changed, for the page: the counts of the build, reconcile's changes and what it did not apply, and the copies whose
    part list changed (read now, from the files)."""
    if not state or state.get('state') != 'done':
        return None
    out = dict(state['result'] or {})
    if state.get('kind') != 'ldraw' and paths.collection.exists() and paths.catalogue.exists():     # the library alone changes no copy
        with closing(connect(paths.collection, paths.catalogue, read_only=True)) as db:
            out['copies'], out['copies_total'] = status.changed_copies(db)
    return out
