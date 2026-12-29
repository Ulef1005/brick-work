"""Export page core (issue #523, slice 2): the stateless files Brick Work writes out.

An export writes nothing here: every screen is a GET whose query string carries the choices, so a link can
open a ready-made export and there is no work folder, no meta file, no stage and no lock. A wishlist file comes
from `core.wishlists.export`, the same call the wishlist API uses; a database backup comes from the admin
service's stripped snapshot. Only the file route builds a file — the screens read a short summary.
"""
import csv
import io
import itertools
import json
import re
from collections import OrderedDict
from datetime import date

from . import build_state, collection, collection_export, errors, gaps, items, list_exports, list_records, listing, own_export, planning, wishlists
from .known_secrets import known_secrets

EXTENSIONS = {'bricklink_xml': 'xml', 'csv': 'csv', 'sqlite': 'sqlite'}

# Ordered so the first kind and the first format are the defaults.
KINDS = OrderedDict([
    ('wishlist', dict(
        label='Wishlist',
        lede='Make a file from one wishlist.',
        formats=('bricklink_xml', 'csv'),
        format_labels={'bricklink_xml': 'BrickLink XML', 'csv': 'CSV'},
        format_note='BrickLink XML is the file BrickLink’s wanted-list upload page reads. CSV opens in a spreadsheet.',
        choice_param='list',
        default_stem='wanted',
        extensions=EXTENSIONS,
        link_formats=[],
    )),
    ('database', dict(
        label='Database file',
        lede='A copy of the whole database for a backup.',
        formats={'sqlite': 'SQLite'},
        format_labels={'sqlite': 'SQLite'},
        format_note='SQLite is the file Brick Work keeps its collection in; keep the copy somewhere safe.',
        choice_param=None,
        default_stem='brick-work',
        extensions=EXTENSIONS,
        link_formats=[],
    )),
    ('insurance', dict(
        label='Insurance report',
        lede='A list of what you own and what it is worth.',
        formats={'pdf': 'PDF', 'csv': 'CSV'},
        format_labels={'pdf': 'PDF', 'csv': 'CSV'},
        format_note='PDF opens a printable page; CSV opens in a spreadsheet.',
        choice_param=None,
        default_stem='insurance',
        extensions={'csv': 'csv'},                         # PDF is a link, not a file
        link_formats=['pdf'],
    )),
    ('missing', dict(
        label='Missing parts',
        lede='Make a file of what is still missing.',
        formats=('csv', 'bricklink_xml'),
        format_labels={'csv': 'CSV', 'bricklink_xml': 'BrickLink XML'},
        format_note='BrickLink XML is a wanted list you upload on BrickLink. CSV opens in a spreadsheet.',
        choice_param='copy',
        default_stem='missing',
        extensions={'csv': 'csv', 'bricklink_xml': 'xml'},
        link_formats=[],
    )),
    ('orders', dict(
        label='Part Runner and order files',
        lede='A file for one order or for the sets you pick from.',
        formats=('csv', 'bricklink_xml'),
        format_labels={'csv': 'CSV', 'bricklink_xml': 'BrickLink XML'},
        format_note='CSV opens in a spreadsheet. BrickLink XML is what is still short on the order, as a wanted list.',
        choice_param='order',
        default_stem='order',
        extensions={'csv': 'csv', 'bricklink_xml': 'xml'},
        link_formats=[],
    )),
    ('own_csv', dict(
        label='Brick Work CSV',
        lede='One table in Brick Work’s own columns.',
        formats=('csv',),
        format_labels={'csv': 'CSV'},
        format_note='Brick Work’s own columns.',
        choice_param='table',
        default_stem='brick-work',
        extensions={'csv': 'csv'},
        default_table='part',
        link_formats=[],
    )),
    ('formats', dict(
        label='Collection in another format',
        lede='Take your collection to another tool.',
        formats=('rebrickable_csv', 'bricklink_xml'),
        format_labels={'rebrickable_csv': 'Rebrickable CSV', 'bricklink_xml': 'BrickLink XML'},
        format_note='Rebrickable CSV is the file Rebrickable reads when you import. BrickLink XML is BrickLink’s '
                    'wanted-list format: Rebrickable and Brick Work read it as your items; BrickLink opens it as a '
                    'wanted list. Only what the format carries is written.',
        choice_param='table',
        default_stem='collection',
        extensions={'rebrickable_csv': 'csv', 'bricklink_xml': 'xml'},
        default_table='set',
        link_formats=[],
    )),
    ('complete', dict(
        label='Complete export',
        lede='A complete, readable copy of your Brick Work data that you can bring back in.',
        formats=('zip',),
        format_labels={'zip': 'Zip'},
        format_note='One zip: a manifest and one JSON Lines file per table.',
        choice_param=None,
        default_stem='brick-work',
        extensions={'zip': 'zip'},
        link_formats=[],
    )),
])
COMPLETE_SECTIONS = (
    ('collection', 'Sets, loose stock and minifigures'),
    ('places', 'Storage · places'),
    ('flags', 'Tags and flags'),
    ('wishes', 'Wishes'),
)
VIEWS_SECTION = ('views', 'Views')


