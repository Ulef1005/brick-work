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
import sqlite3
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from ...store4 import origins
from ...store4.connect import now as store_now
from ...store4.fetched import add_item_link, store_source_record
from .. import errors, items, stock
from .. import undo as undoing
from ..admin import audit, origin
from ..sources.base import KeyRejected, SourceError, WaitingForBudget
from ..transaction import transaction
from . import brickowl_run, loose_stock

FIELD = 'brickowl_lots_receipt'
LOT_NAME = 'Brick Owl collection'
PART, FIGURE = 'P', 'M'                          # the `provider_kind` of a part's and a figure's Brick Owl id in `item_link`
TYPES = {'Part': 'part', 'Minifigure': 'figure', 'Minibuild': 'build'}
NOTE_SKIP_ONLY = 'colour not known here'
NOTE_COLOURS_UNREAD = 'the colour list could not be read'
NOTE_UNREADABLE = 'no number, quantity or lot number'
PULLED_ONLY = 'Pulled only'
LOOKUP_CAP = 100                                 # figure numbers asked per run: the rest wait for the next run (one budget charge each)
MISS_KIND = 'figure_miss'                         # source_record kind: a figure number Brick Owl did not answer with one boid
MISS_DAYS = 30                                    # such a number is not asked again for this long


def _sync():
    from .. import sync                                   # the package imports this module
    return sync


def switch(db):
    """The "Everything else comes in as loose stock" switch of the link (frame 32): on by default."""
    return _sync()._setting(db, 'brickowl', 'link', {}).get('loose', True) is not False


def wanted(db, directions):
    """Whether a run reads the lots: the switch is on and the collection comes in (a pull)."""
    return switch(db) and directions.get('owned') in ('into', 'both')


def _today():
    return _sync().now().toordinal()


def _digits(text):
    """An ASCII digit string (the set path's pattern): `isdigit` also takes superscripts, which `int` refuses."""
    return brickowl_run._INT_PATTERN.fullmatch(text) is not None


def _lot_order(value):
    return (0, int(value)) if _digits(value) else (1, value)


def _text(value):
    return isinstance(value, (str, int)) and not isinstance(value, bool) and bool(str(value).strip())


def collect(reply):
    """`(groups, unreadable)` of a `collection/lots` reply: one group per Brick Owl item (`part:<boid>`, `figure:<boid>`, `build:<boid>`)."""
    groups, unreadable = {}, []
    for lot in brickowl_run._require_list(reply):
        if not isinstance(lot, dict) or not isinstance(lot.get('type'), str) or lot['type'] not in TYPES:
            continue
        qty = brickowl_run._parse_int(lot.get('qty'), minimum=1)
        if qty is None or not _text(lot.get('boid')) or not _text(lot.get('lot_id')):
            unreadable.append(str(lot['lot_id']).strip() if _text(lot.get('lot_id')) else f'none:{len(unreadable) + 1}')
            continue
        boid, kind = str(lot['boid']).strip(), TYPES[lot['type']]
        group = groups.setdefault(f'{kind}:{boid}', dict(key=f'{kind}:{boid}', kind=kind, boid=boid, remote=0, lot_ids=[], ids={}))
        group['remote'] += qty
        group['lot_ids'].append(str(lot['lot_id']).strip())
        for entry in lot.get('ids') if isinstance(lot.get('ids'), list) else ():
            if isinstance(entry, dict) and entry.get('type') in ('design_id', 'item_no') and _text(entry.get('id')):
                group['ids'].setdefault(entry['type'], str(entry['id']).strip())
    for group in groups.values():
        group['lot_ids'].sort(key=_lot_order)
    return list(groups.values()), unreadable


def split(boid):
    """`(colour-less base boid, Brick Owl colour id or None)` of a part boid: `<number>-<colour id>` or a plain number."""
    base, dash, suffix = boid.rpartition('-')
    return (base, suffix) if dash and base and _digits(suffix) else (boid, None)


def _linked(db, kind, boid):
    found = {}
    for row in db.execute("SELECT item_id, status FROM main.item_link WHERE provider='brickowl' AND provider_kind=? AND provider_key=? "
                          "AND status IN ('matched', 'manual')", (kind, boid)):
        found.setdefault(row['status'], set()).add(row['item_id'])
    rows = found.get('manual') or found.get('matched') or set()      # a placement by hand wins over an automatic match (slice 6)
    return items._merged_target(db, next(iter(rows))) if len(rows) == 1 else None      # an item merged after the link was stored


