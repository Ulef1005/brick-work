"""#42: what Part Spotter's review step can infer. The colours the catalogue knows a part in (one is preselected) with what is owned of each,
where the same part, colour and condition already sits as loose stock, a piece with its own condition and storage or saved "into" one of those
rows, the refusal of a row that changed, and the JSON lookup. Invented data on the fixture world of `tests/app4.py`."""
import json
import sqlite3

import pytest

from brickwork.core import part_inventory as inventory
from tests.app4 import STAMP, app4, client, coll, csrf, elements, pair, read, table_digest, world  # noqa: F401 (fixtures)
from tests.test_bw_part_inventory import proposal


def piece(world, n, **chosen):
    return dict(id=f'piece-{n}', candidates=[dict(item_id=world.brick, score=.9)], chosen=dict(dict(item_id=world.brick, color_id=world.red, quantity=1), **chosen))


def row(db, stock_id, columns='quantity, archived_at, updated_at'):
    return tuple(db.execute(f'SELECT {columns} FROM stock WHERE id=?', (stock_id,)).fetchone())


def filed(db, event):
    return [c['id'] for c in json.loads(db.execute('SELECT new_value FROM event WHERE id=?', (event,)).fetchone()[0])['stock']]


def test_known_colours_come_from_the_catalogue_and_what_is_held(world, coll):
    db = coll.db
    plate = inventory.known_colours(db, world.plate)                              # 3023: white and red in the set inventory
    assert {c['color_id'] for c in plate['colours']} == {world.white, world.red} and plate['single'] is None and plate['known']
    brick = inventory.known_colours(db, world.brick)                              # 3001: only red anywhere
    assert [c['color_id'] for c in brick['colours']] == [world.red] and brick['single'] == world.red


def test_an_element_id_adds_its_colour(world, coll, pair):
    elements(pair, coll, ('3001', '15', '300101'))
    assert {c['color_id'] for c in inventory.known_colours(coll.db, world.brick)['colours']} == {world.red, world.white}


def test_a_part_with_no_known_colour_says_so(world, coll):
    local = inventory.known_colours(coll.db, world.local_part)                    # held in red, unknown to the catalogue
    assert [c['color_id'] for c in local['colours']] == [world.red] and local['single'] is None
    assert inventory.known_colours(coll.db, world.mystery) == dict(colours=[], single=None, known=False)


def test_existing_rows_list_the_same_condition_most_first_and_count_the_others(world, coll):
    found = inventory.existing_rows(coll.db, world.brick, world.red, 'U')
    assert [r['stock_id'] for r in found['rows']] == [world.stock_brick] and found['total'] == 3
    assert found['rows'][0]['storage'] == 'Shelf A' and found['rows'][0]['lot'] == 'Bag' and found['rows'][0]['condition'] == 'used'
    assert found['other_conditions'] == {'new': 2}
    assert inventory.existing_rows(coll.db, world.plate, world.red, 'used') == dict(rows=[], total=0, other_conditions={})
    with pytest.raises(ValueError):
        inventory.existing_rows(coll.db, world.brick, world.red, 'mint')


def test_a_piece_saved_into_an_owned_row_merges_there_and_undo_takes_it_back(world, coll):
    db = coll.db
    event = inventory.save(db, [piece(world, 1, into=world.stock_brick)], batch='into', condition='used', keep_photos=False)
    assert row(db, world.stock_brick, 'quantity') == (4,)
    assert filed(db, event) == [world.stock_brick]
    inventory.undo(db, event)
    assert row(db, world.stock_brick, 'quantity') == (3,)


def test_into_a_row_of_another_condition_or_part_is_refused(world, coll):
    db = coll.db
    for into in (world.stock_brick_new, world.stock_plate, 'nope'):
        with pytest.raises(inventory.StaleTarget, match='That stock changed'):
            inventory.save(db, [piece(world, 2, into=into)], batch='bad-' + into, condition='used', keep_photos=False)


