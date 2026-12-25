"""The lent rule (#1821): parts a parted-out copy has lent are neither found, missing nor to check, and the copy reads incomplete until they are back.

The main copy is the one of `test_one_count_1818`: 174 parts on the two lines of `1000-2`, 162 (3001 red, 2 missing) and 12 (3023 white, all lent).
There is no fixture for a lending, so `lend` writes the row by direct SQL. Invented data, no network."""
from collections import Counter
from contextlib import closing
import csv
from decimal import Decimal
import io
import re
from unittest import mock

from brickwork.core import (
    admin, collection, collection_export, completeness, endcard, ledger, lending, model_instance, models3d, order_missing, own_export, own_import, partout,
    planning, valuation, workbench,
)
from brickwork.core.connect import connect
from brickwork.core.listing import filter_rows
from brickwork.store4.connect import now
from brickwork.web import model_views
from tests.api2 import call, v2, validate, world  # noqa: F401  (fixtures)
from tests.app4 import STAMP, app4, client, coll, pair  # noqa: F401  (fixtures)
from tests.test_collection_item_page import item_page
from tests.test_model_state import _writable, ties_env  # noqa: F401  (fixture)
from tests.test_own_import import _edit_jsonl, _fresh_db, _receipt, _repack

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


# ---------- the same numbers in Ledger, Storage and the API ----------

def test_ledger_and_storage_show_the_lent_pieces_of_the_copy(coll):
    """The storage reads the copy as incomplete, and its bar holds the numbers behind "160/174 · 12 lent · 2 missing"."""
    cid = make_copy(coll)
    storage, _ = ledger.storage_save(coll.db, None, 'Shelf with a lender')
    coll.sql('UPDATE copy SET storage_id=? WHERE id=?', (storage, cid))
    lend(coll, line_id(coll, cid, PLATE), LENT)

    copies = [r for r in ledger.storage_detail(coll.db, storage)['rows'] if r['entity'] == 'copy']
    assert [(r['id'], r['completeness']) for r in copies] == [(cid, 'incomplete')]

    tile, = ledger.storage_view(coll.db, storage)['set_tiles']
    stored, = tile['copies']
    assert (stored['id'], stored['completeness']) == (cid, 'incomplete')
    bar = stored['bar']
    assert bar == bar_of(coll, cid)
    assert (bar[0], bar[2], bar[6], bar[1]) == (160, TOTAL, LENT, 2)


def test_api_copy_and_its_part_lines_carry_the_lent_pieces(v2, coll):
    """The copy body has the lent total, and only the line with the lent pieces has a lent count.

    Only the flag answers the lines, none is checked by itself, so the copy is no donor and has nothing available."""
    cid = make_copy(coll, checked=0)
    coll.tag('copy', cid, coll.flag('Set is checked', 'status'))
    plate = line_id(coll, cid, PLATE)
    lend(coll, plate, LENT)

    body = validate(call(v2, f'/copies/{cid}'), 'get_copies_by_id').json['data']
    assert (body['lent'], body['available'], body['completeness']) == (LENT, 0, 'incomplete')

    lines = validate(call(v2, f'/copies/{cid}/parts'), 'get_copies_by_id_parts').json['data']
    lent = {line['id']: line['lent'] for line in lines}
    assert {plate, line_id(coll, cid, BRICK)} <= set(lent)
    assert lent == {i: LENT if i == plate else 0 for i in lent}


# ---------- a hand mark in the other readers ----------

