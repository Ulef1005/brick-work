"""Two-file connection: the collection (WAL) with the catalogue attached read-only as `catalogue`."""
from contextlib import closing
from datetime import datetime, timezone
import logging
import os
import re
from pathlib import Path
import sqlite3
import uuid

from .errors import CatalogueError, CatalogueMismatch, SchemaMismatch, StaleSchema, Unsupported, UpgradeFailed

_log = logging.getLogger(__name__)
MIN_SQLITE = (3, 37, 0)
SCHEMA_VERSION = '4.18'
# In-place upgrades of an older collection, one step per version, each in its own write transaction: {from: (to, statements)}.
# A step only adds; a fresh file from `brickwork.sql` has the same tables as an upgraded one (tests/test_store4_upgrade.py).
def _storage_label_statements(filename='storage_labels.sql'):
    statement = ''
    for line in (Path(__file__).parent / filename).read_text().splitlines(True):
        statement += line
        if sqlite3.complete_statement(statement):
            yield statement.strip()
            statement = ''


UPGRADES = {
    '4.0': ('4.1', (                                     # #131: a wish's max price with box, a price with its currency or neither
        'ALTER TABLE wish ADD COLUMN max_price_boxed TEXT',
        'ALTER TABLE wish ADD COLUMN max_price_boxed_currency TEXT CHECK((max_price_boxed IS NULL) = (max_price_boxed_currency IS NULL))')),
    '4.1': ('4.2', (                                     # #167: who owns a job claim (boot id + start ticks); #155: why an order line is not placed
        'ALTER TABLE job_owner ADD COLUMN boot_id TEXT',
        'ALTER TABLE job_owner ADD COLUMN start_ticks INTEGER',
        'ALTER TABLE order_line ADD COLUMN unplaced_reason TEXT')),
    '4.2': ('4.3', tuple(_storage_label_statements())),
    '4.3': ('4.4', tuple(_storage_label_statements('instruction_candidates.sql'))),
    '4.4': ('4.5', tuple(_storage_label_statements('instruction_guards.sql'))),
    '4.5': ('4.6', tuple(_storage_label_statements('instruction_thumbnails.sql'))),
    '4.6': ('4.7', tuple(_storage_label_statements('checked_by.sql'))),             # #489: who checked a copy; NULL for every copy already there
    '4.7': ('4.8', tuple(_storage_label_statements('added_via.sql'))),              # #551: where a row came from; NULL ("before this release") for every row already there
    '4.8': ('4.9', tuple(_storage_label_statements('rating_priority.sql'))),        # #690: copy.rating and wish.priority; NULL for every row already there
    '4.9': ('4.10', (                                    # #1099: set_model table for LDraw OMR 3D models
        """CREATE TABLE set_model(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 item_id INTEGER NOT NULL REFERENCES item(id),
 position INTEGER NOT NULL DEFAULT 0 CHECK(position>=0),
 omr_file TEXT,
 omr_url TEXT,
 title TEXT,
 flags TEXT DEFAULT '[]' CHECK(flags IS NULL OR (json_valid(flags) AND json_type(flags)='array')),
 author TEXT,
 licence TEXT,
 source_path TEXT CHECK(source_path IS NULL OR (source_path LIKE 'data/models/%' AND source_path NOT LIKE '%..%' AND rtrim(source_path, char(9,10,11,12,13,32)) NOT LIKE '%/')),
 glb_path TEXT CHECK(glb_path IS NULL OR (glb_path LIKE 'data/models/%' AND glb_path NOT LIKE '%..%' AND rtrim(glb_path, char(9,10,11,12,13,32)) NOT LIKE '%/')),
 state TEXT NOT NULL CHECK(state IN ('none','found','pending','ready','failed')),
 converter_version TEXT,
 library_version TEXT,
 triangles INTEGER CHECK(triangles IS NULL OR triangles>=0),
 fetched_at TEXT NOT NULL,
 converted_at TEXT,
 CHECK((state='none') = (omr_file IS NULL)),
 CHECK(state!='pending' OR source_path IS NOT NULL),
 CHECK(state!='ready' OR (source_path IS NOT NULL AND glb_path IS NOT NULL))) STRICT""",
        'CREATE UNIQUE INDEX set_model_omr ON set_model(item_id, omr_file) WHERE omr_file IS NOT NULL',
        "CREATE UNIQUE INDEX set_model_none ON set_model(item_id) WHERE state='none'",
        'CREATE INDEX set_model_item ON set_model(item_id, position, id)',
        "CREATE TRIGGER set_model_item_guard_insert BEFORE INSERT ON set_model WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'set')\n"
        " BEGIN SELECT RAISE(ABORT,'set_model.item_id: unmerged item of the right kind needed'); END",
        "CREATE TRIGGER set_model_item_guard_update BEFORE UPDATE OF item_id ON set_model WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'set')\n"
        " BEGIN SELECT RAISE(ABORT,'set_model.item_id: unmerged item of the right kind needed'); END",
        # #1336: set_model joins the merge and kind guards; 4.10 is unreleased, so both change inside it (the stand-in lines come with the 4.10 to 4.11 step)
        'DROP TRIGGER IF EXISTS item_merge_guard',
        """CREATE TRIGGER item_merge_guard BEFORE UPDATE OF merged_into ON item WHEN new.merged_into IS NOT NULL AND (
 (old.origin='catalogue' AND old.catalogue_retired_at IS NULL)
 OR (SELECT merged_into FROM item WHERE id=new.merged_into) IS NOT NULL
 OR (SELECT kind FROM item WHERE id=new.merged_into) IS NOT old.kind
 OR EXISTS(SELECT 1 FROM copy WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM copy_figure WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM copy_part WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM stock WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM stock_part WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM wish WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM fetched_inventory WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM fetched_inventory_part WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM fetched_inventory_figure WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM instruction_file WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM set_preference WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM set_model WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM order_line WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM order_line WHERE sticker_set_item_id=old.id)
 OR EXISTS(SELECT 1 FROM allocation WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM price_observation WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM price_current WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM price_watch WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM item_property WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM picture WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM photo WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM identification_action WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM stock_transfer WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM item_link WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM item_provider_status WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM job WHERE item_id=old.id))
 BEGIN SELECT RAISE(ABORT,'merge: only a local or retired item, of the same kind, after every reference moved'); END""",
        'DROP TRIGGER IF EXISTS item_kind_guard',
        """CREATE TRIGGER item_kind_guard BEFORE UPDATE OF kind ON item WHEN new.kind IS NOT old.kind AND (
 EXISTS(SELECT 1 FROM copy AS t WHERE t.item_id=old.id AND new.kind != 'set')
 OR EXISTS(SELECT 1 FROM copy_figure AS t WHERE t.item_id=old.id AND new.kind != 'minifigure')
 OR EXISTS(SELECT 1 FROM copy_part AS t WHERE t.item_id=old.id AND new.kind != 'part')
 OR EXISTS(SELECT 1 FROM stock AS t WHERE t.item_id=old.id AND new.kind != t.kind)
 OR EXISTS(SELECT 1 FROM stock_part AS t WHERE t.item_id=old.id AND new.kind != 'part')
 OR EXISTS(SELECT 1 FROM wish AS t WHERE t.item_id=old.id AND new.kind != t.kind)
 OR EXISTS(SELECT 1 FROM fetched_inventory AS t WHERE t.item_id=old.id AND new.kind NOT IN ('set','minifigure'))
 OR EXISTS(SELECT 1 FROM fetched_inventory_part AS t WHERE t.item_id=old.id AND new.kind != 'part')
 OR EXISTS(SELECT 1 FROM fetched_inventory_figure AS t WHERE t.item_id=old.id AND new.kind != 'minifigure')
 OR EXISTS(SELECT 1 FROM instruction_file AS t WHERE t.item_id=old.id AND new.kind != 'set')
 OR EXISTS(SELECT 1 FROM set_preference AS t WHERE t.item_id=old.id AND new.kind != 'set')
 OR EXISTS(SELECT 1 FROM set_model AS t WHERE t.item_id=old.id AND new.kind != 'set'))
 BEGIN SELECT RAISE(ABORT,'kind change refused: the item is referenced as its current kind'); END""")),
    '4.10': ('4.11', (                                   # #1547: the stand-ins table (#1508) comes with this step; a 4.10 file made between #1530 and #1547 has none
        """CREATE TABLE IF NOT EXISTS copy_part_substitute(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 copy_part_id INTEGER NOT NULL REFERENCES copy_part(id),
 item_id INTEGER NOT NULL REFERENCES item(id),
 color_id INTEGER NOT NULL REFERENCES color(id),
 quantity INTEGER NOT NULL CHECK(quantity>0),
 UNIQUE(copy_part_id, item_id, color_id)) STRICT""",
        'CREATE INDEX IF NOT EXISTS copy_part_substitute_item ON copy_part_substitute(item_id, color_id)',
        'CREATE INDEX IF NOT EXISTS copy_part_substitute_color ON copy_part_substitute(color_id)',
        "CREATE TRIGGER IF NOT EXISTS copy_part_substitute_item_guard_insert BEFORE INSERT ON copy_part_substitute WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'part')\n"
        " BEGIN SELECT RAISE(ABORT,'copy_part_substitute.item_id: unmerged item of the right kind needed'); END",
        "CREATE TRIGGER IF NOT EXISTS copy_part_substitute_item_guard_update BEFORE UPDATE OF item_id ON copy_part_substitute WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'part')\n"
        " BEGIN SELECT RAISE(ABORT,'copy_part_substitute.item_id: unmerged item of the right kind needed'); END",
        'DROP TRIGGER IF EXISTS item_merge_guard',
        """CREATE TRIGGER item_merge_guard BEFORE UPDATE OF merged_into ON item WHEN new.merged_into IS NOT NULL AND (
 (old.origin='catalogue' AND old.catalogue_retired_at IS NULL)
 OR (SELECT merged_into FROM item WHERE id=new.merged_into) IS NOT NULL
 OR (SELECT kind FROM item WHERE id=new.merged_into) IS NOT old.kind
 OR EXISTS(SELECT 1 FROM copy WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM copy_figure WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM copy_part WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM copy_part_substitute WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM stock WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM stock_part WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM wish WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM fetched_inventory WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM fetched_inventory_part WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM fetched_inventory_figure WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM instruction_file WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM set_preference WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM set_model WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM order_line WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM order_line WHERE sticker_set_item_id=old.id)
 OR EXISTS(SELECT 1 FROM allocation WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM price_observation WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM price_current WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM price_watch WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM item_property WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM picture WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM photo WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM identification_action WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM stock_transfer WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM item_link WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM item_provider_status WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM job WHERE item_id=old.id))
 BEGIN SELECT RAISE(ABORT,'merge: only a local or retired item, of the same kind, after every reference moved'); END""",
        'DROP TRIGGER IF EXISTS item_kind_guard',
        """CREATE TRIGGER item_kind_guard BEFORE UPDATE OF kind ON item WHEN new.kind IS NOT old.kind AND (
 EXISTS(SELECT 1 FROM copy AS t WHERE t.item_id=old.id AND new.kind != 'set')
 OR EXISTS(SELECT 1 FROM copy_figure AS t WHERE t.item_id=old.id AND new.kind != 'minifigure')
 OR EXISTS(SELECT 1 FROM copy_part AS t WHERE t.item_id=old.id AND new.kind != 'part')
 OR EXISTS(SELECT 1 FROM copy_part_substitute AS t WHERE t.item_id=old.id AND new.kind != 'part')
 OR EXISTS(SELECT 1 FROM stock AS t WHERE t.item_id=old.id AND new.kind != t.kind)
 OR EXISTS(SELECT 1 FROM stock_part AS t WHERE t.item_id=old.id AND new.kind != 'part')
 OR EXISTS(SELECT 1 FROM wish AS t WHERE t.item_id=old.id AND new.kind != t.kind)
 OR EXISTS(SELECT 1 FROM fetched_inventory AS t WHERE t.item_id=old.id AND new.kind NOT IN ('set','minifigure'))
 OR EXISTS(SELECT 1 FROM fetched_inventory_part AS t WHERE t.item_id=old.id AND new.kind != 'part')
 OR EXISTS(SELECT 1 FROM fetched_inventory_figure AS t WHERE t.item_id=old.id AND new.kind != 'minifigure')
 OR EXISTS(SELECT 1 FROM instruction_file AS t WHERE t.item_id=old.id AND new.kind != 'set')
 OR EXISTS(SELECT 1 FROM set_preference AS t WHERE t.item_id=old.id AND new.kind != 'set')
 OR EXISTS(SELECT 1 FROM set_model AS t WHERE t.item_id=old.id AND new.kind != 'set'))
 BEGIN SELECT RAISE(ABORT,'kind change refused: the item is referenced as its current kind'); END""")),
    '4.11': ('4.12', (                                   # #1649: the stock row a stand-in was taken from; NULL for a row taken before this step (its give-back goes to loose stock as used)
        'ALTER TABLE copy_part_substitute ADD COLUMN source_stock_id TEXT REFERENCES stock(id)',
        'CREATE INDEX copy_part_substitute_source ON copy_part_substitute(source_stock_id)')),
    '4.12': ('4.13', (                                   # #1819: copy.build_state (NULL, not set, for every copy already there) and copy_lending, the parts a parted-out copy has lent
        """ALTER TABLE copy ADD COLUMN build_state TEXT
  CHECK(build_state IS NULL OR build_state IN ('built','in_progress','disassembled','parted_out'))""",
        """CREATE TABLE copy_lending(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 copy_part_id INTEGER NOT NULL REFERENCES copy_part(id),    -- the donor's line
 quantity INTEGER NOT NULL CHECK(quantity>0),
 to_copy_part_id INTEGER REFERENCES copy_part(id),          -- the line it fills
 to_stock_id TEXT REFERENCES stock(id),                     -- or loose stock
 lent_at TEXT NOT NULL,
 ended_at TEXT,
 ended_as TEXT CHECK(ended_as IS NULL OR ended_as IN ('returned','not_coming_back')),
 CHECK((to_copy_part_id IS NULL) != (to_stock_id IS NULL)),
 CHECK((ended_at IS NULL) = (ended_as IS NULL))) STRICT""",
        'CREATE INDEX copy_lending_open ON copy_lending(copy_part_id) WHERE ended_at IS NULL',
        'CREATE INDEX copy_lending_line ON copy_lending(copy_part_id)',
        'CREATE INDEX copy_lending_to_part ON copy_lending(to_copy_part_id)',
        'CREATE INDEX copy_lending_to_stock ON copy_lending(to_stock_id)',
        """CREATE TRIGGER copy_lending_open_insert BEFORE INSERT ON copy_lending WHEN new.ended_at IS NULL AND NOT EXISTS(
 SELECT 1 FROM copy_part p JOIN copy c ON c.id=p.copy_id
 WHERE p.id=new.copy_part_id AND p.retired_at IS NULL AND p.is_spare=0 AND p.copy_figure_id IS NULL
 AND c.archived_at IS NULL AND c.build_state='parted_out' AND c.completeness IS NOT 'sealed'
 AND (new.to_copy_part_id IS NULL OR EXISTS(SELECT 1 FROM copy_part t WHERE t.id=new.to_copy_part_id AND t.retired_at IS NULL AND t.copy_id!=p.copy_id))
 AND p.missing+new.quantity+(SELECT coalesce(sum(l.quantity),0) FROM copy_lending l
  WHERE l.copy_part_id=p.id AND l.ended_at IS NULL)<=p.quantity)
 BEGIN SELECT RAISE(ABORT,'The donor no longer has these parts'); END""",
        """CREATE TRIGGER copy_lending_open_update BEFORE UPDATE ON copy_lending WHEN new.ended_at IS NULL AND NOT EXISTS(
 SELECT 1 FROM copy_part p JOIN copy c ON c.id=p.copy_id
 WHERE p.id=new.copy_part_id AND p.retired_at IS NULL AND p.is_spare=0 AND p.copy_figure_id IS NULL
 AND c.archived_at IS NULL AND c.build_state='parted_out' AND c.completeness IS NOT 'sealed'
 AND (new.to_copy_part_id IS NULL OR EXISTS(SELECT 1 FROM copy_part t WHERE t.id=new.to_copy_part_id AND t.retired_at IS NULL AND t.copy_id!=p.copy_id))
 AND p.missing+new.quantity+(SELECT coalesce(sum(l.quantity),0) FROM copy_lending l
  WHERE l.copy_part_id=p.id AND l.ended_at IS NULL AND l.id!=old.id)<=p.quantity)
 BEGIN SELECT RAISE(ABORT,'The donor no longer has these parts'); END""",
        """CREATE TRIGGER copy_lending_donor_guard BEFORE UPDATE OF archived_at, build_state, completeness ON copy
 WHEN (new.archived_at IS NOT NULL OR new.build_state IS NOT 'parted_out' OR new.completeness IS 'sealed')
 AND EXISTS(SELECT 1 FROM copy_part p JOIN copy_lending l ON l.copy_part_id=p.id AND l.ended_at IS NULL WHERE p.copy_id=old.id)
 BEGIN SELECT RAISE(ABORT,'Parts of this copy are lent · return them first'); END""",
        """CREATE TRIGGER copy_lending_line_guard BEFORE UPDATE OF quantity, missing, retired_at ON copy_part
 WHEN (new.retired_at IS NOT NULL AND EXISTS(SELECT 1 FROM copy_lending WHERE to_copy_part_id=old.id AND ended_at IS NULL))
 OR (EXISTS(SELECT 1 FROM copy_lending WHERE copy_part_id=old.id AND ended_at IS NULL)
  AND (new.retired_at IS NOT NULL OR new.missing+(SELECT sum(quantity) FROM copy_lending
   WHERE copy_part_id=old.id AND ended_at IS NULL)>new.quantity))
 BEGIN SELECT RAISE(ABORT,'Parts of this line are lent · return them first'); END""")),
    '4.13': ('4.14', (                                   # #1554: models from the user's own files are set_model rows with origin 'own'; every row already there is 'omr'
        "ALTER TABLE set_model ADD COLUMN origin TEXT NOT NULL DEFAULT 'omr' CHECK(CASE origin WHEN 'own' THEN omr_file IS NOT NULL AND length(omr_file)=68 AND length(CAST(omr_file AS BLOB))=68 AND substr(omr_file,1,4)='own/' AND substr(omr_file,5) NOT GLOB '*[^0-9a-f]*' AND omr_url IS NULL WHEN 'omr' THEN omr_file IS NULL OR substr(omr_file,1,4)!='own/' ELSE 0 END)",
        "ALTER TABLE set_model ADD COLUMN link TEXT CHECK(link IS NULL OR origin='own')",
        "ALTER TABLE set_model ADD COLUMN file_name TEXT CHECK(CASE origin WHEN 'own' THEN file_name IS NOT NULL AND trim(file_name, char(9,10,11,12,13,32))!='' ELSE file_name IS NULL END)",
        "ALTER TABLE set_model ADD COLUMN removed_at TEXT CHECK(removed_at IS NULL OR origin='own')")),
    '4.14': ('4.15', tuple(_storage_label_statements('custom_items.sql'))),        # #13: custom sets, their part list versions and lines; copy.custom_version_id is NULL for every copy already there
    '4.15': ('4.16', tuple(_storage_label_statements('instruction_folder.sql'))),  # #1458: the PDFs of the mounted instruction folder; empty until a scan
    '4.16': ('4.17', tuple(_storage_label_statements('saved_view.sql'))),          # #2016: saved searches and filters for the collection lists; empty
    '4.17': ('4.18', (                                   # #2052: the number of live copies a person chose to keep; NULL for every copy already there
        """ALTER TABLE copy ADD COLUMN kept_copies INTEGER
  CHECK(kept_copies IS NULL OR kept_copies>=2)""",)),
}
# The columns the steps add, by table: a row recorded before its step (an Undo receipt, a RowLog) lacks them and reads them as NULL.
ADDED_COLUMNS = {}
for _target, _statements in UPGRADES.values():
    for _statement in _statements:
        if (_added := re.search(r'ALTER TABLE (\w+) ADD COLUMN (\w+)', _statement)):
            ADDED_COLUMNS.setdefault(_added[1], []).append(_added[2])
