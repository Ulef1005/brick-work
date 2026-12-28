"""#1957: the collection list's bulk edit and archive action, with rolled-back preview counts and plain wording."""
import json

from ..core import collection
from ..core.transaction import transaction

FIELD_ORDER = ('storage_id', 'condition', 'completeness', 'build_state', 'lot_id', 'tags', 'statuses', 'place_id')
VALUE_WORDS = {
    'condition': {'new': 'New', 'used': 'Used', 'damaged': 'Damaged'},
    'completeness': {'sealed': 'Sealed', 'complete': 'Complete', 'incomplete': 'Incomplete'},
    'build_state': {'built': 'Built', 'in_progress': 'In progress', 'disassembled': 'Disassembled', 'parted_out': 'Parted out'},
}
CLEAR_WORDS = {
    'storage_id': 'Not stored',
    'condition': 'Not recorded',
    'build_state': 'Not set',
    'lot_id': 'No lot',
    'place_id': 'Not recorded',
}
LABELS = {
    'storage_id': 'Storage',
    'condition': 'Condition',
    'completeness': 'Completeness',
    'build_state': 'Build state',
    'lot_id': 'Lot',
    'place_id': 'Purchase location',
}
TABLES = {'storage_id': 'storage', 'lot_id': 'lot', 'place_id': 'place'}


class _Rollback(Exception):
    pass


def counted(n, entity):
    """`1 copy` / `4 copies`, or `1 lot of loose stock` / `4 lots of loose stock`."""
    if entity == 'stock':
        return '1 lot of loose stock' if n == 1 else f'{n} lots of loose stock'
    return '1 copy' if n == 1 else f'{n} copies'


def _cleared(value):
    return value is None or value == ''


def _name(db, table, identifier):
    row = db.execute(f'SELECT name FROM main.{table} WHERE id=?', (identifier,)).fetchone()
    return row[0] if row and row[0] else str(identifier)


def _flag_names(db, ids):
    unique = list(dict.fromkeys(ids))
    system = [i.removeprefix('system:') for i in unique if isinstance(i, str) and i.startswith('system:')]
    plain = [i for i in unique if not (isinstance(i, str) and i.startswith('system:'))]
    found = {}
    if plain:
        found = {r[0]: r[1] for r in db.execute(
            'SELECT id, name FROM main.flag WHERE id IN (SELECT value FROM json_each(?))',
            (json.dumps(plain),),
        )}
    return sorted({*system, *(found.get(i) or str(i) for i in plain)})


def _no_noun(entity):
    return 'no lots of loose stock' if entity == 'stock' else 'no copies'


def _already_sentence(db, field, value, already):
    be = 'is' if already == 1 else 'are'
    have = 'has' if already == 1 else 'have'
    do = 'does' if already == 1 else 'do'
    if field in VALUE_WORDS:
        return f'{already} {have} this already.' if _cleared(value) else f'{already} {be} {VALUE_WORDS[field][value]} already.'
    if field == 'storage_id':
        return f'{already} {have} this already.' if _cleared(value) else f'{already} {be} in {_name(db, "storage", value)} already.'
    if field in ('tags', 'statuses'):
        if value['mode'] == 'remove':
            return f'{already} {do} not have it.'
        return f'{already} {have} this already.'
    return f'{already} {have} this already.'


def _field_text(db, entity, changes, entry):
    field, n, already = entry['field'], entry['changes'], entry['already']
    value = changes.get(field)
    if n == 0:
        first = f'Changes {_no_noun(entity)}.'
    elif field == 'archive':
        first = f'Archives {counted(n, entity)}.'
    elif field in ('tags', 'statuses') and value['mode'] == 'replace' and not value['ids']:
        noun = 'tag' if field == 'tags' else 'status'
        first = f'Removes every {noun} from {counted(n, entity)}.'
    else:
        first = f'Changes {counted(n, entity)}.'
    if already > 0 and field != 'archive':
        return f'{first} {_already_sentence(db, field, value, already)}'
    return first


def _field_sentence(db, field, value):
    if field in ('tags', 'statuses'):
        one, many = ('Tag', 'Tags') if field == 'tags' else ('Status', 'Statuses')
        names = _flag_names(db, value['ids'])
        mode = value['mode']
        if mode == 'replace':
            return f'{many}: {", ".join(names)}.' if names else f'{many}: none.'
        verb = 'added' if mode == 'add' else 'removed'
        label = one if len(names) == 1 else many
        return f'{label} {verb}: {", ".join(names)}.'
    label = LABELS[field]
    if _cleared(value):
        return f'{label}: {CLEAR_WORDS[field]}.'
    if field in VALUE_WORDS:
        return f'{label}: {VALUE_WORDS[field][value]}.'
    return f'{label}: {_name(db, TABLES[field], value)}.'


def _save_message(db, entity, changes, result):
    changed, rows = result['changed'], result['rows']
    if result['event_id'] is None:
        if rows == 1:
            subject = 'The lot of loose stock has' if entity == 'stock' else 'The copy has'
        else:
            subject = f'All {counted(rows, entity)} have'
        return f'Nothing was changed. {subject} these values already.'
    by_field = {f['field']: f for f in result['fields']}
    if 'archive' in by_field:
        return f'{counted(changed, entity)} archived.'
    parts = [f'{counted(changed, entity)} changed.']
    for field in FIELD_ORDER:
        entry = by_field.get(field)
        if entry and entry['changes'] > 0:
            parts.append(_field_sentence(db, field, changes[field]))
    return ' '.join(parts)


def _undone(n, entity):
    return f'{counted(n, entity)} is as it was.' if n == 1 else f'{counted(n, entity)} are as they were.'


def _preview(db, entity, ids, changes):
    box = {}
    try:
        with transaction(db):
            box['result'] = collection.bulk_update(db, entity, ids, changes)
            raise _Rollback
    except _Rollback:
        pass
    return box['result']


def write(db, data):
    """Run or preview `collection.bulk_update` and return the JSON payload fields for `bulk-edit`."""
    entity, ids, changes = data['entity'], data['ids'], data['changes']
    preview = data.get('preview', False)
    if type(preview) is not bool:
        raise ValueError('Choose preview or save')
    result = _preview(db, entity, ids, changes) if preview is True else collection.bulk_update(db, entity, ids, changes)
    fields = [dict(field=f['field'], changes=f['changes'], already=f['already'], text=_field_text(db, entity, changes, f)) for f in result['fields']]
    if preview is True:
        return dict(event_id=None, message='', rows=result['rows'], changed=result['changed'], fields=fields)
    message = _save_message(db, entity, changes, result)
    undone = None if result['event_id'] is None else _undone(result['changed'], entity)
    return dict(event_id=result['event_id'], message=message, split=True, undone=undone, rows=result['rows'], changed=result['changed'], fields=fields)
