"""#2039: the second factor in the browser: the two steps of a sign-in, "Sign-in and devices" and "Confirm it is you"."""
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import logging
import re
import sqlite3
import sys
import threading

from bs4 import BeautifulSoup
from cryptography.fernet import Fernet
import pytest
from starlette.testclient import TestClient

from brickwork.core import labels, signin, throttle, tokens
from brickwork.core.connect import connect
from brickwork.core.mcp.server import http_app
from brickwork.core.pipeline import database_path
from brickwork.web.auth import confirmed
from tests.api2 import BOOTSTRAP, write
from tests.app4 import app4, pair  # noqa: F401 (fixtures)
from tests.test_auth_guard import concrete, PUBLIC_ENDPOINTS
from tests.test_second_factor import clock, code_at, edit, NOBODY, stored, turn_on, with_page, wrong_code  # noqa: F401
from tests.test_signin_sessions import copied, signed_in
from tests.web_fixtures import app, apps, logged_in  # noqa: F401

PASSWORD = 'synthetic-password'
MODULE = 'brickwork.web.second_factor_views'
EVIL = ['//evil.example', '/\\evil.example', '\\\\evil.example', 'https://evil.example', '/\t/evil.example', 'javascript:alert(1)']
GOOD = ['/collection/sets?x=1', '/%0a']


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in ('BW_SECRET_KEY', 'BW_SECOND_FACTOR', 'BW_READ_ONLY', 'BW_LOGIN_MAX_FAILURES', 'BW_LOGIN_MAX_DELAY'):
        monkeypatch.delenv(name, raising=False)
    # A standing clock: a wait of one second must not run out in the middle of a test.
    monkeypatch.setattr(throttle.LOGIN, 'clock', lambda: 1000.0)
    throttle.LOGIN.clients.clear()
    yield
    throttle.LOGIN.clients.clear()


def token(client):
    with client.session_transaction() as session:
        session.setdefault('bw_add_csrf', 'synthetic-token')
        return session['bw_add_csrf']


def post(client, path, headers=None, query=None, **data):
    data.setdefault('csrf_token', token(client))
    return client.post(path, data=data, headers=headers, query_string=query)


def values(client):
    with client.session_transaction() as session:
        return dict(session)


def password_step(app, client=None, **query):  # noqa: F811
    client = client or app.test_client()
    response = client.post('/login', data={'password': PASSWORD}, query_string=query)
    assert response.status_code == 302 and '/login/code' in response.location
    return client


def next_code(key, clock):  # noqa: F811
    """A code of a step that was not used yet."""
    clock[0] += 30
    return code_at(key, clock)


def full(app, clock, key):  # noqa: F811
    client = password_step(app)
    assert post(client, '/login/code', code=next_code(key, clock)).status_code == 302
    return client


def plain(app):  # noqa: F811
    client = app.test_client()
    assert client.post('/login', data={'password': PASSWORD}).status_code == 302
    return client


def soup(response):
    return BeautifulSoup(response.get_data(as_text=True), 'html.parser')


def block(response):
    return str(soup(response).select_one('.bw-signin'))


def shown_codes(response):
    return [item.get_text() for item in soup(response).select('.bw-signin-codes code')]


def posts_of_the_module(app):  # noqa: F811
    return sorted(rule.rule for rule in app.url_map.iter_rules()
                  if 'POST' in rule.methods and app.view_functions[rule.endpoint].__module__ == MODULE)


def data_file(tmp_path):
    return (tmp_path / 'sign-in.json').read_bytes()


def database_content(path):
    connection = sqlite3.connect(path)
    try:
        return list(connection.iterdump())
    finally:
        connection.close()


def test_the_password_alone_opens_nothing(app4, clock, tmp_path, monkeypatch):  # noqa: F811
    with_page(app4)
    app4.config['PROPAGATE_EXCEPTIONS'] = False
    key, _ = turn_on(clock)
    before = full(app4, clock, key)
    assert signed_in(before)
    password_step(app4, before)
    assert not signed_in(before)

    half, anonymous = password_step(app4), app4.test_client()
    database = database_path()
    assert database.is_file()
    with closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='api_token'").fetchone()
    kept = database_content(database), data_file(tmp_path)
    checked, open_routes, files = 0, [], 0
    for rule in app4.url_map.iter_rules():
        if rule.endpoint in PUBLIC_ENDPOINTS | {'whoami'} or rule.rule.startswith(('/api/', '/mcp')):
            continue
        for method in sorted(rule.methods - {'HEAD', 'OPTIONS'}):
            response = half.open(concrete(rule), method=method)
            checked += 1
            files += rule.endpoint in ('web.bw_image', 'web.bw_instruction_download')
            if not (response.status_code == 401 or response.status_code == 302 and '/login' in response.location):
                open_routes.append((method, rule.rule, response.status_code))
    assert checked > 40 and files and not open_routes, 'OPEN: ' + repr(open_routes)
    reads = [rule for rule in app4.url_map.iter_rules() if rule.rule.startswith('/api/') and 'GET' in rule.methods]
    assert any(rule.rule.startswith('/api/v2/') for rule in reads) and any(rule.rule.startswith('/api/v1') for rule in reads)
    for rule in reads:
        answers = []
        for client in (anonymous, half):
            throttle.API.clients.clear()
            answers.append(client.get(concrete(rule)).status_code)
        assert answers[0] == answers[1], rule.rule
    assert (database_content(database), data_file(tmp_path)) == kept
    assert not signed_in(half)

    # With the API open, the cookie of the half state writes nothing there and nothing over MCP.
    monkeypatch.setenv('BW_API_TOKEN', BOOTSTRAP)
    with closing(connect(database)) as db:
        event = tokens.revoke(db, tokens.create(db, 'synthetic-old', ['read'])[0]['token']['id'])[1]
    kept = database_content(database), data_file(tmp_path)
    throttle.API.clients.clear()
    request = dict(body={'name': 'synthetic-half', 'scopes': ['read']}, key='k-synthetic-half')
    assert write(half, '/tokens', token=None, **request).status_code == 401
    name = app4.config['SESSION_COOKIE_NAME']
    call = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'undo_event', 'arguments': {'event_id': event}}}
    with TestClient(http_app(app4, allow_write=True)) as mcp:
        headers = {'Accept': 'application/json, text/event-stream', 'Cookie': f'{name}={half.get_cookie(name).value}'}
        assert mcp.post('/mcp', headers=headers, json=call).status_code == 401
    assert (database_content(database), data_file(tmp_path)) == kept

    # The watch works: the same request with the bearer token changes what is compared.
    throttle.API.clients.clear()
    assert write(half, '/tokens', **request).status_code in (200, 201)
    assert database_content(database) != kept[0]


