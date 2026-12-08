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
  chooseFilmLook,
  resolveLook,
  pieceRole,
  isLooseGhost,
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

// Role table for missing and present pieces (and loose geometry) across all looks.
const roleTable = [
  ['default',        { viewMode: 'default' },                                    { missing: 'solid', rest: 'solid' }, 'solid', 'solid', false],
  ['missing on',     { viewMode: 'missing' },                                    { missing: 'solid', rest: 'ghost' }, 'solid', 'ghost', true],
  ['line (in line)', { viewMode: 'line' },                                       { missing: 'line',  rest: 'ghost' }, 'focus', 'ghost', true],
  ['focused part',   { partFocus: true, viewMode: 'line' },                      { missing: 'focus', rest: 'focus' }, 'focus', 'ghost', true],
  ['film whole',     { playing: true, filmLook: 'whole' },                       { missing: 'solid', rest: 'solid' }, 'solid', 'solid', false],
  ['film copy',      { playing: true, filmLook: 'copy' },                        { missing: 'ghost', rest: 'solid' }, 'ghost', 'solid', false],
  ['end whole',      { ended: true, filmLook: 'whole', viewMode: 'missing' },    { missing: 'solid', rest: 'solid' }, 'solid', 'solid', false],
  ['end copy',       { ended: true, filmLook: 'copy', viewMode: 'default' },     { missing: 'ghost', rest: 'solid' }, 'ghost', 'solid', false],
  ['pic whole',      { captureLook: 'whole', ended: true, filmLook: 'copy' },    { missing: 'solid', rest: 'solid' }, 'solid', 'solid', false],
  ['pic copy',       { captureLook: 'copy', ended: true, filmLook: 'whole' },    { missing: 'ghost', rest: 'solid' }, 'ghost', 'solid', false],
  ['pic missing',    { captureLook: 'missing', ended: true, filmLook: 'whole' }, { missing: 'solid', rest: 'ghost' }, 'solid', 'ghost', true],
];
for (const [label, ctx, expectedLook, missingRole, presentRole, looseGhost] of roleTable) {
  const look = resolveLook(ctx);
  assert.deepEqual(look, expectedLook, label);
  const inLine = look.missing === 'line' || look.missing === 'focus';
  assert.equal(pieceRole(look.missing, { stateReady: true, inLine }), missingRole, `${label} missing`);
  assert.equal(pieceRole(look.rest, { stateReady: true, inLine: false }), presentRole, `${label} present`);
  if (look.missing === 'line') {
    assert.equal(pieceRole(look.missing, { stateReady: true, inLine: false }), 'ghost', `${label} missing outside line`);
  }
  if (look.rest === 'focus') {
    assert.equal(pieceRole(look.rest, { stateReady: true, inLine: true }), 'focus', `${label} present in line`);
  }
  assert.equal(isLooseGhost(look.rest, true), looseGhost, `${label} loose`);
}

// Nothing missing and state not ready are solid everywhere except the focused part.
for (const pieceLook of ['solid', 'ghost', 'line']) {
  assert.equal(pieceRole(pieceLook, { stateReady: false, inLine: true }), 'solid', `${pieceLook} not ready`);
  assert.equal(pieceRole(pieceLook, { stateReady: false, inLine: false }), 'solid', `${pieceLook} not ready present`);
  assert.equal(isLooseGhost(pieceLook, false), false, `${pieceLook} loose not ready`);
}
assert.equal(pieceRole('focus', { stateReady: false, inLine: true }), 'focus');
assert.equal(pieceRole('focus', { stateReady: false, inLine: false }), 'ghost');
assert.equal(isLooseGhost('focus', false), true);

// Film look choice at start and stability across state loads and Play again.
assert.equal(chooseFilmLook({ stateReady: true, viewMode: 'default' }), 'whole');
assert.equal(chooseFilmLook({ stateReady: true, viewMode: 'missing' }), 'copy');
assert.equal(chooseFilmLook({ stateReady: true, viewMode: 'line' }), 'copy');
assert.equal(chooseFilmLook({ stateReady: false, viewMode: 'default' }), 'whole');
assert.equal(chooseFilmLook({ stateReady: false, viewMode: 'missing' }), 'whole');

console.log('model3d steps runtime ok');