def test_the_lookup_answers_the_colours_and_with_a_colour_the_rows(world, client):
    answer = client.get(f'/workbench/part-to-inventory/lookup?item_id={world.brick}')
    assert answer.headers['Cache-Control'] == 'no-store'
    body = answer.get_json()
    assert body['colours']['single'] == world.red and 'existing' not in body
    body = client.get(f'/workbench/part-to-inventory/lookup?item_id={world.brick}&colour={world.red}&condition=N').get_json()
    assert [r['stock_id'] for r in body['existing']['rows']] == [world.stock_brick_new] and body['existing']['other_conditions'] == {'used': 3}
    assert client.get('/workbench/part-to-inventory/lookup?item_id=x').status_code == 400


def test_owned_counts_each_colour_and_keeps_the_rows(world, coll, pair):
    elements(pair, coll, ('3001', '15', '300101'))
    colours = {c['color_id']: c for c in inventory.known_colours(coll.db, world.brick)['colours']}
    assert colours[world.red]['owned'] == 5 and colours[world.white]['owned'] == 0 and colours[world.white]['rows'] == []
    assert [(r['stock_id'], r['condition'], r['storage']) for r in colours[world.red]['rows']] == [(world.stock_brick, 'used', 'Shelf A'), (world.stock_brick_new, 'new', None)]
    coll.sql('UPDATE stock SET archived_at=? WHERE id=?', (STAMP, world.stock_plate))
    plate = inventory.known_colours(coll.db, world.plate)['colours']
    assert len(plate) == 2 and all(c['owned'] == 0 and c['rows'] == [] for c in plate)


def test_a_second_catalogue_colour_prevents_the_choice(world, coll, pair):
    assert inventory.known_colours(coll.db, world.brick)['single'] == world.red
    elements(pair, coll, ('3001', '15', '300101'))
    assert inventory.known_colours(coll.db, world.brick)['single'] is None


def test_an_owned_colour_the_catalogue_does_not_know_prevents_the_choice_but_a_wished_one_does_not(world, coll):
    db = coll.db
    coll.add_wish(world.brick, colour=world.white)
    wished = inventory.known_colours(db, world.brick)
    assert wished['single'] == world.red and [c['color_id'] for c in wished['colours']] == [world.red]
    coll.sql('UPDATE copy_part SET color_id=? WHERE copy_id=? AND item_id=?', (world.white, world.copy_a, world.brick))        # only inside a set
    assert inventory.known_colours(db, world.brick)['single'] is None
    coll.sql('UPDATE copy SET archived_at=? WHERE id=?', (STAMP, world.copy_a))
    assert inventory.known_colours(db, world.brick)['single'] == world.red
    coll.add_stock('part', world.brick, colour=world.white)
    assert inventory.known_colours(db, world.brick)['single'] is None


def test_a_catalogue_colour_the_collection_has_not_projected_still_counts(world, coll, pair):
    with sqlite3.connect(pair.parent / 'catalogue.db') as catalogue:
        catalogue.execute('''INSERT INTO color(id,name,rgb,is_trans,born_provider,born_key,build_id)
                             VALUES(999999,'Syn Teal','008080',0,'rebrickable','999999',(SELECT min(id) FROM build))''')
        catalogue.execute("INSERT INTO element(element_id,item_id,color_id) VALUES('999999',?,999999)", (world.brick,))
    assert not coll.db.execute('SELECT 1 FROM main.color WHERE id=999999').fetchone()
    found = inventory.known_colours(coll.db, world.brick)
    teal = next(c for c in found['colours'] if c['color_id'] == 999999)
    assert (teal['name'], teal['rgb'], teal['owned']) == ('Syn Teal', '008080', 0) and found['single'] is None


