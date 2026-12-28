// #1957: the select mode, the Edit sheet, Archive and the line after Undo, with the real bw-collection.js and bw-bulk-edit.js on a small stand-in for the DOM.
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=name=>fs.readFileSync('static/web/toni/'+name+'.js','utf8');
const tick=()=>new Promise(resolve=>setImmediate(resolve));

class Node {
 constructor(){this.events={};this.dataset={};this.nodes={};this.groups={};this.children=[];this.value='';this.hidden=false;this.disabled=false;this.style={};this.options=[];this.tagName='DIV';this.own='';this.selectedIndex=0;}
 get textContent(){return this.own+this.children.map(n=>n.textContent).join('');}
 set textContent(value){this.own=String(value);this.children=[];}
 addEventListener(n,f){this.events[n]=f;}
 matches(s){return s.split(',').some(selector=>{const m=selector.match(/^\[data-([a-z-]+)\]$/);return m?Object.hasOwn(this.dataset,m[1].replace(/-([a-z])/g,(_,c)=>c.toUpperCase())):selector.startsWith('.')?String(this.className||'').split(' ').includes(selector.slice(1)):this.tagName===selector.toUpperCase();});}
 querySelector(s){return this.nodes[s]||this.querySelectorAll(s)[0]||null;}
 querySelectorAll(s){return this.groups[s]||this.children.flatMap(n=>[...(n.matches(s)?[n]:[]),...n.querySelectorAll(s)]);}
 closest(s){return this.matches(s)?this:this.parentElement?.closest(s);}
 append(...nodes){for(let n of nodes){if(typeof n==='string'){const text=new Node();text.own=n;n=text;}n.parentElement=this;this.children=this.children.filter(c=>c!==n);this.children.push(n);}}
 replaceChildren(...nodes){this.children=[];this.append(...nodes);}
 after(node){this.sibling=node;}
 setAttribute(k,v){this[k]=v;}
 getAttribute(k){return this[k];}
 removeAttribute(k){delete this[k];}
 hasAttribute(k){return k==='data-bc-main';}
 remove(){if(this.parentElement)this.parentElement.children=this.parentElement.children.filter(n=>n!==this);this.parentElement=null;}
 focus(){this.focused=true;}
 trigger(n='click',extra={}){return this.events[n]?.({preventDefault(){},currentTarget:this,target:this,...extra});}
}
const node=(nodes={},groups={},dataset={})=>Object.assign(new Node(),{nodes,groups,dataset});
const option=(value,textContent,dataset={})=>Object.assign(node({},{},dataset),{value,textContent});
const dialog=(nodes={},groups={})=>{const d=node(nodes,groups);d.showModal=()=>{d.open=true;};d.close=()=>{d.open=false;d.events.close?.();};return d;};

function column(key,values){
 const on=node(),control=node(),preview=node(),value=node();control.hidden=true;
 value.options=[option('','Choose',{placeholder:''}),option('','Not stored',{clear:''}),...values.map(v=>option(v,v))];
 return {field:node({'[data-bc-bulk-on]':on,'[data-bc-bulk-control]':control,'[data-bc-bulk-preview]':preview,'[data-bc-bulk-value]':value},{},{bcBulkField:key}),on,control,preview,value};
}
function flagField(key){
 const on=node(),control=node(),preview=node(),pick=node(),chips=node();control.hidden=true;
 pick.options=[option('','Choose a tag',{placeholder:''}),option('3','Vintage'),option('4','Gift')];
 const modes=['add','remove','replace'].map(v=>Object.assign(node(),{value:v,checked:v==='add'}));
 return {field:node({'[data-bc-bulk-on]':on,'[data-bc-bulk-control]':control,'[data-bc-bulk-preview]':preview,'[data-bc-bulk-pick]':pick,'[data-bc-bulk-chips]':chips},{'[data-bc-bulk-mode]':modes},{bcBulkField:key}),on,control,preview,pick,chips,modes};
}

