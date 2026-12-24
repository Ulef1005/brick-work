"""The lent rule (#1821): parts a parted-out copy has lent are neither found, missing nor to check, and the copy reads incomplete until they are back.

The main copy is the one of `test_one_count_1818`: 174 parts on the two lines of `1000-2`, 162 (3001 red, 2 missing) and 12 (3023 white, all lent).
There is no fixture for a lending, so `lend` writes the row by direct SQL. Invented data, no network."""
import re

from brickwork.core import collection, completeness, lending
from brickwork.core.listing import filter_rows
from tests.app4 import STAMP, app4, client, coll, pair  # noqa: F401  (fixtures)
from tests.test_collection_item_page import item_page

SET = '1000-2'
TOTAL = 174
LENT = 12
BRICK, PLATE = ('3001', '4'), ('3023', '15')


# ---------- arranging ----------

def line_id(coll, cid, line):
    """The id of the copy's live, required set line of a part and colour."""
    part, colour = line
    return coll.db.execute('''SELECT id FROM copy_part WHERE copy_id=? AND item_id=? AND color_id=? AND copy_figure_id IS NULL
                              AND is_spare=0 AND retired_at IS NULL''', (cid, coll.item('parts', part), coll.colour(colour))).fetchone()[0]


def make_copy(coll, *, missing=2, damaged=0, checked=1, build_state='parted_out'):
    """A copy of 174 parts on two lines; the gaps are on the line of 162."""
    cid = coll.add_copy(SET, build_state=build_state)
    for line, quantity in ((BRICK, 162), (PLATE, 12)):
        coll.sql('UPDATE copy_part SET quantity=? WHERE id=?', (quantity, line_id(coll, cid, line)))
    coll.mark(cid, *BRICK, missing=missing, damaged=damaged, checked=checked)
    coll.mark(cid, *PLATE, checked=checked)
    return cid


def lend(coll, donor_line, quantity, *, to_line=None):
    """An open lending, to another copy's line or else to loose stock (one stock row per test, whatever is lent)."""
    stock = None
    if to_line is None:
        held = coll.db.execute('SELECT id FROM stock').fetchone()
        stock = held[0] if held else coll.add_stock('part', coll.item('parts', PLATE[0]), colour=coll.colour(PLATE[1]), quantity=LENT)
    return coll.sql('INSERT INTO copy_lending(copy_part_id,quantity,to_copy_part_id,to_stock_id,lent_at) VALUES(?,?,?,?,?)',
                    (donor_line, quantity, to_line, stock, STAMP)).lastrowid


def mark_complete_by_hand(coll, cid):
    coll.sql("UPDATE copy SET completeness='complete', completeness_source='manual' WHERE id=?", (cid,))


# ---------- reading ----------

def bar_of(coll, cid):
    return collection._copy_bars(coll.db, [cid])[cid]


def progress_of(coll, cid):
    return collection.detail(coll.db, coll.item('sets', SET), copy_id=cid)['progress']


def list_row(coll):
    item = coll.item('sets', SET)
    return next(r for r in collection.listing(coll.db, 'S') if r['item_id'] == item)


def found_by_status(coll, status):
    """The item ids the status filter keeps. The filter reads a record's `status`, which holds the list row's `statuses`."""
    records = [dict(r, status=r['statuses']) for r in collection.listing(coll.db, 'S')]
    return [r['item_id'] for r in filter_rows(records, filters={'status': status})]


def stored_mark(coll, cid):
    return tuple(coll.db.execute('SELECT completeness, completeness_source FROM copy WHERE id=?', (cid,)).fetchone())


# ---------- the numbers of the copy ----------

