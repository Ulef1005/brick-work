"""The start-up reconcile (design 6.2, M.10c): a catalogue swapped in but not reconciled yet (`catalogue_build.reconciled_at` NULL), found when
the app or its worker starts, becomes one `reconcile` job in the collection's `job` table; the drainer runs it, never a request.

`queue_if_due` is idempotent: while a reconcile job is queued or running, its id is returned instead of a second job. `drain` claims a queued
job (or one whose process died), activates any build the collection has not recorded yet, runs `reconcile`, and settles the job `done` or
`failed` with the reason. Nothing here touches the schema: the job is an ordinary row (source `mapping`, kind `reconcile`, no steps)."""
import os

from .activate import activate, unactivated_builds
from .audit import OPERATION_KEY, Events, transaction
from .connect import has_catalogue
from .errors import public_text
from .jobs import ACTIVE, _CLAIMED, _drop_owner, _now, _owned_elsewhere, _path, _stamp, _take_owner
from .reconcile import reconcile

KIND, SOURCE = 'reconcile', 'mapping'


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


def _child_request(db):
    """The `reconcile` step's request for the files this connection has open."""
    files = {row[1]: row[2] for row in db.execute('PRAGMA database_list').fetchall()}
    return dict(data=os.path.dirname(files['main']), collection=files['main'], catalogue=files['catalogue'],
                operation_key=OPERATION_KEY.get(), via='app')


def drain(db, *, now=None, run=None):
    """Run the queued reconcile jobs; returns `[{id, state, error}]` of the ones this call ran. With `run` (the signature of
    `build_child.run`) the activation and the reconcile happen in a child process, so the web app's worker is not held; without it,
    here. The claim, the job row and its settling stay in this process."""
    ran = []
    for (job_id,) in db.execute(f"SELECT id FROM main.job WHERE kind=? AND state IN ('queued','running') ORDER BY id", (KIND,)).fetchall():
        stamp = _stamp(_now(now))
        if not _claim(db, job_id, stamp):
            continue
        state, error = 'done', None
        try:
            try:
                if run is None:
                    activate(db, via='app')
                    reconcile(db, via='app')
                else:
                    # `db` has no open transaction or cursor while the child writes (the claim is committed, every read is fetched
                    # to its end), so neither waits for the other.
                    run('reconcile', _child_request(db))
            except Exception as exc:                      # the old state is untouched (reconcile is one transaction); the full text is logged only
                state, error = 'failed', public_text(exc, what='the reconcile job', known=_known_paths(db))
            with transaction(db, 'settling the reconcile'):
                db.execute('UPDATE main.job SET state=?, error=?, updated_at=? WHERE id=?', (state, error, _stamp(_now(now)), job_id))
                _drop_owner(db, job_id)
        finally:
            _CLAIMED.discard((os.getpid(), _path(db), job_id))
        ran.append(dict(id=job_id, state=state, error=error))
    return ran
