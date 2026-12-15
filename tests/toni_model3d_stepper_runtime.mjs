import assert from 'node:assert/strict';

import {
  clampIndex,
  holdSets,
  stepFromKey,
  stripStates,
} from '../static/web/toni/bw-model3d-stepper.js';

assert.equal(clampIndex(-2, 4), 0);
assert.equal(clampIndex(9, 4), 3);
assert.equal(clampIndex(Number.NaN, 4), 0);
assert.equal(clampIndex(undefined, 4), 0);
assert.equal(clampIndex(Infinity, 4), 0);
assert.equal(clampIndex(2, 0), 0);
assert.equal(clampIndex(1, -2), 0);
assert.equal(clampIndex(1.9, 4), 1);
assert.equal(clampIndex(-0.5, 4), 0);
assert.equal(clampIndex(2, 4), 2);

const fourSteps = [
  { step: 0, positions: [0, 1], missing: false },
  { step: 1, positions: [2], missing: true },
  { step: 2, positions: [3, 4] },
  { step: 3, positions: [5], missing: false },
];

assert.deepEqual(stripStates(fourSteps, 0), ['this', 'missing', 'todo', 'todo']);
assert.deepEqual(stripStates(fourSteps, 1), ['built', 'this', 'todo', 'todo']);
assert.deepEqual(stripStates(fourSteps, 2), ['built', 'missing', 'this', 'todo']);
assert.deepEqual(stripStates(fourSteps, 3), ['built', 'missing', 'built', 'this']);
assert.deepEqual(stripStates([], 0), []);

const firstHold = holdSets(fourSteps, 0);
assert.deepEqual(firstHold, { built: [], focus: [0, 1] });
firstHold.focus.push(999);
assert.deepEqual(fourSteps[0].positions, [0, 1]);

assert.deepEqual(holdSets(fourSteps, 3), { built: [0, 1, 2, 3, 4], focus: [5] });

const dupSteps = [
  { step: 0, positions: [4, 2] },
  { step: 1, positions: [2, 5, 4] },
  { step: 2 },
  { step: 3, positions: [7] },
];

assert.deepEqual(holdSets(dupSteps, 2), { built: [4, 2, 5], focus: [] });
assert.deepEqual(holdSets(dupSteps, 3), { built: [4, 2, 5], focus: [7] });
assert.deepEqual(holdSets([], 0), { built: [], focus: [] });

assert.equal(stepFromKey('ArrowLeft'), -1);
assert.equal(stepFromKey('PageUp'), -1);
assert.equal(stepFromKey('ArrowRight'), 1);
assert.equal(stepFromKey('PageDown'), 1);
assert.equal(stepFromKey(' '), 0);
assert.equal(stepFromKey('Enter'), 0);
assert.equal(stepFromKey('Home'), 0);
assert.equal(stepFromKey('a'), 0);

console.log('model3d stepper runtime ok');
