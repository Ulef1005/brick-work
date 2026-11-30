/* 12n plan pages: tabs and search filter rows, the main button counts ticks, conflicts stay in their card. */
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Node{constructor(dataset={}){this.dataset=dataset;this.events={};this.attrs={};this.hidden=false;this.textContent='';this.checked=false;this.value='';this.disabled=false;}
 addEventListener(k,f){this.events[k]=f;}setAttribute(k,v){this.attrs[k]=String(v);}getAttribute(k){return this.attrs[k]??null;}}
const rows=[['add','10001-1 Galaxy'],['add','10002-1 Castle'],['differs','10003-1 Train'],['conflict','10004-1 Ship']].map(([s,n])=>new Node({state:s,name:n}));
const ticks=[new Node(),new Node(),new Node()];ticks[0].checked=true;ticks[1].checked=true;
const tabs=['all','add','differs'].map(v=>new Node({syTab:v}));
const search=new Node(),submit=new Node({syVerb:'Pull'}),total=new Node();
const form=new Node();
form.querySelectorAll=s=>s==='[data-sy-row]'?rows:s==='[data-sy-tab]'?tabs:s==='[data-sy-tick]:checked'?ticks.filter(t=>t.checked):[];
form.querySelector=s=>({'[data-sy-search]':search,'[data-sy-submit]':submit,'[data-sy-total]':total,'[data-sy-requests]':null})[s]||null;
const document={querySelectorAll:s=>s==='[data-sy-plan]'?[form]:[]};
vm.runInNewContext(fs.readFileSync('static/web/toni/bw-sync.js','utf8'),{document,setTimeout});
assert.equal(submit.textContent,'Pull 2 changes');assert.equal(submit.disabled,false);
ticks[0].checked=false;ticks[1].checked=false;form.events.change();
assert.equal(submit.textContent,'Pull');assert.equal(submit.disabled,true);
submit.dataset.syMarks='';form.events.change();   // #531: rows that already match keep the button usable with nothing ticked
assert.equal(submit.textContent,'Pull');assert.equal(submit.disabled,false);
delete submit.dataset.syMarks;
tabs[2].events.click();
assert.deepEqual(rows.map(r=>r.hidden),[true,true,false,false]);
assert.equal(tabs[2].getAttribute('aria-pressed'),'true');assert.equal(tabs[0].getAttribute('aria-pressed'),'false');
tabs[0].events.click();search.value='castle';search.events.input();
assert.deepEqual(rows.map(r=>r.hidden),[true,false,true,false]);
console.log('Sync plan: tabs, search, tick count and conflict card passed');
const boSends=[new Node({syCalls:'1'}),new Node({syLookup:'4'}),new Node()];
boSends[0].checked=true;boSends[1].checked=true;
const boRequests=new Node(),boReads=new Node(),boSendsTotal=new Node(),boForm=new Node();
boForm.dataset.syDirection='run';
boForm.querySelectorAll=s=>({'[data-sy-row]':[],'[data-sy-tab]':[],'[data-sy-tick]:checked':[],'[data-sy-listpick]':[],'[data-sy-send]:checked':boSends.filter(b=>b.checked)})[s]||[];
boForm.querySelector=s=>({'[data-sy-search]':null,'[data-sy-submit]':null,'[data-sy-total]':null,'[data-sy-requests]':boRequests,'[data-sy-reads]':boReads,'[data-sy-sends]':boSendsTotal,'[data-sy-calls]':boSends[0]})[s]||null;
vm.runInNewContext(fs.readFileSync('static/web/toni/bw-sync.js','utf8'),{document:{querySelectorAll:s=>s==='[data-sy-plan]'?[boForm]:[]},setTimeout});
assert.equal(boRequests.textContent,'5');assert.equal(boReads.textContent,'4');assert.equal(boSendsTotal.textContent,'1');
boSends[1].checked=false;boForm.events.change();
assert.equal(boRequests.textContent,'1');assert.equal(boReads.textContent,'0');assert.equal(boSendsTotal.textContent,'1');
const poRequests=new Node(),poReads=new Node(),poSends=new Node(),poForm=new Node();
poRequests.textContent='3';poReads.textContent='1';poSends.textContent='2';
poForm.dataset.syDirection='run';
poForm.querySelectorAll=()=>[];
poForm.querySelector=s=>({'[data-sy-requests]':poRequests,'[data-sy-reads]':poReads,'[data-sy-sends]':poSends})[s]||null;
vm.runInNewContext(fs.readFileSync('static/web/toni/bw-sync.js','utf8'),{document:{querySelectorAll:s=>s==='[data-sy-plan]'?[poForm]:[]},setTimeout});
assert.equal(poRequests.textContent,'3');assert.equal(poReads.textContent,'1');assert.equal(poSends.textContent,'2');
console.log('Brick Owl pull-only preview: server numbers kept');
console.log('Brick Owl calls: lookup and call weighting passed');
