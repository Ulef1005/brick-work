"""Saved views for the Sets list (#2016): CRUD with undoable receipts, read-time target checks, and shared filtering.

No Flask import. Storage, place, lot, flag, flags and tag are stored by id in sorted-key JSON; tag and flags accept
either the page's name or an id on write and translate back to the flag's current name on read. Any gone target makes
the view empty instead of widening it to all sets.
"""
import json
import sqlite3
from uuid import uuid4

# `undo` imports this module to register its undoers, so `export_page`, `list_records` and `listing` (which lead back into modules
# that import `undo`) are imported inside the functions that use them.
from . import build_state, collection, errors
from . import undo as undoing
from .transaction import transaction
from ..store4.connect import now as stamp_now

ENTITY = 'saved_view'
COLUMNS = ('id', 'name', 'query', 'filters', 'sort', 'direction', 'created_at', 'updated_at', 'archived_at')
MAX_NAME = 60
MAX_TEXT = 200

NAME_EMPTY = 'Enter a name.'
NAME_LONG = 'Use at most 60 characters.'
NAME_TAKEN = 'You already have a view with this name.'
NAME_NUL = 'A name cannot contain a NUL character.'
UNDO_CHANGED = 'View changed · undo the later change first'

# The filter keys offered on the Sets page (type S, templates/web/toni/brickwork/collection_modules.html macro toolbar:
# main controls status, missing_over, build_state, condition, duplicates, tag, has, theme, storage, year; "Other filters"
# s_type, s_condition, s_status, s_build_state, s_colour, s_problem, s_place, s_flags, s_lot, s_dup, s_stock, s_category),
# matching listing._filter_passes and export_page.PACKED_COPY_KEYS (flag, via, list), plus subtheme.
SETS_FILTERS = frozenset((
    'theme',
    'subtheme',
    'year',
    'status',
    'build_state',
    'condition',
    'storage',
    'place',
    'lot',
    'flag',
    'flags',
    'tag',
    'has',
    'type',
    'colour',
    'stock',
    'category',
    'problem',
    'duplicates',
    'via',
    'list',
    'missing_over',
))
SETS_SORTS = frozenset(('number', 'name', 'year', 'quantity', 'missing', 'used_price', 'added', 'build_state'))
SPECIAL_VALUES = {
    'storage': frozenset(('null',)),
    'place': frozenset(('null',)),
    'lot': frozenset(('null', 'any')),
}
ID_FILTERS = frozenset(('storage', 'place', 'lot', 'flag', 'flags', 'tag'))
NAME_FLAG_FILTERS = frozenset(('tag', 'flags'))
FIXED_CHOICES = {
    'build_state': frozenset((*filter(None, build_state.ORDER), 'backlog', 'not_set')),
    'problem': frozenset(('missing', 'damaged')),
    'duplicates': frozenset(('true', 'false')),
    'has': frozenset(('Box present', 'Instructions present')),
    'type': frozenset(('S', 'M', 'P', 'I', 'O', 'G', 'B', 'C')),
    'stock': frozenset(('loose',)),                    # `export_page.filter_collection` refuses 'sets' for the Sets list
}
UNDO_FIELDS = ('create', 'rename', 'change', 'archive', 'restore')


def _check_name(value):
    if value is None:
        raise errors.ValidationFailed(NAME_EMPTY)
    if not isinstance(value, str):
        raise errors.ValidationFailed(NAME_EMPTY)
    name = value.strip()
    if not name:
        raise errors.ValidationFailed(NAME_EMPTY)
    if '\x00' in name:                                  # SQLite's length() stops at NUL, so the table's CHECK would refuse it
        raise errors.ValidationFailed(NAME_NUL)
    if len(name) > MAX_NAME:
        raise errors.ValidationFailed(NAME_LONG)
    return name


def _check_name_free(db, name, *, exclude_id=None):
    folded = name.casefold()
    for row in db.execute('SELECT id, name FROM main.saved_view WHERE archived_at IS NULL'):
        if row['id'] != exclude_id and row['name'].casefold() == folded:
            raise errors.Conflict(NAME_TAKEN)


def _check_query(value):
    if value is None:
        return ''
    if not isinstance(value, str):
        raise errors.UnknownFilter('Search text must be text')
    if len(value) > MAX_TEXT:
        raise errors.UnknownFilter('Search text is too long')
    return value.strip()


def _check_sort(sort, direction):
    if not isinstance(sort, str) or sort not in SETS_SORTS:
        raise errors.UnknownFilter('Unknown sort')
    if not isinstance(direction, str) or direction not in ('asc', 'desc'):
        raise errors.UnknownFilter('Unknown direction')
    return sort, direction


