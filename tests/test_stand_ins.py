"""Schema and upgrade tests for copy_part_substitute (#1508)."""
from contextlib import closing
import json
import re
import sqlite3

import pytest

from brickwork.core import checker, own_export, own_import, set_scoring, stand_ins, workbench
from brickwork.core import undo as undoing
from brickwork.core.connect import connect as open_collection
from brickwork.core.errors import StaleMatch
from brickwork.store4 import merge as moves
from brickwork.store4.connect import HERE, SCHEMA_VERSION, connect
from brickwork.store4.errors import MergeRefused


def _plain(lines):
    """The stand-in rows of `for_copy` without their row ids (the ids only order the rows)."""
    return {line: [{k: v for k, v in row.items() if k != 'id'} for row in rows] for line, rows in lines.items()}
from tests.app4 import app4, client, coll, csrf, make_pair, pair, read, table_digest, world  # noqa: F401  (the fixtures)
from tests.test_own_import import _edit_jsonl, _repack


def test_49_upgrade_adds_copy_part_substitute_matching_fresh_schema(tmp_path):
    """Upgrading from the released 4.9 schema adds copy_part_substitute matching a fresh database."""
    old = tmp_path / 'v49.db'
    sql_49 = re.sub(r'-- 3D set models[^\n]*\n.*\Z', '', (HERE / 'brickwork.sql').read_text(), flags=re.S)
    with closing(sqlite3.connect(old)) as db:
        db.executescript(sql_49)
        db.executemany('INSERT INTO meta(key,value) VALUES(?,?)',
                       [('schema_version', '4.9'), ('install_id', 'x'), ('created_at', 'y')])
        db.commit()

    with closing(connect(old, tmp_path / 'catalogue.db')) as upgraded, \
            closing(connect(tmp_path / 'fresh.db', tmp_path / 'catalogue.db')) as fresh:
        assert upgraded.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == SCHEMA_VERSION
        cols = [r[1] for r in upgraded.execute('PRAGMA main.table_xinfo(copy_part_substitute)')]
        assert cols == ['id', 'copy_part_id', 'item_id', 'color_id', 'quantity', 'source_stock_id']

        names = (
            'copy_part_substitute',
            'copy_part_substitute_item',
            'copy_part_substitute_color',
            'copy_part_substitute_item_guard_insert',
            'copy_part_substitute_item_guard_update',
            'item_merge_guard',
            'item_kind_guard',
        )
        placeholders = ','.join('?' for _ in names)
        query = f'SELECT type, name, sql FROM sqlite_master WHERE name IN ({placeholders}) ORDER BY type, name'
        up_rows = upgraded.execute(query, names).fetchall()
        fresh_rows = fresh.execute(query, names).fetchall()
        assert [tuple(r) for r in up_rows] == [tuple(r) for r in fresh_rows]
        assert {(r[0], r[1]) for r in up_rows} == {
            ('table', 'copy_part_substitute'),
            ('index', 'copy_part_substitute_item'),
            ('index', 'copy_part_substitute_color'),
            ('trigger', 'copy_part_substitute_item_guard_insert'),
            ('trigger', 'copy_part_substitute_item_guard_update'),
            ('trigger', 'item_merge_guard'),
            ('trigger', 'item_kind_guard'),
        }


def test_merge_moves_stand_ins_with_their_item(coll, world):
    db = coll.db
    local, brick = world.local_part, world.brick
    # a line of the loser in white (the survivor's line on this copy is red), with one stand-in of the loser in red
    coll.sql("INSERT INTO copy_part(copy_id,item_id,color_id,quantity) VALUES(?,?,?,1)", (world.copy_a, local, world.white))
    line = db.execute('SELECT id FROM main.copy_part WHERE copy_id=? AND item_id=? AND color_id=?', (world.copy_a, local, world.white)).fetchone()[0]
    coll.sql("INSERT INTO copy_part_substitute(copy_part_id,item_id,color_id,quantity) VALUES(?,?,?,1)", (line, local, world.red))
    result = moves.merge(db, local, brick, via='cli')
    rows = [tuple(r) for r in db.execute('SELECT copy_part_id, item_id, color_id FROM main.copy_part_substitute')]
    assert rows == [(line, brick, world.red)]
    moves.unmerge(db, result['merge_id'], via='cli')
    assert [tuple(r) for r in db.execute('SELECT copy_part_id, item_id, color_id FROM main.copy_part_substitute')] == [(line, local, world.red)]

    # both items stand in on one line in one colour: refused by name, nothing changed (the guards are dropped only to set this state up)
    coll.sql("DROP TRIGGER copy_part_substitute_item_guard_insert")
    coll.sql("DROP TRIGGER copy_part_substitute_item_guard_update")
    coll.sql("INSERT INTO copy_part_substitute(copy_part_id,item_id,color_id,quantity) VALUES(?,?,?,1)", (line, brick, world.red))
    before = table_digest(db)
    with pytest.raises(MergeRefused, match=f'copy {world.copy_a} has a stand-in for both items in one colour on one line'):
        moves.merge(db, local, brick, via='cli')
    assert table_digest(db) == before and not db.in_transaction


