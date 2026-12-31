"""#2042: every heavy step of a catalogue job runs in its own process.

A real child is made slow or made to fail by replacing the command `build_child` starts with `python -c` code that patches a function on
`cli` and then runs the child's own `main`. Invented data only, no network; no process outlives its test."""
from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

from brickwork.api import transport
from brickwork.core import drainer
from brickwork.core.connect import connect
from brickwork.core.errors import BUSY
from brickwork.store4 import build_child, cli, swap
from brickwork.store4.cli import Paths
from brickwork.store4.errors import BuildBusy, BuildOverLimit, CatalogueError, GENERIC, public_text
from brickwork.web import catalogue_jobs
from brickwork.web.safe_errors import public
from tests.app4 import app4, client, pair  # noqa: F401  (the fixtures)

ROOT = Path(__file__).resolve().parents[1]
HOOK = '''
import errno, os, signal, sqlite3, sys, time
from brickwork.store4 import build_child, cli
from brickwork.store4.errors import CatalogueError
{patch}
build_child.main()
'''
SLOW_BUILD = '''
def slow(source, target, **_):
    open(str(target) + '.new', 'w').write('half')
    open(str(target) + '.slow.part', 'w').write(str(os.getpid()))
    os.replace(str(target) + '.slow.part', str(target) + '.slow')
    time.sleep(60)
cli.build = slow
'''
SLOW_RECONCILE = '''
def slow(paths, operation_key=None):
    db = sqlite3.connect(paths.collection)
    db.execute('BEGIN IMMEDIATE')
    db.execute("INSERT OR REPLACE INTO setting(key, value) VALUES('slow', '1')")
    open(str(paths.catalogue) + '.slow.part', 'w').write(str(os.getpid()))
    os.replace(str(paths.catalogue) + '.slow.part', str(paths.catalogue) + '.slow')
    time.sleep(60)
cli.activate_and_reconcile = slow
'''
SERVER = '''
import gevent.monkey
gevent.monkey.patch_all()
import sys
from pathlib import Path
from flask import Flask
from gevent.pywsgi import WSGIServer
from brickwork.app import setup_app
from brickwork.store4 import build_child
from brickwork.store4.cli import Paths
from brickwork.web import catalogue_jobs
from tests.web_fixtures import ROOT
data, kind, hook, dump = sys.argv[1:5]
build_child._command = lambda: [sys.executable, '-c', hook]
catalogue_jobs.FETCH = lambda url: ((Path(dump) / url.rsplit('/', 1)[1]).read_bytes(), 'x')
app = Flask('child-tests', template_folder=str(ROOT / 'templates'), static_folder=str(ROOT / 'static'))
setup_app(app)
app.config.update(SECRET_KEY='synthetic-session')


def write():
    """A write as a form makes it, through the app's `connect`; its failure goes to the app's page handler."""
    from contextlib import closing
    from brickwork.core.connect import connect
    with closing(connect(Paths(data).collection)) as db:
        db.execute("INSERT OR REPLACE INTO setting(key, value) VALUES('typed', '1')")
        db.commit()
    return 'saved'


app.add_url_rule('/test-write', 'test_write', write)
server = WSGIServer(('127.0.0.1', 0), app, log=None)
server.start()
catalogue_jobs.start(Paths(data), kind)
print('PORT', server.server_port, flush=True)
server.serve_forever()
'''
APP = '''
import sys
from brickwork.store4 import build_child
from brickwork.store4.cli import Paths
from brickwork.web import catalogue_jobs
build_child._command = lambda: [sys.executable, '-c', sys.argv[2]]
catalogue_jobs.start(Paths(sys.argv[1]), 'rebuild', background=False)
'''


@pytest.fixture
def paths(pair):
    """The fixture pair with its dump as a complete download."""
    paths = Paths(pair.parent)
    folder = paths.downloads / '2026-12-01'
    folder.mkdir(parents=True)
    entries = []
    for source in sorted((pair.parent / 'cat' / 'dump').glob('*.csv.gz')):
        body = source.read_bytes()
        (folder / source.name).write_bytes(body)
        entries.append(dict(name=source.name, bytes=len(body), sha256=hashlib.sha256(body).hexdigest()))
    cli.write_manifest(folder, entries, '2026-12-01')
    return paths


