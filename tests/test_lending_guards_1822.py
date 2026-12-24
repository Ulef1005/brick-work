"""Lent parts are safe from every other change (#1822): the check asks only for what is there, and a change that would lose a lending is refused.

The donor is the copy of `test_lent_parts_1821`: 174 parts, 162 of 3001 red (2 missing) and 12 of 3023 white. A lending is written by direct SQL.
Every refusal also proves that the lendings and the donor's lines are as they were. Invented data, no network."""
from contextlib import closing, contextmanager
import re
import sqlite3

import pytest

from brickwork.core import add, admin, build_scout, build_state, checker, collection, completeness, errors, lending, own_import, undo
from brickwork.core.connect import connect
from brickwork.core.sync import removal
from brickwork.core.transaction import transaction
from brickwork.store4 import copies, jobs, merge, pending, variant
from brickwork.store4.errors import MergeRefused, Store4Error
from tests.api2 import v2, world, write  # noqa: F401  (fixtures)
from tests.app4 import STAMP, Coll, app4, client, coll, make_pair, pair  # noqa: F401  (fixtures)
from tests.test_build_scout import W
from tests.test_lent_parts_1821 import (
    BRICK, LENT, PLATE, SET, TOTAL, bar_of, export_collection, fresh_collection, import_copy, lend, line_id, make_copy, progress_of,
)
from tests.test_set_scoring import SYN

COPY_LENT = 'Parts of this copy are lent · return them first'
LINE_LENT = 'Parts of this line are lent · return them first'
STOCK_LENT = 'This loose stock has lent parts · return them first'
BORROWED = 'This copy has parts lent to it · return them first'
ROW_CHANGED = 'Item changed · undo the later save first'
IMPORT_CHANGED = 'Something from this import has changed since · undo the later change first'
REFUSALS = (errors.BrickWorkError, Store4Error, ValueError)      # the app's own refusals; a raw database error is none of them
LATEST = {'source': 'rebrickable', 'version': None}


# ---------- helpers ----------

def lending_rows(coll):
    return [tuple(r) for r in coll.db.execute('SELECT * FROM copy_lending ORDER BY id')]


def line_rows(coll, cid):
    return [tuple(r) for r in coll.db.execute('SELECT * FROM copy_part WHERE copy_id=? AND retired_at IS NULL ORDER BY id', (cid,))]


@contextmanager
def refused(coll, donor, sentence, kind=REFUSALS):
    """The block is refused with the sentence, and the lendings and the donor's lines stay as they were. Yields pytest's exception info."""
    before = lending_rows(coll), line_rows(coll, donor)
    assert before[0], 'the test must have a lending'
    with pytest.raises(kind, match=re.escape(sentence)) as caught:
        yield caught
    assert lending_rows(coll) == before[0], 'the refusal changed a lending'
    assert line_rows(coll, donor) == before[1], 'the refusal changed a line of the donor'


def make_lender(coll, quantity=LENT):
    """A donor that lent pieces of its 3023 line to loose stock. Returns `(copy id, line id)`."""
    donor = make_copy(coll)
    line = line_id(coll, donor, PLATE)
    lend(coll, line, quantity)
    return donor, line


def make_borrower(coll):
    """A copy that borrowed 3 pieces of a donor's 3023 line. Returns `(donor id, borrower id)`."""
    donor, borrower = make_copy(coll), coll.add_copy('1000-1')
    lend(coll, line_id(coll, donor, PLATE), 3, to_line=line_id(coll, borrower, PLATE))
    return donor, borrower


def return_all(coll):
    coll.sql("UPDATE copy_lending SET ended_at=?, ended_as='returned'", (STAMP,))


def switch(coll, cid):
    """Take the catalogue's list; the quantities of `make_copy` differ from it, so there is always something to switch."""
    with transaction(coll.db):
        return copies.switch_part_list_in(coll.db, cid, LATEST, via='app')


def archived(coll, cid):
    return coll.db.execute('SELECT archived_at FROM copy WHERE id=?', (cid,)).fetchone()[0] is not None


