#!/usr/bin/env python3
"""Text dumps of the tracked SQLite files, so the gate can read what is inside them.

    python3 scripts/db_text.py dump OUT_DIR     # one OUT_DIR/<path>.sql per tracked *.db, *.sqlite, *.sqlite3

A database is a binary file: the private-names scans skip non-UTF-8 files, and gitleaks scans a .db as if it
held nothing (a planted key went unseen). The gate therefore dumps each one as text (what `sqlite3 .dump`
prints, through `iterdump()`, plus comment lines with the readable text of BLOB values and of TEXT values holding
a NUL) and scans the dump. The file is opened read-only and immutable, so nothing is
written beside it (no -wal, no -shm). A file whose `PRAGMA freelist_count` is not 0 is refused too: its free pages can still hold deleted rows the dump never reads, so VACUUM it.
That is all the check covers: a deleted cell left inside a live page is not detected.
A file that cannot be read, is not SQLite or is encrypted is an error
that names it: a database the gate cannot read must fail the gate, never pass it.
Standard library only. Exit 0: all dumped. Exit 1: a file could not be dumped (named). Exit 2: the run itself failed.
"""
import os
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote

DB_NAME = re.compile(r'\.(db|sqlite|sqlite3)$', re.IGNORECASE)
HEADER = b'SQLite format 3\0'


class DbTextError(Exception):
    """A database file the gate cannot read."""


def is_db(path):
    """True when `path` (or raw bytes) begins with the 16-byte SQLite header."""
    if isinstance(path, (bytes, bytearray)):
        return bytes(path[:len(HEADER)]) == HEADER
    try:
        target = Path(path)
        if not stat.S_ISREG(target.stat().st_mode):
            return False
        with Path(path).open('rb') as handle:
            return handle.read(len(HEADER)) == HEADER
    except OSError:
        return False


CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f]')   # C0, DEL and C1: one comment line stays one line


def _text_or_bytes(raw):
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return raw


def value_lines(connection):
    """iterdump() writes values through SQL quote(): a NUL cuts a TEXT value and a BLOB is only hex. Comment lines add the readable text of both."""
    lines = []
    previous = connection.text_factory
    connection.text_factory = _text_or_bytes
    try:
        names = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'")]
        for name in names:
            quoted = '"' + name.replace('"', '""') + '"'
            for row in connection.execute(f'SELECT * FROM {quoted}'):
                for value in row:
                    if isinstance(value, str) and '\x00' in value:  # NULs as spaces, then removed (UTF-16 reads h o s t otherwise)
                        lines.append(f'-- NUL-text in {quoted}: ' + CONTROL.sub(' ', value))
                        lines.append(f'-- NUL-text in {quoted}: ' + CONTROL.sub(' ', value.replace('\x00', '')))
                    elif isinstance(value, bytes) and value:
                        lines.extend(f'-- BLOB-text in {quoted}: ' + CONTROL.sub(' ', text) for text in blob_texts(value))
    finally:
        connection.text_factory = previous
    return lines


def text_variants(data):
    """Readable text forms of `data`: NULs as spaces and removed, plus latin-1 when strict UTF-8 fails."""
    variants = [data]
    if b'\x00' in data:
        variants = [data.replace(b'\x00', b' '), data.replace(b'\x00', b'')]
    texts = []
    for variant in variants:
        try:
            texts.append(variant.decode('utf-8'))
        except UnicodeDecodeError:
            texts.append(variant.decode('utf-8', 'replace'))
            texts.append(variant.decode('latin-1'))
    return texts


