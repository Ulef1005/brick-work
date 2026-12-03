"""Orders on the 4.0 store (M.8h, issue #110; design 5 `purchase_order`, `order_document`, `order_line`, `line_receipt`, `allocation`, 3.2, 3.8).

An order is a BrickLink purchase; a document is one way it came in (the order XML, the store's e-mail, the BrickLink API), reviewed in
phases (`draft` → `reviewed` → `saved`; `undone` when its import is taken back). A line keeps the provider's own words verbatim (`raw_*`)
and, where it could be placed, the item and colour it stands for. **Placing is by item id**: a BrickLink type, number and colour number go
through `store4.identity.resolve_inverse(..., exhaustive=True)` (the pooled answer: the collection's links and the catalogue's), so a key
that names two items is never guessed. It becomes an *unresolved* line (`state='by_hand'`, the candidates in `suggestions_json`) that the
person matches in the draft. A colour name from an e-mail goes through the BrickLink colour names of `color_link`, an item name through exact
names (the BrickLink item list when loaded, else the catalogue's); several hits stay for hand matching.

Receipts count what came out of the bag per saved line (`line_receipt`, every change logged in `line_receipt_log`). Allocation is explicit:
a received piece goes to a copy's gap (the Workbench's gap semantics, `core/workbench.py`) or into loose stock, never by itself.

**Every write is one event** `orders:<order id>` / `<action>` whose receipt lists the tables it changed, before and after (the Workbench's
`Tracker`, here `Journal`). Undo (`core/undo.py`) refuses unless every row still equals what the request left, puts the order rows back
(an import is not erased: its document becomes `undone`, its lines and the raw record stay as provenance) and hands the copy and stock rows
to the collection's generic undoer. A guard row keeps a copy's status as the allocation left it.
"""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re
from uuid import uuid4
from xml.etree import ElementTree as ET

from ..store4 import fetched, identity, lookup
from ..store4.connect import as_current, has_catalogue, now as stamp_now
from ..store4.errors import AmbiguousIdentity, Store4Error
from . import add, collection, errors, gaps, items, pictures, stock as stock_module
from . import undo as undoing
from . import workbench as w
from .transaction import transaction
from .sources.bricklink import BrickLink, TYPE_IDS

ENTITY = 'orders'
LIVE = "('applied','pending','conflict','undoing')"
ORDER_TABLES = ('purchase_order', 'order_document', 'order_line', 'line_receipt', 'line_receipt_log', 'allocation')
KEYS = {'line_receipt': 'line_id'}                                     # every other order table is keyed by `id`
CONDITIONS = {'N': 'new', 'U': 'used', 'new': 'new', 'used': 'used'}
LETTERS = gaps.CONDITION
GAP_KINDS = {'part': 'missing_part', 'figure': 'missing_figure', 'instructions': 'instructions', 'box': 'box'}
CHANGED = 'This item changed after saving · undo the later save first'


def price(value):
    if value in (None, ''):
        return None
    try:
        number = Decimal(str(value))
        if not number.is_finite() or number < 0 or number.as_tuple().exponent < -4:
            raise InvalidOperation()
    except InvalidOperation:
        raise ValueError('Use a non-negative price with up to four decimals') from None
    return format(number, 'f')


# ---------- the receipt of a request ----------

_JOURNAL = None


def Journal(db):
    """The tracker of a request. Built on first use: `workbench` (the base class) imports `add`, which registers every undoer through
    `undo`, which imports this module, so the class cannot be made while this module loads."""
    global _JOURNAL
    if _JOURNAL is None:
        _JOURNAL = _journal_class()
    return _JOURNAL(db)


def _journal_class():
    class Journal(w.Tracker):
        """The Workbench's tracker over the order tables too, plus a guard on the copies an allocation changed."""

        def __init__(self, db):
            super().__init__(db)
            self.guarded = set()

        def key(self, table):
            return KEYS.get(table, 'id')

        def snapshot(self, table, ids):
            if table not in ORDER_TABLES:
                return super().snapshot(table, ids)
            key = self.key(table)
            return [dict(r) for r in self.db.execute(f'SELECT * FROM main.{table} WHERE {key} IN (SELECT value FROM json_each(?)) ORDER BY {key}',
                                                     (json.dumps([int(i) for i in ids]),))]

        def guard(self, *copy_ids):
            self.guarded.update(copy_ids)

        def entries(self):
            entries = super().entries()
            if self.guarded:
                entries.append(('guard', [], copy_guard(self.db, sorted(self.guarded))))
            return entries

        def write(self, field, order_id):
            return super().write(field, ENTITY + ':' + str(order_id))
    return Journal


def copy_guard(db, copy_ids):
    """The status of copies as an allocation left it: the copy row and its status flags."""
    return [dict(id=c, copy=dict(row) if (row := db.execute('SELECT * FROM main.copy WHERE id=?', (c,)).fetchone()) else None,
                 flags=[r[0] for r in db.execute('SELECT flag_id FROM main.copy_flag WHERE copy_id=? ORDER BY flag_id', (c,))]) for c in copy_ids]


# ---------- reads ----------

def get(db, order_id):
    row = db.execute('SELECT * FROM main.purchase_order WHERE id=?', (order_id,)).fetchone()
    if not row:
        raise ValueError('Order is unavailable')
    return dict(row)


def listing(db):
    # The SQL twin of saved_lines: keep the saved, unpaired rule in step with it.
    rows = [dict(r) for r in db.execute("""WITH a AS (
      SELECT line_id,sum(qty) AS allocated FROM main.allocation WHERE state IN """ + LIVE + """ GROUP BY line_id),
      l AS (SELECT l.order_id,count(*) AS lots,sum(l.qty) AS pieces,
      sum(coalesce(r.received,0)) AS received,sum(coalesce(a.allocated,0)) AS allocated,sum(l.state='held') AS held
      FROM main.order_line l JOIN main.order_document d ON d.id=l.document_id
      LEFT JOIN main.line_receipt r ON r.line_id=l.id LEFT JOIN a ON a.line_id=l.id
      WHERE d.phase='saved' AND l.paired_line_id IS NULL GROUP BY l.order_id),
      d AS (SELECT order_id,sum(phase='draft') AS drafts,sum(phase='reviewed') AS reviewed,count(*) AS documents
      FROM main.order_document WHERE phase!='undone' GROUP BY order_id)
      SELECT o.*,coalesce(l.lots,0) AS lots,coalesce(l.pieces,0) AS pieces,
      coalesce(l.received,0) AS received,coalesce(l.allocated,0) AS allocated,coalesce(l.held,0) AS held,
      coalesce(d.drafts,0) AS drafts,coalesce(d.reviewed,0) AS reviewed
      FROM main.purchase_order o LEFT JOIN l ON l.order_id=o.id LEFT JOIN d ON d.order_id=o.id
      ORDER BY coalesce(o.date_ordered,o.created_at) DESC,o.id DESC""")]
    for row in rows:
        row['phase'] = ('Draft' if row['drafts'] else 'Reviewed' if row['reviewed'] else
                        'Held' if row['held'] else 'Reconciled' if row['status'] == 'Reconciled' else
                        'Allocated' if row['received'] and row['received'] == row['allocated'] else
                        'Counting' if row['received'] else 'Open')
    return rows


def lines(db, order_id):
    """Every line of an order with its document's phase, what was received and what is allocated (live allocations), and its item's kind."""
    return [dict(r) for r in db.execute('''SELECT l.*,d.phase,coalesce(r.received,0) AS received,coalesce(a.allocated,0) AS allocated,i.kind AS kind
      FROM main.order_line l JOIN main.order_document d ON d.id=l.document_id
      LEFT JOIN main.line_receipt r ON r.line_id=l.id
      LEFT JOIN (SELECT line_id,sum(qty) AS allocated FROM main.allocation WHERE state IN ''' + LIVE + ''' GROUP BY line_id) a ON a.line_id=l.id
      LEFT JOIN main.item i ON i.id=l.item_id WHERE l.order_id=? ORDER BY l.document_id,l.line_no''', (order_id,))]


def _is_saved(row):
    # The single place for "a saved, unpaired line": use it, or saved_lines, instead of writing the test again.
    return row['phase'] == 'saved' and row['paired_line_id'] is None


def saved_lines(db, order_id):
    # The single place for "the saved, unpaired lines of an order" (the SQL twins in listing and order_exports.rows say the same).
    return [r for r in lines(db, order_id) if _is_saved(r)]


