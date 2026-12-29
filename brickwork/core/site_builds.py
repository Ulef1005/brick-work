"""The list of builds of the website Back of the Box Builds, fetched from the project's one published file on GitHub, only when the user
asks for it (#1343, #1975), and the loading of one build's Studio file as an own model of its set, on the user's request (#1974).

For the list an installation reads only `LIST_URL`, never the site's pages. The file is kept in `data/site-builds/list.json` under the
media root by the cache of `core.omr_list`: a failed request keeps the last good list.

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
the integer 1, `published` is not a time in UTC, or `builds` is not a list. An empty `builds` list is valid. Unknown keys are ignored,
also at the top, such as the script's own notes.

One bad entry is left out and the rest stays: not an object, a missing key, a wrong type, an address that is not https on exactly
`SITE_HOST` (no user, no port but 443, at most 500 characters, printable ASCII without spaces, quotes, angle brackets or backslashes), a
blank name or builder, no set, a set number in another form, too long a text, or a control character, lone surrogate, line separator or
bidirectional override in a text.

A file is downloaded from `io_url` only when a user loads that build. A locked or removed file is noted in `REFUSED_FILE` and not asked
for again until the build's `lastmod` changes.
"""
from dataclasses import dataclass
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import re
import threading
import unicodedata
from urllib.parse import unquote, urlsplit
import uuid

from ..store4 import omr
from ..store4.jobs import NUMBER
from . import errors, io_file, items, model_parts, omr_list, omr_source, own_models, read_only
from .omr_source import SITE_HOST

logger = logging.getLogger(__name__)

LIST_HOST = 'raw.githubusercontent.com'
LIST_URL = f'https://{LIST_HOST}/Ulef1005/brick-work/site-builds/site-builds.json'
LIST_FILE = 'data/site-builds/list.json'        # under the media root
REFUSED_FILE = 'data/site-builds/refused.json'  # under the media root
LIST_LIMIT = 5 * 1024 * 1024
NAME_LIMIT = 300                                # of `name` and `builder`
ADDRESS_LIMIT = 500
LASTMOD_LIMIT = 64
KEYS = ('page', 'lastmod', 'sets', 'name', 'builder', 'io_url', 'pdf')

LOCKED_WITH_PDF = 'The Studio file is locked. The instructions are on its page.'
LOCKED = 'The Studio file is locked.'
TOO_LARGE = 'This Studio file is too large for Brick Work. You can open it on its page.'
UNREADABLE = 'Brick Work cannot read this Studio file. You can open it on its page.'
SAME_FILE = 'This file is already on this set as "{}".'
NO_PARTS_LIBRARY = '3D models are not set up yet. Set them up first, then load this build.'
GONE = 'The file is no longer on the site.'
NO_ANSWER = 'Back of the Box Builds did not answer. Nothing was loaded.'
SWITCHED_OFF = 'Loading builds is switched off on this installation.'
FETCH_OFF = 'Fetching is switched off on this installation.'
READ_ONLY = 'This installation is read-only.'
CREDIT = 'Shown with the permission of Back of the Box Builds: credit, no money made.'

ADAPTER = None                                  # the test seam of the list
SITE_ADAPTER = None                             # the test seam of the builds' files

_GUARD = threading.Lock()                       # held only to find or make a page's lock
_PAGE_LOCKS = {}                                # page -> lock held from the download to the committed row
_NOTES_LOCK = threading.Lock()

# Printable ASCII without space, quotes, angle brackets and backslash. A full match: `urlsplit` drops tabs and newlines.
_ADDRESS = re.compile(r'https://' + re.escape(SITE_HOST) + r'(?::443)?/[!#-&(-;=?-\[\]-~]*')
_SET_NUMBER = re.compile(r'.+-[0-9]+')
_UPLOADED = re.compile(r'/uploads/([0-9]{4})/[0-9]{2}/')       # year and month of the upload, in a file's address
_OPEN_SINCE = 2024                              # many files uploaded before this year are locked with a password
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


