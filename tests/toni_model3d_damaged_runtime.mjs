import assert from 'node:assert/strict';

import {
  MISSING_COLOURS,
  MISSING_RESTS,
  damagedPieceLook,
  missingPieceLook,
  splitShown,
} from '../static/web/toni/bw-model3d-steps.js';

const colourIds = MISSING_COLOURS.map(c => c.id);

// Default arguments behave as an unmarked rest piece.
assert.deepEqual(
  damagedPieceLook(),
  missingPieceLook({ missing: true, rest: 'pale', colour: 'part', seeThrough: false, marked: false }),
);

// Row 1: missing = true (damaged or not) -> missing wins over damaged.
for (const rest of MISSING_RESTS) {
  for (const seeThrough of [false, true]) {
    for (const colour of ['orange', 'blue', 'pink']) {
      const both = damagedPieceLook({ missing: true, damaged: true, rest, colour, seeThrough });
      assert.equal(both.role, 'marked', `both true rest=${rest} colour=${colour} seeThrough=${seeThrough}`);
      assert.deepEqual(both, missingPieceLook({ missing: true, rest, colour, seeThrough, marked: true }));

      const missingOnly = damagedPieceLook({ missing: true, damaged: false, rest, colour, seeThrough });
      assert.equal(missingOnly.role, 'marked', `missing only rest=${rest} colour=${colour} seeThrough=${seeThrough}`);
      assert.deepEqual(missingOnly, missingPieceLook({ missing: true, rest, colour, seeThrough, marked: true }));
    }
    for (const damaged of [false, true]) {
      assert.deepEqual(
        damagedPieceLook({ missing: true, damaged, rest, colour: 'part', seeThrough }),
        missingPieceLook({ missing: true, rest, colour: 'part', seeThrough, marked: true }),
      );
    }
  }
}

// Row 2: missing = false, damaged = true -> damaged role, ignores rest, colour and seeThrough.
for (const rest of MISSING_RESTS) {
  for (const colour of colourIds) {
    for (const seeThrough of [false, true]) {
      assert.deepEqual(
        damagedPieceLook({ missing: false, damaged: true, rest, colour, seeThrough }),
        { role: 'damaged', colour: 'part', outline: false },
      );
    }
  }
}

// Row 3: missing = false, damaged = false -> unmarked rest piece look.
for (const rest of MISSING_RESTS) {
  for (const colour of colourIds) {
    for (const seeThrough of [false, true]) {
      assert.deepEqual(
        damagedPieceLook({ missing: false, damaged: false, rest, colour, seeThrough }),
        missingPieceLook({ missing: true, rest, colour, seeThrough, marked: false }),
      );
    }
  }
}

// splitShown adds extra buckets only when used and leaves the default four keys unchanged otherwise.
assert.deepEqual(
  splitShown(3, slot => ['solid', 'damaged', 'marked'][slot]),
  { solid: [0], ghost: [], focus: [], marked: [2], damaged: [1] },
);
assert.deepEqual(
  splitShown(2, slot => 'solid'),
  { solid: [0, 1], ghost: [], focus: [], marked: [] },
);

console.log('model3d damaged runtime ok');
