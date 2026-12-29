"""Saved views of the Sets list (#2016): list, read, the sets and CSV of one view, and create, change, delete and restore.

A view is a `saved_view` row with a uuid hex id. The core (`core/saved_views.py`) checks names, filters and sorts and writes the
receipts; a missing or deleted view is 404."""
from flask import Response

from ..core import collection, list_exports, saved_views
from ..core.known_secrets import known_secrets
from . import route
from .read import arguments, bodies, flag, page, reading, record, respond
from .writes import Done, write

SETTINGS = ('query', 'filters', 'sort', 'direction')


def view_body(view):
    # The single place for the View body: use it rather than writing a copy. `count` is given by the list only.
    keys = ('id', 'name', 'query', 'filters', 'sort', 'direction', 'gone', 'has_gone', 'created_at', 'updated_at', 'archived_at', 'count')
    return {key: view[key] for key in keys if key in view}


def _deleted_views(db):
    """The deleted views, each with its set count."""
    found = db.execute('SELECT id FROM main.saved_view WHERE archived_at IS NOT NULL').fetchall()
    if not found:
        return []
    rows = collection.listing(db, 'S')
    views = [saved_views.get(db, r['id'], include_archived=True) for r in found]
    for view in views:
        view['count'] = saved_views.sets(db, view, rows=rows)['count']
    return views


@route('/views')
@reading
def get_views(db):
    args = arguments()
    archived = flag(args, 'archived')
    views = saved_views.listing(db)
    if archived:
        views = sorted(views + _deleted_views(db), key=lambda v: (v['name'].casefold(), v['id']))
    records = [record(v['id'], v['name'], name=v['name'], archived_at=v['archived_at'], index=n, _body=view_body(v))
               for n, v in enumerate(views)]
    # `archived=true` includes the deleted views, as for /wishlists; `false` is the default.
    return page(records, {k: v for k, v in args.items() if k != 'archived' or archived}, default_sort='index')


@route('/views/<id>')
@reading
def get_views_by_id(db, id):
    arguments()
    return respond(view_body(saved_views.get(db, id)))


@route('/views/<id>/sets')
@reading
def get_views_by_id_sets(db, id):
    """The sets of the view in the view's order, each with the copies that match."""
    args = arguments()
    found = saved_views.sets(db, saved_views.get(db, id))['rows']
    records = [record(r['item_id'], r.get('item_no') or r.get('number') or '', name=r.get('name') or '', index=n, row=r)
               for n, r in enumerate(found)]

    def build(chosen):
        rows = [r['row'] for r in chosen]
        book = bodies(db, items=[r['item_id'] for r in rows])
        return [{'set': book.item(r['item_id']), 'copy_ids': r['matching_ids']} for r in rows]
    return page(records, args, default_sort='index', build=build)


@route('/views/<id>/export.csv')
@reading
def get_views_by_id_export_csv(db, id):
    arguments()
    rows = list_exports.view(db, saved_views.get(db, id))
    content = list_exports.to_csv('view', rows, secrets=known_secrets(db))
    return Response(content, mimetype='text/csv', headers={'Content-Disposition': 'attachment; filename=view.csv'})


# ---------- writes ----------

def _written(db, identifier, event_id):
    """The answer of a view write: the view as it is now (deleted ones too) and its event."""
    return Done(view_body(saved_views.get(db, identifier, include_archived=True)), event_id)


@route('/views', 'POST')
@write
def post_views(db, body):
    made = saved_views.create(db, body['name'], **{key: body[key] for key in SETTINGS if key in body})
    return _written(db, made['id'], made['event_id'])


@route('/views/<id>', 'PATCH')
@write
def patch_views_by_id(db, body, id):
    """Rename and/or change a view; a setting not sent keeps its value. The event is None when nothing differs."""
    view = saved_views.get(db, id)                                                 # a deleted view is 404 here
    event_id = None
    if 'name' in body:
        event_id = saved_views.rename(db, id, body['name'])['event_id']
    if any(key in body for key in SETTINGS):
        # The stored filters hold ids, so an untouched tag or flag stays the same one.
        current = {**view, 'filters': view['stored_filters']}
        changed = saved_views.change(db, id, **{key: body.get(key, current[key]) for key in SETTINGS})
        event_id = changed['event_id'] or event_id
    return _written(db, id, event_id)


@route('/views/<id>', 'DELETE')
@write
def delete_views_by_id(db, body, id):
    saved_views.get(db, id)                                                        # a deleted view is 404 here
    return _written(db, id, saved_views.delete(db, id)['event_id'])


@route('/views/<id>/restore', 'POST')
@write
def post_views_by_id_restore(db, body, id):
    return _written(db, id, saved_views.restore(db, id)['event_id'])
