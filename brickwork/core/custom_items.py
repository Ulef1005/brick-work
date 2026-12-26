"""Custom sets (#13): the reads core needs, the sentences core raises, and the writes with their Undo.

The reads and the table writes live in store4.custom_items; here are the text rules, the one receipt event of each write and the
undoers. Other core modules are imported inside the functions: they import this module."""
import json
import uuid

from ..store4 import custom_items as store, origins
from ..store4.connect import as_current, now
from ..store4.custom_items import NOT_SENT, REFUSED, NumberTaken, find, is_custom, numbers, taken_back, without
from ..store4.errors import Store4Error
from . import errors, lending
from .transaction import transaction

__all__ = ['NOT_SENT', 'REFUSED', 'add', 'change', 'find', 'in_use', 'is_custom', 'numbers', 'taken_back', 'without']

NO_NAME = 'Enter a name.'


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


def add(db, *, name, number=None, own_design=False, designer=None, link=None, licence=None, condition=None, note=None, via, actor):
    """Create a custom set and its first copy under one event. Gives `dict(item_id, copy_id, event_id)`. No job is queued.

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
    with transaction(db):
        stamp = now()
        try:
            item_id = store.create(db, name=name, number=number, is_own=bool(own_design), designer=designer, link=link,
                                   licence=licence, stamp=stamp)
        except NumberTaken as error:
            raise errors.Conflict(str(error)) from None
        except Store4Error as error:
            raise errors.ValidationFailed(str(error)) from None
        copy_id = str(uuid.uuid4())
        db.execute("""INSERT INTO main.copy(id, item_id, inventory_source, condition, note, created_at, updated_at, added_via)
                      VALUES(?, ?, 'none', ?, ?, ?, ?, ?)""", (copy_id, item_id, condition, note or None, stamp, stamp, origins.current()))
        changes = [('custom_item', [], _custom_rows(db, item_id)), ('copy', [], snapshot(db, 'copy', [copy_id])),
                   ('item', [], _named(db, item_id))]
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


def _left_as_it_was(db, after):
    """Whether the custom_item row and the name are still what the receipt's `after` side holds."""
    from .collection import snapshot
    row, named = after['custom_item'][0], after['item'][0]
    return (snapshot(db, 'custom_item', [row['id']]) == [as_current('custom_item', row, db)]
            and _item_name(db, named['id']) == named['name'])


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
            or not _left_as_it_was(db, after) or in_use(db, item_id, copy_id)):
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
