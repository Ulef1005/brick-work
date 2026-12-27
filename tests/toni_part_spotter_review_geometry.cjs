/* The review card of Part Spotter (#1954) at 320, 375, 390 and 1440 in light and dark, against the offline pages that
   tests/test_part_spotter_review_42.py writes; no screenshots. /detect and /lookup are stubbed in the page, a photo goes in through the
   file input. Content: a long storage name inside a location, a long lot name, two own rows, a single colour. */
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{pathToFileURL}=require('node:url');
const [chrome,dir]=process.argv.slice(2);
const {launch}=require('../scripts/chrome_launch.cjs');   // starts Chrome and retries a failed start (#293)
let child=null;
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
setTimeout(()=>{console.error('toni_part_spotter_review_geometry: no result within 240 s');process.exit(1);},240000).unref();
for(const signal of ['SIGTERM','SIGINT'])process.once(signal,()=>process.exit(1));

// runs in the page
function start(data){
 const rows=[{stock_id:31,quantity:12,condition:'U',storage_id:data.storage,storage:data.name,lot_id:7,lot:data.lot},
  {stock_id:32,quantity:2,condition:'U',storage_id:null,storage:null,lot_id:8,lot:data.lot}];
 const reply=body=>Promise.resolve(new Response(JSON.stringify(body),{status:200,headers:{'Content-Type':'application/json'}}));
 window.fetch=url=>{
  url=String(url);
  if(url.endsWith('/detect'))return reply({token:'signed',unresolved:[],candidates:[{item_id:1,item_type:'P',item_no:'3001',name:'Brick 2 x 4',score:.91,
   owned_summary:{total:14,text:'You have 14: Synthetic colour 14',colours:[{color_id:990001}],needed_count:2}}]});
  if(url.includes('/lookup?'))return reply({colours:{colours:[{color_id:990001,name:'Synthetic colour',rgb:'ABCDEF',owned:14,rows:2}],single:990001,known:true},
   ...(url.includes('colour=')?{existing:{rows,total:14,other_conditions:0}}:{})});
  return reply({});
 };
 const canvas=document.createElement('canvas');canvas.width=canvas.height=24;
 canvas.toBlob(blob=>{
  const input=document.querySelector('#bw-inventory [data-file]'),transfer=new DataTransfer();
  transfer.items.add(new File([blob],'piece.png',{type:'image/png'}));input.files=transfer.files;
  input.dispatchEvent(new Event('change',{bubbles:true}));
 });
 return true;
}
// runs in the page: chooses the long storage on the chip, opens both chip lists and measures
function measure(data){
 const card=document.querySelector('#bw-inventory [data-review]');
 card.querySelector(`[data-option="targetStorage:${data.storage}"]`).click();
 card.querySelector('[data-target-storage]').click();card.querySelector('[data-target-condition]').click();
 const out=[],root=document.documentElement,edge=card.getBoundingClientRect().right;
 const name=n=>n.tagName.toLowerCase()+(typeof n.className==='string'&&n.className?'.'+n.className.trim().replace(/\s+/g,'.'):'')+' "'+n.textContent.trim().slice(0,30)+'"';
 for(const [what,n] of [['document',root],['card',card]])if(n.scrollWidth>n.clientWidth)out.push(`${what} overflows: ${n.scrollWidth} > ${n.clientWidth}`);
 if(edge>root.clientWidth+0.5)out.push(`card ends at ${edge.toFixed(1)}, past the window's ${root.clientWidth}`);
 for(const n of card.querySelectorAll('*')){if(!n.getClientRects().length)continue;const right=n.getBoundingClientRect().right;if(right>edge+0.5)out.push(`${name(n)} passes the card's right edge by ${(right-edge).toFixed(1)}`);}
 for(const [selector,count] of [['.inv-target',2],['.inv-change',1],['.inv-places label',3],['.inv-targets [role=option]',4]]){
  const shown=[...card.querySelectorAll(selector)].filter(n=>n.getClientRects().length);
  if(shown.length<count)out.push(`${selector}: ${shown.length} shown, expected at least ${count}`);
  for(const n of shown)if(n.getBoundingClientRect().height<43.5)out.push(`${name(n)} is ${n.getBoundingClientRect().height.toFixed(1)} px high`);
 }
 const confirm=card.querySelector('[data-confirm]');
 if(!confirm.textContent.includes(data.name))out.push(`${name(confirm)} does not name the storage`);
 if(confirm.scrollWidth>confirm.clientWidth||confirm.scrollHeight>confirm.clientHeight)out.push(`${name(confirm)} is cut`);
 const rings=[...card.querySelectorAll('.inv-places label')].map(label=>({on:label.classList.contains('on'),width:getComputedStyle(label.querySelector('i')).borderTopWidth}));
 if(rings.filter(r=>r.on).length!==1||rings.some(r=>(r.width==='6px')!==r.on))out.push(`place rings: ${JSON.stringify(rings)}`);
 if(window.innerWidth===1440){
  const twoLine=[...card.querySelectorAll('.inv-places label')].filter(label=>{const h=label.querySelector('span')?.getBoundingClientRect().height||0;return h>25&&h<=45;});
  if(!twoLine.length)out.push('no two-line place row at 1440');
  for(const label of twoLine){const h=label.getBoundingClientRect().height;if(h>45)out.push(`${name(label)} is ${h.toFixed(1)} px high, expected at most 45`);}
 }
 return out;
}

