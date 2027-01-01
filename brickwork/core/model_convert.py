"""The `convert` step of the pipeline's `item` job (#1168): convert one downloaded set model to GLB."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

from ..ldraw3d import CONVERTER_VERSION
from ..ldraw3d.__main__ import PASSING_ERROR
from ..ldraw3d.write import install_outputs
from ..store4 import ldraw_library
from ..store4.cli import Paths
from ..store4.connect import now
from . import models3d, pipeline
from .instruction_thumbnails import CHILD_ENV
from .media import can_stat, media_root, stored_path
from .pipeline import KIND, LIVE_STATES, Pipeline
from .transaction import transaction

logger = logging.getLogger(__name__)

STEP = 'convert'
TIMEOUT = 240
LIBRARY_WAIT = timedelta(minutes=10)
ERROR_LIMIT = 200
MAX_ATTEMPTS = 3
SAVE_WAIT_MESSAGE = 'The 3D model could not be saved yet'
MODELS_DIR = 'data/models'
MISSING_LIBRARY_MESSAGE = 'Waiting for the LDraw parts library'
TIMEOUT_MESSAGE = 'The 3D model conversion timed out'
FAILED_MESSAGE = 'The 3D model could not be converted'
OUTPUT_SUFFIXES = ('.glb', '.glb.gz', '.bw.json')
_STATS_INT_FIELDS = ('instances', 'batches', 'triangles', 'max_step', 'converter_version')
STOPPED_MESSAGE = 'The 3D model conversion was stopped'
STALE_STAGING = 3600                                    # seconds; a running conversion is limited to TIMEOUT
_STAGING_NAME = re.compile(r'\d+-[a-z0-9_]{8}')          # `{id}-` and the mkdtemp tail
CONVERT_LOCK = 'data/.convert.lock'                     # under the media root, never deleted
BUSY_MESSAGE = 'Waiting for another 3D conversion'
BUSY_WAIT = timedelta(seconds=5)
FOUND_MESSAGE = 'The 3D model is downloaded again first'
CAME_BACK_MESSAGE = 'The 3D model was downloaded meanwhile and is converted next'


class ConverterStopped(Exception):
    """The converter child was killed by a signal."""


class ConverterTroubled(OSError):
    """The converter met a problem that may pass, such as a full disk."""


@contextmanager
def conversion_lock(root):
    """The one lock for every 3D conversion, sets and single parts, asked without waiting: yields the open lock file when it is ours,
    else None. Closing the file releases it, so a process that dies releases it too; pass it to `run_child` so the child keeps it too."""
    path = Path(root) / CONVERT_LOCK
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'ab') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            ours = None
        else:
            ours = handle
        yield ours


def queue(db, model_id, *, batch=None, via='app', actor=None):
    """Queue a `convert` job for `model_id` inside the caller's write transaction unless a live one exists."""
    if not db.in_transaction:
        raise ValueError("queue needs the caller's open write transaction")
    model_id = int(model_id)
    row = models3d.get(db, model_id, include_own=True)
    if row is None:
        raise ValueError(f'set_model {model_id} does not exist')
    live = db.execute(
        f"""SELECT j.id FROM main.job j WHERE j.kind=? AND j.state IN {LIVE_STATES}
            AND json_valid(j.payload) AND json_extract(j.payload, '$.model')=?
            AND EXISTS (SELECT 1 FROM main.job_step s WHERE s.job_id=j.id AND s.name=? AND s.state IN {LIVE_STATES})
            ORDER BY j.id LIMIT 1""",       # a job whose step has ended may still be `running`, and will not look again
        (KIND, model_id, STEP),
    ).fetchone()
    if live is not None:
        return None
    job = Pipeline(db).queue_steps(row['item_id'], [STEP], via=via, actor=actor, batch=batch)
    payload = {'steps': [STEP], 'model': model_id, **({'batch': batch} if batch else {})}
    db.execute('UPDATE main.job SET payload=? WHERE id=?', (json.dumps(payload), job))
    return job


