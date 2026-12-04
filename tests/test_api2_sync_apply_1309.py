"""#1309 item 2 (review #930): the API's pull and part-list apply answer 'already applied' for a plan applied before whose file is gone,
as the web routes do (#1205). Invented data, mocked transports."""
from contextlib import closing

from brickwork.core import sync
from brickwork.core.connect import connect
from tests.api2 import app4, v2, wire, write  # noqa: F401
from tests.test_api2_write_parts_sync import pair, remote, set_link  # noqa: F401
from tests.test_bw_sync import TOKEN


def _forget_file(path, plan_id):
    with closing(connect(path)) as db:
        (sync._root(db) / (plan_id + '.json')).unlink()


def test_api_pull_apply_of_a_plan_applied_before_answers_already_applied_when_its_file_is_gone(v2, pair, remote):      # item 2
    write(v2, '/sources/rebrickable/user', 'put', {'value': TOKEN})
    plan_id = write(v2, '/sync/rebrickable/pull/plan').json['data']['id']
    first = write(v2, '/sync/rebrickable/pull/apply', body={'plan_id': plan_id}, key='pull-1')
    assert first.status_code == 200, first.json
    _forget_file(pair, plan_id)
    again = write(v2, '/sync/rebrickable/pull/apply', body={'plan_id': plan_id}, key='pull-2')
    assert again.status_code == 200, again.json
    assert again.json['data']['already_applied'] is True and again.json['data']['event_id'] == first.json['event_id']
    other = write(v2, '/sync/brickset/pull/apply', body={'plan_id': plan_id}, key='pull-3')
    assert other.status_code == 422 and 'another source' in other.text


def test_api_pull_apply_of_a_plan_never_applied_stays_expired_when_its_file_is_gone(v2, pair, remote):
    write(v2, '/sources/rebrickable/user', 'put', {'value': TOKEN})
    plan_id = write(v2, '/sync/rebrickable/pull/plan').json['data']['id']
    _forget_file(pair, plan_id)
    again = write(v2, '/sync/rebrickable/pull/apply', body={'plan_id': plan_id}, key='pull-1')
    assert again.status_code == 422 and 'expired' in again.text


def test_api_part_list_apply_of_a_plan_applied_before_answers_already_applied_when_its_file_is_gone(v2, pair, remote):
    write(v2, '/sources/rebrickable/user', 'put', {'value': TOKEN})
    set_link(pair, part_lists=[11])
    plan_id = write(v2, '/sync/rebrickable/parts/plan').json['data']['id']
    first = write(v2, '/sync/rebrickable/parts/apply', body={'plan_id': plan_id}, key='parts-1')
    assert first.status_code == 200, first.json
    _forget_file(pair, plan_id)
    again = write(v2, '/sync/rebrickable/parts/apply', body={'plan_id': plan_id}, key='parts-2')
    assert again.status_code == 200, again.json
    assert again.json['data']['already_applied'] is True and again.json['data']['event_id'] == first.json['event_id']


def test_api_an_expired_part_list_plan_applied_before_is_not_answered_by_the_pull_route(v2, pair, remote):      # review round 1
    write(v2, '/sources/rebrickable/user', 'put', {'value': TOKEN})
    set_link(pair, part_lists=[11])
    plan_id = write(v2, '/sync/rebrickable/parts/plan').json['data']['id']
    assert write(v2, '/sync/rebrickable/parts/apply', body={'plan_id': plan_id}, key='parts-1').status_code == 200
    _forget_file(pair, plan_id)
    wrong = write(v2, '/sync/rebrickable/pull/apply', body={'plan_id': plan_id}, key='pull-1')
    assert wrong.status_code == 422 and 'expired' in wrong.text


def test_api_part_list_apply_still_refuses_an_unknown_plan_a_pull_plan_and_an_expired_one(v2, pair, remote):
    write(v2, '/sources/rebrickable/user', 'put', {'value': TOKEN})
    assert write(v2, '/sync/rebrickable/parts/apply', body={'plan_id': 'nope'}, key='parts-1').status_code == 422
    pull = write(v2, '/sync/rebrickable/pull/plan').json['data']['id']
    other = write(v2, '/sync/rebrickable/parts/apply', body={'plan_id': pull}, key='parts-2')
    assert other.status_code == 422 and 'pull plan' in other.text
    set_link(pair, part_lists=[11])
    plan_id = write(v2, '/sync/rebrickable/parts/plan').json['data']['id']
    _forget_file(pair, plan_id)
    gone = write(v2, '/sync/rebrickable/parts/apply', body={'plan_id': plan_id}, key='parts-3')
    assert gone.status_code == 422 and 'expired' in gone.text


def test_api_an_expired_pull_plan_applied_before_is_not_answered_by_the_part_list_route(v2, pair, remote):      # review round 2
    write(v2, '/sources/rebrickable/user', 'put', {'value': TOKEN})
    plan_id = write(v2, '/sync/rebrickable/pull/plan').json['data']['id']
    assert write(v2, '/sync/rebrickable/pull/apply', body={'plan_id': plan_id}, key='pull-1').status_code == 200
    present = write(v2, '/sync/rebrickable/parts/apply', body={'plan_id': plan_id}, key='parts-1')
    assert present.status_code == 422 and 'pull plan' in present.text
    _forget_file(pair, plan_id)
    gone = write(v2, '/sync/rebrickable/parts/apply', body={'plan_id': plan_id}, key='parts-2')
    assert gone.status_code == 422 and 'expired' in gone.text
