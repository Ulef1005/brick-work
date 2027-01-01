""""This process uses the database" (#2044): a file lock that every user of a database shares and that the take-in of a move file holds alone.

The lock file is `<database>.in-use.lock` beside the resolved database. It is never deleted: that would be a race.

One order of locks everywhere: the in-use lock, then the lock of the price trim or of a catalogue build, then the upgrade lock."""
from contextlib import contextmanager
import errno
import fcntl
import logging
import os
from pathlib import Path
import stat
import threading
import time

from . import upgrade_copy

_log = logging.getLogger(__name__)
WAIT_WARNING = 10                                       # seconds of waiting for the lock before a warning says why the start takes so long
WORK = '.take-in'                                       # our folder beside the database: the stage and the journal of a take-in
JOURNAL = 'journal.json'

_held = {}                                              # resolved database path: the open lock file with the shared lock
_guard = threading.Lock()                               # around `_held` only, never while waiting: other greenlets must go on
_unlocked = set()                                       # the databases already named as used without a lock


class TakeInPending(Exception):
    """A move into this folder was stopped half way; only the take-in may touch the database now."""


class InUse(Exception):
    """Another holder of the in-use lock exists."""


class NoLocks(Exception):
    """The file system gives no file locks here."""


def journal_path(path):
    return Path(path).resolve().parent / WORK / JOURNAL


def pending(path):
    """True when there is a journal, and also when that cannot be told: in doubt the database is not touched."""
    try:
        os.lstat(journal_path(path))
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
    return True


def check_pending(path):
    """Raise `TakeInPending` while a journal is there: the database may be half moved."""
    if pending(path):
        raise TakeInPending(f'a move into {Path(path).resolve().parent} was stopped half way; start the Brick Work app once, it finishes '
                            f'the move. Do not delete the folder {WORK}')


def _name(path):
    return path.with_name(path.name + '.in-use.lock')


def _open_shared(name):
    """The lock file, opened for reading only when it cannot be written: a shared lock works on that too."""
    try:
        return upgrade_copy._open_lock(name)
    except OSError as error:
        if error.errno not in (errno.EACCES, errno.EPERM, errno.EROFS):
            raise
    descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError(f'{name} is not a plain file')
        return os.fdopen(descriptor, 'rb')
    except BaseException:
        os.close(descriptor)
        raise


def _without_lock(path, error):
    if path not in _unlocked:
        _unlocked.add(path)
        _log.info('%s is used without the in-use lock, because its lock file cannot be used (%s)', path, error)


def _share(path):
    """The open lock file with the shared lock, or None where no lock can be had. Waits without a time limit for an exclusive holder."""
    try:
        file = _open_shared(_name(path))
    except OSError as error:
        _without_lock(path, error)
        return None
    since, warned = None, False
    try:
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
                return file
            except BlockingIOError:
                if since is None:
                    _log.info('Waiting for another process that has %s for itself', path)
                    since = time.monotonic()
                elif not warned and time.monotonic() - since >= WAIT_WARNING:
                    _log.warning('Still waiting for the lock file %s, because another process has the database for itself', _name(path))
                    warned = True
                time.sleep(0.1)                                 # no blocking flock: the app runs under gevent
            except OSError as error:
                file.close()
                _without_lock(path, error)
                return None
    except BaseException:
        file.close()
        raise


def hold(path):
    """Take the shared lock of the database at `path` and keep it until the process ends. True with the lock, False where none can be had.

    After a `fork` the child has the same open file description, so the lock stays held while either of the two lives.
    Raises `TakeInPending` (and gives the lock back) when a take-in was stopped half way."""
    path = Path(path).resolve()
    key = str(path)
    with _guard:
        if key in _held:
            return True
    file = _share(path)
    try:
        check_pending(path)                                     # after the lock: nobody can start a take-in from here on
    except BaseException:
        if file is not None:
            file.close()
        raise
    if file is None:
        return False
    with _guard:
        if key in _held:                                        # another greenlet or thread was faster while this one waited
            file.close()
        else:
            _held[key] = file
    return True


def descriptors(path):
    """The descriptor that holds the lock of `path`, for `pass_fds` of a child process that must keep it; or ()."""
    with _guard:
        file = _held.get(str(Path(path).resolve()))
    return () if file is None else (file.fileno(),)


def release(path=None):
    """Give back the lock of `path`, or all of them; only for tests, and for a caller that wants `alone` next."""
    with _guard:
        keys = list(_held) if path is None else [str(Path(path).resolve())]
        for key in keys:
            if file := _held.pop(key, None):
                file.close()                                    # a child that got the descriptor keeps the lock


@contextmanager
def alone(path):
    """Hold the lock of `path` exclusively, without waiting. Raises `InUse` or `NoLocks`.

    A process that holds the shared lock itself gets `InUse` too: asking for both is an error of the caller."""
    path = Path(path).resolve()
    with _guard:
        if str(path) in _held:
            raise InUse('another process uses the database')
    try:
        file = upgrade_copy._open_lock(_name(path))
    except OSError as error:
        raise NoLocks(f'the lock file of {path} cannot be used ({error})') from None
    try:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise InUse('another process uses the database') from None
        except OSError as error:
            raise NoLocks(f'the file system of {path.parent} has no file locks ({error})') from None
        yield
    finally:
        file.close()
