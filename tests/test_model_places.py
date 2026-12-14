"""#1262 slice 1: where a part sits in a model and ready item lookup."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from brickwork.core import models3d
from brickwork.core.media import media_root
from brickwork.store4 import copies
from tests.api2 import app4, call, v2  # noqa: F401
from tests.app4 import coll, pair  # noqa: F401
from tests.model3d_helpers import add_model, add_ties_mapping

FIXTURE_FAMILIES = [
    {
        'list': 'bwt-fig-torso',
        'main': 'bwt-fig-torso',
        'anchor': True,
        'members': {'bwt-fig-torso': 1, 'bwt-fig-arm': 2, 'bwt-fig-hand': 2},
    },
    {
        'list': 'bwt-fig-hips',
        'main': 'bwt-fig-hips',
        'anchor': False,
        'members': {'bwt-fig-hips': 1, 'bwt-fig-leg': 2},
    },
]


def _writable(pair):
    """The pair's catalogue file, writable and under the schema name the collection connection reads it by (autocommit)."""
    db = sqlite3.connect(':memory:', isolation_level=None)
    db.execute('ATTACH ? AS catalogue', (str(pair.parent / 'catalogue.db'),))
    return db


def _columns(db, schema, table):
    return [row[1] for row in db.execute(f'PRAGMA {schema}.table_xinfo("{table}")').fetchall() if row[6] == 0]


def _clone_catalogue_row(db, table, template_id, overrides):
    cols = _columns(db, 'catalogue', table)
    row = db.execute(f'SELECT {", ".join(cols)} FROM catalogue.{table} WHERE id=?', (template_id,)).fetchone()
    data = dict(zip(cols, row))
    data.update(overrides)
    placeholders = ', '.join('?' for _ in cols)
    db.execute(f'INSERT INTO catalogue.{table}({", ".join(cols)}) VALUES({placeholders})', tuple(data[c] for c in cols))
    return data['id']


def _ensure_part(db, template_id, born_key):
    row = db.execute(
        "SELECT id FROM catalogue.item WHERE kind='part' AND born_provider='rebrickable' AND born_namespace='parts' AND born_key=?",
        (born_key,),
    ).fetchone()
    if row is not None:
        return row[0]
    next_id = (db.execute('SELECT max(id) FROM catalogue.item').fetchone()[0] or 0) + 1
    return _clone_catalogue_row(db, 'item', template_id, {'id': next_id, 'born_key': born_key, 'name': f'Syn {born_key}'})


def _ensure_colour(db, template_id, born_key):
    row = db.execute("SELECT id FROM catalogue.color WHERE born_provider='rebrickable' AND born_key=?", (str(born_key),)).fetchone()
    if row is not None:
        return row[0]
    next_id = (db.execute('SELECT max(id) FROM catalogue.color').fetchone()[0] or 0) + 1
    return _clone_catalogue_row(db, 'color', template_id, {'id': next_id, 'born_key': str(born_key), 'name': f'Syn Colour {born_key}'})


def _set_inventory_lines(db, inv_id, lines):
    db.execute('DELETE FROM catalogue.inventory_part WHERE inventory_id=?', (inv_id,))
    db.executemany(
        'INSERT INTO catalogue.inventory_part(inventory_id, item_id, color_id, is_spare, quantity) VALUES(?, ?, ?, ?, ?)',
        [(inv_id, *line) for line in lines],
    )


