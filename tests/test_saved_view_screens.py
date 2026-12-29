"""Tests for the Sets page saved views template and scripts (#2017, screens part 2 of 3)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from flask import Flask, render_template, request
from jinja2 import ChoiceLoader, DictLoader, FileSystemLoader

ROOT = Path(__file__).resolve().parent.parent

STUB_TEMPLATES = {
    'web/toni/base.html': (
        '<!doctype html><html><head>{% block page_assets %}{% endblock %}</head>'
        '<body>{% block main %}{% endblock %}</body></html>'
    ),
    'web/toni/brickwork/collection_modules.html': (
        '{% macro toolbar(title, show_filters=false, bp=false) %}'
        '<div data-bc-panel hidden><select data-bc-sort><option value="number">Number</option>'
        '<option value="name">Name</option><option value="year">Year</option></select>'
        '<input type="hidden" data-bc-direction value="asc">'
        '<select data-bc-filter="status"><option value="">All</option>'
        '<option value="incomplete">Incomplete</option></select>'
        '<select data-bc-filter="storage"><option value="">All</option></select></div>'
        '{% endmacro %}'
        '{% macro feedback() %}<p data-bc-note hidden><span data-bc-message></span></p>{% endmacro %}'
    ),
    'web/toni/shell-components.html': (
        '{% macro bp_icon(name, size=16) %}<svg data-icon="{{ name }}"></svg>{% endmacro %}'
    ),
    'web/toni/web/_bw_bulk_edit.html': (
        '{% macro bulk_bar(kind) %}{% endmacro %}'
        '{% macro bulk_dialogs(kind, choices) %}{% endmacro %}'
    ),
}


def _sample_rows():
    return [
        {
            'item_id': 'i1',
            'number': '10305',
            'name': 'Lion Knights Castle',
            'quantity': 1,
            'in_sets': 0,
            'damaged': 0,
            'pdf_available': False,
            'missing_parts': 2,
            'statuses': ['incomplete'],
            'price': None,
        },
        {
            'item_id': 'i2',
            'number': '6080',
            'name': "King's Castle",
            'quantity': 1,
            'in_sets': 0,
            'damaged': 0,
            'pdf_available': False,
            'missing_parts': 0,
            'statuses': ['complete'],
            'price': None,
        },
    ]


def _sample_view(view_id='v1', name='Incomplete sets', count=1, gone=None, filters=None, gone_names=None):
    view_filters = {'status': 'incomplete'} if filters is None else filters
    view_gone = {} if gone is None else gone
    view_gone_names = {} if gone_names is None else gone_names
    return {
        'id': view_id,
        'name': name,
        'query': '',
        'filters': view_filters,
        'stored_filters': dict(view_filters),
        'sort': 'number',
        'direction': 'asc',
        'gone': view_gone,
        'gone_names': view_gone_names,
        'has_gone': any(view_gone.values()),
        'count': count,
        'created_at': '2026-01-01T00:00:00Z',
        'updated_at': '2026-01-01T00:00:00Z',
        'archived_at': None,
    }


def _make_app(saved_views, *, can_edit=True, kind='S'):
    app = Flask(__name__)
    app.jinja_loader = ChoiceLoader([
        DictLoader(STUB_TEMPLATES),
        FileSystemLoader(str(ROOT / 'templates')),
    ])
    app.jinja_env.globals.update(
        bw_static=lambda path: f'/static/{path}',
        toni_icon=lambda name: '',
        bw_noun=lambda item_kind, n: 'item' if n == 1 else 'items',
    )

    @app.route('/collection/sets', endpoint='web.bw_sets')
    def bw_sets():
        view_id = request.args.get('view')
        open_view = next((v for v in saved_views if v['id'] == view_id), None)
        return render_template(
            'web/toni/web/bw_collection.html',
            title='Sets',
            kind=kind,
            error=None,
            first_run=False,
            rows=_sample_rows(),
            can_edit=can_edit,
            csrf_token='test-csrf',
            source_words={},
            source_chips=([], []),
            storage_index=[],
            lot_total=0,
            choices={'storages': []},
            records='{"fields":[],"rows":[]}',
            saved_views=saved_views,
            open_view=open_view,
        )

    for endpoint, path in (
        ('web.bw_add', '/add'),
        ('web.bw_admin', '/admin/<page>'),
        ('web.bw_collection_item', '/item/<item_id>'),
        ('web.bw_image', '/image/<image_id>'),
        ('web.bw_collection_wish', '/wish/<identifier>'),
        ('web.bw_collection_lot', '/lot/<identifier>'),
        ('web.bw_collection_write', '/write/<action>'),
        ('web.bw_export_choose', '/export'),
    ):
        app.add_url_rule(path, endpoint=endpoint, view_func=lambda **_: '')

    return app


def _island(html, attr):
    match = re.search(rf'<script type="application/json" {re.escape(attr)}>(.*?)</script>', html, re.DOTALL)
    assert match is not None, f'missing JSON island {attr}'
    return json.loads(match.group(1))


def test_sets_page_shows_views_row_and_json_islands():
    view = _sample_view()
    client = _make_app([view]).test_client()

    resp = client.get('/collection/sets')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert re.search(r'data-bp-views(?=[\s>])', html) is not None
    assert 'data-bp-view=""' in html
    assert 'All sets <span class="v-n">2</span>' in html
    assert 'data-bp-view="v1"' in html
    assert 'Incomplete sets <span class="v-n">1</span>' in html
    assert 'data-bp-view-more' not in html
    assert 'data-bp-save-view' in html
    assert 'data-bp-view-pick' in html
    assert 'View: All sets · 2' in html
    assert _island(html, 'data-bp-views-data') == [view]
    assert _island(html, 'data-bp-open-view') is None

    opened_resp = client.get('/collection/sets?view=v1')
    assert opened_resp.status_code == 200
    opened_html = opened_resp.get_data(as_text=True)

    assert 'class="v-view on" data-bp-view="v1" aria-pressed="true"' in opened_html
    assert 'class="v-view" data-bp-view="" aria-pressed="false"' in opened_html
    assert 'data-bp-view-more aria-expanded="false"' in opened_html
    assert 'View: Incomplete sets · 1' in opened_html
    assert _island(opened_html, 'data-bp-open-view') == view


def test_sets_page_with_no_views_hides_views_row():
    client = _make_app([]).test_client()
    resp = client.get('/collection/sets')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert re.search(r'data-bp-views(?=[\s>])', html) is None
    assert 'class="v-views"' not in html
    assert _island(html, 'data-bp-views-data') == []
    assert _island(html, 'data-bp-open-view') is None


def test_sets_page_empty_open_view_shows_view_empty_message():
    view = _sample_view(view_id='v-empty', name='No matches', count=0, gone={'storage': True}, filters={'storage': 'old-id'})
    client = _make_app([view]).test_client()

    resp = client.get('/collection/sets?view=v-empty')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert 'No set matches this view now. It fills by itself when one does.' in html
    assert 'No matches <span class="v-n">0</span>' in html
    assert re.search(r'<p class="bp-empty" data-bc-empty\s+hidden>', html) is not None
    assert re.search(r'<div class="v-empty" data-bp-view-empty\s*>', html) is not None


def test_sets_page_read_only_hides_more_and_save_buttons():
    view = _sample_view()
    client = _make_app([view], can_edit=False).test_client()

    resp = client.get('/collection/sets?view=v1')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert re.search(r'data-bp-views(?=[\s>])', html) is not None
    assert 'Incomplete sets <span class="v-n">1</span>' in html
    assert 'Read only' in html
    assert 'data-bp-view-more' not in html
    assert 'data-bp-save-view' not in html


@pytest.mark.parametrize('kind,expected', [('S', True), ('P', False), ('M', False), ('I', False), ('wish', False)])
def test_bw_collection_includes_bw_views_for_kind_s_only(kind, expected):
    client = _make_app([], kind=kind).test_client()
    resp = client.get('/collection/sets')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    script_tag = '<script src="/static/web/toni/bw-views.js" defer></script>'
    assert (script_tag in html) is expected


def test_a_deleted_storage_shows_its_name_on_the_chip():
    view = _sample_view(gone={'storage': True}, filters={'storage': '7'})
    view['gone_names'] = {'storage': 'Old drawer'}
    client = _make_app([view]).test_client()

    resp = client.get('/collection/sets?view=v1')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert _island(html, 'data-bp-open-view')['gone_names'] == {'storage': 'Old drawer'}
    js = (ROOT / 'static/web/toni/bw-collection.js').read_text(encoding='utf-8')
    assert 'gone_names' in js
    assert '(deleted)' in js


def test_sets_page_views_row_order_and_check_mark():
    client = _make_app([_sample_view()]).test_client()

    resp = client.get('/collection/sets?view=v1')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert '<span class="lbl">Views</span>' in html
    assert html.index('data-bp-view-pick') < html.index('data-bp-view-more')
    open_btn = re.search(r'<button[^>]*data-bp-view="v1"[^>]*>(.*?)</button>', html, re.DOTALL)
    assert open_btn is not None
    assert '<path d="M5 12l5 5 9-10"/>' in open_btn.group(1)
    assert 'class="v-more-wrap"' in html


def test_js_syntax_checks():
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    for rel_path in ('static/web/toni/bw-views.js', 'static/web/toni/bw-collection.js'):
        result = subprocess.run([node, '--check', str(ROOT / rel_path)], capture_output=True, text=True)
        assert result.returncode == 0, f'{rel_path}: {result.stderr}'
