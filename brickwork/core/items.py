"""The app's identity facade over the 4.0 store (M.8a, issue #110; design 3, 6.3).

Every screen and writer that used to say `(item_type, item_no)` says an item id and asks this module for the rest:

- `label(db, item_id, color_id=None)`: what to show for an item (decision 3 of the #110 scope: the Rebrickable born number first, the
  preferred BrickLink number beside it where it differs; a local BrickLink-born item shows its BrickLink number, marked BrickLink).
- `find(db, kind, number)`: items for a number a person typed or pasted: born key, then the catalogue's search index, then BrickLink links.
- `colours_held(db, item_id)`: the colours a part is held in, for the per-colour source steps.
- `ensure(db, item_id)`: the item (and its links and colours) in the collection, projected from the catalogue when it is not yet.
- `bricklink_key(db, item_id, color_id)`: the BrickLink type, number and colour number, or `Unidentified`.
- the kind vocabulary and the BrickLink type letter <-> kind mapping, which belong to the borders (imports, exports, BrickLink calls) only.

An item is read from the collection when it is projected there, else from the catalogue. Nothing here writes except `ensure`, which writes
inside the caller's transaction (see `store4.identity.project`)."""
from dataclasses import asdict, dataclass
import itertools
import json
import re
import sqlite3

from ..store4 import identity
from ..store4.connect import has_catalogue
from ..store4.mint import TYPE_KIND
from . import custom_items
from . import errors

KINDS = ('set', 'part', 'minifigure', 'instructions', 'box', 'gear', 'book', 'catalog')
KIND_TYPE = {kind: letter for letter, kind in TYPE_KIND.items()}                 # BrickLink type letter <-> kind, borders only
CONFIRMED = identity.CONFIRMED
_IN = ','.join('?' * len(CONFIRMED))
CONFIRMED_SQL = ','.join(repr(s) for s in CONFIRMED)          # the confirmed statuses as an SQL literal list; use it, never retype the statuses
BRICKLINK, REBRICKABLE = 'bricklink', 'rebrickable'
CUSTOM = 'custom'                                             # a custom set's own number, not a provider's


class Unidentified(errors.Unidentified):
    """The item has no BrickLink number: a BrickLink call, list or export cannot name it."""


def kind_of_type(letter):
    """The kind of a BrickLink item type letter (S, P, M, G, B, C, I, O)."""
    try:
        return TYPE_KIND[letter]
    except KeyError:
        raise errors.ValidationFailed(f'{letter!r} is not a BrickLink item type') from None


def type_of_kind(kind):
    """The BrickLink item type letter of a kind."""
    try:
        return KIND_TYPE[kind]
    except KeyError:
        raise errors.ValidationFailed(f'{kind!r} is not a kind (one of {", ".join(KINDS)})') from None


def stores(db):
    # The single place for the stores a reader looks in, collection first: use it, do not write a copy.
    return ('main', 'catalogue') if has_catalogue(db) else ('main',)


def _row(db, item_id):
    """The item as the collection holds it, else as the catalogue does; None if neither knows it."""
    for store in stores(db):
        origin_col = 'origin' if store == 'main' else 'NULL AS origin'
        row = db.execute(f'SELECT id, kind, name, {origin_col}, born_provider, born_namespace, born_key FROM {store}.item WHERE id=?',
                         (item_id,)).fetchone()
        if row is not None:
            return row, store
    return None, None


def _colour_key(db, color_id):
    """The BrickLink colour number of a colour (best confirmed link; the collection's links win over the catalogue's), or None."""
    key = int(color_id) if isinstance(color_id, str) and color_id.isdigit() else color_id    # SQLite read '5' as 5 here before
    return _colour_keys(db, [key]).get(key)


