"""The word index of the parts (`part_search.db`, derived from the catalogue and the LDraw library) and the search over it.

The file holds, for every term, the set of parts that have it as one big int, so that AND, OR and counting take microseconds. A part's bit
is its place by popularity, so the lowest bit of any set is its best known part. The one rule of the search, which the reading of a query
serves throughout: typing more never raises the count, except where no part has every word."""
from array import array
from collections import defaultdict
from contextlib import closing
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import itertools
import json
import logging
import math
import operator
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import threading
import time
import unicodedata

from ..store4 import ldraw_library, swap
from ..store4.cli import Paths
from ..store4.errors import BuildBusy
from ..store4.sizekey import NUM, key_of
from .connect import catalogue_path
from .read_only import read_only

logger = logging.getLogger(__name__)

INDEX_VERSION = '4'
INDEX_NAME = 'part_search.db'
SYNONYMS = Path(__file__).with_name('part_synonyms.csv')
WORD_FIELDS = ('name', 'category', 'synonyms', 'keywords', 'sizeword')
PREFIX_FIELDS = (*WORD_FIELDS, 'number')
LETTER_FIELDS = ('name', 'category', 'synonyms', 'keywords', 'number')
PREFIX_OVER = 64                  # a prefix with more terms than this has its set stored
MAX_QUERY = 200                   # a longer search text is cut before it is read
MAX_WORDS = 20                    # at most this many pieces of a query are read
RETRY_SECONDS = 3600
BUSY_SECONDS = 60
NEAR_BELOW = 10                   # with fewer hits than this, parts that lack a word are offered too
NEAR_LIMIT = 20
CONNECTING = frozenset(
    'a all an any around at few for from has in is it joins kind lego like looks of on or part parts piece pieces some that the thing things this '
    'tightly to with'.split()
)
# People judge size differently from the part names, so these words only put the parts that have them first and leave out none.
SIZE_WORDS = frozenset('small little tiny mini short big large huge long tall'.split())
# The words that leave out nothing. "without" is one only when nothing but such words follows it: "plate without studs" keeps its meaning.
_FILLERS = CONNECTING | SIZE_WORDS | {'without'}
_ALPHABET = 'abcdefghijklmnopqrstuvwxyz'
_EDIT_BATCH = 500
_DOC_BATCH = 500
# Words that begin a colour name and also describe a shape in part names. Looked at by hand in the catalogue of 2026-11, as part names carry
# colour descriptions too and so no rule can tell the two apart. A colour name that is one of these words alone is read as a normal word.
SHAPE_WORDS = frozenset({'coral', 'metal', 'light', 'flat', 'medium', 'no', 'two', 'very', 'sky', 'royal', 'earth', 'vintage', 'ho', 'duplo',
                         'clikits', 'fabuland', 'modulex'})
NOT_KEYWORDS = frozenset({'set', 'sets', 'bricklink', 'rebrickable', 'brickowl', 'brickset', 'lego', 'element', 'design'})
_END = '\U0010ffff'
_RUN = re.compile(rf'(?<![a-z0-9])(?:{NUM}\s*x(?![a-z])|x(?![a-z]))(?:\s*{NUM}\s*x(?![a-z]))*(?:\s*{NUM})?')
_WORD = re.compile('[a-z0-9]+')
_GLUED = re.compile(r'(?<![a-z0-9])\d+(?:[./]\d+)?(?:\s*x\s*\d+(?:[./]\d+)?)+')
_MOULD = re.compile(r'(\d+)[a-z]\d?')
_LETTER = re.compile('[a-z]')


def index_path(path):
    return Path(path).resolve().with_name(INDEX_NAME)


# --- words and sizes ----------------------------------------------------------------------------------------

def _fold(text):
    out = []
    for c in (text or '').lower():
        folded = unicodedata.normalize('NFKD', c)
        if '\u2044' in folded:
            if out and out[-1].isdigit():
                out.append(' ')
            folded = folded.replace('\u2044', '/')
        out.extend(ch for ch in folded if not unicodedata.combining(ch))
    return ''.join(out)


def _normalise(text):
    """One writing for the index and the query: accents folded, `x` between numbers set apart, apostrophes gone."""
    text = _fold(text).replace('×', 'x')
    text = re.sub(r'(?<=\d)(\s*)\*', r'\1x', text)
    text = re.sub(r'\*(?=\s*\d)', 'x', text)
    text = _GLUED.sub(lambda m: re.sub(r'\s*x\s*', ' x ', m[0]), text)
    text = re.sub("['’‘`]", '', text)
    return re.sub(r'(?<![a-z0-9])grey', 'gray', text)


def words(text):
    return _WORD.findall(_normalise(text))


def forms(token):
    """The forms a token is stored under, so that singular and plural find each other while being typed."""
    out = {token}
    if len(token) >= 4 and token.endswith('s') and not token.endswith('ss'):
        out.add(token[:-1])
    if token.endswith('ies'):
        out.add(token[:-3] + 'y')
    if len(token) > 1 and token.endswith('y') and token[-2] in 'bcdfghjklmnpqrstvwxz':
        out.add(token[:-1] + 'ie')
    if token.endswith(('x', 'ch', 'sh', 'ss', 'z')):
        out.add(token + 'e')
    if token.endswith(('xes', 'ches', 'shes', 'sses', 'zes')):
        out.add(token[:-2])
    out.discard('')
    return out


def stem(word):
    return word[:-1] if len(word) >= 4 and word.endswith('s') and not word.endswith('ss') else word


def _value(text):
    key = key_of([text])
    return None if key is None else float(key)


def _decimal(value, places):
    return format(value, f'.{places}f').rstrip('0').rstrip('.')


@lru_cache(maxsize=4096)
def _number_forms(value):
    """Every written form of a size number: 1.33333 is also "1.333333", "1 1/3" and "4/3"."""
    out = {str(int(value)) if value == int(value) else format(value, 'g')}
    for d in (2, 3, 4, 5, 8, 16):
        n = round(value * d)
        if abs(value - n / d) < 0.0005 and n % d and math.gcd(n, d) == 1:
            whole, rest = divmod(n, d)
            out |= {f'{n}/{d}', _decimal(n / d, 6)}
            if whole:
                out.add(f'{whole} {rest}/{d}')
    return frozenset(out)


def _take(values, text):
    """Remove the number written as `text` from `values`; False when it is not among them."""
    wanted = _value(text)
    if wanted is None:
        return False
    for i, value in enumerate(values):
        if abs(value - wanted) < 0.005:
            del values[i]
            return True
    return False


def _is_exactly(values, texts):
    rest = list(values)
    return all(_take(rest, t) for t in texts) and not rest


# --- the sets of documents --------------------------------------------------------------------------------------

