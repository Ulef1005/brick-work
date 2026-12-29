"""Tests for scripts/site_builds.py using invented pages, numbers, names and builders only; no network."""
import ast
from datetime import datetime, timezone
from email.message import Message
import importlib.util
import io
import json
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError
from urllib.request import HTTPSHandler, build_opener
from urllib.response import addinfourl

import pytest

from brickwork.core import omr_source
from brickwork.core.site_builds import LIST_LIMIT, parse_list

SCRIPT_PATH = Path(__file__).resolve().parent.parent / 'scripts' / 'site_builds.py'
_SPEC = importlib.util.spec_from_file_location('site_builds_script', SCRIPT_PATH)
sb = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(sb)

SITE = f'https://{sb.SITE_HOST}'
NOW = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)


def _sitemap_index(*paths):
    items = ''.join(f'<sitemap><loc>{SITE}{p}</loc></sitemap>' for p in paths)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{items}</sitemapindex>'
    ).encode('utf-8')


def _sitemap(*entries, extra=''):
    parts = []
    for entry in entries:
        if isinstance(entry, tuple):
            loc, lastmod = entry
        else:
            loc, lastmod = entry, None
        lm = f'<lastmod>{lastmod}</lastmod>' if lastmod is not None else ''
        parts.append(f'<url><loc>{loc}</loc>{lm}{extra}</url>')
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
        f' xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">{"".join(parts)}</urlset>'
    ).encode('utf-8')


def _build_html(
    *,
    title='9001 &#8211; Back A',
    set_url=f'{SITE}/set-9001',
    set_label='9001: Invented Crane',
    name='Invented Tower',
    submitted=None,
    io_link=f'http://{sb.SITE_HOST}/wp-content/uploads/2026/05/9001_Back_A.io',
    pdf_link=f'{SITE}/wp-content/uploads/2026/05/9001_Back_A_Instructions.pdf',
    footnotes=None,
    after_content='',
):
    instr_parts = []
    if pdf_link:
        instr_parts.append(f'<a href="{pdf_link}">View PDF</a>')
    if io_link:
        instr_parts.append(f'<a href="{io_link}">Download .io File</a>')
    instr = '&nbsp;|&nbsp;'.join(instr_parts)
    sub = f'Submitted by: <em>{submitted}<br></em>' if submitted is not None else ''
    foot_mark = (
        "<span id='easy-footnote-1-77' class='easy-footnote-margin-adjust'></span>"
        "<span class='easy-footnote'><a href='#easy-footnote-bottom-1-77' "
        "title='Name, PDF, and .io file submitted on May 1, 2026 by: "
        f"&lt;a href=&quot;{SITE}/?s=Testa&quot;&gt;Testa&lt;/a&gt;.'><sup>1</sup></a></span>"
    )
    fn_block = ''
    if footnotes:
        lis = ''.join(f'<li class="easy-footnote-single">{item}</li>' for item in footnotes)
        fn_block = f'<div class="easy-footnote-title"><h4>Contributions</h4></div><ol class="easy-footnotes-wrapper">{lis}</ol>'
    heading = f'<h1 class="entry-title">\n    {title}    </h1>' if title is not None else ''
    return (
        f'{heading}'
        f'<div class="entry-content clearfix">'
        f'<p>From: <a href="{set_url}">{set_label}</a><a href="{SITE}/set-9000"><br></a>'
        f'Name: <em>{name}</em> {foot_mark}<br>{sub}Instructions: {instr}</p>'
        f'<figure><img src="{SITE}/pic.jpg" alt="pic"></figure>'
        f'{fn_block}</div>{after_content}'
    ).encode('utf-8')


def _set_html(bricklink_url='https://www.bricklink.com/v2/catalog/catalogitem.page?S=9001-1&name=Invented#T=S'):
    link = f'<a href="{bricklink_url}">BrickLink</a>' if bricklink_url else ''
    return f'<div class="entry-content"><p>{link}</p></div>'.encode('utf-8')


class FakeClock:
    def __init__(self, start=0.0):
        self.now = start
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class FakeResponse:
    def __init__(self, body=b'', status=200, headers=None, *, clock=None, duration=0.0):
        self._buf = io.BytesIO(body)
        self.status = status
        self.headers = dict(headers or {})
        self._clock = clock
        self._duration = duration
        self._advanced = False

    def read1(self, n=-1):
        if self._clock is not None and self._duration and not self._advanced:
            self._clock.now += self._duration
            self._advanced = True
        return self._buf.read(n)

    def read(self, n=-1):
        return self.read1(n)

    def getcode(self):
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _reply(body=b'', status=200, headers=None, duration=0.0):
    return ('reply', status, headers or {}, body, duration)


class FakeSite:
    def __init__(self, routes, *, clock=None):
        self.routes = {k: (list(v) if isinstance(v, list) else [v]) for k, v in routes.items()}
        self.clock = clock or FakeClock()
        self.log = []

    def opener(self, request, timeout=30):
        url = request.full_url
        start = self.clock()
        headers = {k.lower(): v for k, v in request.header_items()}
        self.log.append((url, start, headers, timeout))
        assert not url.lower().endswith(('.io', '.pdf', '.png', '.jpg', '.webp')), f'forbidden download requested: {url}'
        queue = self.routes.get(url)
        if not queue:
            raise AssertionError(f'unexpected request: {url}')
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, tuple) and item[0] == 'reply':
            _, status, resp_headers, body, duration = item
            return FakeResponse(body, status=status, headers=resp_headers, clock=self.clock, duration=duration)
        if isinstance(item, bytes):
            return FakeResponse(item, status=200)
        raise AssertionError(f'unknown fake reply: {item!r}')

    def make_site(self):
        return sb.Site(opener=self.opener, sleep=self.clock.sleep, clock=self.clock)

    @property
    def urls(self):
        return [entry[0] for entry in self.log]


def _default_routes(pages, extra=None):
    routes = {
        sb.ROBOTS_URL: _reply(status=404),
        sb.SITEMAP_INDEX_URL: _sitemap_index('/post-sitemap.xml'),
        f'{SITE}/post-sitemap.xml': _sitemap(*pages),
    }
    if extra:
        routes.update(extra)
    return routes


# --- constants and module hygiene ---------------------------------------------------------------------


def _check_stdlib_imports(source):
    """Verify every import in source is stdlib, except `brickwork` imports inside `check_file`."""
    tree = ast.parse(source)
    in_check_file = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == 'check_file':
            in_check_file.update(ast.walk(node))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split('.', 1)[0]
                if root == 'brickwork' and node in in_check_file:
                    continue
                assert root in sys.stdlib_module_names, f'non-stdlib import: {alias.name}'
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f'relative import refused: level={node.level}'
            assert node.module, 'empty import-from refused'
            root = node.module.split('.', 1)[0]
            if root == 'brickwork' and node in in_check_file:
                continue
            assert root in sys.stdlib_module_names, f'non-stdlib import: {node.module}'


def test_constants_and_stdlib_only():
    assert sb.SITE_HOST == omr_source.SITE_HOST
    assert sb.USER_AGENT == 'Brick Work list reader (+https://github.com/Ulef1005/brick-work)'
    _check_stdlib_imports(SCRIPT_PATH.read_text(encoding='utf-8'))
    with pytest.raises(AssertionError, match='requests'):
        _check_stdlib_imports('def f():\n    import requests\n')


