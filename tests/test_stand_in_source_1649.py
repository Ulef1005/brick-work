"""Tests for returning a stand-in to its source stock row (#1649)."""
import pytest

from brickwork.core import checker, models3d, stand_ins, workbench
from brickwork.core import undo as undoing
from tests.app4 import app4, client, coll, csrf, make_pair, pair, read, table_digest, world  # noqa: F401  (the fixtures)


def _plain(lines):
    """The stand-in rows of `for_copy` without their row ids (the ids only order the rows)."""
    return {line: [{k: v for k, v in row.items() if k != 'id'} for row in rows] for line, rows in lines.items()}


def _brick_line(coll, world, *, missing=None):
    """Return the live copy_part id for 3001 red on copy_a, optionally updating its missing count."""
    line_id = coll.db.execute(
        'SELECT id FROM main.copy_part WHERE copy_id=? AND item_id=? AND color_id=? '
        'AND copy_figure_id IS NULL AND is_spare=0 AND retired_at IS NULL',
        (world.copy_a, world.brick, world.red),
    ).fetchone()[0]
    if missing is not None:
        coll.sql('UPDATE main.copy_part SET missing=? WHERE id=?', (missing, line_id))
    return line_id


def _storage_id(coll):
    """Return a live storage id, creating a minimal row if the fixture has none."""
    row = coll.db.execute('SELECT id FROM main.storage WHERE archived_at IS NULL ORDER BY id LIMIT 1').fetchone()
    if row is not None:
        return row[0]
    info = coll.db.execute('PRAGMA main.table_info(storage)').fetchall()
    cols, vals = [], []
    stamp = workbench.stamp()
    for _cid, name, col_type, notnull, dflt_value, pk in info:
        if pk and 'INT' in (col_type or '').upper():
            continue
        if pk:
            cols.append(name)
            vals.append('00000000-0000-4000-8000-000000001649')
        elif name == 'name' or (notnull and dflt_value is None):
            cols.append(name)
            if name == 'name':
                vals.append('Drawer A')
            elif name == 'short_id':
                vals.append('D1')
            elif name.endswith('_at'):
                vals.append(stamp)
            elif 'INT' in (col_type or '').upper():
                vals.append(0)
            else:
                vals.append('x')
    placeholders = ','.join('?' for _ in cols)
    coll.sql(f'INSERT INTO main.storage({", ".join(cols)}) VALUES({placeholders})', tuple(vals))
    return coll.db.execute('SELECT id FROM main.storage WHERE archived_at IS NULL ORDER BY id DESC LIMIT 1').fetchone()[0]


def test_give_back_returns_to_the_source_row_with_its_condition_and_storage(coll, world):
    """Giving back a stand-in returns it to its live source row, keeping its condition, storage, and row count."""
    db = coll.db
    line_id = _brick_line(coll, world, missing=2)
    storage_id = _storage_id(coll)
    source_id = coll.add_stock('part', world.brick, colour=world.white, quantity=3, condition='new')
    coll.sql('UPDATE main.stock SET storage_id=? WHERE id=?', (storage_id, source_id))
    count_sql = (
        "SELECT COUNT(*) FROM main.stock "
        "WHERE kind='part' AND item_id=? AND color_id=? AND archived_at IS NULL"
    )
    rows_before = db.execute(count_sql, (world.brick, world.white)).fetchone()[0]
    workbench.take_substitute(db, world.copy_a, line_id, source_id, 2)
    assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (source_id,)).fetchone()[0] == 1
    workbench.give_back_substitute(db, world.copy_a, line_id, world.brick, world.white, 1)
    row = db.execute('SELECT id, quantity, condition, storage_id FROM main.stock WHERE id=?', (source_id,)).fetchone()
    assert tuple(row) == (source_id, 2, 'new', storage_id)
    assert db.execute(count_sql, (world.brick, world.white)).fetchone()[0] == rows_before
    assert _plain(stand_ins.for_copy(db, world.copy_a)) == {
        line_id: [{'item_id': world.brick, 'color_id': world.white, 'quantity': 1}],
    }


