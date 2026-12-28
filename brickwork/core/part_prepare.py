"""Background preparation of the 3D shapes of the most common parts, one part per drainer pass.

Nothing is kept on disk besides the shapes themselves, so a stopped server resumes by skipping shapes that are already made or remembered
as failed. Prepared shapes carry the oldest mtime so the store's size limit removes them before any shape a user opened."""
from collections import defaultdict
from contextlib import closing
import logging
from pathlib import Path
import time

from . import media, part_search, part_shape
from .connect import catalogue_path, connect
from .read_only import read_only

logger = logging.getLogger(__name__)

COMMON_PARTS = 600
PAUSE = 1                                       # seconds between two parts
HOLD_BACK = 10                                  # seconds the background keeps away after a user's request or a busy lock
BUDGET = part_shape.STORE_LIMIT // 2
RETRY_SECONDS = part_search.RETRY_SECONDS
_BATCH = 200

_states = {}                                    # resolved db path -> dict of in-memory progress


def _key(path, library):
    return (part_search._identity(catalogue_path(path)), library['release'], part_shape.CONVERTER_VERSION)


def _eligible(path):
    """`(root, library)` when this process may prepare shapes for `path`, else None."""
    if read_only() or not catalogue_path(path).is_file():
        return None
    library = part_search._release(path)
    if library is None:
        return None
    return media.root_for(Path(path).resolve()), library


def _marker_wait(root):
    """Seconds left to keep away after a user asked for a shape to be made; a future timestamp counts as old."""
    asked = part_shape.asked_at(root)
    if asked is None:
        return 0
    age = time.time() - asked
    if age < 0 or age >= HOLD_BACK:
        return 0
    return HOLD_BACK - age


def _load_parts(path, library, limit):
    """Up to `limit` `(item_id, ldraw_number)` pairs of the most common eligible parts with a file of their own, deduplicated by LDraw number."""
    if limit <= 0:
        return []
    parts_dir = Path(library['dir']) / 'parts'

    def job():
        found, seen = [], set()
        with closing(connect(path, read_only=True)) as db:
            cursor = db.execute('''SELECT i.id, c.name, count(DISTINCT ip.inventory_id) AS sets
                                   FROM catalogue.inventory_part ip
                                   JOIN catalogue.item i ON i.id=ip.item_id
                                   LEFT JOIN catalogue.part_category c ON c.id=i.category_id
                                   WHERE i.born_namespace='parts' AND i.retired_at IS NULL
                                   GROUP BY i.id
                                   ORDER BY sets DESC, i.id''')
            while len(found) < limit:
                rows = cursor.fetchmany(_BATCH)
                if not rows:
                    break
                ids = [r[0] for r in rows]
                marks = ','.join('?' * len(ids))
                rels = defaultdict(set)
                for child, rel_type in db.execute(f'SELECT child_item_id, rel_type FROM catalogue.part_relationship WHERE child_item_id IN ({marks})', ids):
                    rels[child].add(rel_type)
                candidates = [r[0] for r in rows if not part_search.is_variant(rels.get(r[0], ()), r[1])]
                if not candidates:
                    continue
                numbers = part_shape._numbers_of(db, candidates)
                for item_id in candidates:
                    number = part_shape._own_number(parts_dir, numbers[item_id])
                    if number is None or number in seen:
                        continue
                    seen.add(number)
                    found.append((item_id, number))
                    if len(found) >= limit:
                        break
        return found

    return part_search._in_thread(job)


def _new_state(key):
    return dict(key=key, parts=None, pos=0, made=0, failed=0, next_at=0.0, started=False, started_at=0.0, done=False, retry=False)


def _ready_count(root, parts, library):
    return sum(1 for _, number in parts if part_shape._stored(part_shape._folder(root, number, library)))


