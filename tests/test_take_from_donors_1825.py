"""Take from donors (#1825): `matches` can offer the parts of a parted-out copy, and `group_matches` counts each source once.

The part is 3001 red. A borrower is a built copy of `test_lent_parts_1821` that lacks some of it, a donor is `make_donor` with the pieces
it has. Rows are applied by the real `transfer` and lend. Invented data, no network."""
import re

import pytest

from brickwork.core import errors, lending, undo, workbench
from tests.app4 import coll, pair  # noqa: F401  (fixtures)
from tests.test_lend_and_return_1823 import RETURN_FIRST, add_figure, add_line, everything, lend, local_item, restored
from tests.test_lent_parts_1821 import BRICK, line_id, make_copy, make_donor

NEW_KEYS = {'source_kind', 'source_copy_id'}


# ---------- helpers ----------

def make_borrower(coll, missing=6):
    """A built copy that lacks some red bricks. Returns `(copy id, line id)`."""
    cid = make_copy(coll, missing=missing, build_state='built')
    return cid, line_id(coll, cid, BRICK)


def loose_bricks(coll, quantity):
    return coll.add_stock('part', coll.item('parts', BRICK[0]), colour=coll.colour(BRICK[1]), quantity=quantity)


def offered(coll, all_gaps=None):
    """The part rows of `matches` with donors."""
    return [r for r in workbench.matches(coll.db, all_gaps=all_gaps, donors=True) if r['target'] == 'part']


def of_donors(rows):
    return [r for r in rows if r['source_kind'] == 'copy']


def part_gaps(coll, cid):
    return [g for g in workbench.gaps(coll.db) if g['copy_id'] == cid and g['target'] == 'part']


def covered(coll, cid, rows, all_gaps):
    """The covered pieces of one copy's group."""
    group, = [g for g in workbench.group_matches(coll.db, rows, all_gaps) if g['copy']['id'] == cid]
    return group['covered']


# ---------- matches ----------

def test_loose_stock_counts_first_and_a_donor_gives_the_rest(coll):
    cid, to_line = make_borrower(coll)
    stock = loose_bricks(coll, 4)
    donor, line = make_donor(coll, quantity=10)

    rows = offered(coll)

    assert [(r['source_kind'], r['source_id'], r['have'], r['suggested']) for r in rows] == [('stock', stock, 4, 4), ('copy', line, 10, 2)]
    loose, given = rows
    assert (given['source_copy_id'], given['copy_id'], given['target_id'], given['source_note'], given['storage']) == (donor, cid, to_line, None, None)

    coll.sql('UPDATE stock SET quantity=6 WHERE id=?', (stock,))
    assert [(r['source_kind'], r['suggested']) for r in offered(coll)] == [('stock', 6)]
    coll.sql('UPDATE stock SET quantity=4 WHERE id=?', (stock,))

    workbench.transfer(coll.db, loose['source_id'], cid, loose['target'], loose['target_id'], loose['suggested'])
    lend(coll, given['source_id'], given['suggested'], to_copy_part_id=given['target_id'])
    assert part_gaps(coll, cid) == []


def test_the_donor_that_covers_the_most_comes_first(coll):
    make_borrower(coll)
    _, small = make_donor(coll, quantity=2)
    _, middle = make_donor(coll, quantity=8)
    _, large = make_donor(coll, quantity=10)                    # made last: the order is not the order of the ids

    rows = offered(coll)

    assert [(r['source_id'], r['suggested']) for r in rows] == [(large, 6), (middle, 6), (small, 2)]


def test_in_a_tie_loose_stock_comes_before_a_donor_whatever_the_order_of_the_gaps(coll):
    first, _ = make_borrower(coll)
    second, _ = make_borrower(coll)
    loose_bricks(coll, 3)
    make_donor(coll, quantity=3)
    all_gaps = workbench.gaps(coll.db)

    rows = offered(coll, all_gaps)

    assert [(r['copy_id'], r['source_kind'], r['suggested']) for r in rows] == [
        (cid, kind, 3) for cid in sorted((first, second)) for kind in ('stock', 'copy')]
    assert offered(coll, list(reversed(all_gaps))) == rows


