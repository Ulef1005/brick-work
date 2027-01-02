"""Researched facts about sets (#2115), read from the user's own file `trivia/facts.jsonl` beside the collection database.

The file is no part of the catalogue, so a Rebuild does not touch it. A source address is only shown as a link: the server never opens it."""
import codecs
from contextlib import contextmanager, suppress
from datetime import date
import fcntl
import json
import logging
import math
import os
import re
import secrets
import stat
import threading
import time
import unicodedata
from urllib.parse import urlsplit

from ..store4 import identity, lookup, upgrade_copy
from ..store4.connect import has_catalogue
from .pipeline import database_path

FILENAME = 'facts.jsonl'
TEMPORARY = re.compile(rf'\.{re.escape(FILENAME)}\.[0-9]+\.[0-9a-f]{{8}}')
MAX_BYTES = 2_000_000
MAX_LINES = 5_000                 # facts, blank lines not counted
MAX_TEXT = 500
MAX_SOURCE = 2_000
MAX_CONFIDENCE = 40
MAX_SET = 40
KEYS = ('set', 'text', 'source', 'date', 'confidence')
REQUIRED = KEYS[:4]
LOCK_WAIT = 5
DAMAGED = 'The researched facts cannot be read. Import the file again with "brickwork trivia replace".'
SET_NUMBER = re.compile(r'[A-Za-z0-9._]+(-[A-Za-z0-9._]+)*-[0-9]{1,3}')
DATE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
HOST = re.compile(r'([a-z0-9-]+\.)+([a-z]{2,}|xn--[a-z0-9-]*[a-z0-9])')
HIDDEN = ('Cc', 'Cf', 'Cs', 'Zl', 'Zp')      # characters that are not seen, or that turn the reading order around
log = logging.getLogger(__name__)
_lock = threading.Lock()
_cache = None                                # (state of the file, its facts or None)


def path():
    """Where the facts are: in the folder of the collection database."""
    return database_path().parent / 'trivia' / FILENAME


@contextmanager
def changing():
    """Hold `<database>.trivia.lock` beside the database while changing the facts file, so two commands never run at once."""
    db_path = database_path().resolve()
    file = upgrade_copy._open_lock(db_path.with_name(db_path.name + '.trivia.lock'))
    try:
        deadline = time.monotonic() + LOCK_WAIT
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ValueError('Another trivia command is running. Nothing was changed. Try again when it has finished.') from None
                time.sleep(min(0.1, remaining))
        yield
    finally:
        with suppress(OSError):
            file.close()


def is_plain_https(source):
    """Whether the address is safe to show as a link: https to a host name, with no user, no IP address and nothing a browser reads otherwise."""
    if not source.startswith('https://') or '\\' in source or any(c.isspace() for c in source):
        return False
    try:
        parts = urlsplit(source)
        parts.port                                  # reading it refuses a port that is no number or too large
    except ValueError:
        return False
    host = parts.hostname
    if not host or '@' in parts.netloc or not host.isascii() or len(host) > 253 or not HOST.fullmatch(host):
        return False
    return re.fullmatch(re.escape(host) + r'(:[0-9]+)?', parts.netloc, re.IGNORECASE | re.ASCII) is not None


def host_of(source):
    """The host name the page names as the source, in small letters."""
    return urlsplit(source).hostname


def _object(line):
    """The JSON object of a line; a repeated key or a value JSON does not have is refused, not silently read."""
    def pairs(items):
        found = dict(items)
        if len(found) != len(items):
            raise ValueError
        return found

    def constant(_):
        raise ValueError

    try:
        value = json.loads(line, object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, RecursionError):
        value = None
    if not isinstance(value, dict):
        raise ValueError('this is not a JSON object')
    return value


def _hidden(text):
    return any(unicodedata.category(c) in HIDDEN for c in text)


def _confidence(value):
    """The optional confidence: a short text or a finite number."""
    if isinstance(value, str):
        if _hidden(value):
            raise ValueError('`confidence` holds a control or invisible character')
        value = value.strip()
        if len(value) > MAX_CONFIDENCE:
            raise ValueError(f'`confidence` is longer than {MAX_CONFIDENCE} characters')
        return value
    if value is None or type(value) is int or (type(value) is float and math.isfinite(value)):
        return value
    raise ValueError('`confidence` is a short text or a number')