# The added columns that are not NULL in a row from before their step: (table, column) to the value the step gave it.
ADDED_DEFAULTS = {('set_model', 'origin'): 'omr'}
CATALOGUE_VERSION = 'catalogue-4.0'
HERE = Path(__file__).parent
FIX = ('restore brickwork.db and catalogue.db from the same archive, '
       'or run `brickwork catalogue rebuild` to rebuild the catalogue seeded from this collection')
FIX_UNCHANGED = ('brickwork.db was not changed: use the catalogue.db it belongs to (from the same archive), '
                 'or run `brickwork catalogue rebuild` to rebuild the catalogue seeded from this collection')   # a refusal before an upgrade (#938)


def now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def check_environment():
    if sqlite3.sqlite_version_info < MIN_SQLITE:
        raise Unsupported(f'SQLite {sqlite3.sqlite_version} found; Brick Work 4.0 needs 3.37.0 or newer (STRICT tables)')
    probe = sqlite3.connect(':memory:')
    try:
        probe.execute('CREATE VIRTUAL TABLE t USING fts5(x)')
    except sqlite3.Error:
        raise Unsupported(f'SQLite {sqlite3.sqlite_version} was built without FTS5, which Brick Work 4.0 needs') from None
    finally:
        probe.close()


def _uri(path, mode=None):
    return Path(path).resolve().as_uri() + (f'?mode={mode}' if mode else '')


