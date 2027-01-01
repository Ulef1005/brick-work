"""Add on the 4.0 store (M.8c, issue #110; design 4.3, 3.5, 6.3, 6.5, 5.2): search, review proposals, atomic receipts and their undo.

Every row speaks an item id. A person types or pastes a number (`items.find`: the Rebrickable number first, the BrickLink number as
well), the review resolves it to an item or, when nothing matches, to an *unknown number* row with two offers (design 6.5):
*Fetch from Rebrickable* (a set only; queues the store4 `rebrickable_set` job) and *Add as unidentified* (a local item of the chosen
kind named as typed, with the typed number as a `to_check` BrickLink link).

`confirm` writes inside the app's transaction, one transaction per review row: an owned set becomes `quantity` copies through
`store4.copies.create_copy_in` with design 4.3's preselection (the set's `set_preference`, then the global switch with a key, then the
latest Rebrickable version; BrickLink without a fetched list is decision F's pending copy); every other owned or loose kind becomes
stock (`core.stock`); a wish becomes a `wish` row. The materialisation happens in the same transaction, so there is no later step.
Each row ends with one pipeline job (`core.pipeline`) and ONE receipt event `add:receipt` (entity id = the batch) which `undo`
reverses by its registered undoer (`core.undo`): it archives what the row created and refuses when the rows changed since.

A choice of part list (design 4.3's picker) has no screen yet (M.10): the preselection decides. Photo mode (M.8h) recognises a photo through
`core/identify.py`, offers its candidates, and keeps the photo as the new item's own photo only when asked."""
import csv
import io
import json
import re
import sqlite3
import uuid
from contextlib import nullcontext
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree as ET

from ..store4 import copies, fetched, identity, jobs, origins, part_list_read, pending
from ..store4.audit import Events
from ..store4.connect import as_current, has_catalogue, now
from ..store4.errors import AmbiguousIdentity, Store4Error
from . import custom_items, errors, items, lending, pictures, size_search, stock
from . import undo as undoing
from .admin import audit, audit_returning_id, origin
from .pipeline import Pipeline
from .sources.base import NotFoundAtSource, SourceError
from .transaction import transaction

KIND_NAMES = {'set': 'Set', 'minifigure': 'Minifigure', 'part': 'Part', 'instructions': 'Instruction', 'box': 'Box', 'gear': 'Gear',
              'book': 'Book', 'catalog': 'Catalog'}
KINDS = tuple(KIND_NAMES)
FROM_SET = ('box', 'instructions')            # the catalogue holds no box or instruction items: Add offers them from the sets (#382)
WHERE = ('owned', 'loose', 'wishlist')
CONDITIONS = {'owned': ('new', 'used'), 'loose': ('new', 'used', 'damaged'), 'wishlist': ('new', 'used', 'any')}
COMPLETENESS = ('', 'sealed', 'complete', 'incomplete')
NUMBER = re.compile(r'[A-Za-z0-9.-]{1,32}')
LIMIT = 100
CAP = 5000                                      # hits ordered for a name search; the count stays exact beyond it
FIX = 'python -m brickwork.store4 catalogue reconcile'
UNKNOWN_DECISIONS = ('unidentified', 'fetch', 'skip')
ASK_KEYS = ('number', 'where', 'quantity', 'condition', 'completeness', 'note', 'list_id', 'max_price', 'max_price_currency')


# ---------- the catalogue ----------

def catalogue_is_active(db):
    """Is a catalogue build activated in this collection (no has_catalogue check)? Single place, use it rather than writing a copy."""
    return db.execute('SELECT 1 FROM main.catalogue_build LIMIT 1').fetchone() is not None


def require_catalogue(db):
    """Add needs an activated catalogue build (design 6.1 step 3). Without one it says what to run; it never fails with a 500."""
    if not has_catalogue(db):
        raise errors.CatalogueNotLoaded('There is no catalogue beside the collection yet. Open the first page (Sets) and press Download the catalogue, '
                                        'or run `python -m brickwork.store4 --data <the folder of brickwork.db> catalogue download`.')
    if not catalogue_is_active(db):
        raise errors.CatalogueNotLoaded(f'No catalogue is active in this collection yet. Open the first page (Sets) and press Activate the catalogue, '
                                        f'or run `{FIX}`, then search again.')


def _escape(text):
    return text.strip().lower().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


def _name_clause(tokens):
    # The single place for the local-item name search clause: use it, do not write a copy.
    one = ("(lower(name) LIKE ? ESCAPE '\\' OR lower(coalesce(born_key, '')) LIKE ? ESCAPE '\\' "
           "OR id IN (SELECT item_id FROM main.custom_item WHERE archived_at IS NULL AND number LIKE ? ESCAPE '\\'))")
    return ' AND '.join(one for _ in tokens), [x for t in tokens for x in ('%' + _escape(t) + '%',) * 3]


def _item_rows(db, ids):
    """`{id: {item_id, kind, name, number}}` for live items of either file: the collection's row wins; a catalogue-retired item is
    left out unless the collection holds it."""
    packed, rows = json.dumps(sorted(ids)), {}
    for store in items.stores(db):
        columns, live = ('merged_into', '') if store == 'main' else ('NULL AS merged_into', ' AND retired_at IS NULL')
        found = db.execute(f'SELECT id, kind, name, born_key, {columns} FROM {store}.item WHERE id IN (SELECT value FROM json_each(?)){live}',
                           (packed,)).fetchall()
        custom = custom_items.numbers(db, [r['id'] for r in found]) if store == 'main' else {}      # a custom set's number is its own
        for r in found:
            if r['id'] not in rows and not (store == 'main' and r['merged_into'] is not None):
                rows[r['id']] = dict(item_id=r['id'], kind=r['kind'], name=r['name'], number=custom.get(r['id'], r['born_key']))
    return rows


def search(db, kind, query='', sort='number'):
    """Items of one kind by number or name: `{items: [...first 100, decorated], count}`.

    A number matches the Rebrickable number and the BrickLink one (`items.find`: born key, the catalogue's search index over every
    linked number, confirmed BrickLink links); words match names by prefix (`catalogue.item_fts`); a size ("2x4", "x2") filters by
    the size key of part names (#41); local items (BrickLink-only or unidentified) are searched by name and number."""
    if kind not in KIND_NAMES or sort not in ('number', 'name'):
        raise errors.ValidationFailed('Choose an item type and sort')
    require_catalogue(db)
    query = (query or '').strip()
    if kind in FROM_SET:
        return _search_from_sets(db, kind, query, sort)
    return _search_items(db, kind, query, sort)


def _catalogue_listing(db, sql, args, sort):
    # The single place for the catalogue listing (size and empty-query searches): use it, do not write a copy.
    count = db.execute(f'SELECT count(*) FROM catalogue.item WHERE {sql}', args).fetchone()[0]
    order = 'name_key, id' if sort == 'name' else 'born_key, id'
    found = [r[0] for r in db.execute(f'SELECT id FROM catalogue.item WHERE {sql} ORDER BY {order} LIMIT ?', (*args, LIMIT))]
    rows = _item_rows(db, found)
    return {'items': decorate_rows(db, [rows[i] for i in found if i in rows]), 'count': count}


def _name_match(query):
    # The single place for the words of a name search, as (tokens, FTS match): use it, do not write a copy.
    tokens = re.findall(r'[^\W_]+', query.lower())
    return tokens, ' '.join(f'"{t}"*' for t in tokens)


def _size_clause(kind, full, partial, rest):
    # The single place for the size search clause over catalogue.item, as (sql, args): use it, do not write a copy.
    sql, args = 'kind=? AND retired_at IS NULL', [kind]
    if full or partial:
        if full:
            sql += ' AND size_key=?'
            args.append(full)
        else:
            sql += " AND ('x'||size_key||'x') LIKE ?"
            args.append(f'%x{partial}x%')
        for word in rest.split():
            sql += " AND name_key LIKE ? ESCAPE '\\'"
            args.append('%' + _escape(word) + '%')
    return sql, args


def _name_hits(db, kind, query):
    # The single place for the name search reads: use it, do not write a copy. Returns (exact, found, total).
    exact = [hit['item_id'] for hit in items.find(db, kind, query, limit=LIMIT, custom=True)]
    found, total = [], 0
    tokens, match = _name_match(query)
    if tokens:
        found = [r[0] for r in db.execute('SELECT item_id FROM catalogue.item_fts WHERE item_fts MATCH ? AND kind=? ORDER BY rank LIMIT ?',
                                          (match, kind, CAP))]
        if len(found) == CAP:                                              # more hits than are ordered: the count is still exact
            total = db.execute('SELECT count(*) FROM catalogue.item_fts WHERE item_fts MATCH ? AND kind=?', (match, kind)).fetchone()[0]
        clause, args = _name_clause(tokens)
        found += [r[0] for r in db.execute(f"SELECT id FROM main.item WHERE origin='local' AND kind=? AND merged_into IS NULL AND {clause} LIMIT ?",
                                           (kind, *args, CAP))]
    return exact, found, total


def _search_items(db, kind, query, sort):
    """The catalogue and local items of one kind that match a query (the body of `search`).

    New branches go into its helpers (`_catalogue_listing`, `_name_hits`), not back into this body."""
    full, partial, rest = size_search.parse(query)
    if full or partial or not query:
        return _catalogue_listing(db, *_size_clause(kind, full, partial, rest), sort)
    exact, found, total = _name_hits(db, kind, query)
    ids = list(dict.fromkeys(exact + found))
    rows = _item_rows(db, ids)
    ids = [i for i in ids if i in rows]
    first = [i for i in exact if i in rows]
    rest_ids = sorted((i for i in dict.fromkeys(ids) if i not in set(first)),
                      key=(lambda i: (rows[i]['name'].lower(), i)) if sort == 'name' else (lambda i: (rows[i]['number'] or '', i)))
    ordered = list(dict.fromkeys(first)) + rest_ids
    return {'items': decorate_rows(db, [rows[i] for i in ordered[:LIMIT]]), 'count': max(len(ordered), total)}


def _existing_boxes(db, kind, numbers):
    """`{number: item id}` of the boxes or instructions the collection holds for these set numbers: an item of that kind that is BrickLink-born with
    the number, or linked to it by a link that is not a mere guess (`to_check` is no identity, as everywhere else; #382)."""
    letter = items.type_of_kind(kind)
    packed = json.dumps(sorted({n for n in numbers if n}))
    found = {}
    for r in db.execute("""SELECT i.id, i.born_key AS key FROM main.item i WHERE i.kind=? AND i.merged_into IS NULL AND i.born_provider='bricklink'
                           AND i.born_namespace=? AND i.born_key IN (SELECT value FROM json_each(?))
                           UNION
                           SELECT i.id, l.provider_key FROM main.item i JOIN main.item_link l ON l.item_id=i.id
                           WHERE i.kind=? AND i.merged_into IS NULL AND l.provider='bricklink' AND l.provider_kind=? AND l.status!='to_check'
                           AND l.provider_key IN (SELECT value FROM json_each(?)) ORDER BY 1 DESC""", (kind, letter, packed, kind, letter, packed)):
        found[r['key']] = r['id']                                        # the lowest id wins: the rows come in descending order
    return found


def _existing_from_set(db, kind, number):
    """The id of the box or instructions item of a set, when the collection already has one (`_existing_boxes`)."""
    return _existing_boxes(db, kind, [number]).get(number)


def _search_from_sets(db, kind, query, sort):
    """Search for a box or instructions (#382): the items of that kind the catalogue or the collection has, then the sets that match, because a
    BrickLink box or instructions has its set's number. A set whose box the collection holds already shows as that item; the others show as a pick
    that creates the item when the add is confirmed."""
    own = _search_items(db, kind, query, sort)
    rows = list(own['items'])
    seen = {r['item_id'] for r in rows}
    numbers = {r.get('number') for r in rows}
    found = search(db, 'set', query, sort)
    hits = [h for h in found['items'] if h.get('number') and h.get('source') != items.CUSTOM]     # neither an unidentified nor a custom set gives a box
    existing = _existing_boxes(db, kind, [h['number'] for h in hits])
    for hit in hits:
        number = hit['number']
        if number in existing:
            if existing[number] not in seen:
                seen.add(existing[number])
                rows.extend(decorate_rows(db, [dict(item_id=existing[number], kind=kind)]))
            continue
        if number in numbers:                                            # the catalogue has this kind of item for the number already
            continue
        rows.append(dict(item_id=None, from_set=hit['item_id'], kind=kind, type_name=KIND_NAMES[kind], number=number, name=hit['name'],
                         label=hit.get('label') or number, also=None, source=None, unidentified=False, image=hit.get('image'), owned=0,
                         wished=False, wished_colors=[], wished_by_list={}, to_check=False))
    return {'items': rows[:LIMIT], 'count': max(own['count'], found['count'], len(rows)) if rows else 0}      # sets without a number alone offer nothing


def _has_match(db, kind, query, numbered=False):
    """Would `_search_items` find anything of this kind? Existence only: nothing is counted, ordered or decorated. `numbered` leaves out local
    items without a number (an unidentified set has no number to give a box)."""
    full, partial, rest = size_search.parse(query)
    if full or partial:
        sql, args = _size_clause(kind, full, partial, rest)
        return db.execute(f'SELECT 1 FROM catalogue.item WHERE {sql} LIMIT 1', args).fetchone() is not None
    exact = [hit['item_id'] for hit in items.find(db, kind, query, limit=LIMIT, custom=not numbered)]
    if exact and any(row.get('number') or not numbered for row in _item_rows(db, exact).values()):
        return True
    tokens, match = _name_match(query)
    if not tokens:
        return False
    clause, args = _name_clause(tokens)
    born = ' AND born_key IS NOT NULL' if numbered else ''
    # A retired catalogue item counts only while the collection holds it, as in `_item_rows`.
    return bool(db.execute(f"""SELECT EXISTS(SELECT 1 FROM catalogue.item_fts JOIN catalogue.item i ON i.id=item_fts.item_id
                                             WHERE item_fts MATCH ? AND item_fts.kind=? AND (i.retired_at IS NULL OR
                                                   EXISTS(SELECT 1 FROM main.item m WHERE m.id=i.id AND m.merged_into IS NULL)))
                                   OR EXISTS(SELECT 1 FROM main.item WHERE origin='local' AND kind=? AND merged_into IS NULL{born} AND {clause})""",
                           (match, kind, kind, *args)).fetchone()[0])