# --- transport rules ----------------------------------------------------------------------------------


def test_transport_headers_http_upgrade_and_pause():
    clock = FakeClock()
    fake = FakeSite({
        f'{SITE}/a/': _reply(b'one', duration=0.5),
        f'{SITE}/b/': _reply(b'two'),
    }, clock=clock)
    site = fake.make_site()
    ans_a = site.fetch(f'http://{sb.SITE_HOST}/a/', sb.PAGE_LIMIT, kind='page')
    ans_b = site.fetch(f'{SITE}/b/', sb.PAGE_LIMIT, kind='page')
    assert (ans_a.body, ans_b.body) == (b'one', b'two')
    assert fake.urls == [f'{SITE}/a/', f'{SITE}/b/']
    assert fake.log[0][2]['user-agent'] == sb.USER_AGENT
    assert 'accept-encoding' not in fake.log[0][2]
    assert 'cookie' not in fake.log[0][2]
    assert fake.log[0][3] == 30
    assert fake.log[1][1] - (fake.log[0][1] + 0.5) == pytest.approx(1.0)
    assert clock.sleeps == [pytest.approx(1.0)]


@pytest.mark.parametrize('bad_url', [
    'https://other.test/page/',
    'https://backoftheboxbuilds.com/page/',
    f'https://{sb.SITE_HOST}.evil.test/page/',
    f'https://user@{sb.SITE_HOST}/page/',
    f'https://{sb.SITE_HOST}:8443/page/',
    f'ftp://{sb.SITE_HOST}/page/',
    f'{SITE}/page/?a=1',
    f'{SITE}/page/?',
    f'{SITE}/file.io',
    f'{SITE}/file.IO/',
    f'{SITE}/doc.pdf',
    f'{SITE}/pic.png',
    f'{SITE}/pic.jpg',
    f'{SITE}/pic.webp',
    f'{SITE}/file%2eio',
])
def test_refused_addresses_make_no_request(bad_url):
    fake = FakeSite({})
    with pytest.raises(sb.RefusedAddress):
        fake.make_site().fetch(bad_url, sb.PAGE_LIMIT, kind='page')
    assert fake.log == []


def test_redirects_followed_up_to_three_with_pause_and_upgrade():
    clock = FakeClock()
    fake = FakeSite({
        f'{SITE}/r0/': _reply(status=301, headers={'Location': f'http://{sb.SITE_HOST}/r1/'}),
        f'{SITE}/r1/': _reply(status=302, headers={'Location': '/r2/'}),
        f'{SITE}/r2/': _reply(status=307, headers={'Location': f'{SITE}/r3/'}),
        f'{SITE}/r3/': _reply(b'done'),
    }, clock=clock)
    ans = fake.make_site().fetch(f'{SITE}/r0/', sb.PAGE_LIMIT, kind='page')
    assert ans.body == b'done'
    assert fake.urls == [f'{SITE}/r0/', f'{SITE}/r1/', f'{SITE}/r2/', f'{SITE}/r3/']
    assert clock.sleeps == [pytest.approx(1.0), pytest.approx(1.0), pytest.approx(1.0)]


def test_fourth_redirect_fails():
    fake = FakeSite({
        f'{SITE}/r{i}/': _reply(status=302, headers={'Location': f'/r{i + 1}/'})
        for i in range(5)
    })
    with pytest.raises(sb.FetchError, match='Too many redirects'):
        fake.make_site().fetch(f'{SITE}/r0/', sb.PAGE_LIMIT, kind='page')
    assert len(fake.urls) == 4


@pytest.mark.parametrize('target', [
    'https://evil.test/x/',
    'http://evil.test/x/',
    'http://[bad',
    f'{SITE}/file.io',
    f'{SITE}/doc.pdf',
    f'{SITE}/pic.png',
])
def test_redirect_to_disallowed_target_is_refused(target):
    fake = FakeSite({f'{SITE}/start/': _reply(status=302, headers={'Location': target})})
    with pytest.raises(sb.RefusedAddress):
        fake.make_site().fetch(f'{SITE}/start/', sb.PAGE_LIMIT, kind='page')
    assert fake.urls == [f'{SITE}/start/']


def test_no_redirect_handler_blocks_urllib_auto_redirect():
    asked = []

    class Handler(HTTPSHandler):
        def https_open(self, request):
            asked.append(request.full_url)
            headers = Message()
            headers['Location'] = f'{SITE}/next/'
            reply = addinfourl(io.BytesIO(b''), headers, request.full_url, 302)
            reply.msg = 'Found'
            return reply

    opener = build_opener(sb.NoRedirect(), Handler()).open
    fake_clock = FakeClock()
    site = sb.Site(opener=opener, sleep=fake_clock.sleep, clock=fake_clock)
    with pytest.raises(sb.FetchError, match='Too many redirects'):
        site.fetch(f'{SITE}/start/', sb.PAGE_LIMIT, kind='page')
    assert asked == [f'{SITE}/start/', f'{SITE}/next/', f'{SITE}/next/', f'{SITE}/next/']


def test_the_default_opener_follows_no_redirect():
    def make_site(location, asked):
        class Handler(HTTPSHandler):
            handler_order = 1

            def https_open(self, request):
                asked.append(request.full_url)
                headers = Message()
                headers['Location'] = location
                reply = addinfourl(io.BytesIO(b''), headers, request.full_url, 302)
                reply.msg = 'Found'
                return reply

        clock = FakeClock()
        site = sb.Site(sleep=clock.sleep, clock=clock)
        site._opener.__self__.add_handler(Handler())
        return site, clock

    asked_same = []
    site_same, clock_same = make_site(f'{SITE}/next/', asked_same)
    answer = site_same._request_once(f'{SITE}/start/', sb.PAGE_LIMIT, 0.0)
    assert answer.status == 302
    assert asked_same == [f'{SITE}/start/']
    assert clock_same.sleeps == []

    asked_same_fetch = []
    site_same_fetch, clock_same_fetch = make_site(f'{SITE}/next/', asked_same_fetch)
    with pytest.raises(sb.FetchError, match='Too many redirects'):
        site_same_fetch.fetch(f'{SITE}/start/', sb.PAGE_LIMIT, kind='page')
    assert asked_same_fetch == [f'{SITE}/start/', f'{SITE}/next/', f'{SITE}/next/', f'{SITE}/next/']
    assert site_same_fetch.requests == 4
    assert clock_same_fetch.sleeps == [pytest.approx(1.0), pytest.approx(1.0), pytest.approx(1.0)]

    asked_other = []
    site_other, clock_other = make_site('https://other.test/next/', asked_other)
    with pytest.raises(sb.RefusedAddress):
        site_other.fetch(f'{SITE}/start/', sb.PAGE_LIMIT, kind='page')
    assert asked_other == [f'{SITE}/start/']
    assert site_other.requests == 1
    assert clock_other.sleeps == []


