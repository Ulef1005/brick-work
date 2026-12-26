/* Add a custom set: three steps on one page, nothing is saved before the last one (#1874). */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const root = $('bw-custom-set');
  if (!root) return;

  const MB = 1024 * 1024;
  const MAX_PHOTO = 15 * MB, MAX_PARTS = 5 * MB, MAX_PDF = 20 * MB;
  const STEPS = ['Details', 'Parts list', 'Instructions'];
  const TEXT_FIELDS = ['name', 'number', 'designer', 'link', 'licence'];
  const DETAIL_FIELDS = [...TEXT_FIELDS, 'photo'];
  const FIELDS = [...DETAIL_FIELDS, 'parts', 'pdf'];
  const data = root.dataset;
  const csrf = data.csrf;
  const colours = new Map(JSON.parse(data.colours || '[]').map(colour => [colour.color_id, colour.rgb]));
  const lead = $('cs-lead').textContent;

  let step = 1;
  let busy = false;       // the details check, the add or the undo is on its way
  let added = null;       // the answer of the add: from then on nothing is added again
  let photo = null;
  let photoUrl = null;
  let parts = null;       // the parts file that was read, with the server's answer
  let partsTurn = 0;      // the latest choice: an answer to an earlier one is dropped
  let reading = false;
  let answers = new Map();   // position -> 'confirm' | 'refuse'
  let checkButtons = [];
  let pdf = null;
  let pdfTurn = 0;
  let checking = false;   // the PDF is being read: Add waits for it
  const setChecking = on => {
    checking = on;
    $('cs-add').disabled = on;
  };

  const num = value => Number(value).toLocaleString('en-US');
  const count = (value, word) => num(value) + ' ' + word + (value === 1 ? '' : 's');
  const totals = (lines, pieces) => count(lines, 'line') + ' · ' + count(pieces, 'part');
  const sizeText = bytes => bytes < MB ? Math.max(1, Math.round(bytes / 1024)) + ' KB' : (bytes / MB).toFixed(1) + ' MB';
  const el = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const textNode = text => document.createTextNode(text);
  const own = () => $('cs-kind-own').checked;
  const setName = () => $('cs-name').value.trim();
  // A blank number of an own design is shown as the number it will get.
  const setNumber = () => $('cs-number').value.trim() || (own() ? data.nextNumber : '');
  const announce = text => { $('cs-status').textContent = text; };
  // A button that was hidden or disabled must not keep the focus.
  const moveFocus = (gone, to) => { if (gone.includes(document.activeElement)) to.focus(); };

  /* ---------- Refusals ---------- */
  /* The first sentence bold, as text nodes. */
  const refuse = (box, text) => {
    const found = /^([\s\S]*?[.!?])(\s[\s\S]*)?$/.exec(text);
    box.replaceChildren(el('b', found ? found[1] : text), textNode(found && found[2] ? found[2] : ''));
    box.hidden = false;
  };
  const clearRefusal = box => {
    box.replaceChildren();
    box.hidden = true;
  };
  const fieldTarget = field => {
    if (field === 'photo') return $('cs-photo-choose');
    if (field === 'parts') return $(parts ? 'cs-parts-change' : 'cs-parts-choose');
    if (field === 'pdf') return $(pdf ? 'cs-pdf-change' : 'cs-pdf-choose');
    return $('cs-' + field);
  };
  const clearField = field => {
    clearRefusal($('cs-error-' + field));
    if (DETAIL_FIELDS.includes(field)) fieldTarget(field).removeAttribute('aria-invalid');
  };
  const showField = (field, text) => {
    refuse($('cs-error-' + field), text);
    if (DETAIL_FIELDS.includes(field)) fieldTarget(field).setAttribute('aria-invalid', 'true');
  };

  /* ---------- Steps ---------- */
  const show = (n, first) => {
    step = n;
    [1, 2, 3].forEach(i => { $('cs-step-' + i).hidden = i !== n; });
    $('cs-steps').querySelectorAll('li').forEach(item => {
      const i = Number(item.dataset.step);
      item.classList.toggle('done', i < n);
      if (i === n) item.setAttribute('aria-current', 'step');
      else item.removeAttribute('aria-current');
      item.querySelector('i').textContent = i < n ? '' : String(i);
    });
    $('cs-pstep').replaceChildren(textNode('Step ' + n + ' of 3 · '), el('strong', STEPS[n - 1]), textNode(n < 3 ? ' · next: ' + STEPS[n] : ''));
    $('cs-pseg').querySelectorAll('span').forEach((bar, i) => {
      bar.classList.toggle('done', i < n - 1);
      bar.classList.toggle('on', i === n - 1);
    });
    $('cs-lead').textContent = n === 1 ? lead : setName() + ' · ' + setNumber();
    if (n === 3) summarize();
    if (first) return;
    announce('Step ' + n + ' of 3 · ' + STEPS[n - 1]);
    $('cs-title-' + n).focus();
  };

  /* Disables the buttons while a request runs; the answer gives them and a lost focus back. */
  const lock = buttons => {
    const before = document.activeElement;
    busy = true;
    buttons.forEach(button => { button.disabled = true; });
    return () => {
      busy = false;
      buttons.forEach(button => { button.disabled = false; });
      const now = document.activeElement;
      if (before && (!now || now === document.body || now === before)) before.focus();
    };
  };

  const detailsForm = () => {
    const form = new FormData();
    form.append('own_design', own() ? '1' : '');
    TEXT_FIELDS.forEach(field => form.append(field, $('cs-' + field).value));
    if (photo) form.append('photo', photo, photo.name);
    return form;
  };

  /* ---------- Step 1 ---------- */
  const details = async () => {
    if (busy || added) return;
    DETAIL_FIELDS.forEach(clearField);
    clearRefusal($('cs-error-1'));
    const form = detailsForm();
    const unlock = lock([$('cs-next-1'), $('cs-photo-choose'), $('cs-photo-remove')]);
    try {
      await window.BrickRequest.send(data.detailsUrl, form, {csrf, task: 'read'});
    } catch (error) {
      unlock();
      const refusals = (error.data && error.data.refusals) || {};
      const refused = DETAIL_FIELDS.filter(field => refusals[field]);
      refused.forEach(field => showField(field, refusals[field]));
      if (refusals.add) refuse($('cs-error-1'), refusals.add);
      else if (!refused.length) refuse($('cs-error-1'), window.BrickRequest.say(error, 'read'));
      if (refused.length) fieldTarget(refused[0]).focus();
      return;
    }
    unlock();
    show(2);
  };

  const kindChanged = () => {
    if (own()) $('cs-number').setAttribute('placeholder', data.nextNumber);
    else $('cs-number').removeAttribute('placeholder');
  };
  ['cs-kind-own', 'cs-kind-published'].forEach(id => $(id).addEventListener('change', () => {
    kindChanged();
    clearField('number');
  }));
  TEXT_FIELDS.forEach(field => $('cs-' + field).addEventListener('input', () => clearField(field)));

  /* ---------- Photo ---------- */
  const noImage = () => {
    $('cs-photo-image').hidden = true;
    $('cs-photo-none').hidden = false;
  };
  const setPhoto = picked => {
    if (photoUrl) URL.revokeObjectURL(photoUrl);
    photo = picked;
    photoUrl = picked ? URL.createObjectURL(picked) : null;
    $('cs-photo-name').textContent = picked ? picked.name : '';
    $('cs-photo-name').hidden = !picked;
    $('cs-photo-remove').hidden = !picked;
    if (!picked) {
      $('cs-photo-image').removeAttribute('src');
      return noImage();
    }
    $('cs-photo-image').setAttribute('src', photoUrl);
    $('cs-photo-image').hidden = false;
    $('cs-photo-none').hidden = true;
  };
  $('cs-photo-image').addEventListener('error', noImage);
  $('cs-photo-choose').addEventListener('click', () => $('cs-photo-file').click());
  $('cs-photo-file').addEventListener('change', () => {
    const input = $('cs-photo-file');
    const picked = input.files && input.files[0];
    input.value = '';   // the same file can be chosen again
    if (!picked || busy || added) return;
    clearField('photo');
    if (picked.size > MAX_PHOTO) return showField('photo', data.badPhoto);
    setPhoto(picked);
  });
  $('cs-photo-remove').addEventListener('click', () => {
    clearField('photo');
    setPhoto(null);
    $('cs-photo-choose').focus();
  });

  /* ---------- Step 2: the preview ---------- */
  const chip = color => {
    const node = el('span', color.name, 'k-chip');
    const rgb = colours.get(color.id);
    const ink = rgb ? window.BrickRequest.ink(rgb) : null;
    if (ink) {
      node.style.background = '#' + rgb;
      node.style.color = ink;
    } else node.className = '';
    return node;
  };
  const row = entry => {
    const node = el('div', null, 'nrow');
    const id = el('div', null, 'id');
    const item = entry.item;
    if (item) {
      const tile = el('div', item.kind === 'part' ? 'Part' : 'Figure', 'ptile');
      tile.setAttribute('aria-hidden', 'true');
      const meta = el('span', null, 'k-meta');
      if (item.color && item.color.name !== null && item.color.name !== undefined) meta.append(chip(item.color));
      meta.append(el('span', item.number, 'mono'));
      id.append(el('b', item.name), meta);
      node.append(tile);
    } else {
      id.append(el('b', entry.raw_number, 'mono'));
      if (entry.raw_color !== null && entry.raw_color !== undefined && entry.raw_color !== '') id.append(el('span', 'colour ' + entry.raw_color));
    }
    node.append(id, el('span', num(entry.quantity) + ' ×', 'mono k-qty'));
    return node;
  };

  const press = () => checkButtons.forEach(({button, position, answer}) => {
    button.setAttribute('aria-pressed', String(answers.get(position) === answer));
  });
  const checkLine = entry => {
    const node = el('div', null, 'k-check');
    const said = el('p', null, 'k-p');
    said.append(textNode('In the file: '), el('span', entry.raw_number, 'mono'));
    const actions = el('div', null, 'k-actions');
    [['confirm', 'Confirm', 'Confirm '], ['refuse', 'Not this part', 'Not this part: ']].forEach(([answer, text, label]) => {
      const button = el('button', text);
      button.setAttribute('type', 'button');
      button.setAttribute('aria-label', label + entry.raw_number);
      button.addEventListener('click', () => {
        if (busy || added) return;
        if (answers.get(entry.position) === answer) answers.delete(entry.position);
        else answers.set(entry.position, answer);
        press();
      });
      checkButtons.push({button, position: entry.position, answer});
      actions.append(button);
    });
    node.append(said, row(entry), actions);
    return node;
  };

  /* The first lines of a group; its button shows the rest and moves to the first new one. */
  const fill = (name, group, first, make, label) => {
    const nodes = group.entries.map(make);
    nodes.forEach((node, i) => { node.hidden = i >= first; });
    $('cs-' + name + '-rows').replaceChildren(...nodes);
    const more = $('cs-' + name + '-more');
    const rest = nodes.length - first;
    more.hidden = rest <= 0;
    more.textContent = rest > 0 ? label(rest) : '';
    more.onclick = () => {
      nodes.forEach(node => { node.hidden = false; });
      more.hidden = true;
      if (!nodes[first]) return;
      nodes[first].setAttribute('tabindex', '-1');
      nodes[first].focus();
    };
  };
  const andMore = rest => 'and ' + num(rest) + ' more ' + (rest === 1 ? 'line' : 'lines');

  const preview = found => {
    const {matched, to_confirm: check, not_matched: unmatched} = found;
    checkButtons = [];
    const title = (name, words, group) => {
      $('cs-' + name).hidden = !group.lines;
      $('cs-' + name + '-title').textContent = words + ' · ' + totals(group.lines, group.parts);
      return group.lines ? $('cs-' + name + '-title').textContent : '';
    };
    const said = [title('matched', 'Matched', matched), title('check', 'Check these', check), title('unmatched', 'Not matched', unmatched)];

    fill('matched', matched, 4, row, () => 'Show all ' + count(matched.lines, 'line'));
    $('cs-matched-text').hidden = false;
    fill('check', check, 2, checkLine, andMore);
    press();
    $('cs-check-text').textContent = check.lines === 1
      ? 'This was not found exactly, but a similar part was. A line you do not confirm is kept with the ones that were not matched.'
      : 'These were not found exactly, but a similar part was. Lines you do not confirm are kept with the ones that were not matched.';
    $('cs-check-all').hidden = check.lines < 2;
    $('cs-check-all').textContent = 'Confirm all ' + count(check.lines, 'line');
    fill('unmatched', unmatched, 2, row, andMore);

    const nothing = !matched.lines && !check.lines && unmatched.lines > 0;
    $('cs-none').hidden = !nothing;
    $('cs-none').textContent = !nothing ? '' : unmatched.lines === 1
      ? '1 line is not in the catalogue. You can still add the set; the line is kept under Unresolved items.'
      : 'None of the ' + num(unmatched.lines) + ' lines is in the catalogue. You can still add the set; the lines are kept under Unresolved items.';
    $('cs-unmatched-text').hidden = nothing;
    $('cs-unmatched-text').textContent = unmatched.lines === 1
      ? 'The catalogue does not know this one. It is kept under Unresolved items and does not count until you match it. Nothing is guessed.'
      : 'The catalogue does not know these. They are kept under Unresolved items and do not count until you match them. Nothing is guessed.';

    $('cs-parts-format').textContent = found.format;
    $('cs-parts-lines').textContent = num(matched.lines + check.lines + unmatched.lines);
    $('cs-parts-parts').textContent = num(matched.parts + check.parts + unmatched.parts);
    $('cs-parts-facts').hidden = false;
    announce(said.filter(Boolean).join('. '));
  };

  $('cs-check-all').addEventListener('click', () => {
    if (!parts || busy || added) return;
    const entries = parts.found.to_confirm.entries;
    entries.forEach(entry => answers.set(entry.position, 'confirm'));
    press();
    announce('All ' + count(entries.length, 'line') + ' confirmed.');
  });

  /* ---------- Step 2: the file ---------- */
  const forgetParts = () => {
    partsTurn += 1;
    reading = false;
    parts = null;
    answers = new Map();
    checkButtons = [];
    clearField('parts');
    clearRefusal($('cs-error-2'));
    $('cs-parts-pick').hidden = false;
    ['cs-parts-chosen', 'cs-parts-facts', 'cs-check', 'cs-matched', 'cs-unmatched', 'cs-none', 'cs-next-2'].forEach(id => { $(id).hidden = true; });
    ['cs-check-rows', 'cs-matched-rows', 'cs-unmatched-rows'].forEach(id => $(id).replaceChildren());
    announce('');
    moveFocus([$('cs-parts-change')], $('cs-parts-choose'));
  };

  const readParts = async picked => {
    forgetParts();
    // What the server would refuse by its name or size is not uploaded.
    if (!/\.(xml|csv|ldr|mpd|io)$/i.test(picked.name)) return showField('parts', data.badFile);
    if (picked.size > MAX_PARTS) return showField('parts', data.tooLarge);
    const mine = partsTurn;
    reading = true;
    announce('Reading the file…');
    const form = new FormData();
    form.append('parts_file', picked, picked.name);
    let found;
    try {
      found = await window.BrickRequest.send(data.partsUrl, form, {csrf, task: 'read'});
    } catch (error) {
      if (mine !== partsTurn) return;
      reading = false;
      announce('');
      const said = error.data && error.data.refusals && error.data.refusals.parts;
      if (said) showField('parts', said);
      else refuse($('cs-error-2'), window.BrickRequest.say(error, 'read'));
      return;
    }
    if (mine !== partsTurn) return;
    reading = false;
    parts = {file: picked, found};
    $('cs-parts-name').textContent = picked.name;
    $('cs-parts-pick').hidden = true;
    $('cs-parts-chosen').hidden = false;
    $('cs-next-2').hidden = false;
    preview(found);
    moveFocus([$('cs-parts-choose'), $('cs-skip')], $('cs-parts-change'));
  };

  $('cs-parts-choose').addEventListener('click', () => $('cs-parts-file').click());
  $('cs-parts-change').addEventListener('click', () => $('cs-parts-file').click());
  $('cs-parts-file').addEventListener('change', () => {
    const input = $('cs-parts-file');
    const picked = input.files && input.files[0];
    input.value = '';
    if (picked && !busy && !added) return readParts(picked);
  });

  /* ---------- Step 3 ---------- */
  const setPdf = picked => {
    pdf = picked;
    $('cs-pdf-choose').hidden = Boolean(picked);
    $('cs-pdf-chosen').hidden = !picked;
    $('cs-pdf-name').textContent = picked ? picked.name : '';
    $('cs-pdf-size').textContent = picked ? sizeText(picked.size) : '';
  };
  const readPdf = async picked => {
    pdfTurn += 1;
    const mine = pdfTurn;
    clearField('pdf');
    setChecking(true);
    let good = false;
    if (picked.size <= MAX_PDF) {
      try {
        good = (await picked.slice(0, 4).text()) === '%PDF';
      } catch (error) {
        good = false;   // a file that cannot be read is not kept
      }
    }
    if (mine !== pdfTurn) return;
    setChecking(false);
    if (!good) return showField('pdf', data.badPdf);
    setPdf(picked);
    moveFocus([$('cs-pdf-choose')], $('cs-pdf-change'));
  };
  $('cs-pdf-choose').addEventListener('click', () => $('cs-pdf-file').click());
  $('cs-pdf-change').addEventListener('click', () => $('cs-pdf-file').click());
  $('cs-pdf-file').addEventListener('change', () => {
    const input = $('cs-pdf-file');
    const picked = input.files && input.files[0];
    input.value = '';
    if (picked && !busy && !added) return readPdf(picked);
  });
  $('cs-pdf-remove').addEventListener('click', () => {
    pdfTurn += 1;
    setChecking(false);
    clearField('pdf');
    setPdf(null);
    $('cs-pdf-choose').focus();
  });

  const summarize = () => {
    let lines = 0, pieces = 0, left = 0;
    if (parts) {
      const {matched, to_confirm: check, not_matched: unmatched} = parts.found;
      lines = matched.lines;
      pieces = matched.parts;
      left = unmatched.lines;
      check.entries.forEach(entry => {
        if (answers.get(entry.position) !== 'confirm') left += 1;
        else {
          lines += 1;
          pieces += entry.quantity;
        }
      });
    }
    $('cs-sum-set').textContent = setName() + ' · ' + setNumber();
    $('cs-sum-parts-row').hidden = !lines;
    $('cs-sum-parts').textContent = lines ? totals(lines, pieces) : '';
    $('cs-sum-unmatched-row').hidden = !left;
    $('cs-sum-unmatched').textContent = left ? count(left, 'line') : '';
    $('cs-sum-copies').textContent = '1 owned';
  };

  /* ---------- Add and Undo ---------- */
  const receipt = answer => {
    added = answer;
    ['cs-step-1', 'cs-step-2', 'cs-step-3', 'cs-steps', 'cs-pstep', 'cs-pseg', 'cs-lead'].forEach(id => { $(id).hidden = true; });
    $('cs-done').hidden = false;
    $('cs-title-done').textContent = answer.name + ' was added.';
    $('cs-open').href = answer.url;
    announce('');
    $('cs-title-done').focus();
  };

  const add = async () => {
    if (busy || added || checking || reading) return;
    FIELDS.forEach(clearField);
    ['1', '2', 'add'].forEach(name => clearRefusal($('cs-error-' + name)));
    const form = detailsForm();
    form.append('request', data.request);   // the same key on a second press: nothing is added twice
    if (parts) {
      form.append('parts_file', parts.file, parts.file.name);
      form.append('parts_digest', parts.found.digest);
      const choices = parts.found.to_confirm.entries.filter(entry => answers.has(entry.position))
        .map(entry => ({position: entry.position, answer: answers.get(entry.position)}));
      form.append('choices', JSON.stringify(choices));
    }
    if (pdf) form.append('instructions', pdf, pdf.name);
    const unlock = lock(Array.from(root.querySelectorAll('button')));
    let answer;
    try {
      answer = await window.BrickRequest.send(data.url, form, {csrf, task: 'add'});
    } catch (error) {
      unlock();
      const refusals = (error.data && error.data.refusals) || {};
      const refused = FIELDS.filter(field => refusals[field]);
      if (refused.length) {
        const first = refused[0];
        const to = DETAIL_FIELDS.includes(first) ? 1 : first === 'parts' ? 2 : 3;
        refused.forEach(field => showField(field, refusals[field]));
        if (to !== step) show(to);
        fieldTarget(first).focus();
      }
      if (refusals.add) refuse($('cs-error-add'), refusals.add);
      else if (!refused.length) refuse($('cs-error-add'), window.BrickRequest.say(error, 'add'));
      return;
    }
    unlock();
    receipt(answer);
  };

  $('cs-undo').addEventListener('click', async () => {
    if (busy || !added) return;
    clearRefusal($('cs-error-undo'));
    const form = new FormData();
    form.append('event_id', added.event_id);
    const unlock = lock([$('cs-undo')]);
    let answer;
    try {
      answer = await window.BrickRequest.send(data.undoUrl, form, {csrf, task: 'add-undo'});
    } catch (error) {
      unlock();
      refuse($('cs-error-undo'), window.BrickRequest.say(error, 'add-undo'));
      return;
    }
    unlock();
    $('cs-undo').hidden = true;
    $('cs-open').hidden = true;
    $('cs-undone').textContent = answer.message;
    $('cs-undone').hidden = false;
    $('cs-undone').setAttribute('tabindex', '-1');
    $('cs-undone').focus();
  });

  $('cs-step-1').addEventListener('submit', event => {
    event.preventDefault();
    return details();
  });
  // "Skip, add parts later" and "Next: instructions" are the same way on: a refused or missing file is not kept.
  $('cs-step-2').addEventListener('submit', event => {
    event.preventDefault();
    if (!reading && !busy && !added) show(3);
  });
  $('cs-step-3').addEventListener('submit', event => {
    event.preventDefault();
    return add();
  });
  $('cs-back-2').addEventListener('click', () => { if (!busy) show(1); });
  $('cs-back-3').addEventListener('click', () => { if (!busy) show(2); });

  kindChanged();
  show(1, true);
})();
