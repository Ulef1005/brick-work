"""One purchase for a batch in Add (`bought`): loose parts and figures go into one lot, set copies share the price. Core calls only."""
from decimal import Decimal
import json

import pytest

from brickwork.core import add, collection, errors, undo
from brickwork.core.transaction import transaction
from brickwork.store4 import jobs, rebrickable_api
from tests.app4 import STAMP, coll, pair, read, table_digest, world  # noqa: F401 (fixtures)
from tests.test_add_fetch_followup import SET, Rebrickable

COLUMNS = ('storage_id', 'place_id', 'purchase_date', 'purchase_price', 'purchase_currency')


def a_set(number='1000-1', quantity=1):
    return dict(kind='set', number=number, quantity=quantity)


def a_part(world, number='3001', colour='red', quantity=1):
    return dict(kind='part', number=number, color_id=getattr(world, colour), quantity=quantity)


FIGURE = dict(kind='minifigure', number='fig-000004', quantity=1)


def reviewed(coll, inputs, where='owned', edits=None):
    proposal = add.resolve(coll.db, inputs, where)
    assert proposal['unresolved'] == []
    return add.validate_edits(coll.db, proposal['items'], edits or [dict(decision='another') for _ in inputs])


def parts(world, coll):
    return reviewed(coll, [a_part(world), a_part(world, colour='white'), a_part(world, '3023'), a_part(world, '3023', 'white')], 'loose')


def new_lot_bought(world, **more):
    return dict(dict(lot='new', name='Box of bricks', price='45.00', currency='EUR', date='2026-12-01', place_id=world.shop,
                     storage_id=world.shelf), **more)


def paid(price='10.00', **more):
    return dict(dict(price=price, currency='EUR'), **more)


def row_of(coll, table, identifier):
    return dict(coll.db.execute(f'SELECT * FROM {table} WHERE id=?', (identifier,)).fetchone())


def prices_of(coll, receipts):
    return [row_of(coll, 'copy', c)['purchase_price'] for r in receipts for c in r['copies']]


def lot_count(coll):
    return coll.db.execute('SELECT count(*) FROM lot').fetchone()[0]


def live(coll, table, identifier):
    return row_of(coll, table, identifier)['archived_at'] is None


def refused(coll, rows, bought, batch='b'):
    before = table_digest(coll.db, skip=())
    with pytest.raises(ValueError) as error:
        add.confirm(coll.db, rows, batch=batch, bought=bought)
    assert table_digest(coll.db, skip=()) == before
    return str(error.value)


def fail_on_call(monkeypatch, owner, name, number):
    real, calls = getattr(owner, name), []

    def wrapper(*args, **kwargs):
        calls.append(1)
        if len(calls) == number:
            raise ValueError('boom')
        return real(*args, **kwargs)
    monkeypatch.setattr(owner, name, wrapper)


def test_a_set_copy_gets_the_details_and_an_event_shows_them(world, coll):
    bought = paid('12.00', date='2026-12-01', place_id=world.shop, storage_id=world.shelf)
    receipt = add.confirm(coll.db, reviewed(coll, [a_set()]), batch='b', bought=bought)[0]
    copy_id = receipt['copies'][0]
    expected = dict(storage_id=world.shelf, place_id=world.shop, purchase_date='2026-12-01', purchase_price='12.00', purchase_currency='EUR')
    assert {k: row_of(coll, 'copy', copy_id)[k] for k in COLUMNS} == expected
    event = coll.db.execute("SELECT new_value FROM event WHERE entity_kind='copy' AND entity_id=? AND field='purchase'", (copy_id,)).fetchone()
    assert json.loads(event[0]) == expected


@pytest.mark.parametrize('kind', ['set', 'part'])
def test_a_price_without_a_currency_is_refused(world, coll, kind):
    if kind == 'set':
        rows, bought = reviewed(coll, [a_set()]), dict(price='5.00')
    else:
        rows, bought = parts(world, coll), new_lot_bought(world, currency='')
    assert refused(coll, rows, bought) == 'Choose a currency for the price'


@pytest.mark.parametrize('mix', ['part', 'figure', 'wishlist'])
def test_batches_that_cannot_be_bought_together(world, coll, mix):
    if mix == 'wishlist':
        rows = reviewed(coll, [a_set('1000-2')], 'wishlist')
    else:
        rows = reviewed(coll, [a_set(), a_part(world) if mix == 'part' else FIGURE])
    for bought in (paid(), paid(lot='new', name='Mixed')):
        refused(coll, rows, bought)
    assert len(add.confirm(coll.db, rows, batch='b')) == len(rows)


