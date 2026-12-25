/* Build Scout (#9): the wide screen selects a set in place, the filter row folds on a phone, and the buttons send Build it, Add to wishlist and Undo. */
(function () {
  var root = document.getElementById('bw-build-scout');
  if (!root) return;
  var wide = window.matchMedia(window.BrickWidths.desktop);

  // #668: a scan runs only when asked. Scan follows its link, or sends the filter form when a stock or filter was changed in it; a scanned
  // list page shows the bare address, so a reload or coming back shows the Scan button again (Undo returns to the scanned page itself).
  var scanned = window.location.href;
  var scan = root.querySelector('[data-bs-scan]');
  var form = root.querySelector('form.bs-filters');
  if (scan && form) root.addEventListener('click', function (event) {      // the filter row's Start scan and, on a phone, the card's
    if (!event.target.closest('[data-bs-scan]')) return;
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button) return;      // a new tab keeps the plain link
    var changed = [].some.call(form.elements, function (field) {
      if (field.type === 'checkbox' || field.type === 'radio') return field.checked !== field.defaultChecked;
      if (field.options) return [].some.call(field.options, function (option) { return option.selected !== option.defaultSelected; });
      return field.type !== 'hidden' && 'defaultValue' in field && field.value !== field.defaultValue;
    });
    var link = root.querySelector('a[data-bs-scan]');
    if (event.target.closest('button')) {      // the row's Start scan submits the form, also without this script (#733 review)
      if (changed || !link) return;
      event.preventDefault();
      window.location.href = link.href;        // nothing changed: the plain scan address, which the static demo has
      return;
    }
    if (!changed) return;
    event.preventDefault();
    if (form.requestSubmit) form.requestSubmit(); else form.submit();
  });
  if (!scan && form && window.location.search && window.history && history.replaceState) {
    history.replaceState(history.state, '', window.location.pathname + window.location.hash);      // the list page only: a set's own page has no filter form
  }
  var narrow = window.matchMedia(window.BrickWidths.phoneOnly);

  // a row opens its own page; on a wide screen it selects the set beside the list instead
  root.addEventListener('click', function (event) {
    var row = event.target.closest('a.bs-row');
    if (!row || !wide.matches || event.metaKey || event.ctrlKey || event.shiftKey || !row.dataset.select) return;
    event.preventDefault();
    window.location.href = row.dataset.select;
  });

  // the Filters pills are always open on a wide screen and fold behind one button on a phone
  var folds = root.querySelectorAll('[data-bs-wide]');
  function fold() {
    folds.forEach(function (details) { details.open = !narrow.matches || details.dataset.touched === '1'; });
  }
  folds.forEach(function (details) { details.addEventListener('toggle', function () { details.dataset.touched = '1'; }); });
  if (narrow.addEventListener) narrow.addEventListener('change', fold); else narrow.addListener(fold);
  fold();

  // a filter number is as wide as its text, as the frame draws "0 %" and "any – any" (a number field has no content sizing of its own)
  function fit(input) { input.style.width = input.value ? (Math.max(input.value.length, 1) + 1) + 'ch' : (Math.max((input.placeholder || '').length, 1) + 0.5) + 'ch'; }   // #669: a digit of the label font is a little wider than 1ch
  root.querySelectorAll('.bs-input-wrap input[type=number]').forEach(function (input) { fit(input); input.addEventListener('input', function () { fit(input); }); });

  // one pop-over open at a time
  root.querySelectorAll('details.bs-pop').forEach(function (pop) {
    pop.addEventListener('toggle', function () {
      if (!pop.open) return;
      root.querySelectorAll('details.bs-pop').forEach(function (other) { if (other !== pop) other.open = false; });
    });
  });

  var sending = false;      // one request at a time: a failure enables the buttons, which must not free one that is still being sent

  function actions(panel) {
    return [panel.querySelector('[data-bs-build]'), panel.querySelector('[data-bs-wish]')].filter(Boolean);
  }

  // sends one press: `done` gets the reply; after any failure (#1786) the action buttons are as they were before the press and `failed` gets the words, none for an abort
  function send(panel, url, body, task, done, failed) {
    var before = actions(panel).map(function (button) { return button.disabled; });      // Build stays off after a copy was made, also when its Undo fails
    sending = true;
    actions(panel).forEach(function (button) { button.disabled = true; });
    window.BrickRequest.send(url, body, {csrf: root.dataset.csrf, task: task}).then(function (data) {
      sending = false;
      done(data);
    }).catch(function (error) {
      sending = false;
      actions(panel).forEach(function (button, index) { button.disabled = before[index]; });
      failed(window.BrickRequest.say(error, task));
    });
  }

  // `made` is the bold first sentence of a copy that was lent parts
  function say(panel, text, eventId, link, made) {
    var box = panel.querySelector('[data-bs-message]');
    box.classList.toggle('is-built', !!made);
    box.textContent = '';
    if (made) {
      var first = document.createElement('b');
      first.textContent = made;
      box.appendChild(first);
      box.appendChild(document.createTextNode(' '));
    }
    box.appendChild(document.createTextNode(text + ' '));
    if (link) {
      var open = document.createElement('a');
      open.href = link;
      open.textContent = 'Open the copy';
      box.appendChild(open);
      box.appendChild(document.createTextNode(' '));
    }
    if (eventId) {
      var undo = document.createElement('button');
      undo.type = 'button';
      undo.textContent = 'Undo';
      undo.addEventListener('click', function () {
        if (sending) return;
        undo.disabled = true;
        send(panel, root.dataset.undoUrl, {event_id: eventId}, 'add-undo', function () {
          if (window.location.href === scanned) window.location.reload(); else window.location.href = scanned;
        }, function (words) {
          undo.disabled = false;
          if (words) say(panel, words, eventId, link);      // the message keeps its Undo and its link
        });
      });
      box.appendChild(undo);
    }
  }

  root.querySelectorAll('[data-bs-panel]').forEach(function (panel) {
    var sources = JSON.parse(root.dataset.sources || '{}');
    var build = panel.querySelector('[data-bs-build]');
    var wish = panel.querySelector('[data-bs-wish]');
    var box = panel.querySelector('[data-bs-message]');
    var error = document.createElement('span');
    error.className = 'bs-error';
    // the error stands above the last message, which keeps its Undo and its link (#1833); a later success writes the box anew
    function failed(words) {
      if (!words) return;
      error.textContent = words + ' ';
      box.insertBefore(error, box.firstChild);
    }
    if (build) build.addEventListener('click', function () {
      if (sending) return;
      send(panel, root.dataset.buildUrl, sources, 'once', function (data) {      // a second press would make a second copy
        say(panel, data.message, data.event_id, data.url, data.made);
      }, failed);
    });
    if (wish) wish.addEventListener('click', function () {
      if (sending) return;
      var buildOff = !build || build.disabled;
      send(panel, root.dataset.wishUrl, {}, 'repeat', function (data) {      // the server answers `already` to a second press and writes nothing
        say(panel, data.message, data.already ? null : data.event_id);
        if (!buildOff) build.disabled = false;
      }, failed);
    });
  });
})();
