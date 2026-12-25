"""The donor boxes of the Matchmaker (#1827): the real page on a real test database, and the page's script against stand-ins. Invented data, no network."""
import json
from pathlib import Path
import subprocess

from bs4 import BeautifulSoup

from brickwork.core import ledger
from tests import rendered
from tests.app4 import app4, client, coll, csrf, pair  # noqa: F401  (fixtures)
from tests.test_lend_and_return_1823 import copy_rows, events, lend, make_borrower, make_donor, missing_of, set_name, state
from tests.test_lending_guards_1822 import plate_row
from tests.test_lent_parts_1821 import PLATE

ROOT = Path(__file__).resolve().parents[1]
PATH = '/workbench/matcher'


def donor(coll, missing=0, storage=None):
    """A donor with `12 - missing` white plates. Returns `(copy id, line id)`."""
    cid, line = make_donor(coll)
    coll.sql('UPDATE copy_part SET checked=1 WHERE copy_id=? AND retired_at IS NULL', (cid,))
    if missing:
        coll.mark(cid, *PLATE, missing=missing, checked=1)
    if storage:
        storage_id, _ = ledger.storage_save(coll.db, None, storage)
        coll.sql('UPDATE copy SET storage_id=? WHERE id=?', (storage_id, cid))
    return cid, line


def page(client, url=PATH):
    response = client.get(url)
    assert response.status_code == 200, response.text[-500:]
    return BeautifulSoup(response.text, 'html.parser'), response.text


def group_of(document, cid):
    return document.select_one(f'article[data-copy-id="{cid}"]')


def text_of(node):
    return ' '.join(node.get_text().split())


def test_loose_rows_come_before_the_donor_boxes_and_the_larger_donor_first(coll, client):
    donor(coll, missing=10)
    donor(coll, storage='Syn Shelf A2')
    borrower, _ = make_borrower(coll)
    plate_row(coll, 1)
    document, _ = page(client)
    group = group_of(document, borrower)

    line, = group.select('.bw-line')
    forms = line.select('form[data-action="transfer"], form[data-lend]')
    assert [f.has_attr('data-lend') for f in forms] == [False, True, True]
    assert [f.select_one('[data-have]').get_text() for f in forms[1:]] == ['12', '2']
    assert [f.select_one('[name=quantity]')['value'] for f in forms] == ['1', '2', '1']       # the first donor covers the rest, so the second opens at 1
    assert text_of(line.select_one('.bw-line-need')) == 'needs 3 · 1 loose · 14 in donors'

    box = forms[1]
    who, sentence = [text_of(p) for p in box.select('.bw-donor > p')]
    assert who == f'{box["data-lender"]} · donor, 12 available · Syn Shelf A2'
    assert box['data-lender'].startswith(f'{set_name(coll, borrower)} · Copy ')
    assert sentence == f'Marks 2 parts as lent to {box["data-borrower"]}.'
    assert box['data-borrower'].startswith(f'{set_name(coll, borrower)} · Copy ')
    assert box['data-lender'] != box['data-borrower']
    button = box.select_one('button[data-follow="Lend"]')
    assert button.get_text() == 'Lend 2'
    assert button['aria-label'].startswith('Lend 2 × ') and ' from ' in button['aria-label'] and ' x ' not in button['aria-label']
    assert not box.select('[value="take"]')
    assert text_of(document.select_one('.bw-matcher-intro')) == 'Loose stock first, then donor copies'


def test_without_a_donor_the_page_is_as_before(coll, client):
    borrower, _ = make_borrower(coll)
    plate_row(coll, 1)
    document, _ = page(client)
    group = group_of(document, borrower)

    assert not document.select('[data-lend], .bw-line')
    assert 'in donors' not in text_of(group) and 'from donors' not in text_of(group)
    assert 'Needs 3 · have 1' in text_of(group)
    assert text_of(document.select_one('.bw-matcher-intro')) == 'Loose stock finds, set detail takes'


def test_the_head_line_counts_the_donor_part(coll, client):
    donor(coll)
    borrower, _ = make_borrower(coll)
    plate_row(coll, 1)
    group = group_of(page(client)[0], borrower)
    assert 'covers 3 of 3 missing · 2 from donors' in text_of(group.select_one('.bartxt'))


