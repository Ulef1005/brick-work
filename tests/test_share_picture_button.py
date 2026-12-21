"""Tests for the Share picture button on the set page hero (#1476 slice 2a)."""
import re
from pathlib import Path

from brickwork.web import model_views
from tests.app4 import app4, client, pair, world, coll  # noqa: F401
from tests.test_model_hero_state import _db_ctx, _FakeModels3d as _BaseFakeModels3d, _hero, _make_db, _render_detail, _set_detail


class _FakeModels3d(_BaseFakeModels3d):
    def still_path(self, db, model_id):
        return None


def _copy_sel(completeness):
    return {'entity': 'copy', 'id': 'c1', 'name': 'Test Set', 'item_no': '1000-1', 'item_type': 'S', 'quantity': 1, 'label': 'Copy 1', 'completeness': completeness, 'condition': 'used', 'flags': []}


def _share_buttons(body):
    return re.findall(r'<button[^>]*data-bm-share[^>]*>', body)


def _stub_ready_model(monkeypatch):
    db = _make_db()
    fake = _FakeModels3d(
        rows=[{'id': 7, 'item_id': 10, 'state': 'ready', 'glb_path': 'data/models/7.glb', 'converted_at': '2026-01-01T00:00:00Z', 'triangles': 100}],
        placements_by_model={7: [(101, 1)]},
    )
    monkeypatch.setattr(model_views, '_db', lambda: _db_ctx(db))
    monkeypatch.setattr(model_views, 'models3d', fake)


def test_copy_with_gaps_has_share_button_with_share_card_url(monkeypatch):
    _stub_ready_model(monkeypatch)
    detail = _set_detail(selected=_copy_sel('incomplete'), missing_pieces=2)
    body = _render_detail(detail, _hero(detail, {'copy': 'c1'}))

    buttons = _share_buttons(body)
    assert len(buttons) == 1
    assert 'data-share-card="/models/copies/c1/share-card"' in buttons[0]
    assert '/api/v2/' not in buttons[0]
    assert 'class="bm-share-btn"' in buttons[0]
    assert 'data-logo-url="' in buttons[0] and 'lockup-horizontal-dark.svg' in buttons[0]
    assert 'Share picture</button>' in body


def test_no_share_button_for_complete_copy_or_without_copy(monkeypatch):
    _stub_ready_model(monkeypatch)

    complete = _set_detail(selected=_copy_sel('complete'), missing_pieces=0)
    assert _share_buttons(_render_detail(complete, _hero(complete, {'copy': 'c1'}))) == []

    reference = {'entity': 'reference', 'id': None, 'name': 'Test Set', 'item_no': '1000-1', 'item_type': 'S', 'quantity': 1, 'flags': []}
    no_copy = _set_detail(selected=reference, missing_pieces=0)
    assert _share_buttons(_render_detail(no_copy, _hero(no_copy, {}))) == []

    bare = _set_detail(selected=None, missing_pieces=0)
    assert _share_buttons(_render_detail(bare, _hero(bare, {}))) == []


def test_set_without_model_has_button_and_share_card_answers_without_credit(monkeypatch):
    detail = _set_detail(selected=_copy_sel('incomplete'), missing_pieces=2)
    body = _render_detail(detail, None)

    buttons = _share_buttons(body)
    assert len(buttons) == 1
    url = re.search(r'data-share-card="([^"]+)"', buttons[0]).group(1)
    assert url == '/models/copies/c1/share-card'
    # the read at that URL answers credit null for a set without a model: tests/test_share_card.py::test_credit_for_no_model_and_ready_model


def test_set_without_item_number_renders_without_set_share_button(monkeypatch):
    _stub_ready_model(monkeypatch)
    detail = _set_detail(selected=None, missing_pieces=0)
    detail['item_no'] = None
    hero = _hero(detail, {})
    hero['build'] = {
        'percent': 82,
        'missing_lines': 1,
        'export_url': '/workbench/build-scout/10/export',
        'state_url': '/models/build-state/10',
    }
    body = _render_detail(detail, hero)
    assert 'data-bm-build-switch' in body
    assert 'data-bm-build-share' not in body


def test_share_button_styles_apply_in_full_view():
    css = (Path(__file__).resolve().parents[1] / 'static/web/toni/bw-model3d.css').read_text(encoding='utf-8')
    assert '.bm-full-layout .bm-share-btn' in css
    assert '#bw-collection[data-type]:not(#_):not(#_) .bm-share-btn' in css
