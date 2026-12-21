"""Regression tests for #1697 s1: part-list switches return stand-ins on retired or capped lines."""
from brickwork.core import workbench
from brickwork.store4 import copies
from tests.test_store4_copies import FIG_A, SET, add, db, fetch, key, q  # noqa: F401  (fixtures)
from tests.test_store4_switch import BL, V1, line_id, switch

LOOSE_SQL = (
    "SELECT COALESCE(SUM(quantity), 0) FROM stock "
    "WHERE kind='part' AND item_id=? AND color_id=? AND condition='used' AND archived_at IS NULL"
)


def _add_stock(db, stock_id, item_id, color_id, quantity):
    with db:
        db.execute(
            "INSERT INTO stock(id, kind, item_id, color_id, condition, quantity, created_at, updated_at) "
            "VALUES(?, 'part', ?, ?, 'used', ?, 'x', 'x')",
            (stock_id, item_id, color_id, quantity),
        )


def _loose_qty(db, item_id, color_id):
    return q(db, LOOSE_SQL, item_id, color_id)[0][0]


def _stand_ins(db, pid):
    return q(
        db,
        'SELECT id, copy_part_id, item_id, color_id, quantity, source_stock_id '
        'FROM copy_part_substitute WHERE copy_part_id=? ORDER BY id',
        pid,
    )


def test_1697_switch_that_retires_a_line_gives_its_stand_ins_back_and_undo_restores_them(db):
    # #1697 s1: retiring a line with stand-ins gives them back to loose stock, and undo restores them.
    cid = add(db)['copy']['id']
    pid = line_id(db, cid, 12, 4, 0)
    with db:
        db.execute('UPDATE copy_part SET missing=2 WHERE id=?', (pid,))
    _add_stock(db, 's-alt', 12, 3, 3)
    loose_before = _loose_qty(db, 12, 3)
    assert loose_before == 3

    workbench.take_substitute(db, cid, pid, 's-alt', 2)
    taken = _stand_ins(db, pid)
    assert len(taken) == 1 and taken[0][1:] == (pid, 12, 3, 2, 's-alt')
    assert _loose_qty(db, 12, 3) == loose_before - 2

    r = switch(db, cid, V1)
    assert q(db, 'SELECT retired_at IS NOT NULL FROM copy_part WHERE id=?', pid) == [(1,)]
    assert _stand_ins(db, pid) == []
    assert _loose_qty(db, 12, 3) == loose_before

    copies.undo_switch(db, r['event_id'], via='cli', actor='t')
    assert q(db, 'SELECT retired_at FROM copy_part WHERE id=?', pid) == [(None,)]
    restored = _stand_ins(db, pid)
    assert [row[1:] for row in restored] == [(pid, 12, 3, 2, 's-alt')]
    assert _loose_qty(db, 12, 3) == loose_before - 2


def test_1697_switch_that_caps_missing_gives_the_surplus_stand_ins_back(db, key):
    # #1697 s1: capping a line's missing count gives surplus stand-ins back to loose stock, and undo restores them.
    fetch(db, SET, 'bricklink', [(11, 3, 0, 6), (12, 4, 0, 1)], [(FIG_A, 1)])
    cid = add(db)['copy']['id']
    pid = line_id(db, cid, 12, 4, 0)
    with db:
        db.execute('UPDATE copy_part SET missing=2 WHERE id=?', (pid,))
    _add_stock(db, 's-alt', 12, 3, 3)
    loose_before = _loose_qty(db, 12, 3)
    assert loose_before == 3

    workbench.take_substitute(db, cid, pid, 's-alt', 2)
    taken = _stand_ins(db, pid)
    assert len(taken) == 1 and taken[0][1:] == (pid, 12, 3, 2, 's-alt')
    assert _loose_qty(db, 12, 3) == loose_before - 2

    r = switch(db, cid, BL)
    assert q(db, 'SELECT quantity, missing, retired_at FROM copy_part WHERE id=?', pid) == [(1, 1, None)]
    after = _stand_ins(db, pid)
    held = sum(row[4] for row in after)
    assert held <= 1
    assert _loose_qty(db, 12, 3) == loose_before - held

    copies.undo_switch(db, r['event_id'], via='cli', actor='t')
    assert q(db, 'SELECT quantity, missing, retired_at FROM copy_part WHERE id=?', pid) == [(2, 2, None)]
    restored = _stand_ins(db, pid)
    assert [row[1:] for row in restored] == [(pid, 12, 3, 2, 's-alt')]
    assert _loose_qty(db, 12, 3) == loose_before - 2
