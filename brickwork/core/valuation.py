"""Value and gain per copy, the Statistics figures and the insurance report (#57), on the 4.0 store.

A copy's **price paid** is its `purchase_price`; a null or zero price is "no price paid". Its **worth** is the copy's own `current_value`
(source `override`, "Your value") or else the current used or new sold average of the set for the copy's condition and completeness: new for a
new or sealed copy, used for any other. A copy with a part check (`deductions.checked`) has the priced missing parts and figures taken off, line by line, as the Sell card
does (#53). Both use the same per-line deductions, but the Sell card additionally raises its asking price to the part-out floor. Worth now
honours the owner's own estimate and applies no floor, so the two can differ; any other copy with a gap has the flat discount the set detail applies (`incomplete_discount_pct`; a missing or damaged line, or one with lent pieces, not the completeness label). Lent pieces
(#1821) come off a checked copy line by line like the missing ones, and the completeness is the shown one (`completeness.shown_sql`). The quote
is the one the Prices card shows (the unvoided observations, then `collection_prices.choose` by source priority, sold first and freshness) and is stale by the
same rule (`decorate_prices`: older than the source's `max_age_days`). A stale quote still counts, marked.

Everything is in the display currency with the rate and its date when a conversion happened (#39). A missing rate makes that figure None
with a reason, never a guess, and never two currencies in one figure. **Gain** is worth minus price paid, in data a negative number for a
loss, and the percent of the price paid as a whole number. The totals count only the copies that have both a price paid and a worth, so the
gain compares like with like; the others are counted apart.

A custom set has no set price: a copy of one without an own value is worth the sum of its present pieces, each at the sold average for the
copy's condition (source `parts`); pieces without a price are not in the sum, and the share that has one is told with it.

Batched: a fixed number of queries for any number of copies (labels, copies, prices, gaps, rates, settings and, for the report, photos).
"""
from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import io
import json

from . import collection, collection_prices, completeness, csv_safe, deductions, items, lending, partout, planning
from . import currency as fx
from .gaps import figure_gap_sql, part_gap_sql, set_line_sql
from .known_secrets import known_secrets
from .listing import number_key
from .retail import display_currency
from .sources.base import now

CENT = Decimal('0.01')
SOURCE_WORDS = {'override': 'Your value', 'used': 'Used sold average', 'new': 'New sold average', 'parts': 'Sum of its parts'}
NO_SET_PRICE = 'A custom set has no set price.'
MIN_COMPARABLE = 3                                                     # "Charts need more data" under this many comparable copies
NOT_RECORDED = 'Not recorded'


def _decimal(value):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return amount if amount.is_finite() else None


def _cents(amount):
    return amount.quantize(CENT, ROUND_HALF_UP)


def _text(amount):
    return format(amount, 'f')


def _percent(gain, paid):
    """Whole percent of the price paid, half away from zero (so a gain and a loss of the same size round alike); None when the price paid is 0.00."""
    if not paid:
        return None                                                    # a price paid that rounds to 0.00 after conversion: the amount stands, no percent
    share = abs(gain) / paid * 100
    whole = int(share.quantize(Decimal(1), ROUND_HALF_UP))
    return -whole if gain < 0 else whole


def _natural(number):
    return number_key(number)


def _money(amount, currency, display, table):
    """`(money body, error)` of an amount recorded in `currency`, as the display currency. The body carries the amount as shown, its currency,
    whether it was converted, the rate and its date, and the amount as recorded; the error is `no_rate` when there is no rate for it."""
    shown = fx.convert(amount, currency, display, table)
    if shown is None:
        return None, 'no_rate'
    converted = shown['converted']
    return dict(amount=_cents(shown['amount']), currency=display, converted=converted, rate=shown['rate'] if converted else None,
                rate_as_of=shown['as_of'] if converted else None,
                original=dict(amount=_cents(amount), currency=currency.upper()) if converted else None), None