def test_a_parted_out_copy_gets_no_donor_row_for_its_own_gap(coll):
    parted = make_copy(coll)
    make_donor(coll, quantity=10)
    assert part_gaps(coll, parted)
    assert of_donors(offered(coll)) == []

    coll.sql("UPDATE copy SET build_state='built' WHERE id=?", (parted,))
    assert [r['copy_id'] for r in of_donors(offered(coll))] == [parted]


def test_without_donors_the_rows_are_as_if_no_donor_were_there(coll):
    make_borrower(coll)
    loose_bricks(coll, 4)
    before = workbench.matches(coll.db)
    assert before and all(not NEW_KEYS & set(r) for r in before)

    make_donor(coll, quantity=10)

    assert workbench.matches(coll.db) == before
    assert of_donors(offered(coll))


def test_the_number_of_statements_does_not_grow_with_the_number_of_gaps(coll):
    """The gaps are read before the count, so it holds the statements of the matching alone."""
    make_donor(coll, quantity=10)
    loose_bricks(coll, 1)

    def run():
        all_gaps = workbench.gaps(coll.db)
        seen = []
        coll.db.set_trace_callback(seen.append)
        try:
            rows = workbench.matches(coll.db, all_gaps=all_gaps, donors=True)
        finally:
            coll.db.set_trace_callback(None)
        return len(seen), len(of_donors(rows))

    make_borrower(coll)
    small, few = run()
    for _ in range(10):
        make_borrower(coll)
    large, many = run()

    assert (few, many) == (1, 11)
    assert large == small


# ---------- group_matches ----------

def two_lines(coll):
    """A copy that lacks 3 of a set line and 3 of a figure line of one part and colour. Returns `(copy id, set line id, figure line id)`."""
    cid, set_line = make_borrower(coll, missing=3)
    figure = add_figure(coll, cid, local_item(coll, 'minifigure', 'M', 'syn001'))
    figure_line = add_line(coll, cid, coll.item('parts', BRICK[0]), coll.colour(BRICK[1]), 3, figure=figure, missing=3)
    return cid, set_line, figure_line


def test_a_line_inside_a_figure_is_not_offered_and_every_offered_row_can_be_applied(coll):
    cid, set_line, _ = two_lines(coll)
    _, line = make_donor(coll, quantity=4)

    rows = offered(coll)

    assert [(r['copy_id'], r['target_id'], r['source_id'], r['suggested']) for r in rows] == [(cid, set_line, line, 3)]
    for r in rows:
        _, event = lend(coll, r['source_id'], r['suggested'], to_copy_part_id=r['target_id'])
        undo.undo_event(coll.db, event)


def test_a_donor_line_that_fills_two_gaps_of_a_copy_is_counted_once(coll):
    """A copy has one set line per part and colour, and a line inside a figure is no gap of `gaps`. So the second gap is handed in: the
    real one again, on the id of the figure line."""
    cid, set_line, figure_line = two_lines(coll)
    _, line = make_donor(coll, quantity=4)
    gap, = part_gaps(coll, cid)
    all_gaps = [gap, dict(gap, target_id=figure_line)]

    rows = workbench.matches(coll.db, all_gaps=all_gaps, donors=True)

    assert sorted((r['target_id'], r['source_id'], r['suggested']) for r in rows) == sorted([(set_line, line, 3), (figure_line, line, 3)])
    assert covered(coll, cid, rows, all_gaps) == covered(coll, cid, list(reversed(rows)), all_gaps) == 4


# ---------- picker ----------

def picked(coll, cid, **options):
    """The picker row of the red brick for one chosen copy."""
    key = (coll.item('parts', BRICK[0]), coll.colour(BRICK[1]))
    row, = [r for r in workbench.picker(coll.db, [cid], **options) if (r['item_id'], r['color_id']) == key]
    return row


def donor_tuples(row):
    return [(d['copy_part_id'], d['have'], d['storage_id'], d['copy_id']) for d in row['donors']]


def test_the_picker_offers_no_donor_when_loose_stock_covers_all(coll):
    cid, _ = make_borrower(coll)
    loose_bricks(coll, 8)
    make_donor(coll, quantity=10)

    row = picked(coll, cid, donors=True)

    assert (row['loose'], row['donors']) == (8, [])


