"""Stored BrickLink price replies without `data.price_detail` (#1757): the rule for new replies, and the one-time trim of old ones.

The trim removes two things only: `data.price_detail` of price replies, and older successful replies of the same price key `(kind, key)`.
It makes and proves a backup first, never deletes a finished one, and commits in batches, so a killed run is finished by the next one.
The state is `price_trim` in `main.meta`: absent, `backed_up`, `trimmed` (VACUUM still to do) or `done`."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from fnmatch import fnmatchcase
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys

from . import swap
from .connect import SCHEMA_VERSION, UPGRADES, _meta, _newer, _uri, connect, now
from .errors import BuildBusy, CatalogueError, CatalogueMismatch, SchemaMismatch, StaleSchema, Unsupported, UpgradeFailed

PRICE_SQL = "source='bricklink' AND kind GLOB '/items/*/*/price'"
BATCH = 200
RESERVE = 64 * 1024 * 1024                              # bytes that stay free on the disk beside a backup or a VACUUM
MARK = '.before-price-trim-'
STAMP = '%Y%m%dT%H%M%S%fZ'
PART = re.compile(r'\d{8}T\d{12}Z\.part(-journal|-wal|-shm)?')      # an unfinished backup and its side files: the whole name after MARK
DAMAGED = 3                                             # exit status of VACUUM_CODE for SQLITE_CORRUPT (11) or SQLITE_NOTADB (26)
# SQLite may read SQLITE_TMPDIR only when it loads, so VACUUM runs in a process of its own. A failure is its last line on stderr.
VACUUM_CODE = f'''
import sqlite3, sys
try:
    db = sqlite3.connect(sys.argv[1], isolation_level=None)
    db.execute('VACUUM')
    busy = db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0]
    db.close()
except sqlite3.Error as error:
    if (getattr(error, 'sqlite_errorcode', 0) & 0xff) in (11, 26):
        print(error, file=sys.stderr)
        sys.exit({DAMAGED})
    sys.exit(str(error))
if busy:
    sys.exit('another process is using the collection')
'''
REFUSED = (sqlite3.Error, OSError, CatalogueError, CatalogueMismatch, SchemaMismatch, StaleSchema, Unsupported, UpgradeFailed)
# The newer reply is looked for again in the deleting transaction: a reply received again since the ids were read is never lost.
DELETE_SQL = f'''DELETE FROM main.source_record WHERE id=? AND {PRICE_SQL} AND status='success' AND EXISTS(
    SELECT 1 FROM main.source_record AS n WHERE n.source=source_record.source AND n.kind=source_record.kind AND n.key=source_record.key
    AND n.status='success' AND (n.fetched_at, n.id) > (source_record.fetched_at, source_record.id))'''


class TrimError(Exception):
    """The trim was refused or stopped; the text says why."""


def _point(name):
    """A named moment of the trim; tests stop the process here."""


def _free(folder):
    return shutil.disk_usage(folder).free


# ---------- the rule, also used by the write path ----------

def is_price(source, kind):
    """`PRICE_SQL` in Python."""
    return source == 'bricklink' and fnmatchcase(kind, '/items/*/*/price')


def strip_detail(text):
    """The reply without `data.price_detail`; any other text is returned unchanged. The one definition of the trim."""
    try:
        reply = json.loads(text)
    except (ValueError, RecursionError):
        return text
    if not isinstance(reply, dict) or not isinstance(reply.get('data'), dict) or 'price_detail' not in reply['data']:
        return text
    del reply['data']['price_detail']
    short = json.dumps(reply, separators=(',', ':'), ensure_ascii=False)
    try:
        short.encode()
    except UnicodeEncodeError:                          # a lone surrogate can only be stored escaped
        return json.dumps(reply, separators=(',', ':'))
    return short


def state(db):
    row = db.execute("SELECT value FROM main.meta WHERE key='price_trim'").fetchone()
    return row[0] if row else None


def may_delete(db):
    """True when the old data is trimmed: from then on a new reply replaces the older ones of its price key."""
    return state(db) in ('trimmed', 'done')


# ---------- the backup ----------

def _reader(path):
    return sqlite3.connect(_uri(path, 'ro'), uri=True, isolation_level=None)


def _beside(path):
    return [p for p in path.parent.iterdir() if p.name.startswith(path.name + MARK)]


def _is_part(file):
    return bool(PART.fullmatch(file.name.rsplit(MARK, 1)[-1]))


def _remove_part(part):
    for suffix in ('', '-journal', '-wal', '-shm'):
        part.with_name(part.name + suffix).unlink(missing_ok=True)


def _recorded(path, meta):
    """The backup named in meta, when the file is still there."""
    name = meta.get('price_trim_backup')
    return path.with_name(name) if name and path.with_name(name).is_file() else None


def _backups(path, meta):
    """The finished backups to try: the recorded one, then the others, newest first."""
    first = _recorded(path, meta)
    others = sorted((p for p in _beside(path) if p != first and not _is_part(p) and not p.name.endswith(('-journal', '-wal', '-shm'))), reverse=True)
    return ([first] if first else []) + others


def _taken_at(backup):
    """When the backup was started, from its name, as a stored stamp; None for a name that does not say."""
    try:
        return datetime.strptime(backup.name.rsplit(MARK, 1)[-1], STAMP).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'
    except ValueError:
        return None


def _size(db, sql):
    return db.execute('PRAGMA main.' + sql).fetchone()[0]


def _back_up(path):
    """A checked copy of the collection as one file beside it; it gets its final name only when it is complete and on the disk."""
    final = path.with_name(path.name + MARK + datetime.now(timezone.utc).strftime(STAMP))
    part = final.with_name(final.name + '.part')
    wal = path.with_name(path.name + '-wal')
    with closing(_reader(path)) as source:
        needed = _size(source, 'page_count') * _size(source, 'page_size') + (wal.stat().st_size if wal.exists() else 0) + RESERVE
        free = _free(path.parent)
        if free < needed:
            raise TrimError(f'the backup needs {needed} bytes free in {path.parent}, but only {free} are free; nothing was deleted')
        try:
            os.close(os.open(part, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            with closing(sqlite3.connect(part)) as copy:
                source.backup(copy)
                if copy.execute('PRAGMA journal_mode=DELETE').fetchone()[0] != 'delete':
                    raise TrimError('the backup could not be made one self-contained file; nothing was deleted')
                verdict = copy.execute('PRAGMA integrity_check').fetchall()
                if verdict != [('ok',)]:
                    raise TrimError(f'the backup fails its integrity check ({verdict[0][0]}); nothing was deleted')
            _point('backup_part')
            swap.fsync(part)
            os.rename(part, final)
            swap.fsync(path.parent, directory=True)
        except BaseException:
            _remove_part(part)
            raise
    _point('backup_done')
    return final


def _in_backup(db, row_id, at):
    """Is the row in the attached backup as it is now? A row written after the backup (`at`) by the new write path need not be."""
    if db.execute('''SELECT count(*) FROM main.source_record AS m JOIN saved.source_record AS b ON b.id=m.id AND b.digest=m.digest
                     AND b.payload=m.payload WHERE m.id=?''', (row_id,)).fetchone()[0]:
        return True
    return at is not None and bool(db.execute("SELECT count(*) FROM main.source_record WHERE id=? AND fetched_at>? AND instr(payload, 'price_detail')=0",
                                              (row_id, at)).fetchone()[0])


def _proves(db, backup, work):
    """True when `backup` can be read and holds every row that `work` deletes or strips."""
    try:
        db.execute('ATTACH DATABASE ? AS saved', (_uri(backup, 'ro'),))
    except sqlite3.Error:
        return False
    try:
        if [r[0] for r in db.execute('PRAGMA saved.quick_check').fetchall()] != ['ok']:
            return False
        at = _taken_at(backup)
        return all(_in_backup(db, row_id, at) for ids in work for row_id in ids)
    except sqlite3.Error:
        return False
    finally:
        db.execute('DETACH DATABASE saved')


# ---------- the trim ----------

@contextmanager
def _transaction(db):
    db.execute('BEGIN IMMEDIATE')
    try:
        yield
        db.execute('COMMIT')
    except BaseException:
        if db.in_transaction:                           # SQLite may have rolled back already (a full disk): keep the real error
            db.execute('ROLLBACK')
        raise


def _set(db, **values):
    with _transaction(db):
        db.executemany('INSERT OR REPLACE INTO main.meta(key, value) VALUES(?, ?)', list(values.items()))


def _work(db):
    """The ids to delete (successful price replies that are not the newest of their price key) and the ids to strip."""
    delete = [r[0] for r in db.execute(f'''SELECT id FROM (SELECT id, row_number() OVER (PARTITION BY kind, key ORDER BY fetched_at DESC, id DESC) AS place
                                           FROM main.source_record WHERE {PRICE_SQL} AND status='success') WHERE place>1 ORDER BY id''')]
    gone = set(delete)
    strip = [r[0] for r in db.execute(f"SELECT id, payload FROM main.source_record WHERE {PRICE_SQL} AND instr(payload, 'price_detail')>0 ORDER BY id")
             if r[0] not in gone and strip_detail(r[1]) != r[1]]
    return delete, strip


def _batches(ids):
    return (ids[i:i + BATCH] for i in range(0, len(ids), BATCH))


def _trim(db, delete, strip):
    db.execute('PRAGMA secure_delete=OFF').fetchall()
    for ids in _batches(delete):
        with _transaction(db):
            db.executemany(DELETE_SQL, [(i,) for i in ids])
        _point('batch')
    for ids in _batches(strip):
        with _transaction(db):
            for i in ids:
                text = strip_detail(db.execute('SELECT payload FROM main.source_record WHERE id=?', (i,)).fetchone()[0])
                db.execute('UPDATE main.source_record SET payload=?, bytes=? WHERE id=?', (text, len(text.encode()), i))
        _point('batch')


def _vacuum_child(path, lock):
    """VACUUM and empty the `-wal` file in a child process whose temporary file goes beside the database; returns None, or its error in one line.
    A damaged database raises `TrimError`: trying again cannot help.
    The child inherits `lock`'s descriptor so the trim lock stays held if the parent is killed while VACUUM runs."""
    try:
        child = subprocess.run([sys.executable, '-I', '-c', VACUUM_CODE, str(path)], env=dict(os.environ, SQLITE_TMPDIR=str(path.parent)),
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, errors='replace', pass_fds=(lock.fileno(),))
    except OSError as error:
        return str(error)
    if child.returncode == 0:
        return None
    text = (child.stderr.strip().splitlines() or [f'VACUUM ended with exit status {child.returncode}'])[-1]
    if child.returncode == DAMAGED:
        raise TrimError(f'the collection {path} is damaged ({text}); the price replies are trimmed, '
                        'but the file could not be made smaller; restore a backup of the collection')
    return text


