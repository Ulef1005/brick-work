"""Automatic backups (#2046): a checked move file in `backup/` at the start and once a day, the newest two stay. Invented data."""
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import errno
import fcntl
import logging
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import zipfile

import pytest

from brickwork.core import auto_backup, drainer, move, take_in
from brickwork.store4 import backup_file, upgrade_copy, use_lock
from tests.test_move_start import SERVE, journal, new_app
from tests.test_take_in import ROOT, install, marker, offer, query, tree, write
from tests.test_use_lock import end, start

SPAWN = auto_backup.spawn
DAY, HOUR, START_AGE = auto_backup.DAY, auto_backup.HOUR, auto_backup.START_AGE
BOTH = (move.COLLECTION, move.CATALOGUE)
# Holds the backup lock until the end of its input.
HOLDER = '''
import fcntl, sys
file = open(sys.argv[1] + '.backup.lock', 'a')
fcntl.flock(file, fcntl.LOCK_EX)
print('held', flush=True)
sys.stdin.read()
'''
# The start of a child script: says its process id in the file INVENTED_MARK.
MARK = '''
import os, signal, sys, time
def mark():
    name = os.environ['INVENTED_MARK']
    with open(name + '.new', 'w') as file:
        file.write(str(os.getpid()))
    os.replace(name + '.new', name)
'''
# A child that stops inside the check of its new backup.
HANG = MARK + '''
from brickwork.core import auto_backup, move
def check(source, work):
    mark()
    time.sleep(60)
move.check = check
auto_backup.main()
'''
KILLED = '''
import os, signal
from brickwork.core import auto_backup, move
move.check = lambda source, work: os.kill(os.getpid(), signal.SIGKILL)
auto_backup.main()
'''
# Does not take a lock and does not watch the lifeline.
SLEEPER = MARK + '''
mark()
time.sleep(30)
'''
PARENT = '''
import sys
from brickwork.core import auto_backup
auto_backup._command = lambda *args: [sys.executable, '-c', sys.argv[2], *map(str, args)]
auto_backup.run_once(sys.argv[1], 0)
'''
WRITER = '''
import sqlite3, sys, time
db = sqlite3.connect(sys.argv[1], isolation_level=None, timeout=30)
number = 0
while True:
    db.execute("INSERT INTO setting(key, value) VALUES(?, 'invented')", (f'row-{number:06d}',))
    if not number:
        print('held', flush=True)
    number += 1
    time.sleep(0.005)
'''


class Stop(BaseException):
    """Ends a loop from its sleep."""


