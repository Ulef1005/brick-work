"""The `omr` step of the pipeline's `item` job (#1099 slice 5): look a set up on the LDraw OMR and download its model files.

`queue` adds the step for sets inside the caller's write transaction; `run` is the step, called by `Pipeline._step`, and returns the step's
outcome `(state, message, code, retry_at)`. No write transaction is held across a request or a wait: each answer is fetched first and
written after, in its own short transaction. A model file goes to `data/models/<row id>.mpd` under the media root (as the instruction
PDFs go to `data/instructions/`), written as `<id>.mpd.part` and moved into place; no partial file stays after a failure.
"""
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import json
import logging
import os
from pathlib import Path
import sqlite3
import time
from contextlib import suppress
from urllib.parse import urlsplit

from ..ldraw3d import CONVERTER_VERSION
from ..store4 import omr
from ..store4.connect import now
from . import custom_items, errors, items, model_convert, models3d, omr_list, omr_source, pipeline
from .instruction_sources import RetryAfter
from .pipeline import KIND, LIVE_STATES, Pipeline
from .transaction import transaction

logger = logging.getLogger(__name__)

STEP = 'omr'
DELAY = 2.0                                     # seconds between two requests to the same host
FILE_LIMIT = 20 * 1024 * 1024                   # one model file
MAX_PAUSE = timedelta(hours=1)                  # a Retry-After is capped
NETWORK_PAUSE = timedelta(minutes=10)           # the wait after a network error
MAX_ATTEMPTS = 3                                # a network error waits while the job has had fewer attempts, then fails
MAX_WAITS = 20                                  # Retry-After waits before the job fails
MODELS_DIR = 'data/models'                      # under the media root; `set_model.source_path` is `data/models/<id>.mpd`
NO_SOURCE = 'skipped: no 3D model source is set up'
NO_NUMBER = 'skipped: no set number'
NETWORK_ERRORS = (OSError, HTTPException, omr.OmrHttpStatus)
ERROR_LIMIT = 200
ASKED_TO_WAIT = 'The OMR asked to wait'         # a Retry-After wait; `Pipeline._step` gives its try back
NOT_SAVED = 'The 3D model could not be saved'
LIST_FAILED = 'The list of 3D models could not be read'
LIST_WAIT = f'{LIST_FAILED} · trying again later'
_SAVE_ERROR_CODES = (5, 6, 10, 13)              # SQLite's BUSY, LOCKED, IOERR and FULL: the database may take the write later


class LocalWriteError(Exception):
    """The model file could not be written here; not an `OSError`, which means the network."""


class ListUnreadable(Exception):
    """The OMR answered, but not with a list that can be used, and there is no earlier one."""


sleep = time.sleep                              # module functions a test replaces
monotonic = time.monotonic
_LAST_REQUEST = {}                              # host -> monotonic() of its last request; holds across drain passes


def queue(db, item_ids, *, download, batch=None, via, actor=None):
    """Queue one `item` job with the single step `omr` per set, inside the caller's open write transaction; returns the new job ids.

    Dedup first: a set that has a live `omr` job gets no second one, and that job is upgraded to `download` when `download` is true.
    Nothing is queued while no OMR adapter is set up, and a custom set is passed over."""
    if omr_source.adapter() is None:
        return []
    if not db.in_transaction:
        raise ValueError("queue needs the caller's open write transaction")
    pipeline, jobs = Pipeline(db), []
    for item_id in custom_items.without(db, dict.fromkeys(item_ids)):
        row = db.execute('SELECT kind, merged_into FROM main.item WHERE id=?', (item_id,)).fetchone()
        if row is None or row['kind'] != 'set' or row['merged_into'] is not None:
            raise ValueError('Choose an existing set')
        matched = False
        for live in _live_jobs(db, item_id):
            payload = _payload(live['payload'])
            if download and not payload.get('download'):
                if payload.get('download_closed'):
                    continue
                payload['download'] = True
                db.execute('UPDATE main.job SET payload=?, updated_at=? WHERE id=?', (json.dumps(payload), now(), live['id']))
            matched = True
            break
        if matched:
            continue
        job = pipeline.queue_steps(item_id, [STEP], via=via, actor=actor, batch=batch)
        payload = {'steps': [STEP], 'download': bool(download), **({'batch': batch} if batch else {})}
        db.execute('UPDATE main.job SET payload=? WHERE id=?', (json.dumps(payload), job))
        jobs.append(job)
    return jobs


