"""The move file: one zip with the collection and its catalogue, without API tokens and stored keys. This module writes it and checks it.

It handles a user's only database: in doubt it refuses and changes nothing, and it deletes only what it made itself."""
from contextlib import closing, suppress
from dataclasses import dataclass
from datetime import datetime, timezone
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
CHUNK = 1024 * 1024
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
    """Take the secrets out of the copy `raw` (open as `db`) and write `clean` with VACUUM INTO, so that no freed page comes along."""
    keys.remove_secrets(db)
    db.execute('PRAGMA journal_mode=DELETE')
    _private(clean)
    db.execute('VACUUM INTO ?', (str(clean),))


def _quick_check(db):
    return [tuple(r) for r in db.execute('PRAGMA main.quick_check')] == [('ok',)]


# ---------- export ----------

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


def _snapshot(path, catalogue, folder, work):
    """Copy both databases from one read transaction, so that they are from the same moment. Returns whether there is a catalogue."""
    with closing(store4_connect.connect(path, catalogue, read_only=True)) as db:
        db.execute('BEGIN')
        db.execute('SELECT count(*) FROM main.meta').fetchone()
        attached = store4_connect.has_catalogue(db)
        if attached:
            db.execute('SELECT count(*) FROM catalogue.meta').fetchone()
            store4_connect.check_compatible(db, str(catalogue), store4_connect.FIX_UNCHANGED)
        _room_for_export(db, path, catalogue if attached else None, folder)
        _copy_database(db, work / 'raw.db', 'main')
        _between()
        if attached:
            _copy_database(db, work / CATALOGUE, 'catalogue')
    return attached


def _build(path, catalogue, folder, work):
    """The zip in the working folder."""
    attached = _snapshot(path, catalogue, folder, work)
    raw, clean = work / 'raw.db', work / COLLECTION
    with closing(sqlite3.connect(raw, isolation_level=None)) as db:
        needles = _stored_secrets(db) + [value.encode() for value in known_secrets(db) if value]
        _clean_copy(db, raw, clean)
    raw.unlink()
    members = [(clean, COLLECTION)]
    if attached:
        with closing(sqlite3.connect(work / CATALOGUE, isolation_level=None)) as db:
            db.execute('PRAGMA journal_mode=DELETE')
        members.append((work / CATALOGUE, CATALOGUE))
    for file, _ in members:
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
        work = Path(tempfile.mkdtemp(prefix=PREFIX, dir=target.parent))
        try:
            _place(_build(path, catalogue, target.parent, work), target)
        finally:
            shutil.rmtree(work, ignore_errors=True)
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
            _room(work, name, 2 * sum(info.file_size for info in found))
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


def _collection(raw, clean):
    """Judge the copy of the collection and write the clean one. Returns its schema version."""
    with closing(untrusted.open_private(raw)) as db:
        version = untrusted.check_collection(db)
        needles = _stored_secrets(db)
        _clean_copy(db, raw, clean)
    raw.unlink()
    if _holds(clean, needles):
        raise untrusted.Untrusted('still holds a key or a token after cleaning, so it is not used')
    return version


def _facts(db):
    tables = {r[0] for r in db.execute("SELECT name FROM main.sqlite_master WHERE type='table'")}
    return {fact: db.execute(f'SELECT count(*) FROM main.{table} WHERE {where}').fetchone()[0]
            for fact, table, where in FACTS if table in tables}


def _catalogue(catalogue, name):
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
        version = _collection(raw, clean)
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
        raise MoveRefused(f'{name}: is damaged ({error})') from None
    except OSError as error:
        raise MoveRefused(f'{name}: could not be read or copied ({error})') from None
    return Checked(clean, catalogue, version, catalogue is None, warnings, facts)


def inspect(source, folder):
    """`check` in a private folder inside `folder` that is removed again: what the command line and a later screen show."""
    try:
        work = Path(tempfile.mkdtemp(prefix=PREFIX, dir=folder))
    except OSError as error:
        raise MoveRefused(f'{Path(source).name}: no working folder can be made in {folder} ({error.strerror})') from None
    try:
        found = check(source, work)
        return dict(file=str(source), schema_version=found.version, catalogue='missing' if found.needs_catalogue else 'included',
                    needs_catalogue_rebuild=found.needs_catalogue, warnings=found.warnings, facts=found.facts,
                    collection_bytes=found.collection.stat().st_size,
                    catalogue_bytes=0 if found.catalogue is None else found.catalogue.stat().st_size)
    finally:
        shutil.rmtree(work, ignore_errors=True)
