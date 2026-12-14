"""Tests for the 3D model still shown where a set has no other picture (`model_views.attach_stills` and the `picture` macro)."""
from pathlib import Path

from flask import Flask
from jinja2 import FileSystemLoader
from markupsafe import Markup
import pytest

from brickwork.web import model_views

ROOT = Path(__file__).resolve().parents[1]
CREDIT = 'Model: Ada · LDraw Official Model Repository · parts: LDraw.org'


def _app():
    app = Flask(__name__, static_folder=str(ROOT / 'static'), static_url_path='/static')
    app.jinja_loader = FileSystemLoader(str(ROOT / 'templates'))
    app.add_url_rule('/image/<image_id>', endpoint='web.bw_image', view_func=lambda image_id: '')
    app.jinja_env.globals.update(
        toni_icon=lambda name: Markup(f'<svg data-icon="{name}"></svg>'),
        toni_nowrap_tail=lambda text: text,
        toni_part_name=lambda text: text,
        bw_picture_attrs=lambda image, sizes: Markup(f'src="/image/{image}"'),
    )
    return app


def _render(rows):
    app = _app()
    source = (
        "{% from 'web/toni/brickwork/collection_modules.html' import picture %}"
        '{% for row in rows %}{{ picture(row) }}{% endfor %}'
    )
    with app.test_request_context('/collection/sets'):
        return app.jinja_env.from_string(source).render(rows=rows)


def _row(item_id, **extra):
    return {'item_id': item_id, 'item_type': 'S', 'image': None, 'name': f'Set {item_id}', 'item_no': f'{item_id}-1', 'number_text': f'{item_id}-1', **extra}


@pytest.fixture()
def counting(monkeypatch):
    calls = []

    def stills(db, item_ids):
        calls.append(list(item_ids))
        return {i: {'url': f'/models/{i * 10}/still.png', 'credit': CREDIT} for i in item_ids if i != 999}

    monkeypatch.setattr(model_views.models3d, 'stills', stills)
    return calls


def test_bare_set_shows_the_still_with_credit(counting):
    rows = model_views.attach_stills(None, [_row(5)])
    html = _render(rows)
    assert 'src="/models/50/still.png"' in html
    assert f'alt="{CREDIT}"' in html
    assert f'title="{CREDIT}"' in html
    assert 'bc-no-image' not in html
    assert 'data-bw-lightbox' not in html


def test_detail_dict_gets_the_still(counting):
    detail = model_views.attach_stills(None, [_row(7)])[0]
    assert detail['still']['url'] == '/models/70/still.png'


def test_catalogue_picture_wins_over_the_still(counting):
    rows = model_views.attach_stills(None, [_row(5, image='cat-1')])
    html = _render(rows)
    assert '/image/cat-1' in html
    assert '/still.png' not in html
    assert counting == []


def test_own_photo_wins_over_the_still(counting):
    rows = model_views.attach_stills(None, [_row(6, image='photo-9')])
    html = _render(rows)
    assert '/image/photo-9' in html
    assert '/still.png' not in html


def test_set_without_a_still_says_no_image(counting):
    rows = model_views.attach_stills(None, [_row(999)])
    html = _render(rows)
    assert 'No image' in html
    assert 'bc-no-image' in html
    assert '/still.png' not in html


def test_one_stills_query_for_a_page_of_sets(counting):
    rows = [_row(1), _row(2), _row(3, image='cat-3'), _row(4)]
    model_views.attach_stills(None, rows)
    assert len(counting) == 1
    assert sorted(counting[0]) == [1, 2, 4]


def test_page_without_set_rows_queries_at_most_once(counting):
    rows = [_row(1, item_type='P'), _row(2, item_type='M')]
    model_views.attach_stills(None, rows)
    assert len(counting) <= 1
    assert all('still' not in row for row in rows)
