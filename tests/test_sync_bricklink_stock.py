"""#521 slice B part 1: BrickLink store lots into loose stock (read only at BrickLink). Invented data, no network."""
from contextlib import closing
import hashlib
import json
import sqlite3

import pytest

from brickwork.core import errors
from brickwork.core import orders
from brickwork.core import undo as undoing
from brickwork.core.connect import connect
from brickwork.core.sync import bricklink_run, bricklink_stock
from brickwork.core.sync import run as sync_run
from tests.api2 import app4, coll, pair, world  # noqa: F401

RED = 5


def db_of(pair):
    return closing(connect(pair))


SYNCED = ("FROM main.stock s JOIN main.synced_from f ON f.stock_id=s.id "
          "WHERE f.site='bricklink' AND f.list_key LIKE 'lot:%'")


def live_count(db):
    return db.execute('SELECT count(*) FROM main.stock WHERE archived_at IS NULL').fetchone()[0]


def _lot(inventory_id=1234567, no='3001', color=RED, quantity=340, condition='N', type_='PART', name='Brick 2 x 4'):
    return dict(inventory_id=inventory_id, item=dict(no=no, type=type_, name=name), color_id=color, quantity=quantity,
                new_or_used=condition, unit_price='0.03', remarks='', description='')


def _header(order_id='1001'):
    return dict(order_id=order_id, status='RECEIVED', date_ordered='2026-11-17T10:00:00.000Z', unique_count=1,
                cost=dict(grand_total='9.50', currency_code='EUR'))


def _items(qty=3):
    return [dict(item=dict(no='3001', type='PART', name='Synthetic brick'), color_id=RED, new_or_used='U', quantity=qty,
                 unit_price='0.12', remarks='')]


class FakeBrickLink:
    def __init__(self, lots=None, headers=None, items_by_order=None, *, status_info=None):
        self.lots = list(lots or ())
        self.headers = list(headers or ())
        self.items_by_order = {str(k): v for k, v in (items_by_order or {}).items()}
        self.status_info = status_info if status_info is not None else dict(used_today=0, budget=4400, last_success=None, key_state='set')
        self.lot_calls = 0
        self.list_calls = 0

    def store_lots(self):
        self.lot_calls += 1
        return list(self.lots)

    def list_orders(self, filed=False):
        self.list_calls += 1
        return list(self.headers)

    def order_items(self, order_id):
        return list(self.items_by_order[str(order_id)])

    def status(self):
        return dict(self.status_info)

    def create_lot(self, *args, **kwargs):
        raise AssertionError('BrickLink store lots are read only')

    def update_lot(self, *args, **kwargs):
        raise AssertionError('BrickLink store lots are read only')

    def delete_lot(self, *args, **kwargs):
        raise AssertionError('BrickLink store lots are read only')


def test_plan_states_new_same_differs_gone(pair, world):
    fake = FakeBrickLink(lots=[_lot(1001, quantity=100)])
    with db_of(pair) as db:
        first = bricklink_stock.plan(db, fake)
        assert fake.lot_calls == 1
        assert first['same'] == 0
        assert len(first['lots']) == 1
        lot = first['lots'][0]
        assert lot['id'] == '1001' and lot['state'] == 'new'
        assert lot['label'] != 'BrickLink lot 1001'
        assert lot['detail'] == '3001 · new · 100 pieces'
        internal_color = orders._place(db, 'P', '3001', str(RED))[1]
        assert lot['item_id'] is not None and lot['color_id'] == internal_color and lot['condition'] == 'new'
        assert lot['remote'] == 100 and lot['here'] is None and lot['stock_id'] is None and lot['reason'] is None

        applied = bricklink_stock.apply(db, dict(id='a' * 32, lots=first['lots'], picked_lots=None), {'lot:1001': 'add'},
                                        via='cli', actor='tester')
        assert applied['event'] is not None
        assert applied['stages']['1001'] == dict(status='done', action='add', message=None)
        assert db.execute("SELECT count(*) FROM main.event WHERE entity_kind='sync' AND field=?", (bricklink_stock.FIELD,)).fetchone()[0] == 1
        assert db.execute("SELECT count(*) " + SYNCED + " AND s.archived_at IS NULL").fetchone()[0] == 1

        second = bricklink_stock.plan(db, fake)
        assert second == dict(lots=[], same=1)

        fake.lots = [_lot(1001, quantity=300)]
        third = bricklink_stock.plan(db, fake)
        assert third['same'] == 0 and len(third['lots']) == 1
        differing = third['lots'][0]
        assert differing['state'] == 'differs' and differing['remote'] == 300 and differing['here'] == 100
        assert differing['stock_id'] is not None

        fake.lots = []
        fourth = bricklink_stock.plan(db, fake)
        assert fourth['same'] == 0 and len(fourth['lots']) == 1
        gone = fourth['lots'][0]
        assert gone['state'] == 'gone' and gone['remote'] is None and gone['here'] == 100
        assert gone['id'] == '1001' and gone['stock_id'] is not None


