"""#890: a BrickLink run and its undo appear in the Workbench Sync hub log. Invented data, no network."""
from contextlib import closing
import json
import pytest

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
        undo = next(r for r in after if r['direction'] == 'Undone' and r['what'] == 'BrickLink run undone')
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
        assert run['event'] == receipt and run['undoable'] is False
        assert next(r for r in _log(db) if r['id'] == audit_id)['state'] == 'Nothing changed'
        assert _last_bricklink_sync(db) == 'Never'


def test_bricklink_run_undone_is_undone_and_not_undoable(pair, world):
    from brickwork.web.sync_bricklink import _runs

    fake = FakeBrickLink(lots=[_lot(1002, quantity=100)], headers=[_header('1001')], items_by_order={'1001': _items()})
    with closing(connect(pair)) as db:
        bricklink_run.save_choices(db, dict(orders_dir='into', stock_dir='into', since_on='', since='',
                                            status='received_paid', region='eu'))
        run = bricklink_run.start(db, client=fake)
        bricklink_run.save_pick(db, run['id'], {'1001'}, lot_ids=['1002'])
        applied = bricklink_run.apply(db, run['id'], {'order:1001': 'pull', 'lot:1002': 'add'},
                                      client=fake, via='cli', actor='tester')
        order_event = applied['stages']['1001']['event']
        assert order_event is not None
        stock_event = db.execute("SELECT id FROM main.event WHERE entity_kind='sync' AND field=?",
                                 (bricklink_stock.FIELD,)).fetchone()[0]
        undone_audit_id = db.execute("SELECT id FROM main.event WHERE entity_kind='sync' AND entity_id='bricklink' "
                                     "AND field='run' ORDER BY id DESC LIMIT 1").fetchone()[0]

        before = next(r for r in _runs(db) if r['id'] == undone_audit_id)
        assert (before['state'], before['undoable']) == ('Done', True)

        sync_run.undo_run(db, order_event)
        assert db.execute('SELECT count(*) FROM event_undo WHERE event_id IN (?, ?)',
                          (order_event, stock_event)).fetchone()[0] == 2

        undone_run = next(r for r in _runs(db) if r['id'] == undone_audit_id)
        assert (undone_run['state'], undone_run['undoable']) == ('Undone', False)

        zero_receipt = _failed_stock_receipt(db)
        zero_audit_id = _run_row(db, [zero_receipt], '2026-12-01T10:00:00+00:00')
        empty_audit_id = _run_row(db, [], '2026-12-01T11:00:00+00:00')
        db.commit()

        runs = {r['id']: r for r in _runs(db)}
        assert (runs[zero_audit_id]['state'], runs[zero_audit_id]['undoable']) == ('Nothing changed', False)
        assert (runs[empty_audit_id]['state'], runs[empty_audit_id]['undoable']) == ('Nothing changed', False)


def test_bricklink_last_sync_ignores_runs_that_changed_nothing(pair, world):
    from brickwork.web.sync_views import _last_bricklink_sync

    with closing(connect(pair)) as db:
        unchanged = _failed_stock_receipt(db)
        changed = _changed_stock_receipt(db)
        _run_row(db, [changed], '2026-11-20T09:00:00+00:00')
        _run_row(db, [unchanged], '2026-11-30T12:00:00+00:00')
        db.commit()

        assert _last_bricklink_sync(db).striptags() == '20 Nov · 09:00 UTC'


def test_bricklink_last_sync_skips_runs_that_are_all_undone(pair, world):
    """Two invented BrickLink runs that pulled an order: undoing the newer falls back to the older, then Never (#890)."""
    from brickwork.web.sync_views import _last_bricklink_sync

    with closing(connect(pair)) as db:
        def order_event():
            cur = db.execute("INSERT INTO main.event(entity_kind, entity_id, field, new_value, at, via, actor) "
                             "VALUES('sync', 'bricklink', 'order', ?, '2026-11-20T09:00:00+00:00', 'app', 'tester')",
                             (json.dumps(dict(number='1001-1')),))
            return cur.lastrowid

        older_event, newer_event = order_event(), order_event()
        _run_row(db, [older_event], '2026-11-20T09:00:00+00:00')
        _run_row(db, [newer_event], '2026-11-30T12:00:00+00:00')
        db.commit()
        assert _last_bricklink_sync(db).striptags() == '30 Nov · 12:00 UTC'

        def undo(event_id):
            undo_id = db.execute("INSERT INTO main.event(entity_kind, entity_id, field, new_value, at, via, actor) "
                                 "VALUES('sync', 'bricklink', 'undo', ?, '2026-12-01T10:00:00+00:00', 'app', 'tester')",
                                 (json.dumps(dict(undoes=event_id)),)).lastrowid
            db.execute('INSERT INTO main.event_undo(event_id, undo_event_id) VALUES(?, ?)', (event_id, undo_id))
            db.commit()

        undo(newer_event)
        assert _last_bricklink_sync(db).striptags() == '20 Nov · 09:00 UTC'
        undo(older_event)
        assert _last_bricklink_sync(db) == 'Never'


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


