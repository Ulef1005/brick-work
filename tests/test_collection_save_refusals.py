"""What `collection.save` and the Undo of a collection receipt refuse, in their exact words, and which refusal comes first when an
edit has two faults. A refused save writes nothing. Invented data, on the fixture world of `tests.app4`."""
import pytest

from brickwork.core import collection, wishlists
from brickwork.core.errors import Conflict
from tests.app4 import app4, client, coll, pair, world  # noqa: F401 (fixtures)

TABLES = ('copy', 'stock', 'wish', 'lot', 'wishlist', 'flag', 'copy_flag', 'stock_flag', 'wish_flag', 'event')


def state(db):
    return {t: [tuple(r) for r in db.execute(f'SELECT * FROM {t} ORDER BY 1,2')] for t in TABLES}


# (entity, the ids as names of the world, the edit, the refusal)
REFUSALS = [
    ('nothing', ['copy_a'], {'note': 'x'}, 'Choose collection instances'),
    ('copy', [], {'note': 'x'}, 'Choose collection instances'),
    ('copy', ['copy_a', 'copy_a'], {'note': 'x'}, 'Choose collection instances'),
    ('copy', ['copy_a'], 'note', 'Choose fields to save'),
    ('copy', ['copy_a'], {}, 'Choose a change to save'),
    ('copy', ['copy_a'], {'unknown': 1}, 'Choose a change to save'),
    ('copy', ['no-such-copy'], {'note': 'x'}, 'Instance is unavailable'),
    ('copy', ['copy_a'], {'condition': 'broken'}, 'Choose a condition'),
    ('stock', ['stock_brick'], {'condition': 'any'}, 'Choose a condition'),
    ('lot', ['bag'], {'condition': 'used'}, 'Choose a change to save'),
    ('copy', ['copy_a'], {'completeness': 'half'}, 'Choose completeness and its source'),
    ('copy', ['copy_a'], {'completeness_source': 'guessed'}, 'Choose completeness and its source'),
    ('copy', ['copy_a'], {'storage_id': 'no-such'}, 'Choose an active storage'),
    ('copy', ['copy_a'], {'place_id': 'no-such'}, 'Choose an active place'),
    ('stock', ['stock_brick'], {'lot_id': 'no-such'}, 'Choose an active lot'),
    ('wish', ['wish_part'], {'qty_filled_manual': 'two'}, 'Enter how many you have as a whole number'),
    ('wish', ['wish_part'], {'qty_filled_manual': -1}, 'Enter how many you have as a whole number'),
    ('wish', ['wish_part'], {'qty_filled_manual': 100000}, 'Enter how many you have as a whole number'),
    ('copy', ['copy_a'], {'rating': 6}, 'Choose a rating from 1 to 5'),
    ('copy', ['copy_a'], {'rating': '3'}, 'Choose a rating from 1 to 5'),
    ('wish', ['wish_part'], {'priority': 0}, 'Choose a priority from 1 to 999'),
    ('wish', ['wish_part'], {'priority': '5'}, 'Choose a priority from 1 to 999'),
    ('copy', ['copy_a'], {'purchase_date': 'yesterday'}, 'Enter a valid purchase date'),
    ('copy', ['copy_b'], {'purchase_currency': 'EUR'}, 'Enter a price before its currency'),
    ('copy', ['copy_a'], {'purchase_currency': ''}, 'Enter a price or clear the currency'),
    ('wish', ['wish_part'], {'max_price': '', 'max_price_currency': 'EUR'}, 'Enter a max price or clear the currency'),
    ('wish', ['wish_part'], {'max_price_boxed': '5'}, 'Only set wishes have a max price with box'),
    ('wish', ['wish_part'], {'color_id': ''}, 'Choose a colour'),
    ('wish', ['wish_part'], {'color_id': 987654321}, 'Choose a colour'),
    ('wish', ['wish_set'], {'color_id': 'red'}, 'Only part wishes have a colour'),
    ('wish', ['wish_part'], {'wishlist_id': ''}, 'Choose a wishlist'),
    ('wish', ['wish_part'], {'wishlist_id': 'no-such'}, 'Choose an active wishlist'),
    ('wish', ['wish_part'], {'list_id': ''}, 'Choose a wishlist'),
    ('lot', ['bag'], {'name': ''}, 'Name the lot'),
    ('lot', ['bag'], {'name': 'n' * 201}, 'Name the lot'),
    ('copy', ['copy_a', 'copy_b'], {'flags': []}, 'Edit flags on one instance'),
    ('lot', ['bag'], {'flags': []}, 'Edit flags on one instance'),
    ('copy', ['copy_a'], {'flags': 'collection'}, 'Edit flags on one instance'),
    ('copy', ['copy_a'], {'flags': ['no-such-flag']}, 'Unknown flag'),
    ('copy', ['copy_a', 'copy_b'], {'completeness': 'complete'}, 'Edit completeness on one copy'),
    # two faults: the one named first in the save wins
    ('copy', ['copy_a'], {'condition': 'broken', 'rating': 6}, 'Choose a condition'),
    ('copy', ['no-such-copy'], {'condition': 'broken'}, 'Instance is unavailable'),
    ('copy', ['copy_a'], {'completeness': 'half', 'storage_id': 'no-such'}, 'Choose completeness and its source'),
    ('copy', ['copy_a'], {'storage_id': 'no-such', 'rating': 6}, 'Choose an active storage'),
    ('copy', ['copy_a'], {'rating': 6, 'purchase_date': 'yesterday'}, 'Choose a rating from 1 to 5'),
    ('copy', ['copy_a'], {'purchase_date': 'yesterday', 'purchase_currency': ''}, 'Enter a valid purchase date'),
    ('wish', ['wish_part'], {'qty_filled_manual': 'two', 'priority': 0}, 'Enter how many you have as a whole number'),
    ('wish', ['wish_part'], {'priority': 0, 'max_price_boxed': '5'}, 'Choose a priority from 1 to 999'),
    ('wish', ['wish_part'], {'max_price': '', 'max_price_currency': 'EUR', 'wishlist_id': ''}, 'Enter a max price or clear the currency'),
    ('wish', ['wish_part'], {'color_id': '', 'wishlist_id': ''}, 'Choose a colour'),
    ('copy', ['copy_a', 'copy_b'], {'condition': 'broken', 'flags': []}, 'Choose a condition'),
    ('copy', ['copy_a', 'copy_b'], {'flags': [], 'completeness': 'complete'}, 'Edit flags on one instance'),
    ('lot', ['bag'], {'name': '', 'flags': []}, 'Name the lot'),
]


