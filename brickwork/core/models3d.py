"""3D set models (`set_model` table): the single reader and writer module."""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import json

from brickwork.store4.errors import Store4Error

RECHECK_AFTER = timedelta(days=28)
VALID_FLAGS = frozenset({'alternate', 'missing_parts', 'patterns', 'stickers'})

_COLUMNS = (
    'id', 'item_id', 'position', 'omr_file', 'omr_url', 'title', 'flags',
    'author', 'licence', 'source_path', 'glb_path', 'state',
    'converter_version', 'library_version', 'triangles', 'fetched_at', 'converted_at',
)
_SELECT = f"SELECT {', '.join(_COLUMNS)} FROM set_model"


def _now_iso(now=None):
    if now is None:
        return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'
    value = now() if callable(now) else now
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f'now/fetched_at must be a timezone-aware datetime or None, not {value!r}')
    return value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _need_transaction(db, what):
    if not db.in_transaction:
        raise Store4Error(f'{what} needs an open write transaction')


def _row_to_dict(row):
    data = dict(zip(_COLUMNS, row))
    data['flags'] = json.loads(data['flags']) if data['flags'] else []
    return data


def _has_file(row):
    return row['source_path'] is not None or row['glb_path'] is not None


def for_item(db, item_id):
    """Return every `set_model` row for `item_id` in `position` order (the `none` row included)."""
    rows = db.execute(f'{_SELECT} WHERE item_id=? ORDER BY position, id', (item_id,)).fetchall()
    return [_row_to_dict(row) for row in rows]


def get(db, model_id):
    """Return one `set_model` row by id, or `None`."""
    row = db.execute(f'{_SELECT} WHERE id=?', (model_id,)).fetchone()
    return _row_to_dict(row) if row is not None else None


def main(db, item_id):
    """Return the first `ready` row for `item_id` in `position` order, or `None`."""
    row = db.execute(
        f"{_SELECT} WHERE item_id=? AND state='ready' ORDER BY position, id LIMIT 1",
        (item_id,),
    ).fetchone()
    return _row_to_dict(row) if row is not None else None


def collection_sets(db):
    """The ids of the collection sets, in id order: set items that are not merged and have at least one copy that is not archived.

    The single place for this definition (#1099 slices 5 and 6); use it rather than writing a copy."""
    rows = db.execute(
        "SELECT i.id FROM main.item i WHERE i.kind='set' AND i.merged_into IS NULL"
        " AND EXISTS (SELECT 1 FROM main.copy c WHERE c.item_id=i.id AND c.archived_at IS NULL) ORDER BY i.id"
    ).fetchall()
    return [row[0] for row in rows]


def queue_due(db, *, now=None):
    """Queue `omr` lookups (`download=True`) as one batch for every collection set whose `none` row is older than 28 days."""
    from . import model_fetch, omr_source, pipeline
    from .transaction import transaction

    current = datetime.now(timezone.utc) if now is None else (now() if callable(now) else now)
    if not isinstance(current, datetime) or current.tzinfo is None or current.utcoffset() is None:
        raise ValueError(f'now/fetched_at must be a timezone-aware datetime or None, not {current!r}')
    if omr_source.adapter() is None:
        return []
    sets = collection_sets(db)
    if not sets:
        return []
    cutoff = _now_iso(current - RECHECK_AFTER)
    stale = {
        row[0]
        for row in db.execute(
            "SELECT DISTINCT item_id FROM set_model WHERE state='none' AND fetched_at IS NOT NULL AND fetched_at < ?",
            (cutoff,),
        )
    }
    due = [item_id for item_id in sets if item_id in stale]
    if not due:
        return []
    with nullcontext() if db.in_transaction else transaction(db):
        return model_fetch.queue(db, due, download=True, batch=pipeline.new_batch('omr'), via='app', actor=None)


def _check_https(value, what):
    if not isinstance(value, str) or not value.strip() or not value.startswith('https://') or len(value) <= len('https://'):
        raise ValueError(f'{what} must be a non-empty https:// URL, not {value!r}')


def _validate_lookup_answer(answer):
    """Check the whole lookup answer and return its models normalised; nothing is written here."""
    if not isinstance(answer, dict) or not isinstance(answer.get('models'), list):
        raise ValueError("Lookup answer must be a dict with a 'models' list")
    models = answer['models']
    if not models or 'omr_page' in answer:
        _check_https(answer.get('omr_page'), "Lookup answer 'omr_page'")
    seen = set()
    clean = []
    for model in models:
        if not isinstance(model, dict):
            raise ValueError('Each model in lookup answer must be a dict')
        omr_file = model.get('omr_file')
        if not isinstance(omr_file, str) or not omr_file.strip():
            raise ValueError('Each model in lookup answer requires a non-empty omr_file')
        _check_https(model.get('url'), 'Each model url in lookup answer')
        title = model.get('title')
        if title is not None and not isinstance(title, str):
            raise ValueError(f'Model title must be a string or absent, not {title!r}')
        if title is not None and not title.strip():
            title = None
        if omr_file in seen:
            raise ValueError(f'Duplicate omr_file in lookup answer: {omr_file!r}')
        seen.add(omr_file)
        flags = model.get('flags')
        if not isinstance(flags, list) or any(not isinstance(f, str) or f not in VALID_FLAGS for f in flags):
            raise ValueError(f'Invalid flags {flags!r}; expected a list of {sorted(VALID_FLAGS)}')
        clean.append({'omr_file': omr_file, 'url': model['url'], 'title': title, 'flags': flags})
    return clean


