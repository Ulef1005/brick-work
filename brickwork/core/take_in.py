"""Take the file in `restore/` in as the collection (#2044): it replaces a user's only database.

In doubt it changes nothing and says so. Nothing of the user's is ever deleted: the old files move to `replaced/<time>/`. Every change is a
rename that a journal names first, so a process that is killed between any two steps is completed or undone by the next start.
The live database is never opened here, neither with `open()` nor with SQLite: it is only renamed."""
from contextlib import closing, suppress
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile

from . import auto_backup, media, move
from .connect import catalogue_path
from ..store4 import backup_file, swap, untrusted, upgrade_copy, use_lock
from ..store4.errors import BuildBusy

_log = logging.getLogger(__name__)
RESTORE = 'restore'                                     # the user's input
REPLACED = 'replaced'                                   # the old files
TAKEN = 'taken-in'
PART = 'journal.part'
STAGE = 'stage-'
# The only files we make in a stage folder; the clean-up removes nothing else.
OURS = frozenset(name + suffix for name in ('raw.db', move.COLLECTION, move.CATALOGUE) for suffix in ('', '-journal', '-wal', '-shm'))


class Stuck(Exception):
    """A half-done state that can be neither finished nor undone: the app must not start."""


class _Refused(Exception):
    """Nothing was changed; the text says why."""


def _point(name):
    """A named moment of the take-in; tests stop the process here."""


def _result(status, message, file=None, replaced=None):
    return dict(status=status, message=message, file=file, replaced=None if replaced is None else str(replaced))


