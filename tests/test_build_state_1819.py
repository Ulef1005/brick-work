"""#1819: the build state of a copy, the core writes (`core/build_state.py`, `collection.save`, `core/add.py`). Invented data."""
import json
import sqlite3

import pytest

from brickwork.core import add, build_state, collection, errors
from brickwork.core import undo as undoing
from brickwork.store4.connect import SCHEMA_VERSION, upgrade
from tests.app4 import STAMP, coll, pair, table_digest, world  # noqa: F401  (the fixtures)
from tests.test_stand_ins_upgrade_1547 import make_412, version

SEALED = 'This copy is sealed'
LENT = 'Parts of this copy are lent · return them first'
BAD_STATES = ['sealed', 'parted_out', '', 'x', True, 1, ['built']]


def copy_row(coll, copy_id):
    return dict(coll.db.execute('SELECT * FROM main.copy WHERE id=?', (copy_id,)).fetchone())


def state_of(coll, copy_id):
    return copy_row(coll, copy_id)['build_state']


def events(coll):
    return coll.db.execute('SELECT count(*) FROM main.event').fetchone()[0]


def written(coll):
    """Everything a refused request must leave alone: every table's rows and the number of events."""
    return table_digest(coll.db), events(coll)


def lend(coll, donor, borrower):
    """An open lending of one red 3001 from the donor's line to the borrower's, by SQL."""
    db = coll.db
    donor_line, borrower_line = [
        db.execute('SELECT id FROM main.copy_part WHERE copy_id=? AND item_id=? AND color_id=? AND copy_figure_id IS NULL AND is_spare=0 AND retired_at IS NULL',
                   (copy_id, coll.item('parts', '3001'), coll.colour('4'))).fetchone()[0] for copy_id in (donor, borrower)]
    coll.sql('INSERT INTO main.copy_lending(copy_part_id, quantity, to_copy_part_id, lent_at) VALUES(?, ?, ?, ?)', (donor_line, 1, borrower_line, STAMP))
    assert db.execute('SELECT count(*) FROM main.copy_lending WHERE ended_at IS NULL').fetchone()[0] == 1


def lent_copy(coll):
    """A parted-out copy with one open lending, to a copy that misses the piece."""
    donor, borrower = coll.add_copy('1000-1', build_state='parted_out'), coll.add_copy('1000-1')
    coll.mark(borrower, '3001', '4', missing=1)
    lend(coll, donor, borrower)
    return donor


def as_old_receipt(coll, event_id):
    """Take `build_state` out of the rows of a receipt, as a version before the column wrote it. The log is append-only, so the triggers
    of the event table step aside for this one write."""
    db = coll.db
    guards = db.execute("SELECT name, sql FROM main.sqlite_master WHERE type='trigger' AND tbl_name='event'").fetchall()
    for guard in guards:
        db.execute(f'DROP TRIGGER main.{guard["name"]}')
    event = db.execute('SELECT old_value, new_value FROM main.event WHERE id=?', (event_id,)).fetchone()
    sides = []
    for text in (event['old_value'], event['new_value']):
        changes = json.loads(text)
        for change in changes:
            for row in change['rows']:
                del row['build_state']
        sides.append(json.dumps(changes))
    db.execute('UPDATE main.event SET old_value=?, new_value=? WHERE id=?', (*sides, event_id))
    for guard in guards:
        db.execute(guard['sql'])
    db.commit()


# ---------- shown ----------

@pytest.mark.parametrize('row,expected', [
    (dict(completeness='sealed', build_state=None), 'sealed'),
    (dict(completeness='sealed', build_state='built'), 'sealed'),
    *((dict(completeness='complete', build_state=state), state) for state in build_state.STATES),
    (dict(completeness=None, build_state=None), None),
    (dict(completeness='sealed'), 'sealed'),
    (dict(completeness='complete'), None),
    (dict(build_state='built'), 'built'),
    ({}, None)])
def test_shown_says_sealed_first_then_the_stored_state(row, expected):
    assert build_state.shown(row) == expected


def test_shown_reads_a_row_of_the_store(coll):
    copy_id = coll.add_copy('1000-1', build_state='in_progress')
    row = coll.db.execute('SELECT * FROM main.copy WHERE id=?', (copy_id,)).fetchone()
    assert isinstance(row, sqlite3.Row)
    assert build_state.shown(row) == 'in_progress'
    assert build_state.shown(coll.db.execute('SELECT id FROM main.copy WHERE id=?', (copy_id,)).fetchone()) is None


# ---------- one copy ----------

