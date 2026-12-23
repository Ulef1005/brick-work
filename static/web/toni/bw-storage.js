(() => {
  'use strict';
  const LIMIT = 5;
  const match = (item, query) => `${item.name || ''} ${item.number || ''} ${item.colour || ''}`.toLowerCase().includes(query.toLowerCase());
  const order = (a, b, sort) => (sort === 'need' ? Number(b.need) - Number(a.need) : 0) || a.rank - b.rank;
  // Which items of each group show. A group shows LIMIT rows until it is expanded or a search or filter narrows it.
  // A checked item (item.checked) is never hidden or unchecked by a search, filter or limit: the move must carry what the person sees.
  const plan = (groups, {query = '', kind = '', sort = 'rank', expanded = []} = {}) => groups.map(group => {
    const hits = group.items.filter(item => (!kind || group.key === kind) && match(item, query)).sort((a, b) => order(a, b, sort));
    const limit = query || kind || expanded.includes(group.key) ? Infinity : LIMIT;
    const kept = hits.slice(0, limit), keep = new Set(kept);
    const forced = group.items.filter(item => item.checked && !keep.has(item)).sort((a, b) => order(a, b, sort));
    return {key: group.key, total: group.items.length, matches: hits, shown: [...kept, ...forced], more: Math.max(0, hits.length - limit)};
  });
  // What a move will take, in words: lots first, and the parts a checked lot carries count with the parts.
  const NOUNS = {lot: ['lot', 'lots'], copy: ['set', 'sets'], figure: ['figure', 'figures'], part: ['part', 'parts'], other: ['other item', 'other items']};
  const moveSummary = items => {
    const counts = {};
    items.forEach(item => { const key = item.forced ? 'part' : item.entity === 'stock' ? item.kind : item.entity; counts[key] = (counts[key] || 0) + 1; });
    const text = Object.keys(NOUNS).filter(key => counts[key]).map(key => `${counts[key]} ${NOUNS[key][counts[key] === 1 ? 0 : 1]}`).join(' · ');
    return text || '0 items';
  };
  // Checking a lot checks and disables its parts in this storage; unchecking it frees them again.
  const carry = items => {
    const lots = new Set(items.filter(i => i.entity === 'lot' && i.checked).map(i => i.id));
    items.filter(i => i.lot).forEach(i => {
      if (lots.has(i.lot)) { i.checked = true; i.disabled = true; i.forced = true; }
      else if (i.forced) { i.checked = false; i.disabled = false; i.forced = false; }
    });
    return items;
  };
  window.BrickStorage = {plan, match, LIMIT, shownCount: result => result.reduce((n, entry) => n + entry.shown.filter(item => !item.lot).length, 0), moveSummary, carry};
  // The click rule for rows outside select mode: links keep working, the hidden checkbox never toggles.
  window.BrickStorage.blocksClick = (selecting, target) => !selecting && !target.closest?.('a');
  // The count above the items: with one kind in the storage its own word, with several "items"; "5 of 7" when not all show.
  const KINDS = {set: ['set', 'sets'], figure: ['figure', 'figures'], part: ['part lot', 'part lots'], other: ['other item', 'other items']};
  const countLine = entries => {
    const held = entries.filter(entry => entry.total);
    const shown = held.reduce((n, entry) => n + entry.shown, 0), total = held.reduce((n, entry) => n + entry.total, 0);
    const words = held.length === 1 ? KINDS[held[0].key] : ['item', 'items'];
    return `${shown === total ? '' : `${shown} of `}${total} ${words[total === 1 ? 0 : 1]}`;
  };
  // The note under a Name field when another live storage has that name; it never blocks saving.
  const plainName = text => String(text || '').trim().toLowerCase();
  const sameName = (value, known, me = '') => {
    const wanted = plainName(value), same = wanted ? known.filter(row => row.id !== me && plainName(row.name) === wanted) : [];
    if (!same.length) return '';
    const name = same[0].name, codes = same.map(row => row.code).filter(Boolean).join(', '), where = codes ? ` (${codes})` : '';
    return (same.length === 1 ? `A storage called ${name} exists already${where}.` : `${same.length} storages are already called ${name}${where}.`) + ' You can still save this one.';
  };
  Object.assign(window.BrickStorage, {countLine, sameName});
  const root = document.querySelector('#bw-ledger.bw-storage');
  // After a move or an archive the page is new: the line is put in again so that it is read once, and the focus goes to its Undo.
  // After Undo there is no button, so the line itself takes the focus, which reads it.
  const line = root?.dataset?.done ? root.querySelector('[data-done-words]') : null;
  if (line) {
    const undo = line.parentNode.querySelector('[data-undo-event]');
    if (undo) {
      const words = Array.from(line.childNodes);
      line.replaceChildren();
      setTimeout(() => line.replaceChildren(...words), 100);
      undo.focus({preventScroll: true});
    } else line.focus({preventScroll: true});
  }
  Array.from(root?.querySelectorAll?.('[data-same-name]') || []).forEach(note => {
    const input = note.closest?.('form')?.querySelector('[name="name"]');
    const tell = () => {
      const known = Array.from(root.querySelectorAll('.st-table [data-row]')).filter(row => row.dataset.number)
        .map(row => ({id: row.dataset.number, name: row.dataset.name, code: row.querySelector('.st-code')?.textContent.trim()}));
      note.textContent = sameName(input.value, known, note.dataset.sameName);
    };
    if (!input) return;
    input.addEventListener('input', tell);
    if (note.dataset.sameName) tell();      // the name an edit starts with can be a double already
  });
  const tools = root?.querySelector('[data-detail-tools]');
  if (!root || !tools) return;
  const search = tools.querySelector('[data-search]'), filter = tools.querySelector('[data-filter]'), sort = tools.querySelector('[data-sort]');
  const panel = tools.querySelector('[data-filter-panel]'), opener = tools.querySelector('[data-filters]');
  const count = tools.querySelector('[data-count]'), chips = tools.querySelector('[data-chips]');
  const groups = Array.from(root.querySelectorAll('.st-group')).map(node => ({
    key: node.dataset.group, node, noun: node.dataset.noun, title: node.querySelector('h2').firstChild.textContent.replace(/ · $/, ''),
    more: node.querySelector('[data-more]'), counter: node.querySelector('[data-group-count]'),
    items: Array.from(node.querySelectorAll('[data-item]')).map((item, rank) => { const box = item.querySelector('[data-selection]'); return {...item.dataset, rank, node: item, box, ...JSON.parse(box.dataset.selection)}; })
  }));
  groups.forEach(group => { const option = document.createElement('option'); option.value = group.key; option.textContent = group.title; filter.append(option); });
  const expanded = [];
  const form = root.querySelector('.st-move-form'), bar = root.querySelector('[data-bar]');
  const selectButton = root.querySelector('[data-select]'), moveOpen = root.querySelector('[data-move-open]');
  const selecting = () => root.classList.contains('is-selecting');
  const everything = () => groups.flatMap(g => g.items);
  const sync = () => {
    const all = everything();
    all.forEach(i => { i.checked = i.box.checked; });
    carry(all).forEach(i => { i.box.checked = i.checked; i.box.disabled = Boolean(i.disabled); });
    const picked = all.filter(i => i.box.checked);
    const n = picked.filter(i => !i.forced).length;
    bar.querySelector('[data-selected-count]').textContent = `${n} selected`;
    moveOpen.disabled = n === 0;
    root.querySelectorAll('[data-move-count]').forEach(node => { node.textContent = moveSummary(picked); });
  };
  const render = () => {
    const query = search.value.trim(), kind = filter.value;
    carry(everything().map(i => { i.checked = i.box.checked; return i; }));
    const result = plan(groups, {query, kind, sort: sort.value, expanded});
    let total = 0;
    const counted = [];
    result.forEach((entry, index) => {
      const group = groups[index], container = group.node.querySelector('[data-items]');
      const shown = new Set(entry.shown);
      // The set group counts whole tiles: the limit is on tiles (LIMIT of them, or all under a search, a filter or Show all), a tile with a checked copy always shows,
      // and a tile shows all its copies or none (copies of one set match alike).
      const tileOf = item => item.node.closest('.stile');
      let shownTiles = new Set(), tiles = [];
      if (group.key === 'set') {
        tiles = [...new Set(entry.matches.map(tileOf))];
        shownTiles = new Set(query || kind || expanded.includes('set') ? tiles : tiles.slice(0, LIMIT));
        group.items.filter(item => item.checked).forEach(item => shownTiles.add(tileOf(item)));
        shown.clear();
        group.items.forEach(item => { if (shownTiles.has(tileOf(item))) shown.add(item); });
      }
      group.items.forEach(item => { item.node.hidden = !shown.has(item); });
      if (group.key === 'set') {
        container.querySelectorAll('.stile').forEach(tile => {
          tile.hidden = Array.from(tile.querySelectorAll('[data-item]')).every(c => c.hidden);
        });
        [...tiles.filter(tile => shownTiles.has(tile)), ...[...shownTiles].filter(tile => !tiles.includes(tile))].forEach(tile => container.append(tile));   // in the sort order, a checked tile the filter hides after them
      } else {
        entry.shown.forEach(item => container.append(item.node));
      }
      total += shown.size;
      // Sets count as tiles, as the limit and Show all do; the parts inside a lot are not counted.
      counted.push(group.key === 'set' ? {key: 'set', shown: shownTiles.size, total: new Set(group.items.map(tileOf)).size}
        : {key: group.key, shown: Array.from(shown).filter(i => !i.lot).length, total: group.items.filter(i => !i.lot).length});
      group.node.hidden = !shown.size;
      group.counter.textContent = String(group.items.filter(i => !i.lot).length);
      const units = group.key === 'set' ? new Set(entry.matches.map(tileOf)) : entry.matches;
      const more = Math.max(0, (group.key === 'set' ? units.size - shownTiles.size : entry.matches.length - entry.shown.filter(i => entry.matches.includes(i)).length));
      group.more.hidden = more === 0;
      group.more.querySelector('span').textContent = `Show all ${group.key === 'set' ? units.size : entry.matches.length} ${group.noun}`;
    });
    count.textContent = countLine(counted);
    root.querySelector('[data-nomatch]').hidden = total > 0;
    chips.replaceChildren();
    [search, filter].filter(c => c.value).forEach(control => {
      const chip = document.createElement('button'); chip.type = 'button';
      chip.textContent = `${control.tagName === 'SELECT' ? control.selectedOptions[0].textContent : control.value} ×`;
      chip.setAttribute('aria-label', `Remove filter ${control.value}`);
      chip.addEventListener('click', () => { control.value = ''; render(); control.focus?.(); });
      chips.append(chip);
    });
    sync();
  };
  search.addEventListener('input', render); filter.addEventListener('change', render); sort.addEventListener('change', render);
  opener.addEventListener('click', () => { panel.hidden = !panel.hidden; opener.setAttribute('aria-expanded', String(!panel.hidden)); if (!panel.hidden) filter.focus(); });
  groups.forEach(group => group.more.addEventListener('click', () => { expanded.push(group.key); render(); }));
  selectButton?.addEventListener('click', () => {
    const on = !selecting();
    root.classList.toggle('is-selecting', on);
    // #223: in select mode a name selects its row, so its link leaves the tab order and Enter cannot open the item instead.
    root.querySelectorAll('.st-open').forEach(a => { if (on) a.setAttribute('tabindex', '-1'); else a.removeAttribute('tabindex'); });
    selectButton.setAttribute('aria-pressed', String(on));
    selectButton.textContent = on ? 'Cancel' : 'Select';
    bar.hidden = !on;
    if (!on) groups.forEach(g => g.items.forEach(i => { i.box.checked = false; i.box.disabled = false; i.forced = false; }));
    render();
  });
  // Outside select mode the hidden checkbox must not toggle from a click on its row.
  root.querySelectorAll('[data-item]').forEach(node => node.addEventListener('click', event => { if (window.BrickStorage.blocksClick(selecting(), event.target)) event.preventDefault(); }));
  form?.addEventListener('change', sync);
  render();
})();