def _resolve(db, row, store, color_id):
    """(type, key, colour key) or None. Projected items go through `identity.resolve` itself; a catalogue-only item ranks its
    catalogue links with the same functions; a local BrickLink-born item with no link is its own BrickLink key."""
    item_id = row['id']
    if store == 'main' and (color_id is None or db.execute('SELECT 1 FROM main.color WHERE id=?', (color_id,)).fetchone()):
        found = identity.resolve(db, item_id, color_id)
    else:
        links = [dict(r) for r in db.execute(f'''SELECT provider_kind, provider_key, color_id, preferred, status FROM {store}.item_link
                                               WHERE item_id=? AND provider='bricklink' AND status IN ({_IN})''', (item_id, *CONFIRMED))]
        best = identity.best_item_link(links, color_id)
        found = (best['provider_kind'], best['provider_key'], _colour_key(db, color_id)) if best else None
    born = _born_bricklink(row) if found is None else None
    if born:
        found = (*born, _colour_key(db, color_id))
    return found


def _born_bricklink(row):
    """(type, number) of a local BrickLink-born item, which is its own BrickLink key when no link names it; None otherwise. The single place for that fallback: use it, do not write a copy."""
    return (row['born_namespace'], row['born_key']) if row['born_provider'] == BRICKLINK and row['born_key'] is not None else None


@dataclass(frozen=True)
class Label:
    item_id: int
    kind: str
    name: str
    number: str | None            # what to show first; None for an unidentified item
    source: str | None            # 'rebrickable' | 'bricklink' (a local BrickLink-born item: mark it) | None
    also: str | None              # the preferred BrickLink number, shown beside `number` only where it differs
    bricklink: tuple | None       # (BrickLink type, number, colour number) through identity.resolve, else None
    unidentified: bool            # no born key at all (the item has no number from any provider)
    color_id: int | None = None

    @property
    def text(self):
        """One line for a screen: `3001`, `3001 · BrickLink 3001a`, `BrickLink x1718c01 (BrickLink)`, or the name of an unidentified item."""
        if self.number is None:
            return self.name
        if self.source == BRICKLINK:
            return f'{self.number} (BrickLink)'
        return f'{self.number} · BrickLink {self.also}' if self.also else self.number

    def as_dict(self):
        return asdict(self) | {'text': self.text}

    @property
    def at_provider(self):
        """False for an unidentified item and for a custom set: no provider number to ask or link by."""
        return self.number is not None and self.source != CUSTOM


def user_named(label):
    """An item's name is the user's own text when it has no born catalogue number (a confirmed BrickLink link does not change that)
    or when it is a custom set."""
    return label is None or not label.number or label.source == CUSTOM


def _label(row, found, color_id):
    number, source = row['born_key'], row['born_provider']
    also = found[1] if found and source == REBRICKABLE and found[1] != number else None
    return Label(item_id=row['id'], kind=row['kind'], name=row['name'], number=number, source=source, also=also,
                 bricklink=found, unidentified=number is None, color_id=color_id)


def _may_be_custom(row):
    """Only an unnumbered set of the collection can be a custom set: a list of parts asks nothing more. Single place, use it rather than writing a copy."""
    return row['kind'] == 'set' and row['origin'] == 'local' and row['born_key'] is None


def _custom_label(row, number, color_id):
    return Label(item_id=row['id'], kind=row['kind'], name=row['name'], number=number, source=CUSTOM, also=None,
                 bricklink=None, unidentified=False, color_id=color_id)


def label(db, item_id, color_id=None):
    """What to show for an item (and colour). Raises NotFound for an id neither file knows."""
    row, store = _row(db, item_id)
    if row is None:
        raise errors.NotFound(f'No item {item_id}')
    if _may_be_custom(row):
        custom = custom_items.numbers(db, [item_id])
        if item_id in custom:
            return _custom_label(row, custom[item_id], color_id)
    return _label(row, _resolve(db, row, store, color_id), color_id)


