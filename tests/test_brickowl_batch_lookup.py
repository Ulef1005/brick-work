"""Tests for the Brick Owl bulk id lookup (#522, product slice)."""
import json
from urllib.parse import parse_qs

import pytest

from brickwork.core.sources import base
from brickwork.core.sources.brickowl import BrickOwl
from tests.app4 import app4, coll, pair, world  # noqa: F401 (fixtures)
from tests.sources4 import Net, keyed, unkeyed
from tests.test_brickwork_sources import Clock, used


FOUND = {'req_num': 1, 'code': 200, 'body': {'boids': ['544854']}}
SECOND = {'req_num': 2, 'code': 200, 'body': {'boids': ['464956']}}
EMPTY = {'req_num': 3, 'code': 200, 'body': {'boids': []}}


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    unkeyed(monkeypatch)
    monkeypatch.setattr(base, 'transport', lambda request: (_ for _ in ()).throw(AssertionError('network forbidden')))
    monkeypatch.setattr(base.time, 'sleep', lambda _: None)


@pytest.fixture
def brickowl_source(coll):
    return coll


def test_batch_maps_positions_and_sends_requests_json(brickowl_source, monkeypatch):
    keyed(monkeypatch, 'brickowl')
    net = Net([FOUND, SECOND, EMPTY])
    client = BrickOwl(brickowl_source.db, http=net)
    found, throttled = client.batch_id_lookup(['0016-1', '3001', 'missing'])
    assert found == {
        '0016-1': ['544854'], '3001': ['464956'], 'missing': [],
    }
    assert throttled == []
    request = net.requests[0]
    assert request.get_method() == 'POST'
    assert request.full_url == 'https://api.brickowl.com/v1/bulk/batch'
    assert request.get_header('Content-type') == 'application/x-www-form-urlencoded'
    body = parse_qs(request.data.decode())
    assert set(body) == {'key', 'requests'}
    assert json.loads(body['requests'][0]) == {'requests': [
        {'endpoint': 'catalog/id_lookup', 'request_method': 'GET',
         'params': [{'id': n, 'type': 'Set', 'id_type': 'set_number'}]}
        for n in ('0016-1', '3001', 'missing')
    ]}


def test_non_200_inner_entry_is_left_out(brickowl_source, monkeypatch):
    keyed(monkeypatch, 'brickowl')
    third = {'req_num': 3, 'code': 200, 'body': {'boids': ['464956']}}
    net = Net([FOUND, {'req_num': 2, 'code': 404, 'body': {}}, third])
    client = BrickOwl(brickowl_source.db, http=net)
    found, throttled = client.batch_id_lookup(['0016-1', 'bad', '3001'])
    assert found == {
        '0016-1': ['544854'], '3001': ['464956'],
    }
    assert throttled == []


def test_a_429_entry_is_returned_in_throttled_and_other_entries_kept(brickowl_source, monkeypatch):
    keyed(monkeypatch, 'brickowl')
    third = {'req_num': 3, 'code': 200, 'body': {'boids': ['464956']}}
    net = Net([FOUND, {'req_num': 2, 'code': 429, 'body': {'error': 'Too many requests'}}, third])
    client = BrickOwl(brickowl_source.db, http=net)
    found, throttled = client.batch_id_lookup(['0016-1', 'slow', '3001'])
    assert found == {'0016-1': ['544854'], '3001': ['464956']}
    assert throttled == ['slow']


@pytest.mark.parametrize('reply', [
    {'code': 200, 'body': {'boids': []}},                          # not a list
    [{'req_num': 1, 'code': 200, 'body': 'oops'}],                 # body not a dict
    [{'req_num': 2, 'code': 200, 'body': {'boids': []}}],          # req_num out of order
    [{'req_num': 1, 'code': 200, 'body': {}}],                     # no boids where code 200
])
def test_malformed_batch_reply_raises_invalid_reply(brickowl_source, monkeypatch, reply):
    keyed(monkeypatch, 'brickowl')
    with pytest.raises(base.InvalidReply):
        BrickOwl(brickowl_source.db, http=Net(reply)).batch_id_lookup(['0016-1'])


def test_too_many_numbers_raises_before_any_request(brickowl_source, monkeypatch):
    keyed(monkeypatch, 'brickowl')
    net = Net([FOUND])
    client = BrickOwl(brickowl_source.db, http=net)
    with pytest.raises(ValueError):
        client.batch_id_lookup([str(n) for n in range(51)])
    assert net.requests == []