def test_bars_detail_and_list_show_found_lent_missing(coll):
    cid = make_copy(coll)
    lend(coll, line_id(coll, cid, PLATE), LENT)

    bar = bar_of(coll, cid)
    assert len(bar) == 7                                # the seventh value is there because something is lent
    found, missing, total, lent = bar[0], bar[1], bar[2], bar[6]
    assert (found, missing, total, lent) == (160, 2, TOTAL, LENT)
    assert found + missing + lent == total

    p = progress_of(coll, cid)
    assert (p['found'], p['missing_pieces'], p['total'], p['lent'], p['to_check']) == (160, 2, TOTAL, LENT, 0)
    assert p['found'] + p['missing_pieces'] + p['lent'] == p['total']

    row = list_row(coll)
    assert row['lent'] == LENT
    assert row['statuses'] == ['incomplete']
    assert row['bars'] == [bar]
    assert row['bars'][0][0] + row['missing'] + row['lent'] == row['bars'][0][2]


def test_switching_set_checked_off_keeps_numbers_non_negative(coll):
    # No line is checked by itself: only the flag answers them, so switching it off changes every line.
    cid = make_copy(coll, checked=0)
    flag = coll.flag('Set is checked', 'status')
    coll.tag('copy', cid, flag)
    lend(coll, line_id(coll, cid, PLATE), LENT)
    assert bar_of(coll, cid)[0] == progress_of(coll, cid)['found'] == 160

    coll.sql('DELETE FROM copy_flag WHERE copy_id=? AND flag_id=?', (cid, flag))

    bar, p, row = bar_of(coll, cid), progress_of(coll, cid), list_row(coll)
    assert all(n >= 0 for n in bar if n is not None)
    assert all(n >= 0 for n in p.values() if isinstance(n, int))
    assert all(row[k] >= 0 for k in ('quantity', 'missing', 'damaged', 'lent', 'missing_parts', 'missing_figures'))
    assert row['bars'] == [bar]

    found, missing, total, lent = bar[0], bar[1], bar[2], bar[6]
    assert (found, missing, total, lent) == (0, 2, TOTAL, LENT)
    assert total - found - missing - lent == p['to_check'] == 160
    assert p['found'] + p['missing_pieces'] + p['lent'] + p['to_check'] == p['total'] == TOTAL


# ---------- the shown completeness ----------

def test_hand_marked_complete_reads_incomplete_while_lent(coll):
    cid = make_copy(coll, missing=0)
    mark_complete_by_hand(coll, cid)
    item = coll.item('sets', SET)
    lending_id = lend(coll, line_id(coll, cid, PLATE), LENT)

    def assert_shown(status, other):
        assert completeness.shown(coll.db, [cid]) == {cid: status}
        assert list_row(coll)['statuses'] == [status]
        assert found_by_status(coll, status) == [item]
        assert found_by_status(coll, other) == []
        assert stored_mark(coll, cid) == ('complete', 'manual')

    assert_shown('incomplete', 'complete')

    # A save of the edit sheet sends the stored values back; it must not write the shown one.
    copy = coll.db.execute('SELECT * FROM copy WHERE id=?', (cid,)).fetchone()
    collection.save(coll.db, 'copy', [cid], {k: copy[k] for k in ('condition', 'storage_id', 'place_id', 'note', 'completeness', 'completeness_source')})
    assert_shown('incomplete', 'complete')

    coll.sql("UPDATE copy_lending SET ended_at=?, ended_as='returned' WHERE id=?", (STAMP, lending_id))
    assert_shown('complete', 'incomplete')


def test_damaged_parts_alone_do_not_change_a_hand_mark(coll):
    cid = make_copy(coll, missing=0, damaged=3)
    mark_complete_by_hand(coll, cid)
    assert completeness.shown(coll.db, [cid]) == {cid: 'complete'}
    assert list_row(coll)['damaged'] == 3
    assert list_row(coll)['statuses'] == ['complete']
    assert found_by_status(coll, 'complete') == [coll.item('sets', SET)]
    assert found_by_status(coll, 'incomplete') == []


# ---------- the part's own numbers ----------

