"""Add lot selection, merging duplicate rules and clone_of (issues #1666, #1667)."""
import sqlite3

import pytest

from brickwork.core import add
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401 (fixtures)


@pytest.fixture
def csrf(client):
    assert client.get('/manage/add').status_code == 200
    with client.session_transaction() as session:
        return session['bw_add_csrf']


def review(client, csrf, text='3001 x1', **data):
    return client.post('/manage/add/review', json=dict(csrf_token=csrf, type=data.pop('type', 'part'), where=data.pop('where', 'loose'),
                                                        mode=data.pop('mode', 'paste'), text=text, **data))


def confirm_items(client, csrf, proposal, items):
    return client.post('/manage/add/confirm', json=dict(csrf_token=csrf, token=proposal['token'], items=items))


def undo(client, csrf, batch):
    return client.post('/manage/add/undo', json=dict(csrf_token=csrf, batch=batch))


def counts(read):
    with read() as db:
        return {t: db.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in ('item', 'copy', 'stock', 'wish', 'event', 'job')}


def test_lots_lists_open_lots_ordered(world, coll, read):
    zeta = coll.lot('Zeta')
    alpha = coll.lot('Alpha')
    gone = coll.lot('Archived')
    coll.db.execute("UPDATE lot SET archived_at='2026-01-01T00:00:00Z' WHERE id=?", (gone,))
    coll.db.commit()
    with read() as db:
        found = add.lots(db)
    ids = [r['id'] for r in found]
    assert alpha in ids and zeta in ids and gone not in ids
    assert all(set(r) == {'id', 'name'} for r in found)
    assert ids.index(alpha) < ids.index(zeta)


def test_loose_part_and_minifigure_save_into_lot_and_undo(world, client, csrf, coll, read):
    lot_id = coll.lot('Sort tray')
    part_proposal = review(client, csrf, '3001 x4', type='part', where='loose').json
    part_res = confirm_items(client, csrf, part_proposal,
                             [{**part_proposal['items'][0], 'color_id': world.white, 'condition': 'used', 'lot_id': lot_id}])
    assert part_res.status_code == 200
    part_stock = part_res.json['receipts'][0]['stock']
    with read() as db:
        row = db.execute('SELECT kind, quantity, lot_id, archived_at FROM stock WHERE id=?', (part_stock,)).fetchone()
        assert row[:] == ('part', 4, lot_id, None)
    assert undo(client, csrf, part_res.json['batch']).status_code == 200
    with read() as db:
        assert db.execute('SELECT archived_at IS NOT NULL FROM stock WHERE id=?', (part_stock,)).fetchone()[0] == 1

    fig_proposal = review(client, csrf, 'fig-000004', type='minifigure', where='loose').json
    fig_res = confirm_items(client, csrf, fig_proposal,
                            [{**fig_proposal['items'][0], 'condition': 'used', 'lot_id': lot_id, 'decision': 'another'}])
    assert fig_res.status_code == 200
    fig_stock = fig_res.json['receipts'][0]['stock']
    with read() as db:
        row = db.execute('SELECT kind, quantity, lot_id, archived_at FROM stock WHERE id=?', (fig_stock,)).fetchone()
        assert row[:] == ('minifigure', 1, lot_id, None)
    assert undo(client, csrf, fig_res.json['batch']).status_code == 200
    with read() as db:
        assert db.execute('SELECT archived_at IS NOT NULL FROM stock WHERE id=?', (fig_stock,)).fetchone()[0] == 1


def test_clone_of_adds_two_colours_with_own_quantities(world, client, csrf, coll, read):
    lot_id = coll.lot('Colours')
    proposal = review(client, csrf, '3001 x4', type='part', where='loose').json
    edits = [
        {**proposal['items'][0], 'color_id': world.red, 'quantity': 4, 'condition': 'used', 'lot_id': lot_id, 'decision': 'another'},
        {'clone_of': 0, 'color_id': world.white, 'quantity': 7, 'condition': 'new', 'lot_id': lot_id, 'where': 'loose'},
    ]
    result = confirm_items(client, csrf, proposal, edits)
    assert result.status_code == 200
    first, second = result.json['receipts'][0]['stock'], result.json['receipts'][1]['stock']
    assert first != second
    with read() as db:
        rows = {r['color_id']: (r['quantity'], r['lot_id']) for r in db.execute('SELECT color_id, quantity, lot_id FROM stock WHERE id IN (?, ?)', (first, second))}
        assert rows == {world.red: (4, lot_id), world.white: (7, lot_id)}