def test_new_lot_is_as_before_and_insert_lot_writes_no_event(world, coll):
    events = lambda: coll.db.execute('SELECT count(*) FROM event').fetchone()[0]
    before = events()
    event = collection.new_lot(coll.db, [], dict(name=' Tub ', price='3', currency='EUR', place_id=world.shop), allow_empty=True)
    assert events() == before + 1
    saved = coll.db.execute('SELECT entity_kind, field, new_value FROM event WHERE id=?', (event,)).fetchone()
    assert (saved['entity_kind'], saved['field']) == ('collection', 'save')
    lot_id = json.loads(saved['new_value'])[0]['rows'][0]['id']
    lot = row_of(coll, 'lot', lot_id)
    assert (lot['name'], lot['purchase_price'], lot['place_id']) == ('Tub', None, None)
    for name in ('', '  ', 'x' * 201):
        with pytest.raises(ValueError, match='Name the lot'):
            collection.new_lot(coll.db, [], dict(name=name), allow_empty=True)
    collection.undo(coll.db, event)
    assert not live(coll, 'lot', lot_id)

    before = events()
    with transaction(coll.db):
        lot_id, change = collection.insert_lot(coll.db, name='Bin', price='2', currency='eur', place_id=world.shop)
    assert events() == before
    assert change[:2] == ('lot', []) and change[2][0]['id'] == lot_id and change[2][0]['purchase_currency'] == 'EUR'
    coll.sql('UPDATE place SET archived_at=? WHERE id=?', (STAMP, world.shop))
    coll.sql('UPDATE storage SET archived_at=? WHERE id=?', (STAMP, world.shelf))
    for fields in (dict(name=''), dict(name=None), dict(name='x' * 201), dict(name='Bin', place_id=world.shop), dict(name='Bin', storage_id=world.shelf)):
        with pytest.raises(ValueError):
            with transaction(coll.db):
                collection.insert_lot(coll.db, **fields)


def test_loose_rows_go_into_one_new_lot(world, coll):
    before = lot_count(coll)
    receipts = add.confirm(coll.db, parts(world, coll), batch='b', bought=new_lot_bought(world))
    lot_id = receipts[0]['created_lot']
    assert lot_count(coll) == before + 1 and [r['created_lot'] for r in receipts[1:]] == [None] * 3
    lot = row_of(coll, 'lot', lot_id)
    assert (lot['name'], lot['purchase_price'], lot['purchase_currency'], lot['purchase_date'], lot['place_id'], lot['storage_id']) == (
        'Box of bricks', '45.00', 'EUR', '2026-12-01', world.shop, world.shelf)
    held = coll.db.execute('SELECT storage_id FROM stock WHERE lot_id=? AND archived_at IS NULL', (lot_id,)).fetchall()
    assert [r[0] for r in held] == [None] * 4


def test_a_repeated_batch_makes_no_second_lot(world, coll):
    rows, bought = parts(world, coll), new_lot_bought(world)
    first = add.confirm(coll.db, rows, batch='b', bought=bought)
    coll.sql('UPDATE place SET archived_at=? WHERE id=?', (STAMP, world.shop))
    before = table_digest(coll.db, skip=())
    again = add.confirm(coll.db, rows, batch='b', bought=bought)
    assert [r['event_id'] for r in again] == [r['event_id'] for r in first]
    assert table_digest(coll.db, skip=()) == before


def test_a_retry_after_a_failure_uses_the_same_lot(world, coll, monkeypatch):
    rows, bought, before = parts(world, coll), new_lot_bought(world), lot_count(coll)
    fail_on_call(monkeypatch, add.stock, 'add_loose', 3)
    with pytest.raises(ValueError, match='boom'):
        add.confirm(coll.db, rows, batch='b', bought=bought)
    for other in (None, dict(lot=world.bag)):
        refused(coll, rows, other)
    receipts = add.confirm(coll.db, rows, batch='b', bought=dict(bought, name=''))
    assert lot_count(coll) == before + 1
    assert {r['stock']['after']['lot_id'] for r in receipts} == {receipts[0]['created_lot']}


def test_a_retry_cannot_bring_a_lot_the_saved_rows_lack(world, coll, monkeypatch):
    rows = parts(world, coll)
    fail_on_call(monkeypatch, add.stock, 'add_loose', 3)
    with pytest.raises(ValueError, match='boom'):
        add.confirm(coll.db, rows, batch='b')
    assert 'saved in another lot or in none' in refused(coll, rows, new_lot_bought(world))


def test_a_retry_cannot_turn_a_chosen_lot_into_a_new_one(world, coll, monkeypatch):
    rows, chosen = parts(world, coll), dict(lot=world.bag)
    fail_on_call(monkeypatch, add.stock, 'add_loose', 3)
    with pytest.raises(ValueError, match='boom'):
        add.confirm(coll.db, rows, batch='b', bought=chosen)
    assert 'saved in another lot' in refused(coll, rows, new_lot_bought(world))
    receipts = add.confirm(coll.db, rows, batch='b', bought=chosen)
    assert {r['stock']['after']['lot_id'] for r in receipts} == {world.bag}