def decorate_lines(db, rows):
    """Identity, colour and picture for lines that have an item; the provider's own words for the ones that have not (`unplaced`)."""
    placed = [r for r in rows if r['item_id'] is not None]
    done = iter(collection.decorate(db, placed))
    # Candidates of an unplaced line: the ones your copies are missing come first, with the count; the person still chooses.
    missing = defaultdict(int)
    if any(r['item_id'] is None and r.get('suggestions_json') for r in rows):
        for gap in w.gaps(db):
            missing[gap['item_id'], gap.get('color_id')] += gap['need']
    result = []
    for row in rows:
        if row['item_id'] is not None:
            row = next(done)
            row['name'] = row.get('name') or row.get('raw_name')
        else:
            colour = row['raw_color_name'] or (f"BrickLink colour {row['raw_color_id']}" if row['raw_color_id'] is not None else None)
            row = dict(row, item_type=row['raw_item_type'] or '?', item_no='', number_text='', name=row['raw_name'] or row['raw_item_no'] or row['raw_text'],
                       image=None, color_name=colour, rgb=None, ink=None, unresolved=False, unplaced=True, kind=items.TYPE_KIND.get(row['raw_item_type']))
        row['unplaced'] = row['item_id'] is None
        try:
            row['suggestions'] = json.loads(row['suggestions_json']) if row.get('suggestions_json') else []
        except ValueError:
            row['suggestions'] = []
        for suggestion in row['suggestions']:
            suggestion['missing'] = missing[suggestion['item_id'], row.get('color_id')]
        row['suggestions'].sort(key=lambda suggestion: -suggestion['missing'])
        result.append(row)
    return result


def history(db, order_id, *, limit=200):
    """The newest saves of an order: `[dict(id, at, receipt=dict(action), receipt_count, undone, undo_available)]`."""
    rows = db.execute(f"""SELECT e.id,e.at,e.field,{undoing.undone_sql()} AS undone,{undoing.undoable_sql()} AS undoable FROM main.event e
                          WHERE e.entity_kind=? AND e.entity_id=? ORDER BY e.id DESC LIMIT ?""", (ENTITY, str(order_id), limit))
    return [dict(id=r['id'], at=r['at'], receipt=dict(action=r['field']), receipt_count=1, undone=bool(r['undone']),
                 undo_available=bool(r['undoable']) and not r['undone']) for r in rows]


def _copy_set_numbers(db, copies):
    """The set number text of each copy id. The single place for it: use it rather than writing a copy."""
    if not copies:
        return {}
    sets = {r['id']: r['item_id'] for r in db.execute('SELECT id,item_id FROM main.copy WHERE id IN (SELECT value FROM json_each(?))', (json.dumps(copies),))}
    numbers = {k[0]: label.text for k, label in items.labels(db, [(i, None) for i in set(sets.values())]).items()}
    return {c: numbers.get(i, '') for c, i in sets.items()}


def _stock_places(db, stock_ids):
    """The storage and lot name of each stock id. The single place for it: use it rather than writing a copy."""
    return {r['id']: dict(r) for r in db.execute('''SELECT s.id,t.name AS storage,l.name AS lot FROM main.stock s LEFT JOIN main.storage t ON t.id=s.storage_id
                                                    LEFT JOIN main.lot l ON l.id=s.lot_id WHERE s.id IN (SELECT value FROM json_each(?))''',
                                                 (json.dumps(stock_ids),))}


def _undo_events(db, order_id):
    """The allocation row id → the live `allocate` event that saved it. The single place for it: use it rather than writing a copy."""
    undo = {}
    for event in db.execute(f"""SELECT e.id,e.new_value FROM main.event e WHERE e.entity_kind=? AND e.entity_id=? AND e.field='allocate'
                               AND NOT {undoing.undone_sql()} ORDER BY e.id""", (ENTITY, str(order_id))):
        for table in json.loads(event['new_value']):
            if table['table'] == 'allocation':
                for row in table['rows']:
                    undo[row['id']] = event['id']
    return undo


def _target_label(row, numbers, labels, stocks):
    """The label of an allocation's target. The single place for it: use it rather than writing a copy."""
    if row['target_kind'] == 'copy':
        return ' · '.join(['Copy ' + numbers.get(row['copy_id'], ''), labels.get(row['copy_id'], '')]).strip(' ·')
    stock = stocks.get(row['stock_id']) or {}
    return ('Lot ' + stock['lot'] if stock.get('lot') else 'Loose stock') + (' · ' + stock['storage'] if stock.get('storage') else '')


def allocation_rows(db, order_id, line_rows):
    """The allocations of an order, newest first, each with its line, a target label and the event that undoes it (None when it is not the
    allocation's own save any more)."""
    # New branches go into the helpers (`_copy_set_numbers`, `_stock_places`, `_undo_events`, `_target_label`), not back into this body.
    rows = [dict(r) for r in db.execute('SELECT * FROM main.allocation WHERE order_id=? ORDER BY id DESC', (order_id,))]
    if not rows:
        return rows
    by_line = {r['id']: r for r in line_rows}
    copies = sorted({r['copy_id'] for r in rows if r['copy_id']})
    labels = collection.copy_labels(db, copies) if copies else {}
    numbers = _copy_set_numbers(db, copies)
    stocks = _stock_places(db, sorted({r['stock_id'] for r in rows if r['stock_id']}))
    undo = _undo_events(db, order_id)
    for row in rows:
        row['identity'] = by_line.get(row['line_id'])
        row['target_label'] = _target_label(row, numbers, labels, stocks)
        row['undo_event'] = undo.get(row['id']) if row['state'] == 'applied' else None
    return rows


def detail(db, order_id):
    order = get(db, order_id)
    rows = decorate_lines(db, lines(db, order_id))
    saved = [r for r in rows if _is_saved(r)]
    documents = [dict(r) for r in db.execute('SELECT * FROM main.order_document WHERE order_id=? ORDER BY id', (order_id,))]
    return dict(order=order, documents=documents, lines=rows, saved=saved, allocations=allocation_rows(db, order_id, rows),
                ordered=sum(r['qty'] or 0 for r in saved), received=sum(r['received'] for r in saved), allocated=sum(r['allocated'] for r in saved),
                history=history(db, order_id))


# ---------- reading a document ----------

def parse_xml(text):
    """BrickLink order or inventory XML → `(rows, header)`: the provider's words only, nothing looked up."""
    if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():
        raise ValueError('Choose XML without document declarations')
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise ValueError('The XML could not be read') from None
    if root.tag not in ('ORDER', 'ORDERS', 'INVENTORY'):
        raise ValueError('Choose a BrickLink order or inventory XML')
    if root.tag == 'ORDERS':
        entries = root.findall('ORDER')
        if len(entries) != 1:
            raise ValueError('Choose exactly one order per file')
        root = entries[0]
    rows = []
    for n, item in enumerate(root.findall('.//ITEM'), 1):
        values = {e.tag.upper(): (e.text or '').strip() for e in item}
        letter = values.get('ITEMTYPE', '').upper()
        if letter not in items.TYPE_KIND:
            raise ValueError(f'Line {n} · choose a BrickLink item type')
        rows.append(dict(line_no=n, item_type=letter, item_no=values.get('ITEMID', ''), color_id=values.get('COLOR') if letter == 'P' else None,
                         condition=values.get('CONDITION', ''), qty=values.get('QTY') or values.get('MINQTY'), unit_price=values.get('PRICE'),
                         remark=values.get('REMARKS', ''), raw_text=ET.tostring(item, encoding='unicode')))
    return rows, dict(bricklink_order_id=root.findtext('.//ORDERID'), store=root.findtext('STORENAME'), seller=root.findtext('SELLER'),
                      date_ordered=root.findtext('ORDERDATE'), status=root.findtext('STATUS'), currency=root.findtext('CURRENCY'), cost=root.findtext('COST'))


def _bricklink_colour_names(db):
    """`{lower name: BrickLink colour number}` from the colour links' provider names (the collection's rows win over the catalogue's)."""
    names = {}
    for store in ('main', 'catalogue') if has_catalogue(db) else ('main',):
        for r in db.execute(f"SELECT provider_key,provider_name FROM {store}.color_link WHERE provider='bricklink' AND provider_name IS NOT NULL"):
            names.setdefault(r['provider_name'].lower(), r['provider_key'])
    return names


