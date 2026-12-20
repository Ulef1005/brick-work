"""Tests for "Convert again" on the set page after a 3D model conversion was cancelled in Jobs (#1633)."""
import sqlite3

import pytest

from brickwork.core import model_convert, pipeline
from brickwork.core.transaction import transaction
from brickwork.web import model_views
from tests import model3d_helpers
from tests.app4 import app4, client, coll, csrf, pair, world  # noqa: F401 (fixtures)

CANCELLED_NOTE = 'Converting this 3D model was cancelled.'
PENDING_NOTE = 'This 3D model is still being converted.'
QUEUE_ERROR = 'The 3D model could not be queued'
BUTTON = 'Convert again'


_REAL_START_WORKER = model_views._start_worker


@pytest.fixture(autouse=True)
def _no_setup3d_hint(monkeypatch):
    monkeypatch.setattr('brickwork.web.models_setup.missing', lambda _paths: [])
    monkeypatch.setattr('brickwork.web.models_setup.show', lambda _paths: False)
    monkeypatch.setattr('brickwork.web.catalogue_jobs.read', lambda _paths: None)
    monkeypatch.setattr(model_views, '_start_worker', lambda: None)


def _pending(coll, item_id):
    model = model3d_helpers.add_model(coll.db, item_id, state='pending', source_path='data/models/_placeholder.mpd')
    coll.db.commit()
    return model


def _cancel(coll, model_id):
    batch = 'models-test'
    with transaction(coll.db):
        assert model_convert.queue(coll.db, model_id, batch=batch) is not None
    assert pipeline.cancel_batch(coll.db, batch) == 1


def _cancelled_ids(coll):
    return pipeline.cancelled_last(coll.db, model_convert.STEP, model_convert._MODEL_SQL)


def _queued_jobs(coll, model_id):
    return coll.db.execute(
        "SELECT count(*) FROM main.job WHERE state='queued' AND json_extract(payload, '$.model')=?", (model_id,),
    ).fetchone()[0]


def _page(client, world):
    return client.get(f'/collection/item/{world.keep}').text


def _post(client, world, **data):
    return client.post(f'/collection/item/{world.keep}/3d/convert-again', data=data, follow_redirects=True)


def test_cancelled_convert_says_so_and_offers_convert_again(app4, client, coll, world):
    model = _pending(coll, world.keep)
    _cancel(coll, model['id'])
    html = _page(client, world)
    assert CANCELLED_NOTE in html
    assert BUTTON in html
    assert PENDING_NOTE not in html


def test_pending_convert_that_was_not_cancelled_is_unchanged(app4, client, coll, world):
    _pending(coll, world.keep)
    html = _page(client, world)
    assert PENDING_NOTE in html
    assert CANCELLED_NOTE not in html
    assert BUTTON not in html


def test_convert_again_queues_a_job_and_the_page_is_pending_again(app4, client, coll, world):
    model = _pending(coll, world.keep)
    _cancel(coll, model['id'])
    assert model['id'] in _cancelled_ids(coll)
    r = _post(client, world, csrf_token=csrf(client))
    assert r.status_code == 200
    assert _queued_jobs(coll, model['id']) == 1
    assert model['id'] not in _cancelled_ids(coll)
    assert PENDING_NOTE in r.text
    assert CANCELLED_NOTE not in r.text
    assert QUEUE_ERROR not in r.text


def test_a_second_click_finds_the_job_queued_and_shows_no_error(app4, client, coll, world):
    model = _pending(coll, world.keep)
    _cancel(coll, model['id'])
    _post(client, world, csrf_token=csrf(client))
    r = _post(client, world, csrf_token=csrf(client))      # a double click, or a resend after the first answer was lost
    assert r.status_code == 200
    assert _queued_jobs(coll, model['id']) == 1
    assert QUEUE_ERROR not in r.text
    assert PENDING_NOTE in r.text