def test_the_half_state_ends(app, clock):  # noqa: F811
    with_page(app)
    key, _ = turn_on(clock)

    def gone(client):
        response = client.get('/login/code')
        return response.status_code == 302 and response.location.endswith('/login') and 'bw_half' not in values(client)

    client = password_step(app)
    clock[0] += 299
    assert client.get('/login/code').status_code == 200
    clock[0] += 2
    assert gone(client)

    client = password_step(app)
    signin.sign_out_everywhere()
    assert gone(client)

    client = password_step(app)
    app.config['AUTHENTICATION_PASSWORD'] = 'another-password'
    assert gone(client)
    app.config['AUTHENTICATION_PASSWORD'] = PASSWORD

    client = password_step(app)
    good = values(client)['bw_half']
    for bad in ('x', [], {}, dict(good, at=str(good['at'])), dict(good, at=good['at'] + 60), dict(good, at=True), dict(good, at=10 ** 400),
                dict(good, password=1), dict(good, password='x'), dict(good, epoch=None), dict(good, epoch='x')):
        with client.session_transaction() as session:
            session['bw_half'] = bad
        assert gone(client), bad

    client, other = password_step(app), app.test_client()
    code = next_code(key, clock)
    response = post(other, '/login/code', code=code)
    assert response.status_code == 302 and response.location.endswith('/login') and not signed_in(other)
    cookie = client.get_cookie(app.config['SESSION_COOKIE_NAME']).value
    held = str(app.session_interface.get_signing_serializer(app).loads(cookie))
    assert PASSWORD not in held and base64.b32encode(key).decode() not in held
    assert post(client, '/login/code', code=code).status_code == 302 and signed_in(client)


def test_a_sign_in_gets_a_new_session_id_and_token(app, clock):  # noqa: F811
    with_page(app)
    key, _ = turn_on(clock)
    seen = []
    client = app.test_client()
    for _ in range(2):
        password_step(app, client)
        with client.session_transaction() as session:
            session['bw_session'], session['bw_add_csrf'] = 'before', 'token-before'
        assert post(client, '/login/code', code=next_code(key, clock)).status_code == 302 and signed_in(client)
        client.get('/manage/sign-in')
        now = values(client)
        assert now['bw_session'] != 'before' and now['bw_add_csrf'] != 'token-before' and 'bw_half' not in now
        seen.append(now['bw_session'])
    assert len(set(seen)) == 2


def test_a_right_password_alone_does_not_reset_the_count(app, clock):  # noqa: F811
    key, _ = turn_on(clock)
    for _ in range(2):
        app.test_client().post('/login', data={'password': 'wrong'})
    statuses = []
    for _ in range(3):
        client = password_step(app)
        statuses.append(post(client, '/login/code', code=wrong_code(key, clock)).status_code)
    assert statuses == [200, 200, 429] and throttle.LOGIN.clients['127.0.0.1'][0] == 5
    assert app.test_client().post('/login', data={'password': PASSWORD}).status_code == 429
    response = post(client, '/login/code', code=next_code(key, clock))
    assert response.status_code == 429 and 'Too many attempts' in response.get_data(as_text=True)


def test_without_a_second_factor_the_password_resets_the_count(app):  # noqa: F811
    with_page(app)
    for _ in range(2):
        app.test_client().post('/login', data={'password': 'wrong'})
    assert signed_in(plain(app)) and not throttle.LOGIN.clients


def test_codes_work_once(app, clock, tmp_path):  # noqa: F811
    with_page(app)
    key, codes = turn_on(clock)
    first, second = password_step(app), password_step(app)
    code = next_code(key, clock)
    assert post(first, '/login/code', code=code).status_code == 302
    response = post(second, '/login/code', code=code)
    assert response.status_code == 200 and 'or it was used before' in response.get_data(as_text=True) and not signed_in(second)

    form = soup(second.get('/login/code?recovery=1&next=/x'))
    assert form.select_one('label[for=code]').get_text() == 'Recovery code' and not form.select_one('#code').has_attr('inputmode')
    assert 'recovery=1' in form.select_one('.bw-signin form')['action'] and 'next=' in form.select_one('.bw-signin form')['action']
    assert post(second, '/login/code', query={'recovery': 1}, code=codes[0]).status_code == 302 and signed_in(second)
    third = password_step(app)
    assert post(third, '/login/code', query={'recovery': 1}, code=codes[0]).status_code == 200 and not signed_in(third)

    edit(tmp_path, second_factor=dict(stored(tmp_path)['second_factor'], wrong=8, blocked_until=clock[0] + 100))
    response = post(third, '/login/code', code=code_at(key, clock, 1))
    assert response.status_code == 429 and 'Try again in 100 s.' in response.get_data(as_text=True)
    assert post(third, '/login/code', code=codes[1]).status_code == 302 and signed_in(third)


def set_up_key(client):
    assert post(client, '/manage/sign-in/start').location.endswith('/manage/sign-in/set-up')
    return base64.b32decode(signin.pending_set_up().secret)


def test_wrong_password_and_wrong_code_look_the_same(app, clock, tmp_path):  # noqa: F811
    client = plain(app)
    key = set_up_key(client)

    def same(path, login, **extra):
        before, seen = data_file(tmp_path), []
        for password, code in (('wrong', next_code(key, clock)), (PASSWORD, wrong_code(key, clock))):
            restore(tmp_path, before)
            throttle.LOGIN.clients.clear()
            response = post(client, path, password=password, code=code, **extra)
            assert response.status_code == 200 and 'Not confirmed' in block(response)
            seen.append((block(response), throttle.LOGIN.clients['127.0.0.1'][0], counts(tmp_path)))
        assert seen[0] == seen[1]
        tries, wrong = seen[0][2]
        assert seen[0][1] == 1 and tries['wrong'] == 1 and wrong == login
        restore(tmp_path, before)

    same('/manage/sign-in/set-up', None)
    assert not signin.second_factor_on()
    assert signin.confirm_set_up(code_at(key, clock, -1))
    client = full(app, clock, key)
    for action in ('new-codes', 'turn-off'):
        same('/manage/sign-in', 0, action=action)
        assert signin.second_factor_on() and signin.recovery_codes_left() == 10
    same('/manage/confirm', 0)
    assert 'bw_confirmed' not in values(client)


def test_set_up(app, clock):  # noqa: F811
    with_page(app)
    client, other = plain(app), plain(app)
    key = set_up_key(client)
    assert client.get('/manage/sign-in/set-up').status_code == 200
    for password, code in (('wrong', code_at(key, clock)), (PASSWORD, wrong_code(key, clock))):
        assert post(client, '/manage/sign-in/set-up', password=password, code=code).status_code == 200
        assert not signin.second_factor_on() and signed_in(other)

    data = dict(password=PASSWORD, code=code_at(key, clock))
    response = post(client, '/manage/sign-in/set-up', **data)
    codes = shown_codes(response)
    assert response.status_code == 200 and len(codes) == 10 and 'Second factor is on' in response.get_data(as_text=True)
    assert signin.second_factor_on() and signed_in(client) and not signed_in(other)
    back = soup(response).select_one('a.bw-back')
    assert back['href'] == '/manage/sign-in' and 'Sign-in and devices' in back.get_text()
    again = post(client, '/manage/sign-in/set-up', **data)
    assert again.status_code == 302 and again.location.endswith('/manage/sign-in')
    assert client.get('/manage/sign-in/set-up').status_code == 302
    for path in ('/manage/sign-in', '/manage/sign-in/set-up'):
        page = client.get(path, follow_redirects=True).get_data(as_text=True)
        assert not [code for code in codes if code in page]


