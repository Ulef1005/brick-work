"""Loading a site build on request (#1974): the states, the download, the refusals and the fixed credit. Invented builds only, no network."""
from contextlib import closing
from email.message import Message
import functools
from http.client import IncompleteRead
import io
import json
import logging
import os
from pathlib import Path
import socket
import threading
from types import SimpleNamespace
from urllib.error import HTTPError, URLError
from urllib.request import HTTPSHandler, build_opener
from urllib.response import addinfourl
import zipfile

import pytest

from brickwork.core import errors, model_parts, omr_list, omr_source, own_models, site_builds
from brickwork.core.connect import connect
from brickwork.core.instruction_sources import RetryAfter
from brickwork.core.media import media_root
from brickwork.store4.omr import OmrHttpStatus
from tests.app4 import Coll, coll, pair  # noqa: F401
from tests.model3d_helpers import _require_temp_media_root
from tests.test_model_parts import _library, _place, _set_flag_bit, _text
from tests.test_own_models import AS, LINK, _count, _io as _studio_file, _row, _undo
from tests.test_site_builds import SET, SITE, WAIT, Source, _build, _file, _refuse_network, _Response, _start

# Cache so the same content gives the same bytes across clock ticks.
_io = functools.cache(_studio_file)

MB = 1024 * 1024
PAGE = f'{SITE}/builds/invented-tower'
FILE = f'{SITE}/files/invented-tower.io'
FIXED = 'The builder and the link of this model stay: it comes from Back of the Box Builds.'
CHANGED = 'This model has changed since. Undo the later change first.'


@pytest.fixture(autouse=True)
def guard(monkeypatch):
    """Fetching on, nothing held, and any real opener or socket fails the test."""
    omr_list.reset()
    monkeypatch.setattr(site_builds, 'ADAPTER', None)
    monkeypatch.setattr(site_builds, 'SITE_ADAPTER', None)
    monkeypatch.setattr(omr_source, 'build_opener', lambda *args: SimpleNamespace(open=_refuse_network))
    monkeypatch.setattr(socket.socket, 'connect', _refuse_network)
    monkeypatch.setattr(socket, 'create_connection', _refuse_network)
    monkeypatch.setenv('BW_OMR_FETCH', '1')
    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    monkeypatch.delenv('BW_MEDIA_PATH', raising=False)
    yield
    omr_list.reset()


@pytest.fixture
def site(coll, pair, monkeypatch):  # noqa: F811
    """A set that has the number of the invented builds, the small parts library, and a stored list with one build."""
    root = Path(media_root(coll.db))
    _require_temp_media_root(root)
    _library(root)
    item = coll.local('set', 'Castle set')
    coll.link(item, SET, kind='S')
    coll.db.commit()
    found = SimpleNamespace(db=coll.db, root=root, item=item, pair=pair, coll=coll)
    _seed(monkeypatch, found, _build())
    return found


class Files:
    """The transport for the builds' files: replies taken in turn (bytes or an exception), and every request."""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def fetch(self, url, limit):
        self.calls.append((url, limit))
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply


def _seed(monkeypatch, site, *builds):
    """Store a new list with these builds."""
    omr_list.reset()
    (site.root / 'data' / 'site-builds' / 'list.json').unlink(missing_ok=True)
    monkeypatch.setattr(site_builds, 'ADAPTER', Source(_file(*builds)))
    assert site_builds.fetch_list(site.db)['result'] == 'fetched'


def _use(monkeypatch, *replies):
    files = Files(*replies)
    monkeypatch.setattr(site_builds, 'SITE_ADAPTER', files)
    return files


def _load(site, page=PAGE):
    return site_builds.load(site.db, site.root, site.item, page, **AS)


def _add(site, content=None, **details):
    return own_models.add(site.db, site.root, site.item, content or _io(), 'castle.io', **details, **AS)


def _entry(site, page=PAGE):
    return next(build for build in site_builds.for_set(site.db, site.item) if build['page'] == page)


def _own_tree(site):
    """Every file of the own models with its bytes, None when there is no folder."""
    folder = site.root / 'data' / 'models' / 'own'
    if not folder.exists():
        return None
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob('*') if path.is_file()}


