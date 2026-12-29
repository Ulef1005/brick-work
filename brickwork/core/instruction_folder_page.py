"""Read-only data and formatting for the Instruction folder section (#1995)."""
from datetime import datetime
import json
import os

from . import add, errors, instruction_scan
from .instruction_folder import FolderError, open_directory
from .pipeline import LIVE_STATES

FIRST_OPEN = 5
PAGE_SIZE = 30
MAX_LIMIT = 100
MAX_POSSIBLE_LISTED = 6
DOCS_URL = 'https://github.com/Ulef1005/brick-work/blob/main/docs/how-to/add-a-box-or-instructions.md#read-pdfs-from-a-folder'

_OPEN_ROWS = 'file_id IS NULL AND ignored_at IS NULL AND missing_at IS NULL'
_WHERE = {
    'open': _OPEN_ROWS,
    'ignored': 'ignored_at IS NOT NULL AND missing_at IS NULL',
    'missing': 'missing_at IS NOT NULL',
}
_OWNERSHIP_REASONS = frozenset(('versions', 'unclear_version'))


def _folder_available():
    """Single check whether the configured instruction folder is a readable directory; never lists its entries."""
    try:
        descriptor = open_directory(())
    except (FolderError, OSError):
        return False
    else:
        os.close(descriptor)
        return True


def _format_stamp(value):
    """Format an ISO timestamp as DD.MM.YYYY, HH:MM for fallback rendering outside the app template globals."""
    if not value:
        return None
    text = str(value).strip()
    try:
        parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        return text
    return parsed.strftime('%d.%m.%Y, %H:%M')


def _counts(db):
    """Current counts read directly from `instruction_folder_file` so updates show right after an assignment."""
    row = db.execute('''
        SELECT
            COUNT(CASE WHEN f.missing_at IS NULL THEN 1 END) AS found,
            COUNT(CASE WHEN f.missing_at IS NULL AND f.file_id IS NOT NULL AND i.id IS NOT NULL AND i.archived_at IS NULL THEN 1 END) AS linked,
            COUNT(CASE WHEN f.missing_at IS NULL AND f.file_id IS NULL AND f.ignored_at IS NULL THEN 1 END) AS to_assign,
            COUNT(CASE WHEN f.missing_at IS NULL AND f.ignored_at IS NOT NULL THEN 1 END) AS ignored,
            COUNT(CASE WHEN f.missing_at IS NOT NULL THEN 1 END) AS missing
        FROM main.instruction_folder_file f
        LEFT JOIN main.instruction_file i ON i.id = f.file_id
    ''').fetchone()
    return dict(found=row['found'], linked=row['linked'], to_assign=row['to_assign'],
                ignored=row['ignored'], missing=row['missing'])


def _job_status(db):
    """Read the newest instruction scan job and whether any scan job is live."""
    live = db.execute(
        f'''SELECT j.id, s.count
            FROM main.job j
            LEFT JOIN main.job_step s ON s.job_id = j.id AND s.name = ?
            WHERE j.kind = ? AND j.state IN {LIVE_STATES}
            ORDER BY j.id DESC LIMIT 1''',
        (instruction_scan.STEP, instruction_scan.KIND),
    ).fetchone()
    latest = db.execute(
        '''SELECT j.id, j.state AS job_state, j.updated_at AS job_updated_at,
                  s.state AS step_state, s.error, s.count, s.updated_at AS step_updated_at
           FROM main.job j
           LEFT JOIN main.job_step s ON s.job_id = j.id AND s.name = ?
           WHERE j.kind = ?
           ORDER BY j.id DESC LIMIT 1''',
        (instruction_scan.STEP, instruction_scan.KIND),
    ).fetchone()
    done_row = None
    if latest is not None and latest['step_state'] == 'done':
        done_row = latest['step_updated_at'] or latest['job_updated_at']
    elif latest is not None:
        finished = db.execute(
            '''SELECT COALESCE(s.updated_at, j.updated_at) AS at
               FROM main.job j
               JOIN main.job_step s ON s.job_id = j.id AND s.name = ?
               WHERE j.kind = ? AND s.state = 'done'
               ORDER BY j.id DESC LIMIT 1''',
            (instruction_scan.STEP, instruction_scan.KIND),
        ).fetchone()
        done_row = finished['at'] if finished else None
    return live, latest, done_row


def _join_and(items):
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f'{items[0]} and {items[1]}'
    return f'{", ".join(items[:-1])} and {items[-1]}'


def _ownership_sentence(numbers, wished_only):
    """Turn owned/wished set numbers into the trailing sentence(s) of a reason text."""
    real_owned = [num for num in numbers if num not in wished_only]
    only_wished = [num for num in numbers if num in wished_only]
    parts = []
    if real_owned:
        parts.append(f'You own {_join_and(real_owned)}.')
    if only_wished:
        verb = 'is' if len(only_wished) == 1 else 'are'
        parts.append(f'{_join_and(only_wished)} {verb} on your wishlist.')
    return ' ' + ' '.join(parts) if parts else ''


