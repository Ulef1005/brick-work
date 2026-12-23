"""The OMR's list: its parser, the shared once-a-day copy (#1811), the model file header and the HTTPS transport."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.message import Message
from http.client import HTTPException
import io
import json
import logging
from pathlib import Path
import time
from urllib.error import HTTPError, URLError

import pytest

from brickwork.core import omr_list, omr_source
from brickwork.core.instruction_sources import RetryAfter
from brickwork.core.sources.base import USER_AGENT
from brickwork.store4 import omr
from brickwork.store4.omr import OmrError, OmrHttpStatus, parse_list, read_header

SAMPLE = Path(__file__).resolve().parent / 'fixtures' / 'omr' / 'omr-sample.csv'
FILES = 'https://library.ldraw.org/media/omr_models'
HEADER = 'set_number,set_name,model_name,model_url,missing_parts,missing_patterns,missing_stickers\n'


def _row(number='1-1', name='Set', title='Main Model', url=f'{FILES}/1/1-1.mpd?v=17', parts='false', patterns='false', stickers='false'):
    return f'{number},{name},{title},{url},{parts},{patterns},{stickers}\n'


def _csv(*rows):
    return (HEADER + ''.join(rows)).encode()


def _sets(count):
    """A list of the sets 1-1, 2-1, ... with one model each, whose id is the number."""
    return _csv(*(_row(number=f'{n}-1', url=f'{FILES}/{n}/{n}-1.mpd?v=17') for n in range(1, count + 1)))


@pytest.fixture
def short_lists(monkeypatch):
    monkeypatch.setattr(omr, 'MIN_ROWS', 1)


# --- parse_list -------------------------------------------------------------------------------------


def test_parse_list_of_real_rows(short_lists):
    sets = parse_list(SAMPLE.read_bytes())
    assert set(sets) == {'42044-1', '10179-1', '6608-1', '10183-1', '4883-1', '6085-1'}
    assert sets['42044-1'] == [{
        'omr_id': 1,
        'file': '42044-1.mpd',
        'url': 'https://library.ldraw.org/media/omr_models/1/42044-1.mpd',
        'title': 'Main Model',
        'flags': ['stickers'],
    }]
    assert sets['10179-1'][0]['flags'] == ['missing_parts', 'stickers']
    assert sets['6085-1'][0]['flags'] == []
    assert [(m['omr_id'], m['file'], m['flags']) for m in sets['10183-1']] == [
        (998, '10183-1.mpd', []),
        (1002, '10183-1_Caboose.mpd', ['alternate']),
        (1003, '10183-1_Flatcar-with-Truck.mpd', ['alternate']),
        (1019, '10183-1_Pig%27s-nose-train.mpd', ['alternate']),
    ]
    assert sets['10183-1'][3]['url'] == 'https://library.ldraw.org/media/omr_models/1019/10183-1_Pig%27s-nose-train.mpd'


def test_parse_list_puts_the_main_model_first_then_by_id(short_lists):
    assert [m['title'] for m in parse_list(SAMPLE.read_bytes())['4883-1']] == ['Main Model', 'Advanced Build 4WD']
    raw = _csv(*(_row(title=title, url=f'{FILES}/{n}/m{n}.mpd') for n, title in ((30, 'C'), (4, 'B'), (50, 'Main Model'))))
    assert [m['omr_id'] for m in parse_list(raw)['1-1']] == [50, 4, 30]


def test_parse_list_keeps_the_highest_id_of_a_file_name_listed_twice(short_lists):
    assert [m['omr_id'] for m in parse_list(SAMPLE.read_bytes())['6608-1']] == [1136]
    newer_first = _csv(_row(url=f'{FILES}/9/a.mpd'), _row(url=f'{FILES}/2/a.mpd'))
    assert [m['url'] for m in parse_list(newer_first)['1-1']] == [f'{FILES}/9/a.mpd']


def test_parse_list_flags_bom_quotes_and_url_without_a_version(short_lists):
    raw = b'\xef\xbb\xbf' + _csv(_row(name='"A, ""B"""', title='"Truck,\n  small"', url=f'{FILES}/10/a(1)+%20.mpd', parts='true', patterns='true', stickers='true'))
    assert parse_list(raw) == {'1-1': [{
        'omr_id': 10,
        'file': 'a(1)+%20.mpd',
        'url': f'{FILES}/10/a(1)+%20.mpd',
        'title': 'Truck, small',
        'flags': ['alternate', 'missing_parts', 'patterns', 'stickers'],
    }]}


