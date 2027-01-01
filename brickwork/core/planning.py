"""Planning on the 4.0 store (M.8f the Prices screen, M.8g the rest; issue #110; design 5 `copy.pinned`, `wish`, `price_*`, 3.8).

Complete sets ranks the live copies that have gaps by what a repair gains per unit spent (`ranking`, from the Workbench's gaps, the
cached BrickLink quotes and the repair settings in `setting`); the Wishlist screen reads the live wishes (`wishes`); Prices reads the
priced items (`priced_items`). Everything is by item id (`core/items`): a copy is a set item, a gap line an (item, colour). A retired
line is no line (design 4.4). Saves are audited events: a pin changes `copy.pinned`, the repair settings change `setting` rows, and
Undo (`undo`, registered with `core/undo`) puts them back unless a later save touched the same thing. The BrickLink XML export of
selected copies names every line through `core/gaps` (`items.bricklink_key`); a line with no confirmed BrickLink number is **skipped
and listed**, never exported under a made-up number."""
from .transaction import transaction
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING
import json

from . import collection, errors, gaps, items, lending, workbench, collection_prices
from . import undo as undoing
from .admin import audit_returning_id
from .sources.base import now

REPAIR_KEYS = ('repair_shipping', 'repair_fees', 'repair_min_order',
               'repair_use_loose_stock', 'incomplete_discount_pct')

def D(value):
    return Decimal(str(value))

def ratio_cap(ratios):
    """Linear-interpolated 90th percentile, rounded up to a whole multiple."""
    ratios = sorted(ratios)
    if not ratios:
        return Decimal(5)
    position = Decimal(len(ratios) - 1) * Decimal('0.9')
    lower = int(position)
    percentile = ratios[lower]
    if lower + 1 < len(ratios):
        percentile += (ratios[lower + 1] - percentile) * (position - lower)
    return max(Decimal(5), percentile.to_integral_value(rounding=ROUND_CEILING))

def usable(quote, config, now, *, allow_old=False):
    if not quote or quote.get('price') is None:
        return 'no cached price'
    if quote.get('currency') != config['bricklink_currency']:
        return 'Currency mismatch'
    if quote.get('region') != config['bricklink_region']:
        return 'unsuitable region'
    if quote.get('source') not in ('bricklink', 'bricklink_stock') or quote.get('qty', 1) == 0:
        return 'unsuitable quote'
    try:
        observed = datetime.fromisoformat(quote['observed_at'])
        if observed.utcoffset() is None or (not allow_old and observed < now - timedelta(days=7)) or observed > now:
            return 'stale quote'
    except (KeyError, TypeError, ValueError):
        return 'stale quote'
    return None

def ranking_sort_key(copy, group='ranked', *, include_pins=True):
    """One ordering rule for planning, its public list and value cursors."""
    pin = not copy.get('pinned', False) if include_pins else False
    evidence = (-D(copy['ratio']), -D(copy['net_gain']), copy['unresolved_items']) if group == 'ranked' else (Decimal(0), Decimal(0), 0)
    return (pin, *evidence, copy['set_num'], copy['id'])


def ranking_cursor_key(copy):
    group = copy['group']
    key = ranking_sort_key(copy, group)
    return [('ranked', 'free_repairs', 'outside', 'needs_evidence').index(group),
            int(key[0]), str(key[1]), str(key[2]), key[3], key[4], key[5]]


def _repair_items(lines, config, now):
    """The repair cost of the missing lines as (total, listing, reasons): a line with no usable quote adds a reason, not to the total.
    Single place, use it rather than writing a copy."""
    total, listing, reasons = Decimal(0), False, []
    for r in lines:
        if not r['missing']:
            continue
        error = ('unmapped figure' if r['type'] == 'M' and not r.get('mapped') else
                 usable(r.get('quote'), config, now))
        if error:
            reasons.append(error + ' · ' + r['number'])
        else:
            total += D(r['quote']['price']) * r['missing']
            listing |= r['quote']['source'] == 'bricklink_stock'
    return total, listing, reasons


