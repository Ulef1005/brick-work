"""Tests for the still POST URL the set page's 3D hero offers once (`model_views.set_page_model` and `model_hero.html`)."""
from contextlib import contextmanager
import re
import sqlite3

from flask import render_template, request
import pytest

from brickwork.web import model_views
from tests import model3d_helpers
from tests.test_model3d_setpage import _CREATE_SET_MODEL_SQL, _make_render_app, _set_detail


@pytest.fixture()
def still_env(tmp_path, monkeypatch):
    db = sqlite3.connect(':memory:')
    db.execute(_CREATE_SET_MODEL_SQL)
    db.execute('CREATE TABLE copy (id TEXT PRIMARY KEY, item_id INTEGER, archived_at TEXT)')
    db.commit()

    @contextmanager
    def _open_db():
        yield db

    monkeypatch.setattr(model_views, '_db', _open_db)
    monkeypatch.setattr('brickwork.store4.ldraw.has_rows', lambda db, *args: True)
    monkeypatch.setattr(model3d_helpers, 'media_root', lambda _db: tmp_path)
    monkeypatch.setattr(model_views, '_full_view_url', lambda item_id, model_id, copy: f'/collection/item/{item_id}/model/{model_id}/full')
    monkeypatch.setattr(model_views.models3d, 'buildable', lambda db, model_id: None)
    monkeypatch.setattr(model_views.models3d, 'still_path', lambda db, model_id: None)
    monkeypatch.setattr(model_views, '_is_read_only', lambda: False)
    app = _make_render_app()
    app.add_url_rule('/models/<int:model_id>/still', endpoint='web.bw_model_still_save', view_func=lambda model_id: '', methods=['POST'])

    def render(detail, query=''):
        with app.test_request_context(f'/collection/item/{detail.item_id}{query}'):
            model3d = model_views.set_page_model(detail, request.args)
            return render_template(
                'web/toni/web/bw_collection_detail.html',
                detail=detail,
                model3d=model3d,
                csrf_token='csrf-still',
                can_edit=True,
                title='Sets',
            )

    try:
        yield db, tmp_path, render
    finally:
        db.close()


def _stage(html):
    return re.search(r'<div class="bm-stage[^>]*>', html).group(0)


def test_main_ready_model_without_a_still_offers_the_post_url(still_env):
    db, tmp_path, render = still_env
    row = model3d_helpers.add_model(db, 301, state='ready', tmp_path=tmp_path, triangles=42000)
    stage = _stage(render(_set_detail(301)))
    assert f'data-still-url="/models/{row["id"]}/still?v={model_views.models3d.converted_digits(row)}"' in stage
    assert 'data-still-token="csrf-still"' in stage


def test_no_still_url_when_the_model_has_a_current_still(still_env, monkeypatch):
    db, tmp_path, render = still_env
    model3d_helpers.add_model(db, 302, state='ready', tmp_path=tmp_path, triangles=42000)
    monkeypatch.setattr(model_views.models3d, 'still_path', lambda db, model_id: f'data/models/{model_id}.still.png')
    html = render(_set_detail(302))
    assert 'data-model-url=' in html
    assert 'data-still-url' not in html


def test_no_still_url_for_a_model_picked_that_is_not_the_main(still_env):
    db, tmp_path, render = still_env
    model3d_helpers.add_model(db, 303, state='ready', position=0, title='Main', tmp_path=tmp_path, triangles=42000)
    second = model3d_helpers.add_model(db, 303, state='ready', position=1, title='Second', tmp_path=tmp_path, triangles=42000)
    html = render(_set_detail(303), query=f'?model={second["id"]}')
    assert f'data-model-url="/models/{second["id"]}.glb?v=' in html
    assert 'data-still-url' not in html


def test_no_still_url_over_the_triangle_cap(still_env):
    db, tmp_path, render = still_env
    model3d_helpers.add_model(db, 304, state='ready', tmp_path=tmp_path, triangles=model_views.models3d.HERO_MAX_TRIANGLES + 1)
    html = render(_set_detail(304))
    assert 'data-model-url' not in html
    assert 'data-still-url' not in html


def test_no_still_url_on_a_read_only_instance(still_env, monkeypatch):
    db, tmp_path, render = still_env
    model3d_helpers.add_model(db, 305, state='ready', tmp_path=tmp_path, triangles=42000)
    monkeypatch.setattr(model_views, '_is_read_only', lambda: True)
    html = render(_set_detail(305))
    assert 'data-model-url=' in html
    assert 'data-still-url' not in html
