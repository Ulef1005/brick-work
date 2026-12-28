"""Lent parts are safe from every other change (#1822): the check asks only for what is there, and a change that would lose a lending is refused.

The donor is the copy of `test_lent_parts_1821`: 174 parts, 162 of 3001 red (2 missing) and 12 of 3023 white. A lending is written by direct SQL.
Every refusal also proves that the lendings and the donor's lines are as they were. Invented data, no network."""
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
import re
import sqlite3

import pytest

from brickwork.core import (
    add, admin, build_scout, build_state, checker, collection, completeness, errors, identity_admin, ledger, lending, models3d, own_import, pull_list, stock,
    undo, workbench,
)
from brickwork.core.connect import connect
from brickwork.core.sync import removal
from brickwork.core.transaction import transaction
from brickwork.store4 import copies, found_copy, identity, jobs, merge, pending, variant
from brickwork.store4.errors import MergeRefused, Store4Error
from tests.api2 import v2, world, write  # noqa: F401  (fixtures)
from tests.app4 import STAMP, Coll, app4, client, coll, csrf, make_pair, pair  # noqa: F401  (fixtures)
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

def test_donor_and_borrower_are_told_apart_until_the_parts_are_back(coll):
    donor, borrower = make_borrower(coll)
    assert (lending.copy_has_open_lendings(coll.db, donor), lending.borrows_open(coll.db, donor)) == (True, False)
    assert (lending.copy_has_open_lendings(coll.db, borrower), lending.borrows_open(coll.db, borrower)) == (False, True)

    return_all(coll)
    assert not lending.copy_has_open_lendings(coll.db, donor)
    assert not lending.borrows_open(coll.db, borrower)


def test_only_a_lending_trigger_counts_as_a_lending_refusal(coll):
    donor, line = make_lender(coll)
    with pytest.raises(sqlite3.IntegrityError) as caught:
        coll.sql('UPDATE copy_part SET missing=1 WHERE id=? AND retired_at IS NULL', (line,))
    assert lending.is_lending_refusal(caught.value)
    assert not lending.is_lending_refusal(sqlite3.IntegrityError(LINE_LENT))       # the words alone, not from a trigger
    assert not lending.is_lending_refusal(ValueError(LINE_LENT))
    with pytest.raises(sqlite3.IntegrityError) as caught:                          # more than the line has
        coll.sql('UPDATE copy_lending SET quantity=quantity+1000 WHERE copy_part_id=?', (line,))
    assert str(caught.value) == 'The donor no longer has these parts' and lending.is_lending_refusal(caught.value)
    coll.sql("CREATE TEMP TRIGGER other BEFORE DELETE ON main.copy_lending BEGIN SELECT RAISE(ABORT,'something else'); END")
    with pytest.raises(sqlite3.IntegrityError) as caught:
        coll.sql('DELETE FROM copy_lending')
    assert not lending.is_lending_refusal(caught.value)                             # a trigger, but not one of the lendings' sentences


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


def start_by_section(coll, monkeypatch, cid):
    """Start a check by section. The model is a stand-in: it uses 6 and 4 of the 12 plates in its two sections, so 2 are not in the model.
    Returns `(session id, the plate line's section tokens in order)`."""
    key = (coll.item('parts', PLATE[0]), coll.colour(PLATE[1]))
    sections = [dict(section=dict(sub='main', name='Syn Castle'), lines={key: 6}), dict(section=dict(sub=1, name='Syn Tower'), lines={key: 4})]
    monkeypatch.setattr(models3d, 'get', lambda db, model_id, **_kw: dict(id=model_id, item_id=coll.item('sets', SET)))
    monkeypatch.setattr(models3d, 'section_counts', lambda db, model_id: sections)
    session = checker.write(coll.db, cid, dict(action='start', operation='start', order='section', model=1))['session']
    line = f'p:{line_id(coll, cid, PLATE)}'
    tokens = [f'{line}@main', f'{line}@1', f'{line}@n']
    assert [session['sections'][t]['q'] for t in tokens] == [6, 4, 2]
    return session['id'], tokens


