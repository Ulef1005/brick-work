"""#1798: Storage says what was moved or archived, offers Undo there, and shows a history that can be read."""
from contextlib import closing
import json
from pathlib import Path
import re
import shutil
import subprocess
from urllib.request import HTTPCookieProcessor, Request, build_opener

from bs4 import BeautifulSoup
from jinja2 import Environment, FileSystemLoader
import pytest

from brickwork.core import admin, ledger
from brickwork.core.connect import connect
from brickwork.core.transaction import transaction
from scripts import screen_gate
from tests import rendered
from tests.test_next_steps_1782 import capture

ROOT = Path(__file__).resolve().parents[1]
STAMP = '2026-12-23T10:00:00Z'


@pytest.fixture
def db(tmp_path):
    path = tmp_path / 'brickwork.db'
    admin.ensure_collection(path)
    with closing(connect(path, require_catalogue=False)) as opened:
        yield opened


def storage(db, name):
    return ledger.storage_save(db, None, name)[0]


def lot(db, identifier, storage_id, name=None):
    with transaction(db):
        db.execute('INSERT INTO main.lot(id,name,storage_id,created_at,updated_at) VALUES(?,?,?,?,?)', (identifier, name or 'Lot ' + identifier, storage_id, STAMP, STAMP))
    return dict(entity='lot', id=identifier)


def event(db, action, old, new):
    """An event with a receipt written by hand."""
    with transaction(db):
        return admin.audit_returning_id(db, 'ledger', action, old, new)


def moved(db, source, target, **tables):
    """A move's receipt for rows that need no item in the store."""
    old = [dict(table=t, rows=[dict(r, storage_id=r.get('storage_id', source), archived_at=None) for r in rows]) for t, rows in tables.items()]
    new = [dict(table=t, rows=[dict(r, storage_id=target, archived_at=None) for r in rows]) for t, rows in tables.items()]
    return event(db, 'move', old, new)


def sentence(db, identifier):
    return next(r['sentence'] for r in ledger.storage_history(db) if r['id'] == identifier)


def line(db, identifier):
    found = ledger.storage_line(db, identifier)
    return found and found['lead'] + (found['target']['name'] + '.' if found['target'] else '')


def copies(count):
    return [dict(id=f'c{n}', item_id=999000 + n) for n in range(count)]


def test_a_move_says_what_moved_and_undo_says_where_it_is_back(db):
    drawer, shelf = storage(db, 'Drawer 12'), storage(db, 'Shelf A2')
    picked = [lot(db, 'a', drawer), lot(db, 'b', drawer)]
    identifier = ledger.move(db, shelf, picked)
    assert line(db, identifier) == '2 lots moved to Shelf A2.'
    found = ledger.storage_line(db, identifier)
    assert found['undo_available'] and found['target'] == dict(id=shelf, name='Shelf A2', live=True)
    assert sentence(db, identifier) == '2 lots moved from Drawer 12 to Shelf A2'
    ledger.undo(db, identifier)
    ledger.undo(db, identifier)                                                  # pressed again after a lost reply
    assert line(db, identifier) == 'Undone. 2 lots are back in Drawer 12.'
    assert not ledger.storage_line(db, identifier)['undo_available']
    assert next(r['group'] for r in ledger.storage_history(db) if r['id'] == identifier) == 'Undone'


def test_one_thing_is_named_in_the_history_and_counted_in_the_line(db):
    drawer = storage(db, 'Drawer 12')
    identifier = ledger.move(db, None, [lot(db, 'a', drawer, 'Grey plates')])
    assert line(db, identifier) == '1 lot moved to Not stored.'
    assert sentence(db, identifier) == 'Grey plates moved from Drawer 12 to Not stored'
    ledger.undo(db, identifier)
    assert line(db, identifier) == 'Undone. 1 lot is back in Drawer 12.'


