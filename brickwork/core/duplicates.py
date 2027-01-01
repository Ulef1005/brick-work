"""Duplicate sets (#2052): a set is a duplicate when it has two or more live copies (`archived_at IS NULL`).

"Keep both" writes the number of live copies into `copy.kept_copies` of every one of them. The choice holds only while every live copy
has that mark and the mark equals the current number of live copies, so it ends by itself when a copy is added or removed. The mark
moves with its copy on a merge. Old marks stay, so the choice counts again when copies and marks happen to agree again. A change is one receipt of `core/collection.py`, undone by its undoer."""
from contextlib import nullcontext
import json

from ..store4 import copies as store_copies
from ..store4.connect import now as stamp_now
from . import build_state, collection, completeness
from .transaction import transaction

COPY_FIELDS = ('condition', 'storage_id', 'storage_name', 'place_id', 'place_name', 'purchase_price', 'purchase_currency', 'purchase_date',
               'note', 'kept_copies', 'created_at')                                                # taken from the copy row as they are


def is_kept(copies):
    """True when the choice to keep still holds. `copies` must be all live copies of one set, else the number says nothing."""
    return len(copies) >= 2 and all(c['kept_copies'] == len(copies) for c in copies)


def find(db, *, include_kept=False):
    """Every set with two or more live copies, sorted by name, then number; a kept one only when asked for."""
    ids = [r[0] for r in db.execute('''SELECT item_id FROM main.copy WHERE archived_at IS NULL GROUP BY item_id
        HAVING count(*)>=2 AND (? OR count(kept_copies)<count(*) OR min(kept_copies)<>count(*) OR max(kept_copies)<>count(*))''',
                                    (bool(include_kept),))]
    return sorted(_sets(db, ids), key=lambda s: ((s['name'] or '').casefold(), s['number'] or '', s['item_id']))


def get(db, item_id):
    """One set as `find` lists it, kept or not and also with a single copy, so a screen can show it after a change. None without a live copy."""
    return next(iter(_sets(db, [item_id])), None)


def _sets(db, item_ids):
    """The sets of `item_ids` that have a live copy, read with a fixed number of queries however many there are."""
    if not item_ids:
        return []
    rows = collection._instances(db, 'set', False, None, item_ids=item_ids)
    if not rows:
        return []
    ids = [r['id'] for r in rows]
    shown = completeness.shown(db, ids)
    checked = store_copies.checked_ids(db, ids)
    unfinished = {r[0] for r in db.execute('''SELECT copy_id FROM main.part_check WHERE copy_figure_id IS NULL AND finished=0
        AND copy_id IN (SELECT value FROM json_each(?))''', (json.dumps(ids),))}
    bars = collection._copy_bars(db, ids)
    grouped = {}
    for row in rows:
        grouped.setdefault(row['item_id'], []).append(row)
    heads = [dict(item_id=item_id) for item_id in grouped]
    heads = collection.decorate(db, heads) or heads
    result = []
    for head in heads:
        live = grouped[head['item_id']]
        copies = []
        for row in live:
            bar = bars.get(row['id'])
            check = dict(completeness=shown.get(row['id']), checked=row['id'] in checked, unfinished=row['id'] in unfinished,
                         missing_parts=row['missing_parts'], missing_figures=row['missing_figures'], damaged=row['damaged'], lent=row['lent'],
                         found=bar[0] if bar else None, total=bar[2] if bar else None)
            copies.append(dict(id=row['id'], label=row['label'], build_state=build_state.shown(row), parts_check=check,
                               **{name: row[name] for name in COPY_FIELDS}))
        result.append(dict(item_id=head['item_id'], number=head['number'], number_text=head['number_text'], name=head['name'],
                           year=live[0]['year'], image=head['image'], live_copies=len(live), kept=is_kept(live), copies=copies))
    return result


def keep(db, item_id, *, dry_run=False):
    """Keep every live copy of a set, under one receipt. Returns `dict(event_id, item_id, live_copies, changed)`, `changed` in creation
    order. A set that is kept already writes nothing; `dry_run` writes nothing and names the copies it would write."""
    if type(item_id) is not int or not 0 < item_id < 2**63:                                  # 64 bits, as SQLite holds
        raise ValueError('Choose a set')
    with nullcontext() if dry_run else transaction(db):
        live = db.execute('SELECT id, kept_copies FROM main.copy WHERE item_id=? AND archived_at IS NULL ORDER BY created_at, id', (item_id,)).fetchall()
        if not live:
            raise ValueError('Set is unavailable')
        if len(live) < 2:
            raise ValueError('This set has only one copy')
        changed = [] if is_kept(live) else [r['id'] for r in live]                           # all of them, so the whole set is one receipt
        result = dict(event_id=None, item_id=item_id, live_copies=len(live), changed=changed)
        if dry_run or not changed:
            return result
        before = {r['id']: r for r in collection.snapshot(db, 'copy', changed)}
        db.execute('UPDATE main.copy SET kept_copies=?, updated_at=? WHERE id IN (SELECT value FROM json_each(?))',
                   (len(live), stamp_now(), json.dumps(changed)))
        after = collection.snapshot(db, 'copy', changed)
        result['event_id'] = collection.receipt(db, [('copy', [before[r['id']] for r in after], after)], 'save')
        return result
