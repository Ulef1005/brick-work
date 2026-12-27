"""Custom sets (#13): the reads core needs, the sentences core raises, and the writes with their Undo.

The reads and the table writes live in store4.custom_items; here are the text rules, the one receipt event of each write and the
undoers. Other core modules are imported inside the functions: they import this module."""
import csv
import hashlib
import json
import re
from contextlib import nullcontext

from ..store4 import copies, custom_items as store
from ..store4.connect import as_current, now
from ..store4.custom_items import NOT_SENT, REFUSED, NumberTaken, find, is_custom, numbers, taken_back, without
from ..store4.errors import Store4Error
from . import errors, lending
from .transaction import transaction

__all__ = ['NOT_SENT', 'REFUSED', 'add', 'apply_choices', 'change', 'checked_instructions', 'checked_photo', 'chosen_parts', 'counts',
           'find', 'in_use', 'is_custom', 'numbers', 'preview', 'previewed_parts', 'read_parts', 'readable_events_sql', 'readable_job_ids',
           'readable_jobs_sql', 'readable_sql', 'readable_value', 'remove_instructions', 'remove_photo', 'sees_files', 'set_instructions',
           'set_photo', 'taken_back', 'without']

NO_NAME = 'Enter a name.'
NO_PARTS = 'No parts were found in this file. Nothing was added.'
BAD_FILE = 'Choose a BrickLink XML, a Rebrickable CSV, an LDraw file (.ldr or .mpd) or a Studio file (.io).'
FILE_TOO_LARGE = 'The file is larger than 5 MB.'
NO_DIGEST = 'Send the digest of the preview (parts_digest) with your choices.'
CHANGED_FILE = 'The file changed since the preview. Check the preview again.'
_NO_COLOUR = 1                                                  # the colour of a minifigure line
_UNMATCHED = dict(item_id=None, color_id=None, state='unmatched')
_GROUPS = dict(matched='matched', inferred='to_confirm', unmatched='not_matched')      # state -> group of a preview
INSTRUCTIONS_LABEL = 'Instructions'
NO_PHOTO = 'This custom set has no photo.'
NO_INSTRUCTIONS = 'This custom set has no instructions.'
_FILE_TABLES = ('photo', 'instruction_file')                    # the tables of a set's own photo and PDF
_FILE_FIELDS = ('photo', 'instructions', 'remove_photo', 'remove_instructions')         # the event fields of their writes
USED_REQUEST = 'Reload the page and try again.'                 # a request key that is malformed, or whose set was undone
_REQUEST_PREFIX = 'custom-set:'                                 # the operation key of a creation with a request key


def apply_choices(parts, choices):
    """A new `parts` with the user's answers to its inferred lines; `parts` itself is not changed.

    `choices` is a list of `{'position': int, 'answer': 'confirm'|'refuse'}`: confirm makes the line matched, refuse makes it unmatched.
    A position that is no inferred line or is given twice, and any other answer, is `errors.ValidationFailed`."""
    lines = [dict(line) for line in parts['lines']]
    by_position = {line['position']: line for line in lines}
    answered = set()
    for choice in choices:
        position, answer = choice['position'], choice['answer']
        if position in answered:
            raise errors.ValidationFailed(f'Line {position + 1} is answered twice.')
        answered.add(position)
        line = by_position.get(position)
        if line is None or line['state'] != 'inferred':
            raise errors.ValidationFailed(f'Line {position + 1} has nothing to confirm.')
        if answer == 'confirm':
            line['state'] = 'matched'
        elif answer == 'refuse':
            line.update(state='unmatched', item_id=None, color_id=None)
        else:
            raise errors.ValidationFailed(f'Line {position + 1} can only be confirmed or refused.')
    return dict(parts, lines=lines)


# ---------- reading a parts list from a file ----------

def read_parts(db, content, file_name):
    """The parts list of a file (`content` is bytes), matched to items; nothing is stored. Gives `dict(format, file_name, digest, lines)`.

    `digest` is over the lines as read, before matching. A file that is none of the four kinds, one over the size limit and one without
    a line are a ValueError; a model file is refused as `model_parts.read` refuses it."""
    from . import model_parts

    name = re.split(r'[\\/]', file_name)[-1] if isinstance(file_name, str) else ''
    if not name or '\x00' in name or not isinstance(content, (bytes, bytearray)):
        raise ValueError(BAD_FILE)
    if len(content) > model_parts.MAX_MODEL_BYTES:
        raise ValueError(FILE_TOO_LARGE)
    extension = name.lower().rpartition('.')[2] if '.' in name else ''
    if extension in ('ldr', 'mpd', 'io'):
        file_format, lines = extension, _model_lines(db, bytes(content), name)
    elif extension in ('xml', 'csv'):
        file_format, lines = _list_lines(db, bytes(content), name)
    else:
        raise ValueError(BAD_FILE)
    if not lines:
        raise ValueError(NO_PARTS)
    lines = [dict(position=position, **line) for position, line in enumerate(lines)]
    as_read = [[line[key] for key in ('raw_provider', 'raw_type', 'raw_no', 'raw_color', 'raw_name', 'quantity', 'is_spare')]
               for line in lines]
    digest = hashlib.sha256(json.dumps(as_read, separators=(',', ':')).encode('utf-8')).hexdigest()
    return dict(format=file_format, file_name=name, digest=digest, lines=lines)


