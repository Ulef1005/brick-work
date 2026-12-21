"""#1649: schema 4.12 adds copy_part_substitute.source_stock_id (nullable FK to stock(id)) and rolls back cleanly to 4.11."""
from contextlib import closing
import shutil
import sqlite3

from brickwork.store4.connect import SCHEMA_VERSION, connect
from tests.test_stand_ins_upgrade_1547 import columns, fresh_file, master, upgrade, version

DOWNGRADE_SQL = (
    'DROP INDEX copy_part_substitute_source',
    'ALTER TABLE copy_part_substitute DROP COLUMN source_stock_id',
    "UPDATE meta SET value='4.11' WHERE key='schema_version'",
)
COLUMNS_411 = ['id', 'copy_part_id', 'item_id', 'color_id', 'quantity']


def make_411(path):
    """A 4.11 file: a fresh 4.12 file with DROP INDEX copy_part_substitute_source, source_stock_id dropped, and schema_version set back to 4.11."""
    with closing(sqlite3.connect(path)) as db:
        for statement in DOWNGRADE_SQL:
            db.execute(statement)
        db.commit()
    return path


def seed_parents(db):
    """Insert minimal valid set, part, copy and copy_part rows for a copy_part_substitute row."""
    stamp = '2026-12-21T00:00:00.000Z'
    db.execute("INSERT INTO item(id,origin,kind,born_provider,born_namespace,born_key,name,kind_source,created_at,updated_at)"
               " VALUES(1000000001,'local','set',NULL,NULL,NULL,'Test set','manual',?,?)", (stamp, stamp))
    db.execute("INSERT INTO item(id,origin,kind,born_provider,born_namespace,born_key,name,kind_source,created_at,updated_at)"
               " VALUES(1000000002,'local','part',NULL,NULL,NULL,'Test part','manual',?,?)", (stamp, stamp))
    db.execute("INSERT INTO copy(id,item_id,inventory_source,created_at,updated_at)"
               " VALUES('c1',1000000001,'none',?,?)", (stamp, stamp))
    db.execute("INSERT INTO copy_part(id,copy_id,item_id,color_id,quantity) VALUES(1,'c1',1000000002,1,2)")


def test_412_fresh_file_has_the_nullable_source_column(tmp_path):
    fresh = fresh_file(tmp_path)
    cols = {r[1]: r for r in columns(fresh)}
    assert 'source_stock_id' in cols and cols['source_stock_id'][3] == 0
    with closing(sqlite3.connect(fresh)) as db:
        fks = {r[3]: (r[2], r[4]) for r in db.execute('PRAGMA foreign_key_list(copy_part_substitute)')}
        indexes = {r[1] for r in db.execute('PRAGMA index_list(copy_part_substitute)')}
    assert fks['source_stock_id'] == ('stock', 'id')
    assert 'copy_part_substitute_source' in indexes


def test_411_file_is_upgraded_in_place_and_its_rows_read_null(tmp_path):
    fresh = fresh_file(tmp_path)
    old = make_411(shutil.copyfile(fresh, tmp_path / 'v411.db'))
    with closing(sqlite3.connect(old)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        seed_parents(db)
        db.execute('INSERT INTO copy_part_substitute(copy_part_id,item_id,color_id,quantity) VALUES(1,1000000002,2,2)')
        db.commit()
    assert version(old) == '4.11'
    assert 'source_stock_id' not in [r[1] for r in columns(old)]
    assert upgrade(old) == '4.12' == SCHEMA_VERSION
    assert version(old) == '4.12'
    assert columns(old) == columns(fresh) and master(old) == master(fresh)
    with closing(sqlite3.connect(old)) as db:
        rows = db.execute('SELECT copy_part_id, item_id, color_id, quantity, source_stock_id FROM copy_part_substitute').fetchall()
    assert rows == [(1, 1000000002, 2, 2, None)]


def test_rollback_412_to_411_leaves_a_file_the_411_statements_run_on(tmp_path):
    path = make_411(shutil.copyfile(fresh_file(tmp_path), tmp_path / 'rolled_back.db'))
    assert version(path) == '4.11'
    assert [r[1] for r in columns(path)] == COLUMNS_411
    with closing(sqlite3.connect(path)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
        seed_parents(db)
        row_id = db.execute('INSERT INTO copy_part_substitute(copy_part_id,item_id,color_id,quantity) VALUES(1,1000000002,2,2)').lastrowid
        db.execute('UPDATE copy_part_substitute SET quantity=quantity-1 WHERE id=?', (row_id,))
        assert db.execute('SELECT quantity FROM copy_part_substitute WHERE id=?', (row_id,)).fetchone()[0] == 1
        db.execute('DELETE FROM copy_part_substitute WHERE id=?', (row_id,))
        assert db.execute('SELECT COUNT(*) FROM copy_part_substitute').fetchone()[0] == 0
        db.commit()
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []


def test_412_file_opened_by_the_current_code_upgrades_back_to_412(tmp_path):
    fresh = fresh_file(tmp_path)
    path = make_411(shutil.copyfile(fresh, tmp_path / 'rolled_back.db'))
    with closing(sqlite3.connect(path)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        seed_parents(db)
        db.execute('INSERT INTO copy_part_substitute(copy_part_id,item_id,color_id,quantity) VALUES(1,1000000002,2,2)')
        db.commit()
    assert version(path) == '4.11'
    with closing(connect(path, tmp_path / 'catalogue.db')) as db:
        assert db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == '4.12'
        rows = [tuple(r) for r in db.execute('SELECT copy_part_id, item_id, color_id, quantity, source_stock_id FROM copy_part_substitute')]
        assert rows == [(1, 1000000002, 2, 2, None)]
    assert columns(path) == columns(fresh) and master(path) == master(fresh)