def test_new_codes_and_turning_off(app, clock):  # noqa: F811
    with_page(app)
    key, old = turn_on(clock)
    client = full(app, clock, key)
    response = post(client, '/manage/sign-in', action='new-codes', password=PASSWORD, code=next_code(key, clock))
    new = shown_codes(response)
    assert len(new) == 10 and not set(new) & set(old) and 'The old codes no longer work.' in response.get_data(as_text=True)
    half = password_step(app)
    assert post(half, '/login/code', code=old[0]).status_code == 200 and not signed_in(half)
    assert post(half, '/login/code', code=new[0]).status_code == 302 and signed_in(half)

    for password, code in (('wrong', next_code(key, clock)), (PASSWORD, wrong_code(key, clock))):
        post(client, '/manage/sign-in', action='turn-off', password=password, code=code)
        assert signin.second_factor_on()
    response = post(client, '/manage/sign-in', action='turn-off', password=PASSWORD, code=next_code(key, clock))
    assert response.status_code == 302 and not signin.second_factor_on() and signed_in(client)
    off = client.get(response.location).get_data(as_text=True)
    assert 'The second factor is off.' in off
    assert 'With it on, a code from an authenticator app is asked too. API tokens keep working without it.' in off
    assert signed_in(plain(app))


def test_nothing_secret_leaves(app, clock, monkeypatch, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    client = plain(app)
    key = set_up_key(client)
    secret = base64.b32encode(key).decode()
    answers, errors, cookies, used = [], [], [], []

    def seen(response, by, error=False):
        answers.append(response)
        cookie = by.get_cookie(app.config['SESSION_COOKIE_NAME'])
        if cookie:
            cookies.append(str(app.session_interface.get_signing_serializer(app).loads(cookie.value)))
        if error:
            errors.append(response.get_data(as_text=True))
        return response

    def code(value):
        used.append(value)
        return value

    seen(post(client, '/manage/sign-in/set-up', password='a-wrong-password', code=code(code_at(key, clock))), client)
    response = seen(post(client, '/manage/sign-in/set-up', password=PASSWORD, code=code(code_at(key, clock, -1))), client)
    codes = shown_codes(response)
    half = app.test_client()
    seen(half.post('/login', data={'password': PASSWORD}), half)
    assert seen(post(half, '/login/code', csrf_token='x', code=code(code_at(key, clock))), half, True).status_code == 400
    assert seen(post(half, '/login/code', headers={'Sec-Fetch-Site': 'cross-site'}, code=code_at(key, clock)), half, True).status_code == 403
    seen(post(half, '/login/code', code=code(wrong_code(key, clock))), half)
    with monkeypatch.context() as patch:
        patch.setattr(signin, '_publish', lambda path, data: (_ for _ in ()).throw(OSError('synthetic')))
        assert seen(post(half, '/login/code', code=code(code_at(key, clock))), half, True).status_code == 503
        assert seen(post(client, '/manage/sign-in/sign-out-everywhere'), client, True).status_code == 503
    with monkeypatch.context() as patch:
        patch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
        assert seen(post(half, '/login/code', code=code_at(key, clock)), half, True).status_code == 503
    seen(post(half, '/login/code', code=codes[0]), half)
    assert seen(post(client, '/manage/sign-in', csrf_token='x', action='turn-off'), client, True).status_code == 400
    assert seen(post(client, '/manage/confirm', headers={'Origin': 'http://evil.example'}), client, True).status_code == 403
    for _ in range(5):
        throttle.LOGIN.fail('127.0.0.1')
    for path, data in (('/manage/confirm', {}), ('/manage/sign-in', {'action': 'turn-off'}), ('/manage/sign-in/set-up', {})):
        response = post(client, path, password=PASSWORD, code=code(code_at(key, clock, 1)), **data)
        if path != '/manage/sign-in/set-up':    # with the factor on, the set-up answers with a redirect
            assert response.status_code == 429
        seen(response, client, True)

    for response in answers:
        if response.request.path != '/login':
            assert response.headers['Cache-Control'] == 'no-store', response.request.path
    # Whole words only: six digits can be part of a time stamp or of a random id.
    everything = '\n'.join([caplog.text, *[response.headers.get('Location', '') for response in answers], *cookies, *errors])
    hidden = [PASSWORD, 'a-wrong-password', secret, *codes, *[item.replace('-', '') for item in codes], *used]
    assert not [value for value in hidden if re.search(rf'(?<![\w-]){re.escape(value)}(?![\w-])', everything)]


def test_every_post_needs_the_token_and_this_site(app, clock, tmp_path):  # noqa: F811
    with_page(app)
    key, _ = turn_on(clock)
    client, half = full(app, clock, key), password_step(app)
    routes = [(client, path) for path in posts_of_the_module(app)] + [(half, '/login/code')]
    before = data_file(tmp_path)
    for browser, path in routes:
        data = dict(action='turn-off', password=PASSWORD, code=code_at(key, clock, 1))
        token(browser)
        for sent in ({}, {'csrf_token': 'wrong'}):
            assert browser.post(path, data=dict(data, **sent)).status_code == 400, path
        headers = [{'Sec-Fetch-Site': 'cross-site'}]
        if path != '/login/code':
            headers.append({'Origin': 'http://evil.example'})
        for header in headers:
            assert post(browser, path, headers=header, **data).status_code == 403, path
        assert data_file(tmp_path) == before and signed_in(client) and not signed_in(half)
    stranger = app.test_client()
    response = stranger.post('/login', data={'password': PASSWORD}, headers={'Sec-Fetch-Site': 'cross-site'})
    assert response.status_code == 403 and 'bw_half' not in values(stranger)


def test_the_post_routes_of_the_module(app):  # noqa: F811
    routes = posts_of_the_module(app)
    assert routes == ['/manage/confirm', '/manage/sign-in', '/manage/sign-in/set-up', '/manage/sign-in/sign-out-everywhere',
                      '/manage/sign-in/start']
    anonymous = app.test_client()
    for path in routes:
        response = anonymous.post(path)
        assert response.status_code == 302 and '/login' in response.location, path
        assert response.headers['Cache-Control'] == 'no-store'


@pytest.mark.parametrize('target,expected', [(target, '/') for target in EVIL] + [(target, target) for target in GOOD])
def test_where_a_sign_in_and_a_confirmation_lead(app, clock, target, expected):  # noqa: F811
    assert app.test_client().post('/login', query_string={'next': target}, data={'password': PASSWORD}).location == expected
    key, _ = turn_on(clock)
    client = password_step(app, next=target)
    assert post(client, '/login/code', query={'next': target}, code=next_code(key, clock)).location == expected
    response = post(client, '/manage/confirm', query={'next': target}, password=PASSWORD, code=next_code(key, clock))
    assert response.location == expected


def test_read_only(apps, clock, tmp_path, monkeypatch):  # noqa: F811
    apps('toni')    # sets BW_DB_PATH before anything is written
    key, _ = turn_on(clock)
    monkeypatch.setenv('BW_READ_ONLY', '1')
    web = with_page(apps('toni'))
    client = full(web, clock, key)
    page = client.get('/manage/sign-in')
    assert 'This Brick Work is read-only: the second factor cannot be changed.' in page.get_data(as_text=True)
    assert [form['action'] for form in soup(page).select('.bw-signin form')] == ['/manage/sign-in/sign-out-everywhere']
    before = data_file(tmp_path)
    for path in ('/manage/sign-in', '/manage/sign-in/start', '/manage/sign-in/set-up'):
        assert post(client, path, action='turn-off', password=PASSWORD, code=code_at(key, clock, 1)).status_code == 403, path
    assert data_file(tmp_path) == before
    assert post(client, '/manage/confirm', password=PASSWORD, code=next_code(key, clock)).status_code == 302
    assert post(client, '/manage/sign-in/sign-out-everywhere').location.endswith('/login') and not signed_in(client)


def test_without_a_password(app):  # noqa: F811
    app.config.update(LOGIN_DISABLED=True, AUTHENTICATION_PASSWORD='')
    client = app.test_client()
    page = client.get('/manage/sign-in')
    assert page.status_code == 200 and 'BW_AUTHENTICATION_PASSWORD' in block(page) and not soup(page).select('.bw-signin form')
    for path in ('/manage/sign-in/set-up', '/manage/confirm'):
        assert client.get(path).location.endswith('/manage/sign-in')
    for path in posts_of_the_module(app):
        assert post(client, path, action='turn-off').status_code == 403, path


def test_the_confirmation(app, clock):  # noqa: F811
    app.add_url_rule('/confirmed', 'is_confirmed', lambda: 'yes' if confirmed() else 'no')
    key, _ = turn_on(clock)

    def holds(client):
        return client.get('/confirmed').data == b'yes'

    def ask(client):
        assert post(client, '/manage/confirm', password=PASSWORD, code=next_code(key, clock)).status_code == 302
        assert holds(client)

    client = full(app, clock, key)
    assert not holds(client)
    ask(client)
    clock[0] += 600 - 30
    assert holds(client)
    clock[0] += 61
    assert not holds(client)

    ask(client)
    marker = values(client)['bw_confirmed']
    client.post('/logout')
    assert not holds(client)
    password_step(app, client)
    assert post(client, '/login/code', code=next_code(key, clock)).status_code == 302 and not holds(client)
    other = full(app, clock, key)
    with other.session_transaction() as session:
        session['bw_confirmed'] = dict(marker, at=int(clock[0]))
    assert not holds(other)

    ask(other)
    kept = copied(app, other)
    signin.sign_out_everywhere()
    assert not holds(other) and not holds(kept)


def labelled(page):
    fields = [field for field in page.select('.bw-signin input') if field.get('type') != 'hidden']
    return fields and all(page.select_one(f'label[for="{field["id"]}"]') for field in fields)


def app_code_field(page, keypad):
    field = page.select_one('#code')
    shape = field.get('inputmode') == 'numeric' if keypad else not field.has_attr('inputmode')
    return field['autocomplete'] == 'one-time-code' and shape and not field.has_attr('pattern')


def linked(page, name):
    field = page.select_one(f'#{name}')
    return field['aria-invalid'] == 'true' and page.select_one(f'#{field["aria-describedby"]}[role=alert]') is not None


def test_the_html(app, clock):  # noqa: F811
    client = plain(app)
    key = set_up_key(client)
    page = soup(client.get('/manage/sign-in/set-up'))
    assert labelled(page) and app_code_field(page, keypad=True)
    assert page.select_one('.tw-light svg[role=img]')['aria-label'] == 'QR code for your authenticator app'
    assert page.select_one('.bw-signin-key').get_text().replace(' ', '') == signin.pending_set_up().secret
    page = soup(post(client, '/manage/sign-in/set-up', password='wrong', code='000000'))
    assert linked(page, 'password') and linked(page, 'code')
    response = post(client, '/manage/sign-in/set-up', password=PASSWORD, code=code_at(key, clock, -1))
    assert soup(response).select_one('[data-copy-codes]').has_attr('hidden')
    codes = shown_codes(response)

    half = password_step(app)
    page = soup(half.get('/login/code'))
    assert labelled(page) and app_code_field(page, keypad=True)
    assert linked(soup(post(half, '/login/code', code=wrong_code(key, clock))), 'code')
    assert labelled(soup(half.get('/login/code?recovery=1')))
    assert post(half, '/login/code', code=codes[0]).status_code == 302
    page = soup(half.get('/manage/sign-in'))
    assert '9 of 10 recovery codes left.' in page.get_text() and labelled(page) and app_code_field(page, keypad=False)
    assert page.select_one('.bw-signin button[name=action]')['value'] == 'new-codes'
    page = soup(half.get('/manage/confirm?reason=<i>no</i>'))
    assert labelled(page) and app_code_field(page, keypad=False) and 'This step needs your password and a code.' in page.get_text()
    assert '<i>no</i>' not in str(page)
    page = soup(post(half, '/manage/confirm', password='wrong', code='000000'))
    assert linked(page, 'password') and linked(page, 'code')


def test_a_recovery_code_confirms_and_turns_off(app, clock):  # noqa: F811
    app.add_url_rule('/confirmed', 'is_confirmed', lambda: 'yes' if confirmed() else 'no')
    key, codes = turn_on(clock)
    client = full(app, clock, key)
    assert post(client, '/manage/confirm', password=PASSWORD, code=codes[0]).status_code == 302
    assert client.get('/confirmed').data == b'yes' and signin.second_factor_on()
    response = post(client, '/manage/sign-in', action='turn-off', password=PASSWORD, code=codes[1])
    assert response.status_code == 302 and not signin.second_factor_on()


@pytest.mark.parametrize('query,expected', [({}, '/'), ({'next': '/collection/sets?x=1'}, '/collection/sets?x=1')])
def test_the_recovery_link_signs_in_without_scripts(app, clock, query, expected):  # noqa: F811
    with_page(app)
    _, codes = turn_on(clock)
    client = password_step(app, **query)
    page = soup(client.get('/login/code', query_string=query))
    link = page.find('a', string='Use a recovery code')
    form = soup(client.get(link['href'])).select_one('.bw-signin form')
    data = {'csrf_token': form.select_one('input[name=csrf_token]')['value'], 'code': codes[0]}
    response = client.post(form['action'], data=data)
    assert response.status_code == 302 and response.location == expected and signed_in(client)


def test_a_session_from_before_can_confirm(app):  # noqa: F811
    app.add_url_rule('/confirmed', 'is_confirmed', lambda: 'yes' if confirmed() else 'no')
    client = logged_in(app)
    page = soup(client.get('/manage/confirm'))
    assert page.select_one('#code') is None
    assert 'The password is wrong.' in post(client, '/manage/confirm', password='wrong').get_data(as_text=True)
    throttle.LOGIN.fail('127.0.0.1')
    assert post(client, '/manage/confirm', password=PASSWORD).status_code == 302
    assert client.get('/confirmed').data == b'yes' and throttle.LOGIN.clients


def block_app_codes(tmp_path, clock):  # noqa: F811
    edit(tmp_path, second_factor=dict(stored(tmp_path)['second_factor'], wrong=8, blocked_until=clock[0] + 100))


def set_confirm_tries(tmp_path, wrong, until=0):
    edit(tmp_path, confirm_tries={'wrong': wrong, 'blocked_until': until})


def block_confirm_tries(tmp_path, clock):  # noqa: F811
    set_confirm_tries(tmp_path, 8, clock[0] + 100)


def counts(tmp_path):
    """The count of the signed-in pages as stored, and the wrong tries of the sign-in page."""
    entry = stored(tmp_path)
    return entry.get('confirm_tries'), entry.get('second_factor', {}).get('wrong')


def restore(tmp_path, content):
    (tmp_path / 'sign-in.json').write_bytes(content)
    signin._cache = None


def restart():
    """What a restart or another worker does not have: the read file and the counts per address."""
    signin._cache = None
    throttle.LOGIN.clients.clear()


def block_this_address():
    for _ in range(5):
        throttle.LOGIN.fail('127.0.0.1')


def test_the_recovery_form_names_the_wait_of_an_app_code(app, clock, tmp_path):  # noqa: F811
    with_page(app)
    key, codes = turn_on(clock)
    half = password_step(app)
    block_app_codes(tmp_path, clock)
    response = post(half, '/login/code', query={'recovery': 1}, code=code_at(key, clock))
    text = response.get_data(as_text=True)
    assert response.status_code == 429 and 'Try again in 100 s.' in text and 'Wrong code' not in text
    response = post(half, '/login/code', query={'recovery': 1}, code=NOBODY)
    assert response.status_code == 200 and 'Wrong code' in response.get_data(as_text=True)
    assert post(half, '/login/code', query={'recovery': 1}, code=codes[0]).status_code == 302 and signed_in(half)


def seen_by_a_thief(client, tmp_path, start, times, path, **data):
    """`times` tries from the same start state (the sign-in file `start` and the failures of the address): each answer and all counts."""
    content, failures = start
    restore(tmp_path, content)
    throttle.LOGIN.clients.clear()
    for _ in range(failures):
        throttle.LOGIN.fail('127.0.0.1')
    seen = []
    for _ in range(times):
        if '127.0.0.1' in throttle.LOGIN.clients:
            throttle.LOGIN.clients['127.0.0.1'][1] = 0.0    # the address may try again; a block of app codes stays
        response = post(client, path, **data)
        seen.append((response.status_code, block(response), throttle.LOGIN.clients['127.0.0.1'][0], *counts(tmp_path)))
    return seen


def numbers(seen):
    """Of each answer: status, failures of the address, wrong tries of the signed-in pages and of the sign-in page."""
    return [(status, address, tries and tries['wrong'], login) for status, _, address, tries, login in seen]


def alike(client, tmp_path, start, times, path, first, second, **data):
    """Both series look the same; returns the one of `first`."""
    one = seen_by_a_thief(client, tmp_path, start, times, path, **first, **data)
    other = seen_by_a_thief(client, tmp_path, start, times, path, **second, **data)
    for number, (left, right) in enumerate(zip(one, other), 1):
        assert left == right, (path, number)
    return one


@pytest.mark.parametrize('path,data', [('/manage/sign-in', {'action': 'new-codes'}), ('/manage/sign-in', {'action': 'turn-off'}),
                                       ('/manage/confirm', {})])
def test_equal_answers_over_several_tries(app, clock, tmp_path, path, data):  # noqa: F811
    key, codes = turn_on(clock)
    client = full(app, clock, key)
    wrong_password = {'password': 'wrong', 'code': code_at(key, clock, 1)}    # a valid code that was not used
    wrong = {'password': PASSWORD, 'code': wrong_code(key, clock)}
    fresh = data_file(tmp_path)

    seen = alike(client, tmp_path, (fresh, 0), 6, path, wrong_password, wrong, **data)
    assert numbers(seen[3:]) == [(200, 4, 4, 0), (429, 5, 5, 0), (429, 6, 5, 0)]
    assert 'Try again in 1 s.' in seen[4][1] and 'A recovery code works now.' not in seen[4][1]

    restore(tmp_path, fresh)
    set_confirm_tries(tmp_path, 4)
    seen = alike(client, tmp_path, (data_file(tmp_path), 0), 2, path, wrong_password, wrong, **data)
    assert numbers(seen) == [(429, 1, 5, 0), (429, 2, 5, 0)]
    assert all('Try again in 1 s.' in page and 'A recovery code works now.' in page for _, page, *_ in seen)

    restore(tmp_path, fresh)
    block_confirm_tries(tmp_path, clock)
    seen = alike(client, tmp_path, (data_file(tmp_path), 4), 1, path, wrong_password, wrong, **data)
    assert numbers(seen) == [(429, 5, 8, 0)] and 'A recovery code works now.' not in seen[0][1]

    right_recovery = {'password': 'wrong', 'code': codes[0]}
    wrong_recovery = {'password': PASSWORD, 'code': NOBODY}
    seen = alike(client, tmp_path, (fresh, 0), 6, path, right_recovery, wrong_recovery, **data)
    assert numbers(seen[3:]) == [(200, 4, None, 0), (429, 5, None, 0), (429, 6, None, 0)]
    seen_by_a_thief(client, tmp_path, (fresh, 0), 6, path, **right_recovery, **data)
    assert signin.recovery_codes_left() == 10 and signin.second_factor_on()


def test_equal_answers_of_the_set_up_over_several_tries(app, clock, tmp_path):  # noqa: F811
    client = plain(app)
    key = set_up_key(client)
    wrong_password = {'password': 'wrong', 'code': code_at(key, clock)}
    wrong = {'password': PASSWORD, 'code': wrong_code(key, clock)}
    seen = alike(client, tmp_path, (data_file(tmp_path), 0), 6, '/manage/sign-in/set-up', wrong_password, wrong)
    assert numbers(seen[3:]) == [(200, 4, 4, None), (429, 5, 5, None), (429, 6, 5, None)]
    assert 'Try again in 1 s.' in seen[4][1]
    assert not signin.second_factor_on()

    set_confirm_tries(tmp_path, 4)
    seen = alike(client, tmp_path, (data_file(tmp_path), 0), 2, '/manage/sign-in/set-up', wrong_password, wrong)
    assert numbers(seen) == [(429, 1, 5, None), (429, 2, 5, None)]
    assert all('Try again in 1 s.' in page and 'A recovery code works now.' not in page for _, page, *_ in seen)
    assert not signin.second_factor_on()


@pytest.mark.parametrize('failures', [0, 4])
def test_a_code_beside_a_wrong_password_is_not_used_up(app, clock, tmp_path, failures):  # noqa: F811
    key, _ = turn_on(clock)
    client = full(app, clock, key)
    set_confirm_tries(tmp_path, failures)    # with 4, the try starts a block of one second
    code = next_code(key, clock)
    last = stored(tmp_path)['second_factor']['last_step']
    assert post(client, '/manage/confirm', password='wrong', code=code).status_code == (429 if failures else 200)
    assert stored(tmp_path)['second_factor']['last_step'] == last
    clock[0] += 1
    assert post(client, '/manage/confirm', password=PASSWORD, code=code).status_code == 302
    assert 'confirm_tries' not in stored(tmp_path)


def test_the_set_up_post_answers_alike_when_there_is_nothing_to_set_up(app, clock, tmp_path):  # noqa: F811
    def same(client):
        before = data_file(tmp_path)
        for password in ('wrong', PASSWORD):
            response = post(client, '/manage/sign-in/set-up', password=password, code='000000')
            assert response.status_code == 302 and response.location.endswith('/manage/sign-in')
        assert not throttle.LOGIN.clients and data_file(tmp_path) == before

    same(plain(app))
    key, _ = turn_on(clock)
    same(full(app, clock, key))


def test_the_set_up_page_without_the_qr_library(app, monkeypatch):  # noqa: F811
    client = plain(app)
    key = set_up_key(client)
    monkeypatch.setitem(sys.modules, 'segno', None)
    response = client.get('/manage/sign-in/set-up')
    page = soup(response)
    assert response.status_code == 200 and not page.select('.bw-signin-qr svg')
    assert page.select_one('.bw-signin-key').get_text().replace(' ', '') == base64.b32encode(key).decode()


@pytest.mark.parametrize('path,data,done', [('/manage/sign-in', {'action': 'new-codes'}, 200),
                                            ('/manage/sign-in', {'action': 'turn-off'}, 302), ('/manage/confirm', {}, 302)])
def test_blocked_app_codes_name_the_wait_and_the_recovery_code(app, clock, tmp_path, path, data, done):  # noqa: F811
    key, codes = turn_on(clock)
    client = full(app, clock, key)
    code = next_code(key, clock)
    block_confirm_tries(tmp_path, clock)
    pages = []
    for password in (PASSWORD, 'wrong'):
        response = post(client, path, password=password, code=code, **data)
        text = response.get_data(as_text=True)
        assert response.status_code == 429 and 'Try again in 100 s.' in text and 'A recovery code works now.' in text
        assert 'The password or the code is wrong.' not in text
        pages.append(block(response))
    assert pages[0] == pages[1]
    response = post(client, path, password=PASSWORD, code=codes[0], **data)
    assert response.status_code == done
    if data.get('action') == 'new-codes':
        assert len(shown_codes(response)) == 10 and not set(shown_codes(response)) & set(codes)
    elif data.get('action') == 'turn-off':
        assert not signin.second_factor_on()
    else:
        assert signin.recovery_codes_left() == 9


def fifth_try_is_refused(client, path, **data):
    for number in range(1, 6):
        response = post(client, path, password='wrong', code='000000', **data)
        assert response.status_code == (429 if number == 5 else 200), (path, number)
    text = response.get_data(as_text=True)
    assert 'Try again in 1 s.' in text and 'A recovery code works now.' not in text


def test_the_fifth_wrong_try_names_the_wait(app, clock, tmp_path):  # noqa: F811
    client = plain(app)
    fifth_try_is_refused(client, '/manage/confirm')
    throttle.LOGIN.clients.clear()
    key = set_up_key(client)
    fifth_try_is_refused(client, '/manage/sign-in/set-up')
    throttle.LOGIN.clients.clear()
    clock[0] += 1    # the block of the set-up ends
    assert signin.confirm_set_up(code_at(key, clock, -1))
    client = full(app, clock, key)
    assert 'confirm_tries' not in stored(tmp_path)
    for path, data in (('/manage/sign-in', {'action': 'new-codes'}), ('/manage/sign-in', {'action': 'turn-off'}), ('/manage/confirm', {})):
        throttle.LOGIN.clients.clear()
        set_confirm_tries(tmp_path, 0)
        fifth_try_is_refused(client, path, **data)
        assert counts(tmp_path)[1] == 0


def test_a_blocked_address_cannot_use_a_recovery_code(app, clock):  # noqa: F811
    with_page(app)
    key, codes = turn_on(clock)
    client, half = full(app, clock, key), password_step(app)

    block_this_address()
    for browser, path, query, data in ((half, '/login/code', {'recovery': 1}, {}),
                                       (client, '/manage/sign-in', None, {'action': 'turn-off', 'password': PASSWORD}),
                                       (client, '/manage/confirm', None, {'password': PASSWORD})):
        response = post(browser, path, query=query, code=codes[0], **data)
        assert response.status_code == 429 and 'A recovery code works now.' not in response.get_data(as_text=True), path
    assert signin.recovery_codes_left() == 10 and signin.second_factor_on()
    throttle.LOGIN.clients.clear()
    assert post(half, '/login/code', query={'recovery': 1}, code=codes[0]).status_code == 302 and signed_in(half)

    block_this_address()
    other = app.test_client()
    other.environ_base['REMOTE_ADDR'] = '192.0.2.7'
    password_step(app, other)
    assert post(other, '/login/code', query={'recovery': 1}, code=codes[1]).status_code == 302 and signed_in(other)
    assert throttle.LOGIN.wait('127.0.0.1')


def test_the_codes_are_shown_when_the_file_breaks_right_after_the_write(app, clock, tmp_path, monkeypatch):  # noqa: F811
    client = plain(app)
    key = set_up_key(client)
    original = signin.confirm_set_up

    def broken(code, **options):
        codes = original(code, **options)
        (tmp_path / 'sign-in.json').write_bytes(b'damaged content')
        return codes

    monkeypatch.setattr(signin, 'confirm_set_up', broken)
    response = post(client, '/manage/sign-in/set-up', password=PASSWORD, code=code_at(key, clock))
    assert response.status_code == 200 and len(shown_codes(response)) == 10


def test_the_confirmation_without_a_factor_names_no_code(app, clock):  # noqa: F811
    client = plain(app)
    for query, reason in (({'reason': 'token'}, 'Creating an API token needs your password.'), ({}, 'This step needs your password.')):
        page = client.get('/manage/confirm', query_string=query)
        text = soup(page).select_one('.bw-signin').get_text()
        assert reason in text and 'code' not in text and soup(page).select_one('#code') is None
    key, _ = turn_on(clock)
    client = full(app, clock, key)
    for query, reason in (({'reason': 'token'}, 'Creating an API token needs your password and a code.'),
                          ({}, 'This step needs your password and a code.')):
        assert reason in soup(client.get('/manage/confirm', query_string=query)).select_one('.bw-signin').get_text()


def test_the_qr_picture_holds_the_address(app):  # noqa: F811
    client = plain(app)
    set_up_key(client)
    page = soup(client.get('/manage/sign-in/set-up'))
    secret = page.select_one('.bw-signin-key').get_text().replace(' ', '')
    size = int(page.select_one('.bw-signin-qr svg')['viewbox'].split()[2]) - 8
    path = page.select_one('.bw-signin-qr path')['d']
    pieces = re.findall(r'M(\d+) (\d+)h1v1h-1z', path)
    assert ''.join(f'M{x} {y}h1v1h-1z' for x, y in pieces) == path
    dark = {(int(x) - 4, int(y) - 4) for x, y in pieces}
    drawn = [[(x, y) in dark for x in range(size)] for y in range(size)]

    def matrix(value):
        address = f'otpauth://totp/Brick%20Work:admin?secret={value}&issuer=Brick%20Work&algorithm=SHA1&digits=6&period=30'
        return [[bool(cell) for cell in row] for row in labels.qr_matrix(address)]

    assert drawn == matrix(secret)
    assert drawn != matrix(('B' if secret[0] == 'A' else 'A') + secret[1:])


def test_a_damaged_sign_in_file(app, clock, tmp_path, monkeypatch):  # noqa: F811
    with_page(app)
    app.config['PROPAGATE_EXCEPTIONS'] = False
    key, _ = turn_on(clock)
    file = tmp_path / 'sign-in.json'
    pages = ['/manage/sign-in', '/manage/sign-in/set-up', '/manage/confirm']
    routes = [('GET', path) for path in pages] + [('POST', path) for path in posts_of_the_module(app)]

    def answer(method, path, follow):
        browser = password_step(app) if path == '/login/code' else full(app, clock, key)
        data = {'csrf_token': token(browser), 'action': 'turn-off', 'password': PASSWORD} if method == 'POST' else None
        good = file.read_bytes()
        file.write_bytes(b'damaged content')
        response = browser.open(path, method=method, data=data, follow_redirects=follow)
        file.write_bytes(good)
        text = response.get_data(as_text=True)
        assert response.status_code == 503 and 'Sign-in is not possible' in text, (method, path, response.status_code)
        assert 'Traceback' not in text and 'damaged content' not in text

    for method, path in [('GET', '/login/code'), *routes]:
        answer(method, path, follow=True)
    # The file breaks after the login check, so the views meet it themselves.
    monkeypatch.setattr(signin, 'session_ok', lambda epoch, signed_in_at: True)
    for method, path in routes:
        answer(method, path, follow=False)


def test_new_codes_and_turn_off_when_the_factor_is_off_already(app, clock, tmp_path):  # noqa: F811
    key, _ = turn_on(clock)
    client = full(app, clock, key)
    signin.remove_second_factor()
    before = data_file(tmp_path)
    for action in ('new-codes', 'turn-off'):
        response = post(client, '/manage/sign-in', action=action, password='wrong', code='000000')
        assert response.status_code == 302 and response.location.endswith('/manage/sign-in')
        page = client.get(response.location)
        assert 'The second factor is off.' in page.get_data(as_text=True) and not shown_codes(page)
    assert not throttle.LOGIN.clients and data_file(tmp_path) == before


def test_sign_out_everywhere_ends_sessions_from_before(app):  # noqa: F811
    with_page(app)
    first, second = logged_in(app), logged_in(app)
    assert signed_in(first) and signed_in(second)
    assert post(first, '/manage/sign-in/sign-out-everywhere').location.endswith('/login')
    assert not signed_in(first) and not signed_in(second)


@pytest.mark.parametrize('recovery', [False, True])
def test_two_requests_at_once_use_a_code_once(app, clock, monkeypatch, recovery):  # noqa: F811
    with_page(app)
    key, codes = turn_on(clock)
    browsers = [password_step(app), password_step(app)]
    for browser in browsers:
        token(browser)
    code = codes[0] if recovery else next_code(key, clock)
    query = {'recovery': 1} if recovery else None
    barrier, original = threading.Barrier(2, timeout=10), signin.check_code

    def together(value, client, **options):
        barrier.wait()
        return original(value, client, **options)

    monkeypatch.setattr(signin, 'check_code', together)
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(lambda browser: post(browser, '/login/code', query=query, code=code), browsers))
    assert sorted(response.status_code for response in answers) == [200, 302]
    assert sorted(signed_in(browser) for browser in browsers) == [False, True]


