"""#1820: the build state tag in the Sets list, in the Drawers and the Ledger view.

The page sends packed records and bw-collection.js builds the tiles from them, so these tests take the records of the rendered page
and build their tiles with the real script in node, on a small stand-in for the DOM."""
from pathlib import Path
import json
import subprocess
import uuid

from bs4 import BeautifulSoup
import pytest

from brickwork.core import listing
from scripts import screen_gate
from tests import rendered
from tests.app4 import world, coll, pair, read, app4, client  # noqa: F401  (fixtures)
from tests.test_tap_area_1787 import HELPERS, run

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


def state_tags(tile):
    """The build state tags of a tile, with or without the number of the copy before the word ('#1 Built')."""
    return [t for t in tags(tile) if t.split(' ', 1)[-1] in WORDS.values() or t in WORDS.values()]


@pytest.mark.parametrize('state', list(WORDS))
def test_a_copy_with_a_build_state_shows_its_word_in_its_own_tile_only(coll, world, client, state):
    set_state(coll, world.copy_a, state)
    built = page_tiles(client)
    own = tile_of(built, world.copy_a)
    assert [t for t in tags(own) if t != 'Sealed'] == ['#1 ' + WORDS[state]]
    others = [t for t in built if t is not own]
    assert not [t for tile in others for t in state_tags(tile)]


def test_a_copy_with_no_build_state_shows_no_tag_and_not_set_is_nowhere(coll, world, client):
    set_state(coll, world.copy_a, None)
    built = page_tiles(client)
    assert built and not [t for tile in built for t in state_tags(tile)]
    assert 'Not set' not in json.dumps(built)
    soup = page(client)
    soup.select_one('[data-bc-panel]').extract()                # the filter panel offers Not set as a choice; the list itself never says it
    soup.select_one('#bc-bulk-edit').extract()                  # #1957: so does the Edit sheet of the selected copies
    assert 'Not set' not in soup.select_one('[data-bp-sets]').get_text()


def test_a_sealed_copy_shows_sealed_and_no_other_state_tag(coll, world, client):
    set_state(coll, world.copy_a, 'built', completeness='sealed')
    own = tile_of(page_tiles(client), world.copy_a)
    assert 'Sealed' in tags(own) and not state_tags(own)


def test_each_copy_of_a_set_has_its_own_tag_below_its_bar():
    bar = [5, 1, 10, 0, 0, None]
    row = {'0': 'S', '1': 'number-1'}
    fields = ['type', 'number', 'status', 'build_state', 'bars', 'ids']
    row.update({'2': ['sealed', 'incomplete', '', 'incomplete'], '3': ['sealed', 'in_progress', '', 'disassembled'], '4': [bar, bar, bar, None], '5': ['a', 'b', 'c', 'd']})
    (tile,) = tiles({'fields': fields, 'rows': [row]})
    parts = [(cls, text if cls.startswith('tag') else '') for cls, text in tile['parts'] if cls == 'bar' or cls.startswith('tag')]
    assert parts == [('tag bp-self', 'Sealed'), ('bar', ''), ('tag bp-self', '#2 Build in progress'), ('bar', ''),
                     ('tag dash bp-self', '#4 No part list'), ('tag bp-self', '#4 Disassembled')]


def test_a_record_without_build_states_shows_no_tag():
    (tile,) = tiles({'fields': ['type', 'number', 'status', 'ids'], 'rows': [{'0': 'S', '1': 'number-1', '2': ['incomplete'], '3': ['a']}]})
    assert tags(tile) == []


def test_the_ledger_view_shows_the_same_tiles_so_its_rows_carry_the_tag(coll, world, client):
    """Ledger is the list view of the one rows container: the switch only changes `data-view`, the tile nodes and their tags stay."""
    set_state(coll, world.copy_a, 'built')
    soup = page(client)
    assert {b.get_text() for b in soup.select('[data-bp-sets] [data-bc-view=list]')} == {'Ledger'}
    assert len(soup.select('[data-bc-main] [data-bc-rows]')) == 1
    assert '#1 Built' in tags(tile_of(page_tiles(client), world.copy_a))
    js = (ROOT / 'static/web/toni/bw-collection.js').read_text()
    assert "container.dataset.view=b.dataset[prefix+'View'];update();" in js
    assert "if(config.bpSets==='true'&&r.entity!=='wish')return buildSetTile(r,config,selecting,changed);" in js


