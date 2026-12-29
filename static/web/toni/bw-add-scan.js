/* Scan tab session controller (#2005).
   Uses only the contract exposed by bw-add.js on window.BrickAdd.scan:
   {root, post, picture, identity, askPicture, rowCopies, listId, value, message,
    guarded, barOf, countQueue, applyScanReview, setHook}.
   All HTTP requests go through window.BrickRequest (via api.post); all server text
   is inserted with textContent via el(). */
(() => {
 'use strict';
 const api = window.BrickAdd?.scan;
 const req = window.BrickRequest;
 if (!api || !req) return;
 const {root} = api;
 const {el, say} = req;
 const STORAGE_KEY = 'bw-add-scan';
 const COND_LABELS = {new: 'New', used: 'Used'};
 const COMP_LABELS = {sealed: 'Sealed', complete: 'Complete', incomplete: 'Incomplete'};
 const VALID_WHERE = ['owned', 'wishlist'];
 const VALID_COND = ['new', 'used'];
 const VALID_COMP = ['sealed', 'complete', 'incomplete'];
 const MOST = 500;      // the server's limit for one review; the rest stays on the list
 // These two answers leave no row: a notice above the list says what to do, until the next scan.
 const ALERTS = {
  check: {icon: 'warn', text: 'This is not a full barcode. Scan it again.'},
  key: {icon: 'key', text: 'Scanning needs a Brickset key. Barcodes are looked up there. Set numbers work without a key.'},
 };
 const ICONS = {
  check: 'M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18zM8.5 12.5l2.5 2.5 4.5-5',
  info: 'M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18zM12 11v5M12 8h.01',
  warn: 'M12 3L2 20h20zM12 9v5M12 17h.01',
  key: 'M8 11a4 4 0 1 0 0 8a4 4 0 0 0 0-8zM11 12l9-9M16 7l3 3',
  barcode: 'M4 6v12M7 6v12M10 6v12M12 6v12M15 6v12M17 6v12M20 6v12',
 };

 const readOnly = root.hasAttribute('data-read-only');
 const isDemo = window.BrickWorkDemo?.isDemo === true;
 const keysUrl = root.dataset.keysUrl || '/manage/catalogues';

 const q = sel => root.querySelector(sel);
 const qa = sel => root.querySelectorAll(sel);
 const demoBanner = q('[data-scan-demo]');
 const bodyWrap = q('[data-scan-body]');
 const input = q('[data-scan-input]');
 const announceEl = q('[data-scan-announce]');
 const alertEl = q('[data-scan-alert]');
 const listEl = q('[data-scan-list]');

 const freshState = () => ({
  where: 'owned',
  condition: 'new',
  completeness: 'sealed',
  reviewed: null,      // {batch, rows: [[row id, quantity]]} of the review on the page
  rows: [],
 });

 const cleanProblem = raw => {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  const sets = Array.isArray(raw.sets)
   ? raw.sets
      .filter(s => s && typeof s === 'object' && typeof s.number === 'string' && s.number.trim())
      .map(s => ({number: s.number.trim(), name: typeof s.name === 'string' ? s.name : '', image: s.image ?? null}))
   : [];
  return {
   state: typeof raw.state === 'string' && raw.state ? raw.state : 'none',
   reason: typeof raw.reason === 'string' ? raw.reason : '',
   sets,
  };
 };

 const cleanRow = raw => {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  const code = typeof raw.code === 'string' ? raw.code.trim() : '';
  if (!code) return null;
  return {
   id: typeof raw.id === 'string' && raw.id ? raw.id : code,
   code,
   lookup: typeof raw.lookup === 'string' && raw.lookup.trim() ? raw.lookup.trim() : code,
   number: typeof raw.number === 'string' && raw.number ? raw.number : null,
   item_id: Number.isInteger(raw.item_id) ? raw.item_id : null,
   name: typeof raw.name === 'string' ? raw.name : '',
   theme: typeof raw.theme === 'string' ? raw.theme : '',
   year: raw.year != null && raw.year !== '' ? raw.year : null,
   picture: raw.picture ?? null,
   quantity: api.rowCopies({quantity: raw.quantity}),
   condition: VALID_COND.includes(raw.condition) ? raw.condition : 'new',
   completeness: VALID_COMP.includes(raw.completeness) ? raw.completeness : 'sealed',
   problem: cleanProblem(raw.problem),
   before: cleanProblem(raw.before),
   added: Number.isInteger(raw.added) ? raw.added : 0,      // copies a typed quantity put on the row for this lookup
   owned: Number.isFinite(Number(raw.owned)) ? Math.max(0, Number(raw.owned)) : 0,
   unknown: raw.unknown === true,
   pending: raw.pending === true,
   notice: typeof raw.notice === 'string' ? raw.notice : '',
  };
 };

 const loadState = () => {
  let saved = null;
  try { saved = JSON.parse(window.sessionStorage?.getItem(STORAGE_KEY)); } catch (_) { return freshState(); }
  if (!saved || typeof saved !== 'object' || Array.isArray(saved)) return freshState();
  const seen = new Set();
  const rows = [];
  if (Array.isArray(saved.rows)) {
   for (const raw of saved.rows) {
    const row = cleanRow(raw);
    if (!row || seen.has(row.id) || ALERTS[row.problem?.state]) continue;
    seen.add(row.id);
    rows.push(row);
   }
  }
  const old = saved.reviewed;
  const reviewed = typeof old?.batch === 'string' && Array.isArray(old.rows)
   ? {batch: old.batch, rows: old.rows.filter(r => Array.isArray(r) && seen.has(r[0]) && Number.isInteger(r[1]))}
   : null;
  return {
   where: VALID_WHERE.includes(saved.where) ? saved.where : 'owned',
   condition: VALID_COND.includes(saved.condition) ? saved.condition : 'new',
   completeness: VALID_COMP.includes(saved.completeness) ? saved.completeness : 'sealed',
   reviewed,
   rows,
  };
 };

 const state = (readOnly || isDemo) ? freshState() : loadState();
 const save = () => {
  if (readOnly || isDemo) return;
  try { window.sessionStorage?.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (_) {}
 };

 // The camera (bw-add-camera.js) scans without a field: it takes no focus, and its own line says what happened.
 const changeHooks = [], reviewHooks = [];
 const merged = new Map();      // row id -> id of the row its lookup joined it to
 let noFocus = false, muted = false, spoken = null;
 const notify = (text, id) => changeHooks.forEach(fn => fn(text, id));
 const forgetMerged = id => merged.forEach((into, from) => { if (into === id) merged.delete(from); });
 const announce = (text, id) => {
  if (muted || (id != null && spoken?.(id))) return;
  if (announceEl) announceEl.textContent = String(text || '');
 };

 const put = (node, ...children) => {
  node.append(...children);
  return node;
 };

 const icon = name => {
  if (!document.createElementNS) return el('span', undefined, 'bw-scan-icon');
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('class', 'bw-scan-icon');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  const line = document.createElementNS(ns, 'path');
  line.setAttribute('d', ICONS[name]);
  svg.append(line);
  return svg;
 };

 let alerts = 0;
 const clearAlert = () => {
  if (!alertEl) return;
  alertEl.replaceChildren();
  alertEl.hidden = true;
 };

 const showAlert = (kind, id) => {
  const {icon: iconName, text} = ALERTS[kind];
  alerts += 1;
  announce(text, id);
  notify(text, id);
  if (!alertEl) return;
  alertEl.replaceChildren(icon(iconName), el('span', text));
  if (kind === 'key') {
   const link = el('a', 'Add a key', 'button');
   link.href = keysUrl;
   alertEl.append(link);
  }
  alertEl.hidden = false;
 };

 const readyRows = () => state.rows.filter(r => !r.pending && !r.problem);
 const countWord = n => `${n} ${n === 1 ? 'set' : 'sets'}`;
 // A set still being looked up counts (frame 259); Review waits for its answer.
 const setCount = () => state.rows.filter(r => !r.problem).reduce((total, r) => total + api.rowCopies(r), 0);
 const summary = () => {
  const n = setCount();
  return {
   line: n ? `${countWord(n)} scanned` : 'Nothing scanned yet',
   label: `Review ${countWord(n)}`,
   disabled: readyRows().length === 0,
  };
 };

 const syncDefaultsUI = () => {
  qa('input[name="scan-where"]').forEach(r => { r.checked = r.value === state.where; });
  qa('input[name="scan-condition"]').forEach(r => { r.checked = r.value === state.condition; });
  qa('input[name="scan-completeness"]').forEach(r => { r.checked = r.value === state.completeness; });
  const isWish = state.where === 'wishlist';
  qa('[data-scan-detail]').forEach(node => { node.hidden = isWish; });
 };

 const findRow = id => state.rows.find(r => r.id === id) || null;
 // Two scans of one set share a row only in the same condition and completeness; a wish has neither.
 const sameState = (a, b) => state.where === 'wishlist' || (a.condition === b.condition && a.completeness === b.completeness);
 const findMatchingRow = (item, live) => {
  const num = item.number || item.label || '';
  return state.rows.find(r => r !== live && !r.pending && !r.problem && sameState(r, live)
   && (item.item_id != null ? r.item_id === item.item_id : Boolean(num) && r.number === num)) || null;
 };
 const newId = code => {
  let id = code;
  for (let n = 2; findRow(id) || merged.has(id); n += 1) id = `${code}#${n}`;
  return id;
 };

 const queue = [];
 let inFlight = false;
 const waiting = [];
 let expandedId = null;

 const makeSelect = (options, current, label, attrName, attrVal, onChange) => {
  const select = el('select');
  select.setAttribute('aria-label', label);
  select.setAttribute(attrName, attrVal);
  options.forEach(([val, text]) => {
   const opt = el('option', text);
   opt.value = val;
   select.append(opt);
  });
  select.value = current;
  select.addEventListener('change', () => onChange(select.value));
  return select;
 };

 const removeRow = id => {
  const idx = state.rows.findIndex(r => r.id === id);
  if (idx === -1) return;
  const removed = state.rows[idx];
  state.rows.splice(idx, 1);
  forgetMerged(id);
  if (expandedId === id) expandedId = null;
  if (state.reviewed) state.reviewed.rows = state.reviewed.rows.filter(([reviewed]) => reviewed !== id);      // a later scan can get this id
  save();
  render();
  api.countQueue();
  announce(`Removed ${removed.name || removed.number || removed.code}`);
  if (!noFocus) input?.focus();      // the next scan must land in the field, never in a quantity
 };

 const dropRow = row => {
  const idx = state.rows.indexOf(row);
  if (idx !== -1) state.rows.splice(idx, 1);
  forgetMerged(row.id);
  if (expandedId === row.id) expandedId = null;
 };

 // A full EAN-13 or UPC-A with a right check digit.
 const isBarcode = text => {
  if (!/^[0-9]{12,13}$/.test(text)) return false;
  const digits = Array.from(text.padStart(13, '0'), Number);
  return digits.reduce((sum, d, i) => sum + d * (i % 2 ? 3 : 1), 0) % 10 === 0;
 };
 // A barcode scanned behind something typed: {front, code}, or null. Behind a typed 10 the twelve digits count, not "0" and the twelve,
 // unless this scanner sends its codes with that zero, as a row on the list shows.
 const splitScan = text => {
  if (isBarcode(text)) return {front: '', code: text};
  const tails = [text.slice(-13), text.slice(-12)].filter(isBarcode);
  const zeros = state.rows.some(row => /^0[0-9]{12}$/.test(row.code));
  const code = tails.length > 1 && tails[0][0] === '0' && !zeros ? tails[1] : tails[0];
  return code ? {front: text.slice(0, text.length - code.length), code} : null;
 };
 // "10305-1 x2" or "10305-1, 2", as Paste reads it.
 const readTyped = raw => {
  const text = String(raw || '').trim();
  const match = text.match(/^(\S+?)(?:\s+[x×]\s*([0-9]+)|\s*,\s*([1-9][0-9]?))$/);
  return match ? {code: match[1], count: Math.min(9999, api.rowCopies({quantity: match[2] || match[3]}))} : {code: text, count: 1};
 };

 const enqueueLookup = (id, lookupCode) => {
  const existing = queue.find(entry => entry.id === id);
  if (existing) existing.lookup = lookupCode;
  else queue.push({id, lookup: lookupCode});
  drainQueue();
 };

 const retryRow = (row, lookupCode) => {
  const target = String(lookupCode || row.code).trim();
  row.lookup = target;
  row.pending = true;
  row.before = row.problem;
  row.problem = null;
  row.notice = '';
  save();
  render();
  api.countQueue();
  if (!noFocus) input?.focus();
  announce(`Looking up ${target}`);
  enqueueLookup(row.id, target);
 };

 const askRowPicture = row => {
  if (row.picture || row.item_id == null || row.unknown) return;
  const target = {
   item_id: row.item_id,
   name: row.name,
   label: row.number,
   number: row.number,
   unknown: row.unknown,
   kind: 'set',
   get image() { return row.picture; },
   set image(val) {
    if (!val) return;
    row.picture = val;
    if (findRow(row.id) === row) {
     save();
     syncRowSnapshot(row);
    }
   },
  };
  api.askPicture(target);
 };

 const problemSentence = (problem, code) => {
  if (problem.state === 'none' && problem.reason) return problem.reason;      // a typed number the server refused
  if (problem.state === 'none') return `No set found for ${code}. Type the set number instead.`;
  if (problem.state === 'several') return 'This barcode belongs to more than one set. Choose yours.';
  if (problem.state === 'unreachable') return 'Brickset did not answer. The barcode stays here.';
  if (problem.state === 'limit') return "Brickset's daily limit is used up. Try again tomorrow. The barcode stays here.";
  // States refused, off, later and failed requests (no frame): the server reason or the say() text.
  return problem.reason || 'Could not look up this barcode.';
 };

 // The quantity a row had before digits were typed into its field: a scan into that field puts it back.
 const held = new WeakMap();
 const drainQueue = async () => {
  if (inFlight || readOnly || isDemo) return;
  while (queue.length) {
   const entry = queue.shift();
   const row = findRow(entry.id);
   if (!row || !row.pending) continue;
   inFlight = true;
   try {
    const result = await api.post('/review', {
     mode: 'paste',
     type: 'set',
     scan: true,
     where: state.where,
     list_id: api.listId(),
     map_wanted_ids: false,
     text: entry.lookup,
    }, 'read');
    const live = findRow(entry.id);
    if (!live) continue;
    if (result && Array.isArray(result.items) && result.items.length > 0) {
     const item = result.items[0];
     const match = findMatchingRow(item, live);
     if (match) {
      match.quantity = api.rowCopies(match) + api.rowCopies(live);
      if (held.has(match)) held.set(match, held.get(match) + api.rowCopies(live));
      match.notice = `Scanned again, now ${match.quantity}`;
      dropRow(live);
      merged.set(live.id, match.id);
      announce(`${match.name || match.number}, Scanned again, now ${match.quantity}`, live.id);
     } else {
      live.number = item.number || item.label || entry.lookup;
      live.item_id = Number.isInteger(item.item_id) ? item.item_id : null;
      live.name = item.name || live.number;
      live.theme = item.theme || '';
      live.year = item.year != null ? item.year : null;
      live.picture = item.image ?? null;
      live.owned = Number.isFinite(Number(item.owned)) ? Math.max(0, Number(item.owned)) : 0;
      live.unknown = Boolean(item.unknown || live.item_id == null);
      live.problem = null;
      live.before = null;
      live.added = 0;
      live.pending = false;
      announce(`${live.name}, ${live.number}`, live.id);
      if (!live.picture && live.item_id != null && !live.unknown) {
       askRowPicture(live);
      }
     }
    } else {
     const u = result?.unresolved?.[0];
     const bc = u?.barcode && typeof u.barcode === 'object' ? u.barcode : null;
     const problem = cleanProblem({state: bc?.state || 'none', reason: u?.reason || '', sets: bc?.sets});
     // Without sets to choose from the card asks for the number.
     if (bc && (problem.state === 'none' || (problem.state === 'several' && !problem.sets.length))) Object.assign(problem, {state: 'none', reason: ''});
     if (ALERTS[problem.state]) {
      if (live.before) Object.assign(live, {problem: live.before, before: null, pending: false, lookup: live.code, quantity: Math.max(1, api.rowCopies(live) - (live.added || 0)), added: 0});
      else dropRow(live);
      showAlert(problem.state, live.id);
     } else {
      live.pending = false;
      live.before = null;
      live.added = 0;
      live.problem = problem;
      announce(problemSentence(problem, live.code), live.id);
     }
    }
   } catch (error) {
    const live = findRow(entry.id);
    if (live) {
     live.pending = false;
     live.before = null;
     live.added = 0;
     live.problem = {state: 'error', reason: say(error, 'read'), sets: []};
     announce(problemSentence(live.problem, live.code), live.id);
    }
   } finally {
    inFlight = false;
    save();
    render();
    api.countQueue();
   }
  }
  waiting.splice(0).forEach(done => done());
 };

 const makeButton = (label, className, attrs, onClick) => {
  const btn = el('button', label, className);
  btn.type = 'button';
  Object.entries(attrs || {}).forEach(([k, v]) => btn.setAttribute(k, v));
  btn.addEventListener('click', onClick);
  return btn;
 };

 const tile = picRow => {
  const node = api.picture(picRow);
  if (!picRow.image) node.textContent = 'No image';
  return node;
 };

 const field = (text, control, className) => put(el('label', undefined, `bw-scan-ctrl ${className}`), el('span', text), control);

 const renderProblemCard = row => {
  const p = row.problem;
  const card = el('article', undefined, 'bw-scan-row bw-scan-box');
  card.setAttribute('data-scan-code', row.id);
  const media = put(el('span', undefined, 'bw-scan-bc'), icon('barcode'));
  const body = put(el('div', undefined, 'bw-scan-rtext'),
   el('span', row.code, 'bw-scan-code'),
   el('p', problemSentence(p, row.code), 'bw-scan-why'));
  card.append(media, body);

  if (p.state === 'several') {
   const cands = el('div', undefined, 'bw-scan-cands');
   p.sets.forEach(option => {
    const picture = tile({image: option.image, item_id: null, name: option.name, label: option.number, number: option.number});
    const info = put(el('div'), el('span', option.number, 'bw-scan-code'), el('b', option.name));
    const choose = makeButton('Choose', 'button', {'data-scan-choose': option.number}, () => retryRow(row, option.number));
    cands.append(put(el('div', undefined, 'bw-scan-cand'), picture, info, choose));
   });
   card.append(cands);
   return card;
  }

  const ctrl = el('div', undefined, 'bw-scan-rctrl');
  const remove = makeButton('Remove', 'button', {'data-scan-remove': row.id}, () => removeRow(row.id));
  if (p.state === 'none') {
   const setInput = el('input');
   setInput.type = 'text';
   setInput.setAttribute('data-scan-set-input', row.id);
   setInput.setAttribute('autocomplete', 'off');
   setInput.setAttribute('placeholder', '10305-1');
   const submitLookup = () => {
    const typed = readTyped(setInput.value);
    if (!typed.code) { setInput.focus(); return; }
    const scanned = splitScan(typed.code);
    if (scanned) { setInput.value = scanned.front; submitCode(scanned.code, typed.count); return; }      // the next box, scanned into this field
    if (typed.count > 1) {
     row.added = typed.count - api.rowCopies(row);
     row.quantity = typed.count;
    }
    retryRow(row, typed.code);
   };
   setInput.addEventListener('keydown', event => {
    if (event.key === 'Enter') { event.preventDefault(); submitLookup(); }
   });
   ctrl.append(field('Set number', setInput, 'bw-scan-setno'),
    makeButton('Look up', 'button', {'data-scan-lookup': row.id}, submitLookup), remove);
  } else {
   ctrl.append(makeButton('Try again', 'button', {'data-scan-retry': row.id}, () => retryRow(row, row.lookup || row.code)), remove);
  }
  card.append(ctrl);
  return card;
 };

 const summaryText = row => {
  const qty = api.rowCopies(row);
  if (state.where === 'wishlist') return `${qty} ×`;
  return `${qty} × ${COND_LABELS[row.condition] || 'New'} · ${COMP_LABELS[row.completeness] || 'Sealed'}`;
 };

 // A found or a pending set: the text, the Change bar (narrow screens) and the controls.
 const renderRow = row => {
  const isOpen = expandedId === row.id;
  const card = el('article', undefined, `bw-scan-row bw-scan-item${isOpen ? ' bw-scan-open' : ''}`);
  card.setAttribute('data-scan-code', row.id);
  const picture = row.pending
   ? el('span', 'No image', 'bw-add-picture bw-add-no-image')
   : tile({image: row.picture, item_id: row.item_id, name: row.name, label: row.number, number: row.number, unknown: row.unknown});

  const body = el('div', undefined, 'bw-scan-rtext');
  const notes = [];
  const addNote = (text, iconName) => {
   const note = put(el('p', undefined, 'bw-scan-note'), icon(iconName), el('span', text));
   notes.push(note);
   return note;
  };
  if (row.notice) addNote(row.notice, 'check').setAttribute('data-scan-repeat', '');
  if (row.pending) {
   const spinner = el('span', undefined, 'bw-scan-spinner');
   spinner.setAttribute('aria-hidden', 'true');
   body.append(put(el('strong'), spinner, el('span', `Looking up ${row.lookup || row.code}`)));
  } else {
   if (row.number && row.number !== row.name) body.append(el('span', row.number, 'bw-scan-code'));
   body.append(el('strong', row.name || row.number || row.code));
   const meta = [row.theme, row.year].filter(v => v != null && String(v).trim() !== '').join(' · ');
   if (meta) body.append(el('span', meta, 'bw-scan-meta'));
   if (row.owned > 0) addNote(`You own ${row.owned} already`, 'info');
   if (row.unknown) addNote('Not in your catalogue, can still be added', 'info');
  }
  body.append(...notes);

  const sumEl = el('span', summaryText(row));
  sumEl.setAttribute('data-scan-summary', '');
  const attr = isOpen ? 'data-scan-close' : 'data-scan-toggle';
  const sum = makeButton('', 'bw-scan-sum', {[attr]: row.id, 'aria-expanded': String(isOpen)}, () => {
   expandedId = isOpen ? null : row.id;
   render();
   const wanted = isOpen ? 'scanToggle' : 'scanQty';
   const selector = isOpen ? '[data-scan-toggle]' : '[data-scan-qty]';
   Array.from(listEl?.querySelectorAll(selector) || []).find(n => n.dataset[wanted] === row.id)?.focus();
  });
  sum.append(sumEl, el('b', isOpen ? 'Close' : 'Change'));

  const changed = () => {
   const shown = card.querySelector('[data-scan-summary]');      // keepControls can have replaced the first one
   if (shown) shown.textContent = summaryText(row);
   save();
   syncRowSnapshot(row);
   notify();
  };
  const ctrl = el('div', undefined, 'bw-scan-rctrl');
  const qtyInput = el('input');
  qtyInput.type = 'number';
  qtyInput.min = '1';
  qtyInput.max = '9999';
  qtyInput.value = String(api.rowCopies(row));
  qtyInput.setAttribute('data-scan-qty', row.id);
  // A scanner can type into this field: select what stands there, and take more than four digits with Enter as a scan.
  if (!held.has(row)) held.set(row, api.rowCopies(row));
  const setQuantity = quantity => {
   row.quantity = quantity;
   row.added = 0;
   qtyInput.value = String(quantity);
   changed();
   api.countQueue();
  };
  qtyInput.addEventListener('focus', () => { held.set(row, api.rowCopies(row)); qtyInput.select?.(); });
  qtyInput.addEventListener('change', () => { held.set(row, api.rowCopies(row)); qtyInput.value = String(held.get(row)); });
  qtyInput.addEventListener('keydown', event => {
   if (event.key !== 'Enter') return;
   event.preventDefault();
   const typed = String(qtyInput.value || '').trim();
   if (!/^[0-9]{5,}$/.test(typed)) return;
   // A quantity typed just before stands in front of the barcode.
   const {front, code} = splitScan(typed) || {front: '', code: typed};
   setQuantity(/^[0-9]{1,4}$/.test(front) && Number(front) ? Number(front) : held.get(row));
   submitCode(code);
  });
  qtyInput.addEventListener('input', () => {
   if (Number(qtyInput.value) > 9999) { row.quantity = held.get(row); changed(); api.countQueue(); return; }
   row.quantity = api.rowCopies({quantity: qtyInput.value});
   row.added = 0;      // the number typed here is the one that counts
   row.notice = '';
   card.querySelector('[data-scan-repeat]')?.remove();
   changed();
   api.countQueue();
  });
  ctrl.append(field('Quantity', qtyInput, 'bw-scan-qty'));
  if (state.where !== 'wishlist') {
   const name = row.name || row.number || row.code;
   ctrl.append(
    field('Condition', makeSelect(Object.entries(COND_LABELS), row.condition, `Condition for ${name}`, 'data-scan-cond', row.id, val => {
     if (VALID_COND.includes(val)) row.condition = val;
     changed();
    }), 'bw-scan-cond'),
    field('Completeness', makeSelect(Object.entries(COMP_LABELS), row.completeness, `Completeness for ${name}`, 'data-scan-comp', row.id, val => {
     if (VALID_COMP.includes(val)) row.completeness = val;
     changed();
    }), 'bw-scan-comp'));
  }
  ctrl.append(makeButton('Remove', 'button', {'data-scan-remove': row.id}, () => removeRow(row.id)));
  card.append(picture, body, sum, ctrl);
  return card;
 };

 const renderedRows = new Map();
 const rowSnapshot = row => JSON.stringify({
  id: row.id,
  code: row.code,
  lookup: row.lookup,
  number: row.number,
  item_id: row.item_id,
  name: row.name,
  theme: row.theme,
  year: row.year,
  picture: row.picture,
  quantity: api.rowCopies(row),
  condition: row.condition,
  completeness: row.completeness,
  problem: row.problem,
  owned: row.owned,
  unknown: row.unknown,
  pending: row.pending,
  notice: row.notice,
  open: expandedId === row.id,
  where: state.where,
 });
 const syncRowSnapshot = row => {
  const entry = renderedRows.get(row.id);
  if (entry) entry.snapshot = rowSnapshot(row);
 };
 const buildRowNode = row => (
  !row.pending && row.problem ? renderProblemCard(row) : renderRow(row)
 );

 // A row whose quantity, condition or completeness has the focus keeps those controls: only the rest is drawn again.
 const keepControls = (old, fresh) => {
  const ctrl = old.querySelector('.bw-scan-rctrl'), next = fresh.querySelector('.bw-scan-rctrl');
  if (!ctrl || !next || !document.activeElement?.closest?.('.bw-scan-ctrl') || document.activeElement.closest('[data-scan-code]') !== old) return false;
  if (old.classList.contains('bw-scan-box') || fresh.classList.contains('bw-scan-box')) return false;
  Array.from(old.children).forEach(child => { if (child !== ctrl) child.remove(); });
  Array.from(fresh.children).forEach(child => { if (child !== next) ctrl.before(child); });
  Array.from(next.querySelectorAll('input, select')).forEach((control, index) => {
   const mine = ctrl.querySelectorAll('input, select')[index];
   if (!mine) return;
   if (control.hasAttribute('aria-label')) mine.setAttribute('aria-label', control.getAttribute('aria-label'));
   if (mine === document.activeElement && Number(mine.value) > 9999) return;      // a scan is on its way into this field
   if (mine !== document.activeElement || api.rowCopies({quantity: mine.value}) !== api.rowCopies({quantity: control.value})) mine.value = control.value;
  });
  return true;
 };

 const render = () => {
  if (!listEl) return;
  const active = document.activeElement;
  const inList = Boolean(active?.closest?.('[data-scan-list]'));
  renderList();
  if (inList && !active.closest('[data-scan-list]')) {
   // The control in use was drawn again: its successor keeps the focus, else the scan field gets it.
   const key = ['scanQty', 'scanCond', 'scanComp', 'scanRemove', 'scanToggle', 'scanClose'].find(k => active.dataset[k]);
   const next = key && Array.from(listEl.querySelectorAll('button, input, select')).find(n => n.dataset[key] === active.dataset[key]);
   (next || (noFocus ? null : input))?.focus();
  }
  notify();
 };

 const renderList = () => {
  if (!state.rows.length) {
   renderedRows.clear();
   if (!listEl.querySelector('[data-scan-empty]')) {
    const empty = el('div', undefined, 'bw-scan-empty');
    empty.setAttribute('data-scan-empty', '');
    empty.append(el('p', 'Scanned sets appear here.'));
    listEl.replaceChildren(empty);
   }
   return;
  }
  const emptyEl = listEl.querySelector('[data-scan-empty]');
  if (emptyEl) emptyEl.remove();
  const liveIds = new Set(state.rows.map(r => r.id));
  Array.from(listEl.querySelectorAll('[data-scan-code]')).forEach(node => {
   if (!liveIds.has(node.dataset.scanCode)) node.remove();
  });
  for (const code of Array.from(renderedRows.keys())) {
   if (!liveIds.has(code)) renderedRows.delete(code);
  }
  state.rows.forEach((row, index) => {
   const snap = rowSnapshot(row);
   const prev = renderedRows.get(row.id);
   let node;
   if (prev && prev.node.parentElement === listEl) {
    if (prev.snapshot === snap) {
     node = prev.node;
    } else {
     node = buildRowNode(row);
     if (keepControls(prev.node, node)) node = prev.node;
     else prev.node.replaceWith(node);
     renderedRows.set(row.id, {node, snapshot: snap});
    }
   } else {
    node = buildRowNode(row);
    renderedRows.set(row.id, {node, snapshot: snap});
    const ref = listEl.children[index];
    if (ref) ref.before(node);
    else listEl.append(node);
   }
   const atIndex = listEl.children[index];
   if (atIndex !== node) {
    if (atIndex) atIndex.before(node);
    else listEl.append(node);
   }
  });
 };

 // Returns the id of the row it created or raised.
 const submitCode = (raw, times) => {
  const {code, count: typedCount} = readTyped(raw), count = times || typedCount;
  if (input && !noFocus) {
   input.value = '';
   input.focus();
  }
  if (!code || readOnly || isDemo) return null;
  clearAlert();
  const existing = state.rows.find(r => r.code === code && sameState(r, state)) || null;
  const known = existing ? null : state.rows.find(r => r.code === code && !r.pending && !r.problem);
  if (existing && !existing.problem) {
   existing.quantity = api.rowCopies(existing) + count;
   existing.notice = `Scanned again, now ${existing.quantity}`;
   save();
   render();
   api.countQueue();
   announce(`${existing.name || existing.number || code}, Scanned again, now ${existing.quantity}`);
   return existing.id;
  }
  if (existing && existing.problem) {
   existing.quantity = api.rowCopies(existing) + count;
   retryRow(existing, code);
   return existing.id;
  }
  const row = {
   ...(known || {lookup: code, number: null, item_id: null, name: '', theme: '', year: null, picture: null, owned: 0, unknown: false}),
   id: newId(code),
   code,
   quantity: count,
   condition: state.condition,
   completeness: state.completeness,
   problem: null,
   before: null,
   pending: !known,
   notice: '',
  };
  state.rows.unshift(row);
  save();
  render();
  api.countQueue();
  if (known) {      // the same set in another condition: nothing to look up
   announce(`${row.name || row.number || code}, ${summaryText(row)}`);
   askRowPicture(row);
   return row.id;
  }
  announce(`Looking up ${code}`);
  enqueueLookup(row.id, code);
  return row.id;
 };

 // The row an id stands for now, also after its lookup joined it to another.
 const follow = id => {
  let at = id;
  while (!findRow(at) && merged.has(at)) at = merged.get(at);
  return findRow(at);
 };
 const cameraSession = {
  scan(code) {
   noFocus = muted = true;
   try { return submitCode(String(code), 1); }
   finally { noFocus = muted = false; }
  },
  undo(id) {
   const row = follow(id);
   if (!row) return;
   noFocus = true;
   try {
    const quantity = api.rowCopies(row);
    if (quantity < 2) { removeRow(row.id); return; }
    row.quantity = quantity - 1;
    row.notice = '';
    if (held.has(row)) held.set(row, row.quantity);
    announce(`${row.name || row.number || row.code}, now ${row.quantity}`);
    save();
    render();
    api.countQueue();
   } finally {
    noFocus = false;
   }
  },
  row(id) {
   const row = follow(id);
   return row ? {...row, sentence: !row.pending && row.problem ? problemSentence(row.problem, row.code) : ''} : null;
  },
  count: setCount,
  onChange(fn) { changeHooks.push(fn); },
  onReview(fn) { reviewHooks.push(fn); },
  setSpoken(fn) { spoken = fn; },      // fn(id): something else already announces that row
 };

 const review = async () => {
  reviewHooks.forEach(fn => fn());
  // Row by row: one card removed while another lookup fails leaves the number of cards the same.
  const before = new Map(state.rows.filter(r => r.problem).map(r => [r.id, r.problem])), alertsBefore = alerts;
  if (state.rows.some(r => r.pending)) await new Promise(done => { waiting.push(done); });
  if (state.rows.some(r => r.problem && before.get(r.id) !== r.problem) || alerts > alertsBefore) return;      // the new card or notice needs an answer first
  const ready = readyRows().slice(0, MOST);
  if (!ready.length) return;
  const isWish = state.where === 'wishlist';
  const items = ready.map(row => {
   const qty = api.rowCopies(row);
   const base = row.item_id != null
    ? {item_id: row.item_id, color_id: null, quantity: qty}
    : {item_id: null, kind: 'set', number: row.number, color_id: null, quantity: qty};
   return isWish ? base : {...base, condition: row.condition};
  });
  const payload = {
   type: 'set',
   where: state.where,
   mode: 'search',
   list_id: api.listId(),
   map_wanted_ids: false,
   items,
  };
  // What was sent, by value: the list can change while the request runs.
  const remaining = ready.map((row, index) => ({row: {...row}, quantity: items[index].quantity, condition: row.condition, completeness: row.completeness}));
  const result = await api.post('/review', payload, 'read');
  // Each returned line belongs to one row; a row the server refused has none, and stays on the list after Add.
  const reviewedRows = [];
  const lines = (Array.isArray(result.items) ? result.items : []).map(item => {
   const index = remaining.findIndex(({row}) => (item.item_id != null && row.item_id === item.item_id) || row.number === item.number);
   if (index === -1) return item;
   const [src] = remaining.splice(index, 1);
   reviewedRows.push([src.row.id, src.quantity]);
   return isWish ? item : {...item, condition: src.condition, completeness: src.completeness};
  });
  if (reviewedRows.length) state.reviewed = {batch: result.batch, rows: reviewedRows};      // else the page keeps the review before
  save();
  api.applyScanReview(result, () => lines);
 };

 // Only the Add of the scan's own review takes sets off the list, and only as many as it held: a scan made meanwhile stays.
 const onConfirmed = batch => {
  const reviewed = state.reviewed;
  if (!reviewed || reviewed.batch !== batch) return;
  const added = new Map(reviewed.rows);
  state.rows = state.rows.filter(row => {
   if (!added.has(row.id)) return true;
   const left = api.rowCopies(row) - added.get(row.id);
   if (left > 0) Object.assign(row, {quantity: left, notice: ''});
   else forgetMerged(row.id);
   return left > 0;
  });
  state.reviewed = null;
  if (expandedId && !findRow(expandedId)) expandedId = null;
  save();
  render();
  api.countQueue();
 };

 const onDiscarded = () => {
  if (!state.reviewed) return;
  state.reviewed = null;
  save();
 };

 api.setHook({summary, review, onConfirmed, onDiscarded});

 if (readOnly) {
  api.countQueue();
  return;
 }
 if (isDemo) {
  if (demoBanner) demoBanner.hidden = false;
  if (bodyWrap) bodyWrap.hidden = true;
  api.countQueue();
  return;
 }

 api.session = cameraSession;

 qa('input[name="scan-where"]').forEach(radio => radio.addEventListener('change', () => {
  if (!VALID_WHERE.includes(radio.value) || !radio.checked) return;
  state.where = radio.value;
  save();
  syncDefaultsUI();
  render();
 }));
 qa('input[name="scan-condition"]').forEach(radio => radio.addEventListener('change', () => {
  if (!VALID_COND.includes(radio.value) || !radio.checked) return;
  state.condition = radio.value;
  save();
 }));
 qa('input[name="scan-completeness"]').forEach(radio => radio.addEventListener('change', () => {
  if (!VALID_COMP.includes(radio.value) || !radio.checked) return;
  state.completeness = radio.value;
  save();
 }));

 input?.addEventListener('keydown', event => {
  if (event.key === 'Enter') {
   event.preventDefault();
   submitCode(input.value);
  }
 });

 // A scanner types wherever the focus is. While Scan is open, a digit typed outside a text field belongs to the scan field.
 document.addEventListener('keydown', event => {
  if (!input || !/^[0-9]$/.test(event.key || '') || event.ctrlKey || event.metaKey || event.altKey) return;
  if (!q('input[name="mode"][value="scan"]')?.checked || q('[data-intake]')?.hidden) return;
  const at = document.activeElement;
  if (at?.isContentEditable || at?.tagName === 'TEXTAREA' || at?.closest?.('dialog')) return;
  if (at?.tagName === 'INPUT' && !['radio', 'checkbox', 'button', 'submit'].includes(at.type)) return;
  input.focus();
 });

 syncDefaultsUI();
 render();
 api.countQueue();

 // The field has the focus when Scan opens, so a scanner can type at once.
 qa('input[name="mode"]').forEach(radio => radio.addEventListener('change', () => {
  if (radio.value === 'scan' && radio.checked) input?.focus();
 }));
 if (q('input[name="mode"][value="scan"]')?.checked) input?.focus();

 // Re-ask any lookup interrupted by a page reload, in order.
 state.rows.filter(r => r.pending).forEach(r => enqueueLookup(r.id, r.lookup || r.code));
})();