def _notes(site):
    path = site.root / 'data' / 'site-builds' / 'refused.json'
    return json.loads(path.read_text()) if path.exists() else None


def _rows(site):
    return [dict(row) for row in site.db.execute('SELECT * FROM main.set_model ORDER BY id')]


def _events(site):
    return [(row['id'], row['field']) for row in site.db.execute("SELECT id, field FROM main.event WHERE entity_kind='set_model' ORDER BY id")]


def _credit(site, model_id):
    row = _row(site, model_id)
    return row['author'], row['link']


def _refused(site, kind, text, page=PAGE):
    """Loading is refused with exactly this error, and nothing is added: no row, no event, no file."""
    before = _rows(site), _events(site), _own_tree(site)
    with pytest.raises(kind) as refused:
        _load(site, page)
    assert type(refused.value) is kind
    assert str(refused.value) == text
    assert (_rows(site), _events(site), _own_tree(site)) == before
    assert not list((site.root / 'data' / 'site-builds').glob('*.part'))
    return refused.value


# --- loading ----------------------------------------------------------------------------------------


def test_a_load_makes_an_own_model_with_the_credit_of_the_list(monkeypatch, site):
    files = _use(monkeypatch, _io())
    jobs = _count(site, 'job')
    model_id, event_id = _load(site)
    row = _row(site, model_id)
    expected = {'item_id': site.item, 'origin': 'own', 'title': 'Invented Tower', 'author': 'Testa Builder', 'licence': 'CC BY 4.0',
                'link': PAGE, 'file_name': 'invented-tower.io', 'state': 'pending', 'removed_at': None}
    assert {name: row[name] for name in expected} == expected
    assert files.calls == [(FILE, 5 * MB)]
    assert _events(site) == [(event_id, 'add')]
    assert _count(site, 'job') == jobs + 1
    assert _entry(site) == {'page': PAGE, 'name': 'Invented Tower', 'builder': 'Testa Builder', 'pdf': True, 'state': 'loaded', 'model_id': model_id}
    _undo(site, event_id)
    assert _row(site, model_id)['removed_at'] is not None
    assert (_entry(site)['state'], _entry(site)['model_id']) == ('file', None)


def test_a_loaded_build_is_not_downloaded_again_also_with_fetching_off(monkeypatch, site):
    files = _use(monkeypatch, _io())
    model_id, _event = _load(site)
    events = _events(site)
    for off in (False, True):
        if off:
            monkeypatch.delenv('BW_OMR_FETCH')
        assert _load(site) == (model_id, None)
        assert site_builds.prepare_load(site.db, site.root, site.item, PAGE) == site_builds.Load(None, model_id)
    assert len(files.calls) == 1
    assert _events(site) == events


def test_no_builder_in_the_list_and_no_licence_in_the_file_stay_empty(monkeypatch, site):
    _seed(monkeypatch, site, _build(builder=None), _build('other', builder=None))
    _use(monkeypatch, _io(), _io(_text('0 Castle', _place(0)).encode()))
    first, _ = _load(site)
    assert (_row(site, first)['author'], _row(site, first)['licence']) == (None, 'CC BY 4.0')     # the file names Anna
    second, _ = _load(site, f'{SITE}/builds/other')
    assert (_row(site, second)['author'], _row(site, second)['licence']) == (None, None)


def test_long_names_of_the_list_are_cut(monkeypatch, site):
    _seed(monkeypatch, site, _build(name='n' * 119 + ' ' + 'm' * 100, builder='b' * 300))
    _use(monkeypatch, _io())
    model_id, _ = _load(site)
    assert (_row(site, model_id)['title'], _row(site, model_id)['author']) == ('n' * 119, 'b' * 120)