def other_kinds(db, kind, query):
    """The kinds other than `kind` that have a result for this query, in the order of `KINDS` (#1794). Asked only when `kind` has none."""
    query, found, from_sets = (query or '').strip(), [], None
    if not query:
        return found
    for other in KINDS:
        if other == kind:
            continue
        hit = _has_match(db, other, query)
        if not hit and other in FROM_SET:                                 # a box or instructions is offered from its set (#382)
            if from_sets is None:
                from_sets = kind != 'set' and _has_match(db, 'set', query, numbered=True)
            hit = from_sets
        if hit:
            found.append(other)
    return found


def lookup(db, item_id):
    """The identity of an item id (a merged item as the item it was merged into), else None when neither file knows it."""
    try:
        live = items._merged_target(db, int(item_id))
        label = items.label(db, live)
    except (errors.NotFound, TypeError, ValueError):
        return None
    return dict(item_id=live, kind=label.kind, name=label.name, number=label.number, label=label.text)


def colors(db):
    """Every colour of the collection (the catalogue's are projected at activation), by name."""
    return [dict(r) for r in db.execute('SELECT id AS color_id, name, rgb FROM main.color ORDER BY name, id')]


def _born_key(db, item_id):
    for store in items.stores(db):
        row = db.execute(f'SELECT born_key FROM {store}.item WHERE id=?', (item_id,)).fetchone()
        if row:
            return row[0]
    return None


def _colour_known(db, color_id):
    if db.execute('SELECT 1 FROM main.color WHERE id=?', (color_id,)).fetchone():
        return True
    return has_catalogue(db) and db.execute('SELECT 1 FROM catalogue.color WHERE id=?', (color_id,)).fetchone() is not None


def wishlists(db):
    return [dict(r) for r in db.execute('SELECT id, name, bricklink_id FROM main.wishlist WHERE archived_at IS NULL ORDER BY sort, name, id')]


def lots(db):
    return [dict(r) for r in db.execute('SELECT id, name FROM main.lot WHERE archived_at IS NULL ORDER BY name, id')]


def _require_wishlist(db, identifier):
    if not db.execute('SELECT 1 FROM main.wishlist WHERE id=? AND archived_at IS NULL', (identifier,)).fetchone():
        raise ValueError('Choose an existing wishlist')


# ---------- decorating rows ----------

def picture_order(db, kind):
    """The picture source order for a kind: the setting `source_priority.pictures` (design 6.8), else the default (`core.pictures.order`)."""
    return pictures.order(db, kind)


def _holdings(db, packed):
    # The single place for the grouped reads of decorate_rows: use it, do not write a copy.
    pictures_of = {}
    for r in db.execute('SELECT id, item_id, color_id, source FROM main.picture WHERE item_id IN (SELECT value FROM json_each(?)) '
                        'ORDER BY fetched_at DESC, id DESC', (packed,)):
        pictures_of.setdefault(r['item_id'], []).append(r)
    copies_of = dict(db.execute('SELECT item_id, count(*) FROM main.copy WHERE archived_at IS NULL AND item_id IN (SELECT value FROM json_each(?)) '
                                'GROUP BY item_id', (packed,)).fetchall())
    stock_of = {}
    for r in db.execute('SELECT item_id, color_id, sum(quantity) FROM main.stock WHERE archived_at IS NULL AND item_id IN '
                        '(SELECT value FROM json_each(?)) GROUP BY item_id, color_id', (packed,)):
        stock_of.setdefault(r[0], {})[r[1]] = r[2]
    wished = {}
    for r in db.execute('SELECT wishlist_id, item_id, color_id FROM main.wish WHERE archived_at IS NULL AND item_id IN (SELECT value FROM json_each(?))', (packed,)):
        wished.setdefault(r['item_id'], []).append((r['wishlist_id'], r['color_id']))
    to_check = {r[0] for r in db.execute("SELECT DISTINCT item_id FROM main.item_link WHERE status='to_check' AND item_id IN "
                                         '(SELECT value FROM json_each(?))', (packed,))}
    return pictures_of, copies_of, stock_of, wished, to_check


def _best_picture(order, candidates, color_id):
    # The single place for the picture choice: use it, do not write a copy. A stable sort keeps the newest picture of a source first.
    usable = [p for p in candidates if p['color_id'] in (None, color_id)]
    usable.sort(key=lambda p: pictures.source_rank(order, p['source']))
    return usable[0]['id'] if usable else None


def decorate_rows(db, rows):
    """Rows with an `item_id` (and optionally `color_id`, `list_id`) gain the numbers to show (`label`, `number`, `also`), the best
    picture, what is owned and wished already and whether a link waits to be checked. A handful of queries for any number of rows.

    New reads go into `_holdings` and new picture rules into `_best_picture`, not back into this body."""
    rows = [dict(r) for r in rows]
    ids = sorted({r['item_id'] for r in rows if r.get('item_id') is not None})
    if not ids:
        return rows
    labels = items.labels(db, {(r['item_id'], r.get('color_id')) for r in rows if r.get('item_id') is not None})
    candidates, copies_of, stock_of, wished, to_check = _holdings(db, json.dumps(ids))
    ranks = {}
    for row in rows:
        item_id = row.get('item_id')
        if item_id is None:
            continue
        label = labels.get((item_id, row.get('color_id')))
        if label is not None:
            row.update(kind=label.kind, name=label.name, number=label.number, label=label.text, also=label.also, source=label.source,
                       unidentified=label.unidentified)
        kind = row['kind']
        if kind not in ranks:
            ranks[kind] = picture_order(db, kind)
        order = ranks[kind]
        row['image'] = _best_picture(order, candidates.get(item_id, []), row.get('color_id'))
        row['type_name'] = KIND_NAMES[kind]
        color = row.get('color_id')
        row['owned'] = copies_of.get(item_id, 0) + sum(q for c, q in stock_of.get(item_id, {}).items() if color is None or c == color)
        row['wished_by_list'] = {}
        for list_id, wish_color in wished.get(item_id, []):
            row['wished_by_list'].setdefault(list_id, []).append(wish_color)
        row['wished_colors'] = [c for lid, c in wished.get(item_id, []) if row.get('list_id') is None or lid == row['list_id']]
        row['wished'] = color in row['wished_colors']
        row['to_check'] = item_id in to_check
    return rows


def decorate(db, row):
    return decorate_rows(db, [row])[0]


# ---------- reading input ----------

def quantity(value):
    if not re.fullmatch('[0-9]{1,5}', str(value)) or not 1 <= int(value) <= 9999:
        raise ValueError('Quantity must be between 1 and 9999')
    return int(value)


PASTE_LINE = re.compile(r'\s*([A-Za-z0-9.-]{1,32})(?:\s+[x×]\s*([0-9]+)|\s*,\s*([1-9][0-9]?))?\s*')
BARCODE = re.compile(r'[0-9]{12,13}')
BARCODE_LIKE = re.compile(r'[0-9]{8,14}')                      # set numbers go up to seven digits


def paste(text, kind):
    """One row per line: a number, then optionally `x2` or a comma and a plain whole number from 1 to 99 (#1788). Any other line is kept whole as unresolved.
    A set line of 12 or 13 digits is marked `barcode=True` so the review can look it up at Brickset."""
    result = []
    for line in text.splitlines():
        if not line.strip():
            continue
        match = PASTE_LINE.fullmatch(line)
        if not match:
            result.append(dict(unresolved=line, reason='Use a number and optional quantity'))
            continue
        row = dict(kind=kind, number=match[1], quantity=quantity(match[2] or match[3] or 1))
        if kind == 'set' and BARCODE.fullmatch(match[1]):
            row['barcode'] = True
        result.append(row)
    return result


BL_CONDITION = {'N': 'new', 'U': 'used', 'X': 'any'}


# Brickset's My Sets export (#12 step 2): the columns the import reads. A file with SetID and Number but without these is refused by name.
BRICKSET_COLUMNS = ('Number', 'Variant', 'Own', 'QtyOwned', 'QtyOwnedNew', 'QtyOwnedUsed', 'Want', 'QtyWanted')


def _count(text):
    text = (text or '').strip()
    return int(text) if text.isdigit() else 0


def _cell(entry, name):
    """A trimmed CSV cell, single place, use it rather than writing a copy."""
    return (entry.get(name) or '').strip()


def _brickset_reader(text, columns, again):
    """A DictReader of a Brickset CSV that has every column, single place, use it rather than writing a copy; `again` ends the message."""
    reader = csv.DictReader(io.StringIO(text))
    missing = [c for c in columns if c not in (reader.fieldnames or [])]
    if missing:
        raise ValueError('This Brickset file has no ' + ', '.join(missing) + ' column · ' + again)
    return reader


def _owned_counts(entry):
    """The new / used / any split of a Brickset owned count, as (condition, count) pairs."""
    owned = _count(entry.get('QtyOwned')) or (1 if _cell(entry, 'Own') else 0)
    new, used = min(_count(entry.get('QtyOwnedNew')), owned), _count(entry.get('QtyOwnedUsed'))
    used = min(used, owned - new)
    return (('new', new), ('used', used), ('any', owned - new - used))


def brickset_rows(text, kind, where):
    """Rows of a Brickset My Sets CSV: the sets marked owned (Add to Owned or Loose) or wanted (Add to a wishlist), as `Number-Variant`.
    An owned count split into new and used becomes a row per condition; the rest has no condition, as in any file. UserNotes is the note.
    New branches go into its helpers, not back into this body."""
    if kind != 'set':
        raise ValueError('A Brickset file lists sets · choose Set')
    reader = _brickset_reader(text, BRICKSET_COLUMNS, 'export My Sets from Brickset again')
    result = []
    for entry in reader:
        base = _cell(entry, 'Number')
        if not base:
            continue
        number = base + '-' + (_cell(entry, 'Variant') or '1')
        note = _cell(entry, 'UserNotes') or None
        if where == 'wishlist':
            wanted = _count(entry.get('QtyWanted')) or (1 if _cell(entry, 'Want') else 0)
            if wanted:
                result.append(dict(kind='set', number=number, quantity=wanted, condition='any', note=note))
            continue
        for condition, count in _owned_counts(entry):
            if count:
                result.append(dict(kind='set', number=number, quantity=count, condition=condition, note=note))
    if not result:
        raise ValueError('This Brickset file has no set marked ' + ('wanted' if where == 'wishlist' else 'owned'))
    return result


# Brickset's minifigure export (#146): the columns the import reads. QtyOwned counts the figures in sets as well, which Brick Work holds
# through the set copies, so the loose count is QtyOwnedLoose; Brickset has no wanted count for figures, only the Want mark.
BRICKSET_MINIFIG_COLUMNS = ('MinifigNumber', 'QtyOwnedLoose', 'Want')


def brickset_minifig_rows(text, kind, where):
    """Rows of a Brickset minifigure CSV: the figures owned loose (QtyOwnedLoose; Loose or Owned) or marked wanted (one each; a
    wishlist), by Brickset's minifigure number, which is BrickLink's. UserNotes is the note."""
    if kind != 'minifigure':
        raise ValueError('A Brickset minifigure file lists minifigures · choose Minifigure')
    reader = _brickset_reader(text, BRICKSET_MINIFIG_COLUMNS, 'export your minifigures from Brickset again')
    result = []
    for entry in reader:
        number = _cell(entry, 'MinifigNumber')
        if not number:
            continue
        note = _cell(entry, 'UserNotes') or None
        if where == 'wishlist':
            if _cell(entry, 'Want'):
                result.append(dict(kind='minifigure', number=number, quantity=1, condition='any', note=note))
            continue
        loose = _count(entry.get('QtyOwnedLoose'))
        if loose:
            result.append(dict(kind='minifigure', number=number, quantity=loose, condition='any', note=note))
    if not result:
        raise ValueError('This Brickset file has no minifigure ' + ('marked wanted' if where == 'wishlist' else 'owned loose'))
    return result


BRICKOWL_SET = re.compile(r'\bSet\s+([0-9]{3,7}(?:-[0-9]+)?)(?![A-Za-z0-9-])', re.IGNORECASE)


def _brickowl_condition(code):
    code = (code or '').strip().lower()
    if code.startswith('new'):
        return 'new'
    if code.startswith('used'):
        return 'used'
    return 'any'


def _brickowl_rows(root):
    """Sets from a Brick Owl inventory XML backup. Lots without Set <number> in their name are unresolved."""
    result, others = [], []
    lots = root.findall('lot')
    if not lots:
        raise ValueError('This Brick Owl file has no lots')
    for entry in lots:
        name = (entry.findtext('name') or '').strip()
        match = BRICKOWL_SET.search(name)
        if not match:
            others.append(name or (entry.findtext('lot_id') or '').strip() or 'lot')
            continue
        number = match[1] if '-' in match[1] else f'{match[1]}-1'
        try:
            count = quantity((entry.findtext('quantity') or '').strip() or '1')
        except ValueError:
            result.append(dict(unresolved=name, reason='Quantity must be between 1 and 9999'))
            continue
        result.append(dict(
            kind='set',
            number=number,
            quantity=count,
            condition=_brickowl_condition(entry.findtext('condition')),
            note=(entry.findtext('personal_note') or '').strip() or None,
        ))
    if others:
        shown = ', '.join(others[:3]) + (f' and {len(others) - 3} more' if len(others) > 3 else '')
        result.append(dict(unresolved=f"{len(others)} {'lot' if len(others) == 1 else 'lots'} without a set number in their name ({shown})", reason='A Brick Owl backup has no BrickLink or Rebrickable numbers, so only sets are read'))
    return result


