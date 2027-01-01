"""#1458: schema 4.16 adds instruction_folder_file, and a 4.15 file upgrades to the fresh schema."""
from contextlib import closing
import sqlite3

import pytest

from brickwork.core import admin
from brickwork.core.transaction import transaction
from brickwork.store4.connect import AUTOINCREMENT_TABLES, HERE, SCHEMA_VERSION, UPGRADES, bring_up_to_date, connect, upgrade

TS = '2026-12-28T19:00:00.000Z'


def fresh_file(tmp_path):
    path = tmp_path / 'fresh.db'
    connect(path, tmp_path / 'catalogue.db').close()
    return path


def file_415(tmp_path):
    """A 4.15 collection: the fresh script split before the instruction folder step."""
    script = (HERE / 'brickwork.sql').read_text().split('-- Instruction folder, schema 4.16')[0]
    assert 'instruction_folder_file' not in script
    path = tmp_path / 'v415.db'
    with closing(sqlite3.connect(path)) as db:
        db.executescript(script)
        db.executemany('INSERT INTO meta(key,value) VALUES(?,?)', [('schema_version', '4.15'), ('install_id', 'x'), ('created_at', TS)])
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


def _attach(db, root, item_id, label, content):
    with transaction(db):
        return admin.attach_instruction(db, root, item_id, label, content)


def _insert(db, path, *, size=100, mtime_ns=123456789, file_id=None):
    return db.execute(
        'INSERT INTO instruction_folder_file(path, size, mtime_ns, file_id) VALUES(?, ?, ?, ?)',
        (path, size, mtime_ns, file_id),
    ).lastrowid


def test_415_file_upgrades_to_the_schema_of_a_fresh_file_and_only_once(tmp_path):
    fresh = fresh_file(tmp_path)
    old = file_415(tmp_path)
    assert version(old) == '4.15'
    assert 'instruction_folder_file' not in {r[1] for r in master(old) if r[0] == 'table'}
    assert upgrade(old) == '4.18' == SCHEMA_VERSION
    assert version(old) == '4.18' == SCHEMA_VERSION
    assert master(old) == master(fresh)
    assert columns(old, 'instruction_folder_file') == columns(fresh, 'instruction_folder_file')
    before = master(old)
    with closing(sqlite3.connect(old)) as db:
        meta_before = dict(db.execute('SELECT key, value FROM meta').fetchall())
    assert upgrade(old) == '4.18'
    with closing(sqlite3.connect(old)) as db:
        meta_after = dict(db.execute('SELECT key, value FROM meta').fetchall())
    assert master(old) == before and meta_after == meta_before


def test_415_file_with_instruction_files_keeps_every_row_except_meta(tmp_path):
    path = tmp_path / 'v415.db'
    media = tmp_path / 'media'
    with closing(connect(path, tmp_path / 'catalogue.db')) as db:
        item_id = _add_set(db)
        archived_id = _attach(db, media, item_id, 'Booklet 1 of 2', b'%PDF-1.4\n% invented one\n')
        ready_id = _attach(db, media, item_id, 'Booklet 2 of 2', b'%PDF-1.4\n% invented two\n')
        ready_path = db.execute('SELECT path FROM instruction_file WHERE id=?', (ready_id,)).fetchone()[0]
        thumb_path = ready_path.removesuffix('.pdf') + '.thumb.png'
        with transaction(db):
            db.execute("UPDATE instruction_file SET thumbnail_state='ready', thumbnail_path=? WHERE id=?", (thumb_path, ready_id))
        admin.instruction_archive(db, archived_id)
        db.execute('ALTER TABLE copy DROP COLUMN kept_copies')
        db.execute('DROP TABLE saved_view')
        db.execute('DROP TABLE instruction_folder_file')
        db.execute("UPDATE meta SET value='4.15' WHERE key='schema_version'")
        db.execute("DELETE FROM meta WHERE key IN ('upgraded_to_4.16', 'upgraded_to_4.17', 'upgraded_to_4.18')")
        db.commit()

    before = all_rows(path)
    meta_before = dict(before['meta'])
    assert 'instruction_folder_file' not in before
    assert len(before['instruction_file']) == 2
    assert bring_up_to_date(path) == '4.18'

    after = all_rows(path)
    meta_after = dict(after['meta'])
    assert set(after) == set(before) | {'instruction_folder_file', 'saved_view'}
    assert after['instruction_folder_file'] == []
    assert after['saved_view'] == []
    for table, rows in before.items():
        if table != 'meta':
            assert after[table] == rows, table
    assert set(meta_after) == set(meta_before) | {'upgraded_to_4.16', 'upgraded_to_4.17', 'upgraded_to_4.18'}
    assert meta_after['schema_version'] == '4.18'
    assert meta_after['upgraded_to_4.16'].endswith('Z')
    assert meta_after['upgraded_to_4.17'].endswith('Z')
    assert meta_after['upgraded_to_4.18'].endswith('Z')
    assert {k: v for k, v in meta_after.items() if k not in ('schema_version', 'upgraded_to_4.16', 'upgraded_to_4.17', 'upgraded_to_4.18')} == {k: v for k, v in meta_before.items() if k != 'schema_version'}

    with closing(sqlite3.connect(path)) as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []


