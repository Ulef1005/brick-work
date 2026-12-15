"""#1482 C3: the "Show in the set" entry points of the Matchmaker gap rows and of the used-in rows of a part or figure page.

A link opens the 3D view of the set at `part=<item>:<colour>` (or `part=<item>` for a figure) with the copy; it is there only for a set
that has a ready model, and each page asks `models3d.ready_items` once."""
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
import pytest

from brickwork.core import models3d, workbench
from tests.app4 import world, coll, pair, read, app4, client  # noqa: F401  (fixtures)
from tests.model3d_helpers import add_model

MATCHER = '/workbench/matcher'


def page(client, route):
    response = client.get(route)
    assert response.status_code == 200, (route, response.status_code)
    return BeautifulSoup(response.data, 'html.parser')


def set_of(coll, copy_id):
    return coll.sql('SELECT item_id FROM copy WHERE id=?', (copy_id,)).fetchone()[0]


def show_links(scope):
    """The `(path, query)` of every link of `scope` that opens a 3D view."""
    found = []
    for a in scope.select('a[href*="/3d?"]'):
        parts = urlsplit(a['href'])
        found.append((parts.path, parse_qs(parts.query)))
    return found


def part_text(item_id, color_id):
    return str(item_id) if color_id is None else f'{item_id}:{color_id}'


@pytest.fixture
def gap_world(coll, world):
    """Two copies with a gap each (a brick on copy A, the figure on copy B) and loose stock that fills both."""
    w = world
    coll.sql('UPDATE copy_part SET missing=1 WHERE copy_id=? AND item_id=? AND color_id=?', (w.copy_a, w.brick, w.red))
    coll.add_stock('part', w.brick, colour=w.red, quantity=5)
    coll.mark_figure(w.copy_b, 'fig-000004', missing=1)
    coll.db.commit()
    return w


def expected_links(read, set_id):
    """What the Matchmaker rows of the set say: `{(copy id, part text)}` of the part and figure gaps that loose stock can fill."""
    with read() as db:
        rows = workbench.matches(db)
    assert rows
    return {(str(r['copy_id']), part_text(r['item_id'], r['color_id']))
            for r in rows if r['target'] in ('part', 'figure') and r['copy']['item_id'] == set_id}


def test_matcher_row_of_a_set_with_a_model_links_to_the_part(coll, gap_world, read, client, tmp_path):
    w = gap_world
    set_id = set_of(coll, w.copy_a)
    add_model(coll.db, set_id, tmp_path=tmp_path)
    coll.db.commit()
    links = show_links(page(client, MATCHER))
    assert links
    assert all(path == f'/collection/item/{set_id}/3d' for path, _ in links)
    assert all(set(query) == {'copy', 'part'} and len(query['copy']) == len(query['part']) == 1 for _, query in links)
    assert {(query['copy'][0], query['part'][0]) for _, query in links} == expected_links(read, set_id)


def test_matcher_row_of_a_set_without_a_ready_model_has_no_link(coll, gap_world, client, tmp_path):
    assert not show_links(page(client, MATCHER))
    add_model(coll.db, set_of(coll, gap_world.copy_a), state='pending', tmp_path=tmp_path)
    coll.db.commit()
    assert not show_links(page(client, MATCHER))


@pytest.mark.parametrize('with_model', [True, False], ids=['model', 'no-model'])
def test_figure_page_used_in_rows_link_only_for_sets_with_a_model(coll, world, client, tmp_path, with_model):
    w = world
    set_id = set_of(coll, w.copy_a)
    if with_model:
        add_model(coll.db, set_id, tmp_path=tmp_path)
        coll.db.commit()
    links = show_links(page(client, f'/collection/item/{w.figure}').select_one('.bc-used-sets'))
    if not with_model:
        assert links == []
        return
    expected = sorted(str(c) for c in (w.copy_a, w.copy_b) if set_of(coll, c) == set_id)
    assert sorted(query['copy'][0] for _, query in links) == expected
    for path, query in links:
        assert path == f'/collection/item/{set_id}/3d'
        assert query['part'] == [str(w.figure)]


def test_part_page_used_in_rows_link_with_the_part_and_colour(coll, world, client, tmp_path):
    w = world
    url = f'/collection/item/{w.brick}?colour={w.red}'
    assert show_links(page(client, url).select_one('.bc-used-sets')) == []
    set_id = set_of(coll, w.copy_a)
    add_model(coll.db, set_id, tmp_path=tmp_path)
    coll.db.commit()
    links = show_links(page(client, url).select_one('.bc-used-sets'))
    assert links
    for path, query in links:
        assert path == f'/collection/item/{set_id}/3d'
        assert query['part'] == [f'{w.brick}:{w.red}']
    assert str(w.copy_a) in {query['copy'][0] for _, query in links}


def counted(monkeypatch):
    calls = []
    original = models3d.ready_items

    def wrapper(db, item_ids):
        calls.append(sorted(item_ids))
        return original(db, item_ids)
    monkeypatch.setattr(models3d, 'ready_items', wrapper)
    return calls


def test_the_matcher_asks_for_ready_models_once_for_all_its_sets(coll, gap_world, client, monkeypatch):
    calls = counted(monkeypatch)
    page(client, MATCHER)
    assert len(calls) == 1
    assert calls[0] == sorted(set(calls[0]))


def test_the_part_and_figure_pages_ask_for_ready_models_once(coll, world, client, monkeypatch):
    calls = counted(monkeypatch)
    page(client, f'/collection/item/{world.brick}?colour={world.red}')
    assert len(calls) == 1
    calls.clear()
    page(client, f'/collection/item/{world.figure}')
    assert len(calls) == 1
    assert calls[0] == sorted(set(calls[0]))
