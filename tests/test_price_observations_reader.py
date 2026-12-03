"""The observation reads of planning.price_details, planning.display_prices, planning.priced_items and valuation._quotes (P075 #980):
one fixture with a voided row, an errored row, two rows with the same stamp, a colourless row, a boxed row, an unparsable stamp and a
source with a freshness limit; the full outputs are pinned."""
from datetime import datetime, timezone

import pytest

from brickwork.core import collection, collection_prices, planning, valuation
from tests.app4 import app4, coll, pair, read, world  # noqa: F401  (the fixtures)
from tests.test_bw_prices import add_price

TODAY = datetime(2026, 10, 27, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def today(monkeypatch):
    for module in (collection, collection_prices, planning, valuation):
        monkeypatch.setattr(module, 'now', lambda: TODAY)


def build(coll):
    coll.sql("INSERT OR REPLACE INTO source_freshness(source,kind,max_age_days) VALUES('bricklink','prices',30)")
    part, red = coll.item('parts', '3023'), coll.colour('4')
    add_price(coll, part, colour=red, price='12', observed='2026-10-20T10:00:00+00:00')
    add_price(coll, part, colour=red, price='11', observed='2026-10-01T10:00:00+00:00', current=False)
    add_price(coll, part, colour=red, price='13', observed='2026-10-20T10:00:00+00:00', current=False)       # same stamp: the id breaks the tie
    add_price(coll, part, colour=red, price='99', observed='2026-10-25T10:00:00+00:00', voided='2026-10-26T00:00:00.000Z', current=False)
    add_price(coll, part, colour=red, price='98', observed='2026-10-24T10:00:00+00:00', error='blocked', current=False)
    add_price(coll, part, colour=red, condition='new', guide='sold', slot='boxed', price='500', observed='2026-10-10T10:00:00+00:00')
    add_price(coll, part, colour=red, condition='new', guide='stock', price='20', observed='not a date')
    add_price(coll, part, colour=red, source='rebrickable', guide='valuation', price='7', observed='2026-10-02T10:00:00+00:00', current=False)
    add_price(coll, part, colour=None, price='55', observed='2026-10-21T10:00:00+00:00')
    add_price(coll, part, colour=red, price='8', observed='2026-08-01T10:00:00+00:00', current=False)         # past the 30 days of its source
    add_price(coll, coll.item('parts', '3001'), colour=red, price='3', observed='2026-08-01T10:00:00+00:00')
    keep = coll.item('sets', '1000-1')
    add_price(coll, keep, price='60', observed='2026-10-09T08:00:00+00:00')
    add_price(coll, keep, price='62', observed='2026-10-09T08:00:00+00:00', current=False)
    add_price(coll, keep, condition='new', price='90', observed='2026-10-12T08:00:00+00:00')
    add_price(coll, keep, condition='new', guide='sold', slot='boxed', price='120', observed='2026-10-13T08:00:00+00:00')
    add_price(coll, keep, price='70', observed='2026-10-14T08:00:00+00:00', voided='2026-10-15T00:00:00.000Z', current=False)
    add_price(coll, keep, price='5', observed='2026-10-16T08:00:00+00:00', error='blocked', current=False)
    add_price(coll, keep, condition='new', guide='retail', source='brickset', price='50', observed='2026-10-01T08:00:00+00:00', current=False)
    add_price(coll, keep, condition=None, price='40', observed='garbage')
    return part, red, keep


def test_the_observation_reads_are_pinned(coll, world, read):
    part, red, keep = build(coll)
    facts = {}

    def ref(p):
        """The id of an observation; what the read decorated it with is collected in `facts`."""
        if p:
            facts[p['id']] = (p['item_id'], p['color_id'], p['condition'], p['guide'], p['slot'], p['price'], p['label'], p['age'], p['stale'], p['range'], p['legacy'])
            return p['id']

    with read() as db:
        details = {identity: planning.price_details(db, *identity) for identity in ((part, red), (part, None), (keep, None))}
        asked = [dict(item_id=part, color_id=red, kind='part', prices=[], condition='used'), dict(item_id=part, color_id=None, kind='part', prices=[]),
                 dict(item_id=keep, color_id=None, kind='set', prices=[], condition='new'), dict(item_id=keep, color_id=None, kind='set', prices=[])]
        shown = [dict(records=[ref(p) for p in r['price_records']], conditions=[ref(p) for p in r['condition_prices']],
                      display=ref(r['display_price']), boxed=ref(r['boxed_price'])) for r in planning.display_prices(db, asked)]
        priced = [(r['item_id'], r['color_id'], r['stale'], ref(r['display_price'])) for r in planning.priced_items(db)]
        quotes = {key: ref(q) for key, q in valuation._quotes(db, [dict(item_id=keep, condition_wanted=c) for c in ('used', 'new', None)]).items()}
    assert (part, red, keep) == (8, 4, 1)
    assert details == EXPECTED_DETAILS
    assert shown == EXPECTED_SHOWN
    assert priced == [(1, None, False, 1), (7, 4, True, 2), (8, None, False, 12), (8, 4, False, 6), (18, None, False, 3)]
    assert quotes == {(1, 'used'): 1, (1, None): 1, (1, 'new'): 17}
    assert facts == EXPECTED_FACTS


EXPECTED_FACTS = {
    1: (1, None, 'used', 'sold', None, '30.00', 'Used', '2026-10-26', False, 50.0, False),
    2: (7, 4, 'used', 'sold', None, '0.40', 'Used', '2026-10-26', False, 50.0, False),
    3: (18, None, 'used', 'sold', None, '2.00', 'Used', '2026-10-26', False, None, False),
    4: (8, 4, 'used', 'sold', None, '12', 'Used', '2026-10-20', False, None, False),
    5: (8, 4, 'used', 'sold', None, '11', 'Used', '2026-10-01', False, None, False),
    6: (8, 4, 'used', 'sold', None, '13', 'Used', '2026-10-20', False, None, False),
    8: (8, 4, 'used', 'sold', None, '98', 'Used', '2026-10-24', False, None, False),
    9: (8, 4, 'new', 'sold', 'boxed', '500', 'New · boxed', '2026-10-10', False, None, False),
    10: (8, 4, 'new', 'stock', None, '20', 'New listings', 'not a date', False, None, False),
    11: (8, 4, 'used', 'valuation', None, '7', 'Used', '2026-10-02', False, None, False),
    12: (8, None, 'used', 'sold', None, '55', 'Used', '2026-10-21', False, None, False),
    13: (8, 4, 'used', 'sold', None, '8', 'Used', '2026-08-01', True, None, False),
    15: (1, None, 'used', 'sold', None, '60', 'Used', '2026-10-09', False, None, False),
    16: (1, None, 'used', 'sold', None, '62', 'Used', '2026-10-09', False, None, False),
    17: (1, None, 'new', 'sold', None, '90', 'New', '2026-10-12', False, None, False),
    18: (1, None, 'new', 'sold', 'boxed', '120', 'With box', '2026-10-13', False, None, False),
    20: (1, None, 'used', 'sold', None, '5', 'Used', '2026-10-16', False, None, False),
    21: (1, None, 'new', 'retail', None, '50', 'New', '2026-10-01', False, None, False),
    22: (1, None, None, 'sold', None, '40', 'Price', 'garbage', False, None, False),
}

SET_RECORDS = [22, 1, 20, 18, 17, 16, 15, 21]
SET_CONDITIONS = [1, 17]
EXPECTED_SHOWN = [
    dict(records=[10, 8, 6, 4, 9, 11, 5, 13], conditions=[6, 10], display=6, boxed=None),
    dict(records=[12], conditions=[12], display=12, boxed=None),
    dict(records=SET_RECORDS, conditions=SET_CONDITIONS, display=17, boxed=18),
    dict(records=SET_RECORDS, conditions=SET_CONDITIONS, display=1, boxed=18),
]
MORE = ' · Count not recorded sold · Window not recorded'
EXPECTED_DETAILS = {
    (8, 4): dict(context='Plates', selected='Used · avg · €13.00', conditions=['Used · €13.00 · 20 Oct', 'New listings · €20.00 · Age not recorded'], groups=[
        dict(label='Market · BrickLink', quotes=[
            dict(label='New listings', head='€20.00 · listings', meta='Age not recorded · bricklink · eu'),
            dict(label='Used', head='€98.00 · avg', meta='24 Oct · bricklink · eu' + MORE + ' · blocked'),
            dict(label='Used', head='€13.00 · avg', meta='20 Oct · bricklink · eu' + MORE),
            dict(label='Used', head='€12.00 · avg', meta='20 Oct · bricklink · eu' + MORE),
            dict(label='New · boxed', head='€500.00 · avg', meta='10 Oct · bricklink · eu' + MORE),
            dict(label='Used', head='€11.00 · avg', meta='1 Oct · bricklink · eu' + MORE),
            dict(label='Used', head='€8.00 · avg', meta='1 Aug · stale · bricklink · eu' + MORE)]),
        dict(label='Other valuations', quotes=[dict(label='Used', head='€7.00 · valuation', meta='2 Oct · rebrickable · eu')])], empty=False),
    (8, None): dict(context='Plates', selected='Used · avg · €55.00', conditions=['Used · €55.00 · 21 Oct'], groups=[
        dict(label='Market · BrickLink', quotes=[dict(label='Used', head='€55.00 · avg', meta='21 Oct · bricklink · eu' + MORE)])], empty=False),
    (1, None): dict(context='1990', selected='Used · avg · €30.00', conditions=['Used · €30.00 · 26 Oct', 'New · €90.00 · 12 Oct'], groups=[
        dict(label='Market · BrickLink', quotes=[
            dict(label='Price', head='€40.00 · avg', meta='Age not recorded · bricklink · eu' + MORE),
            dict(label='Used', head='€30.00 · avg', meta='26 Oct · bricklink · 4 sold · Window not recorded', range=50.0, min='€25.00', max='€35.00',
                 aria='Minimum €25.00, average €30.00, maximum €35.00'),
            dict(label='Used', head='€5.00 · avg', meta='16 Oct · bricklink · eu' + MORE + ' · blocked'),
            dict(label='With box', head='€120.00 · avg', meta='13 Oct · bricklink · eu' + MORE),
            dict(label='New', head='€90.00 · avg', meta='12 Oct · bricklink · eu' + MORE),
            dict(label='Used', head='€62.00 · avg', meta='9 Oct · bricklink · eu' + MORE),
            dict(label='Used', head='€60.00 · avg', meta='9 Oct · bricklink · eu' + MORE)]),
        dict(label='Retail · Brickset', quotes=[dict(label='New', head='€50.00 · retail', meta='1 Oct · brickset · eu')])], empty=False),
}
