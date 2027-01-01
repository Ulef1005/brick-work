"""#2042: every heavy step of a catalogue job runs in its own process.

A real child is made slow or made to fail by replacing the command `build_child` starts with `python -c` code that patches a function on
`cli` and then runs the child's own `main`. Invented data only, no network; no process outlives its test."""
from contextlib import ExitStack, closing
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

import flask
import pytest

from brickwork.api import transport
from brickwork.core import drainer
from brickwork.core.connect import NoCatalogue, connect
from brickwork.core.errors import BUSY, is_busy
from brickwork.core.transaction import transaction
from brickwork.store4 import audit, build_child, cli, reconcile_job, swap, use_lock
from brickwork.store4 import reconciling as reconcile_state
from brickwork.store4.cli import Paths
from brickwork.store4.errors import BuildBusy, BuildOverLimit, CatalogueError, GENERIC, public_text
from brickwork.web import catalogue_jobs
from brickwork.web.safe_errors import public
from tests.app4 import app4, client, pair  # noqa: F401  (the fixtures)

ROOT = Path(__file__).resolve().parents[1]
# Seconds for a health answer and for the refused write: below SQLite's 5 s wait, which they must rule out, with room for a busy Mac.
ANSWER_LIMIT = 3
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
def slow(paths, operation_key=None, **_):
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
if kind != 'queued':                      # 'queued': the app queues the due reconcile itself and its embedded worker runs it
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

def make_reconcile_due(paths):
    with closing(connect(paths.collection)) as db:
        db.execute('UPDATE catalogue_build SET reconciled_at=NULL')
        db.commit()


def rows(paths, sql):
    with closing(sqlite3.connect(paths.collection)) as db:
        return db.execute(sql).fetchall()


@pytest.mark.parametrize('kind, patch', [('redownload', SLOW_BUILD), ('reconcile', SLOW_RECONCILE), ('queued', SLOW_RECONCILE)])
def test_the_app_answers_while_a_step_runs_in_a_real_gevent_server(paths, tmp_path, kind, patch):
    slow = Path(str(paths.catalogue) + '.slow')
    env = dict(os.environ, BW_EMBEDDED_WORKER='0', BW_DB_PATH=str(paths.collection), BW_AUTHENTICATION_PASSWORD='', BW_ALLOW_NO_LOGIN='1')
    if kind == 'queued':
        make_reconcile_due(paths)
        env.update(BW_EMBEDDED_WORKER='1', BW_OMR_FETCH='0')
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
            assert get('/api/v1/health', ANSWER_LIMIT) == 200
            assert time.monotonic() - started < ANSWER_LIMIT
            assert not gone(child)
            time.sleep(0.2)
        assert get('/collection/sets', 10) == 200
        assert not gone(child)
        if kind != 'redownload':                                   # the child holds the write lock: a write is refused soon, not waited out
            started = time.monotonic()
            with pytest.raises(urllib.error.HTTPError) as refused:
                get('/test-write', 10)
            assert time.monotonic() - started < ANSWER_LIMIT
            assert refused.value.code == 503 and BUSY in refused.value.read().decode()
            assert not gone(child)
            assert get('/api/v1/health', ANSWER_LIMIT) == 200
            assert not gone(child)
        if kind == 'queued':
            assert rows(paths, "SELECT state FROM job WHERE kind='reconcile'") == [('running',)]
        else:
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


@pytest.mark.parametrize('kind, patch', (('rebuild', SLOW_BUILD), ('reconcile', SLOW_RECONCILE)))
def test_the_child_keeps_the_database_in_use_when_the_app_lets_go(paths, children, monkeypatch, kind, patch):
    """A move file is taken in only when nobody uses the database (#2044), and a step's child does."""
    hook(monkeypatch, patch)
    assert use_lock.hold(paths.collection)
    try:
        catalogue_jobs.start(paths, kind)
        wait_for(Path(str(paths.catalogue) + '.slow').exists)
    finally:
        use_lock.release(paths.collection)
    with pytest.raises(use_lock.InUse), use_lock.alone(paths.collection):
        pass
    children[0].kill()
    wait_for(lambda: catalogue_jobs.read(paths)['state'] == 'failed')
    use_lock.release(paths.collection)
    with use_lock.alone(paths.collection):
        pass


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
    assert seen and 'It may have finished all the same' in seen[0]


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


