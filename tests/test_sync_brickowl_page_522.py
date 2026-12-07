"""#522 slice 4: the Brick Owl pages with several linked wishlists (frames 32, 71, 72, 73). Invented data; the fake of test_sync_brickowl_wishlists_522."""
import re

from bs4 import BeautifulSoup
import pytest

from brickwork.core import sync
from brickwork.core.sources import base
from brickwork.core.sync import NO_SET_NUMBER, OTHER_ITEM_NUMBER, SLOWED, UNANSWERED, adapters
from brickwork.web.sync_site import REFUSED_TEXTS
from tests.app4 import app4, client  # noqa: F401
from tests.sources4 import keyed, unkeyed
from tests.app4 import Coll
from tests.test_sync_brickowl_page import form_of, BASE, db_of, link_of, pair, preview_apply, soup, start, text, token  # noqa: F401
from tests.test_sync_brickowl_wishlists_522 import Two
from cryptography.fernet import Fernet
from brickwork.core.sync import run as sync_run
from brickwork.core.sync import run_job


@pytest.fixture
def remote(pair, monkeypatch):
    unkeyed(monkeypatch)
    keyed(monkeypatch, 'brickowl')
    monkeypatch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
    monkeypatch.setattr(base.time, 'sleep', lambda _: None)
    fake = Two()
    fake.minimum_spacing = 0
    monkeypatch.setattr(base, 'transport', fake)
    monkeypatch.setattr(adapters, 'transport', fake)
    with db_of(pair) as db:
        db.execute("INSERT INTO main.wishlist(id, name, sort, created_at) VALUES('xmas', 'Christmas', 5, '2026-11-01T00:00:00Z')")
        db.commit()
    return fake


def post(client, csrf, **data):
    base_data = {'csrf_token': csrf, 'owned_dir': 'both', 'wishlist_dir': 'both', 'wishlists_read': '1'}
    return client.post(BASE + '/choose', data={**base_data, **data})


def test_choose_ticks_each_brick_owl_wishlist_with_its_own_list_here(client, remote, pair):
    csrf = token(client)
    page = soup(client.get(BASE + '/choose'))
    assert [i['value'] for i in page.select('input[name=wishlist_id]')] == ['8101', '8102']
    assert [o['value'] for o in page.select('select[name="wish_list:8102"] option')] == ['default', 'xmas']
    assert post(client, csrf, start='0', wishlist_id=['8101', '8102'], **{'wish_list:8101': 'default', 'wish_list:8102': 'xmas'}).location.endswith(BASE)
    assert sync.pairs(link_of(pair)) == [dict(wish_list='default', wishlist_id='8101'), dict(wish_list='xmas', wishlist_id='8102')]
    page = soup(client.get(BASE + '/choose'))
    assert [i['value'] for i in page.select('input[name=wishlist_id][checked]')] == ['8101', '8102']
    assert page.select_one('select[name="wish_list:8102"] option[selected]')['value'] == 'xmas'
    assert '2 wishlists' in soup(client.get(BASE)).select_one('[data-rb-what]').get_text()
    post(client, csrf, start='0', wishlist_id=['8102'], **{'wish_list:8102': 'xmas'})      # unticking 8101 unlinks only that pair
    assert sync.pairs(link_of(pair)) == [dict(wish_list='xmas', wishlist_id='8102')]
    post(client, csrf, start='0')
    assert sync.pairs(link_of(pair)) == []


def test_two_lists_with_the_same_list_here_save_nothing(client, remote, pair):
    csrf = token(client)
    response = post(client, csrf, wishlist_id=['8101', '8102'], **{'wish_list:8101': 'default', 'wish_list:8102': 'default'})
    assert response.location.endswith(BASE + '/choose') and link_of(pair) == {}


def test_pick_preview_and_result_name_the_list_of_each_wish(client, remote, pair):
    remote.lots['w2'] = [['301', '1000-3', 2]]       # the same set wished in both lists
    csrf = token(client)
    response = post(client, csrf, wishlist_id=['8101', '8102'], **{'wish_list:8101': 'default', 'wish_list:8102': 'xmas'})
    run_id = re.search(r'/run/([0-9a-f]{32})/pick', response.location)[1]
    pick = soup(client.get(f'{BASE}/run/{run_id}/pick'))
    lines = [text(s) for r in pick.select('[data-sr-row]') if '1000-3' in text(r.select_one('b')) for s in r.select('.sr-pickid > span')]
    assert lines == ['Wanted (Wishlist) · 1 at Brick Owl · not here yet', 'Wanted (Christmas) · 2 at Brick Owl · not here yet']
    assert 'linked to Wishlist and Christmas here' in text(pick.select_one('[data-rb-wishlist]'))
    ids = [i['value'] for i in pick.select('input[name=item]')]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': ids})
    preview = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    names = [text(r.select_one('.sr-rowid b')) for r in preview.select('[data-sy-row]') if '1000-3' in text(r.select_one('.sr-rowid b'))]
    assert len(names) == 2 and all('Wanted' in n for n in names), names
    assert sum('· Christmas' in n for n in names) == 1 and sum('· Wishlist' in n for n in names) == 1
    keys = [i['name'] for i in preview.select('input[name^="choice:wanted:"]')]
    assert len(keys) == len(set(keys)) == 2 and all(k.endswith(('@8101', '@8102')) for k in keys)