def test_a_running_check_by_section_follows_the_pieces_that_are_lent_and_come_back(coll, monkeypatch):
    """The sections hold the pieces to answer, as the row does; with the lent pieces of the row they are the 12 of the line."""
    donor = make_copy(coll)
    line = line_id(coll, donor, PLATE)
    session, tokens = start_by_section(coll, monkeypatch, donor)
    lend(coll, line, 5)
    before = lending_rows(coll)

    def read():
        view = checker.view(coll.db, donor)
        row, = [r for r in view['rows'] if r['token'] == f'p:{line}']
        return row, [view['session']['sections'][t] for t in tokens]

    row, sections = read()
    assert (row['quantity'], row['lent']) == (7, 5)
    assert [s['q'] for s in sections] == [1, 4, 2]
    assert sum(s['q'] for s in sections) + row['lent'] == 12

    with pytest.raises(ValueError, match='Choose a count within the required quantity'):
        checker.write(coll.db, donor, dict(action='answer', operation='too-many', session=session, token=tokens[0], found=2))
    with refused(coll, donor, LINE_LENT, errors.ValidationFailed):
        checker.mark(coll.db, donor, [(f'p:{line}', dict(missing=8))])
    for n, token in enumerate(tokens):
        checker.write(coll.db, donor, dict(action='answer', operation=f'none-{n}', session=session, token=token, found=0))
        assert coll.db.execute('SELECT missing FROM copy_part WHERE id=? AND retired_at IS NULL', (line,)).fetchone()[0] <= 7
    row, sections = read()
    assert (row['missing'], [s['missing'] for s in sections]) == (7, [1, 4, 2])
    assert lending_rows(coll) == before

    return_all(coll)
    row, sections = read()
    assert (row['quantity'], row['missing']) == (12, 7)
    assert (sum(s['q'] for s in sections), sum(s['missing'] for s in sections)) == (12, 7)


@pytest.mark.parametrize('found, missing', [(7, 0), (5, 2), (0, 7)])
def test_an_answer_from_a_page_opened_before_a_return_keeps_its_missing_count(coll, found, missing):
    """The page showed 7 pieces, then the 5 lent ones came back: they are here, so they are not missing."""
    donor = make_copy(coll)
    line = line_id(coll, donor, PLATE)
    lend(coll, line, 5)
    checker.write(coll.db, donor, dict(action='start', operation='begin', order='inventory'))
    session = checker.view(coll.db, donor)['session']['id']
    return_all(coll)
    checker.write(coll.db, donor, dict(action='answer', operation='late', session=session, token=f'p:{line}', found=found, of=7))
    assert coll.db.execute('SELECT quantity, missing FROM copy_part WHERE id=? AND retired_at IS NULL', (line,)).fetchone()[:] == (12, missing)


@pytest.mark.parametrize('found, missing', [(12, 0), (10, 2), (0, 7)])
def test_an_answer_from_a_page_opened_before_a_lending_never_counts_lent_pieces_as_missing(coll, found, missing):
    donor = make_copy(coll)
    line = line_id(coll, donor, PLATE)
    checker.write(coll.db, donor, dict(action='start', operation='begin', order='inventory'))
    session = checker.view(coll.db, donor)['session']['id']
    lend(coll, line, 5)
    checker.write(coll.db, donor, dict(action='answer', operation='late', session=session, token=f'p:{line}', found=found, of=12))
    assert coll.db.execute('SELECT quantity, missing FROM copy_part WHERE id=? AND retired_at IS NULL', (line,)).fetchone()[:] == (12, missing)


def test_a_count_above_the_shown_quantity_is_refused(coll):
    donor = make_copy(coll)
    line = line_id(coll, donor, PLATE)
    lend(coll, line, 5)
    checker.write(coll.db, donor, dict(action='start', operation='begin', order='inventory'))
    session = checker.view(coll.db, donor)['session']['id']
    with pytest.raises(ValueError, match='Choose a count within the required quantity'):
        checker.write(coll.db, donor, dict(action='answer', operation='too-many', session=session, token=f'p:{line}', found=9, of=8))


