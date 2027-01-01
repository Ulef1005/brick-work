"""One price verdict everywhere (#2057): the Wishlist, the wish page and the API filter `under_max` choose and judge a wish's price alike.

Invented data, no network."""
from decimal import Decimal

from bs4 import BeautifulSoup
import pytest

from brickwork.api2 import shapes
from brickwork.core import collection, currency, listing, planning
from tests.api2 import call, v2  # noqa: F401 (fixture)
from tests.app4 import app4, client, coll, pair  # noqa: F401 (fixtures)


def wanted(coll, condition='any', maximum='100', code='EUR'):
    """One set on the wishlist: `(item id, wish id)`."""
    item = coll.item('sets', '1000-2')
    return item, coll.add_wish(item, condition=condition, max_price=maximum, currency=code)


def price(coll, item, amount, condition, code='EUR'):
    """A sold price. Of two prices, the one recorded last is the choice by source priority and age."""
    coll.price(item, amount, condition=condition, currency=code, region='eu', observed=planning.now().isoformat())


def page_verdict(coll, item, wish):
    return collection.detail(coll.db, item, wish_id=wish)['wish_verdict']


def verdict(coll, v2, wish):
    """`(state, price amount, price condition)` on the Wishlist, checked to be the same on the wish page and in the API."""
    row = next(r for r in planning.wishes(coll.db) if r['id'] == wish)
    shown = row['display_price'] or {}
    page = page_verdict(coll, row['item_id'], wish)
    on_page = page['price'] or {}
    assert [on_page.get(k) for k in ('price', 'currency', 'condition')] == [shown.get(k) for k in ('price', 'currency', 'condition')]
    assert (page['state'], page['margin'], page['conversion']) == (row['wish_state'], row['max_margin'], row.get('max_conversion'))
    for value, state in (('true', 'under'), ('false', 'over')):
        found = [w['id'] for w in call(v2, f'/wishes?under_max={value}').json['data']]
        assert (wish in found) == (row['wish_state'] == state)
    assert call(v2, f'/wishes/{wish}').json['data']['current_price'] == shown.get('price')
    return row['wish_state'], shown.get('price'), shown.get('condition')


@pytest.mark.parametrize('condition,other', [('used', 'new'), ('new', 'used')])
@pytest.mark.parametrize('amount,state', [('90', 'under'), ('120', 'over')])
def test_used_and_new_take_their_own_price(coll, v2, condition, other, amount, state):
    item, wish = wanted(coll, condition)
    price(coll, item, amount, condition)
    price(coll, item, '50', other)
    assert verdict(coll, v2, wish) == (state, amount, condition)


@pytest.mark.parametrize('cheap,dear', [('new', 'used'), ('used', 'new')])
def test_any_takes_the_cheaper_price(coll, v2, cheap, dear):
    item, wish = wanted(coll)
    price(coll, item, '80', cheap)
    price(coll, item, '120', dear)                       # recorded last: alone it would be over
    assert verdict(coll, v2, wish) == ('under', '80', cheap)


def test_any_compares_after_conversion(coll, v2):
    currency.set_rate(coll.db, 'USD', '2')
    item, wish = wanted(coll)
    price(coll, item, '180', 'new', 'USD')               # 90 EUR, although the plain number is higher
    price(coll, item, '110', 'used')
    assert verdict(coll, v2, wish) == ('under', '180', 'new')
    found = page_verdict(coll, item, wish)
    assert found['margin'] == Decimal('10')
    assert (found['conversion']['amount'], found['conversion']['currency']) == ('90.00', 'EUR')


def test_any_with_a_tie_after_conversion_keeps_the_choice_made_without_a_max(coll, v2):
    currency.set_rate(coll.db, 'USD', '2')
    item, wish = wanted(coll)
    price(coll, item, '90', 'used')
    price(coll, item, '180', 'new', 'USD')               # 90 EUR, the same amount as used, and the choice without a max
    assert verdict(coll, v2, wish) == ('under', '180', 'new')


def test_a_condition_that_was_never_recorded_is_not_any(coll, v2):
    item, wish = wanted(coll)
    price(coll, item, '80', 'new')
    price(coll, item, '120', 'used')
    coll.sql('UPDATE wish SET condition=NULL WHERE id=?', (wish,))
    assert verdict(coll, v2, wish) == ('over', '120', 'used')


def test_any_counts_only_the_price_that_can_be_converted(coll, v2):
    item, wish = wanted(coll)
    price(coll, item, '110', 'used')
    price(coll, item, '50', 'new', 'USD')                # no rate
    assert verdict(coll, v2, wish) == ('over', '110', 'used')


