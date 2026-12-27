"""Catalogue, colours and the item list (M.11b, issue #113): `/catalogue/*`, `/colors*`, `GET /items`.

The catalogue is the attached `catalogue.db` (Rebrickable's dump plus the BrickLink item lists, design 3.1), not v1's BrickLink file. A
catalogue entry is read as the catalogue holds it; an item the collection projected is read from the collection (`store4.lookup`).
`/catalogue/items` pages in SQL (the catalogue is 100,000 rows), the other lists filter and sort in Python like every v2 list."""
import json
import re

from ..core import errors, items as items_core
from ..core.secrets import secret_values
from ..core.sources.base import redact
from ..core.listing import number_key
from ..store4 import ldraw, lookup
from ..store4.connect import has_catalogue
from . import route
from .items import known_kind
from .read import arguments, bodies, decode_cursor, encode_cursor, integer_id, limit_of, page, reading, record, respond

CAP = 5000                                                    # hits ordered for a text search; the exact count is not promised beyond it


# ---------- colours ----------

@route('/colors')
@reading
def get_colors(db):
    args = arguments()
    rows = [record(c['id'], str(c['id']), name=c['name'], colour=c['name'], _body=c) for c in lookup.colors(db)]
    # A colour is found by its name or by any of its ids (a Brick Work, BrickLink or Rebrickable number).
    for row in rows:
        c = row['_body']
        row['category'] = ' '.join(str(c[k]) for k in ('id', 'bricklink_id', 'rebrickable_id') if c[k] is not None)
    return page(rows, args)


@route('/colors/<color_id>')
@reading
def get_colors_by_color_id(db, color_id):
    arguments()
    body = lookup.color_body(db, integer_id(color_id, 'colour'))
    if body is None:
        raise errors.NotFound('No such colour')
    return respond(body)


# ---------- the catalogue file ----------

def _require(db):
    if not has_catalogue(db):
        raise errors.CatalogueNotLoaded('There is no catalogue.db beside the collection (python -m brickwork.store4 catalogue download)')


def _count(db, kind=None):
    where, args = ('kind=? AND ', (kind,)) if kind else ('', ())
    return db.execute(f'SELECT count(*) FROM catalogue.item WHERE {where}retired_at IS NULL', args).fetchone()[0]


@route('/catalogue/status')
@reading
def get_catalogue_status(db):
    arguments()
    loaded = has_catalogue(db)
    status = {'loaded': loaded}
    if not loaded:
        return respond(status)
    activated = {r['id']: r for r in db.execute('SELECT id, activated_at, reconciled_at, counts_json FROM main.catalogue_build')}
    builds = []
    for r in db.execute('SELECT id, kind, started_at, finished_at, mapping_version, counts_json FROM catalogue.build ORDER BY id'):
        counts = json.loads(r['counts_json'] or '{}')
        builds.append({'id': r['id'], 'built_at': r['finished_at'] or r['started_at'], 'dump_date': counts.get('dump_date'),
                       'mapping_version': r['mapping_version'], 'local_mapping_manifest': counts.get('local_mappings'),
                       'bricklink_list': counts.get('bricklink_list'), 'activated': r['id'] in activated})
    coverage = {s: 0 for s in ('matched', 'inferred', 'manual', 'to_check')}
    coverage.update({r[0]: r[1] for r in db.execute('SELECT status, count(*) FROM main.item_link GROUP BY status')})
    last = db.execute('SELECT reconciled_at, counts_json FROM main.catalogue_build WHERE reconciled_at IS NOT NULL ORDER BY id DESC LIMIT 1').fetchone()
    reconcile = None
    if last:
        reconcile = {'at': last['reconciled_at'], 'summary': json.loads(last['counts_json'] or '{}').get('reconcile')}
    status.update(items=_count(db), builds=builds, coverage=coverage, last_reconcile=reconcile, ldraw=ldraw.summary(db))
    return respond(status)


