// UI-lists: set card layout (kit 1c), Parts table cells (7a), By lot grouping, quick chips, group-by picks, select switch (12i).
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Node {
 constructor(){this.events={};this.attrs={};this.dataset={};this.nodes={};this.groups={};this.children=[];this.value='';this.hidden=false;this.disabled=false;this.textContent='';this.style={};this.options=[];this.tagName='DIV';this.className='';}
 addEventListener(n,f){this.events[n]=f;}
 matches(s){return s.split(',').some(selector=>{const m=selector.match(/^\[data-([a-z-]+)\]$/);return m?Object.hasOwn(this.dataset,m[1].replace(/-([a-z])/g,(_,c)=>c.toUpperCase())):selector.startsWith('.')?this.className.split(' ').includes(selector.slice(1)):this.tagName===selector.toUpperCase();});}
 querySelector(s){return this.nodes[s]||this.querySelectorAll(s)[0]||null;}
 querySelectorAll(s){return this.groups[s]||this.children.flatMap(n=>[...(n.matches(s)?[n]:[]),...n.querySelectorAll(s)]);}
 closest(s){return this.matches(s)?this:this.parentElement?.closest(s);}
 append(...nodes){for(const n of nodes){n.parentElement=this;this.children=this.children.filter(c=>c!==n);this.children.push(n);if(n.tagName==='OPTION')this.options.push(n);}}
 replaceChildren(...nodes){this.children=[];this.options=[];this.append(...nodes);}
 setAttribute(k,v){this.attrs[k]=String(v);}
 getAttribute(k){return Object.hasOwn(this.attrs,k)?this.attrs[k]:null;}
 removeAttribute(k){delete this.attrs[k];}
 get selectedIndex(){return this.options.findIndex(o=>o.value===this.value);}
 hasAttribute(k){return k==='data-bc-main';}
 remove(){this.removed=true;if(this.parentElement)this.parentElement.children=this.parentElement.children.filter(n=>n!==this);this.parentElement=null;}
 focus(){}
 after(n){this.afterNode=n;n.parentElement=this.parentElement;}
 async trigger(n='click',extra={}){return this.events[n]?.({preventDefault(){},currentTarget:this,target:this,...extra});}
}
const texts=node=>[node.textContent,...node.children.flatMap(texts)].filter(Boolean);
function load(records,{kind='P',pageSize=15,defaultGroup='',groupOptions=null,saved=null,detail=false,scope=false,query=''}={}){
 const list=new Node(),container=new Node(),search=new Node(),sort=new Node(),direction=new Node(),group=new Node(),source=new Node(),count=new Node();
 sort.value='number';direction.value='asc';
 list.dataset.bcPageSize=String(pageSize);if(defaultGroup)list.dataset.bcDefaultGroup=defaultGroup;
 const defaults={type:kind,quantity:1,entity:'stock',ids:['x'],condition:['used'],status:[''],storage:['null'],place:['null'],flags:[],lot:['null'],lot_links:[],tags:[]};
 const full=records.map((r,i)=>({...defaults,number:'n'+String(i).padStart(3,'0'),name:'Name '+i,...r}));
 const fields=[...new Set(full.flatMap(Object.keys))];
 source.textContent=JSON.stringify({fields,rows:full.map(r=>Object.fromEntries(fields.flatMap((k,i)=>r[k]===undefined?[]:[[i,r[k]]])))});
 const control=(name,options)=>{const c=new Node();c.dataset.bcFilter=name;c.parentElement={firstChild:{textContent:name}};c.options=options.map(o=>({value:o,textContent:o||'All'}));return c;};
 const problem=control('problem',['','damaged','missing']),lot=control('lot',['','any','null','lot-1','lot-2']);
 lot.options=[{value:'',textContent:'All'},{value:'any',textContent:'In a lot'},{value:'null',textContent:'No lot'},{value:'lot-1',textContent:'Lot 1'},{value:'lot-2',textContent:'Lot 2'}];
 const picks=['','lot'].map(v=>{const b=new Node();b.tagName='BUTTON';b.dataset.bcGroupPick=v;return b;});
 const quick=[['',''],['problem:damaged',''],['lot:any',''],['lot:null','']].map(([v])=>{const b=new Node();b.tagName='BUTTON';b.dataset.bcQuick=v;const total=new Node();total.className='mono';b.append(total);return b;});
 const apply=new Node(),toggle=new Node(),cancel=new Node(),bar=new Node();toggle.setAttribute('role','switch');toggle.dataset.bcSelect='';cancel.dataset.bcSelect='';
 list.nodes={'[data-bc-rows]':container,'[data-bc-records]':source,'[data-bc-search]':search,'[data-bc-sort]':sort,'[data-bc-direction]':direction,'[data-bc-count]':count,'[data-bc-group]':group,'[data-bc-apply]':apply,'[data-bc-selection-bar]':bar};
 // Parts and Minifigures (#20): the Stock scope has a default (loose), two chips and a headline that follows it.
 const stock=control('stock',['loose','sets']);stock.dataset.bcDefault='loose';stock.value='loose';
 const scopePicks=['loose','sets'].map(v=>{const b=new Node();b.tagName='BUTTON';b.dataset.bcPick='stock';b.dataset.value=v;return b;});
 const headline=new Node(),subline=new Node();
 list.groups={'[data-bc-filter]':scope?[problem,lot,stock]:[problem,lot],'[data-bc-pick]':scope?scopePicks:[],'[data-bc-group-pick]':picks,'[data-bc-quick]':quick,'[data-bc-select]':[toggle,cancel]};
 const root=new Node();root.dataset={bcCollectionList:'',saveUrl:'/x/ACTION',csrf:'c',type:kind,editable:'true',itemBase:'/i/0',imageBase:'/img/0',lotBase:'/lots/LOT',wishBase:'/w/0',unresolvedUrl:'/u'};root.groups={'[data-bc-list]':[list]};if(detail)delete root.dataset.bcCollectionList;
 const doc=new Node();doc.querySelector=s=>s==='#bw-collection'?root:null;doc.createElement=tag=>{const n=new Node();n.tagName=tag.toUpperCase();return n;};
 const stored=new Map();if(saved)stored.set('bw-collection-list:/collection/'+kind+':0',JSON.stringify(saved));
 const basis=new Node();root.nodes['[data-bc-price-basis]']=basis;if(scope){root.nodes['[data-bc-headline]']=headline;root.nodes['[data-bc-subline]']=subline;}if(groupOptions)group.options=groupOptions.map(value=>({value}));
 const context={window:{addEventListener(){},scrollY:0,scrollTo(){},history:{replaceState(){}}},document:doc,sessionStorage:{getItem:k=>stored.get(k)||null,setItem:(k,v)=>stored.set(k,v),removeItem:k=>stored.delete(k)},location:{pathname:'/collection/'+kind,search:query,reload(){}},URLSearchParams,requestAnimationFrame:f=>f(),fetch:async()=>({})};
 vm.runInNewContext(fs.readFileSync('static/web/toni/widths.js','utf8')+fs.readFileSync('static/web/toni/bw-request.js','utf8'),context);
 vm.runInNewContext(fs.readFileSync('static/web/toni/images.js','utf8'),context);
 vm.runInNewContext(fs.readFileSync('static/web/toni/formatting.js','utf8')+fs.readFileSync('static/web/toni/bw-collection.js','utf8'),context);
 return {stock,scopePicks,headline,subline,basis,container,group,picks,quick,problem,lot,count,apply,toggle,cancel,bar,root,api:context.window.BrickCollection,rows:()=>container.querySelectorAll('[data-bc-row]'),headings:()=>container.querySelectorAll('[data-bc-group-heading]')};
}
(async()=>{
 // Kit 1c set card: subline "theme / sub-theme · year", pill left and price right, gap count and date below, tags last.
 const {api,root}=load([{}],{kind:'S'});
 const set=api.decodeRecords({fields:['type','number','name','theme','subtheme','year','entity','ids','status','quantity','price','defects','tags','lot_links','flags'],rows:[{0:'S',1:'6080-1',2:"King's Castle",3:'Castle',4:'Lion Knights',5:1984,6:'copy',7:['c1'],8:['',''],9:2,10:['EUR','189.00','2026-10-08',true,'€189.00','8 Oct'],11:'5 missing',12:['Display','Gift'],13:[],14:[]}]})[0];
 const card=api.buildRow(set,root.dataset,false,()=>{});
 assert.ok(texts(card).includes('Castle / Lion Knights · 1984'),'theme and sub-theme precede the year');
 const foot=card.querySelector('.bc-card-foot'),main=foot.children[0],sub=foot.children[1],tags=foot.children[2];
 assert.equal(main.className,'bc-foot-main');assert.deepEqual(texts(main),['Not checked','€189.00']);
 assert.ok(texts(card).every(t=>t!=='Unknown'),'one label for the unknown state');
 assert.equal(main.children[0].children.length,1,'identical unknown statuses collapse into one pill');
 assert.equal(main.children[0].children[0].className,'bc-status unknown');
 assert.equal(sub.className,'bc-foot-sub');assert.deepEqual(texts(sub),['2 copies · 5 missing','8 Oct · stale']);
 assert.equal(tags.className,'bc-tags');assert.deepEqual(tags.children.map(t=>t.textContent),['Display','Gift']);
 const bare=api.buildRow(api.decodeRecords({fields:['type','number','year','entity','ids','status'],rows:[{0:'S',1:'x-1',2:1973,3:'copy',4:['c'],5:['incomplete']}]})[0],root.dataset,false,()=>{});
 assert.ok(texts(bare).includes('1973'));assert.ok(texts(bare).includes('no sales'));assert.equal(bare.querySelector('.bc-tags'),null);
 // Wishes keep the plain foot and never take a sub-theme.
 // Parts table cells (kit 7a).
 const P=load([{}],{kind:'P'});
 const part=P.api.decodeRecords({fields:['type','number','name','colour','quantity','damaged','missing','in_sets','lot_links','price','entity','ids'],rows:[{0:'P',1:'3004',2:'Brick 1 x 2',3:'Black',4:30,5:2,6:1,7:4,8:[['lot-1','Lot 1']],9:['EUR','0.08','2026-10-08',false,'€0.08','8 Oct'],10:'stock',11:['s']}]})[0];
 const row=P.api.buildRow(part,P.root.dataset,false,()=>{});
 const cells=row.children.filter(c=>c.className.split(' ').includes('bc-cell'));
 assert.equal(cells.length,4);
 assert.deepEqual(cells.map(c=>c.className.split(' ')[1]),['bc-cell-damaged','bc-cell-lot','bc-cell-price','bc-cell-qty']);
 assert.deepEqual(texts(cells[0]),['Damaged or missing ','2 damaged','1 missing']);assert.deepEqual(texts(cells[1]),['Lot ','Lot 1']);
 assert.equal(cells[1].children[1].href,'/lots/lot-1');
 assert.deepEqual(texts(cells[2]),['Used price ','€0.08','8 Oct']);assert.deepEqual(texts(cells[3]),['Quantity ','×30','4 in sets']);
 assert.equal(row.querySelector('.bc-identity-top').children[0].textContent,'Black');
 const loose=P.api.buildRow(P.api.decodeRecords({fields:['type','number','quantity','entity','ids'],rows:[{0:'P',1:'x',2:3,3:'stock',4:['s']}]})[0],P.root.dataset,false,()=>{});
 assert.deepEqual(loose.children.filter(c=>c.className.split(' ').includes('bc-cell')).map(texts).map(t=>t.join(' ')),['No damaged pieces','No lot —','Used price  no sales','Quantity  ×3']);
 // #20 review: under In sets a row's ids are the loose stock, so it offers no selection (a bulk action would hit the wrong pieces).
 { const held=P.api.decodeRecords({fields:['type','number','quantity','in_sets','entity','ids'],rows:[{0:'P',1:'x',2:2,3:10,4:'stock',5:['s']}]})[0];
   assert.ok(P.api.buildRow(held,P.root.dataset,true,()=>{}).querySelector('[data-bc-selected]'));
   held.scope='sets';assert.equal(P.api.buildRow(held,P.root.dataset,true,()=>{}).querySelector('[data-bc-selected]'),null); }
 // Gear, Books and Catalogs: a card without a picture shows the number once, in the tile; with a picture or for other kinds nothing changes (#153).
 for (const [type,number] of [['G','gear-01'],['B','ISBN 9780000000001'],['C','1976 Catalog']]) {
  const K=load([{}],{kind:type});
  const plain=K.api.buildRow(K.api.decodeRecords({fields:['type','number','source','name','entity','ids'],rows:[{0:type,1:number,2:'bricklink',3:'Some item',4:'stock',5:['s']}]})[0],K.root.dataset,false,()=>{});
  const dupe=plain.querySelector('.bc-tile-dupe');
  assert.ok(dupe&&dupe.textContent===number+' (BrickLink)',type+': the name line keeps a copy for the list view (its tile clips)');
  const shown=texts(plain).filter(t=>t.includes(number));
  assert.equal(shown.length,2,type+': tile and the list-only copy, got '+JSON.stringify(shown));
  assert.equal(plain.querySelector('.bc-picture').children[0].textContent,number+' (BrickLink)');
  const pic=K.api.buildRow(K.api.decodeRecords({fields:['type','number','source','name','image','entity','ids'],rows:[{0:type,1:number,2:'bricklink',3:'Some item',4:'img1',5:'stock',6:['s']}]})[0],K.root.dataset,false,()=>{});
  assert.deepEqual(texts(pic).filter(t=>t.includes(number)),[number+' (BrickLink)'],type+': with a picture the number sits above the name');
 }
 const keepsTwice=P.api.buildRow(P.api.decodeRecords({fields:['type','number','entity','ids'],rows:[{0:'P',1:'3004',2:'stock',3:['s']}]})[0],P.root.dataset,false,()=>{});
 assert.equal(texts(keepsTwice).filter(t=>t==='3004').length,2,'other kinds keep tile and identity');
 // Filters: lot "any" and groupValue.
 const rows=[{number:'a',lot:['null']},{number:'b',lot:['lot-1']},{number:'c',lot:['null','lot-2']}];
 assert.deepEqual(api.filterRows(rows,'',{lot:'any'}).map(r=>r.number),['b','c']);
 assert.deepEqual(api.filterRows(rows,'',{lot:'null'}).map(r=>r.number),['a','c']);
 assert.equal(api.groupValue({lot:['null','lot-2']},'lot'),'lot-2');assert.equal(api.groupValue({lot:['null']},'lot'),'null');assert.equal(api.groupValue({lot:[]},'lot'),'');
 assert.deepEqual(api.filterRows(rows,'',{},'number','asc','lot').map(r=>r.number),['b','c','a'],'lots sort by name, rows without a lot last');
{ // #20 review: Quantity sorts by the count the scope shows (loose, or in sets)
  const held=[{number:'a',name:'A',quantity:20,in_sets:1,stock:['loose','sets']},{number:'b',name:'B',quantity:0,in_sets:100,stock:['sets']},{number:'c',name:'C',quantity:5,in_sets:7,stock:['loose','sets']}];
  assert.deepEqual(api.filterRows(held,'',{stock:'sets'},'quantity','asc').map(r=>r.number),['a','c','b'],'In sets sorts by in-set count');
  assert.deepEqual(api.filterRows(held,'',{stock:'loose'},'quantity','asc').map(r=>r.number),['c','a'],'Loose sorts by loose count');
}
 // By lot grouping with counts, Open links and the Flat toggle.
 const parts=[...Array.from({length:3},(_,i)=>({lot:['lot-1'],lot_links:[['lot-1','Lot 1']],damaged:i?0:1})),{lot:['lot-2'],lot_links:[['lot-2','Lot 2']]},{},{}];
 const h=load(parts,{defaultGroup:'lot'});
 assert.equal(h.group.value,'lot','default grouping is By lot');
 const heads=h.headings();assert.deepEqual(heads.map(x=>x.textContent),['Lot 1','Lot 2','No lot']);
 assert.deepEqual(heads.map(x=>x.children[0].textContent),[' · 3 parts',' · 1 part',' · 2 parts']);
 assert.equal(heads[0].children[1].href,'/lots/lot-1');assert.equal(heads[0].children[1].getAttribute('aria-label'),'Open lot Lot 1');assert.equal(heads[2].children.length,1,'no Open link without a lot');
 assert.equal(h.picks[0].getAttribute('aria-pressed'),'false');assert.equal(h.picks[1].getAttribute('aria-pressed'),'true');
 await h.picks[0].trigger();assert.equal(h.group.value,'');assert.equal(h.headings().length,0);assert.equal(h.picks[0].getAttribute('aria-pressed'),'true');
 await h.picks[1].trigger();assert.equal(h.group.value,'lot');assert.equal(h.headings().length,3);
 // Quick chips: All clears the family; each chip sets one filter.
 assert.equal(h.quick[0].getAttribute('aria-pressed'),'true');
 await h.quick[1].trigger();assert.equal(h.problem.value,'damaged');assert.equal(h.count.textContent,'1 to 1 of 1');
 assert.deepEqual(h.quick.map(b=>b.getAttribute('aria-pressed')),['false','true','false','false']);
 await h.quick[2].trigger();assert.equal(h.problem.value,'');assert.equal(h.lot.value,'any');assert.equal(h.count.textContent,'1 to 4 of 4');
 await h.quick[3].trigger();assert.equal(h.lot.value,'null');assert.equal(h.count.textContent,'1 to 2 of 2');
 await h.quick[0].trigger();assert.equal(h.lot.value,'');assert.equal(h.count.textContent,'1 to 6 of 6');
 assert.equal(h.apply.textContent,'Show 6 parts');
 // Select mode switch mirrors the state.
 await h.toggle.trigger();assert.equal(h.toggle.getAttribute('aria-checked'),'true');assert.equal(h.bar.hidden,false);
 await h.cancel.trigger();assert.equal(h.toggle.getAttribute('aria-checked'),'false');assert.equal(h.bar.hidden,true);
 // Pages keep the filters: 20 damaged parts over two pages.
 const many=load(Array.from({length:40},(_,i)=>({damaged:i%2}))),next=many.container.afterNode.children.find(c=>c.className.includes('bc-page-next'));
 await many.quick[1].trigger();assert.equal(many.count.textContent,'1 to 15 of 20');
 await next.trigger();assert.equal(many.count.textContent,'16 to 20 of 20');assert.equal(many.problem.value,'damaged');assert.equal(many.rows().length,5);
 // Detail pages carry the item's type on the root: the count names the list's own noun, never that type's.
 const det=load([{},{}],{kind:'M',detail:true});assert.equal(det.count.getAttribute('aria-label'),'1 to 2 of 2 results');
 // Price basis wording comes from the whole filtered list, not the current page.
 const priced=Array.from({length:30},(_,i)=>i>=20?{price:['EUR','1.00','2026-10-08',false,'€1.00','8 Oct'],price_basis:['used','sold','bricklink']}:{});
 const pb=load(priced,{kind:'S'});
 assert.equal(pb.basis.textContent,' · prices are used averages from BrickLink');
 const nextBtn=pb.container.afterNode.children.find(c=>c.className.includes('bc-page-next'));await nextBtn.trigger();
 assert.equal(pb.basis.textContent,' · prices are used averages from BrickLink');
 // Group headings use the list noun ("booklets" on Instructions).
 const ins=load([{lot:['lot-1'],lot_links:[['lot-1','Lot 1']]},{lot:['lot-1'],lot_links:[['lot-1','Lot 1']]}],{kind:'I',defaultGroup:'lot'});
 assert.equal(ins.headings()[0].children[0].textContent,' · 2 booklets');
 // A saved grouping the list does not offer falls back to None.
 const sets=load([{}],{kind:'S',groupOptions:['','theme','storage'],saved:{group:'lot'}});assert.equal(sets.group.value,'');
 const keeps=load([{}],{kind:'S',groupOptions:['','theme','storage'],saved:{group:'theme'}});assert.equal(keeps.group.value,'theme');
 // #180: a count of 1 takes the singular noun, in the subtitle count and the Show button, for every kind.
 for(const [kind,one,many] of [['S','set','sets'],['M','minifigure','minifigures'],['P','part','parts'],['I','booklet','booklets'],['O','box','boxes'],['G','gear','gear'],['B','book','books'],['C','catalog','catalogs'],['?','item','unresolved items'],['wish','wish','wishes']])
  for(const [n,noun] of [[1,one],[2,many]]){const h=load(Array.from({length:n},()=>({type:kind})),{kind,pageSize:0});assert.equal(h.count.textContent,n+' '+noun,kind+' count '+n);assert.equal(h.apply.textContent,'Show '+n+' '+noun,kind+' button '+n);}
 // #20: Parts and Minifigures open on loose stock; In sets shows what sits inside set copies; the headline follows the scope.
 const mix=[{quantity:30,in_sets:4,damaged:1,lot:['lot-1']},{quantity:2},{quantity:0,in_sets:10},{quantity:0,in_sets:5,in_sets_damaged:2}];
 const S=load(mix,{scope:true});
 assert.equal(S.stock.value,'loose');assert.equal(S.count.textContent,'1 to 2 of 2','the default view lists the loose rows only');
 assert.equal(S.headline.textContent,'1 part has damaged pieces');assert.equal(S.subline.textContent,'32 loose parts · 2 entries in 1 lot','the loose total is the rail count');
 assert.deepEqual(S.quick.map(b=>b.children[0].textContent),['2','1','1','1'],'quick chip counts follow the scope');
 assert.deepEqual(S.scopePicks.map(b=>b.getAttribute('aria-pressed')),['true','false']);
 await S.scopePicks[1].trigger();
 assert.equal(S.stock.value,'sets');assert.equal(S.count.textContent,'1 to 3 of 3');assert.equal(S.headline.textContent,'19 parts in sets');assert.equal(S.subline.textContent,'3 entries · 32 loose');
 assert.deepEqual(S.quick.map(b=>b.children[0].textContent),['3','1','1','2'],'#463: the Damaged chip counts the pieces inside sets only (the loose damage of the first row is not one)');
 const tagged=mix.map(r=>({...r,stock:[...(r.quantity?['loose']:[]),...(r.in_sets?['sets']:[])]}));
 assert.equal(S.api.filterRows(tagged,'',{stock:'sets',problem:'damaged'}).length,1,'#463: the problem filter counts in-set pieces under In sets');
 assert.equal(S.api.filterRows(tagged,'',{stock:'loose',problem:'damaged'}).length,1,'#463: and loose pieces under Loose');
 assert.equal(S.api.scopeHeadline('P',tagged,'sets').title,'19 parts in sets');
 assert.equal(S.api.scopeHeadline('P',[{stock:['loose'],quantity:3,in_sets:2,in_sets_damaged:1}],'loose').title,'No parts have damaged pieces','#463: damage inside a set is not loose damage');
 assert.deepEqual(S.scopePicks.map(b=>b.getAttribute('aria-pressed')),['false','true']);
 const inSetsRow=texts(S.rows()[0]).join('|');assert.ok(inSetsRow.includes('×4')||inSetsRow.includes('×10')||inSetsRow.includes('×5'),'the quantity cell shows the count in sets: '+inSetsRow);
 assert.ok(!texts(S.rows()[0]).some(t=>t==='×0'),'a row held only in sets never reads ×0');
 await S.scopePicks[1].trigger();assert.equal(S.stock.value,'loose','the active In sets chip goes back to loose, never to Any');
 // A stored list state from before has a Stock filter of '' or none at all: both open on loose. A stored In sets stays.
 for(const old of [{filters:{problem:''}},{filters:{stock:''}}]){const o=load(mix,{scope:true,saved:old});assert.equal(o.stock.value,'loose');assert.equal(o.count.textContent,'1 to 2 of 2');}
 const kept=load(mix,{scope:true,saved:{filters:{stock:'sets'}}});assert.equal(kept.stock.value,'sets');assert.equal(kept.count.textContent,'1 to 3 of 3');
 // A link asks for the In sets scope with ?stock=sets; an empty parameter still opens on loose.
 const linked=load(mix,{scope:true,query:'?stock=sets'});assert.equal(linked.stock.value,'sets');assert.equal(linked.count.textContent,'1 to 3 of 3');assert.equal(linked.headline.textContent,'19 parts in sets');
 const empty=load(mix,{scope:true,query:'?stock='});assert.equal(empty.stock.value,'loose');assert.equal(empty.count.textContent,'1 to 2 of 2');
 // Minifigures: the same scope, the headline counts figures.
 const M=load([{quantity:3},{quantity:0,in_sets:2},{quantity:1,in_sets:1}],{kind:'M',scope:true});
 assert.equal(M.headline.textContent,'4 loose minifigures');assert.equal(M.subline.textContent,'2 different minifigures · 3 in sets');
 await M.scopePicks[1].trigger();assert.equal(M.headline.textContent,'3 minifigures in sets');assert.equal(M.subline.textContent,'2 different minifigures · 4 loose');
 const one=api.scopeHeadline('M',[{stock:['loose'],quantity:1}],'loose');assert.equal(one.title,'1 loose minifigure');assert.equal(one.sub,'1 different minifigure · 0 in sets');
 console.log('lists runtime ok');
})().catch(e=>{console.error(e);process.exit(1);});