@pytest.mark.parametrize('part', ['password', 'code'])
def test_wrong_tries_of_signed_in_pages_leave_the_sign_in_page_open(app, clock, tmp_path, part):  # noqa: F811
    with_page(app)
    client = plain(app)
    key = set_up_key(client)

    def many(path, **extra):
        for _ in range(8):
            clock[0] += signin.confirm_wait()    # so that every try is counted
            throttle.LOGIN.clients.clear()
            data = {'password': 'wrong', 'code': code_at(key, clock)} if part == 'password' else \
                {'password': PASSWORD, 'code': wrong_code(key, clock)}
            assert post(client, path, **data, **extra).status_code in (200, 429)
        assert signin.confirm_wait() > 0 and signin.code_wait() == 0

    many('/manage/sign-in/set-up')
    assert not signin.second_factor_on()
    clock[0] += signin.confirm_wait()
    assert signin.confirm_set_up(code_at(key, clock, -1))
    throttle.LOGIN.clients.clear()
    client = full(app, clock, key)
    for path, data in (('/manage/confirm', {}), ('/manage/sign-in', {'action': 'new-codes'})):
        many(path, **data)
        assert counts(tmp_path)[1] == 0

    held = counts(tmp_path)[0]
    other = app.test_client()
    other.environ_base['REMOTE_ADDR'] = '192.0.2.7'
    password_step(app, other)
    assert post(other, '/login/code', code=next_code(key, clock)).status_code == 302 and signed_in(other)
    assert counts(tmp_path) == (held, 0)


