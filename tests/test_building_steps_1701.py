"""#1701: the eight findings on building steps and the 3D set page data."""
from contextlib import closing
from pathlib import Path
import re

import pytest

from brickwork.core import build_scout, collection, models3d, stand_ins
from brickwork.core.connect import connect
from brickwork.web import model_views
from tests.app4 import app4, coll, pair  # noqa: F401
from tests.model3d_helpers import add_model
from tests.test_model_state import ties_env, _base_consists, _mock_sidecar_state  # noqa: F401
from tests.test_model_steps import _rewrite_stepless
from tests.test_model_still import _auth_with_csrf, _make_png, _seed_item
from tests.web_fixtures import logged_in

TEMPLATES = Path(__file__).resolve().parent.parent / 'templates' / 'web' / 'toni'


def _steps_of(monkeypatch, *, sc, placed, consists):
    monkeypatch.setattr(stand_ins, 'for_copy', lambda _db, _copy_id: {})
    _mock_sidecar_state(monkeypatch, sc=sc, placed=placed, consists=consists)
    return models3d.steps(None, 1, 'c1')


# 1: items, not model pieces


def test_figure_line_counts_figures_not_pieces(monkeypatch):
    sc = {'parts': ['3626.dat'], 'inst': [[0, 1, 0, 0, 0] for _ in range(4)]}
    placed = [(500, None, 0), (500, None, 0), (500, None, 1), (500, None, 1)]
    consists = [{'item_id': 500, 'color_id': None, 'quantity': 2, 'missing': 1, 'damaged': 0, 'spare': False}]
    result = _steps_of(monkeypatch, sc=sc, placed=placed, consists=consists)
    assert result['steps'][0]['parts'] == [{'item_id': 500, 'color_id': None, 'count': 2, 'pieces': 4, 'missing': 1, 'have': 1}]


def test_split_part_counts_once_per_whole_part(monkeypatch):
    sc = {'parts': ['2429.dat', '2430.dat'], 'inst': [[0, 1, 0, 0, 0], [1, 1, 0, 0, 0], [0, 1, 1, 0, 0], [1, 1, 1, 0, 0]]}
    placed = [(100, 1), (100, 1, 'with'), (100, 1), (100, 1, 'with')]
    consists = [{'item_id': 100, 'color_id': 1, 'quantity': 2, 'missing': 1, 'damaged': 0, 'spare': False}]
    result = _steps_of(monkeypatch, sc=sc, placed=placed, consists=consists)
    assert [step['parts'] for step in result['steps']] == [
        [{'item_id': 100, 'color_id': 1, 'count': 1, 'pieces': 2, 'missing': 0, 'have': 1}],
        [{'item_id': 100, 'color_id': 1, 'count': 1, 'pieces': 2, 'missing': 1, 'have': 0}],
    ]


def test_line_with_only_second_halves_stays_with_count_zero(monkeypatch):
    sc = {'parts': ['2429.dat', '2430.dat'], 'inst': [[0, 1, 0, 0, 0], [1, 1, 1, 0, 0]]}
    placed = [(100, 1), (100, 1, 'with')]
    consists = [{'item_id': 100, 'color_id': 1, 'quantity': 1, 'missing': 0, 'damaged': 0, 'spare': False}]
    result = _steps_of(monkeypatch, sc=sc, placed=placed, consists=consists)
    assert result['steps'][1]['parts'] == [{'item_id': 100, 'color_id': 1, 'count': 0, 'pieces': 1, 'missing': 0, 'have': 0}]


def test_steps_view_shows_item_counts_and_skips_empty_rows(app4):
    parts = [{'item_id': 500, 'color_id': None, 'count': 2, 'pieces': 4}, {'item_id': 100, 'color_id': 1, 'count': 0, 'pieces': 1}]
    with app4.test_request_context('/'):
        view = model_views._build_steps_view_data(
            {'steps': [{'step': 0, 'parts': parts, 'untied': 0}]}, {},
            has_copy=False, raw_step=None, item_id=10, link_args={}, form_hidden=[], choice='whole',
        )
    step = view['steps'][0]
    assert [(line['count'], line['quantity']) for line in step['lines']] == [(2, 2)]
    assert (step['line_count'], step['piece_count']) == (1, 5)


