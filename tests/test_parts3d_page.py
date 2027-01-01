"""The page "3D parts" without a script: search, tree, states and paging. Invented parts only, no network."""
import re
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
import pytest

from brickwork.core import part_inventory, part_search as ps, part_shape, part_tree as pt
from tests.app4 import app4, client, coll, make_pair  # noqa: F401  (the fixtures)
from tests.test_part_shape import _library, _part

URL = '/workbench/3d-parts'
ROCK, THINGS = 9009, 9003
BOULDERS = [(f'993{n:02d}', f'Syn Boulder 1 x {n}', ROCK) for n in range(1, 9)] + [('99310', 'Syn Boulder Lump', ROCK)]
PARTS = BOULDERS + [('99320', 'Syn Boulder 1 x 1 Glyph', ROCK), ('99401', 'Syn Quorl Zib Fleep', THINGS), ('99402', 'Syn Quorl Zib', THINGS),
                    ('99403', 'Syn Quorl Fleep', THINGS), ('99411', 'Syn Mivbrick Quorlo', THINGS), ('99412', 'Syn Mivbrick Plain', THINGS),
                    ('99421', 'Syn Wubba Glip Snarf', THINGS), ('99422', 'Syn Wubba', THINGS)]
USED = [(number, 9101) for number, _, _ in BOULDERS] + [('99301', 9102)]


def _dump():
    return {
        'themes': [[9600, 'Syn Theme', '']],
        'sets': [['990-1', 'Syn Page Set', 2000, 9600, 1, '']],
        'inventories': [[9901, 1, '990-1']],
        'inventory_parts': [[9901, number, colour, 1, 'False', ''] for number, colour in USED],
        'colors': [[9101, 'Vexil', '112233', 'False', 0, 0, 2000, 2020], [9102, 'Zorv', '445566', 'False', 0, 0, 2000, 2020]],
        'part_categories': [[ROCK, 'Rock'], [THINGS, 'Minifig Accessories']],
        'parts': [[number, name, category, 'Plastic'] for number, name, category in PARTS],
        'part_relationships': [['P', '99320', '99301']],
    }


@pytest.fixture
def pair(tmp_path, monkeypatch):
    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    path = make_pair(tmp_path, extra_dump=_dump())
    ps.build(tmp_path / 'catalogue.db', ps.index_path(path))
    return path


def _get(client, **query):
    response = client.get(URL, query_string=query)
    assert response.status_code == 200
    return BeautifulSoup(response.text, 'html.parser')


def _text(node):
    return ' '.join(node.get_text(' ').split()).replace(' .', '.')


def _region(client, **query):
    return _get(client, **query).select_one('#bw-p3d-region')


def _numbers(soup):
    """The numbers of the main grid; the near matches under it are not results."""
    return [n.text for n in soup.select('.bw-p3d-num') if not n.find_parent(class_='bw-p3d-near')]


def _notes(soup):
    return [_text(p) for p in soup.select('.bw-p3d-note')]


def _query(href):
    return {k: v[0] for k, v in parse_qs(urlsplit(href).query).items()}


def test_login_and_menu(app4, client):
    assert app4.test_client().get(URL).status_code == 302
    soup = _get(client)
    assert [a.select_one('.nav-title').text for a in soup.select('nav.sub a[aria-current="page"]')] == ['3D parts']


def test_start_page(client, pair):
    for prints, note in ((False, 'Prints not counted'), (True, 'Prints and stickers counted')):
        soup = _get(client, **({'prints': '1'} if prints else {}))
        wanted = [g for g in pt.groups(pair, prints=prints)['groups'] if g['count']]
        assert [n.text for n in soup.select('.bw-p3d-g .bw-p3d-n')] == [g['name'] for g in wanted]
        assert [n.text.split()[0] for n in soup.select('.bw-p3d-g .bw-p3d-m')] == [f'{g["count"]:,}' for g in wanted]
        assert _text(soup.select_one('.bw-p3d-r')) == note
        switch = soup.select_one('[data-p3d-prints]')
        assert switch['role'] == 'switch' and switch['aria-checked'] == ('true' if prints else 'false') and switch['value'] == ('0' if prints else '1')
    assert soup.select_one('#bw-p3d-form button')['type'] == 'submit' and soup.select_one('#bw-p3d-form button').text == 'Find'
    assert soup.select_one('img[src*="parts3d/nature.png"]')
    assert soup.select_one('#bw-p3d-status').text == ''