@pytest.mark.parametrize('failure, expected_wait', [
    (URLError('down'), 30.0),
    (TimeoutError('timed out'), 30.0),
    (_reply(status=500), 30.0),
    (_reply(status=429), 30.0),
    (_reply(status=429, headers={'Retry-After': '5'}), 30.0),
    (_reply(status=429, headers={'Retry-After': '120'}), 120.0),
    (_reply(status=503, headers={'Retry-After': '900'}), 600.0),
    (_reply(status=503, headers={'Retry-After': 'bad'}), 30.0),
    (_reply(status=503, headers={'Retry-After': '²'}), 30.0),
])
def test_one_retry_with_pause(failure, expected_wait):
    clock = FakeClock()
    fake = FakeSite({f'{SITE}/p/': [failure, _reply(b'ok')]}, clock=clock)
    ans = fake.make_site().fetch(f'{SITE}/p/', sb.PAGE_LIMIT, kind='page')
    assert ans.body == b'ok'
    assert len(fake.urls) == 2
    assert clock.sleeps == [pytest.approx(expected_wait)]


def test_http_error_retry_and_gone_not_retried():
    clock = FakeClock()
    err_429 = HTTPError(f'{SITE}/p/', 429, 'Too Many', {'Retry-After': '45'}, io.BytesIO(b''))
    fake = FakeSite({
        f'{SITE}/p/': [err_429, _reply(b'ok')],
        f'{SITE}/gone404/': _reply(status=404),
        f'{SITE}/gone410/': HTTPError(f'{SITE}/gone410/', 410, 'Gone', {}, io.BytesIO(b'')),
    }, clock=clock)
    site = fake.make_site()
    assert site.fetch(f'{SITE}/p/', sb.PAGE_LIMIT, kind='page').body == b'ok'
    assert site.fetch(f'{SITE}/gone404/', sb.PAGE_LIMIT, kind='page').status == 404
    assert site.fetch(f'{SITE}/gone410/', sb.PAGE_LIMIT, kind='page').status == 410
    assert fake.urls == [f'{SITE}/p/', f'{SITE}/p/', f'{SITE}/gone404/', f'{SITE}/gone410/']
    assert clock.sleeps == [pytest.approx(45.0), pytest.approx(1.0), pytest.approx(1.0)]


@pytest.mark.parametrize('limit, reply, exc_type', [
    (sb.ROBOTS_LIMIT, _reply(b'x' * (sb.ROBOTS_LIMIT + 1)), sb.TooLarge),
    (sb.SITEMAP_LIMIT, _reply(b'x', headers={'Content-Length': str(sb.SITEMAP_LIMIT + 1)}), sb.TooLarge),
    (sb.PAGE_LIMIT, _reply(b'x' * (sb.PAGE_LIMIT + 1)), sb.TooLarge),
    (100, _reply(b'short', headers={'Content-Length': '50'}), sb.NetworkFailure),
    (100, _reply(b'x', duration=121.0), sb.NetworkFailure),
])
def test_size_limits_incomplete_and_total_timeout(limit, reply, exc_type):
    clock = FakeClock()
    fake = FakeSite({f'{SITE}/big/': [reply, reply]}, clock=clock)
    with pytest.raises(exc_type):
        fake.make_site().fetch(f'{SITE}/big/', limit, kind='page')
    assert len(fake.urls) == 2


# --- robots.txt and site maps -------------------------------------------------------------------------


@pytest.mark.parametrize('robots_text', [
    'User-agent: *\nDisallow: /\n',
    'User-agent: Brick Work list reader\nDisallow: /sitemap_index.xml\n',
    'User-agent: Brick Work list reader\nDisallow: /post-sitemap.xml\n',
])
def test_robots_forbids_site_stops(tmp_path, robots_text):
    fake = FakeSite(_default_routes([f'{SITE}/b1/'], {sb.ROBOTS_URL: _reply(robots_text.encode())}))
    with pytest.raises(sb.SiteBuildsError, match='robots.txt forbids reading the site'):
        sb.read_site(tmp_path / 'out.json', site=fake.make_site(), now=NOW, stdout=io.StringIO())
    assert fake.urls[0] == sb.ROBOTS_URL
    assert not (tmp_path / 'out.json').exists()


def test_robots_failure_and_crawl_delay(tmp_path):
    fake_fail = FakeSite(_default_routes([f'{SITE}/b1/'], {sb.ROBOTS_URL: _reply(status=500)}))
    with pytest.raises(sb.SiteBuildsError, match='robots.txt'):
        sb.read_site(tmp_path / 'out.json', site=fake_fail.make_site(), now=NOW, stdout=io.StringIO())

    clock = FakeClock()
    fake = FakeSite(_default_routes([f'{SITE}/b1/'], {
        sb.ROBOTS_URL: _reply(b'User-agent: Brick Work list reader\nCrawl-delay: 4\nDisallow: /blocked/\n'),
        f'{SITE}/post-sitemap.xml': _sitemap(f'{SITE}/b1/', f'{SITE}/blocked/'),
        f'{SITE}/b1/': _build_html(),
        f'{SITE}/set-9001/': _set_html(),
    }), clock=clock)
    out = io.StringIO()
    data = sb.read_site(tmp_path / 'out.json', site=fake.make_site(), now=NOW, stdout=out)
    assert len(data['builds']) == 1
    assert f'{SITE}/blocked/' not in fake.urls
    assert 'Left out, forbidden: 1' in out.getvalue()
    assert '/blocked/' not in data['read']['left_out']
    assert all(s >= 4.0 for s in clock.sleeps)


def test_sitemap_index_order_and_failure_stops(tmp_path):
    fake = FakeSite({
        sb.ROBOTS_URL: _reply(status=404),
        sb.SITEMAP_INDEX_URL: _sitemap_index('/category-sitemap.xml', '/post-sitemap.xml', '/post-sitemap2.xml'),
        f'{SITE}/post-sitemap.xml': _sitemap(f'{SITE}/b1/'),
        f'{SITE}/post-sitemap2.xml': _reply(status=500),
    })
    with pytest.raises(sb.SiteBuildsError, match='post-sitemap2.xml'):
        sb.read_site(tmp_path / 'out.json', site=fake.make_site(), now=NOW, stdout=io.StringIO())
    assert not (tmp_path / 'out.json').exists()
    assert f'{SITE}/category-sitemap.xml' not in fake.urls


@pytest.mark.parametrize('xml_body', [
    b'<!DOCTYPE foo><urlset/>',
    b'<!doctype foo><urlset/>',
    b'<!ENTITY x "1"><urlset/>',
    b'<?xml version="1.0" encoding="ISO-8859-1"?><urlset/>',
    b'\xff\xfe<\x00u\x00/\x00>\x00',
])
def test_sitemap_xml_refuses_dtd_entity_and_non_utf8(xml_body):
    with pytest.raises(sb.SiteBuildsError):
        sb.parse_sitemap(xml_body)
    with pytest.raises(sb.SiteBuildsError):
        sb.parse_sitemap_index(xml_body)