def _raw(provider, raw_type, raw_no, raw_color, raw_name, quantity, is_spare):
    return dict(raw_provider=provider, raw_type=raw_type, raw_no=raw_no, raw_color=raw_color, raw_name=raw_name, quantity=quantity,
                is_spare=is_spare)


def _model_lines(db, content, name):
    from . import model_parts

    lines = []
    for found in model_parts.read(db, content, name)['lines']:
        match = None if found['status'] == 'unmatched' else _live(db, found['item_id'], found['color_id'])
        match = _UNMATCHED if match is None else dict(item_id=match[0], color_id=match[1], state=found['status'])
        lines.append(dict(_raw('ldraw', None, found['ldraw_part'], str(found['ldraw_colour']), None, found['quantity'], False), **match))
    return lines


def _list_lines(db, content, name):
    """`(format, lines)` of a BrickLink XML or a Rebrickable CSV."""
    from . import add as adding

    try:
        file_format = adding.file_origin(content, name)
        if file_format not in ('bricklink_xml', 'rebrickable_csv'):
            raise ValueError(BAD_FILE)
        rows = adding.file_rows(content, name, 'part')
    except csv.Error:
        raise ValueError(BAD_FILE) from None
    if file_format == 'bricklink_xml':
        provider = 'bricklink'
        entries = adding.xml_root(content.decode('utf-8-sig')).findall('ITEM')      # one row per ITEM
        read = [_raw(provider, entry.findtext('ITEMTYPE'), entry.findtext('ITEMID') or '', entry.findtext('COLOR') or '',
                     entry.findtext('ITEMNAME') or None,
                     row['quantity'] if 'quantity' in row else adding._bricklink_quantity(entry), False)
                for row, entry in zip(rows, entries)]
    else:
        provider = 'rebrickable'
        read = [_raw(provider, row['kind'], row['number'], row['rb_color'] or '', None, row['quantity'], row.get('is_spare', False))
                for row in rows]
    cache = {}
    return file_format, [dict(line, **_match(db, provider, row, cache)) for line, row in zip(read, rows)]


def _match(db, provider, row, cache):
    """`dict(item_id, color_id, state)` of an XML or CSV row; `cache` is of one read (a list repeats its numbers)."""
    kind = row.get('kind')
    if kind not in ('part', 'minifigure'):
        return _UNMATCHED
    colour_field = 'bl_color' if provider == 'bricklink' else 'rb_color'
    key = (kind, row['number'], row.get(colour_field))
    if key not in cache:
        cache[key] = _matched(db, provider, kind, row['number'], colour_field, row.get(colour_field))
    return cache[key]


def _matched(db, provider, kind, number, colour_field, colour_key):
    from . import add as adding, items

    asked = dict(kind=kind, number=number)
    if kind == 'part':                                          # a minifigure's colour is not read
        asked[colour_field] = colour_key
    try:
        item_id, colour = adding._identify(db, asked)
    except (ValueError, Store4Error):
        return _UNMATCHED
    if item_id is None:
        return _UNMATCHED
    found = _live(db, item_id, colour)
    if found is None:
        return _UNMATCHED
    state = 'matched'
    if asked.get('identity_note'):                              # several parts share the number (#140): the one named the same, to confirm
        state = 'inferred'
    elif not _own_number(db, provider, kind, number, found[0]):
        if len({hit['item_id'] for hit in items.find(db, kind, number, limit=20)}) != 1:
            return _UNMATCHED
        state = 'inferred'
    return dict(item_id=found[0], color_id=found[1], state=state)


def _live(db, item_id, colour):
    """`(item id, colour id)` of the live item behind `item_id`; None when it is no part or minifigure, or a part without a colour."""
    from . import add as adding

    item = adding.lookup(db, item_id)                           # a merged item as the item it was merged into
    if item is None or item['kind'] not in ('part', 'minifigure'):
        return None
    if item['kind'] == 'minifigure':
        return item['item_id'], _NO_COLOUR
    return None if colour is None else (item['item_id'], colour)


def _own_number(db, provider, kind, number, item_id):
    """The single place for checking whether a number is an item's own at a provider: use it, do not write a copy."""
    from . import items

    for schema in items.stores(db):
        if provider == 'rebrickable':
            rows = db.execute(f"SELECT id FROM {schema}.item WHERE born_provider='rebrickable' AND born_key=? COLLATE NOCASE", (number,))
        else:
            letter = items.type_of_kind(kind)
            # an item of the collection has its links there: one the user removed does not count again through the catalogue
            own = '' if schema == 'main' else 'AND item_id NOT IN (SELECT id FROM main.item)'
            rows = db.execute(f"""SELECT id FROM {schema}.item WHERE born_provider='bricklink' AND born_namespace=? AND born_key=? COLLATE NOCASE
                                  UNION SELECT item_id FROM {schema}.item_link WHERE provider='bricklink' AND provider_kind=?
                                  AND provider_key=? COLLATE NOCASE AND status IN (SELECT value FROM json_each(?)) {own}""",
                              (letter, number, letter, number, json.dumps(list(items.CONFIRMED))))
        if any(items._merged_target(db, row[0]) == item_id for row in rows.fetchall()):
            return True
    return False


