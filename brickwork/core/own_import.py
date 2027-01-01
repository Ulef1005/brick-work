"""Import plan, apply and undo for Brick Work's own zip export (ADR 0040, #524)."""
import io
import json
from uuid import uuid4
import zipfile
import zlib

from ..store4 import custom_items, origins
from ..store4.connect import as_current, has_catalogue, now as store_now
from . import add, build_state, errors, items, ledger, listing, own_export, own_import_custom, saved_views, stock, sync
from . import undo as undoing
from .admin import audit, audit_returning_id, origin
from . import collection
from .importer import shared
from .sources.base import now
from .transaction import transaction

MAX_ZIP_BYTES = 50 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 250 * 1024 * 1024
MAX_MEMBERS = 40
MAX_RATIO = 200
ROW_CAP = 200
DIRECTION = 'brickwork_file'
SOURCE = 'brickwork_export'
CHANGED_ERROR = 'Something from this import has changed since · undo the later change first'

WRITE_ORDER = ('storage', 'place', 'flag', 'lot', 'wishlist', 'copy', 'stock', 'wish')
LISTED = 'set_model'                      # #1866: a set's own models are listed for the person and never written
VIEWS = 'saved_view'                      # #2016: saved views, matched by name (casefold), never overwritten
SUPPORT_TABLES = ('storage', 'place', 'lot', 'flag')
VIEW_AMBIGUOUS = "More than one {} is called '{}'"
VIEW_STORAGE_PATH = "Storage '{}' has a different parent path"
OWN_MODEL_REASON = "The file is not in the export. Add it again on the set's page."
TABLE_SECTION = {
    'storage': 'places',
    'place': 'places',
    'flag': 'flags',
    'lot': 'collection',
    'wishlist': 'wishes',
    'copy': 'collection',
    'stock': 'collection',
    'wish': 'wishes',
    LISTED: 'collection',
    own_import_custom.TABLE: 'collection',      # #1878: not in WRITE_ORDER, its rows have no id
    VIEWS: 'views',
}
ALLOWED_MEMBERS = frozenset({'manifest.json'} | {f'data/{t}.jsonl' for t in (*WRITE_ORDER, LISTED, own_import_custom.TABLE, VIEWS)})
PLAIN_FIELDS = {
    'storage': ('name', 'type', 'parent_id', 'note'),
    'place': ('name', 'kind'),
    'flag': ('name', 'kind', 'shown_on_grid', 'system'),
    'lot': ('name', 'note', 'storage_id', 'place_id', 'purchase_date', 'purchase_price', 'purchase_currency'),
    'wishlist': ('name', 'note', 'sort'),
    'copy': ('condition', 'completeness', 'completeness_source', 'storage_id', 'place_id',
             'purchase_date', 'purchase_price', 'purchase_currency', 'note',
             'current_value', 'current_value_currency', 'pinned', 'rating', 'build_state', 'kept_copies'),
    'stock': ('kind', 'quantity', 'condition', 'storage_id', 'lot_id', 'place_id',
              'purchase_date', 'purchase_price', 'purchase_currency', 'note',
              'missing', 'damaged', 'checked'),
    'wish': ('wishlist_id', 'kind', 'quantity', 'condition', 'max_price', 'max_price_currency',
             'qty_filled_manual', 'note', 'max_price_boxed', 'max_price_boxed_currency', 'priority'),
}
BOOL_FIELDS = frozenset({'shown_on_grid', 'system', 'pinned'})
PARENTS = {
    'storage': (('parent_id', 'storage', False),),
    'lot': (('storage_id', 'storage', False), ('place_id', 'place', False)),
    'copy': (('storage_id', 'storage', False), ('place_id', 'place', False)),
    'stock': (('storage_id', 'storage', False), ('place_id', 'place', False), ('lot_id', 'lot', False)),
    'wish': (('wishlist_id', 'wishlist', True),),
}


def read_zip(content: bytes):
    """Read and validate a Brick Work export zip without writing anything."""
    # A sequence of named steps: a new check goes into its helper, not back into this body.
    if not isinstance(content, (bytes, bytearray, memoryview)):
        raise errors.ValidationFailed('This is not a Brick Work export file')
    if len(content) > MAX_ZIP_BYTES:
        raise errors.ValidationFailed('Export file is larger than 50 MB')
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except (zipfile.BadZipFile, OSError):
        raise errors.ValidationFailed('This is not a Brick Work export file') from None
    with archive as zf:
        infos = zf.infolist()
        _check_members(infos)
        raw_members = _read_members(zf, infos)
    manifest = _manifest_of(raw_members['manifest.json'])
    tables = {
        filename.removeprefix('data/').removesuffix('.jsonl'): _jsonl_rows(filename, raw)
        for filename, raw in raw_members.items() if filename != 'manifest.json'
    }
    return {'manifest': manifest, 'tables': tables}


def _check_members(infos):
    """Refuse a member count, name, size or compression ratio the export never has, in that order per member."""
    if len(infos) > MAX_MEMBERS:
        raise errors.ValidationFailed('Export file has too many members')
    seen, total_uncompressed = set(), 0
    for info in infos:
        name = info.filename
        if name in seen or name.startswith('/') or '\\' in name or '..' in name.split('/') or name not in ALLOWED_MEMBERS:
            raise errors.ValidationFailed('Unexpected file in export archive: ' + name)
        seen.add(name)
        if info.file_size < 0:
            raise errors.ValidationFailed('This is not a Brick Work export file')
        total_uncompressed += info.file_size
        if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
            raise errors.ValidationFailed('Export file is larger than 250 MB uncompressed')
        if info.file_size > 0 and (info.compress_size <= 0 or info.file_size > info.compress_size * MAX_RATIO):
            raise errors.ValidationFailed('Export file compression ratio is too high')
    if 'manifest.json' not in seen:
        raise errors.ValidationFailed('This is not a Brick Work export file')


def _read_members(zf, infos):
    """The bytes of every member, each read capped to defeat forged zip size headers."""
    raw_members, remaining = {}, MAX_UNCOMPRESSED_BYTES
    for info in infos:
        cap = min(info.file_size, remaining)
        try:
            with zf.open(info) as fh:
                data = fh.read(cap + 1)
        except (zipfile.BadZipFile, OSError, EOFError, RuntimeError, zlib.error):
            raise errors.ValidationFailed('This is not a Brick Work export file') from None
        if len(data) > cap:
            raise errors.ValidationFailed('Export file exceeds uncompressed size limit')
        remaining -= len(data)
        raw_members[info.filename] = data
    return raw_members


def _scalar(value):
    """A value an imported id or reference part may be: text, a whole number SQLite can hold, or none (not a list, object or float)."""
    if isinstance(value, str):
        try:
            value.encode('utf-8')                                  # a lone surrogate from JSON cannot be bound to SQLite
        except UnicodeEncodeError:
            return False
        return True
    return value is None or (isinstance(value, int) and not isinstance(value, bool) and -2**63 <= value < 2**63)


def _manifest_of(raw):
    """The manifest of an export file: its format, version and sections checked."""
    try:
        manifest = json.loads(raw.decode('utf-8'))
    except (ValueError, RecursionError):      # bad UTF-8 or JSON, a number too long to read (#1299), nesting too deep (#1250)
        raise errors.ValidationFailed('This is not a Brick Work export file') from None
    if not isinstance(manifest, dict) or manifest.get('format') != own_export.FORMAT:
        raise errors.ValidationFailed('This is not a Brick Work export file')
    version = manifest.get('format_version')
    if type(version) is not int or version < 1:
        raise errors.ValidationFailed('This is not a Brick Work export file')
    if version > own_export.FORMAT_VERSION:
        raise errors.ValidationFailed('This file is from a newer Brick Work · update first')
    if not isinstance(manifest.get('counts'), (dict, type(None))):     # #1306: read with .get() per table
        raise errors.ValidationFailed('This is not a Brick Work export file')
    sections = manifest.get('sections')
    if not isinstance(sections, list) or not sections or any(not isinstance(s, str) or s not in own_export.ALL_SECTIONS for s in sections):
        raise errors.ValidationFailed('Export manifest has unknown sections')
    return manifest


def _jsonl_rows(filename, raw):
    """The rows of one data member: UTF-8 text, one JSON object a line, blank lines skipped."""
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        raise errors.ValidationFailed(f'{filename}: not valid UTF-8') from None
    rows = []
    for lineno, line in enumerate(text.split('\n'), 1):          # #1306: splitlines() also breaks on U+2028, U+2029 and U+0085, which the export writes raw
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except (ValueError, RecursionError):                    # bad JSON, a number too long to read (#1299), nesting too deep (#1250)
            raise errors.ValidationFailed(f'{filename} line {lineno}: not a JSON object') from None
        if not isinstance(obj, dict):
            raise errors.ValidationFailed(f'{filename} line {lineno}: not a JSON object')
        rows.append(obj)
    return rows


def resolve_item(db, ref):
    """Return the item id in main or catalogue for an export item ref, or None."""
    if not isinstance(ref, dict) or ref.get('key') is None or ref.get('key') == '' or ref.get('local'):
        return None
    provider, namespace, key, kind = ref.get('provider'), ref.get('namespace'), ref.get('key'), ref.get('kind')
    if not provider or not namespace or not kind:
        return None
    row = db.execute(
        'SELECT id FROM main.item WHERE born_provider=? AND born_namespace=? AND born_key=? AND kind=?',
        (provider, namespace, key, kind),
    ).fetchone()
    if row is not None:
        return items._merged_target(db, row[0])
    if has_catalogue(db):
        row = db.execute(
            'SELECT id FROM catalogue.item WHERE born_provider=? AND born_namespace=? AND born_key=? AND kind=? '
            'AND retired_at IS NULL AND id NOT IN (SELECT id FROM main.item)',
            (provider, namespace, key, kind),
        ).fetchone()
        if row is not None:
            return row[0]
    return None


def resolve_color(db, ref):
    """Return the colour id in main or catalogue for an export colour ref, or None."""
    if not isinstance(ref, dict) or ref.get('local'):
        return None
    provider, key = ref.get('provider'), ref.get('key')
    if not provider or key is None or key == '':
        return None
    return add.colour_by_key(db, provider, key)


def _norm(value, is_bool=False):
    if is_bool:
        return bool(value) if value is not None else False
    if value == '':
        return None
    if isinstance(value, bool):
        return int(value)
    return value


def _item_sig(ref):
    if not isinstance(ref, dict):
        return None
    key, number = ref.get('key'), ref.get('custom_number')
    return (ref.get('provider'), ref.get('namespace'), key, bool(ref.get('local')), ref.get('kind'),
            ref.get('name') if key is None else None, own_import_custom.fold(number) if isinstance(number, str) else number)


def _color_sig(ref):
    if ref is None:
        return None
    if not isinstance(ref, dict):
        return ('invalid',)
    return (ref.get('provider'), ref.get('key'))