@pytest.mark.parametrize('entity,names,data,message', REFUSALS, ids=[f'{i:02d}-{r[3][:28]}' for i, r in enumerate(REFUSALS)])
def test_a_save_is_refused_in_these_words_and_writes_nothing(world, coll, entity, names, data, message):
    db = coll.db
    ids = [getattr(world, n, n) for n in names]
    if isinstance(data, dict) and data.get('color_id') == 'red':
        data = dict(data, color_id=world.red)
    before = state(db)
    with pytest.raises(ValueError) as refused:
        collection.save(db, entity, ids, data)
    assert str(refused.value) == message and type(refused.value) is ValueError
    assert state(db) == before


def test_wishes_that_would_repeat_an_item_and_colour_are_a_conflict(world, coll):
    db, w = coll.db, world
    other = wishlists.save(db, None, dict(name='Second list'))
    second = db.execute("SELECT id FROM wishlist WHERE name='Second list'").fetchone()[0]
    twin = coll.add_wish(w.plate, colour=w.white, wishlist=second)
    before = state(db)
    with pytest.raises(Conflict) as refused:                                  # both selected rows would hold the same key
        collection.save(db, 'wish', [w.wish_part, twin], dict(wishlist_id=second))
    assert str(refused.value) == 'Selected wishes repeat an item and colour'
    with pytest.raises(Conflict) as refused:                                  # the moved row would meet a live one
        collection.save(db, 'wish', [w.wish_part], dict(wishlist_id=second))
    assert str(refused.value) == 'Another live wish for this item and colour exists · archive or edit it first'
    assert state(db) == before and other is not None


def test_an_unavailable_instance_is_refused_before_any_edit_is_read(world, coll):
    db, w = coll.db, world
    collection.save(db, 'copy', [w.copy_b], {}, archive=True)
    with pytest.raises(ValueError, match='^Instance is unavailable$'):
        collection.save(db, 'copy', [w.copy_b], dict(condition='broken', rating=6))


def last_event(db):
    return db.execute('SELECT max(id) FROM event').fetchone()[0]


def test_undo_refuses_a_receipt_whose_rows_changed_since(world, coll):
    db, w = coll.db, world
    first = collection.save(db, 'copy', [w.copy_a], dict(note='one'))
    collection.save(db, 'copy', [w.copy_a], dict(note='two'))
    before = state(db)
    with pytest.raises(ValueError) as refused:
        collection.undo(db, first)
    assert str(refused.value) == 'Item changed · undo the later save first' and state(db) == before


def test_undo_refuses_a_created_wishlist_that_holds_wishes(world, coll):
    db, w = coll.db, world
    wishlists.save(db, None, dict(name='Second list'))
    created = last_event(db)
    second = db.execute("SELECT id FROM wishlist WHERE name='Second list'").fetchone()[0]
    coll.add_wish(w.brick, colour=w.red, wishlist=second)
    before = state(db)
    with pytest.raises(ValueError) as refused:
        collection.undo(db, created)
    assert str(refused.value) == 'Wishlist changed · undo its wishes first' and state(db) == before


def test_undo_refuses_to_put_a_wish_back_on_an_archived_wishlist(world, coll):
    db, w = coll.db, world
    wishlists.save(db, None, dict(name='Second list'))
    second = db.execute("SELECT id FROM wishlist WHERE name='Second list'").fetchone()[0]
    wish = coll.add_wish(w.brick, colour=w.red, wishlist=second)
    moved = collection.save(db, 'wish', [wish], dict(wishlist_id='default'))
    coll.sql("UPDATE wishlist SET archived_at='2026-01-01T00:00:00.000Z' WHERE id=?", (second,))
    before = state(db)
    with pytest.raises(ValueError) as refused:
        collection.undo(db, moved)
    assert str(refused.value) == 'Restore the destination wishlist before Undo' and state(db) == before
