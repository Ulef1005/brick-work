"""Left-out builders, set numbers, the time limit and the 10 % rule of scripts/site_builds.py (#1975); invented data, no network."""
import io
import json

import pytest

from brickwork.core.site_builds import _is_set_number as app_is_set_number, parse_list
from tests.test_site_builds_script import (
    NOW,
    SITE,
    FakeSite,
    _build_html,
    _default_routes,
    _entry,
    _reply,
    _set_html,
    _write_list,
    sb,
)


# --- 4. names of a page -------------------------------------------------------------------------------


def test_submitted_by_is_used_when_the_footnotes_name_nobody():
    page = sb.read_page(_build_html(
        submitted='Testb',
        footnotes=[
            'Photo added on May 1, 2026.',
            'Name submitted on May 2, 2026 by: TBD.',
        ],
    ))
    assert page['builder'] == 'Testb'
    assert page['names'] == ['Testb']


def test_every_name_of_the_page_is_known():
    page = sb.read_page(_build_html(
        submitted='Testb',
        footnotes=[
            f'Name and .io file submitted on May 1, 2026 by: <a href="{SITE}/?s=Testa">Testa</a>.',
            f'PDF submitted on May 2, 2026 by: <a href="{SITE}/?s=Testa">Testa</a>.',
            'Correction submitted on May 3, 2026 by: TBD.',
        ],
    ))
    assert page['builder'] == 'Testa'
    assert set(page['names']) == {'Testa', 'Testb'}
    assert len(page['names']) == 2


@pytest.mark.parametrize('html_body, expected_kind, expected_sets', [
    (
        '<div class="entry-content"><p>Name: Invented Tower Submitted by: Testb</p></div>',
        'not_a_build',
        [],
    ),
    (
        f'<div class="entry-content"><p>From: <a href="{SITE}/set-9001">9001</a> '
        'Name: Invented Tower Submitted by: Testb</p></div>',
        'build',
        ['/set-9001/'],
    ),
    (
        f'<div class="entry-content"><p>From: <a href="{SITE}/set-9001">9001</a><br>'
        'Submitted by: Testb Name: Invented Tower</p></div>',
        'build',
        ['/set-9001/'],
    ),
])
def test_labels_on_one_line(html_body, expected_kind, expected_sets):
    page = sb.read_page(html_body.encode('utf-8'))
    assert page['kind'] == expected_kind
    assert page['set_paths'] == expected_sets
    assert page['name'] == 'Invented Tower'
    assert page['builder'] == 'Testb'
    assert page['names'] == ['Testb']


def test_a_name_not_shown_is_left_out_too(tmp_path):
    pages = [(f'{SITE}/b1/', '2026-05-01'), (f'{SITE}/set-9001/', '2026-05-01')]
    routes = _default_routes(pages, {
        f'{SITE}/b1/': _build_html(
            name='Invented Tower',
            submitted='Testb',
            footnotes=[f'Name and .io file submitted on May 1, 2026 by: <a href="{SITE}/?s=Testa">Testa</a>.'],
        ),
        f'{SITE}/set-9001/': _set_html(),
    })
    out = tmp_path / 'out.json'
    log = io.StringIO()
    fake = FakeSite(routes)
    data = sb.read_site(
        out,
        site=fake.make_site(),
        excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Testb'}),
        now=NOW,
        stdout=log,
    )
    raw = out.read_text(encoding='utf-8')
    output = log.getvalue()
    assert data['builds'] == []
    assert '/b1/' not in data['read']['left_out']
    assert '/b1/' not in data['read']['open']
    assert f'{SITE}/set-9001/' not in fake.urls
    assert 'Testb' not in raw and 'Testa' not in raw and '/b1/' not in raw
    assert 'Testb' not in output and '/b1/' not in output
    assert 'Left out, excluded: 1' in output


# --- 5. comparing names -------------------------------------------------------------------------------


@pytest.mark.parametrize('secret, page_name', [
    ('Ren\u00e9e', 'Rene\u0301e'),
    ('Rene\u0301e', 'Ren\u00e9e'),
    ('Hidden Maker', 'Hid\u200bden Maker'),
    ('Ren\u00e9e', 'Rene\u200d\u0301e'),
    ('Hidden Maker', '\ufeffHidden Maker'),
    ('Testa', '\uff34\uff45\uff53\uff54\uff41'),
    ('Testa', '\uff20Testa'),
    ('HIDDEN MAKER', 'hidden maker'),
    ('Hidden  Maker', 'Hidden\u00a0Maker'),
    ('@Testa', 'Testa'),
])
def test_names_are_compared_without_their_spelling_details(secret, page_name):
    assert sb._normalise_builder_key(secret) == sb._normalise_builder_key(page_name)
    assert sb._is_excluded(page_name, sb.load_excluded({'SITE_BUILDS_EXCLUDE': secret})) is True
    assert sb._normalise_builder_key('Testa') != sb._normalise_builder_key('Testb')


