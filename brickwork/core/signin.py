"""Which browser sessions are still valid, kept in `sign-in.json` beside the database (#2036).

BW_READ_ONLY has no influence here: this file is not collection data. Every doubtful case refuses the session.
"""
import copy
import fcntl
import hmac
import json
import logging
import os
from pathlib import Path
import secrets
import stat
import threading
import time

FILE_NAME = 'sign-in.json'
LOCK_NAME = 'sign-in.lock'
SESSION_DAYS = 30
CLOCK_SLACK = 300

_lock = threading.Lock()
_cache = None    # (path, signature, data); data is None for a damaged file
_memory = None   # (path, entry) while no file can be made
_logged = None   # (path, signature) of the last unusable file that was logged


class SignInFileError(Exception):
    """The file exists but cannot be used."""


def now():
    """The one clock of this module, so tests can move it."""
    return time.time()


def _path():
    return Path(os.environ.get('BW_DB_PATH') or 'data/brickwork.db').parent / FILE_NAME


def _signature(info):
    return info.st_mtime_ns, info.st_size, info.st_ino


def _unusable(path, signature, reason):
    """The error to raise; logged once per state of the file, not once per request."""
    global _logged
    if _logged != (path, signature):
        _logged = (path, signature)
        logging.error('Brick Work cannot use %s (%s). Every session and every sign-in is refused. '
                      'Move the file away and sign in again.', path.absolute(), reason)
    return SignInFileError(FILE_NAME)


def _parse(content):
    """The whole file, or ValueError when it is not one this release can use."""
    data = json.loads(content.decode('utf-8'))
    logins = data.get('logins') if isinstance(data, dict) else None
    entry = logins.get('admin') if isinstance(logins, dict) else None
    if not isinstance(entry, dict) or type(data.get('version')) is not int or data['version'] != 1:
        raise ValueError('not a version 1 sign-in file with an admin login')
    epoch, changed, until = entry.get('epoch'), entry.get('epoch_changed'), entry.get('legacy_until')
    if not (isinstance(epoch, str) and epoch and isinstance(changed, bool) and type(until) in (int, float) and 0 <= until < 1e12):
        raise ValueError('a value of the admin login is missing or wrong')
    epoch.encode('utf-8')
    copy.deepcopy(data)  # nesting too deep to copy is damage too
    return data


def _read(path):
    """Read the file from the disk and cache it; None when there is no file."""
    global _cache
    info = None
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode):
                raise OSError('not a file')
            with open(descriptor, 'rb', closefd=False) as stream:
                content = stream.read()
            _tighten(descriptor, info, path)
        finally:
            os.close(descriptor)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:
        raise _unusable(path, _signature(info) if info else exc.errno, exc.strerror or exc) from exc
    try:
        data = _parse(content)
    except (ValueError, RecursionError) as exc:
        _cache = (path, _signature(info), None)
        raise _unusable(path, _signature(info), f'the file is damaged: {type(exc).__name__}') from exc
    _cache = (path, _signature(info), data)
    return data


def _tighten(descriptor, info, path):
    if info.st_mode & 0o077:
        try:
            os.fchmod(descriptor, 0o600)
        except OSError:
            logging.warning('%s is readable by others; make it mode 600', path.absolute())


def _new_entry(legacy_until):
    return {'epoch': secrets.token_urlsafe(24), 'epoch_changed': False, 'legacy_until': legacy_until}


