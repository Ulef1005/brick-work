"""Opening a file of the mounted instruction folder (#1458): nothing leads outside it and nothing stays open."""
import errno
import os
import signal
import socket
import types
from pathlib import Path

import pytest

from brickwork.core import instruction_folder
from brickwork.core.instruction_folder import FolderError, open_file

pytestmark = pytest.mark.skipif(not hasattr(os, 'O_NOFOLLOW'), reason='needs POSIX open flags')


@pytest.fixture(autouse=True)
def spy(monkeypatch):
    """Give the module its own `os`, to see every open and close; checked after every test."""
    state = types.SimpleNamespace(calls=[], open=set(), before=lambda name: None)
    proxy = types.SimpleNamespace(**vars(os))

    def spy_open(name, flags, *args, **kwargs):
        state.before(name)
        state.calls.append((name, flags, kwargs.get('dir_fd')))
        descriptor = os.open(name, flags, *args, **kwargs)
        state.open.add(descriptor)
        return descriptor

    def spy_close(descriptor):
        os.close(descriptor)
        state.open.remove(descriptor)

    proxy.open, proxy.close = spy_open, spy_close
    monkeypatch.setattr(instruction_folder, 'os', proxy)
    yield state
    assert state.open == set()
    writing = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
    assert all(not flags & writing for _, flags, _ in state.calls)
    assert all(flags & os.O_NOFOLLOW for _, flags, parent in state.calls if parent is not None)
    assert all(flags & os.O_CLOEXEC for _, flags, _ in state.calls)


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / 'root'
    (folder / 'sub' / 'deep').mkdir(parents=True)
    (folder / 'top.pdf').write_bytes(b'top')
    (folder / 'sub' / 'deep' / 'nested.pdf').write_bytes(b'nested')
    (tmp_path / 'outside').mkdir()
    (tmp_path / 'outside' / 'x.pdf').write_bytes(b'outside')
    return folder


def read(descriptor):
    try:
        return os.read(descriptor, 100)
    finally:
        instruction_folder.os.close(descriptor)


def refused(reason, path, folder):
    with pytest.raises(FolderError) as caught:
        open_file(path, folder)
    assert caught.value.reason == reason
    assert str(folder) not in str(caught.value)
    return caught.value


@pytest.mark.parametrize('path, content', [('top.pdf', b'top'), ('sub/deep/nested.pdf', b'nested')])
def test_reads_a_file(root, path, content):
    assert read(open_file(path, root)) == content


def test_below_the_folder_every_open_is_from_the_parent(root, spy):
    read(open_file('sub/deep/nested.pdf', root))
    assert [name for name, _, _ in spy.calls] == [root, 'sub', 'deep', 'nested.pdf']
    assert spy.calls[0][2] is None
    assert all(parent is not None and flags & os.O_NOFOLLOW for _, flags, parent in spy.calls[1:])


def test_the_environment_is_read_when_used(root, monkeypatch):
    monkeypatch.setenv('BW_INSTRUCTION_FOLDER', f'  {root}  ')
    assert instruction_folder.instruction_folder() == root
    assert read(open_file('top.pdf')) == b'top'


@pytest.mark.parametrize('value', [None, '', '   '])
def test_blank_means_the_default(monkeypatch, value):
    if value is None:
        monkeypatch.delenv('BW_INSTRUCTION_FOLDER', raising=False)
    else:
        monkeypatch.setenv('BW_INSTRUCTION_FOLDER', value)
    assert instruction_folder.instruction_folder() == Path('/app/instructions')


def test_the_home_folder_is_expanded(monkeypatch, tmp_path):
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('BW_INSTRUCTION_FOLDER', '~/pdfs')
    assert instruction_folder.instruction_folder() == tmp_path / 'pdfs'


