/* Headless Chrome CDP runner for tests/test_model3d_standin_browser.py (#1698). */
const fs = require('node:fs');
const path = require('node:path');
const {launch} = require('../scripts/chrome_launch.cjs');

const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const CANVAS_SELECTOR = 'canvas[data-bw-model3d]';
const DEFAULT_TIMEOUT_MS = 45000;

async function connectPage(port) {
  const targets = await (await fetch('http://127.0.0.1:' + port + '/json/list', {signal: AbortSignal.timeout(5000)})).json();
  const target = targets.find(t => t.type === 'page');
  if (!target || !target.webSocketDebuggerUrl) throw new Error('no page target on CDP port ' + port);
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, {once: true});
    ws.addEventListener('error', reject, {once: true});
  });
  let nextId = 0;
  const pending = new Map();
  const listeners = new Set();
  ws.addEventListener('message', event => {
    const msg = JSON.parse(event.data);
    if (msg.id && pending.has(msg.id)) {
      const entry = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) entry.reject(new Error(msg.error.message || JSON.stringify(msg.error)));
      else entry.resolve(msg.result);
    } else if (msg.method) {
      for (const fn of listeners) fn(msg);
    }
  });
  ws.addEventListener('close', () => {
    for (const entry of pending.values()) entry.reject(new Error('CDP socket closed'));
    pending.clear();
  });
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++nextId;
    const timer = setTimeout(() => {
      if (pending.has(id)) {
        pending.delete(id);
        reject(new Error('CDP timeout for ' + method));
      }
    }, 30000);
    pending.set(id, {
      resolve: value => { clearTimeout(timer); resolve(value); },
      reject: err => { clearTimeout(timer); reject(err); },
    });
    ws.send(JSON.stringify({id, method, params}));
  });
  const evaluate = async expression => {
    const res = await send('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true});
    if (res.exceptionDetails) {
      const desc = res.exceptionDetails.exception ? res.exceptionDetails.exception.description : res.exceptionDetails.text;
      throw new Error('page eval error: ' + desc);
    }
    return res.result ? res.result.value : undefined;
  };
  const onEvent = fn => { listeners.add(fn); return () => listeners.delete(fn); };
  return {send, evaluate, onEvent, close: () => { try { ws.close(); } catch {} }};
}

function attachErrorLog(page) {
  page.onEvent(msg => {
    if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') {
      const text = (msg.params.args || []).map(a => a.value !== undefined ? String(a.value) : (a.description || a.type)).join(' ');
      console.error('[console.error]', text);
    } else if (msg.method === 'Runtime.exceptionThrown') {
      const d = msg.params.exceptionDetails || {};
      console.error('[pageerror]', d.exception ? d.exception.description : d.text);
    } else if (msg.method === 'Log.entryAdded' && msg.params.entry && msg.params.entry.level === 'error') {
      const e = msg.params.entry;
      console.error('[log.error]', e.text, e.url || '');
    }
  });
}

async function navigate(page, url) {
  const nav = await page.send('Page.navigate', {url});
  if (nav && nav.errorText) throw new Error('navigation failed for ' + url + ': ' + nav.errorText);
}

async function readStillCount(url) {
  const resp = await fetch(url, {signal: AbortSignal.timeout(5000)});
  if (!resp.ok) throw new Error('still count fetch failed: ' + resp.status);
  return Number((await resp.text()).trim());
}

