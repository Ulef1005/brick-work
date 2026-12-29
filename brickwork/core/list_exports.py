"""Printable and CSV lists (#43) on the 4.0 store (M.8e, issue #110): missing parts, Part Runner results and the wishlist.

The same rows feed the CSV download and the printed page; colour names always travel with the colour id so a black-and-white printout
still says which colour. Every row names its item as the screens do (`core/items.py`: the Rebrickable number first, the preferred
BrickLink number beside it where it differs; an unidentified item by its name) and carries its picture (`image`).
"""
from collections import defaultdict
import io

from . import collection, gaps, items, workbench
from . import csv_safe

MISSING = ('Item type', 'Item number', 'Name', 'Colour', 'Colour id', 'Condition', 'Quantity', 'Note')
PICKER = ('Rank', 'Item type', 'Item number', 'Name', 'Colour', 'Colour id', 'Quantity', 'Sets', 'Storage')
WISHLIST = ('List', 'Item type', 'Item number', 'Name', 'Colour', 'Colour id', 'Quantity', 'Condition', 'Max price', 'Currency', 'Max with box', 'Max with box currency', 'Note')
VIEW = ('Number', 'Name', 'Theme', 'Year', 'Copies', 'Status', 'Storage', 'Missing parts')


def _shown(db, rows):
    """The rows with the screen's words for their item and colour (`collection.decorate`), keeping their own keys."""
    return collection.decorate(db, rows)


def _listed(db, rows):
    """The decorated rows with `colour` and `user_named` set. The single place for it: use it rather than writing a copy."""
    shown = _shown(db, rows)
    labels = items.labels(db, {(r['item_id'], r.get('color_id')) for r in shown})
    for r in shown:
        r['colour'] = r['color_name']
        r['user_named'] = items.user_named(labels.get((r['item_id'], r.get('color_id'))))
    return shown


def missing(db, copy_ids):
    """Missing items of the chosen copies, combined per item, colour and condition, as the XML export does, except that items with no
    BrickLink number stay on the list (marked) instead of being left out: a printout is still useful while they wait to be matched."""
    lines = defaultdict(int)
    for gap in gaps.copy_gaps(db, copy_ids):
        lines[gap['item_id'], gap['color_id'], gap['condition'] or 'used'] += gap['quantity']
    shown = _listed(db, [dict(item_id=i, color_id=c, condition=cond, quantity=q) for (i, c, cond), q in lines.items()])
    return sorted(shown, key=lambda r: ((r['number_text'] or r['name'] or '').lower(), r['color_id'] or 0, r['condition']))


def picker(db, copy_ids, ranking=None):
    rows = workbench.picker(db, copy_ids, ranking or list(workbench.PICKER_DEFAULT))
    labels = items.labels(db, {(r['item_id'], r.get('color_id')) for r in rows})
    return [dict(rank=i, item_id=r['item_id'], item_type=r['item_type'], item_no=r['item_no'], number_text=r['number_text'], name=r['name'], colour=r['color_name'],
                 color_id=r['color_id'], quantity=r['total'], image=r['image'], unresolved=r['unresolved'],
                 user_named=items.user_named(labels.get((r['item_id'], r.get('color_id')))),
                 sets=' · '.join(sorted({n['copy']['set_no'] for n in r['needs']})), storage=r.get('rank_storage') or '')
            for i, r in enumerate(rows, 1)]


def wishlist(db, list_id='all'):
    if list_id != 'all' and not db.execute('SELECT 1 FROM main.wishlist WHERE id=? AND archived_at IS NULL', (list_id,)).fetchone():
        raise ValueError('Choose an existing wishlist')
    rows = [dict(r) for r in db.execute('''SELECT w.*,l.name AS list_name,l.sort AS list_sort FROM main.wish w JOIN main.wishlist l ON l.id=w.wishlist_id
        WHERE w.archived_at IS NULL AND l.archived_at IS NULL AND (?='all' OR w.wishlist_id=?)''', (list_id, list_id))]
    shown = _listed(db, rows)
    return sorted(shown, key=lambda r: (r['list_sort'], r['list_name'], r['item_type'], (r['number_text'] or r['name'] or '').lower(), r['color_id'] or 0, r['id']))


