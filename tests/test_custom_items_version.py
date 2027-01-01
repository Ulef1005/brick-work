"""#1876 (slice of #13): importing a new version of a custom set's parts list, store and core."""
from collections import Counter
import random

import pytest

from brickwork.core import collection, custom_items, custom_match, custom_version, errors, lending, undo, workbench
from brickwork.core.transaction import transaction
from brickwork.store4 import copies, fetched, identity
from brickwork.store4 import custom_version as store
from tests.test_custom_items_import import (AS, NO_COLOUR, _colour, _copy, _create, _item, _line, _part, _parts, _undo,  # noqa: F401
                                            _versions, db)
from tests.test_custom_items_match import (STAMP, _brick, _check_whole, _figures, _insert, _line_id, _lines, _mark, _plate, _refused,
                                           _rows, _sql, _state_of)
from tests.test_model_parts import world  # noqa: F401


def _leg(db):
    return _part(db, '970c03')


def _list(digest, *entries):
    """A parts list of `(part, quantity[, spare])`; the number as read names the part, so it stays with it from list to list."""
    lines = []
    for position, (part, quantity, *spare) in enumerate(entries):
        line = _line(position, part, quantity, spare=bool(spare and spare[0]))
        lines.append(dict(line, raw_no=f'{part[0]}-{part[1]}'))
    return dict(_parts(*lines), digest=digest)


def _setup(db, *entries, second=False):
    """A set with this list and its copies."""
    made = _create(db, parts=_list('one', *entries))
    ids = [made['copy_id']]
    if second:
        ids.append(copies.create_copy(db, made['item_id'], None, via='app')['copy']['id'])
    return made, ids


def _pieces(db):
    """Pieces by (item, colour) on live copies (stand-ins included) and in live loose stock (loose figures included)."""
    total = Counter()
    for sql in ('''SELECT p.item_id, p.color_id, p.quantity - CASE WHEN f.id IS NULL THEN p.missing
                          ELSE max(p.missing, coalesce(f.missing * (p.quantity / f.quantity), 0)) END
                   FROM main.copy_part p JOIN main.copy c ON c.id=p.copy_id LEFT JOIN main.copy_figure f ON f.id=p.copy_figure_id
                   WHERE p.retired_at IS NULL AND c.archived_at IS NULL''',
                '''SELECT s.item_id, s.color_id, s.quantity FROM main.copy_part_substitute s JOIN main.copy_part p ON p.id=s.copy_part_id
                   JOIN main.copy c ON c.id=p.copy_id WHERE p.retired_at IS NULL AND c.archived_at IS NULL''',
                "SELECT item_id, color_id, quantity FROM main.stock WHERE kind='part' AND archived_at IS NULL",
                '''SELECT p.item_id, p.color_id, p.quantity - p.missing FROM main.stock_part p JOIN main.stock s ON s.id=p.stock_id
                   WHERE p.retired_at IS NULL AND s.archived_at IS NULL'''):
        for item, colour, quantity in db.execute(sql):
            total[item, colour] += quantity
    return +total


def _import(db, made, parts, added=None, choices=None):
    """Compare, check that nothing was written, import, check that the comparison told the truth and that no piece was lost."""
    total, changes, dump = _pieces(db), db.total_changes, list(db.iterdump())
    shown = custom_version.compare(db, made['item_id'], parts, choices)
    assert (db.total_changes, list(db.iterdump())) == (changes, dump)
    done = custom_version.import_version(db, made['item_id'], parts, choices=choices, base_version_id=shown['base_version_id'], **AS)
    assert done['copies'] == shown['copies']
    assert _pieces(db) == total + Counter(added or {})
    return shown, done


def _counts(done, copy_id):
    [found] = [entry for entry in done['copies'] if entry['copy_id'] == copy_id]
    return {key: value for key, value in found.items() if key not in ('copy_id', 'label')}


def _expect(**values):
    return dict(dict(lines_kept=0, lines_to_check=0, pieces_to_check=0, usable=0, damaged=0, figures=0, never_checked=0), **values)


def _row(db, copy_id, part, spare=0, figure=0):
    return _lines(db, copy_id).get((figure, *part, spare))


def _marks(row):
    return row['quantity'], row['missing'], row['damaged'], row['checked']


def _loose(db):
    """`{(item, colour, condition, storage): pieces}` of the live loose parts."""
    return {(r['item_id'], r['color_id'], r['condition'], r['storage_id']): r['quantity']
            for r in db.execute("SELECT * FROM main.stock WHERE kind='part' AND archived_at IS NULL")}


def _storage(db, name):
    table = next(r['table'] for r in db.execute('PRAGMA main.foreign_key_list(copy)') if r['from'] == 'storage_id')
    typed = {r['name']: r['type'].upper() for r in db.execute(f'PRAGMA main.table_info({table})')}
    given = {} if typed['id'] == 'INTEGER' else {'id': name}
    if 'name' in typed:
        given['name'] = name
    _insert(db, table, **given)
    return db.execute(f'SELECT id FROM main.{table} ORDER BY rowid DESC LIMIT 1').fetchone()[0]


def _stand_in(db, row, part, quantity):
    with transaction(db):                                       # a stand-in names an item of the collection
        identity.project_all(db, [part[0]], [part[1]])
    _insert(db, 'copy_part_substitute', copy_part_id=row['id'], item_id=part[0], color_id=part[1], quantity=quantity)


def _listing(monkeypatch, parts, source='rebrickable', digest='first'):
    """Today's list of every figure; `parts` is `((item, colour), pieces of one figure)`."""
    held = {(*part, 0): each for part, each in parts}
    known = source != 'none'
    monkeypatch.setattr(copies, '_figure_target', lambda _db, item, quantity: copies.FigureTarget(
        item, quantity, source, version=1 if known else None, digest=digest if known else None, parts=dict(held)))


# ---------- the lines of a copy ----------

def test_an_unchanged_line_keeps_its_marks_and_a_raised_one_needs_a_check(db):
    plate, brick = _plate(db), _brick(db)
    made, (copy_id,) = _setup(db, (plate, 4), (brick, 2))
    _mark(db, _row(db, copy_id, plate), missing=1, damaged=1, checked=1)
    _mark(db, _row(db, copy_id, brick), missing=1, checked=1)
    kept = _row(db, copy_id, plate)
    _, done = _import(db, made, _list('two', (plate, 4), (brick, 5)), added={brick: 3})
    assert _row(db, copy_id, plate) == kept
    assert _marks(_row(db, copy_id, brick)) == (5, 1, 0, 0)
    assert _counts(done, copy_id) == _expect(lines_kept=1, lines_to_check=1, pieces_to_check=5)
    assert _copy(db, copy_id)['custom_version_id'] == done['version_id']


