"""P102 #1055: rows(db, run, plans) over hand-built plans, the whole list compared (order included)."""
import json
from pathlib import Path

from brickwork.core.sync import run as sync_run

EXPECTED = Path(__file__).parent / 'sync_run_rows'


class _NoSettings:
    """A db with no sync settings: Brick Owl lots Brick Work cannot place are asked about (the default)."""
    def execute(self, *args):
        return self

    def fetchone(self):
        return None


def _pull(key, kind, number, state, here, remote, **more):
    return dict(dict(key=key, item_id=int(key.split(':')[1]), kind=kind, number=number, name='Set ' + number, remote=remote, here=here, remote_no=number,
                     state=state, tickable=False, count=max(remote - here, 1)), **more)


def _send(key, kind, number, state, here, remote, **more):
    return dict(dict(key=key, item_id=int(key.split(':')[1]), kind=kind, number=number, name='Set ' + number, remote=remote, here=here, remote_no=number,
                     state=state, tickable=False, send=here, action=None), **more)


def _plans():
    pull = [
        _pull('owned:1', 'owned', '1000-1', 'add', 0, 2, tickable=True),
        _pull('wanted:2', 'wanted', '1000-2', 'add', 0, 1, tickable=True, wish_list='Main', wishlist_id=5, list_name='Main', terms_note='new'),
        _pull('owned:3', 'owned', '1000-3', 'conflict', 1, 3, tickable=True),
        _pull('owned:4', 'owned', '1000-4', 'conflict', 3, 1, removable=True, remove_ids=[7, 8], remove_dates=['2026-01-01']),
        _pull('owned:5', 'owned', '1000-5', 'conflict', 2, 0, removable=True, remove_ids=[7, 8], remove_dates=['2026-01-01', '2026-02-02']),
        _pull('owned:6', 'owned', '1000-6', 'conflict', 2, 1, remove_reason='A copy is in a build'),
        _pull('owned:7', 'owned', '1000-7', 'only_here', 1, 0, baseline_remote=1, removable=True, remove_dates=['2026-03-03']),
        _pull('owned:8', 'owned', '1000-8', 'only_here', 1, 0, baseline_remote=1, remove_reason='A copy is in a build'),
        _pull('owned:9', 'owned', '1000-9', 'add', 0, 1, blocked='The list is archived', reason='Archived list'),
        _pull('owned:10', 'owned', '1000-10', 'differs', 1, 2),
        _pull('owned:11', 'owned', '1000-11', 'conflict', 1, 4, tickable=True, kept=True),
        _pull('owned:12', 'owned', '1000-12', 'only_here', 1, 0, kept_gone=True, removable=True, remove_dates=['2026-04-04']),
        _pull('owned:13', 'owned', '1000-13', 'add', 1, 4, tickable=True, baseline_remote=4, baseline_here=1),
        _pull('owned:14', 'owned', '1000-14', 'only_here', 2, 0, kept_gone=True),
        _pull('owned:15', 'owned', '1000-15', 'add', 0, 3, tickable=True),
        _pull('owned:16', 'owned', '1000-16', 'add', 0, 3, tickable=True),
        _pull('owned:17', 'owned', '1000-17', 'add', 0, 3, tickable=True),
        _pull('wanted:18', 'wanted', '1000-18', 'add', 0, 1, tickable=True),
    ]
    send = [
        _send('owned:3', 'owned', '1000-3', 'conflict', 1, 3, tickable=True, send=1, deletes_lot=True, calls=2, lookup=1),
        _send('owned:19', 'owned', '1000-19', 'conflict', 5, 2, reason='No wishlist linked'),
        _send('owned:15', 'owned', '1000-15', 'remove', 2, 3, tickable=True, baseline_here=5, baseline_remote=3, deletes_lot=True),
        _send('owned:16', 'owned', '1000-16', 'change', 2, 3, tickable=True, send=2, baseline_here=5, baseline_remote=3, action='set'),
        _send('owned:17', 'owned', '1000-17', 'remove', 2, 3, tickable=True, baseline_here=1, baseline_remote=3),
        _send('owned:20', 'owned', '1000-20', 'remove', 0, 2, tickable=True, deletes_lot=True),
        _send('owned:7', 'owned', '1000-7', 'add', 1, 0, tickable=True, action='set'),
        _send('wanted:2', 'wanted', '1000-2', 'add', 0, 0, tickable=True, action='set', send=1),
        _send('owned:14', 'owned', '1000-14', 'add', 2, 0, tickable=True, action='set'),
        _send('owned:21', 'owned', '1000-21', 'change', 2, 1, tickable=True, action='set', remote_no='1000-21'),
        _send('owned:22', 'owned', '1000-22', 'change', 4, 1, tickable=True, deletes_lot=True, calls=1),
        _send('owned:23', 'owned', '1000-23', 'info', 1, 1, reason='Nothing to send'),
        _send('owned:10', 'owned', '1000-10', 'info', 1, 2, reason='Not sent: unchanged'),
        _send('owned:9', 'owned', '1000-9', 'add', 0, 1, blocked='Other reason', reason='Other reason'),
        _send('owned:24', 'owned', '1000-24', 'add', 0, 1, blocked='The list is archived', reason='Archived list'),
        _send('wanted:25', 'wanted', '1000-25', 'add', 0, 1, tickable=True, action='set', wishlist_id=7),
    ]
    fields = [
        dict(key='note:owned:30', item_id=30, kind='note', table='copy', number='1000-30', name='Set 1000-30', remote='hello', here='', state='add'),
        dict(key='counts:owned:31', item_id=31, kind='counts', table='copy', number='1000-31', name='Set 1000-31', remote='2/1', here='1/1', state='differs', names=['Used', 'New']),
        dict(key='counts:owned:32', item_id=32, kind='counts', table='copy', number='1000-32', name='Set 1000-32', remote='1/1', here=None, state='differs'),
        dict(key='priority:wanted:33', item_id=33, kind='priority', table='wish', number='1000-33', name='Set 1000-33', remote=3, here=1, state='differs'),
        dict(key='minifig:fig-1', item_id=None, kind='minifig_fewer', table='minifig', number='fig-1', name='Fig', remote=1, here=2, state='fewer'),
        dict(key='minifig:fig-2', item_id=None, kind='minifig_remove', table='minifig', number='fig-2', name='Fig 2', remote=None, here=1, state='remove_here'),
        dict(key='minifig:fig-3', item_id=None, kind='minifig_wish', table='minifig', number='fig-3', name='Fig 3', remote=1, here=None, state='add'),
        dict(key='rating:owned:34', item_id=34, kind='rating', table='copy', number='1000-34', name='Set 1000-34', remote=4, here=0, state='add'),
        dict(key='flag1:owned:3', item_id=3, kind='flag', table='copy', number='1000-3', name='Set 1000-3', remote='a', here='b', state='differs'),
        dict(key='flag1:owned:1', item_id=1, kind='flag', table='copy', number='1000-1', name='Set 1000-1', remote='a', here='b', state='differs'),
        dict(key='note:wanted:35', item_id=35, kind='note', table='wish', number='1000-35', name='Set 1000-35', remote='x', here='', state='add'),
    ]
    unmatched = [
        dict(key='u:1', kind='owned', remote_no='9001', remote=1, reason='Not in the catalogue', lot_ids=[11, 12], boid='b1', wish_list='Main',
             candidates=[dict(kind='set', item_id=101, number='9001-1', name='Nine'), dict(kind='gear', item_id=102, number='G1', name='Gear'),
                         dict(kind='minifigure', item_id=103, number='fig-9', name='Mini'), dict(kind='part', item_id=104, number='3001', name='Brick')]),
        dict(key='u:2', kind='wanted', remote_no='9002', remote=1, reason='Not in the catalogue', boid='b2', wishlist_id=5,
             candidates=[dict(kind='book', item_id=105, number='B1', name='Book'), dict(kind='minifigure', item_id=106, number='fig-8', name='Mini 2'),
                         dict(kind='part', item_id=107, number='3002', name='Plate')]),
        dict(key='u:3', kind='owned', remote_no='9003', remote=1, reason='Not in the catalogue', boid='b3', list_name='Side',
             candidates=[dict(kind='minifigure', item_id=108, number='fig-7', name='Mini 3'), dict(kind='part', item_id=109, number='3003', name='Tile')]),
        dict(key='u:4', kind='wanted', remote_no='9004', remote=1, reason='Not in the catalogue', boid='b4'),
        dict(key='u:5', kind='owned', remote_no='9005', remote=1, reason='Unreadable lot', boid='b5', unreadable=True, lot_ids=[13]),
        dict(key='u:6', kind='owned', remote_no='9006', remote=1, reason='No Brick Owl id'),
    ]
    minifig_unmatched = [dict(key='minifig:u1', kind='minifig', number='fig-u', name='Unknown fig', remote=1, here='', state='unmatched', reason='Not in the catalogue',
                              remote_no='fig-u', tone='x')]
    return dict(pull=dict(rows=pull, unmatched=unmatched, source='rebrickable'), send=dict(rows=send),
                fields=dict(rows=fields, minifig_unmatched=minifig_unmatched, minifig_error='Brickset did not answer', minifig_partial='Only 20 of 40 read'),
                parts=None)


def _read(db, run, plans):
    return sync_run.rows(db, run, plans)


ALL = dict(owned='both', wishlist='both', parts='off', lost='off')


def test_the_rows_of_a_run_over_both_ways_of_rebrickable():
    out = _read(_NoSettings(), dict(directions=ALL, source='rebrickable'), _plans())
    assert out == json.loads((EXPECTED / 'both.json').read_text())


def test_the_rows_of_a_brick_owl_run_with_picked_sets_and_a_direction_off():
    plans = _plans()
    plans['pull'] = dict(plans['pull'], source='brickowl')
    run = dict(directions=dict(ALL, wishlist='to'), source='brickowl', picked=[1, 3, 15, 16, 17, 20, 21, 22, 23, 9, 10, 31, 33], picked_lists=[5, 7])
    out = _read(_NoSettings(), run, plans)
    assert out == json.loads((EXPECTED / 'owl.json').read_text())


def test_the_rows_of_a_brick_owl_run_with_every_direction_on():
    plans = _plans()
    plans['pull'] = dict(plans['pull'], source='brickowl')
    out = _read(_NoSettings(), dict(directions=ALL, source='brickowl'), plans)
    assert out == json.loads((EXPECTED / 'owl_all.json').read_text())