def test_clone_with_same_full_key_merges_without_decision(world, client, csrf, coll, read):
    lot_id = coll.lot('Merge tray')
    proposal = review(client, csrf, '3001 x3', type='part', where='loose').json
    edits = [
        {**proposal['items'][0], 'where': 'owned', 'color_id': world.white, 'quantity': 3, 'condition': 'used', 'lot_id': lot_id, 'decision': ''},
        {'clone_of': 0, 'where': 'loose', 'color_id': world.white, 'quantity': 5, 'condition': 'used', 'lot_id': lot_id, 'decision': ''},
    ]
    result = confirm_items(client, csrf, proposal, edits)
    assert result.status_code == 200
    first, second = result.json['receipts'][0]['stock'], result.json['receipts'][1]['stock']
    assert first == second
    with read() as db:
        rows = db.execute('SELECT quantity FROM stock WHERE archived_at IS NULL AND item_id=? AND color_id=?', (world.brick, world.white)).fetchall()
        assert [r[0] for r in rows] == [8]


def test_same_item_colour_different_condition_saves_without_decision(world, client, csrf, coll, read):
    lot_id = coll.lot('Condition tray')
    proposal = review(client, csrf, '3001 x2', type='part', where='loose').json
    edits = [
        {**proposal['items'][0], 'color_id': world.white, 'quantity': 2, 'condition': 'used', 'lot_id': lot_id, 'decision': ''},
        {'clone_of': 0, 'color_id': world.white, 'quantity': 6, 'condition': 'new', 'lot_id': lot_id, 'where': 'loose', 'decision': ''},
    ]
    result = confirm_items(client, csrf, proposal, edits)
    assert result.status_code == 200
    first, second = result.json['receipts'][0]['stock'], result.json['receipts'][1]['stock']
    assert first != second
    with read() as db:
        rows = {r['condition']: r['quantity'] for r in db.execute('SELECT condition, quantity FROM stock WHERE archived_at IS NULL AND item_id=? AND color_id=?', (world.brick, world.white))}
        assert rows == {'used': 2, 'new': 6}


def test_owned_part_and_set_duplicate_errors(world, client, csrf):
    part_proposal = review(client, csrf, '3001 x1', type='part', where='loose').json
    part_res = confirm_items(client, csrf, part_proposal,
                             [{**part_proposal['items'][0], 'color_id': world.red, 'condition': 'used', 'decision': ''}])
    assert part_res.status_code == 400
    assert part_res.json['error'] == 'Already owned or wished · choose add to what you have or skip'

    set_proposal = review(client, csrf, '1000-1', type='set', where='owned').json
    set_res = confirm_items(client, csrf, set_proposal, [{**set_proposal['items'][0], 'decision': ''}])
    assert set_res.status_code == 400
    assert set_res.json['error'] == 'Already owned or wished · choose add another copy or skip'


