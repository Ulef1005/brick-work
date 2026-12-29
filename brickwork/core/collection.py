"""Collection projections and guarded receipts on the 4.0 store.

The read side (M.8b, issue #110) is on the 4.0 collection: items are ids (`core/items.py` names them for a screen), copies and stock
carry words (design 5.1), and a retired line (`retired_at`) is never a line of anything (design 4.4). The write side (M.8d) is `save`,
`new_lot`, `restore`, `photo`, `caption` and `want`: each makes ONE receipt event and `undo` reverses it (see "writes" below).
"""
from .transaction import on_rollback, transaction
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import re
import sqlite3
from pathlib import Path
from uuid import uuid4
from urllib.parse import quote, urlencode

from . import add, build_state, custom_items, figure_parts, stock, collection_prices, errors, items, lending, pictures
from . import undo as undoing
from .currency import configured_currency, display_currency, rates as currency_rates
from .retail import country as retail_country, lookup as retail_lookup
from .admin import SYSTEM_FLAGS, audit, audit_returning_id, origin
from .completeness import derived_state
from .instruction_folder import LINKED_PREFIX
from .listing import number_key
from .sources.base import now
from ..store4 import copies as store_copies, custom_items as store_custom, custom_match as store_match, found_copy, identity, origins, part_list_read
from ..store4.connect import as_current, has_catalogue, now as stamp_now
from ..store4.errors import Store4Error

TYPES = {'S': 'Sets', 'M': 'Minifigures', 'P': 'Parts', 'I': 'Instructions',
         'O': 'Boxes', 'G': 'Gear', 'B': 'Books', 'C': 'Catalogs'}
TYPE_KIND, KIND_TYPE = items.TYPE_KIND, items.KIND_TYPE
NO_COLOUR = 1                                                                                 # colour 1 is "no colour" (design 3.7)


def type_of(kind):
    return KIND_TYPE.get(kind, '?')


def _in(values):
    """A JSON array for `IN (SELECT value FROM json_each(?))`, in a stable order."""
    return json.dumps(sorted({v for v in values if v is not None}))


def _retail_country(db):
    return retail_country(db)


def colours(db):
    """Every colour the collection knows, by name."""
    return [dict(color_id=r['id'], name=r['name'], rgb=r['rgb']) for r in db.execute('SELECT id,name,rgb FROM main.color ORDER BY name,id')]


def options(db, *, include_wishlists=False):
    result = dict(storages=[dict(r) for r in db.execute('SELECT * FROM storage WHERE archived_at IS NULL ORDER BY name,id')],
                places=[dict(r) for r in db.execute('SELECT * FROM place WHERE archived_at IS NULL ORDER BY name,id')],
                lots=[dict(r) for r in db.execute('SELECT * FROM lot WHERE archived_at IS NULL ORDER BY name,id')],
                flags=[dict(r) for r in db.execute('SELECT * FROM flag WHERE archived_at IS NULL ORDER BY kind,name,id')],
                colours=colours(db), currency=display_currency(db),        # the currency a price saved without one takes (Settings: Display currency)
                estimate_currency=configured_currency(db))                 # ... and the one an estimate saved without one takes (the BrickLink currency)
    result['system_flags'] = system_flags(result['flags'])               # the sheet's three switches: each flag's id, or None while the collection has not made it yet
    if include_wishlists:
        result['wishlists'] = [dict(r) for r in db.execute('SELECT * FROM wishlist WHERE archived_at IS NULL ORDER BY sort,name,id')]
    return result


# ---------- identity on screen ----------

def _same_system_name(name, other):
    """Whether a status flag called `other` is the system flag `name`: "Set is checked" by its exact name, as the checker and the set page read it;
    the other two without regard to case, as `workbench.flag` reads them."""
    return other == name if name == 'Set is checked' else other.lower() == name.lower()


def system_flags(flags):
    """The three system status flags the app itself reads, in the sheet's order: `[dict(name, id)]`, `id` None until the flag exists. Picks from
    the live `flags` list `options` already read, so the sheet costs no query. The match is the workbench's (`workbench.flag`): the name without
    regard to case, and only when exactly one live status flag has it."""
    found = []
    for name in SYSTEM_FLAGS:
        matches = [f['id'] for f in flags if f['kind'] == 'status' and _same_system_name(name, f['name'])]
        found.append(dict(name=name, id=matches[0] if len(matches) == 1 else None))
    return found


def system_flag_rows(db, name):
    """The live status flags `[(id, name)]` matching system flag `name` (by `_same_system_name`), ordered by id."""
    rows = db.execute("SELECT id, name FROM main.flag WHERE archived_at IS NULL AND kind='status' AND lower(name)=lower(?) ORDER BY id", (name,)).fetchall()
    return [(r[0], r[1]) for r in rows if _same_system_name(name, r[1])]


def priorities(db):
    """The whole `source_priority` setting (metadata, market price and picture orders), read once by a screen."""
    row = db.execute("SELECT value FROM setting WHERE key='source_priority'").fetchone()
    try:
        return json.loads(row[0]) if row else {}
    except (TypeError, ValueError):
        return {}


def _priority(db, group, loaded=None):
    return (loaded if loaded is not None else priorities(db)).get(group, {})


def _picture_rank(order, kind):
    sources = pictures.order_from(order, kind)
    return lambda source: pictures.source_rank(sources, source)


def _colours_by_id(db, wanted):
    """The colour rows of `wanted` ids: the collection's own first, the catalogue's for what is left."""
    colour_rows = {}
    for store in ('main', 'catalogue'):
        left = wanted - colour_rows.keys()
        if not left or (store == 'catalogue' and not has_catalogue(db)):
            break
        for r in db.execute(f'SELECT id,name,rgb FROM {store}.color WHERE id IN (SELECT value FROM json_each(?))', (_in(left),)):
            colour_rows.setdefault(r['id'], r)
    return colour_rows


def _best_pictures(db, ids, kind_of, order):
    """`{(item, colour): (rank, position, picture id)}`: per pair the picture the order prefers, then the newest."""
    ranks = {}
    best = {}
    for position, r in enumerate(db.execute('SELECT id,item_id,color_id,source FROM picture WHERE item_id IN (SELECT value FROM json_each(?)) ORDER BY fetched_at DESC,id DESC', (ids,))):
        kind = kind_of.get(r['item_id'], '*')
        rank = ranks.setdefault(kind, _picture_rank(order, kind))
        candidate = (rank(r['source']), position, r['id'])
        key = r['item_id'], r['color_id']
        if key not in best or candidate < best[key]:
            best[key] = candidate
    return best


def colour_pictures(db, rows):
    """`{item id: {colour id or None: (rank, position, picture id)}}` for decorated rows (they carry `item_id` and `kind`), in a fixed number of queries."""
    if not rows:
        return {}
    best = _best_pictures(db, _in(r['item_id'] for r in rows), {r['item_id']: r['kind'] for r in rows}, _priority(db, 'pictures', None))
    result = {}
    for (item_id, colour_id), found in best.items():
        result.setdefault(item_id, {})[colour_id] = found
    return result


def _shown_colour(colour_rows, shown, colour_id):
    """(name, rgb, ink) of one colour id, worked out once per id in `shown`."""
    if colour_id not in shown:
        colour = colour_rows.get(colour_id)
        rgb = (colour['rgb'] if colour else None) or ''
        rgb = rgb if re.fullmatch('[a-fA-F0-9]{6}', rgb) else None
        shown[colour_id] = (colour['name'] if colour else None, rgb, add.colour_ink(rgb))
    return shown[colour_id]


def colour_words(db, color_ids):
    """`{colour id: (name, rgb, ink)}` of the colours, the collection's own first, then the catalogue's."""
    rows, shown = _colours_by_id(db, set(color_ids)), {}
    return {color_id: _shown_colour(rows, shown, color_id) for color_id in color_ids}


def decorate(db, rows, loaded=None):
    """Identity (`core.items`), colour, picture and the unresolved mark for rows that carry `item_id` (and `color_id`).

    Adds `kind`, `item_type` (the screen letter), `number` (the Rebrickable born number first, or a local BrickLink-born item's own
    BrickLink number), `number_source`, `also` (the preferred BrickLink number where it differs), `number_text` (what a screen
    writes), `item_no` (= `number`, '' for an unidentified item), `unidentified`, `unresolved`, `image`, `color_name`, `rgb`, `ink`.
    Name and year stay what the row has; a row without a name takes the item's. Loaded in a fixed number of queries (`loaded` is
    `priorities(db)` when the caller has it)."""
    # Kept simple on purpose: a new branch goes into _colours_by_id, _best_pictures or _shown_colour, not back into this body.
    if not rows:
        return []
    pairs = {(r['item_id'], r.get('color_id')) for r in rows}
    labels = items.labels(db, pairs)
    ids = _in(i for i, _ in pairs)
    unresolved = {r[0] for r in db.execute("""SELECT item_id FROM main.item_link WHERE status='to_check' AND item_id IN (SELECT value FROM json_each(?))
                                              UNION SELECT item_id FROM main.item_provider_status WHERE status='to_check' AND item_id IN (SELECT value FROM json_each(?))""", (ids, ids))}
    colour_rows = _colours_by_id(db, {c for _, c in pairs if c is not None})
    order = _priority(db, 'pictures', loaded)
    best = _best_pictures(db, ids, {label.item_id: label.kind for label in labels.values()}, order)
    shown = {}
    result = []
    for source in rows:
        row = dict(source)
        label = labels.get((row['item_id'], row.get('color_id')))
        if label is not None:
            row.update(kind=label.kind, item_type=type_of(label.kind), number=label.number, number_source=label.source, also=label.also,
                       number_text=label.text, item_no=label.number or '', unidentified=label.unidentified)
            row.setdefault('name', label.name)
            if not row.get('name'):
                row['name'] = label.name
        else:
            row.update(item_type='?', number=None, number_source=None, also=None, number_text='', item_no='', unidentified=True)
        found = [best[key] for key in {(row['item_id'], None), (row['item_id'], row.get('color_id'))} if key in best]
        row['image'] = min(found)[2] if found else None
        row['unresolved'] = bool(row['unidentified'] or row['item_id'] in unresolved)
        row['color_name'], row['rgb'], row['ink'] = _shown_colour(colour_rows, shown, row.get('color_id'))
        result.append(row)
    return result


# ---------- properties and prices ----------

def properties(db, item_ids, kinds=None, loaded=None):
    """`{item_id: {key: dict(value, unit, source, fetched_at, alternatives)}}`: the best source per key by the metadata priority
    (a source order per kind word; `kinds` is `{item id: kind}` when the caller knows it, else it is read)."""
    item_ids = list(item_ids)
    priority = _priority(db, 'metadata', loaded)
    if kinds is None:
        kinds = {r['id']: r['kind'] for r in db.execute('SELECT id,kind FROM main.item WHERE id IN (SELECT value FROM json_each(?))', (_in(item_ids),))}
    grouped = defaultdict(list)
    for r in db.execute('SELECT * FROM item_property WHERE item_id IN (SELECT value FROM json_each(?)) ORDER BY key,source', (_in(item_ids),)):
        grouped[r['item_id'], r['key']].append(dict(r))
    result = defaultdict(dict)
    for (item_id, key), rows in grouped.items():
        order = [s.split(':')[0] for s in priority.get(kinds.get(item_id), priority.get('*', []))]
        rows.sort(key=lambda r: order.index(r['source']) if r['source'] in order else len(order))
        result[item_id][key] = dict(rows[0], alternatives=rows[1:])
    return result


def prices(db, item_id=None, colour=None, *, pairs=None, used_sold=False):
    """Current quotes (`price_current` over its observation, a voided observation never shows).

    One item and colour -> a list; `pairs` (item id, colour id) rows -> `{(item, colour): [quotes]}`. `used_sold` keeps only
    the used, sold-guide, non-boxed quote: all a list row's price ever reads."""
    if pairs is not None:
        pairs = list(pairs)
        where, params = 'WHERE p.item_id IN (SELECT value FROM json_each(?))', [_in(i for i, _ in pairs)]
    else:
        where, params = 'WHERE p.item_id=? AND p.color_id IS ?', [item_id, colour]
    where += ' AND o.voided_at IS NULL'
    if used_sold:
        where += " AND p.condition='used' AND p.guide='sold' AND coalesce(p.slot,'')<>'boxed'"
    rows = db.execute('''SELECT p.item_id,p.color_id,p.condition,p.guide,p.slot,p.region,p.currency,p.observation_id,i.kind,
        o.source,o.price,o.min,o.max,o.qty,o.sold,o.observed_at,o.error,o.provider_key,f.max_age_days
        FROM price_current p JOIN price_observation o ON o.id=p.observation_id JOIN item i ON i.id=p.item_id
        LEFT JOIN source_freshness f ON f.source=o.source AND f.kind='prices' ''' + where +
        ' ORDER BY p.item_id,p.condition,p.guide,p.currency,p.slot,p.region', params).fetchall()
    if pairs is not None and len(rows) > len(pairs):
        # More quotes than pairs: other colours of those items came along. A caller reads its own pairs, so only those are decorated.
        wanted = {(i, c) for i, c in pairs}
        rows = [r for r in rows if (r['item_id'], r['color_id']) in wanted]
    result = defaultdict(list)
    for r in decorate_prices(rows):
        result[r['item_id'], r['color_id']].append(r)
    return result if pairs is not None else result.get((item_id, colour), [])


def _price_label(r):
    """What a quote is called: its condition, ' listings' for a stock guide, then its slot ('With box' for a boxed set)."""
    label = {'new': 'New', 'used': 'Used'}.get(r['condition'], 'Price')
    if r['guide'] == 'stock':
        label += ' listings'
    if r['slot']:
        label = 'With box' if r['item_type'] == 'S' and r['slot'] == 'boxed' else label + ' · ' + r['slot'].replace('_', ' ')
    return label


def _stale(r, clock):
    """Whether a quote is older than its source allows. `clock` is a one-value memo: `now()` is read at most once per
    `decorate_prices` call, and only when a row needs it."""
    try:
        if r['observed_at'] and r['max_age_days'] is not None:
            date = collection_prices.dated(r['observed_at'])
            if date is not None:
                clock[0] = clock[0] or now()
                return (clock[0] - date).days > r['max_age_days']
    except (ValueError, TypeError, AttributeError):
        pass
    return False


def _sold_range(r):
    """Where the average sits between the lowest and the highest sold price, in percent; None when that says nothing."""
    try:
        if r['guide'] == 'sold' and r['price'] is not None and r['min'] is not None and r['max'] is not None and (r['sold'] or 0) > 1:
            low, avg, high = map(Decimal, (r['min'], r['price'], r['max']))
            if low < high and low <= avg <= high:
                return float((avg-low)/(high-low)*100)
    except (InvalidOperation, ValueError, TypeError, AttributeError):
        pass
    return None


def decorate_prices(rows):
    # Kept simple on purpose: a new branch goes into _price_label, _stale or _sold_range, not back into this loop.
    result = []
    clock = [None]
    for raw in rows:
        r = dict(raw)
        r['item_type'] = type_of(r.get('kind')) if r.get('kind') else r.get('item_type')
        r['label'] = _price_label(r)
        # #173: Brickset's new/used values came from its website in 3.3; its API has none, so they are history, never refreshed.
        r['legacy'] = r.get('source') == 'brickset' and r.get('guide') == 'valuation'
        r['age'] = r['observed_at'][:10] if isinstance(r['observed_at'], str) and r['observed_at'] else 'Age not recorded'
        r['stale'] = _stale(r, clock)
        r['range'] = _sold_range(r)
        result.append(r)
    return result


# ---------- instances: copies and stock ----------

def _scope(include_archived, alias):
    return '1=1' if include_archived else f'{alias}.archived_at IS NULL'


def _flags(db, scopes):
    """`{(entity, id): [flags]}` for the copy, stock and wish ids in `scopes` ({'copy': ids, ...}; None = all of that entity); a
    flag shows on every row it is on. One query for all three; statuses before tags, by name."""
    parts, params = [], []
    for entity, table, column in (('copy', 'copy_flag', 'copy_id'), ('stock', 'stock_flag', 'stock_id'), ('wish', 'wish_flag', 'wish_id')):
        if entity not in scopes or (scopes[entity] is not None and not scopes[entity]):
            continue
        where = f' WHERE x.{column} IN (SELECT value FROM json_each(?))' if scopes[entity] is not None else ''
        parts.append(f"SELECT f.*,'{entity}' AS entity_type,x.{column} AS entity_id FROM {table} x JOIN flag f ON f.id=x.flag_id AND f.archived_at IS NULL{where}")
        if scopes[entity] is not None:
            params.append(_in(scopes[entity]))
    flags = defaultdict(list)
    if parts:
        for r in db.execute(' UNION ALL '.join(parts) + ' ORDER BY kind,name,id', params):
            flags[r['entity_type'], r['entity_id']].append(dict(r))
    return flags


def _copy_defects(db, where, params):
    """`{copy id: (missing, damaged, parts missing, figures missing, lent)}`: the live, non-spare set lines and the missing whole figures
    (design 4.4: a retired line is no line). `missing` counts both; `lent` is the open lent pieces of those set lines (#1821), which are not missing."""
    return {r['copy_id']: (r['parts'] + r['figures'], r['damaged'], r['parts'], r['figures'], r['lent']) for r in db.execute(f'''SELECT copy_id,
        sum(parts) AS parts,sum(figures) AS figures,sum(damaged) AS damaged,sum(lent) AS lent FROM
        (SELECT p.copy_id AS copy_id,p.missing AS parts,0 AS figures,p.damaged AS damaged,{lending.lent_sql('p')} AS lent
         FROM copy_part p WHERE p.retired_at IS NULL AND p.is_spare=0 AND p.copy_figure_id IS NULL
         UNION ALL SELECT copy_id,0,missing,0,0 FROM copy_figure WHERE retired_at IS NULL)
        WHERE copy_id IN (SELECT c.id FROM copy c WHERE {where}) GROUP BY copy_id''', params)}


def _copy_bars(db, ids):
    """`{copy id: [found, missing, total, figures missing, damaged, checked by]}` for the sets list's bar, one query. The lines are the ones `_copy_defects` counts (live, not spare, not a
    figure's), so the bars add up to the heading's "parts missing". `missing` is every missing piece on those lines; `found` the pieces of the lines the
    check has answered (`checked`) less their missing, or, where the person switched "Set is checked" on or a Rebrickable pull checked the copy (`checked_by`, #489),
    every piece that is not missing: that switch is the person's word that the whole list was looked at, and a pull reads Rebrickable's Lost Parts as the whole list.
    The rest of `total` is still to check. The figures missing come next (a figure is no part of the bar, but a copy without one is not complete); the damaged pieces are
    present, so they leave the bar alone, but they are a gap by the completeness rule, so the line names them. The sixth entry is who checked the copy: 'rebrickable'
    after a pull, else None (Brick Work, or nobody). A copy with no part list has no entry.
    Lent pieces (#1821) are neither found nor missing nor still to check. Only a copy with something lent has a seventh value, its lent pieces; any other
    copy has exactly these six."""
    return {r['copy_id']: [r['found'], r['missing'], r['total'], r['figures'], r['damaged'], r['checked_by']] + ([r['lent']] if r['lent'] > 0 else [])
            for r in db.execute(f'''SELECT p.copy_id,sum(p.quantity) AS total,sum(p.missing) AS missing,sum(p.damaged) AS damaged,
        sum(CASE WHEN p.checked=1 OR f.copy_id IS NOT NULL OR c.checked_by IS NOT NULL
            THEN max(p.quantity-p.missing-{lending.lent_sql('p')},0) ELSE 0 END) AS found,
        sum({lending.lent_sql('p')}) AS lent,c.checked_by AS checked_by,
        (SELECT coalesce(sum(g.missing),0) FROM copy_figure g WHERE g.copy_id=p.copy_id AND g.retired_at IS NULL) AS figures
        FROM copy_part p JOIN copy c ON c.id=p.copy_id
        LEFT JOIN {store_copies.CHECKED_FLAG_COPIES} f ON f.copy_id=p.copy_id
        WHERE p.retired_at IS NULL AND p.is_spare=0 AND p.copy_figure_id IS NULL AND p.copy_id IN (SELECT value FROM json_each(?))
        GROUP BY p.copy_id HAVING total>0''', (_in(ids),))}


