"""#1485, #1110 slice 1: `models3d.buildable` and `build_scout.set_gaps`."""
from contextlib import closing
import xml.etree.ElementTree as ET

import pytest

from brickwork.core import build_scout, models3d
from brickwork.store4 import ldraw
from brickwork.web import model_views
from tests.api2 import app4, call, v2, validate  # noqa: F401
from tests.app4 import coll, pair  # noqa: F401
from tests.model3d_helpers import add_model
from tests.test_model_state import FIXTURE_FAMILIES, _set_inventory_lines, _writable, ties_env  # noqa: F401
from tests.test_model_steps import _rewrite_stepless


@pytest.fixture(autouse=True)
def _clear_scout_cache():
    build_scout._SCOUTS.clear()
    yield
    build_scout._SCOUTS.clear()


def _ensure_main_colours(db, template_id, colour_ids):
    main_cols = [
        row[1]
        for row in db.execute('PRAGMA main.table_xinfo("color")').fetchall()
        if row[6] == 0
    ]
    cat_cols = [
        row[1]
        for row in db.execute('PRAGMA catalogue.table_xinfo("color")').fetchall()
        if row[6] == 0
    ]
    tmpl_row = db.execute(f'SELECT {", ".join(main_cols)} FROM main.color WHERE id=?', (template_id,)).fetchone()
    tmpl = dict(zip(main_cols, tmpl_row))
    for cid in colour_ids:
        if db.execute('SELECT 1 FROM main.color WHERE id=?', (cid,)).fetchone() is not None:
            continue
        cat_row = db.execute(f'SELECT {", ".join(cat_cols)} FROM catalogue.color WHERE id=?', (cid,)).fetchone()
        cat_data = dict(zip(cat_cols, cat_row))
        data = {**tmpl, **{k: v for k, v in cat_data.items() if k in tmpl}}
        placeholders = ', '.join('?' for _ in main_cols)
        db.execute(
            f'INSERT INTO main.color({", ".join(main_cols)}) VALUES({placeholders})',
            tuple(data[c] for c in main_cols),
        )


def _stock_other_lines(ties_env, *, skip=()):
    _ensure_main_colours(ties_env['db'], ties_env['c4'], (ties_env['c1'], ties_env['c2']))
    coll_obj = ties_env['coll']
    for item_id, color_id, _spare, qty in ties_env['base_lines']:
        if (item_id, color_id) not in skip:
            coll_obj.add_stock('part', item_id, colour=color_id, quantity=qty)
    if ties_env['fig_id'] not in skip:
        coll_obj.add_stock('minifigure', ties_env['fig_id'], quantity=5)


def _patch_alternate(monkeypatch, model_id):
    real_get = models3d.get

    def fake_get(db, mid, **kwargs):
        row = real_get(db, mid, **kwargs)
        if row is not None and mid == model_id:
            return {**row, 'flags': ['alternate']}
        return row

    monkeypatch.setattr(models3d, 'get', fake_get)


def pieces_of_model(monkeypatch, model_id, *, tied=(), untied=()):
    """Give the model made-up pieces (#1619): `tied` is `[((item_id, color_id), pieces)]`, `untied` is `[(LDraw file, colour code, pieces)]`."""
    parts, inst, placed = ['3001.dat'], [], []
    for line, count in tied:
        inst += [[0, 4, 0, 0] for _ in range(count)]
        placed += [line] * count
    for number, code, count in untied:
        parts.append(number)
        inst += [[len(parts) - 1, code, 0, 0] for _ in range(count)]
        placed += [None] * count
    real_sidecar, real_placements = models3d.sidecar, models3d.placements
    monkeypatch.setattr(models3d, 'sidecar', lambda db, mid: {'parts': parts, 'inst': inst} if mid == model_id else real_sidecar(db, mid))
    monkeypatch.setattr(models3d, 'placements', lambda db, mid: list(placed) if mid == model_id else real_placements(db, mid))


