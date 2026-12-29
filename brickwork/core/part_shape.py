"""One part as a 3D shape (#1985): converted once, in one neutral colour (LDraw code 16), by the converter that sets use; the browser repaints it.

The store (`data/part-shapes` under the media root) holds one folder per part number, library release and converter version. It is only a
cache: it can be deleted at any time, and a shape is then made again when it is asked for.

A page tells the colours apart in the GLB like this: the neutral faces are the material whose `extras.code` is `"16"` and whose name does not
end with ` - Edge`; the edge lines are the material whose name ends with ` - Edge`; every other material is a printed colour and keeps its own."""
from collections import defaultdict
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile

from ..ldraw3d import CONVERTER_VERSION
from ..store4.connect import has_catalogue
from ..store4.omr import HEADER_LINE_LIMIT, clean_value, read_header
from . import model_convert, part_search
from .media import media_root
from .read_only import read_only

logger = logging.getLogger(__name__)

STORE = 'data/part-shapes'
STORE_LIMIT = 200 * 1024 * 1024                 # bytes
MOVED_HOPS = 5
PREPARE_TIMEOUT = 20                            # seconds a background conversion may keep a user or a job waiting
NO_SURFACE_MESSAGE = 'The part has no surface to show'
SAVE_FAILED_MESSAGE = 'The 3D shape could not be saved'
_FILES = {'file': 'shape.glb', 'gz': 'shape.glb.gz', 'info': 'shape.bw.json'}
_FAILURE = 'failed.json'
_STAGING = '.new-'
_ASKED = '.asked'                                                   # touched when a user asks for a shape to be made
_NAME = re.compile('[a-z0-9][a-z0-9_-]{0,63}')                      # a name that may become a path
_FOLDER = re.compile(rf'{_NAME.pattern}-[A-Za-z0-9._-]+-v\d+')      # `{number}-{release}-v{converter}`
_MOVED = re.compile(r'0\s+~Moved to\s+(\S+)')


# --- the choice of the file -------------------------------------------------------------------------------------

def _has_file(parts, number):
    return bool(_NAME.fullmatch(number)) and (parts / f'{number}.dat').is_file()


def _numbers_of(db, item_ids):
    """`{item id: the LDraw numbers it may have, the likeliest first}`: its mapped ids (the export one first), then its own Rebrickable number."""
    found = {item_id: [] for item_id in item_ids}
    if not found or not has_catalogue(db):
        return found
    marks = ','.join('?' * len(found))
    own = f"SELECT id AS item, born_key AS number, 1 AS own, 0 AS export FROM catalogue.item WHERE id IN ({marks}) AND born_namespace='parts'"
    mapped = f'SELECT item_id, ldraw_id, 0, is_export FROM catalogue.ldraw_part WHERE item_id IN ({marks})'
    order = ' ORDER BY item, own, export DESC, number'
    try:
        rows = db.execute(f'{own} UNION ALL {mapped}{order}', [*found, *found]).fetchall()
    except sqlite3.OperationalError:
        rows = db.execute(own + order, list(found)).fetchall()      # an older catalogue file has no such table
    for item_id, number, is_own, _ in rows:
        if number:
            found[item_id].append(number.lower() if is_own else number)
    return found


def _numbers(db, item_id):
    return _numbers_of(db, [item_id])[item_id]


def _own_number(parts, numbers):
    """The first of a part's own numbers that has a file, or None."""
    return next((number for number in numbers if _has_file(parts, number)), None)


def _base_of(db, item_id):
    """The base part of a print, or None."""
    if not has_catalogue(db):
        return None
    rows = db.execute('''WITH RECURSIVE up(child, parent) AS (
                           SELECT child_item_id, parent_item_id FROM catalogue.part_relationship WHERE child_item_id=? AND rel_type IN ('P','T')
                           UNION SELECT r.child_item_id, r.parent_item_id FROM catalogue.part_relationship r JOIN up ON r.child_item_id=up.parent
                                 WHERE r.rel_type IN ('P','T'))
                         SELECT up.child, up.parent, i.born_key FROM up LEFT JOIN catalogue.item i ON i.id=up.parent''', (item_id,))
    parents, numbers = defaultdict(list), {}
    for child, parent, number in rows:
        parents[child].append(parent)
        numbers[parent] = number or ''
    return part_search._base(item_id, parents, numbers)