def test_hand_marked_copy_with_one_lent_piece_is_incomplete_in_statistics_export_and_api(v2, coll):
    """Every reader shows the copy as incomplete while one piece is lent; the stored mark survives a save and shows again afterwards."""
    cid = make_copy(coll, missing=0)
    mark_complete_by_hand(coll, cid)
    lending_id = lend(coll, line_id(coll, cid, PLATE), 1)

    def assert_read_as(status):
        assert completeness.shown(coll.db, [cid]) == {cid: status}
        assert admin.statistics(coll.db)['completeness'] == [{'label': status.capitalize(), 'count': 1}]
        rows = list(csv.DictReader(io.StringIO(collection_export.to_csv(coll.db, 'set')['content'])))
        assert [r['Completeness'] for r in rows] == [status.capitalize()]
        assert call(v2, f'/copies/{cid}').json['data']['completeness'] == status
        assert stored_mark(coll, cid) == ('complete', 'manual')

    assert_read_as('incomplete')

    # The edit sheet sends the stored completeness back with the change of the note.
    copy = coll.db.execute('SELECT * FROM copy WHERE id=?', (cid,)).fetchone()
    values = {k: copy[k] for k in ('condition', 'storage_id', 'place_id', 'completeness', 'completeness_source')}
    collection.save(coll.db, 'copy', [cid], dict(values, note='One piece is lent'))
    assert coll.db.execute('SELECT note FROM copy WHERE id=?', (cid,)).fetchone()[0] == 'One piece is lent'
    assert_read_as('incomplete')

    coll.sql("UPDATE copy_lending SET ended_at=?, ended_as='returned' WHERE id=?", (STAMP, lending_id))
    assert_read_as('complete')


# ---------- matching and ordering ----------

def test_a_checked_donor_with_lent_parts_is_never_completed_by_a_match(coll):
    """The donor has one missing piece, so a match could complete it until something of it is lent."""
    cid, line = make_donor(coll, missing=1)
    coll.tag('copy', cid, coll.flag('Set is checked', 'status'))

    def context():
        return workbench.completion_context(coll.db, workbench.gaps(coll.db))

    counts, completable = context()
    assert cid in counts and cid in completable

    lend(coll, line, 1)
    counts, completable = context()
    assert cid in counts                                # the gap is still there
    assert cid not in completable


def test_a_parted_out_copy_is_left_out_of_the_order_by_default(coll):
    """Its build state is the reason, without a flag that says so."""
    cid = make_copy(coll)
    row = next(r for r in order_missing.candidates(coll.db) if r['id'] == cid)
    assert row['to_sell'] == 'Parted out'
    assert order_missing.left_out(row, sell=True, gain=False) == 'Parted out'
    assert order_missing.left_out(row, sell=False, gain=False) is None


def test_lent_pieces_are_never_parts_to_order(coll):
    """Only the missing pieces are counted and ordered, and a copy that only has lent pieces needs nothing."""
    cid, only_lent = make_copy(coll), make_copy(coll, missing=0)
    lend(coll, line_id(coll, cid, PLATE), LENT)
    lend(coll, line_id(coll, only_lent, PLATE), LENT)

    rows = order_missing.candidates(coll.db)
    row = next(r for r in rows if r['id'] == cid)
    assert row['parts'] == 2
    assert sum(r['parts'] for r in rows if r['id'] == only_lent) == 0

    to_buy, _ = order_missing.combine(rows, {cid, only_lent})
    assert {(item, colour): quantity for (item, colour, _), quantity in to_buy.items()} == {(coll.item('parts', BRICK[0]), coll.colour(BRICK[1])): 2}


# ---------- the value ----------

PIECE = Decimal('0.50')


def fixed_part_price():
    """Every part quote is `PIECE` while this is active: the value tests are about the quantities, not about which quote is picked."""
    def quote(*args, **kwargs):
        return dict(price=PIECE, currency='EUR', condition='used', guide='sold', sold=14, source='bricklink', observed_at=now(), stale=False)
    return mock.patch.object(planning, 'quote', quote)


def make_priced(coll, *copies):
    """Mark the copies as used and checked, and give their set and every live line a used price: 100.00 for a set, `PIECE` for a line."""
    flag = coll.flag('Set is checked', 'status')
    items, lines = set(), set()
    for cid in copies:
        coll.tag('copy', cid, flag)
        coll.sql("UPDATE copy SET condition='used' WHERE id=?", (cid,))
        coll.sql('UPDATE copy_part SET checked=1 WHERE copy_id=? AND retired_at IS NULL', (cid,))
        items.add(coll.db.execute('SELECT item_id FROM copy WHERE id=?', (cid,)).fetchone()[0])
        lines |= {tuple(r) for r in coll.db.execute('SELECT item_id, color_id FROM copy_part WHERE copy_id=? AND copy_figure_id IS NULL AND is_spare=0 AND retired_at IS NULL', (cid,))}
    observed = now()
    for item in sorted(items):
        coll.price(item, '100.00', condition='used', sold=14, observed=observed)
    for item, colour in sorted(lines, key=str):
        coll.price(item, str(PIECE), condition='used', sold=14, observed=observed, colour=colour)