def complete_sections(db):
    """The Complete export sections offered for this collection: Views is included only when at least one live view exists."""
    return COMPLETE_SECTIONS + (VIEWS_SECTION,) if own_export.live_view_count(db) else COMPLETE_SECTIONS
COMPLETE_LOCKED = (
    'Orders',
    'Prices and history',
    'Settings · never includes keys',
)
# Whole-collection tables: (id, label, unit on one row). Sets count copies for the Brick Work CSV and distinct
# sets for another format; the other two count the quantity on each row (#523 slice 3). Rows on the card is
# the file's own count, which for BrickLink XML also splits a set by condition.
TABLES = {
    'own_csv': (
        ('part', 'Loose stock', 'part'),
        ('set', 'Sets and copies', 'copy'),
        ('minifigure', 'Minifigures', 'figure'),
    ),
    'formats': (
        ('set', 'Sets owned', 'set'),
        ('minifigure', 'Minifigures', 'figure'),
        ('part', 'Loose stock', 'part'),
    ),
}
STEMS = {'part': 'loose-stock', 'set': 'sets', 'minifigure': 'minifigures'}
PREVIEW = 20
MAX_NAME = 80
PRICE_COLUMNS = ('Price paid', 'Price paid currency')
DATABASE_NOTE = ('Keys are not included. The file keeps your sync settings (directions, what syncs, remembered choices, '
                 'account names), never a key, a token or a password. You re-enter your keys on each site page after a restore.')


def _kind(kind):
    try:
        return KINDS[kind]
    except (KeyError, TypeError):
        raise ValueError('Choose what to export') from None


def _format(kind, fmt):
    if fmt not in _kind(kind)['formats']:
        raise ValueError('Choose a file format')
    return fmt


def orders_choices(db):
    """The saved orders, newest first (`orders.listing`), with their line and piece counts.

    An order with no saved, unpaired line has no file to make, so it is not offered. The label is BrickLink's
    order number when the order has one, else its own `O-<id>` number; `name` carries the word 'Order' for a radio.
    """
    from . import orders
    out = []
    for row in orders.listing(db):
        if not row['lots']:
            continue
        label = row['bricklink_order_id'] or 'O-' + str(row['id'])
        out.append(dict(id=row['id'], name='Order ' + label, label=label, store=row['store'] or '',
                        sets=row['lots'], parts=row['pieces']))
    return out


def _complete_choices(db):
    """The portable-export sections with their live counts; Views is offered only when there is a live view."""
    set_rows = collection.instances(db, 'set')
    part_rows = collection.instances(db, 'part')
    fig_rows = collection.instances(db, 'minifigure')
    copies = len(set_rows)
    parts = sum(collection_export._quantity(row) for row in part_rows)
    figures = sum(collection_export._quantity(row) for row in fig_rows)
    storages = db.execute('SELECT count(*) FROM main.storage WHERE archived_at IS NULL').fetchone()[0]
    places = db.execute('SELECT count(*) FROM main.place WHERE archived_at IS NULL').fetchone()[0]
    flags = len(own_export._flag_rows(db))
    wishes = db.execute('SELECT count(*) FROM main.wishlist WHERE archived_at IS NULL').fetchone()[0]
    views = own_export.live_view_count(db)
    counts = {
        'collection': (
            f"{copies:,} {'copy' if copies == 1 else 'copies'} · "
            f"{parts:,} {'part' if parts == 1 else 'parts'} · "
            f"{figures:,} {'figure' if figures == 1 else 'figures'}"
        ),
        'places': f'{storages + places:,}',
        'flags': f'{flags:,}',
        'wishes': f"{wishes:,} {'list' if wishes == 1 else 'lists'}",
        'views': f'{views:,}',
    }
    raw_counts = {
        'collection': dict(copies=copies, parts=parts, figures=figures),
        'places': storages + places,
        'flags': flags,
        'wishes': wishes,
        'views': views,
    }
    offered = COMPLETE_SECTIONS + (VIEWS_SECTION,) if views else COMPLETE_SECTIONS
    return [dict(id=ident, name=label, count=raw_counts[ident], count_text=counts[ident])
            for ident, label in offered]


