"""Storage on the 4.0 store (M.8e, issue #110): the counts, the page projection, and the writes with their history and Undo.

A write is one `ledger` receipt event (`storage`, `place`, `move`, `archive`): the tables it changed, before and after, as
`collection.receipt` writes them. Undo is the collection's generic undoer (refused unless every row still equals what the request left)
behind the three storage guards of 3.3 (`undo_guard`). The order receipts are `core/orders.py`'s (M.8h): they use the same tracker.
"""
import json
from uuid import uuid4

from . import build_state, collection, completeness, stock as stock_module, workbench
from . import undo as undoing
from .listing import number_key
from .transaction import transaction

ENTITY = 'ledger'
STORAGE_TYPES = ('Box', 'Shelf', 'Drawer', 'Bin', 'Bag', 'Case', 'Cabinet', 'Room', 'Other')
PLACE_KINDS = ('BrickLink store', 'Online shop', 'Shop', 'Market', 'Fair', 'Private', 'Other')
KEEP = object()
OTHER_KINDS = ('instructions', 'box', 'gear', 'book', 'catalog')


def visuals(db, rows):
    """Decorate rows that carry an `item_id` (identity, colour, picture) using a constant number of queries."""
    return collection.decorate(db, rows)


# ---------- history and undo ----------

def history(db, *, actions=None, limit=200):
    """The newest ledger saves, filtered in SQLite: `[dict(id, at, receipt=dict(action), receipt_count, undone, undo_available)]`."""
    marks = ','.join('?' for _ in actions) if actions else None
    rows = db.execute(f"""SELECT e.id,e.at,e.field,{undoing.undone_sql()} AS undone,{undoing.undoable_sql()} AS undoable FROM main.event e
                          WHERE e.entity_kind=?{' AND e.field IN (' + marks + ')' if marks else ''} ORDER BY e.id DESC{' LIMIT ?' if limit is not None else ''}""",
                      (ENTITY, *(actions or ()), *((limit,) if limit is not None else ())))
    return [dict(id=r['id'], at=r['at'], receipt=dict(action=r['field']), receipt_count=1, undone=bool(r['undone']),
                 undo_available=bool(r['undoable']) and not r['undone']) for r in rows]


# ---------- what a storage save did, in words (#1798) ----------

STORAGE_ACTIONS = ('storage', 'move', 'archive')
# The words of the move sheet (static/web/toni/bw-storage.js, `moveSummary`), in its order.
MOVE_NOUNS = dict(lot=('lot', 'lots'), copy=('set', 'sets'), figure=('figure', 'figures'), part=('part', 'parts'), other=('other item', 'other items'))


def _receipt_rows(event, tables=('storage', 'copy', 'stock', 'lot')):
    """The rows of a receipt in these tables: `[(table, the row before or None, the row after)]`."""
    rows = []
    for old, new in zip(json.loads(event['old_value']), json.loads(event['new_value'])):
        if new['table'] not in tables:                                         # a context entry has rows without an id
            continue
        before = {r['id']: r for r in old['rows']}
        rows += [(new['table'], before.get(r['id']), r) for r in new['rows']]
    return rows


def _move_noun(table, row, lots):
    if table != 'stock':
        return table
    if row['lot_id'] in lots or row['kind'] == 'part':                         # whatever a moved lot carries counts with the parts, as on the move sheet
        return 'part'
    return 'figure' if row['kind'] == 'minifigure' else 'other'


def _move_facts(rows):
    """What changed its storage: `dict(counts, sources, targets, only)`, or None when nothing did. A row that merged into another one is archived
    by the move and counts; the row it merged into was there already, so it only says where the other one went."""
    moved, stayed = [], set()
    for table, was, now in rows:
        if table not in ('copy', 'stock', 'lot') or was is None or was['archived_at'] is not None:
            continue
        if now['archived_at'] is not None or now['storage_id'] != was['storage_id']:
            moved.append((table, was, now))
        else:
            stayed.add(now['storage_id'])
    if not moved:
        return None
    lots, counts = {was['id'] for table, was, _ in moved if table == 'lot'}, {}
    for table, was, _ in moved:
        noun = _move_noun(table, was, lots)
        counts[noun] = counts.get(noun, 0) + 1
    return dict(counts=counts, sources={was['storage_id'] for _, was, _ in moved},
                targets={now['storage_id'] for _, _, now in moved if now['archived_at'] is None} or stayed,
                only=moved[0][:2] if len(moved) == 1 else None)


