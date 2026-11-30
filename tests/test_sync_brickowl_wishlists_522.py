"""#522 slice 4: several linked Brick Owl wishlists. Invented data against the stateful fake of test_sync_brickowl_run, with a second wishlist."""
import json
from urllib.parse import parse_qs, urlparse

import pytest

from brickwork.core import errors, sync, wishlists
from brickwork.core.sync import run as sync_run
from tests.app4 import Coll
from tests.test_sync_brickowl_run import BrickOwl, count, db, have, pair, remote as _remote, rows_by  # noqa: F401
from tests.api2 import app4, call, coll, v2, validate, wire, world, write  # noqa: F401
from brickwork.core.sync import adapters

TWO = [dict(wish_list='default', wishlist_id='8101'), dict(wish_list='xmas', wishlist_id='8102')]


class Two(BrickOwl):
    """The fake with a second wishlist, 8102 (lots under `w2`); 8101 keeps `wanted`."""

    def __init__(self):
        super().__init__()
        self.lots['w2'] = [['301', '1000-4', 2]]

    def __call__(self, request):
        url = urlparse(request.full_url)
        path = url.path.removeprefix('/v1/')
        form = {k: v[0] for k, v in parse_qs(request.data.decode() if request.data else url.query).items()}
        if path == 'wishlist/lists':
            return [{'wishlist_id': '8101', 'name': 'Winter shelf', 'lot_count': '1'}, {'wishlist_id': '8102', 'name': 'Christmas', 'lot_count': '1'}]
        if path.startswith('wishlist/') and form.get('wishlist_id') == '8102':
            self.lots['wanted'], self.lots['w2'] = self.lots['w2'], self.lots['wanted']
            try:
                return super().__call__(request)
            finally:
                self.lots['wanted'], self.lots['w2'] = self.lots['w2'], self.lots['wanted']
        return super().__call__(request)


@pytest.fixture
def remote(pair, monkeypatch, _remote):      # noqa: F811
    fake = Two()
    monkeypatch.setattr(adapters, 'transport', fake)
    return fake


@pytest.fixture
def xmas(db):
    db.execute("INSERT INTO main.wishlist(id, name, sort, created_at) VALUES('xmas', 'Christmas', 5, '2026-11-01T00:00:00Z')")
    db.commit()
    return 'xmas'


def two(db):
    return sync.link(db, 'brickowl', dict(wishlists=TWO))


def baseline(db):
    text = db.execute("SELECT baseline_json FROM main.sync_state WHERE source='brickowl'").fetchone()[0]
    return None if text is None else json.loads(text)


def wish_count(db, number, wishlist):
    return db.execute('SELECT coalesce(sum(w.quantity), 0) FROM main.wish w JOIN main.item i ON i.id=w.item_id '
                      'WHERE i.born_key=? AND w.wishlist_id=? AND w.archived_at IS NULL', (number, wishlist)).fetchone()[0]


def test_pairs_read_old_and_new_links():
    assert sync.pairs({}) == [] and sync.pairs({'wishlist_id': None, 'wish_list': 'x'}) == []
    assert sync.pairs({'wishlist_id': '8101'}) == [dict(wish_list='default', wishlist_id='8101')]
    assert sync.pairs({'wish_list': 'a', 'wishlist_id': '8101'}) == [dict(wish_list='a', wishlist_id='8101')]
    assert sync.pairs({'wishlists': TWO, 'wish_list': 'zzz'}) == TWO
    assert sync.bucket(dict(kind='wanted', wishlist_id='8101')) == 'wanted@8101' and sync.bucket(dict(kind='wanted')) == 'wanted'
    assert sync.bucket(dict(kind='wanted'), '8101') == 'wanted@8101' and sync.bucket(dict(kind='owned', wishlist_id='8101')) == 'owned'