def _valued(c, value, override, total, config):
    """Set the value, breakdown, cost, gain and ratio fields of a copy with full evidence. Single place, use it rather than writing a copy."""
    c['listing'] |= value['source'] == 'bricklink_stock'
    c['value_when_complete'] = D(value['price'])
    c['current_value'] = D(override) if override is not None else D(value['price']) * (100 - config['incomplete_discount_pct']) / 100
    c['valuation_basis'] = 'copy override' if override is not None else 'default discount estimate'
    c['breakdown'] = dict(items=total, shipping=D(config['repair_shipping']), fees=D(config['repair_fees']),
                          minimum_order_extra=max(Decimal(0), D(config['repair_min_order']) - total))
    c['repair_cost'] = sum(c['breakdown'].values())
    c['gross_gain'] = c['value_when_complete'] - c['current_value']
    c['net_gain'] = c['gross_gain'] - c['repair_cost']
    c['ratio'] = c['gross_gain'] / c['repair_cost'] if c['repair_cost'] else None


def compute(copies, config, now):
    """Pure projection. Inputs are copy records, complete quote and missing lines.

    Lines already carry the shared Workbench gap and stock projection.
    Decimal values retain precision; no currency conversion.
    New branches go into its helpers, not back into the body.
    """
    groups = dict(ranked=[], needs_evidence=[], outside=[], free_repairs=[])
    for original in copies:
        c = dict(original, rank=None, reasons=[], listing=False)
        lines = [dict(r) for r in c['items']]
        if not lines:
            continue
        c['missing_count'] = sum(r['missing'] for r in lines)
        c['missing_parts'] = sum(r['missing'] for r in lines if r['type'] == 'P')
        c['missing_figures'] = sum(r['missing'] for r in lines if r['type'] == 'M')
        value = c.get('complete_quote')
        reason = usable(value, config, now)
        if reason:
            c['reasons'].append('no complete value' if reason == 'no cached price' else reason + ' · complete value')
        override = c.get('current_value')
        if override is not None and c.get('current_value_currency') != config['bricklink_currency']:
            c['reasons'].append('Currency mismatch · current-value override')
            c['current_value'] = None  # Never relabel a foreign override as the part-out currency.
        total, listing, reasons = _repair_items(lines, config, now)
        c['reasons'].extend(reasons)
        c['listing'] |= listing
        c['unresolved_items'] = len(c['reasons'])
        if c['reasons']:
            groups['needs_evidence'].append(c)
            continue
        _valued(c, value, override, total, config)
        groups['outside' if c['net_gain'] <= 0 else 'free_repairs' if not c['repair_cost'] else 'ranked'].append(c)
    groups['ranked'].sort(key=lambda c: ranking_sort_key(c, include_pins=False))
    for rank, c in enumerate(groups['ranked'], 1):
        c['rank'] = rank
    groups['ranked'].sort(key=ranking_sort_key)
    for group in ('needs_evidence', 'outside', 'free_repairs'):
        groups[group].sort(key=lambda c, group=group: ranking_sort_key(c, group))
    scale = ratio_cap([c['ratio'] for c in groups['ranked']])
    for c in groups['ranked']:
        c['ratio_width'] = float(min(c['ratio'] / scale, Decimal(1)) * 100)
        c['ratio_overflow'] = c['ratio'] > scale
    return dict(groups, settings=config, ratio_scale=scale)


def configuration(db):
    """The repair and price settings from `setting`, with the documented defaults for what is not stored, is oversized or is invalid
    (the rule of `price_settings.read`, as the settings page shows it); prices are the normalised text."""
    from .price_settings import read
    config = read(db)
    config['incomplete_discount_pct'] = Decimal(str(config['incomplete_discount_pct']))
    config['repair_use_loose_stock'] = int(config['repair_use_loose_stock'])
    return config


def observations(db, where, params):
    """The decorated observations matching `where` (SQL over o, i, f; the caller names the voided filter), newest first, with the item kind
    and max_age_days. The single place for this read, use it rather than writing a copy."""
    return collection.decorate_prices(db.execute("""SELECT o.*, i.kind, f.max_age_days FROM price_observation o JOIN item i ON i.id=o.item_id
        LEFT JOIN source_freshness f ON f.source=o.source AND f.kind='prices'
        WHERE """ + where + ' ORDER BY o.observed_at DESC, o.id DESC', params))


