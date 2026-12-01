"""Brick Owl part, minifigure and minibuild lots into loose stock (#522 slice 7a): pull only, the collection only.

A stage of its own beside the set path, like `part_lists.py`: the set rows, plans and baselines are not touched. The collection's Part,
Minifigure and Minibuild lots are read from the same `collection/lots` reply as the sets (0 extra reads), grouped by Brick Owl item (new and
used lots of one part add up) and compared with the loose stock here, by item and colour. Only loose stock counts as "here": a figure that
comes with a set stays with the set. What Brick Owl has more of is ticked and lands in one lot, "Brick Owl collection", with no storage and no
condition; stock here is never lowered or removed.

Identity of a part lot, in order: a stored Brick Owl link (kind `P`, the colour-less boid); its `item_no` as an element id of the catalogue
(item and colour, 0 reads); its `design_id` as a part number here. The colour is the boid's suffix (a Brick Owl colour id) through
`catalog/color_list` (`bl_ids`) to a BrickLink colour here; one `color_list` read, only when a lot needs it. A number naming no part or
several parts is asked again every run: nothing is stored for a skip. A figure is a stored link (kind `M`) or one batched `bl_item_no`
lookup of each figure here, stored as a link. A minibuild is always "Cannot place". A lot that cannot be placed offers Skip, the items its
number may name and a typed number (slice 6's choice); a part lot with no known colour offers Skip only. One apply is one transaction with
one receipt; one Undo takes back the stock, the tag, the links and the lot it made. There is no send code.
"""
import json
from uuid import uuid4

from ...store4 import origins
from ...store4.connect import now as store_now
from ...store4.fetched import add_item_link
from .. import errors, stock
from .. import undo as undoing
from ..admin import audit, origin
from ..sources.base import SourceError
from ..transaction import transaction
from . import brickowl_run

FIELD = 'brickowl_lots_receipt'
LOT_NAME = 'Brick Owl collection'
PART, FIGURE = 'P', 'M'                          # the `provider_kind` of a part's and a figure's Brick Owl id in `item_link`
TYPES = {'Part': 'part', 'Minifigure': 'figure', 'Minibuild': 'build'}
NOTE_SKIP_ONLY = 'colour not known here'
PULLED_ONLY = 'Pulled only'


def _sync():
    from .. import sync                                   # the package imports this module
    return sync


def switch(db):
    """The "Everything else comes in as loose stock" switch of the link (frame 32): on by default."""
    return _sync()._setting(db, 'brickowl', 'link', {}).get('loose', True) is not False


def wanted(db, directions):
    """Whether a run reads the lots: the switch is on and the collection comes in (a pull)."""
    return switch(db) and directions.get('owned') in ('into', 'both')


def _text(value):
    return isinstance(value, (str, int)) and not isinstance(value, bool) and bool(str(value).strip())


def collect(reply):
    """`(groups, unreadable)` of a `collection/lots` reply: one group per Brick Owl item (`part:<boid>`, `figure:<boid>`, `build:<boid>`)."""
    groups, unreadable = {}, []
    for lot in brickowl_run._require_list(reply):
        if not isinstance(lot, dict) or lot.get('type') not in TYPES:
            continue
        qty = brickowl_run._parse_int(lot.get('qty'), minimum=1)
        if qty is None or not _text(lot.get('boid')) or not _text(lot.get('lot_id')):
            unreadable.append(str(lot.get('lot_id')))
            continue
        boid, kind = str(lot['boid']).strip(), TYPES[lot['type']]
        group = groups.setdefault(f'{kind}:{boid}', dict(key=f'{kind}:{boid}', kind=kind, boid=boid, remote=0, lot_ids=[], ids={}))
        group['remote'] += qty
        group['lot_ids'].append(str(lot['lot_id']).strip())
        for entry in lot.get('ids') if isinstance(lot.get('ids'), list) else ():
            if isinstance(entry, dict) and entry.get('type') in ('design_id', 'item_no') and _text(entry.get('id')):
                group['ids'].setdefault(entry['type'], str(entry['id']).strip())
    for group in groups.values():
        group['lot_ids'].sort(key=lambda v: (0, int(v)) if v.isdigit() else (1, v))
    return list(groups.values()), unreadable


