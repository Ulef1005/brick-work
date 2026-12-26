"""#1824: "Parted out" in the state sheet and the edit sheet, the question it opens, the locked sheet and the messages after it.

The markup is rendered by the app; node then runs the real bw-collection.js on that markup, on a small stand-in for the DOM, and presses the buttons.
The node tests check the addresses, bodies and CSRF token the buttons send; the tests of the save route check what the server does with them."""
from pathlib import Path
import json
import subprocess
import uuid

from bs4 import BeautifulSoup
from bs4.element import Tag
import pytest

from brickwork.core import build_state, checker, collection, endcard, ledger, lending
from brickwork.web import formatting
from tests import rendered
from tests import test_lend_and_return_1823 as shared  # the donors, borrowers and lendings of the core tests
from tests.app4 import world, coll, pair, read, app4, client  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parent.parent
MODULES = 'web/toni/brickwork/collection_modules.html'
KEEP = 'The copy stays in your collection. 169 parts become available for other builds; the 3 damaged ones do not.'
DISSOLVE = 'All 172 parts present and the minifigure move to loose stock, damaged ones marked. The copy leaves your collection.'
REASON = '12 parts of this copy are lent. Return them or mark them as not coming back, then change the build state.'
DONOR = 'Copy 1 is now a donor. 169 parts are available.'
DISSOLVED = 'Fishing Cutter, Copy 1 is dissolved. 172 parts and 1 minifigure moved to loose stock.'

SCRIPT = r"""
const fs=require('node:fs'),vm=require('node:vm');
const {tree,steps,search,stored,path}=JSON.parse(fs.readFileSync(0,'utf8'));
let focused=null;const sent=[],how=[],went=[];
const kebab=k=>'data-'+k.replace(/[A-Z]/g,c=>'-'+c.toLowerCase());
class El{
  constructor([tag,attrs,kids],parent){
    this.tag=tag;this.attrs={...attrs};this.parent=parent;this.handlers={};this.open=false;this.style={};
    this.kids=kids.map(k=>typeof k==='string'?k:new El(k,this));
    this.classList={add(){},remove(){},toggle(){}};
    this.disabled='disabled' in attrs;this.hidden='hidden' in attrs;this.reset_();
    this.dataset=new Proxy(this.attrs,{get:(a,k)=>a[kebab(k)],set:(a,k,v)=>{a[kebab(k)]=String(v);return true;},deleteProperty:(a,k)=>delete a[kebab(k)]});
  }
  reset_(){
    this.checked='checked' in this.attrs;
    if(this.tag==='select'){const options=this.querySelectorAll('option');this.value=(options.find(o=>'selected' in o.attrs)||options[0])?.attrs.value??'';}
    else this.value=this.tag==='textarea'?this.textContent:this.attrs.value??(this.checked?'on':'');
  }
  get id(){return this.attrs.id||'';}
  get name(){return this.attrs.name;}
  get type(){return this.attrs.type;}
  get textContent(){return this.kids.map(k=>typeof k==='string'?k:k.textContent).join('');}
  set textContent(v){this.kids=[String(v)];}
  all(){return this.kids.filter(k=>typeof k!=='string').flatMap(k=>[k,...k.all()]);}
  one(part){
    const tokens=[...part.matchAll(/#([\w-]+)|\.([\w-]+)|\[([\w-]+)(?:=["']?([^"'\]]*)["']?)?\]|(:checked)|^([\w-]+)/g)];
    if(tokens.map(t=>t[0]).join('')!==part)throw new Error('selector not supported: '+part);
    return tokens.every(([,id,cls,attr,value,checked,tag])=>id?this.id===id:cls?(this.attrs.class||'').split(' ').includes(cls):attr?attr in this.attrs&&(value===undefined||this.attrs[attr]===value):checked?this.checked:this.tag===tag);
  }
  matches(selector){
    return selector.split(',').some(way=>{
      const parts=way.trim().split(/\s+(?![^\[]*\])/);if(!this.one(parts.pop()))return false;
      let at=this.parent;
      while(parts.length){while(at&&!at.one(parts.at(-1)))at=at.parent;if(!at)return false;parts.pop();at=at.parent;}
      return true;
    });
  }
  querySelectorAll(s){return this.all().filter(n=>n.matches(s));}
  querySelector(s){return this.querySelectorAll(s)[0]||null;}
  closest(s){for(let n=this;n;n=n.parent)if(n.matches(s))return n;return null;}
  getAttribute(k){return this.attrs[k]??null;}
  setAttribute(k,v){this.attrs[k]=String(v);}
  removeAttribute(k){delete this.attrs[k];}
  hasAttribute(k){return k in this.attrs;}
  getBoundingClientRect(){return {};}
  remove(){if(this.parent)this.parent.kids=this.parent.kids.filter(k=>k!==this);this.parent=null;}
  append(...nodes){nodes.forEach(n=>{if(typeof n!=='string'){n.remove();n.parent=this;}this.kids.push(n);});}
  replaceChildren(...nodes){this.kids=[];this.append(...nodes);}
  after(node){node.remove();this.parent.kids.splice(this.parent.kids.indexOf(this)+1,0,node);node.parent=this.parent;}
  addEventListener(type,fn){(this.handlers[type]||=[]).push(fn);}
  fire(type,bubbles=true){
    const event={type,target:this,defaultPrevented:false,preventDefault(){this.defaultPrevented=true;}};
    for(let n=this;n;n=bubbles?n.parent:null)(n.handlers[type]||[]).forEach(fn=>fn(event));
    return event;
  }
  focus(){focused=this;}
  showModal(){this.open=true;focused=this.querySelector('[autofocus]');}
  close(){if(this.open){this.open=false;this.fire('close',false);}}
  reset(){this.querySelectorAll('input,select,textarea').forEach(n=>n.reset_());}
  click(){
    if(this.disabled)return;
    const event=this.fire('click');if(event.defaultPrevented)return;
    const form=this.attrs.form?top.querySelector('#'+this.attrs.form):this.closest('form');
    if(this.tag==='button'&&(this.type||'submit')==='submit')form?.fire('submit');
    else if(this.tag==='button'&&this.type==='reset')form?.reset();
    else if(this.tag==='input'&&this.type==='radio'){this.closest('form').querySelectorAll('[name='+this.name+']').forEach(n=>n.checked=n===this);this.fire('change');}
    else if(this.tag==='a')went.push(this.attrs.href);
  }
}
class FormData_{
  constructor(form){this.rows=form.querySelectorAll('input,select,textarea').filter(n=>n.name&&!n.disabled&&(!['radio','checkbox'].includes(n.type)||n.checked)).map(n=>[n.name,n.value]);}
  [Symbol.iterator](){return this.rows[Symbol.iterator]();}
}
const top=new El(['body',{},[tree]],null);
const kept=new Map(Object.entries(stored)),sessionStorage={getItem:k=>kept.has(k)?kept.get(k):null,setItem:(k,v)=>kept.set(k,String(v)),removeItem:k=>kept.delete(k)};
const location={pathname:path,search,hash:'',reload(){went.push('reload');},set href(v){went.push(v);}};
let answer=async()=>({event_id:'event-9',message:'Saved',url:'/collection/item/elsewhere'});
const window={BrickWidths:{},addEventListener(){},BrickRequest:{el:()=>null,say:e=>e.message,cause:e=>e.message,send:async(url,data,options)=>{sent.push([url,JSON.parse(JSON.stringify(data))]);how.push([options?.csrf,options?.task]);return answer();}}};
const document={querySelector:s=>top.querySelector(s),querySelectorAll:s=>top.querySelectorAll(s),getElementById:id=>top.querySelector('#'+id),createElement:tag=>new El([tag,{},[]],null),addEventListener(){},readyState:'complete'};
vm.runInNewContext(fs.readFileSync('static/web/toni/formatting.js','utf8')+'\n'+fs.readFileSync('static/web/toni/bw-collection.js','utf8')+'\n;'+fs.readFileSync('static/web/toni/bw-donor.js','utf8'),{window,document,location,sessionStorage,URLSearchParams,FormData:FormData_,setTimeout});
const $=s=>{const found=top.querySelector(s);if(!found)throw new Error('not on the page: '+s);return found;};
const settle=async()=>{for(let i=0;i<5;i++)await new Promise(r=>setImmediate(r));};
const press=async s=>{$(s).click();await settle();};
const receipt=()=>JSON.parse(sessionStorage.getItem('bw-collection-receipt'));
const go='[data-bc-part-out-go]',choose=value=>press('#bc-part-out [value='+value+']');
(async()=>{
  const out={};
  await eval('(async()=>{'+steps+'})()');
  console.log(JSON.stringify({...out,sent,how,went,stored:Object.fromEntries(kept)}));
})().catch(e=>{console.error(e);process.exit(1);});
"""


def tree(node):
    attrs = {k: ' '.join(v) if isinstance(v, list) else v for k, v in node.attrs.items()}
    return [node.name, attrs, [tree(c) if isinstance(c, Tag) else str(c) for c in node.children]]


def play(root, steps, stored=None, search='', path='/collection/item/7'):
    """Load the script on `root` (the #bw-collection element) at `path` and run `steps`, JavaScript that fills `out`."""
    given = json.dumps({'tree': tree(root), 'steps': steps, 'stored': stored or {}, 'search': search, 'path': path})
    done = subprocess.run([rendered.need_node(), '-e', SCRIPT], input=given, capture_output=True, text=True, cwd=ROOT)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def copy_row(**progress):
    counts = dict(dict(known=True, total=174, found=172, missing_pieces=2, damaged_pieces=3, to_check=0, lent=0), **progress)
    # The core sends `available`: here what is present, checked, not damaged and not lent.
    left_out = sum(counts[k] for k in ('missing_pieces', 'damaged_pieces', 'to_check', 'lent'))
    available = max(counts['total'] - left_out, 0) if counts['known'] else 0
    return dict(item_no='99102-1', name='Fishing Cutter', figure_progress=dict(present=1, total=1), progress=counts, available=available)


def set_copy(**values):
    return dict(dict(id='copy-1', label='Set 1', completeness='incomplete', build_state='built', lent=0), **values)


def macro(client, name, *args):
    with client.application.test_request_context('/collection/S'):       # url_for needs a request
        module = client.application.jinja_env.get_template(MODULES).make_module({'can_edit': True})
        return str(getattr(module, name)(*args))


def screen(client, s=None, row=None):
    """The sheets of one copy on a page root, without the rest of the set page."""
    s, row = s or set_copy(), row or copy_row()
    sheets = macro(client, 'feedback') + macro(client, 'build_state_button', s, row['progress']['lent']) + macro(client, 'build_state_sheet', s, row)
    if s['build_state'] != 'parted_out':
        sheets += macro(client, 'part_out_sheet', s, row)
    html = f'<div id="bw-collection" data-save-url="/collection/save/ACTION" data-csrf="t" data-back-url="/collection/sets">{sheets}</div>'
    return BeautifulSoup(html, 'html.parser').div


def part_out(mode, copy_id='copy-1'):
    """What the question sends for a choice: the address and the body."""
    return ['/collection/save/part-out', {'copy_id': copy_id, 'mode': mode}]


UNDO = ['/collection/save/undo', {'event_id': 'event-9'}]


def routed(client, url):
    """The endpoint and the action a POST to this address reaches."""
    endpoint, args = client.application.url_map.bind('localhost').match(url, method='POST')
    return endpoint, args['action']


def words(node):
    return ' '.join(node.get_text().split())


def lines(client, row):
    sheet = BeautifulSoup(macro(client, 'part_out_sheet', set_copy(), row), 'html.parser')
    return [words(small) for small in sheet.select('small')]


