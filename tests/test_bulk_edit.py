"""#58: bulk edit of copies and loose stock (`collection.bulk_update`): several fields in one save, tags and statuses added, removed or replaced, a
500 cap, the counts a preview shows, one receipt so one Undo, build state and lent-donor guards, stock merge flag carryover, counted Undo refusals,
and "Checked on Rebrickable" (#489) taken off as one copy's save takes it off. Invented data on the fixture world of `tests/app4.py`."""
import json

import pytest

from brickwork.core import build_state, collection, errors, undo
from brickwork.core.transaction import transaction
from tests.app4 import STAMP, coll, pair, table_digest, world  # noqa: F401 (fixtures)
from tests.test_build_state_1819 import lent_copy


def row(db, table, identifier):
    return dict(db.execute(f'SELECT * FROM main.{table} WHERE id=?', (identifier,)).fetchone())


def flags(db, table, identifier):
    link, column = collection.ENTITY_FLAGS[table], collection.LINK_TABLES[collection.ENTITY_FLAGS[table]]
    return {r[0] for r in db.execute(f'SELECT flag_id FROM main.{link} WHERE {column}=?', (identifier,))}


def by_field(result):
    return {f['field']: (f['changes'], f['already']) for f in result['fields']}


def _rollback_preview(db, entity, ids, changes):
    class _Rollback(Exception):
        pass

    box = {}
    try:
        with transaction(db):
            box['result'] = collection.bulk_update(db, entity, ids, changes)
            raise _Rollback
    except _Rollback:
        pass
    return box['result']


def test_several_fields_on_three_copies_are_one_event_and_one_undo_puts_every_row_back(coll, world):
    db = coll.db
    copies = [world.copy_a, world.copy_b, world.copy_c]
    before = table_digest(db)
    result = collection.bulk_update(db, 'copy', copies, {'storage_id': world.shelf, 'condition': 'used', 'place_id': world.shop,
                                                          'tags': {'mode': 'add', 'ids': [world.tag]}})
    assert result['rows'] == 3 and result['changed'] == 2 and result['event_id']   # copy A has every value already
    assert by_field(result) == {'storage_id': (2, 1), 'condition': (1, 2), 'place_id': (2, 1), 'tags': (2, 1)}
    for copy_id in copies:
        r = row(db, 'copy', copy_id)
        assert (r['storage_id'], r['condition'], r['place_id']) == (world.shelf, 'used', world.shop) and world.tag in flags(db, 'copy', copy_id)
    assert db.execute('SELECT count(*) FROM main.event WHERE id>?', (result['event_id'] - 1,)).fetchone()[0] == 1
    undo.undo_event(db, result['event_id'], via='cli')
    assert table_digest(db) == before


def test_replace_swaps_only_flags_of_that_kind_and_remove_leaves_the_others(coll, world):
    db = coll.db
    other = coll.flag('vintage', 'tag')
    collection.bulk_update(db, 'copy', [world.copy_a], {'tags': {'mode': 'replace', 'ids': [other]}})
    assert flags(db, 'copy', world.copy_a) == {other, world.checked}                 # the status stays
    collection.bulk_update(db, 'copy', [world.copy_a, world.copy_b], {'statuses': {'mode': 'add', 'ids': [world.box]}})
    assert world.box in flags(db, 'copy', world.copy_b)
    collection.bulk_update(db, 'copy', [world.copy_a, world.copy_b], {'statuses': {'mode': 'remove', 'ids': [world.box]}})
    assert flags(db, 'copy', world.copy_a) == {other, world.checked} and flags(db, 'copy', world.copy_b) == set()


