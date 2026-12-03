"""P097 #1050: pin the merge of a Brick Owl link and the order of the refusals of `sync.link` before they are split into helpers."""
import pytest

from brickwork.core import errors, sync
from tests.test_sync_brickowl_run import db, pair, remote  # noqa: F401

TWO = [dict(wish_list='default', wishlist_id='8101'), dict(wish_list='xmas', wishlist_id='8102')]
ONE = [dict(wish_list='default', wishlist_id='8101')]


def merged(stored, options):
    return sync._merge_brickowl(stored, options)['wishlists']


def refused(stored, options):
    with pytest.raises(errors.ValidationFailed) as caught:
        sync._merge_brickowl(stored, options)
    return str(caught.value)


@pytest.mark.parametrize('stored, options, expected', [
    ({}, dict(wishlists=TWO), TWO),
    ({'wishlists': TWO}, dict(wishlists=[]), []),
    ({}, dict(wishlists=[dict(wishlist_id='8101')]), ONE),
    ({}, dict(wishlist_id='8101'), ONE),
    ({'wishlists': TWO}, dict(wishlist_id=None, wish_list='xmas'), ONE),
    ({'wishlists': TWO}, dict(wishlist_id='8103', wish_list='gifts'), TWO + [dict(wish_list='gifts', wishlist_id='8103')]),
    ({'wishlists': TWO}, dict(wishlist_id='8109', wish_list='xmas'), [ONE[0], dict(wish_list='xmas', wishlist_id='8109')]),
    ({'wishlists': ONE, 'wish_list': 'default'}, dict(wishlist_id='8105'), [dict(wish_list='default', wishlist_id='8105')]),
    ({'wishlists': ONE}, dict(wish_list='gifts'), [dict(wish_list='gifts', wishlist_id='8101')]),
    ({'wishlists': ONE}, dict(wish_list=''), ONE),
    ({'wishlists': TWO}, {}, TWO),
])
def test_the_merge_gives_the_new_pairs(stored, options, expected):
    assert merged(stored, options) == expected


@pytest.mark.parametrize('stored, options, message', [
    ({}, dict(wishlists=TWO, wishlist_id='8101'), 'Send wishlists, or wish_list and wishlist_id, not both'),
    ({}, dict(wishlists=TWO, wish_list='xmas'), 'Send wishlists, or wish_list and wishlist_id, not both'),
    ({}, dict(wishlists='8101'), 'Send wishlists as a list of {wish_list, wishlist_id}'),
    ({}, dict(wishlists=['8101']), 'Send wishlists as a list of {wish_list, wishlist_id}'),
    ({}, dict(wishlists=[dict(wishlist_id='8101', extra=1)]), 'Send wishlists as a list of {wish_list, wishlist_id}'),
    ({}, dict(wishlists=[dict(wishlist_id='bad id')]), 'Choose a Brick Owl wishlist by id'),
    ({}, dict(wishlists=[dict(wish_list=5, wishlist_id='8101')]), 'Choose a Brick Owl wishlist by id'),
    ({}, dict(wishlists=[dict(wish_list='default')]), 'Choose a Brick Owl wishlist by id'),
    ({}, dict(wishlists=[dict(wish_list='default', wishlist_id='8101'), dict(wish_list='default', wishlist_id='8102')]), 'Each Brick Work list is linked once'),
    ({}, dict(wishlists=[dict(wish_list='default', wishlist_id='8101'), dict(wish_list='xmas', wishlist_id='8101')]), 'Each Brick Owl wishlist is linked once'),
    ({}, dict(wishlist_id=5), 'Choose a Brick Owl wishlist by id'),
    ({}, dict(wishlist_id='a b'), 'Choose a Brick Owl wishlist by id'),
    ({'wishlists': TWO}, dict(wish_list='gifts'), 'Send wishlists to change the Brick Work list of one of several linked wishlists'),
    ({'wishlists': ONE}, dict(wishlist_id='8102', wish_list='x', wishlists=ONE), 'Send wishlists, or wish_list and wishlist_id, not both'),
])
def test_the_merge_refuses_with_its_message(stored, options, message):
    assert refused(stored, options) == message


