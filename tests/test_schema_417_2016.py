"""#2016: schema 4.17 adds saved_view, and a 4.16 file upgrades to the fresh schema."""
from contextlib import closing
import sqlite3

import pytest

from brickwork.store4.connect import AUTOINCREMENT_TABLES, HERE, SCHEMA_VERSION, UPGRADES, bring_up_to_date, connect, upgrade

TS = '2026-12-29T15:00:00.000Z'


def fresh_file(tmp_path):
    path = tmp_path / 'fresh.db'
    connect(path, tmp_path / 'catalogue.db').close()
    return path


def file_416(tmp_path):
    """A 4.16 collection: the fresh script split before the saved views step."""
    script = (HERE / 'brickwork.sql').read_text().split('-- Saved views, schema 4.17')[0]
    assert 'saved_view' not in script
    path = tmp_path / 'v416.db'
    with closing(sqlite3.connect(path)) as db:
        db.executescript(script)
        db.executemany('INSERT INTO meta(key,value) VALUES(?,?)', [('schema_version', '4.16'), ('install_id', 'x'), ('created_at', TS)])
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


def _add_set(db, item_id=1000000001):
    db.execute(
        "INSERT INTO item(id,origin,kind,born_provider,born_namespace,born_key,name,kind_source,created_at,updated_at)"
        " VALUES(?,'local','set',NULL,NULL,NULL,'Local Set','manual',?,?)",
        (item_id, TS, TS),
    )
    return item_id


def _insert(db, view_id, name='Shelf sets', *, query='', filters='{}', sort='name', direction='asc', archived_at=None):
    db.execute(
        'INSERT INTO saved_view(id, name, query, filters, sort, direction, created_at, updated_at, archived_at)'
        ' VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (view_id, name, query, filters, sort, direction, TS, TS, archived_at),
    )


def test_416_file_upgrades_to_the_schema_of_a_fresh_file_and_only_once(tmp_path):
    fresh = fresh_file(tmp_path)
    old = file_416(tmp_path)
    assert version(old) == '4.16'
    assert 'saved_view' not in {r[1] for r in master(old) if r[0] == 'table'}
    assert upgrade(old) == '4.18' == SCHEMA_VERSION
    assert version(old) == '4.18' == SCHEMA_VERSION
    assert master(old) == master(fresh)
    assert columns(old, 'saved_view') == columns(fresh, 'saved_view')
    before = master(old)
    with closing(sqlite3.connect(old)) as db:
        meta_before = dict(db.execute('SELECT key, value FROM meta').fetchall())
    assert upgrade(old) == '4.18'
    with closing(sqlite3.connect(old)) as db:
        meta_after = dict(db.execute('SELECT key, value FROM meta').fetchall())
    assert master(old) == before and meta_after == meta_before