def _storage_facts(event):
    """What the receipt of a storage save records, or None when a fact is missing in it."""
    try:
        rows = _receipt_rows(event)
        if event['field'] == 'move':
            return _move_facts(rows)
        was, now = next((was, now) for table, was, now in rows if table == 'storage')
        if not now['name'] or (was and not was['name']):
            return None
        return dict(name=now['name'], before=was['name'] if was else None, move=_move_facts(rows) if event['field'] == 'archive' else None)
    except (AttributeError, KeyError, StopIteration, TypeError, ValueError):
        return None


def _count_words(counts):
    return ' · '.join(f'{counts[k]} {one if counts[k] == 1 else many}' for k, (one, many) in MOVE_NOUNS.items() if k in counts)


def _thing(move, labels):
    """The number of the one thing that moved, or its name; None for several things and for an item that is gone."""
    if move['only'] is None:
        return None
    table, row = move['only']
    if table == 'lot':
        return row.get('name')
    label = labels.get((row.get('item_id'), row.get('color_id')))
    return (label.number or label.name or None) if label else None


def _move_words(move, places, labels):
    named = move and len(move['targets']) == 1 and all(t in places for t in move['targets']) and (len(move['sources']) > 1 or all(s in places for s in move['sources']))
    if not named:
        return dict(group='Moved', sentence='Items moved', done=dict(lead='Items moved.', target=None), undone=dict(lead='Undone.', target=None))
    words, target = _count_words(move['counts']), places[next(iter(move['targets']))]
    source = f"{len(move['sources'])} storages" if len(move['sources']) > 1 else places[next(iter(move['sources']))]['name']
    verb = 'is' if sum(move['counts'].values()) == 1 else 'are'
    return dict(group='Moved', sentence=f"{_thing(move, labels) or words} moved from {source} to {target['name']}",
                done=dict(lead=f'{words} moved to ', target=target), undone=dict(lead=f'Undone. {words} {verb} back in {source}.', target=None))


def _archive_words(facts, places):
    if not facts:
        return dict(group='Archived', sentence='Storage archived', done=dict(lead='Storage archived.', target=None), undone=dict(lead='Undone.', target=None))
    name = facts['name']
    if not facts['move']:
        return dict(group='Archived', sentence=f'{name} archived', done=dict(lead=f'{name} archived.', target=None),
                    undone=dict(lead=f'Undone. {name} is back.', target=None))
    words = _count_words(facts['move']['counts'])
    return dict(group='Archived', sentence=f"{name} archived · {words} moved to {places[None]['name']}",
                done=dict(lead=f'{name} archived. {words} moved to ', target=places[None]),
                undone=dict(lead=f'Undone. {name} is back with its contents.', target=None))


def _save_words(facts):
    if not facts:
        sentence = 'Storage changed'
    elif facts['before'] is None:
        sentence = f"{facts['name']} added"
    elif facts['before'] != facts['name']:
        sentence = f"{facts['before']} renamed to {facts['name']}"
    else:
        sentence = f"{facts['name']} changed"
    return dict(group='Added or changed', sentence=sentence, done=None, undone=None)


def storage_sentences(db, ids):
    """What each storage save did, in the words of the Storage page: `{event id: dict(group, sentence, done, undone)}`.

    The single place for these words: `sentence` is the history's, `done` and `undone` are the line after a move or an archive
    (`dict(lead, target)`: the target, when there is one, follows the lead as a link and a full stop). Counts come from the receipt; the names of
    storages and items are read in bulk, so 200 saves take as many queries as one. A receipt that lacks a fact gets the plain sentence."""
    from . import items
    events = db.execute(f"""SELECT id,field,old_value,new_value FROM main.event WHERE entity_kind=? AND field IN ({','.join('?' for _ in STORAGE_ACTIONS)})
                            AND id IN (SELECT value FROM json_each(?))""", (ENTITY, *STORAGE_ACTIONS, json.dumps(list(ids)))).fetchall()
    facts = {e['id']: _storage_facts(e) for e in events}
    moves = [facts[e['id']] for e in events if e['field'] == 'move' and facts[e['id']]]
    wanted = sorted({str(s) for m in moves for s in m['sources'] | m['targets'] if s is not None})
    places = {None: dict(id=None, name='Not stored', live=True)}
    for r in db.execute('SELECT id,name,archived_at FROM main.storage WHERE id IN (SELECT value FROM json_each(?))', (json.dumps(wanted),)):
        places[r['id']] = dict(id=r['id'], name=r['name'], live=r['archived_at'] is None)
    singles = {(row.get('item_id'), row.get('color_id')) for table, row in (m['only'] for m in moves if m['only']) if table != 'lot' and row.get('item_id') is not None}
    labels = items.labels(db, singles) if singles else {}
    return {e['id']: _move_words(facts[e['id']], places, labels) if e['field'] == 'move' else
            _archive_words(facts[e['id']], places) if e['field'] == 'archive' else _save_words(facts[e['id']]) for e in events}


