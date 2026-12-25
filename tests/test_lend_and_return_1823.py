"""Lend, return and not coming back (#1823): each is one receipt that changes both sides, and its Undo puts both sides back.

The donor is the copy of `test_lent_parts_1821`: 174 parts, 162 of 3001 red (2 missing) and 12 of 3023 white. The borrower is the same set
with 3 of its 12 white plates missing. Lendings are made by the real functions. Invented data, no network."""
import json
import re
import time

import pytest

from brickwork.core import build_state, checker, collection, completeness, errors, ledger, lending, undo, workbench
from brickwork.core import stock as stock_module
from brickwork.core.transaction import transaction
from brickwork.store4 import copies as store_copies, fetched
from tests.api2 import PREFIX, app4, call as api_call, stored_token, v2, world, write as api_write  # noqa: F401  (fixtures)
from tests.app4 import STAMP, coll, pair  # noqa: F401  (fixtures)
from tests.test_bw_checker import mutate
from tests.test_lending_guards_1822 import add_set, plate_row
from tests.test_lent_parts_1821 import BRICK, LENT, PLATE, line_id, make_copy

RETURN_FIRST = 'Undo the return of this lending first.'
NO_STOCK = 'Not returned: this part is no longer in loose stock.'
TABLES = ('copy_lending', 'copy_part', 'copy', 'stock')


# ---------- helpers ----------

def state(coll):
    """Every row of the four tables a lending can change."""
    return {table: [tuple(r) for r in coll.db.execute(f'SELECT * FROM {table} ORDER BY id')] for table in TABLES}


def events(coll):
    return coll.db.execute('SELECT count(*) FROM event').fetchone()[0]


def make_borrower(coll, missing=3):
    """A built copy that lacks some white plates. Returns `(copy id, line id)`."""
    cid = make_copy(coll, missing=0, build_state='built')
    coll.mark(cid, *PLATE, missing=missing, checked=1)
    return cid, line_id(coll, cid, PLATE)


def make_donor(coll):
    """Returns `(copy id, id of its line of 12 white plates)`."""
    cid = make_copy(coll)
    return cid, line_id(coll, cid, PLATE)


def lend(coll, line, amount, **target):
    """Lend by the real function. Returns `(lending id, event id)`."""
    with transaction(coll.db):
        return lending.lend_in(coll.db, workbench.Tracker(coll.db), line, amount, **target)


def lending_row(coll, lending_id):
    row = coll.db.execute('SELECT * FROM copy_lending WHERE id=?', (lending_id,)).fetchone()
    return dict(row) if row else None


def missing_of(coll, line):
    return coll.db.execute('SELECT missing FROM copy_part WHERE id=? AND retired_at IS NULL', (line,)).fetchone()[0]


def quantity_of(coll, stock_id):
    return coll.db.execute('SELECT quantity FROM stock WHERE id=?', (stock_id,)).fetchone()[0]


def copy_rows(coll, cid):
    """The copy's own row and all its lines."""
    return ([tuple(r) for r in coll.db.execute('SELECT * FROM copy WHERE id=?', (cid,))],
            [tuple(r) for r in coll.db.execute('SELECT * FROM copy_part WHERE copy_id=? ORDER BY id', (cid,))])


def set_name(coll, cid):
    return coll.db.execute('SELECT i.name FROM copy c JOIN item i ON i.id=c.item_id WHERE c.id=?', (cid,)).fetchone()[0]


def delete(coll, cid):
    return collection.save(coll.db, 'copy', [cid], {}, archive=True)


def ended(result, *ids):
    """The call ended exactly these lendings and refused none."""
    assert (result['ended'], result['refused']) == (list(ids), [])
    assert result['event_id'] is not None
    return result['event_id']


# ---------- lend ----------

def test_lending_to_a_copy_fills_its_gap_keeps_the_donors_missing_and_undo_puts_both_back(coll):
    donor, line = make_donor(coll)
    _, to_line = make_borrower(coll)
    before, count = state(coll), events(coll)

    lending_id, event = lend(coll, line, 2, to_copy_part_id=to_line)

    row = lending_row(coll, lending_id)
    assert (row['copy_part_id'], row['quantity'], row['to_copy_part_id'], row['to_stock_id'], row['ended_at']) == (line, 2, to_line, None, None)
    assert missing_of(coll, line) == 0
    assert missing_of(coll, to_line) == 1
    assert lending.open_by_line(coll.db, [donor]) == {line: 2}
    assert events(coll) == count + 1

    undo.undo_event(coll.db, event)
    assert lending_row(coll, lending_id) is None
    assert state(coll) == before


def test_lending_to_loose_stock_onto_a_row_that_is_there_is_one_event_and_undo_restores_the_row(coll):
    _, line = make_donor(coll)
    held = plate_row(coll, 2)
    coll.sql("UPDATE stock SET condition='used' WHERE id=?", (held,))
    before, count = state(coll), events(coll)

    lending_id, event = lend(coll, line, 5, to_loose=True)

    assert (lending_row(coll, lending_id)['to_stock_id'], lending_row(coll, lending_id)['to_copy_part_id']) == (held, None)
    assert quantity_of(coll, held) == 7
    assert missing_of(coll, line) == 0
    assert events(coll) == count + 1

    undo.undo_event(coll.db, event)
    assert state(coll) == before


def test_lending_to_loose_stock_makes_a_row_and_undo_archives_it(coll):
    _, line = make_donor(coll)
    before, count = state(coll), events(coll)

    lending_id, event = lend(coll, line, 5, to_loose=True)

    stock, = coll.db.execute('SELECT * FROM stock').fetchall()
    assert lending_row(coll, lending_id)['to_stock_id'] == stock['id']
    assert (stock['item_id'], stock['color_id'], stock['quantity'], stock['condition']) == (coll.item('parts', PLATE[0]), coll.colour(PLATE[1]), 5, 'used')
    assert events(coll) == count + 1

    undo.undo_event(coll.db, event)
    assert coll.db.execute('SELECT archived_at FROM stock WHERE id=?', (stock['id'],)).fetchone()[0] is not None
    after = state(coll)
    assert {t: after[t] for t in TABLES if t != 'stock'} == {t: before[t] for t in TABLES if t != 'stock'}


def test_a_second_lend_of_the_same_pieces_is_stale_and_writes_nothing(coll):
    _, line = make_donor(coll)
    _, to_line = make_borrower(coll)
    lend(coll, line, LENT, to_loose=True)
    before, count = state(coll), events(coll)
    for target in (dict(to_loose=True), dict(to_copy_part_id=to_line)):
        with pytest.raises(errors.StaleMatch):
            lend(coll, line, 1, **target)
    assert (state(coll), events(coll)) == (before, count)


def test_lending_more_than_the_gap_needs_or_to_another_part_is_stale_and_writes_nothing(coll):
    donor, line = make_donor(coll)
    _, to_line = make_borrower(coll)
    before, count = state(coll), events(coll)
    for source, amount in ((line, 4), (line_id(coll, donor, BRICK), 1)):
        with pytest.raises(errors.StaleMatch):
            lend(coll, source, amount, to_copy_part_id=to_line)
    assert (state(coll), events(coll)) == (before, count)


def test_a_copy_cannot_lend_to_its_own_line_and_nothing_is_written(coll):
    _, line = make_donor(coll)
    before, count = state(coll), events(coll)
    with pytest.raises(ValueError, match='A copy cannot lend parts to itself'):
        lend(coll, line, 1, to_copy_part_id=line)
    assert (state(coll), events(coll)) == (before, count)