def test_in_sets_colours_and_used_in_match_before_and_after_a_lend(coll):
    item, colour = coll.item('parts', PLATE[0]), coll.colour(PLATE[1])

    def totals():
        """The pieces of the part over all copies, as each of the three readers counts them, and the used-in pieces by copy."""
        grouped = {}
        collection._add_in_sets(coll.db, 'part', grouped, [])
        colours = {r['color_id']: r['quantity'] for r in collection.part_colours(coll.db, item)}
        used = {r['copy_id']: r['quantity'] for r in collection._used_in(coll.db, item, colour, 'part')}
        return dict(in_sets=grouped[item, colour]['in_sets'], colours=colours[colour], used_in=sum(used.values())), used

    # The destination is there first, so what the totals gain afterwards is the donor's contribution alone.
    destination = coll.add_copy('1000-1')
    destination_only, _ = totals()

    def donor_part():
        now, used = totals()
        return {name: now[name] - destination_only[name] for name in now}, used

    donor = make_copy(coll, missing=0)
    before, used_before = donor_part()
    assert before == dict(in_sets=12, colours=12, used_in=12)
    assert used_before[donor] == 12

    # The rule: lent pieces leave the donor's numbers. The donor after the lend plus the lent pieces is the donor before it, so a lent
    # piece is counted once, as lent, and not a second time as the donor's. The destination's own numbers do not move.
    lent = 0
    for quantity in (5, 7):
        lend(coll, line_id(coll, donor, PLATE), quantity, to_line=line_id(coll, destination, PLATE))
        lent += quantity
        after, used_after = donor_part()
        assert {name: before[name] - after[name] for name in before} == dict(in_sets=lent, colours=lent, used_in=lent)
        assert {name: after[name] + lent for name in after} == before
        assert used_after.get(donor, 0) + lent == used_before[donor]
        assert used_after[destination] == used_before[destination]
    assert donor not in used_after                      # everything is lent: the donor no longer holds the part


# ---------- what a donor can give ----------

def make_donor(coll, *, set_key=SET, build_state='parted_out', **changes):
    """A copy whose only checked line is 3001 red, 4 pieces without a gap; `changes` are columns of that line. Returns `(copy id, line id)`."""
    cid = coll.add_copy(set_key, build_state=build_state)
    coll.sql('UPDATE copy_part SET checked=0 WHERE copy_id=?', (cid,))
    line = line_id(coll, cid, BRICK)
    columns = {'quantity': 4, 'missing': 0, 'damaged': 0, 'checked': 1, **changes}
    coll.sql('UPDATE copy_part SET ' + ','.join(f'{k}=?' for k in columns) + ' WHERE id=?', (*columns.values(), line))
    return cid, line


def test_donor_lines_leave_out_damaged_spare_figure_unanswered_archived_and_fully_lent(coll):
    control, control_line = make_donor(coll, quantity=10, missing=1, damaged=2)
    lend(coll, control_line, 3)

    # Damaged: the rule takes damaged pieces off a line, it does not drop the line, so a line gives nothing when all 4 are damaged.
    make_donor(coll, damaged=4)

    # Spare: the spare line of 1000-1 is the only checked line of its copy.
    spare, _ = make_donor(coll, set_key='1000-1', checked=0)
    assert coll.sql('UPDATE copy_part SET quantity=4, checked=1 WHERE copy_id=? AND is_spare=1 AND copy_figure_id IS NULL', (spare,)).rowcount == 1

    # Figure: the parts of fig-000004 in 1000-1, checked and without a gap, in their own quantities.
    figure, _ = make_donor(coll, set_key='1000-1', checked=0)
    assert coll.sql('UPDATE copy_part SET checked=1 WHERE copy_id=? AND is_spare=0 AND copy_figure_id IS NOT NULL', (figure,)).rowcount > 0

    # Unanswered: another line of the copy was checked (it has nothing to give), this one was not.
    unanswered, _ = make_donor(coll, checked=0)
    coll.sql('UPDATE copy_part SET missing=quantity, checked=1 WHERE id=?', (line_id(coll, unanswered, PLATE),))

    archived, _ = make_donor(coll)
    coll.sql('UPDATE copy SET archived_at=? WHERE id=?', (STAMP, archived))

    _, lent_line = make_donor(coll)
    lend(coll, lent_line, 4)

    make_donor(coll, checked=0)                         # no check at all: no line checked, no flag
    built, built_line = make_donor(coll, build_state='built')

    brick, plate = (coll.item('parts', BRICK[0]), coll.colour(BRICK[1])), (coll.item('parts', PLATE[0]), coll.colour(PLATE[1]))
    lines = lending.donor_lines(coll.db)
    assert [(r['copy_id'], r['copy_part_id']) for r in lines] == [(control, control_line)]
    assert (lines[0]['item_id'], lines[0]['color_id']) == brick
    assert lines[0]['have'] == 10 - 1 - 2 - 3

    # Only a parted-out copy gives by default; the same line is there when its state is asked for.
    assert [(r['copy_id'], r['copy_part_id'], r['have']) for r in lending.donor_lines(coll.db, states=('built',))] == [(built, built_line, 4)]

    # `wanted` narrows to its pairs: with a second line that qualifies, each pair finds its own line.
    plate_line = line_id(coll, control, PLATE)
    coll.sql('UPDATE copy_part SET checked=1 WHERE id=?', (plate_line,))
    assert {r['copy_part_id'] for r in lending.donor_lines(coll.db)} == {control_line, plate_line}
    assert [r['copy_part_id'] for r in lending.donor_lines(coll.db, wanted=[brick])] == [control_line]
    assert [r['copy_part_id'] for r in lending.donor_lines(coll.db, wanted=[plate])] == [plate_line]
    assert lending.donor_lines(coll.db, wanted=[]) == []


