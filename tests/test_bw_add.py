"""Add on the 4.0 store (M.8c, issue #110): search, review, confirm, undo and the jobs an Add queues. Invented data, no network.

The fixture catalogue is `tests/app4.py`'s rich one: sets 1000-1 (two figures, a spare), 1000-2 and 2070-1 (two versions), parts 3001 and
3023, the figure fig-000004 (BrickLink M syn-fig-0004), a gear item. A BrickLink key is a fake one and BrickLink's reply a fake transport."""
from contextlib import closing
import io
import json
import sqlite3
import shutil

from bs4 import BeautifulSoup
from flask import Flask
import pytest

from brickwork.app import setup_app
from brickwork.core import add, drainer, pipeline
from brickwork.core.connect import connect
from brickwork.store4 import bricklink_api, copies, jobs, rebrickable_api
from tests.app4 import BROWSER_PASSWORD, app4, client, coll, pair, read, world  # noqa: F401 (fixtures)
from tests.store4_mint_fixtures import build_catalogue
from tests.test_store4_bricklink_subsets import entry, reply
from tests.web_fixtures import ROOT, logged_in


@pytest.fixture
def csrf(client):
    assert client.get('/manage/add').status_code == 200
    with client.session_transaction() as session:
        return session['bw_add_csrf']


@pytest.fixture
def key(monkeypatch):
    for name in bricklink_api.KEY_ENVS:
        monkeypatch.setenv(name, 'x')


def review(client, csrf, text='1000-1', **data):
    return client.post('/manage/add/review', json=dict(csrf_token=csrf, type=data.pop('type', 'set'), where=data.pop('where', 'owned'),
                                                        mode=data.pop('mode', 'paste'), text=text, **data))


def confirm(client, csrf, proposal, **edits):
    items = json.loads(json.dumps(proposal['items']))
    for item in items:
        item.update(edits)
    return client.post('/manage/add/confirm', json=dict(csrf_token=csrf, token=proposal['token'], items=items))


def undo(client, csrf, batch):
    return client.post('/manage/add/undo', json=dict(csrf_token=csrf, batch=batch))


def counts(read):
    with read() as db:
        return {t: db.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in ('item', 'copy', 'stock', 'wish', 'event', 'job')}


def app_on(tmp_path, monkeypatch, name):
    monkeypatch.setenv('BW_EMBEDDED_WORKER', '0')
    monkeypatch.setenv('BW_AUTHENTICATION_PASSWORD', BROWSER_PASSWORD)
    monkeypatch.setenv('BW_DB_PATH', str(tmp_path / 'brickwork.db'))
    app = Flask(name, template_folder=str(ROOT / 'templates'), static_folder=str(ROOT / 'static'))
    setup_app(app)
    app.config.update(TESTING=True, SECRET_KEY='synthetic-session')
    return logged_in(app)


# ---------- the page and the search ----------

def test_the_page_and_searches_write_nothing(world, client, csrf, read):
    html = client.get('/manage/add')
    soup = BeautifulSoup(html.get_data(as_text=True), 'html.parser')
    text = soup.get_text()
    assert 'Nothing is saved before the last step' in text and html.headers['Cache-Control'] == 'no-store'
    assert [i['value'] for i in soup.select('input[name=type]')] == list(add.KIND_NAMES)
    assert 'Photo' in text and 'Keep photo' in text                              # Brickognize's photo mode (M.8h)
    assert soup.select_one('input[name=type][value=set]').has_attr('checked')
    assert BeautifulSoup(client.get('/manage/add?type=P&where=loose').get_data(as_text=True), 'html.parser').select_one('input[name=type][value=part]').has_attr('checked')
    before = counts(read)
    for kind in add.KIND_NAMES:
        result = client.get('/manage/add/search', query_string={'type': kind, 'sort': 'name'})
        assert result.status_code == 200 and all(r['kind'] == kind for r in result.json['items'])
    assert client.get('/manage/add/search', query_string={'type': 'gear'}).json['count'] == 1
    assert review(client, csrf).status_code == 200
    assert counts(read) == before


def test_search_takes_both_numbers_names_sizes_and_local_items(world, client, coll):
    def found(kind, q, sort='number'):
        result = client.get('/manage/add/search', query_string={'type': kind, 'q': q, 'sort': sort}).json
        return [r['number'] for r in result['items']], result['count']
    assert found('part', '3001') == (['3001'], 1)
    assert found('part', '310.3stk01') == (['003402'], 1)                        # a BrickLink number finds the Rebrickable-born part
    assert found('part', 'brick 2 x 4') == (['3001'], 1)                         # a size is its size key in any order, the words name prefixes
    assert found('part', '4x2') == (['3001'], 1)
    assert found('part', 'x2')[1] == 3                                           # a partial size: any part with that dimension (2x4, 2x2x4, 1x2)
    assert found('set', 'castle') == (['1000-1', '1000-2'], 2)
    assert found('set', 'castle', 'name')[0] == ['1000-2', '1000-1']             # Gate before Keep
    assert found('part', 'only on bricklink') == (['x999'], 1)                   # a local BrickLink-born item is found by its name
    assert found('part', 'x999') == (['x999'], 1) and found('set', 'zzzz') == ([], 0)
    gear = client.get('/manage/add/search', query_string={'type': 'gear', 'q': 'mystery'}).json['items']
    assert (gear[0]['name'], gear[0]['number'], gear[0]['unidentified'], gear[0]['label']) == ('Mystery thing', None, True, 'Mystery thing')
    row = client.get('/manage/add/search', query_string={'type': 'set', 'q': '1000-1'}).json['items'][0]
    assert (row['owned'], row['wished'], row['to_check'], row['type_name'], row['label']) == (2, False, False, 'Set', '1000-1')
    part = client.get('/manage/add/search', query_string={'type': 'part', 'q': '973c27h01'}).json['items'][0]
    assert (part['number'], part['also'], part['label']) == ('973c27h01', '973c001', '973c27h01 · BrickLink 973c001')
    assert client.get('/manage/add/search', query_string={'type': 'X'}).status_code == 400


