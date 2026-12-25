"""#1584: the full view's Building instructions follow the chosen model, and stock mode reads an alternate's own part list."""
import html
import json
import re

import pytest

from brickwork.core import build_scout, models3d
from brickwork.core.media import media_root
from brickwork.web import model_views
from tests.app4 import app4, coll, pair  # noqa: F401
from tests.model3d_helpers import add_model
from tests.test_model_buildable import _stock_other_lines
from tests.test_model_state import ties_env  # noqa: F401
from tests.web_fixtures import logged_in

EXTRA_WEDGES = 3        # the alternate's third step: three more wedges (1×1 colour 1) than the set's list holds (2)


@pytest.fixture(autouse=True)
def _clear_scout_cache():
    build_scout._SCOUTS.clear()
    yield
    build_scout._SCOUTS.clear()


@pytest.fixture
def alt_env(ties_env):
    """The ties set with a second, alternate model: the main model's instances in steps 0 and 1, then a step 2 of extra wedges."""
    db = ties_env['db']
    alt = add_model(db, ties_env['set_id'], state='ready', fixture='model3d_ties', position=1, flags=['alternate'], title='B-Model')
    path = media_root(db) / 'data' / 'models' / f"{alt['id']}.bw.json"
    sc = json.loads(path.read_text(encoding='utf-8'))
    wedge = sc['parts'].index('bwt-wedge.dat')
    sc['inst'] = sc['inst'] + [[wedge, 1, 2, 0, 0] for _ in range(EXTRA_WEDGES)]
    sc['maxStep'] = 2
    path.write_text(json.dumps(sc), encoding='utf-8')
    db.commit()
    return {**ties_env, 'alt_id': alt['id']}


def _spy_render(monkeypatch):
    calls = []
    real_render = model_views.render_no_store

    def spy(template, **kwargs):
        calls.append(kwargs)
        return real_render(template, **kwargs)

    monkeypatch.setattr(model_views, 'render_no_store', spy)
    return calls


def _steps_attr(body):
    match = re.search(r"data-bm-steps='([^']*)'", body)
    assert match is not None
    return json.loads(html.unescape(match.group(1)))


def _tab_hrefs(body):
    nav = re.search(r'<nav class="bm-full-tabs"[^>]*>(.*?)</nav>', body, re.DOTALL)
    assert nav is not None
    return [html.unescape(h) for h in re.findall(r'href="([^"]+)"', nav.group(1))]


@pytest.mark.parametrize('which, total', [('alt_id', 3), ('model_id', 2)])
def test_steps_tab_follows_the_chosen_model(alt_env, app4, which, total):
    set_id, model_id = alt_env['set_id'], alt_env[which]
    other = alt_env['model_id' if which == 'alt_id' else 'alt_id']
    expected = models3d.steps(alt_env['db'], model_id, with_positions=True)
    assert len(expected['steps']) == total

    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=steps&model={model_id}')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert f'data-model-url="/models/{model_id}.glb' in body
    assert f'/models/{other}.glb' not in body
    shown = _steps_attr(body)
    assert [entry['step'] for entry in shown] == [entry['step'] for entry in expected['steps']]
    assert [entry['positions'] for entry in shown] == [entry['positions'] for entry in expected['steps']]
    assert f'<span>of {total}</span>' in body
    hrefs = _tab_hrefs(body)
    assert hrefs and all(f'model={model_id}' in h for h in hrefs)
    nxt = re.search(r'data-bm-step-next href="([^"]+)"', body)
    assert nxt is not None and f'model={model_id}' in html.unescape(nxt.group(1))
    assert f'name="model" value="{model_id}"' in body


def _wedge_positions(db, model_id, wedge_id, c1):
    return [pos for pos, entry in enumerate(models3d.placements(db, model_id)) if entry == (wedge_id, c1)]


def test_stock_mode_alternate_is_stuck_on_its_own_extra_part(alt_env):
    db, model_id, alt_id = alt_env['db'], alt_env['model_id'], alt_env['alt_id']
    wedge_id, c1 = alt_env['wedge_id'], alt_env['c1']
    _stock_other_lines(alt_env)              # the loose stock holds the whole set's list
    main_state = models3d.buildable(db, model_id)
    assert main_state['missing'] == []
    assert main_state['first_stuck_step'] is None
    assert main_state['percent'] == build_scout.set_detail(db, alt_env['set_id'])['percent'] == 100

    alt_state = models3d.buildable(db, alt_id)
    wedges = _wedge_positions(db, alt_id, wedge_id, c1)
    assert len(wedges) == 2 + EXTRA_WEDGES
    assert alt_state['missing'] == wedges[-EXTRA_WEDGES:]
    assert alt_state['first_stuck_step'] == 2
    assert alt_state['missing_placed'] == EXTRA_WEDGES
    assert alt_state['missing_not_placed'] == 0
    assert alt_state['missing_parts'] == EXTRA_WEDGES
    assert alt_state['missing_lines'] == 1
    assert alt_state['export_url'] == f"/workbench/build-scout/{alt_env['set_id']}/missing.xml?model={alt_id}"       # its own missing parts (#1618)
    assert models3d.stock_gaps(db, alt_id) == ({(wedge_id, c1): {'missing': EXTRA_WEDGES, 'damaged': 0, 'quantity': 2 + EXTRA_WEDGES}}, {})


