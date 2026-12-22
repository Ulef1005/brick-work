/* #1607: the two-column set page (frames 164, 165), in real Chromium, light and dark, at the width given (1440 by default). Waits until the 3D viewer
   shows its controls (mode `plain`: until the page has loaded, for a page without a viewer), then prints one JSON line: per theme the page's scroll
   width, the stage and its picture, per column its blocks (the head's parts one by one), its boxes and their header left edges, `order`, the page's landmarks from top to bottom
   (the phone order at 390), and `at`, the first shown element of each landmark. Mode `media` adds, in the light theme, `media`: what bw-hero-media.js leaves shown of the model's rows and of the Model
   select beside Other models after another entry (the picture or a photo) is chosen, after the 3D model is chosen again, and after the viewer reports it failed. */
const assert=require('node:assert/strict');
const {launch}=require('../scripts/chrome_launch.cjs');
const [chrome,url,width='1440',mode='viewer']=process.argv.slice(2);
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
let child=null,socket=null;
(async()=>{
 const browser=await launch(chrome);child=browser.child;
 let target;
 for(let i=0;i<100&&!target;i++){target=(await (await fetch('http://127.0.0.1:'+browser.port+'/json/list')).json()).find(t=>t.type==='page');if(!target)await delay(50);}
 assert.ok(target,'no page target');
 socket=new WebSocket(target.webSocketDebuggerUrl);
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
    if(document.readyState!=='complete'||innerWidth!==${w}||!hero||(${JSON.stringify(mode)}!=='plain'&&!hero.querySelector('[data-bm-controls]:not([hidden])')))return null;
    const box=n=>{const r=n.getBoundingClientRect(),fold=n.matches('[data-fold]')?n:n.querySelector('[data-fold]');return {name:n.dataset.module||fold?.dataset.module||n.className,x:r.left,y:r.top+scrollY,w:r.width,h:r.height,bottom:r.bottom+scrollY};};
    const shown=n=>n.getBoundingClientRect().height>0;
    const heads=boxes=>boxes.map(n=>n.querySelector('.bw-fold-toggle, h2, h3')).filter(Boolean).map(n=>n.getBoundingClientRect().left);
    const left=hero.querySelector(':scope > .bm-hero-left'),right=hero.querySelector(':scope > .bm-hero-right');
    const leftBoxes=[...left.querySelectorAll(':scope > .bm-hero-head > .bc-copy-head'),...left.querySelector(':scope > .bm-boxes').children].flatMap(n=>n.matches('.bc-detail-main')?[...n.children]:[n]).filter(shown);
    const aside=right.querySelector(':scope > .bm-boxes-right > .bc-detail-aside');
    const asideBoxes=aside?[...aside.children].filter(shown):[];
    const theme=getComputedStyle(document.body).backgroundColor;
    const models=right.querySelector('.bm-models'),pair=models?{others:box(models.querySelector(':scope > .bm-others')),picker:models.querySelector(':scope > .bm-picker')?box(models.querySelector(':scope > .bm-picker')):null}:null;
    const find=(s,label)=>[...hero.querySelectorAll(s)].filter(n=>!label||n.querySelector('.bm-section-row-t')?.textContent.trim()===label);
    const marks={back:'.bc-detail-back',stage:'.bm-stage',title:'.bm-block-title',controls:'.bm-open-row',setup:'.bm-setup3d',picker:'.bm-picker',credit:'.bm-hero-model .bm-group > .bm-credit',
      open3d:'.bm-open-3d',rows:'.bm-boxes-right .bm-group[data-bm-group="model"]',stuck:['.bm-boxes-right .bm-group[data-bm-group="model"] > a.bm-section-row','Build until stuck'],
      sections:['.bm-boxes-right .bm-group[data-bm-group="model"] > a.bm-section-row','Sections'],build:'.bm-build',others:'.bm-others',text:'.bc-hero-text',copy:'.bc-copy-head',answer:'.bc-wish-answer',
      aside:'.bc-detail-aside',main:'.bc-detail-main'};
    const match=v=>Array.isArray(v)?find(v[0],v[1]):find(v);
    const picture=hero.querySelector('.bm-stage > .bc-hero-picture:not([hidden])');
    const order=Object.entries(marks).flatMap(([k,s])=>match(s).filter(shown).map(n=>[k,n.getBoundingClientRect().top])).sort((a,b)=>a[1]-b[1]).map(([k])=>k);
    const at=Object.fromEntries(Object.entries(marks).map(([k,s])=>{const n=match(s).find(shown);return [k,n?box(n):null];}));
    const buildEl=find('.bm-build').find(shown);
    const rowsAboveBuild=buildEl?find('.bm-boxes-right .bm-group[data-bm-group="model"] > a.bm-section-row').filter(n=>shown(n)&&n.getBoundingClientRect().top<buildEl.getBoundingClientRect().top).sort((a,b)=>b.getBoundingClientRect().top-a.getBoundingClientRect().top):[];
    const rowAboveBuildBorderBottom=rowsAboveBuild.length?getComputedStyle(rowsAboveBuild[0]).borderBottomWidth:null;
    const btn=n=>{if(!n||!shown(n))return null;const s=getComputedStyle(n);return {...box(n),borderTopWidth:s.borderTopWidth,borderRightWidth:s.borderRightWidth,borderBottomWidth:s.borderBottomWidth,borderLeftWidth:s.borderLeftWidth,paddingTop:s.paddingTop,paddingRight:s.paddingRight,paddingBottom:s.paddingBottom,paddingLeft:s.paddingLeft,fontSize:s.fontSize,fontWeight:s.fontWeight,boxShadow:s.boxShadow};};
    const mediaRowEl=hero.querySelector('.bm-row');
    const mediaRow=mediaRowEl&&shown(mediaRowEl)?box(mediaRowEl):null;
    const buttons={play:btn(hero.querySelector('.bm-open-row [data-bm-play]')),open3d:btn(hero.querySelector('.bm-open-row .bm-open-3d .bm-ext-btn'))};
    return {at,mediaRow,buttons,rowAboveBuildBorderBottom,scroll:document.documentElement.scrollWidth,body:theme,models:pair,order,stage:box(hero.querySelector('.bm-stage')),picture:picture?box(picture):null,
      left:{column:box(left),blocks:[...left.children].flatMap(n=>n.matches('.bm-hero-head')?[...n.children]:[n]).filter(shown).map(box),boxes:leftBoxes.map(box),heads:heads(leftBoxes)},
      right:{column:box(right),blocks:[...right.children].flatMap(n=>n.matches('.bm-boxes-right')?[...n.children]:[n]).filter(shown).map(box),boxes:asideBoxes.map(box),heads:heads(asideBoxes)}};})()`})).result.value;}catch{value=null;}
  }
  assert.ok(value,'the set page did not show its 3D controls ('+theme+')');
  out[theme]=value;
  if(mode==='media'&&theme==='light'){
   // The model's rows (right column) and the Model select beside Other models follow the chosen medium; `shown` counts those with a height.
   const step=async action=>{await call('Runtime.evaluate',{expression:action});await delay(100);
    return (await call('Runtime.evaluate',{returnByValue:true,expression:`(()=>{const n=s=>[...document.querySelectorAll(s)].filter(e=>e.getBoundingClientRect().height>0).length;
     return {rows:n('.bm-hero-right .bm-boxes-right [data-bm-group="model"]'),title:n('.bm-hero-right .bm-boxes-right .bm-block-title'),picker:n('.bm-models > .bm-picker'),entries:document.querySelectorAll('[data-bm-entry]').length};})()`})).result.value;};
   out.media={start:await step('0'),
    other:await step(`document.querySelector('[data-bm-entry]:not([data-bm-entry="3d"])').click()`),
    model:await step(`document.querySelector('[data-bm-entry="3d"]').click()`),
    failed:await step(`document.querySelector('[data-bm-media]').dispatchEvent(new CustomEvent('bm-model-failed'))`)};
  }
 }
 process.stdout.write(JSON.stringify(out)+'\n');
})().catch(error=>{console.error(error);process.exitCode=1;}).finally(()=>{socket?.close();child?.kill();});