def test_sitemap_namespaces_normalisation_and_lastmod():
    xml = _sitemap(
        (f'http://{sb.SITE_HOST}/b1?utm=1#top', '2026-05-01'),
        (f'{SITE}/b1/', '2026-05-02'),
        ('https://evil.test/b2/', '2026-05-01'),
        (f'{SITE}/file.pdf', '2026-05-01'),
        (f'{SITE}/b3/', 'x' * 65),
        (f'{SITE}/b4/', '2026-05-01\x7f'),
        (f'{SITE}/b5/', None),
        extra=f'<image:image><image:loc>{SITE}/pic.jpg</image:loc></image:image>',
    )
    entries, other = sb.parse_sitemap(xml)
    assert [(e.page, e.lastmod) for e in entries] == [
        (f'{SITE}/b1/', '2026-05-01'),
        (f'{SITE}/b3/', ''),
        (f'{SITE}/b4/', ''),
        (f'{SITE}/b5/', ''),
    ]
    assert other == 3


# --- HTML parsing -------------------------------------------------------------------------------------


def test_read_page_sample_shape_and_uncontributed():
    page = sb.read_page(_build_html(
        footnotes=[
            'Name, PDF, and .io file submitted on May 1, 2026 by: '
            f'<a href="{SITE}/?s=Testa"><em>Testa</em></a>.'
        ],
        after_content='<table><tr><td>From: ignored</td></tr></table>',
    ))
    assert page['kind'] == 'build'
    assert page['set_paths'] == ['/set-9001/']
    assert page['name'] == 'Invented Tower'
    assert page['name_from_heading'] is False
    assert page['builder'] == 'Testa'
    assert page['io_url'] == f'{SITE}/wp-content/uploads/2026/05/9001_Back_A.io'
    assert page['pdf'] is True

    bare = sb.read_page(_build_html(name='TBD', submitted='USER', io_link='', pdf_link=''))
    assert bare['name'] == '9001 \u2013 Back A'
    assert bare['name_from_heading'] is True
    assert bare['builder'] is None
    assert bare['io_url'] is None
    assert bare['pdf'] is False


@pytest.mark.parametrize('name_val, heading_val, expected_name, from_heading', [
    ('Custom', '9001 Back', 'Custom', False),
    ('', '9001 Back', '9001 Back', True),
    ('tbd', '9001 Back', '9001 Back', True),
    ('(TBD)', '9001 Back', '9001 Back', True),
    ('n' * 301, '9001 Back', '9001 Back', True),
    ('TBD', '', None, False),
])
def test_read_page_name_fallbacks(name_val, heading_val, expected_name, from_heading):
    page = sb.read_page(_build_html(title=heading_val, name=name_val))
    assert page['name'] == expected_name
    assert page['name_from_heading'] is from_heading


def test_read_page_variants():
    html = (
        f'<h1 class="entry-title">Heading</h1><div class="entry-content">'
        f'<p>From: <a href="{SITE}/set-9001">9001</a> and <a href="http://{sb.SITE_HOST}/set-9002/">9002</a>'
        f' and <a href="{SITE}/set-9001/">dup</a> and <a href="{SITE}/set-9003">&nbsp;</a> '
        f'Name: My Build<br>Year Released: 2020<br>'
        f'<a href="https://other.test/a.io">Other</a> '
        f'<a href="http://{sb.SITE_HOST}/files/build \x00.IO#frag">Studio</a> '
        f'<a href="https://other.test/guide.PDF">PDF</a></p>'
        f'<ol class="easy-footnotes-wrapper">'
        f'<li>Name submitted on May 1, 2026 by: Testa.</li>'
        f'<li>.io file submitted on May 2, 2026 by: Testb\u202e\x07.</li>'
        f'</ol></div>'
    ).encode('utf-8').replace(b'\x00', b'\xe9')
    page = sb.read_page(html)
    assert page['set_paths'] == ['/set-9001/', '/set-9002/']
    assert page['name'] == 'My Build'
    assert page['builder'] == 'Testb'
    assert page['io_url'] == f'{SITE}/files/build%20%EF%BF%BD.IO'
    assert page['pdf'] is True

    idea = sb.read_page(b'<div class="entry-content"><p>From: Invented Idea Book 1<br>Name: Box</p></div>')
    assert idea['kind'] == 'idea_book'
    other = sb.read_page(b'<div class="entry-content"><p>Just news.</p></div>')
    assert other['kind'] == 'not_a_build'
    too_long = sb.read_page(_build_html(submitted='b' * 301))
    assert too_long['builder'] is None
    anon = sb.read_page(_build_html(submitted='Anonymous'))
    assert anon['builder'] is None


@pytest.mark.parametrize('slug, body, expected', [
    ('/set-9001/', _set_html('https://www.bricklink.com/v2/catalog/catalogitem.page?S=9001-2&name=X#T=S'), '9001-2'),
    ('/set-9001/', _set_html('https://bricklink.com/v2/catalog/catalogitem.page?S=9005'), '9005-1'),
    ('/set-9001/', _set_html('https://www.bricklink.com/v2/catalog/catalogitem.page#S=9006-3'), '9006-3'),
    ('/set-9001/', _set_html('https://www.bricklink.com/v2/catalog/catalogitem.page?S=bad-x'), '9001-1'),
    ('/set-9001/', _set_html(''), '9001-1'),
    ('/set-9001-2/', _set_html(''), '9001-2'),
    ('/set-invented-value-pack/', _set_html(''), None),
])
def test_set_number(slug, body, expected):
    assert sb.set_number(slug, body) == expected


# --- full run -----------------------------------------------------------------------------------------