def test_the_counts_use_the_words_of_the_move_sheet(db):
    drawer, shelf = storage(db, 'Drawer 12'), storage(db, 'Shelf A2')
    carried = [dict(id=f's{n}', item_id=1, color_id=1, kind='part', lot_id='l1') for n in range(12)]
    assert line(db, moved(db, drawer, shelf, lot=[dict(id='l1', name='Lot')], stock=carried)) == '1 lot · 12 parts moved to Shelf A2.'
    mixed = [dict(id='f', item_id=1, kind='minifigure', lot_id=None), dict(id='b', item_id=1, kind='book', lot_id=None)]
    assert line(db, moved(db, drawer, shelf, copy=copies(3), stock=mixed)) == '3 sets · 1 figure · 1 other item moved to Shelf A2.'


def test_several_storages_are_counted(db):
    drawer, box, shelf = storage(db, 'Drawer 12'), storage(db, 'Box 1'), storage(db, 'Shelf A2')
    parts = [dict(id=f's{n}', item_id=1, kind='part', lot_id=None, storage_id=box if n else drawer) for n in range(5)]
    identifier = moved(db, drawer, shelf, stock=parts)
    assert sentence(db, identifier) == '5 parts moved from 2 storages to Shelf A2'
    assert ledger.storage_sentences(db, [identifier])[identifier]['undone']['lead'] == 'Undone. 5 parts are back in 2 storages.'


def test_a_merged_row_counts_and_the_row_it_merged_into_does_not(db):
    drawer, shelf = storage(db, 'Drawer 12'), storage(db, 'Shelf A2')
    row = dict(item_id=1, kind='part', lot_id=None)
    old = [dict(table='stock', rows=[dict(row, id='a', storage_id=drawer, archived_at=None), dict(row, id='b', storage_id=shelf, archived_at=None)])]
    new = [dict(table='stock', rows=[dict(row, id='a', storage_id=drawer, archived_at=STAMP), dict(row, id='b', storage_id=shelf, archived_at=None)])]
    assert line(db, event(db, 'move', old, new)) == '1 part moved to Shelf A2.'


def test_an_item_that_is_gone_is_counted_instead_of_named(db):
    drawer, shelf = storage(db, 'Drawer 12'), storage(db, 'Shelf A2')
    assert sentence(db, moved(db, drawer, shelf, copy=copies(1))) == '1 set moved from Drawer 12 to Shelf A2'


def test_an_archive_with_and_without_contents(db):
    empty = ledger.storage_archive(db, storage(db, 'Drawer 12'))
    assert line(db, empty) == 'Drawer 12 archived.' and sentence(db, empty) == 'Drawer 12 archived'
    ledger.undo(db, empty)
    assert line(db, empty) == 'Undone. Drawer 12 is back.'
    drawer = storage(db, 'Drawer 13')
    for n in range(8):
        lot(db, str(n), drawer)
    full = ledger.storage_archive(db, drawer, move_to_unstored=True)
    assert line(db, full) == 'Drawer 13 archived. 8 lots moved to Not stored.'
    assert sentence(db, full) == 'Drawer 13 archived · 8 lots moved to Not stored'
    ledger.undo(db, full)
    assert line(db, full) == 'Undone. Drawer 13 is back with its contents.'


def test_added_renamed_and_changed(db):
    drawer, added = ledger.storage_save(db, None, 'Drawer 14')
    changed = ledger.storage_save(db, drawer, 'Drawer 14', note='Top left')[1]
    renamed = ledger.storage_save(db, drawer, 'Drawer 15')[1]
    assert [sentence(db, e) for e in (added, changed, renamed)] == ['Drawer 14 added', 'Drawer 14 changed', 'Drawer 14 renamed to Drawer 15']


def test_a_receipt_that_lacks_the_facts_gets_the_plain_sentence(db):
    drawer = storage(db, 'Drawer 12')
    bare = [dict(table='copy', rows=[dict(id='c')])]
    events = [event(db, 'move', bare, bare), event(db, 'move', None, None), event(db, 'move', {}, {}),
              moved(db, drawer, 'a storage that is gone', copy=copies(2)), event(db, 'storage', None, None), event(db, 'archive', [], [])]
    assert [sentence(db, e) for e in events] == ['Items moved'] * 4 + ['Storage changed', 'Storage archived']
    words = ledger.storage_sentences(db, events)
    assert words[events[0]]['done'] == dict(lead='Items moved.', target=None) and words[events[0]]['undone']['lead'] == 'Undone.'
    assert words[events[-1]]['done'] == dict(lead='Storage archived.', target=None)


