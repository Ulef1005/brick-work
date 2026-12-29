"""Read the Back of the Box Builds website and write or check the published list of builds (#1975).

Commands:
    python scripts/site_builds.py read --out FILE [--previous FILE] [--limit N] [--dropped FILE]
    python scripts/site_builds.py check NEW [--previous OLD] [--dropped N]

Uses the Python standard library only. `check` imports the app's list parser inside its function.
"""
import argparse
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from html.parser import HTMLParser
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import re
import sys
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from urllib.robotparser import RobotFileParser
import uuid
import xml.etree.ElementTree as ET

SITE_HOST = 'www.backoftheboxbuilds.com'
SITE_ORIGIN = f'https://{SITE_HOST}'
CLIENT_NAME = 'Brick Work list reader'
USER_AGENT = f'{CLIENT_NAME} (+https://github.com/Ulef1005/brick-work)'
ROBOTS_URL = f'{SITE_ORIGIN}/robots.txt'
SITEMAP_INDEX_URL = f'{SITE_ORIGIN}/sitemap_index.xml'
SITEMAP_NS = 'http://www.sitemaps.org/schemas/sitemap/0.9'

PAUSE = 1.0
ANSWER_ALLOWANCE = 1.0
RETRY_PAUSE = 30.0
MAX_RETRY_WAIT = 600.0
MAX_REDIRECTS = 3
MAX_FAILURES = 10
SOCKET_TIMEOUT = 30
TOTAL_TIMEOUT = 120.0
MAX_READ_MINUTES = 280
CHUNK_SIZE = 65536

ROBOTS_LIMIT = 100 * 1024
SITEMAP_LIMIT = 5 * 1024 * 1024
PAGE_LIMIT = 2 * 1024 * 1024
PREVIOUS_LIMIT = 20 * 1024 * 1024
ADDRESS_LIMIT = 500
NAME_LIMIT = 300
BUILDER_LIMIT = 300
LASTMOD_LIMIT = 64

KEYS = ('page', 'lastmod', 'sets', 'name', 'builder', 'io_url', 'pdf')
REDIRECT_STATUSES = frozenset((301, 302, 303, 307, 308))
GONE_STATUSES = frozenset((404, 410))
LEFT_OUT_NOTE_REASONS = frozenset(('not a build', 'from an idea book', 'set number not known', 'no name'))
ANON_BUILDERS = frozenset(('', 'user', 'tbd', 'none', 'unknown', 'anonymous'))
BLOCK_TAGS = frozenset((
    'p', 'div', 'li', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
    'figure', 'figcaption', 'ol', 'ul', 'table', 'tr', 'td', 'th',
))
VOID_TAGS = frozenset((
    'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
    'link', 'meta', 'param', 'source', 'track', 'wbr',
))
SKIP_TEXT_TAGS = frozenset(('script', 'style'))

_REFUSED_CATEGORIES = frozenset(('Cc', 'Cs', 'Zl', 'Zp'))
_BIDI = frozenset(map(chr, (*range(0x202A, 0x202F), *range(0x2066, 0x206A))))
_ADDRESS_RE = re.compile(r'https://' + re.escape(SITE_HOST) + r'(?::443)?/[!#-&(-;=?-\[\]-~]*')
_POST_SITEMAP_RE = re.compile(r'/post-sitemap[0-9]*\.xml')
_DISALLOWED_XML_RE = re.compile(rb'<!(?:DOCTYPE|ENTITY)\b', re.IGNORECASE)
_XML_DECL_RE = re.compile(r'^\s*<\?xml\b([^?]*)\?>', re.IGNORECASE)
_XML_ENCODING_RE = re.compile(r'\bencoding\s*=\s*(["\'])([^"\']+)\1', re.IGNORECASE)
_SET_NUMBER_SHAPE_RE = re.compile(r'[A-Za-z0-9-]{1,64}')
_SET_NUMBER_RE = re.compile(r'.+-[0-9]+')
_SET_SLUG_RE = re.compile(r'/set-([0-9]+(?:-[0-9]+)?)/?')
_PERCENT_HEX_RE = re.compile(r'%([0-9A-Fa-f]{2})')
_WS_RE = re.compile(r'\s+')
_INLINE_LABEL_RE = re.compile(r'(?<!\S)(From|Name|Year Released|Submitted by|Instructions):', re.IGNORECASE)
_CREDIT_END_RE = re.compile(r'\b(From|Name|Year Released|Submitted by|Instructions):', re.IGNORECASE)
_INLINE_LABEL_HERE_RE = re.compile(r'(From|Name|Year Released|Submitted by|Instructions):', re.IGNORECASE)
_SET_NUMBER_INLINE_RE = re.compile(r'\s*[0-9]{3,7}(?:-[0-9]+)?\b')
_CREDIT_SEP = r'(?:[,;:&/+|]|(?<!\w)and(?!\w)|(?<!\w)[-\u2013\u2014]|[-\u2013\u2014](?!\w))'
# Quotes, dots or an @ around a name. No separator is in it, so runs never overlap and matching stays linear.
_CREDIT_EDGE = r'[^\w,;:&/+|\u2013\u2014-]*'
_NAME_EDGES = '@ .,;:!?*"\'`\u2018\u2019\u201a\u201c\u201d\u201e\u00ab\u00bb\u2039\u203a'
_CONTRIB_SUBMITTED_RE = re.compile(r'\bsubmitted on\b', re.IGNORECASE)
_CONTRIB_BY_RE = re.compile(r'\bby:\s*', re.IGNORECASE)


class SiteBuildsError(Exception):
    """An expected error reported as one plain sentence with exit status 1."""


class RefusedAddress(SiteBuildsError):
    """An address outside the host, scheme or path rules was refused before any request."""


class RobotsForbidden(SiteBuildsError):
    """robots.txt forbids reading an address."""


class FetchError(SiteBuildsError):
    """A request failed after its allowed retry or exceeded the redirect limit."""


class NetworkFailure(FetchError):
    """A network, timeout, incomplete body or HTTP status failure."""


class TooLarge(FetchError):
    """A reply exceeded its byte limit."""


@dataclass(frozen=True)
class Answer:
    """The result of one HTTP fetch."""

    url: str
    status: int
    headers: object
    body: bytes


@dataclass(frozen=True)
class SitemapEntry:
    """One normalised page entry from a post site map."""

    page: str
    lastmod: str

    @property
    def path(self):
        return urlsplit(self.page).path


class NoRedirect(HTTPRedirectHandler):
    """Prevent urllib from following redirects automatically."""

    def redirect_request(self, *args):
        return None


# --- small helpers ------------------------------------------------------------------------------------


def _has_bad_chars(text):
    return any(ch in _BIDI or unicodedata.category(ch) in _REFUSED_CATEGORIES for ch in text)


def _clean_text(text):
    """Remove control, surrogate, line separator and bidirectional characters and fold white space."""
    if not isinstance(text, str):
        return ''
    filtered = ''.join(
        ' ' if ch in ('\r', '\n', '\t', '\xa0') else ch
        for ch in text
        if ch in ('\r', '\n', '\t', '\xa0') or (ch not in _BIDI and unicodedata.category(ch) not in _REFUSED_CATEGORIES)
    )
    return _WS_RE.sub(' ', filtered).strip()


def _header_get(headers, name):
    """Case-insensitive header lookup for both dict-like and email.message.Message objects."""
    if headers is None:
        return None
    if hasattr(headers, 'get') and not isinstance(headers, dict):
        return headers.get(name)
    lower = name.lower()
    for key, value in headers.items():
        if key.lower() == lower:
            return value
    return None


def _retry_delay(status, headers):
    """Compute the wait before retrying a failed request."""
    if status in (429, 503):
        raw = _header_get(headers, 'Retry-After')
        if raw is not None:
            text = str(raw).strip()
            if text.isdecimal():
                return min(MAX_RETRY_WAIT, max(RETRY_PAUSE, float(int(text))))
    return RETRY_PAUSE


