"""The Unresolved `colour` reason and `change_stock_colour` (issue #1659, part A). Invented fixture data only."""
import json

import pytest

from brickwork.core import errors, identity_admin, undo
from tests.app4 import app4, client, coll, pair, world  # noqa: F401


def _part_colours(db, item_id):
    """Return `(known, unknown)`: a catalogue-known colour id for `item_id` and a colour choice it is not known in."""
    known_list = identity_admin.colours_for_parts(db, [item_id])[item_id]
    known_ids = {c['color_id'] for c in known_list}
    unknown = next(c['color_id'] for c in identity_admin.colour_choices(db) if c['color_id'] not in known_ids and c['color_id'] != 1)
    return known_list[0]['color_id'], unknown


def test_unresolved_lists_unknown_pair_and_unknown_colour(coll):
    db = coll.db
    brick = coll.item('parts', '3001')
    plate = coll.item('parts', '3023')
    known, unknown = _part_colours(db, brick)

    s_known = coll.add_stock('part', brick, colour=known, quantity=3, condition='used')
    s_unknown = coll.add_stock('part', brick, colour=unknown, quantity=2, condition='used')
    s_unset = coll.add_stock('part', brick, colour=identity_admin.UNKNOWN_COLOUR, quantity=1, condition='new')
    s_plate = coll.add_stock('part', plate, colour=identity_admin.UNKNOWN_COLOUR, quantity=1, condition='used')

    assert identity_admin.reason_counts(db)['colour'] == 2
    by_item = {row['item_id']: row for row in identity_admin.unresolved(db)}
    assert set(by_item) == {brick, plate}

    brick_entry = by_item[brick]
    assert 'colour' in brick_entry['reasons']
    assert 'colour' in brick_entry['facets']
    brick_rows = {r['id']: r for r in brick_entry['stock_rows']}
    assert set(brick_rows) == {s_unknown, s_unset}
    assert s_known not in brick_rows
    assert brick_rows[s_unset]['colour']['name'] == '[Unknown]'
    assert known in [s['color_id'] for s in brick_rows[s_unknown]['suggestions']]
    assert unknown not in [s['color_id'] for s in brick_rows[s_unknown]['suggestions']]
    assert identity_admin.UNKNOWN_COLOUR not in [s['color_id'] for s in brick_rows[s_unset]['suggestions']]

    plate_rows = {r['id']: r for r in by_item[plate]['stock_rows']}
    assert set(plate_rows) == {s_plate}


def test_change_stock_colour_to_suggested(coll):
    db = coll.db
    brick = coll.item('parts', '3001')
    suggested, unknown = _part_colours(db, brick)
    sid = coll.add_stock('part', brick, colour=unknown, quantity=4, condition='used')

    result = identity_admin.change_stock_colour(db, sid, suggested)
    assert result['item_id'] == brick
    assert result['merged_into'] is None

    row = db.execute('SELECT color_id, quantity, archived_at FROM main.stock WHERE id=?', (sid,)).fetchone()
    assert tuple(row) == (suggested, 4, None)
    assert identity_admin.reason_counts(db)['colour'] == 0
    assert identity_admin.unresolved(db) == []

    events = db.execute("SELECT id, entity_kind, entity_id, field, old_value, new_value FROM main.event WHERE entity_kind='item' AND field='colour'").fetchall()
    assert len(events) == 1
    assert events[0]['id'] == result['event_id']
    assert events[0]['entity_id'] == str(brick)
    assert events[0]['old_value'] == str(unknown)
    payload = json.loads(events[0]['new_value'])
    assert (payload['stock'], payload['colour'], payload['merged_into']) == (sid, suggested, None)


def test_change_stock_colour_to_picked(coll):
    db = coll.db
    brick = coll.item('parts', '3001')
    _, picked = _part_colours(db, brick)
    choices = [c['color_id'] for c in identity_admin.colour_choices(db)]
    assert identity_admin.UNKNOWN_COLOUR not in choices
    assert picked in choices
    sid = coll.add_stock('part', brick, colour=identity_admin.UNKNOWN_COLOUR, quantity=2, condition='used')

    result = identity_admin.change_stock_colour(db, sid, picked)
    assert result['item_id'] == brick
    assert result['merged_into'] is None
    assert db.execute('SELECT color_id, quantity, archived_at FROM main.stock WHERE id=?', (sid,)).fetchone()[:] == (picked, 2, None)
    assert db.execute("SELECT count(*) FROM main.event WHERE entity_kind='item' AND entity_id=? AND field='colour'", (str(brick),)).fetchone()[0] == 1


def test_change_stock_colour_merges_live_twin(coll):
    db = coll.db
    brick = coll.item('parts', '3001')
    known, unknown = _part_colours(db, brick)
    shelf = coll.storage('Shelf A')
    bag = coll.lot('Bag', storage_id=shelf)
    survivor = coll.add_stock('part', brick, colour=known, quantity=3, condition='used', storage=shelf, lot=bag, missing=1, damaged=None)
    loser = coll.add_stock('part', brick, colour=unknown, quantity=2, condition='used', storage=shelf, lot=bag, missing=None, damaged=2)

    result = identity_admin.change_stock_colour(db, loser, known)
    assert result['merged_into'] == survivor
    assert db.execute('SELECT color_id, quantity, missing, damaged, archived_at FROM main.stock WHERE id=?', (survivor,)).fetchone()[:] == (known, 5, 1, 2, None)
    loser_row = db.execute('SELECT quantity, archived_at FROM main.stock WHERE id=?', (loser,)).fetchone()
    assert loser_row['quantity'] == 2
    assert loser_row['archived_at'] is not None
    payload = json.loads(db.execute('SELECT new_value FROM main.event WHERE id=?', (result['event_id'],)).fetchone()[0])
    assert payload['merged_into'] == survivor
    assert identity_admin.reason_counts(db)['colour'] == 0


