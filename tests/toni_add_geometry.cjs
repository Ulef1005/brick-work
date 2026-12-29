/* Add segmented control geometry (#1487): How, Where and Scan groups at 390, 1024 and 1440 in light and dark against an offline page; no screenshots. */
const path=require('node:path'),assert=require('node:assert/strict');
const [chrome,dir]=process.argv.slice(2);
const {launch}=require('../scripts/chrome_launch.cjs');   // starts Chrome and retries a failed start (#293)
let child=null;
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
(async()=>{
 let port;
 const browser=await launch(chrome);child=browser.child;port=browser.port;
 const targets=await (await fetch('http://127.0.0.1:'+port+'/json/list')).json();
 const socket=new WebSocket(targets.find(t=>t.type==='page').webSocketDebuggerUrl);
 await new Promise(resolve=>socket.addEventListener('open',resolve));
 let id=0;const pending=new Map();
 socket.addEventListener('message',event=>{const data=JSON.parse(event.data);if(pending.has(data.id)){const {resolve,reject}=pending.get(data.id);pending.delete(data.id);data.error?reject(data.error):resolve(data.result);}});
 const call=(method,params={})=>new Promise((resolve,reject)=>{const n=++id;pending.set(n,{resolve,reject});socket.send(JSON.stringify({id:n,method,params}));});
 const evaluate=async expression=>{const result=await call('Runtime.evaluate',{expression,returnByValue:true});assert.ok(!result.exceptionDetails,JSON.stringify(result.exceptionDetails));return result.result.value;};
 const failures=[];
 for(const [theme,file] of [['light','add-light.html'],['dark','add-dark.html']]){
  for(const width of [390,1024,1440]){
   await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});
   await call('Page.navigate',{url:'file://'+path.join(dir,file)});
   for(let i=0;i<100;i++){if(await evaluate(`document.readyState==='complete' && location.href.endsWith('${file}')`))break;await delay(20);}
   // Every segment in turn (a checked one is what the user sees): its bottom is the container's inner bottom and it lies inside the viewport.
   const rows=await evaluate(`(()=>{
    const out=[];
    // The Scan page is hidden until it is chosen: shown here, so that its switches are measured too.
    document.querySelectorAll('#bw-add section[data-mode="scan"]').forEach(section=>{section.hidden=false;});
    [...document.querySelectorAll('#bw-add .bw-add-segments.bw-add-continuous')].forEach((c,i)=>{
     const cs=getComputedStyle(c);
     const innerBottom=c.getBoundingClientRect().bottom-parseFloat(cs.borderBottomWidth)-parseFloat(cs.paddingBottom);
     const legend=c.closest('fieldset')?.querySelector('legend')?.textContent.trim();
     const group=legend||(['How','Where'][i]||'group-'+i);
     [...c.querySelectorAll('input')].forEach(input=>{
      input.checked=true;
      const span=input.nextElementSibling,r=span.getBoundingClientRect();
      out.push({group,segment:span.textContent.trim(),innerBottom,checkedBottom:r.bottom,right:r.right,viewport:innerWidth});
     });
    });
    return out;
   })()`);
   if(rows.length<15)failures.push(`width=${width} theme=${theme}: expected 5 How, 3 Where and 7 Scan segments, got ${rows.length}`);
   for(const row of rows){
    const diff=row.checkedBottom-row.innerBottom;
    const ok=Number.isFinite(diff)&&Math.abs(diff)<=0.5&&row.right<=row.viewport+0.5;
    console.log(`width=${width} theme=${theme} group=${row.group} segment=${row.segment} diff=${Number.isFinite(diff)?diff.toFixed(2):'NaN'} right=${row.right.toFixed(1)}/${row.viewport}`);
    if(!ok)failures.push(`width=${width} theme=${theme} group=${row.group} segment=${row.segment} diff=${Number.isFinite(diff)?diff.toFixed(2):'NaN'} right=${row.right.toFixed(1)}/${row.viewport}`);
   }
  }
 }
 socket.close();
 assert.equal(failures.length,0,failures.join('; '));
 child?.kill();process.exit(0);
})().catch(error=>{console.error(error);child?.kill();process.exit(1);});
