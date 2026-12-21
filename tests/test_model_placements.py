"""#1100 slice 1: tie a ready model's instances to the set's inventory lines."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
from types import SimpleNamespace

import pytest

from brickwork.core import models3d
from brickwork.core.media import media_root
from brickwork.core.transaction import transaction
from brickwork.store4 import copies, jobs, ldraw
from tests.app4 import coll, pair  # noqa: F401
from tests.model3d_helpers import FIXTURES_ROOT, add_converted_ties_model, add_model, add_ties_mapping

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
        split_whole_id = _ensure_part(cat, box_id, 'bwt-split-whole')
        lamp_id = _ensure_part(cat, box_id, 'bwt-lamp')
        fig_parts = {
            name: _ensure_part(cat, box_id, name)
            for name in ('bwt-fig-torso', 'bwt-fig-arm', 'bwt-fig-hand', 'bwt-fig-hips', 'bwt-fig-leg', 'bwt-fig-head')
        }
        c4 = coll.colour('4')
        c15 = coll.colour('15')
        c1 = _ensure_colour(cat, c4, '1')
        c2 = _ensure_colour(cat, c4, '2')
        c_unused = _ensure_colour(cat, c4, '999')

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
    model = add_model(db, set_id, state='ready', fixture='model3d_ties')
    db.commit()
    return {
        'db': db,
        'coll': coll,
        'set_id': set_id,
        'inv_id': inv_id,
        'model_id': model['id'],
        'box_id': box_id,
        'wedge_id': wedge_id,
        'combo_id': combo_id,
        'split_a_id': split_a_id,
        'split_b_id': split_b_id,
        'split_whole_id': split_whole_id,
        'lamp_id': lamp_id,
        'fig_id': fig_id,
        'fig_inv_id': fig_inv_id,
        'fig_parts': fig_parts,
        'c1': c1,
        'c2': c2,
        'c4': c4,
        'c15': c15,
        'c_unused': c_unused,
        'pair': pair,
    }


def _place_file(db, model_id):
    return Path(media_root(db)) / 'data' / 'models' / f'{model_id}.place.json'


def test_rules_1_to_6_instances_untied_and_order(ties_env):
    db, model_id = ties_env['db'], ties_env['model_id']
    box_id, wedge_id = ties_env['box_id'], ties_env['wedge_id']
    split_a_id, split_b_id = ties_env['split_a_id'], ties_env['split_b_id']
    c1, c2, c4 = ties_env['c1'], ties_env['c2'], ties_env['c4']

    sc = models3d.sidecar(db, model_id)
    placed = models3d.placements(db, model_id)
    untied = models3d.untied(db, model_id)

    assert len(placed) == len(sc['inst']) == 41
    # Rule 1: three boxes in colour 4 and two in colour 2
    assert placed[0:3] == [(box_id, c4)] * 3
    assert placed[3:5] == [(box_id, c2)] * 2
    # Rule 2: both plain and mirrored wedges in colour 1 tie to one line
    assert placed[5:7] == [(wedge_id, c1)] * 2
    # Rule 3: bwt-combo mapped to an unlisted item -> not_on_list
    assert placed[7] is None and untied[7] == 'not_on_list'
    # Split parts tie to their lines in slice 1
    assert placed[8:11] == [(split_a_id, c1)] * 3
    assert placed[11:13] == [(split_b_id, c1)] * 2
    # Rule 5: bwt-acc has no mapping row -> no_mapping
    assert placed[13] is None and untied[13] == 'no_mapping'
    # Figure instances (slice 2 marks figure parts not on the set's list as 'figure')
    assert placed[14:] == [None] * 27
    assert all(untied[pos] == 'figure' for pos in range(14, 41))


def test_rule_4_unlisted_colour_reports_colour(ties_env):
    db, model_id = ties_env['db'], ties_env['model_id']
    with closing(_writable(ties_env['pair'])) as cat:
        cat.execute('UPDATE catalogue.ldraw_color SET color_id=? WHERE ldraw_code=4', (ties_env['c_unused'],))

    placed = models3d.placements(db, model_id)
    untied = models3d.untied(db, model_id)
    assert placed[0:3] == [None, None, None]
    assert [untied[i] for i in range(3)] == ['colour', 'colour', 'colour']
    assert placed[3:5] == [(ties_env['box_id'], ties_env['c2'])] * 2


def test_rule_7_place_cache_reuse_and_invalidation(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    cache_path = _place_file(db, model_id)

    first = models3d.placements(db, model_id)
    assert cache_path.is_file()
    assert all(entry is None or isinstance(entry, tuple) for entry in first)

    # Second call reads the kept file without invoking Resolver
    monkeypatch.setattr(ldraw, 'Resolver', lambda *a, **kw: (_ for _ in ()).throw(AssertionError('Resolver called on cache hit')))
    second = models3d.placements(db, model_id)
    assert second == first
    assert all(entry is None or isinstance(entry, tuple) for entry in second)
    assert all(isinstance(k, int) for k in models3d.untied(db, model_id))

    monkeypatch.undo()
    # Changing inventory digest recomputes and rewrites the file
    with closing(_writable(ties_env['pair'])) as cat:
        cat.execute("UPDATE catalogue.inventory SET digest='new-digest' WHERE id=?", (ties_env['inv_id'],))
    models3d.placements(db, model_id)
    data = json.loads(cache_path.read_text(encoding='utf-8'))
    assert data['key'][2][0] == 'new-digest'

    # Changing catalogue_build id recomputes and rewrites the file
    old_build = db.execute('SELECT max(id) FROM main.catalogue_build').fetchone()[0]
    cols = _columns(db, 'main', 'catalogue_build')
    row = db.execute(f'SELECT {", ".join(cols)} FROM main.catalogue_build WHERE id=?', (old_build,)).fetchone()
    vals = dict(zip(cols, row))
    vals['id'] = old_build + 1
    db.execute(
        f'INSERT INTO main.catalogue_build({", ".join(cols)}) VALUES({", ".join("?" for _ in cols)})',
        tuple(vals[c] for c in cols),
    )
    db.commit()
    models3d.placements(db, model_id)
    data = json.loads(cache_path.read_text(encoding='utf-8'))
    assert data['key'][2][4] == old_build + 1


def test_rule_8_without_ldraw_tables_all_no_mapping_and_no_file(ties_env):
    db, model_id = ties_env['db'], ties_env['model_id']
    with closing(_writable(ties_env['pair'])) as cat:
        cat.execute('DROP TABLE catalogue.ldraw_part')
        cat.execute('DROP TABLE catalogue.ldraw_color')

    placed = models3d.placements(db, model_id)
    untied = models3d.untied(db, model_id)
    assert placed == [None] * 41
    assert untied == {pos: 'no_mapping' for pos in range(41)}
    assert not _place_file(db, model_id).exists()


def test_rule_9_none_or_bricklink_choice_uses_latest_rebrickable_and_no_list_all_not_on_list(ties_env, monkeypatch):
    db, set_id, model_id = ties_env['db'], ties_env['set_id'], ties_env['model_id']

    # Preselected = None falls back to latest Rebrickable list
    monkeypatch.setattr(copies, 'part_list_choices', lambda *_a, **_kw: {'preselected': None})
    placed = models3d.placements(db, model_id)
    assert placed[0] == (ties_env['box_id'], ties_env['c4'])
    _place_file(db, model_id).unlink()
    monkeypatch.undo()

    # Preselected = {'source': 'bricklink'} falls back to latest Rebrickable list
    monkeypatch.setattr(jobs, '_configured', lambda source: source == 'bricklink')
    with transaction(db):
        copies.set_part_list_preference_in(db, set_id, {'source': 'bricklink'}, via='cli')
    assert copies.part_list_choices(db, set_id)['preselected'] == {'source': 'bricklink'}
    placed = models3d.placements(db, model_id)
    assert placed[0] == (ties_env['box_id'], ties_env['c4'])
    assert _place_file(db, model_id).is_file()

    # Set with no list at all -> all not_on_list and nothing written
    no_list_set = ties_env['coll'].local('set', 'Set without inventory')
    no_list_model = add_model(db, no_list_set, state='ready', fixture='model3d_ties')
    db.commit()
    assert models3d.placements(db, no_list_model['id']) == [None] * 41
    assert models3d.untied(db, no_list_model['id']) == {pos: 'not_on_list' for pos in range(41)}
    assert not _place_file(db, no_list_model['id']).exists()


def test_rule_10_sidecar_states_and_missing_file(ties_env):
    db, set_id, model_id = ties_env['db'], ties_env['set_id'], ties_env['model_id']

    sc = models3d.sidecar(db, model_id)
    assert isinstance(sc, dict) and len(sc['inst']) == 41

    pending = add_model(db, set_id, state='pending', fixture='model3d_ties')
    assert models3d.sidecar(db, pending['id']) is None
    assert models3d.placements(db, pending['id']) is None

    (Path(media_root(db)) / 'data' / 'models' / f'{model_id}.bw.json').unlink()
    assert models3d.sidecar(db, model_id) is None
    assert models3d.placements(db, model_id) is None


def test_a_printed_part_ties_to_its_only_listed_print_else_the_plain_line(ties_env):
    db, c4 = ties_env['db'], ties_env['c4']
    plain, print_a, print_b = ties_env['box_id'], ties_env['lamp_id'], ties_env['combo_id']
    with closing(_writable(ties_env['pair'])) as cat:
        cat.executemany("INSERT INTO catalogue.part_relationship(rel_type, child_item_id, parent_item_id) VALUES('P', ?, ?)",
                        [(print_a, plain), (print_b, plain)])

    class Printed:
        def resolve(self, ldraw_id, code, *, within=None):
            return SimpleNamespace(status='inferred', reason=None, item_id=plain, color_id=c4, printed=True)

    def tie(*listed):
        lines = {(item, c4): 1 for item in listed}
        return models3d._tie_instance(db, Printed(), 'x', 4, lines, {item for item, _ in lines}, {})

    assert tie(print_a, plain) == ((print_a, c4), None)
    assert tie(print_a, print_b, plain) == ((plain, c4), None)
    assert tie(print_a, print_b) == (None, 'not_on_list')
    # a figure's printed part, not on the set's own list, is the figure's
    assert models3d._tie_instance(db, Printed(), 'x', 4, {}, set(), {}, {print_a}) == (None, 'figure')


def test_a_cut_off_sidecar_is_no_placement_and_a_failed_write_keeps_the_answer(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']

    def refuse(*args, **kwargs):
        raise PermissionError('read-only media')

    monkeypatch.setattr(models3d, '_write_place_cache', refuse)
    assert len(models3d.placements(db, model_id)) == 41
    (Path(media_root(db)) / 'data' / 'models' / f'{model_id}.bw.json').write_text('{"inst": [', encoding='utf-8')
    assert models3d.sidecar(db, model_id) is None
    assert models3d.placements(db, model_id) is None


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


def _fixture_mpd():
    return (FIXTURES_ROOT / 'model3d_ties' / 'model.mpd').read_text(encoding='utf-8')


def _fig_a_lines(ties_env):
    fp = ties_env['fig_parts']
    return [(fp['bwt-fig-torso'], ties_env['c4'], 0, 1), (fp['bwt-fig-hips'], ties_env['c2'], 0, 1), (fp['bwt-fig-head'], ties_env['c1'], 0, 1)]


def _fig_b_lines(ties_env):
    fp = ties_env['fig_parts']
    return [(fp['bwt-fig-torso'], ties_env['c1'], 0, 1), (fp['bwt-fig-hips'], ties_env['c1'], 0, 1), (fp['bwt-fig-head'], ties_env['c1'], 0, 1)]


def _setup_two_figures(ties_env, monkeypatch, *, qty_a=2, qty_b=1, extra_a=(), extra_b=()):
    with closing(_writable(ties_env['pair'])) as cat:
        _set_inventory_lines(cat, ties_env['fig_inv_id'], _fig_a_lines(ties_env) + list(extra_a))
        fig_b_id, fig_b_inv_id = _new_figure(
            cat, ties_env['fig_id'], ties_env['fig_inv_id'], 'fig-syn-b', _fig_b_lines(ties_env) + list(extra_b),
        )
    monkeypatch.setattr(models3d, 'FAMILIES', FIXTURE_FAMILIES)
    figs = []
    if qty_a > 0:
        figs.append((ties_env['fig_id'], ties_env['fig_inv_id'], qty_a))
    if qty_b > 0:
        figs.append((fig_b_id, fig_b_inv_id, qty_b))
    _patch_figures(monkeypatch, ties_env['pair'], figs)
    return ties_env['fig_id'], fig_b_id


def _piece_block(torso_c, hips_c):
    return (
        f'1 {torso_c} 0 -24 0 1 0 0 0 1 0 0 0 1 bwt-fig-torso.dat\n'
        '1 16 -20 -24 0 1 0 0 0 1 0 0 0 1 bwt-fig-arm.dat\n'
        '1 16 20 -24 0 1 0 0 0 1 0 0 0 1 bwt-fig-arm.dat\n'
        '1 16 -20 -48 0 1 0 0 0 1 0 0 0 1 bwt-fig-hand.dat\n'
        '1 16 20 -48 0 1 0 0 0 1 0 0 0 1 bwt-fig-hand.dat\n'
        f'1 {hips_c} 0 -48 0 1 0 0 0 1 0 0 0 1 bwt-fig-hips.dat\n'
        '1 16 -8 -60 0 1 0 0 0 1 0 0 0 1 bwt-fig-leg.dat\n'
        '1 16 8 -60 0 1 0 0 0 1 0 0 0 1 bwt-fig-leg.dat\n'
        '1 16 0 -36 0 1 0 0 0 1 0 0 0 1 bwt-fig-head.dat\n'
    )


def test_slice2_rules_1_and_2_figure_and_shared_part(ties_env, monkeypatch, tmp_path):
    db = ties_env['db']
    box_id, c4 = ties_env['box_id'], ties_env['c4']
    fig_a_id, _ = _setup_two_figures(ties_env, monkeypatch, qty_a=1, qty_b=0, extra_a=[(box_id, c4, 0, 1)])
    mpd = (
        '0 FILE model.ldr\n'
        '1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n'
        '1 1 60 0 0 1 0 0 0 1 0 0 0 1 bwt-fig-head.dat\n'
        '1 1 120 0 0 1 0 0 0 1 0 0 0 1 fig-a.ldr\n'
        '0 FILE fig-a.ldr\n'
        + _piece_block(4, 2)
    )
    model = add_converted_ties_model(db, ties_env['set_id'], mpd, tmp_path)
    db.commit()

    placed = models3d.placements(db, model['id'])
    untied = models3d.untied(db, model['id'])
    assert placed[0] == (box_id, c4)
    assert placed[1] is None and untied[1] == 'figure'
    assert placed[2:11] == [(fig_a_id, None, 0)] * 9


def test_slice2_rules_3_and_4_split_groups_and_place_cache_round_trip(ties_env, monkeypatch):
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

    placed = models3d.placements(db, model_id)
    untied = models3d.untied(db, model_id)
    assert placed[8:10] == [(split_whole_id, c1)] * 2
    assert placed[10] is None and untied[10] == 'not_on_list'
    assert placed[11:13] == [(split_whole_id, c1, 'with')] * 2

    data = json.loads(_place_file(db, model_id).read_text(encoding='utf-8'))
    assert data['key'][0] == models3d.TIES_VERSION
    monkeypatch.setattr(ldraw, 'Resolver', lambda *a, **kw: (_ for _ in ()).throw(AssertionError('Resolver called on cache hit')))
    cached = models3d.placements(db, model_id)
    assert cached == placed
    assert cached[11] == (split_whole_id, c1, 'with') and isinstance(cached[11], tuple)


def test_slice2_rule_5_assembled_part_in_other_colour_does_not_pair(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    monkeypatch.setattr(models3d, 'GROUPS', [{'members': {'bwt-split-a': 1, 'bwt-split-b': 1}, 'whole': 'bwt-split-whole'}])
    with closing(_writable(ties_env['pair'])) as cat:
        _set_inventory_lines(
            cat,
            ties_env['inv_id'],
            [
                (ties_env['box_id'], ties_env['c4'], 0, 3),
                (ties_env['box_id'], ties_env['c2'], 0, 2),
                (ties_env['wedge_id'], ties_env['c1'], 0, 2),
                (ties_env['split_whole_id'], ties_env['c4'], 0, 2),
            ],
        )

    placed = models3d.placements(db, model_id)
    untied = models3d.untied(db, model_id)
    assert placed[8:13] == [None] * 5
    assert all(untied[pos] == 'not_on_list' for pos in range(8, 13))


def test_slice3_rule_01_figure_pieces_and_torso_family(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    fig_a_id, fig_b_id = _setup_two_figures(ties_env, monkeypatch)

    placed = models3d.placements(db, model_id)
    untied = models3d.untied(db, model_id)
    assert placed[0:3] == [(ties_env['box_id'], ties_env['c4'])] * 3
    assert placed[14:23] == [(fig_a_id, None, 0)] * 9
    assert placed[23:32] == [(fig_a_id, None, 1)] * 9
    assert placed[32:41] == [(fig_b_id, None, 0)] * 9
    assert not any(pos in untied for pos in range(14, 41))

    monkeypatch.setattr(ldraw, 'Resolver', lambda *a, **kw: (_ for _ in ()).throw(AssertionError('Resolver called on cache hit')))
    cached = models3d.placements(db, model_id)
    assert cached == placed
    assert isinstance(cached[14], tuple) and cached[14] == (fig_a_id, None, 0)


def test_slice3_rule_02_shared_legs_part_per_group(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    fig_a_id, fig_b_id = _setup_two_figures(ties_env, monkeypatch)

    placed = models3d.placements(db, model_id)
    assert placed[20:22] == [(fig_a_id, None, 0)] * 2
    assert placed[29:31] == [(fig_a_id, None, 1)] * 2
    assert placed[38:40] == [(fig_b_id, None, 0)] * 2


def test_slice3_rule_03_quantity_two_numbers_zero_and_one(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    fig_a_id, _ = _setup_two_figures(ties_env, monkeypatch)

    placed = models3d.placements(db, model_id)
    assert placed[14:23] == [(fig_a_id, None, 0)] * 9
    assert placed[23:32] == [(fig_a_id, None, 1)] * 9


def test_slice3_rule_04_third_group_for_quantity_two_stays_figure(ties_env, monkeypatch, tmp_path):
    db = ties_env['db']
    fig_a_id, fig_b_id = _setup_two_figures(ties_env, monkeypatch)
    mpd = _fixture_mpd().replace(
        '0 FILE fig-a.ldr',
        '1 1 120 -180 0 1 0 0 0 1 0 0 0 1 fig-a.ldr\n0 FILE fig-a.ldr',
    )
    model = add_converted_ties_model(db, ties_env['set_id'], mpd, tmp_path)
    db.commit()

    placed = models3d.placements(db, model['id'])
    untied = models3d.untied(db, model['id'])
    assert placed[14:23] == [(fig_a_id, None, 0)] * 9
    assert placed[23:32] == [(fig_a_id, None, 1)] * 9
    assert placed[32:41] == [(fig_b_id, None, 0)] * 9
    assert placed[41:50] == [None] * 9
    assert all(untied[pos] == 'figure' for pos in range(41, 50))


def test_slice3_rule_05_loose_accessory_ties_to_first_lacking_figure(ties_env, monkeypatch, tmp_path):
    db = ties_env['db']
    with closing(_writable(ties_env['pair'])) as cat:
        acc_id = _ensure_part(cat, ties_env['box_id'], 'bwt-acc')
        add_ties_mapping(cat, parts={'bwt-acc': acc_id}, colours={})
    fig_a_id, _ = _setup_two_figures(ties_env, monkeypatch, extra_a=[(acc_id, ties_env['c1'], 0, 1)])

    placed = models3d.placements(db, ties_env['model_id'])
    untied = models3d.untied(db, ties_env['model_id'])
    assert placed[13] == (fig_a_id, None, 0)
    assert 13 not in untied

    # When figure 0 already holds the accessory inside its sub-model, figure 1 gets the loose one
    mpd = (
        '0 FILE model.ldr\n'
        '1 1 0 -150 0 1 0 0 0 1 0 0 0 1 bwt-acc.dat\n'
        '1 1 120 0 0 1 0 0 0 1 0 0 0 1 fig-a-acc.ldr\n'
        '1 1 120 -60 0 1 0 0 0 1 0 0 0 1 fig-a.ldr\n'
        '0 FILE fig-a-acc.ldr\n'
        + _piece_block(4, 2)
        + '1 16 0 -10 0 1 0 0 0 1 0 0 0 1 bwt-acc.dat\n'
        '0 FILE fig-a.ldr\n'
        + _piece_block(4, 2)
    )
    model = add_converted_ties_model(db, ties_env['set_id'], mpd, tmp_path)
    db.commit()
    placed2 = models3d.placements(db, model['id'])
    assert placed2[0] == (fig_a_id, None, 1)
    assert placed2[1:11] == [(fig_a_id, None, 0)] * 10
    assert placed2[11:20] == [(fig_a_id, None, 1)] * 9


def test_slice3_rule_06_figure_with_no_group_has_no_placements_entry(ties_env, monkeypatch, tmp_path):
    db = ties_env['db']
    with closing(_writable(ties_env['pair'])) as cat:
        acc_id = _ensure_part(cat, ties_env['box_id'], 'bwt-acc')
        add_ties_mapping(cat, parts={'bwt-acc': acc_id}, colours={})
    fig_a_id, fig_b_id = _setup_two_figures(ties_env, monkeypatch, qty_a=2, qty_b=1, extra_b=[(acc_id, ties_env['c1'], 0, 1)])
    mpd = (
        '0 FILE model.ldr\n'
        '1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n'
        '1 1 0 -150 0 1 0 0 0 1 0 0 0 1 bwt-acc.dat\n'
        '1 1 120 0 0 1 0 0 0 1 0 0 0 1 fig-a.ldr\n'
        '1 1 120 -60 0 1 0 0 0 1 0 0 0 1 fig-a.ldr\n'
        '0 FILE fig-a.ldr\n'
        + _piece_block(4, 2)
    )
    model = add_converted_ties_model(db, ties_env['set_id'], mpd, tmp_path)
    db.commit()

    placed = models3d.placements(db, model['id'])
    untied = models3d.untied(db, model['id'])
    assert not any(entry is not None and len(entry) == 3 and entry[0] == fig_b_id for entry in placed)
    assert placed[1] is None and untied[1] == 'figure'
    assert placed[2:11] == [(fig_a_id, None, 0)] * 9
    assert placed[11:20] == [(fig_a_id, None, 1)] * 9


def test_slice3_rule_07_main_model_figure_piece_gets_figure_and_shared_part_keeps_set_line(ties_env, monkeypatch, tmp_path):
    db = ties_env['db']
    box_id, c4 = ties_env['box_id'], ties_env['c4']
    fig_a_id, _ = _setup_two_figures(ties_env, monkeypatch, qty_a=1, qty_b=0, extra_a=[(box_id, c4, 0, 1)])
    mpd = (
        '0 FILE model.ldr\n'
        '1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n'
        '1 1 40 0 0 1 0 0 0 1 0 0 0 1 bwt-fig-leg.dat\n'
        '1 1 120 0 0 1 0 0 0 1 0 0 0 1 fig-a.ldr\n'
        '0 FILE fig-a.ldr\n'
        + _piece_block(4, 2)
    )
    model = add_converted_ties_model(db, ties_env['set_id'], mpd, tmp_path)
    db.commit()

    placed = models3d.placements(db, model['id'])
    untied = models3d.untied(db, model['id'])
    assert placed[0] == (box_id, c4)
    assert placed[1] is None and untied[1] == 'figure'
    assert placed[2:11] == [(fig_a_id, None, 0)] * 9


def test_slice3_rule_08_nested_legs_submodel_placed_twice(ties_env, monkeypatch, tmp_path):
    db = ties_env['db']
    fig_a_id, _ = _setup_two_figures(ties_env, monkeypatch, qty_a=2, qty_b=0)
    mpd = (
        '0 FILE model.ldr\n'
        '1 1 0 0 0 1 0 0 0 1 0 0 0 1 fig-a.ldr\n'
        '1 1 120 0 0 1 0 0 0 1 0 0 0 1 fig-a.ldr\n'
        '0 FILE fig-a.ldr\n'
        '1 4 0 -24 0 1 0 0 0 1 0 0 0 1 bwt-fig-torso.dat\n'
        '1 16 -20 -24 0 1 0 0 0 1 0 0 0 1 bwt-fig-arm.dat\n'
        '1 16 20 -24 0 1 0 0 0 1 0 0 0 1 bwt-fig-arm.dat\n'
        '1 16 -20 -48 0 1 0 0 0 1 0 0 0 1 bwt-fig-hand.dat\n'
        '1 16 20 -48 0 1 0 0 0 1 0 0 0 1 bwt-fig-hand.dat\n'
        '1 16 0 -36 0 1 0 0 0 1 0 0 0 1 bwt-fig-head.dat\n'
        '1 16 0 0 0 1 0 0 0 1 0 0 0 1 legs.ldr\n'
        '0 FILE legs.ldr\n'
        '1 2 0 -48 0 1 0 0 0 1 0 0 0 1 bwt-fig-hips.dat\n'
        '1 16 -8 -60 0 1 0 0 0 1 0 0 0 1 bwt-fig-leg.dat\n'
        '1 16 8 -60 0 1 0 0 0 1 0 0 0 1 bwt-fig-leg.dat\n'
    )
    model = add_converted_ties_model(db, ties_env['set_id'], mpd, tmp_path)
    db.commit()

    placed = models3d.placements(db, model['id'])
    assert placed[0:9] == [(fig_a_id, None, 0)] * 9
    assert placed[9:18] == [(fig_a_id, None, 1)] * 9


def test_slice3_rule_09_car_submodel_placing_figure_keeps_box_set_lines(ties_env, monkeypatch, tmp_path):
    db = ties_env['db']
    box_id, c4 = ties_env['box_id'], ties_env['c4']
    _, fig_b_id = _setup_two_figures(ties_env, monkeypatch, qty_a=0, qty_b=1)
    mpd = (
        '0 FILE model.ldr\n'
        '1 1 0 0 0 1 0 0 0 1 0 0 0 1 car.ldr\n'
        '0 FILE car.ldr\n'
        '1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n'
        '1 4 0 -30 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n'
        '1 1 0 -60 0 1 0 0 0 1 0 0 0 1 fig-b.ldr\n'
        '0 FILE fig-b.ldr\n'
        + _piece_block(1, 1)
    )
    model = add_converted_ties_model(db, ties_env['set_id'], mpd, tmp_path)
    db.commit()

    placed = models3d.placements(db, model['id'])
    assert placed[0:2] == [(box_id, c4)] * 2
    assert placed[2:11] == [(fig_b_id, None, 0)] * 9


def test_slice3_rule_10_car_holding_figure_pieces_directly_keeps_box_set_lines(ties_env, monkeypatch, tmp_path):
    db = ties_env['db']
    box_id, c4 = ties_env['box_id'], ties_env['c4']
    _, fig_b_id = _setup_two_figures(ties_env, monkeypatch, qty_a=0, qty_b=1)
    mpd = (
        '0 FILE model.ldr\n'
        '1 1 0 0 0 1 0 0 0 1 0 0 0 1 car.ldr\n'
        '0 FILE car.ldr\n'
        '1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n'
        '1 4 0 -30 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n'
        + _piece_block(1, 1)
    )
    model = add_converted_ties_model(db, ties_env['set_id'], mpd, tmp_path)
    db.commit()

    placed = models3d.placements(db, model['id'])
    assert placed[0:2] == [(box_id, c4)] * 2
    assert placed[2:11] == [(fig_b_id, None, 0)] * 9


def test_slice3_rule_11_car_holding_pieces_plus_nested_figure_gives_two_disjoint_groups(ties_env, monkeypatch, tmp_path):
    db = ties_env['db']
    box_id, c4 = ties_env['box_id'], ties_env['c4']
    fig_a_id, fig_b_id = _setup_two_figures(ties_env, monkeypatch, qty_a=1, qty_b=1)
    mpd = (
        '0 FILE model.ldr\n'
        '1 1 0 0 0 1 0 0 0 1 0 0 0 1 car.ldr\n'
        '0 FILE car.ldr\n'
        '1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n'
        '1 4 0 -30 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n'
        + _piece_block(1, 1)
        + '1 1 120 0 0 1 0 0 0 1 0 0 0 1 fig-a.ldr\n'
        '0 FILE fig-a.ldr\n'
        + _piece_block(4, 2)
    )
    model = add_converted_ties_model(db, ties_env['set_id'], mpd, tmp_path)
    db.commit()

    placed = models3d.placements(db, model['id'])
    assert placed[0:2] == [(box_id, c4)] * 2
    assert placed[2:11] == [(fig_b_id, None, 0)] * 9
    assert placed[11:20] == [(fig_a_id, None, 0)] * 9


def test_slice3_rule_12_two_torsos_in_one_file_form_no_group(ties_env, monkeypatch, tmp_path):
    db = ties_env['db']
    _setup_two_figures(ties_env, monkeypatch, qty_a=1, qty_b=1)
    mpd = (
        '0 FILE model.ldr\n'
        '1 1 0 0 0 1 0 0 0 1 0 0 0 1 two-figs.ldr\n'
        '0 FILE two-figs.ldr\n'
        + _piece_block(4, 2)
        + _piece_block(1, 1)
    )
    model = add_converted_ties_model(db, ties_env['set_id'], mpd, tmp_path)
    db.commit()

    placed = models3d.placements(db, model['id'])
    untied = models3d.untied(db, model['id'])
    assert placed == [None] * 18
    assert untied == {pos: 'figure' for pos in range(18)}


def test_slice3_rule_13_accessory_in_figure_file_on_set_list_only_keeps_set_line(ties_env, monkeypatch, tmp_path):
    db = ties_env['db']
    box_id, c4 = ties_env['box_id'], ties_env['c4']
    _, fig_b_id = _setup_two_figures(ties_env, monkeypatch, qty_a=0, qty_b=1)
    mpd = (
        '0 FILE model.ldr\n'
        '1 1 0 0 0 1 0 0 0 1 0 0 0 1 fig-b.ldr\n'
        '0 FILE fig-b.ldr\n'
        + _piece_block(1, 1)
        + '1 4 40 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n'
    )
    model = add_converted_ties_model(db, ties_env['set_id'], mpd, tmp_path)
    db.commit()

    placed = models3d.placements(db, model['id'])
    assert placed[0:9] == [(fig_b_id, None, 0)] * 9
    assert placed[9] == (box_id, c4)


def test_slice3_rule_14_equal_scores_resolved_by_torso_colour_not_inst_order(ties_env, monkeypatch, tmp_path):
    db = ties_env['db']
    fp = ties_env['fig_parts']
    fig_1_id = ties_env['fig_id']
    with closing(_writable(ties_env['pair'])) as cat:
        _set_inventory_lines(
            cat, ties_env['fig_inv_id'],
            [(fp['bwt-fig-torso'], ties_env['c4'], 0, 1), (fp['bwt-fig-hips'], ties_env['c1'], 0, 1), (fp['bwt-fig-head'], ties_env['c1'], 0, 1)],
        )
        fig_2_id, fig_2_inv_id = _new_figure(
            cat, fig_1_id, ties_env['fig_inv_id'], 'fig-syn-2',
            [(fp['bwt-fig-torso'], ties_env['c1'], 0, 1), (fp['bwt-fig-hips'], ties_env['c1'], 0, 1), (fp['bwt-fig-head'], ties_env['c1'], 0, 1)],
        )
    assert fig_1_id < fig_2_id
    monkeypatch.setattr(models3d, 'FAMILIES', FIXTURE_FAMILIES)
    _patch_figures(monkeypatch, ties_env['pair'], [(fig_1_id, ties_env['fig_inv_id'], 1), (fig_2_id, fig_2_inv_id, 1)])

    mpd = (
        '0 FILE model.ldr\n'
        '1 1 0 0 0 1 0 0 0 1 0 0 0 1 fig-2.ldr\n'
        '1 1 120 0 0 1 0 0 0 1 0 0 0 1 fig-1.ldr\n'
        '0 FILE fig-2.ldr\n'
        + _piece_block(1, 1)
        + '0 FILE fig-1.ldr\n'
        + _piece_block(4, 1)
    )
    model = add_converted_ties_model(db, ties_env['set_id'], mpd, tmp_path)
    db.commit()

    placed = models3d.placements(db, model['id'])
    assert placed[0:9] == [(fig_2_id, None, 0)] * 9
    assert placed[9:18] == [(fig_1_id, None, 0)] * 9


def test_slice3_rule_15_figure_piece_resolves_to_alternate_on_figure_list(ties_env, monkeypatch, tmp_path):
    db = ties_env['db']
    fp = ties_env['fig_parts']
    with closing(_writable(ties_env['pair'])) as cat:
        head_alt_id = _ensure_part(cat, ties_env['box_id'], 'bwt-fig-head-alt')
        cat.execute(
            "INSERT INTO catalogue.part_relationship(rel_type, child_item_id, parent_item_id) VALUES('A', ?, ?)",
            (head_alt_id, fp['bwt-fig-head']),
        )
        _set_inventory_lines(
            cat, ties_env['fig_inv_id'],
            [(fp['bwt-fig-torso'], ties_env['c4'], 0, 1), (fp['bwt-fig-hips'], ties_env['c2'], 0, 1), (head_alt_id, ties_env['c1'], 0, 1)],
        )
    monkeypatch.setattr(models3d, 'FAMILIES', FIXTURE_FAMILIES)
    _patch_figures(monkeypatch, ties_env['pair'], [(ties_env['fig_id'], ties_env['fig_inv_id'], 1)])
    mpd = '0 FILE model.ldr\n1 1 0 0 0 1 0 0 0 1 0 0 0 1 fig-a.ldr\n0 FILE fig-a.ldr\n' + _piece_block(4, 2)
    model = add_converted_ties_model(db, ties_env['set_id'], mpd, tmp_path)
    db.commit()

    placed = models3d.placements(db, model['id'])
    assert placed == [(ties_env['fig_id'], None, 0)] * 9


def test_slice3_rule_16_item_numbered_97000_is_not_a_legs_family(ties_env, monkeypatch, tmp_path):
    db = ties_env['db']
    ldraw_copy = tmp_path / 'ldraw'
    shutil.copytree(FIXTURES_ROOT / 'model3d_ties' / 'ldraw', ldraw_copy)
    box_dat = ldraw_copy / 'parts' / 'bwt-box.dat'
    names = ('973', '3818', '3819', '3820', '3815', '3816', '3817', '3626c')
    for name in names:
        shutil.copyfile(box_dat, ldraw_copy / 'parts' / f'{name}.dat')

    with closing(_writable(ties_env['pair'])) as cat:
        items = {name: _ensure_part(cat, ties_env['box_id'], name) for name in (*names, '973c01', '97000')}
        for name in names:
            cat.execute('DELETE FROM catalogue.ldraw_part WHERE ldraw_id=?', (name,))
            cat.execute(
                'INSERT INTO catalogue.ldraw_part(ldraw_id, item_id, is_import, is_export, build_id) VALUES(?, ?, 1, 1, 1)',
                (name, items[name]),
            )
        _set_inventory_lines(
            cat, ties_env['fig_inv_id'],
            [(items['973c01'], ties_env['c4'], 0, 1), (items['97000'], ties_env['c2'], 0, 1), (items['3626c'], ties_env['c1'], 0, 1)],
        )
    _patch_figures(monkeypatch, ties_env['pair'], [(ties_env['fig_id'], ties_env['fig_inv_id'], 1)])

    mpd = (
        '0 FILE model.ldr\n'
        '1 1 0 0 0 1 0 0 0 1 0 0 0 1 fig.ldr\n'
        '0 FILE fig.ldr\n'
        '1 4 0 -24 0 1 0 0 0 1 0 0 0 1 973.dat\n'
        '1 16 -20 -24 0 1 0 0 0 1 0 0 0 1 3818.dat\n'
        '1 16 20 -24 0 1 0 0 0 1 0 0 0 1 3819.dat\n'
        '1 16 -20 -48 0 1 0 0 0 1 0 0 0 1 3820.dat\n'
        '1 16 20 -48 0 1 0 0 0 1 0 0 0 1 3820.dat\n'
        '1 2 0 -48 0 1 0 0 0 1 0 0 0 1 3815.dat\n'
        '1 16 -8 -60 0 1 0 0 0 1 0 0 0 1 3816.dat\n'
        '1 16 8 -60 0 1 0 0 0 1 0 0 0 1 3817.dat\n'
        '1 16 0 -36 0 1 0 0 0 1 0 0 0 1 3626c.dat\n'
    )
    model = add_converted_ties_model(db, ties_env['set_id'], mpd, tmp_path, ldraw_dir=ldraw_copy)
    db.commit()

    placed = models3d.placements(db, model['id'])
    untied = models3d.untied(db, model['id'])
    assert placed[0:5] == [(ties_env['fig_id'], None, 0)] * 5
    assert placed[5:8] == [None, None, None]
    assert all(untied[pos] == 'not_on_list' for pos in (5, 6, 7))
    assert placed[8] == (ties_env['fig_id'], None, 0)


def test_slice3_printed_head_and_figure_tied_split_part_not_used_in_set_pair(ties_env, monkeypatch, tmp_path):
    db = ties_env['db']
    fp = ties_env['fig_parts']
    ldraw_copy = tmp_path / 'ldraw'
    shutil.copytree(FIXTURES_ROOT / 'model3d_ties' / 'ldraw', ldraw_copy)
    shutil.copyfile(ldraw_copy / 'parts' / 'bwt-fig-head.dat', ldraw_copy / 'parts' / '3626cp01.dat')

    with closing(_writable(ties_env['pair'])) as cat:
        head_print_id = _ensure_part(cat, ties_env['box_id'], '3626cpr01')
        cat.execute('DELETE FROM catalogue.ldraw_part WHERE ldraw_id=?', ('3626c',))
        cat.execute(
            'INSERT INTO catalogue.ldraw_part(ldraw_id, item_id, is_import, is_export, build_id) VALUES(?, ?, 1, 1, 1)',
            ('3626c', fp['bwt-fig-head']),
        )
        cat.execute(
            "INSERT INTO catalogue.part_relationship(rel_type, child_item_id, parent_item_id) VALUES('P', ?, ?)",
            (head_print_id, fp['bwt-fig-head']),
        )
        _set_inventory_lines(
            cat, ties_env['inv_id'],
            [(ties_env['split_whole_id'], ties_env['c1'], 0, 1)],
        )
        _set_inventory_lines(
            cat, ties_env['fig_inv_id'],
            [
                (fp['bwt-fig-torso'], ties_env['c4'], 0, 1),
                (fp['bwt-fig-hips'], ties_env['c2'], 0, 1),
                (head_print_id, ties_env['c1'], 0, 1),
                (ties_env['split_a_id'], ties_env['c1'], 0, 1),
            ],
        )
    monkeypatch.setattr(models3d, 'FAMILIES', FIXTURE_FAMILIES)
    monkeypatch.setattr(models3d, 'GROUPS', [{'members': {'bwt-split-a': 1, 'bwt-split-b': 1}, 'whole': 'bwt-split-whole'}])
    _patch_figures(monkeypatch, ties_env['pair'], [(ties_env['fig_id'], ties_env['fig_inv_id'], 1)])

    mpd = (
        '0 FILE model.ldr\n'
        '1 1 0 0 0 1 0 0 0 1 0 0 0 1 bwt-split-b.dat\n'
        '1 1 120 0 0 1 0 0 0 1 0 0 0 1 fig-a.ldr\n'
        '0 FILE fig-a.ldr\n'
        '1 4 0 -24 0 1 0 0 0 1 0 0 0 1 bwt-fig-torso.dat\n'
        '1 16 -20 -24 0 1 0 0 0 1 0 0 0 1 bwt-fig-arm.dat\n'
        '1 16 20 -24 0 1 0 0 0 1 0 0 0 1 bwt-fig-arm.dat\n'
        '1 16 -20 -48 0 1 0 0 0 1 0 0 0 1 bwt-fig-hand.dat\n'
        '1 16 20 -48 0 1 0 0 0 1 0 0 0 1 bwt-fig-hand.dat\n'
        '1 2 0 -48 0 1 0 0 0 1 0 0 0 1 bwt-fig-hips.dat\n'
        '1 16 -8 -60 0 1 0 0 0 1 0 0 0 1 bwt-fig-leg.dat\n'
        '1 16 8 -60 0 1 0 0 0 1 0 0 0 1 bwt-fig-leg.dat\n'
        '1 16 0 -36 0 1 0 0 0 1 0 0 0 1 3626cp01.dat\n'
        '1 16 30 -36 0 1 0 0 0 1 0 0 0 1 bwt-split-a.dat\n'
    )
    model = add_converted_ties_model(db, ties_env['set_id'], mpd, tmp_path, ldraw_dir=ldraw_copy)
    db.commit()

    placed = models3d.placements(db, model['id'])
    untied = models3d.untied(db, model['id'])
    assert placed[0] is None and untied[0] == 'not_on_list'
    assert placed[1:11] == [(ties_env['fig_id'], None, 0)] * 10


def _real_parts(ties_env, tmp_path, names):
    """An LDraw folder and a mapping that hold these real part numbers, each drawn as the fixture's box."""
    library = tmp_path / 'ldraw'
    shutil.copytree(FIXTURES_ROOT / 'model3d_ties' / 'ldraw', library)
    for name in names:
        shutil.copyfile(library / 'parts' / 'bwt-box.dat', library / 'parts' / f'{name}.dat')
    with closing(_writable(ties_env['pair'])) as cat:
        items = {name: _ensure_part(cat, ties_env['box_id'], name) for name in names}
        for name in names:
            cat.execute('DELETE FROM catalogue.ldraw_part WHERE ldraw_id=?', (name,))
            cat.execute('INSERT INTO catalogue.ldraw_part(ldraw_id, item_id, is_import, is_export, build_id) VALUES(?, ?, 1, 1, 1)', (name, items[name]))
    return library, items