# Compressed media: decoded as latin-1 or without NULs, their bytes are noise in which a short pattern matches by chance.
MEDIA = (b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff', b'GIF87a', b'GIF89a', b'wOFF', b'wOF2')


MEDIA_NAME = re.compile(r'\.(png|jpe?g|gif|webp|woff2?)$', re.I)


def file_texts(data, path):
    """The forms of a tracked file to match: a picture or font once as UTF-8 with replacement, anything else every way it can be read."""
    if MEDIA_NAME.search(str(path)) and (data.startswith(MEDIA) or (data[:4] == b'RIFF' and data[8:12] == b'WEBP')):      # name and bytes both
        return [data.decode('utf-8', 'replace')]
    return text_variants(data)


def blob_texts(value):
    """A BLOB with NULs reads twice (NULs as spaces, NULs removed), as TEXT does; a variant that is not UTF-8 also reads as latin-1."""
    return text_variants(value)


def dump_lines(path, label=None):
    """The dump of the SQLite file at `path` as a list of text lines; DbTextError (naming `label` or the path) when unreadable."""
    label = label or str(path)
    path = Path(path)
    try:
        info = path.stat()
    except OSError as error:
        raise DbTextError(f'{label}: cannot read the database: {error}') from error
    if not stat.S_ISREG(info.st_mode):
        raise DbTextError(f'{label}: not a regular file')
    try:
        with path.open('rb') as handle:
            head = handle.read(len(HEADER))
            size = os.fstat(handle.fileno()).st_size
    except OSError as error:
        raise DbTextError(f'{label}: cannot read the database: {error}') from error
    if head != HEADER:
        raise DbTextError(f'{label}: not an unencrypted SQLite database ({size} bytes)')
    uri = f'file:{quote(str(path.resolve()))}?mode=ro&immutable=1'
    try:
        connection = sqlite3.connect(uri, uri=True)
        try:
            connection.text_factory = lambda raw: raw.decode('utf-8', 'replace')
            free = connection.execute('PRAGMA freelist_count').fetchone()[0]
            if free:                                              # deleted rows can sit in free pages, which no read of the live rows shows (#1311)
                raise DbTextError(f'{label}: {free} free page(s) may still hold deleted rows the secrets check cannot read; '
                                  'run VACUUM on the file (sqlite3 FILE VACUUM) and commit it again (this check sees free pages only, not deleted cells inside live pages)')
            lines = list(connection.iterdump())
            lines.extend(value_lines(connection))
            return lines
        finally:
            connection.close()
    except sqlite3.Error as error:
        raise DbTextError(f'{label}: cannot dump the database: {error}') from error


def dump_bytes(data, label):
    """The same for a database held in memory (a staged blob): written to a temporary file first."""
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / 'blob.db'
        target.write_bytes(data)
        return dump_lines(target, label)


def private_hits(lines, label, pattern):
    """`label(dump):line` for every dump line that matches the private-names pattern."""
    return [f'{label}(dump):{number}' for number, line in enumerate(lines, 1) if pattern.search(line)]


def tracked(root):
    """Paths (relative, as git lists them) of tracked and untracked-not-ignored database files, or unreadable paths."""
    listing = subprocess.run(['git', '-C', str(root), '-c', 'core.fsmonitor=false', 'ls-files', '-z', '--cached', '--others',
                              '--exclude-standard'], check=True, capture_output=True).stdout
    names = [name.decode('utf-8', 'surrogateescape') for name in listing.split(b'\0') if name]
    selected = []
    for name in sorted(set(names)):
        target = Path(root) / name
        if not os.path.lexists(target):
            continue
        try:
            info = target.stat()
            if not stat.S_ISREG(info.st_mode):
                selected.append(name)
                continue
            with target.open('rb') as handle:
                head = handle.read(len(HEADER))
        except OSError:
            selected.append(name)
            continue
        if head == HEADER or DB_NAME.search(name):
            selected.append(name)
    return selected


def dump_tree(root, out):
    """Write the dump of every database of the tree under `out`; returns (written paths, error messages)."""
    written, errors = [], []
    for name in tracked(root):
        try:
            lines = dump_lines(Path(root) / name, name)
        except DbTextError as error:
            errors.append(str(error))
            continue
        target = Path(out) / (name + '.sql')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        written.append(name)
    return written, errors


def main(argv):
    if len(argv) != 3 or argv[1] != 'dump':
        print(__doc__.splitlines()[0], file=sys.stderr)
        return 2
    try:
        written, errors = dump_tree(Path.cwd(), argv[2])
    except Exception as error:  # an uncaught error exits 1; say it is the run, not a database
        print(f'db_text: the dump could not run: {error}', file=sys.stderr)
        return 2
    for message in errors:
        print(f'db_text: ERROR {message}', file=sys.stderr)
    print(f'db_text: {len(written)} database(s) dumped, {len(errors)} failed')
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