def _meta(db, schema='main'):
    try:
        return dict(db.execute(f'SELECT key, value FROM {schema}.meta').fetchall())
    except sqlite3.OperationalError:
        return None


AUTOINCREMENT_TABLES = ('item_link', 'picture')      # integer keys a RowLog deletes from: a freed id must never be handed out again (#124)


def check_ids_never_reused(db, path):
    """Refuse a 4.0 file made before #124, whose `item_link` and `picture` ids were not AUTOINCREMENT: an undo of a merge or a kind move
    could be refused falsely there. No such file is in production; the migration builds a new one."""
    found = dict(db.execute("SELECT name, sql FROM main.sqlite_master WHERE type='table' AND name IN (?, ?)", AUTOINCREMENT_TABLES).fetchall())
    if any('AUTOINCREMENT' not in (found.get(name) or '').upper() for name in AUTOINCREMENT_TABLES):
        raise StaleSchema(f'{path} predates #124 (made before 2026-10-27): re-run the 3.3 \u2192 4.0 migration to rebuild it')


def as_current(table, row, db=None):
    """A row of `table` as recorded (a receipt, a RowLog entry), with every column an upgrade added since as NULL, or as its value in
    `ADDED_DEFAULTS`: Undo compares and restores rows written before the upgrade like rows written after it."""
    if table == 'instruction_file' and row is not None and db is not None:
        derived = db.execute('SELECT thumbnail_path,thumbnail_state FROM main.instruction_file WHERE id=?', (row['id'],)).fetchone()
        if derived:
            row = {**row, 'thumbnail_path': derived[0], 'thumbnail_state': derived[1]}
    if table == 'instruction_folder_file' and row is not None and db is not None:
        # The scan owns these columns (#1458): Undo compares and restores only `file_id` and `ignored_at`.
        scanned = db.execute('SELECT path,size,mtime_ns,missing_at FROM main.instruction_folder_file WHERE id=?', (row['id'],)).fetchone()
        if scanned:
            row = {**row, 'path': scanned[0], 'size': scanned[1], 'mtime_ns': scanned[2], 'missing_at': scanned[3]}
    if table == 'storage' and row is not None and 'short_id' not in row and db is not None:
        found = db.execute('SELECT short_id FROM main.storage WHERE id=?', (row['id'],)).fetchone()
        row = {**row, 'short_id': found[0] if found else None}
    added = ADDED_COLUMNS.get(table)
    if row is None or not added or all(c in row for c in added):
        return row
    return {**row, **{c: ADDED_DEFAULTS.get((table, c)) for c in added if c not in row}}


