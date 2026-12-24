/* Build Scout's buttons when a request fails (#1786, #1792): the words shown and the buttons enabled again. Run: node tests/toni_bw_build_scout_runtime.cjs */
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const folder = path.join(__dirname, '..', 'static', 'web', 'toni');
const sources = ['widths.js', 'bw-request.js', 'bw-build-scout.js'].map(name => [name, fs.readFileSync(path.join(folder, name), 'utf8')]);

const ONCE = 'It is not certain whether this was saved. Check in a new tab; what you typed stays here.';
const REPEAT = 'It is not certain whether this was saved.';
const UNDO = 'It is not certain whether this was undone. Press Undo again.';
const OFFLINE = 'No connection. ';
const FAULT = 'Something went wrong on the server. ';
const PAGE = 'http://localhost/workbench/build-scout?scan=1';

class Node {
  constructor(tag, text) {
    this.tag = tag;
    this.text = text || '';
    this.children = [];
    this.listeners = {};
    this.dataset = {};
    this.disabled = false;
    this.found = {};
  }
  get textContent() { return this.text + this.children.map(child => child.textContent).join(''); }
  set textContent(value) { this.text = ''; this.children = String(value) ? [new Node('#text', String(value))] : []; }
  get firstChild() { return this.children[0] || null; }
  appendChild(child) { this.children.push(child); return child; }
  insertBefore(child, next) {      // as in a browser: a child that is already here moves
    this.children = this.children.filter(other => other !== child);
    this.children.splice(next && next !== child ? this.children.indexOf(next) : 0, 0, child);
    return child;
  }
  addEventListener(name, listener) { (this.listeners[name] = this.listeners[name] || []).push(listener); }
  querySelector(selector) { return (this.found[selector] || [])[0] || null; }
  querySelectorAll(selector) { return this.found[selector] || []; }
  click() { if (!this.disabled) (this.listeners.click || []).forEach(listener => listener({target: this})); }
}

const json = (status, body) => ({status, ok: status < 400, redirected: false, url: '', json: async () => body, text: async () => JSON.stringify(body)});
const html = status => ({status, ok: status < 400, redirected: false, url: '', json: async () => JSON.parse('<!doctype html>'), text: async () => '<!doctype html>'});
const offline = () => { throw new TypeError('Failed to fetch'); };
const aborted = () => { throw Object.assign(new Error('The operation was aborted.'), {name: 'AbortError'}); };

const settle = async () => { for (let turn = 0; turn < 5; turn += 1) await new Promise(resolve => setImmediate(resolve)); };

// A page with one panel; `page.reply` answers the next requests.
const open = ({buildOff = false} = {}) => {
  const root = new Node('div');
  const panel = new Node('section');
  const build = new Node('button');
  const wish = new Node('button');
  const box = new Node('p');
  build.disabled = buildOff;
  root.dataset = {csrf: 'token', sources: '{"lots":["bag"],"storages":[]}', buildUrl: '/build', wishUrl: '/wishlist', undoUrl: '/undo'};
  root.found = {'[data-bs-panel]': [panel]};
  panel.found = {'[data-bs-build]': [build], '[data-bs-wish]': [wish], '[data-bs-message]': [box]};
  const page = {build, wish, box, calls: [], reloads: 0, reply: offline};
  const sandbox = {
    console,
    document: {
      getElementById: id => (id === 'bw-build-scout' ? root : null),
      createElement: tag => new Node(tag),
      createTextNode: text => new Node('#text', text)
    },
    location: {href: PAGE, search: '?scan=1', pathname: '/workbench/build-scout', hash: '', reload: () => { page.reloads += 1; }},
    matchMedia: () => ({matches: false, addEventListener() {}}),
    fetch: async (url, init) => {
      page.calls.push({url, method: init.method, body: JSON.parse(init.body)});
      return page.reply(url);
    }
  };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  sources.forEach(([name, source]) => vm.runInContext(source, sandbox, {filename: name}));
  page.words = () => box.textContent.trim();
  page.child = tag => box.children.find(child => child.tag === tag);
  page.press = async (button, reply) => {
    page.reply = reply;
    button.click();
    await settle();
  };
  return page;
};

const enabled = page => {
  assert.equal(page.build.disabled, false, 'Build it is enabled');
  assert.equal(page.wish.disabled, false, 'Add to wishlist is enabled');
};

const built = () => json(200, {message: 'Made a copy', event_id: 7, url: '/copy'});
const wished = () => json(200, {message: 'Added to the wishlist', event_id: 8, already: false});