def test_clone_of_rejects_set_and_bad_indexes_and_writes_nothing(world, client, csrf, read):
    before = counts(read)
    set_proposal = review(client, csrf, '1000-1', type='set', where='owned').json
    bad_set = [{**set_proposal['items'][0], 'decision': 'another'},
               {'clone_of': 0, 'where': 'owned', 'condition': 'used', 'quantity': 1, 'decision': 'another'}]
    res = confirm_items(client, csrf, set_proposal, bad_set)
    assert res.status_code == 400 and res.json['error'] == 'Review the items before adding'

    part_proposal = review(client, csrf, '3001 x1', type='part', where='loose').json
    base_edit = {**part_proposal['items'][0], 'color_id': world.white, 'condition': 'used'}
    for bad in (-1, 1, True, '0', None):
        res = confirm_items(client, csrf, part_proposal,
                            [base_edit, {'clone_of': bad, 'color_id': world.white, 'condition': 'used', 'quantity': 1, 'where': 'loose'}])
        assert res.status_code == 400 and res.json['error'] == 'Review the items before adding'

    too_many = [base_edit] + [{'clone_of': 0, 'color_id': world.white, 'condition': 'used', 'quantity': 1, 'where': 'loose'} for _ in range(101)]
    res = confirm_items(client, csrf, part_proposal, too_many)
    assert res.status_code == 400 and res.json['error'] == 'Review the items before adding'

    no_colour = confirm_items(client, csrf, part_proposal,
                              [base_edit, {'clone_of': 0, 'color_id': None, 'condition': 'used', 'quantity': 1, 'where': 'loose'}])
    assert no_colour.status_code == 400 and no_colour.json['error'] == 'Choose a colour for each part'

    tampered = confirm_items(client, csrf, part_proposal,
                             [{**base_edit, 'color_id': world.red, '_merge_ok': True, 'item_id': world.plate, 'kind': 'set', 'decision': ''}])
    assert tampered.status_code == 400 and tampered.json['error'] == 'Already owned or wished · choose add to what you have or skip'

    assert counts(read) == before


def test_retry_with_clone_inserted_before_saved_rows_adds_each_row_once(world, client, csrf, coll, read):
    lot_a, lot_b, lot_c = coll.lot('Row A'), coll.lot('Row B'), coll.lot('Row C')
    proposal = review(client, csrf, '3001 x2\n3001 x3\n3001 x4', type='part', where='loose').json
    a, b, c = [{**item, 'color_id': world.white, 'condition': 'used', 'lot_id': lot, 'decision': 'another'}
               for item, lot in zip(proposal['items'], (lot_a, lot_b, lot_c))]
    clone = {'clone_of': 0, 'where': 'loose', 'color_id': world.red, 'quantity': 7, 'condition': 'used', 'lot_id': lot_a,
             'decision': 'another'}

    def state():
        with read() as db:
            stock = sorted((r['lot_id'], r['color_id'], r['quantity']) for r in db.execute(
                'SELECT lot_id, color_id, quantity FROM stock WHERE archived_at IS NULL AND lot_id IN (?, ?, ?)', (lot_a, lot_b, lot_c)))
            saved = db.execute("SELECT count(*) FROM event WHERE entity_kind='add' AND field='receipt'").fetchone()[0]
        return stock, saved

    coll.db.execute(f"CREATE TRIGGER fail_row_c BEFORE INSERT ON stock WHEN NEW.lot_id={lot_c!r} BEGIN SELECT RAISE(ABORT, 'row C fails'); END")
    coll.db.commit()
    try:
        failed = confirm_items(client, csrf, proposal, [a, b, c])
    except sqlite3.IntegrityError:                  # the test client may pass the error on instead of answering with it
        pass
    else:
        assert failed.status_code >= 400
    assert state() == (sorted([(lot_a, world.white, 2), (lot_b, world.white, 3)]), 2)
    coll.db.execute('DROP TRIGGER fail_row_c')
    coll.db.commit()

    retry = [a, clone, b, c]
    expected = sorted([(lot_a, world.white, 2), (lot_a, world.red, 7), (lot_b, world.white, 3), (lot_c, world.white, 4)])
    first = confirm_items(client, csrf, proposal, retry)
    assert first.status_code == 200
    assert state() == (expected, 4)
    again = confirm_items(client, csrf, proposal, retry)
    assert again.status_code == 200
    assert state() == (expected, 4)