def test_several_lists_are_read_and_compared_and_a_set_only_in_the_second_is_matched(db, remote, xmas):
    two(db)
    plan = sync.plan_pull(db, 'brickowl')
    rows = {r['key']: r for r in plan['rows'] if r['kind'] == 'wanted'}
    a, b = Coll(db).item('sets', '1000-3'), Coll(db).item('sets', '1000-4')
    assert set(rows) == {f'wanted:{a}@8101', f'wanted:{b}@8102'}
    assert rows[f'wanted:{b}@8102']['state'] == 'add' and rows[f'wanted:{b}@8102']['count'] == 2
    assert rows[f'wanted:{b}@8102']['wish_list'] == 'xmas' and rows[f'wanted:{b}@8102']['list_name'] == 'Christmas'
    assert not plan['unmatched']
    assert remote.paths().count('wishlist/lots') == 2
    result = sync.apply_pull(db, plan['id'])
    assert wish_count(db, '1000-3', 'default') == 1 and wish_count(db, '1000-4', 'xmas') == 2 and wish_count(db, '1000-4', 'default') == 0
    got = baseline(db)
    assert sorted(got['remote']) == ['owned', 'wanted@8101', 'wanted@8102'] and 'wanted' not in got['here']
    assert got['remote']['wanted@8102'] == {str(b): 2} and got['here']['wanted@8102'] == {str(b): 2}
    sync.undo(db, result['event_id'])
    assert wish_count(db, '1000-4', 'xmas') == 0 and baseline(db) is None


def test_a_wish_in_two_lists_gives_two_rows_and_each_sends_to_its_own_list(db, remote, xmas):
    remote.lots['w2'] = [['301', '1000-3', 2]]
    Coll(db).add_wish(Coll(db).item('sets', '1000-3'), quantity=5)
    two(db)
    plan = sync.plan_pull(db, 'brickowl')
    item = Coll(db).item('sets', '1000-3')
    wanted = {r['key']: r for r in plan['rows'] if r['kind'] == 'wanted'}
    assert set(wanted) == {f'wanted:{item}@8101', f'wanted:{item}@8102'}
    assert wanted[f'wanted:{item}@8102']['state'] == 'add' and wanted[f'wanted:{item}@8101']['state'] == 'differs'
    Coll(db).add_wish(item, quantity=3, wishlist='xmas')
    send = sync.plan_send(db, 'brickowl')
    srows = {r['key']: r for r in send['rows'] if r['kind'] == 'wanted'}
    assert srows[f'wanted:{item}@8101']['send'] == 5 and srows[f'wanted:{item}@8102']['send'] == 3
    assert {r['wishlist_id'] for r in srows.values()} == {'8101', '8102'}
    result = sync.apply_send(db, send['id'], list(srows))
    assert {r['result'] for r in result['rows']} == {'sent'}
    assert remote.lots['wanted'][0][2] == 5 and remote.lots['w2'][0][2] == 3
    got = baseline(db)
    assert got['remote']['wanted@8101'][str(item)] == 5 and got['remote']['wanted@8102'][str(item)] == 3


def test_unlinking_one_pair_leaves_the_others_and_drops_only_its_bucket(db, remote, xmas):
    two(db)
    sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'])
    assert 'wanted@8102' in baseline(db)['remote']
    status = sync.link(db, 'brickowl', {'wish_list': 'xmas', 'wishlist_id': None})
    assert sync.pairs(status['link']) == TWO[:1] and status['link']['wishlist_id'] == '8101'
    got = baseline(db)
    assert sorted(got['remote']) == ['owned', 'wanted@8101'] and sorted(got['here']) == ['owned', 'wanted@8101']
    sync.link(db, 'brickowl', dict(wishlists=TWO))
    sync.link(db, 'brickowl', {'wishlists': [dict(wish_list='default', wishlist_id='8101'), dict(wish_list='xmas', wishlist_id='8103')]})
    assert 'wanted@8102' not in baseline(db)['remote']      # re-pointed: its bucket goes


def test_each_list_and_each_brick_owl_wishlist_is_linked_once(db, remote, xmas):
    for bad in ([dict(wish_list='default', wishlist_id='8101'), dict(wish_list='default', wishlist_id='8102')],
                [dict(wish_list='default', wishlist_id='8101'), dict(wish_list='xmas', wishlist_id='8101')]):
        with pytest.raises(errors.ValidationFailed, match='linked once'):
            sync.link(db, 'brickowl', dict(wishlists=bad))
    with pytest.raises(errors.ValidationFailed, match='not both'):
        sync.link(db, 'brickowl', dict(wishlists=TWO, wishlist_id='8101'))
    two(db)
    with pytest.raises(errors.ValidationFailed, match='linked once'):
        sync.link(db, 'brickowl', {'wish_list': 'xmas', 'wishlist_id': '8101'})
    sync.link(db, 'brickowl', {'wish_list': 'xmas', 'wishlist_id': '8104'})      # the old form upserts the pair of that list
    assert sync.pairs(sync.status(db, 'brickowl')['link']) == [TWO[0], dict(wish_list='xmas', wishlist_id='8104')]


