"""Found in (#40): one colour, owned holders first, then the scoring index's catalogue postings and those of the custom sets.

Headline counts describe the filtered rows, except the set count is the number of different sets
(the minifigure count and total stay rows). Owned copies replace their catalogue row in the mixed list;
multiple owned copies remain separate. Paging counts those displayed rows, without capping the total.
"""
from . import collection, errors, items, pictures, set_scoring, valuation
from ..store4.connect import has_catalogue


def _posted(index, key):
    """One index's posting for the line, `(set positions, quantities)`; empty without an index (no custom sets)."""
    return index.posting.get(key, ((), ())) if index is not None else ((), ())


def _set_rows(index, key):
    """The set rows of one index's posting for the line."""
    positions, amounts = _posted(index, key)
    return [dict(item_id=index.set_item[p], quantity=q, kind='set') for p, q in zip(positions, amounts)]


def counts(index, item_id, color_id, custom=None):
    """How many sets (those of the custom index too, when given) and figures hold the part in the colour."""
    key = set_scoring.key_of(item_id, color_id)
    return dict(sets=len(_posted(index, key)[0]) + len(_posted(custom, key)[0]),
                minifigures=len(index.figure_posting.get(key, ((), ()))[0]))


def _text_key(text, sort):
    """The sort key of a name (plain, case-folded) or a number (natural: 7286-1 before 10188-1)."""
    return text.casefold() if sort == 'name' else valuation._natural(text.casefold())


def _owned_holders(db, item_id, color_id):
    """The owned rows: set copies (with their storage), then loose figures holding the part."""
    # Keep Used in sets unchanged. This read adds storage and loose figure holders.
    owned = [dict(r, group='owned', owned=True, stock_id=None, color_id=None) for r in collection._used_in(db, item_id, color_id, 'part')]
    storage = {r['id']: r['storage_name'] for r in db.execute('''SELECT c.id,s.name AS storage_name FROM main.copy c
        LEFT JOIN main.storage s ON s.id=c.storage_id WHERE c.archived_at IS NULL AND c.id IN (SELECT value FROM json_each(?))''',
        (collection._in(r['copy_id'] for r in owned),))}
    for r in owned:
        r['storage_name'] = storage.get(r['copy_id'])
    for r in db.execute('''SELECT s.id AS stock_id,s.item_id,sum(p.quantity) AS quantity,t.name AS storage_name
        FROM main.stock_part p JOIN main.stock s ON s.id=p.stock_id LEFT JOIN main.storage t ON t.id=s.storage_id
        WHERE p.item_id=? AND p.color_id=? AND p.is_spare=0 AND p.retired_at IS NULL
        AND s.kind='minifigure' AND s.archived_at IS NULL AND s.quantity>0 GROUP BY s.id ORDER BY s.created_at,s.id''', (item_id, color_id)):
        owned.append(dict(r, copy_id=None, label='loose', color_id=None, group='owned', owned=True))
    return owned


def _catalogue_holders(index, item_id, color_id, custom=None):
    """`(rows, unmatched)`: the set and figure postings for the colour, the custom sets' too when `custom` is their index; unmatched when only
    another colour's evidence exists."""
    key = set_scoring.key_of(item_id, color_id)
    catalogue = _set_rows(index, key) + _set_rows(custom, key)
    figures, amounts = index.figure_posting.get(key, ((), ()))
    catalogue += [dict(item_id=i, quantity=q, kind='minifigure') for i, q in zip(figures, amounts)]
    # Only an unknown colour (None), "[No Color/Any Color]" (1) and "[Unknown]" (2) are no evidence for a named colour.
    unmatched = not catalogue and any(set_scoring.key_of(item_id, c) in posting
        for posting in (index.posting, custom.posting if custom is not None else {}, index.figure_posting) for c in (None, collection.NO_COLOUR, 2))
    return catalogue, unmatched