# ---------- the words ----------

def test_the_question_starts_with_keep_as_donor_and_never_says_save(client):
    sheet = screen(client).select_one('#bc-part-out')
    assert words(sheet.h2) == 'Part out Copy 1?' and words(sheet.select_one('.bc-sheet-sub')) == '99102-1 · Fishing Cutter'
    assert [(i['value'], i.has_attr('checked')) for i in sheet.select('input[name=part_out]')] == [('keep', True), ('dissolve', False)]
    assert [words(b) for b in sheet.select('.bc-sheet-footer button')] == ['Cancel', 'Keep as donor']
    assert 'You can undo either choice.' in words(sheet) and 'Save' not in words(sheet)


def test_the_question_names_the_numbers_of_the_copy(client):
    assert lines(client, copy_row()) == [KEEP, DISSOLVE]


def test_the_question_names_the_parts_never_checked(client):
    assert lines(client, copy_row(found=160, to_check=12)) == [
        'The copy stays in your collection. 157 parts become available for other builds. 12 more were never checked and count once you check them.',
        '172 parts and the minifigure move to loose stock, damaged ones marked. 12 of them were never checked. The copy leaves your collection.']


@pytest.mark.parametrize('counts', [dict(known=False), dict(found=0, to_check=174)])
def test_a_copy_without_any_check_has_its_own_words(client, counts):
    assert lines(client, copy_row(missing_pieces=0, damaged_pieces=0, **counts)) == [
        'The copy stays in your collection. Its parts become available for other builds once you check it.',
        'This copy was never checked. All its parts and the minifigure move to loose stock. The copy leaves your collection.']


@pytest.mark.parametrize('spares,said', [(1, '1 spare part was never checked and stays with the copy.'), (2, '2 spare parts were never checked and stay with the copy.')])
@pytest.mark.parametrize('counts', [dict(), dict(found=160, to_check=12), dict(known=False)], ids=['checked', 'partly checked', 'never checked'])
def test_the_question_names_the_spare_parts_that_stay_behind(client, counts, spares, said):
    keep, dissolve = lines(client, copy_row(unchecked_spares=spares, **counts))
    assert dissolve.endswith(f' {said} The copy leaves your collection.') and 'spare' not in keep


def test_the_state_sheet_offers_parted_out_with_its_line(client):
    last = screen(client).select('#bc-build-state label')[-1]
    assert (last.input['value'], last.b.get_text(), last.small.get_text()) == ('parted_out', 'Parted out', 'Its parts may go into other builds')


def test_the_locked_sheet_has_the_other_states_off_the_reason_and_show_lent_parts(client):
    sheet = screen(client, set_copy(build_state='parted_out', lent=12), copy_row(found=160, lent=12)).select_one('#bc-build-state')
    assert {i['value']: i.has_attr('disabled') for i in sheet.select('input[name=build_state]')} == {
        '': True, 'built': True, 'in_progress': True, 'disassembled': True, 'parted_out': False}
    assert [i['value'] for i in sheet.select('input[checked]')] == ['parted_out']
    assert REASON in words(sheet)
    link = sheet.select_one('.bc-sheet-footer [data-bc-show-lent]')
    assert words(link) == 'Show lent parts' and link['href'] == '#bc-donor'
    assert not sheet.select('button[type=submit]')


def test_the_locked_edit_field_has_the_other_states_off_and_the_reason(client):
    field = BeautifulSoup(macro(client, 'build_state_field', set_copy(build_state='parted_out', lent=12), copy_row(lent=12)), 'html.parser')
    assert [o['value'] for o in field.select('option') if not o.has_attr('disabled')] == ['parted_out']
    assert REASON in words(field) and field.select_one('[data-bc-show-lent]')


# ---------- the sentence under the switches and the heading above the bar ----------

NEEDS = 'Complete needs Set is checked and nothing missing.'
NEEDS_LENT = 'Complete needs Set is checked and nothing missing or lent.'


def switch_rule(client, lent, missing, damaged, checked=True):
    """The sentence under the switches of a copy with these counts."""
    flags = [dict(kind='status', name='Set is checked')] if checked else []
    row = dict(copy_row(lent=lent, missing_pieces=missing, damaged_pieces=damaged, missing=missing + damaged), selected=set_copy(entity='copy', flags=flags))
    return BeautifulSoup(macro(client, 'copy_switches', row), 'html.parser').select_one('[data-bc-pl-rule]').get_text()


@pytest.mark.parametrize('lent,missing,damaged,text', [
    (1, 0, 0, f'Stays Incomplete while 1 part is lent. {NEEDS_LENT}'),
    (12, 0, 0, f'Stays Incomplete while 12 parts are lent. {NEEDS_LENT}'),
    (12, 2, 3, 'Stays Incomplete while 12 parts are lent, 2 missing and 3 damaged. Complete needs Set is checked and nothing missing or lent.'),
    (12, 2, 0, f'Stays Incomplete while 12 parts are lent, 2 missing. {NEEDS_LENT}'),
    (12, 0, 3, f'Stays Incomplete while 12 parts are lent, 3 damaged. {NEEDS_LENT}'),
    (1, 1, 1, f'Stays Incomplete while 1 part is lent, 1 missing and 1 damaged. {NEEDS_LENT}'),
    (0, 1, 0, f'Stays Incomplete while 1 part is missing. {NEEDS}'),
    (0, 2, 3, f'Stays Incomplete while 2 parts are missing and 3 damaged. {NEEDS}'),
    (0, 0, 1, f'Stays Incomplete while 1 part is damaged. {NEEDS}'),
    (0, 0, 0, NEEDS)])
def test_the_sentence_under_the_switches_names_the_lent_parts_first(client, lent, missing, damaged, text):
    assert switch_rule(client, lent, missing, damaged) == text


def test_the_sentence_of_a_copy_that_is_not_checked_has_only_the_rule(client):
    assert switch_rule(client, 12, 2, 3, checked=False) == NEEDS_LENT
    assert switch_rule(client, 0, 2, 3, checked=False) == NEEDS


@pytest.mark.parametrize('lent,missing,damaged,text', [
    (12, 2, 3, '12 parts lent · 2 missing · 3 damaged'), (1, 0, 0, '1 part lent'), (12, 0, 0, '12 parts lent'),
    (12, 1, 0, '12 parts lent · 1 missing'), (12, 0, 3, '12 parts lent · 3 damaged'),
    (0, 2, 3, '2 parts missing · 3 damaged'), (0, 1, 0, '1 part missing'), (0, 0, 1, '1 part damaged'), (0, 0, 0, '0 parts missing')])
def test_the_heading_above_the_bar_names_the_lent_parts_first(client, lent, missing, damaged, text):
    assert macro(client, 'gap_heading', copy_row(lent=lent, missing_pieces=missing, damaged_pieces=damaged)['progress']) == text


# ---------- the real page ----------

def set_page(client, coll, world):
    coll.sql("UPDATE copy SET build_state=NULL, completeness='incomplete' WHERE id=?", (world.copy_a,))
    response = client.get(f'/collection/item/{world.keep}?copy={world.copy_a}')
    assert response.status_code == 200
    return BeautifulSoup(response.data, 'html.parser')


def stored_state(coll, copy_id):
    return coll.db.execute('SELECT build_state FROM copy WHERE id=?', (copy_id,)).fetchone()[0]


def test_the_set_page_carries_the_question_and_its_stylesheet(coll, world, client):
    soup = set_page(client, coll, world)
    assert soup.select_one('#bw-collection #bc-part-out')['data-copy'] == world.copy_a
    assert len([l for l in soup.select('link[rel=stylesheet]') if 'bw-parting-out.css' in l['href']]) == 1
    message, = soup.select('[data-bc-message]')
    note = message.find_parent(attrs={'data-bc-note': True})
    assert note['class'] == ['s-note', 's-top', 'd-note'] and (message['role'], message['aria-live']) == ('status', 'polite') and note.has_attr('hidden')
    assert note.select_one('[data-bc-undo]').has_attr('hidden') and note.select_one('[data-bc-loose]').has_attr('hidden')
    css = (ROOT / 'static/web/toni/bw-parting-out.css').read_text()
    assert 'overflow-wrap: anywhere' in css.split('.d-message', 1)[1].split('}')[0]


def test_the_addresses_the_question_posts_to_are_routes_of_the_app(client):
    copy_id = str(uuid.uuid4())
    seen = play(screen(client, set_copy(id=copy_id)), OPEN + "await press(go);await press('[data-bc-undo]');")
    assert seen['sent'] == [part_out('keep', copy_id), UNDO]
    assert seen['how'] == [['t', 'once'], ['t', 'add-undo']]
    assert [routed(client, url) for url, _ in seen['sent']] == [('web.bw_collection_write', 'part-out'), ('web.bw_collection_write', 'undo')]


# ---------- the buttons ----------

OPEN = "await press('[data-bc-build-open]');await press('#bc-build-state [value=parted_out]');await press('#bc-build-state .bc-sheet-footer .primary');"


def test_saving_parted_out_opens_the_question_and_saves_nothing(client):
    seen = play(screen(client), OPEN + "out.open=[$('#bc-build-state').open,$('#bc-part-out').open];out.focus=focused.id;")
    assert seen['open'] == [False, True] and seen['focus'] == 'bc-part-out-title'
    assert seen['sent'] == [] and seen['went'] == []


def test_the_button_names_the_choice(client):
    seen = play(screen(client), OPEN + "out.names=[$(go).textContent];await choose('dissolve');out.names.push($(go).textContent);await choose('keep');out.names.push($(go).textContent);")
    assert seen['names'] == ['Keep as donor', 'Dissolve copy', 'Keep as donor'] and seen['sent'] == []


def test_keep_as_donor_posts_keep_and_says_so_on_the_same_page(client):
    root = screen(client)
    seen = play(root, OPEN + "await press(go);out.message=$('[data-bc-message]').textContent;", search='?copy=copy-1')
    assert seen['sent'] == [part_out('keep')] and seen['went'] == ['reload']
    assert seen['message'] == DONOR
    after = play(root, "out.message=$('[data-bc-message]').textContent;out.undo=$('[data-bc-undo]').hidden;await press('[data-bc-undo]');", stored=seen['stored'], search='?copy=copy-1')
    assert after['message'] == DONOR and after['undo'] is False
    assert after['sent'] == [UNDO]


def test_dissolve_copy_posts_dissolve_and_goes_to_the_sets_list_with_the_message(client):
    seen = play(screen(client), OPEN + "await choose('dissolve');await press(go);out.receipt=receipt();")
    assert seen['sent'] == [part_out('dissolve')] and seen['went'] == ['/collection/sets']
    assert seen['receipt']['message'] == DISSOLVED and seen['receipt']['screen'] == '/collection/sets'
    assert seen['receipt']['event_id'] == 'event-9' and 'undo_url' not in seen['receipt']


def dissolve_with(client, **counts):
    """The message after "Dissolve copy" on the page of `copy_row()`, when the server answers with these counts."""
    body = dict(event_id='event-9', message='Parted out', **counts)
    seen = play(screen(client), f"answer=async()=>({json.dumps(body)});" + OPEN + "await choose('dissolve');await press(go);out.receipt=receipt();")
    return seen['receipt']['message']


