"""Tests for the full 3D view (#1101 slice 5) and related model helpers."""
from contextlib import closing
from copy import deepcopy
import html
import re

from brickwork.core import models3d
from brickwork.core.connect import connect
from tests.app4 import app4, client, pair, world, coll  # noqa: F401
from tests.model3d_helpers import add_model
from tests.test_model3d_sections_view import _fake_sections  # noqa: F401
from tests.test_model_buildable import _alternate_of_boxes
from tests.test_model_state import _setup_figures, ties_env  # noqa: F401
from tests.test_model_steps_tab import _with_missing_copy
from tests.web_fixtures import logged_in

_SYNTHETIC_SIDECAR = {
    'subs': ['main', 'main > tower.ldr', 'main > tower.ldr > roof.ldr', 'main > tower.ldr2'],
    'inst': [[0, 1, 1, 0, 0], [1, 4, 2, 1, 1], [2, 4, 3, 2, 2], [3, 5, 4, 3, 3]],
    'parts': ['3001.dat', '3002.dat', '3003.dat', '3004.dat'],
    'places': [0, 1, 2, 3],
}


def _seed_item(db, name='model3d-full-view-set'):
    item_id = db.execute("SELECT coalesce(max(id), 999999999) + 1 FROM item WHERE id>=1000000000").fetchone()[0]
    db.execute(
        "INSERT INTO item(id,origin,kind,kind_source,name,born_provider,born_namespace,born_key,created_at,updated_at) "
        "VALUES(?,'local','set','bricklink',?,'bricklink','S',?,'a','a')",
        (item_id, name, f'{name}-{item_id}'),
    )
    return item_id


def test_sub_name():
    assert models3d.sub_name('main > 6085 - Castle.ldr', '6085-1') == 'Castle'
    assert models3d.sub_name('main > 6085-1 - castle.ldr', '6085-1') == 'Castle'
    assert models3d.sub_name('main > 6086 - Castle.ldr', '6085-1') == '6086 - Castle'
    assert models3d.sub_name('main > tower.dat', '6085-1') == 'Tower'
    assert models3d.sub_name('main > tower.ldr > roof.ldr', '6085-1') == 'Roof'


def test_parse_sub():
    subs = _SYNTHETIC_SIDECAR['subs']
    assert models3d.parse_sub(None, subs) == 'whole'
    assert models3d.parse_sub('', subs) == 'whole'
    assert models3d.parse_sub('whole', subs) == 'whole'
    assert models3d.parse_sub('main', subs) == 'main'
    assert models3d.parse_sub('2', subs) == 2
    assert models3d.parse_sub('4', subs) == 'whole'
    assert models3d.parse_sub('0', subs) == 'whole'
    assert models3d.parse_sub('-1', subs) == 'whole'
    assert models3d.parse_sub('x', subs) == 'whole'
    assert models3d.parse_sub('1.0', subs) == 'whole'


def test_sub_mask_nested_by_whole_segments():
    assert models3d.sub_mask(_SYNTHETIC_SIDECAR, 1) == [1, 2]
    assert models3d.sub_mask(_SYNTHETIC_SIDECAR, 'main') == [0]
    assert models3d.sub_mask(_SYNTHETIC_SIDECAR, 'whole') is None