def _facts(db, ids, available):
    """`{item id: dict(id, year, theme)}` with the collection's own year and theme when it has them, else the catalogue's."""
    facts = {}
    for store in ('catalogue', 'main') if available else ('main',):
        if store == 'catalogue':
            sql = '''SELECT i.id,i.year,t.name AS theme FROM catalogue.item i LEFT JOIN catalogue.theme t ON t.id=i.theme_id'''
        else:
            sql = 'SELECT id,year,theme_name AS theme FROM main.item'
        for r in db.execute(sql + ' WHERE ' + ('i.' if store == 'catalogue' else '') + 'id IN (SELECT value FROM json_each(?))', (ids,)):
            fact = facts.setdefault(r['id'], {})
            fact.update({k: v for k, v in dict(r).items() if v is not None or k not in fact})
    return facts


def _filter_sort(rows, type, query, sort):
    """The rows of the requested type whose text holds `query`, owned first, then by `sort`."""
    rows = [r for r in rows if (type == 'all' or r['kind'] == {'sets': 'set', 'minifigures': 'minifigure'}[type])
            and (not query or query in ' '.join(str(r.get(k) or '') for k in ('number_text', 'also', 'name', 'theme')).casefold())]
    def key(r):
        tail = ((-(r.get('year') or 0) if sort == 'newest' else r.get('year') or 9999) if sort in ('newest', 'oldest')
                else _text_key(str((r.get('name') if sort == 'name' else r.get('number_text')) or ''), sort))
        return (r['group'] != 'owned', tail, r['item_id'], r.get('copy_id') or r.get('stock_id') or '')
    rows.sort(key=key)
    return rows


def found_in(db, item_id, color_id, *, type='all', search='', sort='newest', limit=15, offset=0):
    """A bounded page plus true counts. No network, collection mutation, or acquired inventories in catalogue results. Custom sets nobody owns are
    listed with the catalogue's.

    New branches go into the helpers, not back into this body."""
    label = items.label(db, item_id)
    if label is None or label.kind != 'part':
        raise errors.NotFound('No such part')
    if type not in ('all', 'sets', 'minifigures') or sort not in ('newest', 'oldest', 'name', 'number'):
        raise errors.ValidationFailed('Choose a listed type and sort')
    if not 1 <= limit <= 100 or offset < 0:
        raise errors.ValidationFailed('Choose a page of 1 to 100 items')
    colour = pictures.colour_row(db, color_id)
    if colour is None:
        raise errors.NotFound('No such colour')
    owned = _owned_holders(db, item_id, color_id)
    available = has_catalogue(db)
    catalogue, unmatched = [], False
    if available:
        index, _ = set_scoring.index_for(db)
        catalogue, unmatched = _catalogue_holders(index, item_id, color_id, set_scoring.custom_index(db, index))
    owned_ids = {r['item_id'] for r in owned}
    rows = owned + [dict(r, group='catalogue', owned=False, copy_id=None, stock_id=None, label=None, storage_name=None)
                    for r in catalogue if r['item_id'] not in owned_ids]
    facts = _facts(db, collection._in(r['item_id'] for r in rows), available)
    for r in rows:
        r.setdefault('kind', 'minifigure')                                      # a loose-figure holder row has no copy to read it from
        r.update(facts.get(r['item_id'], {}))
    query = search.strip().casefold()
    if query or sort in ('name', 'number'):                                     # identity is only read for every row when a filter or the order needs it
        labels = items.labels(db, {(r['item_id'], None) for r in rows})
        for r in rows:
            label = labels.get((r['item_id'], None))
            if label is not None:
                r.setdefault('name', label.name)
                r['name'] = r['name'] or label.name
                r['number_text'], r['also'] = label.text, label.also
    rows = _filter_sort(rows, type, query, sort)
    totals = dict(sets=len({r['item_id'] for r in rows if r['kind'] == 'set'}),
                  minifigures=sum(r["kind"] == "minifigure" for r in rows))
    total, owned_count = len(rows), sum(r['owned'] for r in rows)
    offset = min(offset, (total - 1) // limit * limit) if total else 0           # a stale pager lands on the last page, not an empty one
    page = collection.decorate(db, rows[offset:offset + limit])
    wanted = {r[0] for r in db.execute('SELECT item_id FROM main.wish WHERE archived_at IS NULL')}
    for r in page:
        r['on_wishlist'] = r['item_id'] in wanted
        r['type_word'] = 'Set' if r['kind'] == 'set' else 'Minifigure'
    return dict(catalogue=available, colour_unmatched=unmatched, counts=totals, owned_count=owned_count,
                total=total, limit=limit, offset=offset, results=page)
