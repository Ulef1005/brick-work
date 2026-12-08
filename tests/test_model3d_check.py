"""#1099 slice 6, part A: `unchecked_sets` and `batch_summary` queries."""
import json
import re

from bs4 import BeautifulSoup
import pytest

from brickwork.core import add, model_fetch, models3d, omr_source, pipeline
from brickwork.core.transaction import transaction
from tests.app4 import Coll, app4, client, coll, csrf, pair  # noqa: F401
from tests.model3d_helpers import add_model


@pytest.fixture(autouse=True)
def no_adapter(monkeypatch):
    monkeypatch.delenv('BW_OMR_FETCH', raising=False)
    monkeypatch.setattr(omr_source, 'ADAPTER', None)


@pytest.fixture
def db(coll):
    return coll.db


def test_unchecked_sets_includes_no_row_and_none_only(coll, db):
    coll.add_copy('1000-1')
    coll.add_copy('1000-2')
    s_none = coll.item('sets', '1000-1')
    s_empty = coll.item('sets', '1000-2')
    with transaction(db):
        add_model(db, s_none, state='none')
    assert models3d.unchecked_sets(db) == sorted([s_none, s_empty])


@pytest.mark.parametrize('state', ['found', 'pending', 'ready', 'failed'])
def test_unchecked_sets_excludes_model_states(coll, db, tmp_path, state):
    coll.add_copy('1000-1')
    coll.add_copy('1000-2')
    s_unchecked = coll.item('sets', '1000-1')
    s_checked = coll.item('sets', '1000-2')
    with transaction(db):
        add_model(db, s_checked, state=state, tmp_path=tmp_path)
    assert models3d.unchecked_sets(db) == [s_unchecked]


def test_unchecked_sets_excludes_archived_and_parts(coll, db):
    coll.add_copy('1000-1')
    coll.add_copy('1000-2')
    s_active = coll.item('sets', '1000-1')
    s_archived = coll.item('sets', '1000-2')
    with transaction(db):
        db.execute("UPDATE main.copy SET archived_at='2026-01-01T00:00:00.000Z' WHERE item_id=?", (s_archived,))
    proposal = add.resolve(db, [{'kind': 'part', 'number': '3001', 'color_id': coll.colour('4'), 'quantity': 2}], 'loose')
    edits = add.validate_edits(db, proposal['items'], [{}])
    add.confirm(db, edits, batch='b-part', via='app')
    result = models3d.unchecked_sets(db)
    assert result == [s_active]
    assert s_archived not in result
    assert coll.item('parts', '3001') not in result


def test_batch_summary_counts_found_models_and_sets(db, tmp_path):
    c = Coll(db)
    for number in ('1000-1', '1000-2', '2070-1'):
        c.add_copy(number)
    s1, s2, s3 = (c.item('sets', number) for number in ('1000-1', '1000-2', '2070-1'))
    outside = c.local('set', 'Outside batch set')
    batch = pipeline.new_batch('models-check')
    with transaction(db):
        for item_id in (s1, s2, s3):
            pipeline.Pipeline(db).queue_steps(item_id, ['omr'], via='app', batch=batch)
        add_model(db, s1, state='found', position=0)
        add_model(db, s1, state='found', position=1)
        add_model(db, s2, state='found', position=0)
        add_model(db, s3, state='ready', tmp_path=tmp_path)
        add_model(db, outside, state='found', position=0)
    assert models3d.batch_summary(db, batch) == {'models': 3, 'sets': 2}
    assert models3d.batch_summary(db, 'models-check-unknown') == {'models': 0, 'sets': 0}


def test_check_sets_without_adapter_returns_empty(coll, db):
    coll.add_copy('1000-1')
    batch, jobs = model_fetch.check_sets(db, via='app')
    assert batch.startswith('models-check-')
    assert jobs == []
    assert db.execute('SELECT count(*) FROM main.job').fetchone()[0] == 0


