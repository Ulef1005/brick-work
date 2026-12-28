"""#1458: the writes of the instruction folder: scan it, assign a file to a set or ignore it. Undo runs through the collection's Undo."""
import sqlite3

from flask import jsonify, request
from flask_login import login_required

from ..core import admin, instruction_scan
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


def _linked_text(linked, left_out):
    text = '1 file linked to its set' if linked == 1 else f'{linked:,} files linked to their sets'
    return text + (f' · {left_out:,} could not be read as a PDF' if left_out else '')


@web_page.post('/manage/instructions/folder/assign-suggested')
@login_required
def bw_instruction_folder_assign_suggested():
    """Link every file with one clear suggestion, under one Undo."""
    _guard()

    def work(db):
        event, linked, left_out = instruction_scan.assign_suggested(db)
        return dict(message=_linked_text(linked, left_out), event_id=event)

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
