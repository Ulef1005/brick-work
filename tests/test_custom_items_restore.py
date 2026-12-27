"""#1940: a restored copy of a custom set gets the parts matched while it was removed."""
import json

import pytest

from brickwork.core import collection, custom_match, custom_version, errors, lending
from brickwork.store4 import copies
from tests.test_custom_items_import import AS, _copy, _item, _line, _parts, _undo, db  # noqa: F401
from tests.test_custom_items_match import (_brick, _check_whole, _figures, _line_id, _lines, _mark, _open, _plate, _refused,
                                           _restored, _rows, _setup, _sql)
from tests.test_model_parts import world  # noqa: F401

BACK = pytest.mark.parametrize('way', ['restore', 'undo'])


def _remove(db, *copy_ids):
    done = collection.save(db, 'copy', list(copy_ids), {}, archive=True)
    return done['event_id'] if isinstance(done, dict) else done


def _back(db, copy_id, removed, way):
    return collection.restore(db, 'copy', copy_id) if way == 'restore' else _undo(db, removed)


def _receipt(db, event_id):
    old_value, new_value, field = db.execute('SELECT old_value, new_value, field FROM main.event WHERE id=?', (event_id,)).fetchone()
    return json.loads(old_value), json.loads(new_value), field


def _without(row, *extra):
    return {k: v for k, v in row.items() if k not in {'id', 'copy_id', *extra} and not k.endswith('_at')}


def _figure_shape(db, copy_id, figure):
    parts = {key: _without(part, 'copy_figure_id', 'figure_key') for key, part in _lines(db, copy_id).items() if key[0] == figure}
    return _without(_figures(db, copy_id)[figure]), parts


def _lend_one(db, donor, borrower, key):
    _mark(db, _lines(db, donor)[key], checked=1)
    lending.part_out(db, donor, 'keep')
    _mark(db, _lines(db, borrower)[key], missing=1)
    lending.lend(db, _lines(db, donor)[key]['id'], 1, to_copy_part_id=_lines(db, borrower)[key]['id'])
    return db.execute('SELECT id FROM main.copy_lending').fetchone()[0]


@BACK
def test_a_part_matched_meanwhile_arrives_and_a_marked_line_stays(db, way):
    plate, brick = _plate(db), _brick(db)
    made, (first, second) = _setup(db, _line(0, plate, 2), _open(1, 3))
    plate_key, brick_key = (0, *plate, 0), (0, *brick, 0)
    _mark(db, _lines(db, first)[plate_key], missing=1, damaged=1, checked=1)
    kept = _lines(db, first)[plate_key]
    removed = _remove(db, first)
    custom_match.match(db, _line_id(db, made, 1), *brick, **AS)
    _back(db, first, removed, way)
    row = _lines(db, first)[brick_key]
    assert (row['quantity'], row['checked']) == (3, 0)
    assert _lines(db, first)[plate_key] == kept
    assert _lines(db, second)[brick_key]['quantity'] == 3


@BACK
def test_a_match_raises_an_existing_line_and_keeps_its_marks(db, way):
    plate = _plate(db)
    made, (first, _) = _setup(db, _line(0, plate, 2), _open(1, 3))
    key = (0, *plate, 0)
    _mark(db, _lines(db, first)[key], missing=1, damaged=1, checked=1)
    row_id = _lines(db, first)[key]['id']
    removed = _remove(db, first)
    custom_match.match(db, _line_id(db, made, 1), *plate, **AS)
    _back(db, first, removed, way)
    row = _lines(db, first)[key]
    assert (row['id'], row['quantity'], row['missing'], row['damaged'], row['checked']) == (row_id, 5, 1, 1, 0)


@BACK
def test_a_figure_matched_meanwhile_arrives_with_its_parts(db, way):
    figure = _item(db, 'fig-000001')
    made, (first, second) = _setup(db, _line(0, _plate(db), 1), _open(1, 2))
    removed = _remove(db, first)
    custom_match.match(db, _line_id(db, made, 1), figure, **AS)
    _back(db, first, removed, way)
    want = _figure_shape(db, second, figure)
    assert want[0]['quantity'] == 2 and want[1]
    assert _figure_shape(db, first, figure) == want


