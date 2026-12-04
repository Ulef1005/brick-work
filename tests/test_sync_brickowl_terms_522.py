"""#522 slice 5: Brick Owl wish price and condition. Invented data against the stateful fake of
tests/test_sync_brickowl_run.py; no network and no real keys."""
import pytest

from brickwork.core import errors, sync
from brickwork.core.sources.base import WaitingForBudget
from brickwork.core.sync import brickowl_run  # noqa: F401
from tests.app4 import Coll, client  # noqa: F401
from tests.test_sync_brickowl_run import BrickOwl, count, db, have, pair, remote, rows_by  # noqa: F401
from tests.test_sync_brickowl_page import BASE, token  # noqa: F401
from tests.api2 import app4, call, coll, v2, validate, wire, world, write  # noqa: F401

LINK = dict(wishlist_id='8101', currency='EUR')


def lot(remote, number, lot_id='201', qty='1', price='12.500', full_con=None, con='used'):
    """One wishlist lot for the fake, with a price and condition (its `fail` answer)."""
    return dict(lot_id=str(lot_id), boid=remote.boids[number], type='Set', qty=str(qty), con=con, full_con=full_con,
                price=price, note=None, ids=[{'id': number, 'type': 'set_number'}])


def lots_reply(remote, *lots, times=3):
    """The next `wishlist/lots` reads answer with these lots."""
    remote.fail['wishlist/lots'] = [list(lots) for _ in range(times)]


def wish(db, number):
    return db.execute('SELECT * FROM main.wish WHERE item_id=? AND archived_at IS NULL',
                      (Coll(db).item('sets', number),)).fetchone()


def updates_of(remote):
    return [form for path, form in remote.calls if path == 'wishlist/update']


def test_pull_of_an_only_there_lot_places_price_currency_and_condition(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}      # one lot, only there
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='newc'))
    plan = sync.plan_pull(db, 'brickowl')
    assert plan['remote']['lots']['lists']['8101']['1000-3'][0]['price'] == '12.500'
    result = sync.apply_pull(db, plan['id'])
    assert result['counts']['wishes_added'] == 1
    placed = wish(db, '1000-3')
    assert placed['max_price'] == '12.50'                 # "12.500" -> two places
    assert placed['max_price_currency'] == 'EUR'          # the link currency
    assert placed['condition'] == 'new'                   # the lot's condition
    assert placed['quantity'] == 1


def test_a_null_price_places_no_price_and_no_currency(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price=None, full_con='usedc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    placed = wish(db, '1000-3')
    assert placed['max_price'] is None and placed['max_price_currency'] is None
    assert placed['condition'] == 'any'


def test_a_tiny_price_places_no_price_or_currency_but_a_condition(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='0.001', full_con='newc'))
    result = sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])   # a round to 0.00 is no price, not an error
    assert result['counts']['wishes_added'] == 1
    placed = wish(db, '1000-3')
    assert placed['max_price'] is None and placed['max_price_currency'] is None
    assert placed['condition'] == 'new'                         # the condition is still placed


def test_an_overlong_price_places_no_price_and_does_not_raise(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    long_price = '1' + '0' * 39 + '.5'                           # forty integer digits: not a price
    lots_reply(remote, lot(remote, '1000-3', price=long_price, full_con='usedc'))
    plan = sync.plan_pull(db, 'brickowl')
    assert plan['remote']['lots']['lists']['8101']['1000-3'][0]['price'] is None
    sync.apply_pull(db, plan['id'])                              # no price, no exception
    placed = wish(db, '1000-3')
    assert placed['max_price'] is None and placed['max_price_currency'] is None


def test_full_con_starting_with_new_maps_to_new_and_used_maps_to_any(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1], ['202', '1000-4', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', lot_id='201', full_con='newc'),
               lot(remote, '1000-4', lot_id='202', con='used', full_con='usedc'))
    assert sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])['counts']['wishes_added'] == 2
    assert wish(db, '1000-3')['condition'] == 'new'
    assert wish(db, '1000-4')['condition'] == 'any'


