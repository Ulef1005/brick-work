"""3D set models (`set_model` table): the single reader and writer module."""
from collections import Counter, defaultdict
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import io
import json
import logging
import os
from pathlib import Path
import re
import tempfile
import threading
import urllib.parse

from PIL import Image, PngImagePlugin

from brickwork.core.media import media_root
from brickwork.store4 import copies, ldraw
from brickwork.store4.connect import has_catalogue
from brickwork.store4.errors import Store4Error
from .endcard import count_line  # noqa: F401

RECHECK_AFTER = timedelta(days=28)
HERO_MAX_TRIANGLES = 1_500_000
VALID_FLAGS = frozenset({'alternate', 'missing_parts', 'patterns', 'stickers'})
TIES_VERSION = 4
GROUPS = [
    {'members': {'2429': 1, '2430': 1}, 'whole': '73983'},
    {'members': {'736': 1}, 'whole': '736c02'},
    # one part under two numbers, found by the check on real sets (#1100): the model's id, the set list's id
    {'members': {'30499': 1}, 'whole': '3684'},
    {'members': {'3660a': 1}, 'whole': '3660'},
]
FAMILIES = [
    {
        'list': '973',
        'main': '973',
        'anchor': True,
        'members': {'973': 1, '3818': 1, '3819': 1, '3820': 2},
    },
    {
        'list': '970',
        'main': '3815',
        'anchor': False,
        'members': {'3815': 1, '3816': 1, '3817': 1},
        'aliases': {'3815b': '3815', '3816b': '3816', '3817b': '3817'},  # LDraw's current ids for hips and legs
    },
]
logger = logging.getLogger(__name__)

_COLUMNS = (
    'id', 'item_id', 'position', 'omr_file', 'omr_url', 'title', 'flags',
    'author', 'licence', 'source_path', 'glb_path', 'state',
    'converter_version', 'library_version', 'triangles', 'fetched_at', 'converted_at',
    'origin', 'link', 'file_name', 'removed_at',
)
_SELECT = f"SELECT {', '.join(_COLUMNS)} FROM set_model"
# The single definition of an owned and of a wished item, over `main.item` aliased `i`.
_OWNED_SQL = "EXISTS (SELECT 1 FROM main.copy c WHERE c.item_id=i.id AND c.archived_at IS NULL)"
_WISHED_SQL = ("EXISTS (SELECT 1 FROM main.wish w JOIN main.wishlist l ON l.id=w.wishlist_id"
               " WHERE w.item_id=i.id AND w.kind='set' AND w.archived_at IS NULL AND l.archived_at IS NULL)")


def _visible(include_own):
    """The SQL condition of the rows a read gives: the repository's, or with `include_own` also the own rows that are not removed."""
    return 'removed_at IS NULL' if include_own else "origin='omr'"      # a repository row never has a removal date


def _now_iso(now=None):
    if now is None:
        return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'
    value = now() if callable(now) else now
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f'now/fetched_at must be a timezone-aware datetime or None, not {value!r}')
    return value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _recheck_cutoff(current):
    """A `none` answer fetched at or after this stamp is not asked for again yet. The single recheck rule."""
    return _now_iso(current - RECHECK_AFTER)


def answer_is_recent(row, *, now=None):
    """True when the `none` row's answer is younger than `RECHECK_AFTER` (28 days); `now` defaults to the current UTC time."""
    current = datetime.now(timezone.utc) if now is None else now
    return row['fetched_at'] is not None and row['fetched_at'] >= _recheck_cutoff(current)


def _need_transaction(db, what):
    if not db.in_transaction:
        raise Store4Error(f'{what} needs an open write transaction')


def _row_to_dict(row):
    data = dict(zip(_COLUMNS, row))
    data['flags'] = json.loads(data['flags']) if data['flags'] else []
    return data


def _has_file(row):
    return row['source_path'] is not None or row['glb_path'] is not None


def _stays(row):
    """Whether a model that left the repository's list stays (#1811): yes when found or downloaded; no when its file was refused."""
    return row['state'] == 'found' or _has_file(row)


def for_item(db, item_id, *, include_own=False):
    """Return the repository's `set_model` rows for `item_id` in `position` order (the `none` row included).

    With `include_own`, the own rows that are not removed are returned too."""
    rows = db.execute(f'{_SELECT} WHERE item_id=? AND {_visible(include_own)} ORDER BY position, id', (item_id,)).fetchall()
    return [_row_to_dict(row) for row in rows]


def get(db, model_id, *, include_own=False):
    """Return one repository `set_model` row by id, or `None`. With `include_own`, an own row that is not removed is returned too."""
    row = db.execute(f'{_SELECT} WHERE id=? AND {_visible(include_own)}', (model_id,)).fetchone()
    return _row_to_dict(row) if row is not None else None


def stored_row(db, model_id):
    """Return the `set_model` row by id as stored, own and removed ones too, or `None`. For the writers of a conversion, never for a read to show."""
    row = db.execute(f'{_SELECT} WHERE id=?', (model_id,)).fetchone()
    return _row_to_dict(row) if row is not None else None


def link_host(link):
    """Return the text of an own model's link: its host name without `www.`."""
    return (urllib.parse.urlsplit(link).hostname or '').removeprefix('www.')


def main(db, item_id):
    """Return the first `ready` repository row for `item_id` in `position` order, or `None`. An own model is never the main model."""
    row = db.execute(
        f"{_SELECT} WHERE item_id=? AND state='ready' AND origin='omr' ORDER BY position, id LIMIT 1",
        (item_id,),
    ).fetchone()
    return _row_to_dict(row) if row is not None else None


def collection_sets(db, *, wished=False):
    """The ids of the collection sets a repository can be asked about, in id order: set items that are not merged, are no custom set
    and have at least one copy that is not archived.

    With `wished`, the wished sets are included too (#1859): set items that are not merged and have at least one set wish that is not
    archived, on a wishlist that is not archived. A set that is both owned and wished is returned once.

    The single place for this definition (#1099 slices 5 and 6); use it rather than writing a copy."""
    if wished:
        rows = db.execute(
            "SELECT i.id FROM main.item i WHERE i.kind='set' AND i.merged_into IS NULL"
            " AND i.id NOT IN (SELECT item_id FROM main.custom_item)"
            f" AND ({_OWNED_SQL} OR {_WISHED_SQL}) ORDER BY i.id"
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT i.id FROM main.item i WHERE i.kind='set' AND i.merged_into IS NULL"
            " AND i.id NOT IN (SELECT item_id FROM main.custom_item)"
            f" AND {_OWNED_SQL} ORDER BY i.id"
        ).fetchall()
    return [row[0] for row in rows]


def is_held(db, item_id):
    """True when the item has a copy that is not archived, or a set wish that is not archived on a wishlist that is not archived.

    Unlike `collection_sets` it is also true for an owned or wished custom set."""
    return db.execute(f'SELECT 1 FROM main.item i WHERE i.id=? AND ({_OWNED_SQL} OR {_WISHED_SQL})', (item_id,)).fetchone() is not None


def wished_only(db, item_ids):
    """Return the ids of `item_ids` that are wished sets and not owned, in the given order without duplicates.

    This is the card's "only on your wishlist" count."""
    only = set(collection_sets(db, wished=True)) - set(collection_sets(db))
    return [item_id for item_id in dict.fromkeys(item_ids) if item_id in only]


def unchecked_sets(db, *, now=None, wished=False):
    """Return the ids of `collection_sets(db, wished=wished)` to look up again, in id order.

    This is the lookup list of "Find and download 3D models" (`check_sets`): sets with no repository `set_model` row or only `none`
    rows (own rows do not count), except a set whose newest `none` row is younger than `RECHECK_AFTER` (28 days): that answer is not asked for again
    yet. An older `none` row, or one without `fetched_at`, is looked up again. The card count is not this list but
    `sets_without_model`, which still counts the sets skipped here.

    `now` is a timezone-aware datetime or a callable returning one; the default is the current UTC time.
    """
    current = datetime.now(timezone.utc) if now is None else (now() if callable(now) else now)
    if not isinstance(current, datetime) or current.tzinfo is None or current.utcoffset() is None:
        raise ValueError(f'now/fetched_at must be a timezone-aware datetime or None, not {current!r}')
    sets = collection_sets(db, wished=wished)
    if not sets:
        return []
    cutoff = _recheck_cutoff(current)
    checked = {
        row[0]
        for row in db.execute("SELECT DISTINCT item_id FROM set_model WHERE state != 'none' AND origin='omr'")
    }
    recent = {
        row[0]
        for row in db.execute(
            "SELECT DISTINCT item_id FROM set_model WHERE state='none' AND fetched_at IS NOT NULL AND fetched_at >= ?",
            (cutoff,),
        )
    }
    return [item_id for item_id in sets if item_id not in checked and item_id not in recent]


def sets_without_model(db, *, wished=False):
    """Return the ids of the collection sets without a repository 3D model, in id order: no repository `set_model` row, or only `none` rows.

    This is the count definition of the Tools & Admin "3D models" card. The lookup list is `unchecked_sets`. With `wished`, the
    wished sets are counted too.
    """
    sets = collection_sets(db, wished=wished)
    if not sets:
        return []
    checked = {
        row[0]
        for row in db.execute("SELECT DISTINCT item_id FROM set_model WHERE state != 'none' AND origin='omr'")
    }
    return [item_id for item_id in sets if item_id not in checked]


def sets_without_repository_model(db, *, wished=False):
    """Return the ids of `sets_without_model(db, wished=wished)` that were looked up and have no model in the repository, in id order.

    These have a `none` row, whatever its `omr_url`: rows from before #1811 hold the set's own page. A set that was never
    checked, or whose lookup failed, has no row and is left out: nothing is known about it.
    """
    answered = {row[0] for row in db.execute("SELECT DISTINCT item_id FROM set_model WHERE state='none'")}
    return [item_id for item_id in sets_without_model(db, wished=wished) if item_id in answered]


def batch_summary(db, batch):
    """Return `{'models': N, 'sets': M, 'undownloaded': K}` for the collection sets and wished sets of one bulk batch.

    `models` counts the `ready` models and `sets` the sets they belong to. `undownloaded` counts the `found` rows still waiting: a
    network error leaves the row so, and "Try again" fetches it. A `failed` row (the file is gone upstream, or a conversion failed) is
    not retried by a lookup, so it is not counted as retryable."""
    from .pipeline import BATCH_SQL, KIND

    held = set(collection_sets(db, wished=True))         # a models-check batch can hold wished sets
    rows = db.execute(
        "SELECT item_id, state, source_path FROM set_model WHERE origin='omr' AND state IN ('ready', 'found', 'failed') AND item_id IN ("
        f"SELECT DISTINCT item_id FROM main.job WHERE kind=? AND {BATCH_SQL}=?)",
        (KIND, batch),
    ).fetchall()
    ready = [row[0] for row in rows if row[0] in held and row[1] == 'ready']
    undownloaded = [row[0] for row in rows if row[0] in held and row[1] == 'found']       # a `found` row is retryable; a 404 (`failed`) is left alone by a new lookup
    return {'models': len(ready), 'sets': len(set(ready)), 'undownloaded': len(undownloaded)}


