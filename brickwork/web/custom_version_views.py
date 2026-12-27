"""#1877: the "New version" page of a custom set: the page, the comparison and the import. Undo runs through the collection's Undo."""
import secrets
import sqlite3

from flask import abort, jsonify, request, url_for
from flask_login import login_required

from ..core import add, custom_items, custom_version, errors
from ..core.errors import CatalogueNotLoaded
from ..store4 import custom_items as store
from .admin_ops import open_collection
from .custom_set_views import _FORMATS, _REFUSALS, _REQUEST_KEY, _WRITE, _choices, _parts_upload, _refused
from .custom_version_page import copies_text, older_text
from .safe_errors import public
from .sync_common import _guard
from .views import _add_database, bw_add_token, bw_collection_editable, render_no_store, web_page


@web_page.get('/collection/item/<int:item_id>/new-version')
@login_required
def bw_custom_version(item_id):
    """Choose a file, see what it would change, replace the list; a set without a list imports its first one here."""
    if not bw_collection_editable():
        abort(403)
    error, colours, shown, first = None, [], dict(name='', number=''), False
    try:
        with _add_database(read_only=True) as db:
            custom_items._require_live(db, item_id)
            shown = custom_items.shown(db, item_id)
            first = store.latest_version(db, item_id) is None
            colours = add.colors(db)
            try:
                add.require_catalogue(db)
            except CatalogueNotLoaded as exc:
                error = str(exc)
    except errors.NotFound:
        abort(404)
    except (ValueError, sqlite3.Error, OSError):
        error = 'Brick Work database is not available. Check BW_DB_PATH and try again.'
    return render_no_store('web/toni/web/custom_set_version.html', error=error, csrf_token=bw_add_token(),
                           request_key=secrets.token_urlsafe(24), colours=colours, item_id=item_id, name=shown['name'],
                           number=shown['number'], first=first, bad_file=custom_items.BAD_FILE, too_large=custom_items.FILE_TOO_LARGE)


def _sent_parts(db):
    """`(parts, choices)` of the posted file and answers; a ValueError when there is no file or it has no line."""
    upload = _parts_upload()
    if upload is None:
        raise ValueError(custom_items.BAD_FILE)
    choices = _choices()
    parts = custom_items.previewed_parts(db, *upload, choices=choices, digest=request.form.get('parts_digest') or None)
    if not parts['lines']:
        raise ValueError(custom_items.NO_PARTS)
    return parts, choices


@web_page.post('/collection/item/<int:item_id>/new-version/compare')
@login_required
def bw_custom_version_compare(item_id):
    """What the file would change; nothing is stored."""
    _guard()
    try:
        with open_collection(read_only=True) as db:
            custom_items._require_live(db, item_id)
            parts, choices = _sent_parts(db)
            found = custom_version.compare(db, item_id, parts, choices)
            # With no line to show, an older copy is the only reason left why something still happens.
            changed = any(found[group]['lines'] for group in ('new', 'different', 'removed'))
            older = [] if changed else custom_version.older_copies(db, item_id)
    except errors.NotFound:
        abort(404)
    except _REFUSALS as exc:
        return _refused({'parts': public(exc)})
    groups = [found[group] for group in ('matched', 'to_confirm', 'not_matched')]
    paragraphs = copies_text(found['copies'], first=found['base_version_id'] is None)
    if older:
        paragraphs = [older_text(older), *paragraphs]
    return jsonify(format=_FORMATS[found['format']], lines=sum(group['lines'] for group in groups),
                   parts=sum(group['parts'] for group in groups),
                   copies_text=paragraphs,
                   **{key: found[key] for key in ('digest', 'base_version_id', 'to_confirm', 'not_matched', 'new', 'different', 'removed')})


def _base_version():
    """The posted `base_version_id`, None for empty text."""
    text = request.form.get('base_version_id', '')
    if not text:
        return None
    if not (text.isascii() and text.isdigit() and len(text) <= 18):       # 18 digits always fit a database id
        raise ValueError(custom_items.CHANGED_FILE)
    return int(text)


def _import(db, item_id, key):
    custom_items._require_live(db, item_id)
    if not request.form.get('parts_digest'):
        raise ValueError(custom_items.CHANGED_FILE)
    parts, choices = _sent_parts(db)
    return custom_version.import_version(db, item_id, parts, choices=choices, base_version_id=_base_version(), request_key=key, **_WRITE)


def _answer(db, item_id, made):
    """The same for a repeated press: the import's receipt says whether the set had a list before it."""
    event = db.execute('SELECT old_value FROM main.event WHERE id=?', (made['event_id'],)).fetchone()
    done = 'replaced' if custom_items._receipt_rows(event['old_value']).get('custom_item_version') else 'imported'
    return jsonify(message=f"The parts list of {custom_items.shown(db, item_id)['name']} was {done}.",
                   url=url_for('web.bw_collection_item', item_id=item_id), event_id=made['event_id'])


@web_page.post('/collection/item/<int:item_id>/new-version/import')
@login_required
def bw_custom_version_import(item_id):
    """Replace the parts list. A repeated press answers with the first one's result."""
    _guard()
    key = request.form.get('request', '')
    if not _REQUEST_KEY.fullmatch(key):
        return _refused({'import': custom_items.USED_REQUEST})
    try:
        with open_collection() as db:
            made = custom_version.imported_by(db, item_id, key) or _import(db, item_id, key)
            return _answer(db, item_id, made)
    except errors.NotFound:
        abort(404)
    except _REFUSALS as exc:
        return _refused({'import': public(exc)})