def test_plan_unmatched_and_odd_entries(pair, world):
    fake = FakeBrickLink(lots=[
        _lot(2001, type_='SET'),
        _lot(2002, color=999999),
        _lot(2003, quantity=0),
        None,
        {},
        _lot(2004, quantity='many'),
        _lot(2005, no=None),
    ])
    with db_of(pair) as db:
        plan = bricklink_stock.plan(db, fake)
        by_id = {lot['id']: lot for lot in plan['lots']}
        assert set(by_id) == {'2001', '2002', '2003', '2004', '2005'}
        assert all(by_id[lot_id]['state'] == 'unmatched' for lot_id in by_id)
        assert by_id['2001']['reason'] == 'Only parts are pulled into loose stock'
        assert by_id['2003']['reason'] == 'No quantity at BrickLink'
        assert by_id['2004']['reason'] == 'No quantity at BrickLink'
        assert by_id['2002']['reason'] and by_id['2005']['reason']
        preview = bricklink_stock.rows(dict(id='b' * 32, lots=plan['lots'], picked_lots=None))
        assert all(row['options'] == [] and row['default'] is None for row in preview)


def test_linked_lot_that_is_no_part_or_has_no_quantity_is_unmatched_and_not_also_gone(pair, world):
    fake = FakeBrickLink(lots=[_lot(3001, quantity=5), _lot(3002, quantity=6)])
    with db_of(pair) as db:
        first = bricklink_stock.plan(db, fake)
        bricklink_stock.apply(db, dict(id='h' * 32, lots=first['lots'], picked_lots=None), {})
        linked = bricklink_stock._linked(db, '3001'), bricklink_stock._linked(db, '3002')
        assert all(linked) and linked[0]['id'] != linked[1]['id']           # both lots are linked rows, so the linked branch is the one tested
        db.execute("INSERT INTO main.synced_from(stock_id, site, list_key, synced_at) VALUES(?, 'bricklink', ?, '2026-12-04T00:00:00Z')",
                   (linked[0]['id'], bricklink_stock.LIST_PREFIX + '3009'))      # a second link of the refused row, to a lot BrickLink no longer lists
        fake.lots = [_lot(3001, type_='SET'), _lot(3002, quantity='many')]
        plan = bricklink_stock.plan(db, fake)
        assert plan['same'] == 0
        assert [(lot['id'], lot['state']) for lot in plan['lots']] == [('3001', 'unmatched'), ('3002', 'unmatched')]    # the 3009 link is not 'gone'
        assert plan['lots'][0]['reason'] == 'Only parts are pulled into loose stock'
        assert plan['lots'][1]['reason'] == 'No quantity at BrickLink'


def test_rows_options_and_defaults():
    lots = [
        dict(id='1', state='new', label='Plate 2 x 2 · Black', detail='3022 · new · 340 pieces', item_id=1, color_id=5,
             condition='new', remote=340, here=None, stock_id=None, reason=None),
        dict(id='2', state='differs', label='A', detail='d', item_id=1, color_id=5, condition='new', remote=340, here=300,
             stock_id='s2', reason=None),
        dict(id='3', state='gone', label='B', detail='d', item_id=1, color_id=5, condition='used', remote=None, here=5,
             stock_id='s3', reason=None),
        dict(id='4', state='unmatched', label='C', detail='d', item_id=None, color_id=None, condition=None, remote=None,
             here=None, stock_id=None, reason='No part with this number here'),
    ]
    preview = bricklink_stock.rows(dict(id='r' * 32, lots=lots, picked_lots=None))
    assert [row['key'] for row in preview] == ['lot:1', 'lot:2', 'lot:3', 'lot:4']
    assert preview[0]['options'] == [dict(id='add', label='Add as loose stock'), dict(id='skip', label='Skip')]
    assert preview[0]['default'] == 'add' and preview[0]['note'] is None
    assert [option['id'] for option in preview[1]['options']] == ['take', 'keep']
    assert preview[1]['default'] == 'keep' and preview[1]['note'] == 'Here 300 pieces, at BrickLink 340'
    assert [option['id'] for option in preview[2]['options']] == ['keep', 'remove']
    assert preview[2]['default'] == 'keep' and preview[2]['note'] == 'No longer at BrickLink'
    assert preview[3]['options'] == [] and preview[3]['default'] is None
    assert preview[3]['note'] == 'No part with this number here'