def parse_list(raw):
    """`published`, the good `builds`, `left_out` bad entries and `repeated` duplicate pages; `OmrError` refuses the whole file."""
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
    builds, pages, left_out, repeated = [], set(), 0, 0
    for entry in data['builds']:
        build = _build(entry)
        if build is None:
            left_out += 1
        elif build['page'] in pages:
            repeated += 1
        else:
            pages.add(build['page'])
            builds.append(build)
    return {'published': data['published'], 'builds': builds, 'left_out': left_out, 'repeated': repeated}


def _parse(raw, _known):
    """`published` and the good builds of the file; `OmrError` refuses all of it."""
    parsed = parse_list(raw)
    if parsed['left_out']:
        logger.warning('Bad entries left out of the list of site builds: %d', parsed['left_out'])
    return {'published': parsed['published'], 'builds': parsed['builds']}


def _is_good(content):
    """A stored file has the shape `_parse` gives, and every build still passes the entry check."""
    return (
        type(content['format']) is int and _is_published(content['published']) and isinstance(content['builds'], list)
        and all(build is not None and _build(build) == build for build in content['builds'])
    )


LIST = omr_list.ListSpec(file=LIST_FILE, url=LIST_URL, limit=LIST_LIMIT, parse=_parse, is_good=_is_good, name='The list of site builds')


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


def list_state(db):
    """What is known of the stored list and whether a fetch may run now. No request."""
    content = omr_list.stored(db, LIST)
    if read_only.read_only():
        blocked = 'read_only'
    elif adapter() is None:
        blocked = 'switched_off'
    else:
        blocked = None
    return {
        'builds': len(content['builds']) if content is not None else None,
        'fetched_at': content['checked_at'] if content is not None else None,
        'blocked': blocked,
    }


def fetch_list(db):
    """Fetch the list now on the user's request, whatever its age or earlier failures."""
    if read_only.read_only():
        raise errors.ReadOnlyInstance(READ_ONLY)
    source = adapter()
    if source is None:
        raise errors.SourceDisabled(FETCH_OFF)
    try:
        content, changed = omr_list.fetch(db, LIST, source, request=lambda url, send: send())
    except omr_list.FAILURES as error:
        has_list = omr_list.stored(db, LIST) is not None
        raise errors.SourceError(_fetch_failure(error, has_list)) from None
    count = len(content['builds'])
    if not changed:
        return {'result': 'unchanged', 'message': 'The list is up to date.', 'builds': count, 'fetched_at': content['checked_at']}
    word = 'build' if count == 1 else 'builds'
    return {'result': 'fetched', 'message': f'The list has {count} {word}.', 'builds': count, 'fetched_at': content['checked_at']}


def _fetch_failure(error, has_list):
    """Log and give the message of one failed fetch of the list."""
    if isinstance(error, omr.OmrHttpStatus) and error.status == 404:
        if not has_list:
            return 'There is no list yet.'
        logger.warning('The list of site builds could not be fetched (%s: %s)', type(error).__name__, error)
        return 'GitHub has no list now. The stored list stays.'
    logger.warning('The list of site builds could not be fetched (%s: %s)', type(error).__name__, error)
    tail = 'The stored list stays.' if has_list else 'There is no list yet.'
    if isinstance(error, (omr_source.OverLimit, omr.OmrError)):
        return f'The list could not be read. {tail}'
    return f'GitHub did not answer. {tail}'


# --- loading a build ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Load:
    """What `prepare_load` gives: `prepared` for `own_models.record`, or None when the build is the live model `model_id` already."""

    prepared: dict | None
    model_id: int | None


def site_adapter():
    """The transport for the builds' files, or `None` when live fetching is off."""
    if not omr_source.allowed():
        return None
    return SITE_ADAPTER if SITE_ADAPTER is not None else omr_source.OmrSource(host=SITE_HOST)


def loading_allowed():
    """True when live fetching is on and the installation is not read-only."""
    return omr_source.allowed() and not read_only.read_only()


def for_set(db, item_id):
    """The builds of the set in the list's order: `page`, `name`, `builder`, `pdf`, `state` and `model_id`. No request.

    `state` is `loaded` (a live own model links to the page, `model_id` is its id), `locked` or `gone` (noted for this `lastmod`),
    `file`, `pdf` or `none`. An unknown item is NotFound."""
    builds = _of_item(db, item_id)
    return [{'page': build['page'], 'name': build['name'], 'builder': build['builder'], 'pdf': build['pdf'],
             'state': state, 'model_id': model_id}
            for build, (state, model_id) in zip(builds, _states(db, item_id, builds))]