def test_brickset_card_with_stored_hash_and_no_api_key_reads_key_not_set(client, monkeypatch):
    """A stored Brickset user hash alone is not a connected site on the hub (#890). Invented data, no network."""
    from bs4 import BeautifulSoup

    from tests.test_bw_sync import TOKEN

    # Store the user hash while the key is set, as the connect step does, then take the key away.
    monkeypatch.setenv('BW_BRICKSET_API_KEY', 'synthetic-brickset-key')
    client.get('/workbench/sync')
    with client.session_transaction() as session:
        csrf = session['bw_add_csrf']
    assert client.post('/manage/sync/brickset/paste', data={'csrf_token': csrf, 'value': TOKEN}).status_code == 302

    monkeypatch.delenv('BW_BRICKSET_API_KEY', raising=False)
    card = BeautifulSoup(client.get('/workbench/sync').data, 'html.parser').select_one('[data-sync-site=brickset]')
    missing = card.select_one('.sh-tag')
    assert missing.get_text(strip=True) == 'Key not set'
    assert 'sh-tag-dash' in missing.get('class', [])
    assert 'Connected' not in card.get_text(' ', strip=True)

    monkeypatch.setenv('BW_BRICKSET_API_KEY', 'synthetic-brickset-key')
    present = BeautifulSoup(client.get('/workbench/sync').data, 'html.parser').select_one('[data-sync-site=brickset] .sh-tag')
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


def test_brickset_undo_of_the_newest_pull_restores_last_sync(client, pair, monkeypatch):
    """Two invented Brickset pulls, undone newest first: Last sync falls back to the older receipt, then to Never (#890)."""
    from unittest.mock import patch

    from bs4 import BeautifulSoup

    from brickwork.core import sync
    from brickwork.web import sync_views
    from tests.test_bw_sync import TOKEN

    monkeypatch.setattr(sync_views, 'stamp', str)      # show the stored times themselves, not rounded to the minute

    with closing(connect(pair)) as db:
        sync.paste(db, 'brickset', TOKEN)
        sync.link(db, 'brickset', {'wish_list': 'default'})

        def pull(at):
            plan_id = sync.plan_pull(db, 'brickset', fetched=(None, {'wish_list': 'default'}, {'owned': {}, 'wanted': {}}))['id']
            with patch.object(sync, 'store_now', return_value=at):
                result = sync.apply_pull(db, plan_id)
            db.commit()
            return result['event_id']

        def event_at(event_id):
            return db.execute('SELECT at FROM main.event WHERE id=?', (event_id,)).fetchone()[0]

        def last_sync_text():
            element = BeautifulSoup(client.get('/workbench/sync').data, 'html.parser').select_one('[data-sync-site=brickset]')
            return element.select_one('.sh-meta').get_text(' ', strip=True)

        first_at, second_at = '2026-11-20T09:00:00.000Z', '2026-11-30T10:00:00.000Z'
        first = pull(first_at)
        second = pull(second_at)
        assert sync_views._last_sync(sync.status(db, 'brickset')) == second_at
        assert second_at in last_sync_text()

        sync.undo(db, second)
        db.commit()
        assert sync_views._last_sync(sync.status(db, 'brickset')) == event_at(first)
        assert event_at(first) in last_sync_text() and second_at not in last_sync_text()

        sync.undo(db, first)
        db.commit()
        assert sync_views._last_sync(sync.status(db, 'brickset')) == 'Never'
        assert 'Never' in last_sync_text()


