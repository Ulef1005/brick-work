"""The in-use lock of a database (#2044). Invented data."""
from contextlib import closing
import errno
import fcntl
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from brickwork.store4 import use_lock
from brickwork.store4.connect import connect

ROOT = Path(__file__).resolve().parents[1]
HOLDER = '''
import sys
from brickwork.store4 import use_lock
use_lock.hold(sys.argv[1])
print('held', flush=True)
sys.stdin.read()
'''
ALONE = '''
import sys
from brickwork.store4 import use_lock
with use_lock.alone(sys.argv[1]):
    print('held', flush=True)
    sys.stdin.read()
'''
PARENT = '''
import subprocess, sys
from brickwork.store4 import use_lock
use_lock.hold(sys.argv[1])
child = subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'], pass_fds=use_lock.descriptors(sys.argv[1]))
print('held', flush=True)
child.wait()
'''


def start(code, path):
    process = subprocess.Popen([sys.executable, '-c', code, str(path)], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert process.stdout.readline() == 'held\n'
    return process


def end(process):
    process.stdin.close()
    process.wait(timeout=30)
    process.stdout.close()


def journal(path):
    file = use_lock.journal_path(path)
    file.parent.mkdir(exist_ok=True)
    file.write_text('{}')
    return file


def no_locks(monkeypatch):
    def refuse(*_):
        raise OSError(errno.ENOTSUP, 'no locks here')
    monkeypatch.setattr(fcntl, 'flock', refuse)


@pytest.fixture
def path(tmp_path):
    return tmp_path / 'brickwork.db'


def test_hold_twice_is_one_lock(path):
    assert use_lock.hold(path) and use_lock.hold(path)
    assert len(use_lock.descriptors(path)) == 1
    with pytest.raises(use_lock.InUse), use_lock.alone(path):
        pass
    use_lock.release()
    assert use_lock.descriptors(path) == ()
    with use_lock.alone(path):
        pass
    assert path.with_name('brickwork.db.in-use.lock').is_file()


def test_alone_is_refused_while_another_process_holds(path):
    other = start(HOLDER, path)
    try:
        with pytest.raises(use_lock.InUse), use_lock.alone(path):
            pass
    finally:
        end(other)
    with use_lock.alone(path):
        pass


def test_hold_waits_for_an_exclusive_holder(path):
    other = start(ALONE, path)
    timer = threading.Timer(0.5, other.stdin.close)
    began = time.monotonic()
    timer.start()
    try:
        assert use_lock.hold(path)
        assert time.monotonic() - began >= 0.4
    finally:
        timer.join()
        end(other)


def test_without_file_locks(path, monkeypatch):
    no_locks(monkeypatch)
    assert use_lock.hold(path) is False
    assert use_lock.descriptors(path) == ()
    with pytest.raises(use_lock.NoLocks), use_lock.alone(path):
        pass


def test_a_folder_that_is_not_there(tmp_path):
    assert use_lock.hold(tmp_path / 'nowhere' / 'brickwork.db') is False


def test_a_lock_file_that_is_a_link(path, tmp_path):
    other = tmp_path / 'notes.txt'
    other.write_text('invented notes')
    path.with_name('brickwork.db.in-use.lock').symlink_to(other)
    assert use_lock.hold(path) is False
    with pytest.raises(use_lock.NoLocks), use_lock.alone(path):
        pass
    assert other.read_text() == 'invented notes'


@pytest.mark.parametrize('locks', (True, False), ids=('locks', 'no locks'))
def test_a_journal_stops_the_start(path, monkeypatch, locks):
    file = journal(path)
    with monkeypatch.context() as patch:
        if not locks:
            no_locks(patch)
        with pytest.raises(use_lock.TakeInPending, match='stopped half way'):
            use_lock.hold(path)
    assert use_lock.descriptors(path) == ()
    with use_lock.alone(path):                                  # the lock was given back
        pass
    file.unlink()
    assert use_lock.hold(path)


def test_connect_makes_no_empty_collection_while_a_journal_is_there(path):
    file = journal(path)
    with pytest.raises(use_lock.TakeInPending):
        connect(path, path.parent / 'none.db')
    assert not path.exists()
    file.unlink()
    with closing(connect(path, path.parent / 'none.db')):
        assert path.exists()


def test_a_child_with_the_descriptor_keeps_the_lock(path):
    parent = start(PARENT, path)
    try:
        parent.kill()
        parent.wait(timeout=30)
        with pytest.raises(use_lock.InUse), use_lock.alone(path):
            pass
    finally:
        end(parent)                                             # closes the pipe that the child reads
    for _ in range(300):
        try:
            with use_lock.alone(path):
                return
        except use_lock.InUse:
            time.sleep(0.1)
    pytest.fail('the lock was never given back')