@pytest.mark.parametrize('path, file_name', [
    ('files/My%20Tower.io', 'My Tower.io'),
    ('files/tower.IO', 'tower.IO'),
    ('files/tower.zip', 'tower.zip.io'),
    ('files/tower.ldr', 'tower.ldr.io'),
    ('get?file=x.io', 'get.io'),
    ('files/', 'model.io'),
    ('files/.io', 'model.io'),
    ('files/%2F.io', 'model.io'),
    ('files/%00.io', 'model.io'),
    ('files/a%5Cb%2Ftower.io', 'tower.io'),
    ('files/%E2%80%AEtow%E2%80%A8er.io', 'tower.io'),
])
def test_the_file_name_comes_from_the_address(monkeypatch, site, path, file_name):
    _seed(monkeypatch, site, _build(io_url=f'{SITE}/{path}'))
    files = _use(monkeypatch, _io())
    model_id, _ = _load(site)
    assert _row(site, model_id)['file_name'] == file_name
    assert files.calls == [(f'{SITE}/{path}', 5 * MB)]


# --- the list of a set ------------------------------------------------------------------------------


def test_the_builds_of_a_set_and_their_states_in_list_order(monkeypatch, site):
    _seed(monkeypatch, site,
          _build('b', name='Gate', io_url=None, pdf=True),
          _build('elsewhere', sets=['1000-2']),
          _build('a', name='Wall', io_url=None, pdf=False, builder=None),
          _build())
    files = _use(monkeypatch)
    found = site_builds.for_set(site.db, site.item)
    assert [(build['name'], build['state'], build['model_id']) for build in found] == [
        ('Gate', 'pdf', None), ('Wall', 'none', None), ('Invented Tower', 'file', None)]
    assert all(set(build) == {'page', 'name', 'builder', 'pdf', 'state', 'model_id'} for build in found)
    assert files.calls == []


def test_a_set_is_looked_up_by_its_own_number_too_and_without_a_number_has_no_builds(monkeypatch, site):
    _seed(monkeypatch, site, _build(sets=['1000-1']))
    assert [build['page'] for build in site_builds.for_set(site.db, site.coll.item('sets', '1000-1'))] == [PAGE]
    plain = site.coll.local('set', 'Plain set')
    site.db.commit()
    assert site_builds.for_set(site.db, plain) == []
    with pytest.raises(errors.NotFound):
        site_builds.for_set(site.db, 999_999_999)


def test_a_removed_model_does_not_count_and_a_build_that_left_the_list_is_gone_from_it(monkeypatch, site):
    _use(monkeypatch, _io())
    model_id, _ = _load(site)
    own_models.remove(site.db, site.item, model_id, **AS)
    assert _entry(site)['state'] == 'file'
    own_models.restore(site.db, site.item, model_id, **AS)
    assert _entry(site)['state'] == 'loaded'
    row = _row(site, model_id)
    _seed(monkeypatch, site)
    assert site_builds.for_set(site.db, site.item) == []
    assert _row(site, model_id) == row


def test_of_two_live_models_with_the_page_the_first_counts(site):
    first, _ = _add(site, link=PAGE)
    second, _ = _add(site, _io(_text('0 Other', _place(0)).encode()), link=PAGE)
    assert first != second
    assert _entry(site)['model_id'] == first


@pytest.mark.parametrize('page', [f'{SITE}/builds/elsewhere', f'{SITE}/builds/unknown', f'{SITE}/builds/pdf-only', FILE, None, 7])
def test_only_a_build_of_this_set_with_a_file_can_be_loaded(monkeypatch, site, page):
    _seed(monkeypatch, site, _build(), _build('elsewhere', sets=['1000-2']), _build('pdf-only', io_url=None))
    files = _use(monkeypatch)
    _refused(site, errors.NotFound, 'Not found', page)
    assert files.calls == []


def test_an_unknown_item_is_not_found(monkeypatch, site):
    files = _use(monkeypatch)
    with pytest.raises(errors.NotFound):
        site_builds.load(site.db, site.root, 999_999_999, PAGE, **AS)
    assert files.calls == []


# --- refusals ---------------------------------------------------------------------------------------


def _zip_without_model():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as zf:
        zf.writestr('other.txt', 'nothing')
    return buffer.getvalue()


UNREADABLE = 'Brick Work cannot read this Studio file. You can open it on its page.'
NO_ANSWER = 'Back of the Box Builds did not answer. Nothing was loaded.'
GONE = 'The file is no longer on the site.'