def worth_by_copy(coll):
    """`{copy id: worth}`; their sum is the collection's value."""
    with fixed_part_price():
        rows = valuation.copies(coll.db)
    assert all(r['worth'] is not None for r in rows), [(r['id'], r['worth_reason']) for r in rows]
    return {r['id']: r['worth']['amount'] for r in rows}


def parts_value(coll, *copies):
    """The value of the parts the copies hold, one by one."""
    with fixed_part_price():
        values = partout.values(coll.db, copies)
    assert all(v['value'] is not None for v in values.values()), values
    return sum(Decimal(v['value']) for v in values.values())


def test_lending_to_another_copy_keeps_the_collection_total_and_the_value_of_parts(coll):
    """The pieces leave the donor and fill the gap of the other copy, so what the donor loses the other copy gains."""
    donor, donor_line = make_donor(coll)
    receiver, receiver_line = make_donor(coll, build_state='built', missing=3)
    make_priced(coll, donor, receiver)
    worth, parts, donor_parts = worth_by_copy(coll), parts_value(coll, donor, receiver), parts_value(coll, donor)

    lend(coll, donor_line, 3, to_line=receiver_line)
    coll.sql('UPDATE copy_part SET missing=0 WHERE id=? AND retired_at IS NULL', (receiver_line,))      # the receiver holds the pieces now

    worth_after, parts_after = worth_by_copy(coll), parts_value(coll, donor, receiver)
    assert parts_value(coll, donor) == donor_parts - 3 * PIECE
    assert parts_after == parts, f'value of parts: {parts} before the lend, {parts_after} after it'
    assert worth_after[donor] < worth[donor], f'the lend does not reach the worth of the donor: {worth[donor]} before, {worth_after[donor]} after'
    total, total_after = sum(worth.values()), sum(worth_after.values())
    assert total_after == total, f'collection total: {total} before the lend, {total_after} after it'


def test_lending_to_loose_stock_moves_the_value_from_the_copies_to_the_stock(coll):
    """The pieces join a loose stock row of the same part and colour, so the copies and the loose pieces together keep their value.

    `valuation` adds up copies only and gives loose stock no value, so its own total falls by exactly the price of the lent pieces."""
    donor, donor_line = make_donor(coll)
    stock = coll.add_stock('part', coll.item('parts', BRICK[0]), colour=coll.colour(BRICK[1]), quantity=3)
    make_priced(coll, donor)

    def loose():
        """The loose pieces at the price of the part; the app has no such figure, so it is worked out here."""
        return coll.db.execute('SELECT quantity FROM stock WHERE id=?', (stock,)).fetchone()[0] * PIECE

    copies, parts, stock_value = sum(worth_by_copy(coll).values()), parts_value(coll, donor), loose()

    lend(coll, donor_line, 3)                           # `lend` uses the stock row that is there
    coll.sql('UPDATE stock SET quantity=quantity+3 WHERE id=?', (stock,))                               # the stock row holds the pieces now

    copies_after, parts_after, stock_after = sum(worth_by_copy(coll).values()), parts_value(coll, donor), loose()
    assert copies_after == copies - 3 * PIECE, f'total of the copies: {copies} before the lend, {copies_after} after it'
    assert parts_after + stock_after == parts + stock_value, f'value of parts: {parts + stock_value} before the lend, {parts_after + stock_after} after it'
    assert copies_after + stock_after == copies + stock_value, f'copies and loose stock: {copies + stock_value} before the lend, {copies_after + stock_after} after it'


# ---------- export and import ----------

def export_collection(coll):
    """The export file of the collection section, without the places and flags."""
    return own_export.build(coll.db, sections=['collection'])['content']


def exported_copy(content, cid):
    return next(r for r in own_import.read_zip(content)['tables']['copy'] if r['id'] == cid)


def exported_line(row, line):
    """The required set line of a part and colour in an exported copy."""
    found, = [p for p in row['lines']['parts'] if (p['item']['key'], p['color']['key']) == line and p['figure'] is None and not p['spare']]
    return found


