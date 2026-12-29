'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
const script=['widths','bw-request','bw-instructions'].map(name=>fs.readFileSync(`static/web/toni/${name}.js`,'utf8')).join('\n');
const context={window:{},document:{querySelector:()=>null}};
vm.runInNewContext(script,context);
const {Selection,total,defaults,available}=context.window.BrickInstructions;
const pdf=(id,source='rebrickable',region='AT',size=1024)=>({id,source,region,size,file_id:null});
const rows=[pdf(1),pdf(2,'rebrickable','US'),pdf(3,'peeron',null)];
assert.deepEqual(Array.from(defaults(rows,'AT')),[1]);
assert.deepEqual(Array.from(defaults([rows[2]],'AT')),[3]);
assert.deepEqual(Array.from(defaults([rows[2],pdf(4,'peeron',null)],'AT')),[]);
const model=new Selection('AT');model.update([{item_id:1,candidates:rows}]);
assert.deepEqual(Array.from(model.checked),[1]);
model.touch(1,false);model.touch(3,true);model.retick('US');
assert.deepEqual(Array.from(model.checked),[2,3]);
model.retick('AT');assert.deepEqual(Array.from(model.checked),[3]);
model.update([{item_id:1,candidates:rows},{item_id:2,candidates:[pdf(4)]}]);
assert.deepEqual(Array.from(model.checked),[3,4]);
assert.equal(total(model.files()).count,2);assert.equal(total(model.files()).bytes,2048);
assert.equal(total([pdf(5,'peeron',null,null)]).unknown,true);
assert.equal(available({...pdf(6),size:20*1024*1024+1}),false);
assert.equal(available({...pdf(6),file_id:1}),false);
model.update([{candidates:[{...pdf(3),file_id:1}]}]);assert.equal(model.checked.size,0);
console.log('Instruction tick list: region, touched ticks, scans, totals, disabled files and polling updates pass');

const big=[pdf(10,'official','de-de',348*1024*1024),pdf(11,'official','de-de',200*1024*1024),pdf(12,'official','de-de',501*1024*1024)];
assert.deepEqual(Array.from(defaults(big,'DE')),[10]);
assert.equal(available(big[2]),false);
assert.deepEqual(Array.from(defaults([pdf(13,'official','en-ca')],'CA')),[13]);
const across=new Selection('DE');across.update(big.slice(0,2).map(c=>({candidates:[c]})));
assert.deepEqual(Array.from(across.checked),[10]);

for(const country of ['UK','GB'])for(const candidateRegion of ['UK','GB','Europe'])assert.deepEqual(Array.from(defaults([pdf(20,'rebrickable',candidateRegion)],country)),[20]);

// Exercise the real find/poll handlers with a small DOM and deterministic replies.
(async()=>{
 const elements=new Map();
 const element=()=>({dataset:{},textContent:'',hidden:false,options:[],children:[],listeners:{},
  addEventListener(name,fn){this.listeners[name]=fn;},append(...items){this.children.push(...items);},
  prepend(){},after(){},replaceChildren(){this.children=[];},remove(){}});
 const get=name=>{if(!elements.has(name))elements.set(name,element());return elements.get(name);};
 get('region').options=[{value:'DE'}];get('region').parentElement=element();
 get('choose').elements={mode:{value:'all'},numbers:{value:''}};
 get('search').value='';get('filter').value='';get('sort').value='';
 const root=element();root.dataset={region:'DE',edit:'yes',jobs:'1',url:'/find'};
 root.querySelector=selector=>get(selector.match(/data-if-(.+)\]/)?.[1]||selector);
 let current='https://example.test/find?jobs=1&download=7';
 const job={state:'running',owner_alive:true,steps:[{name:'1',state:'failed',error:'Cancelled'}]};
 const asked=[];let failure=null;
 const context={window:{addEventListener(){}},document:{querySelector:()=>root,createElement:element},
  location:{get href(){return current;}},history:{replaceState(a,b,url){current=String(url);}},
  localStorage:{getItem:()=>null,setItem(){}},matchMedia:query=>{asked.push(query);return {matches:false};},URL,URLSearchParams,
  setTimeout:()=>1,clearTimeout(){},fetch:async(url,options)=>failure?failure():({ok:true,status:200,json:async()=>options.method==='POST'?{jobs:[2],message:'50 of 51 sets queued, run it again for the rest (1 remaining)'}:{groups:[],download:String(url).includes('download=')?job:null}})};
 vm.runInNewContext(script,context);
 assert.deepEqual(asked,['(max-width: 700px)']);
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(get('retry').hidden,true,'Retry must stay hidden while the download owner is alive');
 get('choose').listeners.submit({preventDefault(){}});
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(new URL(current).searchParams.has('download'),false,'A new find clears the previous download URL');
 assert.equal(get('message').textContent,'50 of 51 sets queued, run it again for the rest (1 remaining)');
 // Find, cancel and retry say what failed in the shared words.
 const unsure='It is not certain whether this was saved. Check in a new tab; what you typed stays here.';
 for(const [reply,words] of [
  [()=>{throw new TypeError('Failed to fetch');},'No connection. '+unsure],
  [()=>({ok:false,status:500,json:async()=>JSON.parse('<html>')}),'Something went wrong on the server. '+unsure]
 ]){
  failure=reply;
  for(const press of [()=>get('choose').listeners.submit({preventDefault(){}}),()=>get('cancel').listeners.click(),()=>get('retry').listeners.click()]){
   get('message').textContent='';press();
   await new Promise(resolve=>setImmediate(resolve));
   assert.equal(get('message').textContent,words);
  }
 }
 // A failed progress poll keeps the page's own words.
 failure=null;get('retry').listeners.click();failure=()=>{throw new TypeError('Failed to fetch');};
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(get('message').textContent,'No network · progress could not be loaded. Your job is kept.');
 console.log('Instruction browser: live-owner retry, fresh search URL and failure words pass');
})().catch(error=>{console.error(error);process.exitCode=1;});

