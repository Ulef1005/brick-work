"""#522 slice 6: Brick Owl placement of lots Brick Work cannot place on pull, and its undo."""
from contextlib import closing
import json
from urllib.parse import parse_qs, urlparse

import pytest

from brickwork.core import errors, sync
from brickwork.core.connect import connect
from brickwork.core.sources import base
from brickwork.core.sync import adapters
from brickwork.core.sync import run as sync_run  # noqa: F401
from tests.api2 import app4, call, coll, v2, validate, wire, world, write  # noqa: F401
from tests.app4 import Coll, make_pair
from tests.sources4 import keyed, unkeyed
from tests.test_bw_sync import EXTRA

LINK = {'wishlist_id': '8101'}


class BrickOwl:
    """Collection lots and one wishlist (8101). `owned` and `wanted` are lists of [lot id, set number, quantity]."""

    def __init__(self):
        self.lots = {'owned': [['1', '1000-1', 2]], 'wanted': [['201', '1000-3', 1]]}
        self.calls, self.fail, self.next_id = [], {}, 500
        self.boids = {n: '9' + n.replace('-', '') for n in ('1000-1', '1000-2', '1000-3', '1000-4', '2070-1')}
        self.batch_entries = {}

    def _number(self, boid):
        return next(n for n, b in self.boids.items() if b == boid)

    def __call__(self, request):
        url = urlparse(request.full_url)
        path = url.path.removeprefix('/v1/')
        form = {k: v[0] for k, v in parse_qs(request.data.decode() if request.data else url.query).items()}
        self.calls.append((path, form))
        if self.fail.get(path):
            reply = self.fail[path].pop(0)
            if reply is not None:
                if isinstance(reply, BaseException):
                    raise reply
                return reply
        if path == 'user/details':
            return {'username': 'synthetic'}
        if path == 'wishlist/lists':
            return [{'wishlist_id': '8101', 'name': 'Winter shelf', 'lot_count': str(len(self.lots['wanted']))}]
        if path in ('collection/lots', 'wishlist/lots'):
            kind = 'owned' if path == 'collection/lots' else 'wanted'
            return [dict(lot_id=i, boid=self.boids.get(n), type='Set', qty=str(q), con='used', full_con=None, price=None, note=None,
                         ids=[] if n is None else [{'id': n.removesuffix('-1') if n.endswith('-1') else n, 'type': 'set_number'}])
                    for i, n, q in self.lots[kind]]
        if path == 'catalog/id_lookup':
            return {'boids': [self.boids[form['id']]] if form['id'] in self.boids else []}
        if path == 'bulk/batch':
            assert request.get_method() == 'POST'
            numbers = [r['params'][0]['id'] for r in json.loads(form['requests'])['requests']]
            return [dict(req_num=i, **self.batch_entries.get(n, dict(code=200, body={'boids': [self.boids[n]] if n in self.boids else []})))
                    for i, n in enumerate(numbers, 1)]
        kind = 'owned' if path.startswith('collection/') else 'wanted'
        action = path.split('/')[1]
        if action == 'create_lot':
            self.next_id += 1
            self.lots[kind].append([str(self.next_id), self._number(form['boid']), 1])
            return {'status': 'Success', 'lot_id': str(self.next_id)}
        lot = next((r for r in self.lots[kind] if r[0] == form['lot_id']), None)
        if lot is None:
            return {'error': {'status': 'Unknown lot'}}
        if action == 'delete_lot':
            self.lots[kind].remove(lot)
        else:
            lot[2] = int(form.get('quantity') or form.get('minimum_quantity'))
        return {'status': 'Success'}

    def held(self, kind, number):
        return sum(q for _, n, q in self.lots[kind] if n == number)

    def paths(self):
        return [p for p, _ in self.calls]


@pytest.fixture
def pair(tmp_path):  # noqa: F811
    return make_pair(tmp_path, rich=True, extra_dump=EXTRA)


@pytest.fixture
def remote(pair, monkeypatch):
    unkeyed(monkeypatch)
    keyed(monkeypatch, 'brickowl')
    monkeypatch.setattr(base, 'transport', lambda r: (_ for _ in ()).throw(AssertionError('network')))
    monkeypatch.setattr(base.time, 'sleep', lambda _: None)
    fake = BrickOwl()
    monkeypatch.setattr(adapters, 'transport', fake)
    return fake


@pytest.fixture
def db(pair, remote):
    with closing(connect(pair)) as connection:
        yield connection


