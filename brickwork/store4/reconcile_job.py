"""The start-up reconcile (design 6.2, M.10c): a catalogue swapped in but not reconciled yet (`catalogue_build.reconciled_at` NULL), found when
the app or its worker starts, becomes one `reconcile` job in the collection's `job` table; the drainer runs it, never a request.

`queue_if_due` is idempotent: while a reconcile job is queued or running, its id is returned instead of a second job. `drain` claims a queued
job (or one whose process died), activates any build the collection has not recorded yet, runs `reconcile`, and settles the job `done` or
`failed` with the reason. Nothing here touches the schema: the job is an ordinary row (source `mapping`, kind `reconcile`, no steps).
`drain` holds the catalogue's build lock, so no rebuild moves the file away under a running reconcile."""
from contextlib import ExitStack, closing
import logging
import os

from . import swap
from .activate import activate, unactivated_builds
from .audit import OPERATION_KEY, Events, transaction
from .connect import connect, has_catalogue
from .errors import BuildBusy, public_text
from .jobs import ACTIVE, _CLAIMED, _drop_owner, _now, _owned_elsewhere, _path, _stamp, _take_owner
from .reconcile import reconcile

KIND, SOURCE = 'reconcile', 'mapping'
logger = logging.getLogger(__name__)
_unlockable = set()             # lock targets whose lock could not be taken and was warned about in this process


def _known_paths(db):
    """The files this connection has open (the collection and the catalogue) and their folders, for the error text."""
    out = []
    for row in db.execute('PRAGMA database_list'):
        if row[2]:
            out += [row[2], os.path.dirname(row[2])]
    return out


def reconcile_due(db):
    """Is a build activated in this collection still waiting for its reconcile, or a catalogue build not yet activated?"""
    if not has_catalogue(db):
        return False
    if db.execute('SELECT 1 FROM main.catalogue_build WHERE reconciled_at IS NULL LIMIT 1').fetchone():
        return True
    return bool(unactivated_builds(db))


def active_job(db):
    """The queued or running reconcile job's id, else None."""
    row = db.execute(f"SELECT id FROM main.job WHERE kind=? AND {ACTIVE} ORDER BY id LIMIT 1", (KIND,)).fetchone()
    return row[0] if row else None


def is_queued(db):
    """Whether a reconcile job waits for its run; one that runs, here or in another process, does not count."""
    return bool(db.execute("SELECT EXISTS(SELECT 1 FROM main.job WHERE kind=? AND state='queued')", (KIND,)).fetchone()[0])


def queue_if_due(db, *, via='app', actor=None, now=None):
    """Queue a reconcile job when one is due and none is open; returns its id (the open one's when it exists), or None when nothing is due."""
    if not reconcile_due(db):
        return None
    with transaction(db, 'queueing the reconcile'):
        found = active_job(db)
        if found:
            return found
        stamp = _stamp(_now(now))
        job = db.execute('''INSERT INTO main.job(source, kind, state, payload, via, actor, created_at, updated_at)
                            VALUES(?, ?, 'queued', NULL, ?, ?, ?, ?)''', (SOURCE, KIND, via, actor, stamp, stamp)).lastrowid
        Events(db, via, actor).write('job', job, 'created', new={'kind': KIND})
        return job


def _claim(db, job_id, stamp):
    """Take a queued job, or a running one whose owner is gone; False when another process has it."""
    with transaction(db, 'claiming the reconcile'):
        job = db.execute('SELECT state FROM main.job WHERE id=?', (job_id,)).fetchone()
        if job is None or job['state'] not in ('queued', 'running') or _owned_elsewhere(db, job_id):
            return False
        _take_owner(db, job_id, stamp)
        db.execute("UPDATE main.job SET state='running', attempts=attempts+1, error=NULL, updated_at=? WHERE id=?", (stamp, job_id))
        _CLAIMED.add((os.getpid(), _path(db), job_id))
        return True


def _files(db):
    """`{schema name: file}` of what this connection has open."""
    return {row[1]: row[2] for row in db.execute('PRAGMA database_list').fetchall()}


