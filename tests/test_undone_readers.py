"""Every reader of "not undone" (P007, #948): a live event and an undone event per reader, and what each returns. They read `event_undo` through
`undoing.undone_sql`; these tests pin the answers so the swap from hand-written SQL changes nothing. The all-undone rule of a BrickLink run
(0, 1 of 2, 2 of 2 events undone, and no events at all) is pinned through the pages that apply it. Invented data."""
import json

import pytest

from brickwork.core import add, own_import, set_scoring, stickers, sync, undo
from brickwork.core.importer import bricktracker
from brickwork.web import sync_bricklink, sync_views
from tests.app4 import coll, pair  # noqa: F401 (fixtures)

AT = '2026-10-14T21:10:00Z'


def event(db, kind, entity_id, field, value=None, at=AT):
    body = value if value is None or isinstance(value, str) else json.dumps(value)
    return db.execute("INSERT INTO main.event(at, via, entity_kind, entity_id, field, new_value) VALUES(?, 'app', ?, ?, ?, ?)",
                      (at, kind, entity_id, field, body)).lastrowid


def undone(db, *event_ids):
    for event_id in event_ids:
        closing_event = event(db, 'test', 'undo', 'undo', {'undoes': event_id})
        db.execute('INSERT INTO main.event_undo(event_id, undo_event_id) VALUES(?, ?)', (event_id, closing_event))
    db.commit()


def receipt_of(db, kind, entity_id, field, value, *, undo_it=False, at=AT):
    event_id = event(db, kind, entity_id, field, value, at)
    if undo_it:
        undone(db, event_id)
    db.commit()
    return event_id


def test_an_add_fetch_receipt_is_unsettled_only_while_it_is_not_undone(coll):
    db = coll.db
    coll.add_copy()
    item = db.execute("SELECT id FROM main.item WHERE kind='set' LIMIT 1").fetchone()[0]
    source = db.execute('SELECT id FROM main.source LIMIT 1').fetchone()[0]
    ids = []
    for _ in range(2):
        ids.append(db.execute("INSERT INTO main.job(source, kind, item_id, state, via, created_at, updated_at) VALUES(?, 'rebrickable_set', ?, 'done', 'app', ?, ?)",
                              (source, item, AT, AT)).lastrowid)
    live_receipt = receipt_of(db, 'add', 'add:live', 'receipt', {'batch': 'live', 'fetch_job': ids[0]})
    dead_receipt = receipt_of(db, 'add', 'add:dead', 'receipt', {'batch': 'dead', 'fetch_job': ids[1]}, undo_it=True)
    assert [r[0] for r in db.execute(f'SELECT e.id {add.UNSETTLED} ORDER BY e.id')] == [live_receipt]
    assert add.has_unsettled_fetches(db)
    undone(db, live_receipt)
    assert [r[0] for r in db.execute(f'SELECT e.id {add.UNSETTLED}')] == []
    assert dead_receipt != live_receipt and not add.has_unsettled_fetches(db)


def test_the_import_readers_skip_an_undone_receipt(coll):
    db = coll.db
    receipt_of(db, 'import', 'own:live', 'receipt', {'source': own_import.SOURCE, 'origin': {'own-live': 1}})
    receipt_of(db, 'import', 'own:dead', 'receipt', {'source': own_import.SOURCE, 'origin': {'own-dead': 1}}, undo_it=True)
    receipt_of(db, 'import', 'bt:live', 'receipt', {'source': 'tracker', 'origin': {'bt-live': 1}})
    receipt_of(db, 'import', 'bt:dead', 'receipt', {'source': 'tracker', 'origin': {'bt-dead': 1}}, undo_it=True)
    assert own_import._imported(db) == {'own-live'}
    assert bricktracker._imported(db) == {'own-live', 'bt-live'}


def test_a_sticker_decision_is_the_newest_choice_that_was_not_undone_and_a_later_choice_blocks_undoing_a_clear(coll):
    db = coll.db
    only_dead = receipt_of(db, 'stock_sticker', 's1', 'confirm', {'set_item_id': 22, 'sheet_item_id': 6, 'stock_id': 's1'}, undo_it=True)
    assert stickers.decision(db, 's1') is None and only_dead
    live = event(db, 'stock_sticker', 's2', 'confirm', {'set_item_id': 11, 'sheet_item_id': 5, 'stock_id': 's2'})
    dead = event(db, 'stock_sticker', 's2', 'clear', {'flag_id': 'f', 'stock_id': 's2'})
    undone(db, dead)
    assert stickers.decision(db, 's2')['set_item_id'] == 11 and stickers.decision(db, 's2')['event_id'] == live


def test_undoing_a_clear_is_blocked_by_a_later_live_choice_only(coll):
    db = coll.db
    clear = event(db, 'stock_sticker', 's3', 'clear', {'stock_id': 's3', 'flag_id': 'f'})
    later = event(db, 'stock_sticker', 's3', 'confirm', {'set_item_id': 11, 'sheet_item_id': 5, 'stock_id': 's3'})
    db.commit()
    row = db.execute('SELECT * FROM main.event WHERE id=?', (clear,)).fetchone()
    with pytest.raises(ValueError, match='changed since'):
        stickers._undo_clear(db, row, 'app', None)
    undone(db, later)
    with pytest.raises(ValueError, match='This part line is gone'):
        stickers._undo_clear(db, row, 'app', None)


