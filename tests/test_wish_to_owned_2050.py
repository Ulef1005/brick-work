"""#2050 buy a wish or part of it: what stays wished, the filled count, the other lists, one operation and Undo. Invented data."""
from bs4 import BeautifulSoup
import pytest

from brickwork.core import admin, collection, errors, wishlists
from brickwork.store4.audit import OPERATION_KEY
from tests.api2 import rows, v2, write  # noqa: F401 (fixtures)
from tests.app4 import STAMP, app4, client, coll, pair, read, world  # noqa: F401 (fixtures)


def set_wish(coll, *, key='1000-2', quantity=3, owned=0, condition='any', **fields):
    wish = coll.add_wish(coll.item('sets', key), quantity=quantity, condition=condition, **fields)
    for _ in range(owned):
        coll.add_copy(key)
    return wish


def wish_row(coll, wish_id):
    return dict(coll.db.execute('SELECT * FROM wish WHERE id=?', (wish_id,)).fetchone())


def tables(coll):
    return {t: [tuple(r) for r in coll.db.execute(f'SELECT * FROM main.{t} ORDER BY 1')] for t in ('copy', 'stock', 'wish', 'event', 'job')}


def shown(client, wish_id):
    """The filled count on the Wishlist page, and the text of the facts on the wish's own page."""
    listed = BeautifulSoup(client.get('/planning/wishlist').data, 'html.parser').select_one('.bp-filled .mono').get_text(strip=True)
    detail = BeautifulSoup(client.get(f'/collection/wishes/{wish_id}').data, 'html.parser')
    return listed, ' '.join(' '.join(e.get_text(' ') for e in detail.select('.bc-wish-kv')).split())


@pytest.mark.parametrize('owned', [0, 1])
def test_a_part_buy_keeps_the_filled_count_on_both_pages(coll, client, owned):
    wish = set_wish(coll, owned=owned)
    listed, detail = shown(client, wish)
    assert listed == f'{owned} of 3' and f'Filled {owned} of 3' in detail
    made = wishlists.to_owned(coll.db, wish, 1)
    listed, detail = shown(client, wish)
    assert listed == f'{owned} of 2' and f'Filled {owned} of 2' in detail
    assert made['still_wanted'] == 2 - owned and len(made['ids']) == 1


@pytest.mark.parametrize('owned,bought', [(0, 3), (1, 2)])
def test_a_full_buy_closes_the_wish_and_leaves_its_numbers(coll, owned, bought):
    wish = set_wish(coll, owned=owned)
    made = wishlists.to_owned(coll.db, wish, bought)
    after = wish_row(coll, wish)
    assert made['still_wanted'] == 0 and len(made['ids']) == bought and after['archived_at']
    assert (after['quantity'], after['qty_filled_manual']) == (3, None)


def test_a_part_wish_grows_the_stock_line_and_keeps_the_filled_count(coll):
    plate, white = coll.item('parts', '3023'), coll.colour('15')
    wish = coll.add_wish(plate, colour=white, quantity=5, condition='new')
    line = coll.add_stock('part', plate, colour=white, quantity=2, condition='new')
    made = wishlists.to_owned(coll.db, wish, 1)
    assert made['ids'] == [line] and made['still_wanted'] == 2
    assert coll.db.execute('SELECT quantity FROM stock WHERE id=?', (line,)).fetchone()[0] == 3
    after = wish_row(coll, wish)
    assert (after['quantity'], after['qty_filled_manual'], after['archived_at']) == (4, 2, None)


def new_list(coll, name):
    return wishlists.save(coll.db, None, {'name': name})[0]


def test_other_lists_are_named_and_left_alone(coll):
    wish = set_wish(coll)
    for name in ('Zulu', 'Alpha'):
        set_wish(coll, wishlist=new_list(coll, name))
    old = new_list(coll, 'Old')
    set_wish(coll, wishlist=old)
    coll.sql('UPDATE wishlist SET archived_at=? WHERE id=?', (STAMP, old))
    gone = set_wish(coll, wishlist=new_list(coll, 'Gone'))
    coll.sql('UPDATE wish SET archived_at=? WHERE id=?', (STAMP, gone))
    others = 'SELECT * FROM wish WHERE id!=? ORDER BY id'
    before = [tuple(r) for r in coll.db.execute(others, (wish,))]
    assert wishlists.to_owned(coll.db, wish, 1)['other_lists'] == ['Alpha', 'Zulu']
    assert [tuple(r) for r in coll.db.execute(others, (wish,))] == before