def test_a_block_at_the_sign_in_page_leaves_the_signed_in_pages_open(app, clock, tmp_path):  # noqa: F811
    key, _ = turn_on(clock)
    client = full(app, clock, key)
    block_app_codes(tmp_path, clock)
    before = stored(tmp_path)['second_factor']
    assert post(client, '/manage/confirm', password=PASSWORD, code=next_code(key, clock)).status_code == 302
    after = stored(tmp_path)['second_factor']
    assert (after['wrong'], after['blocked_until']) == (before['wrong'], before['blocked_until'])
    assert signin.code_wait() > 0


def test_a_code_works_once_wherever_it_is_typed(app, clock):  # noqa: F811
    with_page(app)
    key, _ = turn_on(clock)
    client = full(app, clock, key)
    code = next_code(key, clock)
    assert post(password_step(app), '/login/code', code=code).status_code == 302
    assert post(client, '/manage/confirm', password=PASSWORD, code=code).status_code == 200
    code = next_code(key, clock)
    assert post(client, '/manage/confirm', password=PASSWORD, code=code).status_code == 302
    half = password_step(app)
    assert post(half, '/login/code', code=code).status_code == 200 and not signed_in(half)


def test_the_count_of_the_signed_in_pages_survives_a_restart(app, clock, tmp_path):  # noqa: F811
    key, _ = turn_on(clock)
    client = full(app, clock, key)
    for number in range(1, 6):
        restart()
        response = post(client, '/manage/confirm', password=PASSWORD, code=wrong_code(key, clock))
        assert counts(tmp_path)[0]['wrong'] == number
    assert response.status_code == 429
    restart()
    response = post(client, '/manage/confirm', password=PASSWORD, code=code_at(key, clock, 1))
    text = response.get_data(as_text=True)
    assert response.status_code == 429 and 'Try again in 1 s.' in text and 'A recovery code works now.' in text
    assert counts(tmp_path)[0]['wrong'] == 5