def _element(db, element_id):
    from ...store4.connect import has_catalogue
    if not has_catalogue(db):
        return None
    try:
        row = db.execute('SELECT item_id, color_id FROM catalogue.element WHERE element_id=? AND item_id IN (SELECT id FROM catalogue.item WHERE retired_at IS NULL)', (element_id,)).fetchone()
    except sqlite3.Error:                      # a catalogue without the table or columns: no match, never a failed start
        return None
    return (row['item_id'], row['color_id']) if row and row['item_id'] is not None else None


def _colour_for(db, colours, colour_id):
    """The Brick Work colour of a Brick Owl colour id, or None. `colours` is the `color_list` reply (None when it could not be read)."""
    from .. import add
    from ...store4.errors import Store4Error
    entry = colours.get(str(colour_id)) if isinstance(colours, dict) else None
    keys = entry.get('bl_ids') if isinstance(entry, dict) else None
    for key in keys if isinstance(keys, list) else ():
        try:
            return add._bricklink_colour(db, key)
        except (ValueError, TypeError, errors.BrickWorkError, Store4Error):      # an unknown colour never stops the plan: the lot waits
            continue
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
        if number is not None and str(number).strip():
            out[item_id] = str(number).strip()
    return out


def _missed(db):
    """The figure numbers Brick Owl did not answer with one boid within the last MISS_DAYS days (kept as `source_record` rows, no schema change)."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=MISS_DAYS)).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'
    return {r[0] for r in db.execute("SELECT key FROM main.source_record WHERE source='brickowl' AND kind=? AND fetched_at>=?", (MISS_KIND, cutoff))}


def _miss(db, number):
    """Remember that Brick Owl had no single boid for this number, from now."""
    with transaction(db):
        db.execute("DELETE FROM main.source_record WHERE source='brickowl' AND kind=? AND key=?", (MISS_KIND, number))
        store_source_record(db, source='brickowl', kind=MISS_KIND, key=number, payload='{}', status='missed')


def _lookup_figures(db, client, sync, state):
    """One batched `bl_item_no` lookup of each figure here, stored as a link on an unambiguous answer. A 200 answer with no single boid is stored as
    a miss for MISS_DAYS days; a 429, another non-200 inner reply, a failed call, a budget stop or a refused key sets `stopped` and leaves those numbers for the next run: the lookup never stops the set sync."""
    numbers = _figure_numbers(db)
    missed = _missed(db)
    by_number = {}
    for item_id, number in numbers.items():
        if number in missed:      # Brick Owl had no single boid for it lately: not asked again before MISS_DAYS are over
            continue
        by_number.setdefault(number, []).append(item_id)
    asked = sorted(by_number)
    if len(asked) > LOOKUP_CAP:      # a run asks about this many figures at most: each is one budget charge, and the rest are asked next run
        state['stopped'] = True
        offset = (_today() * LOOKUP_CAP) % len(asked)      # the window moves each day: a number nobody answers is not asked first for ever
        asked = (asked[offset:] + asked[:offset])[:LOOKUP_CAP]
    for start in range(0, len(asked), 50):
        chunk = asked[start:start + 50]
        try:
            reply, throttled = client.batch_id_lookup(chunk, 'Minifigure', 'bl_item_no')
        except (SourceError, ValueError):      # includes a budget stop and a refused key: the lookup is optional, the sets are read already
            state['stopped'] = True
            return
        state['reads'] += len(chunk)
        if throttled:
            state['stopped'] = True      # said on the preview: those numbers are asked again next run
        for number in chunk:
            if number in reply:      # answered 200 without a single boid: remembered, so it is not paid for again
                if brickowl_run._only_boid({'boids': reply[number]}) is None:
                    _miss(db, number)
            else:                    # 429 or another non-200 answer: left for the next run and shown on the preview
                state['stopped'] = True
        for number, boids in reply.items():
            boid = brickowl_run._only_boid({'boids': boids})
            if boid is None or len(by_number.get(number, ())) != 1:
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


def _read_colours(client, state):
    """Single place, use it rather than writing a copy: the lazy `color_list` read, its dict or None; a read that returned counts, a budget stop or a refused key sets `colours_stop`."""
    try:
        colours = client.color_list()
        state['reads'] += 1
    except (WaitingForBudget, KeyRejected) as exc:      # optional: the sets are read already; the preview names the cause
        colours = None
        state['colours_stop'] = dict(kind='budget' if isinstance(exc, WaitingForBudget) else 'key', retry_at=getattr(exc, 'retry_at', None))
    except SourceError:
        colours = None      # said as the row's reason, never as an unknown colour
    return colours if isinstance(colours, dict) else None


def _merge(groups):
    """Single place, use it rather than writing a copy: one row per item and colour, two Brick Owl boids of one part add up, as the stock here is counted by item and colour."""
    merged = {}
    for group in groups:
        if group['item_id'] is not None and group['kind'] != 'build' and not (group['kind'] == 'part' and group['color_id'] is None):
            into = merged.setdefault((group['item_id'], group['color_id']), dict(group, lot_ids=[], remote=0))
            into['remote'] += group['remote']
            into['lot_ids'] += group['lot_ids']
            into['key'] = min(into['key'], group['key'])
            into['boid'] = group['boid'] if into['key'] == group['key'] else into['boid']
    for into in merged.values():
        into['lot_ids'].sort(key=_lot_order)
    return merged


def _unreadable_rows(unreadable):
    """Single place, use it rather than writing a copy: the Skip-only rows of the lots that could not be read (slice 6)."""
    return [dict(key=f'lot:unreadable:{lot_id}', kind='lot', boid=None, lot_ids=[] if lot_id.startswith('none:') else [lot_id], item_id=None,
                 color_id=None, number=None, name=None, remote=0, here=0, reason=NOTE_UNREADABLE, state='unmatched', unreadable=True,
                 options=[dict(id='skip', label='Skip', note='')], default='skip') for lot_id in unreadable]


def _identify_part(db, sync, group, base):
    """Single place, use it rather than writing a copy: `(item id, colour id, reason, found)` of a part lot by its stored link, its element id and its design number."""
    item_id, colour_id, reason, found = _linked(db, PART, base), None, None, []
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
    return item_id, colour_id, reason, found


def plan(db, *, client=None, http=None, wishlist_in=True):
    """The preview of a lots pull, or None when the collection has nothing to bring in. Writes nothing to the collection. `client` is the Brick Owl client of the run's own read: its collection
    reply is reused, so the lots cost no further read. New branches go into its helpers, not back into the body."""
    sync = _sync()
    if client is None:
        client = sync.adapters.adapter(db, 'brickowl', http)
    reply = getattr(client, 'collection_reply', None)
    if reply is None:
        reply = client.collection_lots()
    groups, unreadable = collect(reply)
    state = dict(reads=0, stopped=False, colours_stop=None)
    if any(g['kind'] == 'figure' and _linked(db, FIGURE, g['boid']) is None for g in groups):
        _lookup_figures(db, client, sync, state)
    colours = None
    colours_read = False
    rows, unmatched = [], []
    names_for = set()
    for group in groups:
        base, bo_colour = split(group['boid'])
        item_id, colour_id, reason, found = None, None, None, []
        if group['kind'] == 'part':
            item_id, colour_id, reason, found = _identify_part(db, sync, group, base)
            if colour_id is None and bo_colour is not None:
                if not colours_read:
                    colours_read = True
                    colours = _read_colours(client, state)
                colour_id = _colour_for(db, colours, bo_colour)
                group['colours_unread'] = colours is None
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
    merged = _merge(groups)
    for group in groups:
        item_id, colour_id = group['item_id'], group['color_id']
        part_unknown = group['kind'] == 'part' and colour_id is None
        if item_id is not None and not part_unknown and group['kind'] != 'build':
            into = merged.get((item_id, colour_id))
            if into is None or into.get('done'):
                continue
            into['done'] = True
            h = here(db, item_id, colour_id)
            r = into['remote']
            if r == h:
                continue
            number, name = names.get(item_id, (None, None))
            rows.append(dict(key=into['key'], kind=group['kind'], boid=into['boid'], lot_ids=into['lot_ids'], item_id=item_id, color_id=colour_id,
                             color_name=_colour_name(db, colour_id) if colour_id is not None else None, number=number, name=name, remote=r, here=h,
                             state='add' if r > h else 'differs', count=max(0, r - h), tickable=r > h, options=[], default=None, reason=None))
            continue
        reason = group['reason'] if item_id is None else None
        if part_unknown:
            reason = NOTE_COLOURS_UNREAD if group.get('colours_unread') else NOTE_SKIP_ONLY
        number, name = (names.get(item_id) or (None, None)) if item_id is not None else (None, None)
        found = group['found'] if group['kind'] != 'build' else []
        unmatched.append(dict(key=group['key'], kind=group['kind'], boid=group['boid'], lot_ids=group['lot_ids'], item_id=item_id, color_id=colour_id,
                              number=number, name=name, remote=group['remote'], here=0, reason=reason, state='unmatched',
                              options=_options(db, group, found if item_id is None else [], colour_id is not None), default='skip'))
    unmatched += _unreadable_rows(unreadable)
    unmatched = [] if sync.unmatched_choice(db, 'brickowl') == 'skip' else unmatched
    wishlist = int(getattr(client, 'wishlist_loose', 0) or 0) if wishlist_in else 0      # read, never pulled: one info line, nothing written; only when the wishlist direction pulls
    if not rows and not unmatched and not wishlist:      # an unreadable lot is an unmatched row
        return None      # nothing to show: the run has no lots stage, as before
    value = dict(id=uuid4().hex, created_at=sync.now().isoformat(), direction='parts', source='brickowl', lists=[], rows=rows, unmatched=unmatched,
                 unreadable=unreadable, wishlist_lots=wishlist, reads=state['reads'], stopped=state['stopped'], colours_stop=state['colours_stop'],
                 summary=dict(add=sum(1 for r in rows if r['state'] == 'add'), differs=sum(1 for r in rows if r['state'] == 'differs'), only_here=0,
                              unmatched=len(unmatched)))
    return sync._save_plan(db, value)


def _typed(db, sync, entry, number):
    """Single place, use it rather than writing a copy: `(item id, problem)` of a typed number: empty, none, several, or one item (a lot that is not a part retries with version 1)."""
    found = sync._candidates(db, [number]).get(number) or [] if number else []
    if number and not found and '-' not in number and entry['kind'] != 'part':      # slice 6: a number without its version means version 1
        found = sync._candidates(db, [number + '-1']).get(number + '-1') or []
    if not number:
        return None, 'Type a number'
    if len(found) != 1:
        return None, f'Number {number} names no item here' if not found else f'Number {number} names several items here'
    return found[0]['item_id'], None


def _fits(db, entry, item_id):
    """Single place, use it rather than writing a copy: the sentence when the item does not fit the lot's kind, else None."""
    kind = _sync()._item_kind(db, item_id)
    ok = kind == 'part' if entry['kind'] == 'part' else kind == 'minifigure' if entry['kind'] == 'figure' else kind not in ('set', 'part')
    return 'This item does not fit the lot' if not ok or (entry['kind'] == 'part' and entry.get('color_id') is None) else None


