"""#1100 slice 4: model match report and API endpoint."""
from contextlib import closing
import sqlite3
from types import SimpleNamespace

from flask import Flask
import pytest

from brickwork import api2
from brickwork.core import models3d
from brickwork.store4 import copies, lookup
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
        'lamp_id': lamp_id,
        'fig_id': fig_id,
        'fig_inv_id': fig_inv_id,
        'fig_parts': fig_parts,
        'c1': c1,
        'c2': c2,
        'c4': c4,
        'base_lines': base_lines,
    }


def _setup_figures(ties_env, monkeypatch, *, extra_fig=False):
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
        fig_c_id = None
        if extra_fig:
            fig_c_id, fig_c_inv_id = _new_figure(
                cat,
                ties_env['fig_id'],
                ties_env['fig_inv_id'],
                'fig-syn-c',
                [(fp['bwt-fig-head'], ties_env['c4'], 0, 1)],
            )
            figs.append((fig_c_id, fig_c_inv_id, 1))
    monkeypatch.setattr(models3d, 'FAMILIES', FIXTURE_FAMILIES)
    _patch_figures(monkeypatch, ties_env['pair'], figs)
    return fig_c_id


@pytest.fixture
def api2_client(coll, monkeypatch):
    monkeypatch.setattr(api2.transport, 'authorize', lambda **_kw: None)
    monkeypatch.setattr(api2.transport, 'audited', lambda: None)
    monkeypatch.setattr(api2.transport, 'database', lambda _health: coll.db)
    monkeypatch.setattr(api2.transport, 'close_database', lambda *_a: None)
    app = Flask(__name__)
    api2.register(app)
    return app.test_client()


def test_counts_add_up_to_instances(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    placed = models3d.placements(db, model_id)
    report = models3d.match_report(db, model_id)
    assert report['instances'] == len(placed) == 41
    assert report['tied'] == sum(1 for entry in placed if entry is not None) == 12
    assert set(report['untied']) == {'no_mapping', 'not_on_list', 'colour', 'figure', 'subpart'}
    assert report['tied'] + sum(report['untied'].values()) == report['instances']

    _setup_figures(ties_env, monkeypatch)
    placed_with_figs = models3d.placements(db, model_id)
    report_with_figs = models3d.match_report(db, model_id)
    assert report_with_figs['instances'] == len(placed_with_figs) == 41
    assert report_with_figs['tied'] == sum(1 for entry in placed_with_figs if entry is not None) == 39
    assert report_with_figs['tied'] + sum(report_with_figs['untied'].values()) == report_with_figs['instances']
    assert report_with_figs['untied'] == {'no_mapping': 1, 'not_on_list': 1, 'colour': 0, 'figure': 0, 'subpart': 0}


def test_unplaced_lines_other_spare_and_figure(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    with closing(_writable(ties_env['pair'])) as cat:
        _set_inventory_lines(
            cat,
            ties_env['inv_id'],
            ties_env['base_lines'] + [(ties_env['box_id'], ties_env['c4'], 1, 2)],
        )
    fig_c_id = _setup_figures(ties_env, monkeypatch, extra_fig=True)

    unplaced = models3d.unplaced_lines(db, model_id)
    report = models3d.match_report(db, model_id)
    assert (ties_env['lamp_id'], ties_env['c1'], 'other') in unplaced
    assert (ties_env['box_id'], ties_env['c4'], 'spare') in unplaced
    assert (fig_c_id, None, 'figure') in unplaced
    assert (ties_env['fig_id'], None, 'figure') not in unplaced
    assert len(unplaced) == 3
    assert report['unplaced'] == [
        {'item_id': ties_env['lamp_id'], 'color_id': ties_env['c1'], 'quantity': 1, 'cause': 'other'},
        {'item_id': ties_env['box_id'], 'color_id': ties_env['c4'], 'quantity': 2, 'cause': 'spare'},
        {'item_id': fig_c_id, 'color_id': None, 'quantity': 1, 'cause': 'figure'},
    ]

    pending = add_model(db, ties_env['set_id'], state='pending', fixture='model3d_ties')
    db.commit()
    assert models3d.unplaced_lines(db, pending['id']) == []
    assert models3d.match_report(db, pending['id']) is None


def test_shares_exclude_figures_and_spares(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    with closing(_writable(ties_env['pair'])) as cat:
        _set_inventory_lines(
            cat,
            ties_env['inv_id'],
            ties_env['base_lines'] + [(ties_env['box_id'], ties_env['c4'], 1, 2)],
        )
    _setup_figures(ties_env, monkeypatch, extra_fig=True)

    report = models3d.match_report(db, model_id)
    assert report['share_pieces'] == round(report['tied'] / report['instances'], 4)
    assert report['share_lines'] == round(5 / 6, 4)

    no_list_set = ties_env['coll'].local('set', 'Set without inventory')
    no_list_model = add_model(db, no_list_set, state='ready', fixture='model3d_ties')
    db.commit()
    empty_report = models3d.match_report(db, no_list_model['id'])
    assert empty_report['tied'] == 0
    assert empty_report['share_pieces'] == 0
    assert empty_report['share_lines'] == 0
    assert empty_report['unplaced'] == []


def test_api2_model_match_endpoint_and_404s(ties_env, api2_client, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    _setup_figures(ties_env, monkeypatch, extra_fig=True)
    qs = '' if lookup.find_items(db, 'bricklink', 'set', '1000-1', None) else '?provider=rebrickable'

    resp = api2_client.get(f'/api/v2/sets/by-number/1000-1/models/{model_id}/match{qs}')
    assert resp.status_code == 200
    assert resp.get_json() == {'data': models3d.match_report(db, model_id)}

    flagged = add_model(db, ties_env['set_id'], state='ready', fixture='model3d_ties', position=1, flags=['alternate'])
    db.commit()
    resp = api2_client.get(f'/api/v2/sets/by-number/1000-1/models/{flagged["id"]}/match{qs}')
    assert resp.status_code == 200 and resp.get_json()['data']['flags'] == ['alternate']

    pending = add_model(db, ties_env['set_id'], state='pending', fixture='model3d_ties', position=2)
    db.commit()
    for path in (f'1000-1/models/{pending["id"]}', '1000-1/models/99999', '1000-1/models/x', f'1000-2/models/{model_id}'):
        resp = api2_client.get(f'/api/v2/sets/by-number/{path}/match{qs}')
        assert resp.status_code == 404, path