@pytest.mark.parametrize('counts,text', [
    (dict(moved=169, damaged=3, figures=1), '172 parts and 1 minifigure'),
    # The page was drawn with 172 parts and 1 minifigure; the copy changed in another tab since.
    (dict(moved=3, damaged=1, figures=1), '4 parts and 1 minifigure'), (dict(moved=1, damaged=0, figures=0), '1 part'),
    (dict(moved=0, damaged=1, figures=2), '1 part and 2 minifigures'), (dict(moved=0, damaged=0, figures=1), '1 minifigure'),
    (dict(moved=5, damaged=0, figures=0), '5 parts'),
    (dict(moved=3, damaged=1), '172 parts and 1 minifigure'),     # no `figures` in the answer: the page's sentence
    ({}, '172 parts and 1 minifigure')])                          # an answer without counts: the page's sentence
def test_the_message_after_dissolve_counts_what_the_server_moved(client, counts, text):
    assert dissolve_with(client, **counts) == f'Fishing Cutter, Copy 1 is dissolved. {text} moved to loose stock.'


class Rows(list):
    def fetchall(self):
        return self


def test_a_dissolve_counts_the_whole_minifigures_it_moves(monkeypatch):
    figures = Rows([dict(id=1, quantity=1, missing=0), dict(id=2, quantity=3, missing=1)])

    class Db:
        def execute(self, sql, params=()):
            return figures if 'FROM main.copy_figure ' in sql else Rows()

    monkeypatch.setattr(lending, '_figures_to_loose', lambda *args: None)
    assert lending._dissolve(Db(), None, dict(id='copy-1', storage_id=None), 'now')['figures'] == 3


def test_saving_dissolve_answers_with_the_usable_and_damaged_parts_moved(coll, client):
    copy_id = shared.make_whole(coll)
    coll.sql('UPDATE copy_part SET missing=quantity,damaged=0,checked=1 WHERE copy_id=? AND retired_at IS NULL', (copy_id,))
    coll.sql('UPDATE copy_part SET quantity=4,missing=0,damaged=1 WHERE id=?', (shared.line_id(coll, copy_id, shared.PLATE),))

    body = saved(save(client, 'part-out', copy_id=copy_id, mode='dissolve'))

    assert (body['moved'], body['damaged']) == (3, 1)


@pytest.mark.parametrize('checked,parts', [(1, 5), (0, 3)], ids=['checked spare', 'unchecked spare'])
def test_the_dissolve_sentence_counts_the_spares_the_dissolve_moves(coll, client, checked, parts):
    copy_id = shared.make_whole(coll)
    coll.sql('UPDATE copy_part SET missing=quantity,damaged=0,checked=1 WHERE copy_id=? AND retired_at IS NULL', (copy_id,))
    coll.sql('UPDATE copy_part SET quantity=3,missing=0,damaged=1 WHERE id=?', (shared.line_id(coll, copy_id, shared.PLATE),))
    coll.sql('UPDATE copy_part SET is_spare=1,quantity=2,missing=0,damaged=0,checked=? WHERE id=?', (checked, shared.line_id(coll, copy_id, shared.BRICK)))
    item_id = coll.db.execute('SELECT item_id FROM copy WHERE id=?', (copy_id,)).fetchone()[0]
    soup = BeautifulSoup(client.get(f'/collection/item/{item_id}?copy={copy_id}').data, 'html.parser')
    assert soup.select_one('#bc-part-out')['data-dissolve-message'].endswith(f' is dissolved. {parts} parts moved to loose stock.')

    body = saved(save(client, 'part-out', copy_id=copy_id, mode='dissolve'))

    assert body['moved'] + body['damaged'] == parts


@pytest.mark.parametrize('checked', [1, 0], ids=['checked', 'never checked'])
def test_the_question_promises_exactly_what_a_dissolve_moves_with_spares_and_minifigures(coll, client, checked):
    copy_id = shared.make_whole(coll)
    plate, white = coll.item('parts', shared.PLATE[0]), coll.colour(shared.PLATE[1])
    figure = shared.add_figure(coll, copy_id, shared.local_item(coll, 'minifigure', 'M', 'syn001'), quantity=3, missing=1)
    shared.add_line(coll, copy_id, plate, white, 6, figure=figure, checked=checked)       # goes with its minifigures and is not counted
    shared.add_line(coll, copy_id, plate, white, 4, spare=1, checked=1)
    shared.add_line(coll, copy_id, coll.item('parts', shared.BRICK[0]), coll.colour(shared.BRICK[1]), 5, spare=1, checked=0)      # stays behind
    coll.sql('UPDATE copy_part SET checked=? WHERE copy_id=? AND is_spare=0 AND retired_at IS NULL', (checked, copy_id))
    item_id = coll.db.execute('SELECT item_id FROM copy WHERE id=?', (copy_id,)).fetchone()[0]
    sheet = BeautifulSoup(client.get(f'/collection/item/{item_id}?copy={copy_id}').data, 'html.parser').select_one('#bc-part-out')

    body = saved(save(client, 'part-out', copy_id=copy_id, mode='dissolve'))

    parts, figures = body['moved'] + body['damaged'], body['figures']
    assert (parts, figures) == (178, 2)                                                   # 174 of the set and the 4 checked spares
    assert f' is dissolved. {parts} parts and {figures} minifigures moved to loose stock.' in sheet['data-dissolve-message']
    said = words(sheet)
    assert '5 spare parts were never checked and stay with the copy.' in said             # #1908
    assert coll.db.execute('SELECT sum(quantity) FROM copy_part WHERE copy_id=? AND is_spare=1 AND checked=0 AND retired_at IS NULL', (copy_id,)).fetchone()[0] == 5
    if checked:
        assert f'{parts} parts present and the {figures} minifigures move to loose stock' in said
    else:
        assert f'All its parts and the {figures} minifigures move to loose stock.' in said


NOTE =("const lead=top.querySelector('[data-bc-message] b');out.note=$('.d-note').hidden;out.message=$('[data-bc-message]').textContent;"
        "out.lead=lead&&lead.textContent;out.undo=$('[data-bc-undo]').hidden;out.loose=$('[data-bc-loose]').hidden;")
SHOWN = ('note', 'message', 'lead', 'undo', 'loose')


def sets_list(client):
    """The Sets list with its note and the question that deletes a set, without the rows."""
    html = f'''<div id="bw-collection" data-save-url="/collection/save/ACTION" data-csrf="t" data-back-url="/collection/sets">{macro(client, 'feedback')}
        <form data-bc-action="archive" data-identity='{{"entity":"copy","ids":["copy-1"]}}'><button>Delete set</button></form></div>'''
    return BeautifulSoup(html, 'html.parser').div


def test_the_sets_list_shows_the_dissolved_copy_with_a_bold_lead_and_the_way_to_loose_stock(client):
    left = play(screen(client), OPEN + "await choose('dissolve');await press(go);")
    root = sets_list(client)
    link = root.select_one('[data-bc-note] [data-bc-loose]')
    assert (words(link), link['href']) == ('Show loose stock ›', '/collection/P')
    seen = play(root, NOTE + "await press('[data-bc-loose]');", stored=left['stored'], path='/collection/sets')
    assert [seen[k] for k in SHOWN] == [False, DISSOLVED, 'Fishing Cutter, Copy 1 is dissolved.', False, False]
    assert seen['went'] == ['/collection/P']
    again = play(root, NOTE, stored=seen['stored'], path='/collection/sets')          # a reload keeps the note
    assert [again[k] for k in SHOWN] == [seen[k] for k in SHOWN]


def test_the_note_of_a_deleted_set_is_plain_and_has_no_loose_link(client):
    root = sets_list(client)
    left = play(root, "answer=async()=>({event_id:'event-9',message:'Set deleted',url:null});await press('[data-bc-action=archive] button');")
    assert left['went'] == ['/collection/sets']
    seen = play(root, NOTE, stored=left['stored'], path='/collection/sets')
    assert [seen[k] for k in SHOWN] == [False, 'Set deleted', None, False, True]


def test_the_note_of_a_kept_donor_is_plain_and_has_no_loose_link(client):
    seen = play(screen(client), OPEN + "await press(go);" + NOTE)
    assert [seen[k] for k in SHOWN] == [False, DONOR, None, False, True]


def test_the_note_is_hidden_without_a_message(client):
    seen = play(sets_list(client), NOTE, path='/collection/sets')
    assert [seen[k] for k in SHOWN] == [True, '', None, True, True]


SAVE_STATE = "await press('[data-bc-build-open]');await press('#bc-build-state [value=disassembled]');await press('#bc-build-state .bc-sheet-footer .primary');"


def test_the_note_shows_a_new_build_state_also_after_the_reload_and_a_failed_undo(client):
    saved_state = "answer=async()=>({event_id:'event-9',message:'Saved'});" + SAVE_STATE
    seen = play(screen(client), saved_state + NOTE)
    assert (seen['note'], seen['message'], seen['undo'], seen['went']) == (False, 'Copy 1 is set to Disassembled.', False, ['reload'])
    after = play(screen(client), NOTE, stored=seen['stored'])
    assert [after[k] for k in SHOWN] == [seen[k] for k in SHOWN]
    failed = play(screen(client), OPEN + "await press(go);answer=async()=>{throw new Error('Refused');};await press('[data-bc-undo]');" + NOTE)
    assert (failed['note'], failed['message'], failed['undo']) == (False, 'Refused', False)


def test_the_painter_of_the_note_never_parses_html():
    source = (ROOT / 'static/web/toni/bw-collection.js').read_text(encoding='utf-8')
    painter = source.split('function sayInNote(', 1)[1].split('if(receipt)paintReceipt();', 1)[0]
    assert 'function paintReceipt()' in painter and 'message.textContent' in painter and 'lead.textContent' in painter
    assert not [word for word in ('innerHTML', 'outerHTML', 'insertAdjacentHTML') if word in painter]


@pytest.mark.parametrize('leave', ["await press('#bc-part-out .bc-sheet-footer [data-bw-close]');",
                                   "if(!$('#bc-part-out').fire('cancel',false).defaultPrevented)$('#bc-part-out').close();"], ids=['Cancel', 'Escape'])
def test_leaving_the_question_keeps_the_state_as_it_was(client, leave):
    seen = play(screen(client), OPEN + leave + "out.open=$('#bc-part-out').open;out.state=$('#bc-build-state [name=build_state]:checked').value;")
    assert seen['open'] is False and seen['state'] == 'built'
    assert seen['sent'] == [] and seen['went'] == []


def test_a_refused_choice_stays_in_the_question_with_its_reason(client):
    seen = play(screen(client), "answer=async()=>{throw new Error('Refused');};" + OPEN + "await press(go);out.open=$('#bc-part-out').open;"
                "out.message=$('[data-bc-part-out-message]').textContent;out.off=$(go).disabled;")
    assert (seen['open'], seen['message'], seen['off'], seen['went']) == (True, 'Refused', False, [])


def test_show_lent_parts_closes_the_sheet_and_goes_to_the_donor_box(client):
    root = screen(client, set_copy(build_state='parted_out', lent=12), copy_row(found=160, lent=12))
    seen = play(root, "await press('[data-bc-build-open]');out.open=[$('#bc-build-state').open];await press('#bc-build-state [data-bc-show-lent]');out.open.push($('#bc-build-state').open);")
    assert seen['open'] == [True, False] and seen['went'] == ['#bc-donor'] and seen['sent'] == []