def test_a_status_by_its_system_name_is_made_when_missing_for_add_and_not_for_remove(coll, world):
    db = coll.db
    db.execute("UPDATE main.flag SET name='Box (old)' WHERE id=?", (world.box,))
    db.commit()
    before = table_digest(db)
    removed = collection.bulk_update(db, 'copy', [world.copy_c], {'statuses': {'mode': 'remove', 'ids': ['system:Box present']}})
    assert removed['event_id'] is None and removed['changed'] == 0 and by_field(removed) == {'statuses': (0, 1)}
    assert db.execute("SELECT 1 FROM main.flag WHERE name='Box present' AND system=1").fetchone() is None
    assert table_digest(db) == before
    added = collection.bulk_update(db, 'copy', [world.copy_c], {'statuses': {'mode': 'add', 'ids': ['system:Box present']}})
    made = db.execute("SELECT id FROM main.flag WHERE name='Box present' AND system=1").fetchone()[0]
    assert added['event_id'] and made in flags(db, 'copy', world.copy_c)


def test_completeness_on_many_copies_becomes_their_own_and_takes_off_checked_on_rebrickable(coll, world):
    db = coll.db
    db.execute("UPDATE main.copy SET checked_by='rebrickable' WHERE id IN (?, ?)", (world.copy_a, world.copy_c))
    db.commit()
    result = collection.bulk_update(db, 'copy', [world.copy_a, world.copy_b, world.copy_c], {'completeness': 'complete'})
    assert by_field(result) == {'completeness': (2, 1)}
    a, b, c = (row(db, 'copy', i) for i in (world.copy_a, world.copy_b, world.copy_c))
    assert (a['completeness'], a['completeness_source'], a['checked_by']) == ('complete', 'manual', None)
    assert (b['completeness'], b['completeness_source']) == ('complete', 'manual')
    assert c['checked_by'] == 'rebrickable'                                           # already complete: nothing changed, the label stays
    undo.undo_event(db, result['event_id'], via='cli')
    assert row(db, 'copy', world.copy_a)['checked_by'] == 'rebrickable'


def test_removing_set_is_checked_takes_off_checked_on_rebrickable(coll, world):
    db = coll.db
    db.execute("UPDATE main.copy SET checked_by='rebrickable' WHERE id=?", (world.copy_a,))
    db.commit()
    collection.bulk_update(db, 'copy', [world.copy_a], {'statuses': {'mode': 'remove', 'ids': [world.checked]}})
    assert row(db, 'copy', world.copy_a)['checked_by'] is None


def test_rolled_back_preview_counts_match_the_real_call_and_nothing_to_change_writes_nothing(coll, world):
    db = coll.db
    changes = {'storage_id': world.shelf, 'condition': 'used', 'place_id': world.shop, 'tags': {'mode': 'add', 'ids': [world.tag]}}
    copies = [world.copy_a, world.copy_b, world.copy_c]
    before = table_digest(db)
    preview = _rollback_preview(db, 'copy', copies, changes)
    assert table_digest(db) == before
    real = collection.bulk_update(db, 'copy', copies, changes)
    assert by_field(preview) == by_field(real) and (preview['rows'], preview['changed']) == (real['rows'], real['changed'])
    last = db.execute('SELECT max(id) FROM main.event').fetchone()[0]
    none = collection.bulk_update(db, 'copy', [world.copy_a], {'storage_id': world.shelf, 'tags': {'mode': 'add', 'ids': [world.tag]}})
    assert none['event_id'] is None and none['changed'] == 0 and by_field(none) == {'storage_id': (0, 1), 'tags': (0, 1)}
    assert db.execute('SELECT max(id) FROM main.event').fetchone()[0] == last


def test_loose_stock_takes_condition_lot_and_tags_with_one_undo(coll, world):
    db = coll.db
    before = table_digest(db)
    result = collection.bulk_update(db, 'stock', [world.stock_brick_new, world.stock_plate],
                                    {'condition': 'used', 'lot_id': world.bag, 'tags': {'mode': 'add', 'ids': [world.tag]}})
    assert by_field(result) == {'condition': (2, 0), 'lot_id': (2, 0), 'tags': (2, 0)}
    assert row(db, 'stock', world.stock_plate)['lot_id'] == world.bag
    undo.undo_event(db, result['event_id'], via='cli')
    assert table_digest(db) == before


