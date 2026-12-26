"""Order export on the 4.0 store (#44, M.8h): one row per saved order line, or one summary row per order, as CSV.

Totals are never summed across currencies. BrickLink's shipping, insurance and fees are not stored
separately (only the order's grand total in `purchase_order.cost`), so the summary shows the grand total and
the difference to the line totals as "Other costs" rather than inventing a split. The summary lists only orders with saved lines: an
undone order and a draft never reviewed have none (#155).

A line is named the way BrickLink names it (type letter, number, colour number: `items.label(...).bricklink`), the colour by its
Brick Work name. A saved line always has an item; a draft's lines are not exported.
"""
from . import csv_safe, items
from .retail import _amount
from decimal import Decimal
import io
import re

LINES = ('Order', 'Date', 'Store', 'Seller', 'Item type', 'Item number', 'Name', 'Colour', 'Colour id',
         'Condition', 'Quantity', 'Unit price', 'Line total', 'Currency')
SUMMARY = ('Order', 'Date', 'Store', 'Seller', 'Status', 'Lines', 'Items', 'New total', 'Used total',
           'Other costs', 'Grand total', 'Currency')
DATE = re.compile(r'\d{4}-\d{2}-\d{2}')


def _filters(date_from=None, date_to=None, store=None):
    for value in (date_from, date_to):
        if value and not DATE.fullmatch(value):
            raise ValueError('Use dates as yyyy-mm-dd')
    clauses, params = [], []
    if date_from:
        clauses.append("substr(coalesce(o.date_ordered,o.created_at),1,10)>=?"); params.append(date_from)
    if date_to:
        clauses.append("substr(coalesce(o.date_ordered,o.created_at),1,10)<=?"); params.append(date_to)
    if store:
        clauses.append("lower(trim(o.store))=lower(trim(?))"); params.append(store)
    return (' AND ' + ' AND '.join(clauses)) if clauses else '', params


ORDER_COLUMNS = '''o.id AS order_id,coalesce(o.bricklink_order_id,'O-'||o.id) AS label,
            substr(coalesce(o.date_ordered,o.created_at),1,10) AS date,o.store,o.seller,o.status,o.cost,o.currency'''


def _line_rows(db, where, params):
    # The SQL twin of orders.saved_lines: keep the saved, unpaired rule in step with it.
    lines = [dict(r) for r in db.execute(f'''SELECT {ORDER_COLUMNS},
            l.item_id,l.color_id,i.name,i.kind,c.name AS colour,l.raw_item_type,l.raw_item_no,l.raw_color_id,
            l.condition,l.qty,l.unit_price,l.line_total
        FROM main.purchase_order o JOIN main.order_line l ON l.order_id=o.id JOIN main.order_document d ON d.id=l.document_id
        JOIN main.item i ON i.id=l.item_id LEFT JOIN main.color c ON c.id=l.color_id
        WHERE d.phase='saved' AND l.paired_line_id IS NULL{where}
        ORDER BY date,o.id,l.document_id,l.line_no''', params)]
    named = items.labels(db, {(r['item_id'], r['color_id']) for r in lines})
    for line in lines:
        label = named.get((line['item_id'], line['color_id']))
        line['user_named'] = items.user_named(label)
        key = label.bricklink if label else None
        line.update(item_type=key[0] if key else items.KIND_TYPE.get(line['kind']), item_no=key[1] if key else (label.number if label and label.at_provider else None),
                    color_key=key[2] if key else None)
    return lines


def _line_total(line):
    # The stored line total, else the unit price times the quantity, else None.
    total = _amount(line['line_total'])
    if total is None:
        unit = _amount(line['unit_price'])
        total = unit * (line['qty'] or 0) if unit is not None else None
    return total


def _order_totals(db, lines, where, params):
    orders = {}
    for o in db.execute(f'''SELECT {ORDER_COLUMNS}
            FROM main.purchase_order o WHERE EXISTS (SELECT 1 FROM main.order_line l JOIN main.order_document d ON d.id=l.document_id
                                                      WHERE l.order_id=o.id AND d.phase='saved'){where} ORDER BY date,o.id''', params):
        orders[o['order_id']] = dict(o, lines=0, items=0, new=Decimal(0), used=Decimal(0), priced=True)
    for line in lines:
        o = orders[line['order_id']]
        o['lines'] += 1
        o['items'] += line['qty'] or 0
        total = _line_total(line)
        if total is None:
            o['priced'] = False
        elif line['condition'] == 'new':
            o['new'] += total
        else:
            o['used'] += total
    for o in orders.values():
        grand = _amount(o['cost'])
        o['other'] = (grand - o['new'] - o['used']) if grand is not None and o['priced'] else None
        o['grand'] = grand
    return list(orders.values())


def rows(db, kind='lines', date_from=None, date_to=None, store=None):
    # New branches go into the helpers (`_line_rows`, `_line_total`, `_order_totals`), not back into this body.
    if kind not in ('lines', 'summary'):
        raise ValueError('Choose lines or summary')
    where, params = _filters(date_from, date_to, store)
    lines = _line_rows(db, where, params)
    return lines if kind == 'lines' else _order_totals(db, lines, where, params)


def _money_text(value):
    return '' if value is None else format(value, 'f')


def _line_cells(r):
    refuse = (2, 3) + ((5, 6) if r.get('user_named') or not r['item_no'] else ())
    return [r['label'], r['date'], r['store'] or '', r['seller'] or '', r['item_type'] or '', r['item_no'] or '',
            r['name'] or '', r['colour'] or '', '' if r['color_key'] is None else r['color_key'],
            {'new': 'New', 'used': 'Used'}.get(r['condition'], r['condition'] or ''), r['qty'] or 0,
            r['unit_price'] or '', r['line_total'] or '', r['currency'] or ''], refuse


def _summary_cells(o):
    return [o['label'], o['date'], o['store'] or '', o['seller'] or '', o['status'] or '', o['lines'], o['items'],
            _money_text(o['new']), _money_text(o['used']), _money_text(o['other']), _money_text(o['grand']), o['currency'] or ''], (2, 3)


def to_csv(kind, data, *, secrets):
    # New cells go into the helpers (`_line_cells`, `_summary_cells`), not back into this body.
    stream = io.StringIO(newline='')
    out = csv_safe.writer(stream)
    columns, cells_of = (LINES, _line_cells) if kind == 'lines' else (SUMMARY, _summary_cells)
    out.writerow(columns)
    out.writerows(csv_safe.checked(cells, columns, secrets, refuse=refuse) for cells, refuse in map(cells_of, data))
    return stream.getvalue()


def stores(db):
    return [r[0] for r in db.execute("SELECT DISTINCT store FROM main.purchase_order WHERE store IS NOT NULL AND trim(store)!='' ORDER BY lower(store)")]
