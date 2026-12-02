"""Every source credential read from the environment is a known secret, whatever its name (#888, review #886 R6-1)."""
import os
from pathlib import Path

from cryptography.fernet import Fernet
import pytest

from brickwork.core import errors, keys, own_export, secrets
from brickwork.core.known_secrets import known_secrets
from tests.app4 import app4, coll, pair  # noqa: F401 (fixtures)

HASH = 'bw888-brickset-hash-5d0e7a'
ENV_NAMES = sorted({n for group in (*keys.ENV.values(), *keys.USER_ENV.values()) for n in group})


@pytest.fixture(autouse=True)
def isolated_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv('BW_DB_PATH', str(tmp_path / 'brickwork.db'))
    monkeypatch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    secrets.forget()
    yield
    secrets.forget()


@pytest.mark.parametrize('name', ENV_NAMES)
def test_every_credential_env_name_is_a_secret(name, monkeypatch):
    value = 'bw888-' + name.lower().replace('_', '-')
    monkeypatch.setenv(name, value)
    assert value in secrets.secret_values()


def test_brickset_user_hash_from_env_is_known(coll, monkeypatch):
    monkeypatch.setenv('BW_BRICKSET_USER_HASH', HASH)
    assert HASH in secrets.secret_values()
    assert HASH in known_secrets(coll.db)


def test_env_credentials_are_remembered(coll, monkeypatch):
    monkeypatch.setenv('BW_BRICKSET_USER_HASH', HASH)
    assert keys.credentials(coll.db, 'brickset_user', keys.USER_ENV['brickset_user']) == (HASH,)
    assert HASH in secrets.REMEMBERED


def test_complete_export_refuses_env_hash(coll, monkeypatch):
    monkeypatch.setenv('BW_BRICKSET_USER_HASH', HASH)
    coll.storage(HASH)
    coll.db.commit()
    with pytest.raises(errors.Conflict, match='Export contains credential material'):
        own_export.build(coll.db, sections=['places'])


def test_explicit_mapping_knows_credential_names(monkeypatch):
    monkeypatch.delenv('BW_BRICKSET_USER_HASH', raising=False)
    assert secrets.secret_values({'BW_BRICKSET_USER_HASH': HASH}) == [HASH]
    assert secrets.secret_values({'BW_BRICKSET_USER_HASH_LABEL': HASH}) == []


def test_provider_remembers_env_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv('BW_BRICKSET_USER_HASH', HASH)
    get = keys.provider(tmp_path / 'missing.db')
    assert get('BW_BRICKSET_USER_HASH') == HASH
    assert HASH in secrets.REMEMBERED


def test_secrets_module_needs_no_keys_import():
    """Redaction must not import keys (keys imports undo and much more): the names live in secrets (#888)."""
    import subprocess
    import sys
    code = ('import sys; from brickwork.core import secrets; secrets.secret_values(); '
            'assert "brickwork.core.keys" not in sys.modules, "secrets imported keys"')
    root = Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable, '-c', code], check=True, cwd=root, env={**os.environ, 'PYTHONPATH': str(root)})


def test_keys_tables_are_the_secrets_tables():
    assert keys.ENV is secrets.ENV and keys.USER_ENV is secrets.USER_ENV