def test_give_back_of_a_row_taken_before_the_source_column_goes_to_loose_stock_as_used(coll, world):
    """Giving back a stand-in row with source_stock_id NULL falls back to loose used stock and removes the row."""
    db = coll.db
    line_id = _brick_line(coll, world, missing=2)
    coll.sql(
        'INSERT INTO copy_part_substitute(copy_part_id,item_id,color_id,quantity) VALUES(?,?,?,2)',
        (line_id, world.brick, world.white),
    )
    source_stock = db.execute(
        'SELECT source_stock_id FROM main.copy_part_substitute WHERE copy_part_id=? AND item_id=? AND color_id=?',
        (line_id, world.brick, world.white),
    ).fetchone()[0]
    assert source_stock is None
    loose_sql = (
        "SELECT COALESCE(SUM(quantity), 0) FROM main.stock "
        "WHERE kind='part' AND item_id=? AND color_id=? AND condition='used' AND archived_at IS NULL"
    )
    loose_before = db.execute(loose_sql, (world.brick, world.white)).fetchone()[0]
    workbench.give_back_substitute(db, world.copy_a, line_id, world.brick, world.white, 2)
    assert db.execute(loose_sql, (world.brick, world.white)).fetchone()[0] == loose_before + 2
    assert line_id not in stand_ins.for_copy(db, world.copy_a)
    assert stand_ins.count(db, world.copy_a) == 0


def test_undo_of_a_give_back_restores_the_source_row(coll, world):
    """Undoing a give_back event reverses the return to the source row and restores the stand-in quantity."""
    db = coll.db
    line_id = _brick_line(coll, world, missing=2)
    storage_id = _storage_id(coll)
    source_id = coll.add_stock('part', world.brick, colour=world.white, quantity=3, condition='new')
    coll.sql('UPDATE main.stock SET storage_id=? WHERE id=?', (storage_id, source_id))
    workbench.take_substitute(db, world.copy_a, line_id, source_id, 2)
    event_id = workbench.give_back_substitute(db, world.copy_a, line_id, world.brick, world.white, 1)
    assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (source_id,)).fetchone()[0] == 2
    assert _plain(stand_ins.for_copy(db, world.copy_a)) == {
        line_id: [{'item_id': world.brick, 'color_id': world.white, 'quantity': 1}],
    }
    undoing.undo_event(db, event_id)
    row = db.execute('SELECT quantity, condition, storage_id FROM main.stock WHERE id=?', (source_id,)).fetchone()
    assert tuple(row) == (1, 'new', storage_id)
    assert _plain(stand_ins.for_copy(db, world.copy_a)) == {
        line_id: [{'item_id': world.brick, 'color_id': world.white, 'quantity': 2}],
    }


def test_a_source_restored_from_archive_at_zero_comes_back_live(coll, world):
    """Giving back to an archived zero-quantity source with no live twin restores it live without adding a loose row."""
    db = coll.db
    line_id = _brick_line(coll, world, missing=3)
    storage_id = _storage_id(coll)
    source_id = coll.add_stock('part', world.brick, colour=world.white, quantity=3, condition='new')
    coll.sql('UPDATE main.stock SET storage_id=? WHERE id=?', (storage_id, source_id))
    count_sql = (
        "SELECT COUNT(*) FROM main.stock "
        "WHERE kind='part' AND item_id=? AND color_id=? AND archived_at IS NULL"
    )
    loose_sql = (
        "SELECT COALESCE(SUM(quantity), 0) FROM main.stock "
        "WHERE kind='part' AND item_id=? AND color_id=? AND condition='used' AND archived_at IS NULL"
    )
    rows_before = db.execute(count_sql, (world.brick, world.white)).fetchone()[0]
    used_before = db.execute(loose_sql, (world.brick, world.white)).fetchone()[0]
    workbench.take_substitute(db, world.copy_a, line_id, source_id, 3)
    coll.sql('UPDATE main.stock SET archived_at=? WHERE id=?', (workbench.stamp(), source_id))
    assert db.execute(
        "SELECT COUNT(*) FROM main.stock WHERE kind='part' AND item_id=? AND color_id=? "
        "AND condition='new' AND storage_id IS ? AND archived_at IS NULL",
        (world.brick, world.white, storage_id),
    ).fetchone()[0] == 0
    workbench.give_back_substitute(db, world.copy_a, line_id, world.brick, world.white, 3)
    row = db.execute(
        'SELECT archived_at, quantity, condition, storage_id FROM main.stock WHERE id=?',
        (source_id,),
    ).fetchone()
    assert tuple(row) == (None, 3, 'new', storage_id)
    assert db.execute(count_sql, (world.brick, world.white)).fetchone()[0] == rows_before
    assert db.execute(loose_sql, (world.brick, world.white)).fetchone()[0] == used_before
    assert line_id not in stand_ins.for_copy(db, world.copy_a)


