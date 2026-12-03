"""P095 #1048: the baseline readers and movers of `sync`, pinned as pure functions before they are simplified: `_restore_baseline`, `_baseline`
with a left-out wishlist, an uncovered kind and a bare `wanted` bucket, and the re-keying of that bucket by `_drop_buckets` and `_record_send`."""
import contextlib

import pytest

from brickwork.core import sync

A, B = dict(wish_list='default', wishlist_id='8101'), dict(wish_list='xmas', wishlist_id='8102')
THIRD = dict(wish_list='third', wishlist_id='8103')


def test_restore_baseline_puts_back_what_the_pull_changed_and_leaves_what_a_later_write_moved():
    before = dict(at='T0', remote=dict(owned={'1': 1, '2': 1, '3': 1}, wanted={}), here=dict(owned={'1': 1, '2': 1, '3': 1}, wanted={}))
    changed = dict(at=['T0', 'T1'],
                   remote=dict(owned={'1': [1, 2], '2': [1, 3]}, **{'wanted@9': {'5': [None, 4]}}),
                   here=dict(owned={'1': [1, 2], '3': [1, 2]}),
                   kept=dict(owned={'1': [None, [2, 2]]}))
    current = dict(at='T1', remote=dict(owned={'1': 5, '2': 3, '3': 1}, wanted={}, **{'wanted@9': {'5': 4}}),
                   here=dict(owned={'1': 2, '2': 1, '3': 2}, wanted={}), kept=dict(owned={'1': [2, 2]}))
    snapshot = repr(current)
    restored = sync._restore_baseline(current, changed, before)
    assert restored == dict(at='T0', remote=dict(owned={'1': 5, '2': 1, '3': 1}, wanted={}),
                            here=dict(owned={'1': 2, '2': 1, '3': 1}, wanted={}))
    assert repr(current) == snapshot      # the current baseline is not edited in place
    later = dict(current, at='T2')      # a later run moved the read time on: it stays
    assert sync._restore_baseline(later, changed, before)['at'] == 'T2'


def test_restore_baseline_with_nothing_before_returns_none_when_nothing_remains():
    changed = dict(at=[None, 'T1'], remote=dict(owned={'1': [None, 2]}), here=dict(owned={'1': [None, 1]}))
    current = dict(at='T1', remote=dict(owned={'1': 2}), here=dict(owned={'1': 1}))
    assert sync._restore_baseline(current, changed, None) is None
    moved = dict(current, remote=dict(owned={'1': 9}))      # a later write moved a side: the pair stays, so something remains
    assert sync._restore_baseline(moved, changed, None) == dict(remote=dict(owned={'1': 9}), here=dict(owned={'1': 1}))
    assert sync._restore_baseline(None, dict(at=[None, 'T1']), None) is None


@pytest.fixture
def owl(monkeypatch):
    monkeypatch.setattr(sync, '_translate', lambda db, source, numbers: {n: int(n.split('-')[0]) for n in numbers})
    monkeypatch.setattr(sync, '_placed_ids', lambda db, source: frozenset())
    monkeypatch.setattr(sync, '_here_owned', lambda db, held=(): {1: 1})
    monkeypatch.setattr(sync, '_here_wanted', lambda db, wish_list: {'default': {2: 1}, 'xmas': {3: 1}}.get(wish_list, {}))
    remote = dict(owned={'1-1': 1}, wanted={'2-1': 1}, lists={'8101': {'2-1': 1}, '8102': {'3-1': 4}, '8103': {}})
    return dict(source='brickowl', link=dict(wishlists=[A, B, THIRD]), remote=remote, rows=[])


OLD = dict(remote=dict(owned={'1': 7}, wanted={'2': 5}, **{'wanted@8102': {'3': 9}}),
           here=dict(owned={'1': 8}, wanted={'2': 6}, **{'wanted@8102': {'3': 10}}))


def test_baseline_copies_the_buckets_of_a_wishlist_left_out(owl):
    out = sync._baseline(None, owl, 'default', skipped={'@8102'}, before=OLD)
    assert out['remote'] == {'owned': {'1': 1}, 'wanted@8101': {'2': 1}, 'wanted@8102': {'3': 9}, 'wanted@8103': {}}
    assert out['here'] == {'owned': {'1': 1}, 'wanted@8101': {'2': 1}, 'wanted@8102': {'3': 10}, 'wanted@8103': {}}
    assert 'kept' not in out