def test_the_edit_sheet_saves_the_other_fields_first_and_then_asks(coll, world, client):
    soup = set_page(client, coll, world)
    for part in soup.select('#bw-collection [data-bc-list]'):                # the part lists have a script of their own, not under test here
        part.extract()
    root = soup.select_one('#bw-collection')
    search = f'?copy={world.copy_a}'
    saved = play(root, "$('#bc-edit').showModal();const field=$('[data-bc-build-field]');field.value='parted_out';field.fire('change');out.line=$('[data-bc-build-line]').hidden;"
                 "$('#bc-note').value='kept';await press('#bc-edit .bc-sheet-footer .primary');out.open=$('#bc-part-out').open;", search=search)
    (url, data), = saved['sent']
    assert url.endswith('/save') and data['values']['note'] == 'kept' and 'build_state' not in data['values']
    assert saved['line'] is False and saved['went'] == ['reload'] and saved['open'] is False
    # The page after that save: the question is open; Cancel writes nothing, and the question does not come back.
    asked = play(root, "out.open=[$('#bc-part-out').open];await press('#bc-part-out .bc-sheet-footer [data-bw-close]');out.open.push($('#bc-part-out').open);", stored=saved['stored'], search=search)
    assert asked['open'] == [True, False] and asked['sent'] == [] and 'bw-part-out-question' not in asked['stored']
    assert stored_state(coll, world.copy_a) is None


def test_discard_in_the_edit_sheet_saves_and_asks_nothing(coll, world, client):
    soup = set_page(client, coll, world)
    for part in soup.select('#bw-collection [data-bc-list]'):
        part.extract()
    seen = play(soup.select_one('#bw-collection'), "$('#bc-edit').showModal();$('[data-bc-build-field]').value='parted_out';"
                "await press('#bc-edit .bc-sheet-footer [data-bw-close]');out.open=[$('#bc-edit').open,$('#bc-part-out').open];")
    assert seen['open'] == [False, False] and seen['sent'] == [] and seen['went'] == []


# ---------- the donor box ----------

NO_STOCK = 'Not returned: this part is no longer in loose stock.'
NOT_THERE = 'Not returned: these parts are no longer in Highway Diner · Copy 1.'
SETS = {5: ('Highway Diner', '99105-1'), 6: ('Harbour Crane', 'MOC-4711'), 7: ('Night Express', '99117-1')}
COPIES = {'diner': 5, 'crane': 6, 'express': 7}
PARTS = {11: ('Plate 1 × 6', '3666'), 12: ('Brick Sloped 45° 2 × 2', '3039'), 13: ('Plate 2 × 3', '3021'), 14: ('Plate 1 × 4', '3710'),
         15: ('Tile 1 × 1 with Groove', '3070b'), 16: ('Plate Round 4 × 4 with Pin Hole', '60474')}
COLOURS = {11: 'Reddish Brown', 12: 'Blue', 13: 'Light Gray', 14: 'Lime', 15: 'Orange', 16: 'Light Bluish Gray'}
LENT = [(1, 11, 4, 'diner'), (2, 12, 2, 'diner'), (3, 13, 3, 'crane'), (4, 14, 1, 'crane'), (5, 15, 1, None), (6, 16, 1, 'express')]


class Copies:
    """The one table `_donor_box` reads itself: which set a copy is of."""
    def execute(self, sql, params=()):
        return [dict(id=i, item_id=COPIES[i]) for i in json.loads(params[0])]


def fake_decorate(db, rows, loaded=None):
    out = []
    for r in rows:
        name, number = (SETS.get(r['item_id']) or PARTS.get(r['item_id']))
        out.append(dict(r, name=name, number=number, number_text=number, color_name=COLOURS.get(r['item_id']), rgb=None, ink=None, image=None))
    return out


def donor_data(monkeypatch, lent=LENT, available=157):
    """What `_donor_box` makes of these lendings, as (lending id, part, pieces, copy or None for loose stock)."""
    rows = [dict(id=i, item_id=part, color_id=1, quantity=n, to_kind='copy' if to else 'stock', to_copy_id=to, to_deleted=int(to == 'express'))
            for i, part, n, to in lent]
    monkeypatch.setattr(collection.lending, 'lendings_of', lambda db, copy_id: rows)
    monkeypatch.setattr(collection.lending, 'donor_lines', lambda db, copy_ids=None: [dict(have=available)])
    monkeypatch.setattr(collection, 'decorate', fake_decorate)
    monkeypatch.setattr(collection, 'copy_labels', lambda db, ids: {i: 'Set 1' for i in ids})
    return collection._donor_box(Copies(), 'copy-1')


def donor_screen(client, donor, can_edit=True):
    s = set_copy(build_state='parted_out', lent=donor['lent'])
    row = dict(copy_row(found=172 - donor['lent'], lent=donor['lent']), selected=s, donor=donor)
    given = dict(can_edit=can_edit, csrf_token='t', toni_icon=lambda name: '', toni_part_name=formatting.part_name, toni_nowrap_tail=formatting.nowrap_tail)
    with client.application.test_request_context('/collection/S'):
        module = client.application.jinja_env.get_template(MODULES).make_module(given)
        html = str(module.feedback()) + str(module.donor_box(row)) + ('' if donor['lent'] else str(module.part_out_sheet(s, row, True)))
    return BeautifulSoup(f'<div id="bw-collection" data-save-url="/collection/save/ACTION" data-csrf="t" data-back-url="/collection/sets">{html}</div>', 'html.parser').div


def test_the_box_with_nothing_lent_offers_dissolve_and_no_return(client, monkeypatch):
    root = donor_screen(client, donor_data(monkeypatch, [], 169))
    box = root.select_one('#bc-donor')
    assert words(box.select_one('.bw-fold-key')) == '169 available · nothing lent'
    assert [(words(f.dt), words(f.dd)) for f in box.select('.d-facts > div')] == [('Available parts', '169')]
    assert words(box.select_one('.d-row p')) == 'Nothing lent.'
    assert words(box.select_one('[data-bc-donor-dissolve]')) == 'Dissolve copy'
    assert not box.select('[data-bc-donor-return-all],[data-bc-donor-return],[data-bc-donor-not-back]')
    assert [i['value'] for i in root.select('#bc-part-out input[name=part_out]')] == ['dissolve']


def test_the_box_lists_the_lent_parts_by_destination(client, monkeypatch):
    box = donor_screen(client, donor_data(monkeypatch)).select_one('#bc-donor')
    assert words(box.select_one('.bw-fold-key')) == '157 available · 12 lent'
    assert [(words(f.dt), words(f.dd)) for f in box.select('.d-facts > div')] == [('Available parts', '157'), ('Needs back', '12 parts')]
    assert words(box.select_one('.d-row')) == 'To dissolve this copy, return the lent parts or mark them as not coming back.Return all 12'
    assert [(words(g.h3), words(g.p)) for g in box.select('.d-group')] == [
        ('Lent to Highway Diner · 99105-1 · 6 parts', 'Returning them makes 6 parts missing there again.'),
        ('Lent to Harbour Crane · MOC · 4 parts', 'Returning them makes 4 parts missing there again.'),
        ('Lent to loose stock · 1 part', 'Returning it takes 1 part out of loose stock.'),
        ('Lent to a deleted copy of Night Express · 99117-1 · 1 part', 'The copy is gone. Return the part here when you have it back.')]
    first = box.select_one('[data-lending="1"]')
    assert words(first.strong) == '4 × Plate 1 × 6' and words(first.select_one('.d-meta')) == 'Reddish Brown 3666'
    assert [words(b) for b in first.select('button')] == ['Return', 'Not coming back']
    assert first.select_one('[data-bc-donor-return]')['aria-label'] == 'Return 4 × Plate 1 × 6, Reddish Brown'
    assert not box.select('[data-bc-donor-dissolve]')


def test_the_sentence_for_one_part_is_singular():
    assert collection._donor_sentence('copy', 1) == 'Returning it makes 1 part missing there again.'
    assert collection._donor_sentence('copy', 6) == 'Returning them makes 6 parts missing there again.'
    assert collection._donor_sentence('stock', 2) == 'Returning them takes 2 parts out of loose stock.'


def test_the_box_has_no_buttons_without_the_right_to_edit(client, monkeypatch):
    box = donor_screen(client, donor_data(monkeypatch), can_edit=False).select_one('#bc-donor')
    assert not box.select('.bw-fold-body button') and len(box.select('[data-lending]')) == 6


def test_the_box_has_no_undo_without_the_right_to_edit_also_with_a_receipt(client, monkeypatch):
    root = donor_screen(client, donor_data(monkeypatch), can_edit=False)
    assert not root.select_one('#bc-donor').select('[data-bc-donor-undo]')
    kept = {'bw-donor-receipt': json.dumps(dict(copy='copy-1', message='Before', event_id='event-9', refused=[]))}
    seen = play(root, "out.message=$('[data-bc-donor-message]').textContent;", stored=kept)
    assert seen['message'] == 'Before'


def test_names_in_the_box_are_escaped(client, monkeypatch):
    monkeypatch.setitem(SETS, 5, ('<b>Diner</b>', '99105-1'))
    box = donor_screen(client, donor_data(monkeypatch)).select_one('#bc-donor')
    assert not box.select('h3 b') and '<b>Diner</b>' in words(box.select_one('.d-group h3'))


@pytest.mark.parametrize('button,action,body,task', [
    ('[data-bc-donor-return="3"]', 'lending-return', {'lending_id': '3', 'copy_id': 'copy-1'}, 'once'),
    ('[data-bc-donor-not-back="3"]', 'lending-not-back', {'lending_id': '3', 'copy_id': 'copy-1'}, 'once'),
    ('[data-bc-donor-return-all]', 'return-all', {'copy_id': 'copy-1'}, 'once'),
    ('[data-bc-donor-undo]', 'undo', {'event_id': 'event-9'}, 'add-undo')], ids=['Return', 'Not coming back', 'Return all', 'Undo'])
def test_the_addresses_of_the_box_are_routes_of_the_app(client, monkeypatch, button, action, body, task):
    kept = {'bw-donor-receipt': json.dumps(dict(copy='copy-1', message='Before', event_id='event-9', refused=[]))}
    seen = play(donor_screen(client, donor_data(monkeypatch)), f"await press('{button}');", stored=kept)
    assert seen['sent'] == [[f'/collection/save/{action}', body]] and seen['how'] == [['t', task]]
    assert routed(client, seen['sent'][0][0]) == ('web.bw_collection_write', action)


def test_the_message_of_another_copy_waits_for_its_own_page(client, monkeypatch):
    root = donor_screen(client, donor_data(monkeypatch))
    read = "out.message=$('[data-bc-donor-message]').textContent;"
    receipt = {'bw-donor-receipt': json.dumps(dict(copy='copy-2', message='Before', event_id='event-9', refused=[]))}
    other = play(root, read, stored=receipt)
    assert other['message'] == '' and other['stored']['bw-donor-receipt'] == receipt['bw-donor-receipt']


RECEIPT = "out.receipt=JSON.parse(sessionStorage.getItem('bw-donor-receipt'));"


def test_return_posts_the_line_and_says_so_with_undo(client, monkeypatch):
    root = donor_screen(client, donor_data(monkeypatch))
    seen = play(root, "answer=async()=>({event_id:'event-9',ended:[1],refused:[]});await press('[data-bc-donor-return=\"1\"]');")
    assert seen['sent'] == [['/collection/save/lending-return', {'lending_id': '1', 'copy_id': 'copy-1'}]] and seen['went'] == ['reload']
    after = play(root, "out.message=$('[data-bc-donor-message]').textContent;out.role=$('[data-bc-donor-message]').getAttribute('role');"
                 "out.undo=$('[data-bc-donor-undo]').hidden;await press('[data-bc-donor-undo]');", stored=seen['stored'])
    assert (after['message'], after['role'], after['undo']) == ('4 × Plate 1 × 6 is back in Copy 1.', 'status', False)
    assert after['sent'] == [UNDO] and after['went'] == ['reload']
    assert 'bw-donor-receipt' not in after['stored']