def test_a_lend_needs_exactly_one_target(coll):
    _, line = make_donor(coll)
    _, to_line = make_borrower(coll)
    before = state(coll)
    for target in ({}, dict(to_loose=True, to_copy_part_id=to_line)):
        with pytest.raises(ValueError, match='Choose one place to lend to'):
            lend(coll, line, 1, **target)
    assert state(coll) == before


# ---------- return ----------

def test_a_return_from_a_copy_makes_the_part_missing_there_and_undo_restores_both_sides(coll):
    donor, line = make_donor(coll)
    _, to_line = make_borrower(coll)
    lending_id, _ = lend(coll, line, 3, to_copy_part_id=to_line)
    before, count = state(coll), events(coll)

    event = ended(lending.end(coll.db, [lending_id], 'returned'), lending_id)

    row = lending_row(coll, lending_id)
    assert row['ended_as'] == 'returned' and row['ended_at'] is not None
    assert missing_of(coll, to_line) == 3
    assert missing_of(coll, line) == 0
    assert not lending.copy_has_open_lendings(coll.db, donor)
    assert events(coll) == count + 1

    undo.undo_event(coll.db, event)
    assert state(coll) == before


def test_return_all_names_the_lending_with_no_room_and_returns_the_others(coll):
    _, line = make_donor(coll)
    full, full_line = make_borrower(coll)
    _, open_line = make_borrower(coll)
    stuck, _ = lend(coll, line, 3, to_copy_part_id=full_line)
    first, _ = lend(coll, line, 2, to_copy_part_id=open_line)
    second, _ = lend(coll, line, 1, to_copy_part_id=open_line)
    coll.mark(full, *PLATE, missing=12, checked=1)
    stuck_row, full_rows, count = lending_row(coll, stuck), copy_rows(coll, full), events(coll)

    result = lending.end(coll.db, [stuck, first, second], 'returned')

    assert result['ended'] == [first, second]
    assert result['refused'] == [dict(id=stuck, reason=f'Not returned: these parts are no longer in {set_name(coll, full)}.')]
    assert lending_row(coll, stuck) == stuck_row
    assert copy_rows(coll, full) == full_rows
    assert missing_of(coll, open_line) == 3
    assert events(coll) == count + 1


def test_refusals_of_several_pieces_say_these_parts_and_issue_no_query_per_lending(coll):
    _, line = make_donor(coll)
    borrowers = [make_borrower(coll) for _ in range(4)]
    ids = [lend(coll, line, 2, to_copy_part_id=to_line)[0] for _, to_line in borrowers]
    for cid, _ in borrowers:
        coll.mark(cid, *PLATE, missing=12, checked=1)
    before, count = state(coll), events(coll)

    result = lending.end(coll.db, ids, 'returned')

    assert (result['event_id'], result['ended']) == (None, [])
    assert result['refused'] == [dict(id=i, reason=f'Not returned: these parts are no longer in {set_name(coll, cid)}.')
                                 for i, (cid, _) in zip(ids, borrowers)]

    def statements(some):
        seen = []
        coll.db.set_trace_callback(seen.append)
        try:
            lending.end(coll.db, some, 'returned')
        finally:
            coll.db.set_trace_callback(None)
        return len(seen)

    assert statements(ids) == statements(ids[:1])
    assert (state(coll), events(coll)) == (before, count)


def test_a_lending_that_ended_or_does_not_exist_is_refused_and_writes_nothing(coll):
    _, line = make_donor(coll)
    lending_id, _ = lend(coll, line, 1, to_loose=True)
    lending.end(coll.db, [lending_id], 'returned')
    before, count = state(coll), events(coll)
    result = lending.end(coll.db, [lending_id, lending_id + 1000], 'returned')
    assert (result['event_id'], result['ended']) == (None, [])
    assert [r['id'] for r in result['refused']] == [lending_id, lending_id + 1000]
    assert (state(coll), events(coll)) == (before, count)


def test_a_return_from_loose_stock_takes_the_named_row_first_then_the_others(coll):
    _, line = make_donor(coll)
    storage, _ = ledger.storage_save(coll.db, None, 'Syn Box A')
    other = plate_row(coll, 9, storage)                             # more pieces than the named row, and still second
    lending_id, _ = lend(coll, line, 5, to_loose=True)
    named = lending_row(coll, lending_id)['to_stock_id']
    assert named != other
    coll.sql('UPDATE stock SET quantity=3 WHERE id=?', (named,))
    before, count = state(coll), events(coll)

    event = ended(lending.end(coll.db, [lending_id], 'returned'), lending_id)

    assert (quantity_of(coll, named), quantity_of(coll, other)) == (0, 7)
    assert missing_of(coll, line) == 0
    assert events(coll) == count + 1

    undo.undo_event(coll.db, event)
    assert state(coll) == before


def test_a_return_from_loose_stock_with_too_few_usable_pieces_is_refused_and_writes_nothing(coll):
    """A damaged row has enough pieces, but none of them is usable."""
    _, line = make_donor(coll)
    storage, _ = ledger.storage_save(coll.db, None, 'Syn Box A')
    damaged = plate_row(coll, 9, storage)
    coll.sql("UPDATE stock SET condition='damaged' WHERE id=?", (damaged,))
    lending_id, _ = lend(coll, line, 5, to_loose=True)
    coll.sql('UPDATE stock SET quantity=3 WHERE id=?', (lending_row(coll, lending_id)['to_stock_id'],))
    before, count = state(coll), events(coll)

    result = lending.end(coll.db, [lending_id], 'returned')

    assert result == dict(event_id=None, ended=[], refused=[dict(id=lending_id, reason=NO_STOCK)])
    assert (state(coll), events(coll)) == (before, count)


# ---------- not coming back ----------

def test_not_coming_back_makes_the_part_missing_at_the_donor_only_and_undo_restores(coll):
    _, line = make_donor(coll)
    borrower, to_line = make_borrower(coll)
    lending_id, _ = lend(coll, line, 3, to_copy_part_id=to_line)
    before, borrower_rows, count = state(coll), copy_rows(coll, borrower), events(coll)

    event = ended(lending.end(coll.db, [lending_id], 'not_coming_back'), lending_id)

    assert lending_row(coll, lending_id)['ended_as'] == 'not_coming_back'
    assert missing_of(coll, line) == 3
    assert copy_rows(coll, borrower) == borrower_rows
    assert events(coll) == count + 1

    undo.undo_event(coll.db, event)
    assert state(coll) == before


def test_not_coming_back_works_for_a_line_lent_completely(coll):
    """The lending ends before the line is marked missing; the other way round the store would refuse it."""
    _, line = make_donor(coll)
    lending_id, _ = lend(coll, line, LENT, to_loose=True)
    before = state(coll)
    event = ended(lending.end(coll.db, [lending_id], 'not_coming_back'), lending_id)
    assert missing_of(coll, line) == LENT
    assert state(coll)['stock'] == before['stock']
    undo.undo_event(coll.db, event)
    assert state(coll) == before


# ---------- the order of the Undos ----------

@pytest.mark.parametrize('how, missing', [('returned', 0), ('not_coming_back', LENT)])
def test_a_save_in_the_check_brings_the_row_of_a_line_that_was_lent_completely(coll, how, missing):
    """The page has no row for a line lent completely; the reply of the next save has it as soon as the lending ended (#1824)."""
    from brickwork.core import checker
    cid, line = make_donor(coll)
    lending_id, _ = lend(coll, line, LENT, to_loose=True)
    token = f'p:{line}'
    during = checker.saved_view(coll.db, cid)
    assert token not in {r['token'] for r in during['rows']} and [l['token'] for l in during['lent_lines']] == [token] and during['lent'] == LENT
    lending.end(coll.db, [lending_id], how)
    after = checker.saved_view(coll.db, cid)
    row, = [r for r in after['rows'] if r['token'] == token]
    assert (row['quantity'], row['missing'], row.get('lent', 0), after['lent'], after['lent_lines']) == (LENT, missing, 0, 0, [])