def test_a_missing_only_check_by_section_never_counts_below_zero_after_a_lending(coll, monkeypatch):
    """The step knows how many pieces were found before the run; a lending takes them away, not the missing ones."""
    donor = make_copy(coll)
    line = line_id(coll, donor, PLATE)
    session, tokens = start_by_section(coll, monkeypatch, donor)
    checker.write(coll.db, donor, dict(action='answer', operation='one-found', session=session, token=tokens[1], found=1))
    run = checker.write(coll.db, donor, dict(action='start', operation='missing', order='section', model=1, scope='missing'))['session']
    assert (run['need'][tokens[1]], run['before'][tokens[1]]) == (3, 1)
    lend(coll, line, 7)

    s = checker.view(coll.db, donor)['session']
    assert [s['sections'][t]['q'] for t in tokens] == [0, 3, 2]
    assert (s['need'][tokens[1]], s['before'][tokens[1]]) == (3, 0)
    done = checker.write(coll.db, donor, dict(action='answer', operation='all-found', session=run['id'], token=tokens[1], found=3))
    assert done['session']['sections'][tokens[1]]['missing'] == 0
    assert coll.db.execute('SELECT missing FROM copy_part WHERE id=? AND retired_at IS NULL', (line,)).fetchone()[0] == 0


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


# ---------- a copy that waits for BrickLink's list ----------

def make_waiting(coll, monkeypatch, side):
    """A copy with no marks that waits for BrickLink's list, its job done, and that lent or borrowed a piece since. The app itself puts the
    copy on waiting; the finished job and the fetched list are stand-ins: the list is the catalogue's with every loose line doubled.
    Returns `(copy id, donor id, job id, the lines of the list)`."""
    other = make_copy(coll) if side == 'borrower' else None         # made before the stand-ins, so it has its usual lines
    monkeypatch.setattr(jobs, '_configured', lambda provider: True)
    set_id = coll.item('sets', SET)
    receipt = copies.create_copy(coll.db, set_id, {'source': 'bricklink'}, via='app')
    cid, job = receipt['copy']['id'], receipt['pending']['job_id']

    catalogue = copies.build_target(coll.db, set_id, LATEST)
    listed = replace(catalogue, parts={key: 2 * quantity for key, quantity in catalogue.parts.items()})
    job_row = pending._job
    monkeypatch.setattr(pending, '_job', lambda db, job_id: dict(job_row(db, job_id), state='done'))
    monkeypatch.setattr(pending, '_fetched', lambda db, item_id: True)
    monkeypatch.setattr(copies, 'build_target', lambda db, item_id, choice: listed)

    if side == 'donor':
        donor = cid
        coll.sql("UPDATE copy SET build_state='parted_out' WHERE id=?", (cid,))      # only a parted out copy lends
        lend(coll, line_id(coll, cid, PLATE), 1)
    else:
        donor = other
        lend(coll, line_id(coll, donor, PLATE), 1, to_line=line_id(coll, cid, PLATE))
    assert not copies.has_marks(coll.db, cid), 'a marked copy is offered the list, not switched'
    assert waits_for(coll, cid) == ('bricklink', job)
    return cid, donor, job, listed.lines()


def waits_for(coll, cid):
    return tuple(coll.db.execute('SELECT inventory_pending, pending_job_id FROM copy WHERE id=?', (cid,)).fetchone())


def copies_lines_and_lendings(coll):
    return [[tuple(r) for r in coll.db.execute(f'SELECT * FROM {table} ORDER BY id')] for table in ('copy', 'copy_figure', 'copy_part', 'copy_lending')]


def list_of(coll, cid):
    """The live lines of a copy in the shape of `Target.lines`."""
    return {tuple(r)[:4]: r['quantity'] for r in coll.db.execute(
        '''SELECT f.item_id AS figure, p.item_id, p.color_id, p.is_spare, p.quantity FROM copy_part p LEFT JOIN copy_figure f ON f.id=p.copy_figure_id
           WHERE p.copy_id=? AND p.retired_at IS NULL''', (cid,))}


@pytest.mark.parametrize('side, sentence', [('donor', COPY_LENT), ('borrower', BORROWED)])
def test_a_waiting_copy_is_not_switched_until_the_parts_are_back(coll, monkeypatch, side, sentence):
    cid, _, job, wanted = make_waiting(coll, monkeypatch, side)
    before = copies_lines_and_lendings(coll)
    assert list_of(coll, cid) != wanted

    settled = pending.settle_pending(coll.db, job, via='app')

    assert settled == [dict(copy_id=cid, job_id=job, outcome='error', error=sentence)]
    assert waits_for(coll, cid) == ('bricklink', job)
    assert copies_lines_and_lendings(coll) == before

    return_all(coll)
    lendings = lending_rows(coll)
    entry, = pending.settle_pending(coll.db, job, via='app')
    assert (entry['copy_id'], entry['outcome']) == (cid, 'switched')
    assert waits_for(coll, cid) == (None, None)
    assert list_of(coll, cid) == wanted
    assert lending_rows(coll) == lendings


