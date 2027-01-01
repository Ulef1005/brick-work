"""The move file, part 1 (#2044): writing it, checking it and the two commands. Invented data."""
from collections import namedtuple
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import warnings
import zipfile

import pytest

from brickwork.core import admin, keys, move, secrets, tokens
from brickwork.store4 import untrusted
from brickwork.store4.connect import SCHEMA_VERSION, connect
from brickwork.store4.layers import FTS_INSERT
from brickwork.web import cli
from tests.app4 import coll, pair, world  # noqa: F401 (fixtures)

RELEASED = Path(__file__).parent / 'fixtures' / 'released'
RELEASES = json.loads((RELEASED / 'manifest.json').read_text())['releases']
GONE = ('api_token', 'source_key', 'source_key_previous')
REGULAR = (stat.S_IFREG | 0o600) << 16
INDEX_TABLES = tuple('item_fts_' + suffix for suffix in ('data', 'idx', 'docsize', 'config', 'content'))


def read_only(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)


def rows(path):
    with closing(read_only(path)) as db:
        db.row_factory = sqlite3.Row
        names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        return {name: sorted((dict(r) for r in db.execute(f'SELECT * FROM "{name}"')), key=repr) for name in names}


def catalogue_rows(path):
    """The rows of a catalogue without the tables of the search index, which are written anew; those of `item_fts` itself are in."""
    return {name: found for name, found in rows(path).items() if name not in INDEX_TABLES}


def live_bytes(pair):
    files = (pair, Path(str(pair) + '-wal'), pair.parent / 'catalogue.db')
    return [f.read_bytes() if f.exists() else None for f in files]


def folder(tmp_path, name):
    (tmp_path / name).mkdir()
    return tmp_path / name


def unzip(target, into):
    with zipfile.ZipFile(target) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def members(pair, tmp_path):
    """The two members of a good move file."""
    return unzip(move.export(pair, folder(tmp_path, 'good')), tmp_path)


def zipped(target, entries, compression=zipfile.ZIP_DEFLATED, attr=REGULAR):
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')                       # a duplicate name is what one test wants
        with zipfile.ZipFile(target, 'w') as archive:
            for name, content in entries:
                info = zipfile.ZipInfo(name)
                info.external_attr = attr
                info.compress_type = compression
                archive.writestr(info, content)
    return target


def edited(content, tmp_path, *statements):
    path = tmp_path / 'edit.db'
    path.write_bytes(content)
    with closing(sqlite3.connect(path)) as db:
        for statement in statements:
            db.execute(statement)
        db.commit()
    result = path.read_bytes()
    path.unlink()
    return result


def refused(source, tmp_path, match=None):
    """`check` refuses `source`, names it and leaves it byte for byte."""
    before = source.read_bytes()
    work = tmp_path / f'work-{len(list(tmp_path.iterdir()))}'
    work.mkdir()
    with pytest.raises(move.MoveRefused, match=match) as error:
        move.check(source, work)
    assert str(error.value).startswith(source.name)
    assert source.read_bytes() == before


# ---------- export and check ----------

def test_the_name_of_a_move_file():
    assert move.NAME.fullmatch(move.file_name())