def test_open_by_line_is_one_query_for_any_number_of_copies(coll):
    copies, expected = [], []
    for quantity in range(1, 6):
        cid = make_copy(coll)
        line = line_id(coll, cid, PLATE)
        lend(coll, line, quantity)
        copies.append(cid)
        expected.append((line, quantity))

    for count in (1, 5):
        statements = []
        coll.db.set_trace_callback(statements.append)
        try:
            result = lending.open_by_line(coll.db, copies[:count])
        finally:
            coll.db.set_trace_callback(None)
        assert result == dict(expected[:count])
        assert len(statements) == 1
        assert 'copy_lending' in statements[0]


# ---------- nothing lent ----------

def test_no_lending_leaves_the_set_page_unchanged(coll, client):
    cid = make_copy(coll, build_state=None)
    soup = item_page(client, coll.item('sets', SET), copy=cid)
    assert soup.select_one('[aria-label="Copy progress"]') is not None      # the page of the copy, not an error page
    assert 'd-lent' not in str(soup)
    words = [soup.get_text(' '), *(n['aria-label'] for n in soup.select('[aria-label]'))]
    assert not any(re.search(r'\blent\b', text, re.IGNORECASE) for text in words)
    assert bar_of(coll, cid) == [172, 2, TOTAL, 0, 0, None]                 # six values, no seventh
    assert 'lent' not in progress_of(coll, cid)


def test_the_set_page_says_what_is_lent_and_reads_incomplete(client, coll):
    """The tags and the bar's words of a copy marked complete by hand (frame 195)."""
    cid = make_copy(coll, missing=0)
    mark_complete_by_hand(coll, cid)

    def tags():
        soup = item_page(client, coll.item('sets', SET), copy=cid)
        return [t for n in soup.select('.bc-hero-status .bc-status, .bc-fact .bc-status, .bc-sheet .bc-status') if (t := n.get_text(strip=True)) in ('Complete', 'Incomplete')], soup

    before, _ = tags()
    assert before and set(before) == {'Complete'}
    lend(coll, line_id(coll, cid, PLATE), LENT)
    after, soup = tags()
    assert len(after) == len(before) and set(after) == {'Incomplete'}
    assert soup.select_one('.d-lent') is not None and '12 lent' in soup.get_text(' ')


def test_a_line_that_holds_nothing_stays_in_used_in_unless_it_was_lent(coll):
    """Only a lend takes a copy out of "used in"; a line of quantity 0 is listed as before."""
    cid = make_copy(coll, missing=0)
    coll.sql('UPDATE copy_part SET quantity=0 WHERE id=?', (line_id(coll, cid, PLATE),))
    used = collection._used_in(coll.db, coll.item('parts', PLATE[0]), coll.colour(PLATE[1]), 'part')
    assert [u['copy_id'] for u in used] == [cid]