def state_of(coll, cid):
    return coll.db.execute('SELECT build_state FROM copy WHERE id=?', (cid,)).fetchone()[0]


def seal(coll, cid):
    copy = coll.db.execute('SELECT * FROM copy WHERE id=?', (cid,)).fetchone()
    values = {k: copy[k] for k in ('condition', 'storage_id', 'place_id', 'note')}
    collection.save(coll.db, 'copy', [cid], dict(values, completeness='sealed', completeness_source='manual'))


# ---------- the shared questions ----------

def test_donor_borrower_and_stock_are_told_apart_until_the_parts_are_back(coll):
    donor, borrower = make_borrower(coll)
    assert (lending.copy_has_open_lendings(coll.db, donor), lending.borrows_open(coll.db, donor)) == (True, False)
    assert (lending.copy_has_open_lendings(coll.db, borrower), lending.borrows_open(coll.db, borrower)) == (False, True)

    lend(coll, line_id(coll, donor, PLATE), 1)
    stock = coll.db.execute('SELECT to_stock_id FROM copy_lending WHERE to_stock_id IS NOT NULL').fetchone()[0]
    assert lending.stock_is_lent(coll.db, stock)

    return_all(coll)
    assert not lending.copy_has_open_lendings(coll.db, donor)
    assert not lending.borrows_open(coll.db, borrower)
    assert not lending.stock_is_lent(coll.db, stock)


def test_only_a_lending_trigger_counts_as_a_lending_refusal(coll):
    donor, line = make_lender(coll)
    with pytest.raises(sqlite3.IntegrityError) as caught:
        coll.sql('UPDATE copy_part SET missing=1 WHERE id=? AND retired_at IS NULL', (line,))
    assert lending.is_lending_refusal(caught.value)
    assert not lending.is_lending_refusal(sqlite3.IntegrityError(LINE_LENT))       # the words alone, not from a trigger
    assert not lending.is_lending_refusal(ValueError(LINE_LENT))


# ---------- the check page ----------

def test_check_never_asks_for_a_line_lent_completely_and_its_numbers_add_up(coll):
    donor, line = make_lender(coll)
    view = checker.view(coll.db, donor)
    for rows in (view['rows'], checker.rows(coll.db, donor)):
        assert line not in [r['id'] for r in rows if r['kind'] == 'part'], 'the check asks for a lent line'

    asked = [r for r in view['rows'] if r['kind'] == 'part']
    quantity, missing = sum(r['quantity'] for r in asked), sum(r['missing'] for r in asked)
    assert (quantity - missing, missing, view['lent']) == (160, 2, LENT)
    bar = bar_of(coll, donor)
    assert (bar[0], bar[1], bar[6], bar[2]) == (160, 2, LENT, TOTAL)
    assert bar[0] + bar[1] + bar[6] == quantity + view['lent'] == TOTAL


def test_check_asks_for_the_rest_of_a_line_lent_in_part(coll):
    donor, line = make_lender(coll, 5)
    row, = [r for r in checker.rows(coll.db, donor) if r['kind'] == 'part' and r['id'] == line]
    assert (row['quantity'], row['lent']) == (7, 5)


def test_missing_above_the_rest_is_refused(coll):
    donor, line = make_lender(coll, 5)
    with refused(coll, donor, LINE_LENT, errors.ValidationFailed):
        checker.mark(coll.db, donor, [(f'p:{line}', dict(missing=8))])
    with refused(coll, donor, LINE_LENT, errors.ValidationFailed):
        checker.save_missing(coll.db, donor, [dict(id=line, missing=8)])


def test_a_pull_stops_at_the_pieces_that_are_not_lent(coll):
    donor, line = make_lender(coll, 5)
    before = lending_rows(coll)
    checker.mark_pulled(coll.db, donor, [(f'p:{line}', dict(missing=10))])
    assert coll.db.execute('SELECT missing FROM copy_part WHERE id=? AND retired_at IS NULL', (line,)).fetchone()[0] == 7
    assert lending_rows(coll) == before


