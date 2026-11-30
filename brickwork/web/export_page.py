"""The Export page (issue #523, slice 2): one stateless GET flow for every file Brick Work writes.

The choices are in the query string, the file is built on each request from `core.export_page`, and nothing is
stored: opening a step directly works and no step can change the collection.
"""
from datetime import datetime, timezone

from flask import Response, redirect, request, url_for
from flask_login import login_required

from ..core import export_page as service
from .safe_errors import public
from .sync_views import _page, _unavailable
from .views import web_page


def _db():
    """A read-only connection: no export step may write to the collection. A missing database raises what
    `_unavailable` turns into the setup notice (#68), as on the other Sync pages."""
    from contextlib import closing
    from ..core.connect import connect
    from .admin_ops import brickwork_path
    return closing(connect(brickwork_path(), read_only=True))


STEPS = ('Choose what', 'Choose format', 'Preview', 'Run', 'Result')
TEMPLATE = 'web/toni/web/bw_sync_export.html'
KIND = 'wishlist'                                  # the only kind until the next one is built


def _now():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def _no_store(response):
    response.headers['Cache-Control'] = 'no-store'
    return response


def _render(screen, step, **context):
    return _page(TEMPLATE, title='Export · Wishlist', label='Export · Wishlist',
                 steps=STEPS, step=step, screen=screen, **context)


def _bad(exc, fallback):
    """A bad choice comes back as the choose screen, with the warning in its banner and status 400."""
    try:
        with _db() as db:
            choices = service.choices(db, KIND)             # still offer the live lists to choose from
    except ValueError:
        choices = []
    formats = service.KINDS[KIND]['formats']
    asked = request.args.get('list')
    fmt = request.args.get('format') if request.args.get('format') in formats else formats[0]
    return _render('choose', 1, kind=KIND, kinds=service.KINDS, choices=choices,
                   choice=asked if any(entry['id'] == asked for entry in choices) else '',   # never a silent swap
                   fmt=fmt, name=request.args.get('name') or '', built=None, finished=None,
                   error=public(exc, fallback)), 400


def _state(db, kind):
    """Read the query string, fill in the defaults and build the file once for this request."""
    info = service.KINDS.get(kind)
    if info is None:
        raise ValueError('Choose what to export')
    choices = service.choices(db, kind)
    if not choices:
        raise ValueError('Add a wishlist before exporting')
    choice = request.args.get('list') or choices[0]['id']
    fmt = request.args.get('format') or next(iter(info['formats']))
    name = request.args.get('name') or service.default_name(kind, fmt, choice, datetime.now(timezone.utc).date())
    built = service.build(db, kind, choice, fmt)
    return dict(kind=kind, kinds=service.KINDS, choices=choices, choice=choice, fmt=fmt, name=name,
                safe=service.safe_name(name, fmt), built=built,
                current=next((entry for entry in choices if entry['id'] == choice), None))


@web_page.get('/workbench/sync/export')
@login_required
@_unavailable
def bw_export_page():
    return _no_store(redirect(url_for('web.bw_export_choose', kind=KIND)))


@web_page.get('/workbench/sync/export/<kind>')
@login_required
@_unavailable
def bw_export_choose(kind):
    try:
        with _db() as db:
            state = _state(db, kind)
    except ValueError as exc:
        return _bad(exc, 'This export could not be prepared')
    return _render('choose', 1, **state)


@web_page.get('/workbench/sync/export/<kind>/preview')
@login_required
@_unavailable
def bw_export_preview(kind):
    try:
        with _db() as db:
            state = _state(db, kind)
    except ValueError as exc:
        return _bad(exc, 'The preview could not be read')
    return _render('preview', 3, **state)


@web_page.get('/workbench/sync/export/<kind>/result')
@login_required
@_unavailable
def bw_export_result(kind):
    try:
        with _db() as db:
            state = _state(db, kind)
    except ValueError as exc:
        return _bad(exc, 'This export is not available')
    return _render('result', 5, finished=_now(), **state)


@web_page.get('/workbench/sync/export/<kind>/file')
@login_required
@_unavailable
def bw_export_file(kind):
    try:
        with _db() as db:
            state = _state(db, kind)
    except ValueError as exc:
        return _no_store(Response(public(exc, 'This export is not available'), status=400, mimetype='text/plain'))
    response = Response(state['built']['content'], mimetype=state['built']['mimetype'])
    response.headers['Content-Disposition'] = 'attachment; filename=' + state['safe']
    return _no_store(response)
