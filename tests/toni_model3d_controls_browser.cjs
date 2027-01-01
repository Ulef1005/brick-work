/* Headless Chrome CDP runner for tests/test_model3d_controls_browser.py (#1699). */
const fs = require('node:fs');
const path = require('node:path');
const {launch} = require('../scripts/chrome_launch.cjs');

const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const CANVAS_SELECTOR = 'canvas[data-bw-model3d]';
const DEFAULT_TIMEOUT_MS = 90000;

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
    }, 120000);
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

async function waitForExpr(page, expr, timeoutMs, url) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (await page.evaluate(expr)) return;
    await delay(100);
  }
  throw new Error('timed out after ' + timeoutMs + ' ms waiting for expression on ' + url + ': ' + expr);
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

// A real mouse click at `at` (fractions of the element's box).
async function clickElement(page, selector, at = [0.5, 0.5]) {
  const point = await page.evaluate(`(() => {
    const el = document.querySelector(${JSON.stringify(selector)});
    if (!el) return null;
    el.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
    const r = el.getBoundingClientRect();
    return {x: r.left + r.width * ${Number(at[0])}, y: r.top + r.height * ${Number(at[1])}};
  })()`);
  if (!point) throw new Error('element missing for click: ' + selector);
  await page.send('Input.dispatchMouseEvent', {type: 'mouseMoved', ...point});
  await page.send('Input.dispatchMouseEvent', {type: 'mousePressed', button: 'left', clickCount: 1, ...point});
  await page.send('Input.dispatchMouseEvent', {type: 'mouseReleased', button: 'left', clickCount: 1, ...point});
}

async function runJob(page, job) {
  const timeoutMs = job.timeoutMs || DEFAULT_TIMEOUT_MS;
  const values = {};
  const errors = [];
  const offError = page.onEvent(msg => {
    if (msg.method === 'Runtime.exceptionThrown') {
      const d = msg.params.exceptionDetails || {};
      errors.push(d.exception ? d.exception.description : d.text);
    }
  });
  let preloadId = null;
  try {
    if (job.preload) {
      const added = await page.send('Page.addScriptToEvaluateOnNewDocument', {source: job.preload});
      preloadId = added && added.identifier ? added.identifier : null;
    }
    await navigate(page, job.url);
    if (job.waitViewer !== false) {
      await waitForViewer(page, job.url, timeoutMs);
    }
    for (const step of job.steps || []) {
      if (step.eval !== undefined) {
        const value = await page.evaluate(step.eval);
        if (step.as !== undefined) values[step.as] = value;
      } else if (step.waitFor !== undefined) {
        await waitForExpr(page, step.waitFor, step.timeoutMs || timeoutMs, job.url);
      } else if (step.sleep !== undefined) {
        await delay(step.sleep);
      } else if (step.shot !== undefined) {
        await shotElement(page, step.shot, step.out);
      } else if (step.click !== undefined) {
        await clickElement(page, step.click, step.at);
      } else {
        throw new Error('unknown step: ' + JSON.stringify(step));
      }
    }
  } finally {
    offError();
    if (preloadId) {
      try { await page.send('Page.removeScriptToEvaluateOnNewDocument', {identifier: preloadId}); } catch {}
    }
  }
  return {values, errors};
}

async function main() {
  const [chrome, jobsPath] = process.argv.slice(2);
  if (!chrome || !jobsPath) {
    console.error('usage: node tests/toni_model3d_controls_browser.cjs <chrome> <jobs.json>');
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
