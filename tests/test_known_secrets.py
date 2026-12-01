"""Stored source keys remain known to export scans in a fresh process (#842)."""
from contextlib import closing
import io
import os
from pathlib import Path
import sqlite3
import zipfile

from cryptography.fernet import Fernet
import pytest

from brickwork.core import errors, keys, own_export, secrets
from brickwork.core.known_secrets import known_secrets
from brickwork.web import admin_ops
from tests.api2 import call, v2  # noqa: F401 (fixtures)
from tests.app4 import app4, coll, pair  # noqa: F401 (fixtures)
from tests.sources4 import unkeyed


@pytest.fixture(autouse=True)
def isolated_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv('BW_DB_PATH', str(tmp_path / 'brickwork.db'))
    monkeypatch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
    secrets.forget()
    yield
    secrets.forget()


def test_stored_key_in_storage_name_blocks_own_export(coll):
    key = ''.join(['BW-842-', 'REBRICK-', 'KEY-7c1e9a'])
    keys.save(coll.db, 'rebrickable', {'key': key})
    coll.db.commit()
    coll.storage(key)

    secrets.forget()
    assert not secrets.REMEMBERED

    with pytest.raises(errors.Conflict, match='Export contains credential material'):
        own_export.build(coll.db, sections=['places'])


def test_stored_key_in_note_blocks_database_exports(v2, coll, pair, monkeypatch):
    key = ''.join(['BW-842-', 'REBRICK-', 'NOTE-4a8d2f'])
    keys.save(coll.db, 'rebrickable', {'key': key})
    coll.db.commit()
    coll.lot('Lot with secret note', note=key)

    secrets.forget()
    assert not secrets.REMEMBERED

    response = call(v2, '/database/export')
    assert response.status_code == 409
    assert key.encode() not in response.data

    monkeypatch.setenv('BW_DB_PATH', str(pair))
    with pytest.raises(ValueError, match='Export contains credential material'):
        admin_ops.tools_export()


def test_previous_and_archived_keys_are_known_and_block_own_export(coll):
    first = ''.join(['BW-842-', 'PREV-', 'KEY-112233'])
    second = ''.join(['BW-842-', 'CURR-', 'KEY-445566'])
    keys.save(coll.db, 'rebrickable', {'key': first})
    keys.save(coll.db, 'rebrickable', {'key': second})
    keys.archive(coll.db, 'rebrickable')
    coll.db.commit()
    coll.storage(first)

    secrets.forget()
    assert not secrets.REMEMBERED

    found = known_secrets(coll.db)
    assert first in found
    assert second in found
    with pytest.raises(errors.Conflict, match='Export contains credential material'):
        own_export.build(coll.db, sections=['places'])


def test_unset_or_changed_secret_key_skips_decryption_without_creating_key_file(coll, monkeypatch):
    key = ''.join(['BW-842-', 'UNSET-', 'KEY-998877'])
    keys.save(coll.db, 'rebrickable', {'key': key})
    coll.db.commit()

    monkeypatch.delenv('BW_SECRET_KEY', raising=False)
    key_path = Path(secrets.key_file())
    assert not key_path.exists()
    secrets.forget()
    assert not secrets.REMEMBERED

    assert set(known_secrets(coll.db)) == set(secrets.secret_values())
    assert key not in secrets.secret_values()
    assert not key_path.exists()

    monkeypatch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
    secrets.forget()
    assert not secrets.REMEMBERED

    assert set(known_secrets(coll.db)) == set(secrets.secret_values())
    assert key not in secrets.secret_values()
    assert not key_path.exists()


def test_bare_memory_database_adds_nothing_to_the_environment(monkeypatch):
    monkeypatch.delenv('BW_SECRET_KEY', raising=False)
    secrets.forget()
    assert not secrets.REMEMBERED

    with closing(sqlite3.connect(':memory:')) as db:
        assert set(known_secrets(db)) == set(secrets.secret_values())


def test_missing_tables_and_corrupt_ciphertext_are_skipped():
    secrets.forget()
    assert not secrets.REMEMBERED

    with closing(sqlite3.connect(':memory:')) as db:
        assert set(known_secrets(db)) == set(secrets.secret_values())
        db.execute('CREATE TABLE source_key (ciphertext TEXT)')
        db.execute("INSERT INTO source_key (ciphertext) VALUES ('not-valid-fernet')")
        assert set(known_secrets(db)) == set(secrets.secret_values())


