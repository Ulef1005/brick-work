import assert from 'node:assert/strict';

import {
  OUTLINE_PHONE_MAX_WIDTH,
  OUTLINE_CSS_WIDTHS,
  outlineWidths,
  outlinePiece,
} from '../static/web/toni/bw-model3d-outline.js';
import { missingPieceLook } from '../static/web/toni/bw-model3d-steps.js';

assert.equal(OUTLINE_PHONE_MAX_WIDTH, 760);
assert.deepEqual(OUTLINE_CSS_WIDTHS, {
  phone: { ink: 2, white: 4.5 },
  desktop: { ink: 3.5, white: 8 },
});

// Outline only when missing, marked, and rest is in colour.
assert.deepEqual(
  outlinePiece(missingPieceLook({ missing: true, rest: 'colour', colour: 'part', marked: true })),
  { outlined: true, depthTest: true },
);
assert.deepEqual(
  outlinePiece(missingPieceLook({ missing: true, rest: 'pale', colour: 'part', marked: true })),
  { outlined: false, depthTest: true },
);
for (const rest of ['pale', 'colour']) {
  for (const colour of ['part', 'orange', 'blue', 'pink']) {
    for (const seeThrough of [false, true]) {
      assert.deepEqual(
        outlinePiece(missingPieceLook({ missing: false, rest, colour, seeThrough, marked: true })),
        { outlined: false, depthTest: true },
      );
      assert.deepEqual(
        outlinePiece(missingPieceLook({ missing: false, rest, colour, seeThrough, marked: false })),
        { outlined: false, depthTest: true },
      );
      assert.deepEqual(
        outlinePiece(missingPieceLook({ missing: true, rest, colour, seeThrough, marked: false })),
        { outlined: false, depthTest: true },
      );
    }
  }
}

// Kept with See through: marked missing piece outlined; unmarked piece never outlined.
assert.deepEqual(
  outlinePiece(missingPieceLook({ missing: true, rest: 'colour', colour: 'orange', seeThrough: true, marked: true })),
  { outlined: true, depthTest: true },
);
assert.deepEqual(
  outlinePiece(missingPieceLook({ missing: true, rest: 'colour', colour: 'orange', seeThrough: true, marked: false })),
  { outlined: false, depthTest: true },
);

// Chosen colour (blue) with rest in colour is outlined.
assert.deepEqual(
  outlinePiece(missingPieceLook({ missing: true, rest: 'colour', colour: 'blue', marked: true })),
  { outlined: true, depthTest: true },
);
assert.deepEqual(
  outlinePiece(missingPieceLook({ missing: true, rest: 'pale', colour: 'blue', marked: true })),
  { outlined: false, depthTest: true },
);

// Loose geometry is never outlined.
assert.deepEqual(outlinePiece({ role: 'marked', outline: true, loose: true }), { outlined: false, depthTest: true });
assert.deepEqual(
  outlinePiece({ role: 'marked', outline: true, loose: true, tapped: true }),
  { outlined: false, depthTest: true },
);

// Tapped line skips depth test only when outlined.
assert.deepEqual(outlinePiece({ role: 'marked', outline: true, tapped: true }), { outlined: true, depthTest: false });
assert.deepEqual(outlinePiece({ role: 'marked', outline: true }), { outlined: true, depthTest: true });
assert.deepEqual(outlinePiece({ role: 'marked', outline: false, tapped: true }), { outlined: false, depthTest: true });
assert.deepEqual(outlinePiece(), { outlined: false, depthTest: true });

// Viewport width breakpoints, pixel ratio scaling, defaults, and invalid ratios.
assert.deepEqual(outlineWidths(), { ink: 2, white: 4.5 });
for (const width of [390, 760]) {
  assert.deepEqual(outlineWidths({ pixelRatio: 1, windowWidth: width }), { ink: 2, white: 4.5 });
  assert.deepEqual(outlineWidths({ pixelRatio: 2, windowWidth: width }), { ink: 4, white: 9 });
}
for (const width of [761, 1440]) {
  assert.deepEqual(outlineWidths({ pixelRatio: 1, windowWidth: width }), { ink: 3.5, white: 8 });
  assert.deepEqual(outlineWidths({ pixelRatio: 2, windowWidth: width }), { ink: 7, white: 16 });
}
for (const badRatio of [0, -2, NaN, Infinity]) {
  assert.deepEqual(outlineWidths({ pixelRatio: badRatio, windowWidth: 760 }), { ink: 2, white: 4.5 });
  assert.deepEqual(outlineWidths({ pixelRatio: badRatio, windowWidth: 761 }), { ink: 3.5, white: 8 });
}

console.log('model3d outline runtime ok');