# --- 6. pages of a left-out builder -------------------------------------------------------------------


_HIDDEN_PAGES = {
    'not_a_build': (
        b'<div class="entry-content"><p>Just news.<br>Submitted by: Hidden Maker</p></div>',
        'left_out',
    ),
    'idea_book': (
        b'<div class="entry-content"><p>From: Invented Idea Book 1<br>Name: Box<br>Submitted by: Hidden Maker</p></div>',
        'left_out',
    ),
    'unknown_set': (
        f'<div class="entry-content"><p>From: <a href="{SITE}/set-invented">P</a><br>'
        'Name: Box<br>Submitted by: Hidden Maker</p></div>'.encode('utf-8'),
        'left_out',
    ),
    'no_name': (
        f'<div class="entry-content"><p>From: <a href="{SITE}/set-9001">9001</a><br>'
        'Name: TBD<br>Submitted by: Hidden Maker</p></div>'.encode('utf-8'),
        'left_out',
    ),
    'build': (
        f'<div class="entry-content"><p>From: <a href="{SITE}/set-9001">9001</a> '
        f'<a href="{SITE}/set-invented">P</a><br>Name: Invented Tower<br>'
        'Submitted by: Hidden Maker</p></div>'.encode('utf-8'),
        'build',
    ),
}


@pytest.mark.parametrize('page_kind', ['not_a_build', 'idea_book', 'unknown_set', 'no_name', 'build'])
@pytest.mark.parametrize('has_previous', [False, True])
def test_no_trace_of_a_left_out_builder(tmp_path, page_kind, has_previous):
    body, expected_place = _HIDDEN_PAGES[page_kind]
    pages = [
        (f'{SITE}/hidden-page/', '2026-05-01'),
        (f'{SITE}/set-9001/', '2026-05-01'),
        (f'{SITE}/set-invented/', '2026-05-01'),
    ]
    routes = _default_routes(pages, {
        f'{SITE}/hidden-page/': body,
        f'{SITE}/set-9001/': _set_html(),
        f'{SITE}/set-invented/': _set_html(''),
    })
    prev = None
    if has_previous:
        prev = tmp_path / 'prev.json'
        prev_data = sb.read_site(
            prev,
            site=FakeSite(routes).make_site(),
            excluded=frozenset(),
            now=NOW,
            stdout=io.StringIO(),
        )
        if expected_place == 'build':
            assert f'{SITE}/hidden-page/' in [b['page'] for b in prev_data['builds']]
            assert '/hidden-page/' in prev_data['read']['open']
        else:
            assert '/hidden-page/' in prev_data['read']['left_out']

    out = tmp_path / 'out.json'
    log = io.StringIO()
    fake = FakeSite(routes)
    data = sb.read_site(
        out,
        previous_path=prev,
        site=fake.make_site(),
        excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Hidden Maker'}),
        now=NOW,
        stdout=log,
    )
    raw = out.read_text(encoding='utf-8')
    output = log.getvalue()
    if not has_previous:
        assert f'{SITE}/set-9001/' not in fake.urls
        assert f'{SITE}/set-invented/' not in fake.urls
    assert data['builds'] == []
    assert '/hidden-page/' not in data['read']['left_out']
    assert '/hidden-page/' not in data['read']['open']
    assert 'Hidden Maker' not in raw and 'hidden-page' not in raw
    assert 'Hidden Maker' not in output and 'hidden-page' not in output
    assert 'Left out, excluded: 1' in output


def test_notes_of_others_stay(tmp_path):
    pages = [(f'{SITE}/other-idea/', '2026-05-01')]
    routes = _default_routes(pages, {
        f'{SITE}/other-idea/': b'<div class="entry-content"><p>From: Invented Idea Book 1<br>Submitted by: Testa</p></div>',
    })
    prev = tmp_path / 'prev.json'
    prev_data = sb.read_site(prev, site=FakeSite(routes).make_site(), excluded=frozenset(), now=NOW, stdout=io.StringIO())
    assert prev_data['read']['left_out']['/other-idea/'] == ['2026-05-01', 'from an idea book']

    log = io.StringIO()
    fake = FakeSite(routes)
    data = sb.read_site(
        tmp_path / 'out.json',
        previous_path=prev,
        site=fake.make_site(),
        excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Hidden Maker'}),
        now=NOW,
        stdout=log,
    )
    assert f'{SITE}/other-idea/' in fake.urls
    assert data['read']['left_out']['/other-idea/'] == ['2026-05-01', 'from an idea book']
    assert 'Left out, from an idea book: 1' in log.getvalue()