def _encode_path_or_query(text):
    """Percent-encode characters outside allowed printable ASCII while keeping valid %XX escapes."""
    safe = "!#$&()*+,-./:;=?@[]_~"
    out = []
    pos = 0
    for match in _PERCENT_HEX_RE.finditer(text):
        out.append(quote(text[pos:match.start()], safe=safe))
        out.append(match.group(0))
        pos = match.end()
    out.append(quote(text[pos:], safe=safe))
    return ''.join(out)


def _safe_urljoin(base, href):
    try:
        return urljoin(base, href)
    except ValueError:
        return None


def _same_site_url(url):
    """Return `(path, query, has_query)` for an http/https URL of SITE_HOST, or None."""
    if not isinstance(url, str):
        return None
    text = url.strip()
    if not text or any(ord(ch) <= 0x1F or ord(ch) == 0x7F for ch in text):
        return None
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    if parts.scheme.lower() not in ('http', 'https'):
        return None
    if parts.username is not None or parts.password is not None:
        return None
    netloc = parts.netloc.lower()
    if netloc not in (SITE_HOST, f'{SITE_HOST}:443'):
        return None
    path = parts.path or '/'
    return (path, parts.query, '?' in text.split('#', 1)[0])


def check_address(url, kind='page'):
    """Validate and normalise a request URL for `robots`, `sitemap` or `page`."""
    parsed = _same_site_url(url)
    if parsed is None:
        raise RefusedAddress(f'Refused address outside {SITE_HOST}.')
    path, _query, has_query = parsed
    if has_query:
        raise RefusedAddress('Refused address with a query string.')
    if '\\' in path or ' ' in path or '"' in path or '<' in path or '>' in path:
        raise RefusedAddress('Refused address with disallowed characters.')
    decoded_path = unquote(path)
    if kind == 'robots':
        if path != '/robots.txt':
            raise RefusedAddress('Refused non-robots address.')
    elif kind == 'sitemap':
        if not path.lower().endswith('.xml') or '/..' in decoded_path or '../' in decoded_path:
            raise RefusedAddress('Refused non-sitemap address.')
    else:
        last_segment = decoded_path.rstrip('/').rsplit('/', 1)[-1]
        if '.' in last_segment:
            raise RefusedAddress('Refused address whose last path segment holds a dot.')
    normalised = f'{SITE_ORIGIN}{path}'
    if len(normalised) > ADDRESS_LIMIT or _ADDRESS_RE.fullmatch(normalised) is None:
        raise RefusedAddress('Refused invalid address.')
    return normalised


def _normalise_sitemap_page(url):
    """Normalise a page URL from a site map, or return None if it is not a valid page address."""
    parsed = _same_site_url(url)
    if parsed is None:
        return None
    path, _query, _has_query = parsed
    if not path.endswith('/'):
        path = f'{path}/'
    candidate = f'{SITE_ORIGIN}{path}'
    try:
        return check_address(candidate, kind='page')
    except RefusedAddress:
        return None


def _normalise_io_url(href):
    """Return a validated https .io URL on SITE_HOST without fragment, or None."""
    if not isinstance(href, str):
        return None
    full = _safe_urljoin(f'{SITE_ORIGIN}/', href.strip())
    parsed = _same_site_url(full)
    if parsed is None:
        return None
    path, query, _has_query = parsed
    if not path.lower().endswith('.io'):
        return None
    encoded_path = _encode_path_or_query(path)
    encoded_query = _encode_path_or_query(query) if query else ''
    result = f'{SITE_ORIGIN}{encoded_path}' + (f'?{encoded_query}' if encoded_query else '')
    if len(result) > ADDRESS_LIMIT or _ADDRESS_RE.fullmatch(result) is None:
        return None
    return result


def _normalise_set_path(href):
    """Return a normalised /set-.../ path on SITE_HOST, or None."""
    if not isinstance(href, str):
        return None
    full = _safe_urljoin(f'{SITE_ORIGIN}/', href.strip())
    parsed = _same_site_url(full)
    if parsed is None:
        return None
    path, _query, has_query = parsed
    if has_query or not path.startswith('/set-'):
        return None
    if not path.endswith('/'):
        path = f'{path}/'
    try:
        normalised = check_address(f'{SITE_ORIGIN}{path}', kind='page')
    except RefusedAddress:
        return None
    return urlsplit(normalised).path


def _clean_lastmod(value):
    if not isinstance(value, str):
        return ''
    text = value.strip()
    if len(text) > LASTMOD_LIMIT or _has_bad_chars(text):
        return ''
    return text


def _normalise_builder_key(name):
    """Normalise a builder name for exclusion matching."""
    normalised = unicodedata.normalize('NFKC', name)
    without_cf = ''.join(ch for ch in normalised if unicodedata.category(ch) != 'Cf')
    folded = unicodedata.normalize('NFKC', without_cf.casefold())
    folded = _WS_RE.sub(' ', folded).strip()
    return folded.strip(_NAME_EDGES) or folded


def load_excluded(env=None):
    """Read excluded builder keys from SITE_BUILDS_EXCLUDE without printing or exposing them."""
    source = os.environ if env is None else env
    raw = source.get('SITE_BUILDS_EXCLUDE', '')
    excluded = set()
    for line in raw.splitlines():
        key = _normalise_builder_key(line)
        if key:
            excluded.add(key)
    return frozenset(excluded)


@lru_cache(maxsize=8)
def _excluded_pattern(excluded):
    """Compile one matcher for all normalised excluded builder keys."""
    keys = sorted((key for key in excluded if key), key=len, reverse=True)
    if not keys:
        return None
    joined = '|'.join(re.escape(key) for key in keys)
    return re.compile(rf'(?:^|{_CREDIT_SEP}){_CREDIT_EDGE}(?:{joined}){_CREDIT_EDGE}(?:$|{_CREDIT_SEP})')


@lru_cache(maxsize=8)
def _excluded_word_pattern(excluded):
    """Compile one whole-word matcher for all normalised excluded builder keys."""
    keys = sorted((key for key in excluded if key), key=len, reverse=True)
    if not keys:
        return None
    joined = '|'.join(re.escape(key) for key in keys)
    return re.compile(rf'(?<!\w)(?:{joined})(?!\w)')


def _is_excluded(text, excluded):
    if not excluded or not text:
        return False
    normalised = _normalise_builder_key(text)
    if not normalised:
        return False
    pattern = _excluded_pattern(excluded)
    return pattern is not None and pattern.search(normalised) is not None


def _is_excluded_in_text(text, excluded):
    if not excluded or not text:
        return False
    normalised = _normalise_builder_key(text)
    if not normalised:
        return False
    pattern = _excluded_word_pattern(excluded)
    return pattern is not None and pattern.search(normalised) is not None


def _is_valid_set_number(value):
    return (
        isinstance(value, str)
        and _SET_NUMBER_SHAPE_RE.fullmatch(value) is not None
        and _SET_NUMBER_RE.fullmatch(value) is not None
    )


def _is_valid_entry(entry):
    """Check one build entry from a previous published file."""
    if not isinstance(entry, dict) or any(key not in entry for key in KEYS):
        return False
    page = entry['page']
    lastmod = entry['lastmod']
    sets = entry['sets']
    name = entry['name']
    builder = entry['builder']
    io_url = entry['io_url']
    pdf = entry['pdf']
    return (
        isinstance(page, str) and len(page) <= ADDRESS_LIMIT and _ADDRESS_RE.fullmatch(page) is not None
        and isinstance(lastmod, str) and len(lastmod) <= LASTMOD_LIMIT and not _has_bad_chars(lastmod)
        and isinstance(sets, list) and bool(sets) and all(_is_valid_set_number(s) for s in sets)
        and isinstance(name, str) and len(name) <= NAME_LIMIT and not _has_bad_chars(name) and bool(name.strip())
        and (builder is None or (isinstance(builder, str) and len(builder) <= BUILDER_LIMIT
                                 and not _has_bad_chars(builder) and bool(builder.strip())))
        and (io_url is None or (isinstance(io_url, str) and len(io_url) <= ADDRESS_LIMIT
                                and _ADDRESS_RE.fullmatch(io_url) is not None))
        and type(pdf) is bool
    )


