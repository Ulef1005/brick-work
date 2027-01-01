"""Open and judge a database file that came from outside.

The file is only ever a private copy of ours. Before its schema is known to hold no code we did not write, only its `meta` table is read,
and that only after it is known that there is no view and no other virtual table than ours."""
from contextlib import closing
from functools import lru_cache, wraps
from pathlib import Path
import re
import sqlite3

from .connect import CATALOGUE_VERSION, HERE, SCHEMA_VERSION, UPGRADES, _meta, _newer, check_ids_never_reused
from .errors import StaleSchema

LAYOUT = 'does not have the Brick Work database layout'
_CREATE = {'table': ('CREATE TABLE ',), 'index': ('CREATE INDEX ', 'CREATE UNIQUE INDEX '), 'trigger': ('CREATE TRIGGER ',)}
_SHADOWS = frozenset('item_fts_' + suffix for suffix in ('data', 'idx', 'content', 'docsize', 'config'))
# Quoted text, comments, words and single signs: comments and white space do not change what a statement does.
_TOKEN = re.compile(r"""'[^']*(?:''[^']*)*'|"[^"]*(?:""[^"]*)*"|`[^`]*`|\[[^\]]*\]|--[^\n]*|/\*.*?(?:\*/|\Z)|\w+|\S""",
                    re.ASCII | re.DOTALL)


class Untrusted(Exception):
    """The refusal of a file from outside; its text is shown to the user, after the file's name."""


def open_private(path):
    """Open our private copy of a file from outside, with everything off that lets a file's schema run code."""
    db = sqlite3.connect(Path(path).resolve().as_uri(), uri=True, isolation_level=None)     # a URI, so that ATTACH takes `?mode=ro`
    try:
        db.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
        db.setconfig(sqlite3.SQLITE_DBCONFIG_TRUSTED_SCHEMA, False)
        db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER, False)
        db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_VIEW, False)
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA cell_size_check=ON')
        db.execute('PRAGMA mmap_size=0')
    except BaseException:
        db.close()
        raise
    return db


def disk_failed(error):
    """True when an `sqlite3.Error` is about the disk (full, not readable or not writable) and not about the file."""
    code = getattr(error, 'sqlite_errorcode', None)            # the low byte is the primary result code
    return code is not None and code & 0xFF in (sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_CANTOPEN)


def _judged(function):
    """A file that SQLite cannot read is a refusal like any other, never a bare database error. A failure of the disk is not about the
    file and goes through unchanged."""
    @wraps(function)
    def run(db):
        try:
            return function(db)
        except sqlite3.DatabaseError as error:
            if disk_failed(error):
                raise
            if 'not a database' in str(error):
                raise Untrusted('is not a readable database') from None
            raise Untrusted(f'is damaged: {error}') from None
    return run


def _words(sql):
    return tuple(token for token in _TOKEN.findall(sql or '') if not token.startswith(('--', '/*')))


def _virtual(sql):
    return tuple(word.upper() for word in _words(sql)[:2]) == ('CREATE', 'VIRTUAL')


def _objects(db):
    """{(type, name): (table, sql)} without SQLite's own tables and automatic indexes. A trigger or a written index is never skipped."""
    return {(kind, name): (table, sql)
            for kind, name, table, sql in db.execute('SELECT type, name, tbl_name, sql FROM main.sqlite_master')
            if not (name.startswith('sqlite_') and (kind == 'table' or (kind == 'index' and sql is None)))}


def _parts(name, sql):
    """The parts of a CREATE TABLE statement: (the columns and constraints between the outer brackets, sorted, and the words after them).

    A part is a tuple of words; the parts are split at the commas of depth 1.
    Sorted and not a set: order does not count, a doubled part does."""
    words = _words(sql)
    depth, parts, part = 0, [], []
    for at, word in enumerate(words):
        if word == ')':
            depth -= 1
            if depth == 0:
                return tuple(sorted([*parts, tuple(part)])), words[at + 1:]
        if depth > 0:
            if word == ',' and depth == 1:
                parts.append(tuple(part))
                part = []
            else:
                part.append(word)
        if word == '(':
            depth += 1
    raise Untrusted(f'{LAYOUT} (table {name})')


