"""Tests for the set page 3D hero copy state (#1101 slice 4)."""
from contextlib import contextmanager
import json
from pathlib import Path
import re
import sqlite3

from flask import Flask
from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader

from brickwork.core import models3d
from brickwork.web import model_views
from brickwork.web.views import web_page

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / 'templates'


class _FakeModels3d:
    HERO_MAX_TRIANGLES = 100_000

    def __init__(self, rows, placements_by_model=None, copy_states=None):
        self._rows = list(rows)
        self._placements = placements_by_model or {}
        self._copy_states = copy_states or {}

    def for_item(self, db, item_id, **_kw):
        return [r for r in self._rows if r['item_id'] == item_id]

    def main(self, db, item_id):
        ready = [r for r in self.for_item(db, item_id) if r['state'] == 'ready']
        return ready[0] if ready else None

    def get(self, db, model_id, **_kw):
        return next((r for r in self._rows if r['id'] == model_id), None)

    def placements(self, db, model_id):
        return self._placements.get(model_id)

    def copy_state(self, db, copy_id, model_id):
        return self._copy_states.get((str(copy_id), model_id))

    def sections(self, db, model_id, copy_id=None):
        return None

    def steps(self, *args, **kwargs):
        return None

    def still_path(self, db, model_id):
        return None

    def converted_digits(self, row):
        return models3d.converted_digits(row)


def _make_db():
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.execute('CREATE TABLE copy(id TEXT PRIMARY KEY, item_id INTEGER, archived_at TEXT)')
    db.execute("INSERT INTO copy(id, item_id, archived_at) VALUES('c1', 10, NULL)")
    db.execute("INSERT INTO copy(id, item_id, archived_at) VALUES('c_arch', 10, '2026-01-01T00:00:00Z')")
    return db


@contextmanager
def _db_ctx(db):
    yield db


def _render_detail(detail, model3d, url_for=None):
    stubs = {
        'web/toni/base.html': '{% block page_assets %}{% endblock %}{% block main %}{% endblock %}',
        'web/toni/web/bw_first_run.html': '{% macro needs_key(k, m=false) %}{% endmacro %}',
        'web/toni/brickwork/value_module.html': '{% macro value_card(v, fold=false) %}{% endmacro %}',
        'web/toni/brickwork/sell_module.html': '{% macro sell_card(v, fold=false) %}{% endmacro %}',
        'web/toni/brickwork/identity_modules.html': '{% macro notice(d) %}{% endmacro %}{% macro unidentified(d) %}{% endmacro %}{% macro links_card(d, fold=false) %}{% endmacro %}',
        'web/toni/brickwork/figure_detail.html': '{% macro status_card(d) %}{% endmacro %}{% macro components(d) %}{% endmacro %}{% macro used_sets(d) %}{% endmacro %}{% macro figure_matching(d) %}{% endmacro %}{% macro figure_wanted(d) %}{% endmacro %}{% macro figure_info(d) %}{% endmacro %}',
        'web/toni/brickwork/figure_comparison.html': '{% macro card(d) %}{% endmacro %}',
    }
    env = Environment(
        loader=ChoiceLoader([DictLoader(stubs), FileSystemLoader(str(TEMPLATES_DIR))]),
        autoescape=True,
    )
    def _url_for(endpoint, **kw):
        if endpoint == 'web.bw_copy_share_card':
            return f"/models/copies/{kw['copy_id']}/share-card"
        if endpoint == 'web.bw_set_share_card':
            return f"/models/sets/{kw['no']}/share-card"
        return f'/{endpoint}'

    env.globals.update(
        url_for=url_for if url_for is not None else _url_for,
        bw_static=lambda p: f'/static/{p}',
        toni_part_name=lambda s: s or '',
        toni_nowrap_tail=lambda s: s or '',
        toni_icon=lambda n: '',
        bw_picture_attrs=lambda img, sizes='': '',
        bw_picture_preload=lambda img: '',
        bw_hero_sizes='',
        config={},
        toni_money=lambda v, c='', fixed=False: str(v),
        bw_age=lambda a: str(a),
        toni_plural=lambda n, w: f'{n} {w}{"" if n == 1 else "s"}',
        bw_defects=lambda m, d: '',
        bw_key_missing=lambda k: False,
        can_edit=False,
        csrf_token='tok',
        title='Sets',
        choices={'flags': [], 'system_flags': [], 'places': [], 'storages': [], 'lots': [], 'colours': []},
    )
    env.tests['plain_day'] = lambda v: True
    tpl = env.get_template('web/toni/web/bw_collection_detail.html')
    return tpl.render(detail=detail, model3d=model3d)