def test_a_new_line_is_added_unchecked(db):
    plate, brick = _plate(db), _brick(db)
    made, (copy_id,) = _setup(db, (plate, 4))
    shown, done = _import(db, made, _list('two', (plate, 4), (brick, 3)), added={brick: 3})
    assert _marks(_row(db, copy_id, brick)) == (3, 0, 0, 0)
    assert _counts(done, copy_id) == _expect(lines_kept=1, lines_to_check=1, pieces_to_check=3)
    assert (shown['new']['lines'], shown['new']['pieces'], shown['unchanged']) == (1, 3, dict(lines=1, pieces=4))


def test_the_comparison_names_what_differs(db):
    plate, brick, leg = _plate(db), _brick(db), _leg(db)
    made, _ = _setup(db, (plate, 4), (brick, 2))
    shown = custom_version.compare(db, made['item_id'], _list('two', (plate, 1), (leg, 5)))
    assert [(shown[g]['lines'], shown[g]['pieces']) for g in ('new', 'different', 'removed')] == [(1, 5), (1, 3), (1, 2)]
    assert shown['unchanged'] == dict(lines=0, pieces=0)
    [entry] = shown['different']['entries']
    assert (entry['item']['id'], entry['item']['color']['id'], entry['is_spare'], entry['before'], entry['after']) == (*plate, False, 4, 1)
    assert set(entry['item']) == {'id', 'kind', 'number', 'name', 'color'}
    assert (shown['matched']['lines'], shown['matched']['parts'], shown['base_version_id']) == (2, 6, _versions(db, made['item_id'])[0]['id'])


@pytest.mark.parametrize('quantity, missing, damaged, new, left_missing, left_damaged, used, hurt', [
    (4, 3, 0, 2, 1, 0, 0, 0),
    (6, 1, 0, 2, 0, 0, 3, 0),
    (6, 1, 2, 4, 0, 1, 0, 1),
    (6, 1, 2, 1, 0, 0, 2, 2),
])
def test_a_lower_quantity_takes_missing_pieces_first_then_damaged_ones(db, quantity, missing, damaged, new, left_missing, left_damaged,
                                                                       used, hurt):
    plate = _plate(db)
    made, (copy_id,) = _setup(db, (plate, quantity))
    _mark(db, _row(db, copy_id, plate), missing=missing, damaged=damaged, checked=1)
    _, done = _import(db, made, _list('two', (plate, new)))
    assert _marks(_row(db, copy_id, plate)) == (new, left_missing, left_damaged, 0)
    assert _loose(db) == {(*plate, condition, None): n for condition, n in (('used', used), ('damaged', hurt)) if n}
    assert _counts(done, copy_id) == _expect(lines_to_check=1, pieces_to_check=new, usable=used, damaged=hurt)


def test_a_removed_line_moves_what_is_there_into_the_copys_storage(db):
    plate, brick = _plate(db), _brick(db)
    made, (copy_id,) = _setup(db, (plate, 2), (brick, 4))
    shelf = _storage(db, 'shelf')
    _sql(db, 'UPDATE main.copy SET storage_id=? WHERE id=?', shelf, copy_id)
    _mark(db, _row(db, copy_id, brick), missing=1, damaged=1, checked=1)
    row_id = _row(db, copy_id, brick)['id']
    _, done = _import(db, made, _list('two', (plate, 2)))
    assert _row(db, copy_id, brick) is None
    held = db.execute('SELECT quantity, missing, damaged, checked, retired_at FROM main.copy_part WHERE id=?', (row_id,)).fetchone()
    assert (tuple(held)[:4], held['retired_at'] is not None) == ((4, 1, 1, 1), True)
    assert _loose(db) == {(*brick, 'used', shelf): 2, (*brick, 'damaged', shelf): 1}
    assert _counts(done, copy_id) == _expect(lines_kept=1, usable=2, damaged=1)


def test_an_unchecked_spare_line_moves_and_counts_as_never_checked(db):
    plate = _plate(db)
    made, (copy_id,) = _setup(db, (plate, 2), (plate, 1, True))
    _, done = _import(db, made, _list('two', (plate, 2)))
    assert _row(db, copy_id, plate, spare=1) is None
    assert _loose(db) == {(*plate, 'used', None): 1}
    assert _counts(done, copy_id) == _expect(lines_kept=1, usable=1, never_checked=1)


def test_a_line_that_comes_back_has_no_marks(db):
    plate, brick = _plate(db), _brick(db)
    made, (copy_id,) = _setup(db, (plate, 2), (brick, 4))
    _mark(db, _row(db, copy_id, brick), missing=1, damaged=1, checked=1)
    row_id = _row(db, copy_id, brick)['id']
    _import(db, made, _list('two', (plate, 2)))
    _import(db, made, _list('three', (plate, 2), (brick, 4)), added={brick: 4})
    row = _row(db, copy_id, brick)
    assert (row['id'], *_marks(row)) == (row_id, 4, 0, 0, 0)


@pytest.mark.parametrize('new, back_newer, back_older, kept', [(4, 1, 0, [1, 1]), (3, 2, 0, [1]), (0, 2, 1, [])])
def test_stand_ins_above_the_new_missing_count_go_back_newest_first(db, new, back_newer, back_older, kept):
    plate, brick, leg = _plate(db), _brick(db), _leg(db)
    newer = (brick[0], _colour(db, '1'))
    made, (copy_id,) = _setup(db, (plate, 5), (leg, 1))
    _mark(db, _row(db, copy_id, plate), missing=3, checked=1)
    row = _row(db, copy_id, plate)
    _stand_in(db, row, brick, 1)
    _stand_in(db, row, newer, 2)
    entries = [(leg, 1)] + ([(plate, new)] if new else [])
    _import(db, made, _list('two', *entries))
    assert [r[0] for r in db.execute('SELECT quantity FROM main.copy_part_substitute ORDER BY id')] == kept
    loose = _loose(db)
    assert loose.get((*newer, 'used', None), 0) == back_newer
    assert loose.get((*brick, 'used', None), 0) == back_older


