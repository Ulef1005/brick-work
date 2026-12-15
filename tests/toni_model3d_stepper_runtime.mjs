import assert from 'node:assert/strict';

import {
  clampIndex,
  highlightPositions,
  holdRole,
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

const focusSet = new Set([1, 2]);
const builtSet = new Set([2, 3, 4]);

assert.equal(holdRole(1, { focus: focusSet, built: builtSet }), 'solid');
assert.equal(holdRole(2, { focus: focusSet, built: builtSet }), 'solid');
assert.equal(holdRole(3, { focus: focusSet, built: builtSet }), 'ghost');
assert.equal(holdRole(9, { focus: focusSet, built: builtSet }), null);
assert.equal(holdRole(1, { focus: focusSet, built: builtSet, highlight: undefined }), 'solid');
assert.equal(holdRole(3, { focus: focusSet, built: builtSet, highlight: undefined }), 'ghost');
assert.equal(holdRole(1, { focus: focusSet, built: builtSet, highlight: null }), 'solid');
assert.equal(holdRole(3, { focus: focusSet, built: builtSet, highlight: null }), 'ghost');
assert.equal(holdRole(9, { focus: focusSet, built: builtSet, highlight: null }), null);

const hlSet = new Set([1, 4, 9]);
assert.equal(holdRole(1, { focus: focusSet, built: builtSet, highlight: hlSet }), 'solid');
assert.equal(holdRole(4, { focus: focusSet, built: builtSet, highlight: hlSet }), 'solid');
assert.equal(holdRole(2, { focus: focusSet, built: builtSet, highlight: hlSet }), 'ghost');
assert.equal(holdRole(3, { focus: focusSet, built: builtSet, highlight: hlSet }), 'ghost');
assert.equal(holdRole(9, { focus: focusSet, built: builtSet, highlight: hlSet }), null);

const emptyHl = new Set();
assert.equal(holdRole(1, { focus: focusSet, built: builtSet, highlight: emptyHl }), 'ghost');
assert.equal(holdRole(3, { focus: focusSet, built: builtSet, highlight: emptyHl }), 'ghost');
assert.equal(holdRole(9, { focus: focusSet, built: builtSet, highlight: emptyHl }), null);

assert.equal(holdRole(1, { built: builtSet }), null);
assert.equal(holdRole(3, { built: builtSet }), 'ghost');
assert.equal(holdRole(1, { focus: focusSet }), 'solid');
assert.equal(holdRole(3, { focus: focusSet, built: [3] }), null);
assert.equal(holdRole(1, {}), null);

assert.deepEqual(highlightPositions('[1,2,2]'), [1, 2, 2]);
assert.deepEqual(highlightPositions('[]'), []);
assert.equal(highlightPositions(null), null);
assert.equal(highlightPositions(undefined), null);
assert.equal(highlightPositions(''), null);
assert.equal(highlightPositions('x'), null);
assert.equal(highlightPositions('{}'), null);
assert.equal(highlightPositions('[1,"a"]'), null);
assert.equal(highlightPositions('[1.5]'), null);

console.log('model3d stepper runtime ok');