def previewed_parts(db, content, file_name, *, choices=None, digest=None):
    """The `parts` of a file read again and refused when it is not the previewed one (`digest`); `choices` need the digest and are not applied."""
    if choices and digest is None:                              # a position means nothing in another file
        raise errors.ValidationFailed(NO_DIGEST)
    parts = read_parts(db, content, file_name)
    if digest is not None and digest != parts['digest']:
        raise errors.Conflict(CHANGED_FILE)
    return parts


def chosen_parts(db, content, file_name, *, choices=None, digest=None):
    """The `parts` for `add`: `previewed_parts` with the user's `choices` applied."""
    return apply_choices(previewed_parts(db, content, file_name, choices=choices, digest=digest), choices or [])


def counts(parts):
    """`dict(matched, to_confirm, not_matched)`, each `dict(lines, parts)`: the number of lines and the sum of their quantities."""
    result = {group: dict(lines=0, parts=0) for group in _GROUPS.values()}
    for line in parts['lines']:
        group = result[_GROUPS[line['state']]]
        group['lines'] += 1
        group['parts'] += line['quantity']
    return result


def _colour_name(db, color_id):
    from . import items

    for schema in items.stores(db):
        found = db.execute(f'SELECT name FROM {schema}.color WHERE id=?', (color_id,)).fetchone()
        if found:
            return found[0]
    return None


def _colour_names(db, color_ids):
    """`{colour id: name}` in one read per store; the collection's name wins."""
    from . import items

    names = {}
    for schema in items.stores(db):
        for row in db.execute(f'SELECT id, name FROM {schema}.color WHERE id IN (SELECT value FROM json_each(?))',
                              (json.dumps(sorted(color_ids)),)):
            names.setdefault(row[0], row[1])
    return names


def grouped(db, parts):
    """The lines of `parts` by what was found for them, each group `dict(lines, parts, entries)` with the entries in file order. The
    names are read in bulk."""
    from . import items

    groups = {group: dict(total, entries=[]) for group, total in counts(parts).items()}
    pairs = {(line['item_id'], line['color_id']) for line in parts['lines'] if line['item_id'] is not None}
    labels = items.labels(db, pairs)
    colours = _colour_names(db, {colour for _, colour in pairs if colour is not None})
    for line in parts['lines']:
        item = None
        item_id, color_id = line['item_id'], line['color_id']
        if item_id is not None:
            label = labels[item_id, color_id]
            item = dict(id=item_id, kind=label.kind, number=label.number, name=label.name, color=dict(id=color_id, name=colours.get(color_id)))
        groups[_GROUPS[line['state']]]['entries'].append(dict(
            position=line['position'], raw_number=line['raw_no'], raw_color=line['raw_color'], raw_name=line['raw_name'],
            quantity=line['quantity'], is_spare=line['is_spare'], item=item))
    return groups


def preview(db, content, file_name):
    """What a file holds and what was found for it; nothing is written. Gives `dict(format, file_name, digest, matched, to_confirm,
    not_matched)`, each group `dict(lines, parts, entries)` with the entries in file order."""
    parts = read_parts(db, content, file_name)
    return dict(format=parts['format'], file_name=parts['file_name'], digest=parts['digest'], **grouped(db, parts))


def _name(value):
    from .own_models import _limited
    name = _limited(value, 'name')
    if name is None:
        raise ValueError(NO_NAME)
    return name


def _custom_rows(db, item_id):
    from .collection import snapshot
    return snapshot(db, 'custom_item', [store.row(db, item_id)['id']])


def _item_name(db, item_id):
    return db.execute('SELECT name FROM main.item WHERE id=?', (item_id,)).fetchone()[0]


def _named(db, item_id):
    """The receipt rows that keep the set's name (the item table is no receipt table; only the undoers here read it)."""
    return [dict(id=item_id, name=_item_name(db, item_id))]


def _write_receipt(db, item_id, changes, field, via, actor):
    from .collection import receipt
    from .own_models import _audit_as
    with _audit_as(via, actor):
        return receipt(db, changes, field, entity=f'custom_set:{item_id}')


def checked_photo(content):
    """The decoded image of a photo's bytes; a refused one is a ValueError. No database: a caller checks before it opens a transaction."""
    from .collection import decoded_photo
    return decoded_photo(content)


def checked_instructions(content):
    """The bytes of a PDF as they are; a file that is no PDF or over the size limit is a ValueError. No database, as `checked_photo`."""
    from . import admin
    admin.check_instruction_file(content[:4], len(content))
    return content