def upgrade(path):
    """Bring an older collection at `path` to `SCHEMA_VERSION` in place, step by step (`UPGRADES`). Each step re-reads the version
    inside its write transaction, so concurrent openers upgrade once; a failed step rolls back and leaves the file at its last version.
    Returns the version the file is at; a version with no step (current, or unknown) is left alone for `connect` to judge."""
    db = sqlite3.connect(_uri(path), uri=True, isolation_level=None)
    try:
        while True:
            db.execute('BEGIN IMMEDIATE')
            version = (_meta(db) or {}).get('schema_version')
            if version not in UPGRADES:
                db.execute('ROLLBACK')
                return version
            target, statements = UPGRADES[version]
            try:
                for statement in statements:
                    db.execute(statement)
                db.execute("UPDATE meta SET value=? WHERE key='schema_version'", (target,))
                db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (f'upgraded_to_{target}', now()))
                db.execute('COMMIT')
            except BaseException:
                if db.in_transaction:                    # SQLite may have rolled back already (a full disk): keep the real error
                    db.execute('ROLLBACK')
                raise
    finally:
        db.close()


def bring_up_to_date(path):
    """Upgrade the collection at `path` in place when it is at an older 4.x version (`UPGRADES`); a no-op at the current version.
    A stale file (#124) is refused before anything writes to it. The one explicit upgrade moment is app start; a read-write `connect`
    does the same, a read-only one never writes and refuses a file that still needs it.

    A copy of the file is made before the first step (#2043, `upgrade_copy`). Processes that start together take turns, so they make
    one copy; after a successful upgrade that copy stays, and the first one of an upgrade that stopped halfway."""
    with closing(sqlite3.connect(_uri(path, 'ro'), uri=True)) as probe:
        old = (_meta(probe) or {}).get('schema_version')
        if old not in UPGRADES:
            return old
        check_ids_never_reused(probe, path)              # a stale file is refused before anything writes to it
    from . import upgrade_copy                           # late: it imports swap, which imports this module
    with upgrade_copy.lock(path) as held:
        try:
            keep = first = None
            if held is not None:
                with closing(sqlite3.connect(_uri(path, 'ro'), uri=True)) as again:
                    version = _probe_version(again)      # another process may have upgraded the file while this one waited
                if version not in UPGRADES:
                    return version
                copy = upgrade_copy.make(path)
                keep, first = upgrade_copy.record(held, path, copy, version)
            reached = upgrade(path)
        except sqlite3.OperationalError as exc:
            hint = ('another process holds the file; open it again in a moment' if 'locked' in str(exc) or 'busy' in str(exc)
                    else 'make it writable and open it again')
            raise UpgradeFailed(f'{path} is a Brick Work {old} collection and could not be upgraded to {SCHEMA_VERSION} '
                                f'in place ({exc}); {hint}') from exc
        if held is not None and reached == SCHEMA_VERSION:
            upgrade_copy.clean_up(held, path, keep, first)
        return reached


