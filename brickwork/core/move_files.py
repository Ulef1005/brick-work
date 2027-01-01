"""#2045: after a move file was taken in, look once for files that did not come along.

The database names pictures and 3D models, but the move file holds no media. Missing pictures and downloaded models are queued to be
fetched again; the user's own photos, instruction PDFs and own models cannot be fetched and are only listed in the log. The progress is kept
in `main.meta` under `move_files`, marked with the `taken_in` value it belongs to, so a killed look goes on and a later take-in looks again.
"""
import json
import logging
import os
from pathlib import Path
import sqlite3
import time

from ..store4.connect import has_catalogue
from . import custom_items, items, media, model_fetch, models3d, omr_source, pictures, pipeline
from .read_only import read_only
from .transaction import transaction

logger = logging.getLogger(__name__)

BATCH = 200                     # rows per batch; a batch is cut at whole items
YIELD_EVERY = 20                # files looked at between two yields of the gevent worker
NAMES = 20                      # file names given in the log
BUSY_WAITS = (1, 5, 15)         # seconds; the waits in a row for a locked database before the look gives up
_GAVE_UP = set()                # database paths this process has stopped looking at until the next start


class _Unavailable(Exception):
    """A media folder cannot be read, so a file that seems to be missing may well be there."""


# ---------- is there a look to do ----------

def _key(db):
    return str(Path(db.execute('PRAGMA database_list').fetchone()[2]).resolve())


def forget(path):
    """A start tries again what this process had given up."""
    _GAVE_UP.discard(str(Path(path).resolve()))


def _read(db):
    """The stored `(taken_in, move_files)` values, in one read: every start of every install pays this."""
    found = dict(db.execute("SELECT key, value FROM main.meta WHERE key IN ('taken_in', 'move_files')").fetchall())
    return found.get('taken_in'), found.get('move_files')


def _state(mark, raw):
    """The stored progress when it belongs to this take-in; progress of an older one (it may have come along in the file) counts for nothing."""
    try:
        state = json.loads(raw) if raw else None
    except ValueError:
        return None
    return state if isinstance(state, dict) and state.get('mark') == mark else None


def unfinished(db):
    """Is there a take-in whose missing files were not all looked at."""
    if read_only():
        return False
    try:
        mark, raw = _read(db)
    except sqlite3.Error:                           # a collection without its tables yet: nothing was taken in
        return False
    if mark is None:
        return False
    state = _state(mark, raw)
    return state is None or state.get('stage') != 'done'


def due(db):
    """Should the drainer look now. Without the catalogue the pictures have no source, so the look waits for it. Other file work waits
    only while this is true."""
    return unfinished(db) and has_catalogue(db) and _key(db) not in _GAVE_UP


# ---------- the files ----------

def _listable(folder):
    with os.scandir(folder) as found:
        next(found, None)


def _check_storage(db):
    """A media disk that is not connected must not look like "everything is missing"."""
    root = media.media_root(db)
    data = root / 'data'
    optional = (data / 'images', data / 'models', data / 'instructions')
    for folder in (root, data, *optional):
        try:
            _listable(folder)
        except FileNotFoundError as error:
            if folder not in optional or folder.is_symlink():      # absent is fine, a link that leads nowhere is not
                raise _Unavailable(folder, error) from None
        except OSError as error:
            raise _Unavailable(folder, error) from None


def _stat(db, paths, folder='data/'):
    """`(missing, unreadable, refused)` of the stored paths; a refused one is not looked at. Call it outside a transaction: a slow disk
    must not hold the write lock."""
    root = media.media_root(db)
    missing, unreadable, refused = set(), set(), set()
    for number, path in enumerate(dict.fromkeys(paths), 1):
        full = media.stored_path(root, path, folder)
        if full is None:
            refused.add(path)
            continue
        try:
            if media.is_missing(full):
                missing.add(path)
        except OSError:
            unreadable.add(path)
        if number % YIELD_EVERY == 0:
            pipeline.yield_worker(db)
    return missing, unreadable, refused


