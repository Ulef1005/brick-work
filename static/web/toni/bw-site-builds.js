/* The builds of Back of the Box Builds on the set page: the sheet that asks before one is loaded (#1974). */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const sheet = $('bw-site-load');
  if (!sheet) return;

  const submit = $('bw-site-load-go'), cancel = $('bw-site-load-cancel'), close = $('bw-site-load-close');
  let loading = false;                    // the request is on its way, or its answer's page is
  let row = null;                         // the build in the sheet
  let back = null;                        // where the focus goes when the sheet closes

  const lock = on => {
    loading = on;
    [submit, cancel, close].forEach(button => { button.disabled = on; });
    if (on) submit.setAttribute('aria-busy', 'true');
    else submit.removeAttribute('aria-busy');
    submit.textContent = on ? 'Loading…' : 'Load in 3D';
  };

  /* The answer's address can differ from this page's by its fragment only, which would not load the page again. */
  const go = url => {
    const target = new URL(url, window.location.href);
    if (target.pathname === window.location.pathname && target.search === window.location.search) {
      window.location.hash = target.hash;
      window.location.reload();
    } else window.location.assign(target.href);
  };

  /* The refusal stands in the build's row. Only a request without an answer can be tried again. */
  const refuse = error => {
    const button = row.querySelector('[data-bm-site-load]');
    const box = row.querySelector('[data-bm-site-refusal]');
    const again = Boolean(error.data && error.data.retry) || error.kind === 'offline' || error.kind === 'server';
    row.querySelector('.bm-site-line').hidden = true;
    box.textContent = window.BrickRequest.say(error, 'read');
    box.hidden = false;
    if (again) {
      button.textContent = 'Try again';
      button.setAttribute('aria-label', 'Try again: ' + row.dataset.name);
    } else button.hidden = true;
    back = again ? button : box;
    lock(false);
    sheet.close();
  };

  submit.addEventListener('click', async () => {
    if (loading || !row) return;
    lock(true);
    const box = row.querySelector('[data-bm-site-refusal]');
    box.textContent = '';
    box.hidden = true;
    row.querySelector('.bm-site-line').hidden = false;
    const form = new FormData();
    form.append('page', row.dataset.page);
    if (sheet.dataset.copy) form.append('copy', sheet.dataset.copy);
    try {
      const answer = await window.BrickRequest.send(sheet.dataset.loadUrl, form, {csrf: sheet.dataset.csrf, task: 'read'});
      go(answer.url);
    } catch (error) {
      refuse(error);
    }
  });

  [cancel, close].forEach(button => button.addEventListener('click', () => { if (!loading) sheet.close(); }));
  // A tap beside the sheet closes it (bw-collection.js), but not while the request runs.
  sheet.addEventListener('click', event => { if (loading && event.target === sheet) event.stopImmediatePropagation(); }, true);
  sheet.addEventListener('cancel', event => { if (loading) event.preventDefault(); });
  sheet.addEventListener('close', () => {
    // A browser can close a dialog without asking (Android's back gesture, a second Escape). The answer still needs its row.
    if (loading) {
      sheet.showModal();
      return;
    }
    if (back) back.focus();
    back = null;
    row = null;
  });

  document.querySelectorAll('[data-bm-site-load]').forEach(button => button.addEventListener('click', () => {
    row = button.closest('[data-bm-build]');
    back = button;
    $('bw-site-load-name').textContent = row.dataset.name;
    $('bw-site-load-by').textContent = row.dataset.builder ? ', built by ' + row.dataset.builder + '.' : ', builder not stated.';
    $('bw-site-load-page').href = row.dataset.page;
    sheet.showModal();
  }));
})();