_MODEL_SQL = "(CASE WHEN json_valid(payload) THEN json_extract(payload, '$.model') END)"


def queue_stale(db, *, include_cancelled=False):
    """Queue `convert` jobs in one transaction for pending, missing-file, or outdated `set_model` rows; return the count.
    A row whose last conversion was cancelled in Jobs is left alone (the start's call, #1499) unless `include_cancelled` (Set up 3D models)."""
    library = _library(db)
    release = library['release'] if library is not None else None
    root = Path(media_root(db))
    queued = 0
    batch = pipeline.new_batch('models')
    with transaction(db):                               # the rows, the cancels and the queueing read one snapshot: a Cancel meanwhile waits
        rows = db.execute(
            "SELECT id, state, glb_path, source_path, converter_version, library_version "
            "FROM set_model WHERE removed_at IS NULL AND state IN ('pending', 'ready', 'failed') ORDER BY id"
        ).fetchall()
        cancelled = set() if include_cancelled else pipeline.cancelled_last(db, STEP, _MODEL_SQL)
        for model_id, state, glb_path, source_path, converter_version, library_version in rows:
            if model_id in cancelled:
                continue
            if state == 'pending':
                stale = True
            elif state == 'ready' and (not glb_path or not (root / glb_path).is_file()):
                stale = True
            elif state == 'failed' and not source_path:     # a failed row with no file (a 404 on download) has nothing to convert
                stale = False
            else:
                stale = release is not None and not _versions_current(converter_version, library_version, release)
            if stale and source_path:
                path = stored_path(root, source_path, 'data/models/')
                if path is None or not can_stat(path):          # nothing to read: the job would mark the row `failed`
                    continue
            if stale and queue(db, model_id, batch=batch) is not None:
                queued += 1
    return queued


def _versions_current(converter_version, library_version, release):
    return (
        converter_version is not None
        and str(converter_version) == str(CONVERTER_VERSION)
        and library_version is not None
        and str(library_version) == str(release)
    )


