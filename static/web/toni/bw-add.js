/* Add proposals stay in this page; only the explicit confirm sends collection writes. */
(() => {
 'use strict';
 const words = n => `${n} ${n === 1 ? 'item' : 'items'}`;
 const ink = rgb => window.BrickRequest.ink(rgb) || 'var(--tw-text)';
 const filterRows = (rows, query, type, sort) => rows.filter(r => `${r.label || r.number} ${r.name}`.toLowerCase().includes(query.toLowerCase()) &&
  (!type || (type === 'duplicates' ? r.owned || r.wished || r.batchDuplicate : r.kind === type))).sort((a, b) => String(sort === 'name' ? a.name : a.number || a.label).localeCompare(String(sort === 'name' ? b.name : b.number || b.label)));
 // #1796: a long file name loses its middle; the start and the end, with the extension, stay.
 const cutName = (name, max = 30) => {
  const chars = [...name], dot = chars.lastIndexOf('.');
  if (chars.length <= max) return name;
  const end = Math.min(Math.max(9, dot > 0 ? chars.length - dot : 0), max - 2);
  return `${chars.slice(0, max - 1 - end).join('')}…${chars.slice(-end).join('')}`;
 };
 const chosenState = (mode, files) => ({
  line: !files.length ? `No ${mode} chosen yet` : mode === 'file' ? files[0].name : '1 photo chosen',
  label: `Review the ${mode}`, disabled: !files.length});
 // #1794: the words of a kind in the line and on the button of a search without a result.
 const KIND_WORDS = {set:['set','sets'], minifigure:['minifigure','minifigures'], part:['part','parts'], instructions:['instruction','instructions'],
  box:['box','boxes'], gear:['gear item','gear'], book:['book','books'], catalog:['catalog','catalogs']};
 const noMatch = (kind, query, others) => others.length ? `No ${KIND_WORDS[kind][0]} matches “${query}”.` : `Nothing matches “${query}”.`;
 // A line that waits for "another or skip"; an unknown number (offers) has a choice of its own.
 const needsChoice = r => Boolean(!r.decision && !r.offers && !r.follower && (r.owned || r.wished || r.batchDuplicate));
 const CURRENCY_SIGNS = {EUR:'€', USD:'$', GBP:'£'};
 const splitMoney = (units, places, currency) => {
  const code = String(currency || '').trim().toUpperCase();
  const prefix = CURRENCY_SIGNS[code] || (code ? code + ' ' : '');
  const digits = units.toString().padStart(places + 1, '0');
  return `${prefix}${digits.slice(0, -places).replace(/\B(?=(\d{3})+(?!\d))/g, ',')}.${digits.slice(-places)}`;
 };
 const splitPrice = (price, copies, currency) => {
  const text = String(price ?? '').trim();
  if (!/^([0-9]{1,12}(\.[0-9]{0,8})?|\.[0-9]{1,8})$/.test(text) || !Number.isInteger(copies) || copies < 1) return '';
  const dot = text.indexOf('.'), dec = dot === -1 ? '' : text.slice(dot + 1), places = Math.max(2, dec.length);
  const units = BigInt((dot === -1 ? text : text.slice(0, dot)) + dec.padEnd(places, '0'));
  const n = BigInt(copies), low = units / n, odd = Number(units % n);
  if (low < 10n ** BigInt(places - 2)) return '';   // under a cent each: the server refuses it
  const setWord = k => `${k} ${k === 1 ? 'set' : 'sets'}`;
  return odd ? `Split evenly: ${splitMoney(low + 1n, places, currency)} for ${setWord(odd)} and ${splitMoney(low, places, currency)} for ${setWord(copies - odd)}. You can change the price of one set later on its page.` : `Split evenly: ${splitMoney(low, places, currency)} for each set.`;
 };
 window.BrickAdd = {words, ink, filterRows, cutName, chosenState, noMatch, needsChoice, splitPrice};
 const root = document.querySelector('#bw-add');
 if (!root) return;
 const $ = name => root.querySelector(`[data-${name}]`);
 const {el, send, read, say} = window.BrickRequest;
 const colours = JSON.parse(root.dataset.colours);
 const value = name => root.querySelector(`input[name="${name}"]:checked`).value;
 // #1786: the one message line stands in its own place; a failed Review or Add moves it directly above the bar with the pressed button.
 const messageLine = $('message'), messageHome = messageLine.parentElement, messageNext = messageLine.nextElementSibling;
 const message = (text, bar) => {
  if (bar) bar.before(messageLine);
  else if (messageLine.parentElement !== messageHome) messageHome.insertBefore(messageLine, messageNext);
  messageLine.textContent = text;
 };
 let queued = [], proposal = null, rows = [], token = '', candidate = null, batch = null, busy = false, searchTimer, searchVersion = 0, jobTimer, monitors = [];
 let searchingTimer, scanHook = null;
 // #1794: the review survives a reload. One key holds the request key, the signed rows, the choices and whether Add was pressed without a reply;
 // never a photo or a file. Storage that is full or blocked keeps nothing, and Add works as before.
 const KEPT = 'bw-add-review';
 const SEARCH_KEPT = 'bw-add-search';
 const NO_RESOLVED = 'No resolved items · check the unresolved lines';
 const OPEN_WAITING_TEXT = 'The set is not in this review yet. Add or discard the review first, then the set is put in.';
 const OPEN_ALREADY_OTHER_WHERE = 'This set is already in the review · change Where on its row';
 const QUEUED_KEYS = ['item_id', 'from_set', 'kind', 'number', 'color_id', 'quantity'];
 const openItemRaw = root.dataset.openItem || '';
 const openItemId = /^\d+$/.test(openItemRaw) ? Number(openItemRaw) : null;
 const openWhere = root.dataset.openWhere === 'wishlist' || root.dataset.openWhere === 'owned' ? root.dataset.openWhere : null;
 const hasOpenItem = openItemId !== null && openWhere !== null;
 let openWaiting = hasOpenItem;
 let kept = null;
 const stripUrl = () => {try {window.history?.replaceState?.(null, '', root.dataset.url);} catch (_) {}};
 const forgetSearch = () => {try {window.sessionStorage?.removeItem(SEARCH_KEPT);} catch (_) {}};
 const saveSearch = () => {
  try {window.sessionStorage?.setItem(SEARCH_KEPT, JSON.stringify({q:$('search').value, type:value('type'), where:value('where'), list:$('wishlist-target')?.value, sort:$('sort').value, queued}));} catch (_) {}
  try {window.history?.replaceState?.(null, '', root.dataset.url + '?back=search');} catch (_) {}
 };
 const cleanQueued = raw => {
  if (!Array.isArray(raw)) return [];
  const out = [];
  for (const item of raw.slice(0, 500)) {
   if (!item || typeof item !== 'object' || Array.isArray(item)) continue;
   if (!Number.isInteger(item.item_id) && !Number.isInteger(item.from_set)) continue;
   const entry = {};
   QUEUED_KEYS.forEach(k => {if (Object.prototype.hasOwnProperty.call(item, k)) entry[k] = item[k];});
   out.push(entry);
  }
  return out;
 };
 const readSearch = () => {
  let saved = null;
  try {saved = JSON.parse(window.sessionStorage?.getItem(SEARCH_KEPT));} catch (_) {return null;}
  if (!saved || typeof saved !== 'object' || Array.isArray(saved)) return null;
  const types = [...root.querySelectorAll('input[name=type]')].map(r => r.value);
  const wheres = [...root.querySelectorAll('input[name=where]')].map(r => r.value);
  const lists = JSON.parse(root.dataset.wishlists || '[]').map(l => String(l.id));
  const sortSelect = $('sort');
  const sorts = sortSelect?.options ? [...sortSelect.options].map(o => o.value) : null;
  return {
   q: typeof saved.q === 'string' ? saved.q.slice(0, 100) : null,
   type: typeof saved.type === 'string' && types.includes(saved.type) ? saved.type : null,
   where: typeof saved.where === 'string' && wheres.includes(saved.where) ? saved.where : null,
   list: typeof saved.list === 'string' && lists.includes(saved.list) ? saved.list : null,
   sort: typeof saved.sort === 'string' && (!sorts || sorts.includes(saved.sort)) ? saved.sort : null,
   queued: cleanQueued(saved.queued),
  };
 };
 const reviewStored = expected => {
  try {
   const saved = JSON.parse(window.sessionStorage?.getItem(KEPT));
   return Boolean(saved && saved.token === expected);
  } catch (_) {return false;}
 };
 const finishOpenItem = () => {
  if (!kept) return;
  openWaiting = false;
  if (reviewStored(kept.token)) stripUrl();
 };
 const forget = () => {try {window.sessionStorage.removeItem(KEPT);} catch (_) {}};
 const keepReview = () => {
  if (!kept) return;
  try {
   window.sessionStorage.setItem(KEPT, JSON.stringify({batch:kept.batch, token:kept.token, candidate:kept.candidate, sent:kept.sent, unresolved:kept.unresolved,
    rows, queued, find_instructions:!!$('find-instructions')?.checked, bought}));
  } catch (_) {forget();}   // an older state must not come back as this one
 };
 const renderKept = () => {
  if (!$('kept')) return;
  $('kept').hidden = !kept?.restored;
  $('kept-line').textContent = !kept?.restored ? '' : kept.sent ? 'It is not certain whether this was added. Press Add again; nothing is added twice. If you discard it, check your collection first.'
   : 'This review was kept. Nothing has been added yet.';
 };
 const post = (path, data, task) => send(root.dataset.url + path, data, {csrf:root.dataset.csrf, task});
 const load = path => read(root.dataset.url + path, {task:'read'});
 const barOf = button => button.closest('.bw-add-bar') || button.parentElement;
 const guarded = async (button, action, task, bar) => {
  if (busy) return;
  busy = true; button.disabled = true; button.setAttribute('aria-busy', 'true'); message('');
  try { await action(); } catch (error) { message(say(error, task), bar); }
  finally {busy = false; button.disabled = false; button.removeAttribute('aria-busy');}
 };
 const countQueue = () => {
  const mode = value('mode');
  if (mode === 'scan') {
   const info = scanHook?.summary ? scanHook.summary() : {line: 'Nothing scanned yet', label: 'Review 0 sets', disabled: true};
   $('queued').textContent = info.line;
   $('review').textContent = info.label;
   $('review').disabled = info.disabled;
   return;
  }
  const lines = $('paste').value.split('\n').filter(l => l.trim()).length;
  if (mode === 'file' || mode === 'photo') {
   const state = chosenState(mode, $(mode).files), short = mode === 'file' ? cutName(state.line) : state.line;
   $('queued').textContent = short === state.line ? state.line : '';
   if (short !== state.line) {
    const cut = el('span', short); cut.setAttribute('aria-hidden', 'true');
    $('queued').append(cut, el('span', state.line, 'bw-add-full-name'));   // a screen reader reads the full name, once
   }
   $('review').textContent = state.label; $('review').disabled = state.disabled;
   return;
  }
  $('queued').textContent = mode === 'search' ? (queued.length ? `${queued.length} selected` : 'Nothing selected yet') : `${words(lines)} pasted`;
  $('review').textContent = `Review ${words(mode === 'search' ? queued.length : lines)}`;
  $('review').disabled = mode === 'search' ? !queued.length : !lines;
 };
 // The wishlist destination and the wanted-list ids apply only where they change something (Ulf, 2026-10-28).
 const syncOptions = () => {
  const mode = value('mode');
  root.querySelectorAll('[data-hide-mode]').forEach(e => { e.hidden = e.dataset.hideMode === mode; });
  root.querySelectorAll('[data-where-only]').forEach(e => { e.hidden = mode === 'scan' || e.dataset.whereOnly !== value('where') || (e.dataset.modeOnly && e.dataset.modeOnly !== mode); });
  const hint = $('booklet-hint');   // #1788: read out with the field only while it stands there
  if (hint) {hint.hidden = value('type') !== 'instructions'; if (hint.hidden) $('paste').removeAttribute('aria-describedby'); else $('paste').setAttribute('aria-describedby', hint.id);}
 };
 const step = name => root.querySelectorAll('[data-step]').forEach(e => { if (e.dataset.step === name) e.setAttribute('aria-current', 'step'); else e.removeAttribute('aria-current'); });
 const selectedKey = row => JSON.stringify([row.item_id ?? (row.from_set != null ? 'set:' + row.from_set : null), row.color_id ?? null]);   // a box or instructions not made yet is its set (#382)
 const picture = row => {
  if (!row.image) {const tile = el('span', row.label || row.number || '', 'bw-add-picture bw-add-no-image'); if (row.item_id != null) tile.dataset.pictureFor = row.item_id; return tile;}
  const img = el('img', undefined, 'bw-add-picture'); const full = `/manage/images/${row.image}`; img.src = full + '?w=320'; img.srcset = `${full}?w=320 320w, ${full}?w=640 640w`; img.sizes = '160px'; img.dataset.full = full; img.alt = row.name; img.loading = 'lazy';
  img.addEventListener('error', () => img.replaceWith(el('span',row.label || row.number || '','bw-add-picture bw-add-no-image')), {once:true});
  return img;
 };
 // #217: a reviewed item without a picture asks for one once; it is fetched and stored now, and the tile is replaced where it stands.
 // One request per item for the whole page (rows of the same item share it), so two rows never race for the same picture.
 const asked = new Map();
 const askPicture = row => {
  if (row.image || row.item_id == null || row.unknown || row.kind === 'part') return;
  const key = String(row.item_id);
  if (!asked.has(key)) asked.set(key, post('/picture', {item_id: row.item_id}, 'once').then(result => result.image || null, () => null));
  asked.get(key).then(image => {
   if (!image) return;
   row.image = image;
   root.querySelectorAll(`[data-picture-for="${CSS.escape(key)}"]`).forEach(tile => tile.replaceWith(picture(row)));
  });
 };
 const chevron = () => {
  if (!document.createElementNS) return null;
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('width', '18'); svg.setAttribute('height', '18'); svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('fill', 'none'); svg.setAttribute('stroke', 'currentColor'); svg.setAttribute('stroke-width', '1.6');
  svg.setAttribute('stroke-linecap', 'round'); svg.setAttribute('stroke-linejoin', 'round'); svg.setAttribute('aria-hidden', 'true');
  const line = document.createElementNS(ns, 'path'); line.setAttribute('d', 'M9 6l6 6-6 6');
  svg.append(line); return svg;
 };
 const identity = (row, {link = false} = {}) => {
  const wrap = el('div', undefined, 'bw-add-item');
  const text = el('div', undefined, 'identity');
  const colour = colours.find(c => String(c.color_id) === String(row.color_id));
  if (colour) {const chip = el('span', colour.name || 'Unknown colour', 'bw-add-colour'); chip.style.background = /^[0-9a-f]{6}$/i.test(colour.rgb || '') ? '#' + colour.rgb : 'var(--tw-surface-2)'; chip.style.color = ink(colour.rgb); text.append(chip);}
  text.append(el('span',row.label || row.number,'mono'), el('strong',window.BrickFormatting.nowrapTail(row.unknown ? 'Not in the catalogue' : row.name)));
  const check = row.to_check ? el('a','To check · Unresolved figures') : null;
  if (check) check.href = '/manage/unresolved';
  if (link && row.url) {
   const open = el('a', undefined, 'bw-add-open'); open.href = row.url;
   const openLabel = [row.label || row.number, row.name].map(v => String(v || '').trim()).filter(Boolean).join(' ');
   open.setAttribute('aria-label', `Open ${openLabel}`);
   open.append(picture(row), text);
   const icon = chevron(); if (icon) open.append(icon);
   open.addEventListener('click', event => {if (event && (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || (event.button ?? 0) !== 0)) return; saveSearch();});
   wrap.append(open); if (check) wrap.append(check); return wrap;
  }
  wrap.append(picture(row));
  if (check) text.append(check);
  wrap.append(text); return wrap;
 };
 const chip = (target, label, clear) => {const b = el('button',label + ' ×'); b.type='button'; b.addEventListener('click',clear); target.append(b);};
 const chooseKind = kind => {root.querySelector(`input[name=type][value=${kind}]`).checked = true; syncOptions(); return runSearch();};
 const searchKinds = kinds => {
  const actions = el('div', undefined, 'actions');
  kinds.forEach(kind => {
   const b = el('button', `Search ${KIND_WORDS[kind][1]}`, 'button'); b.type = 'button';
   b.addEventListener('click', () => {chooseKind(kind); root.querySelector(`input[name=type][value=${kind}]`).focus();});   // the button goes with the next answer
   actions.append(b);
  });
  $('results').append(actions);
 };
 const runSearch = async () => {
  const version = ++searchVersion;
  const query = $('search').value, kind = value('type');
  clearTimeout(searchingTimer);
  if (query.trim()) searchingTimer = setTimeout(() => {
   if (version !== searchVersion) return;
   $('results').replaceChildren(); $('result-count').textContent = `Searching for “${query.trim()}”…`; $('result-count').hidden = false;
  }, 1000);
  if (!query.trim()) {
   $('results').replaceChildren(); $('chips').replaceChildren();
   $('result-count').textContent = 'Search the catalogue by number or name'; $('result-count').hidden = false;
   return;
  }
  try {
   const result = await load(`/search?${new URLSearchParams({type:kind,q:query,sort:$('sort').value})}`);
   if (version !== searchVersion) return;
   clearTimeout(searchingTimer);
   $('results').replaceChildren(); const truncated = result.count > result.items.length, none = result.count === 0;
   const others = (result.others || []).filter(k => KIND_WORDS[k]);
   $('result-count').textContent = none ? noMatch(kind, query.trim(), others) : truncated ? `First ${result.items.length} of ${result.count} results` : `${result.count} results`;
   $('result-count').hidden = !(truncated || none);
   if (none && others.length) searchKinds(others);
   $('chips').replaceChildren();
   if (query) chip($('chips'),query,() => {$('search').value=''; runSearch();});
   chip($('chips'),kind,() => {chooseKind('set');});
   result.items.forEach(row => {
    const wrap = identity(row, {link:true}); const button = el('button', undefined, 'bw-add-select'); button.type='button';
    const show = () => { const on = queued.some(q => selectedKey(q) === selectedKey(row)); button.textContent = on ? 'Selected' : 'Select'; button.setAttribute('aria-pressed', String(on)); button.setAttribute('aria-label', `${on ? 'Selected' : 'Select'} ${row.label || row.number}`); };
    button.addEventListener('click',() => { const on = queued.some(q => selectedKey(q) === selectedKey(row)); queued = on ? queued.filter(q => selectedKey(q) !== selectedKey(row)) : [...queued, row.from_set != null && row.item_id == null ? {item_id:null,from_set:row.from_set,kind:row.kind,number:row.number,color_id:null,quantity:1} : {item_id:row.item_id,color_id:row.color_id ?? null,quantity:1}]; show(); countQueue(); });
    show(); wrap.append(button); $('results').append(wrap);
   });
  } catch (error) {
   const text = say(error, 'read');
   if (version === searchVersion) clearTimeout(searchingTimer);
   if (version === searchVersion && text) {$('result-count').textContent = text; $('result-count').hidden = false;}
  }
 };
 const choose = (options, current, label, update) => {
  const select = el('select'); select.setAttribute('aria-label',label);
  options.forEach(([key, name]) => {const option=el('option',name);option.value=key;select.append(option);});select.value=current == null ? '' : String(current);
  select.addEventListener('change',() => update(select.value));return select;
 };
 const lots=JSON.parse(root.dataset.lots || '[]');
 const currency=String(root.dataset.currency || '').trim().toUpperCase();
 const moneySign=CURRENCY_SIGNS[currency] || currency;
 const boughtRadios=root.querySelectorAll('input[name=bought]') || [];
 const freshBought=()=>({on:false,lot:'new',existing:'',name:'',price:'',date:'',place_id:'',storage_id:''});
 const cleanBought=raw=>{
  const out=freshBought();
  if(!raw || typeof raw!=='object')return out;
  if(typeof raw.on==='boolean')out.on=raw.on;
  if(raw.lot==='new' || raw.lot==='existing')out.lot=raw.lot;
  if(typeof raw.existing==='string' && lots.some(l=>String(l.id)===raw.existing))out.existing=raw.existing;
  ['name','price','date','place_id','storage_id'].forEach(k=>{if(typeof raw[k]==='string')out[k]=raw[k];});
  return out;
 };
 let bought=freshBought(), drawnBatchLot=false;
 const rowCopies=r=>{const raw=String(r.quantity ?? '').trim();return /^[0-9]+$/.test(raw) && Number(raw)>=1 ? Number(raw) : 1;};
 const boughtInfo=()=>{
  const counted=rows.filter(r=>r.decision!=='skip');
  if(!counted.length || counted.some(r=>r.where==='wishlist'))return {kind:'',count:0,copies:0};
  const sets=counted.filter(r=>r.kind==='set').length;
  if(sets && sets<counted.length)return {kind:'',count:counted.length,copies:0};
  if(sets){const copies=counted.reduce((sum,r)=>sum+rowCopies(r),0);return {kind:copies<2?'':'sets',count:counted.length,copies};}
  return {kind:'lot',count:counted.length,copies:0};
 };
 const activeLotKind=()=>lots.length ? bought.lot : 'new';
 const batchLotOn=()=>Boolean($('bought')) && bought.on && boughtInfo().kind==='lot';
 const blankNull=v=>{const t=String(v ?? '').trim();return t ? t : null;};
 const boughtPayload=()=>{
  if(!$('bought') || !bought.on)return null;
  const {kind}=boughtInfo();if(!kind)return null;
  if(kind==='sets')return {lot:null,price:blankNull(bought.price),date:blankNull(bought.date),place_id:blankNull(bought.place_id),storage_id:blankNull(bought.storage_id)};
  if(activeLotKind()==='existing')return {lot:blankNull(bought.existing)};
  return {lot:'new',name:blankNull(bought.name),price:blankNull(bought.price),date:blankNull(bought.date),place_id:blankNull(bought.place_id),storage_id:blankNull(bought.storage_id)};
 };
 const syncBoughtInputs=()=>{
  if(!$('bought'))return;
  $('bought-on').checked=bought.on;
  boughtRadios.forEach(input=>{input.checked=input.value===bought.lot;});
  $('bought-lot').value=bought.existing;$('bought-name').value=bought.name;$('bought-price').value=bought.price;
  $('bought-date').value=bought.date;$('bought-place').value=bought.place_id;$('bought-storage').value=bought.storage_id;
  // A kept place or storage can be gone by now: the state takes what the select really shows.
  bought.place_id=$('bought-place').value;bought.storage_id=$('bought-storage').value;
 };
 const renderBought=info=>{
  if(!$('bought'))return;
  const {kind,count,copies}=info;
  $('bought').hidden=!kind;$('bought-form').hidden=!kind || !bought.on;
  if(!kind){$('bought-split').textContent='';$('bought-split').hidden=true;return;}
  const isSets=kind==='sets', existing=!isSets && activeLotKind()==='existing';
  $('bought-title').textContent=isSets ? 'These sets were bought together' : 'Put these parts in a lot';
  $('bought-note').textContent=isSets ? 'Sets are not kept in a lot. Price, date and place are saved on each copy.'
   : count===1 ? 'This item goes into the lot.' : `All ${count} items go into the same lot.`;
  $('bought-price-label').textContent=isSets ? `Price paid for all ${copies} sets` : 'Price paid for the lot';
  $('bought-kind').hidden=isSets || !lots.length;
  $('bought-existing').hidden=isSets || !existing;
  $('bought-fields').hidden=!isSets && existing;
  $('bought-name-field').hidden=isSets;
  const split=isSets && bought.on ? splitPrice(bought.price,copies,currency) : '';
  $('bought-split').textContent=split;$('bought-split').hidden=!split;
 };
 let lastLot=null, focusOn=null;   // the lot last chosen lives as long as the page (the Add batch)
 const hasLot=row=>row.where==='loose' && ['part','minifigure'].includes(row.kind);
 const merging=row=>row.where!=='wishlist' && !['set','minifigure'].includes(row.kind) && row.from_set==null;   // #1667: these add to the row already there
 const colourless=row=>row.kind==='part' && row.color_id==null && !row.offers && !row.unknown;
 const flagRows=()=>{
  const seen=new Set(), merged=new Set(), batchLot=batchLotOn();
  rows.forEach(r=>{
   if(hasLot(r) && r.lot_id===undefined) r.lot_id=lots.find(l=>l.id===lastLot)?.id ?? null;
   if(r.wished_by_list && r.where==='wishlist')r.wished=(r.wished_by_list[r.list_id || 'default'] || []).includes(r.color_id ?? null);else if(r.wished_colors)r.wished=r.wished_colors.includes(r.color_id ?? null);
   r.follower=false;r.batchDuplicate=false;
   if(!merging(r)){const key=JSON.stringify([r.item_id ?? r.number,r.color_id ?? null,r.where==='wishlist' ? r.list_id || 'default' : null]);r.batchDuplicate=seen.has(key);seen.add(key);return;}
   if(r.decision!=='skip' && !colourless(r)){
    const key=JSON.stringify([r.item_id ?? r.number,r.color_id ?? null,r.condition,batchLot ? null : hasLot(r) ? r.lot_id : null,r.storage_id ?? null]);
    r.follower=merged.has(key);merged.add(key);
   }
   if(!r.offers && r.decision && r.decision!=='skip' && !(r.decision==='another' && !r.follower && (r.owned || r.wished)))r.decision='';
  });
 };
 const redraw=(row,field)=>{focusOn=[row,field];renderReview();};
 const renderWaiting = n => {
  if (!$('waiting')) return;
  $('waiting').hidden=n<2;
  if(n<2)return;
  $('waiting-line').textContent=`${n} lines are already in your collection or wishlist.`;
  $('waiting-add').textContent=`Add all ${n}`;$('waiting-skip').textContent=`Skip all ${n}`;
 };
 const confirmCount = () => {
  const info=boughtInfo(), nowBatch=Boolean($('bought')) && bought.on && info.kind==='lot';
  if(nowBatch!==drawnBatchLot){renderReview();return;}
  renderBought(info);
  // An item already owned or wished needs Add another copy or Skip: the server refuses it otherwise, so Add waits for the choice.
  const open=rows.filter(needsChoice).length;
  renderWaiting(open);keepReview();
  const going=rows.filter(r => r.decision !== 'skip' && !(r.offers && !r.decision)), n=going.length, places=new Set(going.map(r => r.where));
  const place=places.size===1 ? {owned:' to the collection',loose:' to loose stock',wishlist:' to the wishlist'}[[...places][0]] || '' : '';
  let label=`Add ${words(n)}${place}`;
  if(nowBatch){
   if(activeLotKind()==='existing'){const chosen=lots.find(l=>String(l.id)===bought.existing);label=chosen ? `Add ${words(n)} to ${chosen.name}` : `Add ${words(n)}`;}
   else label=`Add ${words(n)} to the new lot`;
  }
  $('confirm').textContent=open ? `${open} ${open === 1 ? 'needs' : 'need'} a choice` : label;$('confirm').disabled=n===0 || open>0;
 };
 let colourRow=null, colourOpener=null;
 const checkColour=async row=>{
  const colour=row.color_id;
  try{const known=await load(`/picture-known?item_id=${row.item_id}&color_id=${colour}&list_id=${encodeURIComponent(row.list_id || 'default')}`);if(row.color_id!==colour)return;row.no_picture=known.no_picture;row.owned=known.owned ?? row.owned;row.wished=known.wished ?? row.wished;}catch(_){}
 };
 const addColour=source=>{
  const origin=source.clone_of ?? rows.filter(r=>r.clone_of===undefined).indexOf(source);
  const clone={clone_of:origin,color_id:null,quantity:1,completeness:'',decision:'',owned:0,wished:false,no_picture:false};
  ['item_id','kind','number','label','name','type_name','where','condition','list_id','list_name','storage_id'].forEach(k=>{if(source[k]!==undefined)clone[k]=source[k];});
  let at=rows.indexOf(source)+1;while(rows[at]?.clone_of===origin)at++;
  rows.splice(at,0,clone);
  if($('review-filter').value==='duplicates')$('review-filter').value='';
  redraw(clone,'colour');
 };
 const renderColours=()=>{
  const query=$('colour-search').value.toLowerCase(), filter=$('colour-filter').value;
  const selected=colours.filter(c=>`${c.name || 'Unknown colour'} ${c.color_id}`.toLowerCase().includes(query) && (!filter || /^[0-9a-f]{6}$/i.test(c.rgb || ''))).sort((a,b)=>$('colour-sort').value==='id'?a.color_id-b.color_id:String(a.name).localeCompare(String(b.name)));
  $('colour-count').textContent=`${selected.length} results`;$('colour-list').replaceChildren();$('colour-chips').replaceChildren();
  if(query)chip($('colour-chips'),query,()=>{$('colour-search').value='';renderColours();});
  if(filter)chip($('colour-chips'),'With colour data',()=>{$('colour-filter').value='';renderColours();});
  selected.forEach(c=>{const chosen=String(colourRow?.color_id)===String(c.color_id);const button=el('button',`${c.name || 'Unknown colour · '+c.color_id}${chosen?' · ✓':''}`,'bw-add-colour-choice');button.type='button';button.setAttribute('aria-pressed',String(chosen));
   button.style.background=/^[0-9a-f]{6}$/i.test(c.rgb || '')?'#'+c.rgb:'var(--tw-surface-2)';button.style.color=ink(c.rgb);
   button.addEventListener('click',async()=>{const target=colourRow;target.color_id=c.color_id;target.no_picture=false;$('colour-dialog').close();await checkColour(target);renderReview();$('review-panel').querySelector('h2').focus();});$('colour-list').append(button);
  });
 };
 ['colour-search','colour-filter','colour-sort'].forEach(name=>$(name).addEventListener(name==='colour-search'?'input':'change',renderColours));
 $('colour-close').addEventListener('click',()=>$('colour-dialog').close());
 $('colour-dialog').addEventListener('close',()=>colourOpener?.focus());
const chips=(row,offers)=>{
  const wrap=el('div',undefined,'bw-add-choice-chips');wrap.setAttribute('role','group');wrap.setAttribute('aria-label',`Choice for ${row.label || row.number}`);
  const options=[['fetch','Fetch from Rebrickable',offers.fetch ? (offers.fetch.available ? '' : 'needs a Rebrickable key') : null],['unidentified','Add as unidentified',''],['skip','Skip','']].filter(o=>o[2]!==null);
  const buttons=[];options.forEach(([key,label,hint])=>{
   const b=el('button',undefined,'bw-add-choice');b.type='button';b.append(el('span',label));if(hint){b.append(el('small',hint,'secondary'));b.disabled=true;}
   b.setAttribute('aria-pressed',String(row.decision===key));
   b.addEventListener('click',()=>{row.decision=row.decision===key?'':key;buttons.forEach((x,i)=>x.setAttribute('aria-pressed',String(row.decision===options[i][0])));confirmCount();});buttons.push(b);wrap.append(b);
  });return wrap;
 };
 const renderReview = () => {
  $('review-rows').replaceChildren();
  drawnBatchLot=batchLotOn();
  flagRows();let focusTarget=null;
  const query=$('review-search').value, type=$('review-filter').value;
  const visible=filterRows(rows,query,type,$('review-sort').value);
  $('review-count').textContent=`${visible.length} results · ${words(rows.length)} to review`;
  root.querySelectorAll('[data-review-tools]').forEach(e=>{e.hidden=rows.length<6;});
  $('review-chips').replaceChildren();
  if(query) chip($('review-chips'),query,() => {$('review-search').value='';renderReview();});
  if(type) chip($('review-chips'),type,() => {$('review-filter').value='';renderReview();});
  visible.forEach(row => {
   const tr=el('tr'),labels=['Item','Type','Quantity','Where','Condition','Completeness','Choice'];const cell=content => {const td=el('td');td.dataset.label=labels[tr.children.length] || '';if(typeof content==='string') td.textContent=content;else td.append(content);tr.append(td);return td;};
   const keep=(field,node)=>{if(focusOn?.[0]===row && focusOn[1]===field)focusTarget=node;return node;};
   const id=identity(row);let picker=null;askPicture(row);
   if(row.kind==='part') {
    const button=el('button',row.color_id == null ? 'Choose a colour' : 'Change colour');button.type='button';button.className='bw-add-colour';
    button.addEventListener('click',()=>{colourRow=row;colourOpener=button;renderColours();$('colour-dialog').showModal();$('colour-search').focus();});id.append(keep('colour',button));
   }
   if(row.kind==='part' && row.no_picture)picker=el('p','No picture known for this colour','notice bw-add-no-picture');
   if(row.kind==='set' && row.where==='owned' && row.part_list){
    const pre=row.part_list.preselected,current=row.part_list_choice || pre,wrap=el('div',undefined,'bw-add-part-list');
    const label=el('label');label.append(el('span','Part list','label'),choose(row.part_list.options.map(o=>[o.key,o.label]),current,`Part list for ${row.label || row.number}`,v=>{row.part_list_choice=v;if(v===pre)row.use_for_new=false;renderReview();}));wrap.append(label);
    const note=row.part_list.options.find(o=>o.key===current)?.note;if(note)wrap.append(el('p',note,'secondary'));
    const preLabel=row.part_list.options.find(o=>o.key===pre)?.label;
    wrap.append(el('p',current===pre ? `Preselected: ${preLabel} · ${row.part_list.why}` : `Changed from ${preLabel} (preselected: ${row.part_list.why})`,'secondary'));
    if(current!==pre){const use=el('label',undefined,'check-field'),box=el('input');box.type='checkbox';box.checked=row.use_for_new===true;box.addEventListener('change',()=>{row.use_for_new=box.checked;});use.append(box,'Use this for new copies of this set');wrap.append(use);}
    picker=wrap;
   }
   cell(id);if(row.check_note)id.append(el('p',row.check_note,'secondary mono'));cell(row.type_name);
   const qty=el('input');qty.type='number';qty.min='1';qty.max='9999';qty.value=row.quantity;qty.setAttribute('aria-label',`Quantity for ${row.label || row.number}`);qty.addEventListener('input',()=>{row.quantity=qty.value;confirmCount();});cell(qty);
   const destination=cell(choose([['owned','Owned'],['loose','Loose'],['wishlist','Wishlist']],row.where,`Where for ${row.label || row.number}`,v=>{row.where=v;renderReview();}));
   if(row.where==='wishlist'){
    const lists=JSON.parse(root.dataset.wishlists || '[]');
    const opts=lists.map(l=>[l.id,l.name]);if(row.list_id?.startsWith('new-bl:'))opts.push([row.list_id,row.list_name+' · create on confirm']);
    destination.append(choose(opts,row.list_id || 'default',`Wishlist for ${row.label || row.number}`,v=>{row.list_id=v;row.decision='';renderReview();if(row.clone_of!==undefined && row.color_id!=null)checkColour(row).then(renderReview);}));
    (row.import_notes || []).forEach(note=>id.append(el('p',note,'secondary mono')));
    if(row.note)id.append(el('p',row.note,'secondary'));
   }
   if(hasLot(row) && !drawnBatchLot){
    const lot=choose([['','No lot'],...lots.map(l=>[l.id,l.name])],row.lot_id,`Lot for ${row.label || row.number}`,v=>{row.lot_id=lastLot=lots.find(l=>String(l.id)===v)?.id ?? null;redraw(row,'lot');});
    lot.className='bw-add-lot';destination.append(keep('lot',lot));
   }
   cell(keep('condition',choose(row.where==='wishlist'?[['used','Used'],['new','New'],['any','Any']]:row.where==='loose'?[['used','Used'],['new','New'],['damaged','Damaged']]:[['used','Used'],['new','New']],row.condition,`Condition for ${row.label || row.number}`,v=>{row.condition=v;redraw(row,'condition');})));
   if(row.kind==='set' && row.where==='owned')cell(choose([['','Unknown · from checks'],['sealed','Sealed'],['complete','Complete'],['incomplete','Incomplete']],row.completeness,`Completeness for ${row.label || row.number}`,v=>{row.completeness=v;}));else cell('').className='bw-add-na';
   const offers=row.offers;
   const again=row.owned || row.wished || row.batchDuplicate;   // "another" stays offered: a changed colour can be held already (the server checks)
   const another=row.where==='wishlist' ? 'Add to the wished quantity' : 'Add another copy';
   const options=merging(row) ? (!row.follower && (row.owned || row.wished) ? [['','Choose: add or skip'],['another',row.owned ? `Add to what you have · ${row.owned} held` : 'Add'],['skip','Skip']] : [['','Add'],['skip','Skip']])
    : [['',again ? 'Choose: another or skip' : 'Add'],['another',another],['skip','Skip']];
   const choice=offers ? cell(chips(row,offers)) : cell(keep('choice',choose(options,row.decision,`Choice for ${row.label || row.number}`,v=>{row.decision=v;if(merging(row))redraw(row,'choice');else confirmCount();})));
   if(offers)choice.prepend(el('p',offers.help,'notice'));
   if(row.follower)choice.prepend(el('p','Adds to the row above','secondary'));
   if(row.kind==='part' && !row.unknown && !offers && row.from_set==null){
    const more=el('button','Add in another colour','bw-add-another');more.type='button';more.setAttribute('aria-label',`Add in another colour for ${row.label || row.number}`);
    more.addEventListener('click',()=>addColour(row));choice.append(more);
   }
   if(row.owned || row.wished || row.batchDuplicate)choice.prepend(el('p',`${row.owned ? `Already owned · ${row.owned}` : ''}${row.owned && row.wished ? ' · ' : ''}${row.wished ? 'Already on Wishlist' : ''}${row.batchDuplicate ? ' · Repeated in this list' : ''}`,'notice'));
   $('review-rows').append(tr);
   if(picker){const sub=el('tr',undefined,'bw-add-sub'),td=el('td');td.colSpan=7;td.append(picker);sub.append(td);$('review-rows').append(sub);tr.classList.add('has-sub');}
  }); confirmCount();focusOn=null;focusTarget?.focus();
 };
 // "another" is each line's own add choice: another copy, the wished quantity or what you have. Only lines without a choice are touched.
 const chooseAll = decision => {
  rows.filter(needsChoice).forEach(r=>{r.decision=decision;});renderReview();
  if($('waiting').hidden)($('confirm').disabled ? $('back') : $('confirm')).focus({preventScroll:true});   // the pressed button is gone
 };
 $('waiting-add')?.addEventListener('click',()=>chooseAll('another'));
 $('waiting-skip')?.addEventListener('click',()=>chooseAll('skip'));
 const showReview = (selected, {sent=false, restored=false}={}) => {
  rows=selected.map(r=>({...r}));
  if(!restored)bought=freshBought();
  syncBoughtInputs();
  // The token of a photo review holds the photo: the server's token without it is the one to keep.
  kept={batch:proposal.batch,token:proposal.kept_token || token,candidate,sent,unresolved:proposal.unresolved,restored};renderKept();
  $('intake').hidden=true;$('candidates').hidden=true;$('review-panel').hidden=false;step('review'); renderReview();$('review-panel').querySelector('h2').tabIndex=-1;$('review-panel').querySelector('h2').focus();
 };
 const renderCandidates=()=>{
  const query=$('candidate-search').value,type=$('candidate-filter').value,sort=$('candidate-sort').value;
  const selected=filterRows(proposal.items,query,type,sort==='name'?'name':'number');if(sort==='score')selected.sort((a,b)=>b.score-a.score);
  $('candidate-count').textContent=`${selected.length} results`;$('candidate-list').replaceChildren();$('candidate-chips').replaceChildren();
  if(query)chip($('candidate-chips'),query,()=>{$('candidate-search').value='';renderCandidates();});
  if(type)chip($('candidate-chips'),type,()=>{$('candidate-filter').value='';renderCandidates();});
  selected.forEach(row=>{const index=proposal.items.indexOf(row),wrap=identity(row);wrap.append(el('span',`${row.score} match`,'mono'));const b=el('button','Choose');b.type='button';b.addEventListener('click',()=>{candidate=index;showReview([row]);});wrap.append(b);$('candidate-list').append(wrap);});
 };
 const renderUnresolved=()=>{
  const query=$('unresolved-search').value.toLowerCase(),filter=$('unresolved-filter').value,sort=$('unresolved-sort').value;
  const selected=proposal.unresolved.filter(r=>`${r.number} ${r.reason}`.toLowerCase().includes(query)&&(!filter||r.reason.toLowerCase().includes(filter))).sort((a,b)=>String(a[sort]).localeCompare(String(b[sort])));
  $('unresolved-list').replaceChildren();$('unresolved-count').textContent=`${selected.length} results`;$('unresolved-chips').replaceChildren();
  if(query)chip($('unresolved-chips'),query,()=>{$('unresolved-search').value='';renderUnresolved();});
  if(filter)chip($('unresolved-chips'),filter,()=>{$('unresolved-filter').value='';renderUnresolved();});
  selected.forEach(r=>$('unresolved-list').append(el('li',`${r.number} · ${r.reason}`)));
 };
 ['candidate-search','candidate-filter','candidate-sort'].forEach(name=>$(name).addEventListener(name==='candidate-search'?'input':'change',renderCandidates));
 ['unresolved-search','unresolved-filter','unresolved-sort'].forEach(name=>$(name).addEventListener(name==='unresolved-search'?'input':'change',renderUnresolved));
 const listId = () => root.querySelector('[data-wishlist-target]')?.value || 'default';
 const showReviewAnswer = result => {
  proposal=result;token=result.token;candidate=null;
  $('unresolved').hidden=!result.unresolved.length;renderUnresolved();
  if(result.candidates && result.items.length) {
   $('candidate-list').replaceChildren();$('candidates').hidden=false;
   renderCandidates();
  }else if(result.items.length)showReview(result.items);else message(NO_RESOLVED);
 };
 const applyScanReview = (result, patch) => {
  proposal=result;token=result.token;candidate=null;
  $('unresolved').hidden=!result.unresolved.length;renderUnresolved();
  if(result.items.length)showReview(typeof patch==='function'?patch(result.items):result.items);else message(NO_RESOLVED);
 };
 $('review').addEventListener('click',()=>guarded($('review'),async()=>{
  const mode=value('mode');
  if(mode==='scan' && scanHook?.review){await scanHook.review();return;}
  const data={type:value('type'),where:value('where'),mode,list_id:listId(),map_wanted_ids:root.querySelector('[data-map-wanted]')?.checked!==false};
  if(mode==='search')data.items=queued;
  if(mode==='paste')data.text=$('paste').value;
  let result;
  if(mode==='file' || mode==='photo') {
   const file=$(mode).files[0];if(!file)throw Error(mode==='photo'?'Choose a photo':'Choose a file');
   const form=new FormData();Object.entries(data).forEach(([k,v])=>form.append(k,v));form.append('file',file);
   result=await post('/review',form,'read');
  }else result=await post('/review',data,'read');
  showReviewAnswer(result);
 },'read',barOf($('review'))).then(countQueue));  // guarded enables the button again; the mode or the file can have changed meanwhile
 const listeners=new Map();
 // HTTP snapshots repair missed broadcasts, including imports finished before connection.
 const channel={connected:navigator.onLine,on(event,fn){if(!listeners.has(event))listeners.set(event,new Set());listeners.get(event).add(fn);},off(event,fn){listeners.get(event)?.delete(fn);}};
 const dispatch=(event,data)=>listeners.get(event)?.forEach(fn=>fn(data));
 window.addEventListener('online',()=>{channel.connected=true;dispatch('connect');});window.addEventListener('offline',()=>{channel.connected=false;dispatch('disconnect');});
 const progress=new Map();
 const updateOverall=()=>{
  const vals=[...progress.values()];const done=vals.reduce((n,r)=>n+(Number(r.completed_steps)||0),0),total=vals.reduce((n,r)=>n+(Number(r.total_steps)||0),0);
  const bar=$('overall').querySelector('[data-import-bar]');$('overall').querySelector('[data-import-fill]').style.width=`${total?100*done/total:0}%`;bar.setAttribute('aria-valuenow',String(total?100*done/total:0));
  $('overall').querySelector('[data-import-message]').textContent=`${vals.filter(r=>r.job_state==='done'||r.state==='done'&&r.step==null).length} of ${progress.size} imports complete`;
 };
 channel.on('import_progress',data=>{if(progress.has(data.job_id)){progress.set(data.job_id,data);updateOverall();}});
 // #1782: the next steps for a new set copy. The server gives the URLs (null on a read-only instance).
 const fetching=new Map();   // monitor -> the receipt still waiting for its copy or wish; removed once its links are shown
 let undone=false;   // #1793: set by Undo, so an answer still on its way changes nothing
 const openLink=(r,url)=>{const open=el('a',`Open ${r.label || r.name || 'it'}`,'bw-add-open');open.href=url;return open;};
 const copyButtons=(line,urls,single)=>[['Check parts',urls.check_url,single ? 'button primary' : 'button'],['Put in storage',urls.storage_url,'button']].forEach(([label,url,style])=>{
  if(!url)return;
  const a=el('a',label,style);a.href=url;line.append(a,' ');
 });
 const showFetched=(monitor,fetched)=>{
  const waiting=fetching.get(monitor);
  if(undone || !waiting || !fetched)return;
  waiting.note.hidden=['added','failed','refused'].includes(fetched.state);   // the progress line then says how it ended; a retry shows the note again
  if(fetched.state!=='added')return;
  fetching.delete(monitor);
  const line=el('p');copyButtons(line,fetched,waiting.single);if(fetched.url)line.append(openLink(waiting.receipt,fetched.url));
  waiting.note.before(line);
 };
 const poll=async()=>{if(undone)return;await Promise.all(monitors.map(async m=>{try{const result=await load(`/jobs/${m.jobId}${fetching.has(m) ? '?receipt='+fetching.get(m).receipt.event_id : ''}`);if(undone)return;result.events.forEach(e=>dispatch('import_progress',e));showFetched(m,result.fetch);}catch(error){if(!undone)message(say(error,'read'));}}));};
 // #1793: after Undo nothing of the add is left to open or to follow; each card keeps its heading and says so.
 const showUndone=()=>{
  undone=true;clearInterval(jobTimer);monitors.forEach(m=>m.destroy());monitors=[];progress.clear();fetching.clear();
  $('overall').hidden=true;if($('instruction-result'))$('instruction-result').hidden=true;
  [...$('job-list').children].forEach(card=>card.replaceChildren(card.querySelector('h3'),el('p','Undone'),el('p','This add was undone.','secondary')));
 };
 $('confirm').addEventListener('click',()=>guarded($('confirm'),async()=>{
  if(rows.some(r=>colourless(r) && r.decision!=='skip'))throw Error('Choose a colour');
  const batchLot=batchLotOn();
  const items=rows.map(({follower,lot_id,...r})=>r.where==='loose' && lot_id!==undefined ? {...r,lot_id:batchLot?null:lot_id} : r);
  const review=kept,unsure=review?.sent;
  if(review){review.sent=true;keepReview();}   // before the request: a reload while it runs must not say that nothing was added
  const payload={token,items,candidate,keep_photo:$('keep').checked,find_instructions:!!$('find-instructions')?.checked};
  const together=boughtPayload();if(together)payload.bought=together;
  let result;
  try{result=await post('/confirm',payload,'add');}
  catch(error){
   // A refusal is a reply. It leaves the review unsure only when some lines were saved, or an earlier press got no reply.
   if(review){review.sent=!['said','refused'].includes(error.kind) || unsure || !!error.data?.receipts?.length;keepReview();renderKept();}
   throw error;
  }
  batch=result.batch;kept=null;forget();scanHook?.onConfirmed?.();
  if(hasOpenItem && !openWaiting)stripUrl();
  $('review-panel').hidden=true;$('intake').hidden=true;$('jobs').hidden=false;step('added');$('job-list').replaceChildren();$('undo').disabled=false;$('undo').hidden=false;
  const instructionLine=$('instruction-result');undone=false;
  if(instructionLine){instructionLine.hidden=!$('find-instructions')?.checked;if(!instructionLine.hidden){
   const asked=batch,over=()=>undone || batch!==asked,instructionPoll=async()=>{if(over())return;try{const data=await read('/manage/instructions/find/added?batch='+encodeURIComponent(asked),{task:'read'});if(over())return;instructionLine.replaceChildren(document.createTextNode(data.message));if(data.jobs.length){const link=el('a','Review');link.href='/manage/instructions/find?jobs='+data.jobs.join(',');instructionLine.append(document.createTextNode(' · '),link);}if(data.pending)setTimeout(instructionPoll,1000);}catch(error){if(!over())instructionLine.textContent=say(error,'read');}};instructionPoll();
  }}
  message(`Added ${words(result.receipts.length)}`);monitors.forEach(m=>m.destroy());monitors=[];progress.clear();fetching.clear();
  const single=result.receipts.filter(r=>r.kind==='set' || r.fetch_job).length===1;
  result.receipts.forEach(r=>{
   const section=el('section',undefined,'panel');section.append(el('h3',`${r.label || r.name}${r.label && r.name && r.label !== r.name ? ' · ' + r.name : ''}`));
   const line=el('p');
   if(r.kind==='set' && r.copies?.length && !r.fetch_job)copyButtons(line,r,single);
   if(r.url)line.append(openLink(r,r.url));
   if(line.childNodes.length)section.append(line);
   const note=r.fetch_job ? el('p','Fetching this set from Rebrickable · the copy is added when the job is done','secondary') : null;if(note)section.append(note);
   const cloned=$('progress-template').content.cloneNode(true);section.append(cloned);$('job-list').append(section);
   const jobId=r.job_id || r.fetch_job;progress.set(jobId,{completed_steps:0,total_steps:r.fetch_job ? 1 : 6});
   const monitor=new window.BrickImportProgress(section.querySelector('.bw-import-progress'),channel,{jobId,retry:(job,step)=>{
    post(`/jobs/${job}/retry`,{step},'repeat').then(()=>{monitor.pending=false;monitor.syncButton();poll();}).catch(error=>{monitor.pending=false;monitor.syncButton();message(say(error,'repeat'));});return true;
   }});monitors.push(monitor);if(note)fetching.set(monitor,{receipt:r,note,single});
  });$('overall').hidden=monitors.length<2;updateOverall();await poll();clearInterval(jobTimer);jobTimer=setInterval(poll,3000);
 },'add',barOf($('confirm'))));
 $('undo').addEventListener('click',()=>guarded($('undo'),async()=>{const result=await post('/undo',{batch},'add-undo');showUndone();message(result.message);$('undo').hidden=true;},'add-undo'));
 const showIntake = () => {$('review-panel').hidden=true;$('intake').hidden=false;step('find');};
 const setMode = name => {
  root.querySelectorAll('input[name=mode]').forEach(r=>{r.checked=r.value===name;});
  root.querySelectorAll('[data-mode]').forEach(e=>{e.hidden=e.dataset.mode!==name;});
 };
 const alreadyInKept = () => Boolean(kept && rows.some(r=>String(r.item_id)===String(openItemId)));
 const openFromAddress = () => {
  if(!openWaiting)return Promise.resolve();
  if(alreadyInKept()){
   const sameWhere=rows.some(r=>String(r.item_id)===String(openItemId) && String(r.where)===String(openWhere));
   if(!sameWhere){
    if(kept.sent){message(OPEN_WAITING_TEXT,barOf($('confirm')));return Promise.resolve();}
    message(OPEN_ALREADY_OTHER_WHERE,barOf($('confirm')));
   }
   finishOpenItem();return Promise.resolve();
  }
  if(kept?.sent){message(OPEN_WAITING_TEXT,barOf($('confirm')));return Promise.resolve();}
  const merging=Boolean(kept),bar=merging ? barOf($('confirm')) : undefined;
  return guarded($('review'),async()=>{
   const data={type:'set',mode:'search',where:openWhere,list_id:listId(),map_wanted_ids:true,items:[{item_id:openItemId,color_id:null,quantity:1}]};
   if(merging)data.kept=kept.token;
   const result=await post('/review',data,'read');
   if(!merging){showReviewAnswer(result);finishOpenItem();return;}
   proposal={items:[...proposal.items,...result.items],unresolved:result.unresolved,batch:result.batch};
   token=result.token;
   $('unresolved').hidden=!result.unresolved.length;renderUnresolved();
   if(result.items.length){showReview([...rows,...result.items],{restored:true});finishOpenItem();}
   else{kept.batch=proposal.batch;kept.token=token;kept.unresolved=proposal.unresolved;keepReview();message(NO_RESOLVED,bar);}
  },'read',bar).then(countQueue);
 };
 $('back').addEventListener('click',showIntake);
 ['input','change'].forEach(name=>$('review-panel').addEventListener(name,keepReview));   // the fields that change a row without a redraw
 if($('bought')){
  $('bought-sign').textContent=moneySign;
  $('bought-on').addEventListener('change',()=>{bought.on=$('bought-on').checked;const focused=document.activeElement===$('bought-on');renderReview();if(focused)$('bought-on').focus();});
  boughtRadios.forEach(input=>input.addEventListener('change',()=>{bought.lot=input.value;confirmCount();}));
  $('bought-lot').addEventListener('change',()=>{bought.existing=$('bought-lot').value;confirmCount();});
  $('bought-name').addEventListener('input',()=>{bought.name=$('bought-name').value;confirmCount();});
  $('bought-price').addEventListener('input',()=>{bought.price=$('bought-price').value;confirmCount();});
  ['input','change'].forEach(name=>$('bought-date').addEventListener(name,()=>{bought.date=$('bought-date').value;confirmCount();}));
  $('bought-place').addEventListener('change',()=>{bought.place_id=$('bought-place').value;confirmCount();});
  $('bought-storage').addEventListener('change',()=>{bought.storage_id=$('bought-storage').value;confirmCount();});
 }
 $('kept-discard')?.addEventListener('click',()=>{
  if(busy)return;   // an Add is on its way: its answer decides
  kept=null;forget();rows=[];queued=[];proposal=null;token='';candidate=null;bought=freshBought();syncBoughtInputs();
  $('paste').value='';['file','photo'].forEach(name=>{$(name).value='';});
  renderKept();message('');$('review-panel').hidden=true;$('unresolved').hidden=true;$('intake').hidden=false;step('find');scanHook?.onDiscarded?.();countQueue();
  // Contract shared with bw-add-scan.js (Scan tab): only these helpers are exposed for the scan session.
 window.BrickAdd.scan = {
  root, post, picture, identity, askPicture, rowCopies, listId, value, message,
  guarded, barOf, countQueue, applyScanReview,
  setHook(hook) { scanHook = hook; },
 };
 if(value('mode')==='search')runSearch();
  if(openWaiting){openFromAddress();return;}
  root.querySelector('input[name="mode"]:checked').focus();
 });
 const restoreReview=()=>{
  let saved=null;
  try{saved=JSON.parse(window.sessionStorage.getItem(KEPT));}catch(_){}
  if(!saved || typeof saved.token!=='string' || !Array.isArray(saved.rows) || !saved.rows.length)return;
  proposal={items:saved.rows,unresolved:saved.unresolved || [],batch:saved.batch};token=saved.token;candidate=saved.candidate ?? null;queued=saved.queued || [];
  bought=cleanBought(saved.bought);
  const find=$('find-instructions');if(find && !find.disabled)find.checked=saved.find_instructions===true;
  $('unresolved').hidden=!proposal.unresolved.length;renderUnresolved();countQueue();
  showReview(saved.rows,{sent:saved.sent===true,restored:true});
 };
 $('again').addEventListener('click',()=>{location.href=openWaiting ? `${root.dataset.url}?item=${openItemId}&where=${openWhere}` : root.dataset.url;});
 root.querySelectorAll('input[name=mode]').forEach(input=>input.addEventListener('change',()=>{root.querySelectorAll('[data-mode]').forEach(e=>e.hidden=e.dataset.mode!==value('mode'));countQueue();syncOptions();}));
 root.querySelectorAll('input[name=where]').forEach(input=>input.addEventListener('change',syncOptions));
 root.querySelectorAll('input[name=type]').forEach(input=>input.addEventListener('change',()=>{syncOptions();runSearch();}));
 $('search').addEventListener('input',()=>{clearTimeout(searchTimer);searchTimer=setTimeout(runSearch,120);});$('sort').addEventListener('change',runSearch);
 // #1796: on a phone the keyboard leaves little room, so the tab bar and the sticky review bar make way while the search has the focus.
 // They come back once the keyboard has closed: iPhone Safari leaves a sticky bar in mid-page when it returns while the visible area still grows.
 let leaving=0;
 const comeBack=()=>{clearTimeout(leaving);leaving=setTimeout(()=>{leaving=0;root.classList.remove('bw-add-searching');},400);};
 $('search').addEventListener('focus',()=>{clearTimeout(leaving);leaving=0;root.classList.toggle('bw-add-searching',window.matchMedia(window.BrickWidths.phoneOnly).matches);});
 $('search').addEventListener('blur',comeBack);
 window.visualViewport?.addEventListener('resize',()=>{if(leaving)comeBack();});
 $('paste').addEventListener('input',countQueue);
 ['file','photo'].forEach(name=>$(name).addEventListener('change',countQueue));
 ['review-search','review-filter','review-sort'].forEach(name=>$(name).addEventListener(name==='review-search'?'input':'change',renderReview));
 $('review-clear').addEventListener('click',()=>{$('review-search').value='';$('review-filter').value='';renderReview();});
 root.querySelectorAll('.bw-add-drop').forEach(zone=>{
  zone.addEventListener('dragover',event=>{event.preventDefault();zone.classList.add('dragging');});zone.addEventListener('dragleave',()=>zone.classList.remove('dragging'));
  zone.addEventListener('drop',event=>{event.preventDefault();zone.classList.remove('dragging');const one=new DataTransfer();if(event.dataTransfer.files[0])one.items.add(event.dataTransfer.files[0]);zone.querySelector('input').files=one.files;countQueue();});
 });
 document.addEventListener('keydown',event=>{if(event.key==='/'&&!['INPUT','TEXTAREA','SELECT'].includes(document.activeElement.tagName)){event.preventDefault();$('search').focus();}});
 window.addEventListener('pagehide',()=>{clearInterval(jobTimer);monitors.forEach(m=>m.destroy());});
 window.addEventListener('pageshow',event=>{
  if(!event?.persisted)return;
  forgetSearch();
  if(new URLSearchParams(window.location?.search || '').get('back')==='search')stripUrl();
 });
 const hasBackSearch=root.dataset.backSearch!==undefined;
 const backSearch=hasBackSearch ? readSearch() : null;
 if(hasBackSearch){forgetSearch();stripUrl();}
 if(backSearch){
  setMode('search');
  if(backSearch.q!==null)$('search').value=backSearch.q;
  if(backSearch.type!==null)root.querySelectorAll('input[name=type]').forEach(r=>{r.checked=r.value===backSearch.type;});
  if(backSearch.where!==null)root.querySelectorAll('input[name=where]').forEach(r=>{r.checked=r.value===backSearch.where;});
  if(backSearch.list!==null && $('wishlist-target'))$('wishlist-target').value=backSearch.list;
  if(backSearch.sort!==null)$('sort').value=backSearch.sort;
  queued=backSearch.queued;
 }
 root.querySelectorAll('[data-mode]').forEach(e=>e.hidden=e.dataset.mode!==value('mode'));
 countQueue();syncOptions();
 restoreReview();
 if(backSearch){
  if(kept && !kept.sent)showIntake();   // a review that may have been added already stays in view with its warning; Back leads to the search
  queued=backSearch.queued;countQueue();syncOptions();
 }
 // Contract shared with bw-add-scan.js (Scan tab): only these helpers are exposed for the scan session.
 window.BrickAdd.scan = {
  root, post, picture, identity, askPicture, rowCopies, listId, value, message,
  guarded, barOf, countQueue, applyScanReview,
  setHook(hook) { scanHook = hook; },
 };
 if(value('mode')==='search')runSearch();
 if(openWaiting)openFromAddress();
})();
