"""Tests for #894 sync engine fixes from review round #886 (R3-7, R1-1, R1-2, R2-2)."""
import json

from brickwork.core import sync
from brickwork.core.admin import audit
from brickwork.core.sources.base import SourceError, WaitingForBudget
from brickwork.core.sync import adapters, brickowl_lots, brickset_fields, run as sync_run, run_job
from brickwork.core.transaction import transaction
from tests.app4 import Coll, app4, client  # noqa: F401
from tests.conftest import _current_item, _fresh_login_throttle, _pipeline_handlers_restored  # noqa: F401
from tests.test_sync_brickowl_lots_522 import BrickOwl, db, remote as bo_remote  # noqa: F401
from tests.test_sync_brickset_page import choose as bs_choose, connected as bs_connected, remote as bs_remote  # noqa: F401
from tests.test_sync_rebrickable_page import connected, db_of, pair, remote, start, token  # noqa: F401
from tests.test_sync_run_job import _lost_parts_send_unlocked, form_for, three_sends  # noqa: F401


def _rewrite_response(resp, transform):
    """Replace the JSON body of any fake transport reply while keeping its wrapper type."""
    if isinstance(resp, tuple):
        body = resp[-1]
        data = json.loads(body.decode() if isinstance(body, bytes) else body)
        encoded = json.dumps(transform(data))
        return (*resp[:-1], encoded.encode() if isinstance(body, bytes) else encoded)
    if isinstance(resp, (bytes, str)):
        data = json.loads(resp.decode() if isinstance(resp, bytes) else resp)
        encoded = json.dumps(transform(data))
        return encoded.encode() if isinstance(resp, bytes) else encoded
    if isinstance(resp, (list, dict)):
        return transform(resp)
    raw = resp.read()
    data = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
    encoded = json.dumps(transform(data)).encode()

    class _Resp:
        status = getattr(resp, 'status', 200)
        headers = getattr(resp, 'headers', {})

        def read(self):
            return encoded

        def getcode(self):
            return self.status

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    return _Resp()


def test_r1_1_undo_keeps_send_baseline_and_next_run_shows_gone(three_sends, client):  # noqa: F811
    pair_, run_id, keys = three_sends
    with db_of(pair_) as db_:
        _, plans = sync_run.load(db_, run_id)
        new_there = next(r for r in plans['send']['rows'] if r['state'] == 'add' and r['kind'] == 'owned')
        item_id, row_key = new_there['item_id'], new_there['key']
        sent_rows = {r['item_id']: r for r in plans['send']['rows'] if r['key'] in keys}
        run_job.queue(db_, run_id, form_for(db_, run_id))
        run_job.drain(db_)
        run = sync_run.load(db_, run_id)[0]
        sync_run.undo_run(db_, run['applied']['events'][0])
        baseline = sync._setting(db_, 'rebrickable', 'baseline')
        for sent_id, row in sent_rows.items():
            assert baseline['remote']['owned'][str(sent_id)] == row['send']
            assert baseline['here']['owned'][str(sent_id)] == row['here']
        db_.execute("UPDATE main.copy SET archived_at='2026-11-01T00:00:00.000Z' WHERE item_id=?", (item_id,))
        db_.commit()
    next_run_id = start(client, token(client))
    with db_of(pair_) as db_:
        next_run, next_plans = sync_run.load(db_, next_run_id)
        row = next(r for r in sync_run.rows(db_, next_run, next_plans) if r['key'] == row_key)
        assert row['state'] == 'gone' and row['default'] is None