def split(boid):
    """`(colour-less base boid, Brick Owl colour id or None)` of a part boid: `<number>-<colour id>` or a plain number."""
    base, dash, suffix = boid.rpartition('-')
    return (base, suffix) if dash and base and suffix.isdigit() else (boid, None)


def _linked(db, kind, boid):
    found = {}
    for row in db.execute("SELECT item_id, status FROM main.item_link WHERE provider='brickowl' AND provider_kind=? AND provider_key=? "
                          "AND status IN ('matched', 'manual')", (kind, boid)):
        found.setdefault(row['status'], set()).add(row['item_id'])
    rows = found.get('manual') or found.get('matched') or set()      # a placement by hand wins over an automatic match (slice 6)
    return next(iter(rows)) if len(rows) == 1 else None


def _element(db, element_id):
    from ...store4.connect import has_catalogue
    if not has_catalogue(db):
        return None
    row = db.execute('SELECT item_id, color_id FROM catalogue.element WHERE element_id=?', (element_id,)).fetchone()
    return (row['item_id'], row['color_id']) if row and row['item_id'] is not None else None


def _colour_for(db, colours, colour_id):
    """The Brick Work colour of a Brick Owl colour id, or None. `colours` is the `color_list` reply (None when it could not be read)."""
    from .. import add
    entry = (colours or {}).get(str(colour_id))
    for key in (entry or {}).get('bl_ids') or ():
        try:
            return add._bricklink_colour(db, key)
        except ValueError:
            continue
    return None


def _item_kind(db, item_id):
    sync = _sync()
    for store in sync._stores(db):
        row = db.execute(f'SELECT kind FROM {store}.item WHERE id=?', (item_id,)).fetchone()
        if row:
            return row[0]
    return None


def _colour_name(db, colour_id):
    sync = _sync()
    for store in sync._stores(db):
        row = db.execute(f'SELECT name FROM {store}.color WHERE id=?', (colour_id,)).fetchone()
        if row:
            return row[0]
    return None


def here(db, item_id, colour_id):
    """The loose stock here of an item (and colour): only stock counts, never what comes with a set."""
    row = db.execute('SELECT coalesce(sum(quantity), 0) FROM main.stock WHERE archived_at IS NULL AND item_id=? AND (? IS NULL OR color_id=?)',
                     (item_id, colour_id, colour_id)).fetchone()
    return row[0]


def _figure_numbers(db):
    """`{item id: BrickLink number}` of the loose figures here that have no Brick Owl link yet."""
    out = {}
    for row in db.execute("SELECT DISTINCT item_id FROM main.stock WHERE kind='minifigure' AND archived_at IS NULL AND quantity>0 AND item_id NOT IN "
                          "(SELECT item_id FROM main.item_link WHERE provider='brickowl' AND provider_kind=? AND status IN ('matched', 'manual'))", (FIGURE,)):
        item_id = row[0]
        item = db.execute('SELECT born_provider, born_key FROM main.item WHERE id=?', (item_id,)).fetchone()
        number = item['born_key'] if item and item['born_provider'] == 'bricklink' else None
        if number is None:
            link = db.execute("SELECT provider_key FROM main.item_link WHERE provider='bricklink' AND item_id=? AND status IN ('matched', 'manual') ORDER BY id",
                              (item_id,)).fetchone()
            number = link[0] if link else None
        if number:
            out[item_id] = str(number)
    return out


def _lookup_figures(db, client, state):
    """One batched `bl_item_no` lookup of each figure here, stored as a link on an unambiguous answer. Nothing is stored for an answer that
    names no boid or several, so those ask again next run. A stop (budget, a refused call) leaves the rest for the next run."""
    numbers = _figure_numbers(db)
    by_number = {}
    for item_id, number in numbers.items():
        by_number.setdefault(number, []).append(item_id)
    asked = sorted(by_number)
    for start in range(0, len(asked), 50):
        chunk = asked[start:start + 50]
        try:
            reply, _ = client.batch_id_lookup(chunk, 'Minifigure', 'bl_item_no')
        except SourceError:
            state['stopped'] = True
            return
        state['reads'] += len(chunk)
        for number, boids in reply.items():
            boid = brickowl_run._only_boid({'boids': boids})
            if boid is None or len(by_number[number]) != 1:
                continue
            with transaction(db):
                add_item_link(db, by_number[number][0], provider='brickowl', provider_kind=FIGURE, provider_key=boid, status='matched',
                              method='id_lookup', origin='api', evidence={'bl_item_no': number})