def _image(photo):
    """`photo` is bytes, which are decoded, or the image `checked_photo` gave, which is used as it is."""
    return checked_photo(photo) if isinstance(photo, (bytes, bytearray)) else photo


def _given_number(number, own_design):
    """The typed number as `store.checked_number` takes it."""
    if number is not None and not isinstance(number, str):
        raise ValueError('The number must be text.')
    if own_design and not store.clean_number(number):                    # a field left blank: the next BW- number
        return None
    return number


def _detail_checks(name, number, own_design, designer, link, licence):
    """The single table of the checks of a new set's typed details, `(field, check)` in the order `add` refuses them; a check gives the
    value to store or raises a ValueError."""
    from .own_models import _limited, _link

    return (('name', lambda: _name(name)),
            ('designer', lambda: _limited(designer, 'designer')),
            ('licence', lambda: _limited(licence, 'licence')),
            ('link', lambda: _link(link)),
            ('number', lambda: _given_number(number, own_design)))


def detail_refusals(db, *, name, number, own_design, designer, link, licence):
    """`{field: sentence}` for every typed detail `add` would refuse, empty when all are fine. Reads only."""
    refused, values = {}, {}
    for field, check in _detail_checks(name, number, own_design, designer, link, licence):
        try:
            values[field] = check()
        except ValueError as error:
            refused[field] = str(error)
    if 'number' in values:
        try:
            store.checked_number(db, values['number'], bool(own_design))
        except Store4Error as error:
            refused['number'] = str(error)
    return refused


def next_own_number(db):
    """The store's next BW- number, for showing only: nothing is reserved."""
    return store.next_number(db)


def shown(db, item_id):
    """`dict(name, number)` of a custom set as stored."""
    return dict(name=_item_name(db, item_id), number=numbers(db, [item_id])[item_id])


def added_by(db, request_key):
    """`dict(item_id, copy_id, event_id)` of the set a request key created, or None; a ValueError when that creation was undone."""
    found = db.execute("SELECT id, new_value FROM main.event WHERE entity_kind='custom_set' AND field='create' AND operation_key=?",
                       (_REQUEST_PREFIX + request_key,)).fetchone()
    if found is None:
        return None
    if db.execute('SELECT 1 FROM main.event_undo WHERE event_id=?', (found['id'],)).fetchone() is not None:
        raise ValueError(USED_REQUEST)
    after = _receipt_rows(found['new_value'])
    return dict(item_id=after['custom_item'][0]['item_id'], copy_id=after['copy'][0]['id'], event_id=found['id'])


def undo_added(db, event_id, *, via, actor):
    """Undo the creation of a custom set; any other event is NotFound. An event that is undone already is left as it is."""
    from . import undo as undoing

    found = db.execute("SELECT 1 FROM main.event WHERE id=? AND entity_kind='custom_set' AND field='create'", (event_id,)).fetchone()
    if found is None:
        raise errors.NotFound()
    if db.execute('SELECT 1 FROM main.event_undo WHERE event_id=?', (event_id,)).fetchone() is None:
        undoing.undo_event(db, event_id, via=via, actor=actor)


def add(db, *, name, number=None, own_design=False, designer=None, link=None, licence=None, condition=None, note=None, parts=None,
        photo=None, instructions=None, request_key=None, via, actor):
    """Create a custom set and its first copy under one event. Gives `dict(item_id, copy_id, event_id)`. The only job queued is the
    thumbnail of the PDF.

    A `request_key` that created a set before gives that set's ids, and nothing is written; after its Undo it is a ValueError.

    `parts` (`dict(format, file_name, digest, lines)`) becomes the set's first version, and the copy is built from its matched lines;
    `parts` with no line is a ValueError. `photo` (bytes, or the image `checked_photo` gave: bytes are decoded, an image is used as it
    is) and `instructions` (bytes) become the set's own photo and PDF; a refused one is a ValueError.

    A taken number is `errors.Conflict`, any other refused number `errors.ValidationFailed`, a refused text a ValueError; in each
    case nothing is written."""
    from .collection import snapshot

    values = {field: check() for field, check in _detail_checks(name, number, own_design, designer, link, licence)}
    name, designer, licence, link, number = (values[field] for field in ('name', 'designer', 'licence', 'link', 'number'))
    if condition not in (None, 'new', 'used'):
        raise ValueError('Choose a condition')
    if note is not None and not isinstance(note, str):
        raise ValueError('The note must be text.')
    if parts is not None and not parts['lines']:
        raise ValueError(NO_PARTS)
    from . import admin
    from .collection import _photo_id, _store_photo
    from .media import media_root

    operation = nullcontext() if request_key is None else admin.operation(_REQUEST_PREFIX + request_key)
    image = None if photo is None else _image(photo)                        # first: a bad photo leaves no PDF file
    root = media_root(db)
    relative, created = (None, False) if instructions is None else admin.store_instruction_file(root, INSTRUCTIONS_LABEL, instructions)
    try:
        with operation, transaction(db):
            earlier = None if request_key is None else added_by(db, request_key)       # under the write lock, before anything is made
            if earlier is None:
                stamp = now()
                try:
                    item_id = store.create(db, name=name, number=number, is_own=bool(own_design), designer=designer, link=link,
                                           licence=licence, stamp=stamp)
                except NumberTaken as error:
                    raise errors.Conflict(str(error)) from None
                except Store4Error as error:
                    raise errors.ValidationFailed(str(error)) from None
                version_id = None if parts is None else store.add_version(db, item_id, parts, stamp)
                target = copies.build_target(db, item_id, None)
                copy_id = copies.write_copy(db, target, condition=condition, completeness=None, note=note or None, stamp=stamp)['copy']['id']
                photo_id = None if image is None else _store_photo(db, root, _photo_id(), image, item_id, None, None, None, None)
                file_id = None if relative is None else admin.insert_instruction(db, root, item_id, INSTRUCTIONS_LABEL, relative, created,
                                                                                          instructions)
                changes = [('custom_item', [], _custom_rows(db, item_id)), ('copy', [], snapshot(db, 'copy', [copy_id])),
                           ('item', [], _named(db, item_id))]
                if version_id is not None:
                    changes += [('custom_item_version', [], snapshot(db, 'custom_item_version', [version_id])),
                                ('custom_item_line', [], snapshot(db, 'custom_item_line', _line_ids(db, [version_id])))]
                if photo_id is not None:
                    changes.append(('photo', [], snapshot(db, 'photo', [photo_id])))
                if file_id is not None:
                    changes.append(('instruction_file', [], snapshot(db, 'instruction_file', [file_id])))
                event_id = _write_receipt(db, item_id, changes, 'create', via, actor)
    except BaseException:
        admin.discard_instruction_file(db, root, relative, created)
        raise
    if earlier is not None:
        admin.discard_instruction_file(db, root, relative, created)         # a referenced file is kept
        return earlier
    return dict(item_id=item_id, copy_id=copy_id, event_id=event_id)