def test_what_the_script_needs(client):
    soup = _get(client)
    assert soup.select_one('[data-p3d-clear]').has_attr('hidden') and soup.select_one('script[src*="bw-parts3d.js"]').has_attr('defer')
    assert not _get(client, q='boulder').select_one('[data-p3d-clear]').has_attr('hidden')
    assert _get(client, node='c9009').select_one('#bw-p3d-form [data-p3d-everywhere]').text == 'Find in all parts'


def test_toggle_redirects_to_the_same_address(client):
    response = client.get(URL, query_string={'q': 'boulder', 'node': 'c9009', 'toggle': '1'})
    assert response.status_code == 302 and _query(response.location) == {'q': 'boulder', 'node': 'c9009', 'prints': '1'}
    response = client.get(URL, query_string={'q': 'boulder', 'prints': '1', 'toggle': '0'})
    assert _query(response.location) == {'q': 'boulder'}


def test_words_as_page_and_fragment(client):
    soup = _get(client, q='boulder')
    assert soup.select_one('#bw-p3d-q')['value'] == 'boulder' and soup.select_one('[data-p3d-clear]')['aria-label'] == 'Clear'
    region = soup.select_one('#bw-p3d-region')
    assert region['data-total'] == '9' and region['data-say'] == '9 results' and _text(region.select_one('h2')) == 'Results · 9'
    response = client.get(URL, query_string={'q': 'boulder', 'fragment': '1'})
    fragment = BeautifulSoup(response.text, 'html.parser')
    assert '<html' not in response.text and [n.get('id') for n in fragment.find_all(recursive=False)] == ['bw-p3d-region']
    assert fragment.div['data-address'] == region['data-address'] == URL + '?q=boulder'
    assert _numbers(fragment) == _numbers(region)


def test_cache_control_is_no_store(client, monkeypatch):
    """Every answer of the 3D parts page carries Cache-Control: no-store."""
    from brickwork.web import part_views
    for query, code in (({'q': 'boulder'}, 200), ({'q': 'boulder', 'fragment': '1'}, 200), ({'q': 'boulder', 'toggle': '1'}, 302)):
        response = client.get(URL, query_string=query)
        assert response.status_code == code and response.headers.get('Cache-Control') == 'no-store'
        if query.get('fragment') == '1':
            assert response.mimetype == 'text/html' and response.text == response.text.strip()
    monkeypatch.setattr(part_views, '_is_read_only', lambda: True)
    for query in ({'q': 'boulder'}, {'q': 'boulder', 'fragment': '1'}):
        response = client.get(URL, query_string=query)
        assert response.status_code == 200 and response.headers.get('Cache-Control') == 'no-store'
    form = BeautifulSoup(client.get(URL).text, 'html.parser').select_one('#bw-p3d-form')
    assert not form.has_attr('data-csrf') and not form.has_attr('data-p3d-missed')


def test_typing_mistakes_and_unfinished_words(client):
    region = _region(client, q='Boulderr')
    assert _notes(region)[0] == 'Showing results for boulder. Search for “Boulderr” instead'
    assert _query(region.select_one('.bw-p3d-note a')['href']) == {'q': 'Boulderr', 'exact': '1'}
    for query in (dict(unfinished='1'), dict(exact='1')):
        assert not any('Showing results' in note for note in _notes(_region(client, q='Boulderr', **query)))


def test_nothing_found(client):
    region = _region(client, q='qqqqz wwwwz')
    assert region['data-say'] == 'No part fits' and region.h2.text == 'No part fits “qqqqz wwwwz”'
    assert [a.text for a in region.select('.bw-p3d-acts a')] == ['See the groups', 'Open Part Spotter']
    assert not region.select('.bw-p3d-h')
    inside = _region(client, q='qqqqz', node='c9009')
    assert [a.text for a in inside.select('.bw-p3d-acts a')] == ['Find in all parts', 'See the groups', 'Open Part Spotter']


def test_a_missing_word(client):
    region = _region(client, q='boulder qqqqz')
    assert 'No part has every word. These fit all but “qqqqz”.' in _notes(region)
    assert region['data-say'] == '9 results, without “qqqqz”'


@pytest.mark.parametrize('words,line', [('quorlo mivbrick', 'These fit all but “quorlo”.'), ('quorl zib fleep', 'These fit all but one word.'),
                                        ('wubba glip snarf', 'These fit all but two words.')])
def test_near_matches(client, words, line):
    region = _region(client, q=words)
    near = region.select_one('section[aria-label="Near matches"]')
    assert _text(near.p) == line and near.select('.bw-p3d-c') and ' near match' in region['data-say']


def test_colour_in_the_words(client):
    region = _region(client, q='boulder zorv')
    assert 'Parts that exist in Zorv. Show every colour' in _notes(region) and _numbers(region) == ['99301']
    wide = _region(client, q='boulder zorv', every_colour='1')
    assert 'Parts in every colour. Show only Zorv' in _notes(wide) and len(_numbers(wide)) == 9


