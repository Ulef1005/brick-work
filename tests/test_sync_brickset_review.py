"""#690 review round 1: the Brickset Choose page and the run that follows it."""
import pytest

from brickwork.core.sync import brickset_fields
from brickwork.core.sync import run as sync_run
from tests.app4 import Coll, app4, client, pair  # noqa: F401
from tests.test_bw_sync import EXTRA
from tests.test_sync_brickset_page import (BASE, apply_run, choose, connected, copies, db_of, preview_of, remote,
                                           soup)  # noqa: F401
from tests.test_sync_brickset_run_fields import (_copy, _getsets, _kind_rows, _tags, ALL_FIELDS,  # noqa: F401
                                                 _remote_fields)
from brickwork.web import views  # noqa: F401  (loads the web app first; sync_views alone is circular)
from brickwork.web import sync_views


@pytest.fixture
def pair(tmp_path):  # noqa: F811
    from tests.app4 import make_pair
    return make_pair(tmp_path, rich=True, extra_dump=EXTRA)


def run_from_saved(client, csrf):
    response = client.post(BASE + '/start', data={'csrf_token': csrf})
    assert response.status_code == 302 and '/run/' in response.location
    return response.location.split('/run/')[1].split('/')[0]


def test_saving_fields_does_not_rewrite_the_two_directions(client, remote, pair):
    csrf = connected(client, pair)
    choose(client, csrf, start='0', owned_dir='into', wishlist_dir='to')
    with db_of(pair) as db:
        assert sync_run.directions(db, 'brickset') == dict(owned='into', wishlist='to', parts='off', lost='off')
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'wanted'], sets_dir_was='')
    with db_of(pair) as db:
        d = sync_run.directions(db, 'brickset')
    assert (d['owned'], d['wishlist']) == ('into', 'to')
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'wanted'], sets_dir_was='', sets_dir='both')
    with db_of(pair) as db:
        d = sync_run.directions(db, 'brickset')
    assert (d['owned'], d['wishlist']) == ('both', 'both')
    choose(client, csrf, start='0', fields_posted='1', field=['wanted'], sets_dir_was='both', sets_dir='both')
    with db_of(pair) as db:
        d = sync_run.directions(db, 'brickset')
    assert (d['owned'], d['wishlist']) == ('off', 'both')
    response = client.post(BASE + '/choose', data={'csrf_token': csrf, 'start': '0', 'wish_list': 'default', 'sets_dir': 'off'})
    assert response.status_code == 302
    with db_of(pair) as db:
        d = sync_run.directions(db, 'brickset')
    assert (d['owned'], d['wishlist']) == ('off', 'both')


def test_the_choose_page_shows_mixed_directions_and_one_radio(client, remote, pair):
    csrf = connected(client, pair)
    choose(client, csrf, start='0', owned_dir='into', wishlist_dir='to')
    page = soup(client.get(BASE + '/choose'))
    assert not page.select('input[name=sets_dir][checked]')
    assert page.select_one('[data-rb-mixed]').get_text(' ', strip=True) == 'Owned sets are Into Brick Work; wanted sets are To Brickset. Pick one to change both.'
    assert page.select_one('input[name=sets_dir_was]')['value'] == ''
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'wanted'], sets_dir='into', sets_dir_was='')
    page = soup(client.get(BASE + '/choose'))
    assert page.select_one('input[name=sets_dir][checked]')['value'] == 'into'
    assert page.select_one('input[name=sets_dir_was]')['value'] == 'into'
    assert not page.select('[data-rb-mixed]')
    choose(client, csrf, start='0', fields_posted='1', field=['wanted'], sets_dir='into', sets_dir_was='into')
    page = soup(client.get(BASE + '/choose'))
    assert not page.select_one('input[name=field][value=owned]').has_attr('checked')


def test_a_never_saved_install_reads_no_fields_and_no_flag_labels(client, remote, pair):
    csrf = connected(client, pair)
    _remote_fields(remote)
    before = _getsets(remote)
    run_id = run_from_saved(client, csrf)
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        assert run['fields'] is None and plans['fields'] is None
    assert [m for m, _ in remote.calls if m == 'getUserFlagLabels'] == []
    plain = _getsets(remote) - before
    before = _getsets(remote)
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'wanted'], sets_dir='both')
    run_from_saved(client, csrf)
    assert _getsets(remote) - before == plain
    before = _getsets(remote)
    choose(client, csrf, start='0', fields_posted='1', field=ALL_FIELDS, flag=[1, 2], sets_dir='both', sets_dir_was='both')
    run_id = run_from_saved(client, csrf)
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        assert run['fields'] is not None and plans['fields'] is not None