def _live_jobs(db, item_id):
    """The live `omr` jobs of one set, oldest first."""
    return db.execute(f"""SELECT j.id, j.payload FROM main.job j WHERE j.kind=? AND j.item_id=? AND j.state IN {LIVE_STATES}
        AND EXISTS (SELECT 1 FROM main.job_step s WHERE s.job_id=j.id AND s.name=?) ORDER BY j.id""",
                      (KIND, item_id, STEP)).fetchall()


def latest_lookup(db, item_id):
    """The set's latest `omr` job as `dict(job, state, error, code, ended_at)`, or None when there never was one. A pure read.

    A live job wins over every other one; the others are ordered as `pipeline.cancelled_last` orders them."""
    row = db.execute(f"""SELECT j.id, j.state IN {LIVE_STATES} AS live, s.state, s.error, s.error_code, s.updated_at
        FROM main.job j JOIN main.job_step s ON s.job_id=j.id AND s.name=? WHERE j.kind=? AND j.item_id=?
        ORDER BY live DESC, s.updated_at DESC, s.state='failed' AND s.error IS ? ASC, j.id DESC LIMIT 1""",
                     (STEP, KIND, item_id, pipeline.CANCELLED)).fetchone()
    if row is None:
        return None
    job, live, step, error, code, updated_at = row
    if live:
        state = 'live'
    elif step == 'failed':
        state = 'cancelled' if error == pipeline.CANCELLED else 'failed'
    else:
        state = {NO_NUMBER: 'no_number', NO_SOURCE: 'no_source'}.get(error, 'done')
    return dict(job=job, state=state, error=error, code=code, ended_at=None if live else updated_at)


_UNFINISHED = {'failed': 'lookup_failed', 'cancelled': 'lookup_cancelled', 'no_number': 'no_number'}


def model_state(db, item_id):
    """`(state, may_ask)`: the one word for what is known of a set's repository model, and whether a tap would queue a lookup.

    A pure read. The source, the custom set and read-only are for the callers to check."""
    latest = latest_lookup(db, item_id)
    if latest is not None and latest['state'] == 'live':
        return 'looking', False
    rows = models3d.for_item(db, item_id)
    states = {row['state'] for row in rows}
    for state in ('ready', 'pending', 'failed'):
        if state in states:
            return state, False
    if 'found' in states:
        return 'found', True
    none = next((row for row in rows if row['state'] == 'none'), None)
    may_ask = none is None or not models3d.answer_is_recent(none)
    word = _UNFINISHED.get(latest['state']) if latest is not None else None
    if word is not None and (none is None or none['fetched_at'] is None or latest['ended_at'] > none['fetched_at']):
        return word, may_ask
    if none is not None:
        return 'none', may_ask
    return 'not_asked', True


def held(db, item_id):
    """Whether the set is owned or wished (`models3d.is_held`)."""
    return models3d.is_held(db, item_id)


def _check_set(db, item_id):
    """Refuse an id that is no set a lookup can be asked for; the collection is read first, then the catalogue."""
    for store in items.stores(db):
        merged = 'merged_into' if store == 'main' else 'NULL'
        row = db.execute(f'SELECT kind, {merged} AS merged_into FROM {store}.item WHERE id=?', (item_id,)).fetchone()
        if row is not None:
            break
    else:
        raise errors.NotFound(f'No item {item_id}')
    if row['kind'] != 'set' or row['merged_into'] is not None:
        raise errors.ValidationFailed('Choose an existing set')
    if custom_items.is_custom(db, item_id):
        raise errors.Conflict(custom_items.REFUSED['fetch'])


def start_lookup(db, item_id, *, via, actor=None):
    """Start the lookup for one set, inside the caller's open write transaction; returns one word.

    `queued` when a new job was made, else what keeps it from being made: `no_source` or the state of `model_state`."""
    if not db.in_transaction:
        raise ValueError("start_lookup needs the caller's open write transaction")
    _check_set(db, item_id)
    if omr_source.adapter() is None:
        return 'no_source'
    state, may_ask = model_state(db, item_id)
    if state == 'looking':                      # `queue` upgrades a live lookup without download
        return 'queued' if queue(db, [item_id], download=True, via=via, actor=actor) else 'looking'
    if not may_ask:
        return state
    items.ensure(db, item_id)
    queue(db, [item_id], download=True, via=via, actor=actor)
    return 'queued'


def _check_ids(db, download):
    """The sets `check_sets` asks `queue` for: the unchecked ones and, with `download`, those with a `found` model; wished sets included."""
    ids = models3d.unchecked_sets(db, wished=True)
    if download:
        found = {row[0] for row in db.execute("SELECT DISTINCT item_id FROM set_model WHERE state='found' AND origin='omr'")}
        found.intersection_update(models3d.collection_sets(db, wished=True))
        ids = sorted(set(ids) | found)
    return ids


