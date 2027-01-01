"""The move file: one zip with the collection and its catalogue, without API tokens and stored keys. This module writes it and checks it.

It handles a user's only database: in doubt it refuses and changes nothing, and it deletes only what it made itself (this includes the
working folder that a killed run left behind)."""
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import struct
import tempfile
import zipfile
import zlib

from . import keys
from .connect import catalogue_path
from .known_secrets import known_secrets
from ..store4 import backup_file, swap, untrusted
from ..store4 import connect as store4_connect
from ..store4.errors import CatalogueError, CatalogueMismatch, SchemaMismatch, StaleSchema, Unsupported, UpgradeFailed

COLLECTION = 'brickwork.db'
CATALOGUE = 'catalogue.db'
PACKED_LIMIT = 8 * 1024 ** 3                      # bytes of the file that is checked
UNPACKED_LIMIT = 16 * 1024 ** 3                   # bytes of each member of a zip
NAME = re.compile(r'brickwork-move-\d{8}T\d{12}Z\.zip')
PREFIX = '.brickwork-move-'
LEFTOVER = re.compile(re.escape(PREFIX) + r'[a-z0-9_]{8}', re.ASCII)       # the whole name of a folder that `mkdtemp` made for us
LOCK = 'in-use.lock'
# The only files we make in a working folder; the tidying of a left one removes nothing else.
OWN = frozenset(name + suffix for name in ('raw.db', COLLECTION, CATALOGUE, 'move.zip')
                for suffix in ('', '-journal', '-wal', '-shm')) | {LOCK}
CHUNK = 1024 * 1024
# Room for the new search index and its rollback journal, in catalogue sizes. Measured with invented catalogues: 0.4 with ordinary names,
# at most 0.75 when the file has a full index, up to 2.5 for a file with nothing but nonsense text and no index.
INDEX_ROOM = 2
DIRECTORY_LIMIT = 64 * 1024                       # bytes of a zip's central directory
SQLITE_HEADER = b'SQLite format 3\x00'
ZIP_HEADER = b'PK\x03\x04'
STORE_ERRORS = (CatalogueError, CatalogueMismatch, SchemaMismatch, StaleSchema, Unsupported, UpgradeFailed)
# Plain counts for a later screen, from tables that every schema version from 4.0 has.
FACTS = (('copies', 'copy', 'archived_at IS NULL'), ('sets_wished', 'wish', "kind='set' AND archived_at IS NULL"),
         ('loose_stock_lines', 'stock', 'archived_at IS NULL'), ('storage_places', 'storage', 'archived_at IS NULL'))


class MoveRefused(ValueError):
    """A move file could not be written or must not be used; the text is for the user."""


@dataclass(frozen=True)
class Checked:
    """What `check` found: the clean private copies and what a screen shows before they are taken in."""
    collection: Path
    catalogue: Path | None
    version: str
    needs_catalogue: bool
    warnings: list
    facts: dict


def file_name(now=None):
    return 'brickwork-move-' + (now or datetime.now(timezone.utc)).strftime(backup_file.STAMP) + '.zip'


def _private(path):
    """A new empty file that only this user can read; it must not exist yet."""
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600))
    return path


def _stored_secrets(db):
    """The token hashes and key ciphertexts of a copy, as bytes: none of them may be in a clean file."""
    tables = {r[0] for r in db.execute("SELECT name FROM main.sqlite_master WHERE type='table'")}
    found = []
    for table, column in (('api_token', 'hash'), ('source_key', 'ciphertext'), ('source_key_previous', 'ciphertext')):
        if table in tables:
            for (value,) in db.execute(f'SELECT {column} FROM main.{table}').fetchall():
                value = value.encode() if isinstance(value, str) else value
                if isinstance(value, bytes) and len(value) >= 8:
                    found.append(value)
    return found


def _holds(path, needles):
    """True when one of `needles` is in the file, also across the edge of two chunks."""
    if not needles:
        return False
    keep = max(map(len, needles)) - 1
    tail = b''
    with open(path, 'rb') as file:
        while chunk := file.read(CHUNK):
            data = tail + chunk
            if any(needle in data for needle in needles):
                return True
            tail = data[-keep:] if keep else b''
    return False


def _clean_copy(db, raw, clean):
    """Take the secrets out of the copy `raw` (open as `db`) and write `clean` with VACUUM INTO, so that no freed page comes along.

    The journal is in memory, so that no journal file ever holds the secrets, and secure_delete takes them out of `raw` itself."""
    for mode in ('delete', 'memory'):                         # first out of WAL, so `clean` is not in WAL mode either
        if db.execute(f'PRAGMA journal_mode={mode}').fetchone()[0] != mode:       # the answer is the mode that is now in force
            raise MoveRefused('The working copy could not be prepared; nothing was written or used')
    db.execute('PRAGMA secure_delete=ON')
    keys.remove_secrets(db)
    _private(clean)
    db.execute('VACUUM INTO ?', (str(clean),))