def parse_email(db, text):
    """A store's order e-mail → `(rows, header)`. A line carries a BrickLink colour name and an item name, no number: the colour name is read
    through the colour links and the item name stays (`name_query`) for `resolve_names`. An instruction line names its set."""
    colours = _bricklink_colour_names(db)
    ordered = sorted(colours, key=lambda n: -len(n))
    pattern = re.compile(r'^\[(New|Used)\] (.+?)\s+\(x(\d+)\) \.+ EUR ([\d.]+) each = EUR ([\d.]+)$')
    rows = []
    batch = submitted = None
    for n, line in enumerate(text.splitlines(), 1):
        head = re.fullmatch(r'\* Batch #(\d+) \(submitted (.+)\)', line.strip())
        if head:
            batch, submitted = int(head[1]), head[2]
            continue
        match = pattern.fullmatch(line.strip())
        if not match:
            if line.lstrip().startswith(('[New]', '[Used]')):
                raise ValueError(f'Line {n} · the quantity or price could not be read')
            continue
        condition, raw, qty, unit, total = match.groups()
        cleaned = ' '.join(raw.replace('<x>', '').split())
        row = dict(line_no=n, condition='N' if condition == 'New' else 'U', qty=qty, unit_price=unit, line_total=total, item_type=None, item_no=None,
                   color_id=None, colour_name=None, name=None, name_query=None, raw_text=raw, remark='', batch=batch, submitted=submitted)
        instr = re.match(r'^\(Instructions\) for Set ([A-Za-z0-9-]+)\b', cleaned)
        if instr:
            row.update(item_type='I', item_no=instr[1])
        else:
            rest = cleaned
            for name in ordered:
                if rest.lower().startswith(name + ' '):
                    row.update(color_id=colours[name], colour_name=rest[:len(name)])
                    rest = rest[len(name):].strip()
                    break
            row.update(name=rest, name_query=rest.lower())                 # exact names only; ambiguous or qualified ones stay for hand matching
            sticker = re.search(r'\(Stickers?\) - Set ([A-Za-z0-9-]+)', cleaned)
            if sticker:
                row['sticker_set_no'] = sticker[1]
        rows.append(row)
    date = None
    submitted = next((r['submitted'] for r in rows if r['submitted']), None)
    for form in ('%b %d, %Y %H:%M', '%b %d, %Y'):
        try:
            date = datetime.strptime(submitted, form).date().isoformat()
            break
        except (ValueError, TypeError):
            pass
    return rows, dict(currency='EUR', date_ordered=date)


def api_data(db, number, client=None, headers=None):
    client = BrickLink(db) if client is None else client
    headers = client.list_orders() if headers is None else headers
    header = next((r for r in headers if str(r['order_id']) == str(number)), None)
    if header is None:
        raise ValueError('Order is not in your BrickLink purchases')
    if str(header.get('status') or '').upper() == 'PURGED':                     # BrickLink keeps no items for a purged order (#152)
        raise ValueError("BrickLink has purged this order's items · paste the order e-mail instead")
    groups = client.order_items(number)
    entries = [e for group in groups for e in group] if groups and isinstance(groups[0], list) else groups
    rows = []
    for n, e in enumerate(entries, 1):
        item = e['item']
        letter = TYPE_IDS.get(item['type'])
        rows.append(dict(line_no=n, item_type=letter, item_no=item['no'], name=item.get('name'),
                         color_id=e.get('color_id') if letter == 'P' else None, condition=e.get('new_or_used'), qty=e['quantity'],
                         unit_price=e.get('unit_price'), remark=e.get('remarks', ''), raw_text=json.dumps(e, sort_keys=True)))
    cost = header.get('cost') or {}
    return rows, dict(bricklink_order_id=str(number), store=header.get('store_name'), seller=header.get('seller_name'),
                      date_ordered=header.get('date_ordered'), status=header.get('status'), cost=cost.get('grand_total'), currency=cost.get('currency_code'))


# ---------- placing lines ----------

def _label(db, item_id):
    label = items.label(db, item_id)
    return dict(item_id=item_id, label=(label.text + ' · ' if label.number else '') + label.name)


def _holders(db, letter, key, *, confirmed=False):
    """The live items that hold a BrickLink key in any colour scope: the pooled inverse without a colour, and the collection and catalogue
    links of the key, every status (`confirmed`: no `to_check` link, as the inverse itself). Any holder blocks a new local item; only a
    sole confirmed holder may be reused."""
    status = " AND status!='to_check'" if confirmed else ''
    held = set()
    try:
        found = identity.resolve_inverse(db, letter, key, None, exhaustive=True)
        if found is not None:
            held.add(found[0])
    except AmbiguousIdentity as exc:
        held.update(exc.items)
    held.update(r[0] for r in db.execute("SELECT item_id FROM main.item_link WHERE provider='bricklink' AND provider_kind=? AND provider_key=?" + status,
                                         (letter, key)))
    if has_catalogue(db):
        held.update(r[0] for r in db.execute("SELECT item_id FROM catalogue.item_link WHERE provider='bricklink' AND provider_kind=? AND provider_key=?" + status
                                             + ' AND item_id NOT IN (SELECT id FROM main.item)',           # a projected item's own links decide
                                             (letter, key)))
    return {items._merged_target(db, i) for i in held}


def _listed_local(db, letter, number):
    """The local BrickLink-born item for a key the loaded BrickLink item list names and no item holds (#154): created once (idempotent on
    its born key) and linked, as the part-list fetch and the booklet entry do. A booklet goes through `workbench.booklet_item`, so a bare
    set number ("for Set 7946") names its one booklet (`7946-1`); a booklet key that one item already holds by a link is that item, one
    that several hold places nothing. Any other key an item holds, in any colour scope, places nothing here: never a second identity.
    None when the list does not name the key. An import's Undo leaves a created item (unused), as the booklet entry's does."""
    if letter == 'I':
        found, _ = w.booklet_item(db, number)
        if found is None:
            return None
        if not isinstance(found, tuple):                               # held by born key: reused only as BrickLink's own booklet, sole owner
            row = (lookup.item_row(db, found) or (None, None))[1]
            if not row or (row['born_provider'], row['born_namespace']) != ('bricklink', 'I') or not row['born_key']:
                return None
            return found if _holders(db, 'I', row['born_key']) | {items._merged_target(db, found)} == {items._merged_target(db, found)} else None
        _, key, name = found
        holders = _holders(db, 'I', key)
        if holders:                                                    # reused only when one item holds it, by a confirmed link
            return next(iter(holders)) if len(holders) == 1 and _holders(db, 'I', key, confirmed=True) == holders else None
    else:
        if not has_catalogue(db) or letter not in items.TYPE_KIND:
            return None
        listed = db.execute('SELECT item_no,name FROM catalogue.bricklink_item WHERE item_type=? AND item_no=?', (letter, number)).fetchone()
        if listed is None or _holders(db, letter, number):
            return None
        key, name = listed['item_no'], listed['name']
    item = fetched.create_local_item(db, kind=items.kind_of_type(letter), born_provider='bricklink', born_namespace=letter, born_key=key, name=name,
                                     kind_source='bricklink')
    fetched.add_item_link(db, item, provider='bricklink', provider_kind=letter, provider_key=key, status='matched', method='bricklink_list',
                          origin='bricklink_list')
    return item


def _born_bricklink(db, letter, number):
    """Single place, use it rather than writing a copy: the ids of the live local items born with a BrickLink key (each is its own BrickLink key, `items.bricklink_key`), by id."""
    return [r[0] for r in db.execute("SELECT id FROM main.item WHERE born_provider='bricklink' AND born_namespace=? AND born_key=? AND merged_into IS NULL ORDER BY id",
                                     (letter, number))]