def _exists(path):
    """Like `os.path.lexists`, but an error other than "not there" is raised: a move is never judged by a guess."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    return True


def _device(path):
    return os.lstat(path).st_dev


def _candidates(folder):
    """The names of the files in `restore/` that ask to be taken in. Links, folders, hidden and other names are not looked at."""
    restore = folder / RESTORE
    try:
        info = os.lstat(restore)
    except FileNotFoundError:
        return []
    if not stat.S_ISDIR(info.st_mode):
        raise _Refused(f'{restore} is a link or a file, not a folder of its own. Nothing was changed.')
    with os.scandir(restore) as entries:
        return sorted(entry.name for entry in entries if not entry.name.startswith('.') and entry.name.lower().endswith(('.zip', '.db'))
                      and entry.is_file(follow_symlinks=False))


def _several(folder, names):
    return _result('refused', f'There is more than one file in {folder / RESTORE}: {", ".join(names)}. Leave one file there. '
                              'Nothing was changed.')


# ---------- the journal ----------

def _write_journal(work, journal):
    """Durably and in one step: a reader finds the old journal or the new one, never half of one."""
    descriptor = os.open(work / PART, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'w', encoding='ascii') as file:
        json.dump(journal, file)
        file.flush()
        os.fsync(file.fileno())
    os.replace(work / PART, work / use_lock.JOURNAL)
    swap.fsync(work, directory=True)


def _inside(value):
    """True for a relative path that cannot leave the database folder."""
    return isinstance(value, str) and bool(Path(value).parts) and not Path(value).is_absolute() and '..' not in Path(value).parts


def _read_journal(folder):
    """The journal, judged as a whole before anything is renamed by it."""
    work = folder / use_lock.WORK
    try:
        if not stat.S_ISDIR(os.lstat(work).st_mode):
            raise ValueError(f'{work} is not a folder of its own')
        descriptor = os.open(work / use_lock.JOURNAL, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, 'rb') as file:
            journal = json.loads(file.read())
        if journal['format'] != 1 or journal['state'] not in ('apply', 'undo'):
            raise ValueError('it has a format or a state that this Brick Work does not know')
        if not re.fullmatch(r'\d{8}T\d{12}Z', journal['stamp']) or not isinstance(journal['file'], str):
            raise ValueError('its time or its file name is wrong')
        for entry in journal['moves']:
            if (entry['kind'] not in ('out', 'in') or not isinstance(entry['required'], bool)
                    or not _inside(entry['live']) or not _inside(entry['private'])):
                raise ValueError('one of its moves is wrong or leaves the folder of the database')
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
        raise Stuck(f'The journal of a stopped move in {work} cannot be used ({error}). Do not delete anything there or in '
                    f'{folder / REPLACED}.') from None
    return journal


def _stuck(folder, stamp, error):
    return Stuck(f'A move could not be finished or undone ({error}). The files are in {folder}, {folder / REPLACED / stamp} and '
                 f'{folder / use_lock.WORK}; do not delete anything there. Remove the cause and start Brick Work again.')


# ---------- the moves ----------

def _sync(folder, moves):
    """Make what an earlier run renamed durable before this run builds on it."""
    for parent in sorted({(folder / entry[key]).parent for entry in moves for key in ('live', 'private')}):
        with suppress(FileNotFoundError):
            swap.fsync(parent, directory=True)


def _rename(source, target):
    """One move that never replaces a file, durable before the next one starts."""
    if _exists(target):
        raise FileExistsError(f'{target} exists already')
    _point('before_rename')
    os.rename(source, target)
    _point('after_rename')
    swap.fsync(source.parent, directory=True)
    swap.fsync(target.parent, directory=True)


def _apply(folder, moves):
    """Do every move that is not done yet. Whether one is done is seen in the files, so this can be repeated after a kill."""
    _sync(folder, moves)
    for entry in moves:
        live, private = folder / entry['live'], folder / entry['private']
        if entry['kind'] == 'out':
            if _exists(private):                                # that folder is new and only ours
                continue
            if not _exists(live):
                if entry['required']:
                    raise FileNotFoundError(f'{live} is not there any more')
                continue
            _rename(live, private)
        else:
            staged, there = _exists(private), _exists(live)
            if there and not staged:
                continue
            if there or not staged:
                raise OSError(f'{live} cannot be put in place: it exists already, or its new file is gone')
            _rename(private, live)


def _undo(folder, moves):
    """Take every move back, last one first; it can be repeated after a kill.

    A new file is moved back only while the old file of that name is still away (or there was none). Once the old file is back, what is at
    that name is the old one, whatever the stage holds, and it stays."""
    _point('undo')
    _sync(folder, moves)
    old = {entry['live']: folder / entry['private'] for entry in moves if entry['kind'] == 'out'}
    for entry in reversed(moves):
        live, private = folder / entry['live'], folder / entry['private']
        _point('undo_step')
        if entry['kind'] == 'in':
            away = old.get(entry['live'])
            if not _exists(private) and _exists(live) and (away is None or _exists(away)):
                _rename(live, private)
        elif _exists(private):
            _rename(private, live)
    for entry in moves:
        if entry['kind'] == 'out' and entry['required'] and Path(entry['live']).parts[0] != RESTORE and not _exists(folder / entry['live']):
            raise FileNotFoundError(f'{folder / entry["live"]} is not there any more')


def _remove_journal(folder, stamp):
    _point('before_journal_removal')
    try:
        os.unlink(folder / use_lock.WORK / use_lock.JOURNAL)
        swap.fsync(folder / use_lock.WORK, directory=True)
    except OSError as error:
        raise _stuck(folder, stamp, error) from None
    _point('after_journal_removal')


def _drop_empty(folder, stamp):
    """Remove the folder of old files when nothing is in it; `rmdir` cannot remove a file."""
    aside = folder / REPLACED / stamp
    for empty in (aside / TAKEN, aside / auto_backup.FOLDER, aside):
        with suppress(OSError):
            os.rmdir(empty)


def _success(status, folder, catalogue, journal):
    aside = folder / REPLACED / journal['stamp']
    start = f'{journal["file"]} was taken in.' if status == 'taken_in' else f'The stopped move of {journal["file"]} is now complete.'
    message = (f'{start} The old files are in {aside}. API tokens and stored keys are not in a move file: make the API tokens and enter '
               'the stored keys again.')
    if not any(entry['kind'] == 'in' and entry['live'] == catalogue.name for entry in journal['moves']):
        message += ' The file had no catalogue: build the catalogue again.'
    return _result(status, message, journal['file'], aside)


def _run(path, catalogue, journal, status):
    """Carry out the journal of the database at `path` in its direction; `status` is what a completed move is called."""
    folder, stamp, moves = path.parent, journal['stamp'], journal['moves']
    if journal['state'] == 'apply':
        try:
            _apply(folder, moves)
        except OSError as error:
            journal = dict(journal, state='undo', reason=str(error))
            try:
                _write_journal(folder / use_lock.WORK, journal)
            except OSError as again:
                raise _stuck(folder, stamp, f'{error}; {again}') from None
            _point('undo_recorded')
        else:
            _remove_journal(folder, stamp)
            return _success(status, folder, catalogue, journal)
    try:
        _undo(folder, moves)
    except OSError as error:
        raise _stuck(folder, stamp, error) from None
    _remove_journal(folder, stamp)
    _drop_empty(folder, stamp)
    had_database = any(entry['kind'] == 'out' and entry['live'] == path.name for entry in moves)
    now = 'The old database is back' if had_database else 'There was no database before, and there is none now'
    return _result('undone', f'{journal["file"]} was not taken in ({journal.get("reason", "the move was stopped")}). {now}; nothing was '
                             'lost.', journal['file'])


# ---------- a new take-in ----------

def _check_layout(given, catalogue, candidate):
    """Everything that is renamed must be a plain file or folder on one file system, or a rename is not one step."""
    folder = given.resolve().parent
    if catalogue.parent.resolve() != folder:
        raise _Refused(f'The catalogue {catalogue} is not in the folder of the database {folder}.')
    device = _device(folder)
    for item, kind in ((given, stat.S_ISREG), (catalogue, stat.S_ISREG), (folder / RESTORE, stat.S_ISDIR),
                       (folder / REPLACED, stat.S_ISDIR), (folder / use_lock.WORK, stat.S_ISDIR), (candidate, stat.S_ISREG)):
        if not _exists(item):
            continue
        if not kind(os.lstat(item).st_mode):
            raise _Refused(f'{item} is a link, or not what it should be (a file or a folder).')
        if _device(item) != device:
            raise _Refused(f'{item} is on another file system than {folder}, so it cannot be moved safely.')


def _identity(path):
    info = os.lstat(path)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _prepare(found, name, path, catalogue):
    """Finish the staged files: the mark that the collection moved, the permissions of the old files, everything on the disk."""
    mark = json.dumps({'at': datetime.now(timezone.utc).isoformat(), 'file': name})
    with closing(untrusted.open_private(found.collection)) as db:
        db.execute('PRAGMA journal_mode=DELETE')
        db.execute("INSERT OR REPLACE INTO main.meta(key, value) VALUES('taken_in', ?)", (mark,))
    for staged, old in ((found.collection, path), (found.catalogue, catalogue)):
        if staged is None:
            continue
        os.chmod(staged, os.lstat(old).st_mode & 0o777 if _exists(old) else 0o644)
        swap.fsync(staged)
    swap.fsync(found.collection.parent, directory=True)


def _entry(kind, live, private, required=True):
    return dict(kind=kind, live=live, private=private, required=required)


def _plan(folder, path, catalogue, found, name, stamp):
    """Make the new folder for the old files and list the moves in their order."""
    from . import part_search
    aside = Path(REPLACED) / stamp
    os.mkdir(folder / aside)
    os.mkdir(folder / aside / TAKEN)
    moves = []

    def out(file_name, required=True):
        if not _exists(folder / file_name):
            return
        if not stat.S_ISREG(os.lstat(folder / file_name).st_mode):
            raise _Refused(f'{folder / file_name} is a link or not a file.')
        moves.append(_entry('out', file_name, str(aside / file_name), required))

    for suffix in ('-shm', '-wal', '-journal'):
        out(path.name + suffix, False)
    out(path.name)
    # The copies of earlier upgrades belong to the old database, and the clean-up after the next upgrade would delete them.
    # Only what the upgrade itself takes for a finished copy: any other file with such a start of its name is the user's and stays.
    finished = re.compile(upgrade_copy._name(path), re.ASCII)
    with os.scandir(folder) as entries:
        copies = sorted(entry.name for entry in entries if finished.fullmatch(entry.name) and entry.is_file(follow_symlinks=False)
                        and entry.stat(follow_symlinks=False).st_nlink == 1)
    for copy in copies:
        out(copy)
    # The automatic backups hold the old collection: they would count as recent, and later backups would remove them.
    kept = folder / auto_backup.FOLDER
    backups = auto_backup.to_set_aside(kept)
    made_folders = [folder / aside / TAKEN]
    if backups:
        if _device(kept) != _device(folder):
            raise _Refused(f'{kept} is on another file system than {folder}, so the automatic backups in it cannot be moved. Move them '
                           'out of that folder first.')
        os.mkdir(folder / aside / auto_backup.FOLDER)
        made_folders.append(folder / aside / auto_backup.FOLDER)
    for backup in backups:
        out(f'{auto_backup.FOLDER}/{backup}')
    out(catalogue.name)
    for suffix in ('-journal', '-wal', '-shm'):
        out(catalogue.name + suffix, False)
    # The word index of the parts is made from the old catalogue, and a search would go on naming its parts.
    index = part_search.index_path(path).name
    for suffix in ('', '-journal', '-wal', '-shm'):
        out(index + suffix, False)
    if found.catalogue is not None:
        moves.append(_entry('in', catalogue.name, str(found.catalogue.relative_to(folder))))
    moves.append(_entry('in', path.name, str(found.collection.relative_to(folder))))
    moves.append(_entry('out', f'{RESTORE}/{name}', str(aside / TAKEN / name)))
    for made in (*made_folders, folder / aside, folder / REPLACED, folder):
        swap.fsync(made, directory=True)
    return moves


def _new(given, path, catalogue):
    """Check the one file in `restore/` and take it in. Up to the journal nothing of the user's changes."""
    folder, work = path.parent, path.parent / use_lock.WORK
    names = _candidates(folder)
    if not names:
        return _result('nothing', 'There is no file to take in.')
    if len(names) > 1:
        return _several(folder, names)
    name = names[0]
    candidate = folder / RESTORE / name
    stamp = datetime.now(timezone.utc).strftime(backup_file.STAMP)
    stays = f'Nothing was changed. The file stays in {folder / RESTORE}; take it away or put a good file there.'
    try:
        # A rebuild that was cut off left the old catalogue moved aside (#2042). It goes back first, so it leaves with its own database:
        # the next start would otherwise put it beside the new one.
        swap.recover_locked(catalogue)
        _check_layout(given, catalogue, candidate)
        for made, mode in ((folder / REPLACED, 0o777), (work, 0o700)):
            if not _exists(made):
                os.mkdir(made, mode)
        stage = Path(tempfile.mkdtemp(prefix=STAGE, dir=work))
        before = _identity(candidate)
        found = move.check(candidate, stage)
        if _identity(candidate) != before:
            raise _Refused(f'{name}: changed while it was read.')
        _prepare(found, name, path, catalogue)
        moves = _plan(folder, path, catalogue, found, name, stamp)
        journal = dict(format=1, state='apply', stamp=stamp, file=name, moves=moves)
        _point('before_journal')
        try:
            _write_journal(work, journal)
        except OSError:
            with suppress(FileNotFoundError):                   # nothing is moved yet, so the journal can go
                os.unlink(work / use_lock.JOURNAL)
            raise
    except (move.MoveRefused, _Refused, OSError, sqlite3.Error) as error:
        if use_lock.pending(path):                              # a journal that could not be taken away again: not "unchanged"
            raise _stuck(folder, stamp, error) from None
        _drop_empty(folder, stamp)
        text = str(error).rstrip('.')
        if not text.startswith(name) and not isinstance(error, _Refused):
            text = f'{name}: {text}'
        return _result('refused', f'{text}. {stays}', name)
    _point('after_journal')
    return _run(path, catalogue, journal, 'taken_in')