def test_the_message_after_return_names_the_part_as_the_box_does(client, monkeypatch):
    monkeypatch.setitem(PARTS, 11, ('Plate 1 x 2', '3023'))
    root = donor_screen(client, donor_data(monkeypatch))
    line = root.select_one('[data-lending="1"]')
    assert words(line.strong) == '4 × Plate 1 × 2'
    assert line.select_one('[data-bc-donor-return]')['aria-label'] == 'Return 4 × Plate 1 × 2, Reddish Brown'
    assert line['data-gone'] == '4 × Plate 1 × 2 is not coming back. It counts as missing in Copy 1.'
    seen = play(root, "answer=async()=>({event_id:'event-9',ended:[1],refused:[]});await press('[data-bc-donor-return=\"1\"]');")
    after = play(root, "out.message=$('[data-bc-donor-message]').textContent;", stored=seen['stored'])
    assert after['message'] == '4 × Plate 1 × 2 is back in Copy 1.'          # the times sign and plain spaces, no "x" and no U+00A0


def test_a_lent_part_without_a_picture_has_the_placeholder_with_its_number(client, monkeypatch):
    box = donor_screen(client, donor_data(monkeypatch)).select_one('#bc-donor')
    pictures = box.select('[data-lending] .d-pic')
    assert len(pictures) == 6 and all(p.find(True) for p in pictures)
    assert [[words(s) for s in p.select('.bc-picture.bc-no-image > span')] for p in pictures] == [
        [PARTS[part][1], 'No image'] for _, part, _, _ in LENT]


def test_not_coming_back_posts_the_line_and_says_so(client, monkeypatch):
    seen = play(donor_screen(client, donor_data(monkeypatch)),
                "answer=async()=>({event_id:'event-9',ended:[5],refused:[]});await press('[data-bc-donor-not-back=\"5\"]');" + RECEIPT)
    assert seen['sent'] == [['/collection/save/lending-not-back', {'lending_id': '5', 'copy_id': 'copy-1'}]] and seen['went'] == ['reload']
    assert seen['receipt']['message'] == '1 × Tile 1 × 1 with Groove is not coming back. It counts as missing in Copy 1.'
    assert seen['receipt']['event_id'] == 'event-9' and 'undo_url' not in seen['receipt']


def returned(*ids):
    """The `returned` list the server sends for these lendings of `LENT`."""
    return json.dumps([dict(quantity=n, to=SETS[COPIES[to]][0] if to in ('diner', 'crane') else None) for i, _, n, to in LENT if i in ids])


def test_return_all_counts_what_came_back_and_where_it_is_missing(client, monkeypatch):
    seen = play(donor_screen(client, donor_data(monkeypatch)),
                "answer=async()=>({event_id:'event-9',ended:[1,2,3,4,5,6],refused:[],returned:" + returned(1, 2, 3, 4, 5, 6) + "});"
                "await press('[data-bc-donor-return-all]');" + RECEIPT)
    assert seen['sent'] == [['/collection/save/return-all', {'copy_id': 'copy-1'}]] and seen['went'] == ['reload']
    assert seen['receipt']['message'] == 'All 12 parts are back in Copy 1. 6 parts are missing in Highway Diner again, 4 in Harbour Crane.'


def test_return_all_leaves_a_refused_line_with_its_reason(client, monkeypatch):
    root = donor_screen(client, donor_data(monkeypatch))
    refused = json.dumps([dict(id=5, reason=NO_STOCK)])
    seen = play(root, "answer=async()=>({event_id:'event-9',ended:[1,2,3,4,6],refused:" + refused + ",returned:" + returned(1, 2, 3, 4, 6) + "});"
                "await press('[data-bc-donor-return-all]');" + RECEIPT)
    assert seen['receipt']['message'] == '11 parts are back in Copy 1. 6 parts are missing in Highway Diner again, 4 in Harbour Crane.'
    after = play(root, "const p=$('[data-lending=\"5\"] [data-bc-donor-refused]');out.line=[p.textContent,p.hidden,p.getAttribute('role')];", stored=seen['stored'])
    assert after['line'] == [NO_STOCK, False, 'alert']


@pytest.mark.parametrize('lending_id,reason', [(5, NO_STOCK), (1, NOT_THERE)], ids=['loose stock', 'another copy'])
def test_a_refused_return_stands_in_its_line(client, monkeypatch, lending_id, reason):
    refused = json.dumps([dict(id=lending_id, reason=reason)])
    line = f'[data-lending="{lending_id}"] '
    seen = play(donor_screen(client, donor_data(monkeypatch)),
                f"answer=async()=>({{event_id:null,ended:[],refused:{refused}}});await press('[data-bc-donor-return=\"{lending_id}\"]');"
                f"const p=$('{line}[data-bc-donor-refused]');out.line=[p.textContent,p.hidden,p.getAttribute('role')];"
                f"out.off=$('{line}[data-bc-donor-not-back]').disabled;out.message=$('[data-bc-donor-message]').textContent;")
    assert seen['line'] == [reason, False, 'alert'] and seen['off'] is False
    assert seen['message'] == '' and seen['went'] == [] and 'bw-donor-receipt' not in seen['stored']


def test_dissolve_copy_in_the_box_asks_the_question_and_posts_dissolve(client, monkeypatch):
    root = donor_screen(client, donor_data(monkeypatch, [], 169))
    seen = play(root, "await press('[data-bc-donor-dissolve]');out.open=$('#bc-part-out').open;out.go=$(go).textContent;out.before=sent.length;await press(go);")
    assert (seen['open'], seen['go'], seen['before']) == (True, 'Dissolve copy', 0)
    assert seen['sent'] == [part_out('dissolve')] and seen['went'] == ['/collection/sets']


def donor_line(coll):
    """Make the copy of the first usable set line a donor with 40 pieces on that line: (line id, copy id, set item id)."""
    line = tuple(coll.db.execute('''SELECT p.id,p.copy_id,c.item_id FROM copy_part p JOIN copy c ON c.id=p.copy_id
        WHERE p.retired_at IS NULL AND p.is_spare=0 AND p.copy_figure_id IS NULL AND p.color_id IS NOT NULL AND c.archived_at IS NULL
        ORDER BY c.id,p.id LIMIT 1''').fetchone())
    coll.sql('UPDATE copy_part SET quantity=40,missing=0,damaged=0,checked=1 WHERE id=?', (line[0],))
    coll.sql("UPDATE copy SET build_state='parted_out',completeness='incomplete' WHERE id=?", (line[1],))
    return line


def box_queries(db, copy_id):
    seen = []
    db.set_trace_callback(seen.append)
    try:
        box = collection._donor_box(db, copy_id)
    finally:
        db.set_trace_callback(None)
    return box, len(seen)


def test_the_box_takes_the_same_number_of_queries_for_many_lendings(coll, world):
    line, copy_id, _ = donor_line(coll)
    lending.lend(coll.db, line, 1, to_loose=True)
    few, before = box_queries(coll.db, copy_id)
    for _ in range(11):
        lending.lend(coll.db, line, 1, to_loose=True)
    many, after = box_queries(coll.db, copy_id)
    assert (few['lent'], many['lent'], len(many['groups'][0]['rows'])) == (1, 12, 12)
    assert many['available'] == few['available'] - 11 and after == before


def test_the_set_page_of_a_donor_carries_the_box_and_its_script(coll, world, client):
    _, copy_id, item_id = donor_line(coll)
    response = client.get(f'/collection/item/{item_id}?copy={copy_id}')
    assert response.status_code == 200
    soup = BeautifulSoup(response.data, 'html.parser')
    assert len(soup.select('#bc-donor')) == 1 and soup.select_one('#bc-donor')['data-copy'] == copy_id
    assert len([s for s in soup.select('script[src]') if 'bw-donor.js' in s['src']]) == 1
    assert soup.select_one('#bc-donor [data-bc-donor-dissolve]') and soup.select_one('#bc-part-out input[value=dissolve]')


def donor_page(client, coll):
    """The set page of a donor with nothing lent: (its copy id, the page)."""
    _, copy_id, item_id = donor_line(coll)
    response = client.get(f'/collection/item/{item_id}?copy={copy_id}')
    assert response.status_code == 200
    return copy_id, BeautifulSoup(response.data, 'html.parser')


def test_a_donor_with_nothing_lent_can_change_its_build_state(coll, world, client):
    _, soup = donor_page(client, coll)
    button = soup.select_one('[data-bc-build-state] [data-bc-build-open]')
    assert button is not None and button.name == 'button' and words(button) == 'Parted out'
    assert not soup.select('[data-bc-build-state] span.bc-status')
    form, = soup.select('#bc-build-state-form')
    assert form['data-bc-stored'] == 'parted_out' and not form.fieldset.has_attr('disabled')
    radios = form.select('input[name=build_state]')
    assert [r['value'] for r in radios] == ['', 'built', 'in_progress', 'disassembled', 'parted_out']
    assert [r['value'] for r in radios if r.has_attr('checked')] == ['parted_out']
    assert not [r['value'] for r in radios if r.has_attr('disabled')]
    assert [r['value'] for r in soup.select('#bc-part-out input[name=part_out]')] == ['dissolve']


def test_the_edit_sheet_of_a_donor_with_nothing_lent_offers_every_build_state(coll, world, client):
    _, soup = donor_page(client, coll)
    field = soup.select_one('#bc-edit select#bc-edit-build')
    assert field is not None and not field.has_attr('disabled')
    assert [o['value'] for o in field.select('option') if o.has_attr('selected')] == ['parted_out']
    assert len(field.select('option')) == 5 and not field.select('option[disabled]')
    assert not soup.select_one('[data-bc-build-line]').has_attr('hidden')
    assert soup.select_one('#bc-edit-form')['data-bc-stored'] == 'parted_out'


def test_the_question_carries_the_start_of_the_keep_message_and_the_number_of_the_core(coll, world, client):
    copy_id, soup = donor_page(client, coll)
    question = soup.select_one('#bc-part-out')
    assert question['data-keep-lead'].endswith(' is now a donor.') and not question.has_attr('data-keep-message')
    assert question['data-available'] == str(lending.available(coll.db, copy_id))


# ---------- the save route of the page ----------

NO_COPY = '0' * 32
LENDING_ACTIONS = ['part-out', 'lending-return', 'lending-not-back', 'return-all']


def csrf(client):
    """The CSRF token of the client's session, the one `bw_add_token` puts on the page."""
    with client.session_transaction() as session:
        return session.setdefault('bw_add_csrf', 'syn-token')


def test_the_save_route_carries_out_each_action_of_the_donor_box(coll, client):
    copy_id = shared.make_whole(coll)
    assert stored_state(coll, copy_id) != 'parted_out'
    saved(save(client, 'part-out', copy_id=copy_id, mode='keep'))
    assert stored_state(coll, copy_id) == 'parted_out'
    donor, line = shared.make_donor(coll)
    first, second, third = [shared.lend(coll, line, 1, to_loose=True)[0] for _ in range(3)]
    saved(save(client, 'lending-return', lending_id=first, copy_id=donor))
    row = shared.lending_row(coll, first)
    assert row['ended_at'] is not None and row['ended_as'] == 'returned'
    saved(save(client, 'lending-not-back', lending_id=second, copy_id=donor))
    assert shared.lending_row(coll, second)['ended_as'] == 'not_coming_back'
    assert shared.lending_row(coll, third)['ended_at'] is None
    saved(save(client, 'return-all', copy_id=donor))
    assert not lending.copy_has_open_lendings(coll.db, donor)