def _quick_check(db):
    return [tuple(r) for r in db.execute('PRAGMA main.quick_check')] == [('ok',)]


# ---------- the working folder ----------

def _claim(work):
    """Make the lock file of our new working folder and hold it. The lock is taken before the file gets its name, so a folder with
    `in-use.lock` always had an owner that held the lock. Returns the descriptor, or None where the file system has no locks: such a
    folder is never tidied by us."""
    new = work / 'in-use.new'
    descriptor = os.open(new, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            new.unlink()
            os.close(descriptor)
            return None
        os.rename(new, work / LOCK)
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _remove_folder(work):
    """Remove a working folder, file by file: `raw.db` with its side files first, as it has the secrets, and the lock file last.

    It stops at the first error, so that the lock file is still there and the next tidying does it again."""
    with os.scandir(work) as entries:
        names = [entry.name for entry in entries]
    for name in sorted(names, key=lambda name: (name == LOCK, name != 'raw.db' and not name.startswith('raw.db-'), name)):
        os.unlink(work / name)
    os.rmdir(work)


def _remove_leftover(work):
    """Remove one working folder that a killed run left. It stays when it is not ours, still in use, or holds anything we do not make."""
    info = os.lstat(work)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
        return
    descriptor = os.open(work / LOCK, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with os.scandir(work) as entries:
            found = list(entries)
        if any(entry.name not in OWN or not entry.is_file(follow_symlinks=False) for entry in found):
            return
        _remove_folder(work)
    finally:
        os.close(descriptor)


def _remove_leftovers(parent):
    """Tidy the working folders that killed exports and checks left in `parent`. It never makes an export or a check fail."""
    try:
        with os.scandir(parent) as entries:
            found = [entry.name for entry in entries if LEFTOVER.fullmatch(entry.name)]
    except OSError:
        return
    for name in found:
        with suppress(OSError):
            _remove_leftover(Path(parent) / name)


@contextmanager
def _work_folder(parent):
    """A new private working folder in `parent`, locked while it is used and removed at the end."""
    _remove_leftovers(parent)
    work = Path(tempfile.mkdtemp(prefix=PREFIX, dir=parent))
    lock = None
    try:
        lock = _claim(work)
        yield work
    finally:
        with suppress(OSError):                               # while we still hold the lock
            _remove_folder(work)
        if lock is not None:
            os.close(lock)


# ---------- export ----------

def _too_large(what, limit):
    return MoveRefused(f'The move file would be too large: {what} may have at most {limit / 1024 ** 3:g} GB; nothing was written')


def _between():
    """Runs between the two copies of an export; does nothing. Tests commit writes here."""


def _room_for_export(db, path, catalogue, folder):
    databases = backup_file.needed(db, path) - backup_file.RESERVE
    if catalogue is not None:
        databases += catalogue.stat().st_size
    need, free = 2 * databases + backup_file.RESERVE, shutil.disk_usage(folder).free
    if free < need:
        raise MoveRefused(f'Not enough free space in {folder}: {need // 1_000_000 + 1} MB are needed, {free // 1_000_000} MB are free')


def _copy_database(db, target, name):
    with closing(sqlite3.connect(_private(target))) as copy:
        db.backup(copy, name=name)


def _clean_collection(work):
    """Write the clean copy of the collection from `raw.db` and remove `raw.db` and its side files at once. Returns the secrets that must
    be in no member."""
    raw = work / 'raw.db'
    with closing(sqlite3.connect(raw, isolation_level=None)) as db:
        needles = _stored_secrets(db) + [value.encode() for value in known_secrets(db) if value]
        _clean_copy(db, raw, work / COLLECTION)
    backup_file.remove_part(raw)
    return needles


def _snapshot(path, catalogue, folder, work):
    """Copy both databases inside one read transaction, close the source, then clean the collection's copy at once.

    SQLite takes the snapshot of each attached file on its own, at the first read of that file. So the two copies are not from exactly the
    same instant: a write between the two first reads can be in the catalogue and not in the collection. Both snapshots stay fixed for the
    whole copy, and `check_compatible` runs after both are taken, on exactly what is copied, so the pair belongs together.

    The cleaning is slow, so it runs after the close: it does not block the writers of a database without WAL. A kill before it leaves
    `raw.db`, with the secrets, to the tidying.

    Returns (whether there is a catalogue, the secrets)."""
    with closing(store4_connect.connect(path, catalogue, read_only=True)) as db:
        db.execute('BEGIN')
        db.execute('SELECT count(*) FROM main.meta').fetchone()
        attached = store4_connect.has_catalogue(db)
        if attached:
            db.execute('SELECT count(*) FROM catalogue.meta').fetchone()
            store4_connect.check_compatible(db, str(catalogue), store4_connect.FIX_UNCHANGED)
        if attached and catalogue.stat().st_size > UNPACKED_LIMIT:
            raise _too_large('the catalogue', UNPACKED_LIMIT)
        _room_for_export(db, path, catalogue if attached else None, folder)
        _copy_database(db, work / 'raw.db', 'main')
        _between()
        if attached:
            _copy_database(db, work / CATALOGUE, 'catalogue')
    needles = _clean_collection(work)
    return attached, needles


def _build(path, catalogue, folder, work):
    """The zip in the working folder."""
    attached, needles = _snapshot(path, catalogue, folder, work)
    clean = work / COLLECTION
    members = [(clean, COLLECTION)]
    if attached:
        with closing(sqlite3.connect(work / CATALOGUE, isolation_level=None)) as db:
            db.execute('PRAGMA journal_mode=DELETE')
        members.append((work / CATALOGUE, CATALOGUE))
    for file, name in members:
        if file.stat().st_size > UNPACKED_LIMIT:                  # what `check` would refuse is not written
            raise _too_large(name, UNPACKED_LIMIT)
        if _holds(file, needles):
            raise MoveRefused('The move file would contain a key or a token; nothing was written. '
                              'Look for a key or token that was typed into a note or a name, remove it and try again.')
    with closing(sqlite3.connect(clean)) as db:
        if not _quick_check(db):
            raise MoveRefused(f'{path} is damaged: the copy fails its check. Run "brickwork check".')
    packed = _private(work / 'move.zip')
    with open(packed, 'r+b') as file:
        with zipfile.ZipFile(file, 'w', zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            for member, name in members:
                archive.write(member, name)
    if packed.stat().st_size > PACKED_LIMIT:
        raise _too_large('the zip file', PACKED_LIMIT)
    swap.fsync(packed)
    return packed


def _place(finished, target):
    """Give the finished file its final name without replacing a file. The name in the working folder goes away with that folder."""
    exists = f'{target} exists already; nothing was written'
    try:
        os.link(finished, target)
    except FileExistsError:
        raise MoveRefused(exists) from None
    except OSError:
        # No hard links here (some network shares): check, then rename. The race that is left: a file that another process creates
        # under exactly this name between the two lines is replaced.
        if os.path.lexists(target):
            raise MoveRefused(exists) from None
        os.rename(finished, target)


def export(path, folder, catalogue=None, output=None):
    """Write the move file of the collection at `path` and return its path. It works while the app runs.

    `output` is a full file path the user chose; without it the file goes into `folder` under its own name."""
    path = Path(path)
    catalogue = Path(catalogue) if catalogue is not None else catalogue_path(path)
    target = Path(output) if output is not None else Path(folder) / file_name()
    if not path.is_file():
        raise MoveRefused(f'There is no collection at {path}')
    if os.path.lexists(target):
        raise MoveRefused(f'{target} exists already; nothing was written')
    try:
        with _work_folder(target.parent) as work:
            _place(_build(path, catalogue, target.parent, work), target)
    except STORE_ERRORS as error:
        raise MoveRefused(str(error)) from None
    except (sqlite3.Error, OSError) as error:
        raise MoveRefused(f'The move file could not be written ({error})') from None
    with suppress(OSError):                                   # the file is in place: this does not make the export a failed one
        swap.fsync(target.parent, directory=True)
    return target


# ---------- check ----------

def _room(folder, name, wanted):
    free = shutil.disk_usage(folder).free
    if free < wanted + backup_file.RESERVE:
        raise MoveRefused(f'{name}: not enough free space in {folder}: {(wanted + backup_file.RESERVE) // 1_000_000 + 1} MB are needed, '
                          f'{free // 1_000_000} MB are free')


def _stream(read, target, name, limit):
    """Write what `read` gives into the new private file `target`, counting the bytes that really come out."""
    total = 0
    with open(_private(target), 'r+b') as out:
        while True:
            _room(target.parent, name, CHUNK)
            chunk = read(CHUNK)
            if not chunk:
                return target
            total += len(chunk)
            if total > limit:
                raise MoveRefused(f'{name}: is too large')
            out.write(chunk)


def _check_end(file, size, name):
    """Judge the end of a zip before `zipfile` reads its directory: no comment, at most two entries, a small directory, one disk.

    A zip64 locator is looked at whenever there is one, because `zipfile` then believes the zip64 record and not the end record."""
    damaged = MoveRefused(f'{name}: is damaged, or something was added after its end')
    if size < 22:
        raise damaged
    end = size - 22
    file.seek(end)
    signature, disk, start_disk, here, total, length, offset, comment = struct.unpack('<4s4H2LH', file.read(22))
    if signature != b'PK\x05\x06' or comment:
        raise damaged
    locator = b''
    if end >= 20:
        file.seek(end - 20)
        locator = file.read(20)
    if locator.startswith(b'PK\x06\x07'):
        _, record_disk, record_at, disks = struct.unpack('<4sLQL', locator)
        end -= 20 + 56
        if end < 0 or record_disk != 0 or disks != 1 or record_at != end:
            raise damaged
        file.seek(end)
        signature, record_size, _, _, disk64, start64, here64, total64, length64, offset64 = struct.unpack('<4sQ2H2L4Q', file.read(56))
        if signature != b'PK\x06\x06' or record_size != 44:
            raise damaged
        # A field of the end record either holds the same number or says "look in the zip64 record".
        for short, long, marker in ((disk, disk64, 0xFFFF), (start_disk, start64, 0xFFFF), (here, here64, 0xFFFF),
                                    (total, total64, 0xFFFF), (length, length64, 0xFFFFFFFF), (offset, offset64, 0xFFFFFFFF)):
            if short not in (long, marker):
                raise damaged
        disk, start_disk, here, total, length, offset = disk64, start64, here64, total64, length64, offset64
    if disk or start_disk or here != total:
        raise damaged
    if total > 2:
        raise MoveRefused(f'{name}: holds other files')
    if length > DIRECTORY_LIMIT or offset + length != end:
        raise damaged


def _members(archive, name):
    """The members of a move file, or the refusal."""
    found = archive.infolist()
    names = [info.filename for info in found]
    if len(found) > 2 or any(info.filename not in (COLLECTION, CATALOGUE) or info.orig_filename != info.filename for info in found):
        raise MoveRefused(f'{name}: holds other files')
    if len(set(names)) != len(names):
        raise MoveRefused(f'{name}: holds the same file twice')
    if COLLECTION not in names:
        raise MoveRefused(f'{name}: has no {COLLECTION}')
    for info in found:
        mode = info.external_attr >> 16
        if info.flag_bits & 1:
            raise MoveRefused(f'{name}: is encrypted')
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise MoveRefused(f'{name}: is packed in a way Brick Work does not use')
        if mode and not stat.S_ISREG(mode):
            raise MoveRefused(f'{name}: holds a link or a folder in place of a database')
    return found


def _unzip(file, size, work, name):
    """Stream the members into our own files. Returns (collection copy, catalogue copy or None)."""
    try:
        _check_end(file, size, name)
        file.seek(0)
        with zipfile.ZipFile(file) as archive:
            found = _members(archive, name)
            if any(info.file_size > UNPACKED_LIMIT for info in found):
                raise MoveRefused(f'{name}: is too large')
            sizes = {info.filename: info.file_size for info in found}
            _room(work, name, 2 * sizes[COLLECTION] + (1 + INDEX_ROOM) * sizes.get(CATALOGUE, 0))
            targets = {COLLECTION: work / 'raw.db', CATALOGUE: work / CATALOGUE}
            for info in found:
                with archive.open(info) as member:
                    _stream(member.read, targets[info.filename], name, UNPACKED_LIMIT)
    except MoveRefused:
        raise
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, struct.error, ValueError) as error:
        raise MoveRefused(f'{name}: is damaged ({error})') from None
    return targets[COLLECTION], targets[CATALOGUE] if len(found) == 2 else None


def _closed(source, name):
    """A bare database with a log beside it is not the whole database."""
    for suffix in ('-wal', '-journal'):
        try:
            size = os.stat(str(source) + suffix).st_size
        except FileNotFoundError:
            continue
        if size:
            raise MoveRefused(f"{name}: this database was not closed: stop the app that uses it, or make a move file with "
                              "'brickwork move export'")


def _take(source, work, name):
    """Copy what is in `source` into `work`, reading from one descriptor only. Returns (collection copy, catalogue copy or None)."""
    try:
        descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as error:
        raise MoveRefused(f'{name}: cannot be opened, or is a link ({error.strerror})') from None
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise MoveRefused(f'{name}: is not a file')
        file = os.fdopen(descriptor, 'rb')
    except BaseException:
        os.close(descriptor)
        raise
    with file:
        if info.st_size > PACKED_LIMIT:
            raise MoveRefused(f'{name}: is too large')
        header = file.read(16)
        file.seek(0)
        if header == SQLITE_HEADER:
            _closed(source, name)
            _room(work, name, 2 * info.st_size)
            copy = _stream(file.read, work / 'raw.db', name, PACKED_LIMIT)
            _closed(source, name)
            return copy, None
        if header.startswith(ZIP_HEADER):
            return _unzip(file, info.st_size, work, name)
    raise MoveRefused(f'{name}: is not a move file and not a Brick Work database')


def _collection(raw, clean, name):
    """Judge the copy of the collection and write the clean one. Returns its schema version."""
    with closing(untrusted.open_private(raw)) as db:
        version = untrusted.check_collection(db)
        needles = _stored_secrets(db)
        try:
            _clean_copy(db, raw, clean)
        except MoveRefused as error:
            raise MoveRefused(f'{name}: {error}') from None
    backup_file.remove_part(raw)
    if _holds(clean, needles):
        raise untrusted.Untrusted('still holds a key or a token after cleaning, so it is not used')
    return version


def _facts(db):
    tables = {r[0] for r in db.execute("SELECT name FROM main.sqlite_master WHERE type='table'")}
    return {fact: db.execute(f'SELECT count(*) FROM main.{table} WHERE {where}').fetchone()[0]
            for fact, table, where in FACTS if table in tables}


def _catalogue(catalogue, name):
    _room(catalogue.parent, name, INDEX_ROOM * catalogue.stat().st_size)     # the real size: the new search index is made in this copy
    try:
        with closing(untrusted.open_private(catalogue)) as db:
            untrusted.check_catalogue(db)
            db.execute('PRAGMA journal_mode=DELETE')
    except untrusted.Untrusted as error:
        raise MoveRefused(f'{name}: the catalogue in this file {error}') from None


def _pair(db, catalogue, name):
    db.execute('ATTACH DATABASE ? AS catalogue', (catalogue.resolve().as_uri() + '?mode=ro',))
    try:
        store4_connect.check_compatible(db, 'the catalogue in this file',
                                        'make the move file again, with the catalogue that belongs to this collection')
    except (CatalogueError, CatalogueMismatch) as error:
        raise MoveRefused(f'{name}: {error}') from None


def check(source, work):
    """Judge a move file or a bare collection and write clean private copies into `work`, our empty folder. `source` is never changed.

    Every refusal is a `MoveRefused` that starts with the file's name. The caller removes `work`, also after a refusal."""
    source, work = Path(source), Path(work)
    name = source.name
    try:
        raw, catalogue = _take(source, work, name)
        clean = work / COLLECTION
        version = _collection(raw, clean, name)
        if catalogue is not None:
            _catalogue(catalogue, name)
        warnings = []
        with closing(untrusted.open_private(clean)) as db:
            if not _quick_check(db):
                raise untrusted.Untrusted('is damaged: the cleaned copy fails its check')
            broken = len(db.execute('PRAGMA main.foreign_key_check').fetchall())
            if broken:
                warnings.append(f'{broken} references point to rows that are not there (foreign key check). They stay as they are.')
            facts = _facts(db)
            if catalogue is not None:
                _pair(db, catalogue, name)
    except MoveRefused:
        raise
    except untrusted.Untrusted as error:
        raise MoveRefused(f'{name} {error}') from None
    except (sqlite3.Error, ValueError, TypeError) as error:
        if isinstance(error, sqlite3.Error) and untrusted.disk_failed(error):
            raise MoveRefused(f'{name}: the disk is full or cannot be written ({error}). The file was not judged.') from None
        raise MoveRefused(f'{name}: is damaged ({error})') from None
    except OSError as error:
        raise MoveRefused(f'{name}: could not be read or copied ({error})') from None
    return Checked(clean, catalogue, version, catalogue is None, warnings, facts)


def inspect(source, folder):
    """`check` in a private folder inside `folder` that is removed again: what the command line and a later screen show."""
    made = False
    try:
        with _work_folder(folder) as work:
            made = True
            found = check(source, work)
            return dict(file=str(source), schema_version=found.version, catalogue='missing' if found.needs_catalogue else 'included',
                        needs_catalogue_rebuild=found.needs_catalogue, warnings=found.warnings, facts=found.facts,
                        collection_bytes=found.collection.stat().st_size,
                        catalogue_bytes=0 if found.catalogue is None else found.catalogue.stat().st_size)
    except OSError as error:
        if made:
            raise
        raise MoveRefused(f'{Path(source).name}: no working folder can be made in {folder} ({error.strerror})') from None
