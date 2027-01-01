"""Which browser sessions are still valid and the second factor of the login, kept in `sign-in.json` beside the database (#2036, #2037).

BW_READ_ONLY does not stop signing in: this file is not collection data, so sessions, codes and recovery codes are written as always.
Setting up and removing the second factor are refused in read-only mode. Every doubtful case refuses.
BW_SECOND_FACTOR=off at start also works on a read-only instance, on purpose: it is the owner's way back in.
"""
import base64
from contextvars import ContextVar
import copy
from dataclasses import dataclass, field
import fcntl
import hashlib
import hmac
import json
import logging
import math
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time

from . import errors, throttle
from . import secrets as key_store
from .read_only import read_only

FILE_NAME = 'sign-in.json'
LOCK_NAME = 'sign-in.lock'
SESSION_DAYS = 30
CLOCK_SLACK = 300
NUMBER_LIMIT = 10 ** 12  # every stored number is below this
FACTOR_KEYS = ('second_factor', 'pending_factor')
KEY_LOST = ('The key that protects the second factor (BW_SECRET_KEY, or secret.key in the data folder) is missing or was changed. '
            'Put the old key back, sign in with a recovery code, or start Brick Work with BW_SECOND_FACTOR=off.')
NO_KEY = 'The second factor cannot be stored. Set BW_SECRET_KEY to a valid key or make the data folder writable.'
ALREADY_ON = 'A second factor is on already. Turn it off first.'
SWITCHED_OFF = 'No second factor can be set up and no recovery codes can be made while BW_SECOND_FACTOR=off is set.'
NO_PENDING = 'No set-up of a second factor was started. Start it again.'
NOT_ON = 'There is no second factor.'
NOT_SAVED = 'The change could not be saved. Make sure that the data folder is writable and not full, then try again.'

_lock = threading.Lock()
_cache = None    # (path, signature, data); data is None for a damaged file
_memory = None   # (path, entry) while no file can be made
_logged = None   # (path, signature) of the last unusable file that was logged
# A context variable, as `_language` in language.py: threads, jobs, the command line and the API see the default, "no check".
_confirmation = ContextVar('brickwork_confirmation', default=None)


class SignInFileError(Exception):
    """The file exists but cannot be used."""


class DamagedFileError(SignInFileError):
    """The file was read and its content cannot be used; only this kind may be set aside."""


class SecondFactorError(Exception):
    """A fixed text that a page may show; it never holds a secret or a code."""


@dataclass(frozen=True)
class SetUp:
    """What an authenticator app needs; both values are kept out of the repr, so they cannot reach a log."""
    secret: str = field(repr=False)
    address: str = field(repr=False)


class ConfirmationNeeded(Exception):
    """A browser must confirm password and code first.

    NOT a ValueError or BrickWorkError on purpose: no route may turn it into an ordinary message, and the transaction rolls back.
    """

    def __init__(self, reason, event_id=None):
        super().__init__(f'a confirmation is needed: {reason}')
        self.reason = reason
        self.event_id = event_id


def set_confirmation_check(missing):
    """`missing()` says whether a confirmation is missing; None: no check."""
    _confirmation.set(missing)


def need_confirmation(reason, event_id=None):
    """Raise ConfirmationNeeded when a check is set and it says that the confirmation is missing."""
    missing = _confirmation.get()
    if missing is not None and missing():
        raise ConfirmationNeeded(reason, event_id)


def now():
    """The one clock of this module, so tests can move it."""
    return time.time()


def _path():
    return Path(os.environ.get('BW_DB_PATH') or 'data/brickwork.db').parent / FILE_NAME


def _signature(info):
    return info.st_mtime_ns, info.st_size, info.st_ino


def _unusable(path, signature, reason, error=SignInFileError):
    """The error to raise; logged once per state of the file, not once per request."""
    global _logged
    if _logged != (path, signature):
        _logged = (path, signature)
        way_out = ', or start Brick Work once with BW_SECOND_FACTOR=off, which sets the file aside' if error is DamagedFileError else ''
        logging.error('Brick Work cannot use %s (%s). Every session and every sign-in is refused. '
                      'Move the file away and sign in again%s.', path.absolute(), reason, way_out)
    return error(FILE_NAME)