def _resolve_id_value(db, key, value):
    if value in SPECIAL_VALUES.get(key, ()):
        return value
    if key in ('storage', 'place', 'lot'):
        row = db.execute(f'SELECT id FROM main.{key} WHERE id=? AND archived_at IS NULL', (value,)).fetchone()
        if row is None:
            raise errors.ValidationFailed(f'Unknown {key}')
        return row['id']
    row = db.execute('SELECT id FROM main.flag WHERE id=? AND archived_at IS NULL', (value,)).fetchone()
    if row is not None:
        return row['id']
    if key == 'tag':
        named = db.execute("SELECT id FROM main.flag WHERE archived_at IS NULL AND kind='tag' AND name=? ORDER BY id LIMIT 1", (value,)).fetchone()
        if named is not None:
            return named['id']
        named = db.execute('SELECT id FROM main.flag WHERE archived_at IS NULL AND name=? ORDER BY id LIMIT 1', (value,)).fetchone()
        if named is not None:
            return named['id']
        raise errors.ValidationFailed('Unknown tag')
    if key == 'flags':
        named = db.execute('SELECT id FROM main.flag WHERE archived_at IS NULL AND name=? ORDER BY id LIMIT 1', (value,)).fetchone()
        if named is not None:
            return named['id']
        raise errors.ValidationFailed('Unknown flag')
    raise errors.ValidationFailed('Unknown flag')


def _same_as_stored(db, key, value, kept):
    """Whether a sent filter value is the stored one: the same text, or for tag and flags the stored flag's name.

    When the stored flag is archived, its name counts as unchanged only while no live flag has that name; if a live
    flag was created under the same name, the sent name resolves to the live one instead."""
    if value == kept:
        return True
    if key not in NAME_FLAG_FILTERS or not isinstance(value, str):
        return False
    text = value.strip()
    row = db.execute('SELECT name, archived_at FROM main.flag WHERE id=?', (kept,)).fetchone()
    if row is None or row['name'].strip() != text:
        return False
    if row['archived_at'] is None:
        return True
    return db.execute('SELECT 1 FROM main.flag WHERE archived_at IS NULL AND name=?', (text,)).fetchone() is None


def _normalize_filters(db, raw, stored=None):
    """The filters to store. A value unchanged from `stored` is kept without a new check, so a gone target stays."""
    from . import listing as listing_rules
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise errors.UnknownFilter('Filters must be an object')
    cleaned = {}
    for key, value in raw.items():
        if stored and key in stored and _same_as_stored(db, key, value, stored[key]):
            cleaned[key] = stored[key]
            continue
        if not isinstance(key, str) or key not in SETS_FILTERS:
            raise errors.UnknownFilter('Unknown filter')
        if value is None:
            continue
        if not isinstance(value, str):
            raise errors.UnknownFilter('Filter value must be text')
        if len(value) > MAX_TEXT:
            raise errors.UnknownFilter('Filter value is too long')
        text = value.strip()
        if not text:
            continue
        if key == 'missing_over':
            text = str(listing_rules._missing_over_value(text))
        elif key in FIXED_CHOICES and text not in FIXED_CHOICES[key]:
            raise errors.UnknownFilter('Unknown filter value')
        elif key in ID_FILTERS:
            text = _resolve_id_value(db, key, text)
        cleaned[key] = text
    return cleaned


def _dump_filters(filters):
    return json.dumps(filters, sort_keys=True, ensure_ascii=False)


def _canonical_json(text):
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return text
    return _dump_filters(data) if isinstance(data, dict) else text


def _snapshot(db, identifier):
    cols = ','.join(COLUMNS)
    row = db.execute(f'SELECT {cols} FROM main.saved_view WHERE id=?', (identifier,)).fetchone()
    return dict(row) if row is not None else None


def _lookup_maps(db):
    storages = {r['id']: dict(r) for r in db.execute('SELECT id, name, archived_at FROM main.storage')}
    places = {r['id']: dict(r) for r in db.execute('SELECT id, name, archived_at FROM main.place')}
    lots = {r['id']: dict(r) for r in db.execute('SELECT id, name, archived_at FROM main.lot')}
    flags = {r['id']: dict(r) for r in db.execute('SELECT id, name, kind, archived_at FROM main.flag')}
    return dict(storage=storages, place=places, lot=lots, flag=flags, flags=flags, tag=flags)