@pytest.mark.parametrize('differs', ['condition', 'lot'])
def test_retry_of_item_not_held_before_saves_the_other_row_once(world, client, csrf, coll, read, differs):
    lot_a, lot_b = coll.lot('First tray'), coll.lot('Second tray')
    condition, lot = ('new', lot_a) if differs == 'condition' else ('used', lot_b)
    proposal = review(client, csrf, '3001 x2', type='part', where='loose').json
    edits = [
        {**proposal['items'][0], 'color_id': world.white, 'quantity': 2, 'condition': 'used', 'lot_id': lot_a, 'decision': ''},
        {'clone_of': 0, 'color_id': world.white, 'quantity': 6, 'condition': condition, 'lot_id': lot, 'where': 'loose', 'decision': ''},
    ]

    def state():
        with read() as db:
            stock = sorted((r['condition'], r['lot_id'], r['quantity']) for r in db.execute(
                'SELECT condition, lot_id, quantity FROM stock WHERE archived_at IS NULL AND item_id=? AND color_id=?',
                (world.brick, world.white)))
            saved = db.execute("SELECT count(*) FROM event WHERE entity_kind='add' AND field='receipt'").fetchone()[0]
        return stock, saved

    assert state() == ([], 0)
    fails = "NEW.condition='new'" if differs == 'condition' else f'NEW.lot_id={lot_b!r}'
    coll.db.execute(f"CREATE TRIGGER fail_second_row BEFORE INSERT ON stock WHEN {fails} BEGIN SELECT RAISE(ABORT, 'second row fails'); END")
    coll.db.commit()
    try:
        failed = confirm_items(client, csrf, proposal, edits)
    except sqlite3.IntegrityError:                  # the test client may pass the error on instead of answering with it
        pass
    else:
        assert failed.status_code >= 400
    assert state() == ([('used', lot_a, 2)], 1)
    coll.db.execute('DROP TRIGGER fail_second_row')
    coll.db.commit()

    retried = confirm_items(client, csrf, proposal, edits)
    assert retried.status_code == 200
    assert state() == (sorted([('used', lot_a, 2), (condition, lot, 6)]), 2)


def test_resume_saved_merging_row_allows_follower_without_decision(world, client, csrf, coll, read):
    lot_id = coll.lot('Resume box')
    proposal = review(client, csrf, '3001 x2', type='part', where='loose').json
    edits = [
        {**proposal['items'][0], 'color_id': world.white, 'condition': 'used', 'lot_id': lot_id, 'quantity': 2, 'decision': ''},
        {'clone_of': 0, 'color_id': world.white, 'condition': 'used', 'lot_id': lot_id, 'quantity': 3, 'where': 'loose', 'decision': ''},
    ]
    rows = add.validate_edits(coll.db, proposal['items'], edits, batch='resume-test')
    first = add.confirm(coll.db, rows[:1], batch='resume-test', via='app', actor='test')
    resumed = add.validate_edits(coll.db, proposal['items'], edits, batch='resume-test')
    done = add.confirm(coll.db, resumed, batch='resume-test', via='app', actor='test')
    assert [r['index'] for r in done] == [0, 2]
    assert done[0]['event_id'] == first[0]['event_id']
    assert done[1]['stock']['id'] == first[0]['stock']['id']
    with read() as db:
        assert db.execute('SELECT quantity FROM stock WHERE id=?', (first[0]['stock']['id'],)).fetchone()[0] == 5


def test_clone_cap_limits_total_clones_across_sources(world, client, csrf, coll, read):
    lot_id = coll.lot('Cap tray')
    proposal = review(client, csrf, '\n'.join(['3001 x1'] * 6), type='part', where='loose').json
    originals = [{**item, 'color_id': world.white, 'condition': 'used', 'lot_id': lot_id, 'decision': 'another' if i == 0 else ''}
                 for i, item in enumerate(proposal['items'])]
    clones_500 = [{'clone_of': i % 6, 'color_id': world.white, 'condition': 'used', 'quantity': 1, 'where': 'loose',
                   'lot_id': lot_id, 'decision': ''} for i in range(500)]
    accepted = add.validate_edits(coll.db, proposal['items'], originals + clones_500)
    assert len(accepted) == 506

    before = counts(read)
    clones_501 = clones_500 + [{'clone_of': 5, 'color_id': world.white, 'condition': 'used', 'quantity': 1,
                                'where': 'loose', 'lot_id': lot_id, 'decision': ''}]
    with pytest.raises(ValueError, match='^Review the items before adding$'):
        add.validate_edits(coll.db, proposal['items'], originals + clones_501)
    assert counts(read) == before