def _row_name(row):
    if isinstance(row.get('versions'), list):                    # a custom set's own row
        return own_import_custom.label(row)
    if row.get('name') is not None:
        return row['name']
    item = row.get('item')
    if isinstance(item, dict):
        key, title = item.get('custom_number') or item.get('key'), item.get('name')
        if key and title:
            return f'{key} {title}'
        return title or key or row.get('id') or ''
    return row.get('id') or ''


row_name = _row_name


def _order_storage(rows):
    """Order storage rows parents-first so child rows see planned parents."""
    by_id = {r['id']: r for r in rows if isinstance(r.get('id'), str)}
    ordered, done, remaining = [], set(), list(rows)
    while remaining:
        ready = [r for r in remaining if not _scalar(r.get('parent_id')) or r.get('parent_id') not in by_id or r.get('parent_id') in done]
        if not ready:
            ready = [remaining[0]]
        ready_objs = {id(r) for r in ready}
        for r in ready:
            ordered.append(r)
            if isinstance(r.get('id'), str):
                done.add(r['id'])
        remaining = [r for r in remaining if id(r) not in ready_objs]
    return ordered


def _existing_rows(db, table):
    cols = ['id', *PLAIN_FIELDS[table], 'archived_at']
    if table in ('copy', 'stock', 'wish'):
        cols.append('item_id')
    if table in ('stock', 'wish'):
        cols.append('color_id')
    if table == 'copy':
        cols.append('(SELECT v.seq FROM main.custom_item_version v WHERE v.id=copy.custom_version_id) AS custom_seq')
    return {r['id']: dict(r) for r in db.execute(f"SELECT {', '.join(cols)} FROM main.{table}")}


def _try_norm(fn, value):
    if value is None:
        return None
    try:
        return fn(value)
    except (ValueError, TypeError):
        return value


def _norm_price(value):
    return _try_norm(collection._price, value) if _is_valid_price(value) else value


def _differs(table, row, existing, main_items, main_colors, skip=()):
    if table == 'lot':
        price, currency = row.get('purchase_price'), row.get('purchase_currency')
        if price is None or not currency:
            price, currency = None, None
        row = {**row, 'purchase_price': price, 'purchase_currency': currency}
    price_cols = {col for col, _, _ in _MONEY_PAIRS.get(table, ())}
    date_cols = {'purchase_date'} if table in ('copy', 'stock', 'lot') else ()
    field_val = lambda rec, f: _norm(  # noqa: E731
        _norm_price(rec.get(f)) if f in price_cols else _try_norm(collection._date, rec.get(f)) if f in date_cols else rec.get(f),
        f in BOOL_FIELDS)
    diffs = [f for f in PLAIN_FIELDS[table] if f not in skip and field_val(existing, f) != field_val(row, f)]
    if table in ('copy', 'stock', 'wish'):
        if _item_sig(main_items.get(existing['item_id'])) != _item_sig(row.get('item')):
            diffs.append('item')
    if table == 'copy':
        refs = (main_items.get(existing['item_id']), row.get('item'))
        if any(isinstance(r, dict) and 'custom_number' in r for r in refs) and existing['custom_seq'] != row.get('custom_version'):
            diffs.append('custom_version')
    if table in ('stock', 'wish'):
        live_color = main_colors.get(existing['color_id']) if existing['color_id'] is not None else None
        if _color_sig(live_color) != _color_sig(row.get('color')):
            diffs.append('color')
    if existing['archived_at'] is not None:
        diffs.append('archived_at')
    return diffs


def _line_lists(lines):
    """`(figures, parts, unmatched)` of a copy's `lines`: each list as given, or empty and counted as one unmatched line when it is not a list.
    Single place for the shape check, used by the plan's count and by the apply, so both agree."""
    figures, parts, unmatched = lines.get('figures') or [], lines.get('parts') or [], 0
    if not isinstance(figures, (list, tuple)):
        figures, unmatched = [], unmatched + 1
    if not isinstance(parts, (list, tuple)):
        parts, unmatched = [], unmatched + 1
    return figures, parts, unmatched


def _stand_in_list(part):
    """`(stand_ins, unmatched)` of a part line: its `substitutes` as given, or empty and counted as one unmatched line when it is not a list.
    A missing key or None is an empty list (old exports have none)."""
    subs = part.get('substitutes')
    if subs is None:
        return [], 0
    if not isinstance(subs, (list, tuple)):
        return [], 1
    return subs, 0


def _usable_stand_in(sub, line_item, line_color, find_item, find_color, db=None):
    """`(item_id, color_id, quantity)` of a stand-in the import may write for a line, or None: the line's item in another colour, or an alternate or mould variant of it (#1511), a whole quantity above 0."""
    if not isinstance(sub, dict):
        return None
    item_id, color_id, quantity = find_item(sub.get('item')), find_color(sub.get('color')), sub.get('quantity')
    if item_id is None or color_id is None:
        return None
    if item_id == line_item:
        if color_id == line_color:
            return None
    else:
        from .set_scoring import alternates_of
        if db is None or not has_catalogue(db) or item_id not in alternates_of(db, line_item):
            return None
    if type(quantity) is not int or not 0 < quantity < 2**63:
        return None
    return item_id, color_id, quantity


def _count_unmatched_lines(table, row, find_item, find_color, db=None):
    unmatched = 0
    if table == 'copy':
        lines = row.get('lines')
        if not isinstance(lines, dict):
            return 0
        figures, parts, unmatched = _line_lists(lines)          # #1250: a number or object where a list goes counts as one unmatched line
        for fig in figures:
            if not isinstance(fig, dict) or find_item(fig.get('item')) is None:
                unmatched += 1
        for part in parts:
            if not isinstance(part, dict):
                unmatched += 1
                continue
            bad_fig = part.get('figure') is not None and find_item(part.get('figure')) is None
            line_item, line_color = find_item(part.get('item')), find_color(part.get('color'))
            subs, bad = _stand_in_list(part)
            unmatched += bad
            if line_item is None or line_color is None or bad_fig:
                unmatched += 1 + len(subs)
                continue
            unmatched += sum(1 for sub in subs if _usable_stand_in(sub, line_item, line_color, find_item, find_color, db) is None)
    elif table == 'stock':
        lines = row.get('lines')
        if not isinstance(lines, list):
            return 0
        for part in lines:
            if not isinstance(part, dict) or find_item(part.get('item')) is None or find_color(part.get('color')) is None:
                unmatched += 1
    return unmatched


def _is_valid_price(value):
    return type(value) is int or (isinstance(value, str) and value.isascii() and value == value.strip())


_MONEY_PAIRS = {
    'copy': (('purchase_price', 'purchase_currency', 'Price'),
             ('current_value', 'current_value_currency', 'Current value')),
    'stock': (('purchase_price', 'purchase_currency', 'Price'),),
    'wish': (('max_price', 'max_price_currency', 'Max price'),
             ('max_price_boxed', 'max_price_boxed_currency', 'Boxed max price')),
    'lot': (('purchase_price', 'purchase_currency', 'Price'),),
}


def _whole(row, name, low=0):
    value = row.get(name)
    return value is None or (type(value) is int and low <= value < 2**63)      # #1299: the store binds 64 bits


def _value_problem(table, row):
    """Kinds, conditions and completeness come from add.py's constants ('' stays refused). Name a value the store would refuse, so a row is never promised as new when it cannot be written."""
    # Five checks in this order, the first reason wins: a new check goes into its helper, not back into this body.
    for check in (_shape_problem, _money_problem, _date_problem, _copy_state_problem, _field_problem):
        problem = check(table, row)
        if problem:
            return problem
    return None


def _shape_problem(table, row):
    if table in ('stock', 'wish'):
        kinds = add.KINDS if table == 'wish' else tuple(k for k in add.KINDS if k != 'set')
        if row.get('kind') not in kinds:
            return 'This kind of row cannot be imported here'
        if row.get('quantity') is None or not _whole(row, 'quantity', 1):
            return 'Quantity must be a whole number'
        if (row.get('kind') == 'part') != (row.get('color') is not None):
            return 'Only a part has a colour'
    if table == 'stock':
        if not _whole(row, 'missing') or not _whole(row, 'damaged'):
            return 'Missing and damaged must be whole numbers'
        if type(row.get('quantity')) is int and type(row.get('missing')) is int and row['missing'] > row['quantity']:
            return 'Missing is more than the quantity'
    if table in ('storage', 'place', 'flag', 'lot', 'wishlist'):
        if not (isinstance(row.get('name'), str) and row['name'].strip()):
            return 'It has no name'
        if not _scalar(row['name']):                               # #1299: a lone surrogate cannot be bound
            return 'Name must be text'
    conditions = {'copy': add.CONDITIONS['owned'], 'stock': add.CONDITIONS['loose'], 'wish': add.CONDITIONS['wishlist']}
    if table in conditions and row.get('condition') not in (None, *conditions[table]):
        return 'This condition is not one this install knows'
    if table == 'copy' and row.get('rating') is not None and not (type(row['rating']) is int and 1 <= row['rating'] <= 5):
        return 'Rating must be 1 to 5'
    if table == 'wish' and row.get('priority') is not None and not (type(row['priority']) is int and 1 <= row['priority'] <= 999):
        return 'Priority must be 1 to 999'
    return None


_FLAG_KINDS = ('status', 'tag', 'owner')                         # store4 flag.kind CHECK
_FIGURE_MAX = 2**31 - 1                                         # times a part list's count, it stays far inside 64 bits
_NOTE_TABLES = ('storage', 'lot', 'wishlist', 'copy', 'stock', 'wish')


def _bindable(value):
    """A value SQLite stores in a TEXT column: None, a number that fits, or a string without a lone surrogate. Lists and objects are not."""
    return _scalar(value) or isinstance(value, (bool, float))


def _integer(value, low=None):
    """None or an int (a bool binds as 0 or 1) that fits SQLite's 64 bits, at least `low` when given."""
    return value is None or (isinstance(value, int) and -2**63 <= value < 2**63 and (low is None or value >= low))


def _count(value):
    """Apply reads a line's missing and damaged with `int(value or 0)` and caps them at the line's quantity, so anything `int()` takes is fine."""
    try:
        int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return False
    return True


def _line_counts_problem(table, row, find_item, find_color):
    """Missing and damaged on the copy figure and part lines and stock part lines Apply matches: it reads them with `int()` once a
    line matches, and counts a line that does not match as unmatched without reading them, so only matched lines are checked."""
    lines = row.get('lines')
    if table == 'copy' and isinstance(lines, dict):
        figures, parts, _bad = _line_lists(lines)
        entries = [(fig, ('missing',)) for fig in figures if isinstance(fig, dict) and find_item(fig.get('item')) is not None]
    elif table == 'stock' and isinstance(lines, list):
        entries, parts = [], lines
    else:
        return None
    for part in parts:
        if not isinstance(part, dict) or find_item(part.get('item')) is None or find_color(part.get('color')) is None:
            continue
        if table == 'copy' and part.get('figure') is not None and find_item(part.get('figure')) is None:
            continue                                               # a copy matches on the figure too; a stock line never reads it
        entries.append((part, ('missing', 'damaged')))
    for entry, names in entries:
        if not all(_count(entry.get(name)) for name in names):
            return 'Missing and damaged on a line must be whole numbers'
        if table == 'copy' and not _count(entry.get('lent')):
            return 'Lent on a line must be a whole number'
    return None