def test_a_block_of_the_set_up_holds_after_a_restart(app, clock, tmp_path):  # noqa: F811
    client = plain(app)
    key = set_up_key(client)
    for number in range(1, 6):
        restart()
        post(client, '/manage/sign-in/set-up', password=PASSWORD, code=wrong_code(key, clock))
        assert counts(tmp_path)[0]['wrong'] == number
    restart()
    response = post(client, '/manage/sign-in/set-up', password=PASSWORD, code=code_at(key, clock))
    assert response.status_code == 429 and not signin.second_factor_on() and counts(tmp_path)[0]['wrong'] == 5
    clock[0] += 1
    restart()
    response = post(client, '/manage/sign-in/set-up', password=PASSWORD, code=code_at(key, clock))
    assert response.status_code == 200 and signin.second_factor_on() and 'confirm_tries' not in stored(tmp_path)


def test_both_waits_at_the_sign_in_page(app, clock, tmp_path):  # noqa: F811
    key, codes = turn_on(clock)
    half = password_step(app)
    block_app_codes(tmp_path, clock)
    block_this_address()
    before = data_file(tmp_path)
    for code, wait in ((code_at(key, clock), 100), (codes[0], 1)):
        response = post(half, '/login/code', code=code)
        assert response.status_code == 429 and f'Try again in {wait} s.' in response.get_data(as_text=True)
    assert data_file(tmp_path) == before and throttle.LOGIN.clients['127.0.0.1'][0] == 5


