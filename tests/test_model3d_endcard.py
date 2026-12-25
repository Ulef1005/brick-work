"""Tests for the 3D model end-card count and set-page card payload (#1259)."""
from contextlib import contextmanager
import sqlite3
from types import SimpleNamespace

from flask import Flask
import pytest

from brickwork.core import endcard, models3d
from brickwork.web import model_views
from brickwork.web.views import web_page


def _progress(total=631, missing=0, damaged=0):
    return {
        'total': total,
        'missing_pieces': missing,
        'damaged_pieces': damaged,
        'missing': missing + damaged,
        'found': total - missing,
        'to_check': 0,
    }


@pytest.mark.parametrize(
    ('progress', 'figure_progress', 'consists', 'completeness', 'expected'),
    [
        (_progress(), {'total': 4, 'present': 4}, [], 'complete', '631 of 631 parts · complete'),
        (_progress(missing=4), {'total': 4, 'present': 4}, [], 'incomplete', '627 of 631 parts · 4 missing'),
        (
            _progress(missing=4, damaged=1),
            {'total': 4, 'present': 4},
            [],
            'incomplete',
            '627 of 631 parts · 4 missing · 1 damaged',
        ),
        (
            _progress(),
            {'total': 4, 'present': 3},
            [{'minifig_no': 'cas001', 'quantity': 4, 'missing': 1, 'parts_missing': 0}],
            'incomplete',
            '631 of 631 parts · 1 minifigure missing',
        ),
        (
            _progress(),
            {'total': 4, 'present': 2},
            [{'minifig_no': 'cas001', 'quantity': 4, 'missing': 2, 'parts_missing': 0}],
            'incomplete',
            '631 of 631 parts · 2 minifigures missing',
        ),
        (
            _progress(),
            {'total': 4, 'present': 4},
            [{'minifig_no': 'cas001', 'quantity': 2, 'missing': 0, 'parts_missing': 3}],
            'incomplete',
            '631 of 631 parts · minifigure parts missing',
        ),
        (
            _progress(),
            {'total': 4, 'present': 3},
            [{'minifig_no': 'cas001', 'quantity': 1, 'missing': 1, 'parts_missing': 2}],
            'incomplete',
            '631 of 631 parts · 1 minifigure missing',
        ),
        (
            _progress(missing=4, damaged=1),
            {'total': 4, 'present': 2},
            [{'minifig_no': 'cas001', 'quantity': 4, 'missing': 2, 'parts_missing': 1}],
            'incomplete',
            '627 of 631 parts · 4 missing · 1 damaged · 2 minifigures missing · minifigure parts missing',
        ),
        (_progress(), {'total': 0, 'present': 0}, [], 'never_checked', '631 parts'),
        (_progress(), {'total': 0, 'present': 0}, [], 'checked_in_part', '631 parts'),
        (_progress(), {'total': 0, 'present': 0}, [], 'sealed', '631 parts'),
        (_progress(total=1234), {'total': 0, 'present': 0}, [], 'complete', '1234 of 1234 parts · complete'),
    ],
)
def test_count_text(progress, figure_progress, consists, completeness, expected):
    assert endcard.count_text(progress, figure_progress, consists, completeness) == expected


def test_count_line_none_db_returns_none():
    assert endcard.count_line(None, 'x') is None
    assert models3d.count_line is endcard.count_line
    assert endcard.count_line(object(), None) is None
    assert endcard.count_line(object(), '') is None


@contextmanager
def _empty_copy_db():
    conn = sqlite3.connect(':memory:')
    conn.execute('CREATE TABLE copy (id TEXT PRIMARY KEY, item_id INTEGER, archived_at TEXT)')
    try:
        yield conn
    finally:
        conn.close()


