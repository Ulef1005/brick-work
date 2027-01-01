"""What a catalogue Rebuild keeps of the file it moved aside: the catalogue data of retired items the collection references (issue
#1745), and the ids of the items and colours of the download, so that saved links still open the same item (issue #1743).

`KeptCatalogue` stands in for `seeds.OldCatalogue` in the builder's helpers and in `Seeds`, but holds only what must be kept, so the
in-place carry logic serves both; ids are looked up one at a time. `used_marks` says which numbers the file has used. Apart from a lack
of memory it is never a reason for a Rebuild to fail: what cannot be kept is logged in one line."""
from contextlib import closing, suppress
from itertools import islice
import logging
from pathlib import Path
import sqlite3

from .bldigest import inventory_digest, inventory_lines, picture_rows
from .connect import CATALOGUE_VERSION, _uri
from .crosscheck import referenced_inventories
from .errors import DumpError
from .seeds import LOCAL_BASE

NO_CATALOGUE = 'there is no present catalogue'
UNREADABLE = 'it cannot be read'
OTHER_SCHEMA = 'it has another schema'
OTHER_PAIR = 'it does not belong to this collection'
UNFIT = 'its data do not fit'
BATCH = 2000                                                  # keys of the download held in Python at a time
LINE_TABLES = ('inventory_part', 'inventory_figure', 'inventory_set')
TEMP_TABLES = (
    'd_item(ns TEXT, key TEXT, PRIMARY KEY(ns, key)) WITHOUT ROWID',               # d_: what the download holds
    'd_color(key TEXT PRIMARY KEY) WITHOUT ROWID',
    'd_theme(id INTEGER PRIMARY KEY)',
    'd_category(id INTEGER PRIMARY KEY)',
    'd_inventory(key TEXT, version INTEGER, PRIMARY KEY(key, version)) WITHOUT ROWID',
    'k_item(id INTEGER PRIMARY KEY, lacked INTEGER NOT NULL)',                     # k_: what is needed of the old file
    'k_inv(id INTEGER PRIMARY KEY)',
    'k_color(id INTEGER PRIMARY KEY)',
)
logger = logging.getLogger(__name__)


def _level(collection):
    """A collection with no Rebrickable item can lose no list, so nothing about it is worth a warning."""
    return logging.INFO if collection is not None and not collection.items else logging.WARNING


def warn_not_kept(reason, exc_info=None, collection=None):
    """The one line of a Rebuild that cannot keep the lists: its message has no path, it may be shown to anyone. The traceback of a
    fault that is not one of our own checks goes with the record, else nobody can find its cause."""
    logger.log(_level(collection), 'The lists of retired sets could not be kept: %s', reason, exc_info=exc_info)


def warn_missing(count, collection=None):
    """The one line for what no source has any more; a number only, as names are the user's own."""
    if count:
        logger.log(_level(collection),
                   '%d entries of the collection could not be kept: neither the download nor the present catalogue has their data', count)


def has_rebrickable_items(collection):
    """Whether a Rebuild without an old file can lose anything. A collection that cannot be read says no: the build names that fault."""
    try:
        with closing(sqlite3.connect(_uri(collection, 'ro'), uri=True)) as db:
            return bool(db.execute("SELECT EXISTS(SELECT 1 FROM item WHERE born_provider='rebrickable' AND origin='catalogue')").fetchone()[0])
    except (sqlite3.Error, OSError):
        return False


class NotKept(Exception):
    """A check of the old file that failed; the message is the reason for the log line."""


def _check_pair(meta, collection):
    """The file with this `meta` has our schema and belongs to `collection`, else NotKept: another file's numbers mean nothing here."""
    if meta.get('schema_version') != CATALOGUE_VERSION:
        raise NotKept(OTHER_SCHEMA)
    mine, bound = meta.get('catalogue_id'), collection.meta.get('catalogue_id')
    if not mine or not bound or mine != bound:
        raise NotKept(OTHER_PAIR)