def test_undo_change_stock_colour_and_merge(coll):
    db = coll.db
    brick = coll.item('parts', '3001')
    known, unknown = _part_colours(db, brick)
    shelf = coll.storage('Shelf A')
    bag = coll.lot('Bag', storage_id=shelf)
    survivor = coll.add_stock('part', brick, colour=known, quantity=3, condition='used', storage=shelf, lot=bag, missing=1, damaged=None)
    loser = coll.add_stock('part', brick, colour=unknown, quantity=2, condition='used', storage=shelf, lot=bag, missing=None, damaged=2)

    merged = identity_admin.change_stock_colour(db, loser, known)
    undo.undo_event(db, merged['event_id'])
    assert db.execute('SELECT color_id, quantity, missing, damaged, archived_at FROM main.stock WHERE id=?', (survivor,)).fetchone()[:] == (known, 3, 1, None, None)
    assert db.execute('SELECT color_id, quantity, missing, damaged, archived_at FROM main.stock WHERE id=?', (loser,)).fetchone()[:] == (unknown, 2, None, 2, None)
    assert identity_admin.reason_counts(db)['colour'] == 1
    assert undo.undo_event(db, merged['event_id'])['already_undone'] is True

    moved = identity_admin.change_stock_colour(db, loser, known)
    undo.undo_event(db, moved['event_id'])
    # Undo the single-row case on a fresh row without a twin.
    solo = coll.add_stock('part', brick, colour=unknown, quantity=1, condition='new')
    solo_move = identity_admin.change_stock_colour(db, solo, known)
    undo.undo_event(db, solo_move['event_id'])
    assert db.execute('SELECT color_id, quantity, archived_at FROM main.stock WHERE id=?', (solo,)).fetchone()[:] == (unknown, 1, None)
    assert solo in {r['id'] for e in identity_admin.unresolved(db) for r in e['stock_rows']}
    assert undo.undo_event(db, solo_move['event_id'])['already_undone'] is True
    assert merged['event_id'] != moved['event_id']


def test_change_stock_colour_refusals(coll):
    db = coll.db
    brick = coll.item('parts', '3001')
    known, unknown = _part_colours(db, brick)
    sid = coll.add_stock('part', brick, colour=unknown, quantity=2, condition='used')

    with pytest.raises(errors.ValidationFailed):
        identity_admin.change_stock_colour(db, sid, identity_admin.UNKNOWN_COLOUR)
    with pytest.raises(errors.Conflict):
        identity_admin.change_stock_colour(db, sid, unknown)
    with pytest.raises(errors.ValidationFailed):
        identity_admin.change_stock_colour(db, sid, 999999)
    with pytest.raises(errors.Conflict):
        identity_admin.change_stock_colour(db, 'no-such-row', known)
    assert db.execute("SELECT count(*) FROM main.event WHERE entity_kind='item' AND field='colour'").fetchone()[0] == 0


def test_the_unresolved_page_offers_the_colour_chip_and_its_actions(coll, client, world):
    _, unknown = _part_colours(coll.db, world.brick)
    coll.add_stock('part', world.brick, colour=unknown, quantity=2, condition='used')
    response = client.get('/manage/unresolved')
    assert response.status_code == 200
    assert b'Colour not known for this part' in response.data
    assert b'Change to' in response.data
    assert b'Other colour' in response.data
    assert b'Another colour' not in response.data


def test_posting_change_colour_moves_the_row_and_the_page_names_it(coll, client, world):
    from tests.app4 import csrf
    known, unknown = _part_colours(coll.db, world.brick)
    sid = coll.add_stock('part', world.brick, colour=unknown, quantity=2, condition='used')
    response = client.post('/manage/unresolved', data={'csrf_token': csrf(client), 'action': 'change_colour', 'item': str(world.brick),
                                                       'stock': sid, 'colour': str(known)})
    assert response.status_code in (200, 302)
    assert coll.db.execute('SELECT color_id FROM main.stock WHERE id=?', (sid,)).fetchone()[0] == known


def test_a_merged_row_keeps_the_new_colour_so_a_restore_finds_its_twin(coll):
    db = coll.db
    brick = coll.item('parts', '3001')
    known, unknown = _part_colours(db, brick)
    twin = coll.add_stock('part', brick, colour=known, quantity=3, condition='used')
    moved = coll.add_stock('part', brick, colour=unknown, quantity=2, condition='used')
    identity_admin.change_stock_colour(db, moved, known)
    row = db.execute('SELECT color_id, archived_at FROM main.stock WHERE id=?', (moved,)).fetchone()
    assert row['color_id'] == known and row['archived_at'] is not None
    assert db.execute('SELECT quantity FROM main.stock WHERE id=?', (twin,)).fetchone()[0] == 5


def test_no_color_is_refused_like_unknown(coll):
    brick = coll.item('parts', '3001')
    _, unknown = _part_colours(coll.db, brick)
    sid = coll.add_stock('part', brick, colour=unknown, quantity=1, condition='used')
    with pytest.raises(errors.ValidationFailed):
        identity_admin.change_stock_colour(coll.db, sid, 1)


def test_a_row_that_left_the_list_is_refused(coll):
    brick = coll.item('parts', '3001')
    known, _ = _part_colours(coll.db, brick)
    sid = coll.add_stock('part', brick, colour=known, quantity=1, condition='used')
    with pytest.raises(errors.Conflict):
        identity_admin.change_stock_colour(coll.db, sid, _other(coll.db, brick, known))


def _other(db, item_id, avoid):
    return next(c['color_id'] for c in identity_admin.colour_choices(db) if c['color_id'] not in (1, 2, avoid))
