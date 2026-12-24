"""Loose stock on the 4.0 store (M.8c, issue #110; design 2.4 invariant 9, 3.5, 4.5): add, merge and undo of an add.

The merge key of a live stock row is `(item, colour, condition, lot, storage)` with NULL equal to NULL, the unique index
`stock_merge_key` (a loose minifigure never merges: it carries its own part list). Callers own the transaction and the write lock;
`add_loose` raises when none is open. Editing and merging on edit (`plan_edit`, `apply_edit`) are the collection-writes piece (M.8d); the ledger is `core/ledger.py` (M.8e)."""
import json

from ..store4 import stock as store4_stock
from ..store4.connect import as_current, now
from ..store4.stock import CONDITIONS, MERGE_FIELDS, _figure_list, dependents, part_digest, live_row_with_key
from .admin import OPERATION_KEY, audit, origin


def merge_key(row):
    return tuple(row[field] for field in MERGE_FIELDS)


def add_loose(db, *, item_id, color_id=None, quantity, condition, lot_id=None, storage_id=None, note=None, via=None, actor=None, record=True):
    """Add `quantity` of an item to loose stock: onto the live row with the same merge key, else a new row. A part needs a colour
    and any other kind has none. Returns the change `{id, created, quantity, before, after}` (rows as dicts), which is what
    `undo_added` needs and what the Add receipt keeps. `record=False` writes no audit event: the caller's own event is the receipt (the pull list's Make it a copy)."""
    return store4_stock.add_loose(db, item_id=item_id, color_id=color_id, quantity=quantity, condition=condition, lot_id=lot_id, storage_id=storage_id, note=note, via=via, actor=actor, record=record, write_audit=audit)


def undo_added(db, change, *, via=None, actor=None):
    """Reverse one `add_loose` change: archive the row it created, or take its quantity (and the state it merged in) back off the row it
    increased. Refused when the row differs from what the add left (any later change: edit, merge, take, a later add onto it), when a loose
    figure's part lines differ from what the add left, or when a Take / Give or an allocation points at the row or its lines."""
    row = db.execute('SELECT * FROM main.stock WHERE id=?', (change['id'],)).fetchone()
    current = dict(row) if row else None
    if current != as_current('stock', change['after']):                 # a receipt from before 4.8 lacks added_via
        raise ValueError('Stock changed since this save · undo the later change first')
    if change['created'] and (dependents(db, change['id']) or (change.get('parts') is not None and part_digest(db, change['id']) != change['parts'])):
        raise ValueError('Stock changed since this save · undo the later change first')
    stamp = now()
    if change['created']:
        db.execute('UPDATE main.stock SET archived_at=?, updated_at=? WHERE id=?', (stamp, stamp, change['id']))
    else:
        old = change['before']
        db.execute('UPDATE main.stock SET quantity=?, missing=?, damaged=?, checked=?, updated_at=? WHERE id=?',
                   (current['quantity'] - change['quantity'], old['missing'], old['damaged'], old['checked'], old['updated_at'], change['id']))
    audit(db, 'stock:' + change['id'], 'undo', current, dict(db.execute('SELECT * FROM main.stock WHERE id=?', (change['id'],)).fetchone()),
          via=via, actor=actor)


def plan_edit(db, rows, edits):
    """Where an edit of live stock rows lands: `[(row id, target id or None)]`, in the order the rows are given.

    A row whose merge key, once `edits` are applied, equals the key of another live row merges into it (invariant 9: one live row per
    key). The other row is a stock row outside the selection, or a selected row that kept or took that key earlier in the order. A
    loose minifigure never merges (it carries its own part list); a selected row whose key does not change targets itself. One query
    finds the outside rows however many rows are edited."""
    if not any(field in MERGE_FIELDS for field in edits):
        return [(row['id'], None) for row in rows]
    keys = {row['id']: merge_key(dict(row, **{k: v for k, v in edits.items() if k in MERGE_FIELDS})) for row in rows if row['kind'] != 'minifigure'}
    outside = {}
    if keys:
        wanted = json.dumps(sorted(set(keys.values()), key=repr))
        for found in db.execute(f'''WITH k(item_id, color_id, condition, lot_id, storage_id) AS
                                (SELECT json_extract(value,'$[0]'), json_extract(value,'$[1]'), json_extract(value,'$[2]'), json_extract(value,'$[3]'),
                                        json_extract(value,'$[4]') FROM json_each(?))
                              SELECT s.id, k.item_id, k.color_id, k.condition, k.lot_id, k.storage_id FROM main.stock s JOIN k
                              ON s.item_id=k.item_id AND s.color_key=coalesce(k.color_id,0) AND s.condition_key=coalesce(k.condition,'')
                             AND s.lot_key=coalesce(k.lot_id,'') AND s.storage_key=coalesce(k.storage_id,'')
                              WHERE s.archived_at IS NULL AND s.kind!='minifigure' AND s.id NOT IN (SELECT value FROM json_each(?)) ORDER BY s.id''',
                                (wanted, json.dumps(sorted(row['id'] for row in rows)))):
            outside.setdefault(tuple(found)[1:], found[0])
    claimed, plan = {}, []
    for row in rows:
        key = keys.get(row['id'])
        target = None if key is None else claimed.get(key) or outside.get(key)
        if key is not None and target is None:
            claimed[key] = row['id']
        plan.append((row['id'], target))
    return plan


