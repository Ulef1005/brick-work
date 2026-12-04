"""API v2: the order in which Build Scout, Build it and Lot Detective refuse a request (P112 #942): the first refusal in the order wins."""
from tests.api2 import call, v2, write  # noqa: F401
from tests.api2 import app4, coll, pair, world  # noqa: F401

SCOUT = '/planning/build-scout'


def test_build_scout_checks_the_lots_before_the_storages(v2, world):
    answer = call(v2, SCOUT + f'?lot=none&storage={world.shelf}&storage={world.shelf}')
    assert answer.status_code == 404 and 'No such lot' in answer.get_data(as_text=True)


def test_build_scout_caps_and_duplicates_come_before_the_next_table_is_looked_up(v2, world):
    answer = call(v2, SCOUT + f'?lot={world.bag}&lot={world.bag}&storage=none')
    assert answer.status_code == 422 and answer.json['code'] == 'validation_failed'
    answer = call(v2, SCOUT + '?lot=none&storage=none')
    assert answer.status_code == 404 and 'No such lot' in answer.get_data(as_text=True)
    answer = call(v2, SCOUT + f'?lot={world.bag}&storage=none')
    assert answer.status_code == 404 and 'No such storage' in answer.get_data(as_text=True)


def test_build_it_names_the_lot_before_the_storage(v2, world):
    answer = write(v2, f'/items/{world.keep}/build', body={'lots': ['none'], 'storages': ['none']})
    assert answer.status_code == 404 and 'No such lot' in answer.get_data(as_text=True)
    answer = write(v2, f'/items/{world.keep}/build', body={'lots': [world.bag], 'storages': ['none']})
    assert answer.status_code == 404 and 'No such storage' in answer.get_data(as_text=True)
