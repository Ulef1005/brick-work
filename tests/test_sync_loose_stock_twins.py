"""P031 #968 characterisation: the three loose-stock pulls (BrickLink stock add, Brick Owl lots, Rebrickable part lists) and the Brickset
set-fields pull write, and reverse, the same rows in the same order. One pull and its Undo per site, snapshotting the live lots, stock,
tag links and tags and the event trail (kind, field, lot name, origin), so that merging the twin helpers cannot change one of them."""
from contextlib import closing
import json

import pytest

from brickwork.core import sync, undo as undoing
from brickwork.core.connect import connect
from brickwork.core.sync import bricklink_stock, brickowl_lots, part_lists, set_fields
from tests.app4 import Coll
from tests.test_bw_sync import pair, store  # noqa: F401
from tests.test_rebrickable_part_lists import ready
from tests.test_sync_bricklink_stock import FakeBrickLink, _lot
from tests.test_sync_brickowl_lots_522 import db, lots_plan, part_lot, remote  # noqa: F401


def live(db):
    """What the person sees: the live lots, the live stock with its lot, the tag links and the live tags (names, never ids)."""
    lots = sorted(r[0] for r in db.execute('SELECT name FROM main.lot WHERE archived_at IS NULL'))
    stock = sorted(tuple(r) for r in db.execute(
        'SELECT s.kind, s.item_id, s.color_id, s.quantity, l.name FROM main.stock s LEFT JOIN main.lot l ON l.id=s.lot_id WHERE s.archived_at IS NULL'))
    links = sorted(tuple(r) for r in db.execute(
        'SELECT s.item_id, s.color_id, f.name FROM main.stock_flag sf JOIN main.stock s ON s.id=sf.stock_id JOIN main.flag f ON f.id=sf.flag_id '
        'WHERE s.archived_at IS NULL'))
    tags = sorted(tuple(r) for r in db.execute('SELECT name, kind FROM main.flag WHERE archived_at IS NULL'))
    return dict(lots=lots, stock=stock, links=links, tags=tags)


def links_all(db):
    return db.execute('SELECT count(*) FROM main.stock_flag').fetchone()[0]


def mark(db):
    return db.execute('SELECT coalesce(max(id), 0) FROM main.event').fetchone()[0]


def trail(db, since):
    """The events after `since`, in order, as (kind, field, lot name or None, origin)."""
    out = []
    for r in db.execute('SELECT entity_kind, entity_id, field, via FROM main.event WHERE id>? ORDER BY id', (since,)):
        name = db.execute('SELECT name FROM main.lot WHERE id=?', (r['entity_id'],)).fetchone() if r['entity_kind'] == 'lot' else None
        out.append((r['entity_kind'], r['field'], name[0] if name else None, r['via']))
    return out


def lot_events(rows):
    return [(f, name) for kind, f, name, _ in rows if kind == 'lot']


def archived_lots(db):
    return sorted(r[0] for r in db.execute('SELECT name FROM main.lot WHERE archived_at IS NOT NULL'))


def undone(db, event):
    return db.execute('SELECT event_id, undo_event_id FROM main.event_undo WHERE event_id=?', (event,)).fetchall()


# ---- BrickLink stock ------------------------------------------------------------------------------------------------------------

def test_bricklink_two_lots_round_trip_archives_the_empty_lots_in_reverse_order(pair):
    fake = FakeBrickLink(lots=[_lot(1001, quantity=100), _lot(1002, no='3023', color=1, quantity=7)])
    with closing(connect(pair)) as db:
        before = live(db)
        plan = bricklink_stock.plan(db, fake)
        start = mark(db)
        applied = bricklink_stock.apply(db, dict(id='a' * 32, lots=plan['lots'], picked_lots=None), {}, via='api', actor='tester')
        assert [r[:2] for r in trail(db, start)].count(('lot', 'created')) == 2
        pulled = trail(db, start)
        assert lot_events(pulled) == [('created', 'BrickLink lot 1001'), ('created', 'BrickLink lot 1002')]
        assert len(live(db)['stock']) == len(before['stock']) + 2 and live(db)['links'] == before['links']
        mid = mark(db)
        undoing.undo_event(db, applied['event'], via='api', actor='tester')
        back = trail(db, mid)
        assert lot_events(back) == [('archived_at', 'BrickLink lot 1002'), ('archived_at', 'BrickLink lot 1001')]
        assert {via for kind, *_, via in pulled + back if kind == 'lot'} == {'api'}
        assert live(db) == before and links_all(db) == 0
        assert archived_lots(db) == ['BrickLink lot 1001', 'BrickLink lot 1002']
        assert len(undone(db, applied['event'])) == 1


