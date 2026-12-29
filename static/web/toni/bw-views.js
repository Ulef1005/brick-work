/* Saved views for the Sets page (#2017): open, create, rename, change, delete with Undo, and CSV export. */
(() => {
  'use strict';

  const SORT_LABELS = {
    number: 'number',
    name: 'name',
    year: 'year',
    quantity: 'quantity',
    missing: 'missing',
    used_price: 'used price',
    added: 'date added',
    build_state: 'build state',
  };

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function readIsland(list, attr, fallback) {
    const node = list.querySelector('[' + attr + ']');
    if (!node) return fallback;
    try {
      const parsed = JSON.parse(node.textContent || 'null');
      return parsed === null || parsed === undefined ? fallback : parsed;
    } catch (_) {
      return fallback;
    }
  }

  function sortedStringify(value) {
    if (Array.isArray(value)) return '[' + value.map(sortedStringify).join(',') + ']';
    if (value && typeof value === 'object') {
      return '{' + Object.keys(value).sort().map(k => JSON.stringify(k) + ':' + sortedStringify(value[k])).join(',') + '}';
    }
    return JSON.stringify(value);
  }

  function normalizeState(state) {
    const filters = {};
    Object.entries((state && state.filters) || {}).forEach(([k, v]) => {
      if (v !== '' && v !== null && v !== undefined) filters[k] = String(v);
    });
    return {
      query: String((state && state.query) || '').trim(),
      filters,
      sort: String((state && state.sort) || 'number'),
      direction: String((state && state.direction) || 'asc'),
    };
  }

  function goneKeys(state) {
    const raw = state && state.gone;
    if (Array.isArray(raw)) return [...new Set(raw.filter(Boolean).map(String))].sort();
    if (raw && typeof raw === 'object') return Object.keys(raw).filter(k => raw[k]).sort();
    return [];
  }

  function applyIds(filters, state, gone) {
    const ids = (state && (state.flag_ids || state.stored_filters)) || {};
    const out = { ...filters };
    ['flag', 'flags', 'tag'].forEach(key => {
      if (gone.includes(key)) return;
      if (ids[key] && key in out) out[key] = String(ids[key]);
    });
    return out;
  }

  function compareState(state) {
    const norm = normalizeState(state);
    const gone = goneKeys(state);
    return {
      ...norm,
      filters: applyIds(norm.filters, state, gone),
      gone,
    };
  }

  function statesEqual(a, b) {
    return sortedStringify(compareState(a)) === sortedStringify(compareState(b));
  }

  function hasCriteria(state) {
    const norm = normalizeState(state);
    return !!(norm.query || Object.keys(norm.filters).length || norm.sort !== 'number' || norm.direction !== 'asc');
  }

  function hasFilters(state) {
    const norm = normalizeState(state);
    return !!(norm.query || Object.keys(norm.filters).length);
  }

  // Tag and flag filters the page still holds by id are sent as ids, so two flags with one name stay apart.
  function idFilters(list, filters) {
    const ids = list.bcFlagIds ? list.bcFlagIds() : {};
    const out = { ...filters };
    ['flag', 'flags', 'tag'].forEach(key => {
      if (ids[key] && key in out) out[key] = ids[key];
    });
    return out;
  }

  function readSortFromLabel(labelText) {
    const clean = String(labelText || '').trim().toLowerCase();
    const match = Object.entries(SORT_LABELS).find(([, label]) => label === clean);
    return match ? match[0] : (clean || 'number');
  }

  function readState(list) {
    const search = list.querySelector('[data-bc-search]');
    const sort = list.querySelector('[data-bc-sort]');
    const sortLabel = list.querySelector('[data-bp-sort-label]');
    const direction = list.querySelector('[data-bc-direction]');
    const filters = {};
    const gone = {};
    list.querySelectorAll('[data-bc-filter]').forEach(ctrl => {
      const key = ctrl.dataset.bcFilter;
      if (key && ctrl.value !== '') filters[key] = ctrl.value;
    });
    list.querySelectorAll('[data-bc-gone-filter]').forEach(chip => {
      const key = chip.dataset.bcGoneFilter;
      const value = chip.dataset.bcGoneValue;
      if (key && value !== undefined && value !== '') {
        filters[key] = value;
        gone[key] = true;
      }
    });
    if (list.bcGoneFilters) {
      Object.keys(list.bcGoneFilters()).forEach(key => {
        if (key) gone[key] = true;
      });
    }
    if (!filters.status) {
      const activeStatus = [...list.querySelectorAll('[data-bc-status]')].find(b => b.getAttribute('aria-pressed') === 'true');
      if (activeStatus && activeStatus.dataset.bcStatus) filters.status = activeStatus.dataset.bcStatus;
    }
    const sortValue = sort && sort.value ? sort.value : (sortLabel ? readSortFromLabel(sortLabel.textContent) : 'number');
    const state = normalizeState({
      query: search ? search.value : '',
      filters,
      sort: sortValue,
      direction: direction && direction.value ? direction.value : 'asc',
    });
    const flagIds = {};
    if (list.bcFlagIds) {
      Object.entries(list.bcFlagIds()).forEach(([k, v]) => {
        if (v !== '' && v !== null && v !== undefined) flagIds[k] = String(v);
      });
    }
    if (Object.keys(flagIds).length) state.flag_ids = flagIds;
    if (Object.keys(gone).length) state.gone = gone;
    return state;
  }

  function chipTexts(list, includeGone = true) {
    const chips = list.querySelector('[data-bc-chips]');
    if (!chips) return [];
    return [...chips.querySelectorAll('button')]
      .filter(btn => !btn.hasAttribute('data-bp-save-view') && !btn.hasAttribute('data-bp-clear-filters'))
      .filter(btn => includeGone || !btn.hasAttribute('data-bc-gone-filter'))
      .map(btn => btn.textContent.replace(/\s*×\s*$/, '').trim())
      .filter(Boolean);
  }

  function readGone(list) {
    const pairs = new Map();
    const items = [];
    list.querySelectorAll('[data-bc-gone-filter]').forEach(chip => {
      const key = chip.dataset.bcGoneFilter;
      const value = chip.dataset.bcGoneValue;
      if (!key || value === undefined || value === '') return;
      pairs.set(key, String(value));
      const label = String(chip.textContent || '').replace(/\s*×\s*$/, '').trim();
      if (label) items.push(label);
    });
    return { pairs, items };
  }

  function withoutGone(list, state) {
    const gone = readGone(list);
    const filters = {};
    Object.entries((state && state.filters) || {}).forEach(([k, v]) => {
      if (v === '' || v === null || v === undefined) return;
      const text = String(v);
      if (gone.pairs.has(k) && gone.pairs.get(k) === text) return;
      filters[k] = text;
    });
    return {
      state: normalizeState({ ...state, filters }),
      omitted: gone.items,
    };
  }

  function sortText(list, state) {
    const sort = list.querySelector('[data-bc-sort]');
    const sortLabel = list.querySelector('[data-bp-sort-label]');
    const base = (sort && sort.options && sort.selectedIndex >= 0 ? sort.options[sort.selectedIndex].textContent : '')
      || (sortLabel ? sortLabel.textContent : '')
      || SORT_LABELS[state.sort]
      || state.sort;
    return base.trim().toLowerCase() + (state.direction === 'desc' ? ' (descending)' : '');
  }

  function summaryText(list, state, omitted) {
    const hasOmitted = Array.isArray(omitted) && omitted.length > 0;
    const parts = chipTexts(list, !hasOmitted);
    const matchText = parts.length ? parts.join(' · ') : 'All sets';
    const base = 'Shows sets that match: ' + matchText + ' · Sorted by ' + sortText(list, state);
    return hasOmitted ? base + ' · Leaves out: ' + omitted.join(' · ') : base;
  }

  function proposeName(list, state) {
    const parts = chipTexts(list, false);
    if (parts.length) {
      const text = parts.map(p => p.replace(/^[^:]+:\s*/, '')).join(' · ');
      return text.slice(0, 60);
    }
    if (state.query) return state.query.slice(0, 60);
    if (state.sort && state.sort !== 'number') return ('By ' + (SORT_LABELS[state.sort] || state.sort)).slice(0, 60);
    return 'New view';
  }

  function feedbackInPage(root, list, text) {
    const msg = root.querySelector('[data-bc-message]');
    const note = msg ? msg.closest('[data-bc-note]') : list.querySelector('[data-bc-note]');
    if (msg) msg.textContent = text;
    if (note) note.hidden = !text;
  }

  function errorMessage(err, task) {
    if (window.BrickRequest && typeof window.BrickRequest.say === 'function' && err && err.kind) {
      return window.BrickRequest.say(err, task);
    }
    return (err && err.message) || 'Nothing was saved · review the values and try again';
  }

  async function postView(root, action, payload) {
    const url = '/collection/views/' + encodeURIComponent(action);
    const csrf = root.dataset.csrf || '';
    const task = action === 'undo' ? 'add-undo' : 'once';
    const body = Object.assign({}, payload, { csrf_token: csrf });
    if (window.BrickRequest && typeof window.BrickRequest.send === 'function') {
      return window.BrickRequest.send(url, body, { csrf, task });
    }
    const resp = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
      body: JSON.stringify(body),
    });
    let data = {};
    try { data = await resp.json(); } catch (_) {}
    if (!resp.ok) {
      const err = new Error(data.message || 'Nothing was saved · review the values and try again');
      err.kind = 'said';
      throw err;
    }
    return data;
  }

  function openViewById(id) {
    location.href = location.pathname + '?view=' + encodeURIComponent(id || 'all');
  }

  function showNote(list, text, onUndo) {
    list.querySelectorAll('[data-bp-view-note]').forEach(n => n.remove());
    const note = el('p', 'v-note');
    note.setAttribute('role', 'status');
    note.dataset.bpViewNote = '';
    note.append(el('span', '', text));
    if (onUndo) {
      const undoBtn = el('button', '', 'Undo');
      undoBtn.type = 'button';
      undoBtn.addEventListener('click', () => onUndo(undoBtn));
      note.append(undoBtn);
    }
    const anchor = list.querySelector('[data-bp-views]') || list.querySelector('.bp-tabrow') || list.firstChild;
    if (anchor && anchor.after) anchor.after(note);
    else list.prepend(note);
    return note;
  }

  window.BrickViews = { readState, normalizeState, statesEqual, sortedStringify, hasCriteria, proposeName, summaryText };

  const root = document.querySelector('#bw-collection');
  if (!root || root.dataset.bpSets !== 'true') return;
  const list = root.querySelector('[data-bc-list]');
  if (!list) return;

  const canEdit = root.dataset.editable === 'true';
  let views = readIsland(list, 'data-bp-views-data', []);
  const isAllParam = new URLSearchParams(location.search).get('view') === 'all';
  let openView = isAllParam ? null : readIsland(list, 'data-bp-open-view', null);
  if (openView && openView.id === 'all') openView = null;
  const saveBtn = list.querySelector('[data-bp-save-view]');
  const clearFiltersBtn = list.querySelector('[data-bp-clear-filters]');
  const moreBtn = list.querySelector('[data-bp-view-more]');
  const pickBtn = list.querySelector('[data-bp-view-pick]');
  const allSetsCount = (() => {
    const allBtn = list.querySelector('[data-bp-view=""] .v-n');
    return allBtn ? allBtn.textContent.trim() : '0';
  })();

  let activeMenu = null;
  let activeSheet = null;
  let sheetOpener = null;

  function closeMenu() {
    if (!activeMenu) return;
    activeMenu.remove();
    activeMenu = null;
    if (moreBtn) moreBtn.setAttribute('aria-expanded', 'false');
  }

  function closeSheet() {
    if (!activeSheet) return;
    activeSheet.remove();
    activeSheet = null;
    if (sheetOpener) {
      if (sheetOpener === pickBtn) pickBtn.setAttribute('aria-expanded', 'false');
      sheetOpener.focus();
      sheetOpener = null;
    }
  }

  function mountSheet(sheet, opener) {
    closeMenu();
    closeSheet();
    sheetOpener = opener || null;
    activeSheet = sheet;
    document.body.append(sheet);
    if (opener === pickBtn) pickBtn.setAttribute('aria-expanded', 'true');
  }

  function sheetHeader(title) {
    const head = el('div', 'v-head');
    head.append(el('h2', '', title));
    const close = el('button', 'v-x', '×');
    close.type = 'button';
    close.setAttribute('aria-label', 'Close');
    close.addEventListener('click', closeSheet);
    head.append(close);
    return head;
  }

  function openPickSheet() {
    const sheet = el('section', 'v-sheet');
    sheet.setAttribute('role', 'dialog');
    sheet.setAttribute('aria-modal', 'true');
    sheet.setAttribute('aria-label', 'Choose a view');
    sheet.dataset.bpViewSheet = 'pick';

    const vlist = el('div', 'v-vlist');
    const items = [{ id: '', name: 'All sets', count: allSetsCount }].concat(views);
    items.forEach(item => {
      const active = item.id ? !!(openView && openView.id === item.id) : !openView;
      const row = el('button', 'v-vrow' + (active ? ' on' : ''));
      row.type = 'button';
      row.setAttribute('aria-pressed', String(active));
      row.append(el('span', '', item.name), el('span', 'v-n', String(item.count)));
      row.addEventListener('click', () => {
        closeSheet();
        openViewById(item.id);
      });
      vlist.append(row);
    });

    sheet.append(sheetHeader('Views'), vlist);
    mountSheet(sheet, pickBtn);
    vlist.querySelector('button')?.focus();
  }

  function openNameSheet(mode, state, opener) {
    if (!canEdit) return;
    const isRename = mode === 'rename';
    const cleaned = isRename ? { state, omitted: [] } : withoutGone(list, state);
    const sheetState = cleaned.state;
    const omitted = cleaned.omitted;
    const sheet = el('section', 'v-sheet');
    sheet.setAttribute('role', 'dialog');
    sheet.setAttribute('aria-modal', 'true');
    sheet.setAttribute('aria-label', isRename ? 'Rename view' : 'Save as a view');
    sheet.dataset.bpViewSheet = mode;

    const form = el('form');
    const field = el('label', 'v-field');
    field.append(el('span', '', 'Name'));
    const input = el('input', 'v-in');
    input.type = 'text';
    input.maxLength = 60;
    input.required = true;
    input.value = isRename && openView ? openView.name : proposeName(list, sheetState);
    field.append(input);

    const errLine = el('p', 'v-errline');
    errLine.hidden = true;
    const errText = el('span', '', '');
    errLine.append(errText);

    const clearErr = () => {
      errLine.hidden = true;
      errText.textContent = '';
      input.classList.remove('v-err');
      input.removeAttribute('aria-invalid');
    };
    const showErr = msg => {
      errText.textContent = msg;
      errLine.hidden = false;
      input.classList.add('v-err');
      input.setAttribute('aria-invalid', 'true');
      input.focus();
    };
    input.addEventListener('input', clearErr);

    const foot = el('div', 'v-foot');
    const submit = el('button', 'v-btn v', 'Save');
    submit.type = 'submit';
    foot.append(submit);

    form.append(field);
    if (!isRename) form.append(el('p', '', summaryText(list, sheetState, omitted)));
    form.append(errLine, foot);

    form.addEventListener('submit', async e => {
      e.preventDefault();
      clearErr();
      submit.disabled = true;
      const name = input.value.trim();
      try {
        if (isRename) {
          await postView(root, 'rename', { id: openView.id, name });
          closeSheet();
          location.reload();
        } else {
          const result = await postView(root, 'create', {
            name,
            query: sheetState.query,
            filters: idFilters(list, sheetState.filters),
            sort: sheetState.sort,
            direction: sheetState.direction,
          });
          closeSheet();
          location.href = result.url || (location.pathname + '?view=' + encodeURIComponent(result.view_id));
        }
      } catch (err) {
        showErr(errorMessage(err, 'once'));
      } finally {
        submit.disabled = false;
      }
    });

    sheet.append(sheetHeader(isRename ? 'Rename view' : 'Save as a view'), form);
    mountSheet(sheet, opener);
    input.focus();
    if (input.select) input.select();
  }

  function clearChangedBar() {
    list.querySelectorAll('[data-bp-view-changed],[data-bp-view-acts]').forEach(n => n.remove());
  }

  async function saveChanges(btn) {
    if (!canEdit || !openView) return;
    const state = readState(list);
    btn.disabled = true;
    try {
      await postView(root, 'change', {
        id: openView.id,
        query: state.query,
        filters: idFilters(list, state.filters),
        sort: state.sort,
        direction: state.direction,
      });
      location.reload();
    } catch (err) {
      feedbackInPage(root, list, errorMessage(err, 'once'));
    } finally {
      btn.disabled = false;
    }
  }

  function syncChangedBar(state) {
    clearChangedBar();
    if (!openView || statesEqual(state, openView)) return;

    const changedRow = el('div', 'v-changed-row');
    changedRow.dataset.bpViewChanged = '';
    changedRow.append(el('span', 'v-changed', 'Changed'));

    const anchor = list.querySelector('[data-bp-views]') || list.querySelector('.bp-tabrow');
    if (!anchor) return;

    if (!canEdit) {
      anchor.after(changedRow);
      return;
    }

    const acts = el('div', 'v-acts');
    acts.dataset.bpViewActs = '';
    const saveChangesBtn = el('button', 'v-btn v', 'Save changes');
    saveChangesBtn.type = 'button';
    saveChangesBtn.dataset.bpViewSaveChanges = '';
    saveChangesBtn.addEventListener('click', () => saveChanges(saveChangesBtn));

    const saveNewBtn = el('button', 'v-btn', 'Save as a new view');
    saveNewBtn.type = 'button';
    saveNewBtn.dataset.bpViewSaveNew = '';
    saveNewBtn.addEventListener('click', () => openNameSheet('create', readState(list), saveNewBtn));

    acts.append(saveChangesBtn, saveNewBtn);
    anchor.after(changedRow, acts);
  }

  function resetPickLabel(deletedName) {
    if (!pickBtn) return;
    const aria = pickBtn.getAttribute?.('aria-label');
    if (aria && deletedName && aria.includes(deletedName)) {
      pickBtn.setAttribute('aria-label', aria.replace(deletedName, 'All sets'));
    }
    const countEl = pickBtn.querySelector('.v-n');
    const spans = [...(pickBtn.querySelectorAll('span') || [])];
    const labelEl = spans.find(s => s !== countEl && s.getAttribute('aria-hidden') !== 'true')
      || spans.find(s => s !== countEl);
    // The same words the server renders (bw_sets.html): the count is part of the label.
    const label = 'View: All sets · ' + allSetsCount;
    if (labelEl) {
      labelEl.textContent = label;
      if (countEl) countEl.remove();
    } else {
      pickBtn.textContent = label;
    }
  }

  async function deleteOpenView() {
    if (!canEdit || !openView) return;
    const deletedId = openView.id;
    const deletedName = openView.name;
    closeMenu();
    try {
      const result = await postView(root, 'delete', { id: deletedId });
      views = views.filter(v => v.id !== deletedId);
      list.querySelectorAll('[data-bp-view]').forEach(btn => {
        if (btn.dataset.bpView === deletedId) btn.remove();
        else if (!btn.dataset.bpView) {
          btn.setAttribute('aria-pressed', 'true');
          btn.classList?.add('on');
        }
      });
      if (moreBtn) moreBtn.hidden = true;
      clearChangedBar();
      const viewEmpty = list.querySelector('[data-bp-view-empty]');
      if (viewEmpty) viewEmpty.hidden = true;
      openView = null;
      resetPickLabel(deletedName);
      sync();
      showNote(list, 'View deleted', async undoBtn => {
        undoBtn.disabled = true;
        try {
          await postView(root, 'undo', { event_id: result.event_id });
          location.reload();
        } catch (err) {
          feedbackInPage(root, list, errorMessage(err, 'add-undo'));
          undoBtn.disabled = false;
        }
      });
    } catch (err) {
      feedbackInPage(root, list, errorMessage(err, 'once'));
    }
  }

  function toggleMoreMenu() {
    if (!canEdit || !openView || !moreBtn) return;
    if (activeMenu) {
      closeMenu();
      return;
    }
    const menu = el('div', 'v-menu');
    menu.setAttribute('role', 'menu');
    menu.dataset.bpViewMenu = '';

    const renameBtn = el('button', '', 'Rename');
    renameBtn.type = 'button';
    renameBtn.setAttribute('role', 'menuitem');
    renameBtn.addEventListener('click', () => {
      closeMenu();
      openNameSheet('rename', readState(list), moreBtn);
    });

    const csvLink = el('a', '', 'Download as CSV');
    csvLink.setAttribute('role', 'menuitem');
    csvLink.href = '/collection/views/' + encodeURIComponent(openView.id) + '/export.csv';

    const deleteBtn = el('button', '', 'Delete');
    deleteBtn.type = 'button';
    deleteBtn.setAttribute('role', 'menuitem');
    deleteBtn.addEventListener('click', deleteOpenView);

    menu.append(renameBtn, csvLink, deleteBtn);
    moreBtn.parentElement.append(menu);
    moreBtn.setAttribute('aria-expanded', 'true');
    activeMenu = menu;
    renameBtn.focus();
  }

  function sync() {
    const state = readState(list);
    const showSave = !openView && hasCriteria(state);
    if (saveBtn) saveBtn.hidden = !canEdit || !showSave;
    if (clearFiltersBtn) clearFiltersBtn.hidden = !!openView || !hasFilters(state);
    if (!openView) {
      const viewEmpty = list.querySelector('[data-bp-view-empty]');
      if (viewEmpty) viewEmpty.hidden = true;
    }
    syncChangedBar(state);
  }

  list.querySelectorAll('[data-bp-view]').forEach(btn => {
    btn.addEventListener('click', () => openViewById(btn.dataset.bpView || ''));
  });
  saveBtn?.addEventListener('click', () => openNameSheet('create', readState(list), saveBtn));
  clearFiltersBtn?.addEventListener('click', () => list.querySelector('[data-bc-reset]')?.click());
  moreBtn?.addEventListener('click', e => {
    e.stopPropagation();
    toggleMoreMenu();
  });
  pickBtn?.addEventListener('click', openPickSheet);

  document.addEventListener('click', e => {
    if (activeMenu && !activeMenu.contains(e.target) && e.target !== moreBtn) closeMenu();
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      if (activeMenu) closeMenu();
      if (activeSheet) closeSheet();
    }
  });

  list.bcOnRender = sync;
  sync();
})();
