"""P101 #1054: the pick step (`save_pick`) and the frozen preview form (`_extract_form`) of a sync run, pinned before they are simplified.
The plans are written by hand so each branch has one case. Invented data, no network."""
import pytest
from werkzeug.datastructures import MultiDict

from brickwork.core import errors, sync
from brickwork.core.sync import lost_parts_send, run as sync_run
from tests.test_bw_sync import key, pair, rebrickable_ready, store  # noqa: F401


def _plan(**fields):
    return dict(created_at=sync.now().isoformat(), **fields)


def test_extract_form_freezes_every_field_kind_of_the_preview(monkeypatch):
    monkeypatch.setattr(lost_parts_send, 'SEND_LOCKED', False)
    sets = [dict(set_no=n, item_id=i, state='pick', parts=1, pieces=1) for i, n in enumerate(('S1', 'S2', 'S3'), 1)]
    pull = dict(lost=dict(sets=sets, summary=dict(), unmatched_sets=[]),
                lists=dict(preview=[dict(key='a', choices=['keep', 'x']), dict(key='b', choices=['x']), dict(key='c', choices=['x']),
                                    dict(key='d', choices=['keep', 'x'])]))
    run = dict(directions=dict(owned='into', wishlist='into', lost='into'), picked=None,
               lost_out=dict(rows=[dict(key='k1', tickable=True, item_id=1), dict(key='k2', tickable=False, item_id=2)]))
    plans = dict(pull=pull, send=None, fields=None, parts=dict(rows=[dict(key='p1'), dict(key='p2'), dict(key='p3')]))
    form = MultiDict([('lost', 'S1'), ('lost', 'S9'), ('copy:S1', 'c2'), ('copy:S2', 'c5'), ('copy:S3', ''), ('copy:S8', 'c1'),
                      ('list:a', 'x'), ('list:zz', 'y'), ('listseen:b', '1'), ('list:c', 'rename'), ('listseen:c', '1'), ('listseen:d', '1'),
                      ('part', 'p1'), ('part', 'p3'), ('part', 'p9'), ('lot:p1', '3'), ('lot:p3', ''), ('lot:p2', '5'), ('lot:p9', '4'),
                      ('lostsend', 'k1'), ('lostsend', 'k2'), ('lostsend', 'k9')])
    chosen = {'owned:1': 'pull'}
    assert sync_run._extract_form(run, plans, form, chosen) == dict(
        chosen={'owned:1': 'pull'}, lost=['S1', 'S2'], copies={'S1': 'c2', 'S2': 'c5'},
        lists={'a': 'x', 'c': 'rename', 'b': 'skip', 'd': 'keep'}, part=['p1', 'p3'], lots={'p1': '3'}, lostsend=['k1'])


def test_extract_form_with_lost_parts_off_has_no_copies_and_no_lost():
    run = dict(directions=dict(owned='into', wishlist='into', lost='off'), picked=None)
    plans = dict(pull=dict(), send=None, fields=None, parts=None)
    form = MultiDict([('lost', 'S1'), ('copy:S1', 'c2'), ('lostsend', 'k1')])
    assert sync_run._extract_form(run, plans, form, {}) == dict(chosen={}, lost=None, copies={}, lists={}, part=[], lots={}, lostsend=[])


def _write_run(store, *, source='brickowl', pull=True, send=True, missing_send=False):
    """A run record and its plans by hand: items A and C in the first wishlist and owned, B and D in the second."""
    a, b, c, d = (key(store, n) for n in ('1000-1', '1000-2', '2070-1', '1000-3'))

    def row(item, number, kind, wishlist_id):
        return dict(item_id=item, number=number, name='Syn ' + number, kind=kind, wishlist_id=wishlist_id, lists=[])
    link = dict(wishlists=[dict(wish_list='one', wishlist_id='W1'), dict(wish_list='two', wishlist_id='W2')])
    pull_plan = _plan(id='a' * 32, direction='pull', source=source, link=link,
                      rows=[row(a, '1000-1', 'wishlist', 'W1'), row(b, '1000-2', 'wishlist', 'W2'), row(c, '2070-1', 'owned', None)])
    send_plan = _plan(id='b' * 32, direction='send', source=source, link=link, rows=[row(d, '1000-3', 'wishlist', 'W2')])
    run = _plan(id='c' * 32, direction='run', source=source, directions=dict(owned='into', wishlist='both', lost='off'),
                pull=pull_plan['id'] if pull else None, send=send_plan['id'] if send else None, lost_out=None,
                candidates=[dict(item_id=i, number=n, name='Syn ' + n, lists=[], differs=True, theme=None, year=None)
                            for i, n in ((a, '1000-1'), (b, '1000-2'), (c, '2070-1'), (d, '1000-3'))])
    sync._root(store).mkdir(parents=True, exist_ok=True)
    sync._store_plan(store, pull_plan)
    if not missing_send:
        sync._store_plan(store, send_plan)
    sync._store_plan(store, run)
    return run, (a, b, c, d)


