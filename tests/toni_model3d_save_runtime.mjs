import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const saveUrl = pathToFileURL(path.join(__dirname, '..', 'static', 'web', 'toni', 'bw-model3d-save.js')).href;
const { canShareFile, shareOrDownload, describeShareFailure } = await import(saveUrl);

function makeDocStub() {
  const created = [];
  const appended = [];
  return {
    created,
    appended,
    body: {
      appendChild(node) {
        appended.push(node);
      },
    },
    createElement(tag) {
      const el = {
        tag,
        href: '',
        download: '',
        style: {},
        clickCalls: 0,
        removeCalls: 0,
        click() {
          el.clickCalls += 1;
        },
        remove() {
          el.removeCalls += 1;
        },
      };
      created.push({ tag, el });
      return el;
    },
  };
}

function makeUrlStub() {
  const createCalls = [];
  const revokeCalls = [];
  return {
    createCalls,
    revokeCalls,
    createObjectURL(blob) {
      createCalls.push(blob);
      return `blob:stub-${createCalls.length}`;
    },
    revokeObjectURL(url) {
      revokeCalls.push(url);
    },
  };
}

const sampleFile = new File(['x'], 'test.png', { type: 'image/png' });
assert.equal(canShareFile({}, sampleFile), false);
const canShareArgs = [];
assert.equal(
  canShareFile(
    {
      canShare: (arg) => {
        canShareArgs.push(arg);
        return true;
      },
      share: () => {},
    },
    sampleFile,
  ),
  true,
);
assert.equal(canShareArgs.length, 1);
assert.deepEqual(canShareArgs[0], { files: [sampleFile] });
assert.equal(canShareArgs[0].files[0], sampleFile);
assert.equal(canShareFile({ canShare: () => false, share: () => {} }, sampleFile), false);
assert.equal(canShareFile({ canShare: () => true }, sampleFile), false);
assert.equal(canShareFile({ canShare: () => { throw new Error('x'); }, share: () => {} }, sampleFile), false);
assert.equal(canShareFile(null, sampleFile), false);

{
  const blob = new Blob(['x'], { type: 'image/png' });
  const shareCalls = [];
  const nav = {
    canShare: () => true,
    share: async (data) => {
      shareCalls.push(data);
    },
  };
  const doc = makeDocStub();
  const urlApi = makeUrlStub();
  const result = await shareOrDownload({
    blob,
    filename: '6085-1-missing-square.png',
    nav,
    doc,
    urlApi,
  });
  assert.equal(result, 'shared');
  assert.equal(shareCalls.length, 1);
  assert.equal(shareCalls[0].files.length, 1);
  const f = shareCalls[0].files[0];
  assert.equal(f instanceof File, true);
  assert.equal(f.name, '6085-1-missing-square.png');
  assert.equal(f.type, 'image/png');
  assert.equal(urlApi.createCalls.length, 0);
  assert.equal(doc.created.length, 0);
}

{
  const blob = new Blob(['x'], { type: 'image/png' });
  const nav = {
    canShare: () => true,
    share: async () => {
      const err = new Error('aborted');
      err.name = 'AbortError';
      throw err;
    },
  };
  const doc = makeDocStub();
  const urlApi = makeUrlStub();
  const result = await shareOrDownload({
    blob,
    filename: '6085-1-missing-square.png',
    nav,
    doc,
    urlApi,
  });
  assert.equal(result, 'cancelled');
  assert.equal(urlApi.createCalls.length, 0);
  assert.equal(doc.created.length, 0);
}

{
  const blob = new Blob(['x'], { type: 'image/png' });
  const boom = new Error('boom');
  const nav = {
    canShare: () => true,
    share: async () => {
      throw boom;
    },
  };
  const doc = makeDocStub();
  const urlApi = makeUrlStub();
  const result = await shareOrDownload({
    blob,
    filename: '6085-1-missing-square.png',
    nav,
    doc,
    urlApi,
    revokeMs: 1,
  });
  assert.equal(result, 'downloaded');   // a share failure other than a cancel falls back to the download
  assert.equal(urlApi.createCalls.length, 1);
  assert.equal(doc.created.length, 1);
}

