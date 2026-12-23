"""Tests for the 3D model still shown where a set has no other picture (`model_views.attach_stills` and the `picture` macro)."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import uuid

from flask import Flask
from jinja2 import FileSystemLoader
from markupsafe import Markup
import pytest

from brickwork.core import collection, list_records, models3d
from brickwork.core.media import media_root
from brickwork.web import model_views
from tests.app4 import app4, client, pair, world, coll  # noqa: F401
from tests.model3d_helpers import add_model
from tests.test_model_still import _make_png
from tests.web_fixtures import logged_in

ROOT = Path(__file__).resolve().parents[1]
CREDIT = 'Model: Ada · LDraw Official Model Repository · parts: LDraw.org'


def _app():
    app = Flask(__name__, static_folder=str(ROOT / 'static'), static_url_path='/static')
    app.jinja_loader = FileSystemLoader(str(ROOT / 'templates'))
    app.add_url_rule('/image/<image_id>', endpoint='web.bw_image', view_func=lambda image_id: '')
    app.jinja_env.globals.update(
        toni_icon=lambda name: Markup(f'<svg data-icon="{name}"></svg>'),
        toni_nowrap_tail=lambda text: text,
        toni_part_name=lambda text: text,
        bw_picture_attrs=lambda image, sizes: Markup(f'src="/image/{image}"'),
    )
    return app


def _render(rows):
    app = _app()
    source = (
        "{% from 'web/toni/brickwork/collection_modules.html' import picture %}"
        '{% for row in rows %}{{ picture(row) }}{% endfor %}'
    )
    with app.test_request_context('/collection/sets'):
        return app.jinja_env.from_string(source).render(rows=rows)


def _row(item_id, **extra):
    return {'item_id': item_id, 'item_type': 'S', 'image': None, 'name': f'Set {item_id}', 'item_no': f'{item_id}-1', 'number_text': f'{item_id}-1', **extra}


@pytest.fixture()
def counting(monkeypatch):
    calls = []

    def stills(db, item_ids):
        calls.append(list(item_ids))
        return {i: {'url': f'/models/{i * 10}/still.png', 'credit': CREDIT} for i in item_ids if i != 999}

    monkeypatch.setattr(model_views.models3d, 'stills', stills)
    monkeypatch.setattr(model_views, '_items_with_own_photo', lambda db, item_ids: set())
    return calls


def test_bare_set_shows_the_still_with_credit(counting):
    rows = model_views.attach_stills(None, [_row(5)])
    html = _render(rows)
    assert 'src="/models/50/still.png"' in html
    assert f'alt="{CREDIT}"' in html
    assert f'title="{CREDIT}"' in html
    assert 'bc-no-image' not in html
    assert 'data-bw-lightbox' not in html


def test_detail_dict_gets_the_still(counting):
    detail = model_views.attach_stills(None, [_row(7)])[0]
    assert detail['still']['url'] == '/models/70/still.png'


def test_catalogue_picture_wins_over_the_still(counting):
    rows = model_views.attach_stills(None, [_row(5, image='cat-1')])
    html = _render(rows)
    assert '/image/cat-1' in html
    assert '/still.png' not in html
    assert counting == []


def test_own_photo_wins_over_the_still(counting):
    rows = model_views.attach_stills(None, [_row(6, image='photo-9')])
    html = _render(rows)
    assert '/image/photo-9' in html
    assert '/still.png' not in html


def test_set_without_a_still_says_no_image(counting):
    rows = model_views.attach_stills(None, [_row(999)])
    html = _render(rows)
    assert 'No image' in html
    assert 'bc-no-image' in html
    assert '/still.png' not in html


def test_one_stills_query_for_a_page_of_sets(counting):
    rows = [_row(1), _row(2), _row(3, image='cat-3'), _row(4)]
    model_views.attach_stills(None, rows)
    assert len(counting) == 1
    assert sorted(counting[0]) == [1, 2, 4]


def test_page_without_set_rows_queries_at_most_once(counting):
    rows = [_row(1, item_type='P'), _row(2, item_type='M')]
    model_views.attach_stills(None, rows)
    assert len(counting) <= 1
    assert all('still' not in row for row in rows)


def _page_records(web):
    """The Sets page's `data-bc-records` payload, decoded."""
    response = web.get('/collection/sets')
    assert response.status_code == 200
    payload = re.search(r'<script[^>]*\bdata-bc-records\b[^>]*>(.*?)</script>', response.get_data(as_text=True), re.S)
    assert payload
    return list_records.decode(json.loads(payload.group(1))['rows'])