def test_a_check_finishes_without_the_line_lent_completely(coll):
    donor, line = make_lender(coll)
    before = lending_rows(coll)
    steps = [r for r in checker.rows(coll.db, donor) if r['kind'] != 'spare']
    session = checker.write(coll.db, donor, dict(action='start', operation='start'))['session']['id']
    for n, r in enumerate(steps):
        checker.write(coll.db, donor, dict(action='answer', operation=f'answer-{n}', session=session, token=r['token'], found=r['quantity'] - r['missing']))
    done = checker.write(coll.db, donor, dict(action='finish', operation='finish', session=session, checked=True))

    assert done['session']['finished'] and done['progress']['remaining'] == 0
    p = progress_of(coll, donor)
    assert (p['found'], p['missing_pieces'], p['lent'], p['to_check']) == (160, 2, LENT, 0)
    assert completeness.shown(coll.db, [donor]) == {donor: 'incomplete'}
    assert lending_rows(coll) == before


# ---------- undo ----------

def test_undo_of_an_older_check_cannot_bring_back_more_missing_than_the_rest(coll):
    donor = make_copy(coll)
    line = line_id(coll, donor, PLATE)
    checker.mark(coll.db, donor, [(f'p:{line}', dict(missing=10))])
    event = checker.mark(coll.db, donor, [(f'p:{line}', dict(missing=0))])
    lend(coll, line, 5)
    with refused(coll, donor, LINE_LENT, errors.UndoBlocked):
        undo.undo_event(coll.db, event)
    assert not undo.is_undone(coll.db, event)


def test_undo_of_a_part_list_switch_is_refused_when_the_copy_is_a_donor_now(coll):
    donor = make_copy(coll)
    event = switch(coll, donor)['event_id']
    lend(coll, line_id(coll, donor, PLATE), 1)
    with refused(coll, donor, COPY_LENT, errors.UndoBlocked):
        undo.undo_event(coll.db, event)
    assert not undo.is_undone(coll.db, event)


def test_undo_of_a_part_list_switch_is_refused_when_the_copy_is_a_borrower_now(coll):
    donor, borrower = make_copy(coll), make_copy(coll, build_state='built')
    event = switch(coll, borrower)['event_id']
    lend(coll, line_id(coll, donor, PLATE), 1, to_line=line_id(coll, borrower, PLATE))
    lines = line_rows(coll, borrower)
    with refused(coll, donor, BORROWED, errors.UndoBlocked):
        undo.undo_event(coll.db, event)
    assert line_rows(coll, borrower) == lines
    assert not undo.is_undone(coll.db, event)


def test_undo_of_a_build_state_change_is_refused_only_while_parts_are_lent(coll, monkeypatch):
    """The Undo would take the donor from parted out back to built. `set_many` does not offer parted out, so the test allows it, to get
    the real receipt of such a change. The undoer may answer with its general sentence, so the second half proves that the lending is
    what refused it: once the parts are back, the same Undo works."""
    monkeypatch.setattr(build_state, 'SETTABLE', (*build_state.SETTABLE, 'parted_out'))
    donor = make_copy(coll, build_state='built')
    event = build_state.set_many(coll.db, [donor], 'parted_out')['event_id']
    assert state_of(coll, donor) == 'parted_out'
    lend(coll, line_id(coll, donor, PLATE), LENT)
    with refused(coll, donor, 'first', errors.UndoBlocked) as caught:
        undo.undo_event(coll.db, event)
    assert str(caught.value) in (build_state.LENT, COPY_LENT, ROW_CHANGED)
    assert state_of(coll, donor) == 'parted_out'
    assert not undo.is_undone(coll.db, event)

    return_all(coll)
    undo.undo_event(coll.db, event)
    assert state_of(coll, donor) == 'built'
    assert undo.is_undone(coll.db, event)