def test_export_then_check_keeps_every_row_but_the_secrets(world, coll, pair, tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    monkeypatch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
    try:
        tokens.create(coll.db, 'phone', ['read'])
        keys.save(coll.db, 'rebrickable', {'key': 'invented-key-000001'})
        coll.db.commit()
        searchable(pair)                                      # `check` fills the search index so: its rows can be compared
        before = live_bytes(pair)
        target = move.export(pair, folder(tmp_path, 'out'))
        assert live_bytes(pair) == before
        assert [p.name for p in target.parent.iterdir()] == [target.name]
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
        found = move.check(target, folder(tmp_path, 'work'))
    finally:
        secrets.forget()
    source, clean = rows(pair), rows(found.collection)
    assert source.keys() == clean.keys() and source['api_token'] and source['source_key']
    for table in source:
        expected = source[table]
        if table in GONE:
            expected = []
        elif table == 'event':
            expected = sorted((dict(r, old_value=None, new_value=None) if r['entity_kind'] == 'source_key' else r for r in expected), key=repr)
        assert clean[table] == expected, table
    assert clean['event']                                     # the undo receipts came along
    assert catalogue_rows(found.catalogue) == catalogue_rows(pair.parent / 'catalogue.db')
    indexed = index_rows(pair.parent / 'catalogue.db')
    assert indexed and index_rows(found.catalogue) == indexed
    assert found.version == SCHEMA_VERSION and not found.needs_catalogue
    assert found.facts['copies'] == 3 and found.facts['sets_wished'] == 1


def test_a_write_during_the_export_is_wholly_out(world, pair, tmp_path, monkeypatch):
    catalogue = pair.parent / 'catalogue.db'

    def change():
        with closing(sqlite3.connect(pair)) as db:
            db.execute("INSERT INTO setting(key,value) VALUES('move_marker','after')")
            db.commit()
        shutil.copy(catalogue, tmp_path / 'next.db')
        with closing(sqlite3.connect(tmp_path / 'next.db')) as db:
            db.execute("INSERT INTO meta(key,value) VALUES('move_marker','after')")
            db.commit()
        os.replace(tmp_path / 'next.db', catalogue)                # as a rebuild swaps it

    monkeypatch.setattr(move, '_between', change)
    found = move.check(move.export(pair, folder(tmp_path, 'out')), folder(tmp_path, 'work'))
    assert not [r for r in rows(found.collection)['setting'] if r['key'] == 'move_marker']
    assert not [r for r in rows(found.catalogue)['meta'] if r['key'] == 'move_marker']


def test_the_cleaning_does_not_block_a_writer(pair, tmp_path, monkeypatch):
    with closing(sqlite3.connect(pair)) as db:
        assert db.execute('PRAGMA journal_mode=DELETE').fetchone()[0] == 'delete'
    real, wrote = move._clean_copy, []

    def clean(db, raw, target):
        with closing(sqlite3.connect(pair, timeout=0.2)) as other:
            other.execute("INSERT INTO setting(key,value) VALUES('move_marker','during')")
            other.commit()
        wrote.append(True)
        real(db, raw, target)

    monkeypatch.setattr(move, '_clean_copy', clean)
    move.export(pair, folder(tmp_path, 'out'))
    assert wrote == [True]


@pytest.mark.parametrize('wrong', ('delete', 'memory'))
def test_a_working_copy_in_another_journal_mode_is_refused(pair, tmp_path, monkeypatch, wrong):
    good = move.export(pair, folder(tmp_path, 'good'))
    real, touched = move._clean_copy, []

    class Answer:
        def __init__(self, db):
            self.db = db

        def execute(self, sql, *args):
            if sql.lower() == f'pragma journal_mode={wrong}':
                return self.db.execute("SELECT 'wal'")
            return self.db.execute(sql, *args)

    monkeypatch.setattr(move, '_clean_copy', lambda db, raw, clean: real(Answer(db), raw, clean))
    monkeypatch.setattr(move.keys, 'remove_secrets', touched.append)
    out, work = folder(tmp_path, 'out'), folder(tmp_path, 'work')
    with pytest.raises(move.MoveRefused, match='working copy could not be prepared'):
        move.export(pair, out)
    refused_text = f'{good.name}: The working copy could not be prepared'
    with pytest.raises(move.MoveRefused, match=refused_text):
        move.check(good, work)
    assert not touched and not list(out.iterdir()) and not (work / 'brickwork.db').exists()


def test_no_raw_file_is_left_in_the_working_folder(pair, tmp_path, monkeypatch):
    real_clean, real_holds, at_search = move._clean_copy, move._holds, []

    def clean(db, raw, target):
        real_clean(db, raw, target)
        for suffix in ('-wal', '-shm'):
            raw.with_name(raw.name + suffix).write_bytes(b'invented')

    def holds(path, needles):
        at_search.append(sorted(p.name for p in Path(path).parent.glob('raw.db*')))
        return real_holds(path, needles)

    monkeypatch.setattr(move, '_clean_copy', clean)
    monkeypatch.setattr(move, '_holds', holds)
    target = move.export(pair, folder(tmp_path, 'out'))
    assert at_search and not any(at_search)
    work = folder(tmp_path, 'work')
    move.check(target, work)
    assert not list(work.glob('raw.db*'))


@pytest.mark.parametrize('deleted', (False, True), ids=('live rows', 'free pages'))
def test_no_token_and_no_key_is_in_the_bytes(coll, pair, tmp_path, monkeypatch, deleted):
    from cryptography.fernet import Fernet
    monkeypatch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
    plain = ['invented-key-000001', 'invented-key-000002']
    try:
        answer, _ = tokens.create(coll.db, 'phone', ['read'])
        for value in plain:
            keys.save(coll.db, 'rebrickable', {'key': value})
        coll.db.commit()
        needles = [answer['secret'], *plain]
        needles += [r[0] for table, column in (('api_token', 'hash'), ('source_key', 'ciphertext'), ('source_key_previous', 'ciphertext'))
                    for r in coll.db.execute(f'SELECT {column} FROM {table}')]
        assert len(needles) == 6
        if deleted:
            coll.db.execute('PRAGMA secure_delete=OFF')
            for table in GONE:
                coll.sql(f'DELETE FROM {table}')
        target = move.export(pair, folder(tmp_path, 'out'))
        coll.db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        bare = Path(shutil.copy(pair, tmp_path / 'bare.db'))
        found = move.check(bare, folder(tmp_path, 'work'))
    finally:
        secrets.forget()
    for content in [*unzip(target, tmp_path).values(), found.collection.read_bytes()]:
        assert not [needle for needle in needles if needle.encode() in content]


def test_the_database_export_has_no_token_hash(coll):
    tokens.create(coll.db, 'phone', ['read'])
    digest = coll.db.execute('SELECT hash FROM api_token').fetchone()[0]
    assert digest.encode() not in admin.database_snapshot(coll.db)


# ---------- refusals ----------

def test_a_damaged_database_is_refused(tmp_path):
    source = tmp_path / 'damaged.db'
    source.write_bytes(b'SQLite format 3\x00' + b'\xff' * 8192)
    refused(source, tmp_path)


def test_a_file_of_another_kind_is_refused(tmp_path):
    source = tmp_path / 'notes.txt'
    source.write_text('invented notes, not a database')
    refused(source, tmp_path, 'not a move file')


def test_a_broken_zip_is_refused(pair, tmp_path):
    good = move.export(pair, folder(tmp_path, 'out')).read_bytes()
    for number, (content, match) in enumerate(((good[:-30], 'damaged'), (good + b'more', 'damaged'))):
        source = tmp_path / f'broken{number}.zip'
        source.write_bytes(content)
        refused(source, tmp_path, match)


def test_a_zip_with_a_comment_or_a_wrong_checksum_is_refused(pair, tmp_path):
    both = members(pair, tmp_path)
    source = zipped(tmp_path / 'comment.zip', both.items())
    with zipfile.ZipFile(source, 'a') as archive:
        archive.comment = b'invented'
    refused(source, tmp_path, 'damaged')
    source = zipped(tmp_path / 'crc.zip', both.items(), compression=zipfile.ZIP_STORED)
    content = bytearray(source.read_bytes())
    content[30 + len('brickwork.db') + 200] ^= 0xff
    source.write_bytes(content)
    refused(source, tmp_path, 'damaged')


@pytest.mark.parametrize('statements, match', [
    (("UPDATE meta SET value='9.0' WHERE key='schema_version'",), 'newer Brick Work'),
    (("UPDATE meta SET value='3.9' WHERE key='schema_version'",), 'unknown schema version'),
    (('DROP TABLE meta',), 'older than version 0.6.0'),
    (('CREATE TRIGGER invented AFTER INSERT ON setting BEGIN DELETE FROM copy; END',), 'trigger invented'),
    (('DROP TRIGGER event_no_update', 'CREATE TRIGGER event_no_update BEFORE UPDATE ON event BEGIN SELECT 1; END'), 'event_no_update'),
    (('CREATE VIEW invented AS SELECT 1',), 'view'),
    (('CREATE VIRTUAL TABLE invented USING fts5(x)',), 'virtual table'),
    (('CREATE TABLE invented(x)',), 'table invented'),
], ids=('newer', 'unknown', 'no meta', 'extra trigger', 'changed trigger', 'view', 'virtual table', 'extra table'))
def test_a_changed_collection_is_refused(pair, tmp_path, statements, match):
    both = members(pair, tmp_path)
    both['brickwork.db'] = edited(both['brickwork.db'], tmp_path, *statements)
    refused(zipped(tmp_path / 'changed.zip', both.items()), tmp_path, match)


def test_the_catalogue_of_another_collection_is_refused(pair, tmp_path):
    both = members(pair, tmp_path)
    both['catalogue.db'] = edited(both['catalogue.db'], tmp_path, "UPDATE meta SET value='other' WHERE key='catalogue_id'")
    refused(zipped(tmp_path / 'other.zip', both.items()), tmp_path, 'another catalogue')


def test_wrong_members_are_refused(pair, tmp_path):
    both = members(pair, tmp_path)
    collection = both['brickwork.db']
    cases = {'extra': ([*both.items(), ('notes.txt', b'x')], 'other files'),
             'twice': ([('brickwork.db', collection), ('brickwork.db', collection)], 'twice'),
             'path': ([('inner/brickwork.db', collection)], 'other files'),
             'nocollection': ([('catalogue.db', both['catalogue.db'])], 'has no brickwork.db')}
    for name, (entries, match) in cases.items():
        refused(zipped(tmp_path / f'{name}.zip', entries), tmp_path, match)
    link = zipped(tmp_path / 'link.zip', [('brickwork.db', b'/etc/hosts')], attr=(stat.S_IFLNK | 0o777) << 16)
    refused(link, tmp_path, 'link or a folder')
    encrypted = zipped(tmp_path / 'encrypted.zip', [('brickwork.db', collection)])
    content = bytearray(encrypted.read_bytes())
    content[content.rindex(b'PK\x01\x02') + 8] |= 1
    encrypted.write_bytes(content)
    refused(encrypted, tmp_path, 'encrypted')


def test_the_limits_count_whatever_the_header_says(pair, tmp_path, monkeypatch):
    both = members(pair, tmp_path)
    source = zipped(tmp_path / 'lying.zip', [('brickwork.db', both['brickwork.db'])])
    content = bytearray(source.read_bytes())
    for at in (22, content.rindex(b'PK\x01\x02') + 24):              # the size in the local header and in the directory
        content[at:at + 4] = (10).to_bytes(4, 'little')
    source.write_bytes(content)
    good = zipped(tmp_path / 'good.zip', both.items())
    with monkeypatch.context() as patch:
        patch.setattr(move, 'UNPACKED_LIMIT', 1000)
        refused(source, tmp_path, 'damaged')
        refused(good, tmp_path, 'too large')
    with monkeypatch.context() as patch:                              # the declared sizes alone refuse: nothing is unpacked
        patch.setattr(move, 'UNPACKED_LIMIT', 1000)
        patch.setattr(move, '_stream', lambda *args: pytest.fail('the declared size was not checked'))
        refused(good, tmp_path, 'too large')
    with monkeypatch.context() as patch:
        patch.setattr(move, 'PACKED_LIMIT', 100)
        refused(good, tmp_path, 'too large')
    usage = namedtuple('usage', 'total used free')
    with monkeypatch.context() as patch:
        patch.setattr(shutil, 'disk_usage', lambda path: usage(1, 1, 0))
        refused(good, tmp_path, 'not enough free space')
        with pytest.raises(move.MoveRefused, match='MB are needed'):
            move.export(pair, folder(tmp_path, 'full'))
        assert not list((tmp_path / 'full').iterdir())


def test_a_link_and_a_database_with_a_log_are_refused(pair, tmp_path):
    good = move.export(pair, folder(tmp_path, 'out'))
    link = tmp_path / 'link.zip'
    link.symlink_to(good)
    refused(link, tmp_path, 'link')
    bare = tmp_path / 'open.db'
    bare.write_bytes(unzip(good, tmp_path)['brickwork.db'])
    Path(str(bare) + '-wal').write_bytes(b'invented log')
    refused(bare, tmp_path, 'was not closed')


def table_sql(content, tmp_path, table):
    path = tmp_path / 'read.db'
    path.write_bytes(content)
    with closing(sqlite3.connect(path)) as db:
        sql = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()[0]
    path.unlink()
    return sql


@pytest.mark.parametrize('table, old, new', [
    ('flag', ' CHECK(system IN (0,1))', ''),
    ('price_watch', "coalesce(condition,'')", "coalesce(condition,'x')"),
    ('storage', 'name TEXT NOT NULL,', 'name TEXT NOT NULL COLLATE NOCASE,'),
    ('setting', ') STRICT', ')'),
], ids=('check removed', 'generated expression', 'collation', 'not strict'))
def test_a_weakened_table_is_refused(pair, tmp_path, table, old, new):
    both = members(pair, tmp_path)
    before = table_sql(both['brickwork.db'], tmp_path, table)
    quoted_old, quoted_new = (text.replace("'", "''") for text in (old, new))
    both['brickwork.db'] = edited(both['brickwork.db'], tmp_path, 'PRAGMA writable_schema=ON',
                                  f"UPDATE sqlite_master SET sql=replace(sql, '{quoted_old}', '{quoted_new}') "
                                  f"WHERE type='table' AND name='{table}'")
    assert table_sql(both['brickwork.db'], tmp_path, table) != before
    refused(zipped(tmp_path / 'weakened.zip', both.items()), tmp_path, 'does not have the Brick Work database layout')


# ---------- the search index ----------

def searchable(pair):
    """Fill the search index of the fixture catalogue from its items; returns (id, name) of one live item."""
    with closing(sqlite3.connect(pair.parent / 'catalogue.db')) as db:
        if not db.execute('SELECT count(*) FROM item').fetchone()[0]:
            db.execute("INSERT OR IGNORE INTO build(id, kind, started_at, app_version, files_json, counts_json) "
                       "VALUES(1, 'rebrickable_dump', '2026-10-23T12:00:00Z', '4.0', '[]', '{}')")
            db.execute("INSERT INTO item(id, kind, kind_source, name, name_key, born_provider, born_namespace, born_key, build_id, digest) "
                       "VALUES(10, 'part', 'namespace', 'invented brick', 'invented brick', 'rebrickable', 'parts', 'invented-1', 1, 'd')")
        db.execute('DELETE FROM item_fts')
        db.execute(FTS_INSERT)
        db.commit()
        return db.execute('SELECT id, name FROM item WHERE retired_at IS NULL ORDER BY id LIMIT 1').fetchone()


def index_rows(path):
    with closing(read_only(path)) as db:
        return sorted(db.execute('SELECT item_id, kind, name, keys FROM item_fts').fetchall(), key=repr)


def found_by(path, words):
    with closing(read_only(path)) as db:
        return [r[0] for r in db.execute('SELECT item_id FROM item_fts WHERE item_fts MATCH ?', ('"' + words.replace('"', '""') + '"',))]


def test_a_planted_search_index_is_replaced(pair, tmp_path):
    searchable(pair)
    untouched = index_rows(pair.parent / 'catalogue.db')
    both = members(pair, tmp_path)
    both['catalogue.db'] = edited(both['catalogue.db'], tmp_path, "UPDATE item_fts SET name='planted words'")
    found = move.check(zipped(tmp_path / 'planted.zip', both.items()), folder(tmp_path, 'work'))
    assert untouched and not found_by(found.catalogue, 'planted')
    assert index_rows(found.catalogue) == untouched


def test_a_garbled_search_index_is_healed(pair, tmp_path):
    item, name = searchable(pair)
    both = members(pair, tmp_path)
    good = both['catalogue.db']
    both['catalogue.db'] = edited(good, tmp_path, "UPDATE item_fts_data SET block=x'ffffffffffffffff' WHERE id=10")
    blocks = []
    for number, content in enumerate((good, both['catalogue.db'])):
        copy = tmp_path / f'index{number}.db'
        copy.write_bytes(content)
        with closing(read_only(copy)) as db:
            blocks.append(db.execute('SELECT block FROM item_fts_data WHERE id=10').fetchone())
    assert blocks[0] is not None and blocks[1] == (b'\xff' * 8,) and blocks[0] != blocks[1]
    try:
        hits = found_by(copy, name)                                   # the garbled one, before the healing
    except sqlite3.DatabaseError:
        hits = []
    assert item not in hits
    found = move.check(zipped(tmp_path / 'garbled.zip', both.items()), folder(tmp_path, 'work'))
    with closing(read_only(found.catalogue)) as db:
        assert db.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
    assert item in found_by(found.catalogue, name)


@pytest.mark.parametrize('damage', ["UPDATE item_fts_config SET v=99 WHERE k='version'", 'DELETE FROM item_fts_config',
                                    'DELETE FROM item_fts_data'])
def test_a_search_index_that_sqlite_cannot_open_is_healed(pair, tmp_path, damage):
    """SQLite refuses even to drop such an index: bad settings in every version, a bad structure in 3.46."""
    item, name = searchable(pair)
    both = members(pair, tmp_path)
    both['catalogue.db'] = edited(both['catalogue.db'], tmp_path, damage)
    found = move.check(zipped(tmp_path / 'garbled.zip', both.items()), folder(tmp_path, 'work'))
    with closing(read_only(found.catalogue)) as db:
        assert db.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
    assert item in found_by(found.catalogue, name)


# ---------- the disk ----------

def many_items(pair, count=3000):
    """Give the fixture catalogue many items and an empty search index without free pages, so that a new index must grow the file."""
    searchable(pair)
    with closing(sqlite3.connect(pair.parent / 'catalogue.db')) as db:
        db.executemany("INSERT INTO item(id, kind, kind_source, name, name_key, born_provider, born_namespace, born_key, build_id, digest) "
                       "VALUES(?, 'part', 'namespace', ?, ?, 'rebrickable', 'parts', ?, (SELECT min(id) FROM build), 'd')",
                       [(100000 + n, f'invented brick {n}', f'invented brick {n}', f'invented-many-{n}') for n in range(count)])
        db.execute('DELETE FROM item_fts')
        db.commit()
        db.execute('VACUUM')


def check_text(source, work):
    with pytest.raises(move.MoveRefused) as error:
        move.check(source, work)
    return str(error.value)


def test_a_full_disk_at_the_new_index_is_not_called_damage(pair, tmp_path, monkeypatch):
    many_items(pair)
    source = move.export(pair, folder(tmp_path, 'out'))
    real = untrusted.open_private

    def small(path):
        db = real(path)
        if Path(path).name == 'catalogue.db':
            db.execute('PRAGMA max_page_count=1')                   # SQLite keeps the present size as the limit
        return db

    monkeypatch.setattr(untrusted, 'open_private', small)
    text = check_text(source, folder(tmp_path, 'work'))
    assert text == f'{source.name}: the disk is full or cannot be written (database or disk is full). The file was not judged.'
    assert 'damaged' not in text and 'layout' not in text


def test_only_a_failure_of_the_disk_is_told_as_one(pair, tmp_path, monkeypatch):
    source = move.export(pair, folder(tmp_path, 'out'))
    cases = ((sqlite3.SQLITE_IOERR_WRITE, False), (sqlite3.SQLITE_CANTOPEN, False), (sqlite3.SQLITE_CORRUPT, True))
    for number, (code, damaged) in enumerate(cases):
        def fail(db, code=code):
            error = sqlite3.OperationalError('invented failure')
            error.sqlite_errorcode = code
            raise error

        monkeypatch.setattr(untrusted, '_integrity', fail)
        text = check_text(source, folder(tmp_path, f'work{number}'))
        if damaged:
            assert text == f'{source.name} is damaged: invented failure'
        else:
            assert text == f'{source.name}: the disk is full or cannot be written (invented failure). The file was not judged.'


def test_the_room_that_is_asked_for_first_counts_the_new_index(pair, tmp_path, monkeypatch):
    source = move.export(pair, folder(tmp_path, 'out'))
    with zipfile.ZipFile(source) as archive:
        sizes = {info.filename: info.file_size for info in archive.infolist()}
    # A copy of each, a clean copy of the collection, and 2.5 catalogues: the most that the new index was measured to need.
    needed = 2 * sizes[move.COLLECTION] + 3.5 * sizes[move.CATALOGUE]
    usage = namedtuple('usage', 'total used free')
    monkeypatch.setattr(shutil, 'disk_usage', lambda path: usage(1, 1, needed - 1 + move.backup_file.RESERVE))
    monkeypatch.setattr(move, '_stream', lambda *args: pytest.fail('unpacked before the room was looked at'))
    refused(source, tmp_path, 'not enough free space')


# ---------- a killed run ----------

def killed(patch, pair, into):
    """An export in a child process that dies where `patch` says, as a kill does: nothing is tidied."""
    code = f'import os, sys\nfrom brickwork.core import move\n{patch}\nmove.export(sys.argv[1], sys.argv[2])\n'
    done = subprocess.run([sys.executable, '-c', code, str(pair), str(into)], cwd=Path(__file__).parent.parent, capture_output=True,
                          timeout=60)
    assert done.returncode == 9, done.stderr
    [left] = into.iterdir()
    assert left.name.startswith(move.PREFIX)
    return left


def test_a_killed_export_leaves_no_secret_and_is_tidied(coll, pair, tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    monkeypatch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
    try:
        tokens.create(coll.db, 'phone', ['read'])
        keys.save(coll.db, 'rebrickable', {'key': 'invented-key-000001'})
        coll.db.commit()
        needles = [coll.db.execute(f'SELECT {column} FROM {table}').fetchone()[0].encode()
                   for table, column in (('api_token', 'hash'), ('source_key', 'ciphertext'))]
        out = folder(tmp_path, 'out')
        left = killed('move._holds = lambda *args: os._exit(9)', pair, out)          # after the cleaning
        for file in left.iterdir():
            assert not [needle for needle in needles if needle in file.read_bytes()], file.name
        target = move.export(pair, out)
    finally:
        secrets.forget()
    assert [p.name for p in out.iterdir()] == [target.name]


def test_a_check_tidies_the_raw_copy_of_a_killed_export(pair, tmp_path):
    good = move.export(pair, folder(tmp_path, 'good'))
    out = folder(tmp_path, 'out')
    left = killed('move._clean_copy = lambda *args: os._exit(9)', pair, out)
    assert (left / 'raw.db').is_file()
    move.inspect(good, out)
    assert not list(out.iterdir())


def test_the_raw_copy_is_removed_first_after_a_failure(pair, tmp_path, monkeypatch):
    real, at_failure, removed = os.unlink, [], []

    def unlink(path, *args, **kwargs):
        removed.append(Path(path).name)
        real(path, *args, **kwargs)

    def fail(db, raw, clean):
        at_failure.append(raw.is_file())
        for name in ('brickwork.db', 'raw.db-journal'):
            (raw.parent / name).write_bytes(b'invented')
        monkeypatch.setattr(os, 'unlink', unlink)
        raise OSError('invented failure')

    out = folder(tmp_path, 'out')
    monkeypatch.setattr(move, '_clean_copy', fail)
    with pytest.raises(move.MoveRefused, match='invented failure'):
        move.export(pair, out)
    assert at_failure == [True] and removed == ['raw.db', 'raw.db-journal', 'brickwork.db', 'catalogue.db', 'in-use.lock']
    assert not list(out.iterdir())


# A check that dies after the removal of `stop` files of its working folder, to which more of our files are added first.
KILLED_IN_REMOVAL = '''
import os, sys
from brickwork.core import move

stop, count = int(sys.argv[3]), []
real_remove, real_unlink = move._remove_folder, os.unlink

def unlink(path, *args, **kwargs):
    real_unlink(path, *args, **kwargs)
    count.append(1)
    if len(count) == stop:
        os._exit(9)

def remove(work):
    for name in ('raw.db', 'raw.db-journal', 'move.zip'):
        (work / name).write_bytes(b'invented')
    os.unlink = unlink
    real_remove(work)

move._remove_folder = remove
move.inspect(sys.argv[1], sys.argv[2])
'''


def test_a_kill_during_the_removal_leaves_a_folder_that_is_tidied(pair, tmp_path):
    good = move.export(pair, folder(tmp_path, 'good'))
    for stop in range(1, 6):                                          # five files, then the lock file
        out = folder(tmp_path, f'out{stop}')
        done = subprocess.run([sys.executable, '-c', KILLED_IN_REMOVAL, str(good), str(out), str(stop)],
                              cwd=Path(__file__).parent.parent, capture_output=True, timeout=60)
        assert done.returncode == 9, done.stderr
        [left] = out.iterdir()
        names = {p.name for p in left.iterdir()}
        assert move.LOCK in names and 'raw.db' not in names and len(names) == 6 - stop
        move.inspect(good, out)
        assert not list(out.iterdir())


def contents(path):
    return {p.name: p.read_bytes() for p in path.iterdir()}


def test_only_what_is_surely_a_leftover_of_ours_is_tidied(pair, tmp_path):
    out = folder(tmp_path, 'out')

    def left(parent, name, *files):
        made = folder(parent, name)
        for file in files:
            (made / file).write_bytes(b'invented')
        return made

    gone = left(out, move.PREFIX + 'gone0001', 'in-use.lock', 'raw.db', 'raw.db-journal', 'move.zip')
    kept = [left(out, move.PREFIX + 'other001', 'in-use.lock', 'raw.db', 'notes.txt'),
            left(out, move.PREFIX + 'held0001', 'in-use.lock', 'raw.db'),
            left(out, move.PREFIX + 'nolock01', 'raw.db'),
            left(out, move.PREFIX + 'notes', 'in-use.lock', 'raw.db'),
            left(tmp_path, 'elsewhere', 'in-use.lock', 'raw.db')]
    link = out / (move.PREFIX + 'linked01')
    link.symlink_to(kept[-1], target_is_directory=True)
    before = [contents(path) for path in kept]
    descriptor = os.open(kept[1] / 'in-use.lock', os.O_RDWR)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        target = move.export(pair, out)
    finally:
        os.close(descriptor)
    assert not gone.exists() and link.is_symlink()
    assert [contents(path) for path in kept] == before
    assert {p.name for p in out.iterdir()} == {target.name, link.name, *(path.name for path in kept[:-1])}


# ---------- too large ----------

@pytest.mark.parametrize('limit, value, with_catalogue', [('UNPACKED_LIMIT', 1000, True), ('UNPACKED_LIMIT', 1000, False),
                                                          ('PACKED_LIMIT', 100, True)],
                         ids=('catalogue', 'collection', 'zip'))
def test_an_export_that_check_would_refuse_for_size_is_not_written(pair, tmp_path, monkeypatch, limit, value, with_catalogue):
    monkeypatch.setattr(move, limit, value)
    if limit == 'UNPACKED_LIMIT' and with_catalogue:              # the catalogue is judged before anything is copied
        monkeypatch.setattr(move, '_copy_database', lambda *args: pytest.fail('copied before the size was looked at'))
    out = folder(tmp_path, 'out')
    with pytest.raises(move.MoveRefused, match='would be too large.*GB'):
        move.export(pair, out, catalogue=None if with_catalogue else tmp_path / 'none.db')
    assert not list(out.iterdir())


# ---------- older files ----------

@pytest.mark.parametrize('entry', RELEASES, ids=lambda e: e['tag'])
def test_released_databases(entry, tmp_path):
    source = Path(shutil.copy(RELEASED / entry['file'], tmp_path / 'released.db'))
    if entry['tag'] == 'v0.5.0':
        refused(source, tmp_path)
        return
    before = source.read_bytes()
    found = move.check(source, folder(tmp_path, 'work'))
    assert source.read_bytes() == before
    assert found.needs_catalogue and found.catalogue is None and found.version == entry['schema_version']
    with closing(connect(found.collection, tmp_path / 'none.db')) as db:
        assert db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == SCHEMA_VERSION


def test_an_older_catalogue_without_ldraw_tables_passes(pair, tmp_path):
    with closing(sqlite3.connect(pair.parent / 'catalogue.db')) as db:
        db.execute('DROP TABLE ldraw_part')
        db.execute('DROP TABLE ldraw_color')
        db.commit()
    found = move.check(move.export(pair, folder(tmp_path, 'out')), folder(tmp_path, 'work'))
    assert not found.needs_catalogue


# ---------- the command line ----------

@pytest.mark.parametrize('read_only_instance', ('0', '1'))
def test_the_commands(pair, tmp_path, monkeypatch, capsys, read_only_instance):
    monkeypatch.setenv('BW_DB_PATH', str(pair))
    monkeypatch.setenv('BW_READ_ONLY', read_only_instance)
    monkeypatch.chdir(folder(tmp_path, 'here'))
    assert cli.main(['move', 'export']) == 0
    written, note = capsys.readouterr().out.splitlines()
    assert move.NAME.fullmatch(Path(written).name) and Path(written).parent == tmp_path / 'here'
    assert note == 'API tokens and stored keys are not in this file.'

    chosen = tmp_path / 'chosen.zip'
    assert cli.main(['move', 'export', '--output', str(chosen), '--json']) == 0
    assert json.loads(capsys.readouterr().out)['file'] == str(chosen)
    before = chosen.read_bytes()
    assert cli.main(['move', 'export', '--output', str(chosen)]) == 1
    assert 'Move error:' in capsys.readouterr().err and chosen.read_bytes() == before

    assert cli.main(['move', 'check', str(chosen)]) == 0
    text = capsys.readouterr().out
    assert 'Catalogue: included' in text and f'Schema version: {SCHEMA_VERSION}' in text
    assert cli.main(['move', 'check', str(chosen), '--json']) == 0
    assert json.loads(capsys.readouterr().out)['catalogue'] == 'included'

    bare = tmp_path / 'bare.db'
    bare.write_bytes(unzip(chosen, tmp_path)['brickwork.db'])
    monkeypatch.setenv('BW_DB_PATH', str(tmp_path / 'nowhere' / 'brickwork.db'))          # check needs no collection
    assert cli.main(['move', 'check', str(bare)]) == 0
    assert 'This file has no catalogue. After taking it in, build the catalogue again.' in capsys.readouterr().out
    assert cli.main(['move', 'check', str(tmp_path / 'missing.zip')]) == 1
    assert 'Move error: missing.zip' in capsys.readouterr().err