def _body(money):
    """The JSON shape of a money body: strings for the numbers."""
    if money is None:
        return None
    return dict(money, amount=_text(money['amount']), rate=None if money['rate'] is None else _text(money['rate']),
                original=None if money['original'] is None else dict(money['original'], amount=_text(money['original']['amount'])))


def _quotes(db, copies):
    """`{(item id, wanted condition): choice}` of the sold averages the set detail's Prices card would pick for these copies' sets, in one query.

    The card's way: the unvoided observations newest first (`decorate_prices`, so the stale mark is the card's), then `condition_rows`' choice
    (`choose` by source priority, sold before listings, freshest), falling back to the current quote of a price with no recorded condition. On
    top of that: only a sold guide, not with box, no error, a currency and a positive price count."""
    ids = sorted({c['item_id'] for c in copies})
    if not ids:
        return {}
    current = {r[0] for r in db.execute('SELECT observation_id FROM price_current WHERE color_id IS NULL AND item_id IN (SELECT value FROM json_each(?))', (json.dumps(ids),))}
    records = planning.observations(db, 'o.color_id IS NULL AND o.voided_at IS NULL AND o.item_id IN (SELECT value FROM json_each(?))', (json.dumps(ids),))
    by_item = defaultdict(list)
    for q in records:
        price = _decimal(q['price'])
        if q['guide'] == 'sold' and q.get('slot') != 'boxed' and not q.get('error') and q.get('currency') and price is not None and price > 0:
            by_item[q['item_id']].append(dict(q, amount=price))
    priority = collection_prices.priority(db)
    found = {}
    for item_id, condition in {(c['item_id'], c['condition_wanted']) for c in copies}:
        rows = by_item.get(item_id, [])
        found[item_id, condition] = collection_prices.choose(rows, 'set', priority, condition, prefer_sold=True) or collection_prices.choose(
            [r for r in rows if r['id'] in current and r['condition'] not in ('used', 'new')], 'set', priority, prefer_sold=True)
    return found


def _net(worth, deduction, quote, table):
    """The money body `worth` (the average) with a checked copy's deductions taken off: the amount is the Sell card's (the average less the
    deductions, in whole cents). A converted figure keeps its rate and shows the amount as recorded less the deductions in that currency. When all sums are zero, `worth` stands unchanged."""
    if not deduction['parts'] and not deduction['figures'] and not deduction.get('lent'):      # nothing to take off: the quote stands, as recorded
        return worth
    body = dict(worth, amount=deductions.net(worth['amount'], deduction))
    if body['converted']:
        back = fx.convert(body['amount'], worth['currency'], quote['currency'], table)   # the net figure back in the quote's currency
        original = back['amount'] if back else body['amount'] / body['rate']
        body['original'] = dict(body['original'], amount=_cents(original))
    return body


def _gaps(db, copy_ids):
    """The ids of the copies with a gap, by the rule of the set detail (#123): a part line (spares and a figure's own parts are none) that is
    missing, damaged or has lent pieces (#1821), or a figure line that is missing, not retired. One query for all."""
    packed = json.dumps(list(copy_ids))
    return {r[0] for r in db.execute(f"""SELECT copy_id FROM copy_part WHERE retired_at IS NULL AND {part_gap_sql()}
        AND copy_id IN (SELECT value FROM json_each(?)) UNION SELECT copy_id FROM copy_figure WHERE retired_at IS NULL AND {figure_gap_sql()}
        AND copy_id IN (SELECT value FROM json_each(?)) UNION SELECT copy_id FROM copy_part p WHERE retired_at IS NULL AND {set_line_sql()}
        AND {lending.lent_sql('p')}>0 AND copy_id IN (SELECT value FROM json_each(?))""", (packed, packed, packed))}


