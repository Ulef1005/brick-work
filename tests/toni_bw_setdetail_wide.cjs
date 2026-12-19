/* #1607: the two-column set page (frames 164, 165), in real Chromium, light and dark, at the width given (1440 by default). Waits until the 3D viewer
   shows its controls, then prints one JSON line: per theme the page's scroll width, the stage, per column its blocks, its boxes and their header left
   edges, and `order`, the page's landmarks from top to bottom (the phone order at 390). */
const assert=require('node:assert/strict');
const {launch}=require('../scripts/chrome_launch.cjs');
const [chrome,url,width='1440']=process.argv.slice(2);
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
 const out={};
 const w=Number(width);
 for(const theme of ['light','dark']){
  await call('Emulation.setDeviceMetricsOverride',{width:w,height:900,deviceScaleFactor:1,mobile:false});
  await call('Emulation.setEmulatedMedia',{features:[{name:'prefers-color-scheme',value:theme}]});
  await call('Page.navigate',{url:'about:blank'});   // so that each theme is a fresh load
  await call('Page.navigate',{url});
  let value=null;
  for(let i=0;i<500&&!value;i++){
   await delay(40);
   // The navigation replaces the page's context; a poll that lands in between is retried.
   try{value=(await call('Runtime.evaluate',{returnByValue:true,expression:`(()=>{
    const hero=document.querySelector('#bw-collection .bm-hero.bm-split');
    if(document.readyState!=='complete'||innerWidth!==${w}||!hero||!hero.querySelector('[data-bm-controls]:not([hidden])'))return null;
    const box=n=>{const r=n.getBoundingClientRect(),fold=n.matches('[data-fold]')?n:n.querySelector('[data-fold]');return {name:n.dataset.module||fold?.dataset.module||n.className,x:r.left,y:r.top+scrollY,w:r.width,h:r.height,bottom:r.bottom+scrollY};};
    const shown=n=>n.getBoundingClientRect().height>0;
    const heads=boxes=>boxes.map(n=>n.querySelector('.bw-fold-toggle, h2, h3')).filter(Boolean).map(n=>n.getBoundingClientRect().left);
    const left=hero.querySelector(':scope > .bm-hero-left'),right=hero.querySelector(':scope > .bm-hero-right');
    const leftBoxes=[...left.querySelector(':scope > .bm-boxes').children].flatMap(n=>n.matches('.bc-detail-main')?[...n.children]:[n]).filter(shown);
    const aside=right.querySelector(':scope > .bc-detail-aside');
    const asideBoxes=aside?[...aside.children].filter(shown):[];
    const theme=getComputedStyle(document.body).backgroundColor;
    const models=left.querySelector('.bm-models'),pair=models?{others:box(models.querySelector(':scope > .bm-others')),picker:models.querySelector(':scope > .bm-picker')?box(models.querySelector(':scope > .bm-picker')):null}:null;
    const marks={back:'.bc-detail-back',stage:'.bm-stage',controls:'[data-bm-controls]',setup:'.bm-setup3d',picker:'.bm-picker',credit:'.bm-hero-model .bm-group > .bm-credit',
      open3d:'.bm-open-3d',rows:'.bm-boxes > .bm-block',build:'.bm-build',others:'.bm-others',text:'.bc-hero-text',copy:'.bc-copy-head',answer:'.bc-wish-answer',
      aside:'.bc-detail-aside',main:'.bc-detail-main'};
    const order=Object.entries(marks).flatMap(([k,s])=>[...hero.querySelectorAll(s)].filter(shown).map(n=>[k,n.getBoundingClientRect().top])).sort((a,b)=>a[1]-b[1]).map(([k])=>k);
    return {scroll:document.documentElement.scrollWidth,body:theme,models:pair,order,stage:box(hero.querySelector('.bm-stage')),
      left:{column:box(left),blocks:[...left.children].filter(shown).map(box),boxes:leftBoxes.map(box),heads:heads(leftBoxes)},
      right:{column:box(right),blocks:[...right.children].filter(shown).map(box),boxes:asideBoxes.map(box),heads:heads(asideBoxes)}};})()`})).result.value;}catch{value=null;}
  }
  assert.ok(value,'the set page did not show its 3D controls ('+theme+')');
  out[theme]=value;
 }
 process.stdout.write(JSON.stringify(out)+'\n');
 socket.close();child?.kill();process.exit(0);
})().catch(error=>{console.error(error);child?.kill();process.exit(1);});