@pytest.mark.parametrize('side, sentence', [('donor', COPY_LENT), ('borrower', BORROWED)])
def test_the_offered_list_cannot_be_accepted_until_the_parts_are_back(coll, monkeypatch, side, sentence):
    cid, donor, job, wanted = make_waiting(coll, monkeypatch, side)
    before = copies_lines_and_lendings(coll)
    with refused(coll, donor, sentence, copies.NothingToSwitch):
        pending.accept_pending(coll.db, cid, via='app')
    assert waits_for(coll, cid) == ('bricklink', job)
    assert copies_lines_and_lendings(coll) == before

    return_all(coll)
    pending.accept_pending(coll.db, cid, via='app')
    assert waits_for(coll, cid) == (None, None)
    assert list_of(coll, cid) == wanted


# ---------- sync removal and the borrower ----------

def test_a_sync_removal_sees_donor_and_borrower_as_in_use(coll):
    donor, borrower = make_borrower(coll)
    assert removal.in_use(coll.db, donor)
    assert removal.in_use(coll.db, borrower)


def test_a_donor_with_no_other_record_is_in_use_only_while_its_parts_are_lent(coll, monkeypatch):
    """The shared record check already says yes to a parted out copy, and only a parted out copy lends. A stand-in answers no for it, so
    the lending is the only thing left that can make the donor in use."""
    monkeypatch.setattr(add, 'copy_has_user_records', lambda db, copy_id, live_only=False: False)
    donor = copies.create_copy(coll.db, coll.item('sets', SET), LATEST, via='app')['copy']['id']
    coll.sql("UPDATE copy SET build_state='parted_out' WHERE id=?", (donor,))
    assert not removal.in_use(coll.db, donor), 'the donor must have no other record'

    lend(coll, line_id(coll, donor, PLATE), 1)
    assert not lending.borrows_open(coll.db, donor)
    assert removal.in_use(coll.db, donor)

    return_all(coll)
    assert not removal.in_use(coll.db, donor)


def test_a_person_can_delete_a_borrower_and_the_lending_stays(coll):
    donor, borrower = make_borrower(coll)
    before = lending_rows(coll), line_rows(coll, donor)
    collection.save(coll.db, 'copy', [borrower], {}, archive=True)
    assert archived(coll, borrower)
    assert (lending_rows(coll), line_rows(coll, donor)) == before


# ---------- import ----------

def test_an_import_into_the_donors_collection_keeps_the_lendings_open(coll):
    donor, _ = make_lender(coll, 2)
    before = lending_rows(coll), line_rows(coll, donor)
    planned = own_import.plan(coll.db, export_collection(coll))
    applied = own_import.apply(coll.db, planned['id'], queue=False)
    assert lending_rows(coll) == before[0]

    undo.undo_event(coll.db, applied['event_id'])
    assert undo.is_undone(coll.db, applied['event_id'])
    assert (lending_rows(coll), line_rows(coll, donor)) == before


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

def test_an_item_merge_leaves_an_ended_lending_as_it_was(coll):
    donor = make_copy(coll)
    plate, white = coll.item('parts', PLATE[0]), coll.colour(PLATE[1])
    local = coll.local('part', 'Syn Local Plate', born_key='syn-local-plate')
    coll.add_stock('part', local, colour=white, quantity=3)
    lend(coll, line_id(coll, donor, PLATE), 3)
    coll.add_stock('part', plate, colour=white, quantity=2)
    return_all(coll)
    before = lending_rows(coll)

    merge.merge(coll.db, local, plate, via='cli')

    assert lending_rows(coll) == before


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


