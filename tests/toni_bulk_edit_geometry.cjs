/* #1957: measure the collection list selection bar and Edit sheet at the given widths, or run one save + undo flow, in real Chromium.
   Prints one JSON line:
     measure <base> -> per page (/collection/sets, /collection/P, /collection/M) the field keys and, for sets and P, measurements at 375, 390 and 1440.
     flow <base>    -> {chosenValue, preview, resultText, undoText} from one Sets round-trip at 1440. */
const assert=require('node:assert/strict');
const {launch}=require('../scripts/chrome_launch.cjs');
const [chrome,mode,base]=process.argv.slice(2);
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
let child=null;

const HELPERS=`
const isVisible=el=>{
 if(!el||el.getClientRects().length===0)return false;
 for(let n=el;n&&n.nodeType===1;n=n.parentElement){
  if(n.hidden)return false;
  const cs=getComputedStyle(n);
  if(cs.display==='none'||cs.visibility==='hidden'||cs.visibility==='collapse')return false;
 }
 return true;
};
const rect=el=>{const r=el.getBoundingClientRect();return {left:r.left,top:r.top,right:r.right,bottom:r.bottom,width:r.width,height:r.height};};
const text=el=>(el.textContent||'').trim().replace(/\\s+/g,' ');
const listReady=()=>{
 const list=document.querySelector('[data-bc-list]');
 return list&&!list.hasAttribute('data-bc-pending')?list:null;
};
`;