def _field_problem(table, row):
    """#1299: values Apply writes as given, which the store would refuse or Python could not convert."""
    if table == 'flag' and row.get('kind') not in _FLAG_KINDS:
        return 'Flag kind must be status, tag or owner'
    if table in _NOTE_TABLES and not _bindable(row.get('note')):
        return 'Note must be text'
    if table == 'place' and row.get('kind') not in (None, *ledger.PLACE_KINDS):
        return 'This kind of place is not one this install knows'
    if table == 'storage' and row.get('type') not in (None, *ledger.STORAGE_TYPES):
        return 'This storage type is not one this install knows'
    if table == 'wishlist' and not _integer(row.get('sort')):
        return 'Sort must be a whole number'
    if table == 'wish' and not _integer(row.get('qty_filled_manual'), 0):
        return 'Filled by hand must be a whole number, zero or more'
    if table in ('copy', 'stock', 'wish') and not isinstance(row.get('flags'), (type(None), list)):
        return 'Flags must be a list'                              # Apply walks them; a number cannot be walked, a string walks its letters
    if table == 'stock' and row.get('kind') == 'minifigure' and type(row.get('quantity')) is int and row['quantity'] > _FIGURE_MAX:
        return 'Quantity is too large for a minifigure'            # each part line is the figure quantity times its count
    return None


def _money_problem(table, row):
    if table in ('copy', 'stock') and row.get('purchase_price') is not None and not row.get('purchase_currency'):
        return 'A price needs its currency'
    for price_col, currency_col, label in _MONEY_PAIRS.get(table, ()):
        price, currency = row.get(price_col), row.get(currency_col)
        if price is not None:
            if not _is_valid_price(price):
                return f'{label} must be zero or more'
            try:
                collection._price(price, label)
            except ValueError:
                return f'{label} must be zero or more'
        if table in ('copy', 'stock') and price_col == 'purchase_price' and price is None and currency:
            return 'A currency needs its price'
        if price is not None and currency:
            try:
                valid_currency = isinstance(currency, str) and currency == collection._currency(currency)
            except ValueError:
                valid_currency = False
            if not valid_currency:
                return 'Currency must be 3 to 8 capital letters'
    return None


def _date_problem(table, row):
    if table in ('copy', 'stock', 'lot'):
        date = row.get('purchase_date')
        if date is not None:
            if not isinstance(date, str):
                return 'Purchase date is not a valid date'
            try:
                collection._date(date)
            except ValueError:
                return 'Purchase date is not a valid date'
    return None


def _copy_state_problem(table, row):
    if table == 'copy':
        if row.get('completeness') not in (None, *(c for c in add.COMPLETENESS if c)):
            return 'Completeness must be sealed, complete or incomplete'
        if row.get('completeness_source') not in (None, 'manual', 'derived'):
            return 'Completeness source must be manual or derived'
        if row.get('checked_by') not in (None, 'rebrickable'):
            return 'Checked by must be rebrickable'
        if row.get('build_state') not in (None, *build_state.STATES):          # a tuple: a list or object from the file is compared, not hashed
            return 'Build state must be built, in_progress, disassembled or parted_out'
        if row.get('completeness') == 'sealed' and row.get('build_state') is not None:
            return 'A sealed copy has no build state'
        kept = row.get('kept_copies')
        if kept is not None and not (type(kept) is int and 2 <= kept < 2**63):          # 64 bits, as SQLite holds
            return 'Kept copies must be a whole number of at least 2'
    return None


def _imported(db):
    """File row ids an earlier, not undone own-file import placed here (the store mints a copy's id, so the file's id is only in the receipt)."""
    found = set()
    for row in db.execute(f"""SELECT e.new_value FROM main.event e WHERE e.entity_kind='import' AND e.field='receipt'
                              AND NOT {undoing.undone_sql('e')}"""):
        receipt = json.loads(row[0])
        if receipt.get('source') == SOURCE:
            found.update(receipt.get('origin', {}))
    return found


def _tables_in(manifest):
    """The tables an export file holds, from its manifest's sections; None when the manifest does not say."""
    sections = (manifest or {}).get('sections')
    if not isinstance(sections, list):
        return None
    found = {t for t in WRITE_ORDER if TABLE_SECTION[t] in sections}
    if (manifest.get('counts') or {}).get(own_import_custom.TABLE):          # written only when there is one
        found.add(own_import_custom.TABLE)
    return found


def _live_pile(db, row, item_id, color_id):
    # The single place for the live stock pile a row would merge into: use it, do not write a copy.
    return db.execute(
        'SELECT 1 FROM main.stock WHERE item_id=? AND color_id IS ? AND condition IS ? AND lot_id IS ? AND storage_id IS ? '
        'AND kind!=? AND archived_at IS NULL',
        (item_id, color_id, row.get('condition'), row.get('lot_id'), row.get('storage_id'), 'minifigure')).fetchone()


def _live_wish(db, list_id, item_id, color_id):
    # The single place for the live wish a row would merge into: use it, do not write a copy.
    return db.execute(
        'SELECT 1 FROM main.wish WHERE wishlist_id=? AND item_id=? AND color_id IS ? AND archived_at IS NULL',
        (list_id, item_id, color_id)).fetchone()


def _new_row_reason(db, table, row, live_ids, planned_new, find_item, find_color, custom_sets):
    """Why a row not yet here cannot be added, as (reason, item_id, color_id); reason is None when it can."""
    reason = None
    for col, parent_table, required in PARENTS.get(table, ()):
        pid = row.get(col)
        if pid is None:
            if required:
                reason = f'Missing {parent_table}'
                break
        elif not _scalar(pid) or (pid not in live_ids[parent_table] and pid not in planned_new[parent_table]):     # #1250: a list or object id
            reason = f'Parent {parent_table} not found'
            break
    if reason is None:
        reason = _value_problem(table, row) or _line_counts_problem(table, row, find_item, find_color)
    item_id = color_id = None
    if reason is None and table in ('copy', 'stock', 'wish'):
        item_ref = row.get('item')
        number = item_ref.get('custom_number') if isinstance(item_ref, dict) else None
        custom = isinstance(number, str) and _scalar(number) and item_ref.get('kind') == 'set'                    # #1878: found by the custom set's number
        if not custom and (not isinstance(item_ref, dict) or item_ref.get('key') is None or item_ref.get('key') == ''
                           or item_ref.get('local')):
            reason = 'No number to find it by'
        else:
            item_id = find_item(item_ref)
            if item_id is None:
                reason = custom_sets.missing_reason(number) if custom else f"Item {item_ref.get('key')} not found in this catalogue"
            elif table == 'copy' and item_ref.get('kind') != 'set':
                reason = 'Copy item must be a set'
            elif table in ('stock', 'wish') and row.get('kind') and item_ref.get('kind') != row.get('kind'):
                reason = f"Item kind {item_ref.get('kind')} does not match {row.get('kind')}"
            elif table == 'copy' and custom:
                reason = custom_sets.copy_reason(row, item_id)
    if reason is None and table in ('stock', 'wish'):
        color_ref = row.get('color')
        if color_ref is not None:
            color_id = find_color(color_ref)
            if color_id is None:
                reason = 'Colour not found in this catalogue'
        elif row.get('kind') == 'part':
            reason = 'Part requires a colour'
    return reason, item_id, color_id


def _already_here(db, table, row, item_id, color_id):
    # The single place for "the store already holds this row": one live pile per item, colour, condition, lot and storage, one live wish per list, item and colour; use it rather than writing a copy.
    if table == 'stock':
        return row.get('kind') != 'minifigure' and bool(_live_pile(db, row, item_id, color_id))
    if table == 'wish':
        return bool(_live_wish(db, row.get('wishlist_id'), item_id, color_id))
    return False


def _own_model_ok(entry):
    """Whether an own-model entry of a file has the shape the export writes."""
    item = entry.get('item')
    if not isinstance(item, dict):
        return False
    if not all(_scalar(v) or (k == 'local' and isinstance(v, bool)) for k, v in item.items()):      # `local` is the one true or false part
        return False
    if not any(isinstance(item.get(k), str) and item[k] for k in ('key', 'name')):
        return False
    texts = [entry.get(k) for k in ('name', 'builder', 'licence', 'link', 'file_name')]
    if not all(v is None or (isinstance(v, str) and _scalar(v)) for v in texts):
        return False
    return bool(entry.get('file_name'))


def _keep_own_models(parsed_tables, manifest, kept_tables):
    """Check the optional own-model member and keep its entries in the plan's tables."""
    declared = (manifest.get('counts') or {}).get(LISTED)
    if LISTED not in parsed_tables:
        if type(declared) is int and declared > 0:
            raise errors.ValidationFailed(f'Export file is missing data/{LISTED}.jsonl')
        return
    entries = list(parsed_tables[LISTED])
    for number, entry in enumerate(entries, 1):
        if not _own_model_ok(entry):
            raise errors.ValidationFailed(f'data/{LISTED}.jsonl line {number}: not a valid own model')
    if type(declared) is int and declared != len(entries):
        raise errors.ValidationFailed(f'data/{LISTED}.jsonl holds {len(entries)} rows and the manifest says {declared}')
    kept_tables[LISTED] = entries


def _own_model_label(entry):
    item = entry['item']
    where = next(item[k] for k in ('key', 'name') if isinstance(item.get(k), str) and item[k])
    return f"{entry.get('name') or entry['file_name']} ({where})"


def _list_own_models(entries, counts, rows_out, new_rows, unresolved):
    """Add the own models to a classification: every one is unresolved and none is new."""
    counts[LISTED] = {'new': 0, 'here': 0, 'difference': 0, 'unresolved': len(entries)}
    rows_out[LISTED] = [
        {'id': None, 'name': _own_model_label(entry), 'status': 'unresolved', 'reason': OWN_MODEL_REASON}
        for entry in entries[:ROW_CAP]
    ]
    new_rows[LISTED] = []
    for row in rows_out[LISTED][:max(ROW_CAP - len(unresolved), 0)]:
        unresolved.append({'table': LISTED, 'id': row['id'], 'reason': row['reason']})


def _needed_support_names(view_rows):
    """Names of storage, place, lot and flag targets referenced by `view_rows` filters."""
    needed = {t: set() for t in SUPPORT_TABLES}
    id_table = own_export.VIEW_TARGETS
    for row in view_rows:
        filters = row.get('filters')
        if not isinstance(filters, dict):
            continue
        for key, value in filters.items():
            if key not in id_table or not isinstance(value, str):
                continue
            text = value.strip()
            if not text or text in saved_views.SPECIAL_VALUES.get(key, ()):
                continue
            needed[id_table[key]].add(text)
    return needed


