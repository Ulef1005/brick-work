"""Donor and disassembled copies in Build Scout and Build it (#1826), on the SYN catalogue of `tests/test_build_scout.py`.

A donor is a live parted-out copy. Build it takes loose stock first, then lends from donors; a disassembled copy is counted and never taken from.
Invented data, no network, real functions."""
from contextlib import closing
import copy

import pytest

from brickwork.core import build_scout as B
from brickwork.core import collection, errors, lending, models3d, undo as undoing
from brickwork.core.connect import connect
from tests.app4 import Coll, coll, make_pair, pair  # noqa: F401  (fixtures)
from tests.test_build_scout import W, world  # noqa: F401  (fixtures)
from tests.test_lend_and_return_1823 import events, lend
from tests.test_lent_parts_1821 import BRICK, PLATE, line_id
from tests.test_model_state import ties_env  # noqa: F401  (fixture)
from tests.test_set_scoring import SYN

TABLES = ('stock', 'copy', 'copy_part', 'copy_lending', 'stock_transfer')


@pytest.fixture(autouse=True)
def _clear_scout_cache():
    B._SCOUTS.clear()
    yield
    B._SCOUTS.clear()


@pytest.fixture
def five(tmp_path):
    """The world of SYN plus the set 9110-1, which needs five red 3001."""
    dump = copy.deepcopy(SYN)
    dump['sets'].append(['9110-1', 'Syn Five', 2010, 600, 0, ''])
    dump['inventories'].append([9110, 1, '9110-1'])
    dump['inventory_parts'].append([9110, '3001', 4, 5, 'False', ''])
    path = make_pair(tmp_path, extra_dump=dump)
    with closing(connect(path)) as db:
        yield W(db, Coll(db), path)


# ---------- helpers ----------

def copy_with(w, lines, state='parted_out', set_number='9101-1'):
    """A copy whose only checked lines are `lines` (`{(part, colour): quantity}`), whole. Returns `(copy id, [line ids])`."""
    cid = w.coll.add_copy(set_number, build_state=state)
    w.coll.sql('UPDATE copy_part SET checked=0 WHERE copy_id=?', (cid,))
    ids = []
    for line, quantity in lines.items():
        ids.append(line_id(w.coll, cid, line))
        w.coll.sql('UPDATE copy_part SET quantity=?, missing=0, damaged=0, checked=1 WHERE id=?', (quantity, ids[-1]))
    return cid, ids


def rows(w, table, where='', params=()):
    return [tuple(r) for r in w.db.execute(f'SELECT * FROM {table} {where} ORDER BY id', params)]


def snapshot(w):
    return {table: rows(w, table) for table in TABLES}


def copy_snapshot(w, cid):
    return rows(w, 'copy', 'WHERE id=?', (cid,)), rows(w, 'copy_part', 'WHERE copy_id=?', (cid,))


def missing_of(w, cid, line):
    return w.db.execute('SELECT missing FROM copy_part WHERE id=?', (line_id(w.coll, cid, line),)).fetchone()[0]


def quantity_of(w, stock_id):
    return w.db.execute('SELECT quantity FROM stock WHERE id=?', (stock_id,)).fetchone()[0]


def lent_rows(w):
    """`{donor line id: pieces}` of all lendings."""
    return {r[0]: r[1] for r in w.db.execute('SELECT copy_part_id, quantity FROM copy_lending')}


def note_of(w, made):
    return w.db.execute('SELECT note FROM copy WHERE id=?', (made['copy_id'],)).fetchone()[0]


def available(w, **switches):
    return B.set_detail(w.db, w.set('9101-1'), **switches)['parts_available']


# ---------- both switches off ----------