def may_be_locked(db, item_id):
    """The pages of the set's builds whose file was uploaded before 2024, by the year in its address. A guess, and no request."""
    years = ((build['page'], _UPLOADED.search(build['io_url'] or '')) for build in _of_item(db, item_id))
    return {page for page, year in years if year and int(year[1]) < _OPEN_SINCE}


def prepare_load(db, root, item_id, page):
    """Download and prepare the build `page` of the set, as a `Load`. Call this outside a transaction. It writes no row.

    A page that is not a build of this set, or one without a file, is NotFound. Every other refusal is an error of `core.errors`."""
    _listed(db, item_id, page)                  # only a page of the list gets a lock
    with _page_lock(page):
        build = _listed(db, item_id, page)
        [(state, model_id)] = _states(db, item_id, [build])
        if state == 'loaded':
            return Load(None, model_id)
        if build['io_url'] is None:
            raise errors.NotFound()
        if read_only.read_only():
            raise errors.ReadOnlyInstance(READ_ONLY)
        source = site_adapter()
        if source is None:
            raise errors.SourceDisabled(SWITCHED_OFF)
        if state in ('locked', 'gone'):
            raise _noted_refusal(build, state)
        try:
            model_parts.require_library(db)     # before the download
        except errors.PartsLibraryMissing:
            raise errors.PartsLibraryMissing(NO_PARTS_LIBRARY) from None
        content = _download(db, source, build)
        return Load(_prepare(db, root, item_id, build, content), None)


def load(db, root, item_id, page, *, via, actor):
    """Gives `(model_id, event_id)` after loading the build `page` onto the set; `event_id` is None when it was loaded already.

    Call this outside a transaction. The page's lock is held until the row is committed, so a second caller finds it."""
    _listed(db, item_id, page)
    with _page_lock(page):
        found = prepare_load(db, root, item_id, page)
        if found.prepared is None:
            return found.model_id, None
        try:
            return own_models.record(db, found.prepared, via=via, actor=actor)
        except own_models.SameFile as error:    # another write came in between
            raise errors.SiteBuildSameFile(SAME_FILE.format(error.title)) from None


def _of_item(db, item_id):
    """The stored builds of the item's numbers, in the list's order."""
    label = items.label(db, item_id)
    numbers = {label.number} if label.at_provider else set()
    if label.bricklink and label.bricklink[0] == 'S':
        numbers.add(label.bricklink[1])
    content = omr_list.stored(db, LIST) if numbers else None
    if content is None:
        return []
    return [build for build in content['builds'] if not numbers.isdisjoint(build['sets'])]


def _listed(db, item_id, page):
    """The build `page` among those of the item; NotFound for anything else."""
    builds = _of_item(db, item_id)
    build = next((build for build in builds if build['page'] == page), None) if isinstance(page, str) else None
    if build is None:
        raise errors.NotFound()
    return build


def _states(db, item_id, builds):
    """`(state, model_id)` of each of the builds, with one query for the rows."""
    rows = db.execute("""SELECT id, link FROM main.set_model WHERE item_id=? AND origin='own' AND removed_at IS NULL
                         ORDER BY position DESC, id DESC""", (item_id,))
    loaded = {row['link']: row['id'] for row in rows}       # the last one wins: the first by position and id
    notes = _read_notes(_notes_path(db))
    states = []
    for build in builds:
        note = notes.get(build['page'])
        if build['page'] in loaded:
            states.append(('loaded', loaded[build['page']]))
        elif note is not None and note['lastmod'] == build['lastmod']:
            states.append((note['state'], None))
        else:
            states.append(('file' if build['io_url'] is not None else 'pdf' if build['pdf'] else 'none', None))
    return states


def _page_lock(page):
    with _GUARD:
        return _PAGE_LOCKS.setdefault(page, threading.RLock())


