"""The core numbers of Keep as donor and Dissolve (#1824). The copies are built as in `test_lend_and_return_1823`. Invented data, no
network."""
from brickwork.core import collection, lending
from tests.app4 import coll, pair  # noqa: F401  (fixtures)
from tests.test_lend_and_return_1823 import add_figure, add_line, dissolve, local_item, make_whole
from tests.test_lent_parts_1821 import PLATE


def two_damaged_lines(coll, checked_damaged, unchecked_damaged):
    """A built copy whose only checked line has 10 pieces, and one more line of 10 that is not checked, each with some damaged."""
    cid = make_whole(coll)
    coll.sql('UPDATE copy_part SET checked=0 WHERE copy_id=? AND retired_at IS NULL', (cid,))
    colour = coll.colour(PLATE[1])
    add_line(coll, cid, local_item(coll, 'part', 'P', 'syn-checked'), colour, 10, damaged=checked_damaged, checked=1)
    add_line(coll, cid, local_item(coll, 'part', 'P', 'syn-unchecked'), colour, 10, damaged=unchecked_damaged, checked=0)
    return cid


def item_of(coll, cid):
    return coll.db.execute('SELECT item_id FROM copy WHERE id=?', (cid,)).fetchone()[0]


def test_available_takes_damaged_off_checked_lines_only_and_keep_returns_it(coll):
    cid = two_damaged_lines(coll, 2, 2)

    assert lending.available(coll.db, cid) == 8
    assert collection.detail(coll.db, item_of(coll, cid), copy_id=cid)['available'] == 8
    assert lending.part_out(coll.db, cid, 'keep')['available'] == 8


def test_donor_lines_with_none_in_the_states_gives_the_copies_without_a_build_state(coll):
    unset, built = make_whole(coll), make_whole(coll)
    coll.sql('UPDATE copy SET build_state=NULL WHERE id=?', (unset,))

    found = {r['copy_id'] for r in lending.donor_lines(coll.db, states=(None,))}

    assert unset in found
    assert built not in found


def test_a_dissolve_always_says_how_many_figures_it_moved(coll):
    without, with_one = make_whole(coll), make_whole(coll)
    add_figure(coll, with_one, local_item(coll, 'minifigure', 'M', 'syn001'))

    assert dissolve(coll, without)['figures'] == 0
    assert dissolve(coll, with_one)['figures'] == 1


def test_checked_damaged_pieces_counts_checked_lines_only(coll):
    cid = two_damaged_lines(coll, 2, 3)

    progress = collection.detail(coll.db, item_of(coll, cid), copy_id=cid)['progress']

    assert progress['damaged_pieces'] == 5
    assert progress['checked_damaged_pieces'] == 2