def test_recover_keeps_a_marker_it_cannot_read_now(tmp_path, monkeypatch):
    target = tmp_path / 'catalogue.db'
    aside = tmp_path / f'catalogue.db{swap.ASIDE}1'
    aside.write_text('old')
    marker = swap.marker_path(target)
    swap.mark_rebuilding(target, aside)
    read_text = type(marker).read_text

    def refuse(path, *args, **kwargs):                        # not chmod: root may read every file
        if path == marker:
            raise PermissionError('synthetic')
        return read_text(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(type(marker), 'read_text', refuse)
        with pytest.raises(PermissionError):
            swap.recover(target)
    assert marker.exists() and aside.read_text() == 'old' and not target.exists()
    swap.recover(target)
    assert target.read_text() == 'old' and not marker.exists() and not aside.exists()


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
    code = '''
import sys
from brickwork.store4 import build_child
build_child.prefer_for_oom()
if not sys.platform.startswith('linux'):
    print('quiet')
    sys.exit()
with open(build_child.OOM_SCORE) as f:
    score = f.read().strip()
try:
    with open(build_child.OOM_SCORE, 'w') as f:
        f.write('1000')
except OSError:
    print('refused')
else:
    print(score)
'''
    done = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, check=True, timeout=60)
    accepted = ('1000', 'refused') if sys.platform.startswith('linux') else ('quiet',)        # Linux may refuse the write
    assert done.stdout.strip() in accepted and done.stderr == ''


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

def test_a_command_line_rebuild_builds_in_the_process_it_runs_in_without_a_child(paths, children):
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
    monkeypatch.setattr(reconcile_state, 'reconciling', lambda: True)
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

        def __call__(self, path, *, prepare=True, run=None):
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
    monkeypatch.setattr(reconcile_state, 'reconciling', lambda: bool(running) and running.pop())
    passes.errors = [sqlite3.OperationalError('database is locked')]
    drainer.loop(paths.collection, waits.append, prepare=False)
    assert waits == [1, 1, 1] and passes.count == 2


@pytest.mark.parametrize('reconciling', [True, False])
def test_the_drainer_stops_while_it_waits(paths, passes, monkeypatch, reconciling):
    stop = threading.Event()
    monkeypatch.setattr(reconcile_state, 'reconciling', lambda: reconciling)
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


# 12: the queued reconcile

def drain_due_reconcile(paths, monkeypatch):
    """Queue the due reconcile and drain it as the embedded drainer does; returns the last event id from before the drain."""
    monkeypatch.setitem(build_child.LIMITS, 'reconcile', 60)
    make_reconcile_due(paths)
    with closing(connect(paths.collection)) as db:
        assert reconcile_job.queue_if_due(db) is not None
    last = rows(paths, 'SELECT coalesce(max(id), 0) FROM event')[0][0]
    waits = []

    def sleep(_):
        waits.append(1)
        assert len(waits) < 100, 'the drainer does not come to an end'
        time.sleep(0.05)

    drainer.loop(paths.collection, sleep, prepare=False, run=build_child.run)
    return last


def test_the_drainer_runs_a_queued_reconcile_in_a_real_child(paths, children, monkeypatch):
    with closing(connect(paths.collection)) as db:                 # names the reconcile puts right, each with an event
        assert db.execute("UPDATE color SET name=name || ' (old)' WHERE origin='catalogue'").rowcount
        db.commit()
    last = drain_due_reconcile(paths, monkeypatch)
    assert rows(paths, "SELECT state, error FROM job WHERE kind='reconcile'") == [('done', None)]
    assert rows(paths, 'SELECT count(*) FROM catalogue_build WHERE reconciled_at IS NULL') == [(0,)]
    assert rows(paths, 'SELECT count(*) FROM job_owner') == [(0,)]
    assert {r[0] for r in rows(paths, f'SELECT via FROM event WHERE id>{last}')} == {'app'}
    assert len(children) == 1 and ended(children)


KILL_RECONCILE = '''
def die(*_, **__):
    os.kill(os.getpid(), signal.SIGKILL)
cli.activate_and_reconcile = die
'''


def test_a_killed_queued_reconcile_fails_its_job_and_says_it_may_have_finished(paths, children, monkeypatch):
    hook(monkeypatch, KILL_RECONCILE)
    drain_due_reconcile(paths, monkeypatch)
    [(state, error)] = rows(paths, "SELECT state, error FROM job WHERE kind='reconcile'")
    assert state == 'failed' and 'stopped by the system' in error and 'may have finished' in error
    assert ended(children)