def _paid(c, display, table):
    """`(paid, reason, has_paid, paid_amount)` of one copy: the price paid as a money body in the display currency, or None with the reason."""
    paid_amount = _decimal(c['purchase_price'])
    has_paid = paid_amount is not None and paid_amount != 0 and bool(c['purchase_currency'])
    paid, paid_reason = None, 'no_price_paid'
    if has_paid:
        paid, paid_reason = _money(paid_amount, c['purchase_currency'], display, table)
    return paid, paid_reason, has_paid, paid_amount


def parts_share(r):
    """The sentence on how many pieces of a copy row (or its JSON body) worth the sum of its parts have a price, or None when none has."""
    priced = r.get('worth_parts_priced')
    if not priced:
        return None
    return f"Prices for {max(1, priced * 100 // r['worth_parts'])} % of its parts"


def _own_value(c):
    """The copy's own value as a Decimal, or None unless it has both an amount and a currency."""
    return _decimal(c['current_value']) if c['current_value_currency'] else None


def _part_sum(lines, currencies, quotes, display, table):
    """The worth values of one copy from its `(item, colour, present)` lines and the quotes of its condition."""
    sums, used = defaultdict(Decimal), []
    pieces = priced = 0
    unrated = False
    for item_id, colour, present in lines:
        pieces += present
        found = [q for q in (quotes[currency].get((item_id, colour)) for currency in currencies)
                 if q and q['guide'] == 'sold' and Decimal(str(q['price'])) > 0]      # as for a set: an asking price is no worth
        quote = next((q for q in found if _money(Decimal(str(q['price'])), q['currency'], display, table)[0] is not None), None)
        if quote is None:
            unrated = unrated or bool(found)
            continue
        sums[quote['currency']] += Decimal(str(quote['price'])) * present
        used.append(quote)
        priced += present
    w = dict(worth=None, worth_reason='no_rate' if unrated else 'no_quote', worth_source='parts', worth_date=None, worth_stale=False,
             worth_parts_priced=priced, worth_parts=pieces)
    if not used:
        return w
    money = [_money(amount, currency, display, table)[0] for currency, amount in sums.items()]
    worth = money[0]
    if len(money) > 1:                                                 # several currencies: there is no one rate or recorded amount
        worth = dict(amount=sum(m['amount'] for m in money), currency=display, converted=True, rate=None,
                     rate_as_of=min((m['rate_as_of'] for m in money if m['rate_as_of']), default=None), original=None)
    observed = min((q['observed_at'] for q in used if q.get('observed_at')), default=None)
    w.update(worth=worth, worth_reason=None, worth_date=observed[:10] if observed else None, worth_stale=any(q.get('stale') for q in used))
    return w


def _part_sums(db, rows, display, table):
    """`{copy id: worth values}` of custom set copies without an own value (rows with `id` and `condition_wanted`): the pieces present, each at
    the quote for the copy's condition. A fixed number of queries for any number of copies and lines."""
    if not rows:
        return {}
    lines = partout._present_lines(db, [c['id'] for c in rows])
    quotes = {}
    for condition in {c['condition_wanted'] for c in rows}:
        scope = {(item_id, colour) for c in rows if c['condition_wanted'] == condition for item_id, colour, _ in lines.get(c['id'], [])}
        quotes[condition] = partout._currency_quotes(db, scope, condition)
    return {c['id']: _part_sum(lines.get(c['id'], []), *quotes[c['condition_wanted']], display, table) for c in rows}


