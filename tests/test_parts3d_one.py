"""The page of one part in 3D: the server side. Invented parts only, no network."""
from contextlib import contextmanager
import gzip
import sqlite3
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
import pytest

from brickwork.core import part_inventory, part_shape
from brickwork.web import part_views
from tests.app4 import app4, client, coll, csrf  # noqa: F401  (the fixtures)
from tests.test_part_shape import _library, _part
from tests.test_parts3d_page import pair  # noqa: F401  (the fixture)

URL = '/workbench/3d-parts/part/'


@pytest.fixture
def lib(pair):
    library = _library(pair)
    _part(library, '99301')
    return library


@pytest.fixture
def boulder(coll):
    return coll.item('parts', '99301')


def _get(client, item, **query):
    response = client.get(f'{URL}{item}', query_string=query)
    assert response.status_code == 200
    return BeautifulSoup(response.text, 'html.parser')


def _text(node):
    return ' '.join(node.get_text(' ').split())


def _said(soup):
    return [n['data-p3d-say'] for n in soup.select('[data-p3d-say]:not([hidden])')]


def _say(soup, key):
    return _text(soup.select_one(f'[data-p3d-say="{key}"] p'))


def _colour(name, number):
    return dict(color_id=number, name=name, rgb='112233', owned=0, rows=[], in_catalogue=True, is_trans=False)


def test_colours_sentences_and_the_default(client, coll, boulder):
    soup = _get(client, boulder)
    links = soup.select('[role="radiogroup"] a[role="radio"]')
    assert [a['data-name'] for a in links] == ['Vexil', 'Zorv'] and [a['aria-checked'] for a in links] == ['true', 'false']
    assert _text(soup.select_one('[data-p3d-sentence]')) == 'Vexil. You have none.'
    assert _text(soup.select_one('#bw-p3d-colours')) == 'Colours · 2' and not soup.select('.bw-p3d-r')
    assert soup.select_one('.bw-p3d-right .bw-p3d-m').text == '99301 · Rock'
    assert len(soup.select('script[type="importmap"]')) == 1 and soup.select_one('script[type="module"][src*="bw-part3d.js"]')
    assert links[1]['data-rgb'] == '445566' and links[1]['data-transparent'] == '0' and links[1]['href'].startswith(f'{URL}{boulder}?colour=')
    storage = coll.storage('S-0003')
    coll.add_stock('part', boulder, colour=coll.colour('9102'), quantity=2, storage=storage)
    soup = _get(client, boulder)
    assert _text(soup.select_one('[data-p3d-sentence]')) == 'Zorv. You have 2, loose in S-0003.'
    assert _text(soup.select_one('.bw-p3d-r')) == '2× = you have 2' and soup.select_one('.bw-p3d-co.on b').text == '2×'
    assert soup.select_one('[data-p3d-part]')['href'] == f'/collection/item/{boulder}?colour={coll.colour("9102")}'
    assert _text(_get(client, boulder, colour=coll.colour('9101')).select_one('[data-p3d-sentence]')) == 'Vexil. You have none.'
    assert _text(_get(client, boulder, colour=987654).select_one('[data-p3d-sentence]')).startswith('Zorv.')


def test_places_and_a_colour_the_catalogue_does_not_know(client, coll):
    item = coll.item('parts', '99302')
    coll.add_stock('part', item, colour=coll.colour('9102'), quantity=1)
    assert _text(_get(client, item).select_one('[data-p3d-sentence]')) == 'Zorv. You have 1. The catalogue does not know this part in this colour.'
    for name in ('A', 'B', 'C'):
        coll.add_stock('part', item, colour=coll.colour('9101'), quantity=2, storage=coll.storage(name))
    assert _text(_get(client, item).select_one('[data-p3d-sentence]')) == 'Vexil. You have 6, loose in 3 places.'


def test_light_bluish_gray_before_the_first(client, boulder, monkeypatch):
    colours = [_colour('Azure', 9001), _colour('Light Bluish Gray', 9002)]
    monkeypatch.setattr(part_inventory, 'offered_colours', lambda db, item: colours)
    assert _get(client, boulder).select_one('.bw-p3d-co.on')['data-name'] == 'Light Bluish Gray'