def _options(db, group, found, colour_ok):
    """The choices of a lot that cannot be placed: Skip first and the default; the items its number may name; a typed number. A part lot with
    no known colour has Skip only."""
    if group['kind'] == 'part' and not colour_ok:
        return [dict(id='skip', label='Skip', note='')]
    out = [dict(id='skip', label='Skip', note='')]
    for entry in found:
        out.append(dict(id=f"place:{entry['item_id']}", label=f"Place as {entry['number']} · {entry['name']}", note=''))
    out.append(dict(id='typed', label='Set number here', note=''))
    return out


def plan(db, *, client=None, http=None):
    """The preview of a lots pull, or None when the collection has nothing to bring in. Writes nothing to the collection. `client` is the Brick Owl client of the run's own read: its collection
    reply is reused, so the lots cost no further read."""
    sync = _sync()
    if client is None:
        client = sync.adapters.adapter(db, 'brickowl', http)
    reply = getattr(client, 'collection_reply', None)
    if reply is None:
        reply = client.collection_lots()
    groups, unreadable = collect(reply)
    state = dict(reads=0, stopped=False)
    if any(g['kind'] == 'figure' and _linked(db, FIGURE, g['boid']) is None for g in groups):
        _lookup_figures(db, client, state)
    colours = None
    colours_read = False
    rows, unmatched = [], []
    names_for = set()
    for group in groups:
        base, bo_colour = split(group['boid'])
        item_id, colour_id, reason, found = None, None, None, []
        if group['kind'] == 'part':
            item_id = _linked(db, PART, base)
            element = _element(db, group['ids']['item_no']) if group['ids'].get('item_no') else None
            if item_id is None and element:
                item_id, colour_id = element
            if item_id is None and group['ids'].get('design_id'):
                number = group['ids']['design_id']
                item_id = sync.translate(db, [number], kinds=('part',)).get(number)
                if item_id is None:
                    found = [c for c in sync._candidates(db, [number]).get(number, []) if c['kind'] == 'part']
                    reason = 'the number names several parts' if len(found) > 1 else 'no matching part here'
            elif item_id is None:
                reason = 'no part number'
            if colour_id is None and bo_colour is not None:
                if not colours_read:
                    colours_read = True
                    try:
                        colours = client.color_list()
                        state['reads'] += 1
                    except SourceError:
                        colours = None
                colour_id = _colour_for(db, colours, bo_colour)
        elif group['kind'] == 'figure':
            item_id = _linked(db, FIGURE, group['boid'])
            if item_id is None:
                reason = 'no matching figure here'
        else:
            reason = 'Brick Owl minibuilds have no place here'
        if item_id is not None:
            names_for.add(item_id)
        group.update(item_id=item_id, color_id=colour_id, reason=reason, found=found)
        group['bo_colour'] = bo_colour
    names = sync._names(db, list(names_for)) if names_for else {}
    for group in groups:
        item_id, colour_id = group['item_id'], group['color_id']
        part_unknown = group['kind'] == 'part' and colour_id is None
        if item_id is not None and not part_unknown and group['kind'] != 'build':
            h = here(db, item_id, colour_id)
            r = group['remote']
            if r == h:
                continue
            number, name = names.get(item_id, (None, None))
            rows.append(dict(key=group['key'], kind=group['kind'], boid=group['boid'], lot_ids=group['lot_ids'], item_id=item_id, color_id=colour_id,
                             color_name=_colour_name(db, colour_id) if colour_id is not None else None, number=number, name=name, remote=r, here=h,
                             state='add' if r > h else 'differs', count=max(0, r - h), tickable=r > h, options=[], default=None, reason=None))
            continue
        reason = group['reason'] if item_id is None else None
        if part_unknown:
            reason = NOTE_SKIP_ONLY
        number, name = (names.get(item_id) or (None, None)) if item_id is not None else (None, None)
        found = group['found'] if group['kind'] != 'build' else []
        unmatched.append(dict(key=group['key'], kind=group['kind'], boid=group['boid'], lot_ids=group['lot_ids'], item_id=item_id, color_id=colour_id,
                              number=number, name=name, remote=group['remote'], here=0, reason=reason, state='unmatched',
                              options=_options(db, group, found if item_id is None else [], colour_id is not None), default='skip'))
    unmatched = [] if sync.unmatched_choice(db, 'brickowl') == 'skip' else unmatched
    wishlist = int(getattr(client, 'wishlist_loose', 0) or 0)      # read, never pulled: one info line, nothing written
    if not rows and not unmatched and not unreadable and not wishlist:
        return None      # nothing to show: the run has no lots stage, as before
    value = dict(id=uuid4().hex, created_at=sync.now().isoformat(), direction='parts', source='brickowl', lists=[], rows=rows, unmatched=unmatched,
                 unreadable=unreadable, wishlist_lots=wishlist, reads=state['reads'], stopped=state['stopped'],
                 summary=dict(add=sum(1 for r in rows if r['state'] == 'add'), differs=sum(1 for r in rows if r['state'] == 'differs'), only_here=0,
                              unmatched=len(unmatched)))
    return sync._save_plan(db, value)


