"""#1819: schema 4.13 adds copy.build_state (nullable, with its CHECK) and copy_lending, and a 4.12 file upgrades to exactly the fresh schema."""
from contextlib import closing
import shutil
import sqlite3

import pytest

from brickwork.store4.connect import AUTOINCREMENT_TABLES, SCHEMA_VERSION, bring_up_to_date
from tests.test_schema_412_1649 import seed_parents
from tests.test_stand_ins_upgrade_1547 import fresh_file, make_412, master, upgrade, version


def table_columns(path, table):
    with closing(sqlite3.connect(path)) as db:
        return [tuple(r) for r in db.execute(f'PRAGMA main.table_xinfo({table})')]


def meta(path):
    with closing(sqlite3.connect(path)) as db:
        return dict(db.execute('SELECT key, value FROM meta').fetchall())


def test_412_file_upgrades_to_the_schema_of_a_fresh_file_and_only_once(tmp_path):
    fresh = fresh_file(tmp_path)
    old = make_412(shutil.copyfile(fresh, tmp_path / 'v412.db'))
    assert version(old) == '4.12'
    assert 'build_state' not in [r[1] for r in table_columns(old, 'copy')]
    assert not [r for r in master(old) if 'copy_lending' in r[1]]
    upgrade(old)
    assert version(old) == '4.15' == SCHEMA_VERSION
    assert master(old) == master(fresh)
    for table in ('copy', 'copy_lending'):
        assert table_columns(old, table) == table_columns(fresh, table) and table_columns(old, table)
    before, meta_before = master(old), meta(old)
    assert upgrade(old) == '4.15'
    assert master(old) == before and meta(old) == meta_before


def test_412_file_with_a_copy_is_upgraded_at_start_and_its_copy_reads_null(tmp_path):
    path = make_412(fresh_file(tmp_path))
    with closing(sqlite3.connect(path)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        seed_parents(db)
        db.commit()
    assert version(path) == '4.12'
    assert bring_up_to_date(path) == '4.15'
    assert version(path) == '4.15'
    with closing(sqlite3.connect(path)) as db:
        assert db.execute('SELECT id, build_state FROM copy').fetchall() == [('c1', None)]
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []


def test_copy_lending_is_autoincrement_but_not_asked_of_a_file_before_its_upgrade(tmp_path):
    """`check_ids_never_reused` runs before the upgrade, when a 4.12 file has no copy_lending yet: naming the table there would refuse the file."""
    assert 'copy_lending' not in AUTOINCREMENT_TABLES
    ((_type, _name, sql),) = master(fresh_file(tmp_path), ('copy_lending',))
    assert 'AUTOINCREMENT' in sql


def test_build_state_takes_the_four_states_and_null_only(tmp_path):
    with closing(sqlite3.connect(fresh_file(tmp_path))) as db:
        db.execute('PRAGMA foreign_keys=ON')
        seed_parents(db)
        for state in ('built', 'in_progress', 'disassembled', 'parted_out', None):
            db.execute("UPDATE copy SET build_state=? WHERE id='c1'", (state,))
            assert db.execute("SELECT build_state FROM copy WHERE id='c1'").fetchone()[0] == state
        for state in ('sealed', 'x'):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute("UPDATE copy SET build_state=? WHERE id='c1'", (state,))
        assert db.execute("SELECT build_state FROM copy WHERE id='c1'").fetchone()[0] is None