def _renumber_kept(db, rows, start):
    """Give kept unlisted rows the positions after the listed ones, keeping their old `position, id` order.

    `set_model` has no unique index on `(item_id, position)`, so the order of these UPDATEs cannot clash.
    """
    for offset, row in enumerate(rows):
        if row['position'] != start + offset:
            db.execute('UPDATE set_model SET position=? WHERE id=?', (start + offset, row['id']))


def put_lookup(db, item_id, answer, *, now=None):
    """Write the `set_model` rows for an OMR lookup answer inside the caller's transaction.

    `answer` is a dict matching slice 4's lookup output:
    - models found: `{'models': [{'omr_file': str, 'url': str, 'title': str, 'flags': list[str]}, ...]}`
    - no model: `{'models': [], 'omr_page': <url>}`

    `now` defaults to the current UTC timestamp in ISO-8601 form with trailing `Z`.
    """
    _need_transaction(db, 'put_lookup')
    fetched_at = _now_iso(now)
    models = _validate_lookup_answer(answer)
    existing = for_item(db, item_id)
    none_rows = [row for row in existing if row['state'] == 'none']
    model_rows = [row for row in existing if row['state'] != 'none']

    if models:
        for row in none_rows:
            db.execute('DELETE FROM set_model WHERE id=?', (row['id'],))
        by_file = {row['omr_file']: row for row in model_rows}
        listed = {model['omr_file'] for model in models}
        kept = []
        for row in model_rows:
            if row['omr_file'] in listed:
                continue
            if _has_file(row):
                kept.append(row)
            else:
                db.execute('DELETE FROM set_model WHERE id=?', (row['id'],))
        for position, model in enumerate(models):
            omr_file = model['omr_file']
            omr_url = model['url']
            title = model['title']
            flags_json = json.dumps(model['flags'])
            if omr_file in by_file:
                db.execute(
                    'UPDATE set_model SET position=?, omr_url=?, title=?, flags=?, fetched_at=? WHERE id=?',
                    (position, omr_url, title, flags_json, fetched_at, by_file[omr_file]['id']),
                )
            else:
                db.execute(
                    "INSERT INTO set_model(item_id, position, omr_file, omr_url, title, flags, state, fetched_at)"
                    " VALUES(?, ?, ?, ?, ?, ?, 'found', ?)",
                    (item_id, position, omr_file, omr_url, title, flags_json, fetched_at),
                )
        _renumber_kept(db, kept, len(models))
    else:
        kept = []
        for row in model_rows:
            if _has_file(row):
                kept.append(row)
            else:
                db.execute('DELETE FROM set_model WHERE id=?', (row['id'],))
        if kept:
            for row in none_rows:
                db.execute('DELETE FROM set_model WHERE id=?', (row['id'],))
            _renumber_kept(db, kept, 0)
        elif none_rows:
            db.execute('UPDATE set_model SET fetched_at=? WHERE id=?', (fetched_at, none_rows[0]['id']))
        else:
            db.execute(
                "INSERT INTO set_model(item_id, position, omr_file, omr_url, title, flags, state, fetched_at)"
                " VALUES(?, 0, NULL, ?, NULL, '[]', 'none', ?)",
                (item_id, answer.get('omr_page'), fetched_at),
            )
    return for_item(db, item_id)


def _require_row(db, model_id, allowed, target):
    row = get(db, model_id)
    if row is None:
        raise ValueError(f'set_model {model_id} does not exist')
    if row['state'] not in allowed:
        raise ValueError(f"set_model {model_id} cannot transition from {row['state']!r} to {target!r}")
    return row


def set_pending(db, model_id, *, source_path, author, licence):
    """Move a model from `found`, `failed`, or `pending` to `pending` with its downloaded source file."""
    _need_transaction(db, 'set_pending')
    _require_row(db, model_id, ('found', 'failed', 'pending'), 'pending')
    if not source_path:
        raise ValueError(f'set_model {model_id} requires source_path for pending')
    db.execute(
        "UPDATE set_model SET state='pending', source_path=?, author=?, licence=? WHERE id=?",
        (source_path, author, licence, model_id),
    )
    return get(db, model_id)


def set_ready(db, model_id, *, glb_path, triangles, converter_version, library_version, now=None):
    """Move a model from `pending`, `failed`, or `ready` to `ready`; requires an existing `source_path`."""
    _need_transaction(db, 'set_ready')
    row = _require_row(db, model_id, ('pending', 'failed', 'ready'), 'ready')
    if not row['source_path']:
        raise ValueError(f'set_model {model_id} cannot become ready without source_path')
    if not glb_path:
        raise ValueError(f'set_model {model_id} requires glb_path for ready')
    converted_at = _now_iso(now)
    db.execute(
        "UPDATE set_model SET state='ready', glb_path=?, triangles=?, converter_version=?, library_version=?, converted_at=? WHERE id=?",
        (glb_path, triangles, converter_version, library_version, converted_at, model_id),
    )
    return get(db, model_id)


def set_failed(db, model_id, *, converter_version, library_version):
    """Move a model from `pending` or `failed` to `failed`, recording converter and library versions."""
    _need_transaction(db, 'set_failed')
    _require_row(db, model_id, ('pending', 'failed'), 'failed')
    db.execute(
        "UPDATE set_model SET state='failed', converter_version=?, library_version=? WHERE id=?",
        (converter_version, library_version, model_id),
    )
    return get(db, model_id)