@pytest.mark.parametrize('how', ['flag', 'checked_by'])
def test_a_copy_checked_as_a_whole_marks_its_unchanged_lines(db, how):
    plate, brick = _plate(db), _brick(db)
    made, (copy_id,) = _setup(db, (plate, 2), (brick, 4))
    _check_whole(db, copy_id, how)
    _, done = _import(db, made, _list('two', (plate, 2), (brick, 2)))
    assert _row(db, copy_id, plate)['checked'] == 1
    assert _row(db, copy_id, brick)['checked'] == 0
    assert not copies.is_checked(db, copy_id)
    assert _copy(db, copy_id)['checked_by'] is None
    assert db.execute('SELECT count(*) FROM main.copy_flag WHERE copy_id=?', (copy_id,)).fetchone()[0] == 0
    assert _counts(done, copy_id) == _expect(lines_kept=1, lines_to_check=1, pieces_to_check=2, usable=2)


def test_the_derived_completeness_is_stored_again(db):
    plate, brick = _plate(db), _brick(db)
    made, (copy_id,) = _setup(db, (plate, 2))
    _sql(db, "UPDATE main.copy SET completeness_source='derived', completeness='complete' WHERE id=?", copy_id)
    _import(db, made, _list('two', (plate, 2), (brick, 1)), added={brick: 1})
    assert _copy(db, copy_id)['completeness'] == 'incomplete'


def test_two_copies_move_their_parts_into_their_own_storage(db):
    plate, brick = _plate(db), _brick(db)
    made, ids = _setup(db, (plate, 2), (brick, 4), second=True)
    shelves = [_storage(db, 'left'), _storage(db, 'right')]
    for copy_id, shelf in zip(ids, shelves):
        _sql(db, 'UPDATE main.copy SET storage_id=? WHERE id=?', shelf, copy_id)
    _, done = _import(db, made, _list('two', (plate, 2)))
    assert _loose(db) == {(*brick, 'used', shelf): 4 for shelf in shelves}
    assert sorted(entry['copy_id'] for entry in done['copies']) == sorted(ids)


def test_a_set_without_a_copy_gets_the_version_only(db):
    plate = _plate(db)
    made, (copy_id,) = _setup(db, (plate, 2))
    _sql(db, 'UPDATE main.copy SET archived_at=? WHERE id=?', STAMP, copy_id)
    _, done = _import(db, made, _list('two', (plate, 3)))
    assert done['copies'] == []
    assert [(v['seq'], v['is_latest']) for v in _versions(db, made['item_id'])] == [(1, 0), (2, 1)]


def test_the_first_list_fills_the_copy(db):
    plate = _plate(db)
    made = _create(db)
    shown, done = _import(db, made, _list('one', (plate, 2)), added={plate: 2})
    assert shown['base_version_id'] is None
    assert _marks(_row(db, made['copy_id'], plate)) == (2, 0, 0, 0)
    assert _copy(db, made['copy_id'])['custom_version_id'] == done['version_id']


def test_an_archived_copy_is_left_alone_and_reached_after_its_restore(db):
    plate, brick = _plate(db), _brick(db)
    made, (first, second) = _setup(db, (plate, 2), (brick, 4), second=True)
    _sql(db, 'UPDATE main.copy SET archived_at=? WHERE id=?', STAMP, second)
    kept = _copy(db, second), _lines(db, second)
    _import(db, made, _list('two', (plate, 2)))
    assert (_copy(db, second), _lines(db, second)) == kept
    _sql(db, 'UPDATE main.copy SET archived_at=NULL WHERE id=?', second)
    _, done = _import(db, made, _list('three', (plate, 3)), added={plate: 2})
    assert _copy(db, second)['custom_version_id'] == done['version_id']
    assert _row(db, second, brick) is None
    assert _row(db, second, plate)['quantity'] == 3
    assert _row(db, first, plate)['quantity'] == 3


# ---------- figures ----------

def _figure_set(db, monkeypatch, number=2):
    plate, brick, figure = _plate(db), _brick(db), _item(db, 'fig-000001')
    _listing(monkeypatch, [(plate, 2), (brick, 1)])
    made, (copy_id,) = _setup(db, ((figure, NO_COLOUR), number))
    return made, copy_id, figure, plate, brick


def test_a_removed_figure_goes_to_loose_stock_with_its_marks(db, monkeypatch):
    made, copy_id, figure, plate, _ = _figure_set(db, monkeypatch)
    _mark(db, _row(db, copy_id, plate, figure=figure), damaged=1, checked=1)
    other = _leg(db)
    _, done = _import(db, made, _list('two', (other, 1)), added={other: 1})
    assert _figures(db, copy_id) == {}
    assert [tuple(r) for r in db.execute("SELECT item_id, quantity FROM main.stock WHERE kind='minifigure' AND archived_at IS NULL")] == [
        (figure, 1), (figure, 1)]
    assert tuple(db.execute('SELECT sum(damaged), sum(quantity) FROM main.stock_part').fetchone()) == (1, 6)
    assert _counts(done, copy_id) == _expect(lines_to_check=1, pieces_to_check=1, figures=2)


@pytest.mark.parametrize('new, loose', [(1, 0), (0, 1)])
def test_the_missing_figure_is_removed_first(db, monkeypatch, new, loose):
    made, copy_id, figure, plate, brick = _figure_set(db, monkeypatch)
    _sql(db, 'UPDATE main.copy_figure SET missing=1 WHERE copy_id=?', copy_id)
    _mark(db, _row(db, copy_id, plate, figure=figure), missing=2)
    _mark(db, _row(db, copy_id, brick, figure=figure), missing=1)
    leg = _leg(db)
    entries = [(leg, 1)] + ([((figure, NO_COLOUR), new)] if new else [])
    _, done = _import(db, made, _list('two', *entries), added={leg: 1})
    assert _counts(done, copy_id)['figures'] == loose
    assert db.execute("SELECT count(*) FROM main.stock WHERE kind='minifigure' AND archived_at IS NULL").fetchone()[0] == loose
    if new:
        assert (_figures(db, copy_id)[figure]['quantity'], _figures(db, copy_id)[figure]['missing']) == (1, 0)
        assert [_marks(_row(db, copy_id, part, figure=figure))[:2] for part in (plate, brick)] == [(2, 0), (1, 0)]