def test_a_created_lot_at_quantity_one_with_a_price_gets_one_priced_update(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='usedc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])      # the wish is now only here
    remote.lots['wanted'] = []
    lots_reply(remote)                                            # the wishlist is empty there
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    assert row['state'] == 'add' and row['send'] == 1 and row['calls'] == 2
    assert row['send_price'] == '12.50'
    sync.apply_send(db, send['id'])
    assert remote.paths().count('wishlist/create_lot') == 1
    assert len(updates_of(remote)) == 1
    assert updates_of(remote)[0]['maximum_price'] == '12.50'
    assert updates_of(remote)[0]['minimum_quantity'] == '1'
    assert 'minimum_condition' not in updates_of(remote)[0]


def test_a_price_in_another_currency_is_not_sent_and_is_noted(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 2]]}
    sync.link(db, 'brickowl', dict(LINK))                          # the link uses EUR
    lots_reply(remote, lot(remote, '1000-3', qty='2', price='12.500', full_con='usedc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    db.execute("UPDATE main.wish SET max_price_currency='USD' WHERE item_id=? AND archived_at IS NULL",
               (Coll(db).item('sets', '1000-3'),))
    db.commit()
    remote.lots['wanted'] = []
    lots_reply(remote)
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    assert row['terms_note'] == 'Price in USD, the link uses EUR: not sent'
    assert not row.get('send_price') and row['calls'] == 2
    sync.apply_send(db, send['id'])
    assert len(updates_of(remote)) == 1
    assert updates_of(remote)[0]['minimum_quantity'] == '2'
    assert 'maximum_price' not in updates_of(remote)[0]


def test_a_new_condition_is_noted_and_never_sent(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='newc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    remote.lots['wanted'] = []
    lots_reply(remote)
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    assert 'condition not sent' not in row.get('terms_note', '')
    assert row['send_price'] == '12.50'
    assert row['send_condition'] == 'newi'
    sync.apply_send(db, send['id'])
    assert len(updates_of(remote)) == 1
    assert updates_of(remote)[0]['maximum_price'] == '12.50'
    assert updates_of(remote)[0]['minimum_condition'] == 'newi'


@pytest.mark.parametrize('condition', ['used', 'any', None])
def test_used_any_and_no_condition_send_no_condition_and_no_note(db, remote, condition):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='usedc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    db.execute("UPDATE main.wish SET condition=? WHERE item_id=? AND archived_at IS NULL",
               (condition, Coll(db).item('sets', '1000-3')))
    db.commit()
    remote.lots['wanted'] = []
    lots_reply(remote)
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    if condition == 'used':
        assert row['terms_note'] == 'Brick Owl has no used-only minimum: condition not sent'
    else:
        assert 'terms_note' not in row
    assert 'send_condition' not in row
    sync.apply_send(db, send['id'])
    assert len(updates_of(remote)) == 1
    assert 'minimum_condition' not in updates_of(remote)[0]


def test_send_price_text_rounds_and_refuses():
    assert brickowl_run.send_price_text('12.5000') == '12.50'
    assert brickowl_run.send_price_text('12.1234') == '12.123'
    assert brickowl_run.send_price_text(7) == '7.00'
    assert brickowl_run.send_price_text('0') is None
    assert brickowl_run.send_price_text('0.0004') is None
    assert brickowl_run.send_price_text(float('inf')) is None
    with pytest.raises(ValueError):
        brickowl_run.send_price_text('abc')
    with pytest.raises(ValueError):
        brickowl_run.send_price_text('12345678901234567890123456789')


def test_a_four_place_price_on_a_new_wish_is_sent_rounded(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='usedc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    db.execute("UPDATE main.wish SET max_price='12.5000' WHERE item_id=? AND archived_at IS NULL",
               (Coll(db).item('sets', '1000-3'),))
    db.commit()
    remote.lots['wanted'] = []
    lots_reply(remote)
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    assert row['send_price'] == '12.50'
    sync.apply_send(db, send['id'])
    assert updates_of(remote)[0]['maximum_price'] == '12.50'


def test_a_zero_price_is_noted_and_the_lot_is_still_created(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='usedc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    db.execute("UPDATE main.wish SET max_price='0' WHERE item_id=? AND archived_at IS NULL",
               (Coll(db).item('sets', '1000-3'),))
    db.commit()
    remote.lots['wanted'] = []
    lots_reply(remote)
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    assert 'Price 0 is not sent' in row['terms_note']
    assert not row.get('send_price')
    sync.apply_send(db, send['id'])
    assert remote.paths().count('wishlist/create_lot') == 1
    assert not updates_of(remote)      # no price, no condition, one lot: no follow-up update


def test_an_unreadable_price_is_noted_and_the_lot_is_still_created(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='usedc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    db.execute("UPDATE main.wish SET max_price='abc' WHERE item_id=? AND archived_at IS NULL",
               (Coll(db).item('sets', '1000-3'),))
    db.commit()
    remote.lots['wanted'] = []
    lots_reply(remote)
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    assert 'Price not readable: not sent' in row['terms_note']
    assert not row.get('send_price')
    sync.apply_send(db, send['id'])
    assert remote.paths().count('wishlist/create_lot') == 1
    assert not updates_of(remote)      # no price, no condition, one lot: no follow-up update


def test_equal_counts_with_different_prices_are_same_and_make_no_call(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    item = Coll(db).item('sets', '1000-3')
    Coll(db).add_wish(item)
    db.execute("UPDATE main.wish SET max_price='20.00', max_price_currency='EUR' WHERE item_id=? AND archived_at IS NULL", (item,))
    db.commit()
    sync.link(db, 'brickowl', dict(LINK))
    priced = lot(remote, '1000-3', price='12.50', full_con='usedc')     # a different price there
    lots_reply(remote, priced)
    pull = sync.plan_pull(db, 'brickowl')
    assert not [r for r in pull['rows'] if r['kind'] == 'wanted']
    assert pull['summary']['wanted']['same'] == 1
    lots_reply(remote, priced)
    send = sync.plan_send(db, 'brickowl')
    assert not [r for r in send['rows'] if r['kind'] == 'wanted']
    sync.apply_send(db, send['id'])
    assert 'wishlist/update' not in remote.paths()


def test_several_lots_of_one_set_carry_no_terms_and_are_noted(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1], ['202', '1000-3', 2]]}
    sync.link(db, 'brickowl', dict(LINK))
    several = (lot(remote, '1000-3', lot_id='201', qty='1', price='12.50', full_con='newc'),
               lot(remote, '1000-3', lot_id='202', qty='2', price='20.00', full_con='usedc'))
    lots_reply(remote, *several)
    result = sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    assert result['counts']['wishes_added'] == 1
    placed = wish(db, '1000-3')
    assert placed['quantity'] == 3 and placed['max_price'] is None and placed['max_price_currency'] is None
    db.execute("UPDATE main.wish SET quantity=4 WHERE item_id=? AND archived_at IS NULL", (Coll(db).item('sets', '1000-3'),))
    db.commit()
    lots_reply(remote, *several)
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    assert row['terms_note'] == 'Several lots of this set in this wishlist: price and condition are not compared'
    assert 'send_price' not in row