const answer=(body,status=200)=>({ok:status<400,status,json:async()=>body});
const usual=data=>answer(data.preview?{event_id:null,message:'',rows:1,changed:1,fields:Object.keys(data.changes).map(field=>({field,changes:1,already:0,text:'The server says '+field}))}
 :{event_id:7,message:'4 lots of loose stock changed. Storage: Shelf.',split:true,undone:'4 lots of loose stock are as they were.',fields:[]});

// Records in reverse order of their numbers, so the shown order is not the page's order of records. Number 00 holds two ids.
function stockRows(count=25){
 return Array.from({length:count},(_,k)=>{const i=count-1-k;return {type:'P',name:'Part',number:String(i).padStart(2,'0'),colour:i===2||i===3?'Black':'White',entity:'stock',ids:i===0?['r0a','r0b']:['r'+i],quantity:1,in_sets:1};});
}

function load({rows=stockRows(),editable='true',pageSize=10,stored=new Map()}={}){
 const calls=[],state={reloads:0,respond:(url,data)=>usual(data)};
 const container=node({},{},{}),search=node(),records=node(),select=node(),scope=node({},{},{bcFilter:'stock',bcDefault:'loose'});
 scope.value='loose';
 const fieldNames=Object.keys(rows[0]);records.textContent=JSON.stringify({fields:fieldNames,rows:rows.map(r=>Object.fromEntries(fieldNames.map((k,i)=>[i,r[k]])))});
 const count=node(),pick=node(),capNote=node(),edit=node(),newLot=node(),archiveOpen=node(),moreOpen=node();capNote.hidden=true;
 const bar=node({'[data-bc-selected-count]':count,'[data-bc-pick]':pick,'[data-bc-cap-note]':capNote,'[data-bc-edit-open]':edit,'[data-bc-more-open]':moreOpen},{'[data-bc-needs-selection]':[newLot,archiveOpen,moreOpen]});bar.hidden=true;
 const list=node({'[data-bc-rows]':container,'[data-bc-records]':records,'[data-bc-search]':search,'[data-bc-selection-bar]':bar},{'[data-bc-select]':[select],'[data-bc-filter]':[scope]},{bcPageSize:String(pageSize)});
 list.append(container);
 const storage=column('storage_id',['shelf','box']),condition=column('condition',['new']),tags=flagField('tags');
 const title=node(),empty=node(),problem=node(),save=node(),closer=node(),archiveCloser=node();problem.hidden=true;save.disabled=true;
 const sheet=dialog({'[data-bc-bulk-title]':title,'[data-bc-bulk-empty]':empty,'[data-bc-bulk-error]':problem,'[data-bc-bulk-save]':save},{'[data-bc-bulk-field]':[storage.field,condition.field,tags.field],'[data-bw-close]':[closer]});
 const archiveTitle=node(),archiveWords=node(),archiveProblem=node(),archiveGo=node();archiveProblem.hidden=true;
 const archive=dialog({'[data-bc-archive-title]':archiveTitle,'[data-bc-archive-words]':archiveWords,'[data-bc-archive-error]':archiveProblem,'[data-bc-bulk-archive]':archiveGo},{'[data-bw-close]':[archiveCloser]});
 const moreSheet=dialog(),message=node(),undo=node();undo.hidden=true;
 const root=node({'[data-bc-message]':message,'[data-bc-undo]':undo,'#bc-bulk-edit':sheet,'#bc-delete-selection':archive},
  {'[data-bc-list]':[list],'[data-bc-archive-open]':[archiveOpen]},{saveUrl:'/collection/save/ACTION',csrf:'csrf',type:'P',editable,itemBase:'/collection/item/0',lotBase:'/collection/lot/LOT'});
 root.nodes['#bc-bulk-more']=moreSheet;
 const doc=node();doc.querySelector=s=>s==='#bw-collection'?root:null;doc.createElement=tag=>Object.assign(node(),{tagName:tag.toUpperCase()});
 const context={window:{addEventListener(){},scrollY:0},document:doc,sessionStorage:{getItem:k=>stored.get(k)||null,setItem:(k,v)=>stored.set(k,v),removeItem:k=>stored.delete(k)},
  location:{pathname:'/collection/P',search:'',reload(){state.reloads++;}},URLSearchParams,
  fetch:async(url,options)=>{const data=JSON.parse(options.body);calls.push({url,data});return state.respond(url,data);}};
 for(const script of ['widths','bw-request','formatting','bw-bulk-edit','bw-collection'])vm.runInNewContext(source(script),context);
 const boxes=()=>container.querySelectorAll('[data-bc-selected]');
 // A real click: the box flips, its click is heard, then `change`. On the label its own click comes first.
 const click=async(i,{shift=false,label=false}={})=>{const box=boxes()[i];if(label)list.trigger('click',{target:box.parentElement,shiftKey:shift});box.checked=!box.checked;list.trigger('click',{target:box,shiftKey:label?false:shift});await box.trigger('change');};
 const choose=async(column,index)=>{column.value.selectedIndex=index;await column.value.trigger('change');await tick();};
 const flip=async(field,on=true)=>{field.on.checked=on;await field.on.trigger('change');await tick();};
 return {api:context.window.BrickBulk,calls,state,container,search,select,scope,count,pick,capNote,edit,newLot,archiveOpen,moreOpen,bar,list,boxes,click,choose,flip,
  storage,condition,tags,sheet,title,empty,problem,save,archive,archiveTitle,archiveWords,archiveProblem,archiveGo,moreSheet,message,undo,stored,closer,archiveCloser};
}
const chosenIds=call=>[...call.data.ids].sort();

