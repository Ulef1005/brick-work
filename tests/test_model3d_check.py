"""#1099 slice 6, part A: `unchecked_sets` and `batch_summary` queries."""
from datetime import datetime, timedelta, timezone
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


NOW = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc)


def _none_row_at(db, item_id, fetched_at):
    stamp = fetched_at.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'
    db.execute(
        "INSERT INTO set_model(item_id,position,omr_file,omr_url,state,fetched_at)"
        " VALUES(?,0,NULL,'https://library.ldraw.org/omr/sets','none',?)", (item_id, stamp))


def test_unchecked_sets_includes_no_row_and_none_only(coll, db):
    coll.add_copy('1000-1')
    coll.add_copy('1000-2')
    s_none = coll.item('sets', '1000-1')
    s_empty = coll.item('sets', '1000-2')
    with transaction(db):
        _none_row_at(db, s_none, NOW - timedelta(days=40))
    assert models3d.unchecked_sets(db, now=NOW) == sorted([s_none, s_empty])


def test_unchecked_sets_skips_a_recent_none_row(coll, db):
    coll.add_copy('1000-1')
    coll.add_copy('1000-2')
    s_recent = coll.item('sets', '1000-1')
    s_empty = coll.item('sets', '1000-2')
    with transaction(db):
        _none_row_at(db, s_recent, NOW - timedelta(days=10))
    assert models3d.unchecked_sets(db, now=NOW) == [s_empty]
    assert models3d.unchecked_sets(db, now=lambda: NOW) == [s_empty]


def test_unchecked_sets_includes_an_old_none_row(coll, db):
    coll.add_copy('1000-1')
    s_old = coll.item('sets', '1000-1')
    with transaction(db):
        _none_row_at(db, s_old, NOW - timedelta(days=40))
    assert models3d.unchecked_sets(db, now=NOW) == [s_old]


def test_unchecked_sets_skips_a_set_when_its_newest_none_row_is_recent(coll, db):
    coll.add_copy('1000-1')
    s1 = coll.item('sets', '1000-1')
    with transaction(db):
        _none_row_at(db, s1, NOW - timedelta(days=40))
        models3d.put_lookup(
            db, s1, {'models': [], 'omr_page': 'https://library.ldraw.org/omr/sets'},
            now=NOW - timedelta(days=2),
        )
    assert models3d.unchecked_sets(db, now=NOW) == []


def test_unchecked_sets_with_no_row_and_found_row(coll, db):
    coll.add_copy('1000-1')
    coll.add_copy('1000-2')
    s_found = coll.item('sets', '1000-1')
    s_empty = coll.item('sets', '1000-2')
    with transaction(db):
        add_model(db, s_found, state='found')
    assert models3d.unchecked_sets(db, now=NOW) == [s_empty]


def test_unchecked_sets_refuses_a_naive_clock(coll, db):
    coll.add_copy('1000-1')
    with pytest.raises(ValueError):
        models3d.unchecked_sets(db, now=datetime(2026, 12, 16, 12, 0, 0))
    with pytest.raises(ValueError):
        models3d.unchecked_sets(db, now='2026-12-16')