def choices(db, kind):
    """The live wishlists, copies with missing parts, saved orders or whole tables, with their live counts."""
    _kind(kind)
    if kind == 'complete':
        return _complete_choices(db)
    if kind in TABLES:
        out = []
        for ident, name, unit in TABLES[kind]:
            rows = collection.instances(db, ident)
            if ident == 'set' and kind == 'formats':        # distinct sets, not copies
                count = len({row['item_id'] for row in rows})
            else:
                count = len(rows) if ident == 'set' else sum(collection_export._quantity(row) for row in rows)
            out.append(dict(id=ident, name=name, count=count, unit=unit))
        return out
    if kind == 'missing':
        out = []
        for row in planning.ranking(db)['rows']:
            parts = sum(item['missing'] for item in row['items'])
            if parts:
                out.append(dict(id=row['id'], name=row['name'], sets=1, parts=parts))
        return out
    if kind == 'orders':
        return orders_choices(db)
    if kind != 'wishlist':
        return []
    counts = wishlists.counts(db)
    out = []
    for row in wishlists.listing(db):
        own = counts.get(row['id']) or {}
        out.append(dict(id=row['id'], name=row['name'], sets=own.get('sets', 0), parts=own.get('parts', 0)))
    return out


def default_name(kind, fmt, choice, today):
    """`<stem>-YYYY-MM-DD.<ext>` for most kinds; an order is named for its order number, the runner for today.

    `choice` is the order id (or its label, as offered by `orders_choices`) or the string `runner`; `today` may be
    a date, a datetime or an ISO string.
    """
    _format(kind, fmt)
    info = _kind(kind)
    when = today.isoformat() if hasattr(today, 'isoformat') else str(today)
    when = str(when)[:10]
    if kind == 'orders':
        if str(choice) == 'runner':
            return 'part-runner-' + when + '.csv'
        label = str(choice if choice is not None else '')
        return info['default_stem'] + '-' + (label or when) + '.' + info['extensions'][fmt]
    if kind == 'own_csv':
        stem = STEMS.get(str(choice), STEMS['part'])
        return stem + '-' + when + '.csv'
    if kind == 'formats':
        stem = STEMS.get(str(choice), STEMS['set'])
        middle = 'rebrickable' if fmt == 'rebrickable_csv' else 'bricklink'
        return stem + '-' + middle + '-' + when + '.' + info['extensions'][fmt]
    return info['default_stem'] + '-' + when + '.' + info['extensions'][fmt]


def safe_name(name, fmt, kind='wishlist'):
    """A printable file name: only `[A-Za-z0-9._-]`, no leading dots, at most 80 characters, one extension."""
    info = _kind(kind)
    if fmt not in info['extensions']:
        raise ValueError('Choose a file format')
    ext = info['extensions'][fmt]
    text = re.sub(r'[^A-Za-z0-9._-]+', '-', str(name if name is not None else '').strip())
    text = text.lstrip('.-')                                  # never a hidden file, never a path
    base = text.rsplit('.', 1)[0] if '.' in text else text     # drop whatever extension was typed
    base = base.strip('.-')[:MAX_NAME - len(ext) - 1].rstrip('.-')
    if not base:
        base = default_name(kind, fmt, None, date.today()).rsplit('.', 1)[0]
    return base + '.' + ext


def _kept_wishes(db, choice, skip):
    """The first PREVIEW wishes of a list that `skip` (wish ids) does not leave out, in the export's order."""
    cursor = db.execute('''SELECT w.id,w.item_id,w.color_id,w.quantity,i.name,i.born_key,c.name AS color_name
        FROM wish w JOIN wishlist l ON l.id=w.wishlist_id JOIN item i ON i.id=w.item_id
        LEFT JOIN color c ON c.id=w.color_id
        WHERE w.archived_at IS NULL AND l.archived_at IS NULL AND w.wishlist_id=?
        ORDER BY l.sort,l.id,w.kind,i.born_key,i.id,w.color_id,w.id''', (choice,))
    rows = []
    for r in cursor:                                         # stop after PREVIEW kept rows: a long list is not read whole
        if r['id'] not in skip:
            rows.append(dict(r))
            if len(rows) == PREVIEW:
                break
    return rows


def _preview_number(row, label, fmt, rebrickable):
    """The number a preview row shows: the BrickLink number (XML) or the single Rebrickable number (CSV), then the
    label number, the born key and the name."""
    if fmt == 'bricklink_xml':
        number = label.bricklink[1] if label and label.bricklink else None
    else:                                                    # the Rebrickable number the CSV writes, not the born key
        found = rebrickable.get(row['item_id']) or set()
        number = next(iter(found)) if len(found) == 1 else None
    return number or (label.number if label else None) or row['born_key'] or row['name'] or ''


def _preview_rows(db, choice, fmt, omitted):
    """The first rows the file carries, in the export's own order: the wishes `wishlists.export` left out (`omitted`,
    by wish id; a set in the parts CSV is one of them) are skipped, and the XML preview shows the BrickLink number it
    writes, not the born number. New branches go into the helpers, not back into this body."""
    skip = {entry.get('id') for entry in omitted}
    rows = _kept_wishes(db, choice, skip)
    labels = items.labels(db, {(r['item_id'], r['color_id']) for r in rows})
    rebrickable = {} if fmt == 'bricklink_xml' else wishlists._rebrickable_numbers(db, {r['item_id'] for r in rows})
    return [dict(number=_preview_number(row, labels.get((row['item_id'], row['color_id'])), fmt, rebrickable),
                 name=row['name'] or '', colour=row['color_name'] or '', quantity=row['quantity'])
            for row in rows]


