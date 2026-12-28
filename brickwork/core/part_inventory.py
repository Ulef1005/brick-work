"""Part Spotter on the 4.0 store (M.8e, issue #110): photo proposals and atomic inventory batches.

A batch is one `part_inventory:<batch>` receipt event holding the stock changes `stock.add_loose` made (rows before and after), the lot
it created, the photos it kept and the identification records it wrote; Undo (`core/undo.py`) takes the stock back, archives the lot,
the photos and the records, and writes `event_undo`. It is refused when the stock changed since (undo the later save first).
The recognition call itself (Brickognize, `/workbench/part-to-inventory/detect`) is Identify's (M.8h, `core/identify.py`): `candidates` here
is its mapping of predictions to items.
For the review step `known_colours` and `existing_rows` say which colours a part comes in and where it already sits; a piece may carry its own
condition and storage, or go `into` one of those rows, and a row that changed since refuses the whole batch (`StaleTarget`).
`offered_colours` is the list for the part's 3D page: the known colours without the two that are no colour.
"""
import base64
import json
from collections import namedtuple

from . import add, collection, identify, pictures, stickers, stock
from . import undo as undoing
from .admin import audit, audit_returning_id
from .currency import display_currency
from .media import media_root
from .transaction import transaction
from ..store4.connect import has_catalogue, now as stamp_now

CONDITIONS = {'U': 'used', 'N': 'new', 'used': 'used', 'new': 'new'}
NO_COLOUR_IDS = (1, 2)                      # "[No Color/Any Color]" and "[Unknown]"

# One checked piece of a batch; `into` is the stock row it goes onto (its lot and storage) or None.
_Checked = namedtuple('_Checked', 'piece identity colour quantity sticker condition storage_id into')


class StaleTarget(ValueError):
    """The row a piece was to go `into` no longer holds; `stock_id` and `piece` say which, so the screen can send the person back to it."""

    def __init__(self, row, stock_id, piece):
        super().__init__(f'That stock changed · {row} · review the piece again')
        self.stock_id, self.piece = stock_id, piece


def options(db):
    return dict(colours=add.colors(db),
                lots=[dict(r, created_date=(r['created_at'] or '')[:10]) for r in db.execute(
                    '''SELECT l.*,coalesce(sum(s.quantity),0) AS quantity FROM main.lot l LEFT JOIN main.stock s ON s.lot_id=l.id AND s.archived_at IS NULL
                       WHERE l.archived_at IS NULL GROUP BY l.id ORDER BY l.name,l.id''')],
                storages=[dict(r) for r in db.execute('SELECT * FROM main.storage WHERE archived_at IS NULL ORDER BY name,id')],
                places=[dict(r) for r in db.execute('SELECT id,name FROM main.place WHERE archived_at IS NULL ORDER BY name,id')],
                currency=display_currency(db))


def candidates(db, predictions):
    """`(choices, unresolved)` for recognition predictions of parts and minifigures: `core/identify.py` maps each number to an item (never
    guessing between several) and adds what you already hold of it."""
    return identify.candidates(db, predictions)


def keep_photo(db, root, item_id, color_id, content, *, stock_id=None, copy_id=None):
    """An own photo of the piece or set: the file under data/images/own, the row in `photo` (on the stock row or the copy). Returns the photo id.
    Add's photo mode keeps its photo the same way."""
    with collection.decoded_photo(content) as image:                   # the upload guards of an own photo (#1280)
        return collection._store_photo(db, root, collection._photo_id(), image, item_id, color_id, copy_id, stock_id, None)


def _loose_rows(db, item_id):
    """The live loose rows of a part, most first; one query, shared so the colour counts and the "add here" rows cannot disagree."""
    return [dict(r) for r in db.execute('''SELECT s.id AS stock_id, s.color_id, s.quantity, s.condition, s.storage_id, st.name AS storage, s.lot_id, l.name AS lot
                                           FROM main.stock s LEFT JOIN main.storage st ON st.id=s.storage_id LEFT JOIN main.lot l ON l.id=s.lot_id
                                           WHERE s.kind='part' AND s.item_id=? AND s.archived_at IS NULL AND s.quantity>0
                                           ORDER BY s.quantity DESC, st.name, s.id''', (item_id,))]