def _columns(db):
    return [r['name'] for r in db.execute('PRAGMA main.table_xinfo(stock)') if r['hidden'] == 0]


def _rows(db, ids):
    names = ','.join(_columns(db))
    return {r['id']: dict(r) for r in db.execute(f'SELECT {names} FROM main.stock WHERE id IN (SELECT value FROM json_each(?))', (json.dumps(sorted(ids)),))}


def merge_state(before, new, quantity):
    """The state of a pile a second pile was added onto: counts added (None only when neither has one), capped by the new quantity;
    `checked` stays only when both were checked (the rule of a stock merge on edit)."""
    cap = lambda v: None if v is None else min(v, quantity)
    return dict(missing=cap(_sum(before['missing'], new.get('missing'))), damaged=cap(_sum(before['damaged'], new.get('damaged'))),
                checked=1 if before['checked'] and new.get('checked') else before['checked'])


def _sum(a, b):
    return None if a is None and b is None else (a or 0) + (b or 0)


def merged_lendings(db, plan):
    """The ids of the open lendings to a row that merges in `plan`, which `apply_edit` points at another row (#1822): the caller's receipt
    keeps them, so the Undo puts them back. One query, and none when nothing merges."""
    merged = sorted(row_id for row_id, target in plan if target is not None)
    if not merged:
        return []
    return [r[0] for r in db.execute('SELECT id FROM main.copy_lending WHERE ended_at IS NULL AND to_stock_id IN (SELECT value FROM json_each(?)) ORDER BY id',
                                     (json.dumps(merged),))]


def _final_targets(merges):
    """`[(merged row id, id of the row its pieces end up on)]`: a target that merges itself is followed to the row that stays live."""
    into = dict(merges)
    found = []
    for row_id, target in merges:
        while target in into:
            target = into[target]
        found.append((row_id, target))
    return found


def apply_edit(db, rows, edits, plan, *, stamp=None, via=None, actor=None):
    """Write an edit as `plan_edit` planned it, inside the caller's transaction, in a fixed number of statements however many rows.

    A row that merges is archived with the edits applied (so its merge key names the row it went into) and its quantity, missing and
    damaged counts are added to the target (`checked` stays only when both were checked); every other row takes the edits. An open lending
    to a row that merges names the row that stays (`merged_lendings` finds them for the receipt, before this). Each row a merge touches
    also gets its own `merge` event with the row before and after."""
    if not db.in_transaction:
        raise ValueError('Loose stock must be edited in a transaction')
    stamp = stamp or now()
    by_id = {r['id']: r for r in rows}
    merges = [(row, target) for row, target in plan if target is not None]
    values = dict(edits, updated_at=stamp)
    sets = ','.join(f'{k}=?' for k in values)
    if merges:
        outside = {t for _, t in merges if t not in by_id}
        current = dict(by_id, **(_rows(db, outside) if outside else {}))
        before, state = {}, {}
        for row_id, target in merges:
            source, destination = by_id[row_id], state.setdefault(target, dict(current[target]))
            before.setdefault(target, dict(current[target]))
            before[row_id] = source
            destination['quantity'] += source['quantity']
            destination['missing'] = _sum(destination['missing'], source['missing'])
            destination['damaged'] = _sum(destination['damaged'], source['damaged'])
            destination['checked'] = 1 if destination['checked'] and source['checked'] else destination['checked']
        sources = json.dumps(sorted(row_id for row_id, _ in merges))
        db.execute('''UPDATE main.copy_lending SET to_stock_id=j.target
                      FROM (SELECT json_extract(value,'$[0]') AS id, json_extract(value,'$[1]') AS target FROM json_each(?)) j
                      WHERE copy_lending.to_stock_id=j.id AND copy_lending.ended_at IS NULL''', (json.dumps(_final_targets(merges)),))      # #1822: lent parts follow their pieces
        db.execute(f'UPDATE main.stock SET {sets}, archived_at=? WHERE id IN (SELECT value FROM json_each(?))', (*values.values(), stamp, sources))
        db.execute('''UPDATE main.stock SET quantity=j.quantity, missing=j.missing, damaged=j.damaged, checked=j.checked, updated_at=?
                      FROM (SELECT json_extract(value,'$.id') AS id, json_extract(value,'$.quantity') AS quantity, json_extract(value,'$.missing') AS missing,
                                   json_extract(value,'$.damaged') AS damaged, json_extract(value,'$.checked') AS checked FROM json_each(?)) j
                      WHERE stock.id=j.id''', (stamp, json.dumps(list(state.values()))))
    plain = [row_id for row_id, target in plan if target is None]
    if plain:
        db.execute(f'UPDATE main.stock SET {sets} WHERE id IN (SELECT value FROM json_each(?))', (*values.values(), json.dumps(sorted(plain))))
    if merges:
        after = _rows(db, before)
        via, actor = (via, actor) if via else origin()
        payload = [dict(id=i, old=before[i], new=after[i]) for i in sorted(before)]
        db.execute('''INSERT INTO main.event(at,via,actor,entity_kind,entity_id,field,old_value,new_value,operation_key)
                      SELECT ?,?,?,'stock',json_extract(value,'$.id'),'merge',json_extract(value,'$.old'),json_extract(value,'$.new'),? FROM json_each(?)''',
                   (stamp, via, actor, OPERATION_KEY.get(), json.dumps(payload, sort_keys=True)))