def test_both_switches_off_answer_as_without_them(world):
    w = world
    w.stock('3001', w.red, 2)
    copy_with(w, {BRICK: 2})
    copy_with(w, {PLATE: 2}, state='disassembled')
    off = dict(donors=False, disassembled=False)
    item = w.set('9101-1')

    scout, detail = w.scout(min_percent=0), B.set_detail(w.db, item)
    assert w.scout(min_percent=0, **off) == scout
    assert B.set_detail(w.db, item, **off) == detail
    assert B.set_gaps(w.db, item, **off) == B.set_gaps(w.db, item)
    assert B.plan_takes(w.db, item, B.piece_rows(w.db, **off)) == B.plan_takes(w.db, item, B.stock_rows(w.db))
    assert 'not_checked' not in scout and 'not_checked' not in detail
    assert 'donors' not in scout['source'] and 'disassembled' not in scout['source']
    assert (detail['parts_available'], w.row(scout, '9101-1')['parts_available']) == (2, 2)


# ---------- Build it with donors ----------

def test_loose_stock_goes_first_and_the_donor_lends_the_rest(five):
    w = five
    stock = w.stock('3001', w.red, 3)
    donor, (line,) = copy_with(w, {BRICK: 5})

    made = B.build_set(w.db, w.set('9110-1'), donors=True)

    assert made['lent'] == 2 and note_of(w, made) == 'Built from loose stock and donor copies'
    assert (made['pieces'], made['missing_parts']) == (3, 0)
    assert missing_of(w, made['copy_id'], BRICK) == 0
    assert quantity_of(w, stock) == 0                                   # down by 3
    assert missing_of(w, donor, BRICK) == 0
    assert lending.open_by_line(w.db, [donor]) == {line: 2}


def test_the_donor_that_covers_the_most_lends_first(world):
    w = world
    _, (small,) = copy_with(w, {BRICK: 2})
    _, (big,) = copy_with(w, {BRICK: 3})

    made = B.build_set(w.db, w.set('9101-1'), donors=True)

    assert made['lent'] == 4 and lent_rows(w) == {big: 3, small: 1}
    to = {r[0] for r in w.db.execute('SELECT to_copy_part_id FROM copy_lending')}
    assert to == {line_id(w.coll, made['copy_id'], BRICK)}
    assert missing_of(w, made['copy_id'], BRICK) == 0


def test_donors_alone_are_enough_to_build(world):
    w = world
    _, (brick, plate) = copy_with(w, {BRICK: 4, PLATE: 1})
    with pytest.raises(ValueError):
        B.build_set(w.db, w.set('9102-1'))

    made = B.build_set(w.db, w.set('9102-1'), donors=True)

    assert made['lent'] == 5 and lent_rows(w) == {brick: 4, plate: 1} and note_of(w, made) == 'Built from donor copies'
    assert (made['pieces'], made['missing_parts'], made['completeness']) == (0, 0, 'complete')


# ---------- disassembled copies ----------

def test_a_disassembled_copy_counts_and_is_never_taken_from(world, tmp_path):
    (tmp_path / 'other').mkdir()
    path = make_pair(tmp_path / 'other', extra_dump=SYN)
    with closing(connect(path)) as db:
        answers = []
        for w, switch in ((world, True), (W(db, Coll(db), path), False)):
            stock = w.stock('3001', w.red, 2)
            apart, _ = copy_with(w, {BRICK: 2, PLATE: 2}, state='disassembled')
            assert available(w) == 2 and available(w, disassembled=True) == 6
            assert w.row(w.scout(min_percent=0, disassembled=True), '9101-1')['parts_available'] == 6
            before = copy_snapshot(w, apart)

            made = B.build_set(w.db, w.set('9101-1'), disassembled=switch)

            assert copy_snapshot(w, apart) == before
            assert quantity_of(w, stock) == 0 and rows(w, 'copy_lending') == []
            assert (made['pieces'], made['missing_parts']) == (2, 5) and 'lent' not in made
            answers.append({k: v for k, v in made.items() if k not in ('event_id', 'copy_id')})
        assert answers[0] == answers[1]


# ---------- what a copy gives ----------

