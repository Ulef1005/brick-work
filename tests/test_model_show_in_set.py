"""Tests for "Show in the set" (`?part=`) in the full 3D view (#1482 C1)."""
import html
import json
import re
from urllib.parse import parse_qs, urlsplit

from brickwork.core import models3d
from tests.app4 import app4, coll, pair  # noqa: F401
from tests.test_model_state import _setup_figures, ties_env  # noqa: F401
from tests.test_model_steps_tab import _with_missing_copy
from tests.web_fixtures import logged_in


def _parse_highlight_attr(body):
    match = re.search(r"data-highlight=(?:'([^']*)'|\"([^\"]*)\")", body)
    if match is None:
        return None
    raw = match.group(1) if match.group(1) is not None else match.group(2)
    return json.loads(html.unescape(raw))


def _step_input_value(body):
    match = re.search(r'<input[^>]*id="bm-step-input"[^>]*>', body)
    assert match is not None
    val = re.search(r'value="(\d+)"', match.group(0))
    assert val is not None
    return int(val.group(1))


def _nav_href(body, label):
    match = re.search(rf'<a\b[^>]*href="([^"]*)"[^>]*>{re.escape(label)}</a>', body)
    return html.unescape(match.group(1)) if match is not None else None


def _expected_step_index(db, model_id, item_id, color_id=None, copy_id=None):
    places = models3d.part_places(db, model_id, item_id, color_id)
    steps_data = models3d.steps(db, model_id, copy_id=copy_id, with_positions=True)
    sc = models3d.sidecar(db, model_id)
    if places['count'] == 0 or not steps_data or not steps_data['steps']:
        return 0, places
    positions = places['positions']
    pos_set = set(positions)
    if copy_id is not None:
        state = models3d.copy_state(db, copy_id, model_id)
        if state is not None:
            target = sorted(pos for pos in state['missing'] if pos in pos_set)
            if not target:
                target = sorted(pos for pos in state['damaged'] if pos in pos_set)
            if target:
                tset = set(target)
                idx = next(
                    i for i, entry in enumerate(steps_data['steps'])
                    if any(pos in tset for pos in entry['positions'])
                )
                return idx, places
    inst = sc['inst']
    first_step = places['first_step']
    tset = {pos for pos in positions if inst[pos][2] == first_step}
    idx = next(
        i for i, entry in enumerate(steps_data['steps'])
        if any(pos in tset for pos in entry['positions'])
    )
    return idx, places


def test_show_in_set_without_copy_opens_first_step_and_highlights(ties_env, app4, monkeypatch):
    _setup_figures(ties_env, monkeypatch)
    db, model_id, set_id = ties_env['db'], ties_env['model_id'], ties_env['set_id']
    part_id, color_id = ties_env['wedge_id'], ties_env['c1']
    expected_idx, places = _expected_step_index(db, model_id, part_id, color_id)
    assert places['count'] > 0

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=model&part={part_id}:{color_id}')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert 'class="bm-steps-panel"' in body
    assert f'data-bm-step-current="{expected_idx}"' in body
    assert _step_input_value(body) == expected_idx + 1
    assert _parse_highlight_attr(body) == places['positions']
    assert 'This part is not in the model.' not in body

    show_all = _nav_href(body, 'Show all')
    assert show_all is not None
    query = parse_qs(urlsplit(show_all).query)
    assert 'part' not in query
    assert query.get('tab') == ['steps']
    assert query.get('step') == [str(expected_idx + 1)]


def test_show_in_set_figure_without_color(ties_env, app4, monkeypatch):
    _setup_figures(ties_env, monkeypatch)
    db, model_id, set_id = ties_env['db'], ties_env['model_id'], ties_env['set_id']
    fig_id = ties_env['fig_id']
    expected_idx, places = _expected_step_index(db, model_id, fig_id)
    assert places['count'] > 0

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?part={fig_id}')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert 'class="bm-steps-panel"' in body
    assert f'data-bm-step-current="{expected_idx}"' in body
    assert _parse_highlight_attr(body) == places['positions']


def test_show_in_set_with_copy_having_part_uses_computed_step(ties_env, app4, monkeypatch):
    db, model_id, set_id = ties_env['db'], ties_env['model_id'], ties_env['set_id']
    _with_missing_copy(ties_env, monkeypatch, missing=1)
    part_id, color_id = ties_env['wedge_id'], ties_env['c1']
    expected_idx, places = _expected_step_index(db, model_id, part_id, color_id, copy_id='c1')
    assert places['count'] > 0

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?copy=c1&part={part_id}:{color_id}')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert 'class="bm-steps-panel"' in body
    assert f'data-bm-step-current="{expected_idx}"' in body
    assert _step_input_value(body) == expected_idx + 1
    assert _parse_highlight_attr(body) == places['positions']

    show_all = _nav_href(body, 'Show all')
    assert show_all is not None
    query = parse_qs(urlsplit(show_all).query)
    assert 'part' not in query
    assert query.get('copy') == ['c1']
    assert query.get('tab') == ['steps']