def test_apply_skip_writes_nothing_and_default_adds(pair, world):
    fake = FakeBrickLink(lots=[_lot(1001)])
    with db_of(pair) as db:
        plan = bricklink_stock.plan(db, fake)
        run = dict(id='c' * 32, lots=plan['lots'], picked_lots=None)
        before = db.execute('SELECT count(*) FROM main.event').fetchone()[0]
        skipped = bricklink_stock.apply(db, run, {'lot:1001': 'skip'})
        assert skipped == dict(event=None, stages={})
        assert db.execute('SELECT count(*) FROM main.event').fetchone()[0] == before
        assert db.execute('SELECT count(*) ' + SYNCED).fetchone()[0] == 0
        added = bricklink_stock.apply(db, run, {})
        assert added['stages']['1001']['action'] == 'add'
        assert db.execute('SELECT count(*) ' + SYNCED + ' AND s.archived_at IS NULL').fetchone()[0] == 1


def test_apply_take_and_undo(pair, world):
    fake = FakeBrickLink(lots=[_lot(1001, quantity=100)])
    with db_of(pair) as db:
        baseline = live_count(db)
        first = bricklink_stock.plan(db, fake)
        added = bricklink_stock.apply(db, dict(id='d' * 32, lots=first['lots'], picked_lots=None), {'lot:1001': 'add'})
        fake.lots = [_lot(1001, quantity=120)]
        second = bricklink_stock.plan(db, fake)
        assert second['lots'][0]['state'] == 'differs'
        taken = bricklink_stock.apply(db, dict(id='e' * 32, lots=second['lots'], picked_lots=None), {'lot:1001': 'take'})
        assert taken['stages']['1001'] == dict(status='done', action='take', message=None)
        assert db.execute('SELECT s.quantity ' + SYNCED + ' AND s.archived_at IS NULL').fetchone()[0] == 120
        assert db.execute("SELECT count(*) FROM main.event WHERE entity_kind='sync' AND field=?", (bricklink_stock.FIELD,)).fetchone()[0] == 2

        undoing.undo_event(db, taken['event'])
        assert db.execute('SELECT s.quantity ' + SYNCED + ' AND s.archived_at IS NULL').fetchone()[0] == 100
        undoing.undo_event(db, added['event'])
        assert live_count(db) == baseline
        assert db.execute("SELECT count(*) FROM main.lot WHERE name LIKE 'BrickLink lot %' AND archived_at IS NULL").fetchone()[0] == 0


def test_apply_remove_and_undo(pair, world):
    fake = FakeBrickLink(lots=[_lot(1002, quantity=7)])
    with db_of(pair) as db:
        first = bricklink_stock.plan(db, fake)
        bricklink_stock.apply(db, dict(id='f' * 32, lots=first['lots'], picked_lots=None), {'lot:1002': 'add'})
        fake.lots = []
        gone_plan = bricklink_stock.plan(db, fake)
        assert gone_plan['lots'][0]['state'] == 'gone'
        removed = bricklink_stock.apply(db, dict(id='g' * 32, lots=gone_plan['lots'], picked_lots=None), {'lot:1002': 'remove'})
        assert removed['stages']['1002'] == dict(status='done', action='remove', message=None)
        assert db.execute('SELECT s.archived_at ' + SYNCED).fetchone()[0] is not None
        undoing.undo_event(db, removed['event'])
        assert db.execute('SELECT s.archived_at ' + SYNCED).fetchone()[0] is None