def test_last_import_counts_the_import_page_shapes_not_plain_adds(tmp_path, monkeypatch):
    """Import page runs (CSV, BrickLink XML, order XML) count for Last import; plain Adds do not (#890). Invented data."""
    from brickwork.core import add, import_page
    from brickwork.core.sources.base import audit_origin
    from brickwork.web import sync_views
    from tests.app4 import make_pair
    from tests.test_import_page import ORDER

    monkeypatch.setattr(sync_views, 'stamp', str)

    # 1. A plain Add (no import meta) leaves _last_import as 'Never'.
    plain_dir = tmp_path / 'plain'
    plain_dir.mkdir()
    with closing(connect(make_pair(plain_dir, rich=True))) as db:
        assert sync_views._last_import(db) == 'Never'
        batch = 'a' * 32
        proposal = add.resolve(db, [dict(kind='set', number='1000-1', quantity=1)], 'owned')['items']
        for row in proposal:
            row['decision'] = ''
        checked = add.validate_edits(db, proposal, [dict(r) for r in proposal], batch=batch)
        with audit_origin('app'):
            assert add.confirm(db, checked, batch=batch)
        assert sync_views._last_import(db) == 'Never'

    imports_dir = tmp_path / 'imports'
    imports_dir.mkdir()
    with closing(connect(make_pair(imports_dir, rich=True))) as db:
        def drive(fmt, name, data):
            ident = import_page.create(db, fmt, name, data=data)['id']
            import_page.preview(db, ident)
            return ident, import_page.run(db, ident)

        def batch_at(batch):
            return db.execute(
                "SELECT at FROM main.event WHERE entity_kind='add' AND field='receipt' AND entity_id=? ORDER BY id DESC LIMIT 1",
                (batch,),
            ).fetchone()[0]

        def event_at(event_id):
            return db.execute('SELECT at FROM main.event WHERE id=?', (event_id,)).fetchone()[0]

        assert sync_views._last_import(db) == 'Never'

        # 2. Rebrickable CSV, Brickset CSV and BrickLink XML wanted list each advance _last_import; undoing newest falls back.
        _rb_id, rb_res = drive('rebrickable_csv', 'sets.csv', b'set_num,quantity\n1000-1,1\n')
        assert rb_res['batches']
        assert sync_views._last_import(db) == batch_at(rb_res['batches'][-1])

        bs_csv = ('SetID,Number,Variant,Own,QtyOwned,QtyOwnedNew,QtyOwnedUsed,Want,QtyWanted\n'
                  '"2","1000","2","X","1","0","1","","0"\n').encode()
        _bs_id, bs_res = drive('brickset_csv', 'Brickset-list.csv', bs_csv)
        assert bs_res['batches']
        bs_stamp = sync_views._last_import(db)
        assert bs_stamp == batch_at(bs_res['batches'][-1])

        wl_xml = (b'<WANTEDLIST>'
                  b'<ITEM><ITEMTYPE>P</ITEMTYPE><ITEMID>3001</ITEMID><COLOR>5</COLOR><MINQTY>1</MINQTY></ITEM>'
                  b'<ITEM><ITEMTYPE>P</ITEMTYPE><ITEMID>3023</ITEMID><COLOR>15</COLOR><MINQTY>1</MINQTY></ITEM>'
                  b'</WANTEDLIST>')
        wl_id, wl_res = drive('bricklink_xml', 'wanted.xml', wl_xml)
        assert wl_res['batches']
        assert sync_views._last_import(db) == batch_at(wl_res['batches'][-1])

        import_page.undo(db, wl_id)
        assert sync_views._last_import(db) == bs_stamp

        # 3. BrickLink order XML advances _last_import; undoing it falls back to the previous import.
        ord_id, ord_res = drive('bricklink_orders', 'order.xml', ORDER)
        assert ord_res['order_id'] and ord_res['event_id']
        assert sync_views._last_import(db) == event_at(ord_res['event_id'])

        import_page.undo(db, ord_id)
        assert sync_views._last_import(db) == bs_stamp


def test_last_import_stops_at_the_newest_live_import_folder(tmp_path, monkeypatch):
    """Newest-first scan skips corrupt metas and stops at the first live finished import folder (#890). Invented data."""
    import os
    import time

    from brickwork.core import import_page
    from brickwork.web import sync_views
    from tests.app4 import make_pair

    monkeypatch.setattr(sync_views, 'stamp', str)

    imports_dir = tmp_path / 'imports'
    imports_dir.mkdir()
    with closing(connect(make_pair(imports_dir, rich=True))) as db:
        def drive(fmt, name, data):
            ident = import_page.create(db, fmt, name, data=data)['id']
            import_page.preview(db, ident)
            return ident, import_page.run(db, ident)

        def batch_at(batch):
            return db.execute(
                "SELECT at FROM main.event WHERE entity_kind='add' AND field='receipt' AND entity_id=? ORDER BY id DESC LIMIT 1",
                (batch,),
            ).fetchone()[0]

        a_id, a_res = drive('rebrickable_csv', 'sets.csv', b'set_num,quantity\n1000-1,1\n')
        a_stamp = batch_at(a_res['batches'][-1])

        bs_csv = ('SetID,Number,Variant,Own,QtyOwned,QtyOwnedNew,QtyOwnedUsed,Want,QtyWanted\n'
                  '"2","1000","2","X","1","0","1","","0"\n').encode()
        b_id, b_res = drive('brickset_csv', 'Brickset-list.csv', bs_csv)
        b_stamp = batch_at(b_res['batches'][-1])

        corrupt_id = 'f' * 32
        corrupt_work = import_page._work(db, corrupt_id)
        corrupt_work.mkdir(parents=True)
        (corrupt_work / 'meta.json').write_text('{not valid json', encoding='utf-8')

        now = time.time()
        os.utime(import_page._work(db, a_id), (now - 60, now - 60))
        os.utime(import_page._work(db, b_id), (now, now))
        os.utime(corrupt_work, (now + 60, now + 60))

        read_ids = []
        real_read_meta = import_page._read_meta

        def spy_read_meta(work):
            read_ids.append(work.name)
            return real_read_meta(work)

        monkeypatch.setattr(import_page, '_read_meta', spy_read_meta)

        assert sync_views._last_import(db) == b_stamp
        assert read_ids == [corrupt_id, b_id]

        import_page.undo(db, b_id)
        read_ids.clear()
        assert sync_views._last_import(db) == a_stamp
        assert read_ids == [corrupt_id, b_id, a_id]


