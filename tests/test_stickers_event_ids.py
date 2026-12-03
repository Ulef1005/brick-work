"""Pins that the sticker writers (This one, Not a sticker, and the undo of each) hand out the id of the event they just wrote and that an undo's
`event_undo` row points at its own event. Invented sets only (`tests/stickers_world.py`)."""
from brickwork.core import stickers, undo
from tests.stickers_world import coll, db, pair, world  # noqa: F401 (fixtures)

KIND = 'stock_sticker'


def newest(db):
    row = db.execute('SELECT id, field FROM event WHERE entity_kind=? ORDER BY id DESC LIMIT 1', (KIND,)).fetchone()
    return row['id'], row['field']


def test_confirm_clear_and_their_undo_hand_out_their_event_ids(db, world):
    world.flag()
    confirmed = stickers.confirm(db, world.lot, world.line, world.set('9401-1'), world.sheet('sheet-a'))
    assert confirmed['changed'] and newest(db) == (confirmed['event_id'], 'confirm')
    result = undo.undo_event(db, confirmed['event_id'])
    assert newest(db) == (result['undo_event_id'], 'undo')
    assert db.execute('SELECT undo_event_id FROM event_undo WHERE event_id=?', (confirmed['event_id'],)).fetchone()[0] == result['undo_event_id']
    cleared = stickers.clear(db, world.lot, world.line)
    assert cleared['changed'] and newest(db) == (cleared['event_id'], 'clear')
    result = undo.undo_event(db, cleared['event_id'])
    assert newest(db) == (result['undo_event_id'], 'undo')
    assert db.execute('SELECT undo_event_id FROM event_undo WHERE event_id=?', (cleared['event_id'],)).fetchone()[0] == result['undo_event_id']
