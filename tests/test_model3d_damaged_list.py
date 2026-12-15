"""Tests for the Damaged group and Missing / Damaged / Both switch in the full 3D view (#1483 slice 1)."""
from contextlib import closing
import re

from brickwork.core import models3d
from brickwork.core.connect import connect
from tests.app4 import app4, client, pair, world, coll  # noqa: F401
from tests.model3d_helpers import add_model
from tests.web_fixtures import logged_in


def _seed_item(db, name='model3d-damaged-list-set'):
    item_id = db.execute("SELECT coalesce(max(id), 999999999) + 1 FROM item WHERE id>=1000000000").fetchone()[0]
    db.execute(
        "INSERT INTO item(id,origin,kind,kind_source,name,born_provider,born_namespace,born_key,created_at,updated_at) "
        "VALUES(?,'local','set','bricklink',?,'bricklink','S',?,'a','a')",
        (item_id, name, f'{name}-{item_id}'),
    )
    return item_id


def _stub_detail(monkeypatch, consists, *, item_no='1000-1', name='Damaged List Set'):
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


def test_damaged_list_missing_only(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    _stub_detail(monkeypatch, [
        {'item_id': 101, 'color_id': 4, 'name': 'Brick 2x4', 'item_no': '3001', 'missing': 2, 'damaged': 0, 'quantity': 5, 'spare': False, 'minifig_no': None},
    ])
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(101, 4)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])

    resp = logged_in(app4).get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1')
    body = resp.get_data(as_text=True)
    panel = body[body.index('class="bm-missing-panel"'):]

    assert resp.status_code == 200
    assert len(re.findall(r'class="bm-gap-line"', body)) == 1
    assert 'bm-full-seg' not in panel
    assert 'data-bm-kind="damaged"' not in body
    assert 'Missing · 1 line' in body


def test_damaged_list_damaged_only(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    _stub_detail(monkeypatch, [
        {'item_id': 101, 'color_id': 4, 'name': 'Brick 2x4', 'item_no': '3001', 'missing': 0, 'damaged': 1, 'quantity': 9, 'spare': False, 'minifig_no': None},
    ])
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(101, 4)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])

    resp = logged_in(app4).get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1')
    body = resp.get_data(as_text=True)
    panel = body[body.index('class="bm-missing-panel"'):]

    assert resp.status_code == 200
    assert 'Damaged · 1 line' in body
    assert '1 of 9 damaged' in body
    assert 'data-bm-kind="damaged"' in body
    assert 'bm-full-seg' not in panel


def test_damaged_list_both_groups_and_switch(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    _stub_detail(monkeypatch, [
        {'item_id': 101, 'color_id': 4, 'name': 'Brick 2x4', 'item_no': '3001', 'missing': 2, 'damaged': 0, 'quantity': 16, 'spare': False, 'minifig_no': None},
        {'item_id': 102, 'color_id': 1, 'name': 'Plate 1x2', 'item_no': '3023', 'missing': 0, 'damaged': 1, 'quantity': 9, 'spare': False, 'minifig_no': None},
    ])
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(101, 4), (102, 1)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])

    resp = logged_in(app4).get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1')
    body = resp.get_data(as_text=True)
    panel = body[body.index('class="bm-missing-panel"'):]

    assert resp.status_code == 200
    assert 'bm-full-seg' in panel
    assert 'show=missing' in panel
    assert 'show=damaged' in panel
    assert 'show=both' in panel
    assert 'Missing in this copy · 1 line' in body
    assert 'Damaged in this copy · 1 line' in body
    assert '2 of 16 missing' in body
    assert '1 of 9 damaged' in body