def priced_items(db, kind=None):
    """Lean Prices projection (M.8f): one row per priced (item, colour), no observation lists.

    Four bounded reads, none of them per row. The row's stale flag is true when any current quote is past its source's freshness; the
    display price is chosen from each (condition, source, guide)'s freshest successful observation with Collection's own selection rules.
    The full observation list of one identity is `price_details`, loaded on demand. `kind` is a screen letter (S, P, M, ...): only
    that kind's items. Voided observations never show."""
    word = None
    if kind:
        try:
            word = items.kind_of_type(kind)
        except errors.BrickWorkError:
            return []                                           # '?' (a placeholder) is not a kind on 4.0: nothing is priced as one
    args = (word,) if word else ()
    where_kind = ' AND i.kind=?' if word else ''
    identities = db.execute("""SELECT p.item_id, p.color_id,
        max(coalesce(f.max_age_days IS NOT NULL AND coalesce(o.observed_at,'')!='' AND
            julianday(?)-julianday(o.observed_at) >= f.max_age_days+1,0)) AS stale
        FROM price_current p JOIN price_observation o ON o.id=p.observation_id JOIN item i ON i.id=p.item_id
        LEFT JOIN source_freshness f ON f.source=o.source AND f.kind='prices'
        WHERE o.voided_at IS NULL""" + where_kind + ' GROUP BY p.item_id, p.color_id', (now().isoformat(), *args)).fetchall()
    # One filtered scan of successful market observations picks each identity's best used and new quote and best overall with
    # Collection's own order (source priority, sold before listings, freshest, newest id); only the winners become dicts, so history
    # depth costs one pass and nothing per row after it.
    priorities = collection_prices.priority(db)
    ranks, best = {}, {}
    floor = datetime.min.replace(tzinfo=timezone.utc).timestamp()
    cursor = db.cursor()
    cursor.row_factory = None  # plain tuples: this loop runs once per observation
    cursor.execute("""SELECT o.id, i.kind, o.item_id, o.color_id, o.condition, o.guide, o.source, o.observed_at FROM price_observation o
        JOIN item i ON i.id=o.item_id WHERE o.guide IN ('sold','stock') AND coalesce(o.slot,'')!='boxed' AND coalesce(o.error,'')=''
        AND o.voided_at IS NULL AND o.price IS NOT NULL""" + where_kind, args)
    dated = collection_prices.dated
    # A quote with no recorded condition (migrated data) is a fallback only, and only from the current quotes, as Collection's choice
    # works on price_current; superseded or errored history never stands in for it.
    current = {r[0] for r in db.execute('SELECT observation_id FROM price_current' + (' WHERE item_id IN (SELECT id FROM item WHERE kind=?)' if word else ''), args)}
    for r in cursor:
        if r[4] not in ('used', 'new') and r[0] not in current:
            continue
        order, missing = ranks.get(r[1]) or ranks.setdefault(r[1], (lambda o: ({x: o.index(x) for x in o}, len(o)))(
            [x.split(':')[0] for x in priorities.get(r[1], priorities.get('*', ['bricklink']))]))
        moment = dated(r[7])
        rank = (order.get(r[6], missing), -(moment.timestamp() if moment else floor), -r[0])
        slots = best.get((r[2], r[3]))
        if slots is None:
            slots = best[r[2], r[3]] = [None, None, None]
        # Index 2 holds a quote with no recorded condition; it is read only when there is no used or new quote.
        index = 0 if r[4] == 'used' else 1 if r[4] == 'new' else 2
        candidate = (rank[0], r[5] != 'sold') + rank[1:] if index < 2 else rank
        if slots[index] is None or candidate < slots[index][0]:
            slots[index] = (candidate, rank, r[0])
    owned = {r[0] for r in db.execute("""SELECT item_id FROM copy WHERE archived_at IS NULL
        UNION SELECT item_id FROM stock WHERE archived_at IS NULL""")}
    wanted = {r[0] for r in db.execute('SELECT item_id FROM wish WHERE archived_at IS NULL')}
    rows = []
    for r in identities:
        key = (r['item_id'], r['color_id'])
        slots = best.get(key, [None, None, None])
        conditions = [s for s in slots[:2] if s]
        pick = min(conditions, key=lambda s: s[1]) if conditions else slots[2]
        rows.append(dict(item_id=key[0], color_id=key[1], stale=bool(r['stale']), owned=key[0] in owned, wanted=key[0] in wanted,
                         display_price=pick[2] if pick else None))
    # Winners only become full observation rows, in one read.
    full = {r['id']: r for r in observations(db, 'o.id IN (SELECT value FROM json_each(?))', (json.dumps([r['display_price'] for r in rows if r['display_price']]),))}
    for row in rows:
        row['display_price'] = full[row['display_price']] if row['display_price'] else None
    return collection.decorate(db, rows)


