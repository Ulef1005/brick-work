"""#57 Value and gain on the pages: the Value module on a set's detail, the Paid vs value section on Statistics and the insurance report.

The figures are `core.valuation`'s (read its docstrings); this module turns them into the words, money and bar widths the templates print, so a
template never does arithmetic. Everything is rendered on the server: there is no separate fetch, so the frames' loading state cannot occur; the
error state is the page's own answer when the read fails, with Retry as a link that reloads the page."""
from decimal import Decimal
import sqlite3

from flask import request, url_for
from flask_login import login_required

from ..core import valuation
from .formatting import money, plural, short_age, short_date
from .safe_errors import public
from .admin_ops import open_collection as _database
from .views import csv_download, render_no_store, text_error, web_page

PAGE_SIZE = 15                                                         # the shared pager's page (12h)
SHOWN_PHOTOS = 4                                                       # photos in a row's strip; the rest read "n more"
BAR_SCALE = 72                                                         # the longest bar of a list, in percent of its track: the figure sits after the bar
CSV_NAME = 'brickwork-insurance-report.csv'


def amount(m):
    """A money body (`valuation`) as shown: currency first, unspaced, two places."""
    return money(m['amount'], m['currency'], fixed=True)


def text(value, currency):
    """A money string of `paid_vs_value` / `report` as shown."""
    return money(value, currency, fixed=True)


def gain_line(amount_value, percent, currency):
    """`("Gain" | "Loss", "€37.00 · 154%")` for a signed amount (negative = loss): words, no sign, no percent when the price paid rounds to 0.00."""
    value = Decimal(str(amount_value))
    figure = money(abs(value), currency, fixed=True)
    if percent is not None:
        figure += f' · {abs(int(percent))}%'
    return ('Loss' if value < 0 else 'Gain'), figure


# ---- A. the Value module on a set's detail --------------------------------------------------------------------------------------------------------------

def _empty_state(r, key, otherwise):
    """The state of a paid or worth figure that is missing: `no_rate` when a missing rate is the reason, else `otherwise`."""
    # single place, use it rather than writing a copy
    return 'no_rate' if r[f'{key}_reason'] == 'no_rate' else otherwise


def _paid_cell(r):
    """The module's paid row."""
    if r['paid']:
        return dict(state='value', text=amount(r['paid']), mark=short_date(r['purchase_date']) if r['purchase_date'] else '')
    return dict(state=_empty_state(r, 'paid', 'none'), text='', mark='')


def _age(r):
    """The age of a worth; a sum of parts without a date has none to name."""
    return '' if r['worth_source'] == 'parts' and not r['worth_date'] else short_age(r['worth_date'])


def _worth_cell(r):
    """The module's worth row."""
    if r['worth']:
        mark = 'your value' if r['worth_source'] == 'override' else _age(r)
        return dict(state='value', text=amount(r['worth']), mark=mark)
    state = _empty_state(r, 'worth', 'no_quote')
    return dict(state=state, text=NO_WORTH if state == 'no_quote' and r['worth_source'] == 'parts' else '', mark='')


def _source_line(r):
    """The line under the module's rows: its text and whether the quote is stale."""
    parts, stale = [], False
    if r['worth_source'] == 'override':
        parts = ['Your value']
    elif r['worth_source'] == 'parts':
        if r['worth_reason'] == 'no_quote':
            parts = [valuation.NO_SET_PRICE]
        else:
            parts = [valuation.SOURCE_WORDS['parts']]
            if r['worth'] is not None:
                parts.append(valuation.parts_share(r))
                if r['worth_date']:
                    parts.append(short_age(r['worth_date']))
                stale = bool(r['worth_stale'])
    elif r['worth_source'] and r['worth_reason'] != 'no_quote':
        parts = [valuation.SOURCE_WORDS[r['worth_source']]]
        if r['worth_sales'] is not None:
            parts.append(plural(r['worth_sales'], 'sale'))
        if r['worth_date']:
            parts.append(short_age(r['worth_date']))
        if r['worth_discount_pct']:
            parts.append(f"incomplete, {r['worth_discount_pct']}% off")
        deduction = r.get('_deduction')
        if r['worth'] is not None and deduction and (deduction['parts'] or deduction['figures']):
            parts.append(f"missing parts and figures less {money(deduction['parts'] + deduction['figures'], r['currency'], fixed=True)}")
        stale = bool(r['worth_stale'])
    elif r['worth_reason'] == 'no_quote':
        parts = ['New' if r['condition'] == 'new' or r['completeness'] == 'sealed' else 'Used', 'no sales']
    return dict(text=' · '.join(parts), stale=stale)