def test_only_checked_undamaged_unlent_pieces_count(world):
    w = world
    unchecked, _ = copy_with(w, {BRICK: 4, PLATE: 2})
    w.coll.sql('UPDATE copy_part SET checked=0 WHERE copy_id=?', (unchecked,))
    partly, _ = copy_with(w, {BRICK: 1})
    hurt, (plate,) = copy_with(w, {PLATE: 3})
    w.coll.sql('UPDATE copy_part SET damaged=1 WHERE id=?', (plate,))
    borrower = w.coll.add_copy('9101-1', build_state='built')
    w.coll.mark(borrower, *PLATE, missing=1, checked=1)
    lend(w.coll, plate, 1, to_copy_part_id=line_id(w.coll, borrower, PLATE))
    apart, _ = copy_with(w, {BRICK: 4}, state='disassembled')
    w.coll.sql('UPDATE copy_part SET checked=0 WHERE copy_id=?', (apart,))

    detail = B.set_detail(w.db, w.set('9101-1'), donors=True)

    assert detail['parts_available'] == 2                               # one brick of `partly`, one plate of `hurt`
    assert {g['item_id']: g['have'] for g in detail['gaps']} == {w.part('3001'): 1, w.part('3023'): 1, w.part('syn-r1'): 0}
    assert detail['not_checked'] == [unchecked]
    assert partly not in detail['not_checked'] and hurt not in detail['not_checked']
    both = w.scout(min_percent=0, donors=True, disassembled=True)
    assert both['not_checked'] == sorted([unchecked, apart]) and w.row(both, '9101-1')['parts_available'] == 2


def test_a_chosen_lot_still_adds_the_donor_pieces(world):
    w = world
    lot = w.coll.lot('Bag')
    w.stock('3001', w.red, 1, lot=lot)
    w.stock('3001', w.red, 2)
    copy_with(w, {BRICK: 2})

    off = w.scout(min_percent=0, lots=[lot])
    on = w.scout(min_percent=0, lots=[lot], donors=True)

    assert (w.row(off, '9101-1')['parts_available'], off['input']['pieces']) == (1, 1)
    assert (w.row(on, '9101-1')['parts_available'], on['input']['pieces']) == (3, 3)


# ---------- Undo ----------

def built_with_lends(w):
    """A build of 9101-1 from three loose bricks and one lent brick. Returns `(build answer, donor line id)`."""
    w.stock('3001', w.red, 3)
    _, (line,) = copy_with(w, {BRICK: 1})
    made = B.build_set(w.db, w.set('9101-1'), donors=True)
    assert made['lent'] == 1 and lent_rows(w) == {line: 1}
    return made, line


def undo_refused(w, event_id, sentence):
    """The Undo is refused with this sentence and writes nothing."""
    before, count = snapshot(w), events(w.coll)
    with pytest.raises(errors.UndoBlocked, match=sentence):
        undoing.undo_event(w.db, event_id)
    assert (snapshot(w), events(w.coll)) == (before, count)


def test_one_undo_takes_back_the_stock_and_the_lends(world):
    w = world
    w.stock('3001', w.red, 3)
    _, (line,) = copy_with(w, {BRICK: 1})
    before = snapshot(w)
    made = B.build_set(w.db, w.set('9101-1'), donors=True)
    assert made['lent'] == 1 and lent_rows(w) == {line: 1}

    undoing.undo_event(w.db, made['event_id'])

    new = (made['copy_id'],)
    assert rows(w, 'stock') == before['stock']
    assert rows(w, 'copy_lending') == before['copy_lending'] == []
    assert rows(w, 'copy_part', 'WHERE copy_id!=?', new) == before['copy_part']          # the new copy keeps its lines, archived
    assert rows(w, 'stock_transfer', 'WHERE copy_id!=?', new) == before['stock_transfer']
    assert w.db.execute('SELECT archived_at FROM copy WHERE id=?', new).fetchone()[0] is not None


def test_undo_is_refused_after_a_return(world):
    w = world
    made, _ = built_with_lends(w)
    lending_id = w.db.execute('SELECT id FROM copy_lending').fetchone()[0]
    assert lending.end(w.db, [lending_id], 'returned')['ended'] == [lending_id]

    undo_refused(w, made['event_id'], 'Undo the return of this lending first.')


