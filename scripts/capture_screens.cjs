/* Design audit captures: PNGs of app pages at the kit sizes, light and dark, for approval (design/screens/approval/README.md).

    node scripts/capture_screens.cjs CHROME JOBS.json

JOBS.json is {"headers": {...optional, e.g. Cookie}, "deterministic"?: true, "now"?: ISO time, "jobs": [{"url", "out", "width", "height"?, "theme": "light"|"dark",
"wait"?: CSS selector, "script"?: JS run before the capture (open a sheet, tick a box), "max"?: px, default 3000, "sheet_below"?: px,
"scale"?: device scale (default 2 below 600 px, else 1), "after"?: JS run after the final resize, "crop"?: selector or list of selectors and "crop_pad"?: px (the picture is cut to their union),
"picture_wait"?: ms to wait for visible pictures to finish loading (default 10000),
"no_tiles"?: true or a selector: fail the job when the page (or that subtree) shows a missing-picture tile or a picture that did not load,
"javascript"?: false renders the page with scripts switched off (the app's no-script fallback; every other job runs with them on),
measuring (#1773, #1776; scripts/axe_states.py, scripts/speed_measure.py):
"report"?: JS run at the very end, its returned value is written as JSON to "report_out" (required with it), "report_files"?: JS files evaluated in the page before the report,
"screenshot"?: false takes no picture and writes no PNG ("out" is still given and printed),
"throttle"?: {"cpu": slowdown rate, "latency": ms, "download": bytes/s, "upload": bytes/s}, applied before the navigation, which is then a cold load (no cache, no stored data of the origin),
"load_wait"?: ms to wait for the loaded page and `wait` (default 10000); a job with tap or throttle fails when the page is not ready by then, any other goes on,
"tap"?: selector (or selector list) whose first visible match is clicked with the mouse after the load, `script` and the visible pictures, "settle"?: ms to wait before the tap (default 1000)}]}.
A job with tap or report (and scripts on) has window.__bwVitals={lcp,lcpBeforeTap,inp,interactions}: LCP and INP in ms, null when there is none; lcpBeforeTap is the LCP just before the tap, before its target is scrolled into view. A tap that opens another page loses the values: the report reads the new page.
"deterministic" (the screenshot gate, scripts/screen_gate.py) starts every capture from an empty browser (no cache, no stored data, empty web storage), loads every declared font face, turns animations and transitions off, hides the caret, asks for reduced motion and, with "now",
fixes the page's clock (Date) at that instant. The theme is the system preference (the app's default mode). A page is captured whole with the viewport grown to its height (fixed
bars at its foot), clipped to its first `max` px; with a sheet open (`dialog[open]`) one viewport is captured, as the device shows it; so is a job below its `sheet_below` width. */
const fs=require('node:fs'),path=require('node:path'),{launch}=require('./chrome_launch.cjs'),{seedScriptFor}=require('./bw_scan_seed.cjs');
const [chrome,jobsFile]=process.argv.slice(2);
if(!chrome||!jobsFile){console.error('usage: node scripts/capture_screens.cjs CHROME JOBS.json');process.exit(2);}
const {headers={},jobs,deterministic=false,now=null}=JSON.parse(fs.readFileSync(jobsFile,'utf8'));
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const texts=new Map(),fileText=file=>{if(!texts.has(file))texts.set(file,fs.readFileSync(file,'utf8'));return texts.get(file);};   // report_files, read once per run
// LCP and INP of the page, kept in window.__bwVitals (jobs with tap or report). An interaction faster than the 16 ms threshold still has its first-input entry.
const VITALS=`(()=>{const v=window.__bwVitals={lcp:null,lcpBeforeTap:null,inp:null,interactions:0},ids=new Set();
 const watch=(options,seen)=>{try{new PerformanceObserver(list=>seen(list.getEntries())).observe({buffered:true,...options});}catch(e){}};
 const inputs=entries=>{for(const e of entries){if(!(e.interactionId>0)&&e.entryType!=='first-input')continue;if(e.interactionId>0)ids.add(e.interactionId);v.inp=Math.max(v.inp||0,e.duration);v.interactions=ids.size;}};
 watch({type:'largest-contentful-paint'},entries=>{v.lcp=entries[entries.length-1].startTime;});
 watch({type:'event',durationThreshold:16},inputs);watch({type:'first-input'},inputs);})()`;