def _table_shape(db, name, sql):
    """Columns, foreign keys, the parts of the statement and what SQLite says about WITHOUT ROWID and STRICT, without positions: an upgraded
    table has the same ones as a fresh one in another order and text.

    The parts are compared as words, because a CHECK, a collation, a conflict rule or a generated expression shows only there. So a file
    that somebody changed by hand is refused."""
    quoted = name.replace('"', '""')
    columns = frozenset(tuple(row[1:]) for row in db.execute(f'PRAGMA main.table_xinfo("{quoted}")'))
    keys = {}
    for row in db.execute(f'PRAGMA main.foreign_key_list("{quoted}")'):
        keys.setdefault(row[0], []).append(tuple(row[1:]))
    options = tuple(tuple(row)[4:6] for row in db.execute(f'PRAGMA main.table_list("{quoted}")'))       # wr, strict
    return columns, tuple(sorted((tuple(key) for key in keys.values()), key=repr)), _parts(name, sql), options


def _shape(db):
    return {key: _table_shape(db, key[1], sql) if key[0] == 'table' else (table, _words(sql))
            for key, (table, sql) in _objects(db).items()}


@lru_cache(maxsize=1)
def _fresh_collection():
    with closing(sqlite3.connect(':memory:')) as db:
        db.executescript('BEGIN;\n' + (HERE / 'brickwork.sql').read_text() + '\nCOMMIT;')
        return _shape(db)


@lru_cache(maxsize=1)
def _fresh_catalogue():
    with closing(sqlite3.connect(':memory:')) as db:
        db.executescript('BEGIN;\n' + (HERE / 'catalogue.sql').read_text() + '\nCOMMIT;')
        return {key: (table, _words(sql)) for key, (table, sql) in _objects(db).items()}


@lru_cache(maxsize=1)
def _search_index_sql():
    """Our own statement of the search index, as `catalogue.sql` makes it."""
    with closing(sqlite3.connect(':memory:')) as db:
        db.executescript('BEGIN;\n' + (HERE / 'catalogue.sql').read_text() + '\nCOMMIT;')
        return db.execute("SELECT sql FROM main.sqlite_master WHERE type='table' AND name='item_fts'").fetchone()[0]


def _reset_search_index(db):
    """Give the stored parts of the file's index the content of an empty one, so that SQLite can open it in order to drop it.

    An index whose structure or settings are damaged cannot even be dropped: SQLite 3.46 refuses a bad structure, every version bad
    settings. The defensive mode is off for these fixed statements of ours only; they write to plain tables and run nothing of the file."""
    with closing(sqlite3.connect(':memory:')) as empty:
        empty.execute(_search_index_sql())
        rows = {table: empty.execute(f'SELECT * FROM {table}').fetchall() for table in ('item_fts_data', 'item_fts_config')}
    db.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, False)
    try:
        for table, content in rows.items():
            db.execute(f'DELETE FROM main.{table}')
            for row in content:
                db.execute(f"INSERT INTO main.{table} VALUES({', '.join('?' * len(row))})", row)
    finally:
        db.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)


def _new_search_index(db):
    """Replace the search index of a catalogue by one that we fill from its items.

    What the index of a file from outside holds can say other things than the items do, and the integrity check and 'rebuild' of FTS5 only
    compare or rebuild from `item_fts_content`, which is from the file too. So the index is always dropped and made new from our own
    statement."""
    from .layers import FTS_INSERT                    # not at the top: layers imports a lot
    db.execute('BEGIN')
    try:
        _reset_search_index(db)
        db.execute('DROP TABLE main.item_fts')
        if any(name in _SHADOWS for (name,) in db.execute('SELECT name FROM main.sqlite_master')):
            raise Untrusted(f'{LAYOUT} (a part of the search index is left over)')
        db.execute(_search_index_sql())
        db.execute(FTS_INSERT)
        db.execute('COMMIT')
    except BaseException:
        if db.in_transaction:
            db.execute('ROLLBACK')
        raise


def _no_reading(action, *_):
    """While the file's own statements run: no other file, and no SELECT (so `CREATE TABLE ... AS SELECT` cannot run)."""
    return sqlite3.SQLITE_DENY if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_SELECT) else sqlite3.SQLITE_OK


def _names(objects):
    return {(kind, name, table) for (kind, name), (table, _) in objects.items()}