@pytest.mark.parametrize('action', ['lending-return', 'lending-not-back'])
def test_a_lending_of_another_copy_is_refused_and_stays_lent(coll, client, action):
    donor, line = shared.make_donor(coll)
    shared.lend(coll, line, 2, to_loose=True)
    other = shared.make_whole(coll)
    saved(save(client, 'part-out', copy_id=other, mode='keep'))
    theirs, _ = shared.lend(coll, shared.line_id(coll, other, shared.PLATE), 2, to_loose=True)
    for named in (dict(copy_id=donor), {}):
        save_refused(coll, client, action, 'This lending is not part of this copy.', lending_id=theirs, **named)
    assert shared.lending_row(coll, theirs)['ended_at'] is None
    saved(save(client, action, lending_id=theirs, copy_id=other))
    assert shared.lending_row(coll, theirs)['ended_at'] is not None


def test_return_all_from_an_old_page_names_every_lending_that_came_back(coll, client):
    donor, line = shared.make_donor(coll)
    _, to_line = shared.make_borrower(coll)
    shared.lend(coll, line, 2, to_copy_part_id=to_line)
    item_id = coll.db.execute('SELECT item_id FROM copy WHERE id=?', (donor,)).fetchone()[0]
    soup = BeautifulSoup(client.get(f'/collection/item/{item_id}?copy={donor}').data, 'html.parser')
    name = soup.select_one('#bc-donor [data-missing-in]')['data-missing-in']
    copy_name = soup.select_one('#bc-donor')['data-copy-name']
    shared.lend(coll, line, 4, to_loose=True)                                   # after the page was rendered

    body = saved(save(client, 'return-all', copy_id=donor))

    assert body['returned'] == [dict(quantity=2, to=name), dict(quantity=4, to=None)]
    for part in soup.select('#bw-collection [data-bc-list]'):
        part.extract()
    seen = play(soup.select_one('#bw-collection'), f"answer=async()=>({json.dumps(body)});await press('[data-bc-donor-return-all]');" + RECEIPT)
    assert seen['receipt']['message'] == f'All 6 parts are back in {copy_name}. 2 parts are missing in {name} again.'


def test_no_script_or_template_of_the_pages_names_the_api():
    files = [p for folder in ('static/web/toni', 'templates/web/toni') for p in (ROOT / folder).rglob('*') if p.is_file()]
    assert ROOT / 'static/web/toni/bw-donor.js' in files and ROOT / 'templates' / MODULES in files
    assert [str(p.relative_to(ROOT)) for p in files if b'/api/v2' in p.read_bytes()] == []


def test_the_box_on_the_set_page_has_the_save_address_and_the_token_of_the_page(coll, world, client):
    _, copy_id, item_id = donor_line(coll)
    soup = BeautifulSoup(client.get(f'/collection/item/{item_id}?copy={copy_id}').data, 'html.parser')
    root, box = soup.select_one('#bw-collection'), soup.select_one('#bc-donor')
    assert box['data-save-url'] == root['data-save-url'] == '/collection/save/ACTION'
    assert box['data-csrf'] and box['data-csrf'] == root['data-csrf'] == csrf(client)
    for action in [*LENDING_ACTIONS, 'undo']:
        assert routed(client, box['data-save-url'].replace('ACTION', action)) == ('web.bw_collection_write', action)


def save(client, action, sent='json', **data):
    """Post to the save route as the page does: `sent` is 'json', or 'data' for a form."""
    return client.post(f'/collection/save/{action}', **{sent: dict(data, csrf_token=csrf(client))})


def saved(response):
    """The body of a save that wrote an event."""
    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.json['event_id'] is not None
    return response.json


def undo_save(client, body):
    response = save(client, 'undo', event_id=body['event_id'])
    assert (response.status_code, response.json['message']) == (200, 'Undone')


def written(coll):
    """The rows a lending can change and the number of events: equal before and after when nothing was written."""
    return shared.state(coll), shared.events(coll)


def save_refused(coll, client, action, sentence, **data):
    """The save is a readable 400 and writes nothing."""
    before = written(coll)
    response = save(client, action, **data)
    assert (response.status_code, response.json['message']) == (400, sentence)
    assert written(coll) == before


def requests_of(coll):
    """A valid body for each of the four actions."""
    donor, line = shared.make_donor(coll)
    lending_id, _ = shared.lend(coll, line, 2, to_loose=True)
    return {'part-out': dict(copy_id=shared.make_whole(coll), mode='dissolve'), 'lending-return': dict(lending_id=lending_id, copy_id=donor),
            'lending-not-back': dict(lending_id=lending_id, copy_id=donor), 'return-all': dict(copy_id=donor)}


def test_saving_keep_makes_the_copy_a_donor_and_undo_takes_it_back(coll, client):
    copy_id = shared.make_whole(coll)
    before = shared.state(coll)
    body = saved(save(client, 'part-out', copy_id=copy_id, mode='keep'))
    assert body == dict(event_id=body['event_id'], message='Parted out', moved=0, damaged=0, never_checked=0, lendings_moved=0, available=174)
    assert stored_state(coll, copy_id) == 'parted_out' and shared.is_live(coll, copy_id)
    assert shared.loose(coll) == {}
    undo_save(client, body)
    assert shared.state(coll) == before


def test_saving_dissolve_answers_with_the_whole_minifigure_it_moved(coll, client, monkeypatch):
    copy_id = shared.make_whole(coll)
    part_out_of_core = lending.part_out
    # The dissolve is the real one; only its count of whole minifigures is set, to see that the route passes it on.
    monkeypatch.setattr(lending, 'part_out', lambda *args: dict(part_out_of_core(*args), figures=1))

    body = saved(save(client, 'part-out', copy_id=copy_id, mode='dissolve'))

    assert body['figures'] == 1


def test_saving_dissolve_without_a_whole_minifigure_answers_with_zero_figures(coll, client):
    copy_id = shared.make_whole(coll)

    body = saved(save(client, 'part-out', copy_id=copy_id, mode='dissolve'))

    assert body['figures'] == 0 and 'available' not in body


def test_saving_keep_answers_with_the_available_pieces_of_the_checked_lines(coll, client):
    copy_id = shared.make_whole(coll)
    coll.sql('UPDATE copy_part SET missing=quantity,damaged=0,checked=1 WHERE copy_id=? AND retired_at IS NULL', (copy_id,))
    for part, checked in ((shared.PLATE, 1), (shared.BRICK, 0)):
        coll.sql('UPDATE copy_part SET quantity=10,missing=0,damaged=2,checked=? WHERE id=?', (checked, shared.line_id(coll, copy_id, part)))

    body = saved(save(client, 'part-out', copy_id=copy_id, mode='keep'))

    assert body['available'] == 8 and 'figures' not in body


def test_a_kept_donor_refuses_a_second_keep_and_can_be_saved_as_built_again(coll, client):
    copy_id = shared.make_whole(coll)
    saved(save(client, 'part-out', copy_id=copy_id, mode='keep'))
    assert stored_state(coll, copy_id) == 'parted_out'

    save_refused(coll, client, 'part-out', 'This copy is already parted out', copy_id=copy_id, mode='keep')

    saved(save(client, 'save', entity='copy', ids=[copy_id], values={'build_state': 'built'}))
    assert stored_state(coll, copy_id) == 'built'


def test_saving_dissolve_moves_the_parts_archives_the_copy_and_undo_takes_it_back(coll, client):
    _, line = shared.make_donor(coll)
    copy_id, to_line = shared.make_borrower(coll)
    coll.sql('UPDATE copy_part SET checked=1 WHERE copy_id=? AND retired_at IS NULL', (copy_id,))
    lending_id, _ = shared.lend(coll, line, 3, to_copy_part_id=to_line)
    before, loose_before = shared.state(coll), shared.loose(coll)

    body = saved(save(client, 'part-out', copy_id=copy_id, mode='dissolve'))

    assert body == dict(event_id=body['event_id'], message='Parted out', moved=174, damaged=0, never_checked=0, lendings_moved=1, figures=0)
    assert stored_state(coll, copy_id) == 'parted_out' and not shared.is_live(coll, copy_id)
    moved = shared.loose(coll)
    plates = moved[shared.key_of(coll, shared.PLATE)]
    assert (moved[shared.key_of(coll, shared.BRICK)]['quantity'], plates['quantity']) == (162, 12)
    row = shared.lending_row(coll, lending_id)
    assert (row['to_copy_part_id'], row['to_stock_id'], row['ended_at']) == (None, plates['id'], None)

    undo_save(client, body)
    after = shared.state(coll)
    assert {t: after[t] for t in after if t != 'stock'} == {t: before[t] for t in before if t != 'stock'}
    assert shared.loose(coll) == loose_before


@pytest.mark.parametrize('sent', ['json', 'data'])
@pytest.mark.parametrize('action,message,ended_as,at_donor,at_borrower', [
    ('lending-return', 'Returned', 'returned', 0, 3), ('lending-not-back', 'Not coming back', 'not_coming_back', 3, 0)])
def test_saving_the_end_of_a_lending_marks_the_right_side_and_undo_opens_it_again(coll, client, sent, action, message, ended_as, at_donor, at_borrower):
    donor, line = shared.make_donor(coll)
    _, to_line = shared.make_borrower(coll)
    lending_id, _ = shared.lend(coll, line, 3, to_copy_part_id=to_line)
    before = shared.state(coll)
    body = saved(save(client, action, sent, lending_id=lending_id, copy_id=donor))
    assert body == dict(event_id=body['event_id'], message=message, ended=[lending_id], refused=[])
    row = shared.lending_row(coll, lending_id)
    assert row['ended_as'] == ended_as and row['ended_at'] is not None
    assert (shared.missing_of(coll, line), shared.missing_of(coll, to_line)) == (at_donor, at_borrower)
    undo_save(client, body)
    assert shared.state(coll) == before


def test_saving_return_all_ends_every_lending_in_one_event_and_undo_opens_them_again(coll, client):
    donor, line = shared.make_donor(coll)
    _, to_line = shared.make_borrower(coll)
    first, _ = shared.lend(coll, line, 2, to_copy_part_id=to_line)
    second, _ = shared.lend(coll, line, 4, to_loose=True)
    stock_id = shared.lending_row(coll, second)['to_stock_id']
    before, count = written(coll)
    body = saved(save(client, 'return-all', copy_id=donor))
    assert body == dict(event_id=body['event_id'], message='Returned all', ended=[first, second], refused=[], returned=body['returned'])
    assert [r['quantity'] for r in body['returned']] == [2, 4] and body['returned'][0]['to'] and body['returned'][1]['to'] is None
    assert not lending.copy_has_open_lendings(coll.db, donor)
    assert (shared.missing_of(coll, to_line), shared.quantity_of(coll, stock_id)) == (3, 0)
    assert shared.events(coll) == count + 1
    undo_save(client, body)
    assert shared.state(coll) == before


def test_saving_return_all_names_the_lending_that_stays(coll, client):
    donor, line = shared.make_donor(coll)
    _, to_line = shared.make_borrower(coll)
    first, _ = shared.lend(coll, line, 2, to_copy_part_id=to_line)
    second, _ = shared.lend(coll, line, 4, to_loose=True)
    coll.sql('UPDATE stock SET quantity=1 WHERE id=?', (shared.lending_row(coll, second)['to_stock_id'],))
    body = saved(save(client, 'return-all', copy_id=donor))
    assert (body['ended'], body['refused']) == ([first], [dict(id=second, reason=NO_STOCK)])
    assert shared.lending_row(coll, first)['ended_as'] == 'returned' and shared.lending_row(coll, second)['ended_at'] is None