def test_bricklink_hub_card_with_key_gap_shows_no_in_sync_tag(client, remote, pair, monkeypatch):
    """A connected card whose API key is missing shows only 'Key not set', never 'In sync' or 'changes waiting' (#890)."""
    from bs4 import BeautifulSoup

    from brickwork.core import sync
    from tests.test_bw_sync import TOKEN

    with closing(connect(pair)) as db:
        sync.paste(db, 'rebrickable', TOKEN)
        sync.link(db, 'rebrickable', {'owned': [1, 2], 'wishlist': 9, 'send_to': 1})
        plan_id = sync.plan_pull(db, 'rebrickable', http=remote)['id']
        sync.apply_pull(db, plan_id)
        db.commit()

    def card():
        element = BeautifulSoup(client.get('/workbench/sync').data, 'html.parser').select_one('[data-sync-site=rebrickable]')
        return [tag.get_text(strip=True) for tag in element.select('.sh-tag')], element.get_text(' ', strip=True)

    assert card()[0] == ['Connected', 'In sync']

    monkeypatch.delenv('BW_REBRICKABLE_API_KEY', raising=False)
    tags, text = card()
    assert tags == ['Key not set']
    assert 'Key not set' in text and 'In sync' not in text and 'changes waiting' not in text

    real_status = sync.status
    monkeypatch.setattr(
        sync,
        'status',
        lambda db_, source: dict(real_status(db_, source), waiting=2) if source == 'rebrickable' else real_status(db_, source),
    )
    monkeypatch.setenv('BW_REBRICKABLE_API_KEY', 'synthetic-rebrickable-key')
    assert card()[0] == ['Connected', '2 changes waiting']

    monkeypatch.delenv('BW_REBRICKABLE_API_KEY', raising=False)
    tags, text = card()
    assert tags == ['Key not set']
    assert 'Key not set' in text and 'In sync' not in text and 'changes waiting' not in text


def test_sync_log_names_bricklink_as_brick_link(client, pair):
    """The Sync log on the hub shows BrickLink runs as 'BrickLink', not 'Bricklink' (#890). Invented data, no network."""
    from bs4 import BeautifulSoup

    with closing(connect(pair)) as db:
        _run_row(db, [], '2026-11-30T10:00:00+00:00')
        db.commit()

    response = client.get('/workbench/sync')
    assert response.status_code == 200
    log = BeautifulSoup(response.data, 'html.parser').select_one('.sy-log')
    sites = [row.find_all('span', recursive=False)[1].get_text(strip=True) for row in log.select('.sy-log-row')]
    assert 'BrickLink' in sites
    assert 'Bricklink' not in log.get_text(' ', strip=True)


def test_undone_bricklink_stock_receipt_reads_brick_link_run_undone(pair, world):
    """An undone BrickLink stock receipt shows 'BrickLink run undone' in `_log`, never 'Pull <id> undone' (#890)."""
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
        audit_id = db.execute("SELECT id FROM main.event WHERE entity_kind='sync' AND entity_id='bricklink' "
                              "AND field='run' ORDER BY id DESC LIMIT 1").fetchone()[0]

        sync_run.undo_run(db, order_event)

        after = _log(db)
        assert next(r for r in after if r['id'] == audit_id)['state'] == 'Undone'
        undo = next(r for r in after if r['direction'] == 'Undone' and r['source'] == 'bricklink')
        assert undo['what'] == 'BrickLink run undone'
        assert 'Pull' not in undo['what']


