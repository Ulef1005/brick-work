"""#1957: the `/collection/save/bulk-edit` route: preview counts, wording, single-event Undo, refusals, CSRF and read-only. Invented data."""
import pytest

from brickwork.core import build_state
from tests.app4 import app4, client, coll, csrf, pair, post, table_digest, world  # noqa: F401 (fixtures)


def by_field(body):
    return {f['field']: f for f in body['fields']}


def last_event(db):
    return db.execute('SELECT max(id) FROM event').fetchone()[0] or 0


def test_preview_matches_save_and_writes_nothing(world, coll, client):
    """Preview returns the same field counts and texts as the save after it without changing the database or writing an event."""
    token = csrf(client)
    w = world
    copies = [w.copy_a, w.copy_b, w.copy_c]
    changes = {'storage_id': w.shelf, 'condition': 'used', 'place_id': w.shop, 'tags': {'mode': 'add', 'ids': [w.tag]}}
    before, event_before = table_digest(coll.db), last_event(coll.db)
    preview = post(client, token, 'bulk-edit', entity='copy', ids=copies, changes=changes, preview=True)
    assert preview.status_code == 200, preview.json
    assert preview.json['event_id'] is None and preview.json['message'] == ''
    assert preview.json['rows'] == 3 and preview.json['changed'] == 2
    assert table_digest(coll.db) == before and last_event(coll.db) == event_before
    fields = by_field(preview.json)
    assert fields['storage_id']['text'] == 'Changes 2 copies. 1 is in Shelf A already.'
    assert fields['condition']['text'] == 'Changes 1 copy. 2 are Used already.'
    assert fields['place_id']['text'] == 'Changes 2 copies. 1 has this already.'
    assert fields['tags']['text'] == 'Changes 2 copies. 1 has this already.'

    saved = post(client, token, 'bulk-edit', entity='copy', ids=copies, changes=changes)
    assert saved.status_code == 200, saved.json
    assert saved.json['event_id'] and saved.json['split'] is True
    assert saved.json['fields'] == preview.json['fields'] and saved.json['changed'] == preview.json['changed']
    assert saved.json['message'] == '2 copies changed. Storage: Shelf A. Condition: Used. Tag added: collection. Purchase location: Shop.'
    assert saved.json['undone'] == '2 copies are as they were.'


def test_condition_and_tag_message_undone_and_single_event_undo(world, coll, client):
    """Condition plus added tag writes one event with the counted message and undone line, and Undo restores everything."""
    token = csrf(client)
    w = world
    vintage = coll.flag('Vintage', 'tag')
    castle = coll.flag('Castle', 'tag')
    copies = [w.copy_a, w.copy_b, w.copy_c]
    before, event_before = table_digest(coll.db), last_event(coll.db)
    r = post(client, token, 'bulk-edit', entity='copy', ids=copies, changes={'condition': 'used', 'tags': {'mode': 'add', 'ids': [vintage]}})
    assert r.status_code == 200, r.json
    assert r.json['message'] == '3 copies changed. Condition: Used. Tag added: Vintage.'
    assert r.json['undone'] == '3 copies are as they were.' and r.json['split'] is True
    assert by_field(r.json)['condition']['text'] == 'Changes 1 copy. 2 are Used already.'
    assert by_field(r.json)['tags']['text'] == 'Changes 3 copies.'
    assert coll.db.execute('SELECT count(*) FROM event WHERE id>?', (event_before,)).fetchone()[0] == 1
    assert post(client, token, 'undo', event_id=r.json['event_id']).status_code == 200
    assert table_digest(coll.db) == before

    multi = post(client, token, 'bulk-edit', entity='copy', ids=[w.copy_b], changes={'tags': {'mode': 'add', 'ids': [vintage, castle]}})
    assert multi.status_code == 200 and multi.json['message'] == '1 copy changed. Tags added: Castle, Vintage.'
    assert multi.json['undone'] == '1 copy is as it was.'
    replaced = post(client, token, 'bulk-edit', entity='copy', ids=[w.copy_b], changes={'tags': {'mode': 'replace', 'ids': [castle]}})
    assert replaced.status_code == 200 and replaced.json['message'] == '1 copy changed. Tags: Castle.'
    removed = post(client, token, 'bulk-edit', entity='copy', ids=[w.copy_a, w.copy_b], changes={'tags': {'mode': 'remove', 'ids': [castle]}})
    assert removed.status_code == 200 and removed.json['message'] == '1 copy changed. Tag removed: Castle.'
    assert by_field(removed.json)['tags']['text'] == 'Changes 1 copy. 1 does not have it.'


