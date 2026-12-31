"""The copy of the collection that is made before an in-place upgrade (#2043): the net below the user's own backup.

This runs before a user's only database is changed, and it deletes files. When in doubt it keeps the file."""
from contextlib import closing, contextmanager, suppress
from datetime import datetime, timezone
import fcntl
import filecmp
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import time

from . import backup_file, swap
from .connect import UPGRADES, _probe_version, _uri

_log = logging.getLogger(__name__)


def _free(folder):
    return shutil.disk_usage(folder).free


def _reader(path):
    return sqlite3.connect(_uri(path, 'ro'), uri=True, isolation_level=None)


def _needs(path, needed=None):
    """'N bytes' for a warning, or 'some bytes' when the collection cannot be read."""
    if needed is None:
        try:
            with closing(_reader(path)) as source:
                needed = backup_file.needed(source, path)
        except (sqlite3.Error, OSError):
            return 'some bytes'
    return f'{needed} bytes'


def _line(error):
    return ' '.join(str(error).split())


@contextmanager
def lock(path):
    """Hold `<database>.upgrade.lock`, so that processes which start together make one copy. Yields False where no lock can be had.

    A file lock and not a SQLite write lock: a process that waits for a SQLite lock fails after 5 seconds, and the copy of a large file
    takes longer. There is no time limit, because a killed holder frees the lock. The lock file is never deleted: that would be a race."""
    path = Path(path).resolve()
    file = None
    try:
        held = False
        try:
            file = open(path.with_name(path.name + '.upgrade.lock'), 'a')
            waiting = False
            while not held:
                try:
                    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    held = True
                except BlockingIOError:
                    if not waiting:
                        _log.info('Waiting for another process that upgrades %s', path)
                        waiting = True
                    time.sleep(0.1)                             # no blocking flock: the app runs under gevent
        except OSError as error:
            _log.warning('No copy of %s can be made before the upgrade, because its lock file cannot be used (%s). A copy needs %s free '
                         'in %s. The upgrade goes on without it', path, _line(error), _needs(path), path.parent)
        yield held                                              # outside the except: an error of the upgrade is never caught here
    finally:
        if file is not None:
            file.close()


def _copies(path):
    """The finished copies of this database as (time, version, file). The whole name must match, and links and folders do not count."""
    pattern = re.compile(re.escape(path.name) + r'\.before-upgrade-(\d+\.\d+)-(\d{8}T\d{12}Z)', re.ASCII)
    with os.scandir(path.parent) as entries:
        return [(found[2], found[1], path.parent / entry.name) for entry in entries
                if (found := pattern.fullmatch(entry.name)) and entry.is_file(follow_symlinks=False)]


def _remove_regular(part):
    """Remove an unfinished copy and its side files, regular files only: a link or a folder with such a name is not ours."""
    for suffix in ('', '-journal', '-wal', '-shm'):
        file = part.with_name(part.name + suffix)
        with suppress(OSError):
            if stat.S_ISREG(os.lstat(file).st_mode):
                os.unlink(file)


def _copy_mode(path, part):
    """Give the copy the mode of the database, never a wider one. It stays 0600 where that cannot be done."""
    with suppress(OSError):
        database = os.stat(path)
        mode = database.st_mode & 0o777
        if os.stat(part).st_gid != database.st_gid:
            try:
                os.chown(part, -1, database.st_gid)
            except OSError:
                mode &= ~0o070                                  # the group bits would open the copy to another group
        os.chmod(part, mode)


def _made(version, file):
    # A warning, not info: the command line has no logging set-up and shows warnings only.
    _log.warning('The collection as it was at version %s is copied to %s. You can delete this copy when you have checked the upgraded '
                 'collection', version, file)
    return file


def make(path):
    """Copy the collection beside itself and return the copy, or None after a warning. Call it only with `lock` held.

    An unchanged collection is not copied twice: when a finished copy of the same version has the same bytes, that one is returned."""
    path = Path(path).resolve()
    part = path.with_name(path.name + '.before-upgrade.part')       # one fixed name: a killed start leaves at most one unfinished file
    needed = None
    try:
        _remove_regular(part)                                       # before the free space is measured
        # The live database is never opened with Python's own open(): closing that file would drop SQLite's locks in this process.
        with closing(_reader(path)) as source:
            source.execute('BEGIN')                                 # one snapshot, so the backup never waits for another writer
            version = _probe_version(source)
            if version not in UPGRADES:                             # upgraded just now without the lock: not a copy to keep others for
                raise backup_file.CopyFailed(f'schema version {version} is not one to upgrade from')
            needed = backup_file.needed(source, path)
            free = _free(path.parent)
            if free < needed:
                raise backup_file.CopyFailed(f'only {free} bytes are free')
            backup_file.fill(source, part)
        with closing(_reader(part)) as copy:
            if _probe_version(copy) != version:
                raise backup_file.CopyFailed(f'the copy does not hold schema version {version}')
        filecmp.clear_cache()                                       # the part has the same name every time
        for _, old_version, old in sorted(_copies(path), reverse=True):
            if old_version != version:
                continue
            try:
                same = filecmp.cmp(part, old, shallow=False)
            except OSError:
                continue
            if same:
                _remove_regular(part)
                with suppress(OSError):                             # the database may have been made narrower since that copy
                    if os.stat(old).st_mode & ~os.stat(path).st_mode & 0o777:
                        _copy_mode(path, old)
                return _made(version, old)
        _copy_mode(path, part)                                      # before the final name exists
        final = path.with_name(f'{path.name}.before-upgrade-{version}-{datetime.now(timezone.utc).strftime(backup_file.STAMP)}')
        swap.fsync(part)
        if os.path.lexists(final):
            raise backup_file.CopyFailed(f'{final} exists already')
        os.rename(part, final)
    except (sqlite3.Error, OSError, backup_file.CopyFailed) as error:
        _remove_regular(part)
        _log.warning('No copy of %s was made before the upgrade: %s. A copy needs %s free in %s. The upgrade goes on without it',
                     path, _line(error), _needs(path, needed), path.parent)
        return None
    except BaseException:
        _remove_regular(part)
        raise
    with suppress(OSError):                                         # the copy is published: this does not make it a failed one
        swap.fsync(path.parent, directory=True)
    return _made(version, final)


def clean_up(path, keep):
    """After a successful upgrade, with `lock` held: remove every finished copy of this database but `keep`, the one this start made or
    confirmed. The times in the names are not trusted, because a computer may start with a wrong clock."""
    if keep is None:
        return
    path = Path(path).resolve()
    try:
        found = [file for _, _, file in _copies(path)]
    except OSError as error:
        _log.warning('Older copies of %s were not removed: %s', path, _line(error))
        return
    if keep not in found:
        return
    for file in found:
        if file != keep:
            try:
                os.unlink(file)
            except OSError as error:
                _log.warning('The older copy %s was not removed: %s', file, _line(error))
