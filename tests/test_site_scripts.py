"""Behaviour tests for videos.js, home.js and home-viewer.js run in Node with a tiny DOM."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts import build_test_site
from tests import rendered

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / 'scripts' / 'site'
VIDEOS_JS = SITE / 'videos' / 'videos.js'
HOME_JS = SITE / 'home.js'
HOME_VIEWER_JS = SITE / 'home-viewer.js'
VIEWER3D_JS = SITE / 'viewer3d.js'


def run_node(args, *, cwd):
    node = rendered.need_node()
    result = subprocess.run([node, *args], cwd=cwd, capture_output=True, text=True)
    if result.returncode != 0:
        pytest.fail(
            f'node exited with {result.returncode}\n'
            f'--- stdout ---\n{result.stdout}\n'
            f'--- stderr ---\n{result.stderr}',
            pytrace=False,
        )


# ---------------------------------------------------------------- videos.js

VIDEOS_HARNESS = r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const scriptPath = process.argv[2];
const mode = process.argv[3];

function matches(node, selector) {
  if (selector === 'a[data-story-yt]') {
    return node.tagName === 'A' && Object.prototype.hasOwnProperty.call(node.dataset, 'storyYt');
  }
  if (selector.startsWith('.')) return node.classList.contains(selector.slice(1));
  return node.tagName === selector.toUpperCase();
}

const focusedElements = [];

class ClassList {
  constructor() { this.set = new Set(); }
  add(...names) { for (const name of names) if (name) this.set.add(name); }
  remove(...names) { for (const name of names) this.set.delete(name); }
  contains(name) { return this.set.has(name); }
}

class Element {
  constructor(tagName) {
    this.tagName = tagName.toUpperCase();
    this.dataset = {};
    this.classList = new ClassList();
    this.children = [];
    this.parent = null;
    this.textContent = '';
    this.focused = null;
    this.src = '';
    this.title = '';
    this.allow = '';
    this.allowFullscreen = false;
    this.referrerPolicy = '';
  }
  get className() { return [...this.classList.set].join(' '); }
  set className(value) {
    this.classList.set.clear();
    for (const part of String(value || '').split(/\s+/)) {
      if (part) this.classList.set.add(part);
    }
  }
  set innerHTML(_value) {
    throw new Error('innerHTML must not be used');
  }
  append(...nodes) {
    for (const node of nodes) {
      node.remove();
      node.parent = this;
      this.children.push(node);
    }
  }
  remove() {
    if (!this.parent) return;
    const index = this.parent.children.indexOf(this);
    if (index >= 0) this.parent.children.splice(index, 1);
    this.parent = null;
  }
  replaceWith(other) {
    assert.ok(this.parent, 'replaceWith called on detached node');
    other.remove();
    const index = this.parent.children.indexOf(this);
    this.parent.children[index] = other;
    other.parent = this.parent;
    this.parent = null;
  }
  closest(selector) {
    let cur = this;
    while (cur) {
      if (matches(cur, selector)) return cur;
      cur = cur.parent;
    }
    return null;
  }
  querySelector(selector) {
    for (const child of this.children) {
      if (matches(child, selector)) return child;
      const found = child.querySelector(selector);
      if (found) return found;
    }
    return null;
  }
  querySelectorAll(selector) {
    const out = [];
    for (const child of this.children) {
      if (matches(child, selector)) out.push(child);
      out.push(...child.querySelectorAll(selector));
    }
    return out;
  }
  cloneNode(deep) {
    const copy = new Element(this.tagName);
    copy.className = this.className;
    copy.dataset = { ...this.dataset };
    copy.textContent = this.textContent;
    if (deep) {
      for (const child of this.children) {
        copy.append(child.cloneNode(true));
      }
    }
    return copy;
  }
  focus(options) {
    this.focused = options;
    focusedElements.push(this);
  }
}

function makeCard(id, title) {
  const link = new Element('a');
  link.className = 'vd-v';
  link.dataset.storyYt = id;
  link.dataset.storyTitle = title;
  const words = new Element('b');
  words.textContent = title;
  const playSign = new Element('span');
  playSign.className = 'vd-play';
  playSign.textContent = 'Play';
  words.append(playSign);
  link.append(words);
  return { link, words, playSign };
}

const root = new Element('div');
const card1 = makeCard('abc-DEF_123', '<b>x</b>');
const card2 = makeCard('xyz-987_654', 'Second video');
const outside = new Element('p');
root.append(card1.link, card2.link, outside);

const docListeners = new Map();
const document = {
  createElement: (tag) => new Element(tag),
  addEventListener(type, fn) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
};

function click(target, extra = {}) {
  let prevented = 0;
  const event = {
    button: 0,
    metaKey: false,
    ctrlKey: false,
    shiftKey: false,
    altKey: false,
    ...extra,
    target,
    preventDefault() { prevented += 1; },
  };
  for (const fn of docListeners.get('click') || []) fn(event);
  return prevented;
}

function assertFocusPreventScroll(frame) {
  assert.equal(typeof frame.focused, 'object');
  assert.notEqual(frame.focused, null);
  assert.deepEqual({ ...frame.focused }, { preventScroll: true });
}

vm.runInNewContext(fs.readFileSync(scriptPath, 'utf8'), { document }, { filename: scriptPath });

// Before any press there is no iframe.
assert.equal(root.querySelectorAll('iframe').length, 0);

if (mode === 'plain') {
  assert.equal(click(card1.playSign), 1);
  const frames = root.querySelectorAll('iframe');
  assert.equal(frames.length, 1);
  const frame = frames[0];
  assert.match(frame.src, /^https:\/\/www\.youtube-nocookie\.com\/embed\/abc-DEF_123\?autoplay=1/);
  assert.equal(frame.title, '<b>x</b>');
  assert.equal(frame.children.length, 0);
  assert.equal(frame.allowFullscreen, true);
  assert.equal(frame.referrerPolicy, 'strict-origin-when-cross-origin');
  assertFocusPreventScroll(frame);
  assert.equal(focusedElements[focusedElements.length - 1], frame);
  const box = root.children[0];
  assert.equal(box.tagName, 'DIV');
  assert.equal(box.children.length, 2);
  assert.equal(box.children[0], frame);
  assert.equal(box.children[1].tagName, 'B');
  assert.equal(box.children[1].textContent, '<b>x</b>');
  assert.equal(box.children[1].children.length, 0);
} else if (mode === 'modifiers') {
  const cases = [
    { metaKey: true },
    { ctrlKey: true },
    { shiftKey: true },
    { altKey: true },
    { button: 1 },
    { button: 2 },
  ];
  for (const extra of cases) {
    assert.equal(click(card1.link, extra), 0, JSON.stringify(extra));
    assert.equal(root.querySelectorAll('iframe').length, 0, JSON.stringify(extra));
    assert.equal(root.children[0], card1.link, JSON.stringify(extra));
  }
} else if (mode === 'switch') {
  assert.equal(click(card1.link), 1);
  assert.equal(root.querySelectorAll('iframe').length, 1);
  const box1 = root.children[0];
  assert.equal(box1.tagName, 'DIV');

  assert.equal(click(outside), 0);
  assert.equal(root.children[0], box1);
  assert.equal(root.children[1], card2.link);
  assert.equal(root.querySelectorAll('iframe').length, 1);

  assert.equal(click(card2.link), 1);
  assert.equal(root.children[0], card1.link);
  assert.equal(root.children[1].tagName, 'DIV');
  const frames = root.querySelectorAll('iframe');
  assert.equal(frames.length, 1);
  assert.match(frames[0].src, /^https:\/\/www\.youtube-nocookie\.com\/embed\/xyz-987_654\?autoplay=1/);
  assert.equal(frames[0].title, 'Second video');
  assertFocusPreventScroll(frames[0]);
} else {
  throw new Error(`unknown mode: ${mode}`);
}
'''


@pytest.mark.parametrize('mode', ['plain', 'modifiers', 'switch'])
def test_videos_script(tmp_path, mode):
    harness = tmp_path / 'videos_harness.cjs'
    harness.write_text(VIDEOS_HARNESS, encoding='utf-8')
    run_node([str(harness), str(VIDEOS_JS), mode], cwd=tmp_path)


# ---------------------------------------------------------------- home.js

FAKE_HOME_VIEWER_JS = r'''
globalThis.__fakeViewer.moduleLoads += 1;

export function stage(canvas, options) {
  const ctrl = globalThis.__fakeViewer;
  ctrl.stageCalls.push({ canvas, options });
  if (ctrl.throwInStage) {
    throw new Error('WebGL unavailable');
  }
  const viewer = {
    disposed: false,
    colours: [],
    showCalls: [],
    show(url) {
      viewer.showCalls.push(url);
      return ctrl.onShow(url);
    },
    colour(hex) {
      viewer.colours.push(hex);
    },
    dispose() {
      viewer.disposed = true;
    },
  };
  ctrl.viewer = viewer;
  return viewer;
}
'''

HOME_HARNESS = r'''
import assert from 'node:assert/strict';

const scenario = process.argv[2];

class ClassList {
  constructor() { this.set = new Set(); }
  add(...names) { for (const name of names) if (name) this.set.add(name); }
  remove(...names) { for (const name of names) this.set.delete(name); }
  contains(name) { return this.set.has(name); }
}

function matches(node, selector) {
  if (selector.startsWith('.')) return node.classList.contains(selector.slice(1));
  if (selector.startsWith('#')) return node.id === selector.slice(1);
  return node.tagName === selector.toUpperCase();
}

class Element {
  constructor(tagName) {
    this.tagName = tagName.toUpperCase();
    this.id = '';
    this.children = [];
    this.parent = null;
    this.dataset = {};
    this.classList = new ClassList();
    this.attributes = {};
    this.listeners = new Map();
    this.styles = new Map();
    this.style = {
      setProperty: (k, v) => { this.styles.set(k, v); },
    };
    this.hidden = false;
    this.tabIndex = 0;
    this.textContent = '';
    this.type = '';
    this.src = '';
    this.alt = '';
  }
  get className() { return [...this.classList.set].join(' '); }
  set className(value) {
    this.classList.set.clear();
    for (const part of String(value || '').split(/\s+/)) {
      if (part) this.classList.set.add(part);
    }
  }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(fn);
  }
  click() {
    for (const fn of [...(this.listeners.get('click') || [])]) fn({ target: this });
  }
  append(...nodes) {
    for (const node of nodes) {
      node.remove();
      node.parent = this;
      this.children.push(node);
    }
  }
  after(...nodes) {
    assert.ok(this.parent, 'after called on detached node');
    let index = this.parent.children.indexOf(this) + 1;
    for (const node of nodes) {
      node.remove();
      node.parent = this.parent;
      this.parent.children.splice(index, 0, node);
      index += 1;
    }
  }
  remove() {
    if (!this.parent) return;
    const index = this.parent.children.indexOf(this);
    if (index >= 0) this.parent.children.splice(index, 1);
    this.parent = null;
  }
  replaceWith(other) {
    assert.ok(this.parent, 'replaceWith called on detached node');
    other.remove();
    const index = this.parent.children.indexOf(this);
    this.parent.children[index] = other;
    other.parent = this.parent;
    this.parent = null;
  }
  querySelector(selector) {
    for (const child of this.children) {
      if (matches(child, selector)) return child;
      const found = child.querySelector(selector);
      if (found) return found;
    }
    return null;
  }
  querySelectorAll(selector) {
    const out = [];
    for (const child of this.children) {
      if (matches(child, selector)) out.push(child);
      out.push(...child.querySelectorAll(selector));
    }
    return out;
  }
  decode() {
    decodeCalls += 1;
    if (globalThis.__decodeHook) return globalThis.__decodeHook(this);
    return Promise.resolve();
  }
}

let decodeCalls = 0;

function makeMediaQuery(initial = false) {
  const listeners = new Map();
  const mq = {
    matches: initial,
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
    set(value) {
      mq.matches = value;
      for (const fn of [...(listeners.get('change') || [])]) fn({ matches: value });
    },
    listenerCount(type = 'change') {
      return listeners.get(type)?.size || 0;
    },
  };
  return mq;
}

const PARTS = [
  { n: '3001', t: 'Brick 2 x 4' },
  { n: '3002', t: 'Brick 2 x 3' },
  { n: '3003', t: 'Brick 2 x 2' },
];

const root = new Element('main');
const castle = new Element('div');
castle.className = 'hm-castle';
const firstCastle = new Element('img');
firstCastle.src = 'https://example.test/life-of-a-set/s00.webp';
castle.append(firstCastle);
root.append(castle);

const partsSection = new Element('section');
partsSection.id = 'parts';
const stageEl = new Element('div');
stageEl.className = 'hm-stage';
const stillImg = new Element('img');
stillImg.id = 'hm-part-still';
stillImg.src = `https://example.test/assets/parts/${PARTS[0].n}.webp`;
stillImg.alt = PARTS[0].t;
stageEl.append(stillImg);

const ptEl = new Element('b');
ptEl.id = 'hm-pt';
ptEl.textContent = PARTS[0].t;
const pnEl = new Element('span');
pnEl.id = 'hm-pn';
pnEl.textContent = PARTS[0].n;
const liveEl = new Element('p');
liveEl.id = 'hm-part-live';

const swatches = new Element('div');
swatches.className = 'hm-sw';
swatches.hidden = true;
const sw = new Element('span');
sw.className = 'hm-s';
sw.dataset.c = '#C91A09';
sw.dataset.label = 'Red';
swatches.append(sw);

const wall = new Element('div');
wall.className = 'hm-wall';
for (const part of PARTS) {
  const tile = new Element('div');
  tile.className = 'hm-t';
  tile.dataset.n = part.n;
  tile.dataset.t = part.t;
  const img = new Element('img');
  img.src = `https://example.test/assets/parts/${part.n}.webp`;
  img.alt = part.t;
  tile.append(img);
  wall.append(tile);
}

partsSection.append(stageEl, ptEl, pnEl, liveEl, swatches, wall);
root.append(partsSection);

const loadListeners = [];
const observers = [];
const docListeners = new Map();

class FakeIntersectionObserver {
  constructor(callback, options) {
    this.callback = callback;
    this.options = options;
    this.observed = [];
    this.disconnected = false;
    observers.push(this);
  }
  observe(target) { this.observed.push(target); }
  disconnect() { this.disconnected = true; }
  fire(entries) { this.callback(entries, this); }
}

const timers = [];
const mediaQuery = makeMediaQuery(scenario === 'castle_reduced_at_load');

globalThis.window = globalThis;
globalThis.IntersectionObserver = FakeIntersectionObserver;
globalThis.matchMedia = () => mediaQuery;
globalThis.setTimeout = (fn, ms) => {
  const timer = { fn, ms };
  timers.push(timer);
  return timer;
};
function runNextTimer() {
  assert.ok(timers.length > 0, 'expected a pending timer');
  const { fn } = timers.shift();
  fn();
}
globalThis.addEventListener = (type, fn) => {
  if (type === 'load') loadListeners.push(fn);
};
globalThis.document = {
  readyState: scenario === 'complete' ? 'complete' : 'loading',
  activeElement: null,
  createElement: (tag) => new Element(tag),
  getElementById: (id) => root.querySelector(`#${id}`),
  querySelector: (sel) => root.querySelector(sel),
  addEventListener: (type, fn) => {
    if (!docListeners.has(type)) docListeners.set(type, new Set());
    docListeners.get(type).add(fn);
  },
};

function fireLoad() {
  for (const fn of loadListeners.splice(0)) fn({});
}

async function flush(turns = 12) {
  for (let i = 0; i < turns; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

function tiles() {
  return wall.querySelectorAll('.hm-t');
}

function assertLabels(with3D) {
  const btns = tiles();
  assert.equal(btns.length, PARTS.length);
  PARTS.forEach((part, index) => {
    const expected = with3D ? `Show ${part.t} in 3D` : `Show ${part.t}`;
    assert.equal(btns[index].getAttribute('aria-label'), expected);
  });
}

function assertStill(index, announced) {
  const part = PARTS[index];
  assert.equal(stillImg.src, `https://example.test/assets/parts/${part.n}.webp`);
  assert.equal(stillImg.alt, part.t);
  assert.equal(ptEl.textContent, part.t);
  assert.equal(pnEl.textContent, part.n);
  if (announced) assert.equal(liveEl.textContent, part.t);
  tiles().forEach((btn, i) => {
    assert.equal(btn.getAttribute('aria-pressed'), i === index ? 'true' : 'false');
  });
}

function assert3DGone() {
  assert.equal(document.getElementById('hm-part'), null);
  assert.equal(stageEl.querySelector('canvas'), null);
  assert.equal(document.getElementById('hm-part-help'), null);
  assert.equal(swatches.hidden, true);
  assert.equal(stageEl.classList.contains('hm-3d-ready'), false);
  assertLabels(false);
}

globalThis.__fakeViewer = {
  moduleLoads: 0,
  stageCalls: [],
  throwInStage: scenario === 'stage_throws',
  viewer: null,
  onShow: async () => 'shown',
};

await import('./home.js');

// Tiles are upgraded to buttons immediately, with the first pressed.
for (const btn of tiles()) {
  assert.equal(btn.tagName, 'BUTTON');
  assert.equal(btn.type, 'button');
}
assertLabels(true);
assertStill(0, false);
assert.equal(globalThis.__fakeViewer.moduleLoads, 0);

if (scenario === 'loading') {
  assert.equal(observers.length, 0);
  fireLoad();
  assert.equal(observers.length, 1);
  const obs = observers[0];
  assert.deepEqual(obs.observed, [partsSection]);
  const margin = obs.options?.rootMargin;
  assert.ok(margin === undefined || margin === '0' || margin === '0px', `unexpected rootMargin: ${margin}`);

  obs.fire([{ isIntersecting: true, intersectionRatio: 0 }]);
  await flush();
  assert.equal(obs.disconnected, false);
  assert.equal(globalThis.__fakeViewer.moduleLoads, 0);

  obs.fire([{ isIntersecting: true, intersectionRatio: 0.01 }]);
  await flush();
  assert.equal(obs.disconnected, true);
  assert.equal(globalThis.__fakeViewer.moduleLoads, 1);
  assert.equal(globalThis.__fakeViewer.stageCalls[0].options.still, mediaQuery);
  assert.equal(stageEl.classList.contains('hm-3d-ready'), true);
  assert.equal(swatches.hidden, false);
  assert.equal(document.getElementById('hm-part').tabIndex, 0);
} else if (scenario === 'complete') {
  assert.equal(observers.length, 1);
  const obs = observers[0];
  const margin = obs.options?.rootMargin;
  assert.ok(margin === undefined || margin === '0' || margin === '0px', `unexpected rootMargin: ${margin}`);
  assert.equal(globalThis.__fakeViewer.moduleLoads, 0);
} else if (scenario === 'pick') {
  fireLoad();
  observers[0].fire([{ isIntersecting: true, intersectionRatio: 0.01 }]);
  await flush();
  assert.equal(globalThis.__fakeViewer.stageCalls[0].options.still, mediaQuery);
  assert.equal(stageEl.classList.contains('hm-3d-ready'), true);
  tiles()[1].click();
  await flush();
  assertStill(1, true);
  assert.equal(stageEl.classList.contains('hm-3d-ready'), true);
  assert.match(globalThis.__fakeViewer.viewer.showCalls.at(-1), /\/3002\.glb$/);
} else if (scenario === 'first_glb_fails') {
  const ctrl = globalThis.__fakeViewer;
  const first = deferred();
  ctrl.onShow = (url) => (url.endsWith('/3001.glb') ? first.promise : Promise.resolve('shown'));
  fireLoad();
  observers[0].fire([{ isIntersecting: true, intersectionRatio: 0.01 }]);
  await flush();
  assert.equal(ctrl.stageCalls[0].options.still, mediaQuery);
  assert.equal(swatches.hidden, true);

  first.reject(new Error('missing 3001'));
  await flush();
  assert.equal(stageEl.classList.contains('hm-3d-ready'), false);
  assertStill(0, false);
  assert.equal(ctrl.viewer.disposed, false);
  assert.ok(document.getElementById('hm-part'));
  assert.equal(swatches.hidden, true);
  assertLabels(true);

  tiles()[1].click();
  await flush();
  assertStill(1, true);
  assert.equal(stageEl.classList.contains('hm-3d-ready'), true);
  assert.equal(swatches.hidden, false);
  assert.equal(document.getElementById('hm-part').tabIndex, 0);
} else if (scenario === 'later_and_stale_glb_fail') {
  const ctrl = globalThis.__fakeViewer;
  const stale = deferred();
  let mode = 'ok';
  ctrl.onShow = (url) => {
    if (mode === 'fail2' && url.endsWith('/3002.glb')) return Promise.reject(new Error('missing 3002'));
    if (mode === 'stale2' && url.endsWith('/3002.glb')) return stale.promise;
    return Promise.resolve('shown');
  };
  fireLoad();
  observers[0].fire([{ isIntersecting: true, intersectionRatio: 0.01 }]);
  await flush();
  assert.equal(ctrl.stageCalls[0].options.still, mediaQuery);
  assert.equal(stageEl.classList.contains('hm-3d-ready'), true);
  assert.equal(swatches.hidden, false);

  mode = 'fail2';
  tiles()[1].click();
  await flush();
  assert.equal(stageEl.classList.contains('hm-3d-ready'), false);
  assertStill(1, true);
  assert.equal(ctrl.viewer.disposed, false);
  assert.ok(document.getElementById('hm-part'));
  assert.equal(swatches.hidden, true);
  assertLabels(true);

  mode = 'ok';
  tiles()[2].click();
  await flush();
  assertStill(2, true);
  assert.equal(stageEl.classList.contains('hm-3d-ready'), true);
  assert.equal(swatches.hidden, false);

  // Older pick fails late: must not disturb the current part, hm-3d-ready or swatches.
  mode = 'stale2';
  tiles()[1].click();
  await flush();
  assert.equal(swatches.hidden, false);
  mode = 'ok';
  tiles()[2].click();
  await flush();
  assertStill(2, true);
  assert.equal(stageEl.classList.contains('hm-3d-ready'), true);
  assert.equal(swatches.hidden, false);
  assert.equal(document.getElementById('hm-part').tabIndex, 0);

  stale.reject(new Error('late failure'));
  await flush();
  assertStill(2, true);
  assert.equal(stageEl.classList.contains('hm-3d-ready'), true);
  assert.equal(swatches.hidden, false);
  assert.equal(document.getElementById('hm-part').tabIndex, 0);
  assert.equal(ctrl.viewer.disposed, false);
} else if (scenario === 'missing' || scenario === 'stage_throws') {
  fireLoad();
  observers[0].fire([{ isIntersecting: true, intersectionRatio: 0.01 }]);
  await flush();
  if (scenario === 'stage_throws') {
    assert.equal(globalThis.__fakeViewer.stageCalls[0].options.still, mediaQuery);
  }
  assert3DGone();
  tiles()[1].click();
  await flush();
  assertStill(1, true);
  assert3DGone();
} else if (scenario === 'context_lost') {
  fireLoad();
  observers[0].fire([{ isIntersecting: true, intersectionRatio: 0.01 }]);
  await flush();
  assert.equal(globalThis.__fakeViewer.stageCalls[0].options.still, mediaQuery);
  assert.equal(stageEl.classList.contains('hm-3d-ready'), true);
  assert.equal(swatches.hidden, false);
  const viewer = globalThis.__fakeViewer.viewer;
  globalThis.__fakeViewer.stageCalls[0].options.onLost();
  assert.equal(viewer.disposed, true);
  assert3DGone();
  const callsBefore = viewer.showCalls.length;
  tiles()[2].click();
  await flush();
  assertStill(2, true);
  assert3DGone();
  assert.equal(viewer.showCalls.length, callsBefore);
} else if (scenario === 'castle_animates') {
  fireLoad();
  await flush();
  assert.equal(castle.children.length, 8);
  assert.equal(castle.children[0], firstCastle);
  assert.equal(firstCastle.style.opacity, '0');
  assert.equal(castle.children[7].style.opacity, '1');
  let steps = 0;
  while (timers.length > 0 && steps < 20) {
    runNextTimer();
    steps += 1;
  }
  assert.equal(timers.length, 0);
  assert.equal(steps, 7);
  assert.equal(firstCastle.style.opacity, '1');
  for (const img of castle.children.slice(1)) {
    assert.equal(img.style.opacity, '0');
  }
} else if (scenario === 'castle_reduced_mid_animation') {
  fireLoad();
  await flush();
  assert.equal(castle.children.length, 8);
  assert.equal(timers.length, 1);
  mediaQuery.set(true);
  runNextTimer();
  assert.equal(timers.length, 0);
  assert.equal(firstCastle.style.opacity, '1');
  for (const img of castle.children.slice(1)) {
    assert.equal(img.style.opacity, '0');
  }
} else if (scenario === 'castle_reduced_at_load') {
  fireLoad();
  await flush();
  assert.equal(decodeCalls, 0);
  assert.equal(castle.children.length, 1);
  assert.equal(castle.children[0], firstCastle);
  assert.equal(timers.length, 0);
} else if (scenario === 'castle_reduced_during_decode') {
  const gate = deferred();
  globalThis.__decodeHook = () => gate.promise;
  fireLoad();
  await flush();
  assert.ok(decodeCalls > 0);
  assert.equal(castle.children.length, 1);
  mediaQuery.set(true);
  gate.resolve();
  await flush();
  assert.equal(castle.children.length, 1);
  assert.equal(castle.children[0], firstCastle);
  assert.equal(timers.length, 0);
} else {
  throw new Error(`unknown scenario: ${scenario}`);
}
'''


def _run_home_scenario(tmp_path, scenario, with_viewer=True):
    work = tmp_path / scenario
    work.mkdir()
    (work / 'package.json').write_text('{"type": "module"}\n', encoding='utf-8')
    shutil.copy(HOME_JS, work / 'home.js')
    if with_viewer:
        (work / 'home-viewer.js').write_text(FAKE_HOME_VIEWER_JS, encoding='utf-8')
    harness = work / 'harness.mjs'
    harness.write_text(HOME_HARNESS, encoding='utf-8')
    run_node([str(harness), scenario], cwd=work)


@pytest.mark.parametrize('scenario', [
    'loading',
    'complete',
    'pick',
    'first_glb_fails',
    'later_and_stale_glb_fail',
    'stage_throws',
    'context_lost',
    'castle_animates',
    'castle_reduced_mid_animation',
    'castle_reduced_at_load',
    'castle_reduced_during_decode',
])
def test_home_script(tmp_path, scenario):
    _run_home_scenario(tmp_path, scenario, with_viewer=True)


def test_home_script_missing_viewer(tmp_path):
    _run_home_scenario(tmp_path, 'missing', with_viewer=False)


# ---------------------------------------------------------------- site.js: the header's phone menu

SITE_MENU_HARNESS = r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const scriptPath = process.argv[2];
const mode = process.argv[3];

let focused = 0;
const summary = { focus() { focused += 1; } };
const link = { closest: (selector) => (selector === 'a' ? link : null) };
const label = { closest: () => null };
const menuListeners = {};
const menu = {
  open: true,
  querySelector: (selector) => (selector === 'summary' ? summary : null),
  addEventListener: (type, fn) => { menuListeners[type] = fn; },
  contains: (node) => node === summary || node === link,
};
const docListeners = {};
const classes = new Set();
const document = {
  documentElement: { hasAttribute: (name) => name === 'data-theme-fixed', classList: { add: (name) => classes.add(name) } },
  activeElement: null,
  querySelector: (selector) => (selector === '.hm-menu' && mode !== 'no_menu' ? menu : null),
  querySelectorAll: () => [],
  addEventListener: (type, fn) => { docListeners[type] = fn; },
};

vm.runInNewContext(fs.readFileSync(scriptPath, 'utf8'), { document }, { filename: scriptPath });
assert.equal(classes.has('js'), true);

if (mode === 'no_menu') {
  assert.equal(docListeners.keydown, undefined);
} else if (mode === 'tap') {
  menuListeners.click({ target: label });
  assert.equal(menu.open, true);
  menuListeners.click({ target: link });
  assert.equal(menu.open, false);
  assert.equal(focused, 0);
} else if (mode === 'escape_inside') {
  document.activeElement = link;
  docListeners.keydown({ key: 'Enter' });
  assert.equal(menu.open, true);
  docListeners.keydown({ key: 'Escape' });
  assert.equal(menu.open, false);
  assert.equal(focused, 1);
  docListeners.keydown({ key: 'Escape' });   // a closed menu takes no focus
  assert.equal(focused, 1);
} else if (mode === 'escape_outside') {
  document.activeElement = label;
  docListeners.keydown({ key: 'Escape' });
  assert.equal(menu.open, false);
  assert.equal(focused, 0);
} else {
  throw new Error(`unknown mode: ${mode}`);
}
'''


@pytest.mark.parametrize('mode', ['no_menu', 'tap', 'escape_inside', 'escape_outside'])
def test_site_script_closes_the_phone_menu(tmp_path, mode):
    harness = tmp_path / 'menu_harness.cjs'
    harness.write_text(SITE_MENU_HARNESS, encoding='utf-8')
    run_node([str(harness), str(SITE / 'site.js'), mode], cwd=tmp_path)


def test_the_menu_is_closed_by_one_script_only():
    assert 'hm-menu' not in HOME_JS.read_text(encoding='utf-8')


# ---------------------------------------------------------------- home-viewer.js

THREE_INDEX_JS = r'''
export * from './build/three.module.min.js';

export class WebGLRenderer {
  constructor(options) {
    this.options = options;
    this.renderCalls = 0;
    this.lastScene = null;
    this.lastCamera = null;
    this.pixelRatio = 1;
    this.width = 0;
    this.height = 0;
    this.disposed = false;
    globalThis.__fakeRenderers = globalThis.__fakeRenderers || [];
    globalThis.__fakeRenderers.push(this);
  }
  setPixelRatio(ratio) { this.pixelRatio = ratio; }
  setSize(width, height) { this.width = width; this.height = height; }
  render(scene, camera) {
    this.renderCalls += 1;
    this.lastScene = scene;
    this.lastCamera = camera;
  }
  dispose() { this.disposed = true; }
}

export class PMREMGenerator {
  constructor() { this.disposed = false; }
  fromScene() {
    return { texture: { isTexture: true, dispose() {} }, dispose() {} };
  }
  dispose() { this.disposed = true; }
}
'''

FAKE_GLTF_LOADER_JS = r'''
import { Group, Mesh, BoxGeometry, MeshStandardMaterial } from '../../build/three.module.min.js';

export class GLTFLoader {
  constructor() {
    this.decoder = null;
  }
  setMeshoptDecoder(decoder) {
    this.decoder = decoder;
    return this;
  }
  loadAsync(url) {
    const ctrl = globalThis.__fakeLoader;
    ctrl.calls.push(url);
    if (ctrl.failUrls.has(url)) {
      return Promise.reject(new Error(`failed to load ${url}`));
    }
    const scene = new Group();
    const mesh = new Mesh(new BoxGeometry(1, 1, 1), new MeshStandardMaterial({ color: 0xcccccc }));
    scene.add(mesh);
    return Promise.resolve({ scene });
  }
}
'''

FAKE_MESHOPT_JS = "export const MeshoptDecoder = { name: 'fake-meshopt' };\n"

FAKE_ROOM_ENV_JS = r'''
import { Scene } from '../../build/three.module.min.js';

export class RoomEnvironment extends Scene {}
'''

HOME_VIEWER_HARNESS = r'''
import assert from 'node:assert/strict';

const scenario = process.argv[2];

globalThis.__fakeRenderers = [];
globalThis.__fakeLoader = { calls: [], failUrls: new Set() };
globalThis.devicePixelRatio = 1;

let nextRafId = 1;
const rafQueue = new Map();
globalThis.requestAnimationFrame = (fn) => {
  const id = nextRafId++;
  rafQueue.set(id, fn);
  return id;
};
globalThis.cancelAnimationFrame = (id) => {
  rafQueue.delete(id);
};

function stepFrame(timestamp) {
  const batch = [...rafQueue.entries()];
  rafQueue.clear();
  for (const [, fn] of batch) fn(timestamp);
}

const docListeners = new Map();
globalThis.document = {
  hidden: false,
  addEventListener(type, fn) {
    if (!docListeners.has(type)) docListeners.set(type, new Set());
    docListeners.get(type).add(fn);
  },
  removeEventListener(type, fn) {
    docListeners.get(type)?.delete(fn);
  },
};
function fireDoc(type) {
  for (const fn of [...(docListeners.get(type) || [])]) fn({});
}

const viewObservers = [];
globalThis.IntersectionObserver = class FakeIntersectionObserver {
  constructor(callback) {
    this.callback = callback;
    this.observed = [];
    this.disconnected = false;
    viewObservers.push(this);
  }
  observe(target) { this.observed.push(target); }
  disconnect() { this.disconnected = true; }
  fire(entries) { this.callback(entries, this); }
};

const resizeObservers = [];
globalThis.ResizeObserver = class FakeResizeObserver {
  constructor(callback) {
    this.callback = callback;
    this.observed = [];
    this.disconnected = false;
    resizeObservers.push(this);
  }
  observe(target) { this.observed.push(target); }
  disconnect() { this.disconnected = true; }
  fire(entries = []) { this.callback(entries, this); }
};

function makeMediaQuery(initial = false) {
  const listeners = new Map();
  const mq = {
    matches: initial,
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
    set(value) {
      mq.matches = value;
      for (const fn of [...(listeners.get('change') || [])]) fn({ matches: value });
    },
    listenerCount(type = 'change') {
      return listeners.get(type)?.size || 0;
    },
  };
  return mq;
}

function makeCanvas() {
  const listeners = new Map();
  const captured = new Set();
  const captureCalls = [];
  return {
    clientWidth: 320,
    clientHeight: 320,
    width: 320,
    height: 320,
    style: {},
    captureCalls,
    setPointerCapture(id) { captured.add(id); captureCalls.push(id); },
    hasPointerCapture(id) { return captured.has(id); },
    releasePointerCapture(id) { captured.delete(id); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
    dispatch(type, event = {}) {
      const ev = { preventDefault() {}, ...event };
      for (const fn of [...(listeners.get(type) || [])]) fn(ev);
    },
  };
}

function partOf(renderer) {
  assert.ok(renderer.lastScene, 'renderer must have rendered a scene');
  const part = renderer.lastScene.children.find((child) => child.isGroup);
  assert.ok(part, 'scene must contain the part group');
  return part;
}

const { stage } = await import('./home-viewer.js');

if (scenario === 'spin_and_visibility') {
  const canvas = makeCanvas();
  const still = makeMediaQuery(false);
  const viewer = stage(canvas, { onLost() {}, still });
  const renderer = globalThis.__fakeRenderers.at(-1);
  const viewObs = viewObservers.find((obs) => obs.observed.includes(canvas));

  assert.equal(await viewer.show('a.glb'), 'shown');
  const part = partOf(renderer);
  assert.equal(renderer.renderCalls, 1);
  assert.equal(rafQueue.size, 1);
  const startY = part.rotation.y;

  stepFrame(0);
  assert.equal(part.rotation.y, startY);
  assert.equal(rafQueue.size, 1);

  stepFrame(1000);
  const rotAfter1s = part.rotation.y;
  assert.ok(rotAfter1s > startY, 'part should spin after show()');
  assert.equal(rafQueue.size, 1);

  // Out of view: time elapsed off-screen must not count or turn the part.
  viewObs.fire([{ isIntersecting: false }]);
  assert.equal(rafQueue.size, 0);
  viewObs.fire([{ isIntersecting: true }]);
  assert.equal(rafQueue.size, 1);
  stepFrame(10000);
  assert.equal(part.rotation.y, rotAfter1s);
  assert.equal(rafQueue.size, 1);

  // Hidden tab: time elapsed while hidden must not count or turn the part.
  document.hidden = true;
  fireDoc('visibilitychange');
  assert.equal(rafQueue.size, 0);
  document.hidden = false;
  fireDoc('visibilitychange');
  assert.equal(rafQueue.size, 1);
  stepFrame(20000);
  assert.equal(part.rotation.y, rotAfter1s);

  // Check spin length closely: 1000 ms shown so far.
  // After 3400 ms more (4400 ms total shown time), spin must still run.
  stepFrame(23400);
  assert.equal(rafQueue.size, 1, 'spin must still run at 4400 ms');
  const rotAt4400 = part.rotation.y;
  assert.ok(rotAt4400 > rotAfter1s);

  // After 200 ms more (4600 ms total shown time), spin must have ended.
  stepFrame(23600);
  assert.equal(rafQueue.size, 0, 'spin must end by 4600 ms');
  assert.ok(part.rotation.y > rotAt4400);
  viewer.dispose();
} else if (scenario === 'interactions') {
  const canvas = makeCanvas();
  const still = makeMediaQuery(false);
  const viewer = stage(canvas, { onLost() {}, still });
  const renderer = globalThis.__fakeRenderers.at(-1);

  // Touch tap without movement stops the spin and takes no capture.
  assert.equal(await viewer.show('a.glb'), 'shown');
  stepFrame(0);
  stepFrame(100);
  assert.equal(rafQueue.size, 1);
  canvas.dispatch('pointerdown', { pointerId: 1, pointerType: 'touch', clientX: 50, clientY: 50 });
  canvas.dispatch('pointerup', { pointerId: 1, pointerType: 'touch', clientX: 50, clientY: 50 });
  assert.equal(rafQueue.size, 0);
  assert.equal(canvas.captureCalls.length, 0);

  // Mouse click without movement stops the spin.
  assert.equal(await viewer.show('b.glb'), 'shown');
  stepFrame(0);
  stepFrame(100);
  assert.equal(rafQueue.size, 1);
  canvas.dispatch('pointerdown', { pointerId: 2, pointerType: 'mouse', button: 0, clientX: 50, clientY: 50 });
  canvas.dispatch('pointerup', { pointerId: 2, pointerType: 'mouse', button: 0, clientX: 50, clientY: 50 });
  assert.equal(rafQueue.size, 0);

  // Vertical touch swipe ending with pointerup takes no capture and leaves the spin running.
  assert.equal(await viewer.show('c.glb'), 'shown');
  const partC = partOf(renderer);
  stepFrame(0);
  stepFrame(100);
  const rotC = partC.rotation.y;
  canvas.captureCalls.length = 0;
  canvas.dispatch('pointerdown', { pointerId: 3, pointerType: 'touch', clientX: 50, clientY: 50 });
  canvas.dispatch('pointermove', { pointerId: 3, pointerType: 'touch', clientX: 52, clientY: 70 });
  canvas.dispatch('pointermove', { pointerId: 3, pointerType: 'touch', clientX: 53, clientY: 110 });
  canvas.dispatch('pointerup', { pointerId: 3, pointerType: 'touch', clientX: 53, clientY: 110 });
  assert.equal(canvas.captureCalls.length, 0);
  assert.equal(rafQueue.size, 1);
  stepFrame(200);
  assert.ok(partC.rotation.y > rotC, 'spin should continue after vertical swipe pointerup');
  assert.equal(rafQueue.size, 1);

  // Vertical touch swipe ending with pointercancel takes no capture and leaves the spin running.
  const rotC2 = partC.rotation.y;
  canvas.captureCalls.length = 0;
  canvas.dispatch('pointerdown', { pointerId: 4, pointerType: 'touch', clientX: 50, clientY: 50 });
  canvas.dispatch('pointermove', { pointerId: 4, pointerType: 'touch', clientX: 51, clientY: 80 });
  canvas.dispatch('pointercancel', { pointerId: 4, pointerType: 'touch', clientX: 51, clientY: 80 });
  assert.equal(canvas.captureCalls.length, 0);
  assert.equal(rafQueue.size, 1);
  stepFrame(300);
  assert.ok(partC.rotation.y > rotC2, 'spin should continue after vertical swipe pointercancel');
  assert.equal(rafQueue.size, 1);

  // pointercancel without any move takes no capture and leaves the spin running.
  const rotC3 = partC.rotation.y;
  canvas.captureCalls.length = 0;
  canvas.dispatch('pointerdown', { pointerId: 5, pointerType: 'touch', clientX: 50, clientY: 50 });
  canvas.dispatch('pointercancel', { pointerId: 5, pointerType: 'touch', clientX: 50, clientY: 50 });
  assert.equal(canvas.captureCalls.length, 0);
  assert.equal(rafQueue.size, 1);
  stepFrame(400);
  assert.ok(partC.rotation.y > rotC3, 'spin should continue after pointercancel without move');
  assert.equal(rafQueue.size, 1);

  // Horizontal touch turn stops the spin and takes the capture.
  canvas.captureCalls.length = 0;
  canvas.dispatch('pointerdown', { pointerId: 6, pointerType: 'touch', clientX: 50, clientY: 50 });
  canvas.dispatch('pointermove', { pointerId: 6, pointerType: 'touch', clientX: 90, clientY: 52 });
  assert.deepEqual(canvas.captureCalls, [6]);
  stepFrame(416);
  assert.equal(rafQueue.size, 0, 'horizontal touch turn must stop the spin');
  canvas.dispatch('pointerup', { pointerId: 6, pointerType: 'touch', clientX: 90, clientY: 52 });

  // Running fling (mouse drag released with speed, after the spin ended) ends at first touch pointerdown.
  assert.equal(await viewer.show('d.glb'), 'shown');
  stepFrame(0);
  stepFrame(4600);
  assert.equal(rafQueue.size, 0, 'spin should have ended before fling test');
  canvas.dispatch('pointerdown', { pointerId: 7, pointerType: 'mouse', button: 0, clientX: 100, clientY: 100 });
  canvas.dispatch('pointermove', { pointerId: 7, pointerType: 'mouse', button: 1, clientX: 140, clientY: 105 });
  canvas.dispatch('pointerup', { pointerId: 7, pointerType: 'mouse', button: 0, clientX: 140, clientY: 105 });
  assert.equal(rafQueue.size, 1, 'fling should be running after mouse release');
  stepFrame(4616);
  const camBeforeTouch = renderer.lastCamera.position.toArray();
  assert.equal(rafQueue.size, 1, 'fling should still be running before touch');
  canvas.dispatch('pointerdown', { pointerId: 8, pointerType: 'touch', clientX: 60, clientY: 60 });
  assert.equal(rafQueue.size, 0, 'touch pointerdown must stop the fling loop immediately');
  stepFrame(4632);
  stepFrame(4648);
  assert.deepEqual(renderer.lastCamera.position.toArray(), camBeforeTouch);
  assert.equal(rafQueue.size, 0);
  canvas.dispatch('pointerup', { pointerId: 8, pointerType: 'touch', clientX: 60, clientY: 60 });
  assert.equal(rafQueue.size, 0);
  viewer.dispose();
} else if (scenario === 'restart_and_reduced_motion') {
  const canvas = makeCanvas();
  const still = makeMediaQuery(false);
  const viewer = stage(canvas, { onLost() {}, still });
  const renderer = globalThis.__fakeRenderers.at(-1);
  assert.equal(still.listenerCount('change'), 1);

  assert.equal(await viewer.show('first.glb'), 'shown');
  canvas.dispatch('pointerdown', { pointerId: 1, pointerType: 'mouse', button: 0, clientX: 10, clientY: 10 });
  canvas.dispatch('pointerup', { pointerId: 1, pointerType: 'mouse', button: 0, clientX: 10, clientY: 10 });
  assert.equal(rafQueue.size, 0);

  assert.equal(await viewer.show('second.glb'), 'shown');
  const secondPart = partOf(renderer);
  const startY = secondPart.rotation.y;
  assert.equal(rafQueue.size, 1);
  stepFrame(0);
  stepFrame(1000);
  assert.ok(secondPart.rotation.y > startY, 'second show() should restart the spin');
  let t = 1000;
  for (let i = 0; i < 8 && rafQueue.size > 0; i += 1) {
    t += 500;
    stepFrame(t);
  }
  assert.equal(rafQueue.size, 0, 'second spin must stop within 5 seconds');

  // Reduced motion switched on while spinning: no more frames.
  assert.equal(await viewer.show('spin_then_still.glb'), 'shown');
  const spinPart = partOf(renderer);
  stepFrame(0);
  stepFrame(500);
  assert.equal(rafQueue.size, 1);
  const rotBeforeStill = spinPart.rotation.y;
  still.set(true);
  assert.equal(rafQueue.size, 0, 'switching reduced motion on during spin must stop frames');
  stepFrame(1000);
  assert.equal(spinPart.rotation.y, rotBeforeStill);

  // Switched off again: nothing moves until the next show(), which spins.
  still.set(false);
  assert.equal(rafQueue.size, 0);
  stepFrame(1500);
  assert.equal(spinPart.rotation.y, rotBeforeStill);

  assert.equal(await viewer.show('after_off.glb'), 'shown');
  const afterOffPart = partOf(renderer);
  const afterOffStart = afterOffPart.rotation.y;
  assert.equal(rafQueue.size, 1);
  stepFrame(0);
  stepFrame(500);
  assert.ok(afterOffPart.rotation.y > afterOffStart, 'next show() after reduced motion off should spin');

  // Reduced motion switched on while a fling runs: no more frames.
  stepFrame(5000);
  assert.equal(rafQueue.size, 0);
  canvas.dispatch('pointerdown', { pointerId: 2, pointerType: 'mouse', button: 0, clientX: 100, clientY: 100 });
  canvas.dispatch('pointermove', { pointerId: 2, pointerType: 'mouse', button: 1, clientX: 140, clientY: 100 });
  canvas.dispatch('pointerup', { pointerId: 2, pointerType: 'mouse', button: 0, clientX: 140, clientY: 100 });
  assert.equal(rafQueue.size, 1);
  stepFrame(5016);
  const camBeforeStill = renderer.lastCamera.position.toArray();
  assert.equal(rafQueue.size, 1);
  still.set(true);
  assert.equal(rafQueue.size, 0, 'switching reduced motion on during fling must stop frames');
  stepFrame(5032);
  assert.deepEqual(renderer.lastCamera.position.toArray(), camBeforeStill);

  // Switched off again after fling: nothing moves until the next show(), which spins.
  still.set(false);
  assert.equal(rafQueue.size, 0);
  assert.deepEqual(renderer.lastCamera.position.toArray(), camBeforeStill);

  assert.equal(await viewer.show('after_fling_off.glb'), 'shown');
  assert.equal(rafQueue.size, 1);
  viewer.dispose();
  assert.equal(still.listenerCount('change'), 0, 'dispose() must remove media query listener');

  // Reduced motion: never spins, also after a second show().
  const reducedCanvas = makeCanvas();
  const reducedStill = makeMediaQuery(true);
  const reducedViewer = stage(reducedCanvas, { onLost() {}, still: reducedStill });
  const reducedRenderer = globalThis.__fakeRenderers.at(-1);
  assert.equal(reducedStill.listenerCount('change'), 1);

  assert.equal(await reducedViewer.show('first.glb'), 'shown');
  assert.equal(rafQueue.size, 0);
  assert.equal(partOf(reducedRenderer).rotation.y, 0);

  assert.equal(await reducedViewer.show('second.glb'), 'shown');
  assert.equal(rafQueue.size, 0);
  assert.equal(partOf(reducedRenderer).rotation.y, 0);
  reducedViewer.dispose();
  assert.equal(reducedStill.listenerCount('change'), 0, 'dispose() must remove media query listener');
} else if (scenario === 'failed_show') {
  const canvas = makeCanvas();
  const still = makeMediaQuery(false);
  const viewer = stage(canvas, { onLost() {}, still });
  const renderer = globalThis.__fakeRenderers.at(-1);
  const resizeObs = resizeObservers.find((obs) => obs.observed.includes(canvas));

  assert.equal(await viewer.show('initial.glb'), 'shown');
  stepFrame(0);
  stepFrame(500);
  assert.equal(rafQueue.size, 1);

  globalThis.__fakeLoader.failUrls.add('bad.glb');
  await assert.rejects(() => viewer.show('bad.glb'));
  assert.equal(rafQueue.size, 0, 'failing show() must stop the loop');
  assert.equal(
    renderer.lastScene.children.find((child) => child.isGroup),
    undefined,
    'failing show() must remove the old part group from the scene',
  );

  const rendersAfterFail = renderer.renderCalls;
  viewer.colour('#C91A09');
  resizeObs.fire([]);
  document.hidden = true;
  fireDoc('visibilitychange');
  document.hidden = false;
  fireDoc('visibilitychange');
  canvas.dispatch('pointerdown', { pointerId: 1, pointerType: 'mouse', button: 0, clientX: 20, clientY: 20 });
  canvas.dispatch('pointermove', { pointerId: 1, pointerType: 'mouse', button: 1, clientX: 60, clientY: 30 });
  canvas.dispatch('pointerup', { pointerId: 1, pointerType: 'mouse', button: 0, clientX: 60, clientY: 30 });
  canvas.dispatch('keydown', { key: 'ArrowLeft' });
  assert.equal(rafQueue.size, 0);
  assert.equal(renderer.renderCalls, rendersAfterFail, 'nothing must render after a failed show()');

  const result = await viewer.show('good.glb');
  assert.equal(result, 'shown');
  assert.ok(renderer.renderCalls > rendersAfterFail);
  const goodPart = partOf(renderer);
  assert.equal(rafQueue.size, 1);
  const startY = goodPart.rotation.y;
  stepFrame(0);
  stepFrame(500);
  assert.ok(goodPart.rotation.y > startY, 'next good show() should spin again');
  viewer.dispose();
} else if (scenario === 'zoom') {
  const defaultCanvas = makeCanvas();
  const zoomedCanvas = makeCanvas();
  const still = makeMediaQuery(true);
  const defaultViewer = stage(defaultCanvas, { onLost() {}, still });
  const defaultRenderer = globalThis.__fakeRenderers.at(-1);
  assert.equal(await defaultViewer.show('a.glb'), 'shown');
  const defaultScale = partOf(defaultRenderer).scale.toArray();
  defaultViewer.dispose();

  const zoomedViewer = stage(zoomedCanvas, { zoom: 1.05, onLost() {}, still });
  const zoomedRenderer = globalThis.__fakeRenderers.at(-1);
  assert.equal(await zoomedViewer.show('a.glb'), 'shown');
  const zoomedScale = partOf(zoomedRenderer).scale.toArray();
  zoomedViewer.dispose();

  const expectedRadius = Math.sqrt(3) / 2;
  for (let i = 0; i < 3; i += 1) {
    assert.ok(Math.abs(defaultScale[i] - 1 / expectedRadius) < 1e-6);
    assert.ok(Math.abs(zoomedScale[i] - 1.05 / expectedRadius) < 1e-6);
  }
} else {
  throw new Error(`unknown scenario: ${scenario}`);
}
'''


def _prepare_home_viewer(work):
    work.mkdir()
    (work / 'package.json').write_text('{"type": "module"}\n', encoding='utf-8')
    shutil.copy(HOME_VIEWER_JS, work / 'home-viewer.js')

    nm_three = work / 'node_modules' / 'three'
    build_dir = nm_three / 'build'
    loaders_dir = nm_three / 'addons' / 'loaders'
    libs_dir = nm_three / 'addons' / 'libs'
    env_dir = nm_three / 'addons' / 'environments'
    for directory in (build_dir, loaders_dir, libs_dir, env_dir):
        directory.mkdir(parents=True)

    (nm_three / 'package.json').write_text(json.dumps({
        'name': 'three',
        'type': 'module',
        'exports': {
            '.': './index.js',
            './addons/loaders/GLTFLoader.js': './addons/loaders/GLTFLoader.js',
            './addons/libs/meshopt_decoder.module.js': './addons/libs/meshopt_decoder.module.js',
            './addons/environments/RoomEnvironment.js': './addons/environments/RoomEnvironment.js',
        },
    }), encoding='utf-8')
    for name in ('three.module.min.js', 'three.core.min.js'):
        shutil.copy(build_test_site.THREE_DIR / 'build' / name, build_dir / name)
    (nm_three / 'index.js').write_text(THREE_INDEX_JS, encoding='utf-8')
    (loaders_dir / 'GLTFLoader.js').write_text(FAKE_GLTF_LOADER_JS, encoding='utf-8')
    (libs_dir / 'meshopt_decoder.module.js').write_text(FAKE_MESHOPT_JS, encoding='utf-8')
    (env_dir / 'RoomEnvironment.js').write_text(FAKE_ROOM_ENV_JS, encoding='utf-8')


@pytest.mark.parametrize('scenario', [
    'spin_and_visibility',
    'interactions',
    'restart_and_reduced_motion',
    'failed_show',
    'zoom',
])
def test_home_viewer_script(tmp_path, scenario):
    work = tmp_path / scenario
    _prepare_home_viewer(work)
    harness = work / 'harness.mjs'
    harness.write_text(HOME_VIEWER_HARNESS, encoding='utf-8')
    run_node([str(harness), scenario], cwd=work)


# ---------------------------------------------------------------- viewer3d.js

FAKE_VIEWER3D_STAGE_JS = r'''
globalThis.__fakeV3.moduleLoads += 1;

export function stage(canvas, options) {
  const ctrl = globalThis.__fakeV3;
  const entry = { canvas, options, viewer: null };
  ctrl.stageCalls.push(entry);
  if (ctrl.throwInStage) {
    throw new Error('WebGL unavailable');
  }
  const viewer = {
    disposed: false,
    colours: [],
    showCalls: [],
    show(url) {
      viewer.showCalls.push(url);
      return ctrl.onShow(url, entry);
    },
    colour(hex) {
      viewer.colours.push(hex);
    },
    dispose() {
      viewer.disposed = true;
    },
  };
  entry.viewer = viewer;
  return viewer;
}
'''

VIEWER3D_HARNESS = r'''
import assert from 'node:assert/strict';

const scenario = process.argv[2];

class ClassList {
  constructor() { this.set = new Set(); }
  add(...names) { for (const name of names) if (name) this.set.add(name); }
  remove(...names) { for (const name of names) this.set.delete(name); }
  contains(name) { return this.set.has(name); }
}

function matches(node, selector) {
  if (selector === '[data-v3]') return Object.prototype.hasOwnProperty.call(node.dataset, 'v3');
  if (selector.startsWith('.')) return node.classList.contains(selector.slice(1));
  return node.tagName === selector.toUpperCase();
}

class Element {
  constructor(tagName) {
    this.tagName = tagName.toUpperCase();
    this.children = [];
    this.parent = null;
    this.dataset = {};
    this.classList = new ClassList();
    this.attributes = {};
    this.listeners = new Map();
    this.styles = new Map();
    this.style = {
      setProperty: (k, v) => { this.styles.set(k, v); },
    };
    this.hidden = false;
    this.tabIndex = 0;
    this.textContent = '';
    this.type = '';
    this.src = '';
    this.alt = '';
  }
  get className() { return [...this.classList.set].join(' '); }
  set className(value) {
    this.classList.set.clear();
    for (const part of String(value || '').split(/\s+/)) {
      if (part) this.classList.set.add(part);
    }
  }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(fn);
  }
  click() {
    for (const fn of [...(this.listeners.get('click') || [])]) fn({ target: this });
  }
  append(...nodes) {
    for (const node of nodes) {
      node.remove();
      node.parent = this;
      this.children.push(node);
    }
  }
  remove() {
    if (!this.parent) return;
    const index = this.parent.children.indexOf(this);
    if (index >= 0) this.parent.children.splice(index, 1);
    this.parent = null;
  }
  replaceWith(other) {
    assert.ok(this.parent, 'replaceWith called on detached node');
    other.remove();
    const index = this.parent.children.indexOf(this);
    this.parent.children[index] = other;
    other.parent = this.parent;
    this.parent = null;
  }
  querySelector(selector) {
    for (const child of this.children) {
      if (matches(child, selector)) return child;
      const found = child.querySelector(selector);
      if (found) return found;
    }
    return null;
  }
  querySelectorAll(selector) {
    const out = [];
    for (const child of this.children) {
      if (matches(child, selector)) out.push(child);
      out.push(...child.querySelectorAll(selector));
    }
    return out;
  }
}

function makeMediaQuery(initial = false) {
  const listeners = new Map();
  return {
    matches: initial,
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
  };
}

function makeModelComponent(items, firstIndex = 0) {
  const first = items[firstIndex];
  const comp = new Element('div');
  comp.className = 'v3';
  comp.dataset.v3 = 'model';
  comp.dataset.n = first.n;
  const main = new Element('div');
  main.className = 'v3-main';
  const stageEl = new Element('div');
  stageEl.className = 'v3-st';
  const stillImg = new Element('img');
  stillImg.src = `https://example.test/assets/models3d/${first.n}-still.webp`;
  stillImg.alt = `${first.t}, set ${first.n}`;
  stageEl.append(stillImg);
  const cap = new Element('p');
  cap.className = 'v3-cap';
  const nameEl = new Element('b');
  nameEl.textContent = first.t;
  const numEl = new Element('span');
  numEl.textContent = first.n;
  cap.append(nameEl, numEl);
  const liveEl = new Element('p');
  liveEl.className = 'v3-sr';
  main.append(stageEl, cap, liveEl);
  const mt = new Element('div');
  mt.className = 'v3-mt';
  for (const item of items) {
    const tile = new Element('div');
    tile.className = 'v3-t';
    tile.dataset.n = item.n;
    tile.dataset.t = item.t;
    const img = new Element('img');
    img.src = `https://example.test/assets/models3d/${item.n}.webp`;
    img.alt = '';
    const span = new Element('span');
    span.textContent = item.t;
    tile.append(img, span);
    mt.append(tile);
  }
  comp.append(main, mt);
  return { comp, stageEl, stillImg, nameEl, numEl, liveEl, mt, swatches: null };
}

function makePartComponent(items, firstIndex = 0) {
  const first = items[firstIndex];
  const comp = new Element('div');
  comp.className = 'v3';
  comp.dataset.v3 = 'part';
  comp.dataset.n = first.n;
  const main = new Element('div');
  main.className = 'v3-main';
  const stageEl = new Element('div');
  stageEl.className = 'v3-st';
  const stillImg = new Element('img');
  stillImg.src = `https://example.test/assets/parts/${first.n}.webp`;
  stillImg.alt = first.t;
  stageEl.append(stillImg);
  const cap = new Element('p');
  cap.className = 'v3-cap';
  const nameEl = new Element('b');
  nameEl.textContent = first.t;
  const numEl = new Element('span');
  numEl.textContent = first.n;
  cap.append(nameEl, numEl);
  const swatches = new Element('div');
  swatches.className = 'v3-sw';
  swatches.hidden = true;
  for (const [hex, label] of [['#C91A09', 'Red'], ['#0055BF', 'Blue']]) {
    const s = new Element('span');
    s.className = 'v3-s';
    s.dataset.c = hex;
    s.dataset.label = label;
    swatches.append(s);
  }
  const liveEl = new Element('p');
  liveEl.className = 'v3-sr';
  main.append(stageEl, cap, swatches, liveEl);
  const pt = new Element('div');
  pt.className = 'v3-pt';
  for (const item of items) {
    const tile = new Element('div');
    tile.className = 'v3-t';
    tile.dataset.n = item.n;
    tile.dataset.t = item.t;
    const img = new Element('img');
    img.src = `https://example.test/assets/parts/${item.n}.webp`;
    img.alt = item.t;
    tile.append(img);
    pt.append(tile);
  }
  comp.append(main, pt);
  return { comp, stageEl, stillImg, nameEl, numEl, liveEl, pt, swatches };
}

const MODELS = [
  { n: '6085-1', t: "Black Monarch's Castle" },
  { n: '924-1', t: 'Space Transporter' },
];
const PARTS = [
  { n: '3001', t: 'Brick 2 x 4' },
  { n: '3002', t: 'Brick 2 x 3' },
];

const root = new Element('main');
const modelUI = makeModelComponent(MODELS);
const partUI = makePartComponent(PARTS);
root.append(modelUI.comp, partUI.comp);

const loadListeners = [];
const observers = [];
class FakeIntersectionObserver {
  constructor(callback, options) {
    this.callback = callback;
    this.options = options;
    this.observed = [];
    this.disconnected = false;
    observers.push(this);
  }
  observe(target) { this.observed.push(target); }
  disconnect() { this.disconnected = true; }
  fire(entries) { this.callback(entries, this); }
}

const mediaQuery = makeMediaQuery(false);
const saveData = scenario === 'save_data_button' || scenario === 'save_data_tile_tap';

globalThis.window = globalThis;
globalThis.IntersectionObserver = FakeIntersectionObserver;
globalThis.matchMedia = () => mediaQuery;
Object.defineProperty(globalThis, 'navigator', {
  value: { connection: { saveData } },
  configurable: true,
});
globalThis.addEventListener = (type, fn) => {
  if (type === 'load') loadListeners.push(fn);
};
globalThis.document = {
  readyState: 'loading',
  createElement: (tag) => new Element(tag),
  querySelectorAll: (sel) => root.querySelectorAll(sel),
};

function fireLoad() {
  for (const fn of loadListeners.splice(0)) fn({});
}

async function flush(turns = 12) {
  for (let i = 0; i < turns; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

globalThis.__fakeV3 = {
  moduleLoads: 0,
  stageCalls: [],
  throwInStage: scenario === 'stage_throws',
  onShow: async () => 'shown',
};

const unhandled = [];
process.on('unhandledRejection', (err) => unhandled.push(err));

await import('./viewer3d.js');

// Tiles and dots are upgraded immediately.
const modelTiles = modelUI.mt.querySelectorAll('.v3-t');
const partTiles = partUI.pt.querySelectorAll('.v3-t');
const partDots = partUI.swatches.querySelectorAll('.v3-s');
for (const btn of [...modelTiles, ...partTiles, ...partDots]) {
  assert.equal(btn.tagName, 'BUTTON');
  assert.equal(btn.type, 'button');
}
for (const btn of modelTiles) {
  assert.equal(btn.querySelector('img').alt, '');
  assert.equal(btn.getAttribute('aria-label'), `Show ${btn.dataset.t} in 3D`);
  assert.ok(btn.querySelector('span'));
}
for (const btn of partTiles) {
  assert.equal(btn.querySelector('img').alt, '');
  assert.equal(btn.getAttribute('aria-label'), `Show ${btn.dataset.t} in 3D`);
}
assert.equal(partUI.swatches.hidden, true);
assert.equal(globalThis.__fakeV3.moduleLoads, 0);

if (scenario === 'upgrade_and_observe') {
  assert.equal(observers.length, 0);
  fireLoad();
  assert.equal(observers.length, 2);
  assert.equal(observers[0].options?.rootMargin, '200px');
  assert.deepEqual(observers[0].observed, [modelUI.stageEl]);
  assert.deepEqual(observers[1].observed, [partUI.stageEl]);
  assert.equal(globalThis.__fakeV3.moduleLoads, 0);

  observers[0].fire([{ isIntersecting: true }]);
  await flush();
  assert.equal(globalThis.__fakeV3.moduleLoads, 1);
  assert.equal(globalThis.__fakeV3.stageCalls.length, 1);
  const modelCall = globalThis.__fakeV3.stageCalls[0];
  assert.equal(modelCall.options.zoom, 1.05);
  assert.equal(modelCall.options.still, mediaQuery);
  assert.equal(modelUI.stageEl.classList.contains('v3-on'), true);
  assert.equal(modelCall.canvas.getAttribute('role'), 'application');
  assert.equal(modelCall.canvas.tabIndex, 0);
  assert.equal(modelCall.canvas.getAttribute('aria-label'), "Black Monarch's Castle in 3D. Drag or use the arrow keys to turn it.");

  observers[1].fire([{ isIntersecting: true }]);
  await flush();
  assert.equal(globalThis.__fakeV3.moduleLoads, 1);
  assert.equal(globalThis.__fakeV3.stageCalls.length, 2);
  const partCall = globalThis.__fakeV3.stageCalls[1];
  assert.equal(partCall.options.zoom, 1);
  assert.equal(partCall.options.still, mediaQuery);
  assert.equal(partUI.stageEl.classList.contains('v3-on'), true);
  assert.equal(partUI.swatches.hidden, false);
  assert.equal(partCall.canvas.tabIndex, 0);
} else if (scenario === 'two_independent') {
  fireLoad();
  observers[0].fire([{ isIntersecting: true }]);
  observers[1].fire([{ isIntersecting: true }]);
  await flush();
  assert.equal(globalThis.__fakeV3.moduleLoads, 1);
  modelTiles[1].click();
  await flush();
  assert.equal(modelUI.numEl.textContent, '924-1');
  assert.equal(modelUI.stillImg.src, 'https://example.test/assets/models3d/924-1-still.webp');
  assert.equal(modelUI.stillImg.alt, 'Space Transporter, set 924-1');
  assert.equal(modelUI.liveEl.textContent, 'Space Transporter');
  assert.equal(globalThis.__fakeV3.stageCalls[0].canvas.getAttribute('aria-label'), 'Space Transporter in 3D. Drag or use the arrow keys to turn it.');
  assert.equal(partUI.numEl.textContent, '3001');
  assert.equal(partUI.liveEl.textContent, '');
  assert.equal(globalThis.__fakeV3.stageCalls[0].viewer.colours.length, 0);
} else if (scenario === 'pick_before_start') {
  fireLoad();
  modelTiles[1].click();
  await flush();
  assert.equal(modelUI.numEl.textContent, '924-1');
  assert.equal(modelUI.stillImg.src, 'https://example.test/assets/models3d/924-1-still.webp');
  assert.equal(modelUI.stillImg.alt, 'Space Transporter, set 924-1');
  assert.equal(modelUI.liveEl.textContent, 'Space Transporter');
  assert.equal(observers[0].disconnected, true);
  assert.equal(globalThis.__fakeV3.stageCalls.length, 1);
  assert.equal(globalThis.__fakeV3.stageCalls[0].viewer.showCalls.at(-1), 'https://example.test/assets/models3d/924-1.glb');
  assert.equal(modelUI.stageEl.classList.contains('v3-on'), true);
} else if (scenario === 'stale_wins') {
  const first = deferred();
  const second = deferred();
  globalThis.__fakeV3.onShow = (url) => {
    if (url.endsWith('/3001.glb')) return first.promise;
    if (url.endsWith('/3002.glb')) return second.promise;
    return Promise.resolve('shown');
  };
  fireLoad();
  observers[1].fire([{ isIntersecting: true }]);
  await flush();
  partTiles[1].click();
  await flush();
  second.resolve('shown');
  await flush();
  assert.equal(partUI.numEl.textContent, '3002');
  assert.equal(partUI.stageEl.classList.contains('v3-on'), true);
  assert.equal(partUI.swatches.hidden, false);
  first.reject(new Error('late error'));
  await flush();
  assert.equal(partUI.numEl.textContent, '3002');
  assert.equal(partUI.stageEl.classList.contains('v3-on'), true);
  assert.equal(partUI.swatches.hidden, false);
  assert.equal(globalThis.__fakeV3.stageCalls[0].canvas.tabIndex, 0);
} else if (scenario === 'failed_glb') {
  globalThis.__fakeV3.onShow = (url) => (url.endsWith('/3002.glb') ? Promise.reject(new Error('missing')) : Promise.resolve('shown'));
  fireLoad();
  observers[1].fire([{ isIntersecting: true }]);
  await flush();
  assert.equal(partUI.stageEl.classList.contains('v3-on'), true);
  partTiles[1].click();
  await flush();
  assert.equal(partUI.numEl.textContent, '3002');
  assert.equal(partUI.stageEl.classList.contains('v3-on'), false);
  assert.equal(partUI.swatches.hidden, true);
  assert.equal(globalThis.__fakeV3.stageCalls[0].viewer.disposed, false);
  partTiles[0].click();
  await flush();
  assert.equal(partUI.numEl.textContent, '3001');
  assert.equal(partUI.stageEl.classList.contains('v3-on'), true);
  assert.equal(partUI.swatches.hidden, false);
} else if (scenario === 'stage_throws') {
  fireLoad();
  observers[1].fire([{ isIntersecting: true }]);
  await flush();
  assert.equal(partUI.stageEl.querySelector('canvas'), null);
  assert.equal(partUI.stageEl.classList.contains('v3-on'), false);
  assert.equal(partUI.swatches.hidden, true);
  for (const btn of partTiles) {
    assert.equal(btn.getAttribute('aria-label'), `Show ${btn.dataset.t}`);
  }
  partTiles[1].click();
  await flush();
  assert.equal(partUI.numEl.textContent, '3002');
  assert.equal(partUI.stillImg.src, 'https://example.test/assets/parts/3002.webp');
} else if (scenario === 'context_lost') {
  fireLoad();
  observers[1].fire([{ isIntersecting: true }]);
  await flush();
  const call = globalThis.__fakeV3.stageCalls[0];
  assert.equal(partUI.stageEl.classList.contains('v3-on'), true);
  call.options.onLost();
  assert.equal(call.viewer.disposed, true);
  assert.equal(partUI.stageEl.querySelector('canvas'), null);
  assert.equal(partUI.stageEl.classList.contains('v3-on'), false);
  assert.equal(partUI.swatches.hidden, true);
  for (const btn of partTiles) {
    assert.equal(btn.getAttribute('aria-label'), `Show ${btn.dataset.t}`);
  }
  const before = call.viewer.showCalls.length;
  partTiles[1].click();
  await flush();
  assert.equal(partUI.numEl.textContent, '3002');
  assert.equal(call.viewer.showCalls.length, before);
} else if (scenario === 'save_data_button') {
  fireLoad();
  await flush();
  assert.equal(observers.length, 0);
  assert.equal(globalThis.__fakeV3.moduleLoads, 0);
  const loadBtn = modelUI.stageEl.querySelector('.v3-load');
  assert.ok(loadBtn);
  assert.equal(loadBtn.tagName, 'BUTTON');
  assert.equal(loadBtn.textContent, 'Show in 3D');
  loadBtn.click();
  await flush();
  assert.equal(modelUI.stageEl.querySelector('.v3-load'), null);
  assert.equal(globalThis.__fakeV3.moduleLoads, 1);
  assert.equal(modelUI.stageEl.classList.contains('v3-on'), true);
} else if (scenario === 'save_data_tile_tap') {
  fireLoad();
  await flush();
  assert.equal(globalThis.__fakeV3.moduleLoads, 0);
  const loadBtn = partUI.stageEl.querySelector('.v3-load');
  assert.ok(loadBtn);
  partTiles[1].click();
  await flush();
  assert.equal(partUI.stageEl.querySelector('.v3-load'), null);
  assert.equal(globalThis.__fakeV3.moduleLoads, 1);
  assert.equal(partUI.numEl.textContent, '3002');
  assert.equal(globalThis.__fakeV3.stageCalls[0].viewer.showCalls.at(-1), 'https://example.test/assets/parts/3002.glb');
  assert.equal(partUI.stageEl.classList.contains('v3-on'), true);
} else if (scenario === 'colour_kept') {
  fireLoad();
  observers[1].fire([{ isIntersecting: true }]);
  await flush();
  const viewer = globalThis.__fakeV3.stageCalls[0].viewer;
  partDots[0].click();
  assert.equal(partDots[0].getAttribute('aria-pressed'), 'true');
  assert.deepEqual(viewer.colours, ['#C91A09']);
  partTiles[1].click();
  await flush();
  assert.deepEqual(viewer.colours, ['#C91A09', '#C91A09']);
} else {
  throw new Error(`unknown scenario: ${scenario}`);
}

assert.deepEqual(unhandled, []);
'''


@pytest.mark.parametrize('scenario', [
    'upgrade_and_observe',
    'two_independent',
    'pick_before_start',
    'stale_wins',
    'failed_glb',
    'stage_throws',
    'context_lost',
    'save_data_button',
    'save_data_tile_tap',
    'colour_kept',
])
def test_viewer3d_script(tmp_path, scenario):
    work = tmp_path / f'v3-{scenario}'
    work.mkdir()
    (work / 'package.json').write_text('{"type": "module"}\n', encoding='utf-8')
    shutil.copy(VIEWER3D_JS, work / 'viewer3d.js')
    (work / 'home-viewer.js').write_text(FAKE_VIEWER3D_STAGE_JS, encoding='utf-8')
    harness = work / 'harness.mjs'
    harness.write_text(VIEWER3D_HARNESS, encoding='utf-8')
    run_node([str(harness), scenario], cwd=work)