# --- transport ----------------------------------------------------------------------------------------


class Site:
    """Bounded, single-host HTTPS client with injectable opener, sleep and monotonic clock."""

    def __init__(self, *, opener=None, sleep=None, clock=None):
        self._opener = opener if opener is not None else build_opener(ProxyHandler({}), NoRedirect()).open
        self._sleep = sleep if sleep is not None else time.sleep
        self._clock = clock if clock is not None else time.monotonic
        self._pause = PAUSE
        self._last_end = None
        self.requests = 0

    @property
    def pause(self):
        """Current minimum pause in seconds between requests."""
        return self._pause

    def set_crawl_delay(self, delay):
        """Apply a Crawl-delay from robots.txt if larger than the default pause."""
        if delay is not None and delay > self._pause:
            self._pause = float(delay)

    def _wait_before_request(self, min_pause):
        if self._last_end is None:
            return
        remaining = min_pause - (self._clock() - self._last_end)
        if remaining > 0:
            self._sleep(remaining)

    def _read_body(self, response, headers, limit, deadline):
        raw_size = _header_get(headers, 'Content-Length')
        expected_size = None
        if raw_size is not None and str(raw_size).strip() != '':
            try:
                expected_size = int(str(raw_size).strip())
            except ValueError:
                raise NetworkFailure('Invalid Content-Length header.') from None
            if expected_size < 0:
                raise NetworkFailure('Invalid Content-Length header.')
            if expected_size > limit:
                raise TooLarge('Response exceeds the size limit.')
        read_fn = getattr(response, 'read1', response.read)
        chunks = []
        total = 0
        while True:
            if self._clock() > deadline:
                raise NetworkFailure('Response took too long.')
            chunk = read_fn(min(CHUNK_SIZE, limit + 1 - total))
            if self._clock() > deadline:
                raise NetworkFailure('Response took too long.')
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise TooLarge('Response exceeds the size limit.')
            chunks.append(chunk)
        if expected_size is not None and total < expected_size:
            raise NetworkFailure('Response body ended before Content-Length.')
        return b''.join(chunks)

    def _request_once(self, url, limit, min_pause):
        self._wait_before_request(min_pause)
        request = Request(url, headers={'User-Agent': USER_AGENT})
        deadline = self._clock() + TOTAL_TIMEOUT
        self.requests += 1
        try:
            try:
                with self._opener(request, timeout=SOCKET_TIMEOUT) as response:
                    status = getattr(response, 'status', None)
                    if status is None and hasattr(response, 'getcode'):
                        status = response.getcode()
                    if status is None:
                        status = 200
                    headers = getattr(response, 'headers', None)
                    if headers is None:
                        headers = {}
                    if status in REDIRECT_STATUSES or status in GONE_STATUSES:
                        return Answer(url=url, status=status, headers=headers, body=b'')
                    if status != 200:
                        raise _StatusFailure(status, headers)
                    body = self._read_body(response, headers, limit, deadline)
                    return Answer(url=url, status=200, headers=headers, body=body)
            except HTTPError as error:
                try:
                    headers = error.headers if error.headers is not None else {}
                    if error.code in REDIRECT_STATUSES or error.code in GONE_STATUSES:
                        return Answer(url=url, status=error.code, headers=headers, body=b'')
                    raise _StatusFailure(error.code, headers) from None
                finally:
                    error.close()
            except (URLError, TimeoutError, HTTPException, OSError) as error:
                raise NetworkFailure(f'Network failure ({type(error).__name__}).') from None
        finally:
            self._last_end = self._clock()

    def fetch(self, url, limit, *, kind='page', robots=None):
        """Fetch one URL with host/path checks, up to 3 redirects, spacing and one retry on failure."""
        current = check_address(url, kind=kind)
        redirects = 0
        retried = False
        next_pause = self._pause
        while True:
            if robots is not None and not robots.can_fetch(CLIENT_NAME, current):
                raise RobotsForbidden('robots.txt forbids reading this address.')
            try:
                answer = self._request_once(current, limit, next_pause)
                next_pause = self._pause
            except _StatusFailure as failure:
                if retried:
                    raise NetworkFailure(f'HTTP status {failure.status}.') from None
                retried = True
                next_pause = max(self._pause, _retry_delay(failure.status, failure.headers))
                continue
            except (NetworkFailure, TooLarge):
                if retried:
                    raise
                retried = True
                next_pause = max(self._pause, RETRY_PAUSE)
                continue
            if answer.status in REDIRECT_STATUSES:
                if redirects >= MAX_REDIRECTS:
                    raise FetchError('Too many redirects.')
                location = _header_get(answer.headers, 'Location')
                if not location:
                    if retried:
                        raise NetworkFailure('Redirect missing Location header.')
                    retried = True
                    next_pause = max(self._pause, RETRY_PAUSE)
                    continue
                target = _safe_urljoin(current, str(location).strip())
                if target is None:
                    raise RefusedAddress('Refused invalid redirect address.')
                current = check_address(target, kind=kind)
                redirects += 1
                continue
            return answer


class _StatusFailure(Exception):
    """Internal marker carrying an HTTP status and headers for retry delay selection."""

    def __init__(self, status, headers):
        super().__init__(f'HTTP {status}')
        self.status = status
        self.headers = headers


# --- robots.txt and site maps -------------------------------------------------------------------------


def _parse_xml(body):
    """Parse UTF-8 site map XML while refusing DTDs, entities and non-UTF-8 encodings."""
    if not isinstance(body, (bytes, bytearray)):
        raise SiteBuildsError('Site map body must be bytes.')
    raw = bytes(body)
    if raw.startswith((b'\xff\xfe', b'\xfe\xff', b'\x00\x00\xfe\xff', b'\xff\xfe\x00\x00')):
        raise SiteBuildsError('Site map XML must use UTF-8 encoding.')
    if _DISALLOWED_XML_RE.search(raw):
        raise SiteBuildsError('Site map XML contains a disallowed declaration.')
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        raise SiteBuildsError('Site map XML must use UTF-8 encoding.') from None
    if text.startswith('\ufeff'):
        text = text[1:]
    decl = _XML_DECL_RE.match(text)
    if decl is not None:
        enc = _XML_ENCODING_RE.search(decl.group(1))
        if enc is not None and enc.group(2).strip().lower() != 'utf-8':
            raise SiteBuildsError('Site map XML must use UTF-8 encoding.')
    try:
        return ET.fromstring(text)
    except ET.ParseError:
        raise SiteBuildsError('Site map XML could not be parsed.') from None


def parse_sitemap_index(body):
    """Return the ordered list of post site map URLs from a site map index XML body."""
    root = _parse_xml(body)
    sitemap_tag = f'{{{SITEMAP_NS}}}sitemap'
    loc_tag = f'{{{SITEMAP_NS}}}loc'
    result = []
    seen = set()
    for node in root:
        if node.tag != sitemap_tag:
            continue
        loc = node.find(loc_tag)
        if loc is None or not loc.text:
            continue
        parsed = _same_site_url(loc.text)
        if parsed is None:
            continue
        path, _query, has_query = parsed
        if has_query or _POST_SITEMAP_RE.fullmatch(path) is None:
            continue
        url = check_address(f'{SITE_ORIGIN}{path}', kind='sitemap')
        if url not in seen:
            seen.add(url)
            result.append(url)
    return result


