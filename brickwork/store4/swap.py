"""What every catalogue file rebuild shares (design 6.2, 6.6): the build lock, the checks of the new file, and the swap that
publishes it. The Rebrickable build and the BrickLink list import both write `<target>.new` under the lock and publish it here.
A rebuild moves the old file aside first; `<target>.rebuilding` names it, so `recover` can put it back after any end of the process."""
from contextlib import closing, contextmanager
import fcntl
import json
import logging
import os
from pathlib import Path
import sqlite3
import threading
import time
import uuid

from .connect import _uri
from .errors import BuildBusy, CatalogueMismatch

ASIDE = '.damaged-'                                           # `<target>.damaged-<stamp>`: a file a rebuild moved aside
MARKER = '.rebuilding'                                        # `<target>.rebuilding`: a rebuild has moved the file and not finished
logger = logging.getLogger(__name__)
_reconciling = set()                                          # resolved targets whose lock the queued reconcile of this process holds
_guard = threading.Lock()                                     # the flock and `_reconciling` change together; never held while sleeping


@contextmanager
def build_lock(target, *, reconcile=False, patient=True):
    """Hold `<target>.lock` for the whole build; a second builder is refused without touching anything.
    Yields the open lock file, whose descriptor a child process may inherit to hold the lock too.
    `reconcile` marks the holder as this process's queued reconcile. A `patient` builder of this process waits for that one,
    so a long download is not lost to it; the reconcile child has its own time limit."""
    target = Path(target)
    held = str(target.resolve())
    lock = open(target.with_name(target.name + '.lock'), 'a')
    try:
        while True:
            with _guard:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    if reconcile or not patient or held not in _reconciling:
                        raise BuildBusy(f'another catalogue build is running on {target}; nothing was touched') from None
                else:
                    if reconcile:
                        _reconciling.add(held)
                    break
            time.sleep(0.1)                                   # cooperative under gevent, a waiting flock is not
    except BaseException:
        lock.close()
        raise
    try:
        yield lock
    finally:
        with _guard:
            lock.close()                                      # closing releases the flock unless a child still has the descriptor
            if reconcile:
                _reconciling.discard(held)


def new_path(target):
    target = Path(target)
    return target.with_name(target.name + '.new')


def remove_new(new):
    for p in (new, new.with_name(new.name + '-journal')):
        p.unlink(missing_ok=True)


