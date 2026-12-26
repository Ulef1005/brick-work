"""#1757: stored BrickLink price replies keep no `data.price_detail`, and old ones are trimmed after a proven backup. Invented data only."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import select
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time

from flask import Flask
import pytest

from brickwork.app import setup_app
from brickwork.core import drainer
from brickwork.core.connect import connect
from brickwork.core.sources import base
from brickwork.core.sources.bricklink import BrickLink
from brickwork.store4 import price_trim, swap
from brickwork.store4.connect import HERE, SCHEMA_VERSION
from brickwork.web.cli import main
from tests.app4 import Coll, coll, pair, world  # noqa: F401 (fixtures)
from tests.sources4 import Net, keyed, price_reply, unkeyed
from tests.test_store4_upgrade import _strip_410

ROOT = Path(__file__).resolve().parents[1]
KIND = '/items/SET/1000-1/price'
DELETED = ('older', 'oldest')
STRIPPED = ('newest', 'other_key', 'failed_detail')
KILL = '''
import os, sys
from brickwork.store4 import price_trim
price_trim.BATCH = 1
price_trim._point = lambda name: os._exit(9) if name == sys.argv[3] else None
price_trim.run(sys.argv[1], sys.argv[2])
'''
HOOK = '''
import os, socket, sqlite3
_real_connect = sqlite3.connect
_calls = 0
_held = None
def _connect(*args, **kwargs):
    db = _real_connect(*args, **kwargs)
    def _progress():
        global _calls, _held
        if db.in_transaction:
            _calls += 1
            if _calls == 100:
                _held = socket.create_connection(('127.0.0.1', __PORT__))
                _held.sendall(f'{os.getpid()}\\n'.encode())
                _held.recv(1)
        return 0
    db.set_progress_handler(_progress, 1)
    return db
sqlite3.connect = _connect
'''
DRIVER = f'''
import sys
from brickwork.store4 import price_trim
price_trim.VACUUM_CODE = {HOOK!r}.replace('__PORT__', sys.argv[3]) + price_trim.VACUUM_CODE
price_trim.run(sys.argv[1], sys.argv[2])
'''


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    unkeyed(monkeypatch)
    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    monkeypatch.setattr(base, 'transport', lambda request: (_ for _ in ()).throw(AssertionError('network forbidden')))
    monkeypatch.setattr(base.time, 'sleep', lambda _: None)


def detailed(average='12.5', **data):
    """A price reply with the part nothing reads."""
    reply = price_reply(average=average)
    reply['data'].update(price_detail=[{'quantity': 1, 'unit_price': average, 'seller_country_code': 'DE'}], **data)
    return reply


def seed(path):
    """Old data: replies stored before #1757, and no `price_trim` state. Returns the row ids by name; the newest reply has the lowest id."""
    full = lambda average: json.dumps(detailed(average))
    rows = {
        'newest': ('bricklink', KIND, '{}', full('12'), 3, 'success'),
        'oldest': ('bricklink', KIND, '{}', full('10'), 1, 'success'),
        'older': ('bricklink', KIND, '{}', full('11'), 2, 'success'),
        'failed': ('bricklink', KIND, '{}', '{"meta": {"code": 404}}', 1, 'failed'),
        'failed_detail': ('bricklink', KIND, '{}', full('x'), 4, 'failed'),
        'invalid': ('bricklink', KIND, '{}', '{"data": {"price_detail": [', 5, 'failed'),
        'other_key': ('bricklink', KIND, '{"new_or_used": "N"}', full('5'), 1, 'success'),
        'no_price': ('bricklink', '/items/SET/price', '{}', full('6'), 1, 'success'),
        'order': ('bricklink', 'order_document:xml', '1', '<ORDER>price_detail \u00e9</ORDER>', 1, 'success'),
        'subsets': ('bricklink', 'subsets', '1000-1', full('7'), 1, 'success'),
        'set_parts': ('rebrickable', 'set_parts', '1000-1', '{"results": [ ]}', 1, 'success'),
        'figure_miss': ('brickowl', 'figure_miss', 'fig-000004', '{"data": {"price_detail": [ ]}}', 1, 'success'),
    }
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM meta WHERE key LIKE 'price_trim%'")
        return {name: db.execute('INSERT INTO source_record(source, kind, key, payload, digest, bytes, fetched_at, status) VALUES(?, ?, ?, ?, ?, ?, ?, ?)',
                                 (source, kind, key, payload, hashlib.sha256(payload.encode()).hexdigest(), len(payload.encode()),
                                  f'2026-10-0{day}T12:00:00.000Z', status)).lastrowid
                for name, (source, kind, key, payload, day, status) in rows.items()}


