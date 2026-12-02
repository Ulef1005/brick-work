"""The Import page (issue #523): one page for a file of any format Brick Work reads.
The steps are the file, what it carries, a preview, the run and its result; the work lives in core.import_page.
"""
from flask import current_app, flash, redirect, request, url_for
from flask_login import login_required

from ..core import import_page as service
from .safe_errors import public
from .sync_common import LOCAL, _guard
# #907: views first, so sync_views is already loaded when views imports the sync pages
from .views import bw_collection_editable, web_page
from .sync_views import _db, _page, _unavailable

STEPS = ('Choose file', 'Choose what', 'Preview', 'Run', 'Result')
TEMPLATE = 'web/toni/web/bw_sync_import.html'


def _render(screen, step, **context):
    return _page(TEMPLATE, title='Import', label='Import', steps=STEPS, step=step, screen=screen, **context)


def _default_ticks(meta):
    return [carry['key'] for carry in meta.get('carries') or []
            if carry.get('tickable') and carry.get('count') not in (0, '0', None, '')]


def _lots(db, meta):
    if meta.get('format') != 'rebrickable_csv' or meta.get('kind') == 'sets':
        return []
    return [dict(row) for row in db.execute('SELECT id, name FROM main.lot WHERE archived_at IS NULL ORDER BY name, id')]


def _options(db, meta, form=None):
    value = form.get('lot_id') if form is not None else request.args.get('lot_id')
    return dict(lots=_lots(db, meta), lot_id=value or '')


@web_page.get('/workbench/sync/import')
@login_required
@_unavailable
def bw_import_page():
    chosen = request.args.get('format', '')
    if chosen not in service.FORMATS or service.FORMATS[chosen].get('locked'):
        chosen = next((key for key, f in service.FORMATS.items() if not f.get('locked')), '')
    return _render('file', 1, formats=service.FORMATS, chosen=chosen)


@web_page.post('/workbench/sync/import/file')
@login_required
def bw_import_file():
    _guard()
    fmt = request.form.get('format', '')
    limit_bytes = service._max_bytes(fmt)
    file = request.files.get('file')
    data, name = None, ''
    if file is not None and file.filename:
        name = file.filename
        data = file.read(limit_bytes + 1)             # one byte past the limit is enough to refuse a too-big upload
    text = request.form.get('text')
    if text is not None and not text.strip():
        text = None
    try:
        if data is not None and len(data) > limit_bytes:
            raise service._bad_file(limit_bytes)
        with _db() as db:
            meta = service.create(db, fmt, name, data=data, text=text, via='app')
    except (ValueError, *LOCAL) as exc:
        flash(public(exc, 'Choose a file to import'), 'warning')
        keep = fmt if fmt in service.FORMATS and not service.FORMATS[fmt].get('locked') else None
        return redirect(url_for('web.bw_import_page', format=keep))
    return redirect(url_for('web.bw_import_choose', id=meta['id']))


@web_page.get('/workbench/sync/import/<id>')
@login_required
@_unavailable
def bw_import_choose(id):
    with _db() as db:
        try:
            meta = service.load(db, id)
        except (ValueError, *LOCAL) as exc:
            flash(public(exc, 'This import is no longer here · choose the file again'), 'warning')
            return redirect(url_for('web.bw_import_page'))
        options = _options(db, meta)
    return _render('choose', 2, meta=meta, carries=meta.get('carries') or [], options=options, ticks=_default_ticks(meta))


@web_page.get('/workbench/sync/import/<id>/preview')
@login_required
@_unavailable
def bw_import_preview(id):
    ticks_posted = 'ticks_posted' in request.args
    raw_ticks = request.args.getlist('tick')
    with _db() as db:
        try:
            meta = service.load(db, id)
        except (ValueError, *LOCAL) as exc:
            flash(public(exc, 'This import is no longer here · choose the file again'), 'warning')
            return redirect(url_for('web.bw_import_page'))
        if meta.get('stage') == 'done':
            return redirect(url_for('web.bw_import_result', id=id))
        options = _options(db, meta)
        ticks = raw_ticks if ticks_posted else _default_ticks(meta)
        try:
            preview = service.preview(db, id, ticks=ticks, options=options)
        except (ValueError, *LOCAL) as exc:
            flash(public(exc, 'The preview could not be read'), 'warning')
            return redirect(url_for('web.bw_import_choose', id=id))
    return _render('preview', 3, meta=meta, preview=preview, ticks=ticks, options=options)