def test_set_page_model_card(monkeypatch):
    ready_row = {
        'id': 1,
        'item_id': 101,
        'position': 0,
        'omr_file': '6085-1.mpd',
        'omr_url': 'https://library.ldraw.org/omr/download/6085-1.mpd',
        'title': "Black Monarch's Castle",
        'flags': [],
        'author': 'Alice',
        'licence': 'CC BY 4.0',
        'source_path': 'data/models/1.mpd',
        'glb_path': 'data/models/1.glb',
        'state': 'ready',
        'converter_version': '1.0',
        'library_version': '2025-01',
        'triangles': 1200,
        'fetched_at': '2026-01-12T10:00:00Z',
        'converted_at': '2026-01-12',
    }

    monkeypatch.setattr(model_views, '_db', _empty_copy_db)
    monkeypatch.setattr('brickwork.store4.ldraw.has_rows', lambda db, *args: True)
    monkeypatch.setattr(models3d, 'for_item', lambda _db, _item_id, **_kw: [ready_row])
    monkeypatch.setattr(models3d, 'main', lambda _db, _item_id: ready_row)
    monkeypatch.setattr(models3d, 'still_path', lambda _db, _model_id: None)
    monkeypatch.setattr(models3d, 'placements', lambda _db, _model_id: None)
    monkeypatch.setattr(model_views.models3d, 'buildable', lambda db, model_id: None)
    monkeypatch.setattr(model_views.models3d, 'sections', lambda db, model_id, copy_id=None: None)
    monkeypatch.setattr(model_views.models3d, 'steps', lambda *a, **k: None)

    detail = SimpleNamespace(
        item_id=101,
        item_type='S',
        name="Black Monarch's Castle",
        item_no='6085-1',
        wish=False,
        progress=_progress(missing=4),
        figure_progress={'total': 4, 'present': 4},
        consists=[],
        selected={
            'entity': 'copy',
            'id': 7,
            'completeness': 'incomplete',
        },
    )

    app = Flask(__name__)
    app.register_blueprint(web_page)
    with app.test_request_context('/collection/item/101'):
        model3d = model_views.set_page_model(detail, None)

    assert model3d['card'] == {
        'name': "Black Monarch's Castle",
        'count': '627 of 631 parts · 4 missing',
        'credit': 'Model: Alice · CC BY 4.0 · LDraw Official Model Repository · converted 12 Jan 2026 · parts: LDraw.org',
        'set_number': '6085-1',
    }


@pytest.mark.parametrize(
    ('copy_id', 'archived_at', 'progress', 'figure_progress', 'consists', 'completeness', 'expected'),
    [
        (7, None, _progress(), {'total': 4, 'present': 4}, [], 'complete', '631 of 631 parts · complete'),
        (7, None, _progress(missing=4), {'total': 4, 'present': 4}, [], 'incomplete', '627 of 631 parts · 4 missing'),
        (
            7,
            None,
            _progress(missing=4, damaged=1),
            {'total': 4, 'present': 4},
            [],
            'incomplete',
            '627 of 631 parts · 4 missing · 1 damaged',
        ),
        (
            7,
            None,
            _progress(),
            {'total': 4, 'present': 3},
            [{'minifig_no': 'cas001', 'quantity': 4, 'missing': 1, 'parts_missing': 0}],
            'incomplete',
            '631 of 631 parts · 1 minifigure missing',
        ),
        (
            7,
            None,
            _progress(),
            {'total': 4, 'present': 4},
            [{'minifig_no': 'cas001', 'quantity': 2, 'missing': 0, 'parts_missing': 3}],
            'incomplete',
            '631 of 631 parts · minifigure parts missing',
        ),
        (7, None, _progress(), {'total': 0, 'present': 0}, [], 'unchecked', '631 parts'),
        (7, None, _progress(), {'total': 0, 'present': 0}, [], None, '631 parts'),
        (7, None, _progress(), {'total': 0, 'present': 0}, [], 'partial', '631 parts'),
        (7, None, _progress(), {'total': 0, 'present': 0}, [], 'sealed', '631 parts'),
        (None, None, _progress(), {'total': 4, 'present': 4}, [], 'complete', None),
        (7, '2026-01-12T10:00:00Z', _progress(), {'total': 4, 'present': 4}, [], 'complete', None),
    ],
)
def test_count_line_through_copy(
    monkeypatch,
    copy_id,
    archived_at,
    progress,
    figure_progress,
    consists,
    completeness,
    expected,
):
    from brickwork.core import collection

    db = object()
    monkeypatch.setattr(
        collection,
        'instance',
        lambda got_db, kind, got_id: (
            {'id': got_id, 'item_id': 101, 'archived_at': archived_at, 'completeness': completeness}
            if got_db is db and kind == 'copy' and got_id == copy_id
            else None
        ),
    )
    monkeypatch.setattr(
        collection,
        'detail',
        lambda got_db, item_id, copy_id=None: {
            'progress': progress,
            'figure_progress': figure_progress,
            'consists': consists,
            'selected': {'entity': 'copy', 'id': copy_id, 'completeness': completeness},
        },
    )

    assert endcard.count_line(db, copy_id) == expected


