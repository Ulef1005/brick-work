"""The OMR's list of 3D models, shared by every lookup and asked for at most once a day (#1811), and the cache it is kept in.

The parsed list is kept in `data/omr/list.json` under the media root and in memory. A failed request never replaces it: lookups go on with
the last good list. Without one the failure is raised, never answered as "no model", and the next lookups share it for a while, so a check
of many sets sends one request and not one per set.

`ListSpec` says what differs between cached lists; `core.site_builds` keeps a second one here, fetched only on request.
"""
import copy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
import json
import logging
import math
import os
from pathlib import Path
import threading
from typing import Callable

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


@dataclass(frozen=True)
class ListSpec:
    """One cached list: where it comes from and lies, how it is read, and (when asked for by itself) how long it holds."""

    file: str                                   # under the media root
    url: str
    limit: int
    parse: Callable                             # (body, stored content or None) -> the list's own keys of the content
    is_good: Callable                           # (stored content) -> are the list's own keys good
    name: str                                   # in log lines
    # A list fetched only on request has none of these.
    max_age: timedelta | None = None
    stale_pause: timedelta | None = None        # the shortest pause after a failure, with a stored list
    failed_pause: timedelta | None = None       # the pause after a failure that names no wait
    least_pause: timedelta | None = None        # the shortest pause without a stored list
    failures: tuple | None = None               # what starts a pause


_BOOKKEEPING = ('format', 'checked_at', 'etag', 'last_modified')
_GUARD = threading.Lock()                       # held only to find or make a lock below
_REQUEST_LOCKS = {}                             # path -> lock held during a request, so threads share one request
_STATE_LOCKS = {}                               # path -> lock of `_HELD`, `_PAUSES` and the file; never held during a request
_HELD = {}                                      # path -> (stamp of the file, content or None)
_PAUSES = {}                                    # path -> (start, end, the failure, end of the wait the host asked for or None)
_FETCHES = {}                                   # path -> (number of finished fetches, outcome of the last)


def utcnow():
    return datetime.now(timezone.utc)


def reset():
    """Forget the lists and the failures held in memory (for tests). The locks stay: a thread may hold one."""
    with _GUARD:
        _HELD.clear()
        _PAUSES.clear()
        _FETCHES.clear()


def models_for(db, source, number, *, request):
    """The models the list has for the set `number`; `[]` when the set is not in it.

    `request(url, send)` makes the one request, spaced from the others to the host. Call this outside a write transaction."""
    path = _path(db, LDRAW)
    with _lock(_REQUEST_LOCKS, path):
        return list(_current(path, LDRAW, source, request)['sets'].get(number, ()))


def asked_to_wait(db):
    """A `RetryAfter` with the time left while the OMR asked to wait at the last list request, else `None`: model files wait as well."""
    path = _path(db, LDRAW)
    with _lock(_REQUEST_LOCKS, path), _lock(_STATE_LOCKS, path):               # a running list request may be about to be told to wait
        start, _end, _error, asked = _PAUSES.get(path, (None, None, None, None))
        moment = utcnow()
        return _wait_left(asked, moment) if asked is not None and start <= moment < asked else None


def stored(db, spec):
    """The last good content of a list, or `None`. No request, and no wait for one."""
    path = _path(db, spec)
    with _lock(_STATE_LOCKS, path):
        return _stored(path, spec)


def fetch(db, spec, source, *, request):
    """Ask for a list now, whatever its age; `(content, changed)`. Waiting threads share the one request; failures are raised."""
    path = _path(db, spec)
    with _GUARD:
        seen = _FETCHES.get(path, (0, None))[0]
    with _lock(_REQUEST_LOCKS, path):
        with _GUARD:
            count, outcome = _FETCHES.get(path, (0, None))
        if count != seen:
            if outcome[0] == 'error':
                raise _copied(outcome[1])
            return outcome[1]
        with _lock(_STATE_LOCKS, path):
            known = _stored(path, spec)
        try:
            content = _ask(spec, source, request, known)
            changed = known is None or _body(content) != _body(known)
            with _lock(_STATE_LOCKS, path):
                _save(path, spec, content)
        except BaseException as error:
            with _GUARD:
                _FETCHES[path] = (count + 1, ('error', _copied(error)))
            raise
        result = (content, changed)
        with _GUARD:
            _FETCHES[path] = (count + 1, ('ok', result))
        return result


def _body(content):
    return {key: value for key, value in content.items() if key not in _BOOKKEEPING}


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


def _path(db, spec):
    return Path(media_root(db)) / spec.file


def _lock(table, path):
    with _GUARD:
        return table.setdefault(path, threading.Lock())


def _is_fresh(content, spec, moment):
    return content is not None and timedelta(0) <= moment - _moment(content['checked_at']) < spec.max_age


def _is_paused(pause, moment):
    return pause is not None and pause[0] <= moment < pause[1]


