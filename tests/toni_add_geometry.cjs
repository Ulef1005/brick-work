/* Add segmented control geometry (#1487): How and Where groups at 390, 1024 and 1440 in light and dark against an offline page; no screenshots. */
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
   const rows=await evaluate(`(()=>{
    return [...document.querySelectorAll('#bw-add .bw-add-segments.bw-add-continuous')].map((c,i)=>{
     const cs=getComputedStyle(c);
     const innerBottom=c.getBoundingClientRect().bottom-parseFloat(cs.borderBottomWidth)-parseFloat(cs.paddingBottom);
     const checked=c.querySelector('input:checked + span');
     const checkedBottom=checked?checked.getBoundingClientRect().bottom:null;
     const legend=c.closest('fieldset')?.querySelector('legend')?.textContent.trim();
     const group=legend||(['How','Where'][i]||'group-'+i);
     return {group,innerBottom,checkedBottom};
    });
   })()`);
   if(rows.length!==2)failures.push(`width=${width} theme=${theme}: expected 2 containers, got ${rows.length}`);
   for(const row of rows){
    const diff=row.checkedBottom===null?NaN:row.checkedBottom-row.innerBottom;
    const ok=Number.isFinite(row.innerBottom)&&Number.isFinite(row.checkedBottom)&&Math.abs(diff)<=0.5;
    console.log(`width=${width} theme=${theme} group=${row.group} innerBottom=${Number.isFinite(row.innerBottom)?row.innerBottom.toFixed(2):'NaN'} checkedBottom=${Number.isFinite(row.checkedBottom)?row.checkedBottom.toFixed(2):'null'} diff=${Number.isFinite(diff)?diff.toFixed(2):'NaN'}`);
    if(!ok)failures.push(`width=${width} theme=${theme} group=${row.group} diff=${Number.isFinite(diff)?diff.toFixed(2):'NaN'}`);
   }
  }
 }
 socket.close();
 assert.equal(failures.length,0,failures.join('; '));
 child?.kill();process.exit(0);
})().catch(error=>{console.error(error);child?.kill();process.exit(1);});
