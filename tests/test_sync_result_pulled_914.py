"""#914 items 4 and 5: Brick Owl sync result page after a failed pull and with a merged archived-wishlist row."""
import re

from cryptography.fernet import Fernet
import pytest

from brickwork.core import errors, sync
from brickwork.core.sources import base
from brickwork.core.sync import SLOWED, UNANSWERED, adapters
from brickwork.core.sync import run as sync_run
from brickwork.core.sync import run_job
from brickwork.web.sync_site import REFUSED_TEXTS
from tests.app4 import Coll, app4, client  # noqa: F401
from tests.sources4 import keyed, unkeyed
from tests.test_sync_brickowl_page import BASE, db_of, form_of, link_of, pair, preview_apply, soup, start, text, token  # noqa: F401
from tests.test_sync_brickowl_wishlists_522 import Two


@pytest.fixture
def remote(pair, monkeypatch):
    unkeyed(monkeypatch)
    keyed(monkeypatch, 'brickowl')
    monkeypatch.setenv('BW_SECRET_KEY', Fernet.generate_key().decode())
    monkeypatch.setattr(base.time, 'sleep', lambda _: None)
    fake = Two()
    fake.minimum_spacing = 0
    monkeypatch.setattr(base, 'transport', fake)
    monkeypatch.setattr(adapters, 'transport', fake)
    with db_of(pair) as db:
        db.execute("INSERT INTO main.wishlist(id, name, sort, created_at) VALUES('xmas', 'Christmas', 5, '2026-11-01T00:00:00Z')")
        db.commit()
    return fake


def post(client, csrf, **data):
    base_data = {'csrf_token': csrf, 'owned_dir': 'both', 'wishlist_dir': 'both', 'wishlists_read': '1'}
    return client.post(BASE + '/choose', data={**base_data, **data})


def test_914_item4_a_pull_is_all_or_nothing_so_a_failed_one_names_no_row_as_added(client, remote, pair, monkeypatch):
    """The result counts ticked rows as pulled only when the stage is done; a done stage wrote every one of them (one transaction)."""
    remote.lots = {'owned': [['1', '1000-2', 1], ['2', '1000-3', 1]], 'wanted': [], 'w2': []}
    csrf = token(client)
    found = post(client, csrf, wishlist_dir='off', wishlist_id=['8101'], **{'wish_list:8101': 'default'})
    run_id = re.search(r'/run/([0-9a-f]{32})/pick', found.location)[1]
    ids = [i['value'] for i in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('input[name=item]')]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': ids})
    real, rows = sync._take_row, []

    def second_row_fails(db, plan, row, *args):
        rows.append(row['key'])
        if len(rows) == 2:
            raise errors.ValidationFailed('This row cannot be written')
        return real(db, plan, row, *args)

    monkeypatch.setattr(sync, '_take_row', second_row_fails)
    with db_of(pair) as db:
        before = db.execute('SELECT COUNT(*) FROM main.copy WHERE archived_at IS NULL').fetchone()[0]
    preview_apply(client, remote, pair, run_id, csrf)
    with db_of(pair) as db:
        run, _plans = sync_run.load(db, run_id)
        assert len(rows) == 2 and run['stages']['pull']['status'] == 'failed', run['stages']
        assert db.execute('SELECT COUNT(*) FROM main.copy WHERE archived_at IS NULL').fetchone()[0] == before
    words = text(soup(client.get(f'{BASE}/run/{run_id}/result')))
    assert 'added to Sets' not in words, words


def test_914_item5_merged_row_blocked_by_archived_wish_list_is_listed_once_under_archived_only(client, remote, pair):
    remote.lots = {'owned': [], 'wanted': [], 'w2': [['301', '1000-4', 2]]}
    remote.batch_entries['1000-4'] = dict(code=429, body={'error': 'Too many requests'})
    csrf = token(client)
    post(client, csrf, start='0', wishlist_id=['8101', '8102'], **{'wish_list:8101': 'default', 'wish_list:8102': 'xmas'})
    with db_of(pair) as db:
        db.execute("UPDATE main.wishlist SET archived_at='2026-11-02T00:00:00Z' WHERE id='xmas'")
        db.commit()
    run_id = re.search(r'/run/([0-9a-f]{32})/pick', client.post(f'{BASE}/start', data={'csrf_token': csrf}).location)[1]
    ids = [i['value'] for i in soup(client.get(f'{BASE}/run/{run_id}/pick')).select('input[name=item]')]
    client.post(f'{BASE}/run/{run_id}/pick', data={'csrf_token': csrf, 'item': ids})
    preview_apply(client, remote, pair, run_id, csrf)
    skipped = soup(client.get(f'{BASE}/run/{run_id}/result')).select_one('[data-rb-skipped]')
    all_ledes = [text(p) for p in skipped.select('p.sr-lede')]
    with_set = [line for line in all_ledes if '1000-4' in line]
    assert len(with_set) == 1 and with_set[0].count('1000-4') == 1, all_ledes
    assert 'archived Brick Work wishlist' in with_set[0], with_set[0]
    held_reasons = (SLOWED, UNANSWERED, REFUSED_TEXTS.get(UNANSWERED, UNANSWERED))
    assert not any(reason in with_set[0] for reason in held_reasons), with_set[0]
