"""Brick Owl sync adapter (#522): owned and wanted sets only."""
import decimal
import json
import re

from .. import errors
from ..sources import base
from ..sources.base import KeyRejected, RemoteBudgetExceeded, SourceDisabled, SourceError, SourceNotConfigured, WaitingForBudget
from ..sources.brickowl import BrickOwl
from ..transaction import transaction
from ...store4.fetched import add_item_link

_SET_NUMBER_PATTERN = re.compile(r'[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*')
_INT_PATTERN = re.compile(r'[0-9]+')
_DECIMAL_PATTERN = re.compile(r'[0-9]{1,9}(?:\.[0-9]{1,6})?')


def pairs(link):
    """The Brick Owl wishlist pairs of a link, `[{wish_list, wishlist_id}]` in order (#522 slice 4): the one normaliser every reader goes through.
    A link saved before several wishlists (`wish_list` and `wishlist_id` at the top) reads as one pair; a link with no wishlist id has none, and
    keeps today's bare behaviour: wishes are not read and not sent."""
    link = link if isinstance(link, dict) else {}
    stored, out = link.get('wishlists'), []
    if isinstance(stored, list):
        found = [(p.get('wish_list') or 'default', p.get('wishlist_id')) for p in stored if isinstance(p, dict)]
    else:
        found = [(link.get('wish_list') or 'default', link.get('wishlist_id'))]
    for wish_list, wid in found:
        if wid is None or isinstance(wid, bool) or not str(wid).strip() or any(p['wishlist_id'] == str(wid).strip() for p in out):
            continue
        out.append(dict(wish_list=wish_list, wishlist_id=str(wid).strip()))
    return out


def bucket(row, legacy=None):
    """The baseline bucket of a plan row: `wanted@<Brick Owl wishlist id>` for a wanted row of a Brick Owl wishlist, else the bare kind. A bare
    wanted row (a plan made before several wishlists) belongs to `legacy`, the first pair's id, when the link has one."""
    wid = row.get('wishlist_id')
    if row['kind'] == 'wanted' and not wid:
        wid = legacy
    return f"wanted@{wid}" if row['kind'] == 'wanted' and wid else row['kind']


def row_lots(lots, row):
    """The lots of a plan row: the wishlist's own for a wanted row with a wishlist id (lots read before several wishlists have no `lists`: the one `wanted` list), else its kind's."""
    wid = row.get('wishlist_id')
    if row['kind'] == 'wanted' and wid and 'lists' in lots:
        return (lots['lists'].get(wid) or {}).get(row['remote_no'], [])
    return lots[row['kind']].get(row['remote_no'], [])


def _require_list(reply):
    if not isinstance(reply, list):
        raise SourceError('Brick Owl returned an unexpected collection')
    return reply


def _parse_int(value, *, minimum=0):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= minimum else None
    if isinstance(value, str):
        text = value.strip()
        if _INT_PATTERN.fullmatch(text):
            number = int(text)
            return number if number >= minimum else None
    return None


def _normalize_set_number(raw):
    if isinstance(raw, bool) or not isinstance(raw, (str, int)):
        return None
    text = str(raw).strip()
    if not text or len(text) > 64 or not _SET_NUMBER_PATTERN.fullmatch(text):
        return None
    return f'{text}-1' if '-' not in text else text


def _lot_set_number(lot):
    lot_ids = lot.get('ids')
    if not isinstance(lot_ids, list):
        return None
    for entry in lot_ids:
        if not isinstance(entry, dict) or entry.get('type') != 'set_number':
            continue
        number = _normalize_set_number(entry.get('id'))
        if number is not None:
            return number
    return None


def _lot_sort_key(lot):
    lot_id = lot['lot_id']
    return (0, int(lot_id)) if _INT_PATTERN.fullmatch(lot_id) else (1, lot_id)


def _condition_text(lot):
    for key in ('full_con', 'con'):
        text = lot.get(key)
        if isinstance(text, str) and text.strip():
            return text.strip()
    return None


