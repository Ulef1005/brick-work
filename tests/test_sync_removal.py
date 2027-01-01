"""Regression tests for copy removal during sync (`brickwork.core.sync.removal`)."""
import sqlite3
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
    assert removal.in_use(store, with_check)                 # any part-check session counts, finished or not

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


# ---------- #798: any record of a person's work keeps the copy ----------

def _no_foreign_keys(db):
    """These tests write records straight into the store; only the store's own CHECKs need to hold."""
    db.execute('PRAGMA foreign_keys=OFF')


def _fresh_copy(db):
    """A newly added copy, with no user columns filled in (the way a pull makes one)."""
    before = {row[0] for row in db.execute('SELECT id FROM main.copy')}
    Coll(db).add_copy('2070-1')
    db.commit()
    return [row[0] for row in db.execute('SELECT id FROM main.copy') if row[0] not in before][-1]


def _default_for(name, typ, text):
    """A harmless value for a required column when no template row exists."""
    low = name.lower()
    if low.endswith('_id'):
        return 1
    if low == 'condition':
        return 'new'
    typ = (typ or '').upper()
    if 'INT' in typ or 'REAL' in typ or 'NUM' in typ:
        return 1
    if 'date' in low or low.endswith('_at'):
        return '2026-01-01T00:00:00.000Z'
    return text


def _insert_part_line(db, copy_id, field):
    """Insert one part line with the mark under test. Other required fields follow an existing line where there is one."""
    info = list(db.execute('PRAGMA table_info(main.copy_part)'))
    template = db.execute('SELECT * FROM main.copy_part LIMIT 1').fetchone()
    marks = {'copy_id': copy_id, 'missing': 0, 'damaged': 0, 'checked': 0, field: 1, 'retired_at': None, 'archived_at': None}
    candidates = []
    if template is not None:
        row = {}
        for col in info:
            name = col['name']
            if name in marks:
                row[name] = marks[name]
            elif not (col['pk'] and (col['type'] or '').upper().startswith('INT')):
                row[name] = template[name]
        candidates.append(row)
    for text in ('1', 'new', 'x', '2026-01-01T00:00:00.000Z'):
        row = {}
        for col in info:
            name = col['name']
            if name in marks:
                row[name] = marks[name]
            elif col['pk'] and (col['type'] or '').upper().startswith('INT'):
                continue                                       # SQLite assigns an integer primary key
            elif col['notnull'] and col['dflt_value'] is None:
                row[name] = _default_for(name, col['type'], text)
        candidates.append(row)
    last = None
    for values in candidates:
        names = ', '.join(values)
        db.execute('SAVEPOINT part_line')
        try:
            db.execute(f'INSERT INTO main.copy_part({names}) VALUES({", ".join("?" for _ in values)})', tuple(values.values()))
            db.execute('RELEASE part_line')
            return
        except sqlite3.IntegrityError as exc:
            last = exc
            db.execute('ROLLBACK TO part_line')
            db.execute('RELEASE part_line')
    raise last


def _marked_part_copy(db, field):
    """A fresh copy with one live part line marked damaged or checked."""
    _no_foreign_keys(db)
    copy_id = _fresh_copy(db)
    line = db.execute('SELECT * FROM main.copy_part WHERE copy_id=? LIMIT 1', (copy_id,)).fetchone()
    if line is not None:
        sets = ['missing=0', 'damaged=0', 'checked=0', f'{field}=1']
        if 'retired_at' in line.keys():
            sets.append('retired_at=NULL')
        db.execute(f'UPDATE main.copy_part SET {", ".join(sets)} WHERE copy_id=?', (copy_id,))
    else:
        _insert_part_line(db, copy_id, field)
    db.commit()
    return copy_id


@pytest.mark.parametrize('field', ('damaged', 'checked'))
def test_marked_part_line_marks_copy_in_use(store, field):
    copy_id = _marked_part_copy(store, field)
    assert removal.in_use(store, copy_id)


def test_finished_part_check_marks_copy_in_use(store):
    copy_id = _fresh_copy(store)
    store.execute(
        "INSERT INTO part_check(copy_id, session_id, order_mode, session_json, finished, started_at, updated_at) "
        "VALUES(?, 'sess-finished', 'inventory', '{}', 1, '2026-01-01T00:00:00.000Z', '2026-01-01T00:00:00.000Z')",
        (copy_id,))
    store.commit()
    assert removal.in_use(store, copy_id)