def _alternate_of_boxes(env, monkeypatch, *, need, have, untied=()):
    """Make the model of `ties_env` an alternate of `need` boxes in one colour, `have` of them in stock, and the `untied` pieces."""
    line = (env['box_id'], env['c4'])
    _patch_alternate(monkeypatch, env['model_id'])
    pieces_of_model(monkeypatch, env['model_id'], tied=[(line, need)], untied=untied)
    if have:
        env['coll'].add_stock('part', line[0], colour=line[1], quantity=have)


def test_rule_01_no_loose_stock_every_tied_instance_missing(ties_env):
    db, set_id, model_id = ties_env['db'], ties_env['set_id'], ties_env['model_id']
    placed = models3d.placements(db, model_id)
    tied = [pos for pos, entry in enumerate(placed) if entry is not None]
    state = models3d.buildable(db, model_id)
    assert state['model_id'] == model_id
    assert state['copy_id'] is None
    assert state['missing'] == tied
    assert len(state['missing']) == len(tied)
    assert state['damaged'] == []
    assert state['first_stuck_step'] == 0
    assert state['missing_placed'] == len(state['missing'])
    assert state['export_url'] == f'/workbench/build-scout/{set_id}/missing.xml'


def test_rule_02_full_loose_stock_nothing_missing(ties_env):
    db, set_id, model_id = ties_env['db'], ties_env['set_id'], ties_env['model_id']
    _stock_other_lines(ties_env)
    state = models3d.buildable(db, model_id)
    detail = build_scout.set_detail(db, set_id)
    assert state['missing'] == []
    assert state['damaged'] == []
    assert state['first_stuck_step'] is None
    assert state['instances_before_stuck'] == state['instances_total'] == 41
    assert state['export_url'] is None
    assert state['percent'] == detail['percent'] == 100


def test_rule_03_one_box_c4_in_stock_leaves_last_two_missing(ties_env):
    db, set_id, model_id = ties_env['db'], ties_env['set_id'], ties_env['model_id']
    ties_env['coll'].add_stock('part', ties_env['box_id'], colour=ties_env['c4'], quantity=1)
    _stock_other_lines(ties_env, skip={(ties_env['box_id'], ties_env['c4'])})
    state = models3d.buildable(db, model_id)
    assert state['missing'] == [1, 2]
    assert 0 not in state['missing']
    assert state['missing_placed'] == 2
    assert state['missing_not_placed'] == 0
    assert state['first_stuck_step'] == 0
    assert state['instances_before_stuck'] == 0
    assert state['export_url'] == f'/workbench/build-scout/{set_id}/missing.xml'


def test_rule_04_percent_set_gaps_cap_and_missing_export(ties_env):
    db, set_id, model_id = ties_env['db'], ties_env['set_id'], ties_env['model_id']
    _ensure_main_colours(db, ties_env['c4'], (ties_env['c1'], ties_env['c2']))
    short_lines = {
        (ties_env['box_id'], ties_env['c4']),
        (ties_env['box_id'], ties_env['c2']),
        (ties_env['wedge_id'], ties_env['c1']),
    }
    short_sids = {
        (item_id, color_id): ties_env['coll'].add_stock('part', item_id, colour=color_id, quantity=1)
        for item_id, color_id in short_lines
    }
    _stock_other_lines(ties_env, skip=short_lines)

    state = models3d.buildable(db, model_id)
    detail = build_scout.set_detail(db, set_id)
    chosen = build_scout.scout_for(db)
    pile = build_scout.pile_of(build_scout.stock_rows(db))
    capped = build_scout.set_detail_in(db, chosen, set_id, chosen.parts.position[set_id], pile, lines_shown=2)
    part_gaps, figure_gaps = build_scout.set_gaps(db, set_id)
    export = build_scout.missing_export(db, set_id)
    root = ET.fromstring(export['xml'])
    xml_items = [
        (el.findtext('ITEMID'), int(el.findtext('MINQTY')))
        for el in root.findall('ITEM')
    ]

    assert state['percent'] == detail['percent']
    assert len(capped['gaps']) == 2
    assert len(part_gaps) == 3
    assert figure_gaps == {}
    assert export['xml'].startswith(b'<?xml') and b'<INVENTORY>' in export['xml']
    assert ('3001', part_gaps[(ties_env['box_id'], ties_env['c4'])]['missing']) in xml_items
    assert [qty for _, qty in xml_items] == [line['quantity'] for line in export['lines']]
    assert (
        sum(line['quantity'] for line in export['lines'])
        + sum(s['quantity'] for s in export['skipped'] if isinstance(s, dict))
        == sum(entry['missing'] for entry in part_gaps.values())
    )

    for item_id, color_id, _spare, qty in ties_env['base_lines']:
        if (item_id, color_id) in short_sids:
            ties_env['coll'].sql('UPDATE stock SET quantity=? WHERE id=?', (qty, short_sids[(item_id, color_id)]))
    with pytest.raises(ValueError, match='Nothing is missing of this set'):
        build_scout.missing_export(db, set_id)