def _log_end(state, root, library):
    count, size = part_shape.store_usage(root, library)
    minutes = (time.monotonic() - state['started_at']) / 60
    logger.info(
        'Prepared 3D shapes: %d made, %d failed, %d shapes total (%.1f MB) in %.1f min',
        state['made'], state['failed'], count, size / (1024 * 1024), minutes,
    )


def _retry_later(state):
    state['done'] = True
    state['retry'] = True
    state['next_at'] = time.monotonic() + RETRY_SECONDS


def _finish(state, root, library):
    state['done'] = True
    state['retry'] = False
    if state['started']:
        _log_end(state, root, library)


def _current_state(path, library):
    name = str(Path(path).resolve())
    key = _key(path, library)
    state = _states.get(name)
    if state is None or state['key'] != key:
        state = _new_state(key)
        _states[name] = state
    return state


def wait(path):
    """Seconds until the next step is worth it while there is work left, else None. Never raises."""
    try:
        eligible = _eligible(path)
        if eligible is None:
            return None
        root, library = eligible
        key = _key(path, library)
        state = _states.get(str(Path(path).resolve()))
        if state is None or state['key'] != key:
            return 0
        now = time.monotonic()
        if state['done']:
            if state['retry'] and now >= state['next_at']:
                return 0
            return None
        return max(0, state['next_at'] - now, _marker_wait(root))
    except Exception:
        logger.warning('Could not read the part shape preparation wait', exc_info=True)
        return None


def due(path):
    """Would `step` do something, or does this process not know yet? Cheap and never raises."""
    try:
        eligible = _eligible(path)
        if eligible is None:
            return False
        _, library = eligible
        key = _key(path, library)
        state = _states.get(str(Path(path).resolve()))
        if state is None or state['key'] != key:
            return True
        if state['done']:
            return state['retry'] and time.monotonic() >= state['next_at']
        return True
    except Exception:
        logger.warning('Could not tell whether 3D part shapes are due', exc_info=True)
        return False


def step(path):
    """Prepare at most one common part's 3D shape; return True when one was tried."""
    eligible = _eligible(path)
    if eligible is None:
        return False
    root, library = eligible
    state = _current_state(path, library)
    now = time.monotonic()
    if state['done']:
        if not state['retry'] or now < state['next_at']:
            return False
        state['done'] = False
        state['retry'] = False
    if now < state['next_at'] or _marker_wait(root) > 0:
        return False
    try:
        if state['parts'] is None:
            state['parts'] = _load_parts(path, library, COMMON_PARTS)
        parts = state['parts']
        while state['pos'] < len(parts):
            item_id, number = parts[state['pos']]
            folder = part_shape._folder(root, number, library)
            if part_shape._stored(folder) or part_shape._failure(folder) is not None:
                state['pos'] += 1
                continue
            _, size = part_shape.store_usage(root, library)
            if size >= BUDGET:
                _finish(state, root, library)
                return False
            if not state['started']:
                already = _ready_count(root, parts, library)
                state['started'] = True
                state['started_at'] = time.monotonic()
                logger.info('Preparing the 3D shapes of %d common parts, %d are there already', len(parts), already)
            with closing(connect(path, read_only=True)) as db:
                outcome = part_shape.prepare(db, item_id, library)
            if outcome == 'busy':
                state['next_at'] = time.monotonic() + HOLD_BACK
                return False
            if outcome == 'save_failed':
                _retry_later(state)
                return False
            if outcome in ('not_own', 'already'):
                state['pos'] += 1
                continue
            if outcome == 'made':
                state['made'] += 1
            else:
                state['failed'] += 1
            state['pos'] += 1
            _, size = part_shape.store_usage(root, library)
            if state['pos'] >= len(parts) or size >= BUDGET:
                _finish(state, root, library)
            else:
                state['next_at'] = time.monotonic() + PAUSE
            return True
        _finish(state, root, library)
        return False
    except Exception:
        if state['parts'] is not None:
            state['pos'] += 1                      # a part that always raises must not hold up the ones after it
        _retry_later(state)
        raise
