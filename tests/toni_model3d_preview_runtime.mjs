import assert from 'node:assert/strict';

import { previewStandInData, standInLook, effectiveStandIn } from '../static/web/toni/bw-model3d-steps.js';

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

const real = new Map([[3, 'ff0000'], [4, null]]);
const preview = new Map([[3, '00ff00'], [5, '0000ff']]);
// a real stand-in is unchanged, and wins over a preview of the same position
assert.deepEqual(effectiveStandIn(real, preview, 3), { rgb: 'ff0000' });
assert.deepEqual(effectiveStandIn(real, preview, 4), { rgb: null });
// a preview wins for a position without a real stand-in
assert.deepEqual(effectiveStandIn(real, preview, 5), { rgb: '0000ff' });
assert.deepEqual(effectiveStandIn(new Map(), preview, 5), { rgb: '0000ff' });
// a cleared or missing preview returns nothing
assert.equal(effectiveStandIn(real, new Map(), 5), null);
assert.equal(effectiveStandIn(real, null, 9), null);
assert.equal(effectiveStandIn(new Map(), undefined, 5), null);

console.log('model3d preview runtime ok');
