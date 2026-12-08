"""Tests for the set page's 3D model hero (`model_views.set_page_model` and `bw_collection_detail.html`)."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import contextlib
import re
import sqlite3
from types import SimpleNamespace

from flask import Blueprint, Flask, render_template, request
from jinja2 import ChoiceLoader, DictLoader, FileSystemLoader
from markupsafe import Markup
import pytest

from brickwork.web import model_views
from brickwork.web.ui import bw_static
from tests import model3d_helpers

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
    converted_at TEXT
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
        '{% macro picture(detail, hero=false) %}<div class="bc-picture"><img src="/pic.png" alt=""></div>{% endmacro %}',
        '{% macro identity(detail, heading=false) %}<span class="mono">{{ detail.number_text }}</span>{% endmacro %}',
        '{% macro status(value) %}<span class="bc-status">{{ value }}</span>{% endmacro %}',
        '{% macro copy_head(detail) %}<div class="bc-copy-head"></div>{% endmacro %}',
    ]
    for name in (
        'colour_chip', 'link', 'record', 'toolbar', 'feedback', 'info', 'wanted',
        'wish_tag', 'wish_answer', 'prices_card', 'matching', 'consists', 'edit',
        'part_list', 'retired_note',
    ):
        noop_macros.append(f'{{% macro {name}(a=none, b=none, c=none, d=none) %}}{{% endmacro %}}')
    return match.group(0) + ''.join(noop_macros)


def _make_render_app():
    overrides = {
        'web/toni/base.html': '{% block title %}{% endblock %}{% block page_assets %}{% endblock %}{% block main %}{% endblock %}',
        'web/toni/brickwork/collection_modules.html': _collection_modules_stub(),
        'web/toni/brickwork/value_module.html': '{% macro value_card(v=none) %}{% endmacro %}',
        'web/toni/brickwork/sell_module.html': '{% macro sell_card(s=none) %}{% endmacro %}',
        'web/toni/brickwork/identity_modules.html': (
            '{% macro notice(d=none) %}{% endmacro %}'
            '{% macro unidentified(d=none) %}{% endmacro %}'
            '{% macro links_card(d=none) %}{% endmacro %}'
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
    app.jinja_env.globals.update(
        bw_static=bw_static,
        toni_icon=lambda name: Markup(f'<svg data-icon="{name}"></svg>'),
        toni_nowrap_tail=lambda text: text,
        toni_part_name=lambda text: text,
    )
    web_bp = Blueprint('web', __name__)
    web_bp.add_url_rule('/collection/<kind>', 'bw_collection', lambda kind: '')
    web_bp.add_url_rule('/models/copy-state/<copy_id>', 'bw_model_copy_state', lambda copy_id: '')
    web_bp.add_url_rule('/collection/wishes', 'bw_collection_wishes', lambda: '')
    web_bp.add_url_rule('/collection/item/<int:item_id>', 'bw_collection_item', lambda item_id: '')
    web_bp.add_url_rule('/collection/write/<action>', 'bw_collection_write', lambda action: '')
    app.register_blueprint(web_bp)
    return app


def _set_detail(item_id=101, *, wish=False, item_type='S'):
    return SimpleNamespace(
        item_id=item_id,
        item_type=item_type,
        name="Black Monarch's Castle",
        number_text='6085-1',
        item_no='6085-1',
        wish=wish,
        unidentified=False,
        colour_choices=None,
        external_links=[('BrickLink', 'https://example.invalid/bl')],
        selected=SimpleNamespace(
            entity='copy',
            id=7,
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
        year=1988,
    )


@pytest.fixture()
def setpage_env(tmp_path, monkeypatch):
    db = sqlite3.connect(':memory:')
    db.execute(_CREATE_SET_MODEL_SQL)
    db.commit()

    @contextmanager
    def _open_db():
        yield db

    monkeypatch.setattr(model_views, '_db', _open_db)
    monkeypatch.setattr('brickwork.store4.ldraw.has_rows', lambda db: True)
    monkeypatch.setattr(model3d_helpers, 'media_root', lambda _db: tmp_path)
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


def test_pending_state_shows_preparing_note_without_viewer_assets(setpage_env):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 103, state='pending', tmp_path=tmp_path)
    html = render(_set_detail(103))
    assert '3D model is being prepared.' in html
    assert 'bw-model3d.js' not in html
    assert 'importmap' not in html


def test_failed_and_found_match_never_checked_html(setpage_env):
    db, tmp_path, render = setpage_env
    clean = re.sub(r'data-csrf="[^"]*"', 'data-csrf="CSRF"', render(_set_detail(104)))

    model3d_helpers.add_model(db, 105, state='failed', tmp_path=tmp_path)
    failed = re.sub(r'data-csrf="[^"]*"', 'data-csrf="CSRF"', render(_set_detail(105)))

    model3d_helpers.add_model(db, 106, state='found', tmp_path=tmp_path)
    found = re.sub(r'data-csrf="[^"]*"', 'data-csrf="CSRF"', render(_set_detail(106)))

    assert failed == clean
    assert found == clean
    assert model_views.set_page_model(_set_detail(104, wish=True), None) is None
    assert model_views.set_page_model(_set_detail(104, item_type='M'), None) is None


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
    assert '<span class="bm-flag">Alternate build</span>' in html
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


def test_a_cc0_header_line_links_cc0(monkeypatch):
    from brickwork.web import model_views
    row = {'id': 1, 'state': 'ready', 'licence': 'Marked with CC0 1.0 : see CAreadme.txt', 'triangles': 10, 'converted_at': None, 'flags': []}
    monkeypatch.setattr(model_views, '_db', lambda: contextlib.nullcontext(None))
    monkeypatch.setattr(model_views.models3d, 'for_item', lambda db, item_id: [row])
    monkeypatch.setattr(model_views.models3d, 'main', lambda db, item_id: row)
    page = model_views.set_page_model({'item_type': 'S', 'item_id': 1}, {})
    assert (page['licence'], page['licence_url']) == ('CC0', 'https://creativecommons.org/publicdomain/zero/1.0/')