def test_a_bulk_edit_that_merges_stock_takes_the_lending_along_and_undo_puts_it_back(coll):
    """#58: the lending follows the merged row as in a single save, and the one Undo of the bulk edit restores both rows and the lending."""
    donor = make_copy(coll)
    plate, white = coll.item('parts', PLATE[0]), coll.colour(PLATE[1])
    loose = coll.add_stock('part', plate, colour=white, quantity=3, condition='new')
    lend(coll, line_id(coll, donor, PLATE), 3)                      # `lend` uses the one stock row there is, so the twin comes after it
    twin = coll.add_stock('part', plate, colour=white, quantity=2, condition='used')
    before, stock_before = lendings_by_id(coll), stock_rows_by_id(coll)
    (lent,) = before
    assert before[lent]['to_stock_id'] == loose

    done = collection.bulk_update(coll.db, 'stock', [loose, twin], {'condition': 'used'})

    assert stock_rows_by_id(coll)[loose]['archived_at'] and stock_rows_by_id(coll)[twin]['quantity'] == 5
    assert lendings_by_id(coll) == {lent: dict(before[lent], to_stock_id=twin)}
    undo.undo_event(coll.db, done['event_id'], via='cli')
    assert lendings_by_id(coll) == before and stock_rows_by_id(coll) == stock_before


def lendings_by_id(coll):
    return {r['id']: dict(r) for r in coll.db.execute('SELECT * FROM copy_lending ORDER BY id')}


def stock_rows_by_id(coll):
    return {r['id']: dict(r) for r in coll.db.execute('SELECT * FROM stock ORDER BY id')}


def lend_to_row(coll, line, quantity, stock_id):
    """An open lending of the line to this very stock row, whichever row `lend` picks. Returns the lending id."""
    known = set(lendings_by_id(coll))
    lend(coll, line, quantity)
    made, = set(lendings_by_id(coll)) - known
    coll.sql('UPDATE copy_lending SET to_stock_id=? WHERE id=?', (stock_id, made))
    return made


def plate_row(coll, quantity, storage=None, colour=None):
    """A loose 3023 row (white unless a colour id is given) in a storage. Returns its id."""
    row = coll.add_stock('part', coll.item('parts', PLATE[0]), colour=coll.colour(PLATE[1]) if colour is None else colour, quantity=quantity)
    coll.sql('UPDATE stock SET storage_id=? WHERE id=?', (storage, row))
    return row


def move_by_ledger(coll, ids, storage):
    return ledger.move(coll.db, storage, [dict(entity='stock', id=i) for i in ids])


def move_by_save(coll, ids, storage):
    return collection.save(coll.db, 'stock', ids, dict(storage_id=storage))


def unstore_by_archive(coll, ids, storage):
    """Archive the storage the rows are in, which moves them to Not stored."""
    source, = {stock_rows_by_id(coll)[i]['storage_id'] for i in ids}
    return ledger.storage_archive(coll.db, source, move_to_unstored=True)


def recolour(coll, ids, storage):
    row, = ids
    return identity_admin.change_stock_colour(coll.db, row, coll.colour(PLATE[1]))['event_id']


@pytest.mark.parametrize('action', [recolour, move_by_save, move_by_ledger, unstore_by_archive])
def test_a_stock_row_that_merges_takes_its_open_lending_along_and_undo_puts_it_back(coll, action):
    """Of three lendings only the open one that names the merged row changes, and only its row: the ended one and the one to another row
    stay as they are, after the action and after its Undo."""
    donor = make_copy(coll)
    line = line_id(coll, donor, PLATE)
    here, there, colour = None, None, None
    if action is recolour:
        colour = identity_admin.UNKNOWN_COLOUR                      # what the Unresolved screen lists
        with transaction(coll.db):
            identity.project_color(coll.db, colour)
    else:
        here, _ = ledger.storage_save(coll.db, None, 'Syn Box A')
        if action is not unstore_by_archive:
            there, _ = ledger.storage_save(coll.db, None, 'Syn Box B')
    merged = plate_row(coll, 3, here, colour)
    ended = lend_to_row(coll, line, 1, merged)
    coll.sql("UPDATE copy_lending SET ended_at=?, ended_as='returned' WHERE id=?", (STAMP, ended))
    lent = lend_to_row(coll, line, 3, merged)
    twin = plate_row(coll, 2, there)
    other = coll.add_stock('part', coll.item('parts', BRICK[0]), colour=coll.colour(BRICK[1]), quantity=4)
    unrelated = lend_to_row(coll, line_id(coll, donor, BRICK), 2, other)
    lendings, rows = lendings_by_id(coll), stock_rows_by_id(coll)
    assert {i: (r['to_stock_id'], r['ended_at']) for i, r in lendings.items()} == {ended: (merged, STAMP), lent: (merged, None), unrelated: (other, None)}

    event = action(coll, [merged], there)

    assert lendings_by_id(coll) == {**lendings, lent: dict(lendings[lent], to_stock_id=twin)}
    after = stock_rows_by_id(coll)
    assert after[merged]['archived_at'] is not None
    assert (after[twin]['quantity'], after[twin]['archived_at']) == (5, None)
    assert after[other] == rows[other]

    undo.undo_event(coll.db, event)

    assert lendings_by_id(coll) == lendings
    assert stock_rows_by_id(coll) == rows                           # the merged row is live again with its 3 pieces, the twin has its 2


