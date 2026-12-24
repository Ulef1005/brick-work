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

from brickwork.core import collection, list_records, models3d, planning
from brickwork.core.media import media_root
from brickwork.web import model_views
from tests import rendered
from tests.app4 import app4, client, pair, world, coll  # noqa: F401
from tests.model3d_helpers import add_model
from tests.test_model_still import _make_png
from tests.test_stock_source_filter import render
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


def _wishlist_pictures(web, query=''):
    """`{item number: HTML of its picture}` of the Wishlist; tiles and list rows are the same markup (`bc-picture`), laid out by CSS."""
    response = web.get('/planning/wishlist' + query)
    assert response.status_code == 200
    found = re.findall(r'<div class="bc-picture" data-item-no="([^"]*)">(.*?)</div>', response.get_data(as_text=True), re.S)
    assert found
    return dict(found)


def _wished_still(coll, item, tmp_path):
    coll.add_wish(item)
    model = add_model(coll.db, item, state='ready', author='Ada', tmp_path=tmp_path)
    models3d.store_still(coll.db, model['id'], _make_png())
    coll.db.commit()
    return models3d.stills(coll.db, [item])[item]


def test_the_wishlist_shows_the_still_of_a_set_without_a_picture(app4, coll, tmp_path):
    item = coll.item('sets', '1000-2')
    still = _wished_still(coll, item, tmp_path)
    web = logged_in(app4)
    for query in ('', '?list=default'):
        html = _wishlist_pictures(web, query)['1000-2']
        assert f'src="{still["url"]}"' in html
        assert f'alt="{still["credit"]}" title="{still["credit"]}"' in html and 'Ada' in still['credit']
        assert 'No image' not in html


def test_a_photo_keeps_the_still_off_the_wishlist(app4, coll, world, tmp_path):
    still = _wished_still(coll, world.keep, tmp_path)
    number = coll.db.execute('SELECT id FROM copy WHERE item_id=? AND archived_at IS NULL LIMIT 1', (world.keep,)).fetchone()[0]
    web = logged_in(app4)
    assert any(still['url'] in html for html in _wishlist_pictures(web).values())
    collection.photo(coll.db, media_root(coll.db), 'copy', number, _make_png(), 'The box')
    coll.db.commit()
    assert not any('/still.png' in html for html in _wishlist_pictures(web).values())


def test_a_catalogue_picture_wins_on_the_wishlist(app4, coll, tmp_path, monkeypatch):
    item = coll.item('sets', '1000-2')
    _wished_still(coll, item, tmp_path)
    wishes = planning.wishes
    monkeypatch.setattr(planning, 'wishes', lambda db: [dict(row, image='cat-1') if row['item_id'] == item else row for row in wishes(db)])
    html = _wishlist_pictures(logged_in(app4))['1000-2']
    assert '/still.png' not in html and 'cat-1' in html


def test_the_wishlist_reads_the_stills_once_and_only_for_sets(app4, coll, monkeypatch):
    sets = [coll.item('sets', number) for number in ('1000-1', '1000-2', '2070-1')]
    figure, part = coll.item('minifigs', 'fig-000004'), coll.item('parts', '3001')
    for item in (*sets, figure):
        coll.add_wish(item)
    coll.add_wish(part, colour=coll.colour('4'))
    calls = []

    def stills(db, item_ids):
        calls.append(set(item_ids))
        return {item: {'url': f'/models/{item}/still.png', 'credit': CREDIT} for item in item_ids}

    monkeypatch.setattr(model_views.models3d, 'stills', stills)
    pictures = _wishlist_pictures(logged_in(app4))
    assert len(calls) == 1 and calls[0] <= set(sets) and calls[0]
    assert sum('/still.png' in html for html in pictures.values()) == len(calls[0])
    assert len(pictures) > len(sets)      # the figure and the part are on the page, without a still


@rendered.group
def test_a_still_fills_the_picture_box_as_a_tile_and_as_a_list_row(tmp_path):
    """The still has no link around it, so it is measured against its box in both views. The demo has no model: its markup is put into a row."""
    markup = re.search(r'\{% elif r\.still %\}(<img [^>]*>)', (ROOT / 'templates/web/toni/web/bw_planning.html').read_text()).group(1)
    pixel = 'data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 width=%221200%22 height=%22900%22/%3E'
    markup = markup.replace('{{ r.still.url }}', pixel).replace('{{ r.still.credit }}', 'Model: Ada')
    assert '{{' not in markup
    render(tmp_path, '/planning/wishlist',
           "return (async()=>{const list=document.querySelector('[data-bp-rows]'),box=list.querySelector('[data-bp-row] .bc-picture');"
           f"box.innerHTML={json.dumps(markup)};const img=box.firstElementChild;img.loading='eager';await img.decode();"
           "for(const view of ['grid','list']){list.dataset.view=view;await new Promise(r=>setTimeout(r,200));"
           "const b=box.getBoundingClientRect(),i=img.getBoundingClientRect();"
           "if(view==='list'&&Math.round(b.width)!==56)throw new Error('list box '+b.width);"
           "if(b.width<40||Math.abs(b.width-i.width)>2.5||Math.abs(b.height-i.height)>2.5)throw new Error(view+': '+[b.width,b.height,i.width,i.height]);"
           "if(getComputedStyle(img).objectFit!=='contain')throw new Error(view+' crops');}})();")