def _database_facts(db):
    """What a database backup carries, read from the live collection without writing or copying any file."""
    import os
    from ..web.admin_ops import brickwork_path
    copies = db.execute('SELECT count(*) FROM main.copy').fetchone()[0]
    stock = db.execute('SELECT count(*) FROM main.stock').fetchone()[0]
    try:
        size = os.path.getsize(brickwork_path())
    except OSError:
        size = 0
    return dict(sets_and_copies=copies, loose_stock=stock, size_mb=round(size / (1024 * 1024)))


def _insurance(db, price):
    """The insurance report, read once: its CSV text, the table's first rows and the header's figures.

    With `price` off the report is written without the paid notes in Remarks (`report_csv(with_paid=False)`), and
    the two paid columns are parsed out by name and written back with `csv_safe`; the other cells stay as written. The PDF is a link to the existing print page, so no file is
    built for it; its screens still read the report here to show the currency.
    """
    from . import csv_safe, valuation
    data = valuation.report(db)
    text = valuation.report_csv(db, data, with_paid=price)
    table = list(csv.reader(io.StringIO(text.lstrip('\ufeff'))))
    columns = table[0] if table else list(valuation.COLUMNS)
    drop = {i for i, name in enumerate(columns) if name in PRICE_COLUMNS} if not price else set()
    if drop:
        stream = io.StringIO(newline='')
        out = csv_safe.writer(stream)
        for row in table:
            out.writerow([value for i, value in enumerate(row) if i not in drop])
        text = stream.getvalue()
    return dict(content=text.encode('utf-8'), mimetype='text/csv', count=data['header']['copies'],
                columns=[name for i, name in enumerate(columns) if i not in drop],
                rows=[[value for i, value in enumerate(row) if i not in drop] for row in table[1:1 + PREVIEW]],
                currency=data['header']['currency'], worth=data['header']['worth'], omitted=[])


def _missing_rows(db, total):
    """Row dicts for `list_exports.to_csv('missing', rows)` from combined repair totals (both named and skipped lines)."""
    named, skipped = gaps.named_lines(db, total)
    raw = [dict(item_id=line['item_id'], color_id=line['color_id'],
                condition=gaps.CONDITION_WORD.get(line['condition'], 'used'),
                quantity=line['quantity'], _skipped=is_skipped)
           for is_skipped, group in ((False, named), (True, skipped)) for line in group]
    shown = list_exports._shown(db, raw)
    for r in shown:
        r['colour'] = r['color_name']
        if r.pop('_skipped', False):
            r['unresolved'] = True
    return sorted(shown, key=lambda r: ((r['number_text'] or r['name'] or '').lower(), r['color_id'] or 0, r['condition']))


def _reason(why):
    """The capitalised reason of an omitted row. The single place for it: use it instead of writing a copy."""
    return (why[0].upper() + why[1:]) if why else ''


def _missing_ids(db, choice):
    """The copy ids a missing-parts export covers: all with missing parts, or the one `choice`."""
    available = choices(db, 'missing')
    if choice == 'all':
        return [entry['id'] for entry in available]
    matched = next((entry['id'] for entry in available if choice is not None and str(entry['id']) == str(choice)), None)
    if matched is None:
        raise ValueError('Choose a set with missing parts')
    return [matched]


def _missing_xml(db, total):
    result = gaps.export_lines(db, total)
    lines, skipped = result['lines'], result['skipped']
    decorated = list_exports._shown(db, [dict(s) for s in skipped]) if skipped else []
    omitted = [dict(item_no=d.get('item_no') or d.get('number_text') or d.get('name') or '', reason=_reason(d.get('why')))
               for d in decorated]
    rows = [dict(number=line['bricklink'][1], name=line['name'] or '',
                 colour=line['color_name'] or '', quantity=line['quantity'])
            for line in lines[:PREVIEW]]
    return dict(content=result['xml'], mimetype='application/xml', rows=rows,
                count=len(lines), pieces=sum(line['quantity'] for line in lines), omitted=omitted)


def _missing_csv(db, total):
    csv_rows = _missing_rows(db, total)
    text = list_exports.to_csv('missing', csv_rows, secrets=known_secrets(db))
    rows = [dict(number=r.get('item_no') or r.get('number_text') or r.get('name') or '',
                 name=r.get('name') or '', colour=r.get('colour') or '', quantity=r['quantity'])
            for r in csv_rows[:PREVIEW]]
    return dict(content=text.encode('utf-8'), mimetype='text/csv', rows=rows,
                count=len(csv_rows), pieces=sum(r['quantity'] for r in csv_rows), omitted=[])