def _collection_context(db, rows=None):
    from . import list_records
    if rows is None:
        rows = collection.listing(db, 'S')
    records = json.loads(list_records.payload(rows))['rows']
    decoded = list_records.decode(records)
    instances = [inst for row in rows for inst in row.get('instances', ())]
    list_sources = {}
    for row in rows:
        list_sources.update(row.get('copy_lists') or {})
    themes = {str(r.get('theme')) for r in decoded if r.get('theme') not in (None, '')}
    subthemes = {str(r.get('subtheme')) for r in decoded if r.get('subtheme') not in (None, '')}
    years = {str(r.get('year')) for r in decoded if r.get('year') not in (None, '')}
    return dict(
        rows=rows,
        decoded=decoded,
        instances=instances,
        list_sources=list_sources,
        themes=themes,
        subthemes=subthemes,
        years=years,
    )


def _resolve_filter(key, value, lookups, context, *, stored=True):
    if key in SPECIAL_VALUES and value in SPECIAL_VALUES[key]:
        return value, False
    if key in ID_FILTERS:
        entry = lookups[key].get(value)
        if entry is None and not stored and key in NAME_FLAG_FILTERS:
            # Manual view dicts without stored_filters may carry a tag or flag name directly.
            preferred = [f for f in lookups[key].values() if f['archived_at'] is None and f['name'] == value and (key != 'tag' or f['kind'] == 'tag')]
            if not preferred and key == 'tag':
                preferred = [f for f in lookups[key].values() if f['archived_at'] is None and f['name'] == value]
            if preferred:
                return preferred[0]['name'], False
        is_gone = entry is None or entry['archived_at'] is not None
        page_value = (entry['name'] if entry is not None else value) if key in NAME_FLAG_FILTERS else value
        return page_value, is_gone
    if key == 'theme':
        return value, value not in context['themes']
    if key == 'subtheme':
        return value, value not in context['subthemes']
    if key == 'year':
        return value, value not in context['years']
    return value, False


def _required_flag_ids(stored_filters):
    return tuple(dict.fromkeys(
        stored_filters[key] for key in ('flag', 'tag', 'flags') if key in stored_filters
    ))


def _filters_for_query(stored_filters, page_filters):
    query_filters = dict(page_filters)
    required = _required_flag_ids(stored_filters)
    if required:
        # Use stored flag ids (never names) so flags with the same name never widen the match.
        query_filters.pop('tag', None)
        query_filters.pop('flags', None)
        query_filters['flag'] = required[0]
    return query_filters


def _narrow_flag_ids(matched, context, required):
    if len(required) <= 1:
        return matched
    wanted = set(required)
    flags_by_copy = {
        inst['id']: {f['id'] for f in inst.get('flags') or ()}
        for inst in context['instances']
    }
    narrowed = []
    for row, matching_ids in matched:
        keep = [cid for cid in matching_ids if wanted <= flags_by_copy.get(cid, set())]
        if keep:
            narrowed.append((row, keep))
    return narrowed


def _present_view(row, lookups, context):
    stored_filters = json.loads(row['filters'])
    page_filters = {}
    flag_ids = {}
    flag_names = {}
    gone = {}
    gone_names = {}
    for key, value in stored_filters.items():
        page_value, is_gone = _resolve_filter(key, value, lookups, context, stored=True)
        page_filters[key] = page_value
        if key in ('flag', 'flags', 'tag'):
            flag_ids[key] = value
            if not is_gone:
                entry = lookups[key].get(value)
                if entry is not None:
                    flag_names[key] = entry['name']
        gone[key] = is_gone
        if is_gone and key in lookups:
            entry = lookups[key].get(value)
            if entry is not None:
                gone_names[key] = entry['name']
    return dict(
        id=row['id'],
        name=row['name'],
        query=row['query'],
        filters=page_filters,
        stored_filters=stored_filters,
        flag_ids=flag_ids,
        flag_names=flag_names,
        sort=row['sort'],
        direction=row['direction'],
        gone=gone,
        gone_names=gone_names,
        has_gone=any(gone.values()),
        created_at=row['created_at'],
        updated_at=row['updated_at'],
        archived_at=row['archived_at'],
    )


def create(db, name, query='', filters=None, sort='number', direction='asc'):
    """Create a live saved view under a receipt. Returns `dict(id, event_id)`."""
    clean_name = _check_name(name)
    clean_query = _check_query(query)
    clean_sort, clean_direction = _check_sort(sort, direction)
    with transaction(db):
        _check_name_free(db, clean_name)
        clean_filters = _normalize_filters(db, filters)
        filters_json = _dump_filters(clean_filters)
        identifier = uuid4().hex
        stamp = stamp_now()
        try:
            db.execute(
                '''INSERT INTO main.saved_view(id, name, query, filters, sort, direction, created_at, updated_at, archived_at)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, NULL)''',
                (identifier, clean_name, clean_query, filters_json, clean_sort, clean_direction, stamp, stamp),
            )
        except sqlite3.IntegrityError:
            raise errors.Conflict(NAME_TAKEN) from None
        after = _snapshot(db, identifier)
        event_id = collection.receipt(db, [(ENTITY, [], [after])], 'create', entity=ENTITY)
    return dict(id=identifier, event_id=event_id)


