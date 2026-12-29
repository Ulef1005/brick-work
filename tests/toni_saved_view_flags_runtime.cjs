/* #2017: tag and flag filters match by stored id on the Sets page, keep name chips, and match Export these. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const scripts = ['bw-collection', 'bw-views'].map(name =>
 fs.readFileSync(path.join(__dirname, `../static/web/toni/${name}.js`), 'utf8'));

const camel = attr => attr.replace(/^data-/, '').replace(/-([a-z])/g, (_, c) => c.toUpperCase());

function matchesSimple(el, part) {
 if (!(el instanceof Element)) return false;
 let rest = part.trim();
 if (!rest) return false;
 const attrs = [];
 rest = rest.replace(/\[([^\]]+)\]/g, (_, inner) => {
  const m = inner.match(/^([^=]+)(?:=(?:"([^"]*)"|'([^']*)'|(.*)))?$/);
  if (m) {
   const hasVal = m[2] !== undefined || m[3] !== undefined || m[4] !== undefined;
   attrs.push({name: m[1].trim(), hasVal, val: m[2] ?? m[3] ?? m[4] ?? ''});
  }
  return '';
 });
 const idMatch = rest.match(/#([a-zA-Z0-9_-]+)/);
 if (idMatch) {
  if (el.id !== idMatch[1]) return false;
  rest = rest.replace(idMatch[0], '');
 }
 const classes = [];
 rest = rest.replace(/\.([a-zA-Z0-9_-]+)/g, (_, cls) => {
  classes.push(cls);
  return '';
 });
 const tag = rest.trim();
 if (tag && el.tagName !== tag.toUpperCase()) return false;
 const elClasses = (el.className || '').split(/\s+/).filter(Boolean);
 for (const cls of classes) {
  if (!elClasses.includes(cls)) return false;
 }
 for (const {name, hasVal, val} of attrs) {
  const hasAttr = name in el.attributes || (name.startsWith('data-') && camel(name) in el.dataset);
  if (!hasAttr) return false;
  if (hasVal) {
   const actual = name in el.attributes ? el.attributes[name] : String(el.dataset[camel(name)]);
   if (actual !== val) return false;
  }
 }
 return true;
}

function matches(el, selector) {
 return selector.split(',').some(group => {
  const parts = group.trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return false;
  if (!matchesSimple(el, parts[parts.length - 1])) return false;
  let cur = el.parent;
  for (let i = parts.length - 2; i >= 0; i--) {
   while (cur && !matchesSimple(cur, parts[i])) cur = cur.parent;
   if (!cur) return false;
   cur = cur.parent;
  }
  return true;
 });
}

class Element {
 constructor(tag = 'div') {
  this.tagName = tag.toUpperCase();
  this.id = '';
  this.children = [];
  this.events = {};
  this.style = {};
  this.dataset = {};
  this.attributes = {};
  this.value = '';
  this.hidden = false;
  this.disabled = false;
  this.textContent = '';
  this.className = '';
  this.parent = null;
 }
 get classList() {
  if (!this._classList) {
   const self = this;
   const set = () => new Set((self.className || '').split(/\s+/).filter(Boolean));
   const write = s => {self.className = [...s].join(' ');};
   this._classList = {
    add(...ns) {const s = set(); ns.forEach(n => {if (n) s.add(n);}); write(s);},
    remove(...ns) {const s = set(); ns.forEach(n => s.delete(n)); write(s);},
    contains(n) {return set().has(n);},
    toggle(n, force) {
     const s = set();
     const on = force === undefined ? !s.has(n) : !!force;
     if (on) s.add(n); else s.delete(n);
     write(s);
     return on;
    },
   };
  }
  return this._classList;
 }
 get childNodes() {return this.children;}
 get parentElement() {return this.parent || null;}
 get firstChild() {return this.children[0] || null;}
 append(...children) {
  children.forEach(c => {
   if (!(c instanceof Element)) return;
   c.remove();
   c.parent = this;
   this.children.push(c);
  });
 }
 prepend(...children) {
  const items = children.filter(c => c instanceof Element);
  items.forEach(c => {c.remove(); c.parent = this;});
  this.children.unshift(...items);
 }
 replaceChildren(...children) {
  this.children.forEach(c => {if (c instanceof Element) c.parent = null;});
  this.children = [];
  this.append(...children);
 }
 after(...nodes) {
  if (!this.parent) return;
  const parent = this.parent;
  const items = nodes.filter(n => n instanceof Element);
  items.forEach(n => n.remove());
  const idx = parent.children.indexOf(this);
  if (idx < 0) return;
  items.forEach(n => {n.parent = parent;});
  parent.children.splice(idx + 1, 0, ...items);
 }
 remove() {
  if (this.parent) this.parent.children = this.parent.children.filter(c => c !== this);
  this.parent = null;
 }
 setAttribute(k, v) {this.attributes[k] = String(v);}
 getAttribute(k) {
  if (k in this.attributes) return this.attributes[k];
  if (k.startsWith('data-') && camel(k) in this.dataset) return String(this.dataset[camel(k)]);
  return null;
 }
 removeAttribute(k) {delete this.attributes[k];}
 hasAttribute(k) {return k in this.attributes || (k.startsWith('data-') && camel(k) in this.dataset);}
 addEventListener(k, fn) {(this.events[k] ||= []).push(fn);}
 closest(selector) {
  let cur = this;
  while (cur) {
   if (matches(cur, selector)) return cur;
   cur = cur.parent;
  }
  return null;
 }
 contains(target) {return walk(this).includes(target);}
 focus() {}
 select() {}
 querySelectorAll(selector) {
  const out = [];
  const visit = node => {
   for (const child of node.children) {
    if (matches(child, selector)) out.push(child);
    visit(child);
   }
  };
  visit(this);
  return out;
 }
 querySelector(selector) {return this.querySelectorAll(selector)[0] || null;}
 async trigger(event = 'click', payload = {}) {
  const args = {preventDefault() {}, stopPropagation() {}, target: this, ...payload};
  for (const fn of this.events[event] || []) await fn(args);
  await settle();
 }
}

const flush = () => new Promise(resolve => setImmediate(resolve));
const settle = async () => {for (let i = 0; i < 6; i++) await flush();};
const walk = node => node instanceof Element ? [node, ...node.children.flatMap(walk)] : [];
const make = (tag, props = {}) => Object.assign(new Element(tag), props);

const select = (key, label, values) => {
 const options = [{value: '', textContent: 'Any'}].concat(
  values.map(v => typeof v === 'string' ? {value: v, textContent: v} : v),
 );
 const control = make('select', {dataset: {bcFilter: key}, options});
 Object.defineProperty(control, 'selectedIndex', {get() {return this.options.findIndex(o => o.value === this.value);}});
 const wrap = make('label');
 wrap.append(make('span', {textContent: label}), control);
 return {wrap, control};
};

const createApp = ({
 search = '?view=v1',
 openView = null,
 views = [],
 records = [],
 copyFlags = {},
 tagOptions = ['Rare'],
 flagsOptions = ['Rare'],
 hasOptions = ['Box present', 'Instructions present'],
 conditionOptions = [{value: 'new', textContent: 'New'}, {value: 'used', textContent: 'Used'}],
 savedEntries = {},
} = {}) => {
 const store = new Map(Object.entries(savedEntries).map(([k, v]) => [k, JSON.stringify(v)]));
 const body = make('body');
 const root = make('div', {id: 'bw-collection', dataset: {type: 'S', bpSets: 'true', editable: 'true', csrf: 'csrf'}});
 const list = make('div', {dataset: {bcList: '', bcMain: ''}});

 const container = make('div', {dataset: {bcRows: ''}});
 const rows = records.map(record => make('article', {dataset: {bcRow: '', record: JSON.stringify(record)}}));
 container.append(...rows);

 const tag = select('tag', 'Tag', tagOptions);
 const flags = select('flags', 'Flags', flagsOptions);
 const has = select('has', 'Has', hasOptions);
 const condition = select('condition', 'Condition', conditionOptions);

 const searchInput = make('input', {dataset: {bcSearch: ''}});
 const sort = make('select', {
  dataset: {bcSort: ''},
  value: 'number',
  options: [{value: 'number', textContent: 'Number'}],
 });
 Object.defineProperty(sort, 'selectedIndex', {get() {return this.options.findIndex(o => o.value === this.value);}});
 const direction = make('select', {dataset: {bcDirection: ''}, value: 'asc'});
 const exportThese = make('a', {
  dataset: {bcExportThese: '', bcExportBase: '/export?table=set&from=S'},
  attributes: {href: '/export?table=set&from=S'},
 });

 const saveBtn = make('button', {dataset: {bpSaveView: ''}, textContent: 'Save as a view'});
 const clearFiltersBtn = make('button', {dataset: {bpClearFilters: ''}, textContent: 'Clear filters'});
 const chips = make('div', {dataset: {bcChips: ''}});
 chips.append(clearFiltersBtn, saveBtn);

 const viewsBar = make('div', {dataset: {bpViews: ''}});
 const viewEmpty = make('p', {dataset: {bpViewEmpty: ''}, hidden: true, textContent: 'No sets match this view.'});
 const viewsData = make('script', {dataset: {bpViewsData: ''}, textContent: JSON.stringify(views)});
 const openViewData = openView ? make('script', {dataset: {bpOpenView: ''}, textContent: JSON.stringify(openView)}) : null;
 const copyFlagsData = make('script', {dataset: {bpCopyFlags: ''}, textContent: JSON.stringify(copyFlags)});

 list.append(
  viewsData,
  ...(openViewData ? [openViewData] : []),
  copyFlagsData,
  viewsBar,
  exportThese,
  viewEmpty,
  chips,
  tag.wrap,
  flags.wrap,
  has.wrap,
  condition.wrap,
  searchInput,
  sort,
  direction,
  container,
 );
 root.append(list);
 body.append(root);

 const location = {
  pathname: '/collection/sets',
  search,
  href: '/collection/sets' + search,
  reload() {},
 };
 const sessionStorage = {
  getItem: k => store.has(k) ? store.get(k) : null,
  setItem: (k, v) => {store.set(k, String(v));},
  removeItem: k => {store.delete(k);},
 };
 const document = {
  body,
  querySelector: s => body.querySelector(s),
  querySelectorAll: s => body.querySelectorAll(s),
  createElement: tagName => new Element(tagName),
  addEventListener() {},
  activeElement: null,
 };
 const window = {
  BrickFormatting: {nowrapTail: s => s, resultCount: (n, many, one) => n + ' ' + (n === 1 ? one : many)},
  BrickRequest: {},
  BrickWidths: {},
  scrollY: 0,
  scrollTo() {},
  addEventListener() {},
 };
 const context = {window, document, location, sessionStorage, URLSearchParams, requestAnimationFrame: fn => fn()};
 for (const code of scripts) vm.runInNewContext(code, context);

 return {
  list, chips, viewEmpty, exportThese,
  tag: tag.control, flags: flags.control, has: has.control, condition: condition.control,
  shown: () => container.querySelectorAll('[data-bc-row]').filter(r => !r.hidden).map(r => JSON.parse(r.dataset.record).number),
  filterChips: () => chips.querySelectorAll('button').filter(b => !b.hasAttribute('data-bp-save-view') && !b.hasAttribute('data-bp-clear-filters')),
  exportParams: () => new URLSearchParams((exportThese.getAttribute('href') || '').split('?')[1] || ''),
 };
};

const scenarios = {
 async same_named_flag_does_not_match_open_tag_view() {
  const app = createApp({
   openView: {
    id: 'v1',
    name: 'Rare tag',
    query: '',
    sort: 'number',
    direction: 'asc',
    filters: {tag: 'Rare'},
    stored_filters: {tag: 'f-tag'},
    flag_ids: {tag: 'f-tag'},
    gone: {tag: false},
    gone_names: {},
   },
   views: [{id: 'v1', name: 'Rare tag', count: 1}],
   records: [
    {id: 1, number: '1000-1', name: 'Tagged set', ids: ['c-tag'], flags: ['Rare', 'Box present']},
    {id: 2, number: '2070-1', name: 'Status set', ids: ['c-status'], flags: ['Rare']},
   ],
   copyFlags: {'c-tag': ['f-tag'], 'c-status': ['f-status']},
  });

  // Only the copy carrying the stored tag id matches; the same-named status flag does not.
  assert.deepEqual(app.shown(), ['1000-1']);
  assert.equal(app.viewEmpty.hidden, true);
  // Chip keeps the human-readable name and the view is not marked Changed.
  assert.deepEqual(app.filterChips().map(b => b.textContent), ['Tag: Rare ×']);
  assert.equal(app.list.querySelector('[data-bp-view-changed]'), null);
  // Export these carries the stored flag id, not the name.
  const ep = app.exportParams();
  assert.equal(ep.get('f_flag'), 'f-tag');
  assert.equal(ep.has('f_tag'), false);

  // Removing the chip clears both the filter and the stored id override.
  await app.filterChips()[0].trigger('click');
  assert.deepEqual(app.shown(), ['1000-1', '2070-1']);
  assert.equal(app.exportParams().has('f_flag'), false);
 },

 async multi_copy_and_two_same_named_flags_match_by_id() {
  // Split copies: c1 is new + f-tag, c2 is used + f-status (both named "Rare").
  const split = createApp({
   openView: {
    id: 'v1',
    name: 'Used rare tag',
    query: '',
    sort: 'number',
    direction: 'asc',
    filters: {condition: 'used', tag: 'Rare'},
    stored_filters: {condition: 'used', tag: 'f-tag'},
    flag_ids: {tag: 'f-tag'},
    gone: {condition: false, tag: false},
    gone_names: {},
   },
   views: [{id: 'v1', name: 'Used rare tag', count: 0}],
   records: [
    {
     id: 1,
     number: '2070-1',
     name: 'Split set',
     ids: ['c-1', 'c-2'],
     condition: ['new', 'used'],
     flags: ['Rare'],
     copies: [
      {condition: 'new', flags: ['Rare']},
      {condition: 'used', flags: ['Rare']},
     ],
    },
   ],
   copyFlags: {'c-1': ['f-tag'], 'c-2': ['f-status']},
  });
  assert.deepEqual(split.shown(), []);
  assert.equal(split.viewEmpty.hidden, false);

  // Two same-named flag filters require one copy to carry both ids.
  const both = createApp({
   openView: {
    id: 'v2',
    name: 'Both rare',
    query: '',
    sort: 'number',
    direction: 'asc',
    filters: {tag: 'Rare', flags: 'Rare'},
    stored_filters: {tag: 'f-tag', flags: 'f-status'},
    flag_ids: {tag: 'f-tag', flags: 'f-status'},
    gone: {tag: false, flags: false},
    gone_names: {},
   },
   views: [{id: 'v2', name: 'Both rare', count: 1}],
   records: [
    {id: 1, number: '1000-1', name: 'Tag only', ids: ['c-a'], flags: ['Rare']},
    {id: 2, number: '1000-2', name: 'Status only', ids: ['c-b'], flags: ['Rare']},
    {
     id: 3,
     number: '2070-1',
     name: 'Split copies',
     ids: ['c-c', 'c-d'],
     flags: ['Rare'],
     copies: [{flags: ['Rare']}, {flags: ['Rare']}],
    },
    {id: 4, number: '3000-1', name: 'Both on one copy', ids: ['c-e'], flags: ['Rare']},
   ],
   copyFlags: {
    'c-a': ['f-tag'],
    'c-b': ['f-status'],
    'c-c': ['f-tag'],
    'c-d': ['f-status'],
    'c-e': ['f-tag', 'f-status'],
   },
  });
  assert.deepEqual(both.shown(), ['3000-1']);
  assert.deepEqual(both.exportParams().getAll('f_flag'), ['f-tag', 'f-status']);
  assert.equal(both.exportParams().has('f_tag'), false);
  assert.equal(both.exportParams().has('f_flags'), false);
 },

 async deleted_tag_stays_empty_even_with_same_named_new_tag() {
  const app = createApp({
   openView: {
    id: 'v1',
    name: 'Old rare',
    query: '',
    sort: 'number',
    direction: 'asc',
    filters: {tag: 'Rare'},
    stored_filters: {tag: 'f-old'},
    flag_ids: {tag: 'f-old'},
    gone: {tag: true},
    gone_names: {tag: 'Rare'},
   },
   views: [{id: 'v1', name: 'Old rare', count: 0}],
   records: [
    {id: 1, number: '2070-1', name: 'New tag set', ids: ['c-new'], flags: ['Rare']},
   ],
   copyFlags: {'c-new': ['f-new']},
   tagOptions: ['Rare'],
  });

  assert.deepEqual(app.shown(), []);
  assert.equal(app.viewEmpty.hidden, false);
  const chip = app.filterChips();
  assert.equal(chip.length, 1);
  assert.equal(chip[0].textContent, 'Tag: Rare (deleted) ×');
  assert.equal(chip[0].dataset.bcGoneFilter, 'tag');
  assert.equal(app.list.querySelector('[data-bp-view-changed]'), null);
  const ep = app.exportParams();
  assert.equal(ep.get('f_flag'), 'f-old');
  assert.equal(ep.has('f_tag'), false);
 },

 async has_and_manual_tag_name_filters_still_match() {
  const app = createApp({
   search: '',
   openView: null,
   records: [
    {id: 1, number: '1000-1', name: 'Boxed set', ids: ['c-1'], flags: ['Rare', 'Box present']},
    {id: 2, number: '2070-1', name: 'Unboxed set', ids: ['c-2'], flags: ['Rare']},
   ],
   copyFlags: {'c-1': ['f-tag'], 'c-2': ['f-status']},
  });

  app.has.value = 'Box present';
  await app.has.trigger('change');
  assert.deepEqual(app.shown(), ['1000-1']);
  assert.equal(app.exportParams().get('f_has'), 'Box present');

  app.has.value = '';
  await app.has.trigger('change');
  app.tag.value = 'Rare';
  await app.tag.trigger('change');
  assert.deepEqual(app.shown(), ['1000-1', '2070-1']);
  assert.equal(app.exportParams().get('f_tag'), 'Rare');
 },

 async flag_chip_uses_flag_names_when_no_copy_carries_flag() {
  const app = createApp({
   openView: {
    id: 'v1',
    name: 'Unused flag',
    query: '',
    sort: 'number',
    direction: 'asc',
    filters: {flag: 'f-unused'},
    stored_filters: {flag: 'f-unused'},
    flag_ids: {flag: 'f-unused'},
    flag_names: {flag: 'Unworn'},
    gone: {flag: false},
    gone_names: {},
   },
   views: [{id: 'v1', name: 'Unused flag', count: 0}],
   records: [
    {id: 1, number: '1000-1', name: 'Other set', ids: ['c-1'], flags: ['Other']},
   ],
   copyFlags: {'c-1': ['f-other']},
  });

  assert.deepEqual(app.shown(), []);
  assert.equal(app.viewEmpty.hidden, false);
  assert.deepEqual(app.filterChips().map(b => b.textContent), ['Flag: Unworn ×']);
  assert.equal(app.exportParams().get('f_flag'), 'f-unused');
 },

 async flag_chip_uses_flag_names_when_two_flags_share_all_copies() {
  // flags are ordered alphabetically while flag_ids are reversed, so guessing from copies swaps both names.
  for (const [id, name] of [['f-a', 'Alpha'], ['f-b', 'Beta']]) {
   const app = createApp({
    openView: {
     id: 'v-' + id,
     name: name + ' view',
     query: '',
     sort: 'number',
     direction: 'asc',
     filters: {flag: id},
     stored_filters: {flag: id},
     flag_ids: {flag: id},
     flag_names: {flag: name},
     gone: {flag: false},
     gone_names: {},
    },
    views: [{id: 'v-' + id, name: name + ' view', count: 2}],
    records: [
     {id: 1, number: '1000-1', name: 'Set A', ids: ['c-1'], flags: ['Alpha', 'Beta']},
     {id: 2, number: '2070-1', name: 'Set B', ids: ['c-2'], flags: ['Alpha', 'Beta']},
    ],
    copyFlags: {'c-1': ['f-b', 'f-a'], 'c-2': ['f-b', 'f-a']},
   });

   assert.deepEqual(app.shown(), ['1000-1', '2070-1']);
   assert.deepEqual(app.filterChips().map(b => b.textContent), [`Flag: ${name} ×`]);
  }
 },
};

(async () => {
 const chosen = process.argv[2];
 const list = chosen ? [chosen] : Object.keys(scenarios);
 for (const name of list) {
  assert.ok(scenarios[name], `Unknown scenario: ${name}`);
  await scenarios[name]();
 }
 console.log(`Saved view flags runtime: ${list.join(', ')} passed`);
})().catch(error => {console.error(error); process.exitCode = 1;});