def _xml_int(item, tag):
    try:
        return int((item.findtext(tag) or '').strip())
    except ValueError:
        return None


def _item_filled(item):
    """An ITEM whose QTYFILLED reaches its MINQTY; a MINQTY of -1 or 0 counts as 1, as on import (#898)."""
    min_qty = _xml_int(item, 'MINQTY')
    qty_filled = _xml_int(item, 'QTYFILLED')
    return min_qty is not None and qty_filled is not None and qty_filled >= max(min_qty, 1)


def bricklink_where(root):
    """'wishlist' for a BrickLink wanted list (#898): a WANTEDLIST root, or an INVENTORY in which an ITEM carries NOTIFY or WANTEDLISTID
    (fields only a wanted list has; Brick Work's wishlist export writes NOTIFY on every item), or else MINQTY unless every ITEM is filled
    (QTYFILLED >= MINQTY, as the collection export writes it); otherwise 'loose'. An empty element counts as absent."""
    if root.tag == 'WANTEDLIST':
        return 'wishlist'
    if root.tag == 'INVENTORY':
        entries = root.findall('ITEM')

        def has(tag):
            return any((entry.findtext(tag) or '').strip() for entry in entries)
        if has('NOTIFY') or has('WANTEDLISTID'):
            return 'wishlist'
        if has('MINQTY'):
            return 'loose' if all(_item_filled(entry) for entry in entries) else 'wishlist'
    return 'loose'


def _bricklink_quantity(entry):
    min_qty = (entry.findtext('MINQTY') or '').strip()
    if not min_qty:
        return quantity(entry.findtext('QTY') or '1')
    if min_qty in ('-1', '0'):          # BrickLink's unset MINQTY counts as 1 (#898); any other value is checked as a quantity
        return 1
    return quantity(min_qty)


def xml_root(text):
    """The one XML declaration guard, single place, use it rather than writing a copy (also `orders.parse_xml`). ParseError is the caller's to handle."""
    if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():
        raise ValueError('Choose XML without document declarations')
    return ET.fromstring(text)


def column_key(column):
    """The one column key (None-safe), single place, use it rather than writing a copy."""
    return (column or '').strip().lower().replace(' ', '_')


def _brickset_header(header):
    """(is_set, is_minifig) of a CSV header, single place, use it rather than writing a copy; each caller keeps its own precedence."""
    return 'SetID' in header and 'Number' in header, 'MinifigNumber' in header


def _bricklink_xml_rows(root):
    result = []
    for entry in root.findall('ITEM'):
        letter = entry.findtext('ITEMTYPE') or ''
        try:
            row_kind = items.kind_of_type(letter)
        except errors.ValidationFailed:
            result.append(dict(unresolved=entry.findtext('ITEMID') or letter, reason='Not a BrickLink item type'))
            continue
        result.append(dict(kind=row_kind, number=entry.findtext('ITEMID') or '', quantity=_bricklink_quantity(entry),
            bl_color=entry.findtext('COLOR') or None, condition=BL_CONDITION.get(entry.findtext('CONDITION') or 'X', 'any'),
            note=entry.findtext('REMARKS'), max_price=entry.findtext('MAXPRICE'), bricklink_list_id=entry.findtext('WANTEDLISTID'),
            qtyfilled=entry.findtext('QTYFILLED')))
    return result


def _rebrickable_csv_rows(text):
    result = []
    for entry in csv.DictReader(io.StringIO(text)):
        entry = {column_key(k): v for k, v in entry.items() if k}
        number = entry.get('part_num') or entry.get('part') or entry.get('set_num') or entry.get('set_number') or entry.get('minifig_num')
        if not number:
            raise ValueError('CSV needs part_num, set_num or minifig_num')
        rb_kind = 'part' if entry.get('part_num') or entry.get('part') else 'minifigure' if entry.get('minifig_num') else 'set'
        row = dict(kind=rb_kind, number=number, quantity=quantity(entry.get('quantity') or '1'),
                   rb_color=entry.get('color_id') or entry.get('color') or None)
        if _cell(entry, 'is_spare').lower() in ('t', 'true', '1', 'yes'):      # read by a custom parts list; `_proposal` leaves it out
            row['is_spare'] = True
        result.append(row)
    return result


def file_rows(data, filename, kind, where='owned'):
    """Rows of a BrickLink XML, Brick Owl XML inventory, Rebrickable CSV or Brickset CSV. Nothing is looked up here.
    Only the dispatch lives here; new branches go into the per-format helpers, not back into this body."""
    text = data.decode('utf-8-sig')
    if filename.lower().endswith('.xml'):
        root = xml_root(text)
        if root.tag == 'inventory':
            if kind != 'set':
                raise ValueError('A Brick Owl file lists sets · choose Set')
            return _brickowl_rows(root)
        if root.tag not in ('INVENTORY', 'WANTEDLIST'):
            raise ValueError('Choose a BrickLink wanted list or inventory, or a Brick Owl inventory')
        return _bricklink_xml_rows(root)
    if not filename.lower().endswith('.csv'):
        raise ValueError('Choose BrickLink XML, Brick Owl XML, Rebrickable CSV or Brickset CSV')
    is_set, is_minifig = _brickset_header(next(csv.reader(io.StringIO(text)), []))
    if is_set:
        return brickset_rows(text, kind, where)
    if is_minifig:
        return brickset_minifig_rows(text, kind, where)
    return _rebrickable_csv_rows(text)


def file_origin(data, filename):
    """Origin id for an uploaded Add file: BrickLink XML, Brick Owl XML, Brickset CSV or Rebrickable CSV. Returns None when unknown."""
    name = (filename or '').lower()
    if not isinstance(data, (bytes, bytearray)):
        return None
    try:
        text = data.decode('utf-8-sig')
    except UnicodeError:
        return None
    if name.endswith('.xml'):
        try:
            root = xml_root(text)
        except (ValueError, ET.ParseError):
            return None
        if root.tag in ('INVENTORY', 'WANTEDLIST'):
            return 'bricklink_xml'
        if root.tag == 'inventory':
            return 'brickowl_xml'
        return None
    if not name.endswith('.csv'):
        return None
    header = next(csv.reader(io.StringIO(text)), [])
    if any(_brickset_header(header)):
        return 'brickset_csv'
    columns = {column_key(c) for c in header if c}
    if columns & {'part_num', 'part', 'set_num', 'set_number', 'minifig_num'}:
        return 'rebrickable_csv'
    return None


# ---------- resolving rows to items ----------

def _bricklink_colour(db, key):
    try:
        colour = identity._inverse_color(db, 'bricklink', str(key))
    except AmbiguousIdentity:
        colour = None
    if colour is None:
        raise ValueError('Colour needs manual matching')
    return colour


def colour_by_key(db, provider, key):
    # The single place for a colour read by its provider key, collection first, None when absent: use it, do not write a copy.
    for store in items.stores(db):
        row = db.execute(f'SELECT id FROM {store}.color WHERE born_provider=? AND born_key=?', (provider, key)).fetchone()
        if row:
            return row[0]
    return None


def _rebrickable_colour(db, key):
    colour = colour_by_key(db, 'rebrickable', str(key))
    if colour is None:
        raise ValueError('Colour needs manual matching')
    return colour


def _pick(db, kind, number):
    """The one item a typed number means: the born match, else the only match; None when nothing matches. Several matches without a
    born one are ambiguous and refused (never guess)."""
    hits = items.find(db, kind, number, limit=20)
    born = [h for h in hits if h['matched_by'] == 'born']
    if born:
        return born[0]['item_id']
    if len(hits) > 1:
        raise ValueError(f'{number} matches {len(hits)} items · search by name to choose one')
    return hits[0]['item_id'] if hits else None


def _bricklink_part(db, row, number):
    # The single place for a BrickLink part number and colour read as `(item id, colour)` or None, setting `identity_note`: use it, do not write a copy.
    try:
        return identity.resolve_inverse(db, 'P', number, str(row['bl_color']), exhaustive=True)
    except AmbiguousIdentity as many:
        # #140: BrickLink files several Rebrickable parts under one number (3001 also names the old mould 3556). The one with the
        # same Rebrickable number is taken, and the review names the others; without one, the row says which parts it could be.
        keys = {i: _born_key(db, i) for i in many.items}
        same = [i for i, key in keys.items() if key == number]
        others = sorted(str(key) for i, key in keys.items() if i not in same)
        if len(same) != 1:
            raise ValueError(f'BrickLink {number} names several catalogue parts ({", ".join(sorted(map(str, keys.values())))}) · '
                             'add the one you mean by its Rebrickable number') from None
        found = same[0], _bricklink_colour(db, row['bl_color'])
        row['identity_note'] = f'BrickLink {number} also names {", ".join(others)} · taken as {number}, the same number'
        return found


def _booklet(db, row, number):
    # The single place for an instruction number read as its booklet (#1788), setting `booklet` (number, name) when only the loaded BrickLink
    # item list names it and it is yet to be created: use it, do not write a copy. Several booklets for one number are refused (never guess).
    from . import workbench                                               # workbench imports this module
    found, _ = workbench.booklet_item(db, number)
    if found is None:
        fits = sorted(workbench.booklet_fits(db, number))
        if fits:
            raise ValueError(f'{number} fits {len(fits)} booklets ({", ".join(fits)}) · use the full number')
        return None
    if not isinstance(found, tuple):
        return found
    existing = _existing_from_set(db, 'instructions', found[1])           # an item linked to the number, not born with it
    if existing is None:
        row['booklet'] = found[1:]
    return existing


def _from_set(db, row, kind, number):
    # The single place for a box or instructions read as its set's number (#382), setting `from_set` when it is yet to be created: use it, do not write a copy.
    item_id = _existing_from_set(db, kind, number)
    if item_id is None and kind == 'instructions':
        item_id = _booklet(db, row, number)
    if item_id is None and not row.get('booklet'):
        set_id = _pick(db, 'set', number)
        if set_id is not None:
            row['from_set'] = set_id
    return item_id


def _given_colour(db, row):
    # The single place for the colour a row names by its BrickLink or Rebrickable key, None when it names none: use it, do not write a copy.
    if row.get('bl_color') is not None:
        return _bricklink_colour(db, row['bl_color'])
    if row.get('rb_color') is not None:
        return _rebrickable_colour(db, row['rb_color'])
    return None


def _identify(db, row):
    """`(item id or None, colour id or None)` of an input row. None for the item: the number is unknown to the catalogue. New branches go
    into its helpers, not back into this body."""
    colour = row.get('color_id')
    if row.get('item_id') is not None:
        found = lookup(db, row['item_id'])
        if found is None:
            raise ValueError('Choose items from the catalogue')
        item_id = found['item_id']
        if custom_items.taken_back(db, item_id):
            raise ValueError(custom_items.REFUSED['removed'])
    else:
        kind, number = row.get('kind'), str(row.get('number') or '')
        if kind not in KIND_NAMES or not NUMBER.fullmatch(number):
            raise ValueError('Use a number and optional quantity')
        item_id = None
        row.pop('from_set', None)                                         # only this function says which set a box or instructions comes from (#382)
        row.pop('booklet', None)                                          # and which booklet of the BrickLink item list it is (#1788)
        if kind == 'part' and row.get('bl_color') is not None:
            found = _bricklink_part(db, row, number)
            if found:
                item_id, colour = found
        if item_id is None and kind in FROM_SET:
            item_id = _from_set(db, row, kind, number)
        if item_id is None and not row.get('from_set') and not row.get('booklet'):
            item_id = _pick(db, kind, number)
            if item_id is None and kind == 'set' and custom_items.find(db, number):       # never guessed: the number may be a provider's (an import)
                raise ValueError(f'{number} is the number of a custom set of yours · search for it to add a copy')
        if colour is None:                                              # a known colour stays known for an unknown item too
            colour = _given_colour(db, row)
    if colour not in (None, '') and not _colour_known(db, int(colour)):
        raise ValueError('Colour needs manual matching')
    return item_id, (int(colour) if colour not in (None, '') else None)


def offers(db, kind, number):
    """What a row for an unknown number offers (design 6.5): add it as unidentified (always), fetch a set from Rebrickable (a set, with
    a key). `help` says what would help when there is no way to get the real item."""
    out = {'unidentified': True, 'fetch': None}
    if kind == 'set' and jobs.NUMBER.fullmatch(number):
        keyed = jobs._configured('rebrickable')
        out['fetch'] = {'available': keyed, 'why': None if keyed else 'Add a Rebrickable key in Tools & Admin first'}
    if kind == 'set' and out['fetch'] is None:                      # a number Rebrickable cannot have (dotted, etc.): unidentified only
        out['help'] = 'Not in the catalogue · add it as unidentified'
    elif kind == 'set' and not out['fetch']['available']:
        out['help'] = "Not in the catalogue · download today's catalogue, or add a Rebrickable key to fetch it"
    elif kind == 'set':
        out['help'] = 'Not in the catalogue · fetch it from Rebrickable (3 calls and one per figure), or add it as unidentified'
    else:
        out['help'] = 'Not in the catalogue · add it as unidentified'
    return out


def _wanted_target(row, where, list_id, linked, map_wanted_ids):
    # The single place for the list a row lands in and the BrickLink wanted list id it names, use it rather than writing a copy.
    target = list_id
    wanted_id = row.get('bricklink_list_id') if map_wanted_ids and where == 'wishlist' else None
    if wanted_id:
        if not wanted_id.isdecimal():
            raise ValueError('BrickLink wanted list id must be numeric')
        target = linked[wanted_id]['id'] if wanted_id in linked else 'new-bl:' + wanted_id
    return target, wanted_id