def _replayed(objects, version):
    """The shape the file's own schema has after the upgrade steps, built in memory from its statements: no row of the file is involved."""
    with closing(sqlite3.connect(':memory:', isolation_level=None)) as db:
        db.setconfig(sqlite3.SQLITE_DBCONFIG_TRUSTED_SCHEMA, False)
        db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER, False)        # a step that writes must not run a trigger of the file
        try:
            db.set_authorizer(_no_reading)
            for wanted in ('table', 'index', 'trigger'):
                for (kind, name), (_, sql) in objects.items():
                    if kind != wanted:
                        continue
                    if not (sql or '').startswith(_CREATE[kind]):
                        raise Untrusted(f'{LAYOUT} ({kind} {name})')
                    db.execute(sql)
            db.set_authorizer(None)
            if _names(_objects(db)) != _names(objects):
                raise Untrusted(f'{LAYOUT} (its schema names do not match its statements)')
            while version != SCHEMA_VERSION:
                version, statements = UPGRADES[version]
                for statement in statements:
                    db.execute(statement)
            return _shape(db)
        except sqlite3.Error as error:
            raise Untrusted(f'{LAYOUT} ({error})') from None


def _integrity(db):
    found = db.execute('PRAGMA main.integrity_check').fetchall()
    if [tuple(row) for row in found] != [('ok',)]:
        raise Untrusted(f'is damaged: {found[0][0] if found else "the integrity check gave no answer"}')


@_judged
def check_collection(db):
    """The schema version of a collection from outside, or `Untrusted`.

    The order matters: first it is known that there is no view and no virtual table, then `meta` is read for the version that the replay
    needs. No other row is read before the schema comparison."""
    objects = _objects(db)
    for (kind, name), (_, sql) in objects.items():
        if kind == 'view':
            raise Untrusted(f'holds a view ({name}), which a Brick Work collection never has')
        if _virtual(sql):
            raise Untrusted(f'holds a virtual table ({name}), which a Brick Work collection never has')
        if kind not in _CREATE:
            raise Untrusted(f'{LAYOUT} ({kind} {name})')
    version = (_meta(db) or {}).get('schema_version')
    if version is None:
        raise Untrusted('is not a Brick Work collection, or older than version 0.6.0')
    if version != SCHEMA_VERSION and version not in UPGRADES:
        if _newer(version):
            raise Untrusted(f'was made by a newer Brick Work (schema {version}); update this Brick Work first')
        raise Untrusted(f'has an unknown schema version ({version!r})')
    found, fresh = _replayed(objects, version), _fresh_collection()
    differing = sorted(key for key in found.keys() | fresh.keys() if found.get(key) != fresh.get(key))
    if differing:
        raise Untrusted(f'{LAYOUT} (differs in: {", ".join(" ".join(key) for key in differing[:3])})')
    try:
        check_ids_never_reused(db, 'this file')
    except StaleSchema:
        raise Untrusted('was made by a Brick Work before its first release and cannot be used') from None
    _integrity(db)
    return version


@_judged
def check_catalogue(db):
    """Judge a catalogue from outside, or raise `Untrusted`: only what `catalogue.sql` makes, and an older one may lack the LDraw tables
    and `set_fact`.

    It also replaces the search index of the file (`_new_search_index`), so `db` is changed."""
    objects, fresh = _objects(db), _fresh_catalogue()
    for (kind, name), (_, sql) in objects.items():
        if kind in ('view', 'trigger'):
            raise Untrusted(f'holds a {kind} ({name}), which a Brick Work catalogue never has')
        if _virtual(sql) and (fresh.get((kind, name)) or (None, None))[1] != _words(sql):
            raise Untrusted(f'holds another virtual table ({name}) than a Brick Work catalogue has')
    version = (_meta(db) or {}).get('schema_version')
    if version != CATALOGUE_VERSION:
        raise Untrusted(f'is not a Brick Work catalogue ({CATALOGUE_VERSION})')
    for key, (table, sql) in objects.items():
        if key[0] == 'table' and key[1] in _SHADOWS:                # another SQLite writes the tables of the search index differently
            same = key in fresh and (sql or '').startswith(_CREATE['table'])
        else:
            same = fresh.get(key) == (table, _words(sql))
        if not same:
            raise Untrusted(f'{LAYOUT} (differs in: {" ".join(key)})')
    missing = sorted(key for key, (table, _) in fresh.items() if key not in objects and table != 'set_fact' and not table.startswith('ldraw_'))
    if missing:
        raise Untrusted(f'{LAYOUT} (missing: {", ".join(" ".join(key) for key in missing[:3])})')
    _new_search_index(db)
    _integrity(db)
