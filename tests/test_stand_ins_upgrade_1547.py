"""#1547: a collection already at schema 4.10 (made before the stand-ins table, #1508, joined the 4.9 to 4.10 step in #1530) gets the table,
its indexes and triggers, and the stand-in lines of the two guards from the 4.10 to 4.11 step. Invented files only."""
from contextlib import closing
import shutil
import sqlite3

from brickwork.core import stand_ins
from brickwork.store4.connect import SCHEMA_VERSION, connect, upgrade
from tests.app4 import app4, client, coll, csrf, make_pair, pair, read, table_digest, world  # noqa: F401  (the fixtures)

GUARDS = ('item_merge_guard', 'item_kind_guard')
SUBSTITUTE_LINES = ('\n OR EXISTS(SELECT 1 FROM copy_part_substitute WHERE item_id=old.id)',
                    "\n OR EXISTS(SELECT 1 FROM copy_part_substitute AS t WHERE t.item_id=old.id AND new.kind != 'part')")
# What the 4.17 to 4.18 step (#2052) adds.
DROP_418 = ('ALTER TABLE copy DROP COLUMN kept_copies',)
# What the 4.16 to 4.17 step (#2016) adds.
DROP_417 = (*DROP_418, 'DROP TABLE saved_view')
# What the 4.15 to 4.16 step (#1458) adds.
DROP_416 = (*DROP_417, 'DROP TABLE instruction_folder_file')
# What the 4.14 to 4.15 step (#13) adds; the triggers and indexes of the custom tables go with them.
DROP_415 = (
    *DROP_416,
    'DROP TRIGGER item_custom_set_only',
    'DROP TRIGGER copy_custom_version_insert',
    'DROP TRIGGER copy_custom_version_update',
    'DROP TRIGGER item_custom_merge_guard',
    'DROP TRIGGER item_custom_line_kind_guard',
    'DROP TRIGGER item_custom_born_guard',
    'DROP INDEX copy_custom_version',
    'ALTER TABLE copy DROP COLUMN custom_version_id',
    'DROP TABLE custom_item_line',
    'DROP TABLE custom_item_version',
    'DROP TABLE custom_item',
)
# What the 4.12 to 4.13 step (#1819) adds, taken out of a fresh file again; the indexes of copy_lending go with the table.
DROP_413 = (
    *DROP_415,
    'ALTER TABLE set_model DROP COLUMN removed_at',
    'ALTER TABLE set_model DROP COLUMN file_name',
    'ALTER TABLE set_model DROP COLUMN link',
    'ALTER TABLE set_model DROP COLUMN origin',
    'DROP TRIGGER copy_lending_open_insert',
    'DROP TRIGGER copy_lending_open_update',
    'DROP TRIGGER copy_lending_donor_guard',
    'DROP TRIGGER copy_lending_line_guard',
    'DROP TABLE copy_lending',
    'ALTER TABLE copy DROP COLUMN build_state',
)


def fresh_file(tmp_path, name='fresh.db'):
    connect(tmp_path / name, tmp_path / 'catalogue.db').close()
    return tmp_path / name


def make_412(path):
    """A 4.12 file: a fresh file without copy_lending, its triggers and copy.build_state."""
    with closing(sqlite3.connect(path)) as db:
        for statement in DROP_413:
            db.execute(statement)
        db.execute("UPDATE meta SET value='4.12' WHERE key='schema_version'")
        db.commit()
    return path


def make_old_410(path):
    """A 4.10 file as the 4.9 to 4.10 step leaves it: no stand-ins table (its indexes and triggers go with it), guards without its lines."""
    with closing(sqlite3.connect(path)) as db:
        for statement in DROP_413:
            db.execute(statement)
        guards = dict(db.execute("SELECT name, sql FROM sqlite_master WHERE type='trigger' AND name IN (?, ?)", GUARDS).fetchall())
        db.execute('DROP TABLE copy_part_substitute')
        for name, text in guards.items():
            for line in SUBSTITUTE_LINES:
                text = text.replace(line, '')
            assert 'copy_part_substitute' not in text
            db.execute(f'DROP TRIGGER {name}')
            db.execute(text)
        db.execute("UPDATE meta SET value='4.10' WHERE key='schema_version'")
        db.commit()
    return path


def make_between_1530_and_1547(path):
    """A 4.10 file with the table, its indexes and triggers and the guards with the stand-in lines: what #1530 made."""
    with closing(sqlite3.connect(path)) as db:
        for statement in DROP_413:
            db.execute(statement)
        db.execute('DROP INDEX copy_part_substitute_source')
        db.execute('ALTER TABLE copy_part_substitute DROP COLUMN source_stock_id')
        db.execute("UPDATE meta SET value='4.10' WHERE key='schema_version'")
        db.commit()
    return path


def master(path, names=None):
    with closing(sqlite3.connect(path)) as db:
        rows = db.execute('SELECT type, name, sql FROM sqlite_master ORDER BY type, name').fetchall()
    return [tuple(r) for r in rows if names is None or r[1] in names]


def version(path):
    with closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]


def columns(path):
    with closing(sqlite3.connect(path)) as db:
        return [tuple(r) for r in db.execute('PRAGMA main.table_xinfo(copy_part_substitute)')]


def test_an_old_410_file_gets_the_stand_ins_table_and_guards(tmp_path):
    fresh = fresh_file(tmp_path)
    old = make_old_410(shutil.copyfile(fresh, tmp_path / 'old.db'))
    assert not [r for r in master(old) if 'copy_part_substitute' in r[1]]
    assert upgrade(old) == '4.18' == SCHEMA_VERSION
    assert version(old) == '4.18'
    assert columns(old) == columns(fresh) and columns(old)
    names = {r[1] for r in master(old)}
    assert {'copy_part_substitute_item', 'copy_part_substitute_color', *GUARDS,
            'copy_part_substitute_item_guard_insert', 'copy_part_substitute_item_guard_update'} <= names
    assert master(old, GUARDS) == master(fresh, GUARDS)
    assert master(old) == master(fresh)


def test_a_410_file_that_already_has_the_table_upgrades_and_matches_fresh(tmp_path):
    fresh = fresh_file(tmp_path)
    between = make_between_1530_and_1547(shutil.copyfile(fresh, tmp_path / 'between.db'))
    assert version(between) == '4.10'
    assert upgrade(between) == '4.18'
    assert version(between) == '4.18'
    assert master(between) == master(fresh) and columns(between) == columns(fresh)


def test_a_second_upgrade_is_a_no_op(tmp_path):
    fresh_file(tmp_path)
    old = make_old_410(shutil.copyfile(tmp_path / 'fresh.db', tmp_path / 'old.db'))
    assert upgrade(old) == '4.18'
    before = master(old)
    assert upgrade(old) == '4.18'
    assert master(old) == before and version(old) == '4.18'


def test_stand_ins_for_a_copy_of_an_upgraded_old_file_is_empty(coll, world):
    db = coll.db
    db.commit()
    path = db.execute('PRAGMA database_list').fetchone()[2]
    assert db.execute('SELECT COUNT(*) FROM main.copy_part WHERE copy_id=?', (world.copy_a,)).fetchone()[0] > 0
    make_old_410(path)
    assert version(path) == '4.10'
    assert upgrade(path) == '4.18'
    assert not stand_ins.for_copy(db, world.copy_a)


# Test 5 (the set page on an upgraded old 4.10 file) is not written: the existing page fixtures are built on a fresh app4 file with
# monkeypatched collection reads, so none fits in a few lines on a file made by hand here.
