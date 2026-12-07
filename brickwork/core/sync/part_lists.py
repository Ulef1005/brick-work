"""Rebrickable part lists into loose stock (#471): pull only (Ulf, commission N round 0, 2026-11-19: "All five as drawn").

The person chooses which of their Rebrickable part lists are synced (none by default, the link's `part_lists`). Each list lands in one lot
of its own by default, made at the first pull and named after the list (the link remembers it in `part_list_lots`); a preview row can pick
another live lot. A plan compares each list with the loose parts in its lot, by part and colour: **New there** (Rebrickable has more) is
ticked with the difference; **Different** (more here) and **Only here** (none there) are listed and never pulled. Numbers that name no part
or no colour here are listed with the reason. One apply is one transaction with one receipt: the stock it adds (Added via Rebrickable,
#551), the tag *imported from Rebrickable*, the lots it made and Last synced from per list; one Undo takes it all back. Sending loose parts
to Rebrickable is out of scope (decided: pull only).

ASSUMED SHAPE (Rebrickable's API documentation, not checked live: the test instance has no user token): `GET /users/{token}/partlists/`
returns `{id, name, num_parts}` rows; `GET /users/{token}/partlists/{id}/parts/` returns `{quantity, part: {part_num}, color: {id}}` rows,
paged as the set lists are. If the reply differs, fix `adapters.parse_part_list_row`."""
import json
from datetime import datetime, timezone
from uuid import uuid4

from ...store4 import origins
from ...store4.connect import now as store_now
from .. import errors, stock
from .. import undo as undoing
from ..admin import origin
from ..transaction import transaction
from . import loose_stock

FIELD = 'parts_receipt'


def _sync():
    from .. import sync                                   # the package imports this module
    return sync


def chosen(db):
    """The part list ids the person chose to sync (none by default)."""
    return list(_sync()._setting(db, 'rebrickable', 'link', {}).get('part_lists') or [])


def _lots(db):
    return dict(_sync()._setting(db, 'rebrickable', 'link', {}).get('part_list_lots') or {})


def _part_item(db, number):
    """The catalogue part a Rebrickable part number names, or None."""
    from .. import add
    try:
        return add._pick(db, 'part', number)
    except ValueError:
        return None


def _colour(db, key):
    from .. import add
    try:
        return add._rebrickable_colour(db, key)
    except ValueError:
        return None


def _numbers(db, item, colour):
    """(Rebrickable part number, Rebrickable colour id) of a row only here, for the preview's words."""
    found = [None, None]
    for store in _sync()._stores(db):
        if found[0] is None:
            part = db.execute(f'SELECT born_key FROM {store}.item WHERE id=?', (item,)).fetchone()
            if part is not None and part[0] is not None:
                found[0] = part[0]
        if found[1] is None and colour is not None:
            shade = db.execute(f"SELECT born_key FROM {store}.color WHERE id=? AND born_provider='rebrickable'", (colour,)).fetchone()
            if shade is not None and shade[0] is not None:
                found[1] = int(shade[0])
    return found


def _there(db, client, list_id, unmatched):
    # single place to read a Rebrickable list as {(item, colour): [quantity, part number, colour id]}, use it rather than writing a copy
    there = {}
    for raw in client.part_list_parts(list_id):
        if raw is None:
            unmatched.append(dict(list_id=list_id, part_no=None, color_no=None, quantity=None, reason='Rebrickable sent a row that could not be read'))
            continue
        item, colour = _part_item(db, raw['part_no']), _colour(db, raw['color_id'])
        if item is None or colour is None:
            unmatched.append(dict(list_id=list_id, part_no=raw['part_no'], color_no=raw['color_id'], quantity=raw['quantity'],
                                  reason='No part with this number here' if item is None else 'No colour with this Rebrickable id here'))
            continue
        entry = there.setdefault((item, colour), [0, raw['part_no'], raw['color_id']])
        entry[0] += raw['quantity']
    return there


def _here(db, lot, list_id):
    # single place for the loose parts a list is compared with, {(item, colour): quantity}, use it rather than writing a copy
    return {(r[0], r[1]): r[2] for r in db.execute(
        "SELECT s.item_id, s.color_id, sum(s.quantity) FROM main.stock s "
        "WHERE s.kind='part' AND s.archived_at IS NULL AND ("
        "(? IS NOT NULL AND s.lot_id=?) OR "
        "EXISTS (SELECT 1 FROM main.synced_from f WHERE f.stock_id=s.id AND f.site='rebrickable' AND f.list_key=?)"
        ") GROUP BY s.item_id, s.color_id", (lot, lot, f'part:{list_id}'))}


def _state(r, h):
    # single place for a row's state and the count to pull (remote r differs from here h), use it rather than writing a copy
    state = 'add' if r > h else 'only_here' if r == 0 else 'differs'
    return state, r - h if state == 'add' else 0