_COPY = '''SELECT c.*,i.kind,i.name,i.year,i.theme_name AS theme,i.category_name AS category,
    s.name AS storage_name,p.name AS place_name,NULL AS color_id,1 AS quantity,'copy' AS entity
    FROM copy c JOIN item i ON i.id=c.item_id LEFT JOIN storage s ON s.id=c.storage_id LEFT JOIN place p ON p.id=c.place_id'''
_STOCK = '''SELECT s.*,i.name,i.year,i.theme_name AS theme,i.category_name AS category,t.name AS storage_name,
    p.name AS place_name,l.name AS lot_name,'stock' AS entity
    FROM stock s JOIN item i ON i.id=s.item_id
    LEFT JOIN storage t ON t.id=s.storage_id LEFT JOIN place p ON p.id=s.place_id LEFT JOIN lot l ON l.id=s.lot_id'''


def instances(db, kind=None, *, include_archived=False, item_id=None, stock_only=False):
    """Bulk physical rows (copies, then stock); API archive reads opt in, web defaults stay live-only.

    `kind` is a kind word (None for all); `item_id` scopes the read to one item: same rows, same labels, same order; `stock_only` leaves
    the copies out (the API's stock list). Rows are decorated (`decorate`), copies are labelled `Set N` in creation order, flags are on the rows."""
    rows = _instances(db, kind, include_archived, item_id, stock_only)
    out = decorate(db, rows)
    for row in out:
        row['flags'] = row.pop('_flags')
    return out


def _row_filter(alias, include_archived, item_id, item_ids, kind=None):
    """(sql, params) of the WHERE that scopes copies (`c`) or stock (`s`): live or all, one item, a kind (stock only), some items."""
    sql, params = _scope(include_archived, alias), []
    if item_id is not None:
        sql, params = sql + f' AND {alias}.item_id=?', params + [item_id]
    if kind:
        sql, params = sql + f' AND {alias}.kind=?', params + [kind]
    if item_ids is not None:
        sql, params = sql + f' AND {alias}.item_id IN (SELECT value FROM json_each(?))', params + [_in(item_ids)]
    return sql, params


def _labelled_copies(db, where, params):
    """The copies of a `_row_filter('c', ...)` scope, labelled `Set N` in creation order, with their defect counts."""
    copies = [dict(r) for r in db.execute(f'{_COPY} WHERE {where} ORDER BY c.item_id,c.created_at,c.id', params)]
    counts = defaultdict(int)
    for row in copies:
        counts[row['item_id']] += 1
        row['label'] = 'Set ' + str(counts[row['item_id']])
    defects = _copy_defects(db, where, params)
    for row in copies:
        row['missing'], row['damaged'], row['missing_parts'], row['missing_figures'], row['lent'] = defects.get(row['id'], (0, 0, 0, 0, 0))
    return copies


def _instances(db, kind, include_archived, item_id, stock_only=False, item_ids=None):
    """`instances` before decoration: the rows with their flags in `_flags`. `item_ids` scopes the read to those items (every row of
    each, so a copy's `Set N` counts as in the whole list)."""
    # Kept simple on purpose: a new branch goes into _row_filter or _labelled_copies, not back into this body.
    copies = []
    if kind in (None, 'set') and not stock_only:
        copies = _labelled_copies(db, *_row_filter('c', include_archived, item_id, item_ids))
    rows = []
    if kind != 'set':
        stock_where, stock_params = _row_filter('s', include_archived, item_id, item_ids, kind)
        rows = [dict(r) for r in db.execute(f'{_STOCK} WHERE {stock_where} ORDER BY s.item_id,s.color_id,s.created_at,s.id', stock_params)]
    scoped = item_id is not None or kind or item_ids is not None
    if stock_only:
        scopes = {'stock': [r['id'] for r in rows] if scoped else None}
    elif scoped:
        scopes = {'copy': [r['id'] for r in copies], 'stock': [r['id'] for r in rows]}
    else:
        scopes = {'copy': None, 'stock': None}
    flags = _flags(db, scopes)
    for row in copies + rows:
        row['_flags'] = flags[row['entity'], row['id']]
    return copies + rows


def instance(db, entity, identifier):
    """One physical row (archived included) shaped exactly like ``instances(include_archived=True)``.

    Keyed lookups only: no collection-wide scan, so a single read costs the same on any size of store."""
    if entity == 'copy':
        row = db.execute(f'{_COPY} WHERE c.id=?', (identifier,)).fetchone()
        if not row:
            return None
        row = dict(row)
        # "Set N" is the position among every copy of the set (archived included), in creation order.
        row['label'] = copy_labels(db, [row['id']], include_archived=True)[row['id']]
        defects = _copy_defects(db, 'c.id=?', (identifier,)).get(identifier, (0, 0, 0, 0, 0))
        row['missing'], row['damaged'], row['missing_parts'], row['missing_figures'], row['lent'] = defects
    else:
        row = db.execute(f'{_STOCK} WHERE s.id=?', (identifier,)).fetchone()
        if not row:
            return None
        row = dict(row)
    row = decorate(db, [row])[0]
    row['flags'] = _flags(db, {entity: [identifier]})[entity, identifier]
    return row


def copy_labels(db, ids, include_archived=False):
    """`{copy id: 'Set N'}` for the copies among `ids` (live ones, or every one with `include_archived`), numbered as `instances(db, 'set')` numbers them (with `include_archived`, as `instances(db, 'set', include_archived=True)` does).
    The single place that reads a copy's number from SQL, use it rather than writing a copy."""
    counted, listed = ('', '') if include_archived else (' AND d.archived_at IS NULL', ' AND c.archived_at IS NULL')
    return {r[0]: 'Set ' + str(r[1]) for r in db.execute(f'''SELECT c.id,(SELECT count(*) FROM copy d WHERE d.item_id=c.item_id
        AND (d.created_at,d.id)<=(c.created_at,c.id){counted}) FROM copy c
        WHERE c.id IN (SELECT value FROM json_each(?)){listed}''', (_in(ids),))}


# ---------- the lists ----------

def _blank(row, **extra):
    return dict(row, quantity=0, instances=[], ids=[], conditions=[], statuses=[], build_states=[], storages=[], places=[], flag_names=[], lots=[],
                missing=0, damaged=0, lent=0, **extra)


def _wish_listing(db, loaded):
    """The Wishes screen's rows before the shared tail: every live wish, decorated, with its flags and sources."""
    rows = [dict(r, entity='wish', instances=[]) for r in db.execute('''SELECT w.*,w.wishlist_id AS list_id,i.name,i.year,i.theme_name AS theme,
        i.category_name AS category,l.name AS list_name FROM wish w JOIN wishlist l ON l.id=w.wishlist_id JOIN item i ON i.id=w.item_id
        WHERE w.archived_at IS NULL ORDER BY w.added_at,w.id''')]
    rows = decorate(db, rows, loaded)
    flags = _flags(db, {'wish': None})
    for row in rows:
        row['flags'] = flags['wish', row['id']]
        row['flag_names'] = [f['name'] or '' for f in row['flags']]
        _row_sources(row, [row.get('added_via')])
    return rows


def _group_instances(db, kind):
    """`{(item, colour): row}`: the live instances of a kind grouped into one row per item and colour, in reading order."""
    grouped = {}
    for r in _instances(db, kind, False, None):
        r['flags'] = r.pop('_flags')
        key = r['item_id'], r.get('color_id')
        row = grouped.setdefault(key, _blank(r, missing_parts=0, missing_figures=0) if kind == 'set' else _blank(r))
        row['quantity'] += r['quantity'] or 0
        row['instances'].append(r)
        row['ids'].append(r['id'])
        row['conditions'].append(r['condition'] or '')
        row['statuses'].append('incomplete' if r.get('lent') else (r.get('completeness') or ''))      # #1821: incomplete while lent; the stored mark stays
        row['build_states'].append(build_state.shown(r) or '')
        row['storages'].append(r['storage_id'] or 'null')
        row['places'].append(r['place_id'] or 'null')
        row['flag_names'].extend(f['name'] or '' for f in r['flags'])
        row['lots'].append(r.get('lot_id') or 'null')
        row['missing'] += r.get('missing') or 0
        row['damaged'] += r.get('damaged') or 0
        row['lent'] += r.get('lent') or 0
        if kind == 'set':
            row['missing_parts'] += r.get('missing_parts', 0)
            row['missing_figures'] += r.get('missing_figures', 0)
            row['added'] = max(row.get('added') or '', r.get('created_at') or '')    # #226: the newest copy's date added, sets only
    return grouped


def _set_extras(db, rows):
    """What only the Sets rows carry: each copy's bar, how the copies came in (`via`) and the lists they came from."""
    bars = _copy_bars(db, [i['id'] for r in rows for i in r['instances']])           # in the order of the row's instances (core/list_records.py)
    for row in rows:
        row['bars'] = [bars.get(i['id']) for i in row['instances']]
    sources = origins.sources_of(db, 'copy', [i['id'] for r in rows for i in r['instances']])   # #551: the Source filter of the Sets page
    for row in rows:
        row['via'] = sorted({i.get('added_via') or 'before' for i in row['instances']})
        row['copy_lists'] = {i['id']: [origins.list_value(s) for s in sources[i['id']]] for i in row['instances']}
        found = {origins.list_value(s): origins.list_label(s) for i in row['instances'] for s in sources[i['id']]}
        row['list'] = sorted(found)
        row['list_labels'] = found


def _add_in_sets(db, kind, grouped, rows):
    """For parts and figures: the pieces inside set copies, added to their row; an item held only in sets gets a row of its own."""
    in_sets = []
    if kind == 'part':
        net = f"sum(p.quantity-{lending.lent_sql('p')})"        # #1821: lent pieces are not the donor's; HAVING drops only what is lent to the last piece
        in_sets = [dict(r) for r in db.execute(f'''SELECT p.item_id,p.color_id,{net} AS quantity,sum(p.missing) AS missing,sum(p.damaged) AS damaged
            FROM copy_part p JOIN copy c ON c.id=p.copy_id WHERE c.archived_at IS NULL AND p.retired_at IS NULL AND p.is_spare=0
            GROUP BY p.item_id,p.color_id HAVING {net}>0 OR sum(p.quantity)<=0''')]
    elif kind == 'minifigure':
        in_sets = [dict(r) for r in db.execute('''SELECT f.item_id,NULL AS color_id,sum(f.quantity) AS quantity,sum(f.missing) AS missing,0 AS damaged
            FROM copy_figure f JOIN copy c ON c.id=f.copy_id WHERE c.archived_at IS NULL AND f.retired_at IS NULL GROUP BY f.item_id''')]
    base = {}
    if in_sets:
        for r in db.execute('''SELECT i.id AS item_id,i.name,i.year,i.theme_name AS theme,i.category_name AS category,i.kind FROM item i
                               WHERE i.id IN (SELECT value FROM json_each(?))''', (_in(r['item_id'] for r in in_sets),)):
            base[r['item_id']] = dict(r)
    for raw in in_sets:
        key = raw['item_id'], raw['color_id']
        row = grouped.get(key)
        if row is None:
            row = grouped[key] = _blank(dict(base[raw['item_id']], color_id=raw['color_id'], entity='stock'))
            rows.append(row)
        row['in_sets'] = (row.get('in_sets') or 0) + (raw['quantity'] or 0)
        row['in_sets_missing'] = row.get('in_sets_missing', 0) + (raw['missing'] or 0)      # #463: a row's missing/damaged are the loose pieces; these are the ones inside set copies
        row['in_sets_damaged'] = row.get('in_sets_damaged', 0) + (raw['damaged'] or 0)


def _owned_rows(db, kind, loaded):
    """An owned screen's rows before the shared tail: the grouped instances, the kind's extras and the pieces in sets, decorated."""
    grouped = _group_instances(db, kind)
    rows = list(grouped.values())
    if kind == 'set':
        _set_extras(db, rows)
    else:
        for row in rows:
            _row_sources(row, [i.get('added_via') for i in row['instances'] if i.get('quantity') != 0])   # an emptied stock row holds nothing
    _add_in_sets(db, kind, grouped, rows)
    rows = decorate(db, rows, loaded)
    if kind == 'instructions':
        # Booklets share their set's files, just as on the detail screen: an instructions item is a set's booklet.
        files = instruction_files(db, [r['item_id'] for r in rows])
        for row in rows:
            row['pdf_available'] = any(f['path'] for f in files.get(row['item_id'], []))
    return rows


def listing(db, type_letter, *, wishes=False):
    """The rows of a collection screen: `type_letter` S, M, P, I, O, G, B or C (wishes: every kind, `type_letter` is ignored).

    A row is an item (and colour): its owned instances grouped, with counts in sets for parts and figures, the used-sold price,
    and the theme, category and year projected on the item (design 6.3)."""
    # Kept simple on purpose: a new branch goes into _wish_listing or _owned_rows and their helpers, not back into this body.
    loaded = priorities(db)
    if wishes:
        rows = _wish_listing(db, loaded)
    else:
        if type_letter not in TYPES:
            raise ValueError('Unknown collection')
        rows = _owned_rows(db, TYPE_KIND[type_letter], loaded)
    pairs = [(r['item_id'], r.get('color_id')) for r in rows]
    props = properties(db, [i for i, _ in pairs], {r['item_id']: r['kind'] for r in rows}, loaded)
    market = prices(db, pairs=pairs) if wishes else prices(db, pairs=pairs, used_sold=True)       # a list row reads one quote, so only that one is fetched
    price_priority = loaded.get('market_price', {})
    for row in rows:
        row['properties'] = props.get(row['item_id'], {})
        row['theme'] = row.get('theme') or row['properties'].get('theme', {}).get('value', '')
        row['prices'] = market.get((row['item_id'], row.get('color_id')), [])
        row['price'] = collection_prices.choose([p for p in row['prices'] if p['guide'] == 'sold' and p.get('slot') != 'boxed'], row['kind'], price_priority, 'used')
    return rows


def storage_index(rows, storages):
    """The storages of the Sets page's index (R3-01), from the set rows `listing` returned and `options()['storages']`: every storage that holds a copy,
    with the code on its label (`short_id`), its name, how many copies it holds (each copy once, in the storage it sits in) and how many sets are filed
    under it. A set whose copies sit in two storages is filed under the first one that is set, as the grouping does (core/list_records.py `storages`).
    The order is the page's: most sets first, then most copies, then the lowest set number, then the code. Empty when no copy has a storage."""
    by_id = {s['id']: s for s in storages}
    copies, sets, first = {}, {}, {}
    for row in rows:
        held = [s for s in row.get('storages', []) if s != 'null' and s in by_id]
        for s in held:
            copies[s] = copies.get(s, 0) + 1
        if held:
            number = row.get('item_no') or ''
            key = number_key(number)
            sets[held[0]] = sets.get(held[0], 0) + 1
            first[held[0]] = min(first.get(held[0], key), key)
    order = sorted(copies, key=lambda s: (-sets.get(s, 0), -copies[s], first.get(s, (-1,)), by_id[s].get('short_id') or '', s))
    return [dict(id=s, code=by_id[s].get('short_id') or '', name=by_id[s]['name'], copies=copies[s], sets=sets.get(s, 0)) for s in order]


def part_colours(db, item_id):
    """Active colours of a part from stock, set lines and wishes, in one read."""
    return [dict(r, ink=add.colour_ink(r['rgb'])) for r in db.execute(f"""SELECT x.color_id,c.name AS color_name,c.rgb,
        sum(x.quantity) AS quantity FROM (
        SELECT color_id,quantity FROM stock WHERE kind='part' AND item_id=? AND archived_at IS NULL AND quantity>0
        UNION ALL SELECT p.color_id,max(p.quantity-p.missing-{lending.lent_sql('p')},0) FROM copy_part p JOIN copy c ON c.id=p.copy_id
            WHERE p.item_id=? AND c.archived_at IS NULL AND p.retired_at IS NULL AND p.is_spare=0 AND p.quantity>0
        UNION ALL SELECT color_id,0 FROM wish WHERE kind='part' AND item_id=? AND archived_at IS NULL AND quantity>0
        ) x LEFT JOIN color c ON c.id=x.color_id GROUP BY x.color_id
        ORDER BY c.name,x.color_id""", (item_id, item_id, item_id))]


def external_links(db, row):
    """Catalogue links of a set: BrickLink by its BrickLink number, Brickset by a confirmed Brickset link (a number of the set
    itself otherwise). An unidentified set, or one with no BrickLink number, has none.
    A custom set has no provider number, so it has no link either."""
    if row['item_type'] != 'S' or row.get('unidentified') or row.get('number_source') == items.CUSTOM:
        return []
    links = []
    try:
        kind, number, _ = items.bricklink_key(db, row['item_id'])
        links.append(('BrickLink', 'https://www.bricklink.com/v2/catalog/catalogitem.page?' + urlencode({kind: number})))
    except errors.Unidentified:
        pass
    numbers = {r[0] for r in db.execute(f"""SELECT provider_key FROM main.item_link WHERE provider='brickset' AND item_id=?
        AND status IN ({items.CONFIRMED_SQL})""", (row['item_id'],)) if r[0]}
    ambiguous = db.execute("""SELECT 1 FROM main.item_link WHERE provider='brickset' AND item_id=? AND status='to_check'
        UNION SELECT 1 FROM main.item_provider_status WHERE provider='brickset' AND item_id=? AND status IN ('to_check','unmatched') LIMIT 1""",
        (row['item_id'], row['item_id'])).fetchone()
    if not numbers and not ambiguous and re.fullmatch(r'[0-9]+-[0-9]+', row.get('number') or ''):
        numbers.add(row['number'])
    if len(numbers) == 1:
        links.append(('Brickset', 'https://brickset.com/sets/' + quote(numbers.pop(), safe='')))
    return links


# ---------- the item page ----------

def part_gap(row, whole_missing=0):
    """Required replacements, with whole missing figures covering constituents.
    The single place for this rule, use it rather than writing a copy."""
    return max(0, (row['missing'] or 0) + (row['damaged'] or 0) - whole_missing * (row['quantity'] or 0))


def _names(db, ids):
    """Batched item names and categories: prefer the collection, falling back to catalogue categories."""
    found = {}
    for store in ('main', 'catalogue') if has_catalogue(db) else ('main',):
        category = 'i.category_name' if store == 'main' else 'c.name AS category_name'
        join = '' if store == 'main' else ' LEFT JOIN catalogue.part_category c ON c.id=i.category_id'
        for r in db.execute(f'SELECT i.id,i.name,i.kind,{category} FROM {store}.item i{join} WHERE i.id IN (SELECT value FROM json_each(?))', (_in(ids),)):
            entry = found.setdefault(r['id'], dict(r))
            if store == 'catalogue' and not (entry['category_name'] or '').strip():
                entry['category_name'] = r['category_name']
    return found