def _fresh_import(tmp_path, name, content):
    """Import `content` into a new empty collection with the usual catalogue; returns (applied counts, the stand-in rows)."""
    directory = tmp_path / name
    directory.mkdir()
    with closing(open_collection(make_pair(directory, rich=True))) as db:
        planned = own_import.plan(db, content)
        applied = own_import.apply(db, planned['id'], queue=False)
        rows = [dict(r) for r in db.execute(
            'SELECT sc.born_key AS stand_in, lc.born_key AS line, s.quantity, s.item_id = cp.item_id AS same_item '
            'FROM main.copy_part_substitute s JOIN main.copy_part cp ON cp.id=s.copy_part_id '
            'JOIN main.color sc ON sc.id=s.color_id JOIN main.color lc ON lc.id=cp.color_id')]
    return applied['counts'], rows


def test_own_round_trip_keeps_stand_ins(coll, world, tmp_path):
    line = coll.db.execute(
        'SELECT id, color_id FROM main.copy_part WHERE copy_id=? AND missing>=1 AND is_spare=0 AND copy_figure_id IS NULL AND retired_at IS NULL ORDER BY id LIMIT 1',
        (world.copy_a,)).fetchone()
    assert line is not None
    stand_in = world.white if line['color_id'] != world.white else world.red
    coll.sql('INSERT INTO copy_part_substitute(copy_part_id,item_id,color_id,quantity) VALUES(?,(SELECT item_id FROM copy_part WHERE id=?),?,1)',
             (line['id'], line['id'], stand_in))
    content = own_export.build(coll.db)['content']
    counts, rows = _fresh_import(tmp_path, 'kept', content)
    assert counts['lines_unmatched'] == 0
    assert len(rows) == 1 and rows[0]['quantity'] == 1 and rows[0]['same_item'] == 1 and rows[0]['stand_in'] != rows[0]['line']

    def own_colour(name, data):
        if name != 'data/copy.jsonl':
            return data
        def edit(rows):
            for row in rows:
                for part in row['lines']['parts']:
                    if part['substitutes']:
                        part['substitutes'] = [{'item': part['item'], 'color': part['color'], 'quantity': 1}]
        return _edit_jsonl(data, edit)
    counts, rows = _fresh_import(tmp_path, 'own', _repack(content, mutate=own_colour))
    assert counts['lines_unmatched'] == 1 and rows == []


def test_import_never_writes_more_stand_ins_than_the_line_misses(coll, world, tmp_path):
    line = coll.db.execute(
        'SELECT id, color_id FROM main.copy_part WHERE copy_id=? AND missing>=1 AND is_spare=0 AND copy_figure_id IS NULL AND retired_at IS NULL ORDER BY id LIMIT 1',
        (world.copy_a,)).fetchone()
    stand_in = world.white if line['color_id'] != world.white else world.red
    coll.sql('INSERT INTO copy_part_substitute(copy_part_id,item_id,color_id,quantity) VALUES(?,(SELECT item_id FROM copy_part WHERE id=?),?,1)',
             (line['id'], line['id'], stand_in))
    content = own_export.build(coll.db)['content']

    def too_many(name, data):
        if name != 'data/copy.jsonl':
            return data
        def edit(rows):
            for row in rows:
                for part in row['lines']['parts']:
                    for substitute in part['substitutes']:
                        substitute['quantity'] = 9999
        return _edit_jsonl(data, edit)
    counts, rows = _fresh_import(tmp_path, 'many', _repack(content, mutate=too_many))
    assert counts['lines_unmatched'] == 1 and rows == []