def test_failed_415_upgrade_rolls_back_and_can_be_retried(tmp_path, monkeypatch):
    fresh = fresh_file(tmp_path)
    old = file_415(tmp_path)
    with closing(sqlite3.connect(old)) as db:
        _add_set(db)
        db.commit()
    rows_before = all_rows(old)
    target, statements = UPGRADES['4.15']
    monkeypatch.setitem(UPGRADES, '4.15', (target, statements + ('INSERT INTO no_such_table VALUES(1)',)))
    with pytest.raises(sqlite3.OperationalError):
        upgrade(old)
    assert version(old) == '4.15'
    assert 'instruction_folder_file' not in {r[1] for r in master(old) if r[0] == 'table'}
    assert all_rows(old) == rows_before
    with closing(sqlite3.connect(old)) as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    monkeypatch.undo()
    assert upgrade(old) == '4.18' == SCHEMA_VERSION
    assert version(old) == '4.18' == SCHEMA_VERSION
    assert master(old) == master(fresh)
    assert columns(old, 'instruction_folder_file') == columns(fresh, 'instruction_folder_file')


@pytest.mark.parametrize('bad_path', [
    '', '/a.pdf', '/', '..', '../a.pdf', 'a/../b.pdf', 'a/..',
    'a//x.pdf', './x.pdf', 'a/./x.pdf', 'a/', '.', None,
])
def test_bad_and_null_paths_are_refused(tmp_path, bad_path):
    with closing(connect(tmp_path / 'brickwork.db', tmp_path / 'catalogue.db')) as db:
        with pytest.raises(sqlite3.IntegrityError):
            _insert(db, bad_path)


def test_duplicate_path_negative_size_missing_and_duplicate_file_id_are_refused(tmp_path):
    media = tmp_path / 'media'
    with closing(connect(tmp_path / 'brickwork.db', tmp_path / 'catalogue.db')) as db:
        assert db.execute('PRAGMA foreign_keys').fetchone()[0] == 1
        item_id = _add_set(db)
        file_id = _attach(db, media, item_id, 'Booklet 1 of 2', b'%PDF-1.4\n% invented\n')
        _insert(db, 'set.pdf', file_id=file_id)
        with pytest.raises(sqlite3.IntegrityError):
            _insert(db, 'set.pdf')
        with pytest.raises(sqlite3.IntegrityError):
            _insert(db, 'neg.pdf', size=-1)
        with pytest.raises(sqlite3.IntegrityError):
            _insert(db, 'missing.pdf', file_id=file_id + 999)
        with pytest.raises(sqlite3.IntegrityError):
            _insert(db, 'twice.pdf', file_id=file_id)


def test_valid_paths_and_multiple_null_file_ids_are_accepted(tmp_path):
    with closing(connect(tmp_path / 'brickwork.db', tmp_path / 'catalogue.db')) as db:
        for name in ('6085-1.pdf', 'Castle/6085-1.pdf', 'a..b.pdf', '..a/b.pdf'):
            _insert(db, name)
        rows = db.execute('SELECT path, file_id FROM instruction_folder_file ORDER BY id').fetchall()
        assert [(r['path'], r['file_id']) for r in rows] == [
            ('6085-1.pdf', None),
            ('Castle/6085-1.pdf', None),
            ('a..b.pdf', None),
            ('..a/b.pdf', None),
        ]


def test_ids_are_never_reused_and_table_is_not_in_autoincrement_tables(tmp_path):
    assert 'instruction_folder_file' not in AUTOINCREMENT_TABLES
    with closing(connect(tmp_path / 'brickwork.db', tmp_path / 'catalogue.db')) as db:
        first = _insert(db, 'a.pdf')
        db.execute('DELETE FROM instruction_folder_file WHERE id=?', (first,))
        second = _insert(db, 'b.pdf')
    assert second > first


def test_instruction_folder_sql_is_the_tail_of_brickwork_sql():
    tail = (HERE / 'instruction_folder.sql').read_text().rstrip('\n')
    full = (HERE / 'brickwork.sql').read_text().split('-- Saved views, schema 4.17')[0].rstrip('\n')
    assert full.endswith('\n\n' + tail)
