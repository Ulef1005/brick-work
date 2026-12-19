/* #1576: the chevron before "Missing parts · N pieces" in the Sell this copy box, in real Chromium at the given widths, light and dark, closed
   and open. The chevron is the summary's ::before (remaining.css); its box comes from DevTools (DOM.getBoxModel of the pseudo-element), relative
   to the summary's own box, so scrolling does not matter. Prints one JSON line and fails when the chevron's vertical centre is more than 2 px from
   the centre of the label's first line, or its left edge is not the other rows' text edge. */
const assert=require('node:assert/strict');
const {launch}=require('../scripts/chrome_launch.cjs');
const [chrome,url,...widths]=process.argv.slice(2);
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
let child=null;
(async()=>{
 const browser=await launch(chrome);child=browser.child;
 let target;
 for(let i=0;i<100&&!target;i++){target=(await (await fetch('http://127.0.0.1:'+browser.port+'/json/list')).json()).find(t=>t.type==='page');if(!target)await delay(50);}
 assert.ok(target,'no page target');
 const socket=new WebSocket(target.webSocketDebuggerUrl);
 await new Promise(resolve=>socket.addEventListener('open',resolve));
 let id=0;const pending=new Map();
 socket.addEventListener('message',event=>{const data=JSON.parse(event.data);if(pending.has(data.id)){const {resolve,reject}=pending.get(data.id);pending.delete(data.id);data.error?reject(data.error):resolve(data.result);}});
 const call=(method,params={})=>new Promise((resolve,reject)=>{const n=++id;pending.set(n,{resolve,reject});socket.send(JSON.stringify({id:n,method,params}));});
 const evaluate=async expression=>{const result=await call('Runtime.evaluate',{expression,returnByValue:true});assert.ok(!result.exceptionDetails,JSON.stringify(result.exceptionDetails));return result.result.value;};
 const quad=model=>{const q=model.border;return {top:Math.min(q[1],q[3],q[5],q[7]),bottom:Math.max(q[1],q[3],q[5],q[7]),left:Math.min(q[0],q[2],q[4],q[6]),right:Math.max(q[0],q[2],q[4],q[6])};};
 const out={},failures=[];
 for(const width of widths.map(Number)){
  for(const theme of ['light','dark']){
   await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});
   await call('Page.navigate',{url:'about:blank'});
   await call('Page.navigate',{url});
   let ready=false;
   for(let i=0;i<250&&!ready;i++){
    await delay(40);
    try{ready=await evaluate(`document.readyState==='complete'&&innerWidth===${width}&&!!window.adminTheme&&!!document.querySelector('[data-module=sell] .bc-sell-dis>summary')`);}catch{ready=false;}
   }
   assert.ok(ready,'the set page with a Sell box did not load at '+width);
   // The Sell box folds (#1577): open it, then the theme.
   await evaluate(`(()=>{const t=document.querySelector('[data-module=sell] .bw-fold-toggle[aria-expanded=false]');if(t)t.click();window.adminTheme.apply('${theme}');})()`);
   for(const open of [false,true]){
    await evaluate(`(()=>{const d=document.querySelector('[data-module=sell] .bc-sell-dis');d.open=${open};d.querySelector('summary').scrollIntoView({block:'center'});document.getAnimations().forEach(a=>a.finish());})()`);
    await delay(50);
    await call('DOM.enable');
    const {root}=await call('DOM.getDocument',{depth:-1});
    const {nodeId}=await call('DOM.querySelector',{nodeId:root.nodeId,selector:'[data-module=sell] .bc-sell-dis>summary'});
    const {node}=await call('DOM.describeNode',{nodeId});
    const before=(node.pseudoElements||[]).find(p=>p.pseudoType==='before');
    assert.ok(before,'the summary has no ::before');
    const summary=quad((await call('DOM.getBoxModel',{nodeId})).model),chevron=quad((await call('DOM.getBoxModel',{backendNodeId:before.backendNodeId})).model);
    const page=await evaluate(`(()=>{
     const s=document.querySelector('[data-module=sell] .bc-sell-dis>summary'),b=s.getBoundingClientRect(),label=s.querySelector('.bc-sell-rowlabel');
     const range=document.createRange();range.selectNodeContents(label);const first=[...range.getClientRects()].filter(r=>r.height>0).sort((x,y)=>x.top-y.top)[0];
     const row=document.querySelector('[data-module=sell] .bc-sell-row .bc-sell-rowlabel').getBoundingClientRect();
     return {top:b.top,left:b.left,line:[first.top-b.top,first.bottom-b.top],rowLeft:row.left-b.left,transform:getComputedStyle(s,'::before').transform,theme:document.documentElement.className};
    })()`);
    const centre=(chevron.top+chevron.bottom)/2-summary.top,line=(page.line[0]+page.line[1])/2;
    const value={centre:+centre.toFixed(1),line:+line.toFixed(1),left:+(chevron.left-summary.left).toFixed(1),rowLeft:+page.rowLeft.toFixed(1),size:[chevron.right-chevron.left,chevron.bottom-chevron.top],transform:page.transform};
    out[`${width}-${theme}-${open?'open':'closed'}`]=value;
    const at=`width=${width} theme=${theme} ${open?'open':'closed'}`;
    if(Math.abs(value.centre-value.line)>2)failures.push(`${at}: the chevron's centre is ${value.centre} px into the row, the label's first line ${value.line} px`);
    if(Math.abs(value.left-value.rowLeft)>1)failures.push(`${at}: the chevron starts at ${value.left} px, the other rows' text at ${value.rowLeft} px`);
    // Shut it points right, open down (a quarter turn): matrix(cos, sin, ...) of the rotation.
    const [cos,sin]=value.transform==='none'?[1,0]:value.transform.slice(7).split(',').map(Number);
    if(open?Math.abs(cos)>0.01||sin<0.99:cos<0.99)failures.push(`${at}: the chevron's rotation is ${value.transform}`);
   }
  }
 }
 process.stdout.write(JSON.stringify(out)+'\n');
 socket.close();child?.kill();
 assert.deepEqual(failures,[]);
 process.exit(0);
})().catch(error=>{console.error(error);child?.kill();process.exit(1);});
