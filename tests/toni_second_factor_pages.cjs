/* #2039: the second factor pages in a real Chrome.

    node tests/toni_second_factor_pages.cjs CHROME BASE_URL JOBS_JSON

A job is {steps, javascript, init}; it starts without cookies. Prints one JSON line: for each job, what its steps measured, by name. */
const {launch}=require('../scripts/chrome_launch.cjs');
const [chrome,base,jobsText]=process.argv.slice(2);
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const WIDTHS=[390,1440],SCHEMES=['light','dark'];

/* Runs in the page. */
function measurePage(){
 for(const animation of document.getAnimations()){try{animation.finish();}catch{}}
 const canvas=document.createElement('canvas');canvas.width=canvas.height=1;
 const context=canvas.getContext('2d',{willReadFrequently:true});
 const rgba=color=>{context.clearRect(0,0,1,1);context.fillStyle=color;context.fillRect(0,0,1,1);const d=context.getImageData(0,0,1,1).data;return [d[0],d[1],d[2],d[3]/255];};
 const over=(top,bottom)=>[0,1,2].map(i=>top[i]*top[3]+bottom[i]*(1-top[3])).concat(1);
 const background=element=>{
  const layers=[];
  for(let node=element;node;node=node.parentElement){
   const color=rgba(getComputedStyle(node).backgroundColor);
   if(color[3]>0)layers.push(color);
   if(color[3]>=1)break;
  }
  return layers.reduceRight((below,layer)=>over(layer,below),[255,255,255,1]);
 };
 const luminance=color=>{
  const [r,g,b]=color.slice(0,3).map(v=>{const c=v/255;return c<=0.04045?c/12.92:Math.pow((c+0.055)/1.055,2.4);});
  return 0.2126*r+0.7152*g+0.0722*b;
 };
 const ratio=(a,b)=>{const [high,low]=[luminance(a),luminance(b)].sort((x,y)=>y-x);return (high+0.05)/(low+0.05);};
 const visible=element=>{const r=element.getBoundingClientRect();return element.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})&&r.width>1&&r.height>1;};
 const words=element=>element.textContent.replace(/\s+/g,' ').trim();
 const roots=[...document.querySelectorAll('.bw-signin')];
 const inside=selector=>roots.flatMap(root=>[...(root.matches(selector)?[root]:[]),...root.querySelectorAll(selector)]);
 const targets=inside('a, button, input:not([type=hidden])').filter(visible).map(element=>{
  const r=element.getBoundingClientRect();
  return {name:element.tagName==='INPUT'?element.name:words(element),width:r.width,height:r.height};
 });
 const texts=inside('*').filter(element=>!(element instanceof SVGElement)&&visible(element)&&[...element.childNodes].some(n=>n.nodeType===3&&n.textContent.trim())).map(element=>{
  const behind=background(element);
  return {text:words(element).slice(0,60),contrast:ratio(over(rgba(getComputedStyle(element).color),behind),behind)};
 });
 const panel=document.querySelector('.bw-signin.panel, .bw-signin .panel');
 const box=document.querySelector('.bw-signin-qr'),path=box&&box.querySelector('path');
 const heading=document.querySelector('.bw-signin h1');
 return {h1:heading?words(heading):null,scrollWidth:document.documentElement.scrollWidth,innerWidth,targets,texts,
  panel:panel?background(panel).slice(0,3).map(Math.round).join(','):null,
  qr:path?{fill:luminance(rgba(getComputedStyle(path).fill)),background:luminance(background(box))}:null};
}

