"""P063 #1028: the full CSV text of the order export, so the rows/to_csv split cannot move a cell. Invented data."""
import pytest

from brickwork.core import errors, order_exports
from tests.app4 import app4, coll, pair, world  # noqa: F401 (fixtures)
from tests.test_bw_orders_storage import inventory, line_of, saved

LINES_CSV = (
    'Order,Date,Store,Seller,Item type,Item number,Name,Colour,Colour id,Condition,Quantity,Unit price,Line total,Currency\r\n'
    'O-1,2026-09-21,Synthetic store,Seller A,P,3001,Brick 2 x 4,Red,5,Used,3,,9.99,EUR\r\n'
    'O-1,2026-09-21,Synthetic store,Seller A,S,1000-1,Syn Castle Keep,,,New,2,1.50,,EUR\r\n'
    'O-1,2026-09-21,Synthetic store,Seller A,M,syn-fig-0004,"Man, White Torso, Black Legs, Brown Hair",,,Used,1,,,EUR\r\n'
    'O-1,2026-09-21,Synthetic store,Seller A,P,3001,Brick 2 x 4,Black,11,,4,2.00,,EUR\r\n'
    'O-1,2026-09-21,Synthetic store,Seller A,S,1000-1,Syn Castle Keep,,,Used,5,0.25,,EUR\r\n'
    'O-1,2026-09-21,Synthetic store,Seller A,M,syn-fig-0004,"Man, White Torso, Black Legs, Brown Hair",,,New,6,0.10,0.70,EUR\r\n')
SUMMARY_CSV = (
    'Order,Date,Store,Seller,Status,Lines,Items,New total,Used total,Other costs,Grand total,Currency\r\n'
    'O-1,2026-09-21,Synthetic store,Seller A,,6,21,3.70,19.24,,50.00,EUR\r\n')


def _order(coll):
    db = coll.db
    oid, _, _ = saved(db, inventory(line_of('P', '3001', colour=5, qty=3), line_of('S', '1000-1', qty=2), line_of('M', 'syn-fig-0004', qty=1),
                                    line_of('P', '3001', colour=11, qty=4), line_of('S', '1000-1', qty=5), line_of('M', 'syn-fig-0004', qty=6)))
    coll.sql("UPDATE purchase_order SET store='Synthetic store',seller='Seller A',date_ordered='2026-09-21T10:00:00',cost='50.00',currency='EUR' WHERE id=?", (oid,))
    ids = [r[0] for r in db.execute('SELECT id FROM order_line WHERE order_id=? ORDER BY line_no', (oid,))]
    values = [('used', None, '9.99'),       # only a line total
              ('new', '1.50', None),        # only a unit price and a quantity
              ('used', None, None),         # neither: the order is no longer fully priced
              (None, '2.00', None),         # a null condition counts as used
              ('used', '0.25', None),       # a unit price times the quantity
              ('new', '0.10', '0.70')]      # a line total wins over the unit price
    for line_id, (condition, unit, total) in zip(ids, values):
        coll.sql('UPDATE order_line SET condition=?,unit_price=?,line_total=? WHERE id=?', (condition, unit, total, line_id))
    return oid


def test_the_lines_csv_text_is_pinned(world, coll):
    _order(coll)
    assert order_exports.to_csv('lines', order_exports.rows(coll.db, 'lines'), secrets=()) == LINES_CSV


def test_the_summary_csv_text_is_pinned(world, coll):
    _order(coll)
    assert order_exports.to_csv('summary', order_exports.rows(coll.db, 'summary'), secrets=()) == SUMMARY_CSV


def test_an_unknown_condition_is_written_as_it_is_and_a_missing_one_as_empty():
    row = dict(label='O-1', date='2026-01-01', store=None, seller=None, item_type=None, item_no=None, name=None, colour=None, color_key=None,
               condition='mint', qty=None, unit_price=None, line_total=None, currency=None)
    text = order_exports.to_csv('lines', [row, dict(row, condition=None)], secrets=())
    assert text == ','.join(order_exports.LINES) + '\r\n' + 'O-1,2026-01-01,,,,,,,,mint,0,,,\r\n' + 'O-1,2026-01-01,,,,,,,,,0,,,\r\n'


@pytest.mark.parametrize('user_named,item_no,refused', [(True, '3001', 'Name'), (False, '', 'Name'), (False, '3001', None)])
def test_a_secret_in_the_name_or_number_is_refused_only_for_a_user_named_line(user_named, item_no, refused):
    row = dict(label='O-1', date='2026-01-01', store='', seller='', item_type='P', item_no=item_no, name='hush', colour=None, color_key=None,
               condition='new', qty=1, unit_price='1.00', line_total='1.00', currency='EUR', user_named=user_named)
    if refused is None:
        assert 'hush' in order_exports.to_csv('lines', [row], secrets=('hush',))
        return
    with pytest.raises(errors.Conflict, match=f'credential material in {refused}'):
        order_exports.to_csv('lines', [row], secrets=('hush',))