def _publish(path, data):
    """Replace the file in one step, so no reader ever sees half of it."""
    # Every writer holds the lock, so an unfinished file here is from a process that was killed.
    for left in path.parent.glob(f'.{FILE_NAME}.*'):
        left.unlink(missing_ok=True)
    temporary = path.with_name(f'.{FILE_NAME}.{os.getpid()}.{secrets.token_hex(4)}')
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            json.dump(data, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    try:
        folder = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
    except OSError:
        pass


def _write(path, change=None):
    """The one way to write: change the admin entry under both locks, on what is on the disk now.

    Creates the file when there is none. `change(entry)` edits the entry in place; without it an existing
    file is left as it is. Returns a copy of the entry.
    """
    global _cache
    with _lock:
        lock = os.open(path.with_name(LOCK_NAME), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            _tighten(lock, os.fstat(lock), path.with_name(LOCK_NAME))
            fcntl.flock(lock, fcntl.LOCK_EX)
            data = _read(path)
            if data is not None and change is None:
                return copy.deepcopy(data['logins']['admin'])
            # Text in the lock file says a sign-in file was here before: removing it must not let old sessions back in.
            marked = os.fstat(lock).st_size > 0
            if data is None:
                until = 0 if marked else int(now()) + SESSION_DAYS * 86400
                data = {'version': 1, 'logins': {'admin': _new_entry(until)}}
            else:
                data = copy.deepcopy(data)  # the cache must not change when the write fails
            entry = data['logins']['admin']
            if change:
                change(entry)
            if not marked:
                os.write(lock, b'created\n')
                os.fsync(lock)
            _publish(path, data)
            _cache = None
            return copy.deepcopy(entry)
        finally:
            os.close(lock)


def _entry():
    """The admin entry without a copy, for reading only; cheap when the file did not change."""
    global _memory
    path = _path()
    try:
        signature = _signature(os.stat(path))
    except (FileNotFoundError, NotADirectoryError):
        return _missing(path)
    except OSError as exc:
        raise _unusable(path, exc.errno, exc.strerror or exc) from exc
    _memory = None  # a file wins over memory
    cache = _cache  # another thread may replace the global
    if cache and cache[:2] == (path, signature):
        if cache[2] is None:
            raise SignInFileError(FILE_NAME)
        return cache[2]['logins']['admin']
    data = _read(path)
    return _missing(path) if data is None else data['logins']['admin']


def _missing(path):
    """Make the file; without a writable folder keep the state in this process."""
    global _memory
    memory = _memory
    if memory and memory[0] == path:
        return memory[1]
    try:
        return _write(path)
    except OSError as exc:
        with _lock:  # two threads that both failed must get the same entry
            memory = _memory
            if not memory or memory[0] != path:
                # No allowance for old sessions: every restart would start the 30 days again.
                memory = _memory = (path, _new_entry(0))
                logging.warning('Could not create %s (%s); sessions end at every restart. Make the database folder writable.',
                                path.absolute(), exc.strerror or exc)
            return memory[1]


def state():
    """The admin entry as a copy; creates the file when there is none. Raises SignInFileError."""
    return copy.deepcopy(_entry())


def sign_out_everywhere():
    """End every session with a new epoch; returns the new entry.

    OSError when the file exists but cannot be written: other processes and the next start would not see it.
    """
    global _memory

    def change(entry):
        entry.update(epoch=secrets.token_urlsafe(24), epoch_changed=True, legacy_until=0)

    _entry()  # settles whether there is a file or only memory
    path = _path()
    with _lock:
        memory = _memory
        if memory and memory[0] == path:
            entry = copy.deepcopy(memory[1])
            change(entry)
            _memory = (path, entry)
            return copy.deepcopy(entry)
    return _write(path, change)


def session_ok(epoch, signed_in_at):
    """True when a session with these two values may go on; both None is a session from before this release."""
    try:
        entry = _entry()
    except SignInFileError:
        return False
    if epoch is None and signed_in_at is None:
        return not entry['epoch_changed'] and now() < entry['legacy_until']
    if not isinstance(epoch, str) or not isinstance(signed_in_at, (int, float)) or isinstance(signed_in_at, bool):
        return False
    if not hmac.compare_digest(epoch.encode('utf-8', 'surrogatepass'), entry['epoch'].encode('utf-8')):
        return False
    moment = now()
    # Compared this way round, NaN is refused and a huge number cannot overflow.
    return moment - SESSION_DAYS * 86400 <= signed_in_at <= moment + CLOCK_SLACK