def _colour_keys(db, color_ids, in_stores=None):
    """`{colour id: BrickLink colour number or None}` for many colours: the collection's links first, the catalogue's only for the
    colours still open, so one colour found in the collection costs one query. The single place for the BrickLink colour number rule:
    use it, do not write a copy."""
    wanted = sorted({c for c in color_ids if c is not None})
    keys = dict.fromkeys(wanted)
    left = wanted
    if not left:
        return keys
    for store in in_stores or stores(db):
        if store == 'catalogue':
            projected = {r[0] for r in db.execute('SELECT id FROM main.color WHERE id IN (SELECT value FROM json_each(?))', (json.dumps(left),))}
            left = [c for c in left if c not in projected]      # a projected colour is the collection's: no links there means none
            if not left:
                break
        found = {}
        for r in db.execute(f"""SELECT color_id, provider_key, status FROM {store}.color_link WHERE provider='bricklink' AND status IN ({_IN})
                                AND color_id IN (SELECT value FROM json_each(?))""", (*CONFIRMED, json.dumps(left))):
            found.setdefault(r['color_id'], []).append(dict(r))
        still = []
        for colour in left:
            best = identity.best_color_link(found.get(colour, []))
            if best:
                keys[colour] = best['provider_key']
            else:
                still.append(colour)
        left = still
        if not left:
            break
    return keys


def _rows_by_store(db, wanted, in_stores):
    """`{item id: (row, store)}` for the items either file knows: the collection's row wins over the catalogue's."""
    rows = {}
    for store in in_stores:
        missing = sorted(wanted - rows.keys())
        if not missing:
            break
        origin_col = 'origin' if store == 'main' else 'NULL AS origin'
        for r in db.execute(f'''SELECT id, kind, name, {origin_col}, born_provider, born_namespace, born_key FROM {store}.item
                                WHERE id IN (SELECT value FROM json_each(?))''', (json.dumps(missing),)):
            rows[r['id']] = (r, store)
    return rows


def _bricklink_links(db, rows, in_stores):
    """`{item id: confirmed BrickLink links}` of `_rows_by_store` rows, each read from the file that holds its row."""
    links = {}
    for store in in_stores:
        ids = sorted(i for i, (_, s) in rows.items() if s == store)
        if not ids:
            continue
        for r in db.execute(f"""SELECT item_id, provider_kind, provider_key, color_id, preferred, status FROM {store}.item_link
                                WHERE provider='bricklink' AND status IN ({_IN}) AND item_id IN (SELECT value FROM json_each(?))""", (*CONFIRMED, json.dumps(ids))):
            links.setdefault(r['item_id'], []).append(dict(r))
    return links


def labels(db, pairs):
    """`{(item_id, color_id): Label}` for many pairs at once (list screens): the same answers as `label`, in a handful of queries
    (items, links, colours). A pair whose item neither file knows is left out. New branches go into its helpers."""
    pairs = {(item_id, color_id) for item_id, color_id in pairs}
    if not pairs:
        return {}
    in_stores = stores(db)                                       # read once: each read of it is a statement
    rows = _rows_by_store(db, {item_id for item_id, _ in pairs}, in_stores)
    local = [i for i, (r, _) in rows.items() if _may_be_custom(r)]
    custom = custom_items.numbers(db, local) if local else {}
    links = _bricklink_links(db, {i: v for i, v in rows.items() if i not in custom}, in_stores)
    found = {}
    out = {}
    for item_id, color_id in pairs:
        if item_id not in rows:
            continue
        row, _ = rows[item_id]
        if item_id in custom:
            out[item_id, color_id] = _custom_label(row, custom[item_id], color_id)
            continue
        best = identity.best_item_link(links.get(item_id, []), color_id)
        found[item_id, color_id] = (best['provider_kind'], best['provider_key']) if best else _born_bricklink(row)
    colours = _colour_keys(db, [c for (i, c), f in found.items() if f is not None], in_stores)
    out.update({(i, c): _label(rows[i][0], (*f, colours.get(c)) if f else None, c) for (i, c), f in found.items()})
    return out