def _clean(work):
    """Remove what we made in our work folder: the known files in our stage folders, and folders that are empty then."""
    with suppress(OSError):
        if not stat.S_ISDIR(os.lstat(work).st_mode):
            return
        with os.scandir(work) as entries:
            found = list(entries)
        for entry in found:
            with suppress(OSError):
                if entry.name == PART and entry.is_file(follow_symlinks=False):
                    os.unlink(entry.path)
                elif entry.name.startswith(STAGE) and entry.is_dir(follow_symlinks=False):
                    with os.scandir(entry.path) as files:
                        for file in list(files):
                            if file.name in OURS and file.is_file(follow_symlinks=False):
                                os.unlink(file.path)
                    os.rmdir(entry.path)
        os.rmdir(work)


def _locked(given, path, catalogue):
    """With both locks held: finish a stopped move, or else take a new file in; then tidy up our work folder.

    After `Stuck` nothing is tidied: the journal may still be needed, or may come back."""
    folder, work = path.parent, path.parent / use_lock.WORK
    if use_lock.pending(path):
        journal = _read_journal(folder)
        result = _run(path, catalogue, journal, 'finished')      # nothing else is taken in during this start
    else:
        result = _new(given, path, catalogue)
    if not use_lock.pending(path):
        _clean(work)
    return result