@pytest.fixture(autouse=True)
def spawned(monkeypatch):
    """A clean environment; the targets of the threads that would have been started."""
    for name in ('BW_AUTO_BACKUP', 'BW_READ_ONLY', 'BW_MEDIA_PATH', 'BW_DB_PATH', 'BRICKWORK_TAKE_IN'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(drainer, 'enabled', lambda: False)
    targets = []
    monkeypatch.setattr(auto_backup, 'spawn', targets.append)
    return targets


@pytest.fixture
def path(tmp_path):
    return install(tmp_path / 'data', 'mine')


def folder_of(path):
    return path.parent / 'backup'


def back_up(path, age=0):
    return auto_backup.back_up(path, path.parent / 'catalogue.db', age)


def in_process(monkeypatch):
    """`run_once` without a child process, so that a test can replace what the try uses."""
    monkeypatch.setattr(auto_backup, '_child', auto_backup.back_up)


def script(monkeypatch, code):
    monkeypatch.setattr(auto_backup, '_command', lambda *args: [sys.executable, '-c', code, *map(str, args)])


def named(hours):
    """The name of a backup that is `hours` old; negative for the future."""
    return f'brickwork-backup-{(datetime.now(timezone.utc) - timedelta(hours=hours)).strftime(backup_file.STAMP)}.zip'


def fake(folder, hours=0, name=None, members=BOTH, data=None):
    folder.mkdir(exist_ok=True)
    file = folder / (name or named(hours))
    with zipfile.ZipFile(file, 'w') as archive:
        for member in members:
            archive.writestr(member, data or f'invented {hours}')
    return file


def damage(file):
    """Flip one byte inside the data of the first member; the directory of the zip stays good."""
    content = bytearray(file.read_bytes())
    content[content.index(b'x' * 100) + 50] ^= 1
    file.write_bytes(content)


def finished(folder):
    return sorted(p.name for p in folder.iterdir() if auto_backup.FINISHED.fullmatch(p.name))


def contents(files):
    return {file.name: file.read_bytes() for file in files}


def warnings(caplog):
    return [r.getMessage() for r in caplog.records if r.name == auto_backup.__name__ and r.levelno >= logging.WARNING]


def wait_for(done, seconds=20):
    until = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < until, 'waited too long'
        time.sleep(0.02)


def lock_free(path):
    with open(str(path) + '.backup.lock', 'a') as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
    return True


def gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


# ---------- end to end ----------

def test_a_backup_of_a_running_install_restores(tmp_path):
    source = install(tmp_path / 'source', 'mine')
    with closing(sqlite3.connect(source)) as db:
        db.executemany("INSERT INTO setting(key, value) VALUES(?, 'invented')", [(f'base-{n}',) for n in range(500)])
        db.commit()
    own = ('data/images/own/photo.jpg', 'data/instructions/manual.pdf', 'data/models/own/model.ldr')
    for name in own:
        (source.parent / name).parent.mkdir(parents=True, exist_ok=True)
        (source.parent / name).write_bytes(b'invented ' + name.encode())
    count = "SELECT count(*), coalesce(max(key), '') FROM setting WHERE key LIKE 'row-%'"
    writer = start(WRITER, source)
    try:
        with closing(sqlite3.connect(source, timeout=30)) as db:
            before = db.execute(count).fetchone()[0]
        assert auto_backup.run_once(source, DAY) == 'written'
        with closing(sqlite3.connect(source, timeout=30)) as db:
            after = db.execute(count).fetchone()[0]
    finally:
        writer.kill()
        end(writer)

    target = tmp_path / 'target'
    for name in ('backup', 'data/images/own', 'data/instructions', 'data/models/own'):
        shutil.copytree(source.parent / name, target / name)
    (target / 'restore').mkdir()
    shutil.move(target / 'backup' / finished(target / 'backup')[-1], target / 'restore')
    env = dict(os.environ, BW_DB_PATH=str(target / 'brickwork.db'), PYTHONPATH=str(ROOT))
    done = subprocess.run([sys.executable, '-c', SERVE, str(ROOT)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert 'serving mine' in done.stdout
    restored = target / 'brickwork.db'
    assert marker(restored, tmp_path) == 'mine'
    assert query(restored, tmp_path, "SELECT count(*) FROM setting WHERE key LIKE 'base-%'") == [(500,)]
    rows, last = query(restored, tmp_path, count)[0]
    assert before <= rows <= after and last == f'row-{rows - 1:06d}'               # one moment of the database, without a gap
    for name in own:
        assert (target / name).read_bytes() == b'invented ' + name.encode()


# ---------- off, read only, on ----------

def test_off_or_read_only_writes_nothing(path, spawned):
    before = tree(path.parent)
    auto_backup.start(path, False, False)
    auto_backup.start(path, True, True)
    assert tree(path.parent) == before and spawned == [] and not list(path.parent.glob('*.backup.lock'))


@pytest.mark.parametrize('setting', ({}, {'BW_AUTO_BACKUP': '1', 'BW_READ_ONLY': '1'}), ids=('off', 'read only'))
def test_the_app_starts_no_backup(path, monkeypatch, spawned, setting):
    for name, value in setting.items():
        monkeypatch.setenv(name, value)
    new_app(path)
    assert spawned == [] and not folder_of(path).exists() and not list(path.parent.glob('*.backup.lock'))


def test_the_demo_turns_it_off(tmp_path, monkeypatch):
    from brickwork.demo import export
    for name in ('BW_DB_PATH', 'BW_EMBEDDED_WORKER', 'BW_ALLOW_NO_LOGIN', 'BW_AUTHENTICATION_PASSWORD'):
        monkeypatch.setenv(name, 'invented')
    monkeypatch.setenv('BW_AUTO_BACKUP', '1')
    seen = []

    def look(app):
        seen.append(os.environ['BW_AUTO_BACKUP'])
        raise Stop

    monkeypatch.setattr('brickwork.app.setup_app', look)
    with pytest.raises(Stop):
        export.make_app(tmp_path / 'brickwork.db')
    assert seen == ['0']


@pytest.mark.parametrize('before', ('1', None), ids=('was set', 'was not set'))
def test_the_demo_puts_the_setting_back(tmp_path, monkeypatch, before):
    from brickwork.demo import export
    for name in ('BW_DB_PATH', 'BW_EMBEDDED_WORKER', 'BW_ALLOW_NO_LOGIN', 'BW_AUTHENTICATION_PASSWORD'):
        monkeypatch.setenv(name, 'invented')
    monkeypatch.setenv('BW_AUTO_BACKUP', before or 'invented')      # also when unset, so that the test itself leaves nothing behind
    if before is None:
        monkeypatch.delenv('BW_AUTO_BACKUP')
    seen = []

    def stop(app):
        seen.append(os.environ['BW_AUTO_BACKUP'])
        raise Stop

    monkeypatch.setattr(export.dataset, 'build', lambda *args: {})  # the demo's data is not needed: it stops in `make_app`
    monkeypatch.setattr('brickwork.app.setup_app', stop)
    with pytest.raises(Stop):
        export.export(tmp_path / 'out')
    assert seen == ['0'] and os.environ.get('BW_AUTO_BACKUP') == before


def test_the_app_starts_the_work(path, monkeypatch):
    threads = []

    def stop(seconds):
        threads.append(threading.current_thread())
        raise Stop

    def quietly(target):
        try:
            target()
        except Stop:
            pass

    monkeypatch.setattr(auto_backup, 'spawn', lambda target: SPAWN(lambda: quietly(target)))
    monkeypatch.setattr(auto_backup, 'sleep', stop)
    monkeypatch.setenv('BW_AUTO_BACKUP', '1')
    new_app(path)
    wait_for(lambda: threads)
    threads[0].join(10)
    assert threads[0].name == 'brickwork-auto-backup' and threads[0].daemon and not threads[0].is_alive()
    assert len(finished(folder_of(path))) == 1


def test_an_error_at_the_start_does_not_stop_the_app(path, monkeypatch, caplog):
    def broken(target):
        raise RuntimeError('invented')

    monkeypatch.setattr(auto_backup, 'spawn', broken)
    monkeypatch.setenv('BW_AUTO_BACKUP', '1')
    new_app(path)
    assert len(warnings(caplog)) == 1


def test_the_path_is_made_absolute_at_the_start(path, monkeypatch, spawned):
    seen = []
    monkeypatch.setattr(auto_backup, 'loop', lambda path, sleep: seen.append(path))
    monkeypatch.chdir(path.parent)
    auto_backup.start('brickwork.db', False, True)
    monkeypatch.chdir(path.parent.parent)
    spawned[0]()
    assert seen == [path.absolute()]


# ---------- failures ----------

FAILURES = ('full disk', 'export', 'check', 'no catalogue in the file', 'catalogue', 'link', 'file', 'unreadable')


@pytest.mark.parametrize('failure', FAILURES)
def test_a_failure_keeps_the_older_backups(path, tmp_path, monkeypatch, caplog, failure):
    folder = folder_of(path)
    old = [fake(folder, 30), fake(folder, 50)]
    kept = contents(old)
    where = folder

    def refuse(*args, **kwargs):
        raise move.MoveRefused('invented refusal')

    if failure == 'full disk':
        monkeypatch.setattr(auto_backup, '_free', lambda folder: 0)
    elif failure in ('export', 'check'):
        monkeypatch.setattr(move, failure, refuse)
    elif failure == 'no catalogue in the file':
        real = move.check
        monkeypatch.setattr(move, 'check', lambda source, work: replace(real(source, work), needs_catalogue=True))
    elif failure == 'catalogue':
        (path.parent / 'catalogue.db').unlink()
    elif failure in ('link', 'file'):
        where = tmp_path / 'elsewhere'
        folder.rename(where)
        if failure == 'link':
            folder.symlink_to(where)
        else:
            folder.write_text('invented')
    elif os.geteuid() == 0:
        pytest.skip('root reads every folder')
    else:
        folder.chmod(0o000)
    in_process(monkeypatch)
    try:
        assert auto_backup.run_once(path, 0) == 'failed'
    finally:
        if failure == 'unreadable':
            folder.chmod(0o700)
    assert sorted(p.name for p in where.iterdir()) == sorted(kept)
    assert contents(where / name for name in kept) == kept
    (warning,) = warnings(caplog)
    assert 'older backups are kept' in warning and 'tomorrow or at the next start' in warning
    if failure in ('link', 'file'):
        assert 'not a folder of its own' in warning
    if failure == 'full disk':
        assert 'MB are needed, 0 MB are free' in warning


def test_a_missing_catalogue_makes_no_folder(path):
    (path.parent / 'catalogue.db').unlink()
    state, text = back_up(path)
    assert state == 'failed' and 'Build it first' in text and not folder_of(path).exists()


def test_the_free_space_that_is_needed(path, monkeypatch):
    wal = Path(str(path) + '-wal')
    need = (3 * (path.stat().st_size + wal.stat().st_size) + 5 * (path.parent / 'catalogue.db').stat().st_size + backup_file.RESERVE)
    monkeypatch.setattr(auto_backup, '_free', lambda folder: need - 1)
    assert back_up(path)[0] == 'failed'
    monkeypatch.setattr(auto_backup, '_free', lambda folder: need)
    assert back_up(path)[0] == 'written'


# ---------- the order ----------

def test_the_final_name_comes_after_the_check(path, monkeypatch):
    folder = folder_of(path)
    old = sorted(fake(folder, hours).name for hours in (30, 50))
    real, seen = move.check, []

    def check(source, work):
        seen.append(finished(folder))
        return real(source, work)

    monkeypatch.setattr(move, 'check', check)
    assert back_up(path)[0] == 'written'
    assert seen == [old]


def test_a_failed_rename_removes_no_old_backup(path, monkeypatch):
    folder = folder_of(path)
    old = contents(fake(folder, hours) for hours in (30, 50, 70))
    real = os.rename

    def rename(source, target):
        if auto_backup.FINISHED.fullmatch(Path(target).name):
            raise OSError('invented')
        real(source, target)

    monkeypatch.setattr(os, 'rename', rename)
    in_process(monkeypatch)
    assert auto_backup.run_once(path, 0) == 'failed'
    assert contents(folder.iterdir()) == old


def test_a_file_at_the_final_name_is_not_replaced(path, monkeypatch):
    folder = folder_of(path)
    real, made = move.check, []

    def check(source, work):
        made.append(folder / (source.name[1:-len('.part')] + '.zip'))
        made[0].write_text('invented')
        return real(source, work)

    monkeypatch.setattr(move, 'check', check)
    assert back_up(path)[0] == 'failed'
    assert made[0].read_text() == 'invented' and list(folder.iterdir()) == made


# ---------- which files stay ----------

def test_the_new_one_and_the_newest_old_one_stay(path):
    folder = folder_of(path)
    old = [fake(folder, hours).name for hours in (30, 50, 70)]
    assert back_up(path)[0] == 'written'
    left = finished(folder)
    assert len(left) == 2 and left[0] == old[0] and left[1] not in old
    with zipfile.ZipFile(folder / left[1]) as archive:
        assert sorted(archive.namelist()) == sorted(BOTH)


def test_other_files_are_never_touched(path, tmp_path):
    folder = folder_of(path)
    good, older = fake(folder, 30), fake(folder, 50)
    exported = move.export(path, folder)
    mine = fake(folder, name='my.zip')
    suffixed = fake(folder, name=named(100) + '.old')
    digits = fake(folder, name=named(101).translate({ord(str(n)): 0x660 + n for n in range(10)}))
    target = fake(tmp_path, name='target.zip')
    link = folder / named(102)
    link.symlink_to(target)
    named_folder = folder / named(103)
    named_folder.mkdir()
    linked = fake(folder, 104)
    os.link(linked, folder / 'second-name')
    damaged = fake(folder, 105)
    damaged.write_bytes(damaged.read_bytes()[:40])
    (folder / 'sub').mkdir()
    inner = fake(folder / 'sub', 106)
    others = [exported, mine, suffixed, digits, target, linked, damaged, inner]
    kept = {file: file.read_bytes() for file in others}
    assert back_up(path)[0] == 'written'
    assert {file: file.read_bytes() for file in others} == kept
    assert link.is_symlink() and named_folder.is_dir()
    assert good.exists() and not older.exists()


@pytest.mark.parametrize('kind', ('cut off', 'no catalogue', 'link', 'other digits', 'suffix', 'no date'))
def test_what_does_not_count_as_one_of_the_two(path, tmp_path, kind):
    folder = folder_of(path)
    good, older = fake(folder, 30), fake(folder, 50)
    if kind == 'cut off':
        odd = fake(folder, 1)
        odd.write_bytes(odd.read_bytes()[:40])
    elif kind == 'no catalogue':
        odd = fake(folder, 1, members=(move.COLLECTION,))
    elif kind == 'link':
        odd = folder / named(1)
        odd.symlink_to(fake(tmp_path, name='target.zip'))
    elif kind == 'other digits':
        odd = fake(folder, name=named(1).translate({ord(str(n)): 0x660 + n for n in range(10)}))
    elif kind == 'suffix':
        odd = fake(folder, name=named(1) + '.old')
    else:
        odd = fake(folder, name='brickwork-backup-20261399T000000000000Z.zip')
    assert back_up(path)[0] == 'written'
    assert os.path.lexists(odd) and good.exists() and not older.exists()


def test_a_file_that_changed_before_its_removal_stays(tmp_path, monkeypatch):
    folder = tmp_path / 'backup'
    new, second, third = fake(folder, 0), fake(folder, 30), fake(folder, 50)
    real = auto_backup._good

    def good(where):
        found = real(where)
        (tmp_path / 'other').write_text('invented')
        os.replace(tmp_path / 'other', third)
        return found

    monkeypatch.setattr(auto_backup, '_good', good)
    auto_backup._remove_old(folder, new)
    assert new.exists() and second.exists() and third.read_text() == 'invented'


def test_without_the_new_file_nothing_is_removed(tmp_path):
    folder = tmp_path / 'backup'
    old = [fake(folder, hours) for hours in (30, 50, 70)]
    auto_backup._remove_old(folder, folder / named(0))
    assert all(file.exists() for file in old)


def test_a_time_in_the_future_is_trusted_least(tmp_path):
    folder = tmp_path / 'backup'
    new, past, future = fake(folder, 0), fake(folder, 30), fake(folder, -9000)
    auto_backup._remove_old(folder, new)
    assert new.exists() and past.exists() and not future.exists()


def test_a_removal_that_fails_is_still_a_backup(path, monkeypatch):
    folder = folder_of(path)
    old = [fake(folder, hours) for hours in (30, 50)]
    real = os.unlink

    def unlink(name, **options):
        if Path(name) in old:
            raise OSError('invented')
        real(name, **options)

    monkeypatch.setattr(os, 'unlink', unlink)
    assert back_up(path)[0] == 'written'
    assert len(finished(folder)) == 3


def test_the_older_one_that_is_kept_is_whole(path):
    folder = folder_of(path)
    newest, whole, oldest = [fake(folder, hours, data=b'x' * 1000) for hours in (30, 50, 70)]
    damage(newest)
    assert newest in [file for _, file, _ in auto_backup._good(folder)]
    assert back_up(path)[0] == 'written'
    assert newest.exists() and whole.exists() and not oldest.exists()
    assert len(finished(folder)) == 3


def test_without_a_whole_older_one_nothing_is_removed(path):
    folder = folder_of(path)
    old = [fake(folder, hours, data=b'x' * 1000) for hours in (30, 50, 70)]
    for file in old:
        damage(file)
    assert back_up(path)[0] == 'written'
    assert all(file.exists() for file in old) and len(finished(folder)) == 4


# ---------- a take-in ----------

def test_a_take_in_sets_the_old_backups_aside(path, tmp_path):
    folder = folder_of(path)
    linked = fake(folder, 2)                                # a copy tool may give a backup a second name
    os.link(linked, folder / 'second-name')
    old = contents([fake(folder, 1), linked, fake(folder, 30)])
    mine = folder / 'notes.txt'
    mine.write_text('invented')
    exported = fake(folder, name='brickwork-move-20260101T000000000000Z.zip')
    target = fake(tmp_path, name='target.zip')
    link = folder / named(102)
    link.symlink_to(target)
    named_folder = folder / named(103)
    named_folder.mkdir()
    stay = contents([mine, exported, target, folder / 'second-name'])
    names = {p.name for p in folder.iterdir()} - set(old)
    offer(install(tmp_path / 'source', 'new'), path.parent, tmp_path)

    result = take_in.take_in(path)
    assert result['status'] == 'taken_in', result
    assert auto_backup.run_once(path, START_AGE) == 'written'
    aside = Path(result['replaced']) / 'backup'
    assert contents(aside.iterdir()) == old
    (new,) = {p.name for p in folder.iterdir()} - names
    assert auto_backup.FINISHED.fullmatch(new)
    assert contents([mine, exported, target, folder / 'second-name']) == stay
    assert link.is_symlink() and named_folder.is_dir()


def test_a_take_in_leaves_a_linked_backup_folder_alone(path, tmp_path):
    elsewhere = tmp_path / 'elsewhere'
    old = contents([fake(elsewhere, 1), fake(elsewhere, 30)])
    folder_of(path).symlink_to(elsewhere)
    offer(install(tmp_path / 'source', 'new'), path.parent, tmp_path)
    result = take_in.take_in(path)
    assert result['status'] == 'taken_in', result
    assert contents(elsewhere.iterdir()) == old and folder_of(path).is_symlink()
    assert not (Path(result['replaced']) / 'backup').exists()


def on_another_device(monkeypatch):
    real = take_in._device
    monkeypatch.setattr(take_in, '_device', lambda path: real(path) + (Path(path).name == 'backup'))


def test_backups_on_another_file_system_refuse_a_take_in(path, tmp_path, monkeypatch):
    fake(folder_of(path), 1)
    offer(install(tmp_path / 'source', 'new'), path.parent, tmp_path)
    before = tree(path.parent)
    on_another_device(monkeypatch)
    result = take_in.take_in(path)
    assert result['status'] == 'refused', result
    for part in (str(folder_of(path).resolve()), 'another file system', 'Move them out of that folder first', 'Nothing was changed'):
        assert part in result['message']
    assert tree(path.parent) == before and not list((path.parent / 'replaced').iterdir())


def test_another_file_system_without_backups_does_not_matter(path, tmp_path, monkeypatch):
    folder_of(path).mkdir()
    (folder_of(path) / 'notes.txt').write_text('invented')
    offer(install(tmp_path / 'source', 'new'), path.parent, tmp_path)
    on_another_device(monkeypatch)
    assert take_in.take_in(path)['status'] == 'taken_in'


# ---------- what a killed backup left ----------

def leftovers(folder):
    """An unfinished file of ours, a working folder of a killed export and three things that only look like ours."""
    stamp = '20260101T000000000000Z'
    part = folder / f'.brickwork-backup-{stamp}.part'
    part.write_text('invented')
    work = folder / (move.PREFIX + 'abcd1234')
    work.mkdir()
    (work / 'in-use.lock').touch()
    (work / 'move.zip').write_text('invented')
    link = folder / '.brickwork-backup-20260102T000000000000Z.part'
    link.symlink_to(part.parent.parent / 'brickwork.db')
    (folder / '.brickwork-backup-20260103T000000000000Z.part').mkdir()
    other = folder / f'.brickwork-backup-{stamp}.part.old'
    other.write_text('invented')
    return [part, work], [link, folder / '.brickwork-backup-20260103T000000000000Z.part', other]


def test_the_next_run_tidies_also_without_a_backup(path):
    folder = folder_of(path)
    fake(folder, 1)
    ours, others = leftovers(folder)
    assert back_up(path, DAY)[0] == 'recent'
    assert not any(os.path.lexists(item) for item in ours) and all(os.path.lexists(item) for item in others)
    assert path.is_file()


def test_nothing_is_tidied_while_another_process_holds_the_lock(path):
    folder = folder_of(path)
    folder.mkdir()
    ours, others = leftovers(folder)
    other = start(HOLDER, path)
    try:
        assert back_up(path)[0] == 'busy'
        assert all(os.path.lexists(item) for item in ours + others)
    finally:
        end(other)


# ---------- one at a time ----------

def test_a_held_lock_means_busy(path, caplog):
    other = start(HOLDER, path)
    try:
        assert auto_backup.run_once(path, DAY) == 'busy'
        assert not folder_of(path).exists() and warnings(caplog) == []
    finally:
        end(other)
    assert auto_backup.run_once(path, DAY) == 'written'


def test_two_children_write_one_backup(path):
    states = []
    threads = [threading.Thread(target=lambda: states.append(auto_backup.run_once(path, DAY))) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert states.count('written') == 1 and set(states) <= {'written', 'busy', 'recent'}
    assert len(finished(folder_of(path))) == 1


@pytest.mark.parametrize('code', (errno.ENOLCK, errno.EOPNOTSUPP), ids=('ENOLCK', 'EOPNOTSUPP'))
@pytest.mark.parametrize('way', ('every lock', 'exclusive locks'))
def test_without_file_locks(path, monkeypatch, caplog, way, code):
    real = fcntl.flock

    def refuse(file, operation):
        if way == 'every lock' or operation & fcntl.LOCK_EX:
            raise OSError(code, 'no locks here')
        real(file, operation)

    monkeypatch.setattr(fcntl, 'flock', refuse)
    in_process(monkeypatch)

    def sleep(seconds):
        raise AssertionError('the loop must end')

    auto_backup.loop(path, sleep)
    assert not folder_of(path).exists() and len(warnings(caplog)) == 1


def refuse_to_open(monkeypatch, ending, code):
    """Opening the lock file with this ending fails; `use_lock` opens its file with the same function."""
    real = upgrade_copy._open_lock

    def open_lock(name):
        if str(name).endswith(ending):
            raise OSError(code, 'invented')
        return real(name)

    monkeypatch.setattr(upgrade_copy, '_open_lock', open_lock)


@pytest.mark.parametrize('cause', ('EMFILE', 'EACCES', 'EIO', 'flock', 'folder'))
def test_another_error_of_the_lock_is_tried_again(path, monkeypatch, caplog, cause):
    in_process(monkeypatch)
    lock = Path(str(path) + '.backup.lock')
    broken = pytest.MonkeyPatch()
    real = fcntl.flock

    def flock(file, operation):
        if operation & fcntl.LOCK_EX:
            raise OSError(errno.EIO, 'invented')
        real(file, operation)

    if cause == 'folder':
        lock.mkdir()
    elif cause == 'flock':
        broken.setattr(fcntl, 'flock', flock)
    else:
        refuse_to_open(broken, '.backup.lock', getattr(errno, cause))
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            raise Stop
        assert not folder_of(path).exists()
        broken.undo()
        if cause == 'folder':
            lock.rmdir()

    try:
        with pytest.raises(Stop):
            auto_backup.loop(path, sleep)
    finally:
        broken.undo()
    assert waits == [DAY, HOUR] and len(finished(folder_of(path))) == 1
    (warning,) = warnings(caplog)
    assert lock.name in warning


def test_without_the_in_use_lock_nothing_is_written(path, monkeypatch):
    refuse_to_open(monkeypatch, '.in-use.lock', errno.EMFILE)
    state, text = back_up(path)
    assert state == 'failed' and 'in-use lock' in text and not folder_of(path).exists()


# ---------- when ----------

def test_a_restart_loop_writes_one_file(path):
    assert [auto_backup.run_once(path, START_AGE) for _ in range(3)] == ['written', 'recent', 'recent']
    assert len(finished(folder_of(path))) == 1


@pytest.mark.parametrize('hours, state', ((5, 'recent'), (7, 'written')))
def test_the_age_at_a_start(path, hours, state):
    fake(folder_of(path), hours)
    assert back_up(path, START_AGE)[0] == state


@pytest.mark.parametrize('hours, recent', ((23, True), (25, False), (-1 / 60, True), (-1 / 6, False)))
def test_what_is_recent(tmp_path, hours, recent):
    fake(tmp_path / 'backup', hours)
    assert auto_backup._recent(tmp_path / 'backup', DAY, time.time()) is recent


def test_a_clock_that_was_set_back(path):
    folder = folder_of(path)
    for hours in (-9000, -9100):
        fake(folder, hours)
    before = set(finished(folder))
    assert back_up(path, START_AGE)[0] == 'written'
    (new,) = set(finished(folder)) - before
    assert back_up(path, START_AGE)[0] == 'recent'
    assert back_up(path)[0] == 'written'
    assert new in finished(folder) and not before & set(finished(folder))


# ---------- the child ----------

def test_a_killed_child(path, monkeypatch, caplog):
    folder = folder_of(path)
    old = contents(fake(folder, hours) for hours in (30, 50))
    real = auto_backup._command
    script(monkeypatch, KILLED)
    assert auto_backup.run_once(path, 0) == 'failed'
    (warning,) = warnings(caplog)
    assert 'stopped by the system' in warning
    assert contents(folder / name for name in old) == old and list(folder.glob('.brickwork-backup-*.part'))
    monkeypatch.setattr(auto_backup, '_command', real)
    assert auto_backup.run_once(path, 0) == 'written'
    assert len(finished(folder)) == 2 and sorted(p.name for p in folder.iterdir()) == finished(folder)


def test_a_hanging_child_is_stopped(path, tmp_path, monkeypatch, caplog):
    monkeypatch.setenv('INVENTED_MARK', str(tmp_path / 'mark'))
    monkeypatch.setattr(auto_backup, 'LIMIT', 2)
    script(monkeypatch, SLEEPER)
    began = time.monotonic()
    assert auto_backup.run_once(path, 0) == 'failed'
    assert time.monotonic() - began < 15 and 'took longer than 2 hours' in warnings(caplog)[0]
    assert gone(int((tmp_path / 'mark').read_text()))


def test_the_child_is_stopped_on_any_exception(path, tmp_path, monkeypatch):
    mark = tmp_path / 'mark'
    monkeypatch.setenv('INVENTED_MARK', str(mark))
    script(monkeypatch, SLEEPER)

    def communicate(self, *args, **kwargs):
        wait_for(mark.exists)
        raise Stop

    monkeypatch.setattr(subprocess.Popen, 'communicate', communicate)
    began = time.monotonic()
    with pytest.raises(Stop):
        auto_backup._child(path, path.parent / 'catalogue.db', 0)
    assert time.monotonic() - began < 15 and gone(int(mark.read_text()))


def test_the_child_ends_with_its_parent(path, tmp_path):
    mark = tmp_path / 'mark'
    parent = subprocess.Popen([sys.executable, '-c', PARENT, str(path), HANG], cwd=ROOT, env=dict(os.environ, INVENTED_MARK=str(mark)),
                              stdout=subprocess.DEVNULL)
    try:
        wait_for(mark.exists)
        assert not lock_free(path)
        parent.kill()
        parent.wait(timeout=10)
        wait_for(lambda: lock_free(path), 10)
    finally:
        parent.kill()
        parent.wait(timeout=10)
        if mark.exists() and not lock_free(path):
            os.kill(int(mark.read_text()), signal.SIGKILL)


def test_the_child_is_nice_and_goes_first_when_memory_runs_out(path, monkeypatch):
    script(monkeypatch, '''
import os, sys
from pathlib import Path
from brickwork.core import auto_backup
def back_up(*args):
    score = Path('/proc/self/oom_score_adj').read_text().strip() if sys.platform == 'linux' else '1000'
    return 'recent', f'{os.nice(0)} {score}'
auto_backup.back_up = back_up
auto_backup.main()
''')
    state, text = auto_backup._child(path, path.parent / 'catalogue.db', 0)
    nice, score = text.split()
    assert state == 'recent' and int(nice) >= min(os.nice(0) + 10, 19) and score == '1000'


@pytest.mark.parametrize('code, wanted', (
    ("from brickwork.core import auto_backup\ndef broken(*args):\n    raise RuntimeError('invented\\nerror')\n"
     'auto_backup.back_up = broken\nauto_backup.main()', 'RuntimeError: invented error'),
    ("import sys\nprint('first', file=sys.stderr)\nsys.exit('x' * 400)", 'x' * 300)), ids=('exception', 'no answer'))
def test_what_a_broken_child_says(path, monkeypatch, code, wanted):
    script(monkeypatch, code)
    assert auto_backup._child(path, path.parent / 'catalogue.db', 0) == ('failed', wanted)


# ---------- the in-use lock ----------

def in_use(path):
    try:
        with use_lock.alone(path):
            return False
    except use_lock.InUse:
        return True


@pytest.mark.parametrize('code', (HANG, SLEEPER), ids=('its own lock', 'the lock of the app'))
def test_the_child_holds_the_in_use_lock(path, tmp_path, monkeypatch, code):
    mark = tmp_path / 'mark'
    monkeypatch.setenv('INVENTED_MARK', str(mark))
    script(monkeypatch, code)
    if code is SLEEPER:                                             # it takes none itself: it can only have the one of the app
        assert use_lock.hold(path)
    thread = threading.Thread(target=auto_backup.run_once, args=(path, 0))
    thread.start()
    try:
        wait_for(mark.exists)
        use_lock.release()
        assert in_use(path)
    finally:
        if mark.exists():
            os.kill(int(mark.read_text()), signal.SIGKILL)
        thread.join(60)
    assert not in_use(path)


def test_no_backup_beside_a_stopped_move(path):
    journal(path)
    state, text = back_up(path)
    assert state == 'failed' and 'stopped half way' in text and not folder_of(path).exists()


# ---------- the loop ----------

def run_loop(path, turns):
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        if len(waits) == turns:
            raise Stop

    with pytest.raises(Stop):
        auto_backup.loop(path, sleep)
    return waits


def test_the_loop_waits(path, monkeypatch):
    answers = ['failed', 'written', 'busy', 'recent', RuntimeError('invented'), 'written']
    ages = []

    def once(path, age):
        ages.append(age)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(auto_backup, 'run_once', once)
    assert run_loop(path, 6) == [DAY, HOUR, HOUR, HOUR, DAY, HOUR]
    assert ages == [START_AGE] + [DAY] * 5


def recorded(monkeypatch):
    calls = []

    def child(path, catalogue, age):
        calls.append(age)
        return 'recent', 'invented'

    monkeypatch.setattr(auto_backup, '_child', child)
    return calls


def test_no_child_without_a_database(tmp_path, monkeypatch):
    calls = recorded(monkeypatch)
    assert run_loop(tmp_path / 'brickwork.db', 2) == [HOUR, HOUR]
    assert calls == []


@pytest.mark.parametrize('hours, later', ((1, []), (23, []), (25, [DAY])))
def test_the_loop_starts_a_child_when_a_day_has_passed(path, monkeypatch, hours, later):
    calls = recorded(monkeypatch)
    fake(folder_of(path), hours)
    run_loop(path, 2)
    assert calls == [START_AGE] + later


# ---------- the environment ----------

def test_the_environment_of_the_child(path, tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    secret, key = Fernet.generate_key().decode(), 'invented-source-key-0001'
    monkeypatch.setenv('BW_SECRET_KEY', secret)
    monkeypatch.setenv('BW_REBRICKABLE_API_KEY', key)
    monkeypatch.setenv('BW_MEDIA_PATH', 'media')
    monkeypatch.chdir(tmp_path)
    script(monkeypatch, '''
import os
from brickwork.core import auto_backup
auto_backup.back_up = lambda *args: ('recent', os.environ['BW_SECRET_KEY'])
auto_backup.main()
''')
    real, calls = subprocess.Popen, []

    def popen(command, **options):
        calls.append((command, options))
        return real(command, **options)

    monkeypatch.setattr(auto_backup.subprocess, 'Popen', popen)
    assert auto_backup._child(path, path.parent / 'catalogue.db', 0) == ('recent', secret)
    ((command, options),) = calls
    assert not [part for part in command if secret in part or key in part]
    assert options['env'] == dict(os.environ, BW_DB_PATH=str(path), BW_MEDIA_PATH=str(tmp_path.resolve() / 'media'))


def test_the_real_command_has_no_key(path):
    command = auto_backup._command(path, path.parent / 'catalogue.db', DAY, 7)
    assert command == [sys.executable, '-m', 'brickwork.core.auto_backup', str(path), str(path.parent / 'catalogue.db'), str(DAY), '7']