def test_a_pull_of_several_lots_notes_the_row_and_has_no_terms(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1], ['202', '1000-3', 2]]}
    sync.link(db, 'brickowl', dict(LINK))
    several = (lot(remote, '1000-3', lot_id='201', qty='1', price='12.50', full_con='newc'),
               lot(remote, '1000-3', lot_id='202', qty='2', price='20.00', full_con='usedc'))
    lots_reply(remote, *several)
    plan = sync.plan_pull(db, 'brickowl')
    row = next(r for r in plan['rows'] if r['kind'] == 'wanted')
    assert row['terms_note'] == 'Several lots of this set in this wishlist: price and condition are not compared'
    result = sync.apply_pull(db, plan['id'])
    assert result['counts']['wishes_added'] == 1
    placed = wish(db, '1000-3')
    assert placed['quantity'] == 3 and placed['max_price'] is None and placed['max_price_currency'] is None
    assert placed['condition'] == 'any'


def test_link_currency_keeps_the_stored_one_and_takes_the_setting(db, remote):
    assert sync.link_currency(db, {}) == 'EUR'                                 # default when unset
    db.execute("INSERT OR REPLACE INTO main.setting(key, value) VALUES('bricklink_currency', 'USD')")
    db.commit()
    assert sync.link_currency(db, {}) == 'USD'                                 # the bricklink_currency setting
    assert sync.link_currency(db, {'currency': 'GBP'}) == 'GBP'
    link = sync.link(db, 'brickowl', dict(wishlist_id='8101', currency='USD'))['link']
    assert link['currency'] == 'USD'
    kept = sync.link(db, 'brickowl', {})['link']                                # a save with no currency
    assert kept['currency'] == 'USD'
    assert sync.link_currency(db, kept) == 'USD'
    with pytest.raises(errors.ValidationFailed, match='currency the app knows'):
        sync.link(db, 'brickowl', dict(wishlist_id='8102', currency='ZZZ'))


def test_api_put_link_currency(v2, pair, remote, db):
    # A currency chosen on the link is stored and read back through the v2 API.
    sync.link(db, 'brickowl', dict(wishlist_id='8101', currency='EUR'))
    shown = call(v2, '/sync/brickowl')
    assert shown.status_code == 200, shown.json
    assert shown.json['data']['link']['currency'] == 'EUR'
    # A v2 link write that leaves the field out keeps the stored currency.
    kept = write(v2, '/sync/brickowl/link', 'put', dict(wishlist_id='8101'))
    assert kept.status_code == 200, kept.json
    assert kept.json['data']['link']['currency'] == 'EUR'
    # An unknown currency is refused the way a ValidationFailed is (422/400).
    bad = write(v2, '/sync/brickowl/link', 'put', dict(wishlist_id='8101', currency='ZZZ'))
    assert bad.status_code in (400, 422), bad.json


def test_other_sources_keep_their_row_keys_and_have_no_terms(db):
    # the row keys of the Brickset/Rebrickable field tests, without the four new wish-term keys
    fields = {'key', 'kind', 'item_id', 'number', 'name', 'remote_no', 'remote', 'here',
              'baseline_remote', 'baseline_here', 'kept', 'kept_gone'}      # kept_gone: #798
    added = {'here_price', 'here_currency', 'here_condition', 'terms_note'}
    for source in ('rebrickable', 'brickset'):
        fetched = dict(owned={}, wanted={'1000-3': 1}, lists=None, ids={}, names={})
        rows, _ = sync._compare(db, source, {}, fetched)
        assert [r for r in rows if r['kind'] == 'wanted']
        assert all(set(r) == fields and not (set(r) & added) for r in rows)
        baseline = sync._baseline(db, dict(source=source, link={}, remote=fetched, rows=rows), 'default')
        assert not (set(baseline) & {'terms', 'price', 'max_price', 'max_price_currency'})