def test_a_context_entry_is_passed_over_and_an_empty_name_is_a_missing_fact(db):
    drawer, shelf = storage(db, 'Drawer 12'), storage(db, 'Shelf A2')
    was, now = (dict(table='lot', rows=[dict(id='l', name='Lot', storage_id=place, archived_at=None)]) for place in (drawer, shelf))
    context = dict(table='context', rows=[dict(lines=1)])
    assert sentence(db, event(db, 'move', [was, context], [now, context])) == 'Lot moved from Drawer 12 to Shelf A2'
    row = lambda name: [dict(table='storage', rows=[dict(id='s', name=name, archived_at=None)])]
    assert sentence(db, event(db, 'storage', row('Drawer'), row(None))) == sentence(db, event(db, 'storage', [dict(table='storage', rows=[])], row(''))) == 'Storage changed'
    assert sentence(db, event(db, 'archive', row(''), row(''))) == 'Storage archived'


def test_a_renamed_storage_shows_its_name_and_an_archived_target_is_no_link(db):
    drawer, shelf = storage(db, 'Drawer 12'), storage(db, 'Shelf A2')
    identifier = ledger.move(db, shelf, [lot(db, 'a', drawer), lot(db, 'b', drawer)])
    ledger.storage_save(db, drawer, 'Drawer 21')
    ledger.storage_archive(db, shelf, move_to_unstored=True)
    assert sentence(db, identifier) == '2 lots moved from Drawer 21 to Shelf A2'
    assert ledger.storage_sentences(db, [identifier])[identifier]['done']['target']['live'] is False


def test_the_line_is_only_for_a_move_or_archive_and_goes_with_the_next_change(db):
    drawer, added = ledger.storage_save(db, None, 'Drawer 12')
    assert ledger.storage_line(db, added) is None and ledger.storage_line(db, 10 ** 9) is None
    identifier = ledger.move(db, None, [lot(db, 'a', drawer)])
    assert ledger.storage_line(db, identifier)
    storage(db, 'Shelf A2')
    assert ledger.storage_line(db, identifier) is None


def test_the_history_does_not_run_a_query_per_row(db):
    drawer, shelf = storage(db, 'Drawer 12'), storage(db, 'Shelf A2')

    def queries():
        seen = []
        db.set_trace_callback(seen.append)
        try:
            ledger.storage_history(db)
        finally:
            db.set_trace_callback(None)
        return len(seen)
    moved(db, drawer, shelf, copy=copies(1))
    few = queries()
    for n in range(60):
        moved(db, drawer, shelf, copy=[dict(id=f'x{n}', item_id=998000 + n)])
    assert queries() == few


def test_the_shared_history_keeps_its_fields(db):
    storage(db, 'Drawer 12')
    assert set(ledger.history(db)[0]) == {'id', 'at', 'receipt', 'receipt_count', 'undone', 'undo_available'}


def macro():
    return Environment(loader=FileSystemLoader(ROOT / 'templates'), autoescape=True).get_template('web/toni/web/bw_ledger_macros.html').module.history


def test_the_history_escapes_a_name(db):
    storage(db, '<b>x</b>')
    rows = [dict(row, when='23 Dec') for row in ledger.storage_history(db)]
    page = str(macro()(rows, 'Nothing yet.', 'Moved|Added or changed|Archived|Undone'))
    assert '&lt;b&gt;x&lt;/b&gt; added' in page and '<b>x</b>' not in page
    assert 'data-filter-options="Moved|Added or changed|Archived|Undone"' in page


