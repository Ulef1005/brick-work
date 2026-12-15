import assert from 'node:assert/strict';

import {
  APART_LABEL_T,
  APART_REACH,
  APART_UP_RATIO,
  apartOffsets,
  placeLabels,
} from '../static/web/toni/bw-model3d-apart.js';

function assertClose(actual, expected, tol = 1e-9, label = 'value') {
  assert.ok(
    Number.isFinite(actual) && Math.abs(actual - expected) <= tol,
    `${label}: expected ${expected}, got ${actual}`,
  );
}

function assertVecClose(actual, expected, tol = 1e-9, label = 'vec') {
  assert.equal(actual.length, 3, `${label}: expected length 3`);
  for (let i = 0; i < 3; i++) {
    assertClose(actual[i], expected[i], tol, `${label}[${i}]`);
  }
}

assert.equal(APART_REACH, 0.6);
assert.equal(APART_UP_RATIO, 0.05);
assert.equal(APART_LABEL_T, 0.5);

// a. Largest section stays at [0, 0, 0] while smaller section moves.
{
  const sections = [
    { count: 5, min: [0, 0, 0], max: [4, 4, 4] },
    { count: 3, min: [10, 0, 0], max: [14, 4, 4] },
  ];
  const out = apartOffsets({ sections, radius: 10, groundY: 0, t: 1 });
  assert.deepEqual(out[0], [0, 0, 0]);
  assert.ok(Math.hypot(...out[1]) > 0);
}

// b. Tie on count: the first section in order stays at [0, 0, 0].
{
  const sections = [
    { count: 4, min: [0, 0, 0], max: [2, 2, 2] },
    { count: 4, min: [10, 0, 0], max: [12, 2, 2] },
  ];
  const out = apartOffsets({ sections, radius: 10, groundY: 0, t: 1 });
  assert.deepEqual(out[0], [0, 0, 0]);
  assertVecClose(out[1], [6, 0, 0]);
}

// c. Reach and direction scale linearly with t for distant sections.
{
  const sections = [
    { count: 10, min: [0, 0, 0], max: [2, 2, 2] },
    { count: 2, min: [30, 0, 0], max: [32, 2, 2] },
  ];
  const full = apartOffsets({ sections, radius: 10, groundY: 0, t: 1 });
  assertClose(Math.hypot(...full[1]), 6);
  assertVecClose(full[1], [6, 0, 0]);
  const half = apartOffsets({ sections, radius: 10, groundY: 0, t: 0.5 });
  assertClose(Math.hypot(...half[1]), 3);
  assertVecClose(half[1], [3, 0, 0]);
}

// d. Section within 0.05 * radius horizontally moves straight up (+y).
{
  const sections = [
    { count: 8, min: [-1, 4, -1], max: [1, 6, 1] },
    { count: 2, min: [-0.6, 4, -1], max: [1.4, 6, 1] },
  ];
  const out = apartOffsets({ sections, radius: 10, groundY: 0, t: 1 });
  assert.ok(Object.is(out[1][0], 0));
  assertClose(out[1][1], 6);
  assert.ok(Object.is(out[1][2], 0));
}

// e. Ground clamp prevents min[1] + offset[1] < groundY without altering x or z.
{
  const sections = [
    { count: 10, min: [0, 10, 0], max: [10, 20, 10] },
    { count: 2, min: [20, 2, 0], max: [30, 4, 10] },
  ];
  const out = apartOffsets({ sections, radius: 10, groundY: 0, t: 1 });
  const dist = Math.hypot(20, -12, 0);
  assertClose(sections[1].min[1] + out[1][1], 0);
  assert.ok(sections[1].min[1] + out[1][1] >= -1e-9);
  assertClose(out[1][0], (20 / dist) * 6);
  assert.ok(Object.is(out[1][2], 0));
}