def test_stored_key_in_lot_note_is_masked_in_own_export(coll):
    key = ''.join(['BW-842-', 'REBRICK-', 'LOT-6d4c91'])
    keys.save(coll.db, 'rebrickable', {'key': key})
    coll.db.commit()
    coll.lot('Lot with secret note', note=key)

    secrets.forget()
    assert not secrets.REMEMBERED

    data = own_export.build(coll.db, sections=['collection'])  # the 'collection' section holds lot notes
    with zipfile.ZipFile(io.BytesIO(data['content'])) as archive:
        assert archive.namelist()
        for name in archive.namelist():
            assert key.encode() not in archive.read(name)


def test_key_from_secret_key_file_is_known_on_first_call(coll, tmp_path, monkeypatch):
    key = ''.join(['BW-842-', 'FILE-', 'KEY-5b7a21'])
    unkeyed(monkeypatch)  # no BW_SECRET_KEY, as on a fresh install
    monkeypatch.setenv('BW_DB_PATH', str(tmp_path / 'brickwork.db'))
    secrets.forget()
    assert not secrets.REMEMBERED

    key_path = Path(secrets.key_file())
    assert not key_path.exists()
    keys.save(coll.db, 'rebrickable', {'key': key})
    assert key_path.exists()
    coll.db.commit()

    secrets.forget()
    assert not secrets.REMEMBERED
    found = known_secrets(coll.db)  # first scan in this process: known_secrets reads the key file itself
    assert key in found
    assert key_path.read_text().strip() in found


def test_scan_remembers_file_key_and_stored_key(coll, monkeypatch):
    key = ''.join(['BW-842-', 'REMEMBER-', 'KEY-3e8f12'])
    unkeyed(monkeypatch)
    secrets.forget()
    assert not secrets.REMEMBERED

    keys.save(coll.db, 'rebrickable', {'key': key})
    coll.db.commit()

    secrets.forget()
    assert not secrets.REMEMBERED
    known_secrets(coll.db)
    file_key = Path(secrets.key_file()).read_text().strip()
    assert file_key in secrets.REMEMBERED
    assert key in secrets.REMEMBERED


def test_non_missing_table_database_error_propagates():
    class Locked:
        """A connection that fails only on the stored-key selects, not on the schema check."""

        def __init__(self, real):
            self.real = real

        def execute(self, sql, *args):
            if 'source_key' in sql and 'sqlite_master' not in sql:
                raise sqlite3.OperationalError('database is locked')
            return self.real.execute(sql, *args)

    secrets.forget()
    assert not secrets.REMEMBERED

    with closing(sqlite3.connect(':memory:')) as real:
        real.execute('CREATE TABLE source_key (ciphertext TEXT)')
        with pytest.raises(sqlite3.OperationalError, match='database is locked'):
            known_secrets(Locked(real))


def test_key_file_is_known_even_without_stored_keys(coll, monkeypatch):
    monkeypatch.delenv('BW_SECRET_KEY', raising=False)
    file_key = Fernet.generate_key().decode()
    key_path = Path(secrets.key_file())
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_text(file_key + '\n', encoding='ascii')
    secrets.forget()
    assert not secrets.REMEMBERED

    assert file_key in known_secrets(coll.db)


@pytest.mark.skipif(hasattr(os, 'geteuid') and os.geteuid() == 0, reason='root bypasses mode 000 permissions')
def test_unreadable_key_file_returns_without_raising(coll, tmp_path, monkeypatch):
    monkeypatch.delenv('BW_SECRET_KEY', raising=False)
    blocked = tmp_path / 'blocked'
    blocked.mkdir()
    blocked.chmod(0o000)
    monkeypatch.setattr(secrets, 'key_file', lambda: blocked)
    secrets.forget()
    assert not secrets.REMEMBERED

    try:
        assert set(known_secrets(coll.db)) == set(secrets.secret_values())
    finally:
        blocked.chmod(0o700)
