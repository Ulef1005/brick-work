/* #2017: the Sets page's list state in a real browser, on the page the server renders.

    node tests/toni_saved_view_restore_runtime.cjs CHROME BASE_URL SCENARIO VIEW_ID */
const assert = require('node:assert/strict');
const {launch} = require('../scripts/chrome_launch.cjs');

const [chrome, base, scenario, viewId] = process.argv.slice(2);
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const ALL = '/collection/sets?view=all';
const READY = "document.readyState==='complete'&&!window.__old&&!!document.querySelector('[data-bc-list]:not([data-bc-pending])')";

async function open() {
 const browser = await launch(chrome, {extraArgs: ['--disable-features=BackForwardCache']});   // Back runs the page's script again
 const targets = await (await fetch('http://127.0.0.1:' + browser.port + '/json/list')).json();
 const socket = new WebSocket(targets.find(t => t.type === 'page').webSocketDebuggerUrl);
 await new Promise(resolve => socket.addEventListener('open', resolve));
 let id = 0;
 const pending = new Map();
 socket.addEventListener('message', event => {
  const data = JSON.parse(event.data);
  if (!pending.has(data.id)) return;
  const {resolve, reject} = pending.get(data.id);
  pending.delete(data.id);
  if (data.error) reject(new Error(JSON.stringify(data.error)));
  else resolve(data.result);
 });
 const call = (method, params = {}) => new Promise((resolve, reject) => {
  const n = ++id;
  pending.set(n, {resolve, reject});
  socket.send(JSON.stringify({id: n, method, params}));
 });
 const evaluate = async expression => {
  const r = await call('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true});
  if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails));
  return r.result.value;
 };
 await call('Page.enable');
 await call('Emulation.setDeviceMetricsOverride', {width: 1280, height: 900, deviceScaleFactor: 1, mobile: false});
 return {call, evaluate, close: async () => {socket.close(); await browser.stop();}};
}

async function main() {
 const page = await open();
 const {call, evaluate} = page;
 const until = async (expression, what) => {
  for (let i = 0; i < 200; i++) {
   try {if (await evaluate(expression)) return;} catch (_) { /* the page is changing */ }
   await delay(50);
  }
  throw new Error('Timed out: ' + what);
 };
 const arrive = async (act, what) => {
  await evaluate('window.__old=true');
  await act();
  await until(READY, what);
 };
 const goto = async path => {
  await call('Page.navigate', {url: base + path});
  await until(READY, path);
 };
 const click = selector => evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`);
 const press = (selector, what) => arrive(() => click(selector), what);
 const reload = () => arrive(() => call('Page.reload'), 'reload');
 const control = key => `document.querySelector('[data-bc-filter="${key}"]')`;
 const choose = async (key, value) => {
  await evaluate(`(()=>{const c=${control(key)};c.value=${JSON.stringify(value)};c.dispatchEvent(new Event('change',{bubbles:true}));})()`);
  assert.equal(await evaluate(control(key) + '.value'), value, key + ' offers ' + value);
 };
 const value = key => evaluate(control(key) + '.value');
 const chips = () => evaluate("[...document.querySelectorAll('[data-bc-chips] button')].filter(b=>b.textContent.includes('×')).map(b=>b.textContent)");
 const rows = () => evaluate("[...document.querySelectorAll('[data-bc-row]')].filter(n=>!n.hidden).map(n=>n.textContent)");
 const changed = () => evaluate("!!document.querySelector('[data-bp-view-changed]')");
 const currentPage = () => evaluate("document.querySelector('[data-bc-pager] [aria-current=page]')?.textContent");

 const scenarios = {
  async back_restores_page_and_filters() {
   await goto(ALL);
   await choose('theme', 'Space');
   await click('[data-bc-pager] [aria-label="Page 2"]');
   assert.equal(await currentPage(), '2');
   const before = await rows();
   await evaluate('window.scrollTo(0,400)');
   const scroll = await evaluate('window.scrollY');
   assert.ok(scroll > 0, 'the page scrolls');
   await evaluate("window.__old=true;document.querySelector('[data-bc-item-link]').click()");
   await until("document.readyState==='complete'&&!window.__old", 'the set page');
   await arrive(() => evaluate('history.back()'), 'back on the list');
   assert.equal(await value('theme'), 'Space');
   assert.equal(await currentPage(), '2');
   assert.deepEqual(await rows(), before);
   await until(`Math.abs(window.scrollY-${scroll})<50`, 'the scroll position');
  },

  async view_press_starts_from_the_view() {
   await goto('/collection/sets?view=' + viewId);
   assert.equal(await value('theme'), 'Space');
   await choose('theme', '');
   assert.equal(await changed(), true);
   await press('[data-bp-view=""]', 'All sets');
   await press(`[data-bp-view="${viewId}"]`, 'the view');
   assert.equal(await value('theme'), 'Space');
   assert.equal(await changed(), false);
  },

  async reload_restores_unsaved_changes() {
   await goto('/collection/sets?view=' + viewId);
   await choose('theme', '');
   await reload();
   assert.equal(await value('theme'), '');
   assert.equal(await changed(), true);
   await goto(ALL);
   await choose('theme', 'Space');
   await reload();
   assert.equal(await value('theme'), 'Space');
  },

  async stored_filter_without_control_is_live() {
   await goto('/collection/sets?view=' + viewId);
   const labels = await chips();
   assert.ok(labels.includes('Subtheme: Castle ×'), labels.join(', '));
   assert.ok(labels.includes('Flag: Checked ×'), labels.join(', '));
   assert.ok(!labels.some(l => l.includes('(deleted)')), labels.join(', '));
   const count = Number(await evaluate(`document.querySelector('[data-bp-view="${viewId}"] .v-n').textContent.trim()`));
   assert.ok(count > 0, 'the view has sets');
   assert.equal((await rows()).length, count, 'the list has the sets the button counts');
   assert.equal(await changed(), false, 'no Changed bar');
  },

  async recreated_tag_after_back_is_live() {
   await goto('/collection/sets?view=' + viewId);
   assert.ok((await chips()).some(l => l.includes('Vintage (deleted)')));
   await click('[data-bc-gone-filter="tag"]');
   await choose('tag', 'Vintage');
   assert.ok((await rows()).length > 0, 'the new tag has a set');
   await reload();
   assert.equal(await value('tag'), 'Vintage');
   const labels = await chips();
   assert.ok(!labels.some(l => l.includes('(deleted)')), labels.join(', '));
   assert.ok((await rows()).length > 0, 'the list is not empty after reload');
  },
 };

 try {
  assert.ok(scenarios[scenario], 'Unknown scenario: ' + scenario);
  await scenarios[scenario]();
  console.log(`Saved view restore runtime: ${scenario} passed`);
 } finally {
  await page.close();
 }
}

main().catch(error => {console.error(error.stack || error); process.exit(1);});