def worded(rows, words):
    """History rows, each with its `sentence` and the `group` the page's filter offers, from `{event id: dict(sentence, group)}`."""
    return [dict(r, sentence=words[r['id']]['sentence'], group='Undone' if r['undone'] else words[r['id']]['group']) for r in rows]


def storage_history(db, limit=200):
    """`history` of the storage saves, in words (`worded`)."""
    rows = history(db, actions=STORAGE_ACTIONS, limit=limit)
    return worded(rows, storage_sentences(db, [r['id'] for r in rows]))


def storage_line(db, event_id):
    """The line after a move or an archive: `dict(id, lead, target, undone, undo_available)`. None for any other event, and once a later
    storage save exists."""
    row = db.execute(f"""SELECT e.id,{undoing.undone_sql()} AS undone,{undoing.undoable_sql()} AS undoable FROM main.event e
                         WHERE e.id=? AND e.entity_kind=? AND e.field IN ('move','archive')""", (event_id, ENTITY)).fetchone()
    if row is None:
        return None
    if db.execute(f"SELECT 1 FROM main.event WHERE id>? AND entity_kind=? AND field IN ({','.join('?' for _ in STORAGE_ACTIONS)}) LIMIT 1",
                  (event_id, ENTITY, *STORAGE_ACTIONS)).fetchone():
        return None
    undone = bool(row['undone'])
    words = storage_sentences(db, [event_id])[event_id]['undone' if undone else 'done']
    return dict(words, id=row['id'], undone=undone, undo_available=bool(row['undoable']) and not undone)


def _guard_created_storage(db, new_rows):
    for r in new_rows:
        if storage_contents(db, r['id']) or db.execute('SELECT 1 FROM main.storage WHERE parent_id=? AND archived_at IS NULL', (r['id'],)).fetchone():
            raise ValueError('Move the items before undoing location creation')


def _guard_moved_lot(db, old_rows, new_rows, receipt_stock):
    for was, now in zip(old_rows, new_rows):
        if was['storage_id'] != now['storage_id']:
            gained = [r[0] for r in db.execute('SELECT id FROM main.stock WHERE archived_at IS NULL AND lot_id=? AND storage_id IS ?', (now['id'], now['storage_id']))
                      if r[0] not in receipt_stock]
            if gained:
                raise ValueError('This lot has gained parts in its new storage · move them out before undoing the move')


def _guard_live_storages(db, old_rows, restored):
    for storage_id in sorted({r['storage_id'] for r in old_rows if r['storage_id'] and r['storage_id'] not in restored}):
        require_storage(db, storage_id)


def undo_guard(db, event, via, actor):
    """The storage guards, then the generic undo: a created location with contents or sub-locations stays; a moved lot that gained parts
    in its new storage stays; an item put back into a location that is no longer live stays."""
    before, after = json.loads(event['old_value']), json.loads(event['new_value'])
    pairs = list(zip(before, after))
    restored = {r['id'] for old, new in pairs if old['table'] == 'storage' for r in old['rows'] if r['archived_at'] is None}
    receipt_stock = {r['id'] for old, new in pairs if new['table'] == 'stock' for r in new['rows']}
    for old, new in pairs:                                                    # new branches go into the _guard_* helpers, not here
        table = new['table']
        if table == 'storage' and not old['rows']:
            _guard_created_storage(db, new['rows'])
        if table == 'lot':
            _guard_moved_lot(db, old['rows'], new['rows'], receipt_stock)
        if table in ('copy', 'stock', 'lot'):
            _guard_live_storages(db, old['rows'], restored)
    return collection._undo_collection(db, event, via, actor)