def test_lend_through_the_route_keeps_the_donor_line_and_undo_restores(coll, client):
    source, _ = donor(coll)
    borrower, to_line = make_borrower(coll)
    token = csrf(client)
    box = group_of(page(client)[0], borrower).select_one('form[data-lend]')
    data = dict(json.loads(box['data-identity']), quantity=3, csrf_token=token)
    before, donor_lines = state(coll), copy_rows(coll, source)[1]

    response = client.post('/workbench/save/lend', json=data)

    assert response.status_code == 200, response.json
    assert missing_of(coll, to_line) == 0
    assert copy_rows(coll, source)[1] == donor_lines
    undone = client.post('/workbench/save/undo', json=dict(csrf_token=token, event_id=response.json['event_id']))
    assert undone.status_code == 200, undone.json
    assert state(coll) == before


def test_a_stale_lend_says_how_many_are_left_and_writes_nothing(coll, client):
    _, line = donor(coll)
    _, to_line = make_borrower(coll)
    token = csrf(client)
    lend(coll, line, 11, to_loose=True)
    before, count = state(coll), events(coll)

    response = client.post('/workbench/save/lend', json=dict(copy_part_id=line, to_copy_part_id=to_line, quantity=3, csrf_token=token))

    assert response.status_code == 409 and response.json['left'] == 1
    assert (state(coll), events(coll)) == (before, count)


def test_the_search_comes_from_the_address(coll, client):
    donor(coll)
    make_borrower(coll)
    assert page(client, PATH + '?q=99105-1')[0].select_one('#bw-workbench')['data-q'] == '99105-1'
    assert not page(client)[0].select_one('#bw-workbench').has_attr('data-q')


def test_a_set_name_with_a_bracket_is_escaped(coll, client):
    donor(coll)
    borrower, _ = make_borrower(coll)
    coll.sql('UPDATE item SET name=? WHERE id=(SELECT item_id FROM copy WHERE id=?)', ('Syn <Cutter>', borrower))
    document, html = page(client)
    box = group_of(document, borrower).select_one('form[data-lend]')

    assert '<Cutter>' not in html
    assert box['data-borrower'].startswith('Syn <Cutter> · ')
    assert f'as lent to {box["data-borrower"]}.' in text_of(box)