def test_bricklink_lot_that_still_holds_stock_is_not_archived(pair):
    fake = FakeBrickLink(lots=[_lot(1001, quantity=100)])
    with closing(connect(pair)) as db:
        plan = bricklink_stock.plan(db, fake)
        applied = bricklink_stock.apply(db, dict(id='b' * 32, lots=plan['lots'], picked_lots=None), {})
        lot_id = db.execute("SELECT id FROM main.lot WHERE name='BrickLink lot 1001'").fetchone()[0]
        Coll(db).add_stock('part', Coll(db).item('parts', '3023'), colour=Coll(db).colour('15'), quantity=1, lot=lot_id)
        undoing.undo_event(db, applied['event'])
        assert db.execute('SELECT archived_at FROM main.lot WHERE id=?', (lot_id,)).fetchone()[0] is None
        assert len(live(db)['stock']) == 1


# ---- Brick Owl lots -------------------------------------------------------------------------------------------------------------

def owl_pull(db, remote):
    remote.lots += [part_lot('2', '3001-55', 3)]
    plan = lots_plan(db)[1]['parts']
    return brickowl_lots.apply(db, plan['id'], [plan['rows'][0]['key']])


def test_brickowl_round_trip_leaves_what_was_there_and_keeps_the_event_order(db, remote):
    before = live(db)
    start = mark(db)
    result = owl_pull(db, remote)
    receipt = trail(db, start)
    assert lot_events(receipt) == [('created', 'Brick Owl collection')]
    assert [(k, f) for k, f, *_ in receipt if k != 'lot'][-1] == ('sync', 'brickowl_lots_receipt')
    assert live(db)['tags'] == sorted(before['tags'] + [('imported from Brick Owl', 'tag')]) and len(live(db)['links']) == 1
    mid = mark(db)
    sync.undo(db, result['event_id'])
    back = trail(db, mid)
    assert lot_events(back) == [('archived_at', 'Brick Owl collection')] and back[-1][:2] == ('sync', 'undo')
    assert live(db) == before and links_all(db) == 0
    assert undone(db, result['event_id'])[0][0] == result['event_id']


def test_brickowl_an_existing_tag_survives_the_undo(db, remote):
    Coll(db).flag('imported from Brick Owl', 'tag')
    before = live(db)
    result = owl_pull(db, remote)
    assert sync.undo(db, result['event_id']) is not None
    assert live(db) == before and ('imported from Brick Owl', 'tag') in live(db)['tags']


def test_brickowl_a_tag_made_by_the_pull_survives_while_another_row_carries_it(db, remote):
    c = Coll(db)
    result = owl_pull(db, remote)
    tag = db.execute("SELECT id FROM main.flag WHERE name='imported from Brick Owl'").fetchone()[0]
    other = c.add_stock('part', c.item('parts', '3023'), colour=c.colour('15'), quantity=1)
    c.tag('stock', other, tag)
    sync.undo(db, result['event_id'])
    assert db.execute('SELECT archived_at FROM main.flag WHERE id=?', (tag,)).fetchone()[0] is None
    assert [r[0] for r in db.execute('SELECT flag_id FROM main.stock_flag')] == [tag]


def test_brickowl_a_tag_nobody_carries_is_deleted_by_the_undo(db, remote):
    result = owl_pull(db, remote)
    sync.undo(db, result['event_id'])
    assert not db.execute("SELECT 1 FROM main.flag WHERE name='imported from Brick Owl'").fetchone()


