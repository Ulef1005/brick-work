"""Tests for GitHub #1697 stand-in handling in variant changes (s4) and kind moves (s6)."""
import pytest

from brickwork.core import items
from brickwork.core.transaction import transaction
from brickwork.store4 import merge as moves
from brickwork.store4 import variant
from brickwork.store4.errors import MergeRefused
from tests.app4 import STAMP, coll, pair, world  # noqa: F401  (the fixtures)


def _add_stand_in(coll, line_id, item_id, color_id, quantity=1):
    cols = {r[1] for r in coll.db.execute('PRAGMA table_info(copy_part_substitute)')}
    values = {'copy_part_id': line_id, 'item_id': item_id, 'color_id': color_id, 'quantity': quantity}
    for col in ('created_at', 'updated_at'):
        if col in cols:
            values[col] = STAMP
    names = ', '.join(values)
    marks = ', '.join('?' for _ in values)
    coll.sql(f'INSERT INTO copy_part_substitute({names}) VALUES({marks})', tuple(values.values()))


def test_1697_change_variant_moves_stand_ins_to_the_new_part(coll, world):
    db = coll.db
    a = world.plate
    b = coll.item('parts', '970c22')
    assert db.execute('SELECT 1 FROM main.item WHERE id=?', (b,)).fetchone() is None
    set_item = coll.local('set', 'Stand-in variant test set', born_key='t1697-s4')
    coll.sql(
        "INSERT INTO copy(id,item_id,inventory_source,created_at,updated_at) VALUES('copy-1697-s4',?,'none',?,?)",
        (set_item, STAMP, STAMP),
    )
    line_id = coll.sql(
        'INSERT INTO copy_part(copy_id,item_id,color_id,quantity) VALUES(?,?,?,1)',
        ('copy-1697-s4', a, world.red),
    ).lastrowid
    _add_stand_in(coll, line_id, a, world.white)
    variant.change_variant(db, a, b)
    assert db.execute('SELECT item_id FROM main.copy_part WHERE id=?', (line_id,)).fetchone()[0] == b
    assert db.execute('SELECT item_id FROM main.copy_part_substitute WHERE copy_part_id=?', (line_id,)).fetchone()[0] == b


def test_1697_kind_move_refuses_a_copy_with_stand_ins_with_the_stand_in_message(coll, world):
    db = coll.db
    set_item = coll.local('set', 'Stand-in kind move set', born_key='t1697-s6')
    coll.sql(
        "INSERT INTO copy(id,item_id,inventory_source,created_at,updated_at) VALUES('copy-1697-s6',?,'none',?,?)",
        (set_item, STAMP, STAMP),
    )
    line_id = coll.sql(
        'INSERT INTO copy_part(copy_id,item_id,color_id,quantity) VALUES(?,?,?,1)',
        ('copy-1697-s6', world.plate, world.red),
    ).lastrowid
    _add_stand_in(coll, line_id, world.plate, world.white)
    db.execute('BEGIN IMMEDIATE')
    try:
        with pytest.raises(MergeRefused, match='take them back first'):
            moves.move_kind_in(db, set_item, 'gear', via='app')
    finally:
        if db.in_transaction:
            db.rollback()


def test_1697_change_variant_refuses_a_stand_in_for_both_variants_on_one_line_and_colour(coll, world):
    db = coll.db
    a = world.plate
    b = coll.item('parts', '970c22')
    assert db.execute('SELECT 1 FROM main.item WHERE id=?', (b,)).fetchone() is None
    set_item = coll.local('set', 'Stand-in variant test set', born_key='t1697-s4b')
    coll.sql(
        "INSERT INTO copy(id,item_id,inventory_source,created_at,updated_at) VALUES('copy-1697-s4b',?,'none',?,?)",
        (set_item, STAMP, STAMP),
    )
    line_id = coll.sql(
        'INSERT INTO copy_part(copy_id,item_id,color_id,quantity) VALUES(?,?,?,1)',
        ('copy-1697-s4b', a, world.red),
    ).lastrowid
    _add_stand_in(coll, line_id, a, world.white)
    with transaction(coll.db):
        items.ensure(coll.db, b)
    _add_stand_in(coll, line_id, b, world.white)
    with pytest.raises(MergeRefused, match='has a stand-in for both items in one colour on one line'):
        variant.change_variant(db, a, b)
    assert db.execute('SELECT item_id FROM main.copy_part WHERE id=?', (line_id,)).fetchone()[0] == a