def test_the_way_back(client, boulder):
    for query, words, href in (({'q': 'boulder'}, 'Back to the results', f'/workbench/3d-parts?q=boulder#p-{boulder}'),
                               ({'node': 'c9009'}, 'Back to Rock', '/workbench/3d-parts?node=c9009'),
                               ({'node': 'nothing'}, 'Back to the groups', '/workbench/3d-parts'),
                               ({}, 'Back to 3D parts', '/workbench/3d-parts')):
        link = _get(client, boulder, **query).select_one('.bw-p3d-back')
        assert (_text(link), link['href']) == (words, href)


def test_tiles_carry_the_one_colour_of_the_search(client, coll, boulder):
    def href(**query):
        soup = BeautifulSoup(client.get('/workbench/3d-parts', query_string=query).text, 'html.parser')
        return soup.select_one(f'#p-{boulder}')['href']

    assert href(q='boulder zorv') == f'{URL}{boulder}?q=boulder+zorv&colour={coll.colour("9102")}'
    assert href(q='boulder zorv', every_colour='1') == f'{URL}{boulder}?q=boulder+zorv&every_colour=1'
    assert href(node='c9009') == f'{URL}{boulder}?node=c9009'


def test_states_without_a_library_and_read_only(client, boulder, monkeypatch):
    soup = _get(client, boulder)
    assert _said(soup) == ['no_library']
    assert _say(soup, 'no_library').startswith('The 3D shapes are not on your server yet. They come from the LDraw parts library')
    assert soup.select_one('[data-p3d-say="no_library"] a').text == 'Download LDraw parts library' and soup.select_one('[data-p3d-one]')['data-post']
    monkeypatch.setenv('BW_READ_ONLY', '1')
    monkeypatch.setattr(part_views, '_is_read_only', lambda: True)
    soup = _get(client, boulder)
    assert _said(soup) == ['unavailable'] and not soup.select_one('[data-p3d-one]').has_attr('data-post')
    assert _say(soup, 'unavailable') == 'The 3D shape is not ready on this server.'            # no stored picture here
    assert not soup.select('[data-p3d-say] a, [data-p3d-retry]')


def test_the_picture_sentence_needs_a_picture(client, boulder, monkeypatch):
    assert _say(_get(client, boulder), 'none') == 'LDraw.org has no 3D shape for this part.'
    monkeypatch.setattr(part_views.add, 'decorate_rows', lambda db, rows: [dict(r, image=1) for r in rows])
    soup = _get(client, boulder)
    assert _say(soup, 'none') == 'LDraw.org has no 3D shape for this part. You see the catalogue’s picture.'
    assert _say(soup, 'no_webgl') == 'This browser cannot show 3D. You see the catalogue’s picture.'
    assert soup.select_one('[data-p3d-flat]').get('src') and soup.select_one('.bw-p3d-co')['data-picture']


