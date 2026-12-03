"""P054 #976: the own-file value check, the colour read and the Undo guard, pinned before the readers were shared."""
from contextlib import closing
import json
import sqlite3

import pytest

from brickwork.core import own_export, own_import, undo
from brickwork.core.connect import connect
from tests.app4 import app4, coll, make_pair, pair, world  # noqa: F401

STAMP = '2026-10-26T12:00:00.000Z'


@pytest.mark.parametrize('table, row, problem', [
    ('stock', dict(kind='set', quantity=1), 'This kind of row cannot be imported here'),
    ('wish', dict(kind='set', quantity=1), None),
    ('copy', dict(completeness=''), 'Completeness must be sealed, complete or incomplete'),
    ('copy', dict(completeness='sealed'), None),
    ('stock', dict(kind='box', quantity=1, condition='any'), 'This condition is not one this install knows'),
    ('stock', dict(kind='box', quantity=1, condition='damaged'), None),
    ('copy', dict(condition='damaged'), 'This condition is not one this install knows'),
    ('copy', dict(condition='used'), None),
    ('wish', dict(kind='box', quantity=1, condition='any'), None),
    ('wish', dict(kind='box', quantity=1, condition='damaged'), 'This condition is not one this install knows'),
])
def test_value_problem_table(table, row, problem):
    assert own_import._value_problem(table, row) == problem


def test_resolve_color_reads_main_then_catalogue_then_none():
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute("ATTACH ':memory:' AS catalogue")
        for store in ('main', 'catalogue'):
            db.execute(f'CREATE TABLE {store}.color(id INTEGER PRIMARY KEY, born_provider TEXT, born_key TEXT)')
        db.execute("INSERT INTO main.color VALUES(1, 'rebrickable', '5'), (2, 'bricklink', '5')")
        db.execute("INSERT INTO catalogue.color VALUES(3, 'rebrickable', '5'), (4, 'rebrickable', '7')")
        assert own_import.resolve_color(db, {'provider': 'rebrickable', 'key': '5'}) == 1
        assert own_import.resolve_color(db, {'provider': 'rebrickable', 'key': 5}) == 1
        assert own_import.resolve_color(db, {'provider': 'rebrickable', 'key': '7'}) == 4
        assert own_import.resolve_color(db, {'provider': 'bricklink', 'key': '7'}) is None
        assert own_import.resolve_color(db, {'provider': 'rebrickable', 'key': ''}) is None


def _imported_copy(coll, tmp_path):
    content = own_export.build(coll.db)['content']
    empty = tmp_path / 'empty'
    empty.mkdir()
    db = connect(make_pair(empty, rich=True))
    applied = own_import.apply(db, own_import.plan(db, content)['id'], queue=False)
    receipt = db.execute('SELECT new_value FROM main.event WHERE id=?', (applied['event_id'],)).fetchone()[0]
    return db, applied['event_id'], json.loads(receipt)


def _part_check(db, copy_id, receipt, event_id):
    db.execute("INSERT INTO main.part_check(copy_id,session_id,order_mode,session_json,started_at,updated_at) VALUES(?,'s1','inventory','{}',?,?)",
               (copy_id, STAMP, STAMP))


def _transfer(db, copy_id, receipt, event_id):
    line = db.execute('SELECT id, item_id, color_id FROM main.copy_part WHERE copy_id=? AND copy_figure_id IS NULL LIMIT 1', (copy_id,)).fetchone()
    stock_id = 'st-outside'                              # a stock row the import did not create, so only the copy guard can refuse
    db.execute("INSERT INTO main.stock(id,kind,item_id,color_id,quantity,created_at,updated_at) VALUES(?,'part',?,?,1,?,?)",
               (stock_id, line['item_id'], line['color_id'], STAMP, STAMP))
    db.execute("INSERT INTO main.stock_transfer(at,kind,stock_id,copy_id,copy_part_id,item_id,color_id,quantity,source_snapshot,event_id) "
               "VALUES(?,'part',?,?,?,?,?,1,'{}',?)", (STAMP, stock_id, copy_id, line['id'], line['item_id'], line['color_id'], event_id))


def _photo(db, copy_id, receipt, event_id):
    item = db.execute('SELECT item_id FROM main.copy WHERE id=?', (copy_id,)).fetchone()[0]
    db.execute("INSERT INTO main.photo(id,item_id,copy_id,local_path,created_at) VALUES('ph-1',?,?,'data/images/own/ph-1.jpg',?)", (item, copy_id, STAMP))


def _allocation(db, copy_id, receipt, event_id):
    line = db.execute('SELECT id, item_id, color_id FROM main.copy_part WHERE copy_id=? AND copy_figure_id IS NULL LIMIT 1', (copy_id,)).fetchone()
    db.execute('INSERT INTO main.purchase_order(id,created_at,updated_at) VALUES(1,?,?)', (STAMP, STAMP))
    db.execute("INSERT INTO main.order_document(id,order_id,source,digest,phase,created_at,updated_at) VALUES(1,1,'xml','x','saved',?,?)", (STAMP, STAMP))
    db.execute("INSERT INTO main.order_line(id,order_id,document_id,line_no,state,qty,updated_at) VALUES(1,1,1,1,'matched',1,?)", (STAMP,))
    db.execute("INSERT INTO main.allocation(confirm_id,order_id,line_id,qty,state,target_kind,kind,copy_id,copy_part_id,item_id,color_id,created_at) "
               "VALUES('a',1,1,1,'undone','copy','missing_part',?,?,?,?,?)", (copy_id, line['id'], line['item_id'], line['color_id'], STAMP))


@pytest.mark.parametrize('add_record', [_part_check, _transfer, _photo, _allocation])
def test_undo_refuses_a_copy_that_gained_a_work_record(coll, world, tmp_path, add_record):
    db, event_id, receipt = _imported_copy(coll, tmp_path)
    with closing(db):
        copy_id = receipt['copies'][0]
        add_record(db, copy_id, receipt, event_id)
        db.commit()
        with pytest.raises(ValueError, match='Something from this import has changed since'):
            undo.undo_event(db, event_id)
        assert db.execute('SELECT 1 FROM main.event_undo WHERE event_id=?', (event_id,)).fetchone() is None
