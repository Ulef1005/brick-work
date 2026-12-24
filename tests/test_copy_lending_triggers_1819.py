"""#1819: the four triggers and the CHECKs of copy_lending, by direct SQL. Each refusal breaks one condition of an otherwise valid world,
so a test fails when exactly that condition is taken out of its trigger. Invented data in temporary files only."""
from contextlib import closing
import sqlite3

import pytest

from tests.test_schema_412_1649 import seed_parents
from tests.test_stand_ins_upgrade_1547 import fresh_file

STAMP = '2026-12-24T00:00:00.000Z'
NO_PARTS = 'The donor no longer has these parts'
COPY_LENT = 'Parts of this copy are lent · return them first'
LINE_LENT = 'Parts of this line are lent · return them first'
SET, PART, FIGURE = 1000000001, 1000000002, 1000000003
DONOR, BORROWER, OTHER = 1, 2, 3                         # copy_part ids: the lent line, the line it fills, a line a test adds itself
REOPEN = 'UPDATE copy_lending SET ended_at=NULL, ended_as=NULL WHERE id=?'
END = 'UPDATE copy_lending SET ended_at=?, ended_as=? WHERE id=?'

# One change each that makes the donor's line or copy unfit to lend; run before any lending is open, or the other guards refuse it.
UNFIT = [
    pytest.param(f"UPDATE copy_part SET retired_at='{STAMP}' WHERE id=1", id='line_retired'),
    pytest.param('UPDATE copy_part SET is_spare=1 WHERE id=1', id='line_is_spare'),
    pytest.param('UPDATE copy_part SET copy_figure_id=1 WHERE id=1', id='line_of_a_figure'),
    pytest.param(f"UPDATE copy SET archived_at='{STAMP}' WHERE id='c1'", id='copy_archived'),
    pytest.param("UPDATE copy SET build_state=NULL WHERE id='c1'", id='state_null'),
    pytest.param("UPDATE copy SET build_state='built' WHERE id='c1'", id='state_built'),
    pytest.param("UPDATE copy SET build_state='in_progress' WHERE id='c1'", id='state_in_progress'),
    pytest.param("UPDATE copy SET build_state='disassembled' WHERE id='c1'", id='state_disassembled'),
    pytest.param("UPDATE copy SET completeness='sealed' WHERE id='c1'", id='sealed'),
]
# What the donor's copy refuses while it lends.
DONOR_CHANGES = [
    pytest.param(f"UPDATE copy SET archived_at='{STAMP}' WHERE id='c1'", id='archived'),
    pytest.param("UPDATE copy SET build_state=NULL WHERE id='c1'", id='state_null'),
    pytest.param("UPDATE copy SET build_state='built' WHERE id='c1'", id='state_built'),
    pytest.param("UPDATE copy SET build_state='in_progress' WHERE id='c1'", id='state_in_progress'),
    pytest.param("UPDATE copy SET build_state='disassembled' WHERE id='c1'", id='state_disassembled'),
    pytest.param("UPDATE copy SET completeness='sealed' WHERE id='c1'", id='sealed'),
]


def add_copy(db, copy, build_state):
    db.execute("INSERT INTO copy(id,item_id,inventory_source,build_state,created_at,updated_at) VALUES(?,?,'none',?,?,?)",
               (copy, SET, build_state, STAMP, STAMP))


def add_line(db, line, copy, color, quantity, missing):
    db.execute('INSERT INTO copy_part(id,copy_id,item_id,color_id,quantity,missing) VALUES(?,?,?,?,?,?)',
               (line, copy, PART, color, quantity, missing))


