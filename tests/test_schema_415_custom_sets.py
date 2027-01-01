"""#1868: schema 4.15 adds the custom set tables and copy.custom_version_id, and a 4.14 file upgrades to the fresh schema."""
from contextlib import closing
import sqlite3

from brickwork.store4.connect import AUTOINCREMENT_TABLES, HERE, SCHEMA_VERSION, bring_up_to_date, connect, upgrade

TS = '2026-12-26T01:30:00.000Z'
CUSTOM_TABLES = ('custom_item', 'custom_item_version', 'custom_item_line')


def fresh_file(tmp_path):
    path = tmp_path / 'fresh.db'
    connect(path, tmp_path / 'catalogue.db').close()
    return path


def file_414(tmp_path):
    """A 4.14 collection: the fresh script split before the custom sets step."""
    script = (HERE / 'brickwork.sql').read_text().split('-- Custom sets, schema 4.15')[0]
    path = tmp_path / 'v414.db'
    with closing(sqlite3.connect(path)) as db:
        db.executescript(script)
        db.executemany('INSERT INTO meta(key,value) VALUES(?,?)', [('schema_version', '4.14'), ('install_id', 'x'), ('created_at', TS)])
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


def test_414_file_upgrades_to_the_schema_of_a_fresh_file_and_only_once(tmp_path):
    fresh = fresh_file(tmp_path)
    old = file_414(tmp_path)
    assert version(old) == '4.14'
    assert 'custom_version_id' not in {r[1] for r in columns(old, 'copy')}
    assert not (set(CUSTOM_TABLES) & {r[1] for r in master(old) if r[0] == 'table'})
    assert upgrade(old) == '4.18' == SCHEMA_VERSION
    assert version(old) == '4.18' == SCHEMA_VERSION
    assert master(old) == master(fresh)
    for table in ('copy', *CUSTOM_TABLES):
        assert columns(old, table) == columns(fresh, table)
    before = master(old)
    assert upgrade(old) == '4.18'
    assert master(old) == before


def test_414_file_with_an_item_and_copy_keeps_the_copy_with_null_custom_version_id(tmp_path):
    path = file_414(tmp_path)
    with closing(sqlite3.connect(path)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute(
            "INSERT INTO item(id,origin,kind,born_provider,born_namespace,born_key,name,kind_source,created_at,updated_at)"
            " VALUES(1000000001,'local','set',NULL,NULL,NULL,'Local Set','manual',?,?)",
            (TS, TS),
        )
        db.execute(
            "INSERT INTO copy(id,item_id,inventory_source,note,created_at,updated_at)"
            " VALUES('c1',1000000001,'none','kept note',?,?)",
            (TS, TS),
        )
        db.commit()
        db.row_factory = sqlite3.Row
        before = dict(db.execute("SELECT * FROM copy WHERE id='c1'").fetchone())
    assert bring_up_to_date(path) == '4.18'
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        after = dict(db.execute("SELECT * FROM copy WHERE id='c1'").fetchone())
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
    assert after['custom_version_id'] is None
    assert after['kept_copies'] is None
    assert {k: v for k, v in after.items() if k not in ('custom_version_id', 'kept_copies')} == before


def test_the_custom_tables_are_not_in_autoincrement_tables():
    assert not (set(CUSTOM_TABLES) & set(AUTOINCREMENT_TABLES))