def _notes(r):
    """The module's notes: a converted figure's rate, a figure with no rate, the lines without a price."""
    notes = []
    for word, key in (('Paid', 'paid'), ('Worth', 'worth')):
        m = r[key]
        if m and m['converted'] and m['original']:
            was = money(m['original']['amount'], m['original']['currency'], fixed=True)
            notes.append(f"{word} {was}, shown as {amount(m)} at the rate of {short_age(m['rate_as_of'])}")
    if r['paid_reason'] == 'no_rate' and r['paid_original']:
        notes.append(f"Paid {money(r['paid_original']['amount'], r['paid_original']['currency'], fixed=True)} · no rate for {r['paid_original']['currency']}, add one in Settings")
    if r['worth_reason'] == 'no_rate':
        notes.append('The value is in a currency with no rate · add one in Settings')
    deduction = r.get('_deduction')
    if r['worth'] is not None and deduction and deduction['unpriced'] and r['worth_source'] != 'override':
        notes.append(f"{plural(len(deduction['unpriced']), 'missing line')} without a price, not taken off")
    return notes


NO_WORTH = 'No worth yet'   # the folded Value header's word for a copy with no worth (#1608); the one place to change it
NO_RATE = 'Needs a rate'    # the folded header when the worth waits on an exchange rate, as the row's "needs a rate"
NOT_LOADED = 'Not loaded'   # the folded header when the value could not be read (the box then says why)


def fold_key(gain, worth):
    """The folded Value header's figure (#1608, frame 158): a gain with its sign (`+€11.18`), a loss with its word and no sign as in the rows (`Loss €5.50`, #57),
    else the worth now, else NO_RATE when the worth waits on a rate, else NO_WORTH; never empty."""
    if gain:
        value = Decimal(str(gain['amount']))
        figure = money(abs(value), gain['currency'], fixed=True)
        return f'Loss {figure}' if value < 0 else '+' + figure
    if worth['state'] == 'value' and worth['text']:
        return worth['text']
    return NO_RATE if worth['state'] == 'no_rate' else NO_WORTH


def module(r, label):
    """The Value module's view of one `valuation.copies` row: `paid` and `worth` (each `state` value / none / no_rate / no_quote, its `text` and its `mark`),
    `gain` (`word`, `figure`) or None, `key` (the folded header's figure, `fold_key`), `source` (the line under the rows, `stale` when the quote is old) and `notes` (a converted figure's rate)."""
    # new branches go into the helpers above, not back into this body
    gain = None
    if r['gain']:
        word, figure = gain_line(r['gain']['amount'], r['gain']['percent'], r['gain']['currency'])
        gain = dict(word=word, figure=figure)
    worth = _worth_cell(r)
    return dict(label=label, paid=_paid_cell(r), worth=worth, gain=gain, key=fold_key(r['gain'], worth), source=_source_line(r), notes=_notes(r))


def detail_module(db, selected):
    """The module for a set detail's selected copy, or None for a loose item, a wish or a copy the valuation does not know. A failed read is an error state."""
    if not selected or selected.get('entity') != 'copy':
        return None
    try:
        rows = valuation.copies(db, [selected['id']])
    except (sqlite3.Error, ValueError):
        return dict(error=True, label=selected.get('label') or 'Set', key=NOT_LOADED)
    row = next((r for r in rows if str(r['id']) == str(selected['id'])), None)
    return module(row, selected.get('label') or 'Set') if row else None


# ---- B. Paid vs value on Statistics --------------------------------------------------------------------------------------------------------------------

def _bars(groups, currency, key='worth'):
    """The rows of a bar list: paid (outline) and worth (solid) on one scale per list, both from zero, the gain written at the end of the row."""
    top = max([Decimal(g['paid']) for g in groups if 'paid' in g] + [Decimal(g['worth']) for g in groups], default=Decimal(0))
    rows = []
    for g in groups:
        worth = Decimal(g['worth'])
        row = dict(label=g['label'], worth=text(g['worth'], currency), worth_width=float(worth / top * BAR_SCALE) if top else 0, paid=None, gain=None)
        if 'paid' in g:
            row['paid'] = text(g['paid'], currency)
            row['paid_width'] = float(Decimal(g['paid']) / top * BAR_SCALE) if top else 0
            word, figure = gain_line(g['gain'], g['percent'], currency)
            row['gain'] = f'{word} {figure}'
        rows.append(row)
    return rows


