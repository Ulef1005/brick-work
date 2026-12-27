"""#1879 (screens and API): custom sets on the Build Scout page, the pull list page and in API v2. Invented data only, no network."""
import re

from bs4 import BeautifulSoup
import pytest

from brickwork.core import build_scout
from tests.api2 import app4, call, coll, pair, v2, world, write  # noqa: F401
from tests.test_custom_items_version_api import OLD, _create
from tests.test_custom_set_add_page import HEADER, _add, _item_id, _ok, _rows, env  # noqa: F401
from tests.test_own_model_view import web  # noqa: F401

SCOUT = '/workbench/build-scout'
OPEN_KEYS = ('not_matched', 'not_matched_lines_count')
ONE_OPEN = '1 more line is not matched and does not count.'
TWO_OPEN = '2 more lines are not matched and do not count.'
MATCHED = ('3001,,4,2,False', '3023,,15,1,False')
OPEN = ('no-such,,4,5,False', 'x-two,,4,1,False')
ELSEWHERE = ('rebrickable.com', 'bricklink.com', 'brickset.com')
RED = 5                                                     # the BrickLink colour number of the fixture's red


def _set(env, *lines):
    content = '\n'.join((HEADER, *lines, '')).encode()
    return _item_id(_ok(_add(env, files={'parts_file': (content, 'a.csv')})))


def _soup(env, path):
    response = env['client'].get(path)
    assert response.status_code == 200, response.get_data(as_text=True)[:300]
    return BeautifulSoup(response.get_data(as_text=True), 'html.parser')


def _panel(env, item):
    return _soup(env, f'{SCOUT}/{item}?min_percent=0').select_one('[data-bs-panel]')


def _send(env, path, **data):
    return env['client'].post(path, json=dict(csrf_token=env['token'], **data))


def _copies(env, item):
    return len(_rows(env, 'SELECT id FROM copy WHERE item_id=? AND archived_at IS NULL', item))


def _pull(lot, item):
    return f'/collection/lots/{lot}/pull/{item}'


def _loose_brick(coll, world):  # noqa: F811
    """One loose red 3001: the ranking lists only sets that share a piece with the stock."""
    coll.add_stock('part', world.brick, colour=world.red, quantity=1)


# ---------- the Build Scout page ----------

@pytest.mark.parametrize('open_count, sentence', [(1, ONE_OPEN), (2, TWO_OPEN), (0, None)])
def test_the_page_lists_a_custom_set_and_its_panel_says_what_is_not_matched(env, coll, world, open_count, sentence):  # noqa: F811
    item = _set(env, *MATCHED, *OPEN[:open_count])
    _loose_brick(coll, world)

    listed = _soup(env, f'{SCOUT}?scan=1&min_percent=0&set={item}')

    [row] = [r for r in listed.select('a.bs-row') if 'MOC-200' in r.get_text()]
    shown, of = map(int, re.match(r'(\d+) of (\d+) sets', listed.select_one('.cap2').get_text()).groups())
    before = build_scout.scout(coll.db)['catalogue']['sets']
    assert shown == len(listed.select('a.bs-row')) and of == before + 1                            # the custom set is one of them
    assert row.select_one('.bs-num').get_text() == 'MOC-200' and 'Dock' in row.select_one('.bs-title').get_text()
    assert [s.get_text() for s in row.select('.bs-from')] == ([sentence] if sentence else [])      # a share in the list never looks complete
    for panel in (listed.select_one('[data-bs-panel]'), _panel(env, item)):
        assert panel['data-set'] == str(item)
        assert panel.select_one('.bs-set-num').get_text() == 'MOC-200' and panel.select_one('.bs-set-name').get_text() == 'Dock'
        if sentence:
            assert panel.select_one('.bs-count').find_next_sibling().get_text() == sentence
        else:
            assert 'not matched' not in panel.get_text()
        assert not re.search(rf'\b{item}\b', panel.get_text(' '))
        assert not [a for a in panel.select('a[href]') if any(site in a['href'] for site in ELSEWHERE)]


def test_a_catalogue_set_has_no_such_sentence(env, world):  # noqa: F811
    _set(env, *MATCHED, *OPEN)

    assert 'not matched' not in _panel(env, world.keep).get_text()
    assert 'not matched' not in _soup(env, _pull(world.bag, world.keep)).select_one('.bp').get_text()


def test_the_buttons_of_the_panel_work_for_a_custom_set(env, coll, world):  # noqa: F811
    item = _set(env, '3001,,4,2,False', '3023,,15,9,False')
    _loose_brick(coll, world)
    xml = env['client'].get(f'{SCOUT}/{item}/missing.xml')
    assert xml.status_code == 200, xml.get_data(as_text=True)[:300]
    assert b'<ITEMID>3023</ITEMID><COLOR>1</COLOR><MINQTY>7</MINQTY>' in xml.data          # 9 needed, the fixture holds 2 loose
    before = _copies(env, item)

    built = _send(env, f'{SCOUT}/{item}/build', lots=[], storages=[], loose=False, damaged=False)

    assert built.status_code == 200, built.get_data(as_text=True)
    assert _copies(env, item) == before + 1
    assert _send(env, f'{SCOUT}/undo', event_id=built.get_json()['event_id']).status_code == 200
    assert _copies(env, item) == before
    wished = _send(env, f'{SCOUT}/{item}/wishlist')
    assert wished.status_code == 200 and wished.get_json()['message'] == 'Added to the wishlist'
    assert len(_rows(env, 'SELECT id FROM wish WHERE item_id=? AND archived_at IS NULL', item)) == 1