@pytest.fixture
def children(monkeypatch):
    """Every process started during the test; whatever still runs at its end is killed."""
    started = []

    class Recorded(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            started.append(self)

    monkeypatch.setattr(subprocess, 'Popen', Recorded)
    yield started
    for proc in started:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    for thread in threading.enumerate():
        if thread.name == 'catalogue-job':
            thread.join(timeout=20)


def hook(monkeypatch, patch):
    monkeypatch.setattr(build_child, '_command', lambda: [sys.executable, '-c', HOOK.format(patch=patch)])


def wait_for(found, seconds=30):
    deadline = time.monotonic() + seconds
    while not found():
        assert time.monotonic() < deadline, 'it did not happen in time'
        time.sleep(0.05)


def gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def ended(children):
    return bool(children) and all(p.returncode is not None for p in children)


def assert_untouched(paths, before):
    assert paths.catalogue.read_bytes() == before
    assert not swap.new_path(paths.catalogue).exists() and not swap.marker_path(paths.catalogue).exists()


# 1: the app answers while a step runs

@pytest.mark.parametrize('kind, patch', [('redownload', SLOW_BUILD), ('reconcile', SLOW_RECONCILE)])
def test_the_app_answers_while_a_step_runs_in_a_real_gevent_server(paths, tmp_path, kind, patch):
    slow = Path(str(paths.catalogue) + '.slow')
    env = dict(os.environ, BW_EMBEDDED_WORKER='0', BW_DB_PATH=str(paths.collection), BW_AUTHENTICATION_PASSWORD='', BW_ALLOW_NO_LOGIN='1')
    with open(tmp_path / 'server.log', 'wb') as log:
        server = subprocess.Popen([sys.executable, '-c', SERVER, str(paths.data), kind, HOOK.format(patch=patch), str(tmp_path / 'cat' / 'dump')],
                                  cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=log, text=True)
    child = None
    try:
        line = server.stdout.readline()
        while line and not line.startswith('PORT '):
            line = server.stdout.readline()
        assert line, (tmp_path / 'server.log').read_text()[-3000:]
        base = f'http://127.0.0.1:{int(line.split()[1])}'

        def get(address, limit):
            with urllib.request.urlopen(base + address, timeout=limit) as response:
                return response.status

        wait_for(slow.exists)
        child = int(slow.read_text())
        for _ in range(5):
            started = time.monotonic()
            assert get('/api/v1/health', 1) == 200
            assert time.monotonic() - started < 1
            time.sleep(0.2)
        assert get('/collection/sets', 10) == 200
        if kind == 'reconcile':                                    # the child holds the write lock: a write is refused soon, not waited out
            started = time.monotonic()
            with pytest.raises(urllib.error.HTTPError) as refused:
                get('/test-write', 5)
            assert time.monotonic() - started < 2
            assert refused.value.code == 503 and BUSY in refused.value.read().decode()
            assert get('/api/v1/health', 1) == 200
        assert not gone(child)
        assert catalogue_jobs.read(paths)['state'] == 'running'
    finally:
        server.kill()
        server.wait()
        server.stdout.close()
        if child:
            try:
                wait_for(lambda: gone(child), 10)
            finally:
                if not gone(child):
                    os.kill(child, signal.SIGKILL)


# 2: a killed child

KILL = '''
def die(source, target, **_):
    open(str(target) + '.new', 'w').write('half')
    open(str(target) + '.new-journal', 'w').write('half')
    os.kill(os.getpid(), signal.SIGKILL)
cli.build = die
'''


@pytest.mark.parametrize('kind', ['rebuild', 'redownload'])
def test_a_killed_child_fails_the_job_and_keeps_the_old_catalogue(paths, client, children, monkeypatch, tmp_path, kind):
    monkeypatch.setattr(catalogue_jobs, 'FETCH', lambda url: ((tmp_path / 'cat' / 'dump' / url.rsplit('/', 1)[1]).read_bytes(), 'x'))
    before = paths.catalogue.read_bytes()
    hook(monkeypatch, KILL)
    state = catalogue_jobs.start(paths, kind, background=False)
    assert state['state'] == 'failed'
    assert 'stopped by the system' in state['error'] and 'is kept' in state['error']
    assert_untouched(paths, before)
    assert not swap.new_path(paths.catalogue).with_name('catalogue.db.new-journal').exists()
    assert not list(paths.data.glob('catalogue.db.damaged-*'))
    assert ended(children)
    assert client.get('/api/v1/health').status_code == 200


# 3: one build at a time

def test_a_second_build_is_refused_while_one_runs(paths, children, monkeypatch):
    hook(monkeypatch, SLOW_BUILD)
    slow = Path(str(paths.catalogue) + '.slow')
    catalogue_jobs.start(paths, 'rebuild')
    wait_for(slow.exists)
    with pytest.raises(BuildBusy):
        cli.do_rebuild(paths)
    with pytest.raises(catalogue_jobs.Busy):
        catalogue_jobs.start(paths, 'rebuild')
    assert len(children) == 1
    children[0].kill()
    wait_for(lambda: catalogue_jobs.read(paths)['state'] == 'failed')
    assert ended(children) and paths.catalogue.exists()


# 4: the time limit

def test_a_child_over_its_limit_is_stopped_and_the_text_names_the_limit(paths, children, monkeypatch):
    before = paths.catalogue.read_bytes()
    monkeypatch.setitem(build_child.LIMITS, 'build', 3)
    hook(monkeypatch, SLOW_BUILD)
    state = catalogue_jobs.start(paths, 'rebuild', background=False)
    assert state['state'] == 'failed' and 'took longer than 3 seconds' in state['error'] and 'is kept' in state['error']
    assert_untouched(paths, before)
    assert ended(children) and gone(children[0].pid)


def test_reconciling_is_true_only_while_a_reconcile_child_runs(paths, children, monkeypatch):
    monkeypatch.setitem(build_child.LIMITS, 'reconcile', 3)
    hook(monkeypatch, SLOW_RECONCILE)
    seen = []

    def run():
        try:
            build_child.run('reconcile', dict(data=paths.data, collection=paths.collection, catalogue=paths.catalogue, operation_key=None))
        except BuildOverLimit as exc:
            seen.append(public_text(exc))

    assert not build_child.reconciling()
    thread = threading.Thread(target=run)
    thread.start()
    wait_for(Path(str(paths.catalogue) + '.slow').exists)
    assert build_child.reconciling()
    thread.join(timeout=20)
    assert not build_child.reconciling() and ended(children)
    assert seen and 'The reconcile changed nothing' in seen[0]


# 5: a killed app

@pytest.mark.parametrize('after', ['recover', 'start'])
def test_a_killed_app_takes_its_child_along_and_the_old_catalogue_comes_back(paths, request, after):
    before = paths.catalogue.read_bytes()
    slow = Path(str(paths.catalogue) + '.slow')
    app = subprocess.Popen([sys.executable, '-c', APP, str(paths.data), HOOK.format(patch=SLOW_BUILD)], cwd=ROOT)
    child = None
    try:
        wait_for(slow.exists)
        child = int(slow.read_text())
        assert not paths.catalogue.exists() and swap.marker_path(paths.catalogue).exists()
        app.send_signal(signal.SIGKILL)
        app.wait()
        wait_for(lambda: gone(child), 10)
        with swap.build_lock(paths.catalogue):
            pass
        if after == 'recover':
            swap.recover(paths.catalogue)
        else:
            request.getfixturevalue('app4')
        assert_untouched(paths, before)
    finally:
        if app.poll() is None:
            app.kill()
            app.wait()
        if child and not gone(child):
            os.kill(child, signal.SIGKILL)


# 6: disk full, and errors that come back

@pytest.mark.parametrize('failure', ['OSError(errno.ENOSPC, "No space left on device", str(target))',
                                     'sqlite3.OperationalError("database or disk is full")'])
def test_a_full_disk_in_the_child_keeps_the_old_catalogue_and_shows_no_path(paths, children, monkeypatch, failure):
    before = paths.catalogue.read_bytes()
    hook(monkeypatch, f'def full(source, target, **_):\n    raise {failure}\ncli.build = full')
    state = catalogue_jobs.start(paths, 'rebuild', background=False)
    assert state['state'] == 'failed' and state['error'] == GENERIC
    assert_untouched(paths, before)
    assert ended(children)


@pytest.mark.parametrize('cause, shown', [('None', 'the words of the refusal'), ('sqlite3.DatabaseError("raw")', GENERIC)])
def test_a_store4_error_comes_back_as_its_class_and_hides_database_words(paths, children, monkeypatch, cause, shown):
    hook(monkeypatch, f'def refuse(*_, **__):\n    raise CatalogueError("the words of the refusal") from {cause}\ncli.build = refuse')
    with pytest.raises(CatalogueError) as caught:
        build_child.run('build', dict(source=None, target=paths.catalogue, app_version='test'))
    assert str(caught.value) == 'the words of the refusal' and public_text(caught.value) == shown
    assert ended(children)


# 7: recover

def test_recover_keeps_a_published_catalogue_and_removes_the_marker(tmp_path):
    target, aside = tmp_path / 'catalogue.db', tmp_path / 'catalogue.db.damaged-1'
    target.write_text('new')
    aside.write_text('old')
    swap.mark_rebuilding(target, aside)
    swap.recover(target)
    assert target.read_text() == 'new' and aside.read_text() == 'old' and not swap.marker_path(target).exists()


@pytest.mark.parametrize('marker', ['not json', '[]', '{"aside": "../catalogue.db.damaged-1"}', '{"aside": "brickwork.db"}',
                                    '{"aside": "/tmp/catalogue.db.damaged-1"}'])
def test_recover_changes_no_catalogue_for_a_marker_it_cannot_accept(tmp_path, marker):
    folder = tmp_path / 'data'
    folder.mkdir()
    target = folder / 'catalogue.db'
    others = [tmp_path / 'catalogue.db.damaged-1', folder / 'brickwork.db', folder / 'catalogue.db.damaged-1']
    for other in others:
        other.write_text('kept')
    swap.marker_path(target).write_text(marker)
    swap.recover(target)
    assert not target.exists() and not swap.marker_path(target).exists() and all(o.read_text() == 'kept' for o in others)


def test_recover_leaves_a_moved_aside_file_without_a_marker(tmp_path):
    target, aside = tmp_path / 'catalogue.db', tmp_path / 'catalogue.db.damaged-1'
    aside.write_text('old')
    swap.new_path(target).write_text('half')
    swap.recover(target)
    assert aside.read_text() == 'old' and not target.exists() and not swap.new_path(target).exists()


def test_recover_with_nothing_to_do_creates_no_file(tmp_path):
    swap.recover(tmp_path / 'catalogue.db')
    assert list(tmp_path.iterdir()) == []


# 8: the Linux marks

def test_the_oom_mark_is_set_on_linux_and_quiet_elsewhere():
    code = ('import sys\nfrom brickwork.store4 import build_child\nbuild_child.prefer_for_oom()\n'
            'print(open(build_child.OOM_SCORE).read().strip() if sys.platform.startswith("linux") else "quiet")')
    done = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, check=True, timeout=60)
    assert done.stdout.strip() == ('1000' if sys.platform.startswith('linux') else 'quiet') and done.stderr == ''