def _keep_views_and_support(parsed_tables, manifest, chosen, kept_tables):
    """Check the `saved_view` member and keep supporting rows its views need when their section is not chosen."""
    if VIEWS not in parsed_tables:
        raise errors.ValidationFailed(f'Export file is missing data/{VIEWS}.jsonl')
    view_rows = list(parsed_tables[VIEWS])
    declared = (manifest.get('counts') or {}).get(VIEWS)
    if type(declared) is int and declared != len(view_rows):
        raise errors.ValidationFailed(f'data/{VIEWS}.jsonl holds {len(view_rows)} rows and the manifest says {declared}')
    kept_tables[VIEWS] = view_rows
    needed = _needed_support_names(view_rows)
    needed_ids = {t: set() for t in SUPPORT_TABLES}
    for owner in ('lot', 'copy', 'stock', 'wish'):
        for row in kept_tables.get(owner, ()):
            for col, parent_table, _ in PARENTS.get(owner, ()):
                if parent_table in needed_ids and isinstance(row.get(col), str):
                    needed_ids[parent_table].add(row[col])
            flags = row.get('flags')
            if isinstance(flags, list):
                needed['flag'].update(n.strip() for n in flags if isinstance(n, str) and n.strip())
    for table in SUPPORT_TABLES:
        if table in kept_tables or table not in parsed_tables:
            continue
        all_rows = list(parsed_tables[table])
        declared_t = (manifest.get('counts') or {}).get(table)
        if type(declared_t) is int and declared_t != len(all_rows):
            raise errors.ValidationFailed(f'data/{table}.jsonl holds {len(all_rows)} rows and the manifest says {declared_t}')
        wanted = needed[table]
        wanted_ids = needed_ids[table]
        if not wanted and not wanted_ids:
            continue
        if table == 'flag':
            norm_wanted = {shared.norm(n) for n in wanted}
            picked = [dict(r) for r in all_rows if isinstance(r.get('name'), str) and (r['name'] in wanted or shared.norm(r['name']) in norm_wanted)]
        else:
            picked = [dict(r) for r in all_rows if (isinstance(r.get('name'), str) and r['name'] in wanted) or (isinstance(r.get('id'), str) and r['id'] in wanted_ids)]
        if table == 'storage':
            by_id = {r['id']: r for r in all_rows if isinstance(r.get('id'), str)}
            have = {r['id'] for r in picked if isinstance(r.get('id'), str)}
            for row in list(picked):
                parent = row.get('parent_id')
                while isinstance(parent, str) and parent in by_id and parent not in have:     # the parents come along
                    have.add(parent)
                    picked.append(dict(by_id[parent]))
                    parent = by_id[parent].get('parent_id')
            picked = _order_storage(picked)
        if picked:
            kept_tables[table] = picked
    support_ids = {t: {r['id'] for r in kept_tables[t] if isinstance(r.get('id'), str)} for t in SUPPORT_TABLES if t in kept_tables}
    for table, column, parent in own_export.REFERENCES:
        if table not in SUPPORT_TABLES or TABLE_SECTION[table] in chosen or table not in kept_tables:
            continue
        known = support_ids.get(parent, set())
        for r in kept_tables[table]:
            if r.get(column) is not None and _scalar(r[column]) and r[column] not in known:     # a list or object is refused later
                r[column] = None


def _view_hints(raw):
    """The well-formed part of a view row's `hints`: per filter key a storage parent path or a flag kind."""
    out = {}
    for key, hint in (raw.items() if isinstance(raw, dict) else ()):
        if not isinstance(hint, dict):
            continue
        path, kind = hint.get('path'), hint.get('kind')
        if isinstance(path, list) and all(isinstance(name, str) for name in path):
            out[key] = {'path': path}
        elif isinstance(kind, str) and kind in _FLAG_KINDS:
            out[key] = {'kind': kind}
    return out


def _support_here(db, parsed_tables, support):
    """Match the supporting rows of views with what the target holds: `(here, unclear)`.
    `here` maps a file row id to the live id it stands for; `unclear` holds the file row ids whose name the target has
    more than once with nothing to tell which is meant: such a row is not created."""
    here, unclear = {t: {} for t in support}, {t: set() for t in support}
    for table in support:
        rows = [r for r in parsed_tables[table]
                if isinstance(r.get('id'), str) and isinstance(r.get('name'), str) and _scalar(r['name'])]
        if table == 'flag':
            live = {(shared.norm(r['name']), r['kind']): r['id']
                    for r in db.execute('SELECT id, name, kind FROM main.flag WHERE archived_at IS NULL ORDER BY id DESC')}
            for r in rows:
                key = (shared.norm(r['name']), r.get('kind') if isinstance(r.get('kind'), str) else None)
                if key in live:
                    here[table][r['id']] = live[key]
            continue
        parent = ', parent_id' if table == 'storage' else ''
        live_rows = [dict(r) for r in db.execute(f'SELECT id, name{parent} FROM main.{table} WHERE archived_at IS NULL ORDER BY id')]
        live_paths, file_paths = own_export.storage_paths(live_rows), own_export.storage_paths(rows)
        by_name = {}
        for r in live_rows:
            by_name.setdefault(r['name'], []).append(r['id'])
        for r in rows:
            found = by_name.get(r['name'], [])
            if table == 'storage':
                same = [i for i in found if live_paths[i] == file_paths[r['id']]]
            else:
                same = found
            if len(same) == 1:
                here[table][r['id']] = same[0]
            elif found and (table != 'storage' or len(same) > 1):
                unclear[table].add(r['id'])    # a box of this name under another parent is another box: it is created from the file
    return here, unclear


def _view_targets(db, new_rows):
    """What a view filter can name once the import is written: the live rows and the planned new ones."""
    out = {}
    for table, columns in (('storage', 'id, name, parent_id'), ('place', 'id, name'), ('lot', 'id, name'), ('flag', 'id, name, kind')):
        rows = [dict(r) for r in db.execute(f'SELECT {columns} FROM main.{table} WHERE archived_at IS NULL ORDER BY id')]
        planned = [entry['row'] for entry in new_rows.get(table, ())]
        if table == 'flag':                                       # as `_write_plain_tables`: one flag per name and kind
            taken = {(shared.norm(r['name']), r['kind']) for r in rows}
            for row in planned:
                key = (shared.norm(row['name']), row.get('kind'))
                if key not in taken:
                    taken.add(key)
                    rows.append(row)
        else:
            rows.extend(planned)
        out[table] = rows
    paths = own_export.storage_paths(out['storage'])
    out['storage'] = [dict(row, path=paths.get(row['id'], [])) for row in out['storage']]
    return out


def _bind_view(targets, filters, hints):
    """`(filters with target ids, None)`, or `(None, reason)` when a name cannot be told apart. A name the target does
    not have stays as it is, so the view shows it as gone."""
    bound = dict(filters)
    for key, value in filters.items():
        table = own_export.VIEW_TARGETS.get(key)
        if table is None or value in saved_views.SPECIAL_VALUES.get(key, ()):
            continue
        hint = hints.get(key, {})
        if table == 'flag':
            folded = shared.norm(value)
            found = [r for r in targets[table] if shared.norm(r['name']) == folded]
            if 'kind' in hint:
                found = [r for r in found if r['kind'] == hint['kind']]
            elif key == 'tag':
                found = [r for r in found if r['kind'] == 'tag'] or found
            unclear = len({r['kind'] for r in found}) > 1
            found = [r for r in found if r['name'] == value] or found
        else:
            found = [r for r in targets[table] if r['name'] == value]
            if table == 'storage' and 'path' in hint:
                matching = [r for r in found if r['path'] == hint['path']]
                if matching:
                    found = matching
                elif found:
                    return None, VIEW_AMBIGUOUS.format(table, value) if len(found) > 1 else VIEW_STORAGE_PATH.format(value)
            unclear = len(found) > 1
        if unclear:
            return None, VIEW_AMBIGUOUS.format('tag' if key == 'tag' else table, value)
        if found:
            bound[key] = found[0]['id']
    return bound, None


def _prune_support(new_rows, counts, support):
    """Keep only the supporting rows that an added view, lot, copy, stock line or wish uses, with what those rows hang on."""
    keep = {value for entry in new_rows.get(VIEWS, ()) for key, value in entry['row']['filters'].items()
            if key in saved_views.ID_FILTERS}
    keep_flags = set()
    for table in ('lot', 'copy', 'stock', 'wish'):
        if table in support:
            continue
        for entry in new_rows.get(table, ()):
            row = entry['row']
            keep.update(row[col] for col, _, _ in PARENTS.get(table, ()) if isinstance(row.get(col), str))
            flags = row.get('flags')
            if isinstance(flags, list):
                keep_flags.update(shared.norm(name) for name in flags if isinstance(name, str))
    for table in ('lot', 'storage', 'place', 'flag'):             # a lot first: it names a storage and a place
        if table not in support:
            continue
        kept = []
        for entry in reversed(new_rows[table]):                   # children before parents
            row = entry['row']
            needed = row['id'] in keep or (table == 'flag' and isinstance(row.get('name'), str) and shared.norm(row['name']) in keep_flags)
            if needed:
                kept.append(entry)
                keep.update(row[col] for col, _, _ in PARENTS.get(table, ()) if isinstance(row.get(col), str))
        counts[table]['new'] -= len(new_rows[table]) - len(kept)
        new_rows[table] = kept[::-1]


def _check_view_row(row):
    """Validate a `saved_view` row from an export file; returns `(cleaned_dict, reason)`.
    Unknown top-level columns are ignored; id-based filter targets are resolved by `_bind_view`."""
    raw_name = row.get('name')
    if not isinstance(raw_name, str) or not _scalar(raw_name):
        return None, saved_views.NAME_EMPTY
    try:
        name = saved_views._check_name(raw_name)
    except errors.ValidationFailed as exc:
        return None, str(exc)
    raw_query = row.get('query')
    if raw_query is not None and (not isinstance(raw_query, str) or not _scalar(raw_query)):
        return None, 'Search text must be text'
    try:
        query = saved_views._check_query(raw_query)
    except errors.UnknownFilter as exc:
        return None, str(exc)
    raw_sort = 'number' if row.get('sort') is None else row.get('sort')
    raw_direction = 'asc' if row.get('direction') is None else row.get('direction')
    try:
        sort, direction = saved_views._check_sort(raw_sort, raw_direction)
    except errors.UnknownFilter as exc:
        return None, str(exc)
    raw_filters = row.get('filters')
    if raw_filters is None:
        raw_filters = {}
    if not isinstance(raw_filters, dict):
        return None, 'Filters must be an object'
    filters = {}
    for key, value in raw_filters.items():
        if not isinstance(key, str) or key not in saved_views.SETS_FILTERS:
            return None, 'Unknown filter'
        if value is None:
            continue
        if not isinstance(value, str) or not _scalar(value):
            return None, 'Filter value must be text'
        if len(value) > saved_views.MAX_TEXT:
            return None, 'Filter value is too long'
        text = value.strip()
        if not text:
            continue
        if key == 'missing_over':
            try:
                text = str(listing._missing_over_value(text))
            except (errors.UnknownFilter, ValueError) as exc:
                return None, str(exc)
        elif key in saved_views.FIXED_CHOICES and text not in saved_views.FIXED_CHOICES[key]:
            return None, 'Unknown filter value'
        filters[key] = text
    return dict(name=name, query=query, filters=filters, sort=sort, direction=direction, hints=_view_hints(row.get('hints'))), None