def test_a_run_over_two_lists_adds_each_wish_to_its_own_list_and_the_result_names_it(client, remote, pair):
    remote.lots['w2'] = [['301', '1000-3', 2]]
    csrf = token(client)
    response = post(client, csrf, wishlist_id=['8101', '8102'], **{'wish_list:8101': 'default', 'wish_list:8102': 'xmas'})
    run_id = re.search(r'/run/([0-9a-f]{32})/pick', response.location)[1]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': [i['value'] for i in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('input[name=item]')]})
    preview_apply(client, remote, pair, run_id, csrf)
    with db_of(pair) as db:
        got = {r[0]: r[1] for r in db.execute("SELECT w.wishlist_id, w.quantity FROM main.wish w JOIN main.item i ON i.id=w.item_id WHERE i.born_key='1000-3' AND w.archived_at IS NULL")}
    assert got == {'default': 1, 'xmas': 2}
    words = text(soup(client.get(f'{BASE}/run/{run_id}/result')).select_one('[data-rb-here]'))
    assert 'added to Wanted (Christmas)' in words and 'added to Wanted (Wishlist)' in words, words


# --- the review of slice 4, and the frame's wishlist names, lot counts and per-run wishlist pick -------------------------------

def both(client, csrf):
    response = post(client, csrf, wishlist_id=['8101', '8102'], **{'wish_list:8101': 'default', 'wish_list:8102': 'xmas'},
                    **{'wishlist_name:8101': 'Winter shelf', 'wishlist_name:8102': 'Christmas'})
    return re.search(r'/run/([0-9a-f]{32})/pick', response.location)[1]


def test_the_pick_card_names_each_wishlist_with_its_lots_and_the_run_can_leave_one_out(client, remote, pair):
    remote.lots['w2'] = [['301', '1000-4', 2], ['302', '1000-3', 1]]
    csrf = token(client)
    run_id = both(client, csrf)
    assert link_of(pair)['wishlist_names'] == {'8101': 'Winter shelf', '8102': 'Christmas'}
    pick = soup(client.get(f'{BASE}/run/{run_id}/pick'))
    cards = [text(c) for c in pick.select('[data-rb-linked]')]
    assert cards == ['Winter shelf 1 lot · linked to Wishlist here', 'Christmas 2 lots · linked to Christmas here']
    assert text(pick.select_one('.sr-foot [data-sr-count]')) == '3 lots and 2 wishlists picked'
    ids = [i['value'] for i in pick.select('input[name=item]')]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': ids, 'wishlists_present': '1', 'wishlist': ['8101']})
    again = soup(client.get(f'{BASE}/run/{run_id}/pick'))
    assert [c.has_attr('checked') for c in again.select('input[name=wishlist]')] == [True, False]
    assert text(again.select_one('.sr-foot [data-sr-count]')).endswith('and 1 wishlist picked')
    preview = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    keys = [i['name'] for i in preview.select('input[name^="choice:wanted:"]')]
    assert keys and all(k.endswith('@8101') for k in keys)
    before = client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': ids, 'wishlists_present': '1', 'wishlist': ['9999']}, follow_redirects=True)
    assert 'Pick wishlists from the list' in text(soup(before))      # an unknown wishlist is refused before anything runs
    assert [c.has_attr('checked') for c in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('input[name=wishlist]')] == [True, False]      # and the saved choice stands
    preview_apply(client, remote, pair, run_id, csrf)
    with db_of(pair) as db:
        got = {r[0] for r in db.execute("SELECT w.wishlist_id FROM main.wish w JOIN main.item i ON i.id=w.item_id WHERE i.born_key IN ('1000-3','1000-4') AND w.archived_at IS NULL")}
    assert got == {'default'}       # the wishlist left out added nothing


def test_a_wishlist_left_out_keeps_its_kept_conflicts(client, remote, pair):
    csrf = token(client)
    run_id = both(client, csrf)
    with db_of(pair) as db:
        item = str(Coll(db).item('sets', '1000-3'))
        base = sync._setting(db, 'brickowl', 'baseline') or dict(remote=dict(owned={}, wanted={}), here=dict(owned={}, wanted={}))
        base['kept'] = {'wanted@8102': {item: [2, 3]}}
        sync._put(db, 'brickowl', 'baseline', base)
        db.commit()
    ids = [i['value'] for i in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('input[name=item]')]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': ids, 'wishlists_present': '1', 'wishlist': ['8101']})
    preview_apply(client, remote, pair, run_id, csrf)
    with db_of(pair) as db:
        assert (sync._setting(db, 'brickowl', 'baseline').get('kept') or {}).get('wanted@8102') == {item: [2, 3]}


