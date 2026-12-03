"""P106 #1058: what the evidence readers of brickowl_run and the start/save_choices of bricklink_run do with odd input, kept as it is."""
import json

import pytest

from brickwork.core import errors
from brickwork.core.sync import bricklink_run, brickowl_run
from brickwork.store4 import fetched
from tests.api2 import app4, coll, pair, world  # noqa: F401
from tests.test_sync_bricklink_run import FakeBrickLink, _header, _lot, db_of
from tests.test_sync_brickowl_run import db, remote  # noqa: F401

EVIDENCE = (('7001-1', '9001', json.dumps({'set_number': '7001-1'}, sort_keys=True)), ('7002-1', '9002', 'not json'), ('7003-1', '9003', '[]'),
            ('7004-1', '9004', 'null'), ('7005-1', '9005', '{}'), ('7006-1', '9006', '[1]'))


def _linked(db, status):
    items = {}
    for number, boid, evidence in EVIDENCE:
        item_id = fetched.create_local_item(db, kind='set', born_provider='bricklink', born_namespace='S', born_key=number, name=number)
        brickowl_run._store_id(db, item_id, number, boid)
        db.execute("UPDATE main.item_link SET evidence_json=?, status=?, origin=? WHERE item_id=? AND provider='brickowl'",
                   (evidence, status, 'user' if status == 'manual' else 'api', item_id))
        items[number] = item_id
    db.commit()
    return items


def test_an_unreadable_evidence_is_no_number_for_the_readers_and_is_rewritten_by_store_id(db):
    items = _linked(db, 'matched')
    assert brickowl_run.cached_ids(db, items) == {'7001-1': '9001'}
    for number, boid, evidence in EVIDENCE[1:]:
        brickowl_run._store_id(db, items[number], number, boid)
        row = db.execute("SELECT evidence_json FROM main.item_link WHERE item_id=? AND provider='brickowl'", (items[number],)).fetchone()
        assert json.loads(row['evidence_json']) == {'set_number': number}
    assert brickowl_run.cached_ids(db, items) == {number: boid for number, boid, _ in EVIDENCE}
    db.execute("UPDATE main.item_link SET status='manual', origin='user' WHERE provider='brickowl'")
    db.execute("UPDATE main.item_link SET evidence_json=? WHERE item_id=?", ('not json', items['7002-1']))
    db.commit()
    assert brickowl_run.placed(db, [number for number, _, _ in EVIDENCE]) == {number: items[number] for number, _, _ in EVIDENCE if number != '7002-1'}


def test_placed_reads_only_the_valid_evidence(db):
    items = _linked(db, 'manual')
    assert brickowl_run.placed(db, [number for number, _, _ in EVIDENCE]) == {'7001-1': items['7001-1']}


def test_start_sorts_an_order_with_no_date_last_and_reads_a_cost_that_is_no_dict(pair, world):
    dated = _header(2001, date_ordered='2026-11-17T10:00:00.000Z')
    undated = _header(2002, date_ordered=None)
    undated['cost'] = 'free'
    fake = FakeBrickLink([undated, dated])
    with db_of(pair) as db:
        bricklink_run.save_choices(db, dict(orders_dir='into', since_on='', since='', status='all', region='eu'))
        run = bricklink_run.start(db, client=fake)
        assert [c['id'] for c in run['candidates']] == ['2001', '2002']
        assert run['candidates'][1] == dict(id='2002', label='Order 2002', date='', status='RECEIVED', lots=14, total=None, currency=None, imported=False)
        assert [h['order_id'] for h in run['headers']] == [2001, 2002]
        bricklink_run.save_choices(db, dict(orders_dir='into', since_on='1', since='2026-11-01', status='all', region='eu'))
        assert [c['id'] for c in bricklink_run.start(db, client=fake)['candidates']] == ['2001']


def test_start_with_no_client_makes_one_and_pulls_lots_when_orders_are_off(pair, world, monkeypatch):
    fake = FakeBrickLink(headers=[_header(3001)], lots=[_lot()])
    made = []
    monkeypatch.setattr(bricklink_run, 'BrickLink', lambda db: made.append(db) or fake)
    with db_of(pair) as db:
        bricklink_run.save_choices(db, dict(orders_dir='off', stock_dir='into', since_on='', since='', status='all', region='eu'))
        run = bricklink_run.start(db)
        assert len(made) == 1 and fake.list_calls == 0 and fake.lot_calls == 1
        assert run['candidates'] == [] and [r['id'] for r in run['lots']] == ['1234567']


def test_save_choices_keeps_a_valid_date_with_the_filter_off_and_refuses_a_bad_one(pair, monkeypatch):
    monkeypatch.setenv('BW_PRICE_SETTINGS_LOCK', '0')
    with db_of(pair) as db:
        saved = bricklink_run.save_choices(db, dict(orders_dir='into', since_on='', since=' 2026-10-01 ', status='all', region='eu'))
        assert saved['since'] == '2026-10-01' and saved['since_on'] is False
        with pytest.raises(errors.ValidationFailed, match='Choose a valid start date'):
            bricklink_run.save_choices(db, dict(orders_dir='into', since_on='', since='2026-02-30', status='all', region='eu'))
        assert bricklink_run.save_choices(db, dict(orders_dir='into', since_on='', since='', status='all', region='eu'))['since'] is None
