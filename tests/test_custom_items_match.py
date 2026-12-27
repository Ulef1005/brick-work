"""#1875 (slice of #13): matching an open line of a custom set's parts list reaches every live copy of the set."""
import pytest

from brickwork.core import collection, custom_match, errors, lending, undo
from brickwork.core.transaction import transaction
from brickwork.store4 import copies
from brickwork.store4 import custom_items as store
from tests.test_custom_items_import import (AS, NO_COLOUR, _colour, _copy, _count, _create, _item, _line, _part, _parts, _undo,  # noqa: F401
                                            db)
from tests.test_model_parts import world  # noqa: F401

TABLES = ('copy', 'copy_part', 'copy_figure', 'copy_flag', 'custom_item_line')
STAMP = '2026-01-01T00:00:00Z'


def _plate(db):
    return _part(db, '3023')


def _brick(db):
    return _part(db, '3001')


def _open(position, quantity, *, spare=False):
    return _line(position, None, quantity, spare=spare, state='unmatched')


def _setup(db, *lines, second=True):
    """A set with these lines and its copies."""
    made = _create(db, parts=_parts(*lines))
    ids = [made['copy_id']]
    if second:
        ids.append(copies.create_copy(db, made['item_id'], None, via='app')['copy']['id'])
    return made, ids


def _line_id(db, made, position):
    return db.execute('''SELECT l.id FROM main.custom_item_line l JOIN main.custom_item_version v ON v.id=l.version_id
                         WHERE v.item_id=? AND v.is_latest=1 AND l.position=?''', (made['item_id'], position)).fetchone()[0]


def _state_of(db, line_id):
    return tuple(db.execute('SELECT item_id, color_id, state FROM main.custom_item_line WHERE id=?', (line_id,)).fetchone())


def _lines(db, copy_id):
    """The live part rows of a copy by `(figure item or 0, item, colour, spare)`."""
    rows = db.execute('''SELECT coalesce(f.item_id, 0) AS figure, p.* FROM main.copy_part p
                         LEFT JOIN main.copy_figure f ON f.id=p.copy_figure_id WHERE p.copy_id=? AND p.retired_at IS NULL''', (copy_id,))
    return {(r['figure'], r['item_id'], r['color_id'], r['is_spare']): dict(r) for r in rows}


def _figures(db, copy_id):
    rows = db.execute('SELECT * FROM main.copy_figure WHERE copy_id=? AND retired_at IS NULL', (copy_id,))
    return {r['item_id']: dict(r) for r in rows}


def _sql(db, statement, *values):
    with transaction(db):
        db.execute(statement, values)


def _mark(db, row, **marks):
    _sql(db, f'UPDATE main.copy_part SET {", ".join(f"{name}=?" for name in marks)} WHERE id=?', *marks.values(), row['id'])


def _insert(db, table, **values):
    """A row with fillers for the other required columns."""
    columns = [dict(r) for r in db.execute(f'PRAGMA main.table_info({table})')]
    for column in columns:
        if column['name'] not in values and column['notnull'] and column['dflt_value'] is None:
            if not (column['pk'] and column['type'].upper() == 'INTEGER'):
                values[column['name']] = 0 if column['type'].upper() in ('INTEGER', 'INT') else STAMP
    names = [c['name'] for c in columns if c['name'] in values]
    _sql(db, f'INSERT INTO main.{table}({", ".join(names)}) VALUES({", ".join("?" for _ in names)})', *[values[n] for n in names])


def _flag(db, copy_id):
    find = "SELECT id FROM main.flag WHERE kind='status' AND name=? AND archived_at IS NULL"
    found = db.execute(find, (copies.CHECKED_FLAG,)).fetchone()
    if found is None:
        typed = {r['name']: r['type'].upper() for r in db.execute('PRAGMA main.table_info(flag)')}
        given = {} if typed['id'] == 'INTEGER' else {'id': 'checked-flag'}
        _insert(db, 'flag', kind='status', name=copies.CHECKED_FLAG, **given)
        found = db.execute(find, (copies.CHECKED_FLAG,)).fetchone()
    _insert(db, 'copy_flag', copy_id=copy_id, flag_id=found[0])