def _conversion_note(rows, cur):
    """The 'Converted to ...' note over the copies a state actually sums, or None when none of their figures was converted."""
    converted, as_of = valuation._conversion(rows)
    if not converted:
        return None
    paid_in = {}
    for r in rows:
        if r['paid'] and r['paid']['converted']:
            paid_in[r['paid']['original']['currency']] = paid_in.get(r['paid']['original']['currency'], 0) + 1
    note = f"Converted to {cur} at the rates of {short_age(as_of)}"
    if paid_in:
        note += ' · ' + ', '.join((f'{plural(count, "copy", "copies")} paid in {name}' if i == 0 else f'{count} in {name}') for i, (name, count) in enumerate(sorted(paid_in.items())))
    return note


def _no_quotes(out, rows, cur, n):
    """The state with no quote on any copy: the paid total only."""
    out['state'] = 'no_quotes'
    out['title'] = f'No worth yet for {n} {"copy" if n == 1 else "copies"}'
    out['sub'] = 'No sold prices are stored, so gain is hidden'
    paid_all = sum((r['paid']['amount'] for r in rows if r['paid']), Decimal(0))
    out['paid'] = text(paid_all, cur) if any(r['paid'] for r in rows) else None
    if note := _conversion_note([r for r in rows if r['paid']], cur):
        out['notes'].insert(0, note)
    out['update_url'] = url_for('web.bw_admin', page='refresh')


def _worth_only(out, worth_only, cur):
    """The state with no price paid on any copy: the worth total and its themes."""
    out['state'] = 'no_price'
    total = sum((r['worth']['amount'] for r in worth_only), Decimal(0))
    out['worth'] = text(total, cur)
    if note := _conversion_note(worth_only, cur):
        out['notes'].insert(0, note)
    out['title'] = f'Worth {out["worth"]} across {len(worth_only)} {"copy" if len(worth_only) == 1 else "copies"}'
    out['sub'] = 'No copy has a price paid, so there is no gain · used and new sold averages'
    by_theme = {}
    for r in worth_only:
        by_theme[r['theme'] or valuation.NOT_RECORDED] = by_theme.get(r['theme'] or valuation.NOT_RECORDED, Decimal(0)) + r['worth']['amount']
    groups = [dict(label=k, worth=format(v, 'f')) for k, v in sorted(by_theme.items(), key=lambda kv: (-kv[1], kv[0]))]
    out['themes'] = _bars(groups, cur)
    out['foot'] = "Add a price paid in a copy's Edit sheet to compare."


def _filled(out, stats, rows, cur, n):
    """The state with comparable copies: `few` under the minimum, else paid, worth, gain and the bar lists."""
    if note := _conversion_note(valuation._comparable(rows), cur):         # the same copies as the totals
        out['notes'].insert(0, note)
    if not stats['enough']:
        out['state'] = 'few'
        out['few'] = f"Paid against value needs {valuation.MIN_COMPARABLE} copies with a price paid and a quote. You have {stats['comparable_copies']}."
        return
    out['paid'], out['worth'] = text(stats['paid'], cur), text(stats['worth'], cur)
    word, figure = gain_line(stats['gain'], stats['percent'], cur)
    out['gain'], out['gain_word'], out['gain_figure'] = f'{word} {figure}', word, figure
    out['title'] = f'Worth {out["worth"]} against {out["paid"]} paid'
    out['sub'] = f'{out["gain"]} · used and new sold averages'
    out['themes'] = _bars(stats['by_theme'], cur)
    out['years'] = _bars(stats['by_year'], cur)
    if 0 < stats['without_quote'] < n:
        out['notes'].append(f"{plural(stats['without_quote'], 'copy', 'copies')} {'has' if stats['without_quote'] == 1 else 'have'} no sales · left out of the totals")
    out['foot'] = f"Gain compares the {stats['comparable_copies']} copies with a price paid · amounts in {cur}"


