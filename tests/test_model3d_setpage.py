"""Tests for the set page's 3D model hero (`model_views.set_page_model` and `bw_collection_detail.html`)."""
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import contextlib
import re
import sqlite3
from types import SimpleNamespace

from bs4 import BeautifulSoup
from flask import Blueprint, Flask, render_template, request
from jinja2 import ChoiceLoader, DictLoader, FileSystemLoader
from markupsafe import Markup
import pytest

from brickwork.web import model_views
from brickwork.web.ui import bw_static
from tests import model3d_helpers
from tests.app4 import app4, client, coll, csrf, pair, world  # noqa: F401 (fixtures)

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES_DIR = ROOT / 'templates'

_CREATE_SET_MODEL_SQL = """
CREATE TABLE set_model (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL,
    position INTEGER NOT NULL,
    omr_file TEXT,
    omr_url TEXT,
    title TEXT,
    flags TEXT,
    author TEXT,
    licence TEXT,
    source_path TEXT,
    glb_path TEXT,
    state TEXT NOT NULL,
    converter_version TEXT,
    library_version TEXT,
    triangles INTEGER,
    fetched_at TEXT,
    converted_at TEXT,
    origin TEXT NOT NULL DEFAULT 'omr',
    link TEXT,
    file_name TEXT,
    removed_at TEXT
)
"""


def _collection_modules_stub():
    modules_text = (TEMPLATES_DIR / 'web/toni/brickwork/collection_modules.html').read_text(encoding='utf-8')
    match = re.search(
        r'\{%\s*macro\s+model3d_assets\(\)\s*%\}.*?\{%\s*endmacro\s*%\}',
        modules_text,
        re.DOTALL,
    )
    assert match is not None
    noop_macros = [
        '{% macro picture(detail, hero=false, hidden=false) %}<div class="bc-picture"{% if hidden %} hidden{% endif %}><img src="/pic.png" alt=""></div>{% endmacro %}',
        '{% macro identity(detail, heading=false) %}<span class="mono">{{ detail.number_text }}</span>{% endmacro %}',
        '{% macro status(value) %}<span class="bc-status">{{ value }}</span>{% endmacro %}',
        '{% macro copy_head(detail, fold=false) %}<div class="bc-copy-head"></div>{% endmacro %}',
        '{% macro build_state_word(s) %}{% endmacro %}',
        '{% macro build_state_button(s, lent=false) %}{% endmacro %}',
        '{% macro build_state_sheet(s, row) %}{% endmacro %}',
    ]
    for name in (
        'colour_chip', 'link', 'record', 'toolbar', 'feedback', 'info', 'wanted',
        'wish_tag', 'wish_answer', 'prices_card', 'matching', 'consists', 'edit',
        'part_list', 'retired_note', 'copy_switches', 'donor_box', 'part_out_sheet',
        'build_state_field', 'lent_reason',
    ):
        noop_macros.append(f'{{% macro {name}(a=none, b=none, c=none, d=none, fold=false) %}}{{% endmacro %}}')
    return match.group(0) + ''.join(noop_macros)


def _make_render_app():
    overrides = {
        'web/toni/base.html': '{% block title %}{% endblock %}{% block page_assets %}{% endblock %}{% block main %}{% endblock %}',
        'web/toni/brickwork/collection_modules.html': _collection_modules_stub(),
        'web/toni/brickwork/value_module.html': '{% macro value_card(v=none, fold=false) %}{% endmacro %}',
        'web/toni/brickwork/sell_module.html': '{% macro sell_card(s=none, fold=false) %}{% endmacro %}',
        'web/toni/brickwork/identity_modules.html': (
            '{% macro notice(d=none) %}{% endmacro %}'
            '{% macro unidentified(d=none) %}{% endmacro %}'
            '{% macro links_card(d=none, fold=false) %}{% endmacro %}'
        ),
        'web/toni/brickwork/figure_detail.html': (
            '{% macro status_card(d=none) %}{% endmacro %}'
            '{% macro components(d=none) %}{% endmacro %}'
            '{% macro used_sets(d=none) %}{% endmacro %}'
            '{% macro figure_matching(d=none) %}{% endmacro %}'
            '{% macro figure_wanted(d=none) %}{% endmacro %}'
            '{% macro figure_info(d=none) %}{% endmacro %}'
        ),
        'web/toni/brickwork/figure_comparison.html': '{% macro card(d=none) %}{% endmacro %}',
    }
    app = Flask(__name__, static_folder=str(ROOT / 'static'), static_url_path='/static')
    app.jinja_loader = ChoiceLoader([DictLoader(overrides), FileSystemLoader(str(TEMPLATES_DIR))])
    app.add_url_rule('/image/<image_id>', endpoint='web.bw_image', view_func=lambda image_id: '')   # the Share picture button names the set picture
    app.jinja_env.globals.update(
        bw_static=bw_static,
        toni_icon=lambda name: Markup(f'<svg data-icon="{name}"></svg>'),
        toni_nowrap_tail=lambda text: text,
        toni_part_name=lambda text: text,
        bw_picture_preload=lambda image: Markup(f'<link rel="preload" as="image" href="/image/{image}">'),
    )
    web_bp = Blueprint('web', __name__)
    web_bp.add_url_rule('/collection/<kind>', 'bw_collection', lambda kind: '')
    web_bp.add_url_rule('/models/copy-state/<copy_id>', 'bw_model_copy_state', lambda copy_id: '')
    web_bp.add_url_rule('/models/buildable/<int:item_id>', 'bw_model_buildable_state', lambda item_id: '')
    web_bp.add_url_rule('/models/copies/<copy_id>/share-card', 'bw_copy_share_card', lambda copy_id: '')
    web_bp.add_url_rule('/models/sets/<no>/share-card', 'bw_set_share_card', lambda no: '')
    web_bp.add_url_rule('/planning/<screen>', 'bw_planning', lambda screen: '')
    web_bp.add_url_rule('/collection/item/<int:item_id>', 'bw_collection_item', lambda item_id: '')
    web_bp.add_url_rule('/collection/write/<action>', 'bw_collection_write', lambda action: '')
    web_bp.add_url_rule('/manage/<page>', 'bw_admin_write', lambda page: '', methods=['POST'])
    app.register_blueprint(web_bp)
    return app


def _photo(n, caption=''):
    return {'id': n, 'index': n - 1, 'url': f'/photos/{n}.jpg', 'caption': caption, 'created_at': '2026-12-01'}


def _model_column(html):
    """The model's part of the right column on a two-column set page (#1607): stage, controls, credit; the aside follows it."""
    start = html.index('<div class="bm-hero-model">')
    return html[start:html.index('class="bc-detail-aside"', start)]


def _set_detail(item_id=101, *, wish=False, item_type='S', image=None, photos=None, copy_id=7, progress=None, year=1988, item_no='6085-1'):
    return SimpleNamespace(
        progress=progress,
        item_id=item_id,
        item_type=item_type,
        image=image,
        photos=photos if photos is not None else [],
        name="Black Monarch's Castle",
        number_text='6085-1',
        item_no=item_no,
        wish=wish,
        unidentified=False,
        colour_choices=None,
        external_links=[('BrickLink', 'https://example.invalid/bl')],
        selected=SimpleNamespace(
            entity='copy',
            id=copy_id,
            label='Copy 1',
            completeness='incomplete',
            condition='used',
            flags=[],
            checked_by=None,
        ),
        instances=[],
        source=None,
        part_list=None,
        value=None,
        sell=None,
        used_in=None,
        theme='Castle',
        category=None,
        year=year,
    )


@pytest.fixture()
def setpage_env(tmp_path, monkeypatch):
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
    monkeypatch.setattr(model_views, '_full_view_url', lambda item_id, model_id, copy, **extra: f'/collection/item/{item_id}/model/{model_id}/full' + ('?' + '&'.join(f'{k}={v}' for k, v in extra.items()) if extra else ''))
    monkeypatch.setattr(model_views.models3d, 'buildable', lambda db, model_id: None)
    app = _make_render_app()
    csrf_counter = iter(range(1, 100))

    def render(detail, query=''):
        with app.test_request_context(f'/collection/item/{detail.item_id}{query}'):
            model3d = model_views.set_page_model(detail, request.args)
            return render_template(
                'web/toni/web/bw_collection_detail.html',
                detail=detail,
                model3d=model3d,
                csrf_token=f'csrf-{next(csrf_counter)}',
                can_edit=True,
                title='Sets',
            )

    try:
        yield db, tmp_path, render
    finally:
        db.close()


