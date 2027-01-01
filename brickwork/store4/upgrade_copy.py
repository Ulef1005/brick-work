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
from .connect import SCHEMA_VERSION, UPGRADES, _probe_version, _uri

_log = logging.getLogger(__name__)
MAX_LOCK_FILE = 1 << 20                                 # bytes; a record has about 100, so only foreign text gets there
WAIT_WARNING = 10                                       # seconds of waiting for the lock before a warning says why the start takes so long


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
    """Hold `<database>.upgrade.lock`, so that processes which start together make one copy. Yields the open lock file, or None where no
    lock can be had.

    A file lock and not a SQLite write lock: a process that waits for a SQLite lock fails after 5 seconds, and the copy of a large file
    takes longer. There is no time limit, because a killed holder frees the lock. The lock file is never deleted: that would be a race."""
    path = Path(path).resolve()
    name = path.with_name(path.name + '.upgrade.lock')
    file = None
    try:
        held = None
        try:
            file = _open_lock(name)
            since, warned = None, False
            while held is None:
                try:
                    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    held = file
                except BlockingIOError:
                    if since is None:
                        _log.info('Waiting for another process that upgrades %s', path)
                        since = time.monotonic()
                    elif not warned and time.monotonic() - since >= WAIT_WARNING:
                        _log.warning('Still waiting for the lock file %s, because another process is upgrading the collection', name)
                        warned = True
                    time.sleep(0.1)                             # no blocking flock: the app runs under gevent
        except OSError as error:
            _log.warning('No copy of %s can be made before the upgrade, because its lock file cannot be used (%s). A copy needs %s free '
                         'in %s. The upgrade goes on without it', path, _line(error), _needs(path), path.parent)
        yield held                                              # outside the except: an error of the upgrade is never caught here
    finally:
        if file is not None:
            with suppress(OSError):
                file.close()


def _open_lock(name):
    """Open the lock file for reading and writing. We write into it, so it must never be a link to something of the user's."""
    descriptor = os.open(name, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o666)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError(f'{name} is not a plain file with one name')
        return os.fdopen(descriptor, 'a+b')
    except BaseException:
        with suppress(OSError):
            os.close(descriptor)
        raise


def _name(path):
    """The pattern of the name of a finished copy of this database: the version, then the time."""
    return re.escape(path.name) + r'\.before-upgrade-(\d+\.\d+)-(\d{8}T\d{12}Z)'


def _copies(path):
    """The finished copies of this database as (time, version, file). The whole name must match. Links, folders, files with more than one
    hard link and the database itself do not count, so none of them is ever used again, recorded or deleted."""
    pattern = re.compile(_name(path), re.ASCII)
    database = os.stat(path)
    copies = []
    with os.scandir(path.parent) as entries:
        for entry in entries:
            if not (found := pattern.fullmatch(entry.name)):
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and (info.st_dev, info.st_ino) != (database.st_dev, database.st_ino):
                copies.append((found[2], found[1], path.parent / entry.name))
    return copies


def _number(version):
    """'4.10' as (4, 10): as text it would sort before '4.9'."""
    return tuple(map(int, version.split('.')))


def _recorded(file, path):
    """What the lock file says about an unfinished upgrade, as (copy, its version, target), or None. The last whole record that names a
    finished copy of this database counts, so a record that was cut off never hides an earlier one. Anything else is ignored and is
    never a reason to delete."""
    if os.fstat(file.fileno()).st_size > MAX_LOCK_FILE:
        raise OSError('it is too long to be read')                      # a record may be in it: the caller removes nothing
    file.seek(0)
    content = file.read()
    pattern = re.compile(f'^({_name(path)})' + r'\n(\d+\.\d+)\n', re.ASCII | re.MULTILINE)
    copies = [copy for _, _, copy in _copies(path)]
    for found in reversed(list(pattern.finditer(os.fsdecode(content)))):
        named = path.parent / found[1]                              # the pattern holds the whole name: never a path
        if named in copies:
            return named, found[2], found[4]
    return None


def record(file, path, copy, version):
    """Keep in the lock file which copy is the first one of an unfinished upgrade, and return (keep, first) for `clean_up`. Call it with
    `lock` held, after `make` and before the first step; `copy` is what `make` returned and `version` is what the collection is at now.

    When the lock file cannot be read or written, (None, None) comes back, so that no copy is removed at this start."""
    path = Path(path).resolve()
    first = copy
    try:
        if found := _recorded(file, path):
            named, old, target = found
            old, now, target = _number(old), _number(version), _number(target)
            # Steps of that upgrade are committed: this is where the user came from. At the same version, a copy of this start is the
            # newer state of it. A target that was reached means that the upgrade was completed and only its clean-up is missing.
            if old < now < target or (copy is None and old <= now < target):
                first = named
        # Written again when another release goes on with the upgrade, to renew the target. Not written when nothing changed, so that
        # a start which is repeated again and again does not make the file grow.
        if first is not None and (found is None or (found[0], found[2]) != (first, SCHEMA_VERSION)):
            text = f'{first.name}\n{SCHEMA_VERSION}\n'
            size = os.fstat(file.fileno()).st_size
            if size:                                                # always append: only `clean_up` empties the file
                file.seek(size - 1)
                if file.read(1) != b'\n':                           # a cut-off record must neither join the new one nor look whole
                    text = '?\n' + text
            file.write(os.fsencode(text))
            file.flush()
            os.fsync(file.fileno())
    except OSError as error:
        _log.warning('The lock file of %s could not be read or written (%s), so older copies stay after this upgrade', path, _line(error))
        return None, None
    return copy, first


def _remove_regular(part):
    """Remove an unfinished copy and its side files, regular files only: a link or a folder with such a name is not ours."""
    for suffix in ('', '-journal', '-wal', '-shm'):
        file = part.with_name(part.name + suffix)
        with suppress(OSError):
            if stat.S_ISREG(os.lstat(file).st_mode):
                os.unlink(file)


def _copy_mode(path, part, limit=0o777):
    """Give the copy the mode of the database, never a wider one, and no bit outside `limit`. It stays 0600 where that cannot be done."""
    with suppress(OSError):
        database = os.stat(path)
        mode = database.st_mode & limit & 0o777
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
                    database, kept = os.stat(path), os.stat(old)
                    if kept.st_mode & ~database.st_mode & 0o777 or kept.st_gid != database.st_gid:
                        _copy_mode(path, old, kept.st_mode)         # never a bit that the copy does not have now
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


def clean_up(file, path, keep, first):
    """After a successful upgrade, with `lock` held: remove every finished copy of this database but `keep`, the one this start made or
    confirmed, and `first`, the one of the version the user came from (both as `record` returned them). Without `keep` nothing is
    removed. The records in the lock file `file` end here. The times in the names are not trusted, because a computer may start with a
    wrong clock."""
    path = Path(path).resolve()
    if keep is not None:
        try:
            found = [copy for _, _, copy in _copies(path)]
        except OSError as error:
            _log.warning('Older copies of %s were not removed: %s', path, _line(error))
            found = []
        if keep in found:
            for copy in found:
                if copy not in (keep, first):
                    try:
                        os.unlink(copy)
                    except OSError as error:
                        _log.warning('The older copy %s was not removed: %s', copy, _line(error))
                    else:
                        _log.warning('The older copy %s was removed', copy)
    try:
        file.seek(0)
        file.truncate()
        file.flush()
        os.fsync(file.fileno())
    except OSError as error:
        _log.warning('The lock file of %s was not emptied: %s', path, _line(error))