def test_saving_return_all_with_nothing_lent_is_an_answer_without_an_event(coll, client):
    donor, _ = shared.make_donor(coll)
    before = written(coll)
    response = save(client, 'return-all', copy_id=donor)
    assert (response.status_code, response.json) == (200, dict(event_id=None, message='Nothing is lent', ended=[], refused=[], returned=[]))
    assert written(coll) == before


@pytest.mark.parametrize('action', ['lending-return', 'return-all'])
def test_a_return_whose_parts_are_gone_is_an_answer_with_the_reason_and_stays_lent(coll, client, action):
    donor, line = shared.make_donor(coll)
    lending_id, _ = shared.lend(coll, line, 5, to_loose=True)
    coll.sql('UPDATE stock SET quantity=3 WHERE id=?', (shared.lending_row(coll, lending_id)['to_stock_id'],))
    before = written(coll)
    everything = action == 'return-all'
    response = save(client, action, **(dict(copy_id=donor) if everything else dict(lending_id=lending_id, copy_id=donor)))
    expected = dict(event_id=None, message=NO_STOCK, ended=[], refused=[dict(id=lending_id, reason=NO_STOCK)], **(dict(returned=[]) if everything else {}))
    assert (response.status_code, response.json) == (200, expected)
    assert shared.lending_row(coll, lending_id)['ended_at'] is None
    assert written(coll) == before


def test_a_dissolve_while_parts_are_lent_is_refused_with_the_sentence_of_the_core(coll, client):
    donor, line = shared.make_donor(coll)
    shared.lend(coll, line, 2, to_loose=True)
    save_refused(coll, client, 'part-out', build_state.LENT, copy_id=donor, mode='dissolve')
    assert shared.is_live(coll, donor)


def test_an_unknown_way_to_part_out_is_refused(coll, client):
    save_refused(coll, client, 'part-out', 'Choose keep or dissolve', copy_id=shared.make_whole(coll), mode='sell')


def test_undo_of_keep_while_a_part_is_lent_is_refused_with_its_reason(coll, client):
    copy_id = shared.make_whole(coll)
    body = saved(save(client, 'part-out', copy_id=copy_id, mode='keep'))
    shared.lend(coll, shared.line_id(coll, copy_id, shared.PLATE), 2, to_loose=True)
    save_refused(coll, client, 'undo', build_state.LENT, event_id=body['event_id'])


@pytest.mark.parametrize('lending_id', [999999, 0, 2 ** 63, 'x', '9' * 30, '', None, True, [1]], ids=repr)
@pytest.mark.parametrize('action', ['lending-return', 'lending-not-back'])
def test_an_unknown_lending_is_a_readable_refusal(coll, client, action, lending_id):
    _, line = shared.make_donor(coll)
    shared.lend(coll, line, 2, to_loose=True)
    save_refused(coll, client, action, 'No such lending', lending_id=lending_id)


@pytest.mark.parametrize('action', ['part-out', 'return-all'])
def test_an_unknown_or_deleted_copy_is_a_readable_refusal(coll, client, action):
    gone = shared.make_whole(coll)
    shared.delete(coll, gone)
    for copy_id in (NO_COPY, None, 2 ** 63):
        save_refused(coll, client, action, 'No such copy', copy_id=copy_id, mode='keep')
    save_refused(coll, client, action, 'This copy is archived', copy_id=gone, mode='keep')


@pytest.mark.parametrize('token', [{}, {'csrf_token': 'wrong'}], ids=['missing', 'wrong'])
@pytest.mark.parametrize('action', LENDING_ACTIONS)
def test_a_save_without_the_token_of_the_page_changes_nothing(coll, client, action, token):
    data = requests_of(coll)[action]
    csrf(client)
    before = written(coll)
    response = client.post(f'/collection/save/{action}', json=dict(data, **token))
    assert response.status_code == 400 and 'Invalid CSRF token' in response.get_data(as_text=True)
    assert written(coll) == before


@pytest.mark.parametrize('action', LENDING_ACTIONS)
def test_a_save_with_changes_switched_off_changes_nothing(coll, client, monkeypatch, action):
    data = requests_of(coll)[action]
    before = written(coll)
    monkeypatch.setattr('brickwork.api.read_only', lambda: True)
    assert save(client, action, **data).status_code == 403
    assert written(coll) == before


# ---------- the check ----------

NO_STEP = 'No step in the check. It shows in the list at the end.'
DONOR_URL = '/collection/item/7?copy=copy-1#bc-donor'

# Runs the real bw-checker.js on a small stand-in for the DOM and prints what it drew as HTML.
CHECK_SCRIPT = r"""
const fs=require('node:fs'),vm=require('node:vm');
const state=JSON.parse(fs.readFileSync(0,'utf8'));
class El{
  constructor(tag){this.tag=tag;this.kids=[];this.attrs={};this.dataset={};this.style={};this.className='';this.hidden=false;}
  append(...n){this.kids.push(...n);}
  prepend(...n){this.kids.unshift(...n);}
  replaceChildren(...n){this.kids=n;}
  get children(){return this.kids.filter(k=>typeof k!=='string');}
  get textContent(){return this.kids.map(k=>typeof k==='string'?k:k.textContent).join('');}
  set textContent(v){this.kids=[String(v)];}
  setAttribute(k,v){this.attrs[k]=String(v);}
  addEventListener(){}
  focus(){}
}
const esc=s=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/"/g,'&quot;');
const kebab=k=>'data-'+k.replace(/[A-Z]/g,c=>'-'+c.toLowerCase());
const html=n=>{
  if(typeof n==='string')return esc(n);
  const attrs={...n.attrs,...Object.fromEntries(Object.entries(n.dataset).map(([k,v])=>[kebab(k),v]))};
  if(n.className)attrs.class=n.className;if(n.href)attrs.href=n.href;
  return '<'+n.tag+Object.entries(attrs).map(([k,v])=>' '+k+'="'+esc(v)+'"').join('')+'>'+n.kids.map(html).join('')+'</'+n.tag+'>';
};
const parts={},root=new El('div');
root.querySelector=s=>s.startsWith('[data-')?(parts[s]||=new El('div')):null;
root.dataset={checkStage:'running',copyUrl:'/collection/item/7?copy=copy-1',lentUrl:'/collection/item/7?copy=copy-1#bc-donor',orderUrl:'/planning/order',imageUrl:'/image/0',endpoint:'/check'};
root.querySelector('[data-check-state]').textContent=JSON.stringify(state);
const kept=new Map(),localStorage={getItem:k=>kept.has(k)?kept.get(k):null,setItem:(k,v)=>kept.set(k,String(v))};
const el=(tag,text,cls)=>{const n=new El(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
const window={addEventListener(){},BrickFormatting:{nowrapTail:s=>s},BrickRequest:{el,say:()=>'',RequestError:class extends Error{}}};
let ready;
const document={addEventListener:(type,fn)=>{if(type==='DOMContentLoaded')ready=fn;},querySelectorAll:()=>[],querySelector:s=>s==='#bw-checker'?root:null};
vm.runInNewContext(fs.readFileSync('static/web/toni/bw-checker.js','utf8'),{window,document,localStorage,setTimeout,clearTimeout,crypto:{}});
ready();
console.log(['chk-big','legend','chk-tag','stage','history'].map(name=>'<section id="'+name+'">'+parts['[data-'+name+']'].kids.map(html).join('')+'</section>').join(''));
"""


def check_row(line, name, colour, number, quantity, **values):
    return dict(dict(token=f'p:{line}', kind='part', id=line, name=name, color_name=colour, item_no=number, rgb=None, ink=None, image=None,
                     quantity=quantity, missing=0, damaged=0, checked=0), **values)


def lent_row(line, name, colour, number, quantity, to, to_copy=None):
    return dict(token=f'p:{line}', kind='part', name=name, color_name=colour, item_no=number, rgb=None, image=None, quantity=quantity, to=to, to_copy=to_copy)


def check_state(finished=False, lent=True):
    """162 parts that are asked for and 12 that are lent: 9 on two lines of the check and 3 on a line that is lent completely."""
    rows = [check_row(1, 'Brick 1 × 8', 'White', '3008', 100, damaged=3), check_row(2, 'Brick 1 × 1', 'Red', '3005', 18, missing=2),
            check_row(3, 'Plate 1 × 6', 'Reddish Brown', '3666', 4), check_row(4, 'Tile 1 × 1 with Groove', 'Orange', '3070b', 40)]
    tokens = [r['token'] for r in rows]
    answered = tokens if finished else tokens[:2]
    state = dict(copy=dict(id='copy-1', completeness='incomplete', build_state='parted_out', set_checked=False), rows=rows, saved_at=None,
                 session=dict(id='s1', order=tokens, cursor=len(answered), answers={t: 'answered' for t in answered}, misses=['p:2'], undo=[1, 2],
                              finished=finished, sort='inventory', spares=None, scope=None, members=None, model=None, sections=None))
    if lent:
        rows[2]['lent'], rows[3]['lent'] = 4, 5
        state.update(lent=3, lent_lines=[
            lent_row(3, 'Plate 1 × 6', 'Reddish Brown', '3666', 4, 'Highway Diner', 'Copy 1'), lent_row(13, 'Plate 2 × 3', 'Light Gray', '3021', 3, 'Harbour Crane', 'Copy 1'),
            lent_row(4, 'Tile 1 × 1 with Groove', 'Orange', '3070b', 4, 'loose stock'), lent_row(4, 'Tile 1 × 1 with Groove', 'Orange', '3070b', 1, 'a deleted copy')])
    return state


def drawn(state):
    done = subprocess.run([rendered.need_node(), '-e', CHECK_SCRIPT], input=json.dumps(state), capture_output=True, text=True, cwd=ROOT)
    assert done.returncode == 0, done.stderr
    return BeautifulSoup(done.stdout, 'html.parser')


def legend(soup):
    return [words(n) for n in soup.select_one('#legend').find_all(recursive=False)]


def listed(box):
    return [(words(r.select_one('.chk-fn')), words(r.select_one('.chk-fs')), words(r.select_one('.chk-of'))) for r in box.select('.chk-found-row')]


def check_page(client, copy_id):
    with client.application.test_request_context('/'):
        address = client.application.url_for('web.bw_check_copy', copy_id=copy_id)
    response = client.get(address)
    assert response.status_code == 200
    return BeautifulSoup(response.data, 'html.parser')


def test_the_head_of_the_check_has_the_tag_of_the_build_state(coll, world, client):
    _, copy_id, _ = donor_line(coll)
    soup = check_page(client, copy_id)
    assert [words(t) for t in soup.select('.chk-id [data-chk-build]')] == ['Parted out']
    assert soup.select_one('.chk-id [data-chk-tag]') and soup.select_one('#bw-checker')['data-lent-url'].endswith('#bc-donor')
    coll.sql('UPDATE copy SET build_state=NULL WHERE id=?', (copy_id,))
    soup = check_page(client, copy_id)
    assert soup.select_one('.chk-id [data-chk-tag]') and not soup.select('[data-chk-build]')


def test_the_count_line_leaves_the_lent_parts_out_of_the_total_and_names_them():
    soup = drawn(check_state())
    assert words(soup.select_one('#chk-big')) == '118 of 162 parts'
    assert legend(soup) == ['1 line found', '1 missing', '2 to check', '12 parts lent, not asked']
    assert not soup.select('#legend a')


def test_the_card_asks_for_the_rest_and_names_the_destination():
    card = drawn(check_state()).select_one('#stage .chk-card')
    assert words(card.h2) == 'Part line 3 of 4' and words(card.select_one('.chk-need')) == '4'
    assert '8 in the set · 4 lent to Highway Diner · Copy 1' in [words(p) for p in card.select('p')]