def test_the_picker_offers_a_donor_when_loose_stock_covers_some(coll):
    cid, _ = make_borrower(coll)
    loose_bricks(coll, 4)
    donor, line = make_donor(coll, quantity=10)

    row = picked(coll, cid, donors=True)

    assert row['loose'] == 4
    assert donor_tuples(row) == [(line, 10, None, donor)]


def test_the_picker_offers_a_donor_when_there_is_no_loose_stock(coll):
    cid, _ = make_borrower(coll)
    donor, line = make_donor(coll, quantity=10)

    row = picked(coll, cid, donors=True)

    assert row['loose'] == 0
    assert donor_tuples(row) == [(line, 10, None, donor)]


def test_the_picker_offers_no_donor_for_the_needs_of_parted_out_copies(coll):
    parted = make_copy(coll)
    make_donor(coll, quantity=10)

    row = picked(coll, parted, donors=True)

    assert (row['loose'], row['donors']) == (0, [])


def test_the_picker_counts_no_need_of_a_parted_out_copy_chosen_together_with_others(coll):
    """The chosen donor lends to the other chosen copy; its own gap raises nothing."""
    cid, _ = make_borrower(coll, missing=3)
    parted = make_copy(coll, missing=2)
    row, = [r for r in workbench.picker(coll.db, [cid, parted], donors=True) if r['item_id'] == coll.item('parts', BRICK[0])]
    assert (row['total'], [d['copy_id'] for d in row['donors']]) == (5, [parted])

    loose_bricks(coll, 3)
    row, = [r for r in workbench.picker(coll.db, [cid, parted], donors=True) if r['item_id'] == coll.item('parts', BRICK[0])]
    assert (row['total'], row['loose'], row['donors']) == (5, 3, [])


def test_a_parted_out_copy_is_lent_nothing_and_a_find_that_names_one_writes_nothing(coll):
    _, first_line = make_borrower(coll, missing=3)
    parted_line = line_id(coll, make_copy(coll, missing=3), BRICK)
    donor, line = make_donor(coll, quantity=10)
    message = 'A parted-out copy takes no parts from another donor'
    before = everything(coll)

    with pytest.raises(ValueError, match=message):
        lend(coll, line, 2, to_copy_part_id=parted_line)
    assert everything(coll) == before
    refused_find(coll, message, ValueError, 'set', {first_line: 3, parted_line: 3}, 6, donor)      # the first one was written and taken back


def test_a_find_that_is_only_recorded_does_not_ask_what_the_donor_has(coll):
    donor, _ = make_donor(coll, quantity=1)
    find(coll, 'list', {}, 4, donor)
    assert lendings(coll) == []


def test_a_find_that_is_only_recorded_still_names_a_donor(coll):
    built = make_copy(coll, missing=0, build_state='built')
    refused_find(coll, 'The donor no longer has these parts', errors.StaleMatch, 'list', {}, 1, built)


def test_an_archived_borrower_is_stale_whatever_its_build_state(coll):
    parted = make_copy(coll, missing=3)
    target = line_id(coll, parted, BRICK)
    _, line = make_donor(coll, quantity=10)
    coll.db.execute("UPDATE main.copy SET archived_at='2026-12-25T00:00:00Z' WHERE id=?", (parted,))
    coll.db.commit()
    with pytest.raises(errors.StaleMatch, match='Missing count changed'):
        lend(coll, line, 2, to_copy_part_id=target)


def test_without_donors_the_picker_rows_have_no_new_keys(coll):
    cid, _ = make_borrower(coll)
    loose_bricks(coll, 4)
    make_donor(coll, quantity=10)

    rows = workbench.picker(coll.db, [cid], donors=False)

    assert rows and all(not {'loose', 'donors'} & set(r) for r in rows)


# ---------- found ----------

def find(coll, destination, assignments, amount, donor):
    """The real `found` of the red brick with a donor. Returns the event id."""
    return workbench.found(coll.db, coll.item('parts', BRICK[0]), coll.colour(BRICK[1]), destination, assignments, amount, donor_copy_id=donor)


