"""Tests for the Missing parts tab of the full 3D view (#1102 slice 1)."""
from contextlib import closing
import html
import re

from brickwork.core import checker, models3d, workbench
from brickwork.core.connect import connect
from tests.app4 import app4, client, pair, world, coll  # noqa: F401
from tests.model3d_helpers import add_model
from tests.web_fixtures import logged_in

_SYNTHETIC_SIDECAR = {
    'subs': ['main', 'main > tower.ldr', 'main > tower.ldr > roof.ldr'],
    'inst': [[0, 1, 1, 0, 0], [1, 4, 2, 1, 1], [2, 4, 3, 2, 2]],
    'parts': ['3001.dat', '3002.dat', '3003.dat'],
    'places': [0, 1, 2],
}


def _seed_item(db, name='model3d-missing-tab-set'):
    item_id = db.execute("SELECT coalesce(max(id), 999999999) + 1 FROM item WHERE id>=1000000000").fetchone()[0]
    db.execute(
        "INSERT INTO item(id,origin,kind,kind_source,name,born_provider,born_namespace,born_key,created_at,updated_at) "
        "VALUES(?,'local','set','bricklink',?,'bricklink','S',?,'a','a')",
        (item_id, name, f'{name}-{item_id}'),
    )
    return item_id


def _stub_detail(monkeypatch, consists, *, item_no='1000-1', name='Missing Tab Set'):
    monkeypatch.setattr(
        'brickwork.core.collection.detail',
        lambda db, item_id, copy_id=None: {
            'item_id': item_id,
            'item_type': 'S',
            'wish': False,
            'item_no': item_no,
            'name': name,
            'selected': {'entity': 'copy', 'id': copy_id, 'completeness': None} if copy_id else None,
            'consists': consists,
        },
    )


def test_missing_tab_lists_only_lines_with_missing_gt_zero(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    _stub_detail(monkeypatch, [
        {'item_id': 101, 'color_id': 4, 'name': 'Brick 2x4', 'item_no': '3001', 'color_name': 'Red', 'missing': 2, 'quantity': 5, 'spare': False, 'minifig_no': None},
        {'item_id': 102, 'color_id': 1, 'name': 'Plate 1x2', 'item_no': '3023', 'color_name': 'Blue', 'missing': 0, 'quantity': 4, 'spare': False, 'minifig_no': None},
        {'item_id': 103, 'color_id': 2, 'name': 'Tile 1x1', 'item_no': '3070', 'color_name': 'Green', 'missing': None, 'quantity': 3, 'spare': False, 'minifig_no': None},
        {'item_id': 104, 'color_id': None, 'name': 'Hero Fig', 'item_no': 'fig-1', 'missing': 1, 'quantity': 1, 'spare': False, 'minifig_no': 'fig-1'},
    ])
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(101, 4), (102, 1), (104, None, 0)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])

    resp = logged_in(app4).get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert len(re.findall(r'class="bm-gap-line"', body)) == 2
    assert 'data-bm-line="101-4"' in body
    assert 'Brick 2x4' in body
    assert 'Red' in body
    assert '2 of 5 missing' in body
    assert 'data-bm-line="104-none"' in body
    assert 'Hero Fig' in body
    assert '1 of 1 missing' in body
    assert 'Plate 1x2' not in body
    assert 'Tile 1x1' not in body


def test_missing_tab_carries_all_instance_positions(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    _stub_detail(monkeypatch, [
        {'item_id': 101, 'color_id': 4, 'name': 'Brick 2x4', 'item_no': '3001', 'missing': 1, 'quantity': 3, 'spare': False, 'minifig_no': None},
        {'item_id': 104, 'color_id': None, 'name': 'Hero Fig', 'item_no': 'fig-1', 'missing': 1, 'quantity': 2, 'spare': False, 'minifig_no': 'fig-1'},
    ])
    monkeypatch.setattr(
        models3d,
        'placements',
        lambda db, model_id: [
            (101, 4),
            (999, 1),
            (101, 4, 'with'),
            (104, None, 0),
            (101, 4),
            (104, None, 1),
        ],
    )
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])

    resp = logged_in(app4).get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert "data-instances='[0, 2, 4]'" in body
    assert "data-instances='[3, 5]'" in body
    assert 'data-bm-gaps="[0, 2, 3, 4, 5]"' in body
    assert 'data-bm-shown' not in body