def test_a_box_or_instructions_is_found_through_its_set_and_created_when_it_is_added(world, client, csrf, read):
    """The catalogue holds no box or instruction items: the sets are the candidates, the item is made on confirm, and it is found next time (#382)."""
    def hits(kind, q):
        return client.get('/manage/add/search', query_string={'type': kind, 'q': q}).json['items']
    first = {r['number']: r for r in hits('box', 'castle')}
    assert set(first) == {'1000-1', '1000-2'} and all(r['from_set'] and r['kind'] == 'box' and r['item_id'] is None and r['owned'] == 0 for r in first.values())
    sets = {r['number']: r for r in client.get('/manage/add/search', query_string={'type': 'set', 'q': 'castle'}).json['items']}
    assert all(first[n]['from_set'] == sets[n]['item_id'] and first[n]['name'] == sets[n]['name'] for n in first)      # the candidates are the sets
    before = counts(read)
    proposal = review(client, csrf, '1000-2', type='box').json                       # a typed number reaches the same set
    row = proposal['items'][0]
    assert (row['kind'], row['from_set'], row['item_id'], row['number'], row['name']) == ('box', sets['1000-2']['item_id'], None, '1000-2', sets['1000-2']['name'])
    assert not row.get('unknown') and not row.get('offers')
    assert counts(read) == before                                                    # the review writes nothing
    receipt = confirm(client, csrf, proposal).json['receipts'][0]
    assert receipt['item_id'] and receipt['kind'] == 'box' and receipt['stock'] and receipt['url'].startswith('/collection/item/')
    with read() as db:
        item = db.execute('SELECT kind, origin, name, born_key, born_provider, born_namespace FROM item WHERE id=?', (receipt['item_id'],)).fetchone()
        link = db.execute('SELECT provider, provider_kind, provider_key, status, method FROM item_link WHERE item_id=?', (receipt['item_id'],)).fetchone()
    assert tuple(item) == ('box', 'local', sets['1000-2']['name'], '1000-2', 'bricklink', 'O') and tuple(link) == ('bricklink', 'O', '1000-2', 'inferred', 'set_number')
    again = hits('box', 'castle')
    mine = next(r for r in again if r['number'] == '1000-2' or r['item_id'] == receipt['item_id'])
    assert mine['item_id'] == receipt['item_id'] and mine['owned'] == 1 and not mine.get('from_set')        # the owned box is the item now
    twice = review(client, csrf, '1000-2', type='box').json
    assert twice['items'][0]['item_id'] == receipt['item_id'] and twice['items'][0]['owned'] == 1      # a typed number finds the existing box: no second item
    assert confirm(client, csrf, twice).status_code == 400                           # already owned: choose another or skip
    booklet = review(client, csrf, '1000-1', type='instructions').json['items'][0]       # the world holds a BrickLink-born booklet for this set already
    assert booklet['item_id'] and booklet['owned'] == 1 and not booklet.get('from_set')
    instructions = review(client, csrf, '1000-2', type='instructions').json
    assert instructions['items'][0]['kind'] == 'instructions' and instructions['items'][0]['from_set']
    made = confirm(client, csrf, instructions).json
    with read() as db:
        assert db.execute("SELECT provider_kind FROM item_link WHERE item_id=?", (made['receipts'][0]['item_id'],)).fetchone()[0] == 'I'
    assert undo(client, csrf, made['batch']).status_code == 200
    with read() as db:                                                                # Undo takes the copy back; the item stays, owned 0
        assert db.execute('SELECT count(*) FROM item WHERE id=?', (made['receipts'][0]['item_id'],)).fetchone()[0] == 1
    reply = confirm(client, csrf, review(client, csrf, '1000-2', type='instructions').json)
    assert reply.status_code == 200, reply.json
    assert reply.json['receipts'][0]['item_id'] == made['receipts'][0]['item_id']          # the next add reuses it
    assert review(client, csrf, '1000-9', type='box').json['items'][0].get('unknown')             # a number no set has stays the unidentified offer


def test_a_wished_and_a_to_check_row_are_marked(world, client, coll):
    row = client.get('/manage/add/search', query_string={'type': 'set', 'q': '1000-2'}).json['items'][0]
    assert row['wished'] and row['wished_by_list'] == {'default': [None]}
    coll.link(world.mystery, 'x-mystery', kind='G', status='to_check')
    assert client.get('/manage/add/search', query_string={'type': 'gear', 'q': 'mystery'}).json['items'][0]['to_check'] is True


# ---------- no activated catalogue ----------

def test_a_collection_with_no_active_catalogue_names_the_fix(tmp_path, monkeypatch):
    (tmp_path / 'cat').mkdir()
    shutil.copy(build_catalogue(tmp_path / 'cat'), tmp_path / 'catalogue.db')
    with closing(connect(tmp_path / 'brickwork.db', require_catalogue=False)):
        pass                                                                  # a fresh `setup` file; the catalogue is hand-copied, never activated
    client = app_on(tmp_path, monkeypatch, 'no-activation')
    page = client.get('/manage/add')
    assert page.status_code == 200 and 'python -m brickwork.store4 catalogue reconcile' in page.get_data(as_text=True)
    with client.session_transaction() as session:
        csrf = session['bw_add_csrf']
    for result in (client.get('/manage/add/search', query_string={'type': 'set', 'q': 'x'}), review(client, csrf)):
        assert result.status_code == 400 and 'catalogue reconcile' in result.json['error']


def test_a_collection_with_no_catalogue_file_says_where_to_get_one(tmp_path, monkeypatch):
    with closing(connect(tmp_path / 'brickwork.db', require_catalogue=False)):
        pass
    page = app_on(tmp_path, monkeypatch, 'no-catalogue').get('/manage/add')
    assert page.status_code == 200 and 'catalogue download' in page.get_data(as_text=True)


# ---------- a set becomes copies ----------

def test_a_set_becomes_copies_with_the_preselected_list_and_undo_archives_them(world, client, csrf, read):
    proposal = review(client, csrf, '1000-1 x2\n2070-1').json
    assert proposal['unresolved'] == [] and [r['quantity'] for r in proposal['items']] == [2, 1]
    assert proposal['items'][0]['import_notes'] == ['Part list: Rebrickable version 1 of 1, latest']
    assert confirm(client, csrf, proposal).status_code == 400                     # both are owned already: choose another copy or skip
    items = proposal['items']
    items[0].update(decision='another', completeness='complete')
    items[1].update(decision='another', condition='new')
    result = client.post('/manage/add/confirm', json=dict(csrf_token=csrf, token=proposal['token'], items=items))
    assert result.status_code == 200
    first, second = result.json['receipts']
    assert len(first['copies']) == 2 and len(second['copies']) == 1 and first['stock'] is None
    assert first['url'] == f"/collection/item/{first['item_id']}?copy={first['copies'][0]}" and second['url'] == f"/collection/item/{second['item_id']}?copy={second['copies'][0]}"   # the link to the added set (#380)
    assert client.get(first['url']).status_code == 200
    with read() as db:
        new = db.execute('SELECT * FROM copy WHERE id IN (?, ?)', first['copies']).fetchall()
        assert {(c['inventory_source'], c['completeness'], c['completeness_source'], c['condition']) for c in new} == {('rebrickable', 'complete', 'manual', 'used')}
        duplo = db.execute('SELECT * FROM copy WHERE id=?', (second['copies'][0],)).fetchone()
        latest = db.execute('SELECT version FROM catalogue.inventory WHERE item_id=? AND is_latest=1', (world.duplo,)).fetchone()[0]
        assert (duplo['inventory_source'], duplo['inventory_version'], duplo['condition']) == ('rebrickable', latest, 'new')
        live = lambda cid: db.execute('SELECT count(*) FROM copy_part WHERE copy_id=? AND retired_at IS NULL', (cid,)).fetchone()[0]
        assert live(first['copies'][0]) == live(world.copy_a) > 0                 # materialised in the same transaction as the copy
        receipts = db.execute("SELECT * FROM event WHERE entity_kind='add' AND field='receipt' AND entity_id=? ORDER BY id", (result.json['batch'],)).fetchall()
        assert len(receipts) == 2 and receipts[0]['via'] == 'app' and json.loads(receipts[0]['new_value'])['copies'] == first['copies']
        job = pipeline.Pipeline(db).status(first['job_id'])
        assert (job['state'], [s['name'] for s in job['steps']], job['item_id']) == ('queued', list(pipeline.STEPS), world.keep)
    # A lost response cannot create a second batch.
    again = client.post('/manage/add/confirm', json=dict(csrf_token=csrf, token=proposal['token'], items=items))
    assert [r['copies'] for r in again.json['receipts']] == [first['copies'], second['copies']]
    with read() as db:
        assert db.execute('SELECT count(*) FROM copy').fetchone()[0] == 3 + 3
    assert undo(client, csrf, result.json['batch']).json['message'] == 'Undone'
    with read() as db:
        assert db.execute('SELECT count(*) FROM copy WHERE archived_at IS NULL').fetchone()[0] == 3
        assert db.execute("SELECT count(*) FROM event_undo u JOIN event e ON e.id=u.event_id WHERE e.entity_kind='add'").fetchone()[0] == 2
        before = db.execute('SELECT count(*) FROM event').fetchone()[0]
    assert undo(client, csrf, result.json['batch']).json['message'] == 'Undone'
    with read() as db:
        assert db.execute('SELECT count(*) FROM event').fetchone()[0] == before


