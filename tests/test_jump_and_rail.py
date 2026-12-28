"""Global jump safety and bounds, rail current-state and tools coverage on the 4.0 store (M.8i part 1: the rail walks every screen; Add's own rail test is
in `test_bw_add.py`, M.8c)."""
import re

import pytest
from bs4 import BeautifulSoup

from brickwork.web.ui import navigation
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401  (the fixtures)


@pytest.mark.parametrize('path,current', [
    ('/planning/complete-sets', 'Complete sets'),
    ('/workbench/lot-sorter', 'Lot Sorter'),
    ('/planning/order-missing-parts', 'Order missing parts'),
    ('/planning/order-missing-parts?step=review', 'Order missing parts'), ('/workbench/orders', 'Orders'),
    ('/workbench/storage', 'Storage'),
    ('/planning/prices', 'Prices'), ('/planning/wishlist', 'Wishlist'),
    ('/manage/tools', 'Tools & Admin'),
    ('/workbench/check-parts', 'Set Inspector'), ('/workbench/matcher', 'Matchmaker'), ('/workbench/build-scout', 'Build Scout'),
    ('/workbench/part-picker', 'Part Runner'), ('/workbench/part-to-inventory', 'Part Spotter'),
    ('/workbench/what-is-this', 'Part Spotter')])                          # a Workbench tool, not Tools & Admin (#142)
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
        for expected in ('Sets', 'Minifigures', 'Parts', 'Instructions', 'Boxes', 'Part Spotter', '3D parts', 'Set Inspector',
                         'Lot Sorter', 'Part Runner', 'Matchmaker', 'Orders', 'Storage', 'Wishlist', 'Prices', 'Complete sets', 'Order missing parts', 'Add', 'Tools & Admin'):
            assert expected in titles
        assert [link['title'] for link in links if link['active']] == [current]
    response = client.get(path, follow_redirects=True)
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert re.search(r'aria-current="page">.*?' + re.escape(current).replace('&', '&amp;') + r'</span>.*?</a>', html, re.S)


def test_tools_page_links_are_live(client, world):
    html = client.get('/manage/tools').get_data(as_text=True)
    assert 'id="global-jump"' in html and 'class="tabbar"' in html
    assert 'bootstrap' not in html.lower()
    hrefs = {a['href'] for a in BeautifulSoup(html, 'html.parser').select('main a[href^="/"]')}
    assert hrefs
    for href in hrefs:
        assert client.get(href).status_code in (200, 302), href
