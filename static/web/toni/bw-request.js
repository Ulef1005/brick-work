/* Shared browser requests: one way to send, read and explain a failure (#1786, #1792). */
(() => {
  'use strict';
  const root = typeof window !== 'undefined' ? window : globalThis;

  const TASK_SENTENCES = {
    'read': 'Try again.',
    'add': 'It is not certain whether this was added. Press Add again; nothing is added twice.',
    'add-undo': 'It is not certain whether this was undone. Press Undo again.',
    'repeat': 'It is not certain whether this was saved.',
    'once': 'It is not certain whether this was saved. Check in a new tab; what you typed stays here.'
  };
  // Errors of the script itself: their message is never words for the user.
  const SCRIPT_ERRORS = ['TypeError', 'SyntaxError', 'ReferenceError', 'RangeError', 'EvalError', 'URIError'];

  class RequestError extends Error {
    constructor(kind, status, task, message) {
      super(message || '');
      this.name = 'RequestError';
      this.kind = kind;
      this.status = status === undefined ? null : status;
      this.task = task || null;
    }
  }

  const isAbort = error => Boolean(error) && error.name === 'AbortError';

  const el = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = text;
    if (className) node.className = className;
    return node;
  };

  // The JSON body of a 4xx reply, or null when it has none.
  const refusal = async response => {
    try {
      return await response.json();
    } catch (error) {
      if (isAbort(error)) throw error;
      return null;
    }
  };

  // The server's own words in that body, or ''.
  const serverText = body => [body?.error, body?.message].map(text => (typeof text === 'string' ? text.trim() : '')).find(Boolean) || '';

  // A refusal that names the "Confirm it is you" page of this site: go there (#2040).
  const goToConfirm = body => {
    if (typeof body?.confirm !== 'string') return;
    try {
      const url = new root.URL(body.confirm, root.location.href);
      if (url.origin === root.location.origin && url.pathname.endsWith('/manage/confirm')) root.location.assign(url.href);
    } catch (error) { /* a bad address or no location: the server's words are still shown */ }
  };

  const request = async (url, init, as, task) => {
    let response;
    try {
      response = await fetch(url, init);
    } catch (error) {
      if (isAbort(error)) throw error;
      throw new RequestError('offline', null, task);
    }
    const status = response.status;
    if (response.redirected && String(response.url).includes('/login')) throw Object.assign(new RequestError('server', status, task), {login: true});   // signed out: the login page came instead
    // A 5xx body is an HTML page: it is never read.
    if (status >= 500) throw new RequestError('server', status, task);
    if (status >= 400) {
      const body = await refusal(response), text = serverText(body);
      goToConfirm(body);
      throw Object.assign(new RequestError(text ? 'said' : 'refused', status, task, text), {data: body});
    }
    try {
      return as === 'text' ? await response.text() : await response.json();
    } catch (error) {
      if (isAbort(error)) throw error;
      throw new RequestError('server', status, task);
    }
  };

  const send = async (url, data, options) => {
    const {csrf, signal, fallback, headers, task} = options || {};
    const hasCsrf = csrf !== undefined && csrf !== null;
    const init = {method: 'POST', headers: {}, signal};
    if (typeof FormData !== 'undefined' && data instanceof FormData) {
      // The browser sets the multipart Content-Type itself, with its boundary.
      if (hasCsrf) data.append('csrf_token', csrf);
      init.body = data;
    } else {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(Object.assign({}, data, hasCsrf ? {csrf_token: csrf} : {}));
    }
    Object.assign(init.headers, headers);
    return request(url, init, 'json', task || fallback || null);
  };

  const read = async (url, options) => {
    const {as, signal, headers, cache, task} = options || {};
    const init = {method: 'GET', headers: Object.assign({}, headers), signal};
    if (cache) init.cache = cache;
    return request(url, init, as || 'json', task || null);
  };

  // Only the first sentence of a lost reply or a script fault, for a page with a second sentence of its own.
  const cause = error => {
    const kind = error instanceof RequestError ? error.kind : '';
    return kind === 'offline' ? 'No connection.' : kind === 'server' ? 'Something went wrong on the server.' : 'Something went wrong.';
  };

  const say = (error, task) => {
    if (isAbort(error)) return '';
    const sentence = TASK_SENTENCES[task || (error && error.task) || 'once'] || TASK_SENTENCES.once;
    if (error instanceof RequestError) {
      if (error.kind === 'said') return error.message;
      if (error.kind === 'refused') return 'The server did not accept this. Reload the page and try again.';
      return cause(error) + ' ' + sentence;
    }
    if (!error || SCRIPT_ERRORS.includes(error.name)) return cause(error) + ' ' + sentence;
    return error.message;
  };

  // Readable text on a brick colour, null without one; the same rule as `colour_ink` in brickwork/core/add.py (#1774).
  const ink = rgb => {
    if (!/^[0-9a-f]{6}$/i.test(rgb || '')) return null;
    const c = [0, 2, 4].map(i => parseInt(rgb.slice(i, i + 2), 16) / 255).map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4);
    const luminance = .2126 * c[0] + .7152 * c[1] + .0722 * c[2], dark = (luminance + .05) / (.0093081 + .05), light = 1.05 / (luminance + .05);
    return Math.max(dark, light) < 4.5 ? '#000000' : dark > light ? '#1A1816' : '#FFFFFF';
  };

  root.BrickRequest = {RequestError, el, send, read, say, cause, ink};
})();
