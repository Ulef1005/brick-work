const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const scripts=(...names)=>names.map(name=>fs.readFileSync('static/web/toni/'+name,'utf8')).join('\n');
const sandbox={window:{},document:{querySelector:()=>null}};
vm.runInNewContext(scripts('bw-request.js','widths.js','bw-storage.js'),sandbox);
const {plan,match,LIMIT}=sandbox.window.BrickStorage;
const make=(key,n,prefix)=>({key,items:Array.from({length:n},(_,i)=>({name:`${prefix} ${i}`,number:`${key}${i}`,colour:i%2?'Black':'Blue',need:String(i),rank:i}))});
const groups=[make('set',4,'Castle'),make('figure',6,'Knight'),make('part',18,'Brick')];
// Collapsed: each group shows LIMIT rows and reports what the button will reveal.
let result=plan(groups);
assert.equal(LIMIT,5);
assert.deepEqual(result.map(r=>r.shown.length),[4,5,5]);
assert.deepEqual(result.map(r=>r.more),[0,1,13]);
assert.equal(result[2].total,18);
// Expanding one group shows all of it and leaves the others collapsed.
result=plan(groups,{expanded:['part']});
assert.deepEqual(result.map(r=>r.shown.length),[4,5,18]);
// A search is never truncated, and matches name, number and colour.
result=plan(groups,{query:'brick 1'});
assert.deepEqual(result.map(r=>r.matches.length),[0,0,9]);
assert.equal(result[2].shown.length,9);
assert.equal(plan(groups,{query:'black'})[1].matches.length,3);
assert.equal(match({name:'Police Officer',number:'cty0001'},'CTY'),true);
// The kind filter keeps one group.
result=plan(groups,{kind:'figure'});
assert.deepEqual(result.map(r=>r.matches.length),[0,6,0]);
// Sort by count puts the biggest first and keeps saved order on ties.
result=plan(groups,{sort:'need'});
assert.equal(result[2].shown[0].need,'17');
result=plan(groups,{sort:'rank'});assert.equal(result[2].shown[0].rank,0);
// Nothing matching leaves every group empty.
assert.equal(plan(groups,{query:'zzz'}).every(r=>r.matches.length===0),true);
// Checked items survive a search or filter that no longer matches them, and a move would carry them.
const sel=make('set',4,'Castle');sel.items[0].checked=true;sel.items[1].checked=true;
for(const opts of [{query:'castle 3'},{query:'zzz'},{kind:'figure'}]){
  const [r]=plan([sel,make('figure',2,'Knight')],opts);
  assert.equal(r.shown.includes(sel.items[0])&&r.shown.includes(sel.items[1]),true,JSON.stringify(opts));
}
const [one]=plan([sel],{query:'castle 3'});
assert.equal(one.shown.map(i=>i.name).join(),'Castle 3,Castle 0,Castle 1');
assert.equal(one.matches.length,1);
const big=make('part',18,'Brick');big.items[17].checked=true;
assert.equal(plan([big])[0].shown.includes(big.items[17]),true);
// Links inside a row keep working outside select mode; the row itself still swallows the click.
const link={closest:s=>s==='a'?{}:null},plain={closest:()=>null};
assert.equal(sandbox.window.BrickStorage.blocksClick(false,link),false);
assert.equal(sandbox.window.BrickStorage.blocksClick(false,plain),true);
assert.equal(sandbox.window.BrickStorage.blocksClick(true,plain),false);
// The count and the empty state follow what is shown: a kept selection is one item, not "0 items".
const kept=make('set',3,'Castle');kept.items[1].checked=true;
assert.equal(sandbox.window.BrickStorage.shownCount(plan([kept],{query:'zzz'})),1);
assert.equal(sandbox.window.BrickStorage.shownCount(plan([make('set',3,'Castle')],{query:'zzz'})),0);
// A checked lot checks and disables its in-storage parts, and the summary says what moves.
const {carry,moveSummary}=sandbox.window.BrickStorage;
const rows=[{entity:'lot',id:'L1',lot:'',kind:'part',checked:true},{entity:'stock',id:'a',lot:'L1',kind:'part',checked:false},{entity:'stock',id:'b',lot:'L1',kind:'part',checked:false},{entity:'stock',id:'c',lot:'',kind:'part',checked:false}];
carry(rows);
assert.deepEqual(rows.map(r=>[r.checked,Boolean(r.disabled)]).join('|'),'true,false|true,true|true,true|false,false');
assert.equal(moveSummary(rows.filter(r=>r.checked)),'1 lot · 2 parts');
rows[0].checked=false;carry(rows);
assert.equal(rows.some(r=>r.checked||r.disabled),false);
assert.equal(moveSummary([{entity:'copy'},{entity:'copy'},{entity:'stock',kind:'figure'},{entity:'stock',kind:'other'}]),'2 sets · 1 figure · 1 other item');
assert.equal(moveSummary([]),'0 items');
console.log('Storage runtime passed');
// #1786, #1792: the Storage page's saves run in bw-ledger.js; a failure is said in the shared words and the typed name stays.
class Node {
  constructor(){this.events={};this.dataset={};this.nodes={};this.groups={};this.hidden=false;this.disabled=false;this.textContent='';this.value='';}
  addEventListener(name,fn){(this.events[name]??=[]).push(fn);}
  querySelector(s){return this.nodes[s] || null;}
  querySelectorAll(s){return this.groups[s] || [];}
  closest(){return this.form || null;}
  setAttribute(){}
  removeAttribute(){}
  replaceChildren(){}
  async trigger(name){for(const fn of this.events[name] || [])await fn({preventDefault(){},currentTarget:this});}
}
const page=new Node(),message=new Node(),form=new Node(),button=new Node(),status=new Node(),name=new Node(),undo=new Node();
const find=new Node(),findForm=new Node(),findStatus=new Node(),query=new Node();
name.value='Shelf 3';form.dataset={action:'save',context:'{}'};form.nodes={'[data-form-message]':status};form.groups={button:[button]};
undo.dataset={undoEvent:'42'};
query.value='3004';find.form=findForm;findForm.elements={item_type:{value:'P'}};findForm.nodes={'[data-form-message]':findStatus,'[data-catalogue-results]':new Node(),'[data-catalogue-query]':query};
page.dataset={url:'/workbench/storage/action/ACTION',searchUrl:'/manage/add/search',csrf:'token'};page.nodes={'[data-message]':message};
page.groups={'form[data-action]':[form],'[data-undo-event]':[undo],'[data-catalogue-search]':[find]};
const doc=new Node();doc.querySelector=()=>page;
const sent=[];let reply,reloads=0;
vm.runInNewContext(scripts('formatting.js','bw-request.js','widths.js','bw-ledger.js'),{window:{},document:doc,URLSearchParams,
  FormData:class {*[Symbol.iterator](){yield ['name',name.value];}},
  location:{hash:'',href:'/workbench/storage',assign(){throw Error('no navigation after a failure');},reload(){reloads++;}},
  fetch:(url,options)=>{sent.push({url,body:options.body});return reply();}});
