/* New version of a custom set's parts list: choose a file, see what it would change, replace the list (#1877). */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const root = $('bw-custom-set');
  if (!root || !root.hasAttribute('data-version')) return;

  const {num, count, totals, el, textNode, refuse, clearRefusal, fileRefusal, groupTitle, fill, andMore} = window.BrickCustomParts;
  const RECEIPT = 'bw-collection-receipt';
  const GROUPS = [
    ['new', 'New', entry => num(entry.after) + ' ×'],
    ['different', 'Different quantity', entry => num(entry.before) + ' → ' + num(entry.after)],
    ['removed', 'No longer in it', entry => num(entry.before) + ' ×'],
  ];
  const data = root.dataset;
  const csrf = data.csrf;
  const colours = new Map(JSON.parse(data.colours || '[]').map(colour => [colour.color_id, colour.rgb]));

  let busy = false;          // the import is on its way or done
  let file = null;           // the chosen file
  let first = null;          // the first good answer for this file: "Check these" and "Not matched"
  let shown = null;          // the comparison that is shown: {number, base}
  let turn = 0;              // counts the comparisons and choices: an older answer is dropped
  let held = false;          // the import button had the focus when it was disabled
  const opened = new Set();  // the groups the user opened

  const announce = text => { $('cs-status').textContent = text; };
  const nowhere = () => !document.activeElement || document.activeElement === document.body;
  const checks = window.BrickCustomParts.lists({colours, blocked: () => busy, changed: () => compare('answer')});

  const fileForm = () => {
    const form = new FormData();
    form.append('parts_file', file, file.name);
    return form;
  };

  /* ---------- The comparison ---------- */
  const showOpen = found => {
    const {to_confirm: check, not_matched: unmatched, lines} = found;
    checks.show(check, unmatched);
    $('cs-lines').hidden = !check.lines && !unmatched.lines;
    const nothing = unmatched.lines > 0 && unmatched.lines === lines;
    $('cs-none').hidden = !nothing;
    $('cs-none').textContent = !nothing ? '' : lines === 1
      ? '1 line is not in the catalogue. It is kept under Unresolved items.'
      : 'None of the ' + num(lines) + ' lines is in the catalogue. They are kept under Unresolved items.';
    $('cs-unmatched-text').hidden = nothing;
  };

  /* What an answer to "Check these" can change; returns the titles of the groups. */
  const showChanges = found => {
    const said = GROUPS.map(([name, words, quantity]) => {
      const group = found[name];
      const title = groupTitle(name, words, group, count(group.lines, 'line'));
      fill(name, group, 2, entry => checks.row(entry, {quantity: quantity(entry), spare: entry.is_spare}), andMore, opened);
      return title;
    });
    $('cs-copies-text').replaceChildren(...found.copies_text.map(text => el('p', text)));
    $('cs-copies').hidden = !found.copies_text.length;
    return said.filter(Boolean).join('. ');
  };

  /* why: 'file' (a chosen file), 'answer' (to "Check these") or 'silent' (after a refused import). */
  const compare = async why => {
    turn += 1;
    const mine = turn;
    if (document.activeElement === $('cs-import')) held = true;
    $('cs-import').disabled = true;
    const form = fileForm();
    if (first) {
      form.append('parts_digest', first.digest);
      form.append('choices', JSON.stringify(checks.choices(first.to_confirm.entries)));
    }
    let found;
    try {
      found = await window.BrickRequest.send(data.compareUrl, form, {csrf, task: 'read'});
    } catch (error) {
      if (mine !== turn) return;
      // An answered line can have been matched elsewhere since: read the file anew instead of sending the old answers again.
      if (why === 'silent' && first && first.to_confirm.entries.length && error.data && error.data.refusals && error.data.refusals.parts) {
        first = null;
        checks.reset();
        opened.clear();
        return compare('silent');
      }
      const active = document.activeElement;
      const gone = $('cs-result').contains(active) || active === $('cs-import') || (held && nowhere());
      held = false;
      clearRefusal($('cs-parts-note'));
      $('cs-result').hidden = true;
      announce('');
      clearRefusal($('cs-error-import'));
      const said = error.data && error.data.refusals && error.data.refusals.parts;
      refuse($('cs-error-parts'), said || window.BrickRequest.say(error, 'read'));
      if (gone) $('cs-parts-change').focus();
      return;
    }
    if (mine !== turn) return;
    const fresh = !first;
    clearRefusal($('cs-parts-note'));
    if (fresh) {
      first = found;
      $('cs-info').replaceChildren(el('b', file.name), textNode(' · ' + totals(found.lines, found.parts) + '. Nothing has been changed yet.'));
      showOpen(found);
    }
    shown = {number: mine, base: found.base_version_id};
    const said = showChanges(found);
    $('cs-result').hidden = false;
    $('cs-import').disabled = false;
    if (fresh) {
      announce('');
      $('cs-info').focus();
    } else {
      if (held && nowhere()) $('cs-import').focus();
      if (why === 'answer') announce(said);
    }
    held = false;
  };

  /* ---------- The file ---------- */
  const forget = () => {
    turn += 1;
    file = null;
    first = null;
    shown = null;
    held = false;
    checks.reset();
    opened.clear();
    clearRefusal($('cs-parts-note'));
    clearRefusal($('cs-error-parts'));
    clearRefusal($('cs-error-import'));
    $('cs-result').hidden = true;
    $('cs-import').disabled = true;
    announce('');
  };

  const choose = picked => {
    forget();
    const unfit = fileRefusal(picked, data);
    const [gone, to] = unfit === null ? ['cs-parts-choose', 'cs-parts-change'] : ['cs-parts-change', 'cs-parts-choose'];
    const move = document.activeElement === $(gone);
    $('cs-parts-pick').hidden = unfit === null;
    $('cs-parts-chosen').hidden = unfit !== null;
    if (move) $(to).focus();
    if (unfit !== null) return refuse($('cs-error-parts'), unfit);
    file = picked;
    $('cs-parts-name').textContent = picked.name;
    announce('Reading the file…');
    refuse($('cs-parts-note'), 'Reading the file…');
    return compare('file');
  };

  $('cs-parts-choose').addEventListener('click', () => $('cs-parts-file').click());
  $('cs-parts-change').addEventListener('click', () => $('cs-parts-file').click());
  $('cs-parts-file').addEventListener('change', () => {
    const input = $('cs-parts-file');
    const picked = input.files && input.files[0];
    input.value = '';   // the same file can be chosen again
    if (picked && !busy) return choose(picked);
  });
  $('cs-check-all').addEventListener('click', () => {
    if (!first || busy) return;
    announce(checks.confirmAll(first.to_confirm.entries));
  });

  /* ---------- Replace the list ---------- */
  const keepReceipt = answer => {
    try {
      const screen = new URL(answer.url, window.location.href).pathname;
      window.sessionStorage.setItem(RECEIPT, JSON.stringify({message: answer.message, event_id: answer.event_id, screen}));
    } catch (error) {
      // Without storage there is no receipt; an older one must not be shown in its place.
      try {
        window.sessionStorage.removeItem(RECEIPT);
      } catch (ignored) { /* no storage at all */ }
    }
  };

  $('cs-import').addEventListener('click', async () => {
    if (busy || !shown || $('cs-import').disabled) return;
    clearRefusal($('cs-error-import'));
    const form = fileForm();
    form.append('parts_digest', first.digest);
    form.append('choices', JSON.stringify(checks.choices(first.to_confirm.entries)));
    form.append('base_version_id', shown.base === null ? '' : String(shown.base));
    // The same key for the same comparison: a second press after a lost answer imports nothing twice.
    form.append('request', data.request + '-' + shown.number);
    const unlock = window.BrickCustomParts.lock(Array.from(root.querySelectorAll('button')), on => { busy = on; });
    let answer;
    try {
      answer = await window.BrickRequest.send(data.importUrl, form, {csrf, task: 'repeat'});
    } catch (error) {
      unlock();
      const said = error.data && error.data.refusals && error.data.refusals.import;
      refuse($('cs-error-import'), said || window.BrickRequest.say(error, 'repeat'));
      if (!said) return;
      $('cs-import').focus();
      return compare('silent');
    }
    keepReceipt(answer);
    window.location.href = answer.url;
  });
})();