def owned_counts(db, item_ids):
    """`{item id: pieces}`: live copies plus live loose stock, over all colours, in one query; an item with nothing is left out."""
    return {r[0]: r[1] for r in db.execute('''SELECT item_id, sum(n) FROM (
        SELECT item_id, count(*) AS n FROM main.copy WHERE archived_at IS NULL AND item_id IN (SELECT value FROM json_each(:ids)) GROUP BY item_id
        UNION ALL SELECT item_id, coalesce(sum(quantity), 0) FROM main.stock WHERE archived_at IS NULL AND item_id IN (SELECT value FROM json_each(:ids))
        GROUP BY item_id) GROUP BY item_id HAVING sum(n)>0''', {'ids': json.dumps(list(item_ids))})}


def known_colours(db, item_id):
    """`{colours, single, known}`: the colours the catalogue knows a part in plus those owned, so the review can preselect. `single` is set only
    when the catalogue knows exactly one and nothing owned says otherwise; a wish is not owned. Each colour also says whether the catalogue knows
    the part in it (`in_catalogue`) and whether it is transparent (`is_trans`)."""
    catalogue = set()
    if has_catalogue(db):
        catalogue = {r[0] for r in db.execute('''SELECT color_id FROM catalogue.element WHERE item_id=:i
                                                 UNION SELECT color_id FROM catalogue.inventory_part WHERE item_id=:i''', {'i': item_id})}
    rows = _loose_rows(db, item_id)
    owned = {r['color_id'] for r in rows} | {r[0] for r in db.execute(
        '''SELECT p.color_id FROM main.copy_part p JOIN main.copy c ON c.id=p.copy_id
           WHERE p.item_id=:i AND p.retired_at IS NULL AND p.quantity>coalesce(p.missing,0) AND c.archived_at IS NULL
           UNION SELECT p.color_id FROM main.stock_part p JOIN main.stock s ON s.id=p.stock_id
           WHERE p.item_id=:i AND p.retired_at IS NULL AND p.quantity>coalesce(p.missing,0) AND s.archived_at IS NULL''', {'i': item_id})}
    ids = catalogue | owned
    wanted = json.dumps(sorted(ids))
    names = {r['id']: (r['name'], r['rgb'], r['is_trans'])
             for r in db.execute('SELECT id, name, rgb, is_trans FROM main.color WHERE id IN (SELECT value FROM json_each(?))', (wanted,))}
    if ids - set(names) and has_catalogue(db):                  # a colour the collection has not projected yet
        for r in db.execute('SELECT id, name, rgb, is_trans FROM catalogue.color WHERE id IN (SELECT value FROM json_each(?))', (wanted,)):
            names.setdefault(r['id'], (r['name'], r['rgb'], r['is_trans']))
    colours = []
    for colour in ids:
        name, rgb, is_trans = names.get(colour, (f'Colour {colour}', None, False))
        held = [{k: v for k, v in r.items() if k != 'color_id'} for r in rows if r['color_id'] == colour]
        colours.append(dict(color_id=colour, name=name, rgb=rgb, owned=sum(r['quantity'] for r in held), rows=held,
                            in_catalogue=colour in catalogue, is_trans=bool(is_trans)))
    colours.sort(key=lambda c: (c['name'], c['color_id']))
    single = next(iter(catalogue)) if len(catalogue) == 1 and not owned - catalogue else None
    return dict(colours=colours, single=single, known=bool(colours))


def offered_colours(db, item_id):
    """The colours of `known_colours` a part's 3D page can paint it in; the empty list means "no known colour"."""
    return [c for c in known_colours(db, item_id)['colours'] if c['color_id'] not in NO_COLOUR_IDS]