def _check_whole(db, copy_id, how):
    if how == 'flag':
        _flag(db, copy_id)
    else:
        _sql(db, "UPDATE main.copy SET checked_by='rebrickable' WHERE id=?", copy_id)


def _rows(db):
    """Every row of the tables a match writes, `updated_at` left out."""
    return {table: sorted(({k: v for k, v in dict(r).items() if k != 'updated_at'} for r in db.execute(f'SELECT * FROM main.{table}')),
                          key=repr) for table in TABLES}


def _restored(db, before):
    """The rows are those of `before`; a row inserted since may stay, retired."""
    current = _rows(db)
    for table in ('copy_part', 'copy_figure'):
        ids = {row['id'] for row in before[table]}
        current[table] = [row for row in current[table] if row['id'] in ids or row['retired_at'] is None]
    assert current == before


def _refused(kind, sentence, call):
    with pytest.raises(kind) as refused:
        call()
    assert str(refused.value) == sentence


@pytest.mark.parametrize('how', ['flag', 'checked_by'])
def test_confirm_reaches_every_copy_and_one_undo_takes_it_back(db, how):
    plate, brick = _plate(db), _brick(db)
    made, (first, second) = _setup(db, _line(0, plate, 2), _line(1, brick, 4, state='inferred'))
    plate_key, brick_key = (0, *plate, 0), (0, *brick, 0)
    _mark(db, _lines(db, second)[plate_key], missing=1, checked=1)
    _check_whole(db, first, how)
    other = _lines(db, second)[plate_key]
    before, events, line_id = _rows(db), _count(db, 'event'), _line_id(db, made, 1)
    done = custom_match.match(db, line_id, **AS)
    assert done == dict(line_id=line_id, item_id=made['item_id'], event_id=done['event_id'], copies=2, quantity=4)
    assert _count(db, 'event') == events + 1
    assert _state_of(db, line_id) == (*brick, 'matched')
    for copy_id in (first, second):
        row = _lines(db, copy_id)[brick_key]
        assert (row['quantity'], row['checked']) == (4, 0)
    assert _lines(db, first)[plate_key]['checked'] == 1
    assert _lines(db, second)[plate_key] == other
    assert not copies.is_checked(db, first)
    assert db.execute('SELECT count(*) FROM main.copy_flag WHERE copy_id=?', (first,)).fetchone()[0] == 0
    _undo(db, done['event_id'])
    _restored(db, before)


def test_missing_and_damaged_of_a_raised_row_stay(db):
    plate = _plate(db)
    made, (copy_id,) = _setup(db, _line(0, plate, 2), _open(1, 3), second=False)
    _mark(db, _lines(db, copy_id)[(0, *plate, 0)], missing=1, damaged=1, checked=1)
    custom_match.match(db, _line_id(db, made, 1), *plate, **AS)
    row = _lines(db, copy_id)[(0, *plate, 0)]
    assert (row['quantity'], row['missing'], row['damaged'], row['checked']) == (5, 1, 1, 0)


def test_the_same_part_sums_on_one_row_and_a_spare_stays_apart(db):
    plate = _plate(db)
    made, (copy_id,) = _setup(db, _line(0, plate, 2), _line(1, plate, 1, spare=True), _open(2, 3), _open(3, 4, spare=True), second=False)
    ids = {key: row['id'] for key, row in _lines(db, copy_id).items()}
    custom_match.match(db, _line_id(db, made, 2), *plate, **AS)
    assert {key: row['quantity'] for key, row in _lines(db, copy_id).items()} == {(0, *plate, 0): 5, (0, *plate, 1): 1}
    custom_match.match(db, _line_id(db, made, 3), *plate, **AS)
    assert {key: row['quantity'] for key, row in _lines(db, copy_id).items()} == {(0, *plate, 0): 5, (0, *plate, 1): 5}
    assert {key: row['id'] for key, row in _lines(db, copy_id).items()} == ids


