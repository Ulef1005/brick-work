"""The head and tail the four store4 undo functions share (#946): a refused undo says the same words with the same exception class, and a done undo
writes one `<field>_undo` event, one `event_undo` row and the same return, whichever function made it. Invented data, no network."""
import pytest

from brickwork.core import build_scout as B
from brickwork.store4.audit import OPERATION_KEY
from brickwork.store4 import copies, found_copy, merge as moves, variant
from brickwork.store4.errors import MergeRefused
from tests.test_build_scout import world as scout_world  # noqa: F401  (fixture)
from tests.test_store4_copies import db as switch_db, no_key  # noqa: F401  (fixtures)
from tests.test_store4_copies import add as add_copy
from tests.test_store4_variant import figures, pair  # noqa: F401  (fixtures)
from tests.app4 import coll, world  # noqa: F401  (fixtures)

EXPLICIT = 'explicit-operation-key'
AMBIENT = 'ambient-operation-key'
V1 = {'source': 'rebrickable', 'version': 1}


def other_event(db):
    """An event of another kind and field, to hand to an undo that wants its own."""
    return moves._event(db, 'cli', None, 'other-key', 'item', 1, 'rename', 'a', 'b')


def undo_events(db, field):
    return [tuple(r) for r in db.execute('SELECT field, operation_key FROM main.event WHERE field=?', (field + '_undo',))]


def refusals(db, undo, exception, text, done):
    """Wrong kind or field, a missing id, and an event undone already, each refused with the exception class and the exact words."""
    db.execute('BEGIN IMMEDIATE')
    wrong = other_event(db)
    for event_id, message in ((wrong, f'event {wrong} is not {text}'), (987654, f'event 987654 is not {text}')):
        with pytest.raises(exception) as caught:
            undo(db, event_id)
        assert type(caught.value) is exception and str(caught.value) == message
    db.rollback()
    db.execute('BEGIN IMMEDIATE')
    with pytest.raises(exception) as caught:
        undo(db, done)
    assert type(caught.value) is exception and str(caught.value) == f'event {done} was undone already'
    db.rollback()


def undone(db, made, result, field, keys):
    """One undo event, one event_undo row, the return, and the operation key the undo event carries."""
    assert set(result) == set(keys) and result['undoes'] == made
    assert db.execute('SELECT undo_event_id FROM main.event_undo WHERE event_id=?', (made,)).fetchall()[0][0] == result['event_id']
    assert db.execute('SELECT count(*) FROM main.event_undo').fetchone()[0] == 1
    assert [r['field'] for r in db.execute('SELECT field FROM main.event WHERE id=?', (result['event_id'],))] == [field + '_undo']
    return db.execute('SELECT operation_key FROM main.event WHERE id=?', (result['event_id'],)).fetchone()[0]


def test_kind_move_undo_head_and_tail(coll, world):
    db = coll.db
    made = moves.move_kind(db, world.mystery, 'book', via='app')['event_id']
    db.execute('BEGIN IMMEDIATE')
    result = moves.undo_kind_move_in(db, made, via='app', operation_key=EXPLICIT)
    db.commit()
    assert undone(db, made, result, 'kind_move', ('event_id', 'undoes')) == EXPLICIT
    refusals(db, lambda d, e: moves.undo_kind_move_in(d, e, via='app'), MergeRefused, 'a kind move', made)
    assert len(undo_events(db, 'kind_move')) == 1


def test_change_variant_undo_head_and_tail(coll, world):
    db = coll.db
    a, b, _ = figures(coll, world)
    made = variant.change_variant(db, a, b, via='app')['event_id']
    db.execute('BEGIN IMMEDIATE')
    result = variant.undo_change_variant_in(db, made, via='app', operation_key=EXPLICIT)
    db.commit()
    assert undone(db, made, result, 'change_variant', ('event_id', 'undoes')) == EXPLICIT
    refusals(db, lambda d, e: variant.undo_change_variant_in(d, e, via='app'), MergeRefused, 'a change of variant', made)
    assert len(undo_events(db, 'change_variant')) == 1


def test_make_copy_undo_head_and_tail(scout_world):
    w = scout_world
    w.fill()
    made = B.build_set(w.db, w.set('9101-1'))['event_id']
    w.db.execute('BEGIN IMMEDIATE')
    result = found_copy.undo_make_copy_in(w.db, made, via='app', operation_key=EXPLICIT)
    w.db.commit()
    assert undone(w.db, made, result, 'make_from_stock', ('event_id', 'undoes')) == EXPLICIT
    refusals(w.db, lambda d, e: found_copy.undo_make_copy_in(d, e, via='app'), MergeRefused, 'a copy made from stock', made)
    assert len(undo_events(w.db, 'make_from_stock')) == 1


def test_switch_undo_head_and_tail_use_the_ambient_key(switch_db):
    db = switch_db
    cid = add_copy(db)['copy']['id']
    made = copies.switch_part_list(db, cid, V1, via='cli', actor='t')
    token = OPERATION_KEY.set(AMBIENT)
    try:
        db.execute('BEGIN IMMEDIATE')
        result = copies.undo_switch_in(db, made['event_id'], via='cli', actor='t')
        db.commit()
        refusals(db, lambda d, e: copies.undo_switch_in(d, e, via='cli'), copies.SwitchUndoRefused, 'a part list switch', made['event_id'])
    finally:
        OPERATION_KEY.reset(token)
    assert undone(db, made['event_id'], result, 'part_list_switch', ('event_id', 'undoes', 'counts')) == AMBIENT
    assert result['counts'] == made['counts']