@web_page.post('/workbench/sync/import/<id>/run')
@login_required
def bw_import_run(id):
    _guard()
    from ..core.sources.base import audit_origin
    ticks_posted = 'ticks_posted' in request.form
    raw_ticks = request.form.getlist('tick')
    try:
        with _db() as db:
            meta = service.load(db, id)
            if meta.get('stage') == 'done':
                return redirect(url_for('web.bw_import_result', id=id))
            if meta.get('stage') == 'running':
                flash('This import is still running · open it again in a moment', 'warning')
                return redirect(url_for('web.bw_import_result', id=id))
            ticks = raw_ticks if ticks_posted else _default_ticks(meta)
            with audit_origin('app'):
                result = service.run(db, id, ticks=ticks, options=_options(db, meta, request.form))
    except (ValueError, *LOCAL) as exc:
        try:
            with _db() as db:
                saved = service.load(db, id)
        except Exception:
            saved = {}
        if saved.get('batches') or saved.get('event_id') or saved.get('order_id'):
            flash(public(exc, 'The import stopped early · Undo takes back what was saved'), 'warning')
            if (saved.get('counts') or {}).get('new'):
                try:
                    from .views import bw_start_worker
                    bw_start_worker()                 # best effort: the import is already saved
                except Exception:
                    current_app.logger.warning('import: worker start failed', exc_info=True)
            return redirect(url_for('web.bw_import_result', id=id))
        flash(public(exc, 'The import could not run · nothing was changed'), 'warning')
        return redirect(url_for('web.bw_import_preview', id=id))
    if (result.get('counts') or {}).get('new'):
        try:
            from .views import bw_start_worker
            bw_start_worker()                         # best effort: the import is already saved
        except Exception:
            current_app.logger.warning('import: worker start failed', exc_info=True)
    return redirect(url_for('web.bw_import_result', id=id))


@web_page.get('/workbench/sync/import/<id>/result')
@login_required
@_unavailable
def bw_import_result(id):
    with _db() as db:
        try:
            meta = service.load(db, id)
        except (ValueError, *LOCAL) as exc:
            flash(public(exc, 'This import is no longer here · choose the file again'), 'warning')
            return redirect(url_for('web.bw_import_page'))
        if meta.get('stage') == 'running':            # a live run is not a result yet: say so, and offer nothing to undo
            result = dict(stage='running', summary='Running · open it again in a moment',
                          finished=meta.get('heartbeat') or meta.get('created') or service._clock(),
                          counts=meta.get('counts') or {}, batches=[], not_imported=[],
                          undone=False, duplicate=False, partial=False)
            return _render('result', 5, meta=meta, result=result, can_undo=False)
        if meta.get('stage') != 'done':
            return redirect(url_for('web.bw_import_preview', id=id))
    result = meta.get('result') if isinstance(meta.get('result'), dict) else None
    if result is None:
        keys = ('stage', 'finished', 'counts', 'batches', 'pending', 'event_id', 'order_id', 'document_id', 'plan_id', 'summary',
                'not_imported', 'undone', 'undone_at', 'duplicate', 'partial')
        result = {key: meta[key] for key in keys if key in meta}
        meta['result'] = result
    duplicate = bool(result.get('duplicate') or meta.get('duplicate'))
    has_target = bool(result.get('batches') or result.get('pending') or meta.get('pending')
                      or result.get('event_id') or result.get('order_id'))
    can_undo = bool(meta.get('stage') == 'done' and not meta.get('undone') and not duplicate and has_target and bw_collection_editable())
    return _render('result', 5, meta=meta, result=result, can_undo=can_undo)


@web_page.post('/workbench/sync/import/<id>/undo')
@login_required
def bw_import_undo_run(id):
    _guard()
    try:
        with _db() as db:
            meta = service.load(db, id)
            if meta.get('stage') == 'running':
                flash('This import is still running · open it again in a moment', 'warning')
                return redirect(url_for('web.bw_import_result', id=id))
            service.undo(db, id)
        flash('Import undone.', 'success')
    except (ValueError, *LOCAL) as exc:
        flash(public(exc, 'The import could not be undone'), 'warning')
    return redirect(url_for('web.bw_import_result', id=id))