def _used_mark(db, meta, table):
    """The highest number `table` of the file has used, below LOCAL_BASE: ids from there on belong to the collection. The meta mark and
    the rows are read apart, so that damage to one does not throw away what the other, or the other table, still says."""
    used = mark = 0
    with suppress(sqlite3.Error):
        used = db.execute(f'SELECT max(id) FROM {table} WHERE id<?', (LOCAL_BASE,)).fetchone()[0] or 0
    with suppress(ValueError):
        mark = int(meta.get(f'{table}_high_water') or 0)
    return max(used, mark if mark < LOCAL_BASE else 0)


def used_marks(path, collection):
    """(item mark, colour mark): the highest numbers the file at `path` has used, so that a build starts above them even when its lists
    cannot be used. (0, 0) when the file says nothing about this collection; no log, the line of `open_kept` names the fault."""
    if path is None or collection is None:
        return 0, 0
    try:
        with closing(sqlite3.connect(_uri(Path(path), 'ro'), uri=True)) as db:
            meta = dict(db.execute('SELECT key, value FROM meta').fetchall())
            _check_pair(meta, collection)
            return _used_mark(db, meta, 'item'), _used_mark(db, meta, 'color')
    except (NotKept, sqlite3.Error, OSError, ValueError):
        return 0, 0


def open_kept(path, collection, dump, known_builds, build_id):
    """The stand-in for the file at `path`, or None when it cannot be kept from (then logged). It is opened for a collection with no
    Rebrickable item too, for the ids. A `DumpError` is the download's fault, not the old file's, and is raised."""
    try:
        return KeptCatalogue(path, collection, dump, known_builds, build_id)
    except (DumpError, MemoryError):
        raise
    except NotKept as exc:
        warn_not_kept(str(exc), collection=collection)
    except (sqlite3.DatabaseError, OSError):
        warn_not_kept(UNREADABLE, exc_info=True, collection=collection)
    except Exception:
        warn_not_kept(UNFIT, exc_info=True, collection=collection)
    return None