def records(path):
    with closing(sqlite3.connect(path)) as db:
        return {r[0]: r for r in db.execute('SELECT id, source, kind, key, payload, digest, bytes, job_id, fetched_at, status FROM source_record')}


def prices(path):
    with closing(sqlite3.connect(path)) as db:
        return [sorted(map(repr, db.execute(f'SELECT * FROM {table}'))) for table in ('price_observation', 'price_current')]


def meta(path):
    with closing(sqlite3.connect(path)) as db:
        return dict(db.execute('SELECT key, value FROM meta'))


def set_meta(path, **values):
    with closing(sqlite3.connect(path)) as db, db:
        db.executemany('INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)', values.items())


def backups(path):
    return sorted(path.parent.glob(path.name + '.before-price-trim-*'))


def trim(path):
    return price_trim.run(path, path.with_name('catalogue.db'))


def check_trimmed(before, after, ids):
    """`after` is `before` without the older successes and without `price_detail`; every other row is byte-identical."""
    assert set(after) == set(before) - {ids[n] for n in DELETED}
    for name in set(ids) - set(DELETED) - set(STRIPPED):
        assert after[ids[name]] == before[ids[name]], name
    for name in STRIPPED:
        old, new = before[ids[name]], after[ids[name]]
        reply = json.loads(old[4])
        del reply['data']['price_detail']
        assert json.loads(new[4]) == reply and new[6] == len(new[4].encode()) < old[6], name
        assert new[:4] + new[5:6] + new[7:] == old[:4] + old[5:6] + old[7:], name


def test_the_rule_is_the_same_in_python_and_sql():
    with closing(sqlite3.connect(':memory:')) as db:
        for source, kind, expected in (('bricklink', KIND, True), ('bricklink', '/items/PART/3001/price', True), ('bricklink', '/items/SET/price', False),
                                       ('bricklink', KIND + 's', False), ('bricklink', KIND.upper(), False), ('brickowl', KIND, False)):
            found = db.execute(f'SELECT {price_trim.PRICE_SQL} FROM (SELECT ? AS source, ? AS kind)', (source, kind)).fetchone()[0]
            assert bool(found) is price_trim.is_price(source, kind) is expected, (source, kind)


def test_strip_detail_changes_only_a_reply_with_the_detail():
    assert price_trim.strip_detail('{"data": {"a": "\u00e9", "price_detail": []}, "meta": 1}') == '{"data":{"a":"\u00e9"},"meta":1}'
    for text in ('{"data": {"price_detail": [', '[ 1 ]', '{"data": [ ]}', '{"price_detail": 1}', '{"data": { }}', ''):
        assert price_trim.strip_detail(text) == text
    price_trim.strip_detail('{"data": {"a": "\\ud800", "price_detail": []}}').encode()      # a lone surrogate stays storable


# ---------- the write path ----------

def test_guard_a_no_stored_price_reply_keeps_price_detail(coll, monkeypatch):
    keyed(monkeypatch, 'bricklink')
    keep, good = coll.item('sets', '1000-1'), detailed()
    BrickLink(coll.db, http=Net(good)).price(keep, None, 'used')
    with pytest.raises(base.InvalidReply):
        BrickLink(coll.db, http=Net(detailed(total_quantity='x'))).price(keep, None, 'used')
    rows = coll.db.execute('SELECT payload, bytes, digest, status FROM source_record ORDER BY id').fetchall()
    assert [r['status'] for r in rows] == ['success', 'failed']
    assert all('price_detail' not in r['payload'] and r['bytes'] == len(r['payload'].encode()) for r in rows)
    assert rows[0]['digest'] == hashlib.sha256(json.dumps(good).encode()).hexdigest()
    assert [r[0] for r in coll.db.execute('SELECT price FROM price_observation')] == ['12.5']