def test_status_flag_marks_copy_in_use(store):
    copy_id = _fresh_copy(store)
    flag_id = Coll(store).flag('Keep', 'status')
    store.execute('INSERT INTO copy_flag(copy_id, flag_id) VALUES(?, ?)', (copy_id, flag_id))
    store.commit()
    assert removal.in_use(store, copy_id)


@pytest.mark.parametrize('column,value', (
    ('condition', 'used'), ('storage_id', 1), ('place_id', 1),
    ('purchase_date', '2026-01-02'), ('purchase_price', '12.50'), ('purchase_currency', 'EUR'),
    ('note', 'Boxed'), ('current_value', '15.00'), ('current_value_currency', 'EUR'), ('rating', 3), ('build_state', 'built'),
    ('kept_copies', 2)))
def test_each_user_column_marks_copy_in_use(store, column, value):
    _no_foreign_keys(store)
    copy_id = _fresh_copy(store)
    if column in ('purchase_price', 'purchase_currency'):                 # the store requires the pair together
        store.execute('UPDATE main.copy SET purchase_price=?, purchase_currency=? WHERE id=?', ('12.50', 'EUR', copy_id))
    elif column in ('current_value', 'current_value_currency'):
        store.execute('UPDATE main.copy SET current_value=?, current_value_currency=? WHERE id=?', ('15.00', 'EUR', copy_id))
    else:
        store.execute(f'UPDATE main.copy SET {column}=? WHERE id=?', (value, copy_id))
    store.commit()
    assert removal.in_use(store, copy_id)


def test_pinned_and_manual_completeness_mark_copy_in_use(store):
    copy_id = _fresh_copy(store)
    store.execute('UPDATE main.copy SET pinned=1 WHERE id=?', (copy_id,))
    store.commit()
    assert removal.in_use(store, copy_id)
    store.execute("UPDATE main.copy SET pinned=0, completeness_source='manual' WHERE id=?", (copy_id,))
    store.commit()
    assert removal.in_use(store, copy_id)


def test_tag_flag_and_pull_label_alone_stay_free(store):
    tagged = _fresh_copy(store)
    labelled = _fresh_copy(store)
    flag_id = Coll(store).flag('Keep', 'tag')
    store.execute('INSERT INTO copy_flag(copy_id, flag_id) VALUES(?, ?)', (tagged, flag_id))
    store.execute("UPDATE main.copy SET checked_by='rebrickable' WHERE id=?", (labelled,))
    store.commit()
    assert not removal.in_use(store, tagged)
    assert not removal.in_use(store, labelled)


def test_fresh_copy_and_whitespace_note_stay_free(store):
    copy_id = _fresh_copy(store)
    store.execute("UPDATE main.copy SET note='   ' WHERE id=?", (copy_id,))
    store.commit()
    assert not removal.in_use(store, copy_id)


def test_undone_allocation_does_not_mark_copy_in_use(store):
    copy_id = _fresh_copy(store)
    _no_foreign_keys(store)
    item_id = store.execute('SELECT item_id FROM main.copy WHERE id=?', (copy_id,)).fetchone()[0]
    store.execute(
        "INSERT INTO allocation(confirm_id, order_id, line_id, qty, state, target_kind, kind, copy_id, item_id, color_id, created_at) "
        "VALUES('confirm-undone', 1, 1, 1, 'undone', 'copy', 'missing_part', ?, ?, 1, '2026-01-01T00:00:00.000Z')",
        (copy_id, item_id))
    store.commit()

    assert not removal.in_use(store, copy_id)
    count = store.execute('SELECT count(*) FROM main.copy WHERE archived_at IS NULL').fetchone()[0]
    plan = removal.plan_row(store, item_id, count)
    assert plan['removable'] and copy_id in plan['remove_ids']


def test_archived_status_flag_is_ignored(store):
    copy_id = _fresh_copy(store)
    flag_id = Coll(store).flag('Old', 'status')
    store.execute("UPDATE main.flag SET archived_at='2026-01-01T00:00:00.000Z' WHERE id=?", (flag_id,))
    store.execute('INSERT INTO copy_flag(copy_id, flag_id) VALUES(?, ?)', (copy_id, flag_id))
    store.commit()

    assert not removal.in_use(store, copy_id)