def test_a_read_only_tile_shows_the_tag_as_well(coll, world, client):
    """A viewer's page has `editable` off: the tile loses its selection box and keeps the tag."""
    set_state(coll, world.copy_a, 'built')
    own = tile_of(page_tiles(client, editable='false'), world.copy_a)
    assert '#1 Built' in tags(own)
    assert not [cls for cls, _ in own['parts'] if 'bc-selection' in cls]


CHOICES = [('backlog', 'Backlog'), ('built', 'Built'), ('in_progress', 'In progress'), ('disassembled', 'Disassembled'),
           ('parted_out', 'Parted out'), ('not_set', 'Not set')]
LIST_SCRIPT = SCRIPT.split('const {data,editable}')[0] + r"""
const {data,filters,sort,direction}=JSON.parse(process.argv[1]);
const rows=window.BrickCollection.decodeRecords(data);
console.log(JSON.stringify(window.BrickCollection.filterRows(rows,'',filters,sort,direction).map(r=>r.ids)));
"""


def listed(data, filters=None, sort='number', direction='asc'):
    """The ids of each row the list script keeps, in its order: the page sends every record and the script filters and sorts them."""
    given = json.dumps({'data': data, 'filters': filters or {}, 'sort': sort, 'direction': direction})
    done = subprocess.run([rendered.need_node(), '-e', LIST_SCRIPT, given], check=True, capture_output=True, text=True, cwd=ROOT)
    return json.loads(done.stdout)


def rows_of(states):
    """One set per entry of `states` (the build states of its copies), as plain rows and as the page's packed records."""
    rows = [{'type': 'S', 'number': f'{n}-1', 'build_state': held, 'ids': [n]} for n, held in enumerate(states, 1)]
    fields = ['type', 'number', 'build_state', 'ids']
    return rows, {'fields': fields, 'rows': [{str(i): r[f] for i, f in enumerate(fields)} for r in rows]}


# These pages need `coll` and `world`: with no set in the collection the Sets page has no list and so no filter panel.
def test_the_filter_panel_has_the_build_state_group(coll, world, client):
    panel = page(client).select_one('[data-bc-panel]')
    (group,) = [g for g in panel.select('.bc-filter-group') if g.h4 and g.h4.get_text() == 'Build state']
    assert [(b['data-value'], b.get_text()) for b in group.select('button[data-bc-pick="build_state"]')] == CHOICES
    assert len(group.select('button')) == len(CHOICES)
    assert group.p.get_text() == 'Backlog: sealed or disassembled, so not built.'
    assert group.find_previous_sibling(class_='bc-filter-group').h4.get_text() == 'Missing parts'


def test_the_build_state_buttons_drive_a_select_that_words_the_chip(coll, world, client):
    """The script sets the select named by data-bc-pick and builds the chip from its label's first text and the chosen option."""
    (select,) = page(client).select('[data-bc-panel] select[data-bc-filter="build_state"]')
    assert str(select.parent.contents[0]).strip() == 'Build state'
    assert [(o['value'], o.get_text()) for o in select.select('option')] == [('', 'All'), *CHOICES]


def test_only_the_sets_page_sorts_by_build_state(coll, world, client):
    soup = page(client)
    assert [o.get_text() for o in soup.select('select[data-bc-sort] option[value="build_state"]')] == ['Build state']
    parts = client.get('/collection/P')
    assert parts.status_code == 200
    assert not BeautifulSoup(parts.data, 'html.parser').select('select[data-bc-sort] option[value="build_state"]')


@pytest.mark.parametrize('state,completeness,kept', [('disassembled', 'incomplete', True), ('built', 'sealed', True),
                                                     ('built', 'incomplete', False), (None, 'incomplete', False)])
