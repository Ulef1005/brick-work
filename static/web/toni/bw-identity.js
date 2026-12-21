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
  if (empty) empty.hidden = shown > 0 || rows.length === 0;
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

 function updateTotals() {
  const rows = [...pendingList.querySelectorAll('[data-bu-rows] [data-bu-row]')];
  const n = rows.length;
  const heading = document.querySelector('main h1');
  if (heading && /items? to decide$/.test(heading.textContent.trim())) {
   heading.textContent = `${n} ${n === 1 ? 'item' : 'items'} to decide`;
  }
  let resetFilter = false;
  pendingList.querySelectorAll('[data-bu-filter]').forEach(radio => {
   const opt = radio.closest('.bu-opt');
   const b = opt?.querySelector('b');
   const val = radio.value;
   const count = val ? rows.filter(r => r.dataset.facets.split(' ').includes(val)).length : n;
   if (b) b.textContent = String(count);
   if (val && opt) {
    opt.hidden = count === 0;
    if (count === 0 && radio.checked) resetFilter = true;
   }
  });
  if (resetFilter) {
   const all = pendingList.querySelector('[data-bu-filter][value=""]');
   if (all) all.checked = true;
  }
  const empty = pendingList.querySelector('[data-bu-empty]');
  if (empty && n === 0) empty.textContent = 'Nothing needs a decision.';
  update(pendingList);
 }

 function renderRowState(entry) {
  const {row, refused, words: label} = entry;
  row.classList.toggle('p-pending', !refused);
  row.classList.toggle('p-refused', Boolean(refused));
  const title = row.querySelector('[data-bu-title]') || row.querySelector('.bu-title');
  if (!title) return;
  let state = title.querySelector('[data-bu-state]');
  if (!state) {
   state = document.createElement('div');
   state.className = 'p-state';
   state.dataset.buState = '';
   title.appendChild(state);
  }
  const tag = document.createElement('span');
  tag.className = refused ? 'p-tag p-tag-no' : 'p-tag';
  tag.textContent = refused ? 'Not saved' : `To save · ${label}`;
  const clear = document.createElement('button');
  clear.className = 'p-clear';
  clear.type = 'button';
  clear.dataset.buClear = '';
  clear.textContent = 'Clear';
  const nodes = [tag, clear];
  if (refused) {
   const why = document.createElement('p');
   why.className = 'p-why';
   why.textContent = refused;
   nodes.push(why);
  }
  state.replaceChildren(...nodes);
 }

 function resetRowVisuals(row) {
  row.classList.remove('p-pending', 'p-refused');
  row.querySelectorAll('.bu-guess.p-chosen').forEach(el => el.classList.remove('p-chosen'));
  row.querySelectorAll('.p-chosen-btn').forEach(el => el.classList.remove('p-chosen-btn'));
  row.querySelectorAll('button[aria-pressed]').forEach(el => el.setAttribute('aria-pressed', 'false'));
  row.querySelectorAll('[data-bu-state]').forEach(el => el.remove());
 }

 function clearRow(rowId, resetSelects) {
  const entry = pending.get(rowId);
  if (!entry) return;
  pending.delete(rowId);
  resetRowVisuals(entry.row);
  if (resetSelects) {
   entry.row.querySelectorAll('[data-bu-colour-select]').forEach(select => {
    select.value = '';
    const apply = select.closest('form')?.querySelector('[data-bu-colour-apply]');
    if (apply) apply.disabled = true;
   });
  }
  updateBar();
 }

 function showNotice(savedCount, refusedCount, eventId) {
  if (!noticeSlot) return;
  if (!savedCount) {
   noticeSlot.replaceChildren();
   return;
  }
  const box = document.createElement('div');
  box.className = 'bi-notice';
  box.setAttribute('role', 'status');
  const text = document.createElement('span');
  const base = `Saved ${savedCount} ${savedCount === 1 ? 'change' : 'changes'}`;
  text.textContent = refusedCount ? `${base} · ${refusedCount} not saved` : base;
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
   return {category: 'colour', words: `change to ${name}`};
  }
  if (payload.action === 'move_kind') return {category: 'status', words: `move to ${payload.kind}`};
  if (payload.action === 'settle') return {category: 'status', words: 'keep as unmatched'};
  if (payload.action === 'link') return {category: 'link', words: `link ${payload.number}`};
  return {category: 'status', words: payload.action};
 }

 function setBusy(state) {
  busy = state;
  saveBtn.disabled = state;
  if (clearAllBtn) clearAllBtn.disabled = state;
  if (leaveSave) leaveSave.disabled = state;
  if (leaveDrop) leaveDrop.disabled = state;
  if (leaveStay) leaveStay.disabled = state;
 }

 async function saveBatch() {
  if (busy || pending.size === 0) return true;
  const entries = [...pending.values()];
  const body = new FormData();
  body.append('csrf_token', csrf);
  body.append('action', 'save_batch');
  body.append('changes', JSON.stringify(entries.map(e => e.payload)));
  setBusy(true);
  let answer;
  try {
   const response = await fetch(saveUrl, {method: 'POST', credentials: 'same-origin', headers: {Accept: 'application/json'}, body});
   if (!response.ok) throw new Error('bad status');
   answer = await response.json();
  } catch (error) {
   setBusy(false);
   if (noticeSlot) {
    const err = document.createElement('p');
    err.className = 'bi-refusal';
    err.setAttribute('role', 'alert');
    err.textContent = 'Could not save changes. Try again.';
    noticeSlot.replaceChildren(err);
   }
   return false;
  }
  setBusy(false);
  const saved = Array.isArray(answer.saved) ? answer.saved : [];
  const refused = Array.isArray(answer.refused) ? answer.refused : [];
  for (const item of saved) {
   const entry = entries[item.index];
   if (!entry) continue;
   pending.delete(entry.rowId);
   entry.row.remove();
  }
  for (const item of refused) {
   const entry = entries[item.index];
   if (!entry) continue;
   entry.refused = item.reason || 'This change could not be saved.';
   renderRowState(entry);
  }
  showNotice(saved.length, refused.length, answer.event_id);
  updateBar();
  if (saved.length) updateTotals();
  return refused.length === 0 && saved.length === entries.length;
 }

 function closeLeave() {
  if (!leaveDim) return;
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
  const existing = pending.get(rowId);
  const toggleable = payload.action !== 'link' && !(payload.action === 'merge' && !payload.target) && !form.querySelector('[data-bu-colour-select]');
  if (toggleable && existing && existing.sourceEl === button && button.getAttribute('aria-pressed') === 'true') {
   clearRow(rowId, false);
   return;
  }
  const {category, words: label} = describe(payload, form, button);
  resetRowVisuals(row);
  const guess = button.closest('.bu-guess');
  if (guess && !guess.classList.contains('bu-neither')) {
   guess.classList.add('p-chosen');
  } else {
   button.classList.add('p-chosen-btn');
  }
  if (button.hasAttribute('aria-pressed')) button.setAttribute('aria-pressed', 'true');
  const entry = {row, rowId, payload, category, words: label, sourceEl: button, refused: null};
  pending.set(rowId, entry);
  renderRowState(entry);
  updateBar();
 });

 pendingList.addEventListener('click', event => {
  const clear = event.target.closest('[data-bu-clear]');
  if (!clear) return;
  const row = clear.closest('[data-bu-row]');
  if (row) clearRow(row.id || row.dataset.itemId, true);
 });

 saveBtn.addEventListener('click', () => { saveBatch(); });
 clearAllBtn?.addEventListener('click', () => {
  for (const rowId of [...pending.keys()]) clearRow(rowId, true);
 });

 document.addEventListener('click', event => {
  if (pending.size === 0 || !leaveDim) return;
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
  const href = pendingHref;
  allowUnload = true;
  closeLeave();
  if (href) location.assign(href);
 });
 leaveSave?.addEventListener('click', async () => {
  const href = pendingHref;
  const ok = await saveBatch();
  closeLeave();
  if (ok && href) {
   allowUnload = true;
   location.assign(href);
  }
 });
 leaveDim?.addEventListener('click', event => { if (event.target === leaveDim) closeLeave(); });
 document.addEventListener('keydown', event => { if (event.key === 'Escape' && leaveDim && !leaveDim.hidden) closeLeave(); });
 window.addEventListener('beforeunload', event => {
  if (pending.size > 0 && !allowUnload) {
   event.preventDefault();
   event.returnValue = '';
  }
 });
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