GOOD = _row(number='2-1', url=f'{FILES}/2/2-1.mpd?v=17')


@pytest.mark.parametrize('raw', [
    pytest.param(_csv(GOOD, _row(name='Caf\xe9')).decode().encode('latin-1'), id='encoding'),
    pytest.param(b'', id='empty'),
    pytest.param(b'<html><body>Moved</body></html>\n', id='html'),
    pytest.param((GOOD + _row()).encode(), id='no header'),
    pytest.param(_csv(GOOD).replace(b'missing_parts,missing_patterns', b'missing_patterns,missing_parts'), id='other column order'),
    pytest.param(_csv(GOOD).replace(b'missing_stickers\n', b'missing_stickers,extra\n'), id='extra column in the header'),
    pytest.param(_csv(GOOD, _row().replace(',false\n', '\n')), id='too few columns'),
    pytest.param(_csv(GOOD, _row().replace('\n', ',x\n')), id='too many columns'),
    pytest.param(_csv(GOOD, '\n', _row()), id='blank line'),
    pytest.param(_csv(GOOD, _row(number='')), id='empty set number'),
    pytest.param(_csv(GOOD, _row(number='  ')), id='blank set number'),
    pytest.param(_csv(GOOD, _row(title='')), id='empty model name'),
    pytest.param(_csv(GOOD, _row(title=' ')), id='blank model name'),
    pytest.param(_csv(GOOD, _row(parts='True')), id='parts flag'),
    pytest.param(_csv(GOOD, _row(patterns='')), id='patterns flag'),
    pytest.param(_csv(GOOD, _row(stickers='1')), id='stickers flag'),
    pytest.param(_csv(GOOD, _row())[:-1], id='cut off at the end of a row'),
    pytest.param(_csv(GOOD, '1-1,"Set\n'), id='unterminated quote'),
    pytest.param(_csv(GOOD, _row(name='"Set"x')), id='text after a quote'),
])
def test_parse_list_refuses_the_whole_list(short_lists, raw):
    assert set(parse_list(_csv(GOOD, _row()))) == {'1-1', '2-1'}
    with pytest.raises(OmrError):
        parse_list(raw)


@pytest.mark.parametrize('url', [
    '',
    'http://library.ldraw.org/media/omr_models/1/a.mpd',
    'https://evil.test/media/omr_models/1/a.mpd',
    'https://user@library.ldraw.org/media/omr_models/1/a.mpd',
    'https://library.ldraw.org:443/media/omr_models/1/a.mpd',
    'https://library.ldraw.org/media/other/1/a.mpd',
    f' {FILES}/1/a.mpd',
    f'{FILES}/1/a.png',
    f'{FILES}/1/sub/a.mpd',
    f'{FILES}/x/a.mpd',
    f'{FILES}/{"1" * 10}/a.mpd',
    f'{FILES}/1/a.mpd?v=',
    f'{FILES}/1/a.mpd?v=1x',
    f'{FILES}/1/a.mpd?w=1',
    f'{FILES}/1/a.mpd?v=1&x=2',
    f'{FILES}/1/a.mpd#x',
    f'{FILES}/1/.mpd',
    f'{FILES}/1/a b.mpd',
    f'{FILES}/1/{"a" * 121}.mpd',
    *(f'{FILES}/1/{stem}.mpd' for stem in ('a..b', 'a%2fb', 'a%5cb', '%2e%2e', 'a%2e%2eb', '%2e', '.', 'a%00b', 'a%0ab', 'a%7fb')),
])
def test_parse_list_refuses_another_model_url(short_lists, url):
    with pytest.raises(OmrError):
        parse_list(_csv(GOOD, _row(url=url)))