def _choose(db, item_id, library):
    """`(LDraw number, 'own' | 'plain')` of the file to convert, or None; `plain` is the base part of a print."""
    parts = Path(library['dir']) / 'parts'
    number = _own_number(parts, _numbers(db, item_id))
    if number is not None:
        return number, 'own'
    base = _base_of(db, item_id)
    if base is not None:
        number = _own_number(parts, _numbers(db, base))
        if number is not None:
            return number, 'plain'
    return None


# --- the credit -------------------------------------------------------------------------------------------------

def _moved_to(path):
    """The number a `~Moved to` file points to, or None."""
    try:
        with open(path, encoding='utf-8-sig', errors='replace') as handle:
            match = _MOVED.match(handle.readline(HEADER_LINE_LIMIT).strip())
    except OSError:
        return None
    return match[1].lower().removesuffix('.dat') if match else None


def _credit(parts, number):
    """Who made the shape. A moved part names no real author, so the header of the part it points to is read."""
    path = parts / f'{number}.dat'
    for _ in range(MOVED_HOPS):
        target = _moved_to(path)
        if target is None or not _has_file(parts, target):
            break
        path = parts / f'{target}.dat'
    try:
        header = read_header(path)
    except OSError:
        header = {'author': None, 'licence': None}
    author, licence = clean_value(header['author']), clean_value(header['licence'])
    return {'author': author, 'licence': licence,
            'text': f'Shape: {author or "Unknown"} · {licence or "no licence given"} · LDraw.org · converted'}


# --- the store --------------------------------------------------------------------------------------------------

def _folder(root, number, library):
    return root / STORE / f'{number}-{library["release"]}-v{CONVERTER_VERSION}'


def _stored(folder):
    """The stored paths and the size of a complete shape, or None."""
    paths = [folder / name for name in _FILES.values()]
    try:
        if folder.is_symlink() or not all(p.is_file() and not p.is_symlink() for p in paths):
            return None
        size = (folder / _FILES['file']).stat().st_size
    except OSError:
        return None
    return {**{key: f'{STORE}/{folder.name}/{name}' for key, name in _FILES.items()}, 'size': size}