def test_bricklink_run_counts_only_order_events_and_log_tolerates_bad_rows(pair, world):
    """Missing event ids do not count as orders, and bad BrickLink run rows list as 'Nothing changed' (#890)."""
    from brickwork.web.sync_bricklink import _run_counts, _runs
    from brickwork.web.sync_views import _log

    with closing(connect(pair)) as db:
        order_event = db.execute(
            "INSERT INTO main.event(entity_kind, entity_id, field, new_value, at, via, actor) "
            "VALUES('sync', 'bricklink', 'order', ?, '2026-11-29T10:00:00+00:00', 'app', 'tester')",
            (json.dumps(dict(number='1001-1')),),
        ).lastrowid
        missing_id = order_event + 1000
        assert _run_counts(db, [missing_id, order_event]) == (1, 0)
        assert _run_counts(db, [missing_id]) == (0, 0)

        run_id = _run_row(db, [missing_id, order_event], '2026-11-29T10:00:00+00:00')
        list_row_id = db.execute(
            "INSERT INTO main.event(entity_kind, entity_id, field, new_value, at, via, actor) "
            "VALUES('sync', 'bricklink', 'run', ?, '2026-11-30T10:00:00+00:00', 'app', 'tester')",
            (json.dumps([1, 2]),),
        ).lastrowid
        bad_json_id = db.execute(
            "INSERT INTO main.event(entity_kind, entity_id, field, new_value, at, via, actor) "
            "VALUES('sync', 'bricklink', 'run', '{not valid json', '2026-11-30T11:00:00+00:00', 'app', 'tester')",
        ).lastrowid
        db.commit()

        runs = {r['id']: r for r in _runs(db)}
        assert (runs[run_id]['what'], runs[run_id]['state']) == ('1 order pulled', 'Done')

        log = {r['id']: r for r in _log(db)}
        assert (log[run_id]['what'], log[run_id]['state']) == ('1 order pulled', 'Done')
        assert (log[list_row_id]['what'], log[list_row_id]['state']) == ('Nothing changed', 'Nothing changed')
        assert (log[bad_json_id]['what'], log[bad_json_id]['state']) == ('Nothing changed', 'Nothing changed')


def test_bricklink_run_whose_orders_all_failed_says_nothing_changed(client, pair):
    """A BrickLink run whose orders all failed (empty events list) shows 'Nothing changed' (#890). Invented data, no network."""
    from bs4 import BeautifulSoup
    from flask import url_for

    from brickwork.web.sync_bricklink import _runs
    from brickwork.web.sync_views import _last_bricklink_sync, _log

    with closing(connect(pair)) as db:
        audit_id = _run_row(db, [], '2026-11-30T10:00:00+00:00')
        db.commit()

        run = next(r for r in _runs(db) if r['id'] == audit_id)
        assert (run['what'], run['state'], run['undoable'], run['changed']) == (
            'Nothing changed', 'Nothing changed', False, False)
        assert run['event'] is None
        assert next(r for r in _log(db) if r['id'] == audit_id)['state'] == 'Nothing changed'
        assert _last_bricklink_sync(db) == 'Never'

    hub_response = client.get('/workbench/sync')
    assert hub_response.status_code == 200
    hub_log = BeautifulSoup(hub_response.data, 'html.parser').select_one('.sy-log')
    rows = [[span.get_text(strip=True) for span in row.find_all('span', recursive=False)]
            for row in hub_log.select('.sy-log-row')]
    assert ['30 Nov · 10:00 UTC', 'BrickLink', 'Pulled', 'Nothing changed', 'Nothing changed'] in rows


def test_undo_of_newer_pull_survives_an_earlier_receipt_without_counts(remote, pair):
    """Undoing a newer pull succeeds and restores last_pull with counts None when an older receipt lacks counts (#890)."""
    from brickwork.core import sync
    from tests.test_bw_sync import TOKEN

    older_plan = '0' * 32
    older_at = '2026-11-20T09:00:00.000Z'
    with closing(connect(pair)) as db:
        sync.paste(db, 'rebrickable', TOKEN)
        sync.link(db, 'rebrickable', {'owned': [1, 2], 'wishlist': 9, 'send_to': 1})
        db.execute(
            "INSERT INTO main.event(entity_kind, entity_id, field, new_value, at, via, actor) "
            "VALUES('sync', ?, 'receipt', ?, ?, 'app', 'tester')",
            ('sync:' + older_plan, json.dumps(dict(source='rebrickable', plan=older_plan)), older_at),
        )
        db.commit()

        plan_id = sync.plan_pull(db, 'rebrickable', http=remote)['id']
        newer = sync.apply_pull(db, plan_id)
        db.commit()
        assert sync.status(db, 'rebrickable')['last_pull']['plan'] == plan_id

        sync.undo(db, newer['event_id'])
        db.commit()

        assert sync.status(db, 'rebrickable')['last_pull'] == dict(at=older_at, plan=older_plan, counts=None)


def test_last_import_gives_never_when_the_work_folder_cannot_be_listed(tmp_path, monkeypatch):
    """An OSError listing the Import page work folder does not raise and returns 'Never' on a fresh db (#890)."""
    from pathlib import Path

    from brickwork.core import import_page
    from brickwork.web import sync_views
    from tests.app4 import make_pair

    db_dir = tmp_path / 'db'
    db_dir.mkdir()
    with closing(connect(make_pair(db_dir, rich=True))) as db:
        import_page._work_root(db).mkdir(parents=True, exist_ok=True)
        assert import_page._work_root(db).is_dir()

        def raise_oserror(self):
            raise OSError('permission denied')

        monkeypatch.setattr(Path, 'iterdir', raise_oserror)