def test_refused_undo_counts_changed_copy(world, coll, client):
    """Changing one copy after a bulk edit makes Undo return 400 naming how many of the N copies changed."""
    token = csrf(client)
    w = world
    copies = [w.copy_a, w.copy_b, w.copy_c]
    r = post(client, token, 'bulk-edit', entity='copy', ids=copies, changes={'statuses': {'mode': 'add', 'ids': [w.box]}})
    assert r.status_code == 200 and r.json['event_id']
    assert post(client, token, 'save', entity='copy', ids=[w.copy_a], values={'note': 'later'}).status_code == 200
    refused = post(client, token, 'undo', event_id=r.json['event_id'])
    assert refused.status_code == 400 and refused.json['message'] == '1 of the 3 copies has changed since.'


def test_archive_and_undo(world, coll, client):
    """Archive through bulk-edit writes one event, reports the count archived, and Undo restores the copies."""
    token = csrf(client)
    w = world
    copies = [w.copy_b, w.copy_c]
    before = table_digest(coll.db)
    r = post(client, token, 'bulk-edit', entity='copy', ids=copies, changes={'archive': True})
    assert r.status_code == 200, r.json
    assert r.json['message'] == '2 copies archived.' and r.json['undone'] == '2 copies are as they were.' and r.json['split'] is True
    assert r.json['fields'] == [{'field': 'archive', 'changes': 2, 'already': 0, 'text': 'Archives 2 copies.'}]
    assert all(coll.db.execute('SELECT archived_at FROM copy WHERE id=?', (c,)).fetchone()[0] for c in copies)
    assert post(client, token, 'undo', event_id=r.json['event_id']).status_code == 200
    assert table_digest(coll.db) == before


def test_sealed_copy_with_build_state_is_refused_unchanged(world, coll, client):
    """Setting build_state on a selection that includes a sealed copy returns 400 with the engine's sentence and changes nothing."""
    token = csrf(client)
    w = world
    before = table_digest(coll.db)
    r = post(client, token, 'bulk-edit', entity='copy', ids=[w.copy_a, w.copy_b], changes={'build_state': 'built'})
    assert r.status_code == 400 and build_state.SEALED in r.json['message']
    assert table_digest(coll.db) == before