def test_archive_many_is_one_undo(coll, world):
    db = coll.db
    before = table_digest(db)
    result = collection.bulk_update(db, 'copy', [world.copy_b, world.copy_c], {'archive': True})
    assert all(row(db, 'copy', i)['archived_at'] for i in (world.copy_b, world.copy_c))
    undo.undo_event(db, result['event_id'], via='cli')
    assert table_digest(db) == before


def test_one_invalid_row_changes_nothing(coll, world):
    db = coll.db
    archived = coll.add_copy('1000-1', archived_at=STAMP)
    for bad in ([world.copy_a, archived], [world.copy_a, 'unknown']):
        before = table_digest(db)
        with pytest.raises(ValueError, match='Instance is unavailable'):
            collection.bulk_update(db, 'copy', bad, {'condition': 'new'})
        assert table_digest(db) == before


def test_sealing_clears_build_state_and_refuses_sealed_conflicts(coll, world):
    db = coll.db
    collection.save(db, 'copy', [world.copy_c], {'build_state': 'built'})
    before = table_digest(db)
    result = collection.bulk_update(db, 'copy', [world.copy_a, world.copy_c], {'completeness': 'sealed'})
    assert row(db, 'copy', world.copy_c)['completeness'] == 'sealed' and row(db, 'copy', world.copy_c)['build_state'] is None
    undo.undo_event(db, result['event_id'], via='cli')
    assert row(db, 'copy', world.copy_c)['build_state'] == 'built' and table_digest(db) == before
    for ids, changes in (([world.copy_a, world.copy_b], {'build_state': 'built'}),
                         ([world.copy_a, world.copy_c], {'completeness': 'sealed', 'build_state': 'built'})):
        before = table_digest(db)
        with pytest.raises(ValueError, match=build_state.SEALED):
            collection.bulk_update(db, 'copy', ids, changes)
        assert table_digest(db) == before


@pytest.mark.parametrize('changes', [{'archive': True}, {'completeness': 'sealed'}, {'build_state': 'built'}, {'build_state': None}])
def test_a_copy_with_lent_parts_refuses_the_whole_bulk_edit_and_names_the_set(coll, world, changes):
    db = coll.db
    donor = lent_copy(coll)
    before = table_digest(db)
    with pytest.raises(ValueError, match='Syn Castle Keep has lent parts: give them back first.'):
        collection.bulk_update(db, 'copy', [world.copy_c, donor], changes)
    assert table_digest(db) == before
    with pytest.raises(ValueError, match=build_state.LENT):
        collection.save(db, 'copy', [donor], {'build_state': 'built'})
    assert table_digest(db) == before