def add_set(coll):
    """Add one copy of the set through review and confirm, as the Add page does. Returns the saved receipt, with its `event_id`."""
    proposal = add.resolve(coll.db, [dict(item_id=coll.item('sets', SET))], 'owned')['items']
    rows = add.validate_edits(coll.db, proposal, [dict(decision='another')])
    receipt, = add.confirm(coll.db, rows, batch='lent-1822', via='app')
    return receipt


def undo_waits_for_the_parts(coll, cid, donor, event, sentence):
    """The Undo is refused with the sentence and `cid` stays; once the parts are back the same Undo works, so the lending is what refused it."""
    with refused(coll, donor, sentence, errors.UndoBlocked):
        undo.undo_event(coll.db, event)
    assert not archived(coll, cid)
    assert not undo.is_undone(coll.db, event)

    return_all(coll)
    undo.undo_event(coll.db, event)
    assert archived(coll, cid)


def test_undo_of_an_import_is_refused_while_parts_of_its_copy_are_lent(coll, tmp_path):
    """The import is the one of Brick Work's own file, with the setup of `test_import_keeps_the_build_state_of_a_parted_out_copy` in
    test_lent_parts_1821: its Undo shares `archive_copies` with the other import."""
    source = make_copy(coll, missing=0)
    content = export_collection(coll)
    with closing(connect(fresh_collection(tmp_path))) as db:
        applied, cid = import_copy(db, content, source)
        target = Coll(db)
        lend(target, line_id(target, cid, PLATE), 2)
        undo_waits_for_the_parts(target, cid, cid, applied['event_id'], IMPORT_CHANGED)


def test_undo_of_an_add_is_refused_while_its_copy_has_borrowed_parts(coll):
    """The Undo of Add has its own sentence, 'Item changed ...', not the one of the sync (`removal.CHANGED`)."""
    donor = make_copy(coll)
    receipt = add_set(coll)
    cid, = receipt['copies']
    lend(coll, line_id(coll, donor, PLATE), 1, to_line=line_id(coll, cid, PLATE))
    undo_waits_for_the_parts(coll, cid, donor, receipt['event_id'], ROW_CHANGED)


@pytest.mark.parametrize('side', ['donor', 'borrower'])
def test_undo_of_a_sync_pull_is_refused_while_its_copy_lent_or_borrowed_parts(coll, side):
    """No pull runs here: the receipt event is built by hand with the keys `_undo_pull` reads, for a copy that Add made. A real pull
    needs the fake Rebrickable and the store of test_bw_sync."""
    cid, = add_set(coll)['copies']
    if side == 'donor':
        coll.sql("UPDATE copy SET build_state='parted_out' WHERE id=?", (cid,))      # before the guard, so it is no later change
    guard = dict(coll.db.execute('SELECT * FROM copy WHERE id=?', (cid,)).fetchone())
    receipt = dict(source='rebrickable', plan='plan-1822', copies=[cid], guards={cid: guard}, stock=[], wishes=[], flag=None,
                   baseline_before=None, baseline_changed={})
    with transaction(coll.db):
        event = admin.audit_returning_id(coll.db, 'sync:plan-1822', 'receipt', None, receipt, via='app', actor=None)

    if side == 'donor':
        donor = cid
        lend(coll, line_id(coll, cid, PLATE), 1)
    else:
        donor = make_copy(coll)
        lend(coll, line_id(coll, donor, PLATE), 1, to_line=line_id(coll, cid, PLATE))
    undo_waits_for_the_parts(coll, cid, donor, event, removal.CHANGED)


def test_undo_lets_any_other_database_error_through(coll, monkeypatch):
    donor, _ = make_lender(coll)
    event = checker.mark(coll.db, donor, [(f'p:{line_id(coll, donor, BRICK)}', dict(missing=1))])

    def broken(db, event, via, actor):
        raise sqlite3.IntegrityError('UNIQUE constraint failed: x')

    monkeypatch.setitem(undo.REGISTRY, ('part_check', 'save'), undo.Undoer(broken))
    with refused(coll, donor, 'UNIQUE constraint failed: x', sqlite3.IntegrityError):
        undo.undo_event(coll.db, event)


