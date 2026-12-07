"""#523 Import page, slice 1: one page for the five files Brick Work already reads. Invented files, no network.

The template is still the part A placeholder, so the steps are checked through the redirects, the flashes, the
meta.json on disk and the collection: the HTML itself comes in part B."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import io
import json
import os
import shutil
import time

import pytest

from brickwork.core import import_page
from brickwork.core.connect import connect
from brickwork.core.importer import bricktracker
from tests.app4 import Coll, app4, client, pair  # noqa: F401
from tests.importer.test_bricktracker_import import db, store, upstream  # noqa: F401 (fixtures)

WANTEDLIST = b'''<WANTEDLIST>
 <ITEM><ITEMTYPE>S</ITEMTYPE><ITEMID>1000-2</ITEMID><MINQTY>1</MINQTY></ITEM>
 <ITEM><ITEMTYPE>S</ITEMTYPE><ITEMID>1000-1</ITEMID><MINQTY>1</MINQTY></ITEM>
</WANTEDLIST>'''

# BrickLink's order download: one ORDER per file, its ITEM entries shaped like the wanted list's.
ORDER = b'''<ORDERS>
 <ORDER>
  <ORDERID>9000001</ORDERID>
  <ORDERDATE>2026-11-20</ORDERDATE>
  <SELLERNAME>Test Bricks</SELLERNAME>
  <BUYERNAME>Fake Buyer</BUYERNAME>
  <ORDERSTATUS>Shipped</ORDERSTATUS>
  <CURRENCY>EUR</CURRENCY>
  <ITEM><ITEMTYPE>P</ITEMTYPE><ITEMID>3001</ITEMID><COLOR>5</COLOR><MINQTY>2</MINQTY><CONDITION>U</CONDITION><PRICE>0.10</PRICE></ITEM>
  <ITEM><ITEMTYPE>P</ITEMTYPE><ITEMID>3023</ITEMID><COLOR>15</COLOR><MINQTY>4</MINQTY><CONDITION>N</CONDITION><PRICE>0.05</PRICE></ITEM>
 </ORDER>
</ORDERS>'''

REBRICKABLE = b'set_num,quantity\n1000-2,1\n1000-1,1\n'

# The nine columns the Brickset My Sets reader needs; Number and Variant are the set number (1000-2, 1000-1).
BRICKSET = ('SetID,Number,Variant,Own,QtyOwned,QtyOwnedNew,QtyOwnedUsed,Want,QtyWanted\n'
            '"1","1000","2","X","1","0","1","","0"\n'
            '"2","1000","1","X","1","0","1","","0"\n').encode()

ACTIVE_TABLES = {'copy', 'stock', 'wish', 'lot', 'storage', 'place', 'flag', 'wishlist'}


@pytest.fixture(autouse=True)
def no_worker(monkeypatch):
    monkeypatch.setattr('brickwork.web.views.bw_start_worker', lambda: None)


@pytest.fixture
def pair(tmp_path):  # noqa: F811
    from tests.app4 import make_pair
    return make_pair(tmp_path, rich=True)


def token(client):
    assert client.get('/manage/add').status_code == 200
    with client.session_transaction() as session:
        return session['bw_add_csrf']


def flashes(client):
    with client.session_transaction() as session:
        return [message for _category, message in session.get('_flashes', [])]


def upload(client, csrf, fmt, name, data=None, text=None):
    payload = {'csrf_token': csrf, 'format': fmt}
    if text is not None:
        payload['text'] = text
        return client.post('/workbench/sync/import/file', data=payload)
    payload['file'] = (io.BytesIO(data), name)
    return client.post('/workbench/sync/import/file', data=payload, content_type='multipart/form-data')


def ident_of(response):
    assert response.status_code == 302, response.status_code
    assert '/workbench/sync/import/' in response.location, response.location
    ident = response.location.rstrip('/').rsplit('/', 1)[1]
    assert import_page.ID.fullmatch(ident), response.location
    return ident


def dead_pid():
    """A process id that is not alive here, as left by a killed run."""
    for pid in range(999999, 1, -1):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return pid
        except PermissionError:
            continue                                  # alive, just not ours
        except OSError:
            return pid
    raise RuntimeError('no unused process id found')


def load_meta(pair, ident):
    with closing(connect(pair)) as db:
        return import_page.load(db, ident)


def preview_of(pair, ident):
    with closing(connect(pair)) as db:
        return import_page.preview(db, ident)


def origin_rows(pair, table, origin):
    with closing(connect(pair)) as db:
        return db.execute(f'SELECT count(*) FROM main.{table} WHERE archived_at IS NULL AND added_via=?', (origin,)).fetchone()[0]


def totals(pair, *tables):
    with closing(connect(pair)) as db:
        return {table: db.execute(
            f'SELECT count(*) FROM main.{table}' + (' WHERE archived_at IS NULL' if table in ACTIVE_TABLES else '')
        ).fetchone()[0] for table in tables}


def order_count(pair):
    with closing(connect(pair)) as db:
        return db.execute(
            'SELECT count(*) FROM main.purchase_order o WHERE EXISTS '
            "(SELECT 1 FROM main.order_document d WHERE d.order_id=o.id AND d.phase!='undone')"
        ).fetchone()[0]


def step(client, ident, screen):
    path = f'/workbench/sync/import/{ident}' + ('' if screen == 'choose' else f'/{screen}')
    response = client.get(path)
    assert response.status_code == 200, response.status_code
    assert f'data-screen="{screen}"'.encode() in response.data
    return response


def start_run(client, csrf, ident):
    return client.post(f'/workbench/sync/import/{ident}/run', data={'csrf_token': csrf})


def start_undo(client, csrf, ident):
    return client.post(f'/workbench/sync/import/{ident}/undo', data={'csrf_token': csrf})


def refused_undo(client, csrf, ident):
    assert start_undo(client, csrf, ident).status_code == 302
    assert any('already undone' in message for message in flashes(client))


# ---------- the page and the five formats ----------

def test_the_import_page_opens_with_the_five_formats(client):
    page = client.get('/workbench/sync/import')
    assert page.status_code == 200 and b'data-screen="file"' in page.data
    assert list(import_page.FORMATS) == ['bricklink_xml', 'bricklink_orders', 'rebrickable_csv', 'brickset_csv', 'bricktracker', 'brickwork_zip', 'brickwork_csv']


def test_the_import_page_links_to_the_export_picker(client):
    page = client.get('/workbench/sync/import')
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert 'Make a file' in text
    assert 'class="sr-link" href="/workbench/sync/export"' in text


def test_a_bricklink_wanted_list_walks_choose_preview_run_result_and_undo(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    meta = load_meta(pair, ident)
    assert (meta['format'], meta['name'], meta['size'], meta['kind'], meta['rows_found']) == ('bricklink_xml', 'wanted.xml', len(WANTEDLIST), 'wanted list', 2)
    assert [carry['count'] for carry in meta['carries']] == [2, 'none in file', 'none in file', 'none in file']
    step(client, ident, 'choose')
    view = preview_of(pair, ident)
    assert view['counts'] == {'read': 2, 'new': 2, 'changed': 0, 'same': 0, 'not_matched': 0}
    assert {row['number'] for row in view['items']} == {'1000-2', '1000-1'}
    step(client, ident, 'preview')
    before = origin_rows(pair, 'wish', 'bricklink_xml')
    done = start_run(client, csrf, ident)
    assert done.status_code == 302 and done.location.endswith(f'/workbench/sync/import/{ident}/result')
    step(client, ident, 'result')
    meta = load_meta(pair, ident)
    assert meta['stage'] == 'done' and meta['counts']['new'] == 2 and meta['undone'] is False
    assert origin_rows(pair, 'wish', 'bricklink_xml') == before + 2
    frozen = totals(pair, 'wish', 'event')
    assert start_run(client, csrf, ident).status_code == 302
    assert totals(pair, 'wish', 'event') == frozen                      # a second run writes nothing
    assert start_undo(client, csrf, ident).status_code == 302
    assert load_meta(pair, ident)['undone'] is True
    assert origin_rows(pair, 'wish', 'bricklink_xml') == before         # Undo removes exactly what the run added
    refused_undo(client, csrf, ident)


def test_a_bricklink_order_xml_walks_choose_preview_run_result_and_undo(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_orders', 'order.xml', ORDER))
    meta = load_meta(pair, ident)
    assert (meta['format'], meta['name'], meta['size'], meta['kind'], meta['rows_found']) == ('bricklink_orders', 'order.xml', len(ORDER), 'order', 2)
    assert meta['order_source'] == 'xml' and meta['carries'][0]['count'] == '2026-11-20'
    step(client, ident, 'choose')
    view = preview_of(pair, ident)
    assert view['counts'] == {'read': 2, 'new': 2, 'changed': 0, 'same': 0, 'not_matched': 0}
    step(client, ident, 'preview')
    before = order_count(pair)
    done = start_run(client, csrf, ident)
    assert done.status_code == 302 and done.location.endswith(f'/workbench/sync/import/{ident}/result')
    step(client, ident, 'result')
    meta = load_meta(pair, ident)
    assert meta['stage'] == 'done' and meta['order_id'] and meta['counts']['new'] == 1 and meta['undone'] is False
    assert order_count(pair) == before + 1
    frozen = totals(pair, 'event')
    assert start_run(client, csrf, ident).status_code == 302
    assert totals(pair, 'event') == frozen                              # a second run writes nothing
    assert start_undo(client, csrf, ident).status_code == 302
    assert load_meta(pair, ident)['undone'] is True
    assert order_count(pair) == before                                  # Undo deactivates the draft order
    refused_undo(client, csrf, ident)


def test_a_rebrickable_csv_walks_choose_preview_run_result_and_undo(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'rebrickable_csv', 'sets.csv', REBRICKABLE))
    meta = load_meta(pair, ident)
    assert (meta['format'], meta['name'], meta['size'], meta['kind'], meta['rows_found'], meta['columns_read']) == ('rebrickable_csv', 'sets.csv', len(REBRICKABLE), 'sets', 2, '2 of 2')
    assert meta['carries'][0]['count'] == 2
    step(client, ident, 'choose')
    view = preview_of(pair, ident)
    assert view['counts'] == {'read': 2, 'new': 2, 'changed': 0, 'same': 0, 'not_matched': 0}
    step(client, ident, 'preview')
    before = origin_rows(pair, 'copy', 'rebrickable_csv')
    done = start_run(client, csrf, ident)
    assert done.status_code == 302 and done.location.endswith(f'/workbench/sync/import/{ident}/result')
    step(client, ident, 'result')
    meta = load_meta(pair, ident)
    assert meta['stage'] == 'done' and meta['counts']['new'] == 2 and meta['undone'] is False
    assert origin_rows(pair, 'copy', 'rebrickable_csv') == before + 2
    frozen = totals(pair, 'copy', 'event')
    assert start_run(client, csrf, ident).status_code == 302
    assert totals(pair, 'copy', 'event') == frozen                      # a second run writes nothing
    assert start_undo(client, csrf, ident).status_code == 302
    assert load_meta(pair, ident)['undone'] is True
    assert origin_rows(pair, 'copy', 'rebrickable_csv') == before
    refused_undo(client, csrf, ident)


def test_a_brickset_csv_walks_choose_preview_run_result_and_undo(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'brickset_csv', 'Brickset-list.csv', BRICKSET))
    meta = load_meta(pair, ident)
    assert (meta['format'], meta['name'], meta['size'], meta['kind'], meta['rows_found']) == ('brickset_csv', 'Brickset-list.csv', len(BRICKSET), 'sets', 2)
    assert meta['columns_read'] is not None and [carry['key'] for carry in meta['carries']] == ['sets_owned', 'sets_wanted', 'notes', 'rating']
    step(client, ident, 'choose')
    view = preview_of(pair, ident)
    assert view['counts'] == {'read': 2, 'new': 2, 'changed': 0, 'same': 0, 'not_matched': 0}
    step(client, ident, 'preview')
    before = origin_rows(pair, 'copy', 'brickset_csv')
    done = start_run(client, csrf, ident)
    assert done.status_code == 302 and done.location.endswith(f'/workbench/sync/import/{ident}/result')
    step(client, ident, 'result')
    meta = load_meta(pair, ident)
    assert meta['stage'] == 'done' and meta['counts']['new'] == 2 and meta['undone'] is False
    assert origin_rows(pair, 'copy', 'brickset_csv') == before + 2
    frozen = totals(pair, 'copy', 'event')
    assert start_run(client, csrf, ident).status_code == 302
    assert totals(pair, 'copy', 'event') == frozen                      # a second run writes nothing
    assert start_undo(client, csrf, ident).status_code == 302
    assert load_meta(pair, ident)['undone'] is True
    assert origin_rows(pair, 'copy', 'brickset_csv') == before
    refused_undo(client, csrf, ident)


def test_a_bricktracker_database_walks_choose_preview_run_result_and_undo(client, pair, tmp_path):
    data = upstream(tmp_path / 'app.db').read_bytes()
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricktracker', 'app.db', data))
    meta = load_meta(pair, ident)
    assert (meta['format'], meta['name'], meta['size'], meta['kind']) == ('bricktracker', 'app.db', len(data), 'bricktracker')
    assert meta['plan_id'] and meta['rows_found'] > 0
    assert [carry['key'] for carry in meta['carries']] == ['sets', 'missing', 'places']
    step(client, ident, 'choose')
    view = preview_of(pair, ident)
    assert view['counts']['read'] >= 1 and view['counts']['new'] >= 1
    step(client, ident, 'preview')
    before = totals(pair, 'copy', 'wish')
    done = start_run(client, csrf, ident)
    assert done.status_code == 302 and done.location.endswith(f'/workbench/sync/import/{ident}/result')
    step(client, ident, 'result')
    meta = load_meta(pair, ident)
    assert meta['stage'] == 'done' and meta['event_id'] and meta['counts']['new'] >= 1 and meta['undone'] is False
    assert totals(pair, 'copy', 'wish') != before
    frozen = totals(pair, 'copy', 'wish', 'event')
    assert start_run(client, csrf, ident).status_code == 302
    assert totals(pair, 'copy', 'wish', 'event') == frozen              # a second run writes nothing
    assert start_undo(client, csrf, ident).status_code == 302
    assert load_meta(pair, ident)['undone'] is True
    assert totals(pair, 'copy', 'wish') == before
    refused_undo(client, csrf, ident)


@pytest.mark.parametrize('fmt, name, data', [
    ('bricklink_xml', 'wanted.xml', WANTEDLIST),
    ('rebrickable_csv', 'sets.csv', REBRICKABLE),
    ('brickset_csv', 'Brickset-list.csv', BRICKSET),
])
def test_the_same_file_again_previews_as_already_here(client, pair, fmt, name, data):
    csrf = token(client)
    first = ident_of(upload(client, csrf, fmt, name, data))
    assert start_run(client, csrf, first).status_code == 302
    second = ident_of(upload(client, csrf, fmt, name, data))
    with closing(connect(pair)) as db:
        view = import_page.preview(db, second)
    assert view['counts'] == {'read': 2, 'new': 0, 'changed': 0, 'same': 2, 'not_matched': 0}


def test_an_already_imported_order_xml_previews_as_same(client, pair):
    csrf = token(client)
    first = ident_of(upload(client, csrf, 'bricklink_orders', 'order.xml', ORDER))
    assert start_run(client, csrf, first).status_code == 302
    second = ident_of(upload(client, csrf, 'bricklink_orders', 'order.xml', ORDER))
    assert preview_of(pair, second)['counts'] == {'read': 2, 'new': 0, 'changed': 0, 'same': 2, 'not_matched': 0}
    assert start_undo(client, csrf, first).status_code == 302
    assert preview_of(pair, second)['counts'] == {'read': 2, 'new': 2, 'changed': 0, 'same': 0, 'not_matched': 0}


# ---------- the guards ----------

def test_read_only_mode_renders_the_pages_and_refuses_every_post(client, pair, monkeypatch):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    monkeypatch.setenv('BW_READ_ONLY', '1')
    assert client.get('/workbench/sync/import').status_code == 200
    step(client, ident, 'choose')
    step(client, ident, 'preview')
    wrong = client.post('/workbench/sync/import/file', data={'csrf_token': csrf, 'format': 'bricklink_xml',
                                                               'file': (io.BytesIO(WANTEDLIST), 'wanted.xml')}, content_type='multipart/form-data')
    assert wrong.status_code == 403
    assert start_run(client, csrf, ident).status_code == 403
    assert start_undo(client, csrf, ident).status_code == 403


def test_a_file_of_another_format_names_the_one_it_looks_like(client, pair):
    csrf = token(client)
    with closing(connect(pair)) as db:
        root = bricktracker.plans_root(db) / import_page.PAGE_ROOT
    before = set(root.iterdir()) if root.is_dir() else set()
    response = upload(client, csrf, 'bricklink_xml', 'sets.csv', REBRICKABLE)
    assert response.status_code == 302 and response.location.endswith('/workbench/sync/import?format=bricklink_xml')
    text = ' '.join(flashes(client))
    assert 'looks like Rebrickable CSV' in text and 'choose that format' in text
    assert (set(root.iterdir()) if root.is_dir() else set()) == before      # the rejected upload leaves no work folder


def test_an_unknown_id_says_it_is_no_longer_here(client):
    csrf = token(client)
    response = client.get('/workbench/sync/import/' + '0' * 32, follow_redirects=False)
    assert response.status_code == 302 and response.location.endswith('/workbench/sync/import')
    assert 'no longer here' in ' '.join(flashes(client))
    response = client.post('/workbench/sync/import/' + '0' * 32 + '/run', data={'csrf_token': csrf}, follow_redirects=False)
    assert response.status_code == 302 and response.status_code != 500


def test_a_stale_id_says_it_is_no_longer_here(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    with closing(connect(pair)) as db:
        root = bricktracker.plans_root(db) / import_page.PAGE_ROOT
    shutil.rmtree(root / ident)                                           # the folder is gone: the id is stale
    response = client.get(f'/workbench/sync/import/{ident}', follow_redirects=False)
    assert response.status_code == 302 and response.location.endswith('/workbench/sync/import')
    assert 'no longer here' in ' '.join(flashes(client))
    response = client.post(f'/workbench/sync/import/{ident}/run', data={'csrf_token': csrf}, follow_redirects=False)
    assert response.status_code == 302 and response.status_code != 500


# ---------- the review findings ----------

def test_a_failure_in_the_second_chunk_stays_undoable(client, pair, monkeypatch):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'rebrickable_csv', 'sets.csv', REBRICKABLE))
    step(client, ident, 'preview')
    before = origin_rows(pair, 'copy', 'rebrickable_csv')
    monkeypatch.setattr(import_page, 'MAX_REVIEW', 1)                      # one row per chunk
    real_confirm = import_page.add.confirm
    calls = []

    def fail_second(db, rows, **kwargs):
        calls.append(list(rows))
        if len(calls) == 2:
            raise RuntimeError('the second chunk failed')
        return real_confirm(db, rows, **kwargs)

    monkeypatch.setattr(import_page.add, 'confirm', fail_second)
    response = client.post(f'/workbench/sync/import/{ident}/run', data={'csrf_token': csrf})
    assert response.status_code == 302 and response.location.endswith('/result')
    meta = load_meta(pair, ident)
    assert meta['stage'] == 'done' and meta['partial'] is True
    assert len(meta['batches']) == 1                                       # the first chunk was recorded
    assert 'Stopped after 1 rows were saved' in meta['summary'] and 'Undo takes them back.' in meta['summary']
    assert origin_rows(pair, 'copy', 'rebrickable_csv') == before + 1
    assert b'Undo this import' in step(client, ident, 'result').data        # the result page offers Undo
    assert start_undo(client, csrf, ident).status_code == 302
    assert origin_rows(pair, 'copy', 'rebrickable_csv') == before           # Undo takes those rows back
    assert load_meta(pair, ident)['undone'] is True


def test_a_worker_start_failure_after_a_run_is_only_logged(client, pair, monkeypatch, caplog):
    def broken():
        raise RuntimeError('no worker')

    monkeypatch.setattr('brickwork.web.views.bw_start_worker', broken)
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'rebrickable_csv', 'sets.csv', REBRICKABLE))
    step(client, ident, 'preview')
    with caplog.at_level('WARNING'):
        response = start_run(client, csrf, ident)
    assert response.status_code == 302 and response.location.endswith(f'/workbench/sync/import/{ident}/result')
    assert 'import: worker start failed' in caplog.text
    assert load_meta(pair, ident)['stage'] == 'done'
    assert not any('worker' in message for message in flashes(client))


def test_a_worker_start_failure_after_a_partial_run_is_only_logged(client, pair, monkeypatch, caplog):
    def broken():
        raise RuntimeError('no worker')

    monkeypatch.setattr('brickwork.web.views.bw_start_worker', broken)
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'rebrickable_csv', 'sets.csv', REBRICKABLE))
    step(client, ident, 'preview')
    monkeypatch.setattr(import_page, 'MAX_REVIEW', 1)
    real_confirm = import_page.add.confirm
    calls = []

    def fail_second(db, rows, **kwargs):
        calls.append(list(rows))
        if len(calls) == 2:
            raise RuntimeError('the second chunk failed')
        return real_confirm(db, rows, **kwargs)

    monkeypatch.setattr(import_page.add, 'confirm', fail_second)
    with caplog.at_level('WARNING'):
        response = start_run(client, csrf, ident)
    assert response.status_code == 302 and response.location.endswith(f'/workbench/sync/import/{ident}/result')
    assert 'import: worker start failed' in caplog.text
    assert 'Something went wrong · try again' in flashes(client)


def test_unticking_every_box_imports_none_of_those_carries(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'brickset_csv', 'Brickset-list.csv', BRICKSET))
    step(client, ident, 'choose')
    before = origin_rows(pair, 'copy', 'brickset_csv')
    # ticks_posted says the form was submitted: no tick boxes means nothing of the carried rows is imported
    response = client.post(f'/workbench/sync/import/{ident}/run', data={'csrf_token': csrf, 'ticks_posted': '1'})
    assert response.status_code == 302 and response.location.endswith('/result')
    meta = load_meta(pair, ident)
    assert meta['stage'] == 'done' and meta['counts'] == {'read': 0, 'new': 0, 'changed': 0, 'same': 0, 'not_matched': 0}
    assert origin_rows(pair, 'copy', 'brickset_csv') == before
    other = ident_of(upload(client, csrf, 'brickset_csv', 'Brickset-list.csv', BRICKSET))
    page = client.get(f'/workbench/sync/import/{other}/preview?ticks_posted=1')
    assert page.status_code == 200 and b'data-screen="preview"' in page.data
    assert b'<dt>New</dt><dd class="mono">0</dd>' in page.data


def test_a_done_folder_survives_the_work_folder_ttl(client, pair):
    csrf = token(client)
    done = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    unfinished = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    assert start_run(client, csrf, done).status_code == 302
    with closing(connect(pair)) as db:
        root = bricktracker.plans_root(db) / import_page.PAGE_ROOT
    old = time.time() - 25 * 3600
    for ident in (done, unfinished):
        os.utime(root / ident, (old, old))
    with closing(connect(pair)) as db:
        import_page._prune(db)
    assert (root / done).is_dir()                                          # 30 days for a done import
    assert not (root / unfinished).exists()                                # 24 hours for an abandoned one
    older = time.time() - 31 * 24 * 3600
    os.utime(root / done, (older, older))
    with closing(connect(pair)) as db:
        import_page._prune(db)
    assert not (root / done).exists()


def test_the_upload_is_removed_after_the_run_but_the_meta_stays(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
    assert (work / 'file').is_file()
    assert start_run(client, csrf, ident).status_code == 302
    assert not (work / 'file').exists()
    assert (work / 'meta.json').is_file()
    step(client, ident, 'result')                                          # still readable without the upload
    assert start_undo(client, csrf, ident).status_code == 302
    assert load_meta(pair, ident)['undone'] is True


def test_a_done_import_with_nothing_to_undo_offers_no_undo(client, pair):
    csrf = token(client)
    first = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    assert start_run(client, csrf, first).status_code == 302
    second = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    assert start_run(client, csrf, second).status_code == 302
    meta = load_meta(pair, second)
    assert meta['stage'] == 'done' and meta['counts']['new'] == 0 and not meta['batches']
    assert b'Undo this import' not in step(client, second, 'result').data


def test_carries_an_import_always_brings_show_ticked_and_locked(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_orders', 'order.xml', ORDER))
    page = step(client, ident, 'choose').get_data(as_text=True)
    seller = page.split('data-import-carry="seller"', 1)[1].split('</label>', 1)[0]
    assert 'checked' in seller and 'data-import-locked' in seller and ' disabled' not in seller
    assert 'si-count' not in seller                                     # frame 83: no value beside the seller
    fees = page.split('data-import-carry="fees"', 1)[1].split('</label>', 1)[0]
    assert ' disabled' in fees and 'si-count' not in fees and 'checked' not in fees


def test_carries_that_are_not_read_say_so(client, pair):
    csrf = token(client)
    order = ident_of(upload(client, csrf, 'bricklink_orders', 'order.xml', ORDER))
    assert b'0 rows' not in step(client, order, 'choose').data
    assert import_page._not_imported(load_meta(pair, order)) == ['Shipping and fees are not read by this import.']
    assert start_run(client, csrf, order).status_code == 302
    assert b'Shipping and fees are not read by this import.' in step(client, order, 'result').data
    sets = ident_of(upload(client, csrf, 'brickset_csv', 'Brickset-list.csv', BRICKSET))
    rating = step(client, sets, 'choose').get_data(as_text=True).split('data-import-carry="rating"', 1)[1].split('</label>', 1)[0]
    assert 'si-count' not in rating
    assert 'Ratings are not read by this import.' in import_page._not_imported(load_meta(pair, sets))
    assert start_run(client, csrf, sets).status_code == 302
    assert b'Ratings are not read by this import.' in step(client, sets, 'result').data


def test_a_confirm_that_writes_one_row_then_fails_stays_undoable(client, pair, monkeypatch):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'rebrickable_csv', 'sets.csv', REBRICKABLE))
    step(client, ident, 'preview')
    before = origin_rows(pair, 'copy', 'rebrickable_csv')
    real_confirm = import_page.add.confirm

    def write_one_then_fail(db, rows, **kwargs):
        real_confirm(db, rows[:1], **kwargs)
        raise RuntimeError('the confirm stopped after one row')

    monkeypatch.setattr(import_page.add, 'confirm', write_one_then_fail)
    response = client.post(f'/workbench/sync/import/{ident}/run', data={'csrf_token': csrf})
    assert response.status_code == 302 and response.location.endswith('/result')
    meta = load_meta(pair, ident)
    assert meta['stage'] == 'done' and meta['partial'] is True
    assert len(meta['batches']) == 1
    assert meta['counts']['new'] == 1
    assert origin_rows(pair, 'copy', 'rebrickable_csv') == before + 1
    assert b'Undo this import' in step(client, ident, 'result').data
    assert start_undo(client, csrf, ident).status_code == 302
    assert origin_rows(pair, 'copy', 'rebrickable_csv') == before


def test_a_stale_running_import_with_pending_is_recovered(client, pair, monkeypatch):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'rebrickable_csv', 'sets.csv', REBRICKABLE))
    real_confirm = import_page.add.confirm

    def write_one_then_fail(db, rows, **kwargs):
        real_confirm(db, rows[:1], **kwargs)
        raise RuntimeError('the process was killed')

    monkeypatch.setattr(import_page.add, 'confirm', write_one_then_fail)

    class Killed(BaseException):
        pass

    def killed(*args, **kwargs):
        raise Killed()

    monkeypatch.setattr(import_page, '_partial_run', killed)
    real_recover = import_page._recover_running                         # leave this running state for load to find
    monkeypatch.setattr(import_page, '_recover_running', lambda *args: None)
    with closing(connect(pair)) as db:
        with pytest.raises(Killed):
            import_page.run(db, ident)
        work = import_page._work(db, ident)
        raw = import_page._read_meta(work)
        assert raw['stage'] == 'running' and raw['pending']
        pending = raw['pending']
        assert len(import_page.add.receipts(db, pending)) == 1
        raw['heartbeat'] = (datetime.now(timezone.utc) - timedelta(minutes=70)).isoformat().replace('+00:00', 'Z')
        (work / 'meta.json').write_text(json.dumps(raw, ensure_ascii=False), encoding='utf-8')

    monkeypatch.setattr(import_page, '_recover_running', real_recover)
    assert client.get(f'/workbench/sync/import/{ident}/result').status_code == 200
    meta = load_meta(pair, ident)
    assert meta['stage'] == 'done' and meta['partial'] is True
    assert meta['batches'] == [pending]
    assert meta['counts']['new'] == 1 and meta['counts']['read'] == 0


def test_a_fresh_running_import_is_not_recovered_by_a_get(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'rebrickable_csv', 'sets.csv', REBRICKABLE))
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
        raw = import_page._read_meta(work)
        raw.update(stage='running', batches=[], pending=None, heartbeat=import_page._clock())
        (work / 'meta.json').write_text(json.dumps(raw, ensure_ascii=False), encoding='utf-8')

    client.get(f'/workbench/sync/import/{ident}/result')
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
        assert import_page._read_meta(work)['stage'] == 'running'
        assert (work / 'file').is_file()


def test_a_failure_with_nothing_saved_leaves_the_preview_ready(client, pair, monkeypatch):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'rebrickable_csv', 'sets.csv', REBRICKABLE))
    step(client, ident, 'preview')
    before = origin_rows(pair, 'copy', 'rebrickable_csv')
    real_confirm = import_page.add.confirm

    def fail_first(db, rows, **kwargs):
        raise RuntimeError('the first chunk failed before writing anything')

    monkeypatch.setattr(import_page.add, 'confirm', fail_first)
    response = client.post(f'/workbench/sync/import/{ident}/run', data={'csrf_token': csrf})
    assert response.status_code == 302 and response.location.endswith('/preview')
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
        assert import_page._read_meta(work)['stage'] == 'preview'
        assert (work / 'file').is_file()
    assert origin_rows(pair, 'copy', 'rebrickable_csv') == before

    monkeypatch.setattr(import_page.add, 'confirm', real_confirm)
    assert start_run(client, csrf, ident).status_code == 302
    meta = load_meta(pair, ident)
    assert meta['stage'] == 'done' and meta['counts']['new'] == 2
    assert origin_rows(pair, 'copy', 'rebrickable_csv') == before + 2


# ---------- round 3: one run, the lock and the failed receipts read ----------

def test_a_second_run_while_a_fresh_lock_exists_is_refused(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    before_rows = origin_rows(pair, 'wish', 'bricklink_xml')
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
        before_meta = (work / 'meta.json').read_bytes()
        lock = work / 'run.lock'
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(json.dumps({'pid': os.getpid(), 'stamp': import_page._clock()}))
        try:
            with pytest.raises(ValueError, match='still running'):
                import_page.run(db, ident)
            assert (work / 'meta.json').read_bytes() == before_meta       # the claim never touched meta
        finally:
            lock.unlink()
    assert origin_rows(pair, 'wish', 'bricklink_xml') == before_rows


def test_a_run_lock_with_a_dead_pid_is_taken_over_at_once(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    step(client, ident, 'preview')
    before_rows = origin_rows(pair, 'wish', 'bricklink_xml')
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
        (work / 'run.lock').write_text(json.dumps({'pid': dead_pid(), 'stamp': import_page._clock()}), encoding='utf-8')
    done = start_run(client, csrf, ident)
    assert done.status_code == 302 and done.location.endswith('/result')
    meta = load_meta(pair, ident)
    assert meta['stage'] == 'done' and meta['counts']['new'] == 2
    assert origin_rows(pair, 'wish', 'bricklink_xml') == before_rows + 2
    with closing(connect(pair)) as db:
        assert not (import_page._work(db, ident) / 'run.lock').exists()   # the takeover released it


def test_a_stale_running_import_with_a_fresh_lock_is_not_recovered_by_a_get(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'rebrickable_csv', 'sets.csv', REBRICKABLE))
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
        raw = import_page._read_meta(work)
        stale = (datetime.now(timezone.utc) - timedelta(minutes=70)).isoformat().replace('+00:00', 'Z')
        raw.update(stage='running', batches=[], pending=None, heartbeat=stale)
        (work / 'meta.json').write_text(json.dumps(raw, ensure_ascii=False), encoding='utf-8')
        fd = os.open(work / 'run.lock', os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(json.dumps({'pid': os.getpid(), 'stamp': import_page._clock()}))
    step(client, ident, 'result')
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
        assert import_page._read_meta(work)['stage'] == 'running'
        assert (work / 'file').is_file()                                # nothing was recovered or written


def test_a_running_meta_with_a_fresh_heartbeat_and_a_dead_pid_lock_is_recovered_by_a_get(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'rebrickable_csv', 'sets.csv', REBRICKABLE))
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
        raw = import_page._read_meta(work)
        raw.update(stage='running', batches=[], pending=None, heartbeat=import_page._clock())
        (work / 'meta.json').write_text(json.dumps(raw, ensure_ascii=False), encoding='utf-8')
        (work / 'run.lock').write_text(json.dumps({'pid': dead_pid(), 'stamp': import_page._clock()}), encoding='utf-8')

    assert client.get(f'/workbench/sync/import/{ident}/result').status_code == 200
    meta = load_meta(pair, ident)
    assert meta['stage'] == 'done' and meta['partial'] is True
    assert meta['summary'] == 'Stopped early · nothing was saved.'


def test_an_empty_run_lock_is_live_only_while_it_is_being_written(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
        lock = work / 'run.lock'
        lock.write_text('', encoding='utf-8')
        assert import_page._lock_live(work) is True                     # another process is still writing it
        old = time.time() - 120
        os.utime(lock, (old, old))                                      # two minutes old: nobody is writing it
        assert import_page._lock_live(work) is False
        lock.unlink()
        assert import_page._lock_live(work) is False                   # no lock at all is dead too


def test_a_failed_receipts_read_keeps_the_pending_batch_undoable(client, pair, monkeypatch):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'rebrickable_csv', 'sets.csv', REBRICKABLE))
    step(client, ident, 'preview')
    before_rows = origin_rows(pair, 'copy', 'rebrickable_csv')
    real_confirm = import_page.add.confirm
    real_receipts = import_page.add.receipts
    broken = {'once': False}

    def confirm_then_stop(db, rows, **kwargs):
        real_confirm(db, rows, **kwargs)              # the rows are saved before the failure
        broken['once'] = True
        raise RuntimeError('the confirm stopped after writing the rows')

    def receipts_once(db, batch):
        if broken['once']:                            # only the read in the run's except path fails
            broken['once'] = False
            raise RuntimeError('the receipts could not be read')
        return real_receipts(db, batch)

    monkeypatch.setattr(import_page.add, 'confirm', confirm_then_stop)
    monkeypatch.setattr(import_page.add, 'receipts', receipts_once)
    response = client.post(f'/workbench/sync/import/{ident}/run', data={'csrf_token': csrf})
    assert response.status_code == 302

    with closing(connect(pair)) as db:
        raw = import_page._read_meta(import_page._work(db, ident))
    assert raw['stage'] == 'done' and raw['partial'] is True
    assert raw['batches'] == [] and raw['pending']
    assert raw['summary'] == 'Stopped early · some rows may be saved; open the import again to see them.'
    assert origin_rows(pair, 'copy', 'rebrickable_csv') == before_rows + 2

    assert start_undo(client, csrf, ident).status_code == 302
    assert origin_rows(pair, 'copy', 'rebrickable_csv') == before_rows   # Undo found the pending batch
    assert load_meta(pair, ident)['undone'] is True


def test_a_pending_only_result_page_offers_undo(client, pair, monkeypatch):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'rebrickable_csv', 'sets.csv', REBRICKABLE))
    step(client, ident, 'preview')
    before = origin_rows(pair, 'copy', 'rebrickable_csv')
    real_confirm = import_page.add.confirm
    real_receipts = import_page.add.receipts
    broken = {'once': False}

    def confirm_then_stop(db, rows, **kwargs):
        real_confirm(db, rows, **kwargs)              # the rows are saved before the failure
        broken['once'] = True
        raise RuntimeError('the receipts could not be read')

    def receipts_once(db, batch):
        if broken['once']:                            # only the read in the run's except path fails
            broken['once'] = False
            raise RuntimeError('the receipts could not be read')
        return real_receipts(db, batch)

    monkeypatch.setattr(import_page.add, 'confirm', confirm_then_stop)
    monkeypatch.setattr(import_page.add, 'receipts', receipts_once)
    response = client.post(f'/workbench/sync/import/{ident}/run', data={'csrf_token': csrf})
    assert response.status_code == 302

    with closing(connect(pair)) as db:
        raw = import_page._read_meta(import_page._work(db, ident))
    assert raw['stage'] == 'done' and raw['batches'] == []
    assert raw['pending'] and raw['result']['pending'] == raw['pending']

    page = client.get(f'/workbench/sync/import/{ident}/result')
    assert page.status_code == 200 and b'Undo this import' in page.data
    assert start_undo(client, csrf, ident).status_code == 302
    assert origin_rows(pair, 'copy', 'rebrickable_csv') == before       # Undo takes the pending rows back
    assert load_meta(pair, ident)['undone'] is True


def test_running_a_done_import_again_returns_its_result(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    step(client, ident, 'choose')
    step(client, ident, 'preview')
    assert start_run(client, csrf, ident).status_code == 302
    meta = load_meta(pair, ident)
    with closing(connect(pair)) as db:
        again = import_page.run(db, ident)
    assert again['stage'] == 'done' and again['batches'] == meta['batches']


# ---------- #810 follow-ups: the reused pid, the atomic takeover and the interrupted run ----------

def write_lock(work, pid, stamp=None):
    (work / 'run.lock').write_text(json.dumps({'pid': pid, 'stamp': stamp or import_page._clock()}), encoding='utf-8')


def test_a_reused_pid_lock_is_dead_and_is_taken_over(client, pair, monkeypatch):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    step(client, ident, 'preview')
    before = origin_rows(pair, 'wish', 'bricklink_xml')
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
    write_lock(work, os.getpid())
    started = datetime.now(timezone.utc) + timedelta(hours=1)            # this pid belongs to a later process
    monkeypatch.setattr(import_page, '_process_started', lambda pid: started)
    assert import_page._lock_live(work) is False
    done = start_run(client, csrf, ident)
    assert done.status_code == 302 and done.location.endswith('/result')
    assert load_meta(pair, ident)['stage'] == 'done'
    assert origin_rows(pair, 'wish', 'bricklink_xml') == before + 2
    with closing(connect(pair)) as db:
        assert not (import_page._work(db, ident) / 'run.lock').exists()   # the takeover released it


def test_a_live_pid_lock_stays_live_without_a_process_start_time(client, pair, monkeypatch):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
        write_lock(work, os.getpid())
        monkeypatch.setattr(import_page, '_process_started', lambda pid: None)
        assert import_page._lock_live(work) is True
        with pytest.raises(ValueError, match='still running'):
            import_page.run(db, ident)
        assert (work / 'run.lock').is_file()
        assert import_page._read_meta(work)['stage'] == 'file'            # the claim never touched meta
        (work / 'run.lock').unlink()


def test_process_start_time_is_parsed_from_proc_stat_text():
    fields = ['4242', '(my ) odd name)', 'S'] + [str(n) for n in range(4, 23)]
    fields[21] = '250000'                                                 # field 22: starttime in ticks
    stat_text = ' '.join(fields) + ' 0 0\n'
    boot_text = 'cpu  1 2 3\nbtime 1000000000\n'
    started = import_page._started_from_stat(stat_text, boot_text, ticks=100)
    assert started == datetime.fromtimestamp(1000000000 + 2500, timezone.utc)
    assert started.tzinfo is not None
    assert import_page._started_from_stat('nonsense', boot_text, ticks=100) is None


def test_a_lock_replaced_before_its_rename_is_put_back(client, pair, monkeypatch):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
    lock = work / 'run.lock'
    write_lock(work, dead_pid())
    live = json.dumps({'pid': os.getpid(), 'stamp': import_page._clock()})
    real_rename = os.rename

    def replace_then_rename(src, dst):
        lock.write_text(live, encoding='utf-8')                            # another claimer wins the slot first
        return real_rename(src, dst)

    monkeypatch.setattr(import_page.os, 'rename', replace_then_rename)
    with closing(connect(pair)) as db:
        with pytest.raises(ValueError, match='still running'):
            import_page.run(db, ident)
    assert lock.read_text(encoding='utf-8') == live                        # the new lock was put back
    assert not list(work.glob('run.lock.*.dead'))
    assert import_page._read_meta(work)['stage'] == 'file'


def test_a_failed_final_meta_write_ends_as_a_stopped_import(client, pair, monkeypatch):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    step(client, ident, 'preview')
    real_write = import_page._write_meta
    failed = {'once': False}

    def fail_the_final_write(work, meta):
        if meta.get('stage') == 'done' and not failed['once']:
            failed['once'] = True
            raise OSError('the disk filled up')
        return real_write(work, meta)

    monkeypatch.setattr(import_page, '_write_meta', fail_the_final_write)
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
        with pytest.raises(OSError, match='the disk filled up'):
            import_page.run(db, ident)
        meta = import_page._read_meta(work)
        assert meta['stage'] == 'done' and meta['partial'] is True
        assert meta['counts']['new'] == 2
        assert not (work / 'run.lock').exists()
        assert not (work / 'file').exists()


def test_a_pending_batch_with_no_receipts_offers_no_undo(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
        raw = import_page._read_meta(work)
        stale = (datetime.now(timezone.utc) - timedelta(minutes=70)).isoformat().replace('+00:00', 'Z')
        raw.update(stage='running', batches=[], pending='f' * 32, heartbeat=stale)
        (work / 'meta.json').write_text(json.dumps(raw, ensure_ascii=False), encoding='utf-8')

    page = client.get(f'/workbench/sync/import/{ident}/result')
    assert page.status_code == 200
    meta = load_meta(pair, ident)
    assert meta['stage'] == 'done' and meta['partial'] is True
    assert 'pending' not in meta and 'pending' not in meta['result']
    assert b'Undo this import' not in page.data


def test_an_impossible_pid_in_the_lock_is_dead(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    step(client, ident, 'preview')
    before = origin_rows(pair, 'wish', 'bricklink_xml')
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
        write_lock(work, 4294967296)                                       # past the C pid_t limit
        assert import_page._lock_live(work) is False
    done = start_run(client, csrf, ident)
    assert done.status_code == 302 and done.location.endswith('/result')
    assert origin_rows(pair, 'wish', 'bricklink_xml') == before + 2


def test_a_plain_stamp_lock_is_judged_by_run_stale(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
        lock = work / 'run.lock'
        lock.write_text(import_page._clock(), encoding='utf-8')
        assert import_page._lock_live(work) is True
        recent = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat().replace('+00:00', 'Z')
        lock.write_text(recent, encoding='utf-8')
        assert import_page._lock_live(work) is True                        # not the 60-second empty-lock rule
        old = (datetime.now(timezone.utc) - timedelta(minutes=70)).isoformat().replace('+00:00', 'Z')
        lock.write_text(old, encoding='utf-8')
        assert import_page._lock_live(work) is False
        lock.unlink()


# ---------- #810 review: start ticks in the lock, pid 0, a foreign lock at release ----------

def test_start_ticks_in_the_lock_decide_a_live_pid(client, pair, monkeypatch):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
    lock = work / 'run.lock'
    claim = {'pid': os.getpid(), 'stamp': import_page._clock(), 'start': 250000}
    lock.write_text(json.dumps(claim), encoding='utf-8')
    later = datetime.now(timezone.utc) + timedelta(hours=1)                 # a clock step must not matter
    monkeypatch.setattr(import_page, '_process_started', lambda pid: later)
    monkeypatch.setattr(import_page, '_process_ticks', lambda pid: 250000)
    assert import_page._lock_live(work) is True                             # the same process: live
    monkeypatch.setattr(import_page, '_process_ticks', lambda pid: 250001)
    assert import_page._lock_live(work) is False                            # another process: the pid was reused
    monkeypatch.setattr(import_page, '_process_ticks', lambda pid: None)
    assert import_page._lock_live(work) is False                            # no ticks: the stamp rule decides
    lock.unlink()


def test_the_claim_records_its_own_start_ticks(client, pair, monkeypatch):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
    monkeypatch.setattr(import_page, '_process_ticks', lambda pid: 777)
    monkeypatch.setattr(import_page, '_boot_id', lambda: 'boot-a')
    stamp = import_page._claim_run(work)
    claim = json.loads((work / 'run.lock').read_text(encoding='utf-8'))
    assert claim == {'pid': os.getpid(), 'stamp': stamp, 'start': 777, 'boot': 'boot-a'}
    assert import_page._lock_live(work) is True
    monkeypatch.setattr(import_page, '_boot_id', lambda: 'boot-b')     # the host rebooted since the claim
    assert import_page._lock_live(work) is False
    import_page._release_run(work, stamp)
    assert not (work / 'run.lock').exists()


def test_start_ticks_are_parsed_from_proc_stat_text():
    fields = ['4242', '(my ) odd name)', 'S'] + [str(n) for n in range(4, 23)]
    fields[21] = '250000'
    assert import_page._ticks_from_stat(' '.join(fields) + ' 0 0\n') == 250000
    assert import_page._ticks_from_stat('nonsense') is None


@pytest.mark.parametrize('pid', [0, -1])
def test_a_process_group_pid_in_the_lock_is_dead(client, pair, pid):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
    write_lock(work, pid)
    assert import_page._lock_live(work) is False
    (work / 'run.lock').unlink()


def test_release_puts_another_runs_lock_back(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
    lock = work / 'run.lock'
    other = json.dumps({'pid': os.getpid(), 'stamp': '2099-01-01T00:00:00.000000Z'})
    lock.write_text(other, encoding='utf-8')
    import_page._release_run(work, import_page._clock())                     # not our stamp
    assert lock.read_text(encoding='utf-8') == other
    assert not list(work.glob('run.lock.*.release'))
    lock.unlink()


def test_release_keeps_a_foreign_lock_when_the_slot_is_taken_again(client, pair, monkeypatch):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
    lock = work / 'run.lock'
    other = json.dumps({'pid': os.getpid(), 'stamp': '2099-01-01T00:00:00.000000Z'})
    lock.write_text(other, encoding='utf-8')
    third = json.dumps({'pid': os.getpid(), 'stamp': '2099-01-02T00:00:00.000000Z'})
    real_link = os.link

    def slot_taken(src, dst):
        lock.write_text(third, encoding='utf-8')                             # a third claimer got in between
        return real_link(src, dst)

    monkeypatch.setattr(import_page.os, 'link', slot_taken)
    import_page._release_run(work, import_page._clock())
    assert lock.read_text(encoding='utf-8') == third
    kept = list(work.glob('run.lock.*.release'))
    assert len(kept) == 1 and kept[0].read_text(encoding='utf-8') == other   # never unlinked
    lock.unlink()
    kept[0].unlink()


def test_release_puts_an_unattributable_lock_back(client, pair):
    csrf = token(client)
    ident = ident_of(upload(client, csrf, 'bricklink_xml', 'wanted.xml', WANTEDLIST))
    with closing(connect(pair)) as db:
        work = import_page._work(db, ident)
    lock = work / 'run.lock'
    plain = import_page._clock()                                             # an older version's plain stamp
    lock.write_text(plain, encoding='utf-8')
    import_page._release_run(work, import_page._clock())
    assert lock.read_text(encoding='utf-8') == plain                         # not ours to delete
    assert not list(work.glob('run.lock.*.release'))
    lock.unlink()


def test_an_unreadable_identity_reads_as_none(monkeypatch):
    from brickwork.store4 import jobs

    def undecodable(*args):
        raise UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'invalid start byte')
    monkeypatch.setattr(jobs, 'boot_id', undecodable)
    monkeypatch.setattr(jobs, 'start_ticks', undecodable)
    assert import_page._boot_id() is None                                     # a decode error must not escape a GET or a claim
    assert import_page._process_ticks(os.getpid()) is None


def test_bricktracker_unverified_note_and_choose_note_name_the_real_chip():
    """#889 R5-8: the BrickTracker copy names the chip store4/origins.py shows, never the retired "File import"."""
    from brickwork.store4 import origins
    note = import_page.FORMATS['bricktracker']['unverified']
    assert f"<b>Added via {origins.LABELS['bricktracker']}</b>" in note and 'File import' not in note
    from tests.web_fixtures import ROOT
    source = (ROOT / 'templates/web/toni/web/bw_sync_import.html').read_text(encoding='utf-8')
    assert f"Rows from BrickTracker read <b>Added via {origins.LABELS['bricktracker']}</b>" in source


