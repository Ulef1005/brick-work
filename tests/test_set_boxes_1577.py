"""Set detail aside box order (#1577): reorder owned set copy modules and preserve wish aside order."""
from bs4 import BeautifulSoup

from brickwork.core.sources.base import now
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401


def copy_page(client, item_id, copy_id):
    response = client.get(f'/collection/item/{item_id}?copy={copy_id}')
    assert response.status_code == 200
    return BeautifulSoup(response.data, 'html.parser')


def aside_modules(page):
    return [m['data-module'] for m in page.select('aside.bc-detail-aside > [data-module]')]


def test_set_copy_aside_module_order(coll, client):
    fresh = now().isoformat()
    coll.setting('bricklink_region', 'eu')
    coll.setting('bricklink_currency', 'EUR')
    keep = coll.item('sets', '1000-1')
    coll.price(keep, '58.00', condition='used', sold=14, observed=fresh, region='eu')
    coll.price(coll.item('parts', '3001'), '0.35', colour=coll.colour('4'), condition='used', region='eu', observed=fresh)
    coll.price(coll.item('parts', '3023'), '0.10', colour=coll.colour('15'), condition='used', region='eu', observed=fresh)
    coll.price(coll.item('minifigs', 'fig-000004'), '5.30', condition='used', region='eu', observed=fresh)
    copy = coll.add_copy('1000-1', condition='used', completeness='incomplete')
    coll.mark(copy, '3001', '4', missing=2)
    coll.mark(copy, '3023', '15', missing=1)
    coll.mark_figure(copy, 'fig-000004', missing=1)
    coll.tag('copy', copy, coll.flag('Set is checked', 'status'))
    page = copy_page(client, keep, copy)
    assert page.select_one('#bw-collection[data-b-copy]') is not None
    assert aside_modules(page) == ['info', 'part-list', 'links', 'prices', 'value', 'sell']


def test_set_wish_aside_keeps_main_module_order(world, client):
    response = client.get(f'/collection/wishes/{world.wish_set}')
    assert response.status_code == 200
    page = BeautifulSoup(response.data, 'html.parser')
    assert page.select_one('#bw-collection[data-b-wish]') is not None
    assert aside_modules(page) == ['wanted', 'prices']
