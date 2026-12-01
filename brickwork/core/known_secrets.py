"""Known secret values for export scanning and redaction."""
import json
import os
from pathlib import Path
import sqlite3

from . import errors, secrets


def known_secrets(db):
    """Return known secret strings (longest first) from env, memory and stored source keys."""
    if not os.environ.get('BW_SECRET_KEY', '').strip() and not Path(secrets.key_file()).exists():
        return secrets.secret_values()
    found = set(secrets.secret_values())
    for table in ('source_key', 'source_key_previous'):
        try:
            rows = db.execute(f'SELECT ciphertext FROM {table}').fetchall()
        except sqlite3.OperationalError:
            continue
        for row in rows:
            try:
                bundle = json.loads(secrets.decrypt(row[0]))
            except (errors.BrickWorkError, ValueError, TypeError):
                continue
            if not isinstance(bundle, dict):
                continue
            for value in bundle.values():
                if isinstance(value, str) and len(value) >= 8:
                    found.add(value)
    return sorted(found, key=len, reverse=True)