def queue_due(db, *, now=None):
    """Queue `omr` lookups (`download=True`) as one batch for every collection set or wished set whose `none` row is older than 28 days.
    A wished set is so rechecked only when it already has an answer; one that was never looked up is not queued here.
    A set whose last lookup was cancelled in Jobs is left out (#1499): Find and download 3D models checks it again."""
    from . import model_fetch, omr_source, pipeline
    from .transaction import transaction

    current = datetime.now(timezone.utc) if now is None else (now() if callable(now) else now)
    if not isinstance(current, datetime) or current.tzinfo is None or current.utcoffset() is None:
        raise ValueError(f'now/fetched_at must be a timezone-aware datetime or None, not {current!r}')
    if omr_source.adapter() is None:
        return []
    cutoff = _recheck_cutoff(current)
    with nullcontext() if db.in_transaction else transaction(db):    # the sets, the rows, the cancels and the queueing read one snapshot
        sets = collection_sets(db, wished=True)
        if not sets:
            return []
        stale = {
            row[0]
            for row in db.execute(
                "SELECT DISTINCT item_id FROM set_model WHERE state='none' AND fetched_at IS NOT NULL AND fetched_at < ?",
                (cutoff,),
            )
        }
        stale -= pipeline.cancelled_last(db, model_fetch.STEP)
        due = [item_id for item_id in sets if item_id in stale]
        if not due:
            return []
        return model_fetch.queue(db, due, download=True, batch=pipeline.new_batch('omr'), via='app', actor=None)


def _check_https(value, what):
    if not isinstance(value, str) or any(ch.isspace() for ch in value) or not value.startswith('https://'):
        raise ValueError(f'{what} must be a non-empty https:// URL, not {value!r}')
    try:
        host = urllib.parse.urlsplit(value).hostname
    except ValueError as exc:
        raise ValueError(f'{what} must be a non-empty https:// URL, not {value!r}') from exc
    if not host:
        raise ValueError(f'{what} must be a non-empty https:// URL, not {value!r}')


def _validate_lookup_answer(answer):
    """Check the whole lookup answer and return its models normalised; nothing is written here."""
    if not isinstance(answer, dict) or not isinstance(answer.get('models'), list):
        raise ValueError("Lookup answer must be a dict with a 'models' list")
    models = answer['models']
    if not models or answer.get('omr_page') is not None:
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

    Only the repository's rows are read, written and returned: own rows stay as they are, their position too.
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
            if _stays(row):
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
            if _stays(row):
                kept.append(row)
            else:
                db.execute('DELETE FROM set_model WHERE id=?', (row['id'],))
        if kept:
            for row in none_rows:
                db.execute('DELETE FROM set_model WHERE id=?', (row['id'],))
            _renumber_kept(db, kept, 0)
        elif none_rows:
            db.execute('UPDATE set_model SET fetched_at=?, omr_url=coalesce(?, omr_url) WHERE id=?', (fetched_at, answer.get('omr_page'), none_rows[0]['id']))     # a row from before #1811 may hold the set's own page
        else:
            db.execute(
                "INSERT INTO set_model(item_id, position, omr_file, omr_url, title, flags, state, fetched_at)"
                " VALUES(?, 0, NULL, ?, NULL, '[]', 'none', ?)",
                (item_id, answer.get('omr_page'), fetched_at),
            )
    return for_item(db, item_id)


def _require_row(db, model_id, allowed, target):
    row = stored_row(db, model_id)
    if row is None:
        raise ValueError(f'set_model {model_id} does not exist')
    if row['state'] not in allowed:
        raise ValueError(f"set_model {model_id} cannot transition from {row['state']!r} to {target!r}")
    return row


def _check_model_path(model_id, value, what):
    if (
        not isinstance(value, str)
        or not value.startswith('data/models/')
        or '..' in value
        or not value.rsplit('/', 1)[-1].strip()
    ):
        raise ValueError(f'set_model {model_id} requires a path under data/models/ with a non-blank file name for {what}, not {value!r}')


def set_pending(db, model_id, *, source_path, author, licence):
    """Move a model from `found`, `failed`, or `pending` to `pending` with its downloaded source file."""
    _need_transaction(db, 'set_pending')
    _require_row(db, model_id, ('found', 'failed', 'pending'), 'pending')
    _check_model_path(model_id, source_path, 'source_path')
    db.execute(
        "UPDATE set_model SET state='pending', source_path=?, author=?, licence=? WHERE id=?",
        (source_path, author, licence, model_id),
    )
    return stored_row(db, model_id)


def set_found(db, model_id):
    """Move a repository model whose files did not come along from `pending`, `ready`, or `failed` back to `found`, so that a download
    fetches it again."""
    _need_transaction(db, 'set_found')
    if _require_row(db, model_id, ('pending', 'ready', 'failed'), 'found')['origin'] != 'omr':
        raise ValueError(f'set_model {model_id} is not from the repository and cannot be fetched again')
    db.execute(
        "UPDATE set_model SET state='found', source_path=NULL, glb_path=NULL, triangles=NULL, converter_version=NULL,"
        " library_version=NULL, converted_at=NULL WHERE id=?",
        (model_id,),
    )
    return stored_row(db, model_id)


def set_ready(db, model_id, *, glb_path, triangles, converter_version, library_version, now=None):
    """Move a model from `pending`, `failed`, or `ready` to `ready`; requires an existing `source_path`."""
    _need_transaction(db, 'set_ready')
    row = _require_row(db, model_id, ('pending', 'failed', 'ready'), 'ready')
    if not row['source_path']:
        raise ValueError(f'set_model {model_id} cannot become ready without source_path')
    _check_model_path(model_id, glb_path, 'glb_path')
    converted_at = _now_iso(now)
    db.execute(
        "UPDATE set_model SET state='ready', glb_path=?, triangles=?, converter_version=?, library_version=?, converted_at=? WHERE id=?",
        (glb_path, triangles, converter_version, library_version, converted_at, model_id),
    )
    return stored_row(db, model_id)


def set_failed(db, model_id, *, converter_version, library_version):
    """Move a model from `pending`, `found` or `failed` to `failed`, recording converter and library versions."""
    _need_transaction(db, 'set_failed')
    _require_row(db, model_id, ('pending', 'found', 'failed'), 'failed')
    db.execute(
        "UPDATE set_model SET state='failed', converter_version=?, library_version=? WHERE id=?",
        (converter_version, library_version, model_id),
    )
    return stored_row(db, model_id)


def set_ready_versions(db, model_id, *, converter_version, library_version):
    """Record converter and library versions on a `ready` model after re-conversion fails, keeping it `ready`."""
    _need_transaction(db, 'set_ready_versions')
    _require_row(db, model_id, ('ready',), 'ready')
    db.execute(
        "UPDATE set_model SET converter_version=?, library_version=? WHERE id=?",
        (converter_version, library_version, model_id),
    )
    return stored_row(db, model_id)


def _models_dir(db):
    return Path(media_root(db)) / 'data' / 'models'


def _catalogue_build_id(db):
    """Return the newest activated catalogue build id from `main.catalogue_build`, or `None`."""
    row = db.execute('SELECT max(id) FROM main.catalogue_build').fetchone()
    return row[0] if row is not None else None


def _sidecar_shape_ok(data):
    """True when `data` is a dict whose optional `parts` are str and `inst` are >=4-item int rows indexing `parts`."""
    if not isinstance(data, dict):
        return False
    parts = data.get('parts', [])
    inst = data.get('inst', [])
    if not isinstance(parts, list) or not isinstance(inst, list):
        return False
    if not all(isinstance(part, str) for part in parts):
        return False
    n_parts = len(parts)
    for entry in inst:
        if not isinstance(entry, list) or len(entry) < 4:
            return False
        if not all(isinstance(v, int) and not isinstance(v, bool) for v in entry[:4]):
            return False
        if not 0 <= entry[0] < n_parts:
            return False
    return True


def sidecar(db, model_id):
    """Return the parsed `<model_id>.bw.json` sidecar of a `ready` model, or `None`."""
    row = get(db, model_id, include_own=True)
    if row is None or row['state'] != 'ready':
        return None
    path = _models_dir(db) / f'{model_id}.bw.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):                       # missing or cut off: as a model without a sidecar
        return None
    # wrong shape (not a dict, parts not list of str, or inst not >=4-item non-bool int rows indexing parts): as a model without a sidecar
    if not _sidecar_shape_ok(data):
        return None
    return data


def inventory_lines(db, item_id):
    """Return the set's lines, spares, figures, figure parts, and cache key from `build_target`."""
    choice = copies.part_list_choices(db, item_id)['preselected']
    if choice is None or choice.get('source') == 'bricklink':
        choice = {'source': 'rebrickable'}
    try:
        target = copies.build_target(db, item_id, choice)
    except (copies.NoPartList, copies.BrickLinkPending):
        return {'lines': {}, 'spares': {}, 'figures': {}, 'figure_parts': {}, 'key': None}
    lines = {(item, colour): qty for (item, colour, spare), qty in target.parts.items() if not spare and qty > 0}
    spares = {(item, colour): qty for (item, colour, spare), qty in target.parts.items() if spare and qty > 0}
    figures = {fig.item_id: fig.quantity for fig in target.figures if fig.quantity > 0}
    figure_parts = {
        fig.item_id: {(item, colour): qty for (item, colour, spare), qty in fig.parts.items() if not spare and qty > 0}
        for fig in target.figures
        if fig.quantity > 0
    }
    key = [
        target.digest,
        target.source,
        target.version,
        [[fig.item_id, fig.digest] for fig in target.figures],
        _catalogue_build_id(db),
    ]
    return {
        'lines': lines,
        'spares': spares,
        'figures': figures,
        'figure_parts': figure_parts,
        'key': key,
    }


def _printed_variants(db, item_id):
    """The printed variants of a plain part (Rebrickable's `P` relation: the child is the print of the parent)."""
    if not has_catalogue(db):
        return ()
    rows = db.execute("SELECT child_item_id FROM catalogue.part_relationship WHERE parent_item_id=? AND rel_type='P'", (item_id,))
    return tuple(row[0] for row in rows if row[0] != item_id)


