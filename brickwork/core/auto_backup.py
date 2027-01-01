"""Automatic backups (#2046): a move file in `backup/` beside the database at the start of the app and once a day; the newest two stay.

The app starts a child process for each try, so that a large collection takes no memory and no time from the app. The file is written and
checked by `core.move`: there is no second way to write a backup. This deletes files in a user's folder: when in doubt it keeps the file."""
from contextlib import suppress
from datetime import datetime, timezone
import errno
import fcntl
import json
import logging
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import zipfile

from . import media, move
from .connect import catalogue_path
from ..store4 import backup_file, swap, upgrade_copy, use_lock

_log = logging.getLogger(__name__)
FOLDER = 'backup'
# The whole names of our files. `move export` makes `brickwork-move-...`, so the two never mix.
FINISHED = re.compile(r'brickwork-backup-(\d{8}T\d{12}Z)\.zip', re.ASCII)
UNFINISHED = re.compile(r'\.brickwork-backup-\d{8}T\d{12}Z\.part', re.ASCII)
KEEP = 2
SKEW = 300                              # seconds a backup may be ahead of the clock and still count as recent
# At a start only when the newest backup is older than this. Restarts come in bursts (updates, settings, a restart loop): 6 hours limit
# them to four backups a day and keep the two files apart, while a machine that is switched on once a day still gets one each day.
START_AGE = 6 * 3600
DAY = 24 * 3600
HOUR = 3600
LIMIT = 2 * 3600                        # time limit of the child; it only stops a hang
STATES = ('written', 'recent', 'busy', 'failed', 'no-locks')
# Only these errors say "there are no file locks here" and end the backups; every other error is tried again.
NO_LOCKS = frozenset((errno.ENOLCK, errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP))


def _one_line(text):
    return ' '.join(str(text).split())


# ---------- the files in backup/ ----------

def _is_folder(folder):
    """True for a real folder: a link must not lead us to write or delete elsewhere."""
    try:
        return stat.S_ISDIR(os.lstat(folder).st_mode)
    except OSError:
        return False


def _good(folder):
    """The finished backups as (time, file, identity), where identity is None for a file we never remove.

    A finished name says that `move.check` passed on it once; the cheap look into the zip finds files that were cut off since."""
    if not _is_folder(folder):
        return []
    try:
        with os.scandir(folder) as entries:
            names = [entry.name for entry in entries]
    except OSError:
        return []
    found = []
    for name in names:
        if not (match := FINISHED.fullmatch(name)):
            continue
        file = folder / name
        try:
            when = datetime.strptime(match[1], backup_file.STAMP).replace(tzinfo=timezone.utc).timestamp()
            info = os.lstat(file)
            if not stat.S_ISREG(info.st_mode):
                continue
            with zipfile.ZipFile(file) as archive:                  # only its directory is read
                held = archive.namelist()
        except Exception:                                           # whatever a damaged file raises: it does not count and stays
            continue
        if move.COLLECTION in held and move.CATALOGUE in held:
            found.append((when, file, (info.st_dev, info.st_ino) if info.st_nlink == 1 else None))
    return found


def to_set_aside(folder):
    """The names of the finished backups that a take-in moves away with the old collection, sorted. A damaged zip is one of them,
    and so is one with a second hard link: it would count as recent, and a move does nothing to the other name.

    [] when `folder` is not there or not a real folder. Any other OSError is raised: the take-in must not go on by a guess."""
    try:
        if not stat.S_ISDIR(os.lstat(folder).st_mode):
            return []
    except FileNotFoundError:
        return []
    with os.scandir(folder) as entries:
        return sorted(entry.name for entry in entries if FINISHED.fullmatch(entry.name) and entry.is_file(follow_symlinks=False))


def _whole(file):
    """True when every member of the zip can be read in full and matches its checksum."""
    try:
        with zipfile.ZipFile(file) as archive:
            return archive.testzip() is None
    except Exception:                                               # whatever a damaged file raises
        return False


def _recent(folder, age, now):
    """Is there a backup younger than `age`? One from the future does not count, so a clock that was set back never stops the backups."""
    return any(-SKEW <= now - when < age for when, _, _ in _good(folder))