def _hero(detail, args):
    """`set_page_model` inside a request of an app that has the web routes, as the set page calls it."""
    app = Flask(__name__)
    app.register_blueprint(web_page)
    with app.test_request_context('/'):
        return model_views.set_page_model(detail, args)


def _set_detail(selected=None, missing_pieces=0, consists=None):
    return {
        'item_type': 'S',
        'item_id': 10,
        'item_no': '1000-1',
        'number_text': '1000-1',
        'name': 'Test Set',
        'wish': False,
        'unidentified': False,
        'selected': selected,
        'instances': [selected] if selected else [],
        'external_links': [],
        'source': None,
        'part_list': None,
        'part_list_grouping': 'none',
        'part_groups': [],
        'condition_prices': [],
        'valuation_prices': [],
        'price_records': [],
        'price_history': None,
        'partout': None,
        'retail': None,
        'retail_saving': None,
        'sell': None,
        'value': None,
        'properties': {},
        'category': 'Town',
        'year': 2020,
        'progress': {
            'known': True,
            'total': 5,
            'missing': missing_pieces,
            'missing_pieces': missing_pieces, 'found': 5 - missing_pieces, 'to_check': 0,
            'damaged_pieces': 0,
            'missing_lines': 1 if missing_pieces else 0,
            'can_take': None,
            'different': len(consists or []),
            'lines': len(consists or []),
            'checked_lines': len(consists or []),
            'checked': 5 - missing_pieces,
            'check_recorded': True,
            'spare_lines': 0,
        },
        'figure_progress': {'present': 0, 'total': 0},
        'consists': consists or [],
    }


def test_stage_has_state_url_with_copy_and_omits_switch_without_copy_or_when_complete(monkeypatch):
    db = _make_db()
    fake = _FakeModels3d(
        rows=[{'id': 7, 'item_id': 10, 'state': 'ready', 'glb_path': 'data/models/7.glb', 'converted_at': '2026-01-01T00:00:00Z', 'triangles': 100}],
        placements_by_model={7: [(101, 1), (101, 1, 'with'), (999, None, 0), None]},
    )
    monkeypatch.setattr(model_views, '_db', lambda: _db_ctx(db))
    monkeypatch.setattr(model_views, 'models3d', fake)

    copy_sel = {'entity': 'copy', 'id': 'c1', 'name': 'Test Set', 'item_no': '1000-1', 'item_type': 'S', 'quantity': 1, 'label': 'Copy 1', 'completeness': 'incomplete', 'condition': 'used', 'flags': []}
    detail_with_copy = _set_detail(selected=copy_sel, missing_pieces=2)
    m3d_copy = _hero(detail_with_copy, {'copy': 'c1'})
    assert m3d_copy['state_url'] == '/models/copy-state/c1?model=7'
    html_copy = _render_detail(detail_with_copy, m3d_copy)
    assert 'data-state-url="/models/copy-state/c1?model=7"' in html_copy
    assert 'data-bm-missing-switch' in html_copy
    assert 'Missing 2' in html_copy

    detail_no_copy = _set_detail(selected={'entity': 'reference', 'id': None, 'name': 'Test Set', 'item_no': '1000-1', 'item_type': 'S', 'quantity': 1, 'flags': []}, missing_pieces=0)
    m3d_none = _hero(detail_no_copy, {})
    assert m3d_none['state_url'] is None
    html_none = _render_detail(detail_no_copy, m3d_none)
    assert 'data-state-url' not in html_none
    assert 'data-bm-missing-switch' not in html_none

    complete_sel = {'entity': 'copy', 'id': 'c1', 'name': 'Test Set', 'item_no': '1000-1', 'item_type': 'S', 'quantity': 1, 'label': 'Copy 1', 'completeness': 'complete', 'condition': 'used', 'flags': []}
    detail_complete = _set_detail(selected=complete_sel, missing_pieces=0)
    m3d_complete = _hero(detail_complete, {'copy': 'c1'})
    html_complete = _render_detail(detail_complete, m3d_complete)
    assert 'data-state-url="/models/copy-state/c1?model=7"' in html_complete
    assert 'data-bm-missing-switch' not in html_complete