def rename(db, identifier, name):
    """Rename a live saved view under a receipt. An unchanged name writes nothing."""
    clean_name = _check_name(name)
    with transaction(db):
        before = _snapshot(db, identifier)
        if before is None:
            raise errors.NotFound('View not found')
        if before['archived_at'] is not None:
            raise errors.Archived('View is deleted')
        if before['name'] == clean_name:
            return dict(id=identifier, event_id=None)
        _check_name_free(db, clean_name, exclude_id=identifier)
        stamp = stamp_now()
        try:
            db.execute('UPDATE main.saved_view SET name=?, updated_at=? WHERE id=?', (clean_name, stamp, identifier))
        except sqlite3.IntegrityError:
            raise errors.Conflict(NAME_TAKEN) from None
        after = _snapshot(db, identifier)
        event_id = collection.receipt(db, [(ENTITY, [before], [after])], 'rename', entity=ENTITY)
    return dict(id=identifier, event_id=event_id)


def change(db, identifier, query='', filters=None, sort='number', direction='asc'):
    """Change a live saved view's query, filters, sort and direction under a receipt. An unchanged view writes nothing."""
    clean_query = _check_query(query)
    clean_sort, clean_direction = _check_sort(sort, direction)
    with transaction(db):
        before = _snapshot(db, identifier)
        if before is None:
            raise errors.NotFound('View not found')
        if before['archived_at'] is not None:
            raise errors.Archived('View is deleted')
        clean_filters = _normalize_filters(db, filters, stored=json.loads(before['filters']))
        filters_json = _dump_filters(clean_filters)
        if (before['query'] == clean_query
                and _canonical_json(before['filters']) == filters_json
                and before['sort'] == clean_sort
                and before['direction'] == clean_direction):
            return dict(id=identifier, event_id=None)
        stamp = stamp_now()
        db.execute(
            'UPDATE main.saved_view SET query=?, filters=?, sort=?, direction=?, updated_at=? WHERE id=?',
            (clean_query, filters_json, clean_sort, clean_direction, stamp, identifier),
        )
        after = _snapshot(db, identifier)
        event_id = collection.receipt(db, [(ENTITY, [before], [after])], 'change', entity=ENTITY)
    return dict(id=identifier, event_id=event_id)


def delete(db, identifier):
    """Archive a live saved view under a receipt (sets `archived_at`)."""
    with transaction(db):
        before = _snapshot(db, identifier)
        if before is None:
            raise errors.NotFound('View not found')
        if before['archived_at'] is not None:
            raise errors.Archived('View is already deleted')
        stamp = stamp_now()
        db.execute('UPDATE main.saved_view SET archived_at=?, updated_at=? WHERE id=?', (stamp, stamp, identifier))
        after = _snapshot(db, identifier)
        event_id = collection.receipt(db, [(ENTITY, [before], [after])], 'archive', entity=ENTITY)
    return dict(id=identifier, event_id=event_id)


def restore(db, identifier):
    """Restore a deleted saved view under a receipt, refusing when another live view has its name."""
    with transaction(db):
        before = _snapshot(db, identifier)
        if before is None:
            raise errors.NotFound('View not found')
        if before['archived_at'] is None:
            raise errors.Conflict('View is already active')
        _check_name_free(db, before['name'], exclude_id=identifier)
        stamp = stamp_now()
        try:
            db.execute('UPDATE main.saved_view SET archived_at=NULL, updated_at=? WHERE id=?', (stamp, identifier))
        except sqlite3.IntegrityError:
            raise errors.Conflict(NAME_TAKEN) from None
        after = _snapshot(db, identifier)
        event_id = collection.receipt(db, [(ENTITY, [before], [after])], 'restore', entity=ENTITY)
    return dict(id=identifier, event_id=event_id)


