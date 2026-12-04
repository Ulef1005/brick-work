"""P136 #1075: the BrickLink result step's summary sentence and page values, pinned before `_result_summary` and `step_result` are split
into helpers. Pure: the database reads of the view are replaced by the run dict they would return (synthetic values only)."""
from contextlib import contextmanager

import pytest

from brickwork.core.sync import bricklink_run
from brickwork.web import sync_bricklink_steps as steps


def lot(action, status='done', label=None, here=3, remote=5):
    return dict(status=status, action=action, label=label or f'{action} lot', here=here, remote=remote)


SUMMARIES = [
    (([], 0, [], True), 'No orders were pulled in this run.'),
    (([], 0, [], False), 'Nothing was changed in this run.'),
    (([1], 0, []), '1 order pulled into Orders (1 lot).'),
    (([2], 0, []), '1 order pulled into Orders (2 lots).'),
    (([0], 0, []), '1 order pulled into Orders (0 lots).'),
    (([1, 1], 0, []), '2 orders pulled into Orders (1 and 1 lots).'),
    (([3, 1, 2], 0, []), '3 orders pulled into Orders (3, 1 and 2 lots).'),
    (([4, 5, 6, 7], 2, []), '4 orders pulled into Orders (4, 5, 6 and 7 lots) · 2 orders could not be imported.'),
    (([], 1, []), '1 order could not be imported.'),
    (([], 0, [lot('add', label='A')]), '1 lot of loose stock added: A, 5 pieces.'),
    (([], 0, [lot('take', label='T')]), '1 lot of loose stock updated: T, 3 to 5 pieces.'),
    (([], 0, [lot('remove', label='R')]), '1 lot of loose stock removed: R.'),
    (([], 0, [lot('add', label='A1'), lot('add', label='A2'), lot('take', label='T')]),
     '2 lots of loose stock added: A1, 5 pieces · A2, 5 pieces · 1 lot of loose stock updated: T, 3 to 5 pieces.'),
    (([], 0, [lot('add'), lot('add'), lot('take'), lot('remove')]),
     '2 lots of loose stock added · 1 lot of loose stock updated · 1 lot of loose stock removed.'),
    (([], 0, [lot('add', status='failed'), lot('take', status='failed')]), '2 lots could not be changed.'),
    (([], 0, [lot('keep', label='K1'), lot('keep', label='K2'), lot('keep', label='K3'), lot('keep', label='K4')]),
     'K1 kept here · K2 kept here · K3 kept here.'),
    (([], 0, [lot('skip')]), 'No orders were pulled in this run.'),
    (([2], 1, [lot('add', label='A'), lot('remove', status='failed'), lot('keep', label='K')]),
     '1 order pulled into Orders (2 lots) · 1 order could not be imported · 1 lot of loose stock added: A, 5 pieces · '
     '1 lot could not be changed · K kept here.'),
]


@pytest.mark.parametrize('args,expected', SUMMARIES, ids=[str(i) for i in range(len(SUMMARIES))])
def test_the_result_summary_reads_as_before(args, expected):
    placed, failed, lots, *orders_on = args
    assert steps._result_summary(placed, failed, lots, *orders_on) == expected


RUN = dict(
    id='run-1', applied=True, choices=dict(orders='into', stock='sync'),
    candidates=[dict(id='o1', label='Order 1'), dict(id='o2', label='Order 2'), dict(id='o3', label='Order 3')],
    stages=dict(o1=dict(status='done', order_id=11, placed=2, unplaced=1), o2=dict(status='failed', message='No such order')),
    lots=[dict(id='l1', label='Brick red', here=None, remote=4), dict(id='l2', label='Plate white', here=2, remote=6),
          dict(id='l3', label='Tile', here=1, remote=0), dict(id='l4', label='Kept', here=3, remote=1), dict(id='l5', label='Skipped', here=1, remote=2),
          dict(id='l6', label='Failed lot', here=1, remote=2), dict(id='l7', label='Failed, no message', here=1, remote=2), dict(id='l8', label='No stage')],
    lot_stages=dict(l1=dict(status='done', action='add'), l2=dict(status='done', action='take'), l3=dict(status='done', action='remove'),
                    l4=dict(status='done', action='keep'), l5=dict(status='done', action='skip'),
                    l6=dict(status='failed', action='add', message='Lot is gone'), l7=dict(status='failed', action='take')),
)