@pytest.mark.parametrize('numbers, item_type, id_type', [
    ([], 'Set', 'set_number'),
    ('0016-1', 'Set', 'set_number'),
    ([True], 'Set', 'set_number'),
    ([None], 'Set', 'set_number'),
    ([1.5], 'Set', 'set_number'),
    ([''], 'Set', 'set_number'),
    (['0016-1'], 'bad type', 'set_number'),
    (['0016-1'], 'Set', 'other'),
])
def test_invalid_arguments_raise_before_any_request(brickowl_source, monkeypatch, numbers, item_type, id_type):
    keyed(monkeypatch, 'brickowl')
    net = Net([FOUND])
    with pytest.raises(ValueError):
        BrickOwl(brickowl_source.db, http=net).batch_id_lookup(numbers, item_type, id_type)
    assert net.requests == []


def test_int_numbers_are_sent_as_strings_and_keyed_by_input(brickowl_source, monkeypatch):
    keyed(monkeypatch, 'brickowl')
    net = Net([FOUND])
    client = BrickOwl(brickowl_source.db, http=net)
    found, throttled = client.batch_id_lookup([16])
    assert found == {16: ['544854']}
    assert throttled == []
    sent = json.loads(parse_qs(net.requests[0].data.decode())['requests'][0])['requests']
    assert sent[0]['params'][0]['id'] == '16'


def test_batch_charges_one_per_inner_lookup(brickowl_source, monkeypatch):
    keyed(monkeypatch, 'brickowl')
    net = Net([FOUND, SECOND, EMPTY])
    client = BrickOwl(brickowl_source.db, http=net)
    before = used(brickowl_source.db, 'brickowl')
    prior = before[0][1] if before else 0
    client.batch_id_lookup(['0016-1', '3001', 'missing'])
    assert used(brickowl_source.db, 'brickowl')[0][1] == prior + 3


def test_batch_quota_error_still_blocks(brickowl_source, monkeypatch, clock):
    keyed(monkeypatch, 'brickowl')
    net = Net({'error': 'Daily quota exceeded'})
    client = BrickOwl(brickowl_source.db, http=net, sleep=clock.sleep, clock=clock)
    with pytest.raises(base.WaitingForBudget):
        client.batch_id_lookup(['0016-1'])


@pytest.mark.parametrize('body', [None, 'gone', [], {}])
def test_a_non_200_entry_is_left_out_whatever_its_body(brickowl_source, monkeypatch, body):
    keyed(monkeypatch, 'brickowl')
    entry = {'req_num': 2, 'code': 404}
    if body != {}:
        entry['body'] = body
    net = Net([FOUND, entry])
    client = BrickOwl(brickowl_source.db, http=net)
    found, throttled = client.batch_id_lookup(['0016-1', 'bad'])
    assert found == {'0016-1': ['544854']}
    assert throttled == []


def test_numbers_are_sent_stripped_and_a_repeat_is_refused(brickowl_source, monkeypatch):
    keyed(monkeypatch, 'brickowl')
    net = Net([FOUND])
    client = BrickOwl(brickowl_source.db, http=net)
    found, throttled = client.batch_id_lookup([' 0016-1 '])
    assert found == {' 0016-1 ': ['544854']}
    assert throttled == []
    with pytest.raises(ValueError):
        client.batch_id_lookup(['0016-1', ' 0016-1'])


def test_batch_returns_dict_keyed_by_unstripped_input(brickowl_source, monkeypatch):
    keyed(monkeypatch, 'brickowl')
    net = Net([FOUND])
    client = BrickOwl(brickowl_source.db, http=net)
    found, throttled = client.batch_id_lookup([' 1000-2 '])
    assert found == {' 1000-2 ': ['544854']}
    assert throttled == []
    sent = json.loads(parse_qs(net.requests[0].data.decode())['requests'][0])['requests']
    assert sent[0]['params'][0]['id'] == '1000-2'


def test_no_id_type_sends_no_id_type_key(brickowl_source, monkeypatch):
    keyed(monkeypatch, 'brickowl')
    net = Net([FOUND])
    client = BrickOwl(brickowl_source.db, http=net)
    client.batch_id_lookup(['0016-1'], id_type=None)
    sent = json.loads(parse_qs(net.requests[0].data.decode())['requests'][0])['requests']
    assert sent[0]['params'][0] == {'id': '0016-1', 'type': 'Set'}


def test_a_negative_charge_is_refused(brickowl_source, monkeypatch):
    keyed(monkeypatch, 'brickowl')
    client = BrickOwl(brickowl_source.db, http=Net([]))
    with pytest.raises(ValueError):
        client.reserve(charged=-1)


@pytest.mark.parametrize('boids', [[None], [{'a': 1}], ['544854', None], [True]])
def test_a_boid_that_is_not_an_id_is_answered_with_nothing(brickowl_source, monkeypatch, boids):
    keyed(monkeypatch, 'brickowl')
    net = Net([{'req_num': 1, 'code': 200, 'body': {'boids': boids}}])
    client = BrickOwl(brickowl_source.db, http=net)
    found, throttled = client.batch_id_lookup(['0016-1'])
    assert found == {'0016-1': []}
    assert throttled == []