{
  const blob = new Blob(['x'], { type: 'image/png' });
  const doc = makeDocStub();
  const urlApi = makeUrlStub();
  const result = await shareOrDownload({
    blob,
    filename: '6085-1-missing-portrait.png',
    nav: {},
    doc,
    urlApi,
    revokeMs: 5,
  });
  assert.equal(result, 'downloaded');
  assert.deepEqual(urlApi.createCalls, [blob]);
  assert.equal(doc.created.length, 1);
  assert.equal(doc.created[0].tag, 'a');
  const link = doc.created[0].el;
  assert.equal(link.href, 'blob:stub-1');
  assert.equal(link.download, '6085-1-missing-portrait.png');
  assert.equal(link.style.display, 'none');
  assert.deepEqual(doc.appended, [link]);
  assert.equal(link.clickCalls, 1);
  assert.equal(link.removeCalls, 1);
  assert.deepEqual(urlApi.revokeCalls, []);
  await new Promise((r) => setTimeout(r, 30));
  assert.deepEqual(urlApi.revokeCalls, ['blob:stub-1']);
}

{
  const blob = new Blob(['x'], { type: 'image/png' });
  const nav = {
    canShare() {
      throw new Error('unsupported');
    },
    share() {},
  };
  const doc = makeDocStub();
  const urlApi = makeUrlStub();
  const result = await shareOrDownload({
    blob,
    filename: '6085-1-missing-square.png',
    nav,
    doc,
    urlApi,
    revokeMs: 5,
  });
  assert.equal(result, 'downloaded');
  assert.equal(urlApi.createCalls.length, 1);
  assert.equal(doc.created.length, 1);
  await new Promise((r) => setTimeout(r, 30));
  assert.deepEqual(urlApi.revokeCalls, ['blob:stub-1']);
}

{
  const blob = new Blob(['x'], { type: '' });
  const shareCalls = [];
  const nav = {
    canShare: () => true,
    share: async (data) => {
      shareCalls.push(data);
    },
  };
  const doc = makeDocStub();
  const urlApi = makeUrlStub();
  const result = await shareOrDownload({
    blob,
    filename: 'model-missing-square.png',
    nav,
    doc,
    urlApi,
  });
  assert.equal(result, 'shared');
  assert.equal(shareCalls.length, 1);
  assert.equal(shareCalls[0].files[0].type, 'image/png');
}

{
  const expected = {
    card: 'Saving failed: card read',
    picture: 'Saving failed: picture capture',
    image: 'Saving failed: card drawing',
    window: 'Saving failed: share window',
  };
  for (const [step, label] of Object.entries(expected)) {
    const out = describeShareFailure(step, new Error('boom'));
    assert.equal(out, label);
    assert.equal(out.length < 40, true);
  }

  const cardHttp = describeShareFailure('card', new Error('HTTP 500'));
  assert.equal(cardHttp, 'Saving failed: card read (HTTP 500)');
  assert.equal(cardHttp.length < 40, true);
  assert.equal(describeShareFailure('card', new Error('Invalid share card payload')), 'Saving failed: card read');

  const secretMsg = `${'x'.repeat(97)}secret${'y'.repeat(97)}`;
  assert.equal(secretMsg.length, 200);
  const unknownOut = describeShareFailure('mystery', new Error(secretMsg));
  assert.equal(unknownOut, 'Saving failed: mystery');
  assert.equal(unknownOut.includes('secret'), false);

  const longStep = '12345678901234567890abcdefghij';
  assert.equal(longStep.length, 30);
  assert.equal(describeShareFailure(longStep, new Error('boom')), 'Saving failed: 12345678901234567890');

  for (const err of [undefined, null, 'raw error string', {}]) {
    assert.equal(describeShareFailure('image', err), 'Saving failed: card drawing');
  }
  for (const badStep of [undefined, null, 42]) {
    assert.equal(describeShareFailure(badStep, new Error('boom')), 'Saving failed: unknown');
  }
}

console.log('model3d save runtime ok');