def _max_price_text(value):
    # The single place for a row's MAXPRICE as plain decimal text or None, use it rather than writing a copy.
    if value is None:
        return None
    text = str(value)
    if len(text) > 40:                                       # refused before it is parsed, as in collection._price
        raise ValueError('Invalid MAXPRICE')
    try:
        amount = Decimal(text)
    except InvalidOperation:
        raise ValueError('Invalid MAXPRICE') from None
    if not amount.is_finite():
        raise ValueError('Invalid MAXPRICE')
    if amount < 0:                                           # BrickLink exports use a negative sentinel for no limit
        return None
    from .collection import _price
    return _price(amount, 'max price')


def _filled(row, where):
    # The single place for a wishlist row's QTYFILLED as a positive number or None, use it rather than writing a copy.
    filled = row.get('qtyfilled')
    return int(filled) if where == 'wishlist' and isinstance(filled, str) and re.fullmatch('[0-9]{1,5}', filled.strip()) and int(filled) > 0 else None


def _box_row(db, row, base, box_checks):
    # The single place for the review row of a box or instructions yet to be created, counting its BrickLink lookup in `box_checks[0]`: use it, do not write a copy.
    kind, parent = row['kind'], lookup(db, row['from_set'])
    if parent is not None and custom_items.is_custom(db, parent['item_id']):       # before BrickLink is asked for a number it cannot know
        raise ValueError('Choose a set from the catalogue')
    shown = decorate(db, dict(item_id=parent['item_id'], kind='set'))
    state, bl_name = _bricklink_box(db, kind, parent['number']) if box_checks[0] < BOX_CHECKS else ('unchecked', None)
    box_checks[0] += 1
    flag = [f'BrickLink does not list {"an" if kind == "instructions" else "a"} {KIND_NAMES[kind].lower()} for set {parent["number"]} · check the number before adding'] if state == 'unknown' else []
    return {**base, 'item_id': None, 'from_set': parent['item_id'], 'kind': kind, 'type_name': KIND_NAMES[kind],
            'number': parent['number'], 'name': bl_name or parent['name'], 'label': parent['label'], 'image': shown.get('image'),
            'owned': 0, 'wished': False, 'wished_colors': [], 'wished_by_list': {}, 'to_check': False, 'part_list': None,
            'no_picture': None, 'import_notes': base['import_notes'] + [f'The {KIND_NAMES[kind].lower()} of set {parent["number"]} is created when you add it'], 'bricklink': state, 'bricklink_name': bl_name,
            'check_note': flag[0] if flag else None}


def _booklet_row(db, row, base):
    # The single place for the review row of a booklet the loaded BrickLink item list names and no item holds yet (#1788): use it, do not write a copy.
    number, name = row['booklet']
    parent = next((h['item_id'] for h in items.find(db, 'set', number, limit=20) if h['matched_by'] == 'born'), None)      # its set lends the picture
    image = decorate(db, dict(item_id=parent, kind='set')).get('image') if parent is not None else None
    return {**base, 'item_id': None, 'from_set': parent, 'booklet': number, 'kind': 'instructions', 'type_name': KIND_NAMES['instructions'],
            'number': number, 'name': name or number, 'label': number, 'image': image, 'owned': 0, 'wished': False, 'wished_colors': [],
            'wished_by_list': {}, 'to_check': False, 'part_list': None, 'no_picture': None,
            'import_notes': base['import_notes'] + [f'The instruction {number} is created when you add it'],
            'bricklink': 'known', 'bricklink_name': name, 'check_note': None}


def _unknown_row(db, row, base):
    # The single place for the review row of a number the catalogue does not know, use it rather than writing a copy.
    kind, number = row['kind'], str(row['number'])
    return {**base, 'item_id': None, 'unknown': True, 'kind': kind, 'type_name': KIND_NAMES[kind], 'number': number,
            'name': number, 'label': number, 'offers': offers(db, kind, number), 'owned': 0, 'wished': False,
            'wished_colors': [], 'wished_by_list': {}, 'to_check': False, 'image': None}


def _proposal(db, row, where, context, resolved):
    # The single place for one input row's review row, appended to `resolved`: new branches go into its helpers, not back into resolve.
    from ..web.formatting import money
    if row.get('unresolved'):
        raise ValueError(row['reason'])
    item_id, color = _identify(db, row)
    if item_id is None and row.get('kind') == 'set':
        number = str(row.get('number') or '')
        if row.get('barcode') is True:
            from .sources import brickset
            row['number'] = _barcode_number(db, row['number'], context['barcodes'])
            linked = brickset.linked_item(db, row['number'])
            item_id, color = _identify(db, row if linked is None else {**row, 'item_id': linked})
        elif context['barcode_states'] and BARCODE_LIKE.fullmatch(number) and not BARCODE.fullmatch(number):
            from .sources import brickset
            raise _BarcodeUnresolved(brickset.BARCODE_ERROR, 'check')
    target, wanted_id = _wanted_target(row, where, context['list_id'], context['linked'], context['map_wanted_ids'])
    list_name = next((l['name'] for l in context['lists'] if l['id'] == target), 'BrickLink ' + (wanted_id or ''))
    maximum = _max_price_text(row.get('max_price'))
    condition = row.get('condition') or 'used'
    if condition == 'any' and where != 'wishlist':
        condition = 'used'
    filled, currency = _filled(row, where), context['currency']
    base = {'quantity': quantity(row.get('quantity', 1)), 'list_id': target, 'list_name': list_name, 'bricklink_list_id': wanted_id,
            'qty_filled': filled, 'max_price': maximum, 'max_price_currency': currency if maximum is not None else None,
            'import_notes': ([f"Max price {money(maximum, currency, fixed=True)} · BrickLink currency setting: {currency}"] if maximum is not None else []) +
                            ([f'Filled {filled} (BrickLink QTYFILLED) · not taken over'] if filled is not None else []) +
                            (['Create ' + list_name + ' on confirm'] if target.startswith('new-bl:') else []) +
                            ([row['identity_note']] if row.get('identity_note') else []),
            'where': where, 'color_id': color, 'note': row.get('note'), 'condition': condition, 'completeness': '', 'decision': ''}
    if item_id is None and row.get('booklet'):
        resolved.append(_booklet_row(db, row, base))
    elif item_id is None and row.get('from_set'):
        resolved.append(_box_row(db, row, base, context['box_checks']))
    elif item_id is None:
        resolved.append(_unknown_row(db, row, base))
    else:
        resolved.append(decorate(db, {**base, 'item_id': item_id}))
        resolved[-1]['import_notes'] += _list_note(db, resolved[-1], where)
        resolved[-1]['part_list'] = part_list_options(db, item_id) if resolved[-1]['kind'] == 'set' else None
        resolved[-1]['no_picture'] = picture_warning(db, resolved[-1])
        if context['barcode_states'] and resolved[-1]['kind'] == 'set':                     # the Scan list shows them (#2005)
            shown = db.execute('SELECT t.name, i.year FROM catalogue.item i LEFT JOIN catalogue.theme t ON t.id=i.theme_id WHERE i.id=?', (item_id,)).fetchone()
            resolved[-1]['theme'], resolved[-1]['year'] = tuple(shown) if shown else (None, None)


def resolve(db, rows, where, *, list_id='default', map_wanted_ids=True, barcode_states=False):
    """Review proposal for input rows: `{items, unresolved}`. Writes no collection data; with a BrickLink key it makes up to `BOX_CHECKS`
    BrickLink lookups for box and instruction picks, which count against the source's daily budget (#382); a booklet the loaded item list names needs none (#1788).
    It may also make up to `BARCODE_LOOKUPS` Brickset lookups for pasted barcodes, which count against Brickset's daily budget. With
    `barcode_states`, an unresolved row of a failed barcode also carries `barcode: {state[, sets]}` (#2005). New branches go into
    `_proposal` and its helpers, not back into this body."""
    if where not in WHERE:
        raise ValueError('Choose where to add')
    if not isinstance(rows, list) or len(rows) > 500:
        raise ValueError('Review up to 500 items at a time')
    require_catalogue(db)
    from .currency import configured_currency
    currency = configured_currency(db)
    lists = wishlists(db)
    linked = {l['bricklink_id']: l for l in lists if l['bricklink_id']}
    if where == 'wishlist':
        _require_wishlist(db, list_id)
    resolved, unresolved = [], []
    context = dict(list_id=list_id, map_wanted_ids=map_wanted_ids, lists=lists, linked=linked, currency=currency, box_checks=[0],
                   barcodes=dict(asked=0, stopped=False), barcode_states=bool(barcode_states))
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('Choose items from the catalogue')
        original = dict(row)
        try:
            _proposal(db, row, where, context, resolved)
        except (ValueError, Store4Error, TypeError, KeyError) as error:
            unresolved.append({'number': original.get('unresolved') or original.get('number') or original.get('item_id'), 'reason': str(error)})
            if barcode_states and isinstance(error, _BarcodeUnresolved):
                unresolved[-1]['barcode'] = _barcode_detail(db, error)
    return dict(items=resolved, unresolved=unresolved)


def part_list_options(db, set_item_id):
    """The Add review's *Part list* picker for a set (design 4.3): None unless there is a choice, else `{'options': [{'key', 'label',
    'note'}], 'preselected': key}` in the order of the design's preselection (`copies.part_list_choices`)."""
    picked = copies.part_list_choices(db, set_item_id)
    if not picked['needs_choice']:
        return None
    options = [dict(key=part_list_read.choice_key({'source': 'rebrickable', 'version': v['version']}), label=v['label'], note=None) for v in picked['rebrickable']]
    if picked['rebrickable_api']:
        options.append(dict(key='rebrickable_api', label='Fetched from Rebrickable', note=None))
    if picked['bricklink']:
        fetched_already = picked['bricklink']['fetched_inventory_id'] is not None
        options.append(dict(key='bricklink', label="BrickLink's list",
                            note=None if fetched_already else "Fetched after you add · the copy uses Rebrickable's list meanwhile"))
    chosen = part_list_read.choice_key(picked['preselected'])
    pref = copies.part_list_preference(db, set_item_id)
    if pref and (chosen == 'bricklink' if pref['source'] == 'bricklink' else chosen.startswith('rebrickable:')):
        why = 'your saved choice for this set'
    elif picked['preselected'] and picked['preselected']['source'] == 'bricklink':
        why = 'the BrickLink preference in Settings'
    else:
        why = 'the latest Rebrickable list'
    return dict(options=options, preselected=chosen, why=why)


def picture_warning(db, row):
    """True when no picture is known for a part row in its colour (design 6.8): the review warns before confirming."""
    if row.get('kind') != 'part' or row.get('color_id') in (None, '') or row.get('item_id') is None:
        return False
    try:
        return not pictures.picture_known(db, row['item_id'], int(row['color_id']))
    except (errors.NotFound, Store4Error, ValueError):
        return False


def _list_note(db, row, where):
    """The part list an owned set will get (design 4.3), as a line for the review; empty when there is nothing to say."""
    if where != 'owned' or row['kind'] != 'set':
        return []
    choices = copies.part_list_choices(db, row['item_id'])
    choice = choices['preselected']
    if choice is None:
        return ['No part list is known for this set · the copy has none']
    if choice['source'] == 'bricklink':
        fetched = choices['bricklink'] and choices['bricklink']['fetched_inventory_id'] is not None
        return ["Part list: BrickLink's" + ('' if fetched else " · fetched after you add; the copy uses Rebrickable's meanwhile")]
    if choice['source'] == 'rebrickable_api':
        return ['Part list: fetched from Rebrickable']
    version = next((v for v in choices['rebrickable'] if v['version'] == choice['version']), None)
    return ['Part list: Rebrickable ' + (version['label'].lower() if version else 'version %s' % choice['version'])]


def _edited_row(db, original, edit):
    # The single place for a review row merged with its edit and checked, use it rather than writing a copy.
    row = {**original, **{k: edit.get(k, original.get(k)) for k in
                          ('quantity', 'where', 'color_id', 'condition', 'completeness', 'decision', 'note', 'list_id', 'storage_id', 'lot_id', 'part_list_choice', 'use_for_new')}}
    row['quantity'] = quantity(row['quantity'])
    row['completeness'] = row['completeness'] or ''
    if row['where'] not in WHERE or row['condition'] not in CONDITIONS[row['where']] or row['completeness'] not in COMPLETENESS:
        raise ValueError('Choose a destination, condition and completeness')
    unknown = bool(row.get('unknown'))
    if unknown and row['decision'] not in UNKNOWN_DECISIONS:
        raise ValueError(f'{row["number"]} is not in the catalogue · choose to add it as unidentified, fetch it or skip it')
    row['color_id'] = None if row['color_id'] in ('', None) else int(row['color_id'])
    if row['kind'] == 'part':
        if row['color_id'] is None or not _colour_known(db, row['color_id']):
            raise ValueError('Choose a colour for each part')
    else:
        row['color_id'] = None
    custom = row['kind'] == 'set' and custom_items.is_custom(db, original.get('item_id'))
    if custom and custom_items.taken_back(db, original.get('item_id')):       # removed since the review
        raise ValueError(custom_items.REFUSED['removed'])
    if custom and row.get('part_list_choice') not in (None, ''):
        raise ValueError(custom_items.REFUSED['choice'])
    picker = original.get('part_list')
    if row['kind'] == 'set' and picker and not custom:
        row['part_list_choice'] = row.get('part_list_choice') or picker['preselected']
        if row['part_list_choice'] not in [o['key'] for o in picker['options']]:
            raise ValueError('Choose a part list from the list')
        row['use_for_new'] = row.get('use_for_new') is True and row['part_list_choice'] != picker['preselected']
    else:
        row['part_list_choice'], row['use_for_new'] = None, False
    for key, table in (('storage_id', 'storage'), ('lot_id', 'lot')):
        if row.get(key) is not None and not db.execute(f'SELECT 1 FROM main.{table} WHERE id=? AND archived_at IS NULL', (row[key],)).fetchone():
            raise ValueError('Choose an active ' + key.replace('_id', ''))
    if row['where'] == 'wishlist':
        row['list_id'] = row.get('list_id') or 'default'
        if not str(row['list_id']).startswith('new-bl:'):
            _require_wishlist(db, row['list_id'])
        elif row['list_id'] != original.get('list_id'):
            raise ValueError('Choose an existing wishlist')
    if unknown and row['decision'] == 'fetch' and not (row['offers']['fetch'] or {}).get('available'):
        raise ValueError((row['offers']['fetch'] or {}).get('why') or f'{row["number"]} cannot be fetched from Rebrickable')
    return row