def test_only_the_embedded_drainer_hands_the_child_runner_on(paths, monkeypatch):
    seen = []
    monkeypatch.setenv('BW_EMBEDDED_WORKER', '1')
    monkeypatch.setattr(drainer, 'loop', lambda path, sleep, run=None, **_: seen.append(run))
    monkeypatch.setattr(drainer, 'queue_startup_work', lambda path: None)
    monkeypatch.setattr(drainer, 'poll_delay', lambda db: None)
    monkeypatch.setattr(drainer.part_search, 'due', lambda path: False)
    monkeypatch.setattr(drainer.part_prepare, 'due', lambda path: False)
    monkeypatch.setattr(drainer.source_ops, 'register_handlers', lambda: None)
    assert drainer.start(flask.Flask(__name__), paths.collection, fallback=lambda run: run())
    drainer.worker(path=paths.collection)
    assert seen == [build_child.run, None]


# 13: what is said after a child that did not answer

PUBLISH_THEN = '''
real = cli.build
def published(*a, **k):
    real(*a, **k)
    {end}
cli.build = published
'''
DIE = 'os.kill(os.getpid(), signal.SIGKILL)'


@pytest.mark.parametrize('kind, end, limit', [('rebuild', DIE, None), ('redownload', DIE, None), ('rebuild', 'time.sleep(60)', 15)])
def test_a_child_that_ends_after_publishing_says_the_new_catalogue_is_in_place(paths, children, monkeypatch, tmp_path, kind, end, limit):
    monkeypatch.setattr(catalogue_jobs, 'FETCH', lambda url: ((tmp_path / 'cat' / 'dump' / url.rsplit('/', 1)[1]).read_bytes(), 'x'))
    if limit:
        monkeypatch.setitem(build_child.LIMITS, 'build', limit)
    before = paths.catalogue.read_bytes()
    hook(monkeypatch, PUBLISH_THEN.format(end=end))
    state = catalogue_jobs.start(paths, kind, background=False)
    assert state['state'] == 'failed'
    assert 'The new catalogue is in place' in state['error'] and 'Run Reconcile now.' in state['error']
    assert 'is kept' not in state['error'] and 'Try again' not in state['error']
    assert paths.catalogue.read_bytes() != before and not swap.marker_path(paths.catalogue).exists()
    assert ended(children)


def test_a_killed_reconcile_job_says_it_may_have_finished(paths, children, monkeypatch):
    hook(monkeypatch, KILL_RECONCILE)
    state = catalogue_jobs.start(paths, 'reconcile', background=False)
    assert state['state'] == 'failed' and 'may have finished' in state['error'] and 'safe to repeat' in state['error']
    assert ended(children)


def command(monkeypatch, code):
    """A child that is `code` alone, without any Brick Work import."""
    monkeypatch.setattr(build_child, '_command', lambda: [sys.executable, '-c', code])


def test_a_child_that_exits_without_a_reply_was_not_stopped_by_the_system(paths, children, monkeypatch):
    before = paths.catalogue.read_bytes()
    command(monkeypatch, 'import sys\nsys.stdin.buffer.read()\nsys.exit(3)')
    state = catalogue_jobs.start(paths, 'rebuild', background=False)
    assert state['state'] == 'failed' and 'ended without a result' in state['error'] and 'is kept' in state['error']
    assert 'stopped by the system' not in state['error']
    assert_untouched(paths, before)
    assert ended(children)


# 14: the envelope, written by hand

ENVELOPE = '''
import json, os, sys
message = json.loads(sys.stdin.buffer.read())
assert sorted(message) == ['lifeline', 'parent', 'request', 'step'] and message['step'] == 'reconcile'
request = message['request']
assert sorted(request) == ['catalogue', 'collection', 'data', 'operation_key']
assert all(os.path.isabs(request[k]) for k in ('catalogue', 'collection', 'data'))
sys.stdout.write(json.dumps({'result': {'summary': {'changes': {'invented': 3}}}}))
'''


def test_a_job_takes_its_result_from_the_childs_envelope(paths, children, monkeypatch):
    command(monkeypatch, ENVELOPE)
    state = catalogue_jobs.start(paths, 'reconcile', background=False)
    assert state['state'] == 'done', state['error']
    assert state['result']['reconcile'] == {'changes': {'invented': 3}} and ended(children)