def test_undo_of_a_lend_waits_for_the_undo_of_its_return(coll):
    _, line = make_donor(coll)
    _, to_line = make_borrower(coll)
    start = state(coll)
    lending_id, lent = lend(coll, line, 3, to_copy_part_id=to_line)
    returned = ended(lending.end(coll.db, [lending_id], 'returned'), lending_id)
    before = state(coll)

    with pytest.raises(errors.UndoBlocked, match=re.escape(RETURN_FIRST)):
        undo.undo_event(coll.db, lent)
    assert state(coll) == before
    assert not undo.is_undone(coll.db, lent)

    undo.undo_event(coll.db, returned)
    undo.undo_event(coll.db, lent)
    assert state(coll) == start


# ---------- a borrowing copy that is deleted ----------

def deleted_borrower(coll):
    """A borrower that reads complete with 3 lent plates, then is deleted. Returns `(copy id, line id, lending id, event of the delete)`."""
    _, line = make_donor(coll)
    borrower, to_line = make_borrower(coll)
    coll.tag('copy', borrower, coll.flag('Set is checked', 'status'))
    lending_id, _ = lend(coll, line, 3, to_copy_part_id=to_line)
    coll.sql("UPDATE copy SET completeness='complete', completeness_source='derived' WHERE id=?", (borrower,))
    return borrower, to_line, lending_id, delete(coll, borrower)


def reads_incomplete(coll, cid):
    """Both the value the code writes and the one a screen shows."""
    stored = coll.db.execute('SELECT completeness FROM copy WHERE id=?', (cid,)).fetchone()[0]
    return (stored, completeness.shown(coll.db, [cid])) == ('incomplete', {cid: 'incomplete'})


def is_live(coll, cid):
    return coll.db.execute('SELECT archived_at FROM copy WHERE id=?', (cid,)).fetchone()[0] is None


def test_a_return_from_a_deleted_copy_does_not_touch_its_rows(coll):
    borrower, _, lending_id, _ = deleted_borrower(coll)
    before = copy_rows(coll, borrower)
    ended(lending.end(coll.db, [lending_id], 'returned'), lending_id)
    assert lending_row(coll, lending_id)['ended_as'] == 'returned'
    assert copy_rows(coll, borrower) == before


def test_a_restored_borrower_lacks_the_part_that_was_returned_while_it_was_deleted(coll):
    borrower, to_line, lending_id, _ = deleted_borrower(coll)
    ended(lending.end(coll.db, [lending_id], 'returned'), lending_id)
    before = state(coll)

    event = collection.restore(coll.db, 'copy', borrower)

    assert is_live(coll, borrower)
    assert missing_of(coll, to_line) == 3
    assert reads_incomplete(coll, borrower)

    undo.undo_event(coll.db, event)                                 # one receipt holds the copy and its line
    assert state(coll) == before


def test_undo_of_the_delete_of_a_borrower_marks_the_part_returned_meanwhile_as_missing(coll):
    borrower, to_line, lending_id, deleted = deleted_borrower(coll)
    ended(lending.end(coll.db, [lending_id], 'returned'), lending_id)

    undo.undo_event(coll.db, deleted)

    assert is_live(coll, borrower)
    assert missing_of(coll, to_line) == 3
    assert reads_incomplete(coll, borrower)


def test_a_restored_borrower_keeps_the_parts_that_are_still_lent_or_not_coming_back(coll):
    borrower, to_line, lending_id, _ = deleted_borrower(coll)
    event = collection.restore(coll.db, 'copy', borrower)
    assert missing_of(coll, to_line) == 0

    undo.undo_event(coll.db, event)
    ended(lending.end(coll.db, [lending_id], 'not_coming_back'), lending_id)
    collection.restore(coll.db, 'copy', borrower)
    assert missing_of(coll, to_line) == 0


def test_a_part_returned_before_the_delete_is_not_counted_again_by_the_restore(coll):
    _, line = make_donor(coll)
    borrower, to_line = make_borrower(coll)
    lending_id, _ = lend(coll, line, 3, to_copy_part_id=to_line)
    ended(lending.end(coll.db, [lending_id], 'returned'), lending_id)
    coll.sql('UPDATE copy_lending SET ended_at=? WHERE id=?', (STAMP, lending_id))      # well before the delete
    delete(coll, borrower)
    collection.restore(coll.db, 'copy', borrower)
    assert missing_of(coll, to_line) == 3


def test_undo_of_a_return_from_a_deleted_copy_is_refused_once_the_copy_is_back(coll):
    """The restore marked the part missing, so the lending cannot be open again until the restore is undone."""
    borrower, _, lending_id, _ = deleted_borrower(coll)
    before = state(coll)
    returned = ended(lending.end(coll.db, [lending_id], 'returned'), lending_id)
    restored = collection.restore(coll.db, 'copy', borrower)
    after = state(coll)
    with pytest.raises(errors.UndoBlocked, match=re.escape(collection.UNDO_CHANGED)):
        undo.undo_event(coll.db, returned)
    assert state(coll) == after

    undo.undo_event(coll.db, restored)
    undo.undo_event(coll.db, returned)
    assert state(coll) == before


# ---------- part out ----------

def everything(coll):
    """`{table: rows}` of the whole collection store except the event log, each row a dict."""
    tables = [r[0] for r in coll.db.execute("SELECT name FROM main.sqlite_master WHERE type='table' ORDER BY name")]
    return {t: sorted((dict(r) for r in coll.db.execute(f'SELECT * FROM main."{t}"')), key=repr)
            for t in tables if not t.startswith(('event', 'sqlite_'))}


def restored(coll, before):
    """Every row is as it was before; a stock row that was made since is still there, archived."""
    after, known = everything(coll), {r['id'] for r in before['stock']}
    assert all(r['archived_at'] is not None for r in after['stock'] if r['id'] not in known)
    after['stock'] = [r for r in after['stock'] if r['id'] in known]
    assert after == before


def refused(coll, call, sentence, error=ValueError):
    """The call is refused with this sentence and writes nothing."""
    before, count = everything(coll), events(coll)
    with pytest.raises(error, match=re.escape(sentence)):
        call()
    assert (everything(coll), events(coll)) == (before, count)


def make_whole(coll):
    """A built copy with all its 174 parts, every line checked."""
    cid = make_copy(coll, missing=0, build_state='built')
    coll.sql('UPDATE copy_part SET checked=1 WHERE copy_id=? AND retired_at IS NULL', (cid,))
    return cid


def loose(coll):
    """`{(item, colour, condition): stock row}` of the live loose parts."""
    return {(r['item_id'], r['color_id'], r['condition']): dict(r)
            for r in coll.db.execute("SELECT * FROM stock WHERE archived_at IS NULL AND kind='part'")}


def key_of(coll, part, condition='used'):
    return coll.item('parts', part[0]), coll.colour(part[1]), condition


def dissolve(coll, cid):
    return lending.part_out(coll.db, cid, 'dissolve')


def local_item(coll, kind, namespace, number):
    with transaction(coll.db):
        return fetched.create_local_item(coll.db, kind=kind, born_provider='bricklink', born_namespace=namespace, born_key=number, name=f'Syn {number}',
                                         kind_source='bricklink')