def settle(db, value, form, refused=None):
    """`{row key: 'place:<item id>'}` for each unmatched lot the person placed: the chosen item or the typed number (`lotpick:<key>`,
    `lottyped:<key>`). A typed number that names no item, several, or an item that does not fit the lot refuses only that row. A skip, or a
    key not in the plan, is dropped."""
    sync = _sync()
    out = {}
    for entry in value.get('unmatched') or ():
        key = entry['key']
        choice = form.get('lotpick:' + key) or 'skip'
        if choice == 'skip' or choice not in {o['id'] for o in entry['options']}:
            continue
        item_id = None
        if choice == 'typed':
            number = str(form.get('lottyped:' + key) or '').strip()
            found = sync._candidates(db, [number]).get(number) or [] if number else []
            if number and not found and '-' not in number and entry['kind'] != 'part':      # slice 6: a number without its version means version 1
                found = sync._candidates(db, [number + '-1']).get(number + '-1') or []
            if not number:
                problem = 'Type a number'
            elif len(found) != 1:
                problem = f'Number {number} names no item here' if not found else f'Number {number} names several items here'
            else:
                item_id, problem = found[0]['item_id'], None
        else:
            item_id, problem = int(choice[6:]), None
        if problem is None:
            item_id, problem = sync.placement_target(db, item_id)
        if problem is None and entry['kind'] != 'part':      # slice 6's rule: no part (a lot gives no colour), nothing placed elsewhere
            problem = sync.placement_problem(db, dict(entry, boid=None), item_id)
            problem = problem or _placed_elsewhere(db, entry, item_id)
        if problem is None:
            kind = _item_kind(db, item_id)
            ok = kind == 'part' if entry['kind'] == 'part' else kind == 'minifigure' if entry['kind'] == 'figure' else kind not in ('set', 'part')
            if not ok or (entry['kind'] == 'part' and entry.get('color_id') is None):
                problem = 'This item does not fit the lot'
        if problem:
            if refused is None:
                raise errors.ValidationFailed(problem)
            refused.append((key, problem))
            continue
        out[key] = f'place:{item_id}'
    return out


def _placed_elsewhere(db, entry, item_id):
    """Slice 6's rule for a lot: one Brick Owl item has one manual placement; a second one on another item would silently move the first."""
    sync = _sync()
    kind = PART if entry['kind'] == 'part' else FIGURE
    key = split(entry['boid'])[0] if kind == PART else entry['boid']
    other = {sync.items._merged_target(db, r[0]) for r in db.execute("SELECT item_id FROM main.item_link WHERE provider='brickowl' AND provider_kind=? "
                                                                      "AND provider_key=? AND status='manual'", (kind, key))} - {item_id}
    return 'Brick Owl item already placed on another item' if other else None