def test_stock_merge_into_unselected_row_carries_chosen_tags_only_and_undoes_whole(coll, world):
    db = coll.db
    t_keep, t_new, t_already = coll.flag('keep', 'tag'), coll.flag('new', 'tag'), coll.flag('already', 'tag')
    target = coll.add_stock('part', world.brick, colour=world.red, quantity=4, condition='used', storage=world.shelf)
    coll.tag('stock', target, t_keep)
    coll.tag('stock', world.stock_brick_new, t_already)
    # add: chosen tag carries onto unselected target even when the merged row already had it
    before = table_digest(db)
    added = collection.bulk_update(db, 'stock', [world.stock_brick_new], {'condition': 'used', 'storage_id': world.shelf,
                                                                          'tags': {'mode': 'add', 'ids': [t_already]}})
    assert row(db, 'stock', target)['quantity'] == 6 and row(db, 'stock', world.stock_brick_new)['archived_at']
    assert flags(db, 'stock', target) == {t_keep, t_already} and flags(db, 'stock', world.stock_brick_new) == {t_already}
    undo.undo_event(db, added['event_id'], via='cli')
    assert table_digest(db) == before
    assert by_field(added)['tags'] == (1, 0), 'the row that stays gains the tag, though the merged one had it'
    # replace: does not take the unselected row's own tags
    before = table_digest(db)
    replaced = collection.bulk_update(db, 'stock', [world.stock_brick_new], {'condition': 'used', 'storage_id': world.shelf,
                                                                             'tags': {'mode': 'replace', 'ids': [t_new]}})
    assert flags(db, 'stock', target) == {t_keep, t_new} and flags(db, 'stock', world.stock_brick_new) == {t_already}
    undo.undo_event(db, replaced['event_id'], via='cli')
    assert table_digest(db) == before
    assert by_field(replaced)['tags'] == (1, 0)
    # remove: takes nothing off the unselected row
    before = table_digest(db)
    removed = collection.bulk_update(db, 'stock', [world.stock_brick_new], {'condition': 'used', 'storage_id': world.shelf,
                                                                            'tags': {'mode': 'remove', 'ids': [t_keep, t_already]}})
    assert by_field(removed)['tags'] == (0, 1), 'no row loses a tag'
    assert flags(db, 'stock', target) == {t_keep} and flags(db, 'stock', world.stock_brick_new) == {t_already}
    undo.undo_event(db, removed['event_id'], via='cli')
    assert table_digest(db) == before


def test_two_selected_stock_rows_merging_carry_the_chosen_tag_and_undo_whole(coll, world):
    db = coll.db
    t_one, t_two = coll.flag('one', 'tag'), coll.flag('two', 'tag')
    other = coll.add_stock('part', world.brick, colour=world.red, quantity=5, condition='new', storage=world.shelf)
    coll.tag('stock', other, t_one)
    coll.tag('stock', world.stock_brick_new, t_two)
    before = table_digest(db)
    result = collection.bulk_update(db, 'stock', [other, world.stock_brick_new],
                                    {'condition': 'new', 'storage_id': world.shelf, 'tags': {'mode': 'add', 'ids': [world.tag]}})
    stayed = [i for i in (other, world.stock_brick_new) if not row(db, 'stock', i)['archived_at']]
    gone = [i for i in (other, world.stock_brick_new) if row(db, 'stock', i)['archived_at']]
    assert len(stayed) == 1 and len(gone) == 1
    assert row(db, 'stock', stayed[0])['quantity'] == 7
    assert world.tag in flags(db, 'stock', stayed[0])
    assert world.tag not in flags(db, 'stock', gone[0])
    undo.undo_event(db, result['event_id'], via='cli')
    assert table_digest(db) == before


def test_copies_and_stock_accept_and_refuse_their_own_fields(coll, world):
    db = coll.db
    collection.bulk_update(db, 'copy', [world.copy_a], {'build_state': 'in_progress'})
    assert row(db, 'copy', world.copy_a)['build_state'] == 'in_progress'
    collection.bulk_update(db, 'copy', [world.copy_a], {'build_state': None})
    assert row(db, 'copy', world.copy_a)['build_state'] is None
    with pytest.raises(ValueError, match='not edited in bulk: lot_id'):
        collection.bulk_update(db, 'copy', [world.copy_a], {'lot_id': world.bag})
    for field, value in (('statuses', {'mode': 'add', 'ids': [world.box]}), ('completeness', 'complete'), ('build_state', 'built')):
        with pytest.raises(ValueError, match=f'not edited in bulk: {field}'):
            collection.bulk_update(db, 'stock', [world.stock_plate], {field: value})


