/* Geometry check for the Back of the Box Builds band and Load sheet on the set page (#1974).
   Prints one JSON line: {light: {<width>: ...}, dark: {<width>: ...}}. */
const assert=require('node:assert/strict');
const {launch}=require('../scripts/chrome_launch.cjs');
const [chrome,url,...widths]=process.argv.slice(2);
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
let child=null;
(async()=>{
 assert.ok(chrome&&url&&widths.length,'usage: node tests/toni_site_builds_geometry.cjs <chrome> <url> <width>...');
 const browser=await launch(chrome);child=browser.child;
 let target;
 for(let i=0;i<100&&!target;i++){target=(await (await fetch('http://127.0.0.1:'+browser.port+'/json/list')).json()).find(t=>t.type==='page');if(!target)await delay(50);}
 assert.ok(target,'no page target');
 const socket=new WebSocket(target.webSocketDebuggerUrl);
 await new Promise(resolve=>socket.addEventListener('open',resolve));
 let id=0;const pending=new Map();
 socket.addEventListener('message',event=>{const data=JSON.parse(event.data);if(pending.has(data.id)){const {resolve,reject}=pending.get(data.id);pending.delete(data.id);data.error?reject(data.error):resolve(data.result);}});
 const call=(method,params={})=>new Promise((resolve,reject)=>{const n=++id;pending.set(n,{resolve,reject});socket.send(JSON.stringify({id:n,method,params}));});
 const out={light:{},dark:{}};
 for(const theme of ['light','dark']){
  await call('Emulation.setEmulatedMedia',{features:[{name:'prefers-color-scheme',value:theme}]});
  for(const width of widths.map(Number)){
   assert.ok(Number.isFinite(width)&&width>0,'invalid width: '+width);
   await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});
   await call('Page.navigate',{url:'about:blank'});
   await call('Page.navigate',{url});
   let value=null,settled=false,foldOpened=false,detailsOpened=false,sheetOpened=false;
   for(let i=0;i<250&&!value;i++){
    await delay(40);
    let step=null;
    try{
     step=(await call('Runtime.evaluate',{returnByValue:true,expression:`(()=>{
      if(document.readyState!=='complete'||innerWidth!==${width})return {wait:true};
      if(!${settled})return {settle:true};
      const isVisible=el=>{
       if(!el||el.getClientRects().length===0)return false;
       for(let n=el;n&&n.nodeType===1;n=n.parentElement){
        if(n.hidden)return false;
        const cs=getComputedStyle(n);
        if(cs.display==='none'||cs.visibility==='hidden'||cs.visibility==='collapse')return false;
       }
       return true;
      };
      const text=el=>(el.textContent||'').trim().replace(/\\s+/g,' ');
      const describe=el=>{
       const tag=el.tagName.toLowerCase();
       const id=el.id?'#'+el.id:'';
       const cls=typeof el.className==='string'&&el.className.trim()?'.'+el.className.trim().split(/\\s+/).slice(0,2).join('.'):'';
       const label=(el.getAttribute&&el.getAttribute('aria-label'))||text(el);
       return tag+id+cls+(label?' "'+label.slice(0,40)+'"':'');
      };
      const band=document.querySelector('[data-bm-site]');
      if(!band)return {missingBand:true};
      if(!${foldOpened}){
       const foldBtn=document.querySelector('button.bw-fold-toggle[aria-controls="bw-box-other-models"]');
       const foldBody=document.getElementById('bw-box-other-models');
       if(foldBtn&&foldBody&&(foldBody.hidden||foldBtn.getAttribute('aria-expanded')==='false')){
        foldBtn.click();
        return {foldClicked:true};
       }
      }
      if(!isVisible(band))return {wait:true};
      const more=band.querySelector('details.bm-others-more');
      const summary=more?more.querySelector('summary'):null;
      if(!${detailsOpened}&&more&&!more.open&&summary){
       summary.click();
       return {detailsClicked:true};
      }
      const rows=[...band.querySelectorAll('[data-bm-build]')];
      if(!${sheetOpened}){
       const longRow=rows.find(r=>(r.dataset.name||'').length>=250&&!/\\s/.test(r.dataset.name||''));
       const loadBtn=(longRow&&longRow.querySelector('[data-bm-site-load]'))||band.querySelector('[data-bm-site-load]');
       if(!loadBtn)return {missingLoad:true};
       loadBtn.click();
       return {sheetClicked:true};
      }
      const sheet=document.getElementById('bw-site-load');
      if(!sheet||!sheet.open)return {wait:true};
      sheet.getAnimations().forEach(a=>a.finish());   // it slides in: measure where it ends
      const logoMeasure=root=>{
       const tile=root.querySelector('.bm-site-logo');
       const img=tile?tile.querySelector('img'):null;
       if(!tile||!img)return null;
       const r=img.getBoundingClientRect();
       return {
        tileBg:getComputedStyle(tile).backgroundColor,
        width:r.width,
        height:r.height,
        naturalWidth:img.naturalWidth,
        complete:img.complete,
       };
      };
      const bandRect=band.getBoundingClientRect();
      const escaped=[];
      for(const el of band.querySelectorAll('*')){
       if(!isVisible(el))continue;
       const r=el.getBoundingClientRect();
       if(r.width===0&&r.height===0)continue;
       if(r.left<bandRect.left-1||r.right>bandRect.right+1||r.top<bandRect.top-1||r.bottom>bandRect.bottom+1){
        escaped.push({element:describe(el),left:r.left,right:r.right,top:r.top,bottom:r.bottom,bandLeft:bandRect.left,bandRight:bandRect.right,bandTop:bandRect.top,bandBottom:bandRect.bottom});
       }
      }
      const overlaps=[];
      const loadRows=[];
      for(const row of rows){
       if(!isVisible(row))continue;
       const textBox=row.querySelector('.bm-site-text');
       const loadBtn=row.querySelector('[data-bm-site-load]');
       if(loadBtn&&isVisible(loadBtn)){
        const hasText=Boolean(textBox&&isVisible(textBox));
        const tr=hasText?textBox.getBoundingClientRect():null;
        const br=loadBtn.getBoundingClientRect();
        loadRows.push({
         row:(row.dataset.name||'').slice(0,40),
         hasText,
         textRight:tr?tr.right:null,
         textTop:tr?tr.top:null,
         textBottom:tr?tr.bottom:null,
         btnLeft:br.left,
         btnTop:br.top,
         btnBottom:br.bottom,
        });
       }
       const actBtns=[...row.querySelectorAll('.bm-site-acts button, .bm-site-acts a')].filter(isVisible);
       if(!textBox||!actBtns.length)continue;
       const walker=document.createTreeWalker(textBox,NodeFilter.SHOW_TEXT);
       let node;
       while((node=walker.nextNode())){
        if(!(node.nodeValue||'').trim())continue;
        const parent=node.parentElement;
        if(!parent||!isVisible(parent)||parent.closest('.bm-site-acts, form, button'))continue;
        const range=document.createRange();
        range.selectNodeContents(node);
        for(const tr of range.getClientRects()){
         if(tr.width<=0||tr.height<=0)continue;
         for(const btn of actBtns){
          const br=btn.getBoundingClientRect();
          const ox=Math.min(tr.right,br.right)-Math.max(tr.left,br.left);
          const oy=Math.min(tr.bottom,br.bottom)-Math.max(tr.top,br.top);
          if(ox>1&&oy>1){
           overlaps.push({row:(row.dataset.name||'').slice(0,40),text:node.nodeValue.trim().slice(0,40),button:describe(btn),ox,oy});
          }
         }
        }
       }
      }
      const bandTargets=[...band.querySelectorAll('button, a, summary')].filter(isVisible).map(el=>{
       const r=el.getBoundingClientRect();
       return {element:describe(el),tag:el.tagName.toLowerCase(),width:r.width,height:r.height};
      });
      const siteLinks=[...band.querySelectorAll('.bm-site-link')].filter(isVisible).map(el=>{
       const rects=[];
       const walker=document.createTreeWalker(el,NodeFilter.SHOW_TEXT);
       let node;
       while((node=walker.nextNode())){
        if(!(node.nodeValue||'').trim())continue;
        if(node.parentElement&&node.parentElement.closest('svg'))continue;
        const range=document.createRange();
        range.selectNodeContents(node);
        for(const cr of range.getClientRects()){
         if(cr.width>0&&cr.height>0)rects.push({top:cr.top,bottom:cr.bottom,left:cr.left,right:cr.right,width:cr.width,height:cr.height});
        }
       }
       return {element:describe(el),text:text(el),rects};
      });
      const sheetRect=sheet.getBoundingClientRect();
      const sheetCs=getComputedStyle(sheet);
      const sheetInnerRight=sheetRect.right-(parseFloat(sheetCs.borderRightWidth)||0)-(parseFloat(sheetCs.paddingRight)||0);
      const sheetEscaped=[];
      for(const el of sheet.querySelectorAll('*')){
       if(!isVisible(el))continue;
       const r=el.getBoundingClientRect();
       if(r.width===0&&r.height===0)continue;
       if(r.left<sheetRect.left-1||r.right>sheetRect.right+1){
        sheetEscaped.push({element:describe(el),left:r.left,right:r.right,sheetLeft:sheetRect.left,sheetRight:sheetRect.right});
       }
      }
      const measureInline=el=>{
       if(!el)return null;
       const r=el.getBoundingClientRect();
       const range=document.createRange();
       range.selectNodeContents(el);
       const rects=[...range.getClientRects()].filter(cr=>cr.width>0&&cr.height>0);
       const val=el.textContent||'';
       return {textLength:val.length,hasSpace:/\\s/.test(val),width:r.width,height:r.height,right:r.right,innerRight:sheetInnerRight,lineCount:rects.length};
      };
      const sheetTargets=[...sheet.querySelectorAll('button, a')].filter(isVisible).map(el=>{
       el.scrollIntoView({block:'nearest',inline:'nearest'});
       const r=el.getBoundingClientRect();
       const first=el.getClientRects()[0]||r;
       const cx=first.left+Math.min(first.width,20)/2;
       const cy=first.top+first.height/2;
       const hit=document.elementFromPoint(cx,cy);
       return {
        element:describe(el),
        tag:el.tagName.toLowerCase(),
        width:r.width,
        height:r.height,
        inViewport:r.left>=-1&&r.right<=innerWidth+1&&r.top>=-1&&r.bottom<=innerHeight+1,
        reachable:Boolean(hit&&(hit===el||el.contains(hit))),
       };
      });
      return {
       theme:'${theme}',
       scroll:document.documentElement.scrollWidth,
       innerWidth,
       innerHeight,
       hasBand:true,
       hasMore:Boolean(more),
       moreOpen:Boolean(more&&more.open),
       moreText:summary?text(summary):null,
       rowCount:rows.length,
       bandScrollWidth:band.scrollWidth,
       bandClientWidth:band.clientWidth,
       escaped,
       overlaps,
       loadRows,
       bandTargets,
       siteLinks,
       bandLogo:logoMeasure(band),
       sheet:{
        open:sheet.open,
        rect:{left:sheetRect.left,right:sheetRect.right,top:sheetRect.top,bottom:sheetRect.bottom},
        scrollWidth:sheet.scrollWidth,
        clientWidth:sheet.clientWidth,
        scrollHeight:sheet.scrollHeight,
        clientHeight:sheet.clientHeight,
        escaped:sheetEscaped,
        logo:logoMeasure(sheet),
        longName:measureInline(document.getElementById('bw-site-load-name')),
        longBuilder:measureInline(document.getElementById('bw-site-load-by')),
        targets:sheetTargets,
       },
      };
     })()`})).result.value;
    }catch{step=null;}
    if(!step||step.wait)continue;
    if(step.settle){settled=true;await delay(250);continue;}
    if(step.foldClicked){foldOpened=true;await delay(150);continue;}
    if(step.detailsClicked){detailsOpened=true;await delay(150);continue;}
    if(step.sheetClicked){sheetOpened=true;await delay(150);continue;}
    if(step.missingBand)assert.fail(`no [data-bm-site] band on ${url} at ${theme} ${width}px`);
    if(step.missingLoad)assert.fail(`no [data-bm-site-load] button on ${url} at ${theme} ${width}px`);
    value=step;
   }
   assert.ok(value,`the set page with site builds did not settle at ${theme} ${width}px`);
   out[theme][width]=value;
  }
 }
 process.stdout.write(JSON.stringify(out)+'\n');
 socket.close();child?.kill();process.exit(0);
})().catch(error=>{console.error(error);child?.kill();process.exit(1);});
