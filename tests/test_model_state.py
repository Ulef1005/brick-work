"""#1259 slice 1: copy state in the model and API endpoint."""
from contextlib import closing
import sqlite3
from types import SimpleNamespace

from flask import Flask
import pytest

from brickwork import api2
from brickwork.core import collection, models3d, stand_ins
from brickwork.store4 import copies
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


@pytest.fixture(autouse=True)
def _no_stand_ins(monkeypatch):
    monkeypatch.setattr(stand_ins, 'for_copy', lambda _db, _copy_id: {})


def _writable(pair):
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


@pytest.fixture
def ties_env(coll, pair):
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
        lamp_id = _ensure_part(cat, box_id, 'bwt-lamp')
        fig_parts = {
            name: _ensure_part(cat, box_id, name)
            for name in ('bwt-fig-torso', 'bwt-fig-arm', 'bwt-fig-hand', 'bwt-fig-hips', 'bwt-fig-leg', 'bwt-fig-head')
        }
        c4 = coll.colour('4')
        c1 = _ensure_colour(cat, c4, '1')
        c2 = _ensure_colour(cat, c4, '2')
        base_lines = [
            (box_id, c4, 0, 3),
            (box_id, c2, 0, 2),
            (wedge_id, c1, 0, 2),
            (split_a_id, c1, 0, 3),
            (split_b_id, c1, 0, 2),
            (lamp_id, c1, 0, 1),
        ]
        _set_inventory_lines(cat, inv_id, base_lines)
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
        add_ties_mapping(
            cat,
            parts={
                'bwt-box': box_id,
                'bwt-wedge': wedge_id,
                'bwt-combo': combo_id,
                'bwt-split-a': split_a_id,
                'bwt-split-b': split_b_id,
                **fig_parts,
            },
            colours={1: c1, 2: c2, 4: c4},
        )
    coll.project(set_id)
    model = add_model(db, set_id, state='ready', fixture='model3d_ties')
    db.commit()
    return {
        'db': db,
        'coll': coll,
        'pair': pair,
        'set_id': set_id,
        'inv_id': inv_id,
        'model_id': model['id'],
        'box_id': box_id,
        'wedge_id': wedge_id,
        'lamp_id': lamp_id,
        'fig_id': fig_id,
        'fig_inv_id': fig_inv_id,
        'fig_parts': fig_parts,
        'c1': c1,
        'c2': c2,
        'c4': c4,
        'base_lines': base_lines,
    }


def _setup_figures(ties_env, monkeypatch):
    fp = ties_env['fig_parts']
    with closing(_writable(ties_env['pair'])) as cat:
        _set_inventory_lines(
            cat,
            ties_env['fig_inv_id'],
            [(fp['bwt-fig-torso'], ties_env['c4'], 0, 1), (fp['bwt-fig-hips'], ties_env['c2'], 0, 1), (fp['bwt-fig-head'], ties_env['c1'], 0, 1)],
        )
        fig_b_id, fig_b_inv_id = _new_figure(
            cat,
            ties_env['fig_id'],
            ties_env['fig_inv_id'],
            'fig-syn-b',
            [(fp['bwt-fig-torso'], ties_env['c1'], 0, 1), (fp['bwt-fig-hips'], ties_env['c1'], 0, 1), (fp['bwt-fig-head'], ties_env['c1'], 0, 1)],
        )
        figs = [(ties_env['fig_id'], ties_env['fig_inv_id'], 2), (fig_b_id, fig_b_inv_id, 1)]
    monkeypatch.setattr(models3d, 'FAMILIES', FIXTURE_FAMILIES)
    _patch_figures(monkeypatch, ties_env['pair'], figs)
    return fig_b_id


@pytest.fixture
def api2_client(coll, monkeypatch):
    monkeypatch.setattr(api2.transport, 'authorize', lambda **_kw: None)
    monkeypatch.setattr(api2.transport, 'audited', lambda: None)
    monkeypatch.setattr(api2.transport, 'database', lambda _health: coll.db)
    monkeypatch.setattr(api2.transport, 'close_database', lambda *_a: None)
    app = Flask(__name__)
    api2.register(app)
    return app.test_client()