def test_a_bad_saved_field_row_reads_as_nothing_ticked(client, remote, pair):
    with db_of(pair) as db:
        assert db.execute("SELECT 1 FROM setting WHERE key='brickset_sync_fields'").fetchone() is None
        defaults = brickset_fields.choices(db)
        assert {k for k, v in defaults['fields'].items() if v} == {'owned', 'wanted', 'qty_owned', 'qty_wanted'}
        assert defaults['flags'] == [] and defaults['minifigs'] == 'off'
        assert brickset_fields.effective(db) == defaults
        for raw in ('{not json', 'null'):
            db.execute("INSERT OR REPLACE INTO main.setting(key, value) VALUES('brickset_sync_fields', ?)", (raw,))
            db.commit()
            choices = brickset_fields.choices(db)
            assert not any(choices['fields'].values()) and choices['flags'] == []
    csrf = connected(client, pair)
    choose(client, csrf, start='0', fields_posted='1', field=['notes'], flag=[2])
    with db_of(pair) as db:
        assert brickset_fields.effective(db) == brickset_fields.choices(db)


def test_what_syncs_has_a_minifigures_row_only_when_its_direction_is_not_off(client, remote, pair):
    csrf = connected(client, pair)
    rows = lambda: [[c.get_text(' ', strip=True) for c in tr.select('td')] for tr in soup(client.get(BASE)).select('[data-rb-what] tbody tr')]  # noqa: E731
    fields = ['owned', 'wanted', 'qty_owned', 'qty_wanted', 'notes']
    choose(client, csrf, start='0', fields_posted='1', field=fields, flag=[2], sets_dir='to')
    assert rows() == [['Owned sets', 'To Brickset', 'Quantities'], ['Wanted sets', 'To Brickset', 'The Wishlist wishlist, with quantity']]
    choose(client, csrf, start='0', fields_posted='1', field=fields, flag=[2], minifigs='both', sets_dir='to', sets_dir_was='to')
    remote.calls.clear()
    assert rows()[-1] == ['Minifigures', 'Both ways', 'Loose figures and the wanted list, pulled only']
    assert remote.calls == []


def test_an_unticked_quantity_compares_presence_only(client, remote, pair):
    csrf = connected(client, pair)
    remote.owned['1000-1'] = (1001, 4)
    with db_of(pair) as db:
        Coll(db).add_copy('1000-1')
        Coll(db).add_copy('1000-1')
    choose(client, csrf, start='0', fields_posted='1', field=['owned'], sets_dir='into')
    run_id = run_from_saved(client, csrf)
    page = preview_of(client, run_id)
    assert not [r for r in page.select('[data-sy-row]') if '1000-1' in r.get_text(' ', strip=True)]
    apply_run(client, csrf, run_id, page)
    assert copies(pair, '1000-1') == 2
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'qty_owned'], sets_dir='into', sets_dir_was='into')
    run_id = run_from_saved(client, csrf)
    page = preview_of(client, run_id)
    assert [r for r in page.select('[data-sy-row]') if '1000-1' in r.get_text(' ', strip=True)]


def test_an_unticked_quantity_still_adds_the_set(client, remote, pair):
    csrf = connected(client, pair)
    remote.owned['1000-1'] = (1001, 4)
    choose(client, csrf, start='0', fields_posted='1', field=['owned'], sets_dir='into')
    run_id = run_from_saved(client, csrf)
    apply_run(client, csrf, run_id)
    assert copies(pair, '1000-1') == 1


def test_a_failed_fields_stage_shows_its_message_on_the_result(client, remote, pair, monkeypatch):
    csrf = connected(client, pair)
    _remote_fields(remote)
    choose(client, csrf, start='0', fields_posted='1', field=ALL_FIELDS, flag=[1, 2], sets_dir='both')
    run_id = run_from_saved(client, csrf)

    def boom(*args, **kwargs):
        raise ValueError('fields boom')

    monkeypatch.setattr(sync_run.set_fields, 'apply', boom)
    apply_run(client, csrf, run_id, preview_of(client, run_id))
    result = soup(client.get(f'{BASE}/run/{run_id}/result'))
    assert any('fields boom' in b.get_text(' ', strip=True) for b in result.select('.bk-banner'))


def test_a_fields_only_run_is_in_last_runs_and_its_pull_can_be_undone(client, remote, pair):
    csrf = connected(client, pair)
    _remote_fields(remote)
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'notes'], sets_dir='into')
    run_id = run_from_saved(client, csrf)
    apply_run(client, csrf, run_id)
    with db_of(pair) as db:
        assert _copy(db)[0][1] == 'from brickset'
    site = soup(client.get(BASE))
    assert any('read from Brickset' in r.get_text(' ', strip=True) for r in site.select('[data-rb-runs] .sr-run'))
    with db_of(pair) as db:
        run, _ = sync_run.load(db, run_id)
        assert sync_views._receipt_source(db, run['stages']['fields']['event']) == 'brickset'
        assert any(r['direction'] == 'Pulled' and r.get('event') and 'read from Brickset' in r['what']
                   for r in sync_views._log(db, source='brickset'))
    result = soup(client.get(f'{BASE}/run/{run_id}/result'))
    undo = result.select_one('form[action$="/undo"] input[name=event]')
    assert undo is not None
    response = client.post(BASE + '/undo', data={'csrf_token': csrf, 'event': undo['value']})
    assert response.status_code == 302
    with db_of(pair) as db:
        assert _copy(db)[0][1] is None