def add_line(coll, cid, item, colour, quantity, figure=None, spare=0, missing=0, damaged=0, checked=1):
    with transaction(coll.db):
        line = store_copies._insert_part(coll.db, cid, figure, item, colour, spare, quantity)
        coll.db.execute('UPDATE copy_part SET missing=?,damaged=?,checked=? WHERE id=?', (missing, damaged, checked, line))
    return line


def add_figure(coll, cid, item, quantity=1, missing=0):
    with transaction(coll.db):
        figure = store_copies._insert_figure(coll.db, cid, dict(item_id=item, inventory_source='none', inventory_version=None, fetched_inventory_id=None,
                                                                inventory_digest=None, quantity=quantity, updated_at=STAMP))
        coll.db.execute('UPDATE copy_figure SET missing=? WHERE id=?', (missing, figure))
    return figure


def test_keep_sets_only_the_build_state_in_one_event_and_undo_restores_it(coll):
    cid = make_whole(coll)
    before, count = everything(coll), events(coll)

    result = lending.part_out(coll.db, cid, 'keep')

    assert result == dict(event_id=result['event_id'], mode='keep', moved=0, damaged=0, never_checked=0, lendings_moved=0, available=174)
    after = everything(coll)
    copy, = [r for r in after['copy'] if r['id'] == cid]
    old, = [r for r in before['copy'] if r['id'] == cid]
    assert copy == dict(old, build_state='parted_out', updated_at=copy['updated_at'])
    assert {t: rows for t, rows in after.items() if t != 'copy'} == {t: rows for t, rows in before.items() if t != 'copy'}
    assert events(coll) == count + 1

    undo.undo_event(coll.db, result['event_id'])
    assert everything(coll) == before


def test_undo_of_keep_is_refused_while_a_part_of_the_copy_is_lent(coll):
    cid = make_whole(coll)
    event = lending.part_out(coll.db, cid, 'keep')['event_id']
    lend(coll, line_id(coll, cid, PLATE), 2, to_loose=True)
    refused(coll, lambda: undo.undo_event(coll.db, event), build_state.LENT, errors.UndoBlocked)


def test_dissolve_moves_usable_and_damaged_parts_archives_the_copy_and_one_undo_restores_all(coll):
    cid = make_whole(coll)
    storage, _ = ledger.storage_save(coll.db, None, 'Syn Box A')
    coll.sql("UPDATE copy SET storage_id=?,purchase_price='49.99',purchase_currency='EUR' WHERE id=?", (storage, cid))
    coll.sql('UPDATE copy_part SET missing=2,damaged=3 WHERE id=?', (line_id(coll, cid, BRICK),))
    before, count = everything(coll), events(coll)

    result = dissolve(coll, cid)

    assert result == dict(event_id=result['event_id'], mode='dissolve', moved=169, damaged=3, never_checked=0, lendings_moved=0, figures=0)
    rows = loose(coll)
    assert {k: r['quantity'] for k, r in rows.items()} == {key_of(coll, BRICK): 157, key_of(coll, BRICK, 'damaged'): 3, key_of(coll, PLATE): 12}
    assert {(r['purchase_price'], r['purchase_currency'], r['storage_id'], r['lot_id']) for r in rows.values()} == {(None, None, storage, None)}
    copy = coll.db.execute('SELECT * FROM copy WHERE id=?', (cid,)).fetchone()
    assert copy['archived_at'] is not None
    assert (copy['build_state'], copy['purchase_price'], copy['purchase_currency'], copy['storage_id']) == ('parted_out', '49.99', 'EUR', storage)
    assert events(coll) == count + 1

    undo.undo_event(coll.db, result['event_id'])
    restored(coll, before)


def test_dissolve_adds_to_a_loose_row_that_is_there_and_undo_takes_it_off_again(coll):
    cid = make_whole(coll)
    with transaction(coll.db):
        held = stock_module.add_loose(coll.db, item_id=coll.item('parts', PLATE[0]), color_id=coll.colour(PLATE[1]), quantity=5, condition='used')['id']
    before = everything(coll)
    event = dissolve(coll, cid)['event_id']
    assert loose(coll)[key_of(coll, PLATE)]['id'] == held
    assert quantity_of(coll, held) == 17
    undo.undo_event(coll.db, event)
    restored(coll, before)


def test_dissolve_moves_parts_that_were_never_checked_and_counts_them(coll):
    cid = make_whole(coll)
    coll.sql('UPDATE copy_part SET checked=0 WHERE id=?', (line_id(coll, cid, PLATE),))
    result = dissolve(coll, cid)
    assert (result['moved'], result['never_checked']) == (174, 12)


def test_dissolve_is_refused_while_a_part_of_the_copy_is_lent(coll):
    donor, line = make_donor(coll)
    lend(coll, line, 2, to_loose=True)
    refused(coll, lambda: dissolve(coll, donor), build_state.LENT)


def test_part_out_refuses_a_sealed_a_parted_out_and_a_deleted_copy_and_an_unknown_mode(coll):
    sealed, parted, gone = make_whole(coll), make_copy(coll), make_whole(coll)
    coll.sql("UPDATE copy SET build_state=NULL,completeness='sealed',completeness_source='manual' WHERE id=?", (sealed,))
    delete(coll, gone)
    for mode in lending.MODES:
        refused(coll, lambda: lending.part_out(coll.db, sealed, mode), build_state.SEALED)
        refused(coll, lambda: lending.part_out(coll.db, gone, mode), 'Instance is unavailable')
    refused(coll, lambda: lending.part_out(coll.db, parted, 'keep'), lending.PARTED_OUT)
    refused(coll, lambda: lending.part_out(coll.db, parted, 'sell'), 'Choose keep or dissolve')


def test_a_copy_kept_as_a_donor_can_be_dissolved_once_its_parts_are_back(coll):
    donor, line = make_donor(coll)
    lending_id, _ = lend(coll, line, 2, to_loose=True)
    refused(coll, lambda: dissolve(coll, donor), build_state.LENT)
    ended(lending.end(coll.db, [lending_id], 'returned'), lending_id)
    before = state(coll)
    result = dissolve(coll, donor)
    row = coll.db.execute('SELECT archived_at, build_state FROM copy WHERE id=?', (donor,)).fetchone()
    assert row['archived_at'] is not None and row['build_state'] == 'parted_out'
    workbench.undo(coll.db, result['event_id'])
    after = state(coll)
    assert (after['copy'], after['copy_part'], after['copy_lending']) == (before['copy'], before['copy_part'], before['copy_lending'])