def test_ready_model_hero_assets_and_credit(setpage_env):
    db, tmp_path, render = setpage_env
    row = model3d_helpers.add_model(
        db,
        101,
        state='ready',
        tmp_path=tmp_path,
        author='Stefan Frenz',
        licence='CC BY 2.0',
        omr_url='https://library.ldraw.org/omr/download/6085-1.mpd',
        converted_at=datetime(2026, 12, 3, 14, 22, 10, 123000, tzinfo=timezone.utc),
        triangles=42000,
    )
    html = render(_set_detail(101))
    assert f'data-model-url="/models/{row["id"]}.glb?v=20261203142210123"' in html
    assert 'data-model-triangles="42000"' in html
    assert '<script type="importmap">' in html
    assert '<script type="module" src="/static/web/toni/bw-model3d.js' in html
    assert 'Model: Stefan Frenz' in html
    assert 'href="https://creativecommons.org/licenses/by/2.0/" target="_blank" rel="noopener noreferrer">CC BY 2.0</a>' in html
    assert 'href="https://library.ldraw.org/omr/set/6085-1" target="_blank" rel="noopener noreferrer">LDraw Official Model Repository</a>' in html
    assert 'converted 3 Dec 2026' in html
    assert 'parts: <a href="https://www.ldraw.org/" target="_blank" rel="noopener noreferrer">LDraw.org</a>' in html
    assert '<select' not in html


BUILDER_SENTENCE = 'may have 3D instructions for this set.'
BUILDER_LINK = 'href="https://www.lego.com/en-us/builder-app" target="_blank" rel="noopener noreferrer">LEGO Builder app</a>'


def test_no_model_for_a_set_from_2020_points_to_the_builder_app(setpage_env):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 180, state='none', tmp_path=tmp_path)
    html = render(_set_detail(180, year=2020, item_no='76999-1'))
    assert BUILDER_SENTENCE in html
    assert BUILDER_LINK in html
    assert 'has 3D instructions' not in html


def test_no_model_older_unyeared_or_unofficial_set_has_no_builder_hint(setpage_env):
    db, tmp_path, render = setpage_env
    for item_id, year, number in ((181, 2019, '76999-1'), (182, None, '76999-1'), (183, 2024, 'COMCON034-1'), (184, 2024, None)):
        model3d_helpers.add_model(db, item_id, state='none', tmp_path=tmp_path)
        html = render(_set_detail(item_id, year=year, item_no=number))
        assert 'No 3D model of this set yet' in html
        assert BUILDER_SENTENCE not in html
        assert 'builder-app' not in html


def test_builder_hint_only_in_the_no_model_state(setpage_env):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 185, state='ready', tmp_path=tmp_path)
    model3d_helpers.add_model(db, 186, state='pending', tmp_path=tmp_path)
    model3d_helpers.add_model(db, 187, state='failed', tmp_path=tmp_path)
    for item_id in (185, 186, 187, 188):                      # 188: never checked, no model row
        html = render(_set_detail(item_id, year=2024, item_no='76999-1'))
        assert BUILDER_SENTENCE not in html
        assert 'builder-app' not in html


def test_none_state_shows_invitation_without_viewer_assets(setpage_env):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 102, state='none', tmp_path=tmp_path)
    html = render(_set_detail(102))
    assert 'No 3D model of this set yet' in html
    assert 'Models come from the LDraw Official Model Repository, where anyone can contribute one.' in html
    assert 'href="https://library.ldraw.org/omr/sets" target="_blank" rel="noopener noreferrer">Model repository' in html
    assert 'href="https://forums.ldraw.org/thread-29719.html" target="_blank" rel="noopener noreferrer">How to contribute' in html
    assert 'bw-model3d.js' not in html
    assert 'importmap' not in html


def test_pending_state_shows_preparing_note_without_viewer_assets(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    monkeypatch.setattr('brickwork.web.models_setup.missing', lambda _paths: [])
    model3d_helpers.add_model(db, 103, state='pending', tmp_path=tmp_path)
    html = render(_set_detail(103))
    assert 'This 3D model is still being converted.' in html
    assert 'bw-model3d.js' not in html
    assert 'importmap' not in html


def test_failed_and_found_match_never_checked_html(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    clean = re.sub(r'data-csrf="[^"]*"', 'data-csrf="CSRF"', render(_set_detail(104)))

    model3d_helpers.add_model(db, 105, state='failed', tmp_path=tmp_path)
    failed = re.sub(r'data-csrf="[^"]*"', 'data-csrf="CSRF"', render(_set_detail(105)))

    model3d_helpers.add_model(db, 106, state='found', tmp_path=tmp_path)
    found = re.sub(r'data-csrf="[^"]*"', 'data-csrf="CSRF"', render(_set_detail(106)))

    assert failed == clean
    assert found == clean
    assert model_views.set_page_model(_set_detail(104, item_type='M'), None) is None
    assert model_views.set_page_model(_set_detail(104, wish=True), None) is None
    editable = model_views.set_page_model(_set_detail(104), None)
    assert (editable['state'], editable['other_models'], editable['can_add']) == ('unknown', [], True)      # the button to add a model (#1865)
    monkeypatch.setattr(model_views, '_is_read_only', lambda: True)
    assert model_views.set_page_model(_set_detail(104), None) is None


def test_over_triangle_cap_omits_url_and_script_but_keeps_credit(setpage_env):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(
        db,
        107,
        state='ready',
        tmp_path=tmp_path,
        author='Big Model Author',
        licence='Custom Licence',
        triangles=1_500_001,
    )
    html = render(_set_detail(107))
    assert 'data-model-url' not in html
    assert 'bw-model3d.js' not in html
    assert 'importmap' not in html
    assert 'Model: Big Model Author · Custom Licence · ' in html


def test_model_flags_rendering(setpage_env):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(
        db,
        108,
        state='ready',
        tmp_path=tmp_path,
        flags=['alternate', 'missing_parts', 'patterns', 'stickers'],
    )
    html = render(_set_detail(108))
    assert '<span class="bm-flag">Alternate model</span>' in html
    assert '<span class="bm-flag">Model has missing parts</span>' in html
    assert html.count('Patterns or stickers missing') == 1


def test_model_picker_selection_copy_preservation_and_fallbacks(setpage_env):
    db, tmp_path, render = setpage_env
    first = model3d_helpers.add_model(db, 109, state='ready', position=0, title='Main Model', tmp_path=tmp_path)
    second = model3d_helpers.add_model(db, 109, state='ready', position=1, title='B-Model', tmp_path=tmp_path)
    not_ready = model3d_helpers.add_model(db, 109, state='pending', position=2, title='Pending', tmp_path=tmp_path)
    other_set = model3d_helpers.add_model(db, 110, state='ready', position=0, title='Other Set', tmp_path=tmp_path)

    html = render(_set_detail(109), query=f'?copy=7&model={second["id"]}')
    assert f'data-model-url="/models/{second["id"]}.glb?v=' in html
    assert '<label for="bm-model-select">Model</label>' in html
    assert f'<option value="/collection/item/109?model={first["id"]}&amp;copy=7">Main Model</option>' in html
    assert f'<option value="/collection/item/109?model={second["id"]}&amp;copy=7" selected>B-Model</option>' in html

    for bad in (other_set['id'], not_ready['id'], 'abc', '9' * 30):
        fallback_html = render(_set_detail(109), query=f'?model={bad}')
        assert f'data-model-url="/models/{first["id"]}.glb?v=' in fallback_html


def test_picker_change_handler_navigates():
    js = (ROOT / 'static/web/toni/bw-collection.js').read_text(encoding='utf-8')
    assert "addEventListener('change'" in js
    assert 'data-bm-model-select' in js
    assert 'location.assign(' in js
    assert re.search(r"addEventListener\('change'[^\n]*data-bm-model-select[^\n]*location\.assign\(", js)


def _entries(html):
    return re.findall(r'data-bm-entry="(3d|picture|photo)"', html)


def test_picture_row_no_model_two_photos_has_three_entries(setpage_env):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 120, state='none', tmp_path=tmp_path)
    html = render(_set_detail(120, image=5, photos=[_photo(1, 'Front'), _photo(2)]))
    assert _entries(html) == ['picture', 'photo', 'photo']
    assert 'data-bm-media="picture"' in html
    assert 'data-bm-strip' in html and 'role="radiogroup"' in html
    assert 'bm-hero' in html
    assert 'bw-model3d.css' in html
    assert 'bw-hero-media.js' in html
    assert 'bw-model3d.js' not in html
    assert 'data-model-url' not in html
    assert html.count('aria-checked="true"') == 1
    assert re.search(r'data-bm-entry="picture"[^>]*aria-checked="true"', html)
    assert len(re.findall(r'<figure class="bm-photo"[^>]*\bhidden\b', html)) == 2
    assert 'data-bm-group="photo" hidden' in html
    assert 'No 3D model of this set yet' in html
    assert 'data-bw-lightbox="/photos/1.jpg"' in html
    assert 'data-bm-index="1"' in html and 'Photo 2 of 2' in html


def test_picture_row_no_photos_keeps_the_small_picture(setpage_env):
    db, tmp_path, render = setpage_env
    html = render(_set_detail(121, image=5))
    assert _entries(html) == []
    assert 'data-bm-media' not in html
    assert 'bm-hero' not in html
    assert 'bw-model3d.js' not in html
    assert 'bw-hero-media.js' not in html
    assert 'class="bc-picture"' in html


def test_picture_row_never_checked_with_photos_is_the_large_layout(setpage_env):
    db, tmp_path, render = setpage_env
    html = render(_set_detail(122, image=5, photos=[_photo(1)]))
    assert 'bm-hero' in html
    assert 'bw-model3d.css' in html
    assert _entries(html) == ['picture', 'photo']
    assert 'bw-model3d.js' not in html


def test_picture_row_large_model_has_no_3d_entry_and_keeps_view_in_3d(setpage_env):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 123, state='ready', tmp_path=tmp_path, triangles=1_500_001)
    html = render(_set_detail(123, image=5, photos=[_photo(1), _photo(2)]))
    assert _entries(html) == ['picture', 'photo', 'photo']
    assert 'View in 3D' in html
    assert 'data-model-url' not in html
    assert 'bw-model3d.js' not in html
    assert 'data-bm-entry="model"' not in html
    assert 'Model: ' in html
    assert '</div><p class="bm-open-3d">' in html, 'the link sits outside the picture group, so a chosen photo keeps it'