def test_full_view_out_of_range_or_junk_sub_ignored(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    monkeypatch.setattr(models3d, 'sidecar', lambda db, model_id: _SYNTHETIC_SIDECAR)
    auth_client = logged_in(app4)

    for raw_sub in ('9', 'junk', '0'):
        response = auth_client.get(f'/collection/item/{item_id}/3d?sub={raw_sub}')
        assert response.status_code == 200
        assert 'data-bm-shown' not in response.get_data(as_text=True)

    valid = auth_client.get(f'/collection/item/{item_id}/3d?sub=2')
    assert valid.status_code == 200
    assert 'data-bm-shown="[2]"' in valid.get_data(as_text=True)


def test_full_view_renders_with_ready_model(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    monkeypatch.setattr(models3d, 'sidecar', lambda db, model_id: _SYNTHETIC_SIDECAR)
    response = logged_in(app4).get(f'/collection/item/{item_id}/3d')
    body = response.get_data(as_text=True)

    assert response.status_code == 200
    assert 'data-model-url=' in body
    assert 'class="bm-credit"' in body
    assert 'Model:' in body
    assert 'LDraw Official Model Repository' in body


def test_full_view_redirects_without_ready_model(app4, pair):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)

    response = logged_in(app4).get(f'/collection/item/{item_id}/3d')

    assert response.status_code == 302
    location = response.headers['Location']
    assert f'/collection/item/{item_id}' in location
    assert not location.endswith('/3d')


def test_full_view_tab_links_keep_model_and_sub_and_placeholder_tabs(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)

    monkeypatch.setattr(models3d, 'sidecar', lambda db, model_id: _SYNTHETIC_SIDECAR)
    auth_client = logged_in(app4)

    fallback_resp = auth_client.get(f'/collection/item/{item_id}/3d?sub=2&tab=missing')
    fallback_body = fallback_resp.get_data(as_text=True)
    assert fallback_resp.status_code == 200
    assert 'Not built yet.' not in fallback_body
    assert 'data-bm-shown="[2]"' in fallback_body

    fallback_nav = re.search(r'<nav class="bm-full-tabs"[^>]*>(.*?)</nav>', fallback_body, re.DOTALL)
    assert fallback_nav is not None
    fallback_hrefs = [html.unescape(h) for h in re.findall(r'href="([^"]+)"', fallback_nav.group(1))]
    assert len(fallback_hrefs) == 2
    for href in fallback_hrefs:
        assert f'model={model["id"]}' in href
        assert 'sub=2' in href

    monkeypatch.setattr(
        'brickwork.core.collection.detail',
        lambda db, req_item_id, copy_id=None: {
            'item_id': req_item_id,
            'item_type': 'S',
            'wish': False,
            'item_no': '1000-1',
            'name': 'model3d-full-view-set',
            'selected': {'entity': 'copy', 'id': copy_id, 'completeness': None} if copy_id else None,
            'consists': [],
        },
    )
    missing_resp = auth_client.get(f'/collection/item/{item_id}/3d?sub=2&tab=missing&copy=c1')
    missing_body = missing_resp.get_data(as_text=True)
    assert missing_resp.status_code == 200
    assert 'Not built yet.' not in missing_body

    nav_match = re.search(r'<nav class="bm-full-tabs"[^>]*>(.*?)</nav>', missing_body, re.DOTALL)
    assert nav_match is not None
    hrefs = [html.unescape(h) for h in re.findall(r'href="([^"]+)"', nav_match.group(1))]
    assert len(hrefs) == 3
    for href in hrefs:
        assert f'model={model["id"]}' in href
        assert 'sub=2' in href
        assert 'copy=c1' in href

    steps_resp = auth_client.get(f'/collection/item/{item_id}/3d?sub=2&tab=steps')
    assert steps_resp.status_code == 200
    assert 'bm-steps-' in steps_resp.get_data(as_text=True)


def test_full_view_control_row_on_every_tab(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    monkeypatch.setattr(models3d, 'sidecar', lambda db, model_id: _SYNTHETIC_SIDECAR)
    auth_client = logged_in(app4)

    markers = (
        'data-bm-controls',
        'data-bm-zoom="in"',
        'data-bm-zoom="out"',
        'data-bm-camera="top"',
        'data-bm-camera="angled"',
        'data-bm-reset',
        'data-bm-spin',
        'data-bm-pan',
        'data-bm-see-through',
        'data-bm-keys',
        'data-bm-keys-list',
        'data-bm-fullscreen',
    )
    for query in ('', '?tab=missing'):
        response = auth_client.get(f'/collection/item/{item_id}/3d{query}')
        body = response.get_data(as_text=True)
        assert response.status_code == 200
        for marker in markers:
            assert len(re.findall(rf'{re.escape(marker)}(?![-\w])', body)) == 1
        assert 'data-bm-camera="angled" aria-pressed="true"' in body

    steps_resp = auth_client.get(f'/collection/item/{item_id}/3d?tab=steps')
    steps_body = steps_resp.get_data(as_text=True)
    assert steps_resp.status_code == 200
    assert 'bm-steps-' in steps_body
    assert 'data-bm-controls' in steps_body


def test_set_page_hero_link_and_triangle_cap(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)

    auth_client = logged_in(app4)
    under_cap = auth_client.get(f'/collection/item/{item_id}')
    under_body = under_cap.get_data(as_text=True)
    assert under_cap.status_code == 200
    assert f'href="/collection/item/{item_id}/3d' in under_body

    with closing(connect(pair)) as db, db:
        db.execute('UPDATE set_model SET triangles=? WHERE id=?', (models3d.HERO_MAX_TRIANGLES + 1, model['id']))

    over_cap = auth_client.get(f'/collection/item/{item_id}')
    over_body = over_cap.get_data(as_text=True)
    assert over_cap.status_code == 200
    assert 'View in 3D' in over_body
    assert f'/collection/item/{item_id}/3d' in over_body
    assert 'data-model-url=' not in over_body


def _stub_detail(progress=None):
    return lambda db, req_item_id, copy_id=None: {
        'item_id': req_item_id,
        'item_type': 'S',
        'wish': False,
        'item_no': '1000-1',
        'name': 'model3d-full-view-set',
        'selected': {'entity': 'copy', 'id': copy_id, 'completeness': None} if copy_id else None,
        'consists': [],
        'progress': progress,
        'figure_progress': None,
    }


def test_model_tab_panel_with_copy_and_missing(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)

    monkeypatch.setattr(models3d, 'sidecar', lambda db, model_id: _SYNTHETIC_SIDECAR)
    monkeypatch.setattr(
        'brickwork.core.collection.detail',
        _stub_detail({'total': 5, 'found': 3, 'to_check': 0, 'missing': 2, 'missing_pieces': 2, 'damaged_pieces': 0}),
    )
    response = logged_in(app4).get(f'/collection/item/{item_id}/3d?copy=c1')
    body = response.get_data(as_text=True)

    assert response.status_code == 200
    assert re.search(r'data-bm-play(?![-\w])', body)
    assert 'data-bm-missing-switch' in body
    assert 'data-bm-endcard' in body
    assert '<dt>Pieces in the model</dt>' in body
    assert '<dt>Steps</dt>' in body
    assert '<dt>Sub-models</dt>' in body
    assert 'class="bm-model-panel"' in body
    assert 'name="copy" value="c1"' in body
    assert 'name="tab" value="model"' in body
    assert f'name="model" value="{model["id"]}"' in body


def test_model_tab_panel_without_copy(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    monkeypatch.setattr(models3d, 'sidecar', lambda db, model_id: _SYNTHETIC_SIDECAR)
    monkeypatch.setattr('brickwork.core.collection.detail', _stub_detail())
    response = logged_in(app4).get(f'/collection/item/{item_id}/3d')
    body = response.get_data(as_text=True)

    assert response.status_code == 200
    assert re.search(r'data-bm-play(?![-\w])', body)
    assert 'data-bm-endcard' in body
    assert 'data-bm-missing-switch' not in body


def test_model_tab_panel_without_sub_models_and_steps(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    monkeypatch.setattr(
        models3d,
        'sidecar',
        lambda db, model_id: {'subs': ['main'], 'inst': [], 'parts': [], 'places': []},
    )
    monkeypatch.setattr('brickwork.core.collection.detail', _stub_detail())
    response = logged_in(app4).get(f'/collection/item/{item_id}/3d')
    body = response.get_data(as_text=True)

    assert response.status_code == 200
    assert '<dt>Pieces in the model</dt>' not in body
    assert '<dt>Steps</dt>' not in body
    assert '<dt>Sub-models</dt>' not in body
    assert 'class="bm-picker"' not in body
    assert re.search(r'data-bm-play(?![-\w])', body)
    assert 'data-bm-endcard' in body


def test_model_tab_show_keeps_copy_model_and_tab(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)

    monkeypatch.setattr(models3d, 'sidecar', lambda db, model_id: _SYNTHETIC_SIDECAR)
    monkeypatch.setattr(
        'brickwork.core.collection.detail',
        _stub_detail({'total': 5, 'found': 3, 'to_check': 0, 'missing': 2, 'missing_pieces': 2, 'damaged_pieces': 0}),
    )
    response = logged_in(app4).get(f'/collection/item/{item_id}/3d?copy=c1&sub=2')
    body = response.get_data(as_text=True)

    assert response.status_code == 200
    assert 'data-bm-shown="[2]"' in body
    assert body.index('class="bm-model-panel"') < body.index('class="bm-picker"')
    assert 'name="copy" value="c1"' in body
    assert 'name="tab" value="model"' in body
    assert f'name="model" value="{model["id"]}"' in body


def test_full_view_counts_survive_a_malformed_sidecar():
    from brickwork.web.model_views import _full_view_counts
    assert _full_view_counts({'inst': [[1, 4, 0, 0, 0], [2, 4, 2, 0, 0]], 'subs': ['main', 'a']}) == {'pieces': 2, 'steps': 3, 'subs': 1}
    assert _full_view_counts({'inst': [[1, 4, 0, 0, 0]]})['steps'] == 1, 'one step still counts'
    broken = _full_view_counts({'inst': [None, [3001, 4], [1, 4, None, 0, 0]]})
    assert broken['steps'] is None


def _parse_sub_with_main(raw, _subs):
    if raw == 'main':
        return 'main'
    if raw and raw.isdigit():
        return int(raw)
    return 'whole'


def test_apart_slider_on_model_with_sections(ties_env, app4, monkeypatch):
    set_id = ties_env['set_id']
    monkeypatch.setattr(models3d, 'sections', _fake_sections)

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    slider = re.search(r'<input\b[^>]*\bdata-bm-apart(?![-\w])[^>]*>', body)
    assert slider is not None
    tag = slider.group(0)
    assert 'type="range"' in tag
    assert 'min="0"' in tag
    assert 'max="1"' in tag
    assert 'step="0.01"' in tag
    assert 'aria-label="Pull the model apart"' in tag


def test_apart_slider_absent_without_sections(ties_env, app4, monkeypatch):
    set_id = ties_env['set_id']
    for value in (None, {'model_id': ties_env['model_id'], 'copy_id': None, 'sections': [], 'section_of': [None]}):
        monkeypatch.setattr(models3d, 'sections', lambda _db, _mid, copy_id=None, val=value: val)
        resp = logged_in(app4).get(f'/collection/item/{set_id}/3d')
        assert resp.status_code == 200
        assert 'data-bm-apart' not in resp.get_data(as_text=True)


def test_apart_slider_sub_choice(ties_env, app4, monkeypatch):
    set_id = ties_env['set_id']
    monkeypatch.setattr(models3d, 'sections', _fake_sections)
    monkeypatch.setattr(models3d, 'parse_sub', _parse_sub_with_main)
    monkeypatch.setattr(models3d, 'sub_mask', lambda _sc, _choice: None)
    auth_client = logged_in(app4)

    for query in ('', '?sub=whole'):
        resp = auth_client.get(f'/collection/item/{set_id}/3d{query}')
        assert resp.status_code == 200
        assert re.search(r'\bdata-bm-apart(?![-\w])', resp.get_data(as_text=True)) is not None

    for query in ('?sub=main', '?sub=1'):
        resp = auth_client.get(f'/collection/item/{set_id}/3d{query}')
        assert resp.status_code == 200
        assert 'data-bm-apart' not in resp.get_data(as_text=True)


def test_apart_slider_implies_sections_data(ties_env, app4, monkeypatch):
    set_id = ties_env['set_id']
    monkeypatch.setattr(models3d, 'sections', _fake_sections)
    monkeypatch.setattr(models3d, 'parse_sub', _parse_sub_with_main)
    monkeypatch.setattr(models3d, 'sub_mask', lambda _sc, _choice: None)
    auth_client = logged_in(app4)

    for query in ('', '?sub=whole'):
        resp = auth_client.get(f'/collection/item/{set_id}/3d{query}')
        body = resp.get_data(as_text=True)
        assert resp.status_code == 200
        assert re.search(r'\bdata-bm-apart(?![-\w])', body) is not None
        stage = re.search(r'<div\b[^>]*\bdata-bm-view="full"[^>]*>', body)
        assert stage is not None
        assert re.search(r'\bdata-sections=', stage.group(0)) is not None

    main_resp = auth_client.get(f'/collection/item/{set_id}/3d?sub=main')
    main_body = main_resp.get_data(as_text=True)
    assert main_resp.status_code == 200
    assert 'data-bm-apart' not in main_body


def _force_stuck(monkeypatch, stuck_idx):
    """Make `models3d.steps` report the copy stuck at the entry `stuck_idx` (None: a complete copy), and nothing else missing."""
    real_steps = models3d.steps

    def fake(db, model_id, copy_id=None, sub=None, with_positions=False):
        result = deepcopy(real_steps(db, model_id, copy_id=copy_id, sub=sub, with_positions=with_positions))
        if result is None or copy_id is None:
            return result
        for entry in result['steps']:
            for part in entry['parts']:
                part['missing'], part['have'] = 0, part['count']
        if stuck_idx is None or stuck_idx >= len(result['steps']):
            result['first_stuck_step'] = None
            return result
        entry = result['steps'][stuck_idx]
        entry['parts'][0]['missing'] = 1
        entry['parts'][0]['have'] = entry['parts'][0]['count'] - 1
        result['first_stuck_step'] = entry['step']
        return result

    monkeypatch.setattr(models3d, 'steps', fake)


def _panels(body):
    """Return `{step index: panel html}` for every step panel of the Building instructions tab."""
    found = {}
    for match in re.finditer(r'<section data-bm-step-panel data-bm-step-index="(\d+)".*?</section>', body, re.DOTALL):
        found[int(match.group(1))] = match.group(0)
    return found


def test_build_until_stuck_link_sentence_and_step_numbers(ties_env, app4, monkeypatch):
    db, model_id, set_id = ties_env['db'], ties_env['model_id'], ties_env['set_id']
    _with_missing_copy(ties_env, monkeypatch, missing=1)
    n_steps = len(models3d.steps(db, model_id, copy_id='c1')['steps'])
    assert n_steps >= 2
    stuck_idx = 1
    _force_stuck(monkeypatch, stuck_idx)
    last = stuck_idx                      # the stuck entry is step stuck_idx + 1; the last complete step is stuck_idx
    pieces = [
        sum(p['pieces'] for p in e['parts']) + e['untied']
        for e in models3d.steps(db, model_id, copy_id='c1')['steps']
    ]

    body = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps&copy=c1').get_data(as_text=True)
    text = html.unescape(body)

    sentence = f"Step {last} of {n_steps}, {sum(pieces[:stuck_idx])} of the model's {sum(pieces)} pieces."
    assert sentence in text
    link = re.search(r'<a class="bm-steps-stuck-btn" href="([^"]+)" data-bm-build-until-stuck>Build until stuck</a>', body)
    assert link is not None
    href = html.unescape(link.group(1))
    assert 'tab=steps' in href
    assert f'step={last}' in href
    assert f'STEP {last + 1} LACKS' in text      # the 0-based stuck entry is step N + 1 in the head, N in the link and sentence


def test_build_until_stuck_button_is_not_in_the_panel_with_the_callout(ties_env, app4, monkeypatch):
    db, model_id, set_id = ties_env['db'], ties_env['model_id'], ties_env['set_id']
    _with_missing_copy(ties_env, monkeypatch, missing=1)
    n_steps = len(models3d.steps(db, model_id, copy_id='c1')['steps'])
    assert n_steps >= 2
    _force_stuck(monkeypatch, 1)

    body = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps&copy=c1').get_data(as_text=True)
    panels = _panels(body)

    assert len(panels) == n_steps
    assert 'You can build up to here.' in panels[0]
    assert 'data-bm-build-until-stuck' not in panels[0]
    assert 'data-bm-build-until-stuck' in panels[1]


def test_copy_stuck_in_step_1_has_no_button_but_the_sentence_and_lines(ties_env, app4, monkeypatch):
    db, model_id, set_id = ties_env['db'], ties_env['model_id'], ties_env['set_id']
    _, real_detail = _with_missing_copy(ties_env, monkeypatch, missing=1)
    first_part = models3d.steps(db, model_id, copy_id='c1')['steps'][0]['parts'][0]
    name = real_detail(db, first_part['item_id'], colour=first_part['color_id'])['name']
    _force_stuck(monkeypatch, 0)

    body = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps&copy=c1').get_data(as_text=True)
    text = html.unescape(body)

    assert 'Build until stuck' not in body
    assert 'data-bm-build-until-stuck' not in body
    assert 'Step 1 already lacks parts.' in text
    assert 'bm-steps-stuck-first' in body
    assert name in text


def test_no_build_until_stuck_for_a_complete_copy(ties_env, app4, monkeypatch):
    set_id = ties_env['set_id']
    _with_missing_copy(ties_env, monkeypatch, missing=1)
    _force_stuck(monkeypatch, None)
    body = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps&copy=c1').get_data(as_text=True)
    assert 'Build until stuck' not in body
    assert 'already lacks parts' not in body
    assert 'You can build up to here.' not in body


def test_no_build_until_stuck_without_a_copy(ties_env, app4, monkeypatch):
    _setup_figures(ties_env, monkeypatch)
    body = logged_in(app4).get(f'/collection/item/{ties_env["set_id"]}/3d?tab=steps').get_data(as_text=True)
    assert 'Build until stuck' not in body
    assert 'already lacks parts' not in body


def test_no_build_until_stuck_without_steps(ties_env, app4, monkeypatch):
    set_id = ties_env['set_id']
    _with_missing_copy(ties_env, monkeypatch, missing=1)
    monkeypatch.setattr(models3d, 'steps', lambda *a, **kw: None)
    body = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps&copy=c1').get_data(as_text=True)
    assert 'This model has no building steps.' in body
    assert 'Build until stuck' not in body
    assert 'already lacks parts' not in body


def test_1619_missing_tab_lists_the_pieces_not_matched(app4, ties_env, monkeypatch):
    """The real page, not a rendered stand-in: "at least", the sentence and the list are on the Missing tab, and never "Nothing missing"."""
    _alternate_of_boxes(ties_env, monkeypatch, need=315, have=315, untied=[('99161.dat', 4, 2), ('99162.dat', 4, 1)])
    client = logged_in(app4)
    address = f"/collection/item/{ties_env['set_id']}/3d?model={ties_env['model_id']}&tab=missing"
    text = html.unescape(client.get(address + '&build=stock').get_data(as_text=True))
    assert 'I can build at least 99 % of this from my loose parts' in text
    assert 'Not matched · 2 lines · 3 pieces' in text
    assert 'Nothing missing' not in text and 'Still needed' not in text
    assert 'bm-nm-row' not in client.get(address).get_data(as_text=True)      # the switch is off


def test_1619_missing_tab_counts_what_is_still_needed_before_the_pieces_not_matched(app4, ties_env, monkeypatch):
    _alternate_of_boxes(ties_env, monkeypatch, need=5, have=2, untied=[('99161.dat', 4, 1)])
    address = f"/collection/item/{ties_env['set_id']}/3d?model={ties_env['model_id']}&tab=missing&build=stock"
    text = ' '.join(re.sub(r'<[^>]+>', ' ', html.unescape(logged_in(app4).get(address).get_data(as_text=True))).split())
    assert 'Still needed · 1 line · 3 pieces' in text
    assert text.index('Still needed') < text.index('Not matched · 1 line · 1 piece')