let browser=null;
(async()=>{
 browser=await launch(chrome);   // starts Chrome, retries a failed start (scripts/chrome_launch.cjs)
 const {port}=browser;
 const targets=await (await fetch('http://127.0.0.1:'+port+'/json/list')).json();
 const socket=new WebSocket(targets.find(t=>t.type==='page').webSocketDebuggerUrl);
 await new Promise(resolve=>socket.addEventListener('open',resolve));
 let id=0;const pending=new Map();
 socket.addEventListener('message',event=>{const data=JSON.parse(event.data);if(pending.has(data.id)){const {resolve,reject}=pending.get(data.id);pending.delete(data.id);data.error?reject(new Error(JSON.stringify(data.error))):resolve(data.result);}});
 const call=(method,params={})=>new Promise((resolve,reject)=>{const n=++id;pending.set(n,{resolve,reject});socket.send(JSON.stringify({id:n,method,params}));});
 const evaluate=async expression=>{const r=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw new Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 await call('Page.enable');await call('Network.enable');
 if(Object.keys(headers).length)await call('Network.setExtraHTTPHeaders',{headers});
 if(deterministic){
  const fixed=now?Date.parse(now):null;
  const clock=fixed===null?'':'const T='+fixed+',R=Date;class D extends R{constructor(...a){a.length?super(...a):super(T);}static now(){return T;}}globalThis.Date=D;';
  await call('Page.addScriptToEvaluateOnNewDocument',{source:'(()=>{'+clock+
   "const style=()=>{const s=document.createElement('style');s.textContent='*,*::before,*::after{animation:none!important;transition:none!important;caret-color:transparent!important;scroll-behavior:auto!important}';(document.head||document.documentElement).appendChild(s);};"+
   "if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',style);else style();})()"});
 }
 if(deterministic)await call('Page.addScriptToEvaluateOnNewDocument',{source:"try{sessionStorage.clear();localStorage.clear();}catch(e){}"});   // every capture starts from empty web storage (#267)
 let throttled=false;
 for(const job of jobs){
  if(job.report&&!job.report_out)throw new Error('report without report_out: '+job.url+' ('+job.out+')');
  if(deterministic||job.throttle){   // and from an empty browser: no cache, no stored data of the origin, nothing a capture earlier in the session left (#267)
   await call('Page.navigate',{url:'about:blank'});
   await call('Network.clearBrowserCache');
   if(!job.url.startsWith('file:'))await call('Storage.clearDataForOrigin',{origin:new URL(job.url).origin,storageTypes:'all'});   // a file: page (a design frame, scripts/frame_check.py) has no origin to clear
  }
  const width=job.width,height=job.height||(width<600?844:width<1100?1024:900),max=job.max||3000;
  const scale=job.scale||(width<600?2:1);
  await call('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:scale,mobile:width<600});
  await call('Emulation.setEmulatedMedia',{features:[{name:'prefers-color-scheme',value:job.theme==='dark'?'dark':'light'},...(deterministic?[{name:'prefers-reduced-motion',value:'reduce'}]:[])]});
  await call('Emulation.setScriptExecutionDisabled',{value:job.javascript===false});   // set for every job, so a no-script capture never leaks into the next one of the session
  if(job.throttle||throttled){   // also run for the first job after a throttled one, which puts the session back to full speed
   const t=job.throttle||{};
   await call('Emulation.setCPUThrottlingRate',{rate:t.cpu||1});
   await call('Network.emulateNetworkConditions',{offline:false,latency:t.latency||0,downloadThroughput:t.download||-1,uploadThroughput:t.upload||-1});
   throttled=!!job.throttle;
  }
  const seed=job.javascript!==false?seedScriptFor(job):null;
  const seedId=seed?(await call('Page.addScriptToEvaluateOnNewDocument',{source:seed})).identifier:null;
  const vitals=(job.tap||job.report)&&job.javascript!==false?(await call('Page.addScriptToEvaluateOnNewDocument',{source:VITALS})).identifier:null;
  await call('Page.navigate',{url:job.url});
  const strict=!!(job.tap||job.press||job.throttle),loadWait=job.load_wait||10000;
  let ready=false;
  for(let i=0;i<Math.ceil(loadWait/50);i++){if(ready=await evaluate(`document.readyState==='complete'${strict?" && location.href!=='about:blank'":''}${job.wait?` && !!document.querySelector(${JSON.stringify(job.wait)})`:''}`))break;await delay(50);}
  if(strict&&!ready)throw new Error('page not ready after '+loadWait+' ms: '+job.url+' ('+job.out+')');
  await evaluate("document.fonts?Promise.all([...document.fonts].map(f=>f.load().catch(()=>null))).then(()=>document.fonts.ready).then(()=>true):true");   // every declared face loaded, not only those the first paint asked for
  if(deterministic)await evaluate("(()=>{const b=document.body;if(!b)return true;b.style.display='none';void b.offsetHeight;b.style.display='';void b.offsetHeight;return true;})()");   // lay the page out again with every font loaded: a form control laid out before its webfont arrived keeps the fallback's metrics, 1 px off from a warm session's (#267)
  if(job.script)await evaluate(`(async()=>{${job.script}})()`);
  await delay(250);
  // #1402: a picture that arrives after the screenshot is taken is a gap in it; wait for the visible pictures (at most job.picture_wait ms) before the capture (and before a tap).
  const limit=job.picture_wait||10000;
  // Polled from here, not by a timer in the page (a no-script job has none), and asked again each time so a picture added meanwhile counts.
  const pending="(()=>{const e=[...document.querySelectorAll('img[src]')].filter(i=>i.getClientRects().length>0&&i.getBoundingClientRect().top<innerHeight);e.forEach(i=>{i.loading='eager';});const bad=e.find(i=>!i.complete);return bad?bad.getAttribute('src'):null;})()";
  const pictures=async()=>{
   let slow=await evaluate(pending);
   for(const until=Date.now()+limit;slow!==null&&Date.now()<until;slow=await evaluate(pending))await delay(100);
   if(slow!==null)throw new Error('picture still loading after '+limit+' ms: '+slow+' in '+job.url+' ('+job.out+')');
  };
  if(job.tap){   // before the resize below, which would disturb the LCP
   await pictures();
   await delay(job.settle===undefined?1000:job.settle);
   await evaluate("(()=>{const v=window.__bwVitals;if(v)v.lcpBeforeTap=v.lcp;return true;})()");
   const spot=await evaluate(`(()=>{for(const e of document.querySelectorAll(${JSON.stringify(job.tap)})){
     const centre=()=>{const b=e.getBoundingClientRect();return {x:b.left+b.width/2,y:b.top+b.height/2,box:b.width>0&&b.height>0};};
     let c=centre();if(!c.box)continue;
     if(c.x<0||c.y<0||c.x>=innerWidth||c.y>=innerHeight){e.scrollIntoView({block:'center',behavior:'instant'});c=centre();}
     const top=document.elementFromPoint(c.x,c.y);if(top&&e.contains(top))return {x:c.x,y:c.y};}
    return null;})()`);
   if(!spot)throw new Error('tap: no visible match for '+job.tap+' in '+job.url+' ('+job.out+')');
   // Headless Chrome presents no frame when a click changes nothing, so INP would run to the next resize: keep one near-invisible pixel changing, as a screen presents every vsync.
   if(job.javascript!==false)await evaluate(`(()=>{const e=document.createElement('div');e.setAttribute('aria-hidden','true');
     e.style.cssText='all:initial;display:block;position:fixed;left:0;top:0;width:1px;height:1px;background:#888;opacity:.01;pointer-events:none;z-index:2147483647';
     document.documentElement.appendChild(e);let on=false,frame=0;
     const flip=()=>{on=!on;e.style.opacity=on?'.02':'.01';frame=requestAnimationFrame(flip);};flip();
     window.__bwStopPaint=()=>{cancelAnimationFrame(frame);e.remove();delete window.__bwStopPaint;};return true;})()`);
   await call('Input.dispatchMouseEvent',{type:'mouseMoved',x:spot.x,y:spot.y});
   for(const type of ['mousePressed','mouseReleased'])await call('Input.dispatchMouseEvent',{type,x:spot.x,y:spot.y,button:'left',clickCount:1});
   await delay(1000);   // the event timing entries arrive after the next paint
   if(job.javascript!==false)await evaluate("(()=>{if(window.__bwStopPaint)window.__bwStopPaint();return true;})()");   // gone already when the tap opened another page
  }
  // press: selectors. The first visible match of each is held down with a real pointer (a script's click() never sets :active), its look is read in
  // the next frame, and the pointer is let go beside it. No click reaches the page. The results are in window.__bwPressed, for `report`.
  if(job.press){
   // Let go beside the control, the browser still sends a click to what both places share (the page): it is swallowed too.
   await evaluate("window.__bwPressed=[];for(const type of ['dragstart','click'])addEventListener(type,e=>{e.preventDefault();e.stopImmediatePropagation();},true);true");
   for(const selector of job.press){
    const spot=await evaluate(`(()=>{for(const e of document.querySelectorAll(${JSON.stringify(selector)})){
      e.scrollIntoView({block:'center',inline:'center',behavior:'instant'});const b=e.getBoundingClientRect(),x=b.left+b.width/2,y=b.top+b.height/2,top=document.elementFromPoint(x,y);
      if(!b.width||!top||!e.contains(top))continue;
      const look=()=>({background:getComputedStyle(e).backgroundColor,color:getComputedStyle(e).color,inner:[...e.querySelectorAll('*')].filter(n=>[...n.childNodes].some(c=>c.nodeType===3&&c.textContent.trim())&&n.checkVisibility()).map(n=>({name:n.className+'|'+n.textContent.trim().slice(0,30),color:getComputedStyle(n).color}))});
      const seen={selector:${JSON.stringify(selector)},before:look()};window.__bwPressed.push(seen);
      addEventListener('pointerdown',event=>requestAnimationFrame(()=>{seen.pressed=look();seen.ms=performance.now()-event.timeStamp;}),{once:true,capture:true});
      return {x,y};}return null;})()`);
    if(!spot)throw new Error('press: no visible match for '+selector+' in '+job.url);
    await call('Input.dispatchMouseEvent',{type:'mouseMoved',x:spot.x,y:spot.y});
    await call('Input.dispatchMouseEvent',{type:'mousePressed',x:spot.x,y:spot.y,button:'left',clickCount:1});
    for(let i=0;i<50&&!await evaluate("!!window.__bwPressed.at(-1).pressed");i++)await delay(20);
    if(!await evaluate("!!window.__bwPressed.at(-1).pressed"))throw new Error('press: no reading of '+selector+' in '+job.url+'');
    await call('Input.dispatchMouseEvent',{type:'mouseMoved',x:1,y:1,button:'left',buttons:1});
    await call('Input.dispatchMouseEvent',{type:'mouseReleased',x:1,y:1,button:'left',clickCount:1});
   }
  }
  // An open sheet is shown as the device sees it (one viewport); a page is shown whole, with the viewport grown to its height so the
  // fixed bars (phone tab bar, save bar) sit at its foot rather than across the middle of the capture.
  const sheet=(job.sheet_below&&width<job.sheet_below)||await evaluate("!!document.querySelector('dialog[open]')");   // sheet_below: a sheet that is not a dialog (a fixed panel) is still one viewport on a phone
  let shotHeight=height;
  if(!sheet){
   const full=await evaluate('Math.max(document.documentElement.scrollHeight,document.body.scrollHeight)');
   shotHeight=Math.min(Math.max(full,height),max);
   await call('Emulation.setDeviceMetricsOverride',{width,height:shotHeight,deviceScaleFactor:scale,mobile:width<600});
   await delay(250);
  }
  if(job.after){await evaluate(`(async()=>{${job.after}})()`);await delay(250);}   // after: JS run once the viewport has its final size (the call-out overlays, which are placed from the boxes as they now are)
  await pictures();
  // no_tiles: the capture fails when the page (or the selector's subtree) shows the app's missing-picture tile (.bc-no-image, .bw-no-image, .bi-noimg, a .check-picture, .bw-picture or .bc-picture without an img: the lists build the tile in script; a tile holding only the item's number, or any leaf reading "No image") or a picture that
  // did not load (#332: no capture shows a placeholder). It runs with the viewport at its final size: lazy pictures are made eager and given up to 5 s to finish, and one still loading then counts as missing.
  if(job.no_tiles){const scope=typeof job.no_tiles==='string'?job.no_tiles:'body';
    const bad=await evaluate(`(async()=>{window.scrollTo(0,0);const roots=[...document.querySelectorAll(${JSON.stringify(scope)})];
      const shown=e=>e.getClientRects().length>0;
      const onscreen=e=>{const b=e.getBoundingClientRect();if(!b.width||!b.height||b.bottom<=0||b.top>=innerHeight)return false;const t=document.elementFromPoint(Math.min(Math.max(b.left+b.width/2,0),innerWidth-1),Math.min(Math.max(b.top+b.height/2,0),innerHeight-1));return !!t&&e.contains(t);};
      const imgs=roots.flatMap(r=>[...r.querySelectorAll('img[src]')]);imgs.forEach(i=>{i.loading='eager';});
      const until=performance.now()+5000;while(imgs.some(i=>shown(i)&&!i.complete)&&performance.now()<until)await new Promise(r=>setTimeout(r,100));
      return roots.flatMap(r=>[...r.querySelectorAll('.bc-no-image,.bw-no-image,.bc-picture:not(:has(img)),img'),...[...r.querySelectorAll('span.mono:only-child')].map(e=>e.parentElement).filter(p=>/tile|pic|thumb|image/.test(p.className)&&!p.querySelector('img,svg')&&onscreen(p)),...[...r.querySelectorAll('.bi-noimg,.check-picture:not(:has(img)),.bw-picture:not(:has(img)),span,div')].filter(e=>(e.matches('.bi-noimg,.check-picture:not(:has(img)),.bw-picture:not(:has(img))')||(!e.children.length&&e.textContent.trim()==='No image'))&&onscreen(e))].filter(e=>shown(e)&&(e.tagName!=='IMG'||(e.getAttribute('src')&&(!e.complete||!e.naturalWidth)))).map(e=>e.className||e.getAttribute('src')||e.tagName));})()`);
    if(bad.length)throw new Error('no_tiles: '+bad.length+' missing picture(s) in '+job.url+' ('+job.out+'): '+[...new Set(bad)].slice(0,5).join(', '));}
  let clip={x:0,y:0,width,height:shotHeight,scale:1};
  if(job.crop){   // crop: a selector or a list of them (the union of their boxes, plus `crop_pad` px), clipped to the page; the file is `scale` times the CSS size
   const pad=job.crop_pad===undefined?16:job.crop_pad;
   const box=await evaluate(`(()=>{const boxes=[].concat(${JSON.stringify(job.crop)}).flatMap(s=>[...document.querySelectorAll(s)]).map(e=>e.getBoundingClientRect());if(!boxes.length)throw new Error('crop matches nothing: '+${JSON.stringify(JSON.stringify(job.crop))});return {x:Math.min(...boxes.map(b=>b.left))+scrollX,y:Math.min(...boxes.map(b=>b.top))+scrollY,r:Math.max(...boxes.map(b=>b.right))+scrollX,b:Math.max(...boxes.map(b=>b.bottom))+scrollY};})()`);
   const x=Math.max(0,box.x-pad),y=Math.max(0,box.y-pad);
   clip={x,y,width:Math.min(width,box.r+pad)-x,height:Math.min(shotHeight,box.b+pad)-y,scale:1};
  }
  if(job.screenshot!==false){
   const shot=await call('Page.captureScreenshot',{format:'png',clip});
   fs.mkdirSync(path.dirname(job.out),{recursive:true});
   fs.writeFileSync(job.out,Buffer.from(shot.data,'base64'));
  }
  if(job.report){   // last, so it sees the page in its final state
   for(const file of job.report_files||[])await evaluate(fileText(file)+'\n;true');
   const value=await evaluate(`(async()=>{${job.report}})()`);
   fs.mkdirSync(path.dirname(job.report_out),{recursive:true});
   fs.writeFileSync(job.report_out,JSON.stringify(value===undefined?null:value));
  }
  if(vitals!==null)await call('Page.removeScriptToEvaluateOnNewDocument',{identifier:vitals});
  if(seedId!==null)await call('Page.removeScriptToEvaluateOnNewDocument',{identifier:seedId});
  console.log(job.out);
 }
 socket.close();await browser.stop();
})().catch(async error=>{console.error(error.message||error);if(browser)await browser.stop();process.exit(1);});