def paid_vs_value(db):
    """The Statistics section as a dict for `_bw_paid_vs_value.html`, or None when there is nothing to show (no copy) or the read failed (`error`).

    `state`: `filled`, `few` (under three comparable copies), `no_price` (no copy has a price paid, worth only) or `no_quotes` (no copy has a quote)."""
    # new branches go into the state builders above, not back into this body
    try:
        rows = valuation.copies(db)
        stats = valuation.paid_vs_value(db, rows)
    except (sqlite3.Error, ValueError):
        return dict(state='error')
    if not rows:
        return None
    cur, n = stats['currency'], stats['copies']
    out = dict(currency=cur, copies=n, comparable=stats['comparable_copies'], unpaid=stats['without_price_paid'], insurance_url=url_for('web.bw_insurance_report'),
               rates=url_for('web.bw_admin', page='settings'), notes=[], paid=None, worth=None, gain=None, title='', sub='', themes=[], years=[], foot='', state='filled')
    if stats['without_rate']:
        out['notes'].append(f"{plural(stats['without_rate'], 'copy', 'copies')} {'needs' if stats['without_rate'] == 1 else 'need'} a rate · left out of the totals")
    worth_only = [r for r in rows if r['worth'] is not None and r['paid_reason'] == 'no_price_paid']
    if stats['without_quote'] == n:
        _no_quotes(out, rows, cur, n)
    elif stats['without_price_paid'] == n and worth_only:
        _worth_only(out, worth_only, cur)
    else:
        _filled(out, stats, rows, cur, n)
    return out


# ---- C. the insurance report ----------------------------------------------------------------------------------------------------------------------------

def _row(r):
    """One report row as shown (the screen and the print table share it)."""
    paid, worth = r['paid'], r['worth']
    if paid:
        paid_cell = dict(state='value', text=text(paid['amount'], paid['currency']),
                         small=f"paid {money(paid['original']['amount'], paid['original']['currency'], fixed=True)}" if paid['converted'] else '')
    else:
        paid_cell = dict(state=_empty_state(r, 'paid', 'none'), text='', small='')
    if worth:
        source = 'Your value' if r['worth_source'] == 'override' else valuation.SOURCE_WORDS.get(r['worth_source'], '')
        mark = '' if r['worth_source'] == 'override' else _age(r)
        original = worth['original'] if worth['converted'] else None
        worth_cell = dict(state='value', text=text(worth['amount'], worth['currency']), mark=mark, source=source, stale=bool(r['worth_stale']),
                          small=f"{money(original['amount'], original['currency'], fixed=True)} converted" if original else '')
    else:
        source = valuation.SOURCE_WORDS['parts'] if r['worth_source'] == 'parts' and r['worth_reason'] == 'no_rate' else ''
        worth_cell = dict(state=_empty_state(r, 'worth', 'no_quote'), text='', mark='', source=source, stale=False, small='')
    urls = [url_for('web.bw_image', image_id=p) for p in r['photo_ids']]
    return dict(number=r['number'], name=r['name'] or '—', year=r['year'] if r['year'] is not None else '—', condition=(r['condition'] or '').capitalize() or '—',
                completeness=(r['completeness'] or '').capitalize() or '—', purchased=short_date(r['purchase_date']) if r['purchase_date'] else '—',
                paid=paid_cell, worth=worth_cell, photos=urls[:SHOWN_PHOTOS], more=max(0, len(urls) - SHOWN_PHOTOS))


def _verb(count, one, many):
    """The verb that agrees with a count: `one` for 1, else `many`."""
    # single place, use it rather than writing a copy
    return one if count == 1 else many