async function waitForViewer(page, url, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  let reason = 'not started';
  while (Date.now() < deadline) {
    const probe = await page.evaluate(`(() => {
      if (document.readyState !== 'complete') return {ok: false, reason: 'document loading'};
      const c = document.querySelector(${JSON.stringify(CANVAS_SELECTOR)});
      if (!c) return {ok: false, reason: 'no canvas[data-bw-model3d]'};
      const r = c.getBoundingClientRect();
      const st = getComputedStyle(c);
      if (st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0 || r.width < 10 || r.height < 10) {
        return {ok: false, reason: 'canvas not visible or zero size: ' + Math.round(r.width) + 'x' + Math.round(r.height)};
      }
      if (document.querySelector('[data-state-url]') && !document.querySelector('[data-bm-gaps]')) {
        const fetched = performance.getEntriesByType('resource').some(e => e.name.includes('/models/copy-state/'));
        if (!fetched) return {ok: false, reason: 'waiting for /models/copy-state/'};
      }
      return {ok: true};
    })()`);
    if (probe && probe.ok) {
      await delay(1500);
      return;
    }
    reason = probe ? probe.reason : 'empty probe';
    await delay(100);
  }
  throw new Error('timed out after ' + timeoutMs + ' ms on ' + url + ': ' + reason);
}

async function shotElement(page, selector, outPath) {
  const clip = await page.evaluate(`(() => {
    const el = document.querySelector(${JSON.stringify(selector)});
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return {
      x: Math.max(0, Math.floor(r.left + window.scrollX)),
      y: Math.max(0, Math.floor(r.top + window.scrollY)),
      width: Math.ceil(r.width),
      height: Math.ceil(r.height),
      scale: 1,
    };
  })()`);
  if (!clip || clip.width < 1 || clip.height < 1) {
    throw new Error('element missing or empty for screenshot: ' + selector);
  }
  const {data} = await page.send('Page.captureScreenshot', {
    format: 'png',
    captureBeyondViewport: true,
    clip,
  });
  fs.mkdirSync(path.dirname(outPath), {recursive: true});
  fs.writeFileSync(outPath, Buffer.from(data, 'base64'));
}

