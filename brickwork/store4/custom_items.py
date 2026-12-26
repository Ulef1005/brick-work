"""The single place for the custom set reads; use them rather than writing a copy.

store4 never imports core, so the shared reads and refusal sentences live here."""
import json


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
}

# Why a sync leaves a custom set out.
NOT_SENT = 'A custom set has no number there, so it is not sent'
