"""#1880: one custom set, "Harbour" MOC-100, through the whole app: every place finds it by its number. Invented data only, no network."""
from types import SimpleNamespace

import pytest

from brickwork.core import build_scout as B
from brickwork.core import candidate_sets, checker, collection, gaps, planning, set_scoring, supersets, workbench as w
from brickwork.core.transaction import transaction
from tests.test_custom_items_import import _create, _line, _parts, db  # noqa: F401
from tests.test_custom_items_match import _brick, _open, _plate
from tests.test_custom_items_scout import _stock, coll  # noqa: F401
from tests.test_model_parts import world  # noqa: F401

NUMBER = 'MOC-100'
NUMBER_KEYS = ('set_num', 'set_number', 'set_no', 'number', 'number_text', 'item_no')
ID_KEYS = ('set_item_id', 'item_id', 'set_id')


# ---------- the set and its copy ----------

@pytest.fixture
def harbour(db, coll):  # noqa: F811
    """Brick x4 (2 missing), plate x3 (all there), one open line x5; both matched lines of the copy are checked."""
    brick, plate = _brick(db), _plate(db)
    made = _create(db, name='Harbour', number=NUMBER, parts=_parts(_line(0, brick, 4), _line(1, plate, 3), _open(2, 5)))
    copy_id = made['copy_id']
    tokens = {(r['item_id'], r['color_id']): r['token'] for r in checker.rows(db, copy_id)}
    checker.mark(db, copy_id, [(tokens[brick], {'missing': 2, 'checked': True}), (tokens[plate], {'checked': True})])
    return SimpleNamespace(item=made['item_id'], copy=copy_id, brick=brick, plate=plate, line=int(tokens[brick].partition(':')[2]))


# ---------- helpers ----------

def _number(db, item):  # noqa: F811
    return collection.decorate(db, [dict(item_id=item)])[0]['number_text']


def _walk(value):
    """Every dict inside an answer."""
    if isinstance(value, dict):
        yield value
        for inner in value.values():
            yield from _walk(inner)
    elif isinstance(value, (list, tuple)):
        for inner in value:
            yield from _walk(inner)


def _entries(answer, item, need):
    """The rows of `answer` that are about the set `item` and have the field `need`."""
    return [row for row in _walk(answer)
            if need in row and (any(row.get(k) == item for k in ID_KEYS) or any(row.get(k) == NUMBER for k in NUMBER_KEYS))]


def _named(db, row, item):  # noqa: F811
    """Every number a row shows is the set's number; a row without one is named through the decoration of its item."""
    shown = {row[k] for k in NUMBER_KEYS if row.get(k) is not None}
    assert (shown or {_number(db, item)}) == {NUMBER}


def _part_gaps(db):  # noqa: F811
    """The gaps of parts and figures; a missing booklet or box is not what these tests are about."""
    return [g for g in w.gaps(db) if g['target'] in ('part', 'figure')]


def _missing(db, harbour):  # noqa: F811
    return gaps.piece_counts(db, [harbour.copy])[harbour.copy][1]


def _loose(db, stock_id):  # noqa: F811
    return db.execute('SELECT quantity FROM main.stock WHERE id=?', (stock_id,)).fetchone()[0]


def _lot_stock(coll):  # noqa: F811
    """A lot with 2 loose bricks and 3 loose plates."""
    bag = coll.lot('Bag')
    _stock(coll, _brick(coll.db), 2, lot=bag)
    _stock(coll, _plate(coll.db), 3, lot=bag)
    return bag


# ---------- the places ----------

def test_the_part_check_shows_the_number_and_the_two_missing_and_leaves_the_open_line_out(db, harbour):  # noqa: F811
    view = checker.view(db, harbour.copy)

    assert view['copy']['set_no'] == checker.header(db, harbour.copy)['set_no'] == NUMBER
    for found in (view['rows'], checker.rows(db, harbour.copy)):
        assert sorted((r['item_id'], r['color_id'], r['quantity'], r['missing']) for r in found) == sorted(
            [(*harbour.brick, 4, 2), (*harbour.plate, 3, 0)])


def test_the_gaps_have_one_line_of_two_bricks_for_the_copy(db, harbour):  # noqa: F811
    [gap] = [g for g in _part_gaps(db) if g['copy_id'] == harbour.copy]

    assert (gap['need'], gap['copy']['set_no']) == (2, NUMBER)
    assert gaps.piece_counts(db, [harbour.copy]) == {harbour.copy: (7, 2)}
    lines, skipped = gaps.missing_lines(db, [harbour.copy])
    assert [(x['item_id'], x['color_id'], x['quantity']) for x in lines + skipped] == [(*harbour.brick, 2)]


