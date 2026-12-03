"""#1074: the item page as it is today, pinned before bw_collection_item is split: a set, a part with two colours, and a figure with
`?place=`, `?copy=`, `?stock=` and `?figure=` (which place's comparison the page shows). Invented data, no network."""
from bs4 import BeautifulSoup
import pytest

from tests.app4 import STAMP, app4, client, coll, pair, read, world  # noqa: F401  (fixtures)
from tests.test_bw_figures_55 import figure  # noqa: F401  (the fixture)


def page(client, url, status=200):
    response = client.get(url, follow_redirects=False)
    assert response.status_code == status, (url, response.status_code)
    return response, BeautifulSoup(response.data, 'html.parser')


def two_places(coll, figure):
    """The stock place of `figure` plus two copy places; returns (copy1, fid1, copy2, fid2)."""
    out = []
    for n in (1, 2):
        copy = f'syn1074-copy-{n}'
        set_id = coll.project(coll.item('sets', '1000-1'))
        coll.sql("INSERT INTO copy(id,item_id,inventory_source,inventory_digest,created_at,updated_at) VALUES(?,?,'migrated','d',?,?)", (copy, set_id, STAMP, STAMP))
        coll.sql("INSERT INTO copy_figure(copy_id,item_id,inventory_source,quantity,updated_at) VALUES(?,?,'none',1,?)", (copy, figure[0], STAMP))
        fid = coll.db.execute('SELECT id FROM copy_figure WHERE copy_id=?', (copy,)).fetchone()[0]
        for k, part in enumerate(figure[1]):
            coll.sql('INSERT INTO copy_part(copy_id,copy_figure_id,item_id,color_id,quantity,missing) VALUES(?,?,?,?,1,?)', (copy, fid, part, figure[2], int(k == 3)))
        out += [copy, fid]
    return tuple(out)


def shown(soup):
    card = soup.select_one('[data-module=figure-comparison]')
    picker = card.select_one('.bf-copy-picker a[aria-current]')
    return picker['href'].rsplit('place=', 1)[-1]


def test_a_set_page(client, world):
    response, soup = page(client, f'/collection/item/{world.keep}')
    assert 'Syn Castle Keep' in soup.get_text()
    assert soup.select_one('[data-module=figure-comparison]') is None


def test_a_part_with_two_colours_asks_for_a_colour(client, coll, world):
    coll.add_stock('part', world.plate, colour=coll.colour('4'), quantity=1, condition='new')
    response, soup = page(client, f'/collection/item/{world.plate}')
    choices = sorted(a['href'] for a in soup.select('a[href*="colour="]') if f'/item/{world.plate}' in a['href'])
    assert choices == [f'/collection/item/{world.plate}?colour={c}' for c in sorted((coll.colour('4'), world.white), key=str)]
    assert page(client, f'/collection/item/{world.plate}?colour={world.white}')[0].status_code == 200
    assert page(client, f'/collection/item/{world.plate}?colour=none')[0].status_code == 200
    page(client, f'/collection/item/{world.plate}?colour=abc', 404)


def test_a_part_with_one_colour_redirects_to_it(client, world):
    response, _ = page(client, f'/collection/item/{world.brick}', 302)
    assert response.headers['Location'].endswith(f'/collection/item/{world.brick}?colour={world.red}')


def test_the_figure_page_picks_by_place_copy_stock_else_the_first(client, coll, figure):
    copy1, fid1, copy2, fid2 = two_places(coll, figure)
    item, stock = figure[0], figure[3]
    base = f'/collection/item/{item}'
    results = {
        'none': shown(page(client, base)[1]),
        'place1': shown(page(client, f'{base}?place=figure:{fid1}')[1]),
        'place2': shown(page(client, f'{base}?place=figure:{fid2}')[1]),
        'figure2': shown(page(client, f'{base}?figure={fid2}')[1]),
        'copy2': shown(page(client, f'{base}?copy={copy2}')[1]),
        'stock': shown(page(client, f'{base}?stock={stock}')[1]),
        'copy2_with_place1': shown(page(client, f'{base}?copy={copy2}&place=figure:{fid1}')[1]),
        'unknown_place': shown(page(client, f'{base}?place=nowhere&stock={stock}')[1]),
        'unknown_place_copy': shown(page(client, f'{base}?place=nowhere&copy={copy2}')[1]),
        'unknown_copy': shown(page(client, f'{base}?copy=nope')[1]),
    }
    stock_place, place1, place2 = f'stock:{stock}', f'figure:{fid1}', f'figure:{fid2}'
    assert results == {'none': stock_place, 'place1': place1, 'place2': place2, 'figure2': place2, 'copy2': place2, 'stock': stock_place,
                       'copy2_with_place1': place1, 'unknown_place': stock_place, 'unknown_place_copy': stock_place, 'unknown_copy': stock_place}