def settle(db, value, form, refused=None):
    """`{row key: 'place:<item id>'}` for each unmatched lot the person placed: the chosen item or the typed number (`lotpick:<key>`,
    `lottyped:<key>`). A typed number that names no item, several, or an item that does not fit the lot refuses only that row. A skip, or a
    key not in the plan, is dropped. New branches go into its helpers, not back into the body."""
    sync = _sync()
    out, taken = {}, {}
    for entry in value.get('unmatched') or ():
        key = entry['key']
        choice = form.get('lotpick:' + key) or 'skip'
        if choice == 'skip' or choice not in {o['id'] for o in entry['options']}:
            continue
        if choice == 'typed':
            item_id, problem = _typed(db, sync, entry, str(form.get('lottyped:' + key) or '').strip())
        else:
            item_id, problem = int(choice[6:]), None
        if problem is None:
            item_id, problem = sync.placement_target(db, item_id)
        if problem is None and entry['kind'] != 'part':      # slice 6's rule: no part item for a figure or build (a lot gives no colour)
            problem = sync.placement_problem(db, dict(entry, boid=None), item_id)
        if problem is None:      # one Brick Owl item (a part by its colour-less boid) has one placement, in the plan and already stored
            problem = _placed_elsewhere(db, entry, item_id) or _same_run(entry, item_id, taken)
        if problem is None:
            problem = _fits(db, entry, item_id)
        if problem:
            if refused is None:
                raise errors.ValidationFailed(problem)
            refused.append((key, problem))
            continue
        out[key] = f'place:{item_id}'
        link = _link_key(entry)
        if link:
            taken[link] = item_id
    return out


