"""#2036: browser sessions end after 30 days and with a new epoch; sign-in.json beside the database."""
import json
import logging
import os
import stat
import subprocess
import sys
import time

from flask import Flask
from flask_login import current_user
import pytest

from brickwork.app import setup_app
from brickwork.core import signin, throttle
from brickwork.web.auth import SESSION_EPOCH, SESSION_PASSWORD, SESSION_SIGNED_IN
from tests.web_fixtures import ROOT, app, apps, logged_in  # noqa: F401

DAY = 86400


@pytest.fixture(autouse=True)
def no_backoff():
    throttle.LOGIN.clients.clear()


@pytest.fixture
def web(app):  # noqa: F811
    # A page of its own, so that only the session is tested and no database is needed.
    app.add_url_rule('/whoami', 'whoami', lambda: 'yes' if current_user.is_authenticated else 'no')
    return app


@pytest.fixture
def clock(monkeypatch):
    value = [time.time()]
    monkeypatch.setattr(signin, 'now', lambda: value[0])
    return value


def signed_in(client):
    response = client.get('/whoami')
    return response.status_code == 200 and response.data == b'yes'


def login(app):  # noqa: F811
    client = app.test_client()
    assert client.post('/login', data={'password': 'synthetic-password'}).status_code == 302
    return client


def copied(app, client):  # noqa: F811
    name = app.config['SESSION_COOKIE_NAME']
    other = app.test_client()
    other.set_cookie(name, client.get_cookie(name).value)
    return other


def child(folder, code, *args):
    env = dict(os.environ, BW_DB_PATH=str(folder / 'brickwork.db'), PYTHONPATH=str(ROOT))
    return subprocess.Popen([sys.executable, '-c', code, *args], cwd=ROOT, env=env)


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_a_session_ends_30_days_after_the_sign_in(web, clock):
    start = clock[0]
    client = login(web)
    for days in (0, 15, 29):
        clock[0] = start + days * DAY
        assert signed_in(client)
    clock[0] = start + 30 * DAY + 2
    assert not signed_in(client)


def test_a_sign_in_time_slightly_ahead_is_accepted(web, clock):
    start = clock[0]
    client = login(web)
    clock[0] = start - 4 * 60
    assert signed_in(client)
    clock[0] = start - 6 * 60
    assert not signed_in(client)


@pytest.mark.parametrize('value', [True, float('nan'), '1', 10 ** 400])
def test_a_wrong_sign_in_time_is_refused(web, value):
    assert signin.session_ok(signin.state()['epoch'], value) is False


def test_a_copied_cookie_ends_with_sign_out_everywhere(web):
    client = login(web)
    other = copied(web, client)
    assert signed_in(other)
    signin.sign_out_everywhere()
    assert not signed_in(other) and not signed_in(client)
    assert signed_in(login(web))


def test_another_process_can_sign_out_everywhere(web, tmp_path):
    other = copied(web, login(web))
    assert signed_in(other)
    assert child(tmp_path, 'from brickwork.core import signin; signin.sign_out_everywhere()').wait(timeout=60) == 0
    assert not signed_in(other)


def test_an_old_session_works_until_legacy_until(web, clock):
    client = logged_in(web)
    until = signin.state()['legacy_until']
    clock[0] = until - 1
    assert signed_in(client)
    clock[0] = until + 1
    assert not signed_in(client)


def test_an_old_session_ends_with_an_epoch_change(web):
    client = logged_in(web)
    assert signed_in(client)
    signin.sign_out_everywhere()
    assert not signed_in(client)


def test_a_changed_epoch_alone_ends_old_sessions(web, tmp_path):
    client = logged_in(web)
    path = tmp_path / 'sign-in.json'
    data = json.loads(path.read_text())
    assert signed_in(client) and data['logins']['admin']['legacy_until'] > 0
    data['logins']['admin']['epoch_changed'] = True
    path.write_text(json.dumps(data))
    assert not signed_in(client)


def test_removing_the_file_does_not_bring_old_sessions_back(web, tmp_path):
    client = logged_in(web)
    assert signed_in(client)
    (tmp_path / 'sign-in.json').unlink()
    assert not signed_in(client)
    assert signin.state()['legacy_until'] == 0