def test_a_changed_figure_list_reaches_the_component_rows(db, monkeypatch):
    made, copy_id, figure, plate, brick = _figure_set(db, monkeypatch)
    leg = _leg(db)
    _mark(db, _row(db, copy_id, plate, figure=figure), missing=1, damaged=1, checked=1)
    _listing(monkeypatch, [(plate, 1), (leg, 3)], digest='second')
    _, done = _import(db, made, _list('two', ((figure, NO_COLOUR), 2)), added={leg: 6})
    assert _marks(_row(db, copy_id, plate, figure=figure)) == (2, 0, 0, 0)
    assert _row(db, copy_id, brick, figure=figure) is None
    assert _marks(_row(db, copy_id, leg, figure=figure)) == (6, 0, 0, 0)
    assert _figures(db, copy_id)[figure]['inventory_digest'] == 'second'
    assert _loose(db) == {(*brick, 'used', None): 2, (*plate, 'damaged', None): 1}
    assert _counts(done, copy_id) == _expect(lines_to_check=1, pieces_to_check=2, usable=2, damaged=1, never_checked=2)


def test_an_unknown_figure_list_keeps_the_component_rows(db, monkeypatch):
    made, copy_id, figure, _, _ = _figure_set(db, monkeypatch)
    before = _lines(db, copy_id), _figures(db, copy_id)
    _listing(monkeypatch, [], source='none')
    _, done = _import(db, made, _list('two', ((figure, NO_COLOUR), 2)))
    assert (_lines(db, copy_id), _figures(db, copy_id)) == before
    assert _counts(done, copy_id) == _expect(lines_kept=1)


@pytest.mark.parametrize('q, m, each, s, d, n, new_each, marks, figure_missing, used, hurt, figure_parts, added', [
    (2, 1, 3, 4, 0, 2, 1, (2, 1, 0, 0), 1, 1, 0, None, 0),
    (2, 1, 3, 3, 1, 2, 1, (2, 1, 0, 0), 1, 1, 1, None, 0),
    (2, 1, 2, 3, 0, 3, 1, (3, 2, 0, 0), 1, 0, 0, None, 0),
    (2, 1, 2, 2, 1, 3, 1, (3, 1, 1, 0), 1, 0, 0, None, 0),
    (2, 1, 3, 4, 0, 6, 1, (6, 4, 0, 0), 1, 0, 0, None, 0),
    (2, 1, 3, 3, 1, 6, 1, (6, 3, 1, 0), 1, 0, 0, None, 0),
    (2, 1, 1, 1, 1, 3, 3, (9, 1, 1, 0), 1, 0, 0, None, 5),
    (2, 0, 1, 1, 0, 1, 2, (2, 0, 0, 0), 0, 0, 0, (1, 1, 0), 1),
    (2, 0, 1, 0, 1, 1, 2, (2, 0, 0, 0), 0, 0, 0, (1, 0, 1), 1),
    (2, 0, 3, 1, 1, 1, 1, (1, 0, 0, 0), 0, 2, 0, (3, 1, 1), 0),
])
def test_no_piece_is_lost_when_a_figures_number_and_list_change(db, monkeypatch, q, m, each, s, d, n, new_each, marks, figure_missing,
                                                                 used, hurt, figure_parts, added):
    plate, figure = _plate(db), _item(db, 'fig-000001')
    _listing(monkeypatch, [(plate, each)])
    made, (copy_id,) = _setup(db, ((figure, NO_COLOUR), q))
    _sql(db, 'UPDATE main.copy_figure SET missing=? WHERE copy_id=?', m, copy_id)
    _mark(db, _row(db, copy_id, plate, figure=figure), missing=s, damaged=d, checked=1)
    _listing(monkeypatch, [(plate, new_each)], digest='second')
    _import(db, made, _list('two', ((figure, NO_COLOUR), n)), added={plate: added} if added else None)
    assert _marks(_row(db, copy_id, plate, figure=figure)) == marks
    assert _figures(db, copy_id)[figure]['missing'] == figure_missing
    assert _loose(db) == {(*plate, condition, None): count for condition, count in (('used', used), ('damaged', hurt)) if count}
    got = db.execute('SELECT sum(quantity), sum(missing), sum(damaged) FROM main.stock_part').fetchone()
    assert (None if got[0] is None else tuple(got)) == figure_parts


def test_a_component_row_with_the_same_product_is_unchecked_on_a_whole_checked_copy(db, monkeypatch):
    plate, figure = _plate(db), _item(db, 'fig-000001')
    _listing(monkeypatch, [(plate, 3)])
    made, (copy_id,) = _setup(db, ((figure, NO_COLOUR), 2))
    _check_whole(db, copy_id, 'flag')
    _listing(monkeypatch, [(plate, 1)], digest='second')
    _import(db, made, _list('two', ((figure, NO_COLOUR), 6)))
    assert _marks(_row(db, copy_id, plate, figure=figure)) == (6, 0, 0, 0)


# ---------- refusals and answers ----------

def _refused_both(db, made, parts, sentence):
    latest = _versions(db, made['item_id'])[-1]['id']
    before = db.total_changes, list(db.iterdump())
    _refused(errors.Conflict, sentence, lambda: custom_version.compare(db, made['item_id'], parts))
    _refused(errors.Conflict, sentence, lambda: custom_version.import_version(db, made['item_id'], parts, base_version_id=latest, **AS))
    assert (db.total_changes, list(db.iterdump())) == before


def test_the_same_file_is_refused_and_an_older_one_is_not(db):
    plate = _plate(db)
    made, _ = _setup(db, (plate, 2))
    _refused_both(db, made, _list('one', (plate, 2)), 'This is the parts list Harbour already has. Nothing was changed.')
    _import(db, made, _list('two', (plate, 3)), added={plate: 1})
    _import(db, made, _list('one', (plate, 2)))


def _labelled(db, ids):
    labels = collection.copy_labels(db, ids)
    return {workbench._reader_label(labels[copy_id]): copy_id for copy_id in ids}


def test_a_copy_that_lent_parts_is_refused_by_name(db):
    plate = _plate(db)
    made, ids = _setup(db, (plate, 2), second=True)
    donor = _labelled(db, ids)['Copy 2']
    _mark(db, _row(db, donor, plate), checked=1)
    lending.part_out(db, donor, 'keep')
    lending.lend(db, _row(db, donor, plate)['id'], 1, to_loose=True)
    _refused_both(db, made, _list('two', (plate, 3)), 'Parts of Copy 2 are lent. Return them first, then import the new version.')


