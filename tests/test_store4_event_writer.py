"""Pins the event row every store4 writer emits (merge, kind move, variant, found copy, part list switch) and that the id each one returns or
puts in its receipt is that row's `event.id`, with the `event_undo` pairing, before the writers share one INSERT. Invented data only, no network."""
import json

import pytest

from brickwork.store4 import audit, copies, found_copy, variant
from brickwork.store4 import merge as moves
from tests.app4 import coll, world  # noqa: F401  (the fixtures)
from tests.test_store4_copies import SET, add, db, fetch, key, no_key, q  # noqa: F401  (fixtures)
from tests.test_store4_merge import merged_world
from tests.test_store4_variant import figures, pair  # noqa: F401  (`pair`: the fixture catalogue with the reissue figure)

AT = '2026-12-03T10:00:00.000Z'
COLUMNS = 'id, at, via, actor, entity_kind, entity_id, field, old_value, new_value, operation_key'


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch):
    for module in (audit, moves, found_copy, variant, copies):
        if hasattr(module, 'now'):
            monkeypatch.setattr(module, 'now', lambda: AT)


def events(db):
    return [tuple(r) for r in db.execute(f'SELECT {COLUMNS} FROM event ORDER BY id')]


def row(db, event_id):
    return tuple(db.execute(f'SELECT {COLUMNS} FROM event WHERE id=?', (event_id,)).fetchone())


def pairing(db, event_id):
    found = db.execute('SELECT undo_event_id FROM event_undo WHERE event_id=?', (event_id,)).fetchone()
    return None if found is None else found[0]


def test_merge_and_unmerge_write_their_rows_and_return_their_ids(coll, world):
    db = coll.db
    local, brick = merged_world(coll, world)
    before = events(db)
    db.execute('BEGIN IMMEDIATE')
    merged = moves.merge_in(db, local, brick, via='cli', actor='t', operation_key='key-merge')
    db.commit()
    entry = row(db, merged['event_id'])
    assert entry[0] == merged['event_id'] and events(db)[len(before):] == [entry]
    assert entry[1:8] == (AT, 'cli', 't', 'item', str(brick), 'merge', str(local)) and entry[9] == 'key-merge'
    assert json.loads(entry[8])['merged'] == local and json.loads(entry[8])['counts'] == merged['counts']
    db.execute('BEGIN IMMEDIATE')
    undone = moves.unmerge_in(db, merged['merge_id'], via='app', actor=None, operation_key='key-unmerge')
    db.commit()
    entry = row(db, undone['event_id'])
    assert entry[0] == undone['event_id'] and events(db)[-1] == entry
    assert entry[1:8] == (AT, 'app', None, 'item', str(brick), 'unmerge', str(local)) and entry[9] == 'key-unmerge'
    assert json.loads(entry[8]) == {'undoes': merged['event_id'], 'merge': merged['merge_id']}
    assert pairing(db, merged['event_id']) == undone['event_id']
    assert db.execute('SELECT undo_event_id FROM item_merge WHERE id=?', (merged['merge_id'],)).fetchone()[0] == undone['event_id']


def test_a_kind_move_and_its_undo_write_their_rows_and_return_their_ids(coll, world):
    db = coll.db
    db.execute('BEGIN IMMEDIATE')
    made = moves.move_kind_in(db, world.mystery, 'book', via='cli', actor='t', operation_key='key-kind')
    db.commit()
    entry = row(db, made['event_id'])
    assert entry[0] == made['event_id'] and events(db)[-1] == entry
    assert entry[1:8] == (AT, 'cli', 't', 'item', str(world.mystery), 'kind_move', 'gear') and entry[9] == 'key-kind'
    assert (json.loads(entry[8])['from'], json.loads(entry[8])['to']) == ('gear', 'book')
    db.execute('BEGIN IMMEDIATE')
    undone = moves.undo_kind_move_in(db, made['event_id'], via='app', operation_key='key-kind-undo')
    db.commit()
    entry = row(db, undone['event_id'])
    assert entry[0] == undone['event_id'] and events(db)[-1] == entry
    assert entry[1:8] == (AT, 'app', None, 'item', str(world.mystery), 'kind_move_undo', 'book') and entry[9] == 'key-kind-undo'
    assert json.loads(entry[8]) == {'undoes': made['event_id'], 'restored': 'gear'}
    assert pairing(db, made['event_id']) == undone['event_id']