PRICE_FIELDS = 'type number name colour color_id rgb ink image unresolved owned wanted stale price listings age observed price_stale item_id'.split()


def price_records(rows):
    """Compact positional Prices rows (see `PRICE_FIELDS`): identity, kind, owned/wanted, the display price as text with its age and
    stale flag, and the item id the page links and refreshes by. Refresh is available to every row that is not unresolved."""
    from ..web.formatting import money, short_age
    records = []
    for r in rows:
        p = r['display_price']
        records.append([r['item_type'], r.get('number_text') or r.get('name') or '', r.get('name') or r.get('number_text') or '', r.get('color_name') or '',
                        r['color_id'], r.get('rgb'), r.get('ink'), r.get('image'), bool(r.get('unresolved')), bool(r['owned']), bool(r['wanted']),
                        bool(r['stale']), money(p['price'], p.get('currency') or '', fixed=True) if p else None,
                        bool(p and p['guide'] == 'stock'), short_age(p['age']) if p else '',
                        (p['observed_at'] or '')[:10] if p else '', bool(p and p['stale']), r['item_id']])
    return dict(fields=PRICE_FIELDS, rows=records)


def price_details(db, item_id, colour=None):
    """One identity's observation list for the Prices Details disclosure, display text only."""
    item = db.execute('SELECT id, kind, category_name, year FROM item WHERE id=?', (item_id,)).fetchone()
    if item is None:
        return None
    kind = item['kind']
    records = observations(db, 'o.item_id=? AND o.color_id IS ? AND o.voided_at IS NULL', (item_id, colour))
    priorities = collection_prices.priority(db)
    by_condition = collection_prices.condition_rows(records, kind, priorities)
    current = {r[0] for r in db.execute('SELECT observation_id FROM price_current WHERE item_id=? AND color_id IS ?', (item_id, colour))}
    chosen = collection_prices.choose(by_condition, kind, priorities) or collection_prices.choose(
        collection_prices.market([p for p in records if p['id'] in current]), kind, priorities)
    # Simplified (P075 #980): the quote text is `_quote_body`, the age text `_age_text`, the groups `_GROUPS`.
    groups = [dict(label=label, quotes=[_quote_body(p) for p in records if test(p)]) for label, test in _GROUPS]
    return dict(context=' · '.join(str(x) for x in (item['category_name'], item['year']) if x),
                selected=(f"{chosen['label']}{' · avg' if chosen['guide'] == 'sold' else ''} · {_amount(chosen['price'], chosen['currency'])}" if chosen else None),
                conditions=[f"{p['label']} · {_amount(p['price'], p['currency'])} · {_age_text(p)}" for p in by_condition],
                groups=[g for g in groups if g['quotes']], empty=not records)


def _amount(value, currency):
    from ..web.formatting import money
    return money(value, currency or '', fixed=True)


def _age_text(p):
    from ..web.formatting import short_age
    return short_age(p['age']) + (' · stale' if p['stale'] else '')


def _quote_body(p):
    guide = 'avg' if p['guide'] == 'sold' else 'listings' if p['guide'] == 'stock' else collection_prices.LEGACY_LABEL if p.get('legacy') else p['guide']
    meta = [_age_text(p), p['source']]
    if p['region']: meta.append(p['region'])
    if p['guide'] == 'sold': meta += [f"{p['sold'] if p['sold'] is not None else 'Count not recorded'} sold", 'Window not recorded']
    if p['error']: meta.append(p['error'])
    out = dict(label=p['label'], head=_amount(p['price'], p['currency']) + ' · ' + guide + ('' if p['currency'] else ' · Currency not recorded'),
               meta=' · '.join(meta))
    if p['range'] is not None:
        out.update(range=p['range'], min=_amount(p['min'], p['currency']), max=_amount(p['max'], p['currency']),
                   aria=f"Minimum {_amount(p['min'], p['currency'])}, average {_amount(p['price'], p['currency'])}, maximum {_amount(p['max'], p['currency'])}")
    return out


def _bricklink(p):
    return p['source'] in ('bricklink', 'bricklink_stock') and p['guide'] in ('sold', 'stock')


def _retail(p):
    return p['source'] == 'brickset' and p['guide'] == 'retail'


