"""Tests for the Building instructions tab of the full 3D view (#1504 part A2)."""
from contextlib import closing
import html
import json
import re

from brickwork.core import collection, models3d
from brickwork.core.connect import connect
from tests.app4 import app4, coll, pair  # noqa: F401
from tests.model3d_helpers import add_model
from tests.test_model_state import _setup_figures, ties_env  # noqa: F401
from tests.test_model_steps import _copy_with_missing
from tests.test_model3d_missing_tab import _seed_item
from tests.web_fixtures import logged_in


def _with_missing_copy(ties_env, monkeypatch, missing=1):
    real_detail = collection.detail
    chosen = _copy_with_missing(ties_env, monkeypatch, missing=missing)
    mocked_detail = collection.detail

    def _detail_compat(db, item_id, copy_id=None, colour=None):
        if colour is not None or item_id != ties_env['set_id']:
            return real_detail(db, item_id, copy_id=copy_id, colour=colour)
        base = real_detail(db, item_id)
        mocked = mocked_detail(db, item_id, copy_id=copy_id)
        if not isinstance(mocked, dict):
            return mocked
        merged = {**base, **mocked}
        if copy_id and not merged.get('selected'):
            merged['selected'] = {'entity': 'copy', 'id': copy_id, 'completeness': None}
        return merged

    monkeypatch.setattr(collection, 'detail', _detail_compat)
    return chosen, real_detail


def _parse_steps_attr(body):
    match = re.search(r"data-bm-steps=(?:'([^']*)'|\"([^\"]*)\")", body)
    assert match is not None
    raw = match.group(1) if match.group(1) is not None else match.group(2)
    return json.loads(html.unescape(raw))


def test_steps_tab_with_copy_strip_callout_and_lines(ties_env, app4, monkeypatch):
    db, model_id, set_id = ties_env['db'], ties_env['model_id'], ties_env['set_id']
    _, real_detail = _with_missing_copy(ties_env, monkeypatch, missing=1)
    expected = models3d.steps(db, model_id, copy_id='c1', with_positions=True)
    n_steps = len(expected['steps'])
    first_missing_idx = next(
        i for i, s in enumerate(expected['steps']) if any(p['missing'] > 0 for p in s['parts'])
    )

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps&copy=c1')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    cells = re.findall(r'<li[^>]*data-bm-strip-cell[^>]*>', body)
    assert len(cells) == n_steps
    states = [re.search(r'data-state="([^"]+)"', cell).group(1) for cell in cells]
    assert states.count('this') == 1
    assert states[first_missing_idx] == 'this'
    for i, step in enumerate(expected['steps']):
        has_missing = any(p['missing'] > 0 for p in step['parts'])
        if i == first_missing_idx:
            assert states[i] == 'this'
        elif has_missing:
            assert states[i] == 'missing'
        elif i < first_missing_idx:
            assert states[i] == 'built'
        else:
            assert states[i] == 'todo'

    assert f'data-bm-step-current="{first_missing_idx}"' in body
    assert f'First missing part, here at step {first_missing_idx + 1}.' in body
    assert '1 MISSING' in body
    assert ' have' in body
    assert 'The pieces you have go to the earliest steps.' in body
    first_part = next(p for p in expected['steps'][first_missing_idx]['parts'] if p['missing'] > 0)
    part_name = real_detail(db, first_part['item_id'], colour=first_part['color_id'])['name']
    assert part_name in html.unescape(body)

    if first_missing_idx > 0:
        before_resp = logged_in(app4).get(
            f'/collection/item/{set_id}/3d?tab=steps&copy=c1&step={first_missing_idx}'
        )
        before_body = before_resp.get_data(as_text=True)
        assert before_resp.status_code == 200
        assert 'You can build up to here.' in before_body
        assert f'STEP {first_missing_idx + 1} LACKS' in before_body


def test_steps_tab_without_copy_has_no_missing_or_callout(ties_env, app4, monkeypatch):
    _setup_figures(ties_env, monkeypatch)
    set_id = ties_env['set_id']

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    panel_start = body.index('class="bm-steps-panel"')
    panel_html = body[panel_start:body.index('</aside>', panel_start)]
    assert 'data-state="missing"' not in panel_html
    assert 'bm-steps-callout' not in panel_html
    assert 'First missing part' not in panel_html
    assert 'You can build up to here' not in panel_html
    assert 'MISSING' not in panel_html
    assert 'have' not in panel_html
    assert 'Parts missing' not in panel_html
    assert 'The pieces you have go to the earliest steps.' not in panel_html
    assert 'Built' in panel_html
    assert 'This step' in panel_html


