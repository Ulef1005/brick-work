"""#1486 part C1: full 3D view with ?build=stock and _build_gap_data."""
from contextlib import closing
import html
import json
import re
from urllib.parse import parse_qs, urlsplit

import pytest

from brickwork.core import build_scout, models3d
from brickwork.core.connect import connect
from brickwork.web import model_views
from tests.app4 import app4, coll, pair  # noqa: F401
from tests.test_model_state import ties_env  # noqa: F401
from tests.web_fixtures import logged_in


@pytest.fixture(autouse=True)
def _clear_scout_cache():
    build_scout._SCOUTS.clear()
    yield
    build_scout._SCOUTS.clear()


def _spy_render(monkeypatch):
    calls = []
    real_render = model_views.render_no_store

    def spy(template, **kwargs):
        calls.append(kwargs)
        return real_render(template, **kwargs)

    monkeypatch.setattr(model_views, 'render_no_store', spy)
    return calls


def test_r4_build_stock_missing_tab_lists_all_gap_lines(ties_env, app4, monkeypatch):
    db, set_id, model_id = ties_env['db'], ties_env['set_id'], ties_env['model_id']
    gaps, figure_gaps = build_scout.set_gaps(db, set_id)
    assert len(gaps) + len(figure_gaps) > 1
    monkeypatch.setattr(build_scout, 'MAX_LINES', 1)
    render_calls = _spy_render(monkeypatch)

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=missing&build=stock')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    ctx = render_calls[-1]
    assert ctx['build_on'] is True
    assert ctx['copy'] is None
    assert len(ctx['gap_lines']) + len(ctx['unplaced']) == len(gaps) + len(figure_gaps)
    assert len(re.findall(r'class="bm-gap-line"', body)) == len(ctx['gap_lines'])
    for row in ctx['gap_lines']:
        cid = 'none' if row['color_id'] is None else row['color_id']
        assert f'data-bm-line="{row["item_id"]}-{cid}"' in body
    if ctx['unplaced']:
        assert f'Not in the model: {len(ctx["unplaced"])} line' in body

    assert f'/models/buildable/{set_id}?model={model_id}' in html.unescape(body)
    assert '/models/copy-state/' not in body
    toggle = urlsplit(ctx['build_url'])
    assert toggle.path == f'/collection/item/{set_id}/3d'
    toggle_qs = parse_qs(toggle.query)
    assert 'build' not in toggle_qs
    assert toggle_qs['tab'] == ['missing']
    assert toggle_qs['model'] == [str(model_id)]
    assert 'copy' not in toggle_qs

    nav_match = re.search(r'<nav class="bm-full-tabs"[^>]*>(.*?)</nav>', body, re.DOTALL)
    assert nav_match is not None
    hrefs = [html.unescape(h) for h in re.findall(r'href="([^"]+)"', nav_match.group(1))]
    assert len(hrefs) == 3
    assert all('build=stock' in h and 'copy=' not in h for h in hrefs)
    assert 'name="build" value="stock"' in body


def test_r5_copy_wins_over_build_stock(ties_env, app4, pair, monkeypatch):
    set_id, model_id = ties_env['set_id'], ties_env['model_id']
    ties_env['coll'].add_stock('part', ties_env['box_id'], colour=ties_env['c4'], quantity=1)
    with closing(connect(pair)) as copy_db:
        copy_id = build_scout.build_set(copy_db, set_id)['copy_id']
    render_calls = _spy_render(monkeypatch)

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=missing&build=stock&copy={copy_id}')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    ctx = render_calls[-1]
    assert ctx['build_on'] is False
    assert ctx['copy'] == copy_id
    assert f'/models/copy-state/{copy_id}?model={model_id}' in html.unescape(body)
    assert '/models/buildable/' not in body
    nav_match = re.search(r'<nav class="bm-full-tabs"[^>]*>(.*?)</nav>', body, re.DOTALL)
    assert nav_match is not None
    hrefs = [html.unescape(h) for h in re.findall(r'href="([^"]+)"', nav_match.group(1))]
    assert all('build=stock' not in h and f'copy={copy_id}' in h for h in hrefs)


def test_r5a_live_copy_wins_without_copy_argument(ties_env, app4, pair, monkeypatch):
    set_id = ties_env['set_id']
    ties_env['coll'].add_stock('part', ties_env['box_id'], colour=ties_env['c4'], quantity=1)
    with closing(connect(pair)) as copy_db:
        build_scout.build_set(copy_db, set_id)
    render_calls = _spy_render(monkeypatch)

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?build=stock')

    assert resp.status_code == 200
    assert render_calls[-1]['build_on'] is False
    assert '/models/buildable/' not in resp.get_data(as_text=True)