def _vacuum(path, lock):
    """Give the freed space back and set the state `done`; returns None, or why it has to be tried again; a damaged database raises `TrimError`."""
    try:
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            needed = 2 * (_size(db, 'page_count') - _size(db, 'freelist_count')) * _size(db, 'page_size') + RESERVE
        free = _free(path.parent)
        if free < needed:
            return f'it needs {needed} bytes free in {path.parent}, but only {free} are free'
        problem = _vacuum_child(path, lock)
        if problem:
            return problem
        _point('vacuumed')
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            _set(db, price_trim='done')
    except sqlite3.OperationalError as error:
        return str(error)
    return None


def _result(status, message, backup=None):
    return dict(status=status, message=message, backup=str(backup) if backup else None, backup_bytes=backup.stat().st_size if backup else None)


def run(path, catalogue):
    """Trim the stored price replies of the collection at `path`, or finish a trim that was stopped. Returns `status` (`done`, `trimmed`,
    `nothing` or `missing`), `message`, `backup` and `backup_bytes`; raises `TrimError`."""
    path = Path(path).absolute()
    if not path.is_file():
        return _result('missing', f'There is no collection at {path}; nothing to trim.')
    try:
        with swap.build_lock(path.with_name(path.name + '.price-trim')) as lock:
            return _run(path, catalogue, lock)
    except BuildBusy:
        raise TrimError(f'another trim is running on {path}; this one changed nothing') from None
    except REFUSED as error:
        raise TrimError(f'the trim of {path} stopped: {error}; run it again when this is solved') from error