def change(db, item_id, *, name=None, number=None, designer=None, link=None, licence=None, via, actor):
    """Change a live custom set. A field left None stays, '' clears designer, link or licence. Gives `dict(item_id, event_id)`;
    `event_id` is None when nothing differs. An item that is no live custom set is NotFound."""
    from .own_models import _limited, _link

    given = {}
    if name is not None:
        given['name'] = _name(name)
    if number is not None:
        if not isinstance(number, str):
            raise ValueError('The number must be text.')
        given['number'] = store.clean_number(number)
    if designer is not None:
        given['designer'] = _limited(designer, 'designer')
    if licence is not None:
        given['licence'] = _limited(licence, 'licence')
    if link is not None:
        given['link'] = _link(link)
    with transaction(db):
        if not is_custom(db, item_id) or taken_back(db, item_id):
            raise errors.NotFound()
        before, named = _custom_rows(db, item_id), _named(db, item_id)
        current = dict(before[0], name=named[0]['name'])
        changed = {key: value for key, value in given.items() if current[key] != value}
        if not changed:
            return dict(item_id=item_id, event_id=None)
        try:
            store.change(db, item_id, changed, now())
        except NumberTaken as error:
            raise errors.Conflict(str(error)) from None
        except Store4Error as error:
            raise errors.ValidationFailed(str(error)) from None
        changes = [('custom_item', before, _custom_rows(db, item_id)), ('item', named, _named(db, item_id))]
        event_id = _write_receipt(db, item_id, changes, 'change', via, actor)
    return dict(item_id=item_id, event_id=event_id)


# ---------- the photo and the PDF ----------

def _require_live(db, item_id):
    if not is_custom(db, item_id) or taken_back(db, item_id):
        raise errors.NotFound()


def _live_rows(db, table, item_id):
    """The live rows of the set's own photo (no copy's, no loose stock's) or PDF."""
    from .collection import snapshot

    own = ' AND copy_id IS NULL AND stock_id IS NULL' if table == 'photo' else ''
    rows = db.execute(f'SELECT id FROM main.{table} WHERE item_id=?{own} AND archived_at IS NULL ORDER BY id', (item_id,))
    return snapshot(db, table, [row[0] for row in rows])


def _archive(db, table, ids, stamp):
    db.execute(f'UPDATE main.{table} SET archived_at=? WHERE id IN (SELECT value FROM json_each(?))', (stamp, json.dumps(ids)))


def _replace(db, item_id, table, field, insert, via, actor):
    """Archive the live rows, write the new one (`insert()` gives its id) and the one event. Needs a transaction."""
    from .collection import snapshot

    _require_live(db, item_id)
    before = _live_rows(db, table, item_id)
    ids = [row['id'] for row in before]
    _archive(db, table, ids, now())
    ids.append(insert())
    return _write_receipt(db, item_id, [(table, before, snapshot(db, table, ids))], field, via, actor)


