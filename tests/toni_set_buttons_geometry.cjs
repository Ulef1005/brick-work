/* #1495: measure the set page's missing-card action buttons at the given widths, in real Chromium.
   Prints one JSON line: per width the visible .bc-missing-card entries (button labels, rightmost
   button edge, card inner right edge, gap, button flags), candidate count, scrollWidth, innerWidth. */
const assert=require('node:assert/strict');
const {launch}=require('../scripts/chrome_launch.cjs');
const [chrome,url,...widths]=process.argv.slice(2);
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
let child=null;
(async()=>{
 assert.ok(chrome&&url&&widths.length,'usage: node tests/toni_set_buttons_geometry.cjs <chrome> <url> <width>...');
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
  assert.ok(Number.isFinite(width)&&width>0,'invalid width: '+width);
  await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});
  await call('Page.navigate',{url:'about:blank'});   // so that each width is a fresh load
  await call('Page.navigate',{url});
  let value=null,expanded=false;
  for(let i=0;i<250&&!value;i++){
   await delay(40);
   // The navigation replaces the page's context; a poll that lands in between is retried.
   try{value=(await call('Runtime.evaluate',{returnByValue:true,expression:`(()=>{
    if(document.readyState!=='complete'||innerWidth!==${width})return null;
    const isVisible=el=>{
     if(!el||el.getClientRects().length===0)return false;
     for(let n=el;n&&n.nodeType===1;n=n.parentElement){
      if(n.hidden)return false;
      const cs=getComputedStyle(n);
      if(cs.display==='none'||cs.visibility==='hidden'||cs.visibility==='collapse')return false;
     }
     return true;
    };
    const visibleCards=[...document.querySelectorAll('.bc-missing-card')].filter(isVisible);
    if(!visibleCards.length)return null;
    const text=el=>(el.textContent||'').trim().replace(/\\s+/g,' ');
    if(!${expanded}){
     const more=document.querySelector('[data-bc-missing-more]');
     if(more&&isVisible(more)){
      const rect=more.getBoundingClientRect();
      if(rect.width>0&&rect.height>0&&text(more).startsWith('+')){
       more.click();
       return {expanded:true};
      }
     }
    }
    const cards=visibleCards.map(card=>{
     const strong=card.querySelector('strong');
     const name=((strong&&text(strong))||text(card)).slice(0,40);
     const btns=[...card.querySelectorAll('.bc-pl-acts button')].filter(b=>isVisible(b)&&b.getBoundingClientRect().width>0);
     const buttons=btns.map(text);
     const lastRight=btns.length?Math.max(...btns.map(b=>b.getBoundingClientRect().right)):null;
     const cs=getComputedStyle(card);
     const innerRight=card.getBoundingClientRect().right-(parseFloat(cs.borderRightWidth)||0)-(parseFloat(cs.paddingRight)||0);
     return {
      name,
      buttons,
      lastRight,
      innerRight,
      gap:lastRight===null?null:innerRight-lastRight,
      hasFoundAll:buttons.some(l=>l==='Found all'),
      hasFoundOne:buttons.some(l=>l==='Found 1'),
      hasTake:buttons.some(l=>l.startsWith('Take')),
     };
    });
    const candidates=cards.filter(c=>c.hasFoundOne&&c.hasTake&&!c.hasFoundAll).length;
    return {cards,candidates,scroll:document.documentElement.scrollWidth,innerWidth};
   })()`})).result.value;}catch{value=null;}
   if(value&&value.expanded){expanded=true;value=null;await delay(200);continue;}
  }
  assert.ok(value,'the set page did not load at '+width);
  out[width]=value;
 }
 process.stdout.write(JSON.stringify(out)+'\n');
 socket.close();child?.kill();process.exit(0);
})().catch(error=>{console.error(error);child?.kill();process.exit(1);});