def test_a_copy_that_borrowed_parts_is_refused_by_name(db):
    plate = _plate(db)
    made, ids = _setup(db, (plate, 2), second=True)
    donor = _create(db, name='Donor', number='MOC-200', parts=_list('donor', (plate, 2)))['copy_id']
    borrower = _labelled(db, ids)['Copy 2']
    _mark(db, _row(db, donor, plate), checked=1)
    lending.part_out(db, donor, 'keep')
    _mark(db, _row(db, borrower, plate), missing=1)
    lending.lend(db, _row(db, donor, plate)['id'], 1, to_copy_part_id=_row(db, borrower, plate)['id'])
    _refused_both(db, made, _list('two', (plate, 3)), 'Copy 2 holds parts lent by a donor. Return them first, then import the new version.')


def _seal(db, copy_id):
    _sql(db, "UPDATE main.copy SET completeness='sealed', completeness_source='manual' WHERE id=?", copy_id)


@pytest.mark.parametrize('removed', [False, True])
def test_a_sealed_copy_that_would_change_is_refused_by_name(db, removed):
    plate, brick = _plate(db), _brick(db)
    made, ids = _setup(db, (plate, 2), (brick, 4), second=True)
    sealed = _labelled(db, ids)['Copy 2']
    _seal(db, sealed)
    new = _list('two', (plate, 2)) if removed else _list('two', (plate, 3), (brick, 4))
    _refused_both(db, made, new, 'Copy 2 is marked sealed. Change its completeness first, then import the new version.')
    _sql(db, 'UPDATE main.copy SET completeness=NULL, completeness_source=NULL WHERE id=?', sealed)
    _import(db, made, new, added=None if removed else {plate: 2})       # one more plate on each of the two copies


@pytest.mark.parametrize('how', [None, 'flag', 'checked_by'])
def test_a_sealed_copy_whose_pieces_stay_the_same_is_not_refused(db, how):
    plate = _plate(db)
    made, (copy_id,) = _setup(db, (plate, 2))
    _seal(db, copy_id)
    if how:
        _check_whole(db, copy_id, how)
    _, done = _import(db, made, _list('two', (plate, 2)))
    assert _copy(db, copy_id)['custom_version_id'] == done['version_id']
    assert _copy(db, copy_id)['completeness'] == 'sealed'


def test_a_restored_sealed_copy_is_filled(db):
    plate, brick = _plate(db), _brick(db)
    parts = _list('one', (plate, 2))
    parts['lines'].append(_line(1, None, 3, state='unmatched'))
    made = _create(db, parts=parts)
    copy_id = made['copy_id']
    _sql(db, 'UPDATE main.copy SET archived_at=? WHERE id=?', STAMP, copy_id)
    custom_match.match(db, _line_id(db, made, 1), *brick, **AS)
    _sql(db, 'UPDATE main.copy SET archived_at=NULL WHERE id=?', copy_id)
    _seal(db, copy_id)
    with transaction(db):
        custom_version.fill_restored(db, [copy_id], STAMP)
    assert _row(db, copy_id, brick)['quantity'] == 3


def test_an_earlier_match_and_refusal_hold(db):
    plate, brick = _plate(db), _brick(db)
    opened = _line(0, None, 2, state='unmatched')
    offered = _line(1, brick, 4, state='inferred')
    made = _create(db, parts=dict(_parts(opened, offered), digest='one'))
    custom_match.match(db, _line_id(db, made, 0), *plate, **AS)
    custom_match.refuse(db, _line_id(db, made, 1), **AS)
    shown, _ = _import(db, made, dict(_parts(opened, offered), digest='two'))
    assert _state_of(db, _line_id(db, made, 0)) == (*plate, 'matched')
    assert _state_of(db, _line_id(db, made, 1)) == (None, None, 'unmatched')
    assert (shown['to_confirm']['lines'], shown['unchanged']) == (0, dict(lines=1, pieces=2))


@pytest.mark.parametrize('found, counts', [('inferred', False), ('matched', True)])
def test_a_line_that_was_not_matched_takes_an_exact_find_only(db, found, counts):
    plate, brick = _plate(db), _brick(db)
    made = _create(db, parts=dict(_parts(_line(0, plate, 2), _line(1, None, 4, state='unmatched')), digest='one'))
    _import(db, made, dict(_parts(_line(0, plate, 2), _line(1, brick, 4, state=found)), digest='two'), added={brick: 4} if counts else None)
    assert _state_of(db, _line_id(db, made, 1)) == ((*brick, 'matched') if counts else (None, None, 'unmatched'))


@pytest.mark.parametrize('answer, quantity', [('confirm', 4), ('refuse', 0)])
def test_choices_answer_the_inferred_lines(db, answer, quantity):
    plate, brick = _plate(db), _brick(db)
    made, (copy_id,) = _setup(db, (plate, 2))
    parts = _list('two', (plate, 2), (brick, 4))
    parts['lines'][1]['state'] = 'inferred'
    _import(db, made, parts, added={brick: quantity} if quantity else None, choices=[dict(position=1, answer=answer)])
    assert (_row(db, copy_id, brick) or dict(quantity=0))['quantity'] == quantity


def test_a_stale_base_version_is_refused(db):
    plate = _plate(db)
    made, _ = _setup(db, (plate, 2))
    before = db.total_changes, list(db.iterdump())
    _refused(errors.Conflict, custom_version.STALE,
             lambda: custom_version.import_version(db, made['item_id'], _list('two', (plate, 3)), base_version_id=None, **AS))
    assert (db.total_changes, list(db.iterdump())) == before


# ---------- undo ----------

def _stock(db):
    """The live loose rows, the loose figures' lines and the stand-ins."""
    queries = ('SELECT * FROM main.stock WHERE archived_at IS NULL', 'SELECT * FROM main.stock_part', 'SELECT * FROM main.copy_part_substitute')
    return [sorted(({k: v for k, v in dict(r).items() if k != 'updated_at'} for r in db.execute(sql)), key=repr) for sql in queries]


def _back(db, before):
    """The rows are those of `before`; lines of a newer version stay, and rows inserted since may stay, retired."""
    current = _rows(db)
    for table in ('copy_part', 'copy_figure', 'custom_item_line'):
        ids = {row['id'] for row in before[table]}
        current[table] = [row for row in current[table]
                          if row['id'] in ids or (table != 'custom_item_line' and row['retired_at'] is None)]
    assert current == before