def apply(db, plan_id, ticked=None, *, placements=None, via=None, actor=None):
    """Add the ticked rows' difference, and the placed lots' count, to loose stock in one transaction with one receipt (`sync:<plan>` /
    `brickowl_lots_receipt`). Never lowers or removes stock here."""
    from .. import plans
    sync = _sync()
    value = sync.load_plan(db, plan_id, 'parts')
    if value.get('source') != 'brickowl':
        raise errors.ValidationFailed('This is not a Brick Owl lots plan')
    done = plans.applied(db, 'sync', plan_id)
    if done:
        return dict(event_id=done['event_id'], already_applied=True, counts=done['counts'])
    rows = sync._ticked(value, ticked)
    by_key = {e['key']: e for e in value.get('unmatched') or ()}
    placements = placements or {}
    if not isinstance(placements, dict) or set(placements) - set(by_key):
        raise errors.ValidationFailed('Unknown Brick Owl lots')
    if via is None:
        via, actor = origin()
    stamp = store_now()
    late = []
    receipt = dict(plan=plan_id, stock=[], stock_flags=[], lots_made=[], flag=None, flag_created=None, synced=[], links=[])
    with transaction(db), origins.adding('brickowl'):
        done = plans.applied(db, 'sync', plan_id)
        if done:
            return dict(event_id=done['event_id'], already_applied=True, counts=done['counts'])
        work = [(r['item_id'], r['color_id'], r['count'], len(r['lot_ids'])) for r in rows]
        for key, choice in placements.items():
            entry = by_key[key]
            item_id, problem = sync.placement_target(db, int(str(choice).removeprefix('place:')))
            if problem:      # retired or gone since the plan: this lot is skipped, the others go on (slice 6's late refusal)
                late.append(dict(key=key, lot=sync._lot_label(entry), reason=f'{problem} for {sync._lot_label(entry)}'))
                continue
            base, _ = split(entry['boid'])
            receipt['links'].append(_place_link(db, entry, item_id, base, stamp))
            count = entry['remote'] - here(db, item_id, entry['color_id'])
            if count > 0:
                work.append((item_id, entry['color_id'], count, len(entry['lot_ids'])))
        lot_id = None
        flag = receipt['flag'] = sync._flag(db, 'brickowl', receipt) if work else None
        if work:
            existing = db.execute('SELECT id FROM main.lot WHERE name=? AND archived_at IS NULL ORDER BY created_at LIMIT 1', (LOT_NAME,)).fetchone()
            if existing:
                lot_id = existing[0]
            else:
                lot_id = uuid4().hex
                db.execute('INSERT INTO main.lot(id, name, note, created_at, updated_at) VALUES(?, ?, ?, ?, ?)', (lot_id, LOT_NAME, 'From Brick Owl', stamp, stamp))
                audit(db, 'lot:' + lot_id, 'created', None, dict(db.execute('SELECT * FROM main.lot WHERE id=?', (lot_id,)).fetchone()), via=via, actor=actor)
                receipt['lots_made'].append(lot_id)
        lots = 0
        for item_id, colour_id, count, lot_count in work:
            change = stock.add_loose(db, item_id=item_id, color_id=colour_id, quantity=count, condition=None, lot_id=lot_id, via=via, actor=actor)
            receipt['stock'].append(change)
            lots += lot_count
            if not db.execute('SELECT 1 FROM main.stock_flag WHERE stock_id=? AND flag_id=?', (change['id'], flag)).fetchone():
                db.execute('INSERT INTO main.stock_flag(stock_id, flag_id) VALUES(?, ?)', (change['id'], flag))
                receipt['stock_flags'].append([change['id'], flag])
            receipt['synced'].append(origins.touch(db, 'stock', change['id'], 'brickowl', at=stamp))
        counts = dict(rows=len(work), pieces=sum(w[2] for w in work), lots=lots, placed=len(placements) - len(late), late=late, lots_made=len(receipt['lots_made']))
        receipt['counts'] = counts
        audit(db, 'sync:' + plan_id, FIELD, None, receipt, via=via, actor=actor)
        event = db.execute('SELECT last_insert_rowid()').fetchone()[0]
        plans.mark(db, 'sync', plan_id, dict(event_id=event, counts=counts, at=stamp), source='brickowl', created_at=value['created_at'])
    value['applied'] = dict(event_id=event, counts=counts, at=stamp)
    sync._store_plan(db, value)
    return dict(event_id=event, already_applied=False, counts=counts)