def _newer(version):
    """True when `version` is a 4.x schema number above this image's; anything unparsable counts as not newer."""
    try:
        return tuple(map(int, version.split('.'))) > tuple(map(int, SCHEMA_VERSION.split('.')))
    except (AttributeError, ValueError):
        return False


def connect(path='brickwork.db', catalogue='catalogue.db', *, read_only=False):
    check_environment()
    path, catalogue = Path(path), Path(catalogue)
    if not read_only and not path.exists():
        from . import use_lock                           # late: it imports upgrade_copy, which imports this module
        use_lock.check_pending(path)                     # #2044: between two renames of a take-in no empty collection takes its place
        _create(path, 'brickwork.sql', [('schema_version', SCHEMA_VERSION), ('install_id', str(uuid.uuid4())),
                                        ('price_trim', 'done')], exclusive=False)      # #1757: a new file has no old price replies to trim
    if not read_only and catalogue.exists():             # #938: the binding of an old file is judged before any read-write open touches it
        _check_binding_unchanged(path, catalogue)
    db = _open(path, read_only)
    version = (_meta(db) or {}).get('schema_version')
    if version in UPGRADES:
        db.close()
        if read_only:                                    # a read-only open never writes: the file stays as it is
            raise UpgradeFailed(f'{path} is a Brick Work {version} collection; open it read-write once (start the app) to upgrade '
                                f'it to {SCHEMA_VERSION} in place')
        bring_up_to_date(path)
        db = _open(path, read_only)
        version = (_meta(db) or {}).get('schema_version')
    try:
        # Check the version before any pragma that writes: a refused file is left exactly as it was.
        if version != SCHEMA_VERSION and _newer(version):
            raise SchemaMismatch(f'{path} is schema {version}, newer than this image ({SCHEMA_VERSION}); run a newer image')
        if version != SCHEMA_VERSION:
            raise SchemaMismatch(f'{path} is not a Brick Work {SCHEMA_VERSION} collection (schema_version={version!r}); '
                                 'a 3.3 file must be migrated, never opened')
        check_ids_never_reused(db, path)
        if read_only:
            db.execute('PRAGMA query_only=ON')
        else:
            _journal_wal(db, path)
        if catalogue.exists():
            _attach(db, catalogue)
        return db
    except BaseException:
        db.close()
        raise


