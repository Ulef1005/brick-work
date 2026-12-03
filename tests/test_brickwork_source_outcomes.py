"""#983 (P083): one mapping from a source failure to a pipeline step outcome, and one writer and clearer of the no_match status.
Characterisation: BrickLink `market_price` and Brickset's step give the same step exception for every source failure; the Brickset and
Rebrickable `no_match` rows are written and cleared through `db.execute`, so no `event` row is added. No network."""
import json

import pytest

from brickwork.core.pipeline import StepFailed, StepNeedsKey, StepWait
from brickwork.core.sources import base, bricklink, brickset
from brickwork.core.sources.brickset import Brickset
from brickwork.core.sources.rebrickable import Rebrickable
from tests.app4 import coll, pair, world  # noqa: F401 (fixtures)
from tests.sources4 import Net, keyed, unkeyed
from tests.test_brickwork_pipeline import queue
from tests.test_brickwork_rebrickable import record, unplaced
from tests.test_brickwork_sources import brickset_row

RETRY = '2030-01-01T00:00:00Z'
CASES = [
    (lambda: base.WaitingForBudget(retry_at=RETRY), StepWait, 'waiting for budget', 'waiting for budget'),
    (lambda: base.SourceNotConfigured('no key'), StepNeedsKey, None, 'no key'),
    (lambda: base.SourceDisabled('disabled'), StepFailed, 'source_not_configured', 'disabled'),
    (lambda: base.KeyRejected('refused'), StepFailed, 'source_not_configured', 'refused'),
    (lambda: base.NotFoundAtSource('gone'), StepFailed, 'not_found', 'gone'),
    (lambda: base.InvalidReply('bad'), StepFailed, 'invalid_reply', 'bad'),
    (lambda: base.SourceError('plain'), StepFailed, 'source_error', 'plain'),
    (lambda: base.CatalogueNotLoaded('empty'), StepFailed, 'source_error', 'empty'),
    (lambda: base.RemoteBudgetExceeded(5), StepFailed, 'source_error', 'waiting for budget'),
]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    unkeyed(monkeypatch)
    monkeypatch.setattr(base, 'transport', lambda request: (_ for _ in ()).throw(AssertionError('network forbidden')))
    monkeypatch.setattr(base.time, 'sleep', lambda _: None)


def shape(error):
    return (type(error).__name__, getattr(error, 'code', None), getattr(error, 'message', None), getattr(error, 'retry_at', None), str(error))


@pytest.mark.parametrize('make, kind, code, message', CASES)
def test_every_source_failure_gives_the_same_step_outcome_in_bricklink_and_brickset(coll, world, monkeypatch, make, kind, code, message):
    def fail(self, *args, **kwargs):
        raise make()
    monkeypatch.setattr(bricklink.BrickLink, 'price', fail)
    job = queue(coll, world.keep, ['market_price'])
    with pytest.raises(Exception) as caught:
        bricklink.market_price(coll.db, {'id': job, 'item_id': world.keep}, {'name': 'market_price'})
    from_bricklink = shape(caught.value)
    monkeypatch.setattr(Brickset, 'refresh', fail)                                   # Brickset's own step, not the shared helper alone
    job = queue(coll, world.keep, ['metadata'])
    with pytest.raises(Exception) as caught_brickset:
        brickset.metadata(coll.db, {'id': job, 'item_id': world.keep}, {'name': 'metadata'})
    from_brickset = shape(caught_brickset.value)
    assert from_bricklink == from_brickset
    assert from_bricklink[0] == kind.__name__
    if kind is StepFailed:
        assert from_bricklink[1:3] == (code, message)
    elif kind is StepWait:
        assert from_bricklink[3] == RETRY and str(caught.value) == 'waiting for budget'
    else:
        assert from_bricklink[4] == message


def test_an_unexpected_error_passes_through_unchanged(coll, world, monkeypatch):
    error = ValueError('odd')
    assert base.step_error(error) is error

    def fail(self, *args, **kwargs):
        raise error
    monkeypatch.setattr(bricklink.BrickLink, 'price', fail)
    job = queue(coll, world.keep, ['market_price'])
    with pytest.raises(ValueError) as caught:
        bricklink.market_price(coll.db, {'id': job, 'item_id': world.keep}, {'name': 'market_price'})
    assert caught.value is error


def events(db):
    return db.execute('SELECT count(*) FROM main.event').fetchone()[0]


def rows(db, item, provider):
    return [tuple(r) for r in db.execute("SELECT provider, status, reason, evidence_json FROM item_provider_status WHERE item_id=? AND provider=?", (item, provider))]


def test_the_brickset_no_match_row_is_upserted_and_cleared_without_an_event(coll, world, monkeypatch):
    keyed(monkeypatch, 'brickset')
    other = {'status': 'success', 'matches': 1, 'sets': [brickset_row('2070', 1)]}
    mine = {'status': 'success', 'matches': 1, 'sets': [brickset_row('1000', 2)]}
    Brickset(coll.db, http=Net(other)).refresh([world.gate])
    assert rows(coll.db, world.gate, 'brickset') == [('brickset', 'unmatched', 'no_match', json.dumps({'brickset': '1000-2'}, sort_keys=True))]
    coll.sql("UPDATE item_provider_status SET checked_at='old' WHERE item_id=?", (world.gate,))
    before = events(coll.db)
    Brickset(coll.db, http=Net(other)).refresh([world.gate])
    assert len(rows(coll.db, world.gate, 'brickset')) == 1
    assert coll.db.execute('SELECT checked_at FROM item_provider_status WHERE item_id=?', (world.gate,)).fetchone()[0] != 'old'
    assert events(coll.db) == before
    Brickset(coll.db, http=Net(mine)).refresh([world.gate])
    assert rows(coll.db, world.gate, 'brickset') == []
    assert coll.db.execute("SELECT count(*) FROM main.event WHERE field LIKE '%provider_status%' OR entity_kind LIKE '%provider_status%' OR entity_id LIKE '%provider_status%'").fetchone()[0] == 0


def test_the_rebrickable_no_match_row_is_upserted_and_cleared_without_an_event(coll, monkeypatch):
    keyed(monkeypatch, 'rebrickable')
    brick = unplaced(coll)
    Rebrickable(coll.db, http=Net(record(ids=('3001', '3001b')))).part(brick)
    assert rows(coll.db, brick, 'bricklink') == [('bricklink', 'unmatched', 'no_match', json.dumps({'bricklink': ['3001', '3001b'], 'rebrickable': '3001'}, sort_keys=True))]
    coll.sql("UPDATE item_provider_status SET checked_at='old' WHERE item_id=?", (brick,))
    before = events(coll.db)
    Rebrickable(coll.db, http=Net(record(ids=()))).part(brick)
    assert rows(coll.db, brick, 'bricklink') == [('bricklink', 'unmatched', 'no_match', json.dumps({'bricklink': [], 'rebrickable': '3001'}, sort_keys=True))]
    assert coll.db.execute('SELECT checked_at FROM item_provider_status WHERE item_id=?', (brick,)).fetchone()[0] != 'old'
    assert events(coll.db) == before
    Rebrickable(coll.db, http=Net(record(ids=('3001',)))).part(brick)
    assert rows(coll.db, brick, 'bricklink') == []
    assert coll.db.execute("SELECT count(*) FROM main.event WHERE field LIKE '%provider_status%' OR entity_kind LIKE '%provider_status%' OR entity_id LIKE '%provider_status%'").fetchone()[0] == 0