@route('/catalogue/ldraw')
@reading
def get_catalogue_ldraw(db):
    """The part and the colour an LDraw id and colour code stand for (#1098): `ldraw.Resolver` and nothing else; nothing is written."""
    args = arguments()
    part, colour = (args.get(k, '').strip() for k in ('part', 'color'))
    if not part and not colour:
        raise errors.ValidationFailed('Give part, color or both')
    if len(part) > 200:
        raise errors.ValidationFailed('part is an LDraw part id or file name, at most 200 characters')
    if colour and not (colour.isascii() and colour.isdigit()):
        raise errors.ValidationFailed('color is an LDraw colour code, a whole number')
    _require(db)
    resolver = ldraw.Resolver(db)
    if not resolver.available():
        return respond({'available': False, 'part': None, 'colour': None})
    found_part = resolver.part(part) if part else None
    found_colour = resolver.colour(int(colour)) if colour else None
    wanted = set(found_part.item_ids) | {a[1] for a in found_part.alternates} if found_part else set()
    items = lookup.item_bodies(db, wanted) if wanted else {}
    body_part = body_colour = None
    if found_part:
        body_part = {'ldraw_id': found_part.ldraw_id, 'used_id': found_part.used_id, 'rule': found_part.rule, 'status': found_part.status,
                     'reason': found_part.reason, 'printed': found_part.printed, 'item': items.get(found_part.item_id),
                     'candidates': [items[i] for i in found_part.item_ids if i in items] if found_part.item_id is None else [],
                     'alternates': [{'rel': rel, 'item': items[i]} for rel, i in found_part.alternates if i in items]}
    if found_colour:
        colours = lookup.color_bodies(db, set(found_colour.color_ids)) if found_colour.color_ids else {}
        body_colour = {'ldraw_code': int(colour), 'status': found_colour.status, 'rule': found_colour.color_rule, 'reason': found_colour.reason,
                       'color': colours.get(found_colour.color_id)}
    return respond({'available': True, 'part': body_part, 'colour': body_colour})


def owned_counts(db, ids):
    """`{item id: pieces owned}` (live set copies, and loose stock quantities) and the ids on a live wish, in two queries."""
    packed = json.dumps(sorted(ids))
    owned = {r[0]: r[1] for r in db.execute('''SELECT item_id, sum(n) FROM (
        SELECT item_id, count(*) AS n FROM main.copy WHERE archived_at IS NULL AND item_id IN (SELECT value FROM json_each(?)) GROUP BY item_id
        UNION ALL SELECT item_id, coalesce(sum(quantity), 0) FROM main.stock WHERE archived_at IS NULL AND item_id IN (SELECT value FROM json_each(?)) GROUP BY item_id)
        GROUP BY item_id''', (packed, packed))}
    wished = {r[0] for r in db.execute('SELECT DISTINCT item_id FROM main.wish WHERE archived_at IS NULL AND item_id IN (SELECT value FROM json_each(?))', (packed,))}
    return owned, wished


def catalogue_rows(db, ids, element=None):
    """`CatalogueItem` bodies for catalogue item ids, in the order given (an id the catalogue does not hold live is left out).
    `element` is `(item id, element id, colour id)`: that item's row says which element was typed."""
    packed = json.dumps(sorted(set(ids)))
    found = {r['id']: r for r in db.execute('''SELECT i.id, i.name, i.year, c.name AS category, t.name AS theme FROM catalogue.item i
        LEFT JOIN catalogue.part_category c ON c.id=i.category_id LEFT JOIN catalogue.theme t ON t.id=i.theme_id
        WHERE i.retired_at IS NULL AND i.id IN (SELECT value FROM json_each(?))''', (packed,))}
    owned, wished = owned_counts(db, found)
    book = bodies(db, items=found)
    kept = [i for i in ids if i in found]
    rows = [{'item': book.item(i), 'name': found[i]['name'], 'year': found[i]['year'], 'owned': owned.get(i, 0),
             'wished': i in wished, 'category': found[i]['category'], 'theme': found[i]['theme']} for i in kept]
    if element:
        item_id, typed, color_id = element
        for i, row in zip(kept, rows):
            if i == item_id:
                row['element'] = {'id': typed, 'color': book.color(color_id), 'element_ids': items_core.element_ids(db, item_id, color_id)}
    return rows


def _escape(text):
    return text.strip().lower().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


def _text_hits(db, kind, query):
    """Catalogue ids a text means: the number (born key, search index over every linked number, confirmed BrickLink links), then words
    by prefix in names (`catalogue.item_fts`) and anywhere in a name. Capped; order is the caller's."""
    found = [hit['item_id'] for hit in items_core.find(db, kind, query, limit=CAP)]
    tokens = re.findall(r'[^\W_]+', query.lower())
    if tokens:
        match = ' '.join(f'"{t}"*' for t in tokens)
        sql, args = 'SELECT item_id FROM catalogue.item_fts WHERE item_fts MATCH ?', [match]
        if kind:
            sql, args = sql + ' AND kind=?', args + [kind]
        found += [r[0] for r in db.execute(sql + ' ORDER BY rank LIMIT ?', (*args, CAP))]
        clause = ' AND '.join("lower(name) LIKE ? ESCAPE '\\'" for _ in tokens)
        found += [r[0] for r in db.execute(f"SELECT id FROM catalogue.item WHERE retired_at IS NULL{' AND kind=?' if kind else ''} AND {clause} LIMIT ?",
                                           ([kind] if kind else []) + ['%' + _escape(t) + '%' for t in tokens] + [CAP])]
    return list(dict.fromkeys(found))


def _after(args, signature):
    after = decode_cursor(args['cursor'], signature)
    if not isinstance(after, list) or len(after) != 2:
        raise errors.BadRequest('Invalid cursor')
    return after