def make_world(db):
    """Donor c1, parted out, line 1 with 1 of 5 missing and a figure without lines; borrower c2, built, line 2 with 4 of 6 missing; stock lot s1."""
    seed_parents(db)
    db.execute("UPDATE copy SET build_state='parted_out' WHERE id='c1'")
    db.execute('UPDATE copy_part SET quantity=5, missing=1 WHERE id=1')
    db.execute("INSERT INTO item(id,origin,kind,name,kind_source,created_at,updated_at) VALUES(?,'local','minifigure','Test figure','manual',?,?)",
               (FIGURE, STAMP, STAMP))
    db.execute("INSERT INTO copy_figure(id,copy_id,item_id,inventory_source,quantity,updated_at) VALUES(1,'c1',?,'none',1,?)", (FIGURE, STAMP))
    add_copy(db, 'c2', 'built')
    add_line(db, BORROWER, 'c2', 1, 6, 4)
    db.execute("INSERT INTO stock(id,kind,item_id,color_id,quantity,created_at,updated_at) VALUES('s1','part',?,1,3,?,?)", (PART, STAMP, STAMP))


@pytest.fixture
def db(tmp_path):
    with closing(sqlite3.connect(fresh_file(tmp_path), isolation_level=None)) as con:
        con.execute('PRAGMA foreign_keys=ON')
        make_world(con)
        yield con


def lend(db, line=DONOR, quantity=1, to_part=None, to_stock=None, ended_as=None):
    """Insert one lending (to the borrower's line unless a target is given; already ended with `ended_as`); returns its id."""
    if to_part is None and to_stock is None:
        to_part = BORROWER
    return db.execute('INSERT INTO copy_lending(copy_part_id,quantity,to_copy_part_id,to_stock_id,lent_at,ended_at,ended_as) VALUES(?,?,?,?,?,?,?)',
                      (line, quantity, to_part, to_stock, STAMP, STAMP if ended_as else None, ended_as)).lastrowid


def end(db, lending, ended_as='returned'):
    db.execute(END, (STAMP, ended_as, lending))


def rows(db):
    """Every row a refusal has to leave alone."""
    return {table: db.execute(f'SELECT * FROM {table} ORDER BY id').fetchall() for table in ('copy', 'copy_part', 'copy_lending')}


def one(db, sql, *params):
    return db.execute(sql, params).fetchone()


def lending_row(db, lending):
    return one(db, 'SELECT quantity, ended_at, ended_as FROM copy_lending WHERE id=?', lending)


def line_row(db, line):
    return one(db, 'SELECT quantity, missing, retired_at FROM copy_part WHERE id=?', line)


def refused(db, message, sql, *params):
    before = rows(db)
    with pytest.raises(sqlite3.IntegrityError, match=message):
        db.execute(sql, params)
    assert rows(db) == before


def refused_lend(db, **fields):
    before = rows(db)
    with pytest.raises(sqlite3.IntegrityError, match=NO_PARTS):
        lend(db, **fields)
    assert rows(db) == before


# ---------- A. copy_lending_open_insert ----------

@pytest.mark.parametrize('change', UNFIT)
def test_insert_is_refused_on_an_unfit_line_or_copy(db, change):
    db.execute(change)
    refused_lend(db, quantity=1)


@pytest.mark.parametrize('spoil, target', [
    pytest.param(None, DONOR, id='the_line_itself'),
    pytest.param('same copy', OTHER, id='another_line_of_the_donor'),
    pytest.param(f"UPDATE copy_part SET retired_at='{STAMP}' WHERE id=2", BORROWER, id='a_retired_line'),
])
def test_insert_and_reopening_are_refused_to_an_unfit_target(db, spoil, target):
    if spoil == 'same copy':
        add_line(db, OTHER, 'c1', 2, 6, 4)
    elif spoil:
        db.execute(spoil)
    with pytest.raises(sqlite3.IntegrityError, match=NO_PARTS):
        lend(db, to_part=target)
    ended = lend(db, to_part=target, ended_as='returned')
    with pytest.raises(sqlite3.IntegrityError, match=NO_PARTS):
        db.execute(REOPEN, (ended,))


def test_insert_is_refused_when_missing_and_new_exceed_the_quantity(db):
    refused_lend(db, quantity=5)                         # 1 missing + 5 > 5; without the missing piece 5 would fit


def test_insert_is_refused_when_the_open_lendings_leave_too_few(db):
    lend(db, quantity=2)
    refused_lend(db, quantity=3)                         # 1 missing + 2 open + 3 > 5; without the open ones 3 would fit


def test_insert_is_refused_for_an_unknown_line(db):
    refused_lend(db, line=999, quantity=1)