def test_a_retry_may_leave_the_purchase_out_once_the_saved_row_is_undone(world, coll, monkeypatch):
    rows = parts(world, coll)[:2]
    fail_on_call(monkeypatch, add.stock, 'add_loose', 2)
    with pytest.raises(ValueError, match='boom'):
        add.confirm(coll.db, rows, batch='b', bought=new_lot_bought(world))
    undo.undo_event(coll.db, add.receipts(coll.db, 'b')[0]['event_id'])
    assert add.confirm(coll.db, rows, batch='b')[1]['stock']['after']['lot_id'] is None


def test_a_retry_after_the_saved_row_is_undone_makes_a_new_lot(world, coll, monkeypatch):
    rows, bought = parts(world, coll)[:2], new_lot_bought(world)
    fail_on_call(monkeypatch, add.stock, 'add_loose', 2)
    with pytest.raises(ValueError, match='boom'):
        add.confirm(coll.db, rows, batch='b', bought=bought)
    first = add.receipts(coll.db, 'b')[0]
    undo.undo_event(coll.db, first['event_id'])
    second = add.confirm(coll.db, rows, batch='b', bought=bought)[1]
    assert second['created_lot'] not in (None, first['created_lot'])
    undo.undo_event(coll.db, second['event_id'])
    assert not live(coll, 'lot', first['created_lot']) and not live(coll, 'lot', second['created_lot'])


@pytest.mark.parametrize('field', ['name', 'date', 'place_id', 'storage_id'])
def test_a_field_that_is_not_text_is_refused(world, coll, field):
    assert 'bought as' in refused(coll, parts(world, coll), new_lot_bought(world, **{field: ['x']}))


def test_the_lot_that_is_chosen(world, coll):
    rows = parts(world, coll)
    old = coll.lot('Old')
    coll.sql('UPDATE lot SET archived_at=? WHERE id=?', (STAMP, old))
    for lot in (old, 'nope', None):
        refused(coll, rows, new_lot_bought(world, lot=lot))
    refused(coll, reviewed(coll, [a_set()]), paid(lot=world.bag))
    before = row_of(coll, 'lot', world.bag)
    receipts = add.confirm(coll.db, rows, batch='b', bought=new_lot_bought(world, lot=world.bag, name='Other'))
    assert row_of(coll, 'lot', world.bag) == before
    assert {(r['stock']['after']['lot_id'], r['created_lot']) for r in receipts} == {(world.bag, None)}


@pytest.mark.parametrize('price, quantities, shares', [
    ('45.00', (1, 1, 1), ['15.00', '15.00', '15.00']),
    ('10.00', (1, 1, 1), ['3.34', '3.33', '3.33']),
    ('10.00', (2, 1), ['3.34', '3.33', '3.33']),
    ('0.03', (2, 1), ['0.01', '0.01', '0.01']),
    ('0', (1, 1, 1), ['0.00', '0.00', '0.00']),
])
def test_the_shares_add_up(world, coll, price, quantities, shares):
    rows = reviewed(coll, [a_set(n, q) for n, q in zip(('1000-1', '1000-2', '2070-1'), quantities)])
    found = prices_of(coll, add.confirm(coll.db, rows, batch='b', bought=paid(price)))
    assert found == shares and sum(map(Decimal, found)) == Decimal(price)


def test_the_shares_add_up_after_a_failure_and_a_retry(world, coll, monkeypatch):
    rows = reviewed(coll, [a_set('1000-1'), a_set('1000-2'), a_set('2070-1')])
    fail_on_call(monkeypatch, add, '_add_copy', 2)
    with pytest.raises(ValueError, match='boom'):
        add.confirm(coll.db, rows, batch='b', bought=paid())
    for bought in (paid(currency='USD'), paid('3.00'), dict(), None):
        refused(coll, rows, bought)
    found = prices_of(coll, add.confirm(coll.db, rows, batch='b', bought=paid()))
    assert found == ['3.34', '3.33', '3.33']


def test_a_price_that_leaves_a_copy_with_nothing_is_refused(world, coll):
    for price in ('0.02', '0.029'):
        assert 'too small' in refused(coll, reviewed(coll, [a_set('1000-1', 2), a_set('2070-1')]), paid(price))


@pytest.mark.parametrize('first', [None, dict(date='2026-12-01')])
def test_a_retry_cannot_bring_a_price_the_saved_sets_lack(world, coll, monkeypatch, first):
    rows = reviewed(coll, [a_set('1000-1'), a_set('1000-2')])
    fail_on_call(monkeypatch, add, '_add_copy', 2)
    with pytest.raises(ValueError, match='boom'):
        add.confirm(coll.db, rows, batch='b', bought=first)
    assert 'without a price' in refused(coll, rows, paid())
    assert prices_of(coll, add.confirm(coll.db, rows, batch='b', bought=first)) == [None, None]