def test_guard_b_repeated_price_fetches_do_not_grow_the_table(coll, monkeypatch):
    keyed(monkeypatch, 'bricklink')
    keep = coll.item('sets', '1000-1')
    for average in ('10', '11', '10'):
        BrickLink(coll.db, http=Net(detailed(average))).price(keep, None, 'used')
        rows = coll.db.execute('SELECT payload FROM source_record').fetchall()
        assert len(rows) == 1 and json.loads(rows[0][0])['data']['qty_avg_price'] == average
    assert [r[0] for r in coll.db.execute('SELECT price FROM price_observation ORDER BY id')] == ['10', '11', '10']
    coll.sql('UPDATE source_record SET payload=?', (json.dumps(detailed('10')),))
    BrickLink(coll.db, http=Net(detailed('10'))).price(keep, None, 'used')                  # the same reply again: the stored one is trimmed too
    assert 'price_detail' not in coll.db.execute('SELECT payload FROM source_record').fetchone()[0]


def test_a_pending_trim_deletes_nothing_and_leaves_a_stored_payload(coll, monkeypatch):
    keyed(monkeypatch, 'bricklink')
    keep, old = coll.item('sets', '1000-1'), json.dumps(detailed('10'))
    BrickLink(coll.db, http=Net(detailed('10'))).price(keep, None, 'used')
    coll.sql("DELETE FROM meta WHERE key='price_trim'")
    coll.sql('UPDATE source_record SET payload=?, bytes=?', (old, len(old)))
    for average in ('10', '11'):
        BrickLink(coll.db, http=Net(detailed(average))).price(keep, None, 'used')
    rows = [tuple(r) for r in coll.db.execute('SELECT payload, bytes FROM source_record ORDER BY id')]
    assert len(rows) == 2 and rows[0] == (old, len(old)) and 'price_detail' not in rows[1][0]
    assert [r[0] for r in coll.db.execute('SELECT price FROM price_observation ORDER BY id')] == ['10', '10', '11']


# ---------- the trim ----------

def test_the_trim_removes_only_the_detail_and_older_replies(pair):
    with closing(connect(pair)) as db:
        made = Coll(db)
        made.price(made.item('sets', '1000-1'), '10')
        made.price(made.item('sets', '1000-1'), '12')
    ids = seed(pair)
    before, money = records(pair), prices(pair)
    assert len(money[0]) == 2 and len(money[1]) == 1
    result = trim(pair)
    assert result['status'] == 'done' and meta(pair)['price_trim'] == 'done'
    check_trimmed(before, records(pair), ids)
    assert prices(pair) == money
    (backup,) = backups(pair)
    assert result['backup'] == str(backup) and result['backup_bytes'] == backup.stat().st_size and meta(pair)['price_trim_backup'] == backup.name
    assert records(backup) == before and prices(backup) == money and backup.stat().st_mode & 0o777 == 0o600
    after = records(pair)
    assert trim(pair)['status'] == 'done' and backups(pair) == [backup] and records(pair) == after


def test_the_vacuum_makes_the_file_smaller(pair):
    seed(pair)
    large = json.dumps(detailed('9', filler='x' * 20000))
    with closing(sqlite3.connect(pair)) as db, db:
        db.executemany('INSERT INTO source_record(source, kind, key, payload, digest, bytes, fetched_at, status) VALUES(?, ?, ?, ?, ?, ?, ?, ?)',
                       [('bricklink', KIND, '{}', large, f'large{n}', len(large), f'2025-01-01T00:00:00.{n:03}Z', 'success') for n in range(200)])
    before = pair.stat().st_size
    assert trim(pair)['status'] == 'done'
    with closing(sqlite3.connect(pair)) as db:
        assert db.execute('PRAGMA freelist_count').fetchone()[0] == 0
    assert pair.stat().st_size < before


def test_the_vacuum_child_puts_its_temporary_file_beside_the_database(pair, monkeypatch):
    seed(pair)
    monkeypatch.setenv('SQLITE_TMPDIR', '/elsewhere')
    real, calls = subprocess.run, []

    def run(command, **options):
        calls.append((command, options))
        return real(command, **options)

    monkeypatch.setattr(price_trim.subprocess, 'run', run)
    assert trim(pair)['status'] == 'done'
    ((command, options),) = calls
    assert command[0] == sys.executable and command[-1] == str(pair) and not options.get('shell')
    assert options['env'] == dict(os.environ, SQLITE_TMPDIR=str(pair.parent))
    assert os.environ['SQLITE_TMPDIR'] == '/elsewhere'