def test_save_pick_without_lists_keeps_the_pull_and_the_picked_candidates(store):
    run, (a, b, c, d) = _write_run(store)
    saved = sync_run.save_pick(store, run['id'], {a, d})
    assert saved['picked'] == sorted({a, d}) and saved['pull'] == 'a' * 32
    assert 'picked_lists' not in saved and 'unpicked_lists' not in saved
    assert sync_run.load(store, run['id'])[0]['picked'] == sorted({a, d})
    assert [c_['item_id'] for c_ in saved['candidates']] == [a, b, c, d]


def test_save_pick_with_lists_leaves_a_wishlist_out_of_the_run(store):
    run, (a, b, c, d) = _write_run(store)
    saved = sync_run.save_pick(store, run['id'], {a, b, c, d}, lists=['W1'])
    assert saved['picked'] == sorted({a, c}) and saved['picked_lists'] == ['W1'] and saved['unpicked_lists'] == ['W2']
    assert sync_run.picked_lists(saved) == {'W1'} and saved['pull'] == 'a' * 32
    assert [c_['item_id'] for c_ in saved['candidates']] == [a, b, c, d]
    with pytest.raises(errors.ValidationFailed, match='Pick wishlists from the list'):
        sync_run.save_pick(store, run['id'], {a}, lists=['W1', 'W7'])


def test_save_pick_with_lists_and_a_missing_send_plan_says_the_plan_expired(store):
    run, (a, *_rest) = _write_run(store, missing_send=True)
    with pytest.raises(errors.ValidationFailed, match='expired'):
        sync_run.save_pick(store, run['id'], {a}, lists=['W1'])


def test_save_pick_without_lists_or_keep_names_never_reads_the_send_plan(store):
    run, (a, *_rest) = _write_run(store, missing_send=True)
    saved = sync_run.save_pick(store, run['id'], {a})
    assert saved['picked'] == [a]


def test_save_pick_reads_the_pull_again_when_keep_names_differs(store):
    remote = rebrickable_ready(store)
    run = sync_run.start(store, http=remote)
    old_pull = run['pull']
    planned = bool((sync.load_plan(store, old_pull).get('lists') or {}).get('keep'))
    ids = [c['item_id'] for c in run['candidates'] if c['differs']]
    same = sync_run.save_pick(store, run['id'], ids, keep_names=planned, http=remote)
    assert same['pull'] == old_pull and same['picked'] == sorted(ids) and same['candidates'] == run['candidates']
    saved = sync_run.save_pick(store, run['id'], ids, keep_names=not planned, http=remote)
    assert saved['pull'] != old_pull and bool(sync.load_plan(store, saved['pull'])['lists']['keep']) is (not planned)
    assert saved['picked'] == sorted(ids)
    fresh = sync.load_plan(store, saved['pull'])
    send = sync.load_plan(store, run['send']) if run.get('send') else None
    fields = sync.load_plan(store, run['fields']) if run.get('fields') else None
    assert saved['candidates'] == sync_run.candidates(store, run['directions'], fresh, send, run.get('lost_out'), sync_run.SOURCE, fields=fields)
    again = sync_run.save_pick(store, run['id'], ids, keep_names=not planned, http=remote)
    assert again['pull'] == saved['pull']


def test_save_pick_with_lists_and_a_different_keep_names_reads_the_pull_again_and_narrows_the_pick(store, monkeypatch):
    run, (a, b, c, d) = _write_run(store, source='rebrickable')
    old = sync.load_plan(store, run['pull'])
    assert not (old.get('lists') or {}).get('keep')
    fresh = dict(old, id='e' * 32, lists=dict(keep=True))
    asked = []

    def plan_pull(db, source, **kwargs):
        asked.append((source, kwargs['keep_list_names']))
        sync._store_plan(db, fresh)
        return fresh
    monkeypatch.setattr(sync, 'plan_pull', plan_pull)
    saved = sync_run.save_pick(store, run['id'], {a, b, c, d}, keep_names=True, lists=['W1'])
    assert asked == [(sync_run.SOURCE, True)]
    assert saved['pull'] == 'e' * 32 and saved['picked_lists'] == ['W1'] and saved['unpicked_lists'] == ['W2']
    assert saved['candidates'] == sync_run.candidates(store, saved['directions'], fresh, sync.load_plan(store, run['send']), None, sync_run.SOURCE, fields=None)
    assert saved['picked'] == sorted({a, c} & {c_['item_id'] for c_ in saved['candidates']})
    assert sync_run.load(store, run['id'])[0]['pull'] == 'e' * 32
