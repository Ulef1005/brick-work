"""#1697 core#2: undoing a check answer gives back the stand-ins its restored missing count no longer covers. Invented data, no network."""
import uuid

import pytest

from brickwork.core import checker, workbench
from tests.app4 import app4, client, coll, csrf, pair, read  # noqa: F401 (fixtures)


@pytest.fixture
def copy(coll):
    return coll.add_copy('1000-1', condition='used', completeness='incomplete', completeness_source='derived')


def mutate(db, copy_id, action, figure=None, **values):
    """One checker request as the script sends it (a fresh operation id each time)."""
    s = checker.session(db, copy_id, figure)
    return checker.write(db, copy_id, dict(action=action, operation=uuid.uuid4().hex, session=s['id'] if s else None, **values), figure)


def start(db, copy_id):
    mutate(db, copy_id, 'start')
    return checker.view(db, copy_id)


def test_1697_undo_of_a_more_missing_answer_gives_back_the_stand_ins_it_no_longer_covers(coll, copy):
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    line = db.execute('SELECT item_id, color_id FROM copy_part WHERE id=?', (part['id'],)).fetchone()
    mutate(db, copy, 'answer', token=part['token'], found=4)
    mutate(db, copy, 'answer', token=part['token'], found=2)
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 2
    other = db.execute('SELECT id FROM main.color WHERE id<>? ORDER BY id LIMIT 1', (line['color_id'],)).fetchone()[0]
    stock = coll.add_stock('part', line['item_id'], colour=other, quantity=3)
    workbench.take_substitute(db, copy, part['id'], stock, 2)
    assert db.execute('SELECT COALESCE(SUM(quantity),0) FROM copy_part_substitute WHERE copy_part_id=?', (part['id'],)).fetchone()[0] == 2
    assert db.execute('SELECT quantity FROM stock WHERE id=?', (stock,)).fetchone()[0] == 1
    mutate(db, copy, 'undo')
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 0
    assert db.execute('SELECT COALESCE(SUM(quantity),0) FROM copy_part_substitute WHERE copy_part_id=?', (part['id'],)).fetchone()[0] == 0
    assert db.execute('SELECT quantity FROM stock WHERE id=?', (stock,)).fetchone()[0] == 3


def test_1697_undo_keeps_the_stand_ins_the_restored_missing_count_still_covers(coll, copy):
    db = coll.db
    state = start(db, copy)
    part = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] == 4)
    line = db.execute('SELECT item_id, color_id FROM copy_part WHERE id=?', (part['id'],)).fetchone()
    mutate(db, copy, 'answer', token=part['token'], found=3)
    mutate(db, copy, 'answer', token=part['token'], found=2)
    other = db.execute('SELECT id FROM main.color WHERE id<>? ORDER BY id LIMIT 1', (line['color_id'],)).fetchone()[0]
    stock = coll.add_stock('part', line['item_id'], colour=other, quantity=3)
    workbench.take_substitute(db, copy, part['id'], stock, 2)
    mutate(db, copy, 'undo')
    assert db.execute('SELECT missing FROM copy_part WHERE id=?', (part['id'],)).fetchone()[0] == 1
    assert db.execute('SELECT COALESCE(SUM(quantity),0) FROM copy_part_substitute WHERE copy_part_id=?', (part['id'],)).fetchone()[0] == 1
    assert db.execute('SELECT quantity FROM stock WHERE id=?', (stock,)).fetchone()[0] == 2