class KeptCatalogue:
    """The rows of the moved-aside file that a Rebuild must keep, with the attributes of `OldCatalogue` the builder and `Seeds` read.

    `known_builds` are the builds the new file takes over and `build_id` is its new build: a kept row must name one of them."""

    def __init__(self, path, collection, dump, known_builds, build_id):
        self.path = Path(path)
        self._known_builds, self._build_id = known_builds, build_id
        self.db = sqlite3.connect(_uri(self.path, 'ro'), uri=True)
        try:
            self.db.isolation_level = None
            self.db.row_factory = sqlite3.Row
            self.db.execute('PRAGMA temp_store=FILE')
            self.db.execute('BEGIN')                          # one read snapshot for every read, the lines included
            self.meta = dict(self.db.execute('SELECT key, value FROM meta').fetchall())
            _check_pair(self.meta, collection)
            for table in TEMP_TABLES:
                self.db.execute(f'CREATE TEMP TABLE {table}')
            self._read_download(dump)
            self._start(collection)
            self._close_over()
            self._load_rows()
        except BaseException:
            self.db.close()
            raise

    def lines(self, inventory_id):
        """(part lines, figure lines, set lines) of one kept inventory as lists of tuples."""
        return inventory_lines(self.db, inventory_id)

    def pictures(self, *, inventory_id=None, item_id=None):
        """(item, colour, url) in the old ids, of one old inventory's part lines or of one old item."""
        return picture_rows(self.db, inventory_id=inventory_id, item_id=item_id)

    def item_id(self, key):
        """The id the file gave (namespace, born_key), or None: a point lookup, as a real file holds over 105,000 items."""
        found = self.db.execute("SELECT id FROM main.item WHERE born_provider='rebrickable' AND born_namespace=? AND born_key=?",
                                key).fetchone()
        return found[0] if found else None

    def color_id(self, born_key):
        """The id the file gave the colour, or None."""
        found = self.db.execute("SELECT id FROM main.color WHERE born_provider='rebrickable' AND born_key=?", (born_key,)).fetchone()
        return found[0] if found else None

    def close(self):
        self.db.close()

    def _read_download(self, dump):
        """The keys of the download, in batches; its buffers stay for the build's own pass."""
        sources = (
            ('d_item', 'sets', lambda r: ('sets', r[0])),
            ('d_item', 'parts', lambda r: ('parts', r[0])),
            ('d_item', 'minifigs', lambda r: ('minifigs', r[0])),
            ('d_color', 'colors', lambda r: (r[0],)),
            ('d_theme', 'themes', lambda r: (int(r[0]),)),
            ('d_category', 'part_categories', lambda r: (int(r[0]),)),
            ('d_inventory', 'inventories', lambda r: (r[2], int(r[1]))),
        )
        for table, name, key in sources:
            keys = (key(r) for r in dump.rows(name, keep=True))
            try:
                while batch := list(islice(keys, BATCH)):
                    marks = ','.join('?' * len(batch[0]))
                    self.db.executemany(f'INSERT OR IGNORE INTO temp.{table} VALUES({marks})', batch)
            except ValueError as exc:
                raise DumpError(f'the dump holds a value the builder cannot read: {exc}') from exc

    def _start(self, collection):
        """What the collection itself references and the download lacks; `missing` counts what the old file lacks as well."""
        self.missing = 0
        found = {}                                            # collection id -> born key of its catalogue items that a source holds
        for row in collection.items:
            if row.get('merged_into') is None:
                key = (row['born_namespace'], row['born_key'])
                self.db.execute("""INSERT OR IGNORE INTO temp.k_item SELECT id, 1 FROM main.item
                    WHERE born_provider='rebrickable' AND born_namespace=? AND born_key=?
                    AND NOT EXISTS(SELECT 1 FROM temp.d_item WHERE ns=? AND key=?)""", (*key, *key))
                if row['origin'] != 'catalogue':              # a local item never was in a catalogue
                    continue
                if self._holds("""SELECT 1 FROM temp.d_item WHERE ns=? AND key=? UNION ALL SELECT 1 FROM main.item
                                  WHERE born_provider='rebrickable' AND born_namespace=? AND born_key=?""", *key, *key):
                    found[row['id']] = key
                else:
                    self.missing += 1
        with closing(sqlite3.connect(_uri(collection.path, 'ro'), uri=True)) as col:
            wanted = referenced_inventories(col)
        for item_id, version in wanted:                       # a vanished version of an item the download still lists
            self.db.execute("""INSERT OR IGNORE INTO temp.k_inv
                SELECT v.id FROM main.item i CROSS JOIN main.inventory v ON v.item_id=i.id AND v.version=?
                WHERE i.id=? AND EXISTS(SELECT 1 FROM temp.d_item d WHERE d.ns=i.born_namespace AND d.key=i.born_key)
                AND NOT EXISTS(SELECT 1 FROM temp.d_inventory d WHERE d.key=i.born_key AND d.version=v.version)""", (version, item_id))
            if item_id in found and not self._holds(
                    """SELECT 1 FROM temp.d_inventory WHERE key=? AND version=? UNION ALL SELECT 1 FROM main.item i
                       CROSS JOIN main.inventory v ON v.item_id=i.id AND v.version=?
                       WHERE i.born_provider='rebrickable' AND i.born_namespace=? AND i.born_key=?""",
                    found[item_id][1], version, version, *found[item_id]):
                self.missing += 1
        for row in collection.colors:
            if row['origin'] == 'catalogue':
                self.db.execute("""INSERT OR IGNORE INTO temp.k_color SELECT id FROM main.color
                    WHERE born_provider='rebrickable' AND born_key=? AND NOT EXISTS(SELECT 1 FROM temp.d_color WHERE key=?)""",
                                (row['born_key'], row['born_key']))
                if not self._holds("""SELECT 1 FROM temp.d_color WHERE key=? UNION ALL SELECT 1 FROM main.color
                                      WHERE born_provider='rebrickable' AND born_key=?""", row['born_key'], row['born_key']):
                    self.missing += 1

    def _holds(self, query, *args):
        return bool(self.db.execute(f'SELECT EXISTS({query})', args).fetchone()[0])

    def _close_over(self):
        """Add the lists of every lacked item and what the lists name, until nothing is added (a retired figure needs its part list)."""
        named = ('INSERT OR IGNORE INTO temp.k_item '
                 'SELECT i.id, NOT EXISTS(SELECT 1 FROM temp.d_item d WHERE d.ns=i.born_namespace AND d.key=i.born_key) '
                 'FROM temp.k_inv n CROSS JOIN main.{table} l ON l.{column}=n.id CROSS JOIN main.item i ON i.id=l.item_id')
        before, now = None, self._sizes()
        while now != before:
            self.db.execute('INSERT OR IGNORE INTO temp.k_inv SELECT v.id FROM temp.k_item k '
                            'CROSS JOIN main.inventory v ON v.item_id=k.id WHERE k.lacked=1')
            self.db.execute(named.format(table='inventory', column='id'))
            for table in LINE_TABLES:
                self.db.execute(named.format(table=table, column='inventory_id'))
            self.db.execute('INSERT OR IGNORE INTO temp.k_color SELECT l.color_id FROM temp.k_inv n '
                            'CROSS JOIN main.inventory_part l ON l.inventory_id=n.id')
            before, now = now, self._sizes()
        self._check_found()

    def _sizes(self):
        return tuple(self.db.execute(f'SELECT count(*) FROM temp.{table}').fetchone()[0] for table in ('k_item', 'k_inv'))

    def _check_found(self):
        """Every item and colour a kept list names is in the old file."""
        for table, column in (('inventory', 'id'), *((t, 'inventory_id') for t in LINE_TABLES)):
            if self.db.execute(f'SELECT 1 FROM temp.k_inv n CROSS JOIN main.{table} l ON l.{column}=n.id '
                               'WHERE NOT EXISTS(SELECT 1 FROM main.item i WHERE i.id=l.item_id) LIMIT 1').fetchone():
                raise NotKept(UNFIT)
        if self.db.execute('SELECT 1 FROM temp.k_color k WHERE NOT EXISTS(SELECT 1 FROM main.color c WHERE c.id=k.id) LIMIT 1').fetchone():
            raise NotKept(UNFIT)

    def _carried(self, row):
        row = dict(row)
        if row['build_id'] not in self._known_builds:
            row['build_id'] = self._build_id
        return row

    def _load_rows(self):
        """A lacked row is taken whole. A row the download holds gives its id only (the kept lines name it): the download wins."""
        self.items, self.colors = {}, {}
        themes, categories = set(), set()                     # ids the kept item rows name
        for found in self.db.execute('SELECT k.lacked, i.* FROM temp.k_item k CROSS JOIN main.item i ON i.id=k.id'):
            row = dict(found)
            key = (row['born_namespace'], row['born_key'])
            if not row.pop('lacked'):
                self.items[key] = dict(id=row['id'], kind_source=None)
                continue
            self.items[key] = self._carried(row)
            themes.add(row['theme_id'])
            categories.add(row['category_id'])
        for found in self.db.execute('SELECT EXISTS(SELECT 1 FROM temp.d_color d WHERE d.key=c.born_key) AS held, c.* '
                                     'FROM temp.k_color k CROSS JOIN main.color c ON c.id=k.id'):
            row = dict(found)
            held = row.pop('held')
            self.colors[row['born_key']] = dict(id=row['id'], kind_source=None) if held else self._carried(row)
        self.themes = self._lacked_rows('theme', 'd_theme', themes)
        self.categories = self._lacked_rows('part_category', 'd_category', categories)
        self.inventories = {}
        for found in self.db.execute('SELECT v.* FROM temp.k_inv n CROSS JOIN main.inventory v ON v.id=n.id'):
            row = self._carried(found)
            pl, fl, sl = self.lines(row['id'])
            if row['digest'] != inventory_digest(pl, fl, sl) or (row['part_lines'], row['figure_lines'], row['set_lines']) != (
                    len(pl), len(fl), len(sl)):
                raise NotKept(UNFIT)
            self.inventories[(row['item_id'], row['version'])] = row

    def _lacked_rows(self, table, held_table, ids):
        """{id: row} of the themes or categories among `ids`, and their ancestors, that the download lacks."""
        rows, seen, todo = {}, set(), list(ids)
        while todo:
            id_ = todo.pop()
            if id_ is None or id_ in seen:
                continue
            seen.add(id_)
            row = self.db.execute(f'SELECT * FROM main.{table} WHERE id=?', (id_,)).fetchone()
            held = self.db.execute(f'SELECT 1 FROM temp.{held_table} WHERE id=?', (id_,)).fetchone()
            if row is None:
                if held:
                    continue
                raise NotKept(UNFIT)
            if not held:
                rows[id_] = self._carried(row)
            if table == 'theme':
                todo.append(row['parent_id'])
        return rows
