"""The single place for the custom set reads; use them rather than writing a copy.

store4 never imports core, so the shared reads and refusal sentences live here. The writers run inside the caller's transaction
and write no event: the caller's receipt records them."""
import json
import re
import unicodedata

from . import fetched
from .connect import has_catalogue
from .errors import Store4Error

MAX_NUMBER = 40
BAD_NUMBER = 'Enter a number of up to 40 characters.'
NO_NUMBER = 'Enter the number of the design.'
# The kinds a set number names at a provider: a custom number may not be one of theirs.
_SET_LIKE = "('set','gear','book','catalog')"
_OWN_NUMBER = re.compile(r'BW-([0-9]{1,9})', re.IGNORECASE)      # a longer one is the user's own and does not move the count


def numbers(db, item_ids):
    """The single place for custom set numbers by item id (archived included): use it rather than writing a copy."""
    ids = sorted({i for i in item_ids if i is not None})
    if not ids:
        return {}
    rows = db.execute(
        'SELECT item_id, number FROM main.custom_item WHERE item_id IN (SELECT value FROM json_each(?))',
        (json.dumps(ids),),
    )
    return {row[0]: row[1] for row in rows}


def without(db, item_ids):
    """The single place for leaving custom sets out of item ids (order and duplicates kept): use it rather than writing a copy."""
    ids = list(item_ids)
    custom = numbers(db, ids)
    return [i for i in ids if i not in custom]


def details(db, item_ids):
    """The single place for a custom set's own fields by item id: use it rather than writing a copy."""
    ids = sorted({i for i in item_ids if i is not None})
    if not ids:
        return {}
    rows = db.execute(
        'SELECT item_id, number, is_own, designer, link, licence FROM main.custom_item WHERE item_id IN (SELECT value FROM json_each(?))',
        (json.dumps(ids),),
    )
    return {
        row[0]: {'number': row[1], 'own_design': bool(row[2]), 'designer': row[3], 'link': row[4], 'licence': row[5]}
        for row in rows
    }


def is_custom(db, item_id):
    """The single place for checking whether an item is a custom set (archived included): use it rather than writing a copy."""
    if item_id is None:
        return False
    return db.execute('SELECT 1 FROM main.custom_item WHERE item_id=?', (item_id,)).fetchone() is not None


def clean_number(number):
    """The single place for trimming a typed custom number (every Unicode space, and the byte order mark): use it rather than writing a copy."""
    return '' if number is None else str(number).strip().strip('\ufeff').strip()


def find(db, number):
    """The single place for finding live custom set item ids by number: use it rather than writing a copy."""
    key = clean_number(number)
    if not key:
        return []
    rows = db.execute(
        'SELECT item_id FROM main.custom_item WHERE archived_at IS NULL AND number=? COLLATE NOCASE ORDER BY item_id',
        (key,),
    )
    return [row[0] for row in rows]


# The single place for custom set refusal sentences: use it rather than writing a copy.
REFUSED = {
    'merge': 'A custom set cannot be merged. It has its own number and parts list.',
    'link': 'A custom set has no number at BrickLink, so it cannot be linked.',
    'variant': 'A custom set has no variants.',
    'kind': 'A custom set stays a set.',
    'line_kind': 'A custom parts list uses this item, so it stays a part or a minifigure.',
    'choice': 'A custom set has its own parts list, so there is none to choose.',
    'fetch': 'A custom set has no number at a provider, so nothing can be fetched for it.',
    'refresh': 'A custom set has no number at a provider, so it cannot be refreshed',
    'removed': 'This custom set was removed. Restore its copy first.',
    'other_set': 'This parts list belongs to another set',
}

# Why a sync leaves a custom set out.
NOT_SENT = 'A custom set has no number there, so it is not sent'


# ---------- writes ----------

def row(db, item_id):
    """The row id, number and `archived_at` of a custom set (archived included), or None."""
    return db.execute('SELECT id, number, archived_at FROM main.custom_item WHERE item_id=?', (item_id,)).fetchone()


def taken_back(db, item_id):
    """Whether this item is a custom set that was removed (its row is archived)."""
    if item_id is None:
        return False
    found = row(db, item_id)
    return found is not None and found['archived_at'] is not None


def next_number(db):
    """'BW-' and one more than the highest BW- number ever given, so none is given again: the rows, archived ones included, and the numbers
    a set had before a change, which only the receipts still hold. A number that something else has is passed over."""
    given = {r[0].upper() for r in db.execute("""SELECT number FROM main.custom_item
        UNION SELECT json_extract(held.value, '$.number') FROM main.event e, json_each(e.new_value) side, json_each(side.value, '$.rows') held
        WHERE e.entity_kind='custom_set' AND e.field IN ('create','change') AND json_extract(side.value, '$.table')='custom_item'""")}
    following = max((int(match[1]) for match in map(_OWN_NUMBER.fullmatch, given) if match), default=0) + 1
    while f'BW-{following}' in given or _provider_set(db, f'BW-{following}'):
        following += 1
    return f'BW-{following}'


