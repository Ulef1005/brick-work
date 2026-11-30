"""#522 slice 4: the Brick Owl pages with several linked wishlists (frames 32, 71, 72, 73). Invented data; the fake of test_sync_brickowl_wishlists_522."""
import re

from bs4 import BeautifulSoup
import pytest

from brickwork.core import sync
from brickwork.core.sources import base
from brickwork.core.sync import adapters
from tests.app4 import app4, client  # noqa: F401
from tests.sources4 import keyed, unkeyed
from tests.test_sync_brickowl_page import BASE, db_of, link_of, pair, preview_apply, soup, text, token  # noqa: F401
from tests.test_sync_brickowl_wishlists_522 import Two
from cryptography.fernet import Fernet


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
