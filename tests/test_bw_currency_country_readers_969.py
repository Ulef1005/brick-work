"""#969: the display currency, the retail country, one item's retail data and the rate table each have one reader; the other readers answer
what the first-written copies answered. The copies below are the pre-refactor bodies, kept as the reference. Invented data."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import pytest

from brickwork.core import collection, currency, instructions, retail
from tests.app4 import app4, client, coll, pair, world  # noqa: F401 (fixtures)

TODAY = datetime(2026, 10, 17, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def today(monkeypatch):
    monkeypatch.setattr(retail, 'now', lambda: TODAY)
    monkeypatch.setattr(collection, 'now', lambda: TODAY)


def old_retail_display_currency(db):
    for key in ('display_currency', 'bricklink_currency'):
        row = db.execute('SELECT value FROM setting WHERE key=?', (key,)).fetchone()
        if row and row[0]:
            return row[0]
    return 'EUR'


def old_country(db):
    row = db.execute("SELECT value FROM setting WHERE key='retail_country'").fetchone()
    return row[0] if row and row[0] else 'DE'


def old_collection_retail(db, item_id):
    where = old_country(db)
    found = {}
    r = db.execute('''SELECT o.price,o.currency FROM price_current c JOIN price_observation o ON o.id=c.observation_id
        WHERE c.item_id=? AND c.guide='retail' AND c.slot='retail' AND c.region=? AND o.voided_at IS NULL''', (item_id, where)).fetchone()
    if r:
        found.update(price=r['price'], currency=r['currency'])
    for r in db.execute('''SELECT key,value FROM item_property WHERE item_id=? AND source='brickset'
            AND key IN ('dateFirstAvailable','dateLastAvailable')''', (item_id,)):
        found['first' if r['key'] == 'dateFirstAvailable' else 'last'] = (r['value'] or '')[:10] or None
    if not found:
        return None
    today = TODAY.date()
    try:
        last = datetime.fromisoformat(str(found.get('last'))[:10]).date() if found.get('last') else None
    except ValueError:
        last = None
    found['country'] = where
    found['status'] = (None if last is None else 'Retired' if last < today else 'Retiring' if last <= today + timedelta(days=183) else 'Available')
    return found


def old_exchange_rates(db):
    out = {'EUR': dict(per_eur=Decimal(1), as_of=None, source='fixed')}
    for r in db.execute('SELECT currency,per_eur,as_of,source FROM exchange_rate'):
        try:
            out[r[0]] = dict(per_eur=Decimal(r[1]), as_of=r[2], source=r[3])
        except InvalidOperation:
            continue
    return out


def put(coll, **settings):
    coll.sql('DELETE FROM setting WHERE key IN (?,?,?)', ('display_currency', 'bricklink_currency', 'retail_country'))
    for key, value in settings.items():
        coll.setting(key, value)


CURRENCY_STATES = [dict(), dict(display_currency='CHF'), dict(bricklink_currency='USD'), dict(display_currency='CHF', bricklink_currency='USD'),
                   dict(display_currency='', bricklink_currency='USD'), dict(display_currency='', bricklink_currency='')]


@pytest.mark.parametrize('state', CURRENCY_STATES)
def test_every_display_currency_reader_answers_the_same(coll, state):
    put(coll, **state)
    assert retail.display_currency(coll.db) == currency.display_currency(coll.db) == old_retail_display_currency(coll.db)


@pytest.mark.parametrize('state', [dict(), dict(retail_country='US'), dict(retail_country='XX'), dict(retail_country='')])
def test_every_retail_country_reader_answers_the_same(coll, state):
    put(coll, **state)
    assert retail.country(coll.db) == collection._retail_country(coll.db) == instructions.region_for(coll.db) == old_country(coll.db)


def seed(coll, *, price=True, dates=True, voided=False):
    keep = coll.item('sets', '1000-1')
    coll.project(keep)
    if price:
        coll.price(keep, '79.99', condition=None, guide='retail', slot='retail', region='DE', currency='EUR', source='brickset')
    if dates:
        coll.prop(keep, 'dateFirstAvailable', '2024-01-01T00:00:00Z')
        coll.prop(keep, 'dateLastAvailable', '2026-12-31T00:00:00Z')
    if voided:
        coll.sql('UPDATE price_observation SET voided_at=? WHERE item_id=?', ('2026-10-01T00:00:00.000Z', keep))
    return keep


@pytest.mark.parametrize('kind', dict(both={}, dates_only=dict(price=False), price_only=dict(dates=False), voided=dict(voided=True),
                                      nothing=dict(price=False, dates=False)))
def test_collection_retail_is_the_lookup_of_one_item(coll, kind):
    options = dict(both={}, dates_only=dict(price=False), price_only=dict(dates=False), voided=dict(voided=True),
                   nothing=dict(price=False, dates=False))[kind]
    keep = seed(coll, **options)
    for country in (None, 'US'):
        put(coll, **({'retail_country': country} if country else {}))
        new = collection.retail(coll.db, keep)
        assert new == old_collection_retail(coll.db, keep) == retail.lookup(coll.db, [keep]).get(keep)
    if kind == 'nothing':
        assert collection.retail(coll.db, keep) is None
    if kind == 'both':
        put(coll)
        assert collection.retail(coll.db, keep)['status'] == 'Retiring'


def test_the_exchange_rate_readers_agree_and_skip_a_malformed_rate(coll):
    assert collection.exchange_rates(coll.db) == currency.rates(coll.db) == old_exchange_rates(coll.db)
    coll.sql("INSERT INTO exchange_rate(currency,per_eur,as_of,source) VALUES('USD','1.10','2026-10-01','manual')")
    coll.sql("INSERT INTO exchange_rate(currency,per_eur,as_of,source) VALUES('XYZ','not a number','2026-10-01','manual')")
    new = collection.exchange_rates(coll.db)
    assert new == currency.rates(coll.db) == old_exchange_rates(coll.db)
    assert 'XYZ' not in new and new['USD']['per_eur'] == Decimal('1.10')