@pytest.mark.parametrize('target', [{'to_part': BORROWER}, {'to_stock': 's1'}], ids=['to_part', 'to_stock'])
def test_insert_of_exactly_the_rest_passes(db, target):
    lending = lend(db, quantity=4, **target)
    assert lending_row(db, lending) == (4, None, None)


def test_a_second_insert_within_the_count_passes(db):
    lend(db, quantity=2)
    lend(db, quantity=2)
    assert one(db, 'SELECT count(*), sum(quantity) FROM copy_lending WHERE ended_at IS NULL') == (2, 4)


def test_insert_does_not_count_an_ended_lending(db):
    first = lend(db, quantity=4)
    end(db, first)
    second = lend(db, quantity=4)
    assert lending_row(db, first) == (4, STAMP, 'returned') and lending_row(db, second) == (4, None, None)


def test_insert_does_not_count_the_lendings_of_another_line(db):
    add_line(db, OTHER, 'c1', 2, 5, 0)
    lend(db, line=OTHER, quantity=4)
    lending = lend(db, quantity=4)
    assert lending_row(db, lending) == (4, None, None)


def test_insert_of_an_ended_row_passes_on_a_copy_that_is_not_parted_out(db):
    db.execute("UPDATE copy SET build_state='built' WHERE id='c1'")
    lending = lend(db, quantity=1, ended_as='returned')
    assert lending_row(db, lending) == (1, STAMP, 'returned')


# ---------- B. copy_lending_open_update ----------

def test_raising_an_open_row_above_the_rest_is_refused(db):
    lending = lend(db, quantity=3)
    refused(db, NO_PARTS, 'UPDATE copy_lending SET quantity=5 WHERE id=?', lending)


def test_raising_an_open_row_above_the_rest_beside_another_open_row_is_refused(db):
    lending = lend(db, quantity=2)
    lend(db, quantity=1)
    refused(db, NO_PARTS, 'UPDATE copy_lending SET quantity=4 WHERE id=?', lending)        # alone, 4 would fit


@pytest.mark.parametrize('change', UNFIT)
def test_reopening_is_refused_on_an_unfit_line_or_copy(db, change):
    lending = lend(db, quantity=1, ended_as='returned')
    db.execute(change)
    refused(db, NO_PARTS, REOPEN, lending)


def test_reopening_is_refused_when_the_pieces_were_lent_again(db):
    lending = lend(db, quantity=4, ended_as='returned')
    lend(db, quantity=4)
    refused(db, NO_PARTS, REOPEN, lending)


def test_reopening_is_refused_when_the_pieces_are_now_missing(db):
    lending = lend(db, quantity=4, ended_as='returned')
    db.execute('UPDATE copy_part SET missing=2 WHERE id=1')
    refused(db, NO_PARTS, REOPEN, lending)


def test_raising_an_open_row_to_exactly_the_rest_passes(db):
    lending = lend(db, quantity=3)
    db.execute('UPDATE copy_lending SET quantity=4 WHERE id=?', (lending,))                # its own 3 are not counted beside the 4
    assert lending_row(db, lending) == (4, None, None)


def test_ending_an_open_lending_as_returned_passes(db):
    lending = lend(db, quantity=4)
    end(db, lending)
    assert lending_row(db, lending) == (4, STAMP, 'returned')


def test_an_ended_row_can_change_on_a_copy_that_is_not_parted_out(db):
    lending = lend(db, quantity=1, ended_as='returned')
    db.execute("UPDATE copy SET build_state='built' WHERE id='c1'")
    end(db, lending, 'not_coming_back')                  # the row stays ended, so the donor's state does not matter
    assert lending_row(db, lending) == (1, STAMP, 'not_coming_back')


def test_reopening_passes_when_everything_still_fits(db):
    lending = lend(db, quantity=4, ended_as='returned')
    db.execute(REOPEN, (lending,))
    assert lending_row(db, lending) == (4, None, None)


def test_reopening_does_not_count_another_ended_lending(db):
    lending = lend(db, quantity=4, ended_as='returned')
    lend(db, quantity=4, ended_as='returned')
    db.execute(REOPEN, (lending,))
    assert lending_row(db, lending) == (4, None, None)