def _classify_views(db, view_rows, targets, counts, rows_out, new_rows, unresolved):
    """Classify saved views by casefolded name against live views; never overwrites an existing name."""
    existing_names = {
        r[0].casefold()
        for r in db.execute('SELECT name FROM main.saved_view WHERE archived_at IS NULL')
    }
    t_counts = {'new': 0, 'here': 0, 'difference': 0, 'unresolved': 0}
    t_rows, t_new = [], []
    for row in view_rows:
        cleaned, reason = _check_view_row(row)
        if reason is not None:
            t_counts['unresolved'] += 1
            if len(unresolved) < ROW_CAP:
                unresolved.append({'table': VIEWS, 'id': None, 'reason': reason})
            if len(t_rows) < ROW_CAP:
                t_rows.append({'id': None, 'name': _row_name(row), 'status': 'unresolved', 'reason': reason})
            continue
        folded = cleaned['name'].casefold()
        if folded in existing_names:
            bound, reason = None, saved_views.NAME_TAKEN
        else:
            bound, reason = _bind_view(targets, cleaned['filters'], cleaned['hints'])
        if reason is not None:
            t_counts['unresolved'] += 1
            if len(unresolved) < ROW_CAP:
                unresolved.append({'table': VIEWS, 'id': None, 'reason': reason})
            if len(t_rows) < ROW_CAP:
                t_rows.append({'id': None, 'name': cleaned['name'], 'status': 'unresolved', 'reason': reason})
            continue
        cleaned['filters'] = bound
        t_counts['new'] += 1
        existing_names.add(folded)
        t_new.append({'row': cleaned, 'item_id': None, 'color_id': None})
    counts[VIEWS] = t_counts
    rows_out[VIEWS] = t_rows
    new_rows[VIEWS] = t_new


def _classify(db, parsed_tables, chosen, in_file=None):
    """Classify rows against the live store and return counts, rows, new entries and resolvers."""
    # The loop keeps the id checks, record and the planned-new bookkeeping: a new reason goes into _new_row_reason, not back into this body.
    selected_tables = [t for t in WRITE_ORDER if TABLE_SECTION[t] in chosen or t in parsed_tables]
    live_ids = {
        t: {r[0] for r in db.execute(f'SELECT id FROM main.{t} WHERE archived_at IS NULL')}
        for t in ('storage', 'place', 'lot', 'wishlist')
    }
    support = [t for t in SUPPORT_TABLES if t in parsed_tables and TABLE_SECTION[t] not in chosen]
    support_here, support_unclear = _support_here(db, parsed_tables, support)
    need_refs = any(t in ('copy', 'stock', 'wish') for t in selected_tables)
    main_items = own_export._items(db) if need_refs else {}
    main_colors = own_export._colors(db) if need_refs else {}
    item_cache, color_cache = {}, {}

    def find_item(ref):
        if not isinstance(ref, dict):
            return None
        if 'custom_number' in ref:                                  # not cached: the key below does not tell two custom sets apart
            return custom_sets.item_id(ref)
        key = (ref.get('provider'), ref.get('namespace'), ref.get('key'), ref.get('kind'), bool(ref.get('local')))
        if not all(map(_scalar, key[:4])):                          # #1250: a list or object in a reference finds nothing
            return None
        if key not in item_cache:
            item_cache[key] = resolve_item(db, ref)
        return item_cache[key]

    def find_color(ref):
        if not isinstance(ref, dict):
            return None
        key = (ref.get('provider'), ref.get('key'), bool(ref.get('local')))
        if not all(map(_scalar, key[:2])):                          # #1250: a list or object in a reference finds nothing
            return None
        if key not in color_cache:
            color_cache[key] = resolve_color(db, ref)
        return color_cache[key]

    custom_sets = own_import_custom.classify(db, parsed_tables.get(own_import_custom.TABLE) or (), find_item, find_color,
                                             left_out=own_import_custom.TABLE not in parsed_tables and own_import_custom.TABLE in (in_file or ()))
    imported = _imported(db)
    planned_new = {t: set() for t in WRITE_ORDER}
    counts, rows_out, new_rows, unresolved = {}, {}, {}, []
    if own_import_custom.TABLE in parsed_tables:
        custom_sets.list_into(counts, rows_out, new_rows, unresolved)
    for table in selected_tables:
        table_rows = list(parsed_tables.get(table) or ())
        if table == 'storage':
            table_rows = _order_storage(table_rows)
        existing = _existing_rows(db, table)
        # a parent table the file does not hold (its section was left out at export) was written as null: not a difference
        skip = {col for col, parent_table, _ in PARENTS.get(table, ()) if parent_table not in (parsed_tables if in_file is None else in_file)}
        t_counts = {'new': 0, 'here': 0, 'difference': 0, 'unresolved': 0}
        if table in ('copy', 'stock'):
            t_counts['lines_unmatched'] = 0
        t_rows, t_new = [], []

        def record(row, status, **extra):
            t_counts[status] += 1
            if status == 'unresolved' and len(unresolved) < ROW_CAP:
                unresolved.append({'table': table, 'id': row.get('id'), 'reason': extra.get('reason')})
            if status != 'new' and len(t_rows) < ROW_CAP:
                t_rows.append({'id': row.get('id'), 'name': _row_name(row), 'status': status, **extra})

        seen_ids = set()
        for row in table_rows:
            row_id = row.get('id')
            if not isinstance(row_id, str) or not row_id:
                record(row, 'unresolved', reason='Missing row id')
                continue
            if not _scalar(row_id):                                    # #1299: a lone surrogate cannot be bound
                record(row, 'unresolved', reason='Row id must be text')
                continue
            if row_id in seen_ids:
                record(row, 'unresolved', reason='The same id twice in the file')
                continue
            seen_ids.add(row_id)
            if row_id in imported and row_id not in existing:
                record(row, 'here')
                continue
            if row_id in existing:
                diffs = _differs(table, row, existing[row_id], main_items, main_colors, skip)
                if diffs:
                    record(row, 'difference', differs=diffs)
                else:
                    record(row, 'here')
                continue
            if row_id in support_here.get(table, {}):
                record(row, 'here')
                continue
            if row_id in support_unclear.get(table, ()):
                continue                                               # the views that name it say why
            if table in support_here:
                remapped = {
                    col: support_here[parent_table][row[col]]
                    for col, parent_table, _ in PARENTS.get(table, ())
                    if isinstance(row.get(col), str) and row[col] in support_here.get(parent_table, {})
                }
                if remapped:
                    row = {**row, **remapped}
            reason, item_id, color_id = _new_row_reason(db, table, row, live_ids, planned_new, find_item, find_color, custom_sets)
            if reason is not None:
                record(row, 'unresolved', reason=reason)
                continue
            if _already_here(db, table, row, item_id, color_id):
                record(row, 'here')
                continue
            record(row, 'new')
            planned_new[table].add(row_id)
            t_new.append({'row': row, 'item_id': item_id, 'color_id': color_id})
            if table in ('copy', 'stock'):
                t_counts['lines_unmatched'] += _count_unmatched_lines(table, row, find_item, find_color, db)
        counts[table] = t_counts
        rows_out[table] = t_rows
        new_rows[table] = t_new
    if VIEWS in parsed_tables:
        _classify_views(db, parsed_tables[VIEWS], _view_targets(db, new_rows), counts, rows_out, new_rows, unresolved)
        _prune_support(new_rows, counts, support)
    if LISTED in parsed_tables:
        _list_own_models(parsed_tables[LISTED], counts, rows_out, new_rows, unresolved)
    return {
        'counts': counts,
        'rows': rows_out,
        'new': new_rows,
        'unresolved': unresolved,
        'find_item': find_item,
        'find_color': find_color,
        'custom_sets': custom_sets,
    }


def plan(db, content, sections=None, store=True):
    """Classify every row of a Brick Work export file without writing to the collection."""
    parsed = read_zip(content)
    manifest = parsed['manifest']
    if sections is None:
        chosen = [s for s in own_export.ALL_SECTIONS if s in manifest['sections']]
    else:
        chosen = own_export._parse_sections(sections)
        missing = [s for s in chosen if s not in manifest['sections']]
        if missing:
            raise errors.ValidationFailed('Section not in export file: ' + ', '.join(missing))
    selected_tables = [t for t in WRITE_ORDER if TABLE_SECTION[t] in chosen]
    kept_tables = {}
    for table in selected_tables:
        if table not in parsed['tables']:
            raise errors.ValidationFailed(f'Export file is missing data/{table}.jsonl')
        table_rows = list(parsed['tables'][table])
        declared = (manifest.get('counts') or {}).get(table)
        if type(declared) is int and declared != len(table_rows):
            raise errors.ValidationFailed(f'data/{table}.jsonl holds {len(table_rows)} rows and the manifest says {declared}')
        if table == 'storage':
            table_rows = _order_storage(table_rows)
        kept_tables[table] = table_rows
    if TABLE_SECTION[LISTED] in chosen:
        _keep_own_models(parsed['tables'], manifest, kept_tables)
    if TABLE_SECTION[own_import_custom.TABLE] in chosen:
        own_import_custom.keep(parsed['tables'], manifest, kept_tables)
    if TABLE_SECTION[VIEWS] in chosen:
        _keep_views_and_support(parsed['tables'], manifest, chosen, kept_tables)
    classified = _classify(db, kept_tables, chosen, in_file=_tables_in(manifest))
    result = {
        'id': uuid4().hex,
        'direction': DIRECTION,
        'created_at': now().isoformat(),
        'source': 'file',
        'sections': chosen,
        'manifest': manifest,
        'counts': classified['counts'],
        'rows': classified['rows'],
        'tables': kept_tables,
    }
    if store:
        sync._save_plan(db, result)
    return result


def new_rows(db, tables, sections):
    """The rows of a stored plan's tables that would be added, as [{'table': t, 'row': row}], without writing."""
    classified = _classify(db, tables, sections)
    return [
        {'table': table, 'row': entry['row']}
        for table, entries in classified['new'].items()
        for entry in entries
    ]


def _price_pair(amount, currency):
    if amount is None or not currency:
        return None, None
    return collection._price(amount), currency