def test_undo_of_a_remove_refuses_beside_a_newer_row_linked_to_the_same_lot(pair, world):
    """#521: the lot came back at BrickLink and a later run added it again; undoing the remove would give it two live rows."""
    fake = FakeBrickLink(lots=[_lot(1002, quantity=7)])
    with db_of(pair) as db:
        first = bricklink_stock.plan(db, fake)
        bricklink_stock.apply(db, dict(id='f' * 32, lots=first['lots'], picked_lots=None), {'lot:1002': 'add'})
        fake.lots = []
        gone_plan = bricklink_stock.plan(db, fake)
        removed = bricklink_stock.apply(db, dict(id='g' * 32, lots=gone_plan['lots'], picked_lots=None), {'lot:1002': 'remove'})
        fake.lots = [_lot(1002, quantity=9)]
        back = bricklink_stock.plan(db, fake)
        assert back['lots'][0]['state'] == 'new'
        bricklink_stock.apply(db, dict(id='i' * 32, lots=back['lots'], picked_lots=None), {'lot:1002': 'add'})
        assert db.execute('SELECT count(*) ' + SYNCED + ' AND s.archived_at IS NULL').fetchone()[0] == 1
        with pytest.raises(ValueError, match='Something from this sync has changed since'):
            undoing.undo_event(db, removed['event'])
        assert db.execute('SELECT count(*) ' + SYNCED + ' AND s.archived_at IS NULL').fetchone()[0] == 1


def test_undo_blocked_after_later_change(pair, world):
    fake = FakeBrickLink(lots=[_lot(1001, quantity=100)])
    with db_of(pair) as db:
        plan = bricklink_stock.plan(db, fake)
        applied = bricklink_stock.apply(db, dict(id='h' * 32, lots=plan['lots'], picked_lots=None), {'lot:1001': 'add'})
        stock_id = db.execute('SELECT s.id ' + SYNCED + ' AND s.archived_at IS NULL').fetchone()[0]
        db.execute('UPDATE main.stock SET quantity=999 WHERE id=?', (stock_id,))
        with pytest.raises(ValueError, match='Something from this sync has changed since'):
            undoing.undo_event(db, applied['event'])


