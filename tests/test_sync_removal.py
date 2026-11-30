"""Regression tests for copy removal during sync (`brickwork.core.sync.removal`)."""
from contextlib import closing

import pytest

from brickwork.core import errors
from brickwork.core.connect import connect
from brickwork.core.sync import removal
from brickwork.core.transaction import transaction
from brickwork.store4.connect import ADDED_COLUMNS
from tests.app4 import Coll, make_pair


@pytest.fixture
def store(tmp_path):
    pair = make_pair(tmp_path, rich=True)
    with closing(connect(pair)) as db:
        coll = Coll(db)
        coll.add_copy('2070-1')
        coll.add_copy('2070-1')
    db = connect(pair)
    yield db
    db.close()


def test_pending_copy_is_skipped_by_plan_row_and_refused_by_archive(store):
    copies = store.execute(
        'SELECT id, item_id FROM main.copy WHERE archived_at IS NULL ORDER BY created_at DESC, id DESC'
    ).fetchall()
    pending_id, free_id = copies[0]['id'], copies[1]['id']
    item_id = copies[0]['item_id']

    cur = store.execute(
        "INSERT INTO job(source, kind, item_id, state, via, created_at, updated_at) "
        "VALUES('bricklink', 'inventory', ?, 'queued', 'app', '2026-01-01T00:00:00.000Z', '2026-01-01T00:00:00.000Z')",
        (item_id,),
    )
    store.execute(
        "UPDATE copy SET inventory_pending='bricklink', pending_job_id=? WHERE id=?",
        (cur.lastrowid, pending_id),
    )
    store.commit()

    assert removal.in_use(store, pending_id)
    assert not removal.in_use(store, free_id)

    plan_one = removal.plan_row(store, item_id, 1)
    assert plan_one['removable'] and plan_one['remove_ids'] == [free_id]

    plan_two = removal.plan_row(store, item_id, 2)
    assert not plan_two['removable'] and plan_two['remove_ids'] == []

    with pytest.raises(errors.ValidationFailed):
        with transaction(store):
            removal.archive(store, {'remove_ids': [pending_id]}, via='app', actor=None)

    row = store.execute('SELECT archived_at, inventory_pending FROM main.copy WHERE id=?', (pending_id,)).fetchone()
    assert row['archived_at'] is None and row['inventory_pending'] == 'bricklink'


def test_in_use_checks_photo_note_part_check_and_ignores_copy_flag(store):
    coll = Coll(store)
    coll.add_copy('2070-1')
    coll.add_copy('2070-1')
    flag_id = coll.flag('Keep', 'tag')

    copies = store.execute(
        'SELECT id, item_id FROM main.copy WHERE archived_at IS NULL ORDER BY created_at DESC, id DESC'
    ).fetchall()
    with_photo, with_note, with_check, flagged = [r['id'] for r in copies]
    item_id = copies[0]['item_id']

    store.execute('INSERT INTO copy_flag(copy_id, flag_id) VALUES(?, ?)', (flagged, flag_id))
    store.execute(
        "INSERT INTO photo(id, item_id, copy_id, local_path, created_at) "
        "VALUES('photo-1', ?, ?, 'data/images/own/p1.jpg', '2026-01-01T00:00:00.000Z')",
        (item_id, with_photo),
    )
    store.execute("UPDATE copy SET note='   ' WHERE id=?", (with_note,))
    store.execute(
        "INSERT INTO part_check(copy_id, session_id, order_mode, session_json, finished, started_at, updated_at) "
        "VALUES(?, 'sess-1', 'inventory', '{}', 1, '2026-01-01T00:00:00.000Z', '2026-01-01T00:00:00.000Z')",
        (with_check,),
    )
    store.commit()

    assert not removal.in_use(store, flagged)
    assert removal.in_use(store, with_photo)
    assert not removal.in_use(store, with_note)
    assert not removal.in_use(store, with_check)

    store.execute("UPDATE copy SET note='Boxed' WHERE id=?", (with_note,))
    store.execute('UPDATE part_check SET finished=0 WHERE copy_id=?', (with_check,))
    store.commit()

    assert removal.in_use(store, with_note)
    assert removal.in_use(store, with_check)
    assert not removal.in_use(store, flagged)

    plan = removal.plan_row(store, item_id, 1)
    assert plan['removable'] and plan['remove_ids'] == [flagged]


def test_restore_accepts_entry_lacking_a_later_added_column(store):
    copy_row = store.execute(
        'SELECT id, item_id FROM main.copy WHERE archived_at IS NULL ORDER BY created_at DESC, id DESC'
    ).fetchone()
    plan = removal.plan_row(store, copy_row['item_id'], 1)
    assert plan['removable'] and plan['remove_ids'] == [copy_row['id']]

    with transaction(store):
        entries = removal.archive(store, plan, via='app', actor=None, stamp='2026-01-01T00:00:00.000Z')
    assert store.execute('SELECT archived_at FROM main.copy WHERE id=?', (copy_row['id'],)).fetchone()[0] == '2026-01-01T00:00:00.000Z'

    added_col = ADDED_COLUMNS['copy'][-1]
    assert entries[0]['after'][added_col] is None
    del entries[0]['after'][added_col]

    with transaction(store):
        removal.restore(store, entries, via='app', actor=None)
    assert store.execute('SELECT archived_at FROM main.copy WHERE id=?', (copy_row['id'],)).fetchone()[0] is None


def test_a_count_above_the_copies_names_the_loose_stock(store):
    copies = store.execute(
        'SELECT id, item_id FROM main.copy WHERE archived_at IS NULL ORDER BY created_at DESC, id DESC'
    ).fetchall()
    item_id = copies[0]['item_id']

    store.execute("UPDATE copy SET archived_at='2026-01-01T00:00:00.000Z' WHERE id=?", (copies[1]['id'],))
    store.commit()
    plan = removal.plan_row(store, item_id, 2)               # one copy, two to take off: the rest is loose stock
    assert not plan['removable']
    assert 'loose stock' in plan['remove_reason']
    assert 'copies are in use' not in plan['remove_reason']
    assert 'All' not in plan['remove_reason']

    store.execute("UPDATE copy SET archived_at='2026-01-01T00:00:00.000Z' WHERE id=?", (copies[0]['id'],))
    store.commit()
    plan = removal.plan_row(store, item_id, 1)               # no copies at all
    assert 'loose stock' in plan['remove_reason']
    assert 'All 0' not in plan['remove_reason']