def _purchase_date(value):
    return None if value is None else collection._date(value)


def _insert_row(db, table, columns, via, actor, *, read_back=False):
    cols = ', '.join(columns)
    marks = ', '.join('?' * len(columns))
    db.execute(f'INSERT INTO main.{table}({cols}) VALUES({marks})', tuple(columns.values()))
    payload = dict(db.execute(f'SELECT * FROM main.{table} WHERE id=?', (columns['id'],)).fetchone()) if read_back else columns
    audit(db, f"{table}:{columns['id']}", 'created', None, payload, via=via, actor=actor)
    return payload


def _write_plain_tables(db, new_rows, receipt, stamp, via, actor):
    """Insert new storage, place, flag, lot and wishlist rows keeping free uuids."""
    for entry in new_rows.get('storage', ()):
        row = entry['row']
        columns = {'id': row['id'], 'name': row['name'], 'parent_id': row.get('parent_id'), 'note': row.get('note'), 'created_at': stamp}
        if row.get('type') is not None:
            columns['type'] = row['type']
        receipt['rows']['storage'].append(_insert_row(db, 'storage', columns, via, actor, read_back=True))
        receipt['storages'].append(row['id'])
    for entry in new_rows.get('place', ()):
        row = entry['row']
        columns = {'id': row['id'], 'name': row['name'], 'created_at': stamp}
        if row.get('kind') is not None:
            columns['kind'] = row['kind']
        receipt['rows']['place'].append(_insert_row(db, 'place', columns, via, actor, read_back=True))
        receipt['places'].append(row['id'])
    existing_flags = {
        (shared.norm(r['name']), r['kind']): r['id']
        for r in db.execute('SELECT id, name, kind FROM main.flag WHERE archived_at IS NULL')
    }
    extra_skipped = 0
    for entry in new_rows.get('flag', ()):
        row = entry['row']
        key = (shared.norm(row['name']), row.get('kind'))
        if key in existing_flags:
            extra_skipped += 1
            continue
        columns = {
            'id': row['id'], 'name': row['name'],
            'shown_on_grid': int(bool(row.get('shown_on_grid'))),
            'system': int(bool(row.get('system'))),
            'created_at': stamp,
        }
        if row.get('kind') is not None:
            columns['kind'] = row['kind']
        receipt['rows']['flag'].append(_insert_row(db, 'flag', columns, via, actor, read_back=True))
        receipt['flags'].append(row['id'])
        existing_flags[key] = row['id']
    for entry in new_rows.get('lot', ()):
        row = entry['row']
        price, currency = _price_pair(row.get('purchase_price'), row.get('purchase_currency'))
        columns = {
            'id': row['id'], 'name': row['name'], 'note': row.get('note'),
            'storage_id': row.get('storage_id'), 'place_id': row.get('place_id'),
            'purchase_date': _purchase_date(row.get('purchase_date')), 'purchase_price': price,
            'purchase_currency': currency, 'created_at': stamp, 'updated_at': stamp,
        }
        receipt['rows']['lot'].append(_insert_row(db, 'lot', columns, via, actor, read_back=True))
        receipt['lots'].append(row['id'])
    wishlist_map = {'default': 'default'}
    for entry in new_rows.get('wishlist', ()):
        row = entry['row']
        columns = {'id': row['id'], 'name': row['name'], 'note': row.get('note'), 'created_at': stamp}
        if row.get('sort') is not None:
            columns['sort'] = row['sort']
        receipt['rows']['wishlist'].append(_insert_row(db, 'wishlist', columns, via, actor, read_back=True))
        receipt['wishlists'].append(row['id'])
        wishlist_map[row['id']] = row['id']
    return wishlist_map, extra_skipped


def _matched_line_id(db, copy_id, mark):
    """The copy_part row `shared.mark_lines` put the mark on (the same match), or None."""
    scope = 'AND copy_figure_id IS NULL' if mark['figure'] is None else 'AND copy_figure_id=(SELECT id FROM main.copy_figure WHERE copy_id=? AND item_id=? AND retired_at IS NULL)'
    args = (copy_id, mark['part'], mark['colour'], mark['spare']) + (() if mark['figure'] is None else (copy_id, mark['figure']))
    row = db.execute(f'SELECT id FROM main.copy_part WHERE copy_id=? AND item_id=? AND color_id=? AND is_spare=? AND retired_at IS NULL {scope}', args).fetchone()
    return None if row is None else row['id']


def _write_stand_ins(db, copy_id, mark, subs, find_item, find_color):
    """Write a matched line's stand-ins (insert, or set the quantity of the row of that key); returns how many were unmatched. An unchanged one is not written."""
    line_id = _matched_line_id(db, copy_id, mark)
    if line_id is None:
        return len(subs)
    unmatched = 0
    held = db.execute('SELECT COALESCE(SUM(quantity), 0) FROM main.copy_part_substitute WHERE copy_part_id=?', (line_id,)).fetchone()[0]
    for sub in subs:
        usable = _usable_stand_in(sub, mark['part'], mark['colour'], find_item, find_color, db)
        if usable is None:
            unmatched += 1
            continue
        item_id, color_id, quantity = usable
        row = db.execute('SELECT id, quantity FROM main.copy_part_substitute WHERE copy_part_id=? AND item_id=? AND color_id=?',
                         (line_id, item_id, color_id)).fetchone()
        after = held - (row['quantity'] if row else 0) + quantity
        if after > mark['missing']:                                     # stand-ins never exceed the line's missing count, whatever the file says
            unmatched += 1
            continue
        held = after
        if row is None:
            # #1697 core#1: the part must exist in this store before a stand-in names it
            items.ensure(db, item_id)
            db.execute('INSERT INTO main.copy_part_substitute(copy_part_id, item_id, color_id, quantity) VALUES(?, ?, ?, ?)',
                       (line_id, item_id, color_id, quantity))
        elif row['quantity'] != quantity:
            db.execute('UPDATE main.copy_part_substitute SET quantity=? WHERE id=?', (quantity, row['id']))
    return unmatched


def _lent_as_missing(part, missing):
    """How many lent pieces of a file's part line are read as missing (#1821): never more than the line's quantity leaves beside `missing`."""
    lent, quantity = max(int(part.get('lent') or 0), 0), part.get('quantity')
    return max(min(lent, quantity - missing), 0) if type(quantity) is int else lent


def _apply_copy_marks(db, copy_id, lines, find_item, find_color):
    """Apply figure and part marks from the file to a newly created copy; returns (lines unmatched, lent parts read as missing)."""
    if not isinstance(lines, dict):
        return 0, 0
    figures, parts, unmatched = _line_lists(lines)              # #1250: a malformed list counts once and the other list still applies
    for fig in figures:
        fig_item = find_item(fig.get('item')) if isinstance(fig, dict) else None
        if fig_item is None:
            unmatched += 1
            continue
        row = db.execute(
            'SELECT id, quantity FROM main.copy_figure WHERE copy_id=? AND item_id=? AND retired_at IS NULL',
            (copy_id, fig_item),
        ).fetchone()
        if row is None:
            unmatched += 1
            continue
        missing = min(max(int(fig.get('missing') or 0), 0), row['quantity'])
        db.execute('UPDATE main.copy_figure SET missing=? WHERE id=?', (missing, row['id']))
    marks = []
    stand_ins = []
    for part in parts:
        if not isinstance(part, dict):
            unmatched += 1
            continue
        subs, bad = _stand_in_list(part)
        unmatched += bad
        part_id = find_item(part.get('item'))
        color_id = find_color(part.get('color'))
        fig_ref = part.get('figure')
        fig_id = find_item(fig_ref) if fig_ref is not None else None
        if part_id is None or color_id is None or (fig_ref is not None and fig_id is None):
            unmatched += 1 + len(subs)
            continue
        missing = max(int(part.get('missing') or 0), 0)
        lent = _lent_as_missing(part, missing)
        marks.append(dict(
            part=part_id, colour=color_id, spare=int(bool(part.get('spare'))), figure=fig_id,
            missing=missing + lent,
            damaged=max(int(part.get('damaged') or 0), 0),
            checked=int(bool(part.get('checked'))),
        ))
        stand_ins.append((marks[-1], subs, missing))
    lost = shared.mark_lines(db, 'copy_part', copy_id, marks)
    unmatched += len(lost)
    lost_ids = {id(mark) for mark in lost}
    lent_total = 0
    for mark, subs, missing in stand_ins:
        if id(mark) in lost_ids:
            unmatched += len(subs)
        else:
            lent_total += max(mark['written'] - missing, 0)      # what the line had room for
            unmatched += _write_stand_ins(db, copy_id, mark, subs, find_item, find_color)
    return unmatched, lent_total


def _write_copy(db, entry, receipt, flag_rows, find_item, find_color, via, actor):
    """Create one copy via the store writer, set its fields and marks, and record its guard."""
    row, item_id = entry['row'], entry['item_id']
    items.ensure(db, item_id)
    pass_comp = row.get('completeness') if row.get('completeness_source') is None else None
    asked = dict(item_id=item_id, condition=row.get('condition'), completeness=pass_comp, note=row.get('note'))
    if custom_items.is_custom(db, item_id):
        asked['custom_version'] = own_import_custom.version_id(db, item_id, row)
    copy_id, waiting = add._add_copy(db, asked, via, actor)
    p_price, p_curr = _price_pair(row.get('purchase_price'), row.get('purchase_currency'))
    c_val, c_curr = _price_pair(row.get('current_value'), row.get('current_value_currency'))
    updates = {
        'storage_id': row.get('storage_id'), 'place_id': row.get('place_id'),
        'purchase_date': _purchase_date(row.get('purchase_date')), 'purchase_price': p_price, 'purchase_currency': p_curr,
        'current_value': c_val, 'current_value_currency': c_curr,
        'pinned': int(bool(row.get('pinned'))), 'note': row.get('note'), 'checked_by': row.get('checked_by'), 'rating': row.get('rating'),
        'build_state': row.get('build_state'), 'kept_copies': row.get('kept_copies'),
    }
    if row.get('completeness') is None:
        updates['completeness'] = None
        updates['completeness_source'] = None
    elif row.get('completeness_source') is not None:
        updates['completeness'] = row['completeness']
        updates['completeness_source'] = row['completeness_source']
    db.execute(f"UPDATE main.copy SET {', '.join(f'{k}=?' for k in updates)} WHERE id=?", (*updates.values(), copy_id))
    unmatched, lent = _apply_copy_marks(db, copy_id, row.get('lines'), find_item, find_color)
    if lent:
        receipt.setdefault('messages', []).append(
            f"{lent} lent {'part was' if lent == 1 else 'parts were'} read as missing in {_row_name(row)}.")
    flag_rows('copy_flag', 'copy_id', copy_id, row.get('flags'))
    receipt['copies'].append(copy_id)
    receipt['origin'][row['id']] = copy_id
    receipt['guards'][copy_id] = dict(
        row=dict(db.execute('SELECT * FROM main.copy WHERE id=?', (copy_id,)).fetchone()),
        lines=shared.line_digest(db, copy_id),
        flags=shared.flag_ids(db, copy_id),
    )
    if waiting:
        receipt['pending'].append(dict(waiting, copy_id=copy_id))
    return unmatched