def test_r1_1_old_receipt_without_baseline_changed_restores_wholesale(client, remote, pair):  # noqa: F811
    connected(client, pair)
    before = {'remote': {'owned': {'10': 1}, 'wanted': {}}, 'here': {'owned': {'10': 1}, 'wanted': {}}}
    old_receipt = dict(
        plan='oldplan', source='rebrickable',
        copies=[], stock=[], wishes=[], pending=[],
        flag=None, flag_created=None, baseline_before=before,
        stock_flags=[], guards={}, jobs=[], synced={}, removed=[],
    )
    with db_of(pair) as db_:
        with transaction(db_):
            sync._put(db_, 'rebrickable', 'baseline', {'remote': {'owned': {'10': 2, '999999': 42}}, 'here': {'owned': {'10': 2, '999999': 42}}})
            audit(db_, 'sync:oldplan', 'receipt', None, old_receipt)
            event_id = db_.execute('SELECT last_insert_rowid()').fetchone()[0]
        sync_run.undo_run(db_, event_id)
        assert sync._setting(db_, 'rebrickable', 'baseline') == before


def test_r1_1_undo_leaves_later_keep_and_restores_pull_entries(client, remote, pair):  # noqa: F811
    csrf = connected(client, pair)
    run_id = start(client, csrf)
    with db_of(pair) as db_:
        _, plans = sync_run.load(db_, run_id)
        res = sync.apply_pull(db_, plans['pull']['id'])
        event_id = res['event_id']
        row = db_.execute('SELECT new_value FROM main.event WHERE id=?', (event_id,)).fetchone()
        receipt = json.loads(row['new_value'])
        assert 'baseline_changed' in receipt
        with transaction(db_):
            baseline = sync._setting(db_, 'rebrickable', 'baseline')
            baseline.setdefault('kept', {}).setdefault('owned', {})['888888'] = [1, 2]
            sync._put(db_, 'rebrickable', 'baseline', baseline)
        sync_run.undo_run(db_, event_id)
        after_undo = sync._setting(db_, 'rebrickable', 'baseline')
        assert after_undo['kept']['owned']['888888'] == [1, 2]
        assert not after_undo.get('remote') and not after_undo.get('here')


def test_r1_2_failed_sends_set_partial_and_job_error_and_zero_count(three_sends, remote):  # noqa: F811
    pair_, run_id, keys = three_sends
    remote.fail_sets = True
    with db_of(pair_) as db_:
        job_id = run_job.queue(db_, run_id, form_for(db_, run_id))
        run_job.drain(db_)
        run = sync_run.load(db_, run_id)[0]
        assert run['stages']['send']['status'] == 'partial'
        assert run['stages']['send']['counts'] == {'failed': len(keys)}
        job = db_.execute('SELECT state, error FROM job WHERE id=?', (job_id,)).fetchone()
        assert tuple(job) == ('done', 'Some changes were not made; see the result')
        step = db_.execute("SELECT name, state, count, total FROM job_step WHERE job_id=? AND name='send'", (job_id,)).fetchone()
        assert tuple(step) == ('send', 'done', 0, len(keys))
        remote.fail_sets = False
        retried = sync_run.retry_send(db_, run_id)
        assert retried['stages']['send']['status'] == 'done'
        job = db_.execute('SELECT state, error FROM job WHERE id=?', (job_id,)).fetchone()
        assert tuple(job) == ('done', None)
        step = db_.execute("SELECT name, state, count, total FROM job_step WHERE job_id=? AND name='send'", (job_id,)).fetchone()
        assert tuple(step) == ('send', 'done', len(keys), len(keys))


def test_r1_2_partial_send_counts_only_succeeded_rows(three_sends, monkeypatch):  # noqa: F811
    pair_, run_id, keys = three_sends
    real = adapters.RebrickableUser.send
    state = {'n': 0, 'fail': True}

    def flaky(self, row, link, st):
        state['n'] += 1
        if state['fail'] and state['n'] > 1:
            raise SourceError('down')
        return real(self, row, link, st)

    monkeypatch.setattr(adapters.RebrickableUser, 'send', flaky)
    with db_of(pair_) as db_:
        job_id = run_job.queue(db_, run_id, form_for(db_, run_id))
        run_job.drain(db_)
        run = sync_run.load(db_, run_id)[0]
        assert run['stages']['send']['status'] == 'partial'
        assert run['stages']['send']['counts'].get('failed') == len(keys) - 1
        job = db_.execute('SELECT state, error FROM job WHERE id=?', (job_id,)).fetchone()
        assert tuple(job) == ('done', 'Some changes were not made; see the result')
        step = db_.execute("SELECT name, state, count, total FROM job_step WHERE job_id=? AND name='send'", (job_id,)).fetchone()
        assert tuple(step) == ('send', 'done', 1, len(keys))
        state['fail'] = False
        retried = sync_run.retry_send(db_, run_id)
        assert retried['stages']['send']['status'] == 'done'
        job = db_.execute('SELECT state, error FROM job WHERE id=?', (job_id,)).fetchone()
        assert tuple(job) == ('done', None)
        step = db_.execute("SELECT name, state, count, total FROM job_step WHERE job_id=? AND name='send'", (job_id,)).fetchone()
        assert tuple(step) == ('send', 'done', len(keys), len(keys))