def count(db, table, number):
    column = 'count(*)' if table == 'copy' else 'coalesce(sum(x.quantity), 0)'
    return db.execute(f'SELECT {column} FROM main.{table} x JOIN main.item i ON i.id=x.item_id WHERE i.born_key=? AND x.archived_at IS NULL', (number,)).fetchone()[0]


def have(db, number, copies):
    coll = Coll(db)
    for _ in range(copies):
        coll.add_copy(number)


def rows_by(plan):
    return {(r['kind'], r['remote_no']): r for r in plan['rows']}


def test_unmatched_lot_with_no_placement_writes_nothing(db, remote):
    remote.lots = {'owned': [['1', '8888-1', 2]], 'wanted': []}
    remote.boids['8888-1'] = '988881'
    sync.link(db, 'brickowl', LINK)
    plan = sync.plan_pull(db, 'brickowl')
    assert len(plan['unmatched']) == 1 and plan['rows'] == []
    # unmatched entries are not ticked by default
    assert not plan['unmatched'][0].get('tickable') and plan['unmatched'][0].get('action') is None
    result = sync.apply_pull(db, plan['id'])
    assert result['counts'] == dict(copies=0, stock=0, wishes_added=0, wishes_changed=0)
    assert 'placed' not in result
    assert count(db, 'copy', '8888-1') == 0
    assert db.execute("SELECT count(*) FROM main.copy WHERE archived_at IS NULL").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM main.item_link WHERE provider='brickowl' AND status='manual'").fetchone()[0] == 0
    baseline = json.loads(db.execute("SELECT baseline_json FROM main.sync_state WHERE source='brickowl'").fetchone()[0])
    assert not baseline.get('kept')


def test_placing_unmatched_lot_adds_copy_writes_link_and_matches_next_plans(db, remote):
    remote.lots = {'owned': [['1', '8888-1', 2]], 'wanted': []}
    remote.boids['8888-1'] = '988881'
    item_id = Coll(db).local('set', 'Syn placed set', born_key='8888-2')
    sync.link(db, 'brickowl', LINK)
    plan = sync.plan_pull(db, 'brickowl')
    key = plan['unmatched'][0]['key']
    result = sync.apply_pull(db, plan['id'], placements={key: item_id})
    assert result['counts']['copies'] == 2
    assert count(db, 'copy', '8888-2') == 2
    link_row = db.execute("SELECT item_id, provider, provider_kind, provider_key, status, method, origin FROM main.item_link WHERE item_id=?", (item_id,)).fetchone()
    assert dict(link_row) == dict(item_id=item_id, provider='brickowl', provider_kind='S', provider_key='988881', status='manual', method='user', origin='user')
    # next plan_pull sees the lot as matched to that item, and plan_send does not create a second lot
    next_pull = sync.plan_pull(db, 'brickowl')
    assert not any(u.get('boid') == '988881' for u in next_pull['unmatched'])
    assert next_pull['rows'] == [] and next_pull['summary']['owned']['same'] == 1
    send_plan = sync.plan_send(db, 'brickowl')
    assert send_plan['rows'] == [] and send_plan['unmatched'] == []
    sync.apply_send(db, send_plan['id'])
    assert 'collection/create_lot' not in remote.paths()
    assert len(remote.lots['owned']) == 1


def test_placing_onto_existing_item_same_and_different_counts(db, remote):
    remote.lots = {'owned': [['1', '8888-1', 2], ['2', '8889-1', 3]], 'wanted': []}
    remote.boids.update({'8888-1': '988881', '8889-1': '988891'})
    same_id = Coll(db).item('sets', '1000-2')
    diff_id = Coll(db).item('sets', '1000-4')
    have(db, '1000-2', 2)
    have(db, '1000-4', 1)
    sync.link(db, 'brickowl', LINK)
    plan = sync.plan_pull(db, 'brickowl')
    keys = {e['remote_no']: e['key'] for e in plan['unmatched']}
    result = sync.apply_pull(db, plan['id'], placements={keys['8888-1']: same_id, keys['8889-1']: diff_id})
    # same count links only; different count adds the difference so final count equals lot quantity
    assert count(db, 'copy', '1000-2') == 2
    assert count(db, 'copy', '1000-4') == 3
    assert result['counts']['copies'] == 2
    assert db.execute("SELECT count(*) FROM main.item_link WHERE provider='brickowl' AND provider_kind='S' AND status='manual'").fetchone()[0] == 2