def test_the_backlog_filter_keeps_sealed_and_disassembled_copies_only(coll, world, client, state, completeness, kept):
    coll.sql("UPDATE copy SET completeness='incomplete'")
    set_state(coll, world.copy_a, state, completeness)
    response = client.get('/collection/S?build_state=backlog')
    assert response.status_code == 200
    data = json.loads(BeautifulSoup(response.data, 'html.parser').select_one('script[data-bc-records]').string)
    found = listed(data, {'build_state': 'backlog'})
    assert len(found) == (1 if kept else 0)
    assert all(world.copy_a in ids for ids in found)


STATES = [[''], ['parted_out'], ['built'], ['in_progress'], ['disassembled'], ['sealed'], ['built', 'sealed'], ['', 'in_progress']]


@pytest.mark.parametrize('value', [value for value, _ in CHOICES])
def test_the_script_filters_build_states_as_the_server_does(value):
    rows, data = rows_of(STATES)
    expected = [r['ids'] for r in listing.filter_rows(rows, filters={'build_state': value})]
    assert expected and listed(data, {'build_state': value}) == expected


@pytest.mark.parametrize('direction', ['asc', 'desc'])
def test_the_script_sorts_build_states_as_the_server_does(direction):
    rows, data = rows_of(STATES)
    expected = [r['ids'] for r in listing.filter_rows(rows, sort='build_state', direction=direction)]
    assert listed(data, sort='build_state', direction=direction) == expected


OPEN_BOX = 'Open the box first: change completeness.'
def in_database(client, work):
    """`work(db)` in one transaction on the collection the client's app uses."""
    from brickwork.core.transaction import transaction
    from brickwork.web.admin_ops import open_collection
    with client.application.app_context(), open_collection() as db, transaction(db):
        return work(db)