def _bitmap(docs):
    data = bytearray(max(docs, default=-1) // 8 + 1)
    for d in docs:
        data[d >> 3] |= 1 << (d & 7)
    return bytes(data)


def _pack(docs):
    """A set of documents as a blob: the bitmap, or the list of numbers when that is shorter."""
    docs = sorted(set(docs))
    size = docs[-1] // 8 + 1 if docs else 0
    if 4 * len(docs) < size:
        numbers = array('I', docs)
        if sys.byteorder == 'big':
            numbers.byteswap()
        return b'\x01' + numbers.tobytes()
    return b'\x00' + _bitmap(docs)


def _unpack(blob):
    if blob[0] == 0:
        return int.from_bytes(blob[1:], 'little')
    numbers = array('I')
    numbers.frombytes(blob[1:])
    if sys.byteorder == 'big':
        numbers.byteswap()
    return int.from_bytes(_bitmap(numbers), 'little')


def _bits(value, skip, take):
    """`take` document numbers of a set after the first `skip`, passing over whole slices by their count."""
    data = value.to_bytes((value.bit_length() + 7) // 8, 'little')
    out = []
    for at in range(0, len(data), 512):
        if len(out) >= take:
            break
        chunk = data[at:at + 512]
        count = int.from_bytes(chunk, 'little').bit_count()
        if skip >= count:
            skip -= count
            continue
        for n, byte in enumerate(chunk):
            while byte and len(out) < take:
                low = byte & -byte
                byte ^= low
                if skip:
                    skip -= 1
                else:
                    out.append((at + n) * 8 + low.bit_length() - 1)
    return out


# --- what goes into the index --------------------------------------------------------------------------------------

def is_variant(relation_types, category):
    """The one rule for prints and stickers. `relation_types`: the rel_types in which the part is a child."""
    return bool({'P', 'T'} & set(relation_types)) or category == 'Stickers'


def _base(item, parents, numbers):
    """The root above `item` along its print and pattern parents (the smallest number first), or None; a circle ends the walk."""
    seen, at = {item}, item
    while True:
        options = [p for p in parents.get(at, ()) if p not in seen]
        if not options:
            break
        at = min(options, key=lambda p: (numbers.get(p, ''), p))
        seen.add(at)
    return None if at == item else at


def _root(item, parents, numbers):
    """The base of a variant: `_base`, except that a walk ending in a circle (a part that still has parents) has no base."""
    root = _base(item, parents, numbers)
    return None if root is None or parents.get(root) else root


@dataclass(frozen=True)
class _Rule:
    index: int
    words: tuple
    when: tuple
    unless: tuple


class _RuleIndex:
    """Compiled synonym rules, indexed by one required word per alternative."""
    __slots__ = ('rules', 'by_word', 'by_start')

    def __init__(self, rules, by_word, by_start):
        self.rules = rules
        self.by_word = by_word
        self.by_start = by_start

    def __len__(self):
        return len(self.rules)


@lru_cache(maxsize=512)
def _category_words(category):
    raw = tuple(words(category))
    stemmed = tuple(stem(w) for w in raw)
    return raw, stemmed, frozenset(stemmed)


def _parse_condition(text, path, line_no, column):
    raw = text.strip()
    anchored = raw.startswith('^')
    if anchored:
        raw = raw[1:]
    tokens = tuple(stem(w) for w in words(raw))
    if not tokens:
        raise ValueError(f'{path}:{line_no}: empty {column} phrase')
    return anchored, tokens


def _parse_when(raw, path, line_no):
    if not raw.strip():
        return ()
    alts = []
    for alt_text in raw.split('|'):
        alt_text = alt_text.strip()
        if not alt_text:
            raise ValueError(f'{path}:{line_no}: empty when alternative')
        alts.append(tuple(_parse_condition(part, path, line_no, 'when') for part in alt_text.split('+')))
    return tuple(alts)


def _parse_unless(raw, path, line_no):
    if not raw.strip():
        return ()
    return tuple(_parse_condition(part, path, line_no, 'unless') for part in raw.split('|'))


def _index_rule(rule, by_word, by_start):
    seen_word, seen_start = set(), set()
    for alt in rule.when:
        anchored = next((tokens[0] for is_anch, tokens in alt if is_anch), None)
        if anchored is not None:
            if anchored not in seen_start:
                by_start[anchored].append(rule)
                seen_start.add(anchored)
            continue
        token = max((t for _, tokens in alt for t in tokens), key=len)
        if token not in seen_word:
            by_word[token].append(rule)
            seen_word.add(token)


def read_synonyms(path):
    """Read and compile synonym rules from `path`; a missing or header-only file gives `()`."""
    path = Path(path)
    if not path.is_file():
        return ()
    rules, by_word, by_start = [], defaultdict(list), defaultdict(list)
    with open(path, encoding='utf-8-sig', newline='') as f:
        reader = csv.reader(f)
        next(reader, None)
        for row in reader:
            line_no = reader.line_num
            if not row or not any(cell.strip() for cell in row):
                continue
            words_raw = row[0] if len(row) > 0 else ''
            when_raw = row[1] if len(row) > 1 else ''
            unless_raw = row[2] if len(row) > 2 else ''
            phrases = tuple(p.strip() for p in words_raw.split(';') if p.strip())
            if not phrases:
                raise ValueError(f'{path}:{line_no}: synonym rule has no words')
            when = _parse_when(when_raw, path, line_no)
            if not when:
                raise ValueError(f'{path}:{line_no}: synonym rule has no when')
            unless = _parse_unless(unless_raw, path, line_no)
            rule = _Rule(index=len(rules), words=phrases, when=when, unless=unless)
            rules.append(rule)
            _index_rule(rule, by_word, by_start)
    if not rules:
        return ()
    return _RuleIndex(tuple(rules), {k: tuple(v) for k, v in by_word.items()}, {k: tuple(v) for k, v in by_start.items()})


def _contains_seq(haystack, needle):
    n = len(needle)
    first = needle[0]
    limit = len(haystack) - n + 1
    idx = 0
    while idx < limit:
        try:
            pos = haystack.index(first, idx)
        except ValueError:
            return False
        if pos >= limit:
            return False
        if haystack[pos:pos + n] == needle:
            return True
        idx = pos + 1
    return False


def _phrase_matches(anchored, tokens, name_tokens, cat_tokens, name_set, cat_set):
    n = len(tokens)
    if anchored:
        return len(name_tokens) >= n and name_tokens[:n] == tokens
    first = tokens[0]
    if n == 1:
        return first in name_set or first in cat_set
    return ((first in name_set and _contains_seq(name_tokens, tokens))
            or (first in cat_set and _contains_seq(cat_tokens, tokens)))


def _rule_matches(rule, name_tokens, cat_tokens, name_set, cat_set):
    if not any(all(_phrase_matches(a, t, name_tokens, cat_tokens, name_set, cat_set) for a, t in alt) for alt in rule.when):
        return False
    return not any(_phrase_matches(a, t, name_tokens, cat_tokens, name_set, cat_set) for a, t in rule.unless)


def synonym_phrases(name, category, rows):
    """The other words for a part, from the compiled synonym rules, without doubles and in file order."""
    if not rows:
        return ()
    name_tokens = tuple(stem(w) for w in words(name))
    name_set = frozenset(name_tokens)
    _, cat_tokens, cat_set = _category_words(category or '')
    matched = {}
    if name_tokens:
        for rule in rows.by_start.get(name_tokens[0], ()):
            if rule.index not in matched and _rule_matches(rule, name_tokens, cat_tokens, name_set, cat_set):
                matched[rule.index] = rule
    by_word = rows.by_word
    for word in name_set:
        for rule in by_word.get(word, ()):
            if rule.index not in matched and _rule_matches(rule, name_tokens, cat_tokens, name_set, cat_set):
                matched[rule.index] = rule
    for word in cat_set:
        if word in name_set:
            continue
        for rule in by_word.get(word, ()):
            if rule.index not in matched and _rule_matches(rule, name_tokens, cat_tokens, name_set, cat_set):
                matched[rule.index] = rule
    if not matched:
        return ()
    out, seen = [], set()
    for index in sorted(matched):
        for phrase in matched[index].words:
            if phrase not in seen:
                seen.add(phrase)
                out.append(phrase)
    return tuple(out)


def _synonym_hash(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except FileNotFoundError:
        return 'none'


def keep_keyword(entry):
    """False for a keyword that is only a reference (a set, an element or a shop number), which would answer number searches wrongly."""
    tokens = entry.lower().split()
    if not tokens or tokens[0] in NOT_KEYWORDS and re.search(r'\d', entry):
        return False
    return not (len(tokens) == 1 and re.fullmatch(r'\d[\w.-]*|x\d+\w*', tokens[0]))


def read_keywords(ldraw_dir):
    """(LDraw id, entries) for every part file of the library that has keywords in its header."""
    folder = Path(ldraw_dir) / 'ldraw' / 'parts'
    if not folder.is_dir():
        folder = Path(ldraw_dir) / 'parts'
    for file in sorted(folder.glob('*.dat')):
        entries = []
        with open(file, encoding='utf-8', errors='replace') as f:
            for line in f:
                line = line.strip()
                if re.match('[1-5] ', line):
                    break
                if line.startswith('0 !KEYWORDS '):
                    entries += [e.strip() for e in line[12:].split(',') if e.strip()]
        if entries:
            yield file.stem.lower(), entries


def _connect_catalogue(catalogue):
    return sqlite3.connect(Path(catalogue).resolve().as_uri() + '?mode=ro', uri=True)


_ITEMS = '''SELECT i.id, i.born_key, i.name, i.category_id, c.name, i.size_key, i.retired_at FROM item i
            LEFT JOIN part_category c ON c.id=i.category_id WHERE i.kind='part' ORDER BY i.id'''


def _stamp(items, release, synonym_hash):
    digest = hashlib.sha256(json.dumps([INDEX_VERSION, release or 'none', synonym_hash]).encode())
    for item_id, number, name, _category_id, category, _size_key, retired in items:
        if retired is None:
            digest.update(json.dumps([item_id, number, name, category]).encode())
    return digest.hexdigest()


def stamp(catalogue, release, synonyms):
    """What the index depends on; BrickLink links are left out so that loading a list does not rebuild it."""
    with closing(_connect_catalogue(catalogue)) as db:
        items = db.execute(_ITEMS).fetchall()
    return _stamp(items, release, _synonym_hash(synonyms))


def _identity(path):
    try:
        s = os.stat(path)
    except OSError:
        return None
    return [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns]


def _source(catalogue, release, synonym_hash):
    return json.dumps([_identity(catalogue), release, synonym_hash])


def _read_catalogue(catalogue):
    """Everything the build needs, in memory, so that no lock is held while the index is computed."""
    with closing(_connect_catalogue(catalogue)) as db:
        data = dict(
            items=db.execute(_ITEMS).fetchall(),
            popularity=dict(db.execute('SELECT item_id, count(DISTINCT inventory_id) FROM inventory_part GROUP BY item_id')),
            relations=db.execute('SELECT rel_type, child_item_id, parent_item_id FROM part_relationship').fetchall(),
            colours=db.execute('SELECT id, name FROM color WHERE retired_at IS NULL ORDER BY id').fetchall(),
            used=db.execute('SELECT item_id, color_id FROM inventory_part UNION SELECT item_id, color_id FROM element').fetchall(),
            links=db.execute("SELECT item_id, provider_key FROM item_link WHERE provider='bricklink' AND provider_kind='P' "
                             "AND status!='to_check'").fetchall())
        try:
            data['ldraw'] = db.execute('SELECT ldraw_id, item_id FROM ldraw_part').fetchall()
        except sqlite3.OperationalError:
            data['ldraw'] = []                                  # an older catalogue file has no such table
    return data


def _keywords(ldraw, mapping):
    """({item id: keyword entries}, did the library have any keywords, did reading fail)."""
    by_ldraw = defaultdict(list)
    for ldraw_id, item_id in mapping:
        by_ldraw[ldraw_id].append(item_id)
    out, found = defaultdict(list), False
    if ldraw is None:
        return out, found, False
    try:
        for ldraw_id, entries in read_keywords(ldraw['dir']):
            found = True
            kept = [e for e in entries if keep_keyword(e)]
            for item_id in by_ldraw.get(ldraw_id, ()):
                out[item_id] += kept
    except OSError:
        logger.warning('The LDraw library cannot be read; the part search has no keywords', exc_info=True)
        return defaultdict(list), False, True
    return out, found, False


def _number_terms(number):
    tokens = _WORD.findall(_fold(number))
    out = {*tokens, ''.join(tokens)}
    out |= {m[1] for m in map(_MOULD.fullmatch, out) if m}
    out.discard('')
    return out


def _colour_tables(colours):
    """(colour names as token tuples with their ids, the names left out as they are a shape word)."""
    full, left_out = defaultdict(list), []
    for colour_id, name in colours:
        if name.startswith('['):
            continue
        tokens = tuple(words(name))
        if not tokens or any(re.search(r'\d', t) for t in tokens):
            continue
        if len(tokens) == 1 and tokens[0] in SHAPE_WORDS:
            left_out.append(name)
        else:
            full[tokens].append((colour_id, name))
    return full, left_out


def _is_spell_word(token):
    return len(token) >= 4 and token.isascii() and token.isalpha()


def _edits1(word):
    """Every lowercase word one edit away (deleted, swapped, changed or added letter), with at least four letters."""
    splits = [(word[:i], word[i:]) for i in range(len(word) + 1)]
    out = set()
    for left, right in splits:
        if right:
            out.add(left + right[1:])
            out.update(left + c + right[1:] for c in _ALPHABET)
        if len(right) > 1 and right[0] != right[1]:
            out.add(left + right[1] + right[0] + right[2:])
        out.update(left + c + right for c in _ALPHABET)
    out.discard(word)
    return [w for w in out if len(w) >= 4]


def _index(data, ldraw, synonym_rows, full=None):
    """(the rows of `part`, {(field, term): documents}, did the library have keywords, did reading keywords fail, the rows of `word`)."""
    if full is None:
        full, _ = _colour_tables(data['colours'])
    everything = {r[0]: r for r in data['items']}
    numbers = {item_id: r[1] for item_id, r in everything.items()}
    alive = sorted((r for r in data['items'] if r[6] is None), key=lambda r: (-data['popularity'].get(r[0], 0), r[1], r[0]))
    live = {r[0] for r in alive}
    types, parents = defaultdict(set), defaultdict(list)
    for rel_type, child, parent in data['relations']:
        types[child].add(rel_type)
        if rel_type in ('P', 'T') and child in live and parent in live:
            parents[child].append(parent)
    variants = {r[0] for r in alive if is_variant(types.get(r[0], ()), r[4])}
    real = {colour_id for colour_id, name in data['colours'] if not name.startswith('[')}
    colours = defaultdict(set)
    for item_id, colour_id in data['used']:
        if colour_id in real:
            colours[item_id].add(colour_id)
    links = defaultdict(list)
    for item_id, key in data['links']:
        links[item_id].append(key)
    keywords, has_keywords, keywords_failed = _keywords(ldraw, data['ldraw'])

    parts, terms = [], defaultdict(list)
    word_parts, word_rank = defaultdict(int), {}
    for doc, (item_id, number, name, category_id, category, size_key, _retired) in enumerate(alive):
        variant = item_id in variants
        base = _root(item_id, parents, numbers) if variant else None
        if base in variants:
            base = None
        shelf = everything[base] if base is not None else everything[item_id]
        parts.append((doc, item_id, number, name, category_id, category, size_key, int(variant), base, shelf[3], shelf[5], len(colours[item_id])))
        phrases = synonym_phrases(name, category, synonym_rows)
        name_tokens = words(name)
        cat_tokens = _category_words(category or '')[0]
        syn_tokens = [t for phrase in phrases for t in words(phrase)]
        kw_tokens = [t for entry in keywords.get(item_id, ()) for t in words(entry)]
        primary = {t for t in itertools.chain(name_tokens, cat_tokens, syn_tokens) if _is_spell_word(t)}
        for token in primary:
            word_rank[token] = 0
            word_parts[token] += 1
        if kw_tokens:
            for token in {t for t in kw_tokens if _is_spell_word(t)} - primary:
                if token not in word_rank:
                    word_rank[token] = 1
                word_parts[token] += 1
        found = {
            'name': {f for t in name_tokens for f in forms(t)},
            'category': {f for t in cat_tokens for f in forms(t)},
            'synonyms': {f for t in syn_tokens for f in forms(t)},
            'keywords': {f for t in kw_tokens for f in forms(t)},
            'number': {t for n in (number, *links.get(item_id, ())) for t in _number_terms(n)},
            'sizeword': set(),
            'colour': {str(c) for c in colours[item_id]},
            'size': {size_key or ''},
            'shelf_category': {str(shelf[3])},
            'shelf_size': {shelf[5] or ''},
            'flag': {'variant'} if variant else set(),
        }
        if size_key:
            found['sizeword'] = {'x', *(t for v in size_key.split('x') for f in _number_forms(float(v)) for t in _WORD.findall(f))}
        for field, values in found.items():
            for term in values:
                terms[field, term].append(doc)
    colour_cids = defaultdict(set)
    for tokens, entries in full.items():
        for token in tokens:
            if _is_spell_word(token):
                for cid, _ in entries:
                    colour_cids[token].add(cid)
    for token, cids in colour_cids.items():
        word_rank[token] = 0
        docs = set()
        for cid in cids:
            docs.update(terms.get(('colour', str(cid)), ()))
        word_parts[token] = max(word_parts.get(token, 0), len(docs))
    word_rows = [(word, word_parts[word], rank) for word, rank in word_rank.items() if word_parts[word] > 0]
    return parts, terms, has_keywords, keywords_failed, word_rows


def _prefix_rows(terms):
    """The stored sets of the short prefixes that have many terms, and of the short digit prefixes of terms with a letter."""
    groups, letters = defaultdict(list), defaultdict(list)
    for field, term in terms:
        if field in PREFIX_FIELDS:
            for n in range(1, min(len(term), 4) + 1):
                groups[field, term[:n]].append(term)
        if field in LETTER_FIELDS and _LETTER.search(term):
            for n in range(1, min(len(term), 3) + 1):
                prefix = term[:n]
                if not (prefix.isascii() and prefix.isdigit()):
                    break
                letters[field, prefix].append(term)
    for (field, prefix), members in groups.items():
        if len(members) > PREFIX_OVER:
            yield field + '*', prefix, _pack(set().union(*(terms[field, t] for t in members)))
    for (field, prefix), members in letters.items():
        yield field + '#', prefix, _pack(set().union(*(terms[field, t] for t in members)))


def _write(new, meta, parts, terms, word_rows):
    with closing(sqlite3.connect(new, isolation_level=None)) as db:
        db.execute('PRAGMA journal_mode=OFF')
        db.execute('PRAGMA synchronous=OFF')
        db.execute('BEGIN')
        db.execute('CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT)')
        db.execute('CREATE TABLE part(doc INTEGER PRIMARY KEY, item_id INTEGER UNIQUE, number TEXT, name TEXT, category_id INTEGER, category TEXT, '
                   'size_key TEXT, variant INTEGER, base_item_id INTEGER, shelf_category_id INTEGER, shelf_size TEXT, colours INTEGER)')
        db.execute('CREATE TABLE term(field TEXT, term TEXT, docs BLOB, PRIMARY KEY(field, term)) WITHOUT ROWID')
        db.execute('CREATE TABLE word(word TEXT PRIMARY KEY, parts INTEGER NOT NULL, rank INTEGER NOT NULL) WITHOUT ROWID')
        db.executemany('INSERT INTO meta VALUES(?,?)', meta.items())
        db.executemany('INSERT INTO part VALUES(?,?,?,?,?,?,?,?,?,?,?,?)', parts)
        db.executemany('INSERT INTO term VALUES(?,?,?)', ((field, term, _pack(docs)) for (field, term), docs in terms.items()))
        db.executemany('INSERT INTO term VALUES(?,?,?)', _prefix_rows(terms))
        db.executemany('INSERT INTO word VALUES(?,?,?)', word_rows)
        db.execute('CREATE INDEX part_shelf ON part(shelf_category_id, shelf_size, variant)')
        db.execute('CREATE INDEX part_base ON part(base_item_id) WHERE variant=1 AND base_item_id IS NOT NULL')
        db.execute('COMMIT')


def build(catalogue, target, *, ldraw=None, synonyms=SYNONYMS, say=None):
    """Make the index at `target` anew and swap it in; on an error the old one stays. `ldraw`: the library's release dict or None."""
    started = time.monotonic()
    target = Path(target)
    with swap.build_lock(target):
        release = ldraw['release'] if ldraw else None
        synonym_hash = _synonym_hash(synonyms)
        source = _source(catalogue, release, synonym_hash)            # before reading: a change during the read is seen next time
        data = _read_catalogue(catalogue)
        full, left_out = _colour_tables(data['colours'])
        parts, terms, has_keywords, keywords_failed, word_rows = _index(data, ldraw, read_synonyms(synonyms), full)
        meta = dict(version=INDEX_VERSION, stamp=_stamp(data['items'], release, synonym_hash), source=source,
                    built_at=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), seconds=f'{time.monotonic() - started:.1f}',
                    parts=str(len(parts)), keywords='1' if has_keywords else '0', again='1' if keywords_failed else '0',
                    left_out_colours=json.dumps(left_out),
                    colours=json.dumps([[i, name] for names in full.values() for i, name in names]))
        new = swap.new_path(target)
        swap.remove_new(new)
        try:
            _write(new, meta, parts, terms, word_rows)
            swap.publish(new, target, keep_previous=False)
        except BaseException:
            swap.remove_new(new)
            raise
    if say:
        say(f'Part search: {len(parts)} parts in {time.monotonic() - started:.1f} s')


# --- reading a query ------------------------------------------------------------------------------------------

@dataclass
class _Word:
    token: str
    typed: str


@dataclass
class _Run:
    """A size run. Only the last piece of a query is `final`: it may still grow."""
    done: tuple                  # numbers closed by an x
    last: str | None             # the number after the last x, if any
    typed: str
    word: str | None = None      # "x2" may also be a number of its own
    final: bool = False
    spaced: bool = False         # a separator follows: the last number is finished, a fraction may follow
    extra: str = ''              # ' 1/' of a half typed fraction, or the '.' or '/' just typed
    head: tuple = ()             # the other reading of an open end, where the last chunk is a word
    tail: tuple = ()
    letters: bool = False
    growing: bool = False


def _run_at(text, pos):
    """(the run that starts at `pos`, its end) or None."""
    match = _RUN.match(text, pos)
    if not match:
        return None
    end = match.end()
    if end < len(text) and text[end].isalnum():          # something is glued to the end: that last piece is a word
        end = text.rfind(' ', pos, end) + 1
        if end <= pos:
            return None
    piece = text[pos:end].strip()
    if 'x' not in piece:
        return None
    nums = [' '.join(n.split()) for n in re.findall(NUM, piece)]
    open_x = piece.endswith('x')
    run = _Run(done=tuple(nums if open_x else nums[:-1]), last=None if open_x else nums[-1], typed=piece,
               word=piece if re.fullmatch(r'x\d+', piece) else None)
    return run, pos + len(text[pos:end].rstrip())


def _finish(text, run, start, end):
    """Mark the run that ends the query, and keep its other reading."""
    rest = text[end:]
    run.final = True
    if re.fullmatch(r'\s+\d+/?', rest) and run.last and run.last.isdigit():
        run.extra = ' ' + rest.strip()
        run.typed = text[start:].strip()
    else:
        run.spaced = bool(rest)
        run.extra = rest if rest in ('.', '/') else ''
    if run.spaced:
        return
    cut = max(re.search(r'\S+$', text).start(), start)
    run.head = tuple(_lex(text[start:cut], final=False)[0])
    run.tail = tuple(words(text[cut:]))
    run.letters = not run.extra and not text[cut:].startswith('x')
    run.growing = text[-1].isalnum()


def _lex(text, final=True):
    """(the pieces of a normalised text, is its last piece still being typed)."""
    pieces, pos, last_run = [], 0, None
    while pos < len(text):
        found = _run_at(text, pos)
        if found:
            run, end = found
            last_run = (len(pieces), pos, end)
            pieces.append(run)
            pos = end
            continue
        match = _WORD.match(text, pos)
        if match:
            pieces.append(_Word(match[0], match[0]))
            pos = match.end()
        else:
            pos += 1
    if final and last_run:
        index, start, end = last_run
        rest = text[end:]
        partial = re.fullmatch(r'\s+\d+/?', rest) and pieces[index].last and pieces[index].last.isdigit()
        if partial or not _WORD.search(rest):
            del pieces[index + 1:]
            _finish(text, pieces[index], start, end)
    return pieces, bool(text) and text[-1].isalnum()


# --- the evaluation ---------------------------------------------------------------------------------------
# A value is (cum, zero): cum[i] holds the parts whose level is at most i + 1, zero those of level 0 (a number typed as such).
# Levels: 1 whole, 2 beginning in the name, 3 and 4 the category, 5 synonyms, 6 keywords, 7 number beginning, 8 colour beginning, 9 other.

def _levels(found):
    sets = [0] * 10
    for level, docs in found:
        sets[level] |= docs
    return list(itertools.accumulate(sets, operator.or_))[1:], sets[0]


def _or(a, b):
    return [x | y for x, y in zip(a[0], b[0])], a[1] | b[1]


def _and(a, b):
    cum = [x & y for x, y in zip(a[0], b[0])]
    return cum, (a[1] | b[1]) & cum[-1]


def _without(a, docs):
    return [x & ~docs for x in a[0]], a[1] & ~docs


class _Reading:
    """One query against one open index."""

    def __init__(self, db, info, colour):
        self.db, self.info, self.colour = db, info, colour
        self.cache = {}

    def exact(self, field, term):
        key = (field, term)
        if key not in self.cache:
            row = self.db.execute('SELECT docs FROM term WHERE field=? AND term=?', key).fetchone()
            self.cache[key] = _unpack(row[0]) if row else 0
        return self.cache[key]

    def scan(self, field, prefix, keep):
        docs = 0
        for term, blob in self.db.execute('SELECT term, docs FROM term WHERE field=? AND term>=? AND term<?', (field, prefix, prefix + _END)):
            if keep(term):
                docs |= _unpack(blob)
        return docs

    def prefix(self, field, prefix, *, without_exact=False):
        key = (field + '?', prefix, without_exact)
        if key not in self.cache:
            row = None
            if len(prefix) <= 4 and not without_exact:
                row = self.db.execute('SELECT docs FROM term WHERE field=? AND term=?', (field + '*', prefix)).fetchone()
            self.cache[key] = _unpack(row[0]) if row else self.scan(field, prefix, lambda t: not (without_exact and t == prefix))
        return self.cache[key]

    # --- colours
    def one_word_colour(self, word):
        return (word,) in self.info['full']

    def colour_docs(self, names):
        """The parts in any of the colour names; with the colour switched off, every part when there is such a name."""
        key = ('colour_docs', tuple(names))
        if key not in self.cache:
            if not names:
                docs = 0
            elif not self.colour:
                docs = self.info['all']
            else:
                docs = 0
                for tokens in names:
                    for colour_id, _ in self.info['full'][tokens]:
                        docs |= self.exact('colour', str(colour_id))
            self.cache[key] = docs
        return self.cache[key]

    def begins(self, phrase):
        """The colour names that start with the whole words of `phrase`."""
        return list(self.info['by_prefix'].get(phrase, ()))

    def growing_names(self, phrase):
        """The colour names that start with `phrase`, its last word taken as a beginning."""
        m, last = len(phrase), _alternatives(phrase[-1])
        return [t for t in self.info['by_lead'].get(phrase[:-1], ()) if t[m - 1].startswith(last)]

    # --- elements
    def term_of(self, word):
        """What a finished word is looked up as. The plural of a colour stays as typed, else it would add parts to the colour."""
        base = stem(word)
        return word if base != word and self.one_word_colour(base) else base

    def closed_word(self, word, *, number=True):
        """What a finished word finds: every part for a connecting or size word."""
        if word in CONNECTING or word in SIZE_WORDS:
            return _levels([(1, self.info['all'])])
        return self.real_word(word, number=number)

    def real_word(self, word, *, number=True):
        """The parts that really have the finished word."""
        key = ('real', word, number)
        if key not in self.cache:
            term = self.term_of(word)
            found = [(1, self.exact('name', term)), (3, self.exact('category', term)), (5, self.exact('synonyms', term)),
                     (6, self.exact('keywords', term)), (9, self.exact('sizeword', term))]
            if number:
                found.append((0 if re.search(r'\d', word) else 9, self.exact('number', word)))
            self.cache[key] = _levels(found)
        return self.cache[key]

    def size_words(self, pieces):
        """The parts that really have each size word of the pieces; a size word of a colour name is part of the colour."""
        tokens = dict.fromkeys(pieces[i].token for kind, i, _ in self.parse(pieces) if kind == 'all' and pieces[i].token in SIZE_WORDS)
        return [self.real_word(t)[0][-1] for t in tokens]

    def open_word(self, last):
        key = ('open', last)
        if key not in self.cache:
            if last in _FILLERS - SIZE_WORDS:                # the word ends the text, so "without" has nothing after it
                self.cache[key] = _levels([(1, self.info['all'])])
            else:
                colour = self.one_word_colour(last)          # then the word itself means the colour; only longer words count beside it
                found = [(9, self.info['all'])] if _may_fill(last) else []
                for typed in _alternatives(last):
                    without = colour and typed == last
                    if not without:
                        found += [(1, self.exact('name', typed)), (3, self.exact('category', typed)),
                                  (0 if re.search(r'\d', typed) else 9, self.exact('number', typed))]
                    for field, level in (('name', 2), ('category', 4), ('synonyms', 5), ('keywords', 6), ('number', 7), ('sizeword', 9)):
                        found.append((level, self.prefix(field, typed, without_exact=without)))
                base = self.term_of(last)
                if base != last:
                    found += [(1, self.exact('name', base)), (3, self.exact('category', base)), (5, self.exact('synonyms', base)),
                              (6, self.exact('keywords', base)), (9, self.exact('sizeword', base))]
                self.cache[key] = _levels(found)
        return self.cache[key]

    def letter_word(self, prefix):
        """The words that begin with `prefix` and have a letter: what a number at the end of a size may still turn into."""
        key = ('#', prefix)
        if key not in self.cache:
            fields = (('name', 2), ('category', 4), ('synonyms', 5), ('keywords', 6), ('number', 7))
            if len(prefix) <= 3 and prefix.isascii() and prefix.isdigit():
                found = [(level, self.exact(field + '#', prefix)) for field, level in fields]
            else:
                found = [(level, self.scan(field, prefix, _LETTER.search)) for field, level in fields]
            self.cache[key] = _levels(found)
        return self.cache[key]

    def size(self, run):
        """The parts whose size fits the run: exactly or by holding its numbers, depending on how far it was typed."""
        key = ('size', id(run))
        if key not in self.cache:
            numbers = run.done + ((run.last,) if run.last else ())
            exact, holding = 0, 0
            for size_key, values in self.info['keys']:
                if not run.final:
                    if len(numbers) >= 2:
                        fits = _is_exactly(values, numbers)
                    else:
                        rest = list(values)
                        fits = all(_take(rest, n) for n in numbers)
                else:
                    fits = _holds(values, run)
                if not fits:
                    continue
                if numbers and _is_exactly(values, numbers):
                    exact |= self.exact('size', size_key)
                else:
                    holding |= self.exact('size', size_key)
            value = _levels([(1, exact), (2, holding)])
            if run.word and (not run.final or run.spaced):
                value = _or(value, self.closed_word(run.word))
            self.cache[key] = value
        return self.cache[key]

    def _lookup_edits(self, word):
        """The known words one edit away, best first."""
        key = ('edits', word)
        if key not in self.cache:
            variants = _edits1(word)
            found = []
            for start in range(0, len(variants), _EDIT_BATCH):
                chunk = variants[start:start + _EDIT_BATCH]
                marks = ','.join('?' * len(chunk))
                sql = f'SELECT word, parts, rank FROM word WHERE word IN ({marks})'
                found += [(rank, -parts, candidate) for candidate, parts, rank in self.db.execute(sql, chunk)]
            self.cache[key] = [row[2] for row in sorted(found)]
        return self.cache[key]

    def suggest(self, word):
        """The candidates for a mistyped word, best first: those of `word`, then those of its stem."""
        yield from self._lookup_edits(word)
        base = stem(word)
        if base != word and len(base) >= 4:
            yield from self._lookup_edits(base)

    def _finds(self, word, scope):
        """Does the word find a part that may be shown? A word of a colour name finds the parts in that colour."""
        value = self.closed_word(word) if word in CONNECTING else self.real_word(word)
        if value[0][-1] & scope:
            return True
        return bool(self.colour_docs([t for t in self.info['full'] if word in t]) & scope)

    def _pick(self, pieces, i, token, growing, scope):
        """The word for the mistyped `token` at `i`: the first that fits the other words too, else the first that finds anything, else None."""
        accepted = list(itertools.islice((w for w in self.suggest(token) if self._finds(w, scope)), 6))
        if len(pieces) > 1:
            for word in accepted:
                if self.evaluate(pieces[:i] + [_Word(word, word)] + pieces[i + 1:], growing)[0][-1] & scope:
                    return word
        return accepted[0] if accepted else None

    def _correct(self, pieces, growing, scope):
        """(pieces with mistyped finished words replaced, [{'typed': ..., 'word': ...}] in text order)."""
        out, corrected = list(pieces), []
        limit = len(pieces) - 1 if growing else len(pieces)
        for i in range(limit):
            piece = out[i]
            if not isinstance(piece, _Word):
                continue
            token = piece.token
            if not (len(token) >= 5 and token.isascii() and token.isalpha()) or token in _FILLERS:
                continue
            if token in self.info['colour_words'] or self.closed_word(token)[0][-1]:
                continue
            word = self._pick(out, i, token, growing, scope)
            if word is not None and word != token:
                out[i] = _Word(word, word)
                corrected.append(dict(typed=piece.typed, word=word))
        return out, corrected

    # --- readings
    def parse(self, pieces, more=False):
        """(kind, first piece, how many) from the left, the longest colour name or beginning of one first. `more`: something that is not
        a filler word follows the pieces."""
        full, i = self.info['full'], 0
        while i < len(pieces):
            if isinstance(pieces[i], _Run):
                yield 'size', i, 1
                i += 1
                continue
            end = i
            while end < len(pieces) and isinstance(pieces[end], _Word):
                end += 1
            tokens = tuple(p.token for p in pieces[i:end])
            for k in range(len(tokens), 0, -1):
                phrase = tokens[:k]
                if phrase in full:
                    yield 'colour', i, k
                elif (k > 1 or phrase[0] not in SHAPE_WORDS) and self.begins(phrase):
                    yield 'start', i, k
                else:
                    continue
                break
            else:
                k = 1
                yield ('all' if _leaves_out_nothing(pieces, i, more) else 'word'), i, 1
            i += k

    def element(self, pieces, kind, i, k):
        """The value of one element that `parse` yields."""
        if kind == 'size':
            return self.size(pieces[i])
        if kind == 'all':
            return _levels([(1, self.info['all'])])
        phrase = tuple(p.token for p in pieces[i:i + k])
        if kind == 'colour':
            return _levels([(1, self.colour_docs([phrase]))])
        if kind == 'start':
            value = _levels([(8, self.colour_docs(self.begins(phrase)))])
            return _or(value, self.closed_word(phrase[0], number=False)) if k == 1 else value
        return self.closed_word(phrase[0])

    def closed(self, pieces, more=False):
        value = _levels([(1, self.info['all'])])
        for kind, i, k in self.parse(pieces, more):
            value = _and(value, self.element(pieces, kind, i, k))
        return value

    def tails(self, pieces):
        """(p, tokens) for every p from which the pieces are only words."""
        for p in range(len(pieces) - 1, -1, -1):
            if not isinstance(pieces[p], _Word):
                return
            yield p, tuple(w.token for w in pieces[p:])

    def phrase_colours(self, names, phrase):
        return _levels([(1, self.colour_docs([t for t in names if t == phrase])), (8, self.colour_docs([t for t in names if t != phrase]))])

    def open(self, before, last):
        """The text ends inside the word `last`."""
        names = self.growing_names((last,))
        value = _and(self.closed(before, not _may_fill(last)), _or(self.open_word(last), self.phrase_colours(names, (last,))))
        for p, phrase in self.tails(before):
            whole = (*phrase, last)
            names = self.growing_names(whole)
            if names:
                value = _or(value, _and(self.closed(before[:p], True), self.phrase_colours(names, whole)))
        return value

    def finished(self, pieces):
        """The text ends after a whole word, which may still be the middle of a colour name."""
        value = self.closed(pieces)
        for p, phrase in self.tails(pieces):
            names = self.begins(phrase)
            if names:
                value = _or(value, _and(self.closed(pieces[:p], True), self.phrase_colours(names, phrase)))
        return value

    def last_run(self, pieces):
        run, before = pieces[-1], pieces[:-1]
        value = _and(self.closed(before, True), self.size(run))
        if not run.tail:
            return value
        head = before + list(run.head)
        if run.letters:
            other = _and(self.closed(head + [_Word(t, t) for t in run.tail[:-1]], True), self.letter_word(run.tail[-1]))
        else:
            other = self.evaluate(head + [_Word(t, t) for t in run.tail], run.growing)
        return _or(value, other)

    def evaluate(self, pieces, growing):
        if not pieces:
            return _levels([(1, self.info['all'])])
        last = pieces[-1]
        if isinstance(last, _Run):
            return self.last_run(pieces) if last.final else self.closed(pieces)
        return self.open(pieces[:-1], last.token) if growing else self.finished(pieces)

    # --- near matches
    def elements(self, pieces, growing):
        """[(value, its pieces, is it an ordinary word)] in text order, connecting and size words left out."""
        before, end, more = pieces, [], False
        if growing and pieces and isinstance(pieces[-1], _Word):
            last, at, colours = pieces[-1].token, len(pieces) - 1, None
            for p, phrase in self.tails(pieces[:-1]):              # shortest first, so the longest one stays
                whole = (*phrase, last)
                names = self.growing_names(whole)
                if names:
                    at, colours = p, self.phrase_colours(names, whole)
            before = pieces[:at]
            more = bool(colours) or not _may_fill(last)
            if colours:
                end = [(colours, pieces[at:], False)]
            elif last not in _FILLERS:
                names = self.growing_names((last,))
                colour = self.one_word_colour(last) or len(last) > 1 and last not in SHAPE_WORDS and bool(names)
                value = _or(self.open_word(last), self.phrase_colours(names, (last,)))
                end = [(value, pieces[at:], not colour and not re.search(r'\d', last))]
        out = []
        for kind, i, k in self.parse(before, more):
            if kind != 'all':
                ordinary = kind == 'word' and not re.search(r'\d', before[i].token)
                out.append((self.element(before, kind, i, k), before[i:i + k], ordinary))
        return out + end

    def near(self, pieces, growing, scope, hits, preferred=()):
        """[(document, the typed words it lacks)]: the parts that lack one element, or two when none lacks one; best first."""
        elements = [(value, part, ordinary or not value[0][-1] & scope) for value, part, ordinary in self.elements(pieces, growing)]
        if len(elements) < 2:
            return []
        lacking = [_levels([(1, self.info['all'])]), _levels([]), _levels([])]        # parts that lack 0, 1 and 2 elements so far
        for value, _, droppable in elements:
            for d in (2, 1, 0):
                kept = _and(lacking[d], value)
                if d and droppable:
                    kept = _or(kept, _without(lacking[d - 1], value[0][-1]))
                lacking[d] = kept
        wanted = scope & ~hits
        found = lacking[1]
        if not found[0][-1] & wanted and len(elements) >= 3:
            found = lacking[2]
        return [(doc, [p.typed for value, part, droppable in elements if droppable and not value[0][-1] >> doc & 1 for p in part])
                for doc in _page(found, wanted, NEAR_LIMIT, 0, preferred)]


def _may_fill(word):
    """May the word being typed still become one that leaves out nothing?"""
    return any(f.startswith(word) for f in _FILLERS)


def _leaves_out_nothing(pieces, i, more):
    """Is the word at `i` a connecting or size word here? `more`: something that is not a filler word follows the pieces."""
    token = pieces[i].token
    if token in CONNECTING or token in SIZE_WORDS:
        return True
    return token == 'without' and not more and all(isinstance(p, _Word) and p.token in _FILLERS for p in pieces[i + 1:])


def _alternatives(last):
    """"gre" may become "grey", which is stored as "gray"."""
    return (last, 'gray') if last == 'gre' else (last,)


def _holds(values, run):
    """Does a size still fit the run that ends the text?"""
    rest = list(values)
    if not all(_take(rest, n) for n in run.done):
        return False
    if run.last is None:
        return bool(values)
    partial = run.extra.startswith(' ')
    wanted = _value(run.last)
    for value in rest:
        if not partial and wanted is not None and abs(value - wanted) < 0.005:
            return True
        for form in _number_forms(value):
            if partial:
                found = form.startswith(run.last + run.extra)
            elif run.spaced:
                found = form == run.last or form.startswith(run.last + ' ') or bool(run.extra) and form.startswith(run.last + run.extra)
            else:
                found = form.startswith(run.last)
            if found:
                return True
    return False


def _best(reading, pieces, growing, scope):
    """(value, the pieces used, the indexes of the pieces left out): as few as possible are left out, later ones first."""
    def evaluate(indexes):
        return reading.evaluate([pieces[i] for i in indexes], growing and indexes[-1] == len(pieces) - 1)

    value = reading.evaluate(pieces, growing)
    if not pieces or value[0][-1] & scope:
        return value, pieces, []
    keep = [i for i in range(len(pieces)) if evaluate([i])[0][-1] & scope]
    if not keep:
        return _levels([]), [], list(range(len(pieces)))
    rest = []
    if len(keep) <= 8:
        for drop in (d for k in range(len(keep)) for d in itertools.combinations(reversed(keep), k)):
            rest = [i for i in keep if i not in drop]
            value = evaluate(rest)
            if value[0][-1] & scope:
                break
    else:
        for i in keep:
            found = evaluate(rest + [i])
            if found[0][-1] & scope:
                rest, value = rest + [i], found
    return value, [pieces[i] for i in rest], [i for i in range(len(pieces)) if i not in rest]


# --- the search ---------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Node:
    """One node of the tree of part groups."""
    categories: tuple            # category ids
    size: str | None = None      # None: every size; '': parts without a size; else a size key


_cache = {}                      # index path -> (identity of the file, what is parsed from it)
_cache_lock = threading.Lock()


def _colour_lookups(full):
    """Lookups of colour names by whole-word prefix and by the leading words before a growing last word."""
    by_prefix, by_lead = defaultdict(list), defaultdict(list)
    for tokens in full:
        for k in range(len(tokens) + 1):
            by_prefix[tokens[:k]].append(tokens)
        for k in range(len(tokens)):
            by_lead[tokens[:k]].append(tokens)
    return {k: tuple(v) for k, v in by_prefix.items()}, {k: tuple(v) for k, v in by_lead.items()}


def _parse_info(db):
    meta = dict(db.execute('SELECT key, value FROM meta'))
    if meta.get('version') != INDEX_VERSION:
        return None
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='word'").fetchone():
        return None
    full = defaultdict(list)
    for colour_id, name in json.loads(meta['colours']):
        full[tuple(words(name))].append((colour_id, name))
    full = dict(full)
    by_prefix, by_lead = _colour_lookups(full)
    keys = [(key, [float(v) for v in key.split('x')]) for key, in db.execute("SELECT term FROM term WHERE field='size' AND term!=''")]
    row = db.execute("SELECT docs FROM term WHERE field='flag' AND term='variant'").fetchone()
    colour_words = frozenset(t for tokens in full for t in tokens)
    return dict(meta=meta, full=full, by_prefix=by_prefix, by_lead=by_lead, colour_words=colour_words, keys=keys,
                all=(1 << int(meta['parts'])) - 1, variants=_unpack(row[0]) if row else 0)


def _open(index_file):
    """(connection, parsed information) of a usable index, else None."""
    index_file = Path(index_file).resolve()
    db = None
    try:
        for _ in range(3):                               # the file may be swapped between the look and the opening
            before = _identity(index_file)
            if before is None:
                return None
            db = sqlite3.connect(index_file.as_uri() + '?mode=ro&immutable=1', uri=True)
            if _identity(index_file) == before:
                break
            db.close()
            db = None
        if db is None:
            return None
        with _cache_lock:
            cached = _cache.get(str(index_file))
        if cached and cached[0] == before:
            return db, cached[1]
        info = _parse_info(db)
        if info is None:
            db.close()
            return None
        with _cache_lock:
            _cache[str(index_file)] = (before, info)
        return db, info
    except (sqlite3.DatabaseError, KeyError, ValueError, TypeError, IndexError):
        logger.warning('The part search file cannot be read', exc_info=True)
        if db is not None:
            db.close()
        return None


def _meta(index_file):
    opened = _open(index_file)
    if opened is None:
        return None
    opened[0].close()
    return opened[1]['meta']


def _away():
    return 'unavailable' if read_only() else 'preparing'


def _empty(state):
    return dict(state=state, hits=[], total=0, missing=[], size=None, colour=None, colours=[], colour_start=None, hidden=0, hidden_all=0,
                keywords=False, left_out_colours=[], corrected=[], near=[])


def _page(value, scope, limit, offset, preferred=()):
    """The documents of one page: those in most of the `preferred` sets first, within that tier by tier."""
    cum, zero = value
    groups = [scope]                  # groups[n]: the parts that are in n of the preferred sets
    for wanted in preferred:
        groups = [same & ~wanted | fewer & wanted for same, fewer in zip([*groups, 0], [0, *groups])]
    seen, docs = 0, []
    for group, tier in itertools.product(reversed(groups), (zero, *cum)):
        tier &= group & ~seen
        seen |= tier
        count = tier.bit_count()
        if offset >= count:
            offset -= count
            continue
        docs += _bits(tier, offset, limit - len(docs))
        offset = 0
        if len(docs) >= limit:
            break
    return docs


def _rows(db, docs):
    """The parts of the documents, in their order."""
    rows = {}
    for at in range(0, len(docs), _DOC_BATCH):
        chunk = docs[at:at + _DOC_BATCH]
        marks = ','.join('?' * len(chunk))
        sql = f'SELECT doc, item_id, number, name, category, colours, variant FROM part WHERE doc IN ({marks})'
        rows.update((r[0], r) for r in db.execute(sql, chunk))
    return [dict(item_id=r[1], number=r[2], name=r[3], category=r[4], colours=r[5], print=bool(r[6])) for r in (rows[d] for d in docs)]


def _size_of(pieces):
    """The first size typed: its key, or the one number of a half typed size."""
    for run in pieces:
        if not isinstance(run, _Run):
            continue
        numbers = run.done + ((run.last,) if run.last and _value(run.last) is not None else ())
        if len(numbers) > 1:
            return key_of(numbers)
        if numbers:
            return key_of(numbers) if '/' not in numbers[0] else numbers[0]
    return None


def _colours_of(reading, pieces, growing, hits):
    """(the recognised colours, the typed beginning of a colour or None)."""
    full, out, start = reading.info['full'], [], None
    for kind, i, k in reading.parse(pieces):
        if kind == 'start':
            start = ' '.join(p.typed for p in pieces[i:i + k])
        if kind != 'colour':
            continue
        tokens = tuple(p.token for p in pieces[i:i + k])
        longer = False
        if i + k == len(pieces):
            if growing:
                longer = any(t != tokens and ' '.join(t).startswith(' '.join(tokens)) for t in full)
            else:
                longer = any(len(t) > k and t[:k] == tokens for t in full)
        docs = 0
        for colour_id, _ in full[tokens]:
            docs |= reading.exact('colour', str(colour_id))
        colour_id, name = full[tokens][0]
        out.append(dict(id=colour_id, name=name, open=longer, exact=(docs & hits).bit_count()))
    if growing and pieces and isinstance(pieces[-1], _Word):
        for p, phrase in reversed(list(reading.tails(pieces))):
            m, last = len(phrase), phrase[-1]
            if (phrase not in full and (m > 1 or len(last) >= 3 and last not in SHAPE_WORDS)
                    and any(len(t) >= m for t in reading.growing_names(phrase))):
                start = ' '.join(w.typed for w in pieces[p:])
                break
    return out, start


def search_index(index_file, query, *, prints=False, colour=True, within=None, limit=50, offset=0, correct=True, finished=False):
    """`search` on an index file itself."""
    opened = _open(index_file)
    if opened is None:
        return _empty(_away())
    db, info = opened
    try:
        with closing(db):
            reading = _Reading(db, info, colour)
            node = info['all']
            if within is not None:
                node = 0
                for category in within.categories:
                    node |= reading.exact('shelf_category', str(category))
                if within.size is not None:
                    node &= reading.exact('shelf_size', within.size)
            scope = node if prints else node & ~info['variants']
            text = (query or '')[:MAX_QUERY]
            if finished:
                text += ' '
            pieces, growing = _lex(_normalise(text))
            if len(pieces) > MAX_WORDS:
                pieces, growing = pieces[:MAX_WORDS], False
                if isinstance(pieces[-1], _Run):
                    pieces[-1].final = False
            pieces, corrected = reading._correct(pieces, growing, scope) if correct else (pieces, [])
            value, used, dropped = _best(reading, pieces, growing, scope)
            used_growing = growing and bool(used) and used[-1] is pieces[-1]
            hits = value[0][-1] & scope
            hidden = 0 if prints or (dropped and not used) else (value[0][-1] & node & info['variants']).bit_count()
            hidden_all = hidden
            if dropped:
                hidden_all = 0 if prints else (reading.evaluate(pieces, growing)[0][-1] & node & info['variants']).bit_count()
            # A size word still being typed may become a longer word ("mini", "minifig"), so it does not sort yet.
            sizes = reading.size_words(used[:-1] if used_growing else used)
            found = _rows(db, _page(value, scope, max(limit, 0), max(offset, 0), sizes))
            near = reading.near(pieces, growing, scope, hits, sizes) if limit > 0 and hits.bit_count() < NEAR_BELOW else []
            near = [dict(row, missing=lacks) for row, (_, lacks) in zip(_rows(db, [doc for doc, _ in near]), near)]
            colours, start = _colours_of(reading, used, used_growing, hits)
            return dict(state='ready', hits=found, total=hits.bit_count(), missing=[pieces[i].typed for i in dropped], size=_size_of(used),
                        colour=colours[0] if colours else None, colours=colours, colour_start=start, hidden=hidden, hidden_all=hidden_all,
                        keywords=info['meta']['keywords'] == '1', left_out_colours=json.loads(info['meta']['left_out_colours']),
                        corrected=corrected, near=near)
    except sqlite3.DatabaseError:
        logger.warning('The part search file cannot be read', exc_info=True)
        return _empty(_away())


def search(path, query, *, prints=False, colour=True, within=None, limit=50, offset=0, correct=True, finished=False):
    """The parts that fit `query`, best first. `path` is that of brickwork.db; nothing is ever built here."""
    if not catalogue_path(path).is_file():
        return _empty('no_catalogue')
    return search_index(index_path(path), query, prints=prints, colour=colour, within=within, limit=limit, offset=offset, correct=correct,
                        finished=finished)


def open_index(path):
    """(state, connection) for a read-only look at the index (connection is None unless ready); the caller closes it."""
    if not catalogue_path(path).is_file():
        return 'no_catalogue', None
    opened = _open(index_path(path))
    if opened is None:
        return _away(), None
    return 'ready', opened[0]


def status(path):
    meta = _meta(index_path(path))
    state = 'no_catalogue' if not catalogue_path(path).is_file() else 'ready' if meta else _away()
    meta = meta or {}
    return dict(state=state, parts=int(meta.get('parts', 0)), built_at=meta.get('built_at'), keywords=meta.get('keywords') == '1',
                left_out_colours=json.loads(meta.get('left_out_colours', '[]')))


# --- when it is built ----------------------------------------------------------------------------------------

_looked = {}            # index path -> (memo key, None when all was well else retry time, True when BuildBusy)


def _update_source(target, looked_id, source):
    """Write a new `meta.source` through a copy under the build lock; readers keep their immutable old file."""
    with swap.build_lock(target):
        if _identity(target) != looked_id:
            return False
        new = swap.new_path(target)
        swap.remove_new(new)
        try:
            shutil.copyfile(target, new)
            with closing(sqlite3.connect(new, isolation_level=None)) as db:
                db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('source', ?)", (source,))
            swap.publish(new, target, keep_previous=False)
        except BaseException:
            swap.remove_new(new)
            raise
    return True


def _release(path):
    return ldraw_library.current(Paths(Path(path).resolve().parent))


def _memo_key(path, library):
    return (_identity(catalogue_path(path)), library['release'] if library else None, _synonym_hash(SYNONYMS), _identity(index_path(path)))


def _in_thread(job):
    """A build takes seconds of pure computing; under gevent it runs in a real thread so that the one web worker goes on answering."""
    try:
        from gevent import monkey
    except ImportError:
        return job()
    if monkey.is_module_patched('threading'):
        import gevent
        return gevent.get_hub().threadpool.apply(job)
    return job()


def wait(path):
    """Seconds until the next look when this process last saw `BuildBusy` (0 once over), else None. Never raises."""
    try:
        if read_only() or not catalogue_path(path).is_file():
            return None
        looked = _looked.get(str(index_path(path)))
        if looked is None or not looked[2]:
            return None
        return max(0, looked[1] - time.monotonic())
    except Exception:
        logger.warning('Could not read the part search wait', exc_info=True)
        return None


def due(path):
    """Would `refresh_if_due` look further than its memo? Cheap, builds nothing and never raises."""
    try:
        if read_only() or not catalogue_path(path).is_file():
            return False
        key = _memo_key(path, _release(path))
        looked = _looked.get(str(index_path(path)))
        if looked is not None:
            return looked[0] != key or looked[1] is not None and time.monotonic() >= looked[1]
        meta = _meta(index_path(path))
        return meta is None or meta.get('again') == '1' or meta.get('source') != _source(catalogue_path(path), key[1], key[2])
    except Exception:
        logger.warning('Could not tell whether the part search is due', exc_info=True)
        return False


def refresh_if_due(path):
    """Build the index when what it depends on has changed; True when it did. Another process building it is waited for, not an error;
    after a failure or a read error on the keywords nothing is tried again for an hour unless something changes."""
    if read_only() or not catalogue_path(path).is_file():
        return False
    catalogue, target = catalogue_path(path), index_path(path)
    key = None
    try:
        library = _release(path)
        key = _memo_key(path, library)
        looked = _looked.get(str(target))
        if looked is not None and looked[0] == key and (looked[1] is None or time.monotonic() < looked[1]):
            return False
        meta = _meta(target)
        source = _source(catalogue, key[1], key[2])
        if meta is not None and meta.get('again') != '1' and meta.get('stamp') == _in_thread(lambda: stamp(catalogue, key[1], SYNONYMS)):
            if meta.get('source') != source:
                try:
                    updated = _in_thread(lambda: _update_source(target, key[3], source))
                except BuildBusy:
                    raise
                except (OSError, sqlite3.Error):
                    logger.warning('Could not update the part search source', exc_info=True)
                    updated = True
                if not updated:
                    return False
                key = key[:3] + (_identity(target),)
            _looked[str(target)] = (key, None, False)
            return False
        _in_thread(lambda: build(catalogue, target, ldraw=library, synonyms=SYNONYMS))
    except BuildBusy:
        logger.info('Another process is building the part search')
        _looked[str(target)] = (key, time.monotonic() + BUSY_SECONDS, True)
        return False
    except Exception:
        _looked[str(target)] = (key, time.monotonic() + RETRY_SECONDS, False)
        raise
    again = (_meta(target) or {}).get('again') == '1'
    _looked[str(target)] = (key[:3] + (_identity(target),), time.monotonic() + RETRY_SECONDS if again else None, False)
    return True