def test_a_note_is_dropped_when_the_page_cannot_be_read_again(tmp_path):
    prev = _write_list(
        tmp_path / 'prev.json',
        [],
        read={'sets': {}, 'left_out': {'/noted/': ['2026-05-01', 'from an idea book']}, 'open': []},
    )
    routes = _default_routes([(f'{SITE}/noted/', '2026-05-01')], {f'{SITE}/noted/': _reply(status=500)})
    log = io.StringIO()
    fake = FakeSite(routes)
    data = sb.read_site(
        tmp_path / 'out.json',
        previous_path=prev,
        site=fake.make_site(),
        excluded=sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Hidden Maker'}),
        now=NOW,
        stdout=log,
    )
    assert f'{SITE}/noted/' in fake.urls
    assert '/noted/' not in data['read']['left_out']
    assert 'Left out, not read: 1' in log.getvalue()
    assert 'Left out, from an idea book' not in log.getvalue()


def test_without_left_out_names_notes_are_not_read_again(tmp_path):
    prev = _write_list(
        tmp_path / 'prev.json',
        [],
        read={'sets': {}, 'left_out': {'/noted/': ['2026-05-01', 'from an idea book']}, 'open': []},
    )
    routes = _default_routes([(f'{SITE}/noted/', '2026-05-01')])
    log = io.StringIO()
    fake = FakeSite(routes)
    data = sb.read_site(
        tmp_path / 'out.json',
        previous_path=prev,
        site=fake.make_site(),
        excluded=frozenset(),
        now=NOW,
        stdout=log,
    )
    assert f'{SITE}/noted/' not in fake.urls
    assert data['read']['left_out']['/noted/'] == ['2026-05-01', 'from an idea book']
    assert 'Left out, from an idea book: 1' in log.getvalue()


# --- 7. the 10 % rule ---------------------------------------------------------------------------------


def test_leaving_out_a_builder_does_not_block_the_list(tmp_path):
    old_builds = [_entry(i, builder='Testa') for i in range(80)] + [_entry(i, builder='Testb') for i in range(80, 100)]
    old = _write_list(tmp_path / 'old.json', old_builds)
    new_80 = _write_list(tmp_path / 'new_80.json', [_entry(i, builder='Testa') for i in range(80)])
    new_72 = _write_list(tmp_path / 'new_72.json', [_entry(i, builder='Testa') for i in range(72)])
    new_71 = _write_list(tmp_path / 'new_71.json', [_entry(i, builder='Testa') for i in range(71)])
    excl = sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Testb'})

    assert sb.check_file(new_80, previous_path=old, excluded=excl, stdout=io.StringIO()) == 'changed'
    with pytest.raises(sb.SiteBuildsError, match='10%'):
        sb.check_file(new_80, previous_path=old, excluded=frozenset(), stdout=io.StringIO())
    assert sb.check_file(new_72, previous_path=old, excluded=excl, stdout=io.StringIO()) == 'changed'
    with pytest.raises(sb.SiteBuildsError, match='10%'):
        sb.check_file(new_71, previous_path=old, excluded=excl, stdout=io.StringIO())


def test_the_floor_when_nobody_remains(tmp_path):
    old = _write_list(tmp_path / 'old.json', [_entry(i, builder='Testb') for i in range(10)])
    new = _write_list(tmp_path / 'new.json', [_entry(0, builder='Testa')])
    excl = sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Testb'})
    assert sb.check_file(new, previous_path=old, excluded=excl, stdout=io.StringIO()) == 'changed'


# --- 8. set numbers -----------------------------------------------------------------------------------


@pytest.mark.parametrize('value, expected', [
    ('9001-1', True),
    ('abc-12', True),
    ('a-b-3', True),
    ('bl.12-1', False),
    ('9001', False),
    ('-1', False),
    ('9001-', False),
    ('9001-x', False),
    ('9001-1\n', False),
    ('9001-\u0661', False),
    ('a' * 62 + '-1', True),
    ('a' * 63 + '-1', False),
    ('', False),
    (None, False),
])
def test_set_numbers_match_the_app(value, expected):
    assert sb._is_valid_set_number(value) is expected
    assert app_is_set_number(value) is expected