def _tie_instance(db, resolver, ldraw_id, code, lines, set_items, print_cache, figure_items=()):
    within = set_items | set(figure_items)
    resolved = resolver.resolve(ldraw_id, code, within=within)
    if resolved.status == 'unmatched':
        cause = 'subpart' if resolved.reason in ('subpart', 'primitive') else 'no_mapping'
        return None, cause
    item_id, color_id = resolved.item_id, resolved.color_id
    if resolved.printed:
        if item_id not in print_cache:
            print_cache[item_id] = _printed_variants(db, item_id)
        variants = [variant for variant in print_cache[item_id] if (variant, color_id) in lines]
        if len(variants) == 1:
            return (variants[0], color_id), None
        if (item_id, color_id) in lines:
            return (item_id, color_id), None
        # a figure's list holds the print itself, so ask for the plain part and every print of it
        if item_id not in set_items and any(item in figure_items and item not in set_items for item in (item_id, *print_cache[item_id])):
            return None, 'figure'
        return None, 'not_on_list'
    if (item_id, color_id) in lines:
        return (item_id, color_id), None
    if item_id in set_items:
        return None, 'colour'
    if item_id in figure_items:
        return None, 'figure'
    return None, 'not_on_list'


def _read_place_cache(path, key, inst_count):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or data.get('key') != key:
            return None
        raw_placed = data['placements']
        raw_untied = data['untied']
        if not isinstance(raw_placed, list) or not isinstance(raw_untied, dict) or len(raw_placed) != inst_count:
            return None
        placed = [tuple(entry) if entry is not None else None for entry in raw_placed]
        untied_map = {int(pos): cause for pos, cause in raw_untied.items()}
        return placed, untied_map
    except (FileNotFoundError, OSError, ValueError, TypeError, KeyError):
        return None


