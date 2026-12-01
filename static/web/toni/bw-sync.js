/* 12n Collection sync: tabs and search on a plan, the live count on the main button, and busy states. */
(function () {
  const plans = typeof document.querySelectorAll === 'function' ? document.querySelectorAll('[data-sy-plan]') : [];
  plans.forEach((form) => {
    const rows = [...form.querySelectorAll('[data-sy-row]')];
    const tabs = [...form.querySelectorAll('[data-sy-tab]')];
    const search = form.querySelector('[data-sy-search]');
    const submit = form.querySelector('[data-sy-submit]');
    const plain = submit && 'syPlain' in submit.dataset;
    const total = form.querySelector('[data-sy-total]');
    const requests = form.querySelector('[data-sy-requests]');
    const reads = form.querySelector('[data-sy-reads]');
    const sendCount = form.querySelector('[data-sy-sends]');
    const hasCalls = form.querySelector('[data-sy-calls]');
    let tab = 'all';
    const hasConflictTab = tabs.some((b) => b.dataset.syTab === 'conflict');
    const inTab = (row) => tab === 'all' || row.dataset.state === tab || (row.dataset.also || '').split(' ').includes(tab);
    const filter = () => {
      const q = (search && search.value || '').trim().toLowerCase();
      rows.forEach((row) => {
        if (row.dataset.state === 'conflict' && !hasConflictTab) return;  // conflicts sit in their own card, and have no tab on this page
        row.hidden = !(inTab(row) && (!q || (row.dataset.name || '').toLowerCase().includes(q)));
      });
      form.querySelectorAll('[data-sy-card]').forEach((card) => {     // a card whose rows are all hidden goes with them
        const inside = [...card.querySelectorAll('[data-sy-row]')];
        card.hidden = inside.length > 0 && inside.every((row) => row.hidden);
      });
    };
    const listTicks = () => [...(form.querySelectorAll('[data-sy-listtick]:checked') || [])];   // #798: a ticked list row is a rename or a drop
    [...(form.querySelectorAll('[data-sy-listtick]') || [])].forEach((box) => {
      const word = box.closest('.sr-listline').querySelector('.sr-listdo');
      const show = () => { word.textContent = box.checked ? word.dataset.on : 'Skip'; };
      box.addEventListener('change', show);
    });
    // #798, frame 22: the greyed copy tick is now a normal mirror of the chooser. It has no name, so only the select is posted.
    // The two stay in step both ways: choosing a copy ticks the mirror, and unticking the mirror clears the chooser,
    // so an unticked row no longer posts copy:<set_no> and is no longer treated as lost.
    [...(form.querySelectorAll('[data-sy-pick]') || [])].forEach((select) => {
      const row = select.closest('.sy-lost-row');
      const mirror = row && row.querySelector('[data-sy-pickmirror]');
      if (!mirror) return;
      const show = () => { mirror.checked = Boolean(select.value); };
      select.addEventListener('change', show);
      mirror.addEventListener('change', () => { if (!mirror.checked) select.value = ''; });
      show();
    });
    const count = () => {
      const changedLists = [...form.querySelectorAll('[data-sy-listpick]')].filter((pick) => pick.value !== 'keep' && pick.value !== 'skip').length;   // a rename or a drop is a change
      const ticked = form.querySelectorAll('[data-sy-tick]:checked').length + listTicks().length + [...form.querySelectorAll('[data-sy-pick]')].filter((pick) => pick.value).length + changedLists + [...form.querySelectorAll('[data-sy-place]')].filter((pick) => pick.value !== 'skip').length;   // #522: a placement is a change, a typed one with an empty box too (the server flashes it)
      if (submit) {
        const verb = submit.dataset.syVerb;
        submit.textContent = !plain && ticked ? verb + ' ' + ticked + (ticked === 1 ? ' change' : ' changes') : verb;
        submit.disabled = ticked === 0 && !('syMarks' in submit.dataset);   // #531: rows that already match are still to be recorded
      }
      if (hasCalls) {
        // Brick Owl: each checked send box costs its calls plus lookups
        let calls = 0, lookups = 0;
        form.querySelectorAll('[data-sy-send]:checked').forEach((box) => {
          calls += Number(box.dataset.syCalls) || 0;
          lookups += Number(box.dataset.syLookup) || 0;
        });
        if (requests) requests.textContent = String(calls + lookups);
        if (reads) reads.textContent = String(lookups);
        if (sendCount) sendCount.textContent = String(calls);
      } else if (requests && !reads) {      // a Brick Owl pull-only preview has no call boxes: the server's number stays
        // Brickset takes one call per set: rows that carry the same data-sy-set (an owned and a wanted row of one set) are one request
        const sends = [...form.querySelectorAll('[data-sy-send]:checked')].map((box, i) => (box.dataset && box.dataset.sySet) || 'row' + i);
        requests.textContent = String(form.dataset.syDirection === 'run' ? new Set(sends).size : ticked);
      }
      if (total && !plain) total.textContent = 'syOf' in total.dataset ? ticked + ' of ' + total.dataset.syOf + ' chosen' : ticked + ' ticked';
    };
    tabs.forEach((button) => button.addEventListener('click', () => {
      tab = button.dataset.syTab;
      tabs.forEach((b) => b.setAttribute('aria-pressed', String(b === button)));
      filter();
    }));
    if (search) search.addEventListener('input', filter);
    form.addEventListener('change', count);
    count();
  });
  const files = typeof document.querySelectorAll === 'function' ? document.querySelectorAll('[data-bt-file]') : [];
  files.forEach((input) => input.addEventListener('change', () => {
    const name = input.parentElement && input.parentElement.querySelector('[data-bt-file-name]');
    if (name) name.textContent = input.files && input.files[0] ? input.files[0].name : 'No file chosen';
  }));
  const busy = typeof document.querySelectorAll === 'function' ? document.querySelectorAll('form[data-sy-busy]') : [];
  busy.forEach((form) => form.addEventListener('submit', (event) => {
    if (form.getAttribute('aria-busy') === 'true') { event.preventDefault(); return; }
    form.setAttribute('aria-busy', 'true');
    const button = event.submitter || form.querySelector('button[data-busy-label]');
    if (button && button.dataset.busyLabel) {
      button.textContent = button.dataset.busyLabel;
      setTimeout(() => { button.disabled = true; }, 0);
    }
  }));
})();