_GROUPS = (('Market · BrickLink', _bricklink), ('Retail · Brickset', _retail),
           ('Other valuations', lambda p: not _bricklink(p) and not _retail(p)))


def _wish_price(row, priorities, rates):
    """The price of a wish: the one for its condition when it names one. For Any with a max it is the cheaper of used and new in the
    max's currency, so a price the person would accept is never hidden behind a dearer one; a price that cannot be converted is left out."""
    condition = row.get('condition') if row.get('condition') in ('new', 'used') else None
    shown = collection_prices.choose(row['condition_prices'], row['kind'], priorities, condition) or collection_prices.choose(
        collection_prices.market(row['prices']), row['kind'], priorities, condition)
    if row.get('condition') != 'any' or row.get('max_price') is None:     # a condition that was never recorded is not Any
        return shown
    from .currency import convert
    converted = [(convert(p['price'], p.get('currency'), row.get('max_price_currency'), rates or {}), p) for p in row['condition_prices']]
    amounts = [(found['amount'], p) for found, p in converted if found]
    if not amounts:
        return shown
    cheapest = min(amount for amount, _ in amounts)
    tied = [p for amount, p in amounts if amount == cheapest]
    return shown if shown in tied else tied[0]


def price_verdict(row, priorities, rates=None):
    """The single place that chooses the price of a wish and gives its verdict: the Wishlist, the wish page and the API filter all use it.

    Reads `condition_prices`, `prices`, `kind`, `condition` and the max from the row; sets `display_price`, `max_state`, `max_margin`
    (and `max_conversion`, through `max_comparison`) on it and returns the row."""
    row['display_price'] = _wish_price(row, priorities, rates)
    row['max_state'], row['max_margin'] = max_comparison(row, rates)
    return row


def display_prices(db, rows):
    """One bulk observation read for the identities of `rows` (items with `item_id`, `color_id`); Collection's condition/source selection.

    Every row gets `price_records` (its observations, newest first, a voided one never), `condition_prices`, the price shown with its
    verdict (`price_verdict`) and, for a set with a quote with box, that quote against the max with box, or the max when no max with box
    is set (`boxed_price`, `max_boxed_state`, `max_boxed_margin`, #131)."""
    if not rows:
        return rows
    from . import currency
    priorities = collection_prices.priority(db)
    rates = currency.rates(db)
    grouped = defaultdict(list)
    pairs = json.dumps(sorted({(r['item_id'], r.get('color_id') or 0) for r in rows}))
    for p in observations(db, """o.voided_at IS NULL AND (o.item_id, coalesce(o.color_id,0)) IN (SELECT json_extract(value,'$[0]'), json_extract(value,'$[1]')
        FROM json_each(?))""", (pairs,)):
        grouped[p['item_id'], p['color_id']].append(p)
    for row in rows:
        records = grouped[row['item_id'], row.get('color_id')]
        row['price_records'] = records
        row['condition_prices'] = collection_prices.condition_rows(records, row['kind'], priorities)
        price_verdict(row, priorities, rates)
        # A set's quote with box, chosen as its price card chooses it (#131): compared with the max with box, never shown as its price.
        boxed = row['boxed_price'] = collection_prices.with_box(records, row['kind'], priorities) if row['kind'] == 'set' else None
        row['max_boxed_state'], row['max_boxed_margin'] = (
            max_comparison(row, rates, boxed, conversion='max_boxed_conversion') if boxed else (None, None))
    return rows


def max_limit(row, price):
    """The max a quote is held against, with its currency: a boxed quote (`slot` 'boxed') against the wish's max with box when it has
    one (#131), else, like every other quote, against its max."""
    if price and price.get('slot') == 'boxed' and row.get('max_price_boxed') is not None:
        return row['max_price_boxed'], row.get('max_price_boxed_currency')
    return row.get('max_price'), row.get('max_price_currency')


