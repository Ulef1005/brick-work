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
  const over = new Set();        // lines whose lending ended on this page, which was not loaded again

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
      return true;
    } catch (error) {
      try {
        sessionStorage.removeItem(KEY);        // an older message must not come back; full storage still removes
      } catch (blocked) { /* nothing can be read either */ }
      return false;
    }
  }

  /* The receipt could not be stored, so a reload would lose it: the page shows it here and stays. */
  function stay(text, eventId, refused, ended) {
    say(text);
    undoEvent = eventId || null;
    if (undo) undo.hidden = !undoEvent;
    refused.forEach(entry => refuse(lineOf(entry.id), entry.reason));
    ended.forEach(line => over.add(line));
  }

  /* The buttons after a request without a reload: an ended line stays off, and Return all and Dissolve go off when no line is left. */
  function release() {
    const noneLeft = over.size > 0 && lines.every(line => over.has(line));
    actions.forEach(button => {
      const line = button.closest('[data-lending]');
      button.disabled = line ? over.has(line) : noneLeft && button !== undo;
    });
  }

  /* Post once at a time. `done` returns true when the page is to be loaded again. */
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
    release();
  }

  function endLine(button, id, action, words) {
    const line = button.closest('[data-lending]');
    clearRefusal(line);
    act(action, {lending_id: id, copy_id: box.dataset.copy}, result => {
      const refused = result.refused || [];
      if (refused.length) {
        refused.forEach(entry => refuse(lineOf(entry.id), entry.reason));
        return false;
      }
      if (keep(line.dataset[words], result.event_id, [])) return true;
      stay(line.dataset[words], result.event_id, [], [line]);
      return false;
    }, reason => refuse(line, reason));
  }

  /* "All 12 parts are back in Copy 1. 6 parts are missing in Highway Diner again, 4 in Harbour Crane." Only what came back is counted,
     as the server lists it: the page may not show every lending. */
  function returnedWords(returned, all) {
    const missing = new Map();
    let total = 0;
    returned.forEach(({quantity, to}) => {
      total += quantity;
      if (to) missing.set(to, (missing.get(to) || 0) + quantity);
    });
    const back = total === 1 ? '1 part is' : (all ? 'All ' : '') + total + ' parts are';
    const there = [...missing].map(([name, count], index) => index
      ? count + ' in ' + name
      : count + (count === 1 ? ' part is' : ' parts are') + ' missing in ' + name + ' again');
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
      if (!ended.length) return true;
      const text = returnedWords(result.returned || [], !refused.length);
      if (keep(text, result.event_id, refused)) return true;
      stay(text, result.event_id, refused, ended.map(lineOf).filter(Boolean));        // `ended` holds lending ids
      return false;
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
    if (receipt && receipt.copy === box.dataset.copy) sessionStorage.removeItem(KEY);        // the message of another copy waits for its own page
  } catch (error) { /* nothing to show */ }
  if (receipt && receipt.copy === box.dataset.copy) {
    say(receipt.message);
    undoEvent = receipt.event_id || null;
    if (undo) undo.hidden = !undoEvent;
    (receipt.refused || []).forEach(entry => refuse(lineOf(entry.id), entry.reason));
  }
})();