@BACK
@pytest.mark.parametrize('how', ['flag', 'checked_by'])
def test_a_copy_checked_as_a_whole_loses_that_mark_when_a_part_arrives(db, way, how):
    plate, brick = _plate(db), _brick(db)
    made, (first, _) = _setup(db, _line(0, plate, 2), _open(1, 3))
    _check_whole(db, first, how)
    removed = _remove(db, first)
    custom_match.match(db, _line_id(db, made, 1), *brick, **AS)
    _back(db, first, removed, way)
    assert _lines(db, first)[(0, *plate, 0)]['checked'] == 1
    assert _lines(db, first)[(0, *brick, 0)]['checked'] == 0
    assert db.execute('SELECT count(*) FROM main.copy_flag WHERE copy_id=?', (first,)).fetchone()[0] == 0
    assert _copy(db, first)['checked_by'] is None
    assert not copies.is_checked(db, first)


@BACK
@pytest.mark.parametrize('how', ['flag', 'checked_by'])
def test_a_copy_checked_as_a_whole_stays_checked_without_a_match(db, way, how):
    made, (first, _) = _setup(db, _line(0, _plate(db), 2), _open(1, 3))
    _check_whole(db, first, how)
    before = _rows(db)
    removed = _remove(db, first)
    event_id = _back(db, first, removed, way)
    assert copies.is_checked(db, first)
    assert _rows(db) == before
    if way == 'restore':
        old, new, _ = _receipt(db, event_id)
        assert {entry['table'] for entry in old} == {'copy'}
        assert {entry['table'] for entry in new} == {'copy'}


@BACK
def test_a_match_undone_meanwhile_adds_nothing(db, way):
    made, (first, _) = _setup(db, _line(0, _plate(db), 2), _open(1, 3))
    before = _rows(db)
    removed = _remove(db, first)
    done = custom_match.match(db, _line_id(db, made, 1), *_brick(db), **AS)
    _undo(db, done['event_id'])
    _back(db, first, removed, way)
    _restored(db, before)


@BACK
def test_the_live_second_copy_is_not_touched(db, way):
    brick = _brick(db)
    made, (first, second) = _setup(db, _line(0, _plate(db), 2), _open(1, 3))
    removed = _remove(db, first)
    custom_match.match(db, _line_id(db, made, 1), *brick, **AS)
    _mark(db, _lines(db, second)[(0, *brick, 0)], quantity=2, checked=1)      # a plan for this copy would raise it again
    copy_before, lines_before = _copy(db, second), _lines(db, second)
    _back(db, first, removed, way)
    assert (_copy(db, second), _lines(db, second)) == (copy_before, lines_before)


@BACK
def test_a_copy_of_an_older_version_stays_as_it_is(db, way):
    plate, brick = _plate(db), _brick(db)
    made, (first, _) = _setup(db, _line(0, plate, 2), _open(1, 3))
    version_id = _copy(db, first)['custom_version_id']
    lines_before = _lines(db, first)
    removed = _remove(db, first)
    custom_match.match(db, _line_id(db, made, 1), *brick, **AS)
    newer = dict(_parts(_line(0, plate, 2), _open(2, 4)), file_name='two.csv', digest='two-digest')
    custom_version.import_version(db, made['item_id'], newer, base_version_id=version_id, **AS)
    custom_match.match(db, _line_id(db, made, 2), *brick, **AS)
    _back(db, first, removed, way)
    assert _copy(db, first)['custom_version_id'] == version_id
    assert _lines(db, first) == lines_before


