import assert from 'node:assert/strict';

import { previewStandInData, standInLook } from '../static/web/toni/bw-model3d-steps.js';

// JSON string and object both work.
assert.deepEqual(
  previewStandInData('{"count": 2, "positions": [3, 7], "rgb": "ff0000"}'),
  { positions: [3, 7], rgb: 'ff0000' },
);
assert.deepEqual(
  previewStandInData({ count: 2, positions: [3, 7], rgb: 'ff0000' }),
  { positions: [3, 7], rgb: 'ff0000' },
);

// Positions keep only finite integers.
assert.deepEqual(
  previewStandInData({ positions: [1, 1.5, NaN, '2', Infinity, null, 0, -4], rgb: null }).positions,
  [1, 0, -4],
);
assert.deepEqual(previewStandInData({ rgb: 'ff0000' }).positions, []);
assert.deepEqual(previewStandInData({ positions: 'abc' }).positions, []);

// rgb: six hex digits only.
assert.equal(previewStandInData({ positions: [1], rgb: '1A2b3C' }).rgb, '1A2b3C');
assert.equal(previewStandInData({ positions: [1], rgb: '12345' }).rgb, null);
assert.equal(previewStandInData({ positions: [1], rgb: null }).rgb, null);

// Bad input never throws.
assert.deepEqual(previewStandInData('{nope'), { positions: [], rgb: null });
assert.deepEqual(previewStandInData(undefined), { positions: [], rgb: null });
assert.deepEqual(previewStandInData(null), { positions: [], rgb: null });

// The look of a preview row is the stood-in look.
const { rgb } = previewStandInData('{"positions": [1], "rgb": "1A2b3C"}');
assert.deepEqual(standInLook({ rgb }), { role: 'solid', colour: '#1a2b3c', outline: false });
assert.deepEqual(standInLook({ rgb: previewStandInData({ positions: [1] }).rgb }), standInLook({ rgb: null }));

console.log('model3d preview runtime ok');