def _write_place_cache(path, key, placed, untied_map):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump({'key': key, 'placements': placed, 'untied': untied_map}, handle)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _pair_groups(db, resolver, parts, inst, lines, set_items, print_cache, skip=()):
    """Pair split members in `inst` order for each group whose assembled part is on `lines`."""
    if not GROUPS:
        return {}
    paired = {}
    whole_cache = {}
    norm_parts = [ldraw.normalise(p)[0] for p in parts]
    for group in GROUPS:
        members = group['members']
        if not members:
            continue
        whole = group['whole']
        by_line = {}
        for pos, entry in enumerate(inst):
            if pos in paired or pos in skip:
                continue
            part_id = norm_parts[entry[0]]
            if part_id not in members:
                continue
            code = entry[1]
            cache_key = (whole, code)
            if cache_key not in whole_cache:
                whole_cache[cache_key], _ = _tie_instance(db, resolver, whole, code, lines, set_items, print_cache)
            tied = whole_cache[cache_key]
            if tied is None:
                continue
            by_line.setdefault(tied, {m: [] for m in members})[part_id].append(pos)
        for tied, member_positions in by_line.items():
            pair_count = min(len(member_positions[m]) // per_whole for m, per_whole in members.items())
            if pair_count <= 0:
                continue
            cursors = {m: 0 for m in members}
            for _ in range(pair_count):
                first = True
                for m, per_whole in members.items():
                    start = cursors[m]
                    cursors[m] = start + per_whole
                    for pos in member_positions[m][start:start + per_whole]:
                        paired[pos] = tied if first else (*tied, 'with')
                        first = False
    return paired


def _resolve_placements(db, model_id):
    row = get(db, model_id, include_own=True)
    if row is None or row['state'] != 'ready':
        return None, {}
    try:                                                # before the read: a file replaced meanwhile gives a key that does not match again
        info = (_models_dir(db) / f'{model_id}.bw.json').stat()
        sidecar_id = [info.st_mtime_ns, info.st_size]
    except OSError:
        sidecar_id = None
    sc = sidecar(db, model_id)
    if sc is None:
        return None, {}
    inst = sc.get('inst', [])
    parts = sc.get('parts', [])
    if not ldraw.has_rows(db):                          # no mapping in this catalogue: say so, and neither read nor keep a file
        return [None] * len(inst), {pos: 'no_mapping' for pos in range(len(inst))}
    inv = inventory_lines(db, row['item_id'])
    cache_path = _models_dir(db) / f'{model_id}.place.json'
    key = None
    if inv['key'] is not None:
        key = [TIES_VERSION, row['converted_at'], inv['key'], ldraw.cache_stamp(db), sidecar_id]
        cached = _read_place_cache(cache_path, key, len(inst))
        if cached is not None:
            return cached
    if key is None:
        return [None] * len(inst), {pos: 'not_on_list' for pos in range(len(inst))}
    from brickwork.core import model_figures

    resolver = ldraw.Resolver(db)
    lines = inv['lines']
    set_items = {item_id for item_id, _ in lines}
    figure_items = {item_id for fig_lines in inv['figure_parts'].values() for item_id, _ in fig_lines}
    print_cache = {}
    norm_parts = [ldraw.normalise(p)[0] for p in parts]
    fig_placed, taken_positions, taken_figures, active_families = model_figures.match_figures(
        db, resolver, parts, norm_parts, inst, sc.get('places', ()), sc.get('subs', ()),
        inv, FAMILIES, _tie_instance, print_cache,
    )
    paired = _pair_groups(db, resolver, parts, inst, lines, set_items, print_cache, skip=fig_placed)
    placed = []
    untied_map = {}
    for pos, entry in enumerate(inst):
        if pos in fig_placed:
            placed.append(fig_placed[pos])
            continue
        if pos in paired:
            placed.append(paired[pos])
            continue
        part_index, code = entry[0], entry[1]                 # the sidecar's instance row: part index, colour code, ...
        tied, cause = _tie_instance(
            db, resolver, parts[part_index], code, lines, set_items, print_cache, figure_items,
        )
        if tied is None and active_families and model_figures.matches_active_family(norm_parts[part_index], active_families):
            if cause == 'not_on_list' or (cause == 'no_mapping' and resolver.colour(code).color_id is not None):
                cause = 'figure'
        placed.append(tied)
        if tied is None:
            untied_map[pos] = cause
    model_figures.fill_figures(
        db, resolver, parts, norm_parts, inst, inv, FAMILIES, _tie_instance, print_cache,
        taken_positions, taken_figures, placed, untied_map,
    )
    try:
        _write_place_cache(cache_path, key, placed, untied_map)
    except OSError:                                     # the file only saves work: the answer stands without it
        logger.warning('could not keep the placements of model %s', model_id, exc_info=True)
    return placed, untied_map


def placements(db, model_id):
    """Return the placement list for a `ready` model (`(item_id, color_id)` or `None` per instance), or `None`."""
    placed, _ = _resolve_placements(db, model_id)
    return placed


def untied(db, model_id):
    """Return `{position: cause}` for the `None` entries in `placements(db, model_id)`."""
    _, untied_map = _resolve_placements(db, model_id)
    return untied_map


def part_places(db, model_id, item_id, color_id=None):
    """Return `{'positions': [...], 'first_step': ..., 'count': ...}` for a part or figure in a `ready` model."""
    placed = placements(db, model_id)
    if placed is None:
        return {'positions': [], 'first_step': None, 'count': 0}
    sc = sidecar(db, model_id)
    if sc is None:
        return {'positions': [], 'first_step': None, 'count': 0}
    inst = sc.get('inst', [])
    if len(placed) != len(inst):
        return {'positions': [], 'first_step': None, 'count': 0}
    if color_id is not None:
        positions = [
            pos for pos, entry in enumerate(placed)
            if entry is not None and entry[0] == item_id and entry[1] == color_id
            and (len(entry) == 2 or (len(entry) == 3 and entry[2] == 'with'))
        ]
    else:
        positions = [
            pos for pos, entry in enumerate(placed)
            if entry is not None and len(entry) == 3 and entry[0] == item_id
            and entry[1] is None and isinstance(entry[2], int) and not isinstance(entry[2], bool)
        ]
    _kind, numbers = _step_numbers(inst)
    first_step = min(numbers[pos] for pos in positions) if positions and numbers is not None else None
    return {'positions': positions, 'first_step': first_step, 'count': len(positions)}


def ready_items(db, item_ids, *, include_own=False):
    """Return the subset of `item_ids` that have at least one `ready` repository row in `set_model`.

    With `include_own`, a `ready` own row that is not removed counts too."""
    ids = list(dict.fromkeys(item_ids))
    if not ids:
        return set()
    rows = db.execute(
        f"SELECT DISTINCT item_id FROM set_model WHERE item_id IN (SELECT value FROM json_each(?)) AND state='ready' AND {_visible(include_own)}",
        (json.dumps(ids),),
    ).fetchall()
    return {row[0] for row in rows}


_UNTIED_CAUSES = ('no_mapping', 'not_on_list', 'colour', 'figure', 'subpart')


def _partition_ties(placed):
    """Split `placements` entries into tied `(item_id, color_id)` part lines and tied `fig_id`s."""
    tied_parts = set()
    tied_figures = set()
    for entry in placed:
        if entry is None:
            continue
        if len(entry) == 2:
            tied_parts.add(entry)
        elif len(entry) == 3 and entry[2] == 'with':
            tied_parts.add((entry[0], entry[1]))
        elif len(entry) == 3 and entry[1] is None and isinstance(entry[2], int) and not isinstance(entry[2], bool):
            tied_figures.add(entry[0])
    return tied_parts, tied_figures


def _unplaced_rows(inv, tied_parts, tied_figures):
    """Yield `(item_id, color_id, quantity, cause)` for every set line without a tied instance."""
    for (item_id, color_id), qty in inv['lines'].items():
        if (item_id, color_id) not in tied_parts:
            yield item_id, color_id, qty, 'other'
    for (item_id, color_id), qty in inv['spares'].items():
        yield item_id, color_id, qty, 'spare'
    for fig_id, qty in inv['figures'].items():
        if fig_id not in tied_figures:
            yield fig_id, None, qty, 'figure'


def unplaced_lines(db, model_id):
    """Return `(item_id, color_id, cause)` for every set inventory line with no tied instance.

    Part lines tie to `(item_id, color_id)` or `(item_id, color_id, 'with')` entries in
    `placements`. `model_figures` writes `(fig_id, None, n)` (with integer `n`) when a figure
    group matches, so a figure line `(fig_id, None)` is treated as placed when any `(fig_id, None, int)`
    entry appears in `placements`. Spare lines are never placed by a model and always yield `'spare'`.
    Returns `[]` when the model is not `ready` or has no placements.
    """
    row = get(db, model_id, include_own=True)
    if row is None or row['state'] != 'ready':
        return []
    placed = placements(db, model_id)
    if placed is None:
        return []
    inv = inventory_lines(db, row['item_id'])
    tied_parts, tied_figures = _partition_ties(placed)
    return [(item_id, color_id, cause) for item_id, color_id, _, cause in _unplaced_rows(inv, tied_parts, tied_figures)]


def match_report(db, model_id):
    """Return the part-matching report for a `ready` model, or `None` when not ready or without placements.

    `share_pieces` and `share_lines` measure the share of matched parts/lines and are floats rounded
    to 4 decimal places (`0.0` when the denominator is 0); share is never a quality score of the
    model. The five untied causes (`no_mapping`, `not_on_list`, `colour`, `figure`, `subpart`) map to
    themselves; `'primitive'` maps to `'subpart'` and any other unexpected cause falls back to
    `'not_on_list'` so `tied + sum(untied.values()) == instances` always holds.
    """
    row = get(db, model_id, include_own=True)
    if row is None or row['state'] != 'ready':
        return None
    placed, untied_map = _resolve_placements(db, model_id)
    if placed is None:
        return None
    instances = len(placed)
    tied = sum(1 for entry in placed if entry is not None)
    untied_counts = {cause: 0 for cause in _UNTIED_CAUSES}
    for pos, entry in enumerate(placed):
        if entry is not None:
            continue
        cause = untied_map.get(pos, 'not_on_list')
        if cause == 'primitive':
            cause = 'subpart'
        elif cause not in untied_counts:
            cause = 'not_on_list'
        untied_counts[cause] += 1
    inv = inventory_lines(db, row['item_id'])
    tied_parts, tied_figures = _partition_ties(placed)
    total_lines = len(inv['lines'])
    tied_line_count = sum(1 for key in inv['lines'] if key in tied_parts)
    unplaced = [
        {'item_id': item_id, 'color_id': color_id, 'quantity': qty, 'cause': cause}
        for item_id, color_id, qty, cause in _unplaced_rows(inv, tied_parts, tied_figures)
    ]
    return {
        'instances': instances,
        'tied': tied,
        'untied': untied_counts,
        'share_pieces': round(tied / instances, 4) if instances else 0.0,
        'share_lines': round(tied_line_count / total_lines, 4) if total_lines else 0.0,
        'unplaced': unplaced,
        'flags': list(row['flags']),
    }


def _pair_first_positions(pool, inst, parts):
    """Return `pool` positions whose LDraw part is the first member of a multi-part split group."""
    first_members = {
        next(iter(group['members']))
        for group in GROUPS
        if group.get('members') and sum(group['members'].values()) > 1
    }
    return [
        pos for pos in pool
        if 0 <= inst[pos][0] < len(parts) and ldraw.normalise(parts[inst[pos][0]])[0] in first_members
    ]


def _unused_take_gaps(quantity, used, missing, damaged):
    """Rule 3a (#1259), alternate models only: the pieces of a line the model does not use take the gaps first.
    Returns `(missing taken by them, missing left, damaged left)`."""
    rest = max(0, quantity - used)
    left = max(0, missing - rest)
    return missing - left, left, max(0, damaged - max(0, rest - missing))


_HEX_RGB_RE = re.compile(r'[a-fA-F0-9]{6}')


def _stand_in_rgbs(db, color_ids):
    """Return `{color_id: rgb}` for valid 6-hex `main.color.rgb` values in one query."""
    if db is None or not color_ids:
        return {}
    rows = db.execute(
        'SELECT id, rgb FROM main.color WHERE id IN (SELECT value FROM json_each(?))',
        (json.dumps(sorted(color_ids)),),
    ).fetchall()
    return {
        row[0]: row[1]
        for row in rows
        if isinstance(row[1], str) and _HEX_RGB_RE.fullmatch(row[1])
    }


def _take_stand_ins(left, rows):
    """Walk a line's stand-in `rows` in order over its sorted missing positions `left`; return `(row, taken)` pairs."""
    pairs = []
    for srow in rows:
        if not left:
            break
        taken, left = left[:srow['quantity']], left[srow['quantity']:]
        if taken:
            pairs.append((srow, taken))
    return pairs


def state_for_gaps(db, model_id, gaps, figure_gaps, stood_in=None):
    """Map part and whole-figure gaps onto a `ready` model's `inst` positions, or `None`."""
    row = get(db, model_id, include_own=True)
    if row is None or row['state'] != 'ready':
        return None
    sc = sidecar(db, model_id)
    if sc is None:
        return None
    placed = placements(db, model_id)
    inst = sc.get('inst', [])
    parts = sc.get('parts', [])
    if placed is None or len(placed) != len(inst):      # converted again between the two reads
        return None

    part_pools = defaultdict(list)
    with_pools = defaultdict(list)
    fig_pools = defaultdict(lambda: defaultdict(list))
    for pos, entry in enumerate(placed):
        if entry is None:
            continue
        if len(entry) == 2:
            part_pools[entry].append(pos)
        elif len(entry) == 3 and entry[2] == 'with':
            with_pools[(entry[0], entry[1])].append(pos)
        elif len(entry) == 3 and entry[1] is None and isinstance(entry[2], int) and not isinstance(entry[2], bool):
            fig_pools[entry[0]][entry[2]].append(pos)

    missing_set = set()
    damaged_set = set()
    missing_placed = 0
    damaged_placed = 0
    missing_not_placed = 0
    stood_set = set()
    substituted = []

    alternate = 'alternate' in (row.get('flags') or [])
    for item_id, counts in figure_gaps.items():
        missing = counts.get('missing', 0)
        damaged = counts.get('damaged', 0)
        quantity = counts.get('quantity', 0)
        by_n = fig_pools.get(item_id, {})
        ns = sorted(by_n)
        total = len(ns)
        if alternate:
            unused, missing, damaged = _unused_take_gaps(quantity, total, missing, damaged)
            missing_not_placed += unused
        missing_n = min(missing, total)
        damaged_n = min(damaged, total - missing_n)
        missing_placed += missing_n
        damaged_placed += damaged_n
        missing_not_placed += missing - missing_n
        for n in ns[total - missing_n:]:
            missing_set.update(by_n[n])
        for n in ns[total - missing_n - damaged_n:total - missing_n]:
            damaged_set.update(by_n[n])

    for (item_id, color_id), counts in gaps.items():
        missing = counts.get('missing', 0)
        damaged = counts.get('damaged', 0)
        quantity = counts.get('quantity', 0)
        pool = part_pools.get((item_id, color_id), [])
        total = len(pool)
        if alternate:
            unused, missing, damaged = _unused_take_gaps(quantity, total, missing, damaged)
            missing_not_placed += unused
        missing_n = min(missing, total)
        damaged_n = min(damaged, total - missing_n)
        missing_placed += missing_n
        damaged_placed += damaged_n
        missing_not_placed += missing - missing_n
        line_missing = set(pool[total - missing_n:])
        line_damaged = set(pool[total - missing_n - damaged_n:total - missing_n])
        missing_set.update(line_missing)
        damaged_set.update(line_damaged)

        for srow, taken in _take_stand_ins(sorted(line_missing), (stood_in or {}).get((item_id, color_id), ())):
            substituted.append({'item_id': srow['item_id'], 'color_id': srow['color_id'], 'at': taken})
            stood_set.update(taken)

        # Known gap: a with-position follows its first part's missing state and is never stood in itself,
        # so it stays in `missing` and counts as stuck even when the first part is stood in.
        with_positions = with_pools.get((item_id, color_id), [])
        if with_positions:
            pair_firsts = _pair_first_positions(pool, inst, parts)
            if len(pair_firsts) < len(with_positions):
                pair_firsts = pool
            for with_pos, first_pos in zip(with_positions, pair_firsts):
                if first_pos in line_missing:
                    missing_set.add(with_pos)
                elif first_pos in line_damaged:
                    damaged_set.add(with_pos)

    missing_positions = sorted(missing_set)
    damaged_positions = sorted(damaged_set)
    instances_total = len(inst)
    stuck_positions = [pos for pos in missing_positions if pos not in stood_set]
    substituted.sort(key=lambda entry: entry['at'][0])
    if substituted:
        rgbs = _stand_in_rgbs(db, {entry['color_id'] for entry in substituted if entry['color_id'] is not None})
        for entry in substituted:
            entry['rgb'] = rgbs.get(entry['color_id'])
    _kind, numbers = _step_numbers(inst)
    first_stuck_step = _first_stuck_step(numbers, stuck_positions)
    if first_stuck_step is not None:
        instances_before_stuck = sum(1 for number in numbers if number < first_stuck_step)
    elif stuck_positions:
        instances_before_stuck = 0      # stuck, but a model without step markers and heights has no step to build up to (#1563)
    else:
        instances_before_stuck = instances_total

    result = {
        'model_id': row['id'],
        'copy_id': None,
        'missing': missing_positions,
        'damaged': damaged_positions,
        'first_stuck_step': first_stuck_step,
        'missing_placed': missing_placed,
        'damaged_placed': damaged_placed,
        'missing_not_placed': missing_not_placed,
        'instances_total': instances_total,
        'instances_before_stuck': instances_before_stuck,
        'substituted': substituted,
    }
    return result


def gap_count(line):
    """The pieces of a `consists` line that are a gap in the model: missing or lent (#1821), never past the quantity because of a lend."""
    missing = max(0, line.get('missing') or 0)
    return max(missing, min(missing + line.get('lent', 0), line.get('quantity') or 0))


def copy_state(db, copy_id, model_id):
    """Return a copy's missing/damaged state mapped onto a `ready` model's `inst` positions, or `None`. A lent piece is a gap like a missing one."""
    from brickwork.core import collection, stand_ins

    if not isinstance(copy_id, str) or not copy_id:
        return None
    copy = collection.instance(db, 'copy', copy_id)
    if copy is None:
        return None
    row = get(db, model_id, include_own=True)
    if row is None or row['state'] != 'ready' or row['item_id'] != copy['item_id']:
        return None
    consists = collection.detail(db, copy['item_id'], copy_id=copy_id)['consists']

    by_line = stand_ins.for_copy(db, copy_id)
    stood_in = defaultdict(list)
    gaps = {}
    figure_gaps = {}
    for line in consists:
        if line.get('spare'):
            continue
        item_id = line['item_id']
        color_id = line.get('color_id')
        if color_id is not None:
            stood_in[(item_id, color_id)].extend(by_line.get(line.get('id'), []))
        missing = gap_count(line)
        damaged = max(0, line.get('damaged') or 0)
        quantity = line.get('quantity') or 0
        target, key = (figure_gaps, item_id) if color_id is None else (gaps, (item_id, color_id))
        prev = target.setdefault(key, {'missing': 0, 'damaged': 0, 'quantity': 0})
        prev['missing'] += missing
        prev['damaged'] += damaged
        prev['quantity'] += quantity

    for rows in stood_in.values():
        rows.sort(key=lambda r: r['id'])
    result = state_for_gaps(db, model_id, gaps, figure_gaps, stood_in=stood_in)
    if result is None:
        return None
    result['copy_id'] = copy_id
    return result


def stand_in_preview(db, copy_id, model_id, copy_part_id, item_id, color_id, amount):
    """Return the sorted model positions a stand-in of `amount` pieces of (item_id, color_id) would occupy on one copy line, or `[]`."""
    from brickwork.core import collection, stand_ins

    if not isinstance(copy_id, str) or not copy_id or not isinstance(amount, int) or amount < 1:
        return []
    copy = collection.instance(db, 'copy', copy_id)
    if copy is None:
        return []
    row = get(db, model_id, include_own=True)
    if row is None or row['state'] != 'ready' or row['item_id'] != copy['item_id']:
        return []
    line = next(
        (entry for entry in collection.detail(db, copy['item_id'], copy_id=copy_id)['consists'] if entry.get('id') == copy_part_id),
        None,
    )
    if line is None or line.get('spare') or line.get('color_id') is None:
        return []
    line_key = (line['item_id'], line['color_id'])
    gap = {
        'missing': gap_count(line),
        'damaged': max(0, line.get('damaged') or 0),
        'quantity': line.get('quantity') or 0,
    }
    rows = [dict(r) for r in sorted(stand_ins.for_copy(db, copy_id).get(copy_part_id, []), key=lambda r: r['id'])]
    for srow in rows:
        if srow['item_id'] == item_id and srow['color_id'] == color_id:
            srow['quantity'] += amount
            break
    else:
        rows.append({
            'id': max((r['id'] for r in rows), default=-1) + 1,
            'item_id': item_id,
            'color_id': color_id,
            'quantity': amount,
        })
    result = state_for_gaps(db, model_id, {line_key: gap}, {}, stood_in={line_key: rows})
    if result is None:
        return []
    for entry in result['substituted']:
        if entry['item_id'] == item_id and entry['color_id'] == color_id:
            return entry['at']
    return []


def _entry_kind(entry):
    """What a `placements` entry is: `'part'`, `'with'` (the second half of a split pair), `'figure'`, or `None` (untied)."""
    if entry is None:
        return None
    if len(entry) == 2:
        return 'part'
    if len(entry) == 3 and entry[2] == 'with':
        return 'with'
    if len(entry) == 3 and entry[1] is None and isinstance(entry[2], int) and not isinstance(entry[2], bool):
        return 'figure'
    return None


def _alternate_counts(db, item_id, copy_id, model_id, placed):
    """The counts of one alternate model for one copy (see `other_models`), or `None` when `copy_state` has none. Lent pieces are in
    `missing` through `copy_state`: do not add them here again."""
    from brickwork.core import collection

    state = copy_state(db, copy_id, model_id)
    if state is None:
        return None
    size = len(placed)
    missing = sum(1 for pos in state['missing'] if pos < size and _entry_kind(placed[pos]) == 'part')
    damaged = sum(1 for pos in state['damaged'] if pos < size and _entry_kind(placed[pos]) == 'part')
    missing_figures = len({
        (placed[pos][0], placed[pos][2]) for pos in state['missing'] if pos < size and _entry_kind(placed[pos]) == 'figure'
    })
    used_parts = defaultdict(int)
    figure_numbers = defaultdict(set)
    for entry in placed:
        kind = _entry_kind(entry)
        if kind == 'part':
            used_parts[(entry[0], entry[1])] += 1
        elif kind == 'figure':
            figure_numbers[entry[0]].add(entry[2])

    have_parts = defaultdict(int)
    have_figures = defaultdict(int)
    figure_parts_missing = False
    figure_parts_damaged = False
    lines = collection.detail(db, item_id, copy_id=copy_id)['consists']
    for line in lines:
        if line.get('spare'):
            continue
        if line.get('color_id') is None:
            have_figures[line['item_id']] += line.get('quantity') or 0
            if line['item_id'] in figure_numbers:
                figure_parts_missing = figure_parts_missing or (line.get('parts_missing') or 0) > 0
                figure_parts_damaged = figure_parts_damaged or (line.get('parts_damaged') or 0) > 0
        else:
            have_parts[(line['item_id'], line['color_id'])] += line.get('quantity') or 0

    report = match_report(db, model_id)
    not_matched = sum(report['untied'].values()) if report is not None else 0
    not_matched += sum(max(0, count - have_parts.get(key, 0)) for key, count in used_parts.items())
    not_matched += sum(max(0, len(numbers) - have_figures.get(figure, 0)) for figure, numbers in figure_numbers.items())

    stored = db.execute('SELECT completeness FROM main.copy WHERE id=?', (copy_id,)).fetchone()
    marked = stored is not None and stored[0] == 'complete' and not any(line.get('lent') for line in lines)      # #1821: incomplete while lent
    copy_checked = bool(copies.is_checked(db, copy_id) or marked)
    return {
        'missing': missing,
        'damaged': damaged,
        'missing_figures': missing_figures,
        'figure_parts_missing': figure_parts_missing,
        'figure_parts_damaged': figure_parts_damaged,
        'not_matched': not_matched,
        'copy_checked': copy_checked,
    }


def live_copy_set(db, copy_id):
    """The set item id of a copy that is not archived, else `None`."""
    row = db.execute('SELECT item_id FROM main.copy WHERE id=? AND archived_at IS NULL', (copy_id,)).fetchone()
    return None if row is None else row[0]


def _copy_line_counts(db, item_id, copy_id):
    """`(parts, figures)` of a copy's list without the spares: `{(item_id, color_id): [quantity, gap]}` and `{figure_item_id: [quantity, gap]}`,
    the gap being the missing and lent pieces (`gap_count`)."""
    from brickwork.core import collection

    parts, figures = defaultdict(lambda: [0, 0]), defaultdict(lambda: [0, 0])
    for line in collection.detail(db, item_id, copy_id=copy_id)['consists']:
        if line.get('spare'):
            continue
        color_id = line.get('color_id')
        counts = figures[line['item_id']] if color_id is None else parts[(line['item_id'], color_id)]
        counts[0] += line.get('quantity') or 0
        counts[1] += gap_count(line)
    return parts, figures


def _needed_gaps(used, held):
    """The gaps of what a model uses, `{key: {'missing': n, 'damaged': 0, 'quantity': need}}`: `used` is `{key: pieces}` and `held` the copy's
    `{key: [quantity, gap]}`. The need is at most the list's quantity, and the pieces that are there fill it first."""
    found = {}
    for key, pieces in used.items():
        quantity, gap = held.get(key, (0, 0))
        need = min(pieces, quantity)
        missing = max(0, need - max(0, quantity - gap))
        if missing:
            found[key] = {'missing': missing, 'damaged': 0, 'quantity': need}
    return found


def alternate_copy_gaps(db, model_id, copy_id):
    """The gaps of a ready alternate model for a copy of its set, `(gaps, figure_gaps)` in the shapes of `stock_gaps`: the pieces the model
    uses, at most what the copy's list has, less the pieces the copy really has. Lent pieces are missing, damaged ones are there, and
    spares and pieces that were not matched do not count (#1618). `None` for a copy that is archived or of another set, a model that is
    no ready alternate, or one with nothing matched. A model file that lacks parts still has its gaps here, as in `other_models`."""
    item_id = live_copy_set(db, copy_id)
    if item_id is None or alternate_of(db, model_id, item_id) is None:
        return None
    placed = placements(db, model_id) or []
    used_parts = Counter((entry[0], entry[1]) for entry in placed if _entry_kind(entry) == 'part')
    used_figures = Counter(figure for figure, _ in {(entry[0], entry[2]) for entry in placed if _entry_kind(entry) == 'figure'})
    if not used_parts and not used_figures:
        return None
    parts, figures = _copy_line_counts(db, item_id, copy_id)
    return _needed_gaps(used_parts, parts), _needed_gaps(used_figures, figures)


def other_models(db, item_id, *, copy_id=None, shown=None):
    """Return the set's alternate models (`ready` rows flagged `alternate`, not `shown`, own ones that are not removed too) in `position` order, each as a dict.

    The keys are `model_id`, `title`, `author`, `licence`, `omr_url`, `origin`, `link`, `flags`, `result`, `missing`, `damaged`, `missing_figures`,
    `figure_parts_missing`, `figure_parts_damaged`, `not_matched`, `file_lacks_parts` and `copy_checked`. A row whose placements cannot be
    read is left out. Without `copy_id` (or when `copy_state` has nothing for the copy and this model) `result` and the counts are
    `None`. `result` is `'missing'`, `'missing_uncertain'`, `'uncertain'`, `'none_found'` or `'complete'`: a gap (a part, a damaged
    part, a figure, or a figure's part that the model needs) comes first, then pieces that could not be matched, then a model file that
    lacks parts or a copy not checked to the end. `missing` and `damaged` count plain part instances only (a split pair counts once).
    """
    entries = []
    for row in for_item(db, item_id, include_own=True):
        if row['state'] != 'ready' or 'alternate' not in row['flags'] or row['id'] == shown:
            continue
        try:
            placed = placements(db, row['id'])
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            placed = None            # a sidecar of the wrong shape is left out, never a 500
        if placed is None:
            continue
        flags = list(row['flags'])
        entry = {
            'model_id': row['id'],
            'title': row['title'],
            'author': row['author'],
            'licence': row['licence'],
            'omr_url': row['omr_url'],
            'origin': row['origin'],
            'link': row['link'],
            'flags': flags,
            'result': None,
            'missing': None,
            'damaged': None,
            'missing_figures': None,
            'figure_parts_missing': None,
            'figure_parts_damaged': None,
            'not_matched': None,
            'file_lacks_parts': 'missing_parts' in flags,
            'copy_checked': None,
        }
        try:
            counts = _alternate_counts(db, item_id, copy_id, row['id'], placed) if copy_id is not None else None
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            continue
        if counts is not None:
            entry.update(counts)
            gap = any(entry[key] for key in ('missing', 'damaged', 'missing_figures', 'figure_parts_missing', 'figure_parts_damaged'))
            if gap:
                entry['result'] = 'missing_uncertain' if entry['not_matched'] > 0 else 'missing'
            elif entry['not_matched'] > 0:
                entry['result'] = 'uncertain'
            elif entry['file_lacks_parts'] or not entry['copy_checked']:
                entry['result'] = 'none_found'
            else:
                entry['result'] = 'complete'
        entries.append(entry)
    return entries


def other_model_text(entry):
    """Return `(line, notes)` for an `other_models` entry: the one line to show and the notes under it; `(None, [])` without a result."""
    result = entry['result']
    if result is None:
        return None, []
    gap = any(entry[key] for key in ('missing', 'damaged', 'missing_figures', 'figure_parts_missing', 'figure_parts_damaged'))
    if result == 'complete':
        line = 'Every part is there'
    elif result == 'none_found':
        line = 'No missing parts found'
    elif result == 'uncertain':
        line = 'Not certain'
    else:
        words = []
        if entry['missing']:
            words.append(f"{entry['missing']} {'part' if entry['missing'] == 1 else 'parts'} missing")
        if entry['damaged']:
            words.append(f"{entry['damaged']} damaged")
        if entry['missing_figures']:
            words.append(f"{entry['missing_figures']} {'minifigure' if entry['missing_figures'] == 1 else 'minifigures'} missing")
        if entry['figure_parts_missing']:
            words.append('minifigure parts missing')
        if entry['figure_parts_damaged']:
            words.append('minifigure parts damaged')
        line = ' · '.join(words)
        if result == 'missing_uncertain':
            line += ', not certain'
    notes = []
    if entry['not_matched'] and entry['not_matched'] > 0:
        count = entry['not_matched']
        notes.append(f"{count} {'piece' if count == 1 else 'pieces'} could not be matched to the set's part list.")
    if entry['file_lacks_parts']:
        notes.append('The model file itself lacks parts.')
    if not gap and not entry['copy_checked']:
        notes.append('This copy is not checked to the end.')
    return line, notes


def _unmatched_pieces(parts, inst, placed):
    """`{(ldraw number, colour code): pieces}` of the `None` entries of `placed`. The members of one split part (`GROUPS`) that are
    all unmatched are one piece, under the number of the whole part."""
    numbers = [ldraw.normalise(part)[0] for part in parts]
    found = Counter((numbers[entry[0]], entry[1]) for entry, tied in zip(inst, placed) if tied is None)
    for group in GROUPS:
        members = group['members']
        if sum(members.values()) < 2:
            continue
        for code in {code for number, code in found if number in members}:
            wholes = min(found[member, code] // per_whole for member, per_whole in members.items())
            if not wholes:
                continue
            for member, per_whole in members.items():
                found[member, code] -= wholes * per_whole
            found[group['whole'], code] += wholes
    return +found


def _unmatched_groups(db, pieces, within):
    """The `pieces` of `_unmatched_pieces` grouped by part and colour: the catalogue part and colour where the LDraw number and code
    resolve to one, else the number and code themselves. `within` are the set's item ids, as for the ties."""
    resolver = ldraw.Resolver(db)
    groups = {}
    for (number, code), quantity in pieces.items():
        item_id = getattr(resolver.resolve(number, code, within=within), 'item_id', None)
        color_id = resolver.colour(code).color_id
        key = (number if item_id is None else None, item_id, color_id, code if color_id is None else None)
        group = groups.setdefault(key, {'item_id': item_id, 'color_id': color_id, 'number': number, 'quantity': 0})
        group['quantity'] += quantity
    return list(groups.values())


def _not_matched_lines(db, pieces, within):
    """The lines of the unmatched `pieces`, largest quantity first, then name: each `dict(item_id, color_id, name, color_name, rgb,
    ink, image, number, quantity)`. A part the catalogue does not know has its LDraw number as name and number, and no `item_id`."""
    from brickwork.core import collection

    if not pieces:
        return []
    groups = _unmatched_groups(db, pieces, within)
    known = [group for group in groups if group['item_id'] is not None]
    wanted = [{'item_id': group['item_id'], 'color_id': group['color_id']} for group in known]
    named = {id(group): row for group, row in zip(known, collection.decorate(db, wanted) if wanted else ())}
    colours = collection.colour_words(db, {group['color_id'] for group in groups if group['color_id'] is not None})
    lines = []
    for group in groups:
        row = named.get(id(group), {})
        color_name, rgb, ink = colours.get(group['color_id'], (None, None, None))
        lines.append({
            'item_id': group['item_id'],
            'color_id': group['color_id'],
            'name': row.get('name') or group['number'],
            'color_name': color_name,
            'rgb': rgb,
            'ink': ink,
            'image': row.get('image'),
            'number': row.get('item_no') or group['number'],
            'quantity': group['quantity'],
        })
    lines.sort(key=lambda line: (-line['quantity'], line['name'].casefold(), line['number'], line['color_name'] or ''))
    return lines


def _alternate_stock_gaps(db, model_id, *, donors=False, disassembled=False):
    """An alternate model's own part list against all loose stock, with the pieces of donor and disassembled copies when switched on (#1584: an alternate is a real build, #1554): `(gaps, figure_gaps, numbers)`
    in the shapes of `build_scout.set_gaps` and `set_detail`'s numbers, the need of a line being the model's tied pieces of it (a figure: its
    placed figures). `None` without placements or when the file lacks parts (`missing_parts`): the answer would leave those pieces out and
    could read complete. `numbers` also has `not_matched` (the pieces not tied to the set's list, #1619) and `not_matched_lines`; they are
    part of `parts_total` and count as not there."""
    from brickwork.core import build_scout, set_scoring

    placed = placements(db, model_id)
    if placed is None:
        return None
    flags = (get(db, model_id, include_own=True) or {}).get('flags') or []
    if 'missing_parts' in flags:
        return None     # a file that lacks parts would read complete without them: no stock answer (review of #1584)
    used_parts = defaultdict(int)
    figure_numbers = defaultdict(set)
    for entry in placed:
        kind = _entry_kind(entry)
        if kind == 'part':
            used_parts[(entry[0], entry[1])] += 1
        elif kind == 'figure':
            figure_numbers[entry[0]].add(entry[2])
    if not used_parts and not figure_numbers:
        return None     # nothing tied: there is nothing to compare, and no need must not read as "I can build all of this"
    pile = build_scout.pile_of(build_scout.piece_rows(db, donors=donors, disassembled=disassembled))
    gaps = {}
    available = 0
    for (item_id, color_id), need in used_parts.items():
        have = min(pile.get(set_scoring.key_of(item_id, color_id), 0), need)
        available += have
        if have < need:
            gaps[(item_id, color_id)] = {'missing': need - have, 'damaged': 0, 'quantity': need}
    figure_gaps = {}
    have_f = need_f = 0
    for figure, numbers in figure_numbers.items():
        need = len(numbers)
        have = min(pile.get(set_scoring.key_of(figure, None), 0), need)
        have_f += have
        need_f += need
        if have < need:
            figure_gaps[figure] = {'missing': need - have, 'damaged': 0, 'quantity': need}
    unmatched = not_matched_of(db, model_id, placed)
    if unmatched is None:
        return None
    not_matched = unmatched['not_matched']
    tied = sum(used_parts.values())
    total = tied + not_matched
    percent = build_scout.percent_of(available, total, have_f, need_f)
    if not_matched:
        percent = 1000 * available // total / 10      # down, so that the whole percent cannot be rounded up on the way (#1619)
    numbers = {
        'percent': percent,
        'parts_available': available,
        'parts_total': total,
        'missing_parts': tied - available,
        'missing_lines': len(gaps),
        'missing_figures': need_f - have_f,
        **unmatched,
    }
    return gaps, figure_gaps, numbers


def not_matched_of(db, model_id, placed=None):
    """`dict(not_matched, not_matched_lines)`: the pieces of a model that are not tied to the set's part list, as a number and as lines
    (#1619). `placed` is `placements(db, model_id)` when the caller has it. `None` when the model has no placements."""
    placed = placements(db, model_id) if placed is None else placed
    sc = sidecar(db, model_id)
    if placed is None or sc is None or len(sc.get('inst', [])) != len(placed):      # the last: converted again between the two reads
        return None
    row = get(db, model_id, include_own=True)
    if row is None:      # an own model removed between the reads
        return None
    pieces = _unmatched_pieces(sc.get('parts', []), sc.get('inst', []), placed)
    inv = inventory_lines(db, row['item_id'])
    within = {item_id for item_id, _ in inv['lines']} | {item_id for lines in inv['figure_parts'].values() for item_id, _ in lines}
    return {'not_matched': sum(pieces.values()), 'not_matched_lines': _not_matched_lines(db, pieces, within)}


def alternate_of(db, model_id, set_item_id):
    """The row of `model_id` when it is a ready alternate model of this set, else `None`."""
    row = get(db, model_id, include_own=True) if model_id is not None else None
    if row is None or row['item_id'] != set_item_id or row['state'] != 'ready' or 'alternate' not in (row.get('flags') or []):
        return None
    return row


def alternate_gaps(db, model_id, set_item_id, *, donors=False, disassembled=False):
    """`(gaps, figure_gaps, numbers)` of a ready alternate model of this set against all loose stock (and the copies switched on), else
    `None`: no alternate of this set, or one without an answer (`alternate_of` tells which)."""
    if alternate_of(db, model_id, set_item_id) is None:
        return None
    return _alternate_stock_gaps(db, model_id, donors=donors, disassembled=disassembled)


def stock_gaps(db, model_id, *, donors=False, disassembled=False):
    """The gaps of a ready model against all loose stock (and the copies switched on), `(gaps, figure_gaps)` in the shapes of `build_scout.set_gaps`: an alternate model's own
    part list, else the set's (`ValueError` for a set Build Scout cannot compare). `None` when the model is not ready."""
    from brickwork.core import build_scout

    row = get(db, model_id, include_own=True)
    if row is None or row['state'] != 'ready':
        return None
    if 'alternate' in (row.get('flags') or []):
        own = _alternate_stock_gaps(db, model_id, donors=donors, disassembled=disassembled)
        return None if own is None else own[:2]
    return build_scout.set_gaps(db, row['item_id'], donors=donors, disassembled=disassembled)


def _export_url(row, missing, switched):
    """The missing.xml address of a model's gaps against loose stock: the set's, with `?model=` for an alternate (#1618). `None` when
    nothing is `missing` or a stock switch is on (`switched`)."""
    if switched or not missing:
        return None
    url = f"/workbench/build-scout/{row['item_id']}/missing.xml"
    return f"{url}?model={row['id']}" if 'alternate' in (row.get('flags') or []) else url


def buildable(db, model_id, *, donors=False, disassembled=False):
    """A ready model's state against all loose stock (no source chosen), with the pieces of donor and disassembled copies when switched on (then also `not_checked`): the state_for_gaps keys with copy_id None, `complete` (build_scout.build_answer), Build Scout's numbers (percent, below 100 unless complete, parts_available, parts_total, missing_parts, missing_lines, missing_figures), not_matched and not_matched_lines (0 and empty for the set's own model, #1619) and export_url, the Build Scout missing.xml link of the set, for an alternate model with `?model=<id>` (its own missing parts, #1618), or None when nothing is missing or a switch is on; a copy is never in this link. The numbers are the set's; for an alternate model the positions and the numbers come from the model's own part list (#1584). `None` when the model is not ready or the set is not one Build Scout can compare."""
    from brickwork.core import build_scout

    from ..store4.connect import has_catalogue

    row = get(db, model_id, include_own=True)
    if row is None or row['state'] != 'ready' or not has_catalogue(db):     # no catalogue: Build Scout has nothing to compare with
        return None
    try:
        set_part_gaps, set_figure_gaps = build_scout.set_gaps(db, row['item_id'], donors=donors, disassembled=disassembled)
        numbers = build_scout.set_detail(db, row['item_id'], donors=donors, disassembled=disassembled)
    except ValueError:
        return None
    gaps, figure_gaps = set_part_gaps, set_figure_gaps
    switched = {key: numbers[key] for key in ('not_checked',) if key in numbers}      # read before an alternate's numbers replace these
    alternate = 'alternate' in (row.get('flags') or [])
    if alternate:
        own = _alternate_stock_gaps(db, model_id, donors=donors, disassembled=disassembled)
        if own is None:
            return None
        gaps, figure_gaps, numbers = own
    result = state_for_gaps(db, model_id, gaps, figure_gaps)
    if result is None:
        return None
    complete, _ = build_scout.build_answer(numbers)
    result.update(
        switched,
        complete=complete,
        percent=numbers['percent'] if complete else min(99.9, numbers['percent']),     # Build Scout's percent is the parts' alone: all parts and a figure missing is no 100 (#1846)
        parts_available=numbers['parts_available'],
        parts_total=numbers['parts_total'],
        missing_parts=numbers['missing_parts'],
        missing_lines=numbers['missing_lines'],
        missing_figures=numbers['missing_figures'],
        not_matched=numbers.get('not_matched', 0),
        not_matched_lines=numbers.get('not_matched_lines', []),
        # the link is for loose stock alone, so there is none with a switch on (#1826); an alternate's link names the model and gives its own gaps (#1618)
        export_url=_export_url(row, bool(gaps or figure_gaps), donors or disassembled),
    )
    return result


def sub_name(path, set_no):
    """Return a clean display name for a sidecar `subs` entry."""
    segment = path.split(' > ')[-1].strip()
    name = re.sub(r'\.(?:ldr|dat)$', '', segment, flags=re.IGNORECASE)
    base = set_no.split('-')[0] if set_no else ''
    if base:
        name = re.sub(rf'^{re.escape(base)}(?:-\d+)?\s*-\s*', '', name)
    name = name.strip()
    if not name:
        return segment
    return name[:1].upper() + name[1:]


def parse_sub(raw, subs):
    """Parse the `?sub=` query value into `'whole'`, `'main'`, or a 1-based sub-model index."""
    if raw is None or raw == '' or raw == 'whole':
        return 'whole'
    if raw == 'main':
        return 'main'
    if isinstance(raw, str) and len(raw) <= 6 and raw.isascii() and raw.isdigit():
        idx = int(raw)
        if 1 <= idx < len(subs or ()):
            return idx
    return 'whole'


def sub_mask(sc, choice):
    """Return the `inst` positions shown for `choice`, or `None` for `'whole'`."""
    if choice == 'whole':
        return None
    inst = sc.get('inst') or []
    if choice == 'main':
        return [pos for pos, row in enumerate(inst) if row[3] == 0]
    subs = sc.get('subs') or ['main']
    if not isinstance(choice, int) or isinstance(choice, bool) or choice < 1 or choice >= len(subs):
        return []
    target = subs[choice]
    prefix = target + ' > '
    wanted = {i for i, path in enumerate(subs) if path == target or path.startswith(prefix)}
    return [pos for pos, row in enumerate(inst) if row[3] in wanted]


def sub_choices(sc, set_no):
    """Return the `(index, label)` picker list for a sidecar's sub-models, excluding `main`."""
    subs = sc.get('subs') or ['main']
    return [(k, sub_name(path, set_no)) for k, path in enumerate(subs) if k >= 1]


def _sub_section_map(subs):
    """Map each `subs` index to `0` (`main`) or its top-level two-segment section index."""
    top_sections = [
        (k, path) for k, path in enumerate(subs)
        if k >= 1 and len(path.split(' > ')) == 2
    ]
    top_by_path = {path: k for k, path in top_sections}
    sub_to_top = {}
    for k, path in enumerate(subs):
        if k == 0:
            sub_to_top[0] = 0
            continue
        parts = path.split(' > ')
        if len(parts) >= 2:
            top_idx = top_by_path.get(' > '.join(parts[:2]))
            if top_idx is not None:
                sub_to_top[k] = top_idx
    return top_sections, sub_to_top


def _section_entry(sub, name, counts, with_copy):
    """Build one section summary dict from tallied piece counts."""
    tied = counts['tied']
    entry = {
        'sub': sub,
        'name': name,
        'instances': counts['instances'],
        'tied': tied,
    }
    if not with_copy:
        entry['status'] = 'untied' if tied == 0 else 'complete'
        entry['label'] = name
        return entry
    missing = counts['missing']
    damaged = counts['damaged']
    if tied == 0:
        status, label = 'untied', f"{name}: not on the set's list"
    elif missing > 0:
        status, label = 'missing', f'{name}: {missing} missing'
    elif damaged > 0:
        status, label = 'damaged', f'{name}: {damaged} damaged'
    else:
        status, label = 'complete', f'{name}: complete'
    entry['missing'] = missing
    entry['damaged'] = damaged
    entry['status'] = status
    entry['label'] = label
    return entry


def sections(db, model_id, copy_id=None):
    """Return per-section status for a `ready` model (and optional copy), or `None`."""
    from brickwork.core import collection

    row = get(db, model_id, include_own=True)
    if row is None or row['state'] != 'ready':
        return None
    sc = sidecar(db, model_id)
    if sc is None:
        return None
    inst = sc.get('inst') or []
    placed = placements(db, model_id)
    if placed is None or len(placed) != len(inst):
        return None
    state = None
    if copy_id is not None:
        state = copy_state(db, copy_id, model_id)
        if state is None:
            return None

    subs = sc.get('subs') or ['main']
    top_sections, sub_to_top = _sub_section_map(subs)
    if not top_sections:
        return {
            'model_id': model_id,
            'copy_id': copy_id,
            'sections': [],
            'section_of': [None] * len(subs),
        }

    missing_set = set(state['missing']) if state is not None else set()
    damaged_set = set(state['damaged']) if state is not None else set()
    counts = defaultdict(lambda: {'instances': 0, 'tied': 0, 'missing': 0, 'damaged': 0})
    for pos, inst_row in enumerate(inst):
        entry = placed[pos]
        if entry is not None and len(entry) == 3 and entry[2] == 'with':
            continue
        top_idx = sub_to_top.get(inst_row[3])
        if top_idx is None:
            continue
        bucket = counts[top_idx]
        bucket['instances'] += 1
        if entry is not None:
            bucket['tied'] += 1
        if pos in missing_set:
            bucket['missing'] += 1
        if pos in damaged_set:
            bucket['damaged'] += 1

    with_copy = state is not None
    try:
        detail = collection.detail(db, row['item_id'])
    except ValueError:
        return None     # the set is gone: not found, as for the other model reads
    set_no = (detail.get('item_no') or '') if detail else ''
    section_list = []
    listed_pos = {}
    if counts[0]['instances'] > 0:
        listed_pos[0] = len(section_list)
        section_list.append(_section_entry('main', 'Main model', counts[0], with_copy))
    for k, path in top_sections:
        if counts[k]['instances'] > 0:
            listed_pos[k] = len(section_list)
            section_list.append(_section_entry(k, sub_name(path, set_no), counts[k], with_copy))

    section_of = [listed_pos.get(sub_to_top.get(k)) for k in range(len(subs))]
    return {
        'model_id': model_id,
        'copy_id': copy_id,
        'sections': section_list,
        'section_of': section_of,
    }


def section_counts(db, model_id):
    """Return placed piece counts per section for a `ready` model with sub-models, or `None`."""
    from brickwork.core import collection

    row = get(db, model_id, include_own=True)
    if row is None or row['state'] != 'ready':
        return None
    sc = sidecar(db, model_id)
    if sc is None:
        return None
    inst = sc.get('inst') or []
    placed = placements(db, model_id)
    if placed is None or len(placed) != len(inst):
        return None
    subs = sc.get('subs') or ['main']
    top_sections, sub_to_top = _sub_section_map(subs)
    if not top_sections:
        return None

    counts = {}
    for pos, inst_row in enumerate(inst):
        entry = placed[pos]
        if not isinstance(entry, (list, tuple)) or len(entry) < 2 or (len(entry) == 3 and entry[2] == 'with'):
            continue                                     # untied, 'with', or a wrong-shaped cache entry
        if entry[1] is None:
            continue                                     # a figure component: the check lists whole figures, not their parts
        top_idx = sub_to_top.get(inst_row[3])
        if top_idx is None:
            continue
        key = (entry[0], entry[1])
        section_lines = counts.setdefault(top_idx, {})
        section_lines[key] = section_lines.get(key, 0) + 1

    try:
        detail = collection.detail(db, row['item_id'])
    except ValueError:
        return None
    set_no = (detail.get('item_no') or '') if detail else ''
    result = []
    if counts.get(0):
        result.append({
            'section': {'sub': 'main', 'name': 'Main model', 'label': 'Main model'},
            'lines': counts[0],
        })
    for k, path in top_sections:
        if counts.get(k):
            name = sub_name(path, set_no)
            result.append({
                'section': {'sub': k, 'name': name, 'label': name},
                'lines': counts[k],
            })
    return result


def _steps_choice(sub, subs):
    """Normalise a `sub` argument (str, int or `None`) to `'whole'`, `'main'`, or a sub index."""
    if sub is None or sub == '' or sub == 'whole':
        return 'whole'
    if sub == 'main':
        return 'main'
    if isinstance(sub, bool):
        return 'whole'
    if isinstance(sub, str) and len(sub) <= 6 and sub.isascii() and sub.isdigit():
        sub = int(sub)
    if isinstance(sub, int) and 1 <= sub < len(subs):
        return sub
    return 'whole'


def _part_key(entry):
    """The `(item_id, color_id)` line a placements entry counts under, or `None` for an untied instance."""
    if entry is None:
        return None
    if len(entry) == 3 and entry[2] != 'with':
        return (entry[0], None)
    return (entry[0], entry[1])


LAYER_HEIGHT = 24  # a brick is 24 LDraw units high


def _step_numbers(inst):
    """The step of each instance as the steps read groups them, `(kind, numbers)`, one helper for the state and the steps reads (#1563):
    the step marker; in a model without step markers (every instance at step 0) its layer of `LAYER_HEIGHT` by height, layer 0 the
    bottom, kind `'layers'`. `numbers` is `None` for a model without step markers and without heights: it has no step to name."""
    stepless = bool(inst) and all(r[2] == 0 for r in inst)
    if not stepless:
        return 'steps', [r[2] for r in inst]
    if all(len(r) > 5 and type(r[5]) is int for r in inst):
        bottom = min(r[5] for r in inst)
        return 'layers', [(r[5] - bottom) // LAYER_HEIGHT for r in inst]
    return 'steps', None


step_numbers = _step_numbers     # for the web view, which opens a part's step


def _first_stuck_step(numbers, stuck_positions):
    """The lowest step (`_step_numbers`) of the stuck positions; `None` when nothing is stuck or the model has no step numbers. 0 is a step."""
    if numbers is None or not stuck_positions:
        return None
    return min(numbers[pos] for pos in stuck_positions)


def steps(db, model_id, copy_id=None, sub=None, with_positions=False, *, state=None):
    """Return the build steps of a `ready` model (parts per step, and with a copy what is missing), or `None`.

    A part line's `count`, `missing` and `have` are set-list items (a minifigure or a split part counts once; a line with only second halves in a step has `count` 0), `pieces` is its model instances in the step.

    A model without step markers is cut into layers of `LAYER_HEIGHT` by height (layer 0 is the bottom) with kind `'layers'`; a converter-2 sidecar without heights stays one step 0 with kind `'steps'` and a `null` first stuck step (#1563). When `with_positions` is true, each step entry also includes a sorted `positions` list of the kept instance indices in that step. A `state` dict (as `buildable` or `copy_state` returns) stands in for the copy lookup, so the loose-parts state of a set without a copy gets the same missing counts and first stuck step.
    """
    row = get(db, model_id, include_own=True)
    if row is None or row['state'] != 'ready':
        return None
    sc = sidecar(db, model_id)
    if sc is None:
        return None
    inst = sc.get('inst') or []
    subs = sc.get('subs') or ['main']
    placed = placements(db, model_id)
    if placed is None or len(placed) != len(inst):
        return None
    if copy_id is not None:
        state = copy_state(db, copy_id, model_id)
        if state is None:
            return None
    kind, numbers = _step_numbers(inst)

    choice = _steps_choice(sub, subs)
    if choice == 'whole':
        kept = list(range(len(inst)))
    elif choice == 'main':
        kept = [pos for pos in range(len(inst)) if inst[pos][3] == 0]
    else:
        target = subs[choice]
        prefix = target + ' > '
        wanted = {i for i, path in enumerate(subs) if path == target or path.startswith(prefix)}
        kept = [pos for pos in range(len(inst)) if inst[pos][3] in wanted]

    missing_set = set()
    if state is not None:
        stood = {pos for entry in state['substituted'] for pos in entry['at']}
        missing_set = set(state['missing']) - stood

    by_step = defaultdict(list)
    for pos in kept:       # layers count from the whole model's bottom: layer numbers do not move with `sub`
        by_step[inst[pos][2] if numbers is None else numbers[pos]].append(pos)

    step_list = []
    for step in sorted(by_step):
        positions = by_step[step]
        step_subs = sorted({inst[pos][3] for pos in positions} - {0})
        pieces = {}
        items = defaultdict(set)            # per line: a figure's number, or a whole part's position
        missing_items = defaultdict(set)
        untied_count = 0
        for pos in positions:
            key = _part_key(placed[pos])
            if key is None:
                untied_count += 1
                continue
            pieces[key] = pieces.get(key, 0) + 1
            entry_kind = _entry_kind(placed[pos])
            if entry_kind == 'with':
                continue
            item = placed[pos][2] if entry_kind == 'figure' else pos
            items[key].add(item)
            if pos in missing_set:
                missing_items[key].add(item)
        parts_list = []
        for key, piece_total in pieces.items():
            part = {'item_id': key[0], 'color_id': key[1], 'count': len(items[key]), 'pieces': piece_total}
            if state is not None:
                part['missing'] = len(missing_items[key])
                part['have'] = part['count'] - part['missing']
            parts_list.append(part)
        entry = {'step': step, 'subs': step_subs, 'parts': parts_list, 'untied': untied_count}
        if with_positions:
            entry['positions'] = sorted(positions)
        step_list.append(entry)

    first_stuck_step = None if state is None else _first_stuck_step(numbers, missing_set)

    return {
        'kind': kind,
        'model_id': row['id'],
        'copy_id': copy_id,
        'steps': step_list,
        'first_stuck_step': first_stuck_step,
    }


_STILL_MAX_BYTES = 3 * 1024 * 1024
_STILL_LOCK = threading.Lock()                          # first post wins: the check and the write are one step per process
_STILL_SIZE = (1024, 1024)
_STILL_KEY = 'bw-key'


class StillRefused(Exception):
    """Raised when a model still upload is rejected."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def converted_digits(row):
    """Return the digits of `row['converted_at']`, or `''` when `None`."""
    value = row['converted_at']
    if value is None:
        return ''
    return ''.join(ch for ch in str(value) if ch.isdigit())


def _still_file_path(models_dir, model_id):
    path = models_dir / f'{model_id}.still.png'
    return path if path.is_absolute() else path.absolute()


def _current_still_path(row, models_dir):
    if row is None or row['state'] != 'ready':
        return None
    digits = converted_digits(row)
    if not digits:
        return None
    path = _still_file_path(models_dir, row['id'])
    if not path.is_file():
        return None
    try:
        still_time = path.stat().st_mtime_ns
    except OSError:
        return None
    for suffix in ('.bw.json', '.glb'):                 # files installed after the still was taken, even if the row was not updated
        try:
            if (models_dir / f"{row['id']}{suffix}").stat().st_mtime_ns > still_time:
                return None
        except OSError:
            pass
    try:
        with Image.open(path) as img:
            if img.format != 'PNG' or img.info.get(_STILL_KEY) != digits:
                return None
    except Exception:
        return None
    return path


def _still_credit(row):
    author = (row['author'] or '').strip() or 'Unknown'
    raw_licence = (row['licence'] or '').strip()
    if not raw_licence:
        return f'3D model by {author}, converted from the LDraw Official Model Repository; parts LDraw.org'
    licence = 'CC0' if 'CC0' in raw_licence else raw_licence
    return f'3D model by {author}, {licence}, converted from the LDraw Official Model Repository; parts LDraw.org'


def still_path(db, model_id):
    """Return the absolute path of a `ready` model's current still PNG, or `None`."""
    return _current_still_path(get(db, model_id), _models_dir(db))


def stills(db, item_ids):
    """Return `{item_id: {'url': ..., 'credit': ...}}` for each item whose main `ready` model has a current still."""
    ids = list(dict.fromkeys(item_ids))
    if not ids:
        return {}
    rows = db.execute(
        f"{_SELECT} WHERE item_id IN (SELECT value FROM json_each(?)) AND state='ready' AND origin='omr' ORDER BY item_id, position, id",
        (json.dumps(ids),),
    ).fetchall()
    if not rows:
        return {}
    first_by_item = {}
    for raw in rows:
        row = _row_to_dict(raw)
        item_id = row['item_id']
        if item_id not in first_by_item:
            first_by_item[item_id] = row
    models_dir = _models_dir(db)
    result = {}
    for item_id, row in first_by_item.items():
        if _current_still_path(row, models_dir) is None:
            continue
        digits = converted_digits(row)
        result[item_id] = {
            'url': f"/models/{row['id']}/still.png?v={digits}",
            'credit': _still_credit(row),
        }
    return result


def store_still(db, model_id, body, version=None):
    """Validate and store a 1024x1024 still PNG for a `ready` model, returning the path written.

    `version` is the `converted_digits` of the conversion the still was rendered from; another one than the row's is refused (409)."""
    row = get(db, model_id)
    if row is None or row['state'] != 'ready':
        raise StillRefused(404, f'set_model {model_id} is not ready')
    digits = converted_digits(row)
    if not digits:
        raise StillRefused(404, f'set_model {model_id} has no conversion timestamp')
    if version is not None and version != digits:
        raise StillRefused(409, f'set_model {model_id} was converted again since the still was rendered')
    if not isinstance(body, (bytes, bytearray, memoryview)):
        raise StillRefused(400, 'still body must be bytes')
    if len(body) > _STILL_MAX_BYTES:
        raise StillRefused(400, 'still exceeds 3 MB limit')

    models_dir = _models_dir(db)
    try:
        with Image.open(io.BytesIO(body)) as img:
            if img.format != 'PNG':
                raise StillRefused(400, 'still must be a PNG')
            if img.size != _STILL_SIZE:
                raise StillRefused(400, 'still must be 1024x1024')
            if _current_still_path(row, models_dir) is not None:
                raise StillRefused(409, f'set_model {model_id} already has a current still')
            img.load()
            clean = img if img.mode in ('RGB', 'RGBA') else img.convert('RGBA')
            rebuilt = Image.frombytes(clean.mode, clean.size, clean.tobytes())
    except StillRefused:
        raise
    except Exception as exc:
        raise StillRefused(400, 'still is not a valid PNG') from exc

    info = PngImagePlugin.PngInfo()
    info.add_text(_STILL_KEY, digits)
    buf = io.BytesIO()
    rebuilt.save(buf, format='PNG', pnginfo=info)
    png_bytes = buf.getvalue()

    models_dir.mkdir(parents=True, exist_ok=True)
    target = _still_file_path(models_dir, row['id'])
    fd, tmp_name = tempfile.mkstemp(prefix=f'.{target.name}.', suffix='.tmp', dir=models_dir)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(png_bytes)
        os.chmod(tmp_name, 0o644)                      # as the other media files, not mkstemp's 0600
        with _STILL_LOCK:
            if _current_still_path(row, models_dir) is not None:
                raise StillRefused(409, f'set_model {model_id} already has a current still')
            os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target