def test_read_site_produces_valid_list_and_incremental_second_run(tmp_path):
    secret_builder = 'Hidden Maker'
    routes = _default_routes(
        [(f'{SITE}/b1/', '2026-05-01'), (f'{SITE}/b2/', '2026-05-01'), (f'{SITE}/b3/', '2026-05-01'),
         (f'{SITE}/idea/', '2026-05-01'), (f'{SITE}/gone/', '2026-05-01'), (f'{SITE}/set-9001/', '2026-05-01')],
        {
            f'{SITE}/b1/': _build_html(name='Build One', footnotes=['Name and .io file submitted on May 1, 2026 by: Testa.']),
            f'{SITE}/b2/': _build_html(name='Build Two', submitted=secret_builder),
            f'{SITE}/b3/': _build_html(name='Build Three', submitted='Testb'),
            f'{SITE}/idea/': b'<div class="entry-content"><p>From: Idea Book</p></div>',
            f'{SITE}/gone/': _reply(status=404),
            f'{SITE}/set-9001/': _set_html(),
        },
    )
    out1 = tmp_path / 'first.json'
    log1 = io.StringIO()
    fake1 = FakeSite(routes)
    sb.read_site(
        out1,
        site=fake1.make_site(),
        excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': '  @hidden   maker \n'}),
        now=NOW,
        stdout=log1,
    )
    raw1 = out1.read_bytes()
    assert raw1.endswith(b'\n')
    assert secret_builder not in raw1.decode('utf-8')
    assert secret_builder not in log1.getvalue()
    assert 'Testa' not in log1.getvalue()
    assert 'Testb' not in log1.getvalue()
    assert 'Left out, excluded: 1' in log1.getvalue()
    assert 'Left out, from an idea book: 1' in log1.getvalue()
    assert 'Left out, gone: 1' in log1.getvalue()

    parsed = parse_list(raw1)
    assert (parsed['left_out'], parsed['repeated']) == (0, 0)
    assert [b['name'] for b in parsed['builds']] == ['Build One', 'Build Three']
    assert list(json.loads(raw1)['builds'][0].keys()) == list(sb.KEYS)

    out2 = tmp_path / 'second.json'
    log2 = io.StringIO()
    fake2 = FakeSite(routes)
    sb.read_site(
        out2,
        previous_path=out1,
        site=fake2.make_site(),
        excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'hidden maker'}),
        now=NOW,
        stdout=log2,
    )
    assert fake2.urls == [sb.ROBOTS_URL, sb.SITEMAP_INDEX_URL, f'{SITE}/post-sitemap.xml', f'{SITE}/b2/', f'{SITE}/idea/', f'{SITE}/gone/']
    assert 'Nothing changed.' in log2.getvalue()

    out_excl = tmp_path / 'excl.json'
    log_excl = io.StringIO()
    fake_excl = FakeSite(_default_routes([(f'{SITE}/b1/', '2026-05-01'), (f'{SITE}/b3/', '2026-05-01')]))
    sb.read_site(
        out_excl,
        previous_path=out1,
        site=fake_excl.make_site(),
        excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': '@testb'}),
        now=NOW,
        stdout=log_excl,
    )
    assert fake_excl.urls == [sb.ROBOTS_URL, sb.SITEMAP_INDEX_URL, f'{SITE}/post-sitemap.xml']
    assert 'Testb' not in out_excl.read_text(encoding='utf-8')
    assert 'Testb' not in log_excl.getvalue()
    assert 'Left out, excluded: 1' in log_excl.getvalue()

    out3 = tmp_path / 'third.json'
    routes3 = _default_routes(
        [(f'{SITE}/b1/', '2026-06-01'), (f'{SITE}/b2/', '2026-05-01'), (f'{SITE}/set-9001/', '2026-06-01')],
        {
            f'{SITE}/b1/': _build_html(name='Build One Updated', footnotes=['.io file submitted on June 1, 2026 by: Testa.']),
            f'{SITE}/b2/': _build_html(name='Build Two', submitted=secret_builder),
            f'{SITE}/set-9001/': _set_html('https://www.bricklink.com/v2/catalog/catalogitem.page?S=9009-1'),
        },
    )
    fake3 = FakeSite(routes3)
    sb.read_site(
        out3,
        previous_path=out1,
        site=fake3.make_site(),
        excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'hidden maker'}),
        now=NOW,
        stdout=io.StringIO(),
    )
    assert f'{SITE}/set-9001/' in fake3.urls
    assert f'{SITE}/b1/' in fake3.urls
    data3 = json.loads(out3.read_text(encoding='utf-8'))
    assert data3['builds'][0]['sets'] == ['9009-1']
    assert data3['builds'][0]['name'] == 'Build One Updated'
    assert f'{SITE}/b3/' not in [b['page'] for b in data3['builds']]
    assert '/idea/' not in data3['read']['left_out']


def test_ten_failures_stop_and_nine_do_not(tmp_path):
    pages = [f'{SITE}/p{i}/' for i in range(19)]
    routes_stop = _default_routes(pages[:10], {f'{SITE}/p{i}/': _reply(status=500) for i in range(10)})
    with pytest.raises(sb.SiteBuildsError, match='Ten pages in a row'):
        sb.read_site(tmp_path / 'stop.json', site=FakeSite(routes_stop).make_site(), now=NOW, stdout=io.StringIO())
    assert not (tmp_path / 'stop.json').exists()

    extra = {f'{SITE}/p{i}/': _reply(status=500) for i in range(19)}
    extra[f'{SITE}/p9/'] = _reply(status=404)
    routes_ok = _default_routes(pages, extra)
    data = sb.read_site(tmp_path / 'ok.json', site=FakeSite(routes_ok).make_site(), now=NOW, stdout=io.StringIO())
    assert data['builds'] == []


def test_failed_page_keeps_previous_entry_with_old_lastmod(tmp_path):
    prev = tmp_path / 'prev.json'
    prev.write_text(json.dumps({
        'format': 1, 'published': '2026-12-01T00:00:00Z',
        'builds': [{'page': f'{SITE}/b1/', 'lastmod': '2026-05-01', 'sets': ['9001-1'], 'name': 'Old',
                    'builder': None, 'io_url': None, 'pdf': False}],
        'read': {'sets': 'broken', 'left_out': []},
    }), encoding='utf-8')
    routes = _default_routes([(f'{SITE}/b1/', '2026-06-01')], {f'{SITE}/b1/': _reply(status=500)})
    out = tmp_path / 'out.json'
    data = sb.read_site(out, previous_path=prev, site=FakeSite(routes).make_site(), now=NOW, stdout=io.StringIO())
    assert data['builds'][0]['lastmod'] == '2026-05-01'
    assert data['builds'][0]['name'] == 'Old'


def test_failed_set_page_counts_as_failed_build(tmp_path):
    routes = _default_routes([f'{SITE}/b1/'], {
        f'{SITE}/b1/': _build_html(name='Build One'),
        f'{SITE}/set-9001/': _reply(status=500),
    })
    out_log = io.StringIO()
    data = sb.read_site(tmp_path / 'out.json', site=FakeSite(routes).make_site(), now=NOW, stdout=out_log)
    assert data['builds'] == []
    assert 'Left out, not read: 1' in out_log.getvalue()
    assert '/b1/' not in data['read']['left_out']


def test_limit_marks_partial_and_check_refuses(tmp_path):
    routes = _default_routes([f'{SITE}/b1/', f'{SITE}/b2/'], {
        f'{SITE}/b1/': _build_html(name='Build One'),
        f'{SITE}/b2/': _build_html(name='Build Two'),
        f'{SITE}/set-9001/': _set_html(),
    })
    out = tmp_path / 'partial.json'
    fake = FakeSite(routes)
    data = sb.read_site(out, limit=1, site=fake.make_site(), now=NOW, stdout=io.StringIO())
    assert data['partial'] is True
    assert len(data['builds']) == 1
    assert f'{SITE}/b2/' not in fake.urls
    with pytest.raises(sb.SiteBuildsError, match='partial'):
        sb.check_file(out, stdout=io.StringIO())


def test_previous_set_number_change_rereads_build(tmp_path):
    prev = tmp_path / 'prev.json'
    prev.write_text(json.dumps({
        'format': 1, 'published': '2026-12-01T00:00:00Z',
        'builds': [{'page': f'{SITE}/b1/', 'lastmod': '2026-05-01', 'sets': ['9001-1'], 'name': 'One',
                    'builder': None, 'io_url': None, 'pdf': False}],
        'read': {'sets': {'/set-9001/': ['9001-1', '2026-05-01']}, 'left_out': {}},
    }), encoding='utf-8')
    routes = _default_routes([(f'{SITE}/set-9001/', '2026-06-01'), (f'{SITE}/b1/', '2026-05-01')], {
        f'{SITE}/set-9001/': _set_html('https://www.bricklink.com/v2/catalog/catalogitem.page?S=9002-1'),
        f'{SITE}/b1/': _build_html(name='One'),
    })
    out = tmp_path / 'out.json'
    fake = FakeSite(routes)
    data = sb.read_site(out, previous_path=prev, site=fake.make_site(), now=NOW, stdout=io.StringIO())
    assert fake.urls.index(f'{SITE}/set-9001/') < fake.urls.index(f'{SITE}/b1/')
    assert data['builds'][0]['sets'] == ['9002-1']