def test_rule_06_no_part_list_and_pending_model_return_none(ties_env):
    db, set_id = ties_env['db'], ties_env['set_id']
    other_set = ties_env['coll'].local('set', 'Other Set')
    other_model = add_model(db, other_set, state='ready', fixture='model3d_ties')
    pending = add_model(db, set_id, state='pending', fixture='model3d_ties', position=1)
    assert models3d.buildable(db, other_model['id']) is None
    assert models3d.buildable(db, pending['id']) is None
    assert models3d.buildable(db, 99999) is None


def test_rule_07_api_equals_buildable(ties_env, v2):
    db, model_id = ties_env['db'], ties_env['model_id']
    state = models3d.buildable(db, model_id)
    assert state is not None
    response = call(v2, f'/sets/by-number/1000-1/models/{model_id}/buildable')
    validate(response, 'get_sets_by_number_by_no_models_by_id_buildable')
    assert response.json['data'] == state


def test_rule_08_alternate_unused_pieces_take_gaps_first(ties_env, monkeypatch):
    db, model_id = ties_env['db'], ties_env['model_id']
    updated_lines = [
        (item_id, color_id, spare, 5 if (item_id, color_id) == (ties_env['box_id'], ties_env['c4']) else qty)
        for item_id, color_id, spare, qty in ties_env['base_lines']
    ]
    with closing(_writable(ties_env['pair'])) as cat:
        _set_inventory_lines(cat, ties_env['inv_id'], updated_lines)
    build_scout._SCOUTS.clear()
    _patch_alternate(monkeypatch, model_id)
    _stock_other_lines(ties_env, skip={(ties_env['box_id'], ties_env['c4'])})
    ties_env['coll'].add_stock('part', ties_env['box_id'], colour=ties_env['c4'], quantity=2)

    state = models3d.buildable(db, model_id)
    assert state['missing'] == [2]
    assert state['missing_placed'] == 1
    assert state['missing_not_placed'] == 0      # #1584: an alternate's own part list, the set's 2 unused pieces are no gap of it
    assert state['first_stuck_step'] == 0
    assert state['instances_before_stuck'] == 0


