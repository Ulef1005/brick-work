"""#1875: the open lines of custom sets on the page Unresolved items; the work of a press is in core.custom_match."""
import json
import re

from ..core import custom_match, errors


def _names(db, ids):
    """`{item id: name}` for `collection.decorate`; a similar part may be in the catalogue only, and the collection's own name wins."""
    from ..store4.connect import has_catalogue

    wanted = json.dumps(sorted(set(ids)))
    names = {}
    for table in (['catalogue.item'] if has_catalogue(db) else []) + ['main.item']:
        found = db.execute(f'SELECT id,name FROM {table} WHERE id IN (SELECT value FROM json_each(?))', (wanted,))
        names.update((row['id'], row['name']) for row in found if row['name'])
    return names


def groups(db):
    """The open lines by set: `item_id, name, number, lines, count, pieces`; an inferred line also has `part`, the similar part."""
    from ..core import collection

    lines = custom_match.open_lines(db)
    similar = [line for line in lines if line['suggested']]
    names = _names(db, [line['suggested']['item_id'] for line in similar])
    parts = collection.decorate(db, [dict(line['suggested'], name=names.get(line['suggested']['item_id'])) for line in similar])
    for line, part in zip(similar, parts):
        line['part'] = part
    found = {}
    for line in lines:
        group = found.setdefault(line['item_id'], dict(item_id=line['item_id'], name=line['set_name'], number=line['set_number'],
                                                       lines=[], count=0, pieces=0))
        group['lines'].append(line)
        group['count'] += 1
        group['pieces'] += line['quantity']
    return list(found.values())


def _number(value):
    if value is None or not re.fullmatch('[0-9]{1,18}', str(value)):
        raise errors.ValidationFailed('Nothing was saved. Check the values and try again.')
    return int(value)


def write(db, *, action, line, item=None, colour=None, by_hand=None):
    """`match_line` or `refuse_line` as the page's forms send them."""
    line = _number(line)
    if action == 'refuse_line':
        return custom_match.refuse(db, line, via='app', actor=None)
    if item is None and by_hand:
        raise errors.ValidationFailed(custom_match.CHOOSE_PART)
    item = None if item is None else _number(item)
    colour = None if colour is None else _number(colour)
    return custom_match.match(db, line, item_id=item, color_id=colour, via='app', actor=None)


def undo_offer(text):
    """`?done=<event id>`: the id when that event is an answer to a line that can still be undone, else None."""
    from . import token_rows
    from .admin_ops import open_collection
    from ..core import undo as undoing

    identifier = token_rows.event_id(text)
    if identifier is None:
        return None
    with open_collection(read_only=True, require_catalogue=False) as db:
        found = db.execute(f"SELECT 1 FROM main.event e WHERE e.id=? AND {undoing.undoable_sql('e')} AND NOT {undoing.undone_sql('e')} "
                           "AND e.entity_kind='custom_set' AND e.field IN ('match','refuse_match')", (identifier,)).fetchone()
    return identifier if found else None
