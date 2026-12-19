/* Bordered segmented controls outside Add (#1491, slice 3 of #1462): every part of each control reaches the control's inner top and
   bottom, so the filled (chosen) part and the dividers meet the border, at 390, 1024 and 1440 in light and dark against offline pages;
   no screenshots. The dividers are each part's own border-left (no ::before/::after), so the part's box covers them. The pages, their
   selectors and the parts per shown control at each width (in page order) come from `manifest.json` in the page folder
   (tests/test_segment_geometry.py). */
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{pathToFileURL}=require('node:url');
const [chrome,dir]=process.argv.slice(2);
const {launch}=require('../scripts/chrome_launch.cjs');   // starts Chrome and retries a failed start (#293)
let child=null;
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
// The pytest wrapper kills node after 300 s with SIGKILL, which no exit handler sees, and Chrome runs in its own process group: so stop
// here first (and on SIGTERM/SIGINT) through process.exit, whose handler in chrome_launch.cjs kills Chrome's group and its profile.
setTimeout(()=>{console.error('toni_segment_geometry: no result within 240 s');process.exit(1);},240000).unref();
for(const signal of ['SIGTERM','SIGINT'])process.once(signal,()=>process.exit(1));
(async()=>{
 const manifest=JSON.parse(fs.readFileSync(path.join(dir,'manifest.json'),'utf8'));
 const browser=await launch(chrome);child=browser.child;const port=browser.port;
 const targets=await (await fetch('http://127.0.0.1:'+port+'/json/list')).json();
 const socket=new WebSocket(targets.find(t=>t.type==='page').webSocketDebuggerUrl);
 await new Promise(resolve=>socket.addEventListener('open',resolve));
 let id=0;const pending=new Map();
 socket.addEventListener('message',event=>{const data=JSON.parse(event.data);if(pending.has(data.id)){const {resolve,reject}=pending.get(data.id);pending.delete(data.id);data.error?reject(data.error):resolve(data.result);}});
 const call=(method,params={})=>new Promise((resolve,reject)=>{const n=++id;pending.set(n,{resolve,reject});socket.send(JSON.stringify({id:n,method,params}));});
 const evaluate=async expression=>{const result=await call('Runtime.evaluate',{expression,returnByValue:true});assert.ok(!result.exceptionDetails,JSON.stringify(result.exceptionDetails));return result.result.value;};
 const failures=[];
 for(const theme of ['light','dark']){
  for(const [w,width] of [390,1024,1440].entries()){
   await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});
   for(const page of manifest){
    const file=page.name+'-'+theme+'.html';
    // via about:blank, so the page measured is never the one before (inventory and inventory-queue share selector and counts)
    for(const url of ['about:blank',pathToFileURL(path.join(dir,file)).href]){
     const navigated=await call('Page.navigate',{url});
     assert.ok(!navigated.errorText,`${file}: ${url} did not load: ${navigated.errorText}`);
     let loaded=false;
     for(let i=0;i<250&&!loaded;i++){loaded=await evaluate(`document.readyState==='complete' && location.href===${JSON.stringify(url)}`);if(!loaded)await delay(20);}
     assert.ok(loaded,`${file}: ${url} not loaded within 5 s`);
    }
    // Each part (a button, a link, or a label's span) against the control's inner box: top and bottom within 0.5 px.
    const measured=await evaluate(`(()=>{
     const out=[];
     [...document.querySelectorAll(${JSON.stringify(page.selector)})].filter(c=>c.getClientRects().length).forEach((c,i)=>{
      const cs=getComputedStyle(c),box=c.getBoundingClientRect();
      const innerTop=box.top+parseFloat(cs.borderTopWidth)+parseFloat(cs.paddingTop);
      const innerBottom=box.bottom-parseFloat(cs.borderBottomWidth)-parseFloat(cs.paddingBottom);
      const control=(c.getAttribute('aria-label')||c.className)+'#'+i;
      [...c.children].map(part=>part.tagName==='LABEL'?part.querySelector('span'):part).filter(Boolean).forEach(part=>{
       const r=part.getBoundingClientRect();
       out.push({control,part:part.textContent.trim()||part.getAttribute('aria-label')||part.tagName,top:r.top-innerTop,bottom:r.bottom-innerBottom,height:box.height});
      });
     });
     const parts=[...new Set(out.map(row=>row.control))].map(control=>out.filter(row=>row.control===control).length);
     return {parts,out};
    })()`);
    const {parts,out:rows}=measured;
    if(JSON.stringify(parts)!==JSON.stringify(page.parts[w]))failures.push(`${page.name} width=${width} theme=${theme}: ${page.selector} shown with parts [${parts}], expected [${page.parts[w]}]`);
    for(const row of rows){
     const ok=Number.isFinite(row.top)&&Number.isFinite(row.bottom)&&Math.abs(row.top)<=0.5&&Math.abs(row.bottom)<=0.5;
     const line=`${page.name} width=${width} theme=${theme} control=${row.control} part=${row.part} top=${row.top.toFixed(2)} bottom=${row.bottom.toFixed(2)} height=${row.height.toFixed(1)}`;
     console.log(line);
     if(!ok)failures.push(line);
    }
   }
  }
 }
 socket.close();
 assert.equal(failures.length,0,failures.join('\n'));
 child?.kill();process.exit(0);
})().catch(error=>{console.error(error);child?.kill();process.exit(1);});