@pytest.mark.parametrize('before,after', [(None, 'built'), ('built', 'disassembled'), ('in_progress', None)])
def test_set_change_and_clear_each_with_undo(coll, before, after):
    copy_id = coll.add_copy('1000-1', build_state=before, updated_at=STAMP)
    was = table_digest(coll.db)
    event = build_state.set_one(coll.db, copy_id, after)
    row = copy_row(coll, copy_id)
    assert row['build_state'] == after and row['updated_at'] != STAMP
    undoing.undo_event(coll.db, event)
    row = copy_row(coll, copy_id)
    assert row['build_state'] == before and row['updated_at'] == STAMP
    assert table_digest(coll.db) == was


def test_the_state_a_copy_has_already_is_no_event(coll):
    copy_id = coll.add_copy('1000-1', build_state='built')
    was = written(coll)
    assert build_state.set_one(coll.db, copy_id, 'built') is None
    assert written(coll) == was


@pytest.mark.parametrize('state', ['built', None])
def test_a_sealed_copy_is_refused(coll, state):
    copy_id = coll.add_copy('1000-1', completeness='sealed')
    was = written(coll)
    with pytest.raises(ValueError, match=SEALED):
        build_state.set_one(coll.db, copy_id, state)
    assert written(coll) == was


@pytest.mark.parametrize('state', BAD_STATES)
def test_any_other_state_is_refused(coll, state):
    copy_id = coll.add_copy('1000-1', build_state='in_progress')
    was = written(coll)
    with pytest.raises(ValueError, match='Choose built, in progress or disassembled'):
        build_state.set_one(coll.db, copy_id, state)
    with pytest.raises(ValueError, match='Choose built, in progress or disassembled'):
        build_state.set_many(coll.db, [copy_id], state)
    assert written(coll) == was


# ---------- several copies ----------

def test_four_copies_make_one_event_and_one_undo_restores_all(coll):
    sealed = coll.add_copy('1000-1', completeness='sealed')
    built = coll.add_copy('1000-1', build_state='built')
    empty = coll.add_copy('1000-1')
    started = coll.add_copy('2070-1', build_state='in_progress')
    was, count = written(coll)
    result = build_state.set_many(coll.db, [started, sealed, built, empty], 'built')
    newest = coll.db.execute('SELECT max(id) FROM main.event').fetchone()[0]
    assert result == dict(event_id=newest, changed=[started, empty], skipped=[dict(copy_id=sealed, reason=SEALED)])
    assert events(coll) == count + 1
    assert [state_of(coll, i) for i in (started, sealed, built, empty)] == ['built', None, 'built', 'built']
    event = coll.db.execute('SELECT * FROM main.event WHERE id=?', (newest,)).fetchone()
    assert (event['entity_kind'], event['field']) == ('collection', 'save')
    for side in ('old_value', 'new_value'):
        [change] = json.loads(event[side])
        assert change['table'] == 'copy' and {r['id'] for r in change['rows']} == {started, empty}
    undoing.undo_event(coll.db, newest)
    assert table_digest(coll.db) == was


def test_nothing_to_change_writes_no_event(coll):
    built = [coll.add_copy('1000-1', build_state='built') for _ in range(2)]
    sealed = [coll.add_copy('1000-1', completeness='sealed') for _ in range(2)]
    was = written(coll)
    assert build_state.set_many(coll.db, built, 'built') == dict(event_id=None, changed=[], skipped=[])
    assert build_state.set_many(coll.db, sealed, 'built') == dict(event_id=None, changed=[], skipped=[dict(copy_id=i, reason=SEALED) for i in sealed])
    assert written(coll) == was


def test_a_wrong_list_of_copies_refuses_the_whole_request(coll):
    live, archived = coll.add_copy('1000-1'), coll.add_copy('1000-1', archived_at=STAMP)
    was = written(coll)
    for ids in ([live, 'unknown'], [live, archived]):
        with pytest.raises(ValueError, match='Instance is unavailable'):
            build_state.set_many(coll.db, ids, 'built')
    for ids in ([], [live, live], [live, 1], [live, [live]], (live,), live, None, [str(n) for n in range(2001)]):
        with pytest.raises(ValueError, match='Choose copies or loose stock'):
            build_state.set_many(coll.db, ids, 'built')
    assert written(coll) == was


# ---------- parted out ----------

@pytest.mark.parametrize('state', ['built', 'in_progress', 'disassembled', None])
def test_a_copy_with_lent_parts_is_skipped(coll, state):
    donor = lent_copy(coll)
    was = written(coll)
    assert build_state.set_many(coll.db, [donor], state) == dict(event_id=None, changed=[], skipped=[dict(copy_id=donor, reason=LENT)])
    with pytest.raises(ValueError, match=LENT):
        build_state.set_one(coll.db, donor, state)
    assert written(coll) == was