def existing_rows(db, item_id, color_id, condition):
    """`{rows, total, other_conditions}`: where the same part, colour and condition already sits, so a piece can be added there (`chosen.into`)."""
    wanted = CONDITIONS.get(condition)
    if wanted is None:
        raise ValueError('Choose used or new')
    rows, other = [], {}
    for r in _loose_rows(db, item_id):
        if r.pop('color_id') != color_id:
            continue
        if r['condition'] == wanted:
            rows.append(r)
        else:
            key = r['condition'] or 'not recorded'
            other[key] = other.get(key, 0) + r['quantity']
    return dict(rows=rows, total=sum(r['quantity'] for r in rows), other_conditions=other)


def _row_words(db, stock_id):
    """A stock row in the person's words for a refusal; it must never raise, or the refusal itself would be lost."""
    try:
        row = db.execute('''SELECT s.item_id, c.name AS colour, coalesce(st.name, l.name) AS place FROM main.stock s LEFT JOIN main.color c ON c.id=s.color_id
                            LEFT JOIN main.storage st ON st.id=s.storage_id LEFT JOIN main.lot l ON l.id=s.lot_id WHERE s.id=?''', (stock_id,)).fetchone()
        if row:
            found = dict(add.lookup(db, row['item_id']) or {})
            words = str(found.get('number') or found.get('item_no') or found.get('name') or row['item_id'])
            words += f' in {row["colour"]}' if row['colour'] else ''
            return words + (f', {row["place"]}' if row['place'] else '')
    except Exception:
        pass
    return f'row {stock_id[:40]}'


def _row_id(value):
    """The id of a row as the page sends it; None or '' is none."""
    if value is None or value == '':
        return None
    if not isinstance(value, str):
        raise ValueError('Choose an available row')
    return value


def _storage(db, storage_id):
    """A chosen storage, checked; None or '' is no storage."""
    storage_id = _row_id(storage_id)
    if storage_id is None:
        return None
    from .ledger import require_storage
    require_storage(db, storage_id)
    return storage_id


def _target_row(db, piece, stock_id, identity, colour, condition):
    """The row `chosen.into` names, if it still holds for this piece; else `StaleTarget`."""
    chosen = piece['chosen']
    row = db.execute("SELECT lot_id, storage_id FROM main.stock WHERE id=? AND kind='part' AND item_id=? AND color_id IS ? AND condition IS ? AND archived_at IS NULL",
                     (stock_id, identity['item_id'], colour, condition)).fetchone()
    if row is None or identity['kind'] != 'part' or ('storage_id' in chosen and _row_id(chosen['storage_id']) != row['storage_id']):
        raise StaleTarget(_row_words(db, stock_id), stock_id, piece['id'])
    return row


def _validated(db, pieces, condition, storage_id):
    """The `_Checked` pieces of a batch; the first piece that does not hold refuses the batch. `condition` and `storage_id` are the batch's."""
    storage_id = _storage(db, storage_id)
    validated = []
    for piece in pieces:
        chosen = piece['chosen']
        try:
            item_id = int(chosen['item_id'])
        except (KeyError, TypeError, ValueError):
            raise ValueError('Review this catalogue identity again') from None
        choice = next((r for r in piece['candidates'] if r.get('item_id') == item_id), None)
        identity = add.lookup(db, item_id)
        if not choice or not identity or identity['kind'] not in ('part', 'minifigure') or choice.get('unresolved'):
            raise ValueError('Review this catalogue identity again')
        colour = chosen.get('color_id')
        if identity['kind'] == 'part' and not add._colour_known(db, colour):
            raise ValueError('Choose a colour')
        sticker = chosen.get('sticker', False)
        if not isinstance(sticker, bool):
            raise ValueError('Has a sticker is on or off')
        colour = colour if identity['kind'] == 'part' else None
        own = chosen.get('condition')
        wanted = condition if own is None else CONDITIONS.get(own) if isinstance(own, str) else None
        if wanted is None:
            raise ValueError('Choose used or new')
        target = _row_id(chosen.get('into'))
        into = _target_row(db, piece, target, identity, colour, wanted) if target else None
        place = into['storage_id'] if into else _storage(db, chosen['storage_id']) if 'storage_id' in chosen else storage_id
        validated.append(_Checked(piece, identity, colour, add.quantity(chosen.get('quantity', 1)), sticker and identity['kind'] == 'part', wanted, place, into))
    return validated


