"""Global jump safety and bounds, rail current-state on a 4.0 collection (ported from test_jump_and_rail, M.8b).

The rail test covers the screens ported so far; the paths of screens answering 503 and the tools page stay in `test_jump_and_rail.py`."""
import re

import pytest

from brickwork.web.ui import ROOT, navigation
from tests.app4 import app4, client, coll, pair, read, world


def test_jump_injection_literal_wildcards_empty_and_bound(coll, client):
    malicious = '<img src=x onerror=alert(1)>'
    wanted = coll.add_wish(coll.local('set', malicious, born_key='new-set'))
    response = client.get('/collection/jump?q=new-set')
    assert response.mimetype == 'application/json'
    assert response.json['results'][0]['name'] == malicious
    assert response.json['results'][0]['url'].endswith(wanted)
    source = (ROOT / 'static/web/toni/jump.js').read_text()
    assert 'innerHTML' not in source and 'textContent' in source
    for query in ('', '   ', '%', "'OR1=1--"):
        assert client.get('/collection/jump', query_string={'q': query}).json['results'] == []
    assert len(client.get('/collection/jump', query_string={'q': 'x' * 200}).json['query']) == 100


def test_jump_limit_and_case_folding(coll, client):
    red = coll.colour('4')
    for n in range(25):
        coll.add_stock('part', coll.local('part', f'Älterer Plate {n}'), colour=red, quantity=1, condition='used')
    data = client.get('/collection/jump?q=plate').json
    assert data['limit'] == 20 and len(data['results']) == 20 and data['truncated']
    assert client.get('/collection/jump?q=%C3%A4lterer').json['results']
    assert client.get('/collection/jump?q=PLATE').json['results'] == data['results']


@pytest.mark.parametrize('path,current', [
    ('/collection/sets', 'Sets'), ('/collection/M', 'Minifigures'), ('/collection/P', 'Parts'),
    ('/collection/I', 'Instructions'), ('/collection/O', 'Boxes'), ('/collection/G', 'Gear'),
    ('/planning/wishlist', 'Wishlist'), ('/collection/purchase-places', 'Storage')])
def test_rail_destinations_and_current_state(app4, client, world, path, current):
    with app4.test_request_context(path):
        from flask import session
        session['_user_id'] = 'admin'
        session['_fresh'] = True
        from brickwork.web.auth import SESSION_PASSWORD, password_mark
        session[SESSION_PASSWORD] = password_mark(app4.config['AUTHENTICATION_PASSWORD'])
        app4.preprocess_request()
        groups = navigation()
        assert [name for name, _ in groups] == ['Collection', 'Workbench', 'Planning', 'Manage']
        links = [link for _, links in groups for link in links]
        titles = [link['title'] for link in links]
        for expected in ('Sets', 'Minifigures', 'Parts', 'Instructions', 'Boxes', 'Gear', 'Part Spotter', '3D parts', 'Set Inspector',
                         'Lot Sorter', 'Part Runner', 'Matchmaker', 'Orders', 'Storage', 'Wishlist', 'Prices', 'Complete sets', 'Order missing parts', 'Add', 'Tools & Admin'):
            assert expected in titles
        assert [link['title'] for link in links if link['active']] == [current]
    response = client.get(path, follow_redirects=True)
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert re.search(r'aria-current="page">.*?' + re.escape(current).replace('&', '&amp;') + r'</span>.*?</a>', html, re.S)


def test_item_page_keeps_its_kind_current(client, world):
    response = client.get(f'/collection/item/{world.keep}', follow_redirects=True)
    assert response.status_code == 200
    assert re.search(r'aria-current="page">.*?Sets</span>.*?</a>', response.get_data(as_text=True), re.S)


def pages(client, query):
    return [r for r in client.get('/collection/jump', query_string={'q': query}).json['results'] if r['kind'] == 'page']


@pytest.mark.parametrize('query,title,note', [
    ('Lot Sorter', 'Lot Sorter', 'Workbench'),
    ('Matchmaker', 'Matchmaker', 'Workbench'), ('Matcher', 'Matchmaker', 'Was Matcher'), ('match', 'Matchmaker', 'Workbench'),
    ('Part Picker', 'Part Runner', 'Was Part Picker'), ('part  picker', 'Part Runner', 'Was Part Picker'),
    ('part to inv', 'Part Spotter', 'Was Part to Inventory'), ('check set parts', 'Set Inspector', 'Was Check Set Parts'),
    ('inspector', 'Set Inspector', 'Workbench'), ('insp', 'Set Inspector', 'Workbench')])
def test_jump_lists_workbench_workflows_by_new_and_former_name(coll, client, query, title, note):
    found = pages(client, query)
    assert [(r['name'], r['note']) for r in found if r['name'] == title] == [(title, note)]
    assert found[0]['url'].startswith('/workbench/')


@pytest.mark.parametrize('query', ['m', 'in', 'to', 'or', 'ma', 'pa', 'ker', 'spector'])
def test_jump_page_rows_need_three_characters_that_start_a_word(coll, client, query):
    assert pages(client, query) == []


def test_jump_page_rows_come_after_the_items_and_never_take_the_selection(coll, client):
    wanted = coll.add_wish(coll.local('set', 'Setting Sun', born_key='set-sun'))
    results = client.get('/collection/jump?q=set').json['results']
    assert results[0]['kind'] != 'page' and results[0]['url'].endswith(wanted)
    assert [r['name'] for r in results if r['kind'] == 'page'] == ['Set Inspector']
    assert results[-1]['kind'] == 'page'


def test_jump_check_chooser_counts_only_the_rows_it_shows():
    source = (ROOT / 'static/web/toni/jump.js').read_text()
    assert "const shown = results.children.length" in source and 'data.results.length' not in source
    assert source.index("item.kind !== 'set') continue") < source.index("item.kind === 'page'")   # check mode skips before a page row is drawn
