"""Server-side batch save and Undo behaviour of the Unresolved items flow (issue #1660). Invented fixture data only."""
import logging
import sqlite3

from brickwork.web import admin_ops
from tests.app4 import STAMP, coll, pair, world  # noqa: F401  (the fixtures)
from tests.test_bw_admin_identity import tie
from tests.test_identity_colour import _part_colours


def colour_row(coll, item):
    """A stock row of `item` in a colour it is not known in: `(stock id, held colour, known colour)`."""
    known, unknown = _part_colours(coll.db, item)
    return coll.add_stock('part', item, colour=unknown, quantity=2, condition='used'), unknown, known


def recolour(item, stock, colour):
    return {'action': 'change_colour', 'item': str(item), 'stock': stock, 'colour': str(colour)}


def test_numeric_link_number_does_not_crash(coll, world):
    db = coll.db
    coll.sql("INSERT INTO item_provider_status(item_id,provider,status,reason,evidence_json,checked_at) VALUES(?,'bricklink','to_check','no_candidate',NULL,?)",
             (world.figure, STAMP))
    answer = admin_ops.identity_batch(db, [
        {'action': 'link', 'item': str(world.mystery), 'number': 3001},
        {'action': 'settle', 'item': str(world.figure), 'provider': 'bricklink', 'reason': 'no_candidate'},
    ])
    assert isinstance(answer, dict)
    assert isinstance(answer['saved'], list) and isinstance(answer['refused'], list)
    assert sorted(e['index'] for e in answer['saved'] + answer['refused']) == [0, 1]
    assert 1 in [s['index'] for s in answer['saved']]
    assert all(r['reason'] != 'This change could not be saved.' for r in answer['refused'])
    assert db.execute('SELECT status FROM main.item_provider_status WHERE item_id=?', (world.figure,)).fetchone()[0] == 'unmatched'


def test_one_unexpected_error_leaves_the_others_saved(coll, world, monkeypatch, caplog):
    db = coll.db
    coll.sql("INSERT INTO item_provider_status(item_id,provider,status,reason,evidence_json,checked_at) VALUES(?,'bricklink','to_check','no_candidate',NULL,?)",
             (world.figure, STAMP))
    moving = coll.local('gear', 'A thing to move')
    coll.add_stock('gear', moving, quantity=1, condition='used')

    real = admin_ops.identity_write
    calls = 0

    def flaky(conn, **kwargs):
        nonlocal calls
        index = calls
        calls += 1
        if index == 1:
            raise sqlite3.OperationalError('database is locked')
        return real(conn, **kwargs)

    monkeypatch.setattr(admin_ops, 'identity_write', flaky)
    with caplog.at_level(logging.ERROR):
        answer = admin_ops.identity_batch(db, [
            {'action': 'settle', 'item': str(world.figure), 'provider': 'bricklink', 'reason': 'no_candidate'},
            {'action': 'move_kind', 'item': str(moving), 'kind': 'book'},
            {'action': 'link', 'item': str(world.mystery), 'number': '4711'},
        ])
    assert [s['index'] for s in answer['saved']] == [0, 2]
    assert answer['refused'] == [{'index': 1, 'reason': 'This change could not be saved.'}]
    assert answer['event_id'] == answer['saved'][0]['event_id']
    assert answer['event_id'] is not None
    assert db.execute('SELECT status FROM main.item_provider_status WHERE item_id=?', (world.figure,)).fetchone()[0] == 'unmatched'
    assert db.execute('SELECT kind FROM main.item WHERE id=?', (moving,)).fetchone()[0] == 'gear'
    assert tuple(db.execute('SELECT provider_key, status FROM main.item_link WHERE item_id=?', (world.mystery,)).fetchone()) == ('4711', 'manual')
    errors = [r for r in caplog.records if r.name == 'brickwork.web.admin_ops' and r.levelno == logging.ERROR and 'identity batch change 1 failed' in r.getMessage()]
    assert len(errors) == 1
    assert errors[0].exc_info


def test_single_undo_of_a_batch_change_reports_undo_event_id(coll, world):
    db = coll.db
    local = tie(coll, world)
    stock, held, known = colour_row(coll, world.plate)
    answer = admin_ops.identity_batch(db, [
        recolour(world.plate, stock, known),
        {'action': 'merge', 'item': str(local), 'target': str(world.brick)},
    ])
    assert answer['refused'] == []
    assert [s['index'] for s in answer['saved']] == [0, 1]
    result = admin_ops.identity_write(db, action='undo', event=answer['event_id'])
    assert 'undo_event_id' in result and 'undo_event_ids' in result
    assert result['undo_event_ids']
    assert result['undo_event_id'] == result['undo_event_ids'][0]
    assert db.execute('SELECT color_id FROM main.stock WHERE id=?', (stock,)).fetchone()[0] == held
    assert db.execute('SELECT merged_into FROM main.item WHERE id=?', (local,)).fetchone()[0] is None