def test_unknown_home_user_is_no_folder(monkeypatch, spy):
    monkeypatch.setenv('BW_INSTRUCTION_FOLDER', '~nosuchuser/x')
    with pytest.raises(FolderError) as caught:
        instruction_folder.instruction_folder()
    assert caught.value.reason == 'no_folder'
    assert '~nosuchuser' not in str(caught.value)
    assert isinstance(caught.value.__cause__, RuntimeError)
    with pytest.raises(FolderError) as opened:
        open_file('x.pdf')
    assert opened.value.reason == 'no_folder'
    assert '~nosuchuser' not in str(opened.value)
    assert isinstance(opened.value.__cause__, RuntimeError)
    assert spy.calls == []


def test_the_mounted_folder_may_be_a_link(root, tmp_path):
    (tmp_path / 'mount').symlink_to(root)
    assert read(open_file('top.pdf', tmp_path / 'mount')) == b'top'


@pytest.mark.parametrize('path', ['', '/etc/hosts', '..', '../x.pdf', 'a/../x.pdf', 'a//x.pdf', './x.pdf', 'a/', 'a\0.pdf'])
def test_bad_path_before_anything_is_opened(root, spy, path):
    refused('bad_path', path, root)
    assert spy.calls == []


def test_a_name_that_cannot_be_encoded_is_a_bad_path(root):
    refused('bad_path', 'sub/\ud800.pdf', root)


@pytest.mark.parametrize('path', ['gone.pdf', 'gone/x.pdf', 'sub/deep/gone.pdf'])
def test_missing(root, path):
    assert refused('missing', path, root).errno == errno.ENOENT


def test_no_folder(tmp_path):
    error = refused('no_folder', 'x.pdf', tmp_path / 'gone')
    assert error.errno == errno.ENOENT
    assert isinstance(error.__cause__, FileNotFoundError)


@pytest.mark.parametrize('link, target, path', [
    ('in.pdf', 'root/top.pdf', 'in.pdf'),
    ('out.pdf', 'outside/x.pdf', 'out.pdf'),
    ('away', 'outside', 'away/x.pdf'),
    ('dangling.pdf', 'nowhere', 'dangling.pdf'),
])
def test_links_are_refused(root, tmp_path, link, target, path):
    (root / link).symlink_to(tmp_path / target)
    refused('refused', path, root)


@pytest.mark.parametrize('path', ['sub', 'top.pdf/x.pdf'])
def test_a_folder_as_a_file_and_a_file_as_a_folder_are_refused(root, path):
    refused('refused', path, root)


def test_a_pipe_is_refused_without_hanging(root):
    os.mkfifo(root / 'pipe.pdf')

    def hang(*_):
        pytest.fail('opening a pipe hung')

    previous = signal.signal(signal.SIGALRM, hang)
    signal.alarm(5)
    try:
        refused('refused', 'pipe.pdf', root)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def test_a_socket_is_refused(root, monkeypatch):
    monkeypatch.chdir(root)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind('s.pdf')
        refused('refused', 's.pdf', root)


def test_a_folder_swapped_for_a_link_is_refused(root, tmp_path, spy):
    def swap(name):
        if name == 'sub':
            (root / 'sub').rename(tmp_path / 'moved')
            (root / 'sub').symlink_to(tmp_path / 'outside')

    spy.before = swap
    refused('refused', 'sub/x.pdf', root)
    assert (root / 'sub').is_symlink()


def test_a_replaced_file_still_reads_the_old_content(root, tmp_path):
    descriptor = open_file('top.pdf', root)
    (tmp_path / 'new.pdf').write_bytes(b'new')
    os.replace(tmp_path / 'new.pdf', root / 'top.pdf')
    assert read(descriptor) == b'top'


def test_a_failing_fstat_closes_everything(root):
    def fail(descriptor):
        raise OSError(errno.EIO, 'broken')

    instruction_folder.os.fstat = fail
    assert refused('unreadable', 'sub/deep/nested.pdf', root).errno == errno.EIO
