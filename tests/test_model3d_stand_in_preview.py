"""Tests for the stand-in preview positions of the Missing parts tab (#1560 slice 3, part A)."""
from contextlib import closing
import html
import json
import re

from brickwork.core import models3d, workbench
from brickwork.core.connect import connect
from brickwork.web import model_views
from tests.app4 import app4, client, coll, pair, world  # noqa: F401
from tests.model3d_helpers import add_model
from tests.web_fixtures import logged_in

POSITIONS = 3


def _brick_line(coll, world, *, missing=None):
    line_id = coll.db.execute(
        'SELECT id FROM main.copy_part WHERE copy_id=? AND item_id=? AND color_id=? '
        'AND copy_figure_id IS NULL AND is_spare=0 AND retired_at IS NULL',
        (world.copy_a, world.brick, world.red),
    ).fetchone()[0]
    if missing is not None:
        coll.sql('UPDATE main.copy_part SET missing=? WHERE id=?', (missing, line_id))
    return line_id


def _setup_model(pair, tmp_path, world, monkeypatch, count=POSITIONS):
    with closing(connect(pair)) as db, db:
        add_model(db, world.keep, state='ready', tmp_path=tmp_path)
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: [(world.brick, world.red)] * count)
    monkeypatch.setattr(models3d, 'sidecar', lambda db, model_id: {'inst': [[0, 0, i, 0] for i in range(count)], 'parts': []})
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])


def _model_id(coll, world):
    return coll.db.execute('SELECT id FROM set_model WHERE item_id=?', (world.keep,)).fetchone()[0]


def _taken_at(db, world, model_id, item_id, color_id):
    state = models3d.copy_state(db, world.copy_a, model_id)
    for entry in state['substituted']:
        if entry['item_id'] == item_id and entry['color_id'] == color_id:
            return entry['at']
    return []


def _check_take(coll, world, model_id, line_id, stock_id, item_id, color_id, amount):
    """Preview, take, compare with the take's own mapping, then undo so the next call starts from the same state."""
    preview = models3d.stand_in_preview(coll.db, world.copy_a, model_id, line_id, item_id, color_id, amount)
    event_id = workbench.take_substitute(coll.db, world.copy_a, line_id, stock_id, amount)
    taken = _taken_at(coll.db, world, model_id, item_id, color_id)
    workbench.undo(coll.db, event_id)
    assert preview == taken
    return preview


def test_preview_equals_the_take_for_every_amount(pair, coll, world, tmp_path, monkeypatch):
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=POSITIONS)
    stock_id = coll.add_stock('part', world.brick, colour=world.white, quantity=POSITIONS, condition='used')
    model_id = _model_id(coll, world)
    for amount in range(1, POSITIONS + 1):
        preview = _check_take(coll, world, model_id, line_id, stock_id, world.brick, world.white, amount)
        assert len(preview) == amount


def test_preview_with_an_existing_stand_in_of_the_same_colour(pair, coll, world, tmp_path, monkeypatch):
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=POSITIONS)
    stock_id = coll.add_stock('part', world.brick, colour=world.white, quantity=POSITIONS, condition='used')
    model_id = _model_id(coll, world)
    workbench.take_substitute(coll.db, world.copy_a, line_id, stock_id, 1)
    for amount in range(1, POSITIONS):
        preview = _check_take(coll, world, model_id, line_id, stock_id, world.brick, world.white, amount)
        assert preview == list(range(amount + 1))


def test_preview_with_an_existing_stand_in_of_another_colour(pair, coll, world, tmp_path, monkeypatch):
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=POSITIONS)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=1, condition='used')
    other = coll.db.execute(
        'SELECT id FROM main.color WHERE id NOT IN (?, ?) ORDER BY id LIMIT 1', (world.red, world.white),
    ).fetchone()[0]
    other_stock = coll.add_stock('part', world.brick, colour=other, quantity=POSITIONS, condition='used')
    model_id = _model_id(coll, world)
    workbench.take_substitute(coll.db, world.copy_a, line_id, white_stock, 1)
    for amount in range(1, POSITIONS):
        preview = _check_take(coll, world, model_id, line_id, other_stock, world.brick, other, amount)
        assert preview == list(range(1, amount + 1))


def test_preview_is_empty_when_nothing_applies(pair, coll, world, tmp_path, monkeypatch):
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=POSITIONS)
    model_id = _model_id(coll, world)
    args = (world.brick, world.white, 1)
    assert models3d.stand_in_preview(coll.db, world.copy_a, model_id, line_id, world.brick, world.white, 0) == []
    assert models3d.stand_in_preview(coll.db, 'nope', model_id, line_id, *args) == []
    assert models3d.stand_in_preview(coll.db, world.copy_a, model_id + 1000, line_id, *args) == []
    assert models3d.stand_in_preview(coll.db, world.copy_a, model_id, line_id + 100000, *args) == []


def _preview_attr(body):
    match = re.search(r"data-bm-preview-alt='([^']*)'", body)
    assert match
    return json.loads(html.unescape(match.group(1)))


def test_offer_carries_the_preview_data(app4, pair, coll, world, tmp_path, monkeypatch):
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=2)
    coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    model_id = _model_id(coll, world)
    expected = models3d.stand_in_preview(coll.db, world.copy_a, model_id, line_id, world.brick, world.white, 1)
    assert len(expected) == 1

    body = logged_in(app4).get(
        f'/collection/item/{world.keep}/3d?tab=missing&copy={world.copy_a}&stand_in={line_id}',
    ).get_data(as_text=True)
    assert 'data-bm-preview-alt=' in body
    assert 'data-bm-preview-toggle' in body
    data = _preview_attr(body)
    assert data['positions'] == expected
    assert data['count'] == 1


def test_no_preview_without_an_alternative(app4, pair, coll, world, tmp_path, monkeypatch):
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=2)
    body = logged_in(app4).get(
        f'/collection/item/{world.keep}/3d?tab=missing&copy={world.copy_a}&stand_in={line_id}',
    ).get_data(as_text=True)
    assert 'data-bm-preview-alt' not in body
    assert 'data-bm-preview-toggle' not in body


def test_read_only_has_no_toggle_and_no_take_form(app4, pair, coll, world, tmp_path, monkeypatch):
    _setup_model(pair, tmp_path, world, monkeypatch)
    line_id = _brick_line(coll, world, missing=2)
    coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    monkeypatch.setattr(model_views, 'read_only', True)
    body = logged_in(app4).get(
        f'/collection/item/{world.keep}/3d?tab=missing&copy={world.copy_a}&stand_in={line_id}',
    ).get_data(as_text=True)
    assert 'data-bm-preview-toggle' not in body
    assert 'Take 1' not in body
    assert '/stand-in/take' not in body