@pytest.mark.parametrize('answer', ['{"neither": 1}', 'not json'])
def test_a_broken_envelope_fails_the_job(paths, children, monkeypatch, answer):
    command(monkeypatch, f'import sys\nsys.stdin.buffer.read()\nsys.stdout.write({answer!r})')
    state = catalogue_jobs.start(paths, 'reconcile', background=False)
    assert state['state'] == 'failed' and 'ended without a result' in state['error'] and ended(children)


# 15: a busy database

@pytest.mark.parametrize('raised', ['sqlite3.OperationalError("database is locked")',
                                    'CatalogueError("the words") from sqlite3.OperationalError("database is locked")'])
def test_a_busy_database_in_the_child_is_named_busy(paths, children, monkeypatch, raised):
    hook(monkeypatch, f'def locked(*_, **__):\n    raise {raised}\ncli.activate_and_reconcile = locked')
    state = catalogue_jobs.start(paths, 'reconcile', background=False)
    assert state['state'] == 'failed' and state['error'] == BUSY and ended(children)


def test_is_busy_takes_sqlites_code_or_its_three_texts(tmp_path):
    def failure(db, sql):
        with pytest.raises(sqlite3.OperationalError) as caught:
            db.execute(sql)
        return caught.value

    with closing(sqlite3.connect(tmp_path / 'x.db', timeout=0)) as holder, closing(sqlite3.connect(tmp_path / 'x.db', timeout=0)) as other:
        holder.execute('CREATE TABLE t(x)')
        holder.commit()
        assert not is_busy(failure(other, 'SELECT * FROM busy'))
        assert not is_busy(failure(other, 'SELECT locked FROM t'))
        holder.execute('BEGIN IMMEDIATE')
        assert is_busy(failure(other, 'BEGIN IMMEDIATE'))
    for text in ('database is locked', 'database table is locked: t', 'database schema is locked: main'):
        assert is_busy(sqlite3.OperationalError(text))
    assert not is_busy(sqlite3.OperationalError('no such table: busy'))
    assert not is_busy(sqlite3.OperationalError('no such column: locked'))
    assert not is_busy(ValueError('database is locked'))


# 16: a connection opened before the reconcile

@pytest.mark.parametrize('begin', [transaction, lambda db: audit.transaction(db, 'the test')], ids=['core', 'store4'])
def test_a_connection_opened_before_a_reconcile_waits_only_briefly(paths, monkeypatch, begin):
    def wait(db):
        return db.execute('PRAGMA busy_timeout').fetchone()[0]

    def refused(db):
        with pytest.raises(sqlite3.OperationalError, match='locked'):
            with begin(db):
                pass

    with closing(connect(paths.collection)) as db, closing(sqlite3.connect(paths.collection)) as holder:
        former = wait(db)
        assert former >= 2000
        monkeypatch.setattr(reconcile_state, 'reconciling', lambda: True)
        holder.execute('BEGIN IMMEDIATE')
        seen = []
        db.set_trace_callback(seen.append)
        started = time.monotonic()
        refused(db)
        assert time.monotonic() - started < former / 1000 - 1
        assert 'PRAGMA busy_timeout=500' in seen and wait(db) == former
        db.execute('PRAGMA busy_timeout=100')
        seen.clear()
        refused(db)
        assert not [s for s in seen if 'busy_timeout=' in s] and wait(db) == 100


# 17: what is left behind

def test_a_job_starts_although_the_cleanup_fails(paths, children, monkeypatch):
    called = []

    def fail(target, *_, **__):
        called.append(target)
        raise OSError('not allowed')

    monkeypatch.setattr(swap, 'recover', fail)
    state = catalogue_jobs.start(paths, 'reconcile', background=False)
    assert state['state'] == 'done', state['error']
    assert called == [paths.catalogue] and ended(children)


def test_recover_removes_a_lone_half_written_marker(tmp_path):
    part = tmp_path / 'catalogue.db.rebuilding.part'
    part.write_text('half')
    swap.recover(tmp_path / 'catalogue.db')
    assert not part.exists() and not (tmp_path / 'catalogue.db').exists()