def test_missing_tab_unplaced_lines_listed_separately(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    _stub_detail(monkeypatch, [
        {'item_id': 101, 'color_id': 4, 'name': 'Brick 2x4', 'item_no': '3001', 'missing': 1, 'quantity': 2, 'spare': False, 'minifig_no': None},
        {'item_id': 201, 'color_id': 1, 'name': 'Sticker Sheet', 'item_no': 'stk-1', 'missing': 1, 'quantity': 1, 'spare': False, 'minifig_no': None},
        {'item_id': 202, 'color_id': 2, 'name': 'Mystery Part', 'item_no': 'mys-1', 'missing': 1, 'quantity': 1, 'spare': False, 'minifig_no': None},
    ])
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(101, 4)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [(201, 1, 'other')])
    monkeypatch.setattr('brickwork.store4.ldraw.has_rows', lambda db, *args: True)      # a catalogue with LDraw numbers

    resp = logged_in(app4).get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert len(re.findall(r'class="bm-gap-line"', body)) == 1
    assert 'data-bm-line="101-4"' in body
    assert 'data-bm-line="201-1"' not in body
    assert 'data-bm-line="202-2"' not in body
    assert 'Not in the model: 2 lines' in body
    assert 'Sticker Sheet' in body
    assert 'The model uses another part' in body
    assert 'Mystery Part' in body


def test_missing_tab_complete_copy_shows_nothing_missing_and_whole_model(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    _stub_detail(monkeypatch, [
        {'item_id': 101, 'color_id': 4, 'name': 'Brick 2x4', 'item_no': '3001', 'missing': 0, 'quantity': 2, 'spare': False, 'minifig_no': None},
        {'item_id': 102, 'color_id': 1, 'name': 'Plate 1x2', 'item_no': '3023', 'missing': None, 'quantity': 1, 'spare': False, 'minifig_no': None},
    ])
    monkeypatch.setattr(models3d, 'sidecar', lambda db, model_id: _SYNTHETIC_SIDECAR)
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(101, 4), (102, 1)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])
    monkeypatch.setattr('brickwork.store4.ldraw.has_rows', lambda db, *args: True)

    resp = logged_in(app4).get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1&sub=2')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert 'Nothing missing' in body
    assert 'bm-gap-line' not in body
    assert 'data-bm-gaps' not in body
    assert 'data-bm-shown="[2]"' in body   # the chosen sub-model carries to this tab
    assert 'name="tab" value="missing"' in body   # and the picker stays on the tab
    assert 'Not in the model' not in body


def test_missing_tab_not_offered_without_copy_and_falls_back_to_model(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    monkeypatch.setattr(models3d, 'sidecar', lambda db, model_id: _SYNTHETIC_SIDECAR)
    resp = logged_in(app4).get(f'/collection/item/{item_id}/3d?sub=2&tab=missing')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert 'Not built yet.' not in body
    assert 'bm-missing-panel' not in body
    assert 'data-bm-shown="[2]"' in body

    nav_match = re.search(r'<nav class="bm-full-tabs"[^>]*>(.*?)</nav>', body, re.DOTALL)
    assert nav_match is not None
    assert 'Missing parts' not in nav_match.group(1)
    hrefs = [html.unescape(h) for h in re.findall(r'href="([^"]+)"', nav_match.group(1))]
    assert len(hrefs) == 2


def test_missing_tab_never_lists_spare_lines(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    _stub_detail(monkeypatch, [
        {'item_id': 101, 'color_id': 4, 'name': 'Normal Brick', 'item_no': '3001', 'missing': 1, 'quantity': 2, 'spare': False, 'minifig_no': None},
        {'item_id': 301, 'color_id': 4, 'name': 'Spare Placed', 'item_no': '3001', 'missing': 1, 'quantity': 1, 'spare': True, 'minifig_no': None},
        {'item_id': 302, 'color_id': 1, 'name': 'Spare Unplaced', 'item_no': '3023', 'missing': 1, 'quantity': 1, 'spare': True, 'minifig_no': None},
    ])
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(101, 4), (301, 4)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [(302, 1, 'spare')])

    resp = logged_in(app4).get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert 'Normal Brick' in body
    assert 'Spare Placed' not in body
    assert 'Spare Unplaced' not in body
    assert 'Not in the model' not in body


def test_missing_tab_renders_colour_choice_before_note(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    _stub_detail(monkeypatch, [
        {'item_id': 101, 'color_id': 4, 'name': 'Brick 2x4', 'item_no': '3001', 'color_name': 'Red', 'missing': 2, 'quantity': 5, 'spare': False, 'minifig_no': None},
        {'item_id': 102, 'color_id': 1, 'name': 'Plate 1x2', 'item_no': '3023', 'color_name': 'Blue', 'missing': 0, 'quantity': 4, 'spare': False, 'minifig_no': None},
        {'item_id': 103, 'color_id': 2, 'name': 'Tile 1x1', 'item_no': '3070', 'color_name': 'Green', 'missing': None, 'quantity': 3, 'spare': False, 'minifig_no': None},
        {'item_id': 104, 'color_id': None, 'name': 'Hero Fig', 'item_no': 'fig-1', 'missing': 1, 'quantity': 1, 'spare': False, 'minifig_no': 'fig-1'},
    ])
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(101, 4), (102, 1), (104, None, 0)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])

    resp = logged_in(app4).get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert body.count('data-bm-colour-choice') == 1
    assert len(re.findall(r'data-bm-colour-option\b', body)) == 4
    assert re.findall(r'data-bm-colour="([^"]+)"', body) == ['part', 'orange', 'blue', 'pink']
    assert body.count('role="radio"') == 4
    assert 'aria-label="Colour of the missing pieces"' in body
    assert 'Missing shown in' in body

    panel_start = body.index('class="bm-missing-panel"')
    panel_html = body[panel_start:]
    assert panel_html.index('data-bm-colour-choice') < panel_html.index('class="bm-note"')
    assert panel_html.count('class="bm-share-btn"') == 1
    assert 'data-share-card="/api/v2/copies/c1/share-card"' in panel_html


