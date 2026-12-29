// Runs static/web/toni/bw-barcode.js with the vendored zxing-wasm on the pictures in tests/fixtures/barcodes/.
'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const zlib = require('node:zlib');
const { pathToFileURL } = require('node:url');

const ROOT = path.resolve(__dirname, '..');
const VENDOR = 'static/brickwork/vendor/zxing-wasm-3.1.9';
const WASM_ADDRESS = `/${VENDOR}/dist/reader/zxing_reader.wasm?v=1`;
const ALL = ['EAN13', 'UPCA', 'DataMatrix'];

// Node 22 and later detects ES module syntax in .js files, so the vendored file is imported directly (along with ../share.js).
const reader = path.join(ROOT, VENDOR, 'dist/es/reader/index.js');
const ADDRESSES = { reader: pathToFileURL(reader).href, wasm: WASM_ADDRESS };

// The library is built for web and worker, so Node needs a window.
globalThis.window = globalThis;

const fetched = [];
let served = 0;
let failing = true;
globalThis.fetch = async (input) => {
  const address = typeof input === 'string' ? input : String(input.url || input);
  fetched.push(address);
  if (address !== WASM_ADDRESS) throw new Error(`unexpected address ${address}`);
  if (failing) return new Response('unavailable', { status: 503 });
  served += 1;
  const bytes = fs.readFileSync(path.join(ROOT, VENDOR, 'dist/reader/zxing_reader.wasm'));
  return new Response(bytes, { headers: { 'content-type': 'application/wasm' } });
};
globalThis.XMLHttpRequest = function XMLHttpRequest() {
  throw new Error('XMLHttpRequest is not allowed');
};

function picture(name) {
  return fs.readFileSync(path.join(ROOT, 'tests/fixtures/barcodes', name));
}

function blob(name) {
  return new Blob([picture(name)], { type: 'image/png' });
}

// Only what make_images.py writes: 8-bit greyscale, filter 0 on each row.
function imageData(name) {
  const png = picture(name);
  let width = 0;
  let height = 0;
  const parts = [];
  for (let at = 8; at < png.length; at += 12 + png.readUInt32BE(at)) {
    const length = png.readUInt32BE(at);
    const type = png.toString('latin1', at + 4, at + 8);
    const body = png.subarray(at + 8, at + 8 + length);
    if (type === 'IHDR') {
      width = body.readUInt32BE(0);
      height = body.readUInt32BE(4);
      assert.deepEqual([body[8], body[9]], [8, 0], `${name} is not 8-bit greyscale`);
    } else if (type === 'IDAT') {
      parts.push(body);
    }
  }
  const raw = zlib.inflateSync(Buffer.concat(parts));
  const data = new Uint8ClampedArray(width * height * 4);
  for (let y = 0; y < height; y += 1) {
    const row = y * (width + 1);
    assert.equal(raw[row], 0, `${name} uses a row filter`);
    for (let x = 0; x < width; x += 1) {
      const grey = raw[row + 1 + x];
      data.set([grey, grey, grey, 255], (y * width + x) * 4);
    }
  }
  return { data, width, height };
}

function canvas(name, asked) {
  const image = imageData(name);
  return {
    width: image.width,
    height: image.height,
    getContext(kind) {
      assert.equal(kind, '2d');
      return {
        getImageData(...area) {
          asked.push(area);
          return image;
        },
      };
    },
  };
}

async function main() {
  const { readBarcode } = await import(pathToFileURL(path.join(ROOT, 'static/web/toni/bw-barcode.js')).href);
  assert.equal(fetched.length, 0, 'importing the module loads nothing');

  for (const addresses of [undefined, {}, { reader: ADDRESSES.reader }, { wasm: ADDRESSES.wasm }]) {
    await assert.rejects(readBarcode(blob('ean13.png'), ALL, addresses), TypeError);
  }
  for (const formats of [undefined, null, [], 'EAN13']) {
    await assert.rejects(readBarcode(blob('ean13.png'), formats, ADDRESSES), TypeError);
  }
  for (const size of [{ width: 0 }, { height: 0 }]) {
    const asked = [];
    await assert.rejects(readBarcode({ ...canvas('ean13.png', asked), ...size }, ALL, ADDRESSES), TypeError);
    assert.equal(asked.length, 0);
  }
  assert.equal(fetched.length, 0, 'a missing address, format or size loads nothing');

  const failure = await readBarcode(blob('ean13.png'), ALL, ADDRESSES).then(() => null, (error) => error);
  assert.ok(failure, 'a failed load reaches the caller');
  assert.ok(fetched.length > 0, `the first read asks for the wasm file, but it failed before: ${failure.stack || failure}`);
  failing = false;

  const ean13 = { format: 'EAN13', text: '4006381333931' };
  // UPC-A is EAN-13 with a leading 0: the library returns 13 digits, as EAN13 whenever EAN13 is asked for and as UPCA alone otherwise.
  const upcaAsEan13 = { format: 'EAN13', text: '0036000291452' };
  const upcaOnly = { format: 'UPCA', text: '0036000291452' };
  const datamatrix = { format: 'DataMatrix', text: '123456' };

  const both = await Promise.all([
    readBarcode(blob('ean13.png'), ALL, ADDRESSES),
    readBarcode(blob('upca.png'), ALL, ADDRESSES),
  ]);
  assert.deepEqual(both, [ean13, upcaAsEan13]);
  assert.equal(served, 1, 'simultaneous reads load the wasm once');

  assert.deepEqual(await readBarcode(blob('datamatrix.png'), ALL, ADDRESSES), datamatrix);
  assert.deepEqual(await readBarcode(blob('upca.png'), ['UPCA', 'EAN13'], ADDRESSES), upcaAsEan13);
  assert.deepEqual(await readBarcode(blob('upca.png'), ['EAN13', 'UPCA'], ADDRESSES), upcaAsEan13);
  assert.deepEqual(await readBarcode(blob('upca.png'), ['UPCA'], ADDRESSES), upcaOnly);
  assert.equal(await readBarcode(blob('no-code.png'), ALL, ADDRESSES), null);
  assert.equal(await readBarcode(blob('datamatrix.png'), ['EAN13'], ADDRESSES), null);

  for (const [name, expected] of [['ean13.png', ean13], ['upca.png', upcaAsEan13], ['datamatrix.png', datamatrix], ['no-code.png', null]]) {
    assert.deepEqual(await readBarcode(imageData(name), ALL, ADDRESSES), expected, `ImageData of ${name}`);
    const asked = [];
    const drawn = canvas(name, asked);
    const reading = readBarcode(drawn, ALL, ADDRESSES);
    assert.deepEqual(asked, [[0, 0, drawn.width, drawn.height]], 'the canvas is read before the call gives control back');
    assert.deepEqual(await reading, expected, `canvas of ${name}`);
    assert.equal(asked.length, 1);
  }

  assert.equal(served, 1, 'later reads share the loaded module');
  assert.deepEqual([...new Set(fetched)], [WASM_ADDRESS], 'no other address is asked for');
}

// Stays 1 when a promise never settles and Node ends on its own.
process.exitCode = 1;
main().then(() => {
  process.exitCode = 0;
  console.log('bw-barcode runtime ok');
}).catch((error) => {
  console.error(error);
});