def test_the_scoring_engine_reads_the_newest_sticker_choice_that_was_not_undone(coll):
    db = coll.db
    part, colour = coll.item('parts', '3001'), coll.colour('4')
    stock = coll.add_stock('part', part, colour=colour, quantity=3)
    coll.tag('stock', stock, coll.flag('Sticker'))
    event(db, 'stock_sticker', stock, 'confirm', {'set_item_id': 7, 'sheet_item_id': 5})
    receipt_of(db, 'stock_sticker', stock, 'confirm', {'set_item_id': 9, 'sheet_item_id': 5}, undo_it=True)
    _, flags = set_scoring._stock_rows(db, '', ())
    assert flags[(part, colour)] >= {'Sticker', f'{set_scoring.CONFIRMED_PREFIX}7'} and f'{set_scoring.CONFIRMED_PREFIX}9' not in flags[(part, colour)]
    receipt_of(db, 'stock_sticker', stock, 'clear', {'flag_id': 'f'})
    _, flags = set_scoring._stock_rows(db, '', ())
    assert not any(name.startswith(set_scoring.CONFIRMED_PREFIX) for name in flags[(part, colour)])


def test_undoing_a_pull_puts_back_the_newest_earlier_pull_that_was_not_undone(coll):
    db = coll.db

    def pull(plan, at, **more):
        return receipt_of(db, 'sync', f'sync:{plan}', 'receipt', dict(source='brickset', plan=plan, counts={'copies': 1}, guards={}, stock=[], wishes=[],
                                                                      copies=[], marks_only=True, **more), at=at)
    pull('p0', '2026-10-01T10:00:00Z')
    pull('p1', '2026-10-02T10:00:00Z')
    skipped = pull('p2', '2026-10-03T10:00:00Z')
    latest = pull('p3', '2026-10-04T10:00:00Z')
    undone(db, skipped)
    sync._put(db, 'brickset', 'last_pull', dict(at='2026-10-04T10:00:00Z', plan='p3', counts={'copies': 1}))
    db.commit()
    undo.undo_event(db, latest)
    assert sync._setting(db, 'brickset', 'last_pull') == dict(at='2026-10-02T10:00:00Z', plan='p1', counts={'copies': 1})


def test_the_sync_log_and_the_last_import_read_what_is_not_undone(coll):
    db = coll.db
    live = receipt_of(db, 'sync', 'sync:a', 'receipt', {'source': 'brickset', 'plan': 'a', 'counts': {'copies': 1}})
    dead = receipt_of(db, 'sync', 'sync:b', 'receipt', {'source': 'brickset', 'plan': 'b', 'counts': {'copies': 1}}, undo_it=True)
    states = {row['id']: row['state'] for row in sync_views._log(db)}
    assert (states[live], states[dead]) == ('Done', 'Undone')

    assert sync_views._last_import(db) == 'Never'
    receipt_of(db, 'import', 'x', 'receipt', {'source': 'tracker', 'origin': {}}, undo_it=True, at='2026-10-10T08:00:00Z')
    assert sync_views._last_import(db) == 'Never'
    receipt_of(db, 'import', 'y', 'receipt', {'source': 'tracker', 'origin': {}}, at='2026-10-11T09:30:00Z')
    assert sync_views._last_import(db) == sync_views.stamp('2026-10-11T09:30:00Z')


def test_the_last_import_follows_the_finished_import_pages_events_that_are_not_undone(coll):
    from brickwork.core import import_page
    db = coll.db
    root = import_page._work_root(db)
    work = root / ('ab' * 16)
    work.mkdir(parents=True)
    dead = receipt_of(db, 'import', 'p:dead', 'receipt', {'source': 'tracker', 'origin': {}}, undo_it=True, at='2026-10-10T08:00:00Z')
    receipt_of(db, 'add', 'batch-live', 'receipt', {'batch': 'batch-live'}, at='2026-10-12T07:15:00Z')
    receipt_of(db, 'add', 'batch-dead', 'receipt', {'batch': 'batch-dead'}, undo_it=True, at='2026-10-13T07:15:00Z')

    def finish(**meta):
        (work / 'meta.json').write_text(json.dumps(dict(stage='done', **meta)), encoding='utf-8')
        return sync_views._last_import(db)
    assert finish(event_id=dead, batches=['batch-dead']) == 'Never'
    assert finish(event_id=dead, batches=['batch-dead', 'batch-live']) == sync_views.stamp('2026-10-12T07:15:00Z')
    live_import = receipt_of(db, 'import', 'p:live', 'receipt', {'source': 'tracker', 'origin': {}}, at='2026-10-09T06:00:00Z')
    assert finish(event_id=live_import, batches=[]) == sync_views.stamp('2026-10-09T06:00:00Z')


def test_a_bricklink_run_is_undone_only_when_every_one_of_its_events_is(coll):
    db = coll.db

    def order(undo_it):
        return receipt_of(db, 'order', 'o', 'receipt', {'order': 1}, undo_it=undo_it)

    def run(events, at):
        return receipt_of(db, 'sync', 'bricklink', 'run', {'events': events}, at=at)
    live_only = run([order(False)], '2026-10-01T10:00:00Z')
    half = run([order(True), order(False)], '2026-10-02T10:00:00Z')
    both = run([order(True), order(True)], '2026-10-03T10:00:00Z')
    none = run([], '2026-10-04T10:00:00Z')
    expected = {none: 'Nothing changed', both: 'Undone', half: 'Done', live_only: 'Done'}
    assert {row['id']: row['state'] for row in sync_bricklink._runs(db)} == expected
    assert {row['id']: row['state'] for row in sync_views._log(db)} == expected
    assert sync_views._last_bricklink_sync(db) == sync_views.stamp('2026-10-02T10:00:00Z')
