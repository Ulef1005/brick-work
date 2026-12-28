"""Searches without a hit in "3D parts": storage rules, concurrency, routes and escaping. Invented parts only, no network."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import errno
import json
import os
from pathlib import Path
import stat
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
import pytest

from brickwork.core import part_misses as pm, part_search as ps
from brickwork.web import part_views
from tests.app4 import app4, client, coll, csrf  # noqa: F401  (the fixtures)
from tests.test_parts3d_page import URL, pair  # noqa: F401  (the fixtures)

MISSED = URL + '/missed'
MANAGE = '/manage/part-searches'


def _query(href):
    return {k: v[0] for k, v in parse_qs(urlsplit(href).query).items()}


def test_rules_for_what_is_kept(pair, monkeypatch):
    t1 = datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc)
    t2 = t1 + timedelta(minutes=1)
    assert pm.keep(pair, '', now=t1) is False
    assert pm.keep(pair, '   ', now=t1) is False
    assert pm.keep(pair, '!!! --- ...', now=t1) is False
    assert pm.keep(pair, 'boulder', now=t1) is False
    assert pm.keep(pair, 'Boulderr', now=t1) is False            # corrected to boulder, then found
    assert pm.keep(pair, 'glyph', now=t1) is False               # print only: prints=True finds it
    assert pm.keep(pair, 'quorl', now=t1) is False               # searched over all parts, no group
    assert pm.listing(pair) == []

    assert pm.keep(pair, 'qqqqz wwwwz', now=t1) is True
    assert pm.keep(pair, 'boulder qqqqz', now=t2) is True
    rows = pm.listing(pair)
    assert [(r['words'], r['missing'], r['count']) for r in rows] == [
        ('boulder qqqqz', ['qqqqz'], 1),
        ('qqqqz wwwwz', ['qqqqz', 'wwwwz'], 1),
    ]
    assert rows[0]['last'] == '2026-11-01T10:01:00Z'

    monkeypatch.setattr(ps, 'catalogue_path', lambda path: pair.parent / 'absent.db')
    assert pm.keep(pair, 'zzzzx', now=t2) is False


def test_same_words_count_once_and_show_last_typing(pair):
    t1 = datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc)
    t2 = t1 + timedelta(seconds=30)
    assert pm.keep(pair, 'Qqqqz   Wwwwz', now=t1) is True
    assert pm.keep(pair, 'qqqqz wwwwz', now=t2) is True
    rows = pm.listing(pair)
    assert len(rows) == 1
    assert rows[0]['words'] == 'qqqqz wwwwz'
    assert rows[0]['count'] == 2
    assert rows[0]['last'] == '2026-11-01T10:00:30Z'


def test_most_cap_evicts_oldest_then_smallest_count(pair):
    base = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    assert pm.keep(pair, 'zzmiss000', now=base) is True
    assert pm.keep(pair, 'zzmiss000', now=base) is True
    assert pm.keep(pair, 'zzmiss001', now=base) is True
    for i in range(2, pm.MOST):
        assert pm.keep(pair, f'zzmiss{i:03d}', now=base + timedelta(seconds=i)) is True
    assert len(pm.listing(pair)) == pm.MOST
    assert pm.keep(pair, 'zzmiss200', now=base + timedelta(seconds=pm.MOST + 1)) is True
    words = {row['words'] for row in pm.listing(pair)}
    assert len(words) == pm.MOST
    assert 'zzmiss001' not in words
    assert 'zzmiss000' in words and 'zzmiss200' in words


def test_broken_file_and_invalid_rows(pair, caplog):
    target = pm.file_path(pair)
    target.write_text('{not json', encoding='utf-8')
    assert pm.listing(pair) == []
    assert 'not valid JSON' in caplog.text

    assert pm.keep(pair, 'qqqqz') is True
    assert [r['words'] for r in pm.listing(pair)] == ['qqqqz']

    target.write_text('{"words": "qqqqz"}', encoding='utf-8')
    assert pm.listing(pair) == []

    mixed = [
        {'words': 'good', 'missing': ['good'], 'count': 1, 'last': '2026-11-01T10:00:00Z'},
        {'words': 123, 'missing': [], 'count': 1, 'last': '2026-11-01T10:00:00Z'},
        {'words': '   ', 'missing': [], 'count': 1, 'last': '2026-11-01T10:00:00Z'},
        {'words': 'bad1', 'missing': 'oops', 'count': 1, 'last': '2026-11-01T10:00:00Z'},
        {'words': 'bad2', 'missing': [1], 'count': 1, 'last': '2026-11-01T10:00:00Z'},
        {'words': 'bad3', 'missing': [], 'count': True, 'last': '2026-11-01T10:00:00Z'},
        {'words': 'bad4', 'missing': [], 'count': 0, 'last': '2026-11-01T10:00:00Z'},
        {'words': 'bad5', 'missing': [], 'count': 1, 'last': 'not-a-date'},
        {'words': 'overflow', 'missing': ['overflow'], 'count': 1, 'last': '0001-01-01T00:00:00+05:00'},
        'not-a-dict',
    ]
    assert pm._parse_last('0001-01-01T00:00:00+05:00') is None
    target.write_text(json.dumps(mixed), encoding='utf-8')
    assert [r['words'] for r in pm.listing(pair)] == ['good']
    assert pm.keep(pair, 'qqqqz') is True
    assert {r['words'] for r in pm.listing(pair)} == {'good', 'qqqqz'}
    assert pm.clear(pair) is True
    assert pm.listing(pair) == []


def test_clear_and_file_mode(pair):
    assert pm.clear(pair) is True
    assert pm.clear(pair.parent / 'missing-folder' / 'brickwork.db') is True
    os.chmod(ps.index_path(pair), 0o640)
    assert pm.keep(pair, 'qqqqz') is True
    assert stat.S_IMODE(pm.file_path(pair).stat().st_mode) == 0o640
    assert pm.clear(pair) is True
    assert not pm.file_path(pair).exists()
    assert pm.listing(pair) == []


def test_query_of_max_length_is_searched_as_finished(pair):
    query = 'the' + ' ' * (pm.MAX_QUERY - 7) + 'boul'
    assert len(query) == pm.MAX_QUERY
    unfinished = ps.search(pair, query, prints=True, limit=1)
    assert unfinished == ps.search(pair, query + ' ', prints=True, limit=1)
    assert unfinished['missing'] == [] and unfinished['total'] > 0
    finished = ps.search(pair, query, prints=True, limit=1, finished=True)
    assert finished['missing'] == ['boul']
    assert pm.keep(pair, query, now='2026-11-01T10:00:00Z') is True
    rows = pm.listing(pair)
    assert len(rows) == 1 and rows[0]['words'] == query and rows[0]['missing'] == ['boul']


def test_lone_surrogate_is_refused(pair):
    bad = '\ud800 qqqqz'
    assert pm.writable(bad) is False
    assert pm.writable('qqqqz') is True
    assert pm.writable(123) is False
    assert pm.keep(pair, bad) is False
    assert not pm.file_path(pair).exists()
    assert pm.listing(pair) == []


def test_unreadable_file_is_not_overwritten_and_non_utf8_is_replaced(pair, monkeypatch, caplog):
    target = pm.file_path(pair)
    original = b'[{"words": "saved", "missing": ["saved"], "count": 1, "last": "2026-11-01T10:00:00Z"}]'
    target.write_bytes(original)
    real_read_text = Path.read_text

    def refuse(self, *args, **kwargs):
        if self == target:
            raise PermissionError(errno.EACCES, 'Permission denied', str(self))
        return real_read_text(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, 'read_text', refuse)
        assert pm.listing(pair) == []
        assert 'cannot be read' in caplog.text
        caplog.clear()
        assert pm.keep(pair, 'qqqqz') is False
        assert 'Could not save' in caplog.text
        assert target.read_bytes() == original

    target.write_bytes(b'\xff\xfe')
    assert pm.listing(pair) == []
    assert pm.keep(pair, 'qqqqz') is True
    assert [r['words'] for r in pm.listing(pair)] == ['qqqqz']


def test_leftover_temp_files_are_removed_and_lock_stays(pair, monkeypatch, caplog):
    target = pm.file_path(pair)
    leftover = target.with_name('.part_searches.abc.tmp')
    lock_file = pm._lock_path(pair)

    leftover.write_text('stale words', encoding='utf-8')
    assert pm.keep(pair, 'qqqqz') is True
    assert not leftover.exists()
    assert lock_file.exists()

    leftover.write_text('stale words again', encoding='utf-8')
    assert pm.clear(pair) is True
    assert not leftover.exists()
    assert not target.exists()
    assert lock_file.exists()

    leftover.write_text('stuck leftover', encoding='utf-8')
    real_unlink = Path.unlink

    def refuse_leftover(self, *args, **kwargs):
        if self == leftover:
            raise PermissionError(errno.EACCES, 'Permission denied', str(self))
        return real_unlink(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, 'unlink', refuse_leftover)
        caplog.clear()
        assert pm.keep(pair, 'qqqqz') is True
        assert 'Could not remove leftover' in caplog.text
        assert leftover.exists()
        caplog.clear()
        assert pm.clear(pair) is False
        assert 'Could not remove leftover' in caplog.text
        assert not target.exists()
        assert leftover.exists()
    assert lock_file.exists()


def test_concurrent_writes_lose_nothing(pair):
    words = [f'zzmiss{i:03d}' for i in range(60)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda w: pm.keep(pair, w), words))
    assert all(results)
    assert {row['words'] for row in pm.listing(pair)} == set(words)


def test_unwritable_folder_logs_warning_and_returns_false(pair, monkeypatch, caplog):
    def refuse(*args, **kwargs):
        raise OSError(errno.EROFS, 'Read-only file system')

    monkeypatch.setattr(pm.tempfile, 'NamedTemporaryFile', refuse)
    assert pm.keep(pair, 'qqqqz') is False
    assert 'Could not save' in caplog.text


def test_routes_login_csrf_read_only_and_origin(app4, client, pair, monkeypatch, caplog):
    anon = app4.test_client()
    assert anon.post(MISSED, json={'q': 'qqqqz'}).status_code == 302
    assert anon.get(MANAGE).status_code == 302
    assert anon.post(MANAGE).status_code == 302

    empty = client.get(MANAGE)
    assert empty.status_code == 200 and 'no-store' in empty.headers['Cache-Control']
    soup = BeautifulSoup(empty.text, 'html.parser')
    assert soup.select_one('h1').get_text(strip=True) == 'Searches without a hit'
    assert 'This list stays on your installation. It is never sent anywhere.' in empty.text
    assert 'No searches yet.' in empty.text
    assert not soup.select('.bw-p3d-misses button')

    token = BeautifulSoup(client.get(URL).text, 'html.parser').select_one('#bw-p3d-form')['data-csrf']
    assert client.post(MISSED, json={'q': 'qqqqz'}).status_code == 400
    for bad in (123, None, ['qqqqz'], '', '   ', '\ud800 qqqqz'):
        assert client.post(MISSED, json={'q': bad}, headers={'X-CSRF-Token': token}).status_code == 400
    assert client.post(MISSED, json={'q': 'qqqqz'}, headers={'X-CSRF-Token': token, 'Origin': 'https://evil.example'}).status_code == 403
    assert client.post(MISSED, json={'q': 'qqqqz'}, headers={'X-CSRF-Token': token, 'Sec-Fetch-Site': 'cross-site'}).status_code == 403

    hit = client.post(MISSED, json={'q': 'boulder'}, headers={'X-CSRF-Token': token})
    assert hit.status_code == 200 and hit.get_json() == {'kept': False} and 'no-store' in hit.headers['Cache-Control']
    miss = client.post(MISSED, json={'q': 'qqqqz'}, headers={'X-CSRF-Token': token})
    assert miss.status_code == 200 and miss.get_json() == {'kept': True}
    body_csrf = client.post(MISSED, json={'q': 'wwwwz', 'csrf_token': csrf(client)})
    assert body_csrf.status_code == 200 and body_csrf.get_json() == {'kept': True}

    page_token = csrf(client)
    assert client.post(MANAGE, data={}).status_code == 400
    assert client.post(MANAGE, data={'csrf_token': page_token}, headers={'Origin': 'https://evil.example'}).status_code == 403
    assert client.post(MANAGE, data={'csrf_token': page_token}, headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 403
    assert len(pm.listing(pair)) == 2

    with monkeypatch.context() as patch:
        patch.setattr(part_views, '_is_read_only', lambda: True)
        ro_search = BeautifulSoup(client.get(URL).text, 'html.parser')
        assert not ro_search.select_one('#bw-p3d-form').has_attr('data-p3d-missed')
        assert client.post(MISSED, json={'q': 'qqqqz'}, headers={'X-CSRF-Token': token}).status_code == 403
        assert client.post(MANAGE, data={'csrf_token': page_token}).status_code == 403
        ro_page = BeautifulSoup(client.get(MANAGE).text, 'html.parser')
        assert ro_page.select_one('.bw-p3d-misses button').has_attr('disabled')

    target = pm.file_path(pair)
    real_unlink = Path.unlink

    def refuse_unlink(self, *args, **kwargs):
        if self == target:
            raise PermissionError(errno.EACCES, 'Permission denied', str(self))
        return real_unlink(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, 'unlink', refuse_unlink)
        caplog.clear()
        assert pm.clear(pair) is False
        assert 'Could not clear' in caplog.text
        failed = client.post(MANAGE, data={'csrf_token': page_token}, follow_redirects=True)
        assert failed.status_code == 200
        assert 'The list could not be cleared: the server could not change its file.' in failed.text
        assert 'qqqqz' in failed.text

    cleared = client.post(MANAGE, data={'csrf_token': page_token})
    assert cleared.status_code == 303 and cleared.location.endswith(MANAGE)
    assert pm.listing(pair) == []


def test_page_escapes_markup_cuts_at_200_and_shows_dash(client, pair):
    markup = '<script>alert(1)</script> qqqqz'
    long_query = 'x' * 250
    assert pm.keep(pair, markup, now='2026-11-01T10:02:00Z') is True
    assert pm.keep(pair, long_query, now='2026-11-01T10:01:00Z') is True
    rows = pm.listing(pair)
    rows.append({'words': 'no missing listed', 'missing': [], 'count': 3, 'last': '2026-11-01T10:00:00Z'})
    pm.file_path(pair).write_text(json.dumps(rows), encoding='utf-8')

    response = client.get(MANAGE)
    assert response.status_code == 200 and '<script>alert' not in response.text
    soup = BeautifulSoup(response.text, 'html.parser')
    table_rows = soup.select('tbody tr')
    assert len(table_rows) == 3
    first_link = table_rows[0].select_one('a')
    assert first_link.text == markup and _query(first_link['href']) == {'q': markup}
    assert table_rows[1].select_one('a').text == 'x' * pm.MAX_QUERY
    assert table_rows[2].select_one('.bw-p3d-miss-missing').get_text(strip=True) == '-'
    assert 'The list holds the last 200 searches.' in response.text
    button = soup.select_one('.bw-p3d-misses form button')
    assert button.get_text(strip=True) == 'Clear the list' and not button.has_attr('disabled')