def test_sets_page_records_carry_the_still_until_the_set_has_a_picture(app4, coll, world, tmp_path, monkeypatch):
    coll.prop(world.keep, 'subtheme', 'Lion Knights')   # the set-row setup of the list records test in test_collection_lists_ui.py
    model = add_model(coll.db, world.keep, state='ready', author='Ada', tmp_path=tmp_path)
    models3d.store_still(coll.db, model['id'], _make_png())
    coll.db.commit()
    expected = models3d.stills(coll.db, [world.keep])[world.keep]
    web = logged_in(app4)

    row = next(r for r in _page_records(web) if r['item_id'] == world.keep)
    assert not row['image']
    assert row['still'] == {'url': expected['url'], 'credit': expected['credit']}

    # The same row with a picture (catalogue or own photo, both arrive as `image`): the stored still is not sent.
    attach = model_views.attach_stills

    def attach_then_picture(db, rows):
        attach(db, rows)
        for found in rows:
            if found.get('item_id') == world.keep:
                found['image'] = 'cat-1'
        return rows

    monkeypatch.setattr(model_views, 'attach_stills', attach_then_picture)
    row = next(r for r in _page_records(web) if r['item_id'] == world.keep)
    assert row['image'] == 'cat-1'
    assert row['still'] is None


def test_an_own_photo_of_a_copy_keeps_the_still_away(app4, coll, world, tmp_path):
    model = add_model(coll.db, world.keep, state='ready', author='Ada', tmp_path=tmp_path)
    models3d.store_still(coll.db, model['id'], _make_png())
    coll.db.commit()
    web = logged_in(app4)

    def record():
        return next(r for r in _page_records(web) if r['item_id'] == world.keep)

    assert not record()['image']
    assert record()['still']

    copy_id = coll.db.execute('SELECT id FROM copy WHERE item_id = ? AND archived_at IS NULL LIMIT 1', (world.keep,)).fetchone()[0]
    collection.photo(coll.db, media_root(coll.db), 'copy', copy_id, _make_png(), 'The box')
    coll.db.commit()
    assert not record()['image']      # an own photo is not the row's `image`
    assert record()['still'] is None
    # The set page's detail row keeps the still: its template prefers the shown copy's photos.
    detail = model_views.attach_stills(coll.db, [collection.detail(coll.db, world.keep)], skip_photographed=False)[0]
    assert detail['still']

    coll.sql('UPDATE photo SET archived_at = ? WHERE item_id = ?', ('2099-01-01T00:00:00.000000Z', world.keep))
    assert record()['still']


def _two_live_copies(coll, item_id):
    """Two live copy ids of the set; the second is cloned from the first when the world has only one."""
    query = 'SELECT id FROM copy WHERE item_id = ? AND archived_at IS NULL ORDER BY id'
    ids = [r[0] for r in coll.db.execute(query, (item_id,)).fetchall()]
    if len(ids) < 2:
        cursor = coll.db.execute('SELECT * FROM copy WHERE id = ?', (ids[0],))
        values = dict(zip([c[0] for c in cursor.description], cursor.fetchone()))
        values['id'] = uuid.uuid4().hex
        columns = ', '.join(values)
        marks = ', '.join('?' for _ in values)
        coll.db.execute(f'INSERT INTO copy ({columns}) VALUES ({marks})', tuple(values.values()))
        coll.db.commit()
        ids.append(values['id'])
    return ids[0], ids[1]


def test_a_photo_of_one_copy_does_not_take_the_still_from_another_copys_page(app4, coll, world, tmp_path, monkeypatch):
    model = add_model(coll.db, world.keep, state='ready', author='Ada', tmp_path=tmp_path)
    models3d.store_still(coll.db, model['id'], _make_png())
    coll.db.commit()
    copy_a, copy_b = _two_live_copies(coll, world.keep)
    collection.photo(coll.db, media_root(coll.db), 'copy', copy_a, _make_png(), 'The box')
    coll.db.commit()
    web = logged_in(app4)

    assert next(r for r in _page_records(web) if r['item_id'] == world.keep)['still'] is None

    attach = model_views.attach_stills
    seen = []

    def attach_and_keep(db, rows, **kwargs):
        attach(db, rows, **kwargs)
        seen.extend(rows)
        return rows

    monkeypatch.setattr(model_views, 'attach_stills', attach_and_keep)
    assert web.get(f'/collection/item/{world.keep}?copy={copy_b}').status_code == 200
    assert [row['item_id'] for row in seen] == [world.keep]
    assert seen[0]['still']


