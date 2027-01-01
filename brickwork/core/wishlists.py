"""Named wishlists, their receipts and the portable exports on the 4.0 store (M.8g, issue #110; design 5 `wishlist` / `wish`, 5.1).

A wishlist is a `wishlist` row; a wish is a `wish` row with a uuid id, a kind word, an item id and, for a part, a colour id. A list holds
one live wish per item and colour (`wish_live_key`). Every change is one `collection` receipt event (`collection.receipt`), reversed by
`collection.undo`. The exports name an item for BrickLink through `core.items` (the preferred confirmed link, else a BrickLink-born number)
and for Rebrickable by its Rebrickable number: a row that cannot be named is **left out and listed** in the summary, never exported
under a made-up number and never a reason to stop the export."""
import io
import json
import time
from collections import defaultdict
from contextlib import nullcontext
from decimal import Decimal, InvalidOperation
from uuid import uuid4
from xml.etree import ElementTree as ET

from . import add, admin, collection, errors, items, wish_progress
from .currency import configured_currency
from .known_secrets import known_secrets
from .sources.base import redact
from .transaction import transaction
from ..store4 import origins
from ..store4.audit import OPERATION_KEY
from ..store4.connect import now as stamp_now

DEFAULT = 'default'
CUSTOM_SET = 'Custom set, not in any catalogue'


def listing(db, *, archived=False):
    return [dict(r) for r in db.execute('''SELECT l.*,count(w.id) AS count FROM wishlist l
        LEFT JOIN wish w ON w.wishlist_id=l.id AND w.archived_at IS NULL
        WHERE (? OR l.archived_at IS NULL) GROUP BY l.id ORDER BY l.sort,l.name,l.id''', (archived,))]


def counts(db):
    """`{wishlist id: dict(sets, parts)}`: the live wishes of every active list, grouped by kind."""
    found = {}
    for r in db.execute('''SELECT w.wishlist_id,w.kind,count(*) AS count FROM wish w
        JOIN wishlist l ON l.id=w.wishlist_id
        WHERE l.archived_at IS NULL AND w.archived_at IS NULL
        GROUP BY w.wishlist_id,w.kind'''):
        entry = found.setdefault(r['wishlist_id'], dict(sets=0, parts=0))
        if r['kind'] == 'set':
            entry['sets'] += r['count']
        elif r['kind'] == 'part':
            entry['parts'] += r['count']
    return found


def first_wishes(db, item_ids):
    """`{item_id: wish_id}`: per item, the live wish the wishlist page shows first (reads only)."""
    ids = sorted(set(item_ids))
    if not ids:
        return {}
    found = {}
    for r in db.execute('''SELECT w.item_id,w.id FROM wish w
        JOIN wishlist l ON l.id=w.wishlist_id
        WHERE l.archived_at IS NULL AND w.archived_at IS NULL
        AND w.item_id IN (SELECT value FROM json_each(?))
        ORDER BY l.sort,l.id,w.id''', (json.dumps(ids),)):
        found.setdefault(r['item_id'], r['id'])
    return found


def require(db, identifier=DEFAULT):
    row = db.execute('SELECT * FROM wishlist WHERE id=? AND archived_at IS NULL', (identifier,)).fetchone()
    if not row:
        raise ValueError('Choose an active wishlist')
    return dict(row)


def _set_archived(db, identifier, before, restoring, stamp):
    """The wishes an archive or restore of one list touches; single place, use it rather than writing a copy."""
    if (before[0]['archived_at'] is None) == restoring:
        raise ValueError('Wishlist is already ' + ('active' if restoring else 'archived'))
    if not restoring:
        # The stamp tells the wishes archived with the list from the ones archived on their own, so it must differ from theirs.
        taken = {r[0] for r in db.execute('SELECT DISTINCT archived_at FROM wish WHERE wishlist_id=? AND archived_at IS NOT NULL', (identifier,))}
        while stamp in taken:
            time.sleep(0.001)
            stamp = stamp_now()
    wishes = [dict(r) for r in db.execute('SELECT * FROM wish WHERE wishlist_id=? AND archived_at IS ?',
               (identifier, before[0]['archived_at'] if restoring else None))]
    if restoring:
        for r in wishes:
            collection.wish_collision(db, 'wish', dict(r, archived_at=None))
    db.execute('UPDATE wishlist SET archived_at=? WHERE id=?', (None if restoring else stamp, identifier))
    db.execute('UPDATE wish SET archived_at=?,updated_at=? WHERE id IN (SELECT value FROM json_each(?))',
               (None if restoring else stamp, stamp, json.dumps([r['id'] for r in wishes])))
    return wishes