def test_a_copy_with_lent_parts_does_not_hold_up_the_others(coll):
    donor, other = lent_copy(coll), coll.add_copy('2070-1')
    before = copy_row(coll, donor)
    result = build_state.set_many(coll.db, [donor, other], 'built')
    assert result['changed'] == [other] and result['skipped'] == [dict(copy_id=donor, reason=LENT)]
    assert copy_row(coll, donor) == before and state_of(coll, other) == 'built'


@pytest.mark.parametrize('ended_as', ['returned', 'not_coming_back'])
def test_a_copy_can_be_built_again_once_its_lending_has_ended(coll, ended_as):
    donor = lent_copy(coll)
    coll.sql("UPDATE main.copy_lending SET ended_at='2026-12-24T00:00:00.000Z', ended_as=?", (ended_as,))
    assert build_state.set_one(coll.db, donor, 'built')
    assert state_of(coll, donor) == 'built'


def test_a_parted_out_copy_that_lent_nothing_can_be_built_again(coll):
    copy_id = coll.add_copy('1000-1', completeness='complete', build_state='parted_out')
    event = build_state.set_one(coll.db, copy_id, 'built')
    row = copy_row(coll, copy_id)
    assert row['build_state'] == 'built' and row['completeness'] == 'complete'
    undoing.undo_event(coll.db, event)
    assert state_of(coll, copy_id) == 'parted_out'


# ---------- collection.save ----------

def test_sealing_a_copy_clears_its_state_in_the_same_event(coll):
    copy_id = coll.add_copy('1000-1', completeness='complete', build_state='built')
    other = coll.add_copy('1000-1', build_state='built')
    was, count = written(coll)
    event = collection.save(coll.db, 'copy', [copy_id], dict(completeness='sealed'))
    row = copy_row(coll, copy_id)
    assert row['completeness'] == 'sealed' and row['build_state'] is None
    assert state_of(coll, other) == 'built'
    assert events(coll) == count + 1
    undoing.undo_event(coll.db, event)
    row = copy_row(coll, copy_id)
    assert row['completeness'] == 'complete' and row['build_state'] == 'built'
    assert table_digest(coll.db) == was


@pytest.mark.parametrize('data', [dict(note='On the shelf'), dict(completeness='complete')])
def test_another_save_keeps_the_state(coll, data):
    copy_id = coll.add_copy('1000-1', build_state='built')
    collection.save(coll.db, 'copy', [copy_id], data)
    assert state_of(coll, copy_id) == 'built'


def test_a_state_saved_with_other_fields_is_one_event_and_one_undo(coll):
    copy_id = coll.add_copy('1000-1', build_state='in_progress', note='Before')
    was, count = written(coll)
    event = collection.save(coll.db, 'copy', [copy_id], dict(build_state='built', note='After', rating=4))
    row = copy_row(coll, copy_id)
    assert (row['build_state'], row['note'], row['rating']) == ('built', 'After', 4)
    assert events(coll) == count + 1
    undoing.undo_event(coll.db, event)
    row = copy_row(coll, copy_id)
    assert (row['build_state'], row['note'], row['rating']) == ('in_progress', 'Before', None)
    assert table_digest(coll.db) == was


def test_an_empty_text_clears_the_state(coll):
    copy_id = coll.add_copy('1000-1', build_state='built')
    collection.save(coll.db, 'copy', [copy_id], dict(build_state=''))
    assert state_of(coll, copy_id) is None


def test_a_sealed_copy_is_opened_and_given_a_state_in_one_save(coll):
    copy_id = coll.add_copy('1000-1', completeness='sealed')
    was, count = written(coll)
    event = collection.save(coll.db, 'copy', [copy_id], dict(completeness='complete', build_state='in_progress'))
    row = copy_row(coll, copy_id)
    assert row['completeness'] == 'complete' and row['build_state'] == 'in_progress'
    assert events(coll) == count + 1
    undoing.undo_event(coll.db, event)
    row = copy_row(coll, copy_id)
    assert row['completeness'] == 'sealed' and row['build_state'] is None
    assert table_digest(coll.db) == was


@pytest.mark.parametrize('state', ['built', None])
def test_a_save_of_a_state_on_a_sealed_copy_is_refused(coll, state):
    copy_id, other = coll.add_copy('1000-1', completeness='sealed'), coll.add_copy('1000-1')
    was = written(coll)
    for ids in ([copy_id], [other, copy_id]):
        with pytest.raises(ValueError, match=SEALED):
            collection.save(coll.db, 'copy', ids, dict(build_state=state, note='Not kept'))
    assert written(coll) == was