def test_run_apply_lot_receipt_audit_and_undo_with_orders(pair, world):
    fake = FakeBrickLink(lots=[_lot(1001, quantity=100)], headers=[_header()], items_by_order={'1001': _items()})
    with db_of(pair) as db:
        baseline = live_count(db)
        bricklink_run.save_choices(db, dict(orders_dir='into', stock_dir='into', since_on='', since='', status='received_paid', region='eu'))
        run = bricklink_run.start(db, client=fake)
        assert fake.list_calls == 1 and fake.lot_calls == 1
        assert len(run['lots']) == 1
        picked = bricklink_run.save_pick(db, run['id'], {'1001'}, lot_ids=['1001'])
        assert picked['picked'] == ['1001'] and picked['picked_lots'] == ['1001']
        applied = bricklink_run.apply(db, run['id'], {'order:1001': 'pull', 'lot:1001': 'add'}, client=fake, via='cli', actor='tester')
        assert applied['applied'] is True
        order_event = applied['stages']['1001']['event']
        assert order_event is not None
        assert applied['lot_stages']['1001'] == dict(status='done', action='add', message=None)
        stock_event = db.execute("SELECT id FROM main.event WHERE entity_kind='sync' AND field=?", (bricklink_stock.FIELD,)).fetchone()[0]
        audit_row = db.execute(
            "SELECT new_value FROM main.event WHERE entity_kind='sync' AND entity_id='bricklink' AND field='run' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert json.loads(audit_row['new_value']) == dict(run=run['id'], events=[order_event, stock_event])

        event_count = db.execute('SELECT count(*) FROM main.event').fetchone()[0]
        again = bricklink_run.apply(db, run['id'], {'order:1001': 'pull', 'lot:1001': 'add'}, client=fake)
        assert again == applied
        assert db.execute('SELECT count(*) FROM main.event').fetchone()[0] == event_count

        undone = sync_run.undo_run(db, order_event)
        assert {order_event, stock_event} <= set(undone)
        assert [row[0] for row in db.execute('SELECT phase FROM main.order_document ORDER BY id')] == ['undone']
        assert live_count(db) == baseline


def _listed(pair, *entries):
    """BrickLink catalogue rows `(type, number, name)` the offline fixture does not ship."""
    with sqlite3.connect(pair.with_name('catalogue.db')) as db:
        build = db.execute('SELECT max(id) FROM build').fetchone()[0]
        db.executemany('INSERT INTO bricklink_item(item_type,item_no,name,name_key,build_id) VALUES(?,?,?,?,?)',
                       [(t, n, name, name.lower(), build) for t, n, name in entries])


def _stock_hash(db):
    rows = [tuple(row) for row in db.execute('SELECT * FROM main.stock ORDER BY id')]
    return hashlib.sha256(repr(rows).encode()).hexdigest()


def test_second_plan_cannot_add_a_linked_lot_twice(pair, world):
    fake = FakeBrickLink(lots=[_lot(4101, quantity=100)])
    with db_of(pair) as db:
        first = bricklink_stock.plan(db, fake)
        second = bricklink_stock.plan(db, fake)
        assert first['lots'][0]['state'] == second['lots'][0]['state'] == 'new'
        applied = bricklink_stock.apply(db, dict(id='i' * 32, lots=first['lots'], picked_lots=None), {'lot:4101': 'add'})
        assert applied['stages']['4101'] == dict(status='done', action='add', message=None)
        again = bricklink_stock.apply(db, dict(id='j' * 32, lots=second['lots'], picked_lots=None), {'lot:4101': 'add'})
        assert again['stages']['4101'] == dict(status='failed', action='add', message='Already here from an earlier sync')
        assert db.execute('SELECT count(*) ' + SYNCED + ' AND s.archived_at IS NULL').fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM main.lot WHERE name='BrickLink lot 4101' AND archived_at IS NULL").fetchone()[0] == 1


def test_take_refuses_when_the_row_changed_since_the_preview(pair, world):
    fake = FakeBrickLink(lots=[_lot(1001, quantity=100)])
    with db_of(pair) as db:
        first = bricklink_stock.plan(db, fake)
        bricklink_stock.apply(db, dict(id='k' * 32, lots=first['lots'], picked_lots=None), {'lot:1001': 'add'})
        fake.lots = [_lot(1001, quantity=120)]
        plan = bricklink_stock.plan(db, fake)
        assert plan['lots'][0]['state'] == 'differs' and plan['lots'][0]['here'] == 100 and plan['lots'][0]['remote'] == 120
        stock_id = plan['lots'][0]['stock_id']
        db.execute('UPDATE main.stock SET quantity=105 WHERE id=?', (stock_id,))
        applied = bricklink_stock.apply(db, dict(id='l' * 32, lots=plan['lots'], picked_lots=None), {'lot:1001': 'take'})
        assert applied['stages']['1001'] == dict(status='failed', action='take', message='Changed since the preview · run again')
        assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (stock_id,)).fetchone()[0] == 105
        receipt = json.loads(db.execute("SELECT new_value FROM main.event WHERE entity_kind='sync' AND field=? ORDER BY id DESC LIMIT 1",
                                        (bricklink_stock.FIELD,)).fetchone()[0])
        assert receipt['edits'] == []


def test_linked_lot_at_quantity_zero_is_gone_and_unresolvable_linked_lot_is_differs(pair, world):
    fake = FakeBrickLink(lots=[_lot(1001, quantity=100)])
    with db_of(pair) as db:
        first = bricklink_stock.plan(db, fake)
        bricklink_stock.apply(db, dict(id='m' * 32, lots=first['lots'], picked_lots=None), {'lot:1001': 'add'})
        fake.lots = [_lot(1001, quantity=0)]
        plan = bricklink_stock.plan(db, fake)
        assert len(plan['lots']) == 1 and plan['same'] == 0
        gone = plan['lots'][0]
        assert gone['id'] == '1001' and gone['state'] == 'gone' and gone['remote'] is None and gone['here'] == 100
        assert all(lot['state'] != 'unmatched' for lot in plan['lots'])
        preview = bricklink_stock.rows(dict(id='n' * 32, lots=plan['lots'], picked_lots=None))
        assert [option['id'] for option in preview[0]['options']] == ['keep', 'remove']
        fake.lots = [_lot(1001, color=999999, quantity=50)]
        plan = bricklink_stock.plan(db, fake)
        assert len(plan['lots']) == 1
        differs = plan['lots'][0]
        assert differs['state'] == 'differs' and differs['here'] == 100 and differs['remote'] == 50
        fake.lots = [_lot(1001, quantity=50, type_='SET')]      # still at BrickLink, only not a part: never offered for removal
        plan = bricklink_stock.plan(db, fake)
        assert len(plan['lots']) == 1 and plan['lots'][0]['state'] == 'unmatched'
        fake.lots = [_lot(1001, quantity=None)]
        plan = bricklink_stock.plan(db, fake)
        assert len(plan['lots']) == 1 and plan['lots'][0]['state'] == 'unmatched'