def test_a_variant_change_and_its_undo_write_their_rows_and_return_their_ids(coll, world):
    db = coll.db
    a, b, _ = figures(coll, world)
    db.execute('BEGIN IMMEDIATE')
    made = variant.change_variant_in(db, a, b, via='cli', actor='t', operation_key='key-variant')
    db.commit()
    entry = row(db, made['event_id'])
    assert entry[0] == made['event_id'] and events(db)[-1] == entry
    assert entry[1:8] == (AT, 'cli', 't', 'item', str(b), variant.FIELD, str(a)) and entry[9] == 'key-variant'
    assert (json.loads(entry[8])['from'], json.loads(entry[8])['to']) == (a, b)
    db.execute('BEGIN IMMEDIATE')
    undone = variant.undo_change_variant_in(db, made['event_id'], via='app', operation_key='key-variant-undo')
    db.commit()
    entry = row(db, undone['event_id'])
    assert entry[0] == undone['event_id'] and events(db)[-1] == entry
    assert entry[1:8] == (AT, 'app', None, 'item', str(b), variant.FIELD + '_undo', str(b)) and entry[9] == 'key-variant-undo'
    assert json.loads(entry[8]) == {'undoes': made['event_id'], 'restored': a}
    assert pairing(db, made['event_id']) == undone['event_id']


def test_a_found_copy_and_its_undo_write_their_rows_and_return_their_ids(coll, world):
    db = coll.db
    db.execute('BEGIN IMMEDIATE')
    made = found_copy.make_copy_in(db, coll.item('sets', '1000-1'), [(world.stock_brick, 1)], via='cli', actor='t', operation_key='key-found')
    db.commit()
    entry = row(db, made['event_id'])
    assert entry[0] == made['event_id'] and events(db)[-1] == entry
    assert entry[1:8] == (AT, 'cli', 't', 'copy', str(made['copy_id']), found_copy.FIELD, None) and entry[9] == 'key-found'
    assert json.loads(entry[8])['copy'] == made['copy_id']
    db.execute('BEGIN IMMEDIATE')
    undone = found_copy.undo_make_copy_in(db, made['event_id'], via='app', operation_key='key-found-undo')
    db.commit()
    entry = row(db, undone['event_id'])
    assert entry[0] == undone['event_id'] and events(db)[-1] == entry
    assert entry[1:8] == (AT, 'app', None, 'copy', str(made['copy_id']), found_copy.FIELD + '_undo', None) and entry[9] == 'key-found-undo'
    assert json.loads(entry[8]) == {'undoes': made['event_id'], 'archived': made['copy_id']}
    assert pairing(db, made['event_id']) == undone['event_id']


def test_a_part_list_switch_and_its_undo_write_their_rows_and_name_their_ids(db):
    token = audit.OPERATION_KEY.set('key-switch')
    try:
        cid = add(db)['copy']['id']
        made = copies.switch_part_list(db, cid, {'source': 'rebrickable', 'version': 1}, via='cli', actor='t')
        entry = row(db, made['event_id'])
        assert entry[0] == made['event_id'] and events(db)[-1] == entry
        assert entry[1:8] == (AT, 'cli', 't', 'copy', str(cid), copies.FIELD, None) and entry[9] == 'key-switch'
        undone = copies.undo_switch(db, made['event_id'], via='app')
    finally:
        audit.OPERATION_KEY.reset(token)
    entry = row(db, undone['event_id'])
    assert entry[0] == undone['event_id'] and events(db)[-1] == entry
    assert entry[1:8][:5] == (AT, 'app', None, 'copy', str(cid)) and entry[6] == copies.UNDO_FIELD and entry[9] == 'key-switch'
    assert json.loads(entry[8]) == {'undoes': made['event_id'], 'counts': made['counts']}
    assert pairing(db, made['event_id']) == undone['event_id']


def test_events_write_gives_the_row_its_values_under_the_callers_or_ambient_key(db):
    for key_given, ambient, expected in (('own', 'ambient', 'own'), (None, 'ambient', 'ambient')):
        token = audit.OPERATION_KEY.set(ambient)
        try:
            audit.Events(db, 'cli', 'a', key_given).write('copy', 7, 'f', {'b': 1}, None)
        finally:
            audit.OPERATION_KEY.reset(token)
        assert events(db)[-1][1:] == (AT, 'cli', 'a', 'copy', '7', 'f', '{"b": 1}', None, expected)


def test_merge_event_keeps_the_callers_key_as_given_so_no_operation_writes_null(db):
    """identity_admin writes through moves._event with OPERATION_KEY.get(): outside an operation that is None and the row's key stays NULL (core/admin.py)."""
    first = moves._event(db, 'cli', None, None, 'item_link', 7, 'confirm', None, dict(a=1))
    token = audit.OPERATION_KEY.set('ambient')
    try:
        second = moves._event(db, 'cli', None, None, 'item_link', 7, 'confirm_undo', None, dict(undoes=first))
    finally:
        audit.OPERATION_KEY.reset(token)
    third = moves._event(db, 'api', 'ulf', 'k1', 'item_link', 7, 'reject')
    assert [row(db, i)[-1] for i in (first, second, third)] == [None, None, 'k1']