def set_photo(db, item_id, content, *, via, actor):
    """Add or replace the own photo of a live custom set. Gives `dict(item_id, event_id)`. `content` is bytes, which are decoded, or the
    image `checked_photo` gave, which is used as it is."""
    from .collection import _photo_id, _store_photo
    from .media import media_root

    image = _image(content)
    root = media_root(db)
    with transaction(db):
        event_id = _replace(db, item_id, 'photo', 'photo',
                            lambda: _store_photo(db, root, _photo_id(), image, item_id, None, None, None, None), via, actor)
    return dict(item_id=item_id, event_id=event_id)


def set_instructions(db, item_id, content, *, via, actor):
    """Add or replace the PDF of a live custom set. Gives `dict(item_id, event_id)`."""
    return dict(item_id=item_id, event_id=write_instructions(db, item_id, content, via=via, actor=actor)[1])


def write_instructions(db, item_id, content, *, label=INSTRUCTIONS_LABEL, via, actor):
    """`set_instructions` with a label. Gives `(file id, event id)`."""
    from . import admin
    from .media import media_root

    _require_live(db, item_id)                                              # an unknown set writes no file
    root = media_root(db)
    relative, created = admin.store_instruction_file(root, label, content)
    written = []

    def insert():
        written.append(admin.insert_instruction(db, root, item_id, label, relative, created, content))
        return written[0]
    try:
        with transaction(db):
            event_id = _replace(db, item_id, 'instruction_file', 'instructions', insert, via, actor)
    except BaseException:
        admin.discard_instruction_file(db, root, relative, created)
        raise
    return written[0], event_id


def _remove(db, item_id, table, field, missing, via, actor):
    from .collection import snapshot

    with transaction(db):
        _require_live(db, item_id)
        before = _live_rows(db, table, item_id)
        if not before:
            raise errors.NotFound(missing)
        ids = [row['id'] for row in before]
        _archive(db, table, ids, now())
        event_id = _write_receipt(db, item_id, [(table, before, snapshot(db, table, ids))], field, via, actor)
    return dict(item_id=item_id, event_id=event_id)


def remove_photo(db, item_id, *, via, actor):
    """Take the own photo off a live custom set; the file stays. Gives `dict(item_id, event_id)`."""
    return _remove(db, item_id, 'photo', 'remove_photo', NO_PHOTO, via, actor)


def remove_instructions(db, item_id, *, via, actor):
    """Take the PDF off a live custom set; the file stays. Gives `dict(item_id, event_id)`."""
    return _remove(db, item_id, 'instruction_file', 'remove_instructions', NO_INSTRUCTIONS, via, actor)


# ---------- who may read the files ----------

def sees_files(identity):
    """The photo and the PDF of a custom set leave the API only for a token with the admin scope."""
    from . import tokens

    return tokens.permits(identity, 'admin')


def _own_file_sql(table, alias):
    """Whether the row `alias` of `photo` or `instruction_file` is a custom set's own (archived set or row included)."""
    own = dict(photo=f' AND {alias}.copy_id IS NULL AND {alias}.stock_id IS NULL', instruction_file='')[table]
    return f'EXISTS(SELECT 1 FROM main.custom_item ci WHERE ci.item_id={alias}.item_id){own}'


def _hidden_job_sql(alias):
    return (f"(coalesce({alias}.kind='instruction_thumbnail', 0)"
            f' AND EXISTS(SELECT 1 FROM main.custom_item ci WHERE ci.item_id={alias}.item_id))')


def readable_sql(table, alias, identity):
    """An SQL predicate for a row `alias` of `photo` or `instruction_file`: whether `identity` may read it."""
    own = _own_file_sql(table, alias)
    return '1' if sees_files(identity) else f'NOT ({own})'


def readable_jobs_sql(alias, identity):
    """An SQL predicate for a row `alias` of `job`, never NULL."""
    return '1' if sees_files(identity) else f'NOT {_hidden_job_sql(alias)}'


def _receipt_holds_sql(value):
    """Whether the receipt in the column `value` holds a custom set's own file. A value may be any text: every step is guarded."""
    found = []
    for table in _FILE_TABLES:
        found.append(f"""EXISTS(SELECT 1 FROM json_each(CASE WHEN json_valid({value}) THEN {value} ELSE '[]' END) bwf_side
            CROSS JOIN json_each(CASE WHEN bwf_side.type='object' THEN bwf_side.value ELSE '{{}}' END, '$.rows') bwf_held
            CROSS JOIN main.{table} bwf_row
            WHERE CASE WHEN bwf_side.type='object' THEN json_extract(bwf_side.value, '$.table') END='{table}'
            AND bwf_row.id=CASE WHEN bwf_held.type='object' THEN json_extract(bwf_held.value, '$.id') END
            AND {_own_file_sql(table, 'bwf_row')})""")
    return ' OR '.join(found)