def test_any_with_no_convertible_price_differs_and_shows_the_price_without_a_max(coll, v2):
    item, wish = wanted(coll)
    price(coll, item, '40', 'new', 'GBP')
    price(coll, item, '50', 'used', 'USD')
    assert verdict(coll, v2, wish) == ('differs', '50', 'used')
    coll.sql('UPDATE wish SET max_price=NULL, max_price_currency=NULL WHERE id=?', (wish,))
    assert verdict(coll, v2, wish) == ('nomax', '50', 'used')


def test_a_max_with_an_empty_currency_differs_and_stays_in_the_list(coll, v2):
    item, wish = wanted(coll)
    price(coll, item, '40', 'new')
    price(coll, item, '50', 'used')
    coll.sql("UPDATE wish SET max_price_currency='' WHERE id=?", (wish,))
    assert verdict(coll, v2, wish) == ('differs', '50', 'used')
    assert call(v2, f'/wishes/{wish}').json['data']['under_max'] is None
    assert wish in [w['id'] for w in call(v2, '/wishes').json['data']]


@pytest.mark.parametrize('amount,code,state,margin', [('100', 'EUR', 'under', '0'), ('100.01', 'EUR', 'over', '-0.01'),
                                                      ('200', 'USD', 'under', '0'), ('200.02', 'USD', 'over', '-0.01')])
def test_a_price_at_the_max_is_under_and_one_cent_more_is_over(coll, v2, amount, code, state, margin):
    currency.set_rate(coll.db, 'USD', '2')
    item, wish = wanted(coll)
    price(coll, item, amount, 'new', code)
    assert verdict(coll, v2, wish) == (state, amount, 'new')
    assert page_verdict(coll, item, wish)['margin'] == Decimal(margin)


def test_any_without_a_max_keeps_the_choice_by_source_priority(coll, v2):
    item, wish = wanted(coll, maximum=None, code=None)
    price(coll, item, '50', 'new')
    price(coll, item, '90', 'used')
    assert verdict(coll, v2, wish) == ('nomax', '90', 'used')


def test_a_price_with_box_never_makes_a_wish_under(coll, v2):
    item, wish = wanted(coll)
    coll.price(item, '60', guide='valuation', slot='boxed', currency='EUR', source='brickset', observed=planning.now().isoformat())
    assert verdict(coll, v2, wish) == ('noprice', None, None)
    price(coll, item, '120', 'used')
    assert verdict(coll, v2, wish) == ('over', '120', 'used')


def test_the_filter_on_rows_without_a_state_never_compares_across_currencies():
    def row(identifier, shown, maximum, code):
        return dict(id=identifier, number=identifier, archived_at=None, price=shown, max_price=maximum, max_price_currency=code)
    rows = [row('1', ['USD', '1'], '3', 'EUR'), row('2', ['EUR', '1'], '3', None), row('3', ['', '1'], '3', 'EUR'),
            row('4', ['EUR', '0.30'], '0.3', 'EUR'), row('5', ['EUR', '0.31'], '0.3', 'EUR'), row('6', None, '3', 'EUR'),
            row('7', ['EUR', '1'], None, None)]
    assert [r['id'] for r in listing.filter_rows(rows, filters={'under_max': 'true'})] == ['4']
    assert [r['id'] for r in listing.filter_rows(rows, filters={'under_max': 'false'})] == ['5']


def test_the_heading_counts_a_wish_under_through_its_cheaper_price(coll, v2, client):
    item, wish = wanted(coll)
    price(coll, item, '80', 'new')
    price(coll, item, '120', 'used')
    assert verdict(coll, v2, wish) == ('under', '80', 'new')
    soup = BeautifulSoup(client.get('/planning/wishlist').data, 'html.parser')
    assert soup.h1.get_text(strip=True) == '1 of 1 wanted set is under your max'


def more_wishes(coll, count, tag):
    """`count` wishes on Any with a max, each with a used and a new price."""
    for index in range(count):
        item = coll.local('set', f'Bulk {tag} {index}', born_key=f'{tag}-{index}')
        coll.add_wish(item, condition='any', max_price='100', currency='EUR')
        price(coll, item, '120', 'used')
        price(coll, item, '180', 'new', 'USD')


@pytest.mark.parametrize('project', [planning.wishes, shapes.wish_rows], ids=['wishlist', 'api'])
def test_the_number_of_reads_does_not_grow_with_the_wishes(coll, project):
    currency.set_rate(coll.db, 'USD', '2')

    def count():
        statements = []
        coll.db.set_trace_callback(statements.append)
        try:
            project(coll.db)
        finally:
            coll.db.set_trace_callback(None)
        return len([s for s in statements if s.lstrip().upper().startswith('SELECT')])
    more_wishes(coll, 5, 'few')
    small = count()
    more_wishes(coll, 40, 'bulk')
    assert count() == small