def _write_fields(db, identifier, before, data, stamp):
    """Create or edit one list and return its id; single place, use it rather than writing a copy."""
    if before and before[0]['archived_at']:
        raise ValueError('Restore the wishlist first')
    name = str(data.get('name', before[0]['name'] if before else '') or '').strip()
    if not name or len(name) > 120:
        raise ValueError('Enter a wishlist name up to 120 characters')
    note = data.get('note', before[0]['note'] if before else None)
    sort = data.get('sort', before[0]['sort'] if before else 0)
    if type(sort) is not int:
        raise ValueError('Choose a whole sort number')
    bl_id = data.get('bricklink_id', before[0]['bricklink_id'] if before else None)
    if bl_id is not None and (not isinstance(bl_id, str) or not (bl_id.isascii() and bl_id.isdecimal())):
        raise ValueError('Enter a numeric BrickLink wanted list id')
    if bl_id and db.execute('SELECT 1 FROM wishlist WHERE bricklink_id=? AND id!=?', (bl_id, identifier or '')).fetchone():
        raise errors.Conflict('BrickLink wanted list id is already linked')
    if before:
        db.execute('UPDATE wishlist SET name=?,note=?,sort=?,bricklink_id=? WHERE id=?', (name, note, sort, bl_id, identifier))
        return identifier
    identifier = uuid4().hex
    db.execute('INSERT INTO wishlist(id,name,note,sort,created_at,bricklink_id) VALUES(?,?,?,?,?,?)',
               (identifier, name, note, sort, stamp, bl_id))
    return identifier


def save(db, identifier=None, data=None, *, action='save'):
    # New branches go into the helpers, not back into this body.
    data = data or {}
    with transaction(db):
        before = collection.snapshot(db, 'wishlist', [identifier]) if identifier else []
        if (identifier or action in ('archive', 'restore')) and not before:
            raise ValueError('Wishlist is unavailable')
        stamp = stamp_now()
        wishes = []
        if action in ('archive', 'restore'):
            wishes = _set_archived(db, identifier, before, action == 'restore', stamp)
        else:
            identifier = _write_fields(db, identifier, before, data, stamp)
        changes = [('wishlist', before, collection.snapshot(db, 'wishlist', [identifier]))]
        if wishes:
            changes.append(('wish', wishes, collection.snapshot(db, 'wish', [r['id'] for r in wishes])))
        event = collection.receipt(db, changes, 'save')
        return identifier, event


def _check_transfer(db, ids, target, copy):
    """The snapshot of the wishes to move or copy, after the refusals; single place, use it rather than writing a copy."""
    require(db, target)
    before = collection.snapshot(db, 'wish', ids)
    if len(before) != len(ids) or any(r['archived_at'] for r in before):
        raise ValueError('Wish is unavailable')
    keys = [(r['item_id'], r['color_id']) for r in before]
    if len(set(keys)) != len(keys):
        raise errors.Conflict('Selected wishes repeat an item and colour')
    current = {(r['item_id'], r['color_id']): r['id'] for r in db.execute(
        'SELECT id,item_id,color_id FROM wish WHERE wishlist_id=? AND archived_at IS NULL', (target,))}
    for r in before:
        existing = current.get((r['item_id'], r['color_id']))
        if existing is not None and (copy or existing != r['id']):
            raise errors.Conflict('An item and colour already exists in the target list')
    return before


