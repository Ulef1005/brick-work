"""The start with a move file (#2044, part 3): every entry point holds the in-use lock, and the start takes the file in. Invented data."""
from contextlib import closing
import json
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace

from flask import Flask
import pytest

from brickwork.app import setup_app
from brickwork.core import drainer, take_in
from brickwork.core.connect import connect
from brickwork.core.pipeline import database_path
from brickwork.store4 import cli as store4_cli, price_trim, swap, use_lock
from brickwork.web.cli import main
from tests.test_take_in import ROOT, install, marker, offer, old_folder, tree

MARKER = "SELECT value FROM main.setting WHERE key='marker'"
# A process that takes the lock through one entry point, says so and waits for the end of its input.
WAIT = '''
import os, sys

def wait(*args, **kwargs):
    print('held', flush=True)
    sys.stdin.read()
    os._exit(0)
'''
APP = WAIT + '''
from flask import Flask
from brickwork.app import setup_app
from brickwork.core import drainer
drainer.enabled = lambda: False
setup_app(Flask('wsgi', root_path=sys.argv[1]))
wait()
'''
WORKER = WAIT + '''
from brickwork.web import admin_ops, cli
admin_ops.jobs_worker = wait
sys.exit(cli.main(['worker']))
'''
STORE = WAIT + '''
from brickwork.store4 import cli
cli.do_status = wait
sys.exit(cli.main(['--data', sys.argv[2], 'catalogue', 'status']))
'''
SERVE = '''
from contextlib import closing
import sys
from flask import Flask
from brickwork.app import setup_app
from brickwork.core import drainer
from brickwork.core.connect import connect
from brickwork.core.pipeline import database_path

drainer.enabled = lambda: False
app = Flask('wsgi', root_path=sys.argv[1])
setup_app(app)
with app.app_context():
    path = database_path()
with closing(connect(path, read_only=True)) as db:
    print('serving', db.execute("SELECT value FROM main.setting WHERE key='marker'").fetchone()[0])
'''


