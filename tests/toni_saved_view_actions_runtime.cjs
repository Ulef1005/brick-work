/* #2017: saved view actions on the Sets page: delete reset + Undo, All sets clearing state, and Save as a new view dropping gone filters. */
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
const textOf = node => walk(node).map(n => n.textContent || '').join(' ');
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

const RECORDS = [
 {id: 1, number: '101', name: 'Space Ship', theme: 'Space', status: ['complete'], storage: ['st-1'], tags: ['t-new']},
 {id: 2, number: '102', name: 'Castle Gate', theme: 'Castle', status: ['incomplete'], storage: ['st-1'], tags: []},
];

const createApp = ({
 search = '?view=v1',
 openView = null,
 views = [],
 savedEntries = {},
 defaultGroup = '',
 themeOptions = ['Space', 'Castle', 'Mars'],
 tagOptions = [],
 storageOptions = [{value: 'st-1', textContent: 'Main shelf'}],
 fetchHandler = null,
} = {}) => {
 const store = new Map(Object.entries(savedEntries).map(([k, v]) => [k, JSON.stringify(v)]));
 const body = make('body');
 const root = make('div', {id: 'bw-collection', dataset: {type: 'S', bpSets: 'true', editable: 'true', csrf: 'csrf'}});
 const list = make('div', {dataset: {bcList: '', bcMain: '', bcDefaultGroup: defaultGroup}});

 const container = make('div', {dataset: {bcRows: ''}});
 const rows = RECORDS.map(record => make('article', {dataset: {bcRow: '', record: JSON.stringify(record)}}));
 container.append(...rows);

 const theme = select('theme', 'Theme', themeOptions);
 const status = select('status', 'Status', [{value: 'complete', textContent: 'Complete'}, {value: 'incomplete', textContent: 'Incomplete'}]);
 const storage = select('storage', 'Storage', storageOptions);
 const tag = select('tag', 'Tag', tagOptions);

 const searchInput = make('input', {dataset: {bcSearch: ''}});
 const sort = make('select', {
  dataset: {bcSort: ''},
  value: 'number',
  options: [{value: 'number', textContent: 'Number'}, {value: 'year', textContent: 'Year'}],
 });
 Object.defineProperty(sort, 'selectedIndex', {get() {return this.options.findIndex(o => o.value === this.value);}});
 const direction = make('select', {dataset: {bcDirection: ''}, value: 'asc'});
 const group = make('select', {dataset: {bcGroup: ''}, value: '', options: [{value: ''}, {value: 'theme'}]});

 const saveBtn = make('button', {dataset: {bpSaveView: ''}, textContent: 'Save as a view'});
 const clearFiltersBtn = make('button', {dataset: {bpClearFilters: ''}, textContent: 'Clear filters'});
 const chips = make('div', {dataset: {bcChips: ''}});
 chips.append(clearFiltersBtn, saveBtn);

 const viewsBar = make('div', {dataset: {bpViews: ''}});
 const allBtn = make('button', {dataset: {bpView: ''}});
 allBtn.append(make('span', {textContent: 'All sets'}), make('span', {className: 'v-n', textContent: '14'}));
 viewsBar.append(allBtn);

 views.forEach(v => {
  const isOpen = openView && openView.id === v.id;
  const btn = make('button', {
   className: isOpen ? 'on' : '',
   dataset: {bpView: v.id},
   attributes: {'aria-pressed': String(!!isOpen)},
  });
  btn.append(make('span', {textContent: v.name}), make('span', {className: 'v-n', textContent: String(v.count)}));
  viewsBar.append(btn);
 });

 const moreWrap = make('div');
 const moreBtn = make('button', {dataset: {bpViewMore: ''}, attributes: {'aria-expanded': 'false'}, textContent: 'More'});
 moreWrap.append(moreBtn);
 viewsBar.append(moreWrap);

 const pickBtn = make('button', {
  dataset: {bpViewPick: ''},
  attributes: {'aria-expanded': 'false', 'aria-label': 'View: ' + (openView ? openView.name : 'All sets')},
 });
 pickBtn.append(
  make('span', {textContent: openView ? openView.name : 'All sets'}),
  make('span', {className: 'v-n', textContent: openView ? String(views.find(v => v.id === openView.id)?.count ?? '0') : '14'}),
 );
 viewsBar.append(pickBtn);

 const viewEmpty = make('p', {dataset: {bpViewEmpty: ''}, hidden: true, textContent: 'No sets match this view.'});
 const viewsData = make('script', {dataset: {bpViewsData: ''}, textContent: JSON.stringify(views)});
 const openViewData = openView ? make('script', {dataset: {bpOpenView: ''}, textContent: JSON.stringify(openView)}) : null;

 list.append(
  viewsData,
  ...(openViewData ? [openViewData] : []),
  viewsBar,
  viewEmpty,
  chips,
  theme.wrap,
  status.wrap,
  storage.wrap,
  tag.wrap,
  searchInput,
  sort,
  direction,
  group,
  container,
 );
 root.append(list);
 body.append(root);

 const requests = [];
 let reloads = 0;
 const location = {
  pathname: '/collection/sets',
  search,
  href: '/collection/sets' + search,
  reload() {reloads += 1;},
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
  createElement: tag => new Element(tag),
  addEventListener() {},
  activeElement: null,
 };
 const fetch = async (url, init = {}) => {
  const payload = init.body ? JSON.parse(init.body) : null;
  requests.push({url, body: payload});
  if (fetchHandler) return fetchHandler(url, payload);
  return {ok: true, json: async () => ({})};
 };
 const window = {
  performance: {getEntriesByType: () => [{type: 'navigate'}]},    // a fresh press, as a browser reports it
  BrickFormatting: {nowrapTail: s => s, resultCount: (n, many, one) => n + ' ' + (n === 1 ? one : many)},
  BrickRequest: {},
  BrickWidths: {},
  scrollY: 0,
  scrollTo() {},
  addEventListener() {},
 };
 const context = {window, document, location, sessionStorage, URLSearchParams, fetch, requestAnimationFrame: fn => fn()};
 for (const code of scripts) vm.runInNewContext(code, context);

 return {
  body, root, list, container, rows, chips, viewsBar, allBtn, moreBtn, pickBtn, viewEmpty, saveBtn, clearFiltersBtn,
  theme: theme.control, status: status.control, storage: storage.control, tag: tag.control,
  searchInput, sort, direction, group, location, requests,
  reloads: () => reloads,
  shown: () => container.querySelectorAll('[data-bc-row]').filter(r => !r.hidden).map(r => JSON.parse(r.dataset.record).number),
  filterChips: () => chips.querySelectorAll('button').filter(b => !b.hasAttribute('data-bp-save-view') && !b.hasAttribute('data-bp-clear-filters')),
 };
};