def left_by_a_rebuild(paths, monkeypatch, tmp_path):
    """The catalogue moved aside and marked, the cleanup at the job's start failing; returns the old bytes and the aside file."""
    def fail(*_, **__):
        raise OSError('not allowed')

    monkeypatch.setattr(catalogue_jobs, 'FETCH', lambda url: ((tmp_path / 'cat' / 'dump' / url.rsplit('/', 1)[1]).read_bytes(), 'x'))
    monkeypatch.setattr(catalogue_jobs, '_ldraw_optional', lambda paths: None)             # no network
    before = paths.catalogue.read_bytes()
    aside = paths.catalogue.with_name(paths.catalogue.name + swap.ASIDE + '1')
    swap.mark_rebuilding(paths.catalogue, aside)
    os.replace(paths.catalogue, aside)
    monkeypatch.setattr(swap, 'recover', fail)
    return before, aside


def test_a_build_puts_the_old_catalogue_back_before_it_builds(paths, children, monkeypatch, tmp_path):
    before, aside = left_by_a_rebuild(paths, monkeypatch, tmp_path)
    seen = []

    def runner(step, request, *, lock=None):
        if step == 'build':
            seen.append(paths.catalogue.exists() and paths.catalogue.read_bytes() == before)
        return build_child.run(step, request, lock=lock)

    monkeypatch.setattr(catalogue_jobs, 'STEP_RUNNER', runner)
    state = catalogue_jobs.start(paths, 'redownload', background=False)
    assert state['state'] == 'done', state['error']
    assert seen == [True] and not swap.marker_path(paths.catalogue).exists() and not aside.exists()
    assert ended(children)


def test_nothing_is_built_when_what_was_left_cannot_be_put_right(paths, children, monkeypatch, tmp_path):
    before, aside = left_by_a_rebuild(paths, monkeypatch, tmp_path)
    marker = swap.marker_path(paths.catalogue).read_bytes()
    steps = []

    def fail(*_, **__):
        raise OSError('not allowed')

    monkeypatch.setattr(swap, 'recover_locked', fail)
    monkeypatch.setattr(catalogue_jobs, 'STEP_RUNNER', lambda step, request, **_: steps.append(step))
    state = catalogue_jobs.start(paths, 'redownload', background=False)
    assert state['state'] == 'failed' and state['error'] == catalogue_jobs.NOT_CLEANED
    assert steps == [] and children == []
    assert aside.read_bytes() == before and swap.marker_path(paths.catalogue).read_bytes() == marker
    assert not paths.catalogue.exists()


# 18: what is looked at, and when

KILLED = 'import os, signal, sys\nsys.stdin.buffer.read()\nos.kill(os.getpid(), signal.SIGKILL)'


def answering(reply):
    return f'import sys\nsys.stdin.buffer.read()\nsys.stdout.write({json.dumps(reply)!r})'


def build_directly(paths):
    return build_child.run('build', dict(source=None, target=paths.catalogue, app_version='test'))


def test_a_killed_first_build_does_not_say_that_a_catalogue_is_kept(paths, children, monkeypatch, tmp_path):
    monkeypatch.setattr(catalogue_jobs, 'FETCH', lambda url: ((tmp_path / 'cat' / 'dump' / url.rsplit('/', 1)[1]).read_bytes(), 'x'))
    paths.catalogue.unlink()
    hook(monkeypatch, KILL)
    state = catalogue_jobs.start(paths, 'first', background=False)
    assert state['state'] == 'failed'
    assert 'No catalogue was built. Try again when less is running.' in state['error'] and 'is kept' not in state['error']
    assert not paths.catalogue.exists() and ended(children)


@pytest.mark.parametrize('readable', [0, 1], ids=['before and after', 'after only'])
def test_a_catalogue_that_cannot_be_looked_at_changes_no_outcome(paths, children, monkeypatch, readable):
    real, looked = os.stat, []

    def refused(path, *args, **kwargs):
        if str(path) == str(paths.catalogue.absolute()):
            looked.append(path)
            if len(looked) > readable:
                raise PermissionError('not allowed')
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, 'stat', refused)
    command(monkeypatch, answering({'result': 'built'}))
    assert build_directly(paths) == 'built'
    looked.clear()
    command(monkeypatch, answering({'error': {'class': 'CatalogueError', 'message': 'the words', 'store4': True, 'sqlite': False}}))
    with pytest.raises(CatalogueError, match='the words'):
        build_directly(paths)
    looked.clear()
    command(monkeypatch, KILLED)
    with pytest.raises(build_child.errors.BuildKilled) as killed:
        build_directly(paths)
    assert str(killed.value).endswith(build_child.UNCHECKED)
    assert 'Try again' not in str(killed.value) and 'is kept' not in str(killed.value)
    assert looked and all(p.returncode is not None for p in children)