def identified_sql(alias='i'):
    """SQL predicate on `main.item` aliased `alias`: the item has a number from some provider (a born key) or a confirmed BrickLink link
    (design 3.8: resolving an unidentified item is adding a link; born keys never change). What the Unresolved list, picture fetch and bulk
    refresh call "not unidentified"."""
    return (f"({alias}.born_key IS NOT NULL OR EXISTS(SELECT 1 FROM main.item_link k WHERE k.item_id={alias}.id AND k.provider='bricklink' "
            f"AND k.status IN ({CONFIRMED_SQL})))")


def identified(db, item_id):
    return db.execute(f'SELECT {identified_sql("i")} FROM main.item i WHERE i.id=?', (item_id,)).fetchone()[0] == 1


def bricklink_key(db, item_id, color_id=None):
    """(BrickLink type, number, colour number) of an item in a colour, or `Unidentified` when no confirmed link names it."""
    row, store = _row(db, item_id)
    if row is None:
        raise errors.NotFound(f'No item {item_id}')
    found = _resolve(db, row, store, color_id)
    if found is None:
        raise Unidentified(f'Item {item_id} ({row["name"]}) has no BrickLink number')
    return found


def colours_held(db, item_id):
    """The colours a part is held or wanted in (copy lines, loose stock and loose figures' parts, wishes), ascending; `[None]` for a part
    held in none and for every item that is not a part. What a per-colour source step (pictures, prices) iterates."""
    row, _ = _row(db, item_id)
    if row is None:
        raise errors.NotFound(f'No item {item_id}')
    if row['kind'] != 'part':
        return [None]
    found = [r[0] for r in db.execute('''SELECT color_id FROM main.copy_part WHERE item_id=:i AND retired_at IS NULL
        UNION SELECT color_id FROM main.stock WHERE item_id=:i AND archived_at IS NULL AND color_id IS NOT NULL
        UNION SELECT color_id FROM main.stock_part WHERE item_id=:i AND retired_at IS NULL
        UNION SELECT color_id FROM main.wish WHERE item_id=:i AND archived_at IS NULL AND color_id IS NOT NULL
        ORDER BY 1''', {'i': item_id})]
    return found or [None]


def ensure(db, item_id):
    """The item in the collection: projected from the catalogue (with its links and colours) when it is not there yet.

    Writes inside the caller's transaction and does not commit; the caller's commit or rollback decides (`store4.identity.project`)."""
    return identity.project(db, item_id)


def _cases(number):
    """Every spelling of a number that `COLLATE NOCASE` takes as equal, for an indexed `IN`; None when it has too many letters for that."""
    pairs = [(c.lower(), c.upper()) if c.isascii() and c.isalpha() else (c,) for c in number]
    return [''.join(p) for p in itertools.product(*pairs)] if sum(len(p) == 2 for p in pairs) <= 5 else None


def _key_sql(column, number):
    """`(SQL, args)`: the column is the number in any case. The spellings go through the column's index; NOCASE itself reads every row."""
    cases = _cases(number)
    return (f'{column} IN ({",".join("?" * len(cases))})', cases) if cases else (f'{column}=? COLLATE NOCASE', [number])