@pytest.mark.parametrize(
    ('selected', 'progress', 'expected_count'),
    [
        ({'entity': 'copy', 'id': 7, 'completeness': 'complete'}, _progress(), '631 of 631 parts · complete'),
        (None, _progress(), '631 parts'),
        (None, None, None),
    ],
)
def test_set_page_model_card_count(monkeypatch, selected, progress, expected_count):
    ready_row = {
        'id': 1,
        'item_id': 101,
        'position': 0,
        'omr_file': '6085-1.mpd',
        'omr_url': 'https://library.ldraw.org/omr/download/6085-1.mpd',
        'title': "Black Monarch's Castle",
        'flags': [],
        'author': 'Alice',
        'licence': 'CC BY 4.0',
        'source_path': 'data/models/1.mpd',
        'glb_path': 'data/models/1.glb',
        'state': 'ready',
        'converter_version': '1.0',
        'library_version': '2025-01',
        'triangles': 1200,
        'fetched_at': '2026-01-12T10:00:00Z',
        'converted_at': '2026-01-12',
    }

    monkeypatch.setattr(model_views, '_db', _empty_copy_db)
    monkeypatch.setattr('brickwork.store4.ldraw.has_rows', lambda db, *args: True)
    monkeypatch.setattr(models3d, 'for_item', lambda _db, _item_id, **_kw: [ready_row])
    monkeypatch.setattr(models3d, 'main', lambda _db, _item_id: ready_row)
    monkeypatch.setattr(models3d, 'still_path', lambda _db, _model_id: None)
    monkeypatch.setattr(models3d, 'placements', lambda _db, _model_id: None)
    monkeypatch.setattr(model_views.models3d, 'buildable', lambda db, model_id: None)
    monkeypatch.setattr(model_views.models3d, 'sections', lambda db, model_id, copy_id=None: None)
    monkeypatch.setattr(model_views.models3d, 'steps', lambda *a, **k: None)

    detail = SimpleNamespace(
        item_id=101,
        item_type='S',
        name="Black Monarch's Castle",
        item_no='6085-1',
        wish=False,
        progress=progress,
        figure_progress={'total': 4, 'present': 4} if selected else None,
        consists=[],
        selected=selected,
    )

    app = Flask(__name__)
    app.register_blueprint(web_page)
    with app.test_request_context('/collection/item/101'):
        model3d = model_views.set_page_model(detail, None)

    assert model3d['card']['count'] == expected_count


from tests.test_model3d_setpage import _set_detail, setpage_env


def test_endcard_rendered_on_set_page(setpage_env):
    from datetime import datetime, timezone
    import re

    from tests import model3d_helpers

    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(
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
    detail = _set_detail(101)
    detail.progress = _progress(missing=4)
    detail.figure_progress = {'total': 4, 'present': 4}
    detail.consists = []

    html = render(detail)
    assert html.count('data-bm-endcard') == 1
    assert '<section class="bm-endcard" data-bm-endcard data-set-number="6085-1" hidden' in html
    assert '<p class="bm-endcard-name">Black Monarch&#39;s Castle</p>' in html
    assert '<p class="bm-endcard-count">627 of 631 parts · 4 missing</p>' in html
    assert (
        '<p class="bm-endcard-credit">Model: Stefan Frenz · CC BY 2.0 · LDraw Official Model Repository · converted 3 Dec 2026 · parts: LDraw.org</p>'
        in html
    )
    assert re.search(r'<img class="bm-endcard-logo" src="[^"]*lockup-horizontal-dark\.svg[^"]*"', html)
    assert '>Play again</button>' in html
    assert '>Save wide picture</button>' in html
    assert '>Save square picture</button>' in html

    assert 'data-bm-endcard' not in render(_set_detail(102))
    model3d_helpers.add_model(db, 103, state='pending', tmp_path=tmp_path)
    assert 'data-bm-endcard' not in render(_set_detail(103))