def test_the_conflict_card_names_its_wishlist(client, remote, pair):
    csrf = token(client)
    with db_of(pair) as db:
        item = Coll(db).item('sets', '1000-3')
        Coll(db).add_wish(item, quantity=3, wishlist='xmas')
        sync.link(db, 'brickowl', dict(wishlists=[dict(wish_list='xmas', wishlist_id='8101')]))
        sync._put(db, 'brickowl', 'baseline', dict(at='2026-11-01T00:00:00', remote={'owned': {}, 'wanted@8101': {str(item): 2}}, here={'owned': {}, 'wanted@8101': {str(item): 2}}))
        db.commit()
    run_id = re.search(r'/run/([0-9a-f]{32})/pick', post(client, csrf, wishlist_id=['8101'], **{'wish_list:8101': 'xmas'}).location)[1]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': [i['value'] for i in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('input[name=item]')]})
    card = text(soup(client.get(f'{BASE}/run/{run_id}/preview')).select_one('[data-rb-conflicts]'))
    assert 'Wishlist Christmas: here 3 · Brick Owl 1' in card, card


def test_an_archived_list_shows_a_list_archived_state_on_the_preview_and_the_result(client, remote, pair):
    remote.lots['w2'] = [['301', '1000-4', 2]]
    csrf = token(client)
    post(client, csrf, start='0', wishlist_id=['8101', '8102'], **{'wish_list:8101': 'default', 'wish_list:8102': 'xmas'})
    with db_of(pair) as db:
        db.execute("UPDATE main.wishlist SET archived_at='2026-11-02T00:00:00Z' WHERE id='xmas'")
        db.commit()
    run_id = re.search(r'/run/([0-9a-f]{32})/pick', client.post(f'{BASE}/start', data={'csrf_token': csrf}).location)[1]
    ids = [i['value'] for i in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('input[name=item]')]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': ids})
    words = text(soup(client.get(f'{BASE}/run/{run_id}/preview')).select_one('.sr-preview'))
    assert 'cannot place: None' not in words and 'The Brick Work wishlist Christmas is archived' in words and 'List archived' in words
    assert 'Brick Owl has a lot Brick Work cannot place' not in words
    preview_apply(client, remote, pair, run_id, csrf)
    done = text(soup(client.get(f'{BASE}/run/{run_id}/result')).select_one('[data-rb-skipped]'))
    assert 'archived Brick Work wishlist' in done and 'lots Brick Work cannot place' not in done


def test_a_start_that_runs_out_of_budget_looking_up_ids_shows_a_notice_not_an_error(client, remote, pair):
    remote.lots = {'owned': [], 'wanted': [], 'w2': []}
    with db_of(pair) as db:
        for number in ('1000-2', '1000-4'):
            Coll(db).add_copy(number)
    csrf = token(client)
    post(client, csrf, start='0', owned_dir='to', wishlist_dir='off', wishlist_id=['8101'], **{'wish_list:8101': 'default'})
    remote.fail['bulk/batch'] = [{'error': {'status': 'Rate limit exceeded'}}]      # both numbers go in one batch
    reply = client.post(f'{BASE}/start', data={'csrf_token': csrf})
    assert reply.status_code == 302 and reply.location.endswith(BASE)
    page = soup(client.get(BASE))
    notice = page.select_one('[role=status]')
    assert 'Looked up 0 of 2 sets; the budget resets tomorrow, then Run continues.' in text(page)
    assert notice is not None and not page.select('[role=alert]')


def test_the_legacy_link_route_with_a_lone_list_here_and_several_pairs_flashes_the_reason(client, remote, pair):
    csrf = token(client)
    both(client, csrf)
    response = client.post('/manage/sync/brickowl/link', data={'csrf_token': csrf, 'wish_list': 'xmas'}, follow_redirects=True)
    assert 'Send wishlists to change' in text(soup(response))
    assert len(sync.pairs(link_of(pair))) == 2


def test_a_set_only_in_a_wishlist_left_out_is_not_picked_or_counted(client, remote, pair):
    remote.lots['w2'] = [['301', '1000-4', 2]]
    csrf = token(client)
    run_id = both(client, csrf)
    pick = soup(client.get(f'{BASE}/run/{run_id}/pick'))
    rows = {text(r.select_one('b')).split(' ')[0]: r for r in pick.select('[data-sr-row]')}
    assert rows['1000-4']['data-sr-lists'] == '8102' and rows['1000-3']['data-sr-lists'] == '8101'
    assert 'data-sr-lists' not in rows['1000-1'].attrs      # a set with a plain row counts whatever the wishlists
    ids = [i['value'] for i in pick.select('input[name=item]')]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': ids, 'wishlists_present': '1', 'wishlist': ['8101']})
    after = soup(client.get(f'{BASE}/run/{run_id}/pick'))
    checked = {text(r.select_one('b')).split(' ')[0] for r in after.select('[data-sr-row]') if r.select_one('input[name=item][checked]')}
    assert checked == {'1000-1', '1000-3'}
    assert text(after.select_one('.sr-foot [data-sr-count]')) == '2 lots and 1 wishlist picked'