def test_brickowl_lot_that_still_holds_stock_is_not_archived(db, remote):
    c = Coll(db)
    result = owl_pull(db, remote)
    lot_id = db.execute("SELECT id FROM main.lot WHERE name='Brick Owl collection'").fetchone()[0]
    c.add_stock('part', c.item('parts', '3023'), colour=c.colour('15'), quantity=1, lot=lot_id)
    sync.undo(db, result['event_id'])
    assert db.execute('SELECT archived_at FROM main.lot WHERE id=?', (lot_id,)).fetchone()[0] is None


# ---- Rebrickable part lists -----------------------------------------------------------------------------------------------------

def parts_pull(store, lists=(31, 32)):
    remote = ready(store, lists)
    return part_lists.apply(store, part_lists.plan(store, http=remote)['id'], via='api', actor='tester')


def test_part_lists_round_trip_leaves_what_was_there_and_keeps_the_event_order(store):
    before = live(store)
    start = mark(store)
    result = parts_pull(store)
    receipt = trail(store, start)
    assert lot_events(receipt) == [('created', 'Bin A'), ('created', 'Bin B')]
    assert receipt[-1] == ('sync', 'parts_receipt', None, 'api') and {via for kind, *_, via in receipt if kind == 'lot'} == {'api'}
    assert len(live(store)['links']) == 3
    mid = mark(store)
    sync.undo(store, result['event_id'])
    back = trail(store, mid)
    assert lot_events(back) == [('archived_at', 'Bin A'), ('archived_at', 'Bin B')] and back[-1][:2] == ('sync', 'undo')
    assert live(store) == before and links_all(store) == 0
    assert sync._setting(store, 'rebrickable', 'link')['part_list_lots'] == {}
    assert undone(store, result['event_id'])[0][0] == result['event_id']


def test_part_lists_an_existing_tag_survives_the_undo(store):
    Coll(store).flag('imported from Rebrickable', 'tag')
    before = live(store)
    result = parts_pull(store, (31,))
    sync.undo(store, result['event_id'])
    assert live(store) == before and ('imported from Rebrickable', 'tag') in live(store)['tags']


def test_part_lists_a_tag_made_by_the_pull_survives_while_another_row_carries_it(store):
    c = Coll(store)
    result = parts_pull(store, (31,))
    tag = store.execute("SELECT id FROM main.flag WHERE name='imported from Rebrickable'").fetchone()[0]
    copy = store.execute('SELECT id FROM main.copy WHERE archived_at IS NULL LIMIT 1').fetchone()[0]
    c.tag('copy', copy, tag)
    sync.undo(store, result['event_id'])
    assert store.execute('SELECT archived_at FROM main.flag WHERE id=?', (tag,)).fetchone()[0] is None
    assert links_all(store) == 0


def test_part_lists_lot_that_still_holds_stock_is_not_archived(store):
    c = Coll(store)
    result = parts_pull(store, (31,))
    lot_id = store.execute("SELECT id FROM main.lot WHERE name='Bin A'").fetchone()[0]
    c.add_stock('part', c.item('parts', '3023'), colour=c.colour('14'), quantity=1, lot=lot_id)
    sync.undo(store, result['event_id'])
    assert store.execute('SELECT archived_at FROM main.lot WHERE id=?', (lot_id,)).fetchone()[0] is None
    assert sync._setting(store, 'rebrickable', 'link')['part_list_lots'] == {'31': lot_id}


# ---- Brickset set fields --------------------------------------------------------------------------------------------------------

def test_set_fields_a_created_tag_still_in_use_by_another_copy_survives_the_undo(pair):
    with closing(connect(pair)) as db:
        c = Coll(db)
        c.add_copy('1000-1')
        c.add_copy('2070-1')
        result = set_fields.apply(db, set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {})['id'])
        tag = db.execute("SELECT id FROM main.flag WHERE kind='tag' AND archived_at IS NULL AND name LIKE 'Brickset flag%'").fetchone()[0]
        c.tag('copy', db.execute("SELECT c.id FROM main.copy c JOIN main.item i ON i.id=c.item_id WHERE i.born_key='2070-1'").fetchone()[0], tag)
        undoing.undo_event(db, result['event_id'])
        assert db.execute('SELECT archived_at FROM main.flag WHERE id=?', (tag,)).fetchone()[0] is None
        assert db.execute('SELECT count(*) FROM main.copy_flag').fetchone()[0] == 1


