"""#1100 slice 1: tie a ready model's instances to the set's inventory lines."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from brickwork.core import models3d
from brickwork.core.media import media_root
from brickwork.core.transaction import transaction
from brickwork.store4 import copies, jobs, ldraw
from tests.app4 import coll, pair  # noqa: F401
from tests.model3d_helpers import add_model, add_ties_mapping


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


def test_slice2_rules_1_and_2_figure_and_shared_part(ties_env):
    db, model_id = ties_env['db'], ties_env['model_id']
    box_id, c4, c1 = ties_env['box_id'], ties_env['c4'], ties_env['c1']
    with closing(_writable(ties_env['pair'])) as cat:
        _set_inventory_lines(
            cat,
            ties_env['fig_inv_id'],
            [(box_id, c4, 0, 1)] + [(part_id, c1, 0, 1) for part_id in ties_env['fig_parts'].values()],
        )

    placed = models3d.placements(db, model_id)
    untied = models3d.untied(db, model_id)
    assert placed[0:3] == [(box_id, c4)] * 3
    assert placed[14:] == [None] * 27
    assert all(untied[pos] == 'figure' for pos in range(14, 41))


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
    assert models3d.TIES_VERSION == 2 and data['key'][0] == 2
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
