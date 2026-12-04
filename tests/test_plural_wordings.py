"""P134 #1000: the count-and-noun wordings of the sync log, the BrickLink summaries, the made-copy sentence and the lot detection line, at counts 0, 1 and 2."""
from contextlib import closing
import json

import pytest

from brickwork.core.connect import connect
from brickwork.web import views  # noqa: F401 — load the web routes first: views and sync_views import each other
from tests.api2 import app4, coll, pair, world  # noqa: F401


def _insert(db, entity, field, value):
    db.execute("INSERT INTO main.event(entity_kind, entity_id, field, new_value, at, via) VALUES('sync', ?, ?, ?, '2026-12-03T00:00:00Z', 'app')",
               (entity, field, json.dumps(value)))
    return db.execute('SELECT max(id) FROM main.event').fetchone()[0]


def _what(db, entity, field, value):
    from brickwork.web.sync_views import _log
    event_id = _insert(db, entity, field, value)
    return next(r for r in _log(db, limit=50) if r['id'] == event_id)['what']


RECEIPT = [
    ('copies', 'Nothing new', '1 copy added', '2 copies added'),
    ('removed', 'Nothing new', '1 copy removed', '2 copies removed'),
    ('wishes_added', 'Nothing new', '1 wish added', '2 wishes added'),
]


@pytest.mark.parametrize('key,zero,one,two', RECEIPT)
def test_receipt_wording_at_counts_0_1_2(pair, world, key, zero, one, two):
    with closing(connect(pair)) as db:
        for n, want in ((0, zero), (1, one), (2, two)):
            assert _what(db, 'rebrickable', 'receipt', dict(source='rebrickable', counts={key: n})) == want


def test_receipt_list_names_and_marked_rows_at_counts_0_1_2(pair, world):
    with closing(connect(pair)) as db:
        for n, want in ((0, 'Nothing new'), (1, '1 list name changed'), (2, '2 list names changed')):
            lists = dict(renamed=[dict(a=[i], b=[i + 100]) for i in range(n)])
            assert _what(db, 'rebrickable', 'receipt', dict(source='rebrickable', counts={}, lists=lists)) == want
        for n, want in ((0, 'Nothing new'), (1, 'Last synced from recorded on 1 row'), (2, 'Last synced from recorded on 2 rows')):
            assert _what(db, 'rebrickable', 'receipt', dict(source='rebrickable', counts={}, marked=n)) == want


def test_lost_parts_wording_at_counts_0_1_2(pair, world):
    with closing(connect(pair)) as db:
        for parts, sets, want in ((0, 0, 'Nothing new'), (1, 1, 'Lost Parts: 1 part marked on 1 set'), (2, 2, 'Lost Parts: 2 parts marked on 2 sets'),
                                  (1, 2, 'Lost Parts: 1 part marked on 2 sets'), (2, 1, 'Lost Parts: 2 parts marked on 1 set')):
            counts = dict(lost_added=parts, lost_sets=sets)
            assert _what(db, 'rebrickable', 'receipt', dict(source='rebrickable', counts=counts)) == want


def test_parts_and_brick_owl_receipt_wording_at_counts_0_1_2(pair, world):
    with closing(connect(pair)) as db:
        for n, p, r in ((0, '0 loose pieces', '0 part list rows'), (1, '1 loose piece', '1 part list row'), (2, '2 loose pieces', '2 part list rows')):
            assert _what(db, 'rebrickable', 'parts_receipt', dict(counts=dict(pieces=n, rows=n))) == f'{p} added from {r}'
        for n, p, r in ((0, '0 loose pieces', '0 Brick Owl lots'), (1, '1 loose piece', '1 Brick Owl lot'), (2, '2 loose pieces', '2 Brick Owl lots')):
            assert _what(db, 'brickowl', 'brickowl_lots_receipt', dict(counts=dict(pieces=n, lots=n))) == f'{p} added from {r}'


FIELDS = [
    ('notes', '1 note read from Brickset', '2 notes read from Brickset'),
    ('ratings', '1 rating read from Brickset', '2 ratings read from Brickset'),
    ('priorities', '1 priority read from Brickset', '2 priorities read from Brickset'),
    ('flags', '1 flag tag read from Brickset', '2 flag tags read from Brickset'),
    ('conditions', '1 condition changed', '2 conditions changed'),
    ('stock_added', '1 loose minifigure added', '2 loose minifigures added'),
    ('wishes_added', '1 minifigure wish added', '2 minifigure wishes added'),
    ('wishes_archived', '1 minifigure wish removed', '2 minifigure wishes removed'),
]