def test_a_good_result_is_not_followed_by_a_look_for_facts(paths, children, monkeypatch):
    def unwanted(*_):
        raise AssertionError('the facts were looked at')

    monkeypatch.setattr(build_child, '_facts', unwanted)
    command(monkeypatch, answering({'result': 'built'}))
    assert build_directly(paths) == 'built' and ended(children)


# 19: a queued reconcile and a build never overlap, and a stopped rebuild is put right later

def queue_due_reconcile(paths):
    make_reconcile_due(paths)
    with closing(connect(paths.collection)) as db:
        assert reconcile_job.queue_if_due(db) is not None


def reconcile_row(paths):
    return rows(paths, "SELECT state, attempts, error FROM job WHERE kind='reconcile'")


def test_a_queued_reconcile_waits_for_the_build_lock(paths, children, monkeypatch):
    monkeypatch.setattr(drainer.part_search, 'wait', lambda path: None)
    queue_due_reconcile(paths)
    waits = []
    with ExitStack() as held:
        held.enter_context(swap.build_lock(paths.catalogue))

        def sleep(_):
            waits.append(1)
            assert len(waits) < 100, 'the drainer does not come to an end'
            if len(waits) == 2:
                assert reconcile_row(paths) == [('queued', 0, None)] and children == []
                held.close()
            time.sleep(0.05)

        drainer.loop(paths.collection, sleep, prepare=False, run=build_child.run)
    assert len(waits) >= 2 and reconcile_row(paths) == [('done', 1, None)]
    assert len(children) == 1 and ended(children)


def test_a_rebuild_waits_for_a_running_queued_reconcile(paths, children, monkeypatch):
    def network(*_, **__):
        pytest.fail('a rebuild needs no network')

    monkeypatch.setattr(catalogue_jobs, 'FETCH', network)
    monkeypatch.setattr(catalogue_jobs, '_ldraw_optional', network)
    reached, real = threading.Event(), cli.build_lock

    def locking(*args, **kwargs):
        reached.set()
        return real(*args, **kwargs)

    monkeypatch.setattr(cli, 'build_lock', locking)
    before = paths.catalogue.read_bytes()
    queue_due_reconcile(paths)
    rebuilt = []
    thread = threading.Thread(target=lambda: rebuilt.append(catalogue_jobs.start(paths, 'rebuild', background=False)), daemon=True)

    def run(step, request, *, lock=None):
        thread.start()
        assert reached.wait(30), 'the rebuild did not come to the lock'
        time.sleep(0.5)
        assert thread.is_alive() and rebuilt == []
        assert_untouched(paths, before)
        return build_child.run(step, request, lock=lock)

    with closing(connect(paths.collection)) as db:
        (ran,) = reconcile_job.drain(db, run=run)
    thread.join(timeout=60)
    assert not thread.is_alive()
    assert ran['state'] == 'done', ran['error']
    assert rebuilt[0]['state'] == 'done', rebuilt[0]['error']
    assert ended(children)


def test_a_queued_job_with_nothing_due_is_done_without_a_child(paths, children):
    queue_due_reconcile(paths)
    assert catalogue_jobs.start(paths, 'reconcile', background=False)['state'] == 'done'
    children.clear()
    with closing(connect(paths.collection)) as db:
        (ran,) = reconcile_job.drain(db, run=build_child.run)
    assert ran['state'] == 'done' and ran['error'] is None and children == []


def test_a_build_lock_held_by_another_build_refuses_at_once(paths):
    with swap.build_lock(paths.catalogue):
        started = time.monotonic()
        with pytest.raises(BuildBusy), swap.build_lock(paths.catalogue):
            pass
        assert time.monotonic() - started < 1


def test_the_drainer_puts_a_stopped_rebuild_right_when_the_lock_is_free(paths, monkeypatch):
    monkeypatch.setattr(drainer.part_search, 'wait', lambda path: None)
    before = paths.catalogue.read_bytes()
    aside = paths.catalogue.with_name(paths.catalogue.name + swap.ASIDE + '1')
    swap.mark_rebuilding(paths.catalogue, aside)
    os.replace(paths.catalogue, aside)
    waits = []
    with ExitStack() as held:
        held.enter_context(swap.build_lock(paths.catalogue))
        swap.recover(paths.catalogue, wait=0)
        assert not paths.catalogue.exists() and swap.marker_path(paths.catalogue).exists() and aside.exists()

        def sleep(_):
            waits.append(1)
            assert len(waits) < 100, 'the drainer does not come to an end'
            assert not paths.catalogue.exists()
            if len(waits) == 2:
                held.close()

        drainer.loop(paths.collection, sleep, prepare=False)
    assert len(waits) == 2
    assert_untouched(paths, before)
    assert not aside.exists()


