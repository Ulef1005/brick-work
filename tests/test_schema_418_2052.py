"""#2052: schema 4.18 adds copy.kept_copies, and a 4.17 file upgrades to the fresh schema."""
from contextlib import closing
import sqlite3

import pytest

from brickwork.core import collection, undo
from brickwork.store4.connect import HERE, SCHEMA_VERSION, UPGRADES, bring_up_to_date, connect, upgrade

TS = '2026-12-29T15:00:00.000Z'


def fresh_file(tmp_path):
    path = tmp_path / 'fresh.db'
    connect(path, tmp_path / 'catalogue.db').close()
    return path


def file_417(tmp_path):
    """A 4.17 collection: the fresh script split before the kept duplicates step."""
    script = (HERE / 'brickwork.sql').read_text().split('-- Kept duplicates, schema 4.18')[0]
    assert 'ADD COLUMN kept_copies' not in script
    path = tmp_path / 'v417.db'
    with closing(sqlite3.connect(path)) as db:
        db.executescript(script)
        db.executemany('INSERT INTO meta(key,value) VALUES(?,?)', [('schema_version', '4.17'), ('install_id', 'x'), ('created_at', TS)])
        db.commit()
    return path


def version(path):
    with closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]


def master(path):
    with closing(sqlite3.connect(path)) as db:
        return db.execute('SELECT type, name, sql FROM sqlite_master ORDER BY type, name').fetchall()


def columns(path, table):
    with closing(sqlite3.connect(path)) as db:
        return [tuple(r) for r in db.execute(f'PRAGMA main.table_xinfo({table})')]


def _row_key(row):
    return tuple((0, '', '') if v is None else (1, type(v).__name__, repr(v)) for v in row)


def all_rows(path):
    with closing(sqlite3.connect(path)) as db:
        tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {name: sorted(db.execute(f'SELECT * FROM "{name}"').fetchall(), key=_row_key) for name in tables}


def _add_set_with_copy(db, item_id=1000000001):
    db.execute(
        "INSERT INTO item(id,origin,kind,born_provider,born_namespace,born_key,name,kind_source,created_at,updated_at)"
        " VALUES(?,'local','set',NULL,NULL,NULL,'Local Set','manual',?,?)",
        (item_id, TS, TS),
    )
    db.execute("INSERT INTO copy(id,item_id,inventory_source,note,created_at,updated_at) VALUES('c1',?,'none','Before',?,?)", (item_id, TS, TS))
    return item_id


def test_417_file_upgrades_to_the_schema_of_a_fresh_file_and_only_once(tmp_path):
    fresh = fresh_file(tmp_path)
    old = file_417(tmp_path)
    assert version(old) == '4.17'
    assert 'kept_copies' not in {r[1] for r in columns(old, 'copy')}
    assert upgrade(old) == '4.18' == SCHEMA_VERSION
    assert version(old) == '4.18'
    assert master(old) == master(fresh)
    assert columns(old, 'copy') == columns(fresh, 'copy')
    before, rows_before = master(old), all_rows(old)
    assert upgrade(old) == '4.18'
    assert master(old) == before and all_rows(old) == rows_before


def test_417_file_with_rows_keeps_every_row(tmp_path):
    path = file_417(tmp_path)
    with closing(sqlite3.connect(path)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        _add_set_with_copy(db)
        db.commit()
    before = all_rows(path)
    meta_before = dict(before['meta'])
    assert bring_up_to_date(path) == '4.18'

    after = all_rows(path)
    meta_after = dict(after['meta'])
    assert set(after) == set(before)
    assert after['copy'] == [(*before['copy'][0], None)]
    for table, rows in before.items():
        if table not in ('meta', 'copy'):
            assert after[table] == rows, table
    assert set(meta_after) == set(meta_before) | {'upgraded_to_4.18'}
    assert meta_after['schema_version'] == '4.18'
    assert meta_after['upgraded_to_4.18'].endswith('Z')
    assert {k: v for k, v in meta_after.items() if k not in ('schema_version', 'upgraded_to_4.18')} == {
        k: v for k, v in meta_before.items() if k != 'schema_version'
    }
    with closing(sqlite3.connect(path)) as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []


def test_failed_417_upgrade_rolls_back_and_can_be_retried(tmp_path, monkeypatch):
    fresh = fresh_file(tmp_path)
    old = file_417(tmp_path)
    with closing(sqlite3.connect(old)) as db:
        _add_set_with_copy(db)
        db.commit()
    rows_before, master_before = all_rows(old), master(old)
    target, statements = UPGRADES['4.17']
    monkeypatch.setitem(UPGRADES, '4.17', (target, statements + ('INSERT INTO no_such_table VALUES(1)',)))
    with pytest.raises(sqlite3.OperationalError):
        upgrade(old)
    assert version(old) == '4.17'
    assert master(old) == master_before
    assert all_rows(old) == rows_before
    monkeypatch.undo()
    assert upgrade(old) == '4.18'
    assert master(old) == master(fresh)
    assert columns(old, 'copy') == columns(fresh, 'copy')


@pytest.mark.parametrize('value', [1, 0, -1, 'x'])
def test_the_check_refuses_a_number_below_two_and_text(tmp_path, value):
    with closing(connect(tmp_path / 'brickwork.db', tmp_path / 'catalogue.db')) as db:
        _add_set_with_copy(db)
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE copy SET kept_copies=? WHERE id='c1'", (value,))


@pytest.mark.parametrize('value', [2, 3, None])
def test_the_check_takes_two_or_more_and_null(tmp_path, value):
    with closing(connect(tmp_path / 'brickwork.db', tmp_path / 'catalogue.db')) as db:
        _add_set_with_copy(db)
        db.execute("UPDATE copy SET kept_copies=? WHERE id='c1'", (value,))
        assert db.execute("SELECT kept_copies FROM copy WHERE id='c1'").fetchone()[0] == value


def test_a_receipt_written_before_the_upgrade_is_undone_after_it(tmp_path):
    path = file_417(tmp_path)
    with closing(sqlite3.connect(path)) as old:
        old.row_factory = sqlite3.Row
        _add_set_with_copy(old)
        before = collection.snapshot(old, 'copy', ['c1'])
        old.execute("UPDATE copy SET note='Changed' WHERE id='c1'")
        after = collection.snapshot(old, 'copy', ['c1'])
        event_id = collection.receipt(old, [('copy', before, after)], 'save')
        old.commit()
    assert bring_up_to_date(path) == '4.18'
    with closing(connect(path, tmp_path / 'catalogue.db')) as db:
        undo.undo_event(db, event_id, via='app', actor=None)
        row = db.execute("SELECT note, kept_copies FROM copy WHERE id='c1'").fetchone()
        assert (row['note'], row['kept_copies']) == ('Before', None)