def _bl_event(db, field, value, at='2026-11-29T10:00:00+00:00', entity_id='bricklink'):
    return db.execute("INSERT INTO main.event(entity_kind, entity_id, field, new_value, at, via, actor) "
                      "VALUES('sync', ?, ?, ?, ?, 'app', 'tester')", (entity_id, field, value, at)).lastrowid


def test_bricklink_run_readers_agree_on_bad_json_non_list_and_missing_events(pair, world):
    """Pin the four BrickLink run readers and the Sync log on odd run rows (P130)."""
    from brickwork.web.sync_bricklink import _is_bricklink_event, _run_audit, _runs
    from brickwork.web.sync_views import _last_bricklink_sync, _log

    with closing(connect(pair)) as db:
        order = _bl_event(db, 'order', json.dumps(dict(number='1')))
        good = _bl_event(db, 'run', json.dumps(dict(run='g' * 32, events=[order])), '2026-11-01T10:00:00+00:00')
        no_events = _bl_event(db, 'run', json.dumps(dict(run='n' * 32)), '2026-11-02T10:00:00+00:00')
        null_events = _bl_event(db, 'run', json.dumps(dict(run='z' * 32, events=None)), '2026-11-03T10:00:00+00:00')
        str_events = _bl_event(db, 'run', json.dumps(dict(run='s' * 32, events={'7': 1})), '2026-11-04T10:00:00+00:00')
        list_value = _bl_event(db, 'run', json.dumps([1, 2]), '2026-11-05T10:00:00+00:00')
        empty = _bl_event(db, 'run', '', '2026-11-06T10:00:00+00:00')
        bad = _bl_event(db, 'run', '{not json', '2026-11-07T10:00:00+00:00')
        other = _bl_event(db, 'run', json.dumps(dict(run='o' * 32, events=[order])), '2026-11-08T10:00:00+00:00', entity_id='brickowl')
        db.commit()

        runs = {r['id']: r for r in _runs(db, limit=50)}
        assert set(runs) == {good, no_events, null_events, str_events, list_value, empty, bad}
        assert (runs[good]['what'], runs[good]['state'], runs[good]['event'], runs[good]['undoable']) == ('1 order pulled', 'Done', order, True)
        for rid in (no_events, null_events, str_events, list_value, empty, bad):
            assert (runs[rid]['what'], runs[rid]['state'], runs[rid]['event'], runs[rid]['undoable']) == ('Nothing changed', 'Nothing changed', None, False)
        assert [r['id'] for r in _runs(db, limit=3)] == [bad, empty, list_value]

        assert _run_audit(db, 'g' * 32) == (good, [order], '2026-11-01T10:00:00+00:00')
        assert _run_audit(db, 'n' * 32) == (no_events, [], '2026-11-02T10:00:00+00:00')
        assert _run_audit(db, 'z' * 32) == (null_events, [], '2026-11-03T10:00:00+00:00')
        assert _run_audit(db, 's' * 32) == (str_events, [], '2026-11-04T10:00:00+00:00')
        assert _run_audit(db, 'o' * 32) == (None, [], None)
        assert _run_audit(db, 'missing') == (None, [], None)

        assert _is_bricklink_event(db, order) is True
        assert _is_bricklink_event(db, order + 999) is False

        assert _last_bricklink_sync(db).striptags() == '01 Nov · 10:00 UTC'

        log = {r['id']: r for r in _log(db, limit=50)}
        assert (log[good]['what'], log[good]['state']) == ('1 order pulled', 'Done')
        for rid in (no_events, null_events, str_events, list_value, empty, bad):
            assert (log[rid]['what'], log[rid]['state']) == ('Nothing changed', 'Nothing changed')
        assert other not in log or log[other]['source'] != 'bricklink'


