"""Opening sets from Add search and keeping the way back to Add (#1586 slice 3, #1981). Invented data only, no network."""
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

from brickwork.core import build_scout, wishlists
from tests.app4 import STAMP, app4, client, coll, csrf, pair  # noqa: F401 (fixtures)
from tests.test_model_on_tap_1586 import _clean, _count, keep, source, workers  # noqa: F401 (fixtures)
from tests.test_model_state import ties_env  # noqa: F401 (fixture)


def _get(client, address):
    answer = client.get(address)
    assert answer.status_code == 200
    return BeautifulSoup(answer.data, 'html.parser'), answer.text


def _search(client, kind, query):
    answer = client.get('/manage/add/search', query_string={'type': kind, 'q': query})
    assert answer.status_code == 200
    return answer.get_json()


# --- 1. first_wishes -------------------------------------------------------------------------------

def test_first_wishes_orders_skips_archived_and_skips_empty_query(coll, keep):
    class NoQuery:
        def execute(self, *args, **kwargs):
            raise AssertionError('no query expected for empty input')

    assert wishlists.first_wishes(NoQuery(), []) == {}
    assert wishlists.first_wishes(NoQuery(), ()) == {}
    assert wishlists.first_wishes(NoQuery(), set()) == {}

    other = coll.local('set', 'Second invented set')
    list_late, _ = wishlists.save(coll.db, data={'name': 'Late', 'sort': 10})
    list_early, _ = wishlists.save(coll.db, data={'name': 'Early', 'sort': -5})
    w_default = coll.add_wish(keep)
    wishlists.transfer(coll.db, [w_default], list_late, copy=True)
    wishlists.transfer(coll.db, [w_default], list_early, copy=True)
    w_late = coll.db.execute('SELECT id FROM wish WHERE item_id=? AND wishlist_id=?', (keep, list_late)).fetchone()['id']
    w_early = coll.db.execute('SELECT id FROM wish WHERE item_id=? AND wishlist_id=?', (keep, list_early)).fetchone()['id']
    w_other = coll.add_wish(other)

    class CountingDb:
        def __init__(self, real):
            self.real = real
            self.queries = 0

        def execute(self, *args, **kwargs):
            self.queries += 1
            return self.real.execute(*args, **kwargs)

    spy = CountingDb(coll.db)
    assert wishlists.first_wishes(spy, [keep, other, keep]) == {keep: w_early, other: w_other}
    assert spy.queries == 1

    # An archived wish does not count.
    coll.sql('UPDATE wish SET archived_at=? WHERE id=?', (STAMP, w_early))
    assert wishlists.first_wishes(coll.db, [keep]) == {keep: w_default}

    # A wish on an archived list does not count.
    wishlists.save(coll.db, wishlists.DEFAULT, action='archive')
    assert wishlists.first_wishes(coll.db, [keep]) == {keep: w_late}
    assert other not in wishlists.first_wishes(coll.db, [other])

    # Equal sort values break ties by list id.
    tie_a, _ = wishlists.save(coll.db, data={'name': 'Tie A', 'sort': -10})
    tie_b, _ = wishlists.save(coll.db, data={'name': 'Tie B', 'sort': -10})
    wishlists.transfer(coll.db, [w_late], tie_a, copy=True)
    wishlists.transfer(coll.db, [w_late], tie_b, copy=True)
    wa = coll.db.execute('SELECT id FROM wish WHERE item_id=? AND wishlist_id=?', (keep, tie_a)).fetchone()['id']
    wb = coll.db.execute('SELECT id FROM wish WHERE item_id=? AND wishlist_id=?', (keep, tie_b)).fetchone()['id']
    expected = wa if tie_a < tie_b else wb
    assert wishlists.first_wishes(coll.db, [keep]) == {keep: expected}


# --- 2. search JSON urls ---------------------------------------------------------------------------