def test_a_failed_queue_shows_the_error_and_keeps_the_offer(app4, client, coll, world, monkeypatch):
    model = _pending(coll, world.keep)
    _cancel(coll, model['id'])

    def locked(*_a, **_k):
        raise sqlite3.OperationalError('database is locked')
    monkeypatch.setattr(model_convert, 'queue', locked)
    r = _post(client, world, csrf_token=csrf(client))
    assert r.status_code == 200
    assert f'{QUEUE_ERROR} · try again' in r.text
    assert CANCELLED_NOTE in r.text and BUTTON in r.text
    assert model['id'] in _cancelled_ids(coll)


def test_a_queue_that_queues_nothing_for_a_cancelled_model_shows_the_error(app4, client, coll, world, monkeypatch):
    model = _pending(coll, world.keep)
    _cancel(coll, model['id'])
    monkeypatch.setattr(model_convert, 'queue', lambda *_a, **_k: None)
    r = _post(client, world, csrf_token=csrf(client))
    assert f'{QUEUE_ERROR} · try again' in r.text and BUTTON in r.text


def test_a_jobs_read_failure_on_convert_again_shows_the_error(app4, client, coll, world, monkeypatch):
    model = _pending(coll, world.keep)
    _cancel(coll, model['id'])
    calls = []
    real = pipeline.cancelled_last

    def flaky(*a, **k):      # the POST's read fails; the page's read afterwards works
        calls.append(1)
        if len(calls) == 1:
            raise sqlite3.OperationalError('database is locked')
        return real(*a, **k)
    monkeypatch.setattr(pipeline, 'cancelled_last', flaky)
    r = _post(client, world, csrf_token=csrf(client))
    assert r.status_code == 200 and f'{QUEUE_ERROR} · try again' in r.text


def test_a_worker_whose_import_fails_does_not_fail_the_request(app4, client, coll, world, monkeypatch):
    import brickwork.web.views as views_module
    monkeypatch.delattr(views_module, 'bw_start_worker')
    monkeypatch.setattr(model_views, '_start_worker', _REAL_START_WORKER)
    model = _pending(coll, world.keep)
    _cancel(coll, model['id'])
    r = _post(client, world, csrf_token=csrf(client))
    assert r.status_code == 200 and _queued_jobs(coll, model['id']) == 1


def test_one_cancelled_model_among_pending_ones_is_offered_and_only_it_is_queued(app4, client, coll, world):
    cancelled = _pending(coll, world.keep)
    other = _pending(coll, world.keep)
    _cancel(coll, cancelled['id'])
    with transaction(coll.db):
        assert model_convert.queue(coll.db, other['id'], batch='models-other') is not None
    html = _page(client, world)
    assert CANCELLED_NOTE in html and BUTTON in html
    assert _post(client, world, csrf_token=csrf(client)).status_code == 200
    assert _queued_jobs(coll, cancelled['id']) == 1
    assert _queued_jobs(coll, other['id']) == 1


def test_the_worker_is_started_once_after_queueing(app4, client, coll, world, monkeypatch):
    calls = []
    monkeypatch.setattr('brickwork.web.views.bw_start_worker', lambda: calls.append(1))
    monkeypatch.setattr(model_views, '_start_worker', _REAL_START_WORKER)
    model = _pending(coll, world.keep)
    _cancel(coll, model['id'])
    assert _post(client, world, csrf_token=csrf(client)).status_code == 200
    assert calls == [1]


def test_a_worker_that_does_not_start_does_not_fail_the_request(app4, client, coll, world, monkeypatch):
    def broken():
        raise RuntimeError('no thread')
    monkeypatch.setattr('brickwork.web.views.bw_start_worker', broken)
    monkeypatch.setattr(model_views, '_start_worker', _REAL_START_WORKER)
    model = _pending(coll, world.keep)
    _cancel(coll, model['id'])
    r = _post(client, world, csrf_token=csrf(client))
    assert r.status_code == 200 and QUEUE_ERROR not in r.text
    assert _queued_jobs(coll, model['id']) == 1


def test_an_oversized_item_id_is_not_found(app4, client, world):
    r = client.post('/collection/item/' + '9' * 30 + '/3d/convert-again', data={'csrf_token': csrf(client)})
    assert r.status_code == 404