_NOT_WAL = set()                    # the files already named in a warning, so a file is named once per process, not on every open


def _journal_wal(db, path):
    """Switch the collection to WAL. SQLite answers the mode it ended in; where it cannot switch (for example on a network share without
    shared memory, #1255) the file stays in a rollback journal, readers then block writers, and the log says so once, naming the file."""
    mode = db.execute('PRAGMA journal_mode=WAL').fetchone()[0]
    if str(mode).lower() != 'wal' and str(path) not in _NOT_WAL:
        _NOT_WAL.add(str(path))
        _log.warning('%s stays in journal mode %s: SQLite could not switch it to WAL, so readers will block writers '
                     '(a network share without shared memory can cause this)', path, mode)
    return mode


def _open(path, read_only):
    db = sqlite3.connect(_uri(path, 'ro' if read_only else None), uri=True)
    db.row_factory = sqlite3.Row
    try:
        db.execute('PRAGMA foreign_keys=ON')
    except BaseException:
        db.close()
        raise
    return db


def _create(path, schema, meta, *, exclusive):
    """Build a new file beside `path` and hard-link it into place, so a concurrent first opener either wins or
    finds the finished file; a failure removes only the temporary file. `exclusive`: an existing `path` is an error."""
    tmp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.new')
    try:
        db = sqlite3.connect(tmp)
        try:
            db.execute('PRAGMA foreign_keys=ON')
            db.executescript('BEGIN;\n' + (HERE / schema).read_text())
            db.executemany('INSERT INTO meta(key, value) VALUES(?, ?)', meta + [('created_at', now())])
            db.commit()
        finally:
            db.close()
        try:
            os.link(tmp, path)
        except FileExistsError:
            if exclusive:
                raise
    finally:
        for suffix in ('', '-journal'):
            Path(str(tmp) + suffix).unlink(missing_ok=True)


