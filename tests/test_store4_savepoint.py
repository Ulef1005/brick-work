"""The savepoint scaffold and the four own-transaction wrappers of the 4.0 store, as they behave today (issue #940): the rollback to a named
savepoint with the caller's transaction kept open, and merge, unmerge, move_kind and change_variant each running in a transaction of their own.
Invented data only, no network."""
import sqlite3

import pytest

from brickwork.store4 import identity
from brickwork.store4 import merge as moves
from brickwork.store4 import variant
from brickwork.store4.errors import MergeRefused, Store4Error
from tests.app4 import RICH, coll, make_pair, world  # noqa: F401  (the fixtures)


@pytest.fixture
def pair(tmp_path):
    """The rich fixture catalogue plus a reissue of the figure, `fig-000005`: a second variant for `change_variant`."""
    extra = {'minifigs': [['fig-000005', 'Syn Reissue Figure', 1, '']], 'inventories': [*RICH['inventories'], [99001, 1, 'fig-000005']],
             'inventory_parts': [*RICH['inventory_parts'], [99001, '3023', 15, 1, 'False', '']]}
    return make_pair(tmp_path, rich=True, extra_dump=extra)


@pytest.fixture
def scratch():
    db = sqlite3.connect(':memory:', isolation_level=None)
    db.execute('CREATE TABLE t(x)')
    yield db
    db.close()


def rows(db):
    return [r[0] for r in db.execute('SELECT x FROM t ORDER BY x')]


def guarded(db, name, body):
    """The savepoint around a body, as the store4 sites use it."""
    with identity.savepoint(db, name):
        body()


def test_a_failing_body_leaves_no_row_re_raises_and_keeps_the_outer_transaction_open(scratch):
    scratch.execute('BEGIN')
    scratch.execute('INSERT INTO t VALUES(1)')

    def body():
        scratch.execute('INSERT INTO t VALUES(2)')
        raise KeyError('boom')

    with pytest.raises(KeyError, match='boom'):
        guarded(scratch, 'sp', body)
    assert scratch.in_transaction and rows(scratch) == [1]
    guarded(scratch, 'sp', lambda: scratch.execute('INSERT INTO t VALUES(3)'))                        # the name is free again
    assert scratch.in_transaction and rows(scratch) == [1, 3]
    scratch.rollback()
    assert rows(scratch) == []


def test_a_succeeding_body_keeps_its_row_and_a_call_without_a_transaction_opens_one(scratch):
    assert not scratch.in_transaction
    guarded(scratch, 'sp', lambda: scratch.execute('INSERT INTO t VALUES(1)'))
    assert scratch.in_transaction and rows(scratch) == [1]
    scratch.rollback()
    assert rows(scratch) == []


def test_the_savepoint_is_released_after_success_and_failure_and_the_same_exception_is_re_raised(scratch):
    scratch.execute('BEGIN')
    guarded(scratch, 'sp', lambda: scratch.execute('INSERT INTO t VALUES(1)'))
    with pytest.raises(sqlite3.OperationalError, match='no such savepoint'):
        scratch.execute('ROLLBACK TO sp')
    boom = KeyError('boom')

    def body():
        raise boom

    with pytest.raises(KeyError) as raised:
        guarded(scratch, 'sp', body)
    assert raised.value is boom
    with pytest.raises(sqlite3.OperationalError, match='no such savepoint'):
        scratch.execute('ROLLBACK TO sp')
    assert scratch.in_transaction and rows(scratch) == [1]
    scratch.rollback()


def events(db):
    return db.execute('SELECT count(*) FROM main.event').fetchone()[0]


def wrappers(coll, world):
    db = coll.db
    figure, reissue = world.figure, coll.item('minifigs', 'fig-000005')
    coll.project(reissue)
    return db, [('merge', lambda: moves.merge(db, world.local_part, world.brick, via='cli')),
                ('unmerge', lambda: moves.unmerge(db, 1, via='cli')),
                ('move_kind', lambda: moves.move_kind(db, world.mystery, 'book', via='app')),
                ('change_variant', lambda: variant.change_variant(db, figure, reissue, via='cli'))]


@pytest.mark.parametrize('index', range(4))
def test_each_wrapper_refuses_an_open_transaction_and_leaves_it_open(coll, world, index):
    db, calls = wrappers(coll, world)
    what, call = calls[index]
    db.execute('BEGIN')
    before = events(db)
    with pytest.raises(Store4Error) as error:
        call()
    assert str(error.value) == f'{what} runs in its own transaction; commit or roll back the open one first'
    assert db.in_transaction and events(db) == before
    db.rollback()


def test_a_refusal_inside_leaves_no_transaction_and_no_event(coll, world):
    db = coll.db
    before = events(db)
    with pytest.raises(MergeRefused):
        moves.merge(db, world.brick, world.brick, via='cli')
    assert not db.in_transaction and events(db) == before
    with pytest.raises(MergeRefused):
        moves.unmerge(db, 999, via='cli')
    assert not db.in_transaction and events(db) == before
    with pytest.raises(MergeRefused):
        moves.move_kind(db, 999999, 'book', via='app')
    assert not db.in_transaction and events(db) == before
    with pytest.raises(MergeRefused):
        variant.change_variant(db, world.figure, world.figure, via='cli')
    assert not db.in_transaction and events(db) == before


def test_a_success_leaves_no_transaction_and_one_committed_event(coll, world):
    db, calls = wrappers(coll, world)
    for what, call in calls:
        if what == 'unmerge':
            continue
        before = events(db)
        call()
        assert not db.in_transaction and events(db) == before + 1, what
    merged = db.execute("SELECT id FROM main.item_merge ORDER BY id LIMIT 1").fetchone()
    before = events(db)
    moves.unmerge(db, merged[0], via='cli')
    assert not db.in_transaction and events(db) == before + 1