def test_1652_import_plan_counts_false_substitutes_as_unmatched(coll, world, tmp_path):
    """#1652: the import plan counts `substitutes: false` as one unmatched line and `substitutes: null` as empty."""
    content = own_export.build(coll.db)['content']

    def mutate_with(value):
        changed = []

        def mutate(name, data):
            if name != 'data/copy.jsonl':
                return data
            def edit(rows):
                for row in rows:
                    parts = (row.get('lines') or {}).get('parts') or ()
                    if parts:
                        parts[0]['substitutes'] = value
                        changed.append(True)
                        return
            return _edit_jsonl(data, edit)
        return mutate, changed

    directory = tmp_path / 'plan_1652'
    directory.mkdir()
    with closing(open_collection(make_pair(directory, rich=True))) as db:
        base = own_import.plan(db, content, store=False)['counts']['copy']['lines_unmatched']
        false_mutate, false_changed = mutate_with(False)
        false_count = own_import.plan(db, _repack(content, mutate=false_mutate), store=False)['counts']['copy']['lines_unmatched']
        none_mutate, none_changed = mutate_with(None)
        none_count = own_import.plan(db, _repack(content, mutate=none_mutate), store=False)['counts']['copy']['lines_unmatched']
    assert false_changed and none_changed
    assert false_count == base + 1
    assert none_count == base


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


def test_rule_2_alternatives_list_other_colours_only(coll, world):
    """Rule 2: alternatives lists usable loose stock of the same part in other colours only."""
    db = coll.db
    line_id = _brick_line(coll, world)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    alts = workbench.alternatives(db, line_id)
    assert [(r['stock_id'], r['item_id'], r['color_id'], r['have']) for r in alts] == [
        (white_stock, world.brick, world.white, 2)
    ]
    assert {world.stock_brick, world.stock_brick_new}.isdisjoint({r['stock_id'] for r in alts})


def test_rule_3_take_keeps_missing_and_completeness(coll, world):
    """Rule 3: taking a stand-in leaves the line's missing count and derived completeness unchanged."""
    db = coll.db
    line_id = _brick_line(coll, world, missing=2)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    derived_before = workbench.collection_derived(db, world.copy_a)
    missing_before = db.execute('SELECT missing FROM main.copy_part WHERE id=?', (line_id,)).fetchone()[0]
    assert missing_before == 2
    workbench.take_substitute(db, world.copy_a, line_id, white_stock, 1)
    assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (white_stock,)).fetchone()[0] == 1
    assert _plain(stand_ins.for_copy(db, world.copy_a)) == {
        line_id: [{'item_id': world.brick, 'color_id': world.white, 'quantity': 1}],
    }
    assert db.execute('SELECT missing FROM main.copy_part WHERE id=?', (line_id,)).fetchone()[0] == missing_before
    assert workbench.collection_derived(db, world.copy_a) == derived_before


def test_rule_4_second_take_adds_to_row_or_adds_row(coll, world):
    """Rule 4: a second take in the same colour adds to its row; another colour adds a second row."""
    db = coll.db
    line_id = _brick_line(coll, world, missing=3)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    workbench.take_substitute(db, world.copy_a, line_id, white_stock, 1)
    workbench.take_substitute(db, world.copy_a, line_id, white_stock, 1)
    assert _plain(stand_ins.for_copy(db, world.copy_a)) == {
        line_id: [{'item_id': world.brick, 'color_id': world.white, 'quantity': 2}],
    }
    other_row = db.execute(
        "SELECT id FROM main.color WHERE id NOT IN (?, ?) AND COALESCE(born_key, '') NOT IN ('-1', '9999') ORDER BY id LIMIT 1",
        (world.red, world.white),
    ).fetchone()
    third_colour = other_row[0] if other_row else coll.colour('0')
    third_stock = coll.add_stock('part', world.brick, colour=third_colour, quantity=1, condition='used')
    workbench.take_substitute(db, world.copy_a, line_id, third_stock, 1)
    assert _plain(stand_ins.for_copy(db, world.copy_a)) == {
        line_id: [
            {'item_id': world.brick, 'color_id': world.white, 'quantity': 2},
            {'item_id': world.brick, 'color_id': third_colour, 'quantity': 1},
        ],
    }
    rows = stand_ins.for_copy(db, world.copy_a)[line_id]
    assert all(isinstance(row['id'], int) for row in rows) and rows[0]['id'] < rows[1]['id']     # the ids order the rows for the model state (#1509)
    assert stand_ins.count(db, world.copy_a) == 3