def test_an_archived_wish_list_since_the_plan_is_not_sent(client, remote, pair):
    remote.lots['w2'] = []
    csrf = token(client)
    with db_of(pair) as db:
        Coll(db).add_wish(Coll(db).item('sets', '1000-4'), quantity=2, wishlist='xmas')
    run_id = both(client, csrf)
    ids = [i['value'] for i in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('input[name=item]')]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': ids})
    page = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    assert any(i['name'].endswith('@8102') for i in page.select('input[name^="choice:wanted:"]'))
    with db_of(pair) as db:
        db.execute("UPDATE main.wishlist SET archived_at='2026-11-02T00:00:00Z' WHERE id='xmas'")
        db.commit()
    data = form_of(page, '/run')
    data['csrf_token'] = csrf
    client.post(f'{BASE}/run/{run_id}/run', data=data)
    with db_of(pair) as db:
        run_job.drain(db)
    assert not [p for p, f in remote.calls if p == 'wishlist/create_lot' and f.get('wishlist_id') == '8102']


# --- slice 5 review: the currency on the link, its preview note and the currency select ------------------------------------

def test_choose_keeps_the_posted_currency_on_the_link_with_no_wishlist_field(client, remote, pair):
    with db_of(pair) as db:      # USD is known here the way the terms tests make it known
        db.execute("INSERT OR REPLACE INTO main.setting(key, value) VALUES('bricklink_currency', 'USD')")
        db.commit()
    csrf = token(client)
    response = client.post(BASE + '/choose', data={'csrf_token': csrf, 'owned_dir': 'both', 'wishlist_dir': 'both', 'currency': 'USD', 'start': '0'})
    assert response.location.endswith(BASE)
    assert link_of(pair)['currency'] == 'USD'


def test_the_preview_shows_a_wish_terms_note(client, remote, pair):
    remote.lots = {'owned': [], 'wanted': [], 'w2': []}
    with db_of(pair) as db:
        item = Coll(db).item('sets', '1000-3')
        Coll(db).add_wish(item)
        db.execute("UPDATE main.wish SET max_price='12.50', max_price_currency='GBP' WHERE item_id=? AND archived_at IS NULL", (item,))
        db.commit()
    csrf = token(client)
    run_id = re.search(r'/run/([0-9a-f]{32})/pick', post(client, csrf, currency='EUR', wishlist_id=['8101'], **{'wish_list:8101': 'default'}).location)[1]
    ids = [i['value'] for i in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('input[name=item]')]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': ids})
    page = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    notes = [text(s) for s in page.select('.sr-rowdo .sr-reason')]
    assert 'Price in GBP, the link uses EUR: not sent' in notes, notes


def test_a_stored_currency_with_no_rate_stays_selected_in_the_choose_select(client, remote, pair):
    with db_of(pair) as db:
        link = sync._setting(db, 'brickowl', 'link', {})
        sync._put(db, 'brickowl', 'link', dict(link, currency='ZZZ'))      # no rate row for ZZZ
        db.commit()
    page = soup(client.get(BASE + '/choose'))
    select = page.select_one('select[name=currency]')
    assert select is not None and 'ZZZ' in [o['value'] for o in select.select('option')]
    assert select.select_one('option[selected]')['value'] == 'ZZZ'


def test_pull_row_with_two_lots_of_one_set_shows_the_several_lots_note_in_the_preview(client, remote, pair):
    remote.lots['wanted'] = [['301', '1000-3', 1], ['302', '1000-3', 2]]    # two lots of one set in the linked wishlist
    csrf = token(client)
    run_id = re.search(r'/run/([0-9a-f]{32})/pick', post(client, csrf, currency='EUR', wishlist_id=['8101'], **{'wish_list:8101': 'default'}).location)[1]
    ids = [i['value'] for i in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('input[name=item]')]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': ids})
    page = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    notes = [text(s) for s in page.select('.sr-rowdo .sr-reason')]
    assert 'Several lots of this set in this wishlist: price and condition are not compared' in notes, notes


# --- slice 5: a wish's maximum price in the preview's meta line and in the result's lede --------------------------------------