def test_the_preselection_follows_the_pinned_version_and_a_set_with_no_list_gets_none(world, client, csrf, coll, read):
    versions = [r['version'] for r in coll.db.execute('SELECT version FROM catalogue.inventory WHERE item_id=? ORDER BY version', (world.duplo,))]
    assert len(versions) == 2
    copies.set_part_list_preference(coll.db, world.duplo, {'source': 'rebrickable', 'version': versions[0]}, via='cli')
    proposal = review(client, csrf, '2070-1').json
    assert proposal['items'][0]['import_notes'][0].startswith('Part list: Rebrickable version 1 of 2')
    receipt = confirm(client, csrf, proposal, decision='another').json['receipts'][0]
    with read() as db:
        assert db.execute('SELECT inventory_version FROM copy WHERE id=?', (receipt['copies'][0],)).fetchone()[0] == versions[0]
    # An unidentified set has no part list at all.
    receipt = confirm(client, csrf, review(client, csrf, '99999-9').json, decision='unidentified').json['receipts'][0]
    with read() as db:
        copy = db.execute('SELECT * FROM copy WHERE id=?', (receipt['copies'][0],)).fetchone()
        assert (copy['inventory_source'], copy['inventory_digest'], db.execute('SELECT count(*) FROM copy_part WHERE copy_id=?', (copy['id'],)).fetchone()[0]) == ('none', None, 0)


def test_a_marked_copy_cannot_be_undone(world, client, csrf, coll, read):
    batch = confirm(client, csrf, review(client, csrf, '1000-2').json, decision='another').json
    copy_id = batch['receipts'][0]['copies'][0]
    coll.mark(copy_id, '3001', '4', missing=1)
    refused = undo(client, csrf, batch['batch'])
    assert refused.status_code == 400 and 'undo the later save first' in refused.json['error']
    with read() as db:
        assert db.execute('SELECT archived_at FROM copy WHERE id=?', (copy_id,)).fetchone()[0] is None
        assert db.execute("SELECT count(*) FROM event_undo u JOIN event e ON e.id=u.event_id WHERE e.entity_kind='add'").fetchone()[0] == 0


# ---------- BrickLink's list, pending, settled through the Add flow ----------

def test_bricklink_pending_settles_end_to_end_through_add(world, client, csrf, key, coll, read, pair, monkeypatch):
    coll.setting('prefer_bricklink_inventory', 'true')
    proposal = review(client, csrf, '1000-2').json
    assert "Part list: BrickLink's" in proposal['items'][0]['import_notes'][0]
    confirmed = confirm(client, csrf, proposal, decision='another').json['receipts'][0]
    copy_id = confirmed['copies'][0]
    assert [p['copy_id'] for p in confirmed['pending']] == [copy_id]
    with read() as db:
        copy = db.execute('SELECT * FROM copy WHERE id=?', (copy_id,)).fetchone()
        assert (copy['inventory_source'], copy['inventory_pending']) == ('rebrickable', 'bricklink')
        assert db.execute('SELECT kind FROM job WHERE id=?', (copy['pending_job_id'],)).fetchone()[0] == 'bricklink_subsets'
        assert drainer.pending(db) and drainer.poll_delay(db) == 1
    served = []
    monkeypatch.setitem(jobs._DEFAULT_HTTP, 'bricklink', lambda url, headers: (served.append(url), (200, reply(entry('3001', 5, 2), entry('3023', 1, 1))))[1])
    drainer.drain_once(pair)                                                # both runners: the fetch job, then the pipeline job
    assert len(served) == 1
    with read() as db:
        copy = db.execute('SELECT * FROM copy WHERE id=?', (copy_id,)).fetchone()
        assert (copy['inventory_source'], copy['inventory_pending']) == ('bricklink', None)       # settled: switched automatically (unmarked)
        assert db.execute("SELECT count(*) FROM job WHERE kind='item' AND state='done' AND json_extract(payload,'$.batch') IS NULL").fetchone()[0] == 1
        # #217: a pictures batch for the Rebrickable lines at Add, then one for the BrickLink lines the switch brought, queued now
        batches = [r[0] for r in db.execute("SELECT DISTINCT json_extract(payload,'$.batch') FROM job WHERE kind='item' AND json_extract(payload,'$.batch') IS NOT NULL ORDER BY id")]
        assert len(batches) == 2 and all(b.startswith('pictures-') for b in batches)
        waiting = {r[0] for r in db.execute("SELECT item_id FROM job WHERE state='queued'")}
        assert waiting and waiting <= {r[0] for r in db.execute('SELECT item_id FROM copy_part WHERE copy_id=? AND retired_at IS NULL', (copy_id,))}
    drainer.drain_once(pair)
    with read() as db:
        assert {r['state'] for r in db.execute('SELECT state FROM job')} == {'done'}
        assert drainer.poll_delay(db) is None and not drainer.pending(db)
    assert undo(client, csrf, confirmed['batch']).json['message'] == 'Undone'
    with read() as db:
        assert db.execute('SELECT archived_at IS NOT NULL FROM copy WHERE id=?', (copy_id,)).fetchone()[0] == 1


def test_undo_before_the_fetch_ends_clears_the_pending_state(world, client, csrf, key, coll, read):
    coll.setting('prefer_bricklink_inventory', 'true')
    batch = confirm(client, csrf, review(client, csrf, '1000-2').json, decision='another').json
    assert undo(client, csrf, batch['batch']).json['message'] == 'Undone'
    with read() as db:
        copy = db.execute('SELECT * FROM copy WHERE id=?', (batch['receipts'][0]['copies'][0],)).fetchone()
        assert copy['archived_at'] and copy['inventory_pending'] is None and copy['pending_job_id'] is None


# ---------- loose stock, figures, wishes ----------

def test_loose_parts_merge_and_undo_restores_the_quantity(world, client, csrf, read):
    proposal = review(client, csrf, '3001 x4', type='part', where='loose').json
    assert proposal['items'][0]['kind'] == 'part' and proposal['items'][0]['color_id'] is None
    assert confirm(client, csrf, proposal).status_code == 400                    # a part needs a colour
    result = confirm(client, csrf, proposal, color_id=world.red, condition='used', decision='another')
    assert result.status_code == 200
    stock_id = result.json['receipts'][0]['stock']
    with read() as db:
        row = db.execute('SELECT * FROM stock WHERE id=?', (stock_id,)).fetchone()
        assert (row['kind'], row['quantity'], row['storage_id'], row['lot_id']) == ('part', 4, None, None)     # the world's used row has a lot: another key
        assert row['id'] != world.stock_brick
    again = confirm(client, csrf, review(client, csrf, '3001 x2', type='part', where='loose').json, color_id=world.red, condition='used', decision='another').json
    assert again['receipts'][0]['stock'] == stock_id
    with read() as db:
        assert db.execute('SELECT quantity FROM stock WHERE id=?', (stock_id,)).fetchone()[0] == 6
        assert db.execute('SELECT count(*) FROM stock WHERE archived_at IS NULL AND item_id=? AND color_id=?', (world.brick, world.red)).fetchone()[0] == 3
    refused = undo(client, csrf, result.json['batch'])                            # the later add onto the same row is still there
    assert refused.status_code == 400 and 'Stock changed since this save' in refused.json['error']
    assert undo(client, csrf, again['batch']).status_code == 200
    with read() as db:
        assert db.execute('SELECT quantity, archived_at FROM stock WHERE id=?', (stock_id,)).fetchone()[:] == (4, None)
    assert undo(client, csrf, result.json['batch']).status_code == 200
    with read() as db:
        assert db.execute('SELECT archived_at IS NOT NULL FROM stock WHERE id=?', (stock_id,)).fetchone()[0] == 1


