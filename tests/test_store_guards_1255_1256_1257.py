"""#1255: connect warns when the collection cannot switch to WAL. #1256: the Tools page export's record never stops the download.
#1257: both database exports are built by one `admin.database_snapshot`, and only the Tools page download is recorded. Invented data."""
from contextlib import closing
import logging
import sqlite3

import pytest

from brickwork.core import admin
from brickwork.store4 import connect as store_connect
from brickwork.store4.connect import connect
from brickwork.web import admin_ops
from tests.api2 import call, v2  # noqa: F401 (fixtures)
from tests.app4 import app4, coll, pair, world  # noqa: F401 (fixtures)


# ---------- #1255 ----------

def test_a_file_that_cannot_switch_to_wal_is_named_in_a_warning_once(caplog, monkeypatch):
    monkeypatch.setattr(store_connect, '_NOT_WAL', set())
    with closing(sqlite3.connect(':memory:')) as db, caplog.at_level(logging.WARNING, logger='brickwork.store4.connect'):
        assert store_connect._journal_wal(db, '/share/brickwork.db') == 'memory'          # SQLite answers the mode it is in
        store_connect._journal_wal(db, '/share/brickwork.db')                             # the next open of the same file says nothing
        store_connect._journal_wal(db, '/share/other.db')
    named = [r.getMessage() for r in caplog.records if r.name == 'brickwork.store4.connect']
    assert len(named) == 2 and '/share/brickwork.db' in named[0] and 'memory' in named[0] and '/share/other.db' in named[1]


def test_a_collection_that_switches_to_wal_says_nothing(pair, caplog):
    with caplog.at_level(logging.WARNING, logger='brickwork.store4.connect'), closing(connect(pair)) as db:
        assert db.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
    assert not [r for r in caplog.records if r.name == 'brickwork.store4.connect']


# ---------- #1256 ----------

def exports(db):
    return db.execute("SELECT count(*) FROM event WHERE entity_kind='database' AND field='export'").fetchone()[0]


def test_a_locked_database_skips_the_record_of_a_tools_export_not_the_export(pair, monkeypatch, caplog):
    monkeypatch.setenv('BW_DB_PATH', str(pair))

    def locked(*args, **kwargs):
        raise sqlite3.OperationalError('database is locked')
    monkeypatch.setattr(admin, 'audit', locked)
    with caplog.at_level(logging.ERROR, logger='brickwork.web.admin_ops'):
        content = admin_ops.tools_export()
    assert content[:16] == b'SQLite format 3\x00'
    assert any('Failed to record the database export' in r.getMessage() for r in caplog.records)


def test_a_tools_export_is_recorded_once(pair, monkeypatch):
    monkeypatch.setenv('BW_DB_PATH', str(pair))
    with closing(connect(pair)) as db:
        before = exports(db)
    admin_ops.tools_export()
    with closing(connect(pair)) as db:
        assert exports(db) == before + 1


def test_another_failure_of_the_record_still_fails_the_export(pair, monkeypatch):
    monkeypatch.setenv('BW_DB_PATH', str(pair))

    def broken(*args, **kwargs):
        raise RuntimeError('not a database error')
    monkeypatch.setattr(admin, 'audit', broken)
    with pytest.raises(RuntimeError):
        admin_ops.tools_export()


# ---------- #1257 ----------

def test_both_exports_are_one_snapshot_and_only_the_tools_page_records_it(v2, world, pair, monkeypatch):
    built = []
    original = admin.database_snapshot
    monkeypatch.setattr(admin, 'database_snapshot', lambda db: built.append(1) or original(db))
    monkeypatch.setenv('BW_DB_PATH', str(pair))
    with closing(connect(pair)) as db:
        before = exports(db)
    answer = call(v2, '/database/export')
    assert answer.status_code == 200 and answer.data[:16] == b'SQLite format 3\x00'
    with closing(connect(pair)) as db:
        assert exports(db) == before                               # the API read writes nothing
    admin_ops.tools_export()
    with closing(connect(pair)) as db:
        assert exports(db) == before + 1
    assert len(built) == 2


# ---------- #1296 ----------

def test_an_export_refused_for_credential_material_records_nothing(coll, pair, monkeypatch):
    from cryptography.fernet import Fernet
    from brickwork.core import keys, secrets
    monkeypatch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
    key = ''.join(['BW-1296-', 'REBRICK-', 'NOTE-7c1e'])
    keys.save(coll.db, 'rebrickable', {'key': key})
    coll.db.commit()
    coll.lot('Lot with secret note', note=key)
    secrets.forget()
    before = exports(coll.db)
    monkeypatch.setenv('BW_DB_PATH', str(pair))
    try:
        with pytest.raises(ValueError, match='Export contains credential material'):
            admin_ops.tools_export()
    finally:
        secrets.forget()                                    # the export remembered the stored key: later tests start from an empty cache
    with closing(connect(pair)) as db:
        assert exports(db) == before