// The folder section's Scan button: an accepted scan is followed even when the state read after it fails.
(async()=>{
 const source=fs.readFileSync('static/web/toni/bw-instructions.js','utf8');
 const flush=()=>new Promise(resolve=>setImmediate(resolve));
 const folderPage=({post,reads})=>{
  const listeners={},timers=[],parts=new Map(),seen={reloads:0};
  const part=()=>({hidden:true,disabled:false,textContent:'',addEventListener(){},focus(){}});
  const slot={innerHTML:'done',contains:()=>false,
   querySelector:selector=>selector==='[data-bw-folder-section]'?{dataset:{bwFolderStatus:slot.innerHTML}}:null};
  const root={dataset:{stateUrl:'/state'},addEventListener(name,fn){listeners[name]=fn;},
   querySelector(selector){const name=selector.match(/data-bw-folder-(.+)\]/)[1];if(name==='slot')return slot;if(name==='dialog')return null;if(!parts.has(name))parts.set(name,part());return parts.get(name);}};
  const BrickRequest={send:async()=>post(),read:async()=>reads.shift()(),say:()=>'Could not read'};
  vm.runInNewContext(source,{window:{BrickRequest},
   document:{querySelector:selector=>selector==='[data-bw-folder-root]'?root:null,addEventListener(){},activeElement:null,hidden:false},
   sessionStorage:{getItem:()=>null,setItem(){},removeItem(){}},location:{reload(){seen.reloads+=1;}},FormData:class{},
   setTimeout:(fn,ms)=>{timers.push({fn,ms});return timers.length;},clearTimeout(){}});
  const button={disabled:false};
  const form={action:'/scan',matches:selector=>selector==='[data-bw-folder-scan-form]',querySelector:()=>button};
  const press=async()=>{await listeners.submit({target:form,preventDefault(){}});await flush();};
  const tick=async()=>{const timer=timers.shift();assert.equal(timer.ms,2000);timer.fn();await flush();};
  return {press,tick,timers,button,seen,note:()=>parts.get('note-text')?.textContent};
 };
 const lost=()=>{throw new TypeError('Failed to fetch');};
 const state=status=>()=>({status,html:status});

 // The first read fails, a later one finds the scan running, and its end reads the page.
 let page=folderPage({post:()=>({}),reads:[lost,state('scanning'),state('done')]});
 await page.press();
 assert.equal(page.button.disabled,true);
 await page.tick();await page.tick();
 assert.equal(page.seen.reloads,1);

 // The scan ended before a read got through.
 page=folderPage({post:()=>({}),reads:[lost,state('done')]});
 await page.press();await page.tick();
 assert.equal(page.seen.reloads,1);

 // Five failed reads end the polling with a note.
 page=folderPage({post:()=>({}),reads:[lost,lost,lost,lost,lost]});
 await page.press();
 for(let n=0;n<4;n++)await page.tick();
 assert.equal(page.timers.length,0);
 assert.equal(page.note(),'Could not read');
 assert.equal(page.button.disabled,true);

 // A scan that was not accepted leaves the button usable.
 page=folderPage({post:lost,reads:[]});
 await page.press();
 assert.equal(page.button.disabled,false);
 assert.equal(page.timers.length,0);
 console.log('Instruction folder: a scan is followed after a failed state read');
})().catch(error=>{console.error(error);process.exitCode=1;});