def _file_event_sql(alias):
    """Whether the event `alias` is only about a custom set's file, its undo not counted; never NULL."""
    fields = ', '.join(f"'{field}'" for field in _FILE_FIELDS)
    return f"""coalesce(({alias}.entity_kind='custom_set' AND {alias}.field IN ({fields}))
        OR ({alias}.entity_kind='instruction_file' AND EXISTS(SELECT 1 FROM main.instruction_file bwf_file
            WHERE CAST(bwf_file.id AS TEXT)={alias}.entity_id AND {_own_file_sql('instruction_file', 'bwf_file')}))
        OR ({alias}.entity_kind='job' AND EXISTS(SELECT 1 FROM main.job bwf_job
            WHERE CAST(bwf_job.id AS TEXT)={alias}.entity_id AND {_hidden_job_sql('bwf_job')}))
        OR ({alias}.entity_kind='collection' AND ({_receipt_holds_sql(alias + '.old_value')}
            OR {_receipt_holds_sql(alias + '.new_value')})), 0)"""


def readable_events_sql(db, alias, identity):
    """An SQL predicate for a row `alias` of `event`, never NULL: false for an event only about a custom set's file, and for its undo."""
    if sees_files(identity) or not any(
            db.execute(f"SELECT 1 FROM main.{table} bwf_row WHERE {_own_file_sql(table, 'bwf_row')} LIMIT 1").fetchone()
            for table in _FILE_TABLES):
        return '1'
    return f"""NOT ({_file_event_sql(alias)} OR EXISTS(SELECT 1 FROM main.event_undo bwf_undo
        JOIN main.event bwf_origin ON bwf_origin.id=bwf_undo.event_id
        WHERE bwf_undo.undo_event_id={alias}.id AND {_file_event_sql('bwf_origin')}))"""


def readable_value(db, entity_kind, field, value, identity):
    """A decoded old or new value of an event as `identity` may read it; `value` itself is not changed."""
    if sees_files(identity):
        return value
    if entity_kind == 'custom_set' and isinstance(value, list):
        return [entry for entry in value if not (isinstance(entry, dict) and entry.get('table') in _FILE_TABLES)]
    if entity_kind == 'jobs' and isinstance(value, dict) and isinstance(value.get('jobs'), list):
        return dict(value, jobs=readable_job_ids(db, value['jobs'], identity))
    return value


def readable_job_ids(db, ids, identity):
    """The job ids of a list that `identity` may read, in order."""
    ids = list(ids)
    if sees_files(identity):
        return ids
    rows = db.execute(f"""SELECT bwf_job.id FROM main.job bwf_job WHERE bwf_job.id IN (SELECT value FROM json_each(?))
                          AND {_hidden_job_sql('bwf_job')}""", (json.dumps(ids),))
    hidden = {str(row[0]) for row in rows}
    return [identifier for identifier in ids if str(identifier) not in hidden]


# ---------- undo ----------

def _receipt_rows(value):
    """`{table: rows}` of one side of a receipt."""
    return {entry['table']: entry['rows'] for entry in json.loads(value)}


def _line_ids(db, version_ids):
    rows = db.execute('SELECT id FROM main.custom_item_line WHERE version_id IN (SELECT value FROM json_each(?)) ORDER BY id',
                      (json.dumps(version_ids),))
    return [row[0] for row in rows]


def _same_rows(db, table, ids, held):
    """Whether the rows `ids` of `table` are exactly the receipt's `held` rows."""
    from .collection import snapshot

    def by_id(row):
        return row['id']

    def compared(rows):
        # the thumbnail job writes these columns of a PDF by itself: not a change of the user's
        derived = ('thumbnail_state', 'thumbnail_path') if table == 'instruction_file' else ()
        return sorted(({k: v for k, v in row.items() if k not in derived} for row in rows), key=by_id)

    return compared(snapshot(db, table, ids)) == compared(as_current(table, row, db) for row in held)


def _left_as_it_was(db, after):
    """Whether the custom_item row and the name, and the photo, the PDF and the versions with their lines when the receipt holds them,
    are still what the receipt's `after` side holds. Only the held versions are compared: a newer one whose import was undone leaves
    its row. While a newer version is live, `is_latest` of the held one differs, so that counts as a change."""
    row, named = after['custom_item'][0], after['item'][0]
    if not _same_rows(db, 'custom_item', [row['id']], [row]) or _item_name(db, named['id']) != named['name']:
        return False
    if any(table in after and not _same_rows(db, table, [r['id'] for r in after[table]], after[table]) for table in _FILE_TABLES):
        return False
    if 'custom_item_version' not in after:
        return True
    version_ids = [r['id'] for r in after['custom_item_version']]
    return (_same_rows(db, 'custom_item_version', version_ids, after['custom_item_version'])
            and _same_rows(db, 'custom_item_line', _line_ids(db, version_ids), after['custom_item_line']))


