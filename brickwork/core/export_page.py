"""Export page core (issue #523, slice 2): the stateless files Brick Work writes out.

An export writes nothing here: every screen is a GET whose query string carries the choices, so a link can
open a ready-made export and there is no work folder, no meta file, no stage and no lock. The file itself is
`core.wishlists.export`'s — the same call the wishlist API uses — and the preview is a short read of the list.
"""
import re
from collections import OrderedDict
from datetime import date

from . import items, wishlists

# Only Wishlist for now. Ordered so the first kind and the first format are the defaults.
KINDS = OrderedDict([
    ('wishlist', dict(
        label='Wishlist',
        lede='Make a file from one wishlist.',
        formats=('bricklink_xml', 'csv'),
        format_labels={'bricklink_xml': 'BrickLink XML', 'csv': 'CSV'},
        format_note='BrickLink XML is the file BrickLink’s wanted-list upload page reads. CSV opens in a spreadsheet.',
    )),
])

EXTENSIONS = {'bricklink_xml': 'xml', 'csv': 'csv'}
PREVIEW = 20
MAX_NAME = 80


def _kind(kind):
    try:
        return KINDS[kind]
    except (KeyError, TypeError):
        raise ValueError('Choose what to export') from None


def _format(kind, fmt):
    if fmt not in _kind(kind)['formats']:
        raise ValueError('Choose a file format')
    return fmt


def choices(db, kind):
    """The live wishlists in their sort order, with their live set and part wish counts."""
    _kind(kind)
    if kind != 'wishlist':
        return []
    counts = wishlists.counts(db)
    out = []
    for row in wishlists.listing(db):
        own = counts.get(row['id']) or {}
        out.append(dict(id=row['id'], name=row['name'], sets=own.get('sets', 0), parts=own.get('parts', 0)))
    return out


def default_name(kind, fmt, choice, today):
    """`wanted-YYYY-MM-DD.xml` or `.csv`; `today` may be a date, a datetime or an ISO string."""
    _format(kind, fmt)
    when = today.isoformat() if hasattr(today, 'isoformat') else str(today)
    return 'wanted-' + str(when)[:10] + '.' + EXTENSIONS[fmt]


def safe_name(name, fmt):
    """A printable file name: only `[A-Za-z0-9._-]`, no leading dots, at most 80 characters, one extension."""
    if fmt not in EXTENSIONS:
        raise ValueError('Choose a file format')
    ext = EXTENSIONS[fmt]
    text = re.sub(r'[^A-Za-z0-9._-]+', '-', str(name if name is not None else '').strip())
    text = text.lstrip('.-')                                  # never a hidden file, never a path
    base = text.rsplit('.', 1)[0] if '.' in text else text     # drop whatever extension was typed
    base = base.strip('.-')[:MAX_NAME - len(ext) - 1].rstrip('.-')
    if not base:
        base = default_name('wishlist', fmt, None, date.today()).rsplit('.', 1)[0]
    return base + '.' + ext


def _preview_rows(db, choice, fmt):
    """The first live wishes in the export's own order, named the way the export names them.

    The CSV is Rebrickable's parts list, so it carries part wishes only; BrickLink XML carries sets and parts."""
    parts_only = fmt == 'csv'
    rows = [dict(r) for r in db.execute('''SELECT w.item_id,w.color_id,w.quantity,i.name,i.born_key,c.name AS color_name
        FROM wish w JOIN wishlist l ON l.id=w.wishlist_id JOIN item i ON i.id=w.item_id
        LEFT JOIN color c ON c.id=w.color_id
        WHERE w.archived_at IS NULL AND l.archived_at IS NULL AND w.wishlist_id=? AND (? = 0 OR w.kind = 'part')
        ORDER BY l.sort,l.id,w.kind,i.born_key,i.id,w.color_id,w.id LIMIT ?''', (choice, int(parts_only), PREVIEW))]
    labels = items.labels(db, {(r['item_id'], r['color_id']) for r in rows})
    out = []
    for row in rows:
        label = labels.get((row['item_id'], row['color_id']))
        out.append(dict(number=(label.number if label else None) or row['born_key'] or row['name'] or '',
                        name=row['name'] or '', colour=row['color_name'] or '', quantity=row['quantity']))
    return out


def build(db, kind, choice, fmt):
    """`dict(content: bytes, mimetype, rows, count)`: the file, its preview and how many rows it carries.

    An unknown or archived wishlist is refused by `wishlists.require`, so a bad link cannot read an old list.
    """
    _format(kind, fmt)
    if kind != 'wishlist':
        raise ValueError('Choose what to export')
    identifier = str(choice if choice is not None else '')
    wishlists.require(db, identifier)
    result = wishlists.export(db, identifier,
                              format='bricklink' if fmt == 'bricklink_xml' else 'rebrickable', kind='parts')
    return dict(content=result['content'].encode('utf-8'), mimetype=result['mimetype'],
                rows=_preview_rows(db, identifier, fmt), count=result['summary']['exported'])