def test_a_figure_added_loose_carries_its_part_list_times_the_quantity(world, client, csrf, read):
    receipt = confirm(client, csrf, review(client, csrf, 'fig-000004 x2', type='minifigure', where='loose').json, decision='another').json['receipts'][0]
    with read() as db:
        row = db.execute('SELECT * FROM stock WHERE id=?', (receipt['stock'],)).fetchone()
        latest = db.execute('SELECT id, version, digest FROM catalogue.inventory WHERE item_id=? AND is_latest=1', (world.figure,)).fetchone()
        assert (row['kind'], row['quantity'], row['inventory_source'], row['inventory_version'], row['inventory_digest']) == ('minifigure', 2, 'rebrickable', latest['version'], latest['digest'])
        parts = {(p['item_id'], p['color_id'], p['is_spare']): p['quantity'] for p in db.execute('SELECT * FROM stock_part WHERE stock_id=?', (receipt['stock'],))}
        want = {(p['item_id'], p['color_id'], p['is_spare']): p['quantity'] * 2 for p in db.execute('SELECT * FROM catalogue.inventory_part WHERE inventory_id=?', (latest['id'],))}
        assert parts == want and parts
    second = confirm(client, csrf, review(client, csrf, 'fig-000004', type='minifigure', where='loose').json, decision='another').json
    assert second['receipts'][0]['stock'] != receipt['stock']                    # a figure never merges
    assert undo(client, csrf, second['batch']).status_code == 200
    with read() as db:
        assert db.execute('SELECT archived_at IS NOT NULL FROM stock WHERE id=?', (second['receipts'][0]['stock'],)).fetchone()[0] == 1


def test_a_gear_item_added_as_owned_goes_to_stock_without_a_colour(world, client, csrf, read):
    unknown = review(client, csrf, 'bag-7', type='gear').json
    receipt = confirm(client, csrf, unknown, decision='unidentified', condition='new').json['receipts'][0]
    with read() as db:
        row = db.execute('SELECT * FROM stock WHERE id=?', (receipt['stock'],)).fetchone()
        assert (row['kind'], row['color_id'], row['condition'], row['quantity']) == ('gear', None, 'new', 1)
        assert db.execute('SELECT name, born_key FROM item WHERE id=?', (row['item_id'],)).fetchone()[:] == ('bag-7', None)


def test_a_wish_is_added_raised_and_undone(world, client, csrf, read):
    proposal = review(client, csrf, '2070-1', where='wishlist').json
    assert proposal['items'][0]['condition'] == 'used'
    batch = confirm(client, csrf, proposal, condition='any', decision='another').json
    wish_id = batch['receipts'][0]['wish']
    assert batch['receipts'][0]['url'] == f'/collection/wishes/{wish_id}'      # the link opens the wish itself (#380)
    with read() as db:
        wish = db.execute('SELECT * FROM wish WHERE id=?', (wish_id,)).fetchone()
        assert (wish['kind'], wish['condition'], wish['quantity'], wish['wishlist_id']) == ('set', 'any', 1, 'default')
    again = review(client, csrf, '2070-1 x2', where='wishlist').json
    assert confirm(client, csrf, again).status_code == 400                       # already on the wishlist: choose
    raised = confirm(client, csrf, again, decision='another').json
    assert raised['receipts'][0]['wish'] == wish_id
    with read() as db:
        assert db.execute('SELECT quantity FROM wish WHERE id=?', (wish_id,)).fetchone()[0] == 3
    assert undo(client, csrf, raised['batch']).status_code == 200
    with read() as db:
        assert db.execute('SELECT quantity, archived_at FROM wish WHERE id=?', (wish_id,)).fetchone()[:] == (1, None)
    assert undo(client, csrf, batch['batch']).status_code == 200
    with read() as db:
        assert db.execute('SELECT archived_at IS NOT NULL FROM wish WHERE id=?', (wish_id,)).fetchone()[0] == 1


def test_adding_to_a_wish_with_another_condition_makes_it_any(world, client, csrf, read):
    """#887: a wish merged with a row of a different condition asks for any; the same condition stays."""
    proposal = review(client, csrf, '2070-1', where='wishlist').json
    wish_id = confirm(client, csrf, proposal, condition='new', decision='another').json['receipts'][0]['wish']
    same = review(client, csrf, '2070-1', where='wishlist').json
    confirm(client, csrf, same, condition='new', decision='another')
    with read() as db:
        assert db.execute('SELECT condition, quantity FROM wish WHERE id=?', (wish_id,)).fetchone()[:] == ('new', 2)
    other = review(client, csrf, '2070-1', where='wishlist').json
    raised = confirm(client, csrf, other, condition='used', decision='another').json
    with read() as db:
        assert db.execute('SELECT condition, quantity FROM wish WHERE id=?', (wish_id,)).fetchone()[:] == ('any', 3)
    assert undo(client, csrf, raised['batch']).status_code == 200
    with read() as db:
        assert db.execute('SELECT condition, quantity FROM wish WHERE id=?', (wish_id,)).fetchone()[:] == ('new', 2)


def test_a_wanted_list_file_resolves_creates_lists_and_undoes(world, client, csrf, read):
    xml = ('<INVENTORY><ITEM><ITEMTYPE>P</ITEMTYPE><ITEMID>3001</ITEMID><COLOR>5</COLOR><MINQTY>3</MINQTY><CONDITION>N</CONDITION>'
           '<MAXPRICE>0.5000</MAXPRICE><WANTEDLISTID>777</WANTEDLISTID></ITEM><ITEM><ITEMTYPE>Q</ITEMTYPE><ITEMID>1</ITEMID></ITEM></INVENTORY>')
    response = client.post('/manage/add/review', data=dict(csrf_token=csrf, type='part', where='wishlist', mode='file', list_id='default',
                                                           file=(io.BytesIO(xml.encode()), 'wanted.xml')), content_type='multipart/form-data')
    proposal = response.json
    row = proposal['items'][0]
    assert (row['kind'], row['color_id'], row['quantity'], row['condition'], row['list_id']) == ('part', world.red, 3, 'new', 'new-bl:777')
    assert row['max_price'] == '0.5000' and len(proposal['unresolved']) == 1 and 'item type' in proposal['unresolved'][0]['reason']
    batch = confirm(client, csrf, proposal, decision='another').json            # 3001 red is in stock already: a wish for more is a choice
    with read() as db:
        listing = db.execute("SELECT * FROM wishlist WHERE bricklink_id='777'").fetchone()
        wish = db.execute('SELECT * FROM wish WHERE id=?', (batch['receipts'][0]['wish'],)).fetchone()
        assert listing['name'] == 'BrickLink 777' and (wish['wishlist_id'], wish['color_id'], wish['max_price']) == (listing['id'], world.red, '0.5000')
    assert undo(client, csrf, batch['batch']).status_code == 200
    with read() as db:
        assert db.execute("SELECT archived_at IS NOT NULL FROM wishlist WHERE bricklink_id='777'").fetchone()[0] == 1