def idle_reason(db):
    """Why a check with downloads queued nothing: `no_sets` (no owned or wished set), `live` (a set it would queue still has a live
    `omr` job) or `checked`."""
    if not models3d.collection_sets(db, wished=True):
        return 'no_sets'
    if any(_live_jobs(db, item_id) for item_id in _check_ids(db, True)):
        return 'live'
    return 'checked'


def check_sets(db, *, via, actor=None, download=False, with_reason=False):
    """One batch of lookups and downloads: `omr` jobs for every collection set without a model row or with only a `none` row.

    Wished sets (`models3d.collection_sets` with `wished`) are included, here and below. With `download`, the collection sets that have a `found` model are queued too, and every job downloads the files it finds.
    Returns `(batch, jobs)`. An empty list of jobs means nothing was queued (no collection set to check, a live job already covers it,
    all are checked, or no 3D model source is set up). With `with_reason`, returns `(batch, jobs, reason)`: `reason` is None when jobs were
    queued, else `idle_reason`, read in the same transaction that queued nothing."""
    with transaction(db):
        batch = pipeline.new_batch('models-check')
        jobs = queue(db, _check_ids(db, download), download=download, batch=batch, via=via, actor=actor)
        reason = idle_reason(db) if with_reason and not jobs else None
    return (batch, jobs, reason) if with_reason else (batch, jobs)


def download_found(db, batch, *, via, actor=None):
    """Queue one batch of `omr` downloads for every collection set of `batch` that has a `found` model; with `batch` None, for every collection set. Wished sets are included."""
    from .pipeline import BATCH_SQL, KIND

    with transaction(db):
        new = pipeline.new_batch('models-download')
        found = {row[0] for row in db.execute("SELECT DISTINCT item_id FROM set_model WHERE state='found' AND origin='omr'")}
        found.intersection_update(models3d.collection_sets(db, wished=True))             # a set merged, or neither owned nor wished any more, is left out
        if batch is not None:
            found.intersection_update(row[0] for row in db.execute(
                f"SELECT DISTINCT item_id FROM main.job WHERE kind=? AND {BATCH_SQL}=?", (KIND, batch)))
        ids = sorted(found)
        if not ids:
            return new, []
        jobs = queue(db, ids, download=True, batch=new, via=via, actor=actor)
    return new, jobs


def queue_missing(db, *, via, actor=None):
    """Queue one batch of `omr` downloads for every collection set or wished set with no model row or a `found` row."""
    with transaction(db):
        batch = pipeline.new_batch('models-setup')
        sets = models3d.collection_sets(db, wished=True)
        with_row = {row[0] for row in db.execute("SELECT DISTINCT item_id FROM set_model WHERE origin='omr'")}
        found = {row[0] for row in db.execute("SELECT DISTINCT item_id FROM set_model WHERE state='found' AND origin='omr'")}
        ids = sorted(s for s in sets if s not in with_row or s in found)
        jobs = queue(db, ids, download=True, batch=batch, via=via, actor=actor) if ids else []
    return batch, jobs


