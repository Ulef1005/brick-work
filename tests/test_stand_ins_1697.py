"""Regression tests for catalogue-only alternate/mould stand-ins on own import (#1697 core#1)."""
from contextlib import closing
import shutil
import sqlite3

from brickwork.core import items, own_export, own_import
from brickwork.core.connect import connect
from brickwork.core.transaction import transaction
from brickwork.store4.connect import connect as c4
from tests.app4 import app4, client, coll, csrf, make_pair, pair, world, activate  # noqa: F401


def _catalogue_only_part(pair, coll):
    used = [r[0] for r in coll.db.execute('SELECT id FROM main.item')]
    placeholders = ','.join('?' for _ in used)
    with closing(sqlite3.connect(pair.parent / 'catalogue.db')) as cat:
        row = cat.execute(
            f"SELECT id FROM item WHERE kind='part' AND retired_at IS NULL AND id NOT IN ({placeholders}) ORDER BY id LIMIT 1",
            used,
        ).fetchone()
    assert row is not None
    return row[0]


def _round_trip(pair, coll, world, tmp_path, name, rel_type, *, with_stock=False):
    other = _catalogue_only_part(pair, coll)
    with closing(sqlite3.connect(pair.parent / 'catalogue.db')) as cat, cat:
        cat.execute(
            'INSERT INTO part_relationship(rel_type, child_item_id, parent_item_id) VALUES(?,?,?)',
            (rel_type, other, world.brick),
        )
    with transaction(coll.db):
        items.ensure(coll.db, other)
    if with_stock:
        coll.add_stock('part', other, colour=world.red, quantity=3)

    line = coll.db.execute(
        'SELECT id, color_id FROM main.copy_part WHERE copy_id=? AND item_id=? AND color_id=? '
        'AND missing>=1 AND copy_figure_id IS NULL AND is_spare=0 AND retired_at IS NULL',
        (world.copy_a, world.brick, world.red),
    ).fetchone()
    assert line is not None
    stand_in_color = world.white if line['color_id'] != world.white else world.red
    stand_in_color_key = coll.db.execute(
        'SELECT born_key FROM main.color WHERE id=?', (stand_in_color,)
    ).fetchone()[0]
    coll.sql(
        'INSERT INTO copy_part_substitute(copy_part_id,item_id,color_id,quantity) VALUES(?,?,?,1)',
        (line['id'], other, stand_in_color),
    )

    content = own_export.build(coll.db)['content']

    d = tmp_path / name
    d.mkdir()
    shutil.copy(pair.parent / 'catalogue.db', d / 'catalogue.db')
    fresh = d / 'brickwork.db'
    with closing(c4(fresh, d / 'catalogue.db')) as x:
        activate(x)
    with closing(connect(fresh)) as f:
        assert f.execute('SELECT 1 FROM main.item WHERE id=?', (other,)).fetchone() is None
        planned = own_import.plan(f, content)
        applied = own_import.apply(f, planned['id'], queue=False)
        rows = [dict(r) for r in f.execute(
            'SELECT s.item_id, sc.born_key AS color_key, s.quantity '
            'FROM main.copy_part_substitute s '
            'JOIN main.color sc ON sc.id=s.color_id'
        )]
    return applied['counts'], rows, other, stand_in_color_key


def test_1697_mould_stand_in_round_trips_into_a_fresh_store(pair, coll, world, tmp_path):
    # #1697 core#1: mould stand-in part absent from the fresh store's main.item must be ensured before insert
    counts, rows, other, color_key = _round_trip(pair, coll, world, tmp_path, 'mould', 'M')
    assert counts['lines_unmatched'] == 0
    assert rows == [{'item_id': other, 'color_key': color_key, 'quantity': 1}]


def test_1697_alternate_stand_in_round_trips_into_a_fresh_store(pair, coll, world, tmp_path):
    # #1697 core#1: alternate stand-in part absent from the fresh store's main.item must be ensured before insert
    counts, rows, other, color_key = _round_trip(pair, coll, world, tmp_path, 'alternate', 'A')
    assert counts['lines_unmatched'] == 0
    assert rows == [{'item_id': other, 'color_key': color_key, 'quantity': 1}]


def test_1697_mould_stand_in_round_trips_when_the_export_also_holds_the_part_stock(pair, coll, world, tmp_path):
    # #1697 core#1: mould stand-in part absent from the fresh store's main.item with source stock in the export
    counts, rows, other, color_key = _round_trip(pair, coll, world, tmp_path, 'mould_with_stock', 'M', with_stock=True)
    assert counts['lines_unmatched'] == 0
    assert rows == [{'item_id': other, 'color_key': color_key, 'quantity': 1}]