def test_a_line_with_all_parts_lent_has_no_step_and_says_so():
    soup = drawn(check_state())
    box = soup.select_one('#history [data-lent-stepless]')
    assert listed(box) == [('Plate 2 × 3', 'Light Gray · 3021 · to Harbour Crane', '3 lent')]
    assert words(box.p) == NO_STEP and not box.select('button')
    assert not soup.select('[data-token="p:13"]')


def test_the_end_lists_missing_damaged_and_lent_parts_with_the_way_to_the_donor_box():
    soup = drawn(check_state(finished=True))
    assert words(soup.select_one('#chk-big')) == '162 of 162 parts' and words(soup.select_one('#chk-tag')) == 'Check finished'
    assert legend(soup) == ['160 found, 3 of them damaged', '2 missing', '12 lent ›']
    assert soup.select_one('#legend a')['href'] == DONOR_URL
    end = soup.select_one('#stage [data-check-end]')
    assert [words(h) for h in end.select('h3')] == ['Missing · 2 parts', 'Damaged · 3 parts', 'Lent · 12 parts']
    assert listed(end) == [
        ('Brick 1 × 1', 'Red · 3005', '2 of 18 missing'), ('Brick 1 × 8', 'White · 3008', '3 of 100 damaged'),
        ('Plate 1 × 6', 'Reddish Brown · 3666 · to Highway Diner', '4 lent'), ('Plate 2 × 3', 'Light Gray · 3021 · to Harbour Crane', '3 lent'),
        ('Tile 1 × 1 with Groove', 'Orange · 3070b · to loose stock', '4 lent'), ('Tile 1 × 1 with Groove', 'Orange · 3070b · to a deleted copy', '1 lent')]
    assert [(words(a), a['href']) for a in end.select('a')] == [('Show lent parts in the copy ›', DONOR_URL)]
    assert [words(a) for a in soup.select('#stage .actions a')] == ['Order missing parts', 'Back to the set']


def test_a_check_with_nothing_lent_ends_as_before():
    soup = drawn(check_state(finished=True, lent=False))
    assert legend(soup) == ['3 lines found', '1 missing', '0 to check']
    assert not soup.select('[data-check-end]') and '2 parts missing, 3 damaged' in [words(p) for p in soup.select('#stage p')]
    assert not drawn(check_state(lent=False)).select('[data-lent-stepless]')


def test_the_check_names_the_destinations_as_the_donor_box_does(monkeypatch):
    donor_data(monkeypatch)
    lendings = [dict(id=i, copy_part_id=part, item_id=part, color_id=1, quantity=n, to_kind='copy' if to else 'stock', to_copy_id=to, to_deleted=int(to == 'express'))
                for i, part, n, to in LENT]
    borrowed = dict(lendings[0], id=9, to_copy_id='copy-1')
    monkeypatch.setattr(lending, 'lendings_of', lambda db, copy_id: [*lendings, borrowed])
    lines = checker._lent_lines(Copies(), 'copy-1')
    assert [(r['token'], r['name'], r['quantity'], r['to'], r['to_copy']) for r in lines] == [
        ('p:11', 'Plate 1 × 6', 4, 'Highway Diner', 'Copy 1'), ('p:12', 'Brick Sloped 45° 2 × 2', 2, 'Highway Diner', 'Copy 1'),
        ('p:13', 'Plate 2 × 3', 3, 'Harbour Crane', 'Copy 1'), ('p:14', 'Plate 1 × 4', 1, 'Harbour Crane', 'Copy 1'),
        ('p:15', 'Tile 1 × 1 with Groove', 1, 'loose stock', None), ('p:16', 'Plate Round 4 × 4 with Pin Hole', 1, 'a deleted copy', None)]


def test_the_view_of_a_check_carries_the_lent_lines_also_without_a_step(coll, world):
    line, copy_id, _ = donor_line(coll)
    assert 'lent_lines' not in checker.view(coll.db, copy_id)
    lending.lend(coll.db, line, 4, to_loose=True)
    seen = checker.view(coll.db, copy_id)
    row = next(r for r in seen['rows'] if r['token'] == f'p:{line}')
    assert (row['quantity'], row['lent']) == (36, 4) and 'lent' not in seen
    assert [(r['token'], r['quantity'], r['to'], r['item_no']) for r in seen['lent_lines']] == [(f'p:{line}', 4, 'loose stock', row['item_no'])]
    lending.lend(coll.db, line, 36, to_loose=True)
    seen = checker.view(coll.db, copy_id)
    assert f'p:{line}' not in [r['token'] for r in seen['rows']] and seen['lent'] == 40
    assert [(r['token'], r['quantity']) for r in seen['lent_lines']] == [(f'p:{line}', 40)]


def test_the_end_card_has_the_words_of_the_end_of_the_check():
    counts = copy_row(found=160, lent=12)['progress']
    assert endcard.count_text(dict(counts, checked_damaged_pieces=3), None, (), 'incomplete') == '160 found, 3 of them damaged · 2 missing · 12 lent'
    assert endcard.count_text(dict(counts, damaged_pieces=0), None, (), 'incomplete') == '160 found · 2 missing · 12 lent'
    assert endcard.count_text(dict(counts, found=172, lent=0), None, (), 'incomplete') == '172 of 174 parts · 2 missing · 3 damaged'


def test_the_end_card_does_not_call_found_pieces_damaged_for_lines_still_to_check():
    counts = dict(copy_row(found=160, lent=12)['progress'], damaged_pieces=3, checked_damaged_pieces=0)
    assert endcard.count_text(counts, None, (), 'incomplete') == '160 found · 2 missing · 12 lent'


# ---------- the tag in Storage ----------

def shelf_with(coll, world, count):
    """A new storage with `count` copies of one set and no build state: (storage id, the copy ids in the order of the page)."""
    shelf, _ = ledger.storage_save(coll.db, None, 'Shelf A2 – Town')
    coll.sql("UPDATE copy SET storage_id=?,build_state=NULL,completeness='incomplete' WHERE id=?", (shelf, world.copy_a))
    add_copies(coll, world, count - 1)
    return shelf, [r['id'] for r in ledger.storage_detail(coll.db, shelf)['rows']]


def add_copies(coll, world, count):
    """More copies like `copy_a`, in its storage. Every column is taken over, so the row keeps the table's checks (an inventory source goes
    with its version); only an optional column that must be unique stays empty."""
    unique = set()
    for index in coll.db.execute('PRAGMA main.index_list(copy)').fetchall():
        if index[2]:
            unique |= {r[2] for r in coll.db.execute(f'PRAGMA main.index_info("{index[1]}")').fetchall()}
    columns = coll.db.execute('PRAGMA main.table_info(copy)').fetchall()
    names = ','.join(f'"{r[1]}"' for r in columns if r[1] != 'id' and (r[3] or r[1] not in unique))
    for _ in range(count):
        coll.sql(f'INSERT INTO copy(id,{names}) SELECT ?,{names} FROM copy WHERE id=?', (str(uuid.uuid4()), world.copy_a))


def storage_tags(client, shelf):
    """The build state tags of each copy on the page of a storage: {copy id: [words]}. The dashed "No part list" is not one."""
    with client.application.test_request_context('/'):
        address = client.application.url_for('web.bw_storages', identifier=shelf)
    response = client.get(address)
    assert response.status_code == 200
    copies = BeautifulSoup(response.data, 'html.parser').select('.stile .st-copy')
    return {json.loads(c.select_one('[data-selection]')['data-selection'])['id']: [words(t) for t in c.select('.tag') if 'dash' not in t['class']] for c in copies}


def test_storage_shows_the_state_of_each_copy_beside_its_number(coll, world, client):
    shelf, (first, second, third, fourth) = shelf_with(coll, world, 4)
    coll.sql("UPDATE copy SET build_state='parted_out' WHERE id=?", (first,))
    coll.sql("UPDATE copy SET build_state='disassembled' WHERE id=?", (second,))
    coll.sql("UPDATE copy SET completeness='sealed' WHERE id=?", (fourth,))
    assert storage_tags(client, shelf) == {first: ['#1 Parted out'], second: ['#2 Disassembled'], third: [], fourth: ['Sealed']}


@pytest.mark.parametrize('state,tags', [(None, []), ('built', ['Built']), ('in_progress', ['Build in progress']), ('parted_out', ['Parted out'])])
def test_the_only_copy_of_a_set_in_storage_has_its_tag_without_a_number(coll, world, client, state, tags):
    shelf, (only,) = shelf_with(coll, world, 1)
    coll.sql('UPDATE copy SET build_state=? WHERE id=?', (state, only))
    assert storage_tags(client, shelf) == {only: tags}


def storage_queries(db, shelf):
    """The Storage page projection and the number of statements it takes, once an earlier read has filled any cache."""
    ledger.storage_view(db, shelf)
    seen = []
    db.set_trace_callback(seen.append)
    try:
        view = ledger.storage_view(db, shelf)
    finally:
        db.set_trace_callback(None)
    return view, len(seen)


def test_storage_takes_the_same_number_of_queries_for_many_copies(coll, world):
    shelf, _ = shelf_with(coll, world, 1)
    coll.sql("UPDATE copy SET build_state='disassembled' WHERE id=?", (world.copy_a,))
    few, before = storage_queries(coll.db, shelf)
    add_copies(coll, world, 8)
    many, after = storage_queries(coll.db, shelf)
    assert [len(v['sets']) for v in (few, many)] == [1, 9]
    assert [c['build_state'] for c in many['set_tiles'][0]['copies']] == ['disassembled'] * 9
    assert before > 0 and after == before


# ---------- the note of the bulk bar ----------

ONE_AT_A_TIME = 'Parted out: one copy at a time, on the page of the set.'
CHANGE = "const change=value=>{const field=$('[data-bc-bulk-field]');field.value=value;field.fire('change');};const note=()=>{const p=$('[data-bc-bulk-note]');return [p.textContent,p.hidden];};"


def bulk_bar(*statuses):
    """The Sets list with one ticked row per status and the bar for several copies."""
    rows = ''.join(f"<article data-bc-row data-record='{json.dumps(dict(id=i, name='Set', status=[status], selected=True))}'></article>" for i, status in enumerate(statuses))
    html = f'''<div id="bw-collection" data-type="S" data-editable="true" data-save-url="/collection/save/ACTION" data-csrf="t"><div data-bc-list>
        <div data-bc-rows>{rows}</div>
        <div data-bc-selection-bar><label>Change<select data-bc-bulk-field><option value="storage_id">Storage</option><option value="condition">Condition</option></select></label>
        <label>Value<select data-bc-bulk-value></select></label></div>
        <script type="application/json" data-bc-bulk-options>{{"storages":[],"lots":[]}}</script></div></div>'''
    return BeautifulSoup(html, 'html.parser').div


def test_the_bulk_note_says_parted_out_goes_one_copy_at_a_time():
    seen = play(bulk_bar('sealed', 'incomplete'), CHANGE + "change('build_state');out.chosen=note();out.values=$('[data-bc-bulk-value]').querySelectorAll('option').map(o=>o.textContent);"
                "change('condition');out.other=note();change('build_state');out.again=note();")
    text = '1 sealed copy will be skipped.\n' + ONE_AT_A_TIME
    assert seen['chosen'] == [text, False] and seen['again'] == [text, False]
    assert seen['other'] == ['', True]
    assert seen['values'] == ['Not set', 'Built', 'In progress', 'Disassembled']


def test_the_bulk_note_stays_hidden_without_a_sealed_copy():
    seen = play(bulk_bar('incomplete'), CHANGE + "change('build_state');out.note=note();")
    assert seen['note'] == ['', True]