# ---------- the donor ----------

def test_a_donor_cannot_be_deleted_alone_or_with_others(coll):
    donor, _ = make_lender(coll)
    other = make_copy(coll)
    for ids in ([donor], [other, donor]):
        with refused(coll, donor, COPY_LENT):
            collection.save(coll.db, 'copy', ids, {}, archive=True)
        assert not archived(coll, donor) and not archived(coll, other)


def test_a_donor_cannot_be_sealed(coll):
    donor, _ = make_lender(coll)
    with refused(coll, donor, COPY_LENT):
        seal(coll, donor)
    assert coll.db.execute('SELECT completeness FROM copy WHERE id=?', (donor,)).fetchone()[0] != 'sealed'


@pytest.mark.parametrize('state', ['built', 'in_progress', 'disassembled'])
def test_a_donor_keeps_its_build_state(coll, state):
    donor, _ = make_lender(coll)
    with refused(coll, donor, build_state.LENT, ValueError):
        build_state.set_one(coll.db, donor, state)
    assert state_of(coll, donor) == 'parted_out'


@pytest.mark.parametrize('state', ['built', 'in_progress', 'disassembled'])
def test_a_bulk_build_state_skips_the_donor_and_says_why(coll, state):
    donor, _ = make_lender(coll)
    before = lending_rows(coll), line_rows(coll, donor)
    skipped = str(build_state.set_many(coll.db, [donor], state)['skipped'])
    assert donor in skipped and build_state.LENT in skipped
    assert state_of(coll, donor) == 'parted_out'
    assert (lending_rows(coll), line_rows(coll, donor)) == before


# ---------- the part list, on both sides ----------

def test_the_part_list_of_a_donor_and_of_a_borrower_stays(coll):
    donor, borrower = make_borrower(coll)
    lines = line_rows(coll, borrower)
    for cid, sentence in ((donor, COPY_LENT), (borrower, BORROWED)):
        with refused(coll, donor, sentence, copies.NothingToSwitch):
            switch(coll, cid)
    assert line_rows(coll, borrower) == lines


def test_bricklinks_list_cannot_be_requested_for_a_donor_or_a_borrower(coll, monkeypatch):
    monkeypatch.setattr(jobs, '_configured', lambda provider: True)
    donor, borrower = make_borrower(coll)
    for cid, sentence in ((donor, COPY_LENT), (borrower, BORROWED)):
        with refused(coll, donor, sentence, Store4Error):
            with transaction(coll.db):
                pending.request_bricklink_in(coll.db, cid, via='app')
        assert coll.db.execute('SELECT inventory_pending FROM copy WHERE id=?', (cid,)).fetchone()[0] is None


# ---------- sync removal and the borrower ----------

def test_a_sync_removal_sees_donor_and_borrower_as_in_use(coll):
    donor, borrower = make_borrower(coll)
    assert removal.in_use(coll.db, donor)
    assert removal.in_use(coll.db, borrower)


def test_a_person_can_delete_a_borrower_and_the_lending_stays(coll):
    donor, borrower = make_borrower(coll)
    before = lending_rows(coll), line_rows(coll, donor)
    collection.save(coll.db, 'copy', [borrower], {}, archive=True)
    assert archived(coll, borrower)
    assert (lending_rows(coll), line_rows(coll, donor)) == before


# ---------- import ----------

def test_an_import_into_the_donors_collection_keeps_the_lendings_open(coll):
    make_lender(coll, 2)
    before = lending_rows(coll)
    planned = own_import.plan(coll.db, export_collection(coll))
    own_import.apply(coll.db, planned['id'], queue=False)
    assert lending_rows(coll) == before


# ---------- nothing lent changes nothing ----------

