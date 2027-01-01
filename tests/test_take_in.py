"""Taking a move file in (#2044, part 2): the database is replaced, or nothing changes. Invented data."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import zipfile

import pytest

from brickwork.core import keys, move, part_search, secrets, take_in, tokens
from brickwork.core.connect import connect as core_connect
from brickwork.store4 import swap, use_lock
from brickwork.store4.connect import SCHEMA_VERSION, connect
from brickwork.store4.layers import FTS_INSERT
from tests import store4_fixtures
from tests.app4 import make_pair
from tests.test_part_search import _dump

ROOT = Path(__file__).resolve().parents[1]
RELEASED = Path(__file__).parent / 'fixtures' / 'released'
GONE = ('api_token', 'source_key', 'source_key_previous')
INDEX_TABLES = tuple('item_fts_' + suffix for suffix in ('data', 'idx', 'docsize', 'config', 'content'))
COPY = 'brickwork.db.before-upgrade-4.0-20260101T000000000000Z'
# Two automatic backups of the old collection; a take-in does not read them.
BACKUPS = {f'brickwork-backup-2026010{day}T000000000000Z.zip': f'invented backup {day}'.encode() for day in (1, 2)}
# Writes a row and dies without closing, so that the row stays in the -wal file.
WRITE = '''
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1], isolation_level=None)
db.execute('PRAGMA wal_autocheckpoint=0')
db.execute("INSERT OR REPLACE INTO setting(key, value) VALUES('marker', ?)", (sys.argv[2],))
os._exit(0)
'''
# Takes in, dies at the point number `stop` and lets the rename number `fail` fail (0: never).
CHILD = '''
import os, sys
from brickwork.core import take_in
path, stop, fail = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
seen, renames, real = [], [], os.rename

def point(name):
    seen.append(name)
    if len(seen) == stop:
        os._exit(9)

def rename(source, target):
    renames.append(1)
    if len(renames) == fail:
        raise OSError('invented failure')
    real(source, target)

take_in._point, os.rename = point, rename
take_in.take_in(path)
print(' '.join(seen))
'''


def install(folder, mark):
    """A small collection with its catalogue, both marked, the last write of the collection still in the -wal file."""
    folder.mkdir()
    path, catalogue = store4_fixtures.pair(folder)
    with closing(sqlite3.connect(catalogue)) as db:
        db.execute("INSERT INTO meta VALUES('marker', ?)", (mark,))
        db.execute(FTS_INSERT)                                # as `check` fills it, so that the rows can be compared
        db.commit()
    write(path, mark)
    return path


def write(path, mark):
    subprocess.run([sys.executable, '-c', WRITE, str(path), mark], check=True)
    assert Path(str(path) + '-wal').stat().st_size


def offer(source, folder, tmp_path):
    """A move file of `source` in the `restore/` folder of `folder`."""
    (tmp_path / 'out').mkdir(exist_ok=True)
    (folder / 'restore').mkdir(parents=True, exist_ok=True)
    written = move.export(source, tmp_path / 'out')
    return Path(shutil.move(written, folder / 'restore' / written.name))


def bare(source, folder, tmp_path, name='bare.db'):
    written = offer(source, folder, tmp_path)
    with zipfile.ZipFile(written) as archive:
        content = archive.read('brickwork.db')
    written.unlink()
    target = folder / 'restore' / name
    target.write_bytes(content)
    return target


def query(file, tmp_path, sql):
    """Read a copy of a database and its -wal, so that the file itself stays as it is."""
    scratch = tmp_path / 'scratch'
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir()
    shutil.copy(file, scratch / 'copy.db')
    if Path(str(file) + '-wal').exists():
        shutil.copy(str(file) + '-wal', scratch / 'copy.db-wal')
    with closing(sqlite3.connect(scratch / 'copy.db')) as db:
        return db.execute(sql).fetchall()


def marker(file, tmp_path):
    return query(file, tmp_path, "SELECT value FROM setting WHERE key='marker'")[0][0]


def rows(file, tmp_path):
    names = [r[0] for r in query(file, tmp_path, "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    return {name: sorted(query(file, tmp_path, f'SELECT * FROM "{name}"'), key=repr) for name in names}


def catalogue_rows(file, tmp_path):
    """The rows of a catalogue without the tables of the search index, which are written anew; those of `item_fts` itself are in."""
    return {name: found for name, found in rows(file, tmp_path).items() if name not in INDEX_TABLES}


def index_rows(file, tmp_path):
    return sorted(query(file, tmp_path, 'SELECT item_id, kind, name, keys FROM item_fts'), key=repr)


def database_files(folder):
    """The files of the database set that are at their live names."""
    return {p.name: p.read_bytes() for p in folder.iterdir()
            if p.name.startswith(('brickwork.db', 'catalogue.db', 'part_search.db')) and not p.name.endswith('.lock')}


def tree(folder):
    """Everything in the folder but the lock files and our own empty folders."""
    found = {}
    for item in sorted(folder.rglob('*')):
        name = str(item.relative_to(folder))
        if item.name.endswith('.lock') or (name in ('replaced', '.take-in') and not any(item.iterdir())):
            continue
        found[name] = os.readlink(item) if item.is_symlink() else None if item.is_dir() else item.read_bytes()
    return found


def files_in(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir()} if folder.is_dir() else {}


def old_folder(folder):
    """The one folder of `replaced/` that holds the old database."""
    found = [p for p in (folder / 'replaced').iterdir() if (p / 'brickwork.db').exists()]
    assert len(found) == 1
    return found[0]


# ---------- taking in ----------

def test_nothing_to_do_makes_no_file(tmp_path):
    folder = tmp_path / 'data'
    folder.mkdir()
    assert take_in.take_in(folder / 'brickwork.db')['status'] == 'nothing'
    (folder / 'restore').mkdir()
    (folder / 'restore' / '.hidden.db').write_bytes(b'x')
    (folder / 'restore' / 'notes.txt').write_bytes(b'x')
    (folder / 'restore' / 'inner.zip').mkdir()
    (folder / 'restore' / 'link.db').symlink_to(folder / 'restore' / 'notes.txt')
    assert take_in.take_in(folder / 'brickwork.db')['status'] == 'nothing'
    assert [p.name for p in folder.iterdir()] == ['restore']


def test_a_round_trip_between_two_installs(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    monkeypatch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
    source, target = install(tmp_path / 'source', 'new'), install(tmp_path / 'target', 'old')
    needles = []
    try:
        for path, mark in ((source, 'new'), (target, 'old')):
            with closing(core_connect(path)) as db:
                answer, _ = tokens.create(db, 'phone', ['read'])
                keys.save(db, 'rebrickable', {'key': f'invented-key-{mark}-0001'})
                db.commit()
                needles += [answer['secret'], f'invented-key-{mark}-0001']
                needles += [r[0] for table, column in (('api_token', 'hash'), ('source_key', 'ciphertext'))
                            for r in db.execute(f'SELECT {column} FROM {table}')]
            write(path, mark)
        offered = offer(source, target.parent, tmp_path)
    finally:
        secrets.forget()
    for name in ('session.key', 'sign-in.json'):
        (target.parent / name).write_text('invented ' + name)
    old, sent = database_files(target.parent), offered.read_bytes()
    assert 'brickwork.db-wal' in old

    result = take_in.take_in(target)
    assert result['status'] == 'taken_in' and result['file'] == offered.name
    aside = Path(result['replaced'])
    assert aside == old_folder(target.parent) and str(aside) in result['message'] and 'API tokens' in result['message']
    assert 'build the catalogue' not in result['message']
    assert {p.name: p.read_bytes() for p in aside.iterdir() if p.is_file()} == old
    assert (aside / 'taken-in' / offered.name).read_bytes() == sent and not offered.exists()
    assert marker(aside / 'brickwork.db', tmp_path) == 'old'

    content = target.read_bytes()
    assert not [needle for needle in needles if needle.encode() in content]
    wanted, got = rows(source, tmp_path), rows(target, tmp_path)
    assert wanted.keys() == got.keys() and wanted['api_token'] and wanted['source_key']
    for table in wanted:
        if table in GONE:
            assert got[table] == []
        elif table == 'meta':
            assert [r for r in got[table] if r[0] != 'taken_in'] == wanted[table]
        elif table != 'event':                                  # the events of stored keys lose their values, tested with the export
            assert got[table] == wanted[table], table
    columns = [r[1] for r in query(source, tmp_path, 'PRAGMA table_info(event)')]
    sent_events, got_events = ([dict(zip(columns, r)) for r in query(file, tmp_path, 'SELECT * FROM event ORDER BY 1')]
                               for file in (source, target))
    of_keys = [event for event in sent_events if event['entity_kind'] == 'source_key']
    assert any(event['old_value'] is not None or event['new_value'] is not None for event in of_keys)
    assert got_events == [dict(event, old_value=None, new_value=None) if event['entity_kind'] == 'source_key' else event
                          for event in sent_events]
    mark = json.loads(dict(got['meta'])['taken_in'])
    assert mark['file'] == offered.name and mark['at']
    for name in ('session.key', 'sign-in.json'):
        assert (target.parent / name).read_text() == 'invented ' + name
    assert not (target.parent / '.take-in').exists()
    assert take_in.take_in(target)['status'] == 'nothing'


def test_a_bare_database_moves_the_old_catalogue_out(tmp_path):
    source, target = install(tmp_path / 'source', 'new'), install(tmp_path / 'target', 'old')
    bare(source, target.parent, tmp_path)
    catalogue = (target.parent / 'catalogue.db').read_bytes()
    result = take_in.take_in(target)
    assert result['status'] == 'taken_in' and 'build the catalogue again' in result['message']
    assert not (target.parent / 'catalogue.db').exists()
    assert (Path(result['replaced']) / 'catalogue.db').read_bytes() == catalogue
    assert marker(target, tmp_path) == 'new'


@pytest.mark.parametrize('with_catalogue', (True, False))
def test_a_catalogue_that_a_stopped_rebuild_moved_aside_leaves_with_its_database(tmp_path, with_catalogue):
    """The next start puts such a catalogue back (#2042); it must never end up beside the new database."""
    source, target = install(tmp_path / 'source', 'new'), install(tmp_path / 'target', 'old')
    (offer if with_catalogue else bare)(source, target.parent, tmp_path)
    catalogue = target.parent / 'catalogue.db'
    old, aside = catalogue.read_bytes(), catalogue.with_name(catalogue.name + swap.ASIDE + '1')
    swap.mark_rebuilding(catalogue, aside)
    os.replace(catalogue, aside)
    result = take_in.take_in(target)
    assert result['status'] == 'taken_in' and (Path(result['replaced']) / 'catalogue.db').read_bytes() == old
    assert not aside.exists() and not swap.marker_path(catalogue).exists()
    taken = catalogue.read_bytes() if catalogue.exists() else None
    swap.recover(catalogue)
    assert (catalogue.read_bytes() if catalogue.exists() else None) == taken and (taken is not None) == with_catalogue
    assert taken != old


def test_a_target_without_a_database(tmp_path):
    source = install(tmp_path / 'source', 'new')
    folder = tmp_path / 'target'
    offer(source, folder, tmp_path)
    assert take_in.take_in(folder / 'brickwork.db')['status'] == 'taken_in'
    assert marker(folder / 'brickwork.db', tmp_path) == 'new'
    assert (folder / 'catalogue.db').is_file()
    assert (folder / 'brickwork.db').stat().st_mode & 0o777 == 0o644


def test_an_older_database_is_upgraded_afterwards(tmp_path):
    target = install(tmp_path / 'target', 'old')
    (target.parent / COPY).write_bytes(b'invented copy')
    (target.parent / 'restore').mkdir()
    shutil.copy(RELEASED / 'v1.2.1.db', target.parent / 'restore' / 'v1.2.1.db')
    result = take_in.take_in(target)
    assert result['status'] == 'taken_in'
    assert (Path(result['replaced']) / COPY).read_bytes() == b'invented copy'
    assert not list(target.parent.glob('brickwork.db.before-upgrade-*'))
    with closing(connect(target, target.parent / 'none.db')) as db:
        assert db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == SCHEMA_VERSION
    assert len(list(target.parent.glob('brickwork.db.before-upgrade-*'))) == 1
    assert (Path(result['replaced']) / COPY).read_bytes() == b'invented copy'


@pytest.mark.parametrize('form', ('zip', 'bare'))
def test_the_part_search_of_the_old_catalogue_goes_with_it(tmp_path, monkeypatch, form):
    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    source = install(tmp_path / 'source', 'new')
    folder = tmp_path / 'target'
    folder.mkdir()
    target = make_pair(folder, extra_dump=_dump())
    assert part_search.refresh_if_due(target)
    found = part_search.search(target, 'syn quill ')
    assert found['state'] == 'ready' and found['total']
    index = part_search.index_path(target)
    content = index.read_bytes()
    (offer if form == 'zip' else bare)(source, folder, tmp_path)

    result = take_in.take_in(target)
    assert result['status'] == 'taken_in', result
    assert (Path(result['replaced']) / index.name).read_bytes() == content and not index.exists()
    assert part_search.search(target, 'syn quill ')['state'] != 'ready'
    if form == 'bare':                                          # the catalogue is built again, as the message asks
        shutil.copy(source.parent / 'catalogue.db', folder / 'catalogue.db')
    assert part_search.refresh_if_due(target)
    new = part_search.search(target, 'item ')
    assert new['state'] == 'ready' and new['total']
    assert part_search.search(target, 'syn quill ')['total'] == 0


def test_only_finished_upgrade_copies_move(tmp_path):
    source, target = install(tmp_path / 'source', 'new'), install(tmp_path / 'target', 'old')
    folder = target.parent
    (folder / COPY).write_bytes(b'invented copy')
    stay = {name: f'invented {name}'.encode() for name in ('brickwork.db.before-upgrade-notes.txt', COPY + '.sha256', COPY + '.part')}
    for name, content in stay.items():
        (folder / name).write_bytes(content)
    twice = 'brickwork.db.before-upgrade-4.0-20260102T000000000000Z'       # a good name, but the file has a second name
    (folder / 'mine').write_bytes(b'invented file with two names')
    os.link(folder / 'mine', folder / twice)
    stay[twice] = b'invented file with two names'
    offer(source, folder, tmp_path)
    result = take_in.take_in(target)
    assert result['status'] == 'taken_in', result
    aside = Path(result['replaced'])
    assert (aside / COPY).read_bytes() == b'invented copy' and not (folder / COPY).exists()
    for name, content in stay.items():
        assert (folder / name).read_bytes() == content and not (aside / name).exists(), name


def test_a_failed_first_install_says_that_there_is_no_database(tmp_path, monkeypatch):
    source = install(tmp_path / 'source', 'new')
    template = tmp_path / 'template'
    sent = offer(source, template, tmp_path)
    name, content = sent.name, sent.read_bytes()
    real, calls = os.rename, []

    def count(old, new):
        calls.append(1)
        real(old, new)

    shutil.copytree(template, tmp_path / 'counted')
    with monkeypatch.context() as patch:
        patch.setattr(os, 'rename', count)
        assert take_in.take_in(tmp_path / 'counted' / 'brickwork.db')['status'] == 'taken_in'
    renames = len(calls)
    assert renames >= 3
    for fail in range(1, renames + 1):
        folder = tmp_path / f'run{fail}'
        shutil.copytree(template, folder)
        attempts = []

        def rename(old, new):
            attempts.append(1)
            if len(attempts) == fail:
                raise OSError('invented failure')
            real(old, new)

        with monkeypatch.context() as patch:
            patch.setattr(os, 'rename', rename)
            result = take_in.take_in(folder / 'brickwork.db')
        assert result['status'] == 'undone', result
        assert 'There was no database before, and there is none now; nothing was lost.' in result['message']
        assert 'The old database is back' not in result['message']
        assert not (folder / 'brickwork.db').exists() and not (folder / 'catalogue.db').exists()
        assert (folder / 'restore' / name).read_bytes() == content
        assert not use_lock.journal_path(folder / 'brickwork.db').exists()
        assert not list((folder / 'replaced').iterdir())
        assert take_in.take_in(folder / 'brickwork.db')['status'] == 'taken_in'


def test_token_events_cannot_be_undone_after_a_take_in(tmp_path):
    source, target = install(tmp_path / 'source', 'new'), install(tmp_path / 'target', 'old')
    with closing(core_connect(source)) as db:
        for name in ('phone', 'tablet'):
            tokens.create(db, name, ['read'])
        tokens.revoke(db, db.execute('SELECT id FROM api_token WHERE name=?', ('phone',)).fetchone()[0])
        db.commit()
    offer(source, target.parent, tmp_path)
    assert take_in.take_in(target)['status'] == 'taken_in'

    with closing(core_connect(target)) as db:
        events = [r[0] for r in db.execute("SELECT id FROM event WHERE entity_kind='bw_token' ORDER BY id")]
        assert len(events) >= 3

        def refused():
            for event in events:
                with pytest.raises(ValueError, match='Token changed since this event'):
                    tokens.undo(db, event)
                db.rollback()

        refused()
        assert db.execute('SELECT count(*) FROM api_token').fetchone()[0] == 0
        tokens.create(db, 'phone', ['read'])
        db.commit()
        made = [tuple(r) for r in db.execute('SELECT * FROM api_token')]
        refused()
        assert [tuple(r) for r in db.execute('SELECT * FROM api_token')] == made


# ---------- refused and busy ----------

@pytest.mark.parametrize('case', ('damaged', 'newer', 'oversized', 'two', 'database link', 'restore link', 'other file system', 'changed'))
def test_refused_changes_nothing(tmp_path, monkeypatch, case):
    source, target = install(tmp_path / 'source', 'new'), install(tmp_path / 'target', 'old')
    folder = target.parent
    offered = bare(source, folder, tmp_path)
    if case == 'damaged':
        offered.write_bytes(b'SQLite format 3\x00' + b'\xff' * 8192)
    elif case == 'newer':
        with closing(sqlite3.connect(offered)) as db:
            db.execute("UPDATE meta SET value='9.0' WHERE key='schema_version'")
            db.commit()
    elif case == 'oversized':
        monkeypatch.setattr(move, 'PACKED_LIMIT', 100)
    elif case == 'two':
        shutil.copy(offered, folder / 'restore' / 'second.DB')
    elif case == 'database link':
        os.rename(target, folder / 'real.db')
        target.symlink_to('real.db')
    elif case == 'restore link':
        os.rename(folder / 'restore', folder / 'elsewhere')
        (folder / 'restore').symlink_to('elsewhere')
    elif case == 'other file system':
        real = take_in._device
        monkeypatch.setattr(take_in, '_device', lambda path: real(path) + (Path(path).name == 'restore'))
    else:
        check = move.check

        def touched(candidate, work):
            found = check(candidate, work)
            os.utime(candidate, ns=(1, 1))
            return found

        monkeypatch.setattr(move, 'check', touched)
    before = tree(folder)
    result = take_in.take_in(target)
    assert result['status'] == 'refused', result
    assert 'Nothing was changed' in result['message']
    assert tree(folder) == before


@pytest.mark.parametrize('holder', ('process', 'build'))
def test_busy(tmp_path, holder):
    source, target = install(tmp_path / 'source', 'new'), install(tmp_path / 'target', 'old')
    offer(source, target.parent, tmp_path)
    before = tree(target.parent)
    if holder == 'build':
        with swap.build_lock(target.parent / 'catalogue.db'):
            assert take_in.take_in(target)['status'] == 'busy'
    else:
        code = ('import sys; from brickwork.store4 import use_lock; use_lock.hold(sys.argv[1]); '
                'print("held", flush=True); sys.stdin.read()')
        other = subprocess.Popen([sys.executable, '-c', code, str(target)], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            assert other.stdout.readline() == b'held\n'
            assert take_in.take_in(target)['status'] == 'busy'
        finally:
            other.communicate(timeout=30)
    assert tree(target.parent) == before


def test_without_file_locks_nothing_changes(tmp_path, monkeypatch):
    source, target = install(tmp_path / 'source', 'new'), install(tmp_path / 'target', 'old')
    offer(source, target.parent, tmp_path)
    before = tree(target.parent)

    def refuse(path):
        raise use_lock.NoLocks('invented')

    monkeypatch.setattr(use_lock, 'alone', refuse)
    assert take_in.take_in(target)['status'] == 'no_locks'
    assert tree(target.parent) == before


# ---------- killed and failed ----------

class Ready:
    """A target with a move file offered, copied freshly for each run."""

    def __init__(self, tmp_path):
        self.tmp = tmp_path
        source, target = install(tmp_path / 'source', 'new'), install(tmp_path / 'template', 'old')
        (target.parent / COPY).write_bytes(b'invented copy')
        (target.parent / 'part_search.db').write_bytes(b'invented index')
        (target.parent / 'backup').mkdir()
        for name, content in BACKUPS.items():
            (target.parent / 'backup' / name).write_bytes(content)
        offered = offer(source, target.parent, tmp_path)
        self.name, self.sent = offered.name, offered.read_bytes()
        with zipfile.ZipFile(offered) as archive:
            (tmp_path / 'member.db').write_bytes(archive.read('catalogue.db'))
        self.catalogue = catalogue_rows(tmp_path / 'member.db', tmp_path)
        assert ('marker', 'new') in self.catalogue['meta']
        self.index = index_rows(source.parent / 'catalogue.db', tmp_path)
        assert self.index
        self.old = database_files(target.parent)
        assert {'brickwork.db', 'brickwork.db-wal', 'catalogue.db', 'part_search.db', COPY} <= self.old.keys()
        self.count = 0

    def copy(self, source='template'):
        self.count += 1
        folder = self.tmp / f'run{self.count}'
        shutil.copytree(self.tmp / source, folder, symlinks=True)
        return folder

    def child(self, folder, stop=0, fail=0):
        """The names of the points passed, or None when the process was killed."""
        done = subprocess.run([sys.executable, '-c', CHILD, str(folder / 'brickwork.db'), str(stop), str(fail)], cwd=ROOT,
                              capture_output=True, text=True, timeout=120)
        assert done.returncode == (9 if stop else 0), done.stderr
        return None if stop else done.stdout.split()

    def whole(self, folder):
        """'old' or 'new': the live set is completely one of them and the other one is complete in its place."""
        live = database_files(folder)
        if live == self.old:
            assert (folder / 'restore' / self.name).read_bytes() == self.sent
            assert files_in(folder / 'backup') == BACKUPS
            assert not list((folder / 'replaced').glob('*/backup/*'))
            return 'old'
        assert set(live) == {'brickwork.db', 'catalogue.db'}, sorted(live)
        assert catalogue_rows(folder / 'catalogue.db', self.tmp) == self.catalogue
        assert index_rows(folder / 'catalogue.db', self.tmp) == self.index
        assert marker(folder / 'brickwork.db', self.tmp) == 'new'
        aside = old_folder(folder)
        assert {p.name: p.read_bytes() for p in aside.iterdir() if p.is_file()} == self.old
        assert (aside / 'taken-in' / self.name).read_bytes() == self.sent and not (folder / 'restore' / self.name).exists()
        assert files_in(aside / 'backup') == BACKUPS and files_in(folder / 'backup') == {}
        return 'new'

    def killed_state(self, folder):
        """What must hold right after a kill. Returns the state of the journal, or None."""
        path = folder / 'brickwork.db'
        file = use_lock.journal_path(path)
        if not file.exists():
            assert path.exists()
            return None
        state = json.loads(file.read_text())['state']
        with pytest.raises(use_lock.TakeInPending):
            use_lock.hold(path)
        if not path.exists():
            with pytest.raises(use_lock.TakeInPending):
                connect(path, folder / 'catalogue.db')
            assert not path.exists()
        return state

    def recover(self, folder):
        """The next start, then one more."""
        state = self.killed_state(folder)
        result = take_in.take_in(folder / 'brickwork.db')
        assert not use_lock.journal_path(folder / 'brickwork.db').exists()
        found = self.whole(folder)
        if state == 'apply':
            assert (result['status'], found) == ('finished', 'new')
        elif state == 'undo':
            assert (result['status'], found) == ('undone', 'old')
            assert 'The old database is back' in result['message']
            assert not list((folder / 'replaced').iterdir())
        else:
            assert result['status'] in ('taken_in', 'nothing'), result
        if state != 'undo':
            assert found == 'new'
            assert take_in.take_in(folder / 'brickwork.db')['status'] == 'nothing'
            assert self.whole(folder) == 'new'


@pytest.fixture
def ready(tmp_path):
    return Ready(tmp_path)


def test_a_kill_at_every_point(ready):
    points = ready.child(ready.copy())
    assert points.count('before_rename') >= 8 and 'after_journal' in points and 'after_journal_removal' in points
    for stop in range(1, len(points) + 1):
        folder = ready.copy()
        ready.child(folder, stop=stop)
        ready.recover(folder)


def test_a_failed_rename_is_undone(ready, monkeypatch):
    renames = ready.child(ready.copy()).count('before_rename')
    real = os.rename
    for fail in range(1, renames + 1):
        folder = ready.copy()
        calls = []

        def rename(source, target):
            calls.append(1)
            if len(calls) == fail:
                raise OSError('invented failure')
            real(source, target)

        with monkeypatch.context() as patch:
            patch.setattr(os, 'rename', rename)
            result = take_in.take_in(folder / 'brickwork.db')
        assert result['status'] == 'undone' and 'nothing was lost' in result['message']
        assert 'The old database is back' in result['message']
        assert ready.whole(folder) == 'old'
        assert not use_lock.journal_path(folder / 'brickwork.db').exists()
        assert not list((folder / 'replaced').iterdir())


def test_a_kill_at_every_point_of_the_undo(ready):
    last = ready.child(ready.copy()).count('before_rename')
    points = ready.child(ready.copy(), fail=last)
    assert 'undo_recorded' in points and points.count('undo_step') >= 8
    for stop in range(points.index('undo_recorded') + 1, len(points) + 1):
        folder = ready.copy()
        ready.child(folder, stop=stop, fail=last)
        ready.recover(folder)


@pytest.mark.parametrize('undoing', (False, True), ids=('apply', 'undo'))
def test_a_second_kill_during_the_recovery(ready, undoing):
    renames = ready.child(ready.copy()).count('before_rename')
    fail = renames if undoing else 0
    points = ready.child(ready.copy(), fail=fail)
    # The first kill comes after the last new file is in place, or half way through the undo.
    if undoing:
        stop = [i for i, name in enumerate(points, 1) if name == 'after_rename' and i > points.index('undo')][3]
    else:
        stop = [i for i, name in enumerate(points, 1) if name == 'after_rename'][renames - 2]
    ready.child(ready.copy('template'), stop=stop, fail=fail)
    broken = ready.tmp / f'run{ready.count}'
    again = ready.child(ready.copy(broken.name))
    for second in range(1, len(again) + 1):
        folder = ready.copy(broken.name)
        ready.child(folder, stop=second)
        ready.recover(folder)


def test_an_undo_that_fails_is_stuck(ready, monkeypatch):
    folder = ready.copy()
    real, calls = os.rename, []

    def rename(source, target):
        calls.append(1)
        if len(calls) >= 6:
            raise OSError('invented failure')
        real(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(os, 'rename', rename)
        with pytest.raises(take_in.Stuck, match='do not delete anything'):
            take_in.take_in(folder / 'brickwork.db')
    assert ready.killed_state(folder) == 'undo'
    assert take_in.take_in(folder / 'brickwork.db')['status'] == 'undone'
    assert ready.whole(folder) == 'old'


@pytest.mark.parametrize('content', ('not json', '{"format": 2}',
                                     '{"format": 1, "state": "apply", "stamp": "20260101T000000000000Z", "file": "x.db", '
                                     '"moves": [{"kind": "out", "live": "../x", "private": "y", "required": true}]}'),
                         ids=('unreadable', 'format', 'leaves the folder'))
def test_a_journal_that_cannot_be_used_is_stuck(tmp_path, content):
    target = install(tmp_path / 'target', 'old')
    (target.parent / '.take-in').mkdir()
    use_lock.journal_path(target).write_text(content)
    before = database_files(target.parent)
    with pytest.raises(take_in.Stuck):
        take_in.take_in(target)
    assert database_files(target.parent) == before
    assert use_lock.journal_path(target).read_text() == content
