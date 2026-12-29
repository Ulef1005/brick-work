"""#2017: the saved views of the Sets list in the browser: the writes, the CSV of one view and the views of the Sets page."""
import sqlite3

from flask import abort, jsonify, url_for
from flask_login import login_required

from ..core import errors, list_exports, saved_views
from ..core.known_secrets import known_secrets
from .admin_ops import open_collection as _database
from .safe_errors import public
from .views import bw_ledger_payload, csv_download, text_error, web_page

_SETTINGS = ('query', 'filters', 'sort', 'direction')
_REFUSALS = (ValueError, errors.BrickWorkError, sqlite3.Error)


def page_views(db, rows, identifier=None):
    """`(views, opened)` for the Sets page: the live views with their counts over `rows`, and the one whose id is `identifier`."""
    views = [dict(view, count=saved_views.sets(db, view, rows=rows)['count']) for view in saved_views.listing(db)]
    return views, next((view for view in views if view['id'] == identifier), None)


def _change(db, data):
    """Change a view's settings; a setting not sent keeps its stored value."""
    view = saved_views.get(db, data['id'])
    # The stored filters hold ids, so an untouched tag or flag stays the same one.
    current = {**view, 'filters': view['stored_filters']}
    return saved_views.change(db, data['id'], **{key: data.get(key, current[key]) for key in _SETTINGS})


@web_page.post('/collection/views/<action>')
@login_required
def bw_saved_view_action(action):
    data = bw_ledger_payload()
    try:
        with _database() as db:
            if action == 'create':
                made = saved_views.create(db, data['name'], **{key: data[key] for key in _SETTINGS if key in data})
                return jsonify(message='Saved', event_id=made['event_id'], view_id=made['id'], url=url_for('web.bw_sets', view=made['id']))
            elif action == 'rename':
                message, done = 'Saved', saved_views.rename(db, data['id'], data['name'])
            elif action == 'change':
                message, done = 'Saved', _change(db, data)
            elif action == 'delete':
                message, done = 'Deleted', saved_views.delete(db, data['id'])
            elif action == 'restore':
                message, done = 'Restored', saved_views.restore(db, data['id'])
            elif action == 'undo':
                saved_views.undo(db, int(data['event_id']))     # pressed again after a lost reply: "Undone" too (#1792)
                return jsonify(message='Undone')
            else:
                abort(404)
        return jsonify(message=message, event_id=done['event_id'])
    except (KeyError, TypeError, *_REFUSALS) as exc:
        return jsonify(message=public(exc, 'Nothing was saved · review the values and try again')), 400


@web_page.get('/collection/views/<identifier>/export.csv')
@login_required
def bw_saved_view_export(identifier):
    try:
        with _database(read_only=True) as db:
            rows = list_exports.view(db, saved_views.get(db, identifier))
            content = list_exports.to_csv('view', rows, secrets=known_secrets(db))
    except errors.NotFound:
        abort(404)
    except _REFUSALS as exc:
        return text_error(exc, 'The view could not be exported · try again', 400)
    return csv_download(content, 'view.csv')