def test_undo_placed_pull_and_receipt_without_placed_key(db, remote):
    remote.lots = {'owned': [['1', '8888-1', 2]], 'wanted': []}
    remote.boids['8888-1'] = '988881'
    item_id = Coll(db).local('set', 'Syn undo set', born_key='8888-2')
    sync.link(db, 'brickowl', LINK)
    plan = sync.plan_pull(db, 'brickowl')
    result = sync.apply_pull(db, plan['id'], placements={plan['unmatched'][0]['key']: item_id})
    assert count(db, 'copy', '8888-2') == 2
    assert db.execute("SELECT count(*) FROM main.item_link WHERE provider='brickowl' AND status='manual'").fetchone()[0] == 1
    sync.undo(db, result['event_id'])
    assert count(db, 'copy', '8888-2') == 0
    assert db.execute("SELECT count(*) FROM main.item_link WHERE provider='brickowl' AND status='manual'").fetchone()[0] == 0
    # a receipt written without the 'placed' key still undoes without error
    remote.lots = {'owned': [['1', '1000-1', 1]], 'wanted': []}
    plain = sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    receipt = json.loads(db.execute('SELECT new_value FROM main.event WHERE id=?', (plain['event_id'],)).fetchone()[0])
    assert 'placed' not in receipt
    sync.undo(db, plain['event_id'])
    assert count(db, 'copy', '1000-1') == 0


def test_placing_non_set_candidate_adds_loose_stock(db, remote):
    remote.lots = {'owned': [['1', '8888-1', 4]], 'wanted': []}
    remote.boids['8888-1'] = '988881'
    # minifigure (like part) is excluded from SETLIKE so it appears as an unmatched candidate; apply_pull calls stock.add_loose without color_id, which minifigure allows
    fig_id = Coll(db).local('minifigure', 'Syn loose figure', born_key='8888-1')
    sync.link(db, 'brickowl', LINK)
    plan = sync.plan_pull(db, 'brickowl')
    entry = plan['unmatched'][0]
    assert entry['candidates'][0]['item_id'] == fig_id and entry['candidates'][0]['kind'] == 'minifigure'
    before = count(db, 'stock', '8888-1')
    result = sync.apply_pull(db, plan['id'], placements={entry['key']: fig_id})
    assert result['counts']['stock'] == 4 and result['counts']['copies'] == 0
    assert result['placed'][0]['kind'] == 'loose'
    assert count(db, 'stock', '8888-1') == before + 4
    assert count(db, 'copy', '8888-1') == 0


def test_invalid_placements_raise_validation_failed_and_write_nothing(db, remote):
    remote.lots = {'owned': [['1', '8888-1', 2]], 'wanted': []}
    remote.boids['8888-1'] = '988881'
    valid_id = Coll(db).local('set', 'Syn valid', born_key='8888-2')
    sync.link(db, 'brickowl', LINK)
    plan = sync.plan_pull(db, 'brickowl')
    key = plan['unmatched'][0]['key']
    for bad in ({key: 999999999}, {'owned:?missing': valid_id}, {key: True}, {key: str(valid_id)}):
        with pytest.raises(errors.ValidationFailed):
            sync.apply_pull(db, plan['id'], placements=bad)
    assert db.execute("SELECT count(*) FROM main.copy WHERE archived_at IS NULL").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM main.stock WHERE archived_at IS NULL").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM main.item_link WHERE provider='brickowl' AND status='manual'").fetchone()[0] == 0


def test_unmatched_without_boid_or_unreadable_raises_validation_failed(db, remote):
    remote.lots = {'owned': [['1', '8888-1', 2], ['2', None, 1]], 'wanted': []}
    item_id = Coll(db).local('set', 'Syn target', born_key='8888-2')
    sync.link(db, 'brickowl', LINK)
    plan = sync.plan_pull(db, 'brickowl')
    no_boid = next(e for e in plan['unmatched'] if e['remote_no'] == '8888-1')
    unreadable = next(e for e in plan['unmatched'] if e.get('unreadable'))
    assert not no_boid.get('boid') and unreadable.get('unreadable')
    for entry in (no_boid, unreadable):
        with pytest.raises(errors.ValidationFailed):
            sync.apply_pull(db, plan['id'], placements={entry['key']: item_id})
    assert db.execute("SELECT count(*) FROM main.copy WHERE archived_at IS NULL").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM main.item_link WHERE provider='brickowl' AND status='manual'").fetchone()[0] == 0