@pytest.mark.parametrize('reply, changes, kind, text, code, status, note', [
    pytest.param(_set_flag_bit(_io()), {}, errors.SiteBuildLocked, 'The Studio file is locked. The instructions are on its page.',
                 'site_build_locked', 422, 'locked', id='locked with PDF'),
    pytest.param(_set_flag_bit(_io()), {'pdf': False}, errors.SiteBuildLocked, 'The Studio file is locked.',
                 'site_build_locked', 422, 'locked', id='locked'),
    pytest.param(omr_source.OverLimit('Response exceeds the download limit'), {}, errors.SiteBuildTooLarge,
                 'This Studio file is too large for Brick Work. You can open it on its page.', 'site_build_too_large', 422, None, id='over 5 MB'),
    pytest.param(b'not a zip', {}, errors.SiteBuildUnreadable, UNREADABLE, 'site_build_unreadable', 422, None, id='not a Studio file'),
    pytest.param(_zip_without_model(), {}, errors.SiteBuildUnreadable, UNREADABLE, 'site_build_unreadable', 422, None, id='no model'),
    pytest.param(_io(b'0 Castle\n'), {}, errors.SiteBuildUnreadable, UNREADABLE, 'site_build_unreadable', 422, None, id='no parts'),
    pytest.param(OmrHttpStatus(404), {}, errors.SiteBuildGone, GONE, 'site_build_gone', 422, 'gone', id='404'),
    pytest.param(OmrHttpStatus(410), {}, errors.SiteBuildGone, GONE, 'site_build_gone', 422, 'gone', id='410'),
    pytest.param(RetryAfter('30'), {}, errors.SiteBuildNoAnswer, NO_ANSWER, 'site_build_no_answer', 502, None, id='429'),
    pytest.param(OmrHttpStatus(500), {}, errors.SiteBuildNoAnswer, NO_ANSWER, 'site_build_no_answer', 502, None, id='500'),
    pytest.param(OmrHttpStatus(302), {}, errors.SiteBuildNoAnswer, NO_ANSWER, 'site_build_no_answer', 502, None, id='302'),
    pytest.param(OSError('down'), {}, errors.SiteBuildNoAnswer, NO_ANSWER, 'site_build_no_answer', 502, None, id='OSError'),
    pytest.param(URLError('down'), {}, errors.SiteBuildNoAnswer, NO_ANSWER, 'site_build_no_answer', 502, None, id='URLError'),
    pytest.param(IncompleteRead(b'', 5), {}, errors.SiteBuildNoAnswer, NO_ANSWER, 'site_build_no_answer', 502, None, id='cut off'),
    pytest.param(ValueError('Download took too long'), {}, errors.SiteBuildNoAnswer, NO_ANSWER, 'site_build_no_answer', 502, None, id='slow'),
])
def test_a_refused_download_adds_nothing(monkeypatch, site, reply, changes, kind, text, code, status, note):
    _seed(monkeypatch, site, _build(**changes))
    files = _use(monkeypatch, reply)
    error = _refused(site, kind, text)
    assert (error.code, error.status) == (code, status)
    assert files.calls == [(FILE, 5 * MB)]
    assert _notes(site) == (None if note is None else {'format': 1, 'pages': {PAGE: {'state': note, 'lastmod': '2026-12-01'}}})


@pytest.mark.parametrize('link', [None, LINK])
def test_the_same_file_added_by_hand_is_a_refusal(monkeypatch, site, link):
    _add(site, link=link)
    _use(monkeypatch, _io())
    error = _refused(site, errors.SiteBuildSameFile, 'This file is already on this set as "Castle".')
    assert (error.code, error.status) == ('site_build_same_file', 409)
    assert _notes(site) is None