def _attach(db, catalogue, fix=FIX):
    db.execute('ATTACH DATABASE ? AS catalogue', (_uri(catalogue, 'ro'),))
    check_compatible(db, catalogue, fix)


def _probe_mode(path):
    """`ro&immutable=1` for a file with no log (an immutable open makes no -wal or -shm and has nothing to miss), plain `ro` when a non-empty
    -wal holds pages the probe must read. The file may vanish between the two calls: then there is no log."""
    return 'ro' if _non_empty(Path(str(path) + '-wal')) else 'ro&immutable=1'


def _non_empty(side):
    try:
        return side.stat().st_size > 0
    except FileNotFoundError:
        return False


def _probe_version(probe):
    """The schema version the probe reads. A file with no meta table has none; any other read error is raised, never read as "no version"."""
    try:
        return dict(probe.execute('SELECT key, value FROM main.meta').fetchall()).get('schema_version')
    except sqlite3.OperationalError as exc:
        if 'no such table' in str(exc):
            return None
        raise


def _check_binding_unchanged(path, catalogue):
    """The `_attach` check on a collection that still needs an upgrade, through a read-only probe taken before any read-write open: a
    mismatch is refused with the file and its log unchanged (no upgrade, no checkpoint, no pragma that writes, #938). A current or missing
    file needs no judgement here: `connect` attaches it as before. A hot -journal is invisible to an immutable probe: that file is not
    judged here, `_open` recovers it and the attach after the upgrade judges. A -shm is never unlinked: a probe of a file with a non-empty
    -wal leaves its index in place, because another process may have opened the file and be sharing it."""
    if not path.exists() or _non_empty(Path(str(path) + '-journal')):
        return
    try:
        with closing(sqlite3.connect(_uri(path, _probe_mode(path)), uri=True)) as probe:
            probe.row_factory = sqlite3.Row
            if _probe_version(probe) in UPGRADES:
                _attach(probe, catalogue, FIX_UNCHANGED)
    except sqlite3.DatabaseError as exc:
        hint = ('another process holds the file; open it again in a moment' if 'locked' in str(exc) or 'busy' in str(exc)
                else 'make it readable and open it again')
        raise UpgradeFailed(f'{path} could not be checked against {catalogue} before its upgrade to {SCHEMA_VERSION} ({exc}); {hint}') from exc