def test_rule_5_take_beyond_missing_is_refused(coll, world):
    """Rule 5: taking more stand-ins than the line's missing count raises StaleMatch and changes nothing."""
    db = coll.db
    line_id = _brick_line(coll, world)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    before = table_digest(db)
    with pytest.raises(StaleMatch):
        workbench.take_substitute(db, world.copy_a, line_id, white_stock, 2)
    assert table_digest(db) == before and not db.in_transaction


def test_rule_6_undo_restores_stock_and_removes_row(coll, world):
    """Rule 6: undoing a take restores the loose stock quantity and removes the stand-in row."""
    db = coll.db
    line_id = _brick_line(coll, world)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    event_id = workbench.take_substitute(db, world.copy_a, line_id, white_stock, 1)
    workbench.undo(db, event_id)
    assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (white_stock,)).fetchone()[0] == 2
    assert line_id not in stand_ins.for_copy(db, world.copy_a)
    assert stand_ins.count(db, world.copy_a) == 0


def test_rule_7_give_back_returns_pieces_to_loose_stock(coll, world):
    """Rule 7: giving back stand-ins returns pieces to loose stock and removes the row when empty."""
    db = coll.db
    line_id = _brick_line(coll, world, missing=2)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    workbench.take_substitute(db, world.copy_a, line_id, white_stock, 2)
    loose_sql = (
        "SELECT COALESCE(SUM(quantity), 0) FROM main.stock "
        "WHERE kind='part' AND item_id=? AND color_id=? AND condition='used' AND archived_at IS NULL"
    )
    loose_before = db.execute(loose_sql, (world.brick, world.white)).fetchone()[0]
    workbench.give_back_substitute(db, world.copy_a, line_id, world.brick, world.white, 1)
    assert db.execute(loose_sql, (world.brick, world.white)).fetchone()[0] == loose_before + 1
    assert _plain(stand_ins.for_copy(db, world.copy_a)) == {
        line_id: [{'item_id': world.brick, 'color_id': world.white, 'quantity': 1}],
    }
    workbench.give_back_substitute(db, world.copy_a, line_id, world.brick, world.white, 1)
    assert db.execute(loose_sql, (world.brick, world.white)).fetchone()[0] == loose_before + 2
    assert line_id not in stand_ins.for_copy(db, world.copy_a)
    assert stand_ins.count(db, world.copy_a) == 0


def test_rule_8_one_undo_restores_all(coll, world):
    """Rule 8: undoing a found event that gave back a surplus stand-in restores missing, the stand-in row, and stock."""
    db = coll.db
    line_id = _brick_line(coll, world, missing=2)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    loose_sql = (
        "SELECT COALESCE(SUM(quantity), 0) FROM main.stock "
        "WHERE kind='part' AND item_id=? AND color_id=? AND condition='used' AND archived_at IS NULL"
    )
    loose_before = db.execute(loose_sql, (world.brick, world.white)).fetchone()[0]
    stand_in_event = workbench.take_substitute(db, world.copy_a, line_id, white_stock, 1)
    rows_after_take = [
        tuple(r) for r in db.execute(
            'SELECT id, item_id, color_id, quantity FROM main.copy_part_substitute WHERE copy_part_id=?',
            (line_id,),
        )
    ]
    assert len(rows_after_take) == 1
    stand_in_id, item_id, color_id, qty = rows_after_take[0]
    assert (item_id, color_id, qty) == (world.brick, world.white, 1)
    assert db.execute(loose_sql, (world.brick, world.white)).fetchone()[0] == loose_before - 1
    found_event = workbench.found(db, world.brick, world.red, 'set', {str(line_id): 2}, 2)
    assert found_event != stand_in_event
    assert db.execute('SELECT id FROM main.copy_part_substitute WHERE copy_part_id=?', (line_id,)).fetchall() == []
    assert db.execute('SELECT missing FROM main.copy_part WHERE id=?', (line_id,)).fetchone()[0] == 0
    assert db.execute(loose_sql, (world.brick, world.white)).fetchone()[0] == loose_before
    workbench.undo(db, found_event)
    assert db.execute('SELECT missing FROM main.copy_part WHERE id=?', (line_id,)).fetchone()[0] == 2
    assert [
        tuple(r) for r in db.execute(
            'SELECT id, item_id, color_id, quantity FROM main.copy_part_substitute WHERE copy_part_id=?',
            (line_id,),
        )
    ] == [(stand_in_id, world.brick, world.white, 1)]
    assert db.execute(loose_sql, (world.brick, world.white)).fetchone()[0] == loose_before - 1


