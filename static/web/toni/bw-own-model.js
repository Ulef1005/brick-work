/* A set's own models: the Add and Edit sheets (#1865, frames 222 to 225). */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const addSheet = $('bw-own-add'), editSheet = $('bw-own-edit');
  if (!addSheet || !editSheet) return;

  const MAX_BYTES = 5 * 1024 * 1024;
  const FIELDS = ['name', 'builder', 'licence', 'link'];
  const csrf = addSheet.dataset.csrf;
  const file = $('bw-own-file');          // absent while the parts library is missing
  const submit = $('bw-own-add-submit');
  let chosen = null;                      // the file that was read and can be added
  let turn = 0;                           // the latest choice: an answer to an earlier one is dropped
  let writing = false;                    // an add, save or remove is on its way
  let opener = null;
  let edited = null;                      // the data of the model in the edit sheet

  const sizeText = bytes => bytes < 1024 * 1024 ? Math.max(1, Math.round(bytes / 1024)) + ' KB' : (bytes / (1024 * 1024)).toFixed(1) + ' MB';

  /* The first sentence bold, as text nodes. */
  const refuse = (box, text) => {
    const found = /^([\s\S]*?[.!?])(\s[\s\S]*)?$/.exec(text);
    const strong = document.createElement('strong');
    strong.textContent = found ? found[1] : text;
    box.replaceChildren(strong, document.createTextNode(found && found[2] ? found[2] : ''));
    box.hidden = false;
  };
  const clearRefusal = box => {
    box.replaceChildren();
    box.hidden = true;
  };

  const lock = on => {
    writing = on;
    ['bw-own-add-close', 'bw-own-add-cancel', 'bw-own-edit-close', 'bw-own-edit-cancel', 'bw-own-remove', 'bw-own-save', 'bw-own-change']
      .forEach(id => { const node = $(id); if (node) node.disabled = on; });
  };

  /* The answer's address can differ from this page's by its fragment only, which would not load the page again. */
  const go = url => {
    const target = new URL(url, window.location.href);
    if (target.pathname === window.location.pathname && target.search === window.location.search) {
      window.location.hash = target.hash;
      window.location.reload();
    } else window.location.assign(target.href);
  };

  const write = async (url, form, task, box, button) => {
    if (writing) return;
    lock(true);
    button.disabled = true;
    clearRefusal(box);
    if (addSheet.dataset.copy) form.append('copy', addSheet.dataset.copy);
    try {
      const answer = await window.BrickRequest.send(url, form, {csrf, task});
      go(answer.url);
    } catch (error) {
      lock(false);
      button.disabled = false;
      refuse(box, window.BrickRequest.say(error, task));
    }
  };

  /* ---------- Add ---------- */
  const unchosen = () => {
    turn += 1;
    chosen = null;
    submit.disabled = true;
    if (!file) return;
    file.value = '';
    $('bw-own-pick').hidden = false;
    $('bw-own-local').hidden = false;
    $('bw-own-chosen').hidden = true;
    $('bw-own-result').hidden = true;
    $('bw-own-file-line').textContent = '';
    FIELDS.forEach(name => { $('bw-own-' + name).value = ''; });
    $('bw-own-builder-from').hidden = true;
    $('bw-own-licence-from').hidden = true;
    clearRefusal($('bw-own-refusal'));
  };

  const read = async picked => {
    unchosen();
    const mine = turn;
    $('bw-own-pick').hidden = true;
    $('bw-own-chosen').hidden = false;
    $('bw-own-file-line').textContent = picked.name + ' · ' + sizeText(picked.size);
    // What the server would refuse by its name or size is not uploaded; the sentences are the server's.
    if (!/\.(ldr|mpd|io)$/i.test(picked.name)) return refuse($('bw-own-refusal'), addSheet.dataset.notAModel);
    if (picked.size > MAX_BYTES) return refuse($('bw-own-refusal'), addSheet.dataset.tooLarge);
    const form = new FormData();
    form.append('file', picked, picked.name);
    let found;
    try {
      found = await window.BrickRequest.send(addSheet.dataset.readUrl, form, {csrf, task: 'read'});
    } catch (error) {
      if (mine === turn) refuse($('bw-own-refusal'), window.BrickRequest.say(error, 'read'));
      return;
    }
    if (mine !== turn) return;
    chosen = picked;
    ['name', 'builder', 'licence'].forEach(name => { $('bw-own-' + name).value = found[name] || ''; });
    $('bw-own-builder-from').hidden = !found.builder;
    $('bw-own-licence-from').hidden = !found.licence;
    $('bw-own-pieces').textContent = String(found.pieces);
    $('bw-own-steps').textContent = String(found.steps);
    $('bw-own-matched').textContent = found.matched + ' of ' + found.pieces;
    $('bw-own-local').hidden = true;
    $('bw-own-result').hidden = false;
    submit.disabled = false;
  };

  if (file) {
    $('bw-own-choose').addEventListener('click', () => file.click());
    $('bw-own-change').addEventListener('click', () => file.click());
    file.addEventListener('change', () => {
      const picked = file.files && file.files[0];
      if (picked && !writing) return read(picked);
    });
  }

  $('bw-own-add-form').addEventListener('submit', event => {
    event.preventDefault();
    if (!chosen || writing) return;
    const form = new FormData();
    form.append('file', chosen, chosen.name);
    FIELDS.forEach(name => form.append(name, $('bw-own-' + name).value));
    return write(addSheet.dataset.addUrl, form, 'add', $('bw-own-refusal'), submit);
  });

  /* ---------- Edit ---------- */
  const CREDIT_FIELDS = ['builder', 'link'];          // shown, not changed, for a model from Back of the Box Builds (data-fixed)
  const editForm = () => {
    const form = new FormData();
    // A field that is not sent stays as it is.
    FIELDS.filter(name => !(edited.fixed && CREDIT_FIELDS.includes(name))).forEach(name => form.append(name, $('bw-own-edit-' + name).value));
    return form;
  };

  $('bw-own-edit-form').addEventListener('submit', event => {
    event.preventDefault();
    if (edited) return write(edited.editUrl, editForm(), 'repeat', $('bw-own-edit-refusal'), $('bw-own-save'));
  });
  $('bw-own-remove').addEventListener('click', () => {
    if (edited) return write(edited.removeUrl, new FormData(), 'repeat', $('bw-own-edit-refusal'), $('bw-own-remove'));
  });

  /* ---------- Open, close ---------- */
  const open = (sheet, from) => {
    opener = from;
    sheet.showModal();
  };

  const reset = () => {
    unchosen();
    edited = null;
    FIELDS.forEach(name => { $('bw-own-edit-' + name).value = ''; });
    CREDIT_FIELDS.forEach(name => { $('bw-own-edit-' + name).readOnly = false; });
    clearRefusal($('bw-own-edit-refusal'));
  };

  [[addSheet, 'bw-own-add'], [editSheet, 'bw-own-edit']].forEach(([sheet, prefix]) => {
    $(prefix + '-close').addEventListener('click', () => { if (!writing) sheet.close(); });
    $(prefix + '-cancel').addEventListener('click', () => { if (!writing) sheet.close(); });
    // A tap beside the sheet closes it (bw-collection.js), but not while a request runs: its answer needs the sheet.
    sheet.addEventListener('click', event => { if (writing && event.target === sheet) event.stopImmediatePropagation(); }, true);
    sheet.addEventListener('cancel', event => { if (writing) event.preventDefault(); });
    sheet.addEventListener('close', () => {
      reset();
      if (opener) opener.focus();
      opener = null;
    });
  });

  document.querySelectorAll('[data-bm-own-add]').forEach(button => button.addEventListener('click', () => open(addSheet, button)));
  document.querySelectorAll('[data-bm-own-edit]').forEach(button => button.addEventListener('click', () => {
    edited = button.dataset;
    FIELDS.forEach(name => { $('bw-own-edit-' + name).value = edited[name] || ''; });
    CREDIT_FIELDS.forEach(name => { $('bw-own-edit-' + name).readOnly = Boolean(edited.fixed); });
    open(editSheet, button);
  }));

  // After a change the page opens on the list: a folded box would hide what was changed.
  if (window.location.hash === '#bm-others-title') window.BrickSetBoxes?.open('other-models');
})();
