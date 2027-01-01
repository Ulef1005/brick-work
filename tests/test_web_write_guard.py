"""Characterisation of the browser write guard (#941, P129): every guarded POST refuses a foreign Origin, a cross-site Sec-Fetch-Site, a missing
CSRF token and a read-only instance with the same status and message, and in the same order (origin, token, editable)."""
import pytest

from tests.app4 import app4, csrf, pair  # noqa: F401
from tests.web_fixtures import logged_in

SITES = ('rebrickable', 'brickset', 'brickowl', 'bricklink')
STEPS = ('key', 'choose', 'start', 'run/x/pick', 'run/x/run', 'run/x/stop', 'undo', 'run/x/retry')
FORM = [f'/workbench/sync/{site}/{step}' for site in SITES for step in STEPS if not (site == 'bricklink' and step in ('run/x/stop', 'run/x/retry'))]
FORM += ['/manage/sync/rebrickable/start', '/collection/item/1/identity', '/manage/tokens', '/manage/import-legacy/upload',
         '/manage/import-legacy/plan/x/apply', '/manage/import-legacy/undo', '/workbench/sync/import/file', '/workbench/sync/import/x/run',
         '/workbench/sync/import/x/undo', '/manage/values']
# #2039: signing out everywhere and confirming are allowed read-only; tests/test_second_factor_web.py has them.
FORM += ['/manage/sign-in', '/manage/sign-in/start', '/manage/sign-in/set-up']
JSON = ['/workbench/check-parts/1', '/workbench/check-parts/1/figure/1', '/workbench/orders/action/placed', '/workbench/storage/action/save']
OPEN = ('http://evil.example', {'Origin': 'http://evil.example'})
CASES = [(path, False) for path in FORM] + [(path, True) for path in JSON]


def post(client, path, as_json, token, headers):
    body = {'action': 'start'}
    if token:
        body['csrf_token'] = token
    return client.post(path, headers=headers, **({'json': body} if as_json else {'data': body}))


def seen(response):
    return response.status_code, response.get_data(as_text=True)


@pytest.mark.parametrize('path,as_json', CASES)
def test_foreign_origin_and_cross_site_are_refused_first(app4, path, as_json):
    client = logged_in(app4)
    csrf(client)
    with client.session_transaction() as session:
        real = session['bw_add_csrf']
    for headers in ({'Origin': 'http://evil.example'}, {'Sec-Fetch-Site': 'cross-site'}):
        for sent in (real, None):          # a foreign request is 403 whether or not it carries the token
            status, body = seen(post(client, path, as_json, sent, headers))
            assert status == 403 and 'Forbidden' in body, (path, headers, sent, status, body[:200])


@pytest.mark.parametrize('path,as_json', CASES)
def test_missing_token_is_a_400_after_the_origin_check(app4, path, as_json):
    client = logged_in(app4)
    csrf(client)
    status, body = seen(post(client, path, as_json, None, {'Origin': 'http://localhost'}))
    assert status == 400 and 'Invalid CSRF token' in body, (path, status, body[:200])


@pytest.mark.parametrize('path,as_json', CASES)
def test_read_only_refuses_a_valid_write(app4, path, as_json):
    client = logged_in(app4)
    csrf(client)
    with client.session_transaction() as session:
        real = session['bw_add_csrf']
    app4.config['BW_READ_ONLY'] = True
    status, body = seen(post(client, path, as_json, real, {'Origin': 'http://localhost'}))
    assert status == 403 and 'Changes are switched off on this instance' in body, (path, status, body[:200])


def test_sync_write_checks_the_source_and_action_before_the_guard(app4):
    client = logged_in(app4)
    for path in ('/manage/sync/nosuch/start', '/manage/sync/brickowl/connect'):
        status, _ = seen(post(client, path, False, None, {'Origin': 'http://evil.example'}))
        assert status == 404, path
    status, body = seen(post(client, '/manage/sync/rebrickable/start', False, None, {'Origin': 'http://evil.example'}))
    assert status == 403 and 'Forbidden' in body

