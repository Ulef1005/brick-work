(() => {
  'use strict';
  const nowrapTail = window.BrickFormatting.nowrapTail;
  const partName = name => nowrapTail(typeof name === 'string' ? name.replace(/ x /g, ' × ') : name);   // the frame writes a part's size with ×
  const root = document.querySelector('#bw-inventory');
  if (!root) return;
  const node = key => root.querySelector(`[data-${key}]`);
  const all = selector => Array.from(root.querySelectorAll(selector));
  const colours = JSON.parse(root.dataset.colours), queue = [];
  const STATUS = { verified: ['Ready', ''], review: ['To review', 'dash'], error: ['Unidentified', 'inv-tag-danger'], pending: ['Recognizing', 'dash'] };
  const COMMON_COLOURS = ['Light Bluish Gray', 'Dark Bluish Gray', 'White', 'Black', 'Tan', 'Red'];
  let active = null, stream = null, startCall = 0, pendingPiece = null, saving = false, undoing = false, receipt = null, batchPieces = [];
  let endpoint = 'parts', queueFilter = '', queueSort = 'piece', destination = 'loose', condition = 'U', cameraId = '', lotId = '', storageId = '';
  let chipStorage = '', toStale = false;   // chipStorage and condition belong to the batch (#1954); storageId is the new lot's storage
  let placeId = '', storagePicked = false, batchTargets = [];   // batchTargets: each piece of the last step with the element that says where it goes
  const storages = all('[data-storage-option]').filter(o => o.dataset.value).map(o => ({id: o.dataset.value, name: o.dataset.name, parent: o.dataset.parent || ''})).sort((a, b) => a.name.localeCompare(b.name, undefined, {numeric: true}));
  const locationOf = id => { const s = storages.find(x => x.id === String(id)); return (s && storages.find(x => x.id === s.parent)?.name) || ''; };
  const figure = c => c.kind === 'minifigure' || c.item_type === 'M';
  const within = n => [n, ...Array.from(n.children || []).flatMap(within)];
  // what makes a control "the same one" after the card is rebuilt: its data keys, else its label or text
  const signature = n => `${n.tagName}|${Object.entries(n.dataset || {}).map(([k, v]) => `${k}=${v}`).join() || n.getAttribute?.('aria-label') || (['BUTTON', 'INPUT'].includes(n.tagName) && n.textContent) || ''}`;
  const el = (tag, text, cls) => window.BrickRequest.el(tag, text, cls);
  let messages = 0;  // counts message() calls: a late camera check must not overwrite what the person did meanwhile (#313)
  const message = (text, kind = 'info') => { messages++; node('message').textContent = text; node('notice').dataset.kind = kind; node('notice').hidden = !text && node('undo').hidden; };
  function button(text, action, cls) { const n = el('button', text, cls); n.type = 'button'; n.addEventListener('click', action); return n; }
  const pressed = (nodes, key, value) => nodes.forEach(n => { const on = n.dataset[key] === value; n.setAttribute('aria-pressed', String(on)); n.classList.toggle('on', on); });
  // scan-tile stays on the tile beside the kit's: the shell's container rule and the demo shim name it
  function tile(image, name, number, cls, retry = true, empty = 'Part picture') { const n = el('div', undefined, 'tile scan-tile' + (cls ? ' ' + cls : '')); if (image) { const i = el('img'); i.src = image; i.dataset.full = image.replace(/\?w=\d+$/, ''); i.alt = name; i.addEventListener('error',()=>n.replaceChildren(el('span','Image did not load'),...(retry?[button('Retry',()=>{i.src=image;n.replaceChildren(i);})]:[]))); n.append(i); } else {n.className+=' inv-no-image';n.append(el('span', empty));} return n; }
  const image = (c, colourId) => { const id = c.images?.[colourId] ?? c.image; return id ? `/manage/images/${id}?w=640` : null; };
  const candidateTile = (c, colourId, cls, retry) => tile(c ? image(c, colourId) : null, c?.name || 'Unidentified', c?.item_no, cls, retry, c ? 'No picture' : 'Part picture');
  function swatch(n, c) {
    if (!/^[0-9a-f]{6}$/i.test(c.rgb || '')) return;
    n.style.backgroundColor = '#' + c.rgb;
    n.style.color = window.BrickRequest.ink(c.rgb);
  }
  function swatchButton(c, chosen, action) {
    const b = button(undefined, action, 'inv-swatch');
    const dot = el('i');
    dot.setAttribute('aria-hidden', 'true');
    if (/^[0-9a-f]{6}$/i.test(c.rgb || '')) dot.style.backgroundColor = '#' + c.rgb;
    b.append(dot, document.createTextNode(c.name || `Unknown colour · ${c.color_id}`));
    b.setAttribute('aria-pressed', String(chosen));
    b.dataset.swatch = c.color_id;
    return b;
  }
  function quickColours(owned, chosenId) {
    const list = [], seen = new Set();
    const add = c => { if (c && !seen.has(c.color_id)) { seen.add(c.color_id); list.push(c); } };
    COMMON_COLOURS.forEach(name => add(colours.find(r => r.name === name)));
    (owned?.colours || []).forEach(o => add(colours.find(r => r.color_id === o.color_id)));
    if (!list.length) colours.slice(0, 6).forEach(add);
    const top = list.slice(0, 12);
    const chosen = chosenId != null ? colours.find(r => r.color_id === chosenId) : null;
    if (chosen && !top.some(c => c.color_id === chosen.color_id)) return top.length >= 12 ? [...top.slice(0, 11), chosen] : [...top, chosen];
    return top;
  }
  function segment(options, current, set, label) {
    const group = el('div', undefined, 'seg'); group.setAttribute('role', 'group'); group.setAttribute('aria-label', label);
    const buttons = options.map(([value, text]) => { const b = button(text, () => { set(value); buttons.forEach(x => { const on = x.value === value; x.setAttribute('aria-pressed', String(on)); x.classList.toggle('on', on); }); }); b.value = value; const on = value === current; b.setAttribute('aria-pressed', String(on)); b.classList.toggle('on', on); return b; });
    group.append(...buttons); return group;
  }
  function statusTag(piece) { const [text, cls] = STATUS[piece.pending ? 'pending' : piece.status]; return el('span', text, 'tag' + (cls ? ' ' + cls : '')); }
  function chip(c) { const n = el('span', c.name || `Colour ${c.color_id}`, 'chip inv-chip'); swatch(n, c); return n; }
  function listControls(rows, render, name, defaultSort='name') {
    const wrapper=el('div',undefined,'inv-stack'), toolbar=el('div',undefined,'inv-toolbar'), search=el('input'), chips=el('div',undefined,'inv-chips'), count=el('p',undefined,'mono inv-note'), content=el('div',undefined,name==='colours'?'scan-colours':'inv-options');
    let filterValue='', sortValue=defaultSort;
    search.type='search';search.className='input inv-search';search.placeholder=`Search ${name}`;search.setAttribute('aria-label',`Search ${name}`);
    const update=()=>{const selected=rows.filter(r=>`${r.name||'Unknown colour'} ${r.item_no??r.color_id}`.toLowerCase().includes(search.value.toLowerCase())&&(!filterValue||r.image || (name==='colours' && r.rgb)));selected.sort((a,b)=>sortValue==='score'?b.score-a.score:sortValue==='number'?String(a.item_no??a.color_id).localeCompare(String(b.item_no??b.color_id),undefined,{numeric:true}):(a.name||'').localeCompare(b.name||''));content.replaceChildren(...selected.map(render));count.textContent=`${selected.length} ${name}`;chips.replaceChildren();if(search.value)chips.append(button(`${search.value} ×`,()=>{search.value='';update();}));};
    const filters=segment([['','All'],['image','With image']],'',v=>{filterValue=v;update();},`Filter ${name}`);
    const sorts=segment([['name','Name'],['number','Number'],...(defaultSort==='score'?[['score','Score']]:[])],defaultSort,v=>{sortValue=v;update();},`Sort ${name}`);
    search.addEventListener('input',update);
    toolbar.append(search,filters,sorts);toolbar.hidden=rows.length<=6;
    wrapper.append(toolbar,chips,count,content);update();return wrapper;
  }
  function blocked() {
    if (pendingPiece) { message('Still identifying the last piece · wait a moment, then take the next photo', 'error'); return true; }
    if (saving) { message('Saving the batch · wait a moment', 'error'); return true; }
    return false;
  }
  const reviewVisible = () => root.dataset.view === 'review' || Boolean(window.matchMedia?.(window.BrickWidths.desktop)?.matches);
  function emptyState(text) { const n = el('div', undefined, 'inv-empty'); n.append(el('p', text)); return n; }
  function setView(view) { root.dataset.view = view; pressed(all('[data-tab]'), 'tab', view); }
  function quantityStepper(piece, onChange) {
    const wrap = el('div', undefined, 'step inv-qty'), qty = el('input');
    qty.type = 'number'; qty.min = '1'; qty.max = '9999'; qty.value = piece.quantity; qty.setAttribute('aria-label', 'Quantity');
    const set = v => { piece.quantity = Math.min(9999, Math.max(1, Number(v) || 1)); qty.value = piece.quantity; piece.status = 'review'; renderQueue(); onChange(); };
    qty.addEventListener('change', () => set(qty.value));
    const minus = button('−', () => set(piece.quantity - 1)), plus = button('+', () => set(piece.quantity + 1));
    minus.setAttribute('aria-label', 'Decrease quantity'); plus.setAttribute('aria-label', 'Increase quantity');
    wrap.append(minus, qty, plus); return wrap;
  }
  function resetChoice(piece, index) {
    piece.asking?.abort();
    Object.assign(piece, {index, colour: null, status: 'review', known: null, existing: null, into: null, asked: '', touched: false, stale: ''});
  }
  function rerender(piece) {
    if (active !== piece) return;
    const out = node('review'), view = root.dataset.view, focused = document.activeElement, before = within(out);
    const key = focused !== out && before.includes(focused) ? signature(focused) : null, at = key ? before.filter(n => signature(n) === key).indexOf(focused) : 0;
    const opener = () => within(out).find(n => n.dataset?.moreColours !== undefined || n.dataset?.change !== undefined), wasOpen = opener()?.getAttribute('aria-expanded') === 'true';
    showReview(piece); setView(view);
    if (wasOpen && opener()?.getAttribute('aria-expanded') === 'false') opener().click();   // a late answer does not close the colour list
    if (key) { const same = within(out).filter(n => signature(n) === key); (same[at] || same[0])?.focus(); }
  }
  // a piece that was confirmed once keeps its own storage and condition, also while it is edited; any other takes the batch's chips
  const shownFor = piece => piece.own ? {storage: piece.storage, condition: piece.condition} : {storage: chipStorage, condition};
  // colours of the part and the person's own rows; a failure changes nothing on the card
  async function lookup(piece) {
    const c = piece.candidates[piece.index];
    if (!c?.item_id || figure(c) || piece.status === 'verified') return;
    const wanted = shownFor(piece).condition, key = `${c.item_id}|${piece.colour ?? ''}|${wanted}`;
    if (key === piece.asked) return;
    piece.asking?.abort(); piece.asking = typeof AbortController === 'function' ? new AbortController() : null;
    piece.asked = key; piece.existing = null; piece.into = null;
    const query = `item_id=${c.item_id}${piece.colour != null ? `&colour=${piece.colour}` : ''}&condition=${wanted}`;
    let reply;
    try { reply = await window.BrickRequest.read(`${root.dataset.url}/lookup?${query}`, {signal: piece.asking?.signal, task: 'read'}); }
    catch (error) { if (piece.asked === key) piece.asked = ''; return; }
    if (piece.asked !== key || !queue.includes(piece)) return;
    if (piece.status === 'verified') { piece.asked = ''; return; }   // a confirmed piece never changes by itself
    piece.known = reply.colours;
    for (const k of reply.colours?.colours || []) if (!colours.some(r => r.color_id === k.color_id)) colours.push({color_id: k.color_id, name: k.name, rgb: k.rgb});
    piece.existing = reply.existing || null;
    if (piece.into == null && piece.existing?.rows?.length) piece.into = piece.existing.rows[0].stock_id;
    if (reply.colours?.single != null && piece.colour == null && !piece.touched) piece.colour = reply.colours.single;
    rerender(piece); renderQueue();
  }
  // a chip and its list (storage, condition)
  function picker(key, label, options, choose) {
    const wrap = el('div', undefined, 'inv-picker'), words = el('span'), glyph = el('span', undefined, 'inv-glyph inv-glyph-chevron'), list = el('div', undefined, 'inv-list');
    const toggle = button('', () => toggleList(toggle, list), 'inv-target');
    glyph.setAttribute('aria-hidden', 'true'); toggle.append(words, glyph); toggle.dataset[key] = '';
    toggle.setAttribute('aria-haspopup', 'listbox'); toggle.setAttribute('aria-expanded', 'false');
    list.hidden = true; list.setAttribute('role', 'listbox'); list.setAttribute('aria-label', label);
    const buttons = options.map(([value, name]) => { const o = button(name, () => {}); o.setAttribute('role', 'option'); o.value = value; o.dataset.option = `${key}:${value}`; return o; });
    listPicker(toggle, list, buttons, o => choose(o.value));
    wrap.addEventListener('keydown', e => { if (e.key === 'Escape' && !list.hidden) { e.preventDefault(); toggleList(toggle, list); toggle.focus(); } });
    wrap.append(toggle, list);
    return {wrap, paint: (value, text) => { words.textContent = text; buttons.forEach(o => o.setAttribute('aria-selected', String(o.value === value))); }};
  }
  function showReview(piece) {
    active = piece; const out = node('review'); out.replaceChildren();
    if (!piece) { out.append(emptyState('Take a picture or add a saved photo to begin.')); setView('capture'); return; }
    setView('review');
    const position = `Piece ${queue.indexOf(piece) + 1} of ${queue.length}`;
    const c = piece.candidates[piece.index];
    const headRow = el('div', undefined, 'inv-review-head');
    if (piece.pending) { headRow.append(el('h2', position), el('span', 'Recognizing', 'inv-review-sub')); out.append(headRow, tile(null, 'Piece', null, 'inv-big'), button('Delete picture', () => remove(piece), 'inv-link inv-link-muted')); return; }
    if (!c) {
      const banner = el('p', piece.error || 'Nothing identified · try another photo', 'inv-banner');
      const retake = button('Retake', () => { remove(piece); node('file').click(); }, 'btn inv-primary');
      headRow.append(el('h2', position), el('span', 'Not recognised', 'inv-review-sub'));
      out.append(headRow, tile(piece.photo, 'Your photo', null, 'inv-big inv-own'), banner, retake, button('Delete picture', () => remove(piece), 'inv-link inv-link-muted'));
      return;
    }
    lookup(piece);   // before drawing: a new question clears the old answer
    const colour = colours.find(r=>r.color_id===piece.colour);
    const shown = () => shownFor(piece);
    const pickChip = (key, set) => value => { set(value); piece.status = 'review'; piece.stale = ''; rerender(piece); renderQueue(); within(node('review')).find(n => n.dataset?.[key] !== undefined)?.focus(); };
    const storagePicker = picker('targetStorage', 'Places', [['', 'No storage yet'], ...storages.map(s => [s.id, s.name])], pickChip('targetStorage', v => { if (piece.own) piece.storage = v; else chipStorage = v; }));
    const conditionPicker = picker('targetCondition', 'Condition', [['U', 'Used'], ['N', 'New']], pickChip('targetCondition', v => { if (piece.own) piece.condition = v; else condition = v; }));
    const paintChips = () => {
      const v = shown(), name = storages.find(s => s.id === v.storage)?.name;
      storagePicker.paint(v.storage, name ? `Into ${name}` : 'No storage yet'); conditionPicker.paint(v.condition, v.condition === 'N' ? 'New' : 'Used');
    };
    paintChips();
    const targets = el('div', undefined, 'inv-targets'); targets.append(storagePicker.wrap, conditionPicker.wrap);
    let banner = null;
    if (piece.stale) { banner = el('p', piece.stale, 'inv-banner'); banner.setAttribute('role', 'alert'); banner.setAttribute('tabindex', '-1'); banner.dataset.stale = ''; }
    const best = el('div', undefined, 'inv-best'); best.append(el('span', 'Reference · best match', 'lbl'), candidateTile(c,piece.colour));
    const photo = el('div', undefined, 'inv-photo'); photo.append(el('span', 'Your photo', 'lbl'), tile(piece.photo, 'Your photo', null, 'inv-own'));
    const reference = el('div', undefined, 'scan-reference'); reference.append(best, photo);
    const meta = el('div', undefined, 'inv-part-meta'); meta.append(el('h3', partName(c.name)), el('div', `${c.item_no} · ${colour ? colour.name : 'Choose a colour'} · ${c.score.toFixed(2)} match`, 'mono inv-part-sub'));
    headRow.append(el('h2', position), el('span', 'Confirm the part, then pick the colour', 'inv-review-sub'));
    out.append(headRow, targets, ...(banner ? [banner] : []), reference, meta);
    const owned=c.owned_summary;
    if(owned){
      let line=owned.text;
      if(!figure(c)){if(owned.total===0)line='You have none of this part.';else if(owned.colours?.length===1&&!line.includes(' in 1 colour'))line=line.replace(/^You have [\d.,]*\d/,'$& in 1 colour');}
      const box=el('p',line,'inv-owned');if(owned.needed_count){const a=el('a',`Fills a gap in ${owned.needed_count} ${owned.needed_count===1?'copy':'copies'} · Matchmaker`,'inv-owned-need');a.href='/workbench/matcher';box.append(' · ',a);}out.append(box);}
    const pickColour = id => { piece.colour = id; piece.touched = true; piece.stale = ''; piece.status = 'review'; showReview(piece); renderQueue(); };
    const swatchRow = el('div', undefined, 'inv-swatch-row');
    swatchRow.append(...quickColours(owned, piece.colour).map(r => swatchButton(r, r.color_id === piece.colour, () => pickColour(r.color_id))));
    const choices=listControls(colours,r=>swatchButton(r,r.color_id===piece.colour,()=>pickColour(r.color_id)),'colours');
    choices.hidden = true;
    const more = button('More colours', () => { piece.touched = true; choices.hidden = !choices.hidden; more.setAttribute('aria-expanded', String(!choices.hidden)); }, 'inv-link inv-more-colours');
    more.setAttribute('aria-expanded', 'false'); more.dataset.moreColours = '';
    const colourBlock = el('div', undefined, 'inv-stack'); const colourHead = el('div', undefined, 'inv-split'); colourHead.append(el('h3', 'Colour · you choose', 'lbl'));
    if (colour && piece.known?.single === piece.colour) {
      const change = button('Change', () => { choices.hidden = !choices.hidden; change.setAttribute('aria-expanded', String(!choices.hidden)); piece.touched = true; }, 'inv-change');
      change.setAttribute('aria-expanded', 'false'); change.dataset.change = '';
      swatchRow.replaceChildren(swatchButton(colour, true, () => pickColour(colour.color_id)), change);
      colourBlock.append(colourHead, swatchRow, el('p', 'The only colour in the catalogue for this part.', 'inv-only'), choices);
    } else { colourHead.append(more); colourBlock.append(colourHead, swatchRow, choices); }
    const rows = piece.existing?.rows || [];
    const target = () => {
      const row = rows.find(r => r.stock_id === piece.into), id = row ? row.storage_id : shown().storage;
      if (id == null || id === '') return '';
      const name = row ? row.storage : storages.find(s => s.id === String(id))?.name;
      return name ? [name, locationOf(id)].filter(Boolean).join(' · ') : '';
    };
    const confirmText=()=>{
      if(!colour)return 'Choose a colour';
      const to=target();
      return (to?`Confirm · ${piece.quantity} to ${to}`:`Confirm · ${colour.name} ×${piece.quantity}`)+(piece.sticker?' · sticker':'');
    };
    const confirm=button(confirmText(),()=>{const v=shown();Object.assign(piece,{storage:v.storage,condition:v.condition,own:true,status:'verified',stale:''});renderQueue();const next=queue.find(p=>p.status==='review');showReview(next || piece);});confirm.disabled=!colour;confirm.className='btn inv-primary inv-confirm';confirm.dataset.confirm='';
    let places = null;
    if (rows.length) {
      const title = el('h3', `You have ${piece.existing.total} in ${rows.length} ${rows.length === 1 ? 'place' : 'places'}`, 'lbl'), group = el('div', undefined, 'inv-places'), labels = [];
      title.id = 'inv-places-title'; group.setAttribute('role', 'radiogroup'); group.setAttribute('aria-labelledby', title.id);
      const entries = [...rows.map(r => ({into: r.stock_id, name: r.storage || 'Not stored', small: [r.storage && locationOf(r.storage_id), r.lot && `lot ${r.lot}`].filter(Boolean).join(' · '), quantity: r.quantity})), {into: null, name: 'New place'}];
      for (const entry of entries) {
        const label = el('label'), input = el('input', undefined, 'inv-visually-hidden'), ring = el('i'), words = el('span', entry.name);
        input.type = 'radio'; input.name = 'inv-place'; input.checked = piece.into === entry.into; input.dataset.place = entry.into ?? 'new';
        label.className = input.checked ? 'on' : ''; ring.setAttribute('aria-hidden', 'true');
        if (entry.small) words.append(el('small', entry.small));
        label.append(input, ring, words); if (entry.quantity != null) label.append(el('em', String(entry.quantity)));
        input.addEventListener('change', () => {
          piece.into = entry.into; piece.status = 'review'; piece.stale = ''; if (banner) banner.hidden = true;
          labels.forEach(l => { l.className = l === label ? 'on' : ''; });
          confirm.textContent = confirmText();
          renderQueue();
        });
        labels.push(label);
      }
      group.append(...labels);
      places = el('div', undefined, 'inv-stack'); places.append(title, group);
    }
    // #201: the print on a part is a clue to the set that only the person can read; the sticker itself is chosen on the lot page after saving
    const sticker = el('label', undefined, 'inv-switch-row'), toggle = el('span', undefined, 'sw' + (piece.sticker === true ? ' on' : '')), box = el('input');
    box.type = 'checkbox'; box.setAttribute('role', 'switch'); box.checked = piece.sticker === true; box.dataset.sticker = '';
    box.addEventListener('change', () => { piece.sticker = box.checked; toggle.classList.toggle('on', box.checked); confirm.textContent = confirmText(); renderResults(); });
    toggle.append(box);
    sticker.append(toggle, el('span', 'Has a sticker', 'inv-switch-title'));
    let wasVerified = piece.status === 'verified';
    const qtyRow = el('div', undefined, 'inv-qty-row'); qtyRow.append(quantityStepper(piece, () => { if (wasVerified) { wasVerified = false; rerender(piece); } else confirm.textContent = confirmText(); }), sticker);
    const links = el('div', undefined, 'inv-split'); links.append(button('Delete picture',()=>remove(piece),'inv-link inv-link-muted'), el('span','Enter · confirm · 1 to 9 · choose a candidate','mono inv-note'));
    const alternatives=piece.candidates.map((candidate,i)=>({...candidate,index:i})).filter(c=>c.index!==piece.index);
    if (alternatives.length) {
      const block = el('div', undefined, 'inv-stack'); block.append(el('h3', 'Other possibilities', 'lbl'));
      block.append(listControls(alternatives,candidate=>{const b=button('',()=>{resetChoice(piece,candidate.index);showReview(piece);renderQueue();});b.className='scan-alternative';b.dataset.alternative=candidate.index;const identity=el('span',undefined,'inv-grow');identity.append(el('span',partName(candidate.name),'inv-name'),el('span',`${candidate.index+1} · ${candidate.item_no}`,'mono inv-note'));b.append(tile(image(candidate),candidate.name,candidate.item_no,'',false,'No picture'),identity,el('span',candidate.score.toFixed(2),'mono inv-score'));return b;},'possibilities','score'));
      out.append(block);
    }
    out.append(colourBlock, ...(places ? [places] : []), qtyRow, confirm, links);
  }
  function drop(piece) {const at=queue.indexOf(piece);if(at<0)return false;queue.splice(at,1);URL.revokeObjectURL(piece.photo);piece.asking?.abort();release(piece);return true;}
  function release(piece) {if(pendingPiece!==piece)return;piece.abort?.abort();pendingPiece=null;node('capture').disabled=false;}
  function remove(piece) {if(!drop(piece))return;showReview(queue.find(p=>p.status==='review'));renderQueue();}
  function clearChips() {chipStorage='';condition='U';}
  function emptyQueue() {queue.slice().forEach(drop);clearChips();showReview(null);renderQueue();}
  function identity(piece) {
    const c=piece.candidates[piece.index], colour=colours.find(r=>r.color_id===piece.colour), box=el('div',undefined,'identity');
    box.append(el('span',`Piece ${queue.indexOf(piece)+1}${c?.item_no ? ' · ' + c.item_no : ''}`,'mono inv-note'),el('span',c?.name ? partName(c.name) : (piece.pending ? 'Recognizing' : (piece.error || 'Unidentified')),'inv-name'));
    if (colour) box.append(chip(colour)); else if (piece.pending) box.append(el('span', 'being read', 'inv-being-read')); return box;
  }
  function queueRow(piece) {
    const c=piece.candidates[piece.index], r=button('',()=>showReview(piece),'scan-row'), wrap=el('div',undefined,'inv-queue-row');
    r.append(candidateTile(c,piece.colour,'',false),identity(piece),statusTag(piece));
    const del=button('',()=>remove(piece),'inv-delete');del.setAttribute('aria-label',`Delete piece ${queue.indexOf(piece)+1}`);wrap.append(r,del);return wrap;
  }
  function resultRow(piece, label) {
    const c=piece.candidates[piece.index], colour=colours.find(r=>r.color_id===piece.colour), r=el('div',undefined,'scan-row'), box=el('div',undefined,'identity'), meta=el('div',undefined,'inv-result-meta-row');
    box.append(el('span',c?.name ? partName(c.name) : 'Unidentified','inv-name'));
    if(colour)meta.append(chip(colour));
    meta.append(el('span',`${c?.item_no ? c.item_no + ' · ' : ''}×${piece.quantity}${piece.sticker?' · sticker':''}`,'mono inv-result-meta'));
    box.append(meta);r.append(candidateTile(c,piece.colour),box);if(label)r.append(el('span',label,'tag'));return r;
  }
  function renderResults() {
    const done = queue.filter(p => p.status === 'verified');
    node('results-total').textContent = done.length; node('results-count').textContent = done.length;
    node('results-list').replaceChildren(...(done.length ? done.map(p => resultRow(p, 'Confirmed')) : [emptyState('Nothing confirmed yet · confirm a piece to add it here')]));
  }
  function renderQueue() {
    node('total').textContent=queue.length;node('queue-count').textContent=queue.length;node('queue').replaceChildren();node('chips').replaceChildren();
    node('slot').textContent=`Piece ${queue.length+1}`;
    const q=node('search').value.toLowerCase();
    const pieces=queue.filter(p=>(!queueFilter||p.status===queueFilter)&&JSON.stringify(p.candidates).toLowerCase().includes(q));
    if(queueSort==='name'&&queue.length>3)pieces.sort((a,b)=>(a.candidates[a.index]?.name||'').localeCompare(b.candidates[b.index]?.name||''));
    if(node('search').value)node('chips').append(button(`${node('search').value} ×`,()=>{node('search').value='';renderQueue();}));
    if(queueFilter)node('chips').append(button(`${STATUS[queueFilter][0]} ×`,()=>setQueueFilter('')));
    node('toolbar').hidden=queue.length<4;node('queue-actions').hidden=!queue.length;
    node('count').textContent=queue.length>3?`${pieces.length} pieces`:'';
    if(!queue.length){node('queue').append(emptyState('No pieces queued · take a picture or add a saved photo'));}
    else if(!pieces.length){node('queue').append(emptyState('No pieces match · clear the search or filter'));}
    else node('queue').append(...pieces.map(queueRow));
    renderResults();
  }
  function setQueueFilter(value) {queueFilter=value;pressed(all('[data-filter]'),'filter',value);renderQueue();}
  async function request(path, body, signal) {
    try { return await window.BrickRequest.send(root.dataset.url+'/'+path, body, {csrf: root.dataset.csrf, signal, task: 'once'}); }
    catch (error) {
      if(error.data?.unresolved?.length){const link=el('a','To check · Tools & Admin → Unresolved figures');link.href='/manage/unresolved';node('unresolved').replaceChildren(link);}
      throw error;
    }
  }
  const failure = error => window.BrickRequest.say(error, 'once');
  async function detect(file, taken) {
    if(blocked())return;
    if(queue.length>=6){message('Queue full · review or remove a piece','error');return;}
    const piece={photo:URL.createObjectURL(file),candidates:[],index:0,colour:null,quantity:1,status:'review',pending:true,known:null,existing:null,into:null,asked:'',touched:false,stale:'',abort:typeof AbortController==='function'?new AbortController():null};queue.push(piece);pendingPiece=piece;const added=taken?`Photo ${queue.length} added to the queue`:'',waiting=taken?`${added} · identifying…`:'Identifying piece…';message(waiting);node('capture').disabled=true;renderQueue();showReview(piece);
    try {const form=new FormData();form.append('file',file);form.append('endpoint',endpoint);const reply=await request('detect',form,piece.abort?.signal);if(!queue.includes(piece))return;piece.candidates=reply.candidates;piece.token=reply.token;message(active!==piece?added:(taken?`${added} · choose a colour, then confirm`:'Choose a colour, then confirm'));if(reply.unresolved.length){const link=el('a','To check · Tools & Admin → Unresolved figures');link.href='/manage/unresolved';node('message').append(link);} }
    catch(e){if(queue.includes(piece)){piece.status='error';piece.error=failure(e);message(piece.error,'error');}}
    finally {piece.pending=false;release(piece);if(queue.includes(piece)){if(active===piece){const view=root.dataset.view;showReview(piece);if(view!=='review')setView(view);}}else if(!pendingPiece&&node('message').textContent===waiting)message('');renderQueue();}
  }
  function pickCamera(id, label) { cameraId = id; node('camera-label').textContent = label; }
  function listPicker(toggle, list, options, choose) {
    list.replaceChildren(...options);
    for (const o of options) o.addEventListener('click', () => { choose(o); list.hidden = true; toggle.setAttribute('aria-expanded', 'false'); });
  }
  function toggleList(toggle, list) { list.hidden = !list.hidden; toggle.setAttribute('aria-expanded', String(!list.hidden)); }
  async function cameras() {
    const seen=messages;
    const devices=await navigator.mediaDevices.enumerateDevices();let selected=cameraId;try{selected=selected||localStorage.getItem('bw-camera')||'';}catch(e){}
    const inputs=devices.filter(d=>d.kind==='videoinput');
    const options=inputs.map((d,i)=>{const o=button(d.label||`Camera ${i+1}`,()=>{});o.setAttribute('role','option');o.value=d.deviceId;return o;});
    listPicker(node('camera'),node('camera-list'),options,o=>{pickCamera(o.value,o.textContent);try{localStorage.setItem('bw-camera',o.value);}catch(e){}start();});
    const chosen=options.find(o=>o.value===selected)||options[0];
    if(chosen)pickCamera(chosen.value,chosen.textContent);else{pickCamera('','No camera');if(messages===seen)message('No camera · add a saved photo','error');}
  }
  function captureLabel() { node('capture').textContent = stream?.active ? 'Take picture' : 'Enable camera'; }
  async function start() {
    const call=++startCall,seen=messages;let mine=null;
    try {
      if(stream){stream.getTracks().forEach(t=>t.stop());stream=null;}
      const id=cameraId;
      mine=await navigator.mediaDevices.getUserMedia({video:id?{deviceId:{exact:id}}:{facingMode:'environment'},audio:false});
      if(call!==startCall){mine.getTracks().forEach(t=>t.stop());return;}
      stream=mine;node('video').srcObject=mine;
      const used=mine.getVideoTracks?.()[0]?.getSettings?.().deviceId;if(used)cameraId=used;
      await cameras();if(messages===seen)message('Place one piece inside the guide');   // never over a notice from a capture
    } catch(e) {
      if(mine)mine.getTracks().forEach(t=>t.stop());
      if(call===startCall){stream=null;message('No camera · allow camera access or add a saved photo','error');}
    }
    if(call===startCall)captureLabel();
  }
  let grabbing=false;   // the frame is being encoded: a second press must not start another one
  function capture() {if(grabbing||blocked())return;if(!stream?.active){message('No camera · start the camera or add a saved photo','error');return;}if(!node('video').videoWidth){message('The camera is starting · try again','error');return;}const canvas=el('canvas');canvas.width=node('video').videoWidth;canvas.height=node('video').videoHeight;canvas.getContext('2d').drawImage(node('video'),0,0);grabbing=true;canvas.toBlob(blob=>{grabbing=false;if(blob)detect(blob,true);else message('This photo could not be read','error');},'image/jpeg',.9);}
  const lotName = () => node('new-fields').hidden ? (all('[data-lot-option]').find(o => o.dataset.value === lotId)?.dataset.name || '') : node('lot-name').value;
  const amount = pieces => pieces.reduce((n,p)=>n+p.quantity,0);
  const storageName = id => storages.find(s => s.id === String(id))?.name || '';
  // the storage a piece will lie in: its target row's, else its own, else the new lot's
  const goesTo = (p, fresh) => p.into != null ? (p.existing?.rows?.find(r => r.stock_id === p.into)?.storage || '') : storageName(p.storage || (fresh ? storageId : ''));
  function goesSentence(fresh){
    const free=batchPieces.filter(p=>p.into==null), a=amount(free), b=amount(batchPieces)-a;
    if(!a)return `Every piece keeps its own place, so ${fresh?'the new lot would be empty':'nothing goes to this lot'}.`;
    if(!fresh&&(!b||!lotId))return '';
    const places=new Set(free.map(p=>goesTo(p,fresh))), where=fresh&&places.size===1?[...places][0]:'';
    const first=`${a} ${a===1?'piece goes':'pieces go'} to ${fresh?'the new lot':lotName()}${where?` in ${where}`:''}.`;
    return b?`${first} The other ${b} ${b===1?'keeps its own place':'keep their own place'}.`:first;
  }
  function pickStorage(id){storageId=id;node('storage-label').textContent=storageName(id)||'Not stored';}
  function pickPlace(id,name){placeId=id;node('lot-place-label').textContent=name;}
  function batchLabel(){
    node('cancel').disabled=saving;
    const qty=amount(batchPieces), free=amount(batchPieces.filter(p=>p.into==null)), lot=destination==='lot', fresh=!node('new-fields').hidden;
    node('save').textContent=lot?(fresh?`Add ${qty} ${qty===1?'piece':'pieces'}`:`Add ${free} to ${lotName()||'lot'}`):`Add ${qty} to loose parts`;
    node('lot-fields').hidden=!lot;pressed(all('[data-dest]'),'dest',destination);pressed(all('[data-condition]'),'condition',condition);
    node('lot-existing').hidden=fresh;node('new-lot').textContent=fresh?'Choose an existing lot':'New lot';node('new-lot').setAttribute('aria-expanded',String(fresh));
    const sentence=lot?goesSentence(fresh):'';
    node('lot-goes').textContent=sentence;node('lot-goes').hidden=!sentence;
    batchTargets.forEach(([p,n])=>{n.textContent=goesTo(p,lot&&fresh)||'Not stored';});
    node('save').disabled=saving || (lot && (!free || (fresh?!node('lot-name').value.trim():!lotId)));
  }
  let beforeSheet = null;   // the conditions as they were when the last step opened; Cancel brings them back
  function restoreConditions(){
    if(!beforeSheet)return;
    const old=beforeSheet;beforeSheet=null;
    if(old.condition===condition&&old.pieces.every(([p,value])=>p.condition===value))return;
    condition=old.condition;old.pieces.forEach(([p,value])=>{p.condition=value;});
  }
  function openBatch(){
    if(saving)return;
    batchPieces=queue.filter(p=>p.status==='verified');
    if(!batchPieces.length){message('Confirm a piece and choose a colour first','error');return;}
    const total=batchPieces.reduce((n,p)=>n+p.quantity,0);node('batch-title').textContent=`Add ${total} ${total===1?'piece':'pieces'} to loose stock?`;
    const left=queue.length-batchPieces.length;node('left-out').textContent=left?`${left} uncertain ${left===1?'piece is':'pieces are'} left out`:'';
    batchTargets=batchPieces.map(p=>[p,el('span',undefined,'inv-to')]);
    node('batch-rows').replaceChildren(...batchTargets.map(([p,to])=>{const row=resultRow(p);row.append(to);return row;}));
    if(!storagePicked)pickStorage(chipStorage);
    node('batch-error').textContent='';node('batch-error').hidden=true;batchLabel();beforeSheet={condition,pieces:batchPieces.map(p=>[p,p.condition])};node('batch').showModal();
  }
  node('results').addEventListener('click',openBatch);
  function bindLotOption(o){o.addEventListener('click',()=>{lotId=o.dataset.value;node('lot-label').textContent=o.textContent;node('lot-list').hidden=true;node('lot').setAttribute('aria-expanded','false');batchLabel();});}
  function addLotOption(lot, quantity){
    const o=el('button',`${lot.name} · ${lot.created_date || 'Date unknown'} · ${quantity} parts`);o.type='button';o.setAttribute('role','option');o.dataset.lotOption='';o.dataset.value=lot.id;o.dataset.name=lot.name;bindLotOption(o);node('lot-list').append(o);
  }
  function resetNewLot(){['lot-name','note','lot-price','lot-date'].forEach(k=>{node(k).value='';});pickPlace('','Not set');storagePicked=false;pickStorage('');node('new-fields').hidden=true;}
  function newLot(){
    const price=node('lot-price').value.trim();
    return {name:node('lot-name').value,note:node('note').value,price:price||null,currency:price?root.dataset.currency||null:null,date:node('lot-date').value||null,place_id:placeId||null,storage_id:storageId||null};
  }
  node('save').addEventListener('click',async()=>{
    if(saving)return;
    const sending=batchPieces.slice(), lot=destination==='lot', fresh=lot&&!node('new-fields').hidden, quantity=amount(sending.filter(p=>p.into==null));
    saving=true;batchLabel();
    try{
      const data=await request('save',{pieces:sending.map(p=>({token:p.token,chosen:{...p.candidates[p.index],color_id:p.colour,quantity:p.quantity,sticker:p.sticker===true,condition:p.condition,...(p.into!=null?{into:p.into}:p.storage?{storage_id:p.storage}:{})}})),destination:lot?'lot':'loose',condition,keep_photos:node('keep').checked,lot_id:lot&&!fresh?lotId:null,new_lot:fresh?newLot():null});
      beforeSheet=null;receipt=data.event;sending.forEach(drop);
      if(fresh&&data.lot)addLotOption(data.lot,quantity);
      resetNewLot();   // also after a save to loose parts or an old lot: half-filled fields belong to this batch
      saving=false;node('batch').close();node('undo').hidden=false;message(data.message,'success');clearChips();showReview(null);renderQueue();
    }catch(e){
      const stale=e.data?.stale, affected=stale?sending.filter(p=>p.into!=null&&String(p.into)===String(stale.stock_id)&&queue.includes(p)):[];
      if(affected.length){   // that row changed: those pieces go back to review, with the reason on their cards
        const reason=failure(e);
        affected.forEach(p=>Object.assign(p,{stale:reason,status:'review',into:null,existing:null,asked:''}));
        beforeSheet=null;saving=false;toStale=true;node('batch').close();showReview(affected[0]);renderQueue();
        within(node('review')).find(n=>n.dataset?.stale!==undefined)?.focus();
      }else{message(failure(e),'error');node('batch-error').textContent=failure(e);node('batch-error').hidden=false;}
    }
    finally{saving=false;batchLabel();}
  });
  node('undo').addEventListener('click',async()=>{if(undoing)return;undoing=true;node('undo').disabled=true;try{const data=await request('undo',{event:receipt});message(data.message,'success');node('undo').hidden=true;}catch(e){message(failure(e),'error');}finally{undoing=false;node('undo').disabled=false;}});
  node('cancel').addEventListener('click',()=>{if(!saving)node('batch').close();});node('batch').addEventListener('cancel',e=>{if(saving)e.preventDefault();});node('batch').addEventListener('close',()=>{restoreConditions();if(toStale)toStale=false;else node('results').focus();});
  node('new-lot').addEventListener('click',()=>{node('new-fields').hidden=!node('new-fields').hidden;batchLabel();});
  all('[data-dest]').forEach(n=>n.addEventListener('click',()=>{destination=n.dataset.dest;batchLabel();}));
  all('[data-condition]').forEach(n=>n.addEventListener('click',()=>{
    condition=n.dataset.condition;batchPieces.forEach(p=>{if(p.into==null)p.condition=condition;});batchLabel();   // a piece that goes onto a row keeps that row's condition; the card behind the sheet stays as it is, or it would lose its chosen place
  }));
  all('[data-endpoint]').forEach(n=>n.addEventListener('click',()=>{endpoint=n.dataset.endpoint;pressed(all('[data-endpoint]'),'endpoint',endpoint);}));
  all('[data-filter]').forEach(n=>n.addEventListener('click',()=>setQueueFilter(n.dataset.filter)));
  all('[data-sort]').forEach(n=>n.addEventListener('click',()=>{queueSort=n.dataset.sort;pressed(all('[data-sort]'),'sort',queueSort);renderQueue();}));
  node('lot').addEventListener('click',()=>toggleList(node('lot'),node('lot-list')));
  all('[data-lot-option]').forEach(bindLotOption);
  node('storage').addEventListener('click',()=>toggleList(node('storage'),node('storage-list')));
  all('[data-storage-option]').forEach(o=>o.addEventListener('click',()=>{storagePicked=true;pickStorage(o.dataset.value);node('storage-list').hidden=true;node('storage').setAttribute('aria-expanded','false');batchLabel();}));
  node('lot-place').addEventListener('click',()=>toggleList(node('lot-place'),node('lot-place-list')));
  all('[data-lot-place-option]').forEach(o=>o.addEventListener('click',()=>{pickPlace(o.dataset.value,o.dataset.name);node('lot-place-list').hidden=true;node('lot-place').setAttribute('aria-expanded','false');}));
  node('price-sign').textContent={EUR:'€',USD:'$',GBP:'£'}[root.dataset.currency]||root.dataset.currency||'';
  node('lot-name').addEventListener('input',batchLabel);
  all('[data-tab]').forEach(n=>n.addEventListener('click',()=>{setView(n.dataset.tab);renderQueue();}));
  node('search').addEventListener('input',renderQueue);
  node('start-review').addEventListener('click',()=>showReview(queue.find(p=>p.status==='review')||queue[0]));
  node('empty-queue').addEventListener('click',emptyQueue);
  node('camera').addEventListener('click',()=>toggleList(node('camera'),node('camera-list')));
  node('capture').addEventListener('click',()=>stream?.active?capture():start());node('file').addEventListener('change',()=>{const file=node('file').files[0];if(file)detect(file);node('file').value='';});
  node('drop').addEventListener('dragover',e=>{e.preventDefault();node('drop').classList.add('scan-drop');});node('drop').addEventListener('dragleave',()=>node('drop').classList.remove('scan-drop'));node('drop').addEventListener('drop',e=>{e.preventDefault();node('drop').classList.remove('scan-drop');if(e.dataTransfer.files[0])detect(e.dataTransfer.files[0]);});
  document.addEventListener('keydown',e=>{if(['INPUT','SELECT','TEXTAREA'].includes(document.activeElement?.tagName)||node('batch').open)return;const pageFocus=!document.activeElement||document.activeElement.tagName==='BODY'||document.activeElement===node('review');if(e.code==='Space'&&pageFocus){e.preventDefault();capture();}else if(e.key==='Enter'&&pageFocus&&reviewVisible()&&active?.colour!=null){e.preventDefault();node('review').querySelector('[data-confirm]')?.click();}else if(/^[1-9]$/.test(e.key)&&active&&queue.includes(active)&&!active.pending&&reviewVisible()&&active.candidates[Number(e.key)-1]&&Number(e.key)-1!==active.index){resetChoice(active,Number(e.key)-1);showReview(active);renderQueue();}});
  window.addEventListener('pagehide',()=>{startCall++;if(stream){stream.getTracks().forEach(t=>t.stop());stream=null;}captureLabel();});
  if(navigator.mediaDevices){const seenFirst=messages;cameras().catch(()=>{if(messages===seenFirst)message('No camera · add a saved photo','error');});navigator.mediaDevices.addEventListener?.('devicechange',()=>cameras().catch(()=>{}));}else message('No camera · add a saved photo','error');
  captureLabel();renderQueue();
})();