def test_dissolve_moves_a_figure_with_its_marks_gives_a_stand_in_back_and_leaves_an_unchecked_spare(coll):
    cid = make_whole(coll)
    brick, plate, red, white = coll.item('parts', BRICK[0]), coll.item('parts', PLATE[0]), coll.colour(BRICK[1]), coll.colour(PLATE[1])
    line = line_id(coll, cid, PLATE)                                # before the figure and the spare bring more lines of this part
    present, absent = local_item(coll, 'minifigure', 'M', 'syn001'), local_item(coll, 'minifigure', 'M', 'syn002')
    figure = add_figure(coll, cid, present)
    add_line(coll, cid, brick, red, 2, figure=figure, missing=1)
    add_line(coll, cid, plate, white, 3, figure=figure, damaged=2)
    add_line(coll, cid, brick, red, 2, figure=add_figure(coll, cid, absent, missing=1), missing=2)
    add_line(coll, cid, brick, red, 1, spare=1, checked=0)
    add_line(coll, cid, plate, white, 1, spare=1, checked=1)
    coll.sql('UPDATE copy_part SET missing=2 WHERE id=?', (line,))
    with transaction(coll.db):
        source = stock_module.add_loose(coll.db, item_id=plate, color_id=red, quantity=4, condition='used')['id']
    workbench.take_substitute(coll.db, cid, line, source, 2)
    assert quantity_of(coll, source) == 2
    before = everything(coll)

    result = dissolve(coll, cid)

    assert (result['moved'], result['damaged'], result['never_checked']) == (173, 0, 0)       # 162 bricks, 10 plates and the checked spare
    assert {k: r['quantity'] for k, r in loose(coll).items()} == {(brick, red, 'used'): 162, (plate, white, 'used'): 11, (plate, red, 'used'): 4}
    assert quantity_of(coll, source) == 4
    assert coll.db.execute('SELECT count(*) FROM copy_part_substitute').fetchone()[0] == 0
    moved, = coll.db.execute("SELECT * FROM stock WHERE archived_at IS NULL AND kind='minifigure'").fetchall()
    assert (moved['item_id'], moved['quantity'], moved['purchase_price']) == (present, 1, None)
    parts = {(r['item_id'], r['color_id']): (r['quantity'], r['missing'], r['damaged'])
             for r in coll.db.execute('SELECT * FROM stock_part WHERE stock_id=? AND retired_at IS NULL', (moved['id'],))}
    assert parts == {(brick, red): (2, 1, 0), (plate, white): (3, 0, 2)}

    undo.undo_event(coll.db, result['event_id'])
    restored(coll, before)


def test_dissolve_makes_one_loose_figure_for_each_that_is_present_and_shares_out_the_marks(coll):
    """Three figures, one missing with its 2 bricks; of the 4 bricks left 3 are missing."""
    cid = make_whole(coll)
    figure = add_figure(coll, cid, local_item(coll, 'minifigure', 'M', 'syn001'), quantity=3, missing=1)
    add_line(coll, cid, *key_of(coll, BRICK)[:2], 6, figure=figure, missing=5)
    dissolve(coll, cid)
    rows = coll.db.execute('''SELECT s.quantity AS figures,p.quantity,p.missing FROM stock s JOIN stock_part p ON p.stock_id=s.id AND p.retired_at IS NULL
                              WHERE s.archived_at IS NULL AND s.kind='minifigure' ''').fetchall()
    assert sorted(tuple(r) for r in rows) == [(1, 2, 1), (1, 2, 2)]


def dissolved_borrower(coll):
    """A donor lends 3 plates to a copy that is dissolved. Returns `(donor line, borrower, its line, lending id, result)`."""
    _, line = make_donor(coll)
    borrower, to_line = make_borrower(coll)
    lending_id, _ = lend(coll, line, 3, to_copy_part_id=to_line)
    return line, borrower, to_line, lending_id, dissolve(coll, borrower)


def test_a_return_after_the_borrowing_copy_is_dissolved_comes_out_of_loose_stock_once(coll):
    line, _, _, lending_id, result = dissolved_borrower(coll)
    named = loose(coll)[key_of(coll, PLATE)]
    row = lending_row(coll, lending_id)
    assert result['lendings_moved'] == 1
    assert (row['to_copy_part_id'], row['to_stock_id'], row['quantity'], row['ended_at']) == (None, named['id'], 3, None)
    assert named['quantity'] == 12

    ended(lending.end(coll.db, [lending_id], 'returned'), lending_id)

    assert quantity_of(coll, named['id']) == 9
    assert missing_of(coll, line) == 0


def test_undo_of_a_dissolve_waits_for_the_undo_of_a_return_and_then_puts_the_lending_back(coll):
    _, borrower, to_line, lending_id, result = dissolved_borrower(coll)
    returned = ended(lending.end(coll.db, [lending_id], 'returned'), lending_id)
    refused(coll, lambda: undo.undo_event(coll.db, result['event_id']), RETURN_FIRST, errors.UndoBlocked)

    undo.undo_event(coll.db, returned)
    undo.undo_event(coll.db, result['event_id'])
    assert (lending_row(coll, lending_id)['to_copy_part_id'], lending_row(coll, lending_id)['to_stock_id']) == (to_line, None)
    assert is_live(coll, borrower)
    assert missing_of(coll, to_line) == 0
    assert loose(coll) == {}


@pytest.mark.parametrize('side', ['donor', 'borrower'])
def test_undo_of_a_return_is_refused_once_either_copy_is_dissolved(coll, side):
    donor, line = make_donor(coll)
    borrower, to_line = make_borrower(coll)
    lending_id, _ = lend(coll, line, 3, to_copy_part_id=to_line)
    returned = ended(lending.end(coll.db, [lending_id], 'returned'), lending_id)
    if side == 'donor':
        build_state.set_one(coll.db, donor, 'disassembled')         # a parted-out copy cannot be parted out again
    dissolve(coll, donor if side == 'donor' else borrower)
    refused(coll, lambda: undo.undo_event(coll.db, returned), lending.DISSOLVED, errors.UndoBlocked)


def test_undo_of_a_return_says_why_the_donor_cannot_lend_the_parts_again(coll):
    donor, line = make_donor(coll)
    _, to_line = make_borrower(coll)
    lending_id, _ = lend(coll, line, 3, to_copy_part_id=to_line)
    returned = ended(lending.end(coll.db, [lending_id], 'returned'), lending_id)

    def again():
        undo.undo_event(coll.db, returned)
    coll.sql('UPDATE copy_part SET missing=10 WHERE id=?', (line,))
    refused(coll, again, lending.DONOR_SHORT, errors.UndoBlocked)
    coll.sql('UPDATE copy_part SET missing=0 WHERE id=?', (line,))
    build_state.set_one(coll.db, donor, 'built')
    refused(coll, again, lending.DONOR_CHANGED, errors.UndoBlocked)
    delete(coll, donor)
    refused(coll, again, lending.DONOR_DELETED, errors.UndoBlocked)


def test_undo_of_a_take_into_a_copy_that_was_dissolved_since_is_refused(coll):
    """The taken pieces are in loose stock again: putting them back on their old row too would count them twice."""
    cid, line = make_borrower(coll)
    storage, _ = ledger.storage_save(coll.db, None, 'Syn Box A')
    with transaction(coll.db):
        source = stock_module.add_loose(coll.db, item_id=coll.item('parts', PLATE[0]), color_id=coll.colour(PLATE[1]), quantity=3, condition='used',
                                        storage_id=storage)['id']
    taken = workbench.transfer(coll.db, source, cid, 'part', line, 3)
    dissolve(coll, cid)
    refused(coll, lambda: undo.undo_event(coll.db, taken), lending.DISSOLVED, errors.UndoBlocked)


def test_undo_of_a_figure_check_is_refused_once_the_copy_is_dissolved(coll):
    """Its receipt has no row of the copy, and dissolving leaves the figure's old lines as they were."""
    cid = make_whole(coll)
    figure = add_figure(coll, cid, local_item(coll, 'minifigure', 'M', 'syn001'))
    add_line(coll, cid, *key_of(coll, BRICK)[:2], 2, figure=figure, checked=0)
    mutate(coll.db, cid, 'start', figure=figure, order='largest')
    token = checker.figure_view(coll.db, cid, figure)['rows'][0]['token']
    mutate(coll.db, cid, 'answer', figure=figure, token=token, found=1)
    answer = coll.db.execute("SELECT max(id) FROM event WHERE entity_kind='part_check' AND field='save'").fetchone()[0]
    event = dissolve(coll, cid)['event_id']
    refused(coll, lambda: undo.undo_event(coll.db, answer), lending.DISSOLVED, errors.UndoBlocked)
    undo.undo_event(coll.db, event)
    undo.undo_event(coll.db, answer)                                # with the copy back it works as ever