def _finish_stock(db, change, row, find_item, find_color):
    """Set stock fields `add_loose` does not take, apply figure line marks and refresh `after`."""
    unmatched = 0
    checked = row.get('checked')
    checked_val = None if checked is None else int(bool(checked))
    if change['created']:
        price, currency = _price_pair(row.get('purchase_price'), row.get('purchase_currency'))
        db.execute(
            'UPDATE main.stock SET place_id=?, purchase_date=?, purchase_price=?, purchase_currency=?, '
            'missing=?, damaged=?, checked=? WHERE id=?',
            (row.get('place_id'), _purchase_date(row.get('purchase_date')), price, currency,
             row.get('missing'), row.get('damaged'), checked_val, change['id']),
        )
        lines = row.get('lines')
        if isinstance(lines, list) and lines:
            marks = []
            for part in lines:
                part_id = find_item(part.get('item')) if isinstance(part, dict) else None
                color_id = find_color(part.get('color')) if isinstance(part, dict) else None
                if part_id is None or color_id is None:
                    unmatched += 1
                    continue
                marks.append(dict(
                    part=part_id, colour=color_id, spare=int(bool(part.get('spare'))), figure=None,
                    missing=max(int(part.get('missing') or 0), 0),
                    damaged=max(int(part.get('damaged') or 0), 0),
                    checked=int(bool(part.get('checked'))),
                ))
            unmatched += len(shared.mark_lines(db, 'stock_part', change['id'], marks))
            if db.execute('SELECT 1 FROM main.stock_part WHERE stock_id=? AND retired_at IS NULL LIMIT 1', (change['id'],)).fetchone():
                summary = db.execute(
                    'SELECT sum(missing), sum(damaged), min(checked) FROM main.stock_part WHERE stock_id=? AND retired_at IS NULL',
                    (change['id'],),
                ).fetchone()
                db.execute('UPDATE main.stock SET missing=?, damaged=?, checked=? WHERE id=?', (*summary, change['id']))
            change['parts'] = stock.part_digest(db, change['id'])
    elif any(row.get(k) is not None for k in ('missing', 'damaged', 'checked')):
        merged = stock.merge_state(
            change['before'],
            {'missing': row.get('missing'), 'damaged': row.get('damaged'), 'checked': checked_val},
            change['after']['quantity'],
        )
        db.execute('UPDATE main.stock SET missing=?, damaged=?, checked=? WHERE id=?',
                   (merged['missing'], merged['damaged'], merged['checked'], change['id']))
    change['after'] = dict(db.execute('SELECT * FROM main.stock WHERE id=?', (change['id'],)).fetchone())
    return unmatched


def _finish_wish(db, wish_entry, row):
    """Set extra fields on a newly created wish and refresh `after` for Undo."""
    if not wish_entry['created']:
        return
    m_price, m_curr = _price_pair(row.get('max_price'), row.get('max_price_currency'))
    b_price, b_curr = _price_pair(row.get('max_price_boxed'), row.get('max_price_boxed_currency'))
    updates = {
        'max_price': m_price, 'max_price_currency': m_curr, 'note': row.get('note'),
        'max_price_boxed': b_price, 'max_price_boxed_currency': b_curr, 'priority': row.get('priority'),
    }
    if row.get('qty_filled_manual') is not None:
        updates['qty_filled_manual'] = row['qty_filled_manual']
    db.execute(f"UPDATE main.wish SET {', '.join(f'{k}=?' for k in updates)} WHERE id=?", (*updates.values(), wish_entry['id']))
    wish_entry['after'] = dict(db.execute('SELECT * FROM main.wish WHERE id=?', (wish_entry['id'],)).fetchone())


def _write_stock(db, entry, receipt, flag_rows, find_item, find_color, via, actor):
    """Add one new stock row and record it; returns (lines unmatched, skipped) for the loop to add up."""
    row, item_id, color_id = entry['row'], entry['item_id'], entry['color_id']
    if _already_here(db, 'stock', row, item_id, color_id):
        return 0, 1                                                # the store would merge it into that pile and change it
    items.ensure(db, item_id)
    change = stock.add_loose(
        db, item_id=item_id, color_id=color_id, quantity=row['quantity'], condition=row.get('condition'),
        lot_id=row.get('lot_id'), storage_id=row.get('storage_id'), note=row.get('note'), via=via, actor=actor,
    )
    unmatched = _finish_stock(db, change, row, find_item, find_color)
    flag_rows('stock_flag', 'stock_id', change['id'], row.get('flags'))
    receipt['stock'].append(change)
    receipt['origin'][row['id']] = change['id']
    return unmatched, 0


def _write_wish(db, entry, receipt, flag_rows, wishlist_map, via, actor):
    """Add one new wish and record it; returns 1 when it was skipped, else 0."""
    row, item_id, color_id = entry['row'], entry['item_id'], entry['color_id']
    raw_wl = row.get('wishlist_id')
    list_id = 'default' if raw_wl == 'default' else wishlist_map.get(raw_wl, raw_wl)
    if _live_wish(db, list_id, item_id, color_id):
        return 1                                                   # the store would merge it into that wish and change it
    items.ensure(db, item_id)
    kind = row.get('kind') or db.execute('SELECT kind FROM main.item WHERE id=?', (item_id,)).fetchone()['kind']
    scratch = {}
    add._add_wish(
        db,
        dict(list_id=list_id, item_id=item_id, kind=kind, color_id=color_id,
             quantity=row['quantity'], condition=row.get('condition') or 'any', decision='another'),
        scratch, via, actor,
    )
    wish_entry = scratch['wish']
    _finish_wish(db, wish_entry, row)
    receipt['wishes'].append(wish_entry)
    receipt['origin'][row['id']] = wish_entry['id']
    flag_rows('wish_flag', 'wish_id', wish_entry['id'], row.get('flags'))
    return 0


def _write_views(db, new_rows, receipt, stamp, via, actor):
    """Insert new saved views; `_classify_views` has already bound their filters to target ids."""
    entries = new_rows.get(VIEWS, ())
    if not entries:
        return
    receipt.setdefault('views', [])
    receipt['rows'].setdefault(VIEWS, [])
    for entry in entries:
        row = entry['row']
        filters_json = saved_views._dump_filters(row['filters'])
        identifier = uuid4().hex
        db.execute(
            '''INSERT INTO main.saved_view(id, name, query, filters, sort, direction, created_at, updated_at, archived_at)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, NULL)''',
            (identifier, row['name'], row['query'], filters_json, row['sort'], row['direction'], stamp, stamp),
        )
        payload = saved_views._snapshot(db, identifier)
        audit(db, f'{saved_views.ENTITY}:{identifier}', 'created', None, payload, via=via, actor=actor)
        receipt['rows'][VIEWS].append(payload)
        receipt['views'].append(identifier)


def _applied_counts(receipt, live_counts, extra_skipped, lines_unmatched, list_lines):
    counts = dict(
        storages=len(receipt['storages']),
        places=len(receipt['places']),
        flags=len(receipt['flags']),
        lots=len(receipt['lots']),
        wishlists=len(receipt['wishlists']),
        copies=len(receipt['copies']),
        stock_lines=len(receipt['stock']),
        stock=sum(c['quantity'] for c in receipt['stock']),
        wishes=len(receipt['wishes']),
        skipped=sum(c['here'] for c in live_counts.values()) + extra_skipped,
        differences=sum(c['difference'] for c in live_counts.values()),
        unresolved=sum(c['unresolved'] for c in live_counts.values()),
        lines_unmatched=lines_unmatched,
    )
    if own_import_custom.TABLE in live_counts:                   # #1878: without the member the answer keeps its keys
        counts.update(custom_sets=len(receipt.get('custom_sets', ())), list_lines_unmatched=list_lines,
                      lines_unmatched=lines_unmatched + list_lines)
    if VIEWS in live_counts:
        counts['views'] = len(receipt.get('views', ()))
    return counts


def _receipt_items(db, receipt):
    """The item ids of the rows a receipt names, for a receipt from before #1250 that has no `items` list (#1300)."""
    named = (('copy', receipt.get('copies') or []), ('stock', [e['id'] for e in receipt.get('stock') or []]),
             ('wish', [e['id'] for e in receipt.get('wishes') or []]))
    found = set()
    for table, ids in named:
        for row_id in ids:
            row = db.execute(f'SELECT item_id FROM main.{table} WHERE id=?', (row_id,)).fetchone()
            if row and row[0] is not None:
                found.add(row[0])
    return sorted(found)


def _answer(done, already_applied):
    """The answer of an apply; `messages` (#1821) is there only when the import has something to say."""
    out = dict(event_id=done['event_id'], already_applied=already_applied, counts=done['counts'])
    if 'messages' in done:
        out['messages'] = done['messages']
    return out


def applied_again(db, done, queue=True, via=None, actor=None):
    """The answer of a rerun of an applied import. The pictures are queued for the receipt's items that have had no pictures job since
    the import (#1250): a stop after the commit and before `pictures.queue_missing` would otherwise leave them unqueued. An item that
    had one, whatever came of it, is left alone, so reruns one after another do not queue the same fetch again. An undone import
    queues nothing."""
    if queue and not undoing.is_undone(db, done['event_id']):
        from . import pictures
        row = db.execute("SELECT new_value FROM main.event WHERE id=? AND entity_kind='import' AND field='receipt'", (done['event_id'],)).fetchone()
        receipt = json.loads(row[0]) if row and row[0] else {}
        items = [i for i in (receipt['items'] if 'items' in receipt else _receipt_items(db, receipt)) or [] if not db.execute(
            "SELECT 1 FROM main.job j JOIN main.job_step s ON s.job_id=j.id WHERE j.item_id=? AND s.name='pictures' AND j.created_at>=?",
            (i, done['at'])).fetchone()]
        if items:
            pictures.queue_missing(db, items, via=via, actor=actor)
    return _answer(done, True)


