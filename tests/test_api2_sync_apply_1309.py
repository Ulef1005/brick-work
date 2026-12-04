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
    assert other.status_code in (404, 422) and 'another source' in other.text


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