def _line(item_id, color_id, quantity, *, id=None, missing=None, damaged=None, checked=None, spare=0, figure=None):
    return dict(id=id, item_id=item_id, color_id=color_id, quantity=quantity, missing=missing, damaged=damaged, checked=checked,
                spare=spare, minifig=figure)


def _catalogue_lines(db, item_id):
    """The reference part list of an item that has no copy of its own to show: the catalogue's latest (design 4.1), else the
    newest list fetched for it (design 4.2), else the matched lines of a custom set's latest version. `(parts, figures)` lines,
    spares left out; the state is not recorded."""
    parts, figures = [], []
    if has_catalogue(db):
        inventory = db.execute('SELECT id FROM catalogue.inventory WHERE item_id=? AND is_latest=1 AND retired_at IS NULL', (item_id,)).fetchone()
        if inventory:
            parts = [(r['item_id'], r['color_id'], r['quantity']) for r in db.execute(
                'SELECT item_id,color_id,quantity FROM catalogue.inventory_part WHERE inventory_id=? AND is_spare=0 ORDER BY item_id,color_id', (inventory[0],))]
            figures = [(r['item_id'], r['quantity']) for r in db.execute('SELECT item_id,quantity FROM catalogue.inventory_figure WHERE inventory_id=? ORDER BY item_id', (inventory[0],))]
    if not parts and not figures:
        fetched = db.execute('SELECT id FROM fetched_inventory WHERE item_id=? AND is_latest=1 ORDER BY fetched_at DESC,id DESC', (item_id,)).fetchone()
        if fetched:
            parts = [(r['item_id'], r['color_id'], r['quantity']) for r in db.execute(
                'SELECT item_id,color_id,quantity FROM fetched_inventory_part WHERE fetched_inventory_id=? AND is_spare=0', (fetched[0],))]
            figures = [(r['item_id'], r['quantity']) for r in db.execute('SELECT item_id,quantity FROM fetched_inventory_figure WHERE fetched_inventory_id=?', (fetched[0],))]
    if not parts and not figures:
        _, held, held_figures = store_custom.latest_lines(db, item_id)
        parts = sorted(((i, c, q) for (i, c, spare), q in held.items() if not spare), key=lambda p: (p[0], p[1] or 0))
        figures = sorted(held_figures.items())
    return [_line(i, c, q) for i, c, q in parts], [_line(i, None, q) for i, q in figures]


def _consists(db, item_id, kind, selected):
    """`(lines, spare_lines)`: what the item page lists under "Consists of".

    A copy lists its own live set lines and its live figure lines (a figure's parts are on the figure's page); a loose figure its
    own live parts; any other set or figure the reference list. Retired lines are no lines (design 4.4)."""
    if selected and selected['entity'] == 'copy':
        cid = selected['id']
        lines = [_line(r['item_id'], r['color_id'], r['quantity'], id=r['id'], missing=r['missing'], damaged=r['damaged'], checked=r['checked'], spare=r['is_spare'])
                 for r in db.execute('SELECT * FROM copy_part WHERE copy_id=? AND copy_figure_id IS NULL AND retired_at IS NULL AND is_spare=0 ORDER BY id', (cid,))]
        lent = lending.open_by_line(db, [cid])
        for line in lines:
            if line['id'] in lent:
                line['lent'] = lent[line['id']]                 # #1821: only a line with something lent has the key
        spare = db.execute('SELECT count(*) FROM copy_part WHERE copy_id=? AND copy_figure_id IS NULL AND retired_at IS NULL AND is_spare=1', (cid,)).fetchone()[0]
        components = defaultdict(list)
        for r in db.execute('SELECT * FROM copy_part WHERE copy_id=? AND copy_figure_id IS NOT NULL AND retired_at IS NULL AND is_spare=0', (cid,)):
            components[r['copy_figure_id']].append(dict(r))
        figures = []
        for f in db.execute('SELECT * FROM copy_figure WHERE copy_id=? AND retired_at IS NULL ORDER BY id', (cid,)):
            parts = components[f['id']]
            line = _line(f['item_id'], None, f['quantity'], id=f['id'], missing=f['missing'], damaged=0, figure=True)
            line.update(part_source=part_list_read.figure_source(db, f), part_source_kind=f['inventory_source'], parts_lines=len(parts), parts_missing=sum(p['missing'] for p in parts), parts_damaged=sum(p['damaged'] for p in parts),
                        missing_part_ids=[p['item_id'] for p in parts if p['missing']])
            figures.append(line)
        return lines + figures, spare
    if selected and selected['entity'] == 'stock' and kind == 'minifigure':
        return [_line(r['item_id'], r['color_id'], r['quantity'], id=r['id'], missing=r['missing'], damaged=r['damaged'], checked=r['checked'], spare=r['is_spare'])
                for r in db.execute('SELECT * FROM stock_part WHERE stock_id=? AND retired_at IS NULL ORDER BY id', (selected['id'],))], 0
    if kind in ('set', 'minifigure'):
        parts, figures = _catalogue_lines(db, item_id)
        return parts + (figures if kind == 'set' else []), 0
    return [], 0


def retired_lines(db, copy_id):
    """The lines a switch retired, named for the page (design 4.4: kept, excluded from every count, ids still valid): decorated like
    any line, each with its marks."""
    rows = part_list_read.retired_lines(db, copy_id)
    names = _names(db, [r['item_id'] for r in rows] + [r['figure_item_id'] for r in rows if r['figure_item_id']])
    out = decorate(db, [dict(r, name=(names.get(r['item_id']) or {}).get('name')) for r in rows])
    for r in out:
        r['figure_name'] = (names.get(r['figure_item_id']) or {}).get('name') if r.get('figure_item_id') else None
        r['marked'] = bool(r.get('checked') or r.get('missing') or r.get('damaged'))
    return out


def _sheet_lines(db, details):
    """The lines of a preview's `not_carried_over`, decorated, as `[{..., 'rows': n shown, 'more': n left}]` pairs of retired and capped."""
    wanted = [dict(item_id=d['item_id'] if d['kind'] == 'part' else d['figure_item'], color_id=d['color_id'], detail=d) for d in details]
    named = decorate(db, wanted)
    return [dict(n, line_kind=n['detail']['kind'], **{k: n['detail'][k] for k in ('quantity', 'missing', 'damaged', 'checked')}) for n in named]


def part_list_sheet(db, copy_id, *, choose=None):
    """The Switch sheet's data (design 4.4): one option per list the copy could move to, each with what the switch would do, read
    from `preview_switch` (the lists the real receipt will hold). `choose` (a choice key) preselects an option; the default is the
    first that is not the copy's own list. A BrickLink list that is not fetched yet cannot be switched to in place, so it is shown
    unavailable. Read-only."""
    info = part_list_read.copy_part_list(db, copy_id)
    copy = store_copies._copy_row(db, copy_id)
    picker, options = info['choices'], []

    def option(choice, label, *, latest=False, note=None, available=True, preview=True):
        entry = dict(key=part_list_read.choice_key(choice), label=label, latest=latest, note=note, available=available, current=False,
                     preview=None, retired=[], capped=[], counts={})
        if available and preview:
            shown = store_copies.preview_switch(db, copy_id, choice)
            entry.update(current=shown['same_list'], counts=shown['counts'])
            if not shown['same_list']:
                detail = shown['not_carried_over']
                entry.update(retired=_sheet_lines(db, detail['retired']), capped=_sheet_lines(db, detail['capped']), preview=True)
        options.append(entry)

    for v in picker['rebrickable']:
        option({'source': 'rebrickable', 'version': v['version']}, f'Rebrickable · version {v["ordinal"]} of {v["of"]}', latest=v['is_latest'])
    if picker['rebrickable_api']:
        option({'source': 'rebrickable_api'}, 'Rebrickable · fetched', latest=True)
    if picker['bricklink'] is None:
        option({'source': 'bricklink'}, "BrickLink's list", note='needs a BrickLink key', available=False)
    elif picker['bricklink']['fetched_inventory_id'] is not None:
        option({'source': 'bricklink'}, "BrickLink's list")
    elif copy['inventory_source'] == 'rebrickable' and not info['pending']:           # not fetched yet: the copy waits on a queued job (decision F)
        option({'source': 'bricklink'}, "BrickLink's list", note="Fetches BrickLink's list; the copy switches when it arrives", preview=False)
    else:
        option({'source': 'bricklink'}, "BrickLink's list", note='Not available while the copy waits for a list or is not on a Rebrickable list', available=False)
    live = [o for o in options if o['available'] and not o['current']]
    chosen = choose if any(o['key'] == choose and o['available'] and not o['current'] for o in options) else (
        next((o['key'] for o in live if o['latest']), live[0]['key'] if live else None))
    return dict(info=info, options=options, chosen=chosen, set_item_id=copy['item_id'], label=copy_labels(db, [copy_id]).get(copy_id, 'This set'))


def _shown_source(db, selected):
    """#551: where the shown copy, stock row or wish came from, or None for a row of no origin table."""
    if not (selected and selected.get('entity') in origins.TABLES):
        return None
    from ..web.formatting import short_date
    source = origins.body(selected.get('added_via'), origins.sources_of(db, selected['entity'], [selected['id']])[selected['id']])
    source['chip'] = origins.chip(selected.get('added_via'))
    source['lines'] = ['Last synced from ' + origins.SITE_NAMES.get(l['site'], l['site']) + (': ' + l['list_name'] if l['list_name'] else '')
                       + ' · ' + short_date(l['synced_at'], True) for l in source['last_synced_from']]
    return source


def _price_sections(db, item_id, colour, kind, letter, price_priority):
    """The price cards of the item page: every live observation decorated, the per-condition rows, the history and the valuations."""
    observations = [dict(r, item_type=letter) for r in db.execute('''SELECT o.*,f.max_age_days FROM price_observation o
        LEFT JOIN source_freshness f ON f.source=o.source AND f.kind='prices'
        WHERE o.item_id=? AND o.color_id IS ? AND o.voided_at IS NULL ORDER BY o.observed_at DESC,o.id DESC''', (item_id, colour))]
    records = decorate_prices(observations)
    condition_prices = collection_prices.condition_rows(records, kind, price_priority)
    history = collection_prices.history(observations, collection_prices.choose([p for p in records if p['guide'] == 'sold' and p.get('slot') != 'boxed'], kind, price_priority, 'used'))
    estimate = collection_prices.choose([p for p in records if p['guide'] in ('valuation', 'manual') and p.get('slot') != 'boxed'],
                                        kind, price_priority)
    valuation = [p for p in (collection_prices.with_box(records, kind, price_priority), estimate) if p]
    return dict(price_records=records, condition_prices=condition_prices, price_history=history, valuation_prices=valuation)


def _wish_verdict(db, row, wish, kind, price_priority):
    """#655: the answer the wish page opens with, the price shown against the max exactly as the Wishlist tile does it (planning.wishes).
    Adds the fill state and the list name to `wish`."""
    from . import currency, planning, wish_progress
    condition = wish.get('condition') if wish.get('condition') in ('new', 'used') else None
    shown = collection_prices.choose(row['condition_prices'], kind, price_priority, condition) or collection_prices.choose(
        [p for p in row['prices'] if p['guide'] in ('sold', 'stock') and p.get('slot') != 'boxed'], kind, price_priority, condition)
    probe = dict(wish, display_price=shown)
    probe['max_state'], probe['max_margin'] = planning.max_comparison(probe, currency.rates(db))
    wish_progress.annotate(db, [probe])
    wish.update({k: probe[k] for k in ('qty_filled', 'qty_filled_source', 'filled')})
    verdict = dict(state=planning.wish_state(probe), margin=probe['max_margin'], price=shown, conversion=probe.get('max_conversion'))
    found = db.execute('SELECT name FROM wishlist WHERE id=?', (wish['list_id'],)).fetchone()
    wish['list_name'] = found[0] if found else None
    return verdict


def _copy_partout(db, row, selected):
    """#38: complete, as is and parted out for the shown copy."""
    from . import partout, planning
    config, stamp = planning.configuration(db), now()
    complete = planning.quote(row['prices'], selected.get('condition') or 'used', config, stamp)
    override = selected.get('current_value')
    # #123: the incomplete-set discount only for a copy with a gap, by the completeness rule (spares and a figure's own parts are none):
    # the copy's own defect counts (_copy_defects) are exactly those lines.
    gap = bool(selected['missing'] or selected['damaged'])
    discount = config['incomplete_discount_pct'] if gap else 0
    as_is = (Decimal(str(override)) if override is not None and selected.get('current_value_currency') == config['bricklink_currency']
             else Decimal(str(complete['price'])) * (100 - discount) / 100 if complete else None)
    return partout.compare(dict(complete_quote=complete, current_value=as_is,
                                comparison_currency=config['bricklink_currency']), partout.values(db, [selected['id']]).get(selected['id']))


def _consists_entries(db, lines, loaded):
    """The "consists of" lines of the item page, named, decorated and with their gap (`deficit`); `can_take` is filled in by `_matching`."""
    names = _names(db, [l['item_id'] for l in lines] + [pid for l in lines for pid in l.get('missing_part_ids', [])])
    consists = []
    for line in lines:
        entry = dict(line, name=(names.get(line['item_id']) or {}).get('name'),
                     category=(names.get(line['item_id']) or {}).get('category_name'))
        if line.get('minifig'):
            entry['missing_part_names'] = list(dict.fromkeys((names.get(i) or {}).get('name') or str(i) for i in line['missing_part_ids']))
            # #34: the line shows short body-part names, from the categories already fetched for the whole page.
            entry['missing_part_short'] = figure_parts.short_names(
                [((names.get(i) or {}).get('category_name'), (names.get(i) or {}).get('name') or str(i)) for i in dict.fromkeys(line['missing_part_ids'])])
        consists.append(entry)
    consists = decorate(db, consists, loaded)
    for entry in consists:
        if entry.pop('minifig', None):
            entry['minifig_no'] = entry['item_no'] or str(entry['item_id'])
            entry['comparison_figure_id'] = entry.get('id')
        entry['contexts'] = [dict(entry, contexts=None)]
        entry['missing_recorded'] = entry['missing'] is not None
        entry['deficit'] = 0 if entry['spare'] else part_gap(entry)
        entry['can_take'] = 0
    return consists


def _show_pull_checked(consists, selected):
    """#489: a copy a pull labelled (copy.checked_by) counts every line as checked, as its bars and the sets list do (_copy_bars): the label
    covers the whole list, the pull marks only the lines with lost parts. Display only; the stored lines are untouched (Argon review, 23.11.)."""
    if selected and selected.get('entity') == 'copy' and selected.get('checked_by'):
        for entry in consists:
            if entry.get('missing') is not None and not entry.get('checked'):
                entry['checked'] = 1


def _part_groups(db, consists, kind):
    """`(grouping, groups)`: the part list's grouping mode and its groups with their counts; sets each entry's `group`."""
    from . import part_groups
    grouping = part_groups.mode(db) if kind == 'set' else 'none'
    grouped, moved = defaultdict(list), part_groups.overrides(db)
    for entry in consists:
        entry['group'] = (None if entry['item_type'] == 'M' or entry.get('minifig_no')
                          else part_groups.group_of(entry.get('category'), grouping, moved))
        if entry['group']:
            grouped[entry['group']].append(entry)
    groups = []
    for name in part_groups.order(grouped, grouping):
        parts = grouped[name]
        missing = sum(p['deficit'] for p in parts)
        checked = sum(bool(p.get('checked')) for p in parts)
        todo = len(parts) - checked
        lent = sum(p.get('lent', 0) for p in parts)
        group = dict(name=name, rows=parts, pieces=sum(p['quantity'] or 0 for p in parts),
                     missing=missing, checked=checked, todo=todo, open=bool(missing or todo))
        if lent:     # #1821: the key is there only when something is lent
            group['lent'] = lent
        groups.append(group)
    return grouping, groups


def _required_lines(consists):
    """The set's required lines of `consists`: no figures, no spares."""
    return [p for p in consists if p['item_type'] != 'M' and not p.get('minifig_no') and not p['spare']]


def _donor_pieces(db, consists, selected):
    """`{'in_donors': pieces}` the donors cover of what loose stock cannot fill of a set copy's required lines (#1825), `{}` when none.
    Needs `can_take`, so it is read after `_matching`."""
    wants = [(selected['id'], p['item_id'], p.get('color_id'), p['deficit'] - p['can_take'])
             for p in _required_lines(consists) if p['deficit'] > p['can_take']]
    pieces = lending.in_donors(db, wants).get(selected['id'])
    return {'in_donors': pieces} if pieces else {}


def _damaged_here(part):
    """The damaged pieces of a line that are there: a count stored above the limit (before #1906) stops at the pieces neither missing nor lent."""
    missing = part['missing'] or 0
    here = max((part['quantity'] or 0) - missing - part.get('lent', 0), 0)
    return min(part['deficit'] - min(missing, part['deficit']), here)


def _progress(db, consists, selected, spare_lines):
    """`(progress, figure_progress)`: the check's counts over the required lines (no figures, no spares) and the figures present.
    `counts_checked` is whether the copy counts as checked (`store_copies.is_checked`, #1797). `lent` is the open lent pieces of a copy's
    required lines (#1821), neither found, missing nor to check; the key is there only when something is lent (as the bar's seventh value):
    read it with `.get('lent', 0)`. `spare_parts` is the pieces of a copy's checked spare lines, which a dissolve moves to loose stock too;
    `unchecked_spares` the pieces of the others, which stay with it (#1908), there only when there are any.
    `checked_damaged_pieces` is the part of `damaged_pieces` that is on checked required lines, all of them when the copy counts as checked."""
    required = _required_lines(consists)
    own_copy = bool(selected and selected['entity'] == 'copy')
    # #1824: `_consists` only counts the spare lines (`spare_lines`), so their pieces are read here, by the rule of `lending._dissolve`.
    spare_parts, unchecked_spares = db.execute('''SELECT coalesce(sum(CASE WHEN checked=1 THEN max(quantity-coalesce(missing,0),0) END),0),
        coalesce(sum(CASE WHEN checked=1 THEN 0 ELSE max(quantity-coalesce(missing,0),0) END),0) FROM copy_part
        WHERE copy_id=? AND copy_figure_id IS NULL AND retired_at IS NULL AND is_spare=1''', (selected['id'],)).fetchone() if own_copy else (0, 0)
    counts_checked = own_copy and store_copies.is_checked(db, selected['id'])
    check_recorded = own_copy and bool(
        any(r['checked'] or r['missing'] or r['damaged'] for r in consists if r['missing'] is not None) or counts_checked)
    missing = sum(p['deficit'] for p in required)
    missing_pieces = sum(min(p['missing'] or 0, p['deficit']) for p in required)     # #1340: a capped line counts its missing pieces first
    checked = sum(p['quantity'] or 0 for p in required if p.get('checked'))
    settled = counts_checked or bool(own_copy and selected.get('completeness') == 'sealed')     # a sealed copy needs no check
    found = to_check = lent = 0     # #1818: as `_copy_bars`; a damaged piece is present, so it is found
    for p in required:
        line_lent = p.get('lent', 0)
        lent += line_lent
        present = max((p['quantity'] or 0) - (p['missing'] or 0) - line_lent, 0)
        if settled or bool(p.get('checked')):
            found += present
        else:
            to_check += present
    progress = dict(
        total=sum(p['quantity'] or 0 for p in required), missing=missing,
        missing_pieces=missing_pieces, damaged_pieces=missing - missing_pieces,
        checked_damaged_pieces=sum(_damaged_here(p) for p in required if counts_checked or p.get('checked')),
        found=found, to_check=to_check,
        checked=checked, can_take=sum(p['can_take'] for p in required),
        different=len({(p['item_id'], p.get('color_id')) for p in required}),
        lines=len(required), checked_lines=sum(bool(p.get('checked')) for p in required),
        check_recorded=check_recorded, counts_checked=counts_checked, spare_lines=spare_lines, spare_parts=spare_parts,
        missing_lines=sum(1 for p in consists if not p['spare'] and (p['missing'] or 0) > 0))     # #215: lines a missing-only check would walk
    if lent:
        progress['lent'] = lent
    if unchecked_spares:
        progress['unchecked_spares'] = unchecked_spares
    figures = [p for p in consists if p.get('minifig_no')]
    figure_progress = dict(total=sum(p['quantity'] or 0 for p in figures),
                           present=sum(max((p['quantity'] or 0)-(p['missing'] or 0), 0) for p in figures))
    progress['known'] = bool(required) and own_copy and (missing > 0 or lent > 0 or checked > 0 or counts_checked)
    return progress, figure_progress