def test_picture_kind_sentences_and_alt(client, boulder, monkeypatch):
    colours = [{**_colour('Red', 9001), 'rgb': 'C91A09'}, {**_colour('Blue', 9002), 'rgb': '0020A0'}]
    monkeypatch.setattr(part_inventory, 'offered_colours', lambda db, item: colours)

    monkeypatch.setattr(part_views.add, 'decorate_rows', lambda db, rows: [
        dict(r, image=9001 if r['color_id'] == 9001 else 1) for r in rows])
    red = _get(client, boulder, colour=9001)
    assert _say(red, 'no_webgl') == 'This browser cannot show 3D. You see the catalogue’s picture in the chosen colour.'
    assert _say(red, 'none') == 'LDraw.org has no 3D shape for this part. You see the catalogue’s picture.'
    assert red.select_one('[data-p3d-flat]')['alt'] == 'Part 99301 in Red'
    assert [(a['data-colour'], a['data-kind']) for a in red.select('.bw-p3d-co')] == [('9001', 'own'), ('9002', 'plain')]
    span = red.select_one('[data-p3d-say="no_webgl"] [data-p3d-seen]')
    assert span['data-own'] == 'You see the catalogue’s picture in the chosen colour.' and span['data-plain'] == 'You see the catalogue’s picture.'

    blue = _get(client, boulder, colour=9002)
    assert _say(blue, 'no_webgl') == 'This browser cannot show 3D. You see the catalogue’s picture.'
    assert blue.select_one('[data-p3d-flat]')['alt'] == 'Part 99301'
    assert blue.select_one('[data-p3d-say="no_webgl"] p').get_text() == 'This browser cannot show 3D. You see the catalogue’s picture.'

    monkeypatch.setattr(part_views.add, 'decorate_rows', lambda db, rows: [
        dict(r, image=9001 if r['color_id'] == 9001 else None) for r in rows])
    none = _get(client, boulder, colour=9002)
    assert _say(none, 'no_webgl') == 'This browser cannot show 3D.'
    assert _say(none, 'none') == 'LDraw.org has no 3D shape for this part.'
    assert none.select_one('[data-p3d-say="no_webgl"] p').get_text() == 'This browser cannot show 3D.'
    assert none.select_one('[data-p3d-flat]')['alt'] == 'Part 99301'
    assert [(a['data-colour'], a['data-kind']) for a in none.select('.bw-p3d-co')] == [('9001', 'own'), ('9002', '')]

    monkeypatch.setattr(part_inventory, 'offered_colours', lambda db, item: [])
    monkeypatch.setattr(part_views.add, 'decorate_rows', lambda db, rows: [dict(r, image=1) for r in rows])
    plain_only = _get(client, boulder)
    assert _say(plain_only, 'no_webgl') == 'This browser cannot show 3D. You see the catalogue’s picture.'
    assert plain_only.select_one('[data-p3d-flat]')['alt'] == 'Part 99301'


