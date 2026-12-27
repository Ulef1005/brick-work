"""The routes of custom sets (#13): create one with its first copy, change its number and details, preview a parts list, add or
remove its own photo and PDF (#1873), list, match or refuse the open lines of parts lists (#1875), and compare or import a new
version of a set's parts list (#1876)."""
from flask import jsonify, request

from ..core import admin, custom_items, custom_match, custom_version, errors
from ..core.secrets import secret_values
from ..store4 import custom_items as store
from . import database, items, route
from .read import arguments as read_arguments, bodies, clean, integer_id, page, reading, record
from .writes import SPEC, Done, arguments, identified, upload_fields, write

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
    """Gives the new custom set and its copy. A parts file is read and a photo or PDF is checked here, outside any transaction; the
    returned callable writes. The core refuses a taken number as `Conflict` (409), as it does a changed file, any other number as
    `ValidationFailed` and a text or a bad photo or PDF as ValueError (both 422)."""
    if len(body.get('note') or '') > MAX_NOTE:
        raise errors.ValidationFailed(f'note takes at most {MAX_NOTE} characters')
    parts = None
    if 'parts_file' in content:
        data, file_name = content['parts_file']
        parts = custom_items.chosen_parts(db, data, file_name, choices=body.get('choices'), digest=body.get('parts_digest'))
    elif 'choices' in body or 'parts_digest' in body:
        raise errors.ValidationFailed('choices and parts_digest need a parts_file')
    photo = custom_items.checked_photo(content['photo'][0]) if 'photo' in content else None
    instructions = custom_items.checked_instructions(content['instructions'][0]) if 'instructions' in content else None

    def run():
        via, actor = admin.origin()
        fields = {key: body.get(key) for key in ('number', 'designer', 'link', 'licence', 'condition', 'note')}
        made = custom_items.add(db, name=body['name'], own_design=body.get('own_design', False), parts=parts, photo=photo,
                                instructions=instructions, **fields, via=via, actor=actor)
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


# ---------- a new version of the parts list ----------

@route('/custom-sets/<id>/versions/preview', 'POST')
def post_custom_sets_by_id_versions_preview(id):
    """What importing a parts file into this set would do. Nothing is written: no replay record and no claim row, so an
    Idempotency-Key is ignored."""
    if request.mimetype != 'multipart/form-data':
        raise errors.UnsupportedMediaType()
    spec = SPEC['post_custom_sets_by_id_versions_preview']
    arguments(spec)
    form, content = upload_fields(spec)
    data, file_name = content['parts_file']
    db = database()
    with items.snapshot(db):
        item_id = _live_set_id(db, id)
        choices = form.get('choices')
        parts = custom_items.previewed_parts(db, data, file_name, choices=choices, digest=form.get('parts_digest'))
        return jsonify(data=clean(custom_version.compare(db, item_id, parts, choices), secret_values()))


@route('/custom-sets/<id>/versions', 'POST')
@write(detached=True)
def post_custom_sets_by_id_versions(db, body, content, id):
    """Import a parts list as the set's next version. The file is read outside any transaction; the returned callable writes."""
    item_id = _live_set_id(db, id)
    data, file_name = content['parts_file']
    choices = body.get('choices')
    parts = custom_items.previewed_parts(db, data, file_name, choices=choices, digest=body.get('parts_digest'))

    def run():
        via, actor = admin.origin()
        done = custom_version.import_version(db, item_id, parts, choices=choices, base_version_id=body.get('base_version_id'),
                                             via=via, actor=actor)
        return Done({key: done[key] for key in ('item_id', 'version_id', 'copies')}, done['event_id'])
    return run


@route('/custom-sets/<id>', 'PATCH')
@write
def patch_custom_sets_by_id(db, body, id):
    """Gives the custom set after a change. The event is None when nothing differs."""
    item_id = _set_id(id)
    via, actor = admin.origin()
    fields = {key: body.get(key) for key in ('name', 'number', 'designer', 'link', 'licence')}
    changed = custom_items.change(db, item_id, **fields, via=via, actor=actor)
    return Done(_entry(db, item_id), changed['event_id'])


# ---------- the open lines of parts lists ----------