def test_parse_list_refuses_a_short_list(monkeypatch):
    assert omr.MIN_ROWS == 1000
    with pytest.raises(OmrError):
        parse_list(_sets(999))
    assert len(parse_list(_sets(1000))) == 1000
    monkeypatch.setattr(omr, 'MIN_ROWS', 1)
    with pytest.raises(OmrError):
        parse_list(_sets(7), previous=10)
    assert len(parse_list(_sets(8), previous=10)) == 8


def test_parse_list_error_text_is_short(short_lists):
    for row in (_row(url='https://evil.test/' + 'a' * 50_000), _row(url=f'{FILES}/1/{"a" * 50_000}.mpd'), _row(parts='x' * 50_000)):
        with pytest.raises(OmrError) as exc_info:
            parse_list(_csv(row))
        assert len(str(exc_info.value)) < 300


# --- the shared list --------------------------------------------------------------------------------


class ListSource:
    """The adapter: replies taken in turn (bytes, None for "not changed", or an exception), and the validators each request sent."""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def fetch_list(self, url, limit, *, etag=None, last_modified=None):
        assert (url, limit) == (omr.LIST_URL, omr.LIST_LIMIT)
        self.calls.append((etag, last_modified))
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        if reply is None:
            return None
        return {'body': reply, 'etag': f'"{len(self.calls)}"', 'last_modified': f'date {len(self.calls)}'}


class Shared:
    """The list in one media folder, with a clock the test moves."""

    def __init__(self, root):
        self.path = root / 'data' / 'omr' / 'list.json'
        self.now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
        self.spaced = []

    def later(self, **delta):
        self.now += timedelta(**delta)

    def request(self, url, send):
        self.spaced.append(url)
        return send()

    def models(self, source, number='1-1'):
        return omr_list.models_for(None, source, number, request=self.request)

    def stored(self):
        return json.loads(self.path.read_text())


@pytest.fixture
def shared(monkeypatch, tmp_path, short_lists):
    omr_list.reset()
    state = Shared(tmp_path)
    monkeypatch.setattr(omr_list, 'media_root', lambda db: tmp_path)
    monkeypatch.setattr(omr_list, 'utcnow', lambda: state.now)
    yield state
    omr_list.reset()


def test_one_request_answers_every_set_for_a_day(shared):
    source = ListSource(_sets(10))
    assert [m['file'] for m in shared.models(source, '3-1')] == ['3-1.mpd']
    assert shared.models(source, '99-1') == []
    shared.later(hours=23, minutes=59)
    assert shared.models(source, '4-1')[0]['omr_id'] == 4
    assert source.calls == [(None, None)]
    assert shared.spaced == [omr.LIST_URL]
    stored = shared.stored()
    assert set(stored) == {'format', 'checked_at', 'etag', 'last_modified', 'rows', 'sets'}
    assert (stored['checked_at'], stored['etag'], stored['last_modified'], stored['rows']) == ('2026-12-23T12:00:00.000Z', '"1"', 'date 1', 10)
    assert [path.name for path in shared.path.parent.iterdir()] == ['list.json']


def test_the_stored_list_answers_after_a_restart(shared):
    shared.models(ListSource(_sets(10)))
    omr_list.reset()
    source = ListSource()
    assert [m['omr_id'] for m in shared.models(source, '2-1')] == [2]
    assert source.calls == []


def test_a_list_with_a_file_name_twice_is_read_back(shared):
    shared.models(ListSource(SAMPLE.read_bytes()))
    omr_list.reset()
    assert [m['omr_id'] for m in shared.models(ListSource(), '6608-1')] == [1136]


def test_the_second_day_asks_again_and_takes_the_new_list(shared):
    source = ListSource(_sets(10), _sets(11))
    assert shared.models(source, '11-1') == []
    shared.later(hours=24)
    assert [m['omr_id'] for m in shared.models(source, '11-1')] == [11]
    assert source.calls == [(None, None), ('"1"', 'date 1')]
    assert (shared.stored()['etag'], shared.stored()['rows']) == ('"2"', 11)