def run_step(db, job):
    """Run the `convert` step for `job` and return `(state, message, code, retry_at)`."""
    model_id = None
    release = None
    was_ready = False
    try:
        raw_model_id = _payload(job.get('payload')).get('model')
        if raw_model_id is None or isinstance(raw_model_id, bool):
            raise ValueError(FAILED_MESSAGE)
        model_id = int(raw_model_id)
        row = models3d.stored_row(db, model_id)
        if row is None:
            raise ValueError(f'set_model {model_id} does not exist')
        # An own model removed since is converted too, and stays hidden: skipping it would leave it `pending` when a restore meets this live job.
        was_ready = row['state'] == 'ready'
        if row['state'] == 'found':                 # a job that came along in a move; the download queues a new conversion
            return 'done', FOUND_MESSAGE, None, None
        if row['state'] not in ('pending', 'failed', 'ready') or not row['source_path']:
            raise ValueError(f'set_model {model_id} cannot be converted from state {row["state"]!r}')

        library = _library(db)
        if library is None:
            return 'waiting_for_budget', MISSING_LIBRARY_MESSAGE, None, _library_retry_at()
        release = library['release']
        root = Path(media_root(db)).resolve()
        with conversion_lock(root) as lock:
            if lock is None:                                # asked before the try is counted: a busy run is never a try
                return 'waiting_for_budget', BUSY_MESSAGE, None, _library_retry_at(BUSY_WAIT)
            if job.get('try_counted') is False and job.get('id') is not None:     # the library came after the claim: this run is a try
                with transaction(db):
                    db.execute('UPDATE main.job SET attempts=attempts+1 WHERE id=?', (job['id'],))
                job = {**job, 'attempts': (job.get('attempts') or 0) + 1}

            library_dir = Path(library['dir']).resolve()
            models_dir = (root / MODELS_DIR).resolve()
            models_dir.mkdir(parents=True, exist_ok=True)
            source_path = (root / row['source_path']).resolve()
            if not source_path.is_relative_to(models_dir) or not source_path.is_file():
                raise ValueError('Model source file is missing')

            _run_converter(
                db,
                model_id,
                source_path,
                library_dir,
                models_dir,
                release,
                was_ready=was_ready,
                lock=lock,
            )
        return 'done', 'Converted the 3D model', None, None
    except subprocess.TimeoutExpired:
        _mark_failed(db, model_id, release)
        return 'failed', TIMEOUT_MESSAGE, 'invalid_reply', None
    except ConverterStopped:
        if (job.get('attempts') or 0) < MAX_ATTEMPTS:
            return 'waiting_for_budget', STOPPED_MESSAGE, None, _library_retry_at()
        _mark_failed(db, model_id, release)
        return 'failed', STOPPED_MESSAGE, 'invalid_reply', None
    except (OSError, sqlite3.OperationalError) as error:
        if (job.get('attempts') or 0) < MAX_ATTEMPTS:
            logger.warning('The 3D model conversion could not save for model %s', model_id, exc_info=True)
            if db.in_transaction:
                try:
                    db.rollback()
                except sqlite3.Error:
                    pass
            return 'waiting_for_budget', SAVE_WAIT_MESSAGE, None, _library_retry_at()
        logger.warning('The 3D model conversion failed for model %s', model_id, exc_info=True)
        if not was_ready:       # a ready row keeps its old versions, so the next start tries again: its new files may not be recorded
            _mark_failed(db, model_id, release)
        return 'failed', _first_line(error) or FAILED_MESSAGE, 'invalid_reply', None
    except Exception as error:
        logger.warning('The 3D model conversion failed for model %s', model_id, exc_info=True)
        _mark_failed(db, model_id, release)
        return 'failed', _first_line(error) or FAILED_MESSAGE, 'invalid_reply', None


def came_back(db, job, message):
    """The step found nothing to convert, but the download landed before its end was written: `queue` saw this job live and queued
    nothing, so this job has to convert it. Call it in the transaction that writes the step's end."""
    if message != FOUND_MESSAGE:
        return False
    row = models3d.stored_row(db, int(_payload(job.get('payload'))['model']))
    return row is not None and row['state'] == 'pending'


def library(db):
    """The current LDraw parts library next to the database, or None; reads only."""
    db_file = Path(db.execute('PRAGMA database_list').fetchone()[2]).resolve()
    return ldraw_library.current(Paths(db_file.parent))


_library = library                      # the name this module uses, where `library` is also a local variable


def waits_for_library(db):
    """A `convert` step run now would only wait for the parts library: `Pipeline._claim` does not count it as a try (#1497)."""
    return _library(db) is None


def _remove_stale_staging(models_dir):
    """Remove the staging folders a killed conversion left behind; errors are ignored."""
    cutoff = time.time() - STALE_STAGING
    try:
        with os.scandir(models_dir) as found:
            entries = list(found)
    except OSError:
        return
    for entry in entries:
        try:
            if (_STAGING_NAME.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False)
                    and entry.stat(follow_symlinks=False).st_mtime < cutoff):
                shutil.rmtree(entry.path, ignore_errors=True)
        except OSError:
            pass