def _place(db, letter, number, colour_key):
    """`(item id, colour id, suggestions, why)` for a BrickLink key through the pooled inverse. A key that names several items, or a colour
    that does, places nothing: the candidates are returned for the person to choose from."""
    colour = None
    if letter == 'P':
        if colour_key in (None, ''):
            return None, None, [], 'The line has no colour'
        try:
            colour = identity._inverse_color(db, 'bricklink', str(colour_key))
        except AmbiguousIdentity:
            return None, None, [], 'The BrickLink colour matches several colours'
        if colour is None:
            return None, None, [], 'The BrickLink colour is not known'
    try:
        found = identity.resolve_inverse(db, letter, number, str(colour_key) if letter == 'P' else None, exhaustive=True)
    except AmbiguousIdentity as exc:
        return None, colour, [_label(db, i) for i in exc.items[:10]], 'The BrickLink number matches several items'
    if found is None:                                  # a local BrickLink-born item is its own BrickLink key (`items.bricklink_key`)
        born = _born_bricklink(db, letter, number)
        if len(born) > 1:
            return None, colour, [_label(db, i) for i in born[:10]], 'The BrickLink number matches several items'
        if born:
            return born[0], colour, [], None
        local = _listed_local(db, letter, number)
        if local is not None:
            return local, colour if letter == 'P' else None, [], None
        return None, colour, [], 'The BrickLink number is not in the catalogue'
    if letter == 'M' and items._row(db, found[0])[0]['kind'] == 'part':     # #150: a BrickLink figure the catalogue knows as a part is a part line (no colour)
        return found[0], found[1], [], None
    return found[0], found[1] if letter == 'P' else None, [], None


def _names(db, queries):
    """`{lower name: set of item ids}` for exact names, from the catalogue's names and the BrickLink item list when it is loaded."""
    wanted = json.dumps(sorted(queries))
    found = defaultdict(set)
    for r in db.execute('SELECT id,lower(name) AS n FROM main.item WHERE merged_into IS NULL AND lower(name) IN (SELECT value FROM json_each(?))', (wanted,)):
        found[r['n']].add(('item', r['id']))
    if has_catalogue(db):
        for r in db.execute('''SELECT id,lower(name) AS n FROM catalogue.item WHERE retired_at IS NULL AND id NOT IN (SELECT id FROM main.item)
                               AND lower(name) IN (SELECT value FROM json_each(?))''', (wanted,)):
            found[r['n']].add(('item', r['id']))
        for r in db.execute('SELECT item_type,item_no,lower(name) AS n FROM catalogue.bricklink_item WHERE lower(name) IN (SELECT value FROM json_each(?))', (wanted,)):
            found[r['n']].add(('bricklink', r['item_type'], r['item_no']))
    return found


def _named_colour(db, row):
    """The colour id of a line's BrickLink colour number; None when the line names none or the number matches several colours."""
    if row.get('color_id') is None:
        return None
    try:
        return identity._inverse_color(db, 'bricklink', str(row['color_id']))
    except AmbiguousIdentity:
        return None


def _name_hits(db, row, hits):
    """`(ids, figure_parts, unheld)` of the hits of an exact name: the items it names, those of them that are a BrickLink figure held as a part (#150), and the BrickLink keys no item holds yet (#154)."""
    ids = set()
    figure_parts = set()
    unheld = set()
    for hit in hits:
        if hit[0] == 'item':
            ids.add(hit[1])
        else:
            try:
                found = identity.resolve_inverse(db, hit[1], hit[2], str(row['color_id']) if hit[1] == 'P' and row.get('color_id') is not None else None, exhaustive=True)
            except AmbiguousIdentity as exc:
                ids.update(exc.items)
                continue
            if found:
                ids.add(found[0])
                if hit[1] == 'M' and items._row(db, found[0])[0]['kind'] == 'part':
                    figure_parts.add(found[0])                          # #150: a BrickLink figure the catalogue holds as a part has no colour
            else:
                unheld.add((hit[1], hit[2]))
    return ids, figure_parts, unheld


def _by_name(db, row, hits):
    """`(item id, colour id, suggestions, why)` of an e-mail line from its exact name (and BrickLink colour name). New branches go into its helpers, not back into this body."""
    colour = _named_colour(db, row)
    ids, figure_parts, unheld = _name_hits(db, row, hits)
    if not ids and len(unheld) == 1:                                   # the name is exactly one BrickLink item and nothing holds it
        local = _listed_local(db, *unheld.pop())
        if local is not None:
            ids.add(local)
    ids = {items._merged_target(db, i) for i in ids}
    if len(ids) == 1:
        item_id = next(iter(ids))
        kind = items.label(db, item_id).kind
        if kind == 'part' and colour is None and item_id in figure_parts and row.get('color_id') is None:
            return item_id, 1, [], None                                # #150: the figure's part line; no colour named means "no colour"; a named one that is not known does not
        if kind == 'part' and colour is None:
            return None, None, [_label(db, item_id)], 'The colour name is not known'
        return item_id, colour if kind == 'part' else None, [], None
    if ids:
        return None, colour, [_label(db, i) for i in sorted(ids)[:10]], 'The name matches several items'
    return None, colour, _near(db, row, colour), 'No item has exactly this name'


SUGGESTED = 10                                                         # as the other candidate lists of a line
WORDS = re.compile('[a-z0-9]+')


def _prefix_hits(db, words):
    """`[(item type, item no)]` of the longest listed name that starts the words at a word boundary (two words at least), in key order."""
    prefixes = [' '.join(words[:n]) for n in range(len(words), 1, -1)]
    if not prefixes:
        return []
    hits = db.execute('SELECT item_type,item_no,lower(name) AS n FROM catalogue.bricklink_item WHERE lower(name) IN (SELECT value FROM json_each(?))',
                      (json.dumps(prefixes),)).fetchall()
    if not hits:
        return []
    longest = max(len(h['n']) for h in hits)
    return sorted(((h['item_type'], h['item_no']) for h in hits if len(h['n']) == longest), key=lambda key: (key[0], key[1]))


def _all_word_hits(db, query):
    """`[(item type, item no)]` of the listed names that hold every word of the query, nearest in length first."""
    tokens = sorted(set(WORDS.findall(query)))
    long_tokens = sorted((t for t in tokens if len(t) >= 3), key=lambda t: -len(t))[:2]
    if len(tokens) < 2 or not long_tokens:
        return []
    clauses = ' AND '.join('lower(name) LIKE ?' for _ in long_tokens)
    near = []
    for h in db.execute(f'SELECT item_type,item_no,lower(name) AS n FROM catalogue.bricklink_item WHERE {clauses} ORDER BY length(name),item_type,item_no LIMIT 400',
                        [f'%{t}%' for t in long_tokens]):
        held = set(WORDS.findall(h['n']))
        if set(tokens) <= held:
            near.append((len(held) - len(tokens), h['n'], h['item_type'], h['item_no']))
    return [(t, n) for _, _, t, n in sorted(near)]


def _holding_items(db, letter, number, row, colour):
    """The item ids that hold a BrickLink key: the pooled inverse, else the local BrickLink-born items, as in `_place`; the candidates when it is ambiguous."""
    try:
        hit = identity.resolve_inverse(db, letter, number, str(row['color_id']) if letter == 'P' and colour is not None else None, exhaustive=True)
        return [hit[0]] if hit else _born_bricklink(db, letter, number)
    except AmbiguousIdentity as exc:
        return list(exc.items)


def _near(db, row, colour):
    """New branches go into its helpers, not back into this body. Suggestions for a line whose name no item has exactly (#155), from the loaded BrickLink item list's names; `[]` when it is not
    loaded. **Suggestions only**: the person chooses, nothing here places a line. In rank order, then name:

    1. *prefix*: the longest name of the list that starts the line's name at a word boundary (two words at least, the whole name included):
       a seller's condition note glued to the end ("Tile, Round 2 x 2 micro scratches"). A prefix can mislead ("Slope, Curved 4 x 1
       Inverted" starts with another part's name), which is why it is only offered;
    2. *all words*: names that hold every word of the line's name, nearest in length first: BrickLink renamed the item (commas, added words).

    Only names that an item holds are offered: a suggestion is an item the person can choose; a BrickLink number no item holds yet is
    placed by its number (#154)."""
    if not has_catalogue(db):
        return []
    query = row.get('name_query') or ''
    found = _prefix_hits(db, query.split()) + _all_word_hits(db, query)
    suggestions, seen = [], set()
    for letter, number in found:
        if len(suggestions) >= SUGGESTED:
            break
        for item_id in _holding_items(db, letter, number, row, colour):
            item_id = items._merged_target(db, item_id)
            if item_id not in seen and len(suggestions) < SUGGESTED:
                seen.add(item_id)
                suggestions.append(_label(db, item_id))
    return suggestions


def _sticker_set(db, number):
    found = [h for h in items.find(db, 'set', number, limit=20) if h['matched_by'] == 'born']
    return found[0]['item_id'] if len(found) == 1 else None