def _current(path, spec, source, request):
    """The content to answer with, asked for when due. The caller holds the request lock of `path`."""
    with _lock(_STATE_LOCKS, path):
        known = _stored(path, spec)
        moment = utcnow()
        if _is_fresh(known, spec, moment):
            return known
        pause = _PAUSES.get(path)
        if _is_paused(pause, moment):
            if known is not None:
                return known
            raise _shared(pause, moment)
    try:
        content = _ask(spec, source, request, known)
    except spec.failures as error:
        with _lock(_STATE_LOCKS, path):
            _pause(path, spec, error, known)
        if known is None:
            raise
        return known
    with _lock(_STATE_LOCKS, path):
        _PAUSES.pop(path, None)
        _save(path, spec, content)
    return content


def _ask(spec, source, request, known):
    """The content after one request; conditional only when there is a good list to keep."""
    validators = known or {}
    reply = request(spec.url, lambda: source.fetch_list(
        spec.url, spec.limit, etag=validators.get('etag'), last_modified=validators.get('last_modified')))
    checked_at = _stamp(utcnow())
    if reply is None:
        if known is None:
            raise omr.OmrError('The list was answered as not changed, but there is no stored list')
        return {**known, 'checked_at': checked_at}
    parsed = spec.parse(reply['body'], known)
    return {
        'format': FORMAT,
        'checked_at': checked_at,
        'etag': reply['etag'],
        'last_modified': reply['last_modified'],
        **parsed,
    }


def _pause(path, spec, error, known):
    moment = utcnow()
    moment = moment.replace(microsecond=moment.microsecond // 1000 * 1000)       # a job's `retry_at` has milliseconds: it must not come before the end
    asked = moment + retry_after(getattr(error, 'value', None), moment) if isinstance(error, RetryAfter) else None
    length = asked - moment if asked is not None else spec.failed_pause
    length = max(length, spec.stale_pause if known is not None else spec.least_pause)
    _PAUSES[path] = (moment, moment + length, _copied(error), asked)
    logger.warning('%s could not be read (%s: %s); %s', spec.name, type(error).__name__, error,
                   'the last good list is used' if known is not None else 'there is no earlier list',
                   exc_info=None if isinstance(error, FAILURES) else error)     # an unexpected failure is a fault of ours: say where


def _copied(error):
    """A copy without the traceback of the raised one, or `error` itself when its class cannot be copied."""
    try:
        return copy.copy(error)
    except Exception:
        return error


def _shared(pause, moment):
    """The failure of the last request again, for a lookup that comes during the pause after it."""
    _start, end, error, _asked = pause
    return _wait_left(end, moment) if isinstance(error, RetryAfter) else _copied(error)


def _wait_left(end, moment):
    return RetryAfter(str(max(1, math.ceil((end - moment).total_seconds()))))


def _stored(path, spec):
    """The last good list, read again only when the file changed; `None` when there is none."""
    stamp = _file_stamp(path)
    held = _HELD.get(path)
    if held is None or held[0] != stamp:
        held = _HELD[path] = (stamp, _load(path, spec) if stamp is not None else None)
    return held[1]


def _file_stamp(path):
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def _load(path, spec):
    try:
        content = json.loads(path.read_text(encoding='utf-8'))
        return content if _is_good(content, spec) else None
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, omr.OmrError):  # unreadable or another shape: as no file
        return None


def _is_good(content, spec):
    if content['format'] != FORMAT:
        return False
    if any(content[key] is not None and not isinstance(content[key], str) for key in ('etag', 'last_modified')):
        return False
    _moment(content['checked_at'])
    return spec.is_good(content)


def _parse_ldraw(body, known):
    sets = omr.parse_list(body, previous=known['rows'] if known else 0)
    return {'rows': _count(sets), 'sets': sets}


def _is_good_ldraw(content):
    if content['rows'] < omr.MIN_ROWS or content['rows'] != _count(content['sets']) or not all(content['sets'].values()):
        return False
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


def _save(path, spec, content):
    """Write the list and hold it; a failed write keeps the new list in memory, beside the file as it is."""
    partial = path.with_name(path.name + '.part')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        partial.write_text(json.dumps(content), encoding='utf-8')
        os.replace(partial, path)
    except OSError:
        logger.warning('%s could not be saved', spec.name, exc_info=True)
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass                                # cleanup only: the list is in memory
    _HELD[path] = (_file_stamp(path), content)


def _stamp(moment):
    return moment.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _moment(stamp):
    return datetime.strptime(stamp, '%Y-%m-%dT%H:%M:%S.%fZ').replace(tzinfo=timezone.utc)


LDRAW = ListSpec(file=LIST_FILE, url=omr.LIST_URL, limit=omr.LIST_LIMIT, max_age=MAX_AGE, stale_pause=STALE_PAUSE,
                 failed_pause=FAILED_PAUSE, least_pause=timedelta(0), failures=FAILURES, parse=_parse_ldraw, is_good=_is_good_ldraw,
                 name='The list of 3D models')