def find(db, kind, number, *, limit=20, custom=False):
    """The items a typed number may mean, best first: `[dict(item_id, kind, name, number, matched_by)]`.

    Order: the born key (the Rebrickable number, or a local item's BrickLink number), then the catalogue's search index over the born
    and every linked number, then confirmed BrickLink links. `kind` is a kind (or None for all). A merged item is replaced by the item it
    was merged into. Search takes both numbers: `3001` and the BrickLink `3001a` find the same part when a link says so.
    `custom` adds the user's custom sets with exactly this number, last: only for what the user searches, never for a number a provider gave."""
    number = (number or '').strip()
    if not number:
        return []
    if kind is not None and kind not in KINDS:
        raise errors.ValidationFailed(f'{kind!r} is not a kind (one of {", ".join(KINDS)})')
    found = {}                                                  # item id -> how, in order of first discovery

    def add(ids, how):
        for item_id in ids:
            item_id = _merged_target(db, item_id)
            found.setdefault(item_id, how)

    kind_sql, kind_args = (' AND kind=?', (kind,)) if kind else ('', ())
    born_sql, born_args = _key_sql('born_key', number)
    link_sql, link_args = _key_sql('provider_key', number)
    for store in stores(db):
        # the catalogue's only born keys, named so that its index on (provider, namespace, key) is used
        live = '' if store == 'main' else (" AND born_provider='rebrickable' AND born_namespace IN ('sets','parts','minifigs')"
                                           ' AND retired_at IS NULL AND id NOT IN (SELECT id FROM main.item)')
        add([r[0] for r in db.execute(f'SELECT id FROM {store}.item WHERE {born_sql}{kind_sql}{live} ORDER BY id', (*born_args, *kind_args))], 'born')
    if has_catalogue(db):
        phrase = '"' + number.replace('"', '""') + '"'
        try:
            add([r[0] for r in db.execute(f'SELECT item_id FROM catalogue.item_fts WHERE keys MATCH ?{kind_sql} ORDER BY rank, item_id',
                                          (phrase, *kind_args))], 'search')
        except sqlite3.OperationalError:
            pass                                                # a number with no word in it (punctuation only) is not an FTS query
    for store in stores(db):
        letter = (' AND provider_kind=?', (type_of_kind(kind),)) if kind else ('', ())
        live = '' if store == 'main' else ' AND item_id NOT IN (SELECT id FROM main.item)'
        add([r[0] for r in db.execute(f'''SELECT DISTINCT item_id FROM {store}.item_link
                                         WHERE provider='bricklink' AND {link_sql} AND status IN ({_IN}){letter[0]}{live}
                                         ORDER BY item_id''', (*link_args, *CONFIRMED, *letter[1]))], 'bricklink')
    if custom and kind in (None, 'set'):                        # only for what the user searches: a provider's number never means a custom set
        add(custom_items.find(db, number), CUSTOM)
    own = custom_items.numbers(db, list(found)) if CUSTOM in found.values() else {}
    out = []
    for item_id, how in found.items():
        if len(out) >= limit:
            break
        row, _ = _row(db, item_id)
        if row is not None and (kind is None or row['kind'] == kind):
            out.append(dict(item_id=item_id, kind=row['kind'], name=row['name'], number=own.get(item_id, row['born_key']), matched_by=how))
    return out


def element(db, element_id):
    """`(item id, colour id)` an element id names, or None. A merged item gives its target, live in the catalogue or nothing. The single reader: use it."""
    if not has_catalogue(db):
        return None
    try:
        row = db.execute('SELECT item_id, color_id FROM catalogue.element WHERE element_id=?', (element_id,)).fetchone()     # retired too: it may be merged
        if row is None or row[0] is None:
            return None
        item_id = _merged_target(db, row[0])
        live = db.execute('SELECT 1 FROM catalogue.item WHERE id=? AND retired_at IS NULL', (item_id,)).fetchone()
    except sqlite3.Error:                                       # a catalogue without the table or columns: no match, never a failed start
        return None
    return (item_id, row[1]) if live else None


def searched_element(db, text):
    """`element` of what a user typed: only 5 to 7 ASCII digits are read as an element id."""
    text = text.strip()
    return element(db, text) if re.fullmatch('[0-9]{5,7}', text) else None


def element_ids(db, item_id, color_id):
    """Every element id of a part in a colour, those of items merged into it included, lowest first."""
    if not has_catalogue(db):
        return []
    found = db.execute('''WITH RECURSIVE same(id) AS (VALUES(?) UNION SELECT i.id FROM main.item i JOIN same ON i.merged_into=same.id)
                          SELECT element_id FROM catalogue.element WHERE color_id=? AND item_id IN (SELECT id FROM same)''', (item_id, color_id))
    return sorted((r[0] for r in found), key=lambda e: (len(e), e))


def _merged_target(db, item_id):
    seen = set()
    while item_id not in seen:
        seen.add(item_id)
        row = db.execute('SELECT merged_into FROM main.item WHERE id=?', (item_id,)).fetchone()
        if row is None or row[0] is None:
            return item_id
        item_id = row[0]
    return item_id