def test_r1_2_a_retry_that_still_fails_counts_what_went_out(three_sends, remote, monkeypatch):  # noqa: F811
    pair_, run_id, keys = three_sends
    remote.fail_sets = True
    with db_of(pair_) as db_:
        job_id = run_job.queue(db_, run_id, form_for(db_, run_id))
        run_job.drain(db_)
        remote.fail_sets = False
        real = adapters.RebrickableUser.send
        state = {'n': 0}

        def one_then_down(self, row, link, st):
            state['n'] += 1
            if state['n'] > 1:
                raise SourceError('down')
            return real(self, row, link, st)

        monkeypatch.setattr(adapters.RebrickableUser, 'send', one_then_down)
        retried = sync_run.retry_send(db_, run_id)
        assert retried['stages']['send']['status'] == 'partial'
        job = db_.execute('SELECT state, error FROM job WHERE id=?', (job_id,)).fetchone()
        assert tuple(job) == ('done', 'Some changes were not made; see the result')
        step = db_.execute("SELECT count, total FROM job_step WHERE job_id=? AND name='send'", (job_id,)).fetchone()
        assert tuple(step) == (1, len(keys))


def test_r1_2_a_retry_that_pauses_is_partial_not_done(three_sends, remote, monkeypatch):  # noqa: F811
    pair_, run_id, keys = three_sends
    remote.fail_sets = True
    with db_of(pair_) as db_:
        job_id = run_job.queue(db_, run_id, form_for(db_, run_id))
        run_job.drain(db_)
        remote.fail_sets = False

        def budget_spent(self, row, link, st):
            raise WaitingForBudget('rebrickable', None)

        monkeypatch.setattr(adapters.RebrickableUser, 'send', budget_spent)
        retried = sync_run.retry_send(db_, run_id)
        assert retried['stages']['send']['status'] == 'partial'      # a paused row did not go out: the send is not done (#894)
        assert retried['stages']['send']['counts'].get('paused')
        step = db_.execute("SELECT count FROM job_step WHERE job_id=? AND name='send'", (job_id,)).fetchone()
        assert step[0] == 0


def test_r2_2_brickowl_500_not_stored_as_miss_and_next_plan_retries(db, bo_remote, monkeypatch):  # noqa: F811
    fig = Coll(db).local('minifigure', 'Syn figure', born_key='sw0001')
    Coll(db).add_stock('minifigure', fig, quantity=1)
    orig = BrickOwl.__call__
    mode, batch_calls = {'kind': '500'}, []

    def patched(self, request):
        resp = orig(self, request)
        url = getattr(request, 'full_url', None) or getattr(request, 'url', None) or str(request)
        if 'collection/lots' in url:
            return _rewrite_response(resp, lambda _: [{'type': 'Minifigure', 'boid': 'BO-FIG-1', 'lot_id': '101', 'qty': 2}])
        if 'bulk/batch' in url:
            batch_calls.append(url)
            if mode['kind'] == '500':
                return _rewrite_response(resp, lambda items: [{'code': 500, 'req_num': i + 1} for i in range(len(items))])
            return _rewrite_response(resp, lambda items: [{'code': 200, 'req_num': i + 1, 'body': {'boids': ['BO-FIG-1']}} for i in range(len(items))])
        return resp

    monkeypatch.setattr(BrickOwl, '__call__', patched)
    plan1 = brickowl_lots.plan(db)
    assert plan1 is not None and plan1['stopped'] is True
    assert db.execute("SELECT count(*) FROM main.source_record WHERE source='brickowl' AND kind='figure_miss'").fetchone()[0] == 0
    assert len(batch_calls) == 1

    mode['kind'] = 'ok'
    plan2 = brickowl_lots.plan(db)
    assert len(batch_calls) == 2
    assert plan2 is not None and plan2['stopped'] is False
    assert any(r['item_id'] == fig and r['state'] == 'add' for r in plan2['rows'])
    link = db.execute("SELECT provider_key FROM main.item_link WHERE item_id=? AND provider='brickowl' AND provider_kind='M'", (fig,)).fetchone()
    assert link is not None and link[0] == 'BO-FIG-1'