def fresh_collection(tmp_path):
    """The path of a second, empty collection. Its catalogue lists the set with the quantities of `make_copy`, so an import is not capped below them."""
    path = _fresh_db(tmp_path)
    with closing(_writable(path)) as cat:
        for (part, colour), quantity in ((BRICK, 162), (PLATE, 12)):
            changed = cat.execute('''UPDATE catalogue.inventory_part SET quantity=? WHERE is_spare=0
                                     AND inventory_id IN (SELECT v.id FROM catalogue.inventory v JOIN catalogue.item s ON s.id=v.item_id WHERE s.kind='set' AND s.born_key=?)
                                     AND item_id IN (SELECT id FROM catalogue.item WHERE kind='part' AND born_key=?)
                                     AND color_id IN (SELECT id FROM catalogue.color WHERE born_provider='rebrickable' AND born_key=?)''', (quantity, SET, part, colour)).rowcount
            assert changed > 0, f'the set has no line of {part} in colour {colour} in the second catalogue'
    return path


def import_copy(db, content, cid):
    """Import the file; returns the answer of the apply and the new id of the copy that was `cid` in the file."""
    planned = own_import.plan(db, content)
    applied = own_import.apply(db, planned['id'], queue=False)
    return applied, _receipt(db, applied['event_id'])['origin'][cid]


def imported_missing(db, copy_id, line):
    """The missing count of the imported copy's required set line of a part and colour."""
    found, = db.execute('''SELECT cp.missing FROM main.copy_part cp JOIN main.item i ON i.id=cp.item_id JOIN main.color c ON c.id=cp.color_id
                           WHERE cp.copy_id=? AND i.born_key=? AND c.born_key=? AND cp.copy_figure_id IS NULL AND cp.is_spare=0
                           AND cp.retired_at IS NULL''', (copy_id, *line)).fetchall()
    return found[0]


def test_export_writes_lent_only_on_a_line_with_lent_parts(coll):
    """The line with 2 lent pieces says so beside its 0 missing; no other line, and no line of a copy without lending, has the key."""
    lender, other = make_copy(coll, missing=0), make_copy(coll)
    lend(coll, line_id(coll, lender, PLATE), 2)

    content = export_collection(coll)
    row = exported_copy(content, lender)
    plate = exported_line(row, PLATE)
    assert (plate['missing'], plate['lent']) == (0, 2)
    assert [p for p in row['lines']['parts'] if 'lent' in p] == [plate]

    lines = exported_copy(content, other)['lines']['parts']
    assert lines and all('lent' not in p for p in lines)


def test_import_reads_lent_parts_as_missing_and_says_so(coll, tmp_path):
    """The lending does not travel with the file, so its pieces arrive as missing and the answer names the copy."""
    cid = make_copy(coll, missing=0)
    lend(coll, line_id(coll, cid, PLATE), 2)
    content = export_collection(coll)
    item = exported_copy(content, cid)['item']

    with closing(connect(fresh_collection(tmp_path))) as db:
        applied, copy_id = import_copy(db, content, cid)
        assert imported_missing(db, copy_id, PLATE) == 2
        assert imported_missing(db, copy_id, BRICK) == 0
        assert applied['messages'] == [f"2 lent parts were read as missing in {item['key']} {item['name']}."]


def test_import_keeps_the_build_state_of_a_parted_out_copy(coll, tmp_path):
    """A parted-out copy is still parted out after the export and the import."""
    cid = make_copy(coll, missing=0)
    lend(coll, line_id(coll, cid, PLATE), 2)
    content = export_collection(coll)
    assert exported_copy(content, cid)['build_state'] == 'parted_out'

    with closing(connect(fresh_collection(tmp_path))) as db:
        _, copy_id = import_copy(db, content, cid)
        assert db.execute('SELECT build_state FROM main.copy WHERE id=?', (copy_id,)).fetchone()[0] == 'parted_out'