def test_a_save_of_a_state_on_a_copy_with_lent_parts_is_refused(coll):
    donor = lent_copy(coll)
    was = written(coll)
    with pytest.raises(ValueError, match=LENT):
        collection.save(coll.db, 'copy', [donor], dict(build_state='built'))
    assert written(coll) == was


def test_a_copy_with_lent_parts_cannot_be_sealed(coll):
    donor = lent_copy(coll)
    was = written(coll)
    with pytest.raises(ValueError, match=LENT):
        collection.save(coll.db, 'copy', [donor], dict(completeness='sealed'))
    assert written(coll) == was


def test_a_copy_that_borrows_can_be_deleted_and_its_donor_cannot(coll):
    donor = lent_copy(coll)
    [lending] = [dict(r) for r in coll.db.execute('SELECT * FROM main.copy_lending')]
    borrower = coll.db.execute('SELECT copy_id FROM main.copy_part WHERE id=?', (lending['to_copy_part_id'],)).fetchone()[0]
    assert borrower != donor and lending['ended_at'] is None
    was = written(coll)
    with pytest.raises(ValueError, match=LENT):
        collection.save(coll.db, 'copy', [donor], {}, archive=True)
    assert written(coll) == was and copy_row(coll, donor)['archived_at'] is None
    event = collection.save(coll.db, 'copy', [borrower], {}, archive=True)
    assert copy_row(coll, borrower)['archived_at'] is not None
    assert [dict(r) for r in coll.db.execute('SELECT * FROM main.copy_lending')] == [lending]
    collection.undo(coll.db, event)
    assert copy_row(coll, borrower)['archived_at'] is None
    assert [dict(r) for r in coll.db.execute('SELECT * FROM main.copy_lending')] == [lending]
    assert table_digest(coll.db) == was[0]


# ---------- receipts from before the column ----------

def test_undo_of_a_receipt_written_before_the_column(coll, world):
    event = collection.save(coll.db, 'copy', [world.copy_a], dict(note='Changed'))
    as_old_receipt(coll, event)
    undoing.undo_event(coll.db, event)
    row = copy_row(coll, world.copy_a)
    assert row['note'] == 'Flea market' and row['build_state'] is None


def test_undo_after_the_upgrade_of_an_old_file(coll, world):
    event = collection.save(coll.db, 'copy', [world.copy_a], dict(note='Changed'))
    as_old_receipt(coll, event)
    path = coll.db.execute('PRAGMA database_list').fetchone()[2]
    make_412(path)
    assert version(path) == '4.12'
    assert upgrade(path) == SCHEMA_VERSION
    undoing.undo_event(coll.db, event)
    row = copy_row(coll, world.copy_a)
    assert row['note'] == 'Flea market' and row['build_state'] is None


# ---------- the Undo of Add ----------

def added_copy(coll):
    """One copy of a set nobody owns, added as the Add page does it. Returns (receipt event id, copy id)."""
    review = add.resolve(coll.db, [dict(item_id=coll.item('sets', '1000-2'))], 'owned')
    assert not review['unresolved']
    rows = add.validate_edits(coll.db, review['items'], [{}])
    [receipt] = add.confirm(coll.db, rows, batch='batch-1819', via='app')
    [copy_id] = receipt['copies']
    return receipt['event_id'], copy_id


@pytest.mark.parametrize('mark', [
    lambda db, copy_id: collection.save(db, 'copy', [copy_id], dict(rating=3)),
    lambda db, copy_id: build_state.set_one(db, copy_id, 'built')], ids=['rating', 'build_state'])
def test_undo_of_an_add_refuses_a_copy_with_a_mark(coll, mark):
    event, copy_id = added_copy(coll)
    mark(coll.db, copy_id)
    with pytest.raises(errors.UndoBlocked, match='Item changed · undo the later save first'):
        undoing.undo_event(coll.db, event)
    assert copy_row(coll, copy_id)['archived_at'] is None


def test_undo_of_an_add_archives_a_copy_without_a_mark(coll):
    event, copy_id = added_copy(coll)
    undoing.undo_event(coll.db, event)
    assert copy_row(coll, copy_id)['archived_at'] is not None


def test_an_add_receipt_from_before_the_column_still_reads(coll):
    copy_id = coll.add_copy('1000-1')
    old = {k: v for k, v in copy_row(coll, copy_id).items() if k != 'build_state'}
    assert add._copy_untouched(coll.db, copy_id, old)
    build_state.set_one(coll.db, copy_id, 'built')
    assert not add._copy_untouched(coll.db, copy_id, old)
