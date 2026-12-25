import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const shareUrl = pathToFileURL(path.join(__dirname, '..', 'static', 'web', 'toni', 'bw-model3d-share.js')).href;
const {
  shareCardFormats,
  shareCardFileName,
  shareCardLines,
  shareCardNotMatchedLines,
  shareCardMoreText,
  shareCardLayout,
} = await import(shareUrl);

const formats = shareCardFormats();
assert.deepEqual(formats, [
  { key: 'square', width: 1080, height: 1080, saveLabel: 'Save square', shareLabel: 'Share square' },
  { key: 'portrait', width: 1080, height: 1350, saveLabel: 'Save portrait', shareLabel: 'Share portrait' },
]);

assert.equal(shareCardFileName('6085-1', 'square'), '6085-1-missing-square.png');
assert.equal(shareCardFileName('6085-1', 'portrait'), '6085-1-missing-portrait.png');
assert.equal(shareCardFileName('', 'square'), 'model-missing-square.png');
assert.equal(shareCardFileName('  ', 'portrait'), 'model-missing-portrait.png');
assert.equal(shareCardFileName(null, 'square'), 'model-missing-square.png');
assert.equal(shareCardFileName('6085/1', 'square'), '6085-1-missing-square.png');

const lines = shareCardLines([
  { picture_url: 'https://example.test/a.png', name: 'Brick 2 x 4', colour: 'Red', number: '3001', missing: 2, damaged: 0 },
  { picture_url: null, name: 'Plate 1 x 2', colour: '', number: '3023', missing: 1, damaged: 0 },
  { picture_url: '', name: '', colour: null, number: '3005', missing: 4, damaged: 1 },
  { picture_url: undefined, name: '', colour: '', number: '', missing: 3, damaged: 0 },
]);
assert.deepEqual(lines, [
  { name: 'Brick 2 x 4', text: 'Red . 3001 . 2 missing', pictureUrl: 'https://example.test/a.png' },
  { name: 'Plate 1 x 2', text: '3023 . 1 missing', pictureUrl: null },
  { name: '3005', text: '3005 . 4 missing . 1 damaged', pictureUrl: null },
  { name: 'Part', text: '3 missing', pictureUrl: null },
]);
assert.deepEqual(shareCardLines(null), []);
assert.deepEqual(shareCardNotMatchedLines([
  { picture_url: '/manage/images/1', name: 'Plate 1 x 2', colour: 'Red', number: '3023', quantity: 2 },
  { picture_url: null, name: '99161', colour: null, number: '99161', quantity: 1 },
]), [
  { name: 'Plate 1 x 2', text: 'Red . 3023 . 2 not matched', pictureUrl: '/manage/images/1' },
  { name: '99161', text: '99161 . 1 not matched', pictureUrl: null },
]);
assert.deepEqual(shareCardNotMatchedLines(undefined), []);

const countLines = shareCardLines([
  { name: 'Brick 2 x 4', colour: 'Black', number: '3001', missing: 4, damaged: 1 },
  { name: 'Brick 2 x 4', colour: 'Black', number: '3001', missing: 0, damaged: 2 },
  { name: 'Brick 2 x 4', colour: 'Black', number: '3001', missing: 3, damaged: 0 },
  { name: 'Brick 2 x 4', colour: 'Black', number: '3001', missing: 0, damaged: 0 },
]);
assert.equal(countLines[0].text, 'Black . 3001 . 4 missing . 1 damaged');
assert.equal(countLines[1].text, 'Black . 3001 . 2 damaged');
assert.ok(countLines[1].text.endsWith('2 damaged'));
assert.ok(!countLines[1].text.includes('missing'));
assert.equal(countLines[2].text, 'Black . 3001 . 3 missing');
assert.ok(!countLines[2].text.includes('damaged'));
assert.ok(!countLines[2].text.includes('0 damaged'));
assert.equal(countLines[3].text, 'Black . 3001');
for (const entry of [...lines, ...countLines]) {
  assert.ok(!entry.text.includes('0 missing'));
  assert.ok(!entry.text.includes('0 damaged'));
}

assert.equal(shareCardMoreText(0), null);
assert.equal(shareCardMoreText(-1), null);
assert.equal(shareCardMoreText(1), 'and 1 more line');
assert.equal(shareCardMoreText(2), 'and 2 more lines');
assert.equal(shareCardMoreText(3), 'and 3 more lines');

for (const [width, height, lineCount] of [[1080, 1080, 6], [1080, 1350, 14]]) {
  const layout = shareCardLayout(width, height, lineCount);
  for (const val of [
    layout.model.x, layout.model.y, layout.model.w, layout.model.h,
    layout.band.x, layout.band.y, layout.band.w, layout.band.h,
    layout.columns[0].x, layout.columns[0].w, layout.columns[1].x, layout.columns[1].w,
    layout.row.h, layout.row.pictureSize,
    layout.strip.x, layout.strip.y, layout.strip.w, layout.strip.h,
    layout.rowsFit,
  ]) {
    assert.equal(Number.isInteger(val), true);
  }
  assert.equal(layout.model.x, 0);
  assert.equal(layout.model.y, 0);
  assert.equal(layout.model.w, width);
  assert.ok(layout.model.h > 0);
  assert.equal(layout.band.x, 0);
  assert.equal(layout.band.w, width);
  assert.equal(layout.band.y, layout.model.y + layout.model.h);
  assert.ok(layout.band.h >= 0);
  assert.equal(layout.band.y + layout.band.h, layout.strip.y);
  assert.equal(layout.strip.x, 0);
  assert.equal(layout.strip.w, width);
  assert.ok(layout.strip.y >= 0);
  assert.ok(layout.strip.h > 0);
  assert.equal(layout.strip.y + layout.strip.h, height);
  assert.equal(layout.columns.length, 2);
  assert.ok(layout.columns[0].x >= 0);
  assert.ok(layout.columns[0].w > 0);
  assert.ok(layout.columns[1].w > 0);
  assert.ok(layout.columns[0].x + layout.columns[0].w <= layout.columns[1].x);
  assert.ok(layout.columns[1].x + layout.columns[1].w <= width);
  assert.ok(layout.row.h > 0);
  assert.ok(layout.row.pictureSize > 0);
  assert.ok(layout.row.pictureSize <= layout.row.h);
  assert.ok(layout.rowsFit >= 1);
}

const tiny = shareCardLayout(100, 0, 5);
assert.ok(tiny.band.h >= 0);

const measured = shareCardLayout(1080, 1080, 4, 200);
assert.equal(measured.strip.h, 200);
assert.equal(measured.strip.y, 880);
assert.equal(measured.band.y + measured.band.h, 880);
assert.equal(measured.model.h + measured.band.h + 200, 1080);
assert.equal(Number.isInteger(measured.rowsFit), true);
assert.ok(measured.rowsFit >= 0);

const tallStrip = shareCardLayout(1080, 1350, 4, 900);
assert.equal(tallStrip.strip.y, 450);
assert.equal(tallStrip.band.h, 0);
assert.ok(tallStrip.band.h >= 0);

const defaultStrip = shareCardLayout(1080, 1080, 4);
assert.equal(defaultStrip.strip.h, Math.round(1080 * 0.15));

console.log('model3d share runtime ok');
