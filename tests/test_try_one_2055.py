"""The picks of "Try one tonight" and its setting (#2055). Invented data, no network.

The fixture catalogue has few sets, so a copy of `1000-2` is often moved to a local item of its own; its two lines get 162 and 12 pieces by SQL."""
import random

import pytest

from brickwork.core import admin, collection, errors, try_one, undo
from tests.app4 import STAMP, app4, client, coll, pair  # noqa: F401  (fixtures)


def make_copy(coll, *, missing=0, damaged=0, brick_checked=1, plate_checked=1):
    """A copy of `1000-2` with 174 parts on two lines; the gaps are on the line of 162."""
    cid = coll.add_copy('1000-2')
    for part, quantity in (('3001', 162), ('3023', 12)):
        coll.sql('UPDATE copy_part SET quantity=? WHERE copy_id=? AND item_id=? AND copy_figure_id IS NULL AND is_spare=0',
                 (quantity, cid, coll.item('parts', part)))
    coll.mark(cid, '3001', '4', missing=missing, damaged=damaged, checked=brick_checked)
    coll.mark(cid, '3023', '15', checked=plate_checked)
    return cid


def own_set(coll, name, **marks):
    """`make_copy` moved to a set of its own; returns `(copy id, item id)`."""
    cid = make_copy(coll, **marks)
    item = coll.local('set', name)
    coll.sql('UPDATE copy SET item_id=? WHERE id=?', (item, cid))
    return cid, item


def never(coll, name):
    return own_set(coll, name, brick_checked=0, plate_checked=0)


def halfway(coll, name):
    return own_set(coll, name, plate_checked=0)


def switch_checked_on(coll, cid):
    coll.tag('copy', cid, coll.flag('Set is checked', 'status'))


def ranks(coll):
    return {c['copy_id']: (c['group'], c['gap']) for c in try_one.candidates(coll.db)}


def items_of(picks):
    return [p['item_id'] for p in picks]


@pytest.mark.parametrize('missing,group', [(0, 1), (10, 1), (11, 3)])
def test_the_gap_decides_between_group_1_and_3(coll, missing, group):
    cid = make_copy(coll, missing=missing)
    assert try_one.candidates(coll.db) == [dict(copy_id=cid, item_id=coll.item('sets', '1000-2'), group=group, gap=missing)]


def test_damaged_pieces_count_in_the_gap(coll):
    cid = make_copy(coll, damaged=4)
    assert ranks(coll) == {cid: (1, 4)}


def test_missing_minifigures_count_in_the_gap(coll):
    cid = coll.add_copy('1000-1')
    switch_checked_on(coll, cid)
    coll.mark_figure(cid, 'fig-000004', missing=1)
    assert ranks(coll) == {cid: (1, 1)}


def test_missing_damaged_and_figures_add_up(coll):
    cid = coll.add_copy('1000-1')
    coll.mark(cid, '3001', '4', missing=1)
    coll.mark(cid, '3023', '15', damaged=1)
    coll.mark_figure(cid, 'fig-000004', missing=1)
    switch_checked_on(coll, cid)
    assert ranks(coll) == {cid: (1, 3)}


def test_halfway_is_group_3_and_never_started_is_group_2(coll):
    half, _ = halfway(coll, 'Half')
    fresh, _ = never(coll, 'Fresh')
    assert ranks(coll) == {half: (3, 0), fresh: (2, None)}


def test_the_checked_flag_makes_an_unticked_copy_group_1(coll):
    cid = make_copy(coll, brick_checked=0, plate_checked=0)
    switch_checked_on(coll, cid)
    assert ranks(coll) == {cid: (1, 0)}


def test_lent_pieces_are_no_gap_and_the_check_stays_done(coll, monkeypatch):
    cid = make_copy(coll)
    monkeypatch.setattr(collection, '_copy_bars', lambda db, ids: {cid: [160, 2, 174, 0, 0, None, 12]})
    assert ranks(coll) == {cid: (1, 2)}


def test_a_copy_without_a_parts_list_is_in_group_2(coll):
    cid = make_copy(coll)
    coll.sql('UPDATE copy_part SET retired_at=? WHERE copy_id=?', (STAMP, cid))
    assert ranks(coll) == {cid: (2, None)}


@pytest.mark.parametrize('column,value', [('completeness', 'sealed'), ('build_state', 'built'), ('build_state', 'parted_out'), ('archived_at', STAMP)])
def test_copies_that_do_not_wait_are_no_candidates(coll, column, value):
    cid = make_copy(coll)
    coll.sql(f'UPDATE copy SET {column}=? WHERE id=?', (value, cid))
    assert try_one.candidates(coll.db) == []


@pytest.mark.parametrize('state', ['in_progress', 'disassembled', None])
def test_copies_that_wait_are_candidates(coll, state):
    cid = make_copy(coll)
    coll.sql('UPDATE copy SET build_state=? WHERE id=?', (state, cid))
    assert ranks(coll) == {cid: (1, 0)}


def test_two_copies_of_a_set_appear_once_with_the_better_one(coll):
    make_copy(coll, missing=5)
    better = make_copy(coll, missing=1)
    assert ranks(coll) == {better: (1, 1)}


def test_a_set_with_a_built_copy_appears_with_the_open_one(coll):
    built = make_copy(coll)
    coll.sql("UPDATE copy SET build_state='built' WHERE id=?", (built,))
    open_copy = make_copy(coll, missing=3)
    assert ranks(coll) == {open_copy: (1, 3)}