def test_picture_row_ready_model_with_viewer_gets_the_row_with_3d_first(setpage_env):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 124, state='ready', tmp_path=tmp_path, triangles=42000)
    html = render(_set_detail(124, image=5, photos=[_photo(1), _photo(2)]))
    assert 'data-model-url=' in html
    assert _entries(html) == ['3d', 'picture', 'photo', 'photo']
    assert re.search(r'data-bm-entry="3d"[^>]*aria-checked="true" tabindex="0"', html)
    assert html.count('aria-checked="true"') == 1
    assert not re.search(r'<div[^>]*class="bc-picture"[^>]*\bhidden\b', html), 'the picture shows while the model loads'
    assert 'data-bm-media="3d"' in html
    assert re.search(r'<script src="[^"]*bw-hero-media\.js[^"]*" defer></script>', html)
    assert 'bw-model3d.js' in html
    group = re.search(r'<div class="bm-group" data-bm-group="model"[^>]*>', html).group(0)
    assert not re.search(r'\bhidden\b', group), group
    block = _model_column(html)
    assert 'data-bm-group="model"' in block
    assert 'data-bm-controls' in block
    assert 'Open 3D view' in block
    assert 'Model: ' in block
    assert len(re.findall(r'<figure class="bm-photo"[^>]*\bhidden\b', html)) == 2


def test_ready_model_without_photos_or_picture_has_no_row(setpage_env):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 142, state='ready', tmp_path=tmp_path, triangles=42000)
    html = render(_set_detail(142, image=None))
    assert _entries(html) == []
    assert 'data-bm-strip' not in html
    assert 'bw-hero-media.js' not in html
    assert 'data-model-url=' in html
    assert 'data-bm-group="model"' in _model_column(html)


def test_ready_model_with_picture_and_no_photos_gets_a_two_entry_row(setpage_env):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 143, state='ready', tmp_path=tmp_path, triangles=42000)
    html = render(_set_detail(143, image=5))
    assert _entries(html) == ['3d', 'picture']
    assert re.search(r'data-bm-entry="3d"[^>]*aria-checked="true"', html)
    assert re.search(r'data-bm-entry="picture"[^>]*aria-checked="false" tabindex="-1"', html)
    assert 'data-bm-media="3d"' in html
    assert re.search(r'<script src="[^"]*bw-hero-media\.js[^"]*" defer></script>', html)


def test_ready_model_with_photos_but_no_picture_has_3d_and_photo_entries(setpage_env):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 144, state='ready', tmp_path=tmp_path, triangles=42000)
    html = render(_set_detail(144, image=None, photos=[_photo(1)]))
    assert _entries(html) == ['3d', 'photo']
    assert re.search(r'data-bm-entry="photo"[^>]*aria-checked="false" tabindex="-1"', html)
    assert 'data-bm-media="3d"' in html


def _with_progress(detail, missing):
    detail.progress = defaultdict(int, missing=missing)
    return detail


def test_missing_colour_choice_sits_in_the_model_group_hidden_with_the_switch(setpage_env):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 150, state='ready', tmp_path=tmp_path, triangles=42000)
    html = render(_with_progress(_set_detail(150, image=5), 3))
    assert html.count('data-bm-colour-choice') == 1
    assert 'data-bm-missing-switch' in html
    assert '<div class="bm-colour-choice c-box" data-bm-colour-choice hidden>' in html
    block = _model_column(html)
    group = block[block.index('data-bm-group="model"'):]
    assert group.index('data-bm-missing-switch') < group.index('data-bm-colour-choice') < group.index('class="bm-credit"')
    assert 'data-bm-set-id="150"' in re.search(r'<div class="bm-stage[^>]*>', html).group(0)


def test_missing_colour_choice_absent_without_gaps(setpage_env):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 151, state='ready', tmp_path=tmp_path, triangles=42000)
    html = render(_with_progress(_set_detail(151, image=5), 0))
    assert 'data-bm-colour-choice' not in html
    complete = _with_progress(_set_detail(151, image=5), 3)
    complete.selected.completeness = 'complete'
    assert 'data-bm-colour-choice' not in render(complete)


def test_missing_colour_choice_absent_for_a_model_that_cannot_show(setpage_env):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 152, state='pending', tmp_path=tmp_path)
    assert 'data-bm-colour-choice' not in render(_with_progress(_set_detail(152, image=5), 3))


def test_viewer_page_has_no_visible_loading_photo_text(setpage_env):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 145, state='ready', tmp_path=tmp_path, triangles=42000)
    html = render(_set_detail(145, image=5, photos=[_photo(1), _photo(2)]))
    statuses = re.findall(r'<span class="bm-photo-status"[^>]*>', html)
    assert len(statuses) == 2
    assert all(re.search(r'\bhidden\b', s) for s in statuses), statuses
    assert all('data-src=' in pane for pane in re.findall(r'<figure class="bm-photo".*?</figure>', html, re.DOTALL))


def test_picture_row_without_catalogue_picture_has_no_picture_entry(setpage_env):
    db, tmp_path, render = setpage_env
    html = render(_set_detail(125, image=None, photos=[_photo(1), _photo(2)]))
    assert _entries(html) == ['photo', 'photo']
    assert 'data-bm-media="photo"' in html
    assert re.search(r'data-bm-entry="photo" data-bm-index="0"[^>]*aria-checked="true"', html)
    assert 'class="bc-picture"' not in html
    assert len(re.findall(r'<figure class="bm-photo"[^>]*\bhidden\b', html)) == 1
    assert 'data-bm-state="loading"' in html


def test_picture_row_one_entry_gives_no_row(setpage_env):
    db, tmp_path, render = setpage_env
    only_photo = render(_set_detail(126, image=None, photos=[_photo(1, 'Front')]))
    assert _entries(only_photo) == []
    assert 'data-bm-strip' not in only_photo
    assert 'bw-hero-media.js' in only_photo   # photo panes need the script even without a row
    assert 'bm-hero' in only_photo
    assert 'data-bw-lightbox="/photos/1.jpg"' in only_photo
    only_picture = render(_set_detail(127, image=5))
    assert 'data-bm-strip' not in only_picture
    assert 'bm-hero' not in only_picture


