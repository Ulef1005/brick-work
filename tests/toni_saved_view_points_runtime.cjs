/* #2017: the Sets page's saved views: ids in "Save as a new view", the phone view button after a delete, and Clear filters. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const scripts = ['bw-collection', 'bw-views'].map(name =>
 fs.readFileSync(path.join(__dirname, `../static/web/toni/${name}.js`), 'utf8'));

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
  this.text = '';
  this.className = '';
  this.classList = {add() {}, remove() {}, toggle() {}};
 }
 // As in the DOM: the text of the children, and writing it replaces them.
 get textContent() {return this.children.length ? this.children.map(c => c.textContent).join('') : this.text;}
 set textContent(value) {this.replaceChildren(); this.text = String(value);}
 append(...children) {
  children.forEach(c => {
   if (!(c instanceof Element)) return;
   c.remove();
   c.parent = this;
   this.children.push(c);
  });
 }
 replaceChildren(...children) {this.children.forEach(c => {c.parent = null;}); this.children = []; this.append(...children);}
 after(...nodes) {this.inserted = nodes;}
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
 focus() {}
 closest() {return null;}
 contains() {return false;}
 querySelector(selector) {
  if (selector === '.v-n') return this.children.find(c => c.className === 'v-n') || null;
  return null;
 }
 querySelectorAll(selector) {
  return ['button', 'span'].includes(selector) ? this.children.filter(c => c.tagName === selector.toUpperCase()) : [];
 }
 trigger(event = 'click') {
  return Promise.all((this.events[event] || []).map(fn => fn({preventDefault() {}, stopPropagation() {}, target: this})));
 }
}

const make = (tag, props = {}) => Object.assign(new Element(tag), props);
const find = (node, test) => test(node) ? node : node.children.map(c => find(c, test)).find(Boolean);

const select = (key, label, values) => {
 const control = make('select', {dataset: {bcFilter: key}, options: ['', ...values].map(v => ({value: v, textContent: v || 'Any'}))});
 Object.defineProperty(control, 'selectedIndex', {get() {return this.options.findIndex(o => o.value === this.value);}});
 make('label').append(make('span', {textContent: label}), control);
 return control;
};

const createApp = ({view, records = [], filterKey = 'theme', filterValues = ['Space'], pickText, allCount = '2', countElement = false} = {}) => {
 const container = make('div');
 const rows = records.map(record => make('article', {dataset: {record: JSON.stringify(record)}}));
 container.append(...rows);
 container.querySelectorAll = selector => selector === '[data-bc-row]' ? [...rows] : [];
 const control = select(filterKey, 'Filter', filterValues);
 const sort = make('select', {value: 'number'});
 const search = make('input');
 const clear = make('button', {attributes: {'data-bp-clear-filters': ''}, textContent: 'Clear filters', hidden: true});
 const save = make('button', {attributes: {'data-bp-save-view': ''}, textContent: 'Save as a view', hidden: true});
 const chips = make('div');
 chips.append(clear, save);
 chips.querySelector = selector => selector === '[data-bp-clear-filters]' ? clear : selector === '[data-bp-save-view]' ? save : null;
 const anchor = make('div');
 const pick = make('button');
 pick.append(make('span', {textContent: pickText || ''}));
 if (countElement) pick.append(make('span', {className: 'v-n', textContent: '1'}));
 const more = make('button');
 const moreWrap = make('div');
 moreWrap.append(more);
 const single = {
  '[data-bc-rows]': container, '[data-bc-sort]': sort, '[data-bc-search]': search, '[data-bc-chips]': chips,
  '[data-bp-open-view]': view ? make('script', {textContent: JSON.stringify(view)}) : null,
  '[data-bp-views]': anchor, '[data-bp-view-pick]': pick, '[data-bp-view-more]': more,
  '[data-bp-clear-filters]': clear, '[data-bp-save-view]': save,
  '[data-bp-view=""] .v-n': make('span', {textContent: allCount}),
 };
 const list = make('div', {attributes: {'data-bc-main': ''}});
 list.querySelector = selector => single[selector] || null;
 list.querySelectorAll = selector => {
  if (selector === '[data-bc-filter]') return [control, ...chips.children.filter(c => c.dataset.bcFilter !== undefined)];
  if (selector === '[data-bc-gone-filter]') return chips.children.filter(c => c.dataset.bcGoneFilter !== undefined);
  return [];
 };
 const root = make('div', {dataset: {type: 'S', bpSets: 'true', editable: 'true', csrf: 'token'}});
 root.querySelector = selector => selector === '[data-bc-list]' ? list : null;
 root.querySelectorAll = selector => selector === '[data-bc-list]' ? [list] : [];

 const sent = [];
 const store = new Map();
 const sessionStorage = {
  getItem: k => store.has(k) ? store.get(k) : null,
  setItem: (k, v) => {store.set(k, String(v));},
  removeItem: k => {store.delete(k);},
 };
 const location = {pathname: '/collection/sets', search: view ? '?view=' + view.id : '', reload() {}};
 const body = make('body');
 const document = {
  body,
  querySelector: selector => selector === '#bw-collection' ? root : null,
  querySelectorAll: () => [],
  createElement: tag => new Element(tag),
  addEventListener() {},
  activeElement: null,
 };
 const window = {
  BrickFormatting: {nowrapTail: s => s, resultCount: (n, many, one) => n + ' ' + (n === 1 ? one : many)},
  BrickRequest: {send: async (url, payload) => {sent.push({url, payload: JSON.parse(JSON.stringify(payload))}); return {event_id: 1, url: '/done'};}},
  BrickWidths: {}, scrollY: 0, scrollTo() {}, addEventListener() {},
 };
 const context = {window, document, location, sessionStorage, URLSearchParams, requestAnimationFrame: fn => fn()};
 for (const code of scripts) vm.runInNewContext(code, context);

 return {list, control, sort, search, clear, save, anchor, pick, more, moreWrap, body, sent};
};

const saveAsNewView = async app => {
 const button = app.anchor.inserted.map(n => find(n, c => c.dataset.bpViewSaveNew !== undefined)).find(Boolean);
 await button.trigger('click');
 const form = find(app.body, c => c.tagName === 'FORM');
 await form.trigger('submit');
 return app.sent.at(-1);
};

const scenarios = {
 // Two flags share a name: the new view is created with the id the open view holds, until the value is picked again.
 async same_named_flags(input) {
  const {keptId = 'status-flag', otherId = 'tag-flag'} = input;
  const records = [keptId, otherId].map((id, i) => ({id: i + 1, number: String(100 + i), flags: ['Rare'], flag_ids: [id]}));
  const payloads = {};
  for (const key of ['flag', 'flags', 'tag']) {
   const view = {id: 'v1', name: 'Synthetic view', query: '', sort: 'number', direction: 'asc', filters: {[key]: 'Rare'}, flag_ids: {[key]: keptId}};
   const app = createApp({view, records, filterKey: key, filterValues: ['Rare']});
   app.sort.value = 'name';
   await app.sort.trigger('change');
   const request = await saveAsNewView(app);
   assert.equal(request.url, '/collection/views/create');
   assert.deepEqual(request.payload.filters, {[key]: keptId});
   assert.equal(app.control.value, 'Rare');
   payloads[key] = request.payload;

   await app.control.trigger('change');
   assert.deepEqual((await saveAsNewView(app)).payload.filters, {[key]: 'Rare'});
  }
  return payloads;
 },

 async pick_label_after_delete(input) {
  const {before = 'View: Synthetic view · 1', after = 'View: All sets · 2', allCount = '2'} = input;
  for (const countElement of [false, true]) {
   const view = {id: 'v1', name: 'Synthetic view', query: '', sort: 'number', direction: 'asc', filters: {}};
   const app = createApp({view, pickText: before, allCount, countElement});
   await app.more.trigger('click');
   const remove = find(app.moreWrap, c => c.tagName === 'BUTTON' && c.textContent === 'Delete');
   await remove.trigger('click');
   await new Promise(resolve => setImmediate(resolve));
   assert.equal(app.sent.at(-1).url, '/collection/views/delete');
   assert.equal(app.pick.textContent, after);
  }
 },

 async clear_filters_needs_a_filter() {
  const app = createApp();
  assert.equal(app.clear.hidden, true);
  app.sort.value = 'name';
  await app.sort.trigger('change');
  assert.equal(app.clear.hidden, true);
  assert.equal(app.save.hidden, false);
  app.control.value = 'Space';
  await app.control.trigger('change');
  assert.equal(app.clear.hidden, false);
  app.control.value = '';
  await app.control.trigger('change');
  assert.equal(app.clear.hidden, true);
  app.search.value = 'castle';
  await app.search.trigger('input');
  assert.equal(app.clear.hidden, false);
 },
};

const run = async () => {
 const chosen = process.argv[2];
 const input = JSON.parse(process.argv[3] || '{}');
 const names = chosen ? [chosen] : Object.keys(scenarios);
 for (const name of names) {
  assert.ok(scenarios[name], `Unknown scenario: ${name}`);
  const result = await scenarios[name](input);
  if (chosen && result) console.log(JSON.stringify(result));
 }
};

run().catch(error => {
 console.error(error);
 process.exitCode = 1;
});