# 9: the request and the answer

def test_the_request_is_not_on_the_command_line(paths, children):
    out = build_child.run('reconcile', dict(data=paths.data, collection=paths.collection, catalogue=paths.catalogue, operation_key=None))
    assert 'summary' in out and ended(children)
    assert children[0].args == [sys.executable, '-m', 'brickwork.store4.build_child']


def test_a_stray_print_in_the_child_does_not_spoil_the_result(paths, children, monkeypatch):
    hook(monkeypatch, 'real = cli.activate_and_reconcile\ndef noisy(*a, **k):\n    print("stray", flush=True)\n'
                      '    os.write(1, b"stray too")\n    return real(*a, **k)\ncli.activate_and_reconcile = noisy')
    state = catalogue_jobs.start(paths, 'reconcile', background=False)
    assert state['state'] == 'done', state['error']
    assert 'changes' in state['result']['reconcile'] and ended(children)


# 10: the command line

def test_a_command_line_rebuild_runs_in_its_own_process(paths, children):
    before = paths.catalogue.read_bytes()
    out = io.StringIO()
    assert cli.main(['--data', str(paths.data), '--json', 'catalogue', 'rebuild'], out=out) == 0, out.getvalue()
    result = json.loads(out.getvalue())
    assert Path(result['moved_aside']).read_bytes() == before and paths.catalogue.exists()
    assert not swap.marker_path(paths.catalogue).exists() and children == []


