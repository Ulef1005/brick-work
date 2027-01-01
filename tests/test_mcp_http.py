"""MCP over HTTP: the forwarded address of a client behind a proxy (#2038), security headers on every answer and the request size (#2096)."""
import anyio
from mcp import types
import pytest
from starlette.responses import StreamingResponse
from starlette.testclient import TestClient

from brickwork.core import throttle
from brickwork.core.mcp import TEXT_FILE_LIMIT, Adapter
from brickwork.core.mcp.server import MAX_REQUEST_BODY, http_app
from tests.api2 import BOOTSTRAP, app4, pair, v2  # noqa: F401

PROXY = ('172.16.0.2', 50000)
ACCEPT = 'application/json, text/event-stream'
HEADERS = {'Referrer-Policy': 'same-origin', 'X-Frame-Options': 'SAMEORIGIN', 'X-Content-Type-Options': 'nosniff',
           'Content-Security-Policy': "frame-ancestors 'self'; object-src 'none'; base-uri 'self'"}
LIST = b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}'


@pytest.fixture
def counters(monkeypatch):
    monkeypatch.setenv('BW_LOGIN_MAX_FAILURES', '2')
    monkeypatch.setattr(throttle.API, 'clock', lambda: 1000.0)   # the first delay is one second: a slow run must not outlast it
    throttle.API.clients.clear()
    yield
    throttle.API.clients.clear()


def built(request, monkeypatch, proxies):
    """The app, built after the proxy setting."""
    if proxies:
        monkeypatch.setenv('BW_TRUSTED_PROXIES', str(proxies))
    else:
        monkeypatch.delenv('BW_TRUSTED_PROXIES', raising=False)
    request.getfixturevalue('v2')
    return request.getfixturevalue('app4')


def rpc(client, token=BOOTSTRAP, forwarded=(), method='tools/list', params=None):
    """`forwarded`: one X-Forwarded-For header line, or a list of them."""
    lines = [forwarded] if isinstance(forwarded, str) else forwarded
    headers = [('Authorization', 'Bearer ' + token), ('Accept', ACCEPT), *(('X-Forwarded-For', line) for line in lines)]
    return client.post('/mcp', headers=headers, json={'jsonrpc': '2.0', 'id': 1, 'method': method, **({'params': params} if params else {})})


def raw(client, content):
    return client.post('/mcp', headers={'Authorization': 'Bearer ' + BOOTSTRAP, 'Accept': ACCEPT, 'Content-Type': 'application/json'},
                       content=content)


# ---------- who is counted ----------

def test_two_clients_behind_one_proxy_do_not_block_each_other(counters, request, monkeypatch):
    app = built(request, monkeypatch, 1)
    with TestClient(http_app(app), client=PROXY) as client:
        for _ in range(2):
            assert rpc(client, 'wrong', '10.9.0.1').status_code == 401
        assert rpc(client, forwarded='10.9.0.1').status_code == 429
        assert rpc(client, forwarded='10.9.0.2').status_code == 200


@pytest.mark.parametrize('separate', [False, True])
def test_a_forged_forwarded_entry_does_not_change_who_is_counted(counters, request, monkeypatch, separate):
    app = built(request, monkeypatch, 1)

    def chain(forged):
        return [forged, '10.9.0.1'] if separate else f'{forged}, 10.9.0.1'
    with TestClient(http_app(app), client=PROXY) as client:
        for n in range(2):
            assert rpc(client, 'wrong', chain(f'203.0.113.{n}')).status_code == 401
        assert rpc(client, forwarded=chain('203.0.113.9')).status_code == 429
        assert rpc(client, forwarded='203.0.113.0').status_code == 200


def test_forwarded_for_is_ignored_without_a_trusted_proxy(counters, request, monkeypatch):
    app = built(request, monkeypatch, 0)
    with TestClient(http_app(app), client=PROXY) as client:
        for n in range(2):
            assert rpc(client, 'wrong', f'10.9.1.{n}').status_code == 401
        assert rpc(client, forwarded='10.9.1.50').status_code == 429


def test_every_request_of_a_tool_call_counts_the_forwarded_address(counters, request, monkeypatch):
    app = built(request, monkeypatch, 1)
    seen = []

    def record():
        from flask import request as current
        seen.append((current.path, current.remote_addr))
    app.before_request_funcs.setdefault(None, []).insert(0, record)
    with TestClient(http_app(app), client=PROXY) as client:
        answer = rpc(client, forwarded='10.9.0.7', method='tools/call', params={'name': 'list_storages', 'arguments': {}})
    assert answer.status_code == 200 and not answer.json()['result']['isError'], answer.text
    assert {'/api/v2/me', '/api/v2/storages'} <= {path for path, _ in seen}
    assert {address for _, address in seen} == {'10.9.0.7'}