def test_a_wish_in_another_colour_is_not_named(coll):
    brick, red, white = coll.item('parts', '3001'), coll.colour('4'), coll.colour('15')
    wish = coll.add_wish(brick, colour=red, quantity=3)
    coll.add_wish(brick, colour=white, quantity=3, wishlist=new_list(coll, 'White'))
    coll.add_wish(brick, colour=red, quantity=3, wishlist=new_list(coll, 'Red'))
    assert wishlists.to_owned(coll.db, wish, 1)['other_lists'] == ['Red']


@pytest.mark.parametrize('bought', [1, 3])
def test_one_undo_through_the_api_restores_the_wish_and_archives_the_copies(v2, coll, pair, bought):
    wish = set_wish(coll)
    response = write(v2, f'/wishes/{wish}/to-owned', body={'quantity': bought})
    assert response.status_code == 200, response.get_data(as_text=True)
    ids = response.json['data']['ids']
    assert write(v2, f"/events/{response.json['event_id']}/undo").status_code == 200
    after = wish_row(coll, wish)
    assert (after['quantity'], after['qty_filled_manual'], after['archived_at']) == (3, None, None)
    copies = rows(pair, 'SELECT id, archived_at FROM main.copy')
    assert sorted(c['id'] for c in copies) == sorted(ids) and all(c['archived_at'] for c in copies)


def keys(coll, ids):
    return [coll.db.execute('SELECT operation_key FROM event WHERE id=?', (i,)).fetchone()[0] for i in ids]


def test_both_events_share_one_operation_key(coll):
    wish = set_wish(coll)
    admin.end_operation()
    first = wishlists.to_owned(coll.db, wish, 1)
    assert OPERATION_KEY.get() is None
    one, two = keys(coll, first['event_ids'])
    assert one and one == two and first['event_ids'][0] < first['event_ids'][1]
    with admin.operation('x'):
        second = wishlists.to_owned(coll.db, wish, 1)
    assert keys(coll, second['event_ids']) == ['x', 'x']


def test_a_failing_wish_save_leaves_nothing_behind(coll, monkeypatch):
    wish = set_wish(coll)
    before = tables(coll)

    def refuse(*args, **kwargs):
        raise RuntimeError('synthetic failure')
    monkeypatch.setattr(collection, 'save', refuse)
    with pytest.raises(RuntimeError):
        wishlists.to_owned(coll.db, wish, 1)
    assert tables(coll) == before


@pytest.mark.parametrize('wished,made_as', [('any', 'used'), ('new', 'new')])
def test_the_default_condition_follows_the_wish(coll, wished, made_as):
    made = wishlists.to_owned(coll.db, set_wish(coll, condition=wished), 1)
    assert coll.db.execute('SELECT condition FROM copy WHERE id=?', (made['ids'][0],)).fetchone()[0] == made_as


def test_a_buy_closes_a_set_wish_that_was_already_filled(coll):
    wish = set_wish(coll, quantity=2, owned=2)
    assert wishlists.to_owned(coll.db, wish, 1)['still_wanted'] == 0
    after = wish_row(coll, wish)
    assert after['archived_at'] and (after['quantity'], after['qty_filled_manual']) == (2, None)


def test_a_buy_closes_a_part_wish_that_the_stock_already_fills(coll):
    plate, white = coll.item('parts', '3023'), coll.colour('15')
    wish = coll.add_wish(plate, colour=white, quantity=2, condition='new')
    coll.add_stock('part', plate, colour=white, quantity=2, condition='new')
    assert wishlists.to_owned(coll.db, wish, 1)['still_wanted'] == 0
    assert wish_row(coll, wish)['archived_at']


def test_the_given_condition_and_completeness_reach_the_copy(coll):
    made = wishlists.to_owned(coll.db, set_wish(coll, condition='used'), 1, 'new', completeness='sealed')
    row = coll.db.execute('SELECT condition,completeness FROM copy WHERE id=?', (made['ids'][0],)).fetchone()
    assert tuple(row) == ('new', 'sealed')


@pytest.mark.parametrize('quantity', [0, -1, None, 'x'])
def test_a_wrong_quantity_is_refused_and_writes_nothing(coll, quantity):
    wish = set_wish(coll)
    before = tables(coll)
    with pytest.raises(ValueError):
        wishlists.to_owned(coll.db, wish, quantity)
    assert tables(coll) == before


def test_more_than_the_wished_quantity_is_a_conflict_and_writes_nothing(coll):
    wish = set_wish(coll)
    before = tables(coll)
    with pytest.raises(errors.Conflict):
        wishlists.to_owned(coll.db, wish, 4)
    assert tables(coll) == before