@pytest.mark.parametrize('how', ['flag', 'checked_by'])
def test_one_undo_takes_everything_back(db, monkeypatch, how):
    plate, brick, leg, figure = _plate(db), _brick(db), _leg(db), _item(db, 'fig-000001')
    _listing(monkeypatch, [(leg, 1)])
    made, (first, second) = _setup(db, (plate, 5), (brick, 4), ((figure, NO_COLOUR), 2), second=True)
    shelf = _storage(db, 'shelf')
    _sql(db, 'UPDATE main.copy SET storage_id=? WHERE id=?', shelf, second)
    _mark(db, _row(db, first, plate), missing=3, checked=1)
    _stand_in(db, _row(db, first, plate), brick, 2)
    _mark(db, _row(db, second, brick), missing=1, damaged=1)
    _check_whole(db, second, how)
    before, stock, total = _rows(db), _stock(db), _pieces(db)
    _, done = _import(db, made, _list('two', (plate, 2)))
    _undo(db, done['event_id'])
    _back(db, before)
    assert (_stock(db), _pieces(db)) == (stock, total)
    assert [(v['seq'], v['is_latest']) for v in _versions(db, made['item_id'])] == [(1, 1), (2, 0)]
    again = db.total_changes
    assert undo.undo_event(db, done['event_id'], **AS)['already_undone']
    assert db.total_changes == again


def _used(db, made, copy_id):
    _sql(db, "UPDATE main.stock SET quantity=quantity-1 WHERE kind='part' AND archived_at IS NULL")


def _marked(db, made, copy_id):
    _mark(db, _row(db, copy_id, _plate(db)), checked=1)


def _copied(db, made, copy_id):
    copies.create_copy(db, made['item_id'], None, via='app')


def _matched(db, made, copy_id):
    custom_match.match(db, _line_id(db, made, 1), *_leg(db), **AS)


def _third(db, made, copy_id):
    _import(db, made, _list('three', (_plate(db), 1)))


@pytest.mark.parametrize('later, sentence', [(_used, custom_version.USED_SINCE), (_marked, collection.UNDO_CHANGED),
                                             (_copied, collection.UNDO_CHANGED), (_matched, collection.UNDO_CHANGED),
                                             (_third, collection.UNDO_CHANGED)])
def test_undo_is_refused_after_a_later_change(db, later, sentence):
    plate, brick = _plate(db), _brick(db)
    made, (copy_id,) = _setup(db, (plate, 2), (brick, 4))
    parts = _list('two', (plate, 2))
    parts['lines'].append(_line(1, None, 3, state='unmatched'))
    _, done = _import(db, made, parts)
    later(db, made, copy_id)
    before = _rows(db), _stock(db)
    _refused(errors.UndoBlocked, sentence, lambda: _undo(db, done['event_id']))
    assert (_rows(db), _stock(db)) == before


def test_the_same_file_can_be_imported_after_the_undo_of_a_first_list(db):
    plate = _plate(db)
    made = _create(db)
    _, done = _import(db, made, _list('one', (plate, 2)), added={plate: 2})
    _undo(db, done['event_id'])
    assert _lines(db, made['copy_id']) == {}
    assert _copy(db, made['copy_id'])['custom_version_id'] is None
    _import(db, made, _list('one', (plate, 2)), added={plate: 2})
    assert [(v['seq'], v['is_latest']) for v in _versions(db, made['item_id'])] == [(1, 0), (2, 1)]


def test_the_version_after_an_undone_one_has_the_next_number(db):
    plate = _plate(db)
    made, _ = _setup(db, (plate, 2))
    _, done = _import(db, made, _list('two', (plate, 3)), added={plate: 1})
    _undo(db, done['event_id'])
    _import(db, made, _list('three', (plate, 4)), added={plate: 2})
    assert [(v['seq'], v['is_latest']) for v in _versions(db, made['item_id'])] == [(1, 0), (2, 0), (3, 1)]


def test_an_earlier_match_can_be_undone_after_the_undo_of_an_import(db):
    plate, brick = _plate(db), _brick(db)
    parts = _list('one', (plate, 2))
    parts['lines'].append(_line(1, None, 3, state='unmatched'))
    made = _create(db, parts=parts)
    start = _rows(db)
    matched = custom_match.match(db, _line_id(db, made, 1), *brick, **AS)
    _, done = _import(db, made, _list('two', (plate, 1)))
    _undo(db, done['event_id'])
    _undo(db, matched['event_id'])
    _back(db, start)


def test_the_creation_can_be_undone_after_the_undo_of_an_import(db):
    plate = _plate(db)
    made, _ = _setup(db, (plate, 2))
    _, done = _import(db, made, _list('two', (plate, 3)), added={plate: 1})
    _undo(db, done['event_id'])
    _undo(db, made['event_id'])
    assert _copy(db, made['copy_id'])['archived_at'] is not None
    assert custom_items.taken_back(db, made['item_id'])


# ---------- cost and conservation ----------

def _statements(db, call):
    """The statements `call` runs. A trigger repeats the text of the statement that fired it, so repeats in a row count once."""
    seen = []

    def trace(statement):
        if not statement.startswith('--') and (not seen or seen[-1] != statement):
            seen.append(statement)

    db.set_trace_callback(trace)
    try:
        call()
    finally:
        db.set_trace_callback(None)
    return len(seen)


def test_the_number_of_statements_does_not_grow_with_the_lines(db):
    red = _colour(db, '4')
    with transaction(db):
        identity.project_color(db, red)
        made_items = [fetched.create_local_item(db, kind='part', born_provider=None, born_namespace=None, born_key=None, name=f'Part {n}',
                                                kind_source='manual', events=None) for n in range(90)]
    counted = []
    for size, parts in ((5, [(item, red) for item in made_items[:6]]), (60, [(item, red) for item in made_items[6:]])):
        first, fresh = parts[:size], parts[size:]
        made = _create(db, name=f'Set {size}', number=f'MOC-{size}', parts=_list(f'one-{size}', *((part, 4) for part in first)))
        entries, added = [], iter(fresh)
        for n, part in enumerate(first):
            if n % 5 != 3:                                  # kept, raised, lowered, removed, kept
                entries.append((part, {1: 6, 2: 1}.get(n % 5, 4)))
            if n % 5 == 4:
                entries.append((next(added), 2))
        new = _list(f'two-{size}', *entries)
        base = _versions(db, made['item_id'])[0]['id']
        compared = _statements(db, lambda: custom_version.compare(db, made['item_id'], new))
        imported = _statements(db, lambda: custom_version.import_version(db, made['item_id'], new, base_version_id=base, **AS))
        counted.append((compared, imported))
    assert counted[0] == counted[1]


