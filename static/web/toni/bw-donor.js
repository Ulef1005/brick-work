/* #1824: the donor box on the set page: Return, Not coming back, Return all and Dissolve copy.
   A change reloads the page, because the bar, the counts and the part list change with it; the message, its Undo and the refused lines are kept
   for that one reload. Names only ever go through textContent. */
(() => {
  'use strict';
  const box = document.querySelector('#bc-donor');
  if (!box) return;
  const KEY = 'bw-donor-receipt';
  const lines = [...box.querySelectorAll('[data-lending]')];
  const message = box.querySelector('[data-bc-donor-message]');
  const undo = box.querySelector('[data-bc-donor-undo]');
  const actions = [...box.querySelectorAll('[data-bc-donor-return],[data-bc-donor-not-back],[data-bc-donor-return-all],[data-bc-donor-dissolve],[data-bc-donor-undo]')];
  let busy = false;
  let undoEvent = null;

  const lineOf = id => lines.find(line => line.dataset.lending === String(id));
  /* The save route of the page, with its CSRF token. */
  const post = (action, body, task) => window.BrickRequest.send(box.dataset.saveUrl.replace('ACTION', action), body, {csrf: box.dataset.csrf, task});

  function say(text, role = 'status') {
    message.setAttribute('role', role);
    message.textContent = text;
  }

  /* The reason stands in the line and stays there. */
  function refuse(line, reason) {
    const place = line && line.querySelector('[data-bc-donor-refused]');
    if (!place) {
      say(reason, 'alert');
      return;
    }
    place.hidden = false;
    place.textContent = reason;
  }

  function clearRefusal(line) {
    const place = line.querySelector('[data-bc-donor-refused]');
    place.textContent = '';
    place.hidden = true;
  }

  function keep(text, eventId, refused) {
    const receipt = {copy: box.dataset.copy, message: text, event_id: eventId, refused};
    try {
      sessionStorage.setItem(KEY, JSON.stringify(receipt));
    } catch (error) { /* without storage the page still shows the new state */ }
  }

  /* Post once at a time. `done` returns true when something changed, and the page is loaded again. */
  async function act(action, body, done, failed) {
    if (busy) return;
    busy = true;
    actions.forEach(button => { button.disabled = true; });
    try {
      if (done(await post(action, body, action === 'undo' ? 'add-undo' : 'once'))) {
        location.reload();
        return;
      }
    } catch (error) {
      failed(window.BrickRequest.say(error));
    }
    busy = false;
    actions.forEach(button => { button.disabled = false; });
  }

  function endLine(button, id, action, words) {
    const line = button.closest('[data-lending]');
    clearRefusal(line);
    act(action, {lending_id: id}, result => {
      const refused = result.refused || [];
      if (refused.length) {
        refused.forEach(entry => refuse(lineOf(entry.id), entry.reason));
        return false;
      }
      keep(line.dataset[words], result.event_id, []);
      return true;
    }, reason => refuse(line, reason));
  }

  /* "All 12 parts are back in Copy 1. 6 parts are missing in Highway Diner again, 4 in Harbour Crane." Only what came back is counted. */
  function returnedWords(ended, all) {
    const missing = new Map();
    let total = 0;
    ended.map(lineOf).filter(Boolean).forEach(line => {
      const count = Number(line.dataset.quantity);
      const group = line.closest('[data-bc-donor-group]');
      total += count;
      if (group.dataset.missingIn) missing.set(group, (missing.get(group) || 0) + count);
    });
    const back = total === 1 ? '1 part is' : (all ? 'All ' : '') + total + ' parts are';
    const there = [...missing].map(([group, count], index) => index
      ? count + ' in ' + group.dataset.missingIn
      : count + (count === 1 ? ' part is' : ' parts are') + ' missing in ' + group.dataset.missingIn + ' again');
    return back + ' back in ' + box.dataset.copyName + '.' + (there.length ? ' ' + there.join(', ') + '.' : '');
  }

  box.querySelectorAll('[data-bc-donor-return]').forEach(button => button.addEventListener('click', () => endLine(button, button.dataset.bcDonorReturn, 'lending-return', 'back')));
  box.querySelectorAll('[data-bc-donor-not-back]').forEach(button => button.addEventListener('click', () => endLine(button, button.dataset.bcDonorNotBack, 'lending-not-back', 'gone')));

  const returnAll = box.querySelector('[data-bc-donor-return-all]');
  if (returnAll) returnAll.addEventListener('click', () => {
    if (busy) return;
    lines.forEach(clearRefusal);
    act('return-all', {copy_id: box.dataset.copy}, result => {
      const refused = result.refused || [];
      const ended = result.ended || [];
      if (!ended.length && refused.length) {
        refused.forEach(entry => refuse(lineOf(entry.id), entry.reason));
        return false;
      }
      if (ended.length) keep(returnedWords(ended, !refused.length), result.event_id, refused);
      return true;
    }, reason => say(reason, 'alert'));
  });

  /* The question of "Parted out" asks again; bw-collection.js posts its answer and goes to the Sets list. */
  const dissolve = box.querySelector('[data-bc-donor-dissolve]');
  if (dissolve) dissolve.addEventListener('click', () => {
    const question = document.querySelector('#bc-part-out');
    if (question && !question.open) question.showModal();
  });

  if (undo) undo.addEventListener('click', () => {
    if (undoEvent) act('undo', {event_id: undoEvent}, () => true, reason => say(reason, 'alert'));
  });

  /* "Show lent parts" of the build state sheets leads here: a folded box opens. */
  const toggle = box.querySelector('.bw-fold-toggle');
  document.querySelectorAll('[data-bc-show-lent]').forEach(link => link.addEventListener('click', () => {
    if (toggle && toggle.getAttribute('aria-expanded') === 'false') toggle.click();
  }));

  let receipt = null;
  try {
    receipt = JSON.parse(sessionStorage.getItem(KEY));
    sessionStorage.removeItem(KEY);
  } catch (error) { /* nothing to show */ }
  if (receipt && receipt.copy === box.dataset.copy) {
    say(receipt.message);
    undoEvent = receipt.event_id || null;
    undo.hidden = !undoEvent;
    (receipt.refused || []).forEach(entry => refuse(lineOf(entry.id), entry.reason));
  }
})();