def reason_text(match, *, owned=frozenset(), wished_only=frozenset()):
    """Human reason text for a `Match` object."""
    reason = match.reason
    possible = match.possible
    if reason == 'versions':
        if len(possible) > MAX_POSSIBLE_LISTED:
            listed = ', '.join(possible[:MAX_POSSIBLE_LISTED]) + f' and {len(possible) - MAX_POSSIBLE_LISTED} more'
        else:
            listed = ', '.join(possible)
        text = f'Several versions: {listed}.'
        held = [num for num in possible if num in owned]
        return text + _ownership_sentence(held, wished_only)
    if reason == 'unclear_version':
        text = 'The version is not clear.'
        if match.kind == 'suggested' and match.set_number:
            return text + _ownership_sentence([match.set_number], wished_only)
        return text
    if reason == 'not_owned':
        return 'You do not own this set and it is not on your wishlist.'
    if reason == 'year':
        return 'This may be a year.'
    if reason == 'no_number':
        return 'No set number in the name.'
    if reason == 'several':
        return 'The name holds more than one set number.'
    if reason == 'disagree':
        return 'The file and its folder name different sets.'
    if reason == 'unknown_version':
        return 'The catalogue does not know this version.'
    if reason == 'number' and match.set_number:
        return f'The name has the set number {match.set_number}.'
    return ''


def _ownership_sets(db):
    """`(owned_numbers, wished_only_numbers)` from the catalogue and live copies/wishes."""
    from . import models3d
    copy_ids = set(models3d.collection_sets(db, wished=False))
    all_ids = set(models3d.collection_sets(db, wished=True))
    if not all_ids:
        return frozenset(), frozenset()
    wished_only_ids = all_ids - copy_ids
    rows = db.execute(
        "SELECT id, born_key FROM catalogue.item WHERE kind='set' AND retired_at IS NULL AND born_key IS NOT NULL"
        ' AND id IN (SELECT value FROM json_each(?))',
        (json.dumps(list(all_ids)),),
    ).fetchall()
    owned = frozenset(row[1] for row in rows)
    wished_only = frozenset(row[1] for row in rows if row[0] in wished_only_ids)
    return owned, wished_only


def _split_path(path):
    if '/' in path:
        folder, name = path.rsplit('/', 1)
        return name, folder
    return path, ''


def _actions_for(which, match):
    """`(primary, secondary, can_ignore, can_stop_ignoring)` for one file row."""
    if which == 'ignored':
        return None, None, False, True
    if which == 'missing':
        return None, None, False, False
    if match is not None and match.set_number:
        return (
            dict(kind='assign', label=f'Assign to {match.set_number}', number=match.set_number),
            dict(kind='choose', label='Other set'),
            True,
            False,
        )
    if match is not None and match.reason == 'not_owned' and len(match.possible) == 1:
        return (
            dict(kind='assign', label='Assign anyway', number=match.possible[0]),
            None,
            True,
            False,
        )
    return dict(kind='choose', label='Choose a set'), None, True, False


def _format_rows(db, which, rows, *, catalogue_loaded=True):
    """Turn DB/open rows into template dicts, reading ownership sets only when needed."""
    owned, wished_only = frozenset(), frozenset()
    if which == 'open' and catalogue_loaded and any(
        row.get('match') is not None and row['match'].reason in _OWNERSHIP_REASONS for row in rows
    ):
        owned, wished_only = _ownership_sets(db)
    out = []
    for row in rows:
        name, folder = _split_path(row['path'])
        match = row.get('match')
        if which == 'open' and catalogue_loaded and match is not None:
            why = reason_text(match, owned=owned, wished_only=wished_only)
        else:
            why = ''
        primary, secondary, can_ignore, can_stop_ignoring = _actions_for(which, match if catalogue_loaded else None)
        out.append(dict(
            id=row['id'],
            name=name,
            folder=folder,
            why=why,
            primary=primary,
            secondary=secondary,
            can_ignore=can_ignore,
            can_stop_ignoring=can_stop_ignoring,
        ))
    return out


def _open_rows(db):
    """`(rows, catalogue_loaded)`: open rows with matches via `instruction_scan.to_assign`, or raw rows without a catalogue."""
    try:
        return instruction_scan.to_assign(db), True
    except errors.CatalogueNotLoaded:
        raw = db.execute(f'SELECT * FROM main.instruction_folder_file WHERE {_OPEN_ROWS} ORDER BY path').fetchall()
        return [dict(row, match=None, item_id=None) for row in raw], False