def _merges_in_stock(row):
    return row['where'] != 'wishlist' and row['kind'] not in ('set', 'minifigure')


def _merge_key(row):
    return (row['item_id'], None if row.get('color_id') in ('', None) else row['color_id'],
            row.get('condition') or None, row.get('lot_id') or None, row.get('storage_id') or None)


MAX_CLONES_PER_SOURCE = 100
MAX_CLONES = 500


def _pair_edits(proposal, edits):
    """Pair each edit with its receipt identity and proposal row in the order of `edits`: edits with `clone_of` clone a known part row."""
    if not isinstance(edits, list) or len(edits) > len(proposal) + MAX_CLONES:
        raise ValueError('Review the items before adding')
    pairs, next_index, clones, total_clones = [], 0, {}, 0
    for edit in edits:
        if not isinstance(edit, dict):
            raise ValueError('Review the items before adding')
        if 'clone_of' in edit:
            source = edit['clone_of']
            if isinstance(source, bool) or not isinstance(source, int) or not 0 <= source < len(proposal):
                raise ValueError('Review the items before adding')
            original = proposal[source]
            if original.get('kind') != 'part' or original.get('unknown') or original.get('from_set'):
                raise ValueError('Review the items before adding')
            clones[source] = clones.get(source, 0) + 1
            total_clones += 1
            if clones[source] > MAX_CLONES_PER_SOURCE or total_clones > MAX_CLONES:
                raise ValueError('Review the items before adding')
            # The client only appends new clones at the end of a source's clone group, so this is stable across retries.
            receipt_index = len(proposal) + source * (MAX_CLONES_PER_SOURCE + 1) + clones[source]
            pairs.append((receipt_index, original, edit))
        else:
            if next_index >= len(proposal):
                raise ValueError('Review the items before adding')
            pairs.append((next_index, proposal[next_index], edit))
            next_index += 1
    if next_index != len(proposal):
        raise ValueError('Review the items before adding')
    return pairs


def validate_edits(db, proposal, edits, *, batch=None):
    """The review rows as the person edited them, validated against the proposal (identity never comes from the edit). New checks go
    into `_edited_row`, not back into this body."""
    pairs = _pair_edits(proposal, edits)
    result, wishes, owned, merged, merging_items, saved_merged, booklets = [], set(), set(), set(), set(), set(), set()
    saved = {r['index']: r for r in receipts(db, batch)} if batch else {}
    for receipt in saved.values():
        after = (receipt.get('stock') or {}).get('after')
        if after and receipt.get('where') != 'wishlist' and after.get('kind') not in ('set', 'minifigure'):
            merged.add(_merge_key(after))
            saved_merged.add((after['item_id'], after['color_id']))
    for index, (receipt_index, original, edit) in enumerate(pairs):
        if receipt_index in saved:
            row = dict(original)
            row.pop('_receipt_index', None)
            if receipt_index != index:
                row['_receipt_index'] = receipt_index
            if row.get('booklet'):
                booklets.add(row['booklet'])
            result.append(row)
            continue
        row = _edited_row(db, original, edit)
        row.pop('_merge_ok', None)
        row.pop('_receipt_index', None)
        if receipt_index != index:
            row['_receipt_index'] = receipt_index
        if row.get('unknown'):
            result.append(row)
            continue
        if row.get('booklet') and row['decision'] != 'skip':      # a second line of a booklet yet to be created adds to the first one's item (#1788)
            if row['booklet'] in booklets:
                row['decision'] = 'another'
            booklets.add(row['booklet'])
        if row.get('from_set') or row.get('booklet'):     # the item does not exist yet: nothing to be a duplicate of (#382)
            result.append(row)
            continue
        current = decorate(db, row)
        if _merges_in_stock(row):
            key = _merge_key(row)
            item_colour = (row['item_id'], row['color_id'])
            if key in merged:
                row['_merge_ok'] = True
            elif item_colour in saved_merged:
                if row['decision'] != 'skip':
                    row['_merge_ok'] = True
            else:
                if (current['owned'] or current['wished']) and row['decision'] not in ('another', 'skip'):
                    raise ValueError('Already owned or wished · choose add to what you have or skip')
                if row['decision'] != 'skip' and item_colour in merging_items:
                    row['_merge_ok'] = True
            if row['decision'] != 'skip':
                merged.add(key)
                merging_items.add(item_colour)
            result.append(row)
            continue
        key = row['item_id'], row['color_id'], row.get('list_id') if row['where'] == 'wishlist' else None
        duplicate = current['owned'] or current['wished'] or key in wishes or key in owned
        if duplicate and row['decision'] not in ('another', 'skip'):
            raise ValueError('Already owned or wished · choose add to the wished quantity or skip' if row['where'] == 'wishlist'
                             else 'Already owned or wished · choose add another copy or skip')
        if row['decision'] != 'skip':
            (wishes if row['where'] == 'wishlist' else owned).add(key)
        result.append(row)
    return result


# ---------- one purchase for a batch ----------
# `bought` says what the whole batch was bought as: loose parts and figures go into one lot, set copies share the price.

def _require_lot(db, lot_id):
    if not db.execute('SELECT 1 FROM main.lot WHERE id=? AND archived_at IS NULL', (lot_id,)).fetchone():
        raise ValueError('Choose an active lot')


def _saved_lot(db, saved):
    """The lot the saved rows of a batch went into as one purchase; an undone row does not count."""
    return next((r['bought_lot'] for r in saved if r.get('bought_lot') and not undoing.is_undone(db, r['event_id'])), None)


def _purchase(db, bought):
    from . import collection                                              # collection imports this module
    return collection.purchase_details(db, **{k: bought.get(k) for k in ('price', 'currency', 'date', 'place_id', 'storage_id')})


def _saved_shares(saved, details):
    """The price shares the saved receipts of a batch hold; refused when the price given now no longer fits them."""
    earlier = [r['bought'] for r in saved if (r.get('bought') or {}).get('prices')]
    if not earlier:
        if details['purchase_price'] is not None and any(r['kind'] == 'set' for r in saved):
            raise ValueError('Sets of this batch are saved without a price · leave out the price')
        return []
    if details['purchase_price'] is None:
        raise ValueError('Sets of this batch are saved with a price · give the price again')
    if any(b['purchase_currency'] != details['purchase_currency'] for b in earlier):
        raise ValueError(f'Sets of this batch are saved in {earlier[0]["purchase_currency"]} · use that currency')
    shares = [share for b in earlier for share in b['prices']]
    if sum(map(Decimal, shares)) > Decimal(details['purchase_price']):
        raise ValueError('The price is less than the saved sets of this batch hold · check the price')
    return shares


def _left(price, shared):
    """`(places, units)`: what is left of the price after the saved shares, in cents or finer."""
    places = max(2, *(-Decimal(x).as_tuple().exponent for x in (price, *shared)))
    units = lambda text: int(Decimal(text).scaleb(places))
    return places, units(price) - sum(map(units, shared))