@pytest.mark.parametrize('action', [move_by_save, move_by_ledger])
def test_two_rows_that_merge_in_one_edit_bring_the_lending_to_the_row_that_stays(coll, action):
    """A and B are both selected and both meet C: the lending on A ends on C, never on B, and the Undo brings it back to A."""
    donor = make_copy(coll)
    first, second, target = (ledger.storage_save(coll.db, None, name)[0] for name in ('Syn Box A', 'Syn Box B', 'Syn Box C'))
    a = plate_row(coll, 3, first)
    lent = lend_to_row(coll, line_id(coll, donor, PLATE), 3, a)
    b, c = plate_row(coll, 4, second), plate_row(coll, 2, target)
    lendings, rows = lendings_by_id(coll), stock_rows_by_id(coll)

    event = action(coll, [a, b], target)

    assert lendings_by_id(coll) == {lent: dict(lendings[lent], to_stock_id=c)}
    after = stock_rows_by_id(coll)
    assert after[a]['archived_at'] is not None and after[b]['archived_at'] is not None
    assert (after[c]['quantity'], after[c]['archived_at']) == (9, None)

    undo.undo_event(coll.db, event)

    assert lendings_by_id(coll) == lendings
    assert stock_rows_by_id(coll) == rows


def test_a_plan_that_chains_two_merges_brings_the_lending_to_the_last_row(coll):
    """`plan_edit` sends every row straight to the one that stays, so the chain A into B into C is a plan written by hand."""
    donor = make_copy(coll)
    first, second, target = (ledger.storage_save(coll.db, None, name)[0] for name in ('Syn Box A', 'Syn Box B', 'Syn Box C'))
    a = plate_row(coll, 3, first)
    lent = lend_to_row(coll, line_id(coll, donor, PLATE), 3, a)
    b, c = plate_row(coll, 4, second), plate_row(coll, 2, target)
    before = lendings_by_id(coll)

    with transaction(coll.db):
        rows = collection.snapshot(coll.db, 'stock', [a, b])
        stock.apply_edit(coll.db, rows, dict(storage_id=target), [(a, b), (b, c)])

    assert lendings_by_id(coll) == {lent: dict(before[lent], to_stock_id=c)}
    assert stock_rows_by_id(coll)[c]['archived_at'] is None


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


# ---------- using loose stock ----------

def test_a_take_from_loose_stock_with_lent_parts_works_and_keeps_the_lending(coll):
    """A lent piece in loose stock is used like any other loose piece; only its later return is refused."""
    donor, taker = make_copy(coll), make_copy(coll, build_state='built')
    brick, red = coll.item('parts', BRICK[0]), coll.colour(BRICK[1])
    loose = coll.add_stock('part', brick, colour=red, quantity=2)
    lend(coll, line_id(coll, donor, BRICK), 1)                      # to the one stock row there is
    assert coll.db.execute('SELECT to_stock_id FROM copy_lending').fetchone()[0] == loose
    before = lending_rows(coll), line_rows(coll, donor)

    workbench.take_for_gap(coll.db, taker, brick, red, 2)

    line = line_id(coll, taker, BRICK)
    assert coll.db.execute('SELECT missing FROM copy_part WHERE id=? AND retired_at IS NULL', (line,)).fetchone()[0] == 0
    assert coll.db.execute('SELECT quantity FROM stock WHERE id=?', (loose,)).fetchone()[0] == 0
    assert (lending_rows(coll), line_rows(coll, donor)) == before