def _provider_set(db, number):
    """'catalogue' when a set of the catalogue has this number, 'collection' when only one of the collection does, else None."""
    keys = [number] if '-' in number else [number, number + '-1']          # the Add search's rule: '75192' names '75192-1'
    marks = ','.join('?' for _ in keys)
    catalogue = has_catalogue(db)
    if catalogue and db.execute(f'SELECT 1 FROM catalogue.item WHERE kind IN {_SET_LIKE} AND retired_at IS NULL '
                                f'AND born_key COLLATE NOCASE IN ({marks}) LIMIT 1', keys).fetchone():
        return 'catalogue'
    found = [r[0] for r in db.execute(
        f'''SELECT id FROM main.item WHERE kind IN {_SET_LIKE} AND merged_into IS NULL AND born_key COLLATE NOCASE IN ({marks})
            UNION SELECT i.id FROM main.item_link l JOIN main.item i ON i.id=l.item_id
            WHERE i.kind IN {_SET_LIKE} AND i.merged_into IS NULL AND l.provider_key COLLATE NOCASE IN ({marks})''', (*keys, *keys))]
    if not found:
        return None
    if catalogue and db.execute('SELECT 1 FROM catalogue.item WHERE id IN (SELECT value FROM json_each(?)) LIMIT 1',
                                (json.dumps(found),)).fetchone():
        return 'catalogue'
    return 'collection'


class NumberTaken(Store4Error):
    """A refused custom number because a custom set, a set of the catalogue or one of the collection has it."""


def number_ok(number):
    """Whether a trimmed number has a form a custom set may have."""
    return bool(number) and len(number) <= MAX_NUMBER and not any(unicodedata.category(c) in ('Cc', 'Cs') for c in number)


def refuse_number(db, number, *, item_id=None):
    """Raise Store4Error when a custom set (`item_id` when it exists already) may not have this trimmed number; NumberTaken when
    the number is taken."""
    if not number_ok(number):
        raise Store4Error(BAD_NUMBER)
    taken = db.execute('''SELECT c.number, i.name FROM main.custom_item c JOIN main.item i ON i.id=c.item_id
                          WHERE c.archived_at IS NULL AND c.number=? COLLATE NOCASE AND c.item_id IS NOT ? ORDER BY c.item_id''',
                       (number, item_id)).fetchone()
    if taken:
        raise NumberTaken(f'You already have {taken[0]}, {taken[1]}. To change its parts list, import a new version there.')
    where = _provider_set(db, number)
    if where:
        what = 'is a set in the catalogue' if where == 'catalogue' else 'is a set you already have'
        raise NumberTaken(f'{number} {what}. Use a number that starts with MOC- or BW-.')


def _columns(db):
    return {r[1] for r in db.execute('PRAGMA main.table_xinfo(custom_item)')}


def _set_columns(db, item_id, values, stamp):
    """Set columns (names from this module only) of one custom set row, with `updated_at` when the table has it."""
    if 'updated_at' in _columns(db):
        values = dict(values, updated_at=stamp)
    if values:
        db.execute('UPDATE main.custom_item SET ' + ', '.join(f'{name}=?' for name in values) + ' WHERE item_id=?', (*values.values(), item_id))


def checked_number(db, number, is_own):
    """The number a new custom set would store: `number` None takes the next BW- number (own designs only). A refused one is a
    Store4Error, as `refuse_number` raises it."""
    if number is None:
        if not is_own:
            raise Store4Error(NO_NUMBER)
        number = next_number(db)
    else:
        number = clean_number(number)
    refuse_number(db, number)
    return number


def create(db, *, name, number, is_own, designer, link, licence, stamp, created_at=None):
    """A new custom set: its local item and its row. Gives the item id. `number` None takes the next BW- number (own designs only).
    `created_at` is the date from an imported file, else `stamp`."""
    number = checked_number(db, number, is_own)
    item_id = fetched.create_local_item(db, kind='set', born_provider=None, born_namespace=None, born_key=None, name=name,
                                        kind_source='manual', events=None)
    values = dict(item_id=item_id, number=number, is_own=int(bool(is_own)), designer=designer, link=link, licence=licence)
    dates = {'created_at': created_at or stamp, 'updated_at': stamp}
    values.update({column: value for column, value in dates.items() if column in _columns(db)})
    db.execute(f'INSERT INTO main.custom_item({", ".join(values)}) VALUES({", ".join("?" for _ in values)})', tuple(values.values()))
    return item_id


def change(db, item_id, values, stamp):
    """Change the number, designer, link, licence or name of a live custom set; only the keys in `values` change."""
    found = row(db, item_id)
    if found is None or found['archived_at'] is not None:
        raise Store4Error(REFUSED['removed'])
    values = dict(values)
    name = values.pop('name', None)
    if 'number' in values:
        values['number'] = clean_number(values['number'])
        if values['number'] != found['number']:
            refuse_number(db, values['number'], item_id=item_id)
    if name is not None:
        db.execute('UPDATE main.item SET name=?, updated_at=? WHERE id=?', (name, stamp, item_id))
    _set_columns(db, item_id, {k: values[k] for k in ('number', 'designer', 'link', 'licence') if k in values}, stamp)