def _only_here_wish(client, remote, pair, number='1000-3', price=None):
    """A wished set only here, with its own maximum price in the link's currency (or no price at all)."""
    remote.lots = {'owned': [], 'wanted': [], 'w2': []}
    with db_of(pair) as db:
        item = Coll(db).item('sets', number)
        db.execute("UPDATE main.wish SET archived_at='2026-11-30T00:00:00Z' WHERE item_id=? AND archived_at IS NULL", (item,))
        Coll(db).add_wish(item)
        if price is not None:
            db.execute("UPDATE main.wish SET max_price=?, max_price_currency='EUR' WHERE item_id=? AND archived_at IS NULL", (price, item,))
        db.commit()
    csrf = token(client)
    run_id = re.search(r'/run/([0-9a-f]{32})/pick', post(client, csrf, currency='EUR', wishlist_id=['8101'], **{'wish_list:8101': 'default'}).location)[1]
    ids = [i['value'] for i in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('input[name=item]')]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': ids})
    return run_id, csrf


def _two_only_here_wishes(client, remote, pair):
    """Two wished sets only here, the first with a maximum price, for a result with both an unchanged and a sent row."""
    remote.lots = {'owned': [], 'wanted': [], 'w2': []}
    with db_of(pair) as db:
        first, second = Coll(db).item('sets', '1000-3'), Coll(db).item('sets', '1000-4')
        for item in (first, second):
            db.execute("UPDATE main.wish SET archived_at='2026-11-30T00:00:00Z' WHERE item_id=? AND archived_at IS NULL", (item,))
            Coll(db).add_wish(item)
        db.execute("UPDATE main.wish SET max_price='40', max_price_currency='EUR' WHERE item_id=? AND archived_at IS NULL", (first,))
        db.commit()
    csrf = token(client)
    run_id = re.search(r'/run/([0-9a-f]{32})/pick', post(client, csrf, currency='EUR', wishlist_id=['8101'], **{'wish_list:8101': 'default'}).location)[1]
    ids = [i['value'] for i in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('input[name=item]')]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': ids})
    return run_id, csrf


def test_only_here_priced_wish_shows_the_maximum_price_line_in_the_preview(client, remote, pair):
    run_id, _ = _only_here_wish(client, remote, pair, price='40')
    page = text(soup(client.get(f'{BASE}/run/{run_id}/preview')))
    assert 'Maximum price: here €40 · Brick Owl none' in page, page


def test_no_price_no_maximum_price_line_in_the_preview(client, remote, pair):
    run_id, _ = _only_here_wish(client, remote, pair)
    page = text(soup(client.get(f'{BASE}/run/{run_id}/preview')))
    assert 'Maximum price: here' not in page, page


def test_result_shows_the_maximum_price_clause_for_a_priced_wish(client, remote, pair):
    run_id, csrf = _only_here_wish(client, remote, pair, price='40')
    preview_apply(client, remote, pair, run_id, csrf)
    lede = text(soup(client.get(f'{BASE}/run/{run_id}/result')).select_one('[data-rb-there]'))
    assert 'Added 1000-3 ' in lede and 'to Brick Owl, maximum price €40.' in lede, lede
    plain_id, plain_csrf = _only_here_wish(client, remote, pair)
    preview_apply(client, remote, pair, plain_id, plain_csrf)
    plain = text(soup(client.get(f'{BASE}/run/{plain_id}/result')).select_one('[data-rb-there]'))
    assert 'maximum price' not in plain, plain


def test_result_hides_the_maximum_price_when_the_terms_did_not_go_out(client, remote, pair):
    run_id, csrf = _only_here_wish(client, remote, pair, price='40')
    preview_apply(client, remote, pair, run_id, csrf)
    good = text(soup(client.get(f'{BASE}/run/{run_id}/result')).select_one('[data-rb-there]'))
    assert 'Added 1000-3 ' in good and 'to Brick Owl, maximum price €40.' in good, good
    with db_of(pair) as db:      # the wish went out, but no create follow-up or retry ever carried its price or condition
        plan = sync.load_plan(db, sync._setting(db, 'brickowl', 'last_send')['plan'], 'send')
        plan['state'].pop('terms_sent', None)
        sync._store_plan(db, plan)
    lede = text(soup(client.get(f'{BASE}/run/{run_id}/result')).select_one('[data-rb-there]'))
    assert 'maximum price' not in lede, lede


# --- issue #883: the wording of the Brick Owl choose, pick, preview and result pages -----------------------------------------

RETRY_DETAIL = 'Price and condition not sent: the retry found no single lot to send them to.'
SENT_DETAIL = 'Maximum price and condition sent with the lot.'


def _unanswered_wish_run(client, remote, pair):
    """A wished 1000-3 whose id lookup gets a 503: its send row is left unasked and says why."""
    remote.batch_entries['1000-3'] = dict(code=503, body={'error': 'Temporary failure'})
    return _only_here_wish(client, remote, pair)


