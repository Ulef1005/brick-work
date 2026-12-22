"""Read helpers for copy part stand-ins (substitute pieces covering missing parts)."""
from collections import defaultdict

from ..store4.stock import remove_stand_in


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