def _donor_name(row):
    """`(name, label)` of the set or MOC lent parts went to: 'Highway Diner' and 'Highway Diner · 99105-1' (a MOC says 'MOC' for its number)."""
    if not row:
        return 'a set', 'a set'
    number = 'MOC' if (row.get('number') or '').upper().startswith('MOC') else row.get('number_text') or ''
    name = row.get('name') or number or 'a set'
    return name, f'{name} · {number}' if number and number != name else name


def _donor_sentence(kind, pieces):
    """What returning the parts of one destination changes there."""
    one = pieces == 1
    if kind == 'deleted':
        return f"The copy is gone. Return the {'part' if one else 'parts'} here when you have {'it' if one else 'them'} back."
    what, parts = ('it', '1 part') if one else ('them', f'{pieces} parts')
    return f'Returning {what} takes {parts} out of loose stock.' if kind == 'stock' else f'Returning {what} makes {parts} missing there again.'


def _donor_box(db, copy_id):
    """The donor box of a parted-out copy (#1824): `dict(available, lent, groups)`. One group per destination, sets and MOCs first, then loose
    stock, then deleted copies: `dict(kind, copy_id, item_id, name, label, pieces, sentence, rows)`, `rows` the open lendings, decorated.
    A fixed number of queries, however many lendings there are."""
    lent = [r for r in lending.lendings_of(db, copy_id) if r['to_copy_id'] != copy_id]       # not the parts this copy borrowed itself
    copy_ids = {r['to_copy_id'] for r in lent if r['to_copy_id'] is not None}
    set_of = {r['id']: r['item_id'] for r in db.execute('SELECT id,item_id FROM main.copy WHERE id IN (SELECT value FROM json_each(?))', (_in(copy_ids),))}
    sets = {r['item_id']: r for r in decorate(db, [dict(item_id=i, color_id=None) for i in sorted(set(set_of.values()))])}
    labels = copy_labels(db, copy_ids)
    parts = decorate(db, [dict(lending_id=r['id'], item_id=r['item_id'], color_id=r['color_id'], quantity=r['quantity']) for r in lent])
    groups = {}
    for r, part in zip(lent, parts):
        kind = 'stock' if r['to_kind'] == 'stock' else 'deleted' if r['to_deleted'] else 'copy'
        group = groups.setdefault((kind, r['to_copy_id']), dict(kind=kind, copy_id=r['to_copy_id'], item_id=set_of.get(r['to_copy_id']), pieces=0, rows=[]))
        group['pieces'] += r['quantity']
        group['rows'].append(part)
    ordered = sorted(groups.values(), key=lambda g: ('copy', 'stock', 'deleted').index(g['kind']))
    live = [g['item_id'] for g in ordered if g['kind'] == 'copy']
    for group in ordered:
        group['name'], group['label'] = ('loose stock',) * 2 if group['kind'] == 'stock' else _donor_name(sets.get(group['item_id']))
        if group['kind'] == 'copy' and live.count(group['item_id']) > 1 and group['copy_id'] in labels:      # two copies of one set: say which
            number = labels[group['copy_id']].replace('Set ', 'Copy ')
            group['name'], group['label'] = f"{group['name']} · {number}", f"{group['label']} · {number}"
        group['sentence'] = _donor_sentence(group['kind'], group['pieces'])
    return dict(available=sum(r['have'] for r in lending.donor_lines(db, copy_ids=[copy_id])), lent=sum(r['quantity'] for r in lent), groups=ordered)


def _consolidated(all_instances):
    """The loose stock rows grouped by storage, condition and lot, with their summed quantity and their lines."""
    consolidated = {}
    for instance in all_instances:
        if instance['entity'] != 'stock':
            continue
        key = instance['storage_id'], instance['condition'], instance['lot_id']
        group = consolidated.setdefault(key, dict(instance, quantity=0, lines=[]))
        group['quantity'] += instance['quantity'] or 0
        group['lines'].append(instance)
    return list(consolidated.values())


def detail(db, item_id, *, colour=None, copy_id=None, stock_id=None, wish_id=None):
    """Everything the item page shows. `colour` is a colour id for a part (a part is always held in a colour)."""
    # Kept simple on purpose: a new section goes into a helper of its own (as _price_sections, _part_groups, _progress), not back into this body.
    base = db.execute('SELECT * FROM main.item WHERE id=?', (item_id,)).fetchone()
    if base is None and has_catalogue(db):
        base = db.execute('SELECT id,kind,name,year FROM catalogue.item WHERE id=?', (item_id,)).fetchone()
    if base is None:
        raise ValueError('Item is unavailable')
    kind = base['kind']
    letter = type_of(kind)
    if kind != 'part':
        colour = None
    all_instances = [r for r in instances(db, kind, item_id=item_id) if kind != 'part' or r['color_id'] == colour]
    selected = next((r for r in all_instances if r['id'] == (copy_id or stock_id)), None)
    if copy_id or stock_id:
        if selected is None:
            raise ValueError('Instance is unavailable')
    elif all_instances:
        selected = all_instances[0]
    wish = None
    if wish_id:
        r = db.execute('SELECT * FROM wish WHERE id=? AND archived_at IS NULL', (wish_id,)).fetchone()
        if not r or r['item_id'] != item_id or (kind == 'part' and r['color_id'] != colour):
            raise ValueError('Wish is unavailable')
        wish = dict(r, entity='wish', list_id=r['wishlist_id'], flags=_flags(db, {'wish': [wish_id]})['wish', wish_id])
        selected = wish
    loaded = priorities(db)
    price_priority = loaded.get('market_price', {})
    row = decorate(db, [dict(item_id=item_id, color_id=colour, name=base['name'], year=base['year'],
                             theme=base['theme_name'] if 'theme_name' in base.keys() else None,
                             category=base['category_name'] if 'category_name' in base.keys() else None)], loaded)[0]
    props = properties(db, [item_id], loaded=loaded).get(item_id, {})
    row.update(instances=all_instances, selected=selected, wish=wish, properties=props, prices=prices(db, item_id, colour))
    row['theme'] = row.get('theme') or props.get('theme', {}).get('value', '')
    row['external_links'] = external_links(db, row)
    row['source'] = _shown_source(db, selected)
    row.update(_price_sections(db, item_id, colour, kind, letter, price_priority))
    if wish:
        row['wish_verdict'] = _wish_verdict(db, row, wish, kind, price_priority)
    own_copy = bool(selected and selected['entity'] == 'copy')
    row['retail'] = retail(db, item_id) if kind == 'set' else None
    row['retail_saving'] = None
    if row['retail'] and own_copy:
        from . import retail as retail_module
        row['retail_saving'] = retail_module.saving(selected.get('purchase_price'), selected.get('purchase_currency'), row['retail'], exchange_rates(db))
    row['partout'] = _copy_partout(db, row, selected) if kind == 'set' and own_copy else None
    donor = kind == 'set' and own_copy and selected.get('build_state') == 'parted_out' and selected.get('completeness') != 'sealed'
    row['donor'] = _donor_box(db, selected['id']) if donor else None
    row['available'] = lending.available(db, selected['id']) if kind == 'set' and own_copy else 0
    lines, spare_lines = _consists(db, item_id, kind, selected)
    consists = _consists_entries(db, lines, loaded)
    row.update(_matching(db, item_id, kind, colour, selected, all_instances, consists))
    _show_pull_checked(consists, selected)
    row['part_list_grouping'], row['part_groups'] = _part_groups(db, consists, kind)
    row['consists'] = consists
    row['part_list'] = row['retired_lines'] = None
    if kind == 'set' and own_copy:
        row['part_list'] = part_list_read.copy_part_list(db, selected['id'])
        for entry in consists:
            if entry.get('minifig_no'):
                entry['part_list_change'] = row['part_list']['figure_changes'].get(entry['id'])
        row['retired_lines'] = retired_lines(db, selected['id'])
    row['progress'], row['figure_progress'] = _progress(db, consists, selected, spare_lines)
    if kind == 'set' and own_copy:
        row['progress'].update(_donor_pieces(db, consists, selected))
        settled = row['progress']['counts_checked'] or selected.get('completeness') == 'sealed'     # as in `_progress`
        row['unchecked_damaged'] = 0 if settled else sum(_damaged_here(p) for p in _required_lines(consists) if not p.get('checked'))
    owner = selected if selected and selected['entity'] in ('copy', 'stock') else None
    row['photos'] = [dict(r, url=None) for r in db.execute(                   # the file route for an own photo comes with M.8d
        'SELECT * FROM photo WHERE item_id=? AND copy_id IS ? AND stock_id IS ? AND archived_at IS NULL ORDER BY created_at,id',
        (item_id, owner['id'] if owner and owner['entity'] == 'copy' else None, owner['id'] if owner and owner['entity'] == 'stock' else None))]
    row['instruction_set_id'] = None
    if row['item_type'] == 'I':
        from .admin import instruction_set_of
        try:
            row['instruction_set_id'] = instruction_set_of(db, item_id)
        except ValueError:
            pass
    row['instructions'] = instruction_files(db, [item_id]).get(item_id, [])
    row['archived_instructions'] = instruction_files(db, [item_id], archived=True).get(item_id, [])
    row['consolidated'] = _consolidated(all_instances)
    row['used_in'] = _used_in(db, item_id, colour, kind)
    if kind == 'minifigure':
        figure_detail(db, row)
    if kind == 'part' and colour is not None:
        from . import supersets
        row['found_in'] = supersets.found_in(db, item_id, colour)
    return row


def _own_matches(db, found, item_id, kind, colour, selected, loose_figure):
    """The matches of `found` this page is about: a loose figure's own, a set copy's, a booklet's by its number, else the item's."""
    if loose_figure:
        return [r for r in found if (r['target'] == 'stock-part' and r['copy_id'] == selected['id']) or r['key'] == (item_id, colour)]
    if kind == 'set' and selected and selected['entity'] == 'copy':
        return [r for r in found if r['copy_id'] == selected['id']]
    if kind in ('instructions', 'box'):
        from . import workbench
        number = workbench._booklet_numbers(db, [dict(item_id=item_id)]).get(item_id)
        return [r for r in found if number is not None and r['key'] == (kind, number)]
    return [r for r in found if r['key'] == (item_id, colour)]


def _set_can_take(consists, mine, loose_figure, sources):
    """Sets `can_take` on every line of `consists`: what its matches could fill, each source's stock spent only once, in `workbench.take_order`.

    `sources` is `{stock id: workbench.NAMED_STOCK row}` of the matches. A line that could take a piece from a lot also gets `loose_places`,
    one `dict(count, lot_id, lot_name)` per lot (and one for the pieces in no lot), in the order Take would draw from them."""
    from . import workbench
    budget, by_gap = {}, defaultdict(list)
    for match in mine:
        by_gap[match['target'], str(match['target_id'])].append(match)
        budget[match['source_id']] = match['have']
    for entry in consists:
        target = 'stock-part' if loose_figure else 'figure' if entry.get('minifig_no') else 'part'
        need, take, places = entry['deficit'], 0, {}
        candidates = list(by_gap.get((target, str(entry['id'])), []))
        while need and candidates:
            match = min(candidates, key=lambda m: workbench.take_order(sources[m['source_id']], budget[m['source_id']], need))
            candidates.remove(match)
            amount = min(need, match['suggested'], budget[match['source_id']])
            if not amount:
                continue
            take += amount
            need -= amount
            budget[match['source_id']] -= amount
            source = sources[match['source_id']]
            place = places.setdefault(source['live_lot_id'], dict(count=0, lot_id=source['live_lot_id'], lot_name=source['lot_name']))
            place['count'] += amount
        entry['can_take'] = take
        if any(lot_id is not None for lot_id in places):
            entry['loose_places'] = list(places.values())


def _figure_matching(found, mine, all_gaps, all_instances):
    """A figure page's own Matching facts: its two groups and the 'Fits N, completes M' headline (sets `display_item` in `mine`)."""
    for match in mine:
        match['display_item'] = match['copy']
    groups = [('Copies that need this figure', [r for r in mine if r['target'] != 'stock-part']),
              ('Loose copies that could fill them', [r for r in mine if r['target'] == 'stock-part'])]
    # Each loose copy is an independent candidate, with stock capped within that copy. Every gap counts, so partial coverage cannot
    # count as complete.
    loose_ids = {r['id'] for r in all_instances if r['entity'] == 'stock'}
    candidates = defaultdict(list)
    for match in found:
        if match['target'] == 'stock-part' and match['copy_id'] in loose_ids:
            candidates[match['copy_id']].append(match)
    completed = 0
    for identifier, rows in candidates.items():
        remaining = {r['source_id']: r['have'] for r in rows}
        by_target = defaultdict(list)
        for match in rows:
            by_target[str(match['target_id'])].append(match)
        missing = 0
        for gap in all_gaps:
            if gap['target'] != 'stock-part' or gap['copy_id'] != identifier:
                continue
            need = gap['need']
            for match in by_target[str(gap['target_id'])]:
                take = min(need, remaining[match['source_id']])
                need -= take
                remaining[match['source_id']] -= take
            missing += need
        completed += missing == 0
    fits = len({r['copy_id'] for r in mine if r['target'] != 'stock-part'})
    return dict(matching_groups=groups,
                figure_matching_headline=f"Fits {fits} {'set' if fits == 1 else 'sets'}, completes {completed} {'figure' if completed == 1 else 'figures'}")


def _matching(db, item_id, kind, colour, selected, all_instances, consists):
    """The Matching module of the item page (M.8e): the loose stock that could fill the gaps this page is about, and how many each
    "consists of" line could take. Only the gaps that can reach this item's matches are read (`workbench.relevant`). Sets the `can_take`
    of the lines in `consists` and returns `matches`, `matching_headline` (and, for a figure, its headline and groups)."""
    # Kept simple on purpose: a new branch goes into _own_matches, _set_can_take or _figure_matching, not back into this body.
    from . import workbench
    stock_ids = {r['id'] for r in all_instances if r['entity'] == 'stock'} if kind == 'minifigure' else set()
    copy_ids = {selected['id']} if selected and selected['entity'] == 'copy' else set()
    all_gaps = workbench.gaps(db, only=workbench.relevant(db, item_id, colour, kind, copy_ids=copy_ids, stock_ids=stock_ids))
    found = workbench.matches(db, all_gaps=all_gaps)
    loose_figure = bool(selected and selected['entity'] == 'stock' and kind == 'minifigure')
    mine = _own_matches(db, found, item_id, kind, colour, selected, loose_figure)
    out = dict(matching_headline=matching_headline(mine))
    if kind in ('part', 'minifigure'):
        # The page says "Sorted by fewest parts left": completing matches first, then the destination copy with the fewest distinct
        # required gaps left (stable otherwise).
        left, _ = workbench.completion_context(db, all_gaps)
        mine = sorted(mine, key=lambda r: (not r['completes'], sum(left[r['copy_id']].values()) if r['copy_id'] in left else 0))
    mine = [dict(r, display_note=matching_note(r['source_note'])) for r in mine]
    source_ids = {r['source_id'] for r in mine}
    sources = {r['id']: dict(r) for r in db.execute(workbench.NAMED_STOCK + ' WHERE s.id IN (SELECT value FROM json_each(?))', (_in(source_ids),))}
    _set_can_take(consists, mine, loose_figure, sources)
    out['matches'] = mine
    if kind == 'minifigure':
        out.update(_figure_matching(found, mine, all_gaps, all_instances))
    return out


def instruction_files(db, item_ids, *, archived=False):
    """`{item id: [files]}`: a booklet shares its files with the set of the same number, in both directions (concept: Boxes and instructions)."""
    found = defaultdict(list)
    for r in db.execute("""SELECT a.id AS owner,f.*,l.file_id AS folder_link,l.size AS folder_size,l.missing_at AS folder_missing_at
        FROM main.item a JOIN main.item b ON b.id=a.id
        OR (b.born_key=a.born_key AND a.born_key IS NOT NULL AND b.kind IN ('set','instructions') AND a.kind IN ('set','instructions'))
        JOIN instruction_file f ON f.item_id=b.id AND (f.archived_at IS NOT NULL)=?
        LEFT JOIN main.instruction_folder_file l ON l.file_id=f.id
        WHERE a.id IN (SELECT value FROM json_each(?)) ORDER BY f.id""", (int(archived), _in(item_ids))):
        file = dict(r)
        linked, size, missing_at = (file.pop(key) for key in ('folder_link', 'folder_size', 'folder_missing_at'))
        file['from_folder'] = linked is not None
        file['missing_from_folder'] = linked is not None and missing_at is not None
        if linked is not None:      # the size of the last scan: a list never looks into the folder
            file['size_kb'] = round(size / 1024) if missing_at is None else None
        else:
            from .media import media_root
            target = (media_root(db) / r['path']).resolve()
            try:
                file['size_kb'] = round(target.stat().st_size / 1024) if target.is_relative_to(media_root(db) / 'data/instructions') else None
            except OSError:
                file['size_kb'] = None
        found[r['owner']].append(file)
    return found


def _used_in(db, item_id, colour, kind):
    """The live copies that hold the item: a part by its set lines and figure components, a figure by its figure lines."""
    if kind == 'minifigure':
        found = db.execute('''SELECT c.id AS copy_id,c.item_id AS set_id,f.id AS copy_figure_id,f.quantity,f.missing,0 AS damaged,NULL AS color_id
            FROM copy_figure f JOIN copy c ON c.id=f.copy_id WHERE f.item_id=? AND f.retired_at IS NULL AND c.archived_at IS NULL ORDER BY c.item_id,c.created_at,c.id''', (item_id,))
    else:
        net = f"sum(p.quantity-{lending.lent_sql('p')})"        # #1821: lent pieces are not the donor's; HAVING drops only what is lent to the last piece
        found = db.execute(f'''SELECT c.id AS copy_id,c.item_id AS set_id,{net} AS quantity,sum(p.missing) AS missing,sum(p.damaged) AS damaged,p.color_id
            FROM copy_part p JOIN copy c ON c.id=p.copy_id WHERE p.item_id=? AND p.color_id IS ? AND p.is_spare=0 AND p.retired_at IS NULL AND c.archived_at IS NULL
            GROUP BY c.id HAVING {net}>0 OR sum(p.quantity)<=0 ORDER BY c.item_id,c.created_at,c.id''', (item_id, colour))
    used = [dict(r) for r in found]
    decorated = {r['item_id']: r for r in decorate(db, [dict(item_id=s, color_id=None) for s in sorted({u['set_id'] for u in used})])}
    labels = copy_labels(db, [u['copy_id'] for u in used])
    out = []
    for u in used:
        s = decorated[u['set_id']]
        out.append(dict(u, item_id=u['set_id'], item_type=s['item_type'], item_no=s['item_no'], number_text=s['number_text'], name=s['name'],
                        image=s['image'], color_name=None, rgb=None, ink=None, unresolved=s['unresolved'], unidentified=s['unidentified'],
                        label=labels.get(u['copy_id'], 'Set'), kind=s['kind'], number=s['number'], also=s['also']))
    return out


