"""The Add page's lot picker and what picture-known says about a part in a colour (issues #1666, #1667)."""
import html
import json
import re

import pytest

from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401 (fixtures)


@pytest.fixture
def csrf(client):
    assert client.get('/manage/add').status_code == 200
    with client.session_transaction() as session:
        return session['bw_add_csrf']


def known(client, item_id, color_id, **args):
    response = client.get('/manage/add/picture-known', query_string=dict(item_id=item_id, color_id=color_id, **args))
    assert response.status_code == 200
    return response.json


def held(read, item_id, color_id):
    with read() as db:
        return db.execute('SELECT coalesce(sum(quantity), 0) FROM stock WHERE archived_at IS NULL AND item_id=? AND color_id=?',
                          (item_id, color_id)).fetchone()[0]


def test_add_page_carries_open_lots(world, client, coll):
    zeta = coll.lot('Zeta')
    alpha = coll.lot('Alpha "tray"')
    gone = coll.lot('Archived')
    coll.db.execute("UPDATE lot SET archived_at='2026-01-01T00:00:00Z' WHERE id=?", (gone,))
    coll.db.commit()
    page = client.get('/manage/add')
    assert page.status_code == 200
    lots = json.loads(html.unescape(re.search(r'data-lots="([^"]*)"', page.get_data(as_text=True))[1]))
    ids = [r['id'] for r in lots]
    assert gone not in ids
    assert ids.index(alpha) < ids.index(zeta)
    assert {'id': alpha, 'name': 'Alpha "tray"'} in lots


def test_picture_known_says_owned_and_wished(world, client, csrf, read):
    owned = held(read, world.brick, world.red)
    assert owned > 0
    before = known(client, world.brick, world.red)
    assert set(before) == {'no_picture', 'owned', 'wished'}
    assert isinstance(before['no_picture'], bool)
    assert before['owned'] == owned
    assert before['wished'] is False

    proposal = client.post('/manage/add/review', json=dict(csrf_token=csrf, type='part', where='wishlist', mode='paste', text='3001 x1')).json
    saved = client.post('/manage/add/confirm', json=dict(csrf_token=csrf, token=proposal['token'],
                                                        items=[{**proposal['items'][0], 'color_id': world.red, 'decision': 'another'}]))
    assert saved.status_code == 200

    for args in ({}, {'list_id': ''}, {'list_id': 'default'}):
        after = known(client, world.brick, world.red, **args)
        assert after['wished'] is True
        assert after['owned'] == owned
    assert known(client, world.brick, world.white)['wished'] is False


def test_picture_known_rejects_bad_input(world, client):
    response = client.get('/manage/add/picture-known', query_string=dict(item_id='x', color_id=world.red))
    assert response.status_code == 400
    assert response.json == {'error': 'Choose a part and a colour'}