def _worth(c, quote, checked, per_line, gaps, discount, display, table, part_sum):
    """The worth values of one copy as a dict: the copy's own value wins, then the sum of its parts (a custom set), else the quote less
    deductions or the incomplete-set discount."""
    w = dict(worth=None, worth_reason='no_quote', worth_source=None, worth_date=None, worth_stale=False, worth_sales=None,
             worth_price_source=None, worth_discount_pct=None, worth_parts_priced=None, worth_parts=None, _deduction=None)
    override = _own_value(c)
    if override is not None:
        w['worth'], w['worth_reason'] = _money(override, c['current_value_currency'], display, table)
        w['worth_source'] = 'override'
    elif part_sum is not None:
        w.update(part_sum)
    elif quote:
        amount = quote['amount']
        if c['id'] in checked:
            if c['id'] in per_line:                            # a part check: the priced missing lines come off, one by one (#53)
                found = deductions.shown(per_line[c['id']], display, table)
                w['_deduction'] = None if found is None else deductions.totals(found)
                if found is None:
                    amount = None
        elif c['id'] in gaps and discount:
            amount, w['worth_discount_pct'] = amount * (100 - discount) / 100, int(discount) if discount == int(discount) else float(discount)
        w['worth'], w['worth_reason'] = (None, 'no_rate') if amount is None else _money(amount, quote['currency'], display, table)
        if w['worth'] is not None and w['_deduction'] is not None:
            w['worth'] = _net(w['worth'], w['_deduction'], quote, table)
        w.update(worth_source=c['condition_wanted'], worth_date=(quote['observed_at'] or '')[:10] or None, worth_stale=bool(quote['stale']),
                 worth_sales=quote.get('sold'), worth_price_source=quote['source'])
    return w


def copies(db, copy_ids=None):
    """One row per live copy (only those in `copy_ids` when given: the set detail asks for its own copy), in set-number order (numbers compared as numbers, then the copy's creation), as a list of dicts:

    `id`, `item_id`, `number` (the set number, e.g. `7286-1`), `name`, `year`, `theme`, `condition`, `completeness`, `purchase_date`,
    `currency` (the display currency),
    `paid_original` (`{amount, currency}` as recorded, or None), `paid` (a money body, below, or None) and `paid_reason`
    (None, `no_price_paid` or `no_rate`),
    `worth` (a money body or None) and `worth_reason` (None, `no_quote` or `no_rate`), `worth_source` (`override`, `used`, `new`, `parts` or None),
    `worth_date` (the quote's day `YYYY-MM-DD`; None for an override; for `parts` the day of the oldest quote in the sum, None without one),
    `worth_stale` (bool; never for an override; for `parts` any quote in the sum is stale), `worth_sales` (the
    number of sales behind the quote, or None), `worth_price_source` (the price source, e.g. `bricklink`, or None) and `worth_discount_pct`
    (the incomplete-set discount applied to the quote, or None),
    `worth_parts_priced` and `worth_parts` (for `parts`: the pieces with a price and all pieces present; else None),
    `gain` (`{amount, percent, currency}`, worth minus paid, negative for a loss, or None when either is None; `percent` is None when the price paid is 0.00 after conversion).

    Private keys (`_deduction`: the line-by-line deductions of a checked copy, in the display currency, or None) stay out of every JSON body.

    A money body is `{amount: Decimal (2 places), currency: display currency, converted: bool, rate: Decimal or None, rate_as_of: day or
    None, original: {amount, currency} as recorded, or None unless converted; also None for a sum of several currencies}`."""
    # New branches go into _paid and _worth, not back into this body.
    packed = None if copy_ids is None else json.dumps(list(copy_ids))
    rows = [dict(r) for r in db.execute(f'''SELECT c.id, c.item_id, c.condition, {completeness.shown_sql('c')} AS completeness, c.purchase_date, c.purchase_price, c.purchase_currency,
            c.current_value, c.current_value_currency, c.created_at, i.year,
            coalesce((SELECT value FROM item_property p WHERE p.item_id=c.item_id AND p.key='theme' AND p.source='brickset'
                      ORDER BY p.fetched_at DESC LIMIT 1), i.theme_name) AS theme
            FROM copy c JOIN item i ON i.id=c.item_id WHERE c.archived_at IS NULL
            AND (? IS NULL OR c.id IN (SELECT value FROM json_each(?)))''', (packed, packed))]
    if not rows:
        return []
    labels = items.labels(db, {(c['item_id'], None) for c in rows})
    display, table, config = display_currency(db), collection.exchange_rates(db), planning.configuration(db)
    discount = config['incomplete_discount_pct']
    for c in rows:
        c['condition_wanted'] = 'new' if c['condition'] == 'new' or c['completeness'] == 'sealed' else 'used'
    quotes, gaps = _quotes(db, rows), _gaps(db, [c['id'] for c in rows])
    checked = deductions.checked(db, rows)
    per_line = deductions.lines(db, [c['id'] for c in rows if c['id'] in checked and c['id'] in gaps], now())
    custom = {key for key, label in labels.items() if label.source == items.CUSTOM}
    part_sums = _part_sums(db, [c for c in rows if (c['item_id'], None) in custom and _own_value(c) is None], display, table)
    out = []
    for c in rows:
        label = labels.get((c['item_id'], None))
        number = (label.number if label else None) or str(c['item_id'])
        paid, paid_reason, has_paid, paid_amount = _paid(c, display, table)
        w = _worth(c, quotes.get((c['item_id'], c['condition_wanted'])), checked, per_line, gaps, discount, display, table, part_sums.get(c['id']))
        gain = None
        if paid is not None and w['worth'] is not None:
            difference = w['worth']['amount'] - paid['amount']
            gain = dict(amount=difference, percent=_percent(difference, paid['amount']), currency=display)
        out.append(dict(
            id=c['id'], item_id=c['item_id'], number=number, name=(label.name if label else None) or '', year=c['year'], theme=c['theme'] or '',
            condition=c['condition'], completeness=c['completeness'], purchase_date=c['purchase_date'], currency=display,
            paid_original=dict(amount=_cents(paid_amount), currency=c['purchase_currency'].upper()) if has_paid else None, paid=paid, paid_reason=paid_reason,
            worth=w['worth'], worth_reason=w['worth_reason'], worth_source=w['worth_source'], worth_date=w['worth_date'],
            worth_stale=w['worth_stale'], worth_sales=w['worth_sales'], worth_price_source=w['worth_price_source'],
            worth_discount_pct=w['worth_discount_pct'], worth_parts_priced=w['worth_parts_priced'], worth_parts=w['worth_parts'],
            gain=gain, _deduction=w['_deduction'],
            _order=(_natural(number), c['created_at'] or '', c['id'])))
    out.sort(key=lambda r: r.pop('_order'))
    return out


