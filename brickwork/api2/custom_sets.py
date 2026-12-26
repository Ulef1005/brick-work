"""The writes of custom sets (#13): create one with its first copy, change its number and details, and preview a parts list."""
from flask import jsonify, request

from ..core import admin, custom_items, errors
from ..core.secrets import secret_values
from ..store4 import custom_items as store
from . import database, items, route
from .read import clean
from .writes import SPEC, Done, arguments, upload_fields, write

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
@write(detached=True)
def post_custom_sets(db, body, content):
    """Gives the new custom set and its copy. A parts file is read here, outside any transaction; the returned callable writes. The core
    refuses a taken number as `Conflict` (409), as it does a changed file, any other number as `ValidationFailed` and a text as
    ValueError (both 422)."""
    if len(body.get('note') or '') > MAX_NOTE:
        raise errors.ValidationFailed(f'note takes at most {MAX_NOTE} characters')
    parts = None
    if 'parts_file' in content:
        data, file_name = content['parts_file']
        parts = custom_items.chosen_parts(db, data, file_name, choices=body.get('choices'), digest=body.get('parts_digest'))
    elif 'choices' in body or 'parts_digest' in body:
        raise errors.ValidationFailed('choices and parts_digest need a parts_file')

    def run():
        via, actor = admin.origin()
        fields = {key: body.get(key) for key in ('number', 'designer', 'link', 'licence', 'condition', 'note')}
        made = custom_items.add(db, name=body['name'], own_design=body.get('own_design', False), parts=parts, **fields,
                                via=via, actor=actor)
        return Done({**_entry(db, made['item_id']), 'copy_id': made['copy_id']}, made['event_id'])
    return run


@route('/custom-sets/preview', 'POST')
def post_custom_sets_preview():
    """What a parts file holds and what was found for it. Nothing is written: no replay record and no claim row, so an
    Idempotency-Key is ignored."""
    if request.mimetype != 'multipart/form-data':
        raise errors.UnsupportedMediaType()
    spec = SPEC['post_custom_sets_preview']
    arguments(spec)
    _, content = upload_fields(spec)
    data, file_name = content['parts_file']
    db = database()
    with items.snapshot(db):
        return jsonify(data=clean(custom_items.preview(db, data, file_name), secret_values()))


@route('/custom-sets/<id>', 'PATCH')
@write
def patch_custom_sets_by_id(db, body, id):
    """Gives the custom set after a change. The event is None when nothing differs."""
    item_id = _set_id(id)
    via, actor = admin.origin()
    fields = {key: body.get(key) for key in ('name', 'number', 'designer', 'link', 'licence')}
    changed = custom_items.change(db, item_id, **fields, via=via, actor=actor)
    return Done(_entry(db, item_id), changed['event_id'])
