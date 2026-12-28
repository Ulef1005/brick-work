"""The list of site builds (#1343, #1975): its parser, the on-request fetch and the transport. Invented builds only, no network."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from email.message import Message
from http.client import HTTPException
import io
import json
import logging
import threading
from types import SimpleNamespace
from urllib.error import HTTPError, URLError
from urllib.request import HTTPSHandler, build_opener
from urllib.response import addinfourl

from flask import Flask
import pytest

from brickwork.core import drainer, errors, omr_list, omr_source, site_builds
from brickwork.core.connect import connect
from brickwork.core.instruction_sources import RetryAfter
from brickwork.store4 import omr
from brickwork.store4.omr import OmrHttpStatus
from tests.app4 import Coll, coll, pair  # noqa: F401

SITE = 'https://www.backoftheboxbuilds.com'
SET = '6085-1'
WAIT = 10                                       # seconds a thread may take before a test fails


def _build(slug='invented-tower', **changes):
    return {'page': f'{SITE}/builds/{slug}', 'lastmod': '2026-12-01', 'sets': [SET], 'name': 'Invented Tower', 'builder': 'Testa Builder',
            'io_url': f'{SITE}/files/{slug}.io', 'pdf': True, **changes}


def _file(*builds, **top):
    return json.dumps({'format': 1, 'published': '2026-12-27T08:00:00Z', 'builds': list(builds), **top}).encode()


class Source:
    """The adapter: replies taken in turn (bytes, None for "not changed", or an exception), and the validators each request sent."""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def fetch_list(self, url, limit, *, etag=None, last_modified=None):
        assert (url, limit) == (site_builds.LIST_URL, site_builds.LIST_LIMIT)
        self.calls.append((etag, last_modified))
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        if reply is None:
            return None
        return {'body': reply, 'etag': f'"{len(self.calls)}"', 'last_modified': f'date {len(self.calls)}'}


class Held(Source):
    """A source whose request stays open until the test releases it."""

    def __init__(self, *replies):
        super().__init__(*replies)
        self.entered, self.release = threading.Event(), threading.Event()

    def fetch_list(self, *args, **kwargs):
        self.entered.set()
        self.release.wait(WAIT)
        return super().fetch_list(*args, **kwargs)


class HeldOmr:
    """The same for the LDraw list, which then fails."""

    def __init__(self):
        self.entered, self.release = threading.Event(), threading.Event()

    def fetch_list(self, *args, **kwargs):
        self.entered.set()
        self.release.wait(WAIT)
        raise URLError('down')


def _refuse_network(*args, **kwargs):
    raise AssertionError('a test tried to reach the network')


@pytest.fixture(autouse=True)
def state(monkeypatch, tmp_path):
    """Fetching on, nothing held, the list in `tmp_path` and a clock the test moves."""
    omr_list.reset()
    monkeypatch.setattr(site_builds, 'ADAPTER', None)
    monkeypatch.setattr(omr_source, 'build_opener', lambda *args: SimpleNamespace(open=_refuse_network))
    monkeypatch.setenv('BW_OMR_FETCH', '1')
    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    monkeypatch.delenv('BW_MEDIA_PATH', raising=False)
    clock = SimpleNamespace(now=datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc), path=tmp_path / 'data' / 'site-builds' / 'list.json')
    clock.later = lambda **delta: setattr(clock, 'now', clock.now + timedelta(**delta))
    monkeypatch.setattr(omr_list, 'media_root', lambda db: tmp_path)
    monkeypatch.setattr(omr_list, 'utcnow', lambda: clock.now)
    yield clock
    omr_list.reset()


def _use(monkeypatch, *replies):
    source = Source(*replies)
    monkeypatch.setattr(site_builds, 'ADAPTER', source)
    return source


def _seed(monkeypatch, *builds):
    """A stored list, made through a fetch."""
    _use(monkeypatch, _file(*(builds or (_build(),))))
    assert site_builds.fetch_list(None)['result'] == 'fetched'


def _names(number=SET):
    return [build['name'] for build in site_builds.builds_for(None, number)]


# --- the parser and the stored list -----------------------------------------------------------------


def test_a_valid_file_is_stored_and_answers_by_set(monkeypatch, state):
    full = _build()
    bare = _build('invented-gate', name='Invented Gate', builder=None, io_url=None, pdf=False, sets=[SET, '1000-2'], extra='ignored')
    _use(monkeypatch, _file(full, bare, more='ignored'))
    assert site_builds.builds_for(None, SET) == []
    assert site_builds.fetch_list(None) == {
        'result': 'fetched', 'message': 'The list has 2 builds.', 'builds': 2, 'fetched_at': '2026-12-28T12:00:00.000Z',
    }
    assert site_builds.builds_for(None, SET) == [full, {key: bare[key] for key in site_builds.KEYS}]
    assert _names('1000-2') == ['Invented Gate']
    assert _names('9999-1') == []
    stored = json.loads(state.path.read_text())
    assert set(stored) == {'format', 'checked_at', 'etag', 'last_modified', 'published', 'builds'}
    assert (stored['checked_at'], stored['etag'], stored['published']) == ('2026-12-28T12:00:00.000Z', '"1"', '2026-12-27T08:00:00Z')
    omr_list.reset()
    assert _names() == ['Invented Tower', 'Invented Gate']


def test_an_empty_list_is_valid_and_replaces_the_old_one(monkeypatch, state):
    _seed(monkeypatch)
    _use(monkeypatch, _file())
    assert site_builds.fetch_list(None) == {
        'result': 'fetched', 'message': 'The list has 0 builds.', 'builds': 0, 'fetched_at': '2026-12-28T12:00:00.000Z',
    }
    assert _names() == []
    assert json.loads(state.path.read_text())['builds'] == []


BAD_ENTRIES = {
    'not an object': 'a build',
    'missing key': {key: value for key, value in _build('b').items() if key != 'builder'},
    'pdf not a bool': _build('b', pdf=1),
    'lastmod null': _build('b', lastmod=None),
    'page http': _build('b', page='http://www.backoftheboxbuilds.com/builds/b'),
    'page other host': _build('b', page='https://backoftheboxbuilds.com/builds/b'),
    'page longer host': _build('b', page=f'{SITE}.evil.test/builds/b'),
    'page user': _build('b', page='https://user@www.backoftheboxbuilds.com/builds/b'),
    'page port': _build('b', page=f'{SITE}:8443/builds/b'),
    'page no slash': _build('b', page=SITE),
    'page space': _build('b', page=f'{SITE}/a b'),
    'page newline': _build('b', page=f'{SITE}/a\nb'),
    'page tab': _build('b', page=f'{SITE}/a\tb'),
    'page quote': _build('b', page=f'{SITE}/a"b'),
    'page angle': _build('b', page=f'{SITE}/a<b'),
    'page backslash': _build('b', page=f'{SITE}/a\\b'),
    'page too long': _build('b', page=f'{SITE}/' + 'a' * 500),
    'io_url other host': _build('b', io_url='https://evil.test/b.io'),
    'io_url number': _build('b', io_url=7),
    'name empty': _build('b', name=''),
    'name blank': _build('b', name='  '),
    'name long': _build('b', name='n' * 301),
    'name control': _build('b', name='a\x07b'),
    'name surrogate': _build('b', name='a\ud800b'),
    'name line separator': _build('b', name='a\u2028b'),
    'name override': _build('b', name='a\u202eb'),
    'builder isolate': _build('b', builder='a\u2066b'),
    'builder blank': _build('b', builder=' '),
    'lastmod long': _build('b', lastmod='1' * 65),
    'sets empty': _build('b', sets=[]),
    'sets missing': _build('b', sets=None),
    'sets text': _build('b', sets=SET),
    'set without version': _build('b', sets=[SET, '6085']),
    'set letters after dash': _build('b', sets=['6085-a']),
    'set space': _build('b', sets=['60 85-1']),
    'set number': _build('b', sets=[6085]),
}


@pytest.mark.parametrize('entry', [pytest.param(value, id=name) for name, value in BAD_ENTRIES.items()])
def test_a_bad_entry_is_left_out_and_the_rest_stays(monkeypatch, caplog, entry):
    _use(monkeypatch, _file(_build(), entry))
    with caplog.at_level(logging.WARNING, logger=site_builds.__name__):
        site_builds.fetch_list(None)
    assert _names() == ['Invented Tower']
    assert [r.getMessage() for r in caplog.records] == ['Bad entries left out of the list of site builds: 1']


def test_several_bad_entries_give_one_line_and_the_limits_are_allowed(monkeypatch, caplog):
    edge = _build('edge', name='n' * 300, lastmod='1' * 64, page=f'{SITE}:443/' + 'a' * (500 - len(f'{SITE}:443/')))
    _use(monkeypatch, _file(None, edge, 7, []))
    with caplog.at_level(logging.WARNING, logger=site_builds.__name__):
        site_builds.fetch_list(None)
    assert _names() == ['n' * 300]
    assert [r.getMessage() for r in caplog.records] == ['Bad entries left out of the list of site builds: 3']


def test_the_first_good_entry_of_a_page_wins(monkeypatch, caplog):
    _use(monkeypatch, _file(_build(name=''), _build(name='First'), _build(name='Second')))
    with caplog.at_level(logging.WARNING, logger=site_builds.__name__):
        site_builds.fetch_list(None)
    assert _names() == ['First']
    assert [r.getMessage() for r in caplog.records] == ['Bad entries left out of the list of site builds: 1']


def test_parse_list_counts_bad_and_repeated_entries_without_logging(caplog):
    raw = _file(_build(name=''), _build(name='First'), _build(name='Second'), 'bad')
    with caplog.at_level(logging.DEBUG):
        parsed = site_builds.parse_list(raw)
    assert parsed == {
        'published': '2026-12-27T08:00:00Z',
        'builds': [_build(name='First')],
        'left_out': 2,
        'repeated': 1,
    }
    assert caplog.records == []


@pytest.mark.parametrize('body', [
    pytest.param(_file(format=2), id='unknown format'),
    pytest.param(_file(format=True), id='format true'),
    pytest.param(_file(format=1.0), id='format float'),
    pytest.param(_file(published=None), id='no time'),
    pytest.param(_file(published='2026-12-27T08:00:00'), id='no zone'),
    pytest.param(_file(published='2026-12-27T08:00:00+01:00'), id='not UTC'),
    pytest.param(_file(published='2026-13-27T08:00:00Z'), id='no such month'),
    pytest.param(_file(builds={}), id='builds not a list'),
    pytest.param(b'[]', id='not an object'),
    pytest.param(b'<html></html>', id='not JSON'),
    pytest.param(b'\xff\xfe', id='not UTF-8'),
    pytest.param(b'[' * 200_000, id='deep nesting'),
])
def test_a_refused_file_leaves_the_stored_list(monkeypatch, state, body):
    _seed(monkeypatch)
    before = state.path.read_bytes()
    _use(monkeypatch, body)
    with pytest.raises(errors.SourceError) as exc_info:
        site_builds.fetch_list(None)
    assert str(exc_info.value) == 'The list could not be read. The stored list stays.'
    assert state.path.read_bytes() == before
    assert _names() == ['Invented Tower']


class _Response(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.headers, self.status = {}, 200


def test_a_file_over_the_size_limit_leaves_the_stored_list(monkeypatch, state):
    _seed(monkeypatch)
    before = state.path.read_bytes()
    body = _file() + b' ' * site_builds.LIST_LIMIT
    monkeypatch.setattr(site_builds, 'ADAPTER', omr_source.OmrSource(host=site_builds.LIST_HOST, opener=lambda r, timeout=20: _Response(body)))
    with pytest.raises(errors.SourceError) as exc_info:
        site_builds.fetch_list(None)
    assert str(exc_info.value) == 'The list could not be read. The stored list stays.'
    assert state.path.read_bytes() == before
    assert _names() == ['Invented Tower']


def _edited(change):
    def edit(raw):
        data = json.loads(raw)
        change(data)
        return json.dumps(data).encode()
    return edit


@pytest.mark.parametrize('edit', [
    pytest.param(lambda raw: raw[:-10], id='cut off'),
    pytest.param(lambda raw: b'[]', id='not an object'),
    pytest.param(lambda raw: b'[' * 200_000, id='deep nesting'),
    pytest.param(_edited(lambda d: d.update(format=True)), id='format'),
    pytest.param(_edited(lambda d: d.update(checked_at='yesterday')), id='time'),
    pytest.param(_edited(lambda d: d.update(etag=1)), id='etag'),
    pytest.param(_edited(lambda d: d.pop('published')), id='published'),
    pytest.param(_edited(lambda d: d.update(builds={})), id='builds'),
    pytest.param(_edited(lambda d: d['builds'].append(None)), id='null build'),
    pytest.param(_edited(lambda d: d['builds'][0].update(page='https://evil.test/x')), id='bad build'),
])
def test_a_broken_stored_file_counts_as_none(monkeypatch, state, edit):
    _seed(monkeypatch)
    state.path.write_bytes(edit(state.path.read_bytes()))
    assert _names() == []
    assert site_builds.list_state(None) == {'builds': None, 'fetched_at': None, 'blocked': None}
    source = _use(monkeypatch, _file(_build()))
    assert site_builds.fetch_list(None)['result'] == 'fetched'
    assert source.calls == [(None, None)]
    assert _names() == ['Invented Tower']


def test_changing_a_returned_build_does_not_change_the_cache(monkeypatch):
    _seed(monkeypatch)
    [build] = site_builds.builds_for(None, SET)
    build['name'] = 'Changed'
    build['sets'].append('1-1')
    assert site_builds.builds_for(None, SET) == [_build()]
    assert _names('1-1') == []


# --- when it asks ------------------------------------------------------------------------------------


@pytest.mark.parametrize('age', [None, 0, 400], ids=['no list', 'fresh list', 'old list'])
def test_drain_never_fetches_the_list(monkeypatch, state, pair, age):
    if age is not None:
        _seed(monkeypatch)
        if age:
            state.later(days=age)
    source = _use(monkeypatch)
    drainer.drain_once(pair)
    drainer.drain_once(pair)
    assert source.calls == []


def test_a_list_checked_in_the_future_is_still_fetched(monkeypatch, state):
    _seed(monkeypatch)
    state.later(days=-1)
    source = _use(monkeypatch, None)
    assert site_builds.fetch_list(None) == {
        'result': 'unchanged', 'message': 'The list is up to date.', 'builds': 1, 'fetched_at': '2026-12-27T12:00:00.000Z',
    }
    assert len(source.calls) == 1
    assert json.loads(state.path.read_text())['checked_at'] == '2026-12-27T12:00:00.000Z'


def test_two_calls_in_turn_make_two_requests_and_failures_do_not_pause(monkeypatch):
    source = _use(monkeypatch, URLError('down'), _file(_build()), _file(_build()))
    with pytest.raises(errors.SourceError) as exc_info:
        site_builds.fetch_list(None)
    assert str(exc_info.value) == 'GitHub did not answer. There is no list yet.'
    assert site_builds.fetch_list(None)['result'] == 'fetched'
    assert site_builds.fetch_list(None)['result'] == 'unchanged'
    assert len(source.calls) == 3


class Odd(Exception):
    """An exception `copy.copy` cannot rebuild."""

    def __init__(self, first, second):
        super().__init__(first + second)


@pytest.mark.parametrize('error', [
    pytest.param(RetryAfter('30'), id='retry-after'),
    pytest.param(URLError('down'), id='network'),
    pytest.param(HTTPException('cut'), id='http'),
    pytest.param(OmrHttpStatus(500), id='status'),
    pytest.param(ValueError('Download took too long'), id='transport'),
    pytest.param(RuntimeError('unexpected'), id='unexpected'),
    pytest.param(RecursionError('deep'), id='recursion'),
    pytest.param(Odd('a', 'b'), id='not copyable'),
])
def test_a_failing_fetch_keeps_the_list_and_reports_the_error(monkeypatch, state, caplog, error):
    _seed(monkeypatch)
    before = state.path.read_bytes()
    source = _use(monkeypatch, error, _file(_build()))
    with caplog.at_level(logging.WARNING, logger=site_builds.__name__):
        if isinstance(error, omr_list.FAILURES):
            with pytest.raises(errors.SourceError) as exc_info:
                site_builds.fetch_list(None)
            assert str(exc_info.value) == 'GitHub did not answer. The stored list stays.'
            lines = [r for r in caplog.records if r.name == site_builds.__name__]
            assert len(lines) == 1
            assert lines[0].getMessage() == f'The list of site builds could not be fetched ({type(error).__name__}: {error})'
            assert lines[0].exc_info is None
        else:
            with pytest.raises(type(error)):
                site_builds.fetch_list(None)
    assert state.path.read_bytes() == before
    assert _names() == ['Invented Tower']
    assert site_builds.fetch_list(None)['result'] == 'unchanged'
    assert len(source.calls) == 2


@pytest.mark.parametrize('failure, prefix', [
    pytest.param(omr_source.OverLimit('too big'), 'The list could not be read.', id='over limit'),
    pytest.param(omr.OmrError('bad'), 'The list could not be read.', id='bad file'),
    pytest.param(URLError('down'), 'GitHub did not answer.', id='no answer'),
])
@pytest.mark.parametrize('stored', [False, True], ids=['no list', 'stored list'])
def test_failure_texts_with_and_without_a_stored_list(monkeypatch, state, caplog, failure, prefix, stored):
    if stored:
        _seed(monkeypatch)
        before = state.path.read_bytes()
    _use(monkeypatch, failure)
    tail = 'The stored list stays.' if stored else 'There is no list yet.'
    with caplog.at_level(logging.WARNING, logger=site_builds.__name__):
        with pytest.raises(errors.SourceError) as exc_info:
            site_builds.fetch_list(None)
    assert str(exc_info.value) == f'{prefix} {tail}'
    assert len(caplog.records) == 1
    assert caplog.records[0].exc_info is None
    if stored:
        assert state.path.read_bytes() == before
    else:
        assert not state.path.exists()


def test_an_error_that_cannot_be_copied_is_raised_again_in_the_pause():
    error = Odd('a', 'b')
    moment = omr_list.utcnow()
    assert omr_list._shared((moment, moment, omr_list._copied(error), None), moment) is error


def test_another_connection_can_write_during_the_request(monkeypatch, pair):
    written = []

    class Writing(Source):
        def fetch_list(self, *args, **kwargs):
            with closing(connect(pair)) as other:
                other.execute('PRAGMA busy_timeout=0')
                Coll(other).setting('invented_probe', '1')
                written.append(True)
            return super().fetch_list(*args, **kwargs)

    monkeypatch.setattr(site_builds, 'ADAPTER', Writing(_file()))
    with closing(connect(pair)) as db:
        assert site_builds.fetch_list(db)['result'] == 'fetched'
    assert written == [True]


# --- what stops it -----------------------------------------------------------------------------------


def test_a_404_leaves_the_stored_list(monkeypatch, state, caplog):
    _seed(monkeypatch)
    before = state.path.read_bytes()
    error = OmrHttpStatus(404)
    _use(monkeypatch, error)
    with caplog.at_level(logging.WARNING, logger=site_builds.__name__):
        with pytest.raises(errors.SourceError) as exc_info:
            site_builds.fetch_list(None)
    assert str(exc_info.value) == 'GitHub has no list now. The stored list stays.'
    assert len(caplog.records) == 1
    assert caplog.records[0].exc_info is None
    assert caplog.records[0].getMessage() == f'The list of site builds could not be fetched (OmrHttpStatus: {error})'
    assert state.path.read_bytes() == before
    assert _names() == ['Invented Tower']


def test_a_404_without_a_list_is_silent(monkeypatch, state, caplog):
    _use(monkeypatch, OmrHttpStatus(404))
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(errors.SourceError) as exc_info:
            site_builds.fetch_list(None)
    assert str(exc_info.value) == 'There is no list yet.'
    assert caplog.records == []
    assert not state.path.exists()


@pytest.mark.parametrize('how, kind, text, blocked', [
    ('switch unset', errors.SourceDisabled, site_builds.FETCH_OFF, 'switched_off'),
    ('environment', errors.ReadOnlyInstance, site_builds.READ_ONLY, 'read_only'),
    ('app config', errors.ReadOnlyInstance, site_builds.READ_ONLY, 'read_only'),
    ('both', errors.ReadOnlyInstance, site_builds.READ_ONLY, 'read_only'),
])
def test_fetching_off_or_read_only_makes_no_request(monkeypatch, state, how, kind, text, blocked):
    _seed(monkeypatch)
    before = state.path.read_bytes()
    source = _use(monkeypatch)
    app = Flask(__name__)
    if how in ('switch unset', 'both'):
        monkeypatch.delenv('BW_OMR_FETCH')
        assert site_builds.adapter() is None
    if how in ('environment', 'both'):
        monkeypatch.setenv('BW_READ_ONLY', '1')
    elif how == 'app config':
        app.config['BW_READ_ONLY'] = True
    with app.app_context():
        assert site_builds.list_state(None) == {'builds': 1, 'fetched_at': '2026-12-28T12:00:00.000Z', 'blocked': blocked}
        with pytest.raises(kind) as exc_info:
            site_builds.fetch_list(None)
        assert str(exc_info.value) == text
        assert _names() == ['Invented Tower']
    assert source.calls == []
    assert state.path.read_bytes() == before


def test_not_changed_renews_the_age_and_keeps_the_builds(monkeypatch, state):
    source = _use(monkeypatch, _file(_build()), None, _file(_build()))
    assert site_builds.fetch_list(None) == {
        'result': 'fetched', 'message': 'The list has 1 build.', 'builds': 1, 'fetched_at': '2026-12-28T12:00:00.000Z',
    }
    before = json.loads(state.path.read_text())
    state.later(days=8)
    assert site_builds.fetch_list(None) == {
        'result': 'unchanged', 'message': 'The list is up to date.', 'builds': 1, 'fetched_at': '2027-01-05T12:00:00.000Z',
    }
    assert json.loads(state.path.read_text()) == {**before, 'checked_at': '2027-01-05T12:00:00.000Z'}
    state.later(days=1)
    assert site_builds.fetch_list(None) == {
        'result': 'unchanged', 'message': 'The list is up to date.', 'builds': 1, 'fetched_at': '2027-01-06T12:00:00.000Z',
    }
    after = json.loads(state.path.read_text())
    assert after['checked_at'] == '2027-01-06T12:00:00.000Z'
    assert after['etag'] == '"3"'
    assert source.calls == [(None, None), ('"1"', 'date 1'), ('"1"', 'date 1')]
    assert _names() == ['Invented Tower']


def test_not_changed_without_a_list_is_a_failure(monkeypatch, state):
    _use(monkeypatch, None)
    with pytest.raises(errors.SourceError) as exc_info:
        site_builds.fetch_list(None)
    assert str(exc_info.value) == 'The list could not be read. There is no list yet.'
    assert not state.path.exists()


# --- threads -----------------------------------------------------------------------------------------


def _start(function):
    """A thread running `function`, and the list its result (or exception) goes into."""
    result = []

    def run():
        try:
            result.append(function())
        except Exception as error:
            result.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, result


def _answer(function):
    """What `function` answers on another thread; fails when it waits."""
    thread, result = _start(function)
    thread.join(WAIT / 2)
    assert not thread.is_alive()
    return result[0]


def test_reading_does_not_wait_for_a_running_request(monkeypatch, state):
    _seed(monkeypatch)
    source = Held(_file())
    monkeypatch.setattr(site_builds, 'ADAPTER', source)
    thread, _result = _start(lambda: site_builds.fetch_list(None))
    try:
        assert source.entered.wait(WAIT)
        assert _answer(_names) == ['Invented Tower']
        assert _answer(lambda: site_builds.list_state(None)) == {
            'builds': 1, 'fetched_at': '2026-12-28T12:00:00.000Z', 'blocked': None,
        }
    finally:
        source.release.set()
        thread.join(WAIT)
    assert _names() == []


class DownOmr:
    def fetch_list(self, url, limit, **validators):
        assert url == omr.LIST_URL
        raise URLError('down')


def _models():
    return omr_list.models_for(None, DownOmr(), '1-1', request=lambda url, send: send())


def test_a_slow_ldraw_request_does_not_block_the_site_list(monkeypatch):
    _use(monkeypatch, _file(_build()))
    slow = HeldOmr()
    thread, _result = _start(lambda: omr_list.models_for(None, slow, '1-1', request=lambda url, send: send()))
    try:
        assert slow.entered.wait(WAIT)
        assert _answer(lambda: site_builds.fetch_list(None)['result']) == 'fetched'
    finally:
        slow.release.set()
        thread.join(WAIT)


def test_a_slow_site_request_does_not_block_the_ldraw_list(monkeypatch):
    source = Held(_file())
    monkeypatch.setattr(site_builds, 'ADAPTER', source)
    thread, _result = _start(lambda: site_builds.fetch_list(None))
    try:
        assert source.entered.wait(WAIT)
        assert isinstance(_answer(_models), URLError)
    finally:
        source.release.set()
        thread.join(WAIT)


class _WatchedLock:
    """A lock that says when a thread has to wait for it."""

    def __init__(self, lock, waiting):
        self.lock, self.waiting = lock, waiting

    def __enter__(self):
        if not self.lock.acquire(blocking=False):
            self.waiting.set()
            assert self.lock.acquire(timeout=WAIT)

    def __exit__(self, *error):
        self.lock.release()


@pytest.mark.parametrize('reply', [pytest.param(_file(_build()), id='success'), pytest.param(URLError('down'), id='failure')])
def test_two_threads_make_one_request(monkeypatch, reply):
    source = Held(reply)
    monkeypatch.setattr(site_builds, 'ADAPTER', source)
    waiting = threading.Event()
    real_lock = omr_list._lock

    def watched_lock(table, path):
        lock = real_lock(table, path)
        return _WatchedLock(lock, waiting) if table is omr_list._REQUEST_LOCKS else lock

    monkeypatch.setattr(omr_list, '_lock', watched_lock)
    first, first_result = _start(lambda: site_builds.fetch_list(None))
    second = None
    try:
        assert source.entered.wait(WAIT)
        second, second_result = _start(lambda: site_builds.fetch_list(None))
        assert waiting.wait(WAIT)
    finally:
        source.release.set()
        first.join(WAIT)
        if second is not None:
            second.join(WAIT)
    assert len(source.calls) == 1
    if isinstance(reply, BaseException):
        assert len(first_result) == len(second_result) == 1
        assert type(first_result[0]) is errors.SourceError and type(second_result[0]) is errors.SourceError
        assert str(first_result[0]) == str(second_result[0]) == 'GitHub did not answer. There is no list yet.'
    else:
        assert first_result == second_result == [
            {'result': 'fetched', 'message': 'The list has 1 build.', 'builds': 1, 'fetched_at': '2026-12-28T12:00:00.000Z'},
        ]


# --- the transport and the drainer's sleep -----------------------------------------------------------


def test_the_list_url_is_the_github_file():
    assert site_builds.LIST_URL == 'https://raw.githubusercontent.com/Ulef1005/brick-work/site-builds/site-builds.json'


def test_the_transport_allows_only_the_list_host():
    host = site_builds.LIST_HOST
    source = omr_source.OmrSource(host=host, opener=lambda r, timeout=20: _Response(b'ok'))
    for url in (site_builds.LIST_URL, f'https://{host}:443/Ulef1005/brick-work/site-builds/site-builds.json'):
        assert source.fetch_list(url, 1024)['body'] == b'ok'
    for url in (f'http://{host}/x', 'https://library.ldraw.org/x', 'https://evil.test/x', f'https://user@{host}/x',
                f'https://{host}:8443/x'):
        with pytest.raises(ValueError, match=host):
            source.fetch_list(url, 1024)


def test_the_transport_refuses_a_redirect():
    def moved(request, timeout=20):
        raise HTTPError(site_builds.LIST_URL, 302, 'moved', None, None)

    with pytest.raises(OmrHttpStatus) as exc_info:
        omr_source.OmrSource(host=site_builds.LIST_HOST, opener=moved).fetch_list(site_builds.LIST_URL, 1024)
    assert str(exc_info.value) == f'{site_builds.LIST_HOST} returned HTTP 302'
    with pytest.raises(OmrHttpStatus) as exc_info:
        omr_source.OmrSource(opener=moved).fetch_list(omr.LIST_URL, 1024)
    assert str(exc_info.value) == 'OMR returned HTTP 302'


def test_a_redirect_counts_as_no_answer(monkeypatch, state):
    def moved(request, timeout=20):
        raise HTTPError(site_builds.LIST_URL, 302, 'moved', None, None)

    monkeypatch.setattr(site_builds, 'ADAPTER', omr_source.OmrSource(host=site_builds.LIST_HOST, opener=moved))
    with pytest.raises(errors.SourceError) as exc_info:
        site_builds.fetch_list(None)
    assert str(exc_info.value) == 'GitHub did not answer. There is no list yet.'
    assert not state.path.exists()


@pytest.mark.parametrize('host, url', [(site_builds.LIST_HOST, site_builds.LIST_URL), ('library.ldraw.org', omr.LIST_URL)])
def test_the_real_opener_does_not_follow_a_redirect(monkeypatch, host, url):
    asked = []

    class Server(HTTPSHandler):
        def https_open(self, request):
            asked.append(request.full_url)
            headers = Message()
            headers['Location'] = f'https://{host}/elsewhere.json'
            answer = addinfourl(io.BytesIO(b''), headers, request.full_url, 302)
            answer.msg = 'moved'
            return answer

    monkeypatch.setattr(omr_source, 'build_opener', lambda *handlers: build_opener(*handlers, Server()))
    with pytest.raises(OmrHttpStatus, match='302'):
        omr_source.OmrSource(host=host).fetch_list(url, 1024)
    assert asked == [url]


def test_the_default_transport_refuses_the_list_host():
    with pytest.raises(ValueError, match='library.ldraw.org'):
        omr_source.OmrSource().fetch_list(site_builds.LIST_URL, 1024)
    assert isinstance(site_builds.adapter(), omr_source.OmrSource)


@pytest.mark.parametrize('old', [False, True], ids=['missing', 'old'])
def test_a_missing_or_old_list_alone_keeps_no_worker_alive(monkeypatch, state, pair, old):
    if old:
        _seed(monkeypatch)
        state.later(days=400)
    with closing(connect(pair)) as db:
        assert drainer.poll_delay(db) is None
        assert not drainer.pending(db)
