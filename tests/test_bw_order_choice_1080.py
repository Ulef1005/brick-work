"""`bw_order_choice` (#1080): how the Order missing parts query is read against the copies, pinned on a werkzeug MultiDict table.

Pure on `(rows, args)`: invented rows, no database, no network."""
from urllib.parse import parse_qs, urlsplit

import pytest
from werkzeug.datastructures import MultiDict

from brickwork.web.views import bw_order_choice
from tests.app4 import app4, client, coll, csrf, pair  # noqa: F401 (fixtures)
from tests.test_bw_order_missing_225 import scene


def row(identifier, set_num, to_sell=None, gain=5):
    return dict(id=identifier, set_num=set_num, to_sell=to_sell, gain=gain, parts=10, figures=0, theme='', item_no=set_num, number_text=set_num, name=set_num, label='')


ROWS = [row('a', '1-1'), row('b', '2-1', to_sell='To sell'), row('c', '3-1', gain=None), row('d', '4-1')]


def ask(*pairs):
    return bw_order_choice(ROWS, MultiDict(pairs))


@pytest.mark.parametrize('pairs, chosen, sell, gain', [
    ([], ['a', 'c', 'd'], True, False),                                                  # no sel: every shown copy that is not left out
    ([('sel', 'all')], ['a', 'c', 'd'], True, False),
    ([('sel', 'none')], [], True, False),
    ([('sell', '0'), ('sell', '1')], ['a', 'c', 'd'], True, False),                      # the last value of a repeated switch counts
    ([('sell', '1'), ('sell', '0')], ['a', 'b', 'c', 'd'], False, False),
    ([('sell', '')], ['a', 'c', 'd'], True, False),                                      # an empty value is not 0
    ([('gain', '0'), ('gain', '1')], ['a', 'd'], True, True),
    ([('gain', 'yes')], ['a', 'c', 'd'], True, False),                                   # an unknown value is off
    ([('sel', '1'), ('copy', 'a'), ('copy', 'b'), ('copy', 'zz')], ['a', 'b'], True, False),
    ([('sel', '1'), ('copy', 'a'), ('sell', '0'), ('was_sell', '1')], ['a', 'b'], False, False),   # a switch changed since the page was drawn lets b back in
    ([('sel', '1'), ('copy', 'a'), ('copy', 'c'), ('gain', '1'), ('was_gain', '0')], ['a'], True, True),   # and a gain switch turned on leaves c out
    ([('sel', '1'), ('copy', 'b'), ('was_sell', '1')], ['b'], True, False),               # a hand-ticked left-out copy stays ticked
    ([('sel', 'except'), ('omit', 'a,d')], ['b', 'c'], True, False),
    ([('sel', 'except'), ('omit', ',,x')], ['a', 'b', 'c', 'd'], True, False),            # empty and unknown ids are ignored
    ([('sel', 'except')], ['a', 'b', 'c', 'd'], True, False),
    ([('sel', 'bogus')], ['a', 'c', 'd'], True, False),                                   # an unknown sel reads as the default
])
def test_the_query_is_read_into_the_choice(pairs, chosen, sell, gain):
    choice = ask(*pairs)
    assert choice['chosen'] == chosen and choice['sell'] is sell and choice['gain'] is gain
    assert choice['out']['b'] == ('To sell' if sell else None)


@pytest.mark.parametrize('pairs, prefer, step, tab, sort', [
    ([], False, 'choose', '', 'missing'),
    ([('prefer', '0'), ('prefer', '1')], True, 'choose', '', 'missing'),
    ([('prefer', '1'), ('prefer', '0')], False, 'choose', '', 'missing'),
    ([('step', 'review'), ('sort', 'number'), ('tab', 'nowhere')], False, 'review', '', 'number'),
    ([('step', 'other'), ('sort', 'nowhere')], False, 'choose', '', 'missing'),
])
def test_the_other_arguments_fall_back_to_their_defaults(pairs, prefer, step, tab, sort):
    choice = ask(*pairs)
    assert (choice['prefer'], choice['step'], choice['tab'], choice['sort']) == (prefer, step, tab, sort)


def test_the_links_of_a_review_of_two_copies_carry_the_choice(coll, client, monkeypatch):
    from brickwork.web import views
    seen = {}
    monkeypatch.setattr(views, 'render_template', lambda name, **context: seen.update(context) or '')
    s = scene(coll)
    ids = [s['first'], s['gate']]
    query = [('sel', '1'), ('copy', ids[0]), ('copy', ids[1]), ('step', 'review'), ('prefer', '1')]
    assert client.get('/planning/order-missing-parts', query_string=query).status_code == 200
    page = seen['page']
    for href in (page['export_url'], page['csv_url']):
        got = parse_qs(urlsplit(href).query)
        assert sorted(got['copy']) == sorted(ids) and got['prefer'] == ['1'] and 'sel' not in got
    assert page['export_url'].startswith('/planning/order-missing-parts/missing-parts.xml?')
    assert page['csv_url'].startswith('/planning/order-missing-parts/pick-a-brick.csv?')
    got = parse_qs(urlsplit(page['review_url']).query)
    assert sorted(got['copy']) == sorted(ids) and got['sel'] == ['1'] and got['step'] == ['review']
    assert got['was_sell'] == ['1'] and got['was_gain'] == ['0'] and got['prefer'] == ['1']