def test_bricklink_run_result_counts_orders_and_stock_in_every_mix(pair, world):
    """Orders only, stock only, both, a zero-count receipt, a bad receipt and a missing event all word the same (P130)."""
    from brickwork.web.sync_bricklink import _run_counts, _runs

    def receipt(counts):
        return json.dumps(dict(counts=counts))

    with closing(connect(pair)) as db:
        order_a = _bl_event(db, 'order', json.dumps(dict(number='1')))
        order_b = _bl_event(db, 'order', json.dumps(dict(number='2')))
        stock_on = _bl_event(db, 'bricklink_stock_receipt', receipt(dict(lots_made=2)))
        stock_off = _bl_event(db, 'bricklink_stock_receipt', receipt(dict(lots_made=0, stock=0)))
        stock_bad = _bl_event(db, 'bricklink_stock_receipt', '{nope')
        stock_odd = _bl_event(db, 'bricklink_stock_receipt', receipt(dict(lots_made='x', edits=1)))
        missing = stock_odd + 1000
        cases = {
            'orders': ([order_a, order_b], '2 orders pulled', 'Done'),
            'one order': ([order_a, missing], '1 order pulled', 'Done'),
            'stock': ([stock_on], 'Stock updated', 'Done'),
            'both': ([order_a, stock_on], '1 order pulled · stock updated', 'Done'),
            'zero stock': ([stock_off], 'Nothing changed', 'Nothing changed'),
            'bad stock': ([stock_bad], 'Nothing changed', 'Nothing changed'),
            'odd stock': ([stock_odd], 'Stock updated', 'Done'),
            'missing': ([missing], 'Nothing changed', 'Nothing changed'),
            'none': ([], 'Nothing changed', 'Nothing changed'),
        }
        ids = {name: _bl_event(db, 'run', json.dumps(dict(run=name, events=events)), '2026-11-10T10:00:00+00:00')
               for name, (events, _, _) in cases.items()}
        db.commit()
        runs = {r['id']: r for r in _runs(db, limit=50)}
        for name, (_, what, state) in cases.items():
            assert (runs[ids[name]]['what'], runs[ids[name]]['state']) == (what, state), name
        assert _run_counts(db, [order_a, stock_on, stock_off, missing]) == (1, 2)


def test_a_malformed_event_row_does_not_fail_the_sync_log_1210(pair, world):
    """#1210: one event with bad or empty JSON, or with wrong types, turned the sync hub into a 500; such a row is skipped."""
    from brickwork.core import admin
    from brickwork.web.sync_views import _log

    with closing(connect(pair)) as db:
        good = admin.audit_returning_id(db, 'sync:rebrickable', 'receipt', None, dict(source='rebrickable', counts=dict(copies=2)))
        bad = [('receipt', 'rebrickable', '{not json'), ('receipt', 'rebrickable', ''), ('receipt', 'rebrickable', '[1]'),
               ('parts_receipt', 'rebrickable', 'oops'), ('undo', 'rebrickable', 'oops'), ('undo', 'rebrickable', '{}'),
               ('undo', 'rebrickable', '{"undoes": "x"}'), ('fields_receipt', 'brickset', '{"counts": 5}'), ('send', 'brickset', 'oops'),
               ('send', 'brickset', '{}'), ('run', 'bricklink', 'oops'),
               ('receipt', 'rebrickable', '{"source": "rebrickable", "counts": {"lost_added": null, "lost_sets": 1}}'),
               ('receipt', 'rebrickable', '{"source": "rebrickable", "counts": {}, "lists": {"renamed": [{"a": 5}]}}')]
        for field, entity, text in bad:
            db.execute("INSERT INTO main.event(entity_kind, entity_id, field, new_value, at, via) VALUES('sync', ?, ?, ?, '2026-12-03T00:00:00Z', 'app')", (entity, field, text))
        # an undo that points at a corrupt receipt, and one at no receipt at all
        broken = db.execute("SELECT id FROM main.event WHERE field='receipt' AND new_value='{not json'").fetchone()[0]
        admin.audit_returning_id(db, 'sync:rebrickable', 'undo', None, dict(undoes=broken))
        admin.audit_returning_id(db, 'sync:rebrickable', 'undo', None, dict(undoes=999999))
        db.commit()
        rows = _log(db, limit=50)
        assert next(r for r in rows if r['id'] == good)['what'] == '2 copies added'
        assert all(r['what'] != 'Pull None undone' and r['what'] != '0 changes sent' for r in rows)
        assert [r['direction'] for r in _log(db, limit=50, source='brickowl')] == []


def test_a_corrupt_receipt_names_no_site_for_pulled_and_the_undo_log_1210(pair, world, client, remote):
    from brickwork.web.sync_views import _receipt_source

    with closing(connect(pair)) as db:
        for text in ('{not json', '[1]', ''):
            db.execute("INSERT INTO main.event(entity_kind, entity_id, field, new_value, at, via) VALUES('sync', 'rebrickable', 'receipt', ?, '2026-12-03T00:00:00Z', 'app')", (text,))
            event = db.execute('SELECT max(id) FROM main.event').fetchone()[0]
            assert _receipt_source(db, event) == ''
        bad = db.execute("SELECT id FROM main.event WHERE new_value='{not json'").fetchone()[0]
        assert _receipt_source(db, bad) == ''
        db.commit()
    assert client.get('/workbench/sync/rebrickable', query_string={'pulled': str(bad)}).status_code == 200


def _insert_event(db, entity, field, text):
    db.execute("INSERT INTO main.event(entity_kind, entity_id, field, new_value, at, via) VALUES('sync', ?, ?, ?, '2026-12-03T00:00:00Z', 'app')", (entity, field, text))
    return db.execute('SELECT max(id) FROM main.event').fetchone()[0]