def test_slice5_current_ldraw_ids_of_hips_and_legs_belong_to_the_figure(ties_env, monkeypatch, tmp_path):
    db = ties_env['db']
    names = ('973', '3815b', '3816b', '3817b')
    library, _ = _real_parts(ties_env, tmp_path, names)
    with closing(_writable(ties_env['pair'])) as cat:
        torso, legs = (_ensure_part(cat, ties_env['box_id'], key) for key in ('973c01', '970c01'))
        _set_inventory_lines(cat, ties_env['fig_inv_id'], [(torso, ties_env['c4'], 0, 1), (legs, ties_env['c2'], 0, 1)])
    _patch_figures(monkeypatch, ties_env['pair'], [(ties_env['fig_id'], ties_env['fig_inv_id'], 1)])
    mpd = '0 FILE model.ldr\n1 1 0 0 0 1 0 0 0 1 0 0 0 1 fig.ldr\n0 FILE fig.ldr\n' + ''.join(
        f'1 4 0 {-24 * i} 0 1 0 0 0 1 0 0 0 1 {name}.dat\n' for i, name in enumerate(names))
    model = add_converted_ties_model(db, ties_env['set_id'], mpd, tmp_path, ldraw_dir=library)
    db.commit()

    assert models3d.placements(db, model['id']) == [(ties_env['fig_id'], None, 0)] * 4


