"""The gate reads SQLite files as text: private names and secrets inside a .db are caught, an unreadable one fails."""
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from brickwork.demo.privacy import GENERIC
from scripts import check_private_names
from scripts.db_text import DbTextError, dump_bytes, dump_lines, dump_tree, is_db, private_hits
from tests import rendered

ROOT = Path(__file__).resolve().parents[1]

def generic():
    """The generic patterns only, whatever the maintainer's patterns file holds."""
    return re.compile('|'.join(GENERIC), re.IGNORECASE)


# built from pieces, so that this file itself holds neither a LAN address nor a key for the scans to find
LAN = '192.168.' + '7.7'
KEY = 'AKIA' + 'QYLPMN5HHHFPZAM2'


def make_db(path, value):
    connection = sqlite3.connect(path)
    connection.execute('create table note (id integer primary key, body text)')
    connection.execute('insert into note (body) values (?)', (value,))
    connection.commit()
    connection.close()
    return path


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), '-c', 'core.fsmonitor=false', *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, 'init', '-q')
    return tmp_path


def test_is_db(tmp_path):
    assert is_db(make_db(tmp_path / 'a.db', 'brick'))
    assert is_db(make_db(tmp_path / 'x.bak', 'brick'))
    (tmp_path / 'fake.db').write_text('not a database')
    (tmp_path / 'empty.db').write_bytes(b'')
    (tmp_path / 'db.py').write_text('x = 1\n')
    assert not is_db(tmp_path / 'fake.db')
    assert not is_db(tmp_path / 'empty.db')
    assert not is_db(tmp_path / 'db.py')


def test_clean_database_passes(tmp_path):
    lines = dump_lines(make_db(tmp_path / 'clean.db', 'just a brick'), 'clean.db')
    assert any('just a brick' in line for line in lines)
    assert private_hits(lines, 'clean.db', generic()) == []


def test_text_after_an_embedded_nul_reaches_the_dump_and_the_scan(tmp_path):
    lines = dump_lines(make_db(tmp_path / 'nul.db', 'ok\x00' + f'host {LAN} key {KEY}'), 'nul.db')
    assert any(KEY in line and LAN in line for line in lines)
    assert private_hits(lines, 'nul.db', generic()) != []


def test_dump_leaves_nothing_beside_the_source(tmp_path):
    make_db(tmp_path / 'a.db', 'x')
    before = sorted(p.name for p in tmp_path.iterdir())
    dump_lines(tmp_path / 'a.db')
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_private_name_in_a_database_is_caught_by_the_hook_path(repo, monkeypatch):
    make_db(repo / 'data.db', f'host {LAN}')
    git(repo, 'add', 'data.db')
    monkeypatch.chdir(repo)
    hits = check_private_names.scan()
    assert len(hits) == 1 and hits[0].startswith('data.db(dump):')


def test_clean_staged_database_passes_the_hook_path(repo, monkeypatch):
    make_db(repo / 'data.db', 'a brick')
    git(repo, 'add', 'data.db')
    monkeypatch.chdir(repo)
    assert check_private_names.scan() == []


def test_unreadable_staged_database_fails_the_hook_path(repo, monkeypatch, capsys):
    (repo / 'bad.db').write_bytes(os.urandom(4096))
    git(repo, 'add', 'bad.db')
    monkeypatch.chdir(repo)
    assert check_private_names.main() == 2   # the check could not run: never "clean"
    assert 'bad.db' in capsys.readouterr().err


def test_private_name_in_a_database_is_caught_by_the_land_path(tmp_path):
    from scripts.public_snapshot import scan
    make_db(tmp_path / 'data.sqlite', f'host {LAN}')
    hits = scan(tmp_path, ['data.sqlite'])
    assert len(hits) == 1 and hits[0].startswith('data.sqlite(dump):')


def test_corrupt_database_fails_and_is_named(tmp_path):
    (tmp_path / 'x.db').write_bytes(os.urandom(4096))
    with pytest.raises(DbTextError, match='x.db'):
        dump_lines(tmp_path / 'x.db', 'x.db')
    with pytest.raises(DbTextError, match='x.db'):
        dump_bytes(b'not a database', 'x.db')
    from scripts.public_snapshot import scan
    assert 'x.db' in scan(tmp_path, ['x.db'])[0]


