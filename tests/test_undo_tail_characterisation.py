"""P006 #947: what every registered undoer writes at the end of an undo, pinned before the writers were shared.

For each kind the change is made on the standard world, undone through `undo.undo_event`, and the undo event row, the `event_undo` row and the
returned ids are compared with what the code wrote when every undoer wrote them by hand. Entry points: the wrong-kind text of each, and a second undo."""
import io
import json
from pathlib import Path

from cryptography.fernet import Fernet
from PIL import Image
import pytest

from brickwork.core import admin, checker, collection, identify, keys, ledger, manual_prices, orders, part_inventory, planning, secrets, source_ops, tokens, undo
from brickwork.store4 import keys as store_keys
from tests.app4 import coll, pair, world  # noqa: F401 (fixtures)
from tests.sources4 import unkeyed
from tests.test_bw_checker import mutate, start

EVENT = 'SELECT entity_kind, entity_id, field, old_value, new_value, via, actor FROM event WHERE id=?'


def _settings(coll, world):
    admin.seed_freshness(coll.db)
    priority = {**admin.settings(coll.db)['priority'], 'pictures': {'part': ['bricklink'], '*': ['bricklink', 'rebrickable_dump']}}
    return admin.save_settings(coll.db, 'US', priority, [('bricklink', 'prices', '5')])


def _source_key(coll, world):
    keys.save(coll.db, 'rebrickable', {'key': 'synthetic-key-0001'})
    keys.save(coll.db, 'rebrickable', {'key': 'second-key-0002'})
    return coll.db.execute("SELECT id FROM event WHERE entity_kind='source_key' AND field='save' ORDER BY id DESC").fetchone()[0]


def _source_toggle(coll, world):
    source_ops.toggle(coll.db, 'brickset', False)
    return coll.db.execute("SELECT id FROM event WHERE entity_kind='source' AND field='enabled'").fetchone()[0]


def _token(coll, world):
    return tokens.create(coll.db, 'characterised', ['read'])[1]


def _collection(coll, world):
    return collection.save(coll.db, 'copy', [world.copy_a], {'note': 'one'})


def _planning_pin(coll, world):
    return planning.save(coll.db, 'pin', dict(id=world.copy_a, pinned=True))


def _manual_price(coll, world):
    manual_prices.record(coll.db, [dict(item_id=world.gate, guide='manual', price='10', currency='EUR', condition='used')])
    return coll.db.execute("SELECT id FROM event WHERE entity_kind=? AND field='receipt' ORDER BY id DESC", (manual_prices.ENTITY,)).fetchone()[0]


def _identification(coll, world):
    output = io.BytesIO()
    Image.new('RGB', (24, 24), 'white').save(output, format='PNG')
    folder = Path(coll.db.execute('PRAGMA database_list').fetchone()[2]).parent
    stored = identify.store(coll.db, folder, output.getvalue(), [dict(item_id=world.brick, item_type='P', item_no='3001', score=.9)])
    identify.archive(coll.db, stored['id'])
    return coll.db.execute("SELECT id FROM event WHERE entity_kind='identification' AND field='archive'").fetchone()[0]


def _part_check(coll, world):
    copy = coll.add_copy('1000-1', condition='used', completeness='incomplete', completeness_source='derived')
    state = start(coll.db, copy)
    mutate(coll.db, copy, 'answer', token=state['session']['order'][0], found=0)
    return checker.session(coll.db, copy)['undo'][-1]


KINDS = {
    'identification': _identification,
    'part_check': _part_check,
    'settings': _settings,
    'source_key': _source_key,
    'source_toggle': _source_toggle,
    'token': _token,
    'collection': _collection,
    'planning_pin': _planning_pin,
    'manual_price': _manual_price,
}


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    unkeyed(monkeypatch)
    monkeypatch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
    secrets.forget()
    yield
    secrets.forget()
    store_keys.set_key_provider(None)


@pytest.mark.parametrize('kind', sorted(KINDS))
def test_the_undo_event_and_its_link_are_written_the_same_way_for_every_undoer(kind, coll, world):
    event = KINDS[kind](coll, world)
    result = undo.undo_event(coll.db, event, via='app', actor=None)
    undo_id = result['undo_event_id']
    assert result == dict(undone_event_id=event, already_undone=False, undo_event_id=undo_id) and undo_id > event
    undone = dict(coll.db.execute(EVENT, (undo_id,)).fetchone())
    original = dict(coll.db.execute(EVENT, (event,)).fetchone())
    assert undone['field'] == 'undo' and undone['via'] == 'app' and undone['actor'] is None and undone['old_value'] is None
    assert undone['entity_kind'] == original['entity_kind']
    assert undone['entity_id'] == (original['entity_id'] if kind in ('source_key', 'source_toggle', 'identification', 'part_check') else None)
    expected = str(event) if kind in ('source_key', 'source_toggle') else json.dumps({'undoes': event, **({'id': json.loads(original['new_value'])['id']} if kind == 'token' else {})}, sort_keys=True)
    assert undone['new_value'] == expected
    assert [tuple(r) for r in coll.db.execute('SELECT event_id, undo_event_id FROM event_undo')] == [(event, undo_id)]
    assert undo.undo_event(coll.db, event)['already_undone'] is True


@pytest.mark.parametrize('call, text', [
    (lambda db, event: ledger.undo(db, event), 'Save is unavailable'),
    (lambda db, event: ledger.undo_history(db, event), 'Save is unavailable'),
    (lambda db, event: orders.undo(db, event), 'Save is unavailable'),
    (lambda db, event: part_inventory.undo(db, event), 'Choose a batch receipt'),
    (lambda db, event: identify.undo(db, event), 'Choose an identification'),
])
def test_an_entry_point_refuses_an_event_of_another_kind_with_its_own_text(call, text, coll, world):
    other = collection.save(coll.db, 'copy', [world.copy_a], {'note': 'one'})
    for event in (other, 999999):
        with pytest.raises(ValueError) as refused:
            call(coll.db, event)
        assert str(refused.value) == text


def test_a_second_undo_through_an_entry_point_says_so(coll):
    db = coll.db
    _, created = ledger.storage_save(db, None, 'Empty box')
    assert ledger.undo(db, created)['already_undone'] is False
    assert ledger.undo(db, created)['already_undone'] is True
    with pytest.raises(ValueError, match='already been undone'):
        ledger.undo_history(db, created)
