"""What both copies of the collection share: the one before the price trim (#1757) and the one before an upgrade (#2043).
One definition of how a copy is measured, filled and checked, so the two cannot drift apart."""
from contextlib import closing
import os
import sqlite3

RESERVE = 64 * 1024 * 1024                              # bytes that stay free on the disk beside a backup or a VACUUM
STAMP = '%Y%m%dT%H%M%S%fZ'


class CopyFailed(Exception):
    """No good copy could be made; the text says why."""


def size(db, sql):
    return db.execute('PRAGMA main.' + sql).fetchone()[0]


def needed(source, path):
    """The bytes a copy of the collection at `path` needs free: the `-wal` counts, because its pages may not be in the page count yet."""
    wal = path.with_name(path.name + '-wal')
    return size(source, 'page_count') * size(source, 'page_size') + (wal.stat().st_size if wal.exists() else 0) + RESERVE


def remove_part(part):
    for suffix in ('', '-journal', '-wal', '-shm'):
        part.with_name(part.name + suffix).unlink(missing_ok=True)


def fill(source, part):
    """Copy `source` into the new file `part` with SQLite's backup, so that the `-wal` content is in it, as one checked file."""
    os.close(os.open(part, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    with closing(sqlite3.connect(part)) as copy:
        source.backup(copy)
        if copy.execute('PRAGMA journal_mode=DELETE').fetchone()[0] != 'delete':
            raise CopyFailed('the backup could not be made one self-contained file')
        verdict = copy.execute('PRAGMA integrity_check').fetchall()
        if verdict != [('ok',)]:
            raise CopyFailed(f'the backup fails its integrity check ({verdict[0][0]})')