def test_a_database_with_free_pages_is_refused_naming_vacuum(tmp_path):
    """#1311: a deleted row can still sit in a free page; the dump reads live rows only, so the gate refuses the file until it is vacuumed."""
    path = make_db(tmp_path / 'x.db', 'seed')
    connection = sqlite3.connect(path)
    connection.execute('insert into note (body) values (?)', (KEY + ' ' * 20000,))
    connection.commit()
    connection.execute('delete from note where id = 2')
    connection.commit()
    assert connection.execute('pragma freelist_count').fetchone()[0] > 0
    connection.close()
    with pytest.raises(DbTextError, match='x.db.*free page.*VACUUM'):
        dump_lines(path, 'x.db')
    with pytest.raises(DbTextError, match='VACUUM'):
        dump_bytes(path.read_bytes(), 'x.db')
    connection = sqlite3.connect(path)
    connection.execute('vacuum')
    connection.close()
    assert any('seed' in line for line in dump_lines(path, 'x.db'))     # vacuumed: it dumps again


def test_dump_command_fails_on_a_corrupt_file_and_names_it(repo, tmp_path):
    make_db(repo / 'ok.db', 'fine')
    (repo / 'sub').mkdir()
    (repo / 'sub' / 'x.db').write_bytes(os.urandom(2048))
    out = tmp_path / 'out'
    result = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'db_text.py'), 'dump', str(out)], cwd=repo, capture_output=True, text=True)
    assert result.returncode == 1
    assert 'sub/x.db' in result.stderr
    assert (out / 'ok.db.sql').is_file()


def test_planted_secret_is_found_in_the_dump_and_missed_in_the_binary(repo, tmp_path):
    if not shutil.which('gitleaks'):
        rendered.unavailable('gitleaks is not installed, so the planted-secret test cannot run')
    make_db(repo / 'keys.db', f'aws_access_key_id = {KEY}')
    binary = subprocess.run(['gitleaks', 'dir', '--no-banner', str(repo / 'keys.db')], capture_output=True, text=True)
    assert binary.returncode == 0, 'gitleaks read the binary database: this test no longer shows a gap'   # the gap that was
    dumps = tmp_path / 'dumps'
    written, errors = dump_tree(repo, dumps)   # untracked, not ignored: listed too
    assert written == ['keys.db'] and not errors
    text = subprocess.run(['gitleaks', 'dir', '--no-banner', '.'], cwd=dumps, capture_output=True, text=True)
    assert text.returncode == 1 and 'leaks found: 1' in text.stderr


def make_table_db(path, table, column_type, value):
    connection = sqlite3.connect(path)
    connection.execute(f'create table {table} (id integer primary key, body {column_type})')
    connection.execute(f'insert into {table} (body) values (?)', (value,))
    connection.commit()
    connection.close()
    return path


def test_a_table_named_like_the_sqlite_prefix_is_still_scanned(tmp_path):
    path = make_table_db(tmp_path / 'a.db', 'sqlite3_cache', 'text', 'ok\x00host ' + LAN)
    assert any(LAN in line for line in dump_lines(path))


def test_a_blob_value_reaches_the_scan_as_text(tmp_path):
    path = make_table_db(tmp_path / 'a.db', 'note', 'blob', ('host ' + LAN).encode())
    assert any(LAN in line for line in dump_lines(path))


def test_a_utf16_text_value_reaches_the_scan_as_text(tmp_path):
    path = make_table_db(tmp_path / 'a.db', 'note', 'text', ('host ' + LAN).encode('utf-16le').decode('latin-1'))
    assert any(LAN in line for line in dump_lines(path))


def test_a_blob_with_a_nul_also_reads_with_the_nul_as_a_space(tmp_path):
    path = make_table_db(tmp_path / 'a.db', 'note', 'blob', b'name\x00' + LAN.encode())
    assert any('name ' + LAN in line for line in dump_lines(path))