def parse_sitemap(body):
    """Return `(entries, other_count)` from a site map XML body, using only the site map namespace."""
    root = _parse_xml(body)
    url_tag = f'{{{SITEMAP_NS}}}url'
    loc_tag = f'{{{SITEMAP_NS}}}loc'
    lastmod_tag = f'{{{SITEMAP_NS}}}lastmod'
    entries = []
    seen = set()
    other = 0
    for node in root:
        if node.tag != url_tag:
            continue
        loc = node.find(loc_tag)
        if loc is None or not loc.text:
            other += 1
            continue
        page = _normalise_sitemap_page(loc.text)
        if page is None or page in seen:
            other += 1
            continue
        seen.add(page)
        lastmod_node = node.find(lastmod_tag)
        lastmod = _clean_lastmod(lastmod_node.text if lastmod_node is not None and lastmod_node.text else '')
        entries.append(SitemapEntry(page=page, lastmod=lastmod))
    return entries, other


# --- HTML parsing -------------------------------------------------------------------------------------


@dataclass
class _Link:
    href: str
    text: str
    start_offset: int
    is_search: bool = False


class _Line:
    def __init__(self):
        self.parts = []
        self.length = 0
        self.links = []

    def add_text(self, text):
        if text:
            self.parts.append(text)
            self.length += len(text)

    def raw_text(self):
        return ''.join(self.parts)


