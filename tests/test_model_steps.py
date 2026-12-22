"""#1500 slice 1: `models3d.steps()`."""
import json

import pytest

from brickwork.core import models3d
from tests.api2 import app4, call, v2  # noqa: F401
from tests.app4 import coll, pair  # noqa: F401
from tests.model3d_helpers import add_model
from tests.test_model_state import ties_env, _setup_figures, _mock_copy, _base_consists  # noqa: F401


def _inst(ties_env):
    return models3d.sidecar(ties_env['db'], ties_env['model_id'])['inst']


def _copy_with_missing(ties_env, monkeypatch, missing_line=None, missing=2):
    """Mock copy c1; return (line, positions of the line in inst order) for the first plain line with at least 2 instances."""
    db, model_id = ties_env['db'], ties_env['model_id']
    fig_b_id = _setup_figures(ties_env, monkeypatch)
    placed = models3d.placements(db, model_id)
    consists = _base_consists(ties_env, fig_b_id)
    chosen = None
    for line in consists:
        if line['color_id'] is None or line['spare']:
            continue
        key = (line['item_id'], line['color_id'])
        positions = [pos for pos, entry in enumerate(placed) if entry is not None and len(entry) == 2 and entry == key]
        with_positions = [pos for pos, entry in enumerate(placed) if entry is not None and len(entry) == 3 and entry[2] == 'with' and entry[:2] == key]
        if len(positions) >= 2 and not with_positions:
            chosen = (line, positions)
            break
    assert chosen is not None
    chosen[0]['missing'] = missing
    _mock_copy(monkeypatch, 'c1', ties_env['set_id'], consists)
    return chosen