def test_prints_lines(client):
    region = _region(client, q='boulder 1x1')
    assert '1 result without prints. Show prints and stickers too' in _notes(region)
    only = _region(client, q='glyph')
    assert 'No result without prints. Show prints and stickers too' in _notes(only) and not only.select('.bw-p3d-box')
    assert _numbers(_region(client, q='glyph', prints='1')) == ['99320']


def test_no_catalogue_preparing_unavailable(client, pair, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(ps, 'catalogue_path', lambda path: pair.parent / 'absent.db')
        region = _region(client)
        assert region.h2.text == 'There is no catalogue yet' and region.select_one('a.btn').text == 'Load the catalogue'
        assert not region.select('.bw-p3d-g, .bw-p3d-h')
    ps.index_path(pair).unlink()
    region = _region(client, q='boulder', node='c9009')
    assert region.h2.text == 'The search is being prepared' and region.has_attr('data-p3d-wait')
    assert region.select_one('noscript a').text == 'Look again'
    monkeypatch.setattr(ps, 'read_only', lambda: True)
    region = _region(client)
    assert region.h2.text == 'The search cannot be used just now' and not region.has_attr('data-p3d-wait')


def test_read_only_loses_the_links_to_loading(client, pair, monkeypatch):
    from brickwork.web import part_views
    note = 'The search knows names and groups.'
    assert note + ' With the LDraw parts library it also knows other words for a part. Download it' in _notes(_region(client))
    monkeypatch.setattr(part_views, '_is_read_only', lambda: True)
    assert _notes(_region(client)) == [note]
    monkeypatch.setattr(ps, 'catalogue_path', lambda path: pair.parent / 'absent.db')
    assert not _region(client).select('a')


def test_hostile_and_broken_input(client):
    words = '<script>alert(1)</script>"&'
    for query in (dict(q=words), dict(q=words, node='c9009')):
        response = client.get(URL, query_string=query)
        assert response.status_code == 200 and '<script>alert' not in response.text
        soup = BeautifulSoup(response.text, 'html.parser')
        assert soup.select_one('#bw-p3d-q')['value'] == words
        assert _query(soup.select_one('#bw-p3d-region')['data-address'])['q'] == words
    assert _get(client, q='x' * 5000).select_one('#bw-p3d-q')['value'] == 'x' * ps.MAX_QUERY
    for value in ('-60', 'abc', '61', '9' * 40, '600000000'):
        assert client.get(URL, query_string={'q': 'boulder', 'from': value, 'show': value}).status_code == 200
        assert client.get(URL, query_string={'node': 'c9009', 'from': value, 'show': value}).status_code == 200
    for node in ('-1', 'text', 'c' * 5000, 'c999999999999999999', 'c99999999999999999999'):
        assert client.get(URL, query_string={'node': node}).status_code == 404


@pytest.mark.parametrize('start', [{'q': 'boulder'}, {'node': 'c9009'}], ids=['words', 'tree'])
def test_show_more_reaches_every_result_once(client, monkeypatch, start):
    from brickwork.web import part_views
    monkeypatch.setattr(part_views, 'PAGE', 2)
    monkeypatch.setattr(part_views, 'MOST', 4)
    href, windows = client.get(URL, query_string=start).request.url, {}
    for _ in range(20):
        soup = BeautifulSoup(client.get(href).text, 'html.parser')
        offset = int(_query(href).get('from', 0))
        windows[offset] = _numbers(soup)
        if offset:
            assert _text(soup.select_one('.bw-p3d-r')) == f'{offset + 1} to {offset + len(windows[offset])} of 9'
            assert any(a.text == 'Back to the first' for a in soup.select('.bw-p3d-h a'))
        more = soup.select_one('a[data-p3d-more]')
        if more is None:
            break
        href = more['href']
    found = [number for offset in sorted(windows) for number in windows[offset]]
    assert sorted(found) == sorted(number for number, _, _ in BOULDERS)


def test_owned_counts_copies_and_loose_stock(coll):
    boulder, kit = coll.item('parts', '99301'), coll.item('sets', '2070-1')
    coll.add_stock('part', boulder, colour=coll.colour('9101'), quantity=3)
    coll.add_stock('part', boulder, colour=coll.colour('9102'), quantity=2)
    gone = coll.add_stock('part', boulder, colour=coll.colour('9101'), quantity=7, condition='new')
    coll.sql('UPDATE stock SET archived_at=? WHERE id=?', ('2026-10-26T12:00:00.000Z', gone))
    coll.add_copy('2070-1')
    old = coll.add_copy('2070-1')
    coll.sql('UPDATE copy SET archived_at=? WHERE id=?', ('2026-10-26T12:00:00.000Z', old))
    assert part_inventory.owned_counts(coll.db, [boulder, kit, coll.item('parts', '99302')]) == {boulder: 5, kit: 1}


def test_you_have_and_one_count_query(client, coll, monkeypatch):
    coll.add_stock('part', coll.item('parts', '99301'), colour=coll.colour('9101'), quantity=3)
    real, calls = part_inventory.owned_counts, []
    monkeypatch.setattr(part_inventory, 'owned_counts', lambda db, ids: calls.append(list(ids)) or real(db, ids))
    soup = _get(client, q='boulder')
    assert [n.text for n in soup.select('.bw-p3d-own')] == ['You have 3']
    assert len(calls) == 1 and len(calls[0]) == 9


def test_pictures_stay_local(client, coll, monkeypatch):
    from brickwork.web import part_views
    soup = _get(client, q='boulder')
    assert len(soup.select('.bw-p3d-nopic')) == 9
    wanted = coll.item('parts', '99301')
    monkeypatch.setattr(part_views.add, 'decorate_rows', lambda db, rows: [dict(r, image=1 if r['item_id'] == wanted else None) for r in rows])
    soup = _get(client, q='boulder')
    assert soup.select_one(f'#p-{wanted} img') and len(soup.select('.bw-p3d-nopic')) == 8
    assert soup.select_one(f'#p-{wanted}')['href'] == f'/workbench/3d-parts/part/{wanted}?q=boulder'
    for image in soup.select('img'):
        assert not re.search(r'https?://', image.get('src', '') + image.get('srcset', ''))


def test_tiles_without_a_picture_can_be_drawn(client, coll, pair, monkeypatch):
    from brickwork.web import part_views
    assert not _get(client, q='boulder').select('[data-p3d-draw]')                  # no library
    _part(_library(pair), '99301')
    boulder, other = coll.item('parts', '99301'), coll.item('parts', '99302')
    response = client.get(URL, query_string={'q': 'boulder'})
    assert 'no-store' in response.headers['Cache-Control']
    soup = BeautifulSoup(response.text, 'html.parser')
    assert len(soup.select('.bw-p3d-c[data-p3d-draw]')) == 9 and not soup.select('.bw-p3d-c[data-shape]')
    assert soup.select_one(f'#p-{boulder}')['data-post'] == f'{URL}/part/{boulder}/shape'
    assert soup.select_one('#bw-p3d-form')['data-csrf'] and soup.select_one('script[type="importmap"]')
    assert soup.select_one('script[type="module"][src*="bw-parts3d-tiles.js"]')
    credit = soup.select_one('p.bw-p3d-note[data-p3d-shapes-credit]')
    assert credit.has_attr('hidden') and _text(credit) == 'Shapes: LDraw.org , CC BY 4.0'
    assert [a['rel'] for a in credit.select('a')] == [['noopener', 'noreferrer']] * 2
    assert credit.select_one('a')['href'] == 'https://www.ldraw.org/'

    assert part_shape.convert(coll.db, boulder)['state'] == 'ready'
    shape = _get(client, q='boulder').select_one(f'#p-{boulder}')['data-shape']
    assert shape.startswith(f'{URL}/part/{boulder}/shape.glb?v=99301-')

    with monkeypatch.context() as patch:
        patch.setattr(part_views.add, 'decorate_rows', lambda db, rows: [dict(r, image=1 if r['item_id'] == other else None) for r in rows])
        assert not _get(client, q='boulder').select_one(f'#p-{other}').has_attr('data-p3d-draw')
    monkeypatch.setattr(part_views, '_is_read_only', lambda: True)
    soup = _get(client, q='boulder')
    assert [t['id'] for t in soup.select('[data-p3d-draw]')] == [f'p-{boulder}']
    assert not soup.select('[data-post]') and not soup.select_one('#bw-p3d-form').has_attr('data-csrf')


def test_the_region_has_the_one_colour_of_the_search(client):
    region = _region(client, q='boulder zorv')
    assert region['data-rgb'] == '445566' and not region.has_attr('data-transparent')
    assert not _region(client, q='boulder zorv', every_colour='1').has_attr('data-rgb')
    assert not _region(client, q='boulder').has_attr('data-rgb')


def test_a_post_for_a_tile_never_makes_the_shape_of_a_base_part(client, coll, pair):
    _part(_library(pair), '99301')
    glyph = coll.item('parts', '99320')
    token = _get(client).select_one('#bw-p3d-form')['data-csrf']

    def post(body):
        return client.post(f'{URL}/part/{glyph}/shape', json=body, headers={'X-CSRF-Token': token}).get_json()

    answer = post({'own': True})
    assert (answer['state'], answer['url']) == ('none', None) and part_shape.state(coll.db, glyph)['state'] == 'not_made'
    assert post({})['state'] == 'ready'
    assert post({'own': True})['state'] == 'none'


def test_made_shapes_are_looked_up_with_as_many_queries_for_any_number_of_parts(coll, pair):
    _part(_library(pair), '99301')
    ids = [coll.item('parts', number) for number, _, _ in BOULDERS]
    assert part_shape.convert(coll.db, ids[0])['state'] == 'ready'

    def asked(items):
        statements = []
        coll.db.set_trace_callback(statements.append)
        try:
            found = part_shape.ready_folders(coll.db, items)
        finally:
            coll.db.set_trace_callback(None)
        return len(statements), list(found)

    one, many = asked(ids[:1]), asked(ids)
    assert one == many and many[1] == [ids[0]]


def test_the_tree(client):
    soup = _get(client, node='c9009')
    assert soup.select_one('nav[aria-label="Groups"] a[aria-current="page"] span').text == 'Rock'
    assert [_text(n) for n in soup.select('.bw-p3d-crumb a, .bw-p3d-crumb b')] == ['All groups', 'Nature and creatures', 'Rock']
    assert soup.select_one('.bw-p3d-crumb a')['href'] == URL
    assert 'All groups' not in _text(soup.select_one('.bw-p3d-nav'))
    assert [_text(a) for a in soup.select('.bw-p3d-crumb a')].count('All groups') == 1
    sizes = soup.select('nav[aria-label="Size"] a')
    assert [_text(a) for a in sizes] == ['All sizes 9', *[f'1 × {n} 1' for n in range(1, 7)], 'More sizes']
    assert _query(sizes[-1]['href']) == {'node': 'c9009', 'sizes': 'all'}
    assert _text(soup.select_one('h2')) == 'Rock · 9' and _text(soup.select_one('.bw-p3d-r')) == 'Most colours first'
    assert 'Finds in Rock only. Find in all parts' in _text(soup.select_one('.bw-p3d-sub'))
    assert soup.select_one('#bw-p3d-q')['placeholder'] == 'Find in Rock'

    chosen = _get(client, node='c9009-1x8')
    assert [_text(a) for a in chosen.select('nav[aria-label="Size"] a[aria-current="true"]')] == ['1 × 8 1']
    assert _text(chosen.select_one('h2')) == 'Rock, 1 × 8 · 1' and _numbers(chosen) == ['99308']
    every = _get(client, node='c9009', sizes='all')
    assert 'Other sizes 1' in [_text(a) for a in every.select('nav[aria-label="Size"] a')]
    assert _numbers(_get(client, node='c9009-none')) == ['99310']
    folded = _get(client, node='c9009-1x1', prints='1')
    assert _text(folded.select_one('.bw-p3d-c .bw-p3d-m')) == '2 colours · 1 print'


def test_group_node_and_search_inside_a_node(client):
    soup = _get(client, node='g-nature-and-creatures')
    assert 'Rock 9' in [_text(a) for a in soup.select('nav[aria-label="Categories"] a')]
    assert not soup.select('nav[aria-label="Size"]')
    inside = _get(client, q='quorl', node='c9009')
    assert inside.select_one('nav[aria-label="Groups"]') and not inside.select('nav[aria-label="Size"]')
    link = inside.select_one('.bw-p3d-sub a')
    assert link.text == 'Find in all parts' and _query(link['href']) == {'q': 'quorl'}


def test_the_demo_leaves_the_page_out():
    from brickwork.demo import export
    for name in ('SEEDS', 'FOLLOW'):
        value = getattr(export, name)
        for entry in value if isinstance(value, (list, tuple, set, frozenset, dict)) else [value]:
            assert '3d-parts' not in str(entry)
            if isinstance(entry, (str, re.Pattern)):
                assert not re.fullmatch(entry, URL)


def test_a_get_writes_nothing(client, pair):
    def files():
        return {p.relative_to(pair.parent): p.read_bytes() for p in pair.parent.rglob('*')
                if p.is_file() and not p.name.endswith('-shm') and p.stat().st_size}

    client.get('/collection/sets')
    before = files()
    for query in ({}, {'q': 'boulder'}, {'node': 'c9009'}, {'q': 'boulder', 'fragment': '1'}):
        assert client.get(URL, query_string=query).status_code == 200
    assert files() == before