def test_reopening_does_not_count_the_lendings_of_another_line(db):
    add_line(db, OTHER, 'c1', 2, 5, 0)
    lend(db, line=OTHER, quantity=4)
    lending = lend(db, quantity=4, ended_as='returned')
    db.execute(REOPEN, (lending,))
    assert lending_row(db, lending) == (4, None, None)


# ---------- C. copy_lending_donor_guard ----------

@pytest.mark.parametrize('change', DONOR_CHANGES)
def test_the_donor_copy_refuses_the_change_while_it_lends(db, change):
    lend(db, quantity=1)
    refused(db, COPY_LENT, change)


@pytest.mark.parametrize('change', DONOR_CHANGES)
def test_the_donor_copy_takes_the_change_once_the_lending_is_ended(db, change):
    end(db, lend(db, quantity=1))
    before = rows(db)['copy']
    db.execute(change)
    assert rows(db)['copy'] != before


@pytest.mark.parametrize('column, value', [
    ('note', 'on the shelf'),
    ('updated_at', '2026-12-25T00:00:00.000Z'),
    ('build_state', 'parted_out'),
    ('completeness', 'incomplete'),
])
def test_the_donor_copy_takes_a_harmless_change_while_it_lends(db, column, value):
    lend(db, quantity=1)
    db.execute(f"UPDATE copy SET {column}=? WHERE id='c1'", (value,))
    assert one(db, f"SELECT {column} FROM copy WHERE id='c1'") == (value,)


def test_the_borrowing_copy_can_be_archived_while_the_lending_is_open(db):
    lend(db, quantity=1)
    db.execute("UPDATE copy SET archived_at=? WHERE id='c2'", (STAMP,))
    assert one(db, "SELECT archived_at FROM copy WHERE id='c2'") == (STAMP,)


def test_a_parted_out_copy_that_lends_nothing_can_be_archived(db):
    add_copy(db, 'c3', 'parted_out')
    add_line(db, OTHER, 'c3', 1, 5, 0)
    lend(db, quantity=1)                                 # c1 lends, c3 does not
    db.execute("UPDATE copy SET archived_at=? WHERE id='c3'", (STAMP,))
    assert one(db, "SELECT archived_at FROM copy WHERE id='c3'") == (STAMP,)


# ---------- D. copy_lending_line_guard ----------

@pytest.mark.parametrize('line', [BORROWER, DONOR], ids=['borrowing_line', 'lent_line'])
def test_a_line_of_an_open_lending_is_not_retired(db, line):
    lend(db, quantity=1)
    refused(db, LINE_LENT, 'UPDATE copy_part SET retired_at=? WHERE id=?', STAMP, line)


@pytest.mark.parametrize('line', [BORROWER, DONOR], ids=['borrowing_line', 'lent_line'])
def test_a_line_is_retired_once_the_lending_is_ended(db, line):
    end(db, lend(db, quantity=1))
    db.execute('UPDATE copy_part SET retired_at=? WHERE id=?', (STAMP, line))
    assert line_row(db, line)[2] == STAMP


@pytest.mark.parametrize('change', ['missing=3', 'quantity=3'], ids=['missing_raised', 'quantity_lowered'])
def test_the_lent_line_keeps_its_lent_pieces(db, change):
    lend(db, quantity=3)                                 # 3 + 3 > 5, and 1 + 3 > 3
    refused(db, LINE_LENT, f'UPDATE copy_part SET {change} WHERE id=1')


def test_the_lent_line_counts_all_its_open_lendings(db):
    lend(db, quantity=2)
    lend(db, quantity=1)
    refused(db, LINE_LENT, 'UPDATE copy_part SET missing=3 WHERE id=1')                    # beside either one alone, 3 would fit


@pytest.mark.parametrize('change, expected', [('missing=2', (5, 2, None)), ('quantity=4', (4, 1, None))], ids=['missing_raised', 'quantity_lowered'])
def test_the_lent_line_changes_up_to_exactly_the_rest(db, change, expected):
    lend(db, quantity=3)
    lend(db, quantity=1, ended_as='returned')            # an ended one beside it does not count
    db.execute(f'UPDATE copy_part SET {change} WHERE id=1')
    assert line_row(db, DONOR) == expected