@pytest.fixture(autouse=True)
def clean_start(monkeypatch):
    for name in ('BRICKWORK_TAKE_IN', 'BW_READ_ONLY', 'BW_MEDIA_PATH', 'BW_DB_PATH'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(drainer, 'enabled', lambda: False)


def offered(tmp_path, monkeypatch):
    """An install with the marker `old` and a move file with the marker `new` in its `restore/` folder."""
    source, target = install(tmp_path / 'source', 'new'), install(tmp_path / 'target', 'old')
    offer(source, target.parent, tmp_path)
    monkeypatch.setenv('BW_DB_PATH', str(target))
    return target


def empty(tmp_path, monkeypatch):
    folder = tmp_path / 'data'
    folder.mkdir()
    monkeypatch.setenv('BW_DB_PATH', str(folder / 'brickwork.db'))
    return folder / 'brickwork.db'


def new_app(path):
    app = Flask('wsgi', root_path=str(ROOT))
    app.config['BRICKWORK_DB_PATH'] = str(path)
    setup_app(app)
    return app


def served(app):
    """What a request reads from the collection."""
    def read():
        with closing(connect(database_path(), read_only=True)) as db:
            return db.execute(MARKER).fetchone()[0]

    app.add_url_rule('/invented-marker', 'invented_marker', read)
    return app.test_client().get('/invented-marker').get_data(as_text=True)


def command(*args):
    return subprocess.run([sys.executable, '-m', 'brickwork.web.cli', *args], cwd=ROOT, capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL)


def journal(target):
    (target.parent / '.take-in').mkdir()
    use_lock.journal_path(target).write_text('not json')


def waiting_files(folder):
    return sorted(p.name for p in (folder / 'restore').iterdir())


# ---------- the start ----------

def test_the_app_takes_the_file_in_at_its_start(tmp_path, monkeypatch):
    target = offered(tmp_path, monkeypatch)
    app = new_app(target)
    assert served(app) == 'new'
    assert marker(old_folder(target.parent) / 'brickwork.db', tmp_path) == 'old'
    assert waiting_files(target.parent) == [] and use_lock.descriptors(target)


def test_the_app_takes_nothing_in_after_the_script_did(tmp_path, monkeypatch):
    target = offered(tmp_path, monkeypatch)
    monkeypatch.setenv('BRICKWORK_TAKE_IN', 'done')
    sent = waiting_files(target.parent)
    assert served(new_app(target)) == 'old'
    assert waiting_files(target.parent) == sent and not (target.parent / 'replaced').exists()


def test_the_start_with_the_script(tmp_path, monkeypatch):
    target = offered(tmp_path, monkeypatch)
    entry = tmp_path / 'entrypoint.sh'
    entry.write_text((ROOT / 'entrypoint.sh').read_text().replace('/app/data', str(target.parent)))
    serve = tmp_path / 'serve.py'
    serve.write_text(SERVE)
    for name, body in (('brickwork', 'exec "$PYTHON" -m brickwork.web.cli "$@"'), ('gunicorn', 'exec "$PYTHON" "$SERVE" "$APP_ROOT"')):
        stub = tmp_path / name
        stub.write_text(f'#!/bin/sh\n{body}\n')
        stub.chmod(0o700)
    env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + '/usr/bin:/bin', PYTHON=sys.executable, PYTHONPATH=str(ROOT),
               SERVE=str(serve), APP_ROOT=str(ROOT))
    result = subprocess.run(['sh', str(entry)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    assert 'serving new' in result.stdout and 'was taken in' in result.stdout
    assert marker(old_folder(target.parent) / 'brickwork.db', tmp_path) == 'old'
    assert waiting_files(target.parent) == []


# ---------- the folders ----------

def start_by(way, path):
    if way == 'app':
        new_app(path)
    else:
        assert main(['setup']) == 0


@pytest.mark.parametrize('way', ('app', 'setup'))
@pytest.mark.parametrize('elsewhere', (False, True), ids=('beside', 'media path'))
def test_the_first_start_makes_the_folders(tmp_path, monkeypatch, way, elsewhere):
    path = empty(tmp_path, monkeypatch)
    root = path.parent
    if elsewhere:
        root = tmp_path / 'media'
        root.mkdir()
        monkeypatch.setenv('BW_MEDIA_PATH', str(root))
    start_by(way, path)
    assert (path.parent / 'restore').is_dir()
    assert all((root / name).is_dir() for name in take_in.FOLDERS)
    assert path.exists() is (way == 'setup')


def test_a_missing_base_folder_is_not_made(tmp_path, monkeypatch):
    path = empty(tmp_path, monkeypatch)
    monkeypatch.setenv('BW_MEDIA_PATH', str(tmp_path / 'not mounted'))
    new_app(path)
    assert (path.parent / 'restore').is_dir() and not (tmp_path / 'not mounted').exists()
    take_in.make_folders(tmp_path / 'no folder' / 'brickwork.db')
    assert not (tmp_path / 'no folder').exists()


def test_a_file_in_the_place_of_a_folder_is_a_warning(tmp_path, monkeypatch, caplog):
    path = empty(tmp_path, monkeypatch)
    (path.parent / 'data').mkdir()
    (path.parent / 'data' / 'instructions').write_text('invented')
    with caplog.at_level('WARNING'):
        new_app(path)
    assert len([r for r in caplog.records if 'could not be made' in r.getMessage()]) == 1
    assert (path.parent / 'data' / 'instructions').read_text() == 'invented'
    assert (path.parent / 'data' / 'models' / 'own').is_dir()


def test_a_read_only_instance_takes_nothing_in(tmp_path, monkeypatch, capsys):
    target = offered(tmp_path, monkeypatch)
    monkeypatch.setenv('BW_READ_ONLY', '1')
    sent = waiting_files(target.parent)
    assert served(new_app(target)) == 'old'
    capsys.readouterr()
    assert main(['move', 'take-in']) == 0
    assert capsys.readouterr() == ('', 'This is a read only instance: nothing is taken in.\n')
    assert main(['move', 'export', '--output', str(tmp_path / 'export.zip')]) == 0
    assert (tmp_path / 'export.zip').is_file()
    assert waiting_files(target.parent) == sent and marker(target, tmp_path) == 'old'
    assert not (target.parent / 'replaced').exists() and not (target.parent / 'data').exists()
    use_lock.release()
    journal(target)
    with pytest.raises(use_lock.TakeInPending):
        new_app(target)


# ---------- the lock ----------

@pytest.mark.parametrize('code', (APP, WORKER, STORE), ids=('app', 'worker', 'store4'))
def test_no_swap_while_a_process_uses_the_database(tmp_path, monkeypatch, code):
    source, target = install(tmp_path / 'source', 'new'), install(tmp_path / 'target', 'old')
    monkeypatch.setenv('BW_DB_PATH', str(target))
    other = subprocess.Popen([sys.executable, '-c', code, str(ROOT), str(target.parent)], cwd=ROOT, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE)
    try:
        assert other.stdout.readline() == b'held\n'
        offer(source, target.parent, tmp_path)                  # only now: the app would take it in at its own start
        before = tree(target.parent)
        assert take_in.take_in(target)['status'] == 'busy'
        assert tree(target.parent) == before
    finally:
        other.communicate(timeout=60)
    assert take_in.take_in(target)['status'] == 'taken_in'
    assert marker(target, tmp_path) == 'new'


def test_the_vacuum_child_keeps_the_in_use_lock(tmp_path, monkeypatch):
    path = install(tmp_path / 'target', 'old')
    assert use_lock.hold(path)
    calls = []

    def run(command, **options):
        calls.append(options)
        return SimpleNamespace(returncode=0, stderr='')

    monkeypatch.setattr(price_trim.subprocess, 'run', run)
    with swap.build_lock(path.with_name(path.name + '.price-trim')) as lock:
        assert price_trim._vacuum_child(path, lock) is None
        (held,) = use_lock.descriptors(path)
        assert calls[0]['pass_fds'] == (lock.fileno(), held)


# ---------- the command ----------

def test_the_command_says_nothing_when_there_is_nothing(tmp_path, monkeypatch):
    empty(tmp_path, monkeypatch)
    done = command('move', 'take-in')
    assert (done.returncode, done.stdout, done.stderr) == (0, '', '')
    done = command('move', 'take-in', '--json')
    assert done.returncode == 0 and json.loads(done.stdout)['status'] == 'nothing'


def test_the_command_takes_in_and_says_it_once(tmp_path, monkeypatch):
    target = offered(tmp_path, monkeypatch)
    done = command('move', 'take-in')
    assert done.returncode == 0 and done.stderr == ''
    assert done.stdout.count('was taken in') == 1 and len(done.stdout.splitlines()) == 1
    assert marker(target, tmp_path) == 'new'


@pytest.mark.parametrize('status', ('refused', 'busy'))
def test_the_command_exits_0_when_nothing_changed(tmp_path, monkeypatch, status):
    target = offered(tmp_path, monkeypatch)
    if status == 'refused':
        (first,) = (target.parent / 'restore').iterdir()
        shutil.copy(first, first.with_name('second.zip'))
        expected = 'more than one file'
    else:
        assert use_lock.hold(target)
        expected = 'Another process uses the database'
    done = command('move', 'take-in')
    assert done.returncode == 0 and done.stdout == ''
    assert done.stderr.count(expected) == 1 and len(done.stderr.splitlines()) == 1
    done = command('move', 'take-in', '--json')
    assert done.returncode == 0 and done.stderr == '' and json.loads(done.stdout)['status'] == status
    assert marker(target, tmp_path) == 'old'


def test_the_command_exits_1_when_stuck(tmp_path, monkeypatch):
    target = offered(tmp_path, monkeypatch)
    journal(target)
    done = command('move', 'take-in')
    assert done.returncode == 1 and done.stdout == ''
    assert done.stderr.startswith('Move error: ') and len(done.stderr.splitlines()) == 1


@pytest.mark.parametrize('args', (['setup'], ['check'], ['worker'], ['token', 'list'], ['trim-prices'], ['move', 'export'],
                                  ['export', 'set'], ['export-all', '--output', 'unused.zip'], ['wishlist', 'list'],
                                  ['import-file', 'unused.zip']), ids=' '.join)
def test_a_command_on_a_stopped_move_says_so_in_one_line(tmp_path, monkeypatch, args):
    target = install(tmp_path / 'target', 'old')
    monkeypatch.setenv('BW_DB_PATH', str(target))
    journal(target)
    done = command(*args)
    assert done.returncode == 1, done.stderr
    assert 'stopped half way' in done.stderr and 'Traceback' not in done.stderr and len(done.stderr.splitlines()) == 1


# `migrate4` has its own way to the lock: it comes under both of its names to store4's `do_migrate`.
MIGRATE = {'brickwork': (main, 'brickwork.web.cli', 'migrate4'), 'store4': (store4_cli.main, 'brickwork.store4', 'migrate')}
# Says for each database whether another process could have it alone.
ALONE = '''
import sys
from brickwork.store4 import use_lock

for name in sys.argv[1:]:
    try:
        with use_lock.alone(name):
            print('free')
    except use_lock.InUse:
        print('in use')
'''


def migrate_args(tmp_path):
    """The arguments of a migration with `--catalogue` and `--out` in two folders; the inputs are not real files."""
    for name in ('from', 'to'):
        (tmp_path / name).mkdir()
    return ['--in', str(tmp_path / 'old.db'), '--catalogue', str(tmp_path / 'from' / 'catalogue.db'), '--mappings', str(tmp_path / 'mappings'),
            '--out', str(tmp_path / 'to' / 'new.db'), '--report', str(tmp_path / 'report')]


@pytest.mark.parametrize('stopped', ('from', 'to'), ids=('catalogue folder', 'out folder'))
@pytest.mark.parametrize('way', MIGRATE)
def test_a_migration_beside_a_stopped_move_is_refused(tmp_path, way, stopped):
    args = migrate_args(tmp_path)
    journal(tmp_path / stopped / 'brickwork.db')
    _, module, name = MIGRATE[way]
    done = subprocess.run([sys.executable, '-m', module, name, *args], cwd=ROOT, capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL)
    assert done.returncode == 11, done.stderr
    assert 'stopped half way' in done.stderr and 'Traceback' not in done.stderr and len(done.stderr.splitlines()) == 1
    assert not (tmp_path / 'to' / 'new.db').exists() and not (tmp_path / 'report').exists()


@pytest.mark.parametrize('way', MIGRATE)
def test_a_migration_holds_the_in_use_lock(tmp_path, monkeypatch, way):
    args = migrate_args(tmp_path)
    used = [tmp_path / 'to' / 'new.db', tmp_path / 'to' / 'brickwork.db', tmp_path / 'from' / 'brickwork.db']
    seen = []

    def run(*args, **kwargs):
        done = subprocess.run([sys.executable, '-c', ALONE, *map(str, used)], cwd=ROOT, capture_output=True, text=True, timeout=120)
        seen.extend(done.stdout.splitlines())
        raise store4_cli.Refused('invented')

    monkeypatch.setattr(store4_cli, 'run_migration', run)
    entry, _, name = MIGRATE[way]
    assert entry([name, *args]) == 11
    assert seen == ['in use'] * 3


def configured(tmp_path, monkeypatch):
    """BW_DB_PATH names `mine.db` in a third folder, beside those of the migration."""
    (tmp_path / 'third').mkdir()
    monkeypatch.setenv('BW_DB_PATH', str(tmp_path / 'third' / 'mine.db'))
    return tmp_path / 'third' / 'mine.db'


def test_a_migration_is_refused_while_the_configured_database_has_a_stopped_move(tmp_path, monkeypatch):
    args = migrate_args(tmp_path)
    journal(configured(tmp_path, monkeypatch))
    done = command('migrate4', *args)
    assert done.returncode == 11, done.stderr
    assert done.stderr.startswith('refused: ') and 'stopped half way' in done.stderr and len(done.stderr.splitlines()) == 1
    assert not (tmp_path / 'to' / 'new.db').exists() and not (tmp_path / 'report').exists()


def test_a_migration_finds_the_configured_database_in_the_env_file(tmp_path):
    args = migrate_args(tmp_path)
    (tmp_path / 'third').mkdir()
    journal(tmp_path / 'third' / 'mine.db')
    (tmp_path / '.env').write_text(f"BW_DB_PATH={tmp_path / 'third' / 'mine.db'}\n")
    # The env file is looked for in the working directory.
    done = subprocess.run([sys.executable, '-m', 'brickwork.web.cli', 'migrate4', *args], cwd=tmp_path,
                          env=dict(os.environ, PYTHONPATH=str(ROOT)), capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    assert done.returncode == 11, done.stderr
    assert done.stderr.startswith('refused: ') and 'stopped half way' in done.stderr and len(done.stderr.splitlines()) == 1
    assert not (tmp_path / 'to' / 'new.db').exists() and not (tmp_path / 'report').exists()


def test_a_migration_holds_the_lock_of_the_configured_database(tmp_path, monkeypatch):
    args = migrate_args(tmp_path)
    path = configured(tmp_path, monkeypatch)
    seen = []

    def run(*args, **kwargs):
        done = subprocess.run([sys.executable, '-c', ALONE, str(path)], cwd=ROOT, capture_output=True, text=True, timeout=120)
        seen.extend(done.stdout.splitlines())
        raise store4_cli.Refused('invented')

    monkeypatch.setattr(store4_cli, 'run_migration', run)
    assert main(['migrate4', *args]) == 11
    assert seen == ['in use']


@pytest.mark.parametrize('as_json', (False, True), ids=('plain', 'json'))
def test_a_read_only_instance_does_not_pass_a_stopped_move(tmp_path, monkeypatch, as_json):
    target = offered(tmp_path, monkeypatch)
    journal(target)
    monkeypatch.setenv('BW_READ_ONLY', '1')
    before, written = tree(target.parent), use_lock.journal_path(target).read_bytes()
    done = command('move', 'take-in', *(['--json'] if as_json else []))
    assert done.returncode == 1 and done.stdout == ''
    assert done.stderr.startswith('Move error: a move was stopped half way, and this is a read only instance.')
    assert len(done.stderr.splitlines()) == 1
    assert tree(target.parent) == before and use_lock.journal_path(target).read_bytes() == written


def test_mcp_and_store4_report_a_stopped_move(tmp_path, monkeypatch, capsys):
    target = install(tmp_path / 'target', 'old')
    journal(target)
    assert store4_cli.main(['--data', str(target.parent), 'catalogue', 'status']) == 1
    assert 'stopped half way' in capsys.readouterr().err

    def run(**args):
        use_lock.hold(target)

    monkeypatch.setattr('brickwork.core.mcp.server.run', run)
    assert main(['mcp']) == 1
    assert capsys.readouterr().err.startswith('MCP error: a move into ')