def test_an_archived_source_with_a_live_row_for_its_key_falls_back_to_loose_stock(coll, world):
    """When an archived source at zero collides with a live row of the same key, give-back falls back to used loose stock."""
    db = coll.db
    line_id = _brick_line(coll, world, missing=3)
    storage_id = _storage_id(coll)
    source_id = coll.add_stock('part', world.brick, colour=world.white, quantity=3, condition='new')
    coll.sql('UPDATE main.stock SET storage_id=? WHERE id=?', (storage_id, source_id))
    workbench.take_substitute(db, world.copy_a, line_id, source_id, 3)
    coll.sql('UPDATE main.stock SET archived_at=? WHERE id=?', (workbench.stamp(), source_id))
    replacement_id = coll.add_stock('part', world.brick, colour=world.white, quantity=1, condition='new')
    coll.sql('UPDATE main.stock SET storage_id=? WHERE id=?', (storage_id, replacement_id))
    loose_sql = (
        "SELECT COALESCE(SUM(quantity), 0) FROM main.stock "
        "WHERE kind='part' AND item_id=? AND color_id=? AND condition='used' AND archived_at IS NULL"
    )
    used_before = db.execute(loose_sql, (world.brick, world.white)).fetchone()[0]
    workbench.give_back_substitute(db, world.copy_a, line_id, world.brick, world.white, 3)
    archived_row = db.execute('SELECT archived_at, quantity FROM main.stock WHERE id=?', (source_id,)).fetchone()
    assert archived_row['archived_at'] is not None and archived_row['quantity'] == 0
    replacement_row = db.execute('SELECT archived_at, quantity FROM main.stock WHERE id=?', (replacement_id,)).fetchone()
    assert replacement_row['archived_at'] is None and replacement_row['quantity'] == 1
    assert db.execute(loose_sql, (world.brick, world.white)).fetchone()[0] == used_before + 3
    assert line_id not in stand_ins.for_copy(db, world.copy_a)


def _other_storage_id(coll, exclude_id):
    """Return a second live storage id distinct from exclude_id, creating a minimal row if needed."""
    row = coll.db.execute(
        'SELECT id FROM main.storage WHERE archived_at IS NULL AND id!=? ORDER BY id LIMIT 1',
        (exclude_id,),
    ).fetchone()
    if row is not None:
        return row[0]
    info = coll.db.execute('PRAGMA main.table_info(storage)').fetchall()
    cols, vals = [], []
    stamp = workbench.stamp()
    for _cid, name, col_type, notnull, dflt_value, pk in info:
        if pk and 'INT' in (col_type or '').upper():
            continue
        if pk:
            cols.append(name)
            vals.append('00000000-0000-4000-8000-000000001650')
        elif name == 'name' or (notnull and dflt_value is None):
            cols.append(name)
            if name == 'name':
                vals.append('Drawer 1649 B')
            elif name == 'short_id':
                vals.append('D2')
            elif name.endswith('_at'):
                vals.append(stamp)
            elif 'INT' in (col_type or '').upper():
                vals.append(0)
            else:
                vals.append('x')
    placeholders = ','.join('?' for _ in cols)
    coll.sql(f'INSERT INTO main.storage({", ".join(cols)}) VALUES({placeholders})', tuple(vals))
    return coll.db.execute(
        'SELECT id FROM main.storage WHERE archived_at IS NULL AND id!=? ORDER BY id DESC LIMIT 1',
        (exclude_id,),
    ).fetchone()[0]