def test_an_old_shape_link_and_baseline_still_work_and_the_old_receipt_undoes(db, remote):
    item = Coll(db).item('sets', '1000-3')
    old_link = dict(wish_list='default', wishlist_id='8101')
    old_baseline = dict(at='2026-11-01T00:00:00', remote=dict(owned={}, wanted={str(item): 2}), here=dict(owned={}, wanted={str(item): 2}))
    sync._put(db, 'brickowl', 'link', old_link)
    sync._put(db, 'brickowl', 'baseline', old_baseline)
    db.commit()
    plan = sync.plan_pull(db, 'brickowl')
    row = next(r for r in plan['rows'] if r['kind'] == 'wanted')
    assert row['key'] == f'wanted:{item}@8101' and row['baseline_remote'] == 2      # the bare bucket is the first pair's
    result = sync.apply_pull(db, plan['id'])
    got = baseline(db)
    assert 'wanted' not in got['remote'] and got['remote']['wanted@8101'] == {str(item): 1}
    sync.undo(db, result['event_id'])
    assert baseline(db) == old_baseline


def test_an_old_plan_made_before_several_wishlists_still_applies(db, remote):
    sync._put(db, 'brickowl', 'link', dict(wish_list='default', wishlist_id='8101'))
    db.commit()
    plan = sync.plan_pull(db, 'brickowl')
    for r in plan['rows']:                       # the plan as the slice before wrote it
        for k in ('wish_list', 'wishlist_id', 'list_name'):
            r.pop(k, None)
        r['key'] = r['key'].split('@')[0]
    plan['remote'].pop('lists')
    sync._store_plan(db, plan)
    result = sync.apply_pull(db, plan['id'])
    assert result['counts']['wishes_added'] == 1 and wish_count(db, '1000-3', 'default') == 1
    assert 'wanted@8101' in baseline(db)['remote']
    send = sync.plan_send(db, 'brickowl')
    for r in send['rows']:
        for k in ('wish_list', 'wishlist_id', 'list_name'):
            r.pop(k, None)
    sync._store_plan(db, send)
    Coll(db).add_wish(Coll(db).item('sets', '1000-2'))
    again = sync.plan_send(db, 'brickowl')
    for r in again['rows']:
        for k in ('wish_list', 'wishlist_id', 'list_name'):
            r.pop(k, None)
        r['key'] = r['key'].split('@')[0]
    again['state']['lots'].pop('lists')
    sync._store_plan(db, again)
    wanted = [r['key'] for r in again['rows'] if r['kind'] == 'wanted' and r['tickable']]
    assert wanted and {r['result'] for r in sync.apply_send(db, again['id'], wanted)['rows']} == {'sent'}
    assert remote.held('wanted', '1000-2') == 1


def test_an_archived_list_blocks_only_its_own_rows(db, remote, xmas):
    two(db)
    wishlists.save(db, 'xmas', action='archive')
    db.commit()
    plan = sync.plan_pull(db, 'brickowl')
    rows = {r['wishlist_id']: r for r in plan['rows'] if r['kind'] == 'wanted'}
    assert rows['8101']['tickable'] and rows['8101']['state'] == 'add'
    assert not rows['8102']['tickable'] and rows['8102']['reason'] == 'The Brick Work wishlist Christmas is archived'
    result = sync.apply_pull(db, plan['id'])
    assert result['counts']['wishes_added'] == 1 and wish_count(db, '1000-3', 'default') == 1 and wish_count(db, '1000-4', 'xmas') == 0
    with pytest.raises(errors.ValidationFailed):
        sync.apply_pull(db, sync.plan_pull(db, 'brickowl')['id'], [rows['8102']['key']])


