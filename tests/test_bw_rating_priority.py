"""Rating on Edit set and priority on Edit wish (#732): the sheet posts strings, the core stores ints, the sheet shows the
stored value, Clear is the only way to clear it, and Undo brings back the value it replaced."""
from bs4 import BeautifulSoup

from tests.app4 import app4, client, coll, csrf, pair, post, read, world  # noqa: F401 (fixtures)


def sheet(client, url):
    return BeautifulSoup(client.get(url).text, 'html.parser').select_one('dialog#bc-edit')


def copy_url(w, copy):
    return f'/collection/item/{w.keep}?copy={copy}'


def wish_url(w):
    return f'/collection/wishes/{w.wish_part}'


def rating(read, copy):
    with read() as db:
        return db.execute('SELECT rating FROM copy WHERE id=?', (copy,)).fetchone()[0]


def priority(read, wish):
    with read() as db:
        return db.execute('SELECT priority FROM wish WHERE id=?', (wish,)).fetchone()[0]


def events(read):
    with read() as db:
        return db.execute('SELECT COUNT(*) FROM event').fetchone()[0]


# ---------- the rating on Edit set ----------

def test_the_rating_is_stored_from_the_strings_the_web_sheet_posts(world, read, client):
    token = csrf(client)
    w = world
    r = post(client, token, 'save', entity='copy', ids=[w.copy_a], values={'rating': '4'})
    assert r.status_code == 200, r.json
    assert rating(read, w.copy_a) == 4
    r = post(client, token, 'save', entity='copy', ids=[w.copy_a], values={'rating': '2'})
    assert r.status_code == 200, r.json
    assert rating(read, w.copy_a) == 2
    r = post(client, token, 'save', entity='copy', ids=[w.copy_b], values={'rating': 4})
    assert r.status_code == 200, r.json
    assert rating(read, w.copy_b) == 4, 'an int from another client is stored as it is'


def test_an_empty_string_clears_the_rating(world, read, client):
    token = csrf(client)
    w = world
    assert post(client, token, 'save', entity='copy', ids=[w.copy_a], values={'rating': '4'}).status_code == 200
    r = post(client, token, 'save', entity='copy', ids=[w.copy_a], values={'rating': ''})
    assert r.status_code == 200, r.json
    assert rating(read, w.copy_a) is None, 'the core reads an empty string as clear'


def test_a_rating_the_core_refuses_is_refused_and_writes_nothing(world, read, client):
    token = csrf(client)
    w = world
    assert post(client, token, 'save', entity='copy', ids=[w.copy_a], values={'rating': '4'}).status_code == 200
    before = events(read)
    for bad in ('0', '6', 'high'):
        r = post(client, token, 'save', entity='copy', ids=[w.copy_a], values={'rating': bad})
        assert r.status_code == 400, bad
        assert rating(read, w.copy_a) == 4, bad
    assert events(read) == before, 'a refused save makes no event'


def test_undo_puts_back_the_rating_it_replaced(world, read, client):
    token = csrf(client)
    w = world
    other = '2' if rating(read, w.copy_a) != 2 else '3'
    assert post(client, token, 'save', entity='copy', ids=[w.copy_a], values={'rating': '4'}).status_code == 200
    second = post(client, token, 'save', entity='copy', ids=[w.copy_a], values={'rating': other})
    assert second.status_code == 200, second.json
    assert rating(read, w.copy_a) == int(other)
    assert post(client, token, 'undo', event_id=second.json['event_id']).status_code == 200
    assert rating(read, w.copy_a) == 4


def test_undo_brings_a_cleared_rating_back(world, read, client):
    token = csrf(client)
    w = world
    assert post(client, token, 'save', entity='copy', ids=[w.copy_a], values={'rating': '4'}).status_code == 200
    cleared = post(client, token, 'save', entity='copy', ids=[w.copy_a], values={'rating': ''})
    assert cleared.status_code == 200 and rating(read, w.copy_a) is None
    assert post(client, token, 'undo', event_id=cleared.json['event_id']).status_code == 200
    assert rating(read, w.copy_a) == 4


# ---------- the priority on Edit wish ----------

def test_the_priority_is_stored_from_the_strings_the_web_sheet_posts(world, read, client):
    token = csrf(client)
    w = world
    r = post(client, token, 'save', entity='wish', ids=[w.wish_part], values={'priority': '3'})
    assert r.status_code == 200, r.json
    assert priority(read, w.wish_part) == 3
    r = post(client, token, 'save', entity='wish', ids=[w.wish_part], values={'priority': 5})
    assert r.status_code == 200, r.json
    assert priority(read, w.wish_part) == 5, 'an int from another client is stored as it is'


def test_an_empty_string_clears_the_priority(world, read, client):
    token = csrf(client)
    w = world
    assert post(client, token, 'save', entity='wish', ids=[w.wish_part], values={'priority': '3'}).status_code == 200
    r = post(client, token, 'save', entity='wish', ids=[w.wish_part], values={'priority': ''})
    assert r.status_code == 200, r.json
    assert priority(read, w.wish_part) is None, 'the core reads an empty string as clear'