def _take_in(given, catalogue):
    path = given.resolve()
    folder = path.parent
    waiting = use_lock.pending(path)
    names = []
    if not waiting:
        try:
            names = _candidates(folder)
        except _Refused as error:
            return _result('refused', str(error))
        if len(names) > 1:
            return _several(folder, names)
        if not names and not os.path.lexists(folder / use_lock.WORK):
            return _result('nothing', 'There is no file to take in.')       # the usual start: no lock, no file made
    name = names[0] if names else None
    idle = _result('nothing', 'There is no file to take in.')
    what = f'a stopped move in {folder}' if waiting else f'{name} in {folder / RESTORE}'
    try:
        with use_lock.alone(path), swap.build_lock(catalogue):
            return _locked(given, path, catalogue)
    except (use_lock.InUse, BuildBusy):
        if not waiting and not names:
            return idle
        return _result('busy', f'Another process uses the database, so {what} waits; nothing was changed; Brick Work tries again at the '
                               'next start.', name)
    except use_lock.NoLocks:
        text = (f'The file system of {folder} has no file locks, so Brick Work cannot be sure that nothing else uses the database; '
                'nothing was changed.')
        if waiting:
            raise Stuck(f'{text} A stopped move waits there; do not delete anything in {folder / use_lock.WORK}.') from None
        return _result('no_locks', text, name) if names else idle


