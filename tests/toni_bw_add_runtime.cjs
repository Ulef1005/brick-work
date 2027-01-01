/* The page controller runs against a minimal DOM and mocked HTTP/socket seams. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
class Element {
 constructor(tag='div') {this.tagName=tag.toUpperCase();this.children=[];this.events={};this.style={};this.dataset={};this.value='';this.hidden=false;this.checked=false;this.disabled=false;this.attributes={};this.files=[];this.textContent='';const names=new Set();this.classList={contains:n=>names.has(n),remove:n=>names.delete(n),toggle:(n,on)=>on?names.add(n):names.delete(n)};}
 adopt(children) {children.forEach(c=>{if(c instanceof Element)c.parent=this;});return children;}
 append(...children) {this.children.push(...this.adopt(children));}
 prepend(...children) {this.children.unshift(...this.adopt(children));}
 replaceChildren(...children) {this.children=[...this.adopt(children)];}
 get childNodes() {return this.children;}
 before(...nodes) {nodes.forEach(n=>{if(n instanceof Element)n.remove();});this.parent.children.splice(this.parent.children.indexOf(this),0,...this.parent.adopt(nodes));}
 insertBefore(node,next) {if(next)next.before(node);else{node.remove();this.append(node);}}
 get parentElement() {return this.parent || null;}
 get nextElementSibling() {return this.parent?.children[this.parent.children.indexOf(this)+1] || null;}
 closest(selector) {let node=this;while(node&&!(node.className || '').split(' ').includes(selector.slice(1)))node=node.parent;return node || null;}
 remove() {if(this.parent)this.parent.children=this.parent.children.filter(c=>c!==this);this.parent=null;}
 replaceWith() {}
 setAttribute(k,v) {this.attributes[k]=v;}
 removeAttribute(k) {delete this.attributes[k];}
 addEventListener(k,fn) {(this.events[k] ||= []).push(fn);}
 focus() {document.activeElement=this;}
 showModal() {this.open=true;}
 close() {this.open=false;(this.events.close || []).forEach(fn=>fn());}
 querySelector(selector) {if(selector==='h2')return this.heading ||= new Element('h2');if(selector==='.bw-import-progress')return this.progress ||= new Element();return this.children.find(c=>c.tagName===selector.toUpperCase()) || new Element();}
 async trigger(event='click') {const args={key:'',preventDefault(){}};for(const fn of this.events[event] || [])await fn(args);await flush();}
}
const names=['wishlist-target','map-wanted','candidate-search','candidate-filter','candidate-sort','candidate-chips','candidate-count','unresolved-search','unresolved-filter','unresolved-sort','unresolved-chips','unresolved-count','colour-dialog','colour-search','colour-filter','colour-sort','colour-count','colour-list','colour-chips','colour-close','message','queued','review','search','sort','results','result-count','chips','review-rows','review-search','review-filter','review-sort','review-count','review-chips','confirm','intake','candidates','candidate-list','review-panel','unresolved','unresolved-list','paste','file','photo','keep','jobs','job-list','overall','progress-template','undo','back','again','review-clear','bought','bought-on','bought-title','bought-note','bought-form','bought-kind','bought-existing','bought-lot','bought-fields','bought-name-field','bought-name','bought-price-label','bought-sign','bought-price','bought-date','bought-place','bought-storage','bought-split'];
const nodes=Object.fromEntries(names.map(n=>[n,new Element(n.includes('search')?'input':'div')]));
nodes['wishlist-target'].value='gifts';nodes['map-wanted'].checked=true;nodes.sort.value='number';nodes['candidate-sort'].value='score';nodes['unresolved-sort'].value='number';nodes['review-sort'].value='number';nodes['progress-template'].content={cloneNode(){return new Element();}};
// The message line stands above both panels; each panel ends with the bar that holds its button.
const page=new Element(),bars={review:new Element(),confirm:new Element()};
page.append(nodes.message,nodes.intake,nodes['review-panel']);
for(const [name,panel] of [['review','intake'],['confirm','review-panel']]){bars[name].className='bw-add-bar';bars[name].append(nodes[name]);nodes[panel].append(bars[name]);}
const radios={type:['set','minifigure','part','instructions','box','gear','book','catalog'],where:['owned','loose','wishlist'],mode:['search','paste','file','photo'],bought:['new','existing']};
const groups=Object.fromEntries(Object.entries(radios).map(([k,list])=>[k,list.map((v,i)=>Object.assign(new Element('input'),{value:v,checked:i===0}))]));
const root=new Element();root.dataset={wishlists:JSON.stringify([{id:'default',name:'Wishlist'},{id:'gifts',name:'Gifts'}]),url:'/manage/add',csrf:'csrf',colours:JSON.stringify([{color_id:11,name:'Synthetic blue',rgb:'ABCDEF'}]),socketPath:'/socket.io',socketNamespace:'/test',lots:JSON.stringify([{id:1,name:'Synthetic lot'}]),currency:'EUR'};
let mergeItems=null, known=null, receipts=null, jobAnswer=null, pollJobs=null;
const pick=(node,tag)=>node.children.find(c=>c.tagName===tag);
root.querySelector=s=>{
 const data=s.match(/^\[data-([^\]]+)\]$/);if(data)return nodes[data[1]];
 const radio=s.match(/input\[name=["']?(\w+)["']?\](?::checked|\[value=([^\]]+)\])/);if(radio)return radio[2]?groups[radio[1]].find(r=>r.value===radio[2]):groups[radio[1]].find(r=>r.checked);
 throw Error('Unknown selector '+s);
};
root.querySelectorAll=s=>{const m=s.match(/input\[name=(\w+)\]/);if(m)return groups[m[1]];return [];};
const document={querySelector:s=>s==='#bw-add'?root:null,createElement:tag=>new Element(tag),activeElement:new Element('body'),addEventListener(){}};
let phone=true;
const window={addEventListener(){},matchMedia:query=>({matches:phone&&query.replace(/\s/g,'')==='(max-width:767px)'})};
let searchCount=1, requests=[], responseMode='search', confirmCalls=0, retryCalls=0, searchBox=false, failing=null;
const item={item_id:7,kind:'set',number:'123-1',label:'123-1',name:'Synthetic <set>',type_name:'Set',quantity:1,where:'owned',condition:'used',completeness:'',decision:'',owned:0,wished:false,color_id:null};
const unknown={item_id:null,unknown:true,kind:'set',number:'99999-9',label:'99999-9',name:'99999-9',type_name:'Set',quantity:1,where:'owned',condition:'used',completeness:'',decision:'',owned:0,wished:false,color_id:null,offers:{unidentified:true,fetch:{available:false,why:'Add a Rebrickable key in Tools & Admin first'},help:'Not in the catalogue · add a key'}};
const flush=()=>new Promise(resolve=>setImmediate(resolve));
const fetch=async(url,opts={})=>{
 const body=opts.body?JSON.parse(opts.body):null;requests.push({url,body});
 if(failing&&url.includes(failing.path))return failing.answer();
 if(url.includes('/search?'))return {ok:true,json:async()=>({count:searchCount,items:[searchBox?{...item,item_id:null,from_set:7,kind:'box',type_name:'Box'}:{...item}]})};
 if(url.includes('/picture-known?')&&known)return {ok:true,json:async()=>({...known})};
 if(url.endsWith('/review')&&mergeItems)return {ok:true,json:async()=>({token:'signed-merge',items:mergeItems.map(r=>({...r})),unresolved:[],candidates:false})};
 if(url.endsWith('/review'))return {ok:true,json:async()=>({token:'signed-review',items:responseMode==='unknown'?[{...unknown}]:[{...item,score:.9}],unresolved:[],candidates:responseMode==='photo'})};
 if(url.endsWith('/confirm')){confirmCalls++;return {ok:true,json:async()=>({batch:'batch',receipts:receipts || [{job_id:42,label:item.label,name:item.name,url:'/collection/item/7'}]})};}
 if(url.endsWith('/retry')){retryCalls++;return {ok:true,json:async()=>({})};}
 if(url.endsWith('/undo'))return {ok:true,json:async()=>({message:'Undone'})};
 if(url.includes('/jobs/')&&jobAnswer)return {ok:true,json:async()=>jobAnswer};
 if(url.includes('/jobs/'))return {ok:true,json:async()=>({events:[{job_id:42,step:null,state:'done',completed_steps:6,total_steps:6,message:'Import complete'}]})};
 throw Error('Unexpected request '+url);
};
window.BrickImportProgress=class {constructor(root,channel,opts){Object.assign(this,{root,channel,...opts});this.syncButton=()=>{};channel.on('import_progress',()=>{});}destroy(){}};
const context={window,document,navigator:{onLine:true},fetch,URLSearchParams,FormData:class{},setTimeout,clearTimeout,setInterval:fn=>{pollJobs=fn;return 1;},clearInterval,location:{}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/web/toni/formatting.js'),'utf8'),context);
for(const name of ['widths','bw-request'])vm.runInNewContext(fs.readFileSync(path.join(__dirname,`../static/web/toni/${name}.js`),'utf8'),context);
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/web/toni/bw-add.js'),'utf8'),context);
// #1796: what the bar shows for the files chosen in a mode; `parts` are the elements a cut name is made of.
const bar=()=>({line:nodes.queued.textContent,parts:nodes.queued.children.map(c=>({text:c.textContent,hidden:c.attributes['aria-hidden']==='true'})),button:nodes.review.textContent,disabled:nodes.review.disabled});
const chooseFiles=async(mode,names)=>{
 groups.mode.forEach(r=>r.checked=r.value===mode);nodes.queued.children=[];nodes[mode].files=names.map(name=>({name}));
 await nodes[mode].trigger('change');return bar();
};
(async()=>{
 await flush();
 // `node toni_bw_add_runtime.cjs file NAME...` prints that bar as JSON, for tests/test_add_page_1796.py.
 if(process.argv[2]){console.log(JSON.stringify(await chooseFiles(process.argv[2],process.argv.slice(3))));return;}
 // P4: an empty search shows no catalogue list and makes no search request.
 assert.equal(requests.filter(r=>r.url.includes('/search?')).length,0);assert.equal(nodes.results.children.length,0);
 nodes.search.value='castle';await nodes.search.trigger('input');await new Promise(r=>setTimeout(r,200));await flush();
 assert.ok(requests.at(-1).url.includes('q=castle'));assert.equal(nodes.results.children.length,1);
 { // #382: a box or instructions not made yet is its set; it is selected by the set and goes to the review with its number, never a null id alone.
  searchBox=true;nodes.search.value='castle box';await nodes.search.trigger('input');await new Promise(r=>setTimeout(r,200));await flush();
  const virtual=nodes.results.children[0].children.at(-1);await virtual.trigger();assert.equal(nodes.queued.textContent,'1 selected');
  await nodes.review.trigger();const sentBox=requests.filter(r=>r.url.endsWith('/review')).at(-1).body.items[0];
  assert.deepEqual(JSON.parse(JSON.stringify(sentBox)),{item_id:null,from_set:7,kind:'box',number:'123-1',color_id:null,quantity:1});
  await nodes.back.trigger();await virtual.trigger();assert.equal(nodes.queued.textContent,'Nothing selected yet');
  searchBox=false;nodes.search.value='castle';await nodes.search.trigger('input');await new Promise(r=>setTimeout(r,200));await flush();
 }
 nodes.search.value='';await nodes.search.trigger('input');await new Promise(r=>setTimeout(r,200));await flush();
 assert.equal(nodes.results.children.length,0);assert.equal(nodes.chips.children.length,0);
 nodes.search.value='castle';await nodes.search.trigger('input');await new Promise(r=>setTimeout(r,200));await flush();
 groups.type[0].checked=false;groups.type[1].checked=true;await groups.type[1].trigger('change');
 assert.ok(requests.at(-1).url.includes('type=minifigure'));
 await nodes.chips.children.at(-1).trigger();
 assert.ok(requests.at(-1).url.includes('type=set'));
 assert.equal(window.BrickAdd.words(1),'1 item');assert.equal(window.BrickAdd.words(3),'3 items');assert.equal(window.BrickAdd.ink('FFFFFF'),'#1A1816');assert.equal(window.BrickAdd.ink('000000'),'#FFFFFF');
 assert.equal(window.BrickAdd.filterRows([item,{...item,number:'200',label:'200',name:'Other',owned:1}],'','duplicates','number').length,1);
 searchCount=400;await nodes.chips.children.at(-1).trigger();
 assert.equal(nodes['result-count'].hidden,false);assert.equal(nodes['result-count'].textContent,'First 1 of 400 results');
 searchCount=1;await nodes.chips.children.at(-1).trigger();assert.equal(nodes['result-count'].hidden,true);
 assert.equal(confirmCalls,0);
 const result=nodes.results.children[0];assert.equal(result.children[1].children.find(c=>c.tagName==='STRONG').textContent,'Synthetic\u00a0<set>'); // Text, never HTML; last words kept together.
 // Select is a toggle that only marks the item for review (Ulf, 2026-10-28: "Add to list" read as adding to the collection).
 const select=result.children.at(-1);assert.equal(select.textContent,'Select');assert.equal(nodes.review.disabled,true);assert.equal(nodes.queued.textContent,'Nothing selected yet');
 await select.trigger();assert.equal(select.textContent,'Selected');assert.equal(select.attributes['aria-pressed'],'true');assert.equal(nodes.queued.textContent,'1 selected');
 await select.trigger();assert.equal(select.textContent,'Select');assert.equal(nodes.review.textContent,'Review 0 items');assert.equal(nodes.review.disabled,true);
 await select.trigger();assert.equal(nodes.review.textContent,'Review 1 item');assert.equal(nodes.review.disabled,false);
 await nodes.review.trigger();assert.equal(confirmCalls,0);assert.equal(nodes['review-panel'].hidden,false);assert.equal(nodes['review-rows'].children.length,1);
 assert.equal(nodes.confirm.textContent,'Add 1 item to the collection');
 // Filtering the view keeps the proposal; confirm still includes all reviewed rows.
 nodes['review-search'].value='no match';await nodes['review-search'].trigger('input');assert.equal(nodes['review-rows'].children.length,0);
 await nodes.confirm.trigger();assert.equal(confirmCalls,1);const sent=requests.find(r=>r.url.endsWith('/confirm')).body;assert.equal(sent.token,'signed-review');assert.equal(sent.items.length,1);assert.equal(sent.csrf_token,'csrf');assert.equal(nodes.jobs.hidden,false);
 const added=nodes['job-list'].children[0].children.find(c=>c.tagName==='P'&&c.children[0]&&c.children[0].tagName==='A');   // the link to the added set (#380)
 assert.ok(added&&added.children[0].href==='/collection/item/7'&&added.children[0].textContent.startsWith('Open '),'the receipt links to the added set');
 await nodes.undo.trigger();assert.equal(nodes.message.textContent,'Undone');
 // An unknown number shows both offers and is not added until one is chosen; nothing is auto-chosen.
 await nodes.back.trigger();responseMode='unknown';nodes['review-search'].value='';await nodes.review.trigger();assert.equal(nodes['review-panel'].hidden,false);assert.equal(confirmCalls,1);
 let row=nodes['review-rows'].children[0].children;let choice=row.at(-1);assert.ok(choice.children[0].textContent.startsWith('Not in the catalogue'));
 const chipBox=choice.children.at(-1);assert.deepEqual(chipBox.children.map(b=>b.children[0].textContent),['Fetch from Rebrickable','Add as unidentified','Skip']);
 assert.equal(chipBox.children[0].disabled,true);assert.equal(chipBox.children[0].children[1].textContent,'needs a Rebrickable key');assert.equal(nodes.confirm.disabled,true);
 await chipBox.children[1].trigger();assert.equal(chipBox.children[1].attributes['aria-pressed'],'true');assert.equal(nodes.confirm.disabled,false);
 await nodes.confirm.trigger();assert.equal(confirmCalls,2);assert.equal(requests.filter(r=>r.url.endsWith('/confirm')).at(-1).body.items[0].decision,'unidentified');
 // A photo offers candidates and none is auto-accepted, even when there is only one; the choice and Keep photo travel with the confirm.
 await nodes.back.trigger();responseMode='photo';await nodes.review.trigger();assert.equal(nodes.candidates.hidden,false);assert.equal(confirmCalls,2);
 await nodes['candidate-list'].children[0].children.at(-1).trigger();assert.equal(nodes['review-panel'].hidden,false);assert.equal(confirmCalls,2);
 nodes.keep.checked=true;await nodes.confirm.trigger();assert.equal(confirmCalls,3);const photoSent=requests.filter(r=>r.url.endsWith('/confirm')).at(-1).body;assert.equal(photoSent.candidate,0);assert.equal(photoSent.keep_photo,true);
 responseMode='search';nodes['review-search'].value='';item.kind='part';item.type_name='Part';item.name='Synthetic part';item.where='wishlist';item.wished_colors=[11];
 await nodes.review.trigger();const identity=nodes['review-rows'].children[0].children[0].children[0];await identity.children.at(-1).trigger();assert.equal(nodes['colour-dialog'].open,true);assert.equal(nodes['colour-list'].children.length,1);
 const colour=nodes['colour-list'].children[0];assert.equal(colour.textContent,'Synthetic blue');assert.equal(colour.style.background,'#ABCDEF');await colour.trigger();assert.equal(nodes['colour-dialog'].open,false);const choices=nodes['review-rows'].children[0].children.at(-1);assert.ok(choices.children[0].textContent.includes('Already on Wishlist'));assert.equal(pick(choices,'SELECT').children[1].textContent,'Add to the wished quantity');assert.equal(nodes.confirm.disabled,true);assert.equal(nodes.confirm.textContent,'1 needs a choice');
 const wishChoice=pick(choices,'SELECT');wishChoice.value='another';await wishChoice.trigger('change');assert.equal(nodes.confirm.disabled,false);assert.equal(nodes.confirm.textContent,'Add 1 item to the wishlist');await nodes.confirm.trigger();assert.equal(requests.filter(r=>r.url.endsWith('/confirm')).at(-1).body.items[0].color_id,11);
 // Changing lists recomputes duplicates in the preview; Any survives confirmation.
 item.list_id='default';item.color_id=11;item.condition='any';item.wished_by_list={default:[11]};
 await nodes.review.trigger();
 let cells=nodes['review-rows'].children[0].children;
 assert.ok(cells.at(-1).children[0].textContent.includes('Already on Wishlist'));
 const listChoice=cells[3].children[1];listChoice.value='gifts';await listChoice.trigger('change');
 cells=nodes['review-rows'].children[0].children;assert.deepEqual(cells.at(-1).children.map(c=>c.tagName),['SELECT','BUTTON']);   // no notice on the other list
 await nodes.confirm.trigger();const listSent=requests.filter(r=>r.url.endsWith('/confirm')).at(-1).body.items[0];assert.equal(listSent.list_id,'gifts');assert.equal(listSent.condition,'any');
 assert.equal(requests.filter(r=>r.url.endsWith('/review')).at(-1).body.list_id,'gifts');
 { // #1666 lots and #1667 merging rows, follower rows and "Add in another colour".
  const part={item_id:20,kind:'part',number:'3001',label:'3001',name:'Synthetic brick',type_name:'Part',quantity:2,where:'loose',condition:'used',completeness:'',decision:'',owned:0,wished:false,color_id:11};
  mergeItems=[part,part,{...part,condition:'new'},{...part,item_id:30,kind:'minifigure',number:'zzz1',label:'zzz1',type_name:'Minifigure',color_id:null}];
  const trs=()=>nodes['review-rows'].children.filter(t=>t.className!=='bw-add-sub');
  const td=(row,i)=>trs()[row].children[i];
  const select=(row,i,n=0)=>td(row,i).children.filter(c=>c.tagName==='SELECT')[n];
  const set=async(node,v)=>{node.value=v;await node.trigger('change');};
  const labels=node=>node.children.map(o=>o.textContent);
  const texts=node=>node.children.map(c=>c.textContent);
  const colourButton=row=>td(row,0).children[0].children.at(-1);
  await nodes.back.trigger();await nodes.review.trigger();
  assert.equal(trs().length,4);
  assert.deepEqual(labels(select(0,6)),['Add','Skip']);
  assert.ok(texts(td(1,6)).includes('Adds to the row above'));assert.deepEqual(labels(select(1,6)),['Add','Skip']);
  assert.ok(!texts(td(2,6)).includes('Adds to the row above'));
  assert.equal(nodes.confirm.textContent,'Add 4 items to loose stock');
  assert.equal(select(0,3,1).attributes['aria-label'],'Lot for 3001');assert.deepEqual(labels(select(0,3,1)),['No lot','Synthetic lot']);
  await set(select(0,3,1),'1');
  assert.equal(select(0,3,1).value,'1');assert.equal(select(1,3,1).value,'');assert.equal(select(3,3,1).value,'');
  assert.ok(!texts(td(1,6)).includes('Adds to the row above'),'another lot is not a repeat');
  const more=pick(td(0,6),'BUTTON');assert.equal(more.textContent,'Add in another colour');assert.equal(more.attributes['aria-label'],'Add in another colour for 3001');
  assert.equal(pick(td(3,6),'BUTTON'),undefined);
  await more.trigger();
  assert.equal(trs().length,5);assert.equal(colourButton(1).textContent,'Choose a colour');assert.equal(document.activeElement,colourButton(1));assert.equal(select(1,3,1).value,'1');
  const before=confirmCalls;await nodes.confirm.trigger();assert.equal(confirmCalls,before);assert.equal(nodes.message.textContent,'Choose a colour');
  await set(select(1,4),'damaged');
  known={no_picture:false,owned:5,wished:false};
  await colourButton(1).trigger();await nodes['colour-list'].children[0].trigger();
  assert.ok(requests.filter(r=>r.url.includes('/picture-known?')).at(-1).url.includes('list_id='));
  assert.deepEqual(labels(select(1,6)),['Choose: add or skip','Add to what you have · 5 held','Skip']);assert.equal(nodes.confirm.textContent,'1 needs a choice');
  await set(select(1,6),'another');
  await set(select(4,3),'owned');assert.equal(select(4,3,1),undefined);   // the minifigure, now fifth
  await nodes.confirm.trigger();
  const items=requests.filter(r=>r.url.endsWith('/confirm')).at(-1).body.items;
  assert.deepEqual(items.map(r=>r.clone_of),[undefined,0,undefined,undefined,undefined]);
  assert.deepEqual(items.map(r=>r.lot_id),[1,1,null,null,undefined]);
  assert.equal(items[1].color_id,11);assert.equal(items[1].quantity,1);assert.equal('lot_id' in items[4],false);
  // The next review suggests the lot last chosen.
  await nodes.back.trigger();await nodes.review.trigger();assert.equal(select(0,3,1).value,'1');assert.equal(select(3,3,1).value,'1');
  { // A box not made yet (from_set) is not merged by the server, so two identical rows of it do not merge here either.
   const box={item_id:null,from_set:7,kind:'box',number:'123-1',label:'123-1',name:'Synthetic box',type_name:'Box',quantity:1,where:'owned',condition:'used',completeness:'',decision:'',owned:0,wished:false,color_id:null};
   for(const where of ['owned','loose']) {
    mergeItems=[{...box,where},{...box,where}];
    await nodes.back.trigger();await nodes.review.trigger();
    assert.equal(trs().length,2);
    assert.ok(!texts(td(1,6)).includes('Adds to the row above'));
    assert.deepEqual(labels(select(1,6)),['Choose: another or skip','Add another copy','Skip']);
    assert.ok(texts(td(1,6)).some(t=>t.includes('Repeated in this list')));
    assert.equal(nodes.confirm.textContent,'1 needs a choice');assert.equal(nodes.confirm.disabled,true);
    await set(select(1,6),'another');
    assert.equal(nodes.confirm.disabled,false);assert.ok(nodes.confirm.textContent.startsWith('Add 2 items'));
    const before=confirmCalls;await nodes.confirm.trigger();assert.equal(confirmCalls,before+1);
    const items=requests.filter(r=>r.url.endsWith('/confirm')).at(-1).body.items;
    assert.deepEqual(items.map(r=>[r.from_set,r.decision]),[[7,''],[7,'another']]);
   }
  }
  mergeItems=null;known=null;
 }
 { // #1782: the receipt of a new set copy leads on to Check parts and Put in storage; Undo takes these links away.
  mergeItems=[{item_id:7,kind:'set',number:'123-1',label:'123-1',name:'Synthetic castle',type_name:'Set',quantity:1,where:'owned',condition:'used',completeness:'',decision:'',owned:0,wished:false,color_id:null}];
  const setReceipt=n=>({job_id:40+n,kind:'set',label:`${n}-1`,name:`Castle ${n}`,copies:[`c${n}`],url:`/collection/item/${n}`,check_url:`/check/c${n}`,storage_url:`/storage/c${n}`});
  const add=async list=>{receipts=list;const before=confirmCalls;await nodes.review.trigger();await nodes.confirm.trigger();assert.equal(confirmCalls,before+1);assert.equal(nodes['job-list'].children.length,list.length);};
  const anchors=node=>node.children.flatMap(c=>typeof c==='string'?[]:c.tagName==='A'?[c]:anchors(c));
  const links=i=>anchors(nodes['job-list'].children[i]).map(a=>[a.textContent,a.href,a.className]);
  // One set: Check parts is the main button.
  await add([setReceipt(1)]);
  assert.deepEqual(links(0),[['Check parts','/check/c1','button primary'],['Put in storage','/storage/c1','button'],['Open 1-1','/collection/item/1','bw-add-open']]);
  await nodes.undo.trigger();assert.equal(nodes.message.textContent,'Undone');
  assert.deepEqual(links(0),[],'Undo takes the Open link away too');
  // Two sets: no card has a main button.
  await add([setReceipt(1),setReceipt(2)]);
  for(const n of [1,2])assert.deepEqual(links(n-1),[['Check parts',`/check/c${n}`,'button'],['Put in storage',`/storage/c${n}`,'button'],[`Open ${n}-1`,`/collection/item/${n}`,'bw-add-open']]);
  // A part has no copy to check, and a read-only instance gives no URLs.
  await add([{job_id:43,kind:'part',label:'3001',name:'Synthetic brick',url:'/collection/item/20'}]);
  assert.deepEqual(links(0),[['Open 3001','/collection/item/20','bw-add-open']]);
  await add([{...setReceipt(1),check_url:null,storage_url:null}]);
  assert.deepEqual(links(0),[['Open 1-1','/collection/item/1','bw-add-open']]);
  // A set still being fetched gets its links from the poll that says it was added, once.
  const fetchReceipt={event_id:501,fetch_job:77,kind:'set',label:'99999-9',name:'99999-9',url:null};
  const fetched={events:[],fetch:{state:'added',check_url:'/check/c9',storage_url:'/storage/c9',url:'/collection/item/9'}};
  const fetchedLinks=[['Check parts','/check/c9','button primary'],['Put in storage','/storage/c9','button'],['Open 99999-9','/collection/item/9','bw-add-open']];
  jobAnswer={events:[],fetch:{state:'running'}};
  await add([fetchReceipt]);assert.deepEqual(links(0),[]);
  await pollJobs();assert.deepEqual(links(0),[]);
  jobAnswer=fetched;
  await pollJobs();assert.deepEqual(links(0),fetchedLinks);
  assert.ok(requests.some(r=>r.url.endsWith('/jobs/77?receipt=501')),'the card asks for its own receipt');
  await pollJobs();assert.deepEqual(links(0),fetchedLinks,'a later poll adds nothing');
  // The Fetching line goes when the fetch is over, comes back with a retry, and a wish gets its Open link alone.
  const fetchingNote=()=>nodes['job-list'].children[0].children.find(c=>c.textContent?.startsWith('Fetching this set'));
  assert.equal(fetchingNote().hidden,true);
  jobAnswer={events:[],fetch:{state:'waiting'}};await add([fetchReceipt]);assert(!fetchingNote().hidden);
  jobAnswer={events:[],fetch:{state:'failed'}};await pollJobs();assert.equal(fetchingNote().hidden,true);assert.deepEqual(links(0),[]);
  jobAnswer={events:[],fetch:{state:'waiting'}};await pollJobs();assert.equal(fetchingNote().hidden,false);
  jobAnswer={events:[],fetch:{state:'added',check_url:null,storage_url:null,url:'/collection/wish/w9'}};
  await pollJobs();assert.deepEqual(links(0),[['Open 99999-9','/collection/wish/w9','bw-add-open']]);
  // Two cards of one shared job: each asks with its own receipt.
  requests=[];await add([fetchReceipt,{...fetchReceipt,event_id:502}]);
  assert.deepEqual(requests.filter(r=>r.url.includes('/jobs/')).map(r=>r.url.split('/jobs/')[1]),['77?receipt=501','77?receipt=502']);
  jobAnswer=fetched;await add([fetchReceipt]);
  await nodes.undo.trigger();assert.deepEqual(links(0),[]);
  // Undo before the fetch is done: a late poll answer brings no links back.
  jobAnswer={events:[],fetch:{state:'running'}};
  await add([fetchReceipt]);await nodes.undo.trigger();
  jobAnswer=fetched;await pollJobs();assert.deepEqual(links(0),[]);
  { // #1793: an undone card says so, keeps no link and no import text, and a poll already under way at Undo changes nothing.
   const cardTexts=node=>node.children.flatMap(c=>typeof c==='string'?[c]:[c.textContent,...cardTexts(c)]).filter(t=>t.trim());
   const template=nodes['progress-template'].content,plainClone=template.cloneNode;
   template.cloneNode=()=>{const block=new Element(),text=new Element('p');text.textContent='Importing';const queued=new Element('p');queued.textContent='Import queued';block.append(text,queued);return block;};
   const running={events:[],fetch:{state:'running'}};
   const undoDuringPoll=async list=>{
    jobAnswer=running;await add(list);
    list.forEach((_,i)=>assert.ok(cardTexts(nodes['job-list'].children[i]).includes('Importing')));
    let release;jobAnswer=new Promise(resolve=>{release=resolve;});
    const late=pollJobs();await flush();
    await nodes.undo.trigger();assert.equal(nodes.message.textContent,'Undone');assert.equal(nodes.undo.hidden,true);
    const check=()=>list.forEach((r,i)=>{
     const card=nodes['job-list'].children[i];
     assert.deepEqual(links(i),[]);
     assert.deepEqual(cardTexts(card),[card.children[0].textContent,'Undone','This add was undone.']);
     assert.ok(card.children[0].textContent.startsWith(r.label));assert.equal(card.children[2].className,'secondary');
    });
    check();
    release(fetched);await late;await flush();check();
    jobAnswer=fetched;await pollJobs();check();
   };
   await undoDuringPoll([setReceipt(1)]);
   await undoDuringPoll([fetchReceipt]);
   await undoDuringPoll([setReceipt(1),fetchReceipt]);
   template.cloneNode=plainClone;
   // The next add is live again.
   jobAnswer=fetched;await add([fetchReceipt]);assert.deepEqual(links(0),fetchedLinks);
  }
  mergeItems=null;receipts=null;jobAnswer=null;
 }
 { // #1786, #1792: a failure says in plain words what happened, keeps the input and leaves the button ready for another press.
  const offline=async()=>{throw new TypeError('Failed to fetch');};
  const broken=async()=>({ok:false,status:500,json:async()=>{throw new SyntaxError('Unexpected token < in JSON');}});
  const refused=async()=>({ok:false,status:400,json:async()=>({error:'Choose a colour for each part'})});
  const uncertain='It is not certain whether this was added. Press Add again; nothing is added twice.';
  const above=name=>assert.equal(bars[name].parent.children[bars[name].parent.children.indexOf(bars[name])-1],nodes.message,`the message stands directly above the ${name} bar`);
  const search=async text=>{nodes.search.value=text;await nodes.search.trigger('input');await new Promise(r=>setTimeout(r,200));await flush();};
  mergeItems=[{item_id:7,kind:'set',number:'123-1',label:'123-1',name:'Synthetic castle',type_name:'Set',quantity:1,where:'owned',condition:'used',completeness:'',decision:'',owned:0,wished:false,color_id:null}];
  // A search failure stands in the list area; the usual line comes back with the next search.
  failing={path:'/search?',answer:offline};await search('castle');
  assert.equal(nodes['result-count'].textContent,'No connection. Try again.');assert.equal(nodes['result-count'].hidden,false);assert.equal(nodes.search.value,'castle');
  failing=null;await search('');assert.equal(nodes['result-count'].textContent,'Search the catalogue by number or name');
  await search('castle');assert.equal(nodes['result-count'].hidden,true);
  // Review only reads.
  await nodes.back.trigger();nodes.paste.value='123-1 x3';const selected=nodes.queued.textContent;
  failing={path:'/review',answer:broken};await nodes.review.trigger();
  assert.equal(nodes.message.textContent,'Something went wrong on the server. Try again.');above('review');
  assert.equal(nodes.review.disabled,false);assert.equal(nodes.queued.textContent,selected);assert.equal(nodes.intake.hidden,false);
  failing=null;await nodes.review.trigger();assert.equal(nodes.message.textContent,'');assert.equal(page.children[0],nodes.message);
  // Add: the typed quantity stays and the same review is sent again.
  const quantity=()=>nodes['review-rows'].children[0].children[2].children[0];
  quantity().value='3';await quantity().trigger('input');
  for(const [answer,text] of [[offline,'No connection. '+uncertain],[broken,'Something went wrong on the server. '+uncertain],[refused,'Choose a colour for each part']]){
   failing={path:'/confirm',answer};await nodes.confirm.trigger();
   assert.equal(nodes.message.textContent,text);above('confirm');
   assert.equal(quantity().value,'3');assert.equal(nodes.search.value,'castle');assert.equal(nodes.paste.value,'123-1 x3');
   assert.equal(nodes['review-panel'].hidden,false);assert.equal(nodes.confirm.disabled,false);assert.equal('aria-busy' in nodes.confirm.attributes,false);
  }
  failing=null;await nodes.confirm.trigger();
  const presses=requests.filter(r=>r.url.endsWith('/confirm')).slice(-4).map(r=>r.body);
  presses.forEach(body=>assert.deepEqual(body,presses[0]));assert.equal(presses[0].items[0].quantity,'3');
  assert.equal(nodes.message.textContent,'Added 1 item');assert.equal(page.children[0],nodes.message);
  // Undo: a lost reply, then the second press reads Undone.
  failing={path:'/undo',answer:offline};await nodes.undo.trigger();
  assert.equal(nodes.message.textContent,'No connection. It is not certain whether this was undone. Press Undo again.');
  assert.equal(nodes.undo.disabled,false);assert.equal(nodes.undo.hidden,false);
  failing=null;await nodes.undo.trigger();assert.equal(nodes.message.textContent,'Undone');assert.equal(nodes.undo.hidden,true);
  mergeItems=null;
 }
 { // #1796: Photo and File say what is chosen, and the button waits for it.
  const {cutName,chosenState}=window.BrickAdd,long='a-very-long-set-name-of-a-big-castle-final.xml';
  assert.equal(cutName('castle.xml'),'castle.xml');assert.equal(cutName('x'.repeat(26)+'.xml'),'x'.repeat(26)+'.xml');
  assert.equal(cutName(long),'a-very-long-set-name…final.xml');
  assert.equal(cutName('n'.repeat(40)+'.long-extension'),'n'.repeat(14)+'….long-extension');
  assert.equal(cutName('🏰'.repeat(40)),'🏰'.repeat(20)+'…'+'🏰'.repeat(9));
  assert.deepEqual({...chosenState('photo',[])},{line:'No photo chosen yet',label:'Review the photo',disabled:true});
  const plain=(line,button,disabled)=>({line,parts:[],button,disabled});
  assert.deepEqual(await chooseFiles('photo',[]),plain('No photo chosen yet','Review the photo',true));
  assert.deepEqual(await chooseFiles('photo',['a.jpg']),plain('1 photo chosen','Review the photo',false));
  assert.deepEqual(await chooseFiles('file',[]),plain('No file chosen yet','Review the file',true));
  assert.deepEqual(await chooseFiles('file',['castle.xml']),plain('castle.xml','Review the file',false));
  assert.deepEqual(await chooseFiles('file',[long]),{line:'',parts:[{text:'a-very-long-set-name…final.xml',hidden:true},{text:long,hidden:false}],button:'Review the file',disabled:false});
  // A change of mode shows that mode's own state.
  nodes.photo.files=[];nodes.queued.children=[];
  groups.mode.forEach(r=>r.checked=r.value==='photo');await groups.mode[3].trigger('change');
  assert.deepEqual(bar(),plain('No photo chosen yet','Review the photo',true));
  // A review that ends after the choice was taken back leaves the button disabled.
  await nodes.review.trigger();assert.equal(nodes.message.textContent,'Choose a photo');assert.equal(nodes.review.disabled,true);
  nodes.file.files=[];
  // The class for the keyboard: on focus on a phone only; after blur it goes when the keyboard has had time to close.
  const searching=()=>root.classList.contains('bw-add-searching');
  await nodes.search.trigger('focus');assert.equal(searching(),true);
  await nodes.search.trigger('blur');assert.equal(searching(),true);await new Promise(r=>setTimeout(r,450));assert.equal(searching(),false);
  await nodes.search.trigger('focus');await nodes.search.trigger('blur');await nodes.search.trigger('focus');await new Promise(r=>setTimeout(r,450));assert.equal(searching(),true,'back in the search before the bars return');
  phone=false;await nodes.search.trigger('focus');assert.equal(searching(),false);phone=true;
 }
 { // #1952: bought-together box on the review step.
  const {splitPrice}=window.BrickAdd;
  assert.equal(splitPrice('50',3,'EUR'),'Split evenly: €16.67 for 2 sets and €16.66 for 1 set. You can change the price of one set later on its page.');
  assert.equal(splitPrice('45.00',3,'EUR'),'Split evenly: €15.00 for each set.');
  assert.equal(splitPrice('50',2,'EUR'),'Split evenly: €25.00 for each set.');
  assert.equal(splitPrice('0.02',3,'EUR'),'');
  assert.equal(splitPrice('0',2,'EUR'),'');
  assert.equal(splitPrice('0.015',2,'EUR'),'');
  assert.equal(splitPrice('.5',2,'EUR'),'Split evenly: €0.25 for each set.');
  assert.equal(splitPrice('5.',2,'EUR'),'Split evenly: €2.50 for each set.');
  assert.equal(splitPrice('12,50',2,'EUR'),'');
  assert.equal(splitPrice('',2,'EUR'),'');
  assert.equal(splitPrice('10.125',2,'EUR'),'Split evenly: €5.063 for 1 set and €5.062 for 1 set. You can change the price of one set later on its page.');
  assert.equal(splitPrice('1234.5',1,'CHF'),'Split evenly: CHF 1,234.50 for each set.');

  const trs=()=>nodes['review-rows'].children.filter(t=>t.className!=='bw-add-sub');
  const td=(row,i)=>trs()[row].children[i];
  const select=(row,i,n=0)=>td(row,i).children.filter(c=>c.tagName==='SELECT')[n];
  const setVal=async(node,v,ev='change')=>{node.value=v;await node.trigger(ev);};
  const toggle=async on=>{nodes['bought-on'].checked=on;nodes['bought-on'].focus();await nodes['bought-on'].trigger('change');assert.equal(document.activeElement,nodes['bought-on']);};
  const chooseLot=async v=>{groups.bought.forEach(r=>r.checked=r.value===v);await groups.bought.find(r=>r.value===v).trigger('change');};
  const lastConfirm=()=>requests.filter(r=>r.url.endsWith('/confirm')).at(-1).body;
  const part={item_id:20,kind:'part',number:'3001',label:'3001',name:'Synthetic brick',type_name:'Part',quantity:2,where:'loose',condition:'used',completeness:'',decision:'',owned:0,wished:false,color_id:11};
  const setRow={item_id:7,kind:'set',number:'123-1',label:'123-1',name:'Synthetic castle',type_name:'Set',quantity:1,where:'owned',condition:'used',completeness:'',decision:'',owned:0,wished:false,color_id:null};
  groups.mode.forEach(r=>r.checked=r.value==='search');
  assert.equal(nodes['bought-sign'].textContent,'€');

  // Loose rows: words for 4 and 1, hide/restore per-row lots, keep typed fields, new and existing lot requests.
  mergeItems=[{...part,lot_id:1},{...part,lot_id:null},{...part,item_id:21,number:'3002',label:'3002',lot_id:null},{...part,item_id:22,kind:'minifigure',number:'3003',label:'3003',type_name:'Minifigure',color_id:null,lot_id:1}];
  await nodes.review.trigger();
  assert.equal(nodes.bought.hidden,false);assert.equal(nodes['bought-form'].hidden,true);
  assert.equal(nodes['bought-title'].textContent,'Put these parts in a lot');
  assert.equal(nodes['bought-note'].textContent,'All 4 items go into the same lot.');
  assert.equal(nodes['bought-price-label'].textContent,'Price paid for the lot');
  assert.ok(!td(1,6).children.map(c=>c.textContent).includes('Adds to the row above'));
  assert.equal(select(0,3,1).value,'1');assert.equal(select(1,3,1).value,'');
  await toggle(true);
  assert.equal(nodes['bought-form'].hidden,false);assert.equal(nodes['bought-kind'].hidden,false);
  assert.equal(nodes['bought-existing'].hidden,true);assert.equal(nodes['bought-fields'].hidden,false);assert.equal(nodes['bought-name-field'].hidden,false);
  assert.equal(select(0,3,1),undefined);assert.ok(td(1,6).children.map(c=>c.textContent).includes('Adds to the row above'));
  assert.equal(nodes.confirm.textContent,'Add 4 items to the new lot');
  await setVal(nodes['bought-name'],'  Flea market  ','input');await setVal(nodes['bought-price'],' 25.00 ','input');
  await setVal(nodes['bought-date'],'2026-12-01','change');await setVal(nodes['bought-place'],'p1','change');await setVal(nodes['bought-storage'],'s1','change');
  await nodes.confirm.trigger();
  let body=lastConfirm();
  assert.deepEqual(body.bought,{lot:'new',name:'Flea market',price:'25.00',date:'2026-12-01',place_id:'p1',storage_id:'s1'});
  assert.deepEqual(body.items.map(r=>r.lot_id),[null,null,null,null]);

  // Switching off brings each row's lot back and sends no bought key; switching back keeps typed values.
  await toggle(false);
  assert.equal(nodes['bought-form'].hidden,true);
  assert.equal(select(0,3,1).value,'1');assert.equal(select(1,3,1).value,'');assert.equal(select(3,3,1).value,'1');
  assert.ok(!td(1,6).children.map(c=>c.textContent).includes('Adds to the row above'));
  await nodes.confirm.trigger();body=lastConfirm();
  assert.equal('bought' in body,false);assert.deepEqual(body.items.map(r=>r.lot_id),[1,null,null,1]);
  await toggle(true);
  assert.equal(nodes['bought-name'].value,'  Flea market  ');assert.equal(nodes['bought-price'].value,' 25.00 ');
  // Existing lot: button names it once chosen; payload sends its id only.
  await chooseLot('existing');
  assert.equal(nodes['bought-existing'].hidden,false);assert.equal(nodes['bought-fields'].hidden,true);
  assert.equal(nodes.confirm.textContent,'Add 4 items');
  await setVal(nodes['bought-lot'],'1','change');
  assert.equal(nodes.confirm.textContent,'Add 4 items to Synthetic lot');
  await nodes.confirm.trigger();
  assert.deepEqual(lastConfirm().bought,{lot:'1'});
  // One remaining loose row uses singular wording.
  await setVal(select(1,6),'skip');await setVal(select(2,6),'skip');await setVal(select(3,6),'skip');
  assert.equal(nodes['bought-note'].textContent,'This item goes into the lot.');
  // Refused confirm keeps the switch and all fields.
  await chooseLot('new');
  failing={path:'/confirm',answer:async()=>({ok:false,status:400,json:async()=>({error:'Bad lot'})})};
  await nodes.confirm.trigger();
  assert.equal(nodes.message.textContent,'Bad lot');assert.equal(nodes['bought-on'].checked,true);
  assert.equal(nodes['bought-name'].value,'  Flea market  ');assert.equal(nodes['bought-price'].value,' 25.00 ');
  failing=null;

  // Sets: copies counted by quantity, split sentence updates on quantity and price input.
  mergeItems=[{...setRow,quantity:2}];
  await nodes.review.trigger();
  assert.equal(nodes.bought.hidden,false);assert.equal(nodes['bought-on'].checked,false);
  assert.equal(nodes['bought-title'].textContent,'These sets were bought together');
  assert.equal(nodes['bought-note'].textContent,'Sets are not kept in a lot. Price, date and place are saved on each copy.');
  assert.equal(nodes['bought-price-label'].textContent,'Price paid for all 2 sets');
  await toggle(true);
  assert.equal(nodes['bought-kind'].hidden,true);assert.equal(nodes['bought-existing'].hidden,true);assert.equal(nodes['bought-name-field'].hidden,true);assert.equal(nodes['bought-fields'].hidden,false);
  await setVal(nodes['bought-price'],'50','input');await setVal(nodes['bought-date'],'2026-12-02','change');
  assert.equal(nodes['bought-split'].hidden,false);assert.equal(nodes['bought-split'].textContent,'Split evenly: €25.00 for each set.');
  const qtyInput=td(0,2).children[0];await setVal(qtyInput,'3','input');
  assert.equal(nodes['bought-price-label'].textContent,'Price paid for all 3 sets');
  assert.equal(nodes['bought-split'].textContent,'Split evenly: €16.67 for 2 sets and €16.66 for 1 set. You can change the price of one set later on its page.');
  await nodes.confirm.trigger();
  assert.deepEqual(lastConfirm().bought,{lot:null,price:'50',date:'2026-12-02',place_id:null,storage_id:null});

  // Hidden for wishlist rows and mixes; appears when set of a mix is skipped and goes again; hidden with switch on sends no bought.
  mergeItems=[{...part,where:'wishlist'}];await nodes.review.trigger();assert.equal(nodes.bought.hidden,true);
  mergeItems=[{...setRow},{...part,lot_id:1}];await nodes.review.trigger();assert.equal(nodes.bought.hidden,true);
  await toggle(true);assert.equal(nodes.bought.hidden,true);assert.equal(select(1,3,1).value,'1');
  await nodes.confirm.trigger();assert.equal('bought' in lastConfirm(),false);
  await setVal(select(0,6),'skip');assert.equal(nodes.bought.hidden,false);assert.equal(select(1,3,1),undefined);
  await setVal(select(0,6),'');assert.equal(nodes.bought.hidden,true);assert.equal(select(1,3,1).value,'1');

  // sessionStorage persistence: saved state comes back on reload, removed lot becomes '', new review starts fresh.
  const store=new Map();
  window.sessionStorage={getItem:k=>store.has(k)?store.get(k):null,setItem:(k,v)=>store.set(k,String(v)),removeItem:k=>store.delete(k)};
  const savedEvents=new Map(), savedLots=root.dataset.lots, plainPlace=nodes['bought-place'];
  // Like a real select: a value without an offered option reads as ''.
  const offeredSelect=ids=>{let chosen='';return Object.defineProperty(new Element('select'),'value',{get:()=>chosen,set:v=>{chosen=ids.includes(v)?v:'';}});};
  try {
   mergeItems=[{...part,lot_id:1},{...part,item_id:21,number:'3002',label:'3002',lot_id:null}];
   await nodes.review.trigger();await toggle(true);
   await setVal(nodes['bought-name'],'Garage sale','input');await setVal(nodes['bought-price'],'18.50','input');
   await setVal(nodes['bought-date'],'2026-12-03','change');await setVal(nodes['bought-place'],'p2','change');await setVal(nodes['bought-storage'],'s2','change');
   const keptRaw=JSON.parse(store.get('bw-add-review'));
   assert.deepEqual(keptRaw.bought,{on:true,lot:'new',existing:'',name:'Garage sale',price:'18.50',date:'2026-12-03',place_id:'p2',storage_id:'s2'});
   [...Object.values(nodes),...Object.values(groups).flat()].forEach(el=>{savedEvents.set(el,el.events);el.events={};});
   nodes['bought-place']=offeredSelect(['p2']);
   vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/web/toni/bw-add.js'),'utf8'),context);
   assert.equal(nodes['bought-on'].checked,true);assert.equal(nodes['bought-form'].hidden,false);
   assert.equal(nodes['bought-name'].value,'Garage sale');assert.equal(nodes['bought-price'].value,'18.50');
   assert.equal(nodes['bought-date'].value,'2026-12-03');assert.equal(nodes['bought-place'].value,'p2');assert.equal(nodes['bought-storage'].value,'s2');
   await nodes.confirm.trigger();
   assert.deepEqual(lastConfirm().bought,{lot:'new',name:'Garage sale',price:'18.50',date:'2026-12-03',place_id:'p2',storage_id:'s2'});
   store.set('bw-add-review',JSON.stringify({...keptRaw,bought:{...keptRaw.bought,lot:'existing',existing:'1'}}));
   root.dataset.lots='[]';
   [...Object.values(nodes),...Object.values(groups).flat()].forEach(el=>{el.events={};});
   vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/web/toni/bw-add.js'),'utf8'),context);
   assert.equal(nodes['bought-lot'].value,'');assert.equal(nodes['bought-kind'].hidden,true);assert.equal(nodes['bought-fields'].hidden,false);
   // A kept place that is no longer offered leaves the state too, so it is neither kept again nor sent.
   store.set('bw-add-review',JSON.stringify({...keptRaw,bought:{...keptRaw.bought,place_id:'gone'}}));
   [...Object.values(nodes),...Object.values(groups).flat()].forEach(el=>{el.events={};});
   vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/web/toni/bw-add.js'),'utf8'),context);
   assert.equal(nodes['bought-place'].value,'');assert.equal(JSON.parse(store.get('bw-add-review')).bought.place_id,'');
   await nodes.confirm.trigger();assert.equal(lastConfirm().bought.place_id,null);
  } finally {
   savedEvents.forEach((ev,el)=>{el.events=ev;});nodes['bought-place']=plainPlace;root.dataset.lots=savedLots;delete window.sessionStorage;
  }
  await nodes.review.trigger();
  assert.equal(nodes['bought-on'].checked,false);assert.equal(nodes['bought-form'].hidden,true);assert.equal(nodes['bought-name'].value,'');
  mergeItems=null;
 }
 // Wishlist links open a prefilled paste intake without starting a search or a write.
 groups.mode.forEach(r=>r.checked=r.value==='paste');nodes.paste.value='bl-figure';
 const modePanels=['search','paste','file','photo'].map(mode=>Object.assign(new Element(),{dataset:{mode}}));
 const queryAll=root.querySelectorAll;root.querySelectorAll=s=>s==='[data-mode]'?modePanels:queryAll(s);
 const beforePrefill=requests.length;
 vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/web/toni/bw-add.js'),'utf8'),context);
 assert.equal(nodes.review.textContent,'Review 1 item');
 assert.deepEqual(modePanels.map(p=>p.hidden),[true,false,true,true]);
 assert.equal(requests.length,beforePrefill);
 console.log('Brick Work Add runtime: review guard, safe identity text, filters, the unknown-number offers, explicit photo choice, confirm and Undo passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