(async()=>{
 assert.ok(chrome&&(mode==='measure'||mode==='flow')&&base,'usage: node tests/toni_bulk_edit_geometry.cjs <chrome> <measure|flow> <base>');
 const browser=await launch(chrome);child=browser.child;
 let target;
 for(let i=0;i<100&&!target;i++){target=(await (await fetch('http://127.0.0.1:'+browser.port+'/json/list')).json()).find(t=>t.type==='page');if(!target)await delay(50);}
 assert.ok(target,'no page target');
 const socket=new WebSocket(target.webSocketDebuggerUrl);
 await new Promise(resolve=>socket.addEventListener('open',resolve));
 let id=0;const pending=new Map();
 socket.addEventListener('message',event=>{const data=JSON.parse(event.data);if(pending.has(data.id)){const {resolve,reject}=pending.get(data.id);pending.delete(data.id);data.error?reject(data.error):resolve(data.result);}});
 const call=(method,params={})=>new Promise((resolve,reject)=>{const n=++id;pending.set(n,{resolve,reject});socket.send(JSON.stringify({id:n,method,params}));});

 const evalVal=async(expression,label='eval',awaitPromise=false)=>{
  const res=await call('Runtime.evaluate',{returnByValue:true,awaitPromise,expression});
  if(res.exceptionDetails){
   const msg=res.exceptionDetails.exception?.description||res.exceptionDetails.text;
   throw new Error(label+': '+msg);
  }
  return res.result?.value;
 };
 const waitFrames=()=>evalVal('new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))','frames',true);
 const waitFor=async(expression,{tries=250,stepMs=40,label='condition'}={})=>{
  for(let i=0;i<tries;i++){
   await delay(stepMs);
   let value=null;
   try{value=await evalVal(expression,label);}
   catch(error){
    if(String(error?.message||'').startsWith(label+': '))throw error;
    value=null;
   }
   if(value!==null&&value!==undefined)return value;
  }
  throw new Error('timed out waiting for '+label);
 };
 const loadPage=async(path,width,{needRows=true}={})=>{
  await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});
  await call('Page.navigate',{url:'about:blank'});
  await call('Page.navigate',{url:base+path});
  await waitFor(`(()=>{${HELPERS}
   if(document.readyState!=='complete'||innerWidth!==${width})return null;
   const list=listReady();
   if(!list)return null;
   if(!document.querySelector('#bc-bulk-edit'))return null;
   if(${needRows}){
    const rows=[...list.querySelectorAll('[data-bc-row]')].filter(isVisible);
    if(rows.length<2)return null;
   }
   return true;
  })()`,{label:path+' @ '+width+' load'});
 };
 const selectTwoRows=async(label)=>{
  await evalVal(`(()=>{${HELPERS}
   const toggle=document.querySelector('[data-bc-select][role=switch]');
   if(!toggle)throw new Error('no [data-bc-select][role=switch]');
   toggle.click();
   return true;
  })()`,label+' toggle select');
  await waitFor(`(()=>{${HELPERS}
   const list=listReady();if(!list)return null;
   const bar=list.querySelector('[data-bc-selection-bar]');
   if(!bar||bar.hidden||!isVisible(bar))return null;
   const rows=[...list.querySelectorAll('[data-bc-row]')].filter(isVisible);
   const boxes=rows.map(r=>r.querySelector('[data-bc-selected]')).filter(Boolean);
   return boxes.length>=2?true:null;
  })()`,{label:label+' bar open'});
  await evalVal(`(()=>{${HELPERS}
   const list=listReady();
   const rows=[...list.querySelectorAll('[data-bc-row]')].filter(isVisible);
   const boxes=rows.map(r=>r.querySelector('[data-bc-selected]')).filter(Boolean);
   boxes[0].click();
   boxes[1].click();
   return true;
  })()`,label+' tick two rows');
  await waitFor(`(()=>{${HELPERS}
   const list=listReady();if(!list)return null;
   const bar=list.querySelector('[data-bc-selection-bar]');
   const edit=bar&&bar.querySelector('[data-bc-edit-open]');
   if(!bar||bar.hidden||!isVisible(bar)||!edit||edit.disabled)return null;
   const rows=[...list.querySelectorAll('[data-bc-row]')].filter(isVisible);
   const boxes=rows.map(r=>r.querySelector('[data-bc-selected]')).filter(Boolean);
   return boxes.length>=2&&boxes[0].checked&&boxes[1].checked?true:null;
  })()`,{label:label+' two rows selected'});
  await waitFrames();
 };
 const openEditSheet=async(label)=>{
  await evalVal(`(()=>{
   const edit=document.querySelector('[data-bc-selection-bar] [data-bc-edit-open]');
   if(!edit)throw new Error('no [data-bc-edit-open]');
   edit.click();
   return true;
  })()`,label+' open Edit');
  await waitFor(`(()=>{${HELPERS}
   const sheet=document.querySelector('#bc-bulk-edit');
   return sheet&&sheet.open&&isVisible(sheet)?true:null;
  })()`,{label:label+' sheet open'});
  let prev=null;
  for(let i=0;i<20;i++){
   await delay(40);
   const cur=await evalVal(`(()=>{${HELPERS}
    const r=rect(document.querySelector('#bc-bulk-edit'));
    return [r.left,r.top,r.right,r.bottom,r.width,r.height].map(v=>Math.round(v*2)/2).join(',');
   })()`,label+' sheet rect');
   if(cur===prev)break;
   prev=cur;
  }
 };

 if(mode==='measure'){
  const out={};
  const widths=[375,390,1440];
  for(const path of ['/collection/sets','/collection/P']){
   const pageOut={};
   for(const width of widths){
    const label=path+' @ '+width;
    await loadPage(path,width,{needRows:true});
    const fields=await evalVal(`[...document.querySelectorAll('#bc-bulk-edit [data-bc-bulk-field]')].map(el=>el.dataset.bcBulkField)`,label+' fields');
    if(!pageOut.fields)pageOut.fields=fields;
    await selectTwoRows(label);
    const barOpen=await evalVal(`(()=>{${HELPERS}
     const list=listReady();
     const bar=list.querySelector('[data-bc-selection-bar]');
     const buttons=[...bar.querySelectorAll('button')].filter(isVisible).map(b=>({
      text:text(b),
      inActions:!!b.closest('.bc-bulk-actions'),
      rect:rect(b),
     }));
     return {
      innerWidth,
      innerHeight,
      scrollWidth:document.documentElement.scrollWidth,
      listRect:rect(list),
      barRect:rect(bar),
      buttons,
     };
    })()`,label+' bar measure');

    await evalVal(`(()=>{
     window.scrollTo({top:document.documentElement.scrollHeight,behavior:'instant'});
     return true;
    })()`,label+' scroll bottom');
    await delay(100);
    await waitFrames();
    const bottom=await evalVal(`(()=>{${HELPERS}
     const list=listReady();
     const bar=list.querySelector('[data-bc-selection-bar]');
     const rows=[...list.querySelectorAll('[data-bc-row]')].filter(isVisible);
     let lastRow=null;
     for(const row of rows){
      const r=rect(row);
      if(!lastRow||r.bottom>lastRow.bottom)lastRow=r;
     }
     const navEl=[...document.querySelectorAll('nav,[role="navigation"]')].find(el=>{
      if(!isVisible(el)||el.closest('dialog')||el===bar||bar.contains(el)||el.contains(bar))return false;
      const cs=getComputedStyle(el);
      if(cs.position!=='fixed'&&cs.position!=='sticky')return false;
      const r=el.getBoundingClientRect();
      return r.height>0&&r.height<150&&r.bottom>=innerHeight-2&&r.top>innerHeight/2;
     })||null;
     return {
      barRect:rect(bar),
      lastRowRect:lastRow,
      bottomNav:navEl?{label:navEl.getAttribute('aria-label')||navEl.className||navEl.tagName,rect:rect(navEl)}:null,
      innerHeight,
     };
    })()`,label+' bottom measure');

    await openEditSheet(label);
    const sheet=await evalVal(`(()=>{${HELPERS}
     const dialog=document.querySelector('#bc-bulk-edit');
     for(const sw of dialog.querySelectorAll('[data-bc-bulk-on]')){
      if(!sw.checked)sw.click();
     }
     const tagPick=dialog.querySelector('[data-bc-bulk-field="tags"] [data-bc-bulk-pick]');
     let tagOptions=0;
     let chosenTag=null;
     if(tagPick){
      const opts=[...tagPick.options].filter(o=>o.dataset.placeholder===undefined&&!o.disabled&&o.value!=='');
      tagOptions=opts.length;
      if(opts.length){
       tagPick.selectedIndex=opts[0].index;
       chosenTag=opts[0].textContent;
       tagPick.dispatchEvent(new Event('change',{bubbles:true}));
      }
     }
     return {tagOptions,chosenTag};
    })()`,label+' open switches and tag');
    await delay(100);
    await waitFrames();
    const sheetMeasure=await evalVal(`(()=>{${HELPERS}
     const dialog=document.querySelector('#bc-bulk-edit');
     const specs=[
      ['button','button'],
      ['select','select'],
      ['switch label','label.bc-sw'],
      ['segment label','.bc-segments label'],
     ];
     const targets=[];
     for(const [kind,sel] of specs){
      for(const el of dialog.querySelectorAll(sel)){
       if(!isVisible(el))continue;
       targets.push({
        kind,
        label:(el.getAttribute('aria-label')||text(el)||kind).slice(0,60),
        isChip:el.classList.contains('bc-bulk-chip'),
        rect:rect(el),
       });
      }
     }
     const chips=[...dialog.querySelectorAll('.bc-bulk-chip')].filter(isVisible).length;
     return {
      innerWidth,
      innerHeight,
      pageScrollWidth:document.documentElement.scrollWidth,
      dialogRect:rect(dialog),
      dialogScrollWidth:dialog.scrollWidth,
      dialogClientWidth:dialog.clientWidth,
      targets,
      chipCount:chips,
     };
    })()`,label+' sheet measure');

    let conditionPreview=null;
    if(path==='/collection/sets'){
     await evalVal(`(()=>{
      const field=document.querySelector('#bc-bulk-edit [data-bc-bulk-field="condition"]');
      const on=field.querySelector('[data-bc-bulk-on]');
      if(!on.checked)on.click();
      const sel=field.querySelector('[data-bc-bulk-value]');
      const idx=[...sel.options].findIndex(o=>o.dataset.placeholder===undefined&&o.value==='used');
      if(idx<0)throw new Error('no Used option in Condition select');
      sel.selectedIndex=idx;
      sel.dispatchEvent(new Event('change',{bubbles:true}));
      return true;
     })()`,label+' pick Used');
     conditionPreview=await waitFor(`(()=>{
      const field=document.querySelector('#bc-bulk-edit [data-bc-bulk-field="condition"]');
      const line=field&&field.querySelector('[data-bc-bulk-preview]');
      const value=line?line.textContent.trim():'';
      if(value)return value;
      const err=document.querySelector('#bc-bulk-edit [data-bc-bulk-error]');
      if(err&&!err.hidden&&err.textContent.trim())throw new Error('preview error: '+err.textContent.trim());
      return null;
     })()`,{label:label+' condition preview'});
    }

    pageOut[width]={
     bar:barOpen,
     bottom,
     sheet:{...sheetMeasure,tagOptions:sheet.tagOptions,chosenTag:sheet.chosenTag},
     conditionPreview,
    };
   }
   out[path]=pageOut;
  }

  await loadPage('/collection/M',1440,{needRows:false});
  const mFields=await evalVal(`[...document.querySelectorAll('#bc-bulk-edit [data-bc-bulk-field]')].map(el=>el.dataset.bcBulkField)`,'/collection/M fields');
  out['/collection/M']={fields:mFields};
  process.stdout.write(JSON.stringify(out)+'\n');
 }else{
  const path='/collection/sets',label='flow @ 1440';
  await loadPage(path,1440,{needRows:true});
  await selectTwoRows(label);
  await openEditSheet(label);
  const options=await evalVal(`(()=>{
   const field=document.querySelector('#bc-bulk-edit [data-bc-bulk-field="condition"]');
   const on=field.querySelector('[data-bc-bulk-on]');
   if(!on.checked)on.click();
   const sel=field.querySelector('[data-bc-bulk-value]');
   const nonClear=[...sel.options].filter(o=>o.dataset.placeholder===undefined&&o.dataset.clear===undefined);
   const clear=[...sel.options].filter(o=>o.dataset.placeholder===undefined&&o.dataset.clear!==undefined);
   return [...nonClear,...clear].map(o=>({index:o.index,value:o.value,text:o.textContent.trim()}));
  })()`,label+' condition options');

  let chosenValue=null,preview=null;
  for(const option of options){
   await evalVal(`(()=>{
    const sel=document.querySelector('#bc-bulk-edit [data-bc-bulk-field="condition"] [data-bc-bulk-value]');
    sel.selectedIndex=${option.index};
    sel.dispatchEvent(new Event('change',{bubbles:true}));
    return true;
   })()`,label+' choose '+option.text);
   const line=await waitFor(`(()=>{
    const field=document.querySelector('#bc-bulk-edit [data-bc-bulk-field="condition"]');
    const previewEl=field&&field.querySelector('[data-bc-bulk-preview]');
    const value=previewEl?previewEl.textContent.trim():'';
    if(value)return value;
    const err=document.querySelector('#bc-bulk-edit [data-bc-bulk-error]');
    if(err&&!err.hidden&&err.textContent.trim())throw new Error('preview error: '+err.textContent.trim());
    return null;
   })()`,{label:label+' preview for '+option.text});
   if(/^Changes\s+[1-9]\d*/.test(line)){
    chosenValue=option.value;
    preview=line;
    break;
   }
  }
  assert.ok(preview,'no Condition value changes at least one copy (options tried: '+JSON.stringify(options)+')');

  await waitFor(`(()=>{
   const save=document.querySelector('#bc-bulk-edit [data-bc-bulk-save]');
   return save&&!save.disabled?true:null;
  })()`,{label:label+' save enabled'});

  await evalVal(`(()=>{
   window.__bwBeforeReload=true;
   document.querySelector('#bc-bulk-edit [data-bc-bulk-save]').click();
   return true;
  })()`,label+' click save');

  const afterSave=await waitFor(`(()=>{${HELPERS}
   if(window.__bwBeforeReload){
    const err=document.querySelector('#bc-bulk-edit [data-bc-bulk-error]');
    if(err&&!err.hidden&&err.textContent.trim())return {error:err.textContent.trim()};
    return null;
   }
   if(document.readyState!=='complete')return null;
   const list=listReady();if(!list)return null;
   const note=document.querySelector('[data-bc-note]');
   const msg=note&&note.querySelector('[data-bc-message]');
   const value=msg?msg.textContent.trim():'';
   if(!value)return null;
   const undo=note.querySelector('[data-bc-undo]');
   return {text:value,undoPresent:!!undo&&!undo.hidden};
  })()`,{label:label+' reload after save'});
  assert.ok(!afterSave.error,'Save failed: '+afterSave.error);
  assert.ok(afterSave.undoPresent,'Undo button is missing or hidden after save: '+afterSave.text);

  await evalVal(`(()=>{
   window.__bwBeforeReload=true;
   document.querySelector('[data-bc-note] [data-bc-undo]').click();
   return true;
  })()`,label+' click undo');

  const afterUndo=await waitFor(`(()=>{${HELPERS}
   if(window.__bwBeforeReload)return null;
   if(document.readyState!=='complete')return null;
   const list=listReady();if(!list)return null;
   const note=document.querySelector('[data-bc-note]');
   const msg=note&&note.querySelector('[data-bc-message]');
   const value=msg?msg.textContent.trim():'';
   return value?{text:value}:null;
  })()`,{label:label+' reload after undo'});

  process.stdout.write(JSON.stringify({chosenValue,preview,resultText:afterSave.text,undoText:afterUndo.text})+'\n');
 }

 socket.close();child?.kill();process.exit(0);
})().catch(error=>{console.error(error);child?.kill();process.exit(1);});
