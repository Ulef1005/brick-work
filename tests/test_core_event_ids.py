"""Pins, for every core writer that hands out the id of the event it just wrote (settings, source keys and switches, API tokens, the collection receipt,
the address setting, Part Spotter batches), that the id it returns or puts in a result is the newest `event` row's id for its entity and field, and that an
undo's `event_undo` row points at its own event. Invented data only, no network. The sticker writers are in `tests/test_stickers_event_ids.py`."""
import json

from cryptography.fernet import Fernet
import pytest

from brickwork.core import admin, keys, labels, secrets, source_ops, tokens, undo
from brickwork.store4 import keys as store_keys
from tests.app4 import app4, client, coll, csrf, pair, read, world  # noqa: F401  (the fixtures)
from tests.sources4 import unkeyed
from tests.test_bw_collection import post
from tests.test_bw_part_inventory import proposal


@pytest.fixture(autouse=True)
def secret(monkeypatch):
    unkeyed(monkeypatch)
    monkeypatch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
    secrets.forget()
    yield
    secrets.forget()
    store_keys.set_key_provider(None)


def newest(db, kind):
    row = db.execute('SELECT id, field FROM event WHERE entity_kind=? ORDER BY id DESC LIMIT 1', (kind,)).fetchone()
    return None if row is None else (row['id'], row['field'])


def written(db, claimed, kind, field):
    """The claimed id is the newest event of `kind`, and that event has `field`."""
    assert isinstance(claimed, int) and newest(db, kind) == (claimed, field)


def undone(db, event, kind):
    """Undo `event` through its registered undoer; the id it names is the newest `undo` event of `kind`, paired in `event_undo`."""
    result = undo.undo_event(db, event)
    assert result['already_undone'] is False
    written(db, result['undo_event_id'], kind, 'undo')
    assert db.execute('SELECT undo_event_id FROM event_undo WHERE event_id=?', (event,)).fetchone()[0] == result['undo_event_id']


def test_the_settings_save_and_its_undo(coll):
    db = coll.db
    admin.seed_freshness(db)
    config = admin.settings(db)
    event = admin.save_settings(db, 'US', config['priority'], [('bricklink', 'prices', '5')])
    written(db, event, 'settings', 'save')
    undone(db, event, 'settings')


def test_the_address_setting_hands_out_its_event(coll):
    db = coll.db
    event = labels.save_address(db, 'https://bricks.example.test')
    written(db, event, 'settings', 'save')
    assert labels.save_address(db, 'https://bricks.example.test') is None


def test_a_key_save_an_archive_and_their_undo(coll):
    db = coll.db
    saved = []
    keys.save(db, 'rebrickable', {'key': 'synthetic-key-0001'}, saved)
    written(db, saved[0], 'source_key', 'save')
    undone(db, saved[0], 'source_key')
    keys.save(db, 'rebrickable', {'key': 'synthetic-key-0002'}, saved)
    written(db, saved[1], 'source_key', 'save')
    archived = []
    keys.archive(db, 'rebrickable', archived)
    written(db, archived[0], 'source_key', 'archive')
    undone(db, archived[0], 'source_key')


def test_a_source_switch_and_its_undo(coll):
    db = coll.db
    source_ops.toggle(db, 'brickset', False)
    event, field = newest(db, 'source')
    assert field == 'enabled'
    undone(db, event, 'source')


def test_a_token_creation_a_revocation_and_their_undo(coll):
    db = coll.db
    made, event = tokens.create(db, 'reader', ['read'])
    written(db, event, 'bw_token', 'create')
    revoked, event_revoke = tokens.revoke(db, made['token']['id'])
    written(db, event_revoke, 'bw_token', 'revoke')
    undone(db, event_revoke, 'bw_token')
    undone(db, event, 'bw_token')


def test_a_collection_receipt_and_its_undo(world, coll, client):
    token = csrf(client)
    saved = post(client, token, 'save', entity='copy', ids=[world.copy_a], values={'note': 'one'})
    written(coll.db, saved.json['event_id'], 'collection', newest(coll.db, 'collection')[1])
    assert newest(coll.db, 'collection')[1] != 'undo'
    undone(coll.db, saved.json['event_id'], 'collection')


def test_a_part_spotter_batch_and_its_undo(world, coll, app4, client):
    token = csrf(client)
    piece = proposal(app4, client, world, coll)
    saved = client.post('/workbench/part-to-inventory/save', json=dict(csrf_token=token, pieces=[piece], new_lot=dict(name='Pile test'), keep_photos=False))
    assert saved.status_code == 200, saved.json
    written(coll.db, saved.json['event'], 'part_inventory', 'receipt')
    undone(coll.db, saved.json['event'], 'part_inventory')


def test_an_event_written_under_an_operation_key_carries_it_and_is_the_last_row_id(coll):
    db = coll.db
    with admin.operation('op-key-1'):
        admin.audit(db, 'settings', 'save', None, {'a': 1})
    row = db.execute('SELECT id, operation_key FROM event ORDER BY id DESC LIMIT 1').fetchone()
    assert row['operation_key'] == 'op-key-1' and row['id'] == db.execute('SELECT last_insert_rowid()').fetchone()[0]


def test_the_helper_returns_the_id_of_an_event_written_under_an_operation_key(coll):
    db = coll.db
    with admin.operation('op-key-2'):
        event = admin.audit_returning_id(db, 'settings', 'save', None, {'a': 1})
    assert db.execute('SELECT operation_key, field FROM event WHERE id=?', (event,)).fetchone()[:] == ('op-key-2', 'save')
    assert admin.audit(db, 'settings', 'save', None, {'a': 2}) is None                      # audit itself still returns nothing