def _lot_condition(text):
    """The condition of a lot from its condition text: `new` when the text starts with 'new', else `any`."""
    return 'new' if text and text.lower().startswith('new') else 'any'


def _lot_price(lot):
    """The lot's price: its stripped string when it is a positive decimal of at most 9 integer digits and 6 decimals, else None."""
    text = lot.get('price')
    if not isinstance(text, str):
        return None
    text = text.strip()
    if not _DECIMAL_PATTERN.fullmatch(text) or decimal.Decimal(text) <= 0:
        return None
    return text


def send_price_text(value):
    """The price to send on a create update: three places at most, two at least; None when it is not a positive price, ValueError when it cannot be read as one."""
    try:
        raw = decimal.Decimal(str(value))
    except (decimal.InvalidOperation, TypeError, ValueError):
        raise ValueError('Price not readable') from None
    if not raw.is_finite():
        return None
    try:
        price = raw.quantize(decimal.Decimal('0.001'), rounding=decimal.ROUND_HALF_UP)
    except (decimal.InvalidOperation, decimal.Overflow):
        raise ValueError('Price not readable') from None
    if price <= 0:
        return None
    whole, dot, fraction = format(price, 'f').partition('.')
    if len(whole) > 9:      # the same cap as a pulled price: Brick Owl's own limit is not known
        raise ValueError('Price not readable')
    if not dot:
        return whole + '.00'
    fraction = fraction.rstrip('0')          # no trailing zeros beyond two places
    if len(fraction) < 2:
        fraction = fraction.ljust(2, '0')    # but always two
    return whole + '.' + fraction


def _collect_sets(reply, ids, unreadable=None):
    counts, lots = {}, {}
    for lot in _require_list(reply):
        if not isinstance(lot, dict) or lot.get('type') != 'Set':
            continue
        qty = _parse_int(lot.get('qty'), minimum=1)
        number = _lot_set_number(lot)
        if qty is None or number is None:
            if unreadable is not None:
                unreadable.append(lot.get('lot_id'))
            continue
        raw_id = lot.get('lot_id')
        if not isinstance(raw_id, (str, int)) or isinstance(raw_id, bool) or not str(raw_id).strip():
            if unreadable is not None:
                unreadable.append(raw_id)
            continue
        counts[number] = counts.get(number, 0) + qty
        con = _condition_text(lot)
        lots.setdefault(number, []).append(dict(lot_id=str(raw_id).strip(), qty=qty, con=con, condition=_lot_condition(con), price=_lot_price(lot), name=lot.get('name') if isinstance(lot.get('name'), str) else None))
        boid = lot.get('boid')
        if isinstance(boid, (str, int)) and not isinstance(boid, bool) and str(boid).strip():
            ids[number] = str(boid).strip()
    for entries in lots.values():
        entries.sort(key=_lot_sort_key)
    return counts, lots


def lot_changes(lots, target):
    """Plan lot changes to take `lots` to a total of `target`."""
    if isinstance(target, bool) or not isinstance(target, int) or target < 0:
        raise ValueError('invalid target quantity')
    if target == 0:
        return [('delete', lot['lot_id']) for lot in lots]
    if not lots:
        return [('create', None, target)]
    current = sum(lot['qty'] for lot in lots)
    if target == current:
        return []
    if target > current:
        first = lots[0]
        return [('update', first['lot_id'], first['qty'] + (target - current))]
    drop = current - target
    changes = []
    for lot in reversed(lots):
        if drop == 0:
            break
        qty = lot['qty']
        if qty <= drop:
            changes.append(('delete', lot['lot_id']))
            drop -= qty
        else:
            changes.append(('update', lot['lot_id'], qty - drop))
            drop = 0
    return changes


def row_calls(lots, target, priced=False):
    """The Brick Owl write calls a send of `target` to a set with these lots makes: one per delete or update, one per create (two above quantity 1 or priced: create, then update)."""
    return sum(2 if step[0] == 'create' and (step[2] > 1 or priced) else 1 for step in lot_changes(lots, target))