def test_baseline_gives_a_left_out_first_wishlist_its_bare_wanted_bucket(owl):
    out = sync._baseline(None, owl, 'default', skipped={'@8101'}, before=OLD)
    assert out['remote'] == {'owned': {'1': 1}, 'wanted@8101': {'2': 5}, 'wanted@8102': {'3': 4}, 'wanted@8103': {}}
    assert out['here'] == {'owned': {'1': 1}, 'wanted@8101': {'2': 6}, 'wanted@8102': {'3': 1}, 'wanted@8103': {}}
    no_old = sync._baseline(None, owl, 'default', skipped={'@8103'}, before=None)      # nothing to carry: nothing is written for it
    assert 'wanted@8103' not in no_old['remote'] and 'wanted@8103' not in no_old['here']
    half = sync._baseline(None, owl, 'default', skipped={'@8101'}, before=dict(remote=dict(wanted={'2': 5})))
    assert half['remote']['wanted@8101'] == {'2': 5} and 'wanted@8101' not in half['here']


def test_baseline_keeps_the_counts_of_a_kind_the_run_did_not_cover(owl):
    out = sync._baseline(None, owl, 'default', covered=('wanted',), before=OLD)
    assert out['remote']['owned'] == {'1': 7} and out['here']['owned'] == {'1': 8}
    assert out['remote']['wanted@8101'] == {'2': 1} and out['remote']['wanted@8102'] == {'3': 4}
    only_here = sync._baseline(None, owl, 'default', covered=('wanted',), before=dict(here=dict(owned={'1': 8})))
    assert 'owned' not in only_here['remote'] and only_here['here']['owned'] == {'1': 8}
    fresh = sync._baseline(None, owl, 'default', covered=('wanted',), before=dict(remote=dict(wanted={'2': 5})))      # no old owned bucket: this read is written
    assert fresh['remote']['owned'] == {'1': 1} and fresh['here']['owned'] == {'1': 1}
    assert sync._baseline(None, owl, 'default', covered=('wanted',), before=None)['remote']['owned'] == {'1': 1}


def test_baseline_keeps_the_old_pair_of_a_set_the_run_did_not_touch(owl):
    out = sync._baseline(None, owl, 'default', skipped={2}, before=OLD)
    assert out['remote']['wanted@8101'] == {'2': 5} and out['here']['wanted@8101'] == {'2': 6}
    assert out['remote']['owned'] == {'1': 1}


@pytest.fixture
def state(monkeypatch):
    held = dict(puts=[], baseline=None)
    monkeypatch.setattr(sync, '_setting', lambda db, source, name, default=None: held['baseline'] if name == 'baseline' and held['baseline'] is not None else default)
    monkeypatch.setattr(sync, '_put', lambda db, source, name, value: held['puts'].append((name, value)))
    monkeypatch.setattr(sync, 'transaction', lambda db: contextlib.nullcontext())
    monkeypatch.setattr(sync, 'audit', lambda *args, **kwargs: None)
    return held


def _bare():
    return dict(remote=dict(owned={'1': 1}, wanted={'2': 1}), here=dict(owned={'1': 1}, wanted={'2': 2}), kept=dict(wanted={'2': [1, 2]}))


def test_drop_buckets_moves_the_bare_wanted_bucket_of_a_pair_that_stops_being_first(state):
    state['baseline'] = _bare()
    sync._drop_buckets(None, 'brickowl', [A, B], [B, A])
    assert state['puts'] == [('baseline', dict(remote=dict(owned={'1': 1}, **{'wanted@8101': {'2': 1}}), here=dict(owned={'1': 1}, **{'wanted@8101': {'2': 2}}),
                                               kept={'wanted@8101': {'2': [1, 2]}}))]


def test_drop_buckets_drops_the_bare_wanted_bucket_with_the_first_pair_and_ignores_a_pair_that_stays_first(state):
    state['baseline'] = _bare()
    sync._drop_buckets(None, 'brickowl', [A, B], [B])
    assert state['puts'] == [('baseline', dict(remote=dict(owned={'1': 1}), here=dict(owned={'1': 1})))]
    state['puts'].clear()
    state['baseline'] = _bare()
    sync._drop_buckets(None, 'brickowl', [A], [A, B])
    assert state['puts'] == []


def test_record_send_moves_the_bare_wanted_bucket_to_the_first_pair_and_writes_the_sent_rows(state):
    state['baseline'] = _bare()
    sent = [dict(kind='wanted', item_id=3, send=4, here=2), dict(kind='wanted', item_id=2, send=6, here=2)]
    sync._record_send(None, 'brickowl', dict(link=dict(wishlists=[A, B])), sent, dict(plan='p', counts={}))
    assert state['puts'][0] == ('baseline', dict(
        remote=dict(owned={'1': 1}, **{'wanted@8101': {'2': 6, '3': 4}}), here=dict(owned={'1': 1}, **{'wanted@8101': {'2': 2, '3': 2}})))
    assert [name for name, _ in state['puts']] == ['baseline', 'last_send']
    state['puts'].clear()
    state['baseline'] = _bare()
    sync._record_send(None, 'rebrickable', dict(link={}), [], dict(plan='p', counts={}))      # no first pair: the bare bucket stays
    assert state['puts'][0][1]['remote'] == dict(owned={'1': 1}, wanted={'2': 1})
