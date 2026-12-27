const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Element {
 constructor(tag='div'){this.tagName=tag.toUpperCase();this.children=[];this.events={};this.dataset={};this.style={};this.value='';this.hidden=false;this.disabled=false;this.checked=false;this.textContent='';this.classList={add(){},remove(){},toggle(){}};}
 append(...n){this.children.push(...n.map(c=>typeof c==='string'?{textContent:c,children:[]}:c));}replaceChildren(...n){this.children=n;}setAttribute(k,v){this[k]=v;}getAttribute(k){return this[k]??null;}addEventListener(k,v){this.events[k]=v;}async fire(k,e={}){return this.events[k]?.(e);}click(){if(!this.disabled)return this.fire('click');}focus(){Element.focused=this;}showModal(){this.open=true;}getContext(){return{drawImage(){}};}toBlob(done){globalThis.heldBlobs?globalThis.heldBlobs.push(done):done({});}close(){this.open=false;this.fire('close');}querySelector(s){if(s==='[data-confirm]')return this.children.find(n=>n.dataset?.confirm!==undefined);return null;}
}
const text=n=>[n.textContent||'',...(n.children||[]).map(text)].join(' ');
const keys=['unresolved','message','notice','camera','camera-label','camera-list','drop','video','capture','file','slot','review','queue','queue-count','toolbar','queue-actions','search','chips','count','total','results','results-count','results-total','results-list','start-review','empty-queue','batch','batch-title','batch-error','left-out','batch-rows','lot-fields','lot-existing','lot','lot-label','lot-list','new-lot','new-fields','lot-name','lot-price','price-sign','lot-date','lot-place','lot-place-label','lot-place-list','lot-goes','storage','storage-label','storage-list','note','keep','save','cancel','undo'];
function setup(navigator){
 const nodes=Object.fromEntries(keys.map(k=>[k,new Element()]));nodes.keep.checked=true;nodes['new-fields'].hidden=true;nodes.notice.hidden=true;nodes.undo.hidden=true;['camera-list','lot-list','lot-place-list','storage-list'].forEach(k=>{nodes[k].hidden=true;});nodes.search.value='';
 const groups={};const group=(attr,values)=>{groups[attr]=values.map(v=>{const n=new Element('button');n.dataset[attr]=v;return n;});};
 group('tab',['capture','queue','review','results']);group('dest',['loose','lot']);group('condition',['U','N']);group('endpoint',['parts','figs']);group('filter',['','verified','review','error']);group('sort',['piece','name']);
 groups['lot-option']=['7'].map(v=>{const n=new Element('button');n.dataset.value=v;n.dataset.name='Pile A';n.textContent='Pile A · Oct 2024 · 128 parts';return n;});
 groups['storage-option']=[['','Not stored'],['3','Drawer 2',''],['4','Shelf B',''],['5','Box 5','4']].map(([v,name,parent])=>{const n=new Element('button');n.dataset.value=v;n.dataset.name=name;if(parent!==undefined)n.dataset.parent=parent;return n;});
 groups['lot-place-option']=[['','Not set'],['p1','Shop']].map(([v,name])=>{const n=new Element('button');n.dataset.value=v;n.dataset.name=name;return n;});
 const root=new Element();root.dataset={url:'/workbench/part-to-inventory',csrf:'csrf',currency:'EUR',colours:JSON.stringify([{color_id:11,name:'Synthetic blue',rgb:'ABCDEF'},{color_id:12,name:'Synthetic red',rgb:'AA0000'}])};
 root.querySelector=s=>nodes[s.match(/data-([^\]]+)/)[1]];
 root.querySelectorAll=s=>groups[s.match(/data-([^\]]+)/)[1]]||[];
 const document={querySelector:()=>root,createElement:t=>new Element(t),createTextNode:t=>({textContent:t,children:[]}),activeElement:new Element('body'),events:{},addEventListener(k,v){this.events[k]=v;}};
 const window={events:{},addEventListener(k,v){this.events[k]=v;}};
 class FormData {constructor(){this.values={};}append(k,v){this.values[k]=v;}}
 const env={calls:[],fail:false,errorMessage:'Offline · retry',detectFails:false};
 const json=(body,status=200)=>({ok:status<400,status,headers:{get:()=>'application/json'},json:async()=>body,text:async()=>JSON.stringify(body)});
 const timer=(f,ms)=>{const t=setTimeout(f,ms);t.unref?.();return t;};
 const context={document,window,navigator,FormData,AbortController,setTimeout:timer,clearTimeout,URL:{createObjectURL:()=> 'blob:photo',revokeObjectURL(){}},fetch:async(url,options)=>{env.calls.push({url,options});if(env.failure)return env.failure();if(url.includes('/lookup?')){const body=env.lookup?await env.lookup(url):{colours:{colours:[],single:null,known:false}};return body.failed?json({error:'Lookup failed'},400):json(body);}if(url.endsWith('/save')&&env.saveReply){const reply=env.saveReply();if(reply)return json(reply,400);}if(url.endsWith('/detect')){if(env.gate)await env.gate;if(env.networkFails)throw TypeError('Failed to fetch');if(env.detectFails)return{ok:false,status:400,json:async()=>({error:'Brickognize found no match for this piece.'})};return{ok:true,json:async()=>({token:'signed',unresolved:[],candidates:env.candidates||[{item_type:'P',item_no:'bl-part',name:'Part',score:.91,image:7},{item_type:'P',item_no:'alternative',name:'Other',score:.8}]})};}if(url.endsWith('/save')&&env.saveGate)await env.saveGate;if(url.endsWith('/undo')&&env.undoGate)await env.undoGate;if(env.fail)return{ok:false,status:400,json:async()=>({error:env.errorMessage})};return{ok:true,json:async()=>({event:42,message:url.endsWith('/undo')?'Undone':'Receipts saved. Batch added.',lot:url.endsWith('/save')?{id:'new1',name:'Pile B',created_date:'2026-10-16'}:undefined})};}};
 vm.runInNewContext(['widths','bw-request','formatting','bw-inventory'].map(name=>fs.readFileSync(`static/web/toni/${name}.js`,'utf8')).join('\n'),context);
 return {nodes,groups,document,env,window,root};
}
const tick=()=>new Promise(r=>setImmediate(r));
async function flow(){
 const {nodes,groups,document,env}=setup({});
 const calls=env.calls;
 assert.match(nodes.message.textContent,/No camera/);assert.equal(nodes.notice.dataset.kind,'error');assert.equal(nodes.notice.hidden,false);
 assert.equal(nodes.capture.textContent,'Enable camera');assert.equal(nodes.slot.textContent,'Piece 1');
 assert.match(text(nodes.queue),/No pieces queued/);assert.match(text(nodes['results-list']),/Nothing confirmed yet/);assert.equal(nodes.toolbar.hidden,true);
 document.activeElement=new Element('button');let prevented=false;document.events.keydown({code:'Space',preventDefault(){prevented=true;}});assert.equal(prevented,false);
 document.activeElement=new Element('body');document.events.keydown({code:'Space',preventDefault(){prevented=true;}});assert.ok(prevented);assert.match(nodes.message.textContent,/start the camera/);
 await nodes.capture.click();assert.match(nodes.message.textContent,/No camera/);
 // Recognizing state shows while the request is open.
 nodes.file.files=[{}];const pending=nodes.file.fire('change');
 assert.match(text(nodes.queue),/Recognizing/);assert.match(text(nodes.review),/Recognizing/);assert.equal(nodes.capture.disabled,true);assert.equal(nodes.slot.textContent,'Piece 2');
 await pending;await tick();
 assert.match(text(nodes.review),/1 to 9/);assert.match(text(nodes.review),/Piece 1 of 1/);assert.match(text(nodes.review),/Confirm the part, then pick the colour/);
 assert.doesNotMatch(text(nodes.review),/(?:^|[\s(\[·])[-−–—]\d/);
 assert.equal(nodes.total.textContent,1);assert.equal(nodes.review.querySelector('[data-confirm]').disabled,true);assert.equal(nodes.review.querySelector('[data-confirm]').textContent,'Choose a colour');
 const reference=()=>nodes.review.children.find(n=>n.className==='scan-reference');
 assert.equal(reference().children[0].children[1].children[0].src,'/manage/images/7?w=640');
 assert.equal(reference().children[1].children[1].children[0].src,'blob:photo');
 const best=()=>nodes.review.children.find(n=>n.className==='inv-part-meta').children[0].textContent;
 assert.equal(best(),'Part');
 document.activeElement=new Element('input');document.events.keydown({key:'2'});assert.equal(best(),'Part');
 document.activeElement=new Element('button');document.events.keydown({key:'2'});assert.equal(best(),'Other');assert.equal(nodes.review.querySelector('[data-confirm]').disabled,true);
 const colourBlock=()=>nodes.review.children.find(n=>n.children[0]?.children?.[0]?.textContent==='Colour · you choose');
 const chips=()=>colourBlock().children[1];
 assert.equal(chips().className,'inv-swatch-row');assert.equal(colourBlock().children[2].hidden,true);
 await chips().children[0].click();
 assert.equal(nodes.review.querySelector('[data-confirm]').disabled,false);assert.equal(nodes.review.querySelector('[data-confirm]').textContent,'Confirm · Synthetic blue ×1');
 const stepper=()=>nodes.review.children.find(n=>n.className==='inv-qty-row').children[0];
 await stepper().children[2].click();assert.equal(nodes.review.querySelector('[data-confirm]').textContent,'Confirm · Synthetic blue ×2');
 await stepper().children[0].click();await stepper().children[0].click();assert.equal(stepper().children[1].value,1);
 prevented=false;document.events.keydown({key:'Enter',preventDefault(){prevented=true;}});assert.equal(prevented,false);
 document.activeElement=nodes.review;document.events.keydown({key:'Enter',preventDefault(){}});
 assert.match(text(nodes.queue),/Ready/);assert.match(text(nodes['results-list']),/Confirmed/);assert.equal(nodes['results-total'].textContent,1);assert.equal(nodes['queue-actions'].hidden,false);
 await groups.filter[2].click();assert.match(text(nodes.queue),/No pieces match/);assert.match(text(nodes.chips),/To review ×/);
 await groups.filter[0].click();assert.match(text(nodes.queue),/Part|Other/);
 nodes.search.value='zzz';await nodes.search.fire('input');assert.match(text(nodes.queue),/No pieces match/);nodes.search.value='';await nodes.search.fire('input');
 await groups.tab[1].click();assert.equal(groups.tab[1]['aria-pressed'],'true');
 await nodes.results.click();assert.equal(nodes.batch.open,true);assert.match(nodes['batch-title'].textContent,/^Add 1 piece to loose stock\?$/);
 assert.equal(nodes.save.textContent,'Add 1 to loose parts');
 await groups.dest[1].click();assert.equal(nodes['lot-fields'].hidden,false);assert.equal(nodes.save.disabled,true);assert.equal(nodes.save.textContent,'Add 1 to lot');
 await nodes.lot.click();assert.equal(nodes['lot-list'].hidden,false);
 await groups['lot-option'][0].click();assert.equal(nodes['lot-list'].hidden,true);assert.equal(nodes['lot-label'].textContent,'Pile A · Oct 2024 · 128 parts');assert.equal(nodes.save.textContent,'Add 1 to Pile A');assert.equal(nodes.save.disabled,false);
 await nodes['new-lot'].click();assert.equal(nodes['new-fields'].hidden,false);assert.equal(nodes['lot-existing'].hidden,true);assert.equal(nodes.save.textContent,'Add 1 piece');assert.equal(nodes.save.disabled,true);
 nodes['lot-name'].value='Pile B';await nodes['lot-name'].fire('input');assert.equal(nodes.save.disabled,false);
 await groups['storage-option'][1].click();assert.equal(nodes['storage-label'].textContent,'Drawer 2');
 await nodes['new-lot'].click();assert.equal(nodes['new-fields'].hidden,true);
 await groups.condition[1].click();
 env.fail=true;await nodes.save.click();assert.equal(nodes.batch.open,true);assert.match(nodes['batch-error'].textContent,/Offline/);assert.equal(nodes['batch-error'].hidden,false);assert.equal(nodes.save.disabled,false);assert.equal(nodes.notice.dataset.kind,'error');
 env.errorMessage='This batch expired after an hour · identify the pieces again';await nodes.save.click();assert.equal(nodes['batch-error'].textContent,env.errorMessage);assert.equal(nodes.batch.open,true);
 document.events.keydown({key:'1'});assert.equal(best(),'Other');
 env.fail=false;await nodes.save.click();assert.equal(nodes.batch.open,false);assert.equal(nodes.total.textContent,0);assert.equal(nodes.undo.hidden,false);assert.equal(nodes.notice.dataset.kind,'success');
 const saved=JSON.parse(calls.find(c=>c.url.endsWith('/save')).options.body);assert.equal(saved.pieces[0].chosen.color_id,11);assert.equal(saved.pieces[0].chosen.item_no,'alternative');assert.equal(saved.keep_photos,true);assert.equal(saved.lot_id,'7');assert.equal(saved.condition,'N');assert.equal(saved.destination,'lot');
 await nodes.undo.click();assert.equal(nodes.undo.hidden,true);assert.equal(nodes.message.textContent,'Undone');
 env.detectFails=true;await nodes.file.fire('change');await tick();
 assert.match(text(nodes.review),/Not recognised/);assert.match(text(nodes.review),/Brickognize found no match/);assert.match(text(nodes.review),/Retake/);assert.match(text(nodes.queue),/Unidentified/);
 const retake=nodes.review.children.find(n=>n.textContent==='Retake');await retake.click();assert.equal(nodes.total.textContent,0);
 env.detectFails=false;await groups.endpoint[1].click();assert.equal(groups.endpoint[1]['aria-pressed'],'true');
 await nodes.file.fire('change');await tick();assert.equal(calls.filter(c=>c.url.endsWith('/detect')).pop().options.body.values.endpoint,'figs');
 for(let i=0;i<5;i++){await nodes.file.fire('change');await tick();}
 const before=calls.length;await nodes.file.fire('change');assert.equal(calls.length,before);assert.match(nodes.message.textContent,/Queue full/);
 await nodes['empty-queue'].click();assert.equal(nodes.total.textContent,0);assert.match(text(nodes.review),/Take a picture or add a saved photo to begin/);
 // A tile retry button is never nested inside a row button.
 await nodes.file.fire('change');await tick();
 const nested=n=>(n.children||[]).some(c=>c.tagName==='BUTTON'||nested(c));
 const row=nodes.queue.children[0].children[0];assert.equal(row.tagName,'BUTTON');assert.equal(nodes.queue.children[0].children[1].tagName,'BUTTON');
 const rowTile=row.children[0];rowTile.children[0].events.error();assert.match(text(rowTile),/Image did not load/);assert.equal(nested(row),false);
 document.activeElement=new Element('button');document.events.keydown({key:'2'});
 const altBlock=nodes.review.children.find(n=>n.children[0]?.textContent==='Other possibilities');
 const altRow=altBlock.children[1].children[3].children[0];altRow.children[0].children[0].events.error();assert.equal(nested(altRow),false);
 // Delete during a pending detect: the late result is dropped and nothing else is removed.
 let release;env.gate=new Promise(r=>{release=r;});
 const late=nodes.file.fire('change');assert.equal(nodes.total.textContent,2);
 const stale=nodes.review.children.find(n=>n.textContent==='Delete picture');await stale.click();assert.equal(nodes.total.textContent,1);
 assert.equal(nodes.capture.disabled,false);
 // The lock is free: a new detect starts before the first request resolves.
 const second=nodes.file.fire('change');assert.equal(nodes.total.textContent,2);assert.equal(nodes.capture.disabled,true);
 release();await late;await second;await tick();env.gate=null;
 assert.equal(nodes.total.textContent,2);assert.equal(nodes.capture.disabled,false);
 const findButton=(n,t)=>n.textContent===t&&n.tagName==='BUTTON'?n:(n.children||[]).map(c=>findButton(c,t)).find(Boolean);
 await findButton(nodes.review,'Delete picture').click();assert.equal(nodes.total.textContent,1);
 assert.equal(nodes.total.textContent,1);assert.doesNotMatch(text(nodes.review),/Piece 0 of 0/);assert.match(text(nodes.review),/Piece 1 of 1/);assert.equal(nodes.capture.disabled,false);
 await stale.click();assert.equal(nodes.total.textContent,1);
 // Empty queue during a pending detect.
 env.gate=new Promise(r=>{release=r;});const late2=nodes.file.fire('change');await nodes['empty-queue'].click();release();await late2;await tick();env.gate=null;
 assert.equal(nodes.total.textContent,0);assert.match(text(nodes.review),/Take a picture or add a saved photo to begin/);
}
async function cameraFlow(){
 let started=0;
 const navigator={mediaDevices:{enumerateDevices:async()=>[{kind:'videoinput',deviceId:'a',label:'Rear camera'},{kind:'videoinput',deviceId:'b',label:'Front camera'},{kind:'audioinput',deviceId:'c',label:'Mic'}],getUserMedia:async()=>{started++;return{active:true,getTracks:()=>[{stop(){}}]};},addEventListener(){}}};
 const {nodes}=setup(navigator);await tick();
 assert.equal(nodes['camera-label'].textContent,'Rear camera');assert.equal(nodes['camera-list'].children.length,2);assert.equal(nodes.capture.textContent,'Enable camera');
 await nodes.camera.click();assert.equal(nodes['camera-list'].hidden,false);assert.equal(nodes.camera['aria-expanded'],'true');
 await nodes['camera-list'].children[1].click();await tick();
 assert.equal(nodes['camera-list'].hidden,true);assert.equal(nodes['camera-label'].textContent,'Front camera');assert.equal(started,1);assert.equal(nodes.capture.textContent,'Take picture');
}
async function cameraErrorFlow(){
 let stopped=0,enumerations=0;
 const navigator={mediaDevices:{enumerateDevices:async()=>{if(++enumerations>1)throw Error('denied');return[{kind:'videoinput',deviceId:'a',label:'Rear camera'}];},getUserMedia:async()=>({active:true,getTracks:()=>[{stop(){stopped++;}}]}),addEventListener(){}}};
 const {nodes}=setup(navigator);await tick();
 await nodes.capture.click();
 assert.equal(stopped,1);assert.equal(nodes.capture.textContent,'Enable camera');assert.match(nodes.message.textContent,/No camera/);
}
async function overlappingStartFlow(){
 const streams=[];let enumerations=0,failFirst;
 const navigator={mediaDevices:{enumerateDevices:async()=>{enumerations++;if(enumerations===2)return new Promise((_,rej)=>{failFirst=rej;});return[{kind:'videoinput',deviceId:'a',label:'Rear camera'},{kind:'videoinput',deviceId:'b',label:'Front camera'}];},getUserMedia:async()=>{const s={stopped:0,active:true};s.getTracks=()=>[{stop(){s.stopped++;}}];streams.push(s);return s;},addEventListener(){}}};
 const {nodes}=setup(navigator);await tick();
 const first=nodes.capture.click();await tick();assert.equal(streams.length,1);
 await nodes['camera-list'].children[1].click();await tick();
 assert.equal(streams.length,2);assert.equal(streams[0].stopped>=1,true);assert.equal(nodes.capture.textContent,'Take picture');
 failFirst(Error('denied'));await first;await tick();
 assert.equal(streams[1].stopped,0);assert.equal(nodes.capture.textContent,'Take picture');assert.doesNotMatch(nodes.message.textContent,/allow camera access/);
}
const findButton=(n,t)=>n.textContent===t&&n.tagName==='BUTTON'?n:(n.children||[]).map(c=>findButton(c,t)).find(Boolean);
async function pick(ctx){ // detect a piece, choose the first colour, leave it unconfirmed
 const {nodes}=ctx;nodes.file.files=[{}];await nodes.file.fire('change');await tick();
 const block=nodes.review.children.find(n=>n.children[0]?.children?.[0]?.textContent==='Colour · you choose');await block.children[1].children[0].click();
}
const confirmPiece=async ctx=>{await ctx.nodes.review.querySelector('[data-confirm]').click();};
async function hardeningFlow(){
 // 1. Save works on a snapshot; Cancel and Escape are ignored while saving; late edits survive.
 let ctx=setup({}),{nodes,groups,document,env,window,root}=ctx;
 await pick(ctx);await confirmPiece(ctx);await pick(ctx);
 await nodes.results.click();assert.equal(nodes.batch.open,true);
 let release;env.saveGate=new Promise(r=>{release=r;});
 const saving=nodes.save.click();assert.equal(nodes.save.disabled,true);assert.equal(nodes.cancel.disabled,true);
 await nodes.cancel.click();assert.equal(nodes.batch.open,true);
 let prevented=false;nodes.batch.fire('cancel',{preventDefault(){prevented=true;}});assert.equal(prevented,true);
 const title=nodes['batch-title'].textContent;await nodes.results.click();assert.equal(nodes['batch-title'].textContent,title);
 // 3. A photo or Space during the save is refused with a message, not thrown away silently.
 const calls=env.calls.length;await nodes.file.fire('change');assert.match(nodes.message.textContent,/Saving the batch/);assert.equal(env.calls.length,calls);
 document.activeElement=new Element('body');document.events.keydown({code:'Space',preventDefault(){}});assert.match(nodes.message.textContent,/Saving the batch/);
 // Edits made while saving: confirm the second piece.
 const block=nodes.review.children.find(n=>n.children[0]?.children?.[0]?.textContent==='Colour · you choose');await block.children[1].children[0].click();await confirmPiece(ctx);
 release();await saving;await tick();env.saveGate=null;
 const sent=JSON.parse(env.calls.find(c=>c.url.endsWith('/save')).options.body);assert.equal(sent.pieces.length,1);
 assert.equal(nodes.total.textContent,1);assert.equal(nodes.batch.open,false);assert.equal(nodes['results-total'].textContent,1);
 // 9. A new lot is added to the list and the fields reset.
 await nodes.results.click();await groups.dest[1].click();await nodes['new-lot'].click();nodes['lot-name'].value='Pile B';nodes.note.value='n';await nodes['lot-name'].fire('input');await groups['storage-option'][1].click();
 await nodes.save.click();await tick();
 assert.equal(nodes['new-fields'].hidden,true);assert.equal(nodes['lot-name'].value,'');assert.equal(nodes.note.value,'');assert.equal(nodes['storage-label'].textContent,'Not stored');
 const added=nodes['lot-list'].children;assert.match(added[added.length-1].textContent,/Pile B · 2026-10-16 · 1 parts/);assert.equal(added[added.length-1].dataset.value,'new1');
 // 6. Undo is disabled while its request runs.
 env.undoGate=new Promise(r=>{release=r;});const u1=nodes.undo.click();assert.equal(nodes.undo.disabled,true);const n0=env.calls.length;await nodes.undo.click();assert.equal(env.calls.length,n0);
 release();await u1;assert.equal(nodes.undo.disabled,false);assert.equal(nodes.undo.hidden,true);env.undoGate=null;
 // 3. Save is allowed while a piece is recognising; recognising is refused with a message while one is pending.
 ctx=setup({});({nodes,groups,document,env,window,root}=ctx);
 await pick(ctx);await confirmPiece(ctx);
 env.gate=new Promise(r=>{release=r;});nodes.file.files=[{}];const pending=nodes.file.fire('change');
 await nodes.file.fire('change');assert.match(nodes.message.textContent,/Still identifying/);assert.equal(env.calls.filter(c=>c.url.endsWith('/detect')).length,2);
 await nodes.results.click();await nodes.save.click();await tick();assert.equal(env.calls.filter(c=>c.url.endsWith('/save')).length,1);
 release();await pending;await tick();env.gate=null;
 // 7. A finished recognition does not pull the user away from another piece or tab.
 ctx=setup({});({nodes,groups,document,env,window,root}=ctx);
 await pick(ctx);await confirmPiece(ctx);
 env.gate=new Promise(r=>{release=r;});nodes.file.files=[{}];let p2=nodes.file.fire('change');
 await nodes.queue.children[0].children[0].click();assert.match(text(nodes.review),/Piece 1 of 2/);
 release();await p2;await tick();env.gate=null;assert.match(text(nodes.review),/Piece 1 of 2/);
 env.gate=new Promise(r=>{release=r;});p2=nodes.file.fire('change');await groups.tab[1].click();assert.equal(root.dataset.view,'queue');
 release();await p2;await tick();env.gate=null;assert.equal(root.dataset.view,'queue');
 // 4. Digit keys: ignored when equal to the current choice and when the review is not visible.
 ctx=setup({});({nodes,groups,document,env,window,root}=ctx);
 await pick(ctx);await confirmPiece(ctx);assert.match(text(nodes.queue),/Ready/);
 document.activeElement=new Element('body');document.events.keydown({key:'1'});assert.match(text(nodes.queue),/Ready/);
 await groups.tab[1].click();document.events.keydown({key:'2'});assert.match(text(nodes.queue),/Ready/);
 window.matchMedia=query=>({matches:query==='(min-width: 1024px)'});document.events.keydown({key:'2'});assert.doesNotMatch(text(nodes.queue),/Ready/);
 // 5. Typing a quantity does not rebuild the review, so the next Confirm click lands.
 ctx=setup({});({nodes,groups,document,env,window,root}=ctx);
 await pick(ctx);const confirmBefore=nodes.review.querySelector('[data-confirm]');
 const qtyInput=nodes.review.children.find(n=>n.className==='inv-qty-row').children[0].children[1];qtyInput.value='3';await qtyInput.fire('change');
 assert.equal(nodes.review.querySelector('[data-confirm]'),confirmBefore);assert.match(confirmBefore.textContent,/×3/);
 await confirmBefore.click();assert.match(text(nodes.queue),/Ready/);
 // 10. Per-row delete sits outside the row button.
 await nodes.queue.children[0].children[1].click();assert.equal(nodes.total.textContent,0);
}
async function cameraRestoreFlow(){
 const streams=[];
 const navigator={mediaDevices:{enumerateDevices:async()=>[{kind:'videoinput',deviceId:'a',label:'Rear camera'},{kind:'videoinput',deviceId:'b',label:'Front camera'}],getUserMedia:async()=>{const s={stopped:0,active:true};s.getTracks=()=>[{stop(){s.stopped++;}}];s.getVideoTracks=()=>[{getSettings:()=>({deviceId:'b'})}];streams.push(s);return s;},addEventListener(){}}};
 const {nodes,window}=setup(navigator);await tick();
 await nodes.capture.click();await tick();
 // 8. The picker shows the camera the stream is actually using.
 assert.equal(nodes['camera-label'].textContent,'Front camera');assert.equal(nodes.capture.textContent,'Take picture');
 // 2. After a page-cache restore the stream is gone and the main button starts the camera again.
 window.events.pagehide();assert.equal(streams[0].stopped,1);assert.equal(nodes.capture.textContent,'Enable camera');
 await nodes.capture.click();await tick();assert.equal(streams.length,2);assert.equal(nodes.capture.textContent,'Take picture');
 streams[1].active=false;await nodes.capture.click();await tick();assert.equal(streams.length,3);
}
async function lateCameraCheckFlow(){
 // #313: a camera check that ends late with no camera must not overwrite what the person did while it waited.
 let release;const navigator={mediaDevices:{enumerateDevices:()=>new Promise(r=>{release=()=>r([]);})}};
 const {nodes,document}=setup(navigator);await tick();
 document.activeElement=new Element('body');document.events.keydown({code:'Space',preventDefault(){}});
 const mine=nodes.message.textContent;assert.match(mine,/start the camera/);
 release();await tick();await tick();
 assert.equal(nodes.message.textContent,mine);
 // Nothing said meanwhile: the camera check still says there is no camera.
 let free;const quiet={mediaDevices:{enumerateDevices:()=>new Promise(r=>{free=()=>r([]);})}};
 const second=setup(quiet);await tick();free();await tick();await tick();
 assert.equal(second.nodes.message.textContent,'No camera · add a saved photo');
}
async function pictureAndCaptureFlow(){
 const navigator={mediaDevices:{enumerateDevices:async()=>[{kind:'videoinput',deviceId:'a',label:'Rear camera'}],getUserMedia:async()=>({active:true,getTracks:()=>[{stop(){}}]}),addEventListener(){}}};
 const {nodes,document,env}=setup(navigator);await tick();
 env.candidates=[{item_type:'P',item_no:'bl-part',name:'Part',score:.91,image:7,images:{11:12}},{item_type:'P',item_no:'alternative',name:'Other',score:.8,image:null,images:{}}];
 await nodes.capture.click();await tick();assert.equal(nodes.capture.textContent,'Take picture');
 await nodes.capture.click();assert.equal(nodes.message.textContent,'The camera is starting · try again');assert.equal(nodes.notice.dataset.kind,'error');
 nodes.video.videoWidth=640;nodes.video.videoHeight=480;
 let release;env.gate=new Promise(r=>{release=r;});
 await nodes.capture.click();assert.equal(nodes.message.textContent,'Photo 1 added to the queue · identifying…');
 release();await tick();env.gate=null;
 assert.equal(nodes.message.textContent,'Photo 1 added to the queue · choose a colour, then confirm');
 const referenceTile=()=>nodes.review.children.find(n=>n.className==='scan-reference').children[0].children[1];
 assert.equal(referenceTile().children[0].src,'/manage/images/7?w=640');
 const block=nodes.review.children.find(n=>n.children[0]?.children?.[0]?.textContent==='Colour · you choose');await block.children[1].children[0].click();
 assert.equal(referenceTile().children[0].src,'/manage/images/12?w=640');
 assert.equal(nodes.queue.children[0].children[0].children[0].children[0].src,'/manage/images/12?w=640');
 document.activeElement=new Element('body');document.events.keydown({key:'2'});assert.match(text(referenceTile()),/No picture/);
 // Two presses while the first frame is still being encoded take one picture.
 globalThis.heldBlobs=[];for(let i=0;i<2;i++)document.events.keydown({code:'Space',preventDefault(){}});
 assert.equal(globalThis.heldBlobs.length,1);globalThis.heldBlobs[0]({});globalThis.heldBlobs=null;await tick();
 assert.equal(nodes.message.textContent,'Photo 2 added to the queue · choose a colour, then confirm');
 nodes.file.files=[{}];await nodes.file.fire('change');await tick();assert.doesNotMatch(nodes.message.textContent,/Photo/);
 env.networkFails=true;await nodes.file.fire('change');await tick();
 assert.equal(nodes.message.textContent,'No connection. '+UNSURE);assert.match(text(nodes.review),/No connection\. It is not certain/);
}
const UNSURE='It is not certain whether this was saved. Check in a new tab; what you typed stays here.';
async function failureFlow(){
 // Save, undo and detect say what failed in the shared words; the buttons work again and nothing chosen is lost.
 const failures=[
  [()=>{throw new TypeError('Failed to fetch');},'No connection. '+UNSURE],
  [()=>({ok:false,status:500,json:async()=>JSON.parse('<html>')}),'Something went wrong on the server. '+UNSURE]
 ];
 const ctx=setup({}),{nodes,env}=ctx;
 await pick(ctx);assert.equal(env.calls[0].options.body.values.csrf_token,'csrf');assert.ok(env.calls[0].options.signal);
 await confirmPiece(ctx);await nodes.results.click();
 for(const [failure,words] of failures){
  env.failure=failure;await nodes.save.click();
  assert.equal(nodes['batch-error'].textContent,words);assert.equal(nodes.message.textContent,words);
  assert.equal(nodes['batch-error'].hidden,false);assert.equal(nodes.batch.open,true);assert.equal(nodes.save.disabled,false);assert.equal(nodes.total.textContent,1);
 }
 env.failure=null;await nodes.save.click();assert.equal(nodes.undo.hidden,false);
 for(const [failure,words] of failures){
  env.failure=failure;await nodes.undo.click();
  assert.equal(nodes.message.textContent,words);assert.equal(nodes.undo.hidden,false);assert.equal(nodes.undo.disabled,false);
 }
 env.failure=()=>({ok:false,status:400,json:async()=>({error:'Nothing identified · try another photo',unresolved:['fig-1']})});await nodes.file.fire('change');await tick();
 assert.equal(nodes.unresolved.children[0].href,'/manage/unresolved','a refused photo keeps the way to the unresolved figures');
 for(const [failure,words] of failures){
  env.failure=failure;await nodes.file.fire('change');await tick();
  assert.equal(nodes.message.textContent,words);assert.ok(text(nodes.review).includes(words));assert.equal(nodes.capture.disabled,false);
 }
}
// #1954: the review step knows colours, own rows and the target
const walk=n=>(n.children||[]).flatMap(c=>[c,...walk(c)]);
const settle=async()=>{for(let i=0;i<10;i++)await tick();};
const part=(over={})=>({item_id:1,item_type:'P',item_no:'3001',name:'Brick',score:.91,...over});
const PLACES=[{stock_id:31,quantity:12,condition:'U',storage_id:5,storage:'Box 5',lot_id:7,lot:'Flea market bag'},{stock_id:32,quantity:2,condition:'U',storage_id:null,storage:null,lot_id:null,lot:null}];
const answer=(url,{single=11,ids=[11],rows=null}={})=>({colours:{colours:ids.map(id=>({color_id:id,name:id===11?'Synthetic blue':'Synthetic red',rgb:'ABCDEF',owned:0,rows:0})),single,known:true},...(rows&&url.includes('colour=')?{existing:{rows,total:rows.reduce((n,r)=>n+r.quantity,0),other_conditions:0}}:{})});
function review(options,candidates=[part()]){
 const ctx=setup({});ctx.env.candidates=candidates;ctx.env.lookup=url=>answer(url,options);
 const card=ctx.nodes.review, find=pred=>walk(card).find(pred);
 return Object.assign(ctx,{card,find,
  byClass:name=>find(n=>n.className===name),
  data:(key,value)=>find(n=>n.dataset?.[key]!==undefined&&(value===undefined||String(n.dataset[key])===String(value))),
  confirm:()=>card.querySelector('[data-confirm]'),
  detect:async()=>{ctx.nodes.file.files=[{}];await ctx.nodes.file.fire('change');await settle();},
  chip:async(key,value)=>{await find(n=>n.dataset?.option===`${key}:${value}`).click();await settle();},
  place:async value=>{const input=find(n=>String(n.dataset?.place)===String(value));input.checked=true;await input.fire('change');await settle();},
  open:async index=>{await ctx.nodes.queue.children[index].children[0].click();await settle();},
  press:async()=>{await card.querySelector('[data-confirm]').click();await settle();},
  save:async()=>{await ctx.nodes.results.click();await ctx.nodes.save.click();await settle();},
  lookups:()=>ctx.env.calls.filter(c=>c.url.includes('/lookup?')).map(c=>c.url),
  sent:()=>JSON.parse(ctx.env.calls.filter(c=>c.url.endsWith('/save')).pop().options.body),
 });
}
const words=ctx=>({into:text(ctx.data('targetStorage')).trim(),condition:text(ctx.data('targetCondition')).trim()});
async function colourFlows(){
 // a) the single colour is chosen; Change opens the full list and another pick stays
 let t=review();await t.detect();
 assert.equal(t.confirm().textContent,'Confirm · Synthetic blue ×1');assert.match(text(t.card),/The only colour in the catalogue for this part\./);assert.doesNotMatch(text(t.card),/More colours/);
 const row=t.byClass('inv-swatch-row');assert.equal(row.children.length,2);assert.equal(row.children[0]['aria-pressed'],'true');assert.equal(row.children[1].textContent,'Change');
 const change=row.children[1];assert.equal(change['aria-expanded'],'false');await change.click();assert.equal(change['aria-expanded'],'true');
 await walk(t.byClass('scan-colours')).find(n=>n.dataset?.swatch===12).click();await settle();
 assert.equal(t.confirm().textContent,'Confirm · Synthetic red ×1');assert.match(t.lookups().at(-1),/item_id=1&colour=12&condition=U$/);assert.match(text(t.card),/More colours/);
 // b) two known colours: nothing chosen
 t=review({single:null,ids:[11,12]});await t.detect();
 assert.equal(t.confirm().textContent,'Choose a colour');assert.equal(t.confirm().disabled,true);assert.equal(walk(t.card).some(n=>n.className==='inv-swatch'&&n['aria-pressed']==='true'),false);assert.equal(t.lookups().length,1);
 // c) owned text
 const owned=async(summary,over={})=>{const c=review({single:null},[part({owned_summary:summary,...over})]);await c.detect();return c.byClass('inv-owned').textContent;};
 assert.equal(await owned({total:14,text:'You have 14: Synthetic blue 14',colours:[{color_id:11}]}),'You have 14 in 1 colour: Synthetic blue 14');
 assert.equal(await owned({total:0,text:'None owned',colours:[]}),'You have none of this part.');
 assert.equal(await owned({total:3,text:'You have 3 in 2 colours',colours:[{color_id:11},{color_id:12}]}),'You have 3 in 2 colours');
 assert.equal(await owned({total:0,text:'None of this figure',colours:[]},{item_type:'M'}),'None of this figure');
}
async function placeFlows(){
 // d) and e) places, save keys and the button's target
 let t=review({rows:PLACES});await t.detect();
 const group=t.byClass('inv-places');assert.equal(group.role,'radiogroup');assert.match(text(t.card),/You have 14 in 2 places/);
 assert.equal(group.children.length,3);assert.match(text(group.children[0]),/Box 5.*Shelf B · lot Flea market bag.*12/);assert.match(text(group.children[1]),/Not stored.*2/);assert.match(text(group.children[2]),/New place/);
 assert.equal(group.children[0].className,'on');assert.equal(group.children[0].children[0].checked,true);
 assert.equal(t.confirm().textContent,'Confirm · 1 to Box 5 · Shelf B');
 await t.place(32);assert.equal(t.confirm().textContent,'Confirm · Synthetic blue ×1');assert.equal(group.children[1].className,'on');assert.equal(group.children[0].className,'');assert.equal(t.byClass('inv-places'),group);
 await t.place(31);await t.press();await t.save();
 let chosen=t.sent().pieces[0].chosen;assert.equal(chosen.into,31);assert.equal(chosen.condition,'U');assert.equal('storage_id' in chosen,false);
 await t.detect();await t.chip('targetStorage','3');await t.place('new');assert.equal(t.confirm().textContent,'Confirm · 1 to Drawer 2');
 await t.chip('targetStorage','5');assert.equal(t.confirm().textContent,'Confirm · 1 to Box 5 · Shelf B');
 const sticker=t.data('sticker');sticker.checked=true;await sticker.fire('change');assert.equal(t.confirm().textContent,'Confirm · 1 to Box 5 · Shelf B · sticker');
 await t.press();await t.save();chosen=t.sent().pieces[0].chosen;assert.equal(chosen.storage_id,'5');assert.equal('into' in chosen,false);
 t=review();await t.detect();assert.equal(t.byClass('inv-places'),undefined);assert.equal(t.confirm().textContent,'Confirm · Synthetic blue ×1');await t.press();await t.save();
 chosen=t.sent().pieces[0].chosen;assert.equal('into' in chosen,false);assert.equal('storage_id' in chosen,false);assert.equal(chosen.condition,'U');
}
async function chipFlows(){
 // f) chips belong to the batch, a confirmed piece keeps its own values
 const t=review();await t.detect();assert.deepEqual(words(t),{into:'No storage yet',condition:'Used'});
 await t.chip('targetStorage','3');assert.equal(Element.focused,t.data('targetStorage'));await t.press();
 await t.detect();assert.equal(words(t).into,'Into Drawer 2');await t.chip('targetStorage','5');
 await t.open(0);assert.equal(words(t).into,'Into Drawer 2');assert.equal(t.confirm().textContent,'Confirm · 1 to Drawer 2');
 await t.open(1);await t.press();await t.save();assert.deepEqual(t.sent().pieces.map(p=>p.chosen.storage_id),['3','5']);
 await t.detect();assert.deepEqual(words(t),{into:'No storage yet',condition:'Used'});
 await t.chip('targetStorage','3');await t.chip('targetCondition','N');assert.deepEqual(words(t),{into:'Into Drawer 2',condition:'New'});
 await t.nodes['empty-queue'].click();await t.detect();assert.deepEqual(words(t),{into:'No storage yet',condition:'Used'});
}
async function reeditFlows(){
 // f2) a confirmed piece that is edited keeps its own row, storage and condition; its chips do not change the batch's
 let t=review({rows:PLACES});await t.detect();await t.press();await t.detect();await t.chip('targetCondition','N');await t.chip('targetStorage','3');
 await t.open(0);assert.equal(words(t).condition,'Used');
 const plus=()=>t.find(n=>n['aria-label']==='Increase quantity'||n.getAttribute?.('aria-label')==='Increase quantity');
 await plus().click();await settle();assert.equal(words(t).condition,'Used');assert.equal(t.confirm().textContent,'Confirm · 2 to Box 5 · Shelf B');
 await t.place(32);assert.equal(words(t).condition,'Used');await t.press();
 assert.deepEqual(words(t),{into:'Into Drawer 2',condition:'New'});await t.press();
 await t.open(0);await t.place('new');await t.chip('targetStorage','5');await t.press();await t.detect();assert.deepEqual(words(t),{into:'Into Drawer 2',condition:'New'});
 // f3) Cancel in the last step takes its Condition back
 t=review();await t.detect();await t.press();await t.nodes.results.click();await t.groups.condition[1].click();await t.nodes.cancel.click();await t.nodes.batch.fire('close');await settle();
 assert.equal(words(t).condition,'Used');await t.save();assert.equal(t.sent().pieces[0].chosen.condition,'U');assert.equal(t.sent().condition,'U');
 // f4) an answer that comes late leaves an open colour list open and chooses nothing
 t=review();let late;t.env.lookup=url=>new Promise(resolve=>{late=()=>resolve(answer(url));});
 await t.detect();await t.data('moreColours').click();late();await settle();
 assert.equal(t.data('moreColours').getAttribute('aria-expanded'),'true');assert.equal(t.confirm().textContent,'Choose a colour');
}
async function lateLookupFlows(){
 // g) late answers
 let t=review({single:null,ids:[11,12]});const held=[];
 t.env.lookup=url=>url.includes('colour=')?new Promise(resolve=>held.push(()=>resolve(answer(url,{single:null,ids:[11,12],rows:[{...PLACES[0],stock_id:url.includes('colour=11')?31:41}]})))):answer(url,{single:null,ids:[11,12]});
 await t.detect();await t.data('swatch',11).click();await t.data('swatch',12).click();await settle();
 held[1]();await settle();held[0]();await settle();
 assert.ok(t.data('place',41));assert.equal(t.data('place',31),undefined);
 await t.chip('targetCondition','N');assert.match(t.lookups().at(-1),/colour=12&condition=N$/);assert.equal(t.byClass('inv-places'),undefined);
 await t.press();held[2]();await settle();assert.equal(t.byClass('inv-places'),undefined);
 await t.save();const chosen=t.sent().pieces[0].chosen;assert.equal('into' in chosen,false);assert.equal(chosen.condition,'N');
 // h) a failing lookup leaves the card as before, and saving works
 t=review();t.env.lookup=()=>({failed:true});await t.detect();
 assert.equal(t.lookups().length,1);assert.equal(t.nodes.message.textContent,'Choose a colour, then confirm');assert.equal(t.byClass('inv-places'),undefined);assert.match(text(t.card),/More colours/);
 await t.data('swatch',11).click();await settle();assert.equal(t.lookups().length,2);await t.press();await t.save();
 assert.equal(t.sent().pieces[0].chosen.color_id,11);assert.equal(t.nodes.total.textContent,0);
}
async function staleFlow(){
 // i) a changed row sends that piece back to review
 const t=review({rows:PLACES});await t.detect();await t.press();await t.detect();await t.place(32);await t.press();
 const error='That stock changed · 3001 in Red, Shelf A · review the piece again';let once=true;
 t.env.saveReply=()=>{if(!once)return null;once=false;return{error,stale:{stock_id:32,piece:'unknown'}};};
 const notice=t.nodes.message.textContent;await t.save();
 assert.equal(t.nodes.batch.open,false);assert.match(text(t.card),/Piece 2 of 2/);const banner=t.data('stale');assert.equal(banner.textContent,error);assert.equal(banner.role,'alert');
 assert.notEqual(Element.focused.dataset.stale,undefined,'focus is on the message, not on Results');assert.equal(t.nodes.message.textContent,notice);assert.match(text(t.nodes.queue.children[0]),/Ready/);assert.match(text(t.nodes.queue.children[1]),/To review/);
 await t.press();await t.save();assert.deepEqual(t.sent().pieces.map(p=>p.chosen.into),[31,31]);assert.equal(t.nodes.total.textContent,0);
}
async function staleManyFlow(){
 // i2) two confirmed pieces with the same changed row both go back to review; the third keeps its own row
 const rows=[...PLACES,{stock_id:33,quantity:4,condition:'U',storage_id:3,storage:'Drawer 2',lot_id:null,lot:null}];
 const t=review({rows});
 await t.detect();await t.place(32);await t.press();
 await t.detect();await t.place(33);await t.press();
 await t.detect();await t.place(32);await t.press();
 const error='That stock changed · 3001 in Red, Shelf A · review the piece again';let once=true;
 t.env.saveReply=()=>{if(!once)return null;once=false;return{error,stale:{stock_id:32,piece:'unknown'}};};
 const notice=t.nodes.message.textContent;await t.save();
 assert.equal(t.nodes.batch.open,false);assert.match(text(t.card),/Piece 1 of 3/);
 assert.equal(t.data('stale').textContent,error);assert.equal(t.data('stale').role,'alert');
 assert.notEqual(Element.focused.dataset.stale,undefined,'focus is on the message, not on Results');assert.equal(t.nodes.message.textContent,notice);
 assert.match(text(t.nodes.queue.children[0]),/To review/);assert.match(text(t.nodes.queue.children[1]),/Ready/);assert.match(text(t.nodes.queue.children[2]),/To review/);
 await t.open(2);assert.match(text(t.card),/Piece 3 of 3/);assert.equal(t.data('stale').textContent,error);assert.equal(t.data('stale').role,'alert');
 await t.press();await t.open(0);await t.press();
 await t.save();assert.deepEqual(t.sent().pieces.map(p=>p.chosen.into),[31,33,31]);assert.equal(t.nodes.total.textContent,0);
}
async function figureAndSheetFlows(){
 // j) figures are not looked up
 let t=review({},[part({item_type:'M'})]);await t.detect();assert.equal(t.lookups().length,0);
 t=review({},[part({kind:'minifigure'})]);await t.detect();assert.equal(t.lookups().length,0);
 // k) the sheet's Condition leaves a piece that goes onto a row alone
 t=review({rows:PLACES});await t.detect();await t.press();await t.detect();await t.place('new');await t.press();
 await t.nodes.results.click();await t.groups.condition[1].click();await t.nodes.save.click();await settle();
 const sent=t.sent();assert.equal(sent.condition,'N');assert.deepEqual(sent.pieces.map(p=>[p.chosen.into,p.chosen.condition]),[[31,'U'],[undefined,'N']]);
}
async function lastStepFlows(){
 // #1955: where the pieces go, the new lot's fields and their reset
 const setQuantity=async(t,n)=>{const input=t.byClass('inv-qty-row').children[0].children[1];input.value=String(n);await input.fire('change');await settle();};
 const openNewLot=async t=>{await t.nodes.results.click();await t.groups.dest[1].click();await t.nodes['new-lot'].click();t.nodes['lot-name'].value='Lot A';await t.nodes['lot-name'].fire('input');};
 const targets=t=>t.nodes['batch-rows'].children.map(r=>r.children.at(-1).textContent);
 let t=review({rows:PLACES});assert.equal(t.nodes['price-sign'].textContent,'€');
 await t.detect();await t.place('new');await t.chip('targetStorage','3');await setQuantity(t,2);await t.press();
 await t.detect();await setQuantity(t,3);await t.press();
 await openNewLot(t);
 assert.equal(t.nodes['lot-goes'].textContent,'2 pieces go to the new lot in Drawer 2. The other 3 keep their own place.');assert.equal(t.nodes['lot-goes'].hidden,false);
 assert.equal(t.nodes.save.textContent,'Add 5 pieces');assert.equal(t.nodes.save.disabled,false);assert.deepEqual(targets(t),['Drawer 2','Box 5']);
 await t.groups.dest[0].click();assert.equal(t.nodes['lot-goes'].hidden,true);await t.groups.dest[1].click();
 await t.nodes['new-lot'].click();assert.equal(t.nodes['lot-goes'].hidden,true);assert.equal(t.nodes.save.textContent,'Add 2 to lot');
 await t.groups['lot-option'][0].click();assert.equal(t.nodes['lot-goes'].textContent,'2 pieces go to Pile A. The other 3 keep their own place.');assert.equal(t.nodes.save.textContent,'Add 2 to Pile A');
 await t.nodes['new-lot'].click();
 t.nodes['lot-price'].value=' 4.50 ';t.nodes['lot-date'].value='2026-12-01';await t.groups['lot-place-option'][1].click();t.nodes.note.value='n';
 assert.equal(t.nodes['lot-place-label'].textContent,'Shop');
 await t.nodes.save.click();await settle();
 assert.deepEqual(t.sent().new_lot,{name:'Lot A',note:'n',price:'4.50',currency:'EUR',date:'2026-12-01',place_id:'p1',storage_id:'3'});
 for(const key of ['lot-name','note','lot-price','lot-date'])assert.equal(t.nodes[key].value,'',key);
 assert.equal(t.nodes['lot-place-label'].textContent,'Not set');assert.equal(t.nodes['storage-label'].textContent,'Not stored');
 assert.match(t.nodes['lot-list'].children.at(-1).textContent,/ · 2 parts$/);
 // one piece, no storage, blank fields
 t=review();await t.detect();await t.press();await openNewLot(t);
 assert.equal(t.nodes['lot-goes'].textContent,'1 piece goes to the new lot.');assert.equal(t.nodes.save.textContent,'Add 1 piece');assert.deepEqual(targets(t),['Not stored']);
 await t.groups['storage-option'][1].click();assert.equal(t.nodes['lot-goes'].textContent,'1 piece goes to the new lot in Drawer 2.');assert.deepEqual(targets(t),['Drawer 2']);
 await t.groups['storage-option'][0].click();await t.nodes.save.click();await settle();
 assert.deepEqual(t.sent().new_lot,{name:'Lot A',note:'',price:null,currency:null,date:null,place_id:null,storage_id:null});
 // fields filled in and then left for loose parts do not come back in the next batch
 t=review();await t.detect();await t.press();await openNewLot(t);await t.groups['storage-option'][1].click();t.nodes['lot-price'].value='3';await t.groups.dest[0].click();await t.nodes.save.click();await settle();
 assert.equal(t.sent().new_lot,null);assert.equal(t.nodes['lot-name'].value,'');assert.equal(t.nodes['lot-price'].value,'');assert.equal(t.nodes['storage-label'].textContent,'Not stored');
 // Condition in the sheet, then Cancel, leaves the chosen place of an unconfirmed piece alone
 t=review({rows:PLACES});await t.detect();await t.press();await t.detect();await t.place(32);const asked=t.lookups().length;
 await t.nodes.results.click();await t.groups.condition[1].click();await settle();await t.nodes.cancel.click();await t.nodes.batch.fire('close');await settle();
 assert.equal(t.lookups().length,asked);await t.press();await t.save();assert.deepEqual(t.sent().pieces.map(p=>[p.chosen.into,p.chosen.condition]),[[31,'U'],[32,'U']]);
 // every piece keeps its own place
 t=review({rows:PLACES});await t.detect();await t.press();await openNewLot(t);
 assert.equal(t.nodes['lot-goes'].textContent,'Every piece keeps its own place, so the new lot would be empty.');assert.equal(t.nodes.save.disabled,true);assert.equal(t.nodes.save.textContent,'Add 1 piece');
 await t.nodes['new-lot'].click();assert.equal(t.nodes['lot-goes'].textContent,'Every piece keeps its own place, so nothing goes to this lot.');assert.equal(t.nodes.save.disabled,true);
}
(async()=>{await lastStepFlows();await colourFlows();await placeFlows();await chipFlows();await reeditFlows();await lateLookupFlows();await staleFlow();await staleManyFlow();await figureAndSheetFlows();await failureFlow();await pictureAndCaptureFlow();await hardeningFlow();await cameraRestoreFlow();await flow();await cameraFlow();await cameraErrorFlow();await overlappingStartFlow();await lateCameraCheckFlow();console.log('Part Spotter runtime passed');})().catch(e=>{console.error(e);process.exitCode=1;});