def _figure_part_warnings(catalogue, components, loose, copies, set_numbers):
    """A figure's parts over the catalogue and every holder, `{(item, colour): part}`, each with the holders where it has a gap."""
    parts = {}
    for p in [*catalogue, *components, *loose]:
        key = p['item_id'], p['color_id']
        part = parts.setdefault(key, dict(item_id=p['item_id'], color_id=p['color_id'], quantity=p['quantity'], warnings=[]))
        warning = None
        if p.get('copy_id') in copies:
            per_figure = (p['quantity'] / p['figures']) if p.get('figures') else 0
            if part_gap(dict(missing=p['missing'], damaged=p['damaged'], quantity=per_figure), whole_missing=p['figures_missing'] or 0):
                warning = dict(label=copies[p['copy_id']], item_no=set_numbers.get(p['copy_id'], ''), missing=p['missing'] or 0, damaged=p['damaged'] or 0)
        elif (p.get('missing') or p.get('damaged')) and p.get('stock_id'):
            warning = dict(label='Loose', item_no='', missing=p.get('missing') or 0, damaged=p.get('damaged') or 0)
        if warning and warning not in part['warnings']:
            part['warnings'].append(warning)
    return parts


def _loose_conditions(instances):
    """How many loose figures there are in each condition."""
    conditions = {}
    for r in instances:
        condition = r.get('condition')
        conditions[condition] = conditions.get(condition, 0) + (r['quantity'] or 0)
    return conditions


def _catalogue_ids(db, row):
    """The item's number at Rebrickable, BrickLink and Brickset: its born number, then its first confirmed link per provider."""
    found = {'Rebrickable': row['number'] if row.get('number_source') == 'rebrickable' else None, 'BrickLink': None, 'Brickset': None}
    if row.get('number_source') == 'bricklink':
        found['BrickLink'] = row['number']
    for r in db.execute(f"""SELECT provider,provider_key FROM main.item_link WHERE item_id=? AND status IN ({items.CONFIRMED_SQL})
                           ORDER BY preferred DESC,provider,provider_key""", (row['item_id'],)):
        label = {'bricklink': 'BrickLink', 'brickset': 'Brickset'}.get(r['provider'])
        if label and (found[label] is None):
            found[label] = r['provider_key']
    return found


def figure_detail(db, row):
    """Figure-wide display facts: its parts across every holder, the sets and the wishes it is in (retired lines excluded)."""
    # Kept simple on purpose: a new branch goes into _figure_part_warnings, _loose_conditions or _catalogue_ids, not back into this body.
    item_id = row['item_id']
    components = [dict(r) for r in db.execute('''SELECT p.item_id,p.color_id,p.quantity,p.missing,p.damaged,p.copy_id,f.quantity AS figures,f.missing AS figures_missing
        FROM copy_part p JOIN copy_figure f ON f.id=p.copy_figure_id AND f.copy_id=p.copy_id JOIN copy c ON c.id=p.copy_id
        WHERE f.item_id=? AND p.retired_at IS NULL AND f.retired_at IS NULL AND c.archived_at IS NULL AND p.is_spare=0''', (item_id,))]
    loose = [dict(r) for r in db.execute('''SELECT p.item_id,p.color_id,p.quantity,p.missing,p.damaged,p.stock_id FROM stock_part p
        JOIN stock s ON s.id=p.stock_id WHERE s.item_id=? AND s.archived_at IS NULL AND p.retired_at IS NULL AND p.is_spare=0''', (item_id,))]
    catalogue, _ = _catalogue_lines(db, item_id)
    copies = copy_labels(db, [p['copy_id'] for p in components] + [u['copy_id'] for u in row['used_in']])
    set_numbers = {u['copy_id']: u['number_text'] or u['name'] for u in row['used_in']}
    parts = _figure_part_warnings(catalogue, components, loose, copies, set_numbers)
    names = _names(db, [k[0] for k in parts])
    row['figure_components'] = decorate(db, [dict(p, name=names.get(p['item_id'], {}).get('name')) for p in parts.values()])
    if has_catalogue(db):
        from . import set_scoring, supersets
        index, _ = set_scoring.index_for(db)
        custom = set_scoring.custom_index(db, index)
        for part in row['figure_components']:
            if part['color_id'] is not None:
                part['found_in_sets'] = supersets.counts(index, part['item_id'], part['color_id'], custom)['sets']
    for used in row['used_in']:
        used['parts_missing'] = sum((p['missing'] or 0) + (p['damaged'] or 0) for p in components if p['copy_id'] == used['copy_id'])
    row['loose_count'] = sum(r['quantity'] or 0 for r in row['instances'])
    row['set_count'] = sum(r['quantity'] or 0 for r in row['used_in'])
    row['loose_conditions'] = _loose_conditions(row['instances'])
    row['figure_wishes'] = [dict(r) for r in db.execute('SELECT * FROM wish WHERE item_id=? AND archived_at IS NULL ORDER BY added_at,id', (item_id,))]
    row['catalogue_ids'] = _catalogue_ids(db, row)


# ---------- retail and rates ----------

def retail(db, item_id):
    """Retail price and availability (Brickset, #26) for the retail country, or None when the set has none of it."""
    return retail_lookup(db, [item_id]).get(item_id)


def exchange_rates(db):
    """`{currency: dict(per_eur, as_of, source)}` including EUR = 1 (the 4.0 `exchange_rate` table)."""
    return currency_rates(db)


# ---------- lots, places, jump ----------

def lot_detail(db, identifier, *, include_archived=False):
    r = db.execute('SELECT * FROM lot WHERE id=?', (identifier,)).fetchone()
    if not r or r['archived_at'] and not include_archived:
        raise ValueError('Lot is unavailable')
    rows = [dict(x, entity='stock') for x in db.execute(f'{_STOCK} WHERE s.lot_id=? AND s.archived_at IS NULL ORDER BY s.item_id,s.color_id,s.created_at,s.id', (identifier,))]
    return dict(r, entity='lot', rows=decorate(db, rows))


def purchase_places(db):
    rows = [dict(r) for r in db.execute('SELECT * FROM place WHERE archived_at IS NULL ORDER BY name,id')]
    totals = defaultdict(lambda: defaultdict(Decimal))
    counts = defaultdict(int)
    for r in db.execute('SELECT place_id,purchase_price,purchase_currency FROM copy WHERE archived_at IS NULL'):
        counts[r['place_id']] += 1
        if r['purchase_price'] is not None:
            totals[r['place_id']][r['purchase_currency'] or 'Currency not recorded'] += Decimal(r['purchase_price'])
    # #46: Orders and Last used are derived, never stored: orders whose store carries the place's name,
    # and the latest purchase date on a copy, a loose item or a lot from there, or that order date.
    orders, last = defaultdict(int), {}
    by_name = {}
    for r in rows:
        by_name.setdefault((r['name'] or '').strip().casefold(), []).append(r['id'])
    for o in db.execute('SELECT store,date_ordered FROM purchase_order WHERE store IS NOT NULL'):
        for identifier in by_name.get(o['store'].strip().casefold(), ()):
            orders[identifier] += 1
            if o['date_ordered']:
                last[identifier] = max(last.get(identifier, ''), o['date_ordered'][:10])
    for o in db.execute('''SELECT place_id,max(purchase_date) d FROM (
            SELECT place_id,purchase_date FROM copy WHERE archived_at IS NULL
            UNION ALL SELECT place_id,purchase_date FROM stock WHERE archived_at IS NULL
            UNION ALL SELECT place_id,purchase_date FROM lot WHERE archived_at IS NULL)
            WHERE place_id IS NOT NULL AND purchase_date IS NOT NULL GROUP BY 1'''):
        last[o[0]] = max(last.get(o[0], ''), str(o[1])[:10])
    return [dict(r, count=counts[r['id']], totals=dict(totals[r['id']]), orders=orders[r['id']], last_used=last.get(r['id']) or None) for r in rows]


def _like(word):
    return '%' + word.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'


def _matching_items(db, words):
    """The ids of the items a word names: by name, born number, a confirmed BrickLink number, a custom set's own number or the item id."""
    matching = set()
    db.create_function('bw_fold', 1, lambda text: str(text).casefold() if text is not None else None, deterministic=True)   # SQLite's LIKE folds ASCII only
    for word in words:
        pattern = _like(word)
        matching |= {r[0] for r in db.execute(f"""SELECT id FROM main.item WHERE bw_fold(name) LIKE ?1 ESCAPE '\\' OR born_key LIKE ?1 ESCAPE '\\' OR cast(id AS TEXT)=?2
            UNION SELECT item_id FROM main.item_link WHERE provider='bricklink' AND status IN ({items.CONFIRMED_SQL}) AND provider_key LIKE ?1 ESCAPE '\\'
            UNION SELECT item_id FROM main.custom_item WHERE bw_fold(number) LIKE ?1 ESCAPE '\\' AND archived_at IS NULL""",
            (pattern, word))}
    return matching


def _add_element(db, pair, element_id, candidates, wishes):
    """Add to a jump search what `element_id` names, the one part in one colour of `pair`: its live rows, its line in a set, its wishes, or the
    catalogue part itself (`entity` `catalogue`) when nothing of it is owned or wanted. Its rows get `element`."""
    item_id, color_id = pair
    if pair not in candidates:
        own = [r for r in _instances(db, None, False, None, item_ids={item_id}) if r.get('color_id') == color_id]
        if own:
            candidates[pair] = dict(own[0], instances=own)
        elif db.execute('''SELECT 1 FROM copy_part p JOIN copy c ON c.id=p.copy_id WHERE c.archived_at IS NULL AND p.retired_at IS NULL AND p.is_spare=0
                           AND p.item_id=? AND p.color_id=?''', pair).fetchone():
            candidates[pair] = dict(item_id=item_id, color_id=color_id, entity='stock', instances=[])
    known = {w['id'] for w in wishes}
    wishes += [dict(r, entity='wish', instances=[]) for r in db.execute('SELECT * FROM wish WHERE archived_at IS NULL AND item_id=? AND color_id=? ORDER BY added_at,id', pair)
               if r['id'] not in known]
    named = [w for w in wishes if (w['item_id'], w['color_id']) == pair]
    if pair in candidates:
        named.append(candidates[pair])
    elif not named:
        candidates[pair] = dict(item_id=item_id, color_id=color_id, entity='catalogue', instances=[])
        named.append(candidates[pair])
    for row in named:
        row['element'] = element_id


def search(db, query, limit=20):
    """Local jump projection: what you own or want that a word of the query names, by name or by either number.

    A word matches an item's name, its born (Rebrickable) number, any confirmed BrickLink number, the item id, or the id of a
    copy or stock line. A query that is an element id adds the part in that colour, owned or not (`_add_element`, #546). Sets first,
    then the exact number or element id, then the number."""
    # Kept simple on purpose: a new branch goes into _matching_items, _add_element or hit, not back into this body.
    query = query.strip()[:100]
    if not query:
        return dict(query=query, results=[], limit=limit, truncated=False)
    words = list(dict.fromkeys(query.casefold().split()))[:10]
    matching = _matching_items(db, words)

    def hit(row_id, item_id):
        return item_id in matching or any(w in str(row_id).casefold() for w in words)
    candidates = {}
    # Every live row of an item some matching row belongs to: the ids alone pick those items, then their rows are read whole.
    scope = {item for row_id, item in db.execute('SELECT id,item_id FROM copy WHERE archived_at IS NULL UNION ALL SELECT id,item_id FROM stock WHERE archived_at IS NULL')
             if hit(row_id, item)}
    for r in _instances(db, None, False, None, item_ids=scope) if scope else ():
        if hit(r['id'], r['item_id']):
            candidate = candidates.setdefault((r['item_id'], r.get('color_id')), dict(r, instances=[]))
            candidate['instances'].append(r)
    for raw in db.execute('''SELECT DISTINCT p.item_id,p.color_id FROM copy_part p JOIN copy c ON c.id=p.copy_id
            WHERE c.archived_at IS NULL AND p.retired_at IS NULL AND p.is_spare=0 AND p.item_id IN (SELECT value FROM json_each(?))
            UNION SELECT DISTINCT f.item_id,NULL FROM copy_figure f JOIN copy c ON c.id=f.copy_id
            WHERE c.archived_at IS NULL AND f.retired_at IS NULL AND f.item_id IN (SELECT value FROM json_each(?))''', (_in(matching), _in(matching))):
        candidates.setdefault((raw[0], raw[1]), dict(item_id=raw[0], color_id=raw[1], entity='stock', instances=[]))
    wishes = [dict(r, entity='wish', instances=[]) for r in db.execute('SELECT * FROM wish WHERE archived_at IS NULL AND item_id IN (SELECT value FROM json_each(?)) ORDER BY added_at,id', (_in(matching),))]
    pair = items.searched_element(db, query)
    if pair:
        _add_element(db, pair, query, candidates, wishes)
    rows = decorate(db, [*candidates.values(), *wishes])
    for row in rows:
        row['instances'] = [dict(i, flags=i.pop('_flags', [])) for i in row['instances']]
    numbers = set(words)
    rows.sort(key=lambda r: (r['kind'] != 'set', r.get('entity') == 'wish', 'element' not in r and (r['number'] or '').casefold() not in numbers and (r['also'] or '').casefold() not in numbers,
                             r['item_no'], str(r.get('id', ''))))
    return dict(query=query, results=rows[:limit], limit=limit, truncated=len(rows) > limit)


# ---------- writes (M.8d): one receipt event per request, undone by one registered undoer ----------
#
# A request that changes the collection writes ONE event `(collection, -, <field>)` (field `save`, `archive`, `restore`, `photo` or
# `caption`) whose `old_value` and `new_value` list the changed tables with the rows before and after (`receipt`). Undo
# (`_undo_collection`, registered below) refuses unless every row still equals its `new_value`, then puts the `old_value` rows back
# (a row the request created is archived) and writes `event_undo`. Row ids and columns are the 4.0 ones; a generated column is never
# part of a receipt.

LINK_TABLES = {'copy_flag': 'copy_id', 'stock_flag': 'stock_id', 'wish_flag': 'wish_id'}      # a flag link has no id: its owner column keys it
ENTITY_FLAGS = {'copy': 'copy_flag', 'stock': 'stock_flag', 'wish': 'wish_flag'}
RECEIPT_TABLES = {'copy', 'stock', 'wish', 'lot', 'wishlist', 'flag', 'storage', 'place', 'instruction_file', 'photo', 'copy_part', 'copy_figure',
                  'stock_part', 'copy_part_substitute', 'copy_lending', 'set_model', 'custom_item', 'custom_item_version', 'custom_item_line',
                  'instruction_folder_file', *LINK_TABLES}  # copy_part to copy_part_substitute are what Take and Give change (M.8e)
                                                               # instruction_folder_file: a file of the instruction folder, assigned or ignored (#1458)
                                                               # copy_part_substitute: the stand-ins of a part line (#1508)
                                                               # copy_lending: the parts a parted-out copy has lent (#1819)
                                                               # set_model: a set's own 3D models (#1554)
                                                               # custom_item, its versions and lines: a set no catalogue knows (#13)
INTEGER_IDS = {'instruction_file', 'copy_part', 'copy_figure', 'stock_part', 'copy_part_substitute', 'copy_lending', 'set_model',
               'custom_item', 'custom_item_version', 'custom_item_line',
               'instruction_folder_file'}                                     # not restorable: its rows are never archived (#1458)
RESTORABLE = {'copy', 'stock', 'wish', 'lot', 'wishlist', 'flag', 'storage', 'place', 'instruction_file', 'photo'}
FIELDS = {
    'copy': {'condition', 'storage_id', 'place_id', 'purchase_date', 'purchase_price', 'purchase_currency', 'note', 'completeness',
             'completeness_source', 'current_value', 'current_value_currency', 'rating', 'build_state', 'pinned'},     # pinned: clearing only (#1293)
    'stock': {'condition', 'storage_id', 'place_id', 'purchase_date', 'purchase_price', 'purchase_currency', 'note', 'lot_id'},
    'wish': {'quantity', 'color_id', 'condition', 'max_price', 'max_price_currency', 'max_price_boxed', 'max_price_boxed_currency', 'note',
             'wishlist_id', 'qty_filled_manual', 'priority'},
    'lot': {'name', 'note', 'storage_id', 'place_id', 'purchase_date', 'purchase_price', 'purchase_currency'},
}
CONDITIONS = {'copy': (None, 'new', 'used'), 'stock': (None, 'new', 'used', 'damaged'), 'wish': (None, 'new', 'used', 'any'), 'lot': (None,)}
PAIRS = (('purchase_price', 'purchase_currency'), ('current_value', 'current_value_currency'), ('max_price', 'max_price_currency'),
         ('max_price_boxed', 'max_price_boxed_currency'))
MAXIMA = {'max_price': 'max price', 'max_price_boxed': 'max price with box'}   # a wish's limits: their own words in a refusal
SYSTEM_PREFIX = 'system:'                                      # a flag entry for a system flag the collection may not have made yet
MAX_CAPTION = 200
STAMPED = ('copy', 'stock', 'wish', 'lot')                      # tables with `updated_at`


def columns(db, table):
    """The stored columns of a table (a generated column is derived, so it is neither kept in a receipt nor written back)."""
    if table not in RECEIPT_TABLES:
        raise ValueError('Unsupported record')
    return [r['name'] for r in db.execute(f'PRAGMA main.table_xinfo({table})') if r['hidden'] == 0]


def snapshot(db, table, ids):
    names = ','.join(columns(db, table))
    ids = [int(i) if table in INTEGER_IDS else str(i) for i in ids]
    return [dict(r) for r in db.execute(f'SELECT {names} FROM main.{table} WHERE id IN (SELECT value FROM json_each(?)) ORDER BY id', (json.dumps(ids),))]


def _edit_stock(db, old, ids, edits, stamp):
    # The single place for a stock edit's plan, snapshot and apply: save and new_lot call it, use it instead of writing a copy.
    # Returns the receipt changes: the stock rows first, then the open lendings that follow a merged row (#1822), when there are any.
    plan = stock.plan_edit(db, old, edits)
    before = [('stock', old + snapshot(db, 'stock', [t for _, t in plan if t is not None and t not in ids]))]
    lendings = stock.merged_lendings(db, plan)
    if lendings:
        before.append(('copy_lending', snapshot(db, 'copy_lending', lendings)))
    stock.apply_edit(db, old, edits, plan, stamp=stamp)
    return [(table, rows, snapshot(db, table, [r['id'] for r in rows])) for table, rows in before]


def links(db, table, owner):
    owner_column = LINK_TABLES[table]
    return [dict(r) for r in db.execute(f'SELECT * FROM main.{table} WHERE {owner_column}=? ORDER BY flag_id', (owner,))]


