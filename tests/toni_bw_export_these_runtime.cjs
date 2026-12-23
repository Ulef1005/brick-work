// #470: the "Export these" link follows the list's search, filters and stock scope to the Export page.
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
function load(records,{kind='P',base='',noStock=false,query=''}={}){
  const list=new Node(),container=new Node(),search=new Node(),sort=new Node(),direction=new Node(),group=new Node(),count=new Node(),apply=new Node(),bar=new Node();
  sort.value='number';direction.value='asc';
  const defaults={type:kind,quantity:1,entity:'stock',ids:['x'],condition:['used'],status:[''],storage:['null'],place:['null'],flags:[],lot:['null'],lot_links:[],tags:[]};
  const full=records.map((r,i)=>({...defaults,number:'n'+String(i).padStart(3,'0'),name:'Name '+i,...r}));
  const fields=[...new Set(full.flatMap(Object.keys))];
  const source=new Node();source.textContent=JSON.stringify({fields,rows:full.map(r=>Object.fromEntries(fields.flatMap((k,i)=>r[k]===undefined?[]:[[i,r[k]]])))});
  const control=name=>{const c=new Node();c.dataset.bcFilter=name;c.parentElement={firstChild:{textContent:name}};c.options=[{value:'',textContent:'All'},{value:'used',textContent:'Used'}];return c;};
  const status=control('status'),problem=control('problem'),stock=control('stock');
  if(!noStock){stock.dataset.bcDefault='loose';stock.value='loose';}
  list.nodes={'[data-bc-rows]':container,'[data-bc-records]':source,'[data-bc-search]':search,'[data-bc-sort]':sort,'[data-bc-direction]':direction,'[data-bc-count]':count,'[data-bc-apply]':apply,'[data-bc-selection-bar]':bar};
  list.groups={'[data-bc-filter]':noStock?[status,problem]:[status,problem,stock]};
  const exportLink=new Node();exportLink.tagName='A';exportLink.dataset.bcExportThese='';exportLink.dataset.bcExportBase=base;exportLink.setAttribute('href',base);
  const root=new Node();root.dataset={bcCollectionList:'',saveUrl:'/x/ACTION',csrf:'c',type:kind,editable:'true',itemBase:'/i/0',imageBase:'/img/0',lotBase:'/lots/LOT',wishBase:'/w/0',unresolvedUrl:'/u',bcExportBase:base};
  root.nodes={'[data-bc-export-these]':exportLink,'[data-bc-price-basis]':new Node()};root.groups={'[data-bc-list]':[list]};
  const doc=new Node();doc.querySelector=s=>s==='#bw-collection'?root:null;doc.createElement=tag=>{const n=new Node();n.tagName=tag.toUpperCase();return n;};
  const context={window:{addEventListener(){},scrollY:0,scrollTo(){},history:{replaceState(){}}},document:doc,sessionStorage:{getItem:()=>null,setItem(){},removeItem(){}},location:{pathname:'/collection/'+kind,search:query,reload(){}},URLSearchParams,requestAnimationFrame:f=>f(),fetch:async()=>({})};
  vm.runInNewContext(fs.readFileSync('static/web/toni/images.js','utf8'),context);
  vm.runInNewContext(fs.readFileSync('static/web/toni/formatting.js','utf8')+fs.readFileSync('static/web/toni/bw-request.js','utf8')+fs.readFileSync('static/web/toni/bw-collection.js','utf8'),context);
  return {exportLink,search,status,problem,stock,list,root,api:context.window.BrickCollection};
}
(async()=>{
  // The server renders the base (table and from); the script appends the list's own state.
  const base='/workbench/sync/export/formats?table=part&from=P';
  const h=load([{number:'3001',name:'Brick'},{number:'3002',name:'Plate'}],{kind:'P',base});
  assert.equal(h.exportLink.getAttribute('href'),base+'&f_stock=loose','the loose scope rides along on the first render');
  assert.equal(h.exportLink.hidden,false,'Loose shows the link');
  // A filter change rewrites the href without losing the base.
  h.status.value='used';await h.status.trigger('change');
  const filtered=h.exportLink.getAttribute('href');
  assert.ok(filtered.startsWith(base+'&'),'the base is kept once');
  assert.ok(filtered.includes('f_status=used'),'a non-empty filter is passed as f_<key>');
  assert.ok(!filtered.includes('f_problem='),'an empty filter is left out');
  // Search typing adds q and rewrites on every render.
  h.search.value='brick 1 x 2';await h.search.trigger('input');
  assert.ok(h.exportLink.getAttribute('href').includes('q=brick+1+x+2'),'the current search text is passed as q');
  // The In sets scope hides the link; Loose brings it back.
  h.stock.value='sets';await h.stock.trigger('change');
  assert.equal(h.exportLink.hidden,true,'In sets hides the link');
  h.stock.value='loose';await h.stock.trigger('change');
  assert.equal(h.exportLink.hidden,false,'Loose shows the link again');
  // A list with no scope (Sets) keeps the bare base and stays visible.
  const sBase='/workbench/sync/export/formats?table=set&from=S';
  const s=load([{number:'1000-1',name:'Castle'}],{kind:'S',base:sBase,noStock:true});
  assert.equal(s.exportLink.hidden,false,'no scope shows the link');
  assert.equal(s.exportLink.getAttribute('href'),sBase,'no filters means no appended parameters');
  console.log('export these runtime ok');
})().catch(e=>{console.error(e);process.exit(1);});