def test_missing_tab_hides_colour_choice_without_gap_lines(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    _stub_detail(monkeypatch, [
        {'item_id': 101, 'color_id': 4, 'name': 'Brick 2x4', 'item_no': '3001', 'missing': 0, 'quantity': 2, 'spare': False, 'minifig_no': None},
        {'item_id': 102, 'color_id': 1, 'name': 'Plate 1x2', 'item_no': '3023', 'missing': None, 'quantity': 1, 'spare': False, 'minifig_no': None},
    ])
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(101, 4), (102, 1)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])
    monkeypatch.setattr('brickwork.store4.ldraw.has_rows', lambda db, *args: True)

    resp = logged_in(app4).get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert 'Nothing missing' in body
    assert 'data-bm-colour-choice' not in body


def test_full_view_carries_set_id_attribute(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    resp = logged_in(app4).get(f'/collection/item/{item_id}/3d')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    match = re.search(r'<div[^>]*class="bm-full-view"[^>]*>', body)
    assert match is not None
    assert f'data-bm-set-id="{item_id}"' in match.group(0)


def _brick_line(coll, world, *, missing=None):
    line_id = coll.db.execute(
        'SELECT id FROM main.copy_part WHERE copy_id=? AND item_id=? AND color_id=? '
        'AND copy_figure_id IS NULL AND is_spare=0 AND retired_at IS NULL',
        (world.copy_a, world.brick, world.red),
    ).fetchone()[0]
    if missing is not None:
        coll.sql('UPDATE main.copy_part SET missing=? WHERE id=?', (missing, line_id))
    return line_id


def test_missing_tab_shows_stand_in_count_on_missing_row(app4, pair, coll, world, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        add_model(db, world.keep, state='ready', tmp_path=tmp_path)

    line_id = _brick_line(coll, world, missing=2)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    workbench.take_substitute(coll.db, world.copy_a, line_id, white_stock, 1)
    coll.db.commit()
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(world.brick, world.red)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])

    resp = logged_in(app4).get(f'/collection/item/{world.keep}/3d?tab=missing&copy={world.copy_a}')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert '2 of 4 missing, 1 of them a stand-in' in body
    assert 'Stand-ins no longer needed' not in body

    workbench.take_substitute(coll.db, world.copy_a, line_id, white_stock, 1)
    coll.db.commit()
    body = logged_in(app4).get(f'/collection/item/{world.keep}/3d?tab=missing&copy={world.copy_a}').get_data(as_text=True)
    assert '2 of 4 missing, 2 of them stand-ins' in body
    assert 'Stand-ins no longer needed' not in body


def test_missing_tab_shows_stand_ins_no_longer_needed_when_missing_is_zero(app4, pair, coll, world, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        add_model(db, world.keep, state='ready', tmp_path=tmp_path)

    line_id = _brick_line(coll, world, missing=2)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    workbench.take_substitute(coll.db, world.copy_a, line_id, white_stock, 1)
    coll.db.execute('UPDATE main.copy_part SET missing=0 WHERE id=?', (line_id,))
    coll.db.commit()
    line_name =coll.db.execute('SELECT name FROM main.item WHERE id=?', (world.brick,)).fetchone()[0]
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(world.brick, world.red)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])

    resp = logged_in(app4).get(f'/collection/item/{world.keep}/3d?tab=missing&copy={world.copy_a}')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert 'Stand-ins no longer needed · 1 line' in body
    assert line_name in body
    assert '0 missing' in body
    assert 'bm-gap-line' not in body
    assert 'Nothing missing' not in body          # review of #1560: the tab does not say both
    assert 'None missing' not in body


def test_missing_tab_without_stand_ins_renders_as_before(app4, pair, coll, world, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        add_model(db, world.keep, state='ready', tmp_path=tmp_path)

    _brick_line(coll, world, missing=2)
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(world.brick, world.red)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])

    resp = logged_in(app4).get(f'/collection/item/{world.keep}/3d?tab=missing&copy={world.copy_a}')
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert 'Stand-ins no longer needed' not in body
    assert 'Stand-ins' not in body
    assert 'bm-stands' not in body
    assert '2 of 4 missing' in body
