"""Schema and upgrade tests for copy_part_substitute (#1508)."""
from contextlib import closing
import re
import sqlite3

import pytest

from brickwork.store4 import merge as moves
from brickwork.store4.connect import HERE, SCHEMA_VERSION, connect
from brickwork.store4.errors import MergeRefused
from tests.app4 import app4, client, coll, csrf, pair, read, table_digest, world  # noqa: F401  (the fixtures)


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
        assert cols == ['id', 'copy_part_id', 'item_id', 'color_id', 'quantity']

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
