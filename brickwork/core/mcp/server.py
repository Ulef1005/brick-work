"""Official SDK protocol hosts for stdio and Streamable HTTP."""
from contextlib import asynccontextmanager
from contextvars import ContextVar
import os
from pathlib import Path
import stat

import anyio
from mcp import types
from mcp.server import Server
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.stdio import stdio_server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.applications import Starlette
from starlette.middleware.wsgi import WSGIMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from ...version import __version__
from ..errors import BrickWorkError
from . import Adapter, contract
from .client import HTTPClient, InProcessClient


# Sent to every client in the `initialize` answer. Guidance only: scopes and the write switch are the access control.
INSTRUCTIONS = """\
Brick Work holds the user's own collection of brick sets, parts and minifigures.
- Name an item by its number and provider, never by an internal id. If a number fits more than one item, ask the user which one.
- Most changes return an `event_id`. The tool `undo_event` takes such a change back; if it refuses, say so.
- Never state a condition or completeness the user did not give. Leave it out or ask."""
INSTRUCTIONS_FILE_LIMIT = 16 * 1024                         # bytes; every session of every client carries the text


def instructions():
    """The built-in text, then the text of `BW_MCP_INSTRUCTIONS_FILE` when it is set. Read once, at start; a file that cannot be used
    stops the start, so an assistant never runs without the owner's rules unnoticed."""
    name = os.environ.get('BW_MCP_INSTRUCTIONS_FILE', '').strip()
    if not name:
        return INSTRUCTIONS
    try:
        # Without O_NONBLOCK, opening a pipe would block the start.
        with open(name, 'rb', opener=lambda path, flags: os.open(path, flags | os.O_NONBLOCK)) as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                raise OSError(None, 'not a regular file')
            content = file.read(INSTRUCTIONS_FILE_LIMIT + 1)
    except (OSError, ValueError) as error:
        reason = getattr(error, 'strerror', None) or 'not a valid path'
        raise BrickWorkError(f'BW_MCP_INSTRUCTIONS_FILE: cannot read {name}: {reason}') from None
    if len(content) > INSTRUCTIONS_FILE_LIMIT:
        raise BrickWorkError(f'BW_MCP_INSTRUCTIONS_FILE: {name} is larger than {INSTRUCTIONS_FILE_LIMIT // 1024} KB')
    try:
        own = content.decode('utf-8-sig').strip()
    except UnicodeDecodeError:
        raise BrickWorkError(f'BW_MCP_INSTRUCTIONS_FILE: {name} is not UTF-8 text') from None
    return f"{INSTRUCTIONS}\n\nRules of the owner of this collection:\n{own}" if own else INSTRUCTIONS


def protocol(adapter, text=INSTRUCTIONS):
    """The adapter supplier is request-local for HTTP and fixed for stdio. `text`: the instructions for the assistant."""
    server = Server('brickwork', version=__version__, instructions=text)

    @server.list_tools()
    async def list_tools():
        return await anyio.to_thread.run_sync(adapter().list_tools)

    @server.call_tool(validate_input=False)
    async def call_tool(name, arguments):
        # Adapter validates after checking the current caller's write gate; the SDK
        # tool cache is shared and is never an authorization source.
        return await anyio.to_thread.run_sync(lambda: adapter().call_tool(name, arguments))

    @server.list_resources()
    async def list_resources():
        return [types.Resource(uri=uri, name=uri, mimeType='application/yaml' if uri.endswith('openapi') else 'application/json')
            for uri in contract()['x-mcp']['resources'] if '{' not in uri]

    @server.list_resource_templates()
    async def list_resource_templates():
        return [types.ResourceTemplate(uriTemplate=uri, name=uri, mimeType='application/json')
            for uri in contract()['x-mcp']['resources'] if '{' in uri]

    @server.read_resource()
    async def read_resource(uri):
        content = await anyio.to_thread.run_sync(lambda: adapter().read_resource(str(uri)))
        return [ReadResourceContents(content, 'application/yaml' if str(uri).endswith('openapi') else 'application/json')]

    return server


async def serve_stdio(adapter, text=INSTRUCTIONS):
    server = protocol(lambda: adapter, text)
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


def http_app(flask_app, *, allow_write=False, text=INSTRUCTIONS):
    """ASGI host: /mcp plus the same Flask application's WSGI routes."""
    current = ContextVar('brickwork_mcp_adapter')
    server = protocol(current.get, text)
    manager = StreamableHTTPSessionManager(server, stateless=True, json_response=True)

    async def endpoint(scope, receive, send):
        from starlette.requests import Request
        header = Request(scope).headers.get('authorization', '')
        token = header[7:] if header.startswith('Bearer ') else ''
        client = (scope.get('client') or (None,))[0]
        adapter = Adapter(InProcessClient(flask_app, token, remote_addr=client), allow_write=allow_write)
        status, identity = await anyio.to_thread.run_sync(lambda: adapter.client.request('GET', '/me'))
        if status != 200:
            response = JSONResponse(identity, status_code=status, media_type='application/problem+json',
                                    headers={'WWW-Authenticate': 'Bearer'})
            await response(scope, receive, send)
            return
        handle = current.set(adapter)
        try:
            await manager.handle_request(scope, receive, send)
        finally:
            current.reset(handle)

    @asynccontextmanager
    async def lifespan(app):
        async with manager.run():
            yield

    # Mount takes an ASGI callable; Route would treat a function as Request -> Response.
    class MCP:
        async def __call__(self, scope, receive, send):
            await endpoint(scope, receive, send)

    return Starlette(routes=[Route('/mcp', MCP(), methods=['GET', 'POST', 'DELETE']),
                             Mount('/', app=WSGIMiddleware(flask_app))], lifespan=lifespan)


def run(*, in_process=False, transport='stdio', api_url='http://127.0.0.1:3333/api/v2',
        token_file=None, allow_write=False, host='127.0.0.1', port=5000):
    # Validate before either transport starts accepting requests.
    contract()
    from flask import Flask
    from ... import settings
    from ...app import setup_app
    settings.load_env_file()
    text = instructions()
    allow_write = allow_write or os.environ.get('BW_MCP_WRITE') == '1'
    if transport == 'http':
        import uvicorn
        app = Flask('brickwork', template_folder='../templates', static_folder='../static')
        setup_app(app)
        if problem := settings.exposure_problem(app.config):
            raise SystemExit(problem)
        uvicorn.run(http_app(app, allow_write=allow_write, text=text), host=host, port=port)
        return
    token = Path(token_file).read_text().strip() if token_file else os.environ.get('BW_API_TOKEN', '')
    if in_process:
        # The whole app, as the HTTP host has it: the 4.0 fetchers read their keys through the app's key store.
        app = Flask('brickwork-mcp', template_folder='../templates', static_folder='../static')
        setup_app(app)
        client = InProcessClient(app, token)
    else:
        client = HTTPClient(api_url, token)
    anyio.run(serve_stdio, Adapter(client, allow_write=allow_write), text)