def test_a_rebrickable_csv_resolves_by_born_numbers_and_colour_ids(world, client, csrf):
    csv_text = 'part_num,color_id,quantity\n3023,15,4\n9999x,15,1\n'
    response = client.post('/manage/add/review', data=dict(csrf_token=csrf, type='part', where='loose', mode='file',
                                                           file=(io.BytesIO(csv_text.encode()), 'parts.csv')), content_type='multipart/form-data')
    proposal = response.json
    assert [(r['number'], r['color_id'], r['quantity']) for r in proposal['items'] if not r.get('unknown')] == [('3023', world.white, 4)]
    assert [r['number'] for r in proposal['items'] if r.get('unknown')] == ['9999x']
    # a known colour stays with an unknown part, so Add as unidentified needs no second choice (Codex on M.8c)
    assert [r['color_id'] for r in proposal['items'] if r.get('unknown')] == [world.white]


# #140: BrickLink files several Rebrickable parts under one number (3001 also names the old mould 3556). Found in the gate run (#88).

def ambiguous(monkeypatch, *item_ids):
    from brickwork.store4 import identity
    from brickwork.store4.errors import AmbiguousIdentity
    def resolve(db, kind, number, colour, exhaustive=False):
        raise AmbiguousIdentity(f'bricklink {kind} {number} names items {item_ids}', item_ids)
    monkeypatch.setattr(identity, 'resolve_inverse', resolve)


def xml_review(client, csrf, number, colour):
    xml = f'<INVENTORY><ITEM><ITEMTYPE>P</ITEMTYPE><ITEMID>{number}</ITEMID><COLOR>{colour}</COLOR><MINQTY>2</MINQTY></ITEM></INVENTORY>'
    return client.post('/manage/add/review', data=dict(csrf_token=csrf, type='part', where='loose', mode='file',
                                                       file=(io.BytesIO(xml.encode()), 'wanted.xml')), content_type='multipart/form-data').json


def test_a_bricklink_number_naming_several_parts_takes_the_one_with_the_same_number_and_says_so(world, client, csrf, monkeypatch):
    ambiguous(monkeypatch, world.brick, world.plate)                          # 3001 and 3023 both under BrickLink 3001
    proposal = xml_review(client, csrf, '3001', '5')
    row = proposal['items'][0]
    assert not proposal['unresolved'] and (row['item_id'], row['color_id'], row['quantity']) == (world.brick, world.red, 2)
    assert 'BrickLink 3001 also names 3023 · taken as 3001, the same number' in row['import_notes']


def test_without_a_same_number_part_the_row_names_the_candidates_not_the_colour(world, client, csrf, monkeypatch):
    ambiguous(monkeypatch, world.brick, world.plate)
    proposal = xml_review(client, csrf, '3001b', '5')
    assert not proposal['items']
    reason = proposal['unresolved'][0]['reason']
    assert reason.startswith('BrickLink 3001b names several catalogue parts (3001, 3023)') and 'Colour' not in reason


# Brickset's My Sets export (#12 step 2): its real header, synthetic rows. The user's own export is never committed.
BRICKSET_HEADER = ('SetID,Number,Variant,YearFrom,Category,Theme,ThemeGroup,Subtheme,SetName,Image,ImageFilename,USRetailPrice,UKRetailPrice,'
                   'CARetailPrice,DERetailPrice,USDateAdded,USDateRemoved,Pieces,Minifigs,MinifigNumbers,PackagingType,Availability,USItemNumber,'
                   'EUItemNumber,EAN,UPC,Width,Height,Depth,Weight,ModelDimension1,ModelDimension2,ModelDimension3,AgeMin,AgeMax,OwnCount,WantCount,'
                   'InstructionsCount,AdditionalImageCount,Released,Rating,BrickLinkSoldPriceNew,BrickLinkSoldPriceUsed,Designers,LaunchDate,ExitDate,'
                   'Own,Want,QtyOwned,QtyOwnedNew,QtyOwnedUsed,QtyWanted,WantedPriority,,Flag2,Flag3,Flag4,Flag5,Flag6,Flag7,Flag8,UserNotes')


def brickset_row(number, variant, own='', want='', owned='0', new='0', used='0', wanted='0', notes=''):
    cells = dict(Number=number, Variant=variant, Own=own, Want=want, QtyOwned=owned, QtyOwnedNew=new, QtyOwnedUsed=used, QtyWanted=wanted,
                 UserNotes=notes)
    return ','.join('"' + cells.get(name, '') + '"' for name in BRICKSET_HEADER.split(','))


def brickset_review(client, csrf, rows, where, kind='set'):
    text = '\n'.join([BRICKSET_HEADER, *rows, '', ''])
    return client.post('/manage/add/review', data=dict(csrf_token=csrf, type=kind, where=where, mode='file', list_id='default',
                                                       file=(io.BytesIO(text.encode('utf-8-sig')), 'Brickset-list.csv')), content_type='multipart/form-data')


def test_a_brickset_file_brings_its_owned_sets_split_by_condition(world, client, csrf):
    rows = [brickset_row('1000', '1', own='X', owned='3', new='1', used='1', notes='Shelf A'), brickset_row('2070', '1', want='X', wanted='2'),
            brickset_row('1000', '2', own='X')]
    proposal = brickset_review(client, csrf, rows, 'owned').json
    assert [(r['number'], r['quantity'], r['condition'], r['note']) for r in proposal['items']] == [
        ('1000-1', 1, 'new', 'Shelf A'), ('1000-1', 1, 'used', 'Shelf A'), ('1000-1', 1, 'used', 'Shelf A'), ('1000-2', 1, 'used', None)]
    assert not proposal['unresolved']                                         # the wanted 2070-1 is not owned: not offered here


def test_a_brickset_file_brings_its_wanted_sets_to_a_wishlist(world, client, csrf):
    rows = [brickset_row('1000', '1', own='X', owned='1'), brickset_row('2070', '1', want='X', wanted='2'), brickset_row('1000', '2', want='X')]
    proposal = brickset_review(client, csrf, rows, 'wishlist').json
    assert [(r['number'], r['quantity'], r['where']) for r in proposal['items']] == [('2070-1', 2, 'wishlist'), ('1000-2', 1, 'wishlist')]


@pytest.mark.parametrize('case, message', [
    ('columns', 'This Brickset file has no QtyOwned, QtyOwnedNew column'),
    ('kind', 'A Brickset file lists sets'),
    ('empty', 'This Brickset file has no set marked owned')])
def test_a_brickset_file_the_import_cannot_read_is_refused_plainly(world, client, csrf, case, message):
    if case == 'columns':
        text = 'SetID,Number,Variant,Own,Want,QtyOwnedUsed,QtyWanted\n"1","1000","1","X","","0","0"\n'
        response = client.post('/manage/add/review', data=dict(csrf_token=csrf, type='set', where='owned', mode='file',
                                                               file=(io.BytesIO(text.encode()), 'Brickset-list.csv')), content_type='multipart/form-data')
    else:
        response = brickset_review(client, csrf, [brickset_row('1000', '1', want='X', wanted='1')], 'owned', 'part' if case == 'kind' else 'set')
    assert response.status_code == 400 and message in response.get_data(as_text=True)


# ---------- an unknown number: both offers ----------