def test_recent_none_set_still_counts_on_the_card(client, coll, db, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    coll.add_copy('1000-2')
    s_recent = coll.item('sets', '1000-1')
    s_empty = coll.item('sets', '1000-2')
    with transaction(db):
        _none_row_at(db, s_recent, datetime.now(timezone.utc) - timedelta(days=10))
    assert s_recent in models3d.sets_without_model(db)
    assert models3d.unchecked_sets(db) == [s_empty]
    response = client.get('/manage/tools')
    assert response.status_code == 200
    text = ' '.join(BeautifulSoup(response.data, 'html.parser').get_text(' ').split())
    assert '2 sets without a 3D model' in text


def test_next_tap_does_not_queue_a_recent_none_set(client, coll, db, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    coll.add_copy('1000-2')
    s_recent = coll.item('sets', '1000-1')
    s_empty = coll.item('sets', '1000-2')
    with transaction(db):
        _none_row_at(db, s_recent, datetime.now(timezone.utc) - timedelta(days=10))
    response = client.post('/manage/hub', data={'csrf_token': csrf(client), 'action': 'check_models'})
    assert response.status_code in (302, 303)
    rows = db.execute('SELECT item_id FROM main.job').fetchall()
    assert [r['item_id'] for r in rows] == [s_empty]
    assert db.execute('SELECT count(*) FROM main.job WHERE item_id=?', (s_recent,)).fetchone()[0] == 0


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
    assert models3d.batch_summary(db, batch) == {'models': 1, 'sets': 1, 'undownloaded': 3}
    assert models3d.batch_summary(db, 'models-check-unknown') == {'models': 0, 'sets': 0, 'undownloaded': 0}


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
    assert len(rows) == 3
    assert {r['item_id'] for r in rows} == {s1, s2, s_found}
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


def test_hub_check_models_with_all_sets_checked_says_so(client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    with transaction(coll.db):
        _none_row_at(coll.db, coll.item('sets', '1000-1'), datetime.now(timezone.utc))
    response = client.post('/manage/hub', data={'csrf_token': csrf(client), 'action': 'check_models'}, follow_redirects=True)
    assert response.status_code == 200
    text = response.get_data(as_text=True)
    assert 'All sets are checked. No new 3D models to download.' in text
    assert 'There are no sets to look for 3D models.' not in text
    assert coll.db.execute('SELECT count(*) FROM main.job').fetchone()[0] == 0


def test_hub_check_models_without_sets_says_so(client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    response = client.post('/manage/hub', data={'csrf_token': csrf(client), 'action': 'check_models'}, follow_redirects=True)
    assert response.status_code == 200
    text = response.get_data(as_text=True)
    assert 'There are no sets to look for 3D models.' in text
    assert 'All sets are checked. No new 3D models to download.' not in text
    assert coll.db.execute('SELECT count(*) FROM main.job').fetchone()[0] == 0


def _tap_check_models(client):
    response = client.post('/manage/hub', data={'csrf_token': csrf(client), 'action': 'check_models'}, follow_redirects=True)
    assert response.status_code == 200
    return response.get_data(as_text=True)


def test_hub_check_models_with_a_live_lookup_says_so(client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    _tap_check_models(client)
    assert coll.db.execute('SELECT count(*) FROM main.job').fetchone()[0] == 1
    text = _tap_check_models(client)
    assert '3D models are still being looked up.' in text
    assert 'All sets are checked. No new 3D models to download.' not in text
    assert coll.db.execute('SELECT count(*) FROM main.job').fetchone()[0] == 1


def test_hub_check_models_with_a_live_download_says_so(client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    with transaction(coll.db):
        add_model(coll.db, coll.item('sets', '1000-1'), state='found')
    _tap_check_models(client)
    assert coll.db.execute('SELECT count(*) FROM main.job').fetchone()[0] == 1
    text = _tap_check_models(client)
    assert '3D models are still being looked up.' in text
    assert 'All sets are checked. No new 3D models to download.' not in text
    assert coll.db.execute('SELECT count(*) FROM main.job').fetchone()[0] == 1


def test_idle_reason_ignores_a_finished_job_of_a_candidate_set(client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    s1 = coll.item('sets', '1000-1')
    _tap_check_models(client)
    job_id = coll.db.execute('SELECT id FROM main.job').fetchone()['id']
    with transaction(coll.db):
        coll.db.execute("UPDATE main.job SET state='done' WHERE id=?", (job_id,))
        coll.db.execute("UPDATE main.job_step SET state='done' WHERE job_id=?", (job_id,))
    assert s1 in models3d.unchecked_sets(coll.db)                       # no model row: the set is still a candidate
    assert model_fetch.idle_reason(coll.db) == 'checked'


def test_check_sets_gives_the_reason_it_queued_nothing(coll, db, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    _batch, jobs, reason = model_fetch.check_sets(db, via='app', download=True, with_reason=True)
    assert len(jobs) == 1 and reason is None
    _batch, jobs, reason = model_fetch.check_sets(db, via='app', download=True, with_reason=True)
    assert (jobs, reason) == ([], 'live')


def test_hub_check_models_after_the_lookup_finished_says_all_checked(client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    _tap_check_models(client)
    with transaction(coll.db):
        coll.db.execute("UPDATE main.job SET state='done'")
        _none_row_at(coll.db, coll.item('sets', '1000-1'), datetime.now(timezone.utc))
    text = _tap_check_models(client)
    assert 'All sets are checked. No new 3D models to download.' in text
    assert '3D models are still being looked up.' not in text
    assert coll.db.execute('SELECT count(*) FROM main.job').fetchone()[0] == 1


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


def _done_batch(coll, s1):
    batch = pipeline.new_batch('models-check')
    with transaction(coll.db):
        job_id = pipeline.Pipeline(coll.db).queue_steps(s1, ['omr'], via='app', batch=batch)
        coll.db.execute("UPDATE main.job SET state='done' WHERE id=?", (job_id,))
    return batch


def _jobs_soup(client):
    response = client.get('/manage/jobs')
    assert response.status_code == 200
    soup = BeautifulSoup(response.data, 'html.parser')
    return soup, ' '.join(soup.get_text(' ').split())


def test_jobs_page_shows_models_downloaded_without_download_button(client, coll, tmp_path, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    s1 = coll.item('sets', '1000-1')
    _done_batch(coll, s1)
    with transaction(coll.db):
        add_model(coll.db, s1, state='ready', tmp_path=tmp_path)
    soup, text = _jobs_soup(client)
    assert '1 model downloaded for 1 set' in text
    assert soup.select_one('[data-models-download]') is None
    assert 'Download 1 model' not in text
    assert not soup.select_one('form [value="download_models"]')
    assert soup.select_one('[data-batch-undownloaded]') is None


def test_jobs_page_shows_no_new_models_found_without_download_form(client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    _done_batch(coll, coll.item('sets', '1000-1'))
    soup, text = _jobs_soup(client)
    assert 'No new models found.' in text
    assert not soup.select_one('form [value="download_models"]')


def test_done_batch_with_nothing_new_shows_no_new_models_found(client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    _done_batch(coll, coll.item('sets', '1000-1'))
    soup, text = _jobs_soup(client)
    assert soup.select_one('[data-batch-models]').get_text() == 'No new models found.'
    assert 'could not be downloaded' not in text
    assert soup.select_one('[data-batch-undownloaded]') is None
    assert soup.select_one('[data-models-retry]') is None


@pytest.mark.parametrize('state', ['cancelled', 'failed'])
def test_cancelled_or_failed_batch_hides_no_new_models_found(client, coll, monkeypatch, state):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    batch = pipeline.new_batch('models-check')
    with transaction(coll.db):
        job_id = pipeline.Pipeline(coll.db).queue_steps(coll.item('sets', '1000-1'), ['omr'], via='app', batch=batch)
        if state == 'failed':
            coll.db.execute("UPDATE main.job SET state='failed' WHERE id=?", (job_id,))
    if state == 'cancelled':
        response = client.post('/manage/jobs', data={'csrf_token': csrf(client), 'action': 'cancel_batch', 'batch': batch}, follow_redirects=True)
        assert response.status_code == 200
    soup, text = _jobs_soup(client)
    counts = soup.select_one(f'[data-batch="{batch}"] [data-batch-counts]').get_text()
    assert f'1 {state}' in counts
    assert 'to go' not in counts
    assert soup.select_one('[data-batch-models]') is None
    assert 'No new models found.' not in text


def test_one_tap_queues_lookups_with_download(client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    coll.add_copy('1000-2')
    coll.add_copy('2070-1')
    s1, s2, s_found = coll.item('sets', '1000-1'), coll.item('sets', '1000-2'), coll.item('sets', '2070-1')
    with transaction(coll.db):
        add_model(coll.db, s_found, state='found')
    response = client.post('/manage/hub', data={'csrf_token': csrf(client), 'action': 'check_models'})
    assert response.status_code in (302, 303)
    rows = coll.db.execute('SELECT item_id, payload FROM main.job ORDER BY id').fetchall()
    assert {r['item_id'] for r in rows} == {s1, s2, s_found}
    payloads = [json.loads(r['payload']) for r in rows]
    assert all(p['download'] is True for p in payloads)
    assert len({p['batch'] for p in payloads}) == 1


def test_check_sets_default_is_lookup_only(coll, db, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    batch, jobs = model_fetch.check_sets(db, via='app')
    assert len(jobs) == 1
    payload = json.loads(db.execute('SELECT payload FROM main.job WHERE id=?', (jobs[0],)).fetchone()['payload'])
    assert payload['download'] is False


def _batch_with_set(coll, db):
    coll.add_copy('1000-1')
    s1 = coll.item('sets', '1000-1')
    batch = pipeline.new_batch('models-check')
    with transaction(db):
        pipeline.Pipeline(db).queue_steps(s1, ['omr'], via='app', batch=batch)
    return s1, batch


def test_batch_summary_counts_downloaded_models(coll, db, tmp_path):
    s1, batch = _batch_with_set(coll, db)
    with transaction(db):
        add_model(db, s1, state='ready', tmp_path=tmp_path)
    assert models3d.batch_summary(db, batch) == {'models': 1, 'sets': 1, 'undownloaded': 0}


def test_batch_summary_counts_undownloaded_found_row(client, coll, db, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    s1, batch = _batch_with_set(coll, db)
    with transaction(db):
        db.execute("UPDATE main.job SET state='done'")
        add_model(db, s1, state='found')
    assert models3d.batch_summary(db, batch)['undownloaded'] == 1
    soup, text = _jobs_soup(client)
    assert '1 model could not be downloaded.' in text
    assert 'No new models found' not in text
    button = soup.select_one('button[data-models-retry]')
    assert button is not None and button.get_text(strip=True) == 'Try again'
    form = button.find_parent('form')
    assert form['action'] == '/manage/hub'
    assert form.select_one('input[name="action"]')['value'] == 'check_models'


def test_batch_summary_does_not_offer_a_retry_for_a_failed_download(coll, db):
    s1, batch = _batch_with_set(coll, db)
    with transaction(db):
        db.execute("INSERT INTO set_model(item_id,position,omr_file,omr_url,state,fetched_at)"
                   " VALUES(?,0,'a.mpd','https://library.ldraw.org/a','failed','2026-12-08T00:00:00Z')", (s1,))
    assert models3d.batch_summary(db, batch)['undownloaded'] == 0


def test_a_repeat_none_lookup_updates_the_page_url(coll, db):
    s1, _batch = _batch_with_set(coll, db)
    with transaction(db):
        models3d.put_lookup(db, s1, {'models': [], 'omr_page': models3d.OMR_SETS_URL})
        models3d.put_lookup(db, s1, {'models': [], 'omr_page': models3d.OMR_SET_PAGE_PREFIX + 'x-1'})
    assert models3d.missing_split(db) == {'not_in_repository': 0, 'no_model_yet': 1}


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


SETS_URL = 'https://library.ldraw.org/omr/sets'
SET_PAGE = 'https://library.ldraw.org/omr/set/{}'


def _none_row(db, item_id, omr_url):
    db.execute(
        "INSERT INTO set_model(item_id,position,omr_file,omr_url,state,fetched_at)"
        " VALUES(?,0,NULL,?,'none','2026-12-08T00:00:00Z')", (item_id, omr_url))


def _three_sets(coll):
    numbers = ('1000-1', '1000-2', '2070-1')
    for number in numbers:
        coll.add_copy(number)
    return [coll.item('sets', number) for number in numbers]


def _card_text(client):
    response = client.get('/manage/tools')
    assert response.status_code == 200
    soup = BeautifulSoup(response.data, 'html.parser')
    return soup, ' '.join(soup.get_text(' ').split())


def test_models_split_counts(coll, db):
    s_404, s_page, s_empty = _three_sets(coll)
    with transaction(db):
        _none_row(db, s_404, SETS_URL)
        _none_row(db, s_page, SET_PAGE.format('1000-2'))
    assert models3d.missing_split(db) == {'not_in_repository': 1, 'no_model_yet': 1}
    assert models3d.sets_without_model(db) == sorted([s_404, s_page, s_empty])


def test_card_shows_both_split_lines(client, coll, db):
    s_404, s_page, s_empty = _three_sets(coll)
    with transaction(db):
        _none_row(db, s_404, SETS_URL)
        _none_row(db, s_page, SET_PAGE.format('1000-2'))
    soup, text = _card_text(client)
    assert '3 sets without a 3D model' in text
    assert '1 is not in the model repository.' in text
    assert '1 has a page there, but no model yet.' in text
    assert soup.select_one('[data-models-not-repository]').get_text() == '1 is not in the model repository.'
    assert soup.select_one('[data-models-no-page]').get_text() == '1 has a page there, but no model yet.'


def test_card_shows_plural_split_lines(client, coll, db):
    s1, s2, s3 = _three_sets(coll)
    with transaction(db):
        _none_row(db, s1, SETS_URL)
        _none_row(db, s2, SETS_URL)
    _, text = _card_text(client)
    assert '3 sets without a 3D model' in text
    assert '2 are not in the model repository.' in text
    with transaction(db):
        db.execute('DELETE FROM set_model')
        _none_row(db, s1, SET_PAGE.format('1000-1'))
        _none_row(db, s2, SET_PAGE.format('1000-2'))
    _, text = _card_text(client)
    assert '2 have a page there, but no model yet.' in text


def test_card_hides_a_line_at_zero(client, coll, db):
    s1, s2, s3 = _three_sets(coll)
    with transaction(db):
        for item_id in (s1, s2):
            _none_row(db, item_id, SETS_URL)
    soup, text = _card_text(client)
    assert 'have a page there' not in text and 'has a page there' not in text
    assert soup.select_one('[data-models-no-page]') is None
    assert soup.select_one('[data-models-not-repository]') is not None
    with transaction(db):
        db.execute('DELETE FROM set_model')
        for item_id in (s1, s2):
            _none_row(db, item_id, SET_PAGE.format('x'))
    soup, text = _card_text(client)
    assert 'not in the model repository' not in text
    assert soup.select_one('[data-models-not-repository]') is None
    assert soup.select_one('[data-models-no-page]') is not None


def test_card_button_says_find_and_download(client, coll, monkeypatch):
    monkeypatch.setattr(omr_source, 'ADAPTER', object())
    coll.add_copy('1000-1')
    soup, _ = _card_text(client)
    button = soup.select_one('button[data-models-check]')
    assert button is not None
    assert button.get_text(strip=True) == 'Find and download 3D models'
    form = button.find_parent('form')
    assert form.select_one('input[name="action"]')['value'] == 'check_models'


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
    assert models3d.batch_summary(db, batch) == {'models': 0, 'sets': 0, 'undownloaded': 1}