for _field in ('storage', 'place', 'move', 'archive'):
    undoing.register(ENTITY, _field, undo_guard)


def undo(db, event_id):
    """Undo a ledger save by its event id; a second Undo of the same save does nothing."""
    return undoing.undo_of_kind(db, event_id, ENTITY, 'Save is unavailable')


def undo_history(db, event_id):
    """Undo a ledger save from its history list; a save already undone says so."""
    with transaction(db):
        if undoing.undo_of_kind(db, event_id, ENTITY, 'Save is unavailable')['already_undone']:
            raise ValueError('This save has already been undone')


# ---------- reads ----------

def storages(db):
    """Per-storage counts. ``part_lots`` is lots plus loose parts that are not inside a lot kept in the same storage.

    Figures are minifigures; ``other`` is instructions, boxes, gear, books and catalogues. The last row is the virtual "Not stored"."""
    return [dict(r) for r in db.execute('''WITH c AS (SELECT storage_id,count(*) AS copies,count(DISTINCT item_id) AS sets FROM main.copy WHERE archived_at IS NULL GROUP BY storage_id),
      s AS (SELECT t.storage_id,count(*) AS entries,coalesce(sum(t.quantity),0) AS pieces,
        coalesce(sum(t.kind='minifigure'),0) AS figures,
        coalesce(sum(t.kind='part' AND x.id IS NULL),0) AS loose_parts,
        coalesce(sum(t.kind IN ('instructions','box','gear','book','catalog')),0) AS other
        FROM main.stock t LEFT JOIN main.lot x ON x.id=t.lot_id AND x.archived_at IS NULL AND x.storage_id IS t.storage_id
        WHERE t.archived_at IS NULL GROUP BY t.storage_id),
      l AS (SELECT storage_id,count(*) AS lots FROM main.lot WHERE archived_at IS NULL GROUP BY storage_id)
      SELECT p.id,p.short_id,p.name,p.type,p.parent_id,p.note,(SELECT name FROM main.storage q WHERE q.id=p.parent_id) AS parent_name,coalesce(c.copies,0) AS copies,coalesce(c.sets,0) AS sets,
      coalesce(s.entries,0) AS entries,coalesce(s.pieces,0) AS pieces,coalesce(l.lots,0) AS lots,
      coalesce(s.figures,0) AS figures,coalesce(s.loose_parts,0)+coalesce(l.lots,0) AS part_lots,coalesce(s.other,0) AS other
      FROM (SELECT id,short_id,name,type,parent_id,note FROM main.storage WHERE archived_at IS NULL UNION ALL SELECT NULL,NULL,'Not stored',NULL,NULL,NULL) p
      LEFT JOIN c ON c.storage_id IS p.id LEFT JOIN s ON s.storage_id IS p.id LEFT JOIN l ON l.storage_id IS p.id ORDER BY p.id IS NULL,p.short_id,p.name,p.id''')]


def storage_detail(db, identifier, rows=None):
    """``rows`` are already-loaded ``storages(db)``, so a page does not run that query twice. A copy's ``build_state`` is what a screen says
    about it (`build_state.shown`: 'sealed' first, None for no state)."""
    location = next((r for r in (storages(db) if rows is None else rows) if r['id'] == identifier), None)
    if location is None:
        raise ValueError('Location is unavailable')
    found = [dict(r, build_state=build_state.shown(r)) for r in db.execute(f'''SELECT 'copy' AS entity,c.id,c.item_id,NULL AS color_id,1 AS quantity,{completeness.shown_sql('c')} AS completeness,c.build_state,c.condition,NULL AS lot,'set' AS kind
      FROM main.copy c WHERE c.archived_at IS NULL AND c.storage_id IS ? ORDER BY c.item_id,c.created_at,c.id''', (identifier,))]
    found += [dict(r) for r in db.execute('''SELECT 'stock' AS entity,s.id,s.item_id,s.color_id,s.quantity,NULL AS completeness,s.condition,x.id AS lot,s.kind
      FROM main.stock s LEFT JOIN main.lot x ON x.id=s.lot_id AND x.archived_at IS NULL AND x.storage_id IS s.storage_id
      WHERE s.archived_at IS NULL AND s.storage_id IS ? ORDER BY s.item_id,s.color_id,s.created_at,s.id''', (identifier,))]
    return dict(location=location, rows=visuals(db, found))