def test_rule_08_alternate_figure_line_gap(ties_env, monkeypatch):
    db, set_id, model_id = ties_env['db'], ties_env['set_id'], ties_env['model_id']
    fp = ties_env['fig_parts']
    with closing(_writable(ties_env['pair'])) as cat:
        _set_inventory_lines(
            cat,
            ties_env['fig_inv_id'],
            [
                (fp['bwt-fig-torso'], ties_env['c4'], 0, 1),
                (fp['bwt-fig-hips'], ties_env['c2'], 0, 1),
                (fp['bwt-fig-head'], ties_env['c1'], 0, 1),
            ],
        )
        inv_tables = [
            row[0]
            for row in cat.execute(
                "SELECT name FROM catalogue.sqlite_master WHERE type='table' AND name LIKE 'inventory_%'"
            ).fetchall()
        ]
        fig_table = next(t for t in inv_tables if 'fig' in t)
        cols = [
            row[1]
            for row in cat.execute(f'PRAGMA catalogue.table_xinfo("{fig_table}")').fetchall()
            if row[6] == 0 and row[1] != 'id'
        ]
        inv_col = next(col for col in cols if 'inventory' in col)
        qty_col = next(col for col in cols if 'quant' in col)
        fig_col = next(
            (col for col in cols if col in ('item_id', 'figure_id', 'minifig_id', 'fig_id')),
            next(col for col in cols if col not in (inv_col, qty_col)),
        )
        cat.execute(f'DELETE FROM catalogue.{fig_table} WHERE {inv_col}=?', (ties_env['inv_id'],))
        cat.execute(
            f'INSERT INTO catalogue.{fig_table}({inv_col}, {fig_col}, {qty_col}) VALUES(?, ?, ?)',
            (ties_env['inv_id'], ties_env['fig_id'], 2),
        )
    build_scout._SCOUTS.clear()
    monkeypatch.setattr(models3d, 'FAMILIES', FIXTURE_FAMILIES)
    _patch_alternate(monkeypatch, model_id)
    _stock_other_lines(ties_env, skip={ties_env['fig_id']})

    state = models3d.buildable(db, model_id)
    assert state['missing'] == [14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31]



def test_no_catalogue_means_not_found(ties_env, monkeypatch):
    import brickwork.store4.connect as connect
    assert models3d.buildable(ties_env['db'], ties_env['model_id']) is not None
    monkeypatch.setattr(connect, 'has_catalogue', lambda db: False)
    assert models3d.buildable(ties_env['db'], ties_env['model_id']) is None