def test_undo_of_restore_and_a_second_restore(db):
    plate, brick, figure = _plate(db), _brick(db), _item(db, 'fig-000001')
    made, (first, _) = _setup(db, _line(0, plate, 2), _open(1, 3), _open(2, 4), _open(3, 1))
    removed = _remove(db, first)
    custom_match.match(db, _line_id(db, made, 1), *brick, **AS)
    custom_match.match(db, _line_id(db, made, 2), *plate, **AS)
    custom_match.match(db, _line_id(db, made, 3), figure, **AS)
    before = _rows(db)
    event_id = collection.restore(db, 'copy', first)
    brick_id = _lines(db, first)[(0, *brick, 0)]['id']
    plate_id = _lines(db, first)[(0, *plate, 0)]['id']
    figure_id = _figures(db, first)[figure]['id']
    figure_parts = {key: row['id'] for key, row in _lines(db, first).items() if key[0] == figure}
    assert figure_parts
    _undo(db, event_id)
    _restored(db, before)
    for table, row_id in (('copy_part', brick_id), ('copy_figure', figure_id), *(('copy_part', i) for i in figure_parts.values())):
        assert db.execute(f'SELECT retired_at FROM main.{table} WHERE id=?', (row_id,)).fetchone()[0] is not None
    again = collection.restore(db, 'copy', first)
    brick_row, plate_row = _lines(db, first)[(0, *brick, 0)], _lines(db, first)[(0, *plate, 0)]
    assert (brick_row['id'], brick_row['quantity'], brick_row['checked']) == (brick_id, 3, 0)
    assert (plate_row['id'], plate_row['quantity'], plate_row['checked']) == (plate_id, 6, 0)
    assert (_figures(db, first)[figure]['id'], _figures(db, first)[figure]['quantity']) == (figure_id, 1)
    assert {key: row['id'] for key, row in _lines(db, first).items() if key[0] == figure} == figure_parts
    assert all(row['checked'] == 0 for key, row in _lines(db, first).items() if key[0] == figure)
    _undo(db, again)
    _restored(db, before)


@pytest.mark.parametrize('how', ['flag', 'checked_by'])
def test_undo_of_restore_brings_back_the_whole_check(db, how):
    made, (first, _) = _setup(db, _line(0, _plate(db), 2), _open(1, 3))
    _check_whole(db, first, how)
    removed = _remove(db, first)
    custom_match.match(db, _line_id(db, made, 1), *_brick(db), **AS)
    before = _rows(db)
    event_id = collection.restore(db, 'copy', first)
    assert not copies.is_checked(db, first)
    _undo(db, event_id)
    _restored(db, before)
    if how == 'flag':
        assert db.execute('SELECT count(*) FROM main.copy_flag WHERE copy_id=?', (first,)).fetchone()[0] == 1
    else:
        assert _copy(db, first)['checked_by'] == 'rebrickable'


def test_undo_of_restore_is_refused_after_an_added_row_is_checked(db):
    brick = _brick(db)
    made, (first, _) = _setup(db, _line(0, _plate(db), 2), _open(1, 3))
    removed = _remove(db, first)
    custom_match.match(db, _line_id(db, made, 1), *brick, **AS)
    event_id = collection.restore(db, 'copy', first)
    _mark(db, _lines(db, first)[(0, *brick, 0)], checked=1)
    before = _rows(db)
    _refused(errors.UndoBlocked, collection.UNDO_CHANGED, lambda: _undo(db, event_id))
    assert _rows(db) == before


@BACK
def test_returned_lending_and_match_on_the_same_line(db, way):
    plate = _plate(db)
    made, (donor, borrower) = _setup(db, _line(0, plate, 2), _open(1, 3))
    key = (0, *plate, 0)
    lending_id = _lend_one(db, donor, borrower, key)
    removed = _remove(db, borrower)
    lending.end(db, [lending_id], 'returned')
    custom_match.match(db, _line_id(db, made, 1), *plate, **AS)
    before = _rows(db)
    event_id = _back(db, borrower, removed, way)
    row = _lines(db, borrower)[key]
    assert (row['quantity'], row['missing'], row['checked']) == (5, 1, 0)
    if way == 'restore':
        old, new, _ = _receipt(db, event_id)
        for side in (old, new):
            seen = set()
            for entry in side:
                if entry['table'] == 'copy_part':
                    ids = {r['id'] for r in entry['rows']}
                    assert not (seen & ids)
                    seen |= ids
        _undo(db, event_id)
        _restored(db, before)