def _missing(db, choice, fmt):
    """Missing parts export (`choice` is `'all'` or a copy id with missing parts) as CSV or BrickLink XML.
    New branches go into the helpers, not back into this body."""
    ids = _missing_ids(db, choice)
    total = planning.repair_totals(db, ids) if ids else {}
    return _missing_xml(db, total) if fmt == 'bricklink_xml' else _missing_csv(db, total)


def _runner_csv(db, copies, fmt):
    if not copies:
        raise ValueError('Choose at least one set')
    if fmt != 'csv':
        raise ValueError('The part runner list is a CSV')
    data = list_exports.picker(db, copies)
    text = list_exports.to_csv('picker', data, secrets=known_secrets(db))
    rows = [dict(number=r['item_no'] or '', name=r['name'] or '', colour=r['colour'] or '', quantity=r['quantity'])
            for r in data[:PREVIEW]]
    return dict(content=text.encode('utf-8'), mimetype='text/csv', rows=rows, count=len(data),
                pieces=sum(r['quantity'] for r in data), omitted=[])


def _orders_empty(db, fmt):
    from . import order_exports
    if fmt == 'bricklink_xml':
        from xml.etree import ElementTree as ET
        return dict(content=ET.tostring(ET.Element('INVENTORY')), mimetype='application/xml',
                    rows=[], count=0, pieces=0, omitted=[])
    text = order_exports.to_csv('lines', [], secrets=known_secrets(db))
    return dict(content=text.encode('utf-8'), mimetype='text/csv', rows=[], count=0, pieces=0, omitted=[])


def _order_xml(db, order_id):
    from . import orders
    result = orders.short_export(db, order_id)
    omitted = [dict(item_no=s.get('raw_item_no') or '', reason=_reason(s.get('why'))) for s in result['skipped']]
    short = [r for r, _key in orders.short_lines(db, order_id)[0]]
    decorated = orders.decorate_lines(db, short)
    labels = items.labels(db, {(r['item_id'], r['color_id']) for r in short})
    rows = []
    for line in decorated[:PREVIEW]:
        label = labels.get((line['item_id'], line['color_id']))
        number = label.bricklink[1] if label and label.bricklink else (line.get('item_no') or line.get('raw_item_no') or '')
        rows.append(dict(number=number, name=line.get('name') or '', colour=line.get('color_name') or '',
                         quantity=line['qty'] - line['received']))
    return dict(content=result['xml'].encode('utf-8'), mimetype='application/xml', rows=rows,
                count=result['xml'].count('<ITEM>'), pieces=sum(r['qty'] - r['received'] for r in short),
                omitted=omitted)


def _order_csv(db, order_id):
    from . import order_exports
    rows = [r for r in order_exports.rows(db, 'lines') if r['order_id'] == order_id]
    text = order_exports.to_csv('lines', rows, secrets=known_secrets(db))
    preview = [dict(number=r['item_no'] or '', name=r['name'] or '', colour=r['colour'] or '', quantity=r['qty'] or 0)
               for r in rows[:PREVIEW]]
    return dict(content=text.encode('utf-8'), mimetype='text/csv', rows=preview, count=len(rows),
                pieces=sum(r['qty'] or 0 for r in rows), omitted=[])


def _orders(db, choice, fmt):
    """One saved order as a lines CSV or a BrickLink wanted-list XML, or the Part Runner list of copies as CSV.

    `choice` is the order id, or the list of copy ids for the runner. Nothing is written: the CSV is the same
    `order_exports` / `list_exports` call the other pages use, and the XML comes from `orders.short_export`.
    New branches go into the helpers, not back into this body.
    """
    if isinstance(choice, (list, tuple)):
        return _runner_csv(db, list(choice), fmt)
    if choice is None:                                           # no orders yet: an empty choose screen, not a swap
        return _orders_empty(db, fmt)
    matched = next((entry['id'] for entry in orders_choices(db) if str(entry['id']) == str(choice)), None)
    if matched is None:
        raise ValueError('Choose an order')
    return _order_xml(db, matched) if fmt == 'bricklink_xml' else _order_csv(db, matched)


def _csv_preview(text, fallback):
    """The header and the first rows of a CSV, in the order the file writes them."""
    reader = csv.reader(io.StringIO(text.lstrip('\ufeff')))
    header = next(reader, None)                      # only the preview rows are parsed, not the whole file
    return (header if header else list(fallback)), list(itertools.islice(reader, PREVIEW))


def _xml_preview(content):
    """One row per ITEM of a BrickLink XML, with only the tags the file actually carries, under their own names
    (the collection core writes MINQTY, a wanted-list quantity). Parsing stops after the preview rows."""
    from xml.etree import ElementTree as ET
    fields = ('ITEMTYPE', 'ITEMID', 'COLOR', 'QTY', 'MINQTY', 'CONDITION')
    rows = []
    data = content.encode('utf-8') if isinstance(content, str) else content
    for _event, item in ET.iterparse(io.BytesIO(data)):
        if item.tag != 'ITEM':
            continue
        row = {name: item.findtext(name) or '' for name in fields}
        item.clear()
        if any(row.values()):
            rows.append(row)
            if len(rows) == PREVIEW:
                break
    columns = [name for name in fields if any(row[name] for row in rows)]
    return columns, [[row[name] for name in columns] for row in rows]