def plan(db, *, http=None):
    """The preview of a part-list pull. Writes nothing to the collection."""
    # new branches go into its helpers (_there, _here, _state), not back into this body
    sync = _sync()
    wanted = chosen(db)
    if not wanted:
        raise errors.ValidationFailed('Choose the Rebrickable part lists to sync first')
    client = sync.adapters.adapter(db, 'rebrickable', http)
    lists = {r['id']: r for r in client.part_lists()}
    gone = [i for i in wanted if i not in lists]
    if gone:
        raise errors.ValidationFailed('A chosen Rebrickable part list no longer exists · choose again')
    made = sync.now().isoformat()      # before the first read (#892). `planned_at` stays; a sync run renews `created_at` so its plans do not expire
    lots = _lots(db)
    rows, unmatched, out_lists = [], [], []
    for list_id in wanted:
        lot = lots.get(str(list_id)) if loose_stock._live_lot(db, lots.get(str(list_id))) else None
        there = _there(db, client, list_id, unmatched)
        here = _here(db, lot, list_id)
        for (item, colour) in sorted(set(there) | set(here), key=lambda k: (k[0], -1 if k[1] is None else k[1])):
            r, part_no, color_no = there.get((item, colour)) or [0, *_numbers(db, item, colour)]
            h = here.get((item, colour), 0)
            if r == h:
                continue
            state, count = _state(r, h)
            rows.append(dict(key=f'{list_id}:{item}:{colour}', list_id=list_id, item_id=item, color_id=colour, part_no=part_no, color_no=color_no,
                             remote=r, here=h, state=state, count=count, tickable=count > 0, action='add' if count else None))
        out_lists.append(dict(id=list_id, name=lists[list_id]['name'], lot_id=lot, new_lot=lot is None))
    value = dict(id=uuid4().hex, created_at=made, planned_at=made, direction='parts', source='rebrickable', lists=out_lists, rows=rows,
                 unmatched=unmatched, summary=dict(add=sum(1 for r in rows if r['state'] == 'add'), differs=sum(1 for r in rows if r['state'] == 'differs'),
                                                   only_here=sum(1 for r in rows if r['state'] == 'only_here'), unmatched=len(unmatched)))
    return sync._save_plan(db, value)


def _check_lots(value, lots):
    # single place to check the lots a caller sent ({row key: lot id}) against the plan's rows, use it rather than writing a copy
    lots = {} if lots is None else lots
    if not isinstance(lots, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in lots.items()):
        raise errors.ValidationFailed('Send the lots as an object of row key to lot id')
    if set(lots) - {r['key'] for r in value['rows']}:
        raise errors.ValidationFailed('Unknown part-list rows')
    return lots


def _own_lots(db, value, rows, lots, own, receipt, stamp, via, actor):
    # single place to make the lots of the lists that need one (fills `own` and the receipt), use it rather than writing a copy
    for entry in value['lists']:
        needed = any(r['list_id'] == entry['id'] and r['key'] not in lots for r in rows)
        if needed and not loose_stock._live_lot(db, own.get(str(entry['id']))):
            lot_id = loose_stock._make_lot(db, entry['name'] or f'Rebrickable part list {entry["id"]}', 'From Rebrickable', stamp, via, actor)
            receipt['lots_made'][str(entry['id'])] = lot_id
            own[str(entry['id'])] = lot_id


def _parse_ts(stamp):
    dt = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    return dt if dt.tzinfo is None else dt.astimezone(timezone.utc).replace(tzinfo=None)


def _applied_at(db, sync, receipt, source):
    other_id = receipt.get('plan')
    if not other_id:
        return None
    try:
        other = sync.load_plan(db, other_id, 'parts')
    except (sync.PlanExpired, errors.ValidationFailed, errors.NotFound, FileNotFoundError):
        other = None
    if other is not None and other.get('applied'):
        if other.get('source') != source:
            return None
        return other['applied'].get('at')
    if receipt.get('source') == source:
        return receipt.get('applied_at')
    return None


def _check_not_superseded(db, sync, value):
    # single place to refuse a part-list plan superseded by a later apply of the same source, use it rather than writing a copy
    created_at = value.get('planned_at') or value.get('created_at')
    source = value.get('source')
    if not created_at or not source:
        return
    made = _parse_ts(created_at)
    for (raw,) in db.execute(f"SELECT e.new_value FROM main.event e WHERE e.entity_kind='sync' AND e.field=? AND NOT {undoing.undone_sql('e')}", (FIELD,)):
        receipt = json.loads(raw)
        if receipt.get('plan') == value['id']:
            continue
        at = _applied_at(db, sync, receipt, source)
        if at and _parse_ts(at) > made:
            raise errors.ValidationFailed(
                'This part list plan is out of date: another part list plan was applied after it was made. Plan again.')


