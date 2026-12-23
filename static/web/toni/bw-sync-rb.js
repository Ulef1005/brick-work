/* Rebrickable sync (#519): the pick step's chips and counts, and the seconds line of the preview. Without it the page still works: every set is a tick box. */
(function () {
  const forms = typeof document.querySelectorAll === 'function' ? document.querySelectorAll('[data-sr-pick]') : [];
  forms.forEach((form) => {
    const rows = [...form.querySelectorAll('[data-sr-row]')];
    const chips = [...form.querySelectorAll('[data-sr-chip]')];
    const search = form.querySelector('[data-sr-search]');
    const shown = form.querySelectorAll('[data-sr-picked]');
    const keysOf = (row) => (row.dataset.keys || '').split('|').filter(Boolean);
    const boxOf = (row) => row.querySelector('[data-sr-item]');
    const sync = () => {
      const listBoxes = [...form.querySelectorAll('[data-sr-list]')];
      const listed = new Set(listBoxes.filter((box) => box.checked).map((box) => box.value));
      // a set that is only in wishlists counts for the run while one of them is picked (#522 slice 4)
      const covered = (row) => !listBoxes.length || !row.dataset.srLists || row.dataset.srLists.split(' ').some((wid) => listed.has(wid));
      const on = rows.filter((row) => { const box = boxOf(row); return box && box.checked && covered(row); });
      shown.forEach((el) => {
        const kind = el.dataset.srPicked;
        el.textContent = String(kind ? on.filter((row) => row.dataset.srKind === kind).length : on.length);
      });
      const lists = form.querySelectorAll('[data-sr-list]');      // Brick Owl: the wishlists this run covers (#522 slice 4)
      const counts = { picked: on.length, lists: [...lists].filter((box) => box.checked).length };
      form.querySelectorAll('[data-sr-count] [data-sr-lists]').forEach((el) => { el.textContent = String(counts.lists); });   // the footer count only: a pick row's data-sr-lists names its wishlists
      form.querySelectorAll('[data-sr-noun]').forEach((el) => { el.textContent = counts[el.dataset.srNoun] === 1 ? el.dataset.one : el.dataset.many; });
      chips.forEach((chip) => {
        const mine = rows.filter((row) => keysOf(row).includes(chip.dataset.srChip));
        chip.setAttribute('aria-pressed', String(mine.length > 0 && mine.every((row) => { const box = boxOf(row); return box && box.checked; })));
      });
    };
    chips.forEach((chip) => chip.addEventListener('click', () => {
      const mine = rows.filter((row) => keysOf(row).includes(chip.dataset.srChip));
      const all = mine.every((row) => { const box = boxOf(row); return box && box.checked; });
      mine.forEach((row) => { const box = boxOf(row); if (box) box.checked = !all; });
      sync();
    }));
    form.addEventListener('change', sync);
    if (search) search.addEventListener('input', () => {
      const q = search.value.trim().toLowerCase();
      rows.forEach((row) => { row.hidden = Boolean(q) && !(row.dataset.name || '').toLowerCase().includes(q); });
    });
    sync();
  });
  const seconds = typeof document.querySelector === 'function' ? document.querySelector('[data-sr-seconds]') : null;
  const requests = typeof document.querySelector === 'function' ? document.querySelector('[data-sy-requests]') : null;
  if (seconds && requests && typeof MutationObserver === 'function') {
    new MutationObserver(() => { seconds.textContent = requests.textContent; }).observe(requests, { childList: true, characterData: true, subtree: true });
  }
  // #685: the run page follows the job. It fetches its own page every two seconds and swaps the live part; the server redirects to the result when the
  // run is done. Without script the page stays as loaded and a reload shows the state.
  const live = typeof document.querySelector === 'function' ? document.querySelector('[data-sr-poll]') : null;
  if (live && typeof fetch === 'function' && typeof DOMParser === 'function') {
    const tick = () => window.BrickRequest.read(window.location.href, { as: 'text', headers: { Accept: 'text/html' }, task: 'read' }).then((html) => {
      const next = new DOMParser().parseFromString(html, 'text/html').querySelector('[data-sr-live]');
      // no live part: the server redirected to the result, and a reload of this address follows the same redirect
      if (!next) { window.location.reload(); return; }
      live.innerHTML = next.innerHTML;
      if (!next.hasAttribute('data-sr-poll')) { window.location.reload(); return; }
      setTimeout(tick, 2000);
    }).catch((error) => {
      // signed out: the answer was the login page, and a reload goes there
      if (error.kind === 'server' && error.status < 400) { window.location.reload(); return; }
      setTimeout(tick, error.status ? 2000 : 5000);   // the last state stays on the page until the next try
    });
    setTimeout(tick, 2000);
  }
})();