def max_comparison(row, rates=None, price=None, *, conversion='max_conversion'):
    """Compare a quote on a wish (by default the price shown, `display_price`) with the max it is held against (`max_limit`).

    State is 'under' (price at or below the max), 'over', 'differs' (a currency is not recorded, or both are known and
    different and no rate covers them), 'noprice' (a max is set and there is no price to compare, #654) or None (no max).
    margin = max minus price, only for a real comparison; a converted price is kept on the row under `conversion`.
    """
    price = row.get('display_price') if price is None else price
    maximum, limit_currency = max_limit(row, price)
    limit_currency = (limit_currency or '').upper()
    if maximum is None:
        return None, None
    if not price or price.get('price') is None:
        return 'noprice', None
    price_currency = (price.get('currency') or '').upper()
    if not limit_currency or not price_currency:
        return 'differs', None
    if price_currency != limit_currency:
        # #39: with rates for both currencies, compare the price converted into the max's currency
        # and keep the conversion for the "≈" mark; without them it stays 'differs'.
        from .currency import convert
        converted = convert(price['price'], price_currency, limit_currency, rates) if rates else None
        if converted is None:
            return 'differs', None
        row[conversion] = dict(converted, amount=str(converted['amount']), rate=str(converted['rate']), currency=limit_currency)
        margin = D(maximum) - converted['amount']
        return ('under' if margin >= 0 else 'over'), margin
    margin = D(maximum) - D(price['price'])
    return ('under' if margin >= 0 else 'over'), margin


# The Wishlist's one question, "can I buy this set now at a price I accept" (#654): a wish is in exactly one state, shown as a tag. The keys are
# `max_state` values ('nomax' is a wish with no max); the order is the default sort, buy now first.
WISH_STATES = ('under', 'over', 'nomax', 'differs', 'noprice')


def wish_state(row):
    return row.get('max_state') or 'nomax'


def wishes(db):
    """The live wishes of every active list, as Collection lists them, with the price shown and its verdict (both from `display_prices`),
    how much is filled and the retail line of a set. Filled lines drop to the bottom (#35); the order within each part stays as listed."""
    from . import retail, wish_progress
    rows = display_prices(db, collection.listing(db, 'S', wishes=True))
    for row in rows:
        row['wish_state'] = wish_state(row)
        row['state_rank'] = WISH_STATES.index(row['wish_state'])
    wish_progress.annotate(db, rows)
    info = retail.lookup(db, [r['item_id'] for r in rows if r['kind'] == 'set'])
    for r in rows:
        r['retail'] = info.get(r['item_id']) if r['kind'] == 'set' else None
    return sorted(rows, key=lambda r: (r['filled'], r['state_rank']))


def quote(quotes, condition, config, stamp, *, allow_old=False):
    candidates = []
    for original in quotes:
        if original['condition'] != condition or original['guide'] not in ('sold','stock') or original['error'] or (original['stale'] and not allow_old):
            continue
        q = dict(original, source='bricklink_stock' if original['source']=='bricklink' and original['guide']=='stock' else original['source'])
        if usable(q, config, stamp, allow_old=allow_old) is None:
            candidates.append(q)
    return max(candidates, key=lambda q:(q['guide']=='sold',q['observed_at']), default=None)


def _loose_pool(db, config):
    """The usable loose parts by (item, colour), less the pending `missing_part` allocations; empty when repairs may not use loose stock.
    Single place, use it rather than writing a copy."""
    pool = defaultdict(int)
    if config['repair_use_loose_stock']:
        defective = workbench.defective_figures(db)
        for r in db.execute("SELECT * FROM stock WHERE archived_at IS NULL AND kind='part'"):
            pool[r["item_id"], r["color_id"]] += workbench.available(db, r, defective=defective)
        for r in db.execute("SELECT item_id,color_id,sum(qty) FROM allocation WHERE state='pending' AND kind='missing_part' GROUP BY item_id,color_id"):
            pool[r[0], r[1]] = max(0, pool[r[0], r[1]] - (r[2] or 0))
    return pool


def _repair_lines(copies, gap_lines, pool, named, market, config, stamp):
    """Fill each copy's `items` from the gap lines in order, taking loose parts from `pool`. Single place, use it rather than writing a copy."""
    for gap in sorted(gap_lines, key=lambda g: (g['copy']['set_no'], g['copy_id'], g['item_no'], g['color_id'] or 0)):
        c = copies[gap['copy_id']]
        need, key = gap['need'], gap['key']
        take = min(need, pool[key]) if gap['item_type'] == 'P' else 0
        pool[key] -= take
        label = named.get(key)
        # Keep zero-buy lines: free repairs still have evidence and an original gap.
        c['items'].append(dict(gap, type=gap['item_type'], number=gap['number_text'] or gap['name'], missing=need - take, original_gap=need,
                               stock_used=take, figure=None, mapped=bool(label and label.bricklink),
                               quote=quote(market[key], c['condition'] or 'used', config, stamp)))