def _child_request(db):
    """The `reconcile` step's request for the files this connection has open."""
    files = _files(db)
    return dict(data=os.path.dirname(files['main']), collection=files['main'], catalogue=files['catalogue'],
                operation_key=OPERATION_KEY.get(), via='app')


def _reconcile_files(db, catalogue, run, lock):
    """Activate and reconcile, here or with `run` in a child, which gets `lock` and so holds it until it is gone."""
    if catalogue is None:                                     # no catalogue file is attached: no lock can be named
        if run is None:
            activate(db, via='app')
            reconcile(db, via='app')
        else:
            run('reconcile', _child_request(db))
        return
    # A new connection: the catalogue attached to `db` may be a file that a build has replaced since.
    with closing(connect(_files(db)['main'], catalogue)) as fresh:
        if not reconcile_due(fresh):                          # a build ends with its own reconcile
            return
        if run is None:
            activate(fresh, via='app')
            reconcile(fresh, via='app')
            return
    # `db` has no open transaction or cursor while the child writes (the claim is committed, every read is fetched to its end),
    # so neither waits for the other.
    run('reconcile', _child_request(db), lock=lock)


def drain(db, *, now=None, run=None):
    """Run the queued reconcile jobs; returns `[{id, state, error}]` of the ones this call ran. With `run` (the signature of
    `build_child.run`) the activation and the reconcile happen in a child process, so the web app's worker is not held; without it,
    here. The claim, the job row and its settling stay in this process.

    All of it happens under the catalogue's build lock, so a rebuild cannot move the file away meanwhile; the lock is passed to the
    child and so is held until the child is gone. While someone else holds it, while it cannot be taken (warned about once), or while the
    file is not there, the jobs stay queued. That holds for a `db` without an attached catalogue too, when a rebuild's marker or the
    catalogue file is there now."""
    found = db.execute(f"SELECT id FROM main.job WHERE kind=? AND state IN ('queued','running') ORDER BY id", (KIND,)).fetchall()
    if not found:
        return []
    catalogue = _files(db).get('catalogue') or None
    with ExitStack() as held:
        lock = None
        if catalogue is not None:
            try:                                              # only the taking of the lock: a BuildBusy of the work is a failure
                lock = held.enter_context(swap.build_lock(catalogue, reconcile=True))
            except BuildBusy:
                _unlockable.discard(catalogue)
                return []
            except OSError:                                   # the lock file cannot be opened, for example it belongs to root
                if catalogue not in _unlockable:
                    _unlockable.add(catalogue)
                    logger.warning('The lock of the catalogue build cannot be used, the reconcile waits; check that Brick Work may write '
                                   'to the lock file beside the catalogue', exc_info=True)
                return []
            _unlockable.discard(catalogue)
            if not os.path.exists(catalogue):                 # a stopped rebuild left it aside
                return []
        else:                                                 # the file may have gone away only while `db` was connecting
            beside = os.path.join(os.path.dirname(_files(db)['main']), 'catalogue.db')
            if os.path.exists(swap.marker_path(beside)) or os.path.exists(beside):
                return []                                     # a later pass has the file attached
        return _drain(db, [job_id for (job_id,) in found], catalogue, lock, now, run)


def _drain(db, job_ids, catalogue, lock, now, run):
    """Claim, run and settle each of `job_ids`."""
    ran = []
    for job_id in job_ids:
        stamp = _stamp(_now(now))
        if not _claim(db, job_id, stamp):
            continue
        state, error = 'done', None
        try:
            try:
                _reconcile_files(db, catalogue, run, lock)
            except Exception as exc:                     # the old state is untouched (reconcile is one transaction); the full text is logged only
                state, error = 'failed', public_text(exc, what='the reconcile job', known=_known_paths(db))
            with transaction(db, 'settling the reconcile'):
                db.execute('UPDATE main.job SET state=?, error=?, updated_at=? WHERE id=?', (state, error, _stamp(_now(now)), job_id))
                _drop_owner(db, job_id)
        finally:
            _CLAIMED.discard((os.getpid(), _path(db), job_id))
        ran.append(dict(id=job_id, state=state, error=error))
    return ran
