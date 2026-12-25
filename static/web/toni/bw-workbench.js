/* Native dialogs provide focus trapping; shell restores the opening control. */
(() => {
  'use strict';
  const nowrapTail = window.BrickFormatting.nowrapTail;
  // #41: a size in the query ("2x1", "1 2", "x2") matches the part's size key; other words as text.
  const textMatch = (row, query) => {
    const text = `${row.name || ''} ${row.number || ''} ${row.colour || ''}`.toLowerCase();
    const size = (typeof window !== 'undefined' && window.BrickSize) ? window.BrickSize.parse(query) : null;
    if (size && (size.full || size.partial)) return window.BrickSize.matches(row.name, size) && size.rest.toLowerCase().split(/\s+/).filter(Boolean).every(w => text.includes(w));
    return text.includes(query.toLowerCase());
  };
  const filterRows = (rows, query, filter, sort) => rows.filter(row =>
    textMatch(row, query) && (!filter || row.filterValue===filter || (row.filterValue || '').split(' ').includes(filter)))
    .sort((a,b) => sort === 'need' ? Number(b.need)-Number(a.need) : sort === 'rank' ? a.rank-b.rank : String(a[sort] || '').localeCompare(String(b[sort] || ''),undefined,{numeric:true}));
  const step = (value, delta, max) => Math.max(0,Math.min(max,Number(value)+delta));
  // #52: the Part Runner's set list pages 15 at a time with the 12h pager (as the Collection lists).
  const PAGE = 15;
  const pageItems = (pages, page) => {
    const wanted = [...new Set([1, page - 1, page, page + 1, pages].filter(n => n >= 1 && n <= pages))].sort((a, b) => a - b), items = [];
    wanted.forEach((n, i) => { if (i) { const gap = n - wanted[i - 1]; if (gap === 2) items.push(n - 1); else if (gap > 2) items.push('…'); } items.push(n); });
    return items;
  };
  const rangeText = (total, page) => total ? ((page - 1) * PAGE + 1) + ' to ' + Math.min(total, page * PAGE) + ' of ' + total : '';
  const clampPage = (total, page) => Math.min(Math.max(1, page), Math.max(1, Math.ceil(total / PAGE)));
  window.BrickWorkbench = {filterRows,step,nowrapTail,pageItems,rangeText,clampPage,PAGE};
  function pager(container, goTo) {
    const nav = document.createElement('nav'), prev = document.createElement('button'), next = document.createElement('button'), numbers = document.createElement('div'), text = document.createElement('p');
    nav.className = 'bc-pager'; nav.hidden = true; nav.setAttribute('aria-label', 'Pages'); nav.dataset.bcPager = '';
    numbers.className = 'bc-page-numbers'; text.className = 'mono';
    let current = 1;
    for (const [b, label, delta] of [[prev, 'Previous', -1], [next, 'Next', 1]]) {
      b.type = 'button'; b.className = 'bc-page-step bc-page-' + (delta < 0 ? 'prev' : 'next'); b.textContent = label; b.setAttribute('aria-label', label + ' page');
      b.addEventListener('click', () => goTo(current + delta));
    }
    nav.append(prev, numbers, next, text); container.after(nav);
    return {update(total, page) {
      const pages = Math.max(1, Math.ceil(total / PAGE)); current = page;
      nav.hidden = pages < 2; text.textContent = rangeText(total, page); prev.disabled = page <= 1; next.disabled = page >= pages;
      numbers.replaceChildren(...pageItems(pages, page).map(n => {
        if (n === '…') { const gap = document.createElement('span'); gap.className = 'bc-page-gap'; gap.textContent = '…'; gap.setAttribute('aria-hidden', 'true'); return gap; }
        const b = document.createElement('button'); b.type = 'button'; b.textContent = String(n); b.setAttribute('aria-label', 'Page ' + n);
        b.className = 'bc-page-number' + (n !== 1 && n !== pages && n !== page ? ' bc-page-neighbour' : '');
        if (n === page) b.setAttribute('aria-current', 'page');
        b.addEventListener('click', () => goTo(n)); return b;
      }));
    }};
  }
  const root = document.querySelector('#bw-workbench');
  if (!root) return;
  // The top block of the run: "Part N / M", the strip (one segment per part: done, current, to come) and, once a search or a filter changes the order, the next parts.
  function drawRun(shown, all) {
    const top = root.querySelector('[data-run-top]');
    if (!top) return;
    const label = top.querySelector('[data-run-label]'), strip = top.querySelector('[data-run-strip]');
    if (label) label.textContent = `Part ${shown.length ? active + 1 : 0} / ${shown.length}`;
    if (strip) {
      while (strip.children.length < shown.length) strip.append(document.createElement('i'));
      while (strip.children.length > shown.length) strip.lastChild.remove();
      shown.forEach((r, index) => {strip.children[index].className = index === active ? 'c' : done.has(r.node) ? 'f' : 'u';});
      strip.setAttribute('aria-label', `Part ${shown.length ? active + 1 : 0} of ${shown.length}`);
    }
    const node = shown[active]?.node, box = node?.querySelector('[data-next]');
    if (!box) return;
    // The card's own next list (the server drew it in the run's order) is kept the first time it is touched, so the run's own order restores it; the templates sit beside [data-next], never in it.
    if (!nextOwn.has(node)) nextOwn.set(node, Array.from(box.children || []).map(child => child.cloneNode(true)));
    if (all && shown.length === all.length && shown.every((r, index) => r === all[index])) {
      if (box.dataset.filtered) {box.replaceChildren(...nextOwn.get(node).map(child => child.cloneNode(true))); delete box.dataset.filtered;}
      return;
    }
    const items = shown.slice(active + 1, active + 4).map(r => r.node.querySelector('template[data-nx-item]')).filter(Boolean);
    box.dataset.filtered = '1';
    box.replaceChildren();
    if (!items.length) return;
    const tape = document.createElement('div'), count = document.createElement('span');
    tape.className = 'tape'; count.className = 'mono'; count.textContent = `${items.length} ${items.length === 1 ? 'part' : 'parts'} next`;
    if (items[0].dataset.code) {const code = document.createElement('span'); code.className = 'mono run-code'; code.textContent = items[0].dataset.code; tape.append(code, items[0].dataset.root || '');} else tape.append('Next parts');
    tape.append(count);
    box.append(tape, ...items.map(t => t.content.firstElementChild.cloneNode(true)));
  }
  const message = root.querySelector('[data-message]');
  const undoButton = root.querySelector('[data-undo]');
  let lastEvent = null, busy = false, active = Number(root.dataset.start || 0) || 0;
  // The run strip (R3-03): a part is done once it is found or marked missing; a run opened on a later part (?part=7) has the parts before it behind it.
  const done = new WeakSet(), nextOwn = new WeakMap();
  let seeded = false;
  const lists = [];
  const announce = text => {if(message)message.textContent = text;};
  const {send,say} = window.BrickRequest;
  const save = (action, data) => send(root.dataset.url.replace('ACTION',action),data,{csrf:root.dataset.csrf,task:action==='undo'?'add-undo':'once'});
  root.querySelectorAll('[data-list]').forEach(list => {
    const container = list.querySelector('[data-rows]');
    const rows = Array.from(container.querySelectorAll('[data-row]')).map((node,rank) => ({...node.dataset,rank,node}));
    const search = list.querySelector('[data-search]'), filter = list.querySelector('[data-filter]'), sort = list.querySelector('[data-sort]'), direction=list.querySelector('[data-direction]');
    if (filter.options.length === 1) [...new Set(rows.map(r=>r.filterValue).filter(Boolean))].sort().forEach(value => {
      const option = document.createElement('option'); option.value = value; option.textContent = value; filter.append(option);
    });
    // #1827: the Matchmaker takes its search from the address (?q=).
    if(root.dataset.q && list.dataset.list==='matches')search.value=root.dataset.q;
    // Hidden rows keep their checkboxes in the form, so a choice on another page is still sent.
    let page = 1;
    const pages = root.dataset.mode==='picker' && list.dataset.list==='copies' ? pager(container, n => {page=n;render();container.scrollIntoView?.({block:'start'});}) : null;
    const render = () => {
      const shown = filterRows(rows,search.value.trim(),filter.value,sort.value);
      if(direction?.value==='desc')shown.reverse();
      rows.forEach(r=>{r.node.hidden = !shown.includes(r);});
      shown.forEach(r=>container.append(r.node));
      if(pages){
        page=clampPage(shown.length,page);
        shown.forEach((r,index)=>{r.node.hidden=index<(page-1)*PAGE || index>=page*PAGE;});
        pages.update(shown.length,page);
      }
      list.shown=shown;
      if(root.dataset.mode==='picker' && list.dataset.list==='parts'){
        active=Math.max(0,Math.min(active,shown.length-1));
        shown.forEach((r,index)=>{
          r.node.hidden=index!==active;
          r.node.querySelector('[data-part-position]').textContent=`Part ${index+1} of ${shown.length}`;
          const progress=r.node.querySelector('[data-part-progress]');progress.max=shown.length;progress.value=index+1;
        });
        if(!seeded){seeded=true;shown.slice(0,active).forEach(r=>done.add(r.node));}
        drawRun(shown,rows);
      }
      const count=list.querySelector('[data-count]');
      if(count)count.textContent = pages && shown.length>PAGE ? rangeText(shown.length,page) : window.BrickFormatting.resultCount(shown.length);
      const tapeCount=list.querySelector('[data-tape-count]');if(tapeCount)tapeCount.textContent=`${shown.length} ${shown.length===1?'copy':'copies'}`;
      const chips = list.querySelector('[data-chips]');chips.replaceChildren();
      [search,filter].filter(control=>control.value).forEach(control => {
        const chip = document.createElement('button');chip.type='button';chip.textContent=`${control.value} ×`;chip.setAttribute('aria-label',`Remove filter ${control.value}`);
        chip.addEventListener('click',()=>{control.value='';render();control.focus();});chips.append(chip);
      });
    };
    const first = () => {page=1;render();};
    search.addEventListener('input',first);filter.addEventListener('change',first);sort.addEventListener('change',first);direction?.addEventListener('change',first);
    list.querySelectorAll('[data-filters]').forEach(toggle=>toggle.addEventListener('click',()=>{const panel=list.querySelector('[data-filter-panel]');panel.hidden=!panel.hidden;list.querySelectorAll('[data-filters]').forEach(button=>button.setAttribute('aria-expanded',String(!panel.hidden)));if(!panel.hidden)filter.focus();}));
    list.querySelectorAll('[data-sort-toggle]').forEach(toggle=>toggle.addEventListener('click',()=>{
      const panel=list.querySelector('[data-sort-panel]');panel.hidden=!panel.hidden;
      list.querySelectorAll('[data-sort-toggle]').forEach(button=>button.setAttribute('aria-expanded',String(!panel.hidden)));if(!panel.hidden)sort.focus();
    }));
    lists.push({list,rows,sort,render});render();
  });
  const picker = lists.find(l=>l.list.dataset.list==='parts');
  const visible = () => picker ? picker.list.shown || [] : [];
  const focusPart = delta => {
    const rows=visible();if(!rows.length)return;
    active=(active+delta+rows.length)%rows.length;
    rows.forEach((r,index)=>{r.node.hidden=index!==active;});
    drawRun(rows,picker?.rows);
    rows[active].node.focus();
  };
  // Found ×N on the card: label and enabled state come from the count actually written (never from the number asked for); an unresolved part stays disabled.
  const syncFoundButton = card => {
    const found=card?.querySelector('[data-run-found]'),count=card?.querySelector('[data-found-count]');
    if(!found||!count)return;
    found.textContent=`Found ×${count.value}`;
    if(!found.hasAttribute('data-unresolved'))found.disabled=!(Number(count.value)>0);
  };
  const syncSelectorCount = form => {
    const card=form.closest('[data-row]'),count=card?.querySelector('[data-found-count]');
    // loose parts and the pick list need at least one piece: an empty or 0 value keeps the last valid count (the set destination may reach 0, which is Missing)
    if(form.elements.destination.value!=='set'&&!(Number(form.elements.quantity.value)>=1))form.elements.quantity.value=Math.max(1,Number(count?.value)||0);
    const label=form.querySelector('[data-selector-count]');if(label)label.textContent=form.elements.quantity.value;
    if(count)count.value=form.elements.quantity.value;   // the card's Found ×N and the dialog's count are one number, whichever side changes it
    syncFoundButton(card);
    sourcesChanged(form);
  };
  // #1827: "Taken from". The radio of the chosen donor, or nothing for "Not from a donor" and for a form without donors.
  const chosenDonor = form => Array.from(form.querySelectorAll('input[name=source]')).find(n=>n.checked&&n.value);
  const overDonor = form => {
    const donor=chosenDonor(form);
    // the pick list alone lends nothing, so the donor sets no limit there
    return Boolean(donor)&&form.elements.destination.value!=='list'&&Number(form.elements.quantity.value)>Number(donor.dataset.have);
  };
  // The names the chosen parts are lent to, as one text; empty when nothing is lent.
  const lentTo = form => {
    const destination=form.elements.destination.value;
    if(destination==='loose')return 'loose stock';
    if(destination!=='set')return '';
    const names=Array.from(form.querySelectorAll('[data-assignment]')).filter(n=>Number(n.value)>0).map(n=>n.dataset.lendName);
    return names.length<2?names.join(''):`${names.slice(0,-1).join(', ')} and ${names[names.length-1]}`;
  };
  // The sentence above the buttons, the donor's limit and Confirm follow both choices.
  const drawSources = form => {
    const note=form.querySelector('[data-lend-note]');
    if(!note)return;
    const donor=chosenDonor(form),over=overDonor(form),n=Number(form.elements.quantity.value),to=donor?lentTo(form):'';
    note.hidden=over||!to||n<1;
    if(!note.hidden){
      const name=document.createElement('b');name.textContent=to;
      note.replaceChildren(`Marks ${n} ${n===1?'part':'parts'} as lent to `,name,'.');
    }
    // after a refused lending the refusal says it already
    form.querySelector('[data-source-limit]').textContent=over&&!form.dataset.refused?`${donor.dataset.title} has only ${donor.dataset.have} of these parts.`:'';
    const confirm=form.querySelector('.bw-confirm');
    confirm.disabled=over||confirm.hasAttribute('data-unresolved');
  };
  // A change by the user takes a refusal away.
  const sourcesChanged = form => {
    if(form.dataset.refused){delete form.dataset.refused;form.querySelector('[data-form-message]').textContent='';}
    drawSources(form);
  };
  // A parted-out copy takes no parts from another donor: with a donor chosen its line is put away, with its most and its count kept in `held` and `kept`.
  // Returns whether a line was put away or came back.
  const holdParted = form => {
    const lending=Boolean(chosenDonor(form));let changed=false;
    form.querySelectorAll('[data-assignment]').forEach(input=>{
      if(input.dataset.noLending===undefined||lending===(input.dataset.held!==undefined))return;
      if(lending){input.dataset.held=input.max;input.dataset.kept=input.value;input.max=0;input.value=0;}
      else {input.max=input.dataset.held;input.value=input.dataset.kept;delete input.dataset.held;delete input.dataset.kept;}
      input.disabled=lending;input.closest('label').hidden=lending;changed=true;
    });
    return changed;
  };
  const stillMissing = form => Array.from(form.querySelectorAll('[data-assignment]')).reduce((sum,n)=>sum+Number(n.max)+Number(n.dataset.held||0),0);
  // What a donor still has, in the form and on the card.
  const setHave = (form, donor, have) => {
    const text=String(Math.max(0,have));
    donor.dataset.have=text;
    const shown=form.querySelector(`[data-have-of="${donor.value}"]`);if(shown)shown.textContent=text;
    const take=form.closest('[data-row]')?.querySelector('[data-take-have]');
    if(take&&take.dataset.donor===donor.value)take.textContent=text;
  };
  // A used-up donor is no longer the choice.
  const useDonor = (form, donor, quantity) => {
    setHave(form,donor,Number(donor.dataset.have)-quantity);
    if(Number(donor.dataset.have)>0)return;
    const none=Array.from(form.querySelectorAll('input[name=source]')).find(n=>!n.value);
    if(none){donor.checked=false;none.checked=true;holdParted(form);}
  };
  // "… added to X." stands out from "Lent by …".
  const announceSaved = text => {
    const at=text.lastIndexOf(' Lent by ');
    if(!message||at<0){announce(text);return;}
    const what=document.createElement('b');what.textContent=text.slice(0,at);
    message.replaceChildren(what,text.slice(at));
  };
  const setDestination = form => {
    let isSet=form.elements.destination.value==='set';
    // nothing is missing any more (a part saved in full): only loose parts and the pick list are offered, for surplus pieces
    const capacity=Array.from(form.querySelectorAll('[data-assignment]')).reduce((sum,n)=>sum+Number(n.max),0),setOption=form.querySelector('.bw-destination');
    if(setOption)setOption.hidden=capacity===0;
    if(capacity===0&&isSet){const loose=form.querySelector('input[value="loose"]');if(loose){loose.checked=true;form.elements.destination.value='loose';isSet=false;}}
    const quantity=form.querySelector('[data-quantity]');if(quantity)quantity.hidden=isSet;
    const assignments=form.querySelector('.bw-assignments');if(assignments)assignments.hidden=!isSet;
    if(isSet)form.elements.quantity.value=Array.from(form.querySelectorAll('[data-assignment]')).reduce((sum,n)=>sum+Number(n.value),0);
    const card=form.closest('[data-row]');
    const count=card?.querySelector('[data-found-count]');
    if(!isSet&&count)form.elements.quantity.value=Math.max(1,Number(count.value)||0);
    syncSelectorCount(form);
    form.querySelectorAll('.bw-destination').forEach(node=>node.classList.toggle('is-selected',node.querySelector('input').checked));
  };
  // The stepper of the card (− Found ×N +): N is the count the destination form opens with, shared out over the copies in order; it stays inside what is still missing.
  const setFound = (card, wanted) => {
    const form=card.querySelector('form[data-action="found"]'),count=card.querySelector('[data-found-count]');
    if(!form||!count)return 0;
    const inputs=Array.from(form.querySelectorAll('[data-assignment]')),max=inputs.reduce((sum,n)=>sum+Number(n.max),0);
    // a set destination stays inside what is missing; loose parts and the pick list take surplus pieces (up to 9999), and so does a part with nothing missing
    const n=Math.max(0,Math.min(form.elements.destination.value==='set'&&max>0?max:9999,Number(wanted)||0));
    let left=n;inputs.forEach(input=>{const v=Math.min(Number(input.max),left);input.value=v;left-=v;});
    count.value=n;setDestination(form);syncFoundButton(card);   // the − and + stay as drawn at the ends; Found ×0 is the Missing button
    return Number(count.value);
  };
  const openPart = () => {
    const node=visible()[active]?.node,button=node?.querySelector('[data-open]');
    if(!button || button.disabled)return;
    button.click();
  };
  const selectors = Array.from(root.querySelectorAll('[data-selector]'));
  const placeSelectors = () => selectors.forEach(selector=>{
    const card=selector.closest('[data-row]'),dialog=card.querySelector('[data-mobile-selector]');
    if(dialog.open)dialog.close();
    dialog.append(selector);
  });
  if(selectors.length){
    placeSelectors();
    selectors.forEach(selector=>{
      const form=selector.querySelector('form'),holder=selector.closest('[data-row]');
      holdParted(form);setDestination(form);
      form.querySelectorAll('input[name=destination]').forEach(n=>n.addEventListener('change',()=>setDestination(form)));
      form.querySelectorAll('input[name=source]').forEach(n=>n.addEventListener('change',()=>{if(holdParted(form))setDestination(form);sourcesChanged(form);}));
      const card=selector.closest('[data-row]'),count=card.querySelector('[data-found-count]');
      count.addEventListener('input',()=>{form.elements.quantity.value=count.value;syncSelectorCount(form);});
      const dialog=card.querySelector('[data-mobile-selector]');
      selector.querySelector('[data-selector-close]').addEventListener('click',()=>dialog.close());
      // a click on the backdrop closes it: the pointer went down and came up outside the dialog's box (its padding, its scrollbar and a drag that ends outside never close it)
      let down=false;const outside=event=>{const r=dialog.getBoundingClientRect();return event.target===dialog&&(event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom);};
      dialog.addEventListener('mousedown',event=>{down=outside(event);});
      dialog.addEventListener('click',event=>{const closing=down&&outside(event);down=false;if(closing)dialog.close();});
      form.elements.quantity.addEventListener('input',()=>syncSelectorCount(form));
    });
  }
  const selection = root.querySelector('[data-selection]');
  const selectionCount = () => {
    if (!selection) return;
    const count = Array.from(root.querySelectorAll('input[name=copy]')).filter(n=>n.checked).length;
    const next=root.querySelector('[data-continue]');if(next)next.textContent = `Continue · ${count} ${count===1?'set':'sets'}`;
  };
  const selectMode = all => {
    root.querySelectorAll('input[name=copy]').forEach(n=>{n.checked=all;});
    root.querySelector('[data-all]')?.setAttribute('aria-pressed',String(all));
    root.querySelector('[data-none]')?.setAttribute('aria-pressed',String(!all));
    selectionCount();
  };
  root.querySelector('[data-all]')?.addEventListener('click',()=>selectMode(true));
  root.querySelector('[data-none]')?.addEventListener('click',()=>selectMode(false));
  root.querySelectorAll('input[name=copy]').forEach(n=>n.addEventListener('change',()=>{
    root.querySelector('[data-all]')?.setAttribute('aria-pressed','false');
    root.querySelector('[data-none]')?.setAttribute('aria-pressed','true');selectionCount();
  }));
  if(selection){
    const copies=Array.from(root.querySelectorAll('input[name=copy]'));
    if(!copies.some(n=>n.checked))selectMode(true);
    else {
      const all=copies.every(n=>n.checked);
      root.querySelector('[data-all]')?.setAttribute('aria-pressed',String(all));
      root.querySelector('[data-none]')?.setAttribute('aria-pressed',String(!all));selectionCount();
    }
  }
  root.querySelector('[data-selection]')?.addEventListener('submit',event=>{if(!Array.from(root.querySelectorAll('input[name=copy]')).some(n=>n.checked)){event.preventDefault();announce('Choose at least one copy');}});
  const ranking = root.querySelector('[data-rank-keys]');
  const rankSummary = () => {
    if(!ranking)return;
    let position=0;
    const names=[];
    Array.from(ranking.children).forEach(row=>{
      const toggle=row.querySelector('input');
      row.querySelector('[data-rank-position]').textContent=toggle.checked&&!toggle.disabled?String(++position):'';
      if(toggle.checked&&!toggle.disabled)names.push(row.querySelector('label span').textContent.toLowerCase());
    });
    const text=names.join(', then ') || 'Default order';
    root.querySelector('[data-rank-summary]').textContent=text.charAt(0).toUpperCase()+text.slice(1);
  };
  const canMoveRank = row => row && !row.querySelector('input').disabled && !row.querySelector('[aria-disabled="true"]');
  const moveRank = (row, delta) => {
    if(!canMoveRank(row))return;
    const rows=Array.from(ranking.children),index=rows.indexOf(row),target=rows[index+delta];
    if(!target)return;
    ranking.insertBefore(row,delta<0?target:target.nextSibling);rankSummary();
  };
  if(ranking){
    let dragged=null;
    Array.from(ranking.children).forEach(row=>{
      row.querySelector('input').addEventListener('change',rankSummary);
      row.querySelector('[data-drag]').addEventListener('keydown',event=>{
        if(event.key==='ArrowUp'||event.key==='ArrowDown'){event.preventDefault();moveRank(row,event.key==='ArrowUp'?-1:1);}
      });
      row.addEventListener('dragstart',event=>{if(!canMoveRank(row)){event.preventDefault();dragged=null;return;}dragged=row;event.dataTransfer.setData('text/plain',row.dataset.rankKey);});
      row.addEventListener('dragover',event=>{if(canMoveRank(dragged)&&canMoveRank(row))event.preventDefault();});
      row.addEventListener('drop',event=>{event.preventDefault();if(canMoveRank(dragged)&&canMoveRank(row)&&dragged!==row){ranking.insertBefore(dragged,row);rankSummary();}dragged=null;});
    });rankSummary();
  }
  if (root.dataset.mode==='picker') picker?.rows.forEach(row=>row.node.addEventListener('focus',()=>{active=visible().findIndex(r=>r.node===row.node);}));
  root.querySelector('[data-back]')?.addEventListener('click',()=>focusPart(-1));
  root.querySelector('[data-skip]')?.addEventListener('click',()=>{announce('Skipped for later · missing count unchanged');focusPart(1);});
  root.querySelectorAll('[data-run-step]').forEach(button=>button.addEventListener('click',()=>{
    const card=button.closest('[data-row]');setFound(card,Number(card.querySelector('[data-found-count]').value)+Number(button.dataset.runStep));
  }));
  const missing = () => {const node=visible()[active]?.node;if(node)done.add(node);announce('Still missing · count unchanged');focusPart(1);};
  root.querySelectorAll('[data-run-missing]').forEach(button=>button.addEventListener('click',missing));
  root.querySelectorAll('[data-step]').forEach(button=>button.addEventListener('click',()=>{
    const input=button.parentNode.querySelector('input');input.value=step(input.value,Number(button.dataset.step),Number(input.max));
    const form=button.closest('form');form.elements.quantity.value=Array.from(form.querySelectorAll('[data-assignment]')).reduce((sum,n)=>sum+Number(n.value),0);syncSelectorCount(form);
  }));
  root.querySelectorAll('[data-assignment]').forEach(input=>input.addEventListener('input',()=>{const form=input.closest('form');form.elements.quantity.value=Array.from(form.querySelectorAll('[data-assignment]')).reduce((sum,n)=>sum+Number(n.value),0);syncSelectorCount(form);}));
  // Lending reads the answer itself: a 409 says how many pieces are left. Null is no connection.
  const UNSURE=' It is not certain whether this was saved. Check in a new tab; what you typed stays here.';
  const answer = async (action, data) => {
    let response;
    try {
      response=await fetch(root.dataset.url.replace('ACTION',action),{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json',Accept:'application/json'},
        body:JSON.stringify({...data,csrf_token:root.dataset.csrf})});
    } catch(failure) {return null;}
    let body=null;
    try {body=await response.json();} catch(failure) {body=null;}
    return {ok:response.ok,status:response.status,body};
  };
  const isShort = reply => reply.status===409&&Boolean(reply.body)&&Number.isInteger(reply.body.left);
  const refusal = reply => {
    if(!reply)return 'No connection.'+UNSURE;
    return reply.status<500&&reply.body&&reply.body.message?reply.body.message:'Something went wrong on the server.'+UNSURE;
  };
  // A Found save from a donor that was not taken: the donor's number drops when the answer is about it.
  const refuseDonor = (form, donor, reply) => {
    const short=Boolean(reply)&&isShort(reply),status=form.querySelector('[data-form-message]');
    if(short)setHave(form,donor,reply.body.left);
    status.textContent=refusal(reply);announce(status.textContent);
    if(short)form.dataset.refused='1';
  };
  root.querySelectorAll('form[data-action]').forEach(form=>form.addEventListener('submit',async event=>{
    event.preventDefault();if(busy||overDonor(form))return;busy=true;
    const buttons=Array.from(form.querySelectorAll('button'));const disabled=buttons.map(b=>b.disabled);buttons.forEach(b=>{b.disabled=true;});
    const status=form.querySelector('[data-form-message]');status.textContent='Saving';
    try {
      const data={...JSON.parse(form.dataset.identity || '{}'),quantity:form.elements.quantity.value};
      if(form.dataset.action==='found'){
        data.destination=form.elements.destination.value;data.assignments={};
        form.querySelectorAll('[data-assignment]').forEach(input=>{if(Number(input.value)>0)data.assignments[input.dataset.assignment]=input.value;});
      }
      const donor=chosenDonor(form);
      let result;
      if(donor){
        data.donor_copy_id=donor.value;data.donor_have=Number(donor.dataset.have);
        const reply=await answer(form.dataset.action,data);
        if(!reply?.ok||!reply.body?.event_id){refuseDonor(form,donor,reply);return;}
        result=reply.body;
      } else result=await save(form.dataset.action,data);
      lastEvent=result.event_id;if(undoButton)undoButton.hidden=false;announceSaved(donor?result.message:'Saved');status.textContent='Saved';
      if(form.dataset.action==='found') {
        if(donor&&data.destination!=='list')useDonor(form,donor,Number(data.quantity));
        const card=form.closest('[data-row]');const badge=card.querySelector('[data-badge]');badge.dataset.count=Number(badge.dataset.count || 0)+Number(data.quantity);badge.textContent=`${badge.dataset.count} found`;badge.hidden=false;
        if(data.destination==='set') {
          form.querySelectorAll('[data-assignment]').forEach(input=>{input.max=Number(input.max)-Number(input.value);input.value=0;});
          const remaining=stillMissing(form);
          card.dataset.need=remaining;card.querySelector('[data-remaining]').textContent=String(remaining);
          setFound(card,remaining);
        }
        done.add(card);
        form.closest('dialog')?.close();
        if(root.dataset.mode==='picker')focusPart(1);
      } else {
        // A save navigates to a fresh snapshot; its receipt stays in Recent saves.
        location.reload();
      }
    } catch(error) {status.textContent=say(error,'once');announce(status.textContent);}
    finally {busy=false;buttons.forEach((b,index)=>{b.disabled=disabled[index];});drawSources(form);}
  }));
  const undo = async identifier => {if(busy)return;busy=true;try{await save('undo',{event_id:identifier});announce('Undone');location.reload();}catch(error){announce(say(error,'add-undo'));}finally{busy=false;}};
  undoButton?.addEventListener('click',()=>{if(lastEvent)undo(lastEvent);});
  root.querySelectorAll('[data-undo-event]').forEach(button=>button.addEventListener('click',()=>undo(button.dataset.undoEvent)));
  // #1827: the count of a loose row or a donor box; its sentence and its buttons follow it.
  const relabel = form => {
    const n=form.elements.quantity.value;
    form.querySelectorAll('[data-count-label]').forEach(node=>{node.textContent=n;});
    form.querySelectorAll('[data-noun]').forEach(node=>{node.textContent=Number(n)===1?'part':'parts';});
    form.querySelectorAll('[data-follow]').forEach(button=>{
      button.textContent=`${button.dataset.follow} ${n}`;
      button.setAttribute('aria-label',`${button.dataset.follow} ${n} × ${button.dataset.about}`);
    });
  };
  const setCount = (form, wanted) => {
    const input=form.elements.quantity,max=Number(input.max);
    input.value=max<1?0:Math.max(1,Math.min(max,Math.floor(Number(wanted))||1));
    relabel(form);
  };
  root.querySelectorAll('[data-count-step]').forEach(button=>button.addEventListener('click',()=>{
    const form=button.closest('form');setCount(form,Number(form.elements.quantity.value)+Number(button.dataset.countStep));
  }));
  root.querySelectorAll('[data-count-input]').forEach(input=>{
    // an emptied field is left alone while typing, and filled again when it is left
    input.addEventListener('input',()=>{if(input.value!=='')setCount(input.closest('form'),input.value);});
    input.addEventListener('change',()=>setCount(input.closest('form'),input.value));
  });
  const LENT_KEY='bw-lent';
  const showLent = lent => {
    lastEvent=lent.event_id;
    const box=document.createElement('div'),text=document.createElement('span'),what=document.createElement('b');
    box.className='bw-lent';box.setAttribute('role','status');
    what.textContent=lent.done;text.append(what,` ${lent.from}`);box.append(text);
    if(undoButton){undoButton.hidden=false;box.append(undoButton);}
    root.prepend(box);
  };
  root.querySelectorAll('form[data-lend]').forEach(form=>form.addEventListener('submit',async event=>{
    event.preventDefault();if(busy)return;busy=true;
    const input=form.elements.quantity,error=form.querySelector('[data-lend-error]');
    const controls=Array.from(form.querySelectorAll('button'));controls.forEach(b=>{b.disabled=true;});
    error.textContent='';
    let lentNow=false;                                  // saved: the form stays off until the page is read again, so nothing is lent twice
    try {
      const quantity=Number(input.value);
      const reply=await answer('lend',{...JSON.parse(form.dataset.identity),quantity});
      const body=reply?.body;
      if(reply?.ok&&body&&body.event_id){
        lentNow=true;
        const lent={event_id:body.event_id,done:`${quantity} × ${form.dataset.part} lent to ${form.dataset.borrower}.`,from:`Taken from ${form.dataset.lender}.`,
          copy:form.closest('[data-copy-id]')?.dataset.copyId};
        // The page is read again for its new numbers; the message and its Undo come along.
        try {window.sessionStorage.setItem(LENT_KEY,JSON.stringify(lent));} catch(failure) {showLent(lent);return;}
        location.reload();
      } else if(reply&&isShort(reply)){
        const left=body.left;
        input.max=left;form.querySelector('[data-have]').textContent=String(left);setCount(form,left);
        error.textContent=left>0?`Not lent: only ${left} of these parts ${left===1?'is':'are'} left in ${form.dataset.lender}.`:`Not lent: these parts are no longer in ${form.dataset.lender}.`;
      } else error.textContent=refusal(reply);
    }
    finally {const none=lentNow||Number(input.max)<1;input.disabled=none;controls.forEach(b=>{b.disabled=none;});busy=false;}
  }));
  if(root.dataset.mode==='matcher'){
    let lent=null;
    try {lent=JSON.parse(window.sessionStorage.getItem(LENT_KEY));window.sessionStorage.removeItem(LENT_KEY);} catch(failure) {lent=null;}
    if(lent){
      showLent(lent);
      const group=Array.from(root.querySelectorAll('[data-copy-id]')).find(node=>node.dataset.copyId===lent.copy);
      const details=group?.querySelector('details');if(details)details.open=true;
    }
  }
  document.addEventListener('keydown',event=>{
    if(event.altKey || event.ctrlKey && !event.metaKey && event.key.toLowerCase()!=='z')return;
    const dialog=root.querySelector('dialog[open]');
    const destinationForm=dialog?.querySelector('form');
    if(destinationForm && ['1','2','3'].includes(event.key) && (!['INPUT','TEXTAREA','SELECT'].includes(event.target.tagName) || event.target.type==='radio')) {
      const value=['set','loose','list'][Number(event.key)-1];
      if(value==='set'&&destinationForm.querySelector('.bw-destination')?.hidden){event.preventDefault();return;}   // nothing is missing: the set option is not offered
      destinationForm.querySelector(`input[value="${value}"]`).checked=true;setDestination(destinationForm);event.preventDefault();return;
    }
    if(['INPUT','TEXTAREA','SELECT'].includes(event.target.tagName))return;
    const key=event.key.toLowerCase();
    if(key==='z' && lastEvent){event.preventDefault();undo(lastEvent);return;}
    if(key==='enter' && (event.target.tagName==='BUTTON' || event.target.closest?.('a,button,input,select,textarea,summary,[contenteditable]')))return;   // a link, button or field keeps its own Enter (#933)
    if(root.dataset.mode!=='picker' || root.querySelector('[data-pick]')?.hidden || dialog)return;
    if(/^[1-9]$/.test(key)){
      const node=visible()[active]?.node;if(!node)return;   // no part on screen: nothing to count
      event.preventDefault();
      const requested=Number(key),n=setFound(node,requested);
      announce(n===requested?`Found count ${n} · Enter to choose a destination`:`Found count ${n} · it cannot be more than is still missing`);
    }
    else if(key==='enter' || key==='f'){event.preventDefault();openPart();}
    else if(key==='arrowleft'){event.preventDefault();focusPart(-1);}
    else if(key==='arrowright' || key==='s'){event.preventDefault();focusPart(1);}
    else if(key==='m')missing();
    else if(key==='/'){event.preventDefault();picker?.list.querySelector('[data-search]')?.focus();}
  });
})();
