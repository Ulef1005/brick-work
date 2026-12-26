"""Custom sets (#13): the reads core needs, the sentences core raises, and the writes with their Undo.

The reads and the table writes live in store4.custom_items; here are the text rules, the one receipt event of each write and the
undoers. Other core modules are imported inside the functions: they import this module."""
import csv
import hashlib
import json
import re

from ..store4 import copies, custom_items as store
from ..store4.connect import as_current, now
from ..store4.custom_items import NOT_SENT, REFUSED, NumberTaken, find, is_custom, numbers, taken_back, without
from ..store4.errors import Store4Error
from . import errors, lending
from .transaction import transaction

__all__ = ['NOT_SENT', 'REFUSED', 'add', 'apply_choices', 'change', 'chosen_parts', 'counts', 'find', 'in_use', 'is_custom', 'numbers',
           'preview', 'read_parts', 'taken_back', 'without']

NO_NAME = 'Enter a name.'
NO_PARTS = 'No parts were found in this file. Nothing was added.'
BAD_FILE = 'Choose a BrickLink XML, a Rebrickable CSV, an LDraw file (.ldr or .mpd) or a Studio file (.io).'
FILE_TOO_LARGE = 'The file is larger than 5 MB.'
NO_DIGEST = 'Send the digest of the preview (parts_digest) with your choices.'
CHANGED_FILE = 'The file changed since the preview. Check the preview again.'
_NO_COLOUR = 1                                                  # the colour of a minifigure line
_UNMATCHED = dict(item_id=None, color_id=None, state='unmatched')
_GROUPS = dict(matched='matched', inferred='to_confirm', unmatched='not_matched')      # state -> group of a preview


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


def chosen_parts(db, content, file_name, *, choices=None, digest=None):
    """The `parts` for `add`: the file read again, refused when it is not the previewed one (`digest`), with the user's `choices`, which need the digest."""
    if choices and digest is None:                              # a position means nothing in another file
        raise errors.ValidationFailed(NO_DIGEST)
    parts = read_parts(db, content, file_name)
    if digest is not None and digest != parts['digest']:
        raise errors.Conflict(CHANGED_FILE)
    return apply_choices(parts, choices or [])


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


def preview(db, content, file_name):
    """What a file holds and what was found for it; nothing is written. Gives `dict(format, file_name, digest, matched, to_confirm,
    not_matched)`, each group `dict(lines, parts, entries)` with the entries in file order."""
    from . import add as adding

    parts = read_parts(db, content, file_name)
    groups = {group: dict(total, entries=[]) for group, total in counts(parts).items()}
    found, colours = {}, {}
    for line in parts['lines']:
        item = None
        item_id, color_id = line['item_id'], line['color_id']
        if item_id is not None:
            if item_id not in found:
                found[item_id] = adding.lookup(db, item_id)
            if color_id not in colours:
                colours[color_id] = _colour_name(db, color_id)
            shown = found[item_id]
            item = dict(id=item_id, kind=shown['kind'], number=shown['number'], name=shown['name'],
                        color=dict(id=color_id, name=colours[color_id]))
        groups[_GROUPS[line['state']]]['entries'].append(dict(
            position=line['position'], raw_number=line['raw_no'], raw_color=line['raw_color'], raw_name=line['raw_name'],
            quantity=line['quantity'], is_spare=line['is_spare'], item=item))
    return dict(format=parts['format'], file_name=parts['file_name'], digest=parts['digest'], **groups)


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