def apply(db, plan_id, *, via=None, actor=None, queue=True):
    """Apply a stored own-file import plan in one transaction and record an undoable receipt."""
    # Copies, stock and wishes go through _write_copy, _write_stock and _write_wish: a new write goes into its helper, not back into this body.
    from . import pictures, plans, wishlists
    from .pipeline import queue_new_items
    done = plans.applied(db, 'import', plan_id)              # before the plan file: an applied plan answers after its file expired too
    if done:
        return applied_again(db, done, queue, via, actor)
    saved = sync.load_plan(db, plan_id, DIRECTION)
    if via is None:
        via, actor = origin()
    stamp = store_now()
    receipt = dict(
        plan=plan_id, source=SOURCE, origin={}, storages=[], places=[], flags=[], lots=[], wishlists=[],
        rows={'storage': [], 'place': [], 'flag': [], 'lot': [], 'wishlist': []},
        copies=[], guards={}, stock=[], wishes=[], copy_flags=[], stock_flags=[], wish_flags=[],
        unresolved=[], pending=[], jobs=[],
    )
    with transaction(db), origins.adding(SOURCE):
        done = plans.applied(db, 'import', plan_id)
        if done:
            return _answer(done, True)
        classified = _classify(db, saved['tables'], saved['sections'], in_file=_tables_in(saved.get('manifest')))
        live_counts = classified['counts']
        new_rows = classified['new']
        find_item, find_color = classified['find_item'], classified['find_color']
        receipt['unresolved'] = classified['unresolved']
        wishlist_map, extra_skipped = _write_plain_tables(db, new_rows, receipt, stamp, via, actor)
        _write_views(db, new_rows, receipt, stamp, via, actor)
        made, list_lines = own_import_custom.write(db, classified['custom_sets'], receipt, stamp)
        for table in ('copy', 'wish'):
            for entry in new_rows.get(table, ()):
                entry['item_id'] = made.get(entry['item_id'], entry['item_id'])      # a placeholder of a planned custom set
        flag_by_name, flag_by_norm = {}, {}
        for r in db.execute('SELECT id, name FROM main.flag WHERE archived_at IS NULL ORDER BY id'):
            flag_by_name.setdefault(r['name'], r['id'])
            flag_by_norm.setdefault(shared.norm(r['name']), r['id'])

        def flag_rows(table, column, row_id, names):
            for name in names or ():
                if not isinstance(name, str):
                    continue
                target = flag_by_name.get(name) or flag_by_norm.get(shared.norm(name))
                if target and not db.execute(f'SELECT 1 FROM main.{table} WHERE {column}=? AND flag_id=?', (row_id, target)).fetchone():
                    db.execute(f'INSERT INTO main.{table}({column}, flag_id) VALUES(?, ?)', (row_id, target))
                    receipt[table + 's'].append([row_id, target])

        touched, lines_unmatched = set(), 0
        for entry in new_rows.get('copy', ()):
            touched.add(entry['item_id'])
            lines_unmatched += _write_copy(db, entry, receipt, flag_rows, find_item, find_color, via, actor)
        for entry in new_rows.get('stock', ()):
            unmatched, skipped = _write_stock(db, entry, receipt, flag_rows, find_item, find_color, via, actor)
            lines_unmatched += unmatched
            extra_skipped += skipped
            if not skipped:
                touched.add(entry['item_id'])
        if any(e['row'].get('wishlist_id') == 'default' for e in new_rows.get('wish', ())):
            wishlists.require(db, 'default')
        for entry in new_rows.get('wish', ()):
            skipped = _write_wish(db, entry, receipt, flag_rows, wishlist_map, via, actor)
            extra_skipped += skipped
            if not skipped:
                touched.add(entry['item_id'])
        touched = set(custom_items.without(db, touched))           # #1878: a custom set is at no provider, nothing is queued for it
        receipt['jobs'] = queue_new_items(db, touched) if queue else []
        if queue:
            copy_ids = [receipt['origin'][e['row']['id']] for e in new_rows.get('copy', ()) if not custom_items.is_custom(db, e['item_id'])]
            wished = custom_items.without(db, [w['after']['item_id'] for w in receipt['wishes'] if w['created']])
            add.queue_models(db, copy_ids, via, actor, wish_item_ids=wished)
        receipt['items'] = sorted(touched)                         # #1250: a rerun after a stop before the picture queue fills it then
        counts = _applied_counts(receipt, live_counts, extra_skipped, lines_unmatched, list_lines)
        receipt['counts'] = counts
        event = audit_returning_id(db, 'import:' + plan_id, 'receipt', None, receipt, via=via, actor=actor)
        done = dict(event_id=event, counts=counts, at=stamp)
        if 'messages' in receipt:
            done['messages'] = receipt['messages']
        plans.mark(db, 'import', plan_id, done, source=SOURCE, created_at=saved['created_at'])
    if queue:
        pictures.queue_missing(db, touched, via=via, actor=actor)
    return _answer(done, False)


def _check_undo_guards(db, r):
    """Refuse Undo when any copy, stock row, wish or view from this import changed since."""
    # One guard per kind of row, in this order: a new check goes into its guard, not back into this body.
    _guard_wishes(db, r)
    _guard_stock(db, r)
    _guard_copies(db, r)
    _guard_views(db, r)
    _guard_plain_rows(db, r)
    own_import_custom.guard(db, r)


def _guard_views(db, r):
    for recorded in r.get('rows', {}).get(VIEWS, ()):
        current = saved_views._snapshot(db, recorded['id'])
        if current != recorded:
            raise ValueError(saved_views.UNDO_CHANGED)


def _guard_wishes(db, r):
    for entry in {e['id']: e for e in r['wishes']}.values():
        row = db.execute('SELECT * FROM main.wish WHERE id=?', (entry['id'],)).fetchone()
        if row is None or dict(row) != as_current('wish', entry['after']):
            raise ValueError(CHANGED_ERROR)


def _guard_stock(db, r):
    for change in {c['id']: c for c in r['stock']}.values():
        row = db.execute('SELECT * FROM main.stock WHERE id=?', (change['id'],)).fetchone()
        if row is None or dict(row) != as_current('stock', change['after']):
            raise ValueError(CHANGED_ERROR)
        if change['created'] and (stock.dependents(db, change['id']) or (change.get('parts') is not None and stock.part_digest(db, change['id']) != change['parts'])):
            raise ValueError(CHANGED_ERROR)


def _guard_copies(db, r):
    for copy_id in r['copies']:
        guard = r['guards'][copy_id]
        row = db.execute('SELECT * FROM main.copy WHERE id=?', (copy_id,)).fetchone()
        if row is None:
            raise ValueError(CHANGED_ERROR)
        if row['archived_at'] is None and (
            dict(row) != as_current('copy', guard['row'])
            or shared.line_digest(db, copy_id) != guard['lines']
            or shared.flag_ids(db, copy_id) != guard['flags']
            or any(db.execute(sql, (copy_id,)).fetchone() for sql in add.copy_work_record_sqls())
        ):
            raise ValueError(CHANGED_ERROR)


def _guard_plain_rows(db, r):
    for table, rows in r.get('rows', {}).items():
        if table not in ('storage', 'place', 'flag', 'lot', 'wishlist'):
            continue
        for recorded in rows:
            current = db.execute(f'SELECT * FROM main.{table} WHERE id=?', (recorded['id'],)).fetchone()
            if current is None:
                raise ValueError(CHANGED_ERROR)
            current_dict = dict(current)
            expected_dict = as_current(table, recorded, db)
            if current_dict['archived_at'] is None:
                if current_dict != expected_dict:
                    raise ValueError(CHANGED_ERROR)
            else:
                live = {k: v for k, v in current_dict.items() if k not in ('archived_at', 'updated_at')}
                expected = {k: v for k, v in expected_dict.items() if k not in ('archived_at', 'updated_at')}
                if live != expected:
                    raise ValueError(CHANGED_ERROR)


def undo_receipt(db, event, via, actor):
    """Reverse one own-file import; refuses whole when any imported row changed since."""
    r = json.loads(event['new_value'])
    stamp = store_now()
    _check_undo_guards(db, r)
    shared.reverse_wishes(db, r, stamp, via, actor)
    for change in reversed(r['stock']):
        stock.undo_added(db, change, via=via, actor=actor)
    for table, col, key in (('copy_flag', 'copy_id', 'copy_flags'),
                            ('stock_flag', 'stock_id', 'stock_flags'),
                            ('wish_flag', 'wish_id', 'wish_flags')):
        for owner_id, flag_id in r.get(key, ()):
            db.execute(f'DELETE FROM main.{table} WHERE {col}=? AND flag_id=?', (owner_id, flag_id))
    shared.archive_copies(db, r, stamp, via, actor)
    own_import_custom.take_back(db, r, stamp)
    for ident in r.get('views', ()):
        db.execute('UPDATE main.saved_view SET archived_at=?, updated_at=? WHERE id=? AND archived_at IS NULL', (stamp, stamp, ident))
    for lot in r['lots']:
        if not shared.used(db, 'SELECT 1 FROM main.stock WHERE lot_id=? AND archived_at IS NULL LIMIT 1', lot):
            db.execute('UPDATE main.lot SET archived_at=?, updated_at=? WHERE id=? AND archived_at IS NULL', (stamp, stamp, lot))
    for wl in r.get('wishlists', ()):
        if not shared.used(db, 'SELECT 1 FROM main.wish WHERE wishlist_id=? AND archived_at IS NULL LIMIT 1', wl):
            db.execute('UPDATE main.wishlist SET archived_at=? WHERE id=? AND archived_at IS NULL', (stamp, wl))
    for ident in r['places']:
        if not any(shared.used(db, f'SELECT 1 FROM main.{t} WHERE place_id=? AND archived_at IS NULL LIMIT 1', ident)
                   for t in ('copy', 'stock', 'lot')):
            db.execute('UPDATE main.place SET archived_at=? WHERE id=? AND archived_at IS NULL', (stamp, ident))
    for ident in reversed(r['storages']):
        if not any(shared.used(db, sql, ident) for sql in (
            'SELECT 1 FROM main.copy WHERE storage_id=? AND archived_at IS NULL LIMIT 1',
            'SELECT 1 FROM main.stock WHERE storage_id=? AND archived_at IS NULL LIMIT 1',
            'SELECT 1 FROM main.lot WHERE storage_id=? AND archived_at IS NULL LIMIT 1',
            'SELECT 1 FROM main.storage WHERE parent_id=? AND archived_at IS NULL LIMIT 1',
        )):
            db.execute('UPDATE main.storage SET archived_at=? WHERE id=? AND archived_at IS NULL', (stamp, ident))
    for ident in r['flags']:
        if not any(shared.used(db, sql, ident) for sql in (
            'SELECT 1 FROM main.copy_flag f JOIN main.copy c ON c.id=f.copy_id WHERE f.flag_id=? AND c.archived_at IS NULL LIMIT 1',
            'SELECT 1 FROM main.stock_flag f JOIN main.stock c ON c.id=f.stock_id WHERE f.flag_id=? AND c.archived_at IS NULL LIMIT 1',
            'SELECT 1 FROM main.wish_flag f JOIN main.wish c ON c.id=f.wish_id WHERE f.flag_id=? AND c.archived_at IS NULL LIMIT 1',
        )):
            db.execute('UPDATE main.flag SET archived_at=? WHERE id=? AND system=0 AND archived_at IS NULL', (stamp, ident))
    return undoing.mark_undone(db, event, 'import:' + r['plan'], via=via, actor=actor)


def undo(db, event_id):
    """Reverse one own-file import; refuses over later edits."""
    return undoing.undo_event(db, event_id)