def test_883_item1_did_not_answer_reason_is_a_plain_reason_on_the_preview(client, remote, pair):
    run_id, _ = _unanswered_wish_run(client, remote, pair)
    page = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    row = next(r for r in page.select('[data-sy-row]') if '1000-3' in text(r))
    reasons = [text(s) for s in row.select('.sr-reason')]
    assert UNANSWERED in reasons, reasons
    assert 'Not sent: ' + UNANSWERED not in text(page), text(page)


def test_883_item2_priced_wish_result_line_replaces_the_old_clause(client, remote, pair):
    run_id, csrf = _only_here_wish(client, remote, pair, price='40')
    preview_apply(client, remote, pair, run_id, csrf)
    lede = text(soup(client.get(f'{BASE}/run/{run_id}/result')).select_one('[data-rb-there]'))
    assert 'Added 1000-3 ' in lede and 'to Brick Owl, maximum price €40.' in lede, lede
    assert 'maximum price €40 on' not in lede, lede


def test_883_item7_priced_wish_in_the_middle_ends_its_clause_with_a_separator(client, remote, pair):
    run_id, csrf = _two_only_here_wishes(client, remote, pair)
    preview_apply(client, remote, pair, run_id, csrf)
    lede = text(soup(client.get(f'{BASE}/run/{run_id}/result')).select_one('[data-rb-there] .sr-lede'))
    assert 'maximum price €40 · ' in lede, lede
    assert lede.endswith('.') and '€40. ·' not in lede and '.  ·' not in lede, lede


def test_883_item3_did_not_answer_reason_is_on_the_pick_row(client, remote, pair):
    run_id, _ = _unanswered_wish_run(client, remote, pair)
    row = next(r for r in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('[data-sr-row]')
               if '1000-3' in (r.get('data-name') or ''))
    assert [text(s) for s in row.select('.sr-reason')] == [UNANSWERED], text(row)


def test_883_item4_retry_details_name_their_sets(client, remote, pair):
    run_id, _ = _two_only_here_wishes(client, remote, pair)
    with db_of(pair) as db:      # the priced follow-up was lost; one row stays unchanged and the other goes out
        _run, plans = sync_run.load(db, run_id)
        send = plans['send']
        keys = {r['number']: r['key'] for r in send['rows'] if r['kind'] == 'wanted'}
        unchanged_key, sent_key = keys['1000-3'], keys['1000-4']
        send['state']['terms_pending'] = {unchanged_key: 'retry'}
        send['state']['terms_created'] = {unchanged_key: True}
        send['state']['terms_note'] = {unchanged_key: RETRY_DETAIL, sent_key: SENT_DETAIL}
        send['state']['lots'] = dict(owned={}, wanted={}, lists={'8101': {}})
        for row in send['rows']:
            if row['key'] == unchanged_key:
                row['send'] = 0
        sync._store_plan(db, send)
        result = sync.apply_send(db, send['id'], [unchanged_key, sent_key])
        got = {r['key']: r for r in result['rows']}
        assert (got[unchanged_key]['result'], got[sent_key]['result']) == ('unchanged', 'sent')
        assert (got[unchanged_key]['detail'], got[sent_key]['detail']) == (RETRY_DETAIL, SENT_DETAIL)
        results = [got[unchanged_key], got[sent_key]]
        run, _plans = sync_run.load(db, run_id)
        run['applied'] = dict(at='2026-12-01T00:00:00+00:00', events=[])
        run['stages'] = dict(send=dict(status='done', counts=dict(sent=1, unchanged=1), results=results))
        sync._store_plan(db, run)
    there = text(soup(client.get(f'{BASE}/run/{run_id}/result')).select_one('[data-rb-there]'))
    assert f'1000-3: {RETRY_DETAIL}' in there, there
    assert f'1000-4: {SENT_DETAIL}' in there, there


def test_883_item5_choose_what_says_reads_share_one_budget(client, remote, pair):
    words = text(soup(client.get(BASE + '/choose')).select_one('[data-rb-owned]'))
    assert 'Reads count against one daily budget of' in words and 'calls; sends do not.' in words, words
    assert 'Reads and sends count' not in words