def _present(row, figure_row=None):
    if row['retired_at'] is not None:
        return 0
    if figure_row is None:
        return row['quantity'] - row['missing']
    return row['quantity'] - max(row['missing'], figure_row['missing'] * (row['quantity'] // figure_row['quantity']))


def _check_random_case(rng, case):
    quantity = rng.randint(1, 8)
    line = dict(id=1, copy_id='c', copy_figure_id=None, item_id=10, color_id=4, is_spare=0, quantity=quantity,
                missing=rng.randint(0, quantity), damaged=rng.randint(0, quantity), checked=rng.randint(0, 1), retired_at=None)
    number, each, new_each = rng.randint(1, 4), rng.randint(1, 3), rng.randint(0, 3)
    figure = dict(id=7, copy_id='c', item_id=20, inventory_source='rebrickable', inventory_version=1, fetched_inventory_id=None,
                  inventory_digest='a', quantity=number, missing=rng.randint(0, number), retired_at=None, updated_at='x')
    component = dict(line, id=2, copy_figure_id=7, item_id=11, quantity=number * each, missing=rng.randint(0, number * each),
                     damaged=rng.randint(0, number * each))
    wanted, wanted_number = rng.randint(0, 8), rng.randint(0, 5)
    listed = {(11, 4, 0): new_each} if new_each else {(12, 4, 0): 1}
    figures = [copies.FigureTarget(20, wanted_number, 'rebrickable', version=1, digest='a', parts=listed)]
    target = copies.Target(1, 'none', None, None, None, {(10, 4, 0): wanted} if wanted else {}, figures if wanted_number else [])
    plan = store.plan_copy([line, component], [figure], [], target, bool(rng.randint(0, 1)), STAMP)

    rows = {1: line, 2: component, **{row['id']: row for row in plan.parts}}
    held = next(iter(plan.figures), figure)
    for row in [*rows.values(), *(part for _, parts in plan.loose_figures for part in parts)]:
        assert 0 <= row['missing'] <= row['quantity'] and 0 <= row['damaged'] <= row['quantity'], case
    assert all(pieces > 0 for pieces in plan.loose.values()), case
    if new_each == 0 and wanted_number:
        assert all(row['item_id'] == 12 for row in plan.new_parts), case
    else:
        assert plan.new_parts == [], case

    line_before, line_after = _present(line), _present(rows[1])
    comp_before, comp_after = _present(component, figure), _present(rows[2], held)
    line_moved = plan.loose[10, 4, 'used'] + plan.loose[10, 4, 'damaged']
    comp_moved = (plan.loose[11, 4, 'used'] + plan.loose[11, 4, 'damaged']
                  + sum(p['quantity'] - p['missing'] for _, parts in plan.loose_figures for p in parts))
    line_gain, comp_gain = line_after + line_moved - line_before, comp_after + comp_moved - comp_before
    gain = line_gain + comp_gain
    assert gain >= 0, case
    assert line_gain == max(wanted - quantity, 0), case
    if new_each == each:
        assert comp_gain == max(wanted_number - number, 0) * each, case
        assert gain == max(wanted - quantity, 0) + max(wanted_number - number, 0) * each, case
    else:
        assert comp_gain >= 0, case
    if wanted_number <= number and new_each <= each:
        assert comp_gain == 0, case
    if comp_gain > 0:
        assert rows[2]['checked'] == 0, case

    line_hurt_after = 0 if rows[1]['retired_at'] is not None else rows[1]['damaged']
    comp_hurt_after = 0 if rows[2]['retired_at'] is not None else rows[2]['damaged']
    comp_hurt_moved = plan.loose[11, 4, 'damaged'] + sum(p['damaged'] for _, parts in plan.loose_figures for p in parts)
    assert min(line['damaged'], line_before) <= line_hurt_after + plan.loose[10, 4, 'damaged'], case
    assert min(component['damaged'], comp_before) <= comp_hurt_after + comp_hurt_moved, case


def test_the_plan_loses_no_piece_in_random_cases():
    rng = random.Random(1876)
    for case in range(600):
        _check_random_case(rng, case)


# ---------- #1877: same file for a restored copy, request key ----------

def _copy_rows(db, copy_id):
    """Everything stored for one copy, without `updated_at` and `custom_version_id`."""
    def strip(row):
        return {key: value for key, value in dict(row).items() if key not in ('updated_at', 'custom_version_id')}

    queries = (
        ('SELECT * FROM main.copy WHERE id=?', (copy_id,)),
        ('SELECT * FROM main.copy_part WHERE copy_id=? ORDER BY id', (copy_id,)),
        ('SELECT * FROM main.copy_figure WHERE copy_id=? ORDER BY id', (copy_id,)),
        ('SELECT * FROM main.copy_flag WHERE copy_id=? ORDER BY flag_id', (copy_id,)),
        ('''SELECT s.* FROM main.copy_part_substitute s JOIN main.copy_part p ON p.id=s.copy_part_id
            WHERE p.copy_id=? ORDER BY s.id''', (copy_id,)),
    )
    return [[strip(row) for row in db.execute(sql, params)] for sql, params in queries]


@pytest.mark.parametrize('how', ['flag', 'checked_by'])
def test_the_same_file_brings_a_restored_copy_up_to_date_and_leaves_current_copies_alone(db, how):
    plate, brick = _plate(db), _brick(db)
    made, (first, second) = _setup(db, (plate, 2), (brick, 4), second=True)
    third = copies.create_copy(db, made['item_id'], None, via='app')['copy']['id']
    _sql(db, 'UPDATE main.copy SET archived_at=? WHERE id=?', STAMP, second)
    _import(db, made, _list('two', (plate, 2), (brick, 2)))
    _sql(db, 'UPDATE main.copy SET archived_at=NULL WHERE id=?', second)
    _check_whole(db, first, how)
    _mark(db, _row(db, third, plate), checked=1)
    names = {copy_id: label for label, copy_id in _labelled(db, [first, second, third]).items()}
    assert custom_version.older_copies(db, made['item_id']) == [names[second]]
    before_first, before_third = _copy_rows(db, first), _copy_rows(db, third)
    before_all, stock, total = _rows(db), _stock(db), _pieces(db)
    _, done = _import(db, made, _list('two', (plate, 2), (brick, 2)))
    assert custom_version.older_copies(db, made['item_id']) == []
    assert _copy(db, second)['custom_version_id'] == done['version_id']
    assert _row(db, second, brick)['quantity'] == 2
    assert _copy(db, first)['custom_version_id'] == done['version_id']
    assert _copy(db, third)['custom_version_id'] == done['version_id']
    assert _copy_rows(db, first) == before_first
    assert _copy_rows(db, third) == before_third
    assert _counts(done, first) == _expect(lines_kept=2)
    assert _counts(done, third) == _expect(lines_kept=2)
    assert _counts(done, second) == _expect(lines_kept=1, lines_to_check=1, pieces_to_check=2, usable=2, never_checked=2)
    assert copies.is_checked(db, first)
    assert not copies.is_checked(db, third)
    _refused_both(db, made, _list('two', (plate, 2), (brick, 2)), 'This is the parts list Harbour already has. Nothing was changed.')
    _undo(db, done['event_id'])
    _back(db, before_all)
    assert (_stock(db), _pieces(db)) == (stock, total)
    assert custom_version.older_copies(db, made['item_id']) == [names[second]]


@pytest.mark.parametrize('taken_off', [False, True])
def test_undo_is_refused_when_a_copys_checked_flag_changed_since_the_import(db, taken_off):
    plate, brick = _plate(db), _brick(db)
    made, (first, second) = _setup(db, (plate, 2), (brick, 4), second=True)
    _sql(db, 'UPDATE main.copy SET archived_at=? WHERE id=?', STAMP, second)
    _import(db, made, _list('two', (plate, 2), (brick, 2)))
    _sql(db, 'UPDATE main.copy SET archived_at=NULL WHERE id=?', second)
    if taken_off:
        _check_whole(db, first, 'flag')
    _, done = _import(db, made, _list('two', (plate, 2), (brick, 2)))
    if taken_off:
        assert copies.is_checked(db, first)
        with transaction(db):
            store.clear_checked_flag(db, first)
    else:
        assert not copies.is_checked(db, first)
        _check_whole(db, first, 'flag')
    before = _rows(db), _stock(db)
    _refused(errors.UndoBlocked, collection.UNDO_CHANGED, lambda: _undo(db, done['event_id']))
    assert (_rows(db), _stock(db)) == before


@pytest.mark.parametrize('how', ['flag', 'checked_by'])
def test_the_same_file_keeps_the_whole_mark_of_an_older_copy_it_changes_nothing_on(db, how):
    plate = _plate(db)
    made, (first, second) = _setup(db, (plate, 2), second=True)
    _sql(db, 'UPDATE main.copy SET archived_at=? WHERE id=?', STAMP, second)
    _import(db, made, _list('two', (plate, 2)))                      # another file, the same matched parts
    _sql(db, 'UPDATE main.copy SET archived_at=NULL WHERE id=?', second)
    _check_whole(db, second, how)
    before, before_all = _copy_rows(db, second), _rows(db)
    _, done = _import(db, made, _list('two', (plate, 2)))
    assert _copy(db, second)['custom_version_id'] == done['version_id']
    assert _copy_rows(db, second) == before
    assert copies.is_checked(db, second)
    _undo(db, done['event_id'])
    _back(db, before_all)


def test_undo_is_refused_when_the_flag_joins_an_earlier_whole_check(db):
    plate, brick = _plate(db), _brick(db)
    made, (first, second) = _setup(db, (plate, 2), (brick, 4), second=True)
    _sql(db, 'UPDATE main.copy SET archived_at=? WHERE id=?', STAMP, second)
    _import(db, made, _list('two', (plate, 2), (brick, 2)))
    _sql(db, 'UPDATE main.copy SET archived_at=NULL WHERE id=?', second)
    _check_whole(db, first, 'checked_by')
    _, done = _import(db, made, _list('two', (plate, 2), (brick, 2)))
    _check_whole(db, first, 'flag')
    before = _rows(db), _stock(db)
    _refused(errors.UndoBlocked, collection.UNDO_CHANGED, lambda: _undo(db, done['event_id']))
    assert (_rows(db), _stock(db)) == before


def test_the_same_file_with_no_live_copy_is_refused(db):
    plate = _plate(db)
    made, (copy_id,) = _setup(db, (plate, 2))
    _sql(db, 'UPDATE main.copy SET archived_at=? WHERE id=?', STAMP, copy_id)
    _refused_both(db, made, _list('one', (plate, 2)), 'This is the parts list Harbour already has. Nothing was changed.')


def test_older_copies_is_empty_without_a_version(db):
    made = _create(db)
    assert custom_version.older_copies(db, made['item_id']) == []


def test_request_key_imports_once(db):
    plate = _plate(db)
    made, _ = _setup(db, (plate, 2))
    other = _create(db, name='Other', number='MOC-200', parts=_list('other', (plate, 2)))
    base = _versions(db, made['item_id'])[0]['id']
    parts = _list('two', (plate, 3))
    assert custom_version.imported_by(db, made['item_id'], 'req-1') is None
    first = custom_version.import_version(db, made['item_id'], parts, base_version_id=base, request_key='req-1', **AS)
    events = db.execute('SELECT count(*) FROM main.event').fetchone()[0]
    versions = _versions(db, made['item_id'])
    second = custom_version.import_version(db, made['item_id'], parts, base_version_id=None, request_key='req-1', **AS)
    assert second == {key: first[key] for key in ('item_id', 'version_id', 'event_id')}
    assert db.execute('SELECT count(*) FROM main.event').fetchone()[0] == events
    assert _versions(db, made['item_id']) == versions
    assert custom_version.imported_by(db, made['item_id'], 'req-1') == second
    assert custom_version.imported_by(db, other['item_id'], 'req-1') is None
    _refused(errors.Conflict, custom_version.STALE,
             lambda: custom_version.import_version(db, made['item_id'], parts, base_version_id=base, request_key='req-2', **AS))
    _undo(db, first['event_id'])
    with pytest.raises(ValueError) as caught:
        custom_version.imported_by(db, made['item_id'], 'req-1')
    assert str(caught.value) == custom_items.USED_REQUEST
    with pytest.raises(ValueError) as caught:
        custom_version.import_version(db, made['item_id'], parts, base_version_id=base, request_key='req-1', **AS)
    assert str(caught.value) == custom_items.USED_REQUEST