def _collection_omitted(skipped):
    """The core's `{name, why}` skipped rows in the shape the Preview screen shows."""
    return [dict(item_no=entry.get('name') or '',
                 reason=_reason(entry.get('why')))
            for entry in skipped]


COPY_FIELDS = {'condition': 'condition', 'storage': 'storage_id', 'place': 'place_id', 'lot': 'lot_id',
               'status': 'completeness', 'flag': 'flags', 'flags': 'flags', 'tag': 'flags', 'has': 'flags',
               'problem': None, 'via': 'added_via', 'list': None, 'build_state': 'build_state', 'missing_over': 'missing_parts'}

# What a packed Sets row holds per copy (#2015); flag ids are not filtered on the page.
PACKED_COPY_KEYS = ('condition', 'storage', 'place', 'lot', 'status', 'build_state', 'flags', 'problem', 'via', 'list', 'missing_over')


def copy_entries(instances, lists=None):
    """One compact entry per copy for the browser's filters, made by `_probe` so both sides read a copy the same way; empty values are left out."""
    sources = lists or {}
    probes = (_probe(instance, 0, PACKED_COPY_KEYS, sources) for instance in instances)
    return [{key: value for key, value in probe.items() if key not in ('id', 'index') and value not in (None, '', 0, [], [''], 'null')}
            for probe in probes]


def _probe(row, index, copy_filters, sources):
    """One instance as the dict the copy filters test; single place, use it rather than writing a copy."""
    own = dict(id=row['id'], index=index)
    for key in copy_filters:
        value = row.get(COPY_FIELDS[key])
        if key == 'flag':
            own['flag_ids'] = [f['id'] for f in value]
        elif key in ('flags', 'tag', 'has'):
            own['flags'] = [f['name'] or '' for f in value]
        elif key == 'problem':
            own.update(missing=row.get('missing'), damaged=row.get('damaged'))
        elif key == 'list':
            own['list'] = sources.get(row['id'], [])
        elif key == 'via':
            own['via'] = (value or 'before') if row.get('quantity') != 0 else None
        elif key == 'status':
            own['status'] = 'incomplete' if row.get('lent') else value or ''      # the shown completeness (#1821)
        elif key == 'build_state':
            own['build_state'] = [build_state.shown(row) or '']                   # a list: `listing` reads a single value as a copy record
        elif key == 'missing_over':
            own['missing_parts'] = value or 0                                     # the field the predicate reads: parts, not figures
        else:
            own[key] = value or ('null' if key in ('storage', 'place', 'lot') else '')
    return own


def _list_sources(db, table, candidates, copy_filters):
    """The list value of each candidate copy's origins (sets with a list filter only); single place, use it rather than writing a copy."""
    if 'list' in copy_filters and table == 'set':
        from ..store4 import origins
        return {ident: [origins.list_value(source) for source in entries]
                for ident, entries in origins.sources_of(db, 'copy', candidates).items()}
    return {}


def _flag_values(value):
    """Non-empty flag ids from one value or a sequence, in order, repeats once."""
    if isinstance(value, (list, tuple)):
        return tuple(dict.fromkeys(item for item in value if item not in (None, '')))
    return (value,) if value not in (None, '') else ()


def _clean_filters(filters):
    """Drop empty entries and keep multiple flag ids as a list (a single id stays a string)."""
    cleaned = {}
    for key, value in (filters or {}).items():
        if key == 'flag':
            flags = _flag_values(value)
            if flags:
                cleaned[key] = flags[0] if len(flags) == 1 else list(flags)
        elif value not in (None, ''):
            cleaned[key] = value
    return cleaned


def _matching_groups(db, table, shown, filters, *, instances=None, list_sources=None):
    """Per-row matching instance ids for rows with `ids`, keeping instances that meet the copy filters together (#470)."""
    copy_filters = {key: value for key, value in filters.items() if key in COPY_FIELDS}
    groups = [row['ids'] for row in shown if row.get('ids')]
    if copy_filters and groups:
        candidates = {ident for group in groups for ident in group}
        sources = list_sources if list_sources is not None else _list_sources(db, table, candidates, copy_filters)
        pool = instances if instances is not None else collection.instances(db, table)
        probes = []
        for row in pool:
            if row['id'] in candidates:
                probes.append(_probe(row, len(probes), copy_filters, sources))
        required_flags = _flag_values(copy_filters.get('flag'))
        single_filters = dict(copy_filters, flag=required_flags[0]) if len(required_flags) > 1 else copy_filters
        kept = {row['id'] for row in listing.filter_rows(probes, filters=single_filters, sort='index')}
        if len(required_flags) > 1:
            wanted = set(required_flags)
            kept = {row['id'] for row in probes if row['id'] in kept and wanted <= set(row.get('flag_ids') or ())}
        groups = [[ident for ident in group if ident in kept] for group in groups]
    return groups