class NewLotError(ValueError):
    """The new lot of a batch cannot be made; the text names the field and is meant for the person."""


def _target_lot(db, lot_id, new_lot, validated):
    """`(lot id, created lot id or None, the new lot's storage or None)`: the lot a batch files into. A new lot is created and audited,
    only when a piece goes into it; a named one must be live."""
    if new_lot:
        if lot_id or not new_lot['name'].strip():
            raise ValueError('Name the new lot')
        if len(new_lot['name']) > 200 or len(new_lot.get('note') or '') > 2000:
            raise NewLotError('Use a name up to 200 characters and a note up to 2000')
        if all(one.into is not None for one in validated):
            raise NewLotError('Every piece keeps its own place, so the new lot would be empty')
        try:
            if (new_lot.get('storage_id') or '').strip():
                _storage(db, new_lot['storage_id'])               # refuses an archived storage in the storage screens' words
            lot_id, (_, _, made) = collection.insert_lot(db, **{k: new_lot.get(k) for k in ('name', 'note', 'price', 'currency', 'date', 'place_id', 'storage_id')})
        except ValueError as exc:
            raise NewLotError(str(exc)) from exc
        audit(db, 'lot:' + lot_id, 'created', None, made[0])
        return lot_id, lot_id, made[0]['storage_id']
    if lot_id and not db.execute('SELECT 1 FROM main.lot WHERE id=? AND archived_at IS NULL', (lot_id,)).fetchone():
        raise ValueError('Choose an available lot')
    return lot_id, None, None


def _file_piece(db, root, filed, validated, *, lot_id, lot_storage, stamp, keep_photos):
    """File one validated piece: its stock, the Sticker flag, the identification record and its action, and the photo. What it wrote
    goes into `filed`, the lists of the receipt."""
    piece, identity, colour, amount, sticker, condition, storage_id, into = validated
    lot_id = into['lot_id'] if into else lot_id            # onto the row's own lot, so add_loose merges there
    if into is None and storage_id is None:
        storage_id = lot_storage
    identifier = piece['id']
    prior = db.execute('SELECT archived_at FROM main.identification WHERE id=?', (identifier,)).fetchone()
    if prior and prior['archived_at'] is None:
        raise ValueError('This piece was already added')
    change = stock.add_loose(db, item_id=identity['item_id'], color_id=colour, quantity=amount, condition=condition, lot_id=lot_id, storage_id=storage_id)
    filed['stock'].append(change)
    if sticker:                                     # #201: the Sticker flag marks the line (a merged row keeps one flag for all its pieces)
        flag, made = stickers.ensure_flag(db)
        filed['flag_created'] = flag if made else filed['flag_created']
        if not db.execute('SELECT 1 FROM main.stock_flag WHERE stock_id=? AND flag_id=?', (change['id'], flag)).fetchone():
            db.execute('INSERT INTO main.stock_flag(stock_id,flag_id) VALUES(?,?)', (change['id'], flag))
            filed['stock_flags'].append([change['id'], flag])
    recorded = json.dumps([{k: v for k, v in c.items() if k != 'images'} for c in piece['candidates']])      # the per-colour pictures are for the screen only
    if prior:                                   # archived by an earlier Undo: bring it back instead of colliding on the key
        db.execute('UPDATE main.identification SET archived_at=NULL,created_at=?,has_thumb=?,candidates=? WHERE id=?',
                   (stamp, int(keep_photos), recorded, identifier))
    else:
        db.execute('INSERT INTO main.identification(id,created_at,has_thumb,candidates) VALUES(?,?,?,?)', (identifier, stamp, int(keep_photos), recorded))
    audit(db, 'identification:' + identifier, 'created', None, dict(db.execute('SELECT * FROM main.identification WHERE id=?', (identifier,)).fetchone()))
    db.execute("INSERT INTO main.identification_action(identification_id,kind,at,item_id,color_id,quantity,stock_id) VALUES(?,'inventory',?,?,?,?,?)",
               (identifier, stamp, identity['item_id'], colour, amount, change['id']))
    filed['identifications'].append(identifier)
    if keep_photos and piece.get('photo'):
        filed['photos'].append(keep_photo(db, root, identity['item_id'], colour, base64.b64decode(piece['photo']), stock_id=change['id']))


