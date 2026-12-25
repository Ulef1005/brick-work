"""Tests for the Share picture button on the set page hero (#1476 slice 2a)."""
from html import unescape
import re
from pathlib import Path

from flask import url_for as flask_url_for
import pytest

from brickwork.web import model_views
from tests.app4 import app4, client, pair, world, coll  # noqa: F401
from tests.test_model_hero_state import _db_ctx, _FakeModels3d as _BaseFakeModels3d, _hero, _make_db, _render_detail, _set_detail
from tests.web_fixtures import apps  # noqa: F401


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


def test_copy_with_gaps_has_share_button_with_share_card_url(monkeypatch, apps):
    _stub_ready_model(monkeypatch)
    detail = _set_detail(selected=_copy_sel('incomplete'), missing_pieces=2)
    hero = _hero(detail, {'copy': 'c1'})
    app = apps('toni')
    with app.test_request_context():
        body = _render_detail(detail, hero, url_for=flask_url_for)

    buttons = _share_buttons(body)
    assert len(buttons) == 1
    assert 'data-share-card="/models/copies/c1/share-card"' in buttons[0]
    assert '/api/v2/' not in buttons[0]
    assert 'class="bm-share-btn"' in buttons[0]
    assert 'data-logo-url="' in buttons[0] and 'lockup-horizontal-dark.svg' in buttons[0]
    assert 'Share picture</button>' in body


def test_no_share_button_for_complete_copy_or_without_copy(monkeypatch, apps):
    _stub_ready_model(monkeypatch)
    app = apps('toni')

    complete = _set_detail(selected=_copy_sel('complete'), missing_pieces=0)
    complete_hero = _hero(complete, {'copy': 'c1'})
    with app.test_request_context():
        assert _share_buttons(_render_detail(complete, complete_hero, url_for=flask_url_for)) == []

    reference = {'entity': 'reference', 'id': None, 'name': 'Test Set', 'item_no': '1000-1', 'item_type': 'S', 'quantity': 1, 'flags': []}
    no_copy = _set_detail(selected=reference, missing_pieces=0)
    no_copy_hero = _hero(no_copy, {})
    with app.test_request_context():
        assert _share_buttons(_render_detail(no_copy, no_copy_hero, url_for=flask_url_for)) == []

    bare = _set_detail(selected=None, missing_pieces=0)
    bare_hero = _hero(bare, {})
    with app.test_request_context():
        assert _share_buttons(_render_detail(bare, bare_hero, url_for=flask_url_for)) == []


def test_set_without_model_has_button_and_share_card_answers_without_credit(monkeypatch, apps):
    detail = _set_detail(selected=_copy_sel('incomplete'), missing_pieces=2)
    app = apps('toni')
    with app.test_request_context():
        body = _render_detail(detail, None, url_for=flask_url_for)

    buttons = _share_buttons(body)
    assert len(buttons) == 1
    url = re.search(r'data-share-card="([^"]+)"', buttons[0]).group(1)
    assert url == '/models/copies/c1/share-card'
    # the read at that URL answers credit null for a set without a model: tests/test_share_card.py::test_credit_for_no_model_and_ready_model


def test_ready_model_has_build_share_button_with_set_share_card_url(monkeypatch, apps):
    _stub_ready_model(monkeypatch)
    detail = _set_detail(selected=None, missing_pieces=0)
    hero = _hero(detail, {})
    hero['build'] = {
        'percent': 82,
        'missing_lines': 1,
        'export_url': '/workbench/build-scout/10/export',
        'state_url': '/models/build-state/10',
    }
    app = apps('toni')
    with app.test_request_context():
        body = _render_detail(detail, hero, url_for=flask_url_for)

    button = re.search(r'<button[^>]*data-bm-build-share[^>]*>', body)
    assert button is not None
    assert 'data-share-card="/models/sets/1000-1/share-card' in button.group(0)
    full_button = re.search(r'<button[^>]*data-bm-build-share[^>]*>.*?</button>', body)
    assert full_button is not None
    assert 'd="M12 4v12M7 11l5 5 5-5M4 20h16"' in full_button.group(0)
    assert 'stroke-width="1.6"' in full_button.group(0)
    assert 'M12 3v12M7 8l5-5 5 5M5 21h14' not in full_button.group(0)
    assert '<span data-bm-label>Share picture</span>' in full_button.group(0)