def _count_donors(db, copies):
    """Set `in_donors` on each copy: what donor copies cover of the parts still to order, served in the order of `_repair_lines`."""
    listed = sorted((c for c in copies.values() if c['items']), key=lambda c: (c['items'][0]['copy']['set_no'], c['id']))
    counts = lending.in_donors(db, [(c['id'], r['item_id'], r['color_id'], r['missing'])
                                    for c in listed for r in c['items'] if r['type'] == 'P' and r['missing'] > 0])
    for c in copies.values():
        c['in_donors'] = counts.get(c['id'], 0)


def ranking(db):
    """Complete sets: every live copy with a gap, grouped and ranked (`compute`), decorated for the screen: `rows` is the whole list in
    screen order (ranked, free repairs, outside break-even, needs evidence) and `settings` the configuration used.
    New branches go into its helpers, not back into the body."""
    config = configuration(db)
    stamp = now()
    rows = [dict(r) for r in db.execute('''SELECT c.*,i.year,i.theme_name AS theme,i.category_name AS category FROM copy c
        JOIN item i ON i.id=c.item_id WHERE c.archived_at IS NULL ORDER BY c.item_id,c.created_at,c.id''')]
    names = items.labels(db, {(r['item_id'], None) for r in rows})
    for c in rows:
        label = names[c['item_id'], None]
        c.update(color_id=None, items=[], name=label.name, set_num=label.number or str(c['item_id']))
    copies = {r['id']: r for r in rows}
    for copy_id, text in collection.copy_labels(db, list(copies)).items():
        copies[copy_id]['label'] = text
    gap_lines = [g for g in workbench.gaps(db) if g['target'] in ('part', 'figure') and g['copy_id'] in copies]
    pairs = {(c['item_id'], None) for c in rows} | {g['key'] for g in gap_lines}
    market = collection.prices(db, pairs=pairs)
    named = items.labels(db, {g['key'] for g in gap_lines})
    for c in rows:
        c['complete_quote'] = quote(market[c['item_id'], None], c['condition'] or 'used', config, stamp)
    _repair_lines(copies, gap_lines, _loose_pool(db, config), named, market, config, stamp)
    _count_donors(db, copies)
    data = compute(rows, config, stamp)
    for group in ('ranked', 'needs_evidence', 'outside', 'free_repairs'):
        for c in data[group]:
            c['missing_count'] = sum(r['missing'] for r in c['items'])
            c['original_gap'] = sum(r['original_gap'] for r in c['items'])
            c['stock_used'] = sum(r['stock_used'] for r in c['items'])
            c['group'] = group
    decorated = collection.decorate(db, [c for group in ('ranked', 'free_repairs', 'outside', 'needs_evidence') for c in data[group]])
    top_ratio = max((r['ratio'] for r in data['ranked']), default=None)
    for row in decorated:
        row['display_ratio_width'] = float(row['ratio'] / top_ratio * 100) if row['group'] == 'ranked' and top_ratio else None
    # #38: part-out value per copy, one batch for the whole list.
    from . import partout
    values = partout.values(db, [row['id'] for row in decorated])
    for row in decorated:
        row['partout'] = partout.compare(dict(row, comparison_currency=config['bricklink_currency']), values.get(row['id']))
    data['rows'] = decorated
    return data


# ---------- saves, Undo and the export ----------

ENTITY = 'planning'
LATER = 'Item changed · undo the later save first'


def _stored(db, keys):
    """`{key: stored text or None}` for setting keys, in one read, whatever its length: this is the audit's "before", which Undo
    puts back (#1309). Only the reader treats an oversized row as unset."""
    found = dict(db.execute('SELECT key,value FROM setting WHERE key IN (SELECT value FROM json_each(?))', (json.dumps(sorted(keys)),)))
    return {k: found.get(k) for k in keys}