def test_terms_retry_after_failed_update_sends_terms_on_the_existing_lot(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='newc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])      # the wish is now only here, with a price and a condition
    remote.lots['wanted'] = []
    lots_reply(remote)                                            # nothing there: the send creates a lot
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    assert row['send_price'] == '12.50' and row['send_condition'] == 'newi'
    remote.fail['wishlist/update'] = [OSError('cut off')]          # the create lands, the priced follow-up does not
    first = sync.apply_send(db, send['id'])
    assert {r['key']: r['result'] for r in first['rows']}[row['key']] == 'failed'
    assert remote.held('wanted', '1000-3') == 1
    held = sync.load_plan(db, send['id'], 'send')
    assert held['state']['terms_pending'][row['key']] == 'first'
    lots_reply(remote, lot(remote, '1000-3', lot_id=str(remote.next_id), price=None))   # the created lot is read at the target quantity
    remote.fail['wishlist/update'] = [{'status': 'Success'}]
    second = sync.apply_send(db, send['id'])
    assert {r['key']: r['result'] for r in second['rows']}[row['key']] == 'sent'
    terms = updates_of(remote)[-1]
    assert terms['maximum_price'] == '12.50'
    assert terms['minimum_condition'] == 'newi'
    assert row['key'] not in sync.load_plan(db, send['id'], 'send')['state'].get('terms_pending', {})


def test_pause_before_the_create_leaves_no_terms_marker(db, remote, monkeypatch):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='newc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])      # the wish is now only here, with a price and a condition
    remote.lots['wanted'] = []
    lots_reply(remote)                                            # nothing there: the send would create a lot
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    assert row['send_price'] == '12.50' and row['send_condition'] == 'newi'

    real_create = brickowl_run.BrickOwl.create_wishlist_lot
    calls = []

    def out_of_budget(self, *args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            raise WaitingForBudget(retry_at=None)                 # the budget stops us before any create goes out
        return real_create(self, *args, **kwargs)                 # a later attempt may create normally

    monkeypatch.setattr(brickowl_run.BrickOwl, 'create_wishlist_lot', out_of_budget)
    first = sync.apply_send(db, send['id'])
    assert {r['key']: r['result'] for r in first['rows']}[row['key']] == 'paused'
    held = sync.load_plan(db, send['id'], 'send')
    assert row['key'] not in held['state'].get('terms_pending', {})
    assert row['key'] not in held['state'].get('terms_created', {})

    remote.lots['wanted'] = [['201', '1000-3', 1]]                # someone else adds the lot while we are paused
    lots_reply(remote, lot(remote, '1000-3', lot_id='201', price=None))
    before = len(updates_of(remote))
    second = sync.apply_send(db, send['id'])
    assert {r['key']: r['result'] for r in second['rows']}[row['key']] == 'unchanged'
    assert len(updates_of(remote)) == before                      # no terms sent to a lot we did not create
    assert not [u for u in updates_of(remote) if 'maximum_price' in u or 'minimum_condition' in u]


def test_failure_after_the_create_keeps_the_marker_for_the_retry(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='newc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    remote.lots['wanted'] = []
    lots_reply(remote)
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    remote.fail['wishlist/update'] = [OSError('cut off')]         # the create lands, the priced follow-up does not
    first = sync.apply_send(db, send['id'])
    assert {r['key']: r['result'] for r in first['rows']}[row['key']] == 'failed'
    assert remote.held('wanted', '1000-3') == 1
    held = sync.load_plan(db, send['id'], 'send')
    assert held['state']['terms_pending'][row['key']] == 'first'
    assert held['state']['terms_created'][row['key']] is True
    lots_reply(remote, lot(remote, '1000-3', lot_id=str(remote.next_id), price=None))
    remote.fail['wishlist/update'] = [{'status': 'Success'}]
    second = sync.apply_send(db, send['id'])
    assert {r['key']: r['result'] for r in second['rows']}[row['key']] == 'sent'
    terms = updates_of(remote)[-1]
    assert terms['maximum_price'] == '12.50' and terms['minimum_condition'] == 'newi'
    after = sync.load_plan(db, send['id'], 'send')['state']
    assert row['key'] not in after.get('terms_pending', {})
    assert row['key'] not in after.get('terms_created', {})


def test_terms_marker_left_by_a_death_while_writing_is_sent_on_retry(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='newc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    remote.lots['wanted'] = []
    lots_reply(remote)
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    remote.lots['wanted'] = [['201', '1000-3', 1]]                # the create arrived before the process died
    lots_reply(remote, lot(remote, '1000-3', lot_id='201', price=None))
    plan = sync.load_plan(db, send['id'], 'send')
    plan['state']['writing'] = True
    plan['state']['terms_pending'] = {row['key']: 'first'}        # left by a killed process after its create went out
    plan['state']['terms_created'] = {row['key']: True}
    sync._store_plan(db, plan)
    remote.fail['wishlist/update'] = [{'status': 'Success'}]
    result = sync.apply_send(db, send['id'])
    assert {r['key']: r['result'] for r in result['rows']}[row['key']] == 'sent'
    terms = updates_of(remote)[-1]
    assert terms['maximum_price'] == '12.50' and terms['minimum_condition'] == 'newi'
    assert row['key'] not in sync.load_plan(db, send['id'], 'send')['state']['terms_pending']


def test_a_marker_without_an_issued_create_leaves_the_lot_alone(db, remote):
    # round 4, finding 2: a process killed before its create went out; the one lot there now is someone else's
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='newc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    remote.lots['wanted'] = []
    lots_reply(remote)
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    remote.lots['wanted'] = [['301', '1000-3', 1]]                # added by hand on Brick Owl
    lots_reply(remote, lot(remote, '1000-3', lot_id='301', price='99.00'))
    plan = sync.load_plan(db, send['id'], 'send')
    plan['state']['writing'] = True                               # the lots are read again on retry
    plan['state']['terms_pending'] = {row['key']: 'first'}        # no terms_created entry: no create was issued
    sync._store_plan(db, plan)
    before = len(updates_of(remote))
    result = sync.apply_send(db, send['id'])
    assert {r['key']: r['result'] for r in result['rows']}[row['key']] in ('unchanged', 'sent')
    assert all('maximum_price' not in u for u in updates_of(remote)[before:])
    assert row['key'] not in sync.load_plan(db, send['id'], 'send')['state'].get('terms_pending', {})


def test_a_create_whose_reply_is_lost_keeps_the_terms_owed(db, remote):
    # round 4, finding 1: the create reached Brick Owl but its reply did not come back
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='newc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    remote.lots['wanted'] = []
    lots_reply(remote)
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    remote.fail['wishlist/create_lot'] = [OSError('the reply was lost')]
    first = sync.apply_send(db, send['id'])
    assert {r['key']: r['result'] for r in first['rows']}[row['key']] == 'failed'
    held = sync.load_plan(db, send['id'], 'send')['state']
    assert held['terms_pending'][row['key']] == 'first' and held['terms_created'][row['key']] is True
    remote.lots['wanted'] = [['777', '1000-3', 1]]                # the lot the lost create made
    lots_reply(remote, lot(remote, '1000-3', lot_id='777', price=None))
    remote.fail['wishlist/update'] = [{'status': 'Success'}]
    second = sync.apply_send(db, send['id'])
    assert {r['key']: r['result'] for r in second['rows']}[row['key']] == 'sent'
    terms = updates_of(remote)[-1]
    assert terms['maximum_price'] == '12.50' and terms['minimum_condition'] == 'newi'


def test_a_price_over_nine_digits_is_not_readable():
    import pytest as _pytest
    from brickwork.core.sync.brickowl_run import send_price_text
    assert send_price_text('999999999.5') == '999999999.50'
    with _pytest.raises(ValueError):
        send_price_text('1000000000')


def test_a_first_send_never_puts_its_terms_on_a_lot_that_is_already_there(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='newc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    remote.lots['wanted'] = []
    lots_reply(remote)
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    remote.lots['wanted'] = [['201', '1000-3', 1]]                # someone made the lot at Brick Owl after the plan
    lots_reply(remote, lot(remote, '1000-3', lot_id='201', price=None))
    plan = sync.load_plan(db, send['id'], 'send')
    plan['state']['writing'] = True                               # the lots are read again, but no terms are owed from an earlier attempt
    sync._store_plan(db, plan)
    before = len(updates_of(remote))
    result = sync.apply_send(db, send['id'])
    assert {r['key']: r['result'] for r in result['rows']}[row['key']] == 'unchanged'
    assert len(updates_of(remote)) == before                     # their lot keeps its own terms
    assert row['key'] not in sync.load_plan(db, send['id'], 'send')['state'].get('terms_pending', {})


def test_terms_sent_is_recorded_when_the_retry_sends_them(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='newc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])      # a priced wish, only here
    remote.lots['wanted'] = []
    lots_reply(remote)
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    remote.fail['wishlist/update'] = [OSError('cut off')]          # the create lands, the priced follow-up does not
    first = sync.apply_send(db, send['id'])
    assert {r['key']: r['result'] for r in first['rows']}[row['key']] == 'failed'
    assert row['key'] not in sync.load_plan(db, send['id'], 'send')['state'].get('terms_sent', {})
    lots_reply(remote, lot(remote, '1000-3', lot_id=str(remote.next_id), price=None))
    remote.fail['wishlist/update'] = [{'status': 'Success'}]
    second = sync.apply_send(db, send['id'])
    assert {r['key']: r['result'] for r in second['rows']}[row['key']] == 'sent'
    after = sync.load_plan(db, send['id'], 'send')['state']
    assert after['terms_sent'][row['key']] is True                 # the terms-only update really went out
    assert row['key'] not in after.get('terms_pending', {})
    assert row['key'] not in after.get('terms_note', {})


def test_a_retry_with_several_lots_notes_the_terms_instead_of_claiming_them(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='newc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    db.execute("UPDATE main.wish SET quantity=3 WHERE item_id=? AND archived_at IS NULL", (Coll(db).item('sets', '1000-3'),))
    db.commit()
    remote.lots['wanted'] = []
    lots_reply(remote)
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    assert row['send'] == 3 and row['send_price'] == '12.50'
    remote.fail['wishlist/update'] = [OSError('cut off')]          # create lands, priced follow-up does not
    first = sync.apply_send(db, send['id'], [row['key']])          # here and there both changed: tick it explicitly
    assert {r['key']: r['result'] for r in first['rows']}[row['key']] == 'failed'
    held = sync.load_plan(db, send['id'], 'send')
    assert held['state']['terms_pending'][row['key']] == 'first'
    assert held['state']['terms_created'][row['key']] is True
    remote.lots['wanted'] = [['211', '1000-3', 1], ['212', '1000-3', 1]]   # two lots of the set on the retry
    lots_reply(remote, lot(remote, '1000-3', lot_id='211', qty='1', price=None),
               lot(remote, '1000-3', lot_id='212', qty='1', price=None))
    plan = sync.load_plan(db, send['id'], 'send')
    plan['state']['writing'] = True                                # the lots are read again on the retry
    sync._store_plan(db, plan)
    before = len([u for u in updates_of(remote) if 'maximum_price' in u or 'minimum_condition' in u])
    remote.fail['wishlist/update'] = [{'status': 'Success'}]
    result = sync.apply_send(db, send['id'], [row['key']])
    got = {r['key']: r for r in result['rows']}
    assert got[row['key']]['result'] == 'sent'                     # the quantity update still goes out
    assert got[row['key']]['detail'] == 'Price and condition not sent: this set has several lots there, and the retry cannot tell which one to update.'
    assert len([u for u in updates_of(remote) if 'maximum_price' in u or 'minimum_condition' in u]) == before   # no terms on the retry
    after = sync.load_plan(db, send['id'], 'send')['state']
    for name in ('terms_sent', 'terms_pending', 'terms_created', 'terms_note'):
        assert row['key'] not in after.get(name, {})


def test_a_retry_with_no_lot_notes_that_the_terms_were_not_sent(db, remote):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='newc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    remote.lots['wanted'] = []
    lots_reply(remote)
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    assert row['send_price'] == '12.50'
    plan = sync.load_plan(db, send['id'], 'send')
    plan['state']['terms_pending'] = {row['key']: 'retry'}        # a lost follow-up whose retry finds no lot at all
    plan['state']['terms_created'] = {row['key']: True}
    plan['state']['lots'] = dict(owned={}, wanted={}, lists={'8101': {}})
    for r in plan['rows']:                                         # nothing to delete or create: no step carries the terms
        if r['key'] == row['key']:
            r['send'] = 0
    sync._store_plan(db, plan)
    result = sync.apply_send(db, send['id'], [row['key']])
    got = {r['key']: r for r in result['rows']}
    assert got[row['key']]['result'] == 'unchanged'
    assert got[row['key']]['detail'] == 'Price and condition not sent: the retry found no single lot to send them to.'
    after = sync.load_plan(db, send['id'], 'send')['state']
    assert row['key'] not in after.get('terms_sent', {})
    for name in ('terms_pending', 'terms_created', 'terms_note'):
        assert row['key'] not in after.get(name, {})


def test_plan_pull_of_a_remote_without_lots_adds_no_note(db):
    Coll(db).add_wish(Coll(db).item('sets', '1000-3'))             # a wanted row here, nothing there
    sync.link(db, 'brickowl', dict(LINK))
    fetched = dict(owned={}, wanted={}, lists={'8101': {}}, ids={})  # no lots key at all
    plan = sync.plan_pull(db, 'brickowl', fetched=(None, dict(LINK), fetched))
    row = next(r for r in plan['rows'] if r['kind'] == 'wanted')
    assert 'terms_note' not in row


def test_row_lots_raises_for_a_missing_kind():
    with pytest.raises(KeyError):
        brickowl_run.row_lots({'owned': {}}, dict(kind='wanted', wishlist_id=None, remote_no='1000-3'))


def test_plan_pull_with_empty_lots_does_not_raise(db):
    Coll(db).add_wish(Coll(db).item('sets', '1000-3'))             # a wanted row here, nothing there
    sync.link(db, 'brickowl', dict(LINK))
    fetched = dict(owned={}, wanted={}, lists={'8101': {}}, ids={}, lots={})
    plan = sync.plan_pull(db, 'brickowl', fetched=(None, dict(LINK), fetched))
    assert [r for r in plan['rows'] if r['kind'] == 'wanted']


def test_choose_post_with_the_stored_unknown_currency_saves(client, remote, pair, db):
    link = sync._setting(db, 'brickowl', 'link', {})
    sync._put(db, 'brickowl', 'link', dict(link, currency='ZZZ'))      # a stored code with no rate: link() refuses it as a new choice
    db.commit()
    csrf = token(client)
    response = client.post(BASE + '/choose', data={'csrf_token': csrf, 'owned_dir': 'both', 'wishlist_dir': 'both', 'currency': 'ZZZ', 'start': '0'}, follow_redirects=True)
    body = response.get_data(as_text=True)
    assert 'Saved.' in body and 'Choose a currency the app knows' not in body
    assert sync._setting(db, 'brickowl', 'link', {}).get('currency') == 'ZZZ'


def test_link_still_refuses_a_new_unknown_currency(db):
    with pytest.raises(errors.ValidationFailed, match='currency the app knows'):
        sync.link(db, 'brickowl', dict(wishlist_id='8101', currency='ZZZ'))


def test_money_exact_keeps_third_decimal_without_changing_default():
    from brickwork.web.sync_site import _money
    assert _money('12.1234', 'EUR') == '€12.12'
    assert _money('12.123', 'EUR', exact=True) == '€12.123'
    assert _money('12.123', 'USD', exact=True) == 'USD 12.123'
    assert _money('12.50', 'EUR', exact=True) == '€12.50'
    assert _money('40.00', 'EUR', exact=True) == '€40'


def test_preview_shows_three_decimal_send_price(client, remote, pair, db):
    from brickwork.core.sync import run as sync_run
    csrf = token(client)
    saved = client.post(BASE + '/choose', data={'csrf_token': csrf, 'owned_dir': 'both', 'wishlist_dir': 'both', 'currency': 'EUR', 'start': '0',
                                                      'wishlist_id': ['8101'], 'wish_list:8101': 'default'}, follow_redirects=True)
    assert 'Saved.' in saved.get_data(as_text=True)
    item = Coll(db).item('sets', '1000-3')
    Coll(db).add_wish(item)
    db.execute("UPDATE main.wish SET max_price='12.1234', max_price_currency='EUR' WHERE item_id=? AND archived_at IS NULL", (item,))
    db.commit()
    remote.lots = {'owned': [], 'wanted': []}
    lots_reply(remote, times=6)
    run = sync_run.start(db, source='brickowl')
    response = client.get(BASE + f"/run/{run['id']}/preview")
    assert response.status_code == 200
    assert '€12.123' in response.get_data(as_text=True)


@pytest.mark.parametrize(('stored_price', 'expected_note'), [
    ('0', 'Price 0 is not sent'),
    ('0.0001', 'Price 0.0001 is not sent'),      # #1232: a positive price names its own value, not 0
    ('-1', 'Price not readable: not sent'),
    ('NaN', 'Price not readable: not sent'),
    ('Infinity', 'Price not readable: not sent'),
])
def test_zero_tiny_negative_and_non_finite_price_notes(db, remote, stored_price, expected_note):
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='usedc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    db.execute("UPDATE main.wish SET max_price=? WHERE item_id=? AND archived_at IS NULL",
               (stored_price, Coll(db).item('sets', '1000-3')))
    db.commit()
    remote.lots['wanted'] = []
    lots_reply(remote)
    send = sync.plan_send(db, 'brickowl')
    row = next(r for r in send['rows'] if r['kind'] == 'wanted')
    assert expected_note in row['terms_note']
    assert not row.get('send_price')


def _owed_send(db, remote):
    """A wish 1000-3 with a price, no lot there: the send plan creates one and owes its terms."""
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='newc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    remote.lots['wanted'] = []
    lots_reply(remote)
    send = sync.plan_send(db, 'brickowl')
    return send, next(r for r in send['rows'] if r['kind'] == 'wanted')


@pytest.mark.parametrize('refusal', [{'error': {'status': 'Not allowed'}}, {'error': 'Invalid API key'}, {'status': 'Failed'}])
def test_a_refused_create_leaves_no_mark_and_a_retry_leaves_a_hand_added_lot_alone(db, remote, refusal):
    # #821, point 3: a create Brick Owl refused made no lot, so no terms are owed to whatever lot is there later
    send, row = _owed_send(db, remote)
    remote.fail['wishlist/create_lot'] = [refusal]
    first = sync.apply_send(db, send['id'])
    assert {r['key']: r['result'] for r in first['rows']}[row['key']] in ('failed', 'key_rejected')
    assert row['key'] not in sync.load_plan(db, send['id'], 'send')['state'].get('terms_created', {})
    remote.lots['wanted'] = [['301', '1000-3', 1]]                # added by hand on Brick Owl
    lots_reply(remote, lot(remote, '1000-3', lot_id='301', price='99.00'))
    before = len(updates_of(remote))
    sync.apply_send(db, send['id'])
    assert all('maximum_price' not in u for u in updates_of(remote)[before:])


def test_a_death_inside_the_create_call_finds_the_mark_stored_and_the_retry_sends_the_terms(db, remote):
    # #821, point 4: the mark is on disk before the create goes out, so a process killed inside the call still owes the terms
    send, row = _owed_send(db, remote)

    class Died(BaseException):
        pass

    real = type(remote).__call__

    def dies_on_create(self, request):
        if request.full_url.endswith('/wishlist/create_lot'):
            self.lots['wanted'].append(['201', '1000-3', 1])      # the create arrived, then the process died
            raise Died()
        return real(self, request)

    type(remote).__call__, saved = dies_on_create, real
    try:
        with pytest.raises(Died):
            sync.apply_send(db, send['id'])
    finally:
        type(remote).__call__ = saved
    stored = sync.load_plan(db, send['id'], 'send')['state']
    assert stored['terms_created'].get(row['key']) is True and stored.get('writing') is True
    lots_reply(remote, lot(remote, '1000-3', lot_id='201', price=None))
    remote.fail['wishlist/update'] = [{'status': 'Success'}]
    result = sync.apply_send(db, send['id'])
    assert {r['key']: r['result'] for r in result['rows']}[row['key']] == 'sent'
    terms = updates_of(remote)[-1]
    assert terms['maximum_price'] == '12.50' and terms['minimum_condition'] == 'newi'


def test_a_create_refused_before_its_request_leaves_no_mark_on_disk(db, remote, monkeypatch):
    # #821 review: an id the client refuses to send (ValueError) makes no lot, and the cleared mark is stored at once
    from brickwork.core.sync import brickowl_run
    send, row = _owed_send(db, remote)
    stored = []

    def refuse(self, *args, **kwargs):
        stored.append(dict(sync.load_plan(db, send['id'], 'send')['state'].get('terms_created') or {}))
        raise ValueError('invalid boid')

    monkeypatch.setattr(brickowl_run.BrickOwlUser, 'create_wishlist_lot', refuse)
    real_clear = brickowl_run.BrickOwlUser._clear_mark

    def clear_then_read(self, issued, key):
        real_clear(self, issued, key)
        stored.append(dict(sync.load_plan(db, send['id'], 'send')['state'].get('terms_created') or {}))

    monkeypatch.setattr(brickowl_run.BrickOwlUser, '_clear_mark', clear_then_read)
    sync.apply_send(db, send['id'])
    assert stored == [{row['key']: True}, {}]      # on disk before the call, cleared on disk right after the refusal


def test_an_owned_create_stores_no_mark(db, remote):
    remote.lots = {'owned': [], 'wanted': []}
    sync.link(db, 'brickowl', dict(LINK))
    have(db, '1000-2', 1)      # owned here only: the send creates a collection lot
    lots_reply(remote)
    send = sync.plan_send(db, 'brickowl')
    assert any(r['kind'] == 'owned' and r['tickable'] for r in send['rows'])
    sync.apply_send(db, send['id'])
    assert 'collection/create_lot' in remote.paths()      # an owned create really went out
    assert not sync.load_plan(db, send['id'], 'send')['state'].get('terms_created')


@pytest.mark.parametrize('reply', [{}, [], '"OK"'])      # '"OK"' is a JSON string body
def test_a_create_reply_without_a_status_keeps_the_mark(db, remote, reply):
    # whether a lot was made is not known, so the terms stay owed
    send, row = _owed_send(db, remote)
    remote.fail['wishlist/create_lot'] = [reply]
    sync.apply_send(db, send['id'])
    assert sync.load_plan(db, send['id'], 'send')['state']['terms_created'].get(row['key']) is True


def test_a_price_note_for_a_tiny_stored_price_stays_short(db, remote):      # #1232
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='usedc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    db.execute("UPDATE main.wish SET max_price=? WHERE item_id=? AND archived_at IS NULL",
               ('0.' + '0' * 100000 + '1', Coll(db).item('sets', '1000-3')))
    db.commit()
    remote.lots['wanted'] = []
    lots_reply(remote)
    row = next(r for r in sync.plan_send(db, 'brickowl')['rows'] if r['kind'] == 'wanted')
    assert row['terms_note'] == 'Price below 0.000000000001 is not sent'


def test_a_price_note_never_rounds_up_to_a_value_that_is_sent(db, remote):      # round 2 of the #1232 review
    remote.lots = {'owned': [], 'wanted': [['201', '1000-3', 1]]}
    sync.link(db, 'brickowl', dict(LINK))
    lots_reply(remote, lot(remote, '1000-3', price='12.500', full_con='usedc'))
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    db.execute("UPDATE main.wish SET max_price='0.00049999999999995' WHERE item_id=? AND archived_at IS NULL", (Coll(db).item('sets', '1000-3'),))
    db.commit()
    remote.lots['wanted'] = []
    lots_reply(remote)
    row = next(r for r in sync.plan_send(db, 'brickowl')['rows'] if r['kind'] == 'wanted')
    assert row['terms_note'] == 'Price 0.000499999999 is not sent'      # truncated, so the note never names 0.0005, which is sent


def test_p138_preview_and_result_carry_the_send_price_of_a_row_that_went_out(client, remote, pair, db, monkeypatch):
    from brickwork.core.sync import run as sync_run, run_job
    from brickwork.web import sync_site
    from tests.test_sync_brickowl_page import form_of, soup
    remote.minimum_spacing = 0
    csrf = token(client)
    client.post(BASE + '/choose', data={'csrf_token': csrf, 'owned_dir': 'both', 'wishlist_dir': 'both', 'currency': 'EUR', 'start': '0',
                                        'wishlist_id': ['8101'], 'wish_list:8101': 'default'}, follow_redirects=True)
    item = Coll(db).item('sets', '1000-3')
    Coll(db).add_wish(item)
    db.execute("UPDATE main.wish SET max_price='12.1234', max_price_currency='EUR' WHERE item_id=? AND archived_at IS NULL", (item,))
    db.commit()
    remote.lots = {'owned': [], 'wanted': []}
    lots_reply(remote, times=6)
    seen = []
    real = sync_site._render
    monkeypatch.setattr(sync_site, '_render', lambda source, **context: (seen.append(context), real(source, **context))[1])
    run = sync_run.start(db, source='brickowl')
    page = soup(client.get(BASE + f"/run/{run['id']}/preview"))
    priced = [r for r in seen[-1]['rows'] if r.get('send_price') is not None]
    assert [(r['number'], str(r['send_price']), r['send_price_currency']) for r in priced] == [('1000-3', '12.123', 'EUR')]
    assert all('send_price' in r for r in seen[-1]['rows']) and seen[-1]['reads'] is not None
    data = form_of(page, '/run')
    data['csrf_token'] = csrf
    response = client.post(BASE + f"/run/{run['id']}/run", data=data)
    run_job.drain(db)
    client.get(response.location)
    client.get(BASE + f"/run/{run['id']}/result")
    sent = seen[-1]['sent_rows']
    assert [(r['number'], r['send_price'], r.get('send_price_currency')) for r in sent if r['send_price'] is not None] == [('1000-3', '12.123', 'EUR')]
    plans = sync_run.load(db, run['id'])[1]
    assert plans['send']['state']['terms_sent']
    plans['send']['state']['terms_sent'] = {}      # the price did not really go out: the result card claims none
    sync._store_plan(db, plans['send'])
    db.commit()
    client.get(BASE + f"/run/{run['id']}/result")
    assert [r['send_price'] for r in seen[-1]['sent_rows']] == [None]
    assert [r['number'] for r in seen[-1]['sent_rows']] == ['1000-3']
