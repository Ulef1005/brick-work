"""#1458: the writes of the instruction folder: scan it, assign a file to a set or ignore it. Undo runs through the collection's Undo."""
import sqlite3

from flask import abort, jsonify, render_template, request
from flask_login import login_required

from ..core import admin, instruction_folder_page, instruction_scan
from ..core.sources.base import audit_origin
from . import views
from .admin_ops import open_collection
from .safe_errors import public
from .sync_common import _guard
from .views import web_page

NOT_SAVED = 'Nothing was saved · review the values and try again'


def _written(work, *, worker=False):
    """Run `work(db)` and answer with what it returns; `worker` wakes the worker once the write is committed."""
    try:
        with open_collection(require_catalogue=False) as db, audit_origin('app'):
            answer = work(db)
    except (ValueError, sqlite3.Error, OSError) as exc:      # a BrickWorkError is a ValueError
        return jsonify(message=public(exc, NOT_SAVED)), 400
    if worker:
        views.bw_start_worker()
    return jsonify(answer)


@web_page.post('/manage/instructions/folder/scan')
@login_required
def bw_instruction_folder_scan():
    """Queue a scan; one that is already on its way answers instead of a second one."""
    _guard()
    return _written(lambda db: dict(message='Scan queued', job_id=instruction_scan.queue_scan(db, via='app')), worker=True)


@web_page.post('/manage/instructions/folder/<int:identifier>/assign')
@login_required
def bw_instruction_folder_assign(identifier):
    """Link a file to the set of the posted number."""
    _guard()
    number = request.form.get('number', '')

    def work(db):
        item_id = admin.instruction_target(db, 'S', number)
        return dict(message='Linked to the set', event_id=instruction_scan.assign(db, identifier, item_id))

    return _written(work, worker=True)


@web_page.post('/manage/instructions/folder/assign-suggested')
@login_required
def bw_instruction_folder_assign_suggested():
    """Link every file with one clear suggestion, under one Undo."""
    _guard()

    def work(db):
        result = instruction_scan.assign_suggested(db)
        return dict(message=instruction_scan.assigned_text(result), event_id=result.event_id)

    return _written(work, worker=True)


@web_page.post('/manage/instructions/folder/<int:identifier>/ignore')
@login_required
def bw_instruction_folder_ignore(identifier):
    """Take a file off the list."""
    _guard()
    return _written(lambda db: dict(message='Ignored', event_id=instruction_scan.ignore(db, identifier, True)))


@web_page.post('/manage/instructions/folder/<int:identifier>/stop-ignoring')
@login_required
def bw_instruction_folder_stop_ignoring(identifier):
    """List an ignored file again."""
    _guard()
    return _written(lambda db: dict(message='Listed again', event_id=instruction_scan.ignore(db, identifier, False)))


@web_page.get('/manage/instructions/folder/state')
@login_required
def bw_instruction_folder_state():
    """The current state of the instruction folder section, as JSON for polling and refreshing."""
    can_edit = views.bw_collection_editable()
    with open_collection(read_only=True, require_catalogue=False) as db:
        st = instruction_folder_page.state(db)
    html = render_template('web/toni/web/instruction_folder_section.html',
                           folder=st, can_edit=can_edit, csrf_token=views.bw_add_token(), only_rows=False)
    found = st['scanning_count'] if st['status'] == 'scanning' else st['found']
    response = jsonify(status=st['status'], found=found, html=html)
    response.headers['Cache-Control'] = 'no-store'
    return response


@web_page.get('/manage/instructions/folder/sets')
@login_required
def bw_instruction_folder_sets():
    """The sets that match a search, for the Choose a set sheet."""
    try:
        with open_collection(read_only=True, require_catalogue=False) as db:
            found = instruction_folder_page.sets(db, request.args.get('q', '')[:100])
    except (ValueError, sqlite3.Error, OSError) as exc:
        return jsonify(message=public(exc, 'Catalogue is not available')), 400
    response = jsonify(items=found)
    response.headers['Cache-Control'] = 'no-store'
    return response


@web_page.get('/manage/instructions/folder/files')
@login_required
def bw_instruction_folder_files():
    """Next page of rows for the instruction folder section as HTML."""
    which = request.args.get('which', 'open')
    if which not in ('open', 'ignored', 'missing'):
        abort(400)
    raw_offset = request.args.get('offset', '0')
    raw_limit = request.args.get('limit', str(instruction_folder_page.PAGE_SIZE))
    try:
        offset = int(raw_offset)
        limit = int(raw_limit)
    except (TypeError, ValueError):
        abort(400)
    if offset < 0 or limit < 1:
        abort(400)
    limit = min(limit, instruction_folder_page.MAX_LIMIT)
    can_edit = views.bw_collection_editable()
    with open_collection(read_only=True, require_catalogue=False) as db:
        result = instruction_folder_page.files(db, which, offset, limit)
    html = render_template(
        'web/toni/web/instruction_folder_section.html',
        page=result, can_edit=can_edit, csrf_token=views.bw_add_token(), only_rows=True,
    )
    response = views.current_app.response_class(html, mimetype='text/html')
    response.headers['Cache-Control'] = 'no-store'
    return response
