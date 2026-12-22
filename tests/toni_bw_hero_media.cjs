// Node test for static/web/toni/bw-hero-media.js (#1437 slice 1). Stubs only, no layout.
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');

class Node {
  constructor(attrs = {}) {
    this.events = {};
    this.dataset = {};
    this.attrs = {};
    this.hidden = false;
    this.disabled = false;
    this.textContent = '';
    this.children = [];
    this.parentElement = null;
    this.dispatched = [];
    Object.assign(this, attrs);
  }
  addEventListener(name, fn) { (this.events[name] ||= []).push(fn); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return Object.hasOwn(this.attrs, k) ? this.attrs[k] : null; }
  append(...nodes) { for (const n of nodes) { n.parentElement = this; this.children.push(n); } return this; }
  remove() {
    if (!this.parentElement) return;
    this.parentElement.children = this.parentElement.children.filter((c) => c !== this);
    this.parentElement = null;
  }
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
const camel = (s) => s.replace(/-([a-z])/g, (_, c) => c.toUpperCase());

function build({ with3d = false, withPicture = true, photos = 2 } = {}) {
  const root = new Node({ cls: 'bm-hero-right' });
  const stage = new Node({ cls: 'bm-stage' });
  const media = with3d ? '3d' : (withPicture ? 'picture' : 'photo');
  stage.dataset.bmMedia = media;
  const picture = new Node({ cls: 'bc-hero-picture', hidden: media !== 'picture' });
  if (withPicture) stage.append(picture);
  const panes = [];
  for (let i = 0; i < photos; i++) {
    const pane = new Node({ dataset: { bmPane: 'photo', bmIndex: String(i) } });
    const img = new Node({ tag: 'img', complete: false, naturalWidth: 0 });
    img.dataset.src = `/photo/${i}.jpg`;
    const chosen = media === 'photo' && i === 0;
    if (chosen) img.setAttribute('src', `/photo/${i}.jpg`); // the server renders the chosen photo with a src
    const status = new Node({ dataset: { bmPhotoStatus: '' }, hidden: !chosen });
    const error = new Node({ dataset: { bmPhotoError: '' }, hidden: true, textContent: 'This photo could not be loaded.' });
    pane.hidden = !chosen;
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
  if (with3d) add({ bmEntry: '3d' }, true);
  if (withPicture) add({ bmEntry: 'picture' }, !with3d);
  for (let i = 0; i < photos; i++) {
    add({ bmEntry: 'photo', bmIndex: String(i), bmText: i === 0 ? 'Front' : '', bmMeta: i === 0 ? `· photo 1 of ${photos}` : `Photo ${i + 1} of ${photos}` }, media === 'photo' && i === 0);
  }
  const modelGroup = new Node({ dataset: { bmGroup: 'model' }, hidden: !with3d });
  const pictureGroup = new Node({ dataset: { bmGroup: 'picture' }, hidden: with3d });
  const photoGroup = new Node({ dataset: { bmGroup: 'photo' }, hidden: media !== 'photo' });
  const captionText = new Node({ dataset: { bmCaptionText: '' } });
  const captionN = new Node({ dataset: { bmCaptionN: '' } });
  photoGroup.append(captionText, captionN);
  const row = new Node({ cls: 'bm-row' }).append(prev, strip, next);
  root.append(stage, row, modelGroup, pictureGroup, photoGroup);
  return { root, stage, row, picture, panes, strip, prev, next, entries, modelGroup, pictureGroup, photoGroup, captionText, captionN };
}

let doc, current;
function run(options, mutate) {
  current = build(options);
  if (mutate) mutate(current);
  doc = new Node();
  doc.querySelectorAll = (sel) => (sel === '[data-bm-media]' ? [current.stage] : current.root.querySelectorAll(sel));
  const context = {
    document: doc,
    window: { addEventListener() {} },
    CustomEvent: class { constructor(type, init = {}) { this.type = type; this.detail = init.detail; } },
  };
  vm.runInNewContext(fs.readFileSync('static/web/toni/bw-hero-media.js', 'utf8'), context);
  return current;
}

// 1. Arrow keys move the choice and the focus; the ends stop (no wrap); the row stays one tab stop.
{
  const h = run({});
  const [pic, p1, p2] = h.entries;
  assert.equal(h.stage.dataset.bmMedia, 'picture');
  assert.deepEqual(h.entries.map((e) => e.getAttribute('tabindex')), ['0', '-1', '-1']);
  const left = pic.fire('keydown', { key: 'ArrowLeft' });
  assert.equal(left.prevented, true);
  assert.equal(pic.getAttribute('aria-checked'), 'true', 'no wrap at the start');
  pic.fire('keydown', { key: 'ArrowRight' });
  assert.equal(p1.getAttribute('aria-checked'), 'true');
  assert.equal(doc.activeElement, p1);
  assert.deepEqual(h.entries.map((e) => e.getAttribute('tabindex')), ['-1', '0', '-1']);
  p1.fire('keydown', { key: 'ArrowRight' });
  assert.equal(doc.activeElement, p2);
  p2.fire('keydown', { key: 'ArrowRight' });
  assert.equal(p2.getAttribute('aria-checked'), 'true', 'no wrap at the end');
  assert.equal(doc.activeElement, p2);
  p2.fire('keydown', { key: 'Home' });
  assert.equal(pic.getAttribute('aria-checked'), 'true');
  pic.fire('keydown', { key: 'End' });
  assert.equal(p2.getAttribute('aria-checked'), 'true');
  p2.fire('keydown', { key: 'ArrowLeft' });
  assert.equal(p1.getAttribute('aria-checked'), 'true');
  assert.equal(pic.getAttribute('aria-checked'), 'false');
  const other = p1.fire('keydown', { key: 'a' });
  assert.equal(other.prevented, undefined);
}

// 2. Switching picture <-> photo sets data-bm-media, the hidden attributes, the groups, the caption and fires bm-media.
{
  const h = run({});
  const [pic, p1, p2] = h.entries;
  assert.equal(h.picture.hidden, false);
  assert.deepEqual(h.panes.map((p) => p.hidden), [true, true]);
  assert.equal(h.pictureGroup.hidden, false);
  assert.equal(h.photoGroup.hidden, true);
  assert.equal(h.stage.dispatched.length, 0, 'the first state is the server state, no event');
  p1.fire('click');
  assert.equal(h.stage.dataset.bmMedia, 'photo');
  assert.equal(h.picture.hidden, true);
  assert.deepEqual(h.panes.map((p) => p.hidden), [false, true]);
  assert.equal(h.pictureGroup.hidden, true);
  assert.equal(h.photoGroup.hidden, false);
  assert.equal(h.captionText.textContent, 'Front');
  assert.equal(h.captionN.textContent, '· photo 1 of 2');
  assert.equal(h.panes[0].img.getAttribute('src'), '/photo/0.jpg', 'a chosen photo starts loading');
  assert.equal(h.panes[0].dataset.bmState, 'loading');
  assert.equal(h.panes[0].status.hidden, false);
  assert.equal(h.stage.dispatched.length, 1);
  assert.equal(h.stage.dispatched[0].type, 'bm-media');
  assert.equal(h.stage.dispatched[0].detail.media, 'photo');
  p2.fire('click');
  assert.deepEqual(h.panes.map((p) => p.hidden), [true, false]);
  assert.equal(h.captionText.textContent, '');
  assert.equal(h.captionN.textContent, 'Photo 2 of 2');
  pic.fire('click');
  assert.equal(h.stage.dataset.bmMedia, 'picture');
  assert.equal(h.picture.hidden, false);
  assert.deepEqual(h.panes.map((p) => p.hidden), [true, true]);
  assert.equal(h.pictureGroup.hidden, false);
  assert.equal(h.photoGroup.hidden, true);
  assert.equal(h.stage.dispatched.length, 3);
  pic.fire('click');
  assert.equal(h.stage.dispatched.length, 3, 'choosing the chosen entry fires nothing');
}

// 3. A photo that fails to load shows its error text and keeps its entry; a loaded one clears the loading state.
{
  const h = run({});
  const [, p1, p2] = h.entries;
  p1.fire('click');
  h.panes[0].img.fire('error');
  assert.equal(h.panes[0].dataset.bmState, 'error');
  assert.equal(h.panes[0].error.hidden, false);
  assert.match(h.panes[0].error.textContent, /could not be loaded/);
  assert.equal(h.panes[0].status.hidden, true);
  assert.equal(h.entries.length, 3, 'the row keeps its entry');
  assert.equal(p1.getAttribute('aria-checked'), 'true');
  p2.fire('click');
  h.panes[1].img.fire('load');
  assert.equal(h.panes[1].dataset.bmState, 'loaded');
  assert.equal(h.panes[1].error.hidden, true);
  assert.equal(h.panes[1].status.hidden, true);
}

// 4. No catalogue picture: the first photo is chosen, there is no picture entry, the picture group stays as rendered.
{
  const h = run({ withPicture: false, photos: 2 });
  assert.equal(h.stage.dataset.bmMedia, 'photo');
  assert.equal(h.panes[0].hidden, false);
  assert.equal(h.panes[0].dataset.bmState, 'loading');
  h.entries[0].fire('keydown', { key: 'ArrowRight' });
  assert.equal(h.stage.dataset.bmMedia, 'photo');
  assert.deepEqual(h.panes.map((p) => p.hidden), [true, false]);
  assert.equal(h.panes[1].img.getAttribute('src'), '/photo/1.jpg');
  assert.equal(h.pictureGroup.hidden, false, 'without a picture entry the group is left as rendered');
  assert.equal(h.photoGroup.hidden, false);
}

// 5. Arrow buttons: shown only when the row overflows; they move the strip and disable at the ends.
{
  const fits = run({});
  assert.equal(fits.prev.hidden, true);
  assert.equal(fits.next.hidden, true);
  const over = run({}, (h) => { h.strip.scrollWidth = 400; h.strip.clientWidth = 200; });
  assert.equal(over.prev.hidden, false);
  assert.equal(over.next.hidden, false);
  assert.equal(over.prev.disabled, true);
  assert.equal(over.next.disabled, false);
  over.next.fire('click');
  assert.equal(over.strip.scrollLeft, 160);
  over.strip.scrollLeft = 200;
  over.strip.fire('scroll');
  assert.equal(over.next.disabled, true);
  assert.equal(over.prev.disabled, false);
}

// 6. Two next clicks in a row move the strip by two pages (no smooth scroll to leave a stale scrollLeft).
{
  const over = run({}, (h) => { h.strip.scrollWidth = 800; h.strip.clientWidth = 200; });
  over.next.fire('click');
  over.next.fire('click');
  assert.equal(over.strip.scrollLeft, 320);
  over.prev.fire('click');
  assert.equal(over.strip.scrollLeft, 160);
}

// 7. Stage with a 3d entry: choosing 3d sets data-bm-media '3d' and shows the model group; bm-media-request chooses 3d.
{
  const h = run({ with3d: true, withPicture: true, photos: 2 });
  const [e3d, pic, p1] = h.entries;
  assert.equal(h.stage.dataset.bmMedia, '3d');
  assert.equal(e3d.getAttribute('aria-checked'), 'true');
  assert.equal(h.modelGroup.hidden, false);
  assert.equal(h.pictureGroup.hidden, true);
  assert.equal(h.photoGroup.hidden, true);
  assert.equal(h.picture.hidden, true);
  assert.deepEqual(h.panes.map((p) => p.hidden), [true, true]);

  pic.fire('click');
  assert.equal(h.stage.dataset.bmMedia, 'picture');
  assert.equal(h.modelGroup.hidden, true);
  assert.equal(h.pictureGroup.hidden, false);
  assert.equal(h.picture.hidden, false);

  p1.fire('click');
  assert.equal(h.stage.dataset.bmMedia, 'photo');
  assert.equal(h.modelGroup.hidden, true);
  assert.equal(h.photoGroup.hidden, false);
  assert.equal(h.panes[0].hidden, false);

  h.stage.dispatchEvent({ type: 'bm-media-request' });
  assert.equal(h.stage.dataset.bmMedia, '3d');
  assert.equal(e3d.getAttribute('aria-checked'), 'true');
  assert.equal(h.modelGroup.hidden, false);
  assert.equal(h.pictureGroup.hidden, true);
  assert.equal(h.photoGroup.hidden, true);
  assert.equal(h.picture.hidden, false, 'picture stays visible until the model is ready');
  assert.deepEqual(h.panes.map((p) => p.hidden), [true, true]);
  const mediaCount = () => h.stage.dispatched.filter((e) => e.type === 'bm-media').length;
  const countAfter = mediaCount();
  h.stage.dispatchEvent({ type: 'bm-media-request' });
  assert.equal(mediaCount(), countAfter, 'requesting 3d when already chosen fires no bm-media');
}

// 8. bm-model-failed removes the 3d entry, picks the picture, and hides the row when one entry is left.
{
  const single = run({ with3d: true, withPicture: true, photos: 0 });
  const [, pic] = single.entries;
  single.stage.dispatchEvent({ type: 'bm-model-failed' });
  assert.equal(single.strip.querySelectorAll('[data-bm-entry]').length, 1);
  assert.equal(pic.getAttribute('aria-checked'), 'true');
  assert.equal(single.stage.dataset.bmMedia, 'picture');
  assert.equal(single.picture.hidden, false);
  assert.equal(single.pictureGroup.hidden, false);
  assert.equal(single.modelGroup.hidden, true);
  assert.equal(single.row.hidden, true, 'row hides when fewer than two entries remain');

  const multi = run({ with3d: true, withPicture: true, photos: 2 });
  const [, mPic, mP1] = multi.entries;
  multi.stage.dispatchEvent({ type: 'bm-model-failed' });
  assert.equal(multi.strip.querySelectorAll('[data-bm-entry]').length, 3);
  assert.equal(multi.row.hidden, false);
  assert.equal(mPic.getAttribute('aria-checked'), 'true');
  assert.equal(multi.stage.dataset.bmMedia, 'picture');
  mP1.fire('click');
  assert.equal(multi.stage.dataset.bmMedia, 'photo');
  assert.equal(multi.panes[0].hidden, false);
}

// 9. bm-model-ready hides the picture only while 3D is the chosen entry (the picture shows while the model loads).
{
  const h = run({ with3d: true, withPicture: true, photos: 1 });
  h.picture.hidden = false;
  h.stage.dispatchEvent({ type: 'bm-model-ready' });
  assert.equal(h.picture.hidden, true);
  const other = run({ with3d: true, withPicture: true, photos: 1 });
  other.entries[1].dispatchEvent({ type: 'click' });
  other.stage.dispatchEvent({ type: 'bm-model-ready' });
  assert.equal(other.picture.hidden, false, 'a chosen picture stays visible');
}

// 10. Choosing 3D before bm-model-ready keeps the picture visible; after bm-model-ready, picture -> 3D hides it.
{
  const h = run({ with3d: true, withPicture: true, photos: 1 });
  const [e3d, pic, p1] = h.entries;
  h.picture.hidden = false;
  pic.fire('click');
  e3d.fire('click');
  assert.equal(h.picture.hidden, false, '3D chosen before model ready keeps the picture visible');
  p1.fire('click');
  assert.equal(h.picture.hidden, true, 'choosing a photo hides the picture');
  e3d.fire('click');
  assert.equal(h.picture.hidden, false, 'photo -> 3D before model ready keeps the picture visible');
  h.stage.dispatchEvent({ type: 'bm-model-ready' });
  assert.equal(h.picture.hidden, true, 'bm-model-ready hides the picture when 3D is chosen');
  pic.fire('click');
  assert.equal(h.picture.hidden, false);
  e3d.fire('click');
  assert.equal(h.picture.hidden, true, 'picture -> 3D after model ready hides the picture');
}

console.log('toni_bw_hero_media: ok');