def check_compatible(db, label='the attached catalogue', fix=FIX):
    """Do the collection and the attached catalogue belong together? The id binding, every build the collection activated,
    and the high-water marks. Called at attach, and again by activation and reconcile inside their write transaction: a
    connection opened before a rebuild keeps the old file, which another connection may have moved past."""
    cat = _meta(db, 'catalogue')
    if cat is None or cat.get('schema_version') != CATALOGUE_VERSION:
        raise CatalogueError(f'{label} is not a Brick Work catalogue ({CATALOGUE_VERSION}); {fix}')
    mode = db.execute('PRAGMA catalogue.journal_mode').fetchone()[0]
    if mode != 'delete':
        raise CatalogueError(f'{label} has journal_mode={mode}, not delete (a read-only attach needs no -shm); {fix}')
    coll = _meta(db)
    if coll is None:
        raise CatalogueError(f'the collection has no meta table to check {label} against; {fix}')
    bound = coll.get('catalogue_id')
    if bound is not None and bound != cat.get('catalogue_id'):
        raise CatalogueMismatch(f'{label} is another catalogue than the one this collection is bound to; {fix}')
    have = {r[0] for r in db.execute('SELECT id FROM catalogue.build')}
    missing = sorted(r[0] for r in db.execute('SELECT id FROM main.catalogue_build') if r[0] not in have)
    if missing:
        raise CatalogueMismatch(f'this collection activated catalogue builds {missing} that {label} lacks; {fix}')
    for mine, theirs in (('catalogue_item_high_water', 'item_high_water'), ('catalogue_color_high_water', 'color_high_water')):
        if int(coll.get(mine) or 0) > int(cat.get(theirs) or 0):
            raise CatalogueMismatch(f'{label} is older than this collection ({theirs} {cat.get(theirs) or 0} < {coll[mine]}); {fix}')


def has_catalogue(db):
    return any(r[1] == 'catalogue' for r in db.execute('PRAGMA database_list'))


def create_catalogue(path):
    """Create an empty catalogue file (journal_mode=DELETE) and return it open for the builder."""
    check_environment()
    path = Path(path)
    if path.exists():
        raise FileExistsError(path)
    _create(path, 'catalogue.sql', [('schema_version', CATALOGUE_VERSION)], exclusive=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    return db