def _run(path, catalogue, lock):
    backup, work = None, ((), ())
    with closing(_reader(path)) as db:
        meta = _meta(db) or {}
        version, begun = meta.get('schema_version'), meta.get('price_trim')
        if _newer(version):
            raise TrimError(f'{path} is schema {version}, newer than this image ({SCHEMA_VERSION}); run a newer image')
        if version != SCHEMA_VERSION and version not in UPGRADES:
            raise TrimError(f'{path} is not a Brick Work 4 collection (schema_version={version!r}); nothing was changed')
        if begun == 'done':
            return _result('done', 'The stored price replies are already trimmed.', _recorded(path, meta))
        for part in _beside(path):
            if _is_part(part):
                part.unlink(missing_ok=True)
        if begun != 'trimmed':
            work = _work(db)
            if any(work):
                backup = next((b for b in _backups(path, meta) if _proves(db, b, work)), None)
    if begun != 'trimmed':
        if any(work) and backup is None:
            backup = _back_up(path)                     # before `connect`, which may upgrade the schema
        with closing(connect(path, catalogue)) as db:
            db.isolation_level = None
            if not any(work) and begun != 'backed_up':
                _set(db, price_trim='done')
                return _result('nothing', 'There are no stored price replies to trim.')
            work = _work(db)
            if any(work):
                if backup is None or not _proves(db, backup, work):
                    backup = _back_up(path)
                    if not _proves(db, backup, work):
                        raise TrimError(f'the backup {backup} does not hold every row to trim; no row was changed')
                _set(db, price_trim='backed_up', price_trim_backup=backup.name, price_trim_backup_at=_taken_at(backup) or now())
                _trim(db, *work)
            _set(db, price_trim='trimmed')
        _point('trimmed')
    backup = backup or _recorded(path, meta)
    problem = _vacuum(path, lock)
    if problem:
        return _result('trimmed', f'The stored price replies are trimmed, but the file is not smaller yet: {problem}. The next run tries again.', backup)
    return _result('done', 'The stored price replies are trimmed.', backup)