def _fact(line):
    """The fact of one line with its values stripped; ValueError says why not, and never repeats the content."""
    value = _object(line)
    if set(value) - set(KEYS):
        raise ValueError('there is an unknown key; the keys are ' + ', '.join(f'`{k}`' for k in KEYS))
    fact = {}
    for key in REQUIRED:
        text = value.get(key)
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f'`{key}` is missing')
        if _hidden(text):
            raise ValueError(f'`{key}` holds a control or invisible character')
        fact[key] = text.strip()
    if len(fact['set']) > MAX_SET or not SET_NUMBER.fullmatch(fact['set']):
        raise ValueError('`set` is not a set number: the set number needs its version, as in 1234-1')
    if len(fact['text']) > MAX_TEXT:
        raise ValueError(f'`text` is longer than {MAX_TEXT} characters')
    try:
        if not DATE.fullmatch(fact['date']):
            raise ValueError
        date.fromisoformat(fact['date'])
    except ValueError:
        raise ValueError('`date` is not a date as YYYY-MM-DD') from None
    if len(fact['source']) > MAX_SOURCE:
        raise ValueError(f'`source` is longer than {MAX_SOURCE} characters')
    if not is_plain_https(fact['source']):
        raise ValueError('`source` is not a plain https:// address of a web page')
    fact['confidence'] = _confidence(value.get('confidence'))
    return fact


def parse(content):
    """The facts of a file's bytes, all of them or a ValueError: the first bad line refuses the whole file."""
    if len(content) > MAX_BYTES:
        raise ValueError(f'The file is larger than {MAX_BYTES // 1_000_000} MB')
    try:
        text = content.removeprefix(codecs.BOM_UTF8).decode('utf-8')
    except UnicodeDecodeError:
        raise ValueError('The file is not UTF-8 text') from None
    facts, seen = [], {}
    for number, line in enumerate(text.split('\n'), 1):        # not `splitlines`: a line separator inside a text is no new line
        line = line.removesuffix('\r')
        if not line.strip():
            continue
        if len(facts) >= MAX_LINES:
            raise ValueError(f'The file holds more than {MAX_LINES} facts')
        try:
            fact = _fact(line)
        except ValueError as error:
            raise ValueError(f'Line {number}: {error}') from None
        first = seen.setdefault((fact['set'], fact['text']), number)
        if first != number:
            raise ValueError(f'Line {number}: the same fact as line {first}')
        fact['line'] = number
        facts.append(fact)
    if not facts:
        raise ValueError('The file holds no facts')
    return facts


def _clear_temporary():
    """Remove hidden temporary files a killed write left in `trivia/`."""
    try:
        with os.scandir(path().parent) as entries:
            for entry in entries:
                if not TEMPORARY.fullmatch(entry.name):
                    continue
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        os.unlink(entry.path)
                except (FileNotFoundError, IsADirectoryError):
                    pass
    except FileNotFoundError:
        pass


def write(facts):
    """Put the facts in the file in one step, so no reader ever sees half of it."""
    data = ''.join(json.dumps({k: fact.get(k) for k in KEYS}, ensure_ascii=False, separators=(',', ':')) + '\n' for fact in facts).encode()
    if len(data) > MAX_BYTES:                                  # every key is written out, so it can be larger than the file given
        raise ValueError(f'The file is larger than {MAX_BYTES // 1_000_000} MB')
    file = path()
    file.parent.mkdir(parents=True, exist_ok=True)
    _clear_temporary()
    temporary = file.with_name(f'.{FILENAME}.{os.getpid()}.{secrets.token_hex(4)}')
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, file)
    finally:
        temporary.unlink(missing_ok=True)


def remove():
    """Delete the file, not its folder; False when there was none."""
    _clear_temporary()
    try:
        path().unlink()
    except FileNotFoundError:
        return False
    return True


def _load(file, mode):
    """`{set number: [facts]}` of the file, or None with a warning that names nothing of its content."""
    try:
        if not stat.S_ISREG(mode):                             # a pipe would never end
            raise ValueError
        with open(file, 'rb') as stream:
            facts = parse(stream.read(MAX_BYTES + 1))
    except (OSError, ValueError):
        log.warning(DAMAGED)
        return None
    found = {}
    for fact in facts:
        found.setdefault(fact['set'], []).append(fact)
    return found