@pytest.fixture
def ties_env(coll, pair, tmp_path):
    db = coll.db
    set_id = coll.item('sets', '1000-1')
    inv_id = db.execute(
        'SELECT id FROM catalogue.inventory WHERE item_id=? AND is_latest=1 AND retired_at IS NULL',
        (set_id,),
    ).fetchone()[0]
    fig_id = coll.item('minifigs', 'fig-000004')
    with closing(_writable(pair)) as cat:
        box_id = coll.item('parts', '3001')
        wedge_id = coll.item('parts', '3023')
        combo_id = _ensure_part(cat, box_id, 'bwt-combo')
        split_a_id = _ensure_part(cat, box_id, 'bwt-split-a')
        split_b_id = _ensure_part(cat, box_id, 'bwt-split-b')
        split_whole_id = _ensure_part(cat, box_id, 'bwt-split-whole')
        lamp_id = _ensure_part(cat, box_id, 'bwt-lamp')
        fig_parts = {
            name: _ensure_part(cat, box_id, name)
            for name in ('bwt-fig-torso', 'bwt-fig-arm', 'bwt-fig-hand', 'bwt-fig-hips', 'bwt-fig-leg', 'bwt-fig-head')
        }
        c4 = coll.colour('4')
        c1 = _ensure_colour(cat, c4, '1')
        c2 = _ensure_colour(cat, c4, '2')

        _set_inventory_lines(
            cat,
            inv_id,
            [
                (box_id, c4, 0, 3),
                (box_id, c2, 0, 2),
                (wedge_id, c1, 0, 2),
                (split_a_id, c1, 0, 3),
                (split_b_id, c1, 0, 2),
                (lamp_id, c1, 0, 1),
            ],
        )
        fig_inv_row = cat.execute(
            'SELECT id FROM catalogue.inventory WHERE item_id=? AND is_latest=1 AND retired_at IS NULL',
            (fig_id,),
        ).fetchone()
        if fig_inv_row is not None:
            fig_inv_id = fig_inv_row[0]
        else:
            next_inv_id = (cat.execute('SELECT max(id) FROM catalogue.inventory').fetchone()[0] or 0) + 1
            fig_inv_id = _clone_catalogue_row(
                cat, 'inventory', inv_id,
                {'id': next_inv_id, 'item_id': fig_id, 'version': 1, 'ordinal': 1, 'is_latest': 1, 'digest': f'fig-{fig_id}'},
            )
        _set_inventory_lines(cat, fig_inv_id, [(part_id, c1, 0, 1) for part_id in fig_parts.values()])
        part_map = {
            'bwt-box': box_id,
            'bwt-wedge': wedge_id,
            'bwt-combo': combo_id,
            'bwt-split-a': split_a_id,
            'bwt-split-b': split_b_id,
            'bwt-split-whole': split_whole_id,
            **fig_parts,
        }
        colour_map = {1: c1, 2: c2, 4: c4}
        add_ties_mapping(cat, parts=part_map, colours=colour_map)
    coll.project(set_id)
    model = add_model(db, set_id, state='ready', fixture='model3d_ties', tmp_path=tmp_path)
    db.commit()
    return {
        'db': db,
        'coll': coll,
        'set_id': set_id,
        'inv_id': inv_id,
        'model_id': model['id'],
        'box_id': box_id,
        'wedge_id': wedge_id,
        'split_whole_id': split_whole_id,
        'lamp_id': lamp_id,
        'fig_id': fig_id,
        'fig_inv_id': fig_inv_id,
        'fig_parts': fig_parts,
        'c1': c1,
        'c2': c2,
        'c4': c4,
        'pair': pair,
    }


def _new_figure(cat, template_fig_id, template_inv_id, born_key, lines):
    next_item = (cat.execute('SELECT max(id) FROM catalogue.item').fetchone()[0] or 0) + 1
    fig_id = _clone_catalogue_row(cat, 'item', template_fig_id, {'id': next_item, 'born_key': born_key, 'name': f'Syn {born_key}'})
    next_inv = (cat.execute('SELECT max(id) FROM catalogue.inventory').fetchone()[0] or 0) + 1
    inv_id = _clone_catalogue_row(
        cat, 'inventory', template_inv_id,
        {'id': next_inv, 'item_id': fig_id, 'version': 1, 'ordinal': 1, 'is_latest': 1, 'digest': f'fig-{fig_id}'},
    )
    _set_inventory_lines(cat, inv_id, lines)
    return fig_id, inv_id


def _patch_figures(monkeypatch, pair, figures):
    real_build_target = copies.build_target

    def fake_build_target(db, item_id, choice):
        target = real_build_target(db, item_id, choice)
        with closing(_writable(pair)) as cat:
            fig_objs = []
            for fig_id, fig_inv_id, qty in figures:
                rows = cat.execute(
                    'SELECT item_id, color_id, is_spare, quantity FROM catalogue.inventory_part WHERE inventory_id=?',
                    (fig_inv_id,),
                ).fetchall()
                parts = {(r[0], r[1], r[2]): r[3] for r in rows}
                digest = cat.execute('SELECT digest FROM catalogue.inventory WHERE id=?', (fig_inv_id,)).fetchone()[0]
                fig_objs.append(SimpleNamespace(item_id=fig_id, quantity=qty, parts=parts, digest=digest))
        return SimpleNamespace(
            parts=target.parts,
            figures=fig_objs,
            digest=target.digest,
            source=target.source,
            version=target.version,
        )

    monkeypatch.setattr(copies, 'build_target', fake_build_target)