def test_a_photo_of_an_archived_copy_does_not_keep_the_still_away(app4, coll, world, tmp_path):
    model = add_model(coll.db, world.keep, state='ready', author='Ada', tmp_path=tmp_path)
    models3d.store_still(coll.db, model['id'], _make_png())
    coll.db.commit()
    copy_a, _ = _two_live_copies(coll, world.keep)
    collection.photo(coll.db, media_root(coll.db), 'copy', copy_a, _make_png(), 'The box')
    coll.db.commit()
    web = logged_in(app4)

    def record():
        return next(r for r in _page_records(web) if r['item_id'] == world.keep)

    assert record()['still'] is None
    coll.sql('UPDATE copy SET archived_at = ? WHERE id = ?', ('2099-01-01T00:00:00.000000Z', copy_a))
    assert record()['still']


def _set_record(**extra):
    return {'item_type': 'S', 'item_no': '1000-1', 'name': 'Castle', 'item_id': 1, 'quantity': 1, 'ids': ['c1'], **extra}


def test_a_record_with_a_picture_drops_the_still():
    still = {'url': '/models/1/still.png', 'credit': CREDIT}
    data = json.loads(str(list_records.payload([_set_record(still=still), _set_record(image='cat-1', still=still), _set_record(still=None)])))
    assert [r['still'] for r in list_records.decode(data['rows'])] == [still, None, None]


# Runs the page's own script against a minimal fake DOM and prints the images of each Sets tile.
TILE_SCRIPT = r'''
const fs=require('fs'),vm=require('vm');
const node=tag=>({tag,children:[],dataset:{},style:{},attributes:{},classList:{add(){},toggle(){}},
  append(...n){this.children.push(...n);},setAttribute(k,v){this.attributes[k]=String(v);},addEventListener(){}});
const sandbox={window:{BrickFormatting:{nowrapTail:x=>x,resultCount:()=>'',partName:x=>x}},
  document:{createElement:node,createElementNS:(_,tag)=>node(tag),querySelector:()=>null},URLSearchParams};
for(const file of process.argv.slice(1))vm.runInNewContext(fs.readFileSync(file,'utf8'),sandbox);
const api=sandbox.window.BrickCollection;
const config={bpSets:'true',editable:'false',itemBase:'/item/0',imageBase:'/image/0'};
const images=n=>typeof n!=='object'?[]:[...(n.tag==='img'?[{src:n.src,alt:n.alt,title:n.title,loading:n.loading}]:[]),...n.children.flatMap(images)];
const records=api.decodeRecords(JSON.parse(fs.readFileSync(0,'utf8')));
console.log(JSON.stringify(records.map(r=>images(api.buildRow(r,config,false,()=>{})))));
'''


@pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')
def test_sets_tile_draws_the_still_and_a_picture_wins():
    still = {'url': '/models/1/still.png?v=2', 'credit': CREDIT}
    rows = [_set_record(still=still), _set_record(image='cat-1', still=still), _set_record()]
    data = json.loads(str(list_records.payload(rows)))
    # The browser's own rule too: a picture wins even if a record carried both.
    data['rows'][1][str(list_records.FIELDS.index('still'))] = still
    scripts = [str(ROOT / 'static/web/toni' / name) for name in ('widths.js', 'bw-request.js', 'bw-collection.js')]
    out = subprocess.run(['node', '-e', TILE_SCRIPT, *scripts],
                         input=json.dumps(data), capture_output=True, text=True, check=True).stdout
    bare, pictured, neither = json.loads(out)
    assert bare == [{'src': still['url'], 'alt': CREDIT, 'title': CREDIT, 'loading': 'lazy'}]
    assert [i['src'] for i in pictured] == ['/image/cat-1?w=320']
    assert pictured[0]['alt'] == 'Castle'
    assert neither == []
