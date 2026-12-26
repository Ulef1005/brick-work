"""#1874: the Add screens of a custom set: the page, its two checks, the write and its Undo. The page script shows the three steps."""
import json
import re
import secrets
import sqlite3

from flask import abort, current_app, jsonify, request, url_for
from flask_login import login_required

from ..core import add, custom_items, errors, model_parts
from ..core.errors import CatalogueNotLoaded
from .admin_ops import open_collection
from .safe_errors import public
from .sync_common import _event_id, _guard
from .views import _add_database, bw_add_token, bw_collection_editable, bw_start_worker, render_no_store, web_page

_WRITE = {'via': 'app', 'actor': None}
_REQUEST_KEY = re.compile(r'[A-Za-z0-9_-]{20,64}')
_BAD_REQUEST_KEY = 'Reload the page and try again.'
_FORMATS = {'bricklink_xml': 'BrickLink XML', 'rebrickable_csv': 'Rebrickable CSV', 'ldr': 'LDraw', 'mpd': 'LDraw', 'io': 'BrickLink Studio'}
_REFUSALS = (ValueError, errors.BrickWorkError)


@web_page.app_template_global()
def custom_set_url():
    """The address of the custom set page, None where nothing can be changed."""
    return url_for('web.bw_custom_set') if bw_collection_editable() else None


def _start_worker():
    """Kick the background worker. The job is committed already: a failure here only delays it, so it never fails the request."""
    try:
        bw_start_worker()
    except Exception:      # noqa: BLE001 - the queued job stays queued; the worker picks it up when it next runs
        current_app.logger.exception('Custom set: the worker did not start')


def _sentence_of(check):
    """The sentence the core's `check` refuses an empty file with, for the page script's own check."""
    try:
        check(b'')
    except ValueError as exc:
        return str(exc)
    return ''


def _refused(refusals):
    return jsonify(error=' '.join(refusals.values()), refusals=refusals), 400


def _details():
    """The typed details of the posted form; a blank field is None (the name stays text)."""
    def text(field):
        return request.form.get(field, '').strip() or None

    return dict(name=request.form.get('name', ''), number=text('number'), own_design=request.form.get('own_design') == '1',
                designer=text('designer'), link=text('link'), licence=text('licence'))


def _checked_file(field, check, key, refusals):
    """What `check` gives for the posted file `field`, None when none was sent or it is refused (then under `key`)."""
    upload = request.files.get(field)
    if upload is None:
        return None
    try:
        return check(upload.stream.read())
    except _REFUSALS as exc:
        refusals[key] = public(exc)
        return None


def _parts_upload():
    """`(content, file name)` of the posted parts file, at most one byte more than the limit; None when none was sent."""
    upload = request.files.get('parts_file')
    if upload is None:
        return None
    return upload.stream.read(model_parts.MAX_MODEL_BYTES + 1), upload.filename or ''


def _choices():
    """The answers to the lines to confirm, None when none were sent; anything but a list of answers is a ValueError."""
    text = request.form.get('choices')
    if not text:
        return None
    try:
        choices = json.loads(text)
    except (ValueError, RecursionError):
        raise ValueError(custom_items.CHANGED_FILE) from None
    if not isinstance(choices, list) or not all(
            isinstance(choice, dict) and type(choice.get('position')) is int and isinstance(choice.get('answer'), str) for choice in choices):
        raise ValueError(custom_items.CHANGED_FILE)
    return choices


@web_page.get('/manage/add/custom')
@login_required
def bw_custom_set():
    """The page of the three steps."""
    if not bw_collection_editable():
        abort(403)
    error, colours, next_number = None, [], ''
    try:
        with _add_database(read_only=True) as db:
            colours, next_number = add.colors(db), custom_items.next_own_number(db)
            try:
                add.require_catalogue(db)
            except CatalogueNotLoaded as exc:
                error = str(exc)
    except (ValueError, sqlite3.Error, OSError):
        error = 'Brick Work database is not available. Check BW_DB_PATH and try again.'
    return render_no_store('web/toni/web/custom_set_add.html', error=error, csrf_token=bw_add_token(),
                           request_key=secrets.token_urlsafe(24), colours=colours, next_number=next_number,
                           bad_file=custom_items.BAD_FILE, too_large=custom_items.FILE_TOO_LARGE,
                           bad_photo=_sentence_of(custom_items.checked_photo), bad_pdf=_sentence_of(custom_items.checked_instructions))


