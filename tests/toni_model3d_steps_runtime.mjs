import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  FILM_DURATION_MS,
  DROP_DURATION_MS,
  stepLimit,
  splitShown,
  stepAt,
  progressFraction,
} from '../static/web/toni/bw-model3d-steps.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const fixturePath = path.join(__dirname, 'fixtures', 'model3d', 'fixture.bw.json');
const fixture = JSON.parse(fs.readFileSync(fixturePath, 'utf8'));

const totalSteps = fixture.maxStep + 1;
const missing = new Set(fixture.inst.map((_, i) => i).filter(i => i % 3 === 0));

for (const batch of fixture.batches) {
  for (let s = 0; s < totalSteps; s++) {
    // as the viewer does it: the slots placed up to this step, split by the copy's state
    const limit = stepLimit(batch.stepEnd, s, batch.inst.length);
    const { solid, ghost, focus } = splitShown(limit, slot => (missing.has(batch.inst[slot]) ? 'ghost' : 'solid'));
    const shown = batch.inst.slice(0, batch.stepEnd[s]);
    assert.equal(solid.length + ghost.length, batch.stepEnd[s]);
    assert.deepEqual(ghost.map(slot => batch.inst[slot]), shown.filter(pos => missing.has(pos)));
    assert.deepEqual(solid.map(slot => batch.inst[slot]), shown.filter(pos => !missing.has(pos)));
    assert.equal(focus.length, 0);
  }
}

assert.equal(stepLimit(fixture.lines[2].stepEnd, -1), 0);
assert.equal(stepLimit(fixture.lines[2].stepEnd, 2), 40);
assert.equal(stepLimit(fixture.lines[2].stepEnd, 3), 64);

const stepMs = FILM_DURATION_MS / totalSteps;
assert.deepEqual(stepAt(0, totalSteps), { step: 0, stepFrac: 0, dropFrac: 0, done: false });
const midDrop = stepAt(DROP_DURATION_MS / 2, totalSteps);
assert.equal(midDrop.step, 0);
assert.equal(midDrop.dropFrac, 0.5);
assert.equal(stepAt(DROP_DURATION_MS, totalSteps).dropFrac, 1);
assert.equal(stepAt(stepMs, totalSteps).step, 1);
assert.equal(stepAt(stepMs, totalSteps).dropFrac, 0);
assert.deepEqual(stepAt(FILM_DURATION_MS, totalSteps), { step: totalSteps - 1, stepFrac: 1, dropFrac: 1, done: true });

assert.equal(progressFraction(-10), 0);
assert.equal(progressFraction(FILM_DURATION_MS / 2), 0.5);
assert.equal(progressFraction(FILM_DURATION_MS * 2), 1);
assert.equal(stepAt(75, 100).dropFrac, 0.5);

console.log('model3d steps runtime ok');
