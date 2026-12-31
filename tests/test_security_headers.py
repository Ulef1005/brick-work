"""#2038: the security headers of every answer, and HSTS only where the operator asked for HTTPS cookies and the request came over HTTPS."""
from flask import make_response
import pytest

from tests.app4 import app4, client, coll, pair  # noqa: F401
from tests.web_fixtures import app, apps, logged_in  # noqa: F401

CSP = "frame-ancestors 'self'; object-src 'none'; base-uri 'self'"
HSTS = 'max-age=31536000'
HTTPS = 'https://localhost'


@pytest.fixture
def build(apps, monkeypatch):  # noqa: F811
    """An app built with the given BW_* settings; a setting that is not given is unset."""
    def create(**settings):
        for name in ('BW_SECURE_COOKIES', 'BW_TRUSTED_PROXIES'):
            monkeypatch.delenv(name, raising=False)
        for name, value in settings.items():
            monkeypatch.setenv(name, value)
        return apps('toni')
    return create


@pytest.mark.parametrize('secure, base_url, expected', [('1', HTTPS, HSTS), ('1', 'http://localhost', None), (None, HTTPS, None)])
def test_hsts_needs_the_setting_and_https(build, secure, base_url, expected):
    web = build(**({'BW_SECURE_COOKIES': secure} if secure else {}))
    assert web.test_client().get('/login', base_url=base_url).headers.get('Strict-Transport-Security') == expected


@pytest.mark.parametrize('proxies, proto, expected', [('1', 'https', HSTS), ('1', 'http', None), (None, 'https', None)])
def test_hsts_behind_a_proxy_needs_the_proxy_to_be_trusted(build, proxies, proto, expected):
    web = build(BW_SECURE_COOKIES='1', **({'BW_TRUSTED_PROXIES': proxies} if proxies else {}))
    response = web.test_client().get('/login', headers={'X-Forwarded-Proto': proto})
    assert response.headers.get('Strict-Transport-Security') == expected


def test_every_kind_of_answer_carries_the_frame_and_content_policy(app4, client):  # noqa: F811
    def broken():
        raise RuntimeError('synthetic failure')
    app4.add_url_rule('/throwaway-broken', 'throwaway_broken', broken)
    app4.config['PROPAGATE_EXCEPTIONS'] = False
    anonymous = app4.test_client()
    answers = [(client, '/collection/sets', 200), (anonymous, '/login', 200), (anonymous, '/api/v2/me', None),
               (anonymous, '/api/v2/openapi.yaml', 200), (anonymous, '/static/web/toni/shell.css', 200),
               (anonymous, '/static/web/toni/shell.css?v=1', 200), (client, '/no-such-page', 404), (client, '/throwaway-broken', 500)]
    for who, path, status in answers:
        response = who.get(path)
        assert status is None or response.status_code == status, path
        assert response.headers.get('Content-Security-Policy') == CSP, path
        assert response.headers.get('X-Frame-Options') == 'SAMEORIGIN', path


def test_a_routes_own_values_win(monkeypatch, request):
    monkeypatch.setenv('BW_SECURE_COOKIES', '1')
    web = request.getfixturevalue('app4')

    def own():
        response = make_response('own')
        response.headers['Content-Security-Policy'] = "default-src 'none'"
        response.headers['Strict-Transport-Security'] = 'max-age=60'
        return response
    web.add_url_rule('/throwaway-own', 'throwaway_own', own)
    response = logged_in(web).get('/throwaway-own', base_url=HTTPS)
    assert response.status_code == 200
    assert response.headers.getlist('Content-Security-Policy') == ["default-src 'none'"]
    assert response.headers.getlist('Strict-Transport-Security') == ['max-age=60']
    default = web.test_client().get('/login', base_url=HTTPS)
    assert default.headers.getlist('Content-Security-Policy') == [CSP] and default.headers.getlist('Strict-Transport-Security') == [HSTS]