def test_883_item7_nothing_was_skipped_with_loose_lots_and_no_skips(client, remote, pair):
    run_id, csrf = _only_here_wish(client, remote, pair, price='40')
    preview_apply(client, remote, pair, run_id, csrf)
    skipped = text(soup(client.get(f'{BASE}/run/{run_id}/result')).select_one('[data-rb-skipped]'))
    assert 'Nothing was skipped.' in skipped, skipped
    with db_of(pair) as db:      # the parts stage's counts with loose lots placed and nothing held back
        run, _plans = sync_run.load(db, run_id)
        stages = dict(run.get('stages') or {})
        stages['parts'] = dict(status='done', counts=dict(rows=1, pieces=2, lots=1, placed=1, late=[], lots_made=1))
        run['stages'] = stages
        sync._store_plan(db, run)
    skipped = text(soup(client.get(f'{BASE}/run/{run_id}/result')).select_one('[data-rb-skipped]'))
    assert 'Nothing was skipped.' in skipped, skipped
    with db_of(pair) as db:      # a lot that arrived late is still a reason not to say nothing was skipped
        run, _plans = sync_run.load(db, run_id)
        stages = dict(run.get('stages') or {})
        stages['parts'] = dict(status='done', counts=dict(rows=1, pieces=2, lots=1, placed=1, late=[dict(reason='A late Brick Owl lot')], lots_made=1))
        run['stages'] = stages
        sync._store_plan(db, run)
    page = soup(client.get(f'{BASE}/run/{run_id}/result'))
    here = text(page.select_one('[data-rb-here]'))
    skipped = text(page.select_one('[data-rb-skipped]'))
    assert 'A late Brick Owl lot.' in here, here
    assert 'Nothing was skipped.' not in skipped, skipped


def test_883_item4_unanswered_row_is_named_on_the_result(client, remote, pair):
    run_id, _ = _unanswered_wish_run(client, remote, pair)
    with db_of(pair) as db:      # the plan's unanswered row goes to the result without anything being sent
        run, _plans = sync_run.load(db, run_id)
        run['applied'] = dict(at='2026-12-01T00:00:00+00:00', events=[])
        run['stages'] = {}
        sync._store_plan(db, run)
    page = soup(client.get(f'{BASE}/run/{run_id}/result'))
    lines = [text(p) for p in page.select('[data-rb-skipped] p.sr-lede') if UNANSWERED in text(p)]
    assert len(lines) == 1 and lines[0].startswith('1000-3 · ') and lines[0].endswith(': ' + UNANSWERED), lines
    assert 'Nothing was skipped.' not in text(page.select_one('[data-rb-skipped]'))


def _slowed_wish_run(client, remote, pair):
    """A wished 1000-3 whose id lookup gets a 429: Brick Owl asked to slow down, so its send row waits for the next run."""
    remote.batch_entries['1000-3'] = dict(code=429, body={'error': 'Too many requests'})
    return _only_here_wish(client, remote, pair)


def test_883_r2_slowed_row_is_named_on_the_pick_row_and_the_result(client, remote, pair):
    run_id, _ = _slowed_wish_run(client, remote, pair)
    row = next(r for r in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('[data-sr-row]')
               if '1000-3' in (r.get('data-name') or ''))
    assert [text(s) for s in row.select('.sr-reason')] == [SLOWED], text(row)
    with db_of(pair) as db:      # the held-back row goes to the result without anything being sent
        run, _plans = sync_run.load(db, run_id)
        run['applied'] = dict(at='2026-12-01T00:00:00+00:00', events=[])
        run['stages'] = {}
        sync._store_plan(db, run)
    skipped = soup(client.get(f'{BASE}/run/{run_id}/result')).select_one('[data-rb-skipped]')
    lines = [text(p) for p in skipped.select('p.sr-lede') if SLOWED in text(p)]
    assert len(lines) == 1 and lines[0].startswith('1000-3 · ') and lines[0].endswith(': ' + SLOWED), lines
    assert 'Nothing was skipped.' not in text(skipped)


def test_883_r3_slowed_reason_is_plain_on_the_preview(client, remote, pair):
    run_id, _ = _slowed_wish_run(client, remote, pair)
    row = next(r for r in soup(client.get(f'{BASE}/run/{run_id}/preview')).select('[data-sy-row]') if '1000-3' in text(r))
    assert SLOWED in [text(s) for s in row.select('.sr-reason')], text(row)
    assert 'Not sent: ' + SLOWED not in text(row), text(row)



@pytest.mark.parametrize('pull_status, listed', [('failed', True), ('done', False)])
def test_883_r4_held_back_row_ticked_for_a_pull_is_named_unless_the_pull_finished(client, remote, pair, pull_status, listed):
    run_id, _ = _slowed_wish_run(client, remote, pair)
    with db_of(pair) as db:      # the row was ticked for the pull; whether it counts as pulled depends on the pull stage
        run, plans = sync_run.load(db, run_id)
        key = next(r['key'] for r in plans['send']['rows'] if r['number'] == '1000-3')
        run['job_form'] = dict(chosen={key: 'pull'})
        run['applied'] = dict(at='2026-12-01T00:00:00+00:00', events=[])
        run['stages'] = dict(pull=dict(status=pull_status))
        sync._store_plan(db, run)
    skipped = text(soup(client.get(f'{BASE}/run/{run_id}/result')).select_one('[data-rb-skipped]'))
    assert (SLOWED in skipped) is listed, skipped