def test_a_row_with_lent_pieces_and_a_copy_holding_them_are_raised_and_undone(db):
    plate = _plate(db)
    made, (donor, borrower) = _setup(db, _line(0, plate, 2), _open(1, 3))
    key = (0, *plate, 0)
    _mark(db, _lines(db, donor)[key], checked=1)
    lending.part_out(db, donor, 'keep')
    _mark(db, _lines(db, borrower)[key], missing=1)
    lending.lend(db, _lines(db, donor)[key]['id'], 1, to_copy_part_id=_lines(db, borrower)[key]['id'])
    before = _rows(db)
    done = custom_match.match(db, _line_id(db, made, 1), *plate, **AS)
    assert [_lines(db, c)[key]['quantity'] for c in (donor, borrower)] == [5, 5]
    assert lending.copy_has_open_lendings(db, donor) and lending.borrows_open(db, borrower)
    _undo(db, done['event_id'])
    _restored(db, before)


def test_a_new_row_whose_pieces_were_lent_cannot_be_undone(db):
    plate = _plate(db)
    made, (copy_id,) = _setup(db, _open(0, 3), second=False)
    done = custom_match.match(db, _line_id(db, made, 0), *plate, **AS)
    row = _lines(db, copy_id)[(0, *plate, 0)]
    _mark(db, row, checked=1)
    lending.part_out(db, copy_id, 'keep')
    lending.lend(db, row['id'], 1, to_loose=True)
    _mark(db, row, checked=0)                       # the row is as the match left it: only the lending stands in the way
    before = _rows(db)
    with pytest.raises(errors.UndoBlocked) as refused:
        _undo(db, done['event_id'])
    assert str(refused.value) in lending._TRIGGER_SENTENCES
    assert _rows(db) == before