def _link_key(entry):
    """`(provider kind, key)` of the Brick Owl item a placed lot names: a part's colour-less boid, a figure's boid; a minibuild none."""
    if entry['kind'] == 'part':
        return PART, split(entry['boid'])[0]
    return (FIGURE, entry['boid']) if entry['kind'] == 'figure' else None


def _same_run(entry, item_id, taken):
    link = _link_key(entry)
    return 'Brick Owl item already placed on another item' if link and taken.get(link, item_id) != item_id else None


def _placed_elsewhere(db, entry, item_id, named=False):
    """Slice 6's rule for a lot: one Brick Owl item has one manual placement; a second one on another item would silently move the first.
    With `named`, the sentence names the other item by its own number, as slice 6's late refusal does."""
    sync = _sync()
    link = _link_key(entry)
    if link is None:
        return None
    kind, key = link
    other = sorted({sync.items._merged_target(db, r[0]) for r in db.execute("SELECT item_id FROM main.item_link WHERE provider='brickowl' AND provider_kind=? "
                                                                             "AND provider_key=? AND status='manual'", (kind, key))} - {item_id})
    if not other:
        return None
    number = sync._names(db, other[:1]).get(other[0], (None, None))[0] if named else None
    return f'Brick Owl item already placed on {number or "another item"}'