def test_refused_undo_counts_changed_copy_and_stock_rows(coll, world):
    db = coll.db
    extra = coll.add_copy('2070-1')
    copies = [world.copy_a, world.copy_b, world.copy_c, extra]
    event = collection.bulk_update(db, 'copy', copies, {'statuses': {'mode': 'add', 'ids': [world.box]}})['event_id']
    collection.save(db, 'copy', [world.copy_a], {'note': 'one'})
    with pytest.raises(errors.UndoBlocked, match='1 of the 4 copies has changed since.'):
        undo.undo_event(db, event, via='cli')
    collection.save(db, 'copy', [world.copy_b], {'note': 'two'})
    with pytest.raises(errors.UndoBlocked, match='2 of the 4 copies have changed since.'):
        undo.undo_event(db, event, via='cli')
    collection.save(db, 'copy', [world.copy_b], {'flags': [world.tag]})            # same row: still counts once
    with pytest.raises(errors.UndoBlocked, match='2 of the 4 copies have changed since.'):
        undo.undo_event(db, event, via='cli')
    collection.save(db, 'copy', [world.copy_c], {'flags': [world.tag]})            # flags only: counts too
    with pytest.raises(errors.UndoBlocked, match='3 of the 4 copies have changed since.'):
        undo.undo_event(db, event, via='cli')

    lines = [world.stock_brick, world.stock_brick_new, world.stock_plate, world.stock_figure]
    stock_event = collection.bulk_update(db, 'stock', lines, {'place_id': world.shop})['event_id']
    collection.save(db, 'stock', [world.stock_plate], {'note': 'one'})
    with pytest.raises(errors.UndoBlocked, match='1 of the 4 lots of loose stock has changed since.'):
        undo.undo_event(db, stock_event, via='cli')
    collection.save(db, 'stock', [world.stock_brick_new], {'note': 'two'})
    with pytest.raises(errors.UndoBlocked, match='2 of the 4 lots of loose stock have changed since.'):
        undo.undo_event(db, stock_event, via='cli')

    one_event = collection.bulk_update(db, 'copy', [extra], {'condition': 'new'})['event_id']
    collection.save(db, 'copy', [extra], {'note': 'later'})
    with pytest.raises(errors.UndoBlocked, match=collection.UNDO_CHANGED):
        undo.undo_event(db, one_event, via='cli')


def test_a_derived_copy_bulk_edit_matches_a_single_save(coll, world):
    db = coll.db
    db.execute("UPDATE main.copy SET completeness='incomplete', completeness_source='derived', checked_by='rebrickable' WHERE id=?", (world.copy_c,))
    db.commit()
    bulk_flags = collection.bulk_update(db, 'copy', [world.copy_c], {'statuses': {'mode': 'add', 'ids': [world.checked]}})
    got_row = {k: v for k, v in row(db, 'copy', world.copy_c).items() if k != 'updated_at'}
    got_flags = flags(db, 'copy', world.copy_c)
    undo.undo_event(db, bulk_flags['event_id'], via='cli')
    collection.save(db, 'copy', [world.copy_c], {'flags': sorted(flags(db, 'copy', world.copy_c) | {world.checked})})
    assert {k: v for k, v in row(db, 'copy', world.copy_c).items() if k != 'updated_at'} == got_row
    assert flags(db, 'copy', world.copy_c) == got_flags
    assert got_row['checked_by'] is None

    db.execute("UPDATE main.copy SET completeness='incomplete', completeness_source='derived', checked_by='rebrickable' WHERE id=?", (world.copy_c,))
    db.commit()
    manual = collection.bulk_update(db, 'copy', [world.copy_c], {'completeness': 'complete'})
    after = row(db, 'copy', world.copy_c)
    assert (after['completeness'], after['completeness_source'], after['checked_by']) == ('complete', 'manual', None)
    assert manual['event_id']