def test_a_failed_vacuum_child_is_reported_in_one_line_and_tried_again(pair, monkeypatch):
    seed(pair)
    with monkeypatch.context() as patch:
        patch.setattr(price_trim, 'VACUUM_CODE', 'import sys; sys.exit("a first line\\ndisk trouble")')
        result = trim(pair)
    assert result['status'] == 'trimmed' and 'not smaller yet: disk trouble.' in result['message'] and '\n' not in result['message']
    assert meta(pair)['price_trim'] == 'trimmed'
    assert trim(pair)['status'] == 'done'


def test_a_listed_reply_that_is_the_newest_again_is_not_deleted(pair):
    ids = seed(pair)
    before = set(records(pair))
    with closing(sqlite3.connect(pair, isolation_level=None)) as db:
        delete, _ = price_trim._work(db)
        assert set(delete) == {ids[n] for n in DELETED}
        db.execute("UPDATE source_record SET fetched_at='2099-01-01T00:00:00.000Z' WHERE id=?", (ids['oldest'],))      # received again after the listing
        price_trim._trim(db, delete, [])
    assert set(records(pair)) == before - {ids['older']}


def test_a_collection_with_nothing_to_trim_gets_no_backup(pair):
    with closing(sqlite3.connect(pair)) as db, db:
        db.execute("DELETE FROM meta WHERE key='price_trim'")
    result = trim(pair)
    assert (result['status'], result['backup']) == ('nothing', None) and backups(pair) == [] and meta(pair)['price_trim'] == 'done'


def test_a_new_collection_is_done_and_a_missing_or_foreign_file_is_left_alone(pair, tmp_path):
    assert meta(pair)['price_trim'] == 'done'
    assert trim(tmp_path / 'none.db')['status'] == 'missing' and not (tmp_path / 'none.db').exists()
    other = tmp_path / 'other.db'
    with closing(sqlite3.connect(other)) as db, db:
        db.execute('CREATE TABLE x(y)')
    before = other.read_bytes()
    with pytest.raises(price_trim.TrimError, match='not a Brick Work 4 collection'):
        trim(other)
    set_meta(pair, schema_version='99.0', price_trim='backed_up')
    with pytest.raises(price_trim.TrimError, match='newer than this image'):
        trim(pair)
    assert other.read_bytes() == before and backups(other) == backups(pair) == []


def test_a_49_file_is_backed_up_before_its_upgrade(tmp_path):
    path = tmp_path / 'brickwork.db'
    with closing(sqlite3.connect(path)) as db:
        db.executescript(_strip_410((HERE / 'brickwork.sql').read_text()))
        db.executemany('INSERT INTO meta(key,value) VALUES(?,?)', [('schema_version', '4.9'), ('install_id', 'x'), ('created_at', 'y')])
        db.commit()
    ids = seed(path)
    before = records(path)
    assert trim(path)['status'] == 'done'
    (backup,) = backups(path)
    assert meta(backup)['schema_version'] == '4.9' and records(backup) == before
    assert meta(path)['schema_version'] == SCHEMA_VERSION and meta(path)['price_trim'] == 'done'
    check_trimmed(before, records(path), ids)


# ---------- the backup ----------

def test_a_database_name_with_part_in_it_reuses_its_backup(pair):
    path = pair.with_name('my.parts.db')
    shutil.copy(pair, path)
    ids = seed(path)
    before = records(path)
    first = price_trim._back_up(path)
    left = first.with_name(first.name + '.part')
    left.write_bytes(b'unfinished')
    result = trim(path)
    assert result['status'] == 'done' and result['backup'] == str(first) and backups(path) == [first]
    check_trimmed(before, records(path), ids)