def test_picture_row_photo_without_url_is_not_an_entry(setpage_env):
    db, tmp_path, render = setpage_env
    html = render(_set_detail(128, image=5, photos=[_photo(1), {'id': 2, 'url': '', 'caption': 'x'}]))
    assert _entries(html) == ['picture', 'photo']


def test_picture_row_wish_gets_the_row_and_other_item_types_get_none(setpage_env):
    db, tmp_path, render = setpage_env
    photos = [_photo(1), _photo(2)]
    wish = render(_set_detail(129, wish=True, image=5, photos=photos))      # a wish set gets the picture row like any set (#1526)
    assert _entries(wish) == ['picture', 'photo', 'photo']
    assert 'data-bm-media' in wish
    assert 'bm-hero' in wish
    figure = render(_set_detail(130, item_type='M', image=5, photos=photos))
    assert _entries(figure) == []
    assert 'data-bm-media' not in figure
    assert 'bm-hero' not in figure


def test_picture_row_shows_only_the_selected_copys_photos(setpage_env):
    db, tmp_path, render = setpage_env
    copy_photos = {7: [_photo(1, 'Copy one front'), _photo(2)], 8: [_photo(3, 'Copy two only')]}
    html_one = render(_set_detail(131, image=5, photos=copy_photos[7], copy_id=7), query='?copy=7')
    html_two = render(_set_detail(131, image=5, photos=copy_photos[8], copy_id=8), query='?copy=8')
    assert 'data-bw-lightbox="/photos/1.jpg"' in html_one and 'data-bw-lightbox="/photos/2.jpg"' in html_one
    assert '/photos/3.jpg' not in html_one
    assert 'data-bw-lightbox="/photos/3.jpg"' in html_two
    assert '/photos/1.jpg' not in html_two and '/photos/2.jpg' not in html_two
    assert _entries(html_two) == ['picture', 'photo']


def test_hero_media_script_and_stylesheet_contract():
    js = (ROOT / 'static/web/toni/bw-hero-media.js').read_text(encoding='utf-8')
    assert "'bm-media'" in js and 'bmMedia' in js
    css = (ROOT / 'static/web/toni/bw-model3d.css').read_text(encoding='utf-8')
    assert '@media (pointer: coarse)' in css
    assert 'scroll-behavior: smooth' not in css   # smooth scrolling made two quick arrow clicks read a stale scrollLeft


def test_one_photo_no_picture_has_no_stuck_loading_text(setpage_env):
    db, tmp_path, render = setpage_env
    html = render(_set_detail(140, image=None, photos=[_photo(1)]))
    assert 'data-bm-media="photo"' in html
    assert 'data-bm-strip' not in html and _entries(html) == []
    assert re.search(r'<script src="[^"]*bw-hero-media\.js[^"]*" defer></script>', html)
    pane = re.search(r'<figure class="bm-photo".*?</figure>', html, re.DOTALL).group(0)
    assert 'data-bm-state="loading"' in pane   # only for the script to act on
    status = re.search(r'<span class="bm-photo-status"[^>]*>', pane).group(0)
    assert re.search(r'\bhidden\b', status), status   # no visible "Loading photo…" without the script


def test_strip_preview_requests_the_resized_variant(setpage_env):
    db, tmp_path, render = setpage_env
    html = render(_set_detail(141, image=5, photos=[_photo(1), _photo(2)]))
    strip = re.search(r'data-bm-strip.*?data-bm-row-next', html, re.DOTALL).group(0)
    assert '<img src="/photos/1.jpg?w=320"' in strip
    pane = re.search(r'<figure class="bm-photo".*?</figure>', html, re.DOTALL).group(0)
    assert 'data-src="/photos/1.jpg"' in pane and '?w=320' not in pane


def test_real_route_shows_only_the_selected_copys_photo(app4, client, coll, world):
    """Through the real Flask route: two copies of one set, one photo each; `?copy=<id>` shows only that copy's photo."""
    from io import BytesIO
    from PIL import Image

    def png():
        out = BytesIO()
        Image.new('RGB', (4, 3), 'white').save(out, 'PNG')
        return out.getvalue()

    token = csrf(client)
    for copy in (world.copy_a, world.copy_b):
        r = client.post('/collection/save/photo', data={'csrf_token': token, 'entity': 'copy', 'identifier': copy, 'caption': '', 'photo': (BytesIO(png()), 'p.png')})
        assert r.status_code == 200, r.json
    ids = {row['copy_id']: row['id'] for row in coll.db.execute('SELECT id, copy_id FROM photo')}
    url_a, url_b = f'/manage/images/{ids[world.copy_a]}', f'/manage/images/{ids[world.copy_b]}'
    page_a = client.get(f'/collection/item/{world.keep}?copy={world.copy_a}').text
    page_b = client.get(f'/collection/item/{world.keep}?copy={world.copy_b}').text
    assert url_a in page_a and url_b not in page_a
    assert url_b in page_b and url_a not in page_b


def test_a_cc0_header_line_links_cc0(monkeypatch):
    from brickwork.web import model_views
    row = {'id': 1, 'state': 'ready', 'licence': 'Marked with CC0 1.0 : see CAreadme.txt', 'triangles': 10, 'converted_at': None, 'flags': []}
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE copy (id TEXT PRIMARY KEY, item_id INTEGER, archived_at TEXT)')
    monkeypatch.setattr(model_views, '_db', lambda: contextlib.nullcontext(db))
    monkeypatch.setattr(model_views.models3d, 'for_item', lambda db, item_id, **_kw: [row])
    monkeypatch.setattr(model_views.models3d, 'main', lambda db, item_id: row)
    monkeypatch.setattr(model_views.models3d, 'buildable', lambda db, model_id: None)
    monkeypatch.setattr(model_views.models3d, 'sections', lambda db, model_id, copy_id=None: None)
    try:
        page = model_views.set_page_model({'item_type': 'S', 'item_id': 1}, {})
    finally:
        db.close()
    assert (page['licence'], page['licence_url']) == ('CC0', 'https://creativecommons.org/publicdomain/zero/1.0/')


def test_colour_choice_styles_load_on_the_set_page():
    css = (Path(__file__).resolve().parent.parent / 'static/web/toni/bw-model3d.css').read_text()
    assert '.bm-colour-choice .c-opts' in css, 'the set page loads bw-model3d.css, not the full-view sheet'