@pytest.mark.parametrize('alternate', [False, True])
def test_stepless_model_with_heights_is_stuck_at_its_layer(ties_env, monkeypatch, alternate):
    """#1563: a model without step markers names one first stuck step through buildable() and steps(): its layer index."""
    db, model_id = ties_env['db'], ties_env['model_id']
    if alternate:
        _patch_alternate(monkeypatch, model_id)
    inst = _rewrite_stepless(db, model_id, with_heights=True)['inst']
    _stock_other_lines(ties_env, skip={(ties_env['wedge_id'], ties_env['c1'])})
    state = models3d.buildable(db, model_id)
    assert state['missing']
    layer = min(inst[pos][5] // models3d.LAYER_HEIGHT for pos in state['missing'])      # the rewritten heights start at 0
    assert layer > 0
    assert state['first_stuck_step'] == layer
    assert state['instances_before_stuck'] == sum(1 for row in inst if row[5] // models3d.LAYER_HEIGHT < layer)
    result = models3d.steps(db, model_id, state=state)
    assert result['kind'] == 'layers'
    assert result['first_stuck_step'] == layer
    stuck = model_views._stuck_summary(result)
    assert stuck['number'] == [s['step'] for s in result['steps']].index(layer) + 1


@pytest.mark.parametrize('alternate', [False, True])
def test_stepless_model_without_heights_has_no_first_stuck_step(ties_env, monkeypatch, alternate):
    """#1563: without step markers and heights there is no step to name: buildable() and steps() both say null, never step 0."""
    db, model_id = ties_env['db'], ties_env['model_id']
    if alternate:
        _patch_alternate(monkeypatch, model_id)
    _rewrite_stepless(db, model_id, with_heights=False)
    _stock_other_lines(ties_env, skip={(ties_env['wedge_id'], ties_env['c1'])})
    state = models3d.buildable(db, model_id)
    assert state['missing']
    assert state['first_stuck_step'] is None
    assert state['instances_before_stuck'] == 0
    result = models3d.steps(db, model_id, state=state)
    assert result['kind'] == 'steps'
    assert [s['step'] for s in result['steps']] == [0]
    assert result['first_stuck_step'] is None
    assert model_views._stuck_summary(result) is None


def test_1619_all_there_but_three_not_matched_is_not_complete(ties_env, monkeypatch):
    _alternate_of_boxes(ties_env, monkeypatch, need=315, have=315, untied=[('99161.dat', 4, 2), ('99162.dat', 4, 1)])
    state = models3d.buildable(ties_env['db'], ties_env['model_id'])
    assert state['complete'] is False
    assert build_scout.build_answer(state) == (False, 99)
    assert (state['parts_available'], state['missing_parts'], state['not_matched'], state['parts_total']) == (315, 0, 3, 318)
    assert state['missing'] == [] and state['missing_lines'] == 0


def test_1619_there_missing_and_not_matched_add_up_to_the_total(ties_env, monkeypatch):
    box, wedge = ties_env['box_id'], ties_env['wedge_id']
    c1, c2, c4 = ties_env['c1'], ties_env['c2'], ties_env['c4']
    others = [(box, c1), (box, c2), (wedge, c1), (wedge, c2), (wedge, c4)]
    _patch_alternate(monkeypatch, ties_env['model_id'])
    pieces_of_model(monkeypatch, ties_env['model_id'], tied=[((box, c4), 310), *((line, 1) for line in others)], untied=[('99161.dat', 4, 3)])
    ties_env['coll'].add_stock('part', box, colour=c4, quantity=278)
    state = models3d.buildable(ties_env['db'], ties_env['model_id'])
    assert (state['parts_available'], state['missing_parts'], state['not_matched']) == (278, 37, 3)
    assert state['parts_total'] == 278 + 37 + 3 == 318
    assert state['missing_lines'] == 6
    assert build_scout.build_answer(state) == (False, 87)


def test_1619_all_matched_and_there_is_complete(ties_env, monkeypatch):
    _alternate_of_boxes(ties_env, monkeypatch, need=5, have=5)
    state = models3d.buildable(ties_env['db'], ties_env['model_id'])
    assert state['complete'] is True and state['percent'] == 100
    assert state['not_matched'] == 0 and state['not_matched_lines'] == []


def test_1619_lines_are_grouped_largest_first_with_the_ldraw_number_as_name(ties_env, monkeypatch):
    _alternate_of_boxes(ties_env, monkeypatch, need=1, have=1, untied=[('99161.dat', 4, 1), ('99162.dat', 4, 1), ('99162.dat', 4, 1)])
    state = models3d.buildable(ties_env['db'], ties_env['model_id'])
    first, second = (ldraw.normalise(name)[0] for name in ('99162.dat', '99161.dat'))
    lines = state['not_matched_lines']
    assert [(line['name'], line['number'], line['quantity']) for line in lines] == [(first, first, 2), (second, second, 1)]
    assert all(line['item_id'] is None for line in lines)
    assert all(line['color_name'] and line['rgb'] and line['ink'] for line in lines)      # the colour is known also when the part is not
    assert sum(line['quantity'] for line in lines) == state['not_matched'] == 3


@pytest.mark.parametrize('left, right, pieces', [(1, 1, 1), (2, 1, 2), (1, 0, 1)])
def test_1619_a_split_pair_counts_once(ties_env, monkeypatch, left, right, pieces):
    monkeypatch.setattr(models3d, 'GROUPS', [{'members': {'2429': 1, '2430': 1}, 'whole': '73983'}])
    _alternate_of_boxes(ties_env, monkeypatch, need=1, have=1, untied=[('2429.dat', 4, left), ('2430.dat', 4, right)])
    state = models3d.buildable(ties_env['db'], ties_env['model_id'])
    assert state['not_matched'] == pieces
    assert sum(line['quantity'] for line in state['not_matched_lines']) == pieces


def test_1619_the_sets_own_model_has_nothing_not_matched(ties_env):
    state = models3d.buildable(ties_env['db'], ties_env['model_id'])
    assert state['not_matched'] == 0 and state['not_matched_lines'] == []


def test_1619_an_alternate_with_nothing_matched_has_no_answer(ties_env, monkeypatch):
    _patch_alternate(monkeypatch, ties_env['model_id'])
    pieces_of_model(monkeypatch, ties_env['model_id'], untied=[('99161.dat', 4, 3)])
    assert models3d.buildable(ties_env['db'], ties_env['model_id']) is None