def test_a_copy_without_lending_can_be_deleted_sealed_and_switched(coll):
    deleted, sealed, switched = make_copy(coll), coll.add_copy(SET), make_copy(coll)
    collection.save(coll.db, 'copy', [deleted], {}, archive=True)
    assert archived(coll, deleted)
    seal(coll, sealed)
    assert coll.db.execute('SELECT completeness FROM copy WHERE id=?', (sealed,)).fetchone()[0] == 'sealed'
    event = switch(coll, switched)['event_id']
    undo.undo_event(coll.db, event)
    assert undo.is_undone(coll.db, event)


def test_the_check_of_a_copy_without_lending_counts_every_line(coll):
    cid = make_copy(coll)
    view = checker.view(coll.db, cid)
    asked = [r for r in view['rows'] if r['kind'] == 'part']
    assert (sum(r['quantity'] for r in asked), sum(r['missing'] for r in asked)) == (TOTAL, 2)
    assert 'lent' not in view and all('lent' not in r for r in asked)
    assert bar_of(coll, cid)[:3] == [172, 2, TOTAL]


# ---------- merges and the change of a variant ----------

def test_a_stock_merge_takes_the_lending_along_to_the_row_that_stays(coll):
    """The lending names the row the pieces went to, is still open, and is otherwise as it was."""
    donor = make_copy(coll)
    plate, white = coll.item('parts', PLATE[0]), coll.colour(PLATE[1])
    local = coll.local('part', 'Syn Local Plate', born_key='syn-local-plate')
    loose = coll.add_stock('part', local, colour=white, quantity=3)
    lend(coll, line_id(coll, donor, PLATE), 3)                      # `lend` uses the one stock row there is, so the twin comes after it
    twin = coll.add_stock('part', plate, colour=white, quantity=2)
    before = dict(coll.db.execute('SELECT * FROM copy_lending').fetchone())
    assert before['to_stock_id'] == loose and before['ended_at'] is None

    merge.merge(coll.db, local, plate, via='cli')

    assert coll.db.execute('SELECT archived_at FROM stock WHERE id=?', (loose,)).fetchone()[0] is not None
    assert tuple(coll.db.execute('SELECT quantity, archived_at FROM stock WHERE id=?', (twin,)).fetchone()) == (5, None)
    after, = [dict(r) for r in coll.db.execute('SELECT * FROM copy_lending')]
    assert after == dict(before, to_stock_id=twin)
    assert coll.db.execute('''SELECT count(*) FROM copy_lending l JOIN stock s ON s.id=l.to_stock_id
                              WHERE l.ended_at IS NULL AND s.archived_at IS NOT NULL''').fetchone()[0] == 0


@pytest.mark.parametrize('lent', ['loser', 'survivor'])
def test_an_item_merge_is_refused_when_one_of_two_double_lines_is_lent(coll, lent):
    """Whichever of the two lines is lent, the merge says so and writes nothing."""
    donor = make_copy(coll)
    plate, white = coll.item('parts', PLATE[0]), coll.colour(PLATE[1])
    local = coll.local('part', 'Syn Local Plate', born_key='syn-local-plate')
    lines = dict(loser=line_id(coll, donor, BRICK), survivor=line_id(coll, donor, PLATE))
    coll.sql('UPDATE copy_part SET item_id=?, color_id=? WHERE id=? AND retired_at IS NULL', (local, white, lines['loser']))      # now a double of the 3023 line
    lend(coll, lines[lent], 3)
    with refused(coll, donor, LINE_LENT, MergeRefused):
        merge.merge(coll.db, local, plate, via='cli')
    assert coll.db.execute('SELECT merged_into FROM item WHERE id=?', (local,)).fetchone()[0] is None