def in_use(db, item_id, copy_id, own=None):
    """Whether anything else live hangs on the set: another copy, a wish, an instruction file, a photo or an own model.

    `own` (`{'photo': [ids], 'instruction_file': [ids], 'copy': [ids], 'wish': [ids]}`) names rows that do not count; `copy_id` may
    be None."""
    own = own or {}
    copy_ids = [*own.get('copy', []), *([] if copy_id is None else [copy_id])]      # no null: NOT IN with one matches nothing
    files = [(f'SELECT 1 FROM main.{table} WHERE item_id=? AND archived_at IS NULL AND id NOT IN (SELECT value FROM json_each(?)) LIMIT 1',
              (item_id, json.dumps(own.get(table, [])))) for table in _FILE_TABLES]
    return any(db.execute(sql, params).fetchone() for sql, params in (
        ('SELECT 1 FROM main.copy WHERE item_id=? AND archived_at IS NULL AND id NOT IN (SELECT value FROM json_each(?)) LIMIT 1',
         (item_id, json.dumps(copy_ids))),
        ('SELECT 1 FROM main.wish WHERE item_id=? AND archived_at IS NULL AND id NOT IN (SELECT value FROM json_each(?)) LIMIT 1',
         (item_id, json.dumps(own.get('wish', [])))),
        *files,
        ("SELECT 1 FROM main.set_model WHERE item_id=? AND origin='own' AND removed_at IS NULL LIMIT 1", (item_id,))))


def _undo_create(db, event, via, actor):
    """Archive the copy and the custom set row; the item row stays, and its BW- number is not given again."""
    from . import undo as undoing
    from .add import _copy_untouched
    from .collection import UNDO_CHANGED

    after = _receipt_rows(event['new_value'])
    item_id, copy_id = after['custom_item'][0]['item_id'], after['copy'][0]['id']
    files = {table: [row['id'] for row in after[table]] for table in _FILE_TABLES if table in after}
    copy = db.execute('SELECT item_id, archived_at FROM main.copy WHERE id=?', (copy_id,)).fetchone()
    if (copy is None or copy['archived_at'] is not None or copy['item_id'] != item_id
            or not _copy_untouched(db, copy_id, after['copy'][0])
            or lending.borrows_open(db, copy_id) or lending.copy_has_open_lendings(db, copy_id)
            or not _left_as_it_was(db, after) or in_use(db, item_id, copy_id, files)
            or 'custom_item_version' not in after and store.latest_lines(db, item_id)[0] is not None):      # a parts list came since
        raise ValueError(UNDO_CHANGED)
    stamp = now()
    db.execute('UPDATE main.copy SET archived_at=?, updated_at=? WHERE id=?', (stamp, stamp, copy_id))
    store.archive(db, item_id, stamp)
    for table, ids in files.items():
        _archive(db, table, ids, stamp)
    return undoing.mark_undone(db, event, f'custom_set:{item_id}', via=via, actor=actor)


def _undo_file(db, event, via, actor):
    """Take back an add, replace or remove of the photo or PDF; refused when the set's rows of that table changed since. Files stay."""
    from . import undo as undoing
    from .collection import UNDO_CHANGED

    before, after = _receipt_rows(event['old_value']), _receipt_rows(event['new_value'])
    [(table, held)] = after.items()
    item_id = held[0]['item_id']
    live = sorted(row['id'] for row in held if row['archived_at'] is None)
    if (taken_back(db, item_id) or not _same_rows(db, table, [row['id'] for row in held], held)
            or [row['id'] for row in _live_rows(db, table, item_id)] != live):
        raise ValueError(UNDO_CHANGED)
    old, stamp = {row['id']: row for row in before[table]}, now()
    for row in held:
        archived_at = old[row['id']]['archived_at'] if row['id'] in old else stamp
        db.execute(f'UPDATE main.{table} SET archived_at=? WHERE id=?', (archived_at, row['id']))
    return undoing.mark_undone(db, event, f'custom_set:{item_id}', via=via, actor=actor)


def _undo_change(db, event, via, actor):
    """Put the number, the details and the name back; refused when they changed since or the old number was taken meanwhile."""
    from . import undo as undoing
    from .collection import UNDO_CHANGED, columns

    before, after = _receipt_rows(event['old_value']), _receipt_rows(event['new_value'])
    if not _left_as_it_was(db, after):
        raise ValueError(UNDO_CHANGED)
    old = as_current('custom_item', before['custom_item'][0], db)
    item_id = old['item_id']
    if old['number'] != after['custom_item'][0]['number']:
        store.refuse_number(db, old['number'], item_id=item_id)
    names = [c for c in columns(db, 'custom_item') if c != 'id']
    db.execute('UPDATE main.custom_item SET ' + ', '.join(f'{c}=?' for c in names) + ' WHERE id=?', (*[old[c] for c in names], old['id']))
    if before['item'][0]['name'] != after['item'][0]['name']:
        db.execute('UPDATE main.item SET name=?, updated_at=? WHERE id=?', (before['item'][0]['name'], now(), item_id))
    return undoing.mark_undone(db, event, f'custom_set:{item_id}', via=via, actor=actor)


def register_undoers():
    """Called by core.undo when it loads; a module-level import of it here would cycle through pipeline."""
    from . import custom_match, custom_version, undo as undoing

    custom_match.register_undoers()
    custom_version.register_undoers()
    undoing.register('custom_set', 'create', _undo_create)
    undoing.register('custom_set', 'change', _undo_change)
    for field in _FILE_FIELDS:
        undoing.register('custom_set', field, _undo_file, admin=True)