def fsync(path, directory=False):
    fd = os.open(path, os.O_RDONLY | (os.O_DIRECTORY if directory else 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def marker_path(target):
    target = Path(target)
    return target.with_name(target.name + MARKER)


def _marker_part(target):
    marker = marker_path(target)
    return marker.with_name(marker.name + '.part')


def mark_rebuilding(target, aside):
    """Durably record, before the move, which file the old catalogue is about to become. The caller holds the build lock."""
    marker = marker_path(target)
    part = _marker_part(target)
    part.write_text(json.dumps(dict(aside=Path(aside).name)), encoding='utf-8')
    fsync(part)
    os.replace(part, marker)
    fsync(marker.parent, directory=True)


def unmark(target):
    marker = marker_path(target)
    if marker.exists():
        marker.unlink()
        fsync(marker.parent, directory=True)


def put_back(aside, target):
    os.replace(aside, target)
    fsync(Path(target).parent, directory=True)


def _marked_aside(target):
    """The file the marker names, or None: only a plain name of a moved-aside file in the same folder is accepted.
    An `OSError` passes: a marker that cannot be read now may still name the old catalogue, so it must stay."""
    try:
        name = json.loads(marker_path(target).read_text(encoding='utf-8'))['aside']
        if Path(name).name != name or not name.startswith(target.name + ASIDE):
            raise ValueError(f'not a moved-aside file: {name!r}')
    except (ValueError, KeyError, TypeError) as exc:
        logger.warning('%s cannot be used and is removed; no catalogue file is changed (%s)', marker_path(target), exc)
        return None
    return target.with_name(name)


def recover_locked(target):
    """Clean up after a rebuild or build that did not finish. The caller holds the build lock, so nothing of it is still running."""
    target = Path(target)
    if marker_path(target).exists():
        aside = _marked_aside(target)
        if aside is not None and not target.exists() and aside.is_file():
            put_back(aside, target)
            logger.warning('The rebuild did not finish: %s is back in place', target.name)
        unmark(target)
    _marker_part(target).unlink(missing_ok=True)              # a marker that was never finished: nothing was moved yet
    remove_new(new_path(target))


def recover(target, wait=5):
    """`recover_locked` under the build lock, only when something was left behind (else no file is touched or made). The lock is
    waited for up to `wait` seconds: the child of a killed app is about to end."""
    target = Path(target)
    if not any(p.exists() for p in (marker_path(target), _marker_part(target), new_path(target))):
        return
    deadline = time.monotonic() + wait
    while True:
        try:
            with build_lock(target, patient=False):           # `wait` stays the limit
                recover_locked(target)
            return
        except BuildBusy:
            if time.monotonic() >= deadline:
                logger.warning('%s is being built; what an earlier build left is looked at later', target.name)
                return
            time.sleep(0.1)


def recover_now(target):
    """One look, without waiting, for a rebuild that stopped; True while its marker is still there. The build lock keeps this from
    running during a build of this app or of another process. Without a marker nothing is touched and no lock file is made."""
    target = Path(target)
    if not marker_path(target).exists():
        return False
    try:
        with build_lock(target, patient=False):
            recover_locked(target)
    except BuildBusy:
        pass
    return marker_path(target).exists()


def publish(new, target, *, keep_previous):
    """fsync the finished `new`, keep the replaced target as `<target>.prev` (a hard link, so the target stays in place until
    the one rename that publishes the new file) and rename `new` over it. Returns the .prev path or None."""
    new, target = Path(new), Path(target)
    prev = target.with_name(target.name + '.prev')
    fsync(new)
    if keep_previous:
        link = target.with_name(f'{target.name}.prev.{uuid.uuid4().hex}')
        os.link(target, link)
        os.replace(link, prev)
    os.replace(new, target)
    fsync(target.parent, directory=True)
    return prev if keep_previous else None


def check_new(db):
    """Foreign keys, integrity and journal mode of the finished new file (an open connection with no transaction)."""
    db.execute('PRAGMA foreign_keys=ON')
    found = db.execute('PRAGMA foreign_key_check').fetchall()
    if found:
        raise CatalogueMismatch(f'the new catalogue breaks foreign keys: {[tuple(r) for r in found[:5]]} ({len(found)} in all)')
    verdict = db.execute('PRAGMA integrity_check').fetchall()
    if [tuple(r) for r in verdict] != [('ok',)]:
        raise CatalogueMismatch(f'the new catalogue fails its integrity check: {[tuple(r) for r in verdict[:5]]}')
    if db.execute('PRAGMA journal_mode=DELETE').fetchone()[0] != 'delete':
        raise CatalogueMismatch('the new catalogue could not be set to journal_mode=DELETE')


def recheck_merged(new, collection):
    """Refuse to publish when the collection merged away an id that the new file has live: a merge committed while the build
    ran (the build lock keeps out other builders only). Invariant 4: no catalogue row ever names a merged id."""
    with closing(sqlite3.connect(_uri(collection, 'ro'), uri=True)) as db:
        merged = [r[0] for r in db.execute('SELECT id FROM item WHERE merged_into IS NOT NULL')]
    if not merged:
        return
    with closing(sqlite3.connect(_uri(new, 'ro'), uri=True)) as db:
        db.execute('CREATE TEMP TABLE merged(id INTEGER PRIMARY KEY)')
        db.executemany('INSERT INTO temp.merged VALUES(?)', [(i,) for i in merged])
        live = [r[0] for r in db.execute('SELECT id FROM main.item WHERE retired_at IS NULL AND id IN (SELECT id FROM temp.merged) ORDER BY id')]
    if live:
        raise CatalogueMismatch(f'items {live[:5]} were merged in the collection while the catalogue was being built; run the build again')