def _comparable(rows):
    return [r for r in rows if r['paid'] is not None and r['worth'] is not None]


def _sum(rows):
    paid = sum((r['paid']['amount'] for r in rows), Decimal(0))
    worth = sum((r['worth']['amount'] for r in rows), Decimal(0))
    gain = worth - paid
    return dict(paid=paid, worth=worth, gain=gain, percent=_percent(gain, paid) if paid else None, copies=len(rows))


def _counts(rows):
    return dict(without_price_paid=sum(r['paid_reason'] == 'no_price_paid' for r in rows),
                without_quote=sum(r['worth_reason'] == 'no_quote' for r in rows),
                without_rate=sum('no_rate' in (r['paid_reason'], r['worth_reason']) for r in rows))


def _conversion(rows):
    """`(converted, rates_as_of)`: whether any figure behind the totals was converted, and the oldest rate date among them."""
    figures = [m for r in rows for m in (r['paid'], r['worth']) if m is not None and m['converted']]
    dates = [m['rate_as_of'] for m in figures if m['rate_as_of']]
    return bool(figures), min(dates) if dates else None


def _group(rows, label_of):
    groups = defaultdict(list)
    for r in rows:
        groups[label_of(r)].append(r)
    return [dict(label=label, **_sum(group)) for label, group in groups.items()]


def _row_body(row):
    row = {k: v for k, v in row.items() if not k.startswith('_')}
    return dict(row, paid=_body(row['paid']), worth=_body(row['worth']),
                paid_original=None if row['paid_original'] is None else dict(row['paid_original'], amount=_text(row['paid_original']['amount'])),
                gain=None if row['gain'] is None else dict(row['gain'], amount=_text(row['gain']['amount'])))