def lendings(coll):
    return [dict(r) for r in coll.db.execute('SELECT * FROM copy_lending ORDER BY id')]


def event_count(coll):
    return coll.db.execute('SELECT count(*) FROM event').fetchone()[0]


def receipt_count(coll):
    """The `workbench` receipts alone: a find to loose stock can leave other events after its commit."""
    return coll.db.execute("SELECT count(*) FROM event WHERE entity_kind='workbench'").fetchone()[0]


def refused_find(coll, sentence, error, *request):
    """The find is refused with this sentence and writes nothing."""
    before, count = everything(coll), event_count(coll)
    with pytest.raises(error, match=re.escape(sentence)):
        find(coll, *request)
    assert (everything(coll), event_count(coll)) == (before, count)


def test_found_lends_from_one_donor_to_two_copies_under_one_event_and_undo_restores_all(coll):
    first, first_line = make_borrower(coll, missing=2)
    second, second_line = make_borrower(coll, missing=3)
    donor, line = make_donor(coll, quantity=10)
    before, count = everything(coll), event_count(coll)

    event = find(coll, 'set', {first_line: 2, second_line: 3}, 5, donor)

    assert [(r['copy_part_id'], r['to_copy_part_id'], r['quantity']) for r in lendings(coll)] == [(line, first_line, 2), (line, second_line, 3)]
    assert part_gaps(coll, first) == part_gaps(coll, second) == []
    assert event_count(coll) == count + 1

    undo.undo_event(coll.db, event)
    restored(coll, before)


def test_found_to_loose_stock_with_a_donor_is_one_lending_to_a_loose_row(coll):
    donor, line = make_donor(coll, quantity=10)
    count = receipt_count(coll)

    find(coll, 'loose', {}, 4, donor)

    row, = lendings(coll)
    stock, = coll.db.execute('SELECT * FROM stock').fetchall()
    assert (row['copy_part_id'], row['quantity'], row['to_stock_id'], row['to_copy_part_id']) == (line, 4, stock['id'], None)
    assert (stock['item_id'], stock['color_id'], stock['quantity']) == (coll.item('parts', BRICK[0]), coll.colour(BRICK[1]), 4)
    assert receipt_count(coll) == count + 1


def test_found_that_is_only_recorded_lends_nothing(coll):
    donor, _ = make_donor(coll, quantity=10)
    count = event_count(coll)

    find(coll, 'list', {}, 4, donor)

    assert lendings(coll) == []
    assert event_count(coll) == count + 1


def test_found_with_too_few_pieces_at_the_donor_is_stale_and_writes_nothing(coll):
    _, first_line = make_borrower(coll, missing=3)
    _, second_line = make_borrower(coll, missing=3)
    donor, _ = make_donor(coll, quantity=3)

    refused_find(coll, 'The donor no longer has these parts', errors.StaleMatch, 'loose', {}, 4, donor)
    refused_find(coll, 'The donor no longer has these parts', errors.StaleMatch, 'set', {first_line: 3, second_line: 3}, 6, donor)


def test_undo_of_a_found_is_refused_once_its_lending_is_returned(coll):
    cid, to_line = make_borrower(coll, missing=3)
    donor, _ = make_donor(coll, quantity=10)
    event = find(coll, 'set', {to_line: 3}, 3, donor)
    row, = lendings(coll)
    assert lending.end(coll.db, [row['id']], 'returned')['ended'] == [row['id']]
    before = everything(coll)

    with pytest.raises(ValueError, match=re.escape(RETURN_FIRST)):
        undo.undo_event(coll.db, event)

    assert everything(coll) == before
    assert [g['need'] for g in part_gaps(coll, cid)] == [3]
    assert not undo.is_undone(coll.db, event)


def test_found_refuses_a_donor_for_the_gap_of_a_parted_out_copy(coll):
    parted = make_copy(coll)
    donor, _ = make_donor(coll, quantity=10)

    refused_find(coll, 'A parted-out copy takes no parts from another donor', ValueError, 'set', {line_id(coll, parted, BRICK): 2}, 2, donor)
