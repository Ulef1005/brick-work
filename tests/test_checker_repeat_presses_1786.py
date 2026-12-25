"""#1786: a repeated answer of the Part check (same operation id) gives the saved answer and stores nothing more.

Covers the `_earlier` lookup in `checker.write`: without it every repeat below writes a second receipt, and Found 1 lowers the count twice.
The database holds only the tables an answer touches; the catalogue, flag and stock helpers around it are replaced."""
import contextlib
import json
import sqlite3

import pytest

from brickwork.core import checker, workbench

COPY, SESSION = 'copy-1', 'session-1'

SCHEMA = '''
CREATE TABLE copy(id TEXT PRIMARY KEY, item_id INTEGER, archived_at TEXT, completeness TEXT, completeness_source TEXT, checked_by TEXT, updated_at TEXT);
CREATE TABLE copy_part(id INTEGER PRIMARY KEY, copy_id TEXT, item_id INTEGER, color_id INTEGER, copy_figure_id INTEGER, is_spare INTEGER, quantity INTEGER,
                       missing INTEGER, damaged INTEGER, checked INTEGER, retired_at TEXT);
CREATE TABLE copy_lending(id INTEGER PRIMARY KEY, copy_part_id INTEGER, to_copy_part_id INTEGER, to_stock_id INTEGER, quantity INTEGER, lent_at TEXT,
                          ended_at TEXT, ended_as TEXT);
CREATE TABLE part_check(copy_id TEXT, copy_figure_id INTEGER, session_id TEXT, order_mode TEXT, spares TEXT, session_json TEXT, finished INTEGER,
                        started_at TEXT, updated_at TEXT, figure_key INTEGER GENERATED ALWAYS AS (coalesce(copy_figure_id,0)));
CREATE TABLE event(id INTEGER PRIMARY KEY, at TEXT, via TEXT, actor TEXT, entity_kind TEXT, entity_id TEXT, field TEXT, old_value TEXT, new_value TEXT,
                   operation_key TEXT);
'''


class NoStock:
    """Stands in for workbench.Tracker: these answers move no loose stock."""

    def __init__(self, db):
        pass

    def entries(self):
        return []


def _rows(db, copy_id, images=True, tokens=None, decorate=True, figure=None):
    found = [dict(r, token='p:%d' % r['id'], kind='part') for r in db.execute('SELECT * FROM copy_part WHERE copy_id=? ORDER BY id', (copy_id,))]
    return [r for r in found if tokens is None or r['token'] in tokens]


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(checker, 'transaction', lambda db: contextlib.nullcontext())
    monkeypatch.setattr(checker, 'rows', _rows)
    monkeypatch.setattr(checker, 'checked', lambda db, copy_id: False)
    monkeypatch.setattr(checker, 'checked_flag', lambda db, create=False: None)
    monkeypatch.setattr(checker, 'recompute', lambda db, copy_id: None)
    monkeypatch.setattr(workbench, 'Tracker', NoStock)
    monkeypatch.setattr(workbench, '_give_back_surplus', lambda *args: None)
    connection = sqlite3.connect(':memory:', isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)
    connection.execute("INSERT INTO copy(id,item_id,completeness,completeness_source) VALUES(?,1,'unknown','derived')", (COPY,))
    connection.executemany('INSERT INTO copy_part(id,copy_id,quantity,missing,damaged,checked) VALUES(?,?,?,?,0,0)', [(1, COPY, 4, 2), (2, COPY, 2, 0)])
    checker._put_session(connection, COPY, None, dict(id=SESSION, order=['p:1', 'p:2'], cursor=0, answers={}, misses=[], undo=[], finished=False,
                                                      sort='inventory', spares=None))
    yield connection
    connection.close()


def _press(db, operation, **answer):
    return checker.write(db, COPY, dict(answer, token='p:1', session=SESSION, operation=operation))


def _receipts(db):
    return [json.loads(r['new_value'])['operation'] for r in db.execute("SELECT new_value FROM event WHERE entity_kind='part_check' ORDER BY id")]


def _missing(db):
    return db.execute('SELECT missing FROM copy_part WHERE id=1').fetchone()[0]


@pytest.mark.parametrize('answer', [dict(action='answer', found=3), dict(action='found_one')])
def test_the_same_answer_twice_is_one_saved_answer(db, answer):
    first = _press(db, 'press-1', **answer)
    assert first['session']['answers'] == {'p:1': 'answered'}
    assert _missing(db) == 1
    second = _press(db, 'press-1', **answer)
    assert second == first
    assert _receipts(db) == ['press-1']
    assert _missing(db) == 1


def test_another_operation_id_is_another_answer(db):
    _press(db, 'press-1', action='found_one')
    _press(db, 'press-2', action='found_one')
    assert _receipts(db) == ['press-1', 'press-2']
    assert _missing(db) == 0