@pytest.mark.parametrize('ids, changes, message', [
    (None, {'condition': 'new'}, 'Choose copies or loose stock'),
    ('dup', {'condition': 'new'}, 'Choose copies or loose stock'),
    ('bad_type', {'condition': 'new'}, 'Choose copies or loose stock'),
    ('a', {}, 'Choose a change to save'),
    ('a', {'note': 'x'}, 'not edited in bulk: note'),
    ('a', {'archive': True, 'condition': 'new'}, 'Archive on its own'),
    ('a', {'archive': False}, 'Archive on its own'),
    ('a', {'completeness': 'half'}, 'Choose completeness'),
    ('a', {'completeness': None}, 'Choose completeness'),
    ('a', {'completeness': ''}, 'Choose completeness'),
    ('a', {'tags': {'mode': 'merge', 'ids': []}}, 'Choose add, remove or replace'),
    ('a', {'tags': {'mode': 'add', 'ids': []}}, 'Choose the tags to add'),
    ('a', {'tags': {'mode': 'add', 'ids': ['nope']}}, 'Unknown tag'),
    ('a', {'tags': {'mode': 'add', 'ids': [123]}}, 'Unknown tag'),
    ('a', {'tags': {'mode': 'add', 'ids': [{}]}}, 'Unknown tag'),
    ('a', {'statuses': {'mode': 'add', 'ids': [123]}}, 'Unknown status'),
    ('a', {'condition': 'mint'}, 'Choose a condition'),
])
def test_a_bad_bulk_edit_is_refused_and_writes_nothing(coll, world, ids, changes, message):
    db = coll.db
    ids = {'a': [world.copy_a], 'dup': [world.copy_a, world.copy_a], 'bad_type': [1], None: []}[ids]
    before = table_digest(db)
    with pytest.raises(ValueError, match=message):
        collection.bulk_update(db, 'copy', ids, changes)
    assert table_digest(db) == before


def test_more_than_500_is_refused_with_the_cap_in_words(coll, world):
    with pytest.raises(ValueError, match='500 is the most one edit changes · narrow the filter or select fewer'):
        collection.bulk_update(coll.db, 'copy', [str(n) for n in range(501)], {'condition': 'new'})


def test_one_copy_save_is_unchanged_by_the_refactor(coll, world):
    db = coll.db
    event = collection.save(db, 'copy', [world.copy_b], {'note': 'Bulk'})
    assert row(db, 'copy', world.copy_b)['note'] == 'Bulk'
    payload = json.loads(db.execute('SELECT new_value FROM main.event WHERE id=?', (event,)).fetchone()[0])
    assert [p['table'] for p in payload] == ['copy']


def test_plain_save_of_two_copies_keeps_undo_changed_refusal(coll, world):
    db = coll.db
    event = collection.save(db, 'copy', [world.copy_b, world.copy_c], {'condition': 'used'})
    collection.save(db, 'copy', [world.copy_b], {'note': 'later'})
    with pytest.raises(errors.UndoBlocked, match=collection.UNDO_CHANGED):
        undo.undo_event(db, event, via='cli')


def test_refused_undo_of_bulk_archive_counts_changed_copies(coll, world):
    db = coll.db
    event = collection.bulk_update(db, 'copy', [world.copy_b, world.copy_c], {'archive': True})['event_id']
    db.execute("UPDATE main.copy SET note='changed directly' WHERE id=?", (world.copy_b,))
    db.commit()
    with pytest.raises(errors.UndoBlocked, match='1 of the 2 copies has changed since.'):
        undo.undo_event(db, event, via='cli')


def test_bulk_receipt_ends_with_context_and_starts_with_entity_table(coll, world):
    db = coll.db
    for entity, ids, changes in (
        ('copy', [world.copy_b, world.copy_c], {'place_id': world.shop}),
        ('copy', [world.copy_b, world.copy_c], {'archive': True}),
        ('stock', [world.stock_brick_new, world.stock_plate], {'place_id': world.shop}),
    ):
        event = collection.bulk_update(db, entity, ids, changes)['event_id']
        old_value, new_value = db.execute('SELECT old_value, new_value FROM main.event WHERE id=?', (event,)).fetchone()
        for payload in (json.loads(old_value), json.loads(new_value)):
            assert payload[0]['table'] == entity
            assert payload[-1] == {'table': 'context', 'rows': [{'bulk': entity}]}
        undo.undo_event(db, event, via='cli')