def state(db):
    """Read-only state of the Instruction folder section; calls the matcher at most once."""
    has_folder = _folder_available()
    counts = _counts(db)
    live, latest, done_at = _job_status(db)
    scanning_count = 0
    message = None
    if live is not None:
        status = 'scanning'
        scanning_count = int(live['count'] or 0)
    elif latest is not None and 'failed' in (latest['job_state'], latest['step_state']):
        status = 'failed'      # a job can end as failed before its step is marked so
        message = latest['step_state'] == 'failed' and latest['error'] or instruction_scan.STOPPED
    elif latest is not None:
        status = 'done'
    elif has_folder:
        status = 'never'
    elif counts['found'] > 0 or counts['missing'] > 0:
        status = 'done'
    else:
        status = 'none'

    catalogue_loaded = True
    suggested_count = 0
    first_files = []
    if status in ('done', 'failed') and counts['to_assign'] > 0:
        open_rows, catalogue_loaded = _open_rows(db)
        if catalogue_loaded:
            suggested_count = len(instruction_scan.suggested(open_rows))
        first_files = _format_rows(db, 'open', open_rows[:FIRST_OPEN], catalogue_loaded=catalogue_loaded)
    else:
        try:
            add.require_catalogue(db)
        except errors.CatalogueNotLoaded:
            catalogue_loaded = False

    open_remaining = max(0, counts['to_assign'] - len(first_files))
    return dict(
        folder=has_folder,
        status=status,
        message=message,
        scanning_count=scanning_count,
        scanned_at=_format_stamp(done_at),
        scanned_at_iso=done_at,
        catalogue_loaded=catalogue_loaded,
        found=counts['found'],
        linked=counts['linked'],
        to_assign=counts['to_assign'],
        ignored=counts['ignored'],
        missing=counts['missing'],
        suggested=suggested_count,
        files=first_files,
        open_remaining=open_remaining,
        open_next=min(PAGE_SIZE, open_remaining),
        docs_url=DOCS_URL,
    )


def files(db, which, offset=0, limit=PAGE_SIZE):
    """A page of rows for `which` in ('open', 'ignored', 'missing')."""
    if which not in _WHERE:
        raise ValueError('Unknown folder file list')
    offset = max(0, int(offset))
    limit = min(max(1, int(limit)), MAX_LIMIT)
    where = _WHERE[which]
    total = db.execute(f'SELECT count(*) FROM main.instruction_folder_file WHERE {where}').fetchone()[0]
    if which == 'open':
        open_rows, catalogue_loaded = _open_rows(db)
        page_rows = _format_rows(db, 'open', open_rows[offset:offset + limit], catalogue_loaded=catalogue_loaded)
    else:
        raw = db.execute(
            f'SELECT * FROM main.instruction_folder_file WHERE {where} ORDER BY path LIMIT ? OFFSET ?',
            (limit, offset),
        ).fetchall()
        page_rows = _format_rows(db, which, [dict(row, match=None) for row in raw], catalogue_loaded=False)
    next_offset = offset + len(page_rows)
    remaining = max(0, total - next_offset)
    return dict(
        which=which,
        rows=page_rows,
        total=total,
        offset=offset,
        next_offset=next_offset,
        remaining=remaining,
        next_count=min(PAGE_SIZE, remaining),
    )


def sets(db, query):
    """The first sets of the Add search that can take a PDF (a custom set or one without a number cannot), each with its theme and year."""
    from . import custom_items
    if not query.strip():
        return []
    rows = [row for row in add.search(db, 'set', query)['items'] if row['item_id'] and row['number'] and not custom_items.is_custom(db, row['item_id'])][:PAGE_SIZE]
    facts = {r[0]: (r[1], r[2]) for r in db.execute(
        '''SELECT i.id, t.name, i.year FROM catalogue.item i LEFT JOIN catalogue.theme t ON t.id=i.theme_id
           WHERE i.id IN (SELECT value FROM json_each(?))''', (json.dumps([row['item_id'] for row in rows]),))}
    out = []
    for row in rows:
        theme, year = facts.get(row['item_id'], (None, None))
        out.append(dict(number=row['number'], name=row['name'], image=row['image'], theme=theme, year=year))
    return out


def mark_booklets(db, data):
    """Mark the files of `admin.tools_read('instructions')` with `from_folder` and `folder_missing`, and count every row of the list in `coverage`."""
    if not isinstance(data, dict):
        return data
    linked = {
        row['file_id']: row['missing_at'] is not None
        for row in db.execute('SELECT file_id, missing_at FROM main.instruction_folder_file WHERE file_id IS NOT NULL')
    }
    for booklet in data.get('booklets') or ():
        for item in booklet.get('files') or ():
            fid = item.get('id')
            item['from_folder'] = fid in linked
            item['folder_missing'] = bool(linked.get(fid, False))
    for item in data.get('files') or ():
        fid = item.get('id')
        item['from_folder'] = fid in linked
        item['folder_missing'] = bool(linked.get(fid, False))
    if 'coverage' in data:      # a PDF of a set is a row of its own beside the booklets; one that left the folder is no PDF now
        shown = [booklet.get('files') or () for booklet in data.get('booklets') or ()] + [(item,) for item in data.get('files') or ()]
        data['coverage'] = dict(total=len(shown), covered=sum(any(not item['folder_missing'] for item in row) for row in shown))
    return data