@web_page.post('/manage/add/custom/details')
@login_required
def bw_custom_set_details():
    """Check the details and the photo of step 1; nothing is stored."""
    _guard()
    try:
        with open_collection(read_only=True) as db:
            refusals = custom_items.detail_refusals(db, **_details())
    except _REFUSALS as exc:
        return _refused({'add': public(exc)})
    _checked_file('photo', custom_items.checked_photo, 'photo', refusals)
    return _refused(refusals) if refusals else jsonify(ok=True)


@web_page.post('/manage/add/custom/parts')
@login_required
def bw_custom_set_parts():
    """What the parts file of step 2 holds and what was found for it; nothing is stored."""
    _guard()
    upload = _parts_upload()
    if upload is None:
        return _refused({'parts': custom_items.BAD_FILE})
    try:
        with open_collection(read_only=True) as db:
            found = custom_items.preview(db, *upload)
    except _REFUSALS as exc:
        return _refused({'parts': public(exc)})
    groups = {group: found[group] for group in ('matched', 'to_confirm', 'not_matched')}
    if not any(group['lines'] for group in groups.values()):
        return _refused({'parts': custom_items.NO_PARTS})
    return jsonify(format=_FORMATS[found['format']], digest=found['digest'], **groups)


def _answer(db, made):
    return jsonify(**custom_items.shown(db, made['item_id']), url=url_for('web.bw_collection_item', item_id=made['item_id']),
                   event_id=made['event_id'])


def _add(db, key):
    """Check everything, outside any transaction, then make the set; every refusal is named by its field."""
    details = _details()
    refusals = custom_items.detail_refusals(db, **details)
    photo = _checked_file('photo', custom_items.checked_photo, 'photo', refusals)
    parts, upload = None, _parts_upload()
    if upload is not None:
        try:
            parts = custom_items.chosen_parts(db, *upload, choices=_choices(), digest=request.form.get('parts_digest') or None)
        except _REFUSALS as exc:
            refusals['parts'] = public(exc)
    instructions = _checked_file('instructions', custom_items.checked_instructions, 'pdf', refusals)
    if refusals:
        made = custom_items.added_by(db, key)         # a press running at the same time may have made the set and taken its number
        return _answer(db, made) if made else _refused(refusals)
    try:
        made = custom_items.add(db, **details, parts=parts, photo=photo, instructions=instructions, request_key=key, **_WRITE)
    except (errors.Conflict, errors.ValidationFailed) as exc:          # the number, taken since it was checked
        return _refused({'number': public(exc)})
    if instructions is not None:
        _start_worker()                                                # the PDF's thumbnail job
    return _answer(db, made)


@web_page.post('/manage/add/custom')
@login_required
def bw_custom_set_add():
    """Make the set of the three steps. A repeated press answers with the first one's result."""
    _guard()
    key = request.form.get('request', '')
    if not _REQUEST_KEY.fullmatch(key):
        return _refused({'add': _BAD_REQUEST_KEY})
    try:
        with open_collection() as db:
            made = custom_items.added_by(db, key)
            return _answer(db, made) if made else _add(db, key)
    except _REFUSALS as exc:
        return _refused({'add': public(exc)})


@web_page.post('/manage/add/custom/undo')
@login_required
def bw_custom_set_undo():
    """Take a creation back."""
    _guard()
    event_id = _event_id(request.form.get('event_id'))
    if event_id is None:
        abort(404)
    try:
        with open_collection() as db:
            custom_items.undo_added(db, event_id, **_WRITE)
    except errors.NotFound:
        abort(404)
    except _REFUSALS as exc:
        return jsonify(error=public(exc)), 400
    return jsonify(message='This add was undone.')