const run = async () => {
  // Build it
  let page = open();
  await page.press(page.build, offline);
  assert.equal(page.words(), OFFLINE + ONCE);
  enabled(page);
  assert.deepEqual(page.calls, [{url: '/build', method: 'POST', body: {lots: ['bag'], storages: [], csrf_token: 'token'}}]);
  await page.press(page.build, () => html(500));
  assert.equal(page.words(), FAULT + ONCE);
  enabled(page);
  await page.press(page.build, () => html(200));
  assert.equal(page.words(), FAULT + ONCE);
  enabled(page);
  await page.press(page.build, () => json(400, {message: 'The chosen stock holds nothing this set needs'}));
  assert.equal(page.words(), 'The chosen stock holds nothing this set needs');
  enabled(page);

  // Add to wishlist
  page = open();
  await page.press(page.wish, offline);
  assert.equal(page.words(), OFFLINE + REPEAT);
  enabled(page);
  await page.press(page.wish, () => html(500));
  assert.equal(page.words(), FAULT + REPEAT);
  enabled(page);
  await page.press(page.wish, () => json(200, {message: 'Already on the wishlist', event_id: null, already: true}));
  assert.equal(page.words(), 'Already on the wishlist');
  assert.equal(page.child('button'), undefined);

  // an abort shows nothing
  page = open();
  await page.press(page.build, aborted);
  assert.equal(page.words(), '');
  enabled(page);

  // Undo: a failure keeps the message's Undo and link, and Undo can be pressed again
  page = open();
  await page.press(page.build, built);
  assert.equal(page.words(), 'Made a copy Open the copy Undo');
  assert.equal(page.child('a').href, '/copy');
  assert.equal(page.build.disabled, true);
  assert.equal(page.wish.disabled, true);
  for (const [reply, cause] of [[offline, OFFLINE], [() => html(500), FAULT]]) {
    const undo = page.child('button');
    await page.press(undo, reply);
    assert.equal(undo.disabled, false);
    assert.equal(page.words(), cause + UNDO + ' Open the copy Undo');
    assert.equal(page.child('button').disabled, false);
    assert.equal(page.build.disabled, true, 'the copy is made: Build would make a second one');
    assert.equal(page.wish.disabled, true);
  }
  const shown = page.words();
  await page.press(page.child('button'), aborted);
  assert.equal(page.words(), shown);
  assert.equal(page.child('button').disabled, false);
  await page.press(page.child('button'), () => json(200, {message: 'Undone'}));
  assert.equal(page.reloads, 1);
  assert.deepEqual(page.calls[page.calls.length - 1], {url: '/undo', method: 'POST', body: {event_id: 7, csrf_token: 'token'}});

  // after a wish Build it still works, as before
  page = open();
  await page.press(page.wish, wished);
  assert.equal(page.words(), 'Added to the wishlist Undo');
  assert.equal(page.wish.disabled, true);
  assert.equal(page.build.disabled, false);

  // #1833: an error leaves the last message with its Undo, in both orders, and a later success replaces the error
  page = open();
  await page.press(page.wish, wished);
  for (const [reply, cause] of [[offline, OFFLINE], [() => html(500), FAULT]]) {
    await page.press(page.build, reply);
    assert.equal(page.words(), cause + ONCE + ' Added to the wishlist Undo');
    assert.equal(page.build.disabled, false);
  }
  await page.press(page.child('button'), () => json(200, {message: 'Undone'}));
  assert.equal(page.reloads, 1);
  assert.equal(page.calls[page.calls.length - 1].body.event_id, 8);
  page = open();
  await page.press(page.wish, wished);
  await page.press(page.build, offline);
  await page.press(page.build, built);
  assert.equal(page.words(), 'Made a copy Open the copy Undo');

  page = open();
  await page.press(page.build, built);
  page.wish.disabled = false;      // the page keeps it off after a copy was made; the message must hold without that
  await page.press(page.wish, offline);
  assert.equal(page.words(), OFFLINE + REPEAT + ' Made a copy Open the copy Undo');
  assert.equal(page.child('a').href, '/copy');
  await page.press(page.child('button'), () => json(200, {message: 'Undone'}));
  assert.equal(page.reloads, 1);
  assert.equal(page.calls[page.calls.length - 1].body.event_id, 7);

  // one request at a time
  page = open();
  let answer;
  page.reply = () => new Promise(resolve => { answer = resolve; });
  page.build.click();
  assert.equal(page.build.disabled, true);
  assert.equal(page.wish.disabled, true);
  page.build.click();
  page.wish.click();
  await settle();
  assert.equal(page.calls.length, 1);
  answer(built());
  await settle();
  assert.equal(page.words(), 'Made a copy Open the copy Undo');

  // Build it drawn disabled by the server (nothing in stock) stays so after a failed wish
  page = open({buildOff: true});
  await page.press(page.wish, offline);
  assert.equal(page.build.disabled, true);
  assert.equal(page.wish.disabled, false);

  console.log('Build Scout runtime passed');
};

run().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