def _project(db, item_id, colour):
    """The item (and colour) in the collection: a line points at a row of the collection, not at the catalogue."""
    items.ensure(db, item_id)
    if colour is not None:
        identity.project_color(db, colour)


# ---------- importing ----------

def _read_document(db, source, text, number, prepared):
    """Everything before the transaction: the checked source, the parsed lines and header, the order number and the digest."""
    if source not in ('email', 'xml', 'api'):
        raise ValueError('Choose email, XML or BrickLink')
    if source == 'api':
        if not re.fullmatch('[0-9]{1,12}', str(number or '')):
            raise ValueError('Use a BrickLink order number')
        raw, header = prepared if prepared is not None else api_data(db, number)
    else:
        if not isinstance(text, str) or not text.strip() or len(text.encode()) > 1024 * 1024:
            raise ValueError('Choose a document up to 1 MiB')
        raw, header = parse_email(db, text) if source == 'email' else parse_xml(text)
    if not raw:
        raise ValueError('No order lines were found')
    number = str(number or header.get('bricklink_order_id') or '').strip() or None
    if number and not re.fullmatch('[0-9]{1,12}', number):
        raise ValueError('Use a BrickLink order number')
    if number and header.get('bricklink_order_id') and str(header['bricklink_order_id']) != number:
        raise ValueError('The document belongs to another BrickLink order')
    body = json.dumps(raw, sort_keys=True) if source == 'api' else '\n'.join(l.strip() for l in text.splitlines() if l.strip())
    return raw, header, number, hashlib.sha256(body.encode()).hexdigest()


def _order_for(db, journal, choice, number, header, cost, stamp):
    """The order the document goes into: a new one, or the chosen one with its empty header fields filled."""
    if choice == 'new':
        if number and db.execute('SELECT 1 FROM main.purchase_order WHERE bricklink_order_id=?', (number,)).fetchone():
            raise ValueError('This BrickLink order exists · choose it in Link to order')
        order_id = db.execute('''INSERT INTO main.purchase_order(bricklink_order_id,store,seller,date_ordered,status,cost,currency,created_at,updated_at)
                                 VALUES(?,?,?,?,?,?,?,?,?)''',
                              (number, header.get('store'), header.get('seller'), header.get('date_ordered'), header.get('status'), cost,
                               header.get('currency'), stamp, stamp)).lastrowid
        journal.created('purchase_order', order_id)
        return order_id
    order_id = int(choice)
    order = get(db, order_id)
    if number and order['bricklink_order_id'] not in (None, number):
        raise ValueError('The chosen order has another BrickLink number')
    if header.get('currency') and order['currency'] not in (None, header['currency']):
        raise ValueError('The currencies differ · choose another order')
    supplied = dict(header, bricklink_order_id=number, cost=cost)
    updates = {key: value for key, value in supplied.items() if key in ('bricklink_order_id', 'store', 'seller', 'date_ordered', 'status') and value is not None and order[key] is None}
    if header.get('currency') and order['currency'] is None:
        updates['currency'] = header['currency']
    if order['cost'] is None and cost is not None:                                      # a cost comes with a currency (same as the order's, or set just above)
        updates['cost'] = cost
    if updates:
        journal.touch('purchase_order', order_id)
        db.execute('UPDATE main.purchase_order SET ' + ','.join(key + '=?' for key in updates) + ',updated_at=? WHERE id=?', (*updates.values(), stamp, order_id))
    return order_id


def _document_for(db, journal, source, text, digest, label, order_id, header, raw, revived, stamp):
    """The source record, then the document: a new draft or the revived one. Returns `(document_id, old_lines)`."""
    payload = json.dumps(dict(header=header, lines=raw) if source == 'api' else dict(text=text), sort_keys=True)
    db.execute("INSERT OR IGNORE INTO main.source_record(source,kind,key,payload,digest,bytes,job_id,fetched_at,status) VALUES('bricklink',?,?,?,?,?,NULL,?,'imported')",
               ('order_document:' + source, digest, payload, hashlib.sha256(payload.encode()).hexdigest(), len(payload.encode()), stamp))
    record = db.execute("SELECT id FROM main.source_record WHERE source='bricklink' AND kind=? AND key=? ORDER BY id LIMIT 1", ('order_document:' + source, digest)).fetchone()[0]
    if not revived:
        document_id = db.execute('''INSERT INTO main.order_document(order_id,source,digest,label,phase,raw_record_id,created_at,updated_at) VALUES(?,?,?,?,'draft',?,?,?)''',
                                 (order_id, source, digest, label or source, record, stamp, stamp)).lastrowid
        journal.created('order_document', document_id)
        return document_id, {}
    document_id = revived['id']
    journal.touch('order_document', document_id)
    db.execute("UPDATE main.order_document SET phase='draft',updated_at=? WHERE id=?", (stamp, document_id))
    # The same text (blank lines aside: the digest ignores them, the line numbers count them) parses to the same lines in the same
    # order, so the old lines are paired with the new ones by position and updated in place, each keeping its line number: nothing
    # is deleted or renumbered, and Undo of the revival puts every row back. Lines that no longer pair (a parser change) refuse it.
    kept = db.execute('SELECT id,line_no FROM main.order_line WHERE document_id=? ORDER BY line_no', (document_id,)).fetchall()
    if len(kept) != len(raw):
        raise ValueError('This document cannot be imported again · its lines no longer match the undone import')
    journal.touch('order_line', *[r['id'] for r in kept])
    return document_id, {row['line_no']: (r['id'], r['line_no']) for row, r in zip(raw, kept)}


_LINE_COLUMNS = ('order_id,document_id,line_no,raw_item_type,raw_item_no,raw_color_id,raw_color_name,raw_name,raw_text,remark,item_id,color_id,sticker_set_item_id,'
                 'condition,state,qty,unit_price,line_total,batch,submitted,suggestions_json,unplaced_reason,updated_at')


def _line_values(db, row, named, order_id, document_id, stamp):
    """One parsed line placed on its item: returns the 23 values of `_LINE_COLUMNS` and the item id (None while it waits for hand matching)."""
    qty = add.quantity(row['qty'])
    condition = CONDITIONS.get(row.get('condition'))
    if condition is None:
        raise ValueError(f"Line {row['line_no']} · choose New or Used")
    unit = price(row.get('unit_price'))
    total = price(row.get('line_total')) if row.get('line_total') is not None else (format(Decimal(unit) * qty, 'f') if unit is not None else None)
    letter, number_ = row.get('item_type'), row.get('item_no')
    try:
        colour_key = int(row['color_id']) if row.get('color_id') not in (None, '') else None
    except (TypeError, ValueError):
        raise ValueError(f"Line {row['line_no']} · the colour must be a BrickLink colour number") from None
    if letter and number_:
        item_id, colour, suggestions, why = _place(db, letter, number_, colour_key)
    elif row.get('name_query'):
        item_id, colour, suggestions, why = _by_name(db, row, named.get(row['name_query'], ()))
    else:
        item_id, colour, suggestions, why = None, None, [], 'The line names no item'
    sticker = _sticker_set(db, row['sticker_set_no']) if row.get('sticker_set_no') else None
    if item_id is not None:
        _project(db, item_id, colour)
    if sticker is not None:
        items.ensure(db, sticker)
    values = (order_id, document_id, row['line_no'], letter, number_, colour_key, row.get('colour_name'), row.get('name'), row.get('raw_text'),
              row.get('remark') or '', item_id, colour, sticker, condition, 'matched' if item_id is not None else 'by_hand', qty, unit, total,
              row.get('batch'), row.get('submitted'), json.dumps(suggestions) if suggestions else None, None if item_id is not None else why, stamp)
    return values, item_id


