"""#546: the jump search takes an element id and lands on the part in that colour: its own rows, or the catalogue part, "not in your
collection", when nothing of it is owned or wanted. Invented element ids on the fixture world of `tests/app4.py`."""
import pytest

from brickwork.core import collection
from tests.app4 import app4, client, coll, elements, pair, read, world  # noqa: F401 (fixtures)


@pytest.fixture
def numbered(pair, coll, world):
    elements(pair, coll, ('3001', '4', '4211383'), ('3001', '4', '300121'), ('3023', '4', '302321'), ('3023', '15', '302301'))
    return world


def found(db, q):
    return [(r['item_id'], r.get('color_id'), r['entity'], r.get('element')) for r in collection.search(db, q)['results']]


def test_an_owned_part_shows_that_colour_only(numbered, read):
    with read() as db:
        (hit,) = collection.search(db, '300121')['results']
        assert (hit['item_id'], hit['color_id'], hit['element']) == (numbered.brick, numbered.red, '300121')
        assert {i['id'] for i in hit['instances']} == {numbered.stock_brick, numbered.stock_brick_new}
        assert len(found(db, '3001')) >= 1 and all(e is None for *_, e in found(db, '3001')), 'a part number is no element id'


def test_a_part_that_is_loose_and_wanted_shows_both(numbered, read):
    with read() as db:
        assert sorted(entity for _, _, entity, element in found(db, '302301') if element) == ['stock', 'wish']


def test_a_part_not_owned_shows_as_the_catalogue_part(numbered, read, client):
    with read() as db:
        assert found(db, '302321') == [(numbered.plate, numbered.red, 'catalogue', '302321')]
    (row,) = client.get('/collection/jump?q=302321').json['results']
    assert (row['kind'], row['number'], row['type_label'], row['in_collection']) == ('part', '3023', 'Part · element 302321', False)
    assert row['color_name'] and client.get(row['url']).status_code == 200
    (own,) = client.get('/collection/jump?q=4211383').json['results']
    assert own['type_label'] == 'Part · element 4211383' and own['in_collection'] and own['quantity']


@pytest.mark.parametrize('query', ['9999999', '3023', '30232', '302321 red', '30232100'])
def test_any_other_text_names_no_element(numbered, read, query):
    with read() as db:
        assert all(element is None for *_, element in found(db, query))


def test_an_unknown_number_finds_nothing(numbered, client):
    assert client.get('/collection/jump?q=9999999').json['results'] == []


def test_a_set_with_the_same_number_comes_first(numbered, coll, read):
    coll.add_wish(coll.local('set', 'Same number', born_key='302321'))
    with read() as db:
        assert [r['kind'] for r in collection.search(db, '302321')['results']] == ['set', 'part']