def test_check_sets_queues_unchecked_sets_only(coll, db, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    coll.add_copy('1000-2')
    s_found = coll.item('sets', '1000-1')
    s_empty = coll.item('sets', '1000-2')
    with transaction(db):
        add_model(db, s_found, state='found')

    batch, jobs = model_fetch.check_sets(db, via='app')
    assert batch.startswith('models-check-')
    assert len(jobs) == 1
    rows = db.execute('SELECT id, item_id, payload FROM main.job ORDER BY id').fetchall()
    assert len(rows) == 1
    assert rows[0]['id'] == jobs[0]
    assert rows[0]['item_id'] == s_empty
    payload = json.loads(rows[0]['payload'])
    assert payload['download'] is False
    assert payload['batch'] == batch
    assert db.execute('SELECT count(*) FROM main.job WHERE item_id=?', (s_found,)).fetchone()[0] == 0


def test_download_found_queues_sets_with_found_models(coll, db, tmp_path, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    coll.add_copy('1000-2')
    s_found = coll.item('sets', '1000-1')
    s_ready = coll.item('sets', '1000-2')
    batch = pipeline.new_batch('models-check')
    with transaction(db):
        for item_id in (s_found, s_ready):
            job_id = pipeline.Pipeline(db).queue_steps(item_id, ['omr'], via='app', batch=batch)
            db.execute("UPDATE main.job SET state='done' WHERE id=?", (job_id,))
        add_model(db, s_found, state='found', position=0)
        add_model(db, s_found, state='found', position=1)
        add_model(db, s_ready, state='ready', tmp_path=tmp_path)

    new_batch, jobs = model_fetch.download_found(db, batch, via='app')
    assert new_batch.startswith('models-download-')
    assert len(jobs) == 1
    row = db.execute('SELECT id, item_id, payload FROM main.job WHERE id=?', (jobs[0],)).fetchone()
    assert row['item_id'] == s_found
    payload = json.loads(row['payload'])
    assert payload['download'] is True
    assert payload['batch'] == new_batch
    assert db.execute("SELECT count(*) FROM main.job WHERE item_id=? AND state!='done'", (s_ready,)).fetchone()[0] == 0

    empty_batch, empty_jobs = model_fetch.download_found(db, 'models-check-unknown', via='app')
    assert empty_batch.startswith('models-download-')
    assert empty_jobs == []


def test_hub_check_models_queues_unchecked_sets(client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    coll.add_copy('1000-2')
    coll.add_copy('2070-1')
    s1, s2, s_found = coll.item('sets', '1000-1'), coll.item('sets', '1000-2'), coll.item('sets', '2070-1')
    with transaction(coll.db):
        add_model(coll.db, s_found, state='found')
    client.get('/manage/tools')
    with client.session_transaction() as session:
        token = session['bw_add_csrf']
    response = client.post('/manage/hub', data={'csrf_token': token, 'action': 'check_models'})
    assert response.status_code in (302, 303)
    rows = coll.db.execute('SELECT item_id, kind, state, payload FROM main.job ORDER BY id').fetchall()
    assert len(rows) == 2
    assert {r['item_id'] for r in rows} == {s1, s2}
    assert all(r['kind'] == 'item' and r['state'] == 'queued' for r in rows)
    batches = {json.loads(r['payload'])['batch'] for r in rows}
    assert len(batches) == 1 and next(iter(batches)).startswith('models-check-')


def test_hub_check_models_without_adapter_flashes_and_queues_nothing(client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', None)
    coll.add_copy('1000-1')
    response = client.post('/manage/hub', data={'csrf_token': csrf(client), 'action': 'check_models'}, follow_redirects=True)
    assert response.status_code == 200
    assert 'No 3D model source is set up' in response.get_data(as_text=True)
    assert coll.db.execute('SELECT count(*) FROM main.job').fetchone()[0] == 0


def test_hub_check_models_read_only_returns_403(app4, client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    token = csrf(client)
    app4.config['BW_READ_ONLY'] = True
    try:
        response = client.post('/manage/hub', data={'csrf_token': token, 'action': 'check_models'})
    finally:
        app4.config['BW_READ_ONLY'] = False
    assert response.status_code == 403
    assert coll.db.execute('SELECT count(*) FROM main.job').fetchone()[0] == 0


def test_hub_check_models_without_csrf_is_refused(client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    client.get('/manage/tools')
    response = client.post('/manage/hub', data={'action': 'check_models'})
    assert response.status_code == 400
    assert b'Invalid CSRF token' in response.data
    assert coll.db.execute('SELECT count(*) FROM main.job').fetchone()[0] == 0


def test_jobs_download_models_queues_found_sets(client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    coll.add_copy('1000-2')
    s_found, s_empty = coll.item('sets', '1000-1'), coll.item('sets', '1000-2')
    batch = pipeline.new_batch('models-check')
    with transaction(coll.db):
        for item_id in (s_found, s_empty):
            job_id = pipeline.Pipeline(coll.db).queue_steps(item_id, ['omr'], via='app', batch=batch)
            coll.db.execute("UPDATE main.job SET state='done' WHERE id=?", (job_id,))
        add_model(coll.db, s_found, state='found')
    response = client.post('/manage/jobs', data={'csrf_token': csrf(client), 'action': 'download_models', 'batch': batch})
    assert response.status_code in (302, 303)
    rows = coll.db.execute("SELECT item_id, payload FROM main.job WHERE state='queued'").fetchall()
    assert len(rows) == 1 and rows[0]['item_id'] == s_found
    payload = json.loads(rows[0]['payload'])
    assert payload['download'] is True
    assert payload['batch'].startswith('models-download-')


def test_jobs_download_models_without_found_rows_flashes(client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    s1 = coll.item('sets', '1000-1')
    batch = pipeline.new_batch('models-check')
    with transaction(coll.db):
        job_id = pipeline.Pipeline(coll.db).queue_steps(s1, ['omr'], via='app', batch=batch)
        coll.db.execute("UPDATE main.job SET state='done' WHERE id=?", (job_id,))
    response = client.post('/manage/jobs', data={'csrf_token': csrf(client), 'action': 'download_models', 'batch': batch}, follow_redirects=True)
    assert response.status_code == 200
    assert 'No models to download' in response.get_data(as_text=True)
    assert coll.db.execute("SELECT count(*) FROM main.job WHERE state!='done'").fetchone()[0] == 0


def test_jobs_page_shows_found_models_summary_and_download_form(client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    s1 = coll.item('sets', '1000-1')
    batch = pipeline.new_batch('models-check')
    with transaction(coll.db):
        job_id = pipeline.Pipeline(coll.db).queue_steps(s1, ['omr'], via='app', batch=batch)
        coll.db.execute("UPDATE main.job SET state='done' WHERE id=?", (job_id,))
        add_model(coll.db, s1, state='found')
    response = client.get('/manage/jobs')
    assert response.status_code == 200
    soup = BeautifulSoup(response.data, 'html.parser')
    assert '1 model found for 1 set' in ' '.join(soup.get_text(' ').split())
    assert soup.select_one('form [value="download_models"]')


def test_jobs_page_shows_no_new_models_found_without_download_form(client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    s1 = coll.item('sets', '1000-1')
    batch = pipeline.new_batch('models-check')
    with transaction(coll.db):
        job_id = pipeline.Pipeline(coll.db).queue_steps(s1, ['omr'], via='app', batch=batch)
        coll.db.execute("UPDATE main.job SET state='done' WHERE id=?", (job_id,))
    response = client.get('/manage/jobs')
    assert response.status_code == 200
    soup = BeautifulSoup(response.data, 'html.parser')
    assert 'No new models found' in ' '.join(soup.get_text(' ').split())
    assert not soup.select_one('form [value="download_models"]')


def test_hub_get_shows_unchecked_count_and_check_models_form(client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    coll.add_copy('1000-2')
    coll.add_copy('2070-1')
    with transaction(coll.db):
        add_model(coll.db, coll.item('sets', '2070-1'), state='found')
    response = client.get('/manage/tools')
    assert response.status_code == 200
    soup = BeautifulSoup(response.data, 'html.parser')
    text = ' '.join(soup.get_text(' ').split())
    assert re.search(r'(?:\b2\b(?:\s+\w+){0,3}\s+without a 3D model|without a 3D model[:\s(]+\b2\b)', text)
    assert soup.select_one('form [value="check_models"]')
    assert soup.select_one('form [value="check_models"]').find_parent('form')['action'] == '/manage/hub'   # `/manage/tools` takes no POST of its own


def test_download_found_without_a_batch_takes_every_collection_set(coll, db, tmp_path, monkeypatch):
    coll.add_copy('1000-1')
    held = models3d.collection_sets(db)
    assert held
    with transaction(db):
        db.execute("INSERT INTO set_model(item_id,position,omr_file,omr_url,state,fetched_at)"
                   " VALUES(?,0,'a.mpd','https://library.ldraw.org/a','found','2026-12-08T00:00:00Z')", (held[0],))
    seen = []
    monkeypatch.setattr(model_fetch, 'queue', lambda db, ids, **kw: seen.append((ids, kw['download'])) or [])
    model_fetch.download_found(db, None, via='api')
    assert seen == [([held[0]], True)]


def test_download_found_leaves_out_a_set_no_longer_held(coll, db, monkeypatch):
    coll.add_copy('1000-1')
    held = coll.item('sets', '1000-1')
    gone = coll.item('sets', '2070-1')                                   # looked up in the batch, but no copy of it any more
    batch = pipeline.new_batch('models-check')
    with transaction(db):
        for item_id in (held, gone):
            pipeline.Pipeline(db).queue_steps(item_id, ['omr'], via='app', batch=batch)
            add_model(db, item_id, state='found')
    seen = []
    monkeypatch.setattr(model_fetch, 'queue', lambda db, ids, **kw: seen.append(ids) or [])
    model_fetch.download_found(db, batch, via='app')
    assert seen == [[held]]
    assert models3d.batch_summary(db, batch) == {'models': 1, 'sets': 1}
