"""One count of the parts present on every screen (#1818): found, to check and missing add up to the total, and damaged pieces are found.

No fixture set has 174 parts, so `make_copy` sets the quantities of the two lines of `1000-2` by SQL: 162 (3001 red, with the gaps) and 12
(3023 white, the line left unchecked in case b). Invented data, no network."""
import pytest

from brickwork.core import collection, endcard
from tests.app4 import app4, client, coll, pair  # noqa: F401  (fixtures)
from tests.test_collection_item_page import item_page

SET = '1000-2'
TOTAL = 174


def make_copy(coll, *, missing=2, damaged=3, brick_checked=1, plate_checked=1):
    """A copy of 174 parts on two lines; the gaps are on the line of 162."""
    cid = coll.add_copy(SET)
    for part, quantity in (('3001', 162), ('3023', 12)):
        coll.sql('UPDATE copy_part SET quantity=? WHERE copy_id=? AND item_id=? AND copy_figure_id IS NULL AND is_spare=0',
                 (quantity, cid, coll.item('parts', part)))
    coll.mark(cid, '3001', '4', missing=missing, damaged=damaged, checked=brick_checked)
    coll.mark(cid, '3023', '15', checked=plate_checked)
    return cid


def switch_checked_on(coll, cid):
    coll.tag('copy', cid, coll.flag('Set is checked', 'status'))


def progress_of(coll, cid):
    return collection.detail(coll.db, coll.item('sets', SET), copy_id=cid)['progress']


def bar_found(coll, cid):
    return collection._copy_bars(coll.db, [cid])[cid][0]


def page_of(coll, client, cid):
    """`(soup, progress block, its text with single spaces, the aria-label of its bar)`."""
    soup = item_page(client, coll.item('sets', SET), copy=cid)
    progress = soup.select_one('[aria-label="Copy progress"]')
    labels = [n['aria-label'] for n in progress.select('[aria-label]')]
    bar = next((label for label in labels if ' present' in label), '')
    return soup, progress, ' '.join(progress.get_text().split()), bar


def fold_keys(soup):
    return [k.get_text(strip=True) for k in soup.select('[data-bc-copy-head] .bw-fold-key')]


def test_a_all_checked_counts_damaged_as_found(coll):
    cid = make_copy(coll)
    p = progress_of(coll, cid)
    assert (p['found'], p['to_check'], p['missing']) == (172, 0, 5)
    assert bar_found(coll, cid) == 172


def test_b_unchecked_pieces_are_to_check(coll):
    cid = make_copy(coll, plate_checked=0)
    p = progress_of(coll, cid)
    assert (p['found'], p['to_check']) == (160, 12)
    assert bar_found(coll, cid) == 160


def test_c_set_is_checked_answers_every_line(coll):
    cid = make_copy(coll, plate_checked=0)
    switch_checked_on(coll, cid)
    p = progress_of(coll, cid)
    assert (p['found'], p['to_check']) == (172, 0)
    assert bar_found(coll, cid) == 172


def test_c_a_sealed_copy_has_nothing_to_check(coll):
    cid = make_copy(coll, missing=0, damaged=0, plate_checked=0)
    coll.sql("UPDATE copy SET completeness='sealed' WHERE id=?", (cid,))
    p = progress_of(coll, cid)
    assert (p['found'], p['to_check']) == (TOTAL, 0)


@pytest.mark.parametrize('plate_checked,flag', [(1, False), (0, False), (0, True)])
def test_d_found_to_check_and_missing_add_up(coll, plate_checked, flag):
    cid = make_copy(coll, plate_checked=plate_checked)
    if flag:
        switch_checked_on(coll, cid)
    p = progress_of(coll, cid)
    assert p['total'] == TOTAL
    assert p['found'] + p['to_check'] + p['missing_pieces'] == p['total']


def test_e_page_all_checked(coll, client):
    soup, progress, text, bar = page_of(coll, client, make_copy(coll))
    assert progress.select_one('.bc-progress-present').get_text() == '172/174'
    assert '172/174' in fold_keys(soup)
    assert bar.startswith('172 present')
    assert '2 missing' in bar and '3 damaged' in bar
    assert '2 missing · 3 damaged' in text


def test_e_page_with_pieces_to_check(coll, client):
    soup, progress, text, bar = page_of(coll, client, make_copy(coll, plate_checked=0))
    assert progress.select_one('.bc-progress-present').get_text() == '160/174'
    assert '160/174' in fold_keys(soup)
    assert '12 to check' in text and '12 to check' in bar
    # Text and labels only: the links hold random copy ids, which may contain any digits.
    assert '172' not in text
    assert not any('172' in n['aria-label'] for n in progress.select('[aria-label]'))


def test_f_count_line(coll):
    assert endcard.count_line(coll.db, make_copy(coll)) == '172 of 174 parts · 2 missing · 3 damaged'
    assert endcard.count_line(coll.db, make_copy(coll, plate_checked=0)) == '160 of 174 parts · 12 to check · 2 missing · 3 damaged'


def test_f_count_line_with_gaps_but_no_line_answered(coll):
    cid = make_copy(coll, brick_checked=0, plate_checked=0)
    assert endcard.count_line(coll.db, cid) == '0 of 174 parts · 172 to check · 2 missing · 3 damaged'


@pytest.mark.parametrize('stock', [0, 1])
def test_g_parts_to_order_include_the_damaged(coll, client, stock):
    cid = make_copy(coll)
    if stock:
        coll.add_stock('part', coll.item('parts', '3001'), colour=coll.colour('4'), quantity=stock)
    p = progress_of(coll, cid)
    assert (p['missing'], p['can_take']) == (5, stock)
    soup = page_of(coll, client, cid)[0]
    assert soup.select_one('.bc-coverage')['aria-label'] == f'{stock} in loose stock, {5 - stock} to order'
    assert f'{5 - stock} to order' in soup.get_text()


def test_h_never_checked_without_gaps_is_only_the_total(coll):
    cid = make_copy(coll, missing=0, damaged=0, brick_checked=0, plate_checked=0)
    assert endcard.count_line(coll.db, cid) == '174 parts'
