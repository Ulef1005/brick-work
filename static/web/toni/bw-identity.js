/* Unresolved items: search, Filters by reason, Sort, removable chips and the count (the kit's list pattern). Rows stay in the page; nothing is fetched. */
(() => {
 const words = {merge: 'Merge candidates', link: 'Links to check', no_candidate: 'No candidate', kind_differs: 'Kind differs', migration: 'From the migration', unidentified: 'Unidentified', colour: 'Colour not known for this part'};
 function update(list) {
  const query = (list.querySelector('[data-bu-search]')?.value || '').trim().toLowerCase();
  const reason = list.querySelector('[data-bu-filter]:checked')?.value || '';
  const sort = list.querySelector('[data-bu-sort]:checked')?.value || 'name';
  const container = list.querySelector('[data-bu-rows]');
  const rows = [...container.querySelectorAll('[data-bu-row]')];
  rows.sort((a, b) => sort === 'uses' ? Number(b.dataset.uses) - Number(a.dataset.uses) || a.dataset.name.localeCompare(b.dataset.name)
   : sort === 'kind' ? a.dataset.kind.localeCompare(b.dataset.kind) || a.dataset.name.localeCompare(b.dataset.name) : a.dataset.name.localeCompare(b.dataset.name));
  let shown = 0;
  for (const row of rows) {
   row.hidden = (query && !row.dataset.name.toLowerCase().includes(query)) || (reason && !row.dataset.facets.split(' ').includes(reason));
   if (!row.hidden) shown++;
   container.appendChild(row);
  }
  const count = list.querySelector('[data-bu-count]');
  if (count) count.textContent = `${shown} ${shown === 1 ? 'item' : 'items'}`;
  const empty = list.querySelector('[data-bu-empty]');
  if (empty) empty.hidden = rows.length > 0 && shown > 0;
  const chips = list.querySelector('[data-bu-chips]');
  if (!chips) return;
  chips.replaceChildren();
  const add = (label, clear) => {
   const chip = document.createElement('button');
   chip.type = 'button';
   chip.textContent = label + ' · Remove';
   chip.setAttribute('aria-label', 'Remove filter: ' + label);
   chip.addEventListener('click', clear);
   chips.appendChild(chip);
  };
  if (query) add(`“${query}”`, () => { list.querySelector('[data-bu-search]').value = ''; update(list); });
  if (reason) add(words[reason] || reason, () => { list.querySelector('[data-bu-filter][value=""]').checked = true; update(list); });
 }
 document.querySelectorAll('[data-bu-list]').forEach(list => {
  list.addEventListener('input', event => { if (event.target.matches('[data-bu-search]')) update(list); });
  list.addEventListener('change', event => { if (event.target.matches('[data-bu-filter],[data-bu-sort]')) update(list); });
  list.querySelectorAll('[data-bu-open]').forEach(button => button.addEventListener('click', () => {
   const panel = list.querySelector(`[data-bu-panel="${button.dataset.buOpen}"]`);
   const open = panel.hidden;
   list.querySelectorAll('[data-bu-panel]').forEach(p => { p.hidden = true; });
   list.querySelectorAll('[data-bu-open]').forEach(b => b.setAttribute('aria-expanded', 'false'));
   panel.hidden = !open;
   button.setAttribute('aria-expanded', String(open));
  }));
  update(list);
 });
 const pendingList = document.querySelector('[data-bu-list][data-can-edit="1"]');
 if (!pendingList) return;
 const bar = pendingList.querySelector('[data-bu-bar]');
 const barCount = pendingList.querySelector('[data-bu-bar-count]');
 const barKinds = pendingList.querySelector('[data-bu-bar-kinds]');
 const saveBtn = pendingList.querySelector('[data-bu-save]');
 const clearAllBtn = pendingList.querySelector('[data-bu-clear-all]');
 const noticeSlot = pendingList.querySelector('[data-bu-notice-slot]');
 const leaveDim = document.querySelector('[data-bu-leave-dim]');
 const leaveText = document.querySelector('[data-bu-leave-text]');
 const leaveSave = document.querySelector('[data-bu-leave-save]');
 const leaveDrop = document.querySelector('[data-bu-leave-drop]');
 const leaveStay = document.querySelector('[data-bu-leave-stay]');
 if (!bar || !saveBtn) return;

 const saveUrl = pendingList.dataset.saveUrl || location.pathname;
 const csrf = pendingList.dataset.csrf || '';
 const rowsContainer = pendingList.querySelector('[data-bu-rows]');
 const afterSaveKey = 'bu-after-save' + location.pathname;
 const pending = new Map();
 const kindOrder = ['merge', 'guess', 'colour', 'link', 'status'];
 const kindWord = {
  merge: ['merge', 'merges'],
  guess: ['guess', 'guesses'],
  colour: ['colour', 'colours'],
  link: ['link', 'links'],
  status: ['status', 'statuses'],
 };
 let busy = false;
 let allowUnload = false;
let stale = false;   // a save could not be confirmed: only a reload says what the server holds
 let pendingHref = null;
 let returnFocus = null;

 function kindsSummary(separator) {
  const counts = {};
  for (const entry of pending.values()) counts[entry.category] = (counts[entry.category] || 0) + 1;
  return kindOrder.filter(k => counts[k]).map(k => {
   const n = counts[k];
   const pair = kindWord[k];
   return `${n} ${n === 1 ? pair[0] : pair[1]}`;
  }).join(separator);
 }

 function updateBar() {
  const n = pending.size;
  bar.hidden = n === 0;
  pendingList.toggleAttribute('data-bu-pending', n > 0);
  if (barCount) barCount.textContent = `${n} ${n === 1 ? 'change' : 'changes'} to save`;
  if (barKinds) barKinds.textContent = kindsSummary(' · ');
 }

 function decisionSlot(payload, scope = '') {
  if (payload.action === 'move_kind' || payload.action === 'settle') return `status:${payload.provider || ''}`;
  if (payload.action === 'change_colour') return `stock:${payload.stock || ''}`;
  if (payload.action === 'choose') return `match:${scope}`;
  return 'match';
 }

 function rowEntries(rowId) {
  return [...pending.values()].filter(e => e.rowId === rowId);
 }

 function renderRowState(rowOrEntry) {
  const row = rowOrEntry?.row || rowOrEntry;
  if (!row) return;
  const rowId = row.id || row.dataset.itemId;
  const entries = rowEntries(rowId);
  row.querySelectorAll('[data-bu-state]').forEach(el => el.remove());
  const hasPending = entries.some(e => !e.refused);
  row.classList.toggle('p-pending', hasPending);
  row.classList.toggle('p-refused', entries.length > 0 && !hasPending);
  const title = row.querySelector('[data-bu-title]') || row.querySelector('.bu-title');
  const states = new Map();
  for (const entry of entries) {
   // A colour choice sits in its own colour block, so its Clear is beside the row it clears.
   const host = (entry.category === 'colour' && entry.sourceEl?.closest('.bu-block')) || title;
   if (!host) continue;
   let state = states.get(host);
   if (!state) {
    state = document.createElement('div');
    state.className = 'p-state';
    state.dataset.buState = '';
    host.appendChild(state);
    states.set(host, state);
   }
   const tag = document.createElement('span');
   tag.className = entry.refused ? 'p-tag p-tag-no' : 'p-tag';
   tag.textContent = entry.refused ? `Not saved · ${entry.words}` : `To save · ${entry.words}`;
   const clear = document.createElement('button');
   clear.className = 'p-clear';
   clear.type = 'button';
   clear.dataset.buClear = entry.key;
   clear.textContent = 'Clear';
   state.append(tag, clear);
   if (entry.refused) {
    const why = document.createElement('p');
    why.className = 'p-why';
    why.textContent = entry.refused;
    state.appendChild(why);
   }
  }
 }

 function resetEntryVisuals(entry) {
  if (!entry.sourceEl) return;
  entry.sourceEl.closest('.bu-guess')?.classList.remove('p-chosen');
  entry.sourceEl.classList.remove('p-chosen-btn');
  if (entry.sourceEl.hasAttribute('aria-pressed')) entry.sourceEl.setAttribute('aria-pressed', 'false');
 }

 function clearDecision(key, resetSelects) {
  const entry = pending.get(key);
  if (!entry) return;
  pending.delete(key);
  resetEntryVisuals(entry);
  if (resetSelects && entry.payload.action === 'change_colour' && entry.payload.stock !== undefined) {
   entry.row.querySelectorAll('[data-bu-colour-select]').forEach(select => {
    const stock = select.closest('form')?.querySelector('input[name="stock"]')?.value;
    if (stock === String(entry.payload.stock)) {
     select.value = '';
     const apply = select.closest('form')?.querySelector('[data-bu-colour-apply]');
     if (apply) apply.disabled = true;
    }
   });
  }
  renderRowState(entry.row);
  updateBar();
 }

 function showError(message, withReload = false) {
  let err = bar.querySelector('[data-bu-bar-error]');
  if (!err) {
   err = document.createElement('p');
   err.className = 'bi-refusal';
   err.setAttribute('role', 'alert');
   err.dataset.buBarError = '';
   bar.prepend(err);
  }
  err.replaceChildren(document.createTextNode(message));
  if (withReload) {
   // Stop editing and saving, but never trap the page: links and the leave dialog must keep working.
   stale = true;
   busy = false;
   allowUnload = true;
   const button = document.createElement('button');
   button.className = 'bi-btn';
   button.type = 'button';
   button.textContent = 'Reload page';
   button.addEventListener('click', () => {
    allowUnload = true;
    location.reload();
   });
   err.appendChild(document.createTextNode(' '));
   err.appendChild(button);
  }
 }

 function showNotice(savedCount, refusedCount, eventId, missingCount = 0) {
  if (!noticeSlot || !savedCount) return;
  const box = document.createElement('div');
  box.className = 'bi-notice';
  box.setAttribute('role', 'status');
  const text = document.createElement('span');
  const base = `Saved ${savedCount} ${savedCount === 1 ? 'change' : 'changes'}`;
  let message = refusedCount ? `${base} · ${refusedCount} not saved` : base;
  if (missingCount > 0) {
   message += missingCount === 1
    ? ' 1 change for an item that is no longer listed was not saved.'
    : ` ${missingCount} changes for items that are no longer listed were not saved.`;
  }
  text.textContent = message;
  box.appendChild(text);
  if (eventId !== null && eventId !== undefined) {
   const form = document.createElement('form');
   form.method = 'post';
   form.action = saveUrl;
   const fields = [['csrf_token', csrf], ['action', 'undo'], ['event', String(eventId)]];
   for (const [name, value] of fields) {
    const input = document.createElement('input');
    input.type = 'hidden';
    input.name = name;
    input.value = value;
    form.appendChild(input);
   }
   const button = document.createElement('button');
   button.className = 'bi-btn';
   button.textContent = 'Undo';
   form.appendChild(button);
   box.appendChild(form);
  }
  noticeSlot.replaceChildren(box);
 }

 function describe(payload, form, button) {
  const targetLabel = button.dataset.buTargetLabel || '';
  if (payload.action === 'merge') return {category: 'merge', words: `merge into ${targetLabel || payload.target || payload.number}`};
  if (payload.action === 'choose') return {category: 'guess', words: `this one, ${targetLabel || payload.link}`};
  if (payload.action === 'reject_all') return {category: 'guess', words: 'none of these'};
  if (payload.action === 'change_colour') {
   const select = form.querySelector('[data-bu-colour-select]');
   const name = targetLabel || select?.selectedOptions[0]?.textContent || payload.colour;
   const rawHeld = (form.dataset.buHeld || '').trim();
   return {category: 'colour', words: rawHeld ? `${rawHeld} → ${name}` : `change to ${name}`};
  }
  if (payload.action === 'move_kind') return {category: 'status', words: `move to ${payload.kind}`};
  if (payload.action === 'settle') return {category: 'status', words: 'keep as unmatched'};
  if (payload.action === 'link') return {category: 'link', words: `link ${payload.number}`};
  return {category: 'status', words: payload.action};
 }

 function setBusy(state) {
  busy = state;
  if (rowsContainer) rowsContainer.inert = state;
  saveBtn.disabled = state;
  if (clearAllBtn) clearAllBtn.disabled = state;
  if (leaveSave) leaveSave.disabled = state;
  if (leaveDrop) leaveDrop.disabled = state;
  if (leaveStay) leaveStay.disabled = state;
 }

 async function saveBatch(fromLeave) {
  if (busy || pending.size === 0) return true;
  bar.querySelector('[data-bu-bar-error]')?.remove();
  const entries = [...pending.values()];
  const body = new FormData();
  body.append('csrf_token', csrf);
  body.append('action', 'save_batch');
  body.append('changes', JSON.stringify(entries.map(e => e.payload)));
  setBusy(true);
  const unconfirmedText = 'The save could not be confirmed. Reload the page to see what was saved.';
  let response;
  try {
   response = await fetch(saveUrl, {method: 'POST', credentials: 'same-origin', headers: {Accept: 'application/json'}, body});
  } catch (error) {
   showError(unconfirmedText, true);
   return false;
  }
  if (response.status >= 500) {
   showError(unconfirmedText, true);
   return false;
  }
  if (!response.ok) {
   const data = await response.json().catch(() => ({}));
   const errorText = data && typeof data.error === 'string' && data.error.trim()
    ? data.error
    : 'Could not save changes. Try again.';
   setBusy(false);
   showError(errorText);
   return false;
  }
  let answer;
  try {
   answer = await response.json();
  } catch (error) {
   showError(unconfirmedText, true);
   return false;
  }
  const saved = Array.isArray(answer.saved) ? answer.saved : [];
  const refused = Array.isArray(answer.refused) ? answer.refused : [];
  if (!saved.length) {
   setBusy(false);
   for (const item of refused) {
    const entry = entries[item.index];
    if (!entry) continue;
    entry.refused = item.reason || 'This change could not be saved.';
    renderRowState(entry);
   }
   showError('Nothing was saved. Each change has its reason on its row.');
   updateBar();
   return false;
  }
  const allSaved = refused.length === 0 && saved.length === entries.length;
  if (fromLeave && allSaved) return true;
  const refusedRecords = refused.map(item => {
   const entry = entries[item.index];
   if (!entry) return null;
   return {
    rowId: entry.rowId,
    slot: entry.slot,
    scope: entry.scope,
    payload: entry.payload,
    words: entry.words,
    category: entry.category,
    reason: item.reason || 'This change could not be saved.',
   };
  }).filter(Boolean);
  try {
   sessionStorage.setItem(afterSaveKey, JSON.stringify({
    eventId: answer.event_id ?? null,
    saved: saved.length,
    refused: refusedRecords,
   }));
  } catch (error) { /* storage unavailable; still reload to match server state */ }
  allowUnload = true;
  location.reload();
  return false;
 }

 function closeLeave() {
  if (busy || !leaveDim) return;
  leaveDim.hidden = true;
  pendingHref = null;
  if (returnFocus) { returnFocus.focus(); returnFocus = null; }
 }

 function openLeave(href, trigger) {
  if (!leaveDim) return;
  pendingHref = href;
  returnFocus = trigger;
  const n = pending.size;
  const kinds = kindsSummary(', ');
  if (leaveText) {
   leaveText.textContent = n === 1
    ? `1 change is not saved yet: ${kinds}. Leaving this page drops it.`
    : `${n} changes are not saved yet: ${kinds}. Leaving this page drops them.`;
  }
  leaveDim.hidden = false;
  leaveSave?.focus();
 }

 pendingList.addEventListener('change', event => {
  if (!event.target.matches('[data-bu-colour-select]')) return;
  const apply = event.target.closest('form')?.querySelector('[data-bu-colour-apply]');
  if (apply) apply.disabled = !event.target.value;
 });

 pendingList.addEventListener('submit', event => {
  const form = event.target.closest('form');
  if (!form || !form.closest('[data-bu-row]')) return;
  event.preventDefault();
  if (busy) return;
  const row = form.closest('[data-bu-row]');
  const rowId = row.id || row.dataset.itemId;
  const button = event.submitter || form.querySelector('button[name="action"]');
  if (!button || button.disabled) return;
  const data = new FormData(form);
  const payload = {};
  for (const [key, value] of data.entries()) {
   if (key === 'csrf_token') continue;
   if (typeof value === 'string' && value.trim() !== '') payload[key] = value.trim();
  }
  if (button.name) payload[button.name] = button.value;
  if (payload.action === 'change_colour' && !payload.colour) return;
  if ((payload.action === 'link' || (payload.action === 'merge' && !payload.target)) && !payload.number) {
   form.querySelector('input[name="number"]')?.focus();
   return;
  }
  const scope = form.dataset.buScope || '';
  const slot = decisionSlot(payload, scope);
  const key = `${rowId}|${slot}`;
  const existing = pending.get(key);
  const toggleable = payload.action !== 'link' && !(payload.action === 'merge' && !payload.target) && !form.querySelector('[data-bu-colour-select]');
  if (toggleable && existing && existing.sourceEl === button && button.getAttribute('aria-pressed') === 'true') {
   clearDecision(key, false);
   return;
  }
  const {category, words: label} = describe(payload, form, button);
  if (existing) resetEntryVisuals(existing);
  if (payload.action === 'choose') {
   for (const other of rowEntries(rowId)) {
    if (other.key !== key && (other.payload.action === 'merge' || other.payload.action === 'reject_all' || other.payload.action === 'link')) {
     pending.delete(other.key);
     resetEntryVisuals(other);
    }
   }
  } else if (payload.action === 'merge' || payload.action === 'reject_all' || payload.action === 'link') {
   for (const other of rowEntries(rowId)) {
    if (other.key !== key && other.payload.action === 'choose') {
     pending.delete(other.key);
     resetEntryVisuals(other);
    }
   }
  }
  const guess = button.closest('.bu-guess');
  if (guess && !guess.classList.contains('bu-neither')) {
   guess.classList.add('p-chosen');
  } else {
   button.classList.add('p-chosen-btn');
  }
  if (button.hasAttribute('aria-pressed')) button.setAttribute('aria-pressed', 'true');
  const entry = {key, row, rowId, slot, scope, payload, category, words: label, sourceEl: button, refused: null};
  pending.set(key, entry);
  renderRowState(entry);
  updateBar();
 });

 pendingList.addEventListener('click', event => {
  if (busy) return;
  const clear = event.target.closest('[data-bu-clear]');
  if (!clear) return;
  const key = clear.dataset.buClear;
  if (key) clearDecision(key, true);
 });

 saveBtn.addEventListener('click', () => { saveBatch(); });
 clearAllBtn?.addEventListener('click', () => {
  if (busy) return;
  for (const key of [...pending.keys()]) clearDecision(key, true);
 });

 document.addEventListener('click', event => {
  if (stale || pending.size === 0 || !leaveDim) return;
  if (busy) { if (event.target.closest('a[href]')) event.preventDefault(); return; }
  if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const link = event.target.closest('a[href]');
  if (!link || link.target === '_blank' || link.hasAttribute('download')) return;
  const href = link.getAttribute('href');
  if (!href || href.startsWith('#')) return;
  event.preventDefault();
  openLeave(link.href, link);
 });

 leaveStay?.addEventListener('click', closeLeave);
 leaveDrop?.addEventListener('click', () => {
  if (busy) return;
  const href = pendingHref;
  allowUnload = true;
  closeLeave();
  if (href) location.assign(href);
 });
 leaveSave?.addEventListener('click', async () => {
  if (busy) return;
  const href = pendingHref;
  const ok = await saveBatch(Boolean(href));
  if (ok && href) {
   allowUnload = true;
   location.assign(href);
   return;
  }
  // A failed or unconfirmed save shows its message on the save bar: get the dialog out of its way.
  if (!ok && leaveDim) { leaveDim.hidden = true; pendingHref = null; }
 });
 leaveDim?.addEventListener('click', event => { if (!busy && event.target === leaveDim) closeLeave(); });
 document.addEventListener('keydown', event => { if (!busy && event.key === 'Escape' && leaveDim && !leaveDim.hidden) closeLeave(); });
 // A page restored from the back-forward cache still shows the choices as they were before the save: read the server again.
window.addEventListener('pageshow', event => { if (event.persisted) { allowUnload = true; location.reload(); } });
noticeSlot?.addEventListener('submit', () => { allowUnload = true; });
window.addEventListener('beforeunload', event => {
  if (pending.size > 0 && !allowUnload) {
   event.preventDefault();
   event.returnValue = '';
  }
 });

 function restoreAfterSave() {
  let raw = null;
  try {
   raw = sessionStorage.getItem(afterSaveKey);
   if (!raw) return;
   sessionStorage.removeItem(afterSaveKey);
  } catch (error) {
   return;
  }
  let stored;
  try {
   stored = JSON.parse(raw);
  } catch (error) {
   return;
  }
  if (!stored || typeof stored !== 'object') return;
  const savedCount = Number(stored.saved) || 0;
  const refusedList = Array.isArray(stored.refused) ? stored.refused : [];
  let missingCount = 0;
  for (const item of refusedList) {
   if (!item || typeof item.rowId !== 'string' || !item.rowId) {
    missingCount++;
    continue;
   }
   const row = pendingList.querySelector(`#${CSS.escape(item.rowId)}`);
   if (!row) {
    missingCount++;
    continue;
   }
   const payload = item.payload && typeof item.payload === 'object' ? item.payload : {};
   const scope = typeof item.scope === 'string' ? item.scope : '';
   const slot = typeof item.slot === 'string' && item.slot ? item.slot : decisionSlot(payload, '');
   const key = `${item.rowId}|${slot}`;
   const entry = {
    key,
    row,
    rowId: item.rowId,
    slot,
    scope,
    payload,
    category: item.category || 'status',
    words: item.words || payload.action || '',
    sourceEl: null,
    refused: item.reason || 'This change could not be saved.',
   };
   pending.set(key, entry);
   renderRowState(entry);
  }
  showNotice(savedCount, refusedList.length, stored.eventId, missingCount);
  updateBar();
 }
 restoreAfterSave();
})();
// Pictures of guesses: a card whose picture is not cached yet asks the server for it once, when it scrolls into view, one card at a time.
(() => {
 const list = document.querySelector('[data-bu-list][data-guess-url]');
 if (!list) return;
 const queue = [];
 let busy = false;
 async function next() {
  if (busy || !queue.length) return;
  busy = true;
  const tile = queue.shift();
  try {
   const response = await fetch(list.dataset.guessUrl, {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({letter: tile.dataset.letter, number: tile.dataset.number, colour: Number(tile.dataset.colour), csrf_token: list.dataset.csrf})});
   const answer = response.ok ? await response.json() : {};
   if (answer.state === 'ready' && answer.url) {
    const image = document.createElement('img');
    image.alt = '';
    image.src = answer.url;
    tile.replaceChildren(image);
   }
  } catch (error) { /* the tile keeps "No image"; the next visit asks again */ }
  busy = false;
  next();
 }
 const seen = new IntersectionObserver(entries => {
  for (const entry of entries) {
   if (!entry.isIntersecting) continue;
   seen.unobserve(entry.target);
   queue.push(entry.target);
  }
  next();
 }, {rootMargin: '200px'});
 list.querySelectorAll('[data-bu-pic]').forEach(tile => seen.observe(tile));
})();