def test_two_takes_of_the_same_part_and_colour_keep_the_first_source(coll, world):
    """Two takes of the same part and colour merge onto one row keeping the first source stock row."""
    db = coll.db
    line_id = _brick_line(coll, world, missing=2)
    storage_a = _storage_id(coll)
    storage_b = _other_storage_id(coll, storage_a)
    source_a = coll.add_stock('part', world.brick, colour=world.white, quantity=3, condition='new')
    coll.sql('UPDATE main.stock SET storage_id=? WHERE id=?', (storage_a, source_a))
    source_b = coll.add_stock('part', world.brick, colour=world.white, quantity=3, condition='used')
    coll.sql('UPDATE main.stock SET storage_id=? WHERE id=?', (storage_b, source_b))
    workbench.take_substitute(db, world.copy_a, line_id, source_a, 1)
    workbench.take_substitute(db, world.copy_a, line_id, source_b, 1)
    assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (source_a,)).fetchone()[0] == 2
    assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (source_b,)).fetchone()[0] == 2
    sub_rows = db.execute(
        'SELECT item_id, color_id, quantity, source_stock_id FROM main.copy_part_substitute WHERE copy_part_id=?',
        (line_id,),
    ).fetchall()
    assert [tuple(r) for r in sub_rows] == [(world.brick, world.white, 2, source_a)]
    workbench.give_back_substitute(db, world.copy_a, line_id, world.brick, world.white, 1)
    row_a = db.execute('SELECT id, quantity, condition, storage_id FROM main.stock WHERE id=?', (source_a,)).fetchone()
    row_b = db.execute('SELECT id, quantity, condition, storage_id FROM main.stock WHERE id=?', (source_b,)).fetchone()
    assert tuple(row_a) == (source_a, 3, 'new', storage_a)
    assert tuple(row_b) == (source_b, 2, 'used', storage_b)
    assert _plain(stand_ins.for_copy(db, world.copy_a)) == {
        line_id: [{'item_id': world.brick, 'color_id': world.white, 'quantity': 1}],
    }


def test_a_sectioned_check_answer_gives_back_the_surplus_stand_ins(coll, world, monkeypatch):
    """Answering a sectioned check returns surplus stand-ins to their source row, and undo restores them."""
    db = coll.db
    line_id = _brick_line(coll, world)
    coll.sql('UPDATE main.copy_part SET quantity=5, missing=5 WHERE id=?', (line_id,))
    storage_id = _storage_id(coll)
    source_id = coll.add_stock('part', world.brick, colour=world.white, quantity=3, condition='new')
    coll.sql('UPDATE main.stock SET storage_id=? WHERE id=?', (storage_id, source_id))
    workbench.take_substitute(db, world.copy_a, line_id, source_id, 3)
    assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (source_id,)).fetchone()[0] == 0
    model_id = 1
    sections = [{'section': {'sub': 'main', 'name': 'Main model', 'label': 'Main model'},
                 'lines': {(world.brick, world.red): 5}}]
    monkeypatch.setattr(models3d, 'get', lambda _db, mid, **_kw: {'item_id': world.brick} if mid == model_id else None)
    monkeypatch.setattr(models3d, 'section_counts', lambda _db, mid: sections if mid == model_id else None)
    monkeypatch.setattr(checker, '_copy_item_id', lambda _db, cid: world.brick)
    started = checker.write(db, world.copy_a, {
        'operation': 'op-start',
        'action': 'start',
        'order': 'section',
        'model': model_id,
    })
    sid = started['session']['id']
    token = f'p:{line_id}@main'
    sections_map = started['session'].get('sections')
    assert sections_map and token in sections_map
    events_before = db.execute('SELECT COUNT(*) FROM main.event').fetchone()[0]
    checker.write(db, world.copy_a, {
        'operation': 'op-answer-1',
        'action': 'answer',
        'session': sid,
        'token': token,
        'found': 3,
    })
    assert db.execute('SELECT missing FROM main.copy_part WHERE id=?', (line_id,)).fetchone()[0] == 2
    assert db.execute(
        'SELECT COALESCE(SUM(quantity), 0) FROM main.copy_part_substitute WHERE copy_part_id=?',
        (line_id,),
    ).fetchone()[0] == 2
    row = db.execute('SELECT id, quantity, condition, storage_id FROM main.stock WHERE id=?', (source_id,)).fetchone()
    assert tuple(row) == (source_id, 1, 'new', storage_id)
    assert db.execute('SELECT COUNT(*) FROM main.event').fetchone()[0] == events_before + 1
    event_id = db.execute('SELECT id FROM main.event ORDER BY rowid DESC LIMIT 1').fetchone()[0]
    undoing.undo_event(db, event_id)
    assert db.execute('SELECT missing FROM main.copy_part WHERE id=?', (line_id,)).fetchone()[0] == 5
    assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (source_id,)).fetchone()[0] == 0
    sub_rows = db.execute(
        'SELECT item_id, color_id, quantity, source_stock_id FROM main.copy_part_substitute WHERE copy_part_id=?',
        (line_id,),
    ).fetchall()
    assert [tuple(r) for r in sub_rows] == [(world.brick, world.white, 3, source_id)]