def _noted_refusal(build, state):
    """The error of a locked or gone file."""
    if state == 'gone':
        return errors.SiteBuildGone(GONE)
    return errors.SiteBuildLocked(LOCKED_WITH_PDF if build['pdf'] else LOCKED)


def _download(db, source, build):
    """The bytes of the build's file, with one request."""
    try:
        return source.fetch(build['io_url'], own_models.MAX_UPLOAD_BYTES)
    except omr_source.OverLimit:
        raise errors.SiteBuildTooLarge(TOO_LARGE) from None
    except omr.OmrHttpStatus as error:
        if error.status in (404, 410):
            _note(db, build, 'gone')
            raise _noted_refusal(build, 'gone') from None
        raise errors.SiteBuildNoAnswer(NO_ANSWER) from None
    except omr_list.FAILURES:
        raise errors.SiteBuildNoAnswer(NO_ANSWER) from None


def _prepare(db, root, item_id, build, content):
    """What `own_models.record` takes for the downloaded file, with the name, builder and link of the list."""
    try:
        prepared = own_models.prepare(db, root, item_id, content, _file_name(build['io_url']), name=_cut(build['name']),
                                      builder=_cut(build['builder'] or ''), licence=None, link=build['page'])
    except io_file.Locked:
        _note(db, build, 'locked')
        raise _noted_refusal(build, 'locked') from None
    except own_models.SameFile as error:
        raise errors.SiteBuildSameFile(SAME_FILE.format(error.title)) from None
    except errors.PartsLibraryMissing:
        raise errors.PartsLibraryMissing(NO_PARTS_LIBRARY) from None
    except errors.BrickWorkError:               # it is a ValueError too: it stays what it is
        raise
    except ValueError:
        raise errors.SiteBuildUnreadable(UNREADABLE) from None
    except RuntimeError:                        # the child that reads the model ended with an error, logged there
        raise errors.SiteBuildUnreadable(UNREADABLE) from None
    return dict(prepared, site_build=True)      # `record` gives it the list's credit


def _cut(value):
    """A text of the list, cut to what a model holds."""
    return value.strip()[:own_models.MAX_TEXT].strip()


def _file_name(url):
    """The last part of the address's path as the name of a Studio file."""
    name = unquote(urlsplit(url).path.rsplit('/', 1)[-1]).replace('\\', '/').rsplit('/', 1)[-1]
    name = ''.join(ch for ch in name if unicodedata.category(ch) not in _REFUSED_CATEGORIES and ch not in _BIDI)
    if not name.lower().endswith('.io'):
        name += '.io'
    return 'model.io' if name.lower() == '.io' else name


def _notes_path(db):
    return Path(omr_list.media_root(db)) / REFUSED_FILE


def _read_notes(path):
    """`{page: {'state', 'lastmod'}}` of the good notes; `{}` when the file cannot be read or has another shape."""
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(data, dict) or type(data.get('format')) is not int or data['format'] != 1 or not isinstance(data.get('pages'), dict):
        return {}
    return {page: entry for page, entry in data['pages'].items()
            if isinstance(entry, dict) and entry.get('state') in ('locked', 'gone') and isinstance(entry.get('lastmod'), str)}


def _note(db, build, state):
    """Keep that this build's file is locked or gone, and drop the pages that left the list. A failed write is only logged."""
    try:
        with _NOTES_LOCK:
            path = _notes_path(db)
            content = omr_list.stored(db, LIST)
            pages = _read_notes(path)
            if content is not None:             # without a readable list nothing can be said to have left it
                listed = {entry['page'] for entry in content['builds']}
                pages = {page: entry for page, entry in pages.items() if page in listed}
            pages[build['page']] = {'state': state, 'lastmod': build['lastmod']}
            path.parent.mkdir(parents=True, exist_ok=True)
            partial = path.with_name(f'{path.name}.{uuid.uuid4().hex}.part')
            try:
                with partial.open('w', encoding='utf-8') as output:
                    json.dump({'format': 1, 'pages': pages}, output)
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(partial, path)
            finally:
                partial.unlink(missing_ok=True)
    except OSError:
        logger.warning('The note of a refused site build could not be saved', exc_info=True)
