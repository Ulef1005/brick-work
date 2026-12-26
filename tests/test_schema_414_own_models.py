"""#1554: schema 4.14 adds set_model.origin, link, file_name and removed_at, and a 4.13 file upgrades to exactly the fresh schema."""
from contextlib import closing
import re
import sqlite3

from brickwork.store4.connect import HERE, SCHEMA_VERSION, as_current, bring_up_to_date, connect, upgrade

TS = '2026-12-06T10:00:00.000Z'
ADDED = ['origin', 'link', 'file_name', 'removed_at']


def fresh_file(tmp_path):
    path = tmp_path / 'fresh.db'
    connect(path, tmp_path / 'catalogue.db').close()
    return path


def file_413(tmp_path):
    """A 4.13 collection: the fresh script without the set_model columns of 4.14."""
    script, removed = re.subn(r'^ALTER TABLE set_model ADD COLUMN .*\n', '', (HERE / 'brickwork.sql').read_text().split('-- Custom sets, schema 4.15')[0], flags=re.M)
    assert removed == len(ADDED)
    path = tmp_path / 'v413.db'
    with closing(sqlite3.connect(path)) as db:
        db.executescript(script)
        db.executemany('INSERT INTO meta(key,value) VALUES(?,?)', [('schema_version', '4.13'), ('install_id', 'x'), ('created_at', TS)])
        db.commit()
    return path


def seed_models(path):
    with closing(sqlite3.connect(path)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        for item_id in (1000000001, 1000000002):
            db.execute(
                "INSERT INTO item(id,origin,kind,born_provider,born_namespace,born_key,name,kind_source,created_at,updated_at)"
                " VALUES(?,'local','set',NULL,NULL,NULL,'Set','manual',?,?)",
                (item_id, TS, TS),
            )
        insert = ('INSERT INTO set_model(item_id,position,omr_file,omr_url,source_path,glb_path,state,fetched_at)'
                  ' VALUES(?,?,?,?,?,?,?,?)')
        url = 'https://example.test/a.mpd'
        db.execute(insert, (1000000001, 0, 'found.mpd', url, None, None, 'found', TS))
        db.execute(insert, (1000000001, 1, 'pending.mpd', url, 'data/models/2.mpd', None, 'pending', TS))
        db.execute(insert, (1000000001, 2, 'ready.mpd', url, 'data/models/3.mpd', 'data/models/3.glb', 'ready', TS))
        db.execute(insert, (1000000001, 3, 'failed.mpd', url, None, None, 'failed', TS))
        db.execute(insert, (1000000002, 0, None, url, None, None, 'none', TS))
        db.commit()


def version(path):
    with closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]


def master(path):
    with closing(sqlite3.connect(path)) as db:
        return db.execute('SELECT type, name, sql FROM sqlite_master ORDER BY type, name').fetchall()


def columns(path):
    with closing(sqlite3.connect(path)) as db:
        return [tuple(r) for r in db.execute('PRAGMA main.table_xinfo(set_model)')]


def rows(path):
    with closing(sqlite3.connect(path)) as db:
        return db.execute('SELECT * FROM set_model ORDER BY id').fetchall()


def test_413_file_upgrades_to_the_schema_of_a_fresh_file_and_only_once(tmp_path):
    fresh = fresh_file(tmp_path)
    old = file_413(tmp_path)
    assert version(old) == '4.13'
    assert not set(ADDED) & {r[1] for r in columns(old)}
    upgrade(old)
    assert version(old) == '4.15' == SCHEMA_VERSION
    assert master(old) == master(fresh)
    assert columns(old) == columns(fresh)
    before = master(old)
    assert upgrade(old) == '4.15'
    assert master(old) == before


def test_413_file_with_models_keeps_its_rows_as_repository_rows(tmp_path):
    path = file_413(tmp_path)
    seed_models(path)
    before = rows(path)
    assert len(before) == 5
    assert bring_up_to_date(path) == '4.15'
    assert rows(path) == [row + ('omr', None, None, None) for row in before]
    with closing(sqlite3.connect(path)) as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []


def test_a_row_recorded_before_the_step_reads_as_a_repository_row():
    assert as_current('set_model', {'id': 1}) == {'id': 1, 'origin': 'omr', 'link': None, 'file_name': None, 'removed_at': None}
