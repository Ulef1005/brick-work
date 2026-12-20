"""Tests for "Convert again" on the set page after a 3D model conversion was cancelled in Jobs (#1633)."""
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


def test_convert_again_with_nothing_cancelled_shows_the_error(app4, client, coll, world):
    model = _pending(coll, world.keep)
    r = _post(client, world, csrf_token=csrf(client))
    assert r.status_code == 200
    assert _queued_jobs(coll, model['id']) == 0
    assert f'{QUEUE_ERROR} · try again' in r.text
    assert PENDING_NOTE in r.text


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