@pytest.mark.parametrize('path,data', [('/manage/sign-in', {'action': 'new-codes'}), ('/manage/confirm', {})])
def test_both_waits_on_a_signed_in_page(app, clock, tmp_path, path, data):  # noqa: F811
    key, codes = turn_on(clock)
    client = full(app, clock, key)
    block_confirm_tries(tmp_path, clock)
    block_this_address()
    before = data_file(tmp_path)
    for code, wait in ((code_at(key, clock, 1), 100), (codes[0], 1)):
        response = post(client, path, password=PASSWORD, code=code, **data)
        text = response.get_data(as_text=True)
        assert response.status_code == 429 and f'Try again in {wait} s.' in text and 'A recovery code works now.' not in text
    assert data_file(tmp_path) == before and throttle.LOGIN.clients['127.0.0.1'][0] == 5


def test_both_waits_in_the_set_up(app, clock, tmp_path):  # noqa: F811
    client = plain(app)
    key = set_up_key(client)
    block_confirm_tries(tmp_path, clock)
    block_this_address()
    before = data_file(tmp_path)
    response = post(client, '/manage/sign-in/set-up', password=PASSWORD, code=code_at(key, clock))
    text = response.get_data(as_text=True)
    assert response.status_code == 429 and 'Try again in 100 s.' in text and 'A recovery code works now.' not in text
    assert data_file(tmp_path) == before and throttle.LOGIN.clients['127.0.0.1'][0] == 5


