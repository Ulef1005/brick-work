/* #1678: clicking a copy's photo thumb in .bm-strip selects it into the stage instead of opening the generic "Collection image" lightbox. */
const assert=require('node:assert/strict');
const {launch}=require('../scripts/chrome_launch.cjs');
const [chrome,url,width='1440']=process.argv.slice(2);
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
 const w=Number(width);
 await call('Emulation.setDeviceMetricsOverride',{width:w,height:900,deviceScaleFactor:1,mobile:false});
 await call('Emulation.setEmulatedMedia',{features:[{name:'prefers-color-scheme',value:'light'}]});
 await call('Page.navigate',{url});
 let ready=false;
 for(let i=0;i<500&&!ready;i++){
  await delay(40);
  // The navigation replaces the page's context; a poll that lands in between is retried.
  try{ready=(await call('Runtime.evaluate',{returnByValue:true,expression:`document.readyState==='complete'&&innerWidth===${w}&&Boolean(document.querySelector('.bm-strip [data-bm-entry="photo"]'))&&(!document.querySelector('.bm-strip [data-bm-entry="3d"]')||Boolean(document.querySelector('[data-bm-controls]:not([hidden])')))`})).result.value;}catch{ready=false;}
 }
 assert.ok(ready,'the set page did not load with a photo thumb in .bm-strip');
 const waitFor=async selector=>{
  let ok=false;
  for(let i=0;i<100&&!ok;i++){
   ok=(await call('Runtime.evaluate',{returnByValue:true,expression:`document.querySelector(${JSON.stringify(selector)})?.getAttribute('aria-checked')==='true'`})).result.value;
   if(!ok)await delay(40);
  }
  assert.ok(ok,'aria-checked did not become true: '+selector);
 };
 const click=async selector=>{
  const pos=(await call('Runtime.evaluate',{returnByValue:true,expression:`(()=>{
   const el=document.querySelector(${JSON.stringify(selector)});
   if(!el)return null;
   el.scrollIntoView({block:'center',inline:'center'});
   const img=el.matches('[data-bm-entry="photo"]')?el.querySelector('img'):null;
   const target=img&&img.getBoundingClientRect().width>0&&img.getBoundingClientRect().height>0?img:el;
   const r=target.getBoundingClientRect();
   return {x:r.left+r.width/2,y:r.top+r.height/2};
  })()`})).result.value;
  assert.ok(pos,'missing element: '+selector);
  await call('Input.dispatchMouseEvent',{type:'mousePressed',x:pos.x,y:pos.y,button:'left',clickCount:1});
  await call('Input.dispatchMouseEvent',{type:'mouseReleased',x:pos.x,y:pos.y,button:'left',clickCount:1});
  await waitFor(selector);
 };
 const read=async selector=>(await call('Runtime.evaluate',{returnByValue:true,expression:`(()=>{
  const stage=document.querySelector('.bm-stage');
  const entry=document.querySelector(${JSON.stringify(selector)});
  const pane=stage?.querySelector('[data-bm-pane="photo"]');
  const photoImg=pane?.querySelector('img');
  const pic=stage?.querySelector('.bc-hero-picture');
  const canvas=stage?.querySelector('canvas');
  const stage_visible=stage?[...stage.querySelectorAll('*')].some(el=>!el.hidden&&!el.closest('[hidden]')&&el.getBoundingClientRect().height>0):false;
  const model_visible=Boolean(canvas&&canvas.getBoundingClientRect().height>0&&!canvas.closest('[hidden]'));
  const photo_hidden=!pane||pane.hidden;
  const photo_visible=Boolean(pane&&!pane.hidden&&photoImg&&photoImg.getBoundingClientRect().height>0);
  const picture_visible=Boolean(pic&&!pic.hidden&&pic.getBoundingClientRect().height>0);
  const sections_visible=[...document.querySelectorAll('.bm-section-row')].some(el=>el.getBoundingClientRect().height>0);
  return {
   thumb_checked:entry?.getAttribute('aria-checked')==='true',
   stage_src:photoImg?photoImg.getAttribute('src'):null,
   stage_visible,
   model_visible,
   photo_visible,
   photo_hidden,
   lightbox_open:Boolean(document.querySelector('dialog[open]')),
   picture_visible,
   sections_visible
  };
 })()`})).result.value;
 await click('.bm-strip [data-bm-entry="photo"]');
 const photo=await read('.bm-strip [data-bm-entry="photo"]');
 await click('.bm-strip [data-bm-entry="3d"]');
 const threeD=await read('.bm-strip [data-bm-entry="3d"]');
 assert.ok(threeD.thumb_checked,'3D entry was not checked');
 const hasPicture=(await call('Runtime.evaluate',{returnByValue:true,expression:`Boolean(document.querySelector('.bm-strip [data-bm-entry="picture"]'))`})).result.value;
 let pic=null;
 if(hasPicture){
  await click('.bm-strip [data-bm-entry="picture"]');
  pic=await read('.bm-strip [data-bm-entry="picture"]');
  assert.ok(pic.thumb_checked,'Set picture entry was not checked');
 }
 const out={
  thumb_checked:photo.thumb_checked,
  stage_src:photo.stage_src,
  stage_visible:photo.photo_visible,
  lightbox_open:photo.lightbox_open,
  after_3d:{model_visible:threeD.model_visible,photo_hidden:threeD.photo_hidden},
  after_picture:pic?{stage_visible:pic.stage_visible,picture_visible:pic.picture_visible}:{stage_visible:null,picture_visible:null},
  sections_after_photo:photo.sections_visible,
  sections_after_3d:threeD.sections_visible,
  sections_after_picture:pic?pic.sections_visible:null
 };
 process.stdout.write(JSON.stringify(out)+'\n');
})().catch(error=>{console.error(error);process.exitCode=1;}).finally(()=>{socket?.close();child?.kill();});
