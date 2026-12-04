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
    assert [f for f in _flashes(client) if f.startswith('This run was applied on ') and f.endswith(' · see the sync log')]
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


def test_a_finished_site_run_whose_file_is_too_old_says_applied(client, remote, pair, monkeypatch):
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
        with pytest.raises(sync.RunApplied, match='This run was applied on '):
            sync.load_plan(db, run_id, 'run')
        with pytest.raises(sync.PlanExpired) as other:            # only a run is answered from the event, never a plan of that id
            sync.load_plan(db, run_id, 'pull')
        assert type(other.value) is sync.PlanExpired


def test_the_site_apply_route_sends_an_applied_run_to_the_site_page(client, remote, pair, monkeypatch):
    from brickwork.core.sync import run as sync_run
    csrf = token(client)

    def applied(db, run_id):
        raise sync.RunApplied('This run was applied on 2026-12-04 · see the sync log')
    monkeypatch.setattr(sync_run, 'load', applied)
    response = client.post('/workbench/sync/rebrickable/run/' + 'e' * 32 + '/run', data={'csrf_token': csrf})
    assert response.status_code == 302 and response.location.endswith('/workbench/sync/rebrickable')
    assert 'This run was applied on 2026-12-04 · see the sync log' in _flashes(client)