def test_416_file_with_rows_keeps_every_row_except_meta(tmp_path):
    path = file_416(tmp_path)
    with closing(sqlite3.connect(path)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        item_id = _add_set(db)
        db.execute("INSERT INTO instruction_folder_file(path,size,mtime_ns) VALUES('set.pdf',10,123)")
        db.execute("INSERT INTO copy(id,item_id,inventory_source,created_at,updated_at) VALUES('c1',?,'none',?,?)", (item_id, TS, TS))
        db.commit()

    before = all_rows(path)
    meta_before = dict(before['meta'])
    assert 'saved_view' not in before
    assert bring_up_to_date(path) == '4.18'

    after = all_rows(path)
    meta_after = dict(after['meta'])
    assert set(after) == set(before) | {'saved_view'}
    assert after['saved_view'] == []
    for table, rows in before.items():
        if table != 'meta':
            assert after[table] == ([row + (None,) for row in rows] if table == 'copy' else rows), table
    assert set(meta_after) == set(meta_before) | {'upgraded_to_4.17', 'upgraded_to_4.18'}
    assert meta_after['schema_version'] == '4.18'
    assert meta_after['upgraded_to_4.17'].endswith('Z')
    assert meta_after['upgraded_to_4.18'].endswith('Z')
    assert {k: v for k, v in meta_after.items() if k not in ('schema_version', 'upgraded_to_4.17', 'upgraded_to_4.18')} == {
        k: v for k, v in meta_before.items() if k != 'schema_version'
    }

    with closing(sqlite3.connect(path)) as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []


def test_failed_416_upgrade_rolls_back_and_can_be_retried(tmp_path, monkeypatch):
    fresh = fresh_file(tmp_path)
    old = file_416(tmp_path)
    with closing(sqlite3.connect(old)) as db:
        _add_set(db)
        db.commit()
    rows_before = all_rows(old)
    target, statements = UPGRADES['4.16']
    monkeypatch.setitem(UPGRADES, '4.16', (target, statements + ('INSERT INTO no_such_table VALUES(1)',)))
    with pytest.raises(sqlite3.OperationalError):
        upgrade(old)
    assert version(old) == '4.16'
    assert 'saved_view' not in {r[1] for r in master(old) if r[0] == 'table'}
    assert all_rows(old) == rows_before
    with closing(sqlite3.connect(old)) as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    monkeypatch.undo()
    assert upgrade(old) == '4.18' == SCHEMA_VERSION
    assert version(old) == '4.18' == SCHEMA_VERSION
    assert master(old) == master(fresh)
    assert columns(old, 'saved_view') == columns(fresh, 'saved_view')


@pytest.mark.parametrize('bad_name', [
    '',
    'A' * 61,
    ' ',
    '\t',
    ' lead',
    'trail ',
    'lead\n',
    '\u00a0nb',
    None,
])
def test_bad_and_null_names_are_refused(tmp_path, bad_name):
    with closing(connect(tmp_path / 'brickwork.db', tmp_path / 'catalogue.db')) as db:
        with pytest.raises(sqlite3.IntegrityError):
            _insert(db, 'v1', name=bad_name)


@pytest.mark.parametrize('bad_direction', ['', 'ASC', 'DESC', 'up', None])
def test_bad_direction_is_refused(tmp_path, bad_direction):
    with closing(connect(tmp_path / 'brickwork.db', tmp_path / 'catalogue.db')) as db:
        with pytest.raises(sqlite3.IntegrityError):
            _insert(db, 'v1', direction=bad_direction)


@pytest.mark.parametrize('bad_filters', ['', 'not-json', '{bad', '[]', 'null', '5', '"text"', None])
def test_filters_that_are_not_a_json_object_are_refused(tmp_path, bad_filters):
    with closing(connect(tmp_path / 'brickwork.db', tmp_path / 'catalogue.db')) as db:
        with pytest.raises(sqlite3.IntegrityError):
            _insert(db, 'v1', filters=bad_filters)


def test_duplicate_exact_live_name_is_refused_and_archived_name_may_be_reused(tmp_path):
    with closing(connect(tmp_path / 'brickwork.db', tmp_path / 'catalogue.db')) as db:
        _insert(db, 'v1', name='Älteste Sets')
        with pytest.raises(sqlite3.IntegrityError):
            _insert(db, 'v2', name='Älteste Sets')
        db.execute("UPDATE saved_view SET archived_at=? WHERE id='v1'", (TS,))
        _insert(db, 'v2', name='Älteste Sets')
        rows = [tuple(r) for r in db.execute('SELECT id, name, archived_at FROM saved_view ORDER BY id').fetchall()]
        assert rows == [
            ('v1', 'Älteste Sets', TS),
            ('v2', 'Älteste Sets', None),
        ]


def test_valid_row_defaults_no_count_column_and_not_in_autoincrement_tables(tmp_path):
    assert 'saved_view' not in AUTOINCREMENT_TABLES
    with closing(connect(tmp_path / 'brickwork.db', tmp_path / 'catalogue.db')) as db:
        col_names = [r[1] for r in db.execute('PRAGMA main.table_xinfo(saved_view)')]
        assert col_names == ['id', 'name', 'query', 'filters', 'sort', 'direction', 'created_at', 'updated_at', 'archived_at']
        assert not any('count' in c for c in col_names)
        db.execute(
            'INSERT INTO saved_view(id, name, sort, direction, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?)',
            ('v1', 'A' * 60, 'year', 'desc', TS, TS),
        )
        row = dict(db.execute("SELECT * FROM saved_view WHERE id='v1'").fetchone())
        assert row == {
            'id': 'v1',
            'name': 'A' * 60,
            'query': '',
            'filters': '{}',
            'sort': 'year',
            'direction': 'desc',
            'created_at': TS,
            'updated_at': TS,
            'archived_at': None,
        }


def test_saved_view_sql_is_the_saved_views_part_of_brickwork_sql():
    tail = (HERE / 'saved_view.sql').read_text().rstrip('\n')
    full = (HERE / 'brickwork.sql').read_text().split('-- Kept duplicates, schema 4.18')[0].rstrip('\n')
    assert full.endswith('\n\n' + tail)