def test_rule_8b_part_check_keeps_stand_ins(coll, world):
    """Rule 8b: this test only proves that the checker leaves stand-ins alone; it does not exercise the surplus give-back, which rule 8 covers."""
    db = coll.db
    line_id = _brick_line(coll, world, missing=2)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    workbench.take_substitute(db, world.copy_a, line_id, white_stock, 1)
    checker.save_missing(db, world.copy_a, [{'id': line_id, 'missing': 2}])
    assert _plain(stand_ins.for_copy(db, world.copy_a)) == {
        line_id: [{'item_id': world.brick, 'color_id': world.white, 'quantity': 1}],
    }


def _add_relationship(pair, rel_type, child_item_id, parent_item_id):
    """Insert one catalogue part_relationship row into the test's catalogue file."""
    with closing(sqlite3.connect(pair.parent / 'catalogue.db')) as cat:
        cat.execute('INSERT INTO part_relationship(rel_type, child_item_id, parent_item_id) VALUES(?,?,?)',
                    (rel_type, child_item_id, parent_item_id))
        cat.commit()


@pytest.mark.parametrize('child_is_plate', [True, False])
def test_alternate_relationship_lists_the_other_part_both_directions(pair, coll, world, child_is_plate):
    """Alternate ('A') relationships list the other part regardless of parent/child direction."""
    db = coll.db
    line_id = _brick_line(coll, world)
    if child_is_plate:
        _add_relationship(pair, 'A', world.plate, world.brick)
    else:
        _add_relationship(pair, 'A', world.brick, world.plate)
    plate_stock = coll.add_stock('part', world.plate, colour=world.white, quantity=2, condition='used')
    assert set_scoring.alternates_of(db, world.brick) == {world.plate: 'A'}
    by_stock = {r['stock_id']: r for r in workbench.alternatives(db, line_id)}
    assert plate_stock in by_stock
    row = by_stock[plate_stock]
    assert (row['relation'], row['item_id'], row['color_id'], row['have']) == ('alternate', world.plate, world.white, 2)


def test_mould_relationship_is_listed_as_mould(pair, coll, world):
    """Mould ('M') relationships are returned with relation 'mould'."""
    db = coll.db
    line_id = _brick_line(coll, world)
    _add_relationship(pair, 'M', world.plate, world.brick)
    plate_stock = coll.add_stock('part', world.plate, colour=world.white, quantity=2, condition='used')
    assert set_scoring.alternates_of(db, world.brick) == {world.plate: 'M'}
    by_stock = {r['stock_id']: r for r in workbench.alternatives(db, line_id)}
    assert (by_stock[plate_stock]['relation'], by_stock[plate_stock]['item_id'],
            by_stock[plate_stock]['color_id'], by_stock[plate_stock]['have']) == ('mould', world.plate, world.white, 2)


def test_print_relationship_is_not_listed(pair, coll, world):
    """Print ('P') relationships are ignored by alternates_of and alternatives."""
    db = coll.db
    line_id = _brick_line(coll, world)
    _add_relationship(pair, 'P', world.plate, world.brick)
    coll.add_stock('part', world.plate, colour=world.white, quantity=2, condition='used')
    assert set_scoring.alternates_of(db, world.brick) == {}
    assert workbench.alternatives(db, line_id) == []


def test_colour_alternatives_come_first(pair, coll, world):
    """Colour alternatives appear before alternate/mould parts, each group sorted by (-have, stock_id)."""
    db = coll.db
    line_id = _brick_line(coll, world)
    _add_relationship(pair, 'A', world.plate, world.brick)
    white_brick = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    plate_stock = coll.add_stock('part', world.plate, colour=world.white, quantity=5, condition='used')
    alts = workbench.alternatives(db, line_id)
    assert [(r['stock_id'], r['relation'], r['item_id'], r['color_id'], r['have']) for r in alts] == [
        (white_brick, 'colour', world.brick, world.white, 2),
        (plate_stock, 'alternate', world.plate, world.white, 5),
        (world.stock_plate, 'alternate', world.plate, world.white, 2),
    ]


