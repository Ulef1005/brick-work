"""BrickLink store lots into loose stock (#521 slice B, part 1): read only at BrickLink.

One `client.store_lots()` call compares every BrickLink store lot with the loose stock row linked to it (`synced_from` list key
`lot:<inventory id>`): a lot with no linked row is new, a lot whose quantity differs is `differs`, an equal one is counted as `same`, and a
linked row whose lot BrickLink no longer lists is `gone`. One apply writes the chosen rows in one transaction with one receipt, and its one
Undo takes them all back. Nothing is ever sent to BrickLink (no store lot is created, changed or removed)."""
import json
import sqlite3
from uuid import uuid4

from ...store4 import origins
from ...store4.connect import now as store_now
from .. import errors, items, stock
from .. import undo as undoing
from ..admin import audit, origin
from ..transaction import transaction

FIELD = 'bricklink_stock_receipt'
LIST_PREFIX = 'lot:'
SITE = 'bricklink'
_CONDS = {'N': 'new', 'U': 'used'}


class _Dry(Exception): pass


def _orders():
    from .. import orders
    return orders


def _linked(db, inventory):
    return db.execute(
        "SELECT s.* FROM main.stock s JOIN main.synced_from f ON f.stock_id=s.id "
        "WHERE f.site='bricklink' AND f.list_key=? AND s.archived_at IS NULL AND s.kind='part' ORDER BY s.id LIMIT 1",
        (LIST_PREFIX + inventory,)).fetchone()


def _entry(raw):
    if not isinstance(raw, dict):
        return None
    inventory = raw.get('inventory_id')
    if isinstance(inventory, str) and inventory.isdecimal():
        inventory = int(inventory)
    if isinstance(inventory, bool) or not isinstance(inventory, int):
        return None
    item = raw.get('item') if isinstance(raw.get('item'), dict) else {}
    name = item.get('name')
    return dict(inventory_id=str(inventory), no=item.get('no'), type=item.get('type'), name=name if isinstance(name, str) else None,
                color_id=raw.get('color_id'), quantity=raw.get('quantity'), condition=raw.get('new_or_used'))