def test_the_same_file_added_while_the_build_was_prepared_is_the_same_refusal(monkeypatch, site):
    prepare = own_models.prepare

    def raced(*args, **kwargs):
        prepared = prepare(*args, **kwargs)
        if kwargs.get('link') == PAGE:
            own_models.record(site.db, prepare(site.db, site.root, site.item, _io(), 'castle.io'), **AS)
        return prepared

    monkeypatch.setattr(own_models, 'prepare', raced)
    _use(monkeypatch, _io())
    with pytest.raises(errors.SiteBuildSameFile) as refused:
        _load(site)
    assert str(refused.value) == 'This file is already on this set as "Castle".'
    assert [row['link'] for row in _rows(site)] == [None]


@pytest.mark.parametrize('when', ['before the download', 'during the download'])
def test_a_missing_parts_library_is_said_in_the_words_of_the_build(monkeypatch, site, when):
    def lose():
        monkeypatch.setattr(model_parts.ldraw_library, 'current', lambda paths: None)

    class Losing(Files):
        def fetch(self, url, limit):
            lose()
            return super().fetch(url, limit)

    files = Losing(_io())
    monkeypatch.setattr(site_builds, 'SITE_ADAPTER', files)
    if when == 'before the download':
        lose()
    error = _refused(site, errors.PartsLibraryMissing, '3D models are not set up yet. Set them up first, then load this build.')
    assert (error.code, error.status) == ('parts_library_missing', 422)
    assert len(files.calls) == (0 if when == 'before the download' else 1)
    assert _notes(site) is None


@pytest.mark.parametrize('name, value, kind, text', [
    ('BW_OMR_FETCH', '0', errors.SourceDisabled, 'Loading builds is switched off on this installation.'),
    ('BW_READ_ONLY', '1', errors.ReadOnlyInstance, 'This installation is read-only.'),
])
def test_fetching_off_or_read_only_makes_no_request(monkeypatch, site, name, value, kind, text):
    files = _use(monkeypatch)
    assert site_builds.loading_allowed() is True
    monkeypatch.setenv(name, value)
    assert site_builds.loading_allowed() is False
    assert _entry(site)['state'] == 'file'
    _refused(site, kind, text)
    assert files.calls == []


# --- the notes --------------------------------------------------------------------------------------


@pytest.mark.parametrize('reply, noted, kind, text', [
    pytest.param(_set_flag_bit(_io()), 'locked', errors.SiteBuildLocked, 'The Studio file is locked. The instructions are on its page.',
                 id='locked'),
    pytest.param(OmrHttpStatus(404), 'gone', errors.SiteBuildGone, GONE, id='gone'),
])
def test_a_noted_build_is_refused_without_a_request_until_its_page_changes(monkeypatch, site, reply, noted, kind, text):
    files = _use(monkeypatch, reply, _io())
    _refused(site, kind, text)
    assert _entry(site)['state'] == noted
    _refused(site, kind, text)
    assert len(files.calls) == 1
    _seed(monkeypatch, site, _build(lastmod='2026-12-02'))
    assert _entry(site)['state'] == 'file'
    model_id, _ = _load(site)
    assert _entry(site)['model_id'] == model_id
    assert len(files.calls) == 2


def test_a_file_that_ends_the_reader_with_an_error_is_unreadable(monkeypatch, site):
    failed = SimpleNamespace(returncode=1, stdout=b'', stderr=b'KeyError')
    monkeypatch.setattr(model_parts.subprocess, 'run', lambda *args, **kwargs: failed)
    _use(monkeypatch, _io())
    _refused(site, errors.SiteBuildUnreadable, UNREADABLE)
    assert _notes(site) is None


def test_a_note_keeps_the_others_while_the_list_cannot_be_read(monkeypatch, site):
    other = f'{SITE}/builds/other'
    _seed(monkeypatch, site, _build(), _build('other'))
    _use(monkeypatch, OmrHttpStatus(404))
    _refused(site, errors.SiteBuildGone, GONE, other)
    with monkeypatch.context() as patch:
        patch.setattr(omr_list, 'stored', lambda *args: None)
        site_builds._note(site.db, _build(), 'locked')
    assert set(_notes(site)['pages']) == {PAGE, other}