def test_the_drainer_leaves_a_rebuild_of_this_app_alone(paths, children, monkeypatch):
    looked = []

    def left():
        asides = sorted(paths.data.glob(paths.catalogue.name + swap.ASIDE + '*'))
        return paths.catalogue.exists(), swap.marker_path(paths.catalogue).read_bytes(), [(a, a.read_bytes()) for a in asides]

    def runner(step, request, *, lock=None):
        if step == 'build':
            stop = threading.Event()
            was = left()
            drainer.loop(paths.collection, lambda _: stop.set(), stop=stop, prepare=False)
            looked.append(stop.is_set() and not was[0] and left() == was)
        return build_child.run(step, request, lock=lock)

    monkeypatch.setattr(catalogue_jobs, 'STEP_RUNNER', runner)
    state = catalogue_jobs.start(paths, 'rebuild', background=False)
    assert state['state'] == 'done', state['error']
    assert looked == [True] and ended(children)


def move_aside(paths, *, marked=True):
    """The catalogue moved aside as a rebuild does it; returns the aside file."""
    aside = paths.catalogue.with_name(paths.catalogue.name + swap.ASIDE + '1')
    if marked:
        swap.mark_rebuilding(paths.catalogue, aside)
    os.replace(paths.catalogue, aside)
    return aside


# 20: a build lock that cannot be used, and a catalogue that goes away in between

def test_a_reconcile_waits_while_the_build_lock_cannot_be_taken(paths, children, monkeypatch, caplog):
    monkeypatch.setattr(drainer.part_search, 'wait', lambda path: None)
    monkeypatch.setattr(reconcile_job, '_unlockable', set())
    queue_due_reconcile(paths)
    real, settle = swap.build_lock, drainer.add.settle_fetches
    settled, waits = [], []

    def refused(*_, **__):                                    # not chmod: root may open every file
        raise PermissionError('synthetic')

    def recorded(db):
        settled.append(1)
        return settle(db)

    monkeypatch.setattr(drainer.add, 'settle_fetches', recorded)
    monkeypatch.setattr(swap, 'build_lock', refused)
    with closing(connect(paths.collection)) as db:
        assert reconcile_job.drain(db) == [] and reconcile_job.drain(db) == []
    assert reconcile_row(paths) == [('queued', 0, None)]
    (warning,) = [r for r in caplog.records if r.name == reconcile_job.__name__ and r.levelname == 'WARNING']
    assert 'lock of the catalogue build cannot be used' in warning.getMessage() and warning.exc_info

    def sleep(_):
        waits.append(1)
        assert len(waits) < 100, 'the drainer does not come to an end'
        if len(waits) == 2:
            assert settled and reconcile_row(paths) == [('queued', 0, None)]
            monkeypatch.setattr(swap, 'build_lock', real)
        time.sleep(0.05)

    drainer.loop(paths.collection, sleep, prepare=False, run=build_child.run)
    assert len(waits) >= 2 and reconcile_row(paths) == [('done', 1, None)]
    assert ended(children)


def start_with_a_lost_catalogue(paths, monkeypatch, *, marked):
    """`drainer.start` whose first look for pending work finds no catalogue; returns the app and the calls of the faked loop."""
    real, looks, loops = drainer.connect, [], []

    def lost(path, **kwargs):
        looks.append(path)
        if len(looks) == 1:
            if marked:
                swap.marker_path(paths.catalogue).write_text('{}')
            raise NoCatalogue('synthetic')
        return real(path, **kwargs)

    def loop(path, sleep, run=None, **_):
        loops.append(run)
        assert len(loops) < 3, 'the drainer does not come to an end'
        if len(loops) == 2:
            swap.marker_path(paths.catalogue).unlink()
            monkeypatch.setattr(drainer, 'connect', real)

    monkeypatch.setenv('BW_EMBEDDED_WORKER', '1')
    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    monkeypatch.setattr(drainer, 'connect', lost)
    monkeypatch.setattr(drainer, 'loop', loop)
    monkeypatch.setattr(drainer, 'poll_delay', lambda db: None)
    monkeypatch.setattr(drainer.move_files, 'due', lambda db: False)
    monkeypatch.setattr(drainer.part_search, 'due', lambda path: False)
    monkeypatch.setattr(drainer.part_prepare, 'due', lambda path: False)
    monkeypatch.setattr(drainer.source_ops, 'register_handlers', lambda: None)
    app = flask.Flask(__name__)
    return app, loops, lambda: drainer.start(app, paths.collection, fallback=lambda run: run())