def test_undo_of_a_save_refuses_when_a_deleted_stand_in_was_replaced_by_a_same_key_row(coll, world, monkeypatch):
    """Undoing a save raises ValueError when a deleted stand-in was replaced by a new row with the same key."""
    db = coll.db
    line_id = _brick_line(coll, world)
    coll.sql('UPDATE main.copy_part SET quantity=5, missing=5 WHERE id=?', (line_id,))
    second_colour = db.execute(
        'SELECT id FROM main.color WHERE id!=? AND id!=? ORDER BY id LIMIT 1',
        (world.red, world.white),
    ).fetchone()[0]
    storage_a = _storage_id(coll)
    storage_b = _other_storage_id(coll, storage_a)
    white_source = coll.add_stock('part', world.brick, colour=world.white, quantity=1, condition='new')
    coll.sql('UPDATE main.stock SET storage_id=? WHERE id=?', (storage_a, white_source))
    second_source_a = coll.add_stock('part', world.brick, colour=second_colour, quantity=1, condition='new')
    coll.sql('UPDATE main.stock SET storage_id=? WHERE id=?', (storage_a, second_source_a))
    second_source_b = coll.add_stock('part', world.brick, colour=second_colour, quantity=1, condition='used')
    coll.sql('UPDATE main.stock SET storage_id=? WHERE id=?', (storage_b, second_source_b))
    workbench.take_substitute(db, world.copy_a, line_id, white_source, 1)
    workbench.take_substitute(db, world.copy_a, line_id, second_source_a, 1)
    old_id = db.execute(
        'SELECT id FROM main.copy_part_substitute WHERE copy_part_id=? AND item_id=? AND color_id=?',
        (line_id, world.brick, second_colour),
    ).fetchone()[0]
    model_id = 1
    sections = [{'section': {'sub': 'main', 'name': 'Main model', 'label': 'Main model'},
                 'lines': {(world.brick, world.red): 5}}]
    monkeypatch.setattr(models3d, 'get', lambda _db, mid, **_kw: {'item_id': world.brick} if mid == model_id else None)
    monkeypatch.setattr(models3d, 'section_counts', lambda _db, mid: sections if mid == model_id else None)
    monkeypatch.setattr(checker, '_copy_item_id', lambda _db, cid: world.brick)
    started = checker.write(db, world.copy_a, {
        'operation': 'op-start',
        'action': 'start',
        'order': 'section',
        'model': model_id,
    })
    sid = started['session']['id']
    token = f'p:{line_id}@main'
    assert started['session'].get('sections') and token in started['session']['sections']
    checker.write(db, world.copy_a, {
        'operation': 'op-answer-1',
        'action': 'answer',
        'session': sid,
        'token': token,
        'found': 4,
    })
    assert db.execute('SELECT missing FROM main.copy_part WHERE id=?', (line_id,)).fetchone()[0] == 1
    remaining = db.execute(
        'SELECT color_id, quantity FROM main.copy_part_substitute WHERE copy_part_id=? ORDER BY id',
        (line_id,),
    ).fetchall()
    assert [tuple(r) for r in remaining] == [(world.white, 1)]
    assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (second_source_a,)).fetchone()[0] == 1
    save_event_id = db.execute(
        "SELECT id FROM main.event WHERE entity_kind='part_check' AND entity_id=? AND field='save' "
        'ORDER BY id DESC LIMIT 1',
        (checker.entity_id(world.copy_a),),
    ).fetchone()[0]
    workbench.give_back_substitute(db, world.copy_a, line_id, world.brick, world.white, 1)
    workbench.take_substitute(db, world.copy_a, line_id, second_source_b, 1)
    new_id = db.execute(
        'SELECT id FROM main.copy_part_substitute WHERE copy_part_id=? AND item_id=? AND color_id=?',
        (line_id, world.brick, second_colour),
    ).fetchone()[0]
    assert new_id != old_id
    with pytest.raises(ValueError):
        undoing.undo_event(db, save_event_id)