def receipt(db, changes, field, entity='collection'):
    """Write the one event of a request: `changes` is `[(table, rows before, rows after)]`. Returns the event id. `entity` is the event's
    kind: the workbench and the ledger write theirs under their own names and register the same undoer for them."""
    return audit_returning_id(db, entity, field, [dict(table=t, rows=old) for t, old, new in changes], [dict(table=t, rows=new) for t, old, new in changes])


def _need_live(db, table, value, what):
    if value is not None and not db.execute(f'SELECT 1 FROM main.{table} WHERE id=? AND archived_at IS NULL', (value,)).fetchone():
        raise ValueError('Choose an active ' + what)


_PRICE_TEXT = re.compile(r'[0-9]{1,12}(\.[0-9]{1,8})?')
_DATE_TEXT = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}([T ][0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]{1,6})?)?(Z|[+-][0-9]{2}:[0-9]{2})?)?')


def _price(value, what='price'):
    try:
        raw = str(value)
        if len(raw) > 40:      # 12 + 8 digits fit easily; a text of millions of digits is refused before it is parsed
            raise InvalidOperation
        number = Decimal(raw)
    except InvalidOperation:
        raise ValueError(f'Enter a {what} of zero or more') from None
    if not number.is_finite() or number < 0:
        raise ValueError(f'Enter a {what} of zero or more')
    if number == 0:
        number = number.copy_abs()                                   # -0 becomes 0; 0.00 keeps its text
        if number.as_tuple().exponent > 0:
            number = Decimal(0)                                       # 0E+12 is zero, not past the bound
    # The exponent first: writing out 1E+999999999 to measure it would take all the memory.
    text = format(number, 'f') if number.adjusted() <= 11 and number.as_tuple().exponent >= -8 else ''
    if not _PRICE_TEXT.fullmatch(text):
        raise ValueError(f'Enter a {what} with at most 12 digits before the decimal point and 8 after')
    return text


def _date(value):
    if _DATE_TEXT.fullmatch(value):
        text = value
    elif re.fullmatch(r'[0-9]{8}', value):
        text = f'{value[:4]}-{value[4:6]}-{value[6:]}'
    else:
        raise ValueError('Enter a valid purchase date')
    try:
        datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        raise ValueError('Enter a valid purchase date') from None
    return text


def _currency(value):
    value = str(value).strip().upper()
    if not re.fullmatch(r'[A-Z]{3,8}', value):
        raise ValueError('Enter a currency of 3 to 8 letters')
    return value


def _pairs(db, edits, old):
    """Money is decimal text with its currency, both or neither (design 2.4 invariant 12): clearing a price clears its currency, a price
    with no currency takes the one the rows share, else the display currency for a purchase price (Settings, #394) and the configured BrickLink one for an estimate, and a currency alone needs a price already there."""
    for price, currency in PAIRS:
        if price not in edits and currency not in edits:
            continue
        named = _currency(edits[currency]) if edits.get(currency) is not None else None
        if price in edits:
            if edits[price] is None:
                if named is not None and price in MAXIMA:
                    raise ValueError(f'Enter a {MAXIMA[price]} or clear the currency')
                edits[currency] = None                           # a cleared price takes its currency with it
            else:
                if any(r[price] != edits[price] for r in old):
                    edits[price] = _price(edits[price], MAXIMA.get(price, 'price'))
                shared = {r[currency] for r in old}
                edits[currency] = named or (shared.pop() if len(shared) == 1 and None not in shared else (display_currency(db) if currency == 'purchase_currency' else configured_currency(db)))
        elif named is None:
            raise ValueError('Enter a price or clear the currency')
        elif any(r[price] is None for r in old):
            raise ValueError('Enter a price before its currency')
        else:
            edits[currency] = named


def _validate_edits(db, table, ids, old, edits):
    """The refusals of an edit's values, in the order a save names them (the first one wins). Normalises `edits` in place: a filled count is an
    int, a price has its currency, a wish has its quantity and colour as numbers."""
    if 'condition' in edits and edits['condition'] not in CONDITIONS[table]:
        raise ValueError('Choose a condition')
    if edits.get('completeness') not in (None, 'sealed', 'complete', 'incomplete') or edits.get('completeness_source') not in (None, 'manual', 'derived'):
        raise ValueError('Choose completeness and its source')
    for key, ref, what in (('storage_id', 'storage', 'storage'), ('place_id', 'place', 'place'), ('lot_id', 'lot', 'lot')):
        _need_live(db, ref, edits.get(key), what)
    if edits.get('qty_filled_manual') is not None:
        try:
            filled = int(str(edits['qty_filled_manual']))
        except ValueError:
            raise ValueError('Enter how many you have as a whole number') from None
        if not 0 <= filled <= 99999:
            raise ValueError('Enter how many you have as a whole number')
        edits['qty_filled_manual'] = filled
    if 'pinned' in edits:
        # #1293: Edit set can take a pin off (a copy without part lines has no pin control on Planning); a pin is set on Planning only, so
        # any other answer leaves the pin as it is now (a sheet opened before the pin went elsewhere still saves its other fields).
        pinned = edits.pop('pinned')
        if pinned is not None and pinned not in (0, False, '0', 'false', 1, True, '1', 'true'):
            raise ValueError('Choose pinned or unpinned')
        if pinned in (0, False, '0', 'false') and any(r['pinned'] for r in old):
            edits['pinned'] = 0
    if edits.get('rating') is not None and (type(edits['rating']) is not int or not 1 <= edits['rating'] <= 5):
        raise ValueError('Choose a rating from 1 to 5')
    if edits.get('priority') is not None and (type(edits['priority']) is not int or not 1 <= edits['priority'] <= 999):
        raise ValueError('Choose a priority from 1 to 999')
    if 'build_state' in edits:                                             # #1819: the refusals of build_state.set_many, on the copy as this save leaves it
        state = edits['build_state']
        if state is not None and (not isinstance(state, str) or state not in build_state.SETTABLE):
            raise ValueError('Choose built, in progress or disassembled')
        if any(edits.get('completeness', r['completeness']) == 'sealed' for r in old):
            raise ValueError(build_state.SEALED)
    if edits.get('purchase_date') is not None and not isinstance(edits['purchase_date'], str):
        raise ValueError('Enter a valid purchase date')                    # #1281: a number, a list or false is no date either
    if 'purchase_date' in edits and edits['purchase_date'] and any(r['purchase_date'] != edits['purchase_date'] for r in old):
        edits['purchase_date'] = _date(edits['purchase_date'])
    _pairs(db, edits, old)
    if table == 'wish':
        _check_wish_edits(db, ids, old, edits)
    if table == 'lot' and 'name' in edits and (edits['name'] is None or len(str(edits['name']).strip()) > 200):
        raise ValueError('Name the lot')


def _apply_flags(db, table, ids, old, data, edits, create_system_flags):
    """Set the flags a save names (one row only) and say whether the save is the person's own check of a copy. Returns
    `(flag_change, hand_check)`: the receipt change of the link table or None, and whether "Checked on Rebrickable" comes off (#489: the
    person's own word on completeness or "Set is checked" takes it off a copy)."""
    flag_change = None
    hand_check = False
    if table == 'copy' and len(ids) == 1 and old[0]['checked_by']:
        hand_check = ('completeness' in edits and edits['completeness'] != old[0]['completeness']) or edits.get('completeness_source') == 'manual'
    if 'flags' in data:
        if table not in ENTITY_FLAGS or len(ids) != 1 or not isinstance(data['flags'], list):
            raise ValueError('Edit flags on one instance')
        wanted = _system_flags_made(db, data['flags']) if create_system_flags else data['flags']
        if not all(isinstance(flag, str) for flag in wanted):             # #1281: a flag is named by its id, a text
            raise ValueError('Unknown flag')
        before_checked = table == 'copy' and _has_checked_flag(db, str(ids[0]))
        flag_change = _set_flags(db, table, str(ids[0]), set(wanted))
        if table == 'copy' and old[0]['checked_by'] and _has_checked_flag(db, str(ids[0])) != before_checked:
            hand_check = True
    return flag_change, hand_check


def save(db, entity, ids, data, *, archive=False, create_system_flags=False):
    """Edit or archive collection rows (copies, loose stock, wishes, lots), with their flags, under one receipt. Returns the event id.

    `data` holds the column values to set (an empty string clears a column) and, for one row, `flags` (the flag ids the row should
    have among the live flags; links to archived flags are left alone). Stock that ends up with another live row's merge key merges into
    it (`stock.plan_edit`), and the receipt keeps both rows. With `create_system_flags` (the web sheet) a flag entry `system:<name>` stands for
    the system status flag of that name, made in the same transaction when the collection has none yet (a system flag cannot be archived, so Undo drops the link and leaves the flag)."""
    with transaction(db):
        return receipt(db, _save_changes(db, entity, ids, data, archive=archive, create_system_flags=create_system_flags), 'archive' if archive else 'save')


def _save_changes(db, entity, ids, data, *, archive=False, create_system_flags=False):
    """`save` without its receipt: checks and writes the change, returns the receipt's `[(table, before, after)]` (#58 joins them)."""
    # Kept simple on purpose: a new check of an edit's value goes into _validate_edits, a new flag rule into _apply_flags, not back into this body.
    table = entity if entity in FIELDS else None
    if not table or not isinstance(ids, list) or not ids or len(ids) > 2000 or len(set(ids)) != len(ids):
        raise ValueError('Choose copies or loose stock')
    if not isinstance(data, dict):
        raise ValueError('Choose fields to save')
    edits = {k: (v if v != '' else None) for k, v in data.items() if k in FIELDS[table]}
    if 'list_id' in data and table == 'wish':                      # the 3.3 name of the wish's list, still sent by older pages
        edits['wishlist_id'] = data['list_id'] or None
    if not edits and not archive and 'flags' not in data:
        raise ValueError('Choose a change to save')
    old = snapshot(db, table, ids)
    if len(old) != len(ids) or any(r['archived_at'] for r in old):
        raise ValueError('Instance is unavailable')
    _validate_edits(db, table, ids, old, edits)
    if not edits and not archive and 'flags' not in data:            # a pin left as it is was the only field (#1293)
        raise ValueError('Choose a change to save')
    if table == 'copy':
        _refuse_lent_donor(db, old, edits, archive)
    changes = []
    flag_change, hand_check = _apply_flags(db, table, ids, old, data, edits, create_system_flags)
    stamp = stamp_now()
    written = dict(edits)
    if archive:
        written['archived_at'] = stamp
    if table in STAMPED:
        written['updated_at'] = stamp
    if hand_check:
        written['checked_by'] = None
    if table == 'stock' and edits and not archive:
        changes = _edit_stock(db, old, ids, edits, stamp)
    elif written:
        if table == 'copy' and edits.get('completeness') is not None and len(ids) == 1 and 'completeness_source' not in edits:
            row = old[0]
            if row['completeness'] != edits['completeness'] or row['completeness_source'] != 'derived':
                written['completeness_source'] = 'manual'    # a value the user chose stays theirs; the same value of a derived copy stays derived
        _write_rows(db, table, ids, written)
    if table == 'copy':
        if archive:
            _release_pending(db, old)
        if any(k in data for k in ('completeness', 'completeness_source', 'flags')):
            if len(ids) != 1:
                raise ValueError('Edit completeness on one copy')
            state = derived_state(db, ids[0])
            if state is not None:
                db.execute('UPDATE main.copy SET completeness=? WHERE id=?', (state, ids[0]))
        if 'completeness' in edits:                                  # #1819: a sealed copy has no build state; the same receipt, so one Undo puts both back
            db.execute("""UPDATE main.copy SET build_state=NULL WHERE completeness='sealed' AND build_state IS NOT NULL
                          AND id IN (SELECT value FROM json_each(?))""", (json.dumps(ids),))
    if not changes:                                                  # a stock edit has listed its own rows
        changes.append((table, old, snapshot(db, table, ids)))
    if flag_change:
        changes.append(flag_change)
    return changes


def _lent_donor(db, old, edits, archive):
    """The first copy in `old` with open lent parts that this edit cannot touch (delete, seal, or another build state), or None (#1822).
    Only a parted-out copy lends its parts, so no other copy costs a query."""
    for row in old:
        if (row['build_state'] == 'parted_out'
                and (archive or edits.get('completeness') == 'sealed' or edits.get('build_state', 'parted_out') != 'parted_out')
                and lending.copy_has_open_lendings(db, row['id'])):
            return row
    return None


def _refuse_lent_donor(db, old, edits, archive):
    """Refuse to delete, seal or give another build state to a copy with lent parts (#1822). One such copy refuses the whole save, as an
    unavailable one does."""
    if _lent_donor(db, old, edits, archive) is not None:
        raise ValueError(build_state.LENT)


def _write_rows(db, table, ids, written):
    """Write a save's values to its rows. The store refuses some changes of a copy with lent parts (#1819): its words are the refusal."""
    try:
        db.execute(f'UPDATE main.{table} SET ' + ','.join(f'{k}=?' for k in written) + ' WHERE id IN (SELECT value FROM json_each(?))', (*written.values(), json.dumps(ids)))
    except sqlite3.IntegrityError as error:
        if str(error) != build_state.LENT:
            raise
        raise ValueError(build_state.LENT) from None


def _check_wish_edits(db, ids, old, edits):
    if edits.get('max_price_boxed') is not None and any(r['kind'] != 'set' for r in old):
        raise ValueError('Only set wishes have a max price with box')         # only a set has a quote with box (#131)
    if 'quantity' in edits:
        edits['quantity'] = add.quantity(edits['quantity'])
    if 'color_id' in edits:
        value = edits['color_id']
        if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
            raise ValueError('Choose a colour')                              # #1281: true or 4.7 names no colour
        try:
            colour = int(value) if value is not None else None
        except (TypeError, ValueError, OverflowError):                      # #1281: 'abc' or infinity is no colour, never Python's own message
            raise ValueError('Choose a colour') from None
        edits['color_id'] = colour
        for row in old:
            if row['kind'] == 'part':
                if colour is None:
                    raise ValueError('Choose a colour')
                try:
                    identity.project_color(db, colour)
                except Exception:
                    raise ValueError('Choose a colour') from None
            elif colour is not None:
                raise ValueError('Only part wishes have a colour')
    if 'wishlist_id' in edits:
        _need_live(db, 'wishlist', edits['wishlist_id'], 'wishlist')
        if edits['wishlist_id'] is None:
            raise ValueError('Choose a wishlist')
    if 'wishlist_id' in edits or 'color_id' in edits:
        keys = [(edits.get('wishlist_id', r['wishlist_id']), r['item_id'], edits.get('color_id', r['color_id'])) for r in old]
        if len(set(keys)) != len(keys):
            raise errors.Conflict('Selected wishes repeat an item and colour')
        for row in old:
            wish_collision(db, 'wish', dict(row, **{k: v for k, v in edits.items() if k in ('wishlist_id', 'color_id')}))


def _system_flags_made(db, wanted):
    """Swap each `system:<name>` entry of a flag list for the id of that system flag, making the flag (as `checker.checked_flag` does) when
    it does not exist (a system flag cannot be archived, so Undo of the save drops the link and leaves the flag, as after a first check)."""
    if not isinstance(wanted, list):
        raise ValueError('Edit flags on one instance')
    ids = []
    for entry in wanted:
        if isinstance(entry, str) and entry.startswith(SYSTEM_PREFIX):
            name = entry[len(SYSTEM_PREFIX):]
            if name not in SYSTEM_FLAGS:
                raise ValueError('Unknown flag')
            rows = system_flag_rows(db, name)
            if len(rows) > 1:                                 # the workbench ignores an ambiguous name too: another flag would not help
                raise ValueError(f'Two status flags are called {name} · keep one')
            if rows:
                entry = rows[0][0]
            else:
                flag = dict(id=uuid4().hex, name=name, kind='status', shown_on_grid=1, system=1, created_at=stamp_now())
                db.execute('INSERT INTO main.flag(id,name,kind,shown_on_grid,system,created_at) VALUES(:id,:name,:kind,:shown_on_grid,:system,:created_at)', flag)
                audit(db, 'flag:' + flag['id'], 'record', None, flag)
                entry = flag['id']
        ids.append(entry)
    return ids


def _has_checked_flag(db, copy_id):
    """Whether the copy has the status flag "Set is checked" itself, not `checked_by`: save() must see the flag change."""
    return db.execute(f'SELECT {store_copies.checked_flag_on("?")}', (copy_id,)).fetchone()[0] == 1


def _set_flags(db, table, owner, wanted):
    """Make the live flags on a row exactly `wanted`. Returns the receipt change for the link table, or None when nothing changed."""
    link = ENTITY_FLAGS[table]
    live = {r[0] for r in db.execute('SELECT id FROM main.flag WHERE archived_at IS NULL')}
    if not wanted <= live:
        raise ValueError('Unknown flag')
    before = links(db, link, owner)
    held = {r['flag_id'] for r in before}
    column = LINK_TABLES[link]
    for flag in sorted((held & live) - wanted):
        db.execute(f'DELETE FROM main.{link} WHERE {column}=? AND flag_id=?', (owner, flag))
    for flag in sorted(wanted - held):
        db.execute(f'INSERT INTO main.{link}({column}, flag_id) VALUES(?, ?)', (owner, flag))
    after = links(db, link, owner)
    return (link, before, after) if before != after else None


def _release_pending(db, old):
    """An archived copy no longer waits for a BrickLink list (the cancel is its own event, as the Add undo makes it)."""
    from ..store4 import pending
    via, actor = origin()
    for row in old:
        if row['inventory_pending']:
            pending.cancel_pending_in(db, row['id'], via=via, actor=actor)


def wish_collision(db, table, row):
    """Refuse, with a clear message, a wish write that would duplicate another live wish of the same list, item and colour."""
    if table != 'wish' or row.get('archived_at') is not None:
        return
    if db.execute('SELECT 1 FROM main.wish WHERE archived_at IS NULL AND id!=? AND wishlist_id=? AND item_id=? AND color_id IS ?',
                  (row['id'], row['wishlist_id'], row['item_id'], row['color_id'])).fetchone():
        raise errors.Conflict('Another live wish for this item and colour exists · archive or edit it first')


def merge_result(db, event_id=None, *, receipt=None):
    """The live stock rows a save merged other rows into, read from its committed receipt (empty when nothing merged)."""
    event = receipt if receipt is not None else db.execute('SELECT old_value,new_value FROM main.event WHERE id=?', (event_id,)).fetchone()
    before, after = json.loads(event['old_value']), json.loads(event['new_value'])
    if before[0]['table'] != 'stock':
        return []
    old = {r['id']: r for r in before[0]['rows']}
    rows = after[0]['rows']
    keys = {stock.merge_key(r) for r in rows if r['archived_at'] and not old[r['id']]['archived_at']}
    return [r for r in rows if not r['archived_at'] and stock.merge_key(r) in keys]


# ---------- undo ----------

UNDO_CHANGED = 'Item changed · undo the later save first'


def _link_owner(table, old, new):
    """The owner id (copy, stock or wish) of a flag-link change of a receipt, None when it holds no row on either side."""
    rows = new['rows'] or old['rows']
    return rows[0][LINK_TABLES[table]] if rows else None


BULK_WORDS = {'copy': 'copies', 'stock': 'lots of loose stock'}