def test_undo_of_giving_a_whole_stand_in_back_is_refused_once_the_copy_is_dissolved(coll):
    """The stand-in's row is gone, so only the old side of the receipt names the copy."""
    cid, line = make_borrower(coll)
    plate, red = coll.item('parts', PLATE[0]), coll.colour(BRICK[1])
    with transaction(coll.db):
        source = stock_module.add_loose(coll.db, item_id=plate, color_id=red, quantity=2, condition='used')['id']
    workbench.take_substitute(coll.db, cid, line, source, 2)
    workbench.give_back_substitute(coll.db, cid, line, plate, red, 2)
    given = coll.db.execute("SELECT max(id) FROM event WHERE entity_kind='workbench'").fetchone()[0]
    event = dissolve(coll, cid)['event_id']
    refused(coll, lambda: undo.undo_event(coll.db, given), lending.DISSOLVED, errors.UndoBlocked)
    undo.undo_event(coll.db, event)
    undo.undo_event(coll.db, given)
    assert quantity_of(coll, source) == 0


def test_undo_of_an_add_is_refused_once_its_copy_is_dissolved(coll):
    receipt = add_set(coll)
    [cid] = receipt['copies']
    event = dissolve(coll, cid)['event_id']
    before = everything(coll)

    refused(coll, lambda: undo.undo_event(coll.db, receipt['event_id']), lending.DISSOLVED, errors.UndoBlocked)
    assert everything(coll) == before
    assert not undo.is_undone(coll.db, receipt['event_id'])

    undo.undo_event(coll.db, event)                 # the dissolve first, then the Add
    undo.undo_event(coll.db, receipt['event_id'])
    assert not is_live(coll, cid)


@pytest.mark.parametrize('kind, field', [('add', 'receipt'), ('add', 'fetched'), ('import', 'receipt'), ('sync', 'receipt')])
def test_a_record_that_made_a_dissolved_copy_is_refused_by_kind(coll, kind, field):
    cid = make_whole(coll)
    event = dict(entity_kind=kind, field=field, entity_id='x', old_value=None, new_value=json.dumps(dict(copies=[cid])))
    lending.refuse_dissolved(coll.db, event)

    dissolve(coll, cid)
    with pytest.raises(ValueError, match=re.escape(lending.DISSOLVED)):
        lending.refuse_dissolved(coll.db, event)
    for shape in (dict(copies=3), dict(copies=[None, 4]), {}, [1], 'x'):         # an import counts its copies in some records
        lending.refuse_dissolved(coll.db, {**event, 'new_value': json.dumps(shape)})


def test_undo_of_a_dissolve_is_refused_after_a_later_lend_onto_a_moved_row(coll):
    event = dissolve(coll, make_whole(coll))['event_id']
    _, line = make_donor(coll)
    lending_id, _ = lend(coll, line, 2, to_loose=True)
    assert lending_row(coll, lending_id)['to_stock_id'] == loose(coll)[key_of(coll, PLATE)]['id']
    refused(coll, lambda: undo.undo_event(coll.db, event), collection.UNDO_CHANGED, errors.UndoBlocked)


def test_undo_of_a_dissolve_is_refused_after_a_later_change_of_a_moved_row(coll):
    event = dissolve(coll, make_whole(coll))['event_id']
    collection.save(coll.db, 'stock', [loose(coll)[key_of(coll, PLATE)]['id']], {'note': 'Syn note'})
    refused(coll, lambda: undo.undo_event(coll.db, event), collection.UNDO_CHANGED, errors.UndoBlocked)


def test_dissolve_of_1000_lines_issues_no_statement_per_line(coll):
    """A trigger repeats the text of its statement and a statement per line differs by its values, so different texts are counted."""
    colour = coll.colour(PLATE[1])
    numbers = [local_item(coll, 'part', 'P', f'syn{n}') for n in range(1000)]

    def run(lines):
        cid = make_whole(coll)
        with transaction(coll.db):
            for item in numbers[:lines]:
                store_copies._insert_part(coll.db, cid, None, item, colour, 0, 2)
        seen = set()
        coll.db.set_trace_callback(seen.add)
        try:
            start = time.perf_counter()
            result = dissolve(coll, cid)
            seconds = time.perf_counter() - start
        finally:
            coll.db.set_trace_callback(None)
        assert (result['moved'], result['never_checked']) == (174 + 2 * lines, 2 * lines)
        return len(seen), seconds

    small, _ = run(10)
    large, seconds = run(1000)
    assert large <= small + 10
    assert seconds < 5


def test_a_dissolved_copy_is_not_restored_only_its_undo_brings_it_back(coll):
    """A plain restore would leave its parts in loose stock and in the copy."""
    cid = make_whole(coll)
    before = state(coll)
    result = dissolve(coll, cid)
    refused(coll, lambda: collection.restore(coll.db, 'copy', cid), lending.DISSOLVED)
    workbench.undo(coll.db, result['event_id'])
    assert is_live(coll, cid) and state(coll)['copy'] == before['copy']
    delete(coll, cid)
    collection.restore(coll.db, 'copy', cid)                        # an ordinary delete after the Undo is restored as ever
    assert is_live(coll, cid)


@pytest.mark.parametrize('change,words', [('delete', lending.DONOR_DELETED), ('built', lending.DONOR_CHANGED)])
def test_undo_of_not_coming_back_needs_a_donor_that_can_still_lend(coll, change, words):
    donor, line = make_donor(coll)
    lending_id, _ = lend(coll, line, 2, to_loose=True)
    event = ended(lending.end(coll.db, [lending_id], 'not_coming_back'), lending_id)
    if change == 'delete':
        delete(coll, donor)
    else:
        build_state.set_many(coll.db, [donor], 'built')
    refused(coll, lambda: workbench.undo(coll.db, event), words)
    assert lending_row(coll, lending_id)['ended_as'] == 'not_coming_back'


# ---------- the API ----------

NO_COPY = '0' * 32
LENDING_FIELDS = {'id', 'copy_part_id', 'item_id', 'color_id', 'quantity', 'to_kind', 'to_copy_id', 'to_copy_part_id', 'to_stock_id', 'to_deleted',
                  'lent_at', 'ended_at', 'ended_as'}


@pytest.fixture
def api(v2):
    return v2


def api_lendings(api, cid):
    response = api_call(api, f'/copies/{cid}/lendings')
    assert response.status_code == 200, response.json
    return response.json['data']['lendings']


def api_done(response):
    """A write that succeeded with an event that can be undone. Returns its `data`."""
    assert response.status_code == 200, response.json
    assert response.json['event_id'] is not None
    assert response.json['undo_url'] == f"{PREFIX}/events/{response.json['event_id']}/undo"
    return response.json['data']


def api_undo(api, response):
    undone = api_write(api, response.json['undo_url'].removeprefix(PREFIX))
    assert undone.status_code in (200, 201), undone.json


def api_refused(coll, api, path, status, words, body=None):
    """The POST is refused with this status and these words, and writes nothing."""
    before, count = state(coll), events(coll)
    response = api_write(api, path, body=body)
    assert response.status_code == status, response.json
    assert words in response.json['detail']
    assert (state(coll), events(coll)) == (before, count)