def storage_view(db, identifier, rows=None):
    """The Storage page projection: ``storage_detail`` plus what the page groups by.

    Adds the lot a part sits in (only a lot kept in this same storage) and the lots themselves, and splits the rows into sets, figures,
    part lots (lots, then loose parts) and other. A lot's size counts only the parts in its own storage, which is what a move carries."""
    detail = storage_detail(db, identifier, rows)
    lots = [dict(r, entity='lot', item_type='L', item_no=None, kind='lot') for r in db.execute('''SELECT l.id,l.name,coalesce(s.entries,0) AS entries,coalesce(s.quantity,0) AS quantity
        FROM main.lot l LEFT JOIN (SELECT t.lot_id,count(*) AS entries,sum(t.quantity) AS quantity FROM main.stock t JOIN main.lot x ON x.id=t.lot_id
        WHERE t.archived_at IS NULL AND t.storage_id IS x.storage_id GROUP BY t.lot_id) s ON s.lot_id=l.id
        WHERE l.archived_at IS NULL AND l.storage_id IS ? ORDER BY l.name,l.id''', (identifier,))]
    rows = detail['rows']
    stock = [r for r in rows if r['entity'] == 'stock']
    detail['sets'] = [r for r in rows if r['entity'] == 'copy']
    detail['set_tiles'] = set_tiles(db, detail['sets'])
    detail['figures'] = [r for r in stock if r['kind'] == 'minifigure']
    detail['part_lots'] = lots + [r for r in stock if r['kind'] == 'part']
    detail['other'] = [r for r in stock if r['kind'] in OTHER_KINDS]
    detail['total'] = len(detail['sets']) + len(detail['figures']) + len(detail['part_lots']) + len(detail['other'])
    return detail


def set_tiles(db, copies):
    """The Storage page's set tiles (frame 11, #500): the copies stored here grouped by set, each tile with the numbers the Sets page's tile draws: the set's theme,
    year and used price, and one bar per copy ([found, missing, total, figures missing, damaged, checked by], core/collection.py `_copy_bars`; None for a copy with no
    part list). Only the copies in this storage count, so a set with copies in two storages has a tile in each, with its own bars."""
    from ..web.formatting import money
    if not copies:
        return []
    bars = collection._copy_bars(db, [c['id'] for c in copies])
    listed = {r['item_id']: r for r in collection.listing(db, 'S')}
    tiles = {}
    for copy in copies:
        tile = tiles.get(copy['item_id'])
        if tile is None:
            row = listed.get(copy['item_id'], {})
            price = row.get('price')
            subtheme = ((row.get('properties') or {}).get('subtheme') or {}).get('value')
            tile = tiles[copy['item_id']] = dict(
                item_id=copy['item_id'], item_no=copy.get('item_no') or '', name=copy.get('name') or row.get('name') or '', image=copy.get('image'),
                unresolved=copy.get('unresolved'), unidentified=copy.get('unidentified'),
                theme=' / '.join(x for x in (row.get('theme') or row.get('category'), subtheme) if x), year=row.get('year'),
                price=money(price['price'], price.get('currency') or 'Currency not recorded', fixed=True) if price else None, copies=[])
        tile['copies'].append(dict(copy, bar=bars.get(copy['id'])))

    def natural(tile):
        number = tile['item_no'] or ''
        return (number_key(number) if number else (2, 0, (tile['name'],)), number)      # the text decides between equal keys
    return sorted(tiles.values(), key=natural)


def storage_contents(db, identifier):
    """Live references to a storage in three queries, including a lot's own location: `[(table, row)]`, tables `copy`, `stock`, `lot`."""
    return [(table, dict(row)) for table in ('copy', 'stock', 'lot')
            for row in db.execute(f'SELECT * FROM main.{table} WHERE storage_id=? AND archived_at IS NULL', (identifier,))]


def require_storage(db, identifier):
    if not db.execute('SELECT 1 FROM main.storage WHERE id=? AND archived_at IS NULL', (identifier,)).fetchone():
        raise ValueError('Location is unavailable')


# ---------- writes ----------