def _number(value, kinds=(int,)):
    """A stored number in range; a bool is not one, and NaN fails the comparison."""
    return type(value) in kinds and 0 <= value < NUMBER_LIMIT


def _check_factors(entry):
    """ValueError for any doubt: a damaged second factor must never read as no second factor."""
    for name in FACTOR_KEYS:
        if name not in entry:
            continue
        factor = entry[name]
        secret = factor.get('secret') if isinstance(factor, dict) else None
        good = isinstance(secret, str) and secret != '' and secret.isascii()
        if good and name == 'second_factor':
            recovery = factor.get('recovery')
            good = (_number(factor.get('last_step')) and _number(factor.get('wrong'))
                    and _number(factor.get('blocked_until'), (int, float)) and isinstance(recovery, list)
                    and all(isinstance(item, str) and re.fullmatch('[0-9a-f]{64}', item) for item in recovery))
        if not good:
            raise ValueError('a value of the second factor is missing or wrong')


def _check_tries(entry):
    """ValueError for any doubt: a damaged count must never read as no wrong tries."""
    if 'confirm_tries' not in entry:
        return
    tries = entry['confirm_tries']
    if not (isinstance(tries, dict) and _number(tries.get('wrong')) and _number(tries.get('blocked_until'), (int, float))):
        raise ValueError('a value of the count of wrong tries is missing or wrong')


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
    _check_factors(entry)
    _check_tries(entry)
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
        # From None: a decode error carries the file's content.
        raise _unusable(path, _signature(info), f'the file is damaged: {type(exc).__name__}', DamagedFileError) from None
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


def _new_epoch(entry):
    """End every session, the ones from before the epochs too."""
    entry.update(epoch=secrets.token_urlsafe(24), epoch_changed=True, legacy_until=0)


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


def _mark(lock):
    """Text in the lock file says a sign-in file was here before: removing it must not let old sessions back in."""
    if not os.fstat(lock).st_size:
        os.write(lock, b'created\n')
        os.fsync(lock)


def _damaged_path(path):
    """The next free name, so an earlier damaged file is never lost; only for use under the lock."""
    aside, number = path.with_name(f'{FILE_NAME}.damaged'), 1
    while os.path.lexists(aside):
        number += 1
        aside = path.with_name(f'{FILE_NAME}.damaged-{number}')
    return aside