def _text_page(db, kind, query, sort, direction, args, limit, signature):
    ids = _text_hits(db, kind, query)
    keys = {r['id']: r for r in db.execute('SELECT id, born_key, name_key FROM catalogue.item WHERE retired_at IS NULL AND id IN (SELECT value FROM json_each(?))',
                                           (json.dumps(sorted(ids)),))}
    ids = [i for i in ids if i in keys]
    pick = (lambda i: number_key(keys[i]['born_key'])) if sort == 'number' else (lambda i: keys[i]['name_key'])
    ordered = sorted(ids, key=lambda i: (pick(i), i), reverse=direction == 'desc')
    element = items_core.searched_element(db, query) if kind in (None, 'part') else None
    if element:                                                 # the part an element id names goes first, once, whatever the sort
        element = (element[0], query.strip(), element[1])
        ordered = [element[0]] + [i for i in ordered if i != element[0]]
    start = 0
    if args.get('cursor'):
        anchor = _after(args, signature)[1]
        start = next((n + 1 for n, i in enumerate(ordered) if i == anchor), None)
        if start is None:
            raise errors.BadRequest('Invalid cursor')
    chosen, total = ordered[start:start + limit], len(ordered)
    more = start + limit < total
    return chosen, total, [None, chosen[-1]] if more else None, element


def _key_page(db, kind, sort, direction, args, limit, signature):
    column = 'born_key' if sort == 'number' else 'name_key'
    compare, order = ('>', 'ASC') if direction == 'asc' else ('<', 'DESC')
    where, params = 'retired_at IS NULL', []
    if kind:
        where, params = where + ' AND kind=?', [kind]
    total = db.execute(f'SELECT count(*) FROM catalogue.item WHERE {where}', params).fetchone()[0]
    if args.get('cursor'):
        key, anchor = _after(args, signature)
        where += f' AND ({column}, id) {compare} (?, ?)'
        params += [key, anchor]
    rows = db.execute(f'SELECT id, {column} AS k FROM catalogue.item WHERE {where} ORDER BY {column} {order}, id {order} LIMIT ?', (*params, limit + 1)).fetchall()
    chosen = [r['id'] for r in rows[:limit]]
    return chosen, total, [rows[limit - 1]['k'], rows[limit - 1]['id']] if len(rows) > limit else None


@route('/catalogue/items')
@reading
def get_catalogue_items(db):
    # New branches go into _text_page and _key_page, not back into this body.
    args = arguments()
    _require(db)
    kind, query = args.get('kind') or None, (args.get('q') or '').strip()
    sort, direction = args.get('sort', 'number'), args.get('direction', 'asc')
    known_kind(kind)
    if sort not in ('number', 'name') or direction not in ('asc', 'desc'):
        raise errors.UnknownFilter('The catalogue sorts by number or name')
    limit = limit_of(args.get('limit', 50))
    signature = json.dumps([kind, query, sort, direction])
    element = None
    if query:
        chosen, total, after, element = _text_page(db, kind, query, sort, direction, args, limit, signature)
    else:
        chosen, total, after = _key_page(db, kind, sort, direction, args, limit, signature)
    data = catalogue_rows(db, chosen, element)
    return respond(data, page={'next_cursor': encode_cursor(signature, after) if after else None, 'limit': limit, 'total': total})


@route('/catalogue/items/<id>')
@reading
def get_catalogue_items_by_id(db, id):
    arguments()
    _require(db)
    found = catalogue_rows(db, [integer_id(id, 'catalogue entry')])
    if not found:
        raise errors.NotFound('No such catalogue entry')
    return respond(found[0])


# ---------- the items the collection knows ----------

@route('/items')
@reading
def get_items(db):
    args = arguments()
    kind = args.get('kind') or None
    known_kind(kind)
    rows = db.execute('''SELECT id, kind, name, year, theme_name, category_name, born_key FROM main.item WHERE merged_into IS NULL'''
                      + (' AND kind=?' if kind else ''), (kind,) if kind else ()).fetchall()
    owned, _ = owned_counts(db, [r['id'] for r in rows])
    # A text is also matched against the BrickLink numbers of the bodies (`also`); only those numbers are read and redacted for every
    # item, as the body would hold them, and whole bodies are built for the page alone.
    numbers = {}
    if args.get('q'):
        secrets = secret_values()
        numbers = {i: ' '.join(dict.fromkeys(redact(link['no'], secrets) for link in body['bricklink']))
                   for i, body in lookup.item_bodies(db, [r['id'] for r in rows]).items()}
    records = [record(r['id'], r['born_key'] or '', kind=r['kind'], name=r['name'], year=r['year'], theme=r['theme_name'] or '', category=r['category_name'] or '',
                      owned=owned.get(r['id'], 0) > 0, also=numbers.get(r['id'], ''), _id=r['id']) for r in rows]
    return page(records, args, build=lambda chosen: [bodies(db, items=[r['_id'] for r in chosen]).item(r['_id']) for r in chosen])