def test_not_changed_keeps_the_list_for_another_day(shared):
    source = ListSource(_sets(10), None, None)
    shared.models(source)
    before = shared.stored()
    shared.later(hours=25)
    assert [m['omr_id'] for m in shared.models(source, '2-1')] == [2]
    assert shared.stored() == {**before, 'checked_at': '2026-12-24T13:00:00.000Z'}
    shared.later(hours=23)
    shared.models(source)
    assert len(source.calls) == 2
    shared.later(hours=1)
    shared.models(source)
    assert source.calls[2] == ('"1"', 'date 1')


def test_a_list_checked_in_the_future_is_asked_for_again(shared):
    source = ListSource(_sets(10), None)
    shared.models(source)
    shared.later(days=-2)
    shared.models(source)
    assert len(source.calls) == 2


FAILURES = [
    pytest.param(RetryAfter('30'), RetryAfter, id='retry-after'),
    pytest.param(URLError('down'), OSError, id='network'),
    pytest.param(HTTPException('cut'), HTTPException, id='http'),
    pytest.param(OmrHttpStatus(500), OmrHttpStatus, id='status'),
    pytest.param(ValueError('Download took too long'), ValueError, id='transport'),
    pytest.param(b'<html></html>\n', OmrError, id='not a list'),
    pytest.param(_sets(10)[:-20], OmrError, id='cut off'),
]


@pytest.mark.parametrize('reply', [*(pytest.param(p.values[0], id=p.id) for p in FAILURES), pytest.param(_sets(7), id='shrunken')])
def test_a_failure_goes_on_with_the_last_good_list(shared, caplog, reply):
    source = ListSource(_sets(10), reply, _sets(12))
    shared.models(source)
    before = shared.path.read_bytes()
    shared.later(hours=25)
    with caplog.at_level(logging.WARNING, logger=omr_list.__name__):
        assert [m['omr_id'] for m in shared.models(source, '9-1')] == [9]
        shared.later(minutes=59)
        assert [m['omr_id'] for m in shared.models(source, '9-1')] == [9]
    assert len(source.calls) == 2
    assert len([r for r in caplog.records if r.name == omr_list.__name__]) == 1
    assert shared.path.read_bytes() == before
    shared.later(minutes=1)
    assert [m['omr_id'] for m in shared.models(source, '12-1')] == [12]
    assert len(source.calls) == 3


def test_a_long_retry_after_is_followed_with_a_last_good_list(shared):
    source = ListSource(_sets(10), RetryAfter('10800'), None)
    shared.models(source)
    shared.later(hours=25)
    shared.models(source)
    shared.later(hours=2, minutes=59)
    assert shared.models(source) != []
    assert len(source.calls) == 2
    shared.later(minutes=1)
    shared.models(source)
    assert len(source.calls) == 3


@pytest.mark.parametrize('reply, kind', FAILURES)
def test_a_failure_without_a_list_is_raised_and_shared(shared, reply, kind):
    source = ListSource(reply, _sets(10))
    with pytest.raises(kind):
        shared.models(source)
    shared.later(seconds=29)
    for _ in range(3):
        with pytest.raises(kind):
            shared.models(source)
    assert len(source.calls) == 1
    assert not shared.path.exists()
    shared.later(minutes=10)
    assert shared.models(source) != []
    assert len(source.calls) == 2


def test_a_shared_status_keeps_its_number(shared):
    source = ListSource(OmrHttpStatus(500))
    for _ in range(2):
        with pytest.raises(OmrHttpStatus) as exc_info:
            shared.models(source)
        assert exc_info.value.status == 500


def test_a_shared_retry_after_says_how_long_is_left(shared):
    source = ListSource(RetryAfter('7200'), _sets(10))
    with pytest.raises(RetryAfter):
        shared.models(source)
    shared.later(hours=1)
    with pytest.raises(RetryAfter) as exc_info:
        shared.models(source)
    assert exc_info.value.value == '3600'
    shared.later(hours=1)
    assert shared.models(source) != []


