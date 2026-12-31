/* #1586 slice 3, #1981: search result links, back-to-search state, and taking a set from the address. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const NO_RESOLVED = 'No resolved items · check the unresolved lines';
const SENT_WAITING = 'The set is not in this review yet. Add or discard the review first, then the set is put in.';
const ALREADY_OTHER_WHERE = 'This set is already in the review · change Where on its row';
const scripts = ['formatting', 'widths', 'bw-request', 'bw-add'].map(name =>
 fs.readFileSync(path.join(__dirname, `../static/web/toni/${name}.js`), 'utf8'));

class Element {
 constructor(tag = 'div', ns = null) {
  this.tagName = tag.toUpperCase();
  this.namespaceURI = ns;
  this.children = [];
  this.events = {};
  this.style = {};
  this.dataset = {};
  this.value = '';
  this.hidden = false;
  this.checked = false;
  this.disabled = false;
  this.attributes = {};
  this.files = [];
  this.textContent = '';
  this.className = '';
  const names = new Set();
  this.classList = {
   add: n => names.add(n),
   contains: n => names.has(n),
   remove: n => names.delete(n),
   toggle: (n, on) => on ? names.add(n) : names.delete(n),
  };
 }
 adopt(children) {children.forEach(c => {if (c instanceof Element) c.parent = this;}); return children;}
 append(...children) {this.children.push(...this.adopt(children));}
 prepend(...children) {this.children.unshift(...this.adopt(children));}
 replaceChildren(...children) {this.children = [...this.adopt(children)];}
 get childNodes() {return this.children;}
 before(...nodes) {
  nodes.forEach(n => {if (n instanceof Element) n.remove();});
  this.parent.children.splice(this.parent.children.indexOf(this), 0, ...this.parent.adopt(nodes));
 }
 insertBefore(node, next) {if (next) next.before(node); else {node.remove(); this.append(node);}}
 get parentElement() {return this.parent || null;}
 get nextElementSibling() {return this.parent?.children[this.parent.children.indexOf(this) + 1] || null;}
 closest(selector) {
  let node = this;
  while (node && !(node.className || '').split(' ').includes(selector.slice(1))) node = node.parent;
  return node || null;
 }
 remove() {
  if (this.parent) this.parent.children = this.parent.children.filter(c => c !== this);
  this.parent = null;
 }
 replaceWith() {}
 setAttribute(k, v) {this.attributes[k] = String(v);}
 getAttribute(k) {return this.attributes[k];}
 removeAttribute(k) {delete this.attributes[k];}
 addEventListener(k, fn) {(this.events[k] ||= []).push(fn);}
 focus() {if (this._ownerDoc) this._ownerDoc.activeElement = this;}
 showModal() {this.open = true;}
 close() {this.open = false; (this.events.close || []).forEach(fn => fn());}
 querySelector(selector) {
  if (selector === 'h2') {
   if (!this.heading) {this.heading = new Element('h2'); this.heading._ownerDoc = this._ownerDoc;}
   return this.heading;
  }
  if (selector === '.bw-import-progress') {
   if (!this.progress) {this.progress = new Element(); this.progress._ownerDoc = this._ownerDoc;}
   return this.progress;
  }
  return this.children.find(c => c.tagName === selector.toUpperCase()) || Object.assign(new Element(), {_ownerDoc: this._ownerDoc});
 }
 async trigger(event = 'click', payload = {}) {
  const args = {key: '', preventDefault() {}, ...payload};
  for (const fn of this.events[event] || []) await fn(args);
  await settle();
 }
}

const nodeList = items => {
 const list = {
  length: items.length,
  item: i => items[i] ?? null,
  forEach: (fn, thisArg) => items.forEach((v, i) => fn.call(thisArg, v, i, list)),
  [Symbol.iterator]: () => items[Symbol.iterator](),
 };
 items.forEach((item, i) => {list[i] = item;});
 return list;
};

const flush = () => new Promise(resolve => setImmediate(resolve));
const settle = async () => {for (let i = 0; i < 8; i++) await flush();};
const walk = node => node instanceof Element ? [node, ...node.children.flatMap(walk)] : [];
const anchors = node => walk(node).filter(n => n.tagName === 'A');
const hasNestedAnchor = node => walk(node).some(n => n.tagName === 'A' && n.children.some(c => anchors(c).length > 0));

const setRow = (overrides = {}) => ({
 item_id: 7, kind: 'set', number: '123-1', label: '123-1', name: 'Synthetic castle',
 type_name: 'Set', image: 'abc123', url: '/collection/item/7?from=add',
 quantity: 1, where: 'owned', condition: 'used', completeness: '', decision: '',
 owned: 0, wished: false, color_id: null, ...overrides,
});

const partRow = (overrides = {}) => ({
 item_id: 20, kind: 'part', number: '3001', label: '3001', name: 'Synthetic brick',
 type_name: 'Part', image: 'def456',
 quantity: 1, where: 'loose', condition: 'used', completeness: '', decision: '',
 owned: 0, wished: false, color_id: 11, ...overrides,
});

const createApp = (opts = {}) => {
 const names = [
  'wishlist-target', 'map-wanted', 'candidate-search', 'candidate-filter', 'candidate-sort', 'candidate-chips', 'candidate-count',
  'unresolved-search', 'unresolved-filter', 'unresolved-sort', 'unresolved-chips', 'unresolved-count',
  'colour-dialog', 'colour-search', 'colour-filter', 'colour-sort', 'colour-count', 'colour-list', 'colour-chips', 'colour-close',
  'message', 'queued', 'review', 'search', 'sort', 'results', 'result-count', 'chips',
  'review-rows', 'review-search', 'review-filter', 'review-sort', 'review-count', 'review-chips',
  'confirm', 'intake', 'candidates', 'candidate-list', 'review-panel', 'unresolved', 'unresolved-list',
  'paste', 'file', 'photo', 'keep', 'jobs', 'job-list', 'overall', 'progress-template', 'undo', 'back', 'again', 'review-clear',
  'kept', 'kept-line', 'kept-discard', 'waiting', 'waiting-line', 'waiting-add', 'waiting-skip',
  'bought', 'bought-on', 'bought-title', 'bought-note', 'bought-form', 'bought-kind', 'bought-existing', 'bought-lot',
  'bought-fields', 'bought-name-field', 'bought-name', 'bought-price-label', 'bought-sign', 'bought-price', 'bought-date',
  'bought-place', 'bought-storage', 'bought-split',
 ];
 const document = {
  querySelector: s => s === '#bw-add' ? root : null,
  createElement: tag => {const node = new Element(tag); node._ownerDoc = document; return node;},
  activeElement: null,
  addEventListener() {},
 };
 if (opts.withSvg !== false) {
  document.createElementNS = (ns, tag) => {const node = new Element(tag, ns); node._ownerDoc = document; return node;};
 }
 const nodes = Object.fromEntries(names.map(n => {
  const node = new Element(n.includes('search') ? 'input' : 'div');
  node._ownerDoc = document;
  return [n, node];
 }));
 document.activeElement = Object.assign(new Element('body'), {_ownerDoc: document});
 nodes['wishlist-target'].value = 'gifts';
 nodes['map-wanted'].checked = true;
 nodes.sort.value = 'number';
 nodes.sort.options = [{value: 'number'}, {value: 'name'}];
 nodes['candidate-sort'].value = 'score';
 nodes['unresolved-sort'].value = 'number';
 nodes['review-sort'].value = 'number';
 nodes['progress-template'].content = {cloneNode() {return Object.assign(new Element(), {_ownerDoc: document});}};
 nodes.search.value = opts.query || '';

 const page = Object.assign(new Element(), {_ownerDoc: document});
 const bars = {
  review: Object.assign(new Element(), {_ownerDoc: document}),
  confirm: Object.assign(new Element(), {_ownerDoc: document}),
 };
 page.append(nodes.message, nodes.intake, nodes['review-panel']);
 nodes['review-panel'].append(nodes['kept']);
 for (const [name, panel] of [['review', 'intake'], ['confirm', 'review-panel']]) {
  bars[name].className = 'bw-add-bar';
  bars[name].append(nodes[name]);
  nodes[panel].append(bars[name]);
 }

 const radios = {
  type: ['set', 'minifigure', 'part', 'instructions', 'box', 'gear', 'book', 'catalog'],
  where: ['owned', 'loose', 'wishlist'],
  mode: ['search', 'paste', 'file', 'photo'],
  bought: ['new', 'existing'],
 };
 const groups = Object.fromEntries(Object.entries(radios).map(([k, list]) => [
  k,
  list.map(v => Object.assign(new Element('input'), {
   _ownerDoc: document,
   value: v,
   checked: k === 'where' ? v === (opts.where || 'owned') : k === 'mode' ? v === (opts.mode || 'search') : k === 'type' ? v === (opts.type || 'set') : v === 'new',
  })),
 ]));
 const modePanels = ['search', 'paste', 'file', 'photo'].map(mode => Object.assign(new Element(), {_ownerDoc: document, dataset: {mode}}));

 const root = Object.assign(new Element(), {_ownerDoc: document});
 root.dataset = {
  wishlists: JSON.stringify([{id: 'default', name: 'Wishlist'}, {id: 'gifts', name: 'Gifts'}]),
  url: '/manage/add',
  csrf: 'csrf',
  colours: JSON.stringify([{color_id: 11, name: 'Synthetic blue', rgb: 'ABCDEF'}]),
  lots: JSON.stringify([{id: 1, name: 'Synthetic lot'}]),
  currency: 'EUR',
  ...(opts.dataset || {}),
 };
 root.querySelector = s => {
  const data = s.match(/^\[data-([^\]]+)\]$/);
  if (data) return nodes[data[1]];
  const radio = s.match(/input\[name=["']?(\w+)["']?\](?::checked|\[value=([^\]]+)\])/);
  if (radio) return radio[2] ? groups[radio[1]].find(r => r.value === radio[2]) : groups[radio[1]].find(r => r.checked);
  throw Error('Unknown selector ' + s);
 };
 root.querySelectorAll = s => {
  if (s === '[data-mode]') return nodeList(modePanels);
  const m = s.match(/input\[name=["']?(\w+)["']?\]/);
  if (m) return nodeList(groups[m[1]]);
  return nodeList([]);
 };

 const store = opts.store || new Map();
 const storageLog = {gets: [], sets: [], removes: []};
 const sessionStorage = opts.storage || {
  getItem: k => {storageLog.gets.push(k); return store.has(k) ? store.get(k) : null;},
  setItem: (k, v) => {storageLog.sets.push([k, String(v)]); store.set(k, String(v));},
  removeItem: k => {storageLog.removes.push(k); store.delete(k);},
 };
 const historyCalls = [];
 const windowEvents = {};
 const location = {href: opts.href || '/manage/add', search: opts.search || ''};
 const window = {
  sessionStorage,
  location,
  history: {replaceState(state, title, url) {historyCalls.push({state, title, url}); if (typeof url === 'string') {location.href = url; location.search = url.includes('?') ? url.slice(url.indexOf('?')) : '';}}},
  addEventListener(name, fn) {(windowEvents[name] ||= []).push(fn);},
  matchMedia: () => ({matches: false}),
  BrickImportProgress: class {
   constructor(r, ch, o) {Object.assign(this, {root: r, channel: ch, ...o}); this.syncButton = () => {};}
   destroy() {}
  },
 };

 const requests = [];
 const fetch = async (url, init = {}) => {
  const body = init.body ? JSON.parse(init.body) : null;
  requests.push({url, body});
  if (url.includes('/search?')) {
   const items = typeof opts.searchItems === 'function' ? opts.searchItems(url) : (opts.searchItems || []);
   return {ok: true, json: async () => ({count: items.length, items})};
  }
  if (url.endsWith('/review')) {
   return opts.onReview ? opts.onReview(body, requests) : {ok: true, json: async () => ({token: 'tok-1', batch: 'b-1', items: [setRow()], unresolved: []})};
  }
  if (url.endsWith('/confirm')) {
   return opts.onConfirm ? opts.onConfirm(body) : {ok: true, json: async () => ({batch: 'b-1', receipts: []})};
  }
  if (url.includes('/jobs/')) return {ok: true, json: async () => ({events: []})};
  throw Error('Unexpected request ' + url);
 };

 const context = {
  window, document, navigator: {onLine: true}, fetch, URLSearchParams,
  FormData: class {}, setTimeout, clearTimeout, setInterval: () => 1, clearInterval, location,
  CSS: {escape: s => String(s)},
 };
 for (const code of scripts) vm.runInNewContext(code, context);

 const emitWindow = async (name, event = {}) => {
  for (const fn of windowEvents[name] || []) await fn(event);
  await settle();
 };
 const runSearch = async query => {
  nodes.search.value = query;
  await nodes.search.trigger('input');
  await new Promise(r => setTimeout(r, 180));
  await settle();
 };
 return {root, nodes, groups, store, storageLog, historyCalls, location, requests, emitWindow, runSearch, bars};
};

const scenarios = {
 async links() {
  const app = createApp({
   searchItems: [
    setRow(),
    setRow({item_id: 8, number: '456-1', label: '456-1', name: '', url: '/collection/item/8?from=add', to_check: true}),
    partRow(),
   ],
  });
  await settle();
  await app.runSearch('castle');
  const [first, second, third] = app.nodes.results.children;

  // Set row with name: one link with picture, identity and chevron, then separate Select button.
  assert.equal(anchors(first).length, 1);
  const link = first.children[0];
  assert.equal(link.tagName, 'A');
  assert.equal(link.className, 'bw-add-open');
  assert.equal(link.href, '/collection/item/7?from=add');
  // Named by its own text, number and name apart; the picture says the same and stays silent.
  assert.equal(link.attributes['aria-label'], undefined);
  assert.equal(link.children[0].attributes['aria-hidden'], 'true');
  assert.equal(link.children[1].children.map(c => c.textContent ?? c).join(''), '123-1 Synthetic\u00a0castle');
  assert.equal(link.children[0].className, 'bw-add-picture');
  assert.equal(link.children[1].className, 'identity');
  assert.equal(link.children[2].tagName, 'SVG');
  assert.equal(link.children[2].attributes.viewBox, '0 0 24 24');
  assert.equal(link.children[2].attributes.width, '18');
  assert.equal(link.children[2].attributes.height, '18');
  assert.equal(link.children[2].attributes.stroke, 'currentColor');
  assert.equal(link.children[2].attributes['stroke-width'], '1.6');
  assert.equal(link.children[2].attributes['stroke-linecap'], 'round');
  assert.equal(link.children[2].attributes['aria-hidden'], 'true');
  assert.equal(link.children[2].children[0].attributes.d, 'M9 6l6 6-6 6');
  const select = first.children[1];
  assert.equal(select.tagName, 'BUTTON');
  assert.equal(select.className, 'bw-add-select');
  assert.equal(select.textContent, 'Select');

  // Set row without name falls back to number, and To check stays outside the link.
  assert.equal(second.children[0].attributes['aria-label'], undefined);
  assert.equal(second.children[0].children[1].children[0].textContent, '456-1');
  assert.equal(hasNestedAnchor(second), false);
  assert.deepEqual(anchors(second).map(a => a.href), ['/collection/item/8?from=add', '/manage/unresolved']);
  assert.equal(second.children[1].textContent, 'To check · Unresolved figures');
  assert.equal(second.children[2].className, 'bw-add-select');

  // Part row without url keeps plain DOM with no link.
  assert.equal(anchors(third).length, 0);
  assert.equal(third.children[0].className, 'bw-add-picture');
  assert.equal(third.children[1].className, 'identity');
  assert.equal(third.children[2].className, 'bw-add-select');

  // Without document.createElementNS, chevron is left out and row still renders.
  const noSvg = createApp({withSvg: false, searchItems: [setRow()]});
  await settle();
  await noSvg.runSearch('castle');
  const noSvgLink = noSvg.nodes.results.children[0].children[0];
  assert.equal(noSvgLink.tagName, 'A');
  assert.equal(noSvgLink.children.length, 2);
 },

 async click_saves_search() {
  const app = createApp({searchItems: [setRow(), setRow({item_id: 8, number: '456-1', label: '456-1', name: 'Tower', url: '/collection/item/8?from=add'})]});
  await settle();
  app.nodes.sort.value = 'name';
  await app.runSearch('castle');
  // Select the second set only, then click the first set's link.
  await app.nodes.results.children[1].children[1].trigger('click');
  assert.equal(app.nodes.queued.textContent, '1 selected');
  await app.nodes.results.children[0].children[0].trigger('click');
  assert.equal(app.nodes.queued.textContent, '1 selected');
  assert.equal(app.nodes.results.children[0].children[1].textContent, 'Select');
  const saved = JSON.parse(app.store.get('bw-add-search'));
  assert.deepEqual(saved, {q: 'castle', type: 'set', where: 'owned', list: 'gifts', sort: 'name', queued: [{item_id: 8, color_id: null, quantity: 1}]});
  assert.equal(app.historyCalls.at(-1).url, '/manage/add?back=search');

  // Blocked storage must not throw or stop replaceState.
  const blocked = createApp({
   searchItems: [setRow()],
   storage: {
    getItem() {throw new Error('blocked');},
    setItem() {throw new Error('blocked');},
    removeItem() {throw new Error('blocked');},
   },
  });
  await settle();
  await blocked.runSearch('castle');
  await blocked.nodes.results.children[0].children[0].trigger('click');
  assert.equal(blocked.historyCalls.at(-1).url, '/manage/add?back=search');
  assert.equal(blocked.nodes.queued.textContent, 'Nothing selected yet');
 },

 async click_new_tab_does_not_save() {
  for (const payload of [
   {ctrlKey: true},
   {metaKey: true},
   {shiftKey: true},
   {altKey: true},
   {button: 1},
   {button: 2},
  ]) {
   const app = createApp({searchItems: [setRow()]});
   await settle();
   await app.runSearch('castle');
   await app.nodes.results.children[0].children[0].trigger('click', payload);
   assert.equal(app.store.has('bw-add-search'), false);
   assert.equal(app.storageLog.sets.length, 0);
   assert.equal(app.historyCalls.length, 0);
   assert.equal(app.location.href, '/manage/add');
  }
  const plain = createApp({searchItems: [setRow()]});
  await settle();
  await plain.runSearch('castle');
  await plain.nodes.results.children[0].children[0].trigger('click', {button: 0});
  assert.equal(plain.store.has('bw-add-search'), true);
  assert.equal(plain.historyCalls.at(-1).url, '/manage/add?back=search');
  assert.equal(plain.location.href, '/manage/add?back=search');
 },

 async back_search_restores() {
  // Without backSearch, bw-add-search is never read.
  const plainStore = new Map([['bw-add-search', JSON.stringify({q: 'castle', type: 'set', sort: 'name', queued: [{item_id: 7, color_id: null, quantity: 1}]})]]);
  const plain = createApp({store: plainStore, mode: 'paste', searchItems: [setRow()]});
  await settle();
  assert.equal(plain.storageLog.gets.includes('bw-add-search'), false);
  assert.equal(plain.requests.length, 0);
  assert.equal(plainStore.has('bw-add-search'), true);

  // With backSearch and valid key: fields restored, one search, row selected, key removed, URL stripped.
  const store = new Map([['bw-add-search', JSON.stringify({q: 'castle', type: 'set', sort: 'name', queued: [{item_id: 7, color_id: null, quantity: 1}]})]]);
  const app = createApp({
   store,
   mode: 'paste',
   search: '?back=search',
   dataset: {backSearch: ''},
   searchItems: [setRow(), setRow({item_id: 8, number: '456-1', label: '456-1', name: 'Tower', url: '/collection/item/8?from=add'})],
  });
  await settle();
  assert.equal(app.nodes.search.value, 'castle');
  assert.equal(app.nodes.sort.value, 'name');
  assert.equal(app.groups.mode.find(r => r.checked).value, 'search');
  assert.equal(app.groups.type.find(r => r.checked).value, 'set');
  assert.equal(app.requests.filter(r => r.url.includes('/search?')).length, 1);
  assert.equal(app.nodes.results.children[0].children[1].textContent, 'Selected');
  assert.equal(app.nodes.results.children[1].children[1].textContent, 'Select');
  assert.equal(app.nodes.queued.textContent, '1 selected');
  assert.equal(store.has('bw-add-search'), false);
  assert.equal(app.historyCalls.at(-1).url, '/manage/add');

  // Where and the wishlist come back too; a value the page does not offer is dropped.
  for (const [saved, where, list] of [[{where: 'wishlist', list: 'default'}, 'wishlist', 'default'], [{where: 'attic', list: 'nobody'}, 'owned', 'gifts']]) {
   const wished = createApp({
    store: new Map([['bw-add-search', JSON.stringify({q: 'castle', type: 'set', sort: 'name', ...saved, queued: [{item_id: 7, color_id: null, quantity: 1}]})]]),
    search: '?back=search', dataset: {backSearch: ''}, searchItems: [setRow()],
    onReview: () => ({ok: true, json: async () => ({token: 't', batch: 'b', items: [], unresolved: []})}),
   });
   await settle();
   await wished.nodes.review.trigger('click');
   const body = wished.requests.find(r => r.url.endsWith('/review')).body;
   assert.deepEqual([body.where, body.list_id], [where, list]);
  }

  // A review that may have been added already stays in view with its warning.
  const unsure = createApp({
   store: new Map([
    ['bw-add-review', JSON.stringify({batch: 'b-8', token: 'kept-8', candidate: null, sent: true, unresolved: [], rows: [setRow({item_id: 98, number: '98-1', label: '98-1', name: 'Sent set'})], queued: []})],
    ['bw-add-search', JSON.stringify({q: 'castle', type: 'set', sort: 'name', queued: [{item_id: 7, color_id: null, quantity: 1}]})],
   ]),
   search: '?back=search', dataset: {backSearch: ''}, searchItems: [setRow()],
  });
  await settle();
  assert.equal(unsure.nodes['review-panel'].hidden, false);
  assert.match(unsure.nodes['kept-line'].textContent, /not certain whether this was added/);
  await unsure.nodes.back.trigger('click');
  assert.equal(unsure.nodes.intake.hidden, false);
  assert.equal(unsure.nodes.results.children[0].children[1].textContent, 'Selected');

  // With a kept review too, the review stays kept and the search is visible.
  const keptStore = new Map([
   ['bw-add-review', JSON.stringify({batch: 'b-9', token: 'kept-9', candidate: null, sent: false, unresolved: [], rows: [setRow({item_id: 99, number: '99-1', label: '99-1', name: 'Kept set'})], queued: []})],
   ['bw-add-search', JSON.stringify({q: 'castle', type: 'set', sort: 'name', queued: [{item_id: 7, color_id: null, quantity: 1}]})],
  ]);
  const both = createApp({store: keptStore, search: '?back=search', dataset: {backSearch: ''}, searchItems: [setRow()]});
  await settle();
  assert.equal(both.nodes.intake.hidden, false);
  assert.equal(both.nodes['review-panel'].hidden, true);
  assert.equal(both.nodes['kept'].hidden, false);
  assert.equal(both.nodes.results.children[0].children[1].textContent, 'Selected');
  assert.equal(both.requests.filter(r => r.url.includes('/search?')).length, 1);

  // pageshow with persisted:true cleans up key and strips ?back=search; persisted:false does nothing.
  const bfStore = new Map([['bw-add-search', JSON.stringify({q: 'x'})]]);
  const bf = createApp({store: bfStore, search: '?back=search'});
  await settle();
  await bf.emitWindow('pageshow', {persisted: false});
  assert.equal(bfStore.has('bw-add-search'), true);
  await bf.emitWindow('pageshow', {persisted: true});
  assert.equal(bfStore.has('bw-add-search'), false);
  assert.equal(bf.historyCalls.at(-1).url, '/manage/add');
 },

 async back_search_rubbish() {
  for (const raw of ['{not json', '[]', '"text"', '123']) {
   const store = new Map([['bw-add-search', raw]]);
   const app = createApp({store, search: '?back=search', dataset: {backSearch: ''}});
   await settle();
   assert.equal(store.has('bw-add-search'), false);
   assert.equal(app.historyCalls.at(-1).url, '/manage/add');
   assert.equal(app.requests.length, 0);
  }
  const long = 'a'.repeat(140);
  const store = new Map([['bw-add-search', JSON.stringify({
   q: long,
   type: 'spaceship',
   sort: 'weight',
   queued: [
    'bad',
    null,
    {item_id: '7'},
    {item_id: 1.5},
    {item_id: 7, color_id: null, quantity: 1, evil: 'drop-me', extra: 42},
    {item_id: null, from_set: 9, kind: 'box', number: '9-1', color_id: null, quantity: 1, sneaky: true},
   ],
  })]]);
  const app = createApp({
   store,
   search: '?back=search',
   dataset: {backSearch: ''},
   searchItems: [setRow()],
   onReview: body => ({ok: true, json: async () => ({token: 't', batch: 'b', items: [], unresolved: [], seen: body})}),
  });
  await settle();
  assert.equal(app.nodes.search.value.length, 100);
  assert.equal(app.groups.type.find(r => r.checked).value, 'set');
  assert.equal(app.nodes.sort.value, 'number');
  assert.equal(app.nodes.queued.textContent, '2 selected');
  assert.equal(store.has('bw-add-search'), false);
  assert.equal(app.historyCalls.at(-1).url, '/manage/add');
  await app.nodes.review.trigger('click');
  const sent = app.requests.find(r => r.url.endsWith('/review')).body.items;
  assert.deepEqual(sent, [
   {item_id: 7, color_id: null, quantity: 1},
   {item_id: null, from_set: 9, kind: 'box', number: '9-1', color_id: null, quantity: 1},
  ]);

  // Wrong type for q and queued breaks nothing.
  const wrong = createApp({
   store: new Map([['bw-add-search', JSON.stringify({q: 42, type: 99, sort: {}, queued: 'nope'})]]),
   search: '?back=search',
   dataset: {backSearch: ''},
  });
  await settle();
  assert.equal(wrong.nodes.search.value, '');
  assert.equal(wrong.requests.length, 0);
  assert.equal(wrong.historyCalls.at(-1).url, '/manage/add');
 },

 async open_item_fresh() {
  const store = new Map();
  const app = createApp({
   store,
   where: 'owned',
   search: '?item=7&where=owned',
   dataset: {openItem: '7', openWhere: 'owned'},
   onReview: () => ({ok: true, json: async () => ({token: 'tok-fresh', batch: 'batch-1', items: [setRow()], unresolved: []})}),
  });
  await settle();
  const posts = app.requests.filter(r => r.url.endsWith('/review'));
  assert.equal(posts.length, 1);
  assert.deepEqual(posts[0].body, {
   csrf_token: 'csrf',
   type: 'set', mode: 'search', where: 'owned', list_id: 'gifts', map_wanted_ids: true,
   items: [{item_id: 7, color_id: null, quantity: 1}],
  });
  assert.equal('kept' in posts[0].body, false);
  assert.equal(app.nodes['review-panel'].hidden, false);
  assert.equal(app.nodes['review-rows'].children.length, 1);
  assert.equal(app.historyCalls.at(-1).url, '/manage/add');
  assert.equal(JSON.parse(store.get('bw-add-review')).token, 'tok-fresh');

  // Second load restores the review from storage and posts nothing.
  const second = createApp({store, where: 'owned'});
  await settle();
  assert.equal(second.requests.length, 0);
  assert.equal(second.nodes['review-panel'].hidden, false);
  assert.equal(second.nodes['review-rows'].children.length, 1);

  // Non-digit openItem is ignored.
  const bad = createApp({dataset: {openItem: '7a', openWhere: 'owned'}});
  await settle();
  assert.equal(bad.requests.length, 0);

  // No resolved row: the set still waits.
  const emptyFresh = createApp({
   where: 'owned',
   search: '?item=7&where=owned',
   dataset: {openItem: '7', openWhere: 'owned'},
   onReview: () => ({ok: true, json: async () => ({token: 'tok-none', batch: 'b-none', items: [], unresolved: [{number: '7', reason: 'catalogue'}]})}),
  });
  await settle();
  assert.equal(emptyFresh.nodes.message.textContent, NO_RESOLVED);
  assert.equal(emptyFresh.historyCalls.length, 0);
  await emptyFresh.nodes.again.trigger('click');
  assert.equal(emptyFresh.location.href, '/manage/add?item=7&where=owned');
 },

 async open_item_merges_kept() {
  const edited = setRow({item_id: 5, number: '55-1', label: '55-1', name: 'Edited set', quantity: 2, condition: 'new'});
  const store = new Map([['bw-add-review', JSON.stringify({
   batch: 'batch-kept', token: 'tok-old', candidate: null, sent: false, unresolved: [],
   rows: [edited], queued: [], bought: {on: true, lot: 'new', existing: '', name: '', price: '40', date: '2026-12-01', place_id: '', storage_id: ''},
  })]]);
  const incoming = setRow({item_id: 7, number: '123-1', label: '123-1', name: 'Added set', quantity: 1});
  const app = createApp({
   store,
   where: 'owned',
   search: '?item=7&where=owned',
   dataset: {openItem: '7', openWhere: 'owned'},
   onReview: () => ({ok: true, json: async () => ({token: 'tok-merged', batch: 'batch-kept', merged: true, items: [incoming], unresolved: []})}),
  });
  await settle();
  const post = app.requests.find(r => r.url.endsWith('/review'));
  assert.equal(post.body.kept, 'tok-old');
  assert.equal(app.nodes['review-rows'].children.length, 2);
  assert.equal(app.nodes['bought-on'].checked, true);
  assert.equal(app.nodes['bought-price'].value, '40');
  assert.equal(app.historyCalls.at(-1).url, '/manage/add');

  await app.nodes.confirm.trigger('click');
  const confirm = app.requests.find(r => r.url.endsWith('/confirm')).body;
  assert.equal(confirm.token, 'tok-merged');
  assert.deepEqual(confirm.items.map(r => [r.item_id, r.quantity, r.condition]), [[5, 2, 'new'], [7, 1, 'used']]);
  assert.deepEqual(confirm.bought, {lot: null, price: '40', date: '2026-12-01', place_id: null, storage_id: null});

  // No new resolved row: keep edited rows, take new token and unresolved, show message.
  const emptyStore = new Map([['bw-add-review', JSON.stringify({
   batch: 'batch-kept', token: 'tok-old', candidate: null, sent: false, unresolved: [],
   rows: [edited], queued: [],
  })]]);
  const emptyMerge = createApp({
   store: emptyStore,
   where: 'owned',
   search: '?item=7&where=owned',
   dataset: {openItem: '7', openWhere: 'owned'},
   onReview: () => ({ok: true, json: async () => ({token: 'tok-empty', batch: 'batch-kept', merged: true, items: [], unresolved: [{number: '7', reason: 'catalogue'}]})}),
  });
  await settle();
  assert.equal(emptyMerge.nodes['review-rows'].children.length, 1);
  assert.equal(emptyMerge.nodes.unresolved.hidden, false);
  assert.equal(emptyMerge.nodes.message.textContent, NO_RESOLVED);
  assert.equal(JSON.parse(emptyStore.get('bw-add-review')).token, 'tok-empty');
  assert.equal(emptyMerge.historyCalls.length, 0);
  await emptyMerge.nodes.again.trigger('click');
  assert.equal(emptyMerge.location.href, '/manage/add?item=7&where=owned');
 },

 async open_item_duplicate_check() {
  const existing = setRow({item_id: 7, where: 'owned'});
  const sameStore = new Map([['bw-add-review', JSON.stringify({
   batch: 'b-1', token: 'tok-1', candidate: null, sent: false, unresolved: [], rows: [existing], queued: [],
  })]]);
  const same = createApp({
   store: sameStore,
   where: 'owned',
   search: '?item=7&where=owned',
   dataset: {openItem: '7', openWhere: 'owned'},
  });
  await settle();
  assert.equal(same.requests.length, 0);
  assert.equal(same.nodes['review-panel'].hidden, false);
  assert.equal(same.nodes.message.textContent, '');
  assert.equal(same.historyCalls.at(-1).url, '/manage/add');

  const otherStore = new Map([['bw-add-review', JSON.stringify({
   batch: 'b-1', token: 'tok-1', candidate: null, sent: false, unresolved: [], rows: [existing], queued: [],
  })]]);
  const other = createApp({
   store: otherStore,
   where: 'wishlist',
   search: '?item=7&where=wishlist',
   dataset: {openItem: '7', openWhere: 'wishlist'},
  });
  await settle();
  assert.equal(other.requests.length, 0);
  assert.equal(other.nodes['review-panel'].hidden, false);
  assert.equal(other.nodes['review-rows'].children.length, 1);
  assert.equal(other.nodes.message.textContent, ALREADY_OTHER_WHERE);
  assert.equal(other.nodes.message.parentElement, other.nodes['review-panel']);
  assert.equal(other.storageLog.sets.length, 1);
  assert.deepEqual(JSON.parse(otherStore.get('bw-add-review')).rows.map(r => [r.item_id, r.where]), [[7, 'owned']]);
  assert.equal(other.historyCalls.at(-1).url, '/manage/add');
  await other.nodes.again.trigger('click');
  assert.equal(other.location.href, '/manage/add');

  const sentOtherStore = new Map([['bw-add-review', JSON.stringify({
   batch: 'b-sent', token: 'tok-sent', candidate: null, sent: true, unresolved: [], rows: [existing], queued: [],
  })]]);
  const sentOther = createApp({
   store: sentOtherStore,
   where: 'wishlist',
   search: '?item=7&where=wishlist',
   dataset: {openItem: '7', openWhere: 'wishlist'},
  });
  await settle();
  assert.equal(sentOther.requests.length, 0);
  assert.equal(sentOther.nodes['review-panel'].hidden, false);
  assert.equal(sentOther.nodes['review-rows'].children.length, 1);
  assert.equal(sentOther.nodes.message.textContent, SENT_WAITING);
  assert.equal(sentOther.nodes.message.parentElement, sentOther.nodes['review-panel']);
  assert.equal(sentOther.storageLog.sets.length, 1);
  assert.deepEqual(JSON.parse(sentOtherStore.get('bw-add-review')).rows.map(r => [r.item_id, r.where]), [[7, 'owned']]);
  assert.equal(JSON.parse(sentOtherStore.get('bw-add-review')).sent, true);
  assert.equal(sentOther.historyCalls.length, 0);
  await sentOther.nodes.again.trigger('click');
  assert.equal(sentOther.location.href, '/manage/add?item=7&where=wishlist');
 },

 async open_item_sent_and_refused() {
  const keptPayload = JSON.stringify({
   batch: 'b-sent', token: 'tok-sent', candidate: null, sent: true, unresolved: [],
   rows: [setRow({item_id: 5, number: '55-1', label: '55-1', name: 'In flight'})], queued: [],
  });
  const sentStore = new Map([['bw-add-review', keptPayload]]);
  const sent = createApp({
   store: sentStore,
   where: 'owned',
   search: '?item=7&where=owned',
   dataset: {openItem: '7', openWhere: 'owned'},
   onReview: () => ({ok: true, json: async () => ({token: 'tok-after-discard', batch: 'b-new', items: [setRow()], unresolved: []})}),
  });
  await settle();
  assert.equal(sent.requests.length, 0);
  assert.equal(sent.nodes.message.textContent, SENT_WAITING);
  assert.equal(sent.nodes.message.parentElement, sent.nodes['review-panel']);
  assert.equal(sent.historyCalls.length, 0);
  await sent.nodes.again.trigger('click');
  assert.equal(sent.location.href, '/manage/add?item=7&where=owned');

  // Discard puts the waiting set in without kept.
  await sent.nodes['kept-discard'].trigger('click');
  const posts = sent.requests.filter(r => r.url.endsWith('/review'));
  assert.equal(posts.length, 1);
  assert.equal('kept' in posts[0].body, false);
  assert.equal(posts[0].body.items[0].item_id, 7);
  assert.equal(sent.historyCalls.at(-1).url, '/manage/add');

  // Refused POST (400): kept review stays unchanged and message is shown.
  const keptUnsent = JSON.stringify({
   batch: 'b-keep', token: 'tok-keep', candidate: null, sent: false, unresolved: [],
   rows: [setRow({item_id: 5, number: '55-1', label: '55-1', name: 'Kept set'})], queued: [],
   find_instructions: false,
   bought: {on: false, lot: 'new', existing: '', name: '', price: '', date: '', place_id: '', storage_id: ''},
  });
  const refusedStore = new Map([['bw-add-review', keptUnsent]]);
  let beforeRefusal = null;
  const refused = createApp({
   store: refusedStore,
   where: 'owned',
   search: '?item=7&where=owned',
   dataset: {openItem: '7', openWhere: 'owned'},
   onReview: () => {
    beforeRefusal = refusedStore.get('bw-add-review');
    return {ok: false, status: 400, json: async () => ({error: SENT_WAITING})};
   },
  });
  await settle();
  assert.equal(refused.nodes.message.textContent, SENT_WAITING);
  assert.equal(refusedStore.get('bw-add-review'), beforeRefusal);
  assert.equal(refused.historyCalls.length, 0);
 },

 async open_item_blocked_storage() {
  const app = createApp({
   href: '/manage/add?item=7&where=owned',
   where: 'owned',
   search: '?item=7&where=owned',
   dataset: {openItem: '7', openWhere: 'owned'},
   storage: {
    getItem() {throw new Error('blocked');},
    setItem() {throw new Error('blocked');},
    removeItem() {throw new Error('blocked');},
   },
   onReview: () => ({ok: true, json: async () => ({token: 'tok-blocked', batch: 'b-1', items: [setRow()], unresolved: []})}),
  });
  await settle();
  assert.equal(app.nodes['review-panel'].hidden, false);
  assert.equal(app.nodes['review-rows'].children.length, 1);
  assert.equal(app.historyCalls.length, 0);
  assert.equal(app.location.href, '/manage/add?item=7&where=owned');
  await app.nodes.confirm.trigger('click');
  assert.equal(app.requests.filter(r => r.url.endsWith('/confirm')).length, 1);
  assert.equal(app.nodes.jobs.hidden, false);
  assert.equal(app.historyCalls.at(-1).url, '/manage/add');
  assert.equal(app.location.href, '/manage/add');
  await app.nodes.again.trigger('click');
  assert.equal(app.location.href, '/manage/add');
 },
};

(async () => {
 const chosen = process.argv[2];
 const list = chosen ? [chosen] : Object.keys(scenarios);
 for (const name of list) {
  assert.ok(scenarios[name], `Unknown scenario: ${name}`);
  await scenarios[name]();
 }
 console.log(`Add open set runtime: ${list.join(', ')} passed`);
})().catch(error => {console.error(error); process.exitCode = 1;});
