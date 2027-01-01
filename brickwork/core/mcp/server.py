"""Official SDK protocol hosts for stdio and Streamable HTTP."""
from contextlib import asynccontextmanager
from contextvars import ContextVar
import os
from pathlib import Path
import stat

import anyio
from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.shared.exceptions import MCPError
from pydantic import AnyUrl, ValidationError
from starlette.applications import Starlette
from starlette.datastructures import MutableHeaders
from starlette.middleware.wsgi import WSGIMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from ...version import __version__
from ..errors import BrickWorkError
from . import TEXT_FILE_LIMIT, Adapter, contract
from .client import HTTPClient, InProcessClient


# Sent to every client in the `initialize` answer. Guidance only: scopes and the write switch are the access control.
INSTRUCTIONS = """\
Brick Work holds the user's own collection of brick sets, parts and minifigures.
- Name an item by its number and provider, never by an internal id. If a number fits more than one item, ask the user which one.
- Most changes return an `event_id`. The tool `undo_event` takes such a change back; if it refuses, say so.
- Never state a condition or completeness the user did not give. Leave it out or ask."""
INSTRUCTIONS_FILE_LIMIT = 16 * 1024                         # bytes; every session of every client carries the text
# JSON may escape one byte of a text file as six (`\u003c`; a UTF-8 character of 4 bytes needs 12); 1 MB more for the rest of the request.
MAX_REQUEST_BODY = 6 * TEXT_FILE_LIMIT + 1024 * 1024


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
    def sdk1_errors(handler):
        async def wrapped(ctx, params):
            try:
                return await handler(ctx, params)
            except MCPError:
                raise
            except Exception as error:
                raise MCPError(0, str(error)) from error
        return wrapped

    @sdk1_errors
    async def list_tools(ctx, params):
        return types.ListToolsResult(tools=await anyio.to_thread.run_sync(adapter().list_tools))

    async def call_tool(ctx, params):
        # Adapter validates after checking the current caller's write gate; the SDK
        # tool cache is shared and is never an authorization source.
        try:
            return await anyio.to_thread.run_sync(lambda: adapter().call_tool(params.name, params.arguments or {}))
        except Exception as error:
            return types.CallToolResult(content=[types.TextContent(type='text', text=str(error))], is_error=True)

    @sdk1_errors
    async def list_resources(ctx, params):
        return types.ListResourcesResult(resources=[
            types.Resource(uri=uri, name=uri, mime_type='application/yaml' if uri.endswith('openapi') else 'application/json')
            for uri in contract()['x-mcp']['resources'] if '{' not in uri])

    @sdk1_errors
    async def list_resource_templates(ctx, params):
        return types.ListResourceTemplatesResult(resource_templates=[
            types.ResourceTemplate(uri_template=uri, name=uri, mime_type='application/json')
            for uri in contract()['x-mcp']['resources'] if '{' in uri])

    @sdk1_errors
    async def read_resource(ctx, params):
        try:
            # SDK 1 parsed the address as AnyUrl, which resolves `..` segments and percent-encodes; without it brickwork://copies/.. leaves its path.
            uri = str(AnyUrl(params.uri))
        except ValidationError:
            # Leave out the pydantic text so the answer matches SDK 1's bare parameter error.
            raise MCPError(types.INVALID_PARAMS, 'Invalid request parameters', '') from None
        content = await anyio.to_thread.run_sync(lambda: adapter().read_resource(uri))
        mime_type = 'application/yaml' if uri.endswith('openapi') else 'application/json'
        return types.ReadResourceResult(contents=[types.TextResourceContents(uri=uri, text=content, mime_type=mime_type)])

    # On the 2026-07-28 protocol the SDK would otherwise build the whole tool list before every call to check Mcp-Param-* headers,
    # which none of our tools declares.
    return Server('brickwork', version=__version__, instructions=text, get_tool_input_schema=lambda name: None,
                  on_list_tools=list_tools, on_call_tool=call_tool, on_list_resources=list_resources,
                  on_list_resource_templates=list_resource_templates, on_read_resource=read_resource)


async def serve_stdio(adapter, text=INSTRUCTIONS):
    server = protocol(lambda: adapter, text)
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


def http_app(flask_app, *, allow_write=False, text=INSTRUCTIONS):
    """ASGI host: /mcp plus the same Flask application's WSGI routes."""
    from ...app import SECURITY_HEADERS
    current = ContextVar('brickwork_mcp_adapter')
    server = protocol(current.get, text)
    manager = StreamableHTTPSessionManager(server, stateless=True, json_response=True, max_request_body_size=MAX_REQUEST_BODY)

    async def endpoint(scope, receive, send):
        from starlette.requests import Request
        head = Request(scope).headers
        header = head.get('authorization', '')
        token = header[7:] if header.startswith('Bearer ') else ''
        client = (scope.get('client') or (None,))[0]
        forwarded = head.getlist('x-forwarded-for')             # joined as the WSGI side does for the web pages
        adapter = Adapter(InProcessClient(flask_app, token, remote_addr=client, forwarded_for=','.join(forwarded) if forwarded else None),
                          allow_write=allow_write)
        # The token is checked before the manager reads the body: a stranger cannot make the server take in a large one.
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

    inner = Starlette(routes=[Route('/mcp', MCP(), methods=['GET', 'POST', 'DELETE']),
                              Mount('/', app=WSGIMiddleware(flask_app))], lifespan=lifespan)

    # Around Starlette, not a middleware of it: Starlette makes its own 500 answer outside the user middleware.
    async def secured(scope, receive, send):
        if scope['type'] != 'http':
            await inner(scope, receive, send)
            return

        async def send_secured(message):
            if message['type'] == 'http.response.start':
                message.setdefault('headers', [])
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    headers.setdefault(name, value)             # the Flask app's answers carry them already
            await send(message)

        await inner(scope, receive, send_secured)

    return secured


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
        # uvicorn by default trusts X-Forwarded-* from 127.0.0.1; only BW_TRUSTED_PROXIES may decide.
        uvicorn.run(http_app(app, allow_write=allow_write, text=text), host=host, port=port, proxy_headers=False)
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