# ---------- turning loose stock into a copy ----------

@contextmanager
def lent_loose_stock(tmp_path):
    """Loose stock that holds all of set 9102-1, its 3001 row named by an open lending. Yields `(coll, set item id, donor id, stock id)`."""
    path = make_pair(tmp_path, extra_dump=SYN)
    with closing(connect(path)) as db:
        coll = Coll(db)
        w = W(db, coll, path)
        donor = coll.add_copy('9102-1', build_state='parted_out')
        bricks = w.stock('3001', w.red, 4)
        lend(coll, line_id(coll, donor, BRICK), 1)                  # to the one stock row there is
        assert db.execute('SELECT to_stock_id FROM copy_lending').fetchone()[0] == bricks
        w.stock('3023', w.white, 2)
        yield coll, w.set('9102-1'), donor, bricks


def copies_and_stock(coll):
    return [[tuple(r) for r in coll.db.execute(f'SELECT * FROM {table} ORDER BY id')] for table in ('copy', 'stock')]


def test_loose_stock_with_lent_parts_cannot_be_built_into_a_copy(tmp_path):
    """`found_copy` refuses while a row it would take from holds lent parts, `build_set` passes its sentence on as its own refusal, and
    the same set is built once they are back."""
    with lent_loose_stock(tmp_path) as (coll, set_id, donor, bricks):
        before = copies_and_stock(coll)
        with refused(coll, donor, STOCK_LENT, MergeRefused):
            with transaction(coll.db):
                found_copy.make_copy_in(coll.db, set_id, [(bricks, 1)], via='app')
        with refused(coll, donor, STOCK_LENT, ValueError):
            build_scout.build_set(coll.db, set_id)
        assert copies_and_stock(coll) == before

        return_all(coll)
        assert build_scout.build_set(coll.db, set_id)['missing_parts'] == 0


def test_a_pull_list_with_lent_parts_cannot_be_made_a_copy(tmp_path, monkeypatch):
    """The same through `pull_list.make_copy`. No lot is made here: all loose stock stands in for the pieces of the lot."""
    every_row = build_scout.stock_rows
    monkeypatch.setattr(build_scout, 'stock_rows', lambda db, **_: every_row(db))
    monkeypatch.setattr(pull_list, '_lot', lambda db, lot_id: dict(id=lot_id, name='Syn Lot'))
    with lent_loose_stock(tmp_path) as (coll, set_id, donor, _):
        before = copies_and_stock(coll)
        with refused(coll, donor, STOCK_LENT, ValueError):
            pull_list.make_copy(coll.db, 'lot-1822', set_id)
        assert copies_and_stock(coll) == before

        return_all(coll)
        assert pull_list.make_copy(coll.db, 'lot-1822', set_id)['missing_parts'] == 0


def in_a_lot(coll):
    """Put all loose stock in one lot. Returns the lot id."""
    lot = coll.lot('Syn Lot')
    coll.sql('UPDATE stock SET lot_id=?', (lot,))
    return lot


def route_waits_for_the_parts(coll, post, status, words, made):
    """`post()` answers `status` with the sentence in `words(answer)` and writes no copy, stock or lending; once the parts are back the same
    request answers `made` and there is one copy more."""
    before, lendings = copies_and_stock(coll), lending_rows(coll)
    assert lendings, 'the test must have a lending'
    answer = post()
    assert answer.status_code == status, answer.get_data(as_text=True)[:500]
    assert STOCK_LENT in words(answer)
    assert copies_and_stock(coll) == before
    assert lending_rows(coll) == lendings

    return_all(coll)
    answer = post()
    assert answer.status_code == made, answer.get_data(as_text=True)[:500]
    assert len(copies_and_stock(coll)[0]) == len(before[0]) + 1


