"""The line that says how many parts donor copies have (#1827), on the set page and in Complete sets: the real pages. Invented data, no network."""
import re

from bs4 import BeautifulSoup
import pytest

from brickwork.core import collection
from tests.api2 import app4, coll, pair  # noqa: F401  (fixtures)
from tests.app4 import client  # noqa: F401  (fixture)
from tests.test_lent_parts_1821 import make_donor
from tests.test_take_from_donors_1825 import loose_bricks, make_borrower

LINK = 'Open Matchmaker ›'
CASES = [(1, 10, 'The part to {} is in a donor copy'), (3, 10, 'All 3 to {} are in donor copies'),
         (3, 2, '2 of the 3 to {} are in donor copies'), (3, 1, '1 of the 3 to {} is in a donor copy')]


def set_item(coll, cid):
    """`(item id, set number)` of a copy's set."""
    item_id = coll.db.execute('SELECT item_id FROM copy WHERE id=?', (cid,)).fetchone()[0]
    return item_id, collection.decorate(coll.db, [dict(item_id=item_id)])[0]['item_no']


def lines(client, url):
    """`([(text, address)], page text)` of the donor lines of a page."""
    response = client.get(url)
    assert response.status_code == 200, response.text[-500:]
    document = BeautifulSoup(response.text, 'html.parser')
    found = [(re.sub(r'\s+', ' ', p.span.get_text()).strip(), p.a['href'], p.a.get_text()) for p in document.select('[data-donor-line]')]
    return found, re.sub(r'\s+', ' ', document.get_text(' '))


def set_page(coll, cid):
    return f'/collection/item/{set_item(coll, cid)[0]}?copy={cid}'


def search_address(coll, cid):
    return f'/workbench/match?q={set_item(coll, cid)[1]}'


@pytest.mark.parametrize('missing,given,words', CASES)
def test_the_set_page_says_what_donors_have_of_the_parts_to_order(client, coll, missing, given, words):
    cid, _ = make_borrower(coll, missing=missing)
    make_donor(coll, quantity=given)

    found, text = lines(client, set_page(coll, cid))

    assert found == [(words.format('order'), search_address(coll, cid), LINK)]
    assert f'{missing} to order' in text


@pytest.mark.parametrize('missing,given,words', CASES)
def test_complete_sets_says_what_donors_have_of_the_parts_to_buy(client, coll, missing, given, words):
    cid, _ = make_borrower(coll, missing=missing)
    make_donor(coll, quantity=given)

    found, text = lines(client, '/planning/complete-sets')

    assert found == [(words.format('buy'), search_address(coll, cid), LINK)]
    assert f'{missing} to buy' in text


def test_loose_stock_comes_first_and_the_number_to_order_stays(client, coll):
    cid, _ = make_borrower(coll, missing=6)
    loose_bricks(coll, 2)
    make_donor(coll, quantity=3)

    found, text = lines(client, set_page(coll, cid))

    assert [f[0] for f in found] == ['3 of the 4 to order are in donor copies']
    assert '2 can be taken' in text and '4 to order' in text


def test_without_a_donor_or_with_enough_loose_stock_there_is_no_line(client, coll):
    cid, _ = make_borrower(coll, missing=2)
    assert lines(client, set_page(coll, cid))[0] == lines(client, '/planning/complete-sets')[0] == []

    make_donor(coll, quantity=5)
    loose_bricks(coll, 2)
    assert lines(client, set_page(coll, cid))[0] == []


def test_the_link_opens_the_matchmaker_with_this_set(client, coll):
    cid, _ = make_borrower(coll, missing=2)
    make_donor(coll, quantity=5)

    response = client.get(lines(client, set_page(coll, cid))[0][0][1])

    document = BeautifulSoup(response.text, 'html.parser')
    assert document.select_one('#bw-workbench')['data-q'] == set_item(coll, cid)[1]
    assert document.select_one(f'article[data-copy-id="{cid}"]')
