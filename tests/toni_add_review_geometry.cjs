/* Add, Review and add at 390 and 1440, light and dark (#1585): the real bw-add.js builds the review rows from a stubbed /review answer in an
   offline page. In a row the set's number and name keep their width and their text does not run into a note (the part-list line, a check
   note) or into the part-list picker below; on the phone the first row starts close below the intro text. Prints one JSON line; no screenshots. */
const path=require('node:path'),assert=require('node:assert/strict');
const [chrome,dir]=process.argv.slice(2);
const {launch}=require('../scripts/chrome_launch.cjs');   // starts Chrome and retries a failed start (#293)
let child=null;
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
(async()=>{
 const browser=await launch(chrome);child=browser.child;
 const targets=await (await fetch('http://127.0.0.1:'+browser.port+'/json/list')).json();
 const socket=new WebSocket(targets.find(t=>t.type==='page').webSocketDebuggerUrl);
 await new Promise(resolve=>socket.addEventListener('open',resolve));
 let id=0;const pending=new Map();
 socket.addEventListener('message',event=>{const data=JSON.parse(event.data);if(pending.has(data.id)){const {resolve,reject}=pending.get(data.id);pending.delete(data.id);data.error?reject(data.error):resolve(data.result);}});
 const call=(method,params={})=>new Promise((resolve,reject)=>{const n=++id;pending.set(n,{resolve,reject});socket.send(JSON.stringify({id:n,method,params}));});
 const evaluate=async expression=>{const result=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});assert.ok(!result.exceptionDetails,JSON.stringify(result.exceptionDetails));return result.result.value;};
 const failures=[],out={};
 for(const [theme,file] of [['light','review-light.html'],['dark','review-dark.html']]){
  for(const width of [390,1440]){
   const at=`width=${width} theme=${theme}`;
   await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});
   await call('Page.navigate',{url:'file://'+path.join(dir,file)});
   for(let i=0;i<100;i++){if(await evaluate(`document.readyState==='complete' && location.href.endsWith('${file}') && !!window.BrickAdd`))break;await delay(20);}
   // Paste mode, one line, Review: bw-add.js asks the stubbed /review and draws the rows.
   await evaluate(`(()=>{const root=document.querySelector('#bw-add'),paste=root.querySelector('input[name="mode"][value="paste"]');paste.checked=true;paste.dispatchEvent(new Event('change',{bubbles:true}));
    const text=root.querySelector('[data-paste]');text.value='31203-1';text.dispatchEvent(new Event('input',{bubbles:true}));const review=root.querySelector('[data-review]');review.disabled=false;review.click();})()`);
   let ready=false;
   for(let i=0;i<150&&!ready;i++){ready=await evaluate(`document.querySelectorAll('#bw-add [data-review-rows] tr.bw-add-sub').length>0`);if(!ready)await delay(20);}
   if(!ready){failures.push(`${at}: the review rows were not drawn`);continue;}
   const value=await evaluate(`(()=>{
    const box=b=>({top:+b.top.toFixed(1),bottom:+b.bottom.toFixed(1),left:+b.left.toFixed(1),right:+b.right.toFixed(1)});
    const ink=n=>{const range=document.createRange();range.selectNodeContents(n);return [...range.getClientRects()].filter(b=>b.width>0&&b.height>0).map(box);};
    const panel=document.querySelector('#bw-add [data-review-panel]'),rows=[...panel.querySelectorAll('[data-review-rows] tr:not(.bw-add-sub)')];
    return {intro:box(panel.querySelector('h2+p.secondary').getBoundingClientRect()),first:box(rows[0].querySelector('.bw-add-item').getBoundingClientRect()),
     rows:rows.map(tr=>{const item=tr.querySelector('.bw-add-item'),identity=item.querySelector('.identity'),sub=tr.classList.contains('has-sub')?tr.nextElementSibling.querySelector('.bw-add-part-list'):null;
      return {number:identity.querySelector('.mono').textContent,identity:{...box(identity.getBoundingClientRect()),client:identity.clientWidth,scroll:identity.scrollWidth},
       text:ink(identity),notes:[...item.querySelectorAll(':scope>p')].map(p=>({text:p.textContent.slice(0,40),ink:ink(p)})),item:box(item.getBoundingClientRect()),
       list:sub&&box(sub.getBoundingClientRect())};}),
     scroll:document.documentElement.scrollWidth};
   })()`);
   out[theme+'-'+width]=value;
   const meet=(a,b)=>a.left<b.right-0.5&&b.left<a.right-0.5&&a.top<b.bottom-0.5&&b.top<a.bottom-0.5;
   for(const row of value.rows){
    // The number and name keep the width they need (a collapsed identity lets them spill over whatever stands beside them).
    if(row.identity.scroll>row.identity.client+1)failures.push(`${at} ${row.number}: the identity is ${row.identity.client} px wide for ${row.identity.scroll} px of text`);
    for(const note of row.notes)if(row.text.some(t=>note.ink.some(n=>meet(t,n))))failures.push(`${at} ${row.number}: '${note.text}' is drawn over the number and name`);
    if(row.list&&row.item.bottom>row.list.top+0.5)failures.push(`${at} ${row.number}: the item (bottom ${row.item.bottom}) runs into the part list (top ${row.list.top})`);
   }
   // On the phone no empty band between the intro text and the first row (product, 16.12.: about 130 px in the simulator; 50 px here).
   const gap=value.first.top-value.intro.bottom;
   if(width<1280&&gap>64)failures.push(`${at}: ${gap} px between the intro text and the first row`);
   if(value.scroll>width)failures.push(`${at}: the page scrolls sideways (${value.scroll} px)`);
  }
 }
 process.stdout.write(JSON.stringify(out)+'\n');
 socket.close();child?.kill();
 assert.deepEqual(failures,[]);
 process.exit(0);
})().catch(error=>{console.error(error);child?.kill();process.exit(1);});