def scripted_wait(monkeypatch, *values):
    """`throttle.LOGIN.wait` gives `values` in order, then 0."""
    left = list(values)

    def wait(client):
        return left.pop(0) if left else 0

    monkeypatch.setattr(throttle.LOGIN, 'wait', wait)


def jump_after_blocked_for(monkeypatch, clock, on_call=1, zero_before=()):  # noqa: F811
    """Give 0 for calls in `zero_before`, and move the clock forward by 200 s after call `on_call` returns."""
    real = signin._blocked_for
    seen = [0]

    def wrapped(count):
        seen[0] += 1
        if seen[0] in zero_before:
            return 0
        wait = real(count)
        if seen[0] == on_call:
            clock[0] += 200
        return wait

    monkeypatch.setattr(signin, '_blocked_for', wrapped)


@pytest.mark.parametrize('case,waits,expected', [
    ('first', (1,), 1),
    ('inside', (0, 7), 7),
    ('codes', (), 100),
])
def test_login_code_keeps_a_wait_that_ends_between_reads(app, clock, tmp_path, monkeypatch, case, waits, expected):  # noqa: F811
    with_page(app)
    key, _ = turn_on(clock)
    half = password_step(app)
    if case == 'codes':
        block_app_codes(tmp_path, clock)
        jump_after_blocked_for(monkeypatch, clock, on_call=1)
    else:
        scripted_wait(monkeypatch, *waits)
    before = data_file(tmp_path)
    response = post(half, '/login/code', code=code_at(key, clock))
    text = response.get_data(as_text=True)
    assert response.status_code == 429 and f'Try again in {expected} s.' in text
    assert 'Wrong code' not in text and 'or it was used before' not in text
    assert not signed_in(half) and data_file(tmp_path) == before


@pytest.mark.parametrize('path,data', [('/manage/confirm', {}), ('/manage/sign-in', {'action': 'turn-off'})])
@pytest.mark.parametrize('case,waits,expected,hint', [
    ('address', (0, 7), 7, False),
    ('address_one', (0, 1), 1, False),
    ('codes_first', (), 100, True),
    ('codes_lock', (), 100, True),
])
def test_signed_in_pages_keep_a_wait_that_ends_between_reads(app, clock, tmp_path, monkeypatch, path, data, case, waits, expected, hint):  # noqa: F811
    key, _ = turn_on(clock)
    client = full(app, clock, key)
    if case == 'codes_first':
        block_confirm_tries(tmp_path, clock)
        jump_after_blocked_for(monkeypatch, clock, on_call=1)
    elif case == 'codes_lock':
        block_confirm_tries(tmp_path, clock)
        jump_after_blocked_for(monkeypatch, clock, on_call=2, zero_before=(1,))
    else:
        scripted_wait(monkeypatch, *waits)
    before = data_file(tmp_path)
    response = post(client, path, password=PASSWORD, code=code_at(key, clock, 1), **data)
    text = response.get_data(as_text=True)
    assert response.status_code == 429 and f'Try again in {expected} s.' in text
    assert ('A recovery code works now.' in text) is hint
    assert 'Not confirmed' not in text and 'The password or the code is wrong.' not in text and 'Wrong code' not in text
    assert signin.second_factor_on() and 'bw_confirmed' not in values(client) and data_file(tmp_path) == before


def test_set_up_keeps_a_wait_that_ends_between_reads(app, clock, tmp_path, monkeypatch):  # noqa: F811
    client = plain(app)
    key = set_up_key(client)
    block_confirm_tries(tmp_path, clock)
    jump_after_blocked_for(monkeypatch, clock, on_call=1)
    before = data_file(tmp_path)
    response = post(client, '/manage/sign-in/set-up', password=PASSWORD, code=code_at(key, clock))
    text = response.get_data(as_text=True)
    assert response.status_code == 429 and 'Try again in 100 s.' in text
    assert 'Not confirmed' not in text and 'The password or the code is wrong.' not in text and 'Wrong code' not in text
    assert not signin.second_factor_on() and data_file(tmp_path) == before


@pytest.mark.parametrize('kind', ['app', 'recovery'])
@pytest.mark.parametrize('when', ['before_state', 'inside_check_code'])
def test_login_code_when_the_file_breaks_after_half_signed_in(app, clock, tmp_path, monkeypatch, kind, when):  # noqa: F811
    with_page(app)
    key, codes = turn_on(clock)
    half = password_step(app)
    file = tmp_path / 'sign-in.json'
    good = file.read_bytes()
    if when == 'before_state':
        real, calls = signin.state, [0]

        def broken_state():
            calls[0] += 1
            if calls[0] == 2:
                file.write_bytes(b'damaged content')
                signin._cache = None
            return real()

        monkeypatch.setattr(signin, 'state', broken_state)
    else:
        real = signin.check_code

        def broken_check(*args, **kwargs):
            file.write_bytes(b'damaged content')
            signin._cache = None
            return real(*args, **kwargs)

        monkeypatch.setattr(signin, 'check_code', broken_check)
    code = code_at(key, clock) if kind == 'app' else codes[0]
    response = post(half, '/login/code', code=code)
    text = response.get_data(as_text=True)
    assert response.status_code == 503 and 'Sign-in is not possible' in text
    assert 'could not be saved' not in text and 'Wrong code' not in text and 'damaged content' not in text
    assert response.headers['Cache-Control'] == 'no-store'
    file.write_bytes(good)
    signin._cache = None
    assert not signed_in(half)


def test_login_code_os_error_while_writing_still_says_not_saved(app, clock, monkeypatch):  # noqa: F811
    with_page(app)
    key, _ = turn_on(clock)
    half = password_step(app)
    monkeypatch.setattr(signin, '_publish', lambda path, data: (_ for _ in ()).throw(OSError('synthetic')))
    response = post(half, '/login/code', code=code_at(key, clock))
    text = response.get_data(as_text=True)
    assert response.status_code == 503 and 'The change could not be saved.' in text
    assert response.headers['Cache-Control'] == 'no-store' and not signed_in(half)