def run_child(source_path, library_dir, out_dir, stem, release, *, what, lock=None, timeout=None):
    """Run the converter child, the one command for sets and single parts; `what` names the job in the log, and `lock` keeps the conversion
    lock open in the child until it ends. `timeout` is `TIMEOUT` unless given. Returns `(stats, staged)`."""
    proc = subprocess.run(
        [
            sys.executable,
            '-m',
            'brickwork.core.model_convert_child',
            str(source_path),
            str(library_dir),
            str(out_dir),
            stem,
            '--library-release',
            str(release),
        ],
        cwd=str(Path(__file__).resolve().parents[2]),
        timeout=timeout or TIMEOUT,
        env=CHILD_ENV,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        pass_fds=(lock.fileno(),) if lock is not None else (),
    )
    if proc.returncode != 0:
        detail = _first_line(proc.stderr)
        if detail:
            logger.warning('The 3D model converter child failed for %s: %s', what, detail)
        if proc.returncode < 0:
            logger.warning('The 3D model converter child for %s was killed by signal %s', what, -proc.returncode)
            raise ConverterStopped
        if proc.returncode == PASSING_ERROR:
            raise ConverterTroubled(detail or FAILED_MESSAGE)
        raise ValueError(detail or FAILED_MESSAGE)
    stats = _parse_stats(proc.stdout)
    staged = [out_dir / f'{stem}{suffix}' for suffix in OUTPUT_SUFFIXES]
    if not all(path.is_file() and not path.is_symlink() for path in staged):
        raise ValueError(FAILED_MESSAGE)
    return stats, staged


def _run_converter(db, model_id, source_path, library_dir, models_dir, release, *, was_ready=None, lock=None):
    _remove_stale_staging(models_dir)
    if was_ready is None:
        row = models3d.stored_row(db, model_id)
        was_ready = row is not None and row['state'] == 'ready'
    stem = str(int(model_id))
    temp_dir = Path(tempfile.mkdtemp(prefix=f'{stem}-', dir=models_dir))
    placed = []
    try:
        stats, staged = run_child(source_path, library_dir, temp_dir, stem, release, what=f'model {model_id}', lock=lock)
        install_outputs(models_dir, stem, staged)
        placed = [models_dir / f'{stem}{suffix}' for suffix in OUTPUT_SUFFIXES]
        with transaction(db):
            models3d.set_ready(
                db,
                model_id,
                glb_path=f'{MODELS_DIR}/{stem}.glb',
                triangles=stats['triangles'],
                converter_version=CONVERTER_VERSION,
                library_version=release,
            )
    except BaseException:
        if not was_ready:
            for dst in placed:
                try:
                    dst.unlink(missing_ok=True)
                except OSError:
                    pass
        raise
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def _parse_stats(raw_stdout):
    text = raw_stdout.decode('utf-8', errors='replace') if isinstance(raw_stdout, bytes) else raw_stdout
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        raise ValueError(FAILED_MESSAGE) from None
    if not isinstance(data, dict):
        raise ValueError(FAILED_MESSAGE)
    for key in _STATS_INT_FIELDS:
        value = data.get(key)
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError(FAILED_MESSAGE)
    if data['triangles'] < 0 or not isinstance(data.get('warnings'), list):
        raise ValueError(FAILED_MESSAGE)
    return data


def _mark_failed(db, model_id, release):
    if model_id is None:
        return
    try:
        if db.in_transaction:
            db.rollback()
        row = models3d.stored_row(db, model_id)
        if row is None:
            return
        if row['state'] in ('pending', 'failed'):
            with transaction(db):
                models3d.set_failed(
                    db,
                    model_id,
                    converter_version=CONVERTER_VERSION,
                    library_version=release,
                )
        # a ready row keeps its old versions so the next start tries again
    except Exception:
        logger.warning('Failed to record conversion failure for model %s', model_id, exc_info=True)


def _library_retry_at(wait=LIBRARY_WAIT):
    current = datetime.fromisoformat(now().replace('Z', '+00:00'))
    return (current + wait).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _payload(raw):
    try:
        value = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _first_line(value):
    if isinstance(value, bytes):
        text = value.decode('utf-8', errors='replace')
    elif isinstance(value, BaseException):
        text = str(value)
    else:
        text = '' if value is None else str(value)
    for line in text.splitlines():
        line = line.strip()
        if line:
            return line[:ERROR_LIMIT]
    return ''
