/* #2017: the Sets page's state with a saved view open: filters without a control, source chips, and the state kept for the same view. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const scripts = ['bw-collection', 'bw-views'].map(name =>
 fs.readFileSync(path.join(__dirname, `../static/web/toni/${name}.js`), 'utf8'));
const KEY = 'bw-collection-list:/collection/sets?view=v1:0';

class Element {
 constructor(tag = 'div') {
  this.tagName = tag.toUpperCase();
  this.children = [];
  this.events = {};
  this.style = {};
  this.dataset = {};
  this.attributes = {};
  this.value = '';
  this.hidden = false;
  this.textContent = '';
  this.className = '';
 }
 append(...children) {
  children.forEach(c => {
   if (!(c instanceof Element)) return;
   c.remove();
   c.parent = this;
   this.children.push(c);
  });
 }
 replaceChildren(...children) {this.children.forEach(c => {c.parent = null;}); this.children = []; this.append(...children);}
 after() {}
 remove() {
  if (this.parent) this.parent.children = this.parent.children.filter(c => c !== this);
  this.parent = null;
 }
 get parentElement() {return this.parent || null;}
 get firstChild() {return this.children[0] || null;}
 setAttribute(k, v) {this.attributes[k] = String(v);}
 getAttribute(k) {return this.attributes[k];}
 removeAttribute(k) {delete this.attributes[k];}
 hasAttribute(k) {return k in this.attributes;}
 addEventListener(k, fn) {(this.events[k] ||= []).push(fn);}
 closest() {return null;}
 querySelector() {return null;}
 querySelectorAll(selector) {return selector === 'button' ? this.children.filter(c => c.tagName === 'BUTTON') : [];}
 trigger(event = 'click') {(this.events[event] || []).forEach(fn => fn({preventDefault() {}, target: this}));}
}

const make = (tag, props = {}) => Object.assign(new Element(tag), props);

const select = (key, label, values) => {
 const control = make('select', {dataset: {bcFilter: key}, options: ['', ...values].map(v => ({value: v, textContent: v || 'Any'}))});
 Object.defineProperty(control, 'selectedIndex', {get() {return this.options.findIndex(o => o.value === this.value);}});
 make('label').append(make('span', {textContent: label}), control);
 return control;
};

// Ten Space sets and four Castle sets, so the Space view has five pages of two.
const RECORDS = Array.from({length: 14}, (_, i) => ({
 id: i + 1, number: String(100 + i), name: 'Set ' + (100 + i), theme: i < 10 ? 'Space' : 'Castle', via: [i % 2 ? 'manual' : 'sync'],
}));

const createApp = ({view, saved, source = false, defaultGroup = '', records = RECORDS, arrival = 'reload'} = {}) => {
 const store = new Map(saved ? [[KEY, JSON.stringify(saved)]] : []);
 const container = make('div', {dataset: {}});
 const rows = records.map(record => make('article', {dataset: {record: JSON.stringify(record)}}));
 container.append(...rows);
 container.querySelectorAll = selector => selector === '[data-bc-row]' ? [...rows] : [];
 const theme = select('theme', 'Theme', ['Space', 'Castle']);
 const via = make('input', {type: 'hidden', dataset: {bcFilter: 'via'}});
 const buttons = source ? [make('button', {dataset: {bcSrc: 'via:manual'}, textContent: ' Added by hand '})] : [];
 const controls = source ? [theme, via] : [theme];
 const sort = make('select', {value: 'number'});
 const group = make('select', {options: [{value: ''}, {value: 'theme'}]});
 const chips = make('div');
 const island = view ? make('script', {textContent: JSON.stringify(view)}) : null;
 const list = make('div', {dataset: {bcPageSize: '2', bcDefaultGroup: defaultGroup}, attributes: {'data-bc-main': ''}});
 const single = {'[data-bc-rows]': container, '[data-bc-sort]': sort, '[data-bc-group]': group, '[data-bc-chips]': chips, '[data-bp-open-view]': island};
 list.querySelector = selector => single[selector] || null;
 list.querySelectorAll = selector => {
  if (selector === '[data-bc-filter]') return [...controls, ...chips.children.filter(c => c.dataset.bcFilter !== undefined)];
  if (selector === '[data-bc-src]') return buttons;
  if (selector === '[data-bc-gone-filter]') return chips.children.filter(c => c.dataset.bcGoneFilter !== undefined);
  return [];
 };
 const root = make('div', {dataset: {type: 'S'}});
 root.querySelectorAll = selector => selector === '[data-bc-list]' ? [list] : [];

 const scrolls = [], windowEvents = {};
 const sessionStorage = {
  getItem: k => store.has(k) ? store.get(k) : null,
  setItem: (k, v) => {store.set(k, String(v));},
  removeItem: k => {store.delete(k);},
 };
 const location = {pathname: '/collection/sets', search: '?view=v1'};
 const document = {
  querySelector: selector => selector === '#bw-collection' ? root : null,
  querySelectorAll: () => [],
  createElement: tag => new Element(tag),
  addEventListener() {},
  activeElement: null,
 };
 const window = {
  BrickFormatting: {nowrapTail: s => s, resultCount: (n, many, one) => n + ' ' + (n === 1 ? one : many)},
  BrickRequest: {}, BrickWidths: {}, scrollY: 0,
  performance: {getEntriesByType: () => [{type: arrival}]},
  scrollTo: (x, y) => scrolls.push(y),
  addEventListener(name, fn) {(windowEvents[name] ||= []).push(fn);},
 };
 const context = {window, document, location, sessionStorage, URLSearchParams, requestAnimationFrame: fn => fn()};
 for (const code of scripts) vm.runInNewContext(code, context);

 return {
  list, chips, controls, group, scrolls, window,
  state: () => JSON.parse(store.get(KEY)),
  shown: () => rows.filter(r => r.parent === container && !r.hidden).map(r => JSON.parse(r.dataset.record).number),
  chipLabels: () => chips.children.map(c => c.textContent),
  views: () => window.BrickViews,
  emit: name => (windowEvents[name] || []).forEach(fn => fn({})),
 };
};

const view = (filters = {}) => ({id: 'v1', name: 'Synthetic view', query: '', sort: 'number', direction: 'asc', filters});

const scenarios = {
 // A stored filter with no control on the page is applied and named; only what the server marks gone is "(deleted)".
 filter_without_control() {
  const records = RECORDS.map((r, i) => ({...r, subtheme: i < 3 ? 'Moon' : '', list: i === 4 ? ['L1'] : []}));
  for (const [key, value, label, shown] of [
   ['via', 'manual', 'Added via: manual ×', ['101', '103']],
   ['list', 'L1', 'Last synced from: L1 ×', ['104']],
   ['subtheme', 'Moon', 'Subtheme: Moon ×', ['100', '101']],
  ]) {
   const stored = view({[key]: value});
   const app = createApp({view: stored, records});
   assert.equal(app.state().filters[key], value);
   assert.deepEqual(app.chipLabels(), [label]);
   assert.deepEqual(app.shown(), shown);
   const read = app.views().readState(app.list);
   assert.equal(read.filters[key], value);
   assert.equal(app.views().statesEqual(read, stored), true);
   app.chips.children[0].trigger('click');
   assert.equal(app.state().filters[key] || '', '');
   assert.deepEqual(app.chipLabels(), []);

   const gone = createApp({view: {...stored, gone: {[key]: true}}, records});
   assert.deepEqual(gone.chipLabels(), [label.replace(' ×', ' (deleted) ×')]);
   assert.deepEqual(gone.shown(), []);
  }
 },

 // F8: an active source filter has a chip, and the save sheet's summary names it.
 source_chips() {
  const app = createApp({view: view({via: 'manual'}), source: true});
  assert.deepEqual(app.chipLabels(), ['Added via: Added by hand ×']);
  const summary = app.views().summaryText(app.list, app.views().readState(app.list));
  assert.match(summary, /Added via: Added by hand/);
  app.chips.children[0].trigger('click');
  assert.equal(app.controls[1].value, '');
  assert.deepEqual(app.chipLabels(), []);
 },

 // F3: the same view keeps page, scroll and unsaved changes.
 same_view_restores() {
  const saved = {query: '', sort: 'number', direction: 'asc', group: '', filters: {theme: 'Space'}, limit: 60, page: 4, scroll: 300, openViewId: 'v1'};
  const app = createApp({view: view({theme: 'Castle'}), saved});
  assert.equal(app.controls[0].value, 'Space');
  assert.deepEqual(app.shown(), ['106', '107']);
  assert.deepEqual(app.scrolls, [300]);
  assert.equal(app.state().page, 4);
  assert.equal(app.state().openViewId, 'v1');
  app.window.scrollY = 120;
  app.emit('pagehide');
  assert.equal(app.state().scroll, 120);
  assert.equal(app.state().openViewId, 'v1');
 },

 // A gone filter the viewer removed does not come back with the restored state.
 removed_gone_filter_stays_removed() {
  const saved = {filters: {theme: 'Space'}, openViewId: 'v1'};
  const app = createApp({view: view({subtheme: 'X'}), saved});
  assert.equal(app.state().filters.subtheme, undefined);
  assert.deepEqual(app.shown(), ['100', '101']);
 },

 other_view_uses_its_own_state() {
  for (const openViewId of ['v2', undefined]) {
   const saved = {filters: {theme: 'Space'}, page: 4, scroll: 300, openViewId};
   const app = createApp({view: view({theme: 'Castle'}), saved});
   assert.equal(app.controls[0].value, 'Castle');
   assert.deepEqual(app.shown(), ['110', '111']);
   assert.deepEqual(app.scrolls, []);
   assert.equal(app.state().page, 1);
  }
 },

 grouping_none_stays_none() {
  for (const openViewId of ['v1', 'v2']) {
   const app = createApp({view: view(), saved: {group: '', filters: {}, openViewId}, defaultGroup: 'theme'});
   assert.equal(app.group.value, '');
   assert.equal(app.state().group, '');
  }
  assert.equal(createApp({view: view(), defaultGroup: 'theme'}).group.value, 'theme');
 },
};

const chosen = process.argv[2];
const list = chosen ? [chosen] : Object.keys(scenarios);
for (const name of list) {
 assert.ok(scenarios[name], `Unknown scenario: ${name}`);
 scenarios[name]();
}
console.log(`Saved view state runtime: ${list.join(', ')} passed`);
