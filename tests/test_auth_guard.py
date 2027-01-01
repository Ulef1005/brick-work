"""Every web route requires login when a password is set; the public list is explicit."""
import json
import re

from brickwork.core import throttle
from tests.api2 import app4, coll, pair, v2  # noqa: F401
from tests.web_fixtures import app, apps, logged_in

PUBLIC_ENDPOINTS = {'login.login', 'login.do_login', 'login.code', 'login.check_code', 'login.logout', 'static',
                    'web.web_manifest', 'web.shell_worker'}
OPEN_API = {('GET', '/api/v1/health'), ('GET', '/api/v2/health'), ('GET', '/api/v2/openapi.yaml')}


def concrete(rule):
    values = {}
    for argument in rule.arguments:
        values[argument] = 1 if type(rule._converters[argument]).__name__ == 'IntegerConverter' else 'x'
    return rule.build(values, append_unknown=False)[1]


def test_every_web_route_requires_login(app):
    app.config['PROPAGATE_EXCEPTIONS'] = False
    anonymous = app.test_client()
    checked, open_routes = [], []
    for rule in app.url_map.iter_rules():
        if rule.endpoint in PUBLIC_ENDPOINTS or rule.rule.startswith(('/api/', '/mcp')):
            continue
        path = concrete(rule)
        for method in sorted(rule.methods - {'HEAD', 'OPTIONS'}):
            response = anonymous.open(path, method=method)
            guarded = response.status_code == 401 or (response.status_code == 302 and '/login' in response.location)
            checked.append((method, rule.rule))
            if not guarded:
                open_routes.append((method, rule.rule, response.status_code))
    assert len(checked) > 40
    assert not open_routes, "OPEN: " + repr(open_routes)


def test_public_routes_are_exactly_the_documented_ones(app):
    client = app.test_client()
    assert client.get('/login').status_code == 200
    assert client.get('/manifest.webmanifest').status_code == 200
    assert client.get('/sw.js').status_code == 200
    assert client.get('/static/web/toni/shell.css').status_code == 200
    unauthenticated = client.get('/api/v1/health')
    assert unauthenticated.status_code != 302  # the API has its own token authentication


def test_login_disabled_leaves_routes_open(tmp_path, monkeypatch, apps):
    monkeypatch.delenv('BW_AUTHENTICATION_PASSWORD', raising=False)
    open_app = apps('toni')
    open_app.config['LOGIN_DISABLED'] = True
    assert open_app.test_client().get('/collection/jump?q=x').status_code != 302


def open_api(app):
    """Ask every API and MCP rule without a token; the back-off is cleared each time so that a 429 never passes for a refusal."""
    app.config['PROPAGATE_EXCEPTIONS'] = False
    anonymous = app.test_client()
    asked, not_refused = 0, set()
    for rule in list(app.url_map.iter_rules()):
        if not rule.rule.startswith(('/api/', '/mcp')):
            continue
        path = concrete(rule)
        for method in sorted(rule.methods - {'HEAD', 'OPTIONS'}):
            throttle.API.clients.clear()
            asked += 1
            if anonymous.open(path, method=method).status_code not in (401, 403):
                not_refused.add((method, rule.rule))
    return not_refused, asked


def test_the_open_api_pages_are_exactly_the_listed_ones(app4, v2):
    not_refused, asked = open_api(app4)
    assert not_refused == OPEN_API
    assert asked > 200
    for method, path in OPEN_API:                       # open means answered, not broken
        assert app4.test_client().open(path, method=method).status_code == 200, path


def test_the_api_guard_reports_an_open_route(app4, v2):
    app4.add_url_rule('/api/v2/throwaway', 'throwaway', lambda: 'open')
    assert open_api(app4)[0] == OPEN_API | {('GET', '/api/v2/throwaway')}


def test_v1_is_gone_except_health(app4, v2):
    assert [r.rule for r in app4.url_map.iter_rules() if r.rule == '/api/v1' or r.rule.startswith('/api/v1/')] == ['/api/v1/health']
    anonymous = app4.test_client()
    for path in ('/api/v1/sets', '/api/v1/me', '/api/v1/collection/x', '/api/v1/openapi.yaml', '/api/v1'):
        for method in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE'):
            response = anonymous.open(path, method=method)
            assert response.status_code == 410, (method, path)
            assert response.mimetype == 'application/problem+json' and 'data' not in response.get_json(), (method, path)