def _count_unread(state, paths):
    state['unread'] += len(paths)
    state['unread_names'] = (state['unread_names'] + sorted(paths))[:NAMES]


# ---------- batches and progress ----------

def _take(db, table, columns, where, after):
    """About `BATCH` rows of the items after `after`, in item order; an item is never split over two batches."""
    rows = db.execute(f'SELECT {columns} FROM {table} WHERE item_id>? AND {where} ORDER BY item_id LIMIT ?', (after, BATCH)).fetchall()
    if len(rows) == BATCH:
        last = rows[-1]['item_id']
        rows = [row for row in rows if row['item_id'] != last]
        rows += db.execute(f'SELECT {columns} FROM {table} WHERE item_id=? AND {where}', (last,)).fetchall()
    return rows


def _store(db, state):
    db.execute("INSERT OR REPLACE INTO main.meta(key, value) VALUES('move_files', ?)", (json.dumps(state),))


def _save(db, mark, raw, state, work=None):
    """Write the jobs of a batch (`work`) and the new progress together, so a kill neither skips nor queues twice. False, and nothing
    written, when another process has moved on since `raw` was read."""
    _check_storage(db)
    with transaction(db):
        if _read(db) != (mark, raw):
            return False
        if work is not None:
            work()
        _store(db, state)
    return True


def _next_stage(db, mark, raw, state, stage):
    state.update(stage=stage, after=0)
    _save(db, mark, raw, state)


# ---------- pictures ----------

def _covered(db, item_id):
    """The colours that live pictures jobs already name as missing. An ordinary job does not count: it takes the row as served."""
    rows = db.execute(f"""SELECT j.payload FROM main.job j JOIN main.job_step s ON s.job_id=j.id AND s.name='pictures'
        WHERE j.kind=? AND j.item_id=? AND j.state IN {pipeline.LIVE_STATES} AND s.state IN {pipeline.LIVE_STATES}""",
                      (pipeline.KIND, item_id)).fetchall()
    return {colour for row in rows for colour in json.loads(row['payload'] or '{}').get('missing') or ()}


def _images_folder(db):
    """The identity of the picture folder for the jobs to compare. A move may bring the database only, so an absent folder is made first."""
    root = media.media_root(db)
    try:
        (root / 'data' / 'images').mkdir(exist_ok=True)
    except OSError:
        return None
    return media.images_identity(root)


def _queue_pictures(db, wanted, state, images):
    """One `pictures` job per item of `wanted` (item id -> its colours with a missing file), in the caller's transaction."""
    fetchable = set(custom_items.without(db, list(wanted)))
    pipe = pipeline.Pipeline(db)
    for item_id, colours in wanted.items():
        row = db.execute('SELECT merged_into FROM main.item WHERE id=?', (item_id,)).fetchone()
        if item_id not in fetchable or row is None or row['merged_into'] is not None or not items.identified(db, item_id):
            state['no_fetch'] += 1
            continue
        colours = colours - _covered(db, item_id)
        if not colours:
            continue
        job = pipe.queue_steps(item_id, ['pictures'], via='app', refresh=True, batch=state['batch'])
        payload = json.loads(db.execute('SELECT payload FROM main.job WHERE id=?', (job,)).fetchone()[0])
        payload.update(missing=sorted(colours), images=images)
        db.execute('UPDATE main.job SET payload=? WHERE id=?', (json.dumps(payload), job))
        state['pictures'] += 1


def _shown_rows(db, rows):
    """The rows of a batch the screens show: only their files matter."""
    by_item = {}
    for row in rows:
        by_item.setdefault(row['item_id'], []).append(row)
    kinds = dict(db.execute('SELECT id, kind FROM main.item WHERE id IN (SELECT value FROM json_each(?))',
                            (json.dumps(list(by_item)),)).fetchall())
    orders, found = {}, []
    for item_id, own in by_item.items():
        kind = kinds.get(item_id)
        if kind not in orders:
            orders[kind] = pictures.order(db, kind)
        found += pictures.shown(orders[kind], own).values()
    return found