def test_pending_model_when_setup_missing_and_can_start(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    monkeypatch.setattr('brickwork.web.models_setup.missing', lambda _paths: ['library'])
    monkeypatch.setattr('brickwork.web.models_setup.show', lambda _paths: True)
    monkeypatch.setattr('brickwork.web.catalogue_jobs.read', lambda _paths: None)
    model3d_helpers.add_model(db, 160, state='pending', tmp_path=tmp_path)
    detail = _set_detail(160)
    state = model_views.set_page_model(detail, {})
    assert state['setup3d']['can_start'] is True
    html = render(detail)
    assert '3D models cannot be shown yet: the LDraw parts library is not on this server.' in html
    assert 'data-setup3d-start' in html
    assert 'Set up 3D models' in html


def test_pending_model_when_setup_running(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    monkeypatch.setattr('brickwork.web.models_setup.missing', lambda _paths: ['library'])
    monkeypatch.setattr('brickwork.web.models_setup.show', lambda _paths: True)
    monkeypatch.setattr(
        'brickwork.web.catalogue_jobs.read',
        lambda _paths: {'kind': 'setup3d', 'state': 'running', 'steps': ['Downloading the LDraw parts library'], 'step': 0},
    )
    model3d_helpers.add_model(db, 161, state='pending', tmp_path=tmp_path)
    html = render(_set_detail(161))
    assert '3D models are being set up.' in html


def test_pending_model_when_setup_failed(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    steps = ['Downloading the LDraw parts library', 'Building the catalogue']
    monkeypatch.setattr('brickwork.web.models_setup.missing', lambda _paths: ['catalogue', 'library'])
    monkeypatch.setattr('brickwork.web.models_setup.show', lambda _paths: True)
    monkeypatch.setattr(
        'brickwork.web.catalogue_jobs.read',
        lambda _paths: {'kind': 'setup3d', 'state': 'failed', 'steps': steps, 'step': 1},
    )
    model3d_helpers.add_model(db, 162, state='pending', tmp_path=tmp_path)
    detail = _set_detail(162)
    state = model_views.set_page_model(detail, {})
    assert state['setup3d']['failed_step'] == 'Building the catalogue'
    assert 'Setting up 3D models stopped at: Building the catalogue.' in render(detail)


def _with_build(monkeypatch, build):
    real = model_views.set_page_model

    def wrapped(detail, args):
        page = real(detail, args)
        if page is not None:
            page['build'] = build
        return page

    monkeypatch.setattr(model_views, 'set_page_model', wrapped)


def _build(percent=82, missing_lines=114, export_url='/workbench/build-scout/170/export?x=1&y=2', state_url='/models/build-state/170'):
    return {'complete': not missing_lines, 'percent': percent, 'missing_lines': missing_lines, 'export_url': export_url, 'state_url': state_url}


def test_build_switch_and_sentence_render_for_a_ready_model(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    _with_build(monkeypatch, _build())
    model3d_helpers.add_model(db, 170, state='ready', tmp_path=tmp_path, triangles=42000)
    html = render(_set_detail(170, image=5, copy_id=None))
    assert 'Can I build it?' in html
    assert 'I can build 82 % of this from my loose parts' in html
    assert 'Send missing to a wanted list' in html
    assert 'href="/workbench/build-scout/170/export?x=1&amp;y=2"' in html
    assert 'href="/workbench/build-scout/170"' in html
    assert 'Open in Build Scout' in html


def test_wish_set_with_a_ready_model_gets_the_hero_and_the_switch(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    _with_build(monkeypatch, _build())
    model3d_helpers.add_model(db, 171, state='ready', tmp_path=tmp_path, triangles=42000)
    html = render(_set_detail(171, wish=True, image=5, copy_id=None))        # #1526: a wish set is a set the user does not own
    assert 'bm-hero' in html
    assert 'data-bm-strip' in html
    assert 'data-bm-build-switch' in html or 'Can I build it?' in html


def test_wish_set_without_a_model_has_no_hero(setpage_env):
    db, tmp_path, render = setpage_env
    html = render(_set_detail(172, wish=True, image=5, copy_id=None))
    assert 'bm-hero' not in html
    assert 'data-bm-build-switch' not in html


def test_build_switch_absent_when_build_is_none(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    _with_build(monkeypatch, None)
    model3d_helpers.add_model(db, 171, state='ready', tmp_path=tmp_path, triangles=42000)
    html = render(_set_detail(171, image=5))
    assert 'Can I build it?' not in html
    assert 'data-bm-build-switch' not in html


def test_build_complete_has_no_export_link(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    _with_build(monkeypatch, _build(percent=100, missing_lines=0, export_url=None))
    model3d_helpers.add_model(db, 172, state='ready', tmp_path=tmp_path, triangles=42000)
    html = render(_set_detail(172, image=5, copy_id=None))
    assert 'I can build all of this from my loose parts' in html
    assert 'Send missing to a wanted list' not in html
    assert 'href="/workbench/build-scout/172"' in html


def test_build_switch_carries_the_state_url_and_stage_keeps_its_attributes(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    _with_build(monkeypatch, _build(state_url='/models/build-state/173'))
    row = model3d_helpers.add_model(db, 173, state='ready', tmp_path=tmp_path, triangles=42000)
    html = render(_set_detail(173, image=5, copy_id=None))
    stage = re.search(r'<div class="bm-stage[^>]*>', html).group(0)
    assert f'data-model-url="/models/{row["id"]}.glb?v=' in stage
    assert 'data-model-triangles="42000"' in stage
    switch = re.search(r'<button[^>]*data-bm-build-switch[^>]*>', html).group(0)
    assert 'data-build-state-url="/models/build-state/173"' in switch
    assert 'aria-checked="false"' in switch and 'aria-pressed' not in switch
    assert 'data-bm-build-note hidden' in html


def test_build_card_share_button_sits_beside_the_sentence_and_names_the_set_read(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    _with_build(monkeypatch, _build(state_url='/models/build-state/174'))
    model3d_helpers.add_model(db, 174, state='ready', tmp_path=tmp_path, triangles=42000)
    html = render(_set_detail(174, image=5, copy_id=None))
    button = re.search(r'<button[^>]*data-bm-build-share[^>]*>', html).group(0)
    assert 'data-share-card="/models/sets/6085-1/share-card?model=' in button
    assert ' hidden' in button
    assert html.index('data-bm-build-note') < html.index('data-bm-build-share')


def _real_buildable(monkeypatch, available=517, total=631, lines=13):
    missing = total - available
    monkeypatch.setattr(
        model_views.models3d,
        'buildable',
        lambda db, model_id: {
            'percent': round(available / total * 100), 'parts_available': available, 'parts_total': total,
            'missing_parts': missing, 'missing_lines': lines if missing else 0, 'not_matched': 0, 'not_matched_lines': [],
            'export_url': '/workbench/build-scout/x/export' if missing else None,
        },
    )


@pytest.mark.parametrize('shape', ['wish', 'not_owned'])
def test_build_box_sits_below_the_3d_block_and_above_the_next_box(setpage_env, monkeypatch, shape):
    db, tmp_path, render = setpage_env
    _real_buildable(monkeypatch)
    model3d_helpers.add_model(db, 175, state='ready', tmp_path=tmp_path, triangles=42000)
    detail = _set_detail(175, wish=shape == 'wish', image=5, copy_id=None, photos=[_photo(1)])     # #1581, frames 160 and 162
    if shape == 'wish':
        detail.selected.entity = 'wish'                                          # a real wish selection
    else:
        detail.selected = None
    html = render(detail)
    soup = BeautifulSoup(html, 'html.parser')
    boxes = soup.select('.bm-build')
    assert len(boxes) == 1
    assert boxes[0].find_parent(class_='bm-hero-right') is not None             # in the right column, by containment
    assert boxes[0].find_parent(attrs={'data-bm-block': '3d'}) is None          # not inside the 3D block
    assert 'data-b-detail' in html and 'data-b-copy' not in html                # the page of a set without a copy
    box = html.index('class="bm-build"')
    assert boxes[0].find_previous_sibling(class_='bm-hero-model') is not None   # after the model, 24 px below its credit (#1607, frame 165)
    section = re.search(r'<section class="([^"]*)" data-bm-block="3d"', html)   # on the two-column page the block holds only its rows, if any
    assert section is None or 'bw-fold' not in section.group(1)                  # the plain, unfolded 3D block
    assert html.index('data-bm-strip') < box                     # below the picture row
    assert html.index('data-bm-play') < box                      # below the buttons
    assert html.index('class="bm-credit"') < box                 # below the credit
    right = html.index('class="bm-hero-right"')
    assert right < box < html.index('class="bc-detail-aside"')  # in the right column, above the aside's boxes
    assert html.count('class="bm-build"') == 1
    assert 'I can build 82 % of this from my loose parts' in html[box:]


@pytest.mark.parametrize('split', [False, True])
def test_play_build_and_open_3d_share_one_row_above_credit(setpage_env, split):
    from flask import render_template_string
    db, tmp_path, _ = setpage_env
    model3d_helpers.add_model(db, 207, state='ready', tmp_path=tmp_path, triangles=42000)
    detail = _set_detail(207, wish=True, image=5, copy_id=None, photos=[_photo(1)])
    detail.selected.entity = 'wish'
    app = _make_render_app()
    with app.test_request_context('/collection/item/207'):
        model3d = model_views.set_page_model(detail, request.args)
        html = render_template_string(
            "{% from 'web/toni/brickwork/model_hero.html' import model_hero_right with context %}"
            "{{ model_hero_right(detail, detail.selected, model3d, false, split=split) }}",
            detail=detail, model3d=model3d, split=split, csrf_token='csrf-test',
        )
    soup = BeautifulSoup(html, 'html.parser')
    plays = soup.select('button[data-bm-play]')
    assert len(plays) == 1
    opens = [a for a in soup.select('a.bm-ext-btn') if a.get_text(strip=True) == 'Open 3D view']
    assert len(opens) == 1
    row = plays[0].find_parent(class_='bm-open-row')
    assert row is not None
    assert opens[0].find_parent(class_='bm-open-row') is row
    credit = soup.select_one('.bm-credit')
    assert credit is not None
    assert any(el is credit for el in row.find_all_next(class_='bm-credit'))


def _answer(html):
    start = html.index('data-bm-build-note hidden')
    return html[start:html.index('Open in Build Scout', start)]


def test_build_answer_has_the_coverage_bar_and_count_line(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    _real_buildable(monkeypatch)
    model3d_helpers.add_model(db, 177, state='ready', tmp_path=tmp_path, triangles=42000)
    answer = _answer(render(_set_detail(177, wish=True, image=5, copy_id=None)))     # #1581 slice 3, frame 160
    assert 'I can build 82 % of this from my loose parts' in answer
    assert '<i class="bm-build-fill" style="width:81.9%"></i><i class="bm-build-rest"></i>' in answer
    assert '<p class="bm-build-count">517 of 631 parts · 114 missing in 13 lines</p>' in answer
    assert answer.index('bm-build-note') < answer.index('bm-build-bar') < answer.index('bm-build-count')
    assert 'Send missing to a wanted list' in answer


def test_build_answer_with_nothing_missing_has_a_full_bar(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    _real_buildable(monkeypatch, available=631, total=631)
    model3d_helpers.add_model(db, 178, state='ready', tmp_path=tmp_path, triangles=42000)
    answer = _answer(render(_set_detail(178, wish=True, image=5, copy_id=None)))     # frame 127, Nothing missing
    assert 'I can build all of this from my loose parts' in answer
    assert '<i class="bm-build-fill" style="width:100.0%"></i></span>' in answer
    assert 'bm-build-rest' not in answer
    assert '<p class="bm-build-count">631 of 631 parts</p>' in answer
    assert 'Send missing to a wanted list' not in answer


def test_build_count_line_says_one_line_and_groups_thousands(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    _real_buildable(monkeypatch, available=1203, total=1204, lines=1)
    model3d_helpers.add_model(db, 179, state='ready', tmp_path=tmp_path, triangles=42000)
    answer = _answer(render(_set_detail(179, wish=True, image=5, copy_id=None)))
    assert '<p class="bm-build-count">1,203 of 1,204 parts · 1 missing in 1 line</p>' in answer
    assert 'I can build 99 % of this from my loose parts' in answer             # round() gives 100; capped while parts are missing
    fill = float(re.search(r'class="bm-build-fill" style="width:([0-9.]+)%"', answer).group(1))
    assert fill < 100
    assert 'bm-build-rest' in answer


def test_build_percent_is_a_whole_number_and_capped_at_99(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 204, state='ready', tmp_path=tmp_path, triangles=42000)

    def stub_build(percent, missing_parts, missing_lines, available, total):
        monkeypatch.setattr(
            model_views.models3d,
            'buildable',
            lambda db, model_id: {
                'percent': percent, 'parts_available': available, 'parts_total': total,
                'missing_parts': missing_parts, 'missing_lines': missing_lines, 'not_matched': 0, 'not_matched_lines': [],
                'export_url': '/workbench/build-scout/x/export' if missing_lines else None,
            },
        )

    def note_of(answer):
        return BeautifulSoup(answer, 'html.parser').select_one('.bm-build-note').get_text()

    stub_build(99.6, missing_parts=1, missing_lines=1, available=999, total=1000)
    answer = _answer(render(_set_detail(204, wish=True, image=5, copy_id=None)))
    note = note_of(answer)
    assert 'I can build 99 % of this' in note
    assert '99.6' not in note and '100' not in note and '0.0' not in note

    stub_build(0.0, missing_parts=10, missing_lines=2, available=0, total=10)
    answer = _answer(render(_set_detail(204, wish=True, image=5, copy_id=None)))
    note = note_of(answer)
    assert 'I can build 0 % of this' in note
    assert '0.0' not in answer and '0.0' not in note

    stub_build(81.9, missing_parts=114, missing_lines=13, available=517, total=631)
    answer = _answer(render(_set_detail(204, wish=True, image=5, copy_id=None)))
    note = note_of(answer)
    assert 'I can build 82 % of this' in note
    assert '81.9' not in note and '0.0' not in note

    stub_build(100.0, missing_parts=0, missing_lines=0, available=631, total=631)
    answer = _answer(render(_set_detail(204, wish=True, image=5, copy_id=None)))
    note = note_of(answer)
    assert note == 'I can build all of this from my loose parts'
    assert '0.0' not in note


def _stub_sections(monkeypatch):
    monkeypatch.setattr(
        model_views.models3d,
        'sections',
        lambda _db, model_id, copy_id=None: {
            'model_id': model_id,
            'copy_id': copy_id,
            'sections': [{'sub': 1, 'status': 'complete', 'label': 'Tower'}],
            'section_of': [None, 0],
        },
    )


def _sections_rows(html):
    soup = BeautifulSoup(html, 'html.parser')
    return [
        row for row in soup.select('a.bm-section-row')
        if row.select_one('.bm-section-row-t') and row.select_one('.bm-section-row-t').get_text() == 'Sections'
    ]


@pytest.mark.parametrize('shape', ['wish', 'not_owned'])
def test_sections_row_present_once_in_split_set_page(setpage_env, monkeypatch, shape):
    db, tmp_path, render = setpage_env
    _real_buildable(monkeypatch)
    _stub_sections(monkeypatch)
    model3d_helpers.add_model(db, 205, state='ready', tmp_path=tmp_path, triangles=42000)
    detail = _set_detail(205, wish=shape == 'wish', image=5, copy_id=None, photos=[_photo(1)])
    if shape == 'wish':
        detail.selected.entity = 'wish'
    else:
        detail.selected = None
    rows = _sections_rows(render(detail))
    assert len(rows) == 1
    assert rows[0].find_parent(attrs={'data-bm-block': '3d'}) is not None


@pytest.mark.parametrize('split', [False, True])
def test_sections_row_position_in_non_split_and_split(setpage_env, monkeypatch, split):
    from flask import render_template_string
    db, tmp_path, _ = setpage_env
    _real_buildable(monkeypatch)
    _stub_sections(monkeypatch)
    model3d_helpers.add_model(db, 206, state='ready', tmp_path=tmp_path, triangles=42000)
    detail = _set_detail(206, wish=True, image=5, copy_id=None, photos=[_photo(1)])
    detail.selected.entity = 'wish'
    app = _make_render_app()
    with app.test_request_context('/collection/item/206'):
        model3d = model_views.set_page_model(detail, request.args)
        html = render_template_string(
            "{% from 'web/toni/brickwork/model_hero.html' import model_hero_left, model_hero_right with context %}"
            "{% if split %}{{ model_hero_left(detail, model3d, false) }}{% endif %}"
            "{{ model_hero_right(detail, detail.selected, model3d, false, split=split) }}",
            detail=detail, model3d=model3d, split=split, csrf_token='csrf-test',
        )
    rows = _sections_rows(html)
    assert len(rows) == 1
    if split:
        assert rows[0].find_parent(attrs={'data-bm-block': '3d'}) is not None
    else:
        sections_pos = html.index('<span class="bm-section-row-t">Sections</span>')
        assert html.index('class="bm-build"') < html.index('data-bm-build-share') < html.index('Open in Build Scout') < sections_pos


def test_build_box_css_rule_and_its_hide_rule_exist():
    css = (Path(__file__).resolve().parents[1] / 'static/web/toni/bw-model3d.css').read_text()
    assert re.search(r'(?m)^\.bm-build \{[^}]*border-top:', css)
    assert re.search(r'(?m)^\.bm-hero-right:has\(\[data-bm-group="model"\]\[hidden\]\) \.bm-build \{\s*display: none;', css)


def test_build_box_absent_on_a_copys_page(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    _real_buildable(monkeypatch)
    model3d_helpers.add_model(db, 176, state='ready', tmp_path=tmp_path, triangles=42000)
    db.execute("INSERT INTO copy (id, item_id, archived_at) VALUES ('7', 176, NULL)")
    db.commit()
    html = render(_set_detail(176, image=5, photos=[_photo(1)]), query='?copy=7')
    assert 'data-bm-group="model"' in _model_column(html)
    assert 'class="bm-build"' not in html
    assert 'Can I build it?' not in html


def test_pending_model_when_nothing_missing(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    monkeypatch.setattr('brickwork.web.models_setup.missing', lambda _paths: [])
    monkeypatch.setattr('brickwork.web.models_setup.show', lambda _paths: False)
    monkeypatch.setattr('brickwork.web.catalogue_jobs.read', lambda _paths: None)
    model3d_helpers.add_model(db, 163, state='pending', tmp_path=tmp_path)
    detail = _set_detail(163)
    state = model_views.set_page_model(detail, {})
    assert state['setup3d'] is None
    assert 'This 3D model is still being converted.' in render(detail)


_LIBRARY_TEXT = '3D models cannot be shown yet: the LDraw parts library is not on this server.'
_CATALOGUE_TEXT = 'Missing parts cannot be shown in 3D yet: your catalogue has no LDraw part numbers.'


def _setup3d_env(monkeypatch, *, missing=('catalogue',), writable=True, job=None, read_only=False):
    monkeypatch.setattr('brickwork.web.models_setup.missing', lambda _paths: list(missing))
    monkeypatch.setattr('brickwork.web.models_setup.show', lambda _paths: writable)
    monkeypatch.setattr('brickwork.web.models_setup.can_fetch', lambda: writable)
    monkeypatch.setattr('brickwork.web.catalogue_jobs.read', lambda _paths: job)
    monkeypatch.setattr(model_views, 'read_only', lambda: read_only)
    monkeypatch.setattr('brickwork.store4.ldraw.hint_due', lambda db: True)


def _ready_hint_html(setpage_env, item_id):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, item_id, state='ready', tmp_path=tmp_path, triangles=42000)
    return render(_set_detail(item_id, image=5), query='?copy=7')


def test_ready_model_catalogue_hint_has_the_start_button(setpage_env, monkeypatch):
    _setup3d_env(monkeypatch)
    html = _ready_hint_html(setpage_env, 190)
    assert 'data-setup3d="missing"' in html
    assert _CATALOGUE_TEXT in html
    assert 'data-setup3d-start' in html
    assert 'name="action" value="setup3d"' in html
    assert 'action="/manage/catalogue"' in html


def test_ready_model_catalogue_hint_read_only_has_no_button(setpage_env, monkeypatch):
    _setup3d_env(monkeypatch, writable=False, read_only=True)
    html = _ready_hint_html(setpage_env, 191)
    assert _CATALOGUE_TEXT in html
    assert 'This installation is read-only, so it cannot be set up here.' in html
    assert 'data-setup3d-start' not in html


def test_ready_model_with_nothing_missing_has_no_setup3d(setpage_env, monkeypatch):
    _setup3d_env(monkeypatch, missing=())
    html = _ready_hint_html(setpage_env, 192)
    assert 'bm-setup3d' not in html


def test_set_without_model_and_something_missing_stays_quiet(setpage_env, monkeypatch):
    _setup3d_env(monkeypatch)
    db, tmp_path, render = setpage_env
    html = render(_set_detail(193), query='?copy=7')
    assert 'bm-setup3d' not in html


def test_pending_model_running_has_no_button(setpage_env, monkeypatch):
    job = {'kind': 'setup3d', 'state': 'running', 'steps': ['Downloading the LDraw parts library'], 'step': 0}
    _setup3d_env(monkeypatch, missing=('library',), job=job)
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 194, state='pending', tmp_path=tmp_path)
    html = render(_set_detail(194))
    assert 'data-setup3d="running"' in html
    assert '3D models are being set up. Now: Downloading the LDraw parts library.' in html
    assert 'data-setup3d-start' not in html


def test_pending_model_failed_names_the_step_and_offers_try_again(setpage_env, monkeypatch):
    job = {'kind': 'setup3d', 'state': 'failed', 'steps': ['Downloading', 'Building the catalogue'], 'step': 1}
    _setup3d_env(monkeypatch, missing=('catalogue',), job=job)
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 195, state='pending', tmp_path=tmp_path)
    html = render(_set_detail(195))
    assert 'data-setup3d="failed"' in html
    assert 'Setting up 3D models stopped at: Building the catalogue. It is not finished.' in html
    assert 'data-setup3d-start' in html
    assert 'Try again' in html


def test_pending_model_fetching_switched_off_has_no_button(setpage_env, monkeypatch):
    _setup3d_env(monkeypatch, missing=('library',), writable=False)
    monkeypatch.setattr('brickwork.web.model_views.omr_source.adapter', lambda: None)
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 196, state='pending', tmp_path=tmp_path)
    html = render(_set_detail(196))
    assert _LIBRARY_TEXT in html
    assert 'Fetching 3D models is switched off on this server.' in html
    assert 'data-setup3d-start' not in html


def _stuck_steps(stuck_step):
    return {
        'kind': 'steps',
        'model_id': 1,
        'copy_id': '7',
        'steps': [
            {'step': 0, 'subs': [], 'parts': [{'item_id': 1, 'color_id': 1, 'count': 3, 'missing': 0, 'have': 3}], 'untied': 1},
            {'step': 1, 'subs': [], 'parts': [{'item_id': 2, 'color_id': 1, 'count': 2, 'missing': 1, 'have': 1}], 'untied': 0},
            {'step': 2, 'subs': [], 'parts': [{'item_id': 3, 'color_id': 1, 'count': 4, 'missing': 0, 'have': 4}], 'untied': 0},
        ],
        'first_stuck_step': stuck_step,
    }


def _row_html(html):
    return re.search(r'<a class="bm-section-row" href="([^"]*)"><span class="bm-section-row-t">Build until stuck</span>(.*?)</a>', html, re.DOTALL)


def test_stuck_row_sentence_equals_the_building_instructions_callout(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 200, state='ready', tmp_path=tmp_path, triangles=42000)
    result = _stuck_steps(1)
    monkeypatch.setattr(model_views.models3d, 'steps', lambda _db, model_id, copy_id=None, **kw: result)
    page_html = render(_set_detail(200, image=5, copy_id='7', progress={"missing": 2, "total": 10, "found": 8, "to_check": 0, "missing_pieces": 2, "damaged_pieces": 0}), query='?copy=7')
    row = _row_html(page_html)
    assert row is not None
    sentence = "Step 1 of 3, 4 of the model's 10 pieces."
    assert sentence in row.group(2).replace('&#39;', "'")
    assert 'tab=steps' in row.group(1) and 'step=1' in row.group(1)

    view_app = Flask(__name__)
    view_bp = Blueprint('web', __name__)
    view_bp.add_url_rule('/collection/item/<int:item_id>/3d', 'bw_model_full_view', lambda item_id: '')
    view_app.register_blueprint(view_bp)
    with view_app.test_request_context('/'):
        data = model_views._build_steps_view_data(
            result, {}, has_copy=True, raw_step=None, item_id=200, link_args={}, form_hidden=[], choice='whole',
        )
    callouts = [e['callout'] for e in data['steps'] if e['callout'] and e['callout']['kind'] == 'before_stuck']
    assert [c['body'] for c in callouts] == [sentence]


def test_stuck_row_for_a_copy_stuck_in_step_1_opens_step_1(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 201, state='ready', tmp_path=tmp_path, triangles=42000)
    monkeypatch.setattr(model_views.models3d, 'steps', lambda _db, model_id, copy_id=None, **kw: _stuck_steps(0))
    row = _row_html(render(_set_detail(201, image=5, copy_id='7', progress={"missing": 2, "total": 10, "found": 8, "to_check": 0, "missing_pieces": 2, "damaged_pieces": 0}), query='?copy=7'))
    assert row is not None
    assert 'Step 1 already lacks parts.' in row.group(2)
    assert 'tab=steps' in row.group(1) and 'step=1' in row.group(1)


def test_no_stuck_row_without_a_stuck_step_a_copy_or_steps(setpage_env, monkeypatch):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 202, state='ready', tmp_path=tmp_path, triangles=42000)
    monkeypatch.setattr(model_views.models3d, 'steps', lambda _db, model_id, copy_id=None, **kw: _stuck_steps(None))
    assert _row_html(render(_set_detail(202, image=5, copy_id='7'), query='?copy=7')) is None
    monkeypatch.setattr(model_views.models3d, 'steps', lambda _db, model_id, copy_id=None, **kw: _stuck_steps(1))
    assert _row_html(render(_set_detail(202, image=5, copy_id=None))) is None
    monkeypatch.setattr(model_views.models3d, 'steps', lambda _db, model_id, copy_id=None, **kw: None)
    assert _row_html(render(_set_detail(202, image=5, copy_id='7'), query='?copy=7')) is None


def test_stuck_summary_numbers():
    summary = model_views._stuck_summary(_stuck_steps(2))
    assert (summary['number'], summary['last'], summary['total'], summary['built'], summary['total_pieces']) == (3, 2, 3, 6, 10)
    assert summary['sentence'] == "Step 2 of 3, 6 of the model's 10 pieces."
    assert model_views._stuck_summary(_stuck_steps(99)) is None
    assert model_views._stuck_summary(None) is None


def test_sections_sentence_examples():
    two = [
        {'sub': 1, 'status': 'missing', 'missing': 3, 'damaged': 0, 'label': 'Tower: 3 missing'},
        {'sub': 2, 'status': 'missing', 'missing': 1, 'damaged': 0, 'label': 'Gate: 1 missing'},
    ]
    assert model_views._sections_sentence(two) == 'Tower: 3 missing. Gate: 1 missing.'

    five = [
        {'sub': 1, 'status': 'damaged', 'missing': 0, 'damaged': 1, 'label': 'Wall: 1 damaged'},
        {'sub': 2, 'status': 'missing', 'missing': 2, 'damaged': 0, 'label': 'Gate: 2 missing'},
        {'sub': 3, 'status': 'missing', 'missing': 3, 'damaged': 0, 'label': 'Tower: 3 missing'},
        {'sub': 4, 'status': 'damaged', 'missing': 0, 'damaged': 2, 'label': 'Bridge: 2 damaged'},
        {'sub': 5, 'status': 'damaged', 'missing': 0, 'damaged': 1, 'label': 'Keep: 1 damaged'},
    ]
    assert model_views._sections_sentence(five) == (
        'Tower: 3 missing. Gate: 2 missing. Wall: 1 damaged. And 2 more incomplete.'
    )

    one = [{'sub': 1, 'status': 'missing', 'missing': 1, 'damaged': 0, 'label': 'Tower: 1 missing'}]
    assert model_views._sections_sentence(one) == 'Tower: 1 missing.'


def test_sections_sentence_complete_no_copy_and_untied():
    assert model_views._sections_sentence([]) is None
    assert model_views._sections_sentence([
        {'sub': 1, 'status': 'complete', 'missing': 0, 'damaged': 0, 'label': 'Tower: complete'},
    ]) is None
    assert model_views._sections_sentence([
        {'sub': 1, 'status': 'complete', 'label': 'Tower'},
        {'sub': 2, 'status': 'untied', 'label': 'Gate'},
    ]) is None
    assert model_views._sections_sentence([
        {'sub': 1, 'status': 'untied', 'missing': 0, 'damaged': 0, 'label': "Gate: not on the set's list"},
        {'sub': 2, 'status': 'complete', 'missing': 0, 'damaged': 0, 'label': 'Wall: complete'},
        {'sub': 3, 'status': 'missing', 'missing': 1, 'damaged': 0, 'label': 'Tower: 1 missing'},
    ]) == 'Tower: 1 missing.'


def test_sections_set_page_none_when_empty_or_missing(setpage_env, monkeypatch):
    db, tmp_path, _ = setpage_env
    model3d_helpers.add_model(db, 180, state='ready', tmp_path=tmp_path, triangles=42000)
    app = _make_render_app()
    detail = _set_detail(180)

    monkeypatch.setattr(
        model_views.models3d,
        'sections',
        lambda _db, model_id, copy_id=None: {'model_id': model_id, 'copy_id': copy_id, 'sections': [], 'section_of': [None]},
    )
    with app.test_request_context('/collection/item/180'):
        assert model_views.set_page_model(detail, {})['sections'] is None

    monkeypatch.setattr(model_views.models3d, 'sections', lambda _db, model_id, copy_id=None: None)
    with app.test_request_context('/collection/item/180'):
        assert model_views.set_page_model(detail, {})['sections'] is None


def test_sections_set_page_with_copy_and_without_copy(setpage_env, monkeypatch):
    db, tmp_path, _ = setpage_env
    model3d_helpers.add_model(db, 181, state='ready', tmp_path=tmp_path, triangles=42000)
    app = _make_render_app()
    seen_copies = []

    def fake_sections(_db, model_id, copy_id=None):
        seen_copies.append(copy_id)
        if copy_id is None:
            return {
                'model_id': model_id,
                'copy_id': None,
                'sections': [
                    {'sub': 1, 'status': 'complete', 'label': 'Tower'},
                    {'sub': 2, 'status': 'untied', 'label': 'Gate'},
                ],
                'section_of': [None, 0, 1],
            }
        return {
            'model_id': model_id,
            'copy_id': copy_id,
            'sections': [
                {'sub': 1, 'status': 'missing', 'missing': 3, 'damaged': 0, 'label': 'Tower: 3 missing'},
                {'sub': 2, 'status': 'missing', 'missing': 1, 'damaged': 0, 'label': 'Gate: 1 missing'},
                {'sub': 3, 'status': 'complete', 'missing': 0, 'damaged': 0, 'label': 'Wall: complete'},
            ],
            'section_of': [None, 0, 1, 2],
        }

    monkeypatch.setattr(model_views.models3d, 'sections', fake_sections)
    with app.test_request_context('/collection/item/181?copy=7'):
        page_with_copy = model_views.set_page_model(_set_detail(181, copy_id='7'), {'copy': '7'})
    assert page_with_copy['sections'] == {'sentence': 'Tower: 3 missing. Gate: 1 missing.'}

    with app.test_request_context('/collection/item/181'):
        page_no_copy = model_views.set_page_model(_set_detail(181, copy_id=None), {})
    assert page_no_copy['sections'] == {'sentence': None}
    assert seen_copies == ['7', None]


def test_a_sub_model_view_offers_no_build_until_stuck():
    """A sub-model's steps are a filtered list, so its step 1 is not the model's: the button and the step-1 block stay out."""
    view_app = Flask(__name__)
    view_bp = Blueprint('web', __name__)
    view_bp.add_url_rule('/collection/item/<int:item_id>/3d', 'bw_model_full_view', lambda item_id: '')
    view_app.register_blueprint(view_bp)
    with view_app.test_request_context('/'):
        data = model_views._build_steps_view_data(
            _stuck_steps(0), {}, has_copy=True, raw_step=None, item_id=200, link_args={}, form_hidden=[], choice='2',
        )
    assert data['stuck'] is None


def _fold_key_3d(html):
    m = re.search(r'aria-controls="bw-box-model3d">In the 3D model.*?(?:<span class="bw-fold-key">([^<]*)</span>)?</button>', html, re.DOTALL)
    assert m is not None
    return m.group(1)


_CHECKED = {"known": True, "total": 10, "found": 8, "to_check": 0, "missing_pieces": 2, "damaged_pieces": 0, "missing": 2, "lines": 3, "checked_lines": 3}


def test_3d_fold_key_on_the_set_page(setpage_env, monkeypatch):      # #1577, frame 168
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 203, state='ready', tmp_path=tmp_path, triangles=42000)
    monkeypatch.setattr(model_views.models3d, 'steps', lambda _db, model_id, copy_id=None, **kw: _stuck_steps(2))
    assert _fold_key_3d(render(_set_detail(203, image=5, copy_id='7', progress=_CHECKED), query='?copy=7')) == 'step 2 of 3'
    monkeypatch.setattr(model_views.models3d, 'steps', lambda _db, model_id, copy_id=None, **kw: _stuck_steps(0))
    assert _fold_key_3d(render(_set_detail(203, image=5, copy_id='7', progress=_CHECKED), query='?copy=7')) == 'stuck at step 1'
    monkeypatch.setattr(model_views.models3d, 'steps', lambda _db, model_id, copy_id=None, **kw: _stuck_steps(None))
    whole = dict(_CHECKED, missing=0, missing_pieces=0)
    assert _fold_key_3d(render(_set_detail(203, image=5, copy_id='7', progress=whole), query='?copy=7')) == 'all 3 steps'
    unchecked = dict(whole, known=False)
    assert _fold_key_3d(render(_set_detail(203, image=5, copy_id='7', progress=unchecked), query='?copy=7')) is None
    partly = dict(whole, checked_lines=1)
    assert _fold_key_3d(render(_set_detail(203, image=5, copy_id='7', progress=partly), query='?copy=7')) is None


@pytest.mark.parametrize('image,model,named', [(5, False, True), (None, False, False), (5, True, False)], ids=['picture', 'no_picture', 'model'])
def test_the_large_picture_is_named_in_the_head(setpage_env, image, model, named):
    """#1778: the large picture stands behind the whole part list, so the head names it. Without a picture, or with the 3D model on the
    stage, there is nothing to name."""
    db, tmp_path, render = setpage_env
    detail = _set_detail(101, image=image, copy_id=None, photos=[])
    detail.selected = None
    if model:
        model3d_helpers.add_model(db, 101, state='ready', tmp_path=tmp_path, triangles=42000)
    soup = BeautifulSoup(render(detail), 'html.parser')
    assert [a['href'] for a in soup.select('link[rel=preload][as=image]')] == (['/image/5'] if named else [])
