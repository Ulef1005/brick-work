"""#989: the key of a plan row is one string in every place that builds or looks it up.

`<kind>:<item id>` plus `@<wishlist id>` for a Brick Owl pair; an unmatched number reads `<kind>:?<number>`. The key of `_compare`'s rows,
of `_placed_row` and the send key `_settle_placements` looks up must be equal, and a falsy wishlist id (None, '') adds no suffix.
"""
import pytest

from brickwork.core import sync
from brickwork.core.sync import run

ITEM = 5
TARGET = 9
NUMBER = '1234-1'
CASES = [('owned', None, ''), ('owned', '', ''), ('owned', 'wl7', '@wl7'),
         ('wanted', None, ''), ('wanted', '', ''), ('wanted', 'wl7', '@wl7')]
COMPARED = [c for c in CASES if c[0] == 'wanted'] + [('owned', None, '')]      # `_compare`'s owned slot never has a wishlist id


def _compare_keys(monkeypatch, kind, wid, matched):
    """The row keys and the unmatched keys of `_compare` over one slot of `kind` and `wid` holding NUMBER."""
    monkeypatch.setattr(sync, '_setting', lambda db, source, name, default=None: default)
    monkeypatch.setattr(sync, '_here_owned', lambda db, held=(): {})
    monkeypatch.setattr(sync, '_here_wanted', lambda db, wish_list: {})
    monkeypatch.setattr(sync, '_wanted_slots', lambda source, link, remote: [dict(wid=wid, wish_list='default', there=remote['wanted'])])
    monkeypatch.setattr(sync, '_translate', lambda db, source, numbers: {NUMBER: ITEM if matched else None})
    monkeypatch.setattr(sync, '_names', lambda db, item_ids: {ITEM: (NUMBER, 'Set')})
    monkeypatch.setattr(sync, '_wishlist_names', lambda db: {})
    monkeypatch.setattr(sync, '_legacy', lambda source, link: None)
    there = {NUMBER: 1}
    remote = dict(owned=there if kind == 'owned' else {}, wanted=there if kind == 'wanted' else {})
    rows, unmatched, _ = sync._compare(None, 'rebrickable', {}, remote)
    return [r['key'] for r in rows if r['kind'] == kind], [u['key'] for u in unmatched if u['kind'] == kind]


@pytest.mark.parametrize('kind, wid, suffix', COMPARED)
def test_the_key_of_a_matched_row_is_kind_item_and_pair(monkeypatch, kind, wid, suffix):
    keys, unmatched = _compare_keys(monkeypatch, kind, wid, True)
    assert keys == [f'{kind}:{ITEM}{suffix}']
    assert unmatched == []


@pytest.mark.parametrize('kind, wid, suffix', COMPARED)
def test_the_key_of_an_unmatched_number_is_kind_question_mark_number_and_pair(monkeypatch, kind, wid, suffix):
    keys, unmatched = _compare_keys(monkeypatch, kind, wid, False)
    assert keys == []
    assert unmatched == [f'{kind}:?{NUMBER}{suffix}']


@pytest.mark.parametrize('kind, wid, suffix', CASES)
def test_the_key_of_a_placed_row_is_kind_item_and_pair(kind, wid, suffix):
    entry = dict(kind=kind, remote_no=NUMBER, remote=1, wishlist_id=wid)
    row = sync._placed_row(entry, ITEM, 'Set', 0, 1, 'default')
    assert row['key'] == f'{kind}:{ITEM}{suffix}'


@pytest.mark.parametrize('kind, wid, suffix', CASES)
def test_a_placement_unticks_the_send_row_under_the_same_key(monkeypatch, kind, wid, suffix):
    monkeypatch.setattr(sync, 'placement_target', lambda db, item_id: (TARGET, None))
    monkeypatch.setattr(sync, 'placement_problem', lambda db, entry, target, link=None: None)
    entry = dict(key=f'{kind}:?{NUMBER}{suffix}', kind=kind, remote_no=NUMBER, remote=1, boid='b1', wishlist_id=wid)
    send_key = f'{kind}:{TARGET}{suffix}'
    chosen = {entry['key']: f'place:{TARGET}', send_key: 'send'}
    run._settle_placements(None, dict(pull=dict(unmatched=[entry], link=None)), chosen, [])
    assert chosen == {entry['key']: f'place:{TARGET}', send_key: 'keep'}


def test_row_key_builds_the_same_strings():
    assert [sync.row_key(kind, ITEM, wid) for kind, wid, _ in CASES] == [f'{kind}:{ITEM}{suffix}' for kind, _, suffix in CASES]
    assert sync.row_key('wanted', ITEM) == 'wanted:5'
    assert sync.row_key('wanted', f'?{NUMBER}', 'wl7') == 'wanted:?1234-1@wl7'
    assert sync.row_key('wanted', ITEM, 0) == 'wanted:5'
