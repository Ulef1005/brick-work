"""#1293: Edit set can take a pin off a set copy (also one without part lines), the kind move to stock names that way out, and the move
warns when it drops the "Checked on Rebrickable" label; Undo brings it back. Invented data."""
from bs4 import BeautifulSoup
import pytest

from brickwork.core import collection
from brickwork.store4 import merge as moves
from brickwork.store4.errors import MergeRefused
from tests.app4 import STAMP, app4, client, coll, csrf, pair, post, table_digest, world  # noqa: F401 (fixtures)


def bare_copy(coll, world, cid, born_key, **columns):
    """A set copy with no part lines (as an own-file import can make), with the given columns."""
    item = coll.local('set', 'A promo ' + cid, born_key=born_key)
    names = ','.join(columns)
    marks = ','.join('?' * len(columns))
    coll.sql(f"INSERT INTO copy(id,item_id,inventory_source,condition,storage_id,created_at,updated_at{',' + names if names else ''}) "
             f"VALUES(?,?,'none','used',?,?,?{',' + marks if marks else ''})", (cid, item, world.shelf, STAMP, STAMP, *columns.values()))
    return item


def edit_sheet(client, item, cid):
    page = BeautifulSoup(client.get(f'/collection/item/{item}?copy={cid}').data, 'html.parser')
    return page.select_one('dialog#bc-edit')


def test_a_pinned_copy_without_lines_is_unpinned_in_edit_set_and_then_moves(client, coll, world):
    item = bare_copy(coll, world, 'pinned-copy', 'promo-pinned', pinned=1)
    with pytest.raises(MergeRefused, match='clear the pin first · Edit set has Unpin for the pin$'):
        moves.move_kind(coll.db, item, 'gear', via='app')
    sheet = edit_sheet(client, item, 'pinned-copy')
    switch = sheet.select_one('[data-bc-unpin] input[type=checkbox][name=pinned]')
    assert switch and switch['value'] == '0' and 'Unpin' in sheet.select_one('[data-bc-unpin]').get_text()
    token = csrf(client)
    answer = post(client, token, 'save', entity='copy', ids=['pinned-copy'], values=dict(pinned='0'))
    assert answer.status_code == 200, answer.get_data(as_text=True)
    assert coll.db.execute("SELECT pinned FROM copy WHERE id='pinned-copy'").fetchone()[0] == 0
    assert edit_sheet(client, item, 'pinned-copy').select_one('[data-bc-unpin]') is None             # nothing to unpin any more
    moves.move_kind(coll.db, item, 'gear', via='app')
    assert coll.db.execute('SELECT count(*) FROM stock WHERE item_id=?', (item,)).fetchone()[0] == 1


def test_the_unpin_is_a_receipt_that_undo_takes_back(client, coll, world):
    bare_copy(coll, world, 'pin-undo', 'promo-pin-undo', pinned=1)
    token = csrf(client)
    answer = post(client, token, 'save', entity='copy', ids=['pin-undo'], values=dict(pinned='0'))
    assert answer.status_code == 200, answer.get_data(as_text=True)
    assert coll.db.execute("SELECT pinned FROM copy WHERE id='pin-undo'").fetchone()[0] == 0
    assert post(client, token, 'undo', event_id=answer.json['event_id']).status_code == 200
    assert coll.db.execute("SELECT pinned FROM copy WHERE id='pin-undo'").fetchone()[0] == 1


def test_edit_set_keeps_a_pin_it_was_not_asked_to_take_off_and_never_sets_one(coll, world):
    bare_copy(coll, world, 'kept-pin', 'promo-kept', pinned=1)
    collection.save(coll.db, 'copy', ['kept-pin'], dict(pinned='1', note='kept'))
    assert tuple(coll.db.execute("SELECT pinned,note FROM copy WHERE id='kept-pin'").fetchone()) == (1, 'kept')
    collection.save(coll.db, 'copy', [world.copy_b], dict(pinned='1', note='never pinned here'))         # a pin is set on Planning only
    assert coll.db.execute('SELECT pinned FROM copy WHERE id=?', (world.copy_b,)).fetchone()[0] == 0
    with pytest.raises(ValueError, match='^Choose pinned or unpinned$'):
        collection.save(coll.db, 'copy', [world.copy_b], dict(pinned='yes'))
    with pytest.raises(ValueError, match='^Choose a change to save$'):                              # the pin left as it is is no change
        collection.save(coll.db, 'copy', ['kept-pin'], dict(pinned='1'))
    collection.save(coll.db, 'copy', ['kept-pin'], dict(pinned='', note='blank pin'))                # an empty answer never clears it
    assert coll.db.execute("SELECT pinned FROM copy WHERE id='kept-pin'").fetchone()[0] == 1


def test_a_sheet_opened_before_the_pin_went_elsewhere_still_saves_its_note(client, coll, world):
    bare_copy(coll, world, 'stale-pin', 'promo-stale', pinned=1)
    coll.sql("UPDATE copy SET pinned=0 WHERE id='stale-pin'")                                       # unpinned on Planning meanwhile
    token = csrf(client)
    # what bw-collection.js sends for the sheet: Object.fromEntries(new FormData(form)) keeps the last `pinned`, the hidden '1' when the
    # Unpin switch is off, the switch's '0' when it is on
    answer = post(client, token, 'save', entity='copy', ids=['stale-pin'], values=dict(pinned='1', note='saved anyway'))
    assert answer.status_code == 200, answer.get_data(as_text=True)
    assert tuple(coll.db.execute("SELECT pinned,note FROM copy WHERE id='stale-pin'").fetchone()) == (0, 'saved anyway')


def test_an_unpinned_copy_shows_no_unpin(client, coll, world):
    assert edit_sheet(client, world.keep, world.copy_a).select_one('[data-bc-unpin]') is None


def test_a_move_to_stock_warns_when_it_drops_the_rebrickable_check_and_undo_restores_it(coll, world):
    db = coll.db
    item = bare_copy(coll, world, 'checked-copy', 'promo-checked', checked_by='rebrickable')
    before = table_digest(db)
    moved = moves.move_kind(db, item, 'gear', via='app')
    assert moved.get('warnings') == ['The Rebrickable check is not kept on loose stock; Undo restores it.']
    db.execute('BEGIN IMMEDIATE')
    moves.undo_kind_move_in(db, moved['event_id'], via='app')
    db.commit()
    assert table_digest(db) == before
    assert db.execute("SELECT checked_by FROM copy WHERE id='checked-copy'").fetchone()[0] == 'rebrickable'


def test_a_move_without_the_check_says_nothing_about_it(coll, world):
    item = bare_copy(coll, world, 'plain-copy', 'promo-plain')
    assert moves.move_kind(coll.db, item, 'gear', via='app').get('warnings') is None
