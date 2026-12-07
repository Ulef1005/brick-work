/* #1391: the set page at the given widths, in real Chromium. Prints one JSON line: per width the two parts-toolbar buttons (width of the icon and of the word)
   and the width of the page's columns once their content is hidden, next to the layout's own width. */
const {spawn}=require('node:child_process'),assert=require('node:assert/strict');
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
 const out={};
 for(const width of widths.map(Number)){
  await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});
  await call('Page.navigate',{url:'about:blank'});   // so that each width is a fresh load
  await call('Page.navigate',{url});
  let value=null;
  for(let i=0;i<250&&!value;i++){
   await delay(40);
   // The navigation replaces the page's context; a poll that lands in between is retried.
   try{value=(await call('Runtime.evaluate',{returnByValue:true,expression:`(()=>{
    const root=document.querySelector('#bw-collection[data-b-copy]');
    if(document.readyState!=='complete'||innerWidth!==${width}||!root||!root.querySelector('.bc-toolbar [data-bc-filters]'))return null;
    const w=n=>n.getBoundingClientRect().width;
    const buttons=['[data-bc-filters]','[data-bc-sort-open]'].map(q=>{const b=root.querySelector('.bc-toolbar '+q);return {icon:w(b.querySelector('svg')),word:w(b.querySelector('span'))};});
    const layout=root.querySelector('.bc-detail-layout'),columns=[...layout.children],inner=columns.flatMap(c=>[...c.children]);
    const was=inner.map(n=>n.style.display);inner.forEach(n=>n.style.display='none');
    const result={buttons,columns:columns.map(w),full:w(layout),scroll:document.documentElement.scrollWidth};
    inner.forEach((n,i)=>n.style.display=was[i]);return result;})()`})).result.value;}catch{value=null;}
  }
  assert.ok(value,'the set page did not load at '+width);
  out[width]=value;
 }
 process.stdout.write(JSON.stringify(out)+'\n');
 socket.close();child?.kill();process.exit(0);
})().catch(error=>{console.error(error);child?.kill();process.exit(1);});
