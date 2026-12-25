'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

(async () => {
  const file = path.join(__dirname, '..', 'static', 'web', 'toni', 'bw-model3d.js');
  const src = fs.readFileSync(file, 'utf8');

  const fnStart = src.indexOf('async function drawShareCardBlob(');
  assert.notEqual(fnStart, -1, 'drawShareCardBlob declaration not found');
  const nextFn = src.indexOf('\nfunction ', fnStart + 1);
  const nextAsyncFn = src.indexOf('\nasync function ', fnStart + 1);
  const ends = [nextFn, nextAsyncFn].filter(i => i >= 0);
  assert.ok(ends.length > 0, 'next top-level function declaration not found');
  const fnEnd = Math.min(...ends);
  const snippet = src.slice(fnStart, fnEnd);

  const ctx = new Proxy({}, {
    get(target, prop) {
      return prop in target ? target[prop] : () => {};
    },
    set(target, prop, value) {
      target[prop] = value;
      return true;
    },
  });

  const loadLogoCalls = [];
  let drawContainedCalls = 0;
  const context = vm.createContext({
    document: {
      createElement(tag) {
        assert.equal(tag, 'canvas');
        return {
          width: 0,
          height: 0,
          getContext() {
            return ctx;
          },
        };
      },
      querySelector() {
        return null;
      },
    },
    async loadLogo(url) {
      loadLogoCalls.push(url);
      return null;
    },
    measureEndCardStrip() {
      return { height: 100 };
    },
    shareCardLines() {
      return [];
    },
    shareCardNotMatchedLines() {
      return [];
    },
    shareCardLayout() {
      return { model: { x: 0, y: 0, w: 100, h: 100 }, rowsFit: 0, row: { pictureSize: 10, h: 10 } };
    },
    formatShareCredit() {
      return '';
    },
    activeCapture: null,
    async capturePicture() {
      throw new Error('capturePicture should not be called');
    },
    async loadBlobImage() {
      throw new Error('loadBlobImage should not be called');
    },
    drawContainedImage() {
      drawContainedCalls++;
      return false;
    },
    console,
  });

  vm.runInContext(snippet, context, { filename: file });

  const format = { width: 1080, height: 1080 };
  const data = { title: 'Castle', number: '6085', line: 'Castle', credit: null, lines: [], more: 0 };

  // a) no capture and no set image -> rejects with shareStep 'picture'
  await assert.rejects(
    () => context.drawShareCardBlob(format, data, null, null),
    err => {
      assert.equal(err.shareStep, 'picture');
      assert.equal(err.message, 'Picture capture failed');
      return true;
    },
  );

  // b) set image given, but loadLogo resolves null and drawContainedImage returns false -> rejects with shareStep 'picture'
  await assert.rejects(
    () => context.drawShareCardBlob(format, data, '/images/5', null),
    err => {
      assert.equal(err.shareStep, 'picture');
      assert.equal(err.message, 'Picture capture failed');
      return true;
    },
  );
  assert.ok(loadLogoCalls.includes('/images/5'), 'setImage was not passed to loadLogo');
  assert.equal(drawContainedCalls, 1);

  console.log('toni_model3d_share_card_runtime: ok');
})().catch(err => {
  console.error(`toni_model3d_share_card_runtime: FAIL - ${err && err.message ? err.message : err}`);
  process.exitCode = 1;
});