def test_plan_that_would_need_a_new_local_item_writes_nothing(pair, world):
    _listed(pair, ('P', 'onlybl9001', 'BrickLink-only plate 2 x 2'))
    fake = FakeBrickLink(lots=[_lot(7001, no='onlybl9001', name='BrickLink-only plate 2 x 2', quantity=25)])
    with db_of(pair) as db:
        tables = ('item', 'item_link', 'stock', 'lot', 'synced_from', 'event')
        def counts():
            return {table: db.execute('SELECT count(*) FROM main.' + table).fetchone()[0] for table in tables}
        before = counts()
        plan = bricklink_stock.plan(db, fake)
        assert len(plan['lots']) == 1
        lot = plan['lots'][0]
        assert lot['id'] == '7001' and lot['state'] == 'new' and lot['item_id'] is None
        assert lot['no'] == 'onlybl9001' and lot['color_key'] == str(RED)
        assert counts() == before
        applied = bricklink_stock.apply(db, dict(id='o' * 32, lots=plan['lots'], picked_lots=None), {'lot:7001': 'add'})
        assert applied['stages']['7001'] == dict(status='done', action='add', message=None)
        item = db.execute("SELECT id FROM item WHERE born_provider='bricklink' AND born_namespace='P' AND born_key='onlybl9001'").fetchone()
        assert item is not None
        assert db.execute('SELECT count(*) ' + SYNCED + ' AND s.archived_at IS NULL').fetchone()[0] == 1
        assert db.execute('SELECT s.quantity ' + SYNCED + ' AND s.archived_at IS NULL').fetchone()[0] == 25


def test_duplicate_inventory_ids_in_one_plan_keep_the_first(pair, world):
    fake = FakeBrickLink(lots=[_lot(8001, quantity=11), _lot(8001, quantity=99)])
    with db_of(pair) as db:
        plan = bricklink_stock.plan(db, fake)
        assert len(plan['lots']) == 1 and plan['same'] == 0
        lot = plan['lots'][0]
        assert lot['id'] == '8001' and lot['state'] == 'new' and lot['remote'] == 11
        assert lot['detail'] == '3001 · new · 11 pieces'


def test_starting_a_run_with_loose_stock_writes_no_collection_rows(pair, world):
    _listed(pair, ('P', 'onlybl9002', 'BrickLink-only plate 4 x 4'))
    fake = FakeBrickLink(lots=[_lot(9001, quantity=10), _lot(9002, no='onlybl9002', name='BrickLink-only plate 4 x 4', quantity=20)])
    with db_of(pair) as db:
        bricklink_run.save_choices(db, dict(orders_dir='off', stock_dir='into', since_on='', since='', status='received_paid', region='eu'))
        tables = ('item', 'item_link', 'stock', 'lot', 'synced_from')
        before = {table: db.execute('SELECT count(*) FROM main.' + table).fetchone()[0] for table in tables}
        stock_before = _stock_hash(db)
        run = bricklink_run.start(db, client=fake)
        assert len(run['lots']) == 2
        assert {table: db.execute('SELECT count(*) FROM main.' + table).fetchone()[0] for table in tables} == before


def test_the_same_run_applied_again_writes_nothing_more(pair, world):
    """#521: a run's loose-stock pull is marked applied in its own transaction, so a retry after an interruption adds nothing twice."""
    fake = FakeBrickLink(lots=[_lot(4201, quantity=50)])
    with db_of(pair) as db:
        run = dict(id='k' * 32, lots=bricklink_stock.plan(db, fake)['lots'], picked_lots=None)
        first = bricklink_stock.apply(db, run, {'lot:4201': 'add'})
        events = db.execute('SELECT count(*) FROM main.event').fetchone()[0]
        again = bricklink_stock.apply(db, run, {'lot:4201': 'add'})
        assert again['event'] == first['event'] and again['already_applied']
        assert again['stages'] == first['stages']      # the result page can still list the lots after a stop before the run was saved
        assert bricklink_stock.apply(db, run, {'lot:4201': 'skip'})['event'] == first['event']
        assert db.execute('SELECT count(*) FROM main.event').fetchone()[0] == events
        assert db.execute('SELECT count(*) ' + SYNCED + ' AND s.archived_at IS NULL').fetchone()[0] == 1