def test_a_minifigure_arrives_with_its_parts_and_is_raised_in_proportion(db):
    figure, other = _item(db, 'fig-000001'), _item(db, 'fig-000002')
    made, (copy_id,) = _setup(db, _line(0, (other, NO_COLOUR), 1), _open(1, 2), _open(2, 1), second=False)
    start = _rows(db)
    untouched = _figures(db, copy_id)[other]
    first = custom_match.match(db, _line_id(db, made, 1), figure, **AS)
    assert _state_of(db, _line_id(db, made, 1)) == (figure, NO_COLOUR, 'matched')
    assert _figures(db, copy_id)[figure]['quantity'] == 2
    parts = {key: row for key, row in _lines(db, copy_id).items() if key[0] == figure}
    assert parts and all(row['quantity'] % 2 == 0 for row in parts.values())
    _mark(db, next(iter(parts.values())), missing=1, checked=1)
    between, stored = _rows(db), _figures(db, copy_id)[figure]
    second = custom_match.match(db, _line_id(db, made, 2), figure, **AS)
    raised = _figures(db, copy_id)[figure]
    assert raised['quantity'] == 3
    assert [raised[c] for c in ('id', 'inventory_source', 'inventory_version', 'inventory_digest')] == [
        stored[c] for c in ('id', 'inventory_source', 'inventory_version', 'inventory_digest')]
    after = _lines(db, copy_id)
    assert {key: after[key]['quantity'] for key in parts} == {key: row['quantity'] // 2 * 3 for key, row in parts.items()}
    assert all(after[key]['checked'] == 0 for key in parts)
    assert sum(after[key]['missing'] for key in parts) == 1
    assert _figures(db, copy_id)[other] == untouched
    _undo(db, second['event_id'])
    _restored(db, between)
    _mark(db, next(iter(parts.values())), missing=0, checked=0)
    _undo(db, first['event_id'])
    _restored(db, start)


def test_refuse_leaves_the_copies_and_can_be_undone(db):
    brick = _brick(db)
    made, _ = _setup(db, _line(0, brick, 4, state='inferred'))
    line_id, before = _line_id(db, made, 0), _rows(db)
    done = custom_match.refuse(db, line_id, **AS)
    assert done == dict(line_id=line_id, item_id=made['item_id'], event_id=done['event_id'])
    assert _state_of(db, line_id) == (None, None, 'unmatched')
    assert all(_rows(db)[table] == before[table] for table in TABLES if table != 'custom_item_line')
    _undo(db, done['event_id'])
    _restored(db, before)


def test_undo_of_refuse_is_refused_after_a_match(db):
    brick = _brick(db)
    made, _ = _setup(db, _line(0, brick, 4, state='inferred'))
    line_id = _line_id(db, made, 0)
    done = custom_match.refuse(db, line_id, **AS)
    custom_match.match(db, line_id, *brick, **AS)
    _refused(errors.UndoBlocked, collection.UNDO_CHANGED, lambda: _undo(db, done['event_id']))
    assert _state_of(db, line_id) == (*brick, 'matched')


def _new_row(db, copy_id):
    return _lines(db, copy_id)[(0, *_brick(db), 0)]


def _missing(db, made, ids):
    _mark(db, _new_row(db, ids[0]), missing=1)


def _checked(db, made, ids):
    _mark(db, _new_row(db, ids[1]), checked=1)


def _new_copy(db, made, ids):
    copies.create_copy(db, made['item_id'], None, via='app')


def _flagged(db, made, ids):
    _flag(db, ids[1])


def _pulled(db, made, ids):
    _sql(db, "UPDATE main.copy SET checked_by='rebrickable' WHERE id=?", ids[1])


def _archived(db, made, ids):
    _sql(db, 'UPDATE main.copy SET archived_at=? WHERE id=?', STAMP, ids[1])


def _unversioned(db, made, ids):
    _sql(db, 'UPDATE main.copy SET custom_version_id=NULL WHERE id=?', ids[1])


def _new_version(db, made, ids):
    with transaction(db):
        store.add_version(db, made['item_id'], _parts(_line(0, _plate(db), 1)), STAMP, made_from='edit')


def _removed(db, made, ids):
    with transaction(db):
        store.archive(db, made['item_id'], STAMP)


def _sealed(db, made, ids):
    _sql(db, "UPDATE main.copy SET completeness='sealed', completeness_source='manual' WHERE id=?", ids[1])


def _rematched(db, made, ids):
    _sql(db, "UPDATE main.custom_item_line SET state='inferred' WHERE version_id=? AND position=1", _copy(db, ids[0])['custom_version_id'])


@pytest.mark.parametrize('later', [_missing, _checked, _new_copy, _flagged, _pulled, _archived, _unversioned, _new_version, _removed,
                                   _rematched, _sealed])
def test_undo_is_refused_after_a_later_change(db, later):
    made, ids = _setup(db, _line(0, _plate(db), 2), _line(1, _brick(db), 4, state='inferred'))
    done = custom_match.match(db, _line_id(db, made, 1), **AS)
    later(db, made, ids)
    before = _rows(db)
    _refused(errors.UndoBlocked, collection.UNDO_CHANGED, lambda: _undo(db, done['event_id']))
    assert _rows(db) == before


def test_undo_is_refused_after_another_match_on_a_copy_that_was_checked_as_a_whole(db):
    made, ids = _setup(db, _line(0, _plate(db), 2), _open(1, 4), _open(2, 1, spare=True))
    _flag(db, ids[0])
    done = custom_match.match(db, _line_id(db, made, 1), *_brick(db), **AS)
    custom_match.match(db, _line_id(db, made, 2), *_plate(db), **AS)
    before = _rows(db)
    _refused(errors.UndoBlocked, collection.UNDO_CHANGED, lambda: _undo(db, done['event_id']))
    assert _rows(db) == before


def test_a_second_press_adds_nothing(db):
    plate = _plate(db)
    made, (copy_id,) = _setup(db, _open(0, 3), second=False)
    line_id, events = _line_id(db, made, 0), _count(db, 'event')
    done = custom_match.match(db, line_id, *plate, **AS)
    _refused(errors.Conflict, custom_match.ALREADY_MATCHED, lambda: custom_match.match(db, line_id, *plate, **AS))
    _refused(errors.Conflict, custom_match.ALREADY_MATCHED, lambda: custom_match.refuse(db, line_id, **AS))
    assert _lines(db, copy_id)[(0, *plate, 0)]['quantity'] == 3
    assert _count(db, 'event') == events + 1
    _undo(db, done['event_id'])
    before, events = _rows(db), _count(db, 'event')
    assert undo.undo_event(db, done['event_id'], **AS)['already_undone']
    assert (_rows(db), _count(db, 'event')) == (before, events)


def test_a_line_of_an_older_version_is_refused(db):
    made, _ = _setup(db, _line(0, _brick(db), 4, state='inferred'))
    line_id = _line_id(db, made, 0)
    _new_version(db, made, [])
    before = _rows(db)
    _refused(errors.Conflict, custom_match.OLD_VERSION, lambda: custom_match.match(db, line_id, **AS))
    _refused(errors.Conflict, custom_match.OLD_VERSION, lambda: custom_match.refuse(db, line_id, **AS))
    assert _rows(db) == before


@pytest.mark.parametrize('archived', [1, 2])
def test_an_archived_copy_is_not_changed(db, archived):
    plate = _plate(db)
    made, ids = _setup(db, _open(0, 3))
    for copy_id in ids[:archived]:
        _sql(db, 'UPDATE main.copy SET archived_at=? WHERE id=?', STAMP, copy_id)
    before, kept = _rows(db), [(_copy(db, c), _lines(db, c)) for c in ids[:archived]]
    done = custom_match.match(db, _line_id(db, made, 0), *plate, **AS)
    assert done['copies'] == len(ids) - archived
    assert [(_copy(db, c), _lines(db, c)) for c in ids[:archived]] == kept
    assert _state_of(db, _line_id(db, made, 0)) == (*plate, 'matched')
    _undo(db, done['event_id'])
    _restored(db, before)


def test_a_part_matched_again_after_undo_takes_the_retired_row(db):
    plate = _plate(db)
    made, (copy_id,) = _setup(db, _open(0, 3), second=False)
    line_id = _line_id(db, made, 0)
    done = custom_match.match(db, line_id, *plate, **AS)
    row_id = _lines(db, copy_id)[(0, *plate, 0)]['id']
    _undo(db, done['event_id'])
    custom_match.match(db, line_id, *plate, **AS)
    row = _lines(db, copy_id)[(0, *plate, 0)]
    assert (row['id'], row['quantity'], row['missing'], row['damaged'], row['checked']) == (row_id, 3, 0, 0, 0)


def test_a_minifigure_matched_again_after_undo_takes_the_retired_rows(db):
    figure = _item(db, 'fig-000001')
    made, (copy_id,) = _setup(db, _open(0, 2), second=False)
    line_id = _line_id(db, made, 0)
    done = custom_match.match(db, line_id, figure, **AS)
    figure_id = _figures(db, copy_id)[figure]['id']
    parts = {key: (row['id'], row['quantity']) for key, row in _lines(db, copy_id).items()}
    _undo(db, done['event_id'])
    assert (_figures(db, copy_id), _lines(db, copy_id)) == ({}, {})
    custom_match.match(db, line_id, figure, **AS)
    assert _figures(db, copy_id)[figure]['id'] == figure_id
    assert parts and {key: (row['id'], row['quantity']) for key, row in _lines(db, copy_id).items()} == parts


@pytest.mark.parametrize('order', [(0, 1), (1, 0)])
def test_two_independent_matches_are_undone_in_either_order(db, order):
    made, _ = _setup(db, _open(0, 3), _open(1, 4))
    before = _rows(db)
    done = [custom_match.match(db, _line_id(db, made, position), *part, **AS)
            for position, part in enumerate((_plate(db), _brick(db)))]
    for position in order:
        _undo(db, done[position]['event_id'])
    _restored(db, before)


def test_undo_is_refused_when_the_completeness_set_by_hand_changed(db):
    made, ids = _setup(db, _line(0, _brick(db), 4, state='inferred'))
    _sql(db, "UPDATE main.copy SET completeness='complete', completeness_source='manual' WHERE id=?", ids[1])
    done = custom_match.match(db, _line_id(db, made, 0), **AS)
    _sql(db, "UPDATE main.copy SET completeness='sealed' WHERE id=?", ids[1])
    before = _rows(db)
    _refused(errors.UndoBlocked, collection.UNDO_CHANGED, lambda: _undo(db, done['event_id']))
    assert _rows(db) == before


def test_two_lines_matched_to_the_same_part_are_undone_last_one_first(db):
    plate = _plate(db)
    made, (copy_id, _) = _setup(db, _open(0, 3), _open(1, 4))
    before = _rows(db)
    first, second = (custom_match.match(db, _line_id(db, made, position), *plate, **AS) for position in (0, 1))
    assert _lines(db, copy_id)[(0, *plate, 0)]['quantity'] == 7
    _refused(errors.UndoBlocked, collection.UNDO_CHANGED, lambda: _undo(db, first['event_id']))
    for done in (second, first):
        _undo(db, done['event_id'])
    _restored(db, before)


def test_a_live_figure_row_of_no_figures_is_filled(db):
    figure = _item(db, 'fig-000001')
    made, (copy_id,) = _setup(db, _open(0, 2), _open(1, 3), second=False)
    custom_match.match(db, _line_id(db, made, 0), figure, **AS)
    full = {key: row['quantity'] for key, row in _lines(db, copy_id).items()}
    _sql(db, 'UPDATE main.copy_part SET quantity=0 WHERE copy_id=?', copy_id)
    _sql(db, 'UPDATE main.copy_figure SET quantity=0 WHERE copy_id=?', copy_id)
    before = _rows(db)
    done = custom_match.match(db, _line_id(db, made, 1), figure, **AS)
    assert _figures(db, copy_id)[figure]['quantity'] == 3
    assert {key: row['quantity'] for key, row in _lines(db, copy_id).items()} == {key: n // 2 * 3 for key, n in full.items()}
    _undo(db, done['event_id'])
    _restored(db, before)


def test_a_colour_without_a_part_confirms_nothing(db):
    made, _ = _setup(db, _line(0, _brick(db), 4, state='inferred'))
    before = _rows(db)
    _refused(errors.ValidationFailed, custom_match.CHOOSE_PART,
             lambda: custom_match.match(db, _line_id(db, made, 0), color_id=_colour(db, '4'), **AS))
    assert _rows(db) == before


def test_a_wrong_answer_writes_nothing(db):
    made, _ = _setup(db, _open(0, 3))
    line_id, red = _line_id(db, made, 0), _colour(db, '4')
    brick = _item(db, '3001')
    before, events = _rows(db), _count(db, 'event')
    for kind, sentence, asked in (
            (errors.ValidationFailed, custom_match.CHOOSE_PART, (_item(db, '6081-1'), red)),
            (errors.ValidationFailed, custom_match.CHOOSE_COLOUR, (brick, 999999)),
            (errors.ValidationFailed, custom_match.CHOOSE_COLOUR, (brick, None)),
            (errors.Conflict, custom_match.NOT_INFERRED, ())):
        _refused(kind, sentence, lambda: custom_match.match(db, line_id, *asked, **AS))
    _refused(errors.Conflict, custom_match.NOT_INFERRED, lambda: custom_match.refuse(db, line_id, **AS))
    _refused(errors.NotFound, custom_match.LINE_GONE, lambda: custom_match.match(db, 999999, **AS))
    assert (_rows(db), _count(db, 'event')) == (before, events)


def test_a_line_of_a_removed_set_is_not_found(db):
    made = _create(db, parts=_parts(_open(0, 3)))
    line_id = _line_id(db, made, 0)
    _undo(db, made['event_id'])
    with pytest.raises(errors.NotFound):
        custom_match.match(db, line_id, *_plate(db), **AS)


def _statements(db, call):
    seen = []
    db.set_trace_callback(seen.append)
    try:
        call()
    finally:
        db.set_trace_callback(None)
    return len(seen)


def test_open_lines_are_those_of_live_sets_and_latest_versions(db):
    brick = _brick(db)
    harbour = _create(db, parts=_parts(_line(0, _plate(db), 2), _line(1, brick, 4, state='inferred'), _open(2, 5, spare=True)))
    anchor = _create(db, name='Anchor', number='MOC-200', parts=_parts(_open(0, 1)))
    gone = _create(db, name='Gone', number='MOC-300', parts=_parts(_open(0, 1)))
    _undo(db, gone['event_id'])
    found = custom_match.open_lines(db)
    assert [(x['id'], x['set_name'], x['set_number']) for x in found] == [
        (_line_id(db, anchor, 0), 'Anchor', 'MOC-200'), (_line_id(db, harbour, 1), 'Harbour', 'MOC-100'),
        (_line_id(db, harbour, 2), 'Harbour', 'MOC-100')]
    assert found[1] == dict(id=_line_id(db, harbour, 1), item_id=harbour['item_id'], set_name='Harbour', set_number='MOC-100',
                            state='inferred', raw_no='no-1', raw_color='4', raw_name='Line 1', quantity=4, is_spare=False,
                            suggested=dict(item_id=brick[0], color_id=brick[1]))
    assert (found[2]['suggested'], found[2]['is_spare']) == (None, True)
    assert custom_match.count_open(db) == 3
    counts = [_statements(db, lambda: custom_match.open_lines(db)), _statements(db, lambda: custom_match.count_open(db))]
    with transaction(db):
        store.add_version(db, harbour['item_id'], _parts(*(_open(n, 1) for n in range(20))), STAMP, made_from='edit')
    assert custom_match.count_open(db) == len(custom_match.open_lines(db)) == 21
    assert [_statements(db, lambda: custom_match.open_lines(db)), _statements(db, lambda: custom_match.count_open(db))] == counts == [1, 1]


def test_a_match_and_its_undo_store_the_derived_completeness(db):
    plate = _plate(db)
    made, (copy_id,) = _setup(db, _line(0, plate, 2), _open(1, 3), second=False)
    _mark(db, _lines(db, copy_id)[(0, *plate, 0)], checked=1)

    def force_wrong():
        _sql(db, "UPDATE main.copy SET completeness_source='derived', completeness='complete' WHERE id=?", copy_id)
        assert copies.derived_completeness(db, copy_id) == 'incomplete'

    def stored():
        return db.execute('SELECT completeness FROM main.copy WHERE id=?', (copy_id,)).fetchone()[0]

    force_wrong()
    done = custom_match.match(db, _line_id(db, made, 1), *_brick(db), **AS)
    assert stored() == copies.derived_completeness(db, copy_id) == 'incomplete'
    force_wrong()
    _undo(db, done['event_id'])
    assert stored() == copies.derived_completeness(db, copy_id) == 'incomplete'


@pytest.mark.parametrize('how', ['flag', 'checked_by'])
def test_undo_of_a_match_on_a_copy_checked_as_a_whole_with_every_row_marked(db, how):
    plate = _plate(db)
    made, (copy_id,) = _setup(db, _line(0, plate, 2), _open(1, 3), second=False)
    _mark(db, _lines(db, copy_id)[(0, *plate, 0)], checked=1)
    _check_whole(db, copy_id, how)
    before = _rows(db)
    done = custom_match.match(db, _line_id(db, made, 1), *_brick(db), **AS)
    assert not copies.is_checked(db, copy_id)
    _undo(db, done['event_id'])
    assert copies.is_checked(db, copy_id)
    _restored(db, before)


@pytest.mark.parametrize('how', ['flag', 'checked_by'])
def test_a_copy_checked_as_a_whole_with_lent_pieces_is_matched_and_undone(db, how):
    plate = _plate(db)
    made, (donor, borrower) = _setup(db, _line(0, plate, 2), _open(1, 3))
    key = (0, *plate, 0)
    _mark(db, _lines(db, donor)[key], checked=1)
    _check_whole(db, donor, how)
    lending.part_out(db, donor, 'keep')
    _mark(db, _lines(db, borrower)[key], missing=1)
    lending.lend(db, _lines(db, donor)[key]['id'], 1, to_copy_part_id=_lines(db, borrower)[key]['id'])
    before = _rows(db)
    done = custom_match.match(db, _line_id(db, made, 1), *plate, **AS)
    assert done['copies'] == 2
    assert [_lines(db, c)[key]['quantity'] for c in (donor, borrower)] == [5, 5]
    assert not copies.is_checked(db, donor)
    assert lending.copy_has_open_lendings(db, donor) and lending.borrows_open(db, borrower)
    _undo(db, done['event_id'])
    assert copies.is_checked(db, donor)
    assert lending.copy_has_open_lendings(db, donor) and lending.borrows_open(db, borrower)
    _restored(db, before)