def test_run_events_keep_only_bindable_integer_ids_and_the_hub_opens_1210(pair, world, client, remote):
    from brickwork.web.sync_views import _log

    with closing(connect(pair)) as db:
        for text in ('{"events": [[1]]}', '{"events": [%d]}' % 2 ** 63, '{"events": [true, -1, "3"]}'):
            _insert_event(db, 'bricklink', 'run', text)
        db.commit()
        assert len(_log(db, limit=50)) >= 3
    assert client.get('/workbench/sync').status_code == 200


def test_a_corrupt_receipt_is_missing_for_pulled_and_the_lost_result_1210(pair, world, client, remote):
    from brickwork.web.sync_views import lost_result

    with closing(connect(pair)) as db:
        ids = [_insert_event(db, 'rebrickable', 'receipt', text) for text in ('[1]', '{not json')]
        db.commit()
        assert [lost_result(db, i) for i in ids] == [None, None]
    for i in ids:
        assert client.get('/manage/sync', query_string={'pulled': str(i)}).status_code == 302
        assert client.get('/workbench/sync/rebrickable', query_string={'pulled': str(i)}).status_code == 200


def test_a_malformed_newest_send_leaves_the_older_record_of_its_plan_showing_1210(pair, world):
    from brickwork.web.sync_views import _log

    with closing(connect(pair)) as db:
        _insert_event(db, 'brickset', 'send', '{"plan": "p1", "counts": {"sent": 2}}')
        _insert_event(db, 'brickset', 'send', '{"plan": "p1", "counts": {"sent": "3"}}')
        db.commit()
        sends = [r for r in _log(db, limit=50) if r['direction'] == 'Sent']
        assert [r['what'] for r in sends] == ['2 changes sent']


def test_a_send_row_with_odd_pulls_does_not_break_the_site_page_1210(pair, world, client, remote):
    from brickwork.web.sync_views import _log

    with closing(connect(pair)) as db:
        for pulls in ('5', '[{}]', '[true, "x", 99999999999999999999]'):
            _insert_event(db, 'rebrickable', 'send', '{"plan": "p%d", "counts": {"sent": 1}, "interrupted": true, "pulls": %s}' % (len(pulls), pulls))
        db.commit()
        assert all(r['pulls'] == [] for r in _log(db, limit=50) if r['direction'] == 'Sent')
    assert client.get('/workbench/sync/rebrickable').status_code == 200


def test_a_receipt_with_no_site_is_listed_but_never_the_undo_target_1210(pair, world):
    from brickwork.core import sync
    from brickwork.web.sync_site import _shown_runs
    from brickwork.web.sync_views import _log

    with closing(connect(pair)) as db:
        _insert_event(db, 'rebrickable', 'receipt', '{"counts": {}}')
        db.commit()
        found = _log(db, limit=50)
        assert any(r['direction'] == 'Pulled' and r['source'] == '' for r in found)
        assert [r for r in _shown_runs(found) if r['undoable']] == []
        for text in ('{"counts": {}, "wishes": [], "stock": []}', '{"source": "rebrickable", "wishes": []}', 'oops',
                     '{"source": "rebrickable", "wishes": [], "stock": [], "copies": [], "guards": {}}'):         # the last lacks `plan`
            with pytest.raises(ValueError, match='incomplete'):
                sync._undo_pull(db, dict(id=1, new_value=text), 'app', None)


def test_one_bad_run_row_does_not_break_the_undo_of_a_good_run_1210(pair, world, monkeypatch):
    from brickwork.core import undo as undoing
    from brickwork.core.sync import run as sync_run

    undone = []
    monkeypatch.setattr(undoing, 'undo_event', lambda db, event_id, **k: undone.append(event_id))
    with closing(connect(pair)) as db:
        _insert_event(db, 'rebrickable', 'run', '{"events": [11, 12]}')
        for text in ('oops', '[1]', '{"events": 5}'):
            _insert_event(db, 'rebrickable', 'run', text)
        db.commit()
        assert sync_run.undo_run(db, 12) == [11, 12] and undone == [12, 11]


def test_undoing_the_latest_pull_ignores_a_malformed_receipt_row_1210(pair, world):
    from brickwork.core import sync

    with closing(connect(pair)) as db:
        good = _insert_event(db, 'rebrickable', 'receipt', json.dumps(dict(source='rebrickable', plan='old', counts={})))
        _insert_event(db, 'rebrickable', 'receipt', '{not json')
        latest = dict(source='rebrickable', plan='new', stock=[], wishes=[], copies=[], guards={}, marks_only=True, counts={})
        newest = _insert_event(db, 'rebrickable', 'receipt', json.dumps(latest))
        sync._put(db, 'rebrickable', 'last_pull', dict(at='2026-12-03T00:00:00Z', plan='new'))
        sync._undo_pull(db, dict(id=newest, new_value=json.dumps(latest)), 'app', None)
        assert sync._setting(db, 'rebrickable', 'last_pull')['plan'] == 'old'
        assert good < newest
