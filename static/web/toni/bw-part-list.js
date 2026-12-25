/* The copy page's Part list: the Switch sheet (design 4.4), Cancel of a pending BrickLink switch and Switch now for a ready one.
   Writes go through /collection/save/part-list*; a switch keeps its receipt where the page's Undo reads it. */
(() => {
 'use strict';
 const root = document.querySelector('#bw-collection');
 if (!root) return;
 const dialog = document.getElementById('bc-part-list');
 const body = dialog && dialog.querySelector('[data-bc-part-body]');
 const message = root.querySelector('[data-bc-message]');
 const receiptKey = 'bw-collection-receipt', flashKey = 'bw-part-list-flash';
 const store = (fn) => { try { return fn(sessionStorage); } catch (_) { return null; } };
 const flash = store(s => s.getItem(flashKey));
 function showNote(text) {
  if (!message) return;
  message.textContent = text;
  const note = message.closest?.('[data-bc-note]');
  if (note && text) note.hidden = false;
 }
 if (flash) { store(s => s.removeItem(flashKey)); showNote(flash); }
 const {send, read, say} = window.BrickRequest;
 const save = (action, data) => send(root.dataset.saveUrl.replace('ACTION', action), data, {csrf: root.dataset.csrf, task: 'once'});
 const done = result => {
  if (result.event_id) store(s => s.setItem(receiptKey, JSON.stringify({...result, screen: location.pathname})));
  else store(s => { s.removeItem(receiptKey); s.setItem(flashKey, result.message); });
  location.reload();
 };
 const bind = form => {
  const radios = [...form.querySelectorAll('input[name=choice]')];
  const sync = () => {
   const chosen = radios.find(r => r.checked);
   form.querySelectorAll('[data-bc-change]').forEach(s => { s.hidden = !chosen || s.dataset.bcChange !== chosen.value; });
   const remember = form.querySelector('[data-bc-preference]');
   if (remember) {                                                                      // a fetched list cannot be remembered for new copies
    remember.hidden = !chosen || chosen.dataset.remember === '0';
    const box = form.querySelector('[name=preference]');
    if (remember.hidden && box) box.checked = false;                                   // a hidden box is never sent ticked
   }
   const go = form.querySelector('button[type=submit]');
   if (go) go.disabled = !chosen;
  };
  radios.forEach(r => r.addEventListener('change', sync));
  form.querySelectorAll('[data-bw-close]').forEach(b => b.addEventListener('click', () => dialog.close()));
  const status = form.querySelector('[data-bc-form-message]');
  form.addEventListener('submit', async event => {
   event.preventDefault();
   const chosen = radios.find(r => r.checked);
   if (!chosen) return;
   const buttons = [...form.querySelectorAll('button')];
   buttons.forEach(b => { b.disabled = true; });
   if (status) status.textContent = 'Saving';
   try {
    const label = form.querySelector('[data-bc-preference]'), box = form.querySelector('[name=preference]');
    done(await save('part-list',{copy_id: form.dataset.copy, choice: chosen.value, preference: Boolean(box && box.checked && !(label && label.hidden))}));
   } catch (error) {
    if (status) status.textContent = say(error, 'once');
    buttons.forEach(b => { b.disabled = false; });
   }
  });
  sync();
 };
 root.querySelectorAll('[data-bc-part-list]').forEach(opener => opener.addEventListener('click', async () => {
  if (!dialog) return;
  opener.disabled = true;
  try {
   body.innerHTML = await read(opener.dataset.bcPartList, {as: 'text', headers: {Accept: 'text/html'}, task: 'read'});
   bind(body.querySelector('form'));
   dialog.showModal();
  } catch (error) { showNote(say(error, 'read')); }
  finally { opener.disabled = false; }
 }));
 root.querySelectorAll('[data-bc-part-act]').forEach(button => button.addEventListener('click', async () => {
  button.disabled = true;
  try { done(await save(button.dataset.bcPartAct, {copy_id: button.dataset.copy})); }
  catch (error) { showNote(say(error, 'once')); button.disabled = false; }
 }));
})();