def test_the_list_name_shows_on_the_run_preview_and_the_row_keys_stay_whole(db, remote, xmas):
    two(db)
    form = dict(owned_dir='off', wishlist_dir='into', wishlists=TWO)
    sync_run.save_choices(db, form, 'brickowl')
    run, plans = sync_run.load(db, sync_run.start(db, source='brickowl')['id'])
    shown = {r['wishlist_id']: r for r in sync_run.rows(db, run, plans)}
    assert shown['8102']['list_name'] == 'Christmas' and shown['8101']['list_name'] == 'Wishlist'
    assert shown['8102']['key'].endswith('@8102') and shown['8102']['default'] == 'pull'
    done = sync_run.apply(db, run['id'], {'choice:' + r['key']: r['default'] for r in shown.values()})
    assert done['stages']['pull']['status'] == 'done' and wish_count(db, '1000-4', 'xmas') == 2
    assert {r['what']: r['linked'] for r in sync_run.what_syncs(db, 'brickowl')}['Wanted sets'] == '2 wishlists: Wishlist, Christmas'


def test_the_api_takes_the_new_form_the_old_form_and_refuses_both(v2, pair, remote):
    new = write(v2, '/sync/brickowl/link', 'put', dict(wishlists=[dict(wishlist_id='8101'), dict(wish_list='default', wishlist_id='8102')]))
    assert new.status_code == 422, new.json            # 'default' twice: one Brick Work list is linked once
    new = write(v2, '/sync/brickowl/link', 'put', dict(wishlists=[dict(wishlist_id='8101')]))
    assert new.status_code == 200, new.json
    validate(new, 'put_sync_by_source_link')
    assert new.json['data']['link']['wishlists'] == [dict(wish_list='default', wishlist_id='8101')]
    old = write(v2, '/sync/brickowl/link', 'put', dict(wish_list='default', wishlist_id=None))
    assert old.status_code == 200 and old.json['data']['link']['wishlists'] == []
    both = write(v2, '/sync/brickowl/link', 'put', dict(wishlists=[], wishlist_id='8101'))
    assert both.status_code == 422, both.json
    assert write(v2, '/sync/brickowl/link', 'put', dict(wishlists=[dict(wishlist_id='a b')])).status_code == 422


# --- the review of slice 4 ----------------------------------------------------------------------------------------------------

def test_a_first_pair_that_moves_down_takes_its_bare_bucket_along_and_one_that_goes_drops_it(db, remote, xmas):
    item = str(Coll(db).item('sets', '1000-3'))
    old = dict(at='2026-11-01T00:00:00', remote=dict(owned={}, wanted={item: 2}), here=dict(owned={}, wanted={item: 2}), kept=dict(wanted={item: [2, 3]}))
    sync.link(db, 'brickowl', {'wish_list': 'default', 'wishlist_id': '8101'})
    sync._put(db, 'brickowl', 'baseline', json.loads(json.dumps(old)))
    db.commit()
    sync.link(db, 'brickowl', dict(wishlists=[TWO[1], TWO[0]]))      # 8101 stays linked, no longer first
    got = baseline(db)
    assert sorted(got['remote']) == ['owned', 'wanted@8101'] and got['remote']['wanted@8101'] == {item: 2} and got['kept'] == {'wanted@8101': {item: [2, 3]}}
    sync._put(db, 'brickowl', 'link', dict(wish_list='default', wishlist_id='8101'))
    sync._put(db, 'brickowl', 'baseline', json.loads(json.dumps(old)))
    db.commit()
    sync.link(db, 'brickowl', dict(wishlists=[TWO[1]]))                                  # the first pair of the old link goes
    assert 'wanted' not in baseline(db)['remote'] and 'wanted@8101' not in baseline(db)['remote']
    sync._put(db, 'brickowl', 'link', dict(wish_list='default', wishlist_id='8101'))
    sync._put(db, 'brickowl', 'baseline', json.loads(json.dumps(old)))
    db.commit()
    sync.link(db, 'brickowl', dict(wishlists=[dict(wish_list='default', wishlist_id='8105')]))      # re-pointed: the bare bucket was 8101's
    assert 'wanted' not in baseline(db)['remote'] and 'wanted@8105' not in baseline(db)['remote']