def test_an_odd_set_number_is_not_known(tmp_path):
    odd_bl = _set_html('https://www.bricklink.com/v2/catalog/catalogitem.page?S=bl.12-1')
    assert sb.set_number('/set-invented-crane/', odd_bl) is None
    two_links = (
        '<div class="entry-content"><p>'
        '<a href="https://www.bricklink.com/v2/catalog/catalogitem.page?S=bl.12-1">Bad</a>'
        '<a href="https://www.bricklink.com/v2/catalog/catalogitem.page?S=9002-1">Good</a>'
        '</p></div>'
    ).encode('utf-8')
    assert sb.set_number('/set-invented-crane/', two_links) == '9002-1'
    assert sb.set_number('/set-9001/', odd_bl) == '9001-1'

    pages = [(f'{SITE}/b1/', '2026-05-01'), (f'{SITE}/set-invented-crane/', '2026-05-01')]
    routes = _default_routes(pages, {
        f'{SITE}/b1/': _build_html(name='Odd Build', set_url=f'{SITE}/set-invented-crane', set_label='Invented Crane'),
        f'{SITE}/set-invented-crane/': odd_bl,
    })
    out1 = tmp_path / 'first.json'
    data1 = sb.read_site(out1, site=FakeSite(routes).make_site(), now=NOW, stdout=io.StringIO())
    assert data1['builds'] == []
    assert data1['read']['sets']['/set-invented-crane/'] == [None, '2026-05-01']
    assert data1['read']['left_out']['/b1/'] == ['2026-05-01', 'set number not known']
    assert parse_list(out1.read_bytes())['left_out'] == 0

    prev = tmp_path / 'prev.json'
    prev.write_text(json.dumps({
        'format': 1,
        'published': '2026-12-01T00:00:00Z',
        'builds': [{
            'page': f'{SITE}/b1/', 'lastmod': '2026-05-01', 'sets': ['bl.12-1'], 'name': 'Odd Build',
            'builder': None, 'io_url': None, 'pdf': False,
        }],
        'read': {'sets': {'/set-invented-crane/': ['bl.12-1', '2026-05-01']}, 'left_out': {}, 'open': []},
    }), encoding='utf-8')
    out2 = tmp_path / 'second.json'
    fake2 = FakeSite(routes)
    data2 = sb.read_site(out2, previous_path=prev, site=fake2.make_site(), now=NOW, stdout=io.StringIO())
    assert f'{SITE}/set-invented-crane/' in fake2.urls
    assert f'{SITE}/b1/' in fake2.urls
    assert data2['builds'] == []
    assert data2['read']['sets']['/set-invented-crane/'] == [None, '2026-05-01']
    assert data2['read']['left_out']['/b1/'] == ['2026-05-01', 'set number not known']
    assert parse_list(out2.read_bytes())['left_out'] == 0


# --- 9. time limit ------------------------------------------------------------------------------------