def test_show_in_set_with_copy_missing_part_opens_first_missing_step(ties_env, app4, monkeypatch):
    db, model_id, set_id = ties_env['db'], ties_env['model_id'], ties_env['set_id']
    (line, positions), _ = _with_missing_copy(ties_env, monkeypatch, missing=1)
    bw_path = models3d._models_dir(db) / f'{model_id}.bw.json'
    sc = json.loads(bw_path.read_text(encoding='utf-8'))
    max_step = max((row[2] for row in sc['inst']), default=0)
    sc['inst'][positions[-1]][2] = max(1, max_step)
    bw_path.write_text(json.dumps(sc), encoding='utf-8')
    part_id, color_id = line['item_id'], line['color_id']
    first_place_idx, _ = _expected_step_index(db, model_id, part_id, color_id)
    expected_idx, places = _expected_step_index(db, model_id, part_id, color_id, copy_id='c1')
    assert expected_idx != first_place_idx

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?copy=c1&part={part_id}:{color_id}')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert 'class="bm-steps-panel"' in body
    assert f'data-bm-step-current="{expected_idx}"' in body
    assert _step_input_value(body) == expected_idx + 1
    assert _parse_highlight_attr(body) == places['positions']

    explicit = logged_in(app4).get(f'/collection/item/{set_id}/3d?copy=c1&part={part_id}:{color_id}&step=1')
    explicit_body = explicit.get_data(as_text=True)
    assert explicit.status_code == 200
    assert 'data-bm-step-current="0"' in explicit_body
    assert _parse_highlight_attr(explicit_body) == places['positions']


def test_show_in_set_absent_part_opens_step_one_with_note_and_no_highlight(ties_env, app4, monkeypatch):
    _setup_figures(ties_env, monkeypatch)
    set_id = ties_env['set_id']

    for query in ('part=999999:1', f'part={ties_env["lamp_id"]}:{ties_env["c1"]}'):
        resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?{query}')
        body = resp.get_data(as_text=True)
        assert resp.status_code == 200
        assert 'class="bm-steps-panel"' in body
        assert 'data-bm-step-current="0"' in body
        assert _step_input_value(body) == 1
        assert 'This part is not in the model.' in body
        assert 'data-highlight' not in body
        show_all = _nav_href(body, 'Show all')
        assert show_all is not None
        assert 'part' not in parse_qs(urlsplit(show_all).query)


def test_show_in_set_garbage_part_ignored(ties_env, app4, monkeypatch):
    _setup_figures(ties_env, monkeypatch)
    set_id = ties_env['set_id']
    client = logged_in(app4)

    for bad in ('abc', '1:2:3', '', '0', '0:1', '-1:2', '9' * 5000, '1:' + '9' * 40):
        resp = client.get(f'/collection/item/{set_id}/3d?part={bad}')
        body = resp.get_data(as_text=True)
        assert resp.status_code == 200
        assert 'class="bm-model-panel"' in body
        assert 'class="bm-steps-panel"' not in body
        assert 'data-highlight' not in body
        assert 'Show all' not in body
        assert 'This part is not in the model.' not in body

        steps_resp = client.get(f'/collection/item/{set_id}/3d?tab=steps&part={bad}')
        steps_body = steps_resp.get_data(as_text=True)
        assert steps_resp.status_code == 200
        assert 'class="bm-steps-panel"' in steps_body
        assert 'data-highlight' not in steps_body
        assert 'Show all' not in steps_body
        assert 'This part is not in the model.' not in steps_body


def test_show_in_set_nav_links_and_form_carry_part_while_show_all_drops_it(ties_env, app4, monkeypatch):
    _setup_figures(ties_env, monkeypatch)
    db, model_id, set_id = ties_env['db'], ties_env['model_id'], ties_env['set_id']
    n_steps = len(models3d.steps(db, model_id)['steps'])
    assert n_steps >= 2
    part_val = f'{ties_env["box_id"]}:{ties_env["c4"]}'
    client = logged_in(app4)

    first_body = client.get(f'/collection/item/{set_id}/3d?part={part_val}&step=1').get_data(as_text=True)
    next_href = _nav_href(first_body, 'Next')
    assert next_href is not None
    assert parse_qs(urlsplit(next_href).query).get('part') == [part_val]
    show_all_first = _nav_href(first_body, 'Show all')
    assert show_all_first is not None
    assert 'part' not in parse_qs(urlsplit(show_all_first).query)
    assert f'name="part" value="{part_val}"' in first_body

    last_body = client.get(f'/collection/item/{set_id}/3d?part={part_val}&step={n_steps}').get_data(as_text=True)
    prev_href = _nav_href(last_body, 'Back')
    assert prev_href is not None
    assert parse_qs(urlsplit(prev_href).query).get('part') == [part_val]
    show_all_last = _nav_href(last_body, 'Show all')
    assert show_all_last is not None
    assert 'part' not in parse_qs(urlsplit(show_all_last).query)

    nav_match = re.search(r'<nav class="bm-full-tabs"[^>]*>(.*?)</nav>', first_body, re.DOTALL)
    assert nav_match is not None
    for href in re.findall(r'href="([^"]+)"', nav_match.group(1)):
        assert 'part' not in parse_qs(urlsplit(html.unescape(href)).query)