def test_the_merge_mirrors_the_first_pair_and_keeps_the_stored_keys():
    value = sync._merge_brickowl({'currency': 'USD', 'unmatched': 'skip', 'wishlist_names': {'8101': 'A', '8102': 'B'}}, dict(wishlists=ONE, loose=True))
    assert (value['wishlist_id'], value['wish_list'], value['currency'], value['unmatched'], value['loose']) == ('8101', 'default', 'USD', 'skip', True)
    assert value['wishlist_names'] == {'8101': 'A'}
    unlinked = sync._merge_brickowl({'wishlists': ONE}, dict(wishlists=[]))
    assert (unlinked['wishlist_id'], unlinked['wish_list']) == (None, 'default')


def snapshot(db, source):
    return (sync._setting(db, source, 'link'), db.execute("SELECT count(*) FROM event WHERE entity_kind='sync'").fetchone()[0])


@pytest.mark.parametrize('source, options, message', [
    ('brickowl', 'x', 'Send the link options as an object'),
    ('brickowl', dict(nope=1), 'Unknown link option: nope'),
    ('brickowl', dict(owned=[1]), 'Unknown link option: owned'),
    ('brickowl', dict(unmatched='maybe'), 'Unknown unmatched choice: maybe'),
    ('brickowl', dict(loose='yes'), 'loose is true or false'),
    ('brickowl', dict(currency='ZZZ'), 'Choose a currency the app knows'),
    ('brickowl', dict(currency=5), 'Choose a currency the app knows'),
    ('brickowl', dict(wishlists=TWO, wishlist_id='8101'), 'not both'),
    ('brickowl', dict(wishlists='8101'), 'Send wishlists as a list of {wish_list, wishlist_id}'),
    ('brickowl', dict(wishlists=[dict(wishlist_id='bad id')]), 'Choose a Brick Owl wishlist by id'),
    ('brickowl', dict(wishlists=[dict(wish_list='default', wishlist_id='8101'), dict(wish_list='default', wishlist_id='8102')]), 'Each Brick Work list is linked once'),
    ('brickowl', dict(wishlists=[dict(wish_list='default', wishlist_id='8101'), dict(wish_list='xmas', wishlist_id='8101')]), 'Each Brick Owl wishlist is linked once'),
    ('rebrickable', dict(owned='1'), 'Choose owned set lists by id'),
    ('rebrickable', dict(owned=[0]), 'Choose owned set lists by id'),
    ('rebrickable', dict(wishlist='1'), 'Choose a set list by id'),
    ('rebrickable', dict(send_to=-1), 'Choose a set list by id'),
    ('rebrickable', dict(owned=[4], wishlist=4), 'The wishlist list cannot also be an owned list'),
    ('rebrickable', dict(owned=[4], send_to=5), 'Send to one of the owned lists'),
    ('rebrickable', dict(lost_parts='yes'), 'lost_parts is true or false'),
    ('rebrickable', dict(keep_list_names=1), 'keep_list_names is true or false'),
    ('rebrickable', dict(part_lists=[1, 1]), 'Choose part lists by id, once each'),
    ('rebrickable', dict(part_lists='1'), 'Choose part lists by id, once each'),
    ('rebrickable', dict(part_lists=[0]), 'Choose part lists by id, once each'),
    ('brickset', dict(wish_list='nowhere'), None),
    ('brickowl', dict(wishlist_id='8101', wish_list='nowhere'), None),
])
def test_link_refuses_with_its_message_and_writes_nothing(db, remote, source, options, message):  # noqa: F811
    before = snapshot(db, source)
    with pytest.raises(errors.ValidationFailed if message else ValueError) as caught:
        sync.link(db, source, options)
    if message:
        assert message in str(caught.value)
    assert snapshot(db, source) == before


@pytest.mark.parametrize('source, options, message', [
    ('brickowl', dict(unmatched='maybe', loose='yes', currency='ZZZ'), 'Unknown unmatched choice: maybe'),
    ('brickowl', dict(loose='yes', currency='ZZZ'), 'loose is true or false'),
    ('brickowl', dict(currency='ZZZ', wishlists=TWO, wishlist_id='8101'), 'Choose a currency the app knows'),
    ('rebrickable', dict(owned='1', lost_parts='yes', part_lists='x'), 'Choose owned set lists by id'),
    ('rebrickable', dict(lost_parts='yes', part_lists='x'), 'lost_parts is true or false'),
    ('rebrickable', dict(keep_list_names='yes', part_lists='x'), 'keep_list_names is true or false'),
])
def test_link_raises_the_first_error_in_its_order_and_writes_nothing(db, remote, source, options, message):  # noqa: F811
    before = snapshot(db, source)
    with pytest.raises(errors.ValidationFailed) as caught:
        sync.link(db, source, options)
    assert message in str(caught.value)
    assert snapshot(db, source) == before