def test_only_ticked_flags_are_renamed(client, remote, pair):
    csrf = connected(client, pair)
    remote.owned['2070-1'] = (1003, 1)
    remote.flags['2070-1'] = {3}
    remote.labels = []
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'notes'], flag=[3], sets_dir='into')
    run_id = run_from_saved(client, csrf)
    apply_run(client, csrf, run_id)
    with db_of(pair) as db:
        assert 'Brickset flag 3' in _tags(db, _copy(db)[0][0])
    remote.labels = [{'flagNo': 3, 'label': 'Gift'}, {'flagNo': 1, 'label': 'Display'}]
    remote.flags['2070-1'] = {1, 3}
    with db_of(pair) as db:
        db.execute("DELETE FROM setting WHERE key='brickset_flag_labels'")
        db.commit()
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'notes'], flag=[1], sets_dir='into', sets_dir_was='into')
    run_id = run_from_saved(client, csrf)
    with db_of(pair) as db:
        run, plans = sync_run.load(db, run_id)
        assert plans['fields']['renames'] == []
    apply_run(client, csrf, run_id)
    with db_of(pair) as db:
        assert 'Brickset flag 3' in _tags(db, _copy(db)[0][0])


# #690 review round 2


def test_new_and_used_counts_is_unticked_by_default_and_can_be_ticked_and_saved(client, remote, pair):
    csrf = connected(client, pair)
    page = soup(client.get(BASE + '/choose'))
    box = page.select_one('input[name=field][value=counts]')
    assert box is not None and not box.has_attr('disabled') and not box.has_attr('checked')
    with db_of(pair) as db:
        assert brickset_fields.choices(db)['fields']['counts'] is False
    choose(client, csrf, start='0', fields_posted='1', field=['owned', 'counts'], sets_dir='into')
    box = soup(client.get(BASE + '/choose')).select_one('input[name=field][value=counts]')
    assert box is not None and box.has_attr('checked')
    with db_of(pair) as db:
        assert brickset_fields.choices(db)['fields']['counts'] is True


def test_the_result_counts_only_the_rows_it_changed(client, remote, pair):
    csrf = connected(client, pair)
    _remote_fields(remote)
    choose(client, csrf, start='0', fields_posted='1', field=ALL_FIELDS, flag=[1, 2], sets_dir='into')
    run_id = run_from_saved(client, csrf)
    apply_run(client, csrf, run_id, preview_of(client, run_id))
    with db_of(pair) as db:
        run, _ = sync_run.load(db, run_id)
    c = run['stages']['fields']['counts']
    assert c.get('tags_created', 0) or c.get('renamed', 0)      # the case the review found: tag rows on top of the field rows
    p = (run['stages'].get('pull') or {}).get('counts') or {}
    want = (sum(p.get(k, 0) for k in ('copies', 'stock', 'wishes_added', 'wishes_changed', 'lost_added', 'lost_replaced', 'lost_cleared'))
            + sum(c.get(k, 0) for k in ('notes', 'flags', 'ratings', 'priorities')))
    head = soup(client.get(f'{BASE}/run/{run_id}/result')).select_one('[data-rb-here] h2').get_text(' ', strip=True)
    assert f'{want} changed' in head or (want == 0 and 'changed' not in head)


def test_the_flag_names_are_read_outside_the_write_lock(client, remote, pair, monkeypatch):
    csrf = connected(client, pair)
    from brickwork.core import transaction as tx
    seen = []
    real = sync_run.adapters.adapter

    def spy(*args, **kwargs):
        a = real(*args, **kwargs)
        original = a.flag_labels

        def labels():
            seen.append(tx.in_transaction(db_now[0]) if hasattr(tx, 'in_transaction') else db_now[0].in_transaction)
            return original()
        a.flag_labels = labels
        return a

    db_now = [None]
    real_store = brickset_fields.store_labels

    def store(db, found):
        db_now[0] = db
        return real_store(db, found)
    monkeypatch.setattr(sync_run.adapters, 'adapter', lambda db, *a, **k: (db_now.__setitem__(0, db), spy(db, *a, **k))[1])
    monkeypatch.setattr(brickset_fields, 'store_labels', store)
    choose(client, csrf, start='0', fields_posted='1', field=['owned'], flag=[1], sets_dir='into')
    assert seen and not any(seen)