def test_missing_line_carries_data_instances_only_when_model_holds_part(monkeypatch):
    db = _make_db()
    fake = _FakeModels3d(
        rows=[{'id': 7, 'item_id': 10, 'state': 'ready', 'glb_path': 'data/models/7.glb', 'converted_at': '2026-01-01T00:00:00Z', 'triangles': 100}],
        placements_by_model={7: [(101, 1), (202, 2), (101, 1, 'with'), (404, None, 0), None]},
    )
    monkeypatch.setattr(model_views, '_db', lambda: _db_ctx(db))
    monkeypatch.setattr(model_views, 'models3d', fake)

    row_in_model = {
        'id': 1, 'item_type': 'P', 'item_id': 101, 'color_id': 1, 'color_name': 'White',
        'rgb': 'FFFFFF', 'ink': '#000', 'item_no': '3001', 'number_text': '3001',
        'name': 'Brick 2 x 4', 'quantity': 2, 'missing': 1, 'damaged': 0, 'deficit': 1,
        'can_take': 0, 'minifig_no': None, 'unresolved': False, 'unidentified': False, 'contexts': [],
    }
    row_not_in_model = {
        'id': 2, 'item_type': 'P', 'item_id': 303, 'color_id': 5, 'color_name': 'Red',
        'rgb': 'C91A09', 'ink': '#fff', 'item_no': '3023', 'number_text': '3023',
        'name': 'Plate 1 x 2', 'quantity': 1, 'missing': 1, 'damaged': 0, 'deficit': 1,
        'can_take': 0, 'minifig_no': None, 'unresolved': False, 'unidentified': False, 'contexts': [],
    }
    copy_sel = {'entity': 'copy', 'id': 'c1', 'name': 'Test Set', 'item_no': '1000-1', 'item_type': 'S', 'quantity': 1, 'label': 'Copy 1', 'completeness': 'incomplete', 'condition': 'used', 'flags': []}
    figure_row = dict(row_not_in_model, id=3, item_type='M', item_id=404, color_id=0, item_no='cas001', minifig_no='cas001', parts_missing=0, parts_damaged=0, number_text='cas001', name='Knight')
    detail = _set_detail(selected=copy_sel, missing_pieces=3, consists=[row_in_model, row_not_in_model, figure_row])
    m3d = _hero(detail, {'copy': 'c1'})
    html = _render_detail(detail, m3d)

    matches = re.findall(r"data-instances='([^']+)'", html)
    assert sorted(json.loads(m) for m in matches) == [[0, 2], [3]]
    assert html.count('Show in the model') == 2
    assert html.count('data-bm-show-line hidden') == 2
    assert re.search(r'<article class="bc-row bc-figure-row"[^>]*data-instances', html)


def test_copy_state_route_returns_state_and_404_for_archived_or_unready(monkeypatch):
    db = _make_db()
    fake = _FakeModels3d(
        rows=[
            {'id': 7, 'item_id': 10, 'state': 'ready', 'glb_path': 'data/models/7.glb'},
            {'id': 8, 'item_id': 10, 'state': 'pending', 'glb_path': None},
        ],
        copy_states={('c1', 7): {'missing': [0, 2]}},
    )
    monkeypatch.setattr(model_views, '_db', lambda: _db_ctx(db))
    monkeypatch.setattr(model_views, 'models3d', fake)

    app = Flask(__name__)
    app.config['LOGIN_DISABLED'] = True
    app.register_blueprint(web_page)
    client = app.test_client()

    ok = client.get('/models/copy-state/c1?model=7')
    assert ok.status_code == 200
    assert ok.get_json() == {'missing': [0, 2]}

    assert client.get('/models/copy-state/c_arch?model=7').status_code == 404
    assert client.get('/models/copy-state/c1?model=8').status_code == 404
    assert client.get('/models/copy-state/missing-copy?model=7').status_code == 404
    assert client.get('/models/copy-state/c1').status_code == 404


def test_state_url_follows_the_shown_copy_not_the_address(monkeypatch):
    db = _make_db()
    fake = _FakeModels3d(rows=[{'id': 7, 'item_id': 10, 'state': 'ready', 'glb_path': 'data/models/7.glb', 'converted_at': '2026-01-01T00:00:00Z', 'triangles': 100}])
    monkeypatch.setattr(model_views, '_db', lambda: _db_ctx(db))
    monkeypatch.setattr(model_views, 'models3d', fake)
    copy_sel = {'entity': 'copy', 'id': 'c1', 'flags': []}
    assert _hero(_set_detail(selected=copy_sel), {'copy': '../x'})['state_url'] == '/models/copy-state/c1?model=7'
    assert _hero(_set_detail(), {'copy': 'c1'})['state_url'] is None
