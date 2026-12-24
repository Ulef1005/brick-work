"""#1493 (slice 1 of #1406): the group header status of a set copy's "Consists of" never says Complete over a gap. Invented data, no network."""
import re
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from tests.app4 import STAMP, app4, client, coll, pair, read  # noqa: F401  (fixtures)


def item_page(client, item, **query):
    url = f'/collection/item/{item}' + ('?' + '&'.join(f'{k}={v}' for k, v in query.items()) if query else '')
    response = client.get(url)
    assert response.status_code == 200, response.get_data(as_text=True)[:600]
    return BeautifulSoup(response.data, 'html.parser')


def clear_lines(coll, copy_id):
    coll.db.execute('DELETE FROM copy_part WHERE copy_id=?', (copy_id,))
    coll.db.execute('DELETE FROM copy_figure WHERE copy_id=?', (copy_id,))
    coll.db.commit()


def add_line(coll, copy_id, item, colour, quantity, *, missing=0, damaged=0, checked=1, figure=None):
    coll.db.execute('INSERT INTO copy_part(copy_id,copy_figure_id,item_id,color_id,is_spare,quantity,missing,damaged,checked) VALUES(?,?,?,?,?,?,?,?,?)',
                    (copy_id, figure, item, colour, 0, quantity, missing, damaged, checked))
    coll.db.commit()


def add_figure(coll, copy_id, item):
    coll.db.execute("INSERT INTO copy_figure(copy_id,item_id,inventory_source,inventory_digest,quantity,missing,updated_at) VALUES(?,?,'none','none',1,0,?)",
                    (copy_id, item, STAMP))
    coll.db.commit()
    return coll.db.execute('SELECT id FROM copy_figure WHERE copy_id=? AND item_id=?', (copy_id, item)).fetchone()[0]


def parts(coll, count):
    from brickwork.store4 import fetched
    made = [fetched.create_local_item(coll.db, kind='part', born_provider='bricklink', born_namespace='P', born_key=f'g1493-{n}',
                                      name=f'Group part {n}', kind_source='bricklink') for n in range(count)]
    coll.db.commit()
    return made


def group_status(soup):
    groups = soup.select('.bc-part-group')
    assert len(groups) == 1
    return groups[0].select_one('.bc-group-view .bc-status')


def test_group_with_missing_and_damaged_lines_shows_the_gap(coll, client):
    keep = coll.item('sets', '1000-1')
    cid = coll.add_copy('1000-1')
    clear_lines(coll, cid)
    red = coll.colour('4')
    first, second = parts(coll, 2)
    add_line(coll, cid, first, red, 2, missing=1)
    add_line(coll, cid, second, red, 2, damaged=1)
    status = group_status(item_page(client, keep, copy=cid))
    assert status.get_text(strip=True) == '1 missing · 1 damaged'
    assert 'incomplete' in status['class']


def test_group_with_a_figure_gap_is_not_complete(coll, client):
    """Figures are in no named group (collection._part_groups gives them none): the gap shows on the figure card, and the
    figure never makes a part group's header Complete or incomplete."""
    keep = coll.item('sets', '1000-1')
    cid = coll.add_copy('1000-1')
    clear_lines(coll, cid)
    red = coll.colour('4')
    (line,) = parts(coll, 1)
    add_line(coll, cid, line, red, 1)
    add_line(coll, cid, coll.item('parts', '3001'), red, 1, missing=1, figure=add_figure(coll, cid, coll.local('minifigure', 'Group figure', born_key='g1493-fig')))
    soup = item_page(client, keep, copy=cid)
    figure = soup.select_one('article.bc-figure-row .bc-figure-status')
    assert figure.get_text(strip=True) == '1 part missing'
    assert not soup.select('.bc-part-group article.bc-figure-row')


def test_complete_group_still_says_complete(coll, client):
    keep = coll.item('sets', '1000-1')
    cid = coll.add_copy('1000-1')
    clear_lines(coll, cid)
    first, second = parts(coll, 2)
    add_line(coll, cid, first, coll.colour('4'), 2)
    add_line(coll, cid, second, coll.colour('4'), 1)
    status = group_status(item_page(client, keep, copy=cid))
    assert status.get_text(strip=True) == 'Complete'
    assert 'complete' in status['class']


@pytest.mark.parametrize(('gap', 'label'), [({'missing': 1}, '1 missing'), ({'damaged': 1}, '1 damaged')])
def test_group_with_only_one_kind_of_gap_names_that_kind(coll, client, gap, label):
    keep = coll.item('sets', '1000-1')
    cid = coll.add_copy('1000-1')
    clear_lines(coll, cid)
    (line,) = parts(coll, 1)
    add_line(coll, cid, line, coll.colour('4'), 2, **gap)
    status = group_status(item_page(client, keep, copy=cid))
    assert status.get_text(strip=True) == label
    assert 'incomplete' in status['class']


def test_a_group_names_its_height_until_it_is_drawn(coll, client):
    """#1778: the browser skips the rows of a group far off screen; the height comes from the rows the script shows, at most 25."""
    cid = coll.add_copy('1000-1')
    clear_lines(coll, cid)
    for item in parts(coll, 30):
        add_line(coll, cid, item, coll.colour('4'), 1)
    bodies = item_page(client, coll.item('sets', '1000-1'), copy=cid).select('.bc-part-group > .bc-part-group-body')
    assert [b['style'] for b in bodies] == ['--bc-rows:25'] and len(bodies[0].select('article')) >= 30
    css = (Path(__file__).resolve().parent.parent / 'static/web/toni/bw-collection.css').read_text()
    assert re.search(r'@media \(scripting:enabled\) \{[^}]*\.bc-part-group-body \{ content-visibility:auto;[^}]*var\(--bc-rows,1\)\*65px', css), 'only where the script can draw the groups again'
    assert '@media print { .bc-part-group-body { content-visibility:visible; } }' in css
