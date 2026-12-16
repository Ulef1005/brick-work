"""#1575 slice 2: the damaged answer over the web, from the check route to the set detail and the 3D copy state."""
import json

from bs4 import BeautifulSoup
import pytest

from brickwork.core import collection, models3d
from tests.app4 import app4, client, coll, csrf, pair, read  # noqa: F401 (fixtures)
from tests.test_model_state import ties_env  # noqa: F401 (fixture)


@pytest.fixture
def copy(coll):
    return coll.add_copy('1000-1', condition='used', completeness='incomplete', completeness_source='derived')


def page(client, route):
    response = client.get(route)
    assert response.status_code == 200, response.text[-400:]
    return BeautifulSoup(response.text, 'html.parser')


def json_state(soup):
    return json.loads(soup.select_one('script[data-check-state]').text)


def first_part(client, url, token):
    client.post(url, data={'csrf_token': token, 'action': 'start'})
    state = json_state(page(client, url + '?run=1'))
    row = next(r for r in state['rows'] if r['kind'] == 'part' and r['quantity'] >= 1)
    return state, row


def test_a_damaged_answer_reaches_the_set_detail_and_the_3d_state(ties_env, copy, client):
    coll, db = ties_env['coll'], ties_env['db']
    token = csrf(client)
    url = f'/workbench/check-parts/{copy}'
    state, row = first_part(client, url, token)
    resp = client.post(url, json=dict(action='set_damaged', operation='web-damaged', session=state['session']['id'],
                                      token=row['token'], damaged=1, csrf_token=token))
    assert resp.status_code == 200, resp.text[-400:]
    item_id = coll.item('sets', '1000-1')
    assert client.get(f'/collection/item/{item_id}?copy={copy}').status_code == 200
    # The copy's damaged count as the collection reader hands it to the set detail: the sum over the copy's lines.
    consists = collection.detail(db, item_id, copy_id=copy)['consists']
    assert sum(line.get('damaged') or 0 for line in consists) == 1
    assert db.execute('SELECT sum(damaged) FROM copy_part WHERE copy_id=?', (copy,)).fetchone()[0] == 1
    # The 3D state read: the one damaged piece is marked on the model's placed positions.
    model_state = models3d.copy_state(db, copy, ties_env['model_id'])
    assert model_state is not None
    assert model_state['damaged_placed'] == 1 and len(model_state['damaged']) == 1


def test_a_damaged_count_above_the_parts_found_is_refused_over_the_web(coll, copy, client):
    token = csrf(client)
    url = f'/workbench/check-parts/{copy}'
    state, row = first_part(client, url, token)
    payload = dict(action='set_damaged', session=state['session']['id'], token=row['token'], csrf_token=token)
    assert client.post(url, json=dict(payload, operation='web-damaged-ok', damaged=1)).status_code == 200
    refused = client.post(url, json=dict(payload, operation='web-damaged-too-many', damaged=5))
    assert 400 <= refused.status_code < 500 and refused.status_code != 403      # the status bw_check_save gives a ValueError
    assert 'Choose a damaged count within the parts found' in refused.json['error']
    assert coll.db.execute('SELECT damaged FROM copy_part WHERE id=?', (row['id'],)).fetchone()[0] == 1