class _PageParser(HTMLParser):
    """Extract heading, lines, links and contribution footnotes from the first entry-content element."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title_parts = []
        self._in_title = False
        self._title_done = False

        self._in_content = False
        self._content_done = False
        self._content_tag = None
        self._content_depth = 0

        self._skip_text_depth = 0
        self._footnote_mark_depth = 0
        self._footnote_list_tag = None
        self._footnote_list_depth = 0
        self._in_footnote_item = False
        self._footnote_item_depth = 0

        self.lines = []
        self._current_line = _Line()
        self.content_links = []
        self.footnote_items = []
        self._current_item_parts = []
        self._current_item_length = 0
        self._current_item_links = []

        self._active_link = None
        self._active_link_parts = []
        self._active_link_offset = 0
        self._active_link_in_item = False

    def _classes(self, attrs):
        for name, value in attrs:
            if name == 'class' and value:
                return set(value.split())
        return set()

    def _attr(self, attrs, wanted):
        for name, value in attrs:
            if name == wanted:
                return value
        return None

    def _break_line(self):
        raw = self._current_line.raw_text()
        if raw.strip() or self._current_line.links:
            self.lines.append((raw, self._current_line.links))
        self._current_line = _Line()

    def _close_link(self):
        if self._active_link is None:
            return
        href = self._active_link
        raw_link_text = ''.join(self._active_link_parts)
        leading_spaces = len(raw_link_text) - len(raw_link_text.lstrip())
        text = _clean_text(raw_link_text)
        link = _Link(href=href, text=text, start_offset=self._active_link_offset + leading_spaces)
        if self._active_link_in_item:
            self._current_item_links.append(link)
        else:
            self.content_links.append(link)
            self._current_line.links.append(link)
        self._active_link = None
        self._active_link_parts = []
        self._active_link_in_item = False

    def _finish_footnote_item(self):
        if not self._in_footnote_item:
            return
        if self._active_link is not None and self._active_link_in_item:
            self._close_link()
        text = _clean_text(''.join(self._current_item_parts))
        self.footnote_items.append((text, self._current_item_links))
        self._current_item_parts = []
        self._current_item_length = 0
        self._current_item_links = []
        self._in_footnote_item = False
        self._footnote_item_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        classes = self._classes(attrs)

        if not self._title_done and not self._in_title and tag == 'h1' and 'entry-title' in classes:
            self._in_title = True
            return

        if not self._content_done and not self._in_content and 'entry-content' in classes:
            self._in_content = True
            self._content_tag = tag
            self._content_depth = 1
            return

        if not self._in_content:
            return

        if tag == self._content_tag and tag not in VOID_TAGS:
            self._content_depth += 1

        if tag in SKIP_TEXT_TAGS:
            self._skip_text_depth += 1
            return

        if self._footnote_list_tag is None and 'easy-footnotes-wrapper' in classes:
            self._break_line()
            self._footnote_list_tag = tag
            self._footnote_list_depth = 1
            return

        if self._footnote_list_tag is not None:
            if tag == self._footnote_list_tag and tag not in VOID_TAGS:
                self._footnote_list_depth += 1
            if tag == 'li':
                if self._in_footnote_item:
                    self._finish_footnote_item()
                self._in_footnote_item = True
                self._footnote_item_depth = 1
                self._current_item_parts = []
                self._current_item_length = 0
                self._current_item_links = []
                return
            if self._in_footnote_item and tag == 'li':
                self._footnote_item_depth += 1
            if tag == 'a':
                if self._active_link is not None:
                    self._close_link()
                href = self._attr(attrs, 'href') or ''
                self._active_link = href
                self._active_link_parts = []
                self._active_link_offset = self._current_item_length
                self._active_link_in_item = True
            return

        if tag == 'br':
            self._break_line()
            return

        if tag in BLOCK_TAGS:
            self._break_line()

        if self._footnote_mark_depth > 0:
            if tag not in VOID_TAGS:
                self._footnote_mark_depth += 1
            return

        if tag == 'a':
            href = self._attr(attrs, 'href') or ''
            if href.startswith('#easy-footnote'):
                self._footnote_mark_depth = 1
                return
            if self._active_link is not None:
                self._close_link()
            self._active_link = href
            self._active_link_parts = []
            self._active_link_offset = self._current_line.length

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self._in_title and tag == 'h1':
            self._in_title = False
            self._title_done = True
            return

        if not self._in_content:
            return

        if tag in SKIP_TEXT_TAGS and self._skip_text_depth > 0:
            self._skip_text_depth -= 1
            return

        if self._footnote_list_tag is not None:
            if tag == 'a' and self._active_link is not None and self._active_link_in_item:
                self._close_link()
            if tag == 'li' and self._in_footnote_item:
                self._finish_footnote_item()
            if tag == self._footnote_list_tag:
                self._footnote_list_depth -= 1
                if self._footnote_list_depth <= 0:
                    self._finish_footnote_item()
                    self._footnote_list_tag = None
        else:
            if self._footnote_mark_depth > 0:
                self._footnote_mark_depth -= 1
            elif tag == 'a' and self._active_link is not None and not self._active_link_in_item:
                self._close_link()
            elif tag in BLOCK_TAGS:
                self._break_line()

        if tag == self._content_tag:
            self._content_depth -= 1
            if self._content_depth <= 0:
                self._close_link()
                self._finish_footnote_item()
                self._break_line()
                self._in_content = False
                self._content_done = True

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        if self._in_content and self._footnote_list_tag is None and tag == 'br':
            self._break_line()

    def handle_data(self, data):
        if self._in_title:
            self.title_parts.append(data)
            return
        if not self._in_content or self._skip_text_depth > 0 or self._footnote_mark_depth > 0:
            return
        if self._footnote_list_tag is not None:
            if self._in_footnote_item:
                self._current_item_parts.append(data)
                self._current_item_length += len(data)
                if self._active_link is not None and self._active_link_in_item:
                    self._active_link_parts.append(data)
            return
        self._current_line.add_text(data)
        if self._active_link is not None and not self._active_link_in_item:
            self._active_link_parts.append(data)

    def finish(self):
        self._close_link()
        self._finish_footnote_item()
        if self._in_content:
            self._break_line()
        heading = _clean_text(''.join(self.title_parts))
        return heading, self.lines, self.content_links, self.footnote_items


def _decode_html(body):
    if isinstance(body, (bytes, bytearray)):
        return bytes(body).decode('utf-8', errors='replace')
    return str(body)


def _clean_credit(raw):
    """Clean a credit text for comparison without applying the shown builder length limit."""
    text = _clean_text(raw)
    if text.casefold() in ANON_BUILDERS:
        return None
    return text


def _clean_builder(raw):
    text = _clean_credit(raw)
    if text is None or len(text) > BUILDER_LIMIT:
        return None
    return text


def _is_search_link(href):
    if not isinstance(href, str):
        return False
    full = _safe_urljoin(f'{SITE_ORIGIN}/', href.strip())
    parsed = _same_site_url(full)
    if parsed is None:
        return False
    path, query, _has_query = parsed
    return path == '/' and 's' in parse_qs(query)


def _label_spans(raw_text, links=()):
    """Yield `(label, label_start, value_start, value_end)` for every kept label on a line."""
    leading = len(raw_text) - len(raw_text.lstrip())
    first = _INLINE_LABEL_HERE_RE.match(raw_text, leading)
    if first is None:
        return
    raw_spans = [(first.group(1).casefold(), first.start(), first.end())]
    cursor = first.end()
    while True:
        match = _INLINE_LABEL_HERE_RE.match(raw_text, cursor)
        if match is None:
            match = _INLINE_LABEL_RE.search(raw_text, cursor)
        if match is None:
            break
        raw_spans.append((match.group(1).casefold(), match.start(), match.end()))
        cursor = match.end()

    set_link_starts = None
    kept = []
    text_len = len(raw_text)
    for index, (label, start, val_start) in enumerate(raw_spans):
        if index > 0 and label == 'from':
            next_start = raw_spans[index + 1][1] if index + 1 < len(raw_spans) else text_len
            num_match = _SET_NUMBER_INLINE_RE.match(raw_text, val_start)
            if num_match is None or num_match.end() > next_start:
                if set_link_starts is None:
                    set_link_starts = sorted(
                        link.start_offset
                        for link in links
                        if link.text and _normalise_set_path(link.href) is not None
                    )
                pos = bisect_left(set_link_starts, start)
                if pos >= len(set_link_starts) or set_link_starts[pos] >= next_start:
                    continue
        kept.append((label, start, val_start))

    for index, (label, start, val_start) in enumerate(kept):
        val_end = kept[index + 1][1] if index + 1 < len(kept) else text_len
        yield label, start, val_start, val_end


def _line_labels(raw_text, links=()):
    """Yield `(label, value_start, value_end)` for every kept label on a line that starts with one."""
    for label, _start, val_start, val_end in _label_spans(raw_text, links):
        yield label, val_start, val_end


def _parse_footnotes(items):
    """Return `(shown_builder, all_names)` from the easy-footnotes-wrapper list items."""
    fallback = None
    chosen = None
    names = []
    for text, links in items:
        submitted = _CONTRIB_SUBMITTED_RE.search(text)
        if submitted is None:
            continue
        by_match = _CONTRIB_BY_RE.search(text, submitted.end())
        if by_match is None:
            continue
        by_pos = by_match.end()
        candidate = None
        for link in links:
            if link.start_offset >= by_pos and _is_search_link(link.href) and link.text:
                credit = _clean_credit(link.text)
                if credit is not None:
                    names.append(credit)
                    if candidate is None and len(credit) <= BUILDER_LIMIT:
                        candidate = credit
        tail = text[by_pos:].rstrip('.').strip()
        tail_credit = _clean_credit(tail)
        if tail_credit is not None:
            names.append(tail_credit)
            if candidate is None and len(tail_credit) <= BUILDER_LIMIT:
                candidate = tail_credit
        if candidate is None:
            continue
        if chosen is None and '.io' in text.casefold():
            chosen = candidate
        if fallback is None:
            fallback = candidate
    return (chosen if chosen is not None else fallback), names


def read_page(body):
    """Parse a page body into kind, set_paths, name, name_from_heading, builder, names, credit_lines, io_url and pdf."""
    parser = _PageParser()
    parser.feed(_decode_html(body))
    parser.close()
    heading, lines, content_links, footnote_items = parser.finish()

    from_line = None
    raw_name = None
    submitted_names = []
    submitted_builder = None
    credit_lines = []
    after_submitted = False

    for raw_text, links in lines:
        sorted_links = sorted(links, key=lambda link: link.start_offset)
        link_starts = [link.start_offset for link in sorted_links]
        spans = list(_label_spans(raw_text, sorted_links))
        if not spans:
            if after_submitted:
                text = _clean_text(raw_text)
                if text:
                    credit_lines.append(text)
            continue
        after_submitted = False
        for label, label_start, val_start, val_end in spans:
            after_submitted = False
            if label == 'from' and from_line is None:
                from_text = _clean_text(raw_text[val_start:val_end])
                lo = bisect_left(link_starts, label_start)
                hi = bisect_left(link_starts, val_end)
                from_line = (from_text, sorted_links[lo:hi])
            elif label == 'name' and raw_name is None:
                raw_name = _clean_text(raw_text[val_start:val_end])
            elif label == 'submitted by':
                # A "From:" that is no label for the page still ends the credit: the text after it must not hide the name.
                nested = _CREDIT_END_RE.search(raw_text, val_start, val_end)
                credit = _clean_credit(raw_text[val_start:nested.start() if nested else val_end])
                if credit is not None:
                    submitted_names.append(credit)
                    if submitted_builder is None and len(credit) <= BUILDER_LIMIT:
                        submitted_builder = credit
                after_submitted = nested is None

    set_paths = []
    if from_line is None:
        kind = 'not_a_build'
    else:
        from_text, from_links = from_line
        seen_sets = set()
        for link in from_links:
            if not link.text:
                continue
            set_path = _normalise_set_path(link.href)
            if set_path is not None and set_path not in seen_sets:
                seen_sets.add(set_path)
                set_paths.append(set_path)
        if set_paths:
            kind = 'build'
        elif from_text:
            kind = 'idea_book'
        else:
            kind = 'not_a_build'

    name = None
    name_from_heading = False
    if raw_name is not None and raw_name.casefold() not in ('', 'tbd', '(tbd)') and len(raw_name) <= NAME_LIMIT:
        name = raw_name
    elif heading and len(heading) <= NAME_LIMIT:
        name = heading
        name_from_heading = True

    footnote_builder, footnote_names = _parse_footnotes(footnote_items)
    names = list(dict.fromkeys([*submitted_names, *footnote_names]))
    builder = footnote_builder if footnote_builder is not None else submitted_builder

    io_url = None
    pdf = False
    for link in content_links:
        if io_url is None:
            candidate = _normalise_io_url(link.href)
            if candidate is not None:
                io_url = candidate
        if not pdf:
            try:
                path = urlsplit(link.href.strip()).path
            except ValueError:
                path = ''
            if path.lower().endswith('.pdf'):
                pdf = True

    return {
        'kind': kind,
        'set_paths': set_paths,
        'name': name,
        'name_from_heading': name_from_heading,
        'builder': builder,
        'names': names,
        'credit_lines': credit_lines,
        'io_url': io_url,
        'pdf': pdf,
    }


def _normalise_bricklink_set_number(raw):
    text = raw.strip()
    if '-' not in text and text:
        text = f'{text}-1'
    if _is_valid_set_number(text):
        return text
    return None


def set_number(slug, body):
    """Return the set number of a set page from its BrickLink link or its slug, else None."""
    parser = _PageParser()
    parser.feed(_decode_html(body))
    parser.close()
    _heading, _lines, content_links, _footnotes = parser.finish()
    for link in content_links:
        href = link.href.strip()
        if not href:
            continue
        try:
            parts = urlsplit(href)
        except ValueError:
            continue
        host = (parts.hostname or '').lower()
        if parts.scheme.lower() not in ('http', 'https') or host not in ('bricklink.com', 'www.bricklink.com'):
            continue
        for chunk in (parts.query, parts.fragment):
            if not chunk:
                continue
            values = parse_qs(chunk).get('S')
            if values:
                number = _normalise_bricklink_set_number(values[0])
                if number is not None:
                    return number
    match = _SET_SLUG_RE.fullmatch(slug or '')
    if match is None:
        return None
    raw = match.group(1)
    if '-' not in raw:
        raw = f'{raw}-1'
    return raw if _is_valid_set_number(raw) else None


# --- previous file and output helpers -----------------------------------------------------------------


def _load_previous(path):
    """Load and validate a previous published file; bad notes/entries are ignored, bad files stop."""
    target = Path(path)
    try:
        if target.stat().st_size > PREVIOUS_LIMIT:
            raise SiteBuildsError('The previous list exceeds the size limit.')
        raw = target.read_bytes()
    except OSError:
        raise SiteBuildsError('The previous list could not be read.') from None
    try:
        data = json.loads(raw.decode('utf-8'))
    except (ValueError, RecursionError):
        raise SiteBuildsError('The previous list is not valid UTF-8 JSON.') from None
    if (not isinstance(data, dict)
            or type(data.get('format')) is not int or data['format'] != 1
            or not isinstance(data.get('published'), str)
            or not isinstance(data.get('builds'), list)):
        raise SiteBuildsError('The previous list has an unsupported format.')

    prev_entries = {}
    for entry in data['builds']:
        if _is_valid_entry(entry):
            clean = {key: entry[key] for key in KEYS}
            clean['sets'] = list(clean['sets'])
            prev_entries.setdefault(clean['page'], clean)

    prev_sets = {}
    prev_left_out = {}
    prev_open = set()
    read_notes = data.get('read')
    if isinstance(read_notes, dict):
        raw_sets = read_notes.get('sets')
        if isinstance(raw_sets, dict):
            for key, value in raw_sets.items():
                if (isinstance(key, str) and key.startswith('/set-')
                        and isinstance(value, list) and len(value) == 2
                        and (value[0] is None or _is_valid_set_number(value[0]))
                        and isinstance(value[1], str) and len(value[1]) <= LASTMOD_LIMIT
                        and not _has_bad_chars(value[1])):
                    prev_sets[key] = (value[0], value[1])
        raw_left_out = read_notes.get('left_out')
        if isinstance(raw_left_out, dict):
            for key, value in raw_left_out.items():
                if (isinstance(key, str) and key.startswith('/')
                        and isinstance(value, list) and len(value) == 2
                        and isinstance(value[0], str) and len(value[0]) <= LASTMOD_LIMIT
                        and not _has_bad_chars(value[0])
                        and isinstance(value[1], str) and value[1] in LEFT_OUT_NOTE_REASONS):
                    prev_left_out[key] = (value[0], value[1])
        raw_open = read_notes.get('open')
        if isinstance(raw_open, list):
            for item in raw_open:
                if (isinstance(item, str) and item.startswith('/')
                        and len(item) <= ADDRESS_LIMIT and not _has_bad_chars(item)):
                    prev_open.add(item)

    return data, prev_entries, prev_sets, prev_left_out, prev_open


def same_list(a, b):
    """Compare two published list dicts on every key except `published`."""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    return {k: v for k, v in a.items() if k != 'published'} == {k: v for k, v in b.items() if k != 'published'}


def _write_text_atomic(path, text):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f'.{target.name}.{uuid.uuid4().hex}.part')
    try:
        with partial.open('w', encoding='utf-8') as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)


def _write_json_atomic(path, data):
    _write_text_atomic(path, json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n')


# --- read command -------------------------------------------------------------------------------------


def _fetch_robots(site):
    """Fetch and parse robots.txt; 404/410 allows all, other failures stop."""
    try:
        answer = site.fetch(ROBOTS_URL, ROBOTS_LIMIT, kind='robots')
    except SiteBuildsError:
        raise SiteBuildsError('Could not read robots.txt.') from None
    if answer.status in GONE_STATUSES:
        return None
    lines = answer.body.decode('utf-8', errors='replace').splitlines()
    parser = RobotFileParser()
    parser.parse(lines)
    delay = parser.crawl_delay(CLIENT_NAME)
    if delay is not None:
        site.set_crawl_delay(delay)
    if not parser.can_fetch(CLIENT_NAME, f'{SITE_ORIGIN}/') or not parser.can_fetch(CLIENT_NAME, SITEMAP_INDEX_URL):
        raise SiteBuildsError('robots.txt forbids reading the site.')
    return parser


def _fetch_sitemaps(site, robots):
    """Read sitemap_index.xml and all post site maps in order."""
    try:
        index_answer = site.fetch(SITEMAP_INDEX_URL, SITEMAP_LIMIT, kind='sitemap', robots=robots)
    except RobotsForbidden:
        raise SiteBuildsError('robots.txt forbids reading the site.') from None
    except (FetchError, RefusedAddress):
        raise SiteBuildsError('Could not read the site map index.') from None
    if index_answer.status in GONE_STATUSES:
        raise SiteBuildsError('The site map index was not found.')
    sitemap_urls = parse_sitemap_index(index_answer.body)
    if not sitemap_urls:
        raise SiteBuildsError('No post site maps were found in the site map index.')
    all_entries = []
    seen_pages = set()
    other_count = 0
    for sitemap_url in sitemap_urls:
        if robots is not None and not robots.can_fetch(CLIENT_NAME, sitemap_url):
            raise SiteBuildsError('robots.txt forbids reading the site.')
        path = urlsplit(sitemap_url).path
        try:
            answer = site.fetch(sitemap_url, SITEMAP_LIMIT, kind='sitemap', robots=robots)
        except RobotsForbidden:
            raise SiteBuildsError('robots.txt forbids reading the site.') from None
        except (FetchError, RefusedAddress):
            raise SiteBuildsError(f'Could not read site map {path}.') from None
        if answer.status in GONE_STATUSES:
            raise SiteBuildsError(f'Site map {path} was not found.')
        entries, other = parse_sitemap(answer.body)
        other_count += other
        for entry in entries:
            if entry.page in seen_pages:
                other_count += 1
            else:
                seen_pages.add(entry.page)
                all_entries.append(entry)
    if not all_entries:
        raise SiteBuildsError('No pages were found in the post site maps.')
    return all_entries, other_count


def _set_action(set_path, set_lastmods, prev_sets, robots):
    """Decide whether a set page is noted, forbidden or to be read."""
    lastmod = set_lastmods.get(set_path, '')
    noted = prev_sets.get(set_path)
    if noted is not None and lastmod and noted[1] == lastmod:
        return 'noted'
    if robots is not None and not robots.can_fetch(CLIENT_NAME, f'{SITE_ORIGIN}{set_path}'):
        return 'forbidden'
    return 'read'


def _page_action(
    entry,
    prev_entries,
    prev_left_out,
    prev_open,
    *,
    robots=None,
    excl,
    changed_set_numbers=(),
    found_set_number=False,
):
    """Decide whether a non-set page is forbidden, carried, noted or to be read."""
    if robots is not None and not robots.can_fetch(CLIENT_NAME, entry.page):
        return 'forbidden'
    prev_entry = prev_entries.get(entry.page)
    if (prev_entry is not None and entry.lastmod
            and prev_entry['lastmod'] == entry.lastmod
            and set(prev_entry['sets']).isdisjoint(changed_set_numbers)
            and not (found_set_number and entry.path in prev_open)):
        return 'carried'
    prev_note = prev_left_out.get(entry.path)
    if (not excl and prev_note is not None and entry.lastmod and prev_note[0] == entry.lastmod
            and not (found_set_number and prev_note[1] == 'set number not known')):
        return 'noted'
    return 'read'


def _check_read_time(
    entries,
    set_lastmods,
    prev_entries,
    prev_sets,
    prev_left_out,
    prev_open,
    *,
    robots,
    excl,
    limit,
    pause,
    changed_set_numbers=(),
    found_set_number=False,
):
    """Refuse the run before the first page if the planned requests exceed MAX_READ_MINUTES."""
    planned_pages = 0
    new_pages = 0
    for entry in entries:
        if entry.path.startswith('/set-'):
            continue
        if _page_action(
            entry, prev_entries, prev_left_out, prev_open,
            robots=robots, excl=excl,
            changed_set_numbers=changed_set_numbers,
            found_set_number=found_set_number,
        ) != 'read':
            continue
        if limit is not None and planned_pages >= limit:
            break
        planned_pages += 1
        prev_entry = prev_entries.get(entry.page)
        prev_note = prev_left_out.get(entry.path)
        has_same_build = prev_entry is not None and bool(entry.lastmod) and prev_entry['lastmod'] == entry.lastmod
        has_same_note = prev_note is not None and bool(entry.lastmod) and prev_note[0] == entry.lastmod
        if not has_same_build and not has_same_note:
            new_pages += 1

    changed_sets = sum(
        1 for set_path in prev_sets
        if set_path in set_lastmods and _set_action(set_path, set_lastmods, prev_sets, robots) == 'read'
    )
    unnoted_sets = sum(
        1 for set_path in set_lastmods
        if set_path not in prev_sets and _set_action(set_path, set_lastmods, prev_sets, robots) == 'read'
    )
    planned = planned_pages + changed_sets + min(unnoted_sets, new_pages)
    seconds = planned * (pause + ANSWER_ALLOWANCE)
    if seconds > MAX_READ_MINUTES * 60:
        minutes = math.ceil(seconds / 60)
        raise SiteBuildsError(
            f'Reading {planned} pages would take about {minutes} minutes, over the {MAX_READ_MINUTES} minute limit.'
        )


def read_site(
    out_path,
    *,
    previous_path=None,
    dropped_path=None,
    limit=None,
    site=None,
    excluded=None,
    now=None,
    stdout=None,
):
    """Read the builds site and write the published JSON file."""
    stream = sys.stdout if stdout is None else stdout
    excl = load_excluded() if excluded is None else excluded
    stream.write(f'Left out by name: {len(excl)}\n')
    client = Site() if site is None else site
    moment = datetime.now(timezone.utc) if now is None else now.astimezone(timezone.utc)
    published = moment.strftime('%Y-%m-%dT%H:%M:%SZ')

    prev_data = None
    prev_entries = {}
    prev_sets = {}
    prev_left_out = {}
    prev_open = set()
    if previous_path is not None:
        prev_data, prev_entries, prev_sets, prev_left_out, prev_open = _load_previous(previous_path)

    dropped_pages = {
        page_url for page_url, entry_data in prev_entries.items()
        if _is_excluded(entry_data['builder'], excl)
    }

    robots = _fetch_robots(client)
    entries, other_count = _fetch_sitemaps(client, robots)
    set_lastmods = {entry.path: entry.lastmod for entry in entries if entry.path.startswith('/set-')}
    _check_read_time(
        entries, set_lastmods, prev_entries, prev_sets, prev_left_out, prev_open,
        robots=robots, excl=excl, limit=limit, pause=client.pause,
    )

    set_cache = {}
    new_sets = {}
    changed_set_numbers = set()
    found_set_number = False
    set_pages_read = 0
    pages_read = 0
    consecutive_failures = 0

    def record_failure():
        nonlocal consecutive_failures
        consecutive_failures += 1
        if consecutive_failures >= MAX_FAILURES:
            raise SiteBuildsError('Ten pages in a row failed to read.')

    def resolve_set(set_path):
        """Return `(number_or_none, failed_bool)` for a set page path."""
        nonlocal set_pages_read, consecutive_failures
        if set_path in set_cache:
            return set_cache[set_path]
        lastmod = set_lastmods.get(set_path, '')
        noted = prev_sets.get(set_path)
        action = _set_action(set_path, set_lastmods, prev_sets, robots)
        if action == 'noted':
            new_sets[set_path] = [noted[0], lastmod]
            set_cache[set_path] = (noted[0], False)
            return noted[0], False
        if action == 'forbidden':
            number = set_number(set_path, b'')
            set_cache[set_path] = (number, False)
            return number, False
        url = f'{SITE_ORIGIN}{set_path}'
        set_pages_read += 1
        try:
            answer = client.fetch(url, PAGE_LIMIT, kind='page', robots=robots)
        except RobotsForbidden:
            number = set_number(set_path, b'')
            set_cache[set_path] = (number, False)
            return number, False
        except (FetchError, RefusedAddress):
            record_failure()
            if noted is not None:
                new_sets[set_path] = [noted[0], noted[1]]
            set_cache[set_path] = (None, True)
            return None, True
        consecutive_failures = 0
        body = b'' if answer.status in GONE_STATUSES else answer.body
        number = set_number(set_path, body)
        new_sets[set_path] = [number, lastmod]
        set_cache[set_path] = (number, False)
        return number, False

    # Re-read previously noted set pages whose lastmod changed before processing builds.
    for set_path, (old_number, old_lastmod) in sorted(prev_sets.items()):
        if set_path not in set_lastmods:
            continue
        if _set_action(set_path, set_lastmods, prev_sets, robots) == 'noted':
            new_sets[set_path] = [old_number, old_lastmod]
            continue
        new_number, failed = resolve_set(set_path)
        if not failed and new_number != old_number:
            if old_number is not None:
                changed_set_numbers.add(old_number)
            elif new_number is not None:
                found_set_number = True

    if changed_set_numbers or found_set_number:
        _check_read_time(
            entries, set_lastmods, prev_entries, prev_sets, prev_left_out, prev_open,
            robots=robots, excl=excl, limit=limit, pause=client.pause,
            changed_set_numbers=changed_set_numbers, found_set_number=found_set_number,
        )

    builds = []
    new_left_out = {}
    new_open = set()
    left_out_counts = Counter()
    if other_count:
        left_out_counts['other address'] += other_count
    name_from_heading = 0
    partial = False
    checked = 0

    def keep_previous(entry, prev_entry, *, reread=False):
        if _is_excluded(prev_entry['builder'], excl):
            left_out_counts['excluded'] += 1
            return
        carried = {key: prev_entry[key] for key in KEYS}
        if reread and carried['lastmod'] == entry.lastmod:
            carried['lastmod'] = ''
        builds.append(carried)
        if entry.path in prev_open:
            new_open.add(entry.path)

    for entry in entries:
        if entry.path.startswith('/set-'):
            continue
        checked += 1
        if checked % 100 == 0:
            stream.write(f'Progress: {checked} pages checked.\n')
            stream.flush()
        url = entry.page

        action = _page_action(
            entry, prev_entries, prev_left_out, prev_open,
            robots=robots, excl=excl, changed_set_numbers=changed_set_numbers, found_set_number=found_set_number,
        )
        if action == 'forbidden':
            left_out_counts['forbidden'] += 1
            continue
        if action == 'carried':
            keep_previous(entry, prev_entries[url])
            continue
        if action == 'noted':
            prev_note = prev_left_out[entry.path]
            new_left_out[entry.path] = [entry.lastmod, prev_note[1]]
            left_out_counts[prev_note[1]] += 1
            continue

        prev_entry = prev_entries.get(url)
        if limit is not None and pages_read >= limit:
            partial = True
            break

        pages_read += 1
        try:
            answer = client.fetch(url, PAGE_LIMIT, kind='page', robots=robots)
        except RobotsForbidden:
            left_out_counts['forbidden'] += 1
            continue
        except (FetchError, RefusedAddress):
            record_failure()
            if prev_entry is not None:
                keep_previous(entry, prev_entry, reread=True)
            else:
                left_out_counts['not read'] += 1
            continue

        consecutive_failures = 0
        if answer.status in GONE_STATUSES:
            left_out_counts['gone'] += 1
            continue

        page = read_page(answer.body)
        if (any(_is_excluded(name, excl) for name in page['names'])
                or any(_is_excluded_in_text(line, excl) for line in page['credit_lines'])):
            left_out_counts['excluded'] += 1
            if prev_entry is not None:
                dropped_pages.add(url)
            continue
        if page['kind'] == 'not_a_build':
            new_left_out[entry.path] = [entry.lastmod, 'not a build']
            left_out_counts['not a build'] += 1
            continue
        if page['kind'] == 'idea_book':
            new_left_out[entry.path] = [entry.lastmod, 'from an idea book']
            left_out_counts['from an idea book'] += 1
            continue

        resolved_sets = []
        seen_nums = set()
        set_failed = False
        has_unknown_set = False
        for set_path in page['set_paths']:
            num, failed = resolve_set(set_path)
            if failed:
                set_failed = True
                break
            if num is None:
                has_unknown_set = True
            elif num not in seen_nums:
                seen_nums.add(num)
                resolved_sets.append(num)
        if set_failed:
            if prev_entry is not None:
                keep_previous(entry, prev_entry, reread=True)
            else:
                left_out_counts['not read'] += 1
            continue
        if not resolved_sets:
            new_left_out[entry.path] = [entry.lastmod, 'set number not known']
            left_out_counts['set number not known'] += 1
            continue
        if page['name'] is None:
            new_left_out[entry.path] = [entry.lastmod, 'no name']
            left_out_counts['no name'] += 1
            continue
        if page['name_from_heading']:
            name_from_heading += 1
        if has_unknown_set:
            new_open.add(entry.path)
        builds.append({
            'page': url,
            'lastmod': entry.lastmod,
            'sets': resolved_sets,
            'name': page['name'],
            'builder': page['builder'],
            'io_url': page['io_url'],
            'pdf': page['pdf'],
        })

    data = {
        'format': 1,
        'published': published,
        'builds': builds,
        'read': {
            'sets': dict(sorted(new_sets.items())),
            'left_out': dict(sorted(new_left_out.items())),
            'open': sorted(new_open),
        },
    }
    if partial:
        data['partial'] = True

    _write_json_atomic(out_path, data)
    if dropped_path is not None:
        _write_text_atomic(dropped_path, f'{len(dropped_pages)}\n')

    with_io = sum(1 for build in builds if build['io_url'] is not None)
    with_pdf = sum(1 for build in builds if build['pdf'])
    without_builder = sum(1 for build in builds if build['builder'] is None)

    stream.write(f'Pages in the site map: {len(entries)}\n')
    stream.write(f'Pages read: {pages_read}\n')
    stream.write(f'Set pages read: {set_pages_read}\n')
    stream.write(f'Requests: {client.requests}\n')
    stream.write(f'Builds: {len(builds)}\n')
    stream.write(f'With a Studio file: {with_io}\n')
    stream.write(f'With a PDF: {with_pdf}\n')
    stream.write(f'Without a builder: {without_builder}\n')
    stream.write(f'Name from the heading: {name_from_heading}\n')
    for reason in sorted(left_out_counts):
        stream.write(f'Left out, {reason}: {left_out_counts[reason]}\n')
    if prev_data is not None and same_list(prev_data, data):
        stream.write('Nothing changed.\n')
    return data


# --- check command ------------------------------------------------------------------------------------


def _read_checked_list(path, limit, label, parse_list, omr_error):
    target = Path(path)
    try:
        size = target.stat().st_size
    except OSError:
        raise SiteBuildsError(f'The {label} could not be read.') from None
    if size > limit:
        raise SiteBuildsError(f'The {label} exceeds the size limit.')
    try:
        raw = target.read_bytes()
    except OSError:
        raise SiteBuildsError(f'The {label} could not be read.') from None
    try:
        parsed = parse_list(raw)
        data = json.loads(raw.decode('utf-8'))
    except (omr_error, ValueError, RecursionError):
        raise SiteBuildsError(f'The {label} format was refused.') from None
    return parsed, data


def check_file(new_path, *, previous_path=None, excluded=None, dropped=None, stdout=None):
    """Validate a published list file with the app's own parser and report `changed` or `unchanged`."""
    stream = sys.stdout if stdout is None else stdout
    excl = load_excluded() if excluded is None else excluded
    stream.write(f'Left out by name: {len(excl)}\n')

    if dropped is not None and (type(dropped) is not int or dropped < 0 or (dropped > 0 and not excl)):
        raise SiteBuildsError('The number of dropped builds is not valid.')

    root = str(Path(__file__).resolve().parent.parent)
    if root not in sys.path:
        sys.path.insert(0, root)
    from brickwork.core.site_builds import LIST_LIMIT, parse_list
    from brickwork.store4.omr import OmrError

    parsed, data = _read_checked_list(new_path, LIST_LIMIT, 'list', parse_list, OmrError)
    if data.get('partial'):
        raise SiteBuildsError('The list is partial and cannot be published.')
    if parsed['left_out']:
        raise SiteBuildsError(f"The list has {parsed['left_out']} invalid entries left out.")
    if parsed['repeated']:
        raise SiteBuildsError(f"The list has {parsed['repeated']} repeated pages.")
    if not parsed['builds']:
        raise SiteBuildsError('The list is empty.')
    if any(_is_excluded(build['builder'], excl) for build in parsed['builds']):
        raise SiteBuildsError('The list contains excluded entries.')

    status = 'changed'
    if previous_path is not None:
        old_parsed, old_data = _read_checked_list(previous_path, LIST_LIMIT, 'previous list', parse_list, OmrError)
        old_total = len(old_parsed['builds'])
        excluded_old = sum(1 for build in old_parsed['builds'] if _is_excluded(build['builder'], excl))
        if dropped is not None:
            if dropped > old_total:
                raise SiteBuildsError('The number of dropped builds is not valid.')
            dropped_count = max(excluded_old, dropped)
        else:
            dropped_count = excluded_old
        remaining = old_total - dropped_count
        if remaining and len(parsed['builds']) * 10 < remaining * 9:
            raise SiteBuildsError('The new list is more than 10% shorter than the previous list.')
        if same_list(old_data, data):
            status = 'unchanged'

    stream.write(f'{status}\n')
    return status


