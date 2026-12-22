"""#1668: a missing line names the lots its loose stock lies in, and Take draws in the same order."""
from brickwork.core import collection, workbench as w
from tests.app4 import app4, client, coll, pair, world  # noqa: F401 (fixtures)


def missing_copy(world, coll, missing=4):
    """A copy missing red bricks, with the world's two loose brick rows emptied so a test adds its own.

    The emptied rows stay, so a test's row must differ from them in condition, lot or storage."""
    copy = coll.add_copy('1000-1', condition='used', completeness='incomplete')
    coll.mark(copy, '3001', '4', missing=missing)
    coll.sql('UPDATE stock SET quantity=0 WHERE id IN (?,?)', (world.stock_brick, world.stock_brick_new))
    return copy


def loose(world, coll, quantity, **fields):
    return coll.add_stock('part', world.brick, colour=world.red, quantity=quantity, **fields)


def brick_line(world, coll, copy):
    item = coll.db.execute('SELECT item_id FROM copy WHERE id=?', (copy,)).fetchone()[0]
    lines = collection.detail(coll.db, item, copy_id=copy)['consists']
    return next(l for l in lines if (l['item_id'], l['color_id']) == (world.brick, world.red))


def quantity(coll, stock_id):
    return coll.db.execute('SELECT quantity FROM stock WHERE id=?', (stock_id,)).fetchone()[0]


def place(count, lot_id, lot_name):
    return dict(count=count, lot_id=lot_id, lot_name=lot_name)


def test_line_filled_from_one_lot_names_it(world, coll):
    copy = missing_copy(world, coll)
    lot = coll.lot('Alpha')
    loose(world, coll, 3, lot=lot)
    line = brick_line(world, coll, copy)
    assert line['can_take'] == 3
    assert line['loose_places'] == [place(3, lot, 'Alpha')]


def test_pieces_over_two_lots_and_no_lot_in_take_order(world, coll):
    copy = missing_copy(world, coll)
    beta, alpha = coll.lot('Beta'), coll.lot('Alpha')
    in_beta = loose(world, coll, 1, lot=beta)
    no_lot = loose(world, coll, 2)
    in_alpha = loose(world, coll, 1, lot=alpha)
    line = brick_line(world, coll, copy)
    assert line['can_take'] == 4
    assert line['loose_places'] == [place(2, None, None), place(1, alpha, 'Alpha'), place(1, beta, 'Beta')]
    w.take_for_gap(coll.db, copy, world.brick, world.red, 3)
    assert [quantity(coll, i) for i in (no_lot, in_alpha, in_beta)] == [0, 0, 1]


def test_no_lot_gives_no_places(world, coll):
    copy = missing_copy(world, coll)
    archived = coll.lot('Gone')
    coll.sql('UPDATE lot SET archived_at=created_at WHERE id=?', (archived,))
    loose(world, coll, 1, lot=archived)
    loose(world, coll, 2, storage=world.shelf)
    line = brick_line(world, coll, copy)
    assert line['can_take'] == 3
    assert 'loose_places' not in line


def test_tie_takes_the_lot_before_no_lot(world, coll):
    copy = missing_copy(world, coll)
    lot = coll.lot('Alpha')
    no_lot = loose(world, coll, 2)
    in_lot = loose(world, coll, 2, lot=lot)
    assert brick_line(world, coll, copy)['loose_places'] == [place(2, lot, 'Alpha'), place(2, None, None)]
    w.take_for_gap(coll.db, copy, world.brick, world.red, 1)
    assert (quantity(coll, in_lot), quantity(coll, no_lot)) == (1, 2)


def test_tie_takes_the_first_lot_name(world, coll):
    copy = missing_copy(world, coll)
    beta, alpha = coll.lot('Beta'), coll.lot('Alpha')
    in_beta = loose(world, coll, 2, lot=beta)
    in_alpha = loose(world, coll, 2, lot=alpha)
    assert brick_line(world, coll, copy)['loose_places'] == [place(2, alpha, 'Alpha'), place(2, beta, 'Beta')]
    w.take_for_gap(coll.db, copy, world.brick, world.red, 1)
    assert (quantity(coll, in_alpha), quantity(coll, in_beta)) == (1, 2)


def test_tie_takes_a_stored_row_before_an_unstored_one(world, coll):
    copy = missing_copy(world, coll)
    unstored = loose(world, coll, 2)
    stored = loose(world, coll, 2, storage=world.shelf)
    w.take_for_gap(coll.db, copy, world.brick, world.red, 1)
    assert (quantity(coll, stored), quantity(coll, unstored)) == (1, 2)


def test_tie_orders_by_storage_name_before_stock_id():
    def row(identifier, storage_name):
        return dict(id=identifier, live_lot_id=None, lot_name=None, storage_name=storage_name)

    rows = [row('a', None), row('b', 'B shelf'), row('c', 'A drawer')]
    assert [r['id'] for r in sorted(rows, key=lambda r: w.take_order(r, 2, 4))] == ['c', 'b', 'a']