const scenarios = {
 async delete_resets_page_and_keeps_undo() {
  const openView = {id: 'v1', name: 'Empty Mars', query: '', sort: 'number', direction: 'asc', filters: {theme: 'Mars'}};
  const views = [
   {id: 'v1', name: 'Empty Mars', count: 0},
   {id: 'v2', name: 'Castle', count: 1},
  ];
  const app = createApp({
   search: '?view=v1',
   openView,
   views,
   fetchHandler: url => url.endsWith('/delete')
    ? {ok: true, json: async () => ({event_id: 'ev-99'})}
    : {ok: true, json: async () => ({})},
  });

  // Before delete: view is open, empty-view sentence is shown, Save as a view is hidden.
  assert.equal(app.viewEmpty.hidden, false);
  assert.equal(app.saveBtn.hidden, true);
  assert.ok(textOf(app.pickBtn).includes('Empty Mars'));

  await app.moreBtn.trigger('click');
  const menu = app.list.querySelector('[data-bp-view-menu]');
  assert.ok(menu);
  const deleteBtn = menu.querySelectorAll('button').find(b => b.textContent === 'Delete');
  assert.ok(deleteBtn);
  await deleteBtn.trigger('click');

  assert.equal(app.requests.length, 1);
  assert.equal(app.requests[0].url, '/collection/views/delete');
  assert.deepEqual(app.requests[0].body, {id: 'v1', csrf_token: 'csrf'});

  // Desktop button removed; All sets marked active; More and empty-view sentence hidden.
  assert.equal(app.list.querySelector('[data-bp-view="v1"]'), null);
  assert.ok(app.list.querySelector('[data-bp-view="v2"]'));
  assert.equal(app.allBtn.getAttribute('aria-pressed'), 'true');
  assert.equal(app.allBtn.classList.contains('on'), true);
  assert.equal(app.moreBtn.hidden, true);
  assert.equal(app.viewEmpty.hidden, true);

  // Phone pick label reset to All sets with its count and does not name the deleted view.
  const pickText = textOf(app.pickBtn);
  assert.match(pickText, /All sets/);
  assert.match(pickText, /14/);
  assert.equal(pickText.includes('Empty Mars'), false);
  assert.equal(app.pickBtn.getAttribute('aria-label').includes('Empty Mars'), false);

  // sync() ran with openView === null, so Save as a view and Clear filters are shown for the active filter.
  assert.equal(app.saveBtn.hidden, false);
  assert.equal(app.clearFiltersBtn.hidden, false);

  // Pick sheet no longer lists the deleted view and marks All sets as active.
  await app.pickBtn.trigger('click');
  const pickSheet = app.body.querySelector('[data-bp-view-sheet="pick"]');
  assert.ok(pickSheet);
  const pickRows = pickSheet.querySelectorAll('button').filter(b => b.classList.contains('v-vrow'));
  assert.deepEqual(pickRows.map(r => r.querySelector('span').textContent), ['All sets', 'Castle']);
  assert.equal(pickRows[0].getAttribute('aria-pressed'), 'true');
  assert.equal(pickRows[1].getAttribute('aria-pressed'), 'false');
  await pickSheet.querySelector('.v-x').trigger('click');

  // Changing a filter shows no Changed bar and More opens no menu (openView is null).
  app.theme.value = 'Space';
  await app.theme.trigger('change');
  assert.equal(app.list.querySelector('[data-bp-view-changed]'), null);
  assert.equal(app.list.querySelector('[data-bp-view-acts]'), null);
  assert.equal(app.viewEmpty.hidden, true);
  await app.moreBtn.trigger('click');
  assert.equal(app.list.querySelector('[data-bp-view-menu]'), null);

  // Undo still works.
  const note = app.list.querySelector('[data-bp-view-note]');
  assert.ok(note);
  assert.ok(textOf(note).includes('View deleted'));
  await note.querySelector('button').trigger('click');
  assert.equal(app.requests[1].url, '/collection/views/undo');
  assert.deepEqual(app.requests[1].body, {event_id: 'ev-99', csrf_token: 'csrf'});
  assert.equal(app.reloads(), 1);
 },

 async all_sets_clears_state_and_chips() {
  // Desktop All sets button opens the explicit ?view=all address.
  const fromView = createApp({
   search: '?view=v1',
   openView: {id: 'v1', name: 'Incomplete', query: '', sort: 'number', direction: 'asc', filters: {status: 'incomplete'}},
   views: [{id: 'v1', name: 'Incomplete', count: 1}],
  });
  await fromView.allBtn.trigger('click');
  assert.equal(fromView.location.href, '/collection/sets?view=all');

  // Phone pick sheet All sets row also opens ?view=all.
  const fromSheet = createApp({
   search: '?view=v1',
   openView: {id: 'v1', name: 'Incomplete', query: '', sort: 'number', direction: 'asc', filters: {status: 'incomplete'}},
   views: [{id: 'v1', name: 'Incomplete', count: 1}],
  });
  await fromSheet.pickBtn.trigger('click');
  const sheet = fromSheet.body.querySelector('[data-bp-view-sheet="pick"]');
  const allRow = sheet.querySelectorAll('button').find(b => b.classList.contains('v-vrow'));
  await allRow.trigger('click');
  assert.equal(fromSheet.location.href, '/collection/sets?view=all');

  // Loading ?view=all ignores saved session state and ignores an open-view island with id "all".
  const stale = {query: 'castle', sort: 'year', direction: 'desc', group: '', filters: {status: 'incomplete', theme: 'Space'}, openViewId: 'v1'};
  const all = createApp({
   search: '?view=all',
   defaultGroup: 'theme',
   openView: {id: 'all', name: 'All', query: 'ship', sort: 'year', direction: 'desc', filters: {status: 'incomplete'}},
   savedEntries: {
    'bw-collection-list:/collection/sets:0': stale,
    'bw-collection-list:/collection/sets?view=all:0': stale,
   },
  });
  assert.equal(all.searchInput.value, '');
  assert.equal(all.status.value, '');
  assert.equal(all.theme.value, '');
  assert.equal(all.sort.value, 'number');
  assert.equal(all.direction.value, 'asc');
  assert.equal(all.group.value, 'theme');
  assert.deepEqual(all.filterChips(), []);
  assert.deepEqual(all.shown(), ['102', '101']);
  assert.equal(all.saveBtn.hidden, true);
  // Changing a filter on ?view=all behaves as no open view (Save as a view appears, no Changed bar).
  all.theme.value = 'Space';
  await all.theme.trigger('change');
  assert.equal(all.saveBtn.hidden, false);
  assert.equal(all.list.querySelector('[data-bp-view-changed]'), null);
 },

 async save_new_view_leaves_out_gone_filters() {
  const openView = {
   id: 'v1',
   name: 'Old storage view',
   query: '',
   sort: 'number',
   direction: 'asc',
   filters: {theme: 'Space', storage: 'st-old', tag: 't-old'},
   gone: {storage: true, tag: true},
   gone_names: {storage: 'Old drawer', tag: 'Vintage'},
  };
  const app = createApp({
   search: '?view=v1',
   openView,
   views: [{id: 'v1', name: 'Old storage view', count: 0}],
   tagOptions: [{value: 't-new', textContent: 'Vintage'}],
   fetchHandler: url => url.endsWith('/create')
    ? {ok: true, json: async () => ({view_id: 'v-new', url: '/collection/sets?view=v-new'})}
    : {ok: true, json: async () => ({})},
  });

  // Gone chips exist on the page with both data-bc-gone-filter and data-bc-gone-value.
  const goneChips = app.list.querySelectorAll('[data-bc-gone-filter]');
  assert.equal(goneChips.length, 2);
  assert.equal(goneChips[0].dataset.bcGoneFilter, 'storage');
  assert.equal(goneChips[0].dataset.bcGoneValue, 'st-old');
  assert.equal(goneChips[1].dataset.bcGoneFilter, 'tag');
  assert.equal(goneChips[1].dataset.bcGoneValue, 't-old');

  // Change theme so Save as a new view appears.
  app.theme.value = 'Castle';
  await app.theme.trigger('change');
  const saveNewBtn = app.list.querySelector('[data-bp-view-save-new]');
  assert.ok(saveNewBtn);
  await saveNewBtn.trigger('click');

  const sheet = app.body.querySelector('[data-bp-view-sheet="create"]');
  assert.ok(sheet);
  const form = sheet.querySelector('form');
  const input = form.querySelector('input');
  assert.equal(input.value, 'Castle');

  const summary = form.querySelectorAll('p').find(p => p.textContent.includes('Shows sets that match:'));
  assert.ok(summary);
  assert.equal(
   summary.textContent,
   'Shows sets that match: Theme: Castle · Sorted by number · Leaves out: Storage: Old drawer (deleted) · Tag: Vintage (deleted)',
  );

  await form.trigger('submit');
  assert.equal(app.requests.length, 1);
  assert.equal(app.requests[0].url, '/collection/views/create');
  assert.deepEqual(app.requests[0].body, {
   name: 'Castle',
   query: '',
   filters: {theme: 'Castle'},
   sort: 'number',
   direction: 'asc',
   csrf_token: 'csrf',
  });
  assert.equal('storage' in app.requests[0].body.filters, false);
  assert.equal('tag' in app.requests[0].body.filters, false);
  assert.equal(app.location.href, '/collection/sets?view=v-new');
 },

 async save_changes_keeps_flag_and_tag_ids() {
  const openView = {
   id: 'v1',
   name: 'Rare view',
   query: '',
   sort: 'number',
   direction: 'asc',
   filters: {flag: 'Rare', tag: 'Rare'},
   flag_ids: {flag: 'f-rare', tag: 't-rare'},
  };
  const app = createApp({
   search: '?view=v1',
   openView,
   views: [{id: 'v1', name: 'Rare view', count: 0}],
   tagOptions: [{value: 'Rare', textContent: 'Rare'}],
  });

  assert.equal(app.list.querySelector('[data-bp-view-changed]'), null);
  app.theme.value = 'Space';
  await app.theme.trigger('change');
  const saveChangesBtn = app.list.querySelector('[data-bp-view-save-changes]');
  assert.ok(saveChangesBtn);
  await saveChangesBtn.trigger('click');

  assert.equal(app.requests.length, 1);
  assert.equal(app.requests[0].url, '/collection/views/change');
  assert.deepEqual(app.requests[0].body, {
   id: 'v1',
   query: '',
   filters: {flag: 'f-rare', tag: 't-rare', theme: 'Space'},
   sort: 'number',
   direction: 'asc',
   csrf_token: 'csrf',
  });
 },
};

(async () => {
 const chosen = process.argv[2];
 const list = chosen ? [chosen] : Object.keys(scenarios);
 for (const name of list) {
  assert.ok(scenarios[name], `Unknown scenario: ${name}`);
  await scenarios[name]();
 }
 console.log(`Saved view actions runtime: ${list.join(', ')} passed`);
})().catch(error => {console.error(error); process.exitCode = 1;});
