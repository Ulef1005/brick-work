/* Scan page controller runtime test (#2005) against a minimal DOM with real query semantics. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const toDataKey = attr => attr.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());

function splitSelectors(selector) {
 const out = [];
 let cur = '', bracket = 0;
 for (const ch of selector) {
  if (ch === '[') bracket++;
  else if (ch === ']') bracket--;
  if (ch === ',' && bracket === 0) { out.push(cur.trim()); cur = ''; }
  else cur += ch;
 }
 if (cur.trim()) out.push(cur.trim());
 return out;
}

function matchesSimple(node, sel) {
 if (!(node instanceof Element)) return false;
 let rest = sel.trim();
 if (!rest) return false;
 const tagMatch = rest.match(/^[a-zA-Z0-9-]+/);
 if (tagMatch) {
  if (node.tagName !== tagMatch[0].toUpperCase()) return false;
  rest = rest.slice(tagMatch[0].length);
 }
 while (rest) {
  if (rest[0] === '#') {
   const m = rest.slice(1).match(/^[a-zA-Z0-9_-]+/);
   if (!m || node.id !== m[0]) return false;
   rest = rest.slice(1 + m[0].length);
  } else if (rest[0] === '.') {
   const m = rest.slice(1).match(/^[a-zA-Z0-9_-]+/);
   if (!m || !node.classList.contains(m[0])) return false;
   rest = rest.slice(1 + m[0].length);
  } else if (rest[0] === '[') {
   const end = rest.indexOf(']');
   const expr = rest.slice(1, end);
   rest = rest.slice(end + 1);
   const eq = expr.indexOf('=');
   if (eq === -1) {
    if (!node.hasAttribute(expr.trim())) return false;
   } else {
    const key = expr.slice(0, eq).trim();
    const expected = expr.slice(eq + 1).trim().replace(/^["']|["']$/g, '');
    const actual = key.startsWith('data-') ? node.dataset[toDataKey(key)] : node.attributes[key];
    if (String(actual ?? '') !== expected) return false;
   }
  } else if (rest.startsWith(':checked')) {
   if (!node.checked) return false;
   rest = rest.slice(':checked'.length);
  } else if (rest.startsWith(':hidden')) {
   if (!node.hidden) return false;
   rest = rest.slice(':hidden'.length);
  } else {
   return false;
  }
 }
 return true;
}

function makeNodeList(items) {
 const list = {
  length: items.length,
  forEach(fn, thisArg) { for (let i = 0; i < items.length; i++) fn.call(thisArg, items[i], i, list); },
  [Symbol.iterator]() { return items[Symbol.iterator](); },
 };
 for (let i = 0; i < items.length; i++) list[i] = items[i];
 return list;
}

class Element {
 constructor(tag = 'div', attrs = {}) {
  this.tagName = tag.toUpperCase();
  this.children = [];
  this.parent = null;
  this.events = {};
  this.style = {};
  this.dataset = {};
  this.attributes = {};
  this.id = '';
  this.name = '';
  this.value = '';
  this.hidden = false;
  this.checked = false;
  this.disabled = false;
  this.files = [];
  this.textContent = '';
  this.open = false;
  this._doc = null;
  this._classes = new Set();
  const self = this;
  this.classList = {
   contains: n => self._classes.has(n),
   add: (...ns) => ns.forEach(n => self._classes.add(n)),
   remove: (...ns) => ns.forEach(n => self._classes.delete(n)),
   toggle: (n, on) => (on ?? !self._classes.has(n)) ? self._classes.add(n) : self._classes.delete(n),
  };
  Object.entries(attrs).forEach(([k, v]) => this.setAttribute(k, v));
 }
 get className() { return [...this._classes].join(' '); }
 set className(v) { this._classes = new Set(String(v || '').split(/\s+/).filter(Boolean)); }
 adopt(children) {
  children.forEach(c => {
   if (c instanceof Element) {
    if (c.parent) c.remove();
    c.parent = this;
   }
  });
  return children;
 }
 append(...children) { this.children.push(...this.adopt(children)); }
 prepend(...children) { this.children.unshift(...this.adopt(children)); }
 replaceChildren(...children) {
  this.children.forEach(c => { if (c instanceof Element) c.parent = null; });
  this.children = [...this.adopt(children)];
 }
 get childNodes() { return this.children; }
 get parentElement() { return this.parent || null; }
 get nextElementSibling() { return this.parent?.children[this.parent.children.indexOf(this) + 1] || null; }
 before(...nodes) {
  if (!this.parent) return;
  nodes.forEach(n => { if (n instanceof Element) n.remove(); });
  this.parent.children.splice(this.parent.children.indexOf(this), 0, ...this.parent.adopt(nodes));
 }
 insertBefore(node, next) {
  if (next) next.before(node);
  else { node.remove(); this.append(node); }
 }
 remove() {
  if (this.parent) this.parent.children = this.parent.children.filter(c => c !== this);
  this.parent = null;
 }
 replaceWith(...nodes) {
  if (!this.parent) return;
  const idx = this.parent.children.indexOf(this);
  this.parent.children.splice(idx, 1, ...this.parent.adopt(nodes));
  this.parent = null;
 }
 closest(selector) {
  let node = this;
  while (node && !matchesSimple(node, selector)) node = node.parent;
  return node || null;
 }
 setAttribute(k, v) {
  const val = String(v);
  this.attributes[k] = val;
  if (k === 'id') this.id = val;
  else if (k === 'class') this.className = val;
  else if (k === 'name') this.name = val;
  else if (k === 'value') this.value = val;
  else if (k === 'hidden') this.hidden = true;
  else if (k === 'checked') this.checked = true;
  else if (k === 'disabled') this.disabled = true;
  else if (k.startsWith('data-')) this.dataset[toDataKey(k)] = val;
 }
 getAttribute(k) { return this.attributes[k] ?? null; }
 hasAttribute(k) {
  if (k.startsWith('data-')) return Object.prototype.hasOwnProperty.call(this.dataset, toDataKey(k));
  return Object.prototype.hasOwnProperty.call(this.attributes, k);
 }
 removeAttribute(k) {
  delete this.attributes[k];
  if (k === 'hidden') this.hidden = false;
  else if (k === 'checked') this.checked = false;
  else if (k === 'disabled') this.disabled = false;
  else if (k.startsWith('data-')) delete this.dataset[toDataKey(k)];
 }
 addEventListener(k, fn) { (this.events[k] ||= []).push(fn); }
 focus() {
  if (!this._doc || this._doc.activeElement === this) return;
  this._doc.activeElement = this;
  (this.events.focus || []).forEach(fn => fn({}));
 }
 select() { this.selected = (this.selected || 0) + 1; }
 showModal() { this.open = true; }
 close() { this.open = false; (this.events.close || []).forEach(fn => fn()); }
 _descendants() {
  const out = [];
  for (const c of this.children) {
   if (c instanceof Element) {
    out.push(c, ...c._descendants());
   }
  }
  return out;
 }
 querySelectorAll(selector) {
  const all = this._descendants();
  const matched = [];
  for (const part of splitSelectors(selector)) {
   const chain = part.split(/\s+/).filter(Boolean);
   for (const node of all) {
    if (!matchesSimple(node, chain[chain.length - 1])) continue;
    let ok = true;
    let cur = node.parent;
    for (let i = chain.length - 2; i >= 0; i--) {
     while (cur && !matchesSimple(cur, chain[i])) cur = cur.parent;
     if (!cur) { ok = false; break; }
     cur = cur.parent;
    }
    if (ok && !matched.includes(node)) matched.push(node);
   }
  }
  return makeNodeList(matched);
 }
 querySelector(selector) {
  return this.querySelectorAll(selector)[0] || null;
 }
 async trigger(event = 'click', extra = {}) {
  const ev = {key: '', preventDefault() {}, ...extra};
  for (const fn of this.events[event] || []) await fn(ev);
  await flush();
 }
}

const flush = () => new Promise(resolve => setImmediate(resolve));
const textOf = node => {
 if (!node) return '';
 if (typeof node === 'string') return node.replace(/\u00a0/g, ' ');
 return [node.textContent || '', ...(node.children || []).map(textOf)].join(' ').replace(/\u00a0/g, ' ');
};

function makeStorage() {
 const map = new Map();
 return {
  getItem: k => map.has(k) ? map.get(k) : null,
  setItem: (k, v) => map.set(k, String(v)),
  removeItem: k => map.delete(k),
  _map: map,
 };
}

function createHarness({readOnly = false, demo = false, storage = makeStorage(), handler} = {}) {
 const document = {activeElement: null, events: {}, addEventListener(k, fn) { (this.events[k] ||= []).push(fn); }};
 const makeEl = (tag, attrs) => {
  const node = new Element(tag, attrs);
  node._doc = document;
  return node;
 };
 document.createElement = tag => makeEl(tag);
 document.createTextNode = text => Object.assign(makeEl('span'), {textContent: text});

 const root = makeEl('div', {id: 'bw-add', 'data-url': '/manage/add', 'data-keys-url': '/manage/catalogues', 'data-csrf': 'csrf'});
 root.dataset.wishlists = JSON.stringify([{id: 'default', name: 'Wishlist'}, {id: 'gifts', name: 'Gifts'}]);
 root.dataset.colours = JSON.stringify([]);
 root.dataset.lots = JSON.stringify([]);
 root.dataset.currency = 'EUR';
 if (readOnly) root.setAttribute('data-read-only', '');

 const makeRadio = (name, value, checked = false) => {
  const r = makeEl('input', {name, value});
  r.type = 'radio';
  r.checked = checked;
  return r;
 };

 const message = makeEl('p', {'data-message': ''});
 const intake = makeEl('div', {'data-intake': ''});
 const modeRow = makeEl('div', {class: 'bw-add-mode-row'});
 const howFieldset = makeEl('fieldset', {'aria-label': 'How'});
 ['search', 'paste', 'file', 'photo'].forEach(m => howFieldset.append(makeRadio('mode', m, false)));
 const scanTab = makeEl('label', {class: 'bw-add-scan-tab'});
 scanTab.append(makeRadio('mode', 'scan', true));
 modeRow.append(howFieldset, scanTab);
 intake.append(modeRow);

 const choices = makeEl('div', {'data-hide-mode': 'scan'});
 ['set', 'minifigure', 'part'].forEach(t => choices.append(makeRadio('type', t, t === 'set')));
 ['owned', 'loose', 'wishlist'].forEach(w => choices.append(makeRadio('where', w, w === 'owned')));
 intake.append(choices);

 const wishWrap = makeEl('label', {'data-where-only': 'wishlist'});
 const wishSelect = makeEl('select', {'data-wishlist-target': ''});
 wishSelect.value = 'default';
 wishWrap.append(wishSelect);
 intake.append(wishWrap);

 const searchPanel = makeEl('section', {'data-mode': 'search'});
 searchPanel.append(makeEl('input', {'data-search': ''}), makeEl('div', {'data-chips': ''}), makeEl('p', {'data-result-count': ''}), makeEl('select', {'data-sort': ''}), makeEl('div', {'data-results': ''}));
 const pastePanel = makeEl('section', {'data-mode': 'paste'});
 pastePanel.append(makeEl('textarea', {'data-paste': ''}));
 const filePanel = makeEl('section', {'data-mode': 'file'});
 filePanel.append(makeEl('input', {'data-file': ''}));
 const photoPanel = makeEl('section', {'data-mode': 'photo'});
 photoPanel.append(makeEl('input', {'data-photo': ''}), makeEl('input', {'data-keep': ''}));
 intake.append(searchPanel, pastePanel, filePanel, photoPanel);

 const scanPanel = makeEl('section', {'data-mode': 'scan'});
 if (readOnly) {
  const blocked = makeEl('p', {'data-scan-blocked': ''});
  blocked.textContent = 'This installation is read-only.';
  scanPanel.append(blocked);
 } else {
  const demoMsg = makeEl('p', {'data-scan-demo': '', hidden: ''});
  demoMsg.textContent = 'Scanning is not part of the demo.';
  const scanBody = makeEl('div', {'data-scan-body': ''});
  const whereSet = makeEl('fieldset');
  whereSet.append(makeRadio('scan-where', 'owned', true), makeRadio('scan-where', 'wishlist', false));
  const condSet = makeEl('fieldset', {'data-scan-detail': ''});
  condSet.append(makeRadio('scan-condition', 'new', true), makeRadio('scan-condition', 'used', false));
  const compSet = makeEl('fieldset', {'data-scan-detail': ''});
  compSet.append(makeRadio('scan-completeness', 'sealed', true), makeRadio('scan-completeness', 'complete', false), makeRadio('scan-completeness', 'incomplete', false));
  const hint = makeEl('p', {'data-scan-defaults-hint': ''});
  const scanInput = makeEl('input', {'data-scan-input': '', id: 'scan-code'});
  const cameraSlot = makeEl('div', {'data-scan-camera-slot': '', hidden: ''});
  const announce = makeEl('p', {'data-scan-announce': '', role: 'status', 'aria-live': 'polite'});
  const alertBox = makeEl('div', {'data-scan-alert': '', hidden: ''});
  const scanList = makeEl('div', {'data-scan-list': ''});
  scanBody.append(whereSet, condSet, compSet, hint, scanInput, cameraSlot, announce, alertBox, scanList);
  scanPanel.append(demoMsg, scanBody);
 }
 intake.append(scanPanel);

 const bar = makeEl('div', {class: 'bw-add-bar'});
 bar.append(makeEl('p', {'data-queued': ''}), makeEl('button', {'data-review': ''}));
 intake.append(bar);

 const candidates = makeEl('section', {'data-candidates': '', hidden: ''});
 candidates.append(makeEl('input', {'data-candidate-search': ''}), makeEl('select', {'data-candidate-filter': ''}), makeEl('select', {'data-candidate-sort': ''}), makeEl('div', {'data-candidate-chips': ''}), makeEl('p', {'data-candidate-count': ''}), makeEl('div', {'data-candidate-list': ''}));
 const unresolved = makeEl('section', {'data-unresolved': '', hidden: ''});
 unresolved.append(makeEl('input', {'data-unresolved-search': ''}), makeEl('select', {'data-unresolved-filter': ''}), makeEl('select', {'data-unresolved-sort': ''}), makeEl('div', {'data-unresolved-chips': ''}), makeEl('p', {'data-unresolved-count': ''}), makeEl('ul', {'data-unresolved-list': ''}));
 const reviewPanel = makeEl('section', {'data-review-panel': '', hidden: ''});
 const h2 = makeEl('h2');
 const kept = makeEl('div', {'data-kept': '', hidden: ''});
 kept.append(makeEl('p', {'data-kept-line': ''}), makeEl('button', {'data-kept-discard': ''}));
 const reviewBar = makeEl('div', {class: 'bw-add-bar'});
 reviewBar.append(makeEl('button', {'data-back': ''}), makeEl('button', {'data-confirm': ''}));
 reviewPanel.append(h2, makeEl('input', {'data-review-search': ''}), makeEl('select', {'data-review-filter': ''}), makeEl('select', {'data-review-sort': ''}), makeEl('button', {'data-review-clear': ''}), makeEl('div', {'data-review-chips': ''}), makeEl('p', {'data-review-count': ''}), kept, makeEl('tbody', {'data-review-rows': ''}), reviewBar);
 const jobs = makeEl('section', {'data-jobs': '', hidden: ''});
 const overall = makeEl('div', {'data-overall': ''});
 overall.append(makeEl('div', {'data-import-bar': ''}), makeEl('div', {'data-import-fill': ''}), makeEl('p', {'data-import-message': ''}));
 jobs.append(overall, makeEl('div', {'data-job-list': ''}), makeEl('button', {'data-undo': ''}), makeEl('button', {'data-again': ''}));
 const colourDialog = makeEl('dialog', {'data-colour-dialog': ''});
 colourDialog.append(makeEl('button', {'data-colour-close': ''}), makeEl('input', {'data-colour-search': ''}), makeEl('select', {'data-colour-filter': ''}), makeEl('select', {'data-colour-sort': ''}), makeEl('div', {'data-colour-chips': ''}), makeEl('p', {'data-colour-count': ''}), makeEl('div', {'data-colour-list': ''}));
 const progressTemplate = makeEl('template', {'data-progress-template': ''});
 progressTemplate.content = {cloneNode: () => makeEl('div')};

 root.append(message, intake, candidates, unresolved, reviewPanel, jobs, colourDialog, progressTemplate);
 document.querySelector = s => s === '#bw-add' ? root : null;
 document.activeElement = makeEl('body');

 const requests = [];
 const fetch = async (url, opts = {}) => {
  const body = opts.body ? JSON.parse(opts.body) : null;
  requests.push({url, body});
  return handler(url, body, requests);
 };

 const window = {
  addEventListener() {},
  matchMedia: () => ({matches: false}),
  sessionStorage: storage,
  ...(demo ? {BrickWorkDemo: {isDemo: true, note: 'Demo'}} : {}),
 };
 window.BrickImportProgress = class {
  constructor(el, ch, opts) { Object.assign(this, {el, ch, ...opts}); this.syncButton = () => {}; }
  destroy() {}
 };

 const context = {
  window, document, navigator: {onLine: true}, fetch, URLSearchParams,
  FormData: class {}, setTimeout, clearTimeout, setInterval: () => 1, clearInterval,
  location: {}, CSS: {escape: s => String(s)},
 };
 for (const name of ['formatting', 'widths', 'bw-request', 'bw-add', 'bw-add-scan']) {
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, `../static/web/toni/${name}.js`), 'utf8'), context);
 }

 const q = sel => root.querySelector(sel);
 const qa = sel => root.querySelectorAll(sel);
 const scan = async code => {
  const input = q('[data-scan-input]');
  input.value = code;
  await input.trigger('keydown', {key: 'Enter'});
 };
 return {root, document, window, storage, requests, q, qa, scan};
}

const okJson = data => ({ok: true, json: async () => data});
const setReply = (item, extra = {}) => okJson({token: 't-' + (item.number || 'x'), items: [item], unresolved: [], candidates: false, ...extra});
const problemReply = (code, reason, barcode) => okJson({token: 't-p', items: [], unresolved: [{number: code, reason, ...(barcode ? {barcode} : {})}], candidates: false});

const fishingCutter = {
 item_id: 101, kind: 'set', number: '4642-1', label: '4642-1', name: 'Fishing Cutter',
 theme: 'Harbour', year: 2012, image: 55, type_name: 'Set', quantity: 1, where: 'owned',
 condition: 'used', completeness: '', decision: '', owned: 1, wished: false, color_id: null,
};
const unknownSetA = {
 item_id: null, unknown: true, kind: 'set', number: '88801-1', label: '88801-1', name: 'Mystery Boat',
 theme: 'City', year: 2026, image: null, type_name: 'Set', quantity: 1, where: 'owned',
 condition: 'used', completeness: '', decision: '', owned: 0, wished: false, color_id: null,
};
const unknownSetB = {
 item_id: null, unknown: true, kind: 'set', number: '88802-1', label: '88802-1', name: 'Mystery Crane',
 theme: 'Technic', year: 2025, image: null, type_name: 'Set', quantity: 1, where: 'owned',
 condition: 'used', completeness: '', decision: '', owned: 0, wished: false, color_id: null,
};

(async () => {
 // 1. Replacing markup changes what later queries find (real DOM semantics).
 {
  const h = createHarness({handler: async () => okJson({token: 't', items: [], unresolved: [], candidates: false})});
  const list = h.q('[data-scan-list]');
  assert.ok(h.q('[data-scan-empty]'));
  list.replaceChildren();
  assert.equal(h.q('[data-scan-empty]'), null);
 }

 // 2. Digits + Enter add one row, empty the field, keep focus, and same code raises qty without request.
 {
  const h = createHarness({handler: async (url, body) => {
   if (url.endsWith('/review') && body.mode === 'paste') return setReply({...fishingCutter});
   throw Error('Unexpected ' + url);
  }});
  assert.equal(h.q('[data-queued]').textContent, 'Nothing scanned yet');
  assert.equal(h.q('[data-review]').textContent, 'Review 0 sets');
  assert.equal(h.q('[data-review]').disabled, true);
  assert.ok(textOf(h.q('[data-scan-empty]')).includes('Scanned sets appear here.'));
  assert.ok(!textOf(h.q('[data-scan-empty]')).includes('Nothing scanned yet'));

  await h.scan('5702017153261');
  assert.equal(h.q('[data-scan-input]').value, '');
  assert.equal(h.document.activeElement, h.q('[data-scan-input]'));
  assert.equal(h.requests.length, 1);
  assert.equal(h.requests[0].body.mode, 'paste');
  assert.equal(h.requests[0].body.type, 'set');
  assert.equal(h.requests[0].body.text, '5702017153261');
  assert.equal(h.q('[data-queued]').textContent, '1 set scanned');
  assert.equal(h.q('[data-review]').textContent, 'Review 1 set');
  assert.equal(h.q('[data-review]').disabled, false);

  const cardText = textOf(h.q('[data-scan-code="5702017153261"]'));
  assert.ok(cardText.includes('Fishing Cutter'));
  assert.ok(cardText.includes('Harbour · 2012'));
  assert.ok(cardText.includes('1 × New · Sealed'));
  assert.ok(cardText.includes('You own 1 already'));
  assert.ok(h.q('[data-scan-announce]').textContent.includes('Fishing Cutter'));

  // Scan same code again: quantity rises, no request.
  await h.scan('5702017153261');
  assert.equal(h.requests.length, 1);
  const againText = textOf(h.q('[data-scan-code="5702017153261"]'));
  assert.ok(againText.includes('Scanned again, now 2'));
  assert.ok(againText.includes('2 × New · Sealed'));
  assert.equal(h.qa('[data-scan-code]').length, 1);
 }

 // 3. Scans during a lookup are queued in order, one lookup at a time, none lost.
 {
  const order = [];
  const gates = [];
  const h = createHarness({handler: async (url, body) => {
   if (url.endsWith('/picture')) return okJson({image: null});
   order.push(body.text);
   let release;
   await new Promise(resolve => { release = resolve; gates.push(release); });
   return setReply({...fishingCutter, item_id: 200 + order.length, number: `${body.text}-1`, label: `${body.text}-1`, name: `Set ${body.text}`, image: null, owned: 0});
  }});
  await h.scan('111');
  await h.scan('222');
  await h.scan('333');
  assert.deepEqual(order, ['111']);
  assert.ok(textOf(h.q('[data-scan-code="111"]')).includes('Looking up 111'));
  assert.ok(textOf(h.q('[data-scan-code="222"]')).includes('Looking up 222'));
  assert.ok(textOf(h.q('[data-scan-code="333"]')).includes('Looking up 333'));
  assert.equal(h.q('[data-queued]').textContent, '3 sets scanned');
  assert.equal(h.q('[data-review]').disabled, true);   // no set is ready yet

  gates[0](); await flush(); await flush();
  assert.deepEqual(order, ['111', '222']);
  assert.equal(h.q('[data-queued]').textContent, '3 sets scanned');

  gates[1](); await flush(); await flush();
  assert.deepEqual(order, ['111', '222', '333']);
  assert.equal(h.q('[data-queued]').textContent, '3 sets scanned');

  gates[2](); await flush(); await flush();
  assert.equal(h.q('[data-queued]').textContent, '3 sets scanned');
  assert.equal(h.q('[data-review]').textContent, 'Review 3 sets');
  assert.ok(textOf(h.q('[data-scan-code="333"]')).includes('No image'));
 }

 // 4. Condition & completeness of session and changed row reach confirm; reload keeps two unknown sets; session > 1h still reviews.
 {
  const storage = makeStorage();
  const makeHandler = () => async (url, body) => {
   if (url.endsWith('/review') && body.mode === 'paste') {
    if (body.text === '88801') return setReply({...unknownSetA});
    if (body.text === '88802') return setReply({...unknownSetB});
    return setReply({...fishingCutter, condition: 'used', completeness: ''});
   }
   if (url.endsWith('/review') && body.mode === 'search') {
    return okJson({
     batch: 'b1', token: 'fresh-token-after-hour',
     items: body.items.map(it => ({
      item_id: it.item_id ?? null,
      unknown: it.item_id == null,
      kind: 'set',
      number: it.number || '4642-1',
      label: it.number || '4642-1',
      name: it.item_id ? 'Fishing Cutter' : (it.number === '88801-1' ? 'Mystery Boat' : 'Mystery Crane'),
      type_name: 'Set',
      quantity: it.quantity,
      where: body.where,
      condition: it.condition || 'used',
      completeness: '',
      decision: '',
      owned: 0,
      wished: false,
      color_id: null,
     })),
     unresolved: [],
     candidates: false,
    });
   }
   if (url.endsWith('/confirm')) {
    return okJson({batch: 'b1', receipts: body.items.map((it, i) => ({job_id: 10 + i, label: it.number, name: it.name, kind: 'set', url: '/x'}))});
   }
   if (url.includes('/jobs/')) return okJson({events: []});
   throw Error('Unexpected ' + url);
  };

  const h1 = createHarness({storage, handler: makeHandler()});
  h1.qa('input[name="scan-condition"]').forEach(r => { r.checked = r.value === 'used'; });
  await h1.q('input[name="scan-condition"][value="used"]').trigger('change');
  h1.qa('input[name="scan-completeness"]').forEach(r => { r.checked = r.value === 'complete'; });
  await h1.q('input[name="scan-completeness"][value="complete"]').trigger('change');

  await h1.scan('4642');
  await h1.scan('88801');
  await h1.scan('88802');
  assert.ok(textOf(h1.q('[data-scan-code="88801"]')).includes('Not in your catalogue, can still be added'));
  assert.ok(textOf(h1.q('[data-scan-code="88802"]')).includes('Not in your catalogue, can still be added'));

  await h1.q('[data-scan-toggle="88801"]').trigger('click');
  assert.equal(h1.document.activeElement, h1.q('[data-scan-qty="88801"]'));
  h1.q('[data-scan-cond="88801"]').value = 'new';
  await h1.q('[data-scan-cond="88801"]').trigger('change');
  h1.q('[data-scan-comp="88801"]').value = 'incomplete';
  await h1.q('[data-scan-comp="88801"]').trigger('change');
  await h1.q('[data-scan-close="88801"]').trigger('click');
  assert.equal(h1.document.activeElement, h1.q('[data-scan-toggle="88801"]'));

  const h2 = createHarness({storage, handler: makeHandler()});
  assert.equal(h2.qa('[data-scan-code]').length, 3);
  assert.ok(textOf(h2.q('[data-scan-code="4642"]')).includes('1 × Used · Complete'));
  assert.ok(textOf(h2.q('[data-scan-code="88801"]')).includes('1 × New · Incomplete'));
  assert.ok(textOf(h2.q('[data-scan-code="88802"]')).includes('1 × Used · Complete'));
  assert.equal(h2.requests.length, 0, 'reload does not re-ask finished lookups');

  await h2.q('[data-review]').trigger('click');
  const reviewReq = h2.requests.find(r => r.url.endsWith('/review'));
  assert.equal(reviewReq.body.mode, 'search');
  assert.equal(reviewReq.body.items.length, 3);
  assert.deepEqual(reviewReq.body.items[0], {item_id: null, kind: 'set', number: '88802-1', color_id: null, quantity: 1, condition: 'used'});
  assert.deepEqual(reviewReq.body.items[1], {item_id: null, kind: 'set', number: '88801-1', color_id: null, quantity: 1, condition: 'new'});
  assert.deepEqual(reviewReq.body.items[2], {item_id: 101, color_id: null, quantity: 1, condition: 'used'});

  await h2.q('[data-confirm]').trigger('click');
  const confirmReq = h2.requests.find(r => r.url.endsWith('/confirm'));
  assert.deepEqual(
   confirmReq.body.items.map(i => [i.number, i.condition, i.completeness]),
   [['88802-1', 'used', 'complete'], ['88801-1', 'new', 'incomplete'], ['4642-1', 'used', 'complete']]
  );
  assert.equal(h2.qa('[data-scan-code]').length, 0);
 }

 // 5. Interrupted lookup is re-asked after reload; discard keeps scan list; problem rows stay after Add.
 {
  const storage = makeStorage();
  storage.setItem('bw-add-scan', JSON.stringify({
   where: 'owned', condition: 'new', completeness: 'sealed', reviewed: null,
   rows: [{code: '777', number: null, item_id: null, name: '', theme: '', year: null, picture: null, quantity: 1, condition: 'new', completeness: 'sealed', problem: null, owned: 0, unknown: false, pending: true, notice: ''}],
  }));
  const h = createHarness({storage, handler: async (url, body) => {
   if (url.endsWith('/review') && body.mode === 'paste' && body.text === '777') return setReply({...fishingCutter, item_id: 777, number: '777-1', label: '777-1', name: '<script>Safe</script>'});
   if (url.endsWith('/review') && body.mode === 'paste' && body.text === '000') return problemReply('000', 'Unknown', {state: 'unreachable'});
   if (url.endsWith('/review') && body.mode === 'search') return okJson({batch: 'b2', token: 't2', items: [{...fishingCutter, item_id: 777, number: '777-1', label: '777-1', completeness: ''}], unresolved: [], candidates: false});
   if (url.endsWith('/confirm')) return okJson({batch: 'b2', receipts: [{job_id: 1, label: '777-1', name: 'Fishing Cutter', kind: 'set', url: '/x'}]});
   if (url.includes('/jobs/')) return okJson({events: []});
   throw Error('Unexpected ' + url);
  }});
  await flush(); await flush();
  assert.equal(h.requests.length, 1);
  assert.equal(h.requests[0].body.text, '777');
  assert.ok(textOf(h.q('[data-scan-code="777"]')).includes('<script>Safe</script>'));
  await h.scan('000');
  assert.equal(h.q('[data-queued]').textContent, '1 set scanned');

  await h.q('[data-review]').trigger('click');
  await h.q('[data-kept-discard]').trigger('click');
  assert.equal(h.qa('[data-scan-code]').length, 2);

  await h.q('[data-review]').trigger('click');
  await h.q('[data-confirm]').trigger('click');
  assert.equal(h.qa('[data-scan-code]').length, 1);
  assert.ok(h.q('[data-scan-code="000"]'));
 }

 // 6. Problem cards: none, several, check, unreachable, key, limit, refused, off, later.
 {
  const replies = {
   '100': problemReply('100', 'No match', {state: 'none'}),
   '200': problemReply('200', 'Two sets', {state: 'several', sets: [{number: '4642-1', name: 'Fishing Cutter'}, {number: '4643-1', name: 'Boat Transporter'}]}),
   '300': problemReply('300', 'Short', {state: 'check'}),
   '400': problemReply('400', 'Away', {state: 'unreachable'}),
   '500': problemReply('500', 'Missing key', {state: 'key'}),
   '600': problemReply('600', 'Limit', {state: 'limit'}),
   '700': problemReply('700', 'Brickset refused the request.', {state: 'refused'}),
   '800': problemReply('800', 'Brickset is turned off.', {state: 'off'}),
   '900': problemReply('900', 'Try again in a few minutes.', {state: 'later'}),
   '4642-1': setReply({...fishingCutter}),
  };
  const h = createHarness({handler: async (url, body) => replies[body.text]});
  const notice = () => h.q('[data-scan-alert]');
  await h.scan('300');
  assert.equal(h.q('[data-scan-code="300"]'), null);
  assert.ok(!notice().hidden && textOf(notice()).includes('This is not a full barcode. Scan it again.'));
  await h.scan('500');
  assert.equal(h.q('[data-scan-code="500"]'), null);
  assert.ok(textOf(notice()).includes('Scanning needs a Brickset key. Barcodes are looked up there. Set numbers work without a key.'));
  assert.ok(!textOf(notice()).includes('This is not a full barcode'));
  assert.equal(notice().querySelector('a').href, '/manage/catalogues');
  await h.scan('100');
  assert.equal(notice().hidden, true);   // the next scan takes the notice away
  for (const code of ['200', '400', '600', '700', '800', '900']) await h.scan(code);

  const c1 = textOf(h.q('[data-scan-code="100"]'));
  assert.ok(!c1.includes('Unknown barcode') && c1.includes('No set found for 100. Type the set number instead.') && c1.includes('Set number') && c1.includes('Look up') && c1.includes('Remove'));
  const c2 = textOf(h.q('[data-scan-code="200"]'));
  assert.ok(!c2.includes('Two sets') && c2.includes('This barcode belongs to more than one set. Choose yours.') && c2.includes('4642-1') && c2.includes('4643-1') && c2.includes('Choose'));
  const c4 = textOf(h.q('[data-scan-code="400"]'));
  assert.ok(!c4.includes('Brickset is away') && c4.includes('Brickset did not answer. The barcode stays here.') && c4.includes('Try again') && c4.includes('Remove'));
  const c6 = textOf(h.q('[data-scan-code="600"]'));
  assert.ok(!c6.includes('Daily limit') && c6.includes("Brickset's daily limit is used up. Try again tomorrow. The barcode stays here.") && c6.includes('Try again') && c6.includes('Remove'));
  for (const [code, reason] of [['700', 'Brickset refused the request.'], ['800', 'Brickset is turned off.'], ['900', 'Try again in a few minutes.']]) {
   const t = textOf(h.q(`[data-scan-code="${code}"]`));
   assert.ok(t.includes(reason) && t.includes('Try again') && t.includes('Remove'));
  }

  // Card b "Choose" turns row into Fishing Cutter; card a "Look up" of same set merges quantity to 2 with no second row.
  await h.q('[data-scan-choose="4642-1"]').trigger('click');
  await flush();
  assert.equal(h.q('[data-scan-code="200"]') && textOf(h.q('[data-scan-code="200"]')).includes('Fishing Cutter'), true);
  h.q('[data-scan-set-input="100"]').value = '4642-1';
  await h.q('[data-scan-lookup="100"]').trigger('click');
  await flush();
  assert.equal(h.q('[data-scan-code="100"]'), null);
  assert.ok(textOf(h.q('[data-scan-code="200"]')).includes('Scanned again, now 2'));

  // Removing a row moves focus sensibly.
  await h.q('[data-scan-remove="400"]').trigger('click');
  assert.equal(h.q('[data-scan-code="400"]'), null);
  assert.equal(h.document.activeElement, h.q('[data-scan-input]'));
 }

 // 6b. Review waits for the lookup that is still running, and stays on the list when that one finds nothing.
 for (const found of [true, false]) {
  let release;
  const h = createHarness({handler: async (url, body) => {
   if (body.mode === 'search') return okJson({token: 't', items: body.items.map(i => ({...fishingCutter, item_id: i.item_id, completeness: ''})), unresolved: [], candidates: false});
   if (body.text === '902') {
    await new Promise(resolve => { release = resolve; });
    return found ? setReply({...fishingCutter, item_id: 902, number: '902-1', label: '902-1', name: 'Late Set'}) : problemReply('902', 'No match', {state: 'none'});
   }
   return setReply({...fishingCutter});
  }});
  await h.scan('901');
  await h.scan('902');
  const pressed = h.q('[data-review]').trigger('click');
  await flush();
  assert.equal(h.requests.filter(r => r.body.mode === 'search').length, 0);
  release(); await pressed; await flush();
  const reviews = h.requests.filter(r => r.body.mode === 'search');
  assert.equal(reviews.length, found ? 1 : 0);
  if (found) assert.equal(reviews[0].body.items.length, 2);
 }

 // 6c. A card removed during the wait does not hide the card another lookup brings.
 {
  let release;
  const h = createHarness({handler: async (url, body) => {
   if (body.mode === 'search') return okJson({token: 't', items: [{...fishingCutter}], unresolved: [], candidates: false});
   if (body.text === 'old') return problemReply('old', 'No match', {state: 'none'});
   if (body.text === 'late') {
    await new Promise(resolve => { release = resolve; });
    return problemReply('late', 'No match', {state: 'none'});
   }
   return setReply({...fishingCutter});
  }});
  await h.scan('901');
  await h.scan('old');
  await h.scan('late');
  const pressed = h.q('[data-review]').trigger('click');
  await flush();
  await h.q('[data-scan-remove="old"]').trigger('click');
  release(); await pressed; await flush();
  assert.ok(h.q('[data-scan-set-input="late"]'));
  assert.equal(h.requests.filter(r => r.body.mode === 'search').length, 0);
 }

 // 6d. A lookup that ends in a notice gives the row its old quantity back, with its old problem.
 {
  const h = createHarness({handler: async (url, body) => {
   if (body.text === 'miss') return problemReply('miss', 'No match', {state: 'none'});
   return problemReply(body.text, 'Short', {state: body.text === '12345678' ? 'check' : 'key'});
  }});
  await h.scan('miss');
  await h.scan('miss');
  for (const typed of ['12345678 x3', '87654321, 5']) {
   h.q('[data-scan-set-input="miss"]').value = typed;
   await h.q('[data-scan-lookup="miss"]').trigger('click');
   await flush();
   assert.ok(h.q('[data-scan-set-input="miss"]'));
   assert.equal(JSON.parse(h.storage.getItem('bw-add-scan')).rows[0].quantity, 2, typed);
  }
 }

 // 6e. An error on the server itself is said in the server's words, not as Brickset's silence.
 {
  const reason = 'The barcode could not be looked up because of an error on this server';
  const h = createHarness({handler: async (url, body) => problemReply(body.text, reason, {state: 'error'})});
  await h.scan('5702016668001');
  assert.equal(JSON.parse(h.storage.getItem('bw-add-scan')).rows[0].problem.state, 'error');
  assert.ok(h.q('[data-scan-retry="5702016668001"]'));
  assert.equal(h.q('.bw-scan-why').textContent, reason);
 }

 // 7. Wishlist mode hides condition/completeness and does not send them.
 {
  const h = createHarness({handler: async (url, body) => {
   if (body.mode === 'paste') return setReply({...fishingCutter});
   return okJson({token: 'tw', items: [{...fishingCutter, where: 'wishlist', completeness: ''}], unresolved: [], candidates: false});
  }});
  h.qa('input[name="scan-where"]').forEach(r => { r.checked = r.value === 'wishlist'; });
  await h.q('input[name="scan-where"][value="wishlist"]').trigger('change');
  assert.ok(Array.from(h.qa('[data-scan-detail]')).every(el => el.hidden));
  await h.scan('4642');
  await h.q('[data-review]').trigger('click');
  const rev = h.requests.find(r => r.body.mode === 'search').body;
  assert.equal(rev.where, 'wishlist');
  assert.equal('condition' in rev.items[0], false);
  assert.equal('completeness' in rev.items[0], false);
 }

 // 8. Read-only and Demo show no field and make no request.
 {
  const ro = createHarness({readOnly: true, handler: async () => { throw Error('No request allowed'); }});
  assert.equal(ro.q('[data-scan-input]'), null);
  assert.ok(textOf(ro.q('[data-scan-blocked]')).includes('This installation is read-only.'));
  assert.equal(ro.requests.length, 0);

  const dm = createHarness({demo: true, handler: async () => { throw Error('No request allowed'); }});
  assert.equal(dm.q('[data-scan-demo]').hidden, false);
  assert.equal(dm.q('[data-scan-body]').hidden, true);
  assert.ok(textOf(dm.q('[data-scan-demo]')).includes('Scanning is not part of the demo.'));
  assert.equal(dm.requests.length, 0);
 }

 // 9. (A1) querySelectorAll returns a NodeList without Array methods (no find/filter/map).
 {
  const h = createHarness({handler: async (url, body) => setReply({...fishingCutter, item_id: Number(body.text) || 101, number: `${body.text}-1`, label: `${body.text}-1`, name: `Set ${body.text}`, owned: 0})});
  const nl = h.qa('input[name="scan-where"]');
  assert.equal(typeof nl.find, 'undefined');
  assert.equal(typeof nl.filter, 'undefined');
  assert.equal(typeof nl.map, 'undefined');
  assert.equal(typeof nl.forEach, 'function');
  assert.equal(typeof nl.length, 'number');
  assert.ok(nl[0]);
  assert.equal(Array.from(nl).length, nl.length);

  await h.scan('101');
  await h.scan('102');
  await h.q('[data-scan-toggle="101"]').trigger('click');
  assert.equal(h.document.activeElement, h.q('[data-scan-qty="101"]'));
  await h.q('[data-scan-close="101"]').trigger('click');
  assert.equal(h.document.activeElement, h.q('[data-scan-toggle="101"]'));
  await h.q('[data-scan-toggle="101"]').trigger('click');
  await h.q('[data-scan-remove="101"]').trigger('click');
  assert.equal(h.q('[data-scan-code="101"]'), null);
  assert.equal(h.document.activeElement, h.q('[data-scan-input]'));   // ready for the next scan
 }

 // 10. (A2) Counter and Review button sum the quantities, the row still being looked up included, problem rows not.
 {
  let releasePending;
  const h = createHarness({handler: async (url, body) => {
   if (body.text === 'pending-code') {
    await new Promise(resolve => { releasePending = resolve; });
    return setReply({...fishingCutter, item_id: 905, number: '905-1', label: '905-1', name: 'Late Set', owned: 0});
   }
   if (body.text === 'bad-code') return problemReply('bad-code', 'No match', {state: 'none'});
   return setReply({...fishingCutter, item_id: 900 + Number(body.text), number: `${body.text}-1`, label: `${body.text}-1`, name: `Set ${body.text}`, owned: 0});
  }});
  assert.equal(h.q('[data-queued]').textContent, 'Nothing scanned yet');
  assert.equal(h.q('[data-review]').textContent, 'Review 0 sets');
  assert.equal(h.q('[data-review]').disabled, true);

  await h.scan('1');
  assert.equal(h.q('[data-queued]').textContent, '1 set scanned');
  assert.equal(h.q('[data-review]').textContent, 'Review 1 set');
  assert.equal(h.q('[data-review]').disabled, false);

  await h.scan('2');
  await h.scan('2'); // quantity becomes 2
  await h.scan('3');
  await h.scan('bad-code');
  await h.scan('pending-code');
  // Five rows total: 1 (qty 1), 2 (qty 2), 3 (qty 1), bad-code (problem), pending-code (pending, qty 1) => 5.
  assert.equal(h.qa('[data-scan-code]').length, 5);
  assert.equal(h.q('[data-queued]').textContent, '5 sets scanned');
  assert.equal(h.q('[data-review]').textContent, 'Review 5 sets');

  await h.q('[data-scan-toggle="2"]').trigger('click');
  const qty2 = h.q('[data-scan-qty="2"]');
  qty2.value = '4';
  await qty2.trigger('input');
  assert.equal(h.q('[data-queued]').textContent, '7 sets scanned');
  assert.equal(h.q('[data-review]').textContent, 'Review 7 sets');

  releasePending(); await flush(); await flush();
  assert.equal(h.q('[data-queued]').textContent, '7 sets scanned');
  assert.equal(h.q('[data-review]').textContent, 'Review 7 sets');
 }

 // 11. (A4) Failed request shows say(error, 'read') text (not "Brickset did not answer") with Try again and Remove.
 {
  const h = createHarness({handler: async (url, body) => {
   if (body.text === 'away') return problemReply('away', 'Away', {state: 'unreachable'});
   throw new TypeError('Failed to fetch');
  }});
  await h.scan('netfail');
  await h.scan('away');

  let caught;
  try { await h.window.BrickRequest.send('/manage/add/review', {}, {csrf: 'csrf', task: 'read'}); }
  catch (err) { caught = err; }
  const expectedSay = h.window.BrickRequest.say(caught, 'read');
  assert.ok(expectedSay);

  const failText = textOf(h.q('[data-scan-code="netfail"]'));
  assert.ok(failText.includes(expectedSay));
  assert.ok(!failText.includes('Brickset did not answer'));
  assert.ok(failText.includes('Try again'));
  assert.ok(failText.includes('Remove'));

  const awayText = textOf(h.q('[data-scan-code="away"]'));
  assert.ok(awayText.includes('Brickset did not answer. The barcode stays here.'));
 }

 // 12. (A5) Reload after interrupted "Look up" (card a) or "Choose" (card b) re-asks with the stored lookup text.
 {
  const storage = makeStorage();
  let releaseTyped;
  let releaseChosen;
  const h1 = createHarness({storage, handler: async (url, body) => {
   if (body.text === '100') return problemReply('100', 'No match', {state: 'none'});
   if (body.text === '200') return problemReply('200', 'Two sets', {state: 'several', sets: [{number: '4642-1', name: 'Fishing Cutter'}, {number: '4643-1', name: 'Boat Transporter'}]});
   if (body.text === '4642-1') {
    await new Promise(resolve => { releaseTyped = resolve; });
    return setReply({...fishingCutter});
   }
   if (body.text === '4643-1') {
    await new Promise(resolve => { releaseChosen = resolve; });
    return setReply({...fishingCutter, item_id: 102, number: '4643-1', label: '4643-1', name: 'Boat Transporter'});
   }
   throw Error('Unexpected ' + body.text);
  }});
  await h1.scan('100');
  await h1.scan('200');
  h1.q('[data-scan-set-input="100"]').value = '4642-1';
  await h1.q('[data-scan-lookup="100"]').trigger('click');
  await h1.q('[data-scan-choose="4643-1"]').trigger('click');

  const saved = JSON.parse(storage.getItem('bw-add-scan'));
  assert.equal(saved.rows.find(r => r.code === '100').lookup, '4642-1');
  assert.equal(saved.rows.find(r => r.code === '100').pending, true);
  assert.equal(saved.rows.find(r => r.code === '200').lookup, '4643-1');
  assert.equal(saved.rows.find(r => r.code === '200').pending, true);

  // Reload before replies arrive: second instance must re-ask with '4642-1' and '4643-1', not '100' and '200'.
  const h2 = createHarness({storage, handler: async (url, body) => {
   if (body.text === '4642-1') return setReply({...fishingCutter});
   if (body.text === '4643-1') return setReply({...fishingCutter, item_id: 102, number: '4643-1', label: '4643-1', name: 'Boat Transporter'});
   throw Error('Wrong lookup text after reload: ' + body.text);
  }});
  await flush(); await flush(); await flush();
  assert.deepEqual(h2.requests.map(r => r.body.text).sort(), ['4642-1', '4643-1']);
  assert.ok(textOf(h2.q('[data-scan-code="100"]')).includes('Fishing Cutter'));
  assert.ok(textOf(h2.q('[data-scan-code="200"]')).includes('Boat Transporter'));
  releaseTyped?.();
  releaseChosen?.();
 }

 // 13. (A6) Another row's lookup finishing preserves focus and half-typed text in a "Set number" field.
 {
  let releaseSecond;
  const h = createHarness({handler: async (url, body) => {
   if (body.text === 'miss') return problemReply('miss', 'No match', {state: 'none'});
   if (body.text === 'slow') {
    await new Promise(resolve => { releaseSecond = resolve; });
    return setReply({...fishingCutter, item_id: 303, number: '303-1', label: '303-1', name: 'Slow Set', owned: 0});
   }
   throw Error('Unexpected ' + body.text);
  }});
  await h.scan('miss');
  await h.scan('slow');
  const setInput = h.q('[data-scan-set-input="miss"]');
  setInput.value = '464';
  setInput.focus();
  assert.equal(h.document.activeElement, setInput);

  releaseSecond(); await flush(); await flush();
  assert.ok(textOf(h.q('[data-scan-code="slow"]')).includes('Slow Set'));
  assert.equal(h.q('[data-scan-set-input="miss"]'), setInput);
  assert.equal(setInput.value, '464');
  assert.equal(h.document.activeElement, setInput);
 }

 // 14. (A7) askPicture writes fetched image back to row.picture and saves to sessionStorage.
 {
  const storage = makeStorage();
  const h = createHarness({storage, handler: async (url, body) => {
   if (url.endsWith('/picture')) return okJson({image: 99});
   return setReply({...fishingCutter, item_id: 404, number: '404-1', label: '404-1', name: 'Pic Set', image: null, owned: 0});
  }});
  await h.scan('404');
  await flush(); await flush();
  const saved = JSON.parse(storage.getItem('bw-add-scan'));
  assert.equal(saved.rows[0].picture, 99);
  const img = h.q('[data-scan-code="404"] img');
  assert.ok(img);
  assert.ok(String(img.src).includes('/manage/images/99'));
 }

 // 15. (A10) New scans appear at the top of the list (newest first) while lookups run in scan order.
 {
  const order = [];
  const gates = [];
  const h = createHarness({handler: async (url, body) => {
   order.push(body.text);
   await new Promise(resolve => { gates.push(resolve); });
   return setReply({...fishingCutter, item_id: 500 + order.length, number: `${body.text}-1`, label: `${body.text}-1`, name: `Set ${body.text}`, owned: 0});
  }});
  await h.scan('first');
  await h.scan('second');
  await h.scan('third');
  assert.deepEqual(Array.from(h.qa('[data-scan-code]')).map(el => el.dataset.scanCode), ['third', 'second', 'first']);
  assert.deepEqual(order, ['first']);
  gates[0](); await flush(); await flush();
  gates[1](); await flush(); await flush();
  gates[2](); await flush(); await flush();
  assert.deepEqual(order, ['first', 'second', 'third']);
  assert.deepEqual(Array.from(h.qa('[data-scan-code]')).map(el => el.dataset.scanCode), ['third', 'second', 'first']);
 }

 // 16. Only the Add of the scan's own review takes rows off the list, only the lines it held, and only their quantity.
 {
  let hold = null, batches = 0;
  const h = createHarness({handler: async (url, body) => {
   if (url.endsWith('/picture')) return okJson({image: null});
   if (url.endsWith('/confirm')) return okJson({batch: body.token, receipts: []});
   if (body.mode === 'search') {
    if (hold) await hold;
    const batch = `b${++batches}`;
    const kept = body.items.filter(i => i.item_id !== 3);      // the server refuses set 3
    return okJson({batch, token: batch, items: kept.map(i => ({...fishingCutter, item_id: i.item_id, number: `${i.item_id}-1`, label: `${i.item_id}-1`, quantity: i.quantity, completeness: ''})),
     unresolved: body.items.filter(i => i.item_id === 3).map(() => ({number: '3-1', reason: 'Refused'})), candidates: false});
   }
   return setReply({...fishingCutter, item_id: Number(body.text), number: `${body.text}-1`, label: `${body.text}-1`, name: `Set ${body.text}`, owned: 0});
  }});
  for (const code of ['1', '2', '3']) await h.scan(code);
  assert.equal(h.requests[0].body.scan, true);
  await h.q('[data-review]').trigger('click');
  const codes = () => Array.from(h.qa('[data-scan-code]')).map(n => n.dataset.scanCode);
  const other = JSON.parse(h.storage.getItem('bw-add-scan'));
  assert.deepEqual(other.reviewed, {batch: 'b1', rows: [['2', 1], ['1', 1]]});

  // Another review replaced it on the page: its Add leaves the scanned sets alone.
  h.window.BrickAdd.scan.applyScanReview({batch: 'other', token: 'other', items: [{...fishingCutter}], unresolved: [], candidates: false});
  await h.q('[data-confirm]').trigger('click');
  assert.deepEqual(codes(), ['3', '2', '1']);

  // Set 1 is scanned again while the request runs: Add takes one, one stays. Set 3 was refused and stays too.
  let release;
  hold = new Promise(resolve => { release = resolve; });
  const pressed = h.q('[data-review]').trigger('click');
  await flush();
  await h.scan('1');
  release(); await pressed; await flush();
  await h.q('[data-confirm]').trigger('click');
  assert.deepEqual(codes(), ['3', '1']);
  assert.ok(textOf(h.q('[data-scan-code="1"]')).includes('1 × New'));
 }

 // 17. A scan that lands in a quantity field is a scan, and the quantity stays.
 {
  const h = createHarness({handler: async (url, body) => setReply({...fishingCutter, item_id: Number(body.text), number: `${body.text}-1`, label: `${body.text}-1`, name: `Set ${body.text}`, owned: 0})});
  await h.scan('7');
  await h.q('[data-scan-toggle="7"]').trigger('click');
  const qty = h.q('[data-scan-qty="7"]');
  for (const typed of ['5', '57020', '5702017153261']) { qty.value = typed; await qty.trigger('input'); }
  await qty.trigger('keydown', {key: 'Enter'});
  assert.equal(h.q('[data-scan-qty="7"]').value, '1');
  assert.ok(h.q('[data-scan-code="5702017153261"]'));
  assert.equal(h.document.activeElement, h.q('[data-scan-input]'));
 }

 // 18. A lookup that ends while its own quantity has the focus gives the focus to the new field, not to the page.
 {
  let release;
  const h = createHarness({handler: async () => { await new Promise(resolve => { release = resolve; }); return setReply({...fishingCutter}); }});
  await h.scan('8');
  await h.q('[data-scan-toggle="8"]').trigger('click');
  const old = h.q('[data-scan-qty="8"]');
  release(); await flush(); await flush();
  assert.equal(h.q('[data-scan-qty="8"]'), old, 'the field in use stays, with its caret');
  assert.equal(h.document.activeElement, old);
  assert.equal(old.selected, 1);
  assert.ok(textOf(h.q('[data-scan-code="8"]')).includes('Fishing Cutter'));
  old.value = '4'; await old.trigger('input');
  assert.ok(textOf(h.q('[data-scan-code="8"]')).includes('4 × New · Sealed'));
  assert.equal(h.q('[data-queued]').textContent, '4 sets scanned');
 }

 // 18b. A reply that lands in the middle of a scan into the row's quantity leaves the digits alone.
 {
  let release;
  const h = createHarness({handler: async () => { await new Promise(resolve => { release = resolve; }); return setReply({...fishingCutter}); }});
  await h.scan('8');
  const field = h.q('[data-scan-qty="8"]');
  field.focus(); field.value = '57020'; await field.trigger('input');
  release(); await flush(); await flush();
  assert.ok(textOf(h.q('[data-scan-code="8"]')).includes('Fishing Cutter'));
  assert.equal(h.q('[data-scan-qty="8"]'), field);
  assert.equal(field.value, '57020');
 }

 // 18c. A copy that joins the row in the middle of such a scan is kept.
 {
  let release;
  const h = createHarness({handler: async (url, body) => {
   if (body.text === '9') await new Promise(resolve => { release = resolve; });
   return setReply(body.text.length > 1 ? {...fishingCutter, item_id: 99, number: '99-1', name: 'Other'} : {...fishingCutter});
  }});
  await h.scan('8');
  await h.scan('9');
  const field = h.q('[data-scan-qty="8"]');
  field.focus(); field.value = '57020'; await field.trigger('input');
  release(); await flush(); await flush();
  field.value = '5702017153261'; await field.trigger('input');
  await field.trigger('keydown', {key: 'Enter'});
  await flush();
  assert.equal(h.q('[data-scan-code="9"]'), null);
  assert.equal(h.q('[data-scan-qty="8"]').value, '2');
  assert.ok(h.q('[data-scan-code="5702017153261"]'));
 }

 // 19. Problem cards: a second box counts, a wrong typed number keeps the card, no sets to choose from asks for the number, a refusal shows its reason.
 {
  const replies = {
   miss: problemReply('miss', 'No match', {state: 'none'}),
   '12345678': problemReply('12345678', 'Short', {state: 'check'}),
   mine: problemReply('mine', 'This number belongs to your own set'),
   '4642-1': setReply({...fishingCutter}),
   empty: problemReply('empty', 'Two sets', {state: 'several', sets: []}),
  };
  const h = createHarness({handler: async (url, body) => replies[body.text]});
  const look = async text => { h.q('[data-scan-set-input="miss"]').value = text; await h.q('[data-scan-lookup="miss"]').trigger('click'); await flush(); };
  await h.scan('empty');
  assert.ok(h.q('[data-scan-set-input="empty"]') && h.q('[data-scan-remove="empty"]'));
  await h.scan('miss');
  await h.scan('miss');
  await look('12345678');
  assert.ok(h.q('[data-scan-set-input="miss"]'));
  assert.equal(h.q('[data-scan-alert]').hidden, false);
  await look('mine');
  assert.ok(textOf(h.q('[data-scan-code="miss"]')).includes('This number belongs to your own set'));
  await look('4642-1');
  assert.ok(textOf(h.q('[data-scan-code="miss"]')).includes('2 × New'));
 }

 // 20. A rescan joins a row only in the same condition and completeness; else it starts its own row, and both reach Add as they are.
 {
  const storage = makeStorage();
  const gates = [];
  let slow = false;
  const handler = async (url, body) => {
   if (url.endsWith('/confirm')) return okJson({batch: 'b9', receipts: []});
   if (body.mode === 'search') return okJson({batch: 'b9', token: 'b9', items: body.items.map(i => ({...fishingCutter, owned: 0, quantity: i.quantity, condition: i.condition, completeness: ''})), unresolved: [], candidates: false});
   if (slow) await new Promise(resolve => { gates.push(resolve); });
   return setReply({...fishingCutter, owned: 0});
  };
  const h = createHarness({storage, handler});
  const choose = async (name, value, page = h) => {
   page.qa(`input[name="${name}"]`).forEach(r => { r.checked = r.value === value; });
   await page.q(`input[name="${name}"][value="${value}"]`).trigger('change');
  };
  const bars = (page = h) => Array.from(page.qa('.bw-scan-sum')).map(n => textOf(n).trim().replace(/\s+/g, ' '));
  await h.scan('77');
  await choose('scan-condition', 'used');
  await choose('scan-completeness', 'complete');
  await h.scan('77');
  assert.equal(h.requests.length, 1, 'the set is known: no second lookup');
  assert.deepEqual(bars(), ['1 × Used · Complete Change', '1 × New · Sealed Change']);
  await h.scan('77');
  await choose('scan-condition', 'new');
  await choose('scan-completeness', 'sealed');
  await h.scan('77');
  assert.deepEqual(bars(), ['2 × Used · Complete Change', '2 × New · Sealed Change']);

  // The same set under another code, looked up while the defaults change, follows the condition it was scanned with.
  slow = true;
  await h.scan('78');
  await choose('scan-condition', 'used');
  await choose('scan-completeness', 'incomplete');
  await h.scan('78');
  assert.equal(h.qa('[data-scan-code]').length, 4);
  gates[0](); await flush(); await flush();
  gates[1](); await flush(); await flush();
  assert.deepEqual(bars(), ['1 × Used · Incomplete Change', '2 × Used · Complete Change', '3 × New · Sealed Change']);

  // A reload keeps the rows apart, each is changed and removed alone, and Add gets each as it stands.
  const again = createHarness({storage, handler});
  assert.equal(bars(again).length, 3);
  await again.q('.bw-scan-item [data-scan-remove]').trigger('click');
  assert.deepEqual(bars(again), ['2 × Used · Complete Change', '3 × New · Sealed Change']);
  await again.q('[data-review]').trigger('click');
  await again.q('[data-confirm]').trigger('click');
  const sent = again.requests.find(r => r.url.endsWith('/confirm'));
  if (!sent) { await again.q('[data-waiting-add]')?.trigger('click'); await again.q('[data-confirm]').trigger('click'); }
  const items = again.requests.find(r => r.url.endsWith('/confirm')).body.items;
  assert.deepEqual(items.map(i => [i.quantity, i.condition, i.completeness]), [[2, 'used', 'complete'], [3, 'new', 'sealed']]);
  assert.equal(again.qa('[data-scan-code]').length, 0);

  // On the wishlist there is no condition: a rescan always joins.
  slow = false;
  await choose('scan-where', 'wishlist', again);
  await again.scan('77');
  await choose('scan-condition', 'new', again);
  await again.scan('77');
  assert.equal(again.qa('[data-scan-code]').length, 1);
 }

 // 21. A barcode behind a typed quantity, in the Set number field, or typed while a button or a choice has the focus.
 {
  const h = createHarness({handler: async (url, body) => (body.text === 'miss' ? problemReply('miss', 'No match', {state: 'none'})
   : setReply({...fishingCutter, item_id: Number(body.text.slice(0, 9)), number: `${body.text}-1`, label: `${body.text}-1`, name: `Set ${body.text}`, owned: 0}))});
  await h.scan('7');
  const qty = () => h.q('[data-scan-qty="7"]');
  for (const [typed, code, left] of [['35702017153261', '5702017153261', '3'], ['4036000291452', '036000291452', '4'], ['10036000291452', '036000291452', '10'],
   ['0036000291452', '0036000291452', '10'], ['30036000291452', '0036000291452', '3']]) {
   qty().focus();
   qty().value = typed; await qty().trigger('input');
   await qty().trigger('keydown', {key: 'Enter'});
   assert.ok(h.q(`[data-scan-code="${code}"]`), code);
   assert.equal(qty().value, left);
  }
  await h.scan('miss');
  const field = h.q('[data-scan-set-input="miss"]');
  field.value = '4006381333931';
  await field.trigger('keydown', {key: 'Enter'});
  assert.ok(h.q('[data-scan-code="4006381333931"]') && h.q('[data-scan-set-input="miss"]'));
  field.value = '4644006381333931 x3';
  await field.trigger('keydown', {key: 'Enter'});
  assert.equal(field.value, '464');
  assert.equal(h.q('[data-scan-qty="4006381333931"]').value, '4');

  const type = key => h.document.events.keydown.forEach(fn => fn({key}));
  const scanField = h.q('[data-scan-input]');
  for (const at of ['input[name="scan-condition"]', '[data-scan-cond="7"]', '[data-scan-toggle="7"]', '[data-review]']) {
   h.q(at).focus(); type('5');
   assert.equal(h.document.activeElement, scanField, at);
  }
  qty().focus(); type('5');
  assert.equal(h.document.activeElement, qty());
  h.q('[data-review]').focus(); type('Enter');
  assert.equal(h.document.activeElement, h.q('[data-review]'));
  h.q('[data-intake]').hidden = true; type('5');
  assert.equal(h.document.activeElement, h.q('[data-review]'), 'the review has the page');
 }

 // 22. "x2" and ", 2" count, and a review that comes back empty leaves the kept one alone.
 {
  let refuse = false;
  const h = createHarness({handler: async (url, body) => {
   if (body.mode === 'search') return okJson(refuse ? {batch: 'empty', token: 'e', items: [], unresolved: [{number: '9', reason: 'Refused'}], candidates: false}
    : {batch: 'kept', token: 'k', items: body.items.map(i => ({...fishingCutter, quantity: i.quantity})), unresolved: [], candidates: false});
   assert.equal(body.text, '4642-1');
   return setReply({...fishingCutter});
  }});
  await h.scan('4642-1 x2');
  await h.scan('4642-1, 3');
  assert.equal(h.q('[data-queued]').textContent, '5 sets scanned');
  await h.q('[data-review]').trigger('click');
  refuse = true;
  await h.q('[data-review]').trigger('click');
  assert.deepEqual(JSON.parse(h.storage.getItem('bw-add-scan')).reviewed, {batch: 'kept', rows: [['4642-1', 5]]});
 }

 console.log('Brick Work Scan runtime: queue, repeat, reload, long session, problem cards, wishlist, read-only and demo passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