def test_not_changed_without_a_list_is_a_failure(shared):
    with pytest.raises(OmrError):
        shared.models(ListSource(None))


def _edited(change):
    def edit(raw):
        data = json.loads(raw)
        change(data)
        return json.dumps(data).encode()
    return edit


@pytest.mark.parametrize('edit', [
    pytest.param(lambda raw: raw[:-10], id='cut off'),
    pytest.param(lambda raw: b'[]', id='not an object'),
    pytest.param(lambda raw: b'\xff\xfe', id='encoding'),
    pytest.param(_edited(lambda d: d.update(format=99)), id='format'),
    pytest.param(_edited(lambda d: d.update(checked_at='yesterday')), id='time'),
    pytest.param(_edited(lambda d: d.update(sets={}, rows=0)), id='no sets'),
    pytest.param(_edited(lambda d: d.update(sets={'1-1': []}, rows=0)), id='only an empty set'),
    pytest.param(_edited(lambda d: d['sets'].update({'99-1': []})), id='a set without models'),
    pytest.param(_edited(lambda d: d['sets'].pop('5-1')), id='a set is gone'),
    pytest.param(_edited(lambda d: d['sets']['1-1'][0].update(file='../1-1.mpd', url=f'{omr.FILES_URL}/1/../1-1.mpd')), id='path'),
    pytest.param(_edited(lambda d: d['sets']['1-1'][0].update(url='https://evil.test/1-1.mpd')), id='foreign address'),
    pytest.param(_edited(lambda d: d['sets']['1-1'][0].update(flags=['odd'])), id='flag'),
])
def test_a_broken_stored_list_counts_as_none(shared, edit):
    shared.models(ListSource(_sets(10)))
    good = shared.stored()
    shared.path.write_bytes(edit(shared.path.read_bytes()))
    source = ListSource(_sets(10))
    assert [m['omr_id'] for m in shared.models(source, '1-1')] == [1]
    assert source.calls == [(None, None)]                # not conditional: "not changed" would leave nothing to read
    assert shared.stored() == good


def test_a_stored_list_far_too_short_counts_as_none(shared, monkeypatch):
    shared.models(ListSource(_sets(10)))
    omr_list.reset()
    monkeypatch.setattr(omr, 'MIN_ROWS', 11)
    source = ListSource(_sets(11))
    shared.models(source)
    assert source.calls == [(None, None)]


def _disk_full(*args):
    raise OSError(28, 'No space left on device')


def test_a_failed_write_answers_from_memory(shared, monkeypatch, caplog):
    source = ListSource(_sets(10), _sets(11))
    with monkeypatch.context() as patch:
        patch.setattr(omr_list.os, 'replace', _disk_full)
        with caplog.at_level(logging.WARNING, logger=omr_list.__name__):
            assert shared.models(source) != []
        assert any('could not be saved' in r.getMessage() for r in caplog.records)
        assert [m['omr_id'] for m in shared.models(source, '2-1')] == [2]
        assert len(source.calls) == 1
        assert list(shared.path.parent.iterdir()) == []
    shared.later(hours=25)
    assert [m['omr_id'] for m in shared.models(source, '11-1')] == [11]
    assert shared.stored()['rows'] == 11


def test_a_failed_write_over_an_old_list_uses_the_new_one(shared, monkeypatch):
    source = ListSource(_sets(10), _sets(11))
    shared.models(source)
    shared.later(hours=25)
    monkeypatch.setattr(omr_list.os, 'replace', _disk_full)
    for _ in range(2):
        assert [m['omr_id'] for m in shared.models(source, '11-1')] == [11]
    assert len(source.calls) == 2
    assert shared.stored()['rows'] == 10