@pytest.mark.parametrize('damage', ['corrupt', 'one_page', 'incomplete'])
def test_a_bad_recorded_backup_is_not_trusted_and_not_deleted(pair, damage):
    ids = seed(pair)
    before = records(pair)
    first = price_trim._back_up(pair)
    if damage == 'corrupt':
        first.write_bytes(b'not a database ' * 500)
    elif damage == 'one_page':                          # an index of another table: only quick_check sees it
        with closing(sqlite3.connect(first)) as db:
            size = db.execute('PRAGMA page_size').fetchone()[0]
            page = db.execute("SELECT rootpage FROM sqlite_master WHERE name='event_at'").fetchone()[0]
        with first.open('r+b') as file:
            file.seek((page - 1) * size)
            file.write(b'\xff' * size)
        assert records(first) == before
    else:
        with closing(sqlite3.connect(first)) as db, db:
            db.execute('DELETE FROM source_record WHERE id=?', (ids['oldest'],))
    set_meta(pair, price_trim='backed_up', price_trim_backup=first.name)
    kept = first.read_bytes()
    result = trim(pair)
    assert result['status'] == 'done' and len(backups(pair)) == 2 and result['backup'] == str(backups(pair)[1])
    assert first.read_bytes() == kept and records(backups(pair)[1]) == before
    check_trimmed(before, records(pair), ids)


def test_a_reply_written_after_the_backup_does_not_need_a_new_one(pair):
    ids = seed(pair)
    first = price_trim._back_up(pair)
    late = json.dumps(price_reply(average='20'))
    with closing(sqlite3.connect(pair)) as db, db:
        for n, at in enumerate(('2099-01-01T00:00:00.000Z', '2099-01-02T00:00:00.000Z')):
            db.execute('INSERT INTO source_record(source, kind, key, payload, digest, bytes, fetched_at, status) VALUES(?, ?, ?, ?, ?, ?, ?, ?)',
                       ('bricklink', KIND, '{}', late, f'late{n}', len(late), at, 'success'))
    assert trim(pair)['status'] == 'done' and backups(pair) == [first]
    left = [r[5] for r in records(pair).values() if r[2:4] == (KIND, '{}') and r[9] == 'success']
    assert left == ['late1'] and ids['newest'] not in records(pair)


def test_without_space_for_the_backup_nothing_changes(pair, monkeypatch):
    seed(pair)
    before = records(pair)
    monkeypatch.setattr(price_trim, '_free', lambda folder: 0)
    with pytest.raises(price_trim.TrimError, match=r'needs \d+ bytes'):
        trim(pair)
    assert records(pair) == before and backups(pair) == [] and 'price_trim' not in meta(pair)


# ---------- stopped, refused, retried ----------

def kill(path, point):
    done = subprocess.run([sys.executable, '-c', KILL, str(path), str(path.with_name('catalogue.db')), point], cwd=ROOT, capture_output=True, text=True)
    assert done.returncode in (0, 9), done.stderr
    return done.returncode == 9


def uninterrupted(pair, tmp_path):
    """The rows and prices that a trim nobody stopped leaves, from a copy of the pair."""
    (tmp_path / 'reference').mkdir()
    for name in ('brickwork.db', 'catalogue.db'):
        shutil.copy(pair.with_name(name), tmp_path / 'reference' / name)
    reference = tmp_path / 'reference' / 'brickwork.db'
    assert trim(reference)['status'] == 'done'
    return records(reference), prices(reference)


def check_sound(path):
    with closing(sqlite3.connect(path)) as db:
        assert db.execute('PRAGMA integrity_check').fetchall() == [('ok',)] and db.execute('PRAGMA foreign_key_check').fetchall() == []


@pytest.mark.parametrize('point', ['backup_part', 'backup_done', 'batch', 'trimmed', 'vacuumed'])
def test_a_killed_trim_is_finished_by_the_next_run(pair, tmp_path, point):
    seed(pair)
    expected = uninterrupted(pair, tmp_path)
    assert kill(pair, point)
    left = backups(pair)
    assert len(left) == 1 and left[0].name.endswith('.part') is (point == 'backup_part')
    result = trim(pair)
    assert result['status'] == 'done' and meta(pair)['price_trim'] == 'done'
    assert (records(pair), prices(pair)) == expected
    check_sound(pair)
    assert result['backup'] == str(backups(pair)[0]) and len(backups(pair)) == 1
    if point != 'backup_part':
        assert backups(pair) == left