def _total_body(total):
    return dict(label=total.get('label'), paid=_text(total['paid']), worth=_text(total['worth']), gain=_text(total['gain']), percent=total['percent'], copies=total['copies'])


def paid_vs_value(db, rows=None):
    """The Statistics figures (5c), in the display currency, as strings for money. `rows` are `copies(db)` when the caller has them.

    `currency`; `copies` (live copies); `comparable_copies` (price paid and a worth: the only copies in the totals; the frames say "Charts
    need more data" when it is under 3, `enough` says so); `paid`, `worth`, `gain` (negative for a loss), `percent` (of the price paid), all
    over the comparable copies and None when there are none; `without_price_paid`, `without_quote` and `without_rate` (copies counted apart:
    no price paid, no quote at all, a figure that needs a missing rate); `worth_without_price_paid` (the worth of the copies with a worth
    and no price paid, never in the totals); `converted` and `rates_as_of` (any figure converted, and the oldest rate date used);
    `by_theme` and `by_year`: lists of `{label, paid, worth, gain, percent, copies}` over the comparable copies, themes by price paid
    (largest first), years ascending with `Not recorded` last."""
    rows = copies(db) if rows is None else rows
    comparable = _comparable(rows)
    total = _sum(comparable) if comparable else None
    unpaid = [r for r in rows if r['paid_reason'] == 'no_price_paid' and r['worth'] is not None]
    converted, as_of = _conversion(comparable)
    themes = sorted(_group(comparable, lambda r: r['theme'] or NOT_RECORDED), key=lambda g: (-g['paid'], g['label']))
    years = sorted(_group(comparable, lambda r: (r['purchase_date'] or '')[:4] or NOT_RECORDED), key=lambda g: (g['label'] == NOT_RECORDED, g['label']))
    return dict(currency=display_currency(db), copies=len(rows), comparable_copies=len(comparable), enough=len(comparable) >= MIN_COMPARABLE,
                paid=None if total is None else _text(total['paid']), worth=None if total is None else _text(total['worth']),
                gain=None if total is None else _text(total['gain']), percent=None if total is None else total['percent'],
                **_counts(rows), worth_without_price_paid=_text(sum((r['worth']['amount'] for r in unpaid), Decimal(0))) if unpaid else None,
                converted=converted, rates_as_of=as_of,
                by_theme=[_total_body(g) for g in themes], by_year=[_total_body(g) for g in years])


def valuation(db):
    """`{'copies': [copy rows as JSON bodies], 'statistics': paid_vs_value}`, both from one read of the copies."""
    rows = copies(db)
    return dict(copies=[_row_body(r) for r in rows], statistics=paid_vs_value(db, rows))


def photos(db, copy_ids):
    """`{copy id: [photo ids]}` of the copies' own live photos in creation order (never the set's cover), one query."""
    found = defaultdict(list)
    ids = list(copy_ids)
    if ids:
        for r in db.execute('SELECT id, copy_id FROM photo WHERE archived_at IS NULL AND copy_id IN (SELECT value FROM json_each(?)) ORDER BY created_at, id', (json.dumps(ids),)):
            found[r['copy_id']].append(r['id'])
    return found