def test_stuck_summary_totals_are_pieces():
    part = {'count': 1, 'pieces': 9}
    summary = model_views._stuck_summary({'first_stuck_step': 1, 'steps': [{'step': 0, 'parts': [part]}, {'step': 1, 'parts': [part]}]})
    assert (summary['built'], summary['total_pieces']) == (9, 18)


# 2: an alternate with nothing tied


def test_alternate_with_nothing_tied_has_no_stock_answer(monkeypatch):
    monkeypatch.setattr(models3d, 'get', lambda _db, mid, **_kw: {'id': mid, 'item_id': 10, 'state': 'ready', 'flags': ['alternate']})
    monkeypatch.setattr(models3d, 'placements', lambda _db, _mid: [None, None])
    monkeypatch.setattr('brickwork.store4.connect.has_catalogue', lambda _db: True)
    monkeypatch.setattr(build_scout, 'set_gaps', lambda _db, _item, **_switches: ({}, {}))
    monkeypatch.setattr(build_scout, 'set_detail', lambda _db, _item, **_switches: {})
    assert models3d.stock_gaps(None, 1) is None
    assert models3d.buildable(None, 1) is None


# 3: a still of the old model


def test_still_post_of_an_older_conversion_is_refused(app4, pair, tmp_path):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        model = add_model(db, item_id, state='ready', tmp_path=tmp_path)

    client = _auth_with_csrf(app4)
    headers = {'X-CSRF-Token': 'test-token'}
    assert client.post(f"/models/{model['id']}/still?v=19990101000000000", data=_make_png(), headers=headers).status_code == 409
    assert client.get(f"/models/{model['id']}/still.png").status_code == 404
    url = f"/models/{model['id']}/still?v={models3d.converted_digits(model)}"
    assert client.post(url, data=_make_png(), headers=headers).status_code == 204


# 4: first_step of a layer-grouped model