def test_a_trim_killed_after_every_batch_still_ends_the_same(pair, tmp_path):
    seed(pair)
    expected = uninterrupted(pair, tmp_path)
    kills = 0
    while kill(pair, 'batch'):
        kills += 1
        assert kills <= len(DELETED + STRIPPED)
    assert kills == len(DELETED + STRIPPED) and meta(pair)['price_trim'] == 'done'
    assert (records(pair), prices(pair)) == expected and len(backups(pair)) == 1
    check_sound(pair)


def _wait_gone(pid, timeout=60):
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        assert time.monotonic() < deadline, f'child process {pid} is still alive'
        select.select([], [], [], 0.01)


@pytest.mark.parametrize('sig, finish', [(signal.SIGTERM, True), (signal.SIGKILL, True), (signal.SIGKILL, False)])
def test_a_trim_killed_while_the_vacuum_runs_leaves_no_child_without_the_lock(pair, tmp_path, sig, finish):
    seed(pair)
    expected = uninterrupted(pair, tmp_path)
    server = socket.socket()
    server.settimeout(60)
    server.bind(('127.0.0.1', 0))
    server.listen(1)
    port = server.getsockname()[1]
    parent = child = connection = None
    gone = False
    try:
        parent = subprocess.Popen([sys.executable, '-c', DRIVER, str(pair), str(pair.with_name('catalogue.db')), str(port)],
                                  cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        connection, _ = server.accept()
        connection.settimeout(60)
        data = b''
        while b'\n' not in data:
            chunk = connection.recv(64)
            assert chunk, 'the VACUUM child ended before sending its pid'
            data += chunk
        child = int(data.split(b'\n', 1)[0])
        with closing(sqlite3.connect(pair, timeout=0, isolation_level=None)) as other:
            with pytest.raises(sqlite3.OperationalError, match='locked'):
                other.execute('BEGIN IMMEDIATE')
            version = other.execute('PRAGMA schema_version').fetchone()[0]
        parent.send_signal(sig)
        assert parent.wait(timeout=60) == -sig
        os.kill(child, 0)
        with pytest.raises(price_trim.TrimError, match='another trim is running'):
            trim(pair)
        if finish:
            connection.shutdown(socket.SHUT_WR)
        else:
            os.kill(child, signal.SIGKILL)
        try:
            while connection.recv(1):
                pass
        except ConnectionResetError:
            pass
        _wait_gone(child)
        gone = True
        with swap.build_lock(pair.with_name(pair.name + '.price-trim')):
            pass
        check_sound(pair)
        with closing(sqlite3.connect(pair)) as db:                               # a VACUUM that ended raises the schema version
            assert (db.execute('PRAGMA schema_version').fetchone()[0] > version) is finish
        assert meta(pair)['price_trim'] == 'trimmed'
        assert trim(pair)['status'] == 'done'
        assert (records(pair), prices(pair)) == expected and len(backups(pair)) == 1
        check_sound(pair)
    finally:
        if parent is not None and parent.poll() is None:
            parent.kill()
            parent.wait(timeout=60)
        if child is not None and not gone:
            try:
                os.kill(child, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if connection is not None:
            connection.close()
        server.close()


def test_low_space_at_the_vacuum_leaves_it_for_the_next_run(pair, monkeypatch):
    ids = seed(pair)
    before = records(pair)
    with monkeypatch.context() as patch:
        answers = iter((10 ** 15, 0))
        patch.setattr(price_trim, '_free', lambda folder: next(answers))
        result = trim(pair)
    assert result['status'] == 'trimmed' and 'bytes' in result['message'] and meta(pair)['price_trim'] == 'trimmed'
    check_trimmed(before, records(pair), ids)
    again = trim(pair)
    assert again['status'] == 'done' and again['backup'] == result['backup'] and len(backups(pair)) == 1


def test_a_reader_during_the_vacuum_leaves_it_for_the_next_run(pair):
    ids = seed(pair)
    before = records(pair)
    with closing(sqlite3.connect(pair, isolation_level=None)) as reader:
        reader.execute('BEGIN')
        reader.execute('SELECT count(*) FROM source_record').fetchone()                     # the read transaction holds its snapshot
        result = trim(pair)
        assert result['status'] == 'trimmed' and 'another process is using the collection' in result['message']
        assert meta(pair)['price_trim'] == 'trimmed'
    assert trim(pair)['status'] == 'done' and meta(pair)['price_trim'] == 'done' and len(backups(pair)) == 1
    check_trimmed(before, records(pair), ids)


def test_a_second_run_at_the_same_time_is_refused(pair):
    seed(pair)
    before = records(pair)
    with swap.build_lock(pair.with_name(pair.name + '.price-trim')):
        with pytest.raises(price_trim.TrimError, match='another trim is running'):
            trim(pair)
    assert pair.with_name('brickwork.db.price-trim.lock').exists() and records(pair) == before and backups(pair) == []


# ---------- the warning at the start of the app ----------

@pytest.mark.parametrize('pending, locked, warned', [(True, False, True), (False, False, False), (True, True, False)])
def test_the_app_warns_at_its_start_while_the_trim_is_pending(pair, monkeypatch, caplog, pending, locked, warned):
    if pending:
        seed(pair)
    monkeypatch.setenv('BW_DB_PATH', str(pair))
    if locked:
        monkeypatch.setenv('BW_READ_ONLY', '1')
    monkeypatch.setattr(drainer, 'enabled', lambda: False)
    app = Flask('wsgi', root_path=str(ROOT))
    app.config['BRICKWORK_DB_PATH'] = str(pair)
    with caplog.at_level('WARNING'):
        setup_app(app)
    assert any('brickwork trim-prices' in r.getMessage() for r in caplog.records) is warned


# ---------- the command ----------

def test_the_command_trims_and_names_the_backup(pair, monkeypatch, capsys):
    seed(pair)
    monkeypatch.setenv('BW_DB_PATH', str(pair))
    assert main(['trim-prices']) == 0
    out = capsys.readouterr().out
    assert str(backups(pair)[0]) in out and str(backups(pair)[0].stat().st_size) in out and 'never deletes' in out
    assert main(['trim-prices', '--json']) == 0
    assert json.loads(capsys.readouterr().out)['status'] == 'done'


def test_the_command_reports_a_refusal(pair, monkeypatch, capsys):
    seed(pair)
    monkeypatch.setenv('BW_DB_PATH', str(pair))
    monkeypatch.setattr(price_trim, '_free', lambda folder: 0)
    assert main(['trim-prices']) == 1
    assert capsys.readouterr().err.startswith('Trim error: the backup needs ')


def test_the_command_changes_nothing_on_a_read_only_instance(pair, monkeypatch, capsys):
    seed(pair)
    monkeypatch.setenv('BW_DB_PATH', str(pair))
    monkeypatch.setenv('BW_READ_ONLY', '1')
    before = hashlib.sha256(pair.read_bytes()).hexdigest()
    assert main(['trim-prices']) == 0
    assert 'nothing was changed' in capsys.readouterr().out
    assert hashlib.sha256(pair.read_bytes()).hexdigest() == before and backups(pair) == []


@pytest.mark.parametrize('damage, expected', [('corrupt', 'malformed'), ('not_a_database', 'not a database')])
def test_a_damaged_database_found_by_the_vacuum_is_an_error(pair, monkeypatch, capsys, damage, expected):
    seed(pair)
    monkeypatch.setenv('BW_DB_PATH', str(pair))
    real = price_trim._vacuum_child

    def damaged(path, lock):
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
            size = db.execute('PRAGMA page_size').fetchone()[0]
            page = db.execute("SELECT rootpage FROM sqlite_master WHERE type='table' AND name='event'").fetchone()[0]
        with path.open('r+b') as file:
            if damage == 'corrupt':
                file.seek((page - 1) * size)
                file.write(b'\xff' * size)
            else:
                file.write(b'\xff' * 100)
        return real(path, lock)

    monkeypatch.setattr(price_trim, '_vacuum_child', damaged)
    assert main(['trim-prices']) == 1
    out, err = capsys.readouterr()
    assert err.startswith('Trim error: ') and 'damaged' in err and expected in err
    assert 'tries again' not in out + err and 'not smaller yet' not in out + err
    if damage == 'corrupt':
        assert meta(pair)['price_trim'] == 'trimmed'


def test_a_busy_database_is_not_reported_as_damaged(pair):
    seed(pair)
    with swap.build_lock(pair.with_name(pair.name + '.price-trim')) as lock, closing(sqlite3.connect(pair, isolation_level=None)) as other:
        other.execute('BEGIN IMMEDIATE')
        assert price_trim._vacuum_child(pair, lock) == 'database is locked'