def test_unlinking_the_last_pair_resets_the_list_here_and_an_archived_list_does_not_block_it(db, remote, xmas):
    sync.link(db, 'brickowl', {'wish_list': 'xmas', 'wishlist_id': '8102'})
    wishlists.save(db, 'xmas', action='archive')
    db.commit()
    link = sync.link(db, 'brickowl', dict(wishlists=[]))['link']
    assert link == dict(wishlists=[], wish_list='default', wishlist_id=None)
    link = sync.link(db, 'brickowl', {'wishlist_id': '8101'})['link']      # the documented default, not the stale list
    assert sync.pairs(link) == [dict(wish_list='default', wishlist_id='8101')]
    with pytest.raises(ValueError, match='active wishlist'):      # a new pair to an archived list is still refused
        sync.link(db, 'brickowl', dict(wishlists=[dict(wish_list='xmas', wishlist_id='8102')]))


def test_a_kept_pair_to_an_archived_list_can_stay_while_another_is_unlinked(db, remote, xmas):
    two(db)
    wishlists.save(db, 'xmas', action='archive')
    db.commit()
    link = sync.link(db, 'brickowl', dict(wishlists=[TWO[1]]))['link']      # the archived pair, as it was
    assert sync.pairs(link) == [TWO[1]]


def test_an_archived_list_row_keeps_its_reason_and_offers_nothing_in_a_both_ways_run(db, remote, xmas):
    remote.lots['w2'] = [['301', '1000-4', 2]]
    two(db)
    wishlists.save(db, 'xmas', action='archive')
    db.commit()
    sync_run.save_choices(db, dict(owned_dir='off', wishlist_dir='both', wishlists=TWO), 'brickowl')
    run, plans = sync_run.load(db, sync_run.start(db, source='brickowl')['id'])
    blocked = [r for r in sync_run.rows(db, run, plans) if r.get('wishlist_id') == '8102']
    assert len(blocked) == 1 and blocked[0]['state'] == 'unmatched' and blocked[0]['blocked'] == 'list_archived'
    assert blocked[0]['reason'] == 'The Brick Work wishlist Christmas is archived' and blocked[0]['options'] == [] and blocked[0]['default'] is None
    assert blocked[0]['list_name'] == 'Christmas'


def test_link_reads_the_stored_link_inside_its_transaction(db, remote, monkeypatch):
    seen = []
    real = sync._setting

    def spy(db_, source, name, *rest):
        if name == 'link':
            seen.append(db_.in_transaction)
        return real(db_, source, name, *rest)
    monkeypatch.setattr(sync, '_setting', spy)
    sync.link(db, 'brickowl', dict(wishlists=TWO[:1]))
    assert seen and seen[0] is True


def test_a_lone_list_here_with_several_pairs_is_a_clear_error_on_every_entry_point(db, remote, xmas):
    from brickwork.web import admin_ops
    two(db)
    with pytest.raises(errors.ValidationFailed, match='Send wishlists to change'):
        sync.link(db, 'brickowl', {'wish_list': 'xmas'})
    assert sync.pairs(sync.status(db, 'brickowl')['link']) == TWO
    from brickwork.core.connect import connect  # noqa: F401
    assert 'wish_list' in admin_ops.sync_command.__code__.co_varnames       # the CLI passes the same lone key to sync.link


def test_kept_rows_reads_a_bare_bucket_as_the_first_pairs_when_its_wishlist_is_left_out():
    existing = dict(wanted={'3': [2, 3]})
    assert sync.kept_rows([], [], existing=existing, skipped={'@8101'}, legacy='8101') == {'wanted@8101': {'3': [2, 3]}}
    assert sync.kept_rows([], [], existing=existing, skipped={'@8102'}, legacy='8101') == {}
    assert sync.left_out_lists({3, '@8101', '@8102'}) == {'8101', '8102'}