def test_take_stand_in_from_an_alternate_part(pair, coll, world):
    """Taking and giving back a stand-in from an alternate part updates stock and copy_part_substitute cleanly."""
    db = coll.db
    line_id = _brick_line(coll, world)
    _add_relationship(pair, 'A', world.plate, world.brick)
    plate_stock = coll.add_stock('part', world.plate, colour=world.white, quantity=2, condition='used')
    loose_sql = (
        "SELECT COALESCE(SUM(quantity), 0) FROM main.stock "
        "WHERE kind='part' AND item_id=? AND color_id=? AND condition='used' AND archived_at IS NULL"
    )
    loose_before = db.execute(loose_sql, (world.plate, world.white)).fetchone()[0]
    missing_before = db.execute('SELECT missing FROM main.copy_part WHERE id=?', (line_id,)).fetchone()[0]
    workbench.take_substitute(db, world.copy_a, line_id, plate_stock, 1)
    assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (plate_stock,)).fetchone()[0] == 1
    assert _plain(stand_ins.for_copy(db, world.copy_a)) == {
        line_id: [{'item_id': world.plate, 'color_id': world.white, 'quantity': 1}],
    }
    assert db.execute('SELECT missing FROM main.copy_part WHERE id=?', (line_id,)).fetchone()[0] == missing_before
    workbench.give_back_substitute(db, world.copy_a, line_id, world.plate, world.white, 1)
    assert line_id not in stand_ins.for_copy(db, world.copy_a)
    assert stand_ins.count(db, world.copy_a) == 0
    assert db.execute(loose_sql, (world.plate, world.white)).fetchone()[0] == loose_before


def test_take_from_a_part_without_relationship_is_refused(coll, world):
    """Taking a stand-in from a part with no A/M relationship raises StaleMatch and changes nothing."""
    db = coll.db
    line_id = _brick_line(coll, world)
    plate_stock = coll.add_stock('part', world.plate, colour=world.white, quantity=2, condition='used')
    before = table_digest(db)
    with pytest.raises(StaleMatch):
        workbench.take_substitute(db, world.copy_a, line_id, plate_stock, 1)
    assert table_digest(db) == before and not db.in_transaction
    assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (plate_stock,)).fetchone()[0] == 2
    assert line_id not in stand_ins.for_copy(db, world.copy_a)


def test_import_accepts_a_stand_in_of_an_alternate_part_only(pair, coll, world):
    """#1511: the own import writes a stand-in whose part is an alternate or mould variant of the line's, and refuses an unrelated one."""
    db = coll.db
    _add_relationship(pair, 'M', world.plate, world.brick)
    sub = {'quantity': 1}
    refs = {'plate': world.plate, 'brick': world.brick, 'white': world.white, 'red': world.red}
    find_item = lambda ref: refs[ref]
    find_color = lambda ref: refs[ref]
    usable = lambda item, colour: own_import._usable_stand_in(dict(sub, item=item, color=colour), world.brick, world.red, find_item, find_color, db)
    assert usable('plate', 'white') == (world.plate, world.white, 1)
    assert usable('plate', 'red') == (world.plate, world.red, 1)
    assert usable('brick', 'white') == (world.brick, world.white, 1)
    assert usable('brick', 'red') is None
    assert own_import._usable_stand_in(dict(sub, item='plate', color='white'), world.brick, world.red, find_item, find_color) is None


def test_alternates_of_reads_m_over_a_and_needs_a_catalogue(pair, coll, world):
    """#1511: a pair with both an A and an M row reads as M, whichever row comes first; without a catalogue the answer is empty."""
    _add_relationship(pair, 'A', world.plate, world.brick)
    _add_relationship(pair, 'M', world.brick, world.plate)
    assert set_scoring.alternates_of(coll.db, world.brick) == {world.plate: 'M'}
    assert set_scoring.alternates_of(coll.db, world.plate) == {world.brick: 'M'}
    with closing(sqlite3.connect(':memory:')) as bare:
        assert set_scoring.alternates_of(bare, world.brick) == {}


