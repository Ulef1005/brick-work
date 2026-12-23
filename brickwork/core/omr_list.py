"""The OMR's list of 3D models, shared by every lookup and asked for at most once a day (#1811).

The parsed list is kept in `data/omr/list.json` under the media root and in memory. A failed request never replaces it: lookups go on with
the last good list. Without one the failure is raised, never answered as "no model", and the next lookups share it for a while, so a check
of many sets sends one request and not one per set.
"""
import copy
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
import json
import logging
import math
import os
from pathlib import Path
import threading

from ..store4 import omr
from .instruction_sources import RetryAfter
from .media import media_root

logger = logging.getLogger(__name__)

LIST_FILE = 'data/omr/list.json'                # under the media root
FORMAT = 1
MAX_AGE = timedelta(hours=24)
STALE_PAUSE = timedelta(hours=1)                # no new request after a failure, with a last good list
FAILED_PAUSE = timedelta(minutes=10)            # the same without one; `model_fetch.NETWORK_PAUSE` is as long
MAX_RETRY_AFTER = timedelta(days=1)
FAILURES = (RetryAfter, omr.OmrError, omr.OmrHttpStatus, HTTPException, OSError, ValueError)

_LOCK = threading.Lock()
_HELD = {}                                      # path -> (stamp of the file, content or None)
_PAUSES = {}                                    # path -> (start, end, the failure, end of the wait the OMR asked for or None)


def utcnow():
    return datetime.now(timezone.utc)


def reset():
    """Forget the lists and the failures held in memory (for tests)."""
    with _LOCK:
        _HELD.clear()
        _PAUSES.clear()


def models_for(db, source, number, *, request):
    """The models the list has for the set `number`; `[]` when the set is not in it.

    `request(url, send)` makes the one request, spaced from the others to the host. Call this outside a write transaction."""
    path = Path(media_root(db)) / LIST_FILE
    with _LOCK:
        return list(_current(path, source, request)['sets'].get(number, ()))


def asked_to_wait(db):
    """A `RetryAfter` with the time left while the OMR asked to wait at the last list request, else `None`: model files wait as well."""
    path = Path(media_root(db)) / LIST_FILE
    with _LOCK:
        start, _end, _error, asked = _PAUSES.get(path, (None, None, None, None))
        moment = utcnow()
        return _wait_left(asked, moment) if asked is not None and start <= moment < asked else None


def retry_after(value, moment):
    """How long a Retry-After value (seconds or an HTTP date) asks to wait from `moment`: at least a second, at most a day."""
    longest = int(MAX_RETRY_AFTER.total_seconds())
    try:
        return timedelta(seconds=min(max(1, int(value)), longest))
    except (ValueError, TypeError, OverflowError):
        pass
    try:
        deadline = parsedate_to_datetime(value)
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError, AttributeError, OverflowError):
        return timedelta(seconds=60)
    return min(max(deadline - moment, timedelta(seconds=1)), MAX_RETRY_AFTER)


def _current(path, source, request):
    stored = _stored(path)
    moment = utcnow()
    if stored is not None and timedelta(0) <= moment - _moment(stored['checked_at']) < MAX_AGE:
        return stored
    pause = _PAUSES.get(path)
    if pause is not None and pause[0] <= moment < pause[1]:
        if stored is not None:
            return stored
        raise _shared(pause, moment)
    try:
        content = _ask(source, request, stored)
    except FAILURES as error:
        _pause(path, error, stored)
        if stored is None:
            raise
        return stored
    _PAUSES.pop(path, None)
    _save(path, content)
    return content


def _ask(source, request, stored):
    """The content after one request; conditional only when there is a good list to keep."""
    known = stored or {}
    reply = request(omr.LIST_URL, lambda: source.fetch_list(
        omr.LIST_URL, omr.LIST_LIMIT, etag=known.get('etag'), last_modified=known.get('last_modified')))
    checked_at = _stamp(utcnow())
    if reply is None:
        if stored is None:
            raise omr.OmrError('The list was answered as not changed, but there is no stored list')
        return {**stored, 'checked_at': checked_at}
    sets = omr.parse_list(reply['body'], previous=known.get('rows', 0))
    return {
        'format': FORMAT,
        'checked_at': checked_at,
        'etag': reply['etag'],
        'last_modified': reply['last_modified'],
        'rows': _count(sets),
        'sets': sets,
    }


def _pause(path, error, stored):
    moment = utcnow()
    moment = moment.replace(microsecond=moment.microsecond // 1000 * 1000)       # a job's `retry_at` has milliseconds: it must not come before the end
    asked = moment + retry_after(getattr(error, 'value', None), moment) if isinstance(error, RetryAfter) else None
    length = asked - moment if asked is not None else FAILED_PAUSE
    if stored is not None:
        length = max(length, STALE_PAUSE)
    _PAUSES[path] = (moment, moment + length, copy.copy(error), asked)           # a copy: the raised one holds its traceback
    logger.warning('The list of 3D models could not be read (%s: %s); %s', type(error).__name__, error,
                   'the last good list is used' if stored is not None else 'there is no earlier list')


def _shared(pause, moment):
    """The failure of the last request again, for a lookup that comes during the pause after it."""
    _start, end, error, _asked = pause
    return _wait_left(end, moment) if isinstance(error, RetryAfter) else copy.copy(error)


def _wait_left(end, moment):
    return RetryAfter(str(max(1, math.ceil((end - moment).total_seconds()))))


def _stored(path):
    """The last good list, read again only when the file changed; `None` when there is none."""
    stamp = _file_stamp(path)
    held = _HELD.get(path)
    if held is None or held[0] != stamp:
        held = _HELD[path] = (stamp, _load(path) if stamp is not None else None)
    return held[1]


def _file_stamp(path):
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def _load(path):
    try:
        content = json.loads(path.read_text(encoding='utf-8'))
        return content if _is_good(content) else None
    except (OSError, ValueError, TypeError, KeyError, AttributeError, omr.OmrError):          # unreadable or another shape: as no file
        return None


def _is_good(content):
    if content['format'] != FORMAT or content['rows'] < omr.MIN_ROWS or content['rows'] != _count(content['sets']) or not all(content['sets'].values()):
        return False
    if any(content[key] is not None and not isinstance(content[key], str) for key in ('etag', 'last_modified')):
        return False
    _moment(content['checked_at'])
    return all(_is_model(model) for models in content['sets'].values() for model in models)


def _is_model(model):
    return (
        isinstance(model['title'], str) and isinstance(model['url'], str)
        and omr.parse_model_url(model['url']) == (model['omr_id'], model['file'], model['url'])
        and isinstance(model['flags'], list) and all(flag in omr.FLAGS for flag in model['flags'])
    )


def _count(sets):
    """The models in `sets`: the list's rows without the few file names listed twice."""
    return sum(len(models) for models in sets.values())


def _save(path, content):
    """Write the list and hold it; a failed write keeps the new list in memory, beside the file as it is."""
    partial = path.with_name(path.name + '.part')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        partial.write_text(json.dumps(content), encoding='utf-8')
        os.replace(partial, path)
    except OSError:
        logger.warning('The list of 3D models could not be saved', exc_info=True)
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass                                # cleanup only: the list is in memory
    _HELD[path] = (_file_stamp(path), content)


def _stamp(moment):
    return moment.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _moment(stamp):
    return datetime.strptime(stamp, '%Y-%m-%dT%H:%M:%S.%fZ').replace(tzinfo=timezone.utc)
