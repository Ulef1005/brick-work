"""P108 #1060: pins the sentences of `brickowl_lots.settle` and the preview of `brickowl_lots.plan` before they are split into helpers."""
import pytest

from brickwork.core import errors
from brickwork.core.sync import brickowl_lots
from tests.app4 import Coll
from tests.test_sync_brickowl_lots_522 import db, pair, part_lot, remote  # noqa: F401


class Client:
    """A Brick Owl client with a collection reply and a colour list, counting the colour list reads."""

    def __init__(self, lots, colours):
        self.collection_reply = lots
        self.colours = colours
        self.colour_reads = 0

    def color_list(self):
        self.colour_reads += 1
        return self.colours


def entry(kind, boid, *, colour=None, key=None):
    key = key or f'{kind}:{boid}'
    options = [dict(id='skip', label='Skip', note=''), dict(id='typed', label='Set number here', note='')]
    return dict(key=key, kind=kind, boid=boid, lot_ids=['1'], item_id=None, color_id=colour, remote=1, here=0, options=options, default='skip')


def with_item(row, item_id):
    row['options'] = row['options'] + [dict(id=f'place:{item_id}', label='Place', note='')]
    return row


def settle_one(db, row, choice, typed=None):
    form = {'lotpick:' + row['key']: choice}
    if typed is not None:
        form['lottyped:' + row['key']] = typed
    refused = []
    out = brickowl_lots.settle(db, dict(unmatched=[row]), form, refused)
    return out, [problem for _, problem in refused]


def test_settle_says_why_a_typed_number_or_a_placed_item_does_not_fit_each_kind_of_lot(db):
    c = Coll(db)
    part = c.local('part', 'Syn pin part', born_key='syn-pin-part')
    figure = c.local('minifigure', 'Syn pin figure', born_key='syn-pin-fig')
    sets = c.local('set', 'Syn pin set', born_key='synpinset-1')
    gear = c.local('gear', 'Syn pin gear', born_key='syn-pin-gear')
    c.local('part', 'Syn pin twin one', born_key='syn-pin-twin')
    c.local('gear', 'Syn pin twin two', born_key='syn-pin-twin')
    for kind, boid, colour in (('part', '3001-55', 5), ('figure', '771', None), ('build', '500-1', None)):
        row = entry(kind, boid, colour=colour)
        assert settle_one(db, row, 'skip') == ({}, [])
        assert settle_one(db, row, 'typed', '  ') == ({}, ['Type a number'])
        assert settle_one(db, row, 'typed', 'syn-pin-none') == ({}, ['Number syn-pin-none names no item here'])
        assert settle_one(db, row, 'typed', 'syn-pin-twin') == ({}, ['Number syn-pin-twin names several items here'])
        assert settle_one(db, row, 'bogus') == ({}, [])
    part_row = entry('part', '3001-55', colour=5)
    assert settle_one(db, part_row, 'typed', 'synpinset') == ({}, ['Number synpinset names no item here'])      # no '-1' retry for a part
    assert settle_one(db, part_row, 'typed', 'syn-pin-part') == ({part_row['key']: f'place:{part}'}, [])
    assert settle_one(db, with_item(part_row, sets), f'place:{sets}') == ({}, ['This item does not fit the lot'])
    assert settle_one(db, with_item(part_row, figure), f'place:{figure}') == ({}, ['This item does not fit the lot'])
    no_colour = entry('part', '3001', colour=None)
    assert settle_one(db, with_item(no_colour, part), f'place:{part}') == ({}, ['This item does not fit the lot'])
    figure_row = entry('figure', '771')
    assert settle_one(db, figure_row, 'typed', 'synpinset') == ({}, ['This item does not fit the lot'])      # found with '-1': a set
    assert settle_one(db, with_item(figure_row, sets), f'place:{sets}') == ({}, ['This item does not fit the lot'])
    assert settle_one(db, with_item(figure_row, gear), f'place:{gear}') == ({}, ['This item does not fit the lot'])
    assert settle_one(db, figure_row, 'typed', 'syn-pin-fig') == ({figure_row['key']: f'place:{figure}'}, [])
    build_row = entry('build', '500-1')
    assert settle_one(db, with_item(build_row, sets), f'place:{sets}') == ({}, ['This item does not fit the lot'])
    assert settle_one(db, with_item(build_row, part), f'place:{part}') == ({}, ['A part needs a colour: add it by hand'])
    assert settle_one(db, with_item(build_row, gear), f'place:{gear}') == ({build_row['key']: f'place:{gear}'}, [])
    with pytest.raises(errors.ValidationFailed, match='Type a number'):
        brickowl_lots.settle(db, dict(unmatched=[build_row]), {'lotpick:' + build_row['key']: 'typed'})


def test_plan_reads_the_colour_list_once_for_two_groups_and_a_reply_that_is_no_dict_is_unread(db, remote):
    lots = [part_lot('2', '3001-55', 3), part_lot('3', '3001-56', 2)]
    client = Client(lots, {'55': {'name': 'Red', 'bl_ids': [5]}, '56': {'name': 'White', 'bl_ids': [1]}})
    plan = brickowl_lots.plan(db, client=client, wishlist_in=False)
    assert client.colour_reads == 1 and plan['reads'] == 1 and plan['stopped'] is False and plan['colours_stop'] is None
    assert plan['unmatched'] == [] and sorted((r['remote'], r['here'], r['state']) for r in plan['rows']) == [(2, 0, 'add'), (3, 0, 'add')]
    assert [r['color_name'] for r in plan['rows']] == ['Red', 'White']
    client = Client(lots, ['not a dict'])
    plan = brickowl_lots.plan(db, client=client, wishlist_in=False)
    assert client.colour_reads == 1 and plan['reads'] == 1 and plan['colours_stop'] is None and plan['rows'] == []
    assert [e['reason'] for e in plan['unmatched']] == [brickowl_lots.NOTE_COLOURS_UNREAD] * 2
    assert [[o['id'] for o in e['options']] for e in plan['unmatched']] == [['skip'], ['skip']]