def test_give_back_with_a_source_id_that_points_to_no_row_falls_back_to_used_loose_stock(coll, world):
    """Giving back a stand-in whose source_stock_id matches no stock row falls back to used loose stock."""
    db = coll.db
    line_id = _brick_line(coll, world, missing=2)
    source_id = coll.add_stock('part', world.brick, colour=world.white, quantity=3, condition='new')
    workbench.take_substitute(db, world.copy_a, line_id, source_id, 2)
    assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (source_id,)).fetchone()[0] == 1
    # source_stock_id references stock(id); turn foreign key checks off around the UPDATE and restore them afterwards.
    db.execute('PRAGMA foreign_keys=OFF')
    try:
        coll.sql(
            'UPDATE main.copy_part_substitute SET source_stock_id=? WHERE copy_part_id=?',
            ('no-such-stock-1649', line_id),
        )
    finally:
        db.execute('PRAGMA foreign_keys=ON')
    loose_sql = (
        "SELECT COALESCE(SUM(quantity), 0) FROM main.stock "
        "WHERE kind='part' AND item_id=? AND color_id=? AND condition='used' AND archived_at IS NULL"
    )
    used_before = db.execute(loose_sql, (world.brick, world.white)).fetchone()[0]
    workbench.give_back_substitute(db, world.copy_a, line_id, world.brick, world.white, 2)
    assert db.execute(loose_sql, (world.brick, world.white)).fetchone()[0] == used_before + 2
    assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (source_id,)).fetchone()[0] == 1
    assert line_id not in stand_ins.for_copy(db, world.copy_a)
    assert stand_ins.count(db, world.copy_a) == 0


def test_an_archived_source_with_stock_left_is_not_revived_and_the_give_back_goes_to_loose_stock(coll, world):
    """Giving back when the archived source still has stock leaves it archived and adds used loose stock."""
    db = coll.db
    line_id = _brick_line(coll, world, missing=2)
    storage_id = _storage_id(coll)
    source_id = coll.add_stock('part', world.brick, colour=world.white, quantity=3, condition='new')
    coll.sql('UPDATE main.stock SET storage_id=? WHERE id=?', (storage_id, source_id))
    workbench.take_substitute(db, world.copy_a, line_id, source_id, 2)
    assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (source_id,)).fetchone()[0] == 1
    coll.sql('UPDATE main.stock SET archived_at=? WHERE id=?', (workbench.stamp(), source_id))
    loose_sql = (
        "SELECT COALESCE(SUM(quantity), 0) FROM main.stock "
        "WHERE kind='part' AND item_id=? AND color_id=? AND condition='used' AND archived_at IS NULL"
    )
    used_before = db.execute(loose_sql, (world.brick, world.white)).fetchone()[0]
    workbench.give_back_substitute(db, world.copy_a, line_id, world.brick, world.white, 2)
    source_row = db.execute('SELECT archived_at, quantity FROM main.stock WHERE id=?', (source_id,)).fetchone()
    assert source_row['archived_at'] is not None and source_row['quantity'] == 1
    assert db.execute(
        'SELECT COUNT(*) FROM main.stock WHERE id=? AND archived_at IS NULL',
        (source_id,),
    ).fetchone()[0] == 0
    assert db.execute(loose_sql, (world.brick, world.white)).fetchone()[0] == used_before + 2
    assert line_id not in stand_ins.for_copy(db, world.copy_a)