def test_each_colour_says_whether_the_catalogue_knows_it_and_whether_it_is_transparent(world, coll, pair):
    with sqlite3.connect(pair.parent / 'catalogue.db') as catalogue:
        catalogue.execute('''INSERT INTO color(id,name,rgb,is_trans,born_provider,born_key,build_id)
                             VALUES(999998,'Syn Clear','FFFFFF',1,'rebrickable','999998',(SELECT min(id) FROM build))''')
        catalogue.execute("INSERT INTO element(element_id,item_id,color_id) VALUES('999998',?,999998)", (world.brick,))
    coll.add_stock('part', world.brick, colour=world.white)                       # only owned
    found = {c['color_id']: (c['in_catalogue'], c['is_trans']) for c in inventory.known_colours(coll.db, world.brick)['colours']}
    assert found == {world.red: (True, False), world.white: (False, False), 999998: (True, True)}


def test_offered_colours_leave_out_the_two_that_are_no_colour(world, coll, pair):
    with sqlite3.connect(pair.parent / 'catalogue.db') as catalogue:
        catalogue.executemany('INSERT INTO element(element_id,item_id,color_id) VALUES(?,?,?)',
                              [('900001', world.brick, 1), ('900002', world.brick, 2)])
    assert {c['color_id'] for c in inventory.known_colours(coll.db, world.brick)['colours']} == {1, 2, world.red}
    assert [c['color_id'] for c in inventory.offered_colours(coll.db, world.brick)] == [world.red]
    assert inventory.offered_colours(coll.db, world.mystery) == []


def test_one_batch_files_each_piece_where_it_says_and_one_undo_restores_everything(world, coll):
    db = coll.db
    box = coll.storage('Box B')
    old = [row(db, world.stock_brick), row(db, world.stock_brick_new)]
    pieces = [piece(world, 1, into=world.stock_brick), piece(world, 2, condition='N', storage_id=world.shelf), piece(world, 3)]
    event = inventory.save(db, pieces, batch='three', condition='used', storage_id=box, keep_photos=False)
    into, own, batch = filed(db, event)
    columns = 'quantity, condition, storage_id, lot_id'
    assert into == world.stock_brick and row(db, into, columns) == (4, 'used', world.shelf, world.bag)
    assert row(db, own, columns) == (1, 'new', world.shelf, None)
    assert row(db, batch, columns) == (1, 'used', box, None)
    assert db.execute("SELECT count(*) FROM event WHERE entity_kind='part_inventory' AND field='receipt'").fetchone()[0] == 1
    inventory.undo(db, event)
    assert [row(db, world.stock_brick), row(db, world.stock_brick_new)] == old
    assert row(db, own, 'archived_at')[0] and row(db, batch, 'archived_at')[0]


def test_a_piece_can_say_no_storage_and_unknown_choices_refuse(world, coll):
    db = coll.db
    event = inventory.save(db, [piece(world, 1, storage_id=None)], batch='none', storage_id=world.shelf, keep_photos=False)
    assert row(db, filed(db, event)[0], 'storage_id') == (None,)
    for n, chosen in enumerate((dict(storage_id='nope'), dict(condition='mint'))):
        with pytest.raises(ValueError):
            inventory.save(db, [piece(world, 2, **chosen)], batch=f'bad-{n}', keep_photos=False)
    with pytest.raises(ValueError, match='Choose used or new'):
        inventory.save(db, [piece(world, 2, condition='mint')], batch='bad-condition', keep_photos=False)
    with pytest.raises(ValueError):
        inventory.save(db, [piece(world, 2)], batch='bad-storage', storage_id='nope', keep_photos=False)