def test_a_note_drops_the_pages_that_left_the_list(monkeypatch, site):
    other = f'{SITE}/builds/other'
    _use(monkeypatch, OmrHttpStatus(404), OmrHttpStatus(410))
    _refused(site, errors.SiteBuildGone, GONE)
    _seed(monkeypatch, site, _build('other'))
    _refused(site, errors.SiteBuildGone, GONE, other)
    assert _notes(site) == {'format': 1, 'pages': {other: {'state': 'gone', 'lastmod': '2026-12-01'}}}


@pytest.mark.parametrize('content', [
    b'{', b'[]', b'\xff\xfe', b'[' * 200_000,
    b'{"format": 2, "pages": {}}',
    b'{"format": true, "pages": {}}',
    b'{"format": 1, "pages": []}',
    json.dumps({'format': 1, 'pages': {PAGE: 'gone'}}).encode(),
    json.dumps({'format': 1, 'pages': {PAGE: {'state': ['gone'], 'lastmod': '2026-12-01'}}}).encode(),
    json.dumps({'format': 1, 'pages': {PAGE: {'state': 'other', 'lastmod': '2026-12-01'}}}).encode(),
    json.dumps({'format': 1, 'pages': {PAGE: {'state': 'gone', 'lastmod': 1}}}).encode(),
])
def test_an_unreadable_note_counts_as_none(monkeypatch, site, content):
    (site.root / 'data' / 'site-builds' / 'refused.json').write_bytes(content)
    assert _entry(site)['state'] == 'file'
    _use(monkeypatch, OmrHttpStatus(404))
    _refused(site, errors.SiteBuildGone, GONE)
    assert _notes(site) == {'format': 1, 'pages': {PAGE: {'state': 'gone', 'lastmod': '2026-12-01'}}}


def test_a_bad_entry_of_the_notes_is_ignored_and_the_rest_counts(monkeypatch, site):
    _seed(monkeypatch, site, _build(), _build('other'))
    pages = {PAGE: 7, f'{SITE}/builds/other': {'state': 'gone', 'lastmod': '2026-12-01'}}
    (site.root / 'data' / 'site-builds' / 'refused.json').write_text(json.dumps({'format': 1, 'pages': pages}))
    assert [build['state'] for build in site_builds.for_set(site.db, site.item)] == ['file', 'gone']


def test_a_note_that_cannot_be_written_still_refuses(monkeypatch, caplog, site):
    def broken(*args):
        raise OSError('full')

    _use(monkeypatch, OmrHttpStatus(404))
    with monkeypatch.context() as patch, caplog.at_level(logging.WARNING, logger=site_builds.__name__):
        patch.setattr(os, 'replace', broken)
        _refused(site, errors.SiteBuildGone, GONE)
    assert _notes(site) is None
    assert [record.getMessage() for record in caplog.records if record.name == site_builds.__name__] == [
        'The note of a refused site build could not be saved']


# --- the transport ----------------------------------------------------------------------------------


def test_the_transport_asks_for_the_address_of_the_list_without_a_referrer(monkeypatch, site):
    asked = []

    def opened(request, timeout=20):
        asked.append(request)
        return _Response(_io())

    monkeypatch.setattr(site_builds, 'SITE_ADAPTER', omr_source.OmrSource(host=site_builds.SITE_HOST, opener=opened))
    _load(site)
    assert [request.full_url for request in asked] == [FILE]
    assert not asked[0].has_header('Referer')
    assert site_builds.SITE_HOST == omr_source.SITE_HOST == 'www.backoftheboxbuilds.com'


@pytest.mark.parametrize('address', [
    'https://example.com/files/castle.io', 'http://www.backoftheboxbuilds.com/files/castle.io',
    'https://www.backoftheboxbuilds.com.example.com/castle.io', 'https://www.backoftheboxbuilds.com@example.com/castle.io',
    'https://www.backoftheboxbuilds.com:8443/castle.io'])
def test_the_transport_refuses_any_other_address_before_it_asks(address):
    asked = []
    source = omr_source.OmrSource(host=site_builds.SITE_HOST, opener=lambda request, timeout=20: asked.append(request))
    with pytest.raises(ValueError, match='Choose an HTTPS www.backoftheboxbuilds.com URL'):
        source.fetch(address, 5 * MB)
    assert asked == []