def apply(db, plan_id, ticked=None, *, lots=None, via=None, actor=None):
    """Add the ticked rows' difference to loose stock in one transaction with one receipt (`sync:<plan>` / `parts_receipt`). `lots`
    ({row key: lot id}) puts a row into another live lot than its list's own. Never lowers or removes stock here."""
    # new branches go into its helpers (_check_lots, _own_lots, _check_not_superseded), not back into this body
    sync = _sync()
    value, done = loose_stock.load_or_done(db, plan_id, 'parts', FIELD)      # a plan applied before answers even when its file is gone (#1205)
    if done:
        return done
    if value.get('source') == 'brickowl':
        raise errors.ValidationFailed('This is a Brick Owl lots plan: it runs with a sync run')      # #522 slice 7a
    done = loose_stock._already(db, plan_id)
    if done:
        return done
    rows = sync._ticked(value, ticked)
    lots = _check_lots(value, lots)
    if via is None:
        via, actor = origin()
    receipt = dict(plan=plan_id, source=value.get('source') or 'rebrickable',
                   stock=[], stock_flags=[], lots_made={}, link_before=None, flag=None, flag_created=None, synced=[])
    with transaction(db), origins.adding('rebrickable'):
        done = loose_stock._already(db, plan_id)
        if done:
            return done
        _check_not_superseded(db, sync, value)
        stamp = receipt['applied_at'] = store_now()      # inside the write lock, so later than every plan that could not see this apply (#892)
        for lot in set(lots.values()):
            if not loose_stock._live_lot(db, lot):
                raise errors.ValidationFailed('Choose a lot that exists')
        link_value = sync._setting(db, 'rebrickable', 'link', {})
        receipt['link_before'] = link_value
        own = dict(link_value.get('part_list_lots') or {})
        flag = receipt['flag'] = sync._flag(db, 'rebrickable', receipt) if rows else None
        _own_lots(db, value, rows, lots, own, receipt, stamp, via, actor)
        names = {e['id']: e['name'] for e in value['lists']}
        for row in rows:
            lot_id = lots.get(row['key']) or own[str(row['list_id'])]
            change = stock.add_loose(db, item_id=row['item_id'], color_id=row['color_id'], quantity=row['count'], condition=None, lot_id=lot_id,
                                     via=via, actor=actor)
            receipt['stock'].append(change)
            loose_stock._add_tagged(db, receipt, flag, change)
            receipt['synced'].append(origins.touch(db, 'stock', change['id'], 'rebrickable', at=stamp, list_key=f'part:{row["list_id"]}',
                                                   list_name=names[row['list_id']]))
        if own != (link_value.get('part_list_lots') or {}):
            sync._put(db, 'rebrickable', 'link', dict(link_value, part_list_lots=own))
        counts = dict(rows=len(rows), pieces=sum(r['count'] for r in rows), lots_made=len(receipt['lots_made']))
        receipt['counts'] = counts
        event = loose_stock._record_applied(db, plan_id, FIELD, receipt, counts, stamp, 'rebrickable', value['created_at'], via, actor)
    value['applied'] = dict(event_id=event, counts=counts, at=stamp)
    sync._store_plan(db, value)
    return dict(event_id=event, already_applied=False, counts=counts)


def _forget_lots(db, sync, made_items, archived):
    # single place to drop the link's entries of the lots this undo archived, use it rather than writing a copy
    current = sync._setting(db, 'rebrickable', 'link', {})
    after_lots = dict(current.get('part_list_lots') or {})
    changed = False
    for key, lot_id in made_items:
        if lot_id not in archived:
            continue
        if key is not None:
            if after_lots.get(key) == lot_id:
                after_lots.pop(key, None)
                changed = True
        else:
            for k, v in list(after_lots.items()):
                if v == lot_id:
                    after_lots.pop(k, None)
                    changed = True
    if changed:
        sync._put(db, 'rebrickable', 'link', dict(current, part_list_lots=after_lots))


def _undo(db, event, via, actor):
    """Reverse one part-list pull exactly: the stock it added, its tag links, the lots it made (still empty) and Last synced from."""
    # new branches go into its helpers (_forget_lots and the loose_stock undo helpers), not back into this body
    r = json.loads(event['new_value'])
    sync = _sync()
    loose_stock._undo_stock(db, r, via, actor)
    stamp = store_now()
    lots_made = r['lots_made']
    made_items = lots_made.items() if isinstance(lots_made, dict) else [(None, lid) for lid in lots_made]
    archived = set()
    for _, lot_id in made_items:
        if loose_stock._archive_if_empty(db, lot_id, stamp, via, actor):
            archived.add(lot_id)
    if r.get('flag_created'):
        loose_stock._drop_unused_flag(db, r['flag_created'])
    _forget_lots(db, sync, made_items, archived)
    return undoing.mark_undone(db, event, 'sync:' + r['plan'], via=via, actor=actor)


undoing.register('sync', FIELD, _undo)