def test_search_sets_have_urls_and_other_kinds_do_not(client, coll, keep):
    part = coll.item('parts', '3001')
    figure = coll.item('minifigs', 'fig-000004')

    # Unowned, unwished set -> set page with from=add.
    data = _search(client, 'set', '1000-1')
    row = next(r for r in data['items'] if r.get('item_id') == keep)
    assert row['url'] == f'/collection/item/{keep}?from=add'

    # Wished, unowned set -> first wish page with from=add.
    list_late, _ = wishlists.save(coll.db, data={'name': 'Later', 'sort': 20})
    list_early, _ = wishlists.save(coll.db, data={'name': 'Sooner', 'sort': -5})
    w_default = coll.add_wish(keep)
    wishlists.transfer(coll.db, [w_default], list_late, copy=True)
    wishlists.transfer(coll.db, [w_default], list_early, copy=True)
    w_early = coll.db.execute('SELECT id FROM wish WHERE item_id=? AND wishlist_id=?', (keep, list_early)).fetchone()['id']
    data = _search(client, 'set', '1000-1')
    row = next(r for r in data['items'] if r.get('item_id') == keep)
    assert row['url'] == f'/collection/wishes/{w_early}?from=add'

    # Owned and wished set -> set page with from=add.
    coll.add_copy('1000-1')
    data = _search(client, 'set', '1000-1')
    row = next(r for r in data['items'] if r.get('item_id') == keep)
    assert row['url'] == f'/collection/item/{keep}?from=add'

    # Parts and minifigures get no url.
    part_data = _search(client, 'part', '3001')
    assert any(r.get('item_id') == part for r in part_data['items'])
    assert all('url' not in r for r in part_data['items'])

    fig_data = _search(client, 'minifigure', 'fig-000004')
    assert any(r.get('item_id') == figure for r in fig_data['items'])
    assert all('url' not in r for r in fig_data['items'])


# --- 3. search writes nothing ----------------------------------------------------------------------

def test_search_writes_nothing(client, coll, keep):
    coll.add_wish(keep)
    changes_before = coll.db.total_changes
    counts_before = (_count(coll, 'event'), _count(coll, 'job'))
    _search(client, 'set', '1000-1')
    assert coll.db.total_changes == changes_before
    assert (_count(coll, 'event'), _count(coll, 'job')) == counts_before


# --- 4. back link on set and wish pages ------------------------------------------------------------

def test_set_and_wish_back_link_for_from_add_and_other_values(source, client, coll, keep):
    set_soup, _ = _get(client, f'/collection/item/{keep}?from=add')
    back = set_soup.select_one('a.bc-detail-back')
    assert back.get_text(strip=True) == 'Add'
    assert back['href'] == '/manage/add?back=search'
    assert set_soup.select_one('#bw-collection')['data-back-url'] == '/manage/add?back=search'
    add_links = [(a.get_text(strip=True), a['href']) for a in set_soup.select('a.bc-add-link')]
    assert add_links == [
        ('Add to wishlist', f'/manage/add?item={keep}&where=wishlist'),
        ('Add to collection', f'/manage/add?item={keep}&where=owned'),
    ]

    plain_set_soup, plain_set_html = _get(client, f'/collection/item/{keep}')
    plain_set_clean = _clean(client, plain_set_html)
    plain_set_back = plain_set_soup.select_one('a.bc-detail-back')
    for value in ('https://evil.example/', 'Add'):
        soup, html = _get(client, f'/collection/item/{keep}?from={value}')
        back = soup.select_one('a.bc-detail-back')
        assert back.get_text(strip=True) == plain_set_back.get_text(strip=True)
        assert back['href'] == plain_set_back['href']
        assert _clean(client, html) == plain_set_clean
        assert all('evil.example' not in a['href'] for a in soup.select('a[href]'))

    wish = coll.add_wish(keep)
    wish_soup, _ = _get(client, f'/collection/wishes/{wish}?from=add')
    back = wish_soup.select_one('a.bc-detail-back')
    assert back.get_text(strip=True) == 'Add'
    assert back['href'] == '/manage/add?back=search'
    assert wish_soup.select_one('#bw-collection')['data-back-url'] == '/manage/add?back=search'

    plain_wish_soup, plain_wish_html = _get(client, f'/collection/wishes/{wish}')
    plain_wish_clean = _clean(client, plain_wish_html)
    plain_wish_back = plain_wish_soup.select_one('a.bc-detail-back')
    for value in ('https://evil.example/', 'Add'):
        soup, html = _get(client, f'/collection/wishes/{wish}?from={value}')
        back = soup.select_one('a.bc-detail-back')
        assert back.get_text(strip=True) == plain_wish_back.get_text(strip=True)
        assert back['href'] == plain_wish_back['href']
        assert _clean(client, html) == plain_wish_clean
        assert all('evil.example' not in a['href'] for a in soup.select('a[href]'))


