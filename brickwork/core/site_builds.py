"""The list of builds of the website Back of the Box Builds, fetched from the project's one published file, at most weekly (#1343).

An installation reads only `LIST_URL`, never the site's pages. The file is kept in `data/site-builds/list.json` under the media root by the
cache of `core.omr_list`: a failed request keeps the last good list.

The published format (a script of the project writes it):

    {"format": 1, "published": "<ISO UTC>", "builds": [
        {"page": ..., "lastmod": ..., "sets": [...], "name": ..., "builder": ..., "io_url": ..., "pdf": ...}]}

- `format`: the integer 1.
- `published`: when the file was made, an ISO date and time in UTC (`2026-12-27T08:00:00Z`).
- `page`: the address of the build's page. It names the build: of two entries with one page the first good one counts.
- `lastmod`: when the page last changed, as text of at most 64 characters.
- `sets`: the sets the build is made from, a non-empty list of set numbers in the app's form, such as "6085-1".
- `name`: the build's name, at most 300 characters.
- `builder`: who made it, at most 300 characters, or null when unknown.
- `io_url`: the address of the build's model file, or null.
- `pdf`: true or false, whether the build has a PDF.

The whole file is refused, and the last good list stays, when it is not UTF-8 JSON, is nested too deeply, is not an object, `format` is not
the integer 1, `published` is not a time in UTC, or `builds` is not a list. An empty `builds` list is valid. Unknown keys are ignored.

One bad entry is left out and the rest stays: not an object, a missing key, a wrong type, an address that is not https on exactly
`SITE_HOST` (no user, no port but 443, at most 500 characters, printable ASCII without spaces, quotes, angle brackets or backslashes), a
blank name or builder, no set, a set number in another form, too long a text, or a control character, lone surrogate, line separator or
bidirectional override in a text.
"""
from datetime import datetime, timedelta
import json
import logging
import re
import unicodedata

from ..store4 import omr
from ..store4.jobs import NUMBER
from . import omr_list, omr_source, read_only

logger = logging.getLogger(__name__)

LIST_HOST = 'brick-work.app'
LIST_URL = f'https://{LIST_HOST}/data/site-builds.json'
LIST_FILE = 'data/site-builds/list.json'        # under the media root
SITE_HOST = 'www.backoftheboxbuilds.com'
LIST_LIMIT = 5 * 1024 * 1024
MAX_AGE = timedelta(days=7)
PAUSE = timedelta(hours=1)                      # after a failure, with a stored list or without one
NAME_LIMIT = 300                                # of `name` and `builder`
ADDRESS_LIMIT = 500
LASTMOD_LIMIT = 64
KEYS = ('page', 'lastmod', 'sets', 'name', 'builder', 'io_url', 'pdf')

ADAPTER = None

# Printable ASCII without space, quotes, angle brackets and backslash. A full match: `urlsplit` drops tabs and newlines.
_ADDRESS = re.compile(r'https://' + re.escape(SITE_HOST) + r'(?::443)?/[!#-&(-;=?-\[\]-~]*')
_SET_NUMBER = re.compile(r'.+-[0-9]+')
_PUBLISHED = re.compile(r'([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?)(?:\.[0-9]{1,9})?(?:Z|\+00:00)')
_REFUSED_CATEGORIES = ('Cc', 'Cs', 'Zl', 'Zp')
_BIDI = frozenset(map(chr, (*range(0x202A, 0x202F), *range(0x2066, 0x206A))))


def _is_clean(value, limit):
    return (isinstance(value, str) and len(value) <= limit
            and not any(ch in _BIDI or unicodedata.category(ch) in _REFUSED_CATEGORIES for ch in value))


def _is_name(value):
    return _is_clean(value, NAME_LIMIT) and bool(value.strip())


def _is_address(value):
    return isinstance(value, str) and len(value) <= ADDRESS_LIMIT and _ADDRESS.fullmatch(value) is not None


def _is_set_number(value):
    return isinstance(value, str) and NUMBER.fullmatch(value) is not None and _SET_NUMBER.fullmatch(value) is not None


def _build(entry):
    """The known keys of one good entry, else `None`."""
    if not isinstance(entry, dict) or any(key not in entry for key in KEYS):
        return None
    build = {key: entry[key] for key in KEYS}
    good = (
        _is_address(build['page'])
        and _is_clean(build['lastmod'], LASTMOD_LIMIT)
        and isinstance(build['sets'], list) and bool(build['sets']) and all(map(_is_set_number, build['sets']))
        and _is_name(build['name'])
        and (build['builder'] is None or _is_name(build['builder']))
        and (build['io_url'] is None or _is_address(build['io_url']))
        and type(build['pdf']) is bool
    )
    return build if good else None


def _is_published(value):
    match = _PUBLISHED.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return False
    try:
        datetime.fromisoformat(match.group(1))
    except ValueError:
        return False
    return True


def _parse(raw, _known):
    """`published` and the good builds of the file; `OmrError` refuses all of it."""
    try:
        data = json.loads(raw.decode('utf-8'))
    except (ValueError, RecursionError) as exc:
        raise omr.OmrError(f'The list is not UTF-8 JSON ({type(exc).__name__})') from None
    if not isinstance(data, dict):
        raise omr.OmrError('The list is not an object')
    if type(data.get('format')) is not int or data['format'] != 1:
        raise omr.OmrError('The list has another format')
    if not _is_published(data.get('published')):
        raise omr.OmrError('The list does not say when it was published')
    if not isinstance(data.get('builds'), list):
        raise omr.OmrError('The list has no builds')
    builds, pages, left_out = [], set(), 0
    for entry in data['builds']:
        build = _build(entry)
        if build is None:
            left_out += 1
        elif build['page'] not in pages:
            pages.add(build['page'])
            builds.append(build)
    if left_out:
        logger.warning('Bad entries left out of the list of site builds: %d', left_out)
    return {'published': data['published'], 'builds': builds}


def _is_good(content):
    """A stored file has the shape `_parse` gives, and every build still passes the entry check."""
    return (
        type(content['format']) is int and _is_published(content['published']) and isinstance(content['builds'], list)
        and all(build is not None and _build(build) == build for build in content['builds'])
    )


# Every `Exception` pauses: the drainer passes every second and must not ask again each time.
LIST = omr_list.ListSpec(file=LIST_FILE, url=LIST_URL, limit=LIST_LIMIT, max_age=MAX_AGE, stale_pause=PAUSE, failed_pause=PAUSE,
                         least_pause=PAUSE, failures=(Exception,), parse=_parse, is_good=_is_good, name='The list of site builds')


def builds_for(db, number):
    """The stored builds of the set `number` as fresh dicts, `[]` without a list. An old list still answers, and no request is made."""
    content = omr_list.stored(db, LIST)
    if content is None:
        return []
    return [{**build, 'sets': list(build['sets'])} for build in content['builds'] if number in build['sets']]


def adapter():
    """The transport for this list, or `None` when live fetching is off. Its own seam: not the one of the OMR."""
    if not omr_source.allowed():
        return None
    return ADAPTER if ADAPTER is not None else omr_source.OmrSource(host=LIST_HOST)


def is_due(db):
    """Would `refresh_if_due` ask now. No request, and no wait for one."""
    return adapter() is not None and not read_only.read_only() and omr_list.is_due(db, LIST)


def refresh_if_due(db):
    """Fetch the list when it is due, with at most one request; whether it asked. A failure is logged and keeps the stored list."""
    if not is_due(db):
        return False
    source = adapter()
    if source is None:
        return False
    return omr_list.refresh(db, LIST, source, request=lambda url, send: send())