def some_copies(client, world, count):
    """`count` copies that are not sealed and have no build state, world.copy_a first; what the fixture lacks is cloned from it."""
    def work(db):
        ids = [r[0] for r in db.execute('SELECT id FROM main.copy WHERE archived_at IS NULL ORDER BY id<>?, id', (world.copy_a,))][:count]
        columns = [r[1] for r in db.execute('PRAGMA main.table_info(copy)') if r[1] != 'id']
        names = ','.join(f'"{c}"' for c in columns)
        while len(ids) < count:
            ids.append(uuid.uuid4().hex)
            db.execute(f'INSERT INTO main.copy(id,{names}) SELECT ?,{names} FROM main.copy WHERE id=?', (ids[-1], world.copy_a))
        db.execute("UPDATE main.copy SET build_state=NULL, completeness='incomplete' WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(ids),))
        return ids
    return in_database(client, work)


def states(client, ids):
    held = in_database(client, lambda db: {r[0]: r[1] for r in db.execute('SELECT id,build_state FROM main.copy')})
    return [held[i] for i in ids]


def events(client):
    return in_database(client, lambda db: db.execute('SELECT count(*) FROM main.event').fetchone()[0])


def set_name(client, copy_id):
    return in_database(client, lambda db: db.execute('SELECT i.name FROM main.copy c JOIN main.item i ON i.id=c.item_id WHERE c.id=?', (copy_id,)).fetchone()[0]) or 'Set'


def post(client, action, **data):
    page(client)                                                # gives the session its token
    with client.session_transaction() as session:
        token = session['bw_add_csrf']
    return client.post('/collection/save/' + action, json=dict(data, csrf_token=token))


def bulk_save(client, ids, value):
    response = post(client, 'build-state', ids=ids, value=value)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def test_the_edit_sheet_offers_build_state_with_four_values(coll, world, client):
    field = page(client).select_one('#bc-bulk-edit [data-bc-bulk-field="build_state"]')
    assert field.select_one('label.bc-sw span').get_text() == 'Build state'
    choices = field.select('select[data-bc-bulk-value] option:not([data-placeholder])')
    assert [(o['value'], o.get_text()) for o in choices] == [('', 'Not set'), ('built', 'Built'), ('in_progress', 'In progress'), ('disassembled', 'Disassembled')]
    assert 'Parted out' not in field.get_text()
    parts = BeautifulSoup(client.get('/collection/P').data, 'html.parser')
    assert [f['data-bc-bulk-field'] for f in parts.select('#bc-bulk-edit [data-bc-bulk-field]')] == ['storage_id', 'condition', 'lot_id', 'tags', 'place_id']


def test_a_preview_with_a_sealed_copy_is_refused_and_writes_nothing(coll, world, client):
    """The sheet counts nothing itself: it shows the server's reason."""
    ids = some_copies(client, world, 2)
    coll.sql("UPDATE copy SET completeness='sealed' WHERE id=?", (ids[1],))
    before = events(client)
    response = post(client, 'bulk-edit', entity='copy', ids=ids, changes={'build_state': 'built'}, preview=True)
    assert response.status_code == 400 and response.get_json()['message'] == 'This copy is sealed'
    assert events(client) == before and states(client, ids) == [None, None]


def test_a_viewer_is_not_offered_the_change_and_cannot_post_it(coll, world, client, monkeypatch):
    """The page of a viewer has no Select mode, no selection bar and none of its dialogs."""
    ids = some_copies(client, world, 1)
    switch = 'button[data-bc-select][role="switch"]'
    soup = page(client)
    assert soup.select_one('#bw-collection')['data-editable'] == 'true' and soup.select(switch)
    bulk = '[data-bc-selection-bar], #bc-bulk-edit, #bc-delete-selection, #bc-bulk-more'
    assert len(soup.select(bulk)) == 4
    monkeypatch.setattr('brickwork.web.views.bw_collection_editable', lambda: False)
    soup = page(client)
    editable = soup.select_one('#bw-collection').get('data-editable', '')
    assert editable != 'true' and not soup.select(switch)
    assert not soup.select(bulk)
    assert post(client, 'build-state', ids=ids, value='built').status_code == 403
    for preview in (True, False):
        assert post(client, 'bulk-edit', entity='copy', ids=ids, changes={'build_state': 'built'}, preview=preview).status_code == 403
    assert states(client, ids) == [None]


def test_a_bulk_change_is_one_event_and_one_undo_restores_every_state(coll, world, client):
    ids = some_copies(client, world, 2)
    coll.sql("UPDATE copy SET build_state='disassembled' WHERE id=?", (ids[1],))
    before = events(client)
    result = bulk_save(client, ids, 'built')
    assert result['message'] == '2 copies set to Built.'
    assert events(client) == before + 1 and states(client, ids) == ['built', 'built']
    undone = post(client, 'undo', event_id=result['event_id'])
    assert undone.status_code == 200 and undone.get_json()['message'] == 'Undone'
    assert states(client, ids) == [None, 'disassembled']


def test_one_copy_is_said_in_the_singular_and_not_set_clears_it(coll, world, client):
    ids = some_copies(client, world, 1)
    assert bulk_save(client, ids, 'in_progress')['message'] == '1 copy set to In progress.'
    assert bulk_save(client, ids, '')['message'] == '1 copy has no build state.'
    assert states(client, ids) == [None]


def test_a_sealed_copy_among_the_ticked_ones_is_skipped_with_its_reason(coll, world, client):
    ids = some_copies(client, world, 3)
    coll.sql("UPDATE copy SET completeness='sealed' WHERE id=?", (ids[1],))
    result = bulk_save(client, ids, 'built')
    assert result['message'].split('\n') == ['2 copies set to Built.', '1 skipped.', f'{set_name(client, ids[1])}: sealed. {OPEN_BOX}']
    assert result['event_id'] and states(client, ids) == ['built', None, 'built']


@pytest.mark.parametrize('count,words', [(1, '1 copy is sealed.'), (2, 'All 2 copies are sealed.')])
def test_only_sealed_copies_change_nothing_and_leave_no_undo(coll, world, client, count, words):
    ids = some_copies(client, world, count)
    for copy_id in ids:
        coll.sql("UPDATE copy SET completeness='sealed' WHERE id=?", (copy_id,))
    before = events(client)
    result = bulk_save(client, ids, 'built')
    assert result['message'].split('\n') == ['Nothing was changed.', f'{words} {OPEN_BOX}']
    assert result['event_id'] is None and events(client) == before


def test_a_parted_out_copy_with_lent_parts_is_not_changed(coll, world, client, monkeypatch):
    """The lending itself comes with a later step, so its open lending is stood in for here."""
    from brickwork.core import build_state
    ids = some_copies(client, world, 2)
    coll.sql("UPDATE copy SET build_state='parted_out' WHERE id=?", (ids[0],))
    monkeypatch.setattr(build_state.lending, 'copy_has_open_lendings', lambda db, copy_id: copy_id == ids[0])
    result = bulk_save(client, ids, 'built')
    assert result['message'].split('\n') == ['1 copy set to Built.', '1 skipped.', f'{set_name(client, ids[0])}: {build_state.LENT}']
    assert states(client, ids) == ['parted_out', 'built']


@pytest.mark.parametrize('value', ['parted_out', 'sealed', False])
def test_a_value_that_is_not_offered_is_refused(coll, world, client, value):
    ids = some_copies(client, world, 1)
    response = post(client, 'build-state', ids=ids, value=value)
    assert response.status_code == 400 and response.get_json()['message']
    assert states(client, ids) == [None]


@pytest.mark.parametrize('data', [{'value': 'built'}, {'ids': [], 'value': 'built'}, {'ids': 'all', 'value': 'built'}, {'ids': None, 'value': 'built'}, 'no value'])
def test_a_request_without_copies_or_without_a_value_changes_nothing(coll, world, client, data):
    ids = some_copies(client, world, 1)
    coll.sql("UPDATE copy SET build_state='built' WHERE id=?", (ids[0],))
    before = events(client)
    response = post(client, 'build-state', **({'ids': ids} if data == 'no value' else data))
    assert response.status_code == 400 and response.get_json()['message']
    assert events(client) == before and states(client, ids) == ['built']


def set_page(client, copy_id, state):
    """The page of the set of `copy_id`, with every copy of that set in `state`, so it does not matter which one the page opens on."""
    def work(db):
        item_id = db.execute('SELECT item_id FROM main.copy WHERE id=?', (copy_id,)).fetchone()[0]
        db.execute("UPDATE main.copy SET build_state=?, completeness='incomplete' WHERE item_id=?", (state, item_id))
        return item_id
    response = client.get(f'/collection/item/{in_database(client, work)}')
    assert response.status_code == 200
    return BeautifulSoup(response.data, 'html.parser')


def state_controls(soup):
    """The controls of a page that can change a build state: by their words, or by an attribute that names the field or the action."""
    def names_it(control):
        values = ' '.join(' '.join(v) if isinstance(v, list) else str(v) for v in control.attrs.values())
        return 'build_state' in values or 'build-state' in values or 'Build state' in values or 'Build state' in control.get_text(' ', strip=True)
    return [c for c in soup.select('button, select, input, textarea') if not c.has_attr('disabled') and names_it(c)]


def without_the_state_sheet(soup):
    """The page less the closed Build state sheet: the smallest element with all its choices and their Save button."""
    choices = 'input[type="radio"][name="build_state"][data-word]'
    found = soup.select(choices)
    if found:
        sheet = next(box for box in found[0].parents if len(box.select(choices)) == len(found)
                     and any(b.get_text(strip=True).endswith('Save') for b in box.select('button')))
        sheet.extract()
    return soup


def test_a_parted_out_copy_with_nothing_lent_can_change_its_state(coll, world, client):
    """The button, the sheet and the select are there, as the docs say, and the copy can be changed again."""
    assert len(state_controls(without_the_state_sheet(set_page(client, world.copy_a, 'built')))) > 1
    soup = set_page(client, world.copy_a, 'parted_out')
    assert 'Parted out' in soup.get_text()
    controls = state_controls(soup)
    assert [c for c in controls if c.name == 'button' and 'Parted out' in c.get_text()]
    field = soup.select_one('#bc-edit select[data-bc-build-field]')
    assert field in controls
    assert [o.get_text(strip=True) for o in field.select('option[selected]')] == ['Parted out']


def test_the_copy_chooser_names_the_state_of_each_copy_once_one_has_a_state(coll, world, client):
    """Frames 179, 180 and 183: nothing in the chooser while no copy has a state, then "Not set" beside the copy that has one."""
    first, second = coll.add_copy('1000-1'), coll.add_copy('1000-1')
    coll.sql("UPDATE copy SET completeness='incomplete'")                    # a sealed copy has a state of its own
    url = f'/collection/item/{coll.item("sets", "1000-1")}?copy={first}'

    def words():
        soup = BeautifulSoup(client.get(url).data, 'html.parser')
        row = soup.select_one('.bc-hero-status [data-bc-build-state]')
        assert row.find_next_sibling(attrs={'data-bc-copy-switches': True})      # its own row above the switches
        return {a['href'].split('copy=')[1]: a.small.get_text() if a.small else None for a in soup.select('.bc-copy-seg a')}
    assert set(words().values()) == {None}
    coll.sql("UPDATE copy SET build_state='built' WHERE id=?", (first,))
    assert words()[first] == 'Built' and words()[second] == 'Not set'


def test_a_viewer_sees_the_tag_and_has_no_control_on_the_set_page(coll, world, client, monkeypatch):
    assert state_controls(set_page(client, world.copy_a, 'built'))
    monkeypatch.setattr('brickwork.web.views.bw_collection_editable', lambda: False)
    assert state_controls(set_page(client, world.copy_a, 'built')) == []
    editable = page(client).select_one('#bw-collection').get('data-editable', '')
    assert editable != 'true'
    assert '#1 Built' in tags(tile_of(page_tiles(client, editable=editable), world.copy_a))


@pytest.mark.parametrize('stored', ['built', 'parted_out'])
def test_a_sealed_copy_is_sealed_everywhere_whatever_it_stores(coll, world, client, stored):
    """The button, the sheet and the edit sheet say the same: sealed, with nothing chosen."""
    set_page(client, world.copy_a, stored)
    coll.sql("UPDATE copy SET completeness='sealed'")
    item_id = in_database(client, lambda db: db.execute('SELECT item_id FROM main.copy WHERE id=?', (world.copy_a,)).fetchone()[0])
    soup = BeautifulSoup(client.get(f'/collection/item/{item_id}').data, 'html.parser')
    assert soup.select_one('[data-bc-build-open]').get_text() == 'Sealed'
    assert soup.select_one('#bc-build-state fieldset').has_attr('disabled') and not soup.select('#bc-build-state input[checked]')
    field = soup.select_one('#bc-edit [data-bc-build-field]')
    assert field.has_attr('disabled') and [o['value'] for o in field.select('option[selected]')] == ['']
    assert soup.select_one('#bc-edit-form')['data-build-state'] == ''


# The set page in a frame, so that the reload after a save does not end the script that watches it.
FRAME = HELPERS + """
const frame=document.createElement('iframe');frame.style.cssText='position:fixed;inset:0;width:100%;height:100%;z-index:99999;background:#fff';
const inside=what=>frame.contentDocument?.querySelector(what);
const until=async(find,what)=>{for(let i=0;i<200;i++){const found=find();if(found)return found;await nap(50);}check(false,what,frame.contentDocument?.body?.innerText.slice(0,300));};
const loaded=new Promise(r=>frame.addEventListener('load',r,{once:true}));
frame.src=location.href;document.body.append(frame);await loaded;
"""
PRESS = FRAME + """
const button=await until(()=>inside('[data-bc-build-open]'),'no Build state button');
const before=button.textContent;button.click();
const sheet=inside('#bc-build-state');check(sheet.open,'the sheet does not open',before);
const pick=value=>sheet.querySelector(`input[value="${value}"]`).click();
pick('in_progress');
const view=frame.contentWindow,real=view.fetch;
view.fetch=async(...sent)=>{pick('disassembled');return real.apply(view,sent);};      // another choice while the save runs
const again=new Promise(r=>frame.addEventListener('load',r,{once:true}));
sheet.querySelector('button[type=submit]').click();
await Promise.race([again,nap(10000)]);
await until(()=>inside('[data-bc-build-open]')?.textContent==='In progress','the page does not show the saved state');
await until(()=>frame.contentDocument.body.innerText.includes('is set to In progress.'),'the message does not name the saved state');
"""


@rendered.group
@pytest.mark.parametrize('width', [390, 1440])
def test_the_real_buttons_save_a_state_and_the_message_names_what_was_saved(tmp_path, width):
    with screen_gate.world('demo') as base:
        run(rendered.chrome(), tmp_path, base + '/collection/item/set/7286-1?copy=c9743b0c-d28d-5727-85d1-f8cddde6f83f', width, '[data-bc-build-open]', PRESS)


OPEN_BOX_AND_SET = FRAME + """
(await until(()=>inside('[data-bc-build-open]'),'no Build state button')).click();
inside('#bc-build-state [data-bw-open=bc-edit]').click();
const edit=await until(()=>inside('#bc-edit[open]'),'the edit sheet does not open'),field=edit.querySelector('[data-bc-build-field]');
const choose=value=>edit.querySelector(`[name=completeness][value="${value}"]`).click();
check(field.disabled,'a sealed copy offers a build state',field.value);
choose('incomplete');check(!field.disabled,'the build state stays off after the box is opened',field.value);
choose('sealed');check(field.disabled,'sealed again leaves the build state on',field.value);
choose('incomplete');field.value='in_progress';
const again=new Promise(r=>frame.addEventListener('load',r,{once:true}));
inside('button[type=submit][form=bc-edit-form],#bc-edit-form button[type=submit]').click();
await Promise.race([again,nap(10000)]);
await until(()=>inside('[data-bc-build-open]')?.textContent==='In progress','one Save does not open the box and set the state');
"""

BULK = FRAME + """
const tick=async()=>{const box=await until(()=>[...frame.contentDocument.querySelectorAll('[data-bc-selected]')].find(b=>b.closest('[data-bc-rows]>*')?.textContent.includes('SET_NUMBER')),'the set is not in the list');box.click();};
(await until(()=>inside('[data-bc-select]'),'no Select mode')).click();await tick();
inside('[data-bc-edit-open]').click();
const sheet=await until(()=>inside('#bc-bulk-edit[open]'),'the Edit sheet does not open'),field=sheet.querySelector('[data-bc-bulk-field="build_state"]');
field.querySelector('[data-bc-bulk-on]').click();
const value=field.querySelector('[data-bc-bulk-value]');value.value='disassembled';value.dispatchEvent(new Event('change',{bubbles:true}));
const again=new Promise(r=>frame.addEventListener('load',r,{once:true}));
sheet.querySelector('[data-bc-bulk-save]').click();
await Promise.race([again,nap(10000)]);
await until(()=>frame.contentDocument.body.innerText.includes('1 copy changed. Build state: Disassembled.'),'the page does not name what was saved');
await until(()=>[...frame.contentDocument.querySelectorAll('[data-bc-rows]>*')].find(t=>t.textContent.includes('SET_NUMBER'))?.textContent.includes('Disassembled'),'the tile has no tag');
""".replace('SET_NUMBER', '21325-1')


@rendered.group
@pytest.mark.parametrize('path, wait, script', [
    ('/collection/item/set/10294-1', '[data-bc-build-open]', OPEN_BOX_AND_SET),
    ('/collection/sets', '[data-bc-select]', BULK)], ids=['open the box and set', 'bulk'])
def test_the_edit_sheet_and_the_bulk_bar_save_a_state_with_their_real_buttons(tmp_path, path, wait, script):
    with screen_gate.world('demo') as base:
        run(rendered.chrome(), tmp_path, base + path, 1440, wait, script)
