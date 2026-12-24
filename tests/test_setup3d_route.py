"""Route tests for POST /manage/catalogue with action 'setup3d'."""
import time
from contextlib import closing

from brickwork.core import model_fetch, omr_source
from brickwork.core.connect import connect
from brickwork.store4 import reconcile_job
from brickwork.store4.cli import Paths
from brickwork.web import catalogue_jobs, models_setup
from tests.app4 import app4, client, coll, csrf, pair, world  # noqa: F401


def test_setup3d_success(app4, client, pair, world, monkeypatch):
    app_paths = Paths(pair.parent)
    token = csrf(client)
    calls = []
    monkeypatch.setattr(models_setup, 'show', lambda paths: True)
    monkeypatch.setattr(catalogue_jobs, 'start', lambda paths, kind, **_: calls.append((paths, kind)))
    r = client.post('/manage/catalogue', data={'csrf_token': token, 'action': 'setup3d'})
    assert r.status_code == 302
    assert r.headers['Location'].endswith('/manage/catalogue')
    assert len(calls) == 1 and calls[0][1] == 'setup3d'
    assert catalogue_jobs.read(app_paths) is None


def test_setup3d_show_false(app4, client, pair, world, monkeypatch):
    token = csrf(client)
    calls = []
    monkeypatch.setattr(models_setup, 'show', lambda paths: False)
    monkeypatch.setattr(catalogue_jobs, 'start', lambda paths, kind, **_: calls.append((paths, kind)))
    r = client.post('/manage/catalogue', data={'csrf_token': token, 'action': 'setup3d'})
    assert r.status_code == 409
    assert calls == []


def test_setup3d_read_only(app4, client, pair, world, monkeypatch):
    token = csrf(client)
    calls = []
    monkeypatch.setattr(models_setup, 'show', lambda paths: True)
    monkeypatch.setattr(catalogue_jobs, 'start', lambda paths, kind, **_: calls.append((paths, kind)))
    app4.config['BW_READ_ONLY'] = True
    try:
        r = client.post('/manage/catalogue', data={'csrf_token': token, 'action': 'setup3d'})
        assert r.status_code == 403
    finally:
        app4.config['BW_READ_ONLY'] = False
    assert calls == []


def test_setup3d_wrong_page(app4, client, pair, world, monkeypatch):
    token = csrf(client)
    calls = []
    monkeypatch.setattr(models_setup, 'show', lambda paths: True)
    monkeypatch.setattr(catalogue_jobs, 'start', lambda paths, kind, **_: calls.append((paths, kind)))
    r = client.post('/manage/catalogue-lists', data={'csrf_token': token, 'action': 'setup3d'})
    assert r.status_code == 400
    assert calls == []


def test_setup3d_busy(app4, client, pair, world, monkeypatch):
    token = csrf(client)
    monkeypatch.setattr(models_setup, 'show', lambda paths: True)

    def busy_start(paths, kind, **_):
        raise catalogue_jobs.Busy('a catalogue job is running')

    monkeypatch.setattr(catalogue_jobs, 'start', busy_start)
    r = client.post('/manage/catalogue', data={'csrf_token': token, 'action': 'setup3d'})
    assert r.status_code == 302
    page = client.get('/manage/catalogue', follow_redirects=True)
    assert page.status_code == 200
    assert 'a catalogue job is running' in page.get_data(as_text=True)


def test_setup3d_runs_again_after_a_stopped_job_even_with_nothing_missing(app4, client, pair, world, monkeypatch):
    token = csrf(client)
    calls = []
    monkeypatch.setattr(models_setup, 'show', lambda paths: False)
    monkeypatch.setattr(models_setup, 'can_fetch', lambda: True)
    monkeypatch.setattr(catalogue_jobs, 'read', lambda paths: {'kind': 'setup3d', 'state': 'interrupted'})
    monkeypatch.setattr(catalogue_jobs, 'start', lambda paths, kind, **_: calls.append(kind))
    r = client.post('/manage/catalogue', data={'csrf_token': token, 'action': 'setup3d'})
    assert r.status_code == 302 and calls == ['setup3d']
    monkeypatch.setattr(models_setup, 'can_fetch', lambda: False)
    assert client.post('/manage/catalogue', data={'csrf_token': token, 'action': 'setup3d'}).status_code == 409


def test_the_queued_model_jobs_run_without_a_restart(app4, client, pair, world, monkeypatch):
    """#1738: the catalogue job only queued them, so they waited for the next start of the app."""
    monkeypatch.setattr(models_setup, 'show', lambda paths: True)
    monkeypatch.setattr(models_setup, 'missing', lambda *_: [])
    monkeypatch.setattr(reconcile_job, 'reconcile_due', lambda db: False)
    monkeypatch.setattr(omr_source, 'adapter', lambda: object())
    monkeypatch.setattr(model_fetch, '_run', lambda *_: ('done', 'looked up', None, None))     # no network
    with closing(connect(pair)) as db:
        item_id = db.execute("SELECT id FROM item WHERE kind='set' AND merged_into IS NULL ORDER BY id").fetchone()[0]
    monkeypatch.setattr(model_fetch.models3d, 'collection_sets', lambda *_, **__: {item_id})
    monkeypatch.setenv('BW_EMBEDDED_WORKER', '1')
    r = client.post('/manage/catalogue', data={'csrf_token': csrf(client), 'action': 'setup3d'})
    assert r.status_code == 302
    states = []
    for _ in range(200):
        with closing(connect(pair, read_only=True)) as db:
            states = [row[0] for row in db.execute("SELECT state FROM job WHERE payload LIKE '%omr%'")]
        if states and set(states) == {'done'} and not app4.extensions.get('bw_import_worker_active'):
            break
        time.sleep(0.05)
    assert states and set(states) == {'done'}, states