def test_r5b_missing_buildable_falls_back_to_model_tab(ties_env, app4, monkeypatch):
    set_id = ties_env['set_id']
    monkeypatch.setattr(models3d, 'buildable', lambda db, mid: None)
    render_calls = _spy_render(monkeypatch)

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=missing&build=stock')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    ctx = render_calls[-1]
    assert ctx['build_on'] is False
    assert ctx['tab'] == 'model'
    assert ctx['state_url'] is None
    assert 'bm-missing-panel' not in body
    assert '/models/buildable/' not in body
    nav_match = re.search(r'<nav class="bm-full-tabs"[^>]*>(.*?)</nav>', body, re.DOTALL)
    assert nav_match is not None
    hrefs = [html.unescape(h) for h in re.findall(r'href="([^"]+)"', nav_match.group(1))]
    assert len(hrefs) == 2
    assert all('build=stock' not in h for h in hrefs)


def test_build_gap_data_positions_equal_sorted_buildable_missing(ties_env):
    db, set_id, model_id = ties_env['db'], ties_env['set_id'], ties_env['model_id']
    ties_env['coll'].add_stock('part', ties_env['box_id'], colour=ties_env['c4'], quantity=1)
    buildable = models3d.buildable(db, model_id)

    gap_lines, _unplaced, gap_positions = model_views._build_gap_data(db, model_id, set_id, buildable)

    parsed_positions = json.loads(gap_positions)
    assert parsed_positions == sorted(buildable['missing'])
    box_row = next(r for r in gap_lines if r['item_id'] == ties_env['box_id'] and r['color_id'] == ties_env['c4'])
    assert box_row['missing'] == 2
    assert box_row['quantity'] == 3
    assert box_row['positions'] == [0, 1, 2]
    assert 0 not in parsed_positions
    assert 1 in parsed_positions and 2 in parsed_positions
    for key in ('item_id', 'color_id', 'name', 'number_text', 'color_name', 'rgb', 'ink', 'image', 'missing', 'quantity'):
        assert key in box_row


def test_switch_on_when_build_stock(ties_env, app4):
    set_id = ties_env['set_id']
    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=missing&build=stock')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    switch = re.search(r'<a[^>]*data-bm-build-switch[^>]*>', body)
    assert switch is not None
    assert 'aria-checked="true"' in switch.group(0)
    assert 'Only the pieces you still need are marked' in body


def test_switch_off_without_build_param(ties_env, app4):
    set_id = ties_env['set_id']
    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    switch = re.search(r'<a[^>]*data-bm-build-switch[^>]*>', body)
    assert switch is not None
    tag = switch.group(0)
    assert 'aria-checked="false"' in tag
    href = re.search(r'href="([^"]+)"', tag)
    assert href is not None
    assert 'build=stock' in html.unescape(href.group(1))


STOCK_MARK = '<div class="bm-steps-callout"><p><b>'


def _stock_box(body):
    start = body.index(STOCK_MARK)
    return body[start:body.index('</div>', start)]


def _stock_section(body):
    start = body.index(STOCK_MARK)
    return body[start:body.index('</section>', start)]


def _stock_number(db, model_id):
    buildable = models3d.buildable(db, model_id)
    assert buildable is not None
    assert buildable['first_stuck_step'] is not None
    result = models3d.steps(db, model_id, state=buildable, with_positions=True)
    assert result['copy_id'] is None
    steps = [entry['step'] for entry in result['steps']]
    return steps.index(buildable['first_stuck_step']) + 1


def test_stock_steps_marks_first_missing_step(ties_env, app4):
    db, set_id, model_id = ties_env['db'], ties_env['set_id'], ties_env['model_id']
    ties_env['coll'].add_stock('part', ties_env['box_id'], colour=ties_env['c4'], quantity=1)
    number = _stock_number(db, model_id)

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps&build=stock')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    box = _stock_box(body)
    assert f'<b>First missing part, here at step {number}.</b>' in box
    if number > 1:
        assert f'Up to step {number - 1} your loose parts are enough.' in box
    else:
        assert 'Up to step' not in box
    assert 'Build until stuck' not in body