def _copy_wishes(db, before, ids, target, stamp):
    """The receipt changes of copying the wishes and their flags into the target; single place, use it rather than writing a copy."""
    new_ids = []
    for r in before:
        values = {k: v for k, v in r.items() if k != 'id'}
        values.update(id=uuid4().hex, wishlist_id=target, added_at=stamp, updated_at=stamp, added_via=origins.current())
        db.execute('INSERT INTO wish(' + ','.join(values) + ') VALUES(' + ','.join('?' for _ in values) + ')', tuple(values.values()))
        new_ids.append(values['id'])
    changes = [('wish', [], collection.snapshot(db, 'wish', new_ids))]
    flags = defaultdict(list)
    for flag in db.execute('SELECT wish_id,flag_id FROM wish_flag WHERE wish_id IN (SELECT value FROM json_each(?)) ORDER BY wish_id,flag_id', (json.dumps(ids),)):
        flags[flag['wish_id']].append(flag['flag_id'])
    for source, destination in zip(before, new_ids):
        copied = [dict(wish_id=destination, flag_id=flag) for flag in flags[source['id']]]
        if copied:
            db.executemany('INSERT INTO wish_flag(wish_id,flag_id) VALUES(:wish_id,:flag_id)', copied)
            changes.append(('wish_flag', [], collection.links(db, 'wish_flag', destination)))
    return changes


def transfer(db, ids, target, *, copy=False):
    # New branches go into the helpers, not back into this body.
    if not isinstance(ids, list) or not ids or len(ids) > 500 or len(set(ids)) != len(ids) or not all(isinstance(i, str) for i in ids):
        raise ValueError('Choose up to 500 wishes once each')
    with transaction(db):
        before = _check_transfer(db, ids, target, copy)
        stamp = stamp_now()
        if copy:
            return collection.receipt(db, _copy_wishes(db, before, ids, target, stamp), 'save')
        db.execute('UPDATE wish SET wishlist_id=?,updated_at=? WHERE id IN (SELECT value FROM json_each(?))', (target, stamp, json.dumps(ids)))
        return collection.receipt(db, [('wish', before, collection.snapshot(db, 'wish', ids))], 'save')


def _other_lists(db, wish):
    """The names of the other active lists with a live wish for the same item and colour, in list order."""
    return [r[0] for r in db.execute('''SELECT l.name FROM wishlist l WHERE l.archived_at IS NULL AND l.id!=?
        AND EXISTS(SELECT 1 FROM wish w WHERE w.wishlist_id=l.id AND w.archived_at IS NULL AND w.item_id=? AND w.color_id IS ?)
        ORDER BY l.sort,l.name,l.id''', (wish['wishlist_id'], wish['item_id'], wish['color_id']))]


def to_owned(db, wish_id, quantity, condition=None, *, completeness=None):
    """Buy a wish or part of it: add the copies (a set) or the loose stock, then close the wish or lower it, under one operation key.

    The wish closes when the number bought reaches what was still wanted (its quantity minus its filled count before the buy), also when it was
    already filled. Otherwise the quantity drops by the number bought and the filled count from before is kept as the manual value: a set wish
    counts every live copy as filled, so without the kept count a buy would be counted twice ("1 of 3" must become "1 of 2", not "2 of 2").
    The consequence: copies added later in another way no longer raise this wish's count.

    Returns `ids` (the copy ids, or the stock id), `still_wanted`, `other_lists` (the other lists that wish the same) and `event_ids`
    (the add receipt's event, then the wish's; a caller undoes them newest first)."""
    quantity = add.quantity(quantity)
    with transaction(db):
        row = db.execute('SELECT * FROM wish WHERE id=? AND archived_at IS NULL', (wish_id,)).fetchone()
        if row is None:
            raise errors.NotFound('No such wish')
        wish = dict(row)
        if quantity > wish['quantity']:
            raise errors.Conflict('Wished quantity changed')
        condition = condition or (wish['condition'] if wish['condition'] in ('new', 'used') else 'used')
        filled = wish_progress.annotate(db, [dict(wish)])[0]['qty_filled']
        wanted = wish['quantity'] - filled
        is_set = wish['kind'] == 'set'
        with nullcontext() if OPERATION_KEY.get() else admin.operation():
            made = add.add_rows(db, wish['item_id'], wish['color_id'], 'owned' if is_set else 'loose', quantity=quantity, condition=condition,
                                completeness=completeness, decision='another')
            if quantity >= wanted:
                event = collection.save(db, 'wish', [wish_id], {}, archive=True)
            else:
                event = collection.save(db, 'wish', [wish_id], {'quantity': wish['quantity'] - quantity, 'qty_filled_manual': filled})
        return dict(ids=made['copies'] if is_set else [made['stock']['id']], still_wanted=max(wanted - quantity, 0),
                    other_lists=_other_lists(db, wish), event_ids=[made['event_id'], event])