def _write(path, change=None, set_aside=None, create=True):
    """The one way to write: change the admin entry under both locks, on what is on the disk now.

    Creates the file when there is none. `change(entry)` edits the entry in place and may return False to leave an
    existing file as it is; without it an existing file is left as it is too. With a list as `set_aside`, a damaged
    file is renamed, its new name is appended and a new file is started: the caller learns of it even when a later
    step fails. Without `create`, no file and none set aside means: return None and write no sign-in file (the empty lock file may be new).
    Returns a copy of the entry.
    """
    global _cache
    with _lock:
        lock = os.open(path.with_name(LOCK_NAME), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            _tighten(lock, os.fstat(lock), path.with_name(LOCK_NAME))
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                data = _read(path)
            except DamagedFileError:
                if set_aside is None:
                    raise
                _mark(lock)  # first, so a process killed here leaves no allowance for old sessions
                aside = _damaged_path(path)
                os.replace(path, aside)
                set_aside.append(aside.name)
                data = None
            existed = data is not None
            if not existed and not create and not set_aside:
                return None
            if existed and change is None:
                return copy.deepcopy(data['logins']['admin'])
            if existed:
                data = copy.deepcopy(data)  # the cache must not change when the write fails
            else:
                until = 0 if os.fstat(lock).st_size else int(now()) + SESSION_DAYS * 86400
                data = {'version': 1, 'logins': {'admin': _new_entry(until)}}
            entry = data['logins']['admin']
            if change and change(entry) is False and existed:
                return copy.deepcopy(entry)
            _mark(lock)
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
            raise DamagedFileError(FILE_NAME)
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
    _entry()  # settles whether there is a file or only memory
    path = _path()
    with _lock:
        memory = _memory
        if memory and memory[0] == path:
            entry = copy.deepcopy(memory[1])
            _new_epoch(entry)
            _memory = (path, entry)
            return copy.deepcopy(entry)
    return _write(path, _new_epoch)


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


def _totp(key, step, digits=6):
    """RFC 6238 with HMAC-SHA-1, which every authenticator app knows."""
    digest = hmac.new(key, step.to_bytes(8, 'big'), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = int.from_bytes(digest[offset:offset + 4], 'big') & 0x7FFFFFFF
    return str(value % 10 ** digits).zfill(digits)


def _matching_step(key, code, last_step):
    """The newest unused step the code fits, one step of clock difference each way; all three are always compared."""
    current = int(now()) // 30
    found = None
    for step in (current - 1, current, current + 1):
        if hmac.compare_digest(_totp(key, step), code) and step > last_step:
            found = step
    return found


def _clean(code):
    """What a person typed, without white space and grouping; anything that cannot be a code is empty."""
    if not isinstance(code, str) or len(code) > 64:
        return ''
    code = ''.join(code.split()).replace('-', '')
    return code.lower() if code.isascii() else ''


def _is_totp(code):
    return len(code) == 6 and code.isdigit()  # `_clean` left only ASCII


def _hash(code):
    # A recovery code has 80 random bits: nobody can guess them from the hash, so no slow hash is needed.
    return hashlib.sha256(code.encode('ascii')).hexdigest()


def _make_recovery_codes():
    """Ten codes as shown to the user, and the hashes that are stored."""
    codes = [base64.b32encode(secrets.token_bytes(10)).decode('ascii').lower() for _ in range(10)]
    shown = ['-'.join(code[start:start + 4] for start in range(0, 16, 4)) for code in codes]
    return shown, [_hash(code) for code in codes]


def _open_secret(ciphertext):
    """The key bytes of an authenticator secret; never a wrong code and never a reason to skip the second factor."""
    try:
        # No new key while checking, not even when the key file vanishes now: it could never open this secret.
        text = key_store.decrypt(ciphertext, create=False)
        key = base64.b32decode(text + '=' * (-len(text) % 8))
    except (errors.BrickWorkError, ValueError, OSError):
        raise SecondFactorError(KEY_LOST) from None
    if len(key) != 20:
        raise SecondFactorError(KEY_LOST)
    return key


def _set_up(secret):
    address = f'otpauth://totp/Brick%20Work:admin?secret={secret}&issuer=Brick%20Work&algorithm=SHA1&digits=6&period=30'
    return SetUp(secret, address)


def _refuse_read_only():
    if read_only():
        raise errors.ReadOnlyInstance('This Brick Work is read-only: the second factor cannot be changed.')


def _refuse_set_up():
    _refuse_read_only()
    if switched_off():
        raise SecondFactorError(SWITCHED_OFF)


def _save(change, **options):
    """`_write` for a page: an OSError becomes one fixed text, with nothing chained to it."""
    try:
        return _write(_path(), change, **options)
    except OSError:
        raise SecondFactorError(NOT_SAVED) from None


def switched_off():
    """The way back in for the owner of the server."""
    return os.environ.get('BW_SECOND_FACTOR', '').strip().lower() == 'off'


def second_factor_on():
    """Whether a code is asked for; a pending set-up is not one. Raises SignInFileError: refuse then."""
    return 'second_factor' in _entry()


def recovery_codes_left():
    factor = _entry().get('second_factor')
    return len(factor['recovery']) if factor else 0


def begin_set_up():
    """A new secret that counts only after `confirm_set_up`, so a mistyped one locks nobody out."""
    _refuse_set_up()
    secret = base64.b32encode(secrets.token_bytes(20)).decode('ascii')

    def change(entry):
        if 'second_factor' in entry:
            raise SecondFactorError(ALREADY_ON)
        try:
            entry['pending_factor'] = {'secret': key_store.encrypt(secret)}
        except (errors.BrickWorkError, ValueError, OSError):
            raise SecondFactorError(NO_KEY) from None

    _save(change)
    return _set_up(secret)


def pending_set_up():
    """The started set-up again, so a page can show it after a wrong code; None when there is none."""
    pending = _entry().get('pending_factor')
    if not pending:
        return None
    return _set_up(base64.b32encode(_open_secret(pending['secret'])).decode('ascii'))


def confirm_set_up(code, *, allowed=True, waits=None):
    """Turn the second factor on when the code fits; the ten recovery codes, or None for a refused try.

    A refused try is counted in `confirm_tries`; during a block of that count nothing is tried. With `allowed=False` the
    caller knows already that the try is refused (a wrong password): it runs, counts and raises as for a wrong code.
    When a dict is given as `waits`, `waits['codes']` gets the seconds left if that block refused the try.
    """
    _refuse_set_up()
    code = _clean(code)
    shown = []

    def change(entry):
        if 'second_factor' in entry:
            raise SecondFactorError(ALREADY_ON)
        pending = entry.get('pending_factor')
        if not pending:
            raise SecondFactorError(NO_PENDING)
        if 'confirm_tries' in entry:
            wait = _blocked_for(entry['confirm_tries'])
            if wait:
                if waits is not None:
                    waits['codes'] = wait
                return False
        key = _open_secret(pending['secret'])
        step = _matching_step(key, code, 0) if _is_totp(code) else None
        # Counted although this session is shown the pending secret: a try also tests the password.
        if step is None or not allowed:
            _count_wrong(entry.setdefault('confirm_tries', _no_tries()))
            return None
        codes, hashes = _make_recovery_codes()
        entry['second_factor'] = {'secret': pending['secret'], 'last_step': step, 'recovery': hashes, 'wrong': 0, 'blocked_until': 0}
        del entry['pending_factor']
        entry.pop('confirm_tries', None)
        _new_epoch(entry)  # sessions opened with the password alone end
        shown.extend(codes)

    _save(change)
    return shown or None


def new_recovery_codes():
    """Ten new codes; the old ones stop working."""
    _refuse_set_up()
    shown = []

    def change(entry):
        if 'second_factor' not in entry:
            raise SecondFactorError(NOT_ON)
        codes, entry['second_factor']['recovery'] = _make_recovery_codes()
        shown.extend(codes)

    _save(change)
    return shown


def remove_second_factor():
    """Back to the password alone; sessions stay. The count of the signed-in pages goes with a factor or a pending set-up."""
    _refuse_read_only()

    def change(entry):
        if [entry.pop(name, None) for name in FACTOR_KEYS] == [None, None]:
            return False
        entry.pop('confirm_tries', None)

    _save(change, create=False)


def _no_tries():
    return {'wrong': 0, 'blocked_until': 0}


def _count_wrong(count):
    """One more wrong try, for either count."""
    wrong = min(count['wrong'] + 1, NUMBER_LIMIT - 1)
    count.update(wrong=wrong, blocked_until=min(now() + throttle.delay(wrong), NUMBER_LIMIT - 1))


def _blocked_for(count):
    """Seconds left; a time further ahead than the longest delay (clock set back, limit lowered) must not lock the owner out."""
    moment, until = now(), count['blocked_until']
    ceiling = min(throttle.Throttle.limits()[1], NUMBER_LIMIT)
    return math.ceil(until - moment) if moment < until <= moment + ceiling else 0


def code_wait():
    """Whole seconds until an authenticator code is checked again at the sign-in page; 0 when now."""
    factor = _entry().get('second_factor')
    return _blocked_for(factor) if factor else 0


def confirm_wait():
    """Whole seconds until an authenticator code is checked again on the signed-in pages; 0 when now."""
    tries = _entry().get('confirm_tries')
    return _blocked_for(tries) if tries else 0


def is_app_code(code):
    """True when what a person typed has the shape of a code from the app."""
    return _is_totp(_clean(code))


def check_code(code, client, *, allowed=True, signed_in=False, waits=None):
    """True only when the code is right and that is stored.

    The count per client address is the one of the password, so a caller must not call `LOGIN.succeed` after the
    password alone: this does it after a right code. SecondFactorError when the key cannot open the secret, OSError
    when the file cannot be written.

    With `allowed=False` the caller knows already that the try is refused (a wrong password): it runs, counts and
    raises as for a wrong code, but no code is accepted or used up.

    An app code has a count per login: that of the sign-in page, or with `signed_in=True` that of the signed-in pages
    (`confirm_tries`). Only that one blocks, rises and is cleared. A code works once, wherever it is typed.
    When a dict is given as `waits`, `waits['address']` or `waits['codes']` gets the seconds left if that block refused the try.
    """
    wait = throttle.LOGIN.wait(client)
    if wait:
        if waits is not None:
            waits['address'] = wait
        return False
    code = _clean(code)
    right = []  # stays empty when nothing was checked

    def change(entry):
        factor = entry.get('second_factor')
        if not factor:
            return False
        if _is_totp(code):
            count = entry.setdefault('confirm_tries', _no_tries()) if signed_in else factor
            wait = _blocked_for(count)
            if wait:
                if waits is not None:
                    waits['codes'] = wait
                return False
            step = _matching_step(_open_secret(factor['secret']), code, factor['last_step'])
            if not allowed:
                step = None
            right.append(step is not None)
            if step is None:
                _count_wrong(count)
                return None
            factor['last_step'] = step
            if signed_in:
                del entry['confirm_tries']
            else:
                factor.update(wrong=0, blocked_until=0)
        else:
            # Recovery codes are outside the count per login: a stranger's wrong codes must not lock the owner out.
            digest = _hash(code)
            matches = [hmac.compare_digest(stored, digest) for stored in factor['recovery']]
            right.append(allowed and any(matches))
            if not right[0]:
                return False
            factor['recovery'] = [stored for stored, match in zip(factor['recovery'], matches) if not match]

    try:
        if not second_factor_on():
            return False
        _write(_path(), change)
    except SignInFileError:
        return False
    if not right:
        return False
    if not right[0]:
        throttle.LOGIN.fail(client)
        return False
    throttle.LOGIN.succeed(client)
    return True


def apply_off_setting():
    """At every start: BW_SECOND_FACTOR=off removes the second factor once, so later starts keep the sessions."""
    if os.environ.get('BW_SECOND_FACTOR', '').strip().lower() not in ('', 'on', 'off'):
        logging.warning('BW_SECOND_FACTOR has a value without effect: only off has one.')
    if not switched_off():
        return
    path = _path()
    aside = []   # the new name of a damaged file
    ended = []   # not empty when sessions were ended

    def change(entry):
        factor, pending = (entry.pop(name, None) for name in FACTOR_KEYS)
        if factor is not None or pending is not None:
            entry.pop('confirm_tries', None)
        if factor is None and not aside:
            return None if pending is not None else False
        _new_epoch(entry)
        ended.append(True)

    try:
        try:
            os.stat(path)
        except (FileNotFoundError, NotADirectoryError):
            return
        _write(path, change, set_aside=aside, create=False)
    except (SignInFileError, OSError):
        if aside:
            # The mark in the lock file is set, so whatever file comes next accepts no old session.
            logging.error('BW_SECOND_FACTOR=off: the damaged sign-in file was set aside as %s, but a new one could not be written. '
                          'Every session has ended.', aside[0])
        else:
            logging.error('BW_SECOND_FACTOR=off could not be applied to %s; signing in works, or is refused, as before this start.',
                          path.absolute())
        return
    if aside:
        logging.warning('BW_SECOND_FACTOR=off: the damaged sign-in file was set aside as %s and every session has ended.', aside[0])
    elif ended:
        logging.warning('BW_SECOND_FACTOR=off: the second factor was removed and every session has ended.')