@pytest.mark.parametrize('empty', [None, ''])
def test_copy_without_id_renders_without_share_button(monkeypatch, apps, empty):
    _stub_ready_model(monkeypatch)
    sel = _copy_sel('incomplete')
    sel['id'] = empty
    detail = _set_detail(selected=sel, missing_pieces=2)
    hero = _hero(detail, {})
    app = apps('toni')
    with app.test_request_context():
        body = _render_detail(detail, hero, url_for=flask_url_for)

    assert _share_buttons(body) == []
    assert 'data-bm-share' not in body
    assert 'data-model-url=' in body


@pytest.mark.parametrize('empty', [None, ''])
def test_set_without_item_number_renders_without_set_share_button(monkeypatch, apps, empty):
    _stub_ready_model(monkeypatch)
    detail = _set_detail(selected=None, missing_pieces=0)
    detail['item_no'] = empty
    hero = _hero(detail, {})
    hero['build'] = {
        'percent': 82,
        'missing_lines': 1,
        'export_url': '/workbench/build-scout/10/export',
        'state_url': '/models/build-state/10',
    }
    app = apps('toni')
    with app.test_request_context():
        body = _render_detail(detail, hero, url_for=flask_url_for)
    assert 'data-bm-build-switch' in body
    assert 'data-bm-build-share' not in body


def _not_matched_line(name, number, quantity, color_name='Red'):
    return {
        'item_id': None, 'color_id': None, 'name': name, 'color_name': color_name, 'rgb': None, 'ink': None,
        'image': None, 'number': number, 'quantity': quantity,
    }


def _alternate_body(monkeypatch, apps, build):
    """The set page's HTML with `build` as the answer of the model shown."""
    _stub_ready_model(monkeypatch)
    detail = _set_detail(selected=None, missing_pieces=0)
    hero = _hero(detail, {})
    hero['build'] = build
    app = apps('toni')
    with app.test_request_context():
        return _render_detail(detail, hero, url_for=flask_url_for)


def _build(lines, *, available=315, missing=0, missing_lines=0, percent=99):
    not_matched = sum(line['quantity'] for line in lines)
    return {
        'complete': False, 'percent': percent, 'missing_lines': missing_lines, 'missing_parts': missing,
        'parts_available': available, 'parts_total': available + missing + not_matched,
        'not_matched': not_matched, 'not_matched_lines': lines, 'export_url': None, 'state_url': '/models/build-state/10',
    }


def _text(body):
    return ' '.join(unescape(re.sub(r'<[^>]+>', '', body)).split())


def test_1619_page_words_for_several_pieces_not_matched(monkeypatch, apps):
    lines = [_not_matched_line('Plate <b>1 × 2</b>', '3023', 2), _not_matched_line('99161', '99161', 1)]
    body = _alternate_body(monkeypatch, apps, _build(lines))
    text = _text(body)
    assert 'I can build at least 99 % of this from my loose parts' in text
    assert '315 of 318 parts · 3 not matched' in text
    assert '3 pieces could not be matched to the set’s part list, so they were not checked. Look for them yourself.' in text
    assert '2 lines · 3 pieces' in text
    assert '2 ×' in text and '99161' in text
    assert '<b>1 × 2</b>' not in body and '&lt;b&gt;1 × 2&lt;/b&gt;' in body      # a name is text, never markup
    assert 'data-bm-build-share' in body


def test_1619_page_words_for_one_piece_not_matched_with_gaps(monkeypatch, apps):
    build = _build([_not_matched_line('99161', '99161', 1)], available=278, missing=37, missing_lines=6, percent=87)
    text = _text(_alternate_body(monkeypatch, apps, build))
    assert 'I can build at least 87 % of this from my loose parts' in text
    assert '278 of 316 parts · 37 missing in 6 lines · 1 not matched' in text
    assert '1 piece could not be matched to the set’s part list, so it was not checked. Look for it yourself.' in text
    assert '1 line · 1 piece' in text


def test_1619_no_share_button_for_a_model_without_an_answer(monkeypatch, apps):
    assert 'data-bm-build-share' not in _alternate_body(monkeypatch, apps, None)


def test_share_button_styles_apply_in_full_view():
    css = (Path(__file__).resolve().parents[1] / 'static/web/toni/bw-model3d.css').read_text(encoding='utf-8')
    assert '.bm-full-layout .bm-share-btn' in css
    assert '#bw-collection[data-type]:not(#_):not(#_) .bm-share-btn' in css