def _mock_copy(monkeypatch, copy_id, item_id, consists):
    def fake_instance(_db, kind, obj_id):
        if kind == 'copy' and obj_id == copy_id:
            return {'id': copy_id, 'item_id': item_id, 'archived_at': None}
        return None

    def fake_detail(_db, detail_item_id, *, copy_id=None):
        assert detail_item_id == item_id
        return {'consists': consists}

    monkeypatch.setattr(collection, 'instance', fake_instance)
    monkeypatch.setattr(collection, 'detail', fake_detail)


def _mock_sidecar_state(monkeypatch, *, copy_id='c1', model_id=1, item_id=10, sc, placed, consists):
    _mock_copy(monkeypatch, copy_id, item_id, consists)
    monkeypatch.setattr(models3d, 'get', lambda _db, mid, **_kw: {'id': mid, 'item_id': item_id, 'state': 'ready'} if mid == model_id else None)
    monkeypatch.setattr(models3d, 'sidecar', lambda _db, mid: sc if mid == model_id else None)
    monkeypatch.setattr(models3d, 'placements', lambda _db, mid: placed if mid == model_id else None)


def _base_consists(ties_env, fig_b_id=None):
    consists = [
        {'item_id': item_id, 'color_id': color_id, 'quantity': qty, 'missing': 0, 'damaged': 0, 'spare': bool(spare)}
        for item_id, color_id, spare, qty in ties_env['base_lines']
    ]
    consists.append({'item_id': ties_env['fig_id'], 'color_id': None, 'quantity': 2, 'missing': 0, 'damaged': 0, 'spare': False})
    if fig_b_id is not None:
        consists.append({'item_id': fig_b_id, 'color_id': None, 'quantity': 1, 'missing': 0, 'damaged': 0, 'spare': False})
    return consists


