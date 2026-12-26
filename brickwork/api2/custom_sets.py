"""The writes of custom sets (#13): create one with its first copy, and change its number and details."""
from ..core import admin, custom_items, errors
from ..store4 import custom_items as store
from . import items, route
from .writes import Done, write

MAX_NOTE = 10000


def _entry(db, item_id):
    """Gives the `data` of a custom set write (without copy_id): the set as its rows hold it now."""
    found = store.details(db, [item_id])[item_id]
    name = db.execute('SELECT name FROM main.item WHERE id=?', (item_id,)).fetchone()[0]
    return {'item_id': item_id, 'name': name, **found}


def _set_id(text):
    try:
        return items.item_id(text)
    except errors.NotFound:
        raise errors.NotFound('No such custom set') from None


@route('/custom-sets', 'POST')
@write
def post_custom_sets(db, body, content):
    """Gives the new custom set and its copy. No file is taken yet, so `content` is empty. The core refuses a taken number as
    `Conflict` (409), any other number as `ValidationFailed` and a text as ValueError (both 422)."""
    if len(body.get('note') or '') > MAX_NOTE:
        raise errors.ValidationFailed(f'note takes at most {MAX_NOTE} characters')
    via, actor = admin.origin()
    fields = {key: body.get(key) for key in ('number', 'designer', 'link', 'licence', 'condition', 'note')}
    made = custom_items.add(db, name=body['name'], own_design=body.get('own_design', False), **fields, via=via, actor=actor)
    return Done({**_entry(db, made['item_id']), 'copy_id': made['copy_id']}, made['event_id'])


@route('/custom-sets/<id>', 'PATCH')
@write
def patch_custom_sets_by_id(db, body, id):
    """Gives the custom set after a change. The event is None when nothing differs."""
    item_id = _set_id(id)
    via, actor = admin.origin()
    fields = {key: body.get(key) for key in ('name', 'number', 'designer', 'link', 'licence')}
    changed = custom_items.change(db, item_id, **fields, via=via, actor=actor)
    return Done(_entry(db, item_id), changed['event_id'])