def test_a_latin1_blob_reads_with_its_umlaut(tmp_path):
    path = make_table_db(tmp_path / 'a.db', 'note', 'blob', 'Müller'.encode('latin-1'))
    assert any('Müller' in line for line in dump_lines(path))


def test_a_blob_with_a_nul_reads_with_the_nul_removed(tmp_path):
    path = make_table_db(tmp_path / 'a.db', 'note', 'blob', b'name\x00' + LAN.encode())
    assert f'-- BLOB-text in "note": name{LAN}' in dump_lines(path)


def test_a_non_utf8_text_cell_gets_blob_text_lines(tmp_path):
    path = tmp_path / 'a.db'
    connection = sqlite3.connect(path)
    connection.execute('create table note (id integer primary key, body text)')
    connection.execute('insert into note (body) values (cast(? as text))', ('Müller'.encode('latin-1'),))
    connection.commit()
    connection.close()
    assert '-- BLOB-text in "note": Müller' in dump_lines(path)


def test_private_name_in_a_sqlite_bak_file_fails_hook_and_snapshot(repo, monkeypatch):
    from scripts.public_snapshot import scan
    make_db(repo / 'x.bak', f'host {LAN}')
    git(repo, 'add', 'x.bak')
    monkeypatch.chdir(repo)
    hook_hits = check_private_names.scan()
    assert len(hook_hits) == 1 and hook_hits[0].startswith('x.bak(dump):')
    snapshot_hits = scan(repo, ['x.bak'])
    assert len(snapshot_hits) == 1 and snapshot_hits[0].startswith('x.bak(dump):')


def test_private_name_in_a_latin1_file_fails_hook_and_snapshot(repo, monkeypatch):
    from scripts.public_snapshot import scan
    (repo / 'notes.txt').write_bytes(f'M\xfcller host {LAN}\n'.encode('latin-1'))
    git(repo, 'add', 'notes.txt')
    monkeypatch.chdir(repo)
    assert check_private_names.scan() == ['notes.txt:1']
    assert scan(repo, ['notes.txt']) == ['notes.txt:1']


def test_non_ascii_private_name_in_a_latin1_file_fails_hook_and_snapshot(repo, monkeypatch):
    from scripts import public_snapshot
    monkeypatch.setattr(public_snapshot, 'PRIVATE', re.compile('Müller'))
    (repo / 'latin1.txt').write_bytes('Müller\n'.encode('latin-1'))
    git(repo, 'add', 'latin1.txt')
    monkeypatch.chdir(repo)
    assert check_private_names.scan() == ['latin1.txt:1']
    assert public_snapshot.scan(repo, ['latin1.txt']) == ['latin1.txt:1']


def test_private_name_in_a_utf16_file_fails_hook_and_snapshot(repo, monkeypatch):
    from scripts.public_snapshot import scan
    (repo / 'u16.txt').write_bytes(f'host {LAN}\n'.encode('utf-16-le'))
    git(repo, 'add', 'u16.txt')
    monkeypatch.chdir(repo)
    assert check_private_names.scan() == ['u16.txt:1']
    assert scan(repo, ['u16.txt']) == ['u16.txt:1']


def test_private_name_in_an_svg_fails_hook_and_snapshot(repo, monkeypatch):
    from scripts.public_snapshot import scan
    (repo / 'x.svg').write_text(f'<svg><text>host {LAN}</text></svg>\n')
    git(repo, 'add', 'x.svg')
    monkeypatch.chdir(repo)
    assert check_private_names.scan() == ['x.svg:1']
    assert scan(repo, ['x.svg']) == ['x.svg:1']


def test_dangling_db_symlink_fails(repo, tmp_path, monkeypatch, capsys):
    from scripts.public_snapshot import scan
    (repo / 'dangling.db').symlink_to(repo / 'missing.db')
    git(repo, 'add', 'dangling.db')
    out = tmp_path / 'out'
    result = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'db_text.py'), 'dump', str(out)],
                            cwd=repo, capture_output=True, text=True)
    assert result.returncode == 1 and 'dangling.db' in result.stderr
    assert 'dangling.db' in scan(repo, ['dangling.db'])[0]
    monkeypatch.chdir(repo)
    assert check_private_names.main() == 2
    assert 'dangling.db' in capsys.readouterr().err