def import_document(db, source, text='', *, choice='new', number=None, label=None, prepared=None):
    """Import one document as a draft. Returns `dict(order_id, document_id, duplicate, event_id, placed, unplaced)`: how many lines were
    placed on an item and how many wait for hand matching. The same document again answers `duplicate` and writes nothing, unless it was
    undone: an undone document is not a duplicate, importing the same text again brings it back as a draft with its lines placed anew (#155).
    New branches go into the helpers (`_read_document`, `_order_for`, `_document_for`, `_line_values`), not back into this body."""
    raw, header, number, digest = _read_document(db, source, text, number, prepared)
    with transaction(db):
        found = db.execute('SELECT order_id,id,phase FROM main.order_document WHERE source=? AND digest=? ORDER BY phase=\'undone\', id', (source, digest)).fetchall()
        existing = next((r for r in found if r['phase'] != 'undone'), None)
        revived = None if existing else next((r for r in found if choice == 'new' or int(choice) == r['order_id']), None)
        if existing:
            if choice != 'new' and int(choice) != existing['order_id']:
                raise ValueError('This document already belongs to another order')
            return dict(order_id=existing['order_id'], document_id=existing['id'], duplicate=True, event_id=None, placed=0, unplaced=0)
        stamp = stamp_now()
        journal = Journal(db)
        cost = price(header.get('cost'))
        if not header.get('currency'):
            cost = None                                                       # a cost needs its currency; a currency may stand without a cost
        if revived:                                                           # back into its order, through the same checks and header fill as a chosen order
            choice = revived['order_id']
        order_id = _order_for(db, journal, choice, number, header, cost, stamp)
        document_id, old_lines = _document_for(db, journal, source, text, digest, label, order_id, header, raw, revived, stamp)
        queries = {r['name_query'] for r in raw if r.get('name_query')}
        named = _names(db, queries) if queries else {}
        placed = unplaced = 0
        for raw_row in raw:
            row = dict(raw_row)
            values, item_id = _line_values(db, row, named, order_id, document_id, stamp)
            placed += item_id is not None
            unplaced += item_id is None
            if row['line_no'] in old_lines:                                   # a revived document: the same line, placed anew
                line_id, kept_no = old_lines[row['line_no']]
                values = values[:2] + (kept_no,) + values[3:]                 # the line keeps its number: Undo never renumbers
                db.execute('UPDATE main.order_line SET ' + ','.join(c + '=?' for c in _LINE_COLUMNS.split(',')) + ',confirmed_via=NULL,paired_line_id=NULL WHERE id=?', (*values, line_id))
            else:
                line_id = db.execute(f'INSERT INTO main.order_line({_LINE_COLUMNS}) VALUES({",".join("?" * 23)})', values).lastrowid
                journal.created('order_line', line_id)
        journal.context(order_id=order_id, document_id=document_id, lines=len(raw), placed=placed, unplaced=unplaced)
        event = journal.write('import', order_id)
        return dict(order_id=order_id, document_id=document_id, duplicate=False, event_id=event, placed=placed, unplaced=unplaced)


def _document_currency(db, source, payload):
    """The currency a stored document names, read again from its raw payload (`source_record`), or None."""
    try:
        body = json.loads(payload)
        if source == 'api':
            return (body.get('header') or {}).get('currency')
        return (parse_email(db, body['text']) if source == 'email' else parse_xml(body['text']))[1].get('currency')
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def fill_currencies(db):
    """Give a stored order the currency its raw documents name (`order_document.raw_record_id` -> `source_record`), when it has none and they
    agree: orders stored before a currency could stand without a total. One audited, undoable event per order; an order with no document, none
    that names a currency or two that differ is left as it is. Returns the ids filled. Safe to run again."""
    done = []
    for order_id in [r[0] for r in db.execute('SELECT id FROM main.purchase_order WHERE currency IS NULL ORDER BY id')]:
        found = {_document_currency(db, source, payload) for source, payload in db.execute(
            """SELECT d.source,r.payload FROM main.order_document d JOIN main.source_record r ON r.id=d.raw_record_id
               WHERE d.order_id=? AND d.phase!='undone'""", (order_id,))} - {None, ''}
        if len(found) != 1:
            continue
        with transaction(db):
            journal = Journal(db)
            journal.touch('purchase_order', order_id)
            db.execute('UPDATE main.purchase_order SET currency=?,updated_at=? WHERE id=? AND currency IS NULL', (found.pop(), stamp_now(), order_id))
            journal.context(order_id=order_id)
            journal.write('currency', order_id)
        done.append(order_id)
    return done


def match(db, order_id, line_id, *, item_id=None, color_id=None, item_type=None, item_no=None, listed_only=False):
    """Place a draft line by hand: the item the person chose (an id from the catalogue search or a candidate), or a typed number that
    names exactly one item. A part needs its colour. `listed_only` (the API's BrickLink key that names no item): only a local item for a
    number the BrickLink item list names, never a number of another provider."""
    if item_id is not None:
        found = add.lookup(db, item_id)
        if not found:
            raise ValueError('Choose an identity from the catalogue')
        item_id, kind = found['item_id'], found['kind']
        via = 'search'
    else:
        try:
            kind = items.kind_of_type(str(item_type or '').upper())
        except errors.ValidationFailed:
            raise ValueError('Choose an item type') from None
        number = str(item_no or '').strip()
        if not add.NUMBER.fullmatch(number):
            raise ValueError('Choose an identity from the catalogue')
        item_id = None if listed_only else add._pick(db, kind, number)
        via = 'number'
    colour = int(color_id) if kind == 'part' and color_id not in (None, '') else None
    if kind == 'part' and (colour is None or not add._colour_known(db, colour)):
        raise ValueError('Choose a colour')
    with transaction(db):
        row = db.execute('SELECT l.*,d.phase FROM main.order_line l JOIN main.order_document d ON d.id=l.document_id WHERE l.id=? AND l.order_id=?', (line_id, order_id)).fetchone()
        if not row or row['phase'] != 'draft':
            raise ValueError('Reopen this document before matching lines')
        if item_id is None:                                            # a number only the BrickLink item list knows (#154): its local item
            item_id = _listed_local(db, items.type_of_kind(kind), number)
            if item_id is None:
                raise ValueError('Choose an identity from the catalogue')
        _project(db, item_id, colour)
        journal = Journal(db)
        journal.touch('order_line', line_id)
        db.execute("UPDATE main.order_line SET item_id=?,color_id=?,state='confirmed',confirmed_via=?,suggestions_json=NULL,unplaced_reason=NULL,updated_at=? WHERE id=?",
                   (item_id, colour, via, stamp_now(), line_id))
        journal.context(order_id=order_id, line_id=line_id, item_id=item_id)
        return journal.write('match', order_id)


def line_key(row):
    return row['item_id'], row['color_id'], row['condition']


def _ready_for_review(rows):
    """True when every line is matched or confirmed, has an item, and a part has its colour."""
    return not any(r['state'] not in ('matched', 'confirmed') or r['item_id'] is None or (r['kind'] == 'part' and r['color_id'] is None) for r in rows)


def _pair(db, journal, current, existing, pairs):
    """Pair each new line of the document with a saved line of the same item, colour and condition, each saved line once."""
    pairs = {int(k): int(v) for k, v in (pairs or {}).items() if v not in ('', None)}
    if len(set(pairs.values())) != len(pairs):
        raise ValueError('Pair an existing line only once')
    for new, old in pairs.items():
        if new not in current or old not in existing or line_key(current[new]) != line_key(existing[old]):
            raise ValueError('Pairs must share item, colour and condition')
        journal.touch('order_line', new)
        db.execute('UPDATE main.order_line SET paired_line_id=?,updated_at=? WHERE id=?', (old, stamp_now(), new))


def phase(db, order_id, document_id, action, pairs=None):
    # New branches go into the helpers (`_ready_for_review`, `_pair`), not back into this body.
    transitions = {'review': ('draft', 'reviewed'), 'reopen': ('reviewed', 'draft'), 'save': ('reviewed', 'saved')}
    if action not in transitions:
        raise ValueError('Choose a document action')
    before, after = transitions[action]
    with transaction(db):
        doc = db.execute('SELECT * FROM main.order_document WHERE id=? AND order_id=?', (document_id, order_id)).fetchone()
        if not doc or doc['phase'] != before:
            raise ValueError('The document phase changed · review it again')
        journal = Journal(db)
        rows = lines(db, order_id)
        current = {r['id']: r for r in rows if r['document_id'] == document_id}
        if action == 'review' and not _ready_for_review(current.values()):
            raise ValueError('Match each unresolved line before finishing the review')
        if action == 'save':
            _pair(db, journal, current, {r['id']: r for r in rows if _is_saved(r)}, pairs)
        journal.touch('order_document', document_id)
        db.execute('UPDATE main.order_document SET phase=?,updated_at=? WHERE id=?', (after, stamp_now(), document_id))
        journal.context(order_id=order_id, document_id=document_id)
        return journal.write(action, order_id)