def _remove_old(folder, new):
    """Keep `new` and the best whole one of the others; a time in the future is trusted least. Without `new` among them nothing is removed.

    A damaged one that comes before the kept one does not count and stays. Only what comes after the kept one is removed, damaged or not,
    so without a whole one nothing is."""
    found = _good(folder)
    others = [entry for entry in found if entry[1] != new]
    if len(others) == len(found):
        return
    now = time.time()
    others.sort(key=lambda entry: (entry[0] <= now, entry[0]), reverse=True)
    kept = 0
    for _, file, identity in others:
        if kept < KEEP - 1:
            kept += _whole(file)
            continue
        with suppress(OSError):                                     # a file that stays does not make the backup a failed one
            info = os.lstat(file)
            if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and (info.st_dev, info.st_ino) == identity:
                os.unlink(file)


def _tidy(folder):
    """Remove what a killed backup left: its working folders and its unfinished files."""
    move._remove_leftovers(folder)
    with suppress(OSError):
        with os.scandir(folder) as entries:
            names = [entry.name for entry in entries if UNFINISHED.fullmatch(entry.name)]
        for name in names:
            with suppress(OSError):
                if stat.S_ISREG(os.lstat(folder / name).st_mode):  # a link or a folder with such a name is not ours
                    os.unlink(folder / name)


# ---------- the child ----------

def _free(folder):
    return shutil.disk_usage(folder).free


def _write(path, catalogue, folder):
    """Write a new backup, check it, give it its final name and only then remove older ones."""
    if not catalogue.is_file():
        return 'failed', (f'The catalogue is missing at {catalogue}. Build it first: Manage, Tools & Admin, Maintenance, Catalogue')
    with suppress(FileExistsError):
        os.mkdir(folder)
    if not _is_folder(folder):
        return 'failed', f'{folder} is a link or a file, not a folder of its own'
    wal = path.with_name(path.name + '-wal')
    collection = path.stat().st_size + (wal.stat().st_size if wal.exists() else 0)
    # the finished zip stays while the check makes its private copies
    need, free = 3 * collection + 5 * catalogue.stat().st_size + backup_file.RESERVE, _free(folder)
    if free < need:
        return 'failed', f'Not enough free space in {folder}: {need // 1_000_000 + 1} MB are needed, {free // 1_000_000} MB are free'
    stamp = datetime.now(timezone.utc).strftime(backup_file.STAMP)
    part, final = folder / f'.brickwork-backup-{stamp}.part', folder / f'brickwork-backup-{stamp}.zip'
    try:
        move.export(path, folder, catalogue, output=part)
        with move._work_folder(folder) as work:
            checked = move.check(part, work)
        if checked.needs_catalogue:
            return 'failed', 'The new backup holds no catalogue, so it was not kept'
        if os.path.lexists(final):
            return 'failed', f'{final} exists already'
        os.rename(part, final)
        with suppress(OSError):
            swap.fsync(folder, directory=True)
    except move.MoveRefused as error:
        return 'failed', str(error)
    finally:
        with suppress(OSError):
            os.unlink(part)
    size = final.stat().st_size
    _remove_old(folder, final)
    return 'written', f'{final.name} ({size / 1_000_000:.1f} MB) in {folder}'


def back_up(path, catalogue, age):
    """One backup, unless one younger than `age` seconds is there. Returns (state, text).

    The in-use lock comes first in the one order of locks; the backup lock is never waited for. Without the in-use lock nothing is written
    or tidied; the backup lock is still tried, as it tells whether there are no file locks here."""
    try:
        held = use_lock.hold(path)
    except use_lock.TakeInPending as error:
        return 'failed', str(error)
    path = Path(path).resolve()
    folder = path.parent / FOLDER
    name = path.with_name(path.name + '.backup.lock')
    lock, failed = None, None
    try:
        lock = upgrade_copy._open_lock(name)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        if lock is not None:
            lock.close()
        failed = error
    if failed is not None and failed.errno in NO_LOCKS:
        return 'no-locks', f'The backup lock file {name} cannot be used ({failed})'
    if not held:
        if failed is None:
            lock.close()
        return 'failed', f'The in-use lock of {path} cannot be taken'
    if isinstance(failed, BlockingIOError):
        return 'busy', 'Another process writes a backup'
    if failed is not None:
        return 'failed', f'The backup lock file {name} cannot be used ({failed})'
    with lock:
        if _is_folder(folder):
            _tidy(folder)
        if _recent(folder, age, time.time()):
            return 'recent', 'A recent backup is there'
        return _write(path, Path(catalogue), folder)


def _watch(descriptor):
    """End this process when the app ends in any way (also killed): then the other end of the pipe is closed."""
    try:
        while os.read(descriptor, 1024):
            pass
    finally:
        os._exit(1)