def take_in(path, catalogue=None):
    """Take the file in `restore/` beside the collection at `path` in (the collection may not exist yet), or finish or undo a move that
    was stopped. Returns `status` (`nothing`, `taken_in`, `finished`, `undone`, `refused`, `busy` or `no_locks`), `message`, `file` and
    `replaced`. Raises only `Stuck`."""
    given = Path(path).absolute()
    catalogue = Path(catalogue if catalogue is not None else catalogue_path(given)).absolute()
    try:
        try:
            result = _take_in(given, catalogue)
        except Stuck:
            raise
        except Exception as error:                              # whatever it is: with a journal the state is open, without one unchanged
            folder = given.resolve().parent
            if use_lock.pending(given):
                raise Stuck(f'A move in {folder} stopped ({error}); do not delete anything in {folder / use_lock.WORK} or '
                            f'{folder / REPLACED}.') from error
            result = _result('refused', f'The move into {folder} could not be prepared ({error}). Nothing was changed.')
    except Stuck as error:
        _log.error('%s', error)
        raise
    if result['status'] in ('taken_in', 'finished'):
        _log.info('%s', result['message'])
    elif result['status'] != 'nothing':
        _log.warning('%s', result['message'])
    return result


# ---------- the start ----------

FOLDERS = ('data/images/own', 'data/instructions', 'data/models/own')   # the user's own files below the media root


def _offered(path):
    """True when a file in `restore/` asks to be taken in; for a read only instance, which only says that it leaves it there."""
    try:
        return bool(_candidates(Path(path).resolve().parent))
    except (_Refused, OSError):
        return False


def make_folders(path):
    """Make `restore/` and the folders for the user's own files, so that files can be put there before the first use.

    Only below a folder that exists: a disk that is not mounted must not be hidden by a new folder in its place."""
    path = Path(path).resolve()
    root = media.root_for(path)
    for base, name in ((path.parent, RESTORE), *((root, name) for name in FOLDERS)):
        folder = base / name
        try:
            if base.is_dir() and not folder.is_symlink():
                folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            _log.warning('The folder %s could not be made (%s)', folder, error)


def start(path, locked):
    """What the app does before anything opens the database: take a file in, then hold the in-use lock until the process ends.

    `entrypoint.sh` runs the take-in itself and says so, or a refused file would be checked twice, and a gunicorn worker that restarts
    would take a file in in the middle of the day."""
    if not locked:
        if os.environ.get('BRICKWORK_TAKE_IN') != 'done':
            take_in(path)
    elif _offered(path):
        _log.info('This is a read only instance: nothing is taken in.')
    use_lock.hold(path)
    if not locked:
        make_folders(path)