def test_an_item_merge_without_double_lines_keeps_the_lending_on_its_lines(coll):
    """The lent line changes its item but keeps its id, so both ends of the lending are still live lines."""
    donor, borrower = make_borrower(coll)
    plate = coll.item('parts', PLATE[0])
    local = coll.local('part', 'Syn Local Plate', born_key='syn-local-plate')
    line, to_line = line_id(coll, donor, PLATE), line_id(coll, borrower, PLATE)
    coll.sql('UPDATE copy_part SET item_id=? WHERE id=? AND retired_at IS NULL', (local, line))
    before = lending_rows(coll)

    merge.merge(coll.db, local, plate, via='cli')

    assert lending_rows(coll) == before
    row = coll.db.execute('SELECT copy_part_id, to_copy_part_id, ended_at FROM copy_lending').fetchone()
    assert tuple(row) == (line, to_line, None)
    assert (line_id(coll, donor, PLATE), line_id(coll, borrower, PLATE)) == (line, to_line)       # live lines, both of the survivor


def test_a_variant_change_keeps_the_lent_line_and_its_lending(coll):
    """The line moves to the other item under its own id, and the lending on it stays open."""
    donor, line = make_lender(coll, 5)
    plate, brick = coll.item('parts', PLATE[0]), coll.item('parts', BRICK[0])
    before = lending_rows(coll)

    variant.change_variant(coll.db, plate, brick, via='cli')

    moved = coll.db.execute('SELECT copy_id, item_id FROM copy_part WHERE id=? AND retired_at IS NULL', (line,)).fetchone()
    assert tuple(moved) == (donor, brick)
    assert lending_rows(coll) == before
    assert tuple(coll.db.execute('SELECT copy_part_id, ended_at FROM copy_lending').fetchone()) == (line, None)


# ---------- turning loose stock into a copy ----------

def test_loose_stock_with_lent_parts_cannot_be_built_into_a_copy(tmp_path):
    """`build_set` refuses while the row it would take from holds lent parts, and builds the same set once they are back."""
    path = make_pair(tmp_path, extra_dump=SYN)
    with closing(connect(path)) as db:
        coll = Coll(db)
        w = W(db, coll, path)
        donor = coll.add_copy('9102-1', build_state='parted_out')
        bricks = w.stock('3001', w.red, 4)
        lend(coll, line_id(coll, donor, BRICK), 1)                  # to the one stock row there is
        assert db.execute('SELECT to_stock_id FROM copy_lending').fetchone()[0] == bricks
        w.stock('3023', w.white, 2)

        def held():
            return ([tuple(r) for r in db.execute('SELECT * FROM copy ORDER BY id')], [tuple(r) for r in db.execute('SELECT * FROM stock ORDER BY id')])

        before = held()
        with refused(coll, donor, STOCK_LENT, ValueError):
            build_scout.build_set(db, w.set('9102-1'))
        assert held() == before

        return_all(coll)
        assert build_scout.build_set(db, w.set('9102-1'))['missing_parts'] == 0


# ---------- the API ----------

def test_the_api_refuses_missing_above_the_rest_of_a_lent_line(v2, coll):
    """A PATCH of the line answers 422 with the sentence of the line, not 500, and writes nothing."""
    donor, line = make_lender(coll, 5)
    before = lending_rows(coll), line_rows(coll, donor)
    answer = write(v2, f'/copies/{donor}/parts/{line}', 'patch', {'missing': 8})
    assert answer.status_code == 422, answer.get_data(as_text=True)
    assert LINE_LENT in answer.json['detail']
    assert (lending_rows(coll), line_rows(coll, donor)) == before


def test_an_api_bulk_write_over_a_lent_line_writes_nothing_at_all(v2, coll):
    """One line above its rest refuses the whole request with 422: the other line of the same request is not written either."""
    donor, _ = make_lender(coll, 5)
    before = lending_rows(coll), line_rows(coll, donor)
    items = [{'item': {'id': coll.item('parts', part)}, 'color': coll.colour(colour), 'missing': missing} for (part, colour), missing in ((BRICK, 3), (PLATE, 8))]
    answer = write(v2, f'/copies/{donor}/parts/bulk', body={'items': items, 'mode': 'set'})
    assert answer.status_code == 422, answer.get_data(as_text=True)
    assert LINE_LENT in answer.json['detail']
    assert (lending_rows(coll), line_rows(coll, donor)) == before