@route('/custom-sets/open-lines')
@reading
def get_custom_sets_open_lines(db):
    """The open lines of every live custom set, by set name and position."""
    args = read_arguments()
    # `number` is the sort key: the running number keeps the order `open_lines` gives
    records = [record(line['id'], f'{n:08d}', name=line['set_name'], also=f"{line['set_number'] or ''} {line['raw_no'] or ''}", index=n,
                      row=line)
               for n, line in enumerate(custom_match.open_lines(db))]

    def build(chosen):
        lines = [r['row'] for r in chosen]
        suggested = [x['suggested'] for x in lines if x['suggested']]
        book = bodies(db, items=[*(x['item_id'] for x in lines), *(s['item_id'] for s in suggested)],
                      colors=[s['color_id'] for s in suggested])
        return [{'id': x['id'], 'set': book.item(x['item_id']), 'state': x['state'], 'raw_number': x['raw_no'],
                 'raw_color': x['raw_color'], 'raw_name': x['raw_name'], 'quantity': x['quantity'], 'is_spare': x['is_spare'],
                 'suggested': x['suggested'] and {'item': book.item(x['suggested']['item_id']),
                                                  'color': book.color(x['suggested']['color_id'])}}
                for x in lines]
    return page(records, args, build=build)


def _answered(line_id, done, state, copies):
    return Done({'line_id': line_id, 'item_id': done['item_id'], 'state': state, 'copies': copies}, done['event_id'])


@route('/custom-sets/lines/<line_id>/match', 'POST')
@write
def post_custom_sets_lines_by_line_id_match(db, body, line_id):
    """Match an open line to the `item` (and `color`) sent, or without them confirm the similar part of an inferred line."""
    line = integer_id(line_id, 'open line')
    body = body or {}
    item_id = color_id = None
    if 'item' in body:
        item_id, color_id = identified(db, body['item'], body.get('color'))
    elif 'color' in body:
        raise errors.ValidationFailed('color needs an item')
    via, actor = admin.origin()
    done = custom_match.match(db, line, item_id, color_id, via=via, actor=actor)
    return _answered(line, done, 'matched', done['copies'])


@route('/custom-sets/lines/<line_id>/refuse', 'POST')
@write
def post_custom_sets_lines_by_line_id_refuse(db, body, line_id):
    """"Not this part": the inferred line becomes unmatched and no copy is touched."""
    line = integer_id(line_id, 'open line')
    via, actor = admin.origin()
    return _answered(line, custom_match.refuse(db, line, via=via, actor=actor), 'unmatched', 0)


# ---------- the photo and the PDF (admin only) ----------

def _live_set_id(db, text):
    """The id of a live custom set, else 404: asked before a file is looked at, so another set is 404 whatever is sent."""
    item_id = _set_id(text)
    if not custom_items.is_custom(db, item_id) or custom_items.taken_back(db, item_id):
        raise errors.NotFound('No such custom set')
    return item_id


def _file_write(db, item_id, function, *content):
    """Run one core write of the set's photo or PDF and answer with the set and its event."""
    via, actor = admin.origin()
    done = function(db, item_id, *content, via=via, actor=actor)
    return Done(_entry(db, item_id), done['event_id'])


@route('/custom-sets/<id>/photo', 'POST')
@write(detached=True)
def post_custom_sets_by_id_photo(db, body, content, id):
    """Add or replace the set's photo. The image is decoded outside any transaction; the returned callable writes."""
    item_id = _live_set_id(db, id)
    image = custom_items.checked_photo(content)
    return lambda: _file_write(db, item_id, custom_items.set_photo, image)


@route('/custom-sets/<id>/instructions', 'POST')
@write(detached=True)
def post_custom_sets_by_id_instructions(db, body, content, id):
    """Add or replace the set's PDF. The file is checked outside any transaction; the returned callable writes."""
    item_id = _live_set_id(db, id)
    checked = custom_items.checked_instructions(content)
    return lambda: _file_write(db, item_id, custom_items.set_instructions, checked)


@route('/custom-sets/<id>/photo', 'DELETE')
@write
def delete_custom_sets_by_id_photo(db, body, id):
    return _file_write(db, _set_id(id), custom_items.remove_photo)


@route('/custom-sets/<id>/instructions', 'DELETE')
@write
def delete_custom_sets_by_id_instructions(db, body, id):
    return _file_write(db, _set_id(id), custom_items.remove_instructions)