def test_the_drainer_goes_on_when_a_rebuild_takes_the_catalogue_while_it_stops(paths, monkeypatch):
    app, loops, start = start_with_a_lost_catalogue(paths, monkeypatch, marked=True)
    assert start()
    assert len(loops) == 2 and app.extensions['bw_import_worker_active'] is False


def test_the_drainer_raises_for_a_catalogue_lost_without_a_rebuild(paths, monkeypatch):
    app, loops, start = start_with_a_lost_catalogue(paths, monkeypatch, marked=False)
    with pytest.raises(NoCatalogue):
        start()
    assert len(loops) == 1 and app.extensions['bw_import_worker_active'] is False


def test_a_connection_without_the_catalogue_leaves_the_reconcile_queued(paths):
    queue_due_reconcile(paths)
    aside = move_aside(paths)
    ran = []

    def run(*args, **_):
        ran.append(args)

    with closing(connect(paths.collection, require_catalogue=False)) as db:
        assert reconcile_job.drain(db, run=run) == []
        assert reconcile_row(paths) == [('queued', 0, None)]
        os.replace(aside, paths.catalogue)
        swap.unmark(paths.catalogue)
        assert reconcile_job.drain(db, run=run) == []
        assert reconcile_row(paths) == [('queued', 0, None)] and ran == []
        move_aside(paths, marked=False)
        (done,) = reconcile_job.drain(db, run=run)
    assert done['state'] == 'failed' and reconcile_row(paths)[0][:2] == ('failed', 1)


@pytest.mark.parametrize('busy_tries, first', [(None, 60), (3, drainer.AWAY_WAIT)])
def test_the_drainer_waits_longer_when_a_stopped_rebuild_cannot_be_put_right(paths, monkeypatch, busy_tries, first):
    def refused(*_):
        raise OSError('not allowed')

    move_aside(paths)
    monkeypatch.setattr(swap, 'recover_now', refused)
    stop, waits = threading.Event(), []

    def sleep(seconds):
        waits.append(seconds)
        stop.set()

    drainer.loop(paths.collection, sleep, stop=stop, prepare=False, busy_tries=busy_tries)
    assert waits == [first]


def test_a_run_that_is_waited_for_ends_while_the_reconcile_waits_for_a_build(paths, children, monkeypatch):
    monkeypatch.setattr(drainer.part_search, 'wait', lambda path: None)
    queue_due_reconcile(paths)
    waits = []

    def sleep(_):
        waits.append(1)
        assert len(waits) < 100, 'the drainer does not come to an end'

    with swap.build_lock(paths.catalogue):
        drainer.loop(paths.collection, sleep, prepare=False, busy_tries=3, run=build_child.run)
    assert len(waits) == 3 and reconcile_row(paths) == [('queued', 0, None)] and children == []


def test_a_run_that_is_waited_for_does_not_give_up_on_a_reconcile_that_runs_elsewhere(paths, children, monkeypatch):
    monkeypatch.setattr(drainer.part_search, 'wait', lambda path: None)
    queue_due_reconcile(paths)
    with closing(connect(paths.collection)) as db, db:
        db.execute("UPDATE job SET state='running' WHERE kind='reconcile'")
    stop, waits = threading.Event(), []

    def sleep(_):
        waits.append(1)
        if len(waits) == 10:
            stop.set()

    with swap.build_lock(paths.catalogue):                        # the other process holds it while its reconcile runs
        drainer.loop(paths.collection, sleep, stop=stop, prepare=False, busy_tries=3, run=build_child.run)
    assert len(waits) == 10 and children == []


def test_a_marker_is_pending_work_except_on_a_read_only_instance(paths, monkeypatch):
    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    with closing(connect(paths.collection)) as db:
        assert not drainer.pending(db)
        swap.marker_path(paths.catalogue).write_text('{}')
        assert drainer.pending(db)
        monkeypatch.setenv('BW_READ_ONLY', '1')
        assert not drainer.pending(db)