def _current_and_expected(db, table, old, new):
    """`(current, expected)` rows for one receipt entry, with old receipts brought up to date (`as_current`)."""
    if table not in RECEIPT_TABLES:
        raise ValueError('Unsupported receipt')
    if table in LINK_TABLES:
        owner = _link_owner(table, old, new)
        current = links(db, table, owner) if owner is not None else []
    else:
        current = snapshot(db, table, [r['id'] for r in new['rows']])
    return current, [as_current(table, r, db) for r in new['rows']]


def _refuse_changed_rows(db, pairs):
    """Only for a bulk edit's receipt (`bulk_update` marks it with a `context` entry holding `bulk`): when more than one copy or stock row is
    in the receipt, refuse Undo with a count of the rows whose columns or flag links changed since (#58). Receipts of one row or changes only
    in other tables fall through to `UNDO_CHANGED`."""
    for table, words in BULK_WORDS.items():
        total_ids = {r['id'] for _, new in pairs if new['table'] == table for r in new['rows']}
        if len(total_ids) <= 1:
            continue
        changed = set()
        link_table = ENTITY_FLAGS[table]
        for old, new in pairs:
            if new['table'] == table:
                current, expected = _current_and_expected(db, table, old, new)
                now_by_id = {r['id']: r for r in current}
                for row in expected:
                    if now_by_id.get(row['id']) != row:
                        changed.add(row['id'])
            elif new['table'] == link_table:
                current, expected = _current_and_expected(db, link_table, old, new)
                if current != expected:
                    owner = _link_owner(link_table, old, new)
                    if owner in total_ids:
                        changed.add(owner)
        if changed:
            count = len(changed)
            verb = 'has' if count == 1 else 'have'
            raise ValueError(f'{count} of the {len(total_ids)} {words} {verb} changed since.')


def _refuse_if_changed(db, pairs):
    """Refuse an Undo when a row of the receipt is no longer what the request left, a wishlist it created holds wishes, or a lot it
    created holds live lines added afterwards (the stock rows of this receipt, which Undo puts back, do not count)."""
    own_stock = _in(r['id'] for old, new in pairs if new['table'] == 'stock' for r in new['rows'])
    for old, new in pairs:
        table = new['table']
        current, expected = _current_and_expected(db, table, old, new)
        if current != expected:                                             # a receipt from before an upgrade lacks its columns
            raise ValueError(UNDO_CHANGED)
        if table == 'wishlist' and not old['rows'] and db.execute('SELECT 1 FROM main.wish WHERE wishlist_id=? AND archived_at IS NULL', (new['rows'][0]['id'],)).fetchone():
            raise ValueError('Wishlist changed · undo its wishes first')
        if table == 'lot' and not old['rows'] and db.execute('SELECT 1 FROM main.stock WHERE lot_id=? AND archived_at IS NULL AND id NOT IN (SELECT value FROM json_each(?))', (new['rows'][0]['id'], own_stock)).fetchone():
            raise ValueError('Lot changed · undo its lines first')
        if table == 'custom_item' and _removes_again(old, new):                 # the Undo of a restore (#13): nothing else may hang on the set
            own_copy = next((r['id'] for _, side in pairs if side['table'] == 'copy' for r in side['rows']), None)
            if custom_items.in_use(db, new['rows'][0]['item_id'], own_copy):
                raise ValueError(UNDO_CHANGED)


def _removes_again(old, new):
    """Whether the Undo of this change archives a row that the request brought back."""
    return bool(old['rows'] and new['rows']) and old['rows'][0]['archived_at'] is not None and new['rows'][0]['archived_at'] is None


def _refuse_missing_wishlists(db, pairs):
    """Refuse an Undo that would put a live wish back on a wishlist that is archived and not restored by the same receipt."""
    restored_lists = {r['id'] for old, new in pairs if old['table'] == 'wishlist' for r in old['rows'] if r['archived_at'] is None}
    for old, new in pairs:
        if old['table'] == 'wish':
            for r in old['rows']:
                if r['archived_at'] is None and r['wishlist_id'] not in restored_lists and not db.execute(
                        'SELECT 1 FROM main.wishlist WHERE id=? AND archived_at IS NULL', (r['wishlist_id'],)).fetchone():
                    raise ValueError('Restore the destination wishlist before Undo')


def _refuse_removed_sets(db, pairs):
    """Refuse an Undo that would bring back a copy, wish, file or stock line of a custom set that was removed meanwhile (#13)."""
    for old, new in pairs:
        if new['table'] in LINK_TABLES:                                         # a flag link has no id and no archived state
            continue
        live = {r['id'] for r in new['rows'] if r.get('archived_at') is None}
        for r in old['rows']:
            if 'archived_at' in r and r['archived_at'] is None and r['id'] not in live and custom_items.taken_back(db, r.get('item_id')):
                raise ValueError(custom_items.REFUSED['removed'])


def _undo_collection(db, event, via, actor):
    """Put every row of a receipt back as it was. Refused whole when any row differs from what the request left (undo the later save
    first); a row the request created is archived, a flag link set is replaced."""
    # Kept simple on purpose: a new refusal goes into one of the _refuse_ functions, not back into this body.
    before, after = json.loads(event['old_value']), json.loads(event['new_value'])
    pairs = [(old, new) for old, new in zip(before, after) if new['table'] != 'context']          # `context` says what a history row shows; it is no table
    if any(entry['table'] == 'context' and any('bulk' in row for row in entry['rows']) for entry in after):
        _refuse_changed_rows(db, pairs)
    _refuse_if_changed(db, pairs)
    _refuse_missing_wishlists(db, pairs)
    _refuse_removed_sets(db, pairs)
    stamp = stamp_now()
    try:
        _put_back(db, pairs, stamp)
    except sqlite3.IntegrityError:                                      # a row that would now duplicate a live one (stock key, wish key)
        raise ValueError(UNDO_CHANGED) from None
    returned = _brought_back(db, _copies_back(pairs), stamp)
    closing = dict(undoes=event['id'], returned=[dict(table=t, old=old, new=new) for t, old, new in returned]) if returned else None
    return undoing.mark_undone(db, event, 'collection', closing, via=via, actor=actor)


def _copies_back(pairs):
    """`{copy id: archived_at}` of the copies the Undo of this receipt brings back: the request archived them."""
    found = {}
    for old, new in pairs:
        if new['table'] == 'copy':
            live = {r['id'] for r in old['rows'] if r['archived_at'] is None}
            found.update({r['id']: r['archived_at'] for r in new['rows'] if r['archived_at'] is not None and r['id'] in live})
    return found


def _mark_returned(db, archived, stamp):
    """Copies that come back (`{copy id: when it was archived}`) lack the lent parts that were returned while they were gone (#1823): mark
    those pieces missing and let a derived completeness follow. Returns the `copy_part` change for the receipt, empty when there is none;
    the caller reads the copy rows after this."""
    if not archived:
        return []
    raised = {r['id']: r for r in db.execute('''SELECT p.id,p.copy_id,min(p.quantity,p.missing+sum(l.quantity)) AS missing
        FROM json_each(?) j JOIN main.copy_part p ON p.copy_id=json_extract(j.value,'$[0]') AND p.retired_at IS NULL
        JOIN main.copy_lending l ON l.to_copy_part_id=p.id
        WHERE l.ended_as='returned' AND l.ended_at>=json_extract(j.value,'$[1]') GROUP BY p.id''', (json.dumps(sorted(archived.items())),))}
    if not raised:
        return []
    before = snapshot(db, 'copy_part', raised)
    db.executemany('UPDATE main.copy_part SET missing=? WHERE id=? AND retired_at IS NULL', [(r['missing'], i) for i, r in raised.items()])
    for copy_id in sorted({r['copy_id'] for r in raised.values()}):
        state = derived_state(db, copy_id)
        if state is not None:
            db.execute('UPDATE main.copy SET completeness=?,updated_at=? WHERE id=? AND completeness IS NOT ?', (state, stamp, copy_id, state))
    return [('copy_part', before, snapshot(db, 'copy_part', raised))]


def _brought_back(db, archived, stamp):
    """`_mark_returned`, then the pieces matched while the copies were gone (`fill_restored`). A row is in one receipt entry only."""
    from . import custom_version
    marked = _mark_returned(db, archived, stamp)
    filled = custom_version.fill_restored(db, sorted(archived), stamp)
    if not marked or not filled:
        return marked + filled
    rows = {r['id']: r for table, old, _ in filled if table == 'copy_part' for r in old}
    rows.update({r['id']: r for r in marked[0][1]})                     # the earliest row before wins
    others = [change for change in filled if change[0] != 'copy_part' or not change[1]]
    return [('copy_part', [rows[i] for i in sorted(rows)], snapshot(db, 'copy_part', rows)), *others]


def _put_back(db, pairs, stamp):
    for old, new in reversed(pairs):
        table = old['table']
        if table in LINK_TABLES:
            owner = _link_owner(table, old, new)
            if owner is not None:
                column = LINK_TABLES[table]
                db.execute(f'DELETE FROM main.{table} WHERE {column}=?', (owner,))
                db.executemany(f'INSERT INTO main.{table}({column}, flag_id) VALUES(?, ?)', [(r[column], r['flag_id']) for r in old['rows']])
        elif not old['rows']:                                           # created by the request: archived, never deleted
            names = columns(db, table)
            if table in ('copy_part_substitute', 'copy_lending'):       # neither a stand-in (ADR 0051) nor a lending (#1823) has an archived state: Undo of its creation deletes it
                db.executemany(f'DELETE FROM main.{table} WHERE id=?', [(r['id'],) for r in new['rows']])
                continue
            if table in ('copy_part', 'copy_figure'):                   # no archived state either: a line is retired, never deleted
                for r in new['rows']:
                    store_match.retire(db, table, r['id'], stamp)
                continue
            if 'archived_at' not in names:
                raise ValueError('Unsupported created record')
            created = new['rows']
            if table == 'instruction_file':       # a linked PDF's row is deleted (#1458): archived without its link it could be restored to a PDF that never opens
                linked = [r for r in created if r['path'].startswith(LINKED_PREFIX)]
                created = [r for r in created if not r['path'].startswith(LINKED_PREFIX)]
                db.executemany(f'DELETE FROM main.{table} WHERE id=?', [(r['id'],) for r in linked])
            sets = 'archived_at=?' + (', updated_at=?' if 'updated_at' in names else '')
            db.executemany(f'UPDATE main.{table} SET {sets} WHERE id=?', [((stamp, stamp, r['id']) if 'updated_at' in names else (stamp, r['id'])) for r in created])
        else:
            names = [c for c in columns(db, table) if c != 'id']
            for r in map(lambda row: as_current(table, row, db), old['rows']):
                if table == 'wish':
                    wish_collision(db, table, r)
                if table != 'copy_part_substitute' or db.execute(f'SELECT 1 FROM main.{table} WHERE id=?', (r['id'],)).fetchone():   # only a stand-in can have been deleted
                    db.execute(f'UPDATE main.{table} SET ' + ','.join(f'{c}=?' for c in names) + ' WHERE id=?', (*[r[c] for c in names], r['id']))
                else:
                    db.execute(f'INSERT INTO main.{table}(id, ' + ','.join(names) + ') VALUES(?, ' + ','.join('?' for _ in names) + ')', (r['id'], *[r[c] for c in names]))


for _field in ('save', 'archive', 'restore', 'photo', 'caption', 'remove_photo'):
    undoing.register('collection', _field, _undo_collection)


def undo(db, event_id):
    """Undo a collection receipt (or any event with a registered undoer) by its event id; a second Undo of the same event does nothing."""
    return undoing.undo_by_origin(db, event_id)


# ---------- photos, lots, restore, wishes ----------

def _photo_id():
    """A photo id is a hex text that is never all digits, so `/manage/images/<id>` can tell it from a picture's number."""
    while True:
        identifier = uuid4().hex
        if not identifier.isdigit():
            return identifier


def _store_photo(db, root, photo_id, image, item_id, color_id, copy_id, stock_id, caption):
    """The one place an own photo is written (`photo` here and `part_inventory.keep_photo`), reuse it: the JPEG under data/images/own
    and its row in `photo`. Needs a managed transaction: a rollback takes the file away again. Returns the photo id."""
    relative = 'data/images/own/' + photo_id + '.jpg'
    target = Path(root).resolve() / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        width, height = image.size
        image.convert('RGB').save(target, 'JPEG', quality=90)
        on_rollback(db, lambda: target.unlink(missing_ok=True))
        db.execute('''INSERT INTO main.photo(id,item_id,color_id,copy_id,stock_id,local_path,width,height,caption,taken_at,created_at)
                      VALUES(?,?,?,?,?,?,?,?,?,NULL,?)''', (photo_id, item_id, color_id, copy_id, stock_id, relative, width, height, caption, stamp_now()))
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return photo_id


def decoded_photo(content):
    """An uploaded photo, checked and decoded: the single place an own photo's bytes are opened (`photo` here, Part Spotter and Add's photo
    mode through `part_inventory.keep_photo`, #1280), reuse it. Refuses a file over 15 MB, one that is not a readable image and one over
    30 M pixels, each before it is decoded into memory."""
    from io import BytesIO
    from PIL import Image, ImageOps, UnidentifiedImageError
    if not content or len(content) > 15 * 1024 * 1024:
        raise ValueError('Choose a photo up to 15 MB')
    try:
        image = Image.open(BytesIO(content))
        image.verify()
        image = Image.open(BytesIO(content))
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise ValueError('Choose a readable photo') from None
    if image.width * image.height > 30_000_000:                          # the header gives the size: refuse before decoding into memory
        raise ValueError('Choose a smaller photo')
    try:
        image.load()
    except (OSError, ValueError, Image.DecompressionBombError):
        raise ValueError('Choose a readable photo') from None
    try:
        return ImageOps.exif_transpose(image)                            # a phone's upright photo is stored lying down with a note (#1442)
    except Exception:                                                    # a damaged note: the pixels are good, keep them as they are
        return image


def photo(db, root, entity, identifier, content, caption):
    """Keep an own photo of a copy or loose stock row: the file under data/images/own, the row in `photo`. Undo archives the row; the
    file stays (it is the user's)."""
    if entity not in ('copy', 'stock'):
        raise ValueError('Choose a copy or loose stock')
    image = decoded_photo(content)
    root = Path(root).resolve()
    photo_id = _photo_id()
    relative = 'data/images/own/' + photo_id + '.jpg'
    target = root / relative
    if not target.resolve().is_relative_to(root / 'data/images'):
        raise ValueError('Photo storage is unavailable')
    with transaction(db):
        row = snapshot(db, entity, [identifier])
        if not row or row[0]['archived_at']:
            raise ValueError('Instance is unavailable')
        owner = row[0]
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.resolve().is_relative_to(root / 'data/images'):
            raise ValueError('Photo storage is unavailable')
        _store_photo(db, root, photo_id, image, owner['item_id'], owner.get('color_id'), identifier if entity == 'copy' else None,
                     identifier if entity == 'stock' else None, caption or None)
        return receipt(db, [('photo', [], snapshot(db, 'photo', [photo_id]))], 'photo')


def caption(db, identifier, value):
    with transaction(db):
        old = snapshot(db, 'photo', [identifier])
        if not old or old[0]['archived_at']:
            raise ValueError('Own photo is unavailable')
        db.execute('UPDATE main.photo SET caption=? WHERE id=?', (str(value).strip() or None, identifier))
        return receipt(db, [('photo', old, snapshot(db, 'photo', [identifier]))], 'caption')


def remove_photo(db, identifier):
    """Take an own photo off its copy or stock row: the row is archived, the file stays (it is the user's). Undo puts the row back."""
    with transaction(db):
        old = snapshot(db, 'photo', [identifier])
        if not old or old[0]['archived_at']:
            raise ValueError('Own photo is unavailable')
        db.execute('UPDATE main.photo SET archived_at=? WHERE id=?', (stamp_now(), identifier))
        return receipt(db, [('photo', old, snapshot(db, 'photo', [identifier]))], 'remove_photo')


def check_photo_edits(db, entity, ids, captions, removals):
    """The photo changes the edit sheet sends with its Save, checked before anything is written: every photo must belong to the rows being
    saved, a caption at most 200 characters. A photo of those rows that is already removed is skipped, so a Save sent again after a lost
    answer still saves. Returns `(captions, removals)` of what is left to write; a removed photo's caption is dropped."""
    captions = {} if captions is None else captions
    removals = [] if removals is None else removals
    if not isinstance(captions, dict) or not isinstance(removals, list):
        raise ValueError('Choose photos to change')
    if not all(isinstance(r, str) for r in removals) or not all(isinstance(v, str) for v in captions.values()):
        raise ValueError('Choose photos to change')
    captions = {str(k): v.strip() for k, v in captions.items()}
    removals = list(dict.fromkeys(removals))
    wanted = set(captions) | set(removals)
    if not wanted:
        return {}, []
    if entity not in ('copy', 'stock') or not isinstance(ids, list):
        raise ValueError('Choose a copy or loose stock')
    held = {r[0]: r[1] is None for r in db.execute(f'SELECT id, archived_at FROM main.photo WHERE {entity}_id IN (SELECT value FROM json_each(?))', (json.dumps(ids),))}
    if not wanted <= set(held):
        raise ValueError('Own photo is unavailable')
    removals = [k for k in removals if held[k]]
    captions = {k: v for k, v in captions.items() if held[k] and k not in removals}
    if any(len(v) > MAX_CAPTION for v in captions.values()):
        raise ValueError(f'Keep a caption to {MAX_CAPTION} characters')
    return captions, removals


# ---------- bulk edit (#58): several fields on up to BULK_LIMIT copies or loose stock rows, one receipt, so one Undo ----------

BULK_LIMIT = 500                                                 # one edit, one transaction, one Undo stay small (Ulf, 22.11., #58)
BULK_COLUMNS = {
    'copy': ('storage_id', 'condition', 'place_id', 'completeness', 'build_state'),
    'stock': ('storage_id', 'condition', 'lot_id', 'place_id'),
}
BULK_FLAGS = {
    'copy': {'tags': 'tag', 'statuses': 'status'},               # a change of `tags` touches only tags, of `statuses` only statuses
    'stock': {'tags': 'tag'},
}
BULK_MODES = ('add', 'remove', 'replace')
COMPLETENESS = ('sealed', 'complete', 'incomplete')


def _bulk_flags(db, kind, change):
    """The checked `(mode, flag ids)` of a `tags` or `statuses` change: live flags of that kind (a status may be `system:<name>`, made when missing unless `mode` is `remove`)."""
    if not isinstance(change, dict) or change.get('mode') not in BULK_MODES or not isinstance(change.get('ids'), list) or len(change['ids']) > 100:
        raise ValueError(f'Choose add, remove or replace and the {kind}s')
    mode, raw_ids = change['mode'], change['ids']
    if mode != 'replace' and not raw_ids:
        raise ValueError(f'Choose the {kind}s to {mode}')
    if not all(isinstance(i, str) for i in raw_ids):
        raise ValueError(f'Unknown {kind}')
    live = {r[0] for r in db.execute('SELECT id FROM main.flag WHERE archived_at IS NULL AND kind=?', (kind,))}
    if kind == 'status':
        wanted = []
        for entry in raw_ids:
            if entry.startswith(SYSTEM_PREFIX):
                name = entry[len(SYSTEM_PREFIX):]
                if name not in SYSTEM_FLAGS:
                    raise ValueError('Unknown status')
                found = system_flag_rows(db, name)
                if len(found) > 1:
                    raise ValueError(f'Two status flags are called {name} · keep one')
                if found:
                    wanted.append(found[0][0])
                elif mode != 'remove':                           # remove must not make a system flag nobody holds
                    wanted.append(entry)
            else:
                wanted.append(entry)
        if not {w for w in wanted if not w.startswith(SYSTEM_PREFIX)} <= live:
            raise ValueError('Unknown status')
        if mode != 'remove':
            wanted = _system_flags_made(db, wanted)
        return mode, set(wanted)
    if not set(raw_ids) <= live:
        raise ValueError(f'Unknown {kind}')
    return mode, set(raw_ids)


