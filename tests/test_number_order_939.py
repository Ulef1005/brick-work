"""Characterisation tests of today's set-number sort order across five consumers (#939). Invented data only."""
from contextlib import closing
import sqlite3

import pytest

from brickwork.api2 import catalogue
from brickwork.core import collection, ledger, listing, supersets, valuation
from brickwork.core.connect import connect
from tests.app4 import Coll, make_pair

ITEMS = [
    ('sw0001', 'Sw set'),
    ('10188-1', 'Set 10188-1'),
    ('7286-10', 'Set 7286-10'),
    ('', 'Yard box'),
    ('7286-2', 'Set 7286-2'),
    ('Promo', 'Promo set'),
    ('7286-1', 'Set 7286-1'),
]


def test_ledger_set_tiles_order(monkeypatch):
    monkeypatch.setattr(collection, '_copy_bars', lambda *a, **kw: {})
    monkeypatch.setattr(collection, 'listing', lambda *a, **kw: [])
    copies = [{'id': f'c{i}', 'item_id': i, 'item_no': number, 'name': name} for i, (number, name) in enumerate(ITEMS, start=1)]
    tiles = ledger.set_tiles(None, copies)
    assert [t['item_no'] or t['name'] for t in tiles] == ['7286-1', '7286-2', '7286-10', '10188-1', 'sw0001', 'Promo', 'Yard box']


def test_collection_storage_index_order():
    storages = [{'id': f's{i}', 'name': number or '(empty)', 'short_id': ''} for i, (number, _) in enumerate(ITEMS, start=1)]
    rows = [{'item_no': number, 'storages': [f's{i}']} for i, (number, _) in enumerate(ITEMS, start=1)]
    assert [s['name'] for s in collection.storage_index(rows, storages)] == [
        '7286-1', '7286-2', '7286-10', '10188-1', 'sw0001', 'Promo', '(empty)'
    ]


def test_listing_ordered_by_number():
    rows = [{'id': i, 'number': number} for i, (number, _) in enumerate(ITEMS, start=1)]
    expected = ['7286-1', '7286-2', '7286-10', '10188-1', 'sw0001', 'Promo', '']
    assert [r['number'] for r in listing.ordered(rows, 'number', 'asc')] == expected
    assert [r['number'] for r in listing.ordered(rows, 'number', 'desc')] == list(reversed(expected))


@pytest.fixture
def valuation_coll(tmp_path):
    sets = [[number, name, 2020, 600, 1, ''] for number, name in ITEMS]
    extra_dump = {
        'themes': [[600, 'Set theme', '']],
        'sets': sets,
        'inventories': [[9101 + i, 1, number] for i, (number, _) in enumerate(ITEMS)],
        'inventory_parts': [[9101 + i, '3001', 4, 1, 'False', ''] for i in range(len(ITEMS))],
    }
    pair = make_pair(tmp_path, rich=False, extra_dump=extra_dump)
    with closing(connect(pair)) as db:
        yield Coll(db)


def test_valuation_copies_order(valuation_coll):
    empty_item = valuation_coll.item('sets', '')
    copy_ids = {number: valuation_coll.add_copy(number) for number, _ in ITEMS}
    rows = valuation.copies(valuation_coll.db)
    empty_row = next(r for r in rows if r['id'] == copy_ids[''])
    assert empty_row['number'] == str(empty_item)
    assert [r['number'] for r in rows if r['id'] != copy_ids['']] == [
        '7286-1', '7286-2', '7286-10', '10188-1', 'sw0001', 'Promo'
    ]


def test_supersets_filter_sort_by_number():
    rows = [
        {'kind': 'set', 'group': 'catalogue', 'item_id': i, 'number_text': number, 'name': name}
        for i, (number, name) in enumerate(ITEMS, start=1)
    ]
    assert [r['number_text'] for r in supersets._filter_sort(rows, 'all', '', 'number')] == [
        '7286-1', '7286-2', '7286-10', '10188-1', 'sw0001', 'Promo', ''
    ]


def test_catalogue_text_page_by_number(monkeypatch):
    with closing(sqlite3.connect(':memory:')) as db:
        db.row_factory = sqlite3.Row
        db.execute("ATTACH ':memory:' AS catalogue")
        db.execute('CREATE TABLE catalogue.item(id INTEGER PRIMARY KEY, born_key TEXT, name_key TEXT, retired_at TEXT)')
        for i, (number, name) in enumerate(ITEMS, start=1):
            db.execute('INSERT INTO catalogue.item(id, born_key, name_key, retired_at) VALUES(?,?,?,NULL)', (i, number, name.casefold()))
        db.commit()
        all_ids = list(range(1, len(ITEMS) + 1))
        monkeypatch.setattr(catalogue, '_text_hits', lambda *a, **kw: all_ids)
        id_by_number = {number: i for i, (number, _) in enumerate(ITEMS, start=1)}
        expected = [id_by_number[n] for n in ['7286-1', '7286-2', '7286-10', '10188-1', 'sw0001', 'Promo', '']]
        chosen_asc, _, _ = catalogue._text_page(db, 'set', 'q', 'number', 'asc', {}, 100, None)
        chosen_desc, _, _ = catalogue._text_page(db, 'set', 'q', 'number', 'desc', {}, 100, None)
        assert chosen_asc == expected
        assert chosen_desc == list(reversed(expected))


def test_listing_name_sort_unchanged():
    rows = [
        {'id': 1, 'name': 'Apple10', 'number': '100'},
        {'id': 2, 'name': 'apple9', 'number': '999'},
        {'id': 3, 'name': 'Banana', 'number': '2'},
        {'id': 4, 'name': 'castle', 'number': '1'},
    ]
    expected = ['apple9', 'Apple10', 'Banana', 'castle']
    assert [r['name'] for r in listing.ordered(rows, 'name', 'asc')] == expected
    assert [r['name'] for r in listing.ordered(rows, 'name', 'desc')] == list(reversed(expected))


def test_number_key_rules():
    assert listing.number_key('7286-2') < listing.number_key('7286-10')
    assert listing.number_key('10188-1') < listing.number_key('sw0001')
    assert listing.number_key('Apple') < listing.number_key('banana')
    for value in ('7286-2', 'sw0001', 'Promo', '7286²'):
        assert listing.number_key(value) < listing.number_key('')
    assert isinstance(listing.number_key('7286²'), tuple)
