"""#2037: authenticator codes and recovery codes in sign-in.json, without screens."""
import base64
import json
import logging
import re
import time
import traceback

from cryptography.fernet import Fernet
from flask_login import current_user
import pytest

from brickwork.core import errors, signin, throttle
from tests.test_signin_sessions import child, copied, login, mode, signed_in
from tests.web_fixtures import app, apps  # noqa: F401

RECOVERY = r'[a-z2-7]{4}(-[a-z2-7]{4}){3}'
NOBODY = 'aaaa-aaaa-aaaa-aaaa'


@pytest.fixture(autouse=True)
def clean(tmp_path, monkeypatch):
    for name in ('BW_SECRET_KEY', 'BW_SECOND_FACTOR', 'BW_READ_ONLY', 'BW_LOGIN_MAX_FAILURES', 'BW_LOGIN_MAX_DELAY'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('BW_DB_PATH', str(tmp_path / 'brickwork.db'))
    throttle.LOGIN.clients.clear()
    yield
    throttle.LOGIN.clients.clear()


@pytest.fixture
def clock(monkeypatch):
    value = [float(int(time.time()) // 30 * 30 + 5)]
    monkeypatch.setattr(signin, 'now', lambda: value[0])
    return value


def with_page(application):
    application.add_url_rule('/whoami', 'whoami', lambda: 'yes' if current_user.is_authenticated else 'no')
    return application


def code_at(key, clock, offset=0):
    return signin._totp(key, int(clock[0]) // 30 + offset)


def wrong_code(key, clock):
    valid = {code_at(key, clock, offset) for offset in range(-2, 3)}
    return next(code for code in (str(n) * 6 for n in range(1, 10)) if code not in valid)


def turn_on(clock):
    """Set up with the code of the step before, so the current one is still unused."""
    key = base64.b32decode(signin.begin_set_up().secret)
    codes = signin.confirm_set_up(code_at(key, clock, -1))
    assert codes
    return key, codes


def stored(folder):
    return json.loads((folder / 'sign-in.json').read_text())['logins']['admin']


def edit(folder, **values):
    path = folder / 'sign-in.json'
    data = json.loads(path.read_text())
    data['logins']['admin'].update(values)
    path.write_text(json.dumps(data))
    signin._cache = None


@pytest.mark.parametrize('moment,expected', [(59, '94287082'), (1111111109, '07081804'), (1111111111, '14050471'),
                                             (1234567890, '89005924'), (2000000000, '69279037'), (20000000000, '65353130')])
def test_rfc_6238_values(moment, expected):
    key = b'12345678901234567890'
    assert signin._totp(key, moment // 30, 8) == expected
    assert signin._totp(key, moment // 30) == expected[-6:]


def test_one_step_each_side_and_each_step_once(clock):
    key, _ = turn_on(clock)
    clock[0] += 300
    for offset in (-2, 2):
        assert signin.check_code(code_at(key, clock, offset), 'a') is False
    assert signin.check_code(code_at(key, clock, -1), 'a') is True
    assert signin.check_code(code_at(key, clock, -1), 'a') is False
    assert signin.check_code(code_at(key, clock, 1), 'a') is True
    assert signin.check_code(code_at(key, clock), 'a') is False


def test_the_set_up_code_cannot_sign_in(clock):
    key = base64.b32decode(signin.begin_set_up().secret)
    code = code_at(key, clock)
    assert signin.confirm_set_up(code)
    assert signin.check_code(code, 'a') is False


RACE = ('import os, sys, time\n'
        'from brickwork.core import signin\n'
        'signin.now = lambda: float(sys.argv[1])\n'
        'while not os.path.exists(sys.argv[3]):\n'
        '    time.sleep(0.01)\n'
        'sys.exit(0 if signin.check_code(sys.argv[2], "a") else 3)\n')


def race(folder, clock, code):
    go = folder / 'go'
    processes = [child(folder, RACE, str(clock[0]), code, str(go)) for _ in range(4)]
    time.sleep(1)  # let them finish their imports
    go.touch()
    result = sorted(process.wait(timeout=60) for process in processes)
    go.unlink()
    return result


def test_four_processes_use_a_code_once(clock, tmp_path):
    key, codes = turn_on(clock)
    assert race(tmp_path, clock, code_at(key, clock)) == [0, 3, 3, 3]
    assert race(tmp_path, clock, codes[0]) == [0, 3, 3, 3]
    assert signin.recovery_codes_left() == 9


def test_what_a_person_types(clock):
    key, _ = turn_on(clock)
    bad = (None, 123456, b'123456', '', '\uff11\uff12\uff13\uff14\uff15\uff16', '\ud800' * 6, '1' * 100000)
    for number, value in enumerate(bad):
        assert signin.check_code(value, f'client-{number}') is False
    code = code_at(key, clock)
    assert signin.check_code(f' {code[:3]} {code[3:]} ', 'a') is True
    clock[0] += 30
    code = code_at(key, clock)
    assert signin.check_code(f'{code[:3]}\xa0{code[3:]}', 'a') is True
    clock[0] += 30
    code = code_at(key, clock)
    assert signin.check_code(code + ' ' * 59, 'long') is False
    assert signin.check_code(code, 'long') is True


def test_a_recovery_code_with_white_space(clock):
    _, codes = turn_on(clock)
    assert signin.check_code(codes[0] + '\n', 'a') is True
    assert signin.check_code(codes[1].replace('-', '\t'), 'a') is True


def test_set_up_in_two_steps_ends_the_sessions(app, clock, tmp_path):  # noqa: F811
    web = with_page(app)
    client = login(web)
    path = tmp_path / 'sign-in.json'
    assert signin.pending_set_up() is None
    set_up = signin.begin_set_up()
    assert signin.pending_set_up() == set_up
    assert set_up.address == (f'otpauth://totp/Brick%20Work:admin?secret={set_up.secret}'
                              '&issuer=Brick%20Work&algorithm=SHA1&digits=6&period=30')
    assert len(set_up.secret) == 32 and set_up.secret not in repr(set_up) and 'otpauth' not in repr(set_up)
    key = base64.b32decode(set_up.secret)
    assert not signin.second_factor_on() and signin.recovery_codes_left() == 0
    assert signin.check_code(code_at(key, clock), 'a') is False
    assert signin.confirm_set_up(wrong_code(key, clock)) is None
    assert stored(tmp_path)['confirm_tries']['wrong'] == 1 and not signin.second_factor_on() and signed_in(client)

    codes = signin.confirm_set_up(code_at(key, clock))
    assert len(codes) == len(set(codes)) == 10 and all(re.fullmatch(RECOVERY, code) for code in codes)
    assert 'confirm_tries' not in stored(tmp_path)
    assert not signed_in(client)
    assert signin.second_factor_on() and signin.pending_set_up() is None
    text = path.read_text()
    assert mode(path) == 0o600 and set_up.secret not in text
    assert not any(code in text or code.replace('-', '') in text for code in codes)
    for number, code in enumerate(codes):
        assert signin.check_code(code.upper(), 'a') is True
        assert signin.check_code(code, 'a') is False
        assert signin.recovery_codes_left() == 9 - number


def test_new_recovery_codes_and_removal(clock, tmp_path):
    with pytest.raises(signin.SecondFactorError):
        signin.confirm_set_up('123456')
    with pytest.raises(signin.SecondFactorError):
        signin.new_recovery_codes()
    _, old = turn_on(clock)
    edit(tmp_path, second_factor=dict(stored(tmp_path)['second_factor'], more=1))
    new = signin.new_recovery_codes()
    assert len(new) == 10 and not set(new) & set(old)
    assert stored(tmp_path)['second_factor']['more'] == 1
    assert signin.check_code(old[0], 'a') is False
    assert signin.check_code(new[0], 'a') is True
    epoch = signin.state()['epoch']
    signin.remove_second_factor()
    assert not signin.second_factor_on() and signin.state()['epoch'] == epoch
    assert signin.check_code(new[1], 'a') is False


def test_the_count_per_login(clock, tmp_path, monkeypatch):
    monkeypatch.setenv('BW_LOGIN_MAX_FAILURES', '2')
    monkeypatch.setenv('BW_LOGIN_MAX_DELAY', '8')
    key, codes = turn_on(clock)
    clock[0] += 300
    waits = []
    for number in range(7):
        clock[0] += signin.code_wait()
        assert signin.check_code(wrong_code(key, clock), f'client-{number}') is False
        waits.append(signin.code_wait())
    assert waits == [0, 1, 2, 4, 8, 8, 8]

    throttle.LOGIN.clients.clear()
    signin._cache = None
    assert signin.code_wait() == 8 and stored(tmp_path)['second_factor']['wrong'] == 7
    seen = 'import sys\nfrom brickwork.core import signin\nsignin.now = lambda: float(sys.argv[1])\nsys.exit(signin.code_wait())\n'
    assert child(tmp_path, seen, str(clock[0])).wait(timeout=60) == 8

    before = (tmp_path / 'sign-in.json').read_bytes()
    assert signin.check_code(code_at(key, clock), 'right') is False
    assert signin.check_code(NOBODY, 'guess') is False
    assert (tmp_path / 'sign-in.json').read_bytes() == before and 'right' not in throttle.LOGIN.clients
    held = stored(tmp_path)['second_factor']
    assert signin.check_code(codes[0], 'a') is True
    after = stored(tmp_path)['second_factor']
    assert (after['wrong'], after['blocked_until']) == (held['wrong'], held['blocked_until'])

    clock[0] += 8
    assert signin.check_code(code_at(key, clock), 'a') is True
    factor = stored(tmp_path)['second_factor']
    assert factor['wrong'] == 0 and factor['blocked_until'] == 0


def test_a_block_far_ahead_does_not_lock_out(clock, tmp_path):
    key, _ = turn_on(clock)
    edit(tmp_path, second_factor=dict(stored(tmp_path)['second_factor'], wrong=20, blocked_until=clock[0] + 10 ** 6))
    assert signin.code_wait() == 0
    assert signin.check_code(wrong_code(key, clock), 'a') is False
    assert signin.code_wait() == 300
    edit(tmp_path, second_factor=dict(stored(tmp_path)['second_factor'], blocked_until=clock[0] + 10 ** 6))
    assert signin.check_code(code_at(key, clock), 'b') is True


def test_the_count_per_address(clock, monkeypatch):
    monkeypatch.setenv('BW_LOGIN_MAX_FAILURES', '2')
    monkeypatch.setattr(throttle.LOGIN, 'clock', lambda: 1000.0)
    _, codes = turn_on(clock)
    for _ in range(2):
        assert signin.check_code(NOBODY, 'a') is False
    assert throttle.LOGIN.wait('a') > 0
    assert signin.check_code(codes[0], 'a') is False
    assert signin.recovery_codes_left() == 10
    assert signin.check_code(codes[0], 'b') is True


@pytest.mark.parametrize('lost', ['removed', 'changed'])
def test_a_lost_key_refuses_authenticator_codes(clock, tmp_path, monkeypatch, lost):
    key, codes = turn_on(clock)
    if lost == 'removed':
        (tmp_path / 'secret.key').unlink()
    else:
        monkeypatch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
    before = (tmp_path / 'sign-in.json').read_bytes()
    with pytest.raises(signin.SecondFactorError, match='BW_SECRET_KEY'):
        signin.check_code(code_at(key, clock), 'a')
    with pytest.raises(signin.SecondFactorError, match=re.escape(signin.ALREADY_ON)):
        signin.begin_set_up()
    assert signin.second_factor_on() and (tmp_path / 'sign-in.json').read_bytes() == before
    assert not throttle.LOGIN.clients
    assert lost == 'changed' or not (tmp_path / 'secret.key').exists()
    assert signin.check_code(codes[0], 'a') is True


@pytest.mark.parametrize('lost', ['removed', 'changed'])
def test_a_lost_key_with_only_a_pending_set_up(clock, tmp_path, monkeypatch, lost):
    key = base64.b32decode(signin.begin_set_up().secret)
    if lost == 'removed':
        (tmp_path / 'secret.key').unlink()
    else:
        monkeypatch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
    before = (tmp_path / 'sign-in.json').read_bytes()
    for call in (signin.pending_set_up, lambda: signin.confirm_set_up(code_at(key, clock)),
                 lambda: signin.confirm_set_up(code_at(key, clock), allowed=False)):
        with pytest.raises(signin.SecondFactorError, match='BW_SECRET_KEY'):
            call()
    assert (tmp_path / 'sign-in.json').read_bytes() == before
    assert lost == 'changed' or not (tmp_path / 'secret.key').exists()
    with monkeypatch.context() as patch:
        patch.setenv('BW_SECRET_KEY', 'not-a-key')
        with pytest.raises(signin.SecondFactorError, match='BW_SECRET_KEY'):
            signin.begin_set_up()
    assert (tmp_path / 'sign-in.json').read_bytes() == before
    if lost == 'removed':
        key = base64.b32decode(signin.begin_set_up().secret)
        assert signin.confirm_set_up(code_at(key, clock))


def test_no_set_up_without_a_usable_key(monkeypatch):
    monkeypatch.setenv('BW_SECRET_KEY', 'not-a-key')
    with pytest.raises(signin.SecondFactorError, match='BW_SECRET_KEY'):
        signin.begin_set_up()
    assert signin.pending_set_up() is None


def test_a_failing_write_uses_no_code_up(clock, monkeypatch):
    key, codes = turn_on(clock)

    def fail(path, data):
        raise OSError('synthetic')

    for code in (code_at(key, clock), codes[0]):
        with monkeypatch.context() as patch:
            patch.setattr(signin, '_publish', fail)
            with pytest.raises(OSError):
                signin.check_code(code, 'a')
        assert signin.check_code(code, 'a') is True


def refused_as_not_saved(*calls):
    for call in calls:
        with pytest.raises(signin.SecondFactorError) as caught:
            call()
        assert str(caught.value) == signin.NOT_SAVED and caught.value.__suppress_context__


@pytest.mark.parametrize('lock', ['present', 'removed'])
def test_an_unwritable_folder(clock, tmp_path, lock):
    path = tmp_path / 'sign-in.json'

    def unwritable(check):
        before = path.read_bytes()
        if lock == 'removed':
            (tmp_path / 'sign-in.lock').unlink()
        tmp_path.chmod(0o500)
        try:
            check()
        finally:
            tmp_path.chmod(0o700)
        assert path.read_bytes() == before

    key = base64.b32decode(signin.begin_set_up().secret)
    unwritable(lambda: refused_as_not_saved(signin.begin_set_up, lambda: signin.confirm_set_up(code_at(key, clock))))
    codes = signin.confirm_set_up(code_at(key, clock, -1))

    def with_a_factor():
        refused_as_not_saved(signin.new_recovery_codes, signin.remove_second_factor)
        for code in (code_at(key, clock), codes[0]):
            with pytest.raises(OSError):
                signin.check_code(code, 'a')

    unwritable(with_a_factor)


def test_a_failing_publish_gives_the_fixed_text(clock, tmp_path, monkeypatch):
    def fail(path, data):
        raise OSError('synthetic')

    def failing(*calls):
        before = (tmp_path / 'sign-in.json').read_bytes()
        with monkeypatch.context() as patch:
            patch.setattr(signin, '_publish', fail)
            refused_as_not_saved(*calls)
        assert (tmp_path / 'sign-in.json').read_bytes() == before

    key = base64.b32decode(signin.begin_set_up().secret)
    failing(signin.begin_set_up, lambda: signin.confirm_set_up(code_at(key, clock)))
    assert signin.confirm_set_up(code_at(key, clock))
    failing(signin.new_recovery_codes, signin.remove_second_factor)


def test_removal_without_a_file_makes_none(tmp_path):
    signin.remove_second_factor()
    assert not (tmp_path / 'sign-in.json').exists()


def test_no_new_recovery_codes_while_switched_off(clock, monkeypatch):
    _, codes = turn_on(clock)
    monkeypatch.setenv('BW_SECOND_FACTOR', 'off')
    with pytest.raises(signin.SecondFactorError, match=re.escape(signin.SWITCHED_OFF)):
        signin.new_recovery_codes()
    assert signin.recovery_codes_left() == 10 and signin.check_code(codes[0], 'a') is True


@pytest.mark.parametrize('how', ['raises', 'killed'])
def test_off_when_the_new_file_is_not_written(tmp_path, monkeypatch, caplog, how):
    epoch = signin.state()['epoch']
    assert signin.session_ok(None, None) is True
    (tmp_path / 'sign-in.json').write_bytes(b'damaged content')
    monkeypatch.setenv('BW_SECOND_FACTOR', 'off')

    def fail(path, data):
        raise OSError('synthetic')

    if how == 'raises':
        with monkeypatch.context() as patch:
            patch.setattr(signin, '_publish', fail)
            signin.apply_off_setting()
        assert 'sign-in.json.damaged' in caplog.text and 'a new one could not be written' in caplog.text
        assert 'could not be applied' not in caplog.text
    else:
        code = ('import os\n'
                'from brickwork.core import signin\n'
                'signin._publish = lambda path, data: os._exit(9)\n'
                'signin.apply_off_setting()\n')
        assert child(tmp_path, code).wait(timeout=60) == 9
    assert (tmp_path / 'sign-in.json.damaged').read_bytes() == b'damaged content'
    assert signin.state()['legacy_until'] == 0
    assert signin.session_ok(epoch, signin.now()) is False and signin.session_ok(None, None) is False
    assert stored(tmp_path)['legacy_until'] == 0


def test_off_when_the_file_vanishes_before_the_lock(tmp_path, monkeypatch, caplog):
    (tmp_path / 'sign-in.json').write_bytes(b'damaged content')
    monkeypatch.setenv('BW_SECOND_FACTOR', 'off')
    real = signin._write

    def vanishing(path, *args, **kwargs):
        path.unlink()
        return real(path, *args, **kwargs)

    monkeypatch.setattr(signin, '_write', vanishing)
    signin.apply_off_setting()
    assert 'set aside' not in caplog.text and not (tmp_path / 'sign-in.json').exists()


def test_off_keeps_earlier_damaged_files(tmp_path, monkeypatch, caplog):
    (tmp_path / 'sign-in.json.damaged').write_bytes(b'older')
    monkeypatch.setenv('BW_SECOND_FACTOR', 'off')
    for number in (2, 3):
        caplog.clear()
        (tmp_path / 'sign-in.json').write_bytes(b'damaged %d' % number)
        signin.apply_off_setting()
        assert (tmp_path / f'sign-in.json.damaged-{number}').read_bytes() == b'damaged %d' % number
        assert f'set aside as sign-in.json.damaged-{number} ' in caplog.text
    assert (tmp_path / 'sign-in.json.damaged').read_bytes() == b'older'


def test_read_only_and_already_on(clock, monkeypatch):
    key, _ = turn_on(clock)
    with pytest.raises(signin.SecondFactorError):
        signin.begin_set_up()
    monkeypatch.setenv('BW_READ_ONLY', '1')
    for call in (signin.begin_set_up, lambda: signin.confirm_set_up('123456'), signin.new_recovery_codes, signin.remove_second_factor):
        with pytest.raises(errors.ReadOnlyInstance):
            call()
    assert signin.check_code(code_at(key, clock), 'a') is True


def test_off_removes_the_factor_once(apps, clock, monkeypatch, caplog):  # noqa: F811
    web = with_page(apps('toni'))
    key, _ = turn_on(clock)
    client = login(web)
    assert client.get('/login/code').status_code == 200    # the page makes the token
    with client.session_transaction() as session:
        token = session['bw_add_csrf']
    clock[0] += 30
    assert client.post('/login/code', data={'csrf_token': token, 'code': code_at(key, clock)}).status_code == 302
    other = copied(web, client)

    monkeypatch.setenv('BW_SECOND_FACTOR', 'no')
    apps('toni')
    assert signin.second_factor_on() and signed_in(client)
    assert any(r.levelno == logging.WARNING and 'BW_SECOND_FACTOR' in r.getMessage() for r in caplog.records)

    monkeypatch.setenv('BW_SECOND_FACTOR', ' OFF ')
    apps('toni')
    assert not signin.second_factor_on() and not signed_in(client) and not signed_in(other)
    epoch = signin.state()['epoch']
    apps('toni')
    assert signin.state()['epoch'] == epoch
    for call in (signin.begin_set_up, lambda: signin.confirm_set_up('123456')):
        with pytest.raises(signin.SecondFactorError):
            call()


def test_off_without_a_file_makes_none(tmp_path, monkeypatch):
    monkeypatch.setenv('BW_SECOND_FACTOR', 'off')
    signin.apply_off_setting()
    assert not list(tmp_path.glob('sign-in*'))


def test_off_with_only_a_pending_set_up_keeps_the_sessions(apps, monkeypatch):  # noqa: F811
    apps('toni')
    signin.begin_set_up()
    epoch = signin.state()['epoch']
    monkeypatch.setenv('BW_SECOND_FACTOR', 'off')
    apps('toni')
    assert signin.pending_set_up() is None and signin.state()['epoch'] == epoch


def test_off_sets_a_damaged_file_aside(apps, tmp_path, monkeypatch):  # noqa: F811
    web = with_page(apps('toni'))
    client = login(web)
    (tmp_path / 'sign-in.json').write_bytes(b'damaged content')
    monkeypatch.setenv('BW_SECOND_FACTOR', 'off')
    apps('toni')
    assert (tmp_path / 'sign-in.json.damaged').read_bytes() == b'damaged content'
    assert stored(tmp_path)['legacy_until'] == 0 and not signed_in(client)
    assert signed_in(login(web))


def test_two_processes_apply_off_once(clock, tmp_path, monkeypatch):
    turn_on(clock)
    epoch = signin.state()['epoch']
    monkeypatch.setenv('BW_SECOND_FACTOR', 'off')
    code = ('import os, sys, time\n'
            'from brickwork.core import signin\n'
            'while not os.path.exists(sys.argv[1]):\n'
            '    time.sleep(0.01)\n'
            'signin.apply_off_setting()\n'
            'open(sys.argv[2], "w").write(signin.state()["epoch"])\n')
    go = tmp_path / 'go'
    processes = [child(tmp_path, code, str(go), str(tmp_path / f'seen-{number}')) for number in range(2)]
    time.sleep(1)
    go.touch()
    assert [process.wait(timeout=60) for process in processes] == [0, 0]
    after = stored(tmp_path)
    assert after['epoch'] != epoch and 'second_factor' not in after
    assert {(tmp_path / f'seen-{number}').read_text() for number in range(2)} == {after['epoch']}


FACTOR = {'secret': 'x', 'last_step': 0, 'recovery': ['0' * 64], 'wrong': 0, 'blocked_until': 0}
BAD = [('second_factor', None), ('second_factor', []), ('second_factor', {}), ('pending_factor', None), ('pending_factor', {'secret': ''}),
       *[('second_factor', dict(FACTOR, **{name: value})) for name, value in (
           ('secret', ''), ('secret', 5), ('secret', '\u00e9'), ('last_step', True), ('last_step', -1), ('last_step', 1.5),
           ('last_step', 10 ** 12), ('wrong', '1'), ('wrong', False), ('blocked_until', float('nan')), ('blocked_until', True),
           ('blocked_until', -1), ('recovery', 'x'), ('recovery', [5]), ('recovery', ['A' * 64]), ('recovery', ['0' * 63]))]]
TRIES = {'wrong': 0, 'blocked_until': 0}
BAD += [('confirm_tries', value) for value in (None, [], {}, 5, 'x', {'wrong': 0}, {'blocked_until': 0})]
BAD += [('confirm_tries', dict(TRIES, **{name: value})) for name, value in (
    ('wrong', '1'), ('wrong', False), ('wrong', -1), ('wrong', 1.5), ('wrong', 10 ** 12), ('blocked_until', float('nan')),
    ('blocked_until', True), ('blocked_until', -1), ('blocked_until', '0'), ('blocked_until', 10 ** 12))]


@pytest.mark.parametrize('name,value', BAD, ids=range(len(BAD)))
def test_damaged_second_factor_values_refuse_everything(tmp_path, name, value):
    epoch = signin.state()['epoch']
    edit(tmp_path, **{name: value})
    for _ in range(2):  # the second time from the cache
        with pytest.raises(signin.DamagedFileError):
            signin.second_factor_on()
    assert signin.check_code(NOBODY, 'a') is False
    assert signin.session_ok(epoch, signin.now()) is False
    with pytest.raises(signin.SignInFileError):
        signin.begin_set_up()


def test_a_file_without_the_new_keys_is_good(tmp_path):
    (tmp_path / 'sign-in.json').write_text(json.dumps(
        {'version': 1, 'logins': {'admin': {'epoch': 'x', 'epoch_changed': False, 'legacy_until': 0}}}))
    assert signin.second_factor_on() is False and signin.code_wait() == 0 and signin.recovery_codes_left() == 0
    assert signin.confirm_wait() == 0
    assert signin.session_ok('x', signin.now()) is True


def test_the_count_of_the_signed_in_pages(clock, tmp_path):
    key, codes = turn_on(clock)
    clock[0] += 300
    assert 'confirm_tries' not in stored(tmp_path) and signin.confirm_wait() == 0
    assert signin.check_code(wrong_code(key, clock), 'a', signed_in=True) is False
    assert stored(tmp_path)['confirm_tries']['wrong'] == 1 and stored(tmp_path)['second_factor']['wrong'] == 0
    assert signin.check_code(codes[0], 'a', signed_in=True) is True
    assert stored(tmp_path)['confirm_tries']['wrong'] == 1
    assert signin.check_code(code_at(key, clock), 'a', signed_in=True) is True
    assert 'confirm_tries' not in stored(tmp_path)

    held = {'wrong': 8, 'blocked_until': clock[0] + 100}
    edit(tmp_path, confirm_tries=held)
    assert signin.confirm_wait() == 100 and signin.code_wait() == 0
    assert signin.check_code(code_at(key, clock, 1), 'a', signed_in=True) is False
    assert signin.check_code(code_at(key, clock, 1), 'a') is True
    assert stored(tmp_path)['confirm_tries'] == held


def test_a_refused_set_up_counts(clock, tmp_path):
    key = base64.b32decode(signin.begin_set_up().secret)
    for number, code in enumerate((code_at(key, clock), NOBODY, '', wrong_code(key, clock), code_at(key, clock)), 1):
        assert signin.confirm_set_up(code, allowed=False) is None
        assert stored(tmp_path)['confirm_tries']['wrong'] == number and not signin.second_factor_on()
    assert signin.confirm_wait() == 1
    before = (tmp_path / 'sign-in.json').read_bytes()
    assert signin.confirm_set_up(code_at(key, clock)) is None
    assert (tmp_path / 'sign-in.json').read_bytes() == before
    signin.begin_set_up()
    assert stored(tmp_path)['confirm_tries']['wrong'] == 5


@pytest.mark.parametrize('how', ['remove', 'off'])
@pytest.mark.parametrize('held', ['factor', 'pending'])
def test_removal_drops_the_count_of_the_signed_in_pages(clock, tmp_path, monkeypatch, how, held):
    if held == 'factor':
        turn_on(clock)
    else:
        signin.begin_set_up()
    edit(tmp_path, confirm_tries={'wrong': 8, 'blocked_until': clock[0] + 100})
    if how == 'off':
        monkeypatch.setenv('BW_SECOND_FACTOR', 'off')
        signin.apply_off_setting()
    else:
        signin.remove_second_factor()
    assert not {'second_factor', 'pending_factor', 'confirm_tries'} & set(stored(tmp_path))


def test_a_count_alone_is_left_as_it_is(tmp_path, monkeypatch):
    epoch = signin.state()['epoch']
    edit(tmp_path, confirm_tries={'wrong': 3, 'blocked_until': 0})
    before = (tmp_path / 'sign-in.json').read_bytes()
    signin.remove_second_factor()
    monkeypatch.setenv('BW_SECOND_FACTOR', 'off')
    signin.apply_off_setting()
    assert (tmp_path / 'sign-in.json').read_bytes() == before and signin.state()['epoch'] == epoch


def test_nothing_secret_is_logged_or_raised(clock, tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    set_up = signin.begin_set_up()
    key = base64.b32decode(set_up.secret)
    assert signin.confirm_set_up(wrong_code(key, clock)) is None
    used = [code_at(key, clock, -1), code_at(key, clock), wrong_code(key, clock)]
    codes = signin.confirm_set_up(used[0])
    assert signin.check_code(used[2], 'a') is False
    assert signin.check_code(used[1], 'a') is True
    assert signin.check_code(codes[0], 'a') is True
    codes += signin.new_recovery_codes()
    factor = stored(tmp_path)['second_factor']
    raised = []
    with monkeypatch.context() as patch:
        patch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
        try:
            signin.check_code(code_at(key, clock, 1), 'a')
        except signin.SecondFactorError as exc:
            raised.append(''.join(traceback.format_exception(exc)))
    monkeypatch.setenv('BW_SECOND_FACTOR', 'off')
    signin.apply_off_setting()
    (tmp_path / 'sign-in.json').write_text(f'damaged {factor["secret"]}')
    try:
        signin.state()
    except signin.DamagedFileError as exc:
        raised.append(''.join(traceback.format_exception(exc)))
    signin.apply_off_setting()
    assert len(raised) == 2
    text = caplog.text + ''.join(raised)
    hidden = [set_up.secret, set_up.address, factor['secret'], *factor['recovery'], *used, *codes,
              *[code.replace('-', '') for code in codes]]
    assert not [value for value in hidden if value in text]
    assert set_up.secret not in repr(set_up)


def test_waits_of_check_code_and_confirm_set_up(clock, tmp_path, monkeypatch):
    monkeypatch.setattr(throttle.LOGIN, 'clock', lambda: 1000.0)
    key = base64.b32decode(signin.begin_set_up().secret)

    waits = {}
    assert signin.confirm_set_up(wrong_code(key, clock), waits=waits) is None and waits == {}
    edit(tmp_path, confirm_tries={'wrong': 8, 'blocked_until': clock[0] + 100})
    waits = {}
    assert signin.confirm_set_up(code_at(key, clock), waits=waits) is None and waits == {'codes': 100}
    assert signin.confirm_set_up(code_at(key, clock)) is None
    clock[0] += 100
    waits = {}
    codes = signin.confirm_set_up(code_at(key, clock, -1), waits=waits)
    assert codes and waits == {}

    clock[0] += 300
    waits = {}
    assert signin.check_code(wrong_code(key, clock), 'a', waits=waits) is False and waits == {}
    waits = {}
    assert signin.check_code(NOBODY, 'a', waits=waits) is False and waits == {}
    waits = {}
    assert signin.check_code(code_at(key, clock), 'a', waits=waits) is True and waits == {}

    edit(tmp_path, second_factor=dict(stored(tmp_path)['second_factor'], wrong=8, blocked_until=clock[0] + 100))
    waits = {}
    assert signin.check_code(code_at(key, clock, 1), 'a', waits=waits) is False and waits == {'codes': 100}
    assert signin.check_code(code_at(key, clock, 1), 'a') is False

    edit(tmp_path, confirm_tries={'wrong': 8, 'blocked_until': clock[0] + 75})
    waits = {}
    assert signin.check_code(code_at(key, clock, 1), 'a', signed_in=True, waits=waits) is False and waits == {'codes': 75}
    assert signin.check_code(code_at(key, clock, 1), 'a', signed_in=True) is False

    for _ in range(5):
        throttle.LOGIN.fail('a')
    assert throttle.LOGIN.wait('a') == 1
    for code in (code_at(key, clock, 1), codes[0]):
        waits = {}
        assert signin.check_code(code, 'a', waits=waits) is False and waits == {'address': 1}
        assert signin.check_code(code, 'a') is False

    throttle.LOGIN.clients.clear()
    clock[0] += 100
    waits = {}
    assert signin.check_code(codes[0], 'a', waits=waits) is True and waits == {}
