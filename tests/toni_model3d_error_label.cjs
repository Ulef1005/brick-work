'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function makeTextNode(value) {
  return {
    nodeType: 3,
    nodeValue: String(value),
    get textContent() {
      return this.nodeValue;
    },
    set textContent(v) {
      this.nodeValue = String(v);
    },
  };
}

function makeElement(tag) {
  return {
    tagName: tag.toUpperCase(),
    nodeType: 1,
    attributes: Object.create(null),
    childNodes: [],
    dataset: Object.create(null),
    setAttribute(name, value) {
      this.attributes[name] = String(value);
    },
    getAttribute(name) {
      return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null;
    },
    hasAttribute(name) {
      return Object.prototype.hasOwnProperty.call(this.attributes, name);
    },
    appendChild(node) {
      this.childNodes.push(node);
      return node;
    },
    removeChild(node) {
      const idx = this.childNodes.indexOf(node);
      if (idx === -1) throw new Error('Node not found');
      this.childNodes.splice(idx, 1);
      return node;
    },
    querySelector(selector) {
      const attrMatch = /^\[([a-z0-9-]+)\]$/i.exec(selector);
      if (!attrMatch) throw new Error(`Unsupported selector: ${selector}`);
      const attr = attrMatch[1];
      for (const child of this.childNodes) {
        if (child.nodeType === 1) {
          if (child.hasAttribute(attr)) return child;
          const nested = child.querySelector(selector);
          if (nested) return nested;
        }
      }
      return null;
    },
    get textContent() {
      return this.childNodes.map(n => (n.nodeType === 3 ? n.nodeValue : n.textContent)).join('');
    },
    set textContent(value) {
      this.childNodes = value === '' ? [] : [makeTextNode(value)];
    },
  };
}

try {
  const file = path.join(__dirname, '..', 'static', 'web', 'toni', 'bw-model3d.js');
  const src = fs.readFileSync(file, 'utf8');

  const constMatch = src.match(/^const SHARE_FAIL_RESET_MS = [^;]+;/m);
  assert.ok(constMatch, 'SHARE_FAIL_RESET_MS declaration not found');

  const fnStart = src.indexOf('\nfunction showTemporaryError(');
  assert.notEqual(fnStart, -1, 'showTemporaryError declaration not found');
  const fnEnd = src.indexOf('\nfunction truncateText(', fnStart + 1);
  assert.notEqual(fnEnd, -1, 'truncateText declaration not found');
  const snippet = `${constMatch[0]}\n${src.slice(fnStart + 1, fnEnd)}`;

  let nextTimerId = 1;
  const timers = new Map();
  const cleared = [];
  const context = vm.createContext({
    document: { createElement: makeElement },
    setTimeout(fn, ms) {
      const id = nextTimerId++;
      timers.set(id, { fn, ms });
      return id;
    },
    clearTimeout(id) {
      cleared.push(id);
      timers.delete(id);
    },
  });

  vm.runInContext(snippet, context, { filename: file });
  const resetMs = vm.runInContext('SHARE_FAIL_RESET_MS', context);

  const svg = makeElement('svg');
  svg.isMarkerSvg = true;
  const btn = makeElement('button');
  btn.appendChild(svg);
  btn.appendChild(makeTextNode('Share picture'));

  context.showTemporaryError(btn, 'Saving failed');
  assert.equal(btn.childNodes.length, 2);
  assert.equal(btn.childNodes[0], svg);
  assert.equal(btn.childNodes[0].isMarkerSvg, true);
  const label = btn.querySelector('[data-bm-label]');
  assert.ok(label, 'label span not created');
  assert.equal(label.textContent, 'Saving failed');
  assert.equal(btn.dataset.bmOrigLabel, 'Share picture');
  assert.equal(timers.size, 1);
  const firstTimerId = Number(btn.dataset.bmFailTimer);
  const firstTimer = timers.get(firstTimerId);
  assert.ok(firstTimer, 'timer callback not recorded');
  assert.equal(firstTimer.ms, resetMs);

  firstTimer.fn();
  assert.equal(btn.childNodes.length, 2);
  assert.equal(btn.childNodes[0], svg);
  assert.equal(btn.childNodes[0].isMarkerSvg, true);
  assert.equal(btn.querySelector('[data-bm-label]').textContent, 'Share picture');
  assert.equal(btn.dataset.bmOrigLabel, undefined);
  assert.equal(btn.dataset.bmFailTimer, undefined);

  context.showTemporaryError(btn, 'First error');
  const secondTimerId = Number(btn.dataset.bmFailTimer);
  context.showTemporaryError(btn, 'Second error');
  assert.ok(cleared.includes(secondTimerId), 'previous timer was not cleared');
  assert.equal(btn.childNodes[0], svg);
  assert.equal(btn.childNodes[0].isMarkerSvg, true);
  assert.equal(btn.querySelector('[data-bm-label]').textContent, 'Second error');
  assert.equal(btn.dataset.bmOrigLabel, 'Share picture');

  const thirdTimerId = Number(btn.dataset.bmFailTimer);
  timers.get(thirdTimerId).fn();
  assert.equal(btn.childNodes[0], svg);
  assert.equal(btn.querySelector('[data-bm-label]').textContent, 'Share picture');
  assert.equal(btn.dataset.bmOrigLabel, undefined);
  assert.equal(btn.dataset.bmFailTimer, undefined);

  console.log('toni_model3d_error_label: ok');
} catch (err) {
  console.error(`toni_model3d_error_label: FAIL - ${err && err.message ? err.message : err}`);
  process.exitCode = 1;
}
