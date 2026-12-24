"""#1820: the build state tag in the Sets list, in the Drawers and the Ledger view.

The page sends packed records and bw-collection.js builds the tiles from them, so these tests take the records of the rendered page
and build their tiles with the real script in node, on a small stand-in for the DOM."""
from pathlib import Path
import json
import subprocess

from bs4 import BeautifulSoup
import pytest

from tests import rendered
from tests.app4 import world, coll, pair, read, app4, client  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parent.parent
WORDS = {'built': 'Built', 'in_progress': 'Build in progress', 'disassembled': 'Disassembled', 'parted_out': 'Parted out'}
SCRIPT = r"""
const fs=require('node:fs'),vm=require('node:vm');
function node(tag,text,cls){
  return {tag,cls:cls||'',own:text===undefined||text===null?'':String(text),children:[],dataset:{},style:{},
    classList:{add(){},remove(){},toggle(){}},append(...kids){this.children.push(...kids);},setAttribute(){},addEventListener(){},
    set textContent(value){this.own=String(value);this.children=[];},get textContent(){return this.own;}};
}
const words=n=>typeof n==='string'?n:n.own+n.children.map(words).join('');
const window={BrickRequest:{el:node}};
const document={querySelector:()=>null,createElement:tag=>node(tag),createElementNS:(_,tag)=>node(tag)};
vm.runInNewContext(fs.readFileSync('static/web/toni/formatting.js','utf8')+'\n'+fs.readFileSync('static/web/toni/bw-collection.js','utf8'),{window,document});
const {data,editable}=JSON.parse(process.argv[1]);
const config={bpSets:'true',type:'S',editable,imageBase:'/image/0',itemBase:'/collection/item/0'};
const rows=window.BrickCollection.decodeRecords(data);
console.log(JSON.stringify(rows.map(r=>({ids:r.ids,parts:window.BrickCollection.buildRow(r,config,false,()=>{}).children.map(n=>[n.cls,words(n)])}))));
"""


def page(client):
    response = client.get('/collection/S')
    assert response.status_code == 200
    return BeautifulSoup(response.data, 'html.parser')


def tiles(data, editable='true'):
    """The tiles the list script builds: per record its ids and its direct children as [class, text]."""
    done = subprocess.run([rendered.need_node(), '-e', SCRIPT, json.dumps({'data': data, 'editable': editable})], check=True, capture_output=True, text=True, cwd=ROOT)
    return json.loads(done.stdout)


def page_tiles(client, editable='true'):
    return tiles(json.loads(page(client).select_one('script[data-bc-records]').string), editable)


def tile_of(built, copy_id):
    (tile,) = [t for t in built if copy_id in t['ids']]
    return tile


def tags(tile):
    return [text for cls, text in tile['parts'] if cls == 'tag bp-self']


def set_state(coll, copy_id, state, completeness='incomplete'):
    """Only this copy has a build state; every other copy has none."""
    coll.sql('UPDATE copy SET build_state=NULL')
    coll.sql('UPDATE copy SET build_state=?, completeness=? WHERE id=?', (state, completeness, copy_id))


@pytest.mark.parametrize('state', list(WORDS))
def test_a_copy_with_a_build_state_shows_its_word_in_its_own_tile_only(coll, world, client, state):
    set_state(coll, world.copy_a, state)
    built = page_tiles(client)
    own = tile_of(built, world.copy_a)
    assert [t for t in tags(own) if t != 'Sealed'] == [WORDS[state]]
    others = [t for t in built if t is not own]
    assert not [t for tile in others for t in tags(tile) if t in WORDS.values()]


def test_a_copy_with_no_build_state_shows_no_tag_and_not_set_is_nowhere(coll, world, client):
    set_state(coll, world.copy_a, None)
    built = page_tiles(client)
    assert built and not [t for tile in built for t in tags(tile) if t in WORDS.values()]
    assert 'Not set' not in json.dumps(built)
    assert 'Not set' not in page(client).select_one('[data-bp-sets]').get_text()


def test_a_sealed_copy_shows_sealed_and_no_other_state_tag(coll, world, client):
    set_state(coll, world.copy_a, 'built', completeness='sealed')
    shown = tags(tile_of(page_tiles(client), world.copy_a))
    assert 'Sealed' in shown and not set(shown) & set(WORDS.values())


def test_each_copy_of_a_set_has_its_own_tag_before_its_bar():
    bar = [5, 1, 10, 0, 0, None]
    row = {'0': 'S', '1': 'number-1'}
    fields = ['type', 'number', 'status', 'build_state', 'bars', 'ids']
    row.update({'2': ['sealed', 'incomplete', '', 'incomplete'], '3': ['sealed', 'in_progress', '', 'disassembled'], '4': [bar, bar, bar, None], '5': ['a', 'b', 'c', 'd']})
    (tile,) = tiles({'fields': fields, 'rows': [row]})
    parts = [(cls, text if cls.startswith('tag') else '') for cls, text in tile['parts'] if cls == 'bar' or cls.startswith('tag')]
    assert parts == [('tag bp-self', 'Sealed'), ('tag bp-self', 'Build in progress'), ('bar', ''), ('bar', ''),
                     ('tag bp-self', 'Disassembled'), ('tag dash bp-self', '#4 No part list')]


def test_a_record_without_build_states_shows_no_tag():
    (tile,) = tiles({'fields': ['type', 'number', 'status', 'ids'], 'rows': [{'0': 'S', '1': 'number-1', '2': ['incomplete'], '3': ['a']}]})
    assert tags(tile) == []


def test_the_ledger_view_shows_the_same_tiles_so_its_rows_carry_the_tag(coll, world, client):
    """Ledger is the list view of the one rows container: the switch only changes `data-view`, the tile nodes and their tags stay."""
    set_state(coll, world.copy_a, 'built')
    soup = page(client)
    assert {b.get_text() for b in soup.select('[data-bp-sets] [data-bc-view=list]')} == {'Ledger'}
    assert len(soup.select('[data-bc-main] [data-bc-rows]')) == 1
    assert 'Built' in tags(tile_of(page_tiles(client), world.copy_a))
    js = (ROOT / 'static/web/toni/bw-collection.js').read_text()
    assert "container.dataset.view=b.dataset[prefix+'View'];update();" in js
    assert "if(config.bpSets==='true'&&r.entity!=='wish')return buildSetTile(r,config,selecting,changed);" in js


def test_a_read_only_tile_shows_the_tag_as_well(coll, world, client):
    """A viewer's page has `editable` off: the tile loses its selection box and keeps the tag."""
    set_state(coll, world.copy_a, 'built')
    own = tile_of(page_tiles(client, editable='false'), world.copy_a)
    assert 'Built' in tags(own)
    assert not [cls for cls, _ in own['parts'] if 'bc-selection' in cls]