def _setup_two_figures(ties_env, monkeypatch):
    fp = ties_env['fig_parts']
    fig_a_lines = [(fp['bwt-fig-torso'], ties_env['c4'], 0, 1), (fp['bwt-fig-hips'], ties_env['c2'], 0, 1), (fp['bwt-fig-head'], ties_env['c1'], 0, 1)]
    fig_b_lines = [(fp['bwt-fig-torso'], ties_env['c1'], 0, 1), (fp['bwt-fig-hips'], ties_env['c1'], 0, 1), (fp['bwt-fig-head'], ties_env['c1'], 0, 1)]
    with closing(_writable(ties_env['pair'])) as cat:
        _set_inventory_lines(cat, ties_env['fig_inv_id'], fig_a_lines)
        fig_b_id, fig_b_inv_id = _new_figure(cat, ties_env['fig_id'], ties_env['fig_inv_id'], 'fig-syn-b', fig_b_lines)
    monkeypatch.setattr(models3d, 'FAMILIES', FIXTURE_FAMILIES)
    _patch_figures(monkeypatch, ties_env['pair'], [(ties_env['fig_id'], ties_env['fig_inv_id'], 2), (fig_b_id, fig_b_inv_id, 1)])
    return ties_env['fig_id'], fig_b_id


def test_rule_1_box_colour_4_three_positions_in_two_steps_first_step_0(ties_env, tmp_path):
    db, model_id = ties_env['db'], ties_env['model_id']
    result = models3d.part_places(db, model_id, ties_env['box_id'], ties_env['c4'])
    assert result == {'positions': [0, 1, 2], 'first_step': 0, 'count': 3}

    multi = add_model(db, ties_env['set_id'], state='ready', fixture='model3d_ties', tmp_path=tmp_path)
    db.commit()
    bw_path = Path(media_root(db)) / 'data' / 'models' / f"{multi['id']}.bw.json"
    multi_sc = json.loads(bw_path.read_text(encoding='utf-8'))
    multi_sc['inst'][0][2] = 3
    multi_sc['inst'][1][2] = 1
    multi_sc['inst'][2][2] = 3
    bw_path.write_text(json.dumps(multi_sc), encoding='utf-8')
    assert models3d.part_places(db, multi['id'], ties_env['box_id'], ties_env['c4']) == {
        'positions': [0, 1, 2],
        'first_step': 1,
        'count': 3,
    }


def test_rule_2_wedge_colour_1_both_plain_and_mirrored(ties_env):
    db, model_id = ties_env['db'], ties_env['model_id']
    sc = models3d.sidecar(db, model_id)
    result = models3d.part_places(db, model_id, ties_env['wedge_id'], ties_env['c1'])
    expected_step = min(sc['inst'][pos][2] for pos in (5, 6))
    assert result == {'positions': [5, 6], 'first_step': expected_step, 'count': 2}
    assert isinstance(result['first_step'], int)