def test_r2_2_brickowl_200_empty_boids_stored_as_miss(db, bo_remote, monkeypatch):  # noqa: F811
    fig = Coll(db).local('minifigure', 'Unknown figure', born_key='sw9999')
    Coll(db).add_stock('minifigure', fig, quantity=1)
    orig = BrickOwl.__call__

    def patched(self, request):
        resp = orig(self, request)
        url = getattr(request, 'full_url', None) or getattr(request, 'url', None) or str(request)
        if 'collection/lots' in url:
            return _rewrite_response(resp, lambda _: [{'type': 'Minifigure', 'boid': 'BO-FIG-2', 'lot_id': '102', 'qty': 2}])
        if 'bulk/batch' in url:
            return _rewrite_response(resp, lambda items: [{'code': 200, 'req_num': i + 1, 'body': {'boids': []}} for i in range(len(items))])
        return resp

    monkeypatch.setattr(BrickOwl, '__call__', patched)
    plan = brickowl_lots.plan(db)
    assert plan is not None and plan['stopped'] is False
    misses = db.execute("SELECT key, status FROM main.source_record WHERE source='brickowl' AND kind='figure_miss'").fetchall()
    assert [tuple(r) for r in misses] == [('sw9999', 'missed')]


def test_r3_7_brickset_unticked_qty_honoured_without_explicit_presence(client, bs_remote, pair):  # noqa: F811
    csrf = bs_connected(client, pair)
    bs_remote.owned['2070-1'] = (1003, 1)
    with db_of(pair) as db_:
        have = db_.execute(
            "SELECT count(*) FROM main.copy c JOIN main.item i ON i.id=c.item_id WHERE i.born_key='2070-1' AND c.archived_at IS NULL"
        ).fetchone()[0]
        for _ in range(max(0, 3 - have)):
            Coll(db_).add_copy('2070-1')
    bs_choose(client, csrf, start='0', fields_posted='1', field=['owned', 'wanted', 'qty_owned', 'qty_wanted'], sets_dir='both')
    with db_of(pair) as db_:
        default_send = sync.plan_send(db_, 'brickset')
        assert [r for r in default_send['rows'] if r['number'] == '2070-1' and r['send'] == 3]
    bs_choose(client, csrf, start='0', fields_posted='1', field=['owned', 'wanted'], sets_dir='both')
    with db_of(pair) as db_:
        assert 'owned' in brickset_fields.presence(brickset_fields.choices(db_))
        send_plan = sync.plan_send(db_, 'brickset')
        assert not [r for r in send_plan['rows'] if r['number'] == '2070-1']
        pull_plan = sync.plan_pull(db_, 'brickset')
        assert not [r for r in pull_plan['rows'] if r['number'] == '2070-1']
        explicit_send = sync.plan_send(db_, 'brickset', presence=())
        assert [r for r in explicit_send['rows'] if r['number'] == '2070-1' and r['send'] == 3]
        bs_remote.owned.pop('2070-1', None)
        presence_only = sync.plan_send(db_, 'brickset')
        assert [r for r in presence_only['rows'] if r['number'] == '2070-1' and r['send'] == 1]