@pytest.mark.parametrize('key', [SESSION_EPOCH, SESSION_SIGNED_IN])
def test_one_of_the_two_values_is_not_enough(web, key):
    client = logged_in(web)
    value = signin.state()['epoch'] if key == SESSION_EPOCH else int(signin.now())
    with client.session_transaction() as session:
        session[key] = value
    assert not signed_in(client)


def test_password_change_and_logout(web):
    client = login(web)
    web.config['AUTHENTICATION_PASSWORD'] = 'a-new-password'
    assert not signed_in(client)
    web.config['AUTHENTICATION_PASSWORD'] = 'synthetic-password'
    assert signed_in(client)
    client.post('/logout')
    with client.session_transaction() as session:
        assert not {SESSION_PASSWORD, SESSION_EPOCH, SESSION_SIGNED_IN} & set(session)


def check_memory_state(web, monkeypatch, caplog, folder):
    monkeypatch.setenv('BW_DB_PATH', str(folder / 'brickwork.db'))
    client = login(web)
    for _ in range(3):
        assert signed_in(client)
    assert not signed_in(logged_in(web))
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and 'sign-in.json' in r.getMessage()]
    assert len(warnings) == 1
    epoch = signin.state()['epoch']
    assert signin.sign_out_everywhere()['epoch'] != epoch
    assert not signed_in(client)
    assert signed_in(login(web))


def test_a_missing_folder_keeps_the_state_in_memory(web, tmp_path, monkeypatch, caplog):
    folder = tmp_path / 'nowhere'
    check_memory_state(web, monkeypatch, caplog, folder)
    assert not folder.exists()


@pytest.mark.skipif(os.geteuid() == 0, reason='root writes into any folder')
def test_a_read_only_folder_keeps_the_state_in_memory(web, tmp_path, monkeypatch, caplog):
    folder = tmp_path / 'locked'
    folder.mkdir()
    folder.chmod(0o500)
    try:
        check_memory_state(web, monkeypatch, caplog, folder)
        assert list(folder.iterdir()) == []
    finally:
        folder.chmod(0o700)


@pytest.mark.skipif(os.geteuid() == 0, reason='root writes into any folder')
def test_sign_out_fails_when_the_file_cannot_be_written(web, tmp_path):
    epoch = signin.state()['epoch']
    tmp_path.chmod(0o500)
    try:
        with pytest.raises(OSError):
            signin.sign_out_everywhere()
        assert signin.state()['epoch'] == epoch
    finally:
        tmp_path.chmod(0o700)


GOOD = {'epoch': 'x', 'epoch_changed': False, 'legacy_until': 0}
DAMAGED = [
    b'not json', b'[]', b'\xff', b'[' * 100000,
    json.dumps({'version': 2, 'logins': {'admin': GOOD}}).encode(),
    json.dumps({'version': True, 'logins': {'admin': GOOD}}).encode(),
    json.dumps({'version': 1, 'logins': {}}).encode(),
    json.dumps({'version': 1, 'logins': {'admin': dict(GOOD, epoch=5)}}).encode(),
    json.dumps({'version': 1, 'logins': {'admin': dict(GOOD, epoch_changed=0)}}).encode(),
    json.dumps({'version': 1, 'logins': {'admin': dict(GOOD, legacy_until=True)}}).encode(),
    json.dumps({'version': 1, 'logins': {'admin': dict(GOOD, legacy_until=float('nan'))}}).encode(),
    json.dumps({'version': 1, 'logins': {'admin': dict(GOOD, legacy_until=float('inf'))}}).encode(),
    json.dumps({'version': 1, 'logins': {'admin': dict(GOOD, epoch='')}}).encode(),
    json.dumps({'version': 1, 'logins': {'admin': dict(GOOD, epoch='\ud800')}}).encode(),
]