def test_damaged_list_show_filter_and_bogus(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    _stub_detail(monkeypatch, [
        {'item_id': 101, 'color_id': 4, 'name': 'Brick 2x4', 'item_no': '3001', 'missing': 2, 'damaged': 0, 'quantity': 16, 'spare': False, 'minifig_no': None},
        {'item_id': 102, 'color_id': 1, 'name': 'Plate 1x2', 'item_no': '3023', 'missing': 0, 'damaged': 1, 'quantity': 9, 'spare': False, 'minifig_no': None},
    ])
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(101, 4), (102, 1)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])
    client_logged = logged_in(app4)

    damaged_body = client_logged.get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1&show=damaged').get_data(as_text=True)
    assert 'data-bm-kind="damaged"' in damaged_body
    assert 'data-bm-kind="missing"' not in damaged_body

    missing_body = client_logged.get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1&show=missing').get_data(as_text=True)
    assert 'data-bm-kind="missing"' in missing_body
    assert 'data-bm-kind="damaged"' not in missing_body

    bogus_body = client_logged.get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1&show=bogus').get_data(as_text=True)
    assert 'data-bm-kind="missing"' in bogus_body
    assert 'data-bm-kind="damaged"' in bogus_body


def test_damaged_list_carries_placements_and_stage_attribute(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    _stub_detail(monkeypatch, [
        {'item_id': 101, 'color_id': 4, 'name': 'Brick 2x4', 'item_no': '3001', 'missing': 0, 'damaged': 1, 'quantity': 4, 'spare': False, 'minifig_no': None},
    ])
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(101, 4), (999, 1), (101, 4)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])

    body = logged_in(app4).get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1').get_data(as_text=True)

    assert "data-instances='[0, 2]'" in body
    assert 'data-bm-line="101-4-damaged"' in body
    assert 'data-bm-damaged="[0, 2]"' in body


def test_damaged_list_skips_spare_lines(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    _stub_detail(monkeypatch, [
        {'item_id': 101, 'color_id': 4, 'name': 'Brick 2x4', 'item_no': '3001', 'missing': 1, 'damaged': 0, 'quantity': 2, 'spare': False, 'minifig_no': None},
        {'item_id': 102, 'color_id': 1, 'name': 'Spare Plate', 'item_no': '3023', 'missing': 0, 'damaged': 1, 'quantity': 1, 'spare': True, 'minifig_no': None},
    ])
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(101, 4), (102, 1)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])

    body = logged_in(app4).get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1').get_data(as_text=True)

    assert 'data-bm-kind="damaged"' not in body
    assert 'Spare Plate' not in body


def test_damaged_list_unplaced_damaged_line(app4, pair, tmp_path, monkeypatch):
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    _stub_detail(monkeypatch, [
        {'item_id': 201, 'color_id': 1, 'name': 'Sticker Sheet', 'item_no': 'stk-1', 'missing': 0, 'damaged': 1, 'quantity': 1, 'spare': False, 'minifig_no': None},
    ])
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [(201, 1, 'other')])
    monkeypatch.setattr('brickwork.store4.ldraw.has_rows', lambda db, *args: True)

    body = logged_in(app4).get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1').get_data(as_text=True)

    assert 'Not in the model: 1 line' in body
    assert '1 of 1 damaged' in body
    assert 'data-bm-gap-line' not in body


def test_a_stale_show_does_not_hide_a_single_kind_list(app4, pair, tmp_path, monkeypatch):
    """A copy with one kind only has no switch, so ?show= of the other kind must not empty the list (review of #1483)."""
    with closing(connect(pair)) as db, db:
        item_id = _seed_item(db)
        add_model(db, item_id, state='ready', tmp_path=tmp_path)

    _stub_detail(monkeypatch, [
        {'item_id': 101, 'color_id': 4, 'name': 'Brick 2x4', 'item_no': '3001', 'missing': 2, 'damaged': 0, 'quantity': 5, 'spare': False, 'minifig_no': None},
    ])
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(101, 4)])
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])
    body = logged_in(app4).get(f'/collection/item/{item_id}/3d?tab=missing&copy=c1&show=damaged').get_data(as_text=True)
    assert len(re.findall(r'class="bm-gap-line"', body)) == 1
    assert 'Nothing damaged' not in body
    assert 'show=damaged' not in body
