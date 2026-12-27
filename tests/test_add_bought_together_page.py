"""The Add routes take one purchase for a batch (`bought`) and the Add page offers its choices (issue #1952)."""
import pytest
from markupsafe import escape

from brickwork.core.currency import display_currency
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401 (fixtures)
from tests.test_bw_add_lot_parts import confirm_items, csrf, review, undo  # noqa: F401 (fixtures)

COLUMNS = ('purchase_price', 'purchase_currency', 'purchase_date', 'place_id', 'storage_id')


def confirm(client, csrf, proposal, items, bought):
    return client.post('/manage/add/confirm', json=dict(csrf_token=csrf, token=proposal['token'], items=items, bought=bought))


def currency_of(read):
    with read() as db:
        return display_currency(db)


def row_of(read, table, identifier):
    with read() as db:
        return dict(db.execute(f'SELECT * FROM {table} WHERE id=?', (identifier,)).fetchone())


def written(read):
    with read() as db:
        return {t: db.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in ('lot', 'stock', 'copy')}


def two_parts(world, client, csrf):
    proposal = review(client, csrf, '3001 x4\n3023 x1', type='part', where='loose').json
    items = [{**item, 'color_id': world.red, 'condition': 'used', 'decision': 'another'} for item in proposal['items']]
    return proposal, items


def sets(client, csrf, quantity=3, where='owned'):
    proposal = review(client, csrf, '1000-1', type='set', where=where).json
    return proposal, [{**proposal['items'][0], 'quantity': quantity, 'decision': 'another'}]


def new_lot(world, **more):
    return dict(dict(lot='new', name='Box of bricks', price='12.00', date='2026-12-01', place_id=world.shop, storage_id=world.shelf), **more)


def stock_lots(read, result):
    return [row_of(read, 'stock', r['stock'])['lot_id'] for r in result.json['receipts']]


def test_a_new_lot_takes_the_loose_rows_and_the_purchase(world, client, csrf, read):
    proposal, items = two_parts(world, client, csrf)
    result = confirm(client, csrf, proposal, items, new_lot(world, currency='XYZ', nonsense=1))
    assert result.status_code == 200
    lots = stock_lots(read, result)
    assert len(lots) == 2 and lots[0] is not None and lots[0] == lots[1]
    lot = row_of(read, 'lot', lots[0])
    assert lot['name'] == 'Box of bricks'
    assert [lot[k] for k in COLUMNS] == ['12.00', currency_of(read), '2026-12-01', world.shop, world.shelf]


def test_an_existing_lot_takes_the_stock_and_stays_as_it_is(world, client, csrf, coll, read):
    lot_id = coll.lot('Flea market bag')
    before = row_of(read, 'lot', lot_id)
    proposal, items = two_parts(world, client, csrf)
    result = confirm(client, csrf, proposal, items, dict(lot=lot_id))
    assert result.status_code == 200
    assert stock_lots(read, result) == [lot_id, lot_id]
    assert row_of(read, 'lot', lot_id) == before


def test_set_copies_share_the_price_without_a_lot(world, client, csrf, read):
    before = written(read)
    proposal, items = sets(client, csrf)
    bought = dict(price='50.00', date='2026-12-01', place_id=world.shop, storage_id=world.shelf)
    result = confirm(client, csrf, proposal, items, bought)
    assert result.status_code == 200
    copies = [row_of(read, 'copy', c) for r in result.json['receipts'] for c in r['copies']]
    assert sorted((c['purchase_price'] for c in copies), reverse=True) == ['16.67', '16.67', '16.66']
    for copy in copies:
        assert [copy[k] for k in COLUMNS[1:]] == [currency_of(read), '2026-12-01', world.shop, world.shelf]
    assert written(read)['lot'] == before['lot']


def test_undo_of_the_batch_archives_the_new_lot(world, client, csrf, read):
    proposal, items = two_parts(world, client, csrf)
    result = confirm(client, csrf, proposal, items, new_lot(world))
    lot_id = stock_lots(read, result)[0]
    assert undo(client, csrf, result.json['batch']).status_code == 200
    assert row_of(read, 'lot', lot_id)['archived_at'] is not None


@pytest.mark.parametrize('case, message', [
    ('no name', None),
    ('wishlist', 'A wish is not bought yet · leave out the purchase details'),
    ('mix', 'Sets cannot be bought together with other items · add them separately'),
    ('too small', 'The price is too small to split over these sets · check the price'),
    ('text', 'Choose what the batch was bought as'),
])
def test_refusals_of_the_core_come_back_and_write_nothing(world, client, csrf, read, case, message):
    if case == 'no name':
        proposal, items = two_parts(world, client, csrf)
        bought = new_lot(world, name='')
    elif case == 'wishlist':
        proposal, items = sets(client, csrf, 1, 'wishlist')
        bought = dict(price='5.00')
    elif case == 'mix':
        proposal = review(client, csrf, mode='search', type='set', where='owned',
                          items=[dict(kind='set', number='1000-1', quantity=1),
                                 dict(kind='part', number='3001', color_id=world.red, quantity=1)]).json
        items = [{**item, 'decision': 'another', **({'color_id': world.red} if item['kind'] == 'part' else {})} for item in proposal['items']]
        assert sorted(item['kind'] for item in items) == ['part', 'set']
        bought = dict(price='5.00')
    elif case == 'too small':
        proposal, items = sets(client, csrf)
        bought = dict(price='0.01')
    else:
        proposal, items = two_parts(world, client, csrf)
        bought = 'x'
    before = written(read)
    result = confirm(client, csrf, proposal, items, bought)
    assert result.status_code == 400
    assert result.json['error']
    if message:
        assert result.json['error'] == message
    assert written(read) == before


def test_the_same_token_saves_after_a_refusal(world, client, csrf, read):
    proposal, items = two_parts(world, client, csrf)
    assert confirm(client, csrf, proposal, items, new_lot(world, name='')).status_code == 400
    result = confirm(client, csrf, proposal, items, new_lot(world))
    assert result.status_code == 200
    assert row_of(read, 'lot', stock_lots(read, result)[0])['name'] == 'Box of bricks'


def test_without_bought_each_row_keeps_its_lot(world, client, csrf, coll, read):
    lot_id = coll.lot('Sort tray')
    proposal, items = two_parts(world, client, csrf)
    items[0]['lot_id'] = lot_id
    result = confirm_items(client, csrf, proposal, items)
    assert result.status_code == 200
    assert stock_lots(read, result) == [lot_id, None]


def test_the_page_offers_only_active_choices(world, client, coll, read):
    gone = coll.lot('Gone lot')

    def option(table, identifier):
        return f'<option value="{identifier}">{escape(row_of(read, table, identifier)["name"])}</option>'

    offered = [option('lot', gone), option('place', world.shop), option('storage', world.shelf)]
    page = client.get('/manage/add').get_data(as_text=True)
    assert 'data-bought hidden' in page
    assert f'data-currency="{currency_of(read)}"' in page
    assert all(text in page for text in offered)

    for table, identifier in (('lot', gone), ('place', world.shop), ('storage', world.shelf)):
        coll.db.execute(f"UPDATE {table} SET archived_at='2026-01-01T00:00:00Z' WHERE id=?", (identifier,))
    coll.db.commit()
    page = client.get('/manage/add').get_data(as_text=True)
    assert not any(text in page for text in offered)
