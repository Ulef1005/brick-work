/* #1957: select mode, the Edit sheet and Archive of the collection lists. bw-collection.js calls it. The bar counts ids; what a change does is only ever the server's text. */
(() => {
  'use strict';
  const LIMIT=500;
  // The one place for the nouns.
  const counted=(n,entity)=>entity==='copy'?n+(n===1?' copy':' copies'):n+(n===1?' lot':' lots')+' of loose stock';
  const selectable=r=>r.ids.length>0&&(r.entity==='copy'||r.entity==='stock')&&r.scope!=='sets';
  const size=rows=>rows.reduce((n,r)=>n+r.ids.length,0);
  // Selects `chosen` in order and stops before `limit` ids would be passed; returns how many ids did not fit.
  function add(records,chosen,limit=LIMIT) {
    let n=size(records.filter(r=>r.selected)),left=0;
    chosen.forEach(r=>{
      if(r.selected)return;
      if(left||n+r.ids.length>limit){left+=r.ids.length;return;}
      r.selected=true;n+=r.ids.length;
    });
    return left;
  }
  function barState({records,result,page,entity}) {
    const picked=records.filter(r=>r.selected),n=size(picked),here=new Set(result),hidden=size(picked.filter(r=>!here.has(r)||!selectable(r)));
    const all=result.filter(selectable),rest=all.filter(r=>!r.selected),shown=page.filter(selectable);
    const words=counted(n,entity||picked[0]?.entity||all[0]?.entity)+' selected',state=(text,action,label)=>({text,action,label});
    if(hidden)return state(words+', '+hidden+' hidden by the filter','clear','Clear');
    if(n&&!rest.length)return state((n===1?'':'All ')+words,'clear','Clear');
    if(!n)return state(words,'page',shown.length?'Select page':'');
    // add() stops at the first row that does not fit, so only that row decides whether a press would do anything.
    const next=rows=>rows.find(r=>!r.selected),fits=r=>n+r.ids.length<=LIMIT,onPage=next(shown),row=onPage||next(all);
    if(!fits(row))return state(words,'clear','Clear');
    return onPage?state(words,'page','Select page'):state(words,'all','Select all '+size(all)+' matching the filter');
  }
  function wire({root,list,records,view,selection,send,kind}) {
    const bar=list.querySelector('[data-bc-selection-bar]');if(!bar)return null;
    const el=(tag,text,cls)=>window.BrickRequest.el(tag,text,cls),say=(error,task)=>window.BrickRequest.say(error,task);
    const count=bar.querySelector('[data-bc-selected-count]'),link=bar.querySelector('[data-bc-pick]'),capNote=bar.querySelector('[data-bc-cap-note]');
    const edit=bar.querySelector('[data-bc-edit-open]'),needs=[...bar.querySelectorAll('[data-bc-needs-selection]')];
    const chosen=()=>{const found=selection();return {entity:found.entity||(kind==='S'?'copy':'stock'),ids:found.ids};};
    const answered=error=>error.kind==='said'||error.kind==='refused';
    // A bold first sentence, then the rest. Names only ever go through textContent and text nodes.
    const lead=(line,first,rest)=>{line.textContent='';line.append(el('b',first),' '+rest);};
    // A refused write says that nothing changed; after any other failure that is not certain.
    function failed(line,error,entity) {
      line.hidden=false;
      if(answered(error))lead(line,entity==='copy'?'No copy was changed.':'No loose stock was changed.',say(error,'once'));
      else line.textContent=say(error,'once');
    }
    let action='page',last=null,shift=false;
    function show() {
      records.forEach(r=>{const box=r.node?.querySelector('[data-bc-selected]');if(box)box.checked=r.selected;});
      let n=0,text='',state=null;
      try{const now=chosen();n=now.ids.length;state=barState({records,...view(),entity:now.entity});text=state.text;action=state.action;}
      catch(error){text=error.message;}
      if(count)count.textContent=text;
      if(link){link.hidden=!state?.label;link.textContent=state?state.label:'';}
      [edit,...needs].filter(Boolean).forEach(b=>b.disabled=!n);
    }
    function capped(left) {
      if(!capNote)return;
      capNote.hidden=!left;
      if(!left){capNote.textContent='';return;}
      const now=chosen();
      lead(capNote,'One edit changes at most '+counted(LIMIT,now.entity)+'.','The first '+now.ids.length+' are selected.');
    }
    // A tick changed. With Shift it covers every row from the last clicked box to this one, in the order the page shows them.
    function picked(record) {
      const on=record.selected;let range=[record];
      if(shift&&last&&last!==record){
        const owner=new Map();records.forEach(r=>{const box=r.node?.querySelector('[data-bc-selected]');if(box)owner.set(box,r);});
        const order=[...list.querySelectorAll('[data-bc-selected]')].map(box=>owner.get(box)),from=order.indexOf(last),to=order.indexOf(record);
        if(from>=0&&to>=0)range=order.slice(Math.min(from,to),Math.max(from,to)+1).filter(r=>r&&selectable(r));
      }
      shift=false;last=record;
      if(on){record.selected=false;capped(add(records,range,LIMIT));}
      else{range.forEach(r=>r.selected=false);capped(0);}
      show();
    }
    // A click on the label comes first and then the input's own click, which may not carry the Shift key.
    list.addEventListener('click',e=>{if(!e.target?.closest?.('.bc-selection'))return;shift=e.target.tagName==='INPUT'?!!(e.shiftKey||shift):!!e.shiftKey;});
    list.addEventListener('mousedown',e=>{if(e.shiftKey&&e.target?.closest?.('.bc-selection'))e.preventDefault();});   // no text selection by a Shift-click
    link?.addEventListener('click',()=>{
      const {result,page}=view();
      if(action==='clear'){records.forEach(r=>r.selected=false);capped(0);}
      else capped(add(records,(action==='all'?result:page).filter(selectable),LIMIT));
      show();
    });
    const more=root.querySelector('#bc-bulk-more');
    bar.querySelector('[data-bc-more-open]')?.addEventListener('click',()=>more?.showModal());
    const sheet=root.querySelector('#bc-bulk-edit');
    if(sheet&&edit)wireSheet(sheet);
    const archive=root.querySelector('#bc-delete-selection');
    if(archive)wireArchive(archive);

    // While a save is on its way the dialog stays: closing it would look like cancelling it.
    function holder(dialog) {
      const closers=[...dialog.querySelectorAll('[data-bw-close]')],held=()=>dialog.dataset.bcHeld!==undefined;
      dialog.addEventListener('cancel',e=>{if(held())e.preventDefault();});
      return on=>{if(on)dialog.dataset.bcHeld='';else delete dialog.dataset.bcHeld;closers.forEach(b=>b.disabled=on);};   // a click beside the dialog reads bcHeld in bw-collection.js
    }
    function wireSheet(sheet) {
      const hold=holder(sheet);
      const title=sheet.querySelector('[data-bc-bulk-title]'),empty=sheet.querySelector('[data-bc-bulk-empty]'),problem=sheet.querySelector('[data-bc-bulk-error]'),save=sheet.querySelector('[data-bc-bulk-save]');
      const fields=[...sheet.querySelectorAll('[data-bc-bulk-field]')].map(box=>({key:box.dataset.bcBulkField,on:box.querySelector('[data-bc-bulk-on]'),control:box.querySelector('[data-bc-bulk-control]'),preview:box.querySelector('[data-bc-bulk-preview]'),
        value:box.querySelector('[data-bc-bulk-value]'),pick:box.querySelector('[data-bc-bulk-pick]'),chips:box.querySelector('[data-bc-bulk-chips]'),modes:[...box.querySelectorAll('[data-bc-bulk-mode]')],chosen:[]}));
      let latest=0,timer,saving=false;
      // What a field would send; undefined while nothing is chosen. The clearing option and "nothing chosen" both have the value ''.
      function valueOf(f) {
        if(f.pick){const mode=f.modes.find(m=>m.checked)?.value||'add';return f.chosen.length||mode==='replace'?{mode,ids:f.chosen.map(c=>c.value)}:undefined;}
        const option=f.value.options[f.value.selectedIndex];
        if(!option||option.dataset.placeholder!==undefined)return undefined;
        return option.dataset.clear!==undefined?'':option.value;
      }
      const switched=()=>fields.filter(f=>f.on.checked);
      const changes=()=>Object.fromEntries(switched().map(f=>[f.key,valueOf(f)]).filter(([,value])=>value!==undefined));
      const ready=()=>switched().length>0&&switched().every(f=>valueOf(f)!==undefined);
      const draw=()=>{empty.hidden=switched().length>0;save.disabled=saving||!ready();};
      const quiet=()=>{problem.hidden=true;problem.textContent='';};
      const later=fn=>{if(typeof setTimeout!=='function'){fn();return;}clearTimeout(timer);timer=setTimeout(fn,150);};
      async function ask(number) {
        const wanted=changes();
        if(number!==latest||saving||!Object.keys(wanted).length)return;
        try{
          const reply=await send('bulk-edit',{...chosen(),changes:wanted,preview:true},true);
          if(number!==latest)return;
          fields.forEach(f=>f.preview.textContent=Object.hasOwn(wanted,f.key)?(reply.fields||[]).find(line=>line.field===f.key)?.text||'':'');
        }catch(error){
          if(number!==latest)return;
          fields.forEach(f=>f.preview.textContent='');
          problem.textContent=say(error,answered(error)?'once':'read');problem.hidden=false;
        }
      }
      function changed(field) {
        const number=++latest;
        field.preview.textContent='';quiet();draw();later(()=>ask(number));
      }
      function drawChips(f) {
        f.chips.replaceChildren(...f.chosen.map(chip=>{
          const button=el('button',null,'bc-bulk-chip'),box=el('span'),cross=el('span','×');
          button.type='button';button.setAttribute('aria-label','Take '+chip.name+' off the list');cross.setAttribute('aria-hidden','true');
          box.append(el('span',chip.name),cross);button.append(box);
          button.addEventListener('click',()=>{f.chosen=f.chosen.filter(other=>other!==chip);drawChips(f);f.pick.focus();changed(f);});
          return button;
        }));
        [...f.pick.options].forEach(option=>option.disabled=f.chosen.some(chip=>chip.value===option.value&&option.dataset.placeholder===undefined));
        f.pick.selectedIndex=0;
      }
      fields.forEach(f=>{
        f.on.addEventListener('change',()=>{f.control.hidden=!f.on.checked;changed(f);});
        f.value?.addEventListener('change',()=>changed(f));
        f.modes.forEach(mode=>mode.addEventListener('change',()=>changed(f)));
        f.pick?.addEventListener('change',()=>{
          const option=f.pick.options[f.pick.selectedIndex];
          if(option&&option.dataset.placeholder===undefined&&!f.chosen.some(chip=>chip.value===option.value))f.chosen.push({value:option.value,name:option.textContent});
          drawChips(f);changed(f);
        });
      });
      edit.addEventListener('click',()=>{
        let now;try{now=chosen();}catch(_){return;}
        if(!now.ids.length)return;
        latest++;
        title.textContent='Edit '+counted(now.ids.length,now.entity);
        fields.forEach(f=>{
          f.on.checked=false;f.control.hidden=true;f.preview.textContent='';
          if(f.value)f.value.selectedIndex=0;
          if(f.pick){f.chosen=[];f.modes.forEach(mode=>mode.checked=mode.value==='add');drawChips(f);}
        });
        quiet();draw();sheet.showModal();sheet.querySelector('[data-bc-bulk-title]')?.focus();
      });
      sheet.addEventListener('close',()=>{latest++;});
      save.addEventListener('click',async()=>{
        if(saving||!ready())return;
        let now;try{now=chosen();}catch(_){return;}
        latest++;saving=true;hold(true);quiet();draw();
        try{await send('bulk-edit',{...now,changes:changes()});location.reload();}      // the sheet stays until the reload brings the receipt above the fresh list
        catch(error){saving=false;hold(false);draw();failed(problem,error,now.entity);}
      });
    }
    function wireArchive(dialog) {
      const hold=holder(dialog);
      const title=dialog.querySelector('[data-bc-archive-title]'),words=dialog.querySelector('[data-bc-archive-words]'),line=dialog.querySelector('[data-bc-archive-error]'),go=dialog.querySelector('[data-bc-bulk-archive]');
      root.querySelectorAll('[data-bc-archive-open]').forEach(button=>button.addEventListener('click',()=>{
        let now;try{now=chosen();}catch(_){return;}
        if(!now.ids.length)return;
        button.closest('dialog')?.close();        // from the More sheet of a phone
        title.textContent='Archive '+counted(now.ids.length,now.entity)+'?';
        words.textContent=now.ids.length===1?'It leaves the list. Undo brings it back.':'They leave the list. Undo brings them back.';
        line.hidden=true;line.textContent='';dialog.showModal();
      }));
      go.addEventListener('click',async()=>{
        let now;try{now=chosen();}catch(_){return;}
        go.disabled=true;hold(true);line.hidden=true;
        try{await send('bulk-edit',{...now,changes:{archive:true}});location.reload();}
        catch(error){go.disabled=false;hold(false);failed(line,error,now.entity);}
      });
    }
    return {show,picked,clear(){last=null;shift=false;capped(0);}};
  }
  window.BrickBulk={LIMIT,counted,barState,add,wire};
})();