def view(db, view_id, *, rows=None):
    """Rows of a saved view for the CSV export, in the view's order; an empty or gone view returns `[]`."""
    from . import saved_views
    loaded = saved_views.get(db, view_id) if isinstance(view_id, str) else view_id
    matched = saved_views.sets(db, loaded, rows=rows)['rows']
    if not matched:
        return []
    labels = items.labels(db, {(r['item_id'], r.get('color_id')) for r in matched})
    out = []
    for r in matched:
        keep = set(r['matching_ids'])
        copies = [inst for inst in r.get('instances', ()) if inst['id'] in keep]
        statuses = sorted({('incomplete' if inst.get('lent') else (inst.get('completeness') or '')).capitalize()
                           for inst in copies if inst.get('lent') or inst.get('completeness')})
        storages = sorted({inst['storage_name'] for inst in copies if inst.get('storage_name')})
        out.append(dict(
            item_id=r['item_id'],
            item_no=r.get('item_no') or r.get('number') or '',
            name=r.get('name') or '',
            theme=r.get('theme') or '',
            year=r.get('year'),
            copies=len(copies),
            status=' · '.join(statuses),
            storage=' · '.join(storages),
            missing_parts=sum(inst.get('missing_parts') or 0 for inst in copies),
            unresolved=bool(r.get('unresolved')),
            user_named=items.user_named(labels.get((r['item_id'], r.get('color_id')))),
        ))
    return out


def _name_refused(r, columns):
    """The Name column when the row is user-named or unresolved, else none. The single place for it: use it rather than writing a copy."""
    return (columns.index('Name'),) if r.get('user_named') or r.get('unresolved') else ()


def _missing_cells(r):
    """Cells, mask and refuse of a missing row; Note is system text and is never refused."""
    cells = [r['item_type'], r['item_no'], r['name'] or '', r['colour'] or '', '' if r['color_id'] is None else r['color_id'],
             (r['condition'] or '').capitalize(), r['quantity'], 'Not matched yet' if r.get('unresolved') else '']
    return cells, (), _name_refused(r, MISSING)


def _picker_cells(r):
    """Cells, mask and refuse of a Part Runner row; Storage is user text, so is a user-named or unresolved Name."""
    cells = [r['rank'], r['item_type'], r['item_no'], r['name'] or '', r['colour'] or '',
             '' if r['color_id'] is None else r['color_id'], r['quantity'], r['sets'], r['storage']]
    return cells, (), (8,) + _name_refused(r, PICKER)


def _wishlist_cells(r):
    """Cells, mask and refuse of a wishlist row; the list name is refused, the Note is masked."""
    cells = [r['list_name'], r['item_type'], r['item_no'], r['name'] or '', r['colour'] or '',
             '' if r['color_id'] is None else r['color_id'], r['quantity'], (r['condition'] or '').capitalize(),
             r['max_price'] or '', r['max_price_currency'] or '', r.get('max_price_boxed') or '',
             r.get('max_price_boxed_currency') or '', r['note'] or '']
    return cells, (12,), (0,) + _name_refused(r, WISHLIST)


def _view_cells(r):
    """Cells, mask and refuse of a saved view row; Storage is user text, so is a user-named or unresolved Name."""
    cells = [r['item_no'], r['name'] or '', r['theme'] or '', '' if r['year'] is None else r['year'],
             r['copies'], r['status'] or '', r['storage'] or '', r['missing_parts']]
    return cells, (), (6,) + _name_refused(r, VIEW)


_KINDS = {'missing': (MISSING, _missing_cells), 'picker': (PICKER, _picker_cells), 'wishlist': (WISHLIST, _wishlist_cells), 'view': (VIEW, _view_cells)}


def to_csv(kind, rows, *, secrets):
    """CSV for one of the list kinds; callers pass `known_secrets(db)` so a key never leaves in a file. New branches go into the helpers, not back into this body."""
    columns, cells_of = _KINDS.get(kind, _KINDS['wishlist'])
    stream = io.StringIO(newline='')
    out = csv_safe.writer(stream)
    out.writerow(columns)
    for r in rows:
        cells, mask, refuse = cells_of(r)
        out.writerow(csv_safe.checked(cells, columns, secrets, mask=mask, refuse=refuse))
    return stream.getvalue()