def test_an_old_export_without_the_lent_field_imports_as_before(coll, tmp_path):
    """Without the key the missing counts arrive as the file has them and the answer has no message."""
    cid = make_copy(coll)
    lend(coll, line_id(coll, cid, PLATE), 2)
    removed = []

    def without_lent(name, data):
        if name != 'data/copy.jsonl':
            return data

        def edit(rows):
            for row in rows:
                removed.extend(p.pop('lent') for p in row['lines']['parts'] if 'lent' in p)
        return _edit_jsonl(data, edit)

    content = _repack(export_collection(coll), mutate=without_lent)
    assert removed == [2]

    with closing(connect(fresh_collection(tmp_path))) as db:
        applied, copy_id = import_copy(db, content, cid)
        assert imported_missing(db, copy_id, BRICK) == 2
        assert imported_missing(db, copy_id, PLATE) == 0
        assert applied['counts']['copies'] == 1
        assert 'messages' not in applied


# ---------- the 3D model ----------

def make_model_copy(env, *, missing=0, quantity=None):
    """A copy of the set with the ready model of `ties_env`. Returns `(copy id, line id, positions)` of the part line the model places most often.

    The line gets `quantity` pieces, or as many as the model places."""
    coll = env['coll']
    placed = models3d.placements(env['db'], env['model_id'])
    split = {entry[:2] for entry in placed if entry is not None and len(entry) == 3}
    listed = {(item, colour) for item, colour, spare, _ in env['base_lines'] if not spare} - split
    (key, used), = Counter(entry for entry in placed if entry in listed).most_common(1)
    assert used >= 2, 'the model must place at least the 2 pieces these tests lend'
    cid = coll.add_copy('1000-1', build_state='parted_out')
    line = coll.db.execute('''SELECT id FROM copy_part WHERE copy_id=? AND item_id=? AND color_id=? AND copy_figure_id IS NULL
                              AND is_spare=0 AND retired_at IS NULL''', (cid, *key)).fetchone()[0]
    coll.sql('UPDATE copy_part SET quantity=?, missing=?, damaged=0, checked=1 WHERE id=? AND retired_at IS NULL', (quantity or used, missing, line))
    return cid, line, [pos for pos, entry in enumerate(placed) if entry == key]


def test_the_model_shows_lent_pieces_as_a_gap(ties_env):
    """The gap of a line is its missing plus its lent pieces, never more than its quantity."""
    env, db = ties_env, ties_env['db']
    cid, line, positions = make_model_copy(env, missing=1, quantity=10)

    def gap():
        found, = [r for r in collection.detail(db, env['set_id'], copy_id=cid)['consists'] if r.get('id') == line and r.get('color_id') is not None]
        state = models3d.copy_state(db, cid, env['model_id'])
        at = [pos for pos in state['missing'] if pos in positions]
        return models3d.gap_count(found), at, state['missing_placed'] + state['missing_not_placed']

    count, at, total = gap()
    assert (count, at) == (1, positions[-1:])

    lend(env['coll'], line, 2)
    count_after, at_after, total_after = gap()
    assert (count_after, at_after) == (1 + 2, positions[-3:])       # a model that places fewer pieces shows all it has
    assert total_after == total + 2

    assert models3d.gap_count({'missing': 2, 'lent': 3, 'quantity': 4}) == 4


def test_the_missing_tab_lists_lent_pieces(app4, ties_env):
    """The same copy before and after the lend: the tab has the lent pieces more, on the line they were lent from."""
    env, db = ties_env, ties_env['db']
    cid, line, _ = make_model_copy(env, missing=1, quantity=10)

    def missing_rows():
        detail = collection.detail(db, env['set_id'], copy_id=cid)
        with app4.test_request_context():
            missing, _, unplaced, *_ = model_views._missing_parts_data(db, env['model_id'], detail)
        return [r for r in (*missing, *unplaced) if r['kind'] == 'missing']

    def of_line(rows):
        return [r['missing'] for r in rows if r['copy_part_id'] == line]

    before = missing_rows()
    assert of_line(before) == [1]

    lend(env['coll'], line, 2)
    after = missing_rows()
    assert of_line(after) == [1 + 2]
    assert sum(r['missing'] for r in after) == sum(r['missing'] for r in before) + 2