def received(db, order_id, counts):
    with transaction(db):
        current = {r['id']: r for r in saved_lines(db, order_id)}
        journal = Journal(db)
        total = 0
        for key, value in counts.items():
            key = int(key)
            if not re.fullmatch('[0-9]{1,5}', str(value)):
                raise ValueError('Received count must be a whole number')
            value = int(value)
            row = current.get(key)
            if not row or not row['allocated'] <= value <= row['qty']:
                raise ValueError('Received count must be between allocated and ordered')
            if value == row['received']:
                continue
            stamp = stamp_now()
            journal.touch('line_receipt', key)
            db.execute('INSERT INTO main.line_receipt(line_id,received,updated_at) VALUES(?,?,?) ON CONFLICT(line_id) DO UPDATE SET received=excluded.received,updated_at=excluded.updated_at',
                       (key, value, stamp))
            journal.created('line_receipt_log', db.execute('INSERT INTO main.line_receipt_log(line_id,at,old,new) VALUES(?,?,?,?)', (key, stamp, row['received'], value)).lastrowid)
            total += value - row['received']
        journal.context(order_id=order_id, quantity=total)
        return journal.write('received', order_id)


def destinations(db, saved):
    """For each saved line, the copy gaps it could fill: the Workbench's gaps (a loose figure's own parts are not an order's concern),
    matched by item and colour, a booklet or box by the set's BrickLink number."""
    kinds = [r for r in saved if r.get('kind') in w.BOOKLET_KIND.values() and r['item_id'] is not None]
    numbers = w._booklet_numbers(db, kinds) if kinds else {}
    index = defaultdict(list)
    for gap in w.gaps(db):
        if gap['target'] != 'stock-part':
            index[gap['key']].append(gap)
    result = {}
    for r in saved:
        usable = r['state'] in ('matched', 'confirmed') and r['item_id'] is not None
        key = w.stock_key(dict(kind=r['kind'], item_id=r['item_id'], color_id=r['color_id']), numbers) if usable else None
        result[r['id']] = index.get(key, []) if usable and not (key[1] is None and r['kind'] in w.BOOKLET_KIND.values()) else []
    return result


def _to_copy(db, journal, line, choice, amount):
    """Fill a copy gap with `amount` of a line: `(allocation values, copy id)`. The single place for it: use it rather than writing a copy."""
    gap = w.requested_gap(db, dict(kind=line['kind'], item_id=line['item_id'], color_id=line['color_id']), choice['copy_id'], choice['target'], choice['target_id'])
    if not gap or amount > gap['need']:
        raise ValueError('The copy gap changed · review the allocation')
    w.reduce_gap(db, journal, gap, amount, update_completeness=False)
    return (dict(kind=GAP_KINDS[gap['target']], copy_id=gap['copy_id'], intent_before=gap['need'], intent_after=gap['need'] - amount,
                 copy_part_id=gap['target_id'] if gap['target'] == 'part' else None,
                 copy_figure_id=gap['target_id'] if gap['target'] == 'figure' else None), gap['copy_id'])


def _to_stock(db, journal, line, choice, amount):
    """Place `amount` of a line into loose stock: the allocation values. The single place for it: use it rather than writing a copy."""
    storage = choice.get('storage_id') or None
    lot = choice.get('lot_id') or None
    if storage:
        from .ledger import require_storage
        require_storage(db, storage)
    if lot and not db.execute('SELECT 1 FROM main.lot WHERE id=? AND archived_at IS NULL', (lot,)).fetchone():
        raise ValueError('Lot is unavailable')
    change = stock_module.add_loose(db, item_id=line['item_id'], color_id=line['color_id'], quantity=amount, condition=line['condition'],
                                    storage_id=storage, lot_id=lot)
    w._note_added(journal, change)
    return dict(stock_id=change['id'], kind={'minifigure': 'loose_figure', 'part': 'loose_part'}.get(line['kind'], 'loose_other'))


def allocate(db, order_id, chosen):
    # New branches go into the helpers (`_to_copy`, `_to_stock`), not back into this body.
    if not chosen or len(chosen) > 1000:
        raise ValueError('Choose up to 1000 allocations')
    with transaction(db):
        saved = {r['id']: r for r in saved_lines(db, order_id)}
        journal = Journal(db)
        confirm = uuid4().hex
        affected, total, placed = set(), 0, set()
        for choice in chosen:
            line = saved.get(int(choice['line_id']))
            amount = add.quantity(choice['quantity'])
            if not line or line['state'] not in ('matched', 'confirmed') or line['item_id'] is None:
                raise ValueError('Match the line before allocating')
            if amount > line['received'] - line['allocated']:
                raise ValueError('Received quantity changed · review the allocation')
            target = choice['target_type']
            values = dict(confirm_id=confirm, order_id=order_id, line_id=line['id'], qty=amount, state='applied', created_at=stamp_now(), applied_at=stamp_now(),
                          target_kind=target, item_id=line['item_id'], color_id=line['color_id'])
            if target == 'copy':
                extra, copy_id = _to_copy(db, journal, line, choice, amount)
                affected.add(copy_id)
                values.update(extra)
            elif target == 'stock':
                values.update(_to_stock(db, journal, line, choice, amount))
                placed.add(line['item_id'])
            else:
                raise ValueError('Choose a copy gap or loose stock')
            journal.created('allocation', db.execute(f'INSERT INTO main.allocation({",".join(values)}) VALUES({",".join("?" * len(values))})', tuple(values.values())).lastrowid)
            line['allocated'] += amount
            total += amount
        for copy_id in sorted(affected):
            w._recompute(db, journal, copy_id)
        journal.guard(*affected)
        journal.context(order_id=order_id, quantity=total)
        event = journal.write('allocate', order_id)
    pictures.queue_missing(db, placed)                            # #183: items placed into loose stock; after the write commits, an Undo leaves a harmless job
    return event


def reconcile(db, order_id):
    with transaction(db):
        data = detail(db, order_id)
        if not data['saved'] or any(r['state'] == 'held' or r['received'] != r['allocated'] for r in data['saved']) or any(d['phase'] in ('draft', 'reviewed') for d in data['documents']):
            raise ValueError('Finish reviews and allocate every received piece before reconciling')
        journal = Journal(db)
        journal.touch('purchase_order', order_id)
        db.execute("UPDATE main.purchase_order SET status='Reconciled',updated_at=? WHERE id=?", (stamp_now(), order_id))
        journal.context(order_id=order_id)
        return journal.write('reconcile', order_id)


def hold(db, order_id, line_id, held):
    if type(held) is not bool:
        raise ValueError('Choose hold or release')
    with transaction(db):
        row = next((r for r in saved_lines(db, order_id) if r['id'] == line_id), None)
        if not row or row['state'] not in ('matched', 'confirmed', 'held'):
            raise ValueError('Choose a matched saved line')
        journal = Journal(db)
        journal.touch('order_line', line_id)
        db.execute('UPDATE main.order_line SET state=?,updated_at=? WHERE id=?', ('held' if held else 'confirmed', stamp_now(), line_id))
        journal.context(order_id=order_id, line_id=line_id)
        return journal.write('hold' if held else 'release', order_id)


def short_lines(db, order_id):
    """`(kept, skipped)` of the saved lines still short: `kept` is `[(line, (letter, number, colour))]`, `skipped` the lines the BrickLink key
    cannot name (no confirmed number or colour). The single place for which lines a short list carries: use it instead of writing a copy."""
    kept, skipped = [], []
    for r in saved_lines(db, order_id):
        if r['received'] >= r['qty']:
            continue
        try:
            letter, number, colour = items.bricklink_key(db, r['item_id'], r['color_id'])
        except errors.Unidentified:
            skipped.append(dict(line_no=r['line_no'], raw_item_no=r['raw_item_no'], why='no BrickLink number'))
            continue
        if r['color_id'] is not None and colour is None:
            skipped.append(dict(line_no=r['line_no'], raw_item_no=r['raw_item_no'], why='no BrickLink colour'))
            continue
        kept.append((r, (letter, number, colour)))
    return kept, skipped