def _place_link(db, entry, item_id, base, stamp):
    """Write the manual Brick Owl link of a placed lot (the part's colour-less boid, a figure's boid) and return its receipt entry."""
    kind = PART if entry['kind'] == 'part' else FIGURE
    key = base if kind == PART else entry['boid']
    evidence = json.dumps({'lot_boid': entry['boid']}, sort_keys=True)
    existing = db.execute("SELECT id, status, method, origin, evidence_json FROM main.item_link WHERE provider='brickowl' AND provider_kind=? "
                          'AND provider_key=? AND item_id=? AND color_id IS NULL', (kind, key, item_id)).fetchone()
    if existing is None:
        link_id = db.execute("INSERT INTO main.item_link(item_id, color_id, provider, provider_kind, provider_key, status, method, origin, evidence_json, decided_at) "
                             "VALUES(?, NULL, 'brickowl', ?, ?, 'manual', 'user', 'user', ?, ?)", (item_id, kind, key, evidence, stamp)).lastrowid
        return dict(link_id=link_id, previous=None, created=True)
    if existing['status'] != 'manual':
        previous = dict(status=existing['status'], method=existing['method'], origin=existing['origin'], evidence_json=existing['evidence_json'])
        db.execute("UPDATE main.item_link SET status='manual', method='user', origin='user', evidence_json=?, decided_at=? WHERE id=?", (evidence, stamp, existing['id']))
        return dict(link_id=existing['id'], previous=previous, created=False)
    return dict(link_id=existing['id'], previous=None, created=False)


def _undo(db, event, via, actor):
    """Reverse one lots pull exactly: the stock it added, its tag links, the links it wrote, the lot it made (when empty) and Last synced from."""
    r = json.loads(event['new_value'])
    for entry in reversed(r['synced']):
        origins.untouch(db, entry)
    for change in reversed(r['stock']):
        try:
            stock.undo_added(db, change, via=via, actor=actor)
        except ValueError:
            raise ValueError('Something from this sync has changed since · undo the later change first') from None
        if [change['id'], r['flag']] in r['stock_flags']:
            db.execute('DELETE FROM main.stock_flag WHERE stock_id=? AND flag_id=?', (change['id'], r['flag']))
    for link in reversed(r.get('links') or ()):
        if link['created']:
            db.execute('DELETE FROM main.item_link WHERE id=?', (link['link_id'],))
        elif link['previous']:
            p = link['previous']
            db.execute('UPDATE main.item_link SET status=?, method=?, origin=?, evidence_json=? WHERE id=?',
                       (p['status'], p['method'], p['origin'], p['evidence_json'], link['link_id']))
    stamp = store_now()
    for lot_id in r['lots_made']:
        if db.execute('SELECT 1 FROM main.lot WHERE id=? AND archived_at IS NULL', (lot_id,)).fetchone() and \
                not db.execute('SELECT 1 FROM main.stock WHERE lot_id=? AND archived_at IS NULL', (lot_id,)).fetchone():
            db.execute('UPDATE main.lot SET archived_at=?, updated_at=? WHERE id=? AND archived_at IS NULL', (stamp, stamp, lot_id))
            audit(db, 'lot:' + lot_id, 'archived_at', None, stamp, via=via, actor=actor)
    if r.get('flag_created') and not any(db.execute(f'SELECT 1 FROM main.{t} WHERE flag_id=? LIMIT 1', (r['flag'],)).fetchone()
                                         for t in ('copy_flag', 'stock_flag', 'wish_flag')):
        db.execute('DELETE FROM main.flag WHERE id=?', (r['flag_created'],))
    audit(db, 'sync:' + r['plan'], 'undo', None, {'undoes': event['id']}, via=via, actor=actor)
    undo_id = db.execute('SELECT last_insert_rowid()').fetchone()[0]
    db.execute('INSERT INTO main.event_undo(event_id, undo_event_id) VALUES(?, ?)', (event['id'], undo_id))
    return {'event_id': undo_id}


undoing.register('sync', FIELD, _undo)