def _pictures(db, mark, raw, state):
    rows = _take(db, 'main.picture', 'id, item_id, color_id, local_path, source, fetched_at', '1', state['after'])
    if not rows:
        return _next_stage(db, mark, raw, state, 'models')
    visible = _shown_rows(db, rows)
    images = _images_folder(db)                 # before the files: a disk swapped during the look must not match
    if state.setdefault('images', images) != images:        # another folder than at the first batch, maybe before a restart
        images = None                           # the pictures are fetched, but no row is given up for them
    missing, unreadable, refused = _stat(db, [row['local_path'] for row in visible])
    wanted = {}
    for row in visible:
        if row['local_path'] in missing:
            wanted.setdefault(row['item_id'], set()).add(row['color_id'] or 0)
    state['no_fetch'] += sum(row['local_path'] in refused for row in visible)
    _count_unread(state, unreadable)
    state['after'] = rows[-1]['item_id']
    _save(db, mark, raw, state, lambda: _queue_pictures(db, wanted, state, images))


# ---------- downloaded 3D models ----------

def _downloadable(db, item_ids):
    """The items `model_fetch.queue` takes: it refuses a merged item and one that is no set."""
    sets = []
    for item_id in custom_items.without(db, item_ids):
        row = db.execute('SELECT kind, merged_into FROM main.item WHERE id=?', (item_id,)).fetchone()
        if row is not None and row['kind'] == 'set' and row['merged_into'] is None:
            sets.append(item_id)
    return sets


def _unchanged(db, row):
    """The row is still as it was when its files were looked at."""
    now = models3d.stored_row(db, row['id'])
    return now is not None and all(now[name] == row[name] for name in ('state', 'source_path', 'glb_path'))


def _models(db, mark, raw, state):
    where = "origin='omr' AND removed_at IS NULL AND omr_url IS NOT NULL AND source_path IS NOT NULL"
    rows = _take(db, 'main.set_model', 'id, item_id, state, source_path, glb_path', where, state['after'])
    if not rows:
        return _next_stage(db, mark, raw, state, 'own')
    root, folder = media.media_root(db), 'data/models/'
    missing, unreadable, refused = _stat(db, [row['source_path'] for row in rows], folder)
    state['no_fetch'] += sum(row['source_path'] in refused for row in rows)
    gone = [row for row in rows if row['source_path'] in missing]
    glb_missing, glb_unreadable, _ = _stat(db, [row['glb_path'] for row in gone if row['state'] == 'ready' and row['glb_path']], folder)
    wanted = {}                                     # item id -> the rows to set back to `found`
    for row in gone:
        if row['glb_path'] and media.stored_path(root, row['glb_path'], folder) is None:
            state['no_fetch'] += 1
            continue
        if row['state'] == 'ready' and row['glb_path'] in glb_unreadable:
            continue
        reset = wanted.setdefault(row['item_id'], [])
        if row['state'] in ('pending', 'failed') or (row['state'] == 'ready' and (not row['glb_path'] or row['glb_path'] in glb_missing)):
            reset.append(row)
    _count_unread(state, unreadable | glb_unreadable)
    state['after'] = rows[-1]['item_id']

    def work():
        sets = _downloadable(db, list(wanted))
        state['no_fetch'] += sum(bool(reset) and item_id not in sets for item_id, reset in wanted.items())
        for item_id in sets:
            for row in wanted[item_id]:
                if _unchanged(db, row):
                    models3d.set_found(db, row['id'])
        if omr_source.adapter() is None:
            state['no_source'] += len(sets)
        elif sets:
            state['models'] += len(model_fetch.queue(db, sets, download=True, batch=state['batch'], via='app'))

    _save(db, mark, raw, state, work)


# ---------- the user's own files ----------

