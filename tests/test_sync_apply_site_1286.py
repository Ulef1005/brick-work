"""#1286: apply and send-apply refuse another site's plan as its page does, and a pull result without counts still answers with a note.
Invented data, no network (the fake Rebrickable of test_bw_sync_ui)."""
from brickwork.core import sync
from tests.app4 import Coll, app4, client, table_digest  # noqa: F401 (fixtures)
from tests.test_bw_sync import PASSWORD
from tests.test_bw_sync_ui import count, pair, remote, token  # noqa: F401 (fixtures)


def rebrickable_plan(client, csrf):
    client.post('/manage/sync/rebrickable/connect', data={'csrf_token': csrf, 'username': 'synthetic-user', 'password': PASSWORD})
    response = client.post('/manage/sync/rebrickable/link', data={'csrf_token': csrf, 'owned': ['1', '2'], 'wishlist': '9', 'send_to': '1',
                                                                  'wish_list': 'default'})
    return response.location.rstrip('/').rsplit('/', 1)[-1]


def test_another_sites_plan_is_refused_on_apply_and_send_apply_and_nothing_is_written(client, remote, pair):
    csrf = token(client)
    plan_id = rebrickable_plan(client, csrf)
    before = count(pair, '1000-1')
    for action in ('apply', 'send_apply'):
        refused = client.post(f'/manage/sync/brickset/{action}', data={'csrf_token': csrf, 'plan_id': plan_id, 'tick': ['owned:1']})
        assert refused.status_code == 404, action
    assert count(pair, '1000-1') == before
    assert client.get(f'/manage/sync/brickset/plan/{plan_id}').status_code == 404              # as the plan page answers it


def test_a_pull_result_without_counts_answers_with_a_note_not_a_server_error(client, remote, pair, monkeypatch):
    csrf = token(client)
    plan_id = rebrickable_plan(client, csrf)
    monkeypatch.setattr(sync, 'apply_pull', lambda db, plan, ticks, **kwargs: {'event_id': 7})
    answer = client.post('/manage/sync/rebrickable/apply', data={'csrf_token': csrf, 'plan_id': plan_id})
    assert answer.status_code == 302 and 'pulled=7' in answer.location
    with client.session_transaction() as session:
        assert ('success', 'Pulled · 0 copies and 0 wishes added here.') in session.get('_flashes', [])
    monkeypatch.setattr(sync, 'apply_pull', lambda db, plan, ticks, **kwargs: {})
    answer = client.post('/manage/sync/rebrickable/apply', data={'csrf_token': csrf, 'plan_id': plan_id})
    assert answer.status_code == 302 and 'pulled' not in answer.location


def test_an_applied_pull_past_its_time_still_answers_already_pulled_and_only_on_its_own_site(client, remote, pair):
    from contextlib import closing
    from datetime import timedelta
    from brickwork.core.connect import connect
    csrf = token(client)
    plan_id = rebrickable_plan(client, csrf)
    first = client.post('/manage/sync/rebrickable/apply', data={'csrf_token': csrf, 'plan_id': plan_id, 'tick': []})
    assert first.status_code == 302 and 'pulled=' in first.location
    event = first.location.rsplit('pulled=', 1)[1]
    with closing(connect(pair)) as db:                                    # the plan passes its time, as in test_bw_sync's #1205 tests
        old = (sync.now() - sync.PLAN_TTL - timedelta(days=2)).isoformat()
        stale = sync.load_plan(db, plan_id)
        stale['created_at'] = old
        sync._store_plan(db, stale)
        try:
            sync.load_plan(db, plan_id)
            raise AssertionError('the plan should read as expired')
        except sync.PlanExpired:
            pass
    again = client.post('/manage/sync/rebrickable/apply', data={'csrf_token': csrf, 'plan_id': plan_id, 'tick': []})
    assert again.status_code == 302 and again.location.endswith('pulled=' + event)
    with client.session_transaction() as session:
        assert ('info', 'This plan was already pulled; nothing was added again.') in session.get('_flashes', [])
    for action in ('apply', 'send_apply'):
        assert client.post(f'/manage/sync/brickset/{action}', data={'csrf_token': csrf, 'plan_id': plan_id}).status_code == 404, action