def test_a_stale_target_refuses_the_whole_batch_and_names_the_row(world, coll):
    db = coll.db
    white_brick = coll.add_stock('part', world.brick, colour=world.white)
    coll.sql('UPDATE stock SET archived_at=? WHERE id=?', (STAMP, world.stock_brick))
    before = table_digest(db, skip=())
    cases = ((world.stock_brick, 'in Red, Shelf A'), ('nope', 'row nope'), (world.stock_plate, 'in White'), (white_brick, 'in White'))
    for into, words in cases:
        with pytest.raises(inventory.StaleTarget) as refused:
            inventory.save(db, [piece(world, 1), piece(world, 2, into=into)], batch='stale-' + into, keep_photos=False)
        assert words in str(refused.value) and str(refused.value).startswith('That stock changed · ')
        assert (refused.value.stock_id, refused.value.piece) == (into, 'piece-2')
        assert table_digest(db, skip=()) == before


def test_a_retry_returns_the_first_receipt_after_the_target_was_archived(world, coll):
    db = coll.db
    pieces = [piece(world, 1, into=world.stock_brick)]
    event = inventory.save(db, pieces, batch='again', keep_photos=False)
    coll.sql('UPDATE stock SET archived_at=? WHERE id=?', (STAMP, world.stock_brick))
    assert inventory.save(db, pieces, batch='again', keep_photos=False) == event


def test_the_web_save_answers_a_stale_target_with_the_row(world, coll, app4, client):
    token = csrf(client)
    sent = proposal(app4, client, world, coll)
    sent['chosen']['into'] = world.stock_brick
    coll.sql('UPDATE stock SET archived_at=? WHERE id=?', (STAMP, world.stock_brick))
    answer = client.post('/workbench/part-to-inventory/save', json=dict(csrf_token=token, pieces=[sent], keep_photos=False))
    assert answer.status_code == 400
    assert answer.json['stale'] == dict(stock_id=world.stock_brick, piece='piece-1') and 'in Red, Shelf A' in answer.json['error']


def test_a_target_keeps_its_own_storage_and_ids_of_another_type_are_refused(world, coll):
    db = coll.db
    event = inventory.save(db, [piece(world, 1, into=world.stock_brick, storage_id=world.shelf), piece(world, 2, into='')], batch='own', keep_photos=False)
    assert filed(db, event)[0] == world.stock_brick != filed(db, event)[1]
    before = table_digest(db, skip=())
    with pytest.raises(inventory.StaleTarget):
        inventory.save(db, [piece(world, 3, into=world.stock_brick, storage_id=None)], batch='moved', keep_photos=False)
    for n, chosen in enumerate((dict(storage_id=10**20), dict(storage_id={}), dict(storage_id=False), dict(into={}), dict(into=world.stock_brick, storage_id=[]))):
        with pytest.raises(ValueError, match='Choose an available row'):
            inventory.save(db, [piece(world, 3, **chosen)], batch=f'type-{n}', keep_photos=False)
    assert table_digest(db, skip=()) == before


def test_the_web_save_puts_a_batch_into_its_storage(world, coll, app4, client):
    token = csrf(client)
    sent = proposal(app4, client, world, coll)
    refused = client.post('/workbench/part-to-inventory/save', json=dict(csrf_token=token, pieces=[sent], keep_photos=False, storage_id=10**20))
    assert refused.status_code == 400
    answer = client.post('/workbench/part-to-inventory/save', json=dict(csrf_token=token, pieces=[sent], keep_photos=False, storage_id=world.shelf))
    assert answer.status_code == 200
    assert row(coll.db, filed(coll.db, answer.json['event'])[0], 'storage_id') == (world.shelf,)


def test_a_colour_inside_a_loose_figure_prevents_the_choice(world, coll):
    db = coll.db
    figure = db.execute("SELECT id FROM stock WHERE kind='minifigure' AND archived_at IS NULL").fetchone()[0]
    coll.sql('INSERT INTO stock_part(stock_id,item_id,color_id,is_spare,quantity) VALUES(?,?,?,0,1)', (figure, world.brick, world.white))
    found = inventory.known_colours(db, world.brick)
    assert found['single'] is None and {c['color_id']: c['owned'] for c in found['colours']}[world.white] == 0