def test_stock_marker_has_no_counts_and_parts_show_n_times(ties_env, app4):
    set_id = ties_env['set_id']
    ties_env['coll'].add_stock('part', ties_env['box_id'], colour=ties_env['c4'], quantity=1)

    body = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps&build=stock').get_data(as_text=True)

    box = _stock_box(body)
    text = re.sub(r'<b>.*?</b>', '', box)       # the bold title names the missing part itself
    for word in ('have', 'MISSING', 'missing'):
        assert word not in text
    section = _stock_section(body)
    assert 'bm-steps-have' not in section
    assert 'bm-steps-missing' not in section
    assert not re.search(r'<span class="mono">× \d+</span>', section)
    if 'bm-steps-count' in section:
        assert re.search(r'<span class="bm-steps-count"><span class="mono">\d+ ×</span></span>', section)


def test_stock_marker_at_step_one_has_no_up_to_sentence(ties_env, app4, monkeypatch):
    set_id = ties_env['set_id']
    ties_env['coll'].add_stock('part', ties_env['box_id'], colour=ties_env['c4'], quantity=1)
    real_steps = models3d.steps

    def first_step_stuck(*args, **kwargs):
        result = real_steps(*args, **kwargs)
        if result is not None and result['steps']:
            for part in result['steps'][0]['parts']:
                part['missing'] = max(part.get('missing') or 0, 1)           # a part of the first step is lacking
        return result

    monkeypatch.setattr(models3d, 'steps', first_step_stuck)

    body = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps&build=stock').get_data(as_text=True)

    assert 'First missing part, here at step 1.' in _stock_box(body)
    assert 'Up to step' not in body


def test_stock_marker_absent_for_a_live_copy(ties_env, app4, pair):
    set_id = ties_env['set_id']
    ties_env['coll'].add_stock('part', ties_env['box_id'], colour=ties_env['c4'], quantity=1)
    with closing(connect(pair)) as copy_db:
        build_scout.build_set(copy_db, set_id)

    body = logged_in(app4).get(f'/collection/item/{set_id}/3d?build=stock&tab=steps').get_data(as_text=True)

    assert STOCK_MARK not in body
    assert 'Up to step' not in body


def test_stock_marker_absent_without_build_switch(ties_env, app4):
    set_id = ties_env['set_id']
    ties_env['coll'].add_stock('part', ties_env['box_id'], colour=ties_env['c4'], quantity=1)

    body = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps').get_data(as_text=True)

    assert STOCK_MARK not in body
    assert 'Up to step' not in body


def test_stock_marker_absent_when_nothing_is_missing(ties_env, app4, monkeypatch):
    set_id = ties_env['set_id']
    monkeypatch.setattr(models3d, 'buildable', lambda db, mid: None)

    body = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps&build=stock').get_data(as_text=True)

    assert STOCK_MARK not in body
    assert 'Up to step' not in body


def test_stock_marker_absent_for_a_model_without_steps(ties_env, app4, monkeypatch):
    set_id = ties_env['set_id']
    monkeypatch.setattr(models3d, 'steps', lambda *args, **kwargs: None)

    body = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps&build=stock').get_data(as_text=True)

    assert 'This model has no building steps.' in body
    assert STOCK_MARK not in body


def test_switch_hidden_for_copy(ties_env, app4, pair):
    set_id = ties_env['set_id']
    ties_env['coll'].add_stock('part', ties_env['box_id'], colour=ties_env['c4'], quantity=1)
    with closing(connect(pair)) as copy_db:
        copy_id = build_scout.build_set(copy_db, set_id)['copy_id']

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?copy={copy_id}')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert 'data-bm-build-switch' not in body


def test_switch_hidden_for_a_live_copy_without_copy_argument(ties_env, app4, pair):
    set_id, model_id = ties_env['set_id'], ties_env['model_id']
    ties_env['coll'].add_stock('part', ties_env['box_id'], colour=ties_env['c4'], quantity=1)
    with closing(connect(pair)) as copy_db:
        build_scout.build_set(copy_db, set_id)

    client = logged_in(app4)
    resp = client.get(f'/collection/item/{set_id}/3d')
    assert resp.status_code == 200
    assert 'data-bm-build-switch' not in resp.get_data(as_text=True)

    resp_model = client.get(f'/collection/item/{set_id}/3d?tab=model&model={model_id}')
    assert resp_model.status_code == 200
    assert 'data-bm-build-switch' not in resp_model.get_data(as_text=True)


def test_switch_shown_for_a_set_without_a_copy(ties_env, app4):
    set_id = ties_env['set_id']
    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    switch = re.search(r'<a[^>]*data-bm-build-switch[^>]*>', body)
    assert switch is not None
    href = re.search(r'href="([^"]+)"', switch.group(0))
    assert href is not None
    assert 'build=stock' in html.unescape(href.group(1))