def test_both_pages_draw_their_rows_with_one_macro():
    row = dict(id=7, when='23 Dec, 10:00', sentence='2 lines saved', group='Import and review', undone=False, undo_available=True)
    page = str(macro()([row, dict(row, id=8, undone=True)], 'Nothing yet.', 'A|B'))
    assert '<section class="bw-history" data-list data-filter-options="A|B"><h2>History</h2>' in page
    drawn = '<article class="bw-ledger-row" data-row data-name="2 lines saved" data-number="{}" data-filter-value="Import and review"><span class="mono">23 Dec, 10:00</span><span class="st-said">2 lines saved</span>{}</article>'
    assert ('<div data-rows>' + drawn.format(7, '<button class="st-outline" data-undo-event="7">Undo</button>')
            + drawn.format(8, '<span class="tag">Undone</span>') + '</div></section>') in page
    assert str(macro()([], 'Nothing yet.', 'A|B')) == '<section class="bw-history"><h2>History</h2><p class="bw-history-empty">Nothing yet.</p></section>'
    for name in ('bw_orders', 'bw_storage'):
        assert 'render_history(' in (ROOT / f'templates/web/toni/web/{name}.html').read_text()


@pytest.fixture(scope='module')
def script():
    if not shutil.which('node'):
        pytest.skip('node is not installed')

    def run(expression):
        code = ('globalThis.window=globalThis;globalThis.document={querySelector:()=>null};'
                f'require({json.dumps(str(ROOT / "static/web/toni/bw-storage.js"))});console.log(JSON.stringify({expression}));')
        return json.loads(subprocess.run(['node', '-e', code], capture_output=True, text=True, check=True).stdout)
    return run


@pytest.mark.parametrize('held, words', [
    ([('set', 5, 7)], '5 of 7 sets'), ([('set', 7, 7)], '7 sets'), ([('set', 1, 1)], '1 set'), ([('figure', 0, 3)], '0 of 3 figures'),
    ([('part', 5, 6), ('other', 0, 0)], '5 of 6 part lots'), ([('set', 5, 10), ('figure', 4, 4)], '9 of 14 items'), ([('set', 10, 10), ('other', 4, 4)], '14 items')])
def test_the_count_above_the_items(script, held, words):
    entries = [dict(key=k, shown=s, total=t) for k, s, t in held]
    assert script(f'BrickStorage.countLine({json.dumps(entries)})') == words


def test_the_same_name_twice(script):
    known = [dict(id='a', name='Drawer 12', code='S-0018'), dict(id='b', name='Shelf', code='S-0002')]
    ask = lambda value, rows, me='': script(f'BrickStorage.sameName({json.dumps(value)},{json.dumps(rows)},{json.dumps(me)})')
    assert ask(' drawer 12 ', known) == 'A storage called Drawer 12 exists already (S-0018). You can still save this one.'
    assert ask('Drawer 12', known, 'a') == '' and ask('Drawer 1', known) == '' and ask('  ', known) == ''
    twice = known + [dict(id='c', name='drawer 12', code='S-0019')]
    assert ask('Drawer 12', twice) == '2 storages are already called Drawer 12 (S-0018, S-0019). You can still save this one.'


def test_the_words_on_the_page():
    page = (ROOT / 'templates/web/toni/web/bw_storage.html').read_text()
    assert '<summary>Archive storage</summary>' in page and 'Delete storage' not in page
    assert 'An archived storage leaves the list. Undo brings it back, here or later in History.' in page
    assert 'Location archived' not in (ROOT / 'brickwork/web/views.py').read_text()


def test_an_owner_name_used_twice():
    if not shutil.which('node'):
        pytest.skip('node is not installed')
    code = ('globalThis.window=globalThis;globalThis.document={querySelector:()=>null,querySelectorAll:()=>[],addEventListener(){}};globalThis.addEventListener=()=>{};'
            f'require({json.dumps(str(ROOT / "static/web/toni/bw-admin.js"))});const known=[{{id:"a",name:"Alex"}}];'
            'console.log(JSON.stringify([BrickAdminSameOwner(" alex ",known,""),BrickAdminSameOwner("Alex",known,"a"),BrickAdminSameOwner("",known,""),BrickAdminSameOwner("Al",known,"")]))')
    done = subprocess.run(['node', '-e', code], capture_output=True, text=True, check=True)
    assert json.loads(done.stdout) == ['An owner called Alex exists already. You can still save this one.', '', '', '']