def main():
    """`python -m brickwork.core.auto_backup <path> <catalogue> <age seconds> <lifeline fd>`: prints one JSON object."""
    path, catalogue, age, lifeline = sys.argv[1:5]
    threading.Thread(target=_watch, args=(int(lifeline),), daemon=True).start()
    with suppress(OSError):
        os.nice(10)
    if sys.platform == 'linux':
        with suppress(OSError):                                     # when memory runs out, this process is ended and not the app
            Path('/proc/self/oom_score_adj').write_text('1000')
    try:
        state, text = back_up(Path(path), Path(catalogue), float(age))
    except Exception as error:
        state, text = 'failed', f'{type(error).__name__}: {error}'
    print(json.dumps(dict(state=state, text=_one_line(text))), flush=True)


# ---------- the app ----------

def _command(path, catalogue, age, lifeline):
    """The command of the child; nothing secret is in it. Tests replace it."""
    return [sys.executable, '-m', 'brickwork.core.auto_backup', str(path), str(catalogue), str(age), str(lifeline)]


def _child(path, catalogue, age):
    """Run one try in a child process. Returns (state, text)."""
    # The whole environment: the export searches the file for the known keys. The paths are absolute, as the working folder differs.
    env = dict(os.environ, BW_DB_PATH=str(path))
    if os.environ.get('BW_MEDIA_PATH'):
        env['BW_MEDIA_PATH'] = str(media.root_for(path))
    reading, writing = os.pipe()                                    # the lifeline: nothing is written, its end tells the child
    try:
        with subprocess.Popen(_command(path, catalogue, age, reading), cwd=str(Path(__file__).resolve().parents[2]),
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                              pass_fds=(reading, *use_lock.descriptors(path))) as process:     # the child keeps the in-use lock
            try:
                out, errors = process.communicate(timeout=LIMIT)
            except subprocess.TimeoutExpired:
                process.kill()
                return 'failed', 'took longer than 2 hours and was stopped'
            except BaseException:
                process.kill()
                raise
    finally:
        os.close(reading)
        os.close(writing)
    if process.returncode < 0:
        return 'failed', 'was stopped by the system, perhaps because memory ran out'
    try:
        answer = json.loads(out.decode('utf-8').strip().splitlines()[-1])
        state, text = answer['state'], str(answer['text'])
        if state in STATES:
            return state, text
    except (ValueError, KeyError, TypeError, IndexError):
        pass
    lines = errors.decode('utf-8', errors='replace').strip().splitlines()
    return 'failed', lines[-1][:300] if lines else f'ended with exit status {process.returncode}'


def _warn_failed(text):
    _log.warning('The automatic backup failed: %s. The older backups are kept. It is tried again tomorrow or at the next start.',
                 text.rstrip('.'))


def run_once(path, age):
    """One try and what it says in the log. Returns the state, or None while there is no database."""
    try:
        path = Path(path).absolute()
        if not path.is_file():
            return None
        state, text = _child(path, Path(catalogue_path(path)).absolute(), age)
    except Exception as error:
        state, text = 'failed', _one_line(f'{type(error).__name__}: {error}')
    if state == 'failed':
        _warn_failed(text)
    elif state == 'no-locks':
        _log.warning('No automatic backups, because file locks cannot be used: %s.', text.rstrip('.'))
    elif state == 'written':
        _log.info('Automatic backup written: %s', text)
    else:
        _log.debug('No automatic backup now: %s', text)
    return state


def loop(path, sleep):
    """Try at the start, then look every hour whether a day has passed. A failure waits a day; without file locks it ends."""
    first = True
    while True:
        try:
            age = START_AGE if first else DAY
            state = None
            # The first try always starts the child, which also tidies what a killed backup left.
            if first or not _recent(Path(path).resolve().parent / FOLDER, age, time.time()):
                state = run_once(path, age)
        except Exception as error:
            state = 'failed'
            _warn_failed(_one_line(f'{type(error).__name__}: {error}'))
        if state == 'no-locks':
            return
        first = False
        sleep(DAY if state == 'failed' else HOUR)


def spawn(target):
    """Seam for the thread of the backups; tests replace it."""
    threading.Thread(target=target, name='brickwork-auto-backup', daemon=True).start()


def sleep(seconds):
    """Looked up at call time, so gevent's patching applies and tests can replace it."""
    time.sleep(seconds)


def start(path, locked, enabled):
    """Start the backups of the app, unless they are off or the instance is read only. It never stops the start of the app."""
    if not enabled or locked:
        return
    try:
        path = Path(path).absolute()
        spawn(lambda: loop(path, sleep))
    except Exception as error:
        _log.warning('Automatic backups could not be started (%s)', error)


if __name__ == '__main__':
    main()