def test_api_lend_to_a_copy_shows_on_both_copies_and_undo_takes_it_back(coll, api):
    donor, line = make_donor(coll)
    borrower, to_line = make_borrower(coll)
    before = state(coll)

    response = api_write(api, '/lendings', body={'copy_part_id': line, 'quantity': 2, 'to_copy_part_id': to_line})

    data = api_done(response)
    assert data == {'event_id': response.json['event_id'], 'message': 'Lent 2', 'lending_id': data['lending_id']}
    row, = api_lendings(api, donor)
    assert set(row) == LENDING_FIELDS and row['lent_at'] is not None
    assert {k: v for k, v in row.items() if k != 'lent_at'} == {
        'id': data['lending_id'], 'copy_part_id': line, 'item_id': coll.item('parts', PLATE[0]), 'color_id': coll.colour(PLATE[1]), 'quantity': 2,
        'to_kind': 'copy', 'to_copy_id': borrower, 'to_copy_part_id': to_line, 'to_stock_id': None, 'to_deleted': 0, 'ended_at': None, 'ended_as': None}
    assert api_lendings(api, borrower) == [row]
    assert missing_of(coll, to_line) == 1

    api_undo(api, response)
    assert api_lendings(api, donor) == api_lendings(api, borrower) == []
    assert state(coll) == before


def test_api_lend_to_loose_stock_names_the_stock_row(coll, api):
    donor, line = make_donor(coll)
    data = api_done(api_write(api, '/lendings', body={'copy_part_id': line, 'quantity': 5, 'to_loose': True}))
    row, = api_lendings(api, donor)
    assert (row['id'], row['to_kind'], row['to_copy_id'], row['to_copy_part_id'], row['to_deleted']) == (data['lending_id'], 'stock', None, None, 0)
    assert quantity_of(coll, row['to_stock_id']) == 5


def test_api_lend_refusals_are_readable_and_write_nothing(coll, api):
    donor, line = make_donor(coll)
    _, to_line = make_borrower(coll)
    api_refused(coll, api, '/lendings', 409, lending.DONOR_SHORT, {'copy_part_id': line, 'quantity': LENT + 1, 'to_loose': True})
    api_refused(coll, api, '/lendings', 409, 'Missing count changed', {'copy_part_id': line, 'quantity': 4, 'to_copy_part_id': to_line})
    api_refused(coll, api, '/lendings', 422, 'A copy cannot lend parts to itself',
                {'copy_part_id': line, 'quantity': 1, 'to_copy_part_id': line_id(coll, donor, BRICK)})


def test_api_lend_needs_exactly_one_target_and_a_quantity(coll, api):
    _, line = make_donor(coll)
    _, to_line = make_borrower(coll)
    for target in ({}, {'to_copy_part_id': to_line, 'to_loose': True}):
        api_refused(coll, api, '/lendings', 422, 'Choose one place to lend to', {'copy_part_id': line, 'quantity': 1, **target})
    api_refused(coll, api, '/lendings', 422, 'quantity', {'copy_part_id': line, 'quantity': 0, 'to_loose': True})
    api_refused(coll, api, '/lendings', 422, 'quantity', {'copy_part_id': line, 'to_loose': True})


def test_api_lendings_mark_a_deleted_copy_and_an_unknown_copy_is_404(coll, api):
    donor, line = make_donor(coll)
    borrower, to_line = make_borrower(coll)
    lend(coll, line, 1, to_copy_part_id=to_line)
    delete(coll, borrower)
    row, = api_lendings(api, donor)
    assert (row['to_copy_id'], row['to_deleted']) == (borrower, 1)
    assert api_lendings(api, borrower) == [row]
    assert api_call(api, f'/copies/{NO_COPY}/lendings').status_code == 404


def test_api_part_out_keep_sets_the_state_and_undo_restores_it(coll, api):
    cid = make_whole(coll)
    before = state(coll)
    response = api_write(api, f'/copies/{cid}/part-out', body={'mode': 'keep'})
    assert api_done(response) == {'event_id': response.json['event_id'], 'message': 'Parted out', 'moved': 0, 'damaged': 0, 'never_checked': 0,
                                  'lendings_moved': 0}
    assert api_call(api, f'/copies/{cid}').json['data']['build_state'] == 'parted_out'
    api_undo(api, response)
    assert state(coll) == before


def test_api_part_out_dissolve_counts_what_moved_and_undo_restores_the_rows(coll, api):
    donor, line = make_donor(coll)
    borrower, to_line = make_borrower(coll)
    coll.sql('UPDATE copy_part SET checked=1 WHERE copy_id=? AND retired_at IS NULL', (borrower,))
    lend(coll, line, 3, to_copy_part_id=to_line)
    before, loose_before = state(coll), loose(coll)

    response = api_write(api, f'/copies/{borrower}/part-out', body={'mode': 'dissolve'})

    assert api_done(response) == {'event_id': response.json['event_id'], 'message': 'Parted out', 'moved': 174, 'damaged': 0, 'never_checked': 0,
                                  'lendings_moved': 1}
    assert not is_live(coll, borrower)
    row, = api_lendings(api, donor)
    assert (row['to_kind'], row['to_stock_id']) == ('stock', loose(coll)[key_of(coll, PLATE)]['id'])

    api_undo(api, response)
    after = state(coll)
    assert {t: after[t] for t in TABLES if t != 'stock'} == {t: before[t] for t in TABLES if t != 'stock'}
    assert loose(coll) == loose_before


def test_api_part_out_refusals_are_readable_and_write_nothing(coll, api):
    donor, line = make_donor(coll)
    whole, sealed, gone = make_whole(coll), make_whole(coll), make_whole(coll)
    coll.sql("UPDATE copy SET build_state=NULL,completeness='sealed',completeness_source='manual' WHERE id=?", (sealed,))
    delete(coll, gone)
    api_refused(coll, api, f'/copies/{donor}/part-out', 422, lending.PARTED_OUT, {'mode': 'keep'})
    lend(coll, line, 2, to_loose=True)
    api_refused(coll, api, f'/copies/{donor}/part-out', 422, build_state.LENT, {'mode': 'dissolve'})
    api_refused(coll, api, f'/copies/{sealed}/part-out', 422, build_state.SEALED, {'mode': 'keep'})
    api_refused(coll, api, f'/copies/{whole}/part-out', 422, 'keep', {'mode': 'sell'})
    api_refused(coll, api, f'/copies/{gone}/part-out', 409, 'This copy is archived', {'mode': 'keep'})
    api_refused(coll, api, f'/copies/{NO_COPY}/part-out', 404, 'No such copy', {'mode': 'keep'})


def test_api_return_all_brings_back_what_the_copy_lent_under_one_event(coll, api):
    donor, line = make_donor(coll)
    borrower, to_line = make_borrower(coll)
    other_donor, other_line = make_donor(coll)
    first, _ = lend(coll, line, 2, to_copy_part_id=to_line)
    second, _ = lend(coll, line, 1, to_loose=True)
    others, _ = lend(coll, other_line, 1, to_copy_part_id=to_line)
    before = state(coll)

    response = api_write(api, f'/copies/{donor}/lendings/return-all')

    assert api_done(response) == {'ended': [first, second], 'refused': []}
    assert api_lendings(api, donor) == []
    assert [r['id'] for r in api_lendings(api, borrower)] == [r['id'] for r in api_lendings(api, other_donor)] == [others]
    assert missing_of(coll, to_line) == 2
    api_undo(api, response)
    assert state(coll) == before


