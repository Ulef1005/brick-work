"""#1251: a run whose file is gone or too old answers that it was applied when it finished (its run audit event is the marker), and
expired when it did not. Invented data, no network."""
import json

import pytest

from brickwork.core import sync
from brickwork.core.admin import audit
from brickwork.core.sync import _root
from brickwork.core.transaction import transaction
from tests.app4 import app4, client, pair  # noqa: F401
from tests.test_sync_bricklink_page import (  # noqa: F401
    BASE, db_of, import_existing, remote, set_keys, soup, start_run, token,
)


def _flashes(client):
    with client.session_transaction() as session:
        return [text for _, text in session.get('_flashes', [])]


def test_a_repeated_apply_of_a_finished_bricklink_run_whose_file_is_gone_says_applied(client, remote, pair, monkeypatch):
    set_keys(monkeypatch)
    csrf = token(client)
    run_id = start_run(client, csrf)
    client.get(f'{BASE}/run/{run_id}/pick')
    applied = client.post(f'{BASE}/run/{run_id}/run', data={'csrf_token': csrf, 'order:1001': 'pull'})
    assert applied.location.endswith(f'/run/{run_id}/result')
    with db_of(pair) as db:
        (_root(db) / (run_id + '.json')).unlink()
        events = db.execute('SELECT count(*) FROM main.event').fetchone()[0]
    again = client.post(f'{BASE}/run/{run_id}/run', data={'csrf_token': csrf, 'order:1001': 'pull'})
    assert again.status_code == 302 and again.location.endswith(BASE)
    assert [f for f in _flashes(client) if f.startswith('This run already ran on ') and f.endswith(' · start a new one to sync again')]
    with db_of(pair) as db:
        assert db.execute('SELECT count(*) FROM main.event').fetchone()[0] == events


def test_a_run_that_never_finished_still_answers_expired(client, remote, pair, monkeypatch):
    set_keys(monkeypatch)
    csrf = token(client)
    run_id = start_run(client, csrf)
    with db_of(pair) as db:
        (_root(db) / (run_id + '.json')).unlink()
        with pytest.raises(sync.PlanExpired) as gone:
            sync.load_plan(db, run_id, 'run')
        assert type(gone.value) is sync.PlanExpired


def test_a_finished_run_whose_file_is_too_old_says_it_ran(client, remote, pair, monkeypatch):
    # any site: the marker is the run event `sync:<source>` field `run` that `run.py` and `bricklink_run.py` write when a run finishes
    set_keys(monkeypatch)
    csrf = token(client)
    run_id = start_run(client, csrf)
    with db_of(pair) as db:
        path = _root(db) / (run_id + '.json')
        plan = json.loads(path.read_text())
        plan['created_at'] = '2020-01-01T00:00:00+00:00'
        path.write_text(json.dumps(plan))
        with transaction(db):
            audit(db, 'sync:rebrickable', 'run', None, dict(run=run_id, events=[]), via='app')
        with pytest.raises(sync.RunApplied, match='This run already ran on '):
            sync.load_plan(db, run_id, 'run')
        with pytest.raises(sync.PlanExpired) as other:            # only a run is answered from the event, never a plan of that id
            sync.load_plan(db, run_id, 'pull')
        assert type(other.value) is sync.PlanExpired


def test_the_site_apply_route_sends_an_applied_run_to_the_site_page(client, remote, pair, monkeypatch):
    from brickwork.core.sync import run as sync_run
    csrf = token(client)

    def applied(db, run_id):
        raise sync.RunApplied('This run already ran on 2026-12-04 · start a new one to sync again', 'rebrickable')
    monkeypatch.setattr(sync_run, 'load', applied)
    response = client.post('/workbench/sync/rebrickable/run/' + 'e' * 32 + '/run', data={'csrf_token': csrf})
    assert response.status_code == 302 and response.location.endswith('/workbench/sync/rebrickable')
    assert 'This run already ran on 2026-12-04 · start a new one to sync again' in _flashes(client)


def test_a_bricklink_run_id_whose_file_is_gone_opens_nothing_on_another_site(client, remote, pair, monkeypatch):
    set_keys(monkeypatch)
    csrf = token(client)
    run_id = start_run(client, csrf)
    client.get(f'{BASE}/run/{run_id}/pick')
    client.post(f'{BASE}/run/{run_id}/run', data={'csrf_token': csrf, 'order:1001': 'pull'})
    with db_of(pair) as db:
        (_root(db) / (run_id + '.json')).unlink()
    assert client.post(f'/workbench/sync/rebrickable/run/{run_id}/run', data={'csrf_token': csrf}).status_code == 404


def test_another_sites_run_whose_file_is_gone_opens_nothing_on_any_route(client, remote, pair, monkeypatch):
    set_keys(monkeypatch)
    csrf = token(client)
    rebrickable_run, bricklink_id = 'f' * 32, start_run(client, csrf)
    client.get(f'{BASE}/run/{bricklink_id}/pick')
    client.post(f'{BASE}/run/{bricklink_id}/run', data={'csrf_token': csrf, 'order:1001': 'pull'})
    with db_of(pair) as db:
        (_root(db) / (bricklink_id + '.json')).unlink()
        with transaction(db):
            audit(db, 'sync:rebrickable', 'run', None, dict(run=rebrickable_run, events=[]), via='app')
    for url in (f'{BASE}/run/{rebrickable_run}/pick', f'{BASE}/run/{rebrickable_run}/run'):
        assert client.post(url, data={'csrf_token': csrf, 'item': ['1001']}).status_code == 404
    assert client.get(f'{BASE}/run/{rebrickable_run}/preview').status_code == 404
    assert client.get(f'/workbench/sync/rebrickable/run/{bricklink_id}/preview').status_code == 404
    assert client.post(f'/workbench/sync/rebrickable/run/{bricklink_id}/run', data={'csrf_token': csrf}).status_code == 404


def test_a_lookup_the_database_cannot_answer_says_expired(pair):
    import sqlite3

    class Broken:
        def execute(self, *args):
            raise sqlite3.OperationalError('database is locked')
    assert type(sync._expired(Broken(), 'e' * 32, 'run')) is sync.PlanExpired