def test_the_http_start_leaves_forwarded_headers_to_the_app(app4, v2, monkeypatch):
    import uvicorn
    from brickwork import app as app_module, settings
    from brickwork.core.mcp import server
    monkeypatch.delenv('BW_MCP_INSTRUCTIONS_FILE', raising=False)
    served = []
    monkeypatch.setattr(app_module, 'setup_app', lambda app: None)
    monkeypatch.setattr(settings, 'load_env_file', lambda: None)
    monkeypatch.setattr(settings, 'exposure_problem', lambda config: None)
    monkeypatch.setattr(server, 'http_app', lambda flask_app, **kwargs: http_app(app4, **kwargs))
    monkeypatch.setattr(uvicorn, 'run', lambda app, **kwargs: served.append(kwargs))
    server.run(transport='http')
    assert served[0]['proxy_headers'] is False


# ---------- security headers ----------

def assert_secured(response, status):
    assert response.status_code == status, response.text[:500]
    for name, value in HEADERS.items():
        assert response.headers.get_list(name) == [value], (status, name)


def test_every_answer_carries_the_security_headers_once(counters, app4, v2):
    with TestClient(http_app(app4), client=PROXY) as client:
        auth = {'Authorization': 'Bearer ' + BOOTSTRAP, 'Accept': ACCEPT}
        assert_secured(rpc(client), 200)
        assert_secured(client.get('/mcp', headers=auth), 405)
        assert_secured(client.put('/mcp', headers=auth), 404)
        assert_secured(raw(client, b' ' * (MAX_REQUEST_BODY + 1)), 413)
        assert_secured(client.get('/login'), 200)
        assert_secured(rpc(client, 'wrong'), 401)
        assert_secured(rpc(client, 'wrong'), 401)
        assert_secured(rpc(client), 429)


def test_a_500_carries_the_security_headers(counters, app4, v2, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError('synthetic')
    monkeypatch.setattr('brickwork.core.mcp.server.Adapter', broken)
    with TestClient(http_app(app4), raise_server_exceptions=False) as client:
        assert_secured(rpc(client), 500)


def test_a_streamed_answer_carries_the_security_headers(counters, app4, v2, monkeypatch):
    async def streamed(self, scope, receive, send):
        async def parts():
            yield 'data: one\n\n'
            yield 'data: two\n\n'
        await StreamingResponse(parts(), media_type='text/event-stream')(scope, receive, send)
    monkeypatch.setattr('mcp.server.streamable_http_manager.StreamableHTTPSessionManager.handle_request', streamed)
    with TestClient(http_app(app4)) as client:
        answer = rpc(client)
        assert_secured(answer, 200)
        assert answer.text == 'data: one\n\ndata: two\n\n'


# ---------- request size ----------

def test_a_text_file_at_the_limit_arrives_whole_however_it_is_escaped(counters, app4, v2, monkeypatch):
    seen = []

    def call_tool(self, name, arguments=None):
        seen.append((len(arguments['text']), set(arguments['text'])))
        return types.CallToolResult(content=[types.TextContent(type='text', text='ok')])
    monkeypatch.setattr(Adapter, 'call_tool', call_tool)
    body = (b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"read_model_parts_list","arguments":{"name":"a.mpd","text":"'
            + b'\\u003c' * TEXT_FILE_LIMIT + b'"}}}')
    with TestClient(http_app(app4)) as client:
        answer = raw(client, body)
    assert answer.status_code == 200, answer.text[:500]
    assert seen == [(TEXT_FILE_LIMIT, {'<'})]


def test_the_request_body_limit(counters, app4, v2):
    body = LIST + b' ' * (MAX_REQUEST_BODY - len(LIST))
    with TestClient(http_app(app4)) as client:
        assert raw(client, body).status_code == 200
        assert raw(client, body + b' ').status_code == 413
        chunked = raw(client, iter([body, b' ']))
        assert 'content-length' not in chunked.request.headers
        assert chunked.status_code == 413


def test_the_body_of_a_request_without_a_valid_token_is_never_read(counters, app4, v2):
    app = http_app(app4)
    read = []

    async def receive():
        read.append(True)
        pytest.fail('the body was read')

    def status(token):
        headers = [(b'host', b'testserver'), (b'accept', ACCEPT.encode()), (b'content-type', b'application/json'),
                   (b'content-length', str(100 * 1024 * 1024).encode())]
        if token is not None:
            headers.append((b'authorization', b'Bearer ' + token.encode()))
        scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'POST', 'scheme': 'http', 'path': '/mcp',
                 'raw_path': b'/mcp', 'query_string': b'', 'root_path': '', 'headers': headers, 'client': PROXY, 'server': ('testserver', 80)}
        sent = []

        async def send(message):
            sent.append(message)
        anyio.run(app, scope, receive, send)
        return sent[0]['status']

    assert status('wrong') == 401
    assert status(None) == 401
    throttle.API.clients.clear()
    for _ in range(2):
        assert status('wrong') == 401
    assert status(BOOTSTRAP) == 429
    assert not read