@pytest.mark.parametrize('content', DAMAGED, ids=range(len(DAMAGED)))
def test_a_damaged_file_refuses_everything(web, tmp_path, caplog, content):
    client = login(web)
    path = tmp_path / 'sign-in.json'
    path.write_bytes(content)
    assert not signed_in(client)
    for response in (web.test_client().get('/login'), web.test_client().post('/login', data={'password': 'synthetic-password'})):
        page = response.get_data(as_text=True)
        assert response.status_code == 503 and 'sign-in.json' in page and str(tmp_path) not in page
    with pytest.raises(signin.SignInFileError):
        signin.sign_out_everywhere()
    errors = [r for r in caplog.records if r.levelno == logging.ERROR and str(path) in r.getMessage()]
    assert len(errors) == 1
    assert path.read_bytes() == content
    path.rename(tmp_path / 'sign-in.json.damaged')
    assert signed_in(login(web))


def test_modes_and_no_temporary_file(web, tmp_path):
    path, lock = tmp_path / 'sign-in.json', tmp_path / 'sign-in.lock'
    signin.sign_out_everywhere()
    assert mode(path) == 0o600 and mode(lock) == 0o600
    path.chmod(0o644)
    lock.chmod(0o644)
    os.utime(path, ns=(1, 1))  # read it again
    signin.state()
    assert mode(path) == 0o600
    (tmp_path / '.sign-in.json.1.dead').write_text('left by a killed process')
    signin.sign_out_everywhere()
    assert mode(lock) == 0o600
    assert not list(tmp_path.glob('.sign-in.json.*'))


def test_two_processes_lose_nothing(tmp_path):
    code = ('import sys\n'
            'from brickwork.core import signin\n'
            'for n in range(20):\n'
            '    signin._write(signin._path(), lambda entry: entry.update({f"key_{sys.argv[1]}_{n}": n}))\n')
    processes = [child(tmp_path, code, str(number)) for number in range(4)]
    assert [process.wait(timeout=60) for process in processes] == [0] * 4
    entry = json.loads((tmp_path / 'sign-in.json').read_text())['logins']['admin']
    assert {f'key_{number}_{n}' for number in range(4) for n in range(20)} <= set(entry)


def test_unknown_keys_survive(web, tmp_path):
    path = tmp_path / 'sign-in.json'
    data = json.loads(path.read_text())
    data['later'] = 1
    data['logins']['other'] = {'a': [2]}
    data['logins']['admin']['more'] = 'three'
    path.write_text(json.dumps(data))
    signin.sign_out_everywhere()
    after = json.loads(path.read_text())
    assert after['later'] == 1 and after['logins']['other'] == {'a': [2]} and after['logins']['admin']['more'] == 'three'


def test_without_login_no_file_is_made(tmp_path, monkeypatch):
    monkeypatch.setenv('BW_EMBEDDED_WORKER', '0')
    monkeypatch.setenv('BW_AUTHENTICATION_PASSWORD', '')
    monkeypatch.setenv('BW_ALLOW_NO_LOGIN', '1')
    monkeypatch.setenv('BW_DB_PATH', str(tmp_path / 'brickwork.db'))
    open_app = Flask('browser-tests', template_folder=str(ROOT / 'templates'), static_folder=str(ROOT / 'static'))
    setup_app(open_app)
    open_app.config.update(TESTING=True)
    client = open_app.test_client()
    assert client.get('/collection/sets').status_code == 200
    assert client.get('/login').status_code == 200
    assert not (tmp_path / 'sign-in.json').exists() and not (tmp_path / 'sign-in.lock').exists()


def test_read_only_still_writes_the_file(apps, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv('BW_READ_ONLY', '1')
    read_only = apps('toni')
    read_only.add_url_rule('/whoami', 'whoami', lambda: 'yes' if current_user.is_authenticated else 'no')
    assert signed_in(login(read_only))
    assert (tmp_path / 'sign-in.json').is_file()


def test_an_unchanged_file_is_not_parsed_again(web, monkeypatch):
    client = login(web)
    signin.state()
    parsed, parse = [], signin._parse
    monkeypatch.setattr(signin, '_parse', lambda content: parsed.append(1) or parse(content))
    for _ in range(3):
        assert signed_in(client)
    assert parsed == []
    signin.sign_out_everywhere()
    assert not signed_in(client)
    assert parsed