def test_rule_3_split_part_pair_counts_both_halves(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    split_whole_id, c1 = ties_env['split_whole_id'], ties_env['c1']
    monkeypatch.setattr(models3d, 'GROUPS', [{'members': {'bwt-split-a': 1, 'bwt-split-b': 1}, 'whole': 'bwt-split-whole'}])
    with closing(_writable(ties_env['pair'])) as cat:
        _set_inventory_lines(
            cat,
            ties_env['inv_id'],
            [
                (ties_env['box_id'], ties_env['c4'], 0, 3),
                (ties_env['box_id'], ties_env['c2'], 0, 2),
                (ties_env['wedge_id'], c1, 0, 2),
                (split_whole_id, c1, 0, 2),
            ],
        )
    sc = models3d.sidecar(db, model_id)
    result = models3d.part_places(db, model_id, split_whole_id, c1)
    expected_step = min(sc['inst'][pos][2] for pos in (8, 9, 11, 12))
    assert result == {'positions': [8, 9, 11, 12], 'first_step': expected_step, 'count': 4}
    assert isinstance(result['first_step'], int)


def test_rule_4_figure_line_every_piece_of_every_figure(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    fig_a_id, fig_b_id = _setup_two_figures(ties_env, monkeypatch)
    sc = models3d.sidecar(db, model_id)
    placed = models3d.placements(db, model_id)

    res_a = models3d.part_places(db, model_id, fig_a_id)
    fig_a_positions = list(range(14, 32))
    assert res_a == {
        'positions': fig_a_positions,
        'first_step': min(sc['inst'][pos][2] for pos in fig_a_positions),
        'count': sum(1 for entry in placed if entry is not None and entry[0] == fig_a_id),
    }
    assert res_a['count'] == 18

    res_b = models3d.part_places(db, model_id, fig_b_id)
    fig_b_positions = list(range(32, 41))
    assert res_b == {
        'positions': fig_b_positions,
        'first_step': min(sc['inst'][pos][2] for pos in fig_b_positions),
        'count': sum(1 for entry in placed if entry is not None and entry[0] == fig_b_id),
    }
    assert res_b['count'] == 9


def test_rule_5_listed_part_absent_from_model_and_non_ready_model(ties_env, tmp_path):
    db, model_id = ties_env['db'], ties_env['model_id']
    empty = {'positions': [], 'first_step': None, 'count': 0}
    assert models3d.part_places(db, model_id, ties_env['lamp_id'], ties_env['c1']) == empty
    assert models3d.part_places(db, model_id, ties_env['fig_id']) == empty

    pending = add_model(db, ties_env['set_id'], state='pending', fixture='model3d_ties', tmp_path=tmp_path)
    assert models3d.part_places(db, pending['id'], ties_env['box_id'], ties_env['c4']) == empty
    assert models3d.part_places(db, 999999, ties_env['box_id'], ties_env['c4']) == empty


def test_rule_6_ready_items_filters_by_ready_state_and_handles_empty(ties_env, tmp_path):
    db, set_id = ties_env['db'], ties_env['set_id']
    pending_set = ties_env['coll'].local('set', 'Pending Set')
    add_model(db, pending_set, state='pending', fixture='model3d_ties', tmp_path=tmp_path)
    failed_set = ties_env['coll'].local('set', 'Failed Set')
    add_model(db, failed_set, state='failed', fixture='model3d_ties', tmp_path=tmp_path)
    unlisted_set = ties_env['coll'].local('set', 'No Model Set')
    db.commit()

    assert models3d.ready_items(db, [set_id, pending_set, failed_set, unlisted_set]) == {set_id}
    assert models3d.ready_items(db, []) == set()


def _places_url(model_id, query, no='1000-1'):
    return f'/sets/by-number/{no}/models/{model_id}/places{query}'


# needs the openapi contract (docs/brickwork/openapi-v2.yaml), #1481
def test_api_7a_route_equals_core_part_places(ties_env, v2):
    db, model_id = ties_env['db'], ties_env['model_id']
    response = call(v2, _places_url(model_id, f"?provider=rebrickable&part=3001&color=4"))
    assert response.status_code == 200, response.json
    expected = models3d.part_places(db, model_id, ties_env['box_id'], ties_env['c4'])
    data = response.json['data']
    assert data['part_number'] == '3001'
    assert data['color_name'] is not None
    assert {key: data[key] for key in ('positions', 'first_step', 'count')} == expected


# needs the openapi contract (docs/brickwork/openapi-v2.yaml), #1481
def test_api_7b_part_without_color_is_400(ties_env, v2):
    response = call(v2, _places_url(ties_env['model_id'], '?part=3001'))
    assert response.status_code == 422                                       # the API's validation answer
    assert response.json['code'] == 'validation_failed'
    assert call(v2, _places_url(ties_env['model_id'], '')).status_code == 422


# needs the openapi contract (docs/brickwork/openapi-v2.yaml), #1481
def test_api_7c_other_set_or_not_ready_model_is_404(ties_env, v2, tmp_path):
    db = ties_env['db']
    pending = add_model(db, ties_env['set_id'], state='pending', fixture='model3d_ties', tmp_path=tmp_path)
    db.commit()
    assert call(v2, _places_url(pending['id'], f"?provider=rebrickable&part=3001&color=4")).status_code == 404
    assert call(v2, _places_url(ties_env['model_id'], f"?provider=rebrickable&part=3001&color=4", no='1000-2')).status_code == 404
    assert call(v2, _places_url(999999, f"?provider=rebrickable&part=3001&color=4")).status_code == 404


# needs the openapi contract (docs/brickwork/openapi-v2.yaml), #1481
def test_api_7d_unknown_query_name_is_unknown_filter(ties_env, v2):
    response = call(v2, _places_url(ties_env['model_id'], f"?provider=rebrickable&part=3001&color=4&bogus=1"))
    assert response.status_code == 400
    assert response.json['code'] == 'unknown_filter'


def test_api_7e_minifigure_line_needs_no_colour_and_refuses_one(ties_env, v2):
    db, model_id = ties_env['db'], ties_env['model_id']
    ok = call(v2, _places_url(model_id, '?provider=rebrickable&part=fig-000004'))
    assert ok.status_code == 200, ok.json
    assert ok.json['data']['color_name'] is None
    assert ok.json['data']['count'] == models3d.part_places(db, model_id, ties_env['fig_id'])['count']
    refused = call(v2, _places_url(model_id, '?provider=rebrickable&part=fig-000004&color=4'))
    assert refused.status_code == 422