def test_steps_counts_add_up(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    _setup_figures(ties_env, monkeypatch)
    inst = _inst(ties_env)
    result = models3d.steps(db, model_id)
    total = sum(p['pieces'] for s in result['steps'] for p in s['parts']) + sum(s['untied'] for s in result['steps'])
    assert total == len(inst)
    whole = models3d.steps(db, model_id, sub='whole')
    assert sum(p['pieces'] for s in whole['steps'] for p in s['parts']) + sum(s['untied'] for s in whole['steps']) == len(inst)
    assert [s['step'] for s in result['steps']] == sorted({row[2] for row in inst})


def test_steps_copy_missing_two_of_a_part(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    line, positions = _copy_with_missing(ties_env, monkeypatch)
    inst = _inst(ties_env)
    state = models3d.copy_state(db, 'c1', model_id)
    assert state['missing'] == positions[-2:]
    result = models3d.steps(db, model_id, 'c1')
    key = (line['item_id'], line['color_id'])
    rows = [(s['step'], p) for s in result['steps'] for p in s['parts'] if (p['item_id'], p['color_id']) == key]
    assert sum(p['missing'] for _, p in rows) == 2
    assert all(p['have'] == p['count'] - p['missing'] for _, p in rows)
    missing_steps = sorted(step for step, p in rows for _ in range(p['missing']))
    expected = sorted(inst[pos][2] for pos in positions[-2:])
    assert missing_steps == expected
    other_steps = [step for step, p in rows if p['missing'] == 0]
    for step in other_steps:
        assert step <= min(expected)


def test_steps_first_stuck_step_matches_copy_state(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    _copy_with_missing(ties_env, monkeypatch)
    state = models3d.copy_state(db, 'c1', model_id)
    assert state['first_stuck_step'] is not None
    result = models3d.steps(db, model_id, 'c1')
    first = min(s['step'] for s in result['steps'] if any(p['missing'] > 0 for p in s['parts']))
    assert first == state['first_stuck_step']
    assert result['first_stuck_step'] == state['first_stuck_step']
    assert result['copy_id'] == 'c1'


def test_steps_without_copy_has_no_have_missing_storage(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    _setup_figures(ties_env, monkeypatch)
    result = models3d.steps(db, model_id)
    assert result['kind'] == 'steps'
    assert result['model_id'] == model_id
    assert result['copy_id'] is None
    assert result['first_stuck_step'] is None
    for s in result['steps']:
        for p in s['parts']:
            assert set(p) == {'item_id', 'color_id', 'count', 'pieces'}


def test_steps_sub_semantics(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    _setup_figures(ties_env, monkeypatch)
    sc = models3d.sidecar(db, model_id)
    inst, subs = sc['inst'], sc['subs']
    count = lambda result: sum(p['pieces'] for s in result['steps'] for p in s['parts']) + sum(s['untied'] for s in result['steps'])
    for k in range(1, len(subs)):
        wanted = {i for i, path in enumerate(subs) if path == subs[k] or path.startswith(subs[k] + ' > ')}
        kept = [row for row in inst if row[3] in wanted]
        if not kept:
            continue
        result = models3d.steps(db, model_id, sub=k)
        nums = [s['step'] for s in result['steps']]
        assert nums == list(range(nums[0], nums[-1] + 1))
        assert count(result) == len(kept)
        assert models3d.steps(db, model_id, sub=str(k)) == result
        low, high = nums[0], nums[-1]
        assert not any(row[3] == 0 and low < row[2] < high for row in inst)
        assert all(0 not in s['subs'] for s in result['steps'])
    main = models3d.steps(db, model_id, sub='main')
    assert count(main) == sum(1 for row in inst if row[3] == 0)
    whole = models3d.steps(db, model_id, sub='whole')
    assert models3d.steps(db, model_id) == whole
    for bad in (len(subs), 99, -1, 0, 'x', '99', True):
        assert models3d.steps(db, model_id, sub=bad) == whole


def test_steps_inst_order_is_non_decreasing_in_step(ties_env):
    inst = _inst(ties_env)
    for pos in range(len(inst) - 1):
        assert inst[pos][2] <= inst[pos + 1][2]


def test_steps_not_found_cases(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    pending = add_model(db, ties_env['set_id'], state='pending', fixture='model3d_ties', position=1)
    other_set = ties_env['coll'].local('set', 'Other Set')
    other_model = add_model(db, other_set, state='ready', fixture='model3d_ties')
    db.commit()
    _mock_copy(monkeypatch, 'c1', ties_env['set_id'], _base_consists(ties_env))
    assert models3d.steps(db, pending['id']) is None
    assert models3d.steps(db, 99999) is None
    assert models3d.steps(db, other_model['id'], 'c1') is None
    assert models3d.steps(db, model_id, 'missing-copy') is None


def _steps_url(model_id, query='', no='1000-1'):
    return f'/sets/by-number/{no}/models/{model_id}/steps{query}'


# needs the openapi contract (docs/brickwork/openapi-v2.yaml), #1500
def test_steps_api_equals_core(ties_env, v2, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    _copy_with_missing(ties_env, monkeypatch)
    for copy_id in (None, 'c1'):
        for sub in (None, 'main', '1'):
            query = []
            if copy_id:
                query.append(f'copy={copy_id}')
            if sub:
                query.append(f'sub={sub}')
            response = call(v2, _steps_url(model_id, '?' + '&'.join(query) if query else ''))
            assert response.status_code == 200, response.json
            assert response.json['data'] == models3d.steps(db, model_id, copy_id=copy_id, sub=sub)


# needs the openapi contract (docs/brickwork/openapi-v2.yaml), #1500
def test_steps_api_bad_sub_is_422(ties_env, v2):
    for bad in ('x', '0', '-1'):
        response = call(v2, _steps_url(ties_env['model_id'], f'?sub={bad}'))
        assert response.status_code == 422, bad
        assert response.json['code'] == 'validation_failed'


# needs the openapi contract (docs/brickwork/openapi-v2.yaml), #1500
def test_steps_api_unknown_filter_and_unknown_model(ties_env, v2):
    response = call(v2, _steps_url(ties_env['model_id'], '?bogus=1'))
    assert response.status_code == 400
    assert response.json['code'] == 'unknown_filter'
    assert call(v2, _steps_url(999999)).status_code == 404


def _rewrite_stepless(db, model_id, *, with_heights):
    sc = models3d.sidecar(db, model_id)
    sc['inst'] = [
        [*row[:2], 0, *row[3:5], 8 * (pos % 12)] if with_heights else [*row[:2], 0, *row[3:5]]
        for pos, row in enumerate(sc['inst'])
    ]
    path = models3d._models_dir(db) / f'{model_id}.bw.json'
    path.write_text(json.dumps(sc), encoding='utf-8')
    return sc


def test_layers_model_without_steps_is_cut_by_height(ties_env):
    db, model_id = ties_env['db'], ties_env['model_id']
    sc = _rewrite_stepless(db, model_id, with_heights=True)
    inst = sc['inst']
    result = models3d.steps(db, model_id)
    assert result['kind'] == 'layers'
    layers = [s['step'] for s in result['steps']]
    assert layers == [0, 1, 2, 3]
    assert layers == sorted(layers)
    for s in result['steps']:
        layer_count = sum(p['pieces'] for p in s['parts']) + s['untied']
        expected = sum(1 for row in inst if (row[5] - 0) // 24 == s['step'])
        assert layer_count == expected
    total = sum(sum(p['pieces'] for p in s['parts']) + s['untied'] for s in result['steps'])
    assert total == len(inst)


def test_layers_with_copy_first_stuck_is_first_layer_with_missing(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    _rewrite_stepless(db, model_id, with_heights=True)
    _copy_with_missing(ties_env, monkeypatch)
    result = models3d.steps(db, model_id, 'c1')
    assert result['kind'] == 'layers'
    assert result['copy_id'] == 'c1'
    assert result['first_stuck_step'] == min(
        s['step'] for s in result['steps'] if any(p['missing'] > 0 for p in s['parts'])
    )


def test_converter_two_sidecar_without_heights_is_one_step(ties_env):
    db, model_id = ties_env['db'], ties_env['model_id']
    sc = _rewrite_stepless(db, model_id, with_heights=False)
    inst = sc['inst']
    result = models3d.steps(db, model_id)
    assert result['kind'] == 'steps'
    assert [s['step'] for s in result['steps']] == [0]
    total = sum(p['pieces'] for s in result['steps'] for p in s['parts']) + sum(s['untied'] for s in result['steps'])
    assert total == len(inst)


@pytest.mark.parametrize('with_heights', [True, False])
def test_stepless_copy_state_and_steps_name_the_same_first_stuck_step(ties_env, monkeypatch, with_heights):
    """#1563: a copy of a model without step markers is stuck at the same step in copy_state() and steps(): its layer, or null."""
    db, model_id = ties_env['db'], ties_env['model_id']
    inst = _rewrite_stepless(db, model_id, with_heights=with_heights)['inst']
    consists = _base_consists(ties_env, _setup_figures(ties_env, monkeypatch))
    wedge = (ties_env['wedge_id'], ties_env['c1'])
    next(line for line in consists if (line['item_id'], line['color_id']) == wedge)['missing'] = 2
    _mock_copy(monkeypatch, 'c1', ties_env['set_id'], consists)
    positions = [pos for pos, entry in enumerate(models3d.placements(db, model_id)) if entry == wedge]
    state = models3d.copy_state(db, 'c1', model_id)
    result = models3d.steps(db, model_id, 'c1')
    assert state['missing'] == positions
    assert state['first_stuck_step'] == result['first_stuck_step']
    if with_heights:
        layer = min(inst[pos][5] // models3d.LAYER_HEIGHT for pos in positions)     # the rewritten heights start at 0
        assert layer > 0
        assert state['first_stuck_step'] == layer
        assert state['instances_before_stuck'] == sum(1 for row in inst if row[5] // models3d.LAYER_HEIGHT < layer)
    else:
        assert state['first_stuck_step'] is None
        assert state['instances_before_stuck'] == 0


def _assert_step_positions(result, expected_positions):
    all_positions = []
    for s in result['steps']:
        positions = s['positions']
        assert positions == sorted(positions)
        assert len(positions) == sum(p['pieces'] for p in s['parts']) + s['untied']
        all_positions.extend(positions)
    assert len(all_positions) == len(set(all_positions))
    assert sorted(all_positions) == sorted(expected_positions)
    total = sum(p['pieces'] for s in result['steps'] for p in s['parts']) + sum(s['untied'] for s in result['steps'])
    assert len(all_positions) == total


def test_steps_positions_cover_kept_positions_once(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    _setup_figures(ties_env, monkeypatch)
    inst = _inst(ties_env)
    subs = models3d.sidecar(db, model_id)['subs']

    default = models3d.steps(db, model_id, with_positions=True)
    _assert_step_positions(default, range(len(inst)))
    baseline = models3d.steps(db, model_id)
    assert [{k: v for k, v in s.items() if k != 'positions'} for s in default['steps']] == baseline['steps']

    whole = models3d.steps(db, model_id, sub='whole', with_positions=True)
    _assert_step_positions(whole, range(len(inst)))
    assert whole == default

    main = models3d.steps(db, model_id, sub='main', with_positions=True)
    _assert_step_positions(main, [pos for pos, row in enumerate(inst) if row[3] == 0])

    for k in range(1, len(subs)):
        wanted = {i for i, path in enumerate(subs) if path == subs[k] or path.startswith(subs[k] + ' > ')}
        kept = [pos for pos, row in enumerate(inst) if row[3] in wanted]
        if not kept:
            continue
        _assert_step_positions(models3d.steps(db, model_id, sub=k, with_positions=True), kept)


def test_steps_without_positions_has_no_positions_key(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    _setup_figures(ties_env, monkeypatch)
    for result in (
        models3d.steps(db, model_id),
        models3d.steps(db, model_id, sub='main'),
        models3d.steps(db, model_id, with_positions=False),
    ):
        assert result['steps']
        for s in result['steps']:
            assert 'positions' not in s