RUNTIME = r"""
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=['widths','bw-request','formatting','bw-workbench'].map(n=>fs.readFileSync(`static/web/toni/${n}.js`,'utf8')).join('');
class Node {
 constructor(){this.events={};this.dataset={};this.value='';this.hidden=false;this.disabled=false;this.textContent='';this.children=[];this.attributes={};}
 addEventListener(name,fn){this.events[name]=fn;}
 querySelector(selector){return this.nodes?.[selector] || null;}
 querySelectorAll(selector){return this.groups?.[selector] || [];}
 setAttribute(key,value){this.attributes[key]=value;}
 append(...nodes){this.children.push(...nodes);}
 prepend(...nodes){this.children.unshift(...nodes);}
 replaceChildren(...nodes){this.children=nodes;}
 async trigger(name='click'){return this.events[name]?.({preventDefault(){}});}
}
const stored=new Map(),sessionStorage={getItem:k=>stored.has(k)?stored.get(k):null,setItem:(k,v)=>stored.set(k,v),removeItem:k=>stored.delete(k)};
let answer,reloads=0;const calls=[];
function run(root,storage=sessionStorage){
 const doc=new Node();doc.querySelector=()=>root;doc.createElement=()=>new Node();
 vm.runInNewContext(source,{window:{sessionStorage:storage},document:doc,location:{reload(){reloads++;}},fetch:async(url,options)=>{calls.push({url,data:JSON.parse(options.body)});return answer();}});
}
const reply=(status,body)=>()=>({ok:status<300,status,json:async()=>body});
function page(q){
 const root=new Node();root.dataset={mode:'matcher',csrf:'token',url:'/workbench/save/ACTION'};if(q)root.dataset.q=q;
 const undo=new Node();root.nodes={'[data-message]':new Node(),'[data-undo]':undo};
 const form=new Node(),input=new Node(),error=new Node(),have=new Node(),count=new Node(),noun=new Node(),button=new Node(),minus=new Node(),plus=new Node();
 input.value='4';input.max='4';form.elements={quantity:input};
 form.dataset={identity:'{"copy_part_id":7,"to_copy_part_id":9}',part:'Plate 1 × 6',borrower:'Highway <Diner> · Copy 1',lender:'Fishing Cutter · Copy 1'};
 button.dataset={follow:'Lend',about:'Plate 1 × 6 from Fishing Cutter, Copy 1'};
 minus.dataset={countStep:'-1'};plus.dataset={countStep:'1'};minus.closest=plus.closest=input.closest=()=>form;
 form.nodes={'[data-lend-error]':error,'[data-have]':have};
 form.groups={'[data-count-label]':[count],'[data-noun]':[noun],'[data-follow]':[button],button:[minus,button,plus]};
 form.closest=()=>({dataset:{copyId:'c1'}});
 root.groups={'form[data-lend]':[form],'[data-count-step]':[minus,plus],'[data-count-input]':[input]};
 return {root,undo,form,input,error,have,count,noun,button,minus,plus};
}
(async()=>{
 const p=page();run(p.root);
 await p.minus.trigger();assert.equal(p.button.textContent,'Lend 3');assert.equal(p.count.textContent,3);
 await p.plus.trigger();await p.plus.trigger();assert.equal(p.button.textContent,'Lend 4');
 answer=reply(409,{message:'short',left:2});await p.form.trigger('submit');
 assert.equal(calls[0].url,'/workbench/save/lend');assert.deepEqual(calls[0].data,{copy_part_id:7,to_copy_part_id:9,quantity:4,csrf_token:'token'});
 assert.equal(p.error.textContent,'Not lent: only 2 of these parts are left in Fishing Cutter · Copy 1.');
 assert.equal(Number(p.input.value),2);assert.equal(p.button.textContent,'Lend 2');assert.equal(p.count.textContent,2);assert.equal(p.have.textContent,'2');assert.equal(p.button.disabled,false);
 assert.equal(p.button.attributes['aria-label'],'Lend 2 × Plate 1 × 6 from Fishing Cutter, Copy 1');
 answer=reply(400,{message:'Choose one place to lend to'});await p.form.trigger('submit');assert.equal(p.error.textContent,'Choose one place to lend to');
 answer=reply(409,{message:'short',left:0});await p.form.trigger('submit');
 assert.equal(p.error.textContent,'Not lent: these parts are no longer in Fishing Cutter · Copy 1.');assert.equal(p.button.disabled,true);assert.equal(reloads,0);assert.equal(stored.size,0);

 const q=page();run(q.root);answer=reply(200,{message:'Saved',event_id:42});await q.form.trigger('submit');assert.equal(reloads,1);
 const after=page();run(after.root);
 const box=after.root.children[0],[text,undo]=box.children;
 assert.equal(text.children[0].textContent,'4 × Plate 1 × 6 lent to Highway <Diner> · Copy 1.');
 assert.equal(text.children[1],' Taken from Fishing Cutter · Copy 1.');
 assert.equal(undo,after.undo);assert.equal(undo.hidden,false);assert.equal(stored.size,0);
 answer=reply(200,{message:'Undone'});await undo.trigger();await new Promise(setImmediate);
 assert.equal(calls.at(-1).url,'/workbench/save/undo');assert.equal(calls.at(-1).data.event_id,42);

 // Saved, but the browser keeps no storage: the message shows, and the form stays off so that nothing is lent twice.
 const r=page();run(r.root,{getItem:()=>null,setItem(){throw new Error('denied');},removeItem(){}});
 answer=reply(200,{message:'Saved',event_id:43});await r.form.trigger('submit');
 assert.equal(r.root.children.length,1);assert.equal(r.button.disabled,true);assert.equal(r.input.disabled,true);assert.equal(q.button.disabled,true);

 // ?q= fills the field and filters.
 const root=new Node(),list=new Node(),container=new Node(),search=new Node(),filter=new Node(),sort=new Node(),chips=new Node();
 root.dataset={mode:'matcher',q:'99105-1'};list.dataset={list:'matches'};sort.value='rank';filter.options=[{},{}];
 const cards=['99105-1','10210-1'].map(number=>{const card=new Node();card.dataset={name:'Syn set',number};return card;});
 container.groups={'[data-row]':cards};
 list.nodes={'[data-rows]':container,'[data-search]':search,'[data-filter]':filter,'[data-sort]':sort,'[data-chips]':chips};
 root.groups={'[data-list]':[list]};run(root);
 assert.equal(search.value,'99105-1');assert.deepEqual(cards.map(c=>c.hidden),[false,true]);
})().catch(error=>{console.error(error);process.exitCode=1;});
"""


def test_the_script_lends_drops_the_count_and_takes_the_search(tmp_path):
    rendered.need_node()
    script = tmp_path / 'donors_runtime.cjs'
    script.write_text(RUNTIME, encoding='utf-8')
    result = subprocess.run(['node', str(script)], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