class TestRoutesOfLentLooseStock:
    """The four routes that turn loose stock into a copy. The `pair` of this class is the database of `lent_loose_stock`, so the app of the
    `client` and `v2` fixtures works on it."""

    @pytest.fixture
    def lent(self, tmp_path):
        with lent_loose_stock(tmp_path) as state:
            yield state

    @pytest.fixture
    def pair(self, lent):
        return Path(next(r[2] for r in lent[0].db.execute('PRAGMA database_list') if r[1] == 'main'))

    def test_the_web_build_set_says_the_lent_row_in_words(self, lent, client):
        coll, set_id, _, _ = lent
        token = csrf(client)

        def post():
            return client.post(f'/workbench/build-scout/{set_id}/build', json=dict(csrf_token=token, lots=[], storages=[], loose=False, damaged=False))

        route_waits_for_the_parts(coll, post, 400, lambda answer: answer.get_json()['message'], 200)

    def test_the_web_pull_list_says_the_lent_row_in_words(self, lent, client):
        coll, set_id, _, _ = lent
        lot, token = in_a_lot(coll), csrf(client)

        def post():
            return client.post(f'/collection/lots/{lot}/pull/{set_id}/make-copy', data=dict(csrf_token=token))

        route_waits_for_the_parts(coll, post, 422, lambda answer: answer.get_data(as_text=True), 302)

    def test_the_api_build_set_says_the_lent_row_in_words(self, lent, v2):
        coll, set_id, _, _ = lent
        keys = iter(('build-lent-1822', 'build-back-1822'))         # a new key each time, so the second answer is no replay

        def post():
            return write(v2, f'/items/{set_id}/build', body={}, key=next(keys))

        route_waits_for_the_parts(coll, post, 422, lambda answer: answer.json['detail'], 200)

    def test_the_api_pull_list_says_the_lent_row_in_words(self, lent, v2):
        coll, set_id, _, _ = lent
        lot = in_a_lot(coll)
        keys = iter(('pull-lent-1822', 'pull-back-1822'))           # a new key each time, so the second answer is no replay

        def post():
            return write(v2, f'/lots/{lot}/pull-list/{set_id}/make-copy', key=next(keys))

        route_waits_for_the_parts(coll, post, 422, lambda answer: answer.json['detail'], 200)


@pytest.mark.parametrize('side, sentence', [('donor', COPY_LENT), ('borrower', BORROWED)])
def test_undo_of_a_copy_made_from_loose_stock_waits_for_the_parts(tmp_path, side, sentence):
    """The Undo is refused while the built copy lent or borrowed parts, and works again once they are back."""
    path = make_pair(tmp_path, extra_dump=SYN)
    with closing(connect(path)) as db:
        coll = Coll(db)
        w = W(db, coll, path)
        w.fill()
        made = build_scout.build_set(db, w.set('9102-1'))
        cid, event = made['copy_id'], made['event_id']
        state = state_of(coll, cid)
        if side == 'donor':
            donor = cid
            coll.sql("UPDATE copy SET build_state='parted_out' WHERE id=?", (cid,))      # only a parted out copy lends
            lend(coll, line_id(coll, cid, BRICK), 1)
        else:
            donor = coll.add_copy('9102-1', build_state='parted_out')
            lend(coll, line_id(coll, donor, BRICK), 1, to_line=line_id(coll, cid, BRICK))

        before = copies_and_stock(coll)
        with refused(coll, donor, sentence, MergeRefused):
            with transaction(db):
                found_copy.undo_make_copy_in(db, event, via='app')
        assert copies_and_stock(coll) == before
        assert not archived(coll, cid)
        assert not undo.is_undone(db, event)

        return_all(coll)
        coll.sql('UPDATE copy SET build_state=? WHERE id=?', (state, cid))      # as built, so the lending is the only thing that was in the way
        lendings = lending_rows(coll)
        undo.undo_event(db, event)
        assert archived(coll, cid)
        assert undo.is_undone(db, event)
        assert lending_rows(coll) == lendings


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


def test_damaged_counts_only_pieces_that_are_not_lent(coll):
    """#1824: with 5 of 12 lent, 7 can be damaged; a mark by hand is refused above that, a pull stops there."""
    donor, line = make_lender(coll, 5)
    with refused(coll, donor, LINE_LENT, errors.ValidationFailed):
        checker.mark(coll.db, donor, [(f'p:{line}', dict(damaged=8))])
    checker.mark_pulled(coll.db, donor, [(f'p:{line}', dict(damaged=12))])
    assert coll.db.execute('SELECT damaged FROM copy_part WHERE id=?', (line,)).fetchone()[0] == 7