# 11: the app beside a running reconcile

def test_connect_waits_only_briefly_while_reconciling(paths, monkeypatch):
    def wait():
        with closing(connect(paths.collection)) as db:
            return db.execute('PRAGMA busy_timeout').fetchone()[0]

    assert wait() != 500
    monkeypatch.setattr(build_child, 'reconciling', lambda: True)
    assert wait() == 500


@pytest.mark.parametrize('message, busy', [('database is locked', True), ('no such table: secret', False)])
def test_a_busy_database_is_named_in_every_answer(app4, request, message, busy):
    error = sqlite3.OperationalError(message)

    def fail():
        raise error

    app4.add_url_rule('/test-fail', 'test_fail', fail)            # before the first request
    app4.config['PROPAGATE_EXCEPTIONS'] = False
    assert public(error, 'Fallback') == (BUSY if busy else 'Fallback')
    with app4.test_request_context('/api/v2/anything'):
        answer = transport.problem(error)
    assert answer.status_code == 503 and answer.get_json()['code'] == 'db_unavailable'
    assert answer.get_json()['detail'] == (BUSY if busy else 'Database unavailable')
    page = request.getfixturevalue('client').get('/test-fail')
    assert page.status_code == (503 if busy else 500)
    assert (BUSY in page.get_data(as_text=True)) is busy