@pytest.fixture
def page(monkeypatch):
    """Call `step_result` on a run dict; returns what it would render."""
    def call(run, *, events=(41, 42), undone=False):
        @contextmanager
        def no_db():
            yield None
        monkeypatch.setattr(steps, '_db', no_db)
        monkeypatch.setattr(steps, '_load', lambda db, run_id: run)
        monkeypatch.setattr(steps, '_run_audit', lambda db, run_id: (None, list(events), None))
        monkeypatch.setattr(steps, 'all_undone', lambda db, found: undone)
        monkeypatch.setattr(bricklink_run, 'budget', lambda db: dict(left=99))
        monkeypatch.setattr(steps, '_order_url', lambda order_id: f'/orders/{order_id}')
        monkeypatch.setattr(steps, '_render', lambda **context: context)
        return steps.step_result(run['id'])
    return call


def test_the_result_page_values_for_a_mixed_run(page):
    seen = page(RUN)
    assert seen['results'] == [
        dict(label='Order 1', status='done', placed=2, unplaced=1, message=None, order_url='/orders/11'),
        dict(label='Order 2', status='failed', placed=0, unplaced=0, message='No such order', order_url=None)]
    assert [(r['label'], r['status'], r['action'], r['text'], r['message']) for r in seen['lot_results']] == [
        ('Brick red', 'done', 'add', 'Added as loose stock', None), ('Plate white', 'done', 'take', 'Updated to 6 pieces', None),
        ('Tile', 'done', 'remove', 'Removed here', None), ('Kept', 'done', 'keep', 'Kept here', None), ('Skipped', 'done', 'skip', 'Skipped', None),
        ('Failed lot', 'failed', 'add', 'Lot is gone', 'Lot is gone'), ('Failed, no message', 'failed', 'take', 'This lot could not be changed.', None)]
    assert all(set(r) == {'label', 'status', 'action', 'here', 'remote', 'message', 'text'} for r in seen['lot_results'])
    counts = {k: seen[k] for k in ('pulled_count', 'failed_count', 'lots_added', 'lots_updated', 'lots_removed', 'lot_done', 'changed_count')}
    assert counts == dict(pulled_count=1, failed_count=1, lots_added=1, lots_updated=1, lots_removed=1, lot_done=3, changed_count=4)
    assert seen['calls_text'] == '4: 1 orders list, 2 orders, 1 inventory'
    assert seen['subtitle'] == 'Finished just now · 4 of 7 done'
    assert seen['summary'] == ('1 order pulled into Orders (3 lots) · 1 order could not be imported · 1 lot of loose stock added: Brick red, 4 pieces · '
                               '1 lot of loose stock updated: Plate white, 2 to 6 pieces · 1 lot of loose stock removed: Tile · 2 lots could not be changed · Kept kept here.')
    assert (seen['undo_event'], seen['undone'], seen['orders_on'], seen['stock_on'], seen['budget']) == (41, False, True, True, dict(left=99))
    assert (seen['screen'], seen['step']) == ('result', 6)


def test_the_result_page_values_with_orders_or_stock_off_undone_or_nothing_changed(page):
    stock_only = dict(RUN, choices=dict(orders='off', stock='sync'), candidates=[], stages={})
    seen = page(stock_only)
    assert seen['calls_text'] == '1: 1 inventory' and seen['orders_on'] is False and seen['results'] == []
    orders_only = dict(RUN, choices={}, lots=[], lot_stages={})
    seen = page(orders_only)
    assert seen['calls_text'] == '3: 1 orders list, 2 orders' and seen['stock_on'] is False
    assert seen['summary'] == '1 order pulled into Orders (3 lots) · 1 order could not be imported.'
    assert page(RUN, undone=True)['undo_event'] is None and page(RUN, events=())['undo_event'] is None
    nothing = dict(RUN, stages=dict(o2=RUN['stages']['o2']), lot_stages=dict(l4=RUN['lot_stages']['l4']))
    seen = page(nothing)
    assert (seen['changed_count'], seen['undo_event'], seen['summary']) == (0, None, '1 order could not be imported · Kept kept here.')
    empty = dict(RUN, choices=dict(orders='into', stock='off'), stages={}, lot_stages={})
    seen = page(empty)
    assert (seen['summary'], seen['calls_text'], seen['subtitle']) == ('No orders were pulled in this run.', '1: 1 orders list', 'Finished just now · 0 of 0 done')
    assert page(dict(RUN, choices=dict(orders='off', stock='off'), stages={}, lot_stages={}))['summary'] == 'Nothing was changed in this run.'
    both_on_nothing = dict(RUN, choices=dict(orders='into', stock='sync'), stages={}, lot_stages={})
    assert page(both_on_nothing)['summary'] == 'Nothing was changed in this run.'          # with stock on, the orders-only fallback is not said
    odd = dict(RUN, lots=[dict(id='l1', label='Odd', here=1, remote=2), dict(id='l2', label='None', here=1, remote=2)],
               lot_stages=dict(l1=dict(status='done', action='merge'), l2=dict(status='done')))
    assert [r['text'] for r in page(odd)['lot_results']] == ['Removed here', 'Removed here']   # an action the page has no words for reads as removed