def test_stock_mode_alternate_misses_nothing_while_the_set_does(alt_env, app4, monkeypatch):
    db, set_id, model_id, alt_id = alt_env['db'], alt_env['set_id'], alt_env['model_id'], alt_env['alt_id']
    lamp = (alt_env['lamp_id'], alt_env['c1'])
    assert lamp not in models3d.placements(db, alt_id)        # the alternate does not use the lamp
    _stock_other_lines(alt_env, skip={lamp, (alt_env['wedge_id'], alt_env['c1'])})
    alt_env['coll'].add_stock('part', alt_env['wedge_id'], colour=alt_env['c1'], quantity=2 + EXTRA_WEDGES)

    main_state = models3d.buildable(db, model_id)
    assert main_state['percent'] < 100
    assert main_state['export_url'] == f'/workbench/build-scout/{set_id}/missing.xml'
    alt_state = models3d.buildable(db, alt_id)
    # every matched piece is there; the pieces the set's list does not have keep the answer from being complete (#1619)
    assert alt_state['not_matched'] == models3d.placements(db, alt_id).count(None) > 0
    assert alt_state['complete'] is False
    assert alt_state['parts_available'] + alt_state['not_matched'] == alt_state['parts_total']
    assert alt_state['missing'] == []
    assert alt_state['missing_lines'] == alt_state['missing_parts'] == 0
    assert alt_state['first_stuck_step'] is None
    assert alt_state['export_url'] is None     # the link is for the alternate's own gaps, and it misses nothing (#1618)

    render_calls = _spy_render(monkeypatch)
    resp = logged_in(app4).get(f'/collection/item/{set_id}/3d?tab=missing&build=stock&model={alt_id}')
    assert resp.status_code == 200
    assert render_calls[-1]['gap_lines'] == []
    assert render_calls[-1]['unplaced'] == []


def test_stock_mode_main_model_result_is_unchanged(alt_env):
    db, set_id, model_id = alt_env['db'], alt_env['set_id'], alt_env['model_id']
    alt_env['coll'].add_stock('part', alt_env['box_id'], colour=alt_env['c4'], quantity=1)
    _stock_other_lines(alt_env, skip={(alt_env['box_id'], alt_env['c4'])})
    gaps, figure_gaps = build_scout.set_gaps(db, set_id)
    numbers = build_scout.set_detail(db, set_id)
    state = models3d.buildable(db, model_id)
    assert state == {
        **models3d.state_for_gaps(db, model_id, gaps, figure_gaps),
        'complete': False,
        'percent': numbers['percent'],
        'parts_available': numbers['parts_available'],
        'parts_total': numbers['parts_total'],
        'missing_parts': numbers['missing_parts'],
        'missing_lines': numbers['missing_lines'],
        'missing_figures': numbers['missing_figures'],
        'not_matched': 0,
        'not_matched_lines': [],
        'export_url': f'/workbench/build-scout/{set_id}/missing.xml',
    }
    assert state['missing'] == [1, 2]
    assert models3d.stock_gaps(db, model_id) == (gaps, figure_gaps)


def test_stock_switch_shows_the_alternates_extra_part_as_the_stuck_cause(alt_env, app4, monkeypatch):
    set_id, alt_id = alt_env['set_id'], alt_env['alt_id']
    wedge_id, c1 = alt_env['wedge_id'], alt_env['c1']
    _stock_other_lines(alt_env)
    render_calls = _spy_render(monkeypatch)
    client = logged_in(app4)

    resp = client.get(f'/collection/item/{set_id}/3d?tab=steps&build=stock&model={alt_id}')
    body = resp.get_data(as_text=True)
    assert resp.status_code == 200
    steps_data = render_calls[-1]['steps_data']
    stuck = [entry for entry in steps_data['steps'] if entry['callout'] and entry['callout']['kind'] == 'stock_stuck']
    assert [entry['number'] for entry in stuck] == [3]
    assert 'First missing part, here at step 3.' in body
    assert [(line['item_id'], line['color_id']) for line in stuck[0]['lines'] if not line['untied']] == [(wedge_id, c1)]

    resp = client.get(f'/collection/item/{set_id}/3d?tab=missing&build=stock&model={alt_id}')
    assert resp.status_code == 200
    ctx = render_calls[-1]
    assert [(row['item_id'], row['color_id'], row['missing']) for row in ctx['gap_lines']] == [(wedge_id, c1, EXTRA_WEDGES)]
    assert ctx['unplaced'] == []


def test_stock_mode_gives_no_answer_for_an_alternate_that_lacks_parts(alt_env):
    """Review of #1584: a file flagged as lacking parts would leave them out and could read complete, so no stock answer."""
    db, alt_id = alt_env['db'], alt_env['alt_id']
    db.execute("UPDATE set_model SET flags = ? WHERE id = ?", (json.dumps(['alternate', 'missing_parts']), alt_id))
    db.commit()
    assert models3d.buildable(db, alt_id) is None
    assert models3d.stock_gaps(db, alt_id) is None