def _split(price, shared, copies_left, count):
    """The shares of the next `count` copies of `copies_left`, in exact units, each rounded up: together they end at the price."""
    (places, left), shares = _left(price, shared), []
    for _ in range(count):
        share = -(-left // copies_left)
        left, copies_left = left - share, copies_left - 1
        shares.append(format(Decimal(share).scaleb(-places), 'f'))
    return shares


def _set_details(db, rows, index, bought, batch):
    """The purchase details of one set row, read inside its transaction."""
    details = _purchase(db, bought)
    saved = receipts(db, batch)
    shared = _saved_shares(saved, details)
    price, prices = details.pop('purchase_price'), None
    if price is not None:
        done = {r['index'] for r in saved}
        copies_left = sum(row['quantity'] for i, row in enumerate(rows[index:], index)
                          if row['decision'] != 'skip' and row.get('_receipt_index', i) not in done)
        prices = _split(price, shared, copies_left, rows[index]['quantity'])
    return dict(details, prices=prices)


def _batch_lot(db, bought, batch, via, actor):
    """`(lot id, the same id when this row made it else None)`, inside the row's transaction."""
    lot_id = bought['lot'] if bought['lot'] != 'new' else _saved_lot(db, receipts(db, batch))
    if lot_id is not None:
        _require_lot(db, lot_id)
        return lot_id, None
    from . import collection                                              # collection imports this module
    lot_id, (_, _, made) = collection.insert_lot(db, **{k: bought.get(k) for k in ('name', 'price', 'currency', 'date', 'place_id', 'storage_id')})
    audit(db, 'lot:' + lot_id, 'created', None, made[0], via=via, actor=actor)
    return lot_id, lot_id


def validate_bought(db, rows, bought, *, batch=None):
    """Refuse a `bought` that does not fit the reviewed rows, before anything is written. A saved row counts as its receipt says."""
    saved = receipts(db, batch) if batch else []
    if bought is None and not any((r.get('bought') or r.get('bought_lot')) and not undoing.is_undone(db, r['event_id']) for r in saved):
        return
    if bought is not None and not (isinstance(bought, dict) and all(isinstance(bought.get(k), (str, type(None)))
                                                                   for k in ('lot', 'name', 'date', 'place_id', 'storage_id'))):
        raise ValueError('Choose what the batch was bought as')
    by_index = {r['index']: r for r in saved}
    counted = [(row, by_index.get(row.get('_receipt_index', i))) for i, row in enumerate(rows) if row['decision'] != 'skip']
    if all(receipt for _, receipt in counted):                           # a repeated request: the saved receipts are the answer
        return
    if bought is None:                                                   # the rest would be saved without what the first rows have
        raise ValueError('Items of this batch are saved as bought together · keep the purchase details')
    found = [receipt or row for row, receipt in counted]
    if any(r['where'] == 'wishlist' for r in found):
        raise ValueError('A wish is not bought yet · leave out the purchase details')
    sets = [r['kind'] == 'set' for r in found]
    if all(sets):
        if bought.get('lot') is not None:
            raise ValueError('A set is never in a lot · leave out the lot')
        details = _purchase(db, bought)
        shared, price = _saved_shares(saved, details), details['purchase_price']
        copies_left = sum(row['quantity'] for row, receipt in counted if not receipt)
        places, left = _left(price, shared) if price is not None else (2, 0)
        if price is not None and Decimal(price) > 0 and left < copies_left * 10 ** (places - 2):      # under a cent for each copy
            raise ValueError('The price is too small to split over these sets · check the price')
    elif any(sets):
        raise ValueError('Sets cannot be bought together with other items · add them separately')
    else:
        _validate_lot(db, bought, saved)


def _validate_lot(db, bought, saved):
    lot_id = bought.get('lot')
    if lot_id is None:
        raise ValueError('Choose a lot for these items')
    live = [r for r in saved if not undoing.is_undone(db, r['event_id'])]
    earlier = _saved_lot(db, live)
    made = any(r.get('created_lot') == earlier for r in saved)           # 'new' means the lot this batch made, never one that was chosen
    if live and (earlier is None or lot_id not in (earlier, 'new' if made else earlier)):
        raise ValueError('Items of this batch are saved in another lot or in none · choose the same as before')
    if lot_id != 'new' or earlier:
        _require_lot(db, earlier or lot_id)
    else:
        from . import collection                                          # collection imports this module
        collection.lot_name(bought.get('name'))
        _purchase(db, bought)


def _bought_row(db, rows, index, bought, batch, via, actor):
    """The row to write: with the batch's lot, or with its set copies' purchase details. Neither is ever taken from the client."""
    row = {k: v for k, v in rows[index].items() if k not in ('bought', '_bought_lot', '_created_lot')}
    if bought is None:
        return row
    if row['kind'] == 'set':
        row['bought'] = _set_details(db, rows, index, bought, batch)
    else:
        row['lot_id'], row['_created_lot'] = _batch_lot(db, bought, batch, via, actor)
        row['_bought_lot'] = row['lot_id']
    return row


def _write_purchase(db, copy_id, details, number, via, actor):
    """The purchase columns of one new copy, with an event of their own (the copy's 'add' event is written before them)."""
    price = details['prices'][number] if details['prices'] else None
    values = dict(storage_id=details['storage_id'], place_id=details['place_id'], purchase_date=details['purchase_date'],
                  purchase_price=price, purchase_currency=details['purchase_currency'] if price is not None else None)
    if all(v is None for v in values.values()):
        return
    db.execute('UPDATE main.copy SET ' + ','.join(f'{k}=?' for k in values) + ' WHERE id=?', (*values.values(), copy_id))
    audit(db, 'copy:' + copy_id, 'purchase', None, values, via=via, actor=actor)


def _live_details(db, details):
    """Purchase details without a storage or place archived since they were given (a fetch runs later)."""
    gone = {key: None for key, table in (('storage_id', 'storage'), ('place_id', 'place'))
            if details[key] is not None and not db.execute(f'SELECT 1 FROM main.{table} WHERE id=? AND archived_at IS NULL', (details[key],)).fetchone()}
    return {**details, **gone}


def _archive_made_lot(db, event, batch, stamp, via, actor):
    """A lot a batch made goes once the row that made it is undone and no live stock is in it. A lot edited since then stays."""
    for maker in [r for r in receipts(db, batch) if r.get('created_lot')]:
        if not (maker['event_id'] == event['id'] or undoing.is_undone(db, maker['event_id'])):
            continue
        lot_id = maker['created_lot']
        done = db.execute('''UPDATE main.lot SET archived_at=?, updated_at=? WHERE id=? AND archived_at IS NULL AND updated_at=created_at
                             AND NOT EXISTS(SELECT 1 FROM main.stock WHERE lot_id=? AND archived_at IS NULL)''', (stamp, stamp, lot_id, lot_id))
        if done.rowcount:
            audit(db, 'lot:' + lot_id, 'archived_at', None, stamp, via=via, actor=actor)


# ---------- receipts ----------

def _receipt_events(db, batch):
    return db.execute("SELECT id, new_value FROM main.event WHERE entity_kind='add' AND field='receipt' AND entity_id=? ORDER BY id", (batch,)).fetchall()


def receipts(db, batch):
    """The saved receipts of a batch, in review order, each with the `event_id` that undoes it."""
    return sorted(({**json.loads(r['new_value']), 'event_id': r['id']} for r in _receipt_events(db, batch)), key=lambda r: r['index'])


def _event(db, entity, field, old, new, via, actor):
    return audit_returning_id(db, entity, field, old, new, via=via, actor=actor)


def _unidentified_item(db, kind, number, via, actor):
    """A local item of `kind` named as typed (design 6.5); the typed number is a `to_check` BrickLink link. The same typed number gives
    the same item again."""
    letter = items.type_of_kind(kind)
    found = db.execute("""SELECT i.id FROM main.item i JOIN main.item_link l ON l.item_id=i.id
                          WHERE i.origin='local' AND i.born_key IS NULL AND i.merged_into IS NULL AND i.kind=? AND l.provider='bricklink'
                          AND l.provider_kind=? AND l.provider_key=? AND l.status='to_check' ORDER BY i.id""", (kind, letter, number)).fetchone()
    if found:
        return found[0]
    events = Events(db, via, actor)
    new = fetched.create_local_item(db, kind=kind, born_provider=None, born_namespace=None, born_key=None, name=number, kind_source='manual', events=events)
    fetched.add_item_link(db, new, provider='bricklink', provider_kind=letter, provider_key=number, status='to_check', method='typed',
                          origin='user', events=events)
    return new


BOX_CHECKS = 20                                    # BrickLink lookups one review makes (spacing 1 s each); the rest show as unchecked
BARCODE_LOOKUPS = 20                               # new Brickset lookups one review makes; stored answers do not count


def _barcode_failure(error):
    """`(message, asked, stop)` for a failed Brickset barcode lookup: `asked` when a request may have gone out, `stop` when the next barcode would
    fail the same way (no answer at all, or a refused key). Never exposes `str(error)` of an unexpected fault."""
    from .sources.base import KeyRejected, SourceDisabled, SourceNotConfigured, SourceUnreachable, WaitingForBudget
    if isinstance(error, SourceNotConfigured):
        return 'A barcode needs a Brickset key · add one in Tools & Admin, or use the set number', False, False
    if isinstance(error, SourceDisabled):
        return 'Brickset is turned off · use the set number', False, False
    if isinstance(error, WaitingForBudget):
        return error.paused('Brickset'), False, False
    if isinstance(error, SourceUnreachable):
        return error.cause + ' · review again, or use the set number', True, True
    if isinstance(error, KeyRejected):
        return 'Brickset refused the key · check it in Tools & Admin', True, True
    return 'Brickset gave no usable answer · review again, or use the set number', True, False


class _BarcodeUnresolved(ValueError):
    """A barcode that gave no set number: the message for the row's `reason`, the row's barcode `state` and, once checked, the `code`."""

    def __init__(self, message, state, code=None):
        super().__init__(message)
        self.state, self.code = state, code


def _barcode_failure_state(error):
    """The row state of a failed Brickset barcode lookup, beside `_barcode_failure`'s message. An unusable answer counts as `unreachable`."""
    from .sources.base import KeyRejected, SourceDisabled, SourceNotConfigured, WaitingForBudget
    for kind, state in ((SourceNotConfigured, 'key'), (SourceDisabled, 'off'), (WaitingForBudget, 'limit'), (KeyRejected, 'refused')):
        if isinstance(error, kind):
            return state
    return 'unreachable'


def _barcode_detail(db, error):
    """The `barcode` value of an unresolved row: `{state}`, and for `several` the sets of the stored reply."""
    if error.state != 'several':
        return dict(state=error.state)
    from .sources import brickset
    sets = brickset.stored_barcode_sets(db, error.code)
    for option in sets:                                               # the catalogue's picture: the page loads none from Brickset
        item_id = brickset.linked_item(db, option['number'])
        if item_id is None:
            try:
                item_id, _ = _identify(db, dict(kind='set', number=option['number']))
            except ValueError:                                        # one odd number must not refuse the whole review
                item_id = None
        shown = decorate(db, dict(item_id=item_id, kind='set')) if item_id is not None else {}
        option.update(number=shown.get('number') or option['number'], image=shown.get('image'))      # Choose sends this number
    return dict(state=error.state, sets=sets)


def _barcode_number(db, code, lookups):
    """The set number for a pasted EAN or UPC barcode, or a `_BarcodeUnresolved` explaining why it could not be resolved."""
    from .sources import brickset
    try:
        code = brickset.barcode(code)                                 # check digit first, before touching the source client
    except ValueError as error:
        raise _BarcodeUnresolved(brickset.BARCODE_ERROR, 'check') from error
    asking = False
    try:
        answer = brickset.stored_barcode(db, code)                    # before the client: a wrong budget setting must not hide it
        if answer is None:
            if lookups['stopped'] or lookups['asked'] >= BARCODE_LOOKUPS:
                raise _BarcodeUnresolved('Not looked up yet · review again', 'later')
            try:
                client = brickset.Brickset(db)
            except SourceError:
                raise _BarcodeUnresolved('The daily limit for Brickset is not valid · check BW_BRICKSET_DAILY_BUDGET, or use the set number',
                                         'limit') from None
            asking = True
            answer = client.by_barcode(code)
            lookups['asked'] += 1
    except SourceError as error:
        message, asked, stop = _barcode_failure(error)
        lookups['asked'] += asked
        lookups['stopped'] = lookups['stopped'] or stop
        raise _BarcodeUnresolved(message, _barcode_failure_state(error)) from None
    except (OSError, sqlite3.Error):                                  # this server's fault: network errors arrive as SourceUnreachable
        lookups['asked'] += asking                                    # a request may have gone out
        raise _BarcodeUnresolved('The barcode could not be looked up because of an error on this server · review again, or use the set number',
                                 'error') from None
    state, number = answer
    if state == 'none':
        raise _BarcodeUnresolved('Brickset knows no set with this barcode · use the set number', 'none')
    if state == 'several':
        raise _BarcodeUnresolved('Brickset names several sets for this barcode · use the set number', 'several', code)
    return number


def _bricklink_box(db, kind, number):
    """`(state, name)` of a set's box or instructions at BrickLink (#382): one lookup, made at the review and never at confirm (no HTTP in the
    write transaction). `known` with BrickLink's name, `unknown` when BrickLink does not
    list it, `unchecked` (no name) with no key, a disabled source, a used-up budget or any other failure: the check never blocks an add.
    Instructions the loaded BrickLink item list names are `known` from it, with no request (#1788)."""
    from . import workbench                                               # workbench imports this module
    from .sources.bricklink import BrickLink
    try:
        if kind == 'instructions':
            listed, _ = workbench.booklet_item(db, number)
            if isinstance(listed, tuple) and listed[1] == number:
                return 'known', listed[2]
        return 'known', BrickLink(db).item_name(items.type_of_kind(kind), number)
    except NotFoundAtSource:
        return 'unknown', None
    except (SourceError, Store4Error, ValueError, OSError, sqlite3.Error):        # a locked database or a dead network never blocks the add
        return 'unchecked', None


def _box_item(db, kind, set_id, via, actor, checked=('unchecked', None)):
    """`(item id, created)` of the box or instructions item of a set (#382): the existing one, else a new local item named as the set, or as BrickLink named it when the review (`checked`) found it. It is
    BrickLink-born with the set's number, as every other BrickLink-only box or booklet is (the Workbench booklets, order lines), so booklet files
    and order lines find it by that number; its link is inferred (the number rule), or `to_check` when the review found that BrickLink does not list it."""
    parent = lookup(db, set_id)
    if parent is None or not parent['number'] or custom_items.is_custom(db, parent['item_id']):
        raise ValueError('Choose a set from the catalogue')
    existing = _existing_from_set(db, kind, parent['number'])
    if existing is not None:
        return existing, False
    events = Events(db, via, actor)
    letter = items.type_of_kind(kind)
    state, name = checked                                            # what the review found at BrickLink: its name, or the link to check when it does not know the box
    new = fetched.create_local_item(db, kind=kind, born_provider='bricklink', born_namespace=letter, born_key=parent['number'], name=name or parent['name'],
                                    kind_source='bricklink', events=events)
    fetched.add_item_link(db, new, provider='bricklink', provider_kind=letter, provider_key=parent['number'],
                          status='to_check' if state == 'unknown' else 'inferred', method='set_number', origin='user', events=events)
    return new, True


def _listed_booklet_item(db, number, via, actor):
    """`(item id, created)` of a booklet the review found in the BrickLink item list (#1788): the number is looked up again here, so an item
    made since the review is used, and a new one is made as `workbench.booklets` makes it."""
    from . import workbench                                               # workbench imports this module
    existing = _existing_from_set(db, 'instructions', number)
    if existing is not None:
        return existing, False
    found, _ = workbench.booklet_item(db, number)
    if found is None:
        raise ValueError(f'{number} is not in the BrickLink item list any more · review again')
    if not isinstance(found, tuple):
        return found, False
    return workbench.create_booklet(db, found[1], found[2], events=Events(db, via, actor)), True


def _add_copy(db, row, via, actor):
    """One copy of a set with design 4.3's preselection; a set with no part list at all gets a copy with `inventory_source='none'`.
    A custom set's copy is built from its own list by `copies.create_copy_in`."""
    choice = copies.part_list_choices(db, row['item_id'])['preselected']
    if row.get('part_list_choice'):                                 # the review's picker (design 4.3); absent: the preselection
        choice = part_list_read.parse_choice(row['part_list_choice'])
    if 'custom_version' in row:                                    # only the import sets it; None: a copy without a parts list
        choice = {'custom_version': row['custom_version']}
    condition, completeness = row['condition'], row['completeness'] or None
    if choice is not None or custom_items.is_custom(db, row['item_id']):
        receipt = copies.create_copy_in(db, row['item_id'], choice, via=via, actor=actor, condition=condition, completeness=completeness, note=row.get('note'))
        return receipt['copy']['id'], receipt.get('pending')
    copy_id, stamp = str(uuid.uuid4()), now()
    db.execute("""INSERT INTO main.copy(id, item_id, inventory_source, condition, completeness, completeness_source, note, created_at, updated_at, added_via)
                  VALUES(?, ?, 'none', ?, ?, ?, ?, ?, ?, ?)""", (copy_id, row['item_id'], condition, completeness, 'manual' if completeness else None,
                                                                row.get('note'), stamp, stamp, origins.current()))
    Events(db, via, actor).write('copy', copy_id, 'add', new={'copy': {'id': copy_id, 'item_id': row['item_id'], 'inventory_source': 'none',
                                                                         'condition': condition, 'completeness': completeness, 'note': row.get('note')},
                                                              'figures': [], 'parts': {'columns': copies.PART_COLUMNS, 'rows': []}})
    return copy_id, None


def _add_wish(db, row, receipt, via, actor):
    target = row.get('list_id') or 'default'
    if target.startswith('new-bl:'):
        wanted = target.split(':', 1)[1]
        found = db.execute('SELECT id FROM main.wishlist WHERE bricklink_id=? AND archived_at IS NULL', (wanted,)).fetchone()
        if found:
            target = found[0]
        else:
            target, stamp = uuid.uuid4().hex, now()
            db.execute('INSERT INTO main.wishlist(id, name, bricklink_id, created_at) VALUES(?, ?, ?, ?)', (target, 'BrickLink ' + wanted, wanted, stamp))
            audit(db, 'wishlist:' + target, 'created', None, dict(db.execute('SELECT * FROM main.wishlist WHERE id=?', (target,)).fetchone()), via=via, actor=actor)
            receipt['created_wishlist'] = target
    _require_wishlist(db, target)
    old = db.execute('SELECT * FROM main.wish WHERE wishlist_id=? AND item_id=? AND color_key=coalesce(?, 0) AND archived_at IS NULL',
                     (target, row['item_id'], row['color_id'])).fetchone()
    if old and row['decision'] != 'another':
        raise ValueError('Already on Wishlist · choose add to the wished quantity or skip')
    stamp = now()
    if old:
        before = dict(old)
        condition = old['condition'] if old['condition'] == row['condition'] else 'any'
        db.execute('''UPDATE main.wish SET quantity=?, condition=?, updated_at=?, note=?, max_price=?, max_price_currency=? WHERE id=?''',
                   (old['quantity'] + row['quantity'], condition, stamp, row.get('note') if row.get('note') is not None else old['note'],
                    row.get('max_price') if row.get('max_price') is not None else old['max_price'],
                    row.get('max_price_currency') if row.get('max_price') is not None else old['max_price_currency'], old['id']))
        wish_id = old['id']
    else:
        before, wish_id = None, uuid.uuid4().hex
        db.execute('''INSERT INTO main.wish(id, wishlist_id, kind, item_id, color_id, quantity, condition, max_price, max_price_currency,
                      note, added_at, updated_at, added_via) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                   (wish_id, target, row['kind'], row['item_id'], row['color_id'], row['quantity'], row['condition'], row.get('max_price'),
                    row.get('max_price_currency') if row.get('max_price') is not None else None, row.get('note'), stamp, stamp,
                    origins.current()))
    after = dict(db.execute('SELECT * FROM main.wish WHERE id=?', (wish_id,)).fetchone())
    audit(db, 'wish:' + wish_id, 'added', before, after, via=via, actor=actor)
    receipt['wish'] = dict(id=wish_id, created=before is None, before=before, after=after)


def confirm(db, rows, *, batch, via=None, actor=None, photo=None, keep_photo=False, find_instructions=False, origin=None, bought=None):
    """Write the reviewed rows, one transaction each, and return their receipts (a row already saved under this batch returns its
    saved receipt, so a lost response never doubles a row). A row that fails stops the batch; rows before it stay saved.
    `photo` is the picture a photo-mode Add recognised; it is kept as the new item's own photo only with `keep_photo`.
    `bought` is what the whole batch was bought as (`validate_bought`): `{lot, name, price, currency, date, place_id, storage_id}`."""
    if via is None:
        from .admin import origin as _origin
        via, actor = _origin()
    require_catalogue(db)
    validate_bought(db, rows, bought, batch=batch)
    pipeline, result = Pipeline(db), []
    with origins.adding(origin) if origin is not None else nullcontext():
        try:
            for index, row in enumerate(rows):
                if row['decision'] == 'skip':
                    continue
                receipt_index = row.get('_receipt_index', index)
                with transaction(db):
                    saved = next((r for r in receipts(db, batch) if r['index'] == receipt_index), None)
                    if saved:
                        result.append(saved)
                        continue
                    try:
                        written = _bought_row(db, rows, index, bought, batch, via, actor)
                        result.append(_confirm_row(db, pipeline, written, batch, receipt_index, via, actor, photo if keep_photo else None, find_instructions))
                    except Store4Error as error:
                        raise errors.ValidationFailed(str(error)) from None
        finally:
            # #217: the pictures the new copies' parts and figures lack, also for the rows saved before one that failed. On the web this
            # runs after each row committed; the API's `writes.execute` holds one transaction around the call, so there it is part of it
            # (a dry run or a later error rolls the jobs back with the rows).
            pictures.queue_for_copies(db, [c for r in result for c in r.get('copies') or []], via=via, actor=actor)
    return result


def _add_copies(db, row, receipt, via, actor):
    # The single place for the copy loop of an Add row (confirm and a settled fetch): use it, do not write a copy.
    for number in range(row['quantity']):
        copy_id, waiting = _add_copy(db, row, via, actor)
        if row.get('bought'):
            _write_purchase(db, copy_id, row['bought'], number, via, actor)       # before the guard, so Undo compares with it
        receipt['copies'].append(copy_id)
        receipt['guards'][copy_id] = dict(db.execute('SELECT * FROM main.copy WHERE id=?', (copy_id,)).fetchone())
        if waiting:
            receipt['pending'].append(dict(waiting, copy_id=copy_id))


def _queue_instructions(db, into, item_id, via, actor):
    # The single place for the queue_find call of an Add receipt: use it, do not write a copy.
    if custom_items.is_custom(db, item_id):                              # nothing to find: the Add must not fail over the ticked box
        into['instruction_jobs'] = []
        return
    from .instructions import queue_find
    into['instruction_jobs'] = queue_find(db, [item_id], via=via, actor=actor)


def _queue_model(db, item_id, via, actor):
    # The single place for the model_fetch.queue call of an Add row: use it, do not write a copy.
    from . import model_fetch
    try:
        with identity.savepoint(db, 'omr_queue'):
            model_fetch.queue(db, [item_id], download=True, via=via, actor=actor)
    except Exception:
        pass


def queue_models(db, copy_ids, via, actor, wish_item_ids=()):
    """Ask for the 3D models of the sets that an import or a pull took in (#1763). Call it after `pipeline.queue_new_items`,
    which queues no normal import for an item that already has a job of any kind. `wish_item_ids` are the items of the new wishes only
    (#1859), of which the sets are queued; a wish that existed before is not queued here."""
    rows = db.execute("""SELECT item_id FROM main.copy WHERE id IN (SELECT value FROM json_each(?))
                         UNION SELECT id FROM main.item WHERE kind='set' AND id IN (SELECT value FROM json_each(?)) ORDER BY item_id""",
                      (json.dumps(list(copy_ids)), json.dumps(list(wish_item_ids))))
    for (item_id,) in rows.fetchall():
        _queue_model(db, item_id, via, actor)


def _remember_choice(db, row, via, actor):
    # The single place for "use this for new copies of this set": use it, do not write a copy.
    if row.get('use_for_new') and row.get('part_list_choice') not in (None, 'rebrickable_api'):
        picked = part_list_read.parse_choice(row['part_list_choice'])
        newest = any(v['is_latest'] and v['version'] == picked.get('version') for v in copies.part_list_choices(db, row['item_id'])['rebrickable'])
        copies.remember_part_list_preference_in(db, row['item_id'], {'source': picked['source'], 'version': None if newest else picked.get('version')},
                                           via=via, actor=actor)


def _queue_fetch(db, row, receipt, via, actor):
    # The single place for the fetch decision of an unknown set: use it, do not write a copy. Returns the saved receipt.
    job, created = jobs.queue_in(db, 'rebrickable_set', payload=row['number'], via=via, actor=actor)
    ask = {k: row.get(k) for k in ASK_KEYS}
    if origins.current() != origins.HAND:
        ask['origin'] = origins.current()
    if row.get('bought'):
        ask['bought'] = row['bought']
    receipt.update(fetch_job=job, name=row['number'], label=row['number'], job_reused=not created,
                   ask=ask)            # what to create when the job is done (`settle_fetches`)
    return _save_receipt(db, receipt, via, actor)


def _confirm_row(db, pipeline, row, batch, index, via, actor, photo=None, find_instructions=False):
    # New branches go into its helpers, not back into this body.
    receipt = dict(batch=batch, index=index, item_id=row.get('item_id'), kind=row['kind'], where=row['where'], quantity=row['quantity'],
                   copies=[], guards={}, stock=None, wish=None, created_wishlist=None, created_lot=row.get('_created_lot'), created_item=None,
                   fetch_job=None, job_id=None, pending=[], photos=[])
    if row.get('bought'):
        receipt['bought'] = row['bought']
    if row.get('_bought_lot'):
        receipt['bought_lot'] = row['_bought_lot']
    if find_instructions and row['kind'] == 'set':
        receipt['find_instructions'] = True
    if row.get('unknown'):
        if row['decision'] == 'fetch':
            return _queue_fetch(db, row, receipt, via, actor)
        row = {**row, 'item_id': _unidentified_item(db, row['kind'], row['number'], via, actor)}
        receipt.update(item_id=row['item_id'], created_item=row['item_id'])
    elif row.get('booklet') or row.get('from_set'):
        if row.get('booklet'):
            made, created = _listed_booklet_item(db, row['booklet'], via, actor)
        else:
            made, created = _box_item(db, row['kind'], row['from_set'], via, actor, (row.get('bricklink') or 'unchecked', row.get('bricklink_name')))
        row = {**row, 'item_id': made}
        receipt.update(item_id=made, created_item=made if created else None)       # an item that was there already is checked like any owned one
    items.ensure(db, row['item_id'])
    live = decorate(db, row)
    merge_ok = row.get('_merge_ok') is True and _merges_in_stock({**row, 'kind': live['kind']})
    if not receipt['created_item'] and row['decision'] != 'another' and not merge_ok and (live['owned'] or live['wished']):
        raise ValueError('Already on Wishlist · choose add to the wished quantity or skip' if row['where'] == 'wishlist' and live['wished']
                         else 'Already owned · review again')
    receipt.update(name=live['name'], label=live['label'])
    if row['where'] == 'wishlist':
        _add_wish(db, {**row, 'kind': live['kind']}, receipt, via, actor)
    elif live['kind'] == 'set':
        _remember_choice(db, row, via, actor)
        _add_copies(db, row, receipt, via, actor)
    else:
        receipt['stock'] = stock.add_loose(db, item_id=row['item_id'], color_id=row['color_id'], quantity=row['quantity'], condition=row['condition'],
                                           lot_id=row.get('lot_id'), storage_id=row.get('storage_id'), note=row.get('note'), via=via, actor=actor)
    if photo and row['where'] != 'wishlist' and (receipt['stock'] or receipt['copies']):
        from . import part_inventory
        from .media import media_root
        receipt['photos'].append(part_inventory.keep_photo(db, media_root(db), row['item_id'], row['color_id'], photo,
                                                           stock_id=(receipt['stock'] or {}).get('id'), copy_id=receipt['copies'][0] if receipt['copies'] else None))
    receipt['job_id'] = pipeline.queue_steps(row['item_id'], via=via, actor=actor)
    if live['kind'] == 'set' and (row['where'] != 'wishlist' or (receipt.get('wish') or {}).get('created')):
        _queue_model(db, row['item_id'], via, actor)
    return _save_receipt(db, receipt, via, actor)


def _save_receipt(db, receipt, via, actor):
    if receipt.get('find_instructions') and receipt.get('item_id'):
        _queue_instructions(db, receipt, receipt['item_id'], via, actor)
    event = _event(db, 'add:' + receipt['batch'], 'receipt', None, receipt, via, actor)
    return {**receipt, 'event_id': event}


# ---------- one row, reviewed and confirmed in one call ----------

class Skipped(Exception):
    """`decision=skip` on something already owned or wished: the client asked for the skip, so it is an answer (200), not an error."""

    def __init__(self, item_id):
        self.item_id = item_id


def add_rows(db, item_id, color_id, where, *, quantity=1, condition=None, note=None, list_id=None, max_price=None, completeness=None, decision=None,
             storage_id=None, lot_id=None):
    """Add one reviewed row through the Add flow and return its receipt. `decision` is the API's: `skip` on something already owned or wished
    raises `Skipped` (nothing is written; the view answers `200`), `another` adds anyway; none adds only what is new. The failures of the review
    are `422`, a duplicate `409`."""
    row = {'item_id': item_id, 'color_id': color_id, 'quantity': quantity, 'condition': condition or ('any' if where == 'wishlist' else 'used'),
           'note': note, 'max_price': max_price}
    proposal = resolve(db, [row], where, list_id=list_id or 'default')
    if proposal['unresolved']:
        raise errors.ValidationFailed(proposal['unresolved'][0]['reason'])
    shown = proposal['items'][0]
    if decision == 'skip':
        if shown['owned'] or shown['wished']:
            raise Skipped(item_id)
        decision = 'another'
    edit = {k: v for k, v in {'quantity': quantity, 'completeness': completeness, 'decision': decision or '', 'storage_id': storage_id, 'lot_id': lot_id,
                              'note': note, 'list_id': list_id}.items() if v is not None}
    try:
        rows = validate_edits(db, proposal['items'], [edit])
    except errors.BrickWorkError:
        raise
    except ValueError as error:
        if str(error).startswith(('Already owned', 'Already on')):
            raise errors.Conflict(str(error)) from None
        raise
    made = confirm(db, rows, batch=uuid.uuid4().hex)
    if not made:
        raise errors.ValidationFailed('Nothing was added')
    return made[0]


# ---------- Fetch from Rebrickable: the copies its receipt asked for (M.8f) ----------

UNSETTLED = f"""FROM main.event e WHERE e.entity_kind='add' AND e.field='receipt' AND json_extract(e.new_value, '$.fetch_job') IS NOT NULL
    AND NOT {undoing.undone_sql('e')}
    AND NOT EXISTS(SELECT 1 FROM main.event f WHERE f.entity_kind='add' AND f.entity_id=e.entity_id AND f.field IN ('fetched', 'fetch_failed')
                   AND json_extract(f.new_value, '$.receipt')=e.id)"""


def has_unsettled_fetches(db):
    """A fetch job of an Add receipt is done (or finally failed) and the receipt has not been settled yet: the next drain settles it."""
    return any(_settleable(db, r) for r in db.execute(f'SELECT e.id, e.new_value {UNSETTLED}'))


def _settleable(db, event):
    job = db.execute('SELECT state, item_id FROM main.job WHERE id=?', (json.loads(event['new_value'])['fetch_job'],)).fetchone()
    return job is not None and job['state'] == 'done' and job['item_id'] is not None


def settle_fetches(db, *, via=None, actor=None):
    """Create what the receipts of a finished `rebrickable_set` job asked for, once each: the quantity of copies of the fetched set (with
    the latest Rebrickable list, the same preselection as any Add), or its wish, and the set's own pipeline job. Each is one
    `add:fetched` event, undoable like the receipt's rows; rows that cannot be made are recorded as `add:fetch_failed` and not tried
    again. A job that failed leaves its receipt with nothing to create (the job view says so; Retry queues the job again and a later
    run settles it). Returns the number of receipts settled."""
    settled, made = 0, []
    try:
        for candidate in [r[0] for r in db.execute(f'SELECT e.id {UNSETTLED} ORDER BY e.id').fetchall()]:
            with transaction(db):                                       # the write lock first, then the checks: another worker or an Undo may have got there
                event = db.execute(f'SELECT e.id, e.via, e.actor, e.entity_id, e.new_value {UNSETTLED} AND e.id=?', (candidate,)).fetchone()
                if event is None:                                       # settled by another process, or undone, since the list was read
                    continue
                receipt = json.loads(event['new_value'])
                job = db.execute('SELECT state, item_id FROM main.job WHERE id=?', (receipt['fetch_job'],)).fetchone()
                if job is None or job['state'] != 'done' or job['item_id'] is None:
                    continue
                settled += 1
                try:
                    if not isinstance(receipt.get('ask'), dict):
                        raise ValueError('this row was added before fetch follow-ups existed, so it did not record what to create')
                    made += _create_fetched(db, event, receipt, job['item_id'], via or event['via'], actor if via else event['actor'])
                except Exception as error:                              # one receipt never stops the drain or the others; it is recorded and not tried again
                    audit(db, 'add:' + event['entity_id'], 'fetch_failed', None, dict(receipt=event['id'], fetch_job=receipt['fetch_job'], error=str(error)),
                          via=via or event['via'], actor=actor if via else event['actor'])
    finally:
        pictures.queue_for_copies(db, made, via=via, actor=actor)      # #217: the fetched copies' parts, also when a later receipt fails
    return settled


def _create_fetched(db, event, receipt, item_id, via, actor):
    """The rows of one settled fetch, inside the caller's transaction; a refusal rolls its savepoint back and is recorded by the caller."""
    ask = receipt.get('ask') or {}
    row = dict(ask, item_id=item_id, kind='set', color_id=None, decision='another', quantity=ask.get('quantity') or 1)
    made = dict(batch=receipt['batch'], index=receipt['index'], receipt=event['id'], fetch_job=receipt['fetch_job'], item_id=item_id,
                kind='set', where=ask.get('where'), quantity=row['quantity'], copies=[], guards={}, stock=None, wish=None, created_wishlist=None,
                pending=[], job_id=None, name=receipt.get('name'), label=receipt.get('label'))
    with identity.savepoint(db, 'fetched'):
        items.ensure(db, item_id)
        if row.get('bought'):
            row['bought'] = _live_details(db, row['bought'])
        live = decorate(db, row)
        made.update(name=live['name'], label=live['label'])
        saved_origin = ask.get('origin')
        with origins.adding(saved_origin) if isinstance(saved_origin, str) and saved_origin in origins.ORIGINS else nullcontext():
            if ask.get('where') == 'wishlist':
                _add_wish(db, row, made, via, actor)
            else:
                _add_copies(db, row, made, via, actor)
        made['job_id'] = Pipeline(db).queue_steps(item_id, via=via, actor=actor)
        if ask.get('where') != 'wishlist' or (made.get('wish') or {}).get('created'):
            _queue_model(db, item_id, via, actor)
        if receipt.get('find_instructions'):
            _queue_instructions(db, made, item_id, via, actor)
        _event(db, 'add:' + receipt['batch'], 'fetched', None, made, via, actor)
    return made['copies']


def fetch_outcome(db, job_id, receipt_id=None):
    """What became of the Add row that fetched this job's set, for the Add page: `{'state', 'message', 'copies', 'copy_ids', 'item_id', 'wish_id'}`.
    `state` is `added` (rows made), `waiting` (the job is not done), `failed` (the job failed: nothing was added), `refused` (the fetch
    worked but the rows could not be made) or `unsettled` (done, rows follow with the next drain). `copies` is the number of copies made;
    `copy_ids` (in order), `item_id` and `wish_id` name what was added and are empty or None before that. Several Adds can wait for one job:
    `receipt_id` (the receipt's event) names the row meant, else it is the newest."""
    job = db.execute('SELECT state FROM main.job WHERE id=?', (job_id,)).fetchone()
    receipt = db.execute("""SELECT id, entity_id FROM main.event WHERE entity_kind='add' AND field='receipt'
                            AND json_extract(new_value, '$.fetch_job')=? AND (? IS NULL OR id=?) ORDER BY id DESC LIMIT 1""",
                         (job_id, receipt_id, receipt_id)).fetchone()
    if job is None or receipt is None:
        return None
    nothing = dict(copies=0, copy_ids=[], item_id=None, wish_id=None)
    if job['state'] == 'failed':
        return dict(nothing, state='failed', message='Fetch failed · nothing was added')
    if job['state'] != 'done':
        return dict(nothing, state='waiting', message='Fetching from Rebrickable')
    done = db.execute("""SELECT f.field, f.new_value FROM main.event f WHERE f.entity_kind='add' AND f.entity_id=? AND f.field IN ('fetched', 'fetch_failed')
                         AND json_extract(f.new_value, '$.receipt')=? ORDER BY f.id DESC LIMIT 1""", (receipt['entity_id'], receipt['id'])).fetchone()
    if done is None:
        return dict(nothing, state='unsettled', message='Fetched · adding it now')
    value = json.loads(done['new_value'])
    if done['field'] == 'fetch_failed':
        return dict(nothing, state='refused', message='Fetched, but nothing was added · ' + str(value.get('error') or 'review the set'))
    if value.get('wish'):
        return dict(nothing, state='added', item_id=value.get('item_id'), wish_id=value['wish'].get('id'), message='Fetched · added to the wishlist')
    copy_ids = list(value.get('copies') or [])
    count = len(copy_ids)
    return dict(state='added', copies=count, copy_ids=copy_ids, item_id=value.get('item_id'), wish_id=None,
                message=f'Fetched · {count} {"copy" if count == 1 else "copies"} added')


# ---------- undo ----------

COPY_USER_COLUMNS = ('condition', 'storage_id', 'place_id', 'purchase_date', 'purchase_price', 'purchase_currency', 'note', 'current_value',
                     'current_value_currency', 'pinned', 'rating', 'build_state', 'kept_copies')
# A blank text column is not a record: a pull leaves a whitespace-only note, not a person's work.
COPY_TEXT_COLUMNS = frozenset(('condition', 'purchase_date', 'purchase_price', 'purchase_currency', 'note', 'current_value',
                               'current_value_currency'))


def copy_work_record_sqls(live_only=False):
    # The single place for the work-record checks (part check, transfer, allocation, photo): use it, do not write a copy.
    allocation = ("SELECT 1 FROM main.allocation WHERE copy_id=? AND state IN ('applied','pending','conflict','undoing') LIMIT 1"
                  if live_only else 'SELECT 1 FROM main.allocation WHERE copy_id=? LIMIT 1')
    return (
        'SELECT 1 FROM main.part_check WHERE copy_id=? LIMIT 1',          # finished or not
        'SELECT 1 FROM main.stock_transfer WHERE copy_id=? LIMIT 1',
        allocation,
        'SELECT 1 FROM main.photo WHERE copy_id=? AND archived_at IS NULL LIMIT 1')


def _copy_record_sqls(live_only=False, tags_count=False):
    """The record checks shared with removal. `live_only` ignores retired lines, undone allocations and archived flags (removal's
    rule); `tags_count` counts any flag, as Add's undo must - a later tag changes the copy too."""
    retired = ' AND retired_at IS NULL' if live_only else ''
    flag_live = ' AND f.archived_at IS NULL' if live_only else ''
    flag = ('SELECT 1 FROM main.copy_flag WHERE copy_id=? LIMIT 1' if tags_count else
            "SELECT 1 FROM main.copy_flag cf JOIN main.flag f ON f.id=cf.flag_id WHERE cf.copy_id=? AND f.kind<>'tag'"
            + flag_live + ' LIMIT 1')
    return (
        'SELECT 1 FROM main.copy_part WHERE copy_id=? AND (missing>0 OR damaged>0 OR checked=1)' + retired + ' LIMIT 1',
        'SELECT 1 FROM main.copy_figure WHERE copy_id=? AND missing>0' + retired + ' LIMIT 1',
        flag,
        *copy_work_record_sqls(live_only))


def _copy_has_records(db, copy_id, live_only=False, tags_count=False):
    return any(db.execute(sql, (copy_id,)).fetchone() for sql in _copy_record_sqls(live_only, tags_count))


def copy_has_user_records(db, copy_id, live_only=False):
    """Any record of a person's work on the copy, without needing an Add snapshot: a marked part or figure, a status flag (a tag is
    not a record, and neither is the pull's own `checked_by` label), a part check, a transfer, an active allocation, a live photo,
    or one of the copy's own user columns. `live_only` ignores retired part and figure lines, undone allocations and archived
    flags, as removal does; without it every allocation and every non-tag flag counts (Add's undo, `_copy_untouched`, counts tags too)."""
    row = db.execute('SELECT * FROM main.copy WHERE id=?', (copy_id,)).fetchone()
    if row is None:
        return False
    for column in COPY_USER_COLUMNS:
        if column == 'pinned':                                            # pinned=0 is the pull's default, not a record
            continue
        value = row[column]
        if column in COPY_TEXT_COLUMNS:
            if value is not None and str(value).strip():
                return True
        elif value is not None:                                            # ids and numbers count even when 0
            return True
    if str(row['pinned']) == '1' or row['completeness_source'] == 'manual':
        return True
    return _copy_has_records(db, copy_id, live_only=live_only)


def _copy_untouched(db, copy_id, snapshot):
    """Nothing a person made is on the copy: its own columns are as Add wrote them and no line, flag, check or transfer exists."""
    row = db.execute('SELECT * FROM main.copy WHERE id=?', (copy_id,)).fetchone()
    if row is None:
        return False
    columns = COPY_USER_COLUMNS + (('completeness',) if snapshot['completeness_source'] == 'manual' else ())
    if any(row[c] != snapshot.get(c) for c in columns) or row['checked_by'] is not None:      # #489: a later pull's label is a change too
        return False
    return not _copy_has_records(db, copy_id, tags_count=True)


def _undo_receipt(db, event, via, actor):
    """Reverse one Add row: archive the copies it made, take the stock back, archive or restore the wish. Refused whole when anything
    it made changed since (undo the later save first). Local items an unidentified add created stay; nothing references them."""
    r = json.loads(event['new_value'])
    stamp = now()
    changed = 'Item changed · undo the later save first'
    if r.get('wish'):
        w = r['wish']
        row = db.execute('SELECT * FROM main.wish WHERE id=?', (w['id'],)).fetchone()
        if row is None or dict(row) != as_current('wish', w['after']):
            raise ValueError(changed)
        if w['created']:
            db.execute('UPDATE main.wish SET archived_at=?, updated_at=? WHERE id=?', (stamp, stamp, w['id']))
        else:
            b = w['before']
            db.execute('''UPDATE main.wish SET quantity=?, condition=?, note=?, max_price=?, max_price_currency=?, qty_filled_manual=?, updated_at=?
                          WHERE id=?''', (b['quantity'], b['condition'], b['note'], b['max_price'], b['max_price_currency'], b['qty_filled_manual'],
                                          b['updated_at'], w['id']))
        audit(db, 'wish:' + w['id'], 'undo_add', dict(row), dict(db.execute('SELECT * FROM main.wish WHERE id=?', (w['id'],)).fetchone()), via=via, actor=actor)
        if r.get('created_wishlist') and not db.execute('SELECT 1 FROM main.wish WHERE wishlist_id=? AND archived_at IS NULL', (r['created_wishlist'],)).fetchone():
            db.execute('UPDATE main.wishlist SET archived_at=? WHERE id=?', (stamp, r['created_wishlist']))
            audit(db, 'wishlist:' + r['created_wishlist'], 'archived_at', None, stamp, via=via, actor=actor)
    for photo_id in r.get('photos') or ():                             # the photo this row kept goes with it; the file stays the person's
        db.execute('UPDATE main.photo SET archived_at=? WHERE id=? AND archived_at IS NULL', (stamp, photo_id))
    if r.get('stock'):
        stock.undo_added(db, r['stock'], via=via, actor=actor)
    _archive_made_lot(db, event, r['batch'], stamp, via, actor)
    for copy_id in reversed(r['copies']):
        row = db.execute('SELECT * FROM main.copy WHERE id=?', (copy_id,)).fetchone()
        if row is not None and row['archived_at'] is not None:
            continue                                                   # archived since: nothing to undo
        if (not _copy_untouched(db, copy_id, r['guards'][copy_id])
                or lending.borrows_open(db, copy_id) or lending.copy_has_open_lendings(db, copy_id)):      # #1822: lent parts are a later change
            raise ValueError(changed)
        if row['inventory_pending']:
            pending.cancel_pending_in(db, copy_id, via=via, actor=actor)
        db.execute('UPDATE main.copy SET archived_at=?, updated_at=? WHERE id=?', (stamp, stamp, copy_id))
        audit(db, 'copy:' + copy_id, 'archived_at', None, stamp, via=via, actor=actor)
    return undoing.mark_undone(db, event, 'add:' + r['batch'], {'undoes': event['id'], 'index': r['index']}, via=via, actor=actor)


undoing.register('add', 'receipt', _undo_receipt)
undoing.register('add', 'fetched', _undo_receipt)           # the copies a finished Fetch from Rebrickable made: the same rows, the same refusal


def undo(db, batch, *, via=None, actor=None):
    """Undo every row of a batch that is not undone yet, last row first, all or none. Returns the number of rows undone."""
    if via is None:
        via, actor = origin()
    with transaction(db):
        ids = [r[0] for r in db.execute(f"""SELECT e.id FROM main.event e WHERE e.entity_kind='add' AND e.field IN ('receipt', 'fetched')
                                            AND e.entity_id=? AND NOT {undoing.undone_sql('e')} ORDER BY e.id DESC""", (batch,))]
        for event_id in ids:
            undoing.undo_event(db, event_id, via=via, actor=actor)
    return len(ids)


# ---------- readers of the 3.3 store, until the piece that ports their callers (M.11 API) ----------

DARK_INK_LUMINANCE = .0093081   # of #1A1816


def colour_ink(rgb):
    """Readable text on a brick colour (#1774): the better of the app's dark ink and white; where both are under 4.5:1, black.
    `BrickRequest.ink` in bw-request.js is the same rule for the scripts."""
    channels = [int(rgb[n:n+2],16)/255 for n in (0,2,4)] if rgb and re.fullmatch('[a-fA-F0-9]{6}',rgb) else []
    luminance = sum((c/12.92 if c<=.04045 else ((c+.055)/1.055)**2.4)*w for c,w in zip(channels,(.2126,.7152,.0722)))
    dark, light = (luminance+.05)/(DARK_INK_LUMINANCE+.05), 1.05/(luminance+.05)
    return '#000000' if max(dark, light)<4.5 else '#1A1816' if dark>light else '#FFFFFF'