def test_too_many_pages_for_the_pause_stop_before_the_first(tmp_path):
    assert sb.MAX_READ_MINUTES == 280
    client = FakeSite({}).make_site()
    assert client.pause == sb.PAUSE
    client.set_crawl_delay(600)
    assert client.pause == 600.0
    with pytest.raises(AttributeError):
        client.pause = 1.0

    robots = b'User-agent: *\nCrawl-delay: 600\n'
    sitemap_only = [sb.ROBOTS_URL, sb.SITEMAP_INDEX_URL, f'{SITE}/post-sitemap.xml']

    pages_29 = [(f'{SITE}/p{i}/', '2026-05-01') for i in range(29)]
    fake_29 = FakeSite(_default_routes(pages_29, {sb.ROBOTS_URL: _reply(robots)}))
    out_29 = tmp_path / 'out_29.json'
    with pytest.raises(sb.SiteBuildsError) as exc_29:
        sb.read_site(out_29, site=fake_29.make_site(), now=NOW, stdout=io.StringIO())
    msg_29 = str(exc_29.value)
    assert 'minutes' in msg_29 and '29' in msg_29 and '290' in msg_29
    assert len(msg_29.strip().splitlines()) == 1
    assert sb.SITE_HOST not in msg_29 and 'http' not in msg_29
    assert fake_29.urls == sitemap_only
    assert not out_29.exists()

    pages_28 = [(f'{SITE}/p{i}/', '2026-05-01') for i in range(28)]
    routes_28 = _default_routes(pages_28, {sb.ROBOTS_URL: _reply(robots), **{p: _reply(status=404) for p, _ in pages_28}})
    fake_28 = FakeSite(routes_28)
    out_28 = tmp_path / 'out_28.json'
    sb.read_site(out_28, site=fake_28.make_site(), now=NOW, stdout=io.StringIO())
    assert out_28.exists()
    assert len(fake_28.urls) == len(sitemap_only) + 28

    pages_and_sets = (
        [(f'{SITE}/p{i}/', '2026-05-01') for i in range(20)]
        + [(f'{SITE}/set-{9000 + i}/', '2026-05-01') for i in range(9)]
    )
    fake_sets = FakeSite(_default_routes(pages_and_sets, {sb.ROBOTS_URL: _reply(robots)}))
    out_sets = tmp_path / 'out_sets.json'
    with pytest.raises(sb.SiteBuildsError) as exc_sets:
        sb.read_site(out_sets, site=fake_sets.make_site(), now=NOW, stdout=io.StringIO())
    msg_sets = str(exc_sets.value)
    assert 'minutes' in msg_sets and '29' in msg_sets and '290' in msg_sets
    assert sb.SITE_HOST not in msg_sets and 'http' not in msg_sets
    assert fake_sets.urls == sitemap_only
    assert not out_sets.exists()

    known_pages = [(f'{SITE}/b{i}/', '2026-05-01') for i in range(29)]
    prev = _write_list(tmp_path / 'prev.json', [_entry(i) for i in range(29)])
    fake_prev = FakeSite(_default_routes(known_pages, {sb.ROBOTS_URL: _reply(robots)}))
    out_prev = tmp_path / 'out_prev.json'
    data_prev = sb.read_site(out_prev, previous_path=prev, site=fake_prev.make_site(), now=NOW, stdout=io.StringIO())
    assert out_prev.exists() and len(data_prev['builds']) == 29
    assert fake_prev.urls == sitemap_only

    routes_lim = _default_routes(pages_29, {sb.ROBOTS_URL: _reply(robots), **{p: _reply(status=404) for p, _ in pages_29}})
    fake_lim = FakeSite(routes_lim)
    out_lim = tmp_path / 'out_lim.json'
    data_lim = sb.read_site(out_lim, limit=5, site=fake_lim.make_site(), now=NOW, stdout=io.StringIO())
    assert out_lim.exists() and data_lim['partial'] is True
    assert len(fake_lim.urls) == len(sitemap_only) + 5


# --- 10. how many names -------------------------------------------------------------------------------


def test_the_number_of_left_out_names_is_printed(tmp_path, monkeypatch):
    good = _write_list(tmp_path / 'good.json', [_entry(1, builder='Testc')])
    routes = _default_routes([(f'{SITE}/b1/', '2026-05-01')], {f'{SITE}/b1/': _reply(status=404)})
    two = sb.load_excluded({'SITE_BUILDS_EXCLUDE': 'Testa\nTestb\n'})

    for excl, count in ((frozenset(), 0), (two, 2)):
        read_log = io.StringIO()
        sb.read_site(tmp_path / f'r{count}.json', site=FakeSite(routes).make_site(), excluded=excl, now=NOW, stdout=read_log)
        read_out = read_log.getvalue()
        assert read_out.splitlines()[0] == f'Left out by name: {count}'
        assert 'Testa' not in read_out and 'Testb' not in read_out

        check_log = io.StringIO()
        assert sb.check_file(good, excluded=excl, stdout=check_log) == 'changed'
        check_out = check_log.getvalue()
        assert check_out.splitlines()[0] == f'Left out by name: {count}'
        assert check_out.splitlines()[-1] == 'changed'
        assert 'Testa' not in check_out and 'Testb' not in check_out

    fail_log = io.StringIO()
    with pytest.raises(sb.SiteBuildsError):
        sb.check_file(tmp_path / 'missing.json', excluded=two, stdout=fail_log)
    assert fail_log.getvalue().splitlines()[0] == 'Left out by name: 2'
    assert 'Testa' not in fail_log.getvalue() and 'Testb' not in fail_log.getvalue()

    for missing in (True, False):
        if missing:
            monkeypatch.delenv('SITE_BUILDS_EXCLUDE', raising=False)
        else:
            monkeypatch.setenv('SITE_BUILDS_EXCLUDE', '')
        read_log = io.StringIO()
        sb.read_site(tmp_path / f'env_{missing}.json', site=FakeSite(routes).make_site(), now=NOW, stdout=read_log)
        assert read_log.getvalue().splitlines()[0] == 'Left out by name: 0'

        check_log = io.StringIO()
        assert sb.check_file(good, stdout=check_log) == 'changed'
        assert check_log.getvalue().splitlines()[0] == 'Left out by name: 0'
        assert check_log.getvalue().splitlines()[-1] == 'changed'