def test_unreadable_previous_stops(tmp_path):
    bad = tmp_path / 'bad.json'
    bad.write_text('not json', encoding='utf-8')
    with pytest.raises(sb.SiteBuildsError):
        sb.read_site(tmp_path / 'out.json', previous_path=bad, site=FakeSite({}).make_site(), now=NOW, stdout=io.StringIO())


# --- check command and CLI ----------------------------------------------------------------------------


def _write_list(path, builds, *, published='2026-12-28T12:00:00Z', **extra):
    payload = {'format': 1, 'published': published, 'builds': builds, **extra}
    path.write_text(json.dumps(payload), encoding='utf-8')
    return path


def _entry(n, builder='Testa'):
    return {'page': f'{SITE}/b{n}/', 'lastmod': '2026-05-01', 'sets': ['9001-1'], 'name': f'Build {n}',
            'builder': builder, 'io_url': None, 'pdf': False}


def test_check_changed_unchanged_and_floor(tmp_path):
    new = _write_list(tmp_path / 'new.json', [_entry(i) for i in range(90)])
    old = _write_list(tmp_path / 'old.json', [_entry(i) for i in range(100)])
    out = io.StringIO()
    assert sb.check_file(new, stdout=out) == 'changed'
    assert sb.check_file(new, previous_path=old, stdout=out) == 'changed'

    same = _write_list(tmp_path / 'same.json', [_entry(i) for i in range(100)], published='2026-12-29T12:00:00Z')
    assert sb.check_file(same, previous_path=old, stdout=out) == 'unchanged'

    empty_old = _write_list(tmp_path / 'empty_old.json', [])
    assert sb.check_file(new, previous_path=empty_old, stdout=out) == 'changed'

    too_short = _write_list(tmp_path / 'short.json', [_entry(i) for i in range(89)])
    with pytest.raises(sb.SiteBuildsError, match='10%'):
        sb.check_file(too_short, previous_path=old, stdout=io.StringIO())