def test_an_unknown_set_number_offers_fetch_and_unidentified(world, client, csrf, read, monkeypatch):
    monkeypatch.delenv(rebrickable_api.KEY_ENV, raising=False)
    proposal = review(client, csrf, '99999-9 x2').json
    row = proposal['items'][0]
    assert (row['unknown'], row['item_id'], row['number'], row['kind']) == (True, None, '99999-9', 'set')
    assert row['offers']['unidentified'] is True and row['offers']['fetch'] == {'available': False, 'why': 'Add a Rebrickable key in Tools & Admin first'}
    assert 'add a Rebrickable key' in row['offers']['help']
    before = counts(read)
    assert confirm(client, csrf, proposal).status_code == 400                    # an unknown number needs a choice
    assert confirm(client, csrf, proposal, decision='fetch').status_code == 400   # fetching needs a key
    assert counts(read) == before


def test_fetch_from_rebrickable_queues_the_job_and_add_as_unidentified_makes_a_local_item(world, client, csrf, read, monkeypatch):
    monkeypatch.setenv(rebrickable_api.KEY_ENV, 'x')
    row = review(client, csrf, '99999-9').json['items'][0]
    assert row['offers']['fetch'] == {'available': True, 'why': None} and 'fetch it from Rebrickable' in row['offers']['help']
    batch = confirm(client, csrf, review(client, csrf, '99999-9').json, decision='fetch').json
    receipt = batch['receipts'][0]
    assert receipt['fetch_job'] and receipt['job_id'] is None and receipt['copies'] == []
    with read() as db:
        job = jobs.status(db, receipt['fetch_job'])
        assert (job['kind'], job['state'], job['number'], job['item_id']) == ('rebrickable_set', 'queued', '99999-9', None)
        assert db.execute('SELECT count(*) FROM copy').fetchone()[0] == 3 and drainer.pending(db)
    assert undo(client, csrf, batch['batch']).status_code == 200                  # nothing to archive yet
    # Add as unidentified: a local set named as typed, the typed number a to_check BrickLink link, a copy with no list.
    batch = confirm(client, csrf, review(client, csrf, '99999-9 x2').json, decision='unidentified').json
    receipt = batch['receipts'][0]
    assert len(receipt['copies']) == 2
    with read() as db:
        item = db.execute('SELECT * FROM item WHERE id=?', (receipt['item_id'],)).fetchone()
        assert (item['origin'], item['kind'], item['name'], item['born_key'], item['id'] >= 1_000_000_000) == ('local', 'set', '99999-9', None, True)
        links = db.execute('SELECT * FROM item_link WHERE item_id=?', (item['id'],)).fetchall()
        assert [(l['provider'], l['provider_kind'], l['provider_key'], l['status']) for l in links] == [('bricklink', 'S', '99999-9', 'to_check')]
    assert client.get(f'/collection/item/{item["id"]}').status_code == 200        # it works on every screen
    # The same typed number is the same item again.
    again = confirm(client, csrf, review(client, csrf, '99999-9').json, decision='unidentified').json['receipts'][0]
    assert again['item_id'] == receipt['item_id']
    assert undo(client, csrf, batch['batch']).status_code == 200
    with read() as db:
        assert db.execute('SELECT count(*) FROM copy WHERE item_id=? AND archived_at IS NULL', (receipt['item_id'],)).fetchone()[0] == 1


def test_a_dotted_unknown_set_number_offers_only_unidentified(world, client, csrf):
    # Rebrickable cannot have a dotted set number: no fetch offer, and no TypeError on the missing one (Codex on M.8c)
    row = review(client, csrf, 'custom.1').json['items'][0]
    assert (row['unknown'], row['offers']['fetch'], row['offers']['help']) == (True, None, 'Not in the catalogue · add it as unidentified')
    assert confirm(client, csrf, review(client, csrf, 'custom.1').json, decision='unidentified').status_code == 200


def test_a_failed_fetch_job_is_retried_from_add(world, client, csrf, read, monkeypatch, pair):
    # Retry dispatches by the job's kind: a Fetch from Rebrickable job is store4's, not the pipeline's (Codex on M.8c)
    monkeypatch.setenv(rebrickable_api.KEY_ENV, 'x')
    monkeypatch.setattr('brickwork.web.views.bw_start_worker', lambda: None)
    job = confirm(client, csrf, review(client, csrf, '99999-9').json, decision='fetch').json['receipts'][0]['fetch_job']
    with closing(sqlite3.connect(pair)) as db, db:
        db.execute("UPDATE job SET state='failed', error='down', error_code='source_error', attempts=3 WHERE id=?", (job,))
    assert client.post(f'/manage/add/jobs/{job}/retry', json=dict(csrf_token=csrf)).json == {'message': 'Queued'}
    with read() as db:
        assert tuple(db.execute('SELECT state, error, attempts FROM job WHERE id=?', (job,)).fetchone()) == ('queued', None, 0)


def test_an_unknown_part_offers_only_unidentified_and_a_part_needs_a_colour(world, client, csrf):
    proposal = review(client, csrf, 'zzz1', type='part', where='wishlist').json
    row = proposal['items'][0]
    assert row['offers']['fetch'] is None and row['offers']['help'] == 'Not in the catalogue · add it as unidentified'
    assert confirm(client, csrf, proposal, decision='unidentified').status_code == 400
    assert confirm(client, csrf, proposal, decision='unidentified', color_id=world.red).status_code == 200


def test_several_matches_are_never_guessed(world, client, csrf, coll):
    coll.link(world.brick, 'dup-key', kind='P')
    coll.link(world.plate, 'dup-key', kind='P')
    proposal = review(client, csrf, 'dup-key', type='part', where='loose').json
    assert proposal['items'] == [] and 'matches 2 items' in proposal['unresolved'][0]['reason']


# ---------- the review is checked, not trusted ----------

def test_edits_are_validated_and_skip_adds_nothing(world, client, csrf, read):
    proposal = review(client, csrf, '2070-1').json
    before = counts(read)
    for bad in (dict(where='nowhere'), dict(condition='mint'), dict(completeness='perfect'), dict(quantity='0'), dict(storage_id='nope')):
        assert confirm(client, csrf, proposal, decision='another', **bad).status_code == 400, bad
    assert counts(read) == before
    skipped = confirm(client, csrf, proposal, decision='skip')
    assert skipped.status_code == 200 and skipped.json['receipts'] == [] and counts(read) == before
    forged = dict(csrf_token=csrf, token=proposal['token'] + 'x', items=proposal['items'])
    assert client.post('/manage/add/confirm', json=forged).status_code == 400
    assert client.post('/manage/add/review', json=dict(type='set', where='owned', mode='paste', text='1000-1')).status_code == 400   # no CSRF token
    assert review(client, csrf, '', mode='photo').status_code == 400


def test_a_review_sent_again_after_a_row_was_saved_changes_nothing_for_it(world, client, csrf, read):
    proposal = review(client, csrf, '1000-2\n2070-1').json
    items = proposal['items']
    for item in items:
        item['decision'] = 'another'
    first = client.post('/manage/add/confirm', json=dict(csrf_token=csrf, token=proposal['token'], items=items))
    again = client.post('/manage/add/confirm', json=dict(csrf_token=csrf, token=proposal['token'], items=items))
    assert first.status_code == again.status_code == 200
    assert [r['copies'] for r in again.json['receipts']] == [r['copies'] for r in first.json['receipts']]
    assert counts(read)['copy'] == 3 + 2


# ---------- the jobs the Add queued ----------