LONG = ('Shelf A2 – Town, City and Space, left side', 'Aufbewahrungsschrankschubladenfachnummer')      # the second is one word of 40 letters


class Browser:
    """A session on a running world that posts as the Storage page does."""

    def __init__(self, base):
        self.base, self.open = base, build_opener(HTTPCookieProcessor()).open

    def page(self, path):
        with self.open(self.base + path, timeout=30) as response:
            return BeautifulSoup(response.read(), 'html.parser')

    def post(self, action, **data):
        token = self.page('/workbench/storage').select_one('#bw-ledger')['data-csrf']
        request = Request(f'{self.base}/workbench/storage/action/{action}', data=json.dumps(dict(data, csrf_token=token)).encode(),
                          headers={'Content-Type': 'application/json', 'Origin': self.base})
        with self.open(request, timeout=30) as response:
            return json.loads(response.read())


FITS = """
for(const d of document.querySelectorAll('details.st-history'))d.open=true;
await new Promise(r=>setTimeout(r,300));
const wide=document.documentElement.scrollWidth;
if(wide>innerWidth){const out=[...document.querySelectorAll('main *')].filter(e=>e.checkVisibility()&&e.getBoundingClientRect().right>innerWidth+1).slice(0,5).map(e=>e.tagName+'.'+e.className);
  throw new Error('scrolls sideways: '+wide+' > '+innerWidth+' '+out.join(', '));}
for(const sel of ['.st-detail-h1','.st-done-words','.st-said'])for(const e of document.querySelectorAll(sel)){
  if(!e.checkVisibility())continue;
  if(getComputedStyle(e).textOverflow==='ellipsis'||e.scrollWidth>e.clientWidth+1)throw new Error('cut: '+sel+' '+e.textContent.trim().slice(0,60));}
for(const need of NEED)if(![...document.querySelectorAll(need)].some(e=>e.checkVisibility()))throw new Error('not shown: '+need);
"""

LABELS = """
const nap=ms=>new Promise(r=>setTimeout(r,ms)),ground=e=>getComputedStyle(e).backgroundColor;
const add=document.querySelector('.st-actions [data-open="st-add"]'),violet=ground(add);
document.querySelector('START').click();await nap(300);
const main=[...document.querySelectorAll('button')].find(b=>b.checkVisibility()&&b.textContent.trim()==='Choose storages');
if(!main||!main.disabled)throw new Error('no closed label button');
if(ground(add)===violet)throw new Error('Add storage is still the violet button');
[...document.querySelectorAll('[data-label-id]')].find(b=>b.closest('label').checkVisibility()).click();await nap(300);
if(main.textContent.trim()!=='Print labels · 1'||main.disabled||ground(main)!==violet)throw new Error('label button: '+main.textContent+' '+ground(main)+' '+violet);
"""


NOTES = """
const words=()=>document.querySelector('.st-count,[data-count]')?.textContent.trim();
const note=document.querySelector('#st-add-same'),name=document.querySelector('#st-add [name=name]');
name.value=' '+TAKEN.toLowerCase();name.dispatchEvent(new Event('input',{bubbles:true}));
if(!note.textContent.startsWith('A storage called '+TAKEN+' exists already (S-'))throw new Error('note: '+note.textContent);
const undo=document.querySelector('.st-done [data-undo-event]');
if(document.activeElement!==undo)throw new Error('focus: '+document.activeElement.outerHTML.slice(0,200));
const shown=[...document.querySelectorAll('[data-detail-tools] *')].map(e=>e.childElementCount?'':e.textContent.trim());
if(!shown.includes('1 set'))throw new Error('count: '+shown.filter(Boolean).join('|').slice(0,300));
"""
UNDO = """
// Undo loads the page anew, so it is pressed in a frame of this page.
const nap=ms=>new Promise(r=>setTimeout(r,ms)),frame=document.createElement('iframe');frame.width=390;frame.height=700;frame.src=location.href;document.body.append(frame);
const line=()=>frame.contentDocument?.querySelector('[data-done-words]');
for(let i=0;i<100&&!line()?.textContent.includes('moved to');i++)await nap(50);
await nap(300);frame.contentDocument.querySelector('.st-done [data-undo-event]').click();
for(let i=0;i<150&&!line()?.textContent.startsWith('Undone.');i++)await nap(50);
await nap(300);
if(!line()?.textContent.startsWith('Undone.'))throw new Error('after Undo: '+frame.contentDocument?.body?.innerText.slice(0,200));
if(frame.contentDocument.activeElement!==line())throw new Error('focus after Undo: '+frame.contentDocument.activeElement.outerHTML.slice(0,200));
"""
OWNERS = """
const field=document.querySelector('[data-owner-name=""]'),other=[...document.querySelectorAll('[data-owner-name]')].find(e=>e.dataset.ownerName);
if(!other)throw new Error('no owner in this world');
field.value=other.defaultValue.toUpperCase();field.dispatchEvent(new Event('input',{bubbles:true}));
const said=document.getElementById('same-new').textContent;
if(said!=='An owner called '+other.defaultValue+' exists already. You can still save this one.')throw new Error('owner note: '+said);
"""