def save(db, pieces, *, batch, condition='used', lot_id=None, storage_id=None, new_lot=None, keep_photos=True):
    """Add up to 6 identified pieces to loose stock in one receipt. A batch id saved twice returns the first receipt (a retry)."""
    # Kept simple on purpose: a new branch goes into _validated, _target_lot or _file_piece, not back into this body.
    if not isinstance(pieces, list) or not 1 <= len(pieces) <= 6:
        raise ValueError('Review between 1 and 6 pieces')
    condition = CONDITIONS.get(condition)
    if condition is None:
        raise ValueError('Choose used or new')
    if new_lot is not None and (not isinstance(new_lot, dict) or not isinstance(new_lot.get('name'), str)
                                or any(not isinstance(new_lot.get(k), (str, type(None))) for k in ('note', 'price', 'currency', 'date', 'place_id', 'storage_id'))):
        raise ValueError('Name the new lot')
    with transaction(db):
        # An undone receipt (web undo event, or an API undo naming it) counts as absent: the same pieces can be saved again.
        old = db.execute(f"SELECT e.id FROM main.event e WHERE e.entity_kind='part_inventory' AND e.entity_id=? AND e.field='receipt' AND NOT {undoing.undone_sql('e')} "
                         'ORDER BY e.id DESC LIMIT 1', (batch,)).fetchone()
        if old:
            return old[0]
        validated = _validated(db, pieces, condition, storage_id)
        stamp = stamp_now()
        lot_id, created_lot, lot_storage = _target_lot(db, lot_id, new_lot, validated)
        root = media_root(db)
        filed = dict(stock=[], identifications=[], photos=[], stock_flags=[], flag_created=None)
        for one in validated:
            _file_piece(db, root, filed, one, lot_id=lot_id, lot_storage=lot_storage, stamp=stamp, keep_photos=keep_photos)
        receipt = dict(batch=batch, stock=filed['stock'], lot=created_lot, identifications=filed['identifications'], photos=filed['photos'],
                       stock_flags=filed['stock_flags'], flag_created=filed['flag_created'])
        event = audit_returning_id(db, 'part_inventory:' + batch, 'receipt', None, receipt)
    pictures.queue_missing(db, [one.identity['item_id'] for one in validated])      # #183: after the receipt commits; an Undo leaves a harmless job
    return event


def _undo_batch(db, event, via, actor):
    """Take a batch back: the stock it added, its lot, photos and identification records. Refused when the stock or the lot changed."""
    receipt = json.loads(event['new_value'])
    for stock_id, flag in receipt.get('stock_flags', []):           # only the links this batch made; a receipt from before #201 has none
        db.execute('DELETE FROM main.stock_flag WHERE stock_id=? AND flag_id=?', (stock_id, flag))
    for change in reversed(receipt['stock']):
        stock.undo_added(db, change, via=via, actor=actor)
    stamp = stamp_now()
    if receipt['lot']:
        if db.execute('SELECT 1 FROM main.stock WHERE lot_id=? AND archived_at IS NULL', (receipt['lot'],)).fetchone():
            raise ValueError('This lot now contains other stock')
        db.execute('UPDATE main.lot SET archived_at=?,updated_at=? WHERE id=?', (stamp, stamp, receipt['lot']))
    for photo_id in receipt['photos']:
        db.execute('UPDATE main.photo SET archived_at=? WHERE id=? AND archived_at IS NULL', (stamp, photo_id))
    for identifier in receipt['identifications']:
        db.execute('UPDATE main.identification SET archived_at=? WHERE id=? AND archived_at IS NULL', (stamp, identifier))
    return undoing.mark_undone(db, event, 'part_inventory:' + receipt['batch'], via=via, actor=actor)


undoing.register('part_inventory', 'receipt', _undo_batch)


def undo(db, event_id):
    """Undo a batch receipt by its event id; a second Undo does nothing."""
    return undoing.undo_of_kind(db, event_id, 'part_inventory', 'Choose a batch receipt')