def test_read_only_has_no_button_and_refuses_the_post(app4, client, coll, world, monkeypatch):
    model = _pending(coll, world.keep)
    _cancel(coll, model['id'])
    token = csrf(client)
    monkeypatch.setattr(model_views, '_is_read_only', lambda: True)
    html = _page(client, world)
    assert CANCELLED_NOTE in html
    assert BUTTON not in html
    r = client.post(f'/collection/item/{world.keep}/3d/convert-again', data={'csrf_token': token})
    assert r.status_code in (400, 403)
    assert _queued_jobs(coll, model['id']) == 0
    assert model['id'] in _cancelled_ids(coll)


def test_convert_again_without_csrf_is_refused(app4, client, coll, world):
    model = _pending(coll, world.keep)
    _cancel(coll, model['id'])
    r = client.post(f'/collection/item/{world.keep}/3d/convert-again', data={})
    assert r.status_code in (400, 403)
    assert _queued_jobs(coll, model['id']) == 0
    assert model['id'] in _cancelled_ids(coll)


def test_a_partly_failed_queue_shows_the_error(app4, client, coll, world, monkeypatch):
    first = _pending(coll, world.keep)
    second = _pending(coll, world.keep)
    _cancel(coll, first['id'])
    _cancel(coll, second['id'])
    real = model_convert.queue
    monkeypatch.setattr(model_convert, 'queue', lambda db, model_id, **k: real(db, model_id, **k) if model_id == first['id'] else None)
    r = _post(client, world, csrf_token=csrf(client))
    assert f'{QUEUE_ERROR} · try again' in r.text and BUTTON in r.text
    assert _queued_jobs(coll, first['id']) == 1
    assert second['id'] in _cancelled_ids(coll)


def test_a_rollback_after_one_queued_model_starts_no_worker(app4, client, coll, world, monkeypatch):
    first = _pending(coll, world.keep)
    second = _pending(coll, world.keep)
    _cancel(coll, first['id'])
    _cancel(coll, second['id'])
    real = model_convert.queue
    calls = []

    def second_fails(db, model_id, **k):
        if model_id == second['id']:
            raise sqlite3.OperationalError('database is locked')
        return real(db, model_id, **k)
    monkeypatch.setattr(model_convert, 'queue', second_fails)
    monkeypatch.setattr(model_views, '_start_worker', lambda: calls.append(1))
    r = _post(client, world, csrf_token=csrf(client))
    assert f'{QUEUE_ERROR} · try again' in r.text
    assert calls == []
    assert _queued_jobs(coll, first['id']) == 0


def test_a_repeated_click_kicks_the_worker_again(app4, client, coll, world, monkeypatch):
    model = _pending(coll, world.keep)
    _cancel(coll, model['id'])
    calls = []
    monkeypatch.setattr(model_views, '_start_worker', lambda: calls.append(1))
    _post(client, world, csrf_token=csrf(client))
    _post(client, world, csrf_token=csrf(client))
    assert calls == [1, 1]
    assert _queued_jobs(coll, model['id']) == 1


def test_a_failed_first_read_shows_the_error_not_a_500(app4, client, coll, world, monkeypatch):
    model = _pending(coll, world.keep)
    _cancel(coll, model['id'])

    def locked(*_a, **_k):
        raise sqlite3.OperationalError('database is locked')
    monkeypatch.setattr(model_views.models3d, 'for_item', locked)
    r = client.post(f'/collection/item/{world.keep}/3d/convert-again', data={'csrf_token': csrf(client)})
    assert r.status_code == 302
    assert 'convert_failed=1' in r.headers['Location']


def test_only_convert_failed_1_shows_the_error(app4, client, coll, world):
    model = _pending(coll, world.keep)
    _cancel(coll, model['id'])
    for value in ('0', 'false', 'yes'):
        assert QUEUE_ERROR not in client.get(f'/collection/item/{world.keep}?convert_failed={value}').text
    assert QUEUE_ERROR in client.get(f'/collection/item/{world.keep}?convert_failed=1').text