def _check_placements(by_key, placements):
    """Single place, use it rather than writing a copy: refuse unknown lots and two placements of one Brick Owl item on different items, which would silently move the first."""
    if not isinstance(placements, dict) or set(placements) - set(by_key):
        raise errors.ValidationFailed('Unknown Brick Owl lots')
    named = {}
    for key, choice in placements.items():
        link, target = _link_key(by_key[key]), str(choice)
        if link and named.setdefault(link, target) != target:
            raise errors.ValidationFailed('Brick Owl item already placed on another item')


def _place_one(db, sync, entry, key, choice, stamp, shared):
    """Single place, use it rather than writing a copy: one placement inside the transaction. Its late refusals go to `shared['late']`, its link to the receipt, its item and count to `shared['tried']` and `shared['wanted']`."""
    item_id, problem = sync.placement_target(db, int(str(choice).removeprefix('place:')))
    if problem:      # retired or gone since the plan: this lot is skipped, the others go on (slice 6's late refusal)
        shared['late'].append(dict(key=key, lot=sync._lot_label(entry), reason=f'{problem} for {sync._lot_label(entry)}'))
        return
    problem = _placed_elsewhere(db, entry, item_id, named=True)      # another run or person may have placed this Brick Owl item since the queue
    if problem:
        shared['late'].append(dict(key=key, lot=sync._lot_label(entry), reason=f"Lot {(entry.get('lot_ids') or [key])[0]} not placed: {problem}"))
        return
    problem = _fits(db, entry, item_id)      # the item's kind may have changed since settle checked it (#1232)
    if problem:
        shared['late'].append(dict(key=key, lot=sync._lot_label(entry), reason=f'{problem} for {sync._lot_label(entry)}'))
        return
    items.ensure(db, item_id)
    if _link_key(entry):      # a minibuild is always "Cannot place": no link is written for it, so it is asked again
        written = _place_link(db, entry, item_id, split(entry['boid'])[0], stamp)
        shared['receipt']['links'].append(written)
        if written['created'] or written['previous']:
            shared['effective'].add(key)
    shared['tried'][key] = (item_id, entry['color_id'])
    piece = shared['wanted'].setdefault((item_id, entry['color_id']), [0, 0])
    piece[0] += entry['remote']
    piece[1] += len(entry['lot_ids'])


def _collection_lot(db, receipt, stamp, via, actor):
    """Single place, use it rather than writing a copy: the id of the 'Brick Owl collection' lot, made (and noted in the receipt) when there is none."""
    existing = db.execute('SELECT id FROM main.lot WHERE name=? AND archived_at IS NULL ORDER BY created_at LIMIT 1', (LOT_NAME,)).fetchone()
    if existing:
        return existing[0]
    lot_id = loose_stock._make_lot(db, LOT_NAME, 'From Brick Owl', stamp, via, actor)
    receipt['lots_made'].append(lot_id)
    return lot_id