def _read_failure(folder):
    """`(message, tries)` stored in `folder`, or None. `tries` is None for a definite failure (no `tries`, or not a whole number)."""
    try:
        if folder.is_symlink():
            return None
        data = json.loads((folder / _FAILURE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get('message'), str):
        return None
    tries = data.get('tries')
    if 'tries' not in data or not isinstance(tries, int) or isinstance(tries, bool) or tries < 0:
        return data['message'], None
    return data['message'], tries


def _failure(folder):
    """The message of a remembered failure, or None. A counted failure is remembered only after `model_convert.MAX_ATTEMPTS` tries."""
    stored = _read_failure(folder)
    if stored is None:
        return None
    message, tries = stored
    return message if tries is None or tries >= model_convert.MAX_ATTEMPTS else None


def _used(folder):
    """The folder's mtime says when the shape was last asked for; the size limit goes by it."""
    try:
        os.utime(folder)
    except OSError:
        pass


def _remove_leftovers(store):
    """Staging folders of killed runs; only while the lock is ours, so none is in use. Errors are ignored."""
    try:
        with os.scandir(store) as found:
            for entry in found:
                if entry.name.startswith(_STAGING) and entry.is_dir(follow_symlinks=False):
                    shutil.rmtree(entry.path, ignore_errors=True)
    except OSError:
        pass


def _publish(staging, folder):
    """Put the staging folder in place as a whole; what is there already (an old failure) goes first."""
    if folder.is_symlink():
        folder.unlink()
    elif folder.exists():
        shutil.rmtree(folder)
    os.rename(staging, folder)


def _mark_asked(store):
    """Note that a user asked for a shape to be made, so the background keeps away. Errors are ignored."""
    try:
        store.mkdir(parents=True, exist_ok=True)
        (store / _ASKED).touch()
    except OSError:
        pass


def asked_at(root):
    """When a user last asked for a shape to be made (POSIX seconds), or None."""
    try:
        return (Path(root) / STORE / _ASKED).stat().st_mtime
    except OSError:
        return None


def _is_current(name, library):
    return name.endswith(f'-{library["release"]}-v{CONVERTER_VERSION}')


def store_usage(root, library):
    """`(count, bytes)` of the shapes of the current library release and converter version. Never writes or touches mtime."""
    try:
        with os.scandir(Path(root) / STORE) as found:
            entries = list(found)
    except OSError:
        return 0, 0
    count, total = 0, 0
    for entry in entries:
        try:
            if not _is_current(entry.name, library) or not _FOLDER.fullmatch(entry.name) or not entry.is_dir(follow_symlinks=False):
                continue
            with os.scandir(entry.path) as files:
                names = set()
                for f in files:
                    if f.is_file(follow_symlinks=False):
                        names.add(f.name)
                        total += f.stat(follow_symlinks=False).st_size
            if all(name in names for name in _FILES.values()):
                count += 1
        except OSError:
            pass
    return count, total


def _prune(store, keep, *, library=None):
    """Remove whole shape folders until the store is within `STORE_LIMIT`: folders of another library release or converter version first,
    then the least recently used (so unused prepared shapes go before any a user opened). Never `keep`, never anything that is not a shape
    folder of the store. Errors are ignored."""
    try:
        with os.scandir(store) as found:
            entries = list(found)
    except OSError:
        return
    folders = []
    for entry in entries:
        try:
            if not _FOLDER.fullmatch(entry.name) or not entry.is_dir(follow_symlinks=False):
                continue
            with os.scandir(entry.path) as files:
                size = sum(f.stat(follow_symlinks=False).st_size for f in files if f.is_file(follow_symlinks=False))
            current = library is None or _is_current(entry.name, library)
            folders.append((current, entry.stat(follow_symlinks=False).st_mtime_ns, entry.name, size, entry.path))
        except OSError:
            pass
    total = sum(size for _, _, _, size, _ in folders)
    for _, _, name, size, path in sorted(folders):
        if total <= STORE_LIMIT:
            break
        if name != keep.name:
            shutil.rmtree(path, ignore_errors=True)
            total -= size


def _convert_into(staging, number, library, lock=None, timeout=None):
    """Convert the part into the staging folder; return None, or `(message, definite)` for a failure."""
    source = staging / 'input.ldr'
    source.write_text(f'0 {number}\n1 16 0 0 0 1 0 0 0 1 0 0 0 1 {number}.dat\n', encoding='utf-8')
    try:
        stats, staged = model_convert.run_child(
            source, Path(library['dir']).resolve(), staging, 'shape', library['release'], what=f'part {number}', lock=lock, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        logger.warning('The 3D shape of part %s could not be made: %s', number, model_convert.TIMEOUT_MESSAGE)
        return model_convert.TIMEOUT_MESSAGE, False
    except model_convert.ConverterStopped:
        logger.warning('The 3D shape of part %s could not be made: %s', number, model_convert.STOPPED_MESSAGE)
        return model_convert.STOPPED_MESSAGE, False
    except model_convert.ConverterTroubled as error:
        logger.warning('The 3D shape of part %s could not be made: %s', number, error)
        return SAVE_FAILED_MESSAGE, False
    except ValueError as error:
        message = str(error).partition('\n')[0] or model_convert.FAILED_MESSAGE
        logger.warning('The 3D shape of part %s could not be made: %s', number, message)
        return message, True
    if not stats['triangles']:
        logger.warning('The 3D shape of part %s could not be made: %s', number, NO_SURFACE_MESSAGE)
        return NO_SURFACE_MESSAGE, True
    for path in staging.iterdir():                      # the input and anything else the child left stays out of the store
        if path not in staged:
            path.unlink()
    return None


def _make(folder, number, library, lock=None, *, unused=False):
    """Convert the part into `folder`, or record there why it failed (definite at once, passing errors counted). Returns the failure message,
    or None when the shape is ready. The caller holds the conversion lock. `unused`: made in the background, so it gets less time, a time limit
    is not recorded (a user's own request gets the full time), and the shape is the first to leave the store."""
    store = folder.parent
    store.mkdir(parents=True, exist_ok=True)
    _remove_leftovers(store)
    staging = Path(tempfile.mkdtemp(prefix=_STAGING, dir=store))
    try:
        failure = _convert_into(staging, number, library, lock=lock, timeout=PREPARE_TIMEOUT if unused else None)
        if unused and failure is not None and failure[0] == model_convert.TIMEOUT_MESSAGE:
            return failure[0]
        if failure is not None:
            message, definite = failure
            if definite:
                record = {'message': message}
            else:
                previous = _read_failure(folder)
                if previous and previous[1] is None:     # the part itself is at fault: a passing error on a retry does not undo that
                    return message
                tries = (previous[1] if previous and previous[1] is not None else 0) + 1
                record = {'message': message, 'tries': tries}
            shutil.rmtree(staging)
            staging = Path(tempfile.mkdtemp(prefix=_STAGING, dir=store))
            (staging / _FAILURE).write_text(json.dumps(record), encoding='utf-8')
        elif unused:
            os.utime(staging, (0, 0))                   # before it is published, so a stop in between cannot make it look used
        _publish(staging, folder)
    finally:
        shutil.rmtree(staging, ignore_errors=True)      # gone already when it was published
    _prune(store, folder, library=library)
    return None if failure is None else failure[0]


# --- what a page calls ------------------------------------------------------------------------------------------

def _answer(name, **known):
    """The one shape of an answer: every key, always."""
    return {'state': name, 'shape': 'none', 'number': None, 'credit': None, 'file': None, 'gz': None, 'info': None, 'size': None,
            'message': None, **known}


def state(db, item_id, *, library=None):
    """Where the shape of a part stands, at once: nothing is converted. `library` is for the measuring script only."""
    library = library or model_convert.library(db)
    if library is None:
        return _answer('unavailable' if read_only() else 'no_library')
    choice = _choose(db, item_id, library)
    if choice is None:
        return _answer('none')
    number, shape = choice
    known = dict(shape=shape, number=number, credit=_credit(Path(library['dir']) / 'parts', number))
    root = Path(media_root(db))
    folder = _folder(root, number, library)
    stored = _stored(folder)
    if stored:
        if not read_only():
            _used(folder)
        return _answer('ready', **known, **stored)
    if read_only():
        return _answer('unavailable', **known)
    message = _failure(folder)
    if message is not None:
        return _answer('failed', **known, message=message)
    return _answer('not_made', **known)


def ready_folders(db, item_ids, *, library=None):
    """`{item id: folder name}` of the parts whose own shape (not that of a print's base part) is made. It writes nothing and takes no lock."""
    library = library or model_convert.library(db)
    if library is None:
        return {}
    root = Path(media_root(db))
    try:
        with os.scandir(root / STORE) as entries:
            names = {entry.name for entry in entries}
    except OSError:
        return {}
    if not names:
        return {}
    parts, ready = Path(library['dir']) / 'parts', {}
    for item_id, numbers in _numbers_of(db, item_ids).items():
        if not any(_folder(root, number, library).name in names for number in numbers):
            continue
        number = _own_number(parts, numbers)
        if number is None:
            continue
        folder = _folder(root, number, library)
        if folder.name in names and _stored(folder):
            ready[item_id] = folder.name
    return ready


def _to_make(found, retry):
    return found['state'] == 'not_made' or retry and found['state'] == 'failed'


def convert(db, item_id, *, retry=False, library=None):
    """Make the shape of a part and wait for it, at most `model_convert.TIMEOUT` seconds; `busy` at once while another conversion runs.
    A definite failure is remembered for this library and converter version; a signal, a time limit or a passing converter error is remembered
    only after `model_convert.MAX_ATTEMPTS` tries. `retry` tries again even then, and keeps counting."""
    library = library or model_convert.library(db)
    found = state(db, item_id, library=library)
    if not _to_make(found, retry):
        return found
    root = Path(media_root(db))
    _mark_asked(root / STORE)                           # not reached in read-only: state() answers unavailable
    try:
        with model_convert.conversion_lock(root) as lock:
            if lock is None:
                return {**found, 'state': 'busy', 'message': None}
            found = state(db, item_id, library=library)     # another request may just have made or failed it
            if not _to_make(found, retry):
                return found
            message = _make(_folder(root, found['number'], library), found['number'], library, lock=lock)
    except OSError:
        logger.warning('The 3D shape of part %s could not be saved', found['number'], exc_info=True)
        return {**found, 'state': 'failed', 'message': SAVE_FAILED_MESSAGE}
    if message is not None:
        return {**found, 'state': 'failed', 'message': message}
    return state(db, item_id, library=library)


def prepare(db, item_id, library):
    """Make the shape of a part in the background, only from its own file and without marking it used. Answers one of
    `made`, `already`, `failed`, `busy`, `not_own`, `save_failed`."""
    choice = _choose(db, item_id, library)
    if choice is None or choice[1] != 'own':
        return 'not_own'
    number = choice[0]
    root = Path(media_root(db))
    folder = _folder(root, number, library)
    if _stored(folder) or _failure(folder) is not None:
        return 'already'
    try:
        with model_convert.conversion_lock(root) as lock:
            if lock is None:
                return 'busy'
            if _stored(folder) or _failure(folder) is not None:
                return 'already'
            message = _make(folder, number, library, lock=lock, unused=True)
    except OSError:
        logger.warning('The 3D shape of part %s could not be saved', number, exc_info=True)
        return 'save_failed'
    if message == SAVE_FAILED_MESSAGE:
        return 'save_failed'
    return 'made' if message is None else 'failed'