def test_the_matchmaker_finds_the_copy_for_the_loose_bricks(db, coll, harbour):  # noqa: F811
    _stock(coll, harbour.brick, 5)
    wanted = _part_gaps(db)

    rows = w.matches(db, all_gaps=wanted)
    [group] = w.group_matches(db, rows, wanted)

    assert [(r['copy_id'], r['copy']['set_no'], r['have'], r['suggested']) for r in rows] == [(harbour.copy, NUMBER, 5, 2)]
    assert (group['copy']['id'], group['copy']['set_no'], group['covered'], group['missing']) == (harbour.copy, NUMBER, 2, 2)


def test_the_part_runner_picks_two_bricks_for_the_set(db, harbour):  # noqa: F811
    [row] = w.picker(db, [harbour.copy])

    assert (row['item_id'], row['color_id'], row['total'], row['rank_set']) == (*harbour.brick, 2, NUMBER)


def test_found_it_fills_the_gap_from_loose_stock_and_undo_takes_both_back(db, coll, harbour):  # noqa: F811
    stock = _stock(coll, harbour.brick, 5)

    event = w.transfer(db, stock, harbour.copy, 'part', harbour.line, 2)

    assert checker.header(db, harbour.copy)['set_no'] == NUMBER
    assert (_missing(db, harbour), _loose(db, stock)) == (0, 3)
    w.undo(db, event)
    assert (_missing(db, harbour), _loose(db, stock)) == (2, 5)


def test_the_wishlist_lists_the_set_by_its_number_and_the_missing_bricks(db, coll, harbour):  # noqa: F811
    brick, red = harbour.brick
    coll.add_wish(harbour.item, kind='set')
    coll.add_wish(brick, kind='part', colour=red, quantity=2)

    listed = planning.wishes(db)

    [wished] = _entries(listed, harbour.item, 'quantity')
    _named(db, wished, harbour.item)
    assert wished['quantity'] == 1
    assert [row['quantity'] for row in _walk(listed) if row.get('item_id') == brick and row.get('color_id') == red] == [2]


def test_buildable_sets_counts_the_loose_bricks_and_names_the_open_line(db, coll, harbour):  # noqa: F811
    _stock(coll, harbour.brick, 5)

    [row] = [r for r in B.scout(db, min_percent=0, limit=100)['results'] if r['set_item_id'] == harbour.item]

    _named(db, row, harbour.item)
    assert (row['parts_available'], row['parts_total'], row['missing_parts']) == (4, 7, 3)
    assert (row['not_matched'], row['not_matched_lines_count']) == (5, 1)


def test_the_lot_detective_offers_the_set_for_a_lot(db, coll, harbour):  # noqa: F811
    bag = _lot_stock(coll)

    [row] = _entries(candidate_sets.candidates(db, bag), harbour.item, 'set_quantity')

    _named(db, row, harbour.item)
    assert (row['covered_quantity'], row['set_quantity'], row['not_matched_lines_count']) == (5, 7, 1)


def test_set_scores_of_the_loose_stock_include_the_set(db, coll, harbour):  # noqa: F811
    _lot_stock(coll)

    [row] = _entries(set_scoring.score(db, *set_scoring.from_loose(db)), harbour.item, 'set_quantity')

    _named(db, row, harbour.item)
    assert (row['covered_quantity'], row['set_quantity'], row['not_matched_lines_count']) == (5, 7, 1)


def test_found_in_lists_the_set_as_owned_and_once_among_the_others_after_the_copy_is_archived(db, harbour):  # noqa: F811
    [row] = _entries(supersets.found_in(db, *harbour.brick), harbour.item, 'quantity')

    _named(db, row, harbour.item)
    assert row['quantity'] == 4 and row.get('owned')

    with transaction(db):
        db.execute('UPDATE main.copy SET archived_at=? WHERE id=?', ('2026-01-01T00:00:00Z', harbour.copy))

    # listed once still, and no longer as owned: `owned` is what puts a set in one group or the other
    [other] = _entries(supersets.found_in(db, *harbour.brick), harbour.item, 'quantity')
    _named(db, other, harbour.item)
    assert other['quantity'] == 4 and not other.get('owned')
