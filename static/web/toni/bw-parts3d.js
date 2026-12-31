/* 3D parts: results while typing (#1969). Without this file the form and the links do the same with page loads. */
(() => {
  'use strict';
  const form = document.getElementById('bw-p3d-form');
  const field = document.getElementById('bw-p3d-q');
  const status = document.getElementById('bw-p3d-status');
  let region = document.getElementById('bw-p3d-region');
  if (!form || !field || !status || !region) return;
  const root = form.closest('.bw-p3d');
  const clear = form.querySelector('[data-p3d-clear]');
  const toggle = form.querySelector('[data-p3d-prints]');
  const missedUrl = form.dataset.p3dMissed || '';
  const sentMissed = new Set();

  let number = 0, controller = null, typeTimer = 0, sayTimer = 0, waitTimer = 0, settleTimer = 0, composing = false, line = null, retry = null;
  let sendOnShow = false, canSettle = false;

  const shown = () => new URL(region.dataset.address, location.href);
  let unfinished = shown().searchParams.has('unfinished');
  const fold = text => String(text || '').trim().replace(/\s+/g, ' ').toLowerCase();
  const stopSettle = () => {
    clearTimeout(settleTimer);
    settleTimer = 0;
  };
  const reportMiss = () => {
    stopSettle();
    if (!missedUrl || !form.dataset.csrf) return;
    const q = field.value.trim();
    if (!q || fold(q) !== fold(shown().searchParams.get('q') || '')) return;
    if (!region.hasAttribute('data-p3d-lacks')) return;
    const id = fold(q);
    if (sentMissed.has(id)) return;
    sentMissed.add(id);
    window.BrickRequest.send(missedUrl, {q}, {csrf: form.dataset.csrf, headers: {'X-CSRF-Token': form.dataset.csrf}})
      .then(answer => { if (!answer?.kept) sentMissed.delete(id); }).catch(() => { sentMissed.delete(id); });
  };
  const scheduleSettle = () => {
    stopSettle();
    if (!missedUrl || document.hidden) return;
    const q = field.value.trim();
    if (!q || fold(q) !== fold(shown().searchParams.get('q') || '') || !region.hasAttribute('data-p3d-lacks')) return;
    if (sentMissed.has(fold(q))) return;
    settleTimer = setTimeout(() => {
      settleTimer = 0;
      if (!document.hidden && !controller && !typeTimer) reportMiss();
    }, Number(root.dataset.p3dSettle) || 5000);
  };

  const key = url => {
    const params = new URLSearchParams(url.search);
    params.sort();
    return params.toString();
  };

  // The shown address with what the form says now.
  const address = () => {
    const url = shown(), params = url.searchParams, q = field.value.trim(), prints = Boolean(form.elements.namedItem('prints'));
    const drop = names => names.forEach(name => params.delete(name));
    const set = (name, value) => (value ? params.set(name, value) : params.delete(name));
    if (q !== (params.get('q') || '')) drop(['every_colour', 'exact', 'sizes', 'from', 'show']);
    else if (prints !== params.has('prints')) drop(['from', 'show']);
    set('q', q);
    set('node', form.elements.namedItem('node')?.value);
    set('prints', prints ? '1' : '');
    set('unfinished', q && unfinished ? '1' : '');
    return url;
  };

  const tiles = from => [...from.querySelectorAll('.bw-p3d-c')].filter(tile => !tile.closest('.bw-p3d-near'));

  const stop = () => {
    number += 1;
    controller?.abort();
    controller = null;
    region.removeAttribute('aria-busy');
  };

  const rewait = () => {
    clearTimeout(waitTimer);
    if (!region.hasAttribute('data-p3d-wait')) return;
    waitTimer = setTimeout(() => {
      if (!document.hidden && !controller && !typeTimer) ask(shown(), 'wait');
    }, Number(root.dataset.p3dEvery) || 4000);
  };

  const hideFailure = () => {
    if (!line?.isConnected) return;
    if (line.contains(document.activeElement)) field.focus();
    line.remove();
  };

  const showFailure = (error, again) => {
    retry = again;
    if (!line) {
      line = window.BrickRequest.el('div', null, 'bw-p3d-fail');
      line.setAttribute('role', 'alert');
      const button = window.BrickRequest.el('button', 'Try again', 'btn sec sm');
      button.type = 'button';
      button.addEventListener('click', () => retry());
      line.append(window.BrickRequest.el('span'), button);
    }
    const text = window.BrickRequest.say(error, 'read');
    if (line.firstChild.textContent !== text) line.firstChild.textContent = text;
    if (!line.isConnected) region.before(line);
  };

  // The links of the form carry the words, so they follow the results.
  const links = () => {
    const point = (selector, names) => {
      const link = form.querySelector(selector), url = shown();
      if (!link) return;
      names.forEach(name => url.searchParams.delete(name));
      link.setAttribute('href', url.pathname + url.search);
    };
    point('[data-p3d-everywhere]', ['node', 'sizes', 'from', 'show']);
    point('[data-p3d-clear]', ['q', 'exact', 'unfinished', 'every_colour', 'from', 'show']);
  };

  const put = (next, how) => {
    hideFailure();
    if (how === 'wait' && next.hasAttribute('data-p3d-wait')) {
      region.removeAttribute('aria-busy');
      rewait();
      return;
    }
    const waited = region.hasAttribute('data-p3d-wait');
    const before = new Set(tiles(region).map(tile => tile.id));
    clearTimeout(sayTimer);
    region.replaceWith(next);
    region = next;
    history.replaceState(history.state, '', region.dataset.address);
    links();
    root.dispatchEvent(new CustomEvent('bw-p3d:results'));
    if (how === 'more') {
      tiles(region).find(tile => !before.has(tile.id))?.focus({preventScroll: true});
      status.textContent = `Showing ${tiles(region).length.toLocaleString('en-GB')} of ${Number(region.dataset.total).toLocaleString('en-GB')}`;
    } else {
      let text = region.dataset.say;
      if (!text && waited && !region.hasAttribute('data-p3d-wait')) text = region.querySelector('.bw-p3d-box h2')?.textContent || 'The search is ready.';
      if (text) sayTimer = setTimeout(() => { status.textContent = text; }, 700);
    }
    rewait();
    if (how === 'now') {
      if (sendOnShow) {
        sendOnShow = false;
        reportMiss();
      } else if (canSettle) {
        scheduleSettle();
      }
    } else if (how === 'wait' && !region.hasAttribute('data-p3d-wait') && canSettle) {
      scheduleSettle();
    }
  };

  const ask = async (url, how) => {
    stop();
    clearTimeout(waitTimer);
    const mine = number;
    controller = new AbortController();
    region.setAttribute('aria-busy', 'true');
    root.dispatchEvent(new CustomEvent('bw-p3d:leaving'));
    const target = new URL(url);
    target.searchParams.set('fragment', '1');
    try {
      const html = await window.BrickRequest.read(target.pathname + target.search, {as: 'text', signal: controller.signal, task: 'read'});
      if (mine !== number) return;
      const next = new DOMParser().parseFromString(html, 'text/html').getElementById('bw-p3d-region');
      if (!next) throw new window.BrickRequest.RequestError('server', 200, 'read');
      controller = null;
      put(next, how);
    } catch (error) {
      if (mine !== number) return;
      controller = null;
      region.removeAttribute('aria-busy');
      if (error.name === 'AbortError') return;
      sendOnShow = false;
      if (error.login) {
        location.assign(url.pathname + url.search);
        return;
      }
      showFailure(error, () => ask(url, how));
      rewait();
    }
  };

  // Ask for what the form says now, unless it is shown already.
  const go = () => {
    clearTimeout(typeTimer);
    typeTimer = 0;
    stop();
    const url = address();
    if (key(url) !== key(shown())) {
      ask(url, 'now');
      return;
    }
    hideFailure();
    rewait();
    if (sendOnShow) {
      sendOnShow = false;
      reportMiss();
      return;
    }
    if (canSettle) scheduleSettle();
  };

  const quiet = () => {
    clearTimeout(sayTimer);
    status.textContent = '';
  };

  const typed = () => {
    stop();
    clearTimeout(typeTimer);
    clearTimeout(waitTimer);
    stopSettle();
    sendOnShow = false;
    canSettle = true;
    typeTimer = 0;
    quiet();
    root.dispatchEvent(new CustomEvent('bw-p3d:leaving'));
    if (clear) clear.hidden = !field.value;
    unfinished = /[\p{L}\p{N}]$/u.test(field.value);
    if (!composing) typeTimer = setTimeout(go, 250);
  };

  const plain = event => !(event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey);

  field.addEventListener('input', typed);
  field.addEventListener('compositionstart', () => { composing = true; });
  field.addEventListener('compositionend', () => {
    composing = false;
    typed();
  });

  form.addEventListener('submit', event => {
    event.preventDefault();
    unfinished = false;
    sendOnShow = true;
    canSettle = true;
    go();
  });

  clear?.addEventListener('click', event => {
    if (!plain(event)) return;
    event.preventDefault();
    field.value = '';
    clear.hidden = true;
    field.focus();
    unfinished = false;
    sendOnShow = false;
    canSettle = false;
    stopSettle();
    quiet();
    go();
  });

  toggle?.addEventListener('click', event => {
    event.preventDefault();
    stopSettle();
    sendOnShow = false;
    const on = toggle.getAttribute('aria-checked') !== 'true';
    toggle.setAttribute('aria-checked', String(on));
    toggle.value = on ? '0' : '1';
    const input = form.elements.namedItem('prints');
    if (!on) input?.remove();
    else if (!input) form.prepend(Object.assign(document.createElement('input'), {type: 'hidden', name: 'prints', value: '1'}));
    quiet();
    go();
  });

  root.addEventListener('click', event => {
    const link = event.target.closest('[data-p3d-more]');
    if (!link || !plain(event)) return;
    const url = new URL(link.href);
    if ((url.searchParams.get('from') || '') !== (shown().searchParams.get('from') || '')) return;
    event.preventDefault();
    if (!typeTimer && !controller) ask(url, 'more');   // newer words go first
  });

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stopSettle();
    else {
      rewait();
      if (canSettle) scheduleSettle();
    }
  });
  window.addEventListener('pagehide', () => {
    stop();
    clearTimeout(typeTimer);
    clearTimeout(sayTimer);
    clearTimeout(waitTimer);
    stopSettle();
    sendOnShow = false;
    typeTimer = 0;
  });
  window.addEventListener('pageshow', event => {
    if (event.persisted) rewait();
  });

  form.dataset.ready = '1';
  rewait();
  if (canSettle) scheduleSettle();
})();