def test_found_all_gives_back_surplus_in_one_receipt(coll, world):
    """Found all removes all stand-ins, returns them to loose stock, and writes one event that Undo reverses."""
    db = coll.db
    line_id = _brick_line(coll, world)
    coll.sql('UPDATE main.copy_part SET quantity=MAX(quantity, 5), missing=5 WHERE id=?', (line_id,))
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=3, condition='used')
    workbench.take_substitute(db, world.copy_a, line_id, white_stock, 3)
    loose_sql = (
        "SELECT COALESCE(SUM(quantity), 0) FROM main.stock "
        "WHERE kind='part' AND item_id=? AND color_id=? AND condition='used' AND archived_at IS NULL"
    )
    loose_after_take = db.execute(loose_sql, (world.brick, world.white)).fetchone()[0]
    events_before = db.execute('SELECT COUNT(*) FROM main.event').fetchone()[0]
    event_id = checker.found_all(db, world.copy_a, f'p:{line_id}')
    assert stand_ins.count(db, world.copy_a) == 0
    assert db.execute(loose_sql, (world.brick, world.white)).fetchone()[0] == loose_after_take + 3
    assert db.execute('SELECT missing FROM main.copy_part WHERE id=?', (line_id,)).fetchone()[0] == 0
    assert db.execute('SELECT COUNT(*) FROM main.event').fetchone()[0] == events_before + 1
    undoing.undo_event(db, event_id)
    assert db.execute('SELECT missing FROM main.copy_part WHERE id=?', (line_id,)).fetchone()[0] == 5
    assert _plain(stand_ins.for_copy(db, world.copy_a)) == {
        line_id: [{'item_id': world.brick, 'color_id': world.white, 'quantity': 3}],
    }
    assert db.execute(loose_sql, (world.brick, world.white)).fetchone()[0] == loose_after_take


def test_save_missing_gives_back_only_the_surplus(coll, world):
    """Lowering missing with save_missing returns only the stand-ins above the new gap."""
    db = coll.db
    line_id = _brick_line(coll, world)
    coll.sql('UPDATE main.copy_part SET quantity=MAX(quantity, 5), missing=5 WHERE id=?', (line_id,))
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=3, condition='used')
    workbench.take_substitute(db, world.copy_a, line_id, white_stock, 3)
    loose_sql = (
        "SELECT COALESCE(SUM(quantity), 0) FROM main.stock "
        "WHERE kind='part' AND item_id=? AND color_id=? AND condition='used' AND archived_at IS NULL"
    )
    loose_after_take = db.execute(loose_sql, (world.brick, world.white)).fetchone()[0]
    checker.save_missing(db, world.copy_a, [{'id': line_id, 'missing': 2}])
    assert _plain(stand_ins.for_copy(db, world.copy_a)) == {
        line_id: [{'item_id': world.brick, 'color_id': world.white, 'quantity': 2}],
    }
    assert db.execute(loose_sql, (world.brick, world.white)).fetchone()[0] == loose_after_take + 1


def test_found_one_in_session_gives_back_surplus_and_undo_restores_it(coll, world):
    """A Found 1 answer in a check session gives back only the surplus stand-in, and session undo restores it."""
    db = coll.db
    line_id = _brick_line(coll, world, missing=3)
    white_stock = coll.add_stock('part', world.brick, colour=world.white, quantity=3, condition='used')
    workbench.take_substitute(db, world.copy_a, line_id, white_stock, 3)
    loose_sql = (
        "SELECT COALESCE(SUM(quantity), 0) FROM main.stock "
        "WHERE kind='part' AND item_id=? AND color_id=? AND condition='used' AND archived_at IS NULL"
    )
    loose_after_take = db.execute(loose_sql, (world.brick, world.white)).fetchone()[0]
    started = checker.write(db, world.copy_a, {'operation': 'op-start', 'action': 'start'})
    sid = started['session']['id']
    checker.write(db, world.copy_a, {'operation': 'op-found-1', 'action': 'found_one', 'session': sid, 'token': f'p:{line_id}'})
    assert db.execute('SELECT missing FROM main.copy_part WHERE id=?', (line_id,)).fetchone()[0] == 2
    assert _plain(stand_ins.for_copy(db, world.copy_a)) == {
        line_id: [{'item_id': world.brick, 'color_id': world.white, 'quantity': 2}],
    }
    assert db.execute(loose_sql, (world.brick, world.white)).fetchone()[0] == loose_after_take + 1
    checker.write(db, world.copy_a, {'operation': 'op-undo-1', 'action': 'undo', 'session': sid})
    assert db.execute('SELECT missing FROM main.copy_part WHERE id=?', (line_id,)).fetchone()[0] == 3
    assert _plain(stand_ins.for_copy(db, world.copy_a)) == {
        line_id: [{'item_id': world.brick, 'color_id': world.white, 'quantity': 3}],
    }
    assert db.execute(loose_sql, (world.brick, world.white)).fetchone()[0] == loose_after_take