const offline=async()=>{throw new TypeError('Failed to fetch');};
const broken=async()=>({ok:false,status:500,json:async()=>{throw new SyntaxError('Unexpected token <');}});
const answer=(code,body)=>async()=>({ok:code<400,status:code,json:async()=>body});
const once='It is not certain whether this was saved. Check in a new tab; what you typed stays here.';
(async()=>{
  reply=offline;await find.trigger('click');
  assert.equal(findStatus.textContent,'No connection. Try again.');assert.equal(find.disabled,false);assert.equal(query.value,'3004');
  for(const [respond,text] of [[offline,'No connection. '+once],[broken,'Something went wrong on the server. '+once],[answer(400,{message:'Received quantity changed'}),'Received quantity changed']]){
    reply=respond;await form.trigger('submit');
    assert.equal(status.textContent,text);assert.equal(message.textContent,text);
    assert.equal(button.disabled,false,text);assert.equal(name.value,'Shelf 3',text);
  }
  assert.equal(sent.at(-1).url,'/workbench/storage/action/save');assert.deepEqual(JSON.parse(sent.at(-1).body),{name:'Shelf 3',csrf_token:'token'});
  reply=offline;await undo.trigger('click');
  assert.equal(message.textContent,'No connection. It is not certain whether this was undone. Press Undo again.');assert.equal(undo.disabled,false);assert.equal(reloads,0);
  reply=answer(200,{message:'Undone'});await undo.trigger('click');assert.equal(message.textContent,'Undone');assert.equal(reloads,1);
  console.log('Storage failure words for search, save and Undo passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