let browser=null,socket=null;
(async()=>{
 const jobs=JSON.parse(jobsText);
 browser=await launch(chrome);
 let target;
 for(let i=0;i<100&&!target;i++){target=(await (await fetch('http://127.0.0.1:'+browser.port+'/json/list')).json()).find(t=>t.type==='page');if(!target)await delay(50);}
 if(!target)throw new Error('no page target');
 socket=new WebSocket(target.webSocketDebuggerUrl);
 await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve);socket.addEventListener('error',()=>reject(new Error('no DevTools connection')));});
 let id=0;const pending=new Map();
 socket.addEventListener('message',event=>{const data=JSON.parse(event.data);const waiting=pending.get(data.id);if(!waiting)return;pending.delete(data.id);clearTimeout(waiting.timer);data.error?waiting.reject(new Error(waiting.method+': '+data.error.message)):waiting.resolve(data.result);});
 const call=(method,params={})=>new Promise((resolve,reject)=>{const n=++id;const timer=setTimeout(()=>{pending.delete(n);reject(new Error(method+': no answer'));},30000);pending.set(n,{resolve,reject,timer,method});socket.send(JSON.stringify({id:n,method,params}));});
 const evaluate=async expression=>{
  const out=await call('Runtime.evaluate',{returnByValue:true,expression});
  if(out.exceptionDetails)throw new Error('in the page: '+(out.exceptionDetails.exception?.description||out.exceptionDetails.text));
  return out.result.value;
 };
 const until=async(expression,what)=>{
  const end=Date.now()+30000;let last=null;
  while(Date.now()<end){
   try{if(await evaluate(expression))return;}catch(error){last=error;}   // the page is changing
   await delay(40);
  }
  throw new Error('timed out waiting for '+what+(last?': '+last.message:''));
 };
 const loaded=what=>until(`!window.__bwOld&&document.readyState==='complete'&&location.protocol.startsWith('http')`,what);
 const view=async(width,scheme)=>{
  await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});
  await call('Emulation.setEmulatedMedia',{features:[{name:'prefers-color-scheme',value:scheme}]});
  await until(`innerWidth===${width}&&matchMedia('(prefers-color-scheme: ${scheme})').matches`,'the viewport '+width+' '+scheme);
 };
 const find=step=>`[...document.querySelectorAll(${JSON.stringify(step.selector)})].find(e=>${step.text?`e.textContent.trim()===${JSON.stringify(step.text)}`:'true'})`;
 const pointer=async step=>{
  const point=await evaluate(`(()=>{const e=${find(step)};if(!e)return null;e.scrollIntoView({block:'center',inline:'center'});
   const r=e.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2,hit=document.elementFromPoint(x,y);
   return {x,y,free:Boolean(hit)&&e.contains(hit)};})()`);
  if(!point)throw new Error('nothing to click: '+step.selector+' '+(step.text||''));
  if(!point.free)throw new Error('covered, cannot click: '+step.selector+' '+(step.text||''));
  for(const type of ['mousePressed','mouseReleased'])await call('Input.dispatchMouseEvent',{type,x:point.x,y:point.y,button:'left',clickCount:1});
 };

 await call('Page.enable');
 await call('Network.enable');
 await call('Network.setExtraHTTPHeaders',{headers:{'Accept-Language':'en'}});
 const results=[];
 for(const job of jobs){
  const measured={};
  await call('Network.clearBrowserCookies');
  await call('Emulation.setScriptExecutionDisabled',{value:job.javascript===false});
  const added=job.init?(await call('Page.addScriptToEvaluateOnNewDocument',{source:job.init})).identifier:null;
  await view(1440,'light');
  for(const step of job.steps){
   if(step.do==='goto'){
    await evaluate('window.__bwOld=true');
    const out=await call('Page.navigate',{url:base+step.path});
    if(out.errorText)throw new Error('cannot open '+step.path+': '+out.errorText);
    await loaded(step.path);
   }else if(step.do==='fill'){
    if(!await evaluate(`(()=>{const e=${find(step)};if(!e)return false;e.focus();e.select();return true;})()`))throw new Error('no field '+step.selector);
    await call('Input.insertText',{text:step.value});
   }else if(step.do==='click'){
    await evaluate('window.__bwOld=true');
    await pointer(step);
    await loaded('the page after '+step.selector);
   }else if(step.do==='press'){
    await pointer(step);
    await until(step.until,'the effect of '+step.selector);
   }else if(step.do==='wait'){
    await until(step.until,step.until);
   }else if(step.do==='eval'){
    measured[step.name]=await evaluate(step.expression);
   }else if(step.do==='measure'){
    const all=[];
    for(const width of WIDTHS)for(const scheme of SCHEMES){
     await view(width,scheme);
     all.push({width,scheme,...await evaluate(`(${measurePage})()`)});
    }
    measured[step.name]=all;
    await view(1440,'light');
   }else throw new Error('unknown step '+step.do);
  }
  if(added)await call('Page.removeScriptToEvaluateOnNewDocument',{identifier:added});
  results.push(measured);
 }
 process.stdout.write(JSON.stringify(results)+'\n');
})().catch(error=>{console.error('second factor pages: '+(error.stack||error));process.exitCode=1;}).finally(async()=>{socket?.close();await browser?.stop();});