async function runJob(page, job) {
  const timeoutMs = job.timeoutMs || DEFAULT_TIMEOUT_MS;
  const result = {url: job.url};
  if (job.waitStill) {
    const stillUrl = job.stillUrl || new URL('/__still_count', job.url).href;
    const before = await readStillCount(stillUrl);
    await navigate(page, job.url);
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const now = await readStillCount(stillUrl);
      if (now > before) {
        result.stillCount = now;
        if (job.resultFile) {
          fs.mkdirSync(path.dirname(job.resultFile), {recursive: true});
          fs.writeFileSync(job.resultFile, JSON.stringify(result));
        }
        return result;
      }
      await delay(250);
    }
    throw new Error('timed out after ' + timeoutMs + ' ms waiting for still POST on ' + job.url);
  }
  await navigate(page, job.url);
  await waitForViewer(page, job.url, timeoutMs);
  if (job.preClick) {
    const preClicked = await page.evaluate(`(() => {
      const el = document.querySelector(${JSON.stringify(job.preClick)});
      if (!el) return {ok: false};
      el.click();
      return {ok: true};
    })()`);
    if (!preClicked || !preClicked.ok) throw new Error('preClick target not found: ' + job.preClick);
    await delay(800);
  }
  if (job.saveOut) {
    const playBtn = '[data-bm-play]';
    const saveBtn = '[data-bm-save="wide"]';
    const started = await page.evaluate(`(() => {
      const el = document.querySelector(${JSON.stringify(playBtn)});
      if (!el) return {ok: false};
      el.click();
      return {ok: true};
    })()`);
    if (!started || !started.ok) throw new Error('play button not found: ' + playBtn);
    const saveTimeoutMs = job.saveTimeoutMs || 60000;
    const deadline = Date.now() + saveTimeoutMs;
    let ready = false;
    while (Date.now() < deadline) {
      ready = await page.evaluate(`(() => {
        const el = document.querySelector(${JSON.stringify(saveBtn)});
        if (!el || el.disabled || el.hidden || el.getAttribute('aria-disabled') === 'true' || el.closest('[hidden]')) return false;
        const st = getComputedStyle(el);
        const r = el.getBoundingClientRect();
        return st.display !== 'none' && st.visibility !== 'hidden' && Number(st.opacity) !== 0 && r.width > 0 && r.height > 0;
      })()`);
      if (ready) break;
      await delay(250);
    }
    if (!ready) throw new Error('timed out after ' + saveTimeoutMs + ' ms waiting for ' + saveBtn + ' on ' + job.url);
    await page.evaluate(`(() => {
      for (const name of ['canShare', 'share']) {
        Object.defineProperty(navigator, name, {value: undefined, configurable: true, writable: true});
      }
      window.__bwSavedBlob = null;
      const origCreate = URL.__bwOrigCreateObjectURL || URL.createObjectURL.bind(URL);
      URL.__bwOrigCreateObjectURL = origCreate;
      URL.createObjectURL = function(blob) {
        if (blob instanceof Blob && (!blob.type || blob.type.startsWith('image/'))) {
          window.__bwSavedBlob = blob;
        }
        return origCreate(blob);
      };
      const el = document.querySelector(${JSON.stringify(saveBtn)});
      if (!el) throw new Error('save button not found: ' + ${JSON.stringify(saveBtn)});
      el.click();
    })()`);
    const blobDeadline = Date.now() + 30000;
    let savedBase64 = null;
    while (Date.now() < blobDeadline) {
      savedBase64 = await page.evaluate(`(() => {
        const blob = window.__bwSavedBlob;
        if (!blob) return null;
        return new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => {
            const s = String(reader.result || '');
            const i = s.indexOf(',');
            resolve(i >= 0 ? s.slice(i + 1) : s);
          };
          reader.onerror = () => reject(reader.error || new Error('FileReader failed'));
          reader.readAsDataURL(blob);
        });
      })()`);
      if (savedBase64) break;
      await delay(200);
    }
    if (!savedBase64) throw new Error('timed out waiting for saved picture blob from ' + saveBtn);
    fs.mkdirSync(path.dirname(job.saveOut), {recursive: true});
    fs.writeFileSync(job.saveOut, Buffer.from(savedBase64, 'base64'));
  }
  if (job.out) {
    await shotElement(page, CANVAS_SELECTOR, job.out);
  }
  if (job.click) {
    const clicked = await page.evaluate(`(() => {
      const el = document.querySelector(${JSON.stringify(job.click)});
      if (!el) return {ok: false};
      el.click();
      return {ok: true};
    })()`);
    if (!clicked || !clicked.ok) throw new Error('click target not found: ' + job.click);
    await delay(800);
    result.ariaPressed = await page.evaluate(`(() => {
      const el = document.querySelector(${JSON.stringify(job.click)});
      return el ? el.getAttribute('aria-pressed') : null;
    })()`);
    if (job.clickOut) {
      await shotElement(page, CANVAS_SELECTOR, job.clickOut);
    }
  }
  if (job.extraSelector && job.extraOut) {
    await shotElement(page, job.extraSelector, job.extraOut);
  }
  if (job.resultFile) {
    fs.mkdirSync(path.dirname(job.resultFile), {recursive: true});
    fs.writeFileSync(job.resultFile, JSON.stringify(result));
  }
  return result;
}

async function main() {
  const [chrome, jobsPath] = process.argv.slice(2);
  if (!chrome || !jobsPath) {
    console.error('usage: node tests/toni_model3d_standin_browser.cjs <chrome> <jobs.json>');
    process.exit(1);
  }
  const jobs = JSON.parse(fs.readFileSync(jobsPath, 'utf8'));
  let browser = null;
  let page = null;
  try {
    browser = await launch(chrome, {
      extraArgs: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'],
    });
    page = await connectPage(browser.port);
    attachErrorLog(page);
    await page.send('Page.enable');
    await page.send('Runtime.enable');
    await page.send('Log.enable');
    await page.send('Network.enable');
    await page.send('Network.setCacheDisabled', {cacheDisabled: true});
    await page.send('Emulation.setDeviceMetricsOverride', {width: 1280, height: 1400, deviceScaleFactor: 1, mobile: false});
    const results = [];
    for (const job of jobs) {
      results.push(await runJob(page, job));
    }
    console.log(JSON.stringify(results));
  } finally {
    if (page) page.close();
    if (browser) await browser.stop();
  }
}

main().catch(err => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