def test_the_job_endpoint_reports_steps_without_payloads_and_retry_requeues(world, client, csrf, read, pair):
    receipt = confirm(client, csrf, review(client, csrf, '1000-2').json, decision='another').json['receipts'][0]
    events = client.get(f'/manage/add/jobs/{receipt["job_id"]}').json['events']
    assert [e['step'] for e in events] == [*pipeline.STEPS, None] and events[-1]['message'] == 'Import queued'
    assert client.get('/manage/add/jobs/99999').status_code == 404
    drainer.drain_once(pair)
    events = client.get(f'/manage/add/jobs/{receipt["job_id"]}').json['events']
    assert events[-1]['state'] == 'done' and events[-1]['message'] == 'Import complete'
    assert {e['step']: e['message'] for e in events}['pictures'].startswith('skipped')
    assert client.post(f'/manage/add/jobs/{receipt["job_id"]}/retry', json=dict(csrf_token=csrf)).json == {'message': 'Queued'}


# ---------- the page's frames, links into it and the shell ----------

def page(client, route):
    response = client.get(route)
    assert response.status_code == 200
    return BeautifulSoup(response.data, 'html.parser')


def test_the_wanted_link_of_a_figure_uses_the_review_confirm_and_undo(world, client, csrf, coll, monkeypatch):
    monkeypatch.setattr('brickwork.web.views.bw_start_worker', lambda: None)
    route = f'/collection/item/{world.figure}'
    link = page(client, route).select_one('[data-module=wanted] a')
    assert link['href'] == '/manage/add?type=minifigure&where=wishlist&number=fig-000004'
    target = page(client, link['href'])
    assert target.select_one('input[name=type][checked]')['value'] == 'minifigure'
    assert target.select_one('input[name=where][checked]')['value'] == 'wishlist'
    assert target.select_one('input[name=mode][checked]')['value'] == 'paste'
    assert target.select_one('[data-paste]').get_text() == 'fig-000004'
    proposal = review(client, csrf, 'fig-000004', type='minifigure', where='wishlist').json
    assert len(proposal['items']) == 1
    confirmed = confirm(client, csrf, proposal, decision='another')            # one is in stock already: a wish for more is a choice
    assert confirmed.status_code == 200, confirmed.json
    wanted = lambda: page(client, route).select_one('[data-module=wanted]').get_text()
    assert 'On the wishlist' in wanted()
    coll.sql("UPDATE wish SET max_price='11408.95', max_price_currency='EUR' WHERE item_id=?", (world.figure,))
    assert '€11,408.95' in wanted()
    # A later edit of the wish blocks the Undo of the add; it never restores over the edit.
    blocked = undo(client, csrf, confirmed.json['batch'])
    assert blocked.status_code == 400 and 'undo the later save first' in blocked.json['error']
    assert '€11,408.95' in wanted()
    coll.sql("UPDATE wish SET max_price=NULL, max_price_currency=NULL WHERE item_id=?", (world.figure,))
    assert undo(client, csrf, confirmed.json['batch']).status_code == 200
    assert 'Not on the wishlist' in wanted()


@pytest.mark.parametrize('query', ['type=X', 'type=X&where=X', 'type=&where=', 'type=zzz'])
def test_add_invalid_initial_radios_fall_back(world, client, query):
    soup = page(client, '/manage/add?' + query)
    assert [r['value'] for r in soup.select('input[name=type][checked]')] == ['set']
    assert [r['value'] for r in soup.select('input[name=where][checked]')] == ['owned']


def test_add_review_frames(world, client):
    soup = page(client, '/manage/add')
    assert not soup.select('.breadcrumb')
    root = soup.select_one('#bw-add')
    assert root.select_one('header h1').text == 'Add'
    where = root.select_one('input[name=where]').find_parent('div')
    assert 'bw-add-continuous' in where['class']
    assert [i['value'] for i in where.select('input')] == ['owned', 'loose', 'wishlist']
    assert not root.select('[data-filters], [data-filter-panel], [data-type-filter]')
    assert root.select_one('fieldset[aria-label=How]') and not root.select_one('fieldset[aria-label=How] legend')
    assert [i['value'] for i in root.select('fieldset[aria-label=How] input')] == ['search', 'paste', 'file', 'photo', 'scan']
    assert root.select_one('.bw-add-search-field input[aria-label]')
    assert root.select_one('[data-candidates][hidden]') and root.select_one('[data-mode=photo][hidden] input[type=file][accept="image/*"]')       # the photo mode's candidates (M.8h)


def test_the_rail_marks_add_current(world, client, app4):
    from brickwork.web.ui import navigation
    with app4.test_request_context('/manage/add'):
        from flask import session
        from brickwork.web.auth import SESSION_PASSWORD, password_mark
        session['_user_id'] = 'admin'
        session['_fresh'] = True
        session[SESSION_PASSWORD] = password_mark(app4.config['AUTHENTICATION_PASSWORD'])
        app4.preprocess_request()
        links = [link for _, links in navigation() for link in links]
        assert [link['title'] for link in links if link['active']] == ['Add']
    html = client.get('/manage/add').get_data(as_text=True)
    assert 'id="global-jump"' in html and 'aria-current="page"' in html


def test_a_collection_that_is_not_set_up_shows_the_notice(tmp_path, monkeypatch):
    (tmp_path / 'not-set-up').mkdir()
    client = app_on(tmp_path / 'not-set-up', monkeypatch, 'not-set-up')
    page_ = client.get('/manage/add')
    assert page_.status_code == 200 and 'database is not available' in page_.get_data(as_text=True)
    assert client.get('/manage/add/search', query_string={'type': 'set', 'q': 'x'}).status_code == 400


def test_a_row_is_all_or_nothing(world, client, csrf, coll, read):
    """The copy, its figure and part lines, the pipeline job and the receipt commit together: a receipt that cannot be written leaves none."""
    proposal = review(client, csrf, '1000-1\n2070-1').json
    before = counts(read)
    with coll.db:
        coll.db.execute("CREATE TRIGGER reject_receipt BEFORE INSERT ON event WHEN NEW.entity_kind='add' AND NEW.field='receipt' BEGIN SELECT RAISE(ABORT,'receipt rejected'); END")
    refused = confirm(client, csrf, proposal, decision='another')
    assert refused.status_code == 400 and refused.json['receipts'] == []
    with read() as db:
        assert counts(read) == before
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
    with coll.db:
        coll.db.execute('DROP TRIGGER reject_receipt')
    assert confirm(client, csrf, proposal, decision='another').status_code == 200


def test_undo_of_an_add_is_refused_when_a_loose_figure_gap_was_filled(world, coll, read):
    """Review of M.8j: the same gap as the import's Undo: a Give changes only the figure's part lines."""
    from brickwork.core import add, workbench
    db = coll.db
    figure = coll.item('minifigs', 'fig-000004')
    row = dict(item_id=figure, kind='minifigure', where='loose', quantity=1, condition='used', color_id=None, decision='add', lot_id=None, storage_id=None)
    with db:
        db.execute('BEGIN IMMEDIATE')
        change = __import__('brickwork.core.stock', fromlist=['x']).add_loose(db, item_id=figure, quantity=1, condition='used')
    stock_id = change['id']
    part = db.execute('SELECT * FROM stock_part WHERE stock_id=? AND is_spare=0 LIMIT 1', (stock_id,)).fetchone()
    db.execute('UPDATE stock_part SET missing=1 WHERE id=?', (part['id'],))
    db.commit()
    with db:
        db.execute('BEGIN IMMEDIATE')
        change['after'] = dict(db.execute('SELECT * FROM stock WHERE id=?', (stock_id,)).fetchone())
        change['parts'] = __import__('brickwork.core.stock', fromlist=['x']).part_digest(db, stock_id)
    supplier = coll.add_stock('part', part['item_id'], colour=part['color_id'], quantity=2, condition=None)
    workbench.transfer(db, supplier, stock_id, 'stock-part', part['id'], 1)
    with pytest.raises(ValueError, match='changed since'):
        with db:
            db.execute('BEGIN IMMEDIATE')
            __import__('brickwork.core.stock', fromlist=['x']).undo_added(db, change)


