"""Schema and upgrade tests for copy_part_substitute (#1508)."""
from contextlib import closing
import re
import sqlite3

from brickwork.store4.connect import HERE, SCHEMA_VERSION, connect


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
