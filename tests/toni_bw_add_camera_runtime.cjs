/* Camera scan runtime test (#2006): the real Add scripts in a minimal DOM, with a fake camera, reader, clock and frame timer. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const toDataKey = attr => attr.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
const flush = () => new Promise(resolve => setImmediate(resolve));
const settle = async () => { for (let i = 0; i < 5; i++) await flush(); };

function matches(node, selector) {
 let rest = selector.trim();
 const tag = rest.match(/^[a-zA-Z0-9-]+/);
 if (tag) {
  if (node.tagName !== tag[0].toUpperCase()) return false;
  rest = rest.slice(tag[0].length);
 }
 while (rest) {
  let m;
  if ((m = rest.match(/^\.([a-zA-Z0-9_-]+)/))) { if (!node._classes.has(m[1])) return false; }
  else if ((m = rest.match(/^#([a-zA-Z0-9_-]+)/))) { if (node.id !== m[1]) return false; }
  else if ((m = rest.match(/^:checked/))) { if (!node.checked) return false; }
  else if ((m = rest.match(/^\[([^=\]]+)(?:=["']?([^\]"']*)["']?)?\]/))) {
   const [, key, expected] = m;
   if (expected === undefined) { if (!node.hasAttribute(key)) return false; }
   else if (String((key.startsWith('data-') ? node.dataset[toDataKey(key)] : node.attributes[key]) ?? '') !== expected) return false;
  } else return false;
  rest = rest.slice(m[0].length);
 }
 return true;
}

class Element {
 constructor(tag, attrs = {}, doc = null) {
  Object.assign(this, {tagName: tag.toUpperCase(), children: [], parent: null, events: {}, style: {}, dataset: {}, attributes: {},
   id: '', name: '', value: '', hidden: false, checked: false, disabled: false, files: [], textContent: '', _doc: doc, _classes: new Set()});
  this.classList = {
   contains: n => this._classes.has(n),
   add: (...ns) => ns.forEach(n => this._classes.add(n)),
   remove: (...ns) => ns.forEach(n => this._classes.delete(n)),
   toggle: (n, on) => (on ?? !this._classes.has(n)) ? this._classes.add(n) : this._classes.delete(n),
  };
  Object.entries(attrs).forEach(([k, v]) => this.setAttribute(k, v));
 }
 get className() { return [...this._classes].join(' '); }
 set className(v) { this._classes = new Set(String(v || '').split(/\s+/).filter(Boolean)); }
 adopt(children) { children.forEach(c => { if (c instanceof Element) { c.remove(); c.parent = this; } }); return children; }
 append(...children) { this.children.push(...this.adopt(children)); }
 prepend(...children) { this.children.unshift(...this.adopt(children)); }
 replaceChildren(...children) {
  this.children.forEach(c => { if (c instanceof Element) c.parent = null; });
  this.children = [];
  this.append(...children);
 }
 get childNodes() { return this.children; }
 get parentElement() { return this.parent; }
 get nextElementSibling() { return this.parent?.children[this.parent.children.indexOf(this) + 1] || null; }
 before(...nodes) {
  if (!this.parent) return;
  this.parent.adopt(nodes);
  this.parent.children.splice(this.parent.children.indexOf(this), 0, ...nodes);
 }
 insertBefore(node, next) { if (next) next.before(node); else this.append(node); }
 remove() { if (this.parent) this.parent.children = this.parent.children.filter(c => c !== this); this.parent = null; }
 replaceWith(...nodes) {
  const parent = this.parent;
  if (!parent) return;
  parent.adopt(nodes);
  parent.children.splice(parent.children.indexOf(this), 1, ...nodes);
  this.parent = null;
 }
 closest(selector) { let node = this; while (node && !matches(node, selector)) node = node.parent; return node; }
 setAttribute(k, v) {
  const val = String(v);
  this.attributes[k] = val;
  if (k === 'class') this.className = val;
  else if (['id', 'name', 'value'].includes(k)) this[k] = val;
  else if (['hidden', 'checked', 'disabled'].includes(k)) this[k] = true;
  else if (k.startsWith('data-')) this.dataset[toDataKey(k)] = val;
 }
 getAttribute(k) { return this.attributes[k] ?? null; }
 hasAttribute(k) {
  return k.startsWith('data-') ? Object.hasOwn(this.dataset, toDataKey(k)) : Object.hasOwn(this.attributes, k);
 }
 removeAttribute(k) {
  delete this.attributes[k];
  if (['hidden', 'checked', 'disabled'].includes(k)) this[k] = false;
  else if (k.startsWith('data-')) delete this.dataset[toDataKey(k)];
 }
 addEventListener(k, fn) { (this.events[k] ||= []).push(fn); }
 focus() {
  if (!this._doc) return;
  this._doc.focused.push(this.tagName);
  if (this._doc.activeElement === this) return;
  this._doc.activeElement = this;
  (this.events.focus || []).forEach(fn => fn({}));
 }
 select() {}
 click() { this.clicks = (this.clicks || 0) + 1; }
 _all() { return this.children.filter(c => c instanceof Element).flatMap(c => [c, ...c._all()]); }
 querySelectorAll(selector) {
  const found = [];
  for (const part of selector.split(',')) {
   const chain = part.trim().split(/\s+/);
   for (const node of this._all()) {
    if (!matches(node, chain[chain.length - 1])) continue;
    let cur = node.parent, ok = true;
    for (let i = chain.length - 2; i >= 0 && ok; i--) {
     while (cur && !matches(cur, chain[i])) cur = cur.parent;
     ok = Boolean(cur);
     cur = cur?.parent;
    }
    if (ok && !found.includes(node)) found.push(node);
   }
  }
  return found;
 }
 querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
 async trigger(event = 'click', extra = {}) {
  const ev = {key: '', preventDefault() {}, ...extra};
  for (const fn of this.events[event] || []) await fn(ev);
  await settle();
 }
}

const textOf = node => !node ? '' : typeof node === 'string' ? node.replace(/\u00a0/g, ' ')
 : [node.textContent || '', ...node.children.map(textOf)].join(' ').replace(/\u00a0/g, ' ');

const okJson = data => ({ok: true, json: async () => data});
const itemFor = (id, extra = {}) => ({item_id: id, kind: 'set', number: `${id}-1`, label: `${id}-1`, name: `Set ${id}`, theme: 'City', year: 2020,
 image: 55, type_name: 'Set', quantity: 1, where: 'owned', condition: 'new', completeness: '', decision: '', owned: 0, wished: false, color_id: null, ...extra});
const found = id => okJson({token: 't', items: [itemFor(id)], unresolved: [], candidates: false});
const problem = (code, state, reason = 'No') => okJson({token: 't', items: [], unresolved: [{number: code, reason, barcode: {state}}], candidates: false});
const idOf = code => Number(code.slice(-6));
const defaultHandler = (url, body) => body.mode === 'search'
 ? okJson({batch: 'b', token: 'b', items: body.items.map(i => itemFor(i.item_id)), unresolved: [], candidates: false})
 : found(idOf(body.text));

const A = '5702017153261';
const B = '4006381333931';

function harness({readOnly = false, demo = false, secure = true, media = true, handler = defaultHandler, cameraError = null, hold = false, bitmap = true} = {}) {
 const document = {activeElement: null, events: {}, focused: [], visibilityState: 'visible',
  addEventListener(k, fn) { (this.events[k] ||= []).push(fn); }};
 const h = {document, sees: null, clock: 10000, imports: [], reads: [], asks: [], tracks: [], requests: [], revoked: [], bitmaps: [],
  failImports: 0, failReads: 0, readGate: null, cameraError, videoWidth: 1920};
 const make = (tag, attrs) => new Element(tag, attrs, document);
 document.createElement = tag => {
  const node = make(tag);
  if (tag === 'canvas') {
   node.getContext = () => ({drawImage() {}, translate() {}, rotate() { node.turned = true; }});
   let width = 0;
   Object.defineProperty(node, 'width', {get: () => width, set: v => { width = v; node.turned = false; }});      // as a real canvas
  }
  if (tag === 'video') {
   h.video = node;
   Object.defineProperty(node, 'videoWidth', {get: () => h.videoWidth});
   Object.defineProperty(node, 'videoHeight', {get: () => 1080});
   node.play = async () => {};
  }
  return node;
 };
 document.createTextNode = text => Object.assign(make('span'), {textContent: text});

 const root = make('div', {id: 'bw-add', 'data-url': '/manage/add', 'data-keys-url': '/manage/catalogues', 'data-csrf': 'csrf',
  'data-wishlists': '[]', 'data-colours': '[]', 'data-lots': '[]', 'data-currency': 'EUR'});
 if (readOnly) root.setAttribute('data-read-only', '');
 const add = (parent, tag, attrs) => { const node = make(tag, attrs); parent.append(node); return node; };
 const named = (parent, tag, names) => names.forEach(n => add(parent, tag, {[`data-${n}`]: ''}));
 const radios = (parent, name, values, checked) => values.forEach(value => {
  const r = add(parent, 'input', {name, value});
  r.type = 'radio';
  r.checked = value === checked;
 });
 add(root, 'p', {'data-message': ''});
 const intake = add(root, 'div', {'data-intake': ''});
 radios(intake, 'mode', ['search', 'paste', 'file', 'photo', 'scan'], 'scan');
 radios(intake, 'type', ['set'], 'set');
 radios(intake, 'where', ['owned', 'wishlist'], 'owned');
 named(add(intake, 'section', {'data-mode': 'search'}), 'div', ['search', 'chips', 'result-count', 'sort', 'results']);
 named(add(intake, 'section', {'data-mode': 'paste'}), 'textarea', ['paste']);
 named(add(intake, 'section', {'data-mode': 'file'}), 'input', ['file']);
 named(add(intake, 'section', {'data-mode': 'photo'}), 'input', ['photo', 'keep']);
 const panel = add(intake, 'section', {'data-mode': 'scan'});
 if (!readOnly) {
  add(panel, 'p', {'data-scan-demo': '', hidden: ''});
  const body = add(panel, 'div', {'data-scan-body': ''});
  radios(body, 'scan-where', ['owned', 'wishlist'], 'owned');
  radios(body, 'scan-condition', ['new', 'used'], 'new');
  radios(body, 'scan-completeness', ['sealed'], 'sealed');
  add(body, 'input', {'data-scan-input': ''});
  add(body, 'div', {'data-scan-camera-slot': '', hidden: '', 'data-cam-module': '/m.js?v=1', 'data-cam-reader': '/r.js?v=1', 'data-cam-wasm': '/z.wasm?v=1'});
  named(body, 'div', ['scan-announce', 'scan-alert', 'scan-list']);
 }
 const bar = add(intake, 'div', {class: 'bw-add-bar'});
 named(bar, 'button', ['queued', 'review']);
 named(add(root, 'section', {'data-candidates': '', hidden: ''}), 'div', ['candidate-search', 'candidate-filter', 'candidate-sort', 'candidate-chips', 'candidate-count', 'candidate-list']);
 named(add(root, 'section', {'data-unresolved': '', hidden: ''}), 'div', ['unresolved-search', 'unresolved-filter', 'unresolved-sort', 'unresolved-chips', 'unresolved-count', 'unresolved-list']);
 const review = add(root, 'section', {'data-review-panel': '', hidden: ''});
 add(review, 'h2');
 named(review, 'div', ['review-search', 'review-filter', 'review-sort', 'review-clear', 'review-chips', 'review-count', 'review-rows', 'back', 'confirm']);
 named(add(root, 'section', {'data-jobs': '', hidden: ''}), 'div', ['overall', 'job-list', 'undo', 'again']);
 const dialog = add(root, 'dialog', {'data-colour-dialog': ''});
 named(dialog, 'div', ['colour-close', 'colour-search', 'colour-filter', 'colour-sort', 'colour-chips', 'colour-count', 'colour-list']);
 document.querySelector = s => s === '#bw-add' ? root : null;
 document.activeElement = make('body');

 const stream = () => {
  const track = {stopped: false, stop() { this.stopped = true; }};
  h.tracks.push(track);
  return {getTracks: () => [track]};
 };
 const getUserMedia = async constraints => {
  h.asks.push(constraints);
  if (hold) await new Promise(resolve => { h.allow = resolve; });
  if (h.cameraError) throw Object.assign(Error('camera'), {name: h.cameraError});
  return stream();
 };
 const window = {
  events: {},
  isSecureContext: secure,
  addEventListener(k, fn) { (this.events[k] ||= []).push(fn); },
  matchMedia: () => ({matches: false}),
  sessionStorage: {getItem: () => null, setItem() {}, removeItem() {}},
  URL: {createObjectURL: () => 'blob:photo', revokeObjectURL: url => h.revoked.push(url)},
  Image: class {
   set src(_) {
    this.naturalWidth = 3000;
    this.naturalHeight = 1500;
    setImmediate(() => h.badImage ? this.onerror(Error('bad')) : this.onload());
   }
  },
  ...(bitmap ? {createImageBitmap: async (file, options) => {
   h.bitmaps.push(options.imageOrientation);
   if (file.bad) throw Error('bad');
   return {width: 4000, height: 3000, close() {}};
  }} : {}),
  ...(demo ? {BrickWorkDemo: {isDemo: true}} : {}),
 };
 const frames = new Map();
 let frameId = 0;
 const context = {
  window, document, URLSearchParams, location: {}, CSS: {escape: String}, FormData: class {},
  navigator: {onLine: true, ...(media ? {mediaDevices: {getUserMedia}} : {})},
  fetch: async (url, opts = {}) => {
   const body = opts.body ? JSON.parse(opts.body) : null;
   h.requests.push({url, body, raw: opts.body});
   return handler(url, body);
  },
  Date: class extends Date { static now() { return h.clock; } },
  setTimeout: (fn, ms) => {
   if (ms !== 150) return setTimeout(fn, ms);
   const id = `frame${++frameId}`;
   frames.set(id, fn);
   return id;
  },
  clearTimeout: id => { if (!frames.delete(id)) clearTimeout(id); },
  setInterval: () => 1,
  clearInterval,
 };
 for (const name of ['formatting', 'widths', 'bw-request', 'bw-add', 'bw-add-scan', 'bw-add-camera']) {
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, `../static/web/toni/${name}.js`), 'utf8'), context);
 }
 if (window.BrickAdd.scan) {
  window.BrickAdd.scan.importModule = async url => {
   h.imports.push(url);
   if (h.failImports) { h.failImports -= 1; throw Error('offline'); }
   return {readBarcode: async (canvas, formats, options) => {
    h.reads.push({width: canvas.width, height: canvas.height, ...(canvas.turned ? {turned: true} : {}), formats: Array.from(formats), reader: options.reader, wasm: options.wasm, ...(options.binarizer ? {binarizer: options.binarizer} : {})});
    if (h.failReads) { h.failReads -= 1; throw Error('no reader'); }
    const sees = h.seesAt && h.reads.length < h.seesAt ? null : h.sees;
    if (h.readGate) await h.readGate;
    return sees ? {format: 'EAN13', text: sees} : null;
   }};
  };
 }

 const q = sel => root.querySelector(sel);
 Object.assign(h, {
  root, window, q, frames,
  session: window.BrickAdd.scan?.session,
  panel: () => q('.bw-cam'),
  line: () => textOf(q('.bw-cam-text')).trim(),
  message: () => q('.bw-cam-msg').hidden ? '' : textOf(q('.bw-cam-msg')).trim(),
  isOpen: () => Boolean(q('.bw-cam')) && !q('.bw-cam').hidden,
  codes: () => root.querySelectorAll('[data-scan-code]').map(n => n.dataset.scanCode),
  quantity: id => h.session.row(id)?.quantity ?? 0,
  open: async () => { await q('.bw-cam-use').trigger(); },
  frame: async (sees, later = 200) => {
   h.sees = sees;
   h.clock += later;
   const due = [...frames.values()];
   frames.clear();
   due.forEach(fn => fn());
   await settle();
  },
  photo: async (file = {}) => {
   const input = q('input[data-cam-file]');
   input.files = [file];
   input.value = 'C:\\photo.jpg';
   await input.trigger('change');
  },
  mode: async value => {
   root.querySelectorAll('input[name="mode"]').forEach(r => { r.checked = r.value === value; });
   await q(`input[name="mode"][value="${value}"]`).trigger('change');
  },
  lookups: () => h.requests.filter(r => r.body?.mode === 'paste'),
 });
 return h;
}

const DENIED = 'The camera is not allowed for this page. Allow it in your browser, or take a photo.';
const INSECURE = 'Your browser allows the live camera only on a secure address (https). Take a photo of the barcode instead.';
const NO_CAMERA = 'No camera found. Take a photo of the barcode instead.';
const NO_CODE = 'No barcode found in the photo. Try again closer and with more light.';
const NO_READER = 'The barcode reader could not be loaded. Check your connection and try again.';

(async () => {
 // Page load asks for nothing; opening asks for the back camera and loads the reader only with a frame.
 {
  const h = harness();
  assert.equal(h.q('[data-scan-camera-slot]').hidden, false);
  assert.ok(textOf(h.q('.bw-cam-use')).includes('Use the camera'));
  assert.equal(h.isOpen(), false);
  assert.deepEqual([h.imports.length, h.asks.length], [0, 0]);
  await h.open();
  assert.equal(h.q('.bw-cam-open').hidden, true);
  assert.equal(JSON.stringify(h.asks[0]), JSON.stringify({video: {facingMode: 'environment', width: {ideal: 1920}}, audio: false}));
  for (const name of ['playsinline', 'muted', 'autoplay']) assert.equal(h.video.hasAttribute(name), true, name);
  assert.deepEqual([h.video.playsInline, h.video.muted, h.video.autoplay], [true, true, true]);
  assert.ok(h.video.srcObject);
  assert.equal(h.q('.bw-cam-finder').hidden, false);
  assert.equal(h.q('.bw-cam-guide').getAttribute('aria-hidden'), 'true');
  assert.ok(textOf(h.panel()).includes('Hold the barcode inside the frame'));
  assert.ok(textOf(h.panel()).includes('The picture stays on your device.'));
  assert.equal(h.q('.bw-cam-close').getAttribute('aria-label'), 'Close');
  assert.equal(h.q('.bw-cam-done').textContent, 'Done');
  assert.equal(h.imports.length, 0);
  h.videoWidth = 0;
  await h.frame(A);
  assert.deepEqual([h.imports.length, h.reads.length, h.frames.size], [0, 0, 1]);
  h.videoWidth = 1920;
  await h.frame(null);
  assert.deepEqual(h.imports, ['/m.js?v=1']);
  assert.deepEqual(h.reads[0], {width: 960, height: 540, formats: ['EAN13', 'UPCA'], reader: '/r.js?v=1', wasm: '/z.wasm?v=1'});      // the middle of 1920 x 1080, not scaled
 }

 // Never two reads at once: the next frame waits for the answer.
 {
  const h = harness();
  await h.open();
  let release;
  h.readGate = new Promise(resolve => { release = resolve; });
  await h.frame(null);
  assert.deepEqual([h.reads.length, h.frames.size], [1, 0]);
  release(); h.readGate = null; await settle();
  assert.equal(h.frames.size, 1);
 }

 // Without a secure address or a camera API: state c, and the camera is never asked for.
 for (const options of [{secure: false}, {media: false}]) {
  const h = harness(options);
  await h.open();
  assert.equal(h.message(), INSECURE);
  assert.equal(h.q('.bw-cam-action').textContent, 'Take a photo');
  assert.equal(h.q('.bw-cam-finder').hidden, true);
  assert.equal(h.q('.bw-cam-done').hidden, true);
  assert.deepEqual([h.asks.length, h.imports.length], [0, 0]);
  await h.q('.bw-cam-action').trigger();
  const input = h.q('input[data-cam-file]');
  assert.equal(input.clicks, 1);
  assert.deepEqual([input.type, input.getAttribute('accept'), input.getAttribute('capture')], ['file', 'image/*', 'environment']);
 }

 // The four errors of the camera.
 for (const [name, text] of [['NotAllowedError', DENIED], ['SecurityError', DENIED], ['NotFoundError', NO_CAMERA], ['NotReadableError', NO_CAMERA]]) {
  const h = harness({cameraError: name});
  await h.open();
  assert.equal(h.message(), text, name);
  assert.equal(h.q('.bw-cam-action').textContent, 'Take a photo');
  assert.equal(h.imports.length, 0);
 }

 // One count while held, again after leaving, another code at once; no field is focused and only digits are sent.
 {
  const h = harness();
  await h.open();
  h.document.focused.length = 0;
  await h.frame(A);
  for (let i = 0; i < 10; i++) await h.frame(A);
  assert.equal(h.quantity(A), 1);
  await h.frame(null, 700);
  await h.frame(A, 700);      // 1400 ms without it
  assert.equal(h.quantity(A), 1);
  await h.frame(null, 800);
  await h.frame(A, 700);      // 1500 ms without it
  assert.equal(h.quantity(A), 2);
  assert.equal(h.line(), `${idOf(A)}-1 Set ${idOf(A)} · Scanned again, now 2`);
  await h.frame(B, 10);
  assert.equal(h.quantity(B), 1);
  assert.equal(h.line(), `${idOf(B)}-1 Set ${idOf(B)} · added to the list`);
  assert.equal(h.q('.bw-cam-done').textContent, 'Done · 3 sets');
  assert.equal(h.q('.bw-cam-text').getAttribute('aria-live'), 'polite');
  assert.equal(textOf(h.q('[data-scan-announce]')).trim(), '', 'the line speaks, the list does not repeat it');
  assert.deepEqual(h.document.focused.filter(tag => ['INPUT', 'SELECT', 'TEXTAREA'].includes(tag)), []);
  assert.deepEqual(h.lookups().map(r => r.body.text), [A, B]);
  for (const r of h.requests) assert.ok(!/blob:|data:|photo|image\//.test(r.raw || ''), r.raw);
 }

 // The 0 in front of a UPC goes; a text that is not digits is ignored.
 {
  const h = harness();
  await h.open();
  await h.frame('not a code');
  assert.equal(h.requests.length, 0);
  await h.frame('0036000291452');
  assert.equal(h.lookups()[0].body.text, '036000291452');
  assert.equal(h.q('.bw-cam-done').textContent, 'Done · 1 set');
 }

 // A camera scan of a row with a problem asks again without focusing a field, and the line shows the list's sentence.
 {
  const h = harness({handler: async (url, body) => problem(body.text, 'unreachable')});
  await h.open();
  await h.frame(A);
  const sentence = 'Brickset did not answer. The barcode stays here.';
  assert.equal(h.line(), sentence);
  h.document.focused.length = 0;
  await h.frame(A, 2000);
  assert.equal(h.lookups().length, 2);
  assert.equal(h.quantity(A), 2);
  assert.equal(h.line(), sentence);
  assert.deepEqual(h.document.focused, []);
 }

 // A notice without a row is shown in the line.
 {
  const h = harness({handler: async (url, body) => problem(body.text, 'key')});
  await h.open();
  await h.frame(A);
  assert.equal(h.line(), 'Scanning needs a Brickset key. Barcodes are looked up there. Set numbers work without a key.');
  assert.equal(h.q('.bw-cam-undo').hidden, true);
 }

 // Undo: a new row goes, a repeat goes down by one; the held code does not count again until it left.
 {
  const h = harness();
  await h.open();
  await h.frame(A);
  await h.frame(A, 2000);
  assert.equal(h.quantity(A), 2);
  await h.q('.bw-cam-undo').trigger();
  assert.equal(h.quantity(A), 1);
  assert.equal(h.line(), '');
  assert.ok(!textOf(h.q('[data-scan-code]')).includes('Scanned again'));
  assert.match(textOf(h.q('[data-scan-announce]')), /, now 1$/);
  await h.frame(A);
  assert.equal(h.quantity(A), 1);
  await h.frame(B);
  h.document.focused.length = 0;
  await h.q('.bw-cam-undo').trigger();
  assert.deepEqual(h.codes(), [A]);
  assert.ok(!h.document.focused.includes('INPUT'));
  await h.frame(B);
  assert.deepEqual(h.codes(), [A]);
  await h.frame(B, 1500);
  assert.deepEqual(h.codes(), [B, A]);
 }

 // Undo while the lookup is pending removes the row.
 {
  let release;
  const h = harness({handler: async (url, body) => { await new Promise(resolve => { release = resolve; }); return found(idOf(body.text)); }});
  await h.open();
  await h.frame(A);
  assert.equal(h.line(), `Looking up ${A}`);
  await h.q('.bw-cam-undo').trigger();
  assert.deepEqual(h.codes(), []);
  release(); await settle();
  assert.deepEqual(h.codes(), []);
 }

 // A pending row that joins another row: the line follows it, and Undo takes one off that row.
 {
  const h = harness({handler: async () => found(77)});
  await h.open();
  await h.frame(A);
  await h.frame(B);
  assert.deepEqual(h.codes(), [A]);
  assert.equal(h.session.row(B).id, A);
  assert.equal(h.line(), '77-1 Set 77 · Scanned again, now 2');
  await h.q('.bw-cam-undo').trigger();
  assert.deepEqual(h.codes(), [A]);
  assert.equal(h.quantity(A), 1);
 }

 // Permission answered after the panel was closed: the stream stops at once.
 {
  const h = harness({hold: true});
  await h.open();
  await h.q('.bw-cam-close').trigger();
  h.allow(); await settle();
  assert.equal(h.tracks[0].stopped, true);
  assert.equal(h.video.srcObject, null);
  assert.equal(h.frames.size, 0);
 }

 // Six ways to stop. An answer of a read that ends afterwards is ignored.
 const ways = {
  close: h => h.q('.bw-cam-close').trigger(),
  done: h => h.q('.bw-cam-done').trigger(),
  mode: h => h.mode('paste'),
  review: h => h.q('[data-review]').trigger(),
  pagehide: async h => { h.window.events.pagehide.forEach(fn => fn({})); await settle(); },
  hidden: async h => { h.document.visibilityState = 'hidden'; h.document.events.visibilitychange.forEach(fn => fn({})); await settle(); },
 };
 for (const [name, stop] of Object.entries(ways)) {
  const h = harness();
  await h.open();
  await h.frame(A);
  let release;
  h.readGate = new Promise(resolve => { release = resolve; });
  await h.frame(B);
  await stop(h);
  release(); await settle();
  assert.equal(h.isOpen(), false, name);
  assert.equal(h.q('.bw-cam-open').hidden, false, name);
  assert.equal(h.tracks[0].stopped, true, name);
  assert.equal(h.video.srcObject, null, name);
  assert.equal(h.frames.size, 0, name);
  assert.equal(h.lookups().length, 1, name);
  if (name === 'close' || name === 'done') assert.equal(h.document.activeElement, h.q('.bw-cam-use'), name);
 }

 // A photo: with a code it counts every time; without one, or unreadable, state d.
 {
  const h = harness({secure: false});
  await h.open();
  h.sees = null;
  await h.photo();
  assert.equal(h.message(), NO_CODE);
  assert.equal(h.q('.bw-cam-action').hidden, false);
  assert.deepEqual(h.bitmaps, ['from-image']);
  assert.deepEqual(h.reads.map(r => [r.width, r.height]), [[2000, 1500], [1280, 960], [4000, 3000], [2000, 1500], [2475, 2475], [1584, 1584]]);
  assert.deepEqual(h.reads.map(r => [r.binarizer, Boolean(r.turned)]), [[undefined, false], [undefined, false], [undefined, false], ['FixedThreshold', false], [undefined, true], [undefined, true]]);
  const status = h.q('.bw-cam-msg').children[1];
  assert.equal(status.getAttribute('role'), 'status');
  let putIn = 0;
  const adopt = h.q('.bw-cam-msg').adopt;
  h.q('.bw-cam-msg').adopt = function (nodes) { if (nodes.includes(status)) putIn += 1; return adopt.call(this, nodes); };
  assert.equal(h.q('input[data-cam-file]').value, '');
  h.document.focused.length = 0;
  h.sees = '0036000291452';
  await h.photo();
  await h.photo();
  assert.equal(h.quantity('036000291452'), 2);
  assert.equal(h.message(), INSECURE);
  assert.equal(putIn, 0, 'the message text is not put in again');
  assert.equal(h.q('.bw-cam-done').textContent, 'Done · 2 sets');
  assert.deepEqual(h.document.focused, []);
  h.badImage = true;
  await h.photo({bad: true});
  assert.equal(h.message(), NO_CODE);
  assert.equal(h.revoked.length, 1);
  assert.deepEqual(h.lookups().map(r => r.body.text), ['036000291452']);
 }

 // One live picture: the middle, the whole, the whole with a fixed threshold; the first find ends it.
 {
  const h = harness();
  await h.open();
  await h.frame(null);
  assert.deepEqual(h.reads.map(r => [r.width, r.height, r.binarizer]), [[960, 540, undefined], [1280, 720, undefined], [1280, 720, 'FixedThreshold']]);
  h.seesAt = 5;
  await h.frame(A);
  assert.equal(h.reads.length, 5);
  assert.equal(h.quantity(A), 1);
 }

 // A photo is read again at another size until a code is found, then no more.
 {
  const h = harness({secure: false});
  await h.open();
  h.sees = A;
  h.seesAt = 3;
  await h.photo();
  assert.equal(h.reads.length, 3);
  assert.equal(h.quantity(A), 1);
 }

 // A try that fails once the reader works (a large photo, too little memory) does not end the others.
 {
  const h = harness({secure: false});
  await h.open();
  h.sees = null;
  await h.photo();
  h.reads.length = 0;
  h.sees = A;
  h.failReads = 2;
  await h.photo();
  assert.equal(h.reads.length, 3);
  assert.equal(h.quantity(A), 1);
 }

 // The reader does not load for a photo: Try again reads the same photo.
 {
  const h = harness({secure: false});
  h.failImports = 1;
  await h.open();
  h.sees = A;
  await h.photo();
  assert.equal(h.message(), NO_READER);
  await h.q('.bw-cam-action').trigger();
  assert.equal(h.quantity(A), 1);
  assert.equal(h.message(), INSECURE);
 }

 // A code that failed before and now lacks a key: the sentence stands alone, without the row's picture and Undo.
 {
  let state = 'unreachable';
  const h = harness({handler: async (url, body) => problem(body.text, state)});
  await h.open();
  await h.frame(A);
  assert.equal(h.q('.bw-cam-undo').hidden, false);
  state = 'key';
  await h.frame(A, 2000);
  assert.match(h.line(), /Brickset key/);
  assert.equal(h.q('.bw-cam-undo').hidden, true);
  assert.equal(h.q('.bw-cam-pic').hidden, true);
 }

 // Without createImageBitmap an Image reads the photo, and its address is revoked.
 {
  const h = harness({secure: false, bitmap: false});
  await h.open();
  h.sees = A;
  await h.photo();
  assert.deepEqual([h.reads[0].width, h.reads[0].height], [2000, 1000]);
  assert.deepEqual(h.revoked, ['blob:photo']);
  assert.equal(h.quantity(A), 1);
 }

 // The photo picker hides the page: the panel stays for its answer.
 {
  const h = harness({secure: false});
  await h.open();
  await h.q('.bw-cam-action').trigger();
  h.document.visibilityState = 'hidden';
  h.document.events.visibilitychange.forEach(fn => fn({}));
  assert.equal(h.isOpen(), true);
  h.sees = A;
  await h.photo();
  assert.equal(h.quantity(A), 1);
 }

 // The reader cannot be loaded: the camera stops, and Try again imports another address.
 for (const failure of ['failImports', 'failReads']) {
  const h = harness();
  h[failure] = 1;
  await h.open();
  await h.frame(A);
  assert.equal(h.message(), NO_READER, failure);
  assert.equal(h.q('.bw-cam-action').textContent, 'Try again');
  assert.equal(h.tracks[0].stopped, true);
  assert.equal(h.frames.size, 0);
  await h.q('.bw-cam-action').trigger();
  await h.frame(A);
  assert.equal(h.imports.at(-1), '/m.js?v=1&retry=1');
  assert.equal(h.reads.at(-1).reader, '/r.js?v=1&retry=1');
  assert.match(h.reads.at(-1).wasm, /[?&]retry=1$/);
  assert.equal(h.quantity(A), 1);
 }

 // Read-only and demo: no button, no camera request.
 for (const options of [{readOnly: true}, {demo: true}]) {
  const h = harness(options);
  assert.equal(h.session, undefined);
  assert.equal(h.q('.bw-cam-use'), null);
  assert.equal(h.asks.length, 0);
 }

 console.log('Brick Work camera scan runtime passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
