"""An element id in GET /api/v2/catalogue/items (#1958, slice 1 of #546): the part it names goes first. Invented data on the 4.0 fixtures."""
from contextlib import closing
import sqlite3
from urllib.parse import urlencode

from brickwork.core import items
from brickwork.core.sync import brickowl_lots
from brickwork.store4 import merge as store_merge
from tests.api2 import call, v2, validate  # noqa: F401
from tests.api2 import app4, coll, pair, world  # noqa: F401
from tests.app4 import elements


def search(v2, **query):
    response = call(v2, '/catalogue/items?' + urlencode(query))
    assert response.status_code == 200, response.get_data(as_text=True)
    return response


def catalogue(pair, sql, params=()):
    """A write to the catalogue file."""
    with closing(sqlite3.connect(pair.parent / 'catalogue.db')) as db, db:
        db.execute(sql, params)


def retire(pair, item_id):
    catalogue(pair, "UPDATE item SET retired_at='2026-12-01T00:00:00.000Z' WHERE id=?", (item_id,))


def merge(coll, pair, loser, target):
    """A retired item merged into `target` through `store4.merge`."""
    retire(pair, loser)
    coll.sql("UPDATE main.item SET catalogue_retired_at='2026-12-01T00:00:00.000Z' WHERE id=?", (loser,))
    store_merge.merge(coll.db, loser, target, via='cli')
    coll.db.commit()


def walk(v2, **query):
    """Every row of the pages of one, and the totals the pages said."""
    found, totals, cursor = [], set(), None
    for _ in range(20):
        response = search(v2, limit=1, **query, **({'cursor': cursor} if cursor else {}))
        found += response.json['data']
        totals.add(response.json['page']['total'])
        cursor = response.json['page']['next_cursor']
        if not cursor:
            return found, totals
    raise AssertionError('no end')


def test_the_part_of_an_element_id_is_first_with_its_colour_and_ids(v2, coll, pair, world):
    elements(pair, coll, ('3001', '4', '7000001'), ('3001', '4', '300121'), ('3001', '4', '99999'), ('3001', '15', '300101'))
    response = validate(search(v2, q=' 300121 '), 'get_catalogue_items')
    first, *others = response.json['data']
    assert first['item']['id'] == world.brick
    colour = call(v2, f'/colors/{world.red}').json['data']
    assert first['element'] == {'id': '300121', 'color': colour, 'element_ids': ['99999', '300121', '7000001']}
    assert not any('element' in row for row in others)
    assert not any('element' in row for row in search(v2, q='3023').json['data'])
    assert 'element' not in call(v2, f'/catalogue/items/{world.brick}').json['data']


def test_only_five_to_seven_ascii_digits_are_read(v2, coll, pair, world):
    unread = ('4001', '40000001', 'AB1234', '\u0661\u0662\u0663\u0664\u0665')
    elements(pair, coll, *[('3001', '4', e) for e in (*unread, '50001', '5000001')])
    for text in unread:
        assert items.element(coll.db, text) == (world.brick, world.red)
        assert items.searched_element(coll.db, text) is None
        assert not any('element' in row for row in search(v2, q=text).json['data']), text
    for text in ('50001', '5000001'):
        assert items.searched_element(coll.db, f' {text} ') == (world.brick, world.red)
        assert search(v2, q=text).json['data'][0]['element']['id'] == text


def test_an_unknown_or_retired_unmerged_element_adds_nothing(v2, coll, pair, world):
    elements(pair, coll, ('3001', '4', '300121'))
    retire(pair, world.brick)
    for text in ('999999', '300121'):
        response = search(v2, q=text)
        assert response.json['data'] == [] and response.json['page']['total'] == 0, text


def test_a_retired_merged_item_gives_its_target_in_the_same_colour(v2, coll, pair, world):
    loser = coll.project(coll.item('parts', '003402'))
    elements(pair, coll, ('3001', '15', '600001'), ('003402', '15', '600002'), ('3001', '4', '600003'))
    merge(coll, pair, loser, world.brick)
    first = search(v2, q='600002').json['data'][0]
    assert first['item']['id'] == world.brick and first['element']['color']['id'] == coll.colour('15')
    assert first['element']['element_ids'] == ['600001', '600002']


def test_a_merge_target_outside_the_catalogue_adds_nothing(v2, coll, pair, world):
    loser = coll.project(coll.item('parts', '003402'))
    elements(pair, coll, ('003402', '15', '600002'))
    local = coll.local('part', 'Only on BrickLink, too', born_key='x998')
    merge(coll, pair, loser, local)
    assert items.element(coll.db, '600002') is None
    response = search(v2, q='600002')
    assert response.json['data'] == [] and response.json['page']['total'] == 0


def test_the_element_part_is_first_once_on_every_sort_and_direction(v2, coll, pair, world):
    for item_id in (world.plate, world.keep, world.gate):
        catalogue(pair, "UPDATE item SET name=name || ' 300121' WHERE id=?", (item_id,))
    walks = [dict(q='300121', sort=sort, direction=direction) for sort in ('number', 'name') for direction in ('asc', 'desc')]
    for own_matches in (False, True):
        if own_matches:
            catalogue(pair, 'DELETE FROM element WHERE element_id=?', ('300121',))
            catalogue(pair, "UPDATE item SET name=name || ' 300121' WHERE id=?", (world.brick,))
        before = [[row['item']['id'] for row in walk(v2, **query)[0]] for query in walks]
        elements(pair, coll, ('3001', '4', '300121'))
        for query, without in zip(walks, before):
            assert (world.brick in without) is own_matches
            expected = [world.brick] + [i for i in without if i != world.brick]
            found, totals = walk(v2, **query)
            assert [row['item']['id'] for row in found] == expected and totals == {len(expected)}, query
            assert ['element' in row for row in found] == [True] + [False] * (len(expected) - 1)


def test_only_a_part_search_reads_element_ids(v2, coll, pair, world):
    elements(pair, coll, ('3001', '4', '300121'))
    assert search(v2, q='300121', kind='set').json['data'] == []
    assert [row['item']['id'] for row in search(v2, q='300121', kind='part').json['data']] == [world.brick]


def test_the_brick_owl_sync_and_the_api_share_one_reader():
    assert brickowl_lots._element is items.element