// f. t = 0, clamping below 0 / above 1, and non-finite t.
{
  const sections = [
    { count: 5, min: [0, 5, 0], max: [2, 7, 2] },
    { count: 2, min: [10, 5, 0], max: [12, 7, 2] },
    { count: 1, min: [0, 5, 10], max: [2, 7, 12] },
  ];
  const atZero = apartOffsets({ sections, radius: 10, groundY: 0, t: 0 });
  for (const vec of atZero) {
    assert.deepEqual(vec, [0, 0, 0]);
    for (const n of vec) assert.ok(Object.is(n, 0));
  }
  assert.deepEqual(apartOffsets({ sections, radius: 10, groundY: 0, t: -3 }), atZero);
  assert.deepEqual(apartOffsets({ sections, radius: 10, groundY: 0, t: Number.NaN }), atZero);
  assert.deepEqual(
    apartOffsets({ sections, radius: 10, groundY: 0, t: 7 }),
    apartOffsets({ sections, radius: 10, groundY: 0, t: 1 }),
  );
}

// g. Ground constraint holds across a grid of t values and sections.
{
  const sections = [
    { count: 12, min: [0, 12, 0], max: [6, 18, 6] },
    { count: 3, min: [15, 0, 0], max: [19, 2, 4] },
    { count: 2, min: [-12, 1, -8], max: [-8, 3, -4] },
    { count: 1, min: [0.1, 0, 0.1], max: [6.1, 6, 6.1] },
  ];
  const groundY = 0;
  for (const t of [0, 0.25, 0.5, 0.75, 1]) {
    const out = apartOffsets({ sections, radius: 12, groundY, t });
    for (let i = 0; i < sections.length; i++) {
      assert.ok(
        sections[i].min[1] + out[i][1] >= groundY - 1e-9,
        `t=${t} section=${i} went below ground`,
      );
    }
  }
}

// h. Empty sections returns [].
assert.deepEqual(apartOffsets({ sections: [], radius: 10, groundY: 0, t: 1 }), []);

// i. placeLabels threshold, overlap, gap priority, touching edges, non-finite, and order.
{
  const basic = [
    { id: 's0', x: 100, y: 100, w: 40, h: 20, gap: false },
    { id: 's1', x: 100, y: 100, w: 40, h: 20, gap: false },
    { id: 's2', x: 140, y: 100, w: 40, h: 20, gap: false },
  ];
  assert.deepEqual(placeLabels({ labels: basic, t: 0.49 }), []);
  assert.deepEqual(placeLabels({ labels: basic, t: 0.5 }), ['s0', 's2']);

  const withGapAndNan = [
    { id: 'normal-first', x: 100, y: 100, w: 40, h: 20, gap: false },
    { id: 'normal-free', x: 220, y: 100, w: 40, h: 20, gap: false },
    { id: 'gap-winner', x: 100, y: 100, w: 40, h: 20, gap: true },
    { id: 'bad-x', x: Number.NaN, y: 300, w: 40, h: 20, gap: true },
    { id: 'gap-free', x: 320, y: 100, w: 40, h: 20, gap: true },
  ];
  assert.deepEqual(
    placeLabels({ labels: withGapAndNan, t: 0.5 }),
    ['normal-free', 'gap-winner', 'gap-free'],
  );
}

// j. Output of apartOffsets is plain arrays of three finite numbers per section.
{
  const sections = [
    { count: 5, min: [0, 0, 0], max: [2, 2, 2] },
    { count: 2, min: [8, 0, 0], max: [10, 2, 2] },
  ];
  const out = apartOffsets({ sections, radius: 5, groundY: 0, t: 0.8 });
  assert.equal(out.length, sections.length);
  for (const vec of out) {
    assert.equal(Object.getPrototypeOf(vec), Array.prototype);
    assert.equal(vec.length, 3);
    for (const n of vec) {
      assert.equal(typeof n, 'number');
      assert.ok(Number.isFinite(n));
    }
  }
}

// a label with no size covers nothing and is dropped, never displacing a real one
assert.deepEqual(
  placeLabels({ labels: [{ id: 'z', x: 10, y: 10, w: 0, h: 0, gap: true }, { id: 'r', x: 10, y: 10, w: 40, h: 12, gap: false }], t: 1 }),
  ['r'],
);

console.log('model3d apart runtime ok');