# --- CLI ----------------------------------------------------------------------------------------------


def _build_parser():
    parser = argparse.ArgumentParser(description='Read the builds site and check the published list.')
    sub = parser.add_subparsers(dest='command', required=True)

    read_cmd = sub.add_parser('read', help='Read the site and write the published JSON list.')
    read_cmd.add_argument('--out', required=True, help='Output JSON file path.')
    read_cmd.add_argument('--previous', help='Previous published JSON file path.')
    read_cmd.add_argument('--limit', type=int, help='Maximum number of non-set pages to request.')
    read_cmd.add_argument('--dropped', help='Output path for the number of dropped builds.')

    check_cmd = sub.add_parser('check', help='Validate a published JSON list.')
    check_cmd.add_argument('new', help='New list JSON file path.')
    check_cmd.add_argument('--previous', help='Previous published JSON file path.')
    check_cmd.add_argument('--dropped', type=int, help='Number of builds dropped by name.')
    return parser


def main(argv=None):
    """CLI entry point returning 0 on success, 1 on expected failure and 2 on usage error."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == 'read' and args.limit is not None and args.limit < 1:
        parser.error('--limit must be a positive integer')
    try:
        if args.command == 'read':
            read_site(args.out, previous_path=args.previous, limit=args.limit, dropped_path=args.dropped)
        else:
            check_file(args.new, previous_path=args.previous, dropped=args.dropped)
    except SiteBuildsError as error:
        message = _WS_RE.sub(' ', str(error)).strip()
        sys.stderr.write(f'{message}\n')
        return 1
    except OSError:
        sys.stderr.write('The list could not be written or read.\n')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