@pytest.mark.parametrize('stated', [True, False])
def test_the_transport_stops_over_5_mb(monkeypatch, site, stated):
    def opened(request, timeout=20):
        response = _Response(b' ' * (5 * MB + 1))
        if stated:
            response.headers = {'Content-Length': str(5 * MB + 1)}
        return response

    monkeypatch.setattr(site_builds, 'SITE_ADAPTER', omr_source.OmrSource(host=site_builds.SITE_HOST, opener=opened))
    _refused(site, errors.SiteBuildTooLarge, 'This Studio file is too large for Brick Work. You can open it on its page.')


def test_the_default_transport_does_not_follow_a_redirect(monkeypatch, site):
    asked = []

    class Server(HTTPSHandler):
        def https_open(self, request):
            asked.append(request.full_url)
            headers = Message()
            headers['Location'] = 'https://evil.test/elsewhere.io'
            answer = addinfourl(io.BytesIO(b''), headers, request.full_url, 302)
            answer.msg = 'moved'
            return answer

    monkeypatch.setattr(omr_source, 'build_opener', lambda *handlers: build_opener(*handlers, Server()))
    monkeypatch.setattr(omr_source, 'ADAPTER', Files())          # the OMR's seam is not this one
    _refused(site, errors.SiteBuildNoAnswer, NO_ANSWER)
    assert asked == [FILE]


def test_a_redirect_answered_as_an_error_is_no_answer(monkeypatch, site):
    def moved(request, timeout=20):
        raise HTTPError(FILE, 302, 'moved', None, None)

    monkeypatch.setattr(site_builds, 'SITE_ADAPTER', omr_source.OmrSource(host=site_builds.SITE_HOST, opener=moved))
    _refused(site, errors.SiteBuildNoAnswer, NO_ANSWER)


# --- threads and transactions -----------------------------------------------------------------------


class _Watched:
    """A lock that says when a thread has to wait for it."""

    def __init__(self, lock, waiting):
        self.lock, self.waiting = lock, waiting

    def __enter__(self):
        if not self.lock.acquire(blocking=False):
            self.waiting.set()
            assert self.lock.acquire(timeout=WAIT)

    def __exit__(self, *error):
        self.lock.release()


def test_two_threads_download_once_and_make_one_model(monkeypatch, site):
    entered, release, waiting = threading.Event(), threading.Event(), threading.Event()

    class Held(Files):
        def fetch(self, url, limit):
            entered.set()
            assert release.wait(WAIT)
            return super().fetch(url, limit)

    files = Held(_io())
    monkeypatch.setattr(site_builds, 'SITE_ADAPTER', files)
    page_lock = site_builds._page_lock
    monkeypatch.setattr(site_builds, '_page_lock', lambda page: _Watched(page_lock(page), waiting))

    def load():
        with closing(connect(site.pair)) as db:
            return site_builds.load(db, site.root, site.item, PAGE, **AS)

    first, first_result = _start(load)
    second = None
    try:
        assert entered.wait(WAIT)
        second, second_result = _start(load)
        assert waiting.wait(WAIT)
    finally:
        release.set()
        first.join(WAIT * 3)
        if second is not None:
            second.join(WAIT * 3)
    assert not first.is_alive() and not second.is_alive()
    [row] = _rows(site)
    [(event_id, field)] = _events(site)
    assert field == 'add'
    assert first_result == [(row['id'], event_id)]
    assert second_result == [(row['id'], None)]
    assert len(files.calls) == 1


def test_another_connection_can_write_during_the_download(monkeypatch, site):
    written = []

    class Writing(Files):
        def fetch(self, url, limit):
            assert not site.db.in_transaction
            with closing(connect(site.pair)) as other:
                other.execute('PRAGMA busy_timeout=50')
                Coll(other).setting('invented_probe', '1')
                other.commit()
                written.append(True)
            return super().fetch(url, limit)

    monkeypatch.setattr(site_builds, 'SITE_ADAPTER', Writing(_io()))
    _load(site)
    assert written == [True]


# --- the fixed credit -------------------------------------------------------------------------------