def stored():
    """`{set number: [facts]}`, or None without a file that can be read. Read again only when the file changed; callers only read."""
    global _cache
    file = path()
    try:
        info = os.stat(file)
    except OSError:
        return None
    state = (str(file), info.st_ino, info.st_mtime_ns, info.st_size)
    with _lock:
        if _cache is None or _cache[0] != state:
            _cache = (state, _load(file, info.st_mode))
        return _cache[1]


def _numbers(db, item_id):
    """The numbers of a set, each with its version: its born number, those of sets merged into it (chains too), and its confirmed BrickLink numbers.
    Empty for anything but a set. Two small queries of its own, not `lookup.item_links`: that one also reads the colours, and this runs on every set page."""
    stores = ['main'] + (['catalogue'] if has_catalogue(db) else [])
    items = ' UNION ALL '.join(f"SELECT '{s}' AS store, kind, born_key FROM {s}.item WHERE id=:i" for s in stores)
    row = db.execute(items + ' ORDER BY store DESC', {'i': item_id}).fetchone()          # the collection's row first
    if row is None or row['kind'] != 'set':
        return set()
    marks = ','.join('?' * len(identity.CONFIRMED))
    if row['store'] == 'main':
        sql = f"""WITH RECURSIVE merged(id, born_key) AS (
                      SELECT id, born_key FROM main.item WHERE id=?
                      UNION
                      SELECT i.id, i.born_key FROM main.item i JOIN merged m ON i.merged_into=m.id
                  )
                  SELECT born_key FROM merged
                  UNION
                  SELECT provider_key FROM main.item_link WHERE item_id=? AND provider='bricklink' AND provider_kind='S'
                  AND status IN ({marks})"""
        return {r[0] for r in db.execute(sql, (item_id, item_id, *identity.CONFIRMED))} - {None}
    links = db.execute(f"""SELECT provider_key FROM {row['store']}.item_link WHERE item_id=? AND provider='bricklink' AND provider_kind='S'
                           AND status IN ({marks})""", (item_id, *identity.CONFIRMED))
    return {row['born_key'], *(link['provider_key'] for link in links)} - {None}


def _live_sets(db, ids):
    """The sorted live ids of sets among `ids`; a merged item is followed to its live row."""
    live = set()
    for item_id in ids:
        target = lookup.live_id(db, item_id)
        if target is None:
            continue
        row = lookup.item_row(db, target[0])
        if row is not None and row[1]['kind'] == 'set':
            live.add(target[0])
    return sorted(live)


def sets_of(db, number):
    """The sorted live ids of the sets `number` stands for. An own (born) number wins over a BrickLink link to it."""
    stores = ['main'] + (['catalogue'] if has_catalogue(db) else [])
    found = set()
    for store in stores:
        found.update(r[0] for r in db.execute(
            f"SELECT id FROM {store}.item WHERE born_provider='rebrickable' AND born_namespace='sets' AND born_key=?", (number,)))
        if store == 'main':
            found.update(r[0] for r in db.execute(
                "SELECT id FROM main.item WHERE born_provider='bricklink' AND born_namespace='S' AND born_key=?", (number,)))
    live = _live_sets(db, found)
    if live:
        return live
    found = set()
    marks = ','.join('?' * len(identity.CONFIRMED))
    for store in stores:
        owned = '' if store == 'main' else 'AND item_id NOT IN (SELECT id FROM main.item)'
        found.update(r[0] for r in db.execute(f"""SELECT item_id FROM {store}.item_link WHERE provider='bricklink' AND provider_kind='S'
                                                  AND provider_key=? AND status IN ({marks}) {owned}""", (number, *identity.CONFIRMED)))
    return _live_sets(db, found)


def facts_for(db, item_id):
    """`[{text, source, date}]` of an item in the order of the file; None without a file that can be read. Only a set has facts."""
    facts = stored()
    if facts is None:
        return None
    numbers = [number for number in _numbers(db, item_id) if number in facts and sets_of(db, number) == [item_id]]
    found = sorted((fact for number in numbers for fact in facts[number]), key=lambda f: f['line'])
    seen, out = set(), []
    for fact in found:
        if fact['text'] not in seen:
            seen.add(fact['text'])
            out.append({'text': fact['text'], 'source': fact['source'], 'date': fact['date']})
    return out