@rendered.group
def test_long_names_wrap_on_a_phone_and_the_line_survives_a_reload(tmp_path):
    chrome = rendered.chrome()
    with screen_gate.world('demo') as base:
        web = Browser(base)
        first, second = (web.post('save', name=name)['url'].rsplit('/', 1)[1] for name in LONG)
        thing = next(json.loads(box['data-selection']) for row in web.page('/workbench/storage').select('.st-name')
                     for box in web.page(row['href']).select('[data-selection]') if json.loads(box['data-selection'])['entity'] == 'copy')
        web.post('move', storage_id=first, selections=[thing])
        line = web.post('move', storage_id=second, selections=[thing], **{'from': first})
        words = [' '.join(web.page(line['url']).select_one('[data-done-words]').get_text().split()) for _ in range(2)]
        assert words == [f'1 set moved to {LONG[1]}.'] * 2
        said = [' '.join(e.get_text().split()) for e in web.page('/workbench/storage').select('.st-said')]
        assert re.fullmatch(rf'[0-9]+-[0-9]+ moved from {re.escape(LONG[0])} to {re.escape(LONG[1])}', said[0]), said[0]      # one thing: its number
        target = f'/workbench/storage/{second}?done={line["event_id"]}'          # the page that holds the set, with the line
        pages = {line['url']: ['.st-done-words', '.st-done button', '.st-detail-h1'], '/workbench/storage': ['.st-said'], '/workbench/storage/' + second: ['.st-detail-h1']}
        jobs = [dict(url=base + path, width=width, theme='light', wait='#bw-ledger', out=str(tmp_path / f'{n}-{width}.png'), script=f'const NEED={json.dumps(need)};' + FITS)
                for n, (path, need) in enumerate(pages.items()) for width in (390, 320)]
        jobs.append(dict(url=base + '/workbench/storage', width=1280, theme='light', wait='#bw-ledger', out=str(tmp_path / 'labels.png'), script=LABELS.replace('START', '[data-label-select]')))
        jobs += [dict(url=base + path, width=390, theme='light', wait=wait, out=str(tmp_path / f'{name}.png'), script=script) for name, path, wait, script in (
            ('notes', target, '#bw-ledger', f'const TAKEN={json.dumps(LONG[0])};' + NOTES), ('owners', '/manage/values?group=owners', '[data-owner-name]', OWNERS), ('undo', target, '#bw-ledger', UNDO))]
        (tmp_path / 'jobs.json').write_text(json.dumps({'jobs': jobs}))
        code, output = capture(chrome, tmp_path / 'jobs.json', 150)
        assert code == 0, f'{code}: {output}'
        assert ' '.join(web.page(line['url']).select_one('[data-done-words]').get_text().split()) == f'Undone. 1 set is back in {LONG[0]}.'
        assert web.page(line['url']).select_one('.st-done button') is None
        assert web.post('undo', event_id=line['event_id'])['message'] == 'Undone'      # pressed again after a lost reply