def test_threads_share_one_request(shared):
    class Slow(ListSource):
        def fetch_list(self, *args, **kwargs):
            reply = super().fetch_list(*args, **kwargs)
            time.sleep(0.05)
            return reply

    source = Slow(_sets(10))
    with ThreadPoolExecutor(5) as pool:
        found = list(pool.map(lambda n: shared.models(source, f'{n}-1')[0]['omr_id'], range(1, 6)))
    assert found == [1, 2, 3, 4, 5]
    assert len(source.calls) == 1


def test_retry_after_reads_seconds_dates_and_limits():
    moment = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
    for value, seconds in (('120', 120), ('0', 1), ('-5', 1), ('9999999', 86400), (None, 60), ('soon', 60),
                           ('Wed, 23 Dec 2026 12:05:00 GMT', 300), ('Wed, 23 Dec 2026 11:00:00 GMT', 1)):
        assert omr_list.retry_after(value, moment) == timedelta(seconds=seconds), value


# --- the model file header --------------------------------------------------------------------------


def test_read_header(tmp_path):
    ccal = tmp_path / 'ccal.mpd'
    ccal.write_bytes(
        b'\xef\xbb\xbf0 Author: Stefan Frenz [smf]\n'
        b'0 !LICENSE Redistributable under CCAL version 2.0 : see CAreadme.txt\n'
    )
    assert read_header(ccal) == {'author': 'Stefan Frenz [smf]', 'licence': 'CC BY 2.0'}

    ccby4 = tmp_path / 'ccby4.mpd'
    ccby4.write_text(
        '0 Author: Alice\n'
        '0 !LICENSE Redistributable under CC BY 4.0 : see CAreadme.txt\n',
        encoding='utf-8',
    )
    assert read_header(ccby4) == {'author': 'Alice', 'licence': 'CC BY 4.0'}

    custom = tmp_path / 'custom.mpd'
    long_author = 'A' * 150
    long_licence = 'L' * 150
    custom.write_text(f'0 Author: {long_author}\n0 !LICENSE {long_licence}\n', encoding='utf-8')
    assert read_header(custom) == {'author': 'A' * 120, 'licence': 'L' * 120}

    none_file = tmp_path / 'empty.mpd'
    none_file.write_bytes(b'0 // comment \xff\n1 16 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n')
    assert read_header(none_file) == {'author': None, 'licence': None}

    blank_file = tmp_path / 'blank.mpd'
    blank_file.write_text('0 Author:   \n0 !LICENSE   \n0 Author: Later\n', encoding='utf-8')
    assert read_header(blank_file) == {'author': None, 'licence': None}

    late_file = tmp_path / 'late.mpd'
    late_file.write_text(('0 // pad\n' * 100) + '0 Author: Too Late\n', encoding='utf-8')
    assert read_header(late_file) == {'author': None, 'licence': None}

    long_line = tmp_path / 'long_line.mpd'
    long_line.write_text('0 // ' + ('x' * (100 * 4096)) + '0 Author: Too Far\n', encoding='utf-8')
    assert read_header(long_line) == {'author': None, 'licence': None}

    long_line_mid = tmp_path / 'long_line_mid.mpd'
    long_line_mid.write_text('0 // ' + ('x' * 4096) + '0 Author: Same Line\n', encoding='utf-8')
    assert read_header(long_line_mid) == {'author': None, 'licence': None}


# --- the transport ----------------------------------------------------------------------------------


class _FakeResponse(io.BytesIO):
    def __init__(self, data, headers=None, status=200):
        super().__init__(data)
        self.headers = headers or {}
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


MODEL_URL = f'{FILES}/1303/164-1.mpd'


def _http_error(code, headers=None):
    msg = Message()
    for key, value in (headers or {}).items():
        msg[key] = value
    return HTTPError(MODEL_URL, code, 'err', msg, None)


def _raise_opener(err):
    def _open(request, timeout=20):
        raise err

    return _open