def test_rule_01_nothing_missing_all_had(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    fig_b_id = _setup_figures(ties_env, monkeypatch)
    _mock_copy(monkeypatch, 'c1', ties_env['set_id'], _base_consists(ties_env, fig_b_id))
    state = models3d.copy_state(db, 'c1', model_id)
    assert state == {
        'model_id': model_id,
        'copy_id': 'c1',
        'missing': [],
        'damaged': [],
        'first_stuck_step': None,
        'missing_placed': 0,
        'damaged_placed': 0,
        'missing_not_placed': 0,
        'instances_total': 41,
        'instances_before_stuck': 41,
        'substituted': [],
    }


def test_rule_02_two_missing_latest_positions(monkeypatch):
    sc = {'parts': ['3001.dat'], 'inst': [[0, 1, 0, 0, 0], [0, 1, 0, 0, 0], [0, 1, 2, 0, 0], [0, 1, 2, 0, 0]]}
    placed = [(100, 1), (100, 1), (100, 1), (100, 1)]
    consists = [{'item_id': 100, 'color_id': 1, 'quantity': 4, 'missing': 2, 'damaged': 0, 'spare': False}]
    _mock_sidecar_state(monkeypatch, sc=sc, placed=placed, consists=consists)
    state = models3d.copy_state(None, 'c1', 1)
    assert state['missing'] == [2, 3]
    assert state['damaged'] == []
    assert state['first_stuck_step'] == 2
    assert state['instances_total'] == 4
    assert state['instances_before_stuck'] == 2
    assert state['missing_placed'] == 2
    assert state['missing_not_placed'] == 0


def test_rule_03_two_batch_pool(monkeypatch):
    sc = {'parts': ['3001.dat', '3002.dat'], 'inst': [[1, 2, i // 4, 0, 0] for i in range(14)]}
    for pos in (3, 5, 9, 12):
        sc['inst'][pos][0] = 0
    placed = [(200, 2)] * 14
    for pos in (3, 5, 9, 12):
        placed[pos] = (100, 1)
    consists = [
        {'item_id': 100, 'color_id': 1, 'quantity': 4, 'missing': 1, 'damaged': 1, 'spare': False},
        {'item_id': 200, 'color_id': 2, 'quantity': 10, 'missing': 0, 'damaged': 0, 'spare': False},
    ]
    _mock_sidecar_state(monkeypatch, sc=sc, placed=placed, consists=consists)
    state = models3d.copy_state(None, 'c1', 1)
    assert state['missing'] == [12]
    assert state['damaged'] == [9]
    assert state['missing_placed'] == 1
    assert state['damaged_placed'] == 1
    assert state['missing_not_placed'] == 0


def test_rule_04_missing_clamped_and_quantity_ignored(monkeypatch):
    sc = {'parts': ['3001.dat'], 'inst': [[0, 1, 0, 0, 0], [0, 1, 1, 0, 0]]}
    placed = [(100, 1), (100, 1)]
    consists = [{'item_id': 100, 'color_id': 1, 'quantity': 1, 'missing': 5, 'damaged': 1, 'spare': False}]
    _mock_sidecar_state(monkeypatch, sc=sc, placed=placed, consists=consists)
    state = models3d.copy_state(None, 'c1', 1)
    assert state['missing'] == [0, 1]
    assert state['damaged'] == []
    assert state['missing_placed'] == 2
    assert state['damaged_placed'] == 0
    assert state['missing_not_placed'] == 3

    sc_extra = {'parts': ['3001.dat'], 'inst': [[0, 1, 0, 0, 0], [0, 1, 1, 0, 0], [0, 1, 2, 0, 0]]}
    placed_extra = [(100, 1), (100, 1), (100, 1)]
    consists_extra = [{'item_id': 100, 'color_id': 1, 'quantity': 1, 'missing': 1, 'damaged': 0, 'spare': False}]
    _mock_sidecar_state(monkeypatch, sc=sc_extra, placed=placed_extra, consists=consists_extra)
    extra_state = models3d.copy_state(None, 'c1', 1)
    assert extra_state['missing'] == [2]
    assert extra_state['missing_placed'] == 1


def test_rule_05_unchecked_line_none_is_had(monkeypatch):
    sc = {'parts': ['3001.dat'], 'inst': [[0, 1, 0, 0, 0], [0, 1, 1, 0, 0], [0, 1, 2, 0, 0]]}
    placed = [(100, 1), (100, 1), (100, 1)]
    consists = [{'item_id': 100, 'color_id': 1, 'quantity': 3, 'missing': None, 'damaged': None, 'spare': False}]
    _mock_sidecar_state(monkeypatch, sc=sc, placed=placed, consists=consists)
    state = models3d.copy_state(None, 'c1', 1)
    assert state['missing'] == []
    assert state['damaged'] == []
    assert state['first_stuck_step'] is None
    assert state['instances_before_stuck'] == 3
    assert state['missing_placed'] == 0
    assert state['damaged_placed'] == 0
    assert state['missing_not_placed'] == 0


def test_rule_06_untied_instance_never_a_gap(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    fig_b_id = _setup_figures(ties_env, monkeypatch)
    placed = models3d.placements(db, model_id)
    untied_positions = {pos for pos, entry in enumerate(placed) if entry is None}
    assert untied_positions
    consists = _base_consists(ties_env, fig_b_id)
    for line in consists:
        line['missing'] = 100
    _mock_copy(monkeypatch, 'c1', ties_env['set_id'], consists)
    state = models3d.copy_state(db, 'c1', model_id)
    assert untied_positions.isdisjoint(state['missing'])
    assert untied_positions.isdisjoint(state['damaged'])


def test_rule_07_lists_rising_disjoint_and_inside_inst(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    fig_b_id = _setup_figures(ties_env, monkeypatch)
    consists = _base_consists(ties_env, fig_b_id)
    for line in consists:
        if line['color_id'] is not None:
            line['missing'] = 1
            line['damaged'] = 1
        elif line['item_id'] == ties_env['fig_id']:
            line['missing'] = 1
    _mock_copy(monkeypatch, 'c1', ties_env['set_id'], consists)
    state = models3d.copy_state(db, 'c1', model_id)
    missing, damaged = state['missing'], state['damaged']
    assert missing == sorted(missing) and len(missing) == len(set(missing))
    assert damaged == sorted(damaged) and len(damaged) == len(set(damaged))
    assert set(missing).isdisjoint(damaged)
    assert all(0 <= pos < state['instances_total'] for pos in missing + damaged)


def test_rule_08_api_equals_core(ties_env, api2_client, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    fig_b_id = _setup_figures(ties_env, monkeypatch)
    consists = _base_consists(ties_env, fig_b_id)
    consists[0]['missing'] = 1
    consists[0]['damaged'] = 1
    _mock_copy(monkeypatch, 'c1', ties_env['set_id'], consists)
    resp = api2_client.get(f'/api/v2/copies/c1/model-state?model={model_id}')
    assert resp.status_code == 200
    assert resp.get_json() == {'data': models3d.copy_state(db, 'c1', model_id)}


def test_rule_09_not_found_cases(ties_env, api2_client, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    pending = add_model(db, ties_env['set_id'], state='pending', fixture='model3d_ties', position=1)
    other_set = ties_env['coll'].local('set', 'Other Set')
    other_model = add_model(db, other_set, state='ready', fixture='model3d_ties')
    db.commit()
    _mock_copy(monkeypatch, 'c1', ties_env['set_id'], _base_consists(ties_env))

    assert models3d.copy_state(db, 'c1', pending['id']) is None
    assert models3d.copy_state(db, 'c1', other_model['id']) is None
    assert models3d.copy_state(db, 'c1', 99999) is None
    assert models3d.copy_state(db, 'missing-copy', model_id) is None

    for url in (
        f'/api/v2/copies/c1/model-state?model={pending["id"]}',
        f'/api/v2/copies/c1/model-state?model={other_model["id"]}',
        '/api/v2/copies/c1/model-state?model=99999',
        f'/api/v2/copies/missing-copy/model-state?model={model_id}',
    ):
        resp = api2_client.get(url)
        assert resp.status_code == 404, url


def test_rule_10_missing_one_of_two_equal_figures(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    fig_b_id = _setup_figures(ties_env, monkeypatch)
    placed = models3d.placements(db, model_id)
    fig0 = [pos for pos, entry in enumerate(placed) if entry == (ties_env['fig_id'], None, 0)]
    fig1 = [pos for pos, entry in enumerate(placed) if entry == (ties_env['fig_id'], None, 1)]
    assert fig0 and fig1
    consists = _base_consists(ties_env, fig_b_id)
    for line in consists:
        if line['item_id'] == ties_env['fig_id'] and line['color_id'] is None:
            line['missing'] = 1
    _mock_copy(monkeypatch, 'c1', ties_env['set_id'], consists)
    state = models3d.copy_state(db, 'c1', model_id)
    assert state['missing'] == fig1
    assert set(fig0).isdisjoint(state['missing'])
    assert state['missing_placed'] == 1
    assert state['missing_not_placed'] == 0


def test_rule_11_split_pair_missing(monkeypatch):
    sc = {
        'parts': ['2429.dat', '2430.dat'],
        'inst': [[0, 1, 0, 0, 0], [1, 1, 0, 0, 0], [0, 1, 1, 0, 0], [1, 1, 1, 0, 0]],
    }
    placed = [(100, 1), (100, 1, 'with'), (100, 1), (100, 1, 'with')]
    consists = [{'item_id': 100, 'color_id': 1, 'quantity': 2, 'missing': 1, 'damaged': 0, 'spare': False}]
    _mock_sidecar_state(monkeypatch, sc=sc, placed=placed, consists=consists)
    state = models3d.copy_state(None, 'c1', 1)
    assert state['missing'] == [2, 3]
    assert state['damaged'] == []
    assert state['missing_placed'] == 1
    assert state['damaged_placed'] == 0
    assert state['missing_not_placed'] == 0
    assert state['first_stuck_step'] == 1
    assert state['instances_before_stuck'] == 2

    consists_mixed = [{'item_id': 100, 'color_id': 1, 'quantity': 2, 'missing': 1, 'damaged': 0, 'spare': False}]
    sc_mixed = {'parts': ['73983.dat', '2429.dat', '2430.dat'], 'inst': [[0, 1, 0, 0, 0], [1, 1, 1, 0, 0], [2, 1, 1, 0, 0]]}
    placed_mixed = [(100, 1), (100, 1), (100, 1, 'with')]
    _mock_sidecar_state(monkeypatch, sc=sc_mixed, placed=placed_mixed, consists=consists_mixed)
    mixed_state = models3d.copy_state(None, 'c1', 1)
    assert mixed_state['missing'] == [1, 2]
    assert mixed_state['missing_placed'] == 1


def test_rule_12_missing_more_figures_than_placed(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    fig_b_id = _setup_figures(ties_env, monkeypatch)
    placed = models3d.placements(db, model_id)
    expected = sorted(pos for pos, entry in enumerate(placed) if entry in ((ties_env['fig_id'], None, 0), (ties_env['fig_id'], None, 1)))
    consists = _base_consists(ties_env, fig_b_id)
    for line in consists:
        if line['item_id'] == ties_env['fig_id'] and line['color_id'] is None:
            line['missing'] = 3
    _mock_copy(monkeypatch, 'c1', ties_env['set_id'], consists)
    state = models3d.copy_state(db, 'c1', model_id)
    assert state['missing'] == expected
    assert state['missing_placed'] == 2
    assert state['missing_not_placed'] == 1


def test_rule_13_shared_batch_two_figure_lines(monkeypatch):
    sc = {
        'parts': ['3626.dat'],
        'inst': [[0, 1, 0, 0, 1], [0, 1, 0, 0, 2], [0, 1, 1, 0, 3], [0, 1, 1, 0, 4]],
    }
    placed = [(500, None, 0), (500, None, 1), (600, None, 0), (600, None, 1)]
    consists = [
        {'item_id': 500, 'color_id': None, 'quantity': 2, 'missing': 1, 'damaged': 0, 'spare': False},
        {'item_id': 600, 'color_id': None, 'quantity': 2, 'missing': 0, 'damaged': 0, 'spare': False},
    ]
    _mock_sidecar_state(monkeypatch, sc=sc, placed=placed, consists=consists)
    state = models3d.copy_state(None, 'c1', 1)
    assert state['missing'] == [1]
    assert state['damaged'] == []
    assert state['missing_placed'] == 1
    assert state['first_stuck_step'] == 0
    assert state['instances_before_stuck'] == 0


def _line_of_ten(monkeypatch, used, *, missing, damaged=0, flags=('alternate',)):
    sc = {'parts': ['3001.dat'], 'inst': [[0, 1, step, 0, 0] for step in range(used)]}
    consists = [{'item_id': 100, 'color_id': 1, 'quantity': 10, 'missing': missing, 'damaged': damaged, 'spare': False}]
    _mock_sidecar_state(monkeypatch, sc=sc, placed=[(100, 1)] * used, consists=consists)
    monkeypatch.setattr(models3d, 'get', lambda _db, mid, **_kw: {'id': mid, 'item_id': 10, 'state': 'ready', 'flags': list(flags)})
    return models3d.copy_state(None, 'c1', 1)


def test_rule_14_an_alternate_gives_the_gaps_to_the_pieces_it_does_not_use(monkeypatch):
    state = _line_of_ten(monkeypatch, 4, missing=2)
    assert (state['missing'], state['missing_placed'], state['missing_not_placed']) == ([], 0, 2)
    state = _line_of_ten(monkeypatch, 4, missing=7)
    assert (state['missing'], state['missing_not_placed']) == ([3], 6)


def test_rule_15_a_main_model_keeps_the_gaps(monkeypatch):
    state = _line_of_ten(monkeypatch, 4, missing=2, flags=())
    assert (state['missing'], state['missing_not_placed']) == ([2, 3], 0)


def test_rule_16_an_alternate_takes_missing_before_damaged(monkeypatch):
    state = _line_of_ten(monkeypatch, 8, missing=1, damaged=3)
    assert (state['missing'], state['damaged'], state['missing_not_placed']) == ([], [6, 7], 1)


def _pool_of_four(monkeypatch, *, missing, damaged=0, line_id=501):
    """The pool of rule 03: 100/1 at positions 3, 5, 9, 12 (steps 0, 1, 2, 3)."""
    sc = {'parts': ['3001.dat', '3002.dat'], 'inst': [[1, 2, i // 4, 0, 0] for i in range(14)]}
    for pos in (3, 5, 9, 12):
        sc['inst'][pos][0] = 0
    placed = [(200, 2)] * 14
    for pos in (3, 5, 9, 12):
        placed[pos] = (100, 1)
    consists = [
        {'id': line_id, 'item_id': 100, 'color_id': 1, 'quantity': 4, 'missing': missing, 'damaged': damaged, 'spare': False},
        {'id': 502, 'item_id': 200, 'color_id': 2, 'quantity': 10, 'missing': 0, 'damaged': 0, 'spare': False},
    ]
    _mock_sidecar_state(monkeypatch, sc=sc, placed=placed, consists=consists)
    return sc


def _stand_in(monkeypatch, by_line):
    monkeypatch.setattr(stand_ins, 'for_copy', lambda _db, _copy_id: by_line)


def _colour_db(colours):
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE color(id INTEGER PRIMARY KEY, rgb TEXT)')
    db.executemany('INSERT INTO color(id, rgb) VALUES(?, ?)', colours.items())
    return db


def test_stand_in_covers_the_earliest_missing_position(monkeypatch):
    _pool_of_four(monkeypatch, missing=2)
    # colour 4 is red
    _stand_in(monkeypatch, {501: [{'id': 1, 'item_id': 300, 'color_id': 4, 'quantity': 1}]})
    with closing(_colour_db({4: 'C91A09'})) as db:
        state = models3d.copy_state(db, 'c1', 1)
    assert state['missing'] == [9, 12]
    assert state['damaged'] == []
    assert state['substituted'] == [{'item_id': 300, 'color_id': 4, 'at': [9], 'rgb': 'C91A09'}]


def test_stand_in_moves_the_first_stuck_step(monkeypatch):
    sc = _pool_of_four(monkeypatch, missing=2)
    _stand_in(monkeypatch, {501: [{'id': 1, 'item_id': 300, 'color_id': 4, 'quantity': 1}]})
    with closing(_colour_db({4: 'C91A09'})) as db:
        state = models3d.copy_state(db, 'c1', 1)
        assert state['first_stuck_step'] == sc['inst'][12][2]
        assert state['instances_before_stuck'] == sum(1 for e in sc['inst'] if e[2] < sc['inst'][12][2])

        _stand_in(monkeypatch, {501: [{'id': 1, 'item_id': 300, 'color_id': 4, 'quantity': 2}]})
        state = models3d.copy_state(db, 'c1', 1)
    assert state['missing'] == [9, 12]
    assert state['first_stuck_step'] is None
    assert state['instances_before_stuck'] == state['instances_total']
    assert state['substituted'] == [{'item_id': 300, 'color_id': 4, 'at': [9, 12], 'rgb': 'C91A09'}]


def test_no_stand_ins_gives_the_plain_result(monkeypatch):
    # `substituted` is always there, an empty list when nothing is stood in
    _pool_of_four(monkeypatch, missing=1, damaged=1)
    state = models3d.copy_state(None, 'c1', 1)
    assert state == {
        'model_id': 1,
        'copy_id': 'c1',
        'missing': [12],
        'damaged': [9],
        'first_stuck_step': 3,
        'missing_placed': 1,
        'damaged_placed': 1,
        'missing_not_placed': 0,
        'instances_total': 14,
        'instances_before_stuck': 12,
        'substituted': [],
    }


def test_stand_in_colour_without_rgb_gives_none(monkeypatch):
    _pool_of_four(monkeypatch, missing=1)
    _stand_in(monkeypatch, {501: [{'id': 1, 'item_id': 300, 'color_id': 99, 'quantity': 1}]})
    with closing(_colour_db({99: None})) as db:
        state = models3d.copy_state(db, 'c1', 1)
    assert state['substituted'] == [{'item_id': 300, 'color_id': 99, 'at': [12], 'rgb': None}]


def test_stand_ins_of_merged_lines_count_together_in_row_order(monkeypatch):
    sc = {'parts': ['3001.dat'], 'inst': [[0, 1, step, 0, 0] for step in range(4)]}
    consists = [
        {'id': 501, 'item_id': 100, 'color_id': 1, 'quantity': 2, 'missing': 1, 'damaged': 0, 'spare': False},
        {'id': 502, 'item_id': 100, 'color_id': 1, 'quantity': 2, 'missing': 2, 'damaged': 0, 'spare': False},
    ]
    _mock_sidecar_state(monkeypatch, sc=sc, placed=[(100, 1)] * 4, consists=consists)
    _stand_in(monkeypatch, {
        502: [{'id': 5, 'item_id': 300, 'color_id': 4, 'quantity': 1}],
        501: [{'id': 2, 'item_id': 301, 'color_id': 4, 'quantity': 1}],
    })
    with closing(_colour_db({4: 'C91A09'})) as db:
        state = models3d.copy_state(db, 'c1', 1)
    assert state['missing'] == [1, 2, 3]
    assert state['substituted'] == [
        {'item_id': 301, 'color_id': 4, 'at': [1], 'rgb': 'C91A09'},
        {'item_id': 300, 'color_id': 4, 'at': [2], 'rgb': 'C91A09'},
    ]
    assert state['first_stuck_step'] == 3