def test_zero_byte_db_file_fails(repo, tmp_path, monkeypatch, capsys):
    from scripts.public_snapshot import scan
    (repo / 'empty.db').write_bytes(b'')
    git(repo, 'add', 'empty.db')
    with pytest.raises(DbTextError, match='empty.db.*0 bytes'):
        dump_lines(repo / 'empty.db', 'empty.db')
    out = tmp_path / 'out'
    result = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'db_text.py'), 'dump', str(out)],
                            cwd=repo, capture_output=True, text=True)
    assert result.returncode == 1 and 'empty.db' in result.stderr
    assert 'empty.db' in scan(repo, ['empty.db'])[0]
    monkeypatch.chdir(repo)
    assert check_private_names.main() == 2
    assert 'empty.db' in capsys.readouterr().err


def test_non_sqlite_db_error_names_path_and_length_without_content(tmp_path):
    from scripts.public_snapshot import scan
    payload = b'SECRET_BYTES_MUST_NOT_LEAK_INTO_LOGS'
    (tmp_path / 'fake.db').write_bytes(payload)
    with pytest.raises(DbTextError) as exc_info:
        dump_lines(tmp_path / 'fake.db', 'fake.db')
    message = str(exc_info.value)
    assert 'fake.db' in message and str(len(payload)) in message
    assert 'SECRET_BYTES' not in message and repr(payload[:16]) not in message
    hit = scan(tmp_path, ['fake.db'])[0]
    assert 'fake.db' in hit and str(len(payload)) in hit and 'SECRET_BYTES' not in hit


def test_deleted_tracked_file_is_skipped_by_tracked_and_dump_tree(repo, tmp_path):
    from scripts.db_text import tracked
    make_db(repo / 'gone.db', 'brick')
    make_db(repo / 'kept.db', 'brick')
    git(repo, 'add', 'gone.db', 'kept.db')
    (repo / 'gone.db').unlink()
    assert tracked(repo) == ['kept.db']
    written, errors = dump_tree(repo, tmp_path / 'out')
    assert written == ['kept.db'] and errors == []


def test_fifo_and_directory_named_db_fail_without_opening(repo, tmp_path):
    from scripts.db_text import tracked
    from scripts.public_snapshot import scan
    (repo / 'fifo.db').write_bytes(b'')
    (repo / 'dir.db').write_bytes(b'')
    git(repo, 'add', 'fifo.db', 'dir.db')
    (repo / 'fifo.db').unlink()
    (repo / 'dir.db').unlink()
    os.mkfifo(repo / 'fifo.db')
    (repo / 'dir.db').mkdir()
    assert tracked(repo) == ['dir.db', 'fifo.db']
    for name in ('fifo.db', 'dir.db'):
        with pytest.raises(DbTextError, match=name):
            dump_lines(repo / name, name)
    written, errors = dump_tree(repo, tmp_path / 'out')
    assert written == []
    assert any('fifo.db' in error for error in errors)
    assert any('dir.db' in error for error in errors)
    assert scan(repo, ['fifo.db', 'dir.db']) == ['fifo.db: not a regular file', 'dir.db: not a regular file']


def test_a_picture_is_matched_once_and_other_binary_files_every_way():
    from scripts.db_text import file_texts
    latin = b'M\xfcller'
    assert not any('\xfc' in text for text in file_texts(b'\x89PNG\r\n\x1a\n' + latin, 'a.png'))
    assert any('M\xfcller' in text for text in file_texts(b'%PDF-1.4 ' + latin, 'a.pdf'))
    assert any('M\xfcller' in text for text in file_texts(b'GIF89a ' + latin, 'notes.txt'))      # a picture's first bytes on a text file change nothing


def test_the_snapshot_scan_skips_a_file_deleted_in_the_working_tree(tmp_path):
    from scripts.public_snapshot import scan
    assert scan(tmp_path, ['docs/gone.md']) == []