def _positive(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _condition(entry):
    value = entry.get('condition')
    return _CONDS.get(value) if isinstance(value, str) else None


def _resolve(db, entry, create=False):
    number, color = entry.get('no'), entry.get('color_id')
    if number in (None, '') or color is None:
        return None, None, 'No part with this number here', False
    try:
        if create:
            item_id, color_id, _suggestions, why = _orders()._place(db, 'P', str(number), str(color))
        else:
            before = after = 0
            try:
                with transaction(db):
                    before = db.total_changes
                    item_id, color_id, _suggestions, why = _orders()._place(db, 'P', str(number), str(color))
                    after = db.total_changes
                    raise _Dry
            except _Dry:
                pass
            if after != before and item_id is not None:
                return None, color_id, None, True
    except (ValueError, TypeError, KeyError, errors.BrickWorkError) as exc:
        return None, None, str(exc) or 'No part with this number here', False
    if item_id is None:
        return None, None, why or 'No part with this number here', False
    return item_id, color_id, None, False


def _colour_name(db, color_id):
    if color_id is None:
        return None
    try:
        row = db.execute('SELECT name FROM main.color WHERE id=?', (color_id,)).fetchone()
    except sqlite3.Error:
        return None
    return row['name'] if row is not None else None


def _part_name(db, item_id, color_id):
    if item_id is None:
        return None
    try:
        found = items.label(db, item_id)
    except (ValueError, errors.BrickWorkError):
        return None
    name = getattr(found, 'name', None)
    if not name:
        return None
    colour = _colour_name(db, color_id)
    return name + (' · ' + colour if colour else '')


def _number(db, item_id, fallback):
    if item_id is not None:
        try:
            found = items.label(db, item_id)
        except (ValueError, errors.BrickWorkError):
            found = None
        if found is not None:
            number = getattr(found, 'number', None)
            if number:
                return number
    return fallback


def _detail(number, condition, quantity):
    parts = []
    if number not in (None, ''):
        parts.append(str(number))
    if condition:
        parts.append(condition)
    if quantity is not None:
        parts.append(f'{quantity} {"piece" if quantity == 1 else "pieces"}')
    return ' · '.join(parts)


def _unmatched(entry, reason):
    quantity = entry['quantity'] if _positive(entry['quantity']) else None
    return dict(id=entry['inventory_id'], state='unmatched',
                label=entry.get('name') or f'BrickLink lot {entry["inventory_id"]}',
                detail=_detail(entry.get('no'), _condition(entry), quantity),
                item_id=None, color_id=None, condition=_condition(entry), remote=quantity, here=None, stock_id=None, reason=reason)


def plan(db, client):
    """One store-lot call, compared with the linked loose stock. Writes nothing anywhere."""
    lots, same, read, seen, done = [], 0, set(), set(), set()
    for raw in client.store_lots() or ():
        entry = _entry(raw)
        if entry is None:
            continue
        inventory = entry['inventory_id']
        if inventory in done:
            continue
        done.add(inventory)
        quantity = entry['quantity']
        found = _linked(db, inventory)
        if found is not None:
            if quantity == 0 and not isinstance(quantity, bool):
                continue      # sold out at BrickLink: the gone loop below offers Keep or Remove
            read.add(inventory)
            if entry['type'] != 'PART' or not _positive(quantity):
                seen.add(found['id'])
                lots.append(_unmatched(entry, 'Only parts are pulled into loose stock' if entry['type'] != 'PART' else 'No quantity at BrickLink'))
                continue
            if found['id'] in seen:
                continue
            seen.add(found['id'])
            if found['quantity'] == quantity:
                same += 1
                continue
            item_id, color_id = found['item_id'], found['color_id']
            state, here, stock_id, pending = 'differs', found['quantity'], found['id'], False
        else:
            read.add(inventory)
            if entry['type'] != 'PART':
                lots.append(_unmatched(entry, 'Only parts are pulled into loose stock'))
                continue
            if not _positive(quantity):
                lots.append(_unmatched(entry, 'No quantity at BrickLink'))
                continue
            item_id, color_id, why, pending = _resolve(db, entry)
            if item_id is None and not pending:
                lots.append(_unmatched(entry, why))
                continue
            state, here, stock_id = 'new', None, None
        condition = _condition(entry)
        number = _number(db, item_id, entry.get('no'))
        label = _part_name(db, item_id, color_id) or entry.get('name') or f'BrickLink lot {inventory}'
        lot = dict(id=inventory, state=state, label=label, detail=_detail(number, condition, quantity),
                   item_id=item_id, color_id=color_id, condition=condition,
                   remote=quantity, here=here, stock_id=stock_id, reason=None)
        if pending:
            lot.update(no=entry.get('no'), color_key=str(entry.get('color_id')))
        lots.append(lot)
    for row in db.execute(
        "SELECT s.*, f.list_key FROM main.stock s JOIN main.synced_from f ON f.stock_id=s.id "
        "WHERE f.site='bricklink' AND f.list_key GLOB 'lot:*' AND s.archived_at IS NULL AND s.kind='part' ORDER BY s.id"):
        inventory = row['list_key'][len(LIST_PREFIX):]
        if inventory in read or row['id'] in seen:
            continue
        seen.add(row['id'])
        number = _number(db, row['item_id'], None)
        label = _part_name(db, row['item_id'], row['color_id']) or f'BrickLink lot {inventory}'
        lots.append(dict(id=inventory, state='gone', label=label, detail=_detail(number, row['condition'], row['quantity']),
                         item_id=row['item_id'], color_id=row['color_id'], condition=row['condition'],
                         remote=None, here=row['quantity'], stock_id=row['id'], reason=None))
    return dict(lots=lots, same=same)


def _choices(lot):
    state = lot['state']
    if state == 'new':
        return [dict(id='add', label='Add as loose stock'), dict(id='skip', label='Skip')], 'add', None
    if state == 'differs':
        return ([dict(id='take', label="Take BrickLink's"), dict(id='keep', label='Keep here')], 'keep',
                f"Here {lot['here']} pieces, at BrickLink {lot['remote']}")
    if state == 'gone':
        return [dict(id='keep', label='Keep here'), dict(id='remove', label='Remove here')], 'keep', 'No longer at BrickLink'
    return [], None, lot.get('reason')


def rows(run):
    """Preview rows for the picked lots (all listed lots when `picked_lots` is None)."""
    picked = None if run.get('picked_lots') is None else set(run['picked_lots'])
    out = []
    for lot in run.get('lots') or ():
        if picked is not None and lot['id'] not in picked:
            continue
        options, default, note = _choices(lot)
        out.append(dict(key=LIST_PREFIX + lot['id'], id=lot['id'], label=lot['label'], detail=lot['detail'], state=lot['state'],
                        note=note, options=options, default=default))
    return out


def _lot_name(inventory):
    return f'BrickLink lot {inventory}'


def _add(db, lot, receipt, stamp, via, actor):
    if _linked(db, lot['id']) is not None:
        raise ValueError('Already here from an earlier sync')
    if lot['item_id'] is None:
        item_id, color_id, why, _ = _resolve(db, dict(no=lot['no'], color_id=lot['color_key']), create=True)
        if item_id is None:
            raise ValueError(why or 'No part with this number here')
    else:
        item_id, color_id = lot['item_id'], lot['color_id']
    name = _lot_name(lot['id'])
    lot_id = uuid4().hex
    db.execute('INSERT INTO main.lot(id, name, note, created_at, updated_at) VALUES(?, ?, ?, ?, ?)',
               (lot_id, name, 'From BrickLink', stamp, stamp))
    audit(db, 'lot:' + lot_id, 'created', None, dict(db.execute('SELECT * FROM main.lot WHERE id=?', (lot_id,)).fetchone()), via=via, actor=actor)
    receipt['lots_made'].append(lot_id)
    change = stock.add_loose(db, item_id=item_id, color_id=color_id, quantity=lot['remote'],
                             condition=lot['condition'], lot_id=lot_id, via=via, actor=actor)
    receipt['stock'].append(change)
    receipt['synced'].append(origins.touch(db, 'stock', change['id'], SITE, at=stamp,
                                           list_key=LIST_PREFIX + lot['id'], list_name=name))


def _take(db, lot, receipt, stamp):
    row = db.execute('SELECT * FROM main.stock WHERE id=? AND archived_at IS NULL', (lot['stock_id'],)).fetchone()
    if row is None:
        raise ValueError('This stock row is gone')
    if row['quantity'] != lot['here']:
        raise ValueError('Changed since the preview · run again')
    db.execute('UPDATE main.stock SET quantity=?, updated_at=? WHERE id=?', (lot['remote'], stamp, lot['stock_id']))
    receipt['edits'].append(dict(id=lot['stock_id'], before=dict(quantity=row['quantity'], updated_at=row['updated_at']),
                                 quantity=lot['remote'], updated_at=stamp))


def _remove(db, lot, receipt, stamp):
    row = db.execute('SELECT * FROM main.stock WHERE id=? AND archived_at IS NULL', (lot['stock_id'],)).fetchone()
    if row is None:
        raise ValueError('This stock row is gone')
    if stock.dependents(db, lot['stock_id']):
        raise ValueError('This stock has a Take, Give or allocation · remove it there first')
    db.execute('UPDATE main.stock SET archived_at=?, updated_at=? WHERE id=?', (stamp, stamp, lot['stock_id']))
    receipt['archived'].append(dict(id=lot['stock_id'], archived_at=stamp, updated_at=stamp))


def apply(db, run, form, *, via=None, actor=None):
    """Write the chosen lot rows in one transaction with one receipt. Skip and Keep write nothing (and no stage)."""
    lots = {}
    for lot in run.get('lots') or ():
        lots.setdefault(lot['id'], lot)
    chosen = []
    for row in rows(run):
        if not row['options']:
            continue
        action = form.get(row['key']) if isinstance(form, dict) else None
        if action not in {option['id'] for option in row['options']}:
            action = row['default']
        if action in ('skip', 'keep'):
            continue
        chosen.append((row, action))
    from .. import plans
    plan_id = 'stock:' + str(run['id'])      # its own plan row: a run's loose-stock pull is applied at most once, even after an interruption
    done = plans.applied(db, 'sync', plan_id)
    if done:      # checked before "nothing chosen", so a rerun after a stop still hands back the first event and its stages
        return dict(event=done['event_id'], stages=dict(done['counts'].get('stages') or {}), already_applied=True)
    if not chosen:
        return dict(event=None, stages={})
    if via is None:
        via, actor = origin()
    stamp = store_now()
    receipt = dict(run=run['id'], lots_made=[], synced=[], stock=[], edits=[], archived=[])
    stages = {}
    with transaction(db), origins.adding(SITE):
        done = plans.applied(db, 'sync', plan_id)
        if done:
            return dict(event=done['event_id'], stages=dict(done['counts'].get('stages') or {}), already_applied=True)
        handled = set()
        for row, action in chosen:
            if row['id'] in handled:
                continue
            handled.add(row['id'])
            lot = lots[row['id']]
            part = dict(lots_made=[], synced=[], stock=[], edits=[], archived=[])
            try:
                with transaction(db):
                    if action == 'add':
                        _add(db, lot, part, stamp, via, actor)
                    elif action == 'take':
                        _take(db, lot, part, stamp)
                    elif action == 'remove':
                        _remove(db, lot, part, stamp)
            except ValueError as exc:
                stages[row['id']] = dict(status='failed', action=action, message=str(exc))
            else:
                for key in ('lots_made', 'synced', 'stock', 'edits', 'archived'):
                    receipt[key].extend(part[key])
                stages[row['id']] = dict(status='done', action=action, message=None)
        receipt['counts'] = dict(lots_made=len(receipt['lots_made']), stock=len(receipt['stock']),
                                 edits=len(receipt['edits']), archived=len(receipt['archived']))
        audit(db, 'sync:' + SITE, FIELD, None, receipt, via=via, actor=actor)
        event = db.execute('SELECT last_insert_rowid()').fetchone()[0]
        plans.mark(db, 'sync', plan_id, dict(event_id=event, counts=dict(receipt['counts'], stages=stages), at=stamp), source=SITE, created_at=run.get('created_at'))
    return dict(event=event, stages=stages)


def _live_lot(db, lot_id):
    return db.execute('SELECT 1 FROM main.lot WHERE id=? AND archived_at IS NULL', (lot_id,)).fetchone() is not None


def _undo(db, event, via, actor):
    """Reverse one loose-stock pull exactly, refusing when anything it wrote was changed since."""
    r = json.loads(event['new_value'])
    changed = 'Something from this sync has changed since · undo the later change first'
    stamp = store_now()
    for entry in reversed(r.get('archived') or []):
        row = db.execute('SELECT * FROM main.stock WHERE id=?', (entry['id'],)).fetchone()
        if row is None or row['archived_at'] != entry['archived_at'] or row['updated_at'] != entry['updated_at']:
            raise ValueError(changed)
        if db.execute('SELECT 1 FROM main.synced_from mine JOIN main.synced_from other ON other.site=mine.site AND other.list_key=mine.list_key '
                      'AND other.stock_id<>mine.stock_id JOIN main.stock s ON s.id=other.stock_id AND s.archived_at IS NULL '
                      'WHERE mine.stock_id=? AND mine.site=? LIMIT 1', (entry['id'], SITE)).fetchone():
            raise ValueError(changed)      # a newer live row is linked to the same BrickLink lot: two rows would claim it
        db.execute('UPDATE main.stock SET archived_at=NULL, updated_at=? WHERE id=?', (stamp, entry['id']))
    for entry in reversed(r.get('edits') or []):
        row = db.execute('SELECT * FROM main.stock WHERE id=?', (entry['id'],)).fetchone()
        if row is None or row['quantity'] != entry['quantity'] or row['updated_at'] != entry['updated_at']:
            raise ValueError(changed)
        db.execute('UPDATE main.stock SET quantity=?, updated_at=? WHERE id=?',
                   (entry['before']['quantity'], entry['before']['updated_at'], entry['id']))
    for change in reversed(r.get('stock') or []):
        try:
            stock.undo_added(db, change, via=via, actor=actor)
        except ValueError:
            raise ValueError(changed) from None
    for entry in reversed(r.get('synced') or []):
        origins.untouch(db, entry)
    for lot_id in reversed(r.get('lots_made') or []):
        if _live_lot(db, lot_id) and not db.execute('SELECT 1 FROM main.stock WHERE lot_id=? AND archived_at IS NULL', (lot_id,)).fetchone():
            db.execute('UPDATE main.lot SET archived_at=?, updated_at=? WHERE id=? AND archived_at IS NULL', (stamp, stamp, lot_id))
            audit(db, 'lot:' + lot_id, 'archived_at', None, stamp, via=via, actor=actor)
    audit(db, 'sync:' + SITE, 'undo', None, {'undoes': event['id']}, via=via, actor=actor)
    undo_id = db.execute('SELECT last_insert_rowid()').fetchone()[0]
    db.execute('INSERT INTO main.event_undo(event_id, undo_event_id) VALUES(?, ?)', (event['id'], undo_id))
    return {'event_id': undo_id}


undoing.register('sync', FIELD, _undo)
