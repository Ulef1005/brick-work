"""Tests for the 'Rest of the model' radio group and naming (#1449 slice 2 part C1)."""
from contextlib import closing
from pathlib import Path
import re

import jinja2

from brickwork.core import models3d
from brickwork.core.connect import connect
from tests import model3d_helpers
from tests.app4 import app4, client, coll, pair, world  # noqa: F401
from tests.model3d_helpers import add_model
from tests.test_model3d_full_view import (
    _SYNTHETIC_SIDECAR,
    _seed_item,
    _stub_detail as _full_stub_detail,
)
from tests.test_model3d_missing_tab import _stub_detail as _missing_stub_detail
from tests.test_model3d_setpage import _set_detail, _with_progress, setpage_env  # noqa: F401
from tests.web_fixtures import logged_in

TEMPLATES_DIR = Path(__file__).resolve().parents[1] / 'templates'


def _assert_rest_radios(body, *, expected_checked='pale'):
    fieldset = re.search(
        r'<fieldset class="bm-rest-choice"[^>]*data-bm-rest-choice[^>]*>.*?</fieldset>',
        body,
        re.DOTALL,
    )
    assert fieldset is not None
    block = fieldset.group(0)
    assert '<legend>Rest of the model</legend>' in block
    inputs = re.findall(r'<input\b[^>]*\bname="bm-rest"[^>]*>', block)
    assert len(inputs) == 2
    by_val = {}
    for inp in inputs:
        val_m = re.search(r'value="(pale|colour)"', inp)
        assert val_m is not None, inp
        by_val[val_m.group(1)] = inp
    assert set(by_val) == {'pale', 'colour'}
    checked = [val for val, inp in by_val.items() if re.search(r'\bchecked\b', inp)]
    assert checked == [expected_checked]
    assert re.search(r'<label><input\b[^>]*value="pale"[^>]*>\s*Pale</label>', block)
    assert re.search(r'<label><input\b[^>]*value="colour"[^>]*>\s*In colour</label>', block)


def test_set_page_with_missing_parts_has_switch_and_rest_radios(setpage_env):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 170, state='ready', tmp_path=tmp_path, triangles=42000)
    body = render(_with_progress(_set_detail(170, image=5), 3))

    assert 'data-bm-missing-switch' in body
    _assert_rest_radios(body, expected_checked='pale')


def test_full_view_model_tab_with_missing_parts_has_switch_and_rest_radios(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db, name='model3d-rest-model-tab')
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    monkeypatch.setattr(models3d, 'sidecar', lambda db, model_id: _SYNTHETIC_SIDECAR)
    monkeypatch.setattr(
        'brickwork.core.collection.detail',
        _full_stub_detail({'total': 5, 'found': 3, 'to_check': 0, 'missing': 2, 'missing_pieces': 2, 'damaged_pieces': 0}),
    )
    resp = logged_in(app4).get(f'/collection/item/{item_id}/3d?tab=model&copy=c1')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert 'data-bm-missing-switch' in body
    _assert_rest_radios(body, expected_checked='pale')


def test_full_view_missing_tab_with_gaps_has_rest_radios_and_no_switch(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db, name='model3d-rest-missing-tab')
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    _missing_stub_detail(monkeypatch, [
        {'item_id': 101, 'color_id': 4, 'name': 'Brick 2x4', 'item_no': '3001', 'color_name': 'Red', 'missing': 2, 'quantity': 5, 'spare': False, 'minifig_no': None},
    ])
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(101, 4)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])

    resp = logged_in(app4).get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert 'data-bm-missing-switch' not in body
    _assert_rest_radios(body, expected_checked='pale')


def test_missing_tab_default_colour_option_is_part_colour_not_pale(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db, name='model3d-rest-default-name')
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    _missing_stub_detail(monkeypatch, [
        {'item_id': 101, 'color_id': 4, 'name': 'Brick 2x4', 'item_no': '3001', 'color_name': 'Red', 'missing': 2, 'quantity': 5, 'spare': False, 'minifig_no': None},
    ])
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(101, 4)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])

    resp = logged_in(app4).get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    part_btn = re.search(r'<button[^>]*data-bm-colour="part"[^>]*>(.*?)</button>', body, re.DOTALL)
    assert part_btn is not None
    assert 'Part colour' in part_btn.group(1)
    opts = re.search(r'<div class="c-opts"[^>]*>(.*?)</div>', body, re.DOTALL)
    assert opts is not None
    assert 'Pale' not in opts.group(1)


def test_macro_naming_depends_on_rest():
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)), autoescape=True)
    tmpl = env.from_string(
        "{% from 'web/toni/brickwork/missing_colour_choice.html' import missing_colour_choice %}"
        "{{ missing_colour_choice('part', rest=rest) }}"
    )

    out_colour = tmpl.render(rest='colour')
    assert 'Part colour' not in out_colour
    part_btn_colour = re.search(r'<button[^>]*data-bm-colour="part"[^>]*>(.*?)</button>', out_colour, re.DOTALL)
    assert part_btn_colour is not None
    assert 'Pale' in part_btn_colour.group(1)
    assert 'aria-label="Missing pieces shown in: Pale"' in out_colour
    _assert_rest_radios(out_colour, expected_checked='colour')

    out_pale = tmpl.render(rest='pale')
    assert 'Part colour' in out_pale
    part_btn_pale = re.search(r'<button[^>]*data-bm-colour="part"[^>]*>(.*?)</button>', out_pale, re.DOTALL)
    assert part_btn_pale is not None
    assert 'Part colour' in part_btn_pale.group(1)
    assert 'Pale' not in part_btn_pale.group(1)
    assert 'aria-label="Missing pieces shown in: Part colour"' in out_pale
    _assert_rest_radios(out_pale, expected_checked='pale')


def test_set_page_without_missing_parts_or_state_has_no_switch(setpage_env):
    db, tmp_path, render = setpage_env
    model3d_helpers.add_model(db, 171, state='ready', tmp_path=tmp_path, triangles=42000)

    no_gaps_html = render(_with_progress(_set_detail(171, image=5), 0))
    assert 'data-bm-missing-switch' not in no_gaps_html
    assert 'data-bm-rest-choice' not in no_gaps_html

    no_state_html = render(_with_progress(_set_detail(172, image=5), 3))
    assert 'data-bm-missing-switch' not in no_state_html
    assert 'data-bm-rest-choice' not in no_state_html
