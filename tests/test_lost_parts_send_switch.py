"""The Lost Parts send is off by default, can be switched on, and sends nothing without a ticked row (#1961)."""
import pytest
from werkzeug.datastructures import MultiDict

from brickwork.core import admin, errors
from brickwork.core.sync import lost_parts_send, run as sync_run, run_job
from tests.app4 import app4, client  # noqa: F401
from tests.test_bw_sync_lost_parts import copy_of, raw
from tests.test_sync_rebrickable_page import apply_run, choose, connected, db_of, pair, remote, soup, start  # noqa: F401

KEY = lost_parts_send.row_key('1000-1', '3001', 4, False)


def owing(pair, remote):  # noqa: F811
    with db_of(pair) as db:
        copy_of(db, '1000-1', marks=[('3001', '4', 3)])
    remote.lists[1] = {'1000-1': 1}
    remote.lost = [raw('1000-1', '3001', 4, 1, number=1)]


def test_a_fresh_store_reads_off(client, remote, pair):  # noqa: F811
    connected(client, pair)
    with db_of(pair) as db:
        assert lost_parts_send.enabled(db) is False
        assert admin.settings(db)['rebrickable_lost_parts_send'] is False
        assert sync_run.directions(db)['lost'] in ('into', 'off')
    page = soup(client.get('/workbench/sync/rebrickable/choose'))
    radios = page.select('[data-rb-lost] input[name=lost_dir]')
    assert [i['value'] for i in radios] == ['into', 'both', 'to', 'off']
    checked = [i['value'] for i in radios if i.has_attr('checked')]
    assert checked and checked[0] not in ('to', 'both')
    selected = page.select_one('select[name=send_rule] option[selected]')
    assert selected is not None and selected['value'] == 'add_only'


@pytest.mark.parametrize('direction', ['to', 'both'])
def test_the_page_switches_it_on_and_off(client, remote, pair, direction):  # noqa: F811
    csrf = connected(client, pair)
    choose(client, csrf, lost_dir=direction)
    with db_of(pair) as db:
        assert lost_parts_send.enabled(db) is True
        assert sync_run.directions(db)['lost'] == direction
    choose(client, csrf, lost_dir='off')
    with db_of(pair) as db:
        assert lost_parts_send.enabled(db) is False
        assert sync_run.directions(db)['lost'] == 'off'


def test_patch_settings_switches_it_on_and_off_and_rejects_a_string(pair):  # noqa: F811
    with db_of(pair) as db:
        admin.patch_settings(db, {'rebrickable_lost_parts_send': True})
        assert lost_parts_send.enabled(db) is True
        admin.patch_settings(db, {'rebrickable_lost_parts_send': False})
        assert lost_parts_send.enabled(db) is False
        with pytest.raises(errors.ValidationFailed):
            admin.patch_settings(db, {'rebrickable_lost_parts_send': 'yes'})


@pytest.mark.parametrize('how', ['from the page', 'in one call', 'as a queued job'])
def test_nothing_goes_out_without_a_ticked_row(client, remote, pair, how):  # noqa: F811
    csrf = connected(client, pair)
    owing(pair, remote)
    run_id = start(client, csrf, lost_dir='to', owned_dir='off', wishlist_dir='off', send_rule='per_part')
    with db_of(pair) as db:
        assert [r['key'] for r in sync_run.load(db, run_id)[0]['lost_out']['rows'] if r['tickable']] == [KEY]
        if how == 'as a queued job':
            run_job.queue(db, run_id, MultiDict())
    if how == 'from the page':
        apply_run(client, csrf, run_id)
    with db_of(pair) as db:
        if how == 'in one call':
            sync_run.apply(db, run_id, MultiDict())
        run_job.drain(db)
    assert remote.lost_writes == []


def test_a_ticked_row_is_sent_from_the_page(client, remote, pair):  # noqa: F811
    csrf = connected(client, pair)
    owing(pair, remote)
    run_id = start(client, csrf, lost_dir='to', owned_dir='off', wishlist_dir='off', send_rule='per_part')
    with db_of(pair) as db:
        assert [r['key'] for r in sync_run.load(db, run_id)[0]['lost_out']['rows'] if r['tickable']] == [KEY]
    apply_run(client, csrf, run_id, lostsend=[KEY])
    with db_of(pair) as db:
        run_job.drain(db)
    assert remote.lost_writes


def test_the_command_line_cannot_switch_it_on(pair, monkeypatch):  # noqa: F811
    from brickwork.web import admin_ops
    monkeypatch.setenv('BW_DB_PATH', str(pair))
    with pytest.raises(ValueError, match='unsupported setting'):
        admin_ops.settings_set(lost_parts_send.KEY, 'true')
    with db_of(pair) as db:
        assert not lost_parts_send.enabled(db)
