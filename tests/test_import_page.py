"""#523 Import page, slice 1: one page for the five files Brick Work already reads. Invented files, no network.

The template is still the part A placeholder, so the steps are checked through the redirects, the flashes, the
meta.json on disk and the collection: the HTML itself comes in part B."""
from contextlib import closing
import io
import shutil

import pytest

from brickwork.core import import_page
from brickwork.core.connect import connect
from brickwork.core.importer import bricktracker
from tests.app4 import Coll, app4, client, pair  # noqa: F401
from tests.importer.test_bricktracker_import import upstream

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
    assert list(import_page.FORMATS) == ['bricklink_xml', 'bricklink_orders', 'rebrickable_csv', 'brickset_csv', 'bricktracker']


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
    assert response.status_code == 302 and response.location.endswith('/workbench/sync/import')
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