def listing(db, rows=None):
    """The live saved views, ordered by name (casefold), each with its count. Reads the collection once for all views."""
    from . import export_page
    raw_rows = [dict(r) for r in db.execute(f"SELECT {','.join(COLUMNS)} FROM main.saved_view WHERE archived_at IS NULL")]
    raw_rows.sort(key=lambda r: (r['name'].casefold(), r['id']))
    if not raw_rows:
        return []
    lookups = _lookup_maps(db)
    context = _collection_context(db, rows)
    out = []
    for row in raw_rows:
        view = _present_view(row, lookups, context)
        if view['has_gone']:
            view['count'] = 0
        else:
            required_flags = _required_flag_ids(view['stored_filters'])
            matched, _, count, _ = export_page.filter_collection(
                db, 'set', 'S', view['query'], _filters_for_query(view['stored_filters'], view['filters']),
                sort=view['sort'], direction=view['direction'],
                rows=context['rows'], decoded=context['decoded'],
                instances=context['instances'], list_sources=context['list_sources'],
            )
            if len(required_flags) > 1:
                matched = _narrow_flag_ids(matched, context, required_flags)
                count = len(matched)
            view['count'] = count
        out.append(view)
    return out


def get(db, identifier, *, include_archived=False):
    """One saved view with its filters in the page's form and a `gone` flag for each filter."""
    row = _snapshot(db, identifier)
    if row is None or (row['archived_at'] is not None and not include_archived):
        raise errors.NotFound('View not found')
    lookups = _lookup_maps(db)
    context = _collection_context(db)
    return _present_view(row, lookups, context)


def sets(db, view, rows=None):
    """The set rows matching `view` in the view's order, each with `matching_ids`, and the set count.

    A gone target makes the view empty (`dict(rows=[], count=0)`); it never widens to all sets.
    """
    from . import export_page
    if isinstance(view, str):
        view = get(db, view)
    if view.get('has_gone') or any((view.get('gone') or {}).values()):
        return dict(rows=[], count=0)
    context = _collection_context(db, rows)
    has_stored = 'stored_filters' in view
    raw_filters = view['stored_filters'] if has_stored else (view.get('filters') or {})
    if raw_filters:
        lookups = _lookup_maps(db)
        page_filters = {}
        for key, value in raw_filters.items():
            page_value, is_gone = _resolve_filter(key, value, lookups, context, stored=has_stored)
            if is_gone:
                return dict(rows=[], count=0)
            page_filters[key] = page_value
        query_filters = _filters_for_query(raw_filters, page_filters) if has_stored else page_filters
    else:
        query_filters = {}
    required_flags = _required_flag_ids(raw_filters) if has_stored else ()
    matched, _, count, _ = export_page.filter_collection(
        db, 'set', 'S', view.get('query') or '', query_filters,
        sort=view.get('sort') or 'number', direction=view.get('direction') or 'asc',
        rows=context['rows'], decoded=context['decoded'],
        instances=context['instances'], list_sources=context['list_sources'],
    )
    if len(required_flags) > 1:
        matched = _narrow_flag_ids(matched, context, required_flags)
        count = len(matched)
    return dict(rows=[dict(row, matching_ids=list(matching_ids)) for row, matching_ids in matched], count=count)


def _undo_saved_view(db, event, via, actor):
    before = json.loads(event['old_value'])[0]['rows']
    after = json.loads(event['new_value'])[0]['rows']
    if len(after) != 1:
        raise ValueError(UNDO_CHANGED)
    expected = after[0]
    current = _snapshot(db, expected['id'])
    if current != expected:
        raise ValueError(UNDO_CHANGED)
    if not before:
        stamp = stamp_now()
        db.execute('UPDATE main.saved_view SET archived_at=?, updated_at=? WHERE id=?', (stamp, stamp, expected['id']))
    else:
        old = before[0]
        restoring_or_renaming = (
            (old['archived_at'] is None and expected['archived_at'] is not None)
            or (old['archived_at'] is None and old['name'].casefold() != expected['name'].casefold())
        )
        if restoring_or_renaming:
            try:
                _check_name_free(db, old['name'], exclude_id=old['id'])
            except errors.Conflict as exc:
                raise errors.UndoBlocked(str(exc)) from None
        try:
            db.execute(
                '''UPDATE main.saved_view
                   SET name=?, query=?, filters=?, sort=?, direction=?, created_at=?, updated_at=?, archived_at=?
                   WHERE id=?''',
                (old['name'], old['query'], old['filters'], old['sort'], old['direction'],
                 old['created_at'], old['updated_at'], old['archived_at'], old['id']),
            )
        except sqlite3.IntegrityError:
            raise errors.UndoBlocked(NAME_TAKEN) from None
    return undoing.mark_undone(db, event, ENTITY, via=via, actor=actor)


def undo(db, event_id):
    """Undo a saved view receipt by its event id."""
    return undoing.undo_by_origin(db, event_id)


for _field in UNDO_FIELDS:
    undoing.register(ENTITY, _field, _undo_saved_view)