def test_a_wishlist_left_out_gets_no_baseline_and_no_last_synced_write(db, remote, xmas):
    b = Coll(db).item('sets', '1000-4')
    Coll(db).add_wish(b, quantity=2, wishlist='xmas')      # a wish the second wishlist holds too, so it would be marked Last synced
    two(db)
    plan = sync.plan_pull(db, 'brickowl')
    before = dict(at='2026-11-01T00:00:00', remote={'owned': {}, 'wanted@8102': {str(b): 7}}, here={'owned': {}, 'wanted@8102': {str(b): 7}})
    sync._put(db, 'brickowl', 'baseline', before)
    db.commit()
    marks = lambda left: [t for t in sync._synced_targets(db, plan, 'default', None, set(), ('wanted',), left) if t[0] == 'wish']      # noqa: E731
    assert len(marks(set())) == 1 and marks({'8102'}) == []
    assert sync.pull_marked_rows(db, plan, ('wanted',), {'8102'}) == 0 and sync.pull_marked_rows(db, plan, ('wanted',)) == 1
    sync.apply_pull(db, plan['id'], [], kept_skipped={'@8102'}, incoming=('wanted',))
    got = baseline(db)
    assert got['remote']['wanted@8102'] == {str(b): 7} and got['here']['wanted@8102'] == {str(b): 7}      # as it was, not this read
    assert 'wanted@8101' in got['remote']
def test_a_mark_only_pull_counts_no_row_of_a_wishlist_left_out(db, remote, xmas):
    b = Coll(db).item('sets', '1000-4')
    Coll(db).add_wish(b, quantity=2, wishlist='xmas')      # matched by the second wishlist only, which this run leaves out
    two(db)
    plan = sync.plan_pull(db, 'brickowl')
    sync.apply_pull(db, plan['id'], [], kept_skipped={'@8102'}, incoming=('wanted',), mark_only=True)
    row = db.execute("SELECT new_value FROM event WHERE entity_kind='sync' AND field='receipt' ORDER BY id DESC LIMIT 1").fetchone()
    assert json.loads(row[0])['marked'] == 0      # the receipt and the sync log count only rows written Last synced from


def test_the_names_of_unlinked_wishlists_are_pruned_and_written_with_the_link(db, remote, xmas):
    sync_run.save_choices(db, dict(owned_dir='off', wishlist_dir='both', wishlists=TWO, wishlist_names={'8101': 'Winter shelf', '8102': 'Christmas', '9999': 'Gone'}), 'brickowl')
    assert sync.status(db, 'brickowl')['link']['wishlist_names'] == {'8101': 'Winter shelf', '8102': 'Christmas'}
    sync.link(db, 'brickowl', dict(wishlists=TWO[:1]))      # unlinked through the API: its name goes with it
    assert sync.status(db, 'brickowl')['link']['wishlist_names'] == {'8101': 'Winter shelf'}


def test_a_send_row_of_a_list_archived_since_the_plan_is_failed_with_the_reason(db, remote, xmas):
    remote.lots['w2'] = []
    item = Coll(db).item('sets', '1000-4')
    Coll(db).add_wish(item, quantity=2, wishlist='xmas')
    two(db)
    plan = sync.plan_send(db, 'brickowl')
    keys = [r['key'] for r in plan['rows'] if r['kind'] == 'wanted' and r['wishlist_id'] == '8102' and r['tickable']]
    assert keys, [(r['key'], r['state'], r.get('reason')) for r in plan['rows']]
    wishlists.save(db, 'xmas', action='archive')
    db.commit()
    result = sync.apply_send(db, plan['id'], keys)
    assert [(r['result'], r['detail']) for r in result['rows']] == [('failed', 'The Brick Work wishlist Christmas is archived')]
    assert not [c for c in remote.calls if c[0].startswith('wishlist/create') or c[0].startswith('wishlist/update')]


def test_the_archived_reason_wins_over_the_send_side_reason(db, remote, xmas):
    remote.lots['w2'] = [['301', '1000-4', 2]]
    two(db)
    wishlists.save(db, 'xmas', action='archive')
    db.commit()
    sync_run.save_choices(db, dict(owned_dir='off', wishlist_dir='both', wishlists=TWO), 'brickowl')
    run, plans = sync_run.load(db, sync_run.start(db, source='brickowl')['id'])
    for r in plans['send']['rows']:      # a send-side reason that is not the archived one, on the same key
        if r.get('wishlist_id') == '8102':
            r.update(state='unmatched', tickable=False, reason='Brick Owl needs a set number like 1234-1')
            r.pop('blocked', None)
    row = [r for r in sync_run.rows(db, run, plans) if r.get('wishlist_id') == '8102'][0]
    assert row['blocked'] == 'list_archived' and row['reason'] == 'The Brick Work wishlist Christmas is archived'