def _rebrickable_keys(db, ids, table, link_table, column, require_key):
    """`{id: {Rebrickable keys}}`: the born key of a Rebrickable-born row, else its confirmed Rebrickable links. The single place for this lookup, use it rather than writing a copy; collection_export._rebrickable_colours differs on purpose (one string per colour, born key only, catalogue store too)."""
    packed = json.dumps(sorted(ids))
    born = ' AND born_key IS NOT NULL' if require_key else ''
    found = {r['id']: {r['born_key']} for r in db.execute(f"""SELECT id,born_key FROM main.{table} WHERE born_provider='rebrickable'{born}
        AND id IN (SELECT value FROM json_each(?))""", (packed,))}
    linked = defaultdict(set)
    marks = ','.join('?' * len(items.CONFIRMED))
    for r in db.execute(f"""SELECT {column},provider_key FROM main.{link_table} WHERE provider='rebrickable' AND status IN ({marks})
        AND {column} IN (SELECT value FROM json_each(?))""", (*items.CONFIRMED, packed)):
        linked[r[column]].add(r['provider_key'])
    return {**linked, **found}


def _rebrickable_numbers(db, item_ids):
    """`{item id: {Rebrickable numbers}}`: the born key of a Rebrickable-born item, else the confirmed Rebrickable links of a local one."""
    return _rebrickable_keys(db, item_ids, 'item', 'item_link', 'item_id', True)


def _rebrickable_colours(db, color_ids):
    """`{colour id: {Rebrickable colour numbers}}`: the born key of a Rebrickable-born colour, else its confirmed Rebrickable links."""
    return _rebrickable_keys(db, [c for c in color_ids if c is not None], 'color', 'color_link', 'color_id', False)


def _max_price(r, currency):
    """`(MAXPRICE value or None, note reason or None)` for one wish; single place, use it rather than writing a copy."""
    if r['max_price'] is None:
        return None, None
    try:
        positive = Decimal(r['max_price']) > 0
    except InvalidOperation:
        positive = False
    if (r['max_price_currency'] or '').upper() == currency.upper() and positive:
        return r['max_price'], None
    return None, 'MAXPRICE omitted: currency differs or limit is zero'


def _bricklink_xml(db, rows, labels, currency, condition, summary, named):
    """The BrickLink wanted-list XML of the rows, filling `summary`; single place, use it rather than writing a copy."""
    root = ET.Element('INVENTORY')
    secrets = known_secrets(db)
    for r in rows:
        label = labels.get((r['item_id'], r['color_id']))
        if label and label.source == items.CUSTOM:
            summary['omitted'].append(dict(id=r['id'], item_no=named(r), reason=CUSTOM_SET))
            continue
        key = label.bricklink if label else None
        if key is None:
            summary['omitted'].append(dict(id=r['id'], item_no=named(r), reason='No BrickLink number'))
            continue
        if r['kind'] == 'part' and key[2] is None:
            summary['omitted'].append(dict(id=r['id'], item_no=named(r), reason='No BrickLink colour'))
            continue
        item = ET.SubElement(root, 'ITEM')
        fields = dict(ITEMTYPE=key[0], ITEMID=key[1])
        if r['color_id'] is not None:
            fields['COLOR'] = str(key[2])
        fields['MINQTY'] = str(r['quantity'])
        max_price, note = _max_price(r, currency)
        if max_price is not None:
            fields['MAXPRICE'] = max_price
        if note:
            summary['notes'].append(dict(id=r['id'], item_no=named(r), reason=note))
        if r['condition'] in ('new', 'used'):
            fields['CONDITION'] = {'new': 'N', 'used': 'U'}[r['condition']]
        elif condition in ('new', 'used'):
            fields['CONDITION'] = {'new': 'N', 'used': 'U'}[condition]
        if r.get('qty_filled'):
            fields['QTYFILLED'] = str(min(r['qty_filled'], r['quantity']))
        fields.update(REMARKS=redact(r['note'] or '', secrets), NOTIFY='N')
        if r['list_bricklink_id']:
            fields['WANTEDLISTID'] = r['list_bricklink_id']
        for name, value in fields.items():
            ET.SubElement(item, name).text = value
        summary['exported'] += 1
    return ET.tostring(root, encoding='unicode')