def needs_lookup(lots, target, number, ids):
    """1 when a send of `target` creates a lot and the set's Brick Owl id is not in `ids` (one id lookup read first), else 0."""
    if number in (ids or {}):
        return 0
    return 1 if any(step[0] == 'create' for step in lot_changes(lots, target)) else 0


LINK_KIND = 'S'      # the `provider_kind` of a set's Brick Owl id in `item_link`


def cached_ids(db, items):
    """`{set number: boid}` for the numbers in `items` (`{set number: item id}`) that an earlier id lookup answered (#522). The answer is an
    `item_link` row of the set's item, with the number it was asked for in its evidence, so an item that has since moved to another number asks
    again. A lookup cache, not collection data: no event, so no Undo takes it back."""
    found = {}
    wanted = {}
    for number, item_id in items.items():
        wanted.setdefault(item_id, set()).add(number)
    if not wanted:
        return found
    for row in db.execute(f"""SELECT item_id, provider_key, evidence_json FROM main.item_link WHERE provider='brickowl' AND provider_kind=?
                              AND status IN ('matched', 'manual') AND item_id IN (SELECT value FROM json_each(?)) ORDER BY id""", (LINK_KIND, json.dumps(sorted(wanted)))):
        try:
            number = (json.loads(row['evidence_json']) or {}).get('set_number')
        except (TypeError, ValueError, AttributeError):
            continue
        if number in wanted[row['item_id']]:
            found[number] = row['provider_key']
    return found


def placed(db, numbers):
    """`{set number: item id}` for the numbers in `numbers` that have a manual Brick Owl set link in `main.item_link`: a placed lot is
    remembered by hand, so the next run reads it as placed."""
    wanted = set(numbers)
    if not wanted:
        return {}
    found = {}
    for row in db.execute("""SELECT item_id, evidence_json FROM main.item_link WHERE provider='brickowl' AND provider_kind=?
                             AND status='manual' ORDER BY id""", (LINK_KIND,)):
        try:
            number = (json.loads(row['evidence_json']) or {}).get('set_number')
        except (TypeError, ValueError, AttributeError):
            continue
        if number in wanted:
            found[number] = row['item_id']
    return found


def _store_id(db, item_id, number, boid):
    """Keep one answer at once, in a transaction of its own: a start cut off later keeps what it had."""
    with transaction(db):
        if not db.execute('SELECT 1 FROM main.item WHERE id=? AND merged_into IS NULL', (item_id,)).fetchone():
            return      # only in the catalogue, or merged since the plan read it: the boid serves this plan only
        add_item_link(db, item_id, provider='brickowl', provider_kind=LINK_KIND, provider_key=boid, status='matched', method='id_lookup',
                      origin='api', evidence={'set_number': number})
        for row in db.execute("""SELECT id, evidence_json FROM main.item_link WHERE provider='brickowl' AND provider_kind=?
                                 AND provider_key=? AND item_id=? AND color_id IS NULL AND method='id_lookup'""", (LINK_KIND, boid, item_id)):
            try:
                existing = (json.loads(row['evidence_json']) or {}).get('set_number')
            except (TypeError, ValueError, AttributeError):
                existing = None
            if existing != number:
                db.execute('UPDATE main.item_link SET evidence_json=? WHERE id=?',
                           (json.dumps({'set_number': number}, sort_keys=True), row['id']))


def _only_boid(reply):
    """The one boid of an id lookup reply, else None: no boid, or two catalogue ids for one number, is not guessed."""
    boids = reply.get('boids') if isinstance(reply, dict) else None
    if isinstance(boids, list) and len(boids) == 1:
        first = boids[0]
        if isinstance(first, (str, int)) and not isinstance(first, bool) and str(first).strip():
            return str(first).strip()
    return None