def short_export(db, order_id):
    """The BrickLink wanted-list XML of what is still short: `dict(xml, skipped)`. A line the BrickLink key cannot name (no confirmed number
    or colour) is left out and listed."""
    get(db, order_id)
    root = ET.Element('INVENTORY')
    kept, skipped = short_lines(db, order_id)
    for r, (letter, number, colour) in kept:
        item = ET.SubElement(root, 'ITEM')
        for key, value in (('ITEMTYPE', letter), ('ITEMID', number), ('COLOR', colour if letter == 'P' else None), ('MINQTY', r['qty'] - r['received']),
                           ('CONDITION', LETTERS.get(r['condition']))):
            if value is not None:
                ET.SubElement(item, key).text = str(value)
    return dict(xml=ET.tostring(root, encoding='unicode'), skipped=skipped)


def short_xml(db, order_id):
    return short_export(db, order_id)['xml']


def allocation_review(db, order_id):
    get(db, order_id)
    saved = [r for r in decorate_lines(db, lines(db, order_id)) if _is_saved(r)]    # decorate every line first, as before: the gap table reads them all
    where = destinations(db, saved)
    return [dict(id=r['id'], line=r, available=r['received'] - r['allocated'], destinations=where[r['id']]) for r in saved]


def allocation_history(db, order_id):
    get(db, order_id)
    return allocation_rows(db, order_id, decorate_lines(db, lines(db, order_id)))


def retry_allocations(db, order_id, chosen):
    # Allocations are atomic: a failed confirm has no pending effects to resume.
    # A client retries its reviewed choices against the current counts and gaps.
    return allocate(db, order_id, chosen)


# ---------- undo ----------

def _current(db, table, rows):
    key = KEYS.get(table, 'id')
    return [dict(r) for r in db.execute(f'SELECT * FROM main.{table} WHERE {key} IN (SELECT value FROM json_each(?)) ORDER BY {key}',
                                       (json.dumps([r[key] for r in rows]),))]


def _refuse_changed(db, pairs, mine):
    """Refuse when an order row or a copy's status differs from what the save left. The single place for it: use it rather than writing a copy."""
    for old, new in mine:
        if _current(db, new['table'], new['rows']) != new['rows']:
            raise ValueError(CHANGED)
    for old, new in pairs:
        if new['table'] == 'guard' and copy_guard(db, [g['id'] for g in new['rows']]) != [dict(g, copy=as_current('copy', g['copy'])) for g in new['rows']]:   # a pre-4.7 receipt lacks checked_by
            raise ValueError('The copy status changed after saving · review it before undoing')


def _refuse_receipts(db, tables):
    """Refuse a received count taken back below what is allocated. The single place for it: use it rather than writing a copy."""
    if 'line_receipt' in tables:
        old, new = tables['line_receipt']
        was = {r['line_id']: r['received'] for r in old['rows']}
        for row in new['rows']:
            live = db.execute(f'SELECT coalesce(sum(qty),0) FROM main.allocation WHERE line_id=? AND state IN {LIVE}', (row['line_id'],)).fetchone()[0]
            if live > was.get(row['line_id'], 0):
                raise ValueError('Undo the allocations before the received count')


def _refuse_documents(db, tables):
    """Refuse a document undo while allocations, counts or a paired document depend on it. The single place for it: use it rather than writing a copy."""
    if 'order_document' in tables:
        old, new = tables['order_document']
        was = {r['id']: r['phase'] for r in old['rows']}
        documents = sorted({r['id'] for r in new['rows'] if was.get(r['id']) != 'saved'})
        if documents:
            marks = json.dumps(documents)
            if db.execute(f'''SELECT 1 FROM main.allocation a JOIN main.order_line l ON l.id=a.line_id WHERE l.document_id IN (SELECT value FROM json_each(?))
                             AND a.state IN {LIVE}''', (marks,)).fetchone():
                raise ValueError('Undo allocations before undoing the document')
            if db.execute('''SELECT 1 FROM main.line_receipt r JOIN main.order_line l ON l.id=r.line_id WHERE l.document_id IN (SELECT value FROM json_each(?))
                             AND r.received>0''', (marks,)).fetchone():
                raise ValueError('Undo received counts before undoing the document')
            if db.execute('''SELECT 1 FROM main.order_line p JOIN main.order_line l ON l.id=p.paired_line_id JOIN main.order_document d ON d.id=p.document_id
                             WHERE l.document_id IN (SELECT value FROM json_each(?)) AND d.phase='saved' AND p.document_id NOT IN (SELECT value FROM json_each(?))''',
                          (marks, marks)).fetchone():
                raise ValueError('Undo the paired document first')


def _refuse_match(db, event, tables):
    """Refuse a match undo once its line left the draft or has counts or allocations. The single place for it: use it rather than writing a copy."""
    if event['field'] == 'match' and 'order_line' in tables:
        marks = json.dumps([r['id'] for r in tables['order_line'][1]['rows']])
        if db.execute("""SELECT 1 FROM main.order_line l JOIN main.order_document d ON d.id=l.document_id WHERE l.id IN (SELECT value FROM json_each(?))
                         AND d.phase!='draft'""", (marks,)).fetchone():
            raise ValueError('Reopen the document before undoing a match')
        if db.execute(f"""SELECT 1 FROM main.allocation WHERE line_id IN (SELECT value FROM json_each(?)) AND state IN {LIVE}
                          UNION ALL SELECT 1 FROM main.line_receipt WHERE line_id IN (SELECT value FROM json_each(?)) AND received>0""", (marks, marks)).fetchone():
            raise ValueError('Undo the counts and allocations before undoing a match')


def _put_back(db, mine, stamp):
    """Write the order rows of a save back. The single place for it: use it rather than writing a copy."""
    for old, new in reversed(mine):
        table, key = new['table'], KEYS.get(new['table'], 'id')
        was = {r[key]: r for r in old['rows']}
        for row in new['rows']:
            previous = was.get(row[key])
            if previous is not None:
                names = [c for c in previous if c != key]
                db.execute(f'UPDATE main.{table} SET ' + ','.join(c + '=?' for c in names) + f' WHERE {key}=?', (*[previous[c] for c in names], row[key]))
            elif table == 'order_document':
                db.execute("UPDATE main.order_document SET phase='undone',updated_at=? WHERE id=?", (stamp, row['id']))
            elif table == 'allocation':
                db.execute("UPDATE main.allocation SET state='undone',undone_at=? WHERE id=?", (stamp, row['id']))
            elif table == 'line_receipt':
                db.execute('UPDATE main.line_receipt SET received=0,updated_at=? WHERE line_id=?', (stamp, row['line_id']))
            # An imported order, its lines, the raw record and the receipt log stay: undo deactivates the document, never erases it.


def _undo(db, event, via, actor):
    """Put an order save back. Refused whole when an order row, a copy's status or any row the save changed differs from what it left."""
    # New branches go into the helpers (`_refuse_*`, `_put_back`), not back into this body.
    before, after = (json.loads(event[name]) for name in ('old_value', 'new_value'))
    before, after = ([dict(entry, rows=[as_current(entry['table'], r) for r in entry['rows']]) for entry in entries] for entries in (before, after))   # a 4.1 receipt lacks the added columns
    pairs = list(zip(before, after))
    mine = [(o, n) for o, n in pairs if n['table'] in ORDER_TABLES]
    _refuse_changed(db, pairs, mine)
    tables = {n['table']: (o, n) for o, n in mine}
    _refuse_receipts(db, tables)
    _refuse_documents(db, tables)
    _refuse_match(db, event, tables)
    rest = [(o, n) for o, n in pairs if n['table'] not in ORDER_TABLES and n['table'] != 'guard']
    _put_back(db, mine, stamp_now())
    return collection._undo_collection(db, dict(event, old_value=json.dumps([o for o, _ in rest]), new_value=json.dumps([n for _, n in rest])), via, actor)


for _field in ('import', 'match', 'review', 'reopen', 'save', 'received', 'allocate', 'hold', 'release', 'reconcile', 'currency'):
    undoing.register(ENTITY, _field, _undo)


def undo(db, event_id):
    """Undo an order save by its event id; a second Undo of the same save does nothing."""
    row = db.execute('SELECT entity_kind FROM main.event WHERE id=?', (int(event_id),)).fetchone()
    if row is None or row['entity_kind'] != ENTITY:
        raise ValueError('Save is unavailable')
    return undoing.undo_event(db, int(event_id), via='app')


def undo_history(db, event_id):
    """Undo from the order's history list; a save already undone says so."""
    with transaction(db):
        if undo(db, event_id)['already_undone']:
            raise ValueError('This save has already been undone')