def save(db, action, data):
    """`pin` (`id`, `pinned`: a boolean) sets `copy.pinned`; `settings` (`values`: all five repair settings) writes them to `setting`.
    One audited event each; returns its id."""
    with transaction(db):
        if action == 'pin':
            if type(data.get('pinned')) is not bool:
                raise ValueError('Choose pinned or unpinned')
            copy = db.execute('SELECT id,pinned,archived_at FROM copy WHERE id=?', (str(data.get('id')),)).fetchone()
            if copy is None or copy['archived_at']:
                raise ValueError('Copy is unavailable')
            db.execute('UPDATE copy SET pinned=? WHERE id=?', (int(data['pinned']), copy['id']))
            return audit_returning_id(db, f"{ENTITY}:{copy['id']}", 'pin', [dict(id=copy['id'], pinned=copy['pinned'])], [dict(id=copy['id'], pinned=int(data['pinned']))])
        elif action == 'settings':
            values = data.get('values')
            if not isinstance(values, dict) or set(values) != set(REPAIR_KEYS):
                raise ValueError('Choose all repair settings')
            from .price_settings import MAX_STORED, _stored_value
            after = {}
            for k, v in values.items():
                try:
                    n = Decimal(str(v))
                except InvalidOperation as exc:
                    raise ValueError('Use a non-negative number') from exc
                if not n.is_finite() or n < 0 or (k == 'incomplete_discount_pct' and n > 100) or (k == 'repair_use_loose_stock' and n not in (0, 1)):
                    raise ValueError('Repair setting is out of range')
                if len(str(v)) > MAX_STORED:
                    raise ValueError('Repair setting is out of range')
                try:                                             # the rule the reader applies, so what is saved reads back as saved
                    kept = _stored_value(k, str(v))
                except errors.ValidationFailed as exc:
                    raise ValueError(str(exc)) from None
                except (InvalidOperation, ValueError):
                    raise ValueError('Repair setting is out of range') from None
                after[k] = str(int(kept)) if isinstance(kept, bool) else str(kept)
            before = _stored(db, REPAIR_KEYS)
            db.executemany('INSERT OR REPLACE INTO setting(key,value) VALUES(?,?)', sorted(after.items()))
            return audit_returning_id(db, ENTITY, 'settings', before, after)
        raise ValueError('Unknown planning action')


def _undo_save(db, event, via, actor):
    """Put a pin or the repair settings back. Refused whole when a later save changed them since (undo that one first)."""
    before, after = json.loads(event['old_value']), json.loads(event['new_value'])
    if event['field'] == 'pin':
        current = db.execute('SELECT id,pinned,archived_at FROM copy WHERE id=?', (after[0]['id'],)).fetchone()
        if current is None or current['archived_at'] or current['pinned'] != after[0]['pinned']:
            raise ValueError(LATER)
        db.execute('UPDATE copy SET pinned=? WHERE id=?', (before[0]['pinned'], current['id']))
    else:
        changed = db.execute('''SELECT count(*) FROM json_each(?) j LEFT JOIN setting s ON s.key=j.key
                                WHERE NOT (s.value IS j.value)''', (json.dumps(after),)).fetchone()[0]
        if changed:              # compared in SQL on the raw text, in one read: a long row a pre-1224 save wrote still undoes
            raise ValueError(LATER)
        for key, value in before.items():
            if value is None:
                db.execute('DELETE FROM setting WHERE key=?', (key,))
            else:
                db.execute('INSERT OR REPLACE INTO setting(key,value) VALUES(?,?)', (key, value))
    return undoing.mark_undone(db, event, ENTITY, via=via, actor=actor)


for _field in ('pin', 'settings'):
    undoing.register(ENTITY, _field, _undo_save)


def undo(db, event_id):
    """Undo a pin or a settings save by its event id; a second Undo of the same event does nothing."""
    return undoing.undo_by_origin(db, event_id)


def repair_totals(db, ids):
    """Combined repair quantities `{(item_id, color_id, 'N'|'U'): missing}` for the chosen live copy ids with gaps."""
    if not isinstance(ids, list) or not ids or len(ids) > 2000 or len(set(ids)) != len(ids):
        raise ValueError('Choose copies to export')
    chosen = [r for r in ranking(db)['rows'] if r['id'] in ids]
    if len(chosen) != len(ids):
        raise ValueError('Copy is unavailable')
    total = defaultdict(int)
    for c in chosen:
        for r in c['items']:
            if r['missing']:
                total[r['item_id'], r['color_id'], gaps.CONDITION.get(c['condition'], 'U')] += r['missing']
    return total


def export(db, ids):
    """The BrickLink Wanted List of the chosen copies' repair lines: `dict(xml, lines, skipped)` as `gaps.export`, but the quantity of
    a line is what is still to buy (the gap less the loose stock the repair settings let it use). A copy with no gap is not on the list."""
    return gaps.export_lines(db, repair_totals(db, ids))