def test_stock_lot_cleared_storage_replace_none_system_status_and_nothing_changed(world, coll, client):
    """Stock lot wording, cleared storage, replace with no tags, system status add, and nothing-changed messages."""
    token = csrf(client)
    w = world
    stock = post(client, token, 'bulk-edit', entity='stock', ids=[w.stock_brick, w.stock_plate], changes={'lot_id': w.bag})
    assert stock.status_code == 200, stock.json
    assert stock.json['message'] == '1 lot of loose stock changed. Lot: Bag.'
    assert stock.json['undone'] == '1 lot of loose stock is as it was.'
    assert stock.json['fields'] == [{'field': 'lot_id', 'changes': 1, 'already': 1, 'text': 'Changes 1 lot of loose stock. 1 has this already.'}]

    cleared = post(client, token, 'bulk-edit', entity='copy', ids=[w.copy_a, w.copy_b], changes={'storage_id': ''})
    assert cleared.status_code == 200, cleared.json
    assert cleared.json['message'] == '1 copy changed. Storage: Not stored.'
    assert cleared.json['undone'] == '1 copy is as it was.'
    assert cleared.json['fields'] == [{'field': 'storage_id', 'changes': 1, 'already': 1, 'text': 'Changes 1 copy. 1 has this already.'}]

    emptied = post(client, token, 'bulk-edit', entity='copy', ids=[w.copy_a, w.copy_b], changes={'tags': {'mode': 'replace', 'ids': []}})
    assert emptied.status_code == 200, emptied.json
    assert emptied.json['message'] == '1 copy changed. Tags: none.'
    assert emptied.json['fields'] == [{'field': 'tags', 'changes': 1, 'already': 1, 'text': 'Removes every tag from 1 copy. 1 has this already.'}]

    coll.sql("UPDATE main.flag SET name='Box (old)' WHERE id=?", (w.box,))
    sys_preview = post(client, token, 'bulk-edit', entity='copy', ids=[w.copy_c], changes={'statuses': {'mode': 'add', 'ids': ['system:Box present']}}, preview=True)
    assert sys_preview.status_code == 200 and sys_preview.json['event_id'] is None
    assert coll.db.execute("SELECT 1 FROM main.flag WHERE name='Box present' AND system=1").fetchone() is None
    sys_save = post(client, token, 'bulk-edit', entity='copy', ids=[w.copy_c], changes={'statuses': {'mode': 'add', 'ids': ['system:Box present']}})
    assert sys_save.status_code == 200 and sys_save.json['message'] == '1 copy changed. Status added: Box present.'

    none_one = post(client, token, 'bulk-edit', entity='copy', ids=[w.copy_a], changes={'condition': 'used'})
    assert none_one.status_code == 200 and none_one.json['event_id'] is None and none_one.json['undone'] is None
    assert none_one.json['message'] == 'Nothing was changed. The copy has these values already.'
    assert none_one.json['fields'] == [{'field': 'condition', 'changes': 0, 'already': 1, 'text': 'Changes no copies. 1 is Used already.'}]

    none_stock = post(client, token, 'bulk-edit', entity='stock', ids=[w.stock_brick_new, w.stock_plate], changes={'storage_id': ''})
    assert none_stock.status_code == 200 and none_stock.json['event_id'] is None and none_stock.json['undone'] is None
    assert none_stock.json['message'] == 'Nothing was changed. All 2 lots of loose stock have these values already.'
    assert none_stock.json['fields'] == [{'field': 'storage_id', 'changes': 0, 'already': 2, 'text': 'Changes no lots of loose stock. 2 have this already.'}]


def test_csrf_and_read_only_refuse_bulk_edit(world, coll, client, app4):
    """Bulk-edit requires a valid CSRF token and is refused on a read-only instance."""
    token = csrf(client)
    w = world
    assert client.post('/collection/save/bulk-edit', json={'entity': 'copy', 'ids': [w.copy_a], 'changes': {'condition': 'new'}}).status_code == 400
    assert post(client, 'wrong', 'bulk-edit', entity='copy', ids=[w.copy_a], changes={'condition': 'new'}).status_code == 400
    app4.config['BW_READ_ONLY'] = True
    try:
        assert post(client, token, 'bulk-edit', entity='copy', ids=[w.copy_a], changes={'condition': 'new'}).status_code == 403
        assert post(client, token, 'bulk-edit', entity='copy', ids=[w.copy_a], changes={'condition': 'new'}, preview=True).status_code == 403
    finally:
        app4.config['BW_READ_ONLY'] = False


@pytest.mark.parametrize('bad', ['yes', 1, 0, None, []])
def test_bad_preview_flag_is_400(world, coll, client, bad):
    """Only True, False or absent are accepted for preview."""
    token = csrf(client)
    r = post(client, token, 'bulk-edit', entity='copy', ids=[world.copy_a], changes={'condition': 'new'}, preview=bad)
    assert r.status_code == 400 and r.json['message'] == 'Choose preview or save'