def report(db):
    """The insurance report: `{'header': {...}, 'rows': [...]}`. Rows are every live copy in set-number order, as `copies(db)` (money as strings,
    see `valuation`) plus `photo_ids` (the copy's own photos).

    The header: `generated` (today, `YYYY-MM-DD`), `currency`, `copies` (all live copies), `paid` and `worth` (over the copies with a price
    paid and a worth, the same figures as `paid_vs_value`), `gain`, `percent`, `comparable_copies`, the counts `without_price_paid`,
    `without_quote` and `without_rate` (for the footnote), `converted` and `rates_as_of`."""
    rows = copies(db)
    own = photos(db, [r['id'] for r in rows])
    stats = paid_vs_value(db, rows)
    header = dict(generated=now().date().isoformat(), currency=stats['currency'], copies=stats['copies'], paid=stats['paid'], worth=stats['worth'],
                  gain=stats['gain'], percent=stats['percent'], comparable_copies=stats['comparable_copies'], without_price_paid=stats['without_price_paid'],
                  without_quote=stats['without_quote'], without_rate=stats['without_rate'], converted=stats['converted'], rates_as_of=stats['rates_as_of'])
    return dict(header=header, rows=[dict(_row_body(r), photo_ids=own.get(r['id'], [])) for r in rows])


COLUMNS = ['Set number', 'Name', 'Year', 'Condition', 'Completeness', 'Purchase date', 'Price paid', 'Price paid currency', 'Current value',
           'Current value currency', 'Value source', 'Value date', 'Photos', 'Remarks']


def _remarks(r, with_paid=True):
    """The Remarks cell of a report row (a body of `report`): why a figure is missing, what was converted, an old quote, a discount."""
    notes = []

    def converted(label, money):
        return (f"{label} {money['original']['currency']} {money['original']['amount']}, converted at {money['rate']}"
                + (f" ({money['rate_as_of']})" if money['rate_as_of'] else ''))
    if not with_paid:                              # the report without what you paid: no paid amount in the remarks either (#523)
        pass
    elif r['paid_reason'] == 'no_price_paid':
        notes.append('No price paid')
    elif r['paid_reason'] == 'no_rate':
        notes.append(f"No rate for the price paid ({r['paid_original']['currency']} {r['paid_original']['amount']})")
    elif r['paid']['converted']:
        notes.append(converted('Paid', r['paid']))
    if r['worth_reason'] == 'no_quote':
        notes.append(NO_SET_PRICE if r['worth_source'] == 'parts' else 'No sales')
    elif r['worth_reason'] == 'no_rate':
        notes.append('No rate for the value')
    elif r['worth']['converted'] and r['worth']['original'] is not None:
        notes.append(converted('Value', r['worth']))
    if share := parts_share(r):
        notes.append(share)
    if r['worth_stale']:
        notes.append('Old quote')
    if r['worth_discount_pct']:
        notes.append(f"Incomplete set, {r['worth_discount_pct']} % off the complete quote")
    return '; '.join(notes)


def report_csv(db, data=None, with_paid=True):
    """The report as CSV text, one row per live copy (the same rows and order as `report`), made safe for a spreadsheet (`csv_safe`). Money is in
    the display currency; a figure that could not be given is empty and the Remarks column says why. `data` is `report(db)` when the caller has it;
    `with_paid=False` leaves the paid notes out of Remarks (the Export page's unticked price, #523)."""
    data = report(db) if data is None else data
    stream = io.StringIO(newline='')
    out = csv_safe.writer(stream)
    out.writerow(COLUMNS)
    secrets = known_secrets(db)
    for r in data['rows']:
        paid, worth = r['paid'], r['worth']
        sourced = worth or r['worth_source'] == 'parts' and r['worth_reason'] == 'no_rate'
        cells = [r['number'], r['name'], '' if r['year'] is None else r['year'], (r['condition'] or '').capitalize(), (r['completeness'] or '').capitalize(),
                 r['purchase_date'] or '', paid['amount'] if paid else '', paid['currency'] if paid else '', worth['amount'] if worth else '',
                 worth['currency'] if worth else '', SOURCE_WORDS.get(r['worth_source'], '') if sourced else '', r['worth_date'] or '',
                 len(r['photo_ids']), _remarks(r, with_paid)]
        out.writerow(csv_safe.checked(cells, COLUMNS, secrets, mask=(1,)))            # no unidentified flag here: mask the name
    return stream.getvalue()
