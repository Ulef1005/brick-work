"""The merge-key lookup of loose stock, pinned through its two callers: `stock.add_loose` (merges onto the live line) and
`collection.stock_key_taken` (the restore guard). A NULL condition, lot or storage compares as 0 / '' (coalesce). Invented data, no network."""
from contextlib import closing

import pytest

from brickwork.core import collection, stock
from brickwork.core.connect import connect
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401 (fixtures)


@pytest.fixture
def db(pair):
    with closing(connect(pair)) as db:
        yield db


def add(db, **kw):
    with db:
        db.execute('BEGIN IMMEDIATE')
        return stock.add_loose(db, **kw)


def stock_row(db, stock_id):
    return dict(db.execute('SELECT * FROM stock WHERE id=?', (stock_id,)).fetchone())


def test_a_line_with_null_condition_lot_and_storage_is_found_by_the_same_nulls(coll):
    db = coll.db
    part, colour = coll.item('parts', '3001'), coll.colour('4')
    first = add(db, item_id=part, color_id=colour, quantity=2, condition=None)
    again = add(db, item_id=part, color_id=colour, quantity=3, condition=None)
    assert (again['id'], again['created'], again['after']['quantity']) == (first['id'], False, 5)
    line = stock_row(db, first['id'])
    assert (line['condition'], line['lot_id'], line['storage_id']) == (None, None, None)
    assert collection.stock_key_taken(db, dict(line, id='another-line')) is True


@pytest.mark.parametrize('field', ['color_id', 'condition', 'lot_id', 'storage_id'])
def test_one_differing_key_column_is_not_found(coll, field):
    db = coll.db
    part, colour = coll.item('parts', '3001'), coll.colour('4')
    other = {'color_id': coll.colour('15'), 'condition': 'new', 'lot_id': coll.lot('Lot'), 'storage_id': coll.storage('Store')}[field]
    first = add(db, item_id=part, color_id=colour, quantity=2, condition=None)
    probe = dict(stock_row(db, first['id']), id='another-line')
    probe[field] = other
    assert collection.stock_key_taken(db, probe) is False
    different = add(db, item_id=part, color_id=probe['color_id'], quantity=1, condition=probe['condition'], lot_id=probe['lot_id'], storage_id=probe['storage_id'])
    assert different['created'] and different['id'] != first['id']


def test_an_archived_line_is_not_found(coll):
    db = coll.db
    part, colour = coll.item('parts', '3001'), coll.colour('4')
    first = add(db, item_id=part, color_id=colour, quantity=2, condition='used')
    probe = dict(stock_row(db, first['id']), id='another-line')
    assert collection.stock_key_taken(db, probe) is True
    db.execute("UPDATE stock SET archived_at='2026-01-01T00:00:00Z' WHERE id=?", (first['id'],))
    db.commit()
    assert collection.stock_key_taken(db, probe) is False
    again = add(db, item_id=part, color_id=colour, quantity=1, condition='used')
    assert again['created'] and again['id'] != first['id']


def test_a_loose_figure_never_matches_and_never_merges(coll):
    db = coll.db
    figure = coll.item('minifigs', 'fig-000004')
    first = add(db, item_id=figure, quantity=1, condition='used')
    second = add(db, item_id=figure, quantity=1, condition='used')
    assert first['created'] and second['created'] and first['id'] != second['id']
    assert collection.stock_key_taken(db, stock_row(db, second['id'])) is False


def test_the_line_itself_is_skipped_by_its_own_id(coll):
    db = coll.db
    part, colour = coll.item('parts', '3001'), coll.colour('4')
    first = add(db, item_id=part, color_id=colour, quantity=2, condition='used')
    assert collection.stock_key_taken(db, stock_row(db, first['id'])) is False
    assert collection.stock_key_taken(db, dict(stock_row(db, first['id']), id='another-line')) is True