def run(db, job):
    """The `omr` step of `job` (the claimed job's snapshot): `(state, message, code, retry_at)` for `Pipeline._step` to record.

    The set number is the item's `born_key`; `omr_list.models_for` answers and `models3d.put_lookup` records it. With `download` in the payload,
    every `found` model's file is fetched and the row set `pending` (a `pending` or `ready` row whose file is here is not fetched again,
    a `failed` row is left alone). A 404 on a `found` model file moves that row to `failed` (no source file), and the step still ends done,
    saying how many files were not available."""
    source = omr_source.adapter()
    if source is None:
        _close_download(db, job, requeue=True)
        return 'done', NO_SOURCE, None, None
    item = db.execute('SELECT born_key FROM main.item WHERE id=?', (job['item_id'],)).fetchone()
    number = item['born_key'] if item is not None else None
    if not number:
        _close_download(db, job, requeue=True)
        return 'done', NO_NUMBER, None, None
    try:
        return _run(db, job, source, number)
    except RetryAfter as wait:
        if _count_wait(db, job) <= MAX_WAITS:
            return 'waiting_for_budget', ASKED_TO_WAIT, 'budget', _pause_until(getattr(wait, 'value', None))
        result = 'failed', 'The OMR did not answer', 'source_error', None
    except ListUnreadable:                               # a list that is broken now may be whole later
        if (job['attempts'] or 0) < MAX_ATTEMPTS:
            return 'waiting_for_budget', LIST_WAIT, 'budget', _stamp(datetime.now(timezone.utc) + NETWORK_PAUSE)
        result = 'failed', LIST_FAILED, 'invalid_reply', None
    except NETWORK_ERRORS:
        if (job['attempts'] or 0) < MAX_ATTEMPTS:
            retry_at = _stamp(datetime.now(timezone.utc) + NETWORK_PAUSE)
            return 'waiting_for_budget', 'The OMR did not answer · trying again later', 'budget', retry_at
        result = 'failed', 'The OMR did not answer', 'source_error', None
    except ValueError as error:
        result = 'failed', _clip(str(error) or 'The model file could not be stored'), 'source_error', None
    except Exception as error:
        if not _is_save_error(error):
            logger.warning('The model lookup failed for item %s', job['item_id'], exc_info=True)
            result = 'failed', 'The model lookup failed', 'source_error', None
        else:
            logger.warning('The model could not be saved for item %s', job['item_id'], exc_info=True)
            if (job['attempts'] or 0) < MAX_ATTEMPTS:
                if db.in_transaction:
                    with suppress(sqlite3.Error):
                        db.rollback()
                retry_at = _stamp(datetime.now(timezone.utc) + NETWORK_PAUSE)
                return 'waiting_for_budget', model_convert.SAVE_WAIT_MESSAGE, 'budget', retry_at
            result = 'failed', NOT_SAVED, 'source_error', None
    _close_download(db, job, requeue=True)
    return result


def _is_save_error(error):
    """A failed write of the file, or a database that is locked or cannot reach the disk."""
    if isinstance(error, LocalWriteError):
        return True
    code = getattr(error, 'sqlite_errorcode', None)
    return isinstance(error, sqlite3.OperationalError) and code is not None and code & 0xff in _SAVE_ERROR_CODES


def _count_wait(db, job):
    """Count one Retry-After wait on `job`'s payload, re-reading the current payload first; returns the new count."""
    job_id = job.get('id')
    payload = _payload(job['payload'])
    if job_id is None:
        return (payload.get('waits') or 0) + 1
    with transaction(db):
        current = db.execute('SELECT payload FROM main.job WHERE id=?', (job_id,)).fetchone()
        payload = _payload(current['payload'] if current is not None else job['payload'])
        waits = (payload.get('waits') or 0) + 1
        if current is not None:
            payload['waits'] = waits
            db.execute('UPDATE main.job SET payload=?, updated_at=? WHERE id=?', (json.dumps(payload), now(), job_id))
    return waits


def _close_download(db, job, *, requeue=False):
    """Re-read `job`'s payload and close a lookup-only job to late downloads, re-queueing a late upgrade when `requeue` is true; returns the payload."""
    job_id = job.get('id')
    snapshot = _payload(job['payload'])
    if job_id is None:
        return snapshot
    with transaction(db):
        current = db.execute('SELECT payload FROM main.job WHERE id=?', (job_id,)).fetchone()
        payload = _payload(current['payload'] if current is not None else job['payload'])
        if current is not None:
            if requeue and payload.get('download') and not snapshot.get('download'):
                payload['download'] = False
                payload['download_closed'] = True
                db.execute('UPDATE main.job SET payload=?, updated_at=? WHERE id=?', (json.dumps(payload), now(), job_id))
                with suppress(ValueError):                # the set was merged or removed meanwhile: nothing left to download
                    queue(db, [job['item_id']], download=True, batch=payload.get('batch'), via=job.get('via') or 'app', actor=job.get('actor'))
            elif not payload.get('download') and not payload.get('download_closed'):
                payload['download_closed'] = True
                db.execute('UPDATE main.job SET payload=?, updated_at=? WHERE id=?', (json.dumps(payload), now(), job_id))
    return payload


def _run(db, job, source, number):
    models = _models_of(db, source, number)
    with transaction(db):                                # fetched first, written after: no transaction across a request
        rows = models3d.put_lookup(db, job['item_id'], _for_store(models))
    notes = list(NOTES['none']) if any(row['state'] == 'none' for row in rows) else []     # not beside a model that was kept
    payload = _close_download(db, job)
    if payload.get('download'):
        job['payload'] = json.dumps(payload)              # this run takes the download: a failure below must not queue it again
        tried, missing = _download_all(db, source, job['item_id'], batch=payload.get('batch'))
        if missing:
            notes.append(f'{missing} of {tried} model files were not available on the OMR')
    return 'done', ' · '.join(notes) or None, None, None