def test_the_first_view_goes_by_group_then_gap_and_stays(coll):
    half = halfway(coll, 'Half')[0]
    fresh = never(coll, 'Fresh')[0]
    five = own_set(coll, 'Five', missing=5)[0]
    whole = own_set(coll, 'Whole')[0]
    assert [c['copy_id'] for c in try_one.candidates(coll.db)] == [whole, five, fresh, half]
    assert [c['copy_id'] for c in try_one.first(coll.db)] == [whole, five, fresh]
    assert try_one.first(coll.db) == try_one.first(coll.db)


def test_fewer_than_three_and_none(coll):
    assert try_one.first(coll.db) == []
    assert try_one.shuffle(coll.db, [], random.Random(1)) == []
    cid, item = own_set(coll, 'Only')
    assert [c['copy_id'] for c in try_one.first(coll.db)] == [cid]
    assert items_of(try_one.shuffle(coll.db, [item], random.Random(1))) == [item]


def test_shuffle_avoids_the_shown_sets_while_three_others_exist(coll):
    for number in range(6):
        own_set(coll, f'Set {number}', missing=number)
    shown = items_of(try_one.first(coll.db))
    for seed in range(40):
        picked = items_of(try_one.shuffle(coll.db, shown, random.Random(seed)))
        assert len(set(picked)) == 3
        assert not set(picked) & set(shown)
        assert try_one.shuffle(coll.db, shown, random.Random(seed)) == try_one.shuffle(coll.db, shown, random.Random(seed))


@pytest.mark.parametrize('others', [1, 2])
def test_shuffle_fills_up_with_shown_sets(coll, others):
    for number in range(3 + others):
        own_set(coll, f'Set {number}', missing=number)
    every = items_of(try_one.candidates(coll.db))
    shown, rest = every[:3], every[3:]
    for seed in range(20):
        picked = items_of(try_one.shuffle(coll.db, shown, random.Random(seed)))
        assert len(set(picked)) == 3
        assert set(rest) <= set(picked)


def test_shuffle_reaches_every_group(coll):
    for number in range(3):
        own_set(coll, f'Whole {number}')
        never(coll, f'Fresh {number}')
        halfway(coll, f'Half {number}')
    groups = {p['group'] for seed in range(40) for p in try_one.shuffle(coll.db, [], random.Random(seed))}
    assert groups == {1, 2, 3}
    draws = [tuple(items_of(try_one.shuffle(coll.db, [], random.Random(seed)))) for seed in (*range(10), 0)]
    assert draws[0] == draws[-1] and len(set(draws)) > 1       # the caller's generator decides, nothing else


def test_picking_writes_nothing(coll):
    own_set(coll, 'One')
    never(coll, 'Two')
    changes = coll.db.total_changes
    coll.db.execute('PRAGMA query_only=ON')
    try:
        assert len(try_one.first(coll.db)) == 2
        assert len(try_one.shuffle(coll.db, [], random.Random(1))) == 2
    finally:
        coll.db.execute('PRAGMA query_only=OFF')
    assert coll.db.total_changes == changes


def statements(db, call):
    seen = []
    db.set_trace_callback(seen.append)
    try:
        assert call()                                          # an empty answer would prove nothing
    finally:
        db.set_trace_callback(None)
    return len(seen)


@pytest.mark.parametrize('call', [try_one.first, lambda db: try_one.shuffle(db, [], random.Random(1))], ids=['first', 'shuffle'])
def test_the_number_of_statements_does_not_grow(coll, call):
    own_set(coll, 'Set 0')
    one = statements(coll.db, lambda: call(coll.db))
    for number in range(1, 12):
        own_set(coll, f'Set {number}')
    assert statements(coll.db, lambda: call(coll.db)) == one
    assert one <= 4


def stored(db):
    row = db.execute('SELECT value FROM main.setting WHERE key=?', (try_one.KEY,)).fetchone()
    return row and row[0]


def events(db):
    return db.execute('SELECT count(*) FROM main.event').fetchone()[0]


def last_event(db):
    return db.execute('SELECT max(id) FROM main.event').fetchone()[0]


def test_the_setting_is_on_when_nothing_is_stored(coll):
    assert stored(coll.db) is None
    assert try_one.enabled(coll.db)
    assert admin.settings(coll.db)['try_one_tonight'] is True


def test_off_and_undo_leaves_nothing_stored(coll):
    assert admin.patch_settings(coll.db, {'try_one_tonight': False})['try_one_tonight'] is False
    assert stored(coll.db) == 'off'
    undo.undo_event(coll.db, last_event(coll.db))
    assert stored(coll.db) is None
    assert try_one.enabled(coll.db)


def test_undo_of_on_after_off_turns_it_off_again(coll):
    admin.patch_settings(coll.db, {'try_one_tonight': False})
    admin.patch_settings(coll.db, {'try_one_tonight': True})
    assert stored(coll.db) == 'on'
    undo.undo_event(coll.db, last_event(coll.db))
    assert stored(coll.db) == 'off'
    assert not try_one.enabled(coll.db)


@pytest.mark.parametrize('value', [None, 'off', 0, 1])
def test_only_a_bool_is_accepted(coll, value):
    before = events(coll.db)
    with pytest.raises(errors.ValidationFailed):
        admin.patch_settings(coll.db, {'try_one_tonight': value})
    assert stored(coll.db) is None
    assert events(coll.db) == before


def test_saving_the_value_in_effect_writes_no_event(coll):
    before = events(coll.db)
    admin.patch_settings(coll.db, {'try_one_tonight': True})
    assert events(coll.db) == before and stored(coll.db) is None
    admin.patch_settings(coll.db, {'try_one_tonight': False})
    before = events(coll.db)
    admin.patch_settings(coll.db, {'try_one_tonight': False})
    assert events(coll.db) == before