def test_check_refusals(tmp_path):
    big = tmp_path / 'big.json'
    big.write_bytes(b' ' * (LIST_LIMIT + 1))
    with pytest.raises(sb.SiteBuildsError, match='size limit'):
        sb.check_file(big, stdout=io.StringIO())

    bad_fmt = _write_list(tmp_path / 'bad.json', [_entry(1)])
    bad_fmt.write_text(json.dumps({'format': 2, 'published': '2026-12-28T12:00:00Z', 'builds': []}), encoding='utf-8')
    with pytest.raises(sb.SiteBuildsError, match='refused'):
        sb.check_file(bad_fmt, stdout=io.StringIO())

    empty = _write_list(tmp_path / 'empty.json', [])
    with pytest.raises(sb.SiteBuildsError, match='empty'):
        sb.check_file(empty, stdout=io.StringIO())

    partial = _write_list(tmp_path / 'partial.json', [_entry(1)], partial=True)
    with pytest.raises(sb.SiteBuildsError, match='partial'):
        sb.check_file(partial, stdout=io.StringIO())

    invalid_entry = _write_list(tmp_path / 'inv.json', [_entry(1), {'page': 'bad'}])
    with pytest.raises(sb.SiteBuildsError, match='invalid'):
        sb.check_file(invalid_entry, stdout=io.StringIO())

    repeated = _write_list(tmp_path / 'rep.json', [_entry(1), _entry(1)])
    with pytest.raises(sb.SiteBuildsError, match='repeated'):
        sb.check_file(repeated, stdout=io.StringIO())

    good = _write_list(tmp_path / 'good.json', [_entry(1, builder='Private Name')])
    with pytest.raises(sb.SiteBuildsError, match='excluded') as exc_info:
        sb.check_file(good, excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': '@private name'}), stdout=io.StringIO())
    assert 'Private Name' not in str(exc_info.value)

    unreadable_old = tmp_path / 'old_bad.json'
    unreadable_old.write_text('{bad', encoding='utf-8')
    with pytest.raises(sb.SiteBuildsError, match='previous'):
        sb.check_file(_write_list(tmp_path / 'ok.json', [_entry(1)]), previous_path=unreadable_old, stdout=io.StringIO())


def test_cli_exit_codes(tmp_path, capsys):
    good = _write_list(tmp_path / 'good.json', [_entry(1)])
    assert sb.main(['check', str(good)]) == 0
    assert capsys.readouterr().out.strip().splitlines()[-1] == 'changed'

    missing = tmp_path / 'missing.json'
    assert sb.main(['check', str(missing)]) == 1
    err = capsys.readouterr().err
    assert 'Traceback' not in err and len(err.strip().splitlines()) == 1

    with pytest.raises(SystemExit) as exc_info:
        sb.main(['read'])
    assert exc_info.value.code == 2


def test_broken_urls_in_pages_and_set_number():
    assert sb._same_site_url('http://[bad') is None
    assert sb._normalise_io_url('http://[bad') is None
    assert sb._normalise_set_path('http://[bad') is None
    assert sb._is_search_link('http://[bad') is False
    html = (
        f'<div class="entry-content"><p>From: <a href="http://[bad">B</a> <a href="{SITE}/set-9001">9001</a><br>'
        f'Name: Box<br><a href="http://[bad">B</a> <a href="{SITE}/f/box.io">I</a> <a href="{SITE}/f/box.pdf">P</a></p>'
        f'<ol class="easy-footnotes-wrapper"><li>Submitted on May 1, 2026 by: '
        f'<a href="http://[bad">B</a> <a href="{SITE}/?s=Testa">Testa</a>.</li></ol></div>'
    ).encode('utf-8')
    page = sb.read_page(html)
    assert (page['set_paths'], page['io_url'], page['pdf'], page['builder']) == (['/set-9001/'], f'{SITE}/f/box.io', True, 'Testa')
    body = b'<div class="entry-content"><p><a href="http://[bad">B</a><a href="https://www.bricklink.com/v2/catalog/catalogitem.page?S=9007-1">BL</a></p></div>'
    assert sb.set_number('/set-invented/', body) == '9007-1'


def test_redirects_to_refused_addresses(tmp_path):
    prev = tmp_path / 'prev.json'
    prev.write_text(json.dumps({
        'format': 1, 'published': '2026-12-01T00:00:00Z',
        'builds': [{**_entry(1, builder=None), 'name': 'Old'}],
        'read': {'sets': {}, 'left_out': {}, 'open': []},
    }), encoding='utf-8')
    routes = _default_routes([f'{SITE}/b1/', f'{SITE}/b2/'], {
        f'{SITE}/b1/': _reply(status=302, headers={'Location': 'https://evil.test/x/'}),
        f'{SITE}/b2/': _build_html(name='Two'),
        f'{SITE}/set-9001/': _reply(status=302, headers={'Location': f'{SITE}/file.io'}),
    })
    log = io.StringIO()
    data = sb.read_site(tmp_path / 'out.json', previous_path=prev, site=FakeSite(routes).make_site(), now=NOW, stdout=log)
    assert [(b['name'], b['lastmod']) for b in data['builds']] == [('Old', '2026-05-01')]
    assert 'Left out, not read: 1' in log.getvalue()
    for reply in (_reply(status=302, headers={'Location': 'https://evil.test/s.xml'}), _reply(status=500)):
        with pytest.raises(sb.SiteBuildsError) as exc:
            sb.read_site(tmp_path / 'n.json', site=FakeSite({sb.ROBOTS_URL: _reply(status=404), sb.SITEMAP_INDEX_URL: reply}).make_site(), now=NOW, stdout=io.StringIO())
        assert str(exc.value) == 'Could not read the site map index.'
    sm = {sb.ROBOTS_URL: _reply(status=404), sb.SITEMAP_INDEX_URL: _sitemap_index('/post-sitemap.xml'),
          f'{SITE}/post-sitemap.xml': _reply(status=302, headers={'Location': 'https://evil.test/p.xml'})}
    with pytest.raises(sb.SiteBuildsError) as exc:
        sb.read_site(tmp_path / 'n.json', site=FakeSite(sm).make_site(), now=NOW, stdout=io.StringIO())
    assert str(exc.value) == 'Could not read site map /post-sitemap.xml.'


def test_failed_set_page_keeps_old_note_across_three_runs(tmp_path):
    r1, r2, r3 = tmp_path / 'r1.json', tmp_path / 'r2.json', tmp_path / 'r3.json'
    p1 = [(f'{SITE}/set-9001/', '2026-05-01'), (f'{SITE}/b1/', '2026-05-01')]
    p2 = [(f'{SITE}/set-9001/', '2026-06-01'), (f'{SITE}/b1/', '2026-05-01')]
    sb.read_site(r1, site=FakeSite(_default_routes(p1, {
        f'{SITE}/set-9001/': _set_html('https://www.bricklink.com/v2/catalog/catalogitem.page?S=9001-1'),
        f'{SITE}/b1/': _build_html(name='One'),
    })).make_site(), now=NOW, stdout=io.StringIO())
    d2 = sb.read_site(r2, previous_path=r1, site=FakeSite(_default_routes(p2, {f'{SITE}/set-9001/': _reply(status=500)})).make_site(), now=NOW, stdout=io.StringIO())
    assert d2['read']['sets']['/set-9001/'] == ['9001-1', '2026-05-01'] and d2['builds'][0]['sets'] == ['9001-1']
    fake3 = FakeSite(_default_routes(p2, {
        f'{SITE}/set-9001/': _set_html('https://www.bricklink.com/v2/catalog/catalogitem.page?S=9002-1'),
        f'{SITE}/b1/': _build_html(name='One'),
    }))
    d3 = sb.read_site(r3, previous_path=r2, site=fake3.make_site(), now=NOW, stdout=io.StringIO())
    assert f'{SITE}/set-9001/' in fake3.urls and f'{SITE}/b1/' in fake3.urls
    assert d3['builds'][0]['sets'] == ['9002-1'] and d3['read']['sets']['/set-9001/'] == ['9002-1', '2026-06-01']


def test_unknown_set_number_rereads_left_out_and_open_builds(tmp_path):
    multi = f'<div class="entry-content"><p>From: <a href="{SITE}/set-9001">9001</a> <a href="{SITE}/set-invented">P</a><br>Name: Multi</p></div>'.encode()
    only = f'<div class="entry-content"><p>From: <a href="{SITE}/set-invented">P</a><br>Name: Only</p></div>'.encode()
    p1 = [(f'{SITE}/set-9001/', '2026-05-01'), (f'{SITE}/set-invented/', '2026-05-01'),
          (f'{SITE}/multi/', '2026-05-01'), (f'{SITE}/only/', '2026-05-01'), (f'{SITE}/idea/', '2026-05-01')]
    r1, r2, r3 = tmp_path / 'r1.json', tmp_path / 'r2.json', tmp_path / 'r3.json'
    d1 = sb.read_site(r1, site=FakeSite(_default_routes(p1, {
        f'{SITE}/set-9001/': _set_html('https://www.bricklink.com/v2/catalog/catalogitem.page?S=9001-1'),
        f'{SITE}/set-invented/': _set_html(''), f'{SITE}/multi/': multi, f'{SITE}/only/': only,
        f'{SITE}/idea/': b'<div class="entry-content"><p>From: Idea Book</p></div>',
    })).make_site(), now=NOW, stdout=io.StringIO())
    assert d1['read']['open'] == ['/multi/'] and d1['read']['left_out']['/only/'] == ['2026-05-01', 'set number not known']
    fake2 = FakeSite(_default_routes(p1))
    d2 = sb.read_site(r2, previous_path=r1, site=fake2.make_site(), now=NOW, stdout=io.StringIO())
    assert d2['read']['open'] == ['/multi/'] and f'{SITE}/multi/' not in fake2.urls and f'{SITE}/only/' not in fake2.urls
    p3 = [p1[0], (f'{SITE}/set-invented/', '2026-06-01'), *p1[2:]]
    fake3 = FakeSite(_default_routes(p3, {
        f'{SITE}/set-invented/': _set_html('https://www.bricklink.com/v2/catalog/catalogitem.page?S=9005-1'),
        f'{SITE}/multi/': multi, f'{SITE}/only/': only,
    }))
    d3 = sb.read_site(r3, previous_path=r2, site=fake3.make_site(), now=NOW, stdout=io.StringIO())
    assert f'{SITE}/idea/' not in fake3.urls and d3['read']['open'] == []
    assert {b['page']: b['sets'] for b in d3['builds']} == {f'{SITE}/multi/': ['9001-1', '9005-1'], f'{SITE}/only/': ['9005-1']}
    for raw_open, exp in ((['bad', 1, '/ok/'], {'/ok/'}), ('nope', set())):
        bad = tmp_path / 'bo.json'
        bad.write_text(json.dumps({'format': 1, 'published': '2026-12-01T00:00:00Z', 'builds': [], 'read': {'open': raw_open}}), encoding='utf-8')
        assert sb._load_previous(bad)[4] == exp


def test_previous_note_reason_and_lastmod_validation(tmp_path):
    prev = tmp_path / 'prev.json'
    prev.write_text(json.dumps({
        'format': 1, 'published': '2026-12-01T00:00:00Z', 'builds': [],
        'read': {
            'sets': {'/set-9001/': ['9001-1', '2026-05-01\nbad']},
            'left_out': {'/bad/': ['2026-05-01', 'x\n::error::y'], '/lm/': ['2026-05-01\x7f', 'not a build'], '/ok/': ['2026-05-01', 'from an idea book']},
        },
    }), encoding='utf-8')
    loaded = sb._load_previous(prev)
    assert loaded[2] == {} and loaded[3] == {'/ok/': ('2026-05-01', 'from an idea book')}
    routes = _default_routes([(f'{SITE}/bad/', '2026-05-01'), (f'{SITE}/ok/', '2026-05-01'), (f'{SITE}/set-9001/', '2026-05-01')], {
        f'{SITE}/bad/': _build_html(name='Read Again'), f'{SITE}/set-9001/': _set_html(),
    })
    fake, log = FakeSite(routes), io.StringIO()
    data = sb.read_site(tmp_path / 'out.json', previous_path=prev, site=fake.make_site(), now=NOW, stdout=log)
    assert f'{SITE}/bad/' in fake.urls and f'{SITE}/ok/' not in fake.urls
    assert '::error::y' not in log.getvalue() and [b['name'] for b in data['builds']] == ['Read Again']


def test_label_value_flush_and_main_oserror(tmp_path, monkeypatch, capsys):
    text = 'Name:Year Released: 1999'
    assert [(label, text[start:end].strip()) for label, start, end in sb._line_labels(text)] == [
        ('name', ''),
        ('year released', '1999'),
    ]
    page = sb.read_page(f'<h1 class="entry-title">H</h1><div class="entry-content"><p>From: <a href="{SITE}/set-9001">9001</a><br>Name:Year Released: 1999</p></div>'.encode())
    assert (page['name'], page['name_from_heading']) == ('H', True)

    class TrackingStream:
        def __init__(self):
            self.events = []

        def write(self, text):
            self.events.append(('w', text))
            return len(text)

        def flush(self):
            self.events.append(('f',))

    pages = [f'{SITE}/p{i}/' for i in range(100)]
    stream = TrackingStream()
    sb.read_site(tmp_path / 'out.json', site=FakeSite(_default_routes(pages, {p: _reply(status=404) for p in pages})).make_site(), now=NOW, stdout=stream)
    assert stream.events[stream.events.index(('w', 'Progress: 100 pages checked.\n')) + 1] == ('f',)

    monkeypatch.setattr(sb, 'read_site', lambda *_a, **_k: (_ for _ in ()).throw(OSError('disk full')))
    assert sb.main(['read', '--out', str(tmp_path / 'out.json')]) == 1
    assert capsys.readouterr().err == 'The list could not be written or read.\n'


def test_gone_or_forbidden_set_page_falls_back_to_slug(tmp_path):
    robots = b'User-agent: Brick Work list reader\nDisallow: /set-9002/\n'
    pages = [(f'{SITE}/b1/', '2026-05-01'), (f'{SITE}/b2/', '2026-05-01'), (f'{SITE}/b3/', '2026-05-01'),
             (f'{SITE}/set-9001/', '2026-05-01'), (f'{SITE}/set-9002/', '2026-05-01')]
    routes = _default_routes(pages, {
        sb.ROBOTS_URL: _reply(robots),
        f'{SITE}/b1/': _build_html(name='Gone Set', set_url=f'{SITE}/set-9001', set_label='9001'),
        f'{SITE}/b2/': _build_html(name='Forbidden Set', set_url=f'{SITE}/set-9002', set_label='9002'),
        f'{SITE}/b3/': _build_html(name='Unknown Gone', set_url=f'{SITE}/set-invented', set_label='P'),
        f'{SITE}/set-9001/': _reply(status=404),
        f'{SITE}/set-invented/': _reply(status=410),
    })
    fake = FakeSite(routes)
    data = sb.read_site(tmp_path / 'out.json', site=fake.make_site(), now=NOW, stdout=io.StringIO())
    assert {b['name']: b['sets'] for b in data['builds']} == {'Gone Set': ['9001-1'], 'Forbidden Set': ['9002-1']}
    assert f'{SITE}/set-9002/' not in fake.urls
    assert data['read']['sets'] == {'/set-9001/': ['9001-1', '2026-05-01'], '/set-invented/': [None, '']}
    assert data['read']['left_out'] == {'/b3/': ['2026-05-01', 'set number not known']}


def test_failed_reread_after_set_change_clears_lastmod_across_three_runs(tmp_path):
    r1, r2, r3 = tmp_path / 'r1.json', tmp_path / 'r2.json', tmp_path / 'r3.json'
    p1 = [(f'{SITE}/set-9001/', '2026-05-01'), (f'{SITE}/b1/', '2026-05-01')]
    p2 = [(f'{SITE}/set-9001/', '2026-06-01'), (f'{SITE}/b1/', '2026-05-01')]
    sb.read_site(r1, site=FakeSite(_default_routes(p1, {
        f'{SITE}/set-9001/': _set_html('https://www.bricklink.com/v2/catalog/catalogitem.page?S=9001-1'),
        f'{SITE}/b1/': _build_html(name='One'),
    })).make_site(), now=NOW, stdout=io.StringIO())
    d2 = sb.read_site(r2, previous_path=r1, site=FakeSite(_default_routes(p2, {
        f'{SITE}/set-9001/': _set_html('https://www.bricklink.com/v2/catalog/catalogitem.page?S=9002-1'),
        f'{SITE}/b1/': _reply(status=500),
    })).make_site(), now=NOW, stdout=io.StringIO())
    assert d2['builds'][0]['sets'] == ['9001-1'] and d2['builds'][0]['lastmod'] == ''
    fake3 = FakeSite(_default_routes(p2, {f'{SITE}/b1/': _build_html(name='One')}))
    d3 = sb.read_site(r3, previous_path=r2, site=fake3.make_site(), now=NOW, stdout=io.StringIO())
    assert f'{SITE}/b1/' in fake3.urls and f'{SITE}/set-9001/' not in fake3.urls
    assert d3['builds'][0]['sets'] == ['9002-1'] and d3['builds'][0]['lastmod'] == '2026-05-01'


def test_read_page_collects_credit_lines():
    two_lines = sb.read_page(_build_html(submitted='Builder One<br>Builder Two'))
    assert two_lines['builder'] == 'Builder One'
    assert two_lines['names'] == ['Builder One']
    assert two_lines['credit_lines'] == ['Builder Two']

    multi_before_label = sb.read_page(
        f'<div class="entry-content"><p>From: <a href="{SITE}/set-9001">9001</a><br>'
        'Name: Invented Tower<br>'
        'Submitted by: Builder One<br>and Builder Two (photos)<br>more notes<br>'
        'Year Released: 2020<br>After label</p></div>'.encode('utf-8')
    )
    assert multi_before_label['builder'] == 'Builder One'
    assert multi_before_label['names'] == ['Builder One']
    assert multi_before_label['credit_lines'] == ['and Builder Two (photos)', 'more notes']

    empty_first = sb.read_page(_build_html(submitted='<br>Builder Two'))
    assert empty_first['builder'] is None
    assert empty_first['names'] == []
    assert empty_first['credit_lines'] == ['Builder Two']

    to_end = sb.read_page(
        f'<div class="entry-content"><p>From: <a href="{SITE}/set-9001">9001</a><br>'
        'Name: Invented Tower<br>'
        'Submitted by: Builder One<br>Builder Two</p></div>'.encode('utf-8')
    )
    assert to_end['credit_lines'] == ['Builder Two']

    nested_end = sb.read_page(
        f'<div class="entry-content"><p>From: <a href="{SITE}/set-9001">9001</a><br>'
        'Name: Invented Tower<br>'
        'Submitted by: Builder One From: Germany<br>After nested</p></div>'.encode('utf-8')
    )
    assert nested_end['builder'] == 'Builder One'
    assert nested_end['credit_lines'] == []

    no_submitted = sb.read_page(_build_html(submitted=None))
    assert no_submitted['credit_lines'] == []