@pytest.mark.parametrize('archived', [False, True])
def test_a_fetched_set_gets_its_share(world, coll, monkeypatch, archived):
    monkeypatch.setenv(rebrickable_api.KEY_ENV, 'test-key')
    monkeypatch.setitem(jobs._DEFAULT_HTTP, 'rebrickable', Rebrickable())
    rows = reviewed(coll, [a_set(SET), a_set()], edits=[dict(decision='fetch'), dict(decision='another')])
    bought = paid(date='2026-12-01', place_id=world.shop, storage_id=world.shelf)
    first, second = add.confirm(coll.db, rows, batch='b', bought=bought)
    assert first['copies'] == [] and first['bought']['prices'] == ['5.00']
    if archived:
        coll.sql('UPDATE storage SET archived_at=? WHERE id=?', (STAMP, world.shelf))
    jobs.drain(coll.db)
    assert add.settle_fetches(coll.db) == 1
    made = json.loads(coll.db.execute("SELECT new_value FROM event WHERE entity_kind='add' AND field='fetched'").fetchone()[0])
    fetched, at_once = (row_of(coll, 'copy', r['copies'][0]) for r in (made, second))
    assert [fetched[k] for k in COLUMNS] == [None if archived else world.shelf, world.shop, '2026-12-01', '5.00', 'EUR']
    assert at_once['purchase_price'] == '5.00' and at_once['storage_id'] == world.shelf
    add.undo(coll.db, 'b')
    assert not live(coll, 'copy', fetched['id']) and not live(coll, 'copy', at_once['id'])


def made_lot(world, coll):
    receipts = add.confirm(coll.db, parts(world, coll)[:2], batch='b', bought=new_lot_bought(world))
    return receipts, receipts[0]['created_lot']


def test_undo_of_the_batch_archives_the_lot(world, coll):
    _, lot_id = made_lot(world, coll)
    add.undo(coll.db, 'b')
    assert not live(coll, 'lot', lot_id)


@pytest.mark.parametrize('order', [(0, 1), (1, 0)])
def test_undo_row_by_row_archives_the_lot_at_the_end(world, coll, order):
    receipts, lot_id = made_lot(world, coll)
    undo.undo_event(coll.db, receipts[order[0]]['event_id'])
    assert live(coll, 'lot', lot_id)
    undo.undo_event(coll.db, receipts[order[1]]['event_id'])
    assert not live(coll, 'lot', lot_id)


def test_undo_keeps_a_lot_that_was_edited(world, coll):
    _, lot_id = made_lot(world, coll)
    collection.save(coll.db, 'lot', [lot_id], dict(name='Renamed'))
    add.undo(coll.db, 'b')
    assert live(coll, 'lot', lot_id)


def test_undo_keeps_a_lot_with_other_stock_and_a_chosen_lot(world, coll):
    _, lot_id = made_lot(world, coll)
    coll.add_stock('part', world.plate, colour=world.white, lot=lot_id)
    add.undo(coll.db, 'b')
    assert live(coll, 'lot', lot_id)
    chosen = coll.lot('Empty')
    add.confirm(coll.db, parts(world, coll), batch='c', bought=dict(lot=chosen))
    add.undo(coll.db, 'c')
    assert live(coll, 'lot', chosen)


@pytest.mark.parametrize('edited', [False, True])
def test_undo_of_a_copy_with_purchase_details(world, coll, edited):
    receipt = add.confirm(coll.db, reviewed(coll, [a_set()]), batch='b', bought=paid(storage_id=world.shelf))[0]
    copy_id = receipt['copies'][0]
    if edited:
        collection.save(coll.db, 'copy', [copy_id], dict(purchase_price='20.00', purchase_currency='EUR'))
        with pytest.raises(errors.UndoBlocked):
            undo.undo_event(coll.db, receipt['event_id'])
    else:
        undo.undo_event(coll.db, receipt['event_id'])
    assert live(coll, 'copy', copy_id) is edited


def test_a_batch_without_bought_is_as_before(world, coll):
    before = lot_count(coll)
    receipts = add.confirm(coll.db, reviewed(coll, [a_set(), a_part(world)]), batch='b')
    copy = row_of(coll, 'copy', receipts[0]['copies'][0])
    stock = row_of(coll, 'stock', receipts[1]['stock']['id'])
    assert [copy[k] for k in COLUMNS] == [None] * 5 and [stock[k] for k in COLUMNS] == [None] * 5
    assert stock['lot_id'] is None and lot_count(coll) == before
    assert all('bought' not in r and r['created_lot'] is None for r in receipts)