(async()=>{
 { // the nouns and the pure rules
  const {api}=load();
  assert.equal(api.LIMIT,500);
  assert.equal(api.counted(1,'copy'),'1 copy');assert.equal(api.counted(4,'copy'),'4 copies');
  assert.equal(api.counted(1,'stock'),'1 lot of loose stock');assert.equal(api.counted(4,'stock'),'4 lots of loose stock');
  const rows=[0,1,2].map(i=>({entity:'copy',ids:['a'+i,'b'+i],selected:false}));
  assert.equal(api.add(rows,rows,5),2,'the third tile does not fit');assert.deepEqual(rows.map(r=>r.selected),[true,true,false]);
  const state=api.barState({records:rows,result:rows,page:rows.slice(0,2),entity:'copy'});
  assert.equal(state.text,'4 copies selected');assert.equal(state.action,'all');assert.equal(state.label,'Select all 6 matching the filter');
  const sized=(...sizes)=>sizes.map(k=>({entity:'copy',ids:Array.from({length:k},(_,i)=>k+'-'+i),selected:false}));
  const capped=sized(499,2,1);api.add(capped,capped);
  assert.equal(api.barState({records:capped,result:capped,page:capped,entity:'copy'}).label,'Clear','the next row does not fit, so a press would select nothing');
  assert.equal(api.barState({records:[],result:[],page:[],entity:'copy'}).label,'','nothing to select, no link');
 }
 { // a dialog stays open while its save is on its way
  const page=load();let release,kept=0;const event={preventDefault(){kept++;}};
  await page.select.trigger();await page.click(1);await page.edit.trigger();await page.flip(page.storage);await page.choose(page.storage,2);
  page.sheet.trigger('cancel',event);assert.equal(kept,0,'Escape closes a sheet that saves nothing');
  page.state.respond=()=>new Promise(resolve=>{release=resolve;});
  for(const [dialog,go,closer] of [[page.sheet,page.save,page.closer],[page.archive,page.archiveGo,page.archiveCloser]]){
   kept=0;go.trigger();await tick();dialog.trigger('cancel',event);assert.equal(kept,1);assert.equal(closer.disabled,true);assert.equal(dialog.dataset.bcHeld,'','a click beside it is held too');
   release(answer({message:'No.'},400));await tick();await tick();
   dialog.trigger('cancel',event);assert.equal(kept,1,'free again after a refusal');assert.equal(closer.disabled,false);assert.equal(dialog.dataset.bcHeld,undefined);
  }
 }
 { // select page, all matching, Clear, shift range, pages, filter, In sets
  const page=load();
  const {count,pick,boxes,click,search,scope,container}=page;
  await page.select.trigger();assert.equal(page.bar.hidden,false);
  assert.equal(count.textContent,'0 lots of loose stock selected');assert.equal(pick.textContent,'Select page');
  assert.equal(page.edit.disabled,true);assert.equal(page.archiveOpen.disabled,true);
  await click(0);assert.equal(count.textContent,'2 lots of loose stock selected','ids, not rows');assert.equal(page.edit.disabled,false);
  await pick.trigger();assert.equal(count.textContent,'11 lots of loose stock selected');assert.equal(pick.textContent,'Select all 26 matching the filter');
  await pick.trigger();assert.equal(count.textContent,'All 26 lots of loose stock selected');assert.equal(pick.textContent,'Clear');
  await pick.trigger();assert.equal(count.textContent,'0 lots of loose stock selected');assert.equal(page.bar.hidden,false,'Clear keeps select mode on');
  assert.ok(boxes().every(b=>!b.checked));
  await click(2);await click(5,{shift:true,label:true});assert.equal(count.textContent,'4 lots of loose stock selected');
  assert.deepEqual(boxes().map(b=>b.checked),[false,false,true,true,true,true,false,false,false,false]);
  await click(3,{shift:true});assert.deepEqual(boxes().map(b=>b.checked).slice(2,6),[true,false,false,false],'a shift click that clears takes the range off');
  await click(5,{shift:true});assert.equal(count.textContent,'4 lots of loose stock selected');
  const next=()=>container.sibling.children[2],previous=()=>container.sibling.children[0];
  await next().trigger();assert.equal(count.textContent,'4 lots of loose stock selected');assert.ok(boxes().every(b=>!b.checked));
  await previous().trigger();assert.equal(boxes().filter(b=>b.checked).length,4);
  search.value='Black';await search.trigger('input');
  assert.equal(count.textContent,'4 lots of loose stock selected, 2 hidden by the filter');assert.equal(pick.textContent,'Clear');
  await page.edit.trigger();assert.equal(page.sheet.open,true);assert.equal(page.title.textContent,'Edit 4 lots of loose stock');assert.equal(page.title.focused,true,'the heading has the focus');
  await page.flip(page.storage);await page.choose(page.storage,2);
  assert.deepEqual(chosenIds(page.calls.at(-1)),['r2','r3','r4','r5'],'the hidden ids are in the request');
  search.value='';await search.trigger('input');assert.equal(count.textContent,'4 lots of loose stock selected');
  scope.value='sets';await scope.trigger('change');
  assert.equal(boxes().length,0,'no checkbox under In sets');assert.equal(count.textContent,'4 lots of loose stock selected, 4 hidden by the filter');
  scope.value='loose';await scope.trigger('change');assert.equal(boxes().filter(b=>b.checked).length,4);
  await page.select.trigger();assert.equal(page.bar.hidden,true);await page.select.trigger();assert.equal(count.textContent,'0 lots of loose stock selected');
 }
 { // no checkbox for a viewer
  assert.equal(load({editable:'false'}).boxes().length,0);
 }
 { // at most 500 ids, with the note
  const big=Array.from({length:3},(_,i)=>({type:'P',name:'Big',number:String(i),colour:'',entity:'stock',ids:Array.from({length:200},(_,n)=>i+'-'+n),quantity:200,in_sets:0}));
  const page=load({rows:big});
  await page.select.trigger();await page.pick.trigger();
  assert.equal(page.capNote.hidden,false);assert.equal(page.capNote.textContent,'One edit changes at most 500 lots of loose stock. The first 400 are selected.');
  assert.equal(page.capNote.children[0].textContent,'One edit changes at most 500 lots of loose stock.');
  assert.equal(page.count.textContent,'400 lots of loose stock selected');assert.equal(page.pick.textContent,'Clear');
  assert.deepEqual(page.boxes().map(b=>b.checked),[true,true,false]);
  await page.click(2);assert.equal(page.boxes()[2].checked,false,'the box that does not fit goes back');assert.equal(page.capNote.hidden,false);
  await page.click(0);assert.equal(page.capNote.hidden,true);
 }
 { // the sheet: only switched-on fields, the server's lines, late answers, refusals
  const page=load();const {storage,condition,tags,save,problem,calls,state}=page;
  await page.select.trigger();await page.pick.trigger();await page.edit.trigger();
  assert.equal(save.disabled,true);assert.equal(page.empty.hidden,false);assert.equal(calls.length,0);
  await page.flip(storage);assert.equal(storage.control.hidden,false);assert.equal(save.disabled,true,'on but nothing chosen');assert.equal(calls.length,0);
  await page.choose(storage,2);assert.equal(save.disabled,false);assert.equal(page.empty.hidden,true);
  assert.equal(calls.at(-1).url,'/collection/save/bulk-edit');assert.equal(calls.at(-1).data.preview,true);assert.equal(calls.at(-1).data.entity,'stock');
  assert.deepEqual(calls.at(-1).data.changes,{storage_id:'shelf'});assert.equal(storage.preview.textContent,'The server says storage_id');
  assert.equal(page.message.textContent,'','a preview shows no receipt');
  await page.choose(storage,1);assert.deepEqual(calls.at(-1).data.changes,{storage_id:''},'the clearing option is a choice');
  await page.flip(condition);assert.equal(save.disabled,true);assert.equal(condition.preview.textContent,'');
  await page.choose(condition,2);await page.flip(condition,false);assert.deepEqual(calls.at(-1).data.changes,{storage_id:''},'an off field is not sent');
  await page.flip(condition);assert.deepEqual(calls.at(-1).data.changes,{storage_id:'',condition:'new'},'off and on keeps its value');
  await page.flip(condition,false);await page.flip(tags);assert.equal(save.disabled,true);
  tags.pick.selectedIndex=1;await tags.pick.trigger('change');await tick();
  assert.equal(tags.pick.selectedIndex,0);assert.equal(tags.pick.options[1].disabled,true);
  assert.equal(tags.chips.children[0]['aria-label'],'Take Vintage off the list');assert.equal(tags.chips.children[0].textContent,'Vintage×');
  assert.deepEqual(calls.at(-1).data.changes.tags,{mode:'add',ids:['3']});assert.equal(save.disabled,false);
  await tags.chips.children[0].trigger();await tick();
  assert.equal(tags.chips.children.length,0);assert.equal(tags.pick.options[1].disabled,false);assert.equal(tags.pick.focused,true);assert.equal(save.disabled,true);
  tags.modes.forEach(m=>m.checked=m.value==='replace');await tags.modes[2].trigger('change');await tick();
  assert.deepEqual(calls.at(-1).data.changes.tags,{mode:'replace',ids:[]},'replace with none removes all');assert.equal(save.disabled,false);
  await page.flip(tags,false);
  let release;state.respond=()=>new Promise(resolve=>{release=resolve;});
  await page.choose(storage,2);assert.equal(storage.preview.textContent,'');
  state.respond=()=>answer({fields:[{field:'storage_id',text:'The newer line'}]});await page.choose(storage,3);
  release(answer({fields:[{field:'storage_id',text:'The older line'}]}));await tick();
  assert.equal(storage.preview.textContent,'The newer line');
  state.respond=()=>answer({message:'Choose another storage'},400);await page.choose(storage,2);
  assert.equal(problem.textContent,'Choose another storage');assert.equal(problem.hidden,false);assert.equal(save.disabled,false);
  state.respond=(url,data)=>usual(data);await page.choose(storage,3);assert.equal(problem.hidden,true);
  state.respond=()=>answer({message:'That storage is gone.'},400);await save.trigger();await tick();
  assert.equal(problem.textContent,'No loose stock was changed. That storage is gone.');assert.equal(problem.children[0].textContent,'No loose stock was changed.');
  assert.equal(page.sheet.open,true);assert.equal(storage.on.checked,true);assert.equal(storage.value.selectedIndex,3);assert.equal(save.disabled,false);assert.equal(state.reloads,0);
  state.respond=async()=>{throw new TypeError('Failed to fetch');};await save.trigger();await tick();
  assert.equal(problem.textContent,'No connection. It is not certain whether this was saved. Check in a new tab; what you typed stays here.');
  state.respond=()=>new Promise(resolve=>{release=resolve;});await page.choose(storage,2);page.sheet.close();
  release(answer({fields:[{field:'storage_id',text:'After closing'}]}));await tick();assert.equal(storage.preview.textContent,'');
  await page.edit.trigger();
  assert.equal(storage.on.checked,false);assert.equal(storage.control.hidden,true);assert.equal(storage.value.selectedIndex,0);assert.equal(tags.modes[0].checked,true);assert.equal(problem.hidden,true);assert.equal(save.disabled,true);
 }
 { // save, the line after Undo, a refused Undo
  const stored=new Map(),first=load({stored});
  await first.select.trigger();await first.click(2);await first.click(5,{shift:true});await first.edit.trigger();
  await first.flip(first.storage);await first.choose(first.storage,2);await first.save.trigger();await tick();
  assert.equal(first.calls.at(-1).data.preview,undefined);assert.deepEqual(first.calls.at(-1).data.changes,{storage_id:'shelf'});
  assert.equal(first.state.reloads,1);assert.equal(first.sheet.open,true,'the sheet stays until the reload');
  const saved=stored.get('bw-collection-receipt');
  const refusedPage=load({stored});
  refusedPage.state.respond=()=>answer({message:'A later change stands in the way.'},400);await refusedPage.undo.trigger();
  assert.equal(refusedPage.message.textContent,'Nothing was undone. A later change stands in the way.');assert.equal(refusedPage.message.children[0].textContent,'Nothing was undone.');
  assert.equal(refusedPage.undo.hidden,false);assert.equal(stored.get('bw-collection-receipt'),saved);
  const second=load({stored});
  assert.equal(second.message.children[0].textContent,'4 lots of loose stock changed.');assert.equal(second.undo.hidden,false);
  await second.undo.trigger();
  assert.equal(second.calls.length,1,'one Undo request');assert.equal(second.calls[0].url,'/collection/save/undo');assert.equal(second.calls[0].data.event_id,7);
  const third=load({stored});
  assert.equal(third.message.textContent,'4 lots of loose stock are as they were.');assert.equal(third.message.children[0].textContent,'4 lots of loose stock are as they were.');
  assert.equal(third.undo.hidden,true);assert.equal(stored.has('bw-collection-receipt'),false,'shown once');
 }
 { // Archive
  const page=load();
  await page.select.trigger();await page.click(1);await page.archiveOpen.trigger();
  assert.equal(page.archiveTitle.textContent,'Archive 1 lot of loose stock?');assert.equal(page.archiveWords.textContent,'It leaves the list. Undo brings it back.');
  page.archive.close();await page.click(2);await page.moreOpen.trigger();assert.equal(page.moreSheet.open,true);
  await page.archiveOpen.trigger();assert.equal(page.archive.open,true);
  assert.equal(page.archiveTitle.textContent,'Archive 2 lots of loose stock?');assert.equal(page.archiveWords.textContent,'They leave the list. Undo brings them back.');
  page.state.respond=()=>answer({message:'Lent parts.'},400);await page.archiveGo.trigger();await tick();
  assert.equal(page.archiveProblem.textContent,'No loose stock was changed. Lent parts.');assert.equal(page.archive.open,true);
  page.state.respond=(url,data)=>usual(data);await page.archiveGo.trigger();await tick();
  assert.deepEqual(page.calls.at(-1).data.changes,{archive:true});assert.deepEqual(chosenIds(page.calls.at(-1)),['r1','r2']);assert.equal(page.state.reloads,1);
 }
 console.log('Brick Work bulk edit runtime passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
