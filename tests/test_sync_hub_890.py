"""#890: a BrickLink run and its undo appear in the Workbench Sync hub log. Invented data, no network."""
from contextlib import closing
import json

from brickwork.core.connect import connect
from brickwork.core.sync import bricklink_run, bricklink_stock
from brickwork.core.sync import run as sync_run
from brickwork.web import views  # noqa: F401 — load the web routes first: views and sync_views import each other
from tests.api2 import app4, coll, pair, world  # noqa: F401
from tests.app4 import client  # noqa: F401 — a signed-in client for the hub page
from tests.test_sync_bricklink_stock import FakeBrickLink, _header, _items, _lot
from tests.test_sync_hub import remote  # noqa: F401 — the fake Rebrickable and the environment API key


def test_bricklink_run_and_its_undo_are_in_the_sync_log(pair, world):
    from brickwork.web.sync_views import _log

    fake = FakeBrickLink(lots=[_lot(1001, quantity=100)], headers=[_header('1001')], items_by_order={'1001': _items()})
    with closing(connect(pair)) as db:
        bricklink_run.save_choices(db, dict(orders_dir='into', stock_dir='into', since_on='', since='',
                                            status='received_paid', region='eu'))
        run = bricklink_run.start(db, client=fake)
        bricklink_run.save_pick(db, run['id'], {'1001'}, lot_ids=['1001'])
        applied = bricklink_run.apply(db, run['id'], {'order:1001': 'pull', 'lot:1001': 'add'},
                                      client=fake, via='cli', actor='tester')
        order_event = applied['stages']['1001']['event']
        assert order_event is not None
        stock_event = db.execute("SELECT id FROM main.event WHERE entity_kind='sync' AND field=?",
                                 (bricklink_stock.FIELD,)).fetchone()[0]
        audit_id = db.execute("SELECT id FROM main.event WHERE entity_kind='sync' AND entity_id='bricklink' "
                              "AND field='run' ORDER BY id DESC LIMIT 1").fetchone()[0]

        pulled = next(r for r in _log(db) if r['id'] == audit_id)
        assert (pulled['source'], pulled['direction'], pulled['what'], pulled['state'], pulled['event']) == (
            'bricklink', 'Pulled', '1 order pulled · stock updated', 'Done', audit_id)
        assert all(r['id'] != stock_event for r in _log(db))   # the lot receipt is not a log row of its own

        sync_run.undo_run(db, order_event)

        after = _log(db)
        assert next(r for r in after if r['id'] == audit_id)['state'] == 'Undone'
        undo = next(r for r in after if r['direction'] == 'Undone' and r['what'] == f'Pull {stock_event} undone')
        assert undo['source'] == 'bricklink'


def _failed_stock_receipt(db):
    """A lot stage that fails still writes a stock receipt, with every count zero (#890)."""
    fake = FakeBrickLink(lots=[_lot(1001, quantity=100)])
    first = bricklink_stock.plan(db, fake)
    bricklink_stock.apply(db, dict(id='a' * 32, lots=first['lots'], picked_lots=None), {'lot:1001': 'add'})
    fake.lots = [_lot(1001, quantity=120)]
    second = bricklink_stock.plan(db, fake)
    db.execute('UPDATE main.stock SET quantity=105 WHERE id=?', (second['lots'][0]['stock_id'],))
    failed = bricklink_stock.apply(db, dict(id='b' * 32, lots=second['lots'], picked_lots=None), {'lot:1001': 'take'})
    assert failed['stages']['1001']['status'] == 'failed'
    return failed['event']


def _changed_stock_receipt(db):
    """A stock receipt whose lot really was added (#890)."""
    fake = FakeBrickLink(lots=[_lot(1002, quantity=10)])
    plan = bricklink_stock.plan(db, fake)
    applied = bricklink_stock.apply(db, dict(id='c' * 32, lots=plan['lots'], picked_lots=None), {'lot:1002': 'add'})
    assert applied['stages']['1002']['status'] == 'done'
    return applied['event']


def _run_row(db, events, at):
    """One BrickLink run audit row, with the events and time `bricklink_run` records (#890)."""
    cur = db.execute("INSERT INTO main.event(entity_kind, entity_id, field, new_value, at, via, actor) "
                     "VALUES('sync', 'bricklink', 'run', ?, ?, 'app', 'tester')",
                     (json.dumps(dict(run='r' * 32, events=events)), at))
    return cur.lastrowid


def test_bricklink_run_that_changed_nothing_says_nothing_changed(pair, world):
    from brickwork.web.sync_bricklink import _runs
    from brickwork.web.sync_views import _last_bricklink_sync, _log

    with closing(connect(pair)) as db:
        receipt = _failed_stock_receipt(db)
        saved = json.loads(db.execute("SELECT new_value FROM main.event WHERE id=?", (receipt,)).fetchone()[0])
        assert saved['counts'] == dict(lots_made=0, stock=0, edits=0, archived=0)
        audit_id = _run_row(db, [receipt], '2026-11-30T10:00:00+00:00')
        db.commit()

        run = next(r for r in _runs(db) if r['id'] == audit_id)
        assert (run['what'], run['state'], run['changed']) == ('Nothing changed', 'Nothing changed', False)
        assert run['event'] == receipt and run['undoable'] is True
        assert next(r for r in _log(db) if r['id'] == audit_id)['state'] == 'Nothing changed'
        assert _last_bricklink_sync(db) == 'Never'


def test_bricklink_last_sync_ignores_runs_that_changed_nothing(pair, world):
    from brickwork.web.sync_views import _last_bricklink_sync

    with closing(connect(pair)) as db:
        unchanged = _failed_stock_receipt(db)
        changed = _changed_stock_receipt(db)
        _run_row(db, [changed], '2026-11-20T09:00:00+00:00')
        _run_row(db, [unchanged], '2026-11-30T12:00:00+00:00')
        db.commit()

        assert _last_bricklink_sync(db) == '20 Nov · 09:00'


