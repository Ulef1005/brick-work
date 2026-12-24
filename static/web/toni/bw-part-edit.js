/* #401 · The set page's part list: edit mode (tick the parts that are missing, one Save), the Set is checked switch, and the receipt line with Undo.
   The ticks live in a small model keyed by the part line's id, never in the row nodes, so they survive paging, sorting and collapsing a section.
   Nothing is sent until Save missing; Cancel drops every tick. Writes go through /collection/save/mark-missing and /set-checked. */
(() => {
  'use strict';
  const clamp = (value, need) => Math.min(Math.max(1, Math.floor(Number(value)) || 1), Math.max(1, Math.floor(Number(need)) || 1));
  const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many);
  const summary = (parts, pieces) => plural(parts, 'part', 'parts') + ' · ' + plural(pieces, 'piece', 'pieces') + ' marked missing';
  /* rows: [{id, need, missing, section}]. A line opens ticked at the count it already has missing; a new tick starts at 1 (or the count it had). */
  function createModel(rows) {
    const lines = new Map(rows.map(r => [r.id, {id: r.id, need: r.need, section: r.section || '', start: r.missing > 0 ? clamp(r.missing, r.need) : 0}]));
    lines.forEach(line => { line.count = line.start; });
    const all = () => [...lines.values()];
    return {
      count: id => lines.get(id)?.count || 0,
      isOn: id => (lines.get(id)?.count || 0) > 0,
      tick(id) {
        const line = lines.get(id);
        if (!line) return;
        line.count = line.count > 0 ? 0 : (line.start || 1);
      },
      step(id, delta) {
        const line = lines.get(id);
        if (line && line.count > 0) line.count = clamp(line.count + delta, line.need);
      },
      reset() { all().forEach(line => { line.count = line.start; }); },
      /* The counts that differ from what is saved, as {id: count}, and the way back in (for a draft kept across a reload). */
      counts() { return Object.fromEntries(all().filter(line => line.count !== line.start).map(line => [line.id, line.count])); },
      load(counts) { Object.entries(counts || {}).forEach(([id, count]) => { const line = lines.get(Number(id)); if (line) line.count = Number(count) > 0 ? clamp(count, line.need) : 0; }); },
      totals() {
        const on = all().filter(line => line.count > 0);
        return {parts: on.length, pieces: on.reduce((sum, line) => sum + line.count, 0)};
      },
      section: name => all().filter(line => line.section === name && line.count > 0).length,
      dirty: () => all().some(line => line.count !== line.start),
      /* What Save sends: a line whose tick or count changed. A cleared line goes back to 0 missing. */
      payload: () => all().filter(line => line.count !== line.start).map(line => ({id: line.id, missing: line.count})),
    };
  }
  /* The screen a receipt belongs to: the path plus the query parts that choose the copy, stock row or colour (as bw-collection.js reads it, #236). */
  const screenOf = loc => {
    const id = ['copy', 'stock', 'colour'].map(k => { const value = new URLSearchParams(loc.search || '').get(k); return value && k + '=' + value; }).filter(Boolean).join('&');
    return id ? loc.pathname + '?' + id : loc.pathname;
  };
  window.BrickPartEdit = {clamp, createModel, summary, screenOf};

  const root = document.querySelector('#bw-collection');
  if (!root) return;
  const module = root.querySelector('[data-bc-pl]');
  if (!module) return;
  const receiptKey = 'bw-collection-receipt';
  const find = selector => module.querySelector(selector) || root.querySelector('[data-bc-copy-head] ' + selector) || root.querySelector('[data-bc-copy-switches] ' + selector);
  const progress = find('[data-bc-pl-progress]'), mode = find('[data-bc-pl-mode]'), bar = find('[data-bc-pl-bar]'),
    sum = find('[data-bc-pl-sum]'), save = find('[data-bc-pl-save]'), warn = find('[data-bc-pl-warn]'), warnText = find('[data-bc-pl-warn-text]'),
    edit = find('[data-bc-pl-edit]'), cancel = find('[data-bc-pl-cancel]');
  // The hero's switches and their note are looked up at call time: "Update price" replaces them, and the note sits outside every scope of find.
  const switchNote = () => find('[data-bc-pl-switch-note]') || root.querySelector('[data-bc-pl-switch-note]');
  const rowEls = [...module.querySelectorAll('[data-bc-pl-row]')];
  const sectionEls = [...module.querySelectorAll('[data-bc-part-section]')];
  const model = createModel(rowEls.map(el => ({
    id: Number(el.dataset.bcPlRow), need: Number(el.dataset.bcPlNeed), missing: Number(el.dataset.bcPlMissing),
    section: JSON.parse(el.dataset.record || '{}').part_group || el.closest('[data-bc-part-section]')?.dataset.bcPartSection || '',
  })));
  let editing = false, busy = false;
  const store = fn => { try { return fn(sessionStorage); } catch (_) { return null; } };

  const paint = () => {
    rowEls.forEach(el => {
      const id = Number(el.dataset.bcPlRow), on = model.isOn(id), count = model.count(id), need = Number(el.dataset.bcPlNeed);
      el.dataset.bcPlOn = String(on);
      el.querySelector('[data-bc-pl-box]')?.setAttribute('aria-checked', String(on));
      const line = el.querySelector('[data-bc-pl-line]');
      if (line) line.hidden = !on;
      const output = el.querySelector('[data-bc-pl-count]');
      const shown = String(on ? count : 1);
      if (output && output.textContent !== shown) output.textContent = shown;   // writing the same text again costs a restyle per row (#1778)
      el.querySelectorAll('[data-bc-pl-step]').forEach(b => { b.disabled = busy || !on || (Number(b.dataset.bcPlStep) < 0 && count <= 1) || (Number(b.dataset.bcPlStep) > 0 && count >= need); });
    });
    sectionEls.forEach(el => {
      const tag = el.querySelector('[data-bc-pl-ticked]');
      if (!tag) return;
      const n = model.section(el.dataset.bcPartSection);
      tag.textContent = n + ' ticked';
      tag.hidden = !editing || n === 0;
    });
    const totals = model.totals();
    if (sum) sum.textContent = summary(totals.parts, totals.pieces);
    if (save) save.disabled = busy || !model.dirty();
  };

  // Called by the list renderer after paging, filtering and tab changes too.
  module.bcPartEditVisibility = () => {
    const inModule = node => typeof module.contains !== 'function' || module.contains(node);   // #507: the copy head sits outside the tabbed module
    const parts = !module.dataset.inventory || module.dataset.inventory === 'parts';
    if (progress) progress.hidden = editing || (!parts && inModule(progress));
    const note = switchNote();
    if (note) note.hidden = !parts && inModule(note);
    if (mode) mode.hidden = !editing || (!parts && inModule(mode));   // in the copy head the editing bar and Cancel stay on every tab
    const actions = root.querySelector('[data-bc-copy-head] .bc-check-actions');   // #507: the set copy's buttons sit outside the progress section; they hide with it while editing
    if (actions) actions.hidden = editing;
    if (bar) bar.hidden = !editing || !parts;
  };
  const setMode = on => {
    editing = on;
    if (on) window.BrickSetBoxes?.open?.('consists');   // the part list must be in view while editing, whatever the fold state
    if (on) module.setAttribute('data-bc-pl-editing', ''); else module.removeAttribute('data-bc-pl-editing');
    module.bcPartEditVisibility();
    module.bcRender?.();
    if (warn) warn.hidden = true;
    if (save) save.textContent = 'Save missing';
    if (edit) edit.setAttribute('aria-expanded', String(on));
    paint();
  };

  edit?.addEventListener('click', () => { if (editing) return; model.reset(); setMode(true); cancel?.focus?.(); });
  cancel?.addEventListener('click', () => { if (busy) return; model.reset(); setMode(false); edit?.focus?.(); });

  rowEls.forEach(el => {
    const id = Number(el.dataset.bcPlRow);
    el.querySelector('[data-bc-pl-box]')?.addEventListener('click', () => { if (editing && !busy) { model.tick(id); paint(); } });
    el.querySelectorAll('[data-bc-pl-step]').forEach(b => b.addEventListener('click', () => { if (editing && !busy) { model.step(id, Number(b.dataset.bcPlStep)); paint(); } }));
    el.querySelector('.bc-pl-stepper')?.addEventListener('keydown', event => {
      const delta = {ArrowUp: 1, ArrowRight: 1, '+': 1, '=': 1, ArrowDown: -1, ArrowLeft: -1, '-': -1}[event.key];
      if (delta && editing && !busy) { event.preventDefault(); model.step(id, delta); paint(); }
    });
  });

  const {RequestError, send, say} = window.BrickRequest;
  const post = async (action, data, task = 'once') => {
    const result = await send(root.dataset.saveUrl.replace('ACTION', action), data, {csrf: root.dataset.csrf, task});
    if (!result || typeof result !== 'object') throw new RequestError('server', null, task);
    return result;
  };
  const remember = result => store(s => s.setItem(receiptKey, JSON.stringify({...result, screen: screenOf(location)})));

  // #1646: while a request is in flight every control whose handler ignores taps is disabled; setBusy(false) gives each back the state it had before.
  const actions = () => [...new Set([save, cancel, find('[data-bc-pl-checked]'), find('[data-bc-mark-checked]'), ...rowEls.flatMap(el => [el.querySelector('[data-bc-pl-box]'), ...el.querySelectorAll('[data-bc-pl-step]')]), ...root.querySelectorAll('[data-bc-switch]')].filter(Boolean))];
  let heldStates = new Map();
  const setBusy = on => {
    busy = on;
    if (on) { heldStates = new Map(actions().map(a => [a, a.disabled])); actions().forEach(a => { a.disabled = true; }); }
    else { heldStates.forEach((was, a) => { a.disabled = was; }); heldStates = new Map(); paint(); }
  };

  save?.addEventListener('click', async () => {
    if (busy || !model.dirty()) return;
    setBusy(true);
    if (warn) warn.hidden = true;
    paint();
    try {
      const result = await post('mark-missing', {copy_id: module.dataset.copy, rows: model.payload()}, 'repeat');   // the counts are whole numbers per line, so a second press saves the same
      remember(result);
      location.reload();
    } catch (error) {
      setBusy(false);
      if (warnText) warnText.textContent = say(error, 'repeat').replace(/\.?$/, '.') + ' Your ticks are kept; press Retry.';
      if (warn) warn.hidden = false;
      if (save) save.textContent = 'Retry';
      paint();
    }
  });

  /* One receipt line, the page's own: its message and Undo (bw-collection.js) move into the slot above the list, so the receipt of a save,
     Found 1, Found all or the switch is read and undone where the list is. */
  const slot = find('[data-bc-pl-receipt]'), message = root.querySelector('[data-bc-message]'), undo = root.querySelector('[data-bc-undo]');
  if (slot && message && undo) {
    const note = message.closest?.('[data-bc-note]');       // #1824: the note moves as a whole; it is what bw-collection.js shows and hides
    if (note) slot.append(note); else slot.append(message, undo);
    undo.classList?.add('bc-pl-link');
  }

  /* Set is checked: the person's own switch. It saves at once and the page reloads so the pills follow. Ticks not yet saved are kept in a
     draft for that reload and come back in edit mode, so the switch never costs them. Mark as checked (#1797) is the same write: it has no
     aria-checked, so it always asks for on. */
  const draftKey = 'bw-part-edit-draft:' + (module.dataset.copy || '');
  const restore = store(s => { const found = JSON.parse(s.getItem(draftKey) || 'null'); s.removeItem(draftKey); return found; });
  if (restore && restore.counts) {
    model.load(restore.counts);
    setMode(true);
  }
  module.bcPartEditKeepDraft = () => {
    if (editing && model.dirty()) store(s => s.setItem(draftKey, JSON.stringify({counts: model.counts()})));
  };
  module.bcPartEditVisibility();
  root.addEventListener('click', async event => {
    const button = event.target.closest('[data-bc-pl-checked], [data-bc-switch], [data-bc-mark-checked]');
    if (!button || busy || button.disabled) return;
    const flag = button.dataset.bcSwitch, wanted = button.getAttribute('aria-checked') !== 'true', note = switchNote();
    setBusy(true);
    if (note) note.textContent = '';
    try {
      const result = await post(flag ? 'set-switch' : 'set-checked', {copy_id: button.dataset.copy, ...(flag ? {flag} : {}), wanted});
      module.bcPartEditKeepDraft();
      remember(result);
      location.reload();
    } catch (error) {
      const current = switchNote();
      if (current) current.textContent = say(error, 'once');
      setBusy(false);
    }
  });
  paint();
})();