def _storage_fields(name, type, note):
    name = str(name).strip()
    if not name or len(name) > 160:
        raise ValueError('Use a location name between 1 and 160 characters')
    fields = dict(name=name)
    if type is not KEEP:
        type = (type or '').strip() or None
        if type is not None and type not in STORAGE_TYPES:
            raise ValueError('Choose a storage type: ' + ', '.join(STORAGE_TYPES))
        fields['type'] = type
    if note is not KEEP:
        note = (note or '').strip() or None
        if note is not None and len(note) > 500:
            raise ValueError('Keep the note under 500 characters')
        fields['note'] = note
    return fields


def _check_parent(db, identifier, parent_id):
    require_storage(db, parent_id)
    # Walk up from the new parent: reaching this storage would make a loop.
    seen, current = set(), parent_id
    while current is not None and current not in seen:
        if current == identifier:
            raise ValueError('A storage cannot sit inside itself or a storage inside it')
        seen.add(current)
        row = db.execute('SELECT parent_id FROM main.storage WHERE id=?', (current,)).fetchone()
        current = row[0] if row else None


def storage_save(db, identifier, name, *, type=KEEP, parent_id=KEEP, note=KEEP):
    """Create or change a storage: type (STORAGE_TYPES or empty), parent_id (another live storage, never itself or one inside it) and
    note; fields left at KEEP stay as they are. Returns `(storage id, event id)`."""
    fields = _storage_fields(name, type, note)                                 # new branches go into the helpers, not here
    with transaction(db):
        if parent_id is not KEEP:
            parent_id = parent_id or None
            if parent_id is not None:
                _check_parent(db, identifier, parent_id)
            fields['parent_id'] = parent_id
        tracker = workbench.Tracker(db)
        if identifier:
            require_storage(db, identifier)
            tracker.touch('storage', identifier)
            db.execute('UPDATE main.storage SET ' + ','.join(k + '=?' for k in fields) + ' WHERE id=?', (*fields.values(), identifier))
        else:
            identifier = uuid4().hex
            tracker.created('storage', identifier)
            fields = dict(id=identifier, created_at=workbench.stamp(), **fields)
            db.execute('INSERT INTO main.storage(' + ','.join(fields) + ') VALUES(' + ','.join('?' for _ in fields) + ')', tuple(fields.values()))
        return identifier, tracker.write('storage', ENTITY)


def place_kind(db, identifier, kind):
    """What kind of place a purchase location is; one receipt, Undo in History."""
    kind = (kind or '').strip() or None
    if kind is not None and kind not in PLACE_KINDS:
        raise ValueError('Choose a kind: ' + ', '.join(PLACE_KINDS))
    with transaction(db):
        if not db.execute('SELECT 1 FROM main.place WHERE id=? AND archived_at IS NULL', (identifier,)).fetchone():
            raise ValueError('Purchase location is unavailable')
        tracker = workbench.Tracker(db)
        tracker.touch('place', identifier)
        db.execute('UPDATE main.place SET kind=? WHERE id=?', (kind, identifier))
        return tracker.write('place', ENTITY)


def _put_stock_in(db, tracker, ids, storage_id):
    """Set the storage of live stock rows. A row that then meets another live row's merge key (item, colour, condition, lot, storage)
    merges into it as a stock edit does (`stock.plan_edit` / `apply_edit`: quantities, missing and damaged summed, `checked` only when both
    were); the receipt keeps both rows and the open lendings to the merged one, so one Undo restores them exactly. A loose figure is not in
    the key and never merges."""
    if not ids:
        return
    rows = [dict(r) for r in db.execute('SELECT * FROM main.stock WHERE id IN (SELECT value FROM json_each(?)) ORDER BY id', (json.dumps(sorted(ids)),))]
    edits = {'storage_id': storage_id}
    plan = stock_module.plan_edit(db, rows, edits)
    tracker.touch('stock', *ids, *[target for _, target in plan if target is not None and target not in ids])
    lendings = stock_module.merged_lendings(db, plan)
    if lendings:
        tracker.touch('copy_lending', *lendings)
    stock_module.apply_edit(db, rows, edits, plan, stamp=workbench.stamp())