@pytest.fixture
def passes(monkeypatch):
    """The drainer's passes, faked: each takes the next error of `errors`, if any. Nothing is queued after a pass that worked."""
    class Passes:
        errors = []
        count = 0

        def __call__(self, path, *, prepare=True):
            self.count += 1
            if self.errors:
                raise self.errors.pop(0)

    fake = Passes()
    monkeypatch.setattr(drainer, 'drain_once', fake)
    monkeypatch.setattr(drainer, 'poll_delay', lambda db: None)
    monkeypatch.setattr(drainer.part_search, 'wait', lambda path: None)
    return fake


def test_the_drainer_waits_out_a_reconcile_and_a_busy_database(paths, passes, monkeypatch):
    running, waits = [True, True], []
    monkeypatch.setattr(build_child, 'reconciling', lambda: bool(running) and running.pop())
    passes.errors = [sqlite3.OperationalError('database is locked')]
    drainer.loop(paths.collection, waits.append, prepare=False)
    assert waits == [1, 1, 1] and passes.count == 2


@pytest.mark.parametrize('reconciling', [True, False])
def test_the_drainer_stops_while_it_waits(paths, passes, monkeypatch, reconciling):
    stop = threading.Event()
    monkeypatch.setattr(build_child, 'reconciling', lambda: reconciling)
    passes.errors = [sqlite3.OperationalError('database is locked')]
    drainer.loop(paths.collection, lambda _: stop.set(), stop=stop, prepare=False)
    assert passes.count == (0 if reconciling else 1)


def test_the_drainer_ends_on_another_error_and_after_its_busy_tries(paths, passes):
    passes.errors = [sqlite3.OperationalError('no such table: job')]
    with pytest.raises(sqlite3.OperationalError, match='no such table'):
        drainer.loop(paths.collection, lambda _: None, prepare=False)
    passes.errors = [sqlite3.OperationalError('database is locked') for _ in range(3)]
    with pytest.raises(sqlite3.OperationalError, match='locked'):
        drainer.loop(paths.collection, lambda _: None, prepare=False, busy_tries=2)
    assert passes.count == 4
