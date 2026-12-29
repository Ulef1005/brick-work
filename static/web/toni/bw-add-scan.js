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

 const readOnly = root.hasAttribute('data-read-only');
 const isDemo = window.BrickWorkDemo?.isDemo === true;
 const keysUrl = root.dataset.keysUrl || '/manage/catalogues';

 const q = sel => root.querySelector(sel);
 const qa = sel => root.querySelectorAll(sel);
 const demoBanner = q('[data-scan-demo]');
 const bodyWrap = q('[data-scan-body]');
 const input = q('[data-scan-input]');
 const announceEl = q('[data-scan-announce]');
 const listEl = q('[data-scan-list]');

 const freshState = () => ({
  where: 'owned',
  condition: 'new',
  completeness: 'sealed',
  reviewedCodes: [],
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
    if (!row || seen.has(row.code)) continue;
    seen.add(row.code);
    rows.push(row);
   }
  }
  const reviewedCodes = Array.isArray(saved.reviewedCodes)
   ? saved.reviewedCodes.filter(c => typeof c === 'string' && seen.has(c))
   : [];
  return {
   where: VALID_WHERE.includes(saved.where) ? saved.where : 'owned',
   condition: VALID_COND.includes(saved.condition) ? saved.condition : 'new',
   completeness: VALID_COMP.includes(saved.completeness) ? saved.completeness : 'sealed',
   reviewedCodes,
   rows,
  };
 };

 const state = (readOnly || isDemo) ? freshState() : loadState();
 const save = () => {
  if (readOnly || isDemo) return;
  try { window.sessionStorage?.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (_) {}
 };

 const announce = text => {
  if (announceEl) announceEl.textContent = String(text || '');
 };

 const readyRows = () => state.rows.filter(r => !r.pending && !r.problem);
 const countWord = n => `${n} ${n === 1 ? 'set' : 'sets'}`;
 const summary = () => {
  const n = readyRows().reduce((total, r) => total + api.rowCopies(r), 0);
  return {
   line: n ? `${countWord(n)} scanned` : 'Nothing scanned yet',
   label: `Review ${countWord(n)}`,
   disabled: n === 0,
  };
 };

 const syncDefaultsUI = () => {
  qa('input[name="scan-where"]').forEach(r => { r.checked = r.value === state.where; });
  qa('input[name="scan-condition"]').forEach(r => { r.checked = r.value === state.condition; });
  qa('input[name="scan-completeness"]').forEach(r => { r.checked = r.value === state.completeness; });
  const isWish = state.where === 'wishlist';
  qa('[data-scan-detail]').forEach(node => { node.hidden = isWish; });
 };

 const findRowByCode = code => state.rows.find(r => r.code === code) || null;
 const findMatchingRow = (item, exclude) => {
  if (item.item_id != null) {
   return state.rows.find(r => r !== exclude && !r.pending && !r.problem && r.item_id === item.item_id) || null;
  }
  const num = item.number || item.label || '';
  if (!num) return null;
  return state.rows.find(r => r !== exclude && !r.pending && !r.problem && r.number === num) || null;
 };

 const queue = [];
 let inFlight = false;
 let expandedCode = null;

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

 const focusAfterRemove = removedIndex => {
  const nextRow = state.rows[removedIndex] || state.rows[removedIndex - 1];
  if (nextRow && listEl) {
   const rowEl = Array.from(listEl.querySelectorAll('[data-scan-code]')).find(n => n.dataset.scanCode === nextRow.code);
   const target = rowEl?.querySelector('button, input, a');
   if (target) { target.focus(); return; }
  }
  input?.focus();
 };

 const removeRow = code => {
  const idx = state.rows.findIndex(r => r.code === code);
  if (idx === -1) return;
  const removed = state.rows[idx];
  state.rows.splice(idx, 1);
  if (expandedCode === code) expandedCode = null;
  state.reviewedCodes = state.reviewedCodes.filter(c => c !== code);
  save();
  render();
  api.countQueue();
  announce(`Removed ${removed.name || removed.number || removed.code}`);
  focusAfterRemove(idx);
 };

 const enqueueLookup = (code, lookupCode) => {
  const existing = queue.find(entry => entry.code === code);
  if (existing) existing.lookup = lookupCode;
  else queue.push({code, lookup: lookupCode});
  drainQueue();
 };

 const retryRow = (row, lookupCode) => {
  const target = String(lookupCode || row.code).trim();
  row.lookup = target;
  row.pending = true;
  row.problem = null;
  row.notice = '';
  save();
  render();
  api.countQueue();
  announce(`Looking up ${target}`);
  enqueueLookup(row.code, target);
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
    if (findRowByCode(row.code) === row) {
     save();
     syncRowSnapshot(row);
    }
   },
  };
  api.askPicture(target);
 };

 const drainQueue = async () => {
  if (inFlight || readOnly || isDemo) return;
  while (queue.length) {
   const entry = queue.shift();
   const row = findRowByCode(entry.code);
   if (!row || !row.pending) continue;
   inFlight = true;
   try {
    const result = await api.post('/review', {
     mode: 'paste',
     type: 'set',
     where: state.where,
     list_id: api.listId(),
     map_wanted_ids: false,
     text: entry.lookup,
    }, 'read');
    const live = findRowByCode(entry.code);
    if (!live) continue;
    if (result && Array.isArray(result.items) && result.items.length > 0) {
     const item = result.items[0];
     const match = findMatchingRow(item, live);
     if (match) {
      match.quantity = api.rowCopies(match) + api.rowCopies(live);
      match.notice = `Scanned again, now ${match.quantity}`;
      const idx = state.rows.indexOf(live);
      if (idx !== -1) state.rows.splice(idx, 1);
      if (expandedCode === live.code) expandedCode = null;
      announce(`${match.name || match.number}, Scanned again, now ${match.quantity}`);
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
      live.pending = false;
      announce(`${live.name}, ${live.number}`);
      if (!live.picture && live.item_id != null && !live.unknown) {
       askRowPicture(live);
      }
     }
    } else if (result && Array.isArray(result.unresolved) && result.unresolved.length > 0) {
     const u = result.unresolved[0];
     const bc = u.barcode && typeof u.barcode === 'object' ? u.barcode : {state: 'none'};
     live.pending = false;
     live.problem = cleanProblem({state: bc.state || 'none', reason: u.reason || '', sets: bc.sets});
     announce(problemTitle(live.problem.state, live.code));
    } else {
     live.pending = false;
     live.problem = {state: 'none', reason: 'No set found.', sets: []};
     announce('Unknown barcode');
    }
   } catch (error) {
    const live = findRowByCode(entry.code);
    if (live) {
     const reason = say(error, 'read');
     live.pending = false;
     live.problem = {state: 'error', reason, sets: []};
     announce(reason || problemTitle('error', live.code));
    }
   } finally {
    inFlight = false;
    save();
    render();
    api.countQueue();
   }
  }
 };

 const problemTitle = (problemState, code) => ({
  none: 'Unknown barcode',
  several: 'Two sets',
  check: 'Cut-off barcode',
  unreachable: 'Brickset is away',
  key: 'No key',
  limit: 'Daily limit',
 }[problemState] || code);

 const makeButton = (label, className, attrs, onClick) => {
  const btn = el('button', label, className);
  btn.type = 'button';
  Object.entries(attrs || {}).forEach(([k, v]) => btn.setAttribute(k, v));
  btn.addEventListener('click', onClick);
  return btn;
 };

 const renderProblemCard = row => {
  const p = row.problem;
  const card = el('article', undefined, 'bw-scan-row bw-scan-problem');
  card.setAttribute('data-scan-code', row.code);
  const head = el('div', undefined, 'bw-scan-problem-head');
  head.append(el('h3', problemTitle(p.state, row.code), 'bw-scan-problem-title'));
  if (problemTitle(p.state, row.code) !== row.code) {
   head.append(el('span', row.code, 'bw-scan-problem-code'));
  }
  card.append(head);

  const removeBtn = () => makeButton('Remove', 'button', {'data-scan-remove': row.code}, () => removeRow(row.code));
  const retryBtn = () => makeButton('Try again', 'button', {'data-scan-retry': row.code}, () => retryRow(row, row.lookup || row.code));

  if (p.state === 'none') {
   card.append(el('p', `No set found for ${row.code}. Type the set number instead.`, 'bw-scan-problem-text'));
   const form = el('div', undefined, 'bw-scan-problem-form');
   const label = el('label', 'Set number');
   const setInput = el('input');
   setInput.type = 'text';
   setInput.setAttribute('data-scan-set-input', row.code);
   setInput.setAttribute('autocomplete', 'off');
   const submitLookup = () => {
    const typed = String(setInput.value || '').trim();
    if (!typed) { setInput.focus(); return; }
    retryRow(row, typed);
   };
   setInput.addEventListener('keydown', event => {
    if (event.key === 'Enter') { event.preventDefault(); submitLookup(); }
   });
   label.append(setInput);
   form.append(label, makeButton('Look up', 'button', {'data-scan-lookup': row.code}, submitLookup));
   card.append(form);
   const actions = el('div', undefined, 'bw-scan-problem-actions');
   actions.append(removeBtn());
   card.append(actions);
  } else if (p.state === 'several') {
   card.append(el('p', 'This barcode belongs to more than one set. Choose yours.', 'bw-scan-problem-text'));
   const setsWrap = el('div', undefined, 'bw-scan-problem-sets');
   p.sets.forEach(option => {
    const line = el('div', undefined, 'bw-scan-problem-set');
    const info = el('span', [option.number, option.name].filter(Boolean).join(' · '));
    const chooseBtn = makeButton('Choose', 'button', {'data-scan-choose': option.number}, () => retryRow(row, option.number));
    line.append(info, chooseBtn);
    setsWrap.append(line);
   });
   card.append(setsWrap);
   const actions = el('div', undefined, 'bw-scan-problem-actions');
   actions.append(removeBtn());
   card.append(actions);
  } else if (p.state === 'check') {
   card.append(el('p', 'This is not a full barcode. Scan it again.', 'bw-scan-problem-text'));
   const actions = el('div', undefined, 'bw-scan-problem-actions');
   actions.append(removeBtn());
   card.append(actions);
  } else if (p.state === 'unreachable') {
   card.append(el('p', 'Brickset did not answer. The barcode stays here.', 'bw-scan-problem-text'));
   const actions = el('div', undefined, 'bw-scan-problem-actions');
   actions.append(retryBtn(), removeBtn());
   card.append(actions);
  } else if (p.state === 'key') {
   card.append(el('p', 'Scanning needs a Brickset key. Barcodes are looked up there. Set numbers work without a key.', 'bw-scan-problem-text'));
   const actions = el('div', undefined, 'bw-scan-problem-actions');
   const link = el('a', 'Add a key', 'button');
   link.href = keysUrl;
   actions.append(link, removeBtn());
   card.append(actions);
  } else if (p.state === 'limit') {
   card.append(el('p', "Brickset's daily limit is used up. Try again tomorrow. The barcode stays here.", 'bw-scan-problem-text'));
   const actions = el('div', undefined, 'bw-scan-problem-actions');
   actions.append(retryBtn(), removeBtn());
   card.append(actions);
  } else {
   // States refused, off, later and failed requests (no frame): show server reason or say() text with Try again and Remove.
   card.append(el('p', p.reason || 'Could not look up this barcode.', 'bw-scan-problem-text'));
   const actions = el('div', undefined, 'bw-scan-problem-actions');
   actions.append(retryBtn(), removeBtn());
   card.append(actions);
  }
  return card;
 };

 const summaryText = row => {
  const qty = api.rowCopies(row);
  if (state.where === 'wishlist') return `${qty} × Wishlist`;
  return `${qty} × ${COND_LABELS[row.condition] || 'New'} · ${COMP_LABELS[row.completeness] || 'Sealed'}`;
 };

 const renderResolvedRow = row => {
  const card = el('article', undefined, 'bw-scan-row');
  card.setAttribute('data-scan-code', row.code);
  const main = el('div', undefined, 'bw-scan-row-main');
  const picRow = {
   image: row.picture,
   item_id: row.item_id,
   name: row.name,
   label: row.number,
   number: row.number,
   unknown: row.unknown,
   kind: 'set',
  };
  const tile = api.picture(picRow);
  if (!row.picture) tile.textContent = 'No image';
  main.append(tile);

  const body = el('div', undefined, 'bw-scan-row-body');
  body.append(el('p', row.name || row.number || row.code, 'bw-scan-name'));
  const meta = [row.theme, row.year].filter(v => v != null && String(v).trim() !== '').join(' · ');
  if (meta) body.append(el('p', meta, 'bw-scan-meta'));
  if (row.notice) body.append(el('p', row.notice, 'bw-scan-notice'));
  if (row.owned > 0) body.append(el('p', `You own ${row.owned} already`, 'bw-scan-meta'));
  if (row.unknown) body.append(el('p', 'Not in your catalogue, can still be added', 'bw-scan-meta'));
  const sumEl = el('p', summaryText(row), 'bw-scan-summary');
  body.append(sumEl);
  main.append(body);

  const isOpen = expandedCode === row.code;
  const actions = el('div', undefined, 'bw-scan-row-actions');
  if (isOpen) {
   actions.append(makeButton('Close', 'button', {'data-scan-close': row.code}, () => {
    expandedCode = null;
    render();
    const reopened = listEl ? Array.from(listEl.querySelectorAll('[data-scan-toggle]')).find(n => n.dataset.scanToggle === row.code) : null;
    reopened?.focus();
   }));
  } else {
   actions.append(makeButton('Change', 'button', {'data-scan-toggle': row.code}, () => {
    expandedCode = row.code;
    render();
    const qtyField = listEl ? Array.from(listEl.querySelectorAll('[data-scan-qty]')).find(n => n.dataset.scanQty === row.code) : null;
    qtyField?.focus();
   }));
  }
  main.append(actions);
  card.append(main);

  if (isOpen) {
   const edit = el('div', undefined, 'bw-scan-edit');
   const grid = el('div', undefined, 'bw-scan-edit-grid');
   const qtyLabel = el('label', 'Quantity', 'bw-scan-edit-field');
   const qtyInput = el('input');
   qtyInput.type = 'number';
   qtyInput.min = '1';
   qtyInput.max = '9999';
   qtyInput.value = String(api.rowCopies(row));
   qtyInput.setAttribute('data-scan-qty', row.code);
   qtyInput.addEventListener('input', () => {
    row.quantity = api.rowCopies({quantity: qtyInput.value});
    row.notice = '';
    sumEl.textContent = summaryText(row);
    save();
    syncRowSnapshot(row);
    api.countQueue();
   });
   qtyLabel.append(qtyInput);
   grid.append(qtyLabel);

   if (state.where !== 'wishlist') {
    const condLabel = el('label', 'Condition', 'bw-scan-edit-field');
    condLabel.append(makeSelect([['new', 'New'], ['used', 'Used']], row.condition, `Condition for ${row.name || row.number}`, 'data-scan-cond', row.code, val => {
     if (VALID_COND.includes(val)) row.condition = val;
     sumEl.textContent = summaryText(row);
     save();
     syncRowSnapshot(row);
    }));
    grid.append(condLabel);

    const compLabel = el('label', 'Completeness', 'bw-scan-edit-field');
    compLabel.append(makeSelect([['sealed', 'Sealed'], ['complete', 'Complete'], ['incomplete', 'Incomplete']], row.completeness, `Completeness for ${row.name || row.number}`, 'data-scan-comp', row.code, val => {
     if (VALID_COMP.includes(val)) row.completeness = val;
     sumEl.textContent = summaryText(row);
     save();
     syncRowSnapshot(row);
    }));
    grid.append(compLabel);
   }

   edit.append(grid);
   const editActions = el('div', undefined, 'bw-scan-edit-actions');
   editActions.append(makeButton('Remove', 'button', {'data-scan-remove': row.code}, () => removeRow(row.code)));
   edit.append(editActions);
   card.append(edit);
  }
  return card;
 };

 const renderPendingRow = row => {
  const card = el('article', undefined, 'bw-scan-row');
  card.setAttribute('data-scan-code', row.code);
  const main = el('div', undefined, 'bw-scan-row-main');
  const body = el('div', undefined, 'bw-scan-row-body');
  body.append(el('p', `Looking up ${row.lookup || row.code}`, 'bw-scan-meta'));
  if (row.notice) body.append(el('p', row.notice, 'bw-scan-notice'));
  main.append(body);
  const actions = el('div', undefined, 'bw-scan-row-actions');
  actions.append(makeButton('Remove', 'button', {'data-scan-remove': row.code}, () => removeRow(row.code)));
  main.append(actions);
  card.append(main);
  return card;
 };

 const renderedRows = new Map();
 const rowSnapshot = row => JSON.stringify({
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
  open: expandedCode === row.code,
  where: state.where,
 });
 const syncRowSnapshot = row => {
  const entry = renderedRows.get(row.code);
  if (entry) entry.snapshot = rowSnapshot(row);
 };
 const buildRowNode = row => (
  row.pending ? renderPendingRow(row) : row.problem ? renderProblemCard(row) : renderResolvedRow(row)
 );

 const render = () => {
  if (!listEl) return;
  if (!state.rows.length) {
   renderedRows.clear();
   if (!listEl.querySelector('[data-scan-empty]')) {
    const empty = el('div', undefined, 'bw-scan-empty');
    empty.setAttribute('data-scan-empty', '');
    empty.append(el('p', 'Scanned sets appear here.'), el('p', 'Nothing scanned yet', 'secondary'));
    listEl.replaceChildren(empty);
   }
   return;
  }
  const emptyEl = listEl.querySelector('[data-scan-empty]');
  if (emptyEl) emptyEl.remove();
  const liveCodes = new Set(state.rows.map(r => r.code));
  Array.from(listEl.querySelectorAll('[data-scan-code]')).forEach(node => {
   if (!liveCodes.has(node.dataset.scanCode)) node.remove();
  });
  for (const code of Array.from(renderedRows.keys())) {
   if (!liveCodes.has(code)) renderedRows.delete(code);
  }
  state.rows.forEach((row, index) => {
   const snap = rowSnapshot(row);
   const prev = renderedRows.get(row.code);
   let node;
   if (prev && prev.node.parentElement === listEl) {
    if (prev.snapshot === snap) {
     node = prev.node;
    } else {
     node = buildRowNode(row);
     prev.node.replaceWith(node);
     renderedRows.set(row.code, {node, snapshot: snap});
    }
   } else {
    node = buildRowNode(row);
    renderedRows.set(row.code, {node, snapshot: snap});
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

 const submitCode = raw => {
  const code = String(raw || '').trim();
  if (input) {
   input.value = '';
   input.focus();
  }
  if (!code || readOnly || isDemo) return;
  const existing = findRowByCode(code);
  if (existing && !existing.problem) {
   existing.quantity = api.rowCopies(existing) + 1;
   existing.notice = `Scanned again, now ${existing.quantity}`;
   save();
   render();
   api.countQueue();
   announce(`${existing.name || existing.number || code}, Scanned again, now ${existing.quantity}`);
   return;
  }
  if (existing && existing.problem) {
   retryRow(existing, code);
   return;
  }
  state.rows.unshift({
   code,
   lookup: code,
   number: null,
   item_id: null,
   name: '',
   theme: '',
   year: null,
   picture: null,
   quantity: 1,
   condition: state.condition,
   completeness: state.completeness,
   problem: null,
   owned: 0,
   unknown: false,
   pending: true,
   notice: '',
  });
  save();
  render();
  api.countQueue();
  announce(`Looking up ${code}`);
  enqueueLookup(code, code);
 };

 const review = async () => {
  const ready = readyRows();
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
  state.reviewedCodes = ready.map(r => r.code);
  save();
  const result = await api.post('/review', payload, 'read');
  api.applyScanReview(result, returned => {
   if (isWish) return returned;
   const remaining = [...ready];
   return returned.map((item, idx) => {
    let matchedIndex = -1;
    if (remaining[idx] && ((item.item_id != null && remaining[idx].item_id === item.item_id) || (item.item_id == null && remaining[idx].number === item.number))) {
     matchedIndex = idx;
    } else {
     matchedIndex = remaining.findIndex(r => r && ((item.item_id != null && r.item_id === item.item_id) || (item.item_id == null && r.number === item.number)));
    }
    const src = matchedIndex !== -1 ? remaining[matchedIndex] : null;
    if (matchedIndex !== -1) remaining[matchedIndex] = null;
    if (!src) return item;
    return {...item, condition: src.condition, completeness: src.completeness};
   });
  });
 };

 const onConfirmed = () => {
  if (!state.reviewedCodes.length) return;
  const drop = new Set(state.reviewedCodes);
  state.rows = state.rows.filter(r => !drop.has(r.code));
  state.reviewedCodes = [];
  if (expandedCode && drop.has(expandedCode)) expandedCode = null;
  save();
  render();
  api.countQueue();
 };

 const onDiscarded = () => {
  if (!state.reviewedCodes.length) return;
  state.reviewedCodes = [];
  save();
  render();
  api.countQueue();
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

 syncDefaultsUI();
 render();
 api.countQueue();

 // Re-ask any lookup interrupted by a page reload, in order.
 state.rows.filter(r => r.pending).forEach(r => enqueueLookup(r.code, r.lookup || r.code));
})();