def _carried_stock(db, lots, selected_stock):
    if not lots:
        return []
    carried = [r[0] for r in db.execute('SELECT s.id FROM main.stock s JOIN main.lot l ON l.id=s.lot_id WHERE s.archived_at IS NULL AND s.storage_id IS l.storage_id '
                                        'AND l.id IN (SELECT value FROM json_each(?)) ORDER BY s.id', (json.dumps(lots),))]
    return [k for k in carried if k not in selected_stock]


def _limit_refusal(lots, carried, selected):
    if selected + len(carried) > 1000:
        if carried:
            raise ValueError(('This lot holds ' if len(lots) == 1 else 'These lots hold ') + str(len(carried)) + ' parts · move it in parts or archive the storage')
        raise ValueError('Choose up to 1000 items to move')


def move(db, identifier, selections):
    """Move copies, loose stock and lots to a storage (None: Not stored). A lot carries its parts that sit in the lot's own storage."""
    if not selections or len(selections) > 1000:
        raise ValueError('Choose up to 1000 items to move')
    with transaction(db):
        if identifier is not None:
            require_storage(db, identifier)
        if any(s.get('entity') not in ('copy', 'stock', 'lot') for s in selections):
            raise ValueError('Choose copies, loose stock or lots')
        # New branches go into the helpers (_carried_stock, _limit_refusal), not into this body.
        lots = sorted({s['id'] for s in selections if s['entity'] == 'lot'})
        done = {s['id'] for s in selections if s['entity'] == 'stock'}
        carried = _carried_stock(db, lots, done)      # read before any write moves their lot; counted against the same limit
        _limit_refusal(lots, carried, len(selections))
        ids = {entity: sorted({s['id'] for s in selections if s['entity'] == entity}) for entity in ('copy', 'stock', 'lot')}
        tracker = workbench.Tracker(db)
        stock_ids = sorted(set(ids['stock']) | set(carried))
        for entity in ('copy', 'stock', 'lot'):
            entity_ids = ids[entity]
            if not entity_ids:
                continue
            live = {r[0] for r in db.execute(f'SELECT id FROM main.{entity} WHERE archived_at IS NULL AND id IN (SELECT value FROM json_each(?))', (json.dumps(entity_ids),))}
            if len(live) != len(entity_ids):
                raise ValueError('An item changed · review this location again')
            if entity == 'stock':
                continue                                                      # moved below with the parts a lot carries
            tracker.touch(entity, *entity_ids)
            db.execute(f'UPDATE main.{entity} SET storage_id=?,updated_at=? WHERE id IN (SELECT value FROM json_each(?))', (identifier, workbench.stamp(), json.dumps(entity_ids)))
        # A lot carries its parts: stock that sits in the lot's own storage follows it in the same receipt, so one Undo restores both.
        _put_stock_in(db, tracker, stock_ids, identifier)
        return tracker.write('move', ENTITY)


def storage_archive(db, identifier, *, move_to_unstored=False):
    """Archive a location and optionally move its live contents to Not stored in one receipt."""
    with transaction(db):
        require_storage(db, identifier)
        if db.execute('SELECT 1 FROM main.storage WHERE parent_id=? AND archived_at IS NULL', (identifier,)).fetchone():
            raise ValueError('Storages sit inside this one · move or archive them first')
        contents = storage_contents(db, identifier)
        if contents and not move_to_unstored:
            raise ValueError('Move the items first or choose Move everything to Not stored')
        tracker = workbench.Tracker(db)
        _put_stock_in(db, tracker, [row['id'] for t, row in contents if t == 'stock'], None)
        for table in ('copy', 'lot'):
            ids = [row['id'] for t, row in contents if t == table]
            if ids:
                tracker.touch(table, *ids)
                db.execute(f'UPDATE main.{table} SET storage_id=NULL,updated_at=? WHERE id IN (SELECT value FROM json_each(?))', (workbench.stamp(), json.dumps(ids)))
        tracker.touch('storage', identifier)
        db.execute('UPDATE main.storage SET archived_at=? WHERE id=?', (workbench.stamp(), identifier))
        return tracker.write('archive', ENTITY)


def storage_search(db, query):
    query = query.strip().casefold()
    if not query:
        return []
    return [dict(r) for r in db.execute('SELECT id,name,short_id FROM main.storage WHERE archived_at IS NULL ORDER BY short_id')
            if query in r['name'].casefold() or query in (r['short_id'] or '').casefold()][:20]
