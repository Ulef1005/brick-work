"""#42 slice 3: Part Spotter's last step. A new lot needs only a name, takes price, currency, date, place and storage, is made only when a
piece goes into it, and one Undo takes back the whole batch. Invented data on the fixture world of `tests/app4.py`."""
import pytest

from brickwork.core import part_inventory as inventory
from brickwork.core.currency import display_currency
from tests.app4 import app4, client, coll, csrf, pair, table_digest, world  # noqa: F401 (fixtures)
from tests.test_bw_part_inventory import proposal
from tests.test_part_entry_42 import filed, piece, row


def lot_of(db, stock_id):
    return db.execute('SELECT l.* FROM lot l JOIN stock s ON s.lot_id=l.id WHERE s.id=?', (stock_id,)).fetchone()


def save(db, world, batch, **new_lot):
    return inventory.save(db, [piece(world, 1)], batch=batch, new_lot=dict(name='Lot A', **new_lot), keep_photos=False)


def test_only_the_name_is_required(world, coll):
    db = coll.db
    event = save(db, world, 'name', price=None, currency=None, date='', place_id='', storage_id=None)
    lot = lot_of(db, filed(db, event)[0])
    assert lot['name'] == 'Lot A'
    for column in ('note', 'purchase_price', 'purchase_currency', 'purchase_date', 'place_id', 'storage_id'):
        assert lot[column] is None, column
    assert db.execute("SELECT count(*) FROM event WHERE entity_kind='lot' AND entity_id=? AND field='created'", (lot['id'],)).fetchone()[0] == 1


def test_price_currency_date_and_place_are_stored(world, coll):
    db = coll.db
    event = save(db, world, 'full', price='4.50', currency='EUR', date='2026-12-01', place_id=world.shop, storage_id=world.shelf)
    lot = lot_of(db, filed(db, event)[0])
    assert float(lot['purchase_price']) == 4.5
    assert (lot['purchase_currency'], lot['purchase_date'], lot['place_id'], lot['storage_id']) == ('EUR', '2026-12-01', world.shop, world.shelf)


@pytest.mark.parametrize('new_lot', [dict(price='abc', currency='EUR'), dict(price='1.00'), dict(date='yesterday'), dict(place_id='nope'),
                                     dict(storage_id='nope'), dict(price=4, currency='EUR'), dict(currency=1), dict(date=[]), dict(place_id={}),
                                     dict(storage_id=False), dict(note=1)])
def test_a_bad_value_is_refused_and_nothing_is_saved(world, coll, new_lot):
    db = coll.db
    before = table_digest(db, skip=())
    with pytest.raises(ValueError):
        save(db, world, 'bad', **new_lot)
    assert table_digest(db, skip=()) == before


def test_a_new_lot_and_a_target_row_save_together_and_one_undo_takes_back_all(world, coll):
    db = coll.db
    old = row(db, world.stock_brick)
    event = inventory.save(db, [piece(world, 1, into=world.stock_brick), piece(world, 2)], batch='mixed', new_lot=dict(name='Lot A', storage_id=world.shelf),
                           keep_photos=False)
    into, fresh = filed(db, event)
    lot = lot_of(db, fresh)
    assert into == world.stock_brick and row(db, into, 'quantity, storage_id, lot_id') == (4, world.shelf, world.bag)
    assert lot['name'] == 'Lot A'
    undoable = db.execute("SELECT id FROM event WHERE (entity_kind='part_inventory' AND field='receipt') OR (entity_kind='lot' AND field!='created')").fetchall()
    assert [r[0] for r in undoable] == [event]
    inventory.undo(db, event)
    assert row(db, world.stock_brick) == old and row(db, fresh, 'archived_at')[0]
    assert db.execute('SELECT archived_at FROM lot WHERE id=?', (lot['id'],)).fetchone()[0]
    assert db.execute('SELECT count(*) FROM event_undo').fetchone()[0] == 1


def test_a_new_lot_that_would_be_empty_is_refused(world, coll):
    db = coll.db
    before = table_digest(db, skip=())
    with pytest.raises(inventory.NewLotError, match='Every piece keeps its own place, so the new lot would be empty'):
        inventory.save(db, [piece(world, 1, into=world.stock_brick)], batch='empty', new_lot=dict(name='Lot A'), keep_photos=False)
    assert table_digest(db, skip=()) == before


def test_a_piece_without_a_storage_of_its_own_takes_the_new_lots(world, coll):
    db = coll.db
    box = coll.storage('Box B')
    event = inventory.save(db, [piece(world, 1), piece(world, 2, condition='N', storage_id=box)], batch='fallback',
                           new_lot=dict(name='Lot A', storage_id=world.shelf), keep_photos=False)
    plain, own = filed(db, event)
    assert row(db, plain, 'storage_id') == (world.shelf,) and row(db, own, 'storage_id') == (box,)


def test_a_retry_returns_the_first_receipt(world, coll):
    db = coll.db
    event = save(db, world, 'again')
    lots = db.execute('SELECT count(*) FROM lot').fetchone()[0]
    assert save(db, world, 'again') == event
    assert db.execute('SELECT count(*) FROM lot').fetchone()[0] == lots


def test_the_page_offers_the_places_and_the_currency(world, coll, client):
    assert inventory.options(coll.db)['places'] == [dict(id=world.shop, name='Shop')]
    assert inventory.options(coll.db)['currency'] == display_currency(coll.db)
    html = client.get('/workbench/part-to-inventory').get_data(as_text=True)
    assert f'data-value="{world.shop}" data-name="Shop"' in html and 'data-currency="' in html and 'data-currency=""' not in html


@pytest.mark.parametrize('new_lot', [dict(price='abc', currency='EUR'), dict(date='yesterday'), dict(place_id='nope'), dict(storage_id='nope'), dict(note='n' * 2001)])
def test_a_refused_field_of_the_new_lot_has_its_own_words(world, coll, new_lot):
    """The save route shows a NewLotError as it is; any other ValueError stays behind the general sentence."""
    with pytest.raises(inventory.NewLotError) as refused:
        save(coll.db, world, 'words', **new_lot)
    assert str(refused.value)


def test_the_page_is_told_which_field_is_wrong(world, coll, app4, client):
    body = dict(csrf_token=csrf(client), pieces=[proposal(app4, client, world, coll)], destination='lot', new_lot=dict(name='Lot A', price='abc', currency='EUR'))
    refused = client.post('/workbench/part-to-inventory/save', json=body)
    assert refused.status_code == 400 and 'price' in refused.json['error'].lower() and 'Could not add this batch' not in refused.json['error']