def test_set_fields_an_unused_created_tag_is_deleted_by_the_undo(pair):
    with closing(connect(pair)) as db:
        Coll(db).add_copy('1000-1')
        before = live(db)
        result = set_fields.apply(db, set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {})['id'])
        undoing.undo_event(db, result['event_id'])
        assert live(db) == before and not db.execute("SELECT 1 FROM main.flag WHERE name LIKE 'Brickset flag%'").fetchone()


def _figure(db, number):
    return Coll(db).local('minifigure', 'Castle Guard', born_key=number)


def test_set_fields_minifig_loose_row_is_skipped_when_the_count_drifted_since_the_plan(pair):
    with closing(connect(pair)) as db:
        item = _figure(db, 'syn501')
        plan = set_fields.plan(db, {}, {}, minifigs={'syn501': dict(loose=3, wanted=False, name='Castle Guard')})
        assert [(r['kind'], r['here'], r['quantity']) for r in plan['rows']] == [('minifig_loose', 0, 3)]
        Coll(db).add_stock('minifigure', item, quantity=1)
        result = set_fields.apply(db, plan['id'])
        assert result['counts']['skipped'] == 1
        assert db.execute("SELECT sum(quantity) FROM main.stock WHERE kind='minifigure' AND archived_at IS NULL").fetchone()[0] == 1


def test_set_fields_minifig_wish_is_skipped_once_when_a_live_wish_appeared_since_the_plan(pair):
    with closing(connect(pair)) as db:
        item = _figure(db, 'syn502')
        plan = set_fields.plan(db, {}, {}, minifigs={'syn502': dict(loose=0, wanted=True, name='Castle Guard')})
        assert [r['kind'] for r in plan['rows']] == ['minifig_wish']
        db.execute("INSERT INTO main.wish(id, wishlist_id, kind, item_id, quantity, added_at, updated_at) "
                   "VALUES('w1', 'default', 'minifigure', ?, 1, 'x', 'x')", (item,))
        db.commit()
        result = set_fields.apply(db, plan['id'])
        assert result['counts']['skipped'] == 1
        receipt = db.execute("SELECT new_value FROM main.event WHERE entity_kind='sync' AND field=? ORDER BY id DESC", (set_fields.FIELD,)).fetchone()[0]
        assert json.loads(receipt)['skipped'] == [dict(table='wish', id='w1')]


def _forget_file(db, plan_id, days=0):
    path = sync._root(db) / (plan_id + '.json')
    if days:
        from datetime import timedelta
        plan = json.loads(path.read_text())
        plan['created_at'] = (sync.now() - sync.PLAN_TTL - timedelta(days=days)).isoformat()
        path.write_text(json.dumps(plan))
        db.execute('UPDATE main.plan SET created_at=? WHERE id=?', (plan['created_at'], plan_id))
        db.commit()
    else:
        path.unlink()


@pytest.mark.parametrize('days', [0, 2])      # the file gone, then the file and the marker older than PLAN_TTL
def test_a_part_lists_plan_applied_before_answers_already_applied_when_its_file_is_gone_or_old(store, days):      # #1205
    plan = part_lists.plan(store, http=ready(store))
    first = part_lists.apply(store, plan['id'])
    _forget_file(store, plan['id'], days)
    assert part_lists.apply(store, plan['id']) == dict(event_id=first['event_id'], already_applied=True, counts=first['counts'])
    with pytest.raises(sync.PlanExpired):
        part_lists.apply(store, 'e' * 32)


@pytest.mark.parametrize('days', [0, 2])
def test_a_set_fields_plan_applied_before_answers_already_applied_when_its_file_is_gone_or_old(pair, days):      # #1205
    with closing(connect(pair)) as db:
        Coll(db).add_copy('1000-1')
        plan = set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {})
        first = set_fields.apply(db, plan['id'])
        _forget_file(db, plan['id'], days)
        assert set_fields.apply(db, plan['id']) == dict(event_id=first['event_id'], already_applied=True, counts=first['counts'])
        with pytest.raises(sync.PlanExpired):
            set_fields.apply(db, 'e' * 32)