@pytest.mark.parametrize('change, expected', [
    ('missing=5', (5, 5, None)),
    ('quantity=0', (0, 0, None)),
    (f"retired_at='{STAMP}'", (5, 0, STAMP)),
], ids=['missing', 'quantity', 'retired'])
def test_a_line_with_no_lending_changes_freely(db, change, expected):
    add_line(db, OTHER, 'c1', 2, 5, 0)
    lend(db, quantity=4)                                 # from line 1 of the same copy
    db.execute(f'UPDATE copy_part SET {change} WHERE id=3')
    assert line_row(db, OTHER) == expected


@pytest.mark.parametrize('change, expected', [('missing=6', (6, 6, None)), ('quantity=4', (4, 4, None))], ids=['missing', 'quantity'])
def test_the_borrowing_line_changes_its_counts_while_the_lending_is_open(db, change, expected):
    lend(db, quantity=4)                                 # the lent pieces are not held against the borrower's own counts
    db.execute(f'UPDATE copy_part SET {change} WHERE id=2')
    assert line_row(db, BORROWER) == expected


# ---------- E. "not coming back" and its reverse ----------

def test_not_coming_back_ends_the_lending_first_and_then_counts_the_pieces_as_missing(db):
    lending = lend(db, quantity=3)
    end(db, lending, 'not_coming_back')
    db.execute('UPDATE copy_part SET missing=missing+3 WHERE id=1')
    assert lending_row(db, lending) == (3, STAMP, 'not_coming_back') and line_row(db, DONOR) == (5, 4, None)


def test_not_coming_back_with_the_missing_pieces_first_is_refused(db):
    lend(db, quantity=3)
    refused(db, LINE_LENT, 'UPDATE copy_part SET missing=missing+3 WHERE id=1')


def test_the_reverse_takes_the_missing_pieces_back_first_and_then_reopens(db):
    lending = lend(db, quantity=3, ended_as='not_coming_back')
    db.execute('UPDATE copy_part SET missing=4 WHERE id=1')
    db.execute('UPDATE copy_part SET missing=missing-3 WHERE id=1')
    db.execute(REOPEN, (lending,))
    assert lending_row(db, lending) == (3, None, None) and line_row(db, DONOR) == (5, 1, None)


def test_the_reverse_with_the_reopening_first_is_refused(db):
    lending = lend(db, quantity=3, ended_as='not_coming_back')
    db.execute('UPDATE copy_part SET missing=4 WHERE id=1')
    refused(db, NO_PARTS, REOPEN, lending)


# ---------- F. the CHECKs and the ids ----------

@pytest.mark.parametrize('quantity, to_part, to_stock, ended_at, ended_as', [
    pytest.param(1, BORROWER, 's1', None, None, id='both_targets'),
    pytest.param(1, None, None, None, None, id='no_target'),
    pytest.param(1, BORROWER, None, STAMP, None, id='ended_at_alone'),
    pytest.param(1, BORROWER, None, None, 'returned', id='ended_as_alone'),
    pytest.param(1, BORROWER, None, STAMP, 'x', id='unknown_ended_as'),
    pytest.param(0, BORROWER, None, None, None, id='quantity_0'),
])
def test_the_checks_of_the_table_refuse(db, quantity, to_part, to_stock, ended_at, ended_as):
    refused(db, 'CHECK constraint failed',
            'INSERT INTO copy_lending(copy_part_id,quantity,to_copy_part_id,to_stock_id,lent_at,ended_at,ended_as) VALUES(1,?,?,?,?,?,?)',
            quantity, to_part, to_stock, STAMP, ended_at, ended_as)


def test_an_id_is_not_used_again_after_its_row_is_deleted(db):
    first = lend(db, quantity=1)
    db.execute('DELETE FROM copy_lending WHERE id=?', (first,))
    assert one(db, 'SELECT count(*) FROM copy_lending') == (0,)
    assert lend(db, quantity=1) > first
