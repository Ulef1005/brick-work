// Runtime test for photo error retry in static/web/toni/bw-hero-media.js (#1651 slice 4).
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');

const camel = (s) => s.replace(/-([a-z])/g, (_, c) => c.toUpperCase());

class Node {
  constructor(attrs = {}) {
    this.events = {};
    this.dataset = {};
    this.attrs = {};
    this.srcOps = [];
    this.hidden = false;
    this.disabled = false;
    this.textContent = '';
    this.children = [];
    this.parentElement = null;
    this.dispatched = [];
    Object.assign(this, attrs);
  }
  addEventListener(name, fn) { (this.events[name] ||= []).push(fn); }
  setAttribute(k, v) {
    this.attrs[k] = String(v);
    if (k === 'src') this.srcOps.push(['set', String(v)]);
  }
  getAttribute(k) { return Object.hasOwn(this.attrs, k) ? this.attrs[k] : null; }
  removeAttribute(k) {
    delete this.attrs[k];
    if (k === 'src') this.srcOps.push(['remove']);
  }
  append(...nodes) { for (const n of nodes) { n.parentElement = this; this.children.push(n); } return this; }
  closest(sel) { return this.cls === sel.slice(1) ? this : this.parentElement && this.parentElement.closest ? this.parentElement.closest(sel) : null; }
  all() { return this.children.flatMap((n) => [n, ...n.all()]); }
  matches(sel) {
    let m;
    if ((m = sel.match(/^\[data-([a-z-]+)="([^"]*)"\]$/))) return this.dataset[camel(m[1])] === m[2];
    if ((m = sel.match(/^\[data-([a-z-]+)\]$/))) return Object.hasOwn(this.dataset, camel(m[1]));
    if (sel.startsWith('.')) return this.cls === sel.slice(1);
    if (sel === 'img') return this.tag === 'img';
    return false;
  }
  querySelectorAll(sel) { return this.all().filter((n) => n.matches(sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  focus() { this.focused = true; doc.activeElement = this; }
  dispatchEvent(ev) {
    this.dispatched.push(ev);
    for (const fn of this.events[ev.type] || []) fn(ev);
    return true;
  }
  fire(name, extra = {}) {
    const ev = { type: name, target: this, preventDefault() { this.prevented = true; }, ...extra };
    for (const fn of this.events[name] || []) fn(ev);
    return ev;
  }
}

function build({ photos = 2 } = {}) {
  const root = new Node({ cls: 'bm-hero-right' });
  const stage = new Node({ cls: 'bm-stage' });
  stage.dataset.bmMedia = 'picture';
  const picture = new Node({ cls: 'bc-hero-picture', hidden: false });
  stage.append(picture);
  const panes = [];
  for (let i = 0; i < photos; i++) {
    const pane = new Node({ dataset: { bmPane: 'photo', bmIndex: String(i) }, hidden: true });
    const img = new Node({ tag: 'img', complete: false, naturalWidth: 0 });
    img.dataset.src = `/photo/${i}.jpg`;
    const status = new Node({ dataset: { bmPhotoStatus: '' }, hidden: true });
    const error = new Node({ dataset: { bmPhotoError: '' }, hidden: true, textContent: 'This photo could not be loaded.' });
    pane.append(img, status, error);
    pane.img = img; pane.status = status; pane.error = error;
    stage.append(pane);
    panes.push(pane);
  }
  const strip = new Node({ dataset: { bmStrip: '' }, scrollWidth: 100, clientWidth: 100, scrollLeft: 0 });
  const prev = new Node({ dataset: { bmRowPrev: '' }, hidden: true });
  const next = new Node({ dataset: { bmRowNext: '' }, hidden: true });
  const entries = [];
  const add = (dataset, checked) => {
    const e = new Node({ dataset });
    e.setAttribute('aria-checked', checked ? 'true' : 'false');
    e.setAttribute('tabindex', checked ? '0' : '-1');
    strip.append(e);
    entries.push(e);
  };
  add({ bmEntry: 'picture' }, true);
  for (let i = 0; i < photos; i++) {
    add({ bmEntry: 'photo', bmIndex: String(i), bmText: i === 0 ? 'Front' : '', bmMeta: `Photo ${i + 1} of ${photos}` }, false);
  }
  const pictureGroup = new Node({ dataset: { bmGroup: 'picture' }, hidden: false });
  const photoGroup = new Node({ dataset: { bmGroup: 'photo' }, hidden: true });
  const captionText = new Node({ dataset: { bmCaptionText: '' } });
  const captionN = new Node({ dataset: { bmCaptionN: '' } });
  photoGroup.append(captionText, captionN);
  const row = new Node({ cls: 'bm-row' }).append(prev, strip, next);
  root.append(stage, row, pictureGroup, photoGroup);
  return { root, stage, row, picture, panes, strip, prev, next, entries, pictureGroup, photoGroup, captionText, captionN };
}

let doc;
function run() {
  const h = build({ photos: 2 });
  doc = new Node();
  doc.querySelectorAll = (sel) => (sel === '[data-bm-media]' ? [h.stage] : []);
  const context = {
    document: doc,
    window: { addEventListener() {} },
    CustomEvent: class { constructor(type, init = {}) { this.type = type; this.detail = init.detail; } },
  };
  vm.runInNewContext(fs.readFileSync('static/web/toni/bw-hero-media.js', 'utf8'), context);
  return h;
}

// 1. Choosing photo 1 after an error retries via switching away and back.
{
  const h = run();
  const [pic, p1] = h.entries;
  const pane = h.panes[0];
  const img = pane.img;

  p1.fire('click');
  assert.equal(pane.dataset.bmState, 'loading');
  assert.equal(img.getAttribute('src'), '/photo/0.jpg');
  assert.equal(pane.status.hidden, false);
  assert.equal(pane.error.hidden, true);
  assert.deepEqual(img.srcOps, [['set', '/photo/0.jpg']]);

  img.complete = true;
  img.naturalWidth = 0;
  img.fire('error');
  assert.equal(pane.dataset.bmState, 'error');
  assert.equal(pane.status.hidden, true);
  assert.equal(pane.error.hidden, false);

  img.srcOps.length = 0;
  pic.fire('click');
  assert.equal(h.stage.dataset.bmMedia, 'picture');
  assert.equal(pane.hidden, true);

  p1.fire('click');
  assert.equal(h.stage.dataset.bmMedia, 'photo');
  assert.equal(pane.hidden, false);
  assert.equal(pane.dataset.bmState, 'loading', 're-selecting an errored photo retries loading');
  assert.equal(img.getAttribute('src'), '/photo/0.jpg');
  assert.deepEqual(img.srcOps, [['remove'], ['set', '/photo/0.jpg']]);
  assert.equal(pane.status.hidden, false);
  assert.equal(pane.error.hidden, true);

  img.fire('load');
  assert.equal(pane.dataset.bmState, 'loaded');
  assert.equal(pane.status.hidden, true);
  assert.equal(pane.error.hidden, true);
}

// 2. Clicking the already chosen photo entry while it shows an error also retries; loaded stays final.
{
  const h = run();
  const [, p1] = h.entries;
  const pane = h.panes[0];
  const img = pane.img;

  p1.fire('click');
  img.complete = true;
  img.naturalWidth = 0;
  img.fire('error');
  assert.equal(pane.dataset.bmState, 'error');

  img.srcOps.length = 0;
  p1.fire('click');
  assert.equal(pane.dataset.bmState, 'loading', 'clicking the active errored photo retries loading');
  assert.equal(img.getAttribute('src'), '/photo/0.jpg');
  assert.deepEqual(img.srcOps, [['remove'], ['set', '/photo/0.jpg']]);
  assert.equal(pane.status.hidden, false);
  assert.equal(pane.error.hidden, true);

  img.naturalWidth = 100;
  img.fire('load');
  assert.equal(pane.dataset.bmState, 'loaded');
  assert.equal(pane.status.hidden, true);
  assert.equal(pane.error.hidden, true);

  img.srcOps.length = 0;
  p1.fire('click');
  assert.equal(pane.dataset.bmState, 'loaded', 'a loaded photo stays loaded');
  assert.deepEqual(img.srcOps, []);
}

console.log('toni_bw_hero_photo_retry_runtime: ok');