def test_last_import_is_the_last_file_import_not_undone(coll, world, tmp_path, monkeypatch):
    """An Add receipt is not an import, and an undone import no longer counts (#890). Invented data."""
    from brickwork.core import own_export, own_import, undo
    from brickwork.web import sync_views
    from tests.app4 import make_pair
    from tests.test_own_import import _repack

    content = own_export.build(coll.db)['content']

    def fresh_copy(name, data):
        if name != 'data/copy.jsonl':
            return data
        lines = data.splitlines()
        lines[0] = json.dumps(dict(json.loads(lines[0]), id='ffffffff-0000-4000-8000-000000000002')).encode()
        return b'\n'.join(lines) + b'\n'
    again = _repack(content, mutate=fresh_copy)

    # Show the stored time itself: two imports in one minute must still prove which receipt was picked.
    monkeypatch.setattr(sync_views, 'stamp', str)

    empty_dir = tmp_path / 'empty'
    empty_dir.mkdir()
    with closing(connect(make_pair(empty_dir, rich=True))) as db:
        def receipt_at(event_id):
            return db.execute('SELECT at FROM main.event WHERE id=?', (event_id,)).fetchone()[0]

        assert sync_views._last_import(db) == 'Never'

        planned = own_import.plan(db, content)
        first = own_import.apply(db, planned['id'], queue=False)
        first_at = receipt_at(first['event_id'])
        assert sync_views._last_import(db) == first_at

        planned = own_import.plan(db, again)
        second = own_import.apply(db, planned['id'], queue=False)
        assert second['counts']['copies'] == 1
        second_at = receipt_at(second['event_id'])
        assert sync_views._last_import(db) == second_at

        # An Add confirmation writes its own receipt, after the import: it is not an import.
        db.execute("INSERT INTO main.event(entity_kind, entity_id, field, new_value, at, via, actor) "
                   "VALUES('add', 'copy', 'receipt', ?, '2099-05-06T07:08:00Z', 'app', 'tester')",
                   (json.dumps(dict(counts=dict(copies=1))),))
        db.commit()
        assert sync_views._last_import(db) == second_at

        undo.undo_event(db, second['event_id'])
        assert sync_views._last_import(db) == first_at

        undo.undo_event(db, first['event_id'])
        assert sync_views._last_import(db) == 'Never'


def test_rebrickable_card_without_api_key_says_key_not_set(client, remote, monkeypatch):
    """A stored token alone is not a connected site on the hub (#890). Invented data, no network."""
    from bs4 import BeautifulSoup

    from tests.test_bw_sync import TOKEN

    # Store the user token while the key is set, as the connect step does, then take the key away.
    client.get('/workbench/sync')
    with client.session_transaction() as session:
        csrf = session['bw_add_csrf']
    assert client.post('/manage/sync/rebrickable/paste', data={'csrf_token': csrf, 'value': TOKEN}).status_code == 302

    monkeypatch.delenv('BW_REBRICKABLE_API_KEY', raising=False)
    missing = BeautifulSoup(client.get('/workbench/sync').data, 'html.parser').select_one('[data-sync-site=rebrickable] .sh-tag')
    assert missing.get_text(strip=True) == 'Key not set'
    assert 'sh-tag-dash' in missing.get('class', [])
    assert 'Connected' not in missing.get_text(strip=True)

    monkeypatch.setenv('BW_REBRICKABLE_API_KEY', 'synthetic-rebrickable-key')
    present = BeautifulSoup(client.get('/workbench/sync').data, 'html.parser').select_one('[data-sync-site=rebrickable] .sh-tag')
    assert present.get_text(strip=True) == 'Connected'
    assert 'sh-tag-dash' not in present.get('class', [])


def test_undoing_the_newest_pull_restores_the_last_sync(client, remote, pair, monkeypatch):
    """Two invented Rebrickable pulls, undone newest first: Last sync falls back to the older receipt, then to Never (#890)."""
    from unittest.mock import patch

    from bs4 import BeautifulSoup

    from brickwork.core import sync
    from brickwork.web import sync_views
    from tests.test_bw_sync import TOKEN

    monkeypatch.setattr(sync_views, 'stamp', str)      # show the stored times themselves, not rounded to the minute

    with closing(connect(pair)) as db:
        sync.paste(db, 'rebrickable', TOKEN)
        sync.link(db, 'rebrickable', {'owned': [1, 2], 'wishlist': 9, 'send_to': 1})

        def pull(at):
            plan_id = sync.plan_pull(db, 'rebrickable', http=remote)['id']
            with patch.object(sync, 'store_now', return_value=at):
                result = sync.apply_pull(db, plan_id)
            db.commit()
            return result['event_id']

        def event_at(event_id):
            return db.execute('SELECT at FROM main.event WHERE id=?', (event_id,)).fetchone()[0]

        def card():
            element = BeautifulSoup(client.get('/workbench/sync').data, 'html.parser').select_one('[data-sync-site=rebrickable]')
            return element.select_one('.sh-meta').get_text(' ', strip=True), element.get_text(' ', strip=True)

        first_at, second_at = '2026-11-20T09:00:00.000Z', '2026-11-30T10:00:00.000Z'
        first = pull(first_at)
        second = pull(second_at)
        assert second_at in card()[0] and 'In sync' in card()[1]

        sync.undo(db, second)
        db.commit()
        assert event_at(first) in card()[0] and second_at not in card()[0]

        sync.undo(db, first)
        db.commit()
        assert 'Never' in card()[0] and 'In sync' not in card()[1]