@pytest.mark.parametrize('key,one,two', FIELDS)
def test_fields_receipt_wording_at_counts_0_1_2(pair, world, key, one, two):
    with closing(connect(pair)) as db:
        for n, want in ((0, 'Nothing new'), (1, one), (2, two)):
            assert _what(db, 'brickset', 'fields_receipt', dict(counts={key: n})) == want


def test_send_wording_at_counts_0_1_2(pair, world):
    with closing(connect(pair)) as db:
        for n, want in ((0, '0 changes sent'), (1, '1 change sent'), (2, '2 changes sent')):
            assert _what(db, 'brickset', 'send', dict(counts=dict(sent=n))) == want
        assert _what(db, 'brickset', 'send', dict(kind='lost_parts', counts=dict(sent=1))) == 'Lost Parts: 1 change sent'


def test_waiting_tag_at_counts_1_2():
    from brickwork.web.sync_views import _state_tag
    assert _state_tag(dict(waiting=1), True)['text'] == '1 change waiting'
    assert _state_tag(dict(waiting=2), True)['text'] == '2 changes waiting'


def _lot(status, action, label='L', here=1, remote=2):
    return dict(status=status, action=action, label=label, here=here, remote=remote)


def test_result_summary_wording_at_counts_0_1_2():
    from brickwork.web.sync_bricklink_steps import _result_summary as s
    assert s([], 0, [], True) == 'No orders were pulled in this run.'
    assert s([1], 1, [], True) == '1 order pulled into Orders (1 lot) · 1 order could not be imported.'
    assert s([2], 2, [], True) == '1 order pulled into Orders (2 lots) · 2 orders could not be imported.'     # the lots word follows the list, not the count
    assert s([1, 2], 0, [], True) == '2 orders pulled into Orders (1 and 2 lots).'
    assert s([1, 1], 0, [], True) == '2 orders pulled into Orders (1 and 1 lots).'
    assert s([3, 4, 5], 0, [], True) == '3 orders pulled into Orders (3, 4 and 5 lots).'
    one = [_lot('done', 'add')]
    two = [_lot('done', 'add'), _lot('done', 'add')]
    assert s([], 0, one, False) == '1 lot of loose stock added: L, 2 pieces.'
    assert s([], 0, two, False) == '2 lots of loose stock added: L, 2 pieces · L, 2 pieces.'
    assert s([], 0, [_lot('done', 'take')], False) == '1 lot of loose stock updated: L, 1 to 2 pieces.'
    assert s([], 0, [_lot('done', 'remove')] * 2, False) == '2 lots of loose stock removed: L · L.'
    assert s([], 0, [_lot('failed', 'add')], False) == '1 lot could not be changed.'
    assert s([], 0, [_lot('failed', 'add')] * 2, False) == '2 lots could not be changed.'
    assert s([], 0, [], False) == 'Nothing was changed in this run.'


def test_bricklink_run_what_at_counts_1_2():
    from brickwork.web.sync_bricklink import _run_what
    assert _run_what((0, 0, False)) == 'Nothing changed'
    assert _run_what((1, 0, False)) == '1 order pulled'
    assert _run_what((2, 0, True)) == '2 orders pulled · stock updated'
    assert _run_what((0, 0, True)) == 'Stock updated'


def test_made_copy_message_at_counts_1_2():
    from brickwork.web.views import _made_copy_message
    base = dict(pieces=1, figures=0, missing_parts=0)
    assert _made_copy_message(base) == 'Made a copy · 1 piece moved out of loose stock'
    assert _made_copy_message(dict(base, pieces=2, figures=1)) == 'Made a copy · 2 pieces and 1 figure moved out of loose stock'
    assert _made_copy_message(dict(base, figures=2, missing_figures=1, damaged_parts=2)) == \
        'Made a copy · 1 piece and 2 figures moved out of loose stock · incomplete: 1 figure missing, 2 pieces damaged'
    assert _made_copy_message(dict(base, missing_figures=2, damaged_parts=1)) == \
        'Made a copy · 1 piece moved out of loose stock · incomplete: 2 figures missing, 1 piece damaged'


def test_candidate_sets_line_at_counts_0_1_2():
    from brickwork.web.lot_detect import counts_line
    for total, want in ((0, '0 candidate sets'), (1, '1 candidate set'), (2, '2 candidate sets')):
        assert counts_line(dict(total=total, input=dict(ignored_common_lines=0)), True) == want
    assert counts_line(dict(total=1, input=dict(ignored_common_lines=1)), True) == "1 candidate set · 1 of the lot's parts was too common to count"
    assert counts_line(dict(total=1, input=dict(ignored_common_lines=2)), True) == "1 candidate set · 2 of the lot's parts were too common to count"