# --- 5. look-up form and redirect ------------------------------------------------------------------

def test_lookup_form_and_redirect_keep_only_exact_from_add(source, client, coll, keep):
    soup, _ = _get(client, f'/collection/item/{keep}?from=add')
    form = soup.select_one(f'form[method="post"][action^="/collection/item/{keep}/3d/look-up"]')
    assert form is not None
    assert form['action'] == f'/collection/item/{keep}/3d/look-up?from=add'
    assert form.select_one('input[name="from"]') is None

    token = form.select_one('input[name="csrf_token"]')['value']
    answer = client.post(form['action'], data={'csrf_token': token})
    assert answer.status_code == 302
    assert answer.headers['Location'] == f'/collection/item/{keep}?from=add'

    after_soup, _ = _get(client, answer.headers['Location'])
    back = after_soup.select_one('a.bc-detail-back')
    assert back.get_text(strip=True) == 'Add'
    assert back['href'] == '/manage/add?back=search'

    bad = client.post(f'/collection/item/{keep}/3d/look-up?from=//evil.example', data={'csrf_token': csrf(client)})
    assert bad.status_code == 302
    assert bad.headers['Location'] == f'/collection/item/{keep}'


# --- 6. full 3D view -------------------------------------------------------------------------------

def test_full_3d_view_keeps_from_add_on_links_back_link_and_hidden_fields(source, ties_env, client):
    build_scout._SCOUTS.clear()
    set_id, model_id = ties_env['set_id'], ties_env['model_id']
    ties_env['coll'].add_stock('part', ties_env['box_id'], colour=ties_env['c4'], quantity=1)

    try:
        set_soup, _ = _get(client, f'/collection/item/{set_id}?from=add')
        full_link = set_soup.select_one(f'a[href^="/collection/item/{set_id}/3d?"]')
        assert full_link is not None
        assert parse_qs(urlsplit(full_link['href']).query).get('from') == ['add']

        saw_form = False
        for address in (full_link['href'], f'/collection/item/{set_id}/3d?tab=steps&model={model_id}&from=add'):
            soup, _ = _get(client, address)
            full_links = [a['href'] for a in soup.select(f'a[href^="/collection/item/{set_id}/3d?"]')]
            assert full_links
            for href in full_links:
                assert parse_qs(urlsplit(href).query).get('from') == ['add'], href
            back_links = [a['href'] for a in soup.select(f'a[href="/collection/item/{set_id}"], a[href^="/collection/item/{set_id}?"]')]
            assert back_links
            for href in back_links:
                assert parse_qs(urlsplit(href).query).get('from') == ['add'], href
            for form in soup.select(f'form[action="/collection/item/{set_id}/3d"]'):
                saw_form = True
                field = form.select_one('input[type="hidden"][name="from"]')
                assert field is not None and field['value'] == 'add'
        assert saw_form

        plain_set_soup, _ = _get(client, f'/collection/item/{set_id}')
        plain_full_link = plain_set_soup.select_one(f'a[href^="/collection/item/{set_id}/3d?"]')
        assert plain_full_link is not None
        assert 'from' not in parse_qs(urlsplit(plain_full_link['href']).query)

        for address in (plain_full_link['href'], f'/collection/item/{set_id}/3d?tab=steps&model={model_id}'):
            soup, _ = _get(client, address)
            full_links = [a['href'] for a in soup.select(f'a[href^="/collection/item/{set_id}/3d?"]')]
            assert full_links
            for href in full_links:
                assert 'from' not in parse_qs(urlsplit(href).query), href
            back_links = [a['href'] for a in soup.select(f'a[href="/collection/item/{set_id}"], a[href^="/collection/item/{set_id}?"]')]
            assert back_links
            for href in back_links:
                assert 'from' not in parse_qs(urlsplit(href).query), href
            assert soup.select_one('input[name="from"]') is None
    finally:
        build_scout._SCOUTS.clear()