OWN = (                                             # (kind, table, path column, condition)
    ('own photos', 'main.photo', 'local_path', 'archived_at IS NULL'),
    ('instruction PDFs', 'main.instruction_file', 'path',           # a file in the user's own folder is not ours to miss
     'archived_at IS NULL AND id NOT IN (SELECT file_id FROM main.instruction_folder_file WHERE file_id IS NOT NULL)'),
    ('own models', 'main.set_model', 'source_path', "origin='own' AND removed_at IS NULL AND source_path IS NOT NULL"),
)


def _named(db, item_id, path):
    row = db.execute('SELECT born_key FROM main.item WHERE id=?', (item_id,)).fetchone()
    return f'{path!r} (item {row[0] if row is not None and row[0] else item_id!r})'


def _own(db, mark, raw, state):
    """List the user's own files that are missing. Their rows stay: the files can be copied to the same place later."""
    counts, names = {}, []
    for kind, table, column, where in OWN:
        counts[kind], after = 0, 0
        while True:
            rows = db.execute(f'SELECT rowid AS seq, item_id, {column} AS path FROM {table} WHERE rowid>? AND {where} ORDER BY rowid LIMIT ?',
                              (after, BATCH)).fetchall()
            if not rows:
                break
            after = rows[-1]['seq']
            missing, unreadable, refused = _stat(db, [row['path'] for row in rows])
            _count_unread(state, unreadable)
            state['no_fetch'] += sum(row['path'] in refused for row in rows)
            for row in rows:
                if row['path'] in missing:
                    counts[kind] += 1
                    if len(names) < NAMES:
                        names.append(_named(db, row['item_id'], row['path']))
    state.update(stage='done', after=0)
    if not _save(db, mark, raw, state):
        return
    total = sum(counts.values())
    if total:
        logger.warning('%d of your own files are missing after the move (%s). Copy them to the same place in the media folder. The first: %s',
                       total, ', '.join(f'{kind}: {count}' for kind, count in counts.items()), '; '.join(names))
    logger.info('Looked for missing files after the move: %d picture jobs queued, %d 3D model jobs queued, %d items cannot be fetched, '
                '%d sets wait because no 3D model source is set up, %d files could not be read %s',
                state['pictures'], state['models'], state['no_fetch'], state['no_source'], state['unread'],
                '; '.join(map(repr, state['unread_names'])))


STAGES = {'pictures': _pictures, 'models': _models, 'own': _own}


# ---------- the look ----------

def _fresh(mark):
    return dict(mark=mark, stage='pictures', after=0, batch=pipeline.new_batch('move-files'),
                pictures=0, models=0, no_fetch=0, no_source=0, unread=0, unread_names=[])


def look(db):
    """Do the whole look, in batches, from the stored progress on. True when it is finished, False when this process gave up: it must
    never stop the drainer, and the next start tries again."""
    if not unfinished(db):
        return True
    waited = 0
    try:
        while True:
            try:
                _check_storage(db)
                mark, raw = _read(db)
                if mark is None:
                    return True
                state = _state(mark, raw) or _fresh(mark)
                if state['stage'] == 'done':
                    return True
                STAGES[state['stage']](db, mark, raw, state)
                waited = 0
            except sqlite3.OperationalError as error:           # another writer held the lock: go on from the stored progress
                code = getattr(error, 'sqlite_errorcode', 0) & 0xff
                if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or waited == len(BUSY_WAITS):
                    raise
                if db.in_transaction:
                    db.rollback()
                time.sleep(BUSY_WAITS[waited])
                waited += 1
    except _Unavailable as unavailable:
        folder, error = unavailable.args
        logger.warning('Did not look for missing files after the move: the folder %r cannot be read (%s). The next start tries again.',
                       str(folder), error)
    except Exception:                               # noqa: BLE001 (the drainer goes on with its jobs)
        if db.in_transaction:
            db.rollback()
        logger.warning('Could not look for missing files after the move; the next start tries again', exc_info=True)
    _GAVE_UP.add(_key(db))
    return False