// runs in the page: confirms the piece onto a new place and opens the last step with a new lot (#1955)
function openLastStep(){
 const root=document.querySelector('#bw-inventory');
 root.querySelector('[data-place=new]').click();root.querySelector('[data-confirm]').click();root.querySelector('[data-results]').click();
 root.querySelector('[data-dest=lot]').click();root.querySelector('[data-new-lot]').click();
 const name=root.querySelector('[data-lot-name]');name.value='Box of bricks';name.dispatchEvent(new Event('input',{bubbles:true}));
 return true;
}
function measureLastStep(data){
 const sheet=document.querySelector('#bw-inventory [data-batch]'),out=[],edge=sheet.getBoundingClientRect().right;
 if(!sheet.open)return ['the last step is not open'];
 if(sheet.scrollWidth>sheet.clientWidth)out.push(`last step overflows: ${sheet.scrollWidth} > ${sheet.clientWidth}`);
 for(const n of sheet.querySelectorAll('*')){if(!n.getClientRects().length||n.closest('.inv-visually-hidden'))continue;const right=n.getBoundingClientRect().right;if(right>edge+0.5)out.push(`last step: ${n.tagName} "${n.textContent.trim().slice(0,30)}" passes the edge by ${(right-edge).toFixed(1)}`);}
 for(const key of ['lot-name','lot-price','lot-date','lot-place','storage','save','cancel']){const n=sheet.querySelector(`[data-${key}]`),box=(n.closest('.inv-money')||n).getBoundingClientRect();if(box.height<43.5)out.push(`last step: ${key} is ${box.height.toFixed(1)} px high`);}
 const goes=sheet.querySelector('[data-lot-goes]').textContent,save=sheet.querySelector('[data-save]');
 if(goes!==`1 piece goes to the new lot in ${data.name}.`)out.push(`last step says "${goes}"`);
 if(save.disabled||save.textContent!=='Add 1 piece')out.push(`last step button: "${save.textContent}" ${save.disabled}`);
 return out;
}

(async()=>{
 const data=JSON.parse(fs.readFileSync(path.join(dir,'manifest.json'),'utf8'));
 const browser=await launch(chrome);child=browser.child;const port=browser.port;
 const targets=await (await fetch('http://127.0.0.1:'+port+'/json/list')).json();
 const socket=new WebSocket(targets.find(t=>t.type==='page').webSocketDebuggerUrl);
 await new Promise(resolve=>socket.addEventListener('open',resolve));
 let id=0;const pending=new Map();
 socket.addEventListener('message',event=>{const message=JSON.parse(event.data);if(pending.has(message.id)){const {resolve,reject}=pending.get(message.id);pending.delete(message.id);message.error?reject(message.error):resolve(message.result);}});
 const call=(method,params={})=>new Promise((resolve,reject)=>{const n=++id;pending.set(n,{resolve,reject});socket.send(JSON.stringify({id:n,method,params}));});
 const evaluate=async expression=>{const result=await call('Runtime.evaluate',{expression,returnByValue:true});assert.ok(!result.exceptionDetails,JSON.stringify(result.exceptionDetails));return result.result.value;};
 const until=async(expression,what)=>{for(let i=0;i<250;i++){if(await evaluate(expression))return;await delay(20);}assert.fail(what+' not there within 5 s');};
 const failures=[];
 for(const theme of ['light','dark']){
  await call('Emulation.setEmulatedMedia',{features:[{name:'prefers-color-scheme',value:theme}]});
  for(const width of [320,375,390,1440]){
   const label=`width=${width} theme=${theme}`,url=pathToFileURL(path.join(dir,`review-${theme}.html`)).href;
   await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});
   for(const target of ['about:blank',url]){
    const navigated=await call('Page.navigate',{url:target});
    assert.ok(!navigated.errorText,`${label}: ${target} did not load: ${navigated.errorText}`);
    await until(`document.readyState==='complete' && location.href===${JSON.stringify(target)}`,`${label}: ${target}`);
   }
   await evaluate(`document.documentElement.classList.remove('tw-light','tw-dark'),document.documentElement.classList.add('tw-${theme}'),true`);
   await evaluate(`(${start})(${JSON.stringify(data)})`);
   await until(`Boolean(document.querySelector('#bw-inventory [data-review] .inv-places'))`,`${label}: the review card with its places`);
   const found=await evaluate(`(${measure})(${JSON.stringify(data)})`);
   await evaluate(`(${openLastStep})()`);
   found.push(...await evaluate(`(${measureLastStep})(${JSON.stringify(data)})`));
   if(process.env.BW_SHOTS){const shot=await call('Page.captureScreenshot',{format:'png'});fs.writeFileSync(path.join(process.env.BW_SHOTS,`last-step-${theme}-${width}.png`),Buffer.from(shot.data,'base64'));}
   console.log(`${label}: ${found.length} failures`);
   failures.push(...found.map(line=>`${label}: ${line}`));
  }
 }
 socket.close();
 assert.equal(failures.length,0,failures.join('\n'));
 child?.kill();process.exit(0);
})().catch(error=>{console.error(error);child?.kill();process.exit(1);});