def _matching_instance_ids(db, table, shown, filters):
    """Keep instances that meet the copy filters together (#470); duplicates describe the grouped item. New branches go into its helpers, not back into the body."""
    groups = _matching_groups(db, table, shown, filters)
    return [ident for group in groups for ident in group], sum(bool(group) for group in groups)


def _filter_label(db, key, value, rows):
    """The words one filter shows in the scope line; single place, use it rather than writing a copy."""
    if key in ('storage', 'place', 'lot', 'flag'):
        if value == 'null' and key != 'flag':
            return 'No ' + key
        if key == 'lot' and value == 'any':
            return 'In a lot'
        return collection_export._lookup_names(db, key, [value]).get(value) or 'Unknown ' + key
    if key == 'color_id':
        return next((r['color_name'] for r in rows if str(r.get('color_id')) == value and r.get('color_name')), 'Unknown colour')
    if key == 'list':
        return next((r['list_labels'][value] for r in rows if value in r.get('list_labels', {})), 'Unknown list')
    if key == 'via':
        return collection.source_words().get(value, value)
    if key in ('type', 'item_type'):
        return collection.TYPES.get(value, value)
    if key == 'missing_over':
        return 'More than ' + str(int(value))
    if key == 'duplicates':
        return 'Duplicates' if value == 'true' else 'No duplicates'
    if key in ('condition', 'status', 'inventory', 'problem'):
        return value.capitalize()
    return value


def _scope_line(db, from_kind, query, filters, rows, count):
    """The list title, filter labels and number of grouped rows selected for export (#470). New branches go into `_filter_label`, not back into the body."""
    labels = ['“' + query.strip() + '”'] if query.strip() else []
    for key, value in filters.items():
        if key == 'stock':
            continue                                       # stock is implicit in the file, not a filter label
        if key == 'flag' and isinstance(value, (list, tuple)):
            names = collection_export._lookup_names(db, 'flag', list(value))
            labels.extend(names.get(ident) or 'Unknown flag' for ident in value)
        else:
            labels.append(_filter_label(db, key, value, rows))
    return dict(title=collection.TYPES[from_kind], labels=labels, count=count)


def _annotate(decoded, rows, filters, stock):
    """Add the fields the display records lack (flag ids, stock) to the decoded rows; single place, use it rather than writing a copy."""
    for row, source in zip(decoded, rows):
        if 'flag' in filters:                              # flag ids are not in the display records
            row['flag_ids'] = [f['id'] for instance in source['instances'] for f in instance['flags']]
        if stock:
            row['stock'] = ['all', 'loose'] if row.get('quantity') else ['all']


def filter_collection(db, table, from_kind, query='', filters=None, *, sort='index', direction='asc',
                      rows=None, decoded=None, instances=None, list_sources=None):
    """Filter a collection list with the single rule shared by Export these and saved views.

    Returns `(matched, ids, count, rows)`: `matched` is `[(source_row, matching_ids), ...]` in the requested order
    for rows with at least one matching instance; `ids` and `count` are the flat instance ids and matching row count."""
    filters = _clean_filters(filters)
    stock = filters.get('stock')
    if stock == 'sets':
        raise errors.UnknownFilter('Parts and minifigures inside sets cannot be exported from this list')
    if stock not in (None, 'loose', 'all'):
        raise errors.UnknownFilter('Unknown stock filter')
    if rows is None:
        rows = collection.listing(db, from_kind)
    if decoded is None:
        records = json.loads(list_records.payload(rows))['rows']
        work = list_records.decode(records)
    else:
        work = [dict(row) for row in decoded]
    by_id = {id(entry): source for entry, source in zip(work, rows)}
    _annotate(work, rows, filters, stock)
    required_flags = _flag_values(filters.get('flag'))
    query_filters = {key: value for key, value in filters.items() if key != 'subtheme'}
    if len(required_flags) > 1:
        query_filters['flag'] = required_flags[0]
    # Subtheme is a list facet, but is not in the shared filter registry.
    shown = listing.filter_rows(work, query, query_filters, sort=sort, direction=direction)
    if 'subtheme' in filters:
        shown = [row for row in shown if row.get('subtheme') == filters['subtheme']]
    groups = _matching_groups(db, table, shown, filters, instances=instances, list_sources=list_sources)
    group_iter = iter(groups)
    matched = []
    for row in shown:
        if row.get('ids'):
            group = next(group_iter)
            if group:
                matched.append((by_id[id(row)], group))
    return matched, [ident for group in groups for ident in group], sum(bool(group) for group in groups), rows