@pytest.mark.parametrize('method', ['fetch', 'fetch_list'])
def test_omr_source_rules_hold_for_files_and_the_list(method):
    seen_headers = []

    def ok_opener(request, timeout=20):
        seen_headers.append(request.get_header('User-agent'))
        return _FakeResponse(b'0 ok')

    def body(reply):
        return reply if method == 'fetch' else reply['body']

    fetch = getattr(omr_source.OmrSource(), method)
    assert body(fetch(MODEL_URL, 1024, opener=ok_opener)) == b'0 ok'
    assert body(fetch('https://library.ldraw.org:443/omr.csv', 1024, opener=ok_opener)) == b'0 ok'
    assert seen_headers == [USER_AGENT, USER_AGENT]

    for bad_url in (
        'http://library.ldraw.org/omr.csv',
        'https://example.com/omr.csv',
        'https://user@library.ldraw.org/omr.csv',
        'https://library.ldraw.org:8443/omr.csv',
    ):
        with pytest.raises(ValueError):
            fetch(bad_url, 1024, opener=ok_opener)

    with pytest.raises(RetryAfter) as exc_429:
        fetch(MODEL_URL, 1024, opener=_raise_opener(_http_error(429, {'Retry-After': '15'})))
    assert exc_429.value.value == '15'

    with pytest.raises(RetryAfter):
        fetch(MODEL_URL, 1024, opener=_raise_opener(_http_error(429)))

    with pytest.raises(RetryAfter) as exc_503:
        fetch(MODEL_URL, 1024, opener=_raise_opener(_http_error(503, {'Retry-After': '30'})))
    assert exc_503.value.value == '30'

    for status in (302, 304, 404, 503):
        with pytest.raises(OmrHttpStatus) as exc_status:
            fetch(MODEL_URL, 1024, opener=_raise_opener(_http_error(status)))
        assert exc_status.value.status == status

    # Body over limit (via Content-Length and streamed bytes)
    with pytest.raises(ValueError):
        fetch(MODEL_URL, 10, opener=lambda r, timeout=20: _FakeResponse(b'x', {'Content-Length': '11'}))
    with pytest.raises(ValueError):
        fetch(MODEL_URL, 10, opener=lambda r, timeout=20: _FakeResponse(b'x' * 11))

    # Body shorter than its Content-Length
    with pytest.raises(HTTPException):
        fetch(MODEL_URL, 1024, opener=lambda r, timeout=20: _FakeResponse(b'lis', {'Content-Length': '4'}))

    # Total timeout exceeded
    ticks = iter([0.0, 400.0])
    with pytest.raises(ValueError):
        fetch(MODEL_URL, 1024, opener=ok_opener, monotonic=lambda: next(ticks))


def test_fetch_list_sends_the_validators_and_returns_the_new_ones():
    seen = []

    def opener(request, timeout=20):
        seen.append((request.get_header('If-none-match'), request.get_header('If-modified-since')))
        return _FakeResponse(b'list', {'Content-Length': '4', 'ETag': '"new"', 'Last-Modified': 'today'})

    source = omr_source.OmrSource(opener=opener)
    reply = {'body': b'list', 'etag': '"new"', 'last_modified': 'today'}
    assert source.fetch_list(omr.LIST_URL, 1024) == reply
    assert source.fetch_list(omr.LIST_URL, 1024, etag='"old"', last_modified='yesterday') == reply
    assert seen == [(None, None), ('"old"', 'yesterday')]


@pytest.mark.parametrize('known', [{'etag': '"old"'}, {'last_modified': 'yesterday'}])
def test_fetch_list_returns_none_when_not_changed(known):
    source = omr_source.OmrSource()
    assert source.fetch_list(omr.LIST_URL, 1024, **known, opener=_raise_opener(_http_error(304))) is None
    assert source.fetch_list(omr.LIST_URL, 1024, **known, opener=lambda r, timeout=20: _FakeResponse(b'', status=304)) is None


def test_adapter_selection(monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', None)
    monkeypatch.delenv('BW_OMR_FETCH', raising=False)
    assert omr_source.adapter() is None

    monkeypatch.setenv('BW_OMR_FETCH', '1')
    assert isinstance(omr_source.adapter(), omr_source.OmrSource)

    sentinel = object()
    monkeypatch.setattr(omr_source, 'ADAPTER', sentinel)
    assert omr_source.adapter() is sentinel