@pytest.mark.parametrize('reason, page_text', list(REFUSED_TEXTS.items()))
def test_914_refused_row_shows_its_page_text_under_not_changed(client, remote, pair, reason, page_text):
    run_id, _ = _unanswered_wish_run(client, remote, pair)
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        target = next(r for r in plans['send']['rows'] if r.get('number') == '1000-3')
        target['reason'] = reason
        sync._store_plan(db, plans['send'])
        run['applied'] = dict(at='2026-12-01T00:00:00+00:00', events=[])
        run['stages'] = {}
        sync._store_plan(db, run)
    skipped = soup(client.get(f'{BASE}/run/{run_id}/result')).select_one('[data-rb-skipped]')
    lines = [text(p) for p in skipped.select('p.sr-lede') if page_text in text(p)]
    expected_name = target.get('name') or 'Name not recorded'
    assert lines == [f'1000-3 · {expected_name} {page_text}'], lines
    assert 'Nothing was skipped.' not in text(skipped)


def test_914_refused_row_without_a_number_starts_with_its_name(client, remote, pair, monkeypatch):
    run_id, _ = _unanswered_wish_run(client, remote, pair)
    with db_of(pair) as db:
        run, _plans = sync_run.load(db, run_id)
        run['applied'] = dict(at='2026-12-01T00:00:00+00:00', events=[])
        run['stages'] = {}
        sync._store_plan(db, run)
    row = dict(key='owned:999', kind='owned', state='not_sent', number='Syn unnumbered gear', name='Syn unnumbered gear', reason=NO_SET_NUMBER)
    monkeypatch.setattr(sync_run, 'rows', lambda db, run, plans: [row])
    skipped = soup(client.get(f'{BASE}/run/{run_id}/result')).select_one('[data-rb-skipped]')
    lines = [text(p) for p in skipped.select('p.sr-lede')]
    assert lines == [f'Syn unnumbered gear {REFUSED_TEXTS[NO_SET_NUMBER]}'], lines
    assert not lines[0].startswith('None') and ' · ' not in lines[0]


@pytest.mark.parametrize('pull_status, listed', [('failed', True), ('done', False)])
def test_914_refused_row_pulled_into_brick_work_is_not_under_not_changed(client, remote, pair, pull_status, listed):
    run_id, _ = _unanswered_wish_run(client, remote, pair)
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        target = next(r for r in plans['send']['rows'] if r.get('number') == '1000-3')
        target['reason'] = OTHER_ITEM_NUMBER
        sync._store_plan(db, plans['send'])
        run['job_form'] = dict(chosen={target['key']: 'pull'})
        run['applied'] = dict(at='2026-12-01T00:00:00+00:00', events=[])
        run['stages'] = dict(pull=dict(status=pull_status))
        sync._store_plan(db, run)
    skipped = text(soup(client.get(f'{BASE}/run/{run_id}/result')).select_one('[data-rb-skipped]'))
    assert (REFUSED_TEXTS[OTHER_ITEM_NUMBER] in skipped) is listed, skipped


def test_914_conflict_with_refused_reason_shows_page_text_once_in_preview(client, remote, pair):
    remote.lots = {'owned': [], 'wanted': [], 'w2': []}
    with db_of(pair) as db:
        coll = Coll(db)
        first = coll.local('gear', 'Syn first', born_key='5555-1')
        coll.add_stock('gear', first)
        db.commit()
        remote.boids['5555-1'] = '955551'
        sync.apply_send(db, sync.plan_send(db, 'brickowl')['id'])
        coll.sql('UPDATE main.stock SET quantity=2 WHERE item_id=?', (first,))
        coll.local('book', 'Syn second', born_key='5555-1')
        db.commit()
        remote.lots['owned'] = []
    csrf = token(client)
    run_id = start(client, csrf, owned_dir='both', wishlist_dir='off')
    ids = [i['value'] for i in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('input[name=item]')]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': ids})
    preview = soup(client.get(f'{BASE}/run/{run_id}/preview'))
    conflicts = preview.select_one('[data-rb-conflicts]')
    assert conflicts is not None
    row = next(r for r in conflicts.select('[data-sy-row]') if '5555-1' in text(r))
    note = text(row.select_one('p.sr-note'))
    assert note in REFUSED_TEXTS.values(), note
    assert text(row).count(note) == 1 and 'cannot place' not in text(row), text(row)


def test_the_calls_of_a_run_stay_the_same_after_a_later_run(client, remote, pair):
    """#892 R4-5."""
    run_id, csrf = _only_here_wish(client, remote, pair)
    preview_apply(client, remote, pair, run_id, csrf)

    def calls():
        words = soup(client.get(f'{BASE}/run/{run_id}/result')).get_text(' ', strip=True)
        return words[words.index('Calls this run'):words.index('Collection reads today')]

    first = calls()
    later, csrf = _only_here_wish(client, remote, pair)
    preview_apply(client, remote, pair, later, csrf)
    assert calls() == first