def test_steps_tab_clamps_step_query_to_bounds(ties_env, app4, monkeypatch):
    _setup_figures(ties_env, monkeypatch)
    db, model_id, set_id = ties_env['db'], ties_env['model_id'], ties_env['set_id']
    n_steps = len(models3d.steps(db, model_id)['steps'])
    assert n_steps >= 2

    low_resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps&step=0')
    low_body = low_resp.get_data(as_text=True)
    assert low_resp.status_code == 200
    assert 'data-bm-step-current="0"' in low_body
    low_input = re.search(r'<input[^>]*id="bm-step-input"[^>]*>', low_body)
    assert low_input is not None
    assert 'value="1"' in low_input.group(0)

    high_resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps&step=999')
    high_body = high_resp.get_data(as_text=True)
    assert high_resp.status_code == 200
    assert f'data-bm-step-current="{n_steps - 1}"' in high_body
    high_input = re.search(r'<input[^>]*id="bm-step-input"[^>]*>', high_body)
    assert high_input is not None
    assert f'value="{n_steps}"' in high_input.group(0)


def test_steps_tab_hides_back_on_first_and_next_on_last(ties_env, app4, monkeypatch):
    _setup_figures(ties_env, monkeypatch)
    db, model_id, set_id = ties_env['db'], ties_env['model_id'], ties_env['set_id']
    n_steps = len(models3d.steps(db, model_id)['steps'])
    assert n_steps >= 2

    first_body = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps&step=1').get_data(as_text=True)
    assert 'data-bm-step-prev' not in first_body
    assert 'data-bm-step-next' in first_body

    last_body = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps&step={n_steps}').get_data(as_text=True)
    assert 'data-bm-step-prev' in last_body
    assert 'data-bm-step-next' not in last_body


def test_steps_tab_none_steps_shows_note(ties_env, app4, monkeypatch):
    set_id = ties_env['set_id']
    monkeypatch.setattr(models3d, 'steps', lambda *a, **kw: None)

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps')
    body = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert 'This model has no building steps.' in body
    assert 'bm-steps-panel' not in body
    assert 'bm-steps-strip' not in body
    assert 'data-bm-steps' not in body
    assert 'data-bm-step-current' not in body
    assert 'data-model-url=' in body


def test_steps_tab_empty_inst_shows_note(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db, name='empty-steps-set')
        add_model(db, item_id, state='ready', tmp_path=tmp_path)
    monkeypatch.setattr(models3d, 'sidecar', lambda db, mid: {'subs': ['main'], 'inst': [], 'parts': [], 'places': []})
    monkeypatch.setattr(models3d, 'placements', lambda db, mid: [])

    resp = logged_in(app4).get(f'/collection/item/{item_id}/3d?tab=steps')
    body = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert 'This model has no building steps.' in body
    assert 'bm-steps-panel' not in body
    assert 'bm-steps-strip' not in body
    assert 'data-bm-steps' not in body
    assert 'data-bm-step-current' not in body
    assert 'data-model-url=' in body


def test_steps_tab_stage_json_matches_models3d_steps_positions(ties_env, app4, monkeypatch):
    db, model_id, set_id = ties_env['db'], ties_env['model_id'], ties_env['set_id']
    _with_missing_copy(ties_env, monkeypatch, missing=1)
    expected = models3d.steps(db, model_id, copy_id='c1', sub='whole', with_positions=True)

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps&copy=c1')
    body = resp.get_data(as_text=True)
    assert resp.status_code == 200
    parsed = _parse_steps_attr(body)
    assert len(parsed) == len(expected['steps'])
    for got, exp in zip(parsed, expected['steps']):
        assert got['positions'] == exp['positions']
        assert got['step'] == exp['step']


def test_model_and_missing_tabs_omit_steps_attributes(ties_env, app4, monkeypatch):
    set_id = ties_env['set_id']
    _with_missing_copy(ties_env, monkeypatch, missing=1)

    for tab in ('model', 'missing'):
        body = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab={tab}&copy=c1').get_data(as_text=True)
        assert 'data-bm-steps' not in body
        assert 'data-bm-step-current' not in body
        assert 'bm-steps-panel' not in body


def test_steps_tab_markup_for_the_stepper_js(ties_env, app4, monkeypatch):
    _with_missing_copy(ties_env, monkeypatch, missing=1)
    set_id = ties_env['set_id']

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps&copy=c1')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    for needle in (
        'data-bm-steps=',
        'data-bm-step-current=',
        'data-bm-view="full"',
        'class="bm-steps-panel"',
        'class="bm-steps-controls"',
        'class="bm-steps-form"',
        'id="bm-step-input"',
        'data-bm-step-panel',
        'data-bm-strip-cell',
        'data-bm-step-index="0"',
    ):
        assert needle in body
