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
   const initialView = await evaluate("JSON.parse(document.querySelector('[data-bp-open-view]').textContent)");
   const oldTagId = initialView.flag_ids?.tag;
   assert.ok((await chips()).some(l => l.includes('Vintage (deleted)')));
   await click('[data-bc-gone-filter="tag"]');
   assert.equal(await changed(), true, 'Changed appears after removing deleted chip');
   await choose('tag', 'Vintage');
   assert.ok((await rows()).length > 0, 'the new tag has a set');
   assert.equal(await changed(), true, 'Changed still shows after picking recreated tag');
   await reload();
   assert.equal(await value('tag'), 'Vintage');
   const labels = await chips();
   assert.ok(!labels.some(l => l.includes('(deleted)')), labels.join(', '));
   assert.ok((await rows()).length > 0, 'the list is not empty after reload');
   assert.equal(await changed(), true, 'Changed still shows after reload');
   await arrive(() => click('[data-bp-view-save-changes]'), 'save changes');
   assert.equal(await changed(), false, 'no Changed bar after Save changes');
   assert.equal(await value('tag'), 'Vintage');
   assert.ok(!(await chips()).some(l => l.includes('(deleted)')));
   assert.ok((await rows()).length > 0, 'the list is not empty after Save changes');
   const afterView = await evaluate("JSON.parse(document.querySelector('[data-bp-open-view]').textContent)");
   assert.ok(!afterView.gone?.tag, 'tag is no longer marked gone');
   assert.notEqual(afterView.flag_ids?.tag, oldTagId, 'saved view binds the new tag id');
  },

  async deleted_target_in_other_tab_shows_deleted_chip() {
   await goto('/collection/sets?view=' + viewId);
   const initialView = await evaluate("JSON.parse(document.querySelector('[data-bp-open-view]').textContent)");
   const flagId = initialView.flag_ids?.flag;
   assert.ok(flagId, 'view holds flag id');
   assert.ok((await chips()).includes('Flag: Rare ×'));
   assert.ok((await rows()).length > 0);
   assert.equal(await changed(), false);
   const archived = await fetch(base + '/__test__/archive/' + encodeURIComponent(flagId), {method: 'POST'});
   assert.equal(archived.status, 200);
   await reload();
   const labels = await chips();
   assert.ok(labels.includes('Flag: Rare (deleted) ×'), 'expected deleted chip with server name, got: ' + labels.join(', '));
   assert.ok(!labels.some(l => l.includes(flagId)), 'must not show raw uuid: ' + labels.join(', '));
   assert.equal((await rows()).length, 0, 'list is empty when target is deleted');
   assert.equal(await changed(), false, 'no Changed bar on unmodified server-gone view');
   await reload();    // the state saved with the chip must keep it
   assert.ok((await chips()).includes('Flag: Rare (deleted) ×'), 'still deleted after a second reload');
   assert.equal((await rows()).length, 0, 'still empty after a second reload');
  },

  async pre_deploy_saved_without_gone_keeps_server_gone() {
   await goto('/collection/sets?view=' + viewId);
   const openView = await evaluate("JSON.parse(document.querySelector('[data-bp-open-view]').textContent)");
   const flagId = openView.flag_ids?.flag;
   const key = 'bw-collection-list:/collection/sets?view=' + viewId + ':0';
   const preDeploy = {
    query: '',
    sort: 'number',
    direction: 'asc',
    group: '',
    filters: {flag: openView.filters.flag},
    limit: 60,
    openViewId: viewId,
    updatedAt: openView.updated_at,
   };
   await evaluate(`sessionStorage.setItem(${JSON.stringify(key)}, ${JSON.stringify(JSON.stringify(preDeploy))})`);
   await reload();
   const labels = await chips();
   assert.ok(labels.includes('Flag: Rare (deleted) ×'), 'expected deleted chip with server name, got: ' + labels.join(', '));
   assert.ok(!labels.some(l => flagId && l.includes(flagId)), 'must not show raw uuid: ' + labels.join(', '));
   assert.equal((await rows()).length, 0, 'list is empty when server marks target gone');
   assert.equal(await changed(), false, 'no Changed bar');
  },

  async stale_updated_at_dropped_on_reload() {
   await goto('/collection/sets?view=' + viewId);
   const key = 'bw-collection-list:/collection/sets?view=' + viewId + ':0';
   const beforeView = await evaluate("JSON.parse(document.querySelector('[data-bp-open-view]').textContent)");
   assert.ok(beforeView.updated_at, 'open view carries updated_at');
   const storedBefore = await evaluate(`JSON.parse(sessionStorage.getItem(${JSON.stringify(key)}))`);
   assert.equal(storedBefore.updatedAt, beforeView.updated_at, 'sessionStorage keeps view updated_at');
   assert.equal(await value('theme'), 'Space');
   assert.equal(await changed(), false);
   const updated = await fetch(base + '/__test__/update_view/' + encodeURIComponent(viewId), {method: 'POST'});
   assert.equal(updated.status, 200);
   await reload();
   const afterView = await evaluate("JSON.parse(document.querySelector('[data-bp-open-view]').textContent)");
   assert.notEqual(afterView.updated_at, beforeView.updated_at, 'view updated_at changed');
   assert.equal(await value('theme'), '', 'stale saved filter is dropped on reload');
   assert.equal(await evaluate("document.querySelector('[data-bc-direction]').value"), 'desc', 'new view direction is shown');
   assert.equal(await changed(), false, 'no Changed bar after reload');
   const storedAfter = await evaluate(`JSON.parse(sessionStorage.getItem(${JSON.stringify(key)}))`);
   assert.equal(storedAfter.updatedAt, afterView.updated_at, 'sessionStorage records new updated_at');
  },

  async same_named_flag_and_tag_keep_ids_on_save() {
   await goto('/collection/sets?view=' + viewId);
   const openView = await evaluate("JSON.parse(document.querySelector('[data-bp-open-view]').textContent)");
   const flagId = openView.flag_ids?.flag;
   const tagId = openView.flag_ids?.tag;
   assert.ok(flagId && tagId && flagId !== tagId, 'flag and tag have distinct ids');
   assert.equal(await changed(), false, 'no Changed bar on open');
   await choose('theme', 'Space');
   assert.equal(await changed(), true, 'Changed bar appears after edit');
   await evaluate(`(()=>{const orig=window.fetch;window.fetch=function(url,init){if(String(url).includes('/collection/views/change')&&init&&init.body)sessionStorage.setItem('__test_change',init.body);return orig.call(this,url,init);};})()`);
   await arrive(() => click('[data-bp-view-save-changes]'), 'save changes');
   const sent = await evaluate("JSON.parse(sessionStorage.getItem('__test_change')||'null')");
   assert.ok(sent, 'change request was sent');
   assert.equal(sent.filters.flag, flagId, 'flag id preserved in change request');
   assert.equal(sent.filters.tag, tagId, 'tag id preserved in change request');
   assert.equal(sent.filters.theme, 'Space');
   assert.equal(await changed(), false, 'no Changed bar after reload');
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