def test_a_bricktracker_file_named_like_our_export_still_undoes_as_a_bricktracker_import(db, tmp_path, monkeypatch):
    """#1208: Undo routes a receipt by its source, so a BrickTracker upload named exactly `brickwork_export` must not read as our own file."""
    source = upstream(tmp_path / 'app.db')
    from brickwork.core import own_import
    monkeypatch.setattr(own_import, 'undo_receipt', lambda *a, **k: pytest.fail('a BrickTracker receipt went to the own-file undo'))
    result = bricktracker.apply(db, bricktracker.plan(db, source, name='brickwork_export')['id'])
    assert bricktracker.undo(db, result['event_id'])['already_undone'] is False
    assert db.execute('SELECT COUNT(*) FROM main.copy WHERE archived_at IS NULL').fetchone()[0] == 0


def test_an_old_bricktracker_receipt_named_like_our_export_is_undone_by_the_own_file_path(db, tmp_path):
    """#1310: before #1208 a receipt's source was the upload's name, so one named `brickwork_export` reaches the own-file undo. It has no `rows`."""
    from brickwork.core import own_import
    from brickwork.core.transaction import transaction
    result = bricktracker.apply(db, bricktracker.plan(db, upstream(tmp_path / 'app.db'))['id'])
    live = lambda: {t: db.execute(f'SELECT COUNT(*) FROM main.{t} WHERE archived_at IS NULL').fetchone()[0] for t in ('copy', 'stock', 'wish')}
    assert all(live().values())
    event = dict(db.execute('SELECT * FROM event WHERE id=?', (result['event_id'],)).fetchone())
    receipt = json.loads(event['new_value'])
    assert 'rows' not in receipt
    with transaction(db):
        own_import.undo_receipt(db, {**event, 'new_value': json.dumps({**receipt, 'source': 'brickwork_export'})}, 'app', None)
    assert live() == {'copy': 0, 'stock': 0, 'wish': 0}


def test_a_brickset_csv_with_set_and_minifigure_columns_reads_as_sets_on_the_import_page():
    """#1208: the Add page reads such a file as sets, so the inspection must say sets too instead of refusing it."""
    data = ('SetID,Number,Variant,MinifigNumber,Own,QtyOwned,QtyOwnedNew,QtyOwnedUsed,Want,QtyWanted\n'
            '"1","1000","2","fig-1","X","1","0","1","","0"\n').encode()
    meta = import_page._inspect_brickset(data, 'Brickset-both.csv')
    assert meta['kind'] == 'sets' and meta['rows_found'] == 1


def test_the_preview_of_an_order_text_the_run_refuses_still_shows(client, pair, monkeypatch):
    """#892: the "already here" check never turns a preview into an error."""
    from brickwork.core import orders

    def refuse(*args):
        raise ValueError('Choose a document up to 1 MiB')
    ident = ident_of(upload(client, token(client), 'bricklink_orders', 'order.xml', ORDER))
    monkeypatch.setattr(orders, '_read_document', refuse)
    assert preview_of(pair, ident)['counts']['new'] == 2