def _header(data, rows, paid=True):
    # new clauses go into the list below, not into string pieces
    h = data['header']
    n, c, wp = h['copies'], h['comparable_copies'], h['without_price_paid']
    rate = h['without_rate']                                           # a figure that needs a missing rate: in no total, whichever side it is on
    unworthy = sum(1 for r in data['rows'] if r['paid'] and not r['worth'] and r['worth_reason'] != 'no_rate')
    clauses = []                                                        # with `price` off there is no paid total to explain
    if paid:
        clauses.append(f'Totals count the {plural(c, "copy", "copies")} with a price paid' + (' and a worth' if unworthy or rate else ''))
    if wp:
        clauses.append(f'{plural(wp, "copy", "copies")} {_verb(wp, "has", "have")} no price paid and {_verb(wp, "is", "are")} listed without one')
    if unworthy:
        clauses.append(f'{plural(unworthy, "copy", "copies")} {_verb(unworthy, "has", "have")} no worth and {_verb(unworthy, "is", "are")} listed without one')
    if rate:
        clauses.append(f'{plural(rate, "copy", "copies")} {_verb(rate, "needs", "need")} a rate and {_verb(rate, "is", "are")} listed without a total')
    foot = ' · '.join(clauses)
    return dict(generated=short_date(h['generated']), copies=n, copies_word=plural(n, 'copy', 'copies'),
                paid=text(h['paid'], h['currency']) if h['paid'] is not None else '—', worth=text(h['worth'], h['currency']) if h['worth'] is not None else '—',
                foot=foot, comparable=c)


def _page_items(page, pages):
    """Page numbers as the shared pager shows them: first, last and the current page with its neighbours; a single skipped page shows as its number."""
    wanted = sorted({n for n in (1, page - 1, page, page + 1, pages) if 1 <= n <= pages})
    items = []
    for i, n in enumerate(wanted):
        if i:
            gap = n - wanted[i - 1]
            if gap == 2:
                items.append(n - 1)
            elif gap > 2:
                items.append(None)
        items.append(n)
    return items


def pager(total, page, size, link):
    """The shared pager's dict for a list of `total` rows: `page` as asked (clamped, 1 when not a number), `link(n)` is the caller's URL for page n."""
    # single place, use it rather than writing a copy
    pages = max(1, -(-total // size))
    try:
        page = min(max(1, int(page)), pages)
    except ValueError:
        page = 1
    return dict(page=page, pages=pages, total=total, first=(page - 1) * size + 1 if total else 0, last=min(total, page * size),
                prev=link(page - 1) if page > 1 else None, next=link(page + 1) if page < pages else None,
                items=[dict(n=n, url=link(n) if n else None) for n in _page_items(page, pages)])


def _report():
    with _database(read_only=True) as db:
        return valuation.report(db)


@web_page.get('/manage/insurance-report')
@login_required
def bw_insurance_report():
    """The insurance report: the screen (15 rows a page, the shared pager) or, with `?print=1`, the print view with every copy."""
    printing = request.args.get('print') == '1'
    paid = request.args.get('price') != '0'           # the Export page's unticked 'Purchase price where known' (#523)
    error, data, header, rows = None, None, None, []
    try:
        data = _report()
        header, rows = _header(data, data['rows'], paid), [_row(r) for r in data['rows']]
    except (sqlite3.Error, OSError, ValueError) as exc:
        error = public(exc, 'Brick Work database is not available · try again')
    shown = rows
    if not printing and rows:
        paging = pager(len(rows), request.args.get('page', 1), PAGE_SIZE, lambda n: url_for('web.bw_insurance_report', **({'page': n} if n > 1 else {})))
        shown = rows[(paging['page'] - 1) * PAGE_SIZE:paging['page'] * PAGE_SIZE]
    else:
        paging = None
    template = 'web/toni/web/bw_insurance_print.html' if printing else 'web/toni/web/bw_insurance_report.html'
    return render_no_store(template, title='Insurance report', error=error, header=header, rows=shown, pager=paging, paid=paid,
        total=len(rows), print_url=url_for('web.bw_insurance_report', print=1),
        csv_url=url_for('web.bw_insurance_csv', **({} if paid else {'price': '0'})),
        back_url=url_for('web.bw_admin', page='statistics'), add_url=url_for('web.bw_add'))


@web_page.get('/manage/insurance-report.csv')
@login_required
def bw_insurance_csv():
    """The report's CSV: every copy (the API's `GET /export/insurance.csv`, the same file name). With `price=0`
    the two paid columns and the paid notes in Remarks are left out by the Export page's own reader, so the two downloads agree."""
    from ..core import export_page
    price = request.args.get('price') != '0'
    try:
        with _database(read_only=True) as db:
            body = valuation.report_csv(db) if price else export_page._insurance(db, False)['content'].decode('utf-8')
    except (sqlite3.Error, OSError, ValueError) as exc:
        return text_error(exc, 'Could not build the report · try again', 400)
    return csv_download(body, CSV_NAME)
