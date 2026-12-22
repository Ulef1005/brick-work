"""Read helpers for copy part stand-ins (substitute pieces covering missing parts)."""
from collections import defaultdict


def covered(missing, stand_ins):
    """How many missing pieces of one line its stand-ins cover."""
    return max(0, min(missing or 0, sum(s['quantity'] for s in stand_ins)))


def surplus(missing, stand_ins):
    """Stood-in pieces beyond what is missing on the line."""
    return max(0, sum(s['quantity'] for s in stand_ins) - (missing or 0))


def for_copy(db, copy_id):
    """`{copy_part_id: [{id, item_id, color_id, quantity}, ...]}` for live part lines of `copy_id`, ordered by stand-in row id; rows carry `id`, the stand-in row id."""
    by_line = defaultdict(list)
    for r in db.execute(
        '''SELECT s.id,s.copy_part_id,s.item_id,s.color_id,s.quantity FROM main.copy_part_substitute s
           JOIN main.copy_part p ON p.id=s.copy_part_id WHERE p.copy_id=? AND p.retired_at IS NULL ORDER BY s.id''',
        (copy_id,),
    ):
        row = dict(r)
        by_line[row.pop('copy_part_id')].append(row)
    return dict(by_line)


def count(db, copy_id):
    """How many missing pieces across a copy's live part lines are covered by stand-ins."""
    by_line = for_copy(db, copy_id)
    if not by_line:
        return 0
    rows = db.execute('SELECT id,missing FROM main.copy_part WHERE copy_id=? AND retired_at IS NULL AND is_spare=0 AND copy_figure_id IS NULL', (copy_id,))
    return sum(covered(r['missing'], by_line.get(r['id'], ())) for r in rows)


# single place for the stand-in give-back: the workbench and the part-list switch both use it
def remove_stand_in(db, row, amount, touch=None, note=None):
    """Give back `amount` of one stand-in row to its source stock row, or loose stock as a fallback."""
    from . import stock as stock_module
    from ..store4.connect import now
    if touch is not None:
        touch('copy_part_substitute', row['id'])
    if amount == row['quantity']:
        db.execute('DELETE FROM main.copy_part_substitute WHERE id=?', (row['id'],))
    else:
        db.execute('UPDATE main.copy_part_substitute SET quantity=quantity-? WHERE id=?', (amount, row['id']))
    source_id = row['source_stock_id']
    source = db.execute('SELECT * FROM main.stock WHERE id=?', (source_id,)).fetchone() if source_id is not None else None
    if source is not None and (source['archived_at'] is None or (source['quantity'] == 0 and stock_module.live_row_with_key(db, source) is None)):
        if touch is not None:
            touch('stock', source['id'])
        if source['archived_at'] is None:
            db.execute('UPDATE main.stock SET quantity=quantity+?, updated_at=? WHERE id=?', (amount, now(), source['id']))
        else:
            db.execute('UPDATE main.stock SET archived_at=NULL, quantity=quantity+?, updated_at=? WHERE id=?', (amount, now(), source['id']))
        after = dict(db.execute('SELECT * FROM main.stock WHERE id=?', (source['id'],)).fetchone())
        return dict(id=source['id'], created=False, quantity=amount, before=dict(source), after=after, parts=None)
    change = stock_module.add_loose(db, item_id=row['item_id'], color_id=row['color_id'], quantity=amount, condition='used', record=False)
    if note is not None:
        note(change)
    return change
