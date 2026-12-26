"""#1906: damaged, with missing and lent, stays within a line's quantity. The marks run on a small in-memory store with invented data."""
from contextlib import nullcontext
import sqlite3

import pytest

from brickwork.core import checker, errors, workbench

LENT = 'Parts of this line are lent · return them first'
DAMAGED = 'Choose a damaged count within the parts found'
MISSING = 'Choose a missing count that leaves the damaged parts within the parts found'


class _Tracker:
    def __init__(self, _db):
        pass

    def entries(self):
        return []


@pytest.fixture
def db(monkeypatch):
    store = sqlite3.connect(':memory:')
    store.row_factory = sqlite3.Row
    store.executescript('''
        CREATE TABLE copy(id TEXT, archived_at TEXT, completeness TEXT, completeness_source TEXT, checked_by TEXT, updated_at TEXT);
        CREATE TABLE copy_part(id INTEGER, copy_id TEXT, copy_figure_id INTEGER, is_spare INTEGER, retired_at TEXT,
                               quantity INTEGER, missing INTEGER, damaged INTEGER, checked INTEGER);
        CREATE TABLE part_check(copy_id TEXT, figure_key INTEGER);
        CREATE TABLE flag(id TEXT, name TEXT, kind TEXT, archived_at TEXT);
        CREATE TABLE event(id INTEGER PRIMARY KEY, at TEXT, via TEXT, actor TEXT, entity_kind TEXT, entity_id TEXT, field TEXT,
                           old_value TEXT, new_value TEXT, operation_key TEXT);
        INSERT INTO copy(id) VALUES('c1');
    ''')
    monkeypatch.setattr(checker, 'transaction', lambda _db: nullcontext())
    monkeypatch.setattr(checker, 'checked', lambda *_a: False)
    monkeypatch.setattr(checker, 'recompute', lambda *_a: None)
    monkeypatch.setattr(checker.lending, 'open_by_line', lambda *_a: {1: 4})         # 4 pieces of line 1 are lent
    monkeypatch.setattr(checker.undoing, 'mark_undone', lambda *_a, **_kw: None)
    monkeypatch.setattr(workbench, 'Tracker', _Tracker)
    monkeypatch.setattr(workbench, '_give_back_surplus', lambda *_a: None)
    return store


def _line(db, quantity=12, missing=0, damaged=0, line=1):
    db.execute("INSERT INTO copy_part VALUES(?, 'c1', NULL, 0, NULL, ?, ?, ?, 0)", (line, quantity, missing, damaged))


def _counts(db, line=1):
    return tuple(db.execute('SELECT missing,damaged FROM copy_part WHERE id=?', (line,)).fetchone())


def _refused(db, fields, sentence):
    before = _counts(db)
    with pytest.raises(errors.ValidationFailed) as refused:
        checker.mark(db, 'c1', [('p:1', fields)])
    assert sentence in str(refused.value)
    assert _counts(db) == before


def test_damaged_by_hand_stays_within_the_parts_found(db):
    _line(db)
    checker.mark(db, 'c1', [('p:1', dict(missing=2))])
    _refused(db, dict(damaged=8), DAMAGED)
    checker.mark(db, 'c1', [('p:1', dict(damaged=6))])
    assert _counts(db) == (2, 6)


def test_missing_by_hand_leaves_room_for_the_damaged(db):
    _line(db, damaged=3)
    _refused(db, dict(missing=6), MISSING)
    checker.mark(db, 'c1', [('p:1', dict(missing=5))])
    assert _counts(db) == (5, 3)


def test_both_counts_are_judged_together(db):
    _line(db, damaged=8)
    _refused(db, dict(missing=5, damaged=4), DAMAGED)
    checker.mark(db, 'c1', [('p:1', dict(missing=5, damaged=3))])
    assert _counts(db) == (5, 3)


@pytest.mark.parametrize('field', ['missing', 'damaged'])
def test_a_single_count_above_the_pieces_here_names_the_lending(db, field):
    _line(db)
    _refused(db, {field: 9}, LENT)


@pytest.mark.parametrize('stored, fields, result', [
    ((0, 3), dict(missing=7), (7, 1)),               # the damaged count gives way
    ((0, 3), dict(missing=11), (8, 0)),
    ((2, 0), dict(damaged=9), (2, 6)),
    ((2, 9), dict(checked=True), (2, 6)),
    ((0, 0), dict(missing=3, damaged=9), (3, 5)),
])
def test_a_pull_stops_at_the_limit(db, stored, fields, result):
    _line(db, missing=stored[0], damaged=stored[1])
    checker.mark_pulled(db, 'c1', [('p:1', fields)], 'rebrickable')
    assert _counts(db) == result


@pytest.mark.parametrize('everything, result', [(False, (1, 7)), (True, (0, 8))])
def test_found_on_a_row_above_the_limit_lowers_damaged(db, everything, result):
    _line(db, missing=2, damaged=10)
    checker._found(db, 'c1', 'p:1', everything)
    assert _counts(db) == result


def test_a_pull_without_a_count_is_still_refused(db):
    _line(db, missing=2, damaged=9)
    with pytest.raises(errors.ValidationFailed):
        checker.mark_pulled(db, 'c1', [('p:1', {})], 'rebrickable')
    assert _counts(db) == (2, 9)


def test_save_missing_on_a_row_above_the_limit_lowers_damaged(db):
    _line(db, missing=2, damaged=10)
    checker.save_missing(db, 'c1', [dict(id=1, missing=1)])
    assert _counts(db) == (1, 7)


def test_undo_puts_back_a_row_stored_above_the_limit(db):
    _line(db, missing=2, damaged=10)
    event = checker.mark(db, 'c1', [('p:1', dict(missing=0, damaged=0))])
    assert _counts(db) == (0, 0)
    checker._undo_save(db, db.execute('SELECT * FROM event WHERE id=?', (event,)).fetchone(), 'app', None)
    assert _counts(db) == (2, 10)


def test_a_line_without_a_quantity_takes_any_count(db):
    _line(db, quantity=None, line=2)
    checker.mark(db, 'c1', [('p:2', dict(missing=50, damaged=70))])
    assert _counts(db, 2) == (50, 70)
    checker.mark_pulled(db, 'c1', [('p:2', dict(missing=90))], 'rebrickable')
    assert _counts(db, 2) == (90, 70)