@pytest.mark.parametrize('in_model, on_list', [('30499', '3684'), ('3660a', '3660')])
def test_slice5_a_part_listed_under_its_other_number_ties_to_that_line(ties_env, tmp_path, in_model, on_list):
    db, colour = ties_env['db'], ties_env['c1']
    library, items = _real_parts(ties_env, tmp_path, (in_model, on_list))
    with closing(_writable(ties_env['pair'])) as cat:
        _set_inventory_lines(cat, ties_env['inv_id'], [(items[on_list], colour, 0, 2)])
    mpd = f'0 FILE model.ldr\n' + f'1 1 0 0 0 1 0 0 0 1 0 0 0 1 {in_model}.dat\n' * 2
    model = add_converted_ties_model(db, ties_env['set_id'], mpd, tmp_path, ldraw_dir=library)
    db.commit()

    assert models3d.placements(db, model['id']) == [(items[on_list], colour)] * 2


@pytest.mark.parametrize('payload', [
    '[]',
    '{"inst": null}',
    '{"inst": [], "parts": null}',
    '{"inst": [null], "parts": []}',
    '{"inst": [[0, 4]], "parts": ["3001.dat"]}',
    '{"inst": [[0, 4, 0, 0, 0]], "parts": [3001]}',
    '{"inst": [[5, 4, 0, 0, 0]], "parts": ["3001.dat"]}',
    '{"inst": [["0", 4, 0, 0, 0]], "parts": ["3001.dat"]}',
])
def test_1652_malformed_sidecar_shape_is_no_placement(ties_env, payload):
    db, model_id = ties_env['db'], ties_env['model_id']
    (Path(media_root(db)) / 'data' / 'models' / f'{model_id}.bw.json').write_text(payload, encoding='utf-8')
    assert models3d.sidecar(db, model_id) is None
    assert models3d.placements(db, model_id) is None


def test_1652_well_formed_sidecar_still_reads(ties_env):
    db, model_id = ties_env['db'], ties_env['model_id']
    sc = models3d.sidecar(db, model_id)
    assert isinstance(sc, dict) and len(sc['inst']) == 41
    (Path(media_root(db)) / 'data' / 'models' / f'{model_id}.bw.json').write_text(
        '{"inst": [[0, 4, 0, 0]], "parts": ["3001.dat"]}', encoding='utf-8',
    )
    assert isinstance(models3d.sidecar(db, model_id), dict)