def test_a_priority_the_core_refuses_is_refused_and_writes_nothing(world, read, client):
    token = csrf(client)
    w = world
    assert post(client, token, 'save', entity='wish', ids=[w.wish_part], values={'priority': '3'}).status_code == 200
    before = events(read)
    for bad in ('0', '1000', 'x'):
        r = post(client, token, 'save', entity='wish', ids=[w.wish_part], values={'priority': bad})
        assert r.status_code == 400, bad
        assert priority(read, w.wish_part) == 3, bad
    assert events(read) == before, 'a refused save makes no event'


def test_undo_puts_back_the_priority_it_replaced(world, read, client):
    token = csrf(client)
    w = world
    other = '1' if priority(read, w.wish_part) != 1 else '2'
    assert post(client, token, 'save', entity='wish', ids=[w.wish_part], values={'priority': '3'}).status_code == 200
    second = post(client, token, 'save', entity='wish', ids=[w.wish_part], values={'priority': other})
    assert second.status_code == 200, second.json
    assert priority(read, w.wish_part) == int(other)
    assert post(client, token, 'undo', event_id=second.json['event_id']).status_code == 200
    assert priority(read, w.wish_part) == 3


def test_undo_brings_a_cleared_priority_back(world, read, client):
    token = csrf(client)
    w = world
    assert post(client, token, 'save', entity='wish', ids=[w.wish_part], values={'priority': '3'}).status_code == 200
    cleared = post(client, token, 'save', entity='wish', ids=[w.wish_part], values={'priority': ''})
    assert cleared.status_code == 200 and priority(read, w.wish_part) is None
    assert post(client, token, 'undo', event_id=cleared.json['event_id']).status_code == 200
    assert priority(read, w.wish_part) == 3


# ---------- what the sheets show ----------

def test_the_copy_sheet_has_six_rating_radios_and_checks_the_stored_one(world, read, client):
    token = csrf(client)
    w = world
    assert post(client, token, 'save', entity='copy', ids=[w.copy_a], values={'rating': '4'}).status_code == 200
    form = sheet(client, copy_url(w, w.copy_a)).select_one('form#bc-edit-form')
    fieldset = form.select_one('fieldset.bc-rating')
    assert fieldset and fieldset.select_one('legend').get_text() == 'Your rating'
    assert fieldset.select_one('label.bc-clear').get_text() == 'Clear'
    radios = fieldset.select('input[name=rating]')
    assert [i['value'] for i in radios] == ['1', '2', '3', '4', '5', ''], 'the stars from 1 to 5 in keyboard order, then Clear'
    assert [i['value'] for i in radios if i.has_attr('checked')] == ['4']
    assert len(fieldset.select('svg')) == 5
    assert not form.select('[name=priority]'), 'the copy sheet has no priority'
    assert post(client, token, 'save', entity='copy', ids=[w.copy_a], values={'rating': ''}).status_code == 200
    again = sheet(client, copy_url(w, w.copy_a)).select_one('form#bc-edit-form')
    radios = again.select('fieldset.bc-rating input[name=rating]')
    assert [i['value'] for i in radios if i.has_attr('checked')] == [''], 'Clear is checked when the rating is empty'


def test_the_rating_sits_after_the_completeness_fieldset_and_before_the_switches(world, client):
    w = world
    form = sheet(client, copy_url(w, w.copy_a)).select_one('form#bc-edit-form')
    order = list(form.descendants)
    assert order.index(form.select_one('fieldset.bc-segments')) < order.index(form.select_one('fieldset.bc-rating')) < order.index(form.select_one('.bc-switches'))


def test_the_wish_sheet_has_five_priority_segments_and_clear_before_the_price(world, read, client):
    token = csrf(client)
    w = world
    assert post(client, token, 'save', entity='wish', ids=[w.wish_part], values={'priority': '3'}).status_code == 200
    form = sheet(client, wish_url(w)).select_one('form#bc-edit-form')
    fieldset = form.select_one('fieldset.bc-priority')
    assert fieldset and fieldset.select_one('legend').get_text() == 'Priority'
    radios = fieldset.select('input[name=priority]')
    assert [i['value'] for i in radios] == ['1', '2', '3', '4', '5', '']
    assert [i['value'] for i in radios if i.has_attr('checked')] == ['3']
    assert not form.select('[name=rating]'), 'the wish sheet has no rating'
    order = list(form.descendants)
    assert order.index(fieldset) < order.index(form.select_one('[name=max_price]'))
    assert post(client, token, 'save', entity='wish', ids=[w.wish_part], values={'priority': ''}).status_code == 200
    again = sheet(client, wish_url(w)).select('fieldset.bc-priority input[name=priority]')
    assert [i['value'] for i in again if i.has_attr('checked')] == [''], 'Clear is checked when the priority is empty'


def test_the_stock_and_lot_sheets_have_no_rating_and_no_priority(world, client):
    w = world
    stock = sheet(client, f'/collection/item/{w.brick}?stock={w.stock_brick}&colour=4')
    assert not stock.select('fieldset.bc-rating') and not stock.select('fieldset.bc-priority')
    lot = sheet(client, f'/collection/lots/{w.bag}')
    assert not lot.select('fieldset.bc-rating') and not lot.select('fieldset.bc-priority')
