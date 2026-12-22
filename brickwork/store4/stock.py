"""Loose stock helpers and stand-in give-back on the 4.0 store (no core imports)."""
import json
import uuid

from . import copies, identity, origins
from .connect import as_current, now

MERGE_FIELDS = ('item_id', 'color_id', 'condition', 'lot_id', 'storage_id')
CONDITIONS = ('new', 'used', 'damaged')


def _figure_list(db, item_id, quantity):
    """The parts of a loose figure: the figure's own Rebrickable list (design 4.5), each line times the quantity. Projects the parts
    and colours the list names. Returns the list columns of the stock row and the `stock_part` lines `(item, colour, spare, quantity)`."""
    target = copies._figure_target(db, item_id, quantity)           # catalogue latest, else a fetched list, else 'none'
    for part in sorted({k[0] for k in target.parts}):
        identity.project(db, part)
    for colour in sorted({k[1] for k in target.parts}):
        identity.project_color(db, colour)
    columns = dict(inventory_source=target.source, inventory_version=target.version, fetched_inventory_id=target.fetched_inventory_id,
                   inventory_digest=target.digest)
    return columns, [(part, colour, spare, line * quantity) for (part, colour, spare), line in sorted(target.parts.items())]


def part_digest(db, stock_id):
    """The part lines of a loose figure as text (every column that a check, a Take or Give or a mark can change), for an Undo to compare."""
    return json.dumps([list(r) for r in db.execute('''SELECT id, item_id, color_id, is_spare, quantity, missing, damaged, checked, retired_at FROM main.stock_part WHERE stock_id=? ORDER BY id''', (stock_id,))])


def live_row_with_key(db, row, exclude_id=None):
    # The single place for the loose-stock merge-key lookup: use it instead of writing a copy.
    return db.execute('''SELECT * FROM main.stock WHERE archived_at IS NULL AND kind!='minifigure' AND id IS NOT ? AND item_id=? AND color_key=coalesce(?, 0)
                         AND condition_key=coalesce(?, '') AND lot_key=coalesce(?, '') AND storage_key=coalesce(?, '')''',
                      (exclude_id, row['item_id'], row['color_id'], row['condition'], row['lot_id'], row['storage_id'])).fetchone()


def dependents(db, stock_id):
    """Something made after the row was added that points at it or at its part lines: a Take or Give (into it, or out of it), an allocation."""
    return db.execute('''SELECT 1 FROM main.stock_transfer WHERE stock_id=:s OR stock_part_id IN (SELECT id FROM main.stock_part WHERE stock_id=:s)
                          UNION ALL SELECT 1 FROM main.allocation WHERE stock_id=:s LIMIT 1''', {'s': stock_id}).fetchone() is not None


def add_loose(db, *, item_id, color_id=None, quantity, condition, lot_id=None, storage_id=None, note=None, via=None, actor=None, record=True,
              write_audit=None):
    """Add `quantity` of an item to loose stock: onto the live row with the same merge key, else a new row. A part needs a colour
    and any other kind has none. Returns the change `{id, created, quantity, before, after}` (rows as dicts), which is what
    `undo_added` needs and what the Add receipt keeps. `record=False` writes no audit event: the caller's own event is the receipt (the pull list's Make it a copy).
    `write_audit` is the audit writer the caller passes (core passes core.admin.audit); store4 never imports it. Store4 callers always pass record=False."""
    if not db.in_transaction:
        raise ValueError('Loose stock must be added in a transaction')
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
        raise ValueError('Choose a positive whole quantity')
    if condition is not None and condition not in CONDITIONS:
        raise ValueError('Choose new, used or damaged')
    identity.project(db, item_id)
    kind = db.execute('SELECT kind FROM main.item WHERE id=?', (item_id,)).fetchone()['kind']
    if kind == 'set':
        raise ValueError('A set is a copy, not loose stock')
    if kind == 'part':
        if color_id is None:
            raise ValueError('Choose a colour for each part')
        identity.project_color(db, color_id)
    else:
        color_id = None
    before = None
    if kind != 'minifigure':
        row = live_row_with_key(db, dict(item_id=item_id, color_id=color_id, condition=condition, lot_id=lot_id, storage_id=storage_id))
        before = dict(row) if row else None
    stamp = now()
    stock_id = before['id'] if before else uuid.uuid4().hex
    if before:
        db.execute('UPDATE main.stock SET quantity=?, updated_at=? WHERE id=?', (before['quantity'] + quantity, stamp, stock_id))
    else:
        columns = dict(id=stock_id, kind=kind, item_id=item_id, color_id=color_id, quantity=quantity, condition=condition,
                       storage_id=storage_id, lot_id=lot_id, note=note, created_at=stamp, updated_at=stamp, added_via=origins.current())
        lines = []
        if kind == 'minifigure':
            lists, lines = _figure_list(db, item_id, quantity)
            columns.update(lists)
        db.execute(f'INSERT INTO main.stock({", ".join(columns)}) VALUES({", ".join("?" * len(columns))})', tuple(columns.values()))
        db.executemany('INSERT INTO main.stock_part(stock_id, item_id, color_id, is_spare, quantity) VALUES(?, ?, ?, ?, ?)',
                       [(stock_id, *line) for line in lines])
    after = dict(db.execute('SELECT * FROM main.stock WHERE id=?', (stock_id,)).fetchone())
    if record:
        write_audit(db, 'stock:' + stock_id, 'increased' if before else 'created', before, after, via=via, actor=actor)
    return dict(id=stock_id, created=before is None, quantity=quantity, before=before, after=after, parts=part_digest(db, stock_id) if kind == 'minifigure' else None)


# single place for the stand-in give-back: the workbench and the part-list switch both use it
def remove_stand_in(db, row, amount, touch=None, note=None):
    """Give back `amount` of one stand-in row to its source stock row, or loose stock as a fallback."""
    if touch is not None:
        touch('copy_part_substitute', row['id'])
    if amount == row['quantity']:
        db.execute('DELETE FROM main.copy_part_substitute WHERE id=?', (row['id'],))
    else:
        db.execute('UPDATE main.copy_part_substitute SET quantity=quantity-? WHERE id=?', (amount, row['id']))
    source_id = row['source_stock_id']
    source = db.execute('SELECT * FROM main.stock WHERE id=?', (source_id,)).fetchone() if source_id is not None else None
    if source is not None and (source['archived_at'] is None or (source['quantity'] == 0 and live_row_with_key(db, source) is None)):
        if touch is not None:
            touch('stock', source['id'])
        if source['archived_at'] is None:
            db.execute('UPDATE main.stock SET quantity=quantity+?, updated_at=? WHERE id=?', (amount, now(), source['id']))
        else:
            db.execute('UPDATE main.stock SET archived_at=NULL, quantity=quantity+?, updated_at=? WHERE id=?', (amount, now(), source['id']))
        after = dict(db.execute('SELECT * FROM main.stock WHERE id=?', (source['id'],)).fetchone())
        return dict(id=source['id'], created=False, quantity=amount, before=dict(source), after=after, parts=None)
    change = add_loose(db, item_id=row['item_id'], color_id=row['color_id'], quantity=amount, condition='used', record=False)
    if note is not None:
        note(change)
    return change