def _rebrickable_csv(db, rows, labels, kind, summary, named):
    """The Rebrickable CSV of the rows, filling `summary`; single place, use it rather than writing a copy."""
    wanted = 'set' if kind == 'sets' else 'part'
    numbers = _rebrickable_numbers(db, {r['item_id'] for r in rows if r['kind'] == wanted})
    colours = _rebrickable_colours(db, {r['color_id'] for r in rows if r['kind'] == wanted})
    stream = io.StringIO(newline='')
    from . import csv_safe
    writer = csv_safe.writer(stream)
    writer.writerow(['Set Number', 'Quantity'] if kind == 'sets' else ['Part', 'Color', 'Quantity'])
    for r in rows:
        label = labels.get((r['item_id'], r['color_id']))
        if label and label.source == items.CUSTOM:
            summary['omitted'].append(dict(id=r['id'], item_no=named(r), reason=CUSTOM_SET))
            continue
        if r['kind'] != wanted:
            summary['omitted'].append(dict(id=r['id'], item_no=named(r), reason='Outside selected export kind'))
            continue
        number, colour = numbers.get(r['item_id'], set()), colours.get(r['color_id'], set())
        if len(number) != 1 or kind == 'parts' and len(colour) != 1:
            summary['omitted'].append(dict(id=r['id'], item_no=named(r), reason='Missing or ambiguous Rebrickable mapping'))
            continue
        writer.writerow([next(iter(number)), r['quantity']] if kind == 'sets' else [next(iter(number)), next(iter(colour)), r['quantity']])
        summary['exported'] += 1
    return stream.getvalue()


def export(db, identifier='all', *, format='bricklink', kind='parts', include='all', condition=None):
    """`dict(content, summary, filename, mimetype)`: the live wishes of one list (or all active lists) as a BrickLink wanted list (XML) or a
    Rebrickable CSV of parts or sets. `summary` says how many rows were exported, which were left out and why, and which limits were dropped."""
    # New branches go into the helpers, not back into this body.
    if format not in ('bricklink', 'rebrickable') or kind not in ('sets', 'parts') or include not in ('all', 'sets', 'parts') or condition not in (None, 'new', 'used'):
        raise ValueError('Choose an export format and kind')
    if identifier != 'all':
        require(db, identifier)
    rows = [dict(r) for r in db.execute('''SELECT w.*,l.bricklink_id AS list_bricklink_id,i.name,i.born_key FROM wish w
        JOIN wishlist l ON l.id=w.wishlist_id JOIN item i ON i.id=w.item_id WHERE w.archived_at IS NULL AND l.archived_at IS NULL
        AND (?='all' OR w.wishlist_id=?) ORDER BY l.sort,l.id,w.kind,i.born_key,i.id,w.color_id,w.id''', (identifier, identifier))]
    if format == 'bricklink' and include != 'all':
        want = 'set' if include == 'sets' else 'part'
        rows = [r for r in rows if r['kind'] == want]
    wish_progress.annotate(db, rows)
    summary = dict(exported=0, omitted=[], notes=[])
    currency = configured_currency(db)
    labels = items.labels(db, {(r['item_id'], r['color_id']) for r in rows})

    def named(r):
        label = labels.get((r['item_id'], r['color_id']))
        return (label.number if label and label.number else None) or r['name']
    if format == 'bricklink':
        content = _bricklink_xml(db, rows, labels, currency, condition, summary, named)
    else:
        content = _rebrickable_csv(db, rows, labels, kind, summary, named)
    return dict(content=content, summary=summary, filename='wishlist.' + ('xml' if format == 'bricklink' else 'csv'),
                mimetype='application/xml' if format == 'bricklink' else 'text/csv')