def _take_latest(db, item_id):
    """The seq and latest mark of a new version: the next number, and the mark is taken from the version that had it."""
    seq = db.execute('SELECT coalesce(max(seq), 0) + 1 FROM main.custom_item_version WHERE item_id=?', (item_id,)).fetchone()[0]
    db.execute('UPDATE main.custom_item_version SET is_latest=0 WHERE item_id=? AND is_latest=1', (item_id,))
    return dict(seq=seq, is_latest=True)


def add_version(db, item_id, parts, stamp, *, made_from='file', given=None):
    """The single place for writing a version of a custom set with its lines: use it rather than writing a copy. Gives the version id.

    `given` (`seq`, `is_latest`) is for the import of an own file: both are used as they are and no other version's mark changes."""
    from . import identity                                   # inside: this module is one of the shared reads, keep its imports small

    lines = parts['lines']
    identity.project_all(db, [line['item_id'] for line in lines], [line['color_id'] for line in lines])
    place = _take_latest(db, item_id) if given is None else given
    version_id = db.execute('''INSERT INTO main.custom_item_version(item_id, seq, is_latest, made_from, format, file_name, digest, created_at)
                               VALUES(?, ?, ?, ?, ?, ?, ?, ?)''',
                            (item_id, place['seq'], int(bool(place['is_latest'])), made_from, parts['format'], parts['file_name'],
                             parts['digest'], stamp)).lastrowid
    columns = ('position', 'raw_provider', 'raw_type', 'raw_no', 'raw_color', 'raw_name', 'quantity', 'is_spare', 'item_id', 'color_id', 'state')
    rows = [dict({c: line[c] for c in columns}, is_spare=int(line['is_spare'])) for line in lines]
    values = ', '.join(f"json_extract(value,'$.{c}')" for c in columns)
    db.execute(f'''INSERT INTO main.custom_item_line(version_id, {", ".join(columns)})
                   SELECT ?, {values} FROM json_each(?) ORDER BY json_each.key''', (version_id, json.dumps(rows)))
    return version_id


def latest_version(db, item_id):
    """The single place for the latest version of a custom set (`id, file_name, created_at, digest`), or None: use it rather than
    writing a copy."""
    found = db.execute('SELECT id, file_name, created_at, digest FROM main.custom_item_version WHERE item_id=? AND is_latest=1',
                       (item_id,)).fetchone()
    return None if found is None else dict(found)


def summed(lines):
    """The single place for summing matched lines `(kind, item, colour, spare, quantity)`: use it rather than writing a copy.

    Gives `(parts, figures)`: `parts` is `(item, colour, spare) -> quantity`, `figures` is `item -> quantity` (a figure's colour and
    spare flag do not count)."""
    parts, figures = {}, {}
    for kind, item_id, color_id, is_spare, quantity in lines:
        if kind == 'minifigure':
            figures[item_id] = figures.get(item_id, 0) + quantity
        elif kind == 'part':
            key = (item_id, color_id, is_spare)
            parts[key] = parts.get(key, 0) + quantity
    return parts, figures


def latest_lines(db, item_id):
    """The single place for reading what the latest version of a custom set holds: use it rather than writing a copy.

    Gives `(version id or None, parts, figures)` of the matched lines: `parts` is `(item, colour, spare) -> quantity`, `figures` is
    `item -> quantity` (a figure's colour and spare flag do not count)."""
    found = latest_version(db, item_id)
    if found is None:
        return None, {}, {}
    return (found['id'], *version_lines(db, found['id']))


def version_lines(db, version_id):
    """The single place for reading the matched lines of one version, as `summed` gives them `(parts, figures)`: use it rather than
    writing a copy."""
    return summed(db.execute('''SELECT i.kind, l.item_id, l.color_id, l.is_spare, l.quantity FROM main.custom_item_line l
                                JOIN main.item i ON i.id=l.item_id WHERE l.version_id=? AND l.state='matched' ''', (version_id,)))


def version_of(db, item_id, seq):
    """The single place for a version of a custom set by its seq, as `(id, digest)`, or None: use it rather than writing a copy."""
    found = db.execute('SELECT id, digest FROM main.custom_item_version WHERE item_id=? AND seq=?', (item_id, seq)).fetchone()
    return None if found is None else (found['id'], found['digest'])


def has_version(db, item_id, version_id):
    """The single place for checking that a version id is one of this custom set: use it rather than writing a copy."""
    return type(version_id) is int and db.execute('SELECT 1 FROM main.custom_item_version WHERE id=? AND item_id=?',
                                                  (version_id, item_id)).fetchone() is not None


def archive(db, item_id, stamp):
    """Remove a custom set: its row is archived, the item stays."""
    _set_columns(db, item_id, {'archived_at': stamp}, stamp)


def revive(db, item_id, stamp):
    """Bring a removed custom set back; refused when its number was taken meanwhile."""
    refuse_number(db, row(db, item_id)['number'], item_id=item_id)
    _set_columns(db, item_id, {'archived_at': None}, stamp)
