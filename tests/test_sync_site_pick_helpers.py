"""The pure helpers behind the sync site pages (P137 #1076): the runs list, the choice values, the pick chips and the Brick Owl counts."""
from werkzeug.datastructures import MultiDict

from brickwork.web.sync_site import (_CHIP_KEYS, _brickowl_values, _brickset_values, _chips, _count_words, _live_rows, _run_row, _shown_runs,
                                     _site_values, _ticked_and_pressed)


def _log_row(id, direction, state, **more):
    return dict(dict(id=id, direction=direction, state=state, source='rebrickable'), **more)


def test_shown_runs_keeps_the_newest_five_and_an_interrupted_run_with_its_live_pull():
    found = [_log_row(i, 'Sent', 'Done') for i in range(1, 6)]
    found += [_log_row(6, 'Sent', 'Interrupted', pulls=[9], event=None),
              _log_row(7, 'Sent', 'Done'),
              _log_row(8, 'Sent', 'Done'),
              _log_row(9, 'Pulled', 'Done', event=9),
              _log_row(10, 'Pulled', 'Done', event=10)]
    shown = _shown_runs(found)
    assert [r['id'] for r in shown] == [1, 2, 3, 4, 5, 6, 9]
    assert [r['id'] for r in shown if r['undoable']] == [9]


def test_run_row_marks_undo_retry_and_title():
    row = _run_row(_log_row(3, 'Sent', 'Failed'), 3)
    assert (row['undoable'], row['retry'], row['title']) == (True, True, 'Run')
    assert _run_row(_log_row(4, 'Sent', 'Failed', lost=True), 3)['retry'] is False
    assert _run_row(_log_row(5, 'Sent', 'Interrupted'), None)['retry'] is False
    assert _run_row(_log_row(6, 'Undone', 'Done'), None)['title'] == 'Undo'


def test_site_values_per_site():
    base = MultiDict([('owned_dir', 'pull'), ('wishlist_dir', 'off')])
    assert _site_values(base, 'brickset') == dict(owned_dir='pull', wishlist_dir='off', wish_list='default')
    owl = MultiDict([('owned_dir', 'pull'), ('currency', 'EUR'), ('unmatched', 'skip'), ('loose_posted', '1'), ('wishlists_read', '1'),
                     ('wishlist_id', 'w1'), ('wish_list:w1', 'mine'), ('wishlist_name:w1', 'Owl one')])
    assert _site_values(owl, 'brickowl') == dict(
        owned_dir='pull', wishlist_dir=None, wish_list='default', currency='EUR', unmatched='skip', loose=False,
        wishlists=[dict(wish_list='mine', wishlist_id='w1')], wishlist_names={'w1': 'Owl one'})


def test_brickowl_values_the_older_form_and_the_ticked_loose_box():
    assert _brickowl_values(MultiDict([('loose_posted', '1'), ('loose', '1'), ('wishlist_id', 'w2')])) == dict(loose=True, wishlist_id='w2')
    assert _brickowl_values(MultiDict()) == {}


def test_brickset_values_fields_only_when_posted():
    assert _brickset_values(MultiDict([('sets_dir', 'pull')])) == dict(sets_dir='pull')
    posted = MultiDict([('fields_posted', '1'), ('field', 'rrp'), ('flag', '2'), ('flag', '²'), ('minifigs', 'pull'), ('differ', 'ask')])
    assert _brickset_values(posted) == dict(fields=['rrp'], flags=[2], minifigs='pull', differ='ask', sets_dir_was='')


CANDIDATES = [
    dict(item_id=1, lists=['A', 'B'], theme='City', year=2020, differs=True),
    dict(item_id=2, lists=['B'], theme='Space', year=2019, differs=False),
    dict(item_id=3, lists=[], theme='City', year=2021),
    dict(item_id=4, lists=['A'], theme='', year=0, differs=False),
]


def test_chips_count_and_order_per_mode():
    assert _chips(CANDIDATES, 'all', _CHIP_KEYS) == []
    assert _chips(CANDIDATES, 'one', _CHIP_KEYS) == []
    assert _chips(CANDIDATES, 'list', _CHIP_KEYS) == [('A', 2), ('B', 2)]
    assert _chips(CANDIDATES, 'theme', _CHIP_KEYS) == [('City', 2), ('Space', 1)]
    assert _chips(CANDIDATES, 'year', _CHIP_KEYS) == [('2021', 1), ('2020', 1), ('2019', 1)]


def test_ticked_and_pressed_for_a_run_not_yet_picked_and_a_picked_one():
    chips = _chips(CANDIDATES, 'theme', _CHIP_KEYS)
    assert _ticked_and_pressed(CANDIDATES, None, 'theme', _CHIP_KEYS, chips) == ({1, 3}, {'City'})
    assert _ticked_and_pressed(CANDIDATES, None, 'one', _CHIP_KEYS, []) == (set(), set())
    assert _ticked_and_pressed(CANDIDATES, {2, 3}, 'theme', _CHIP_KEYS, chips) == ({2, 3}, {'Space'})
    assert _ticked_and_pressed(CANDIDATES, {1, 3, 4}, 'list', _CHIP_KEYS, _chips(CANDIDATES, 'list', _CHIP_KEYS)) == ({1, 3, 4}, {'A'})
    assert _ticked_and_pressed(CANDIDATES, None, 'all', _CHIP_KEYS, []) == ({1, 3}, set())


def test_live_rows_skip_a_direction_that_is_off_and_walk_pull_then_send():
    run = dict(directions=dict(owned='pull', wishlist='off'))
    plans = dict(pull=dict(rows=[dict(kind='owned', item_id=1), dict(kind='wanted', item_id=2)]), send=None)
    assert [r['item_id'] for r in _live_rows(run, plans)] == [1]
    plans['send'] = dict(rows=[dict(kind='owned', item_id=3)])
    assert [r['item_id'] for r in _live_rows(run, plans)] == [1, 3]


def test_count_words_name_the_wishlist_only_when_there_are_several():
    assert _count_words('owned', 2, 1, None, False) == 'Set · 2 at Brick Owl · 1 here'
    assert _count_words('wanted', 0, 0, 'Mine', True) == 'Wanted (Mine) · not at Brick Owl · not here yet'
    assert _count_words('wanted', 1, 0, 'Mine', False) == 'Wanted · 1 at Brick Owl · not here yet'
    assert _count_words('wanted', 1, 1, None, True) == 'Wanted · 1 at Brick Owl · 1 here'


def test_an_interrupted_run_without_a_pull_drops_out_after_five_newer_rows():
    """#837: only a live pull keeps an interrupted run listed past the newest five."""
    interrupted = _log_row(9, 'Sent', 'Interrupted', pulls=[], event=None)
    newer = [_log_row(i, 'Sent', 'Done') for i in range(1, 6)]
    assert [r['id'] for r in _shown_runs(newer[:4] + [interrupted])] == [1, 2, 3, 4, 9]
    assert [r['id'] for r in _shown_runs(newer + [interrupted])] == [1, 2, 3, 4, 5]