# ---------- the pull list page ----------

def test_the_pull_list_page_of_a_custom_set(env, coll, world):  # noqa: F811
    item = _set(env, *MATCHED, OPEN[0])
    lot = coll.lot('Dock bag')
    coll.add_stock('part', world.brick, colour=world.red, quantity=2, lot=lot)
    path = _pull(lot, item)

    page = _soup(env, path)

    title = page.select_one('.bp-title').get_text(' ', strip=True)
    assert 'Dock' in title and 'MOC-200' in title
    assert page.select_one('.bp-prog').find_next_sibling('p').get_text() == ONE_OPEN
    saved = env['client'].post(path + '/found', data=dict(csrf_token=env['token'], item_id=world.brick, color_id=world.red, found='2'))
    assert saved.status_code == 302, saved.get_data(as_text=True)[:300]
    assert _soup(env, path).select_one('.bp-prog b').get_text() == '2'
    before = _copies(env, item)
    made = env['client'].post(path + '/make-copy', data=dict(csrf_token=env['token']))
    assert made.status_code == 302, made.get_data(as_text=True)[:300]
    assert _copies(env, item) == before + 1
    event = _soup(env, made.headers['Location']).select_one('.bp-done input[name=event_id]')['value']
    undone = env['client'].post(path + '/undo', data=dict(csrf_token=env['token'], event_id=event))
    assert undone.status_code == 302 and undone.headers['Location'].endswith('?undone=1')
    assert _copies(env, item) == before


def test_an_archived_custom_set_is_refused_on_both_pages(env, coll, world):  # noqa: F811
    made = _ok(_add(env, files={'parts_file': ('\n'.join((HEADER, *MATCHED, '')).encode(), 'a.csv')}))
    item = _item_id(made)
    _ok(env['client'].post('/manage/add/custom/undo', data={'event_id': made['event_id'], 'csrf_token': env['token']}))

    assert env['client'].get(f'{SCOUT}/{item}').status_code == 404
    assert _send(env, f'{SCOUT}/{item}/build').status_code in (400, 404)
    assert env['client'].get(_pull(world.bag, item)).status_code == 404
    assert _copies(env, item) == 0


# ---------- the API ----------

def test_the_api_ranking_names_the_open_lines_of_a_custom_set_only(v2, world):  # noqa: F811
    item = _create(v2)['item']

    response = call(v2, '/planning/build-scout?min_percent=0&limit=100')

    assert response.status_code == 200, response.get_data(as_text=True)
    found = {r['item']['id']: r for r in response.json['data']['results']}
    assert [found[item][k] for k in OPEN_KEYS] == [3, 1]
    assert world.keep in found
    assert not [k for i, r in found.items() if i != item for k in OPEN_KEYS if k in r]


def test_the_api_pull_list_and_build_it_work_for_a_custom_set(v2, world):  # noqa: F811
    item = _create(v2, parts=OLD)['item']
    path = f'/lots/{world.bag}/pull-list/{item}'

    listed = call(v2, path)

    assert listed.status_code == 200, listed.get_data(as_text=True)
    assert [listed.json['data'][k] for k in OPEN_KEYS] == [3, 1]
    catalogue = call(v2, f'/lots/{world.bag}/pull-list/{world.keep}')
    assert catalogue.status_code == 200 and not [k for k in OPEN_KEYS if k in catalogue.json['data']]
    saved = write(v2, path + '/found', body={'item': {'kind': 'part', 'key': '3001'}, 'color': RED, 'found': 3})
    assert saved.status_code == 200 and saved.json['data']['line']['found'] == 3, saved.get_data(as_text=True)
    made = write(v2, path + '/make-copy')
    assert made.status_code == 200 and made.json['data']['pieces'] == 3, made.get_data(as_text=True)
    built = write(v2, f'/items/{item}/build', body={})
    assert built.status_code == 200 and built.json['data']['item']['id'] == item, built.get_data(as_text=True)


def test_the_api_refuses_an_archived_custom_set(v2, world):  # noqa: F811
    made = _create(v2)
    item, path = made['item'], f"/lots/{world.bag}/pull-list/{made['item']}"
    assert write(v2, f"/events/{made['event']}/undo").status_code == 200

    ranking = call(v2, '/planning/build-scout?min_percent=0&limit=100')

    assert item not in [r['item']['id'] for r in ranking.json['data']['results']]
    assert call(v2, path).status_code == 404
    found = write(v2, path + '/found', body={'item': {'kind': 'part', 'key': '3001'}, 'color': RED, 'found': 1})
    assert found.status_code in (404, 422), found.get_data(as_text=True)
    assert write(v2, path + '/make-copy').status_code in (404, 422)
    assert write(v2, f'/items/{item}/build', body={}).status_code in (404, 422)