def test_gets_convert_nothing_and_a_made_shape_is_shown(client, coll, boulder, lib, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(part_shape, 'convert', lambda *a, **k: pytest.fail('a GET converted'))
        soup = _get(client, boulder)
        assert soup.select_one('[data-p3d-one]')['data-state'] == 'not_made' and _said(soup) == []
        assert soup.select_one('[data-p3d-tools]').has_attr('hidden') and soup.select_one('noscript')
        assert client.get(f'{URL}{boulder}/shape.glb').status_code == 404
    assert part_shape.convert(coll.db, boulder)['state'] == 'ready'
    monkeypatch.setattr(part_shape, 'convert', lambda *a, **k: pytest.fail('a GET converted'))
    soup = _get(client, boulder)
    url = soup.select_one('[data-p3d-one]')['data-url']
    assert _text(soup.select_one('[data-p3d-credit]')) == 'Shape: Jane Doe · CC BY 4.0 · LDraw.org · converted'
    assert part_views._shape_credit({'author': 'Owen Burgoyne [C3POwen]', 'licence': 'CC0'})['author'] == 'Owen Burgoyne'
    assert part_views._shape_credit({'author': '[C3POwen]', 'licence': 'CC0'})['author'] == '[C3POwen]'
    assert [a['href'] for a in soup.select('[data-p3d-credit] a')] == ['https://creativecommons.org/licenses/by/4.0/', 'https://www.ldraw.org/']

    plain = client.get(url)
    assert plain.status_code == 200 and plain.mimetype == 'model/gltf-binary' and plain.data[:4] == b'glTF'
    assert plain.headers['Cache-Control'] == 'private, max-age=31536000, immutable' and plain.headers['ETag']
    assert 'Accept-Encoding' in plain.headers['Vary'] and 'Content-Encoding' not in plain.headers
    packed = client.get(url, headers={'Accept-Encoding': 'gzip'})
    assert packed.headers['Content-Encoding'] == 'gzip' and gzip.decompress(packed.data) == plain.data
    for other in (f'{URL}{boulder}/shape.glb', f'{URL}{boulder}/shape.glb?v=../../brickwork.db'):
        response = client.get(other)
        assert response.data == plain.data and response.headers['Cache-Control'] == 'private, no-cache'


def test_post(app4, client, coll, boulder, lib, monkeypatch):
    address = f'{URL}{boulder}/shape'
    assert app4.test_client().post(address, json={}).status_code == 302
    token = csrf(client)
    assert client.post(address, json={'csrf_token': token}, headers={'Origin': 'https://evil.example'}).status_code == 403
    assert client.post(address, json={'csrf_token': token}, headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 403
    assert client.post(address, json={}).status_code == 400
    assert client.post(address, json={'csrf_token': 'wrong'}).status_code == 400
    response = client.post(address, json={'csrf_token': token})
    answer = response.get_json()
    assert response.status_code == 200 and set(answer) == {'state', 'shape', 'number', 'credit', 'url', 'message'}
    assert (answer['state'], answer['shape'], answer['number'], answer['message']) == ('ready', 'own', '99301', '')
    assert answer['url'].startswith(f'{URL}{boulder}/shape.glb?v=99301-') and 'part-shapes' not in response.text
    with monkeypatch.context() as patch:
        patch.setenv('BW_READ_ONLY', '1')
        patch.setattr(part_views, '_is_read_only', lambda: True)
        patch.setattr(part_shape, 'convert', lambda *a, **k: pytest.fail('read-only converted'))
        assert client.post(address, json={'csrf_token': token}).status_code == 403
        assert client.post(address, json={}).status_code == 403


def test_a_failed_shape(client, coll, boulder, lib):
    _part(lib, '99301', '2 24 0 0 0 20 0 0\n')                  # no surface
    response = client.post(f'{URL}{boulder}/shape', json={'csrf_token': csrf(client), 'retry': True})
    assert response.status_code == 200
    answer = response.get_json()
    assert (answer['state'], answer['url'], answer['message']) == ('failed', None, 'The 3D shape could not be made.')
    soup = _get(client, boulder)
    assert _said(soup) == ['failed'] and soup.select_one('[data-p3d-say="failed"] button').text == 'Try again'


def test_a_part_without_colour_and_markup_in_names(client, coll):
    item = coll.local('part', '<script>alert(1)</script>', born_key='x<1')
    response = client.get(f'{URL}{item}')
    assert response.status_code == 200 and '<script>alert' not in response.text
    soup = BeautifulSoup(response.text, 'html.parser')
    assert 'no_colour' in _said(soup) and not soup.select('[role="radiogroup"]')
    assert _say(soup, 'no_colour') == 'The catalogue knows no colour for this part. It is shown in grey.'
    brick = coll.item('parts', '99301')
    coll.add_stock('part', brick, colour=coll.colour('9101'), storage=coll.storage('"><script>alert(2)</script>'))
    response = client.get(f'{URL}{brick}')
    assert response.status_code == 200 and '<script>alert' not in response.text


def test_merged_login_and_404(app4, client, coll, boulder):
    assert app4.test_client().get(f'{URL}{boulder}').status_code == 302
    for item in (999999999, coll.item('sets', '990-1'), 2**63):
        assert client.get(f'{URL}{item}').status_code == 404
    old = coll.item('parts', '99302')
    for item in (old, boulder):
        if coll.db.execute('SELECT 1 FROM main.item WHERE id=?', (item,)).fetchone() is None:
            coll.project(item)
    triggers = [row for row in coll.db.execute("SELECT name, sql FROM main.sqlite_master WHERE type='trigger' AND tbl_name='item_redirect'")
                if 'a redirect needs the merge it records' in (row[1] or '')]
    for name, _ in triggers:
        coll.sql(f'DROP TRIGGER main."{name}"')
    try:
        coll.sql('INSERT INTO item_redirect(old_id,new_id) VALUES(?,?)', (old, boulder))
    finally:
        for _, sql in triggers:
            coll.sql(sql)
    response = client.get(f'{URL}{old}?q=boulder&colour=7&_external=1')
    parts = urlsplit(response.location)
    assert response.status_code == 301 and parts.path == f'{URL}{boulder}'
    assert parse_qs(parts.query) == {'q': ['boulder'], 'colour': ['7']}


def test_one_read_of_pictures_for_all_colours(client, boulder, monkeypatch):
    real_open, real_decorate = part_views.open_collection, part_views.add.decorate_rows
    queries, reads = [], []

    @contextmanager
    def traced(*args, **kwargs):
        with real_open(*args, **kwargs) as db:
            db.set_trace_callback(queries.append)
            yield db

    monkeypatch.setattr(part_views, 'open_collection', traced)
    monkeypatch.setattr(part_views.add, 'decorate_rows', lambda db, rows: reads.append(len(rows)) or real_decorate(db, rows))
    counts = []
    for number in (3, 30):
        monkeypatch.setattr(part_inventory, 'offered_colours', lambda db, item, n=number: [_colour(f'C{i}', 9000 + i) for i in range(n)])
        queries.clear()
        reads.clear()
        _get(client, boulder)
        assert reads == [number + 1]
        counts.append(len(queries))
    assert counts[0] == counts[1]


def _part_page(client, item, **query):
    response = client.get(f'/collection/item/{item}', query_string=query)
    assert response.status_code == 200
    return BeautifulSoup(response.text, 'html.parser')


def test_part_page_see_in_3d_link(client, coll, boulder, lib, monkeypatch):
    c1, c2 = coll.colour('9101'), coll.colour('9102')
    with monkeypatch.context() as patch:
        patch.setattr(part_shape, 'convert', lambda *a, **k: pytest.fail('a GET converted'))
        soup = _part_page(client, boulder)
        link = soup.select_one('.bc-hero-text a.btn.sec.sm.bw-see-in-3d')
        assert link is not None and _text(link) == 'See in 3D' and link['href'] == f'{URL}{boulder}' and link.find('svg') is not None
        soup = _part_page(client, boulder, colour=c1)
        assert soup.select_one('.bc-hero-text a.bw-see-in-3d')['href'] == f'{URL}{boulder}?colour={c1}'
        coll.add_stock('part', boulder, colour=c1, quantity=1)
        coll.add_stock('part', boulder, colour=c2, quantity=1)
        soup = _part_page(client, boulder)
        assert soup.select_one('.bc-colour-chooser') is not None
        assert soup.select_one('.bc-hero-text a.bw-see-in-3d')['href'] == f'{URL}{boulder}'
    assert part_shape.convert(coll.db, boulder)['state'] == 'ready'
    monkeypatch.setattr(part_shape, 'convert', lambda *a, **k: pytest.fail('a GET converted'))
    assert _part_page(client, boulder, colour=c2).select_one('.bc-hero-text a.bw-see-in-3d')['href'] == f'{URL}{boulder}?colour={c2}'
    assert _part_page(client, boulder).select_one('.bc-hero-text a.bw-see-in-3d')['href'] == f'{URL}{boulder}'


def test_part_page_no_see_in_3d_link(client, coll, boulder):
    assert _part_page(client, coll.item('sets', '990-1')).select_one('.bw-see-in-3d') is None
    assert _part_page(client, boulder).select_one('.bw-see-in-3d') is None
    assert _part_page(client, coll.item('parts', '99302')).select_one('.bw-see-in-3d') is None


def test_part_page_no_see_in_3d_with_library(client, coll, boulder, lib, monkeypatch):
    assert _part_page(client, coll.item('parts', '99302')).select_one('.bw-see-in-3d') is None
    with monkeypatch.context() as patch:
        patch.setenv('BW_READ_ONLY', '1')
        assert _part_page(client, boulder).select_one('.bw-see-in-3d') is None
    _part(lib, '99301', '2 24 0 0 0 20 0 0\n')
    assert part_shape.convert(coll.db, boulder)['state'] == 'failed'
    assert _part_page(client, boulder).select_one('.bw-see-in-3d') is None


@pytest.mark.parametrize('exc', [sqlite3.OperationalError('boom'), OSError('disk')])
def test_part_page_shape_lookup_error(client, boulder, monkeypatch, exc):
    def broken(*args, **kwargs):
        raise exc

    monkeypatch.setattr(part_shape, 'state', broken)
    soup = _part_page(client, boulder)
    assert soup.select_one('.bw-see-in-3d') is None