NOTES = {'none': ('The OMR has no 3D model of this set yet',)}


def _models_of(db, source, number):
    """The set's models from the shared list; an unusable list is told apart from an unusable model file."""
    try:
        return omr_list.models_for(db, source, number, request=_spaced)
    except (RetryAfter, *NETWORK_ERRORS):
        raise
    except (omr.OmrError, ValueError) as error:
        raise ListUnreadable(str(error)) from error


def _for_store(models):
    """The list's models in the form `models3d.put_lookup` takes: `file` is `omr_file`; no model is the empty form with the page of all sets."""
    if models:
        return {'models': [{'omr_file': m['file'], 'url': m['url'], 'title': m['title'], 'flags': m['flags']} for m in models]}
    return {'models': [], 'omr_page': omr.OMR_SETS_URL}


def _download_all(db, source, item_id, *, batch=None):
    """Download the model files the item still needs; `(files tried, files not available)`."""
    from .media import media_root
    root = Path(media_root(db))
    tried = missing = 0
    first_error = None
    for row in models3d.for_item(db, item_id):
        if row['state'] not in ('found', 'pending', 'ready') or not row['omr_url']:
            continue
        if row['state'] != 'found' and row['source_path'] and (root / row['source_path']).is_file():
            continue
        tried += 1
        if batch is None and row['state'] != 'ready':
            batch = pipeline.new_batch('models')
        try:
            _download(db, source, row, root, batch=batch)
        except RetryAfter:
            raise
        except omr.OmrHttpStatus as error:
            if error.status == 404:
                missing += 1
                if row['state'] == 'found':
                    with transaction(db):
                        current = models3d.get(db, row['id'])
                        if current is not None and current['state'] == 'found':     # the row may have moved while the file was asked for
                            models3d.set_failed(db, row['id'], converter_version=str(CONVERTER_VERSION), library_version=None)
            elif first_error is None:                       # any other status is a network error
                first_error = error
        except NETWORK_ERRORS + (ValueError,) as error:
            # a network error wins over a permanent one: only it makes the step try again
            if first_error is None or (isinstance(error, NETWORK_ERRORS) and not isinstance(first_error, NETWORK_ERRORS)):
                first_error = error
    if first_error is not None:
        raise first_error
    return tried, missing


def _download(db, source, row, root, *, batch=None):
    """Fetch one model file, write it as `<id>.mpd.part`, move it into place and record it; nothing partial stays after a failure."""
    relative = f"{MODELS_DIR}/{row['id']}.mpd"
    target = root / relative
    partial = target.with_name(target.name + '.part')
    waiting = omr_list.asked_to_wait(db)                     # the last good list answers during such a wait, the site must not
    if waiting is not None:
        raise waiting
    content = _fetch(source, row['omr_url'], FILE_LIMIT)
    if len(content) > FILE_LIMIT:
        raise ValueError('The model file exceeds the download limit')
    placed = False
    try:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(partial, 'wb') as handle:
                handle.write(content)
            os.replace(partial, target)
            placed = True
            if row['state'] == 'ready':                      # a converted model whose source file was lost: the file only
                return
            header = omr.read_header(target)
        except OSError as error:
            raise LocalWriteError(str(error)) from error
        with transaction(db):
            models3d.set_pending(db, row['id'], source_path=relative, author=header['author'], licence=header['licence'])
            model_convert.queue(db, row['id'], batch=batch or pipeline.new_batch('models'))
    except BaseException:
        if placed:
            _remove(target)
        raise
    finally:
        _remove(partial)


def _remove(path):
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass                                                 # cleanup never replaces the error being reported


def _fetch(source, url, limit):
    """One file through the adapter."""
    return _spaced(url, lambda: source.fetch(url, limit))


def _spaced(url, send):
    """Make one request with `send`, `DELAY` seconds after the previous request to the same host."""
    host = urlsplit(url).hostname
    last = _LAST_REQUEST.get(host)
    if last is not None:
        wait = DELAY - (monotonic() - last)
        if wait > 0:
            sleep(wait)
    _LAST_REQUEST[host] = monotonic()
    return send()


def _payload(raw):
    try:
        value = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _stamp(moment):
    return moment.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _pause_until(value):
    """The end of a Retry-After pause (seconds or an HTTP date), at least a second and at most `MAX_PAUSE` away."""
    current = datetime.now(timezone.utc)
    return _stamp(current + min(omr_list.retry_after(value, current), MAX_PAUSE))


def _clip(text):
    return text[:ERROR_LIMIT]