class BrickOwlUser(BrickOwl):
    """Brick Owl sync adapter for collection and wishlist sets."""

    on_mark = None      # set by apply_send: stores the plan, so a create's mark is on disk before the create goes out (#821)
    on_write = None     # set by apply_send: moves the send generation on before the first remote write of an apply

    def __init__(self, db, **kwargs):
        super().__init__(db, **kwargs)
        self._fetched = None
        self.collection_reply = None
        self.wishlist_loose = 0      # wishlist lots of parts, minifigures and minibuilds: read, never pulled (#522 slice 7a)

    def _store_mark(self):
        if self.on_mark is not None:
            self.on_mark()

    def _on_write(self):
        """Immediately before every call that changes Brick Owl (create, update, delete, in either list)."""
        if self.on_write is not None:
            self.on_write()

    def _clear_mark(self, issued, key):
        if issued.pop(key, None):
            self._store_mark()      # the cleared mark is on disk at once, not only with the later plan write

    def check_user(self):
        """Verify the configured Brick Owl API key."""
        self.check_key()
        return True

    def lists(self):
        """Return the account wishlists as id, name, and lot count dicts."""
        out = []
        for row in _require_list(self.wishlist_lists()):
            if not isinstance(row, dict):
                continue
            wid = row.get('wishlist_id')
            if wid is None or isinstance(wid, bool) or not str(wid).strip():
                continue
            lots = _parse_int(row.get('lot_count'), minimum=0)
            out.append(dict(id=str(wid).strip(), name=str(row.get('name') or ''), lots=0 if lots is None else lots))
        return out

    def fetch(self, link):
        """Fetch owned set counts and the wanted set counts of every linked wishlist from Brick Owl. `wanted` and `lots['wanted']` are the first
        pair's, `lists` and `lots['lists']` hold each pair's by wishlist id."""
        ids, unreadable, unreadable_wishes = {}, [], []
        self.collection_reply = self.collection_lots()      # kept: the lots stage reads the same reply (#522 slice 7a), no second call
        owned, owned_lots = _collect_sets(self.collection_reply, ids, unreadable)
        lists, lots_lists = {}, {}
        for pair in pairs(link):
            wid = pair['wishlist_id']
            bad = []
            wish_reply = self.wishlist_lots(wid)
            lists[wid], lots_lists[wid] = _collect_sets(wish_reply, ids, bad)
            self.wishlist_loose += sum(1 for lot in _require_list(wish_reply) if isinstance(lot, dict) and lot.get('type') in ('Part', 'Minifigure'))
            unreadable_wishes += [[wid, str(x) if x is not None else f'none:{len(unreadable_wishes) + i}'] for i, x in enumerate(bad)]      # a wishlist lot keeps its list: it is a wish, never counted as owned
        first = next(iter(lists), None)
        return dict(
            owned=owned,
            wanted=lists[first] if first else {},
            lists=lists,
            ids=ids,
            names={},
            unreadable=len(unreadable) + len(unreadable_wishes),   # set lots with no set number or quantity
            unreadable_ids=[str(x) if x is not None else f'none:{i}' for i, x in enumerate(unreadable)],      # a lot with no id has a key of its own and shows no id
            unreadable_wishes=unreadable_wishes,
            lots=dict(owned=owned_lots, wanted=lots_lists[first] if first else {}, lists=lots_lists),
        )

    def set_ids(self, numbers):
        """Look up Brick Owl boids for set numbers."""
        found = {}
        for number in sorted(set(numbers)):
            boid = _only_boid(self.id_lookup(number, 'Set', id_type='set_number'))
            if boid is not None:
                found[number] = boid
        return found

    def lookup_ids(self, items):
        """Look up `items` (`{set number: item id}`) in batches of up to 50, charging one read per number and storing each unambiguous match at once.

        Return `(found, rest, resets_at, failed, throttled)`: `rest` lists the numbers not asked because the budget stopped the lookup, in sorted
        order; `failed` the numbers asked whose inner reply was a non-200 other than 429, which the next run asks again; `throttled` the numbers
        with an inner 429 plus any later numbers not asked after Brick Owl asked to slow down, in sorted order (not budget; the next run asks
        again). Successful empty or ambiguous replies count as answered. `resets_at` is the budget retry time, if known, else None.
        """
        found, failed, throttled = {}, [], []
        numbers = sorted(items)
        position, resets_at = 0, None
        while position < len(numbers):
            moment = self.clock()
            reads_left = self.daily_budget - base.budget_used(self.db, self.source, base.day_of(moment))
            if reads_left <= 0:
                resets_at = base.stamp(base.next_midnight(moment))
                break
            chunk = numbers[position:position + min(50, reads_left)]
            try:
                batch = self.batch_id_lookup(chunk)
            except (WaitingForBudget, RemoteBudgetExceeded) as stop:
                resets_at = getattr(stop, 'retry_at', None)
                break
            reply, chunk_throttled = batch
            throttled_set = set(chunk_throttled)
            for number in chunk:
                if number not in reply:
                    if number not in throttled_set:
                        failed.append(number)
                    continue
                boid = _only_boid({'boids': reply[number]})
                if boid is not None:
                    found[number] = boid
                    _store_id(self.db, items[number], number, boid)
            position += len(chunk)
            if chunk_throttled:
                throttled = sorted(chunk_throttled + numbers[position:])
                position = len(numbers)
                break
        return found, numbers[position:], resets_at, failed, throttled

    def _state_lots(self, link, state):
        lots = state.get('lots')
        if lots is not None:
            return lots
        if self._fetched is None:
            self._fetched = self.fetch(link)
        state['lots'] = self._fetched['lots']      # kept with the plan: a job sends one row per client, and one new read serves them all
        return state['lots']

    def _forget_lots(self, state):
        """After a call that did not go through, what is there is not known: a retry reads the lots again, so it never creates a second lot
        for one that arrived (a new lot above quantity 1 is a create, then an update)."""
        state.pop('lots', None)
        self._fetched = None

    def _set_boid(self, number, state):
        boid = (state.get('ids') or {}).get(number)
        if boid is None and self._fetched is not None:
            boid = self._fetched['ids'].get(number)
        if boid is None:
            boid = self.set_ids([number]).get(number)
            if boid is None:
                raise errors.ValidationFailed('Brick Owl does not know this set number')
        if isinstance(state.get('ids'), dict):
            state['ids'][number] = boid
        return boid

    def _apply_changes(self, kind, number, target, link, lots_by_kind, state, wishlist_id=None, price=None, condition=None, key=None):
        """Perform the lot calls that take one set to `target`; returns how many calls changed something. A wanted row goes to its own wishlist
        (`wishlist_id`, the row's), else to the first one the link names (a plan made before several wishlists). A new wanted lot carries `price`
        and `condition` when there are any to carry. A pending terms marker sends them on the one lot already there when a create's follow-up
        never landed or the process died inside the call (#522 slice 5)."""
        if kind == 'wanted':
            wid = wishlist_id
            if wid is None:
                first = pairs(link)
                wid = first[0]['wishlist_id'] if first else None
            if wid is None or isinstance(wid, bool) or not str(wid).strip():
                raise errors.ValidationFailed('Link a Brick Owl wishlist to send wishes to')
            wid = str(wid).strip()
            create = lambda boid: self.create_wishlist_lot(wid, boid)
            update = lambda lid, qty: self.update_wishlist_lot(wid, lid, qty)
            delete = lambda lid: self.delete_wishlist_lot(wid, lid)
        elif kind == 'owned':
            create = self.create_collection_lot
            update = lambda lid, qty: self.update_collection_lot(lid, quantity=qty)
            delete = self.delete_collection_lot
        else:
            raise ValueError('invalid row kind')
        pending = state.get('terms_pending') or {}
        marked = kind == 'wanted' and key is not None and key in pending
        lots = row_lots(lots_by_kind, dict(kind=kind, wishlist_id=wid if kind == 'wanted' else None, remote_no=number))
        steps = lot_changes(lots, target)
        try:      # a bad price becomes no price here, before any create goes out
            price = send_price_text(price)
        except ValueError:
            price = None
        changed = 0
        for step in steps:
            if step[0] == 'delete':
                self._on_write()
                delete(step[1])
            elif step[0] == 'update':
                self._on_write()
                update(step[1], step[2])
            else:
                boid = self._set_boid(number, state)      # its id lookup is no create: the mark comes after it
                issued = state.setdefault('terms_created', {}) if marked else {}      # only a row that owes terms is marked
                self._on_write()      # before every create, update and delete, and before the mark: a failed bump leaves no owed terms
                if marked:
                    issued[key] = True      # before the call: a create whose reply is lost may still have made the lot, so the terms stay owed
                    self._store_mark()      # on disk before the create: a process killed inside the call still owes the terms
                try:
                    new_id = create(boid)
                except (WaitingForBudget, RemoteBudgetExceeded, KeyRejected, SourceDisabled, SourceNotConfigured):
                    self._clear_mark(issued, key)      # refused before the request, or by Brick Owl: no lot was made
                    raise
                except SourceError as failure:      # before ValueError: a SourceError is one
                    if str(failure) in ('Brick Owl API unsuccessful', 'Brick Owl refused the change'):      # a reply came back and refused
                        self._clear_mark(issued, key)
                    raise      # anything else may be a lost reply (or a lot without its id): the lot may exist, so the mark stays
                except ValueError:
                    self._clear_mark(issued, key)      # the client refused to build the request (a bad id): nothing went out
                    raise
                if step[2] > 1 or (kind == 'wanted' and (price is not None or condition is not None)):
                    self._on_write()      # the follow-up call changes the lot too
                    if kind == 'wanted':
                        self.update_wishlist_lot(wid, new_id, minimum_quantity=step[2], maximum_price=price, minimum_condition=condition)
                        if key is not None and (price is not None or condition is not None):
                            state.setdefault('terms_sent', {})[key] = True      # a price or condition really went out on the new lot
                    else:
                        update(new_id, step[2])
            changed += 1
        retry = (marked and pending.get(key) == 'retry' and (state.get('terms_created') or {}).get(key)
                 and not any(step[0] == 'create' for step in steps))      # only on a lot this plan's own create may have made
        if retry and len(lots) == 1:
            # the create's follow-up never landed: send just the terms on the one lot that is already there
            self._on_write()
            self.update_wishlist_lot(wid, lots[0]['lot_id'], maximum_price=price, minimum_condition=condition)
            if price is not None or condition is not None:      # a call carrying no terms claims no price
                state.setdefault('terms_sent', {})[key] = True
            changed += 1
        if marked:
            pending.pop(key, None)      # the terms went out, or there was no lot to send them to
            state.get('terms_created', {}).pop(key, None)
        if retry and len(lots) != 1:
            state.setdefault('terms_note', {})[key] = (
                'Price and condition not sent: the retry found no single lot to send them to.' if not lots else
                'Price and condition not sent: this set has several lots there, and the retry cannot tell which one to update.')
        return changed

    def send_set(self, rows, link, state):
        """Send all owned and wanted plan rows for one set."""
        if not rows:
            return 'unchanged'
        lots_by_kind = self._state_lots(link, state)
        try:
            changed = sum(self._apply_changes(row['kind'], row['remote_no'], row['send'], link, lots_by_kind, state, row.get('wishlist_id'),
                                              price=row.get('send_price'), condition=row.get('send_condition'), key=row.get('key')) for row in rows)
        except Exception:
            self._forget_lots(state)     # the marker stays: the terms are still owed on a lot that may now exist
            raise
        return 'sent' if changed else 'unchanged'

    def send(self, row, link, state):
        """Send one plan row for a set."""
        return self.send_set([row], link, state)