def test_api_return_all_names_what_stays_and_is_a_conflict_when_nothing_came_back(coll, api):
    donor, line = make_donor(coll)
    borrower, to_line = make_borrower(coll)
    first, _ = lend(coll, line, 2, to_copy_part_id=to_line)
    second, _ = lend(coll, line, 1, to_copy_part_id=to_line)
    reason, path = f'Not returned: this part is no longer in {set_name(coll, borrower)}.', f'/copies/{donor}/lendings/return-all'
    coll.mark(borrower, *PLATE, missing=10, checked=1)              # room for the first lending only
    assert api_done(api_write(api, path)) == {'ended': [first], 'refused': [{'id': second, 'reason': reason}]}
    assert [r['id'] for r in api_lendings(api, donor)] == [second]
    api_refused(coll, api, path, 409, reason)


def test_api_return_all_with_nothing_lent_is_an_answer_without_an_event(coll, api):
    """What was lent to the copy is not returned by it: that is the lending copy's to bring back."""
    _, line = make_donor(coll)
    borrower, to_line = make_borrower(coll)
    lending_id, _ = lend(coll, line, 1, to_copy_part_id=to_line)
    before = state(coll)
    response = api_write(api, f'/copies/{borrower}/lendings/return-all')
    assert response.status_code == 200, response.json
    assert response.json['data'] == {'ended': [], 'refused': []}
    assert response.json['event_id'] is None and response.json['undo_url'] is None
    assert state(coll) == before
    assert [r['id'] for r in api_lendings(api, borrower)] == [lending_id]
    api_refused(coll, api, f'/copies/{NO_COPY}/lendings/return-all', 404, 'No such copy')


@pytest.mark.parametrize('action,ended_as,at_donor,at_borrower', [('return', 'returned', 0, 3), ('not-coming-back', 'not_coming_back', 3, 0)])
def test_api_end_of_one_lending_marks_the_right_side_and_undo_restores(coll, api, action, ended_as, at_donor, at_borrower):
    donor, line = make_donor(coll)
    _, to_line = make_borrower(coll)
    lending_id, _ = lend(coll, line, 3, to_copy_part_id=to_line)
    before = state(coll)

    response = api_write(api, f'/lendings/{lending_id}/{action}')

    assert api_done(response) == {'ended': [lending_id]}
    assert lending_row(coll, lending_id)['ended_as'] == ended_as
    assert (missing_of(coll, line), missing_of(coll, to_line)) == (at_donor, at_borrower)
    assert api_lendings(api, donor) == []
    api_refused(coll, api, f'/lendings/{lending_id}/{action}', 409, 'This lending has already ended.')
    api_refused(coll, api, f'/lendings/{lending_id + 1000}/{action}', 404, 'No such lending')

    api_undo(api, response)
    assert state(coll) == before


def test_api_return_without_the_parts_is_a_readable_conflict(coll, api):
    _, line = make_donor(coll)
    borrower, to_line = make_borrower(coll)
    from_copy, _ = lend(coll, line, 3, to_copy_part_id=to_line)
    from_loose, _ = lend(coll, line, 5, to_loose=True)
    coll.mark(borrower, *PLATE, missing=12, checked=1)
    coll.sql('UPDATE stock SET quantity=3 WHERE id=?', (lending_row(coll, from_loose)['to_stock_id'],))
    api_refused(coll, api, f'/lendings/{from_copy}/return', 409, f'Not returned: these parts are no longer in {set_name(coll, borrower)}.')
    api_refused(coll, api, f'/lendings/{from_loose}/return', 409, NO_STOCK)


def test_api_restore_of_a_dissolved_copy_and_return_all_of_a_deleted_one_are_conflicts(coll, api):
    whole, gone = make_whole(coll), make_whole(coll)
    api_done(api_write(api, f'/copies/{whole}/part-out', body={'mode': 'dissolve'}))
    api_refused(coll, api, f'/copies/{whole}/restore', 409, lending.DISSOLVED)
    delete(coll, gone)
    api_refused(coll, api, f'/copies/{gone}/lendings/return-all', 409, 'This copy is archived')


@pytest.mark.parametrize('body', [{'copy_part_id': 2 ** 63, 'to_loose': True}, {'copy_part_id': 1, 'to_copy_part_id': 2 ** 63},
                                  {'copy_part_id': -2 ** 63 - 1, 'to_loose': True}, {'copy_part_id': 1, 'to_copy_part_id': -2 ** 63 - 1},
                                  {'copy_part_id': 0, 'to_loose': True}, {'copy_part_id': 1, 'to_copy_part_id': -1}])
def test_api_lend_refuses_an_id_no_line_can_have(coll, api, body):
    api_refused(coll, api, '/lendings', 422, '', dict(body, quantity=1))


def api_write_requests(coll):
    """`{name: (path, body)}` of a valid request to each write route."""
    donor, line = make_donor(coll)
    _, to_line = make_borrower(coll)
    lending_id, _ = lend(coll, line, 2, to_copy_part_id=to_line)
    return {'lend': ('/lendings', {'copy_part_id': line, 'quantity': 1, 'to_loose': True}),
            'part-out': (f'/copies/{make_whole(coll)}/part-out', {'mode': 'dissolve'}),
            'return-all': (f'/copies/{donor}/lendings/return-all', None),
            'return': (f'/lendings/{lending_id}/return', None),
            'not-coming-back': (f'/lendings/{lending_id}/not-coming-back', None)}


API_WRITES = ['lend', 'part-out', 'return-all', 'return', 'not-coming-back']


@pytest.mark.parametrize('name', API_WRITES)
def test_api_repeated_key_replays_the_answer_and_writes_no_second_event(coll, api, name):
    path, body = api_write_requests(coll)[name]
    first = api_write(api, path, body=body, key='lending-1')
    api_done(first)
    after, count = state(coll), events(coll)
    again = api_write(api, path, body=body, key='lending-1')
    assert again.status_code == first.status_code
    assert (first.json['idempotent_replay'], again.json['idempotent_replay']) == (False, True)
    assert (again.json['data'], again.json['event_id']) == (first.json['data'], first.json['event_id'])
    assert (state(coll), events(coll)) == (after, count)


@pytest.mark.parametrize('name', API_WRITES)
def test_api_read_only_token_cannot_write(coll, pair, api, name):
    path, body = api_write_requests(coll)[name]
    reader = stored_token(pair, ['read'])
    before, count = state(coll), events(coll)
    assert api_write(api, path, body=body, token=reader).status_code == 403
    assert (state(coll), events(coll)) == (before, count)


def test_api_read_only_token_reads_the_lendings(coll, pair, api):
    donor, line = make_donor(coll)
    lending_id, _ = lend(coll, line, 1, to_loose=True)
    response = api_call(api, f'/copies/{donor}/lendings', token=stored_token(pair, ['read']))
    assert response.status_code == 200
    assert [r['id'] for r in response.json['data']['lendings']] == [lending_id]


# ---------- the bulk change of the build state ----------

def test_bulk_build_state_skips_a_parted_out_copy_whose_parts_are_lent(coll):
    donor = make_whole(coll)
    lending.part_out(coll.db, donor, 'keep')
    other, to_line = make_borrower(coll)
    lend(coll, line_id(coll, donor, PLATE), 2, to_copy_part_id=to_line)
    build_state.set_one(coll.db, other, 'disassembled')             # a built copy would have nothing to change

    result = build_state.set_many(coll.db, [donor, other], 'built')

    assert result['skipped'] == [dict(copy_id=donor, reason=build_state.LENT)]
    assert result['changed'] == [other]
    states = {r['id']: r['build_state'] for r in coll.db.execute('SELECT id,build_state FROM copy WHERE id IN (?,?)', (donor, other))}
    assert states == {donor: 'parted_out', other: 'built'}