def _held(db, table, ids):
    """`{row id: {live flag id: kind}}` of the rows."""
    link = ENTITY_FLAGS[table]
    column = LINK_TABLES[link]
    held = {i: {} for i in ids}
    sql = (f'SELECT l.{column}, f.id, f.kind FROM main.{link} l JOIN main.flag f ON f.id=l.flag_id AND f.archived_at IS NULL '
           f'WHERE l.{column} IN (SELECT value FROM json_each(?))')
    for owner, flag, kind in db.execute(sql, (json.dumps(ids),)):
        held[owner][flag] = kind
    return held


def _refuse_bulk_lent_donor(db, old, columns, archive):
    """Refuse to archive, seal or change the build state of a copy with lent parts, naming the set."""
    donor = _lent_donor(db, old, columns, archive)
    if donor is not None:
        name = (_names(db, [donor['item_id']]).get(donor['item_id']) or {}).get('name') or 'This copy'
        raise ValueError(f'{name} has lent parts: give them back first.')


def _joined(db, changes):
    """Join receipt entries from several `_save_changes` calls: one entry per ordinary table with each row's earliest `before` and final
    `after` (both sorted by id, `snapshot`'s order), keeping link entries separate (one owner each, as `_link_owner` needs). The entity's own
    table stays first (`merge_result` reads entry 0), then any other ordinary table (such as `copy_lending`), then the links."""
    ordinary, link_entries = {}, []
    for table, before, after in changes:
        if table in LINK_TABLES:
            link_entries.append((table, before, after))
            continue
        rows = ordinary.setdefault(table, {})
        for row in before:
            rows.setdefault(row['id'], row)                      # earliest `before` row wins
    joined = []
    for table, rows in ordinary.items():
        after = snapshot(db, table, sorted(rows))
        joined.append((table, [rows[r['id']] for r in after], after))
    return joined + link_entries


def _bulk_receipt(db, entity, changes, field):
    """Write a bulk edit's receipt, marked last with `context` so `_undo_collection` counts changed rows while `merge_result` still reads entry 0."""
    mark = dict(bulk=entity)
    return receipt(db, [*changes, ('context', [mark], [mark])], field)


def _bulk_merges(db, old, columns):
    """`(the stock rows whose columns change, {merged row id: the row that stays})` of a bulk edit, planned before anything is written."""
    moved = [r for r in old if any(r[k] != v for k, v in columns.items())]
    plan = stock.plan_edit(db, moved, columns) if moved else []
    return moved, dict(stock._final_targets([(row_id, target) for row_id, target in plan if target is not None]))


def bulk_update(db, entity, ids, changes):
    """Change the same fields on many copies (`entity` `copy`) or loose stock rows (`stock`) in one transaction under one receipt (#58).

    Each field is written through `_save_changes` so every single-row rule stays in one place: `completeness` becomes `manual`, `checked_by`
    and a derived copy follow the save, sealing clears `build_state`, and stock merging is planned over all moved rows together. Returns
    `{event_id, rows, changed, fields}`, where each field names how many rows it changes and how many `already` have it; `event_id` is None
    when no row changes. The preview of a bulk edit is this call rolled back (API `dry_run`)."""
    if entity not in BULK_COLUMNS:
        raise ValueError('Choose copies or loose stock')
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
        raise ValueError('Choose copies or loose stock')
    if len(ids) > BULK_LIMIT:
        raise ValueError(f'{BULK_LIMIT} is the most one edit changes · narrow the filter or select fewer')
    if not isinstance(changes, dict) or not changes:
        raise ValueError('Choose a change to save')
    unknown = set(changes) - set(BULK_COLUMNS[entity]) - set(BULK_FLAGS[entity]) - {'archive'}
    if unknown:
        raise ValueError('These fields are not edited in bulk: ' + ', '.join(sorted(unknown)))
    if 'archive' in changes and (changes['archive'] is not True or len(changes) > 1):
        raise ValueError('Archive on its own')
    with transaction(db):
        old = snapshot(db, entity, ids)
        if len(old) != len(ids) or any(r['archived_at'] for r in old):
            raise ValueError('Instance is unavailable')
        if changes.get('archive') is True:
            if entity == 'copy':
                _refuse_bulk_lent_donor(db, old, {}, True)
            event = _bulk_receipt(db, entity, _save_changes(db, entity, ids, {}, archive=True), 'archive')
            return dict(event_id=event, rows=len(ids), changed=len(ids), fields=[dict(field='archive', changes=len(ids), already=0)])
        columns = {k: (changes[k] if changes[k] != '' else None) for k in BULK_COLUMNS[entity] if k in changes}
        if 'completeness' in columns and columns['completeness'] not in COMPLETENESS:
            raise ValueError('Choose completeness')
        if columns:
            _validate_edits(db, entity, ids, old, columns)
        if entity == 'copy':
            _refuse_bulk_lent_donor(db, old, columns, False)
        plans = {name: _bulk_flags(db, BULK_FLAGS[entity][name], changes[name]) for name in BULK_FLAGS[entity] if name in changes}
        fields, touched = [], set()
        for key, value in columns.items():
            changed_ids = {r['id'] for r in old if r[key] != value}
            touched |= changed_ids
            fields.append(dict(field=key, changes=len(changed_ids), already=len(old) - len(changed_ids)))
        moved_rows, merged_into = _bulk_merges(db, old, columns) if entity == 'stock' else ([], {})
        held = _held(db, entity, sorted({*ids, *merged_into.values()}))         # read before writing, the rows that stay included
        flag_sets = {}
        for name, (mode, chosen) in plans.items():
            kind, changed_ids = BULK_FLAGS[entity][name], set()
            for owner in ids:
                if owner in merged_into:                         # it goes into another row: only the chosen tags reach the one that stays
                    if mode != 'remove' and not chosen <= set(held[merged_into[owner]]):
                        changed_ids.add(owner)
                    continue
                current = set(flag_sets.get(owner, held[owner]))
                of_kind = {f for f, k in held[owner].items() if k == kind}
                after = current | chosen if mode == 'add' else current - chosen if mode == 'remove' else (current - of_kind) | chosen
                if after != current:
                    changed_ids.add(owner)
                    flag_sets[owner] = after
            touched |= changed_ids
            fields.append(dict(field=name, changes=len(changed_ids), already=len(old) - len(changed_ids)))
        if not touched:
            return dict(event_id=None, rows=len(ids), changed=0, fields=fields)
        by_id = {r['id']: r for r in old}
        receipt_changes = []
        if entity == 'copy':
            for copy_id in (i for i in ids if i in touched):
                row = by_id[copy_id]
                data = {k: v for k, v in columns.items() if row[k] != v}
                if copy_id in flag_sets:
                    data['flags'] = sorted(flag_sets[copy_id])
                receipt_changes.extend(_save_changes(db, 'copy', [copy_id], data))
        else:
            if moved_rows:
                receipt_changes.extend(_save_changes(db, 'stock', [r['id'] for r in moved_rows], columns))
            extra_for = defaultdict(set)
            for owner in ids:
                if owner in merged_into:
                    stay = merged_into[owner]
                    for mode, chosen in plans.values():
                        if mode in ('add', 'replace') and chosen:
                            extra_for[stay] |= chosen            # chosen tags carry onto the row that stays, even when the merged row already had them
            for owner in sorted(held):
                if owner in merged_into:
                    continue
                before_set = set(held[owner])
                wanted = set(flag_sets.get(owner, before_set)) | extra_for.get(owner, set())
                if wanted != before_set:
                    receipt_changes.extend(_save_changes(db, 'stock', [owner], {'flags': sorted(wanted)}))
        event = _bulk_receipt(db, entity, _joined(db, receipt_changes), 'save')
        return dict(event_id=event, rows=len(ids), changed=len(touched), fields=fields)


def save_with_photos(db, entity, ids, values, captions=None, removals=None, *, create_system_flags=False):
    """The edit sheet's one Save, all or nothing: the details, then the caption edits and removals, in one transaction (the inner ones are
    savepoints). Returns `(event id of the details, [event ids of the photo changes])`."""
    with transaction(db):
        edits = check_photo_edits(db, entity, ids, captions, removals)
        event = save(db, entity, ids, values, create_system_flags=create_system_flags)
        return event, apply_photo_edits(db, *edits)


def apply_photo_edits(db, captions, removals):
    """Write what `check_photo_edits` accepted: a caption event for each photo whose caption really changed, then a removal event for each
    removed one. Returns the event ids in the order they were made (Undo takes them back in reverse)."""
    made = []
    for identifier, value in captions.items():
        if (snapshot(db, 'photo', [identifier])[0]['caption'] or '') != value:
            made.append(caption(db, identifier, value))
    made.extend(remove_photo(db, identifier) for identifier in removals)
    return made


def lot_name(value):
    """A lot's name, stripped: 1 to 200 characters."""
    name = '' if value is None else str(value).strip()
    if not name or len(name) > 200:
        raise ValueError('Name the lot')
    return name


def purchase_details(db, *, price=None, currency=None, date=None, place_id=None, storage_id=None):
    """The purchase columns of a new row, checked as an edit checks them (blank is None). A price needs its currency here."""
    given = dict(storage_id=storage_id, place_id=place_id, purchase_date=date, purchase_price=price, purchase_currency=currency)
    edits = {k: (None if isinstance(v, str) and not v.strip() else v) for k, v in given.items()}
    if edits['purchase_price'] is not None and edits['purchase_currency'] is None:
        raise ValueError('Choose a currency for the price')
    _validate_edits(db, 'lot', [], [dict.fromkeys(edits)], edits)
    return edits


def insert_lot(db, *, name, note=None, price=None, currency=None, date=None, place_id=None, storage_id=None):
    """Insert one lot inside the caller's transaction and write no event. Returns `(lot id, receipt change)`."""
    if not db.in_transaction:
        raise ValueError('A lot must be added in a transaction')
    name = lot_name(name)
    details = purchase_details(db, price=price, currency=currency, date=date, place_id=place_id, storage_id=storage_id)
    identifier, stamp = uuid4().hex, stamp_now()
    row = dict(id=identifier, name=name, note=note or None, **details, created_at=stamp, updated_at=stamp)
    db.execute(f'INSERT INTO main.lot({",".join(row)}) VALUES({",".join("?" * len(row))})', tuple(row.values()))
    return identifier, ('lot', [], snapshot(db, 'lot', [identifier]))


def new_lot(db, ids, data, *, allow_empty=False):
    """Assign existing loose stock to a new lot (or, with `allow_empty`, make an empty lot), without changing its quantities; rows that then share a merge key merge."""
    if not isinstance(ids, list) or (not ids and not allow_empty) or len(ids) > 2000 or len(set(ids)) != len(ids):
        raise ValueError('Select loose stock for this lot')
    name = lot_name(str(data.get('name', '')))
    storage = data.get('storage_id') or None
    with transaction(db):
        old = snapshot(db, 'stock', ids) if ids else []
        if len(old) != len(ids) or any(r['archived_at'] for r in old):
            raise ValueError('Stock is unavailable')
        _need_live(db, 'storage', storage, 'storage')
        identifier, change = insert_lot(db, name=name, note=data.get('note'), storage_id=storage)
        changes = [change]
        if ids:
            edits = {'lot_id': identifier}
            changes += _edit_stock(db, old, ids, edits, stamp_now())
        return receipt(db, changes, 'save')


BUILD_UNDONE = 'The parts of this copy went back when Build it was undone · build it again'


def _build_undone(db, copy_id):
    """Whether this copy was made by Build it and that was undone: its parts are back in loose stock and with their donors, so the copy must not
    come back with them (#1826)."""
    return db.execute(f'''SELECT 1 FROM main.event e WHERE e.entity_kind='copy' AND e.field=? AND e.entity_id=? AND {undoing.undone_sql('e')} LIMIT 1''',
                      (found_copy.FIELD, str(copy_id))).fetchone() is not None


def restore(db, table, identifier):
    """Restore an archived collection or location row under a receipt. A wish or stock row that would now duplicate a live one is refused.
    A copy comes back without the lent parts that were returned while it was gone (`_mark_returned`); one whose Build it was undone does not come back.
    A custom set's copy gets the pieces matched while it was gone (`custom_version.fill_restored`)."""
    if table not in RESTORABLE:
        raise ValueError('Unsupported record')
    with transaction(db):
        before = snapshot(db, table, [identifier])
        if not before:
            raise ValueError('Record is unavailable')
        row = before[0]
        if row['archived_at'] is None:
            raise ValueError('Record is already active')
        if table == 'copy' and lending.any_dissolved(db, [row['id']]):          # its parts are in loose stock: only the Undo takes them back
            raise errors.Conflict(lending.DISSOLVED)
        if table == 'copy' and _build_undone(db, row['id']):
            raise errors.Conflict(BUILD_UNDONE)
        if table != 'copy' and custom_items.taken_back(db, row.get('item_id')):
            raise errors.Conflict(custom_items.REFUSED['removed'])
        if table == 'wish':
            _need_live(db, 'wishlist', row['wishlist_id'], 'wishlist')
            wish_collision(db, table, dict(row, archived_at=None))
        if table == 'stock' and row['kind'] != 'minifigure' and stock_key_taken(db, row):
            raise errors.Conflict('Another live stock line has the same item, colour, condition, lot and storage · edit that line instead')
        names, stamp = columns(db, table), stamp_now()
        revived = []
        if table == 'copy' and custom_items.taken_back(db, row['item_id']):          # #13: the removed custom set comes back with its copy
            custom_id = store_custom.row(db, row['item_id'])['id']
            custom_before = snapshot(db, 'custom_item', [custom_id])
            try:
                store_custom.revive(db, row['item_id'], stamp)
            except Store4Error as error:
                raise errors.Conflict(str(error)) from None
            revived = [('custom_item', custom_before, snapshot(db, 'custom_item', [custom_id]))]
        db.execute(f'UPDATE main.{table} SET archived_at=NULL' + (', updated_at=?' if 'updated_at' in names else '') + ' WHERE id=?',
                   ((stamp, identifier) if 'updated_at' in names else (identifier,)))
        returned = _brought_back(db, {row['id']: row['archived_at']}, stamp) if table == 'copy' else []
        return receipt(db, [(table, before, snapshot(db, table, [identifier])), *returned, *revived], 'restore')


def stock_key_taken(db, row):
    return stock.live_row_with_key(db, row, exclude_id=row['id']) is not None


def want(db, item_id, colour=None):
    """Put an existing item (an unidentified figure, say) on the default wishlist under a receipt. A part needs its colour."""
    with transaction(db):
        item = db.execute('SELECT id,kind FROM main.item WHERE id=? AND merged_into IS NULL', (item_id,)).fetchone()
        if item is None:
            raise ValueError('Item is unavailable')
        if custom_items.taken_back(db, item['id']):
            raise ValueError(custom_items.REFUSED['removed'])
        if item['kind'] == 'part' and colour is None:
            raise ValueError('Choose a colour')
        if item['kind'] != 'part':
            colour = None
        row = dict(wishlist_id='default', item_id=item['id'], color_id=colour)
        if db.execute('SELECT 1 FROM main.wish WHERE archived_at IS NULL AND wishlist_id=? AND item_id=? AND color_id IS ?', tuple(row.values())).fetchone():
            raise errors.Conflict('Already on the wishlist')
        stamp = stamp_now()
        identifier = uuid4().hex
        db.execute('''INSERT INTO main.wish(id,wishlist_id,kind,item_id,color_id,quantity,condition,added_at,updated_at,added_via) VALUES(?,?,?,?,?,1,'any',?,?,?)''',
                   (identifier, 'default', item['kind'], item['id'], colour, stamp, stamp, origins.current()))
        if item['kind'] == 'set':
            add.queue_models(db, [], *origin(), wish_item_ids=[item['id']])
        return receipt(db, [('wish', [], snapshot(db, 'wish', [identifier]))], 'save')


def matching_headline(matches):
    """Count destination copies once, excluding loose-figure destinations."""
    fits = {r['copy_id'] for r in matches if r['target'] in ('part', 'figure')}
    completes = {r['copy_id'] for r in matches if r['target'] in ('part', 'figure') and r['completes']}
    if not fits:
        return 'Nothing to complete'
    if not completes:
        return f"Fits {len(fits)} {'set' if len(fits)==1 else 'sets'}, completes none"
    headline = f"Completes {len(completes)} {'set' if len(completes)==1 else 'sets'}"
    return headline + (f", fits {len(fits-completes)} more" if fits-completes else '')


def matching_note(note):
    """Keep scanner provenance in the row title, leaving user notes visible."""
    return re.sub(r'Parts inventory scanner event [a-f0-9-]{36}\.?(?:\s*·\s*|\s*$)', '', note or '').strip()


def defects(missing=0, damaged=0):
    """One unsigned defect label for server-rendered and materialized rows."""
    return ' · '.join(f'{count} {label}' for count, label in
                      ((missing, 'missing'), (damaged, 'damaged')) if count)


def _row_sources(row, added):
    """The Added via filter values of a stock or wish row and each row chip's words (#551, frames 78 and 79). A row with nothing owned has none."""
    found = sorted({v or 'before' for v in added}, key=_source_order)
    row['via'] = found
    # Frames 78 and 79 draw a list row's chip with the lead also for a row added by hand (design, 2026-11-26); the copy page (frame 44) is unchanged.
    row['source_chips'] = [_row_chip(v) for v in found]


def _row_chip(value):
    return 'Added via ' + origins.label(value) if value == origins.HAND else origins.chip(None if value == 'before' else value)


def source_words():
    """A list row's chip words per Added via value: the collection lists send them once for the page, not on every record."""
    return {value: _row_chip(value) for value in (*origins.ORIGINS, 'before')}


def _source_order(value):
    order = [*origins.ORIGINS, 'before']
    return order.index(value) if value in order else len(order)


def source_chips(rows):
    """The chip rows above a list (#551, frames 45, 78, 79): `(value, label, rows)` for Added via and, on Sets only, for Last synced from. A lone chip that every listed row matches would filter nothing: its row is empty (Ulf, 2026-11-26). A row with no origin (nothing
    owned loose) is not listed."""
    via, lists = {}, {}
    for row in rows:
        for value in row.get('via') or []:
            via[value] = via.get(value, 0) + 1
        for value in row.get('list') or []:
            entry = lists.setdefault(value, [row['list_labels'][value], 0])
            entry[1] += 1
            if ' · ' not in entry[0] and ' · ' in row['list_labels'][value]:     # a row recorded without the list's name: the name another row has wins
                entry[0] = row['list_labels'][value]
    order = [o for o in origins.ORIGINS] + ['before']
    added = [(v, 'Before this release' if v == 'before' else origins.label(v), via[v]) for v in order if v in via]
    synced = [(v, label, n) for v, (label, n) in sorted(lists.items(), key=lambda kv: kv[1][0].casefold())]
    listed = sum(1 for row in rows if row.get('via'))
    return tuple([] if len(chips) == 1 and chips[0][2] == listed else chips for chips in (added, synced))