# Brickset's minifigure export (#146): its real header (read from the maintainer's export, data never committed), synthetic rows.
BRICKSET_MINIFIG_HEADER = ('MinifigNumber,MinifigName,MinifigCategory,SetCount,YearFrom,Status,CharacterName,PriceNew,PriceUsed,Own,QtyOwned,'
                           'QtyOwnedLoose,Want,,Flag2,Flag3,Flag4,Flag5,Flag6,Flag7,Flag8,UserNotes')


def brickset_minifig(number, own='', owned='0', loose='0', want='', notes=''):
    cells = dict(MinifigNumber=number, Own=own, QtyOwned=owned, QtyOwnedLoose=loose, Want=want, UserNotes=notes)
    return ','.join('"' + cells.get(name, '') + '"' for name in BRICKSET_MINIFIG_HEADER.split(','))


def brickset_minifig_text(*rows):
    return '\n'.join([BRICKSET_MINIFIG_HEADER, *rows, '']).encode('utf-8-sig')


def test_a_brickset_minifigure_file_takes_the_loose_figures_and_the_wanted_ones():
    data = brickset_minifig_text(brickset_minifig('cas001', own='X', owned='3', loose='2', notes='Box 4'), brickset_minifig('cas002', own='X', owned='1'),
                                 brickset_minifig('sw0001', want='X'))
    loose = add.file_rows(data, 'Brickset-myMinifigs-owned.csv', 'minifigure', 'loose')
    assert [(r['kind'], r['number'], r['quantity'], r['note']) for r in loose] == [('minifigure', 'cas001', 2, 'Box 4')]   # QtyOwned counts the ones in sets
    wanted = add.file_rows(data, 'Brickset-myMinifigs-owned.csv', 'minifigure', 'wishlist')
    assert [(r['number'], r['quantity']) for r in wanted] == [('sw0001', 1)]


def test_a_brickset_minifigure_resolves_by_its_bricklink_number(world, client, csrf, pair):
    from brickwork.store4 import fetched
    from brickwork.core.transaction import transaction
    with closing(connect(pair)) as db:
        with transaction(db):
            fetched.add_item_link(db, world.figure, provider='bricklink', provider_kind='M', provider_key='syn0001', status='matched',
                                  method='external_ids', origin='shipped')
    response = client.post('/manage/add/review', data=dict(csrf_token=csrf, type='minifigure', where='loose', mode='file', list_id='default',
                           file=(io.BytesIO(brickset_minifig_text(brickset_minifig('syn0001', own='X', owned='2', loose='2'))), 'Brickset-myMinifigs-owned.csv')),
                           content_type='multipart/form-data')
    assert response.status_code == 200, response.get_data(as_text=True)
    items = response.json['items']
    assert [(r['item_id'], r['quantity']) for r in items] == [(world.figure, 2)]


@pytest.mark.parametrize('case, kind, message', [
    ('columns', 'minifigure', 'This Brickset file has no QtyOwnedLoose column'),
    ('kind', 'set', 'A Brickset minifigure file lists minifigures'),
    ('empty', 'minifigure', 'This Brickset file has no minifigure owned loose')])
def test_a_brickset_minifigure_file_the_import_cannot_read_is_refused_plainly(world, client, csrf, case, kind, message):
    if case == 'columns':
        data = b'MinifigNumber,Own,QtyOwned,Want\n"cas001","X","1",""\n'
    else:
        data = brickset_minifig_text(brickset_minifig('cas001', own='X', owned='1', loose='0'))
    response = client.post('/manage/add/review', data=dict(csrf_token=csrf, type=kind, where='loose', mode='file', list_id='default',
                           file=(io.BytesIO(data), 'Brickset-myMinifigs-owned.csv')), content_type='multipart/form-data')
    assert response.status_code == 400 and message in response.get_data(as_text=True)


def test_a_box_is_checked_at_bricklink_with_a_key_and_never_blocks_the_add(world, client, csrf, read, key, monkeypatch):
    """#382 part 2: one lookup per pick. BrickLink's name is taken, a box it does not list is flagged and its link left to check, and no key, a
    failed call or a used-up budget leaves the add exactly as part 1 made it."""
    from brickwork.core.sources import base
    asked = []

    def answer(code, data=None):
        return json.dumps({'meta': {'code': code, 'message': 'x', 'description': 'x'}, 'data': data})

    def net(request):
        asked.append(request.full_url.split('?')[0].rsplit('/items/', 1)[-1])
        if asked[-1] == 'ORIGINAL_BOX/1000-2':
            return answer(200, {'no': '1000-2', 'name': 'Castle &amp; Keep (Box)', 'type': 'ORIGINAL_BOX'})
        return answer(404)
    monkeypatch.setattr(base, 'transport', net)
    proposal = review(client, csrf, '1000-2', type='box').json
    row = proposal['items'][0]
    assert asked == ['ORIGINAL_BOX/1000-2'] and row['name'] == 'Castle & Keep (Box)' and row['bricklink'] == 'known'
    receipt = confirm(client, csrf, proposal).json['receipts'][0]
    with read() as db:
        item = db.execute('SELECT name FROM item WHERE id=?', (receipt['item_id'],)).fetchone()[0]
        status = db.execute('SELECT status FROM item_link WHERE item_id=?', (receipt['item_id'],)).fetchone()[0]
    assert item == 'Castle & Keep (Box)' and status == 'inferred' and asked == ['ORIGINAL_BOX/1000-2']      # confirm makes no second call
    proposal = review(client, csrf, '1000-2', type='instructions').json
    unknown = proposal['items'][0]
    assert unknown['bricklink'] == 'unknown' and 'does not list' in unknown['check_note']
    made = confirm(client, csrf, proposal).json['receipts'][0]
    with read() as db:
        assert db.execute('SELECT status FROM item_link WHERE item_id=?', (made['item_id'],)).fetchone()[0] == 'to_check'
    monkeypatch.setattr(base, 'transport', lambda request: (_ for _ in ()).throw(OSError('down')))
    proposal = review(client, csrf, '1000-1', type='box').json
    down = proposal['items'][0]               # a failed call: unchecked, the add goes on
    assert down['bricklink'] == 'unchecked' and not down['check_note']
    assert confirm(client, csrf, proposal).status_code == 200


def test_a_box_without_a_bricklink_key_makes_no_call(world, client, csrf, monkeypatch):
    from brickwork.core.sources import base
    for name in __import__('brickwork.store4.bricklink_api', fromlist=['KEY_ENVS']).KEY_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(base, 'transport', lambda request: (_ for _ in ()).throw(AssertionError('no call without a key')))
    row = review(client, csrf, '1000-2', type='box').json['items'][0]
    assert row['bricklink'] == 'unchecked' and row['from_set']


def test_a_review_makes_a_capped_number_of_bricklink_lookups(world, client, csrf, key, monkeypatch):
    from brickwork.core.sources import base
    asked = []
    monkeypatch.setattr(add, 'BOX_CHECKS', 1)
    monkeypatch.setattr(base, 'transport', lambda request: asked.append(request.full_url) or json.dumps(
        {'meta': {'code': 200, 'message': 'x', 'description': 'x'}, 'data': {'no': request.full_url.rsplit('/', 1)[-1].split('?')[0], 'name': 'Named'}}))
    rows = review(client, csrf, '1000-1\n1000-2', type='box').json['items']
    assert len(asked) == 1 and sorted(r['bricklink'] for r in rows) == ['known', 'unchecked']