@BACK
def test_returned_lending_and_a_new_line_matched_meanwhile(db, way):
    plate, brick = _plate(db), _brick(db)
    made, (donor, borrower) = _setup(db, _line(0, plate, 2), _open(1, 3))
    lending_id = _lend_one(db, donor, borrower, (0, *plate, 0))
    removed = _remove(db, borrower)
    lending.end(db, [lending_id], 'returned')
    custom_match.match(db, _line_id(db, made, 1), *brick, **AS)
    before = _rows(db)
    event_id = _back(db, borrower, removed, way)
    plate_row = _lines(db, borrower)[(0, *plate, 0)]
    brick_row = _lines(db, borrower)[(0, *brick, 0)]
    assert (plate_row['quantity'], plate_row['missing']) == (2, 1)
    assert (brick_row['quantity'], brick_row['checked']) == (3, 0)
    if way == 'restore':
        _undo(db, event_id)
        _restored(db, before)


@BACK
@pytest.mark.parametrize('missing', [0, 1])                        # with 1 the plan takes the missing piece, nothing goes to loose stock
def test_a_copy_whose_plan_would_take_something_away_is_left_alone(db, way, missing):
    plate, brick = _plate(db), _brick(db)
    made, (first, _) = _setup(db, _line(0, plate, 2), _open(1, 3))
    removed = _remove(db, first)
    custom_match.match(db, _line_id(db, made, 1), *brick, **AS)
    _sql(db, 'UPDATE main.copy_part SET quantity=quantity+1, missing=? WHERE id=?', missing, _lines(db, first)[(0, *plate, 0)]['id'])
    lines_before = _lines(db, first)
    _back(db, first, removed, way)
    assert _lines(db, first) == lines_before
    assert (0, *brick, 0) not in _lines(db, first)


@BACK
def test_an_ordinary_copy_is_restored_without_extra_entries(db, way):
    copy_id = copies.create_copy(db, _item(db, '6081-1'), {'source': 'rebrickable', 'version': 1}, via='app')['copy']['id']
    removed = _remove(db, copy_id)
    event_id = _back(db, copy_id, removed, way)
    if way == 'restore':
        old, new, _ = _receipt(db, event_id)
        assert [entry['table'] for entry in old] == ['copy']
        assert [entry['table'] for entry in new] == ['copy']
    else:
        new_value, old_value = db.execute('SELECT new_value, old_value FROM main.event ORDER BY id DESC LIMIT 1').fetchone()
        assert 'returned' not in (new_value or '') and 'returned' not in (old_value or '')


def test_the_closing_event_of_an_undo_holds_the_written_rows(db):
    brick = _brick(db)
    made, (first, _) = _setup(db, _line(0, _plate(db), 2), _open(1, 3))
    removed = _remove(db, first)
    custom_match.match(db, _line_id(db, made, 1), *brick, **AS)
    _undo(db, removed)
    values = db.execute('SELECT old_value, new_value FROM main.event ORDER BY id DESC LIMIT 1').fetchone()
    [context] = [found for found in (json.loads(value or 'null') for value in values) if found and 'returned' in found]
    assert context['undoes'] == removed
    entries = [(e['table'], e['old'], e['new']) if isinstance(e, dict) else e for e in context['returned']]
    assert {table for table, _, _ in entries} == {'copy_part'}
    assert [row for _, old, _ in entries for row in old] == []
    [written] = [row for _, _, new in entries for row in new]
    assert (written['id'], written['quantity']) == (_lines(db, first)[(0, *brick, 0)]['id'], 3)


def test_one_undo_fills_both_copies_removed_together(db):
    plate = _plate(db)
    made, (first, second) = _setup(db, _open(0, 3))
    removed = _remove(db, first, second)
    custom_match.match(db, _line_id(db, made, 0), *plate, **AS)
    _undo(db, removed)
    for copy_id in (first, second):
        row = _lines(db, copy_id)[(0, *plate, 0)]
        assert (row['quantity'], row['checked']) == (3, 0)