def test_part_places_names_the_layer_and_the_view_opens_it(ties_env):
    db, model_id = ties_env['db'], ties_env['model_id']
    inst = _rewrite_stepless(db, model_id, with_heights=True)['inst']
    result = models3d.part_places(db, model_id, ties_env['wedge_id'], ties_env['c1'])
    layer = min(inst[pos][5] // models3d.LAYER_HEIGHT for pos in result['positions'])
    assert layer > 0
    assert result['first_step'] == layer
    steps = models3d.steps(db, model_id, with_positions=True)
    assert model_views._part_opening_step(result, None, steps, models3d.sidecar(db, model_id)) == layer + 1


def test_part_places_has_no_first_step_without_steps_and_heights(ties_env):
    db, model_id = ties_env['db'], ties_env['model_id']
    _rewrite_stepless(db, model_id, with_heights=False)
    result = models3d.part_places(db, model_id, ties_env['wedge_id'], ties_env['c1'])
    assert result['count'] > 0
    assert result['first_step'] is None


# 5: a huge item id


def test_huge_item_id_is_not_found(app4):
    huge = 2**63
    assert logged_in(app4).get(f'/collection/item/{huge}/3d').status_code == 404
    client = _auth_with_csrf(app4)
    assert client.post(f'/collection/item/{huge}/3d/stand-in/take', data={'csrf_token': 'test-token'}).status_code == 404


# 6 and 8: the full view of a copy, without ?copy=


@pytest.fixture
def full_view(ties_env, app4, monkeypatch):
    consists = _base_consists(ties_env)
    wedge = (ties_env['wedge_id'], ties_env['c1'])
    line = next(entry for entry in consists if (entry['item_id'], entry['color_id']) == wedge)

    def render(*, missing, damaged, tab='model'):
        line.update(missing=missing, damaged=damaged)
        detail = {
            'item_id': ties_env['set_id'], 'item_type': 'S', 'item_no': '1000-1', 'name': 'Set', 'consists': consists,
            'progress': {'missing': missing + damaged, 'missing_pieces': missing, 'damaged_pieces': damaged},
        }
        copy = {'id': 'c1', 'item_id': ties_env['set_id'], 'archived_at': None}
        monkeypatch.setattr(collection, 'detail', lambda _db, _item_id, **_kw: detail)
        monkeypatch.setattr(collection, 'instance', lambda _db, _kind, _obj_id: copy)
        monkeypatch.setattr(collection, 'copy_labels', lambda _db, _ids: {})
        monkeypatch.setattr(stand_ins, 'for_copy', lambda _db, _copy_id: {})
        monkeypatch.setattr(model_views, '_shown_copy', lambda _detail: ('c1', None))
        monkeypatch.setattr(model_views.endcard, 'count_text', lambda *_a: '')
        response = logged_in(app4).get(f"/collection/item/{ties_env['set_id']}/3d?tab={tab}")
        assert response.status_code == 200
        return response.get_data(as_text=True)

    return render


def test_missing_switch_counts_missing_pieces_only(full_view):
    html = full_view(missing=1, damaged=1)
    assert re.search(r'data-bm-missing-label>Missing 1<', html)


def test_damaged_only_copy_has_no_missing_switch_but_keeps_its_state(full_view):
    html = full_view(missing=0, damaged=1)
    assert 'data-bm-missing-label' not in html
    assert 'data-state-url="/models/copy-state/c1?model=' in html
    html = full_view(missing=0, damaged=1, tab='missing')
    assert re.search(r'data-bm-damaged="\[\d', html)


@pytest.mark.parametrize('tab', ['model', 'missing'])
def test_share_button_without_copy_in_the_address(full_view, tab):
    assert 'data-share-card="/models/copies/c1/share-card"' in full_view(missing=1, damaged=0, tab=tab)


def test_hero_missing_switch_uses_missing_pieces():
    text = (TEMPLATES / 'brickwork' / 'model_hero.html').read_text(encoding='utf-8')
    assert '(detail.progress.missing or 0) - (detail.progress.damaged_pieces or 0)' in text
    assert 'Missing {{ n_missing }}' in text


# 7: no "You can build up to here" in a sub-model view


@pytest.mark.parametrize(('choice', 'expected'), [('whole', True), (1, False)])
def test_before_stuck_callout_only_for_the_whole_model(app4, choice, expected):
    steps = [
        {'step': 0, 'parts': [{'item_id': 100, 'color_id': 1, 'count': 1, 'pieces': 1, 'missing': 0, 'have': 1}], 'untied': 0},
        {'step': 1, 'parts': [{'item_id': 100, 'color_id': 1, 'count': 1, 'pieces': 1, 'missing': 1, 'have': 0}], 'untied': 0},
    ]
    with app4.test_request_context('/'):
        view = model_views._build_steps_view_data(
            {'steps': steps, 'first_stuck_step': 1}, {},
            has_copy=True, raw_step=None, item_id=10, link_args={}, form_hidden=[], choice=choice,
        )
    kinds = [step['callout']['kind'] for step in view['steps'] if step['callout']]
    assert ('before_stuck' in kinds) is expected


@pytest.mark.parametrize(('choice', 'expected'), [('whole', True), (1, False)])
def test_stock_stuck_callout_only_for_the_whole_model(app4, choice, expected):
    steps = [
        {'step': 0, 'parts': [{'item_id': 100, 'color_id': 1, 'count': 1, 'pieces': 1, 'missing': 0, 'have': 1}], 'untied': 0},
        {'step': 1, 'parts': [{'item_id': 100, 'color_id': 1, 'count': 1, 'pieces': 1, 'missing': 1, 'have': 0}], 'untied': 0},
    ]
    with app4.test_request_context('/'):
        view = model_views._build_steps_view_data(
            {'steps': steps}, {},
            has_copy=False, stock=True, raw_step=None, item_id=10, link_args={}, form_hidden=[], choice=choice,
        )
    kinds = [step['callout']['kind'] for step in view['steps'] if step['callout']]
    assert ('stock_stuck' in kinds) is expected