def test_an_alternate_model_counts_lent_pieces_as_missing_once(ties_env, monkeypatch):
    """The model uses every piece of the line, so each lent piece is one missing piece and is not among the pieces found."""
    env, db, model_id = ties_env, ties_env['db'], ties_env['model_id']
    cid, line, positions = make_model_copy(env)
    real_get = models3d.get

    def as_alternate(_db, wanted, **kwargs):
        row = real_get(_db, wanted, **kwargs)
        return None if row is None else dict(row, flags=['alternate'])

    monkeypatch.setattr(models3d, 'get', as_alternate)
    placed = models3d.placements(db, model_id)

    def read_counts():
        """The counts, and the line's placed pieces that are neither missing nor damaged: the counts have no number for those."""
        state = models3d.copy_state(db, cid, model_id)
        found = set(positions) - set(state['missing']) - set(state['damaged'])
        return models3d._alternate_counts(db, env['set_id'], cid, model_id, placed), len(found)

    before, found_before = read_counts()
    assert found_before == len(positions)

    lend(env['coll'], line, 2)
    after, found_after = read_counts()
    assert after['missing'] == before['missing'] + 2
    assert found_after == found_before - 2
    for name in ('damaged', 'missing_figures', 'not_matched'):
        assert after[name] == before[name], name


def test_the_model_page_reads_a_copy_with_lent_parts_as_incomplete(coll):
    """The stored value shows while nothing is lent, before the lend and after the return."""
    cid = make_copy(coll, missing=0)
    mark_complete_by_hand(coll, cid)

    def shown():
        return model_instance._shown_copy(collection.detail(coll.db, coll.item('sets', SET), copy_id=cid))

    assert shown() == (cid, stored_mark(coll, cid)[0]) == (cid, 'complete')

    lending_id = lend(coll, line_id(coll, cid, PLATE), 2)
    assert shown() == (cid, 'incomplete')
    assert stored_mark(coll, cid) == ('complete', 'manual')

    coll.sql("UPDATE copy_lending SET ended_at=?, ended_as='returned' WHERE id=?", (STAMP, lending_id))
    assert shown() == (cid, 'complete')


# ---------- the outside review's points ----------

def test_the_part_panel_of_the_model_counts_lent_pieces_as_missing(ties_env):
    """The panel of one piece in the 3D view says what the view draws: a lent piece is not there."""
    env, db = ties_env, ties_env['db']
    cid, line, _ = make_model_copy(env, missing=1, quantity=10)

    def panel():
        for pos in range(200):
            info = model_instance.instance(db, collection, env['set_id'], env['model_id'], pos, copy_id=cid)
            if info and info.get('tied') and info['line'] and info['line'].get('id') == line:
                return info['missing'], info['have']

    assert panel() == (1, 9)
    lend(env['coll'], line, 2)
    assert panel() == (3, 7)


def test_the_import_names_only_the_lent_parts_the_line_has_room_for(coll, tmp_path):
    """The new copy's line holds fewer pieces than the file says: the answer counts what was written."""
    cid = make_copy(coll, missing=0)
    lend(coll, line_id(coll, cid, PLATE), LENT)

    def larger(name, data):
        if name != 'data/copy.jsonl':
            return data

        def edit(rows):
            for part in (p for row in rows for p in row['lines']['parts'] if 'lent' in p):
                part.update(quantity=40, lent=30)
        return _edit_jsonl(data, edit)

    with closing(connect(fresh_collection(tmp_path))) as db:
        applied, copy_id = import_copy(db, _repack(export_collection(coll), mutate=larger), cid)
        written = imported_missing(db, copy_id, PLATE)
        assert 0 < written < 30
        assert applied['messages'][0].startswith(f'{written} lent part')


def test_a_copy_never_checked_shows_its_lent_parts_and_what_is_to_check(coll):
    cid = make_copy(coll, missing=0, checked=0)
    lend(coll, line_id(coll, cid, PLATE), LENT)
    p = progress_of(coll, cid)
    assert p['known'] is True
    assert (p['found'], p['lent'], p['to_check']) == (0, LENT, 162)
    assert endcard.count_line(coll.db, cid) == f'0 found · 162 to check · {LENT} lent'


def test_donor_lines_can_be_narrowed_to_copies(coll):
    one, other = make_copy(coll), make_copy(coll)
    assert {r['copy_id'] for r in lending.donor_lines(coll.db)} == {one, other}
    assert {r['copy_id'] for r in lending.donor_lines(coll.db, copy_ids=[one])} == {one}
