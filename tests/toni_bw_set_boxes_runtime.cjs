/* #1577: the folding aside boxes of a set copy. Runs static/web/toni/bw-collection.js against a small fake DOM and a fake localStorage:
   a toggle opens and shuts a box and stores it, a reload applies the stored state over the server's default, the fetch status line stays
   outside the hidden body, and a replaced prices card gets the stored state again. */
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');

class El {
 constructor(tag,{dataset={},classes=[],attrs={},hidden=false}={}){
  this.tag=tag;this.dataset={...dataset};this.classes=new Set(classes);this.attrs=new Map(Object.entries(attrs));this.hidden=hidden;
  this.children=[];this.parent=null;this.textContent='';this.disabled=false;
  this.classList={add:c=>this.classes.add(c),remove:c=>this.classes.delete(c),contains:c=>this.classes.has(c),toggle:(c,force)=>{const on=force===undefined?!this.classes.has(c):!!force;if(on)this.classes.add(c);else this.classes.delete(c);return on;}};
 }
 add(...kids){for(const k of kids){k.parent=this;this.children.push(k);}return this;}
 append(n){return this.add(n);}
 setAttribute(k,v){this.attrs.set(k,String(v));}
 getAttribute(k){return this.attrs.has(k)?this.attrs.get(k):null;}
 addEventListener(){}
 matches(sel){
  let m;
  if((m=/^\.([\w-]+)$/.exec(sel)))return this.classes.has(m[1]);
  if((m=/^\[([\w-]+)(?:="([^"]*)")?\]$/.exec(sel))){
   const name=m[1],key=name.startsWith('data-')?name.slice(5).replace(/-(\w)/g,(_,c)=>c.toUpperCase()):null;
   const has=key?key in this.dataset:this.attrs.has(name),value=key?this.dataset[key]:this.attrs.get(name);
   return has&&(m[2]===undefined||value===m[2]);
  }
  return false;
 }
 all(){return this.children.flatMap(c=>[c,...c.all()]);}
 querySelectorAll(sel){return this.all().filter(n=>n.matches(sel));}
 querySelector(sel){return this.querySelectorAll(sel)[0]||null;}
 closest(sel){for(let n=this;n;n=n.parent)if(n.matches(sel))return n;return null;}
 replaceWith(next){const i=this.parent.children.indexOf(this);next.parent=this.parent;this.parent.children[i]=next;this.parent=null;}
}

// The #bw-collection root has nothing in it the other parts of the script look for.
const root=new El('div',{dataset:{csrf:'tok',saveUrl:'/save/ACTION',type:'S'}});
root.querySelector=()=>null;root.querySelectorAll=()=>[];

const def=(name,value)=>Object.defineProperty(globalThis,name,{value,configurable:true,writable:true});
const store=new Map();let failWrites=false;
def('window',globalThis);
def('localStorage',{getItem:k=>store.has(k)?store.get(k):null,setItem:(k,v)=>{if(failWrites)throw new Error('quota');store.set(k,String(v));}});
def('sessionStorage',{getItem:()=>null,setItem(){},removeItem(){}});
def('location',{pathname:'/collection/item/1',search:'?copy=c1',href:'http://x/collection/item/1?copy=c1',hash:''});
window.BrickFormatting={nowrapTail:x=>x,resultCount:()=>'',partName:x=>x};
let next=null,jobState='done';
def('DOMParser',class{parseFromString(){return {querySelector:s=>s==='[data-module="prices"]'?next:null};}});
def('fetch',async(url,options)=>{
 if(options&&options.method==='POST')return {ok:true,json:async()=>({status_urls:['/status/1']})};
 if(url==='/status/1')return {ok:true,json:async()=>({events:[{job_state:jobState}]})};
 return {ok:true,text:async()=>'<html></html>'};
});

let listeners={},page=null;
vm.runInThisContext(fs.readFileSync('static/web/toni/bw-request.js','utf8'),{filename:'bw-request.js'});
const source=fs.readFileSync('static/web/toni/bw-collection.js','utf8');

// One aside box as the server renders it: toggle in the header, the status line (prices) after it, the body last.
function box(module,{serverOpen=false,status=false,button=false,notice=false}={}){
 const section=new El('section',{dataset:{fold:'',module,...(module==='prices'?{bcFetchScope:''}:{}),...(notice?{foldNotice:''}:{})}});
 const toggle=new El('button',{classes:['bw-fold-toggle'],attrs:{'aria-expanded':String(serverOpen),'aria-controls':'bw-box-'+module}});
 const refresh=button?new El('button',{dataset:{bcFetchPrices:'["1"]',refreshUrl:'/refresh'}}):null;
 refresh&&(refresh.textContent='Update price');
 section.add(new El('div',{classes:['actions']}).add(new El('h2').add(toggle),...(refresh?[refresh]:[])));
 const line=status?new El('p',{dataset:{bcFetchStatus:''}}):null;
 if(line)section.add(line);
 const body=new El('div',{classes:['bw-fold-body'],hidden:!serverOpen});
 section.add(body);
 return {section,toggle,body,line,refresh};
}
function load(...sections){
 listeners={};page=new El('main').add(...sections);
 def('document',{querySelector:s=>s==='#bw-collection'?root:page.querySelector(s),querySelectorAll:s=>page.querySelectorAll(s),getElementById:id=>id==='bw-collection'?root:null,
  addEventListener:(k,f)=>{(listeners[k]=listeners[k]||[]).push(f);},createElement:()=>new El('p')});
 delete window.BrickSetBoxes;
 vm.runInThisContext(source,{filename:'bw-collection.js'});
}
async function click(target){const event={target,preventDefault(){}};await Promise.all((listeners.click||[]).map(f=>f(event)));}
const stored=()=>JSON.parse(store.get('bw-set-boxes'));
const isOpen=b=>b.toggle.getAttribute('aria-expanded')==='true'&&b.body.hidden===false;
const isShut=b=>b.toggle.getAttribute('aria-expanded')==='false'&&b.body.hidden===true;

(async()=>{
 // A toggle click opens and shuts a box and writes bw-set-boxes, merged with what is there.
 let info=box('info'),value=box('value'),prices=box('prices',{status:true,button:true});
 load(info.section,value.section,prices.section);
 assert.ok(isShut(info)&&isShut(value)&&isShut(prices),'every box starts shut');
 const clickHandlers=listeners.click.length;
 assert.ok(clickHandlers>=2,'the folding adds a delegated click handler');
 assert.equal(store.has('bw-set-boxes'),false,'reading the page writes nothing');
 await click(info.toggle);assert.ok(isOpen(info));assert.equal(info.section.classes.has('bw-fold-open'),true);assert.deepEqual(stored(),{info:true});
 await click(info.toggle);assert.ok(isShut(info));assert.equal(info.section.classes.has('bw-fold-open'),false);assert.deepEqual(stored(),{info:false});
 await click(value.toggle);assert.ok(isOpen(value));assert.deepEqual(stored(),{info:false,value:true});
 await click(new El('span'));assert.deepEqual(stored(),{info:false,value:true},'a click elsewhere changes nothing');

 // A reload: the server renders every box shut again, the stored state decides. A true opens a shut box, a false shuts a box the server left open.
 info=box('info');value=box('value');const sell=box('sell',{serverOpen:true}),links=box('links');
 store.set('bw-set-boxes',JSON.stringify({info:false,value:true,sell:false,links:'yes',prices:true}));
 load(info.section,value.section,sell.section,links.section);
 assert.ok(isShut(info),'stored false keeps a shut box shut');
 assert.ok(isOpen(value),'stored true opens a box whose default is shut');
 assert.ok(isShut(sell),'stored false beats a server default of open');
 assert.ok(isShut(links),'a stored value that is no boolean is ignored');
 await click(links.toggle);assert.ok(isOpen(links));assert.deepEqual(stored(),{info:false,value:true,sell:false,links:true,prices:true});

 // #1700: a box with an error or notice is not shut by a stored false; the others follow the stored state, and a click still toggles and stores it.
 store.set('bw-set-boxes',JSON.stringify({value:false,info:false,sell:false}));
 const noticed=box('value',{serverOpen:true,notice:true});info=box('info',{serverOpen:true});const noticedSell=box('sell',{serverOpen:true,notice:true});
 load(noticed.section,info.section,noticedSell.section);
 assert.ok(isOpen(noticed)&&isOpen(noticedSell),'stored false does not shut a box with a notice');
 assert.ok(isShut(info),'stored false still shuts a box without one');
 window.BrickSetBoxes.apply([noticed.section]);assert.ok(isOpen(noticed),'the same when applied again');
 await click(noticed.toggle);assert.ok(isShut(noticed));assert.deepEqual(stored(),{value:false,info:false,sell:false});
 await click(noticed.toggle);assert.ok(isOpen(noticed));assert.deepEqual(stored(),{value:true,info:false,sell:false});

 // A stored value that is no plain object is ignored, and the next toggle replaces it.
 for(const bad of ['nope','[1]','null','7']){
  store.set('bw-set-boxes',bad);info=box('info');load(info.section);
  assert.ok(isShut(info),'default stands for '+bad);
  await click(info.toggle);assert.ok(isOpen(info));assert.deepEqual(stored(),{info:true});
 }

 // open() opens a shut box for the moment and writes nothing (Edit parts needs the part list in view).
 store.delete('bw-set-boxes');info=box('info');value=box('value');load(info.section,value.section);
 window.BrickSetBoxes.open('info');assert.ok(isOpen(info)&&isShut(value),'only the named box opens');assert.equal(store.has('bw-set-boxes'),false,'open() writes nothing');
 window.BrickSetBoxes.open('nope');

 // A write that fails does not break the toggle.
 store.delete('bw-set-boxes');failWrites=true;info=box('info');load(info.section);
 await click(info.toggle);assert.ok(isOpen(info));failWrites=false;

 // The fetch status line stays outside the hidden body, directly after the header.
 prices=box('prices',{status:true,button:true});load(prices.section);
 assert.equal(prices.body.hidden,true);assert.equal(prices.line.closest('.bw-fold-body'),null);
 assert.equal(prices.refresh.closest('.bw-fold-body'),null);
 assert.ok(prices.section.children.indexOf(prices.line)<prices.section.children.indexOf(prices.body));

 // A page without folding boxes gets no toggle handler.
 load(new El('section',{dataset:{module:'x'}}));
 assert.equal(window.BrickSetBoxes,undefined);assert.equal(listeners.click.length,clickHandlers-1);

 // The prices card is replaced after a fetch: the stored state is applied to the new card, and the notes go to its status line, not into its body.
 const refreshed=async(fresh)=>{
  next=fresh.section;jobState='failed';
  await click(prices.refresh);
 };
 store.set('bw-set-boxes',JSON.stringify({prices:true}));
 prices=box('prices',{status:true,button:true});load(prices.section);
 assert.ok(isOpen(prices));
 let fresh=box('prices',{status:true,button:true});
 assert.ok(isShut(fresh),'the server renders the new card shut');
 await refreshed(fresh);
 assert.equal(page.querySelector('[data-module="prices"]'),fresh.section,'the card is replaced');
 assert.ok(isOpen(fresh),'the stored state beats the new card\'s default');
 assert.match(fresh.line.textContent,/1 price refresh jobs failed or were cancelled/);
 assert.equal(fresh.line.dataset.state,'error');
 assert.equal(fresh.body.children.length,0,'the note is not in the body');
 assert.equal(fresh.section.children.length,3);

 // Nothing stored for the box: the new card keeps the server's default.
 store.set('bw-set-boxes',JSON.stringify({info:true}));
 prices=box('prices',{status:true,button:true});load(prices.section);
 fresh=box('prices',{status:true,button:true});
 await refreshed(fresh);
 assert.equal(page.querySelector('[data-module="prices"]'),fresh.section);assert.ok(isShut(fresh));
 // The replaced card still toggles through the delegated handler.
 await click(fresh.toggle);assert.ok(isOpen(fresh));assert.deepEqual(stored(),{info:true,prices:true});
 console.log('Brick Work set boxes runtime passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