def collection_scope(db, table, from_kind, query='', filters=None):
    """Export these (#470): return selected ids and scope data, or neither for a whole table. New branches go into its helpers, not back into the body."""
    if table not in collection_export.KINDS or collection.TYPE_KIND.get(from_kind) != table:
        return None, None
    filters = _clean_filters(filters)
    _, ids, count, rows = filter_collection(db, table, from_kind, query, filters)
    return ids, _scope_line(db, from_kind, query, filters, rows, count)


def _collection_export(db, kind, choice, fmt, ids=None):
    """A table from `core.collection_export`: file bytes, preview, row count and what it left out.

    `to_xml` already returns bytes while both CSV writers return text, so the file is only encoded when it
    is text. Nothing is written here: the core reads the live collection and returns the file in memory.
    """
    table = str(choice if choice is not None else '')
    if table not in collection_export.KINDS:
        raise ValueError('Choose what to export')
    scoped = dict(ids=ids, limit=None) if kind == 'formats' and ids is not None else {}
    if kind == 'own_csv':
        result = collection_export.to_csv(db, table)
        columns, rows = _csv_preview(result['content'], collection_export.OWN_COLUMNS)
        mimetype = 'text/csv'
    elif fmt == 'rebrickable_csv':
        result = collection_export.to_rebrickable_csv(db, table, **scoped)
        columns, rows = _csv_preview(result['content'], collection_export.REBRICKABLE_COLUMNS[table])
        mimetype = 'text/csv'
    else:
        result = collection_export.to_xml(db, table, **scoped)
        columns, rows = _xml_preview(result['content'])
        mimetype = 'application/xml'
    content = result['content']
    if isinstance(content, str):
        content = content.encode('utf-8')
    return dict(content=content, mimetype=mimetype, columns=columns, rows=rows,
                count=result['rows'], omitted=_collection_omitted(result['skipped']))


def _complete(db, sections):
    """Brick Work's portable zip export (`core.own_export`), formatted for the Export screens and download."""
    began = not db.in_transaction                       # one read snapshot for every table, as the CLI does
    if began:
        db.execute('BEGIN')
    try:
        result = own_export.build(db, sections=sections)
    except errors.ValidationFailed as exc:
        raise ValueError(str(exc)) from None
    finally:
        if began:
            db.rollback()
    rows = [['manifest.json', '—']]
    for table, n in result['counts'].items():
        rows.append([f'data/{table}.jsonl', f'{n:,}'])
    return dict(
        content=result['content'],
        mimetype='application/zip',
        columns=['File', 'Rows'],
        rows=rows,
        count=sum(result['counts'].values()),
        sections=result['sections'],
        omitted=[],
    )


def build(db, kind, choice, fmt, price=True, *, ids=None):
    """`dict(content: bytes, mimetype, rows, count, omitted)`: the file, its preview, how many rows it carries and
    the wishes it left out with the reason (`wishlists.export`'s summary).

    A database backup is the admin service's snapshot instead: keys are stripped and credentials checked there,
    so this is only ever called on the file route. An unknown or archived wishlist is refused by
    `wishlists.require`, so a bad link cannot read an old list.
    """
    _format(kind, fmt)
    if kind == 'complete':
        return _complete(db, choice)
    if kind in ('own_csv', 'formats'):
        return _collection_export(db, kind, choice, fmt, ids=ids)
    if kind == 'database':
        from ..web.admin_ops import tools_export
        return dict(content=tools_export(), mimetype='application/vnd.sqlite3', count=None, rows=[], omitted=[])
    if kind == 'insurance':
        return _insurance(db, price)
    if kind == 'missing':
        return _missing(db, choice, fmt)
    if kind == 'orders':
        return _orders(db, choice, fmt)
    if kind != 'wishlist':
        raise ValueError('Choose what to export')
    identifier = str(choice if choice is not None else '')
    wishlists.require(db, identifier)
    result = wishlists.export(db, identifier,
                              format='bricklink' if fmt == 'bricklink_xml' else 'rebrickable', kind='parts')
    omitted = [entry for entry in result['summary']['omitted'] if entry.get('reason') != 'Outside selected export kind']
    return dict(content=result['content'].encode('utf-8'), mimetype=result['mimetype'],
                rows=_preview_rows(db, identifier, fmt, result['summary']['omitted']),
                count=result['summary']['exported'], omitted=omitted)


def summary(db, kind, choice, fmt, price=True, *, ids=None):
    """What the screens show: for a wishlist or the insurance report, what `build` would return today (the report
    is read once); for a database, just its counts, size and the key note. No file route is triggered here.
    """
    if kind == 'database':
        _format(kind, fmt)
        return dict(_database_facts(db), note=DATABASE_NOTE, count=None, rows=[], omitted=[])
    began = not db.in_transaction                       # one read snapshot for the lines and the totals, as `_complete` has
    if began:
        db.execute('BEGIN')
    try:
        return build(db, kind, choice, fmt, price=price, ids=ids)
    finally:
        if began:
            db.rollback()