def apply(db, plan_id, ticked=None, *, placements=None, via=None, actor=None):
    """Add the ticked rows' difference, and the placed lots' count, to loose stock in one transaction with one receipt (`sync:<plan>` /
    `brickowl_lots_receipt`). Never lowers or removes stock here. New branches go into its helpers, not back into the body."""
    sync = _sync()
    value, done = loose_stock.load_or_done(db, plan_id, 'parts')      # a plan applied before answers even when its file is gone (#1205)
    if done:
        return done
    if value.get('source') != 'brickowl':
        raise errors.ValidationFailed('This is not a Brick Owl lots plan')
    done = loose_stock._already(db, plan_id)
    if done:
        return done
    if ticked is None:      # these rows carry no `action`: by default every row that has something to add
        ticked = [r['key'] for r in value.get('rows') or () if r.get('tickable')]
    rows = sync._ticked(value, ticked)
    by_key = {e['key']: e for e in value.get('unmatched') or ()}
    placements = placements or {}
    _check_placements(by_key, placements)
    if via is None:
        via, actor = origin()
    stamp = store_now()
    late = []
    effective = set()      # the placements that wrote a link or stock
    tried = {}
    receipt = dict(plan=plan_id, stock=[], stock_flags=[], lots_made=[], flag=None, flag_created=None, synced=[], links=[])
    with transaction(db), origins.adding('brickowl'):
        done = loose_stock._already(db, plan_id)
        if done:
            return done
        wanted = {}      # (item, colour) -> [what Brick Owl holds for it, lots]: boids of one part add up, and the count is taken once from here
        for r in rows:
            items.ensure(db, r['item_id'])
            piece = wanted.setdefault((r['item_id'], r['color_id']), [0, 0])
            piece[0] += r['remote']
            piece[1] += len(r['lot_ids'])
        for key, choice in placements.items():
            _place_one(db, sync, by_key[key], key, choice, stamp, dict(late=late, effective=effective, tried=tried, wanted=wanted, receipt=receipt))
        work = []
        for (item_id, colour_id), (remote, lot_count) in wanted.items():
            count = remote - here(db, item_id, colour_id)
            if count > 0:
                work.append((item_id, colour_id, count, lot_count))
        lot_id = None
        flag = receipt['flag'] = sync._flag(db, 'brickowl', receipt) if work else None
        if work:
            lot_id = _collection_lot(db, receipt, stamp, via, actor)
        lots = 0
        for item_id, colour_id, count, lot_count in work:
            change = stock.add_loose(db, item_id=item_id, color_id=colour_id, quantity=count, condition=None, lot_id=lot_id, via=via, actor=actor)
            receipt['stock'].append(change)
            lots += lot_count
            loose_stock._add_tagged(db, receipt, flag, change)
            receipt['synced'].append(origins.touch(db, 'stock', change['id'], 'brickowl', at=stamp))
        stocked = {(w[0], w[1]) for w in work}
        effective |= {k for k, target in tried.items() if target in stocked}
        counts = dict(rows=len(work), pieces=sum(w[2] for w in work), lots=lots, placed=len(effective), late=late, lots_made=len(receipt['lots_made']))
        receipt['counts'] = counts
        event = loose_stock._record_applied(db, plan_id, FIELD, receipt, counts, stamp, 'brickowl', value['created_at'], via, actor)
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
    loose_stock._undo_stock(db, r, via, actor)
    for link in reversed(r.get('links') or ()):
        if link['created']:
            db.execute('DELETE FROM main.item_link WHERE id=?', (link['link_id'],))
        elif link['previous']:
            p = link['previous']
            db.execute('UPDATE main.item_link SET status=?, method=?, origin=?, evidence_json=? WHERE id=?',
                       (p['status'], p['method'], p['origin'], p['evidence_json'], link['link_id']))
    stamp = store_now()
    for lot_id in r['lots_made']:
        loose_stock._archive_if_empty(db, lot_id, stamp, via, actor)
    if r.get('flag_created'):
        loose_stock._drop_unused_flag(db, r['flag_created'])
    audit(db, 'sync:' + r['plan'], 'undo', None, {'undoes': event['id']}, via=via, actor=actor)
    undo_id = db.execute('SELECT last_insert_rowid()').fetchone()[0]
    db.execute('INSERT INTO main.event_undo(event_id, undo_event_id) VALUES(?, ?)', (event['id'], undo_id))
    return {'event_id': undo_id}


undoing.register('sync', FIELD, _undo)