@pytest.mark.parametrize('details', [{'builder': 'Ben'}, {'builder': ''}, {'link': LINK}, {'link': ''}, {'name': 'Gate', 'builder': 'Ben'}])
def test_the_builder_and_link_of_a_loaded_model_cannot_be_changed(monkeypatch, site, details):
    _use(monkeypatch, _io())
    model_id, _ = _load(site)
    before = _row(site, model_id), _events(site)
    with pytest.raises(ValueError) as refused:
        own_models.change(site.db, site.item, model_id, **details, **AS)
    assert str(refused.value) == FIXED
    assert (_row(site, model_id), _events(site)) == before


def test_the_credit_stays_through_change_remove_restore_undo_and_adding_by_hand(monkeypatch, site):
    files = _use(monkeypatch, _io(), _io())
    model_id, _ = _load(site)
    credit = ('Testa Builder', PAGE)
    assert own_models.change(site.db, site.item, model_id, builder='Testa Builder', link=PAGE, **AS) is None
    changed = own_models.change(site.db, site.item, model_id, name='Gate', licence='Own words', builder='Testa Builder', **AS)
    assert _credit(site, model_id) == credit
    _undo(site, changed)
    removed = own_models.remove(site.db, site.item, model_id, **AS)
    _undo(site, removed)
    own_models.remove(site.db, site.item, model_id, **AS)
    own_models.restore(site.db, site.item, model_id, **AS)
    assert _credit(site, model_id) == credit
    own_models.remove(site.db, site.item, model_id, **AS)
    again, _ = _add(site, name='Mine', builder='Ben', licence='Own words', link=LINK)
    row = _row(site, again)
    assert (again, row['title'], row['licence'], row['author'], row['link']) == (model_id, 'Mine', 'Own words', *credit)
    own_models.remove(site.db, site.item, model_id, **AS)
    reloaded, _ = _load(site)
    assert reloaded == model_id and _credit(site, model_id) == credit
    assert _row(site, model_id)['title'] == 'Invented Tower'
    assert len(files.calls) == 2


def test_a_hand_added_link_on_the_site_fixes_the_credit_too(site):
    model_id, _ = _add(site, link='http://www.backoftheboxbuilds.com/builds/by-hand')
    with pytest.raises(ValueError) as refused:
        own_models.change(site.db, site.item, model_id, builder='Ben', **AS)
    assert str(refused.value) == FIXED


def test_loading_over_a_removed_hand_added_model_and_undo(monkeypatch, site):
    """Undo of the older steps waits while the load stands; Undo of the load gives the removed hand-added model back."""
    model_id, added = _add(site, builder='Ben', link=LINK)
    removed = own_models.remove(site.db, site.item, model_id, **AS)
    by_hand = _row(site, model_id)
    _use(monkeypatch, _io())
    again, loaded = _load(site)
    from_site = _row(site, model_id)
    assert again == model_id and len(_rows(site)) == 1
    assert (from_site['title'], from_site['author'], from_site['link'], from_site['removed_at']) == (
        'Invented Tower', 'Testa Builder', PAGE, None)
    for event_id in (added, removed):
        with pytest.raises(errors.UndoBlocked) as blocked:
            _undo(site, event_id)
        assert str(blocked.value) == CHANGED
    assert _row(site, model_id) == from_site
    _undo(site, loaded)
    assert _row(site, model_id) == by_hand


def test_undo_never_gives_a_live_loaded_model_another_credit(monkeypatch, site):
    _use(monkeypatch, _io())
    model_id, loaded = _load(site)
    removed = own_models.remove(site.db, site.item, model_id, **AS)
    _again, added = _add(site, builder='Ben', link=LINK)
    credit = ('Testa Builder', PAGE)
    for event_id in (loaded, removed):
        with pytest.raises(errors.UndoBlocked) as blocked:
            _undo(site, event_id)
        assert str(blocked.value) == CHANGED
        assert _credit(site, model_id) == credit
    for event_id in (added, removed, loaded):
        _undo(site, event_id)
        assert _credit(site, model_id) == credit
    assert _row(site, model_id)['removed_at'] is not None
