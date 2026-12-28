"""Searches in 3D parts where no part has every word, kept locally in `part_searches.json` beside the search index."""
from datetime import datetime, timezone
import fcntl
import json
import logging
import os
import stat
import tempfile

from . import part_search

logger = logging.getLogger(__name__)

FILE_NAME = 'part_searches.json'
LOCK_NAME = '.part_searches.lock'
MOST = 200
MAX_QUERY = part_search.MAX_QUERY


def file_path(path):
    return part_search.index_path(path).with_name(FILE_NAME)


def _lock_path(path):
    return part_search.index_path(path).with_name(LOCK_NAME)


def _key(text):
    return ' '.join(text.split()).casefold()


def writable(query):
    """True when `query` is a string that can be encoded as UTF-8."""
    if not isinstance(query, str):
        return False
    try:
        query.encode('utf-8')
    except UnicodeEncodeError:
        return False
    return True


def _parse_last(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return moment.astimezone(timezone.utc) if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError):
        return None


def _stamp(now):
    if now is None:
        moment = datetime.now(timezone.utc)
    elif isinstance(now, datetime):
        moment = now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
    elif isinstance(now, str):
        moment = _parse_last(now)
        if moment is None:
            raise ValueError(f'Invalid timestamp: {now!r}')
    else:
        raise TypeError(f'Unsupported timestamp: {type(now).__name__}')
    return moment.strftime('%Y-%m-%dT%H:%M:%SZ')


def _valid_row(raw):
    if not isinstance(raw, dict):
        return None
    words, missing, count, last = raw.get('words'), raw.get('missing'), raw.get('count'), raw.get('last')
    if not isinstance(words, str):
        return None
    words = words.strip()[:MAX_QUERY]
    if not words:
        return None
    if not isinstance(missing, list) or not all(isinstance(word, str) for word in missing):
        return None
    if not isinstance(count, int) or isinstance(count, bool) or count < 1:
        return None
    if _parse_last(last) is None:
        return None
    return {'words': words, 'missing': [word[:MAX_QUERY] for word in missing], 'count': count, 'last': last}


def _sorted(rows):
    out = list(rows)
    out.sort(key=lambda row: row['words'].casefold())
    out.sort(key=lambda row: _parse_last(row['last']), reverse=True)
    return out


def _read_rows(target, *, strict=False):
    try:
        text = target.read_text(encoding='utf-8')
    except FileNotFoundError:
        return []
    except UnicodeDecodeError:
        logger.warning('The part search list cannot be read', exc_info=True)
        return []
    except OSError:
        if strict:
            raise
        logger.warning('The part search list cannot be read', exc_info=True)
        return []
    try:
        data = json.loads(text)
    except ValueError:
        logger.warning('The part search list is not valid JSON')
        return []
    if not isinstance(data, list):
        logger.warning('The part search list is not a list')
        return []
    rows = []
    for raw in data:
        row = _valid_row(raw)
        if row is not None:
            rows.append(row)
    return rows


def _index_mode(index_file):
    try:
        return stat.S_IMODE(index_file.stat().st_mode)
    except OSError:
        return 0o644


def _remove_leftovers(folder):
    """Remove leftover temporary files under the lock; True when none are left."""
    ok = True
    for leftover in folder.glob('.part_searches.*.tmp'):
        try:
            leftover.unlink(missing_ok=True)
        except OSError:
            logger.warning('Could not remove leftover part search file %s', leftover.name, exc_info=True)
            ok = False
    return ok


def listing(path):
    """Rows `{words, missing, count, last}` newest first, then by words; empty when missing or unreadable."""
    return _sorted(_read_rows(file_path(path)))


def keep(path, query, *, now=None):
    """Keep `query` when a fresh search over all parts (with prints and correction) lacks a word or finds nothing."""
    if not writable(query):
        return False
    words = query.strip()[:MAX_QUERY]
    if not words or not part_search.words(words):
        return False
    found = part_search.search(path, words, prints=True, limit=1, finished=True)
    if found['state'] != 'ready' or not (found['missing'] or found['total'] == 0):
        return False
    stamp = _stamp(now)
    missing = [word[:MAX_QUERY] for word in found['missing'] if isinstance(word, str)]
    index_file = part_search.index_path(path)
    target = index_file.with_name(FILE_NAME)
    lock_file = index_file.with_name(LOCK_NAME)
    mode = _index_mode(index_file)
    tmp_name = None
    try:
        with open(lock_file, 'a', encoding='utf-8') as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            by_key = {_key(row['words']): row for row in _read_rows(target, strict=True)}
            key = _key(words)
            if key in by_key:
                prev = by_key[key]
                by_key[key] = {'words': words, 'missing': missing, 'count': prev['count'] + 1, 'last': stamp}
            else:
                by_key[key] = {'words': words, 'missing': missing, 'count': 1, 'last': stamp}
            rows = list(by_key.values())
            while len(rows) > MOST:
                oldest = min(rows, key=lambda row: (_parse_last(row['last']), row['count']))
                rows.remove(oldest)
            rows = _sorted(rows)
            _remove_leftovers(target.parent)
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=target.parent, prefix='.part_searches.', suffix='.tmp',
                                             delete=False) as tmp:
                tmp_name = tmp.name
                json.dump(rows, tmp, ensure_ascii=False)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.chmod(tmp_name, mode)
            os.replace(tmp_name, target)
            tmp_name = None
    except OSError:
        logger.warning('Could not save the part search list', exc_info=True)
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        return False
    return True


def clear(path):
    """Remove the saved search list and any leftover temporary files; True when they are gone."""
    target = file_path(path)
    try:
        with open(_lock_path(path), 'a', encoding='utf-8') as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            ok = _remove_leftovers(target.parent)
            try:
                target.unlink(missing_ok=True)
            except OSError:
                logger.warning('Could not clear the part search list', exc_info=True)
                ok = False
    except FileNotFoundError:
        return True
    except OSError:
        logger.warning('Could not clear the part search list', exc_info=True)
        return False
    return ok