def add(db, *, name, number=None, own_design=False, designer=None, link=None, licence=None, condition=None, note=None, parts=None,
        via, actor):
    """Create a custom set and its first copy under one event. Gives `dict(item_id, copy_id, event_id)`. No job is queued.

    `parts` (`dict(format, file_name, digest, lines)`) becomes the set's first version, and the copy is built from its matched lines;
    `parts` with no line is a ValueError.

    A taken number is `errors.Conflict`, any other refused number `errors.ValidationFailed`, a refused text a ValueError; in each
    case nothing is written."""
    from .collection import snapshot
    from .own_models import _limited, _link

    name = _name(name)
    designer = _limited(designer, 'designer')
    licence = _limited(licence, 'licence')
    link = _link(link)
    if number is not None and not isinstance(number, str):
        raise ValueError('The number must be text.')
    if own_design and not store.clean_number(number):                    # a field left blank: the next BW- number
        number = None
    if condition not in (None, 'new', 'used'):
        raise ValueError('Choose a condition')
    if note is not None and not isinstance(note, str):
        raise ValueError('The note must be text.')
    if parts is not None and not parts['lines']:
        raise ValueError(NO_PARTS)
    with transaction(db):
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
        changes = [('custom_item', [], _custom_rows(db, item_id)), ('copy', [], snapshot(db, 'copy', [copy_id])),
                   ('item', [], _named(db, item_id))]
        if version_id is not None:
            changes += [('custom_item_version', [], snapshot(db, 'custom_item_version', [version_id])),
                        ('custom_item_line', [], snapshot(db, 'custom_item_line', _line_ids(db, [version_id])))]
        event_id = _write_receipt(db, item_id, changes, 'create', via, actor)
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

    return sorted(snapshot(db, table, ids), key=by_id) == sorted((as_current(table, row, db) for row in held), key=by_id)


def _left_as_it_was(db, after):
    """Whether the custom_item row and the name, and the versions with their lines when the receipt holds them, are still what the
    receipt's `after` side holds. A version added since counts as a change."""
    row, named = after['custom_item'][0], after['item'][0]
    if not _same_rows(db, 'custom_item', [row['id']], [row]) or _item_name(db, named['id']) != named['name']:
        return False
    if 'custom_item_version' not in after:
        return True
    version_ids = [r[0] for r in db.execute('SELECT id FROM main.custom_item_version WHERE item_id=?', (row['item_id'],))]
    return (_same_rows(db, 'custom_item_version', version_ids, after['custom_item_version'])
            and _same_rows(db, 'custom_item_line', _line_ids(db, version_ids), after['custom_item_line']))


def in_use(db, item_id, copy_id):
    """Whether anything else live hangs on the set: another copy, a wish, an instruction file, a photo or an own model."""
    return any(db.execute(sql, params).fetchone() for sql, params in (
        ('SELECT 1 FROM main.copy WHERE item_id=? AND id<>? AND archived_at IS NULL LIMIT 1', (item_id, copy_id)),
        ('SELECT 1 FROM main.wish WHERE item_id=? AND archived_at IS NULL LIMIT 1', (item_id,)),
        ('SELECT 1 FROM main.instruction_file WHERE item_id=? AND archived_at IS NULL LIMIT 1', (item_id,)),
        ('SELECT 1 FROM main.photo WHERE item_id=? AND archived_at IS NULL LIMIT 1', (item_id,)),
        ("SELECT 1 FROM main.set_model WHERE item_id=? AND origin='own' AND removed_at IS NULL LIMIT 1", (item_id,))))


def _undo_create(db, event, via, actor):
    """Archive the copy and the custom set row; the item row stays, and its BW- number is not given again."""
    from . import undo as undoing
    from .add import _copy_untouched
    from .collection import UNDO_CHANGED

    after = _receipt_rows(event['new_value'])
    item_id, copy_id = after['custom_item'][0]['item_id'], after['copy'][0]['id']
    copy = db.execute('SELECT item_id, archived_at FROM main.copy WHERE id=?', (copy_id,)).fetchone()
    if (copy is None or copy['archived_at'] is not None or copy['item_id'] != item_id
            or not _copy_untouched(db, copy_id, after['copy'][0])
            or lending.borrows_open(db, copy_id) or lending.copy_has_open_lendings(db, copy_id)
            or not _left_as_it_was(db, after) or in_use(db, item_id, copy_id)
            or 'custom_item_version' not in after and store.latest_lines(db, item_id)[0] is not None):      # a parts list came since
        raise ValueError(UNDO_CHANGED)
    stamp = now()
    db.execute('UPDATE main.copy SET archived_at=?, updated_at=? WHERE id=?', (stamp, stamp, copy_id))
    store.archive(db, item_id, stamp)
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
    from . import undo as undoing

    undoing.register('custom_set', 'create', _undo_create)
    undoing.register('custom_set', 'change', _undo_change)