def test_undo_is_refused_after_a_later_lend_to_the_new_copy(world):
    w = world
    made, _ = built_with_lends(w)
    _, (plate,) = copy_with(w, {PLATE: 2})
    lend(w.coll, plate, 2, to_copy_part_id=line_id(w.coll, made['copy_id'], PLATE))

    undo_refused(w, made['event_id'], 'another part was lent to the copy since Build it')


@pytest.mark.parametrize('donors', [False, True])
def test_a_copy_whose_build_was_undone_does_not_come_back(world, donors):
    """Its parts are in loose stock or with the donor again: a restored copy would count them twice."""
    w = world
    if donors:
        copy_with(w, {BRICK: 4})
    else:
        w.stock('3001', w.red, 4)
    made = B.build_set(w.db, w.set('9101-1'), donors=donors)
    undoing.undo_event(w.db, made['event_id'])
    before = snapshot(w)

    with pytest.raises(errors.Conflict, match='went back when Build it was undone'):
        collection.restore(w.db, 'copy', made['copy_id'])

    assert snapshot(w) == before


def test_a_built_copy_that_was_archived_comes_back(world):
    w = world
    w.stock('3001', w.red, 4)
    made = B.build_set(w.db, w.set('9101-1'))
    w.coll.sql("UPDATE copy SET archived_at='2026-12-25T00:00:00Z' WHERE id=?", (made['copy_id'],))
    collection.restore(w.db, 'copy', made['copy_id'])
    assert w.db.execute('SELECT archived_at FROM copy WHERE id=?', (made['copy_id'],)).fetchone()[0] is None


# ---------- a donor that lost pieces ----------

def test_a_donor_short_at_the_write_is_stale_and_writes_nothing(world, monkeypatch):
    w = world
    w.stock('3001', w.red, 1)
    _, (line,) = copy_with(w, {BRICK: 2})
    monkeypatch.setattr(B, 'plan_lends', lambda db, set_item_id, stock, takes: [(line, 3)])
    before, count = snapshot(w), events(w.coll)

    with pytest.raises(errors.StaleMatch, match=lending.DONOR_SHORT):
        B.build_set(w.db, w.set('9101-1'), donors=True)

    assert (snapshot(w), events(w.coll)) == (before, count)


@pytest.mark.parametrize('change', ['checked=0', 'damaged=1', 'missing=1'])
def test_the_store_refuses_a_line_that_cannot_give_the_pieces(world, monkeypatch, change):
    w = world
    _, (line,) = copy_with(w, {BRICK: 2})
    w.coll.sql(f'UPDATE copy_part SET {change} WHERE id=?', (line,))
    monkeypatch.setattr(B, 'plan_lends', lambda db, set_item_id, stock, takes: [(line, 2)])
    before = snapshot(w)

    with pytest.raises(errors.StaleMatch, match=lending.DONOR_SHORT):
        B.build_set(w.db, w.set('9101-1'), donors=True)

    assert snapshot(w) == before


# ---------- the ready model ----------

def test_a_model_counts_the_donor_pieces(ties_env):
    db, set_id, model_id = ties_env['db'], ties_env['set_id'], ties_env['model_id']
    donor = ties_env['coll'].add_copy('1000-1', build_state='parted_out')
    ties_env['coll'].sql('UPDATE copy_part SET checked=1 WHERE copy_id=?', (donor,))

    off = models3d.buildable(db, model_id)
    on = models3d.buildable(db, model_id, donors=True)

    assert models3d.buildable(db, model_id, donors=False, disassembled=False) == off
    assert off['percent'] == 0
    detail = B.set_detail(db, set_id, donors=True)
    assert detail['percent'] == 100 and detail['missing_figures'] > 0    # a donor gives parts, never a whole figure
    assert on['percent'] == 99.9                                         # so the model is not quite whole
    assert len(on['missing']) < len(off['missing'])
    assert off['export_url'] and on['export_url'] is None                # the link counts loose stock only

    ties_env['coll'].add_stock('minifigure', ties_env['fig_id'], quantity=5)
    whole = models3d.buildable(db, model_id, donors=True)

    assert (whole['percent'], whole['missing']) == (100, [])
