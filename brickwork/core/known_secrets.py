"""Known secret values for export scanning and redaction."""
import json
import os
from pathlib import Path

from . import secrets


def known_secrets(db):
    """Return known secret strings (longest first) from env, memory, key file and stored source keys."""
    from cryptography.fernet import Fernet, InvalidToken
    found = set()
    env = os.environ.get('BW_SECRET_KEY')
    if env:
        key = env
    else:
        try:
            key = Path(secrets.key_file()).read_bytes().decode('ascii', 'replace').strip()
        except OSError:
            return secrets.secret_values()
        if not key:
            return secrets.secret_values()
        secrets.remember(key)
        if len(key) >= 8:
            found.add(key)
    try:
        fernet = Fernet(key.encode('ascii'))
    except (ValueError, TypeError, UnicodeError):
        return sorted(found | set(secrets.secret_values()), key=len, reverse=True)
    for table in ('source_key', 'source_key_previous'):
        if not db.execute("SELECT 1 FROM main.sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            continue
        rows = db.execute(f'SELECT ciphertext FROM main.{table}').fetchall()
        for row in rows:
            try:
                bundle = json.loads(fernet.decrypt(row[0].encode('ascii')).decode('utf-8'))
            except (InvalidToken, ValueError, TypeError, AttributeError, UnicodeError):
                continue
            if not isinstance(bundle, dict):
                continue
            values = [value for value in bundle.values() if isinstance(value, str) and len(value) >= 8]
            found.update(values)
            secrets.remember(*values)
    return sorted(found | set(secrets.secret_values()), key=len, reverse=True)
