import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  FILM_DURATION_MS,
  DROP_DURATION_MS,
  MISSING_COLOURS,
  MISSING_RESTS,
  MISSING_COLOUR_DEFAULT,
  MISSING_COLOUR_STORAGE_KEY,
  stepLimit,
  splitShown,
  stepAt,
  progressFraction,
  chooseFilmLook,
  resolveLook,
  pieceRole,
  isLooseGhost,
  missingPieceLook,
  standInLook,
  normaliseMissingChoice,
  readMissingChoice,
  writeMissingChoice,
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
  ['missing blue',   { viewMode: 'missing', colour: 'blue' },                  { missing: 'marked', rest: 'ghost' }, 'marked', 'ghost', true],
  ['missing part',   { viewMode: 'missing', colour: 'part' },                  { missing: 'solid',  rest: 'ghost' }, 'solid',  'ghost', true],
  ['pic missing pink', { captureLook: 'missing', ended: true, filmLook: 'whole', colour: 'pink' }, { missing: 'marked', rest: 'ghost' }, 'marked', 'ghost', true],
  ['film copy pink', { playing: true, filmLook: 'copy', colour: 'pink' },      { missing: 'ghost',  rest: 'solid' }, 'ghost',  'solid', false],
  ['film whole pink', { playing: true, filmLook: 'whole', colour: 'pink' },    { missing: 'solid',  rest: 'solid' }, 'solid',  'solid', false],
  ['line blue',      { viewMode: 'line', colour: 'blue' },                     { missing: 'line',   rest: 'ghost' }, 'focus',  'ghost', true],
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
for (const pieceLook of ['solid', 'ghost', 'line', 'marked']) {
  assert.equal(pieceRole(pieceLook, { stateReady: false, inLine: true }), 'solid', `${pieceLook} not ready`);
  assert.equal(pieceRole(pieceLook, { stateReady: false, inLine: false }), 'solid', `${pieceLook} not ready present`);
  assert.equal(isLooseGhost(pieceLook, false), false, `${pieceLook} loose not ready`);
}
assert.equal(pieceRole('focus', { stateReady: false, inLine: true }), 'focus');
assert.equal(pieceRole('focus', { stateReady: false, inLine: false }), 'ghost');
assert.equal(isLooseGhost('focus', false), true);
assert.equal(pieceRole('marked', { stateReady: true }), 'marked');
assert.equal(pieceRole('marked', { stateReady: false }), 'solid');

// Film look choice at start and stability across state loads and Play again.
assert.equal(chooseFilmLook({ stateReady: true, viewMode: 'default' }), 'whole');
assert.equal(chooseFilmLook({ stateReady: true, viewMode: 'missing' }), 'copy');
assert.equal(chooseFilmLook({ stateReady: true, viewMode: 'line' }), 'copy');
assert.equal(chooseFilmLook({ stateReady: false, viewMode: 'default' }), 'whole');
assert.equal(chooseFilmLook({ stateReady: false, viewMode: 'missing' }), 'whole');

assert.deepEqual(
  splitShown(5, slot => ['solid', 'ghost', 'marked', 'focus', 'marked'][slot]),
  { solid: [0], ghost: [1], focus: [3], marked: [2, 4] },
);

assert.deepEqual(MISSING_COLOURS, [
  { id: 'part', name: 'Part colour', hex: null },
  { id: 'orange', name: 'Orange', hex: '#DA4E08' },
  { id: 'blue', name: 'Blue', hex: '#0B5FC0' },
  { id: 'pink', name: 'Pink', hex: '#B00D6B' },
]);
assert.deepEqual(MISSING_RESTS, ['pale', 'colour']);
assert.deepEqual(MISSING_COLOUR_DEFAULT, { colour: 'part', rest: 'pale' });
assert.equal(MISSING_COLOUR_STORAGE_KEY, 'bw-missing-colour');

assert.deepEqual(normaliseMissingChoice('blue'), { colour: 'blue', rest: 'pale' });
assert.deepEqual(normaliseMissingChoice({ colour: 'pink' }), { colour: 'pink', rest: 'pale' });
assert.deepEqual(normaliseMissingChoice({ colour: 'blue', rest: 'colour' }), { colour: 'blue', rest: 'colour' });
assert.deepEqual(normaliseMissingChoice({ colour: 'blue', rest: 'green' }), { colour: 'blue', rest: 'pale' });
assert.deepEqual(normaliseMissingChoice({ colour: 'green', rest: 'colour' }), { colour: 'part', rest: 'colour' });
for (const bad of ['green', null, undefined, 5, [], { colour: 'green' }]) {
  assert.deepEqual(normaliseMissingChoice(bad), { colour: 'part', rest: 'pale' });
}

function makeFakeStorage(initial = {}) {
  const store = { ...initial };
  return {
    getItem: key => (Object.prototype.hasOwnProperty.call(store, key) ? store[key] : null),
    setItem: (key, value) => { store[key] = String(value); },
  };
}

const emptyStorage = makeFakeStorage();
assert.deepEqual(readMissingChoice(emptyStorage, 1001), { colour: 'part', rest: 'pale' });
assert.equal(writeMissingChoice(emptyStorage, 1001, 'orange'), true);
assert.deepEqual(readMissingChoice(emptyStorage, 1001), { colour: 'orange', rest: 'pale' });
assert.deepEqual(readMissingChoice(emptyStorage, 1002), { colour: 'part', rest: 'pale' });

assert.equal(writeMissingChoice(emptyStorage, 1002, 'green'), true);
assert.deepEqual(readMissingChoice(emptyStorage, 1002), { colour: 'part', rest: 'pale' });
assert.deepEqual(readMissingChoice(emptyStorage, 1001), { colour: 'orange', rest: 'pale' });

const legacyStorage = makeFakeStorage({ [MISSING_COLOUR_STORAGE_KEY]: JSON.stringify({ 1001: 'blue' }) });
assert.deepEqual(readMissingChoice(legacyStorage, 1001), { colour: 'blue', rest: 'pale' });

const badJsonStorage = makeFakeStorage({ [MISSING_COLOUR_STORAGE_KEY]: '{not valid json' });
assert.deepEqual(readMissingChoice(badJsonStorage, 1001), { colour: 'part', rest: 'pale' });
assert.equal(writeMissingChoice(badJsonStorage, 1001, 'pink'), true);
assert.deepEqual(readMissingChoice(badJsonStorage, 1001), { colour: 'pink', rest: 'pale' });

const unknownColourStorage = makeFakeStorage({ [MISSING_COLOUR_STORAGE_KEY]: JSON.stringify({ 1001: 'green' }) });
assert.deepEqual(readMissingChoice(unknownColourStorage, 1001), { colour: 'part', rest: 'pale' });

const throwingStorage = {
  getItem() { throw new Error('denied'); },
  setItem() { throw new Error('quota'); },
};
assert.deepEqual(readMissingChoice(throwingStorage, 1001), { colour: 'part', rest: 'pale' });
assert.equal(writeMissingChoice(throwingStorage, 1001, 'blue'), false);

assert.deepEqual(readMissingChoice(undefined, 1001), { colour: 'part', rest: 'pale' });
assert.equal(writeMissingChoice(undefined, 1001, 'blue'), false);

const storedRest = makeFakeStorage({
  [MISSING_COLOUR_STORAGE_KEY]: JSON.stringify({ 1001: { colour: 'pink', rest: 'colour' } }),
});
assert.deepEqual(readMissingChoice(storedRest, 1001), { colour: 'pink', rest: 'colour' });
assert.equal(writeMissingChoice(storedRest, 1002, { colour: 'blue', rest: 'colour' }), true);
assert.deepEqual(readMissingChoice(storedRest, 1002), { colour: 'blue', rest: 'colour' });

assert.deepEqual(missingPieceLook(), { role: 'solid', colour: 'part', outline: false });
const colourIds = MISSING_COLOURS.map(c => c.id);
assert.deepEqual(colourIds, ['part', 'orange', 'blue', 'pink']);
const missingLookTable = {
  pale: {
    presentSolid: { role: 'ghost', colour: 'part', outline: false },
    presentSee: { role: 'see', colour: 'part', outline: false },
    markedColour: c => ({ role: 'marked', colour: c, outline: false }),
    markedPart: { role: 'solid', colour: 'part', outline: false },
  },
  colour: {
    presentSolid: { role: 'solid', colour: 'part', outline: false },
    presentSee: { role: 'see', colour: 'part', outline: false },
    markedColour: c => ({ role: 'marked', colour: c, outline: true }),
    markedPart: { role: 'marked', colour: 'part', outline: true },
  },
};
for (const missingOn of [false, true]) {
  for (const rest of MISSING_RESTS) {
    for (const colour of colourIds) {
      for (const seeThrough of [false, true]) {
        for (const marked of [false, true]) {
          const actual = missingPieceLook({ missing: missingOn, rest, colour, seeThrough, marked });
          const row = missingLookTable[rest];
          const expected = !missingOn
            ? { role: 'solid', colour: 'part', outline: false }
            : !marked
              ? (seeThrough ? row.presentSee : row.presentSolid)
              : (colour === 'part' ? row.markedPart : row.markedColour(colour));
          const label = `missing=${missingOn} rest=${rest} colour=${colour} seeThrough=${seeThrough} marked=${marked}`;
          assert.deepEqual(actual, expected, label);
          assert.equal(typeof actual.outline, 'boolean', `${label} outline boolean`);
          assert.equal(actual.outline, missingOn && marked && rest === 'colour', `${label} outline condition`);
          if (marked || !missingOn) {
            assert.notEqual(actual.role, 'see', `${label} never see`);
          }
        }
      }
    }
  }
}

assert.deepEqual(standInLook(), { role: 'solid', colour: 'part', outline: false });
assert.deepEqual(standInLook({ rest: 'colour', rgb: 'C0FFEE' }), { role: 'solid', colour: '#c0ffee', outline: true });
assert.deepEqual(standInLook({ rest: 'pale', rgb: 'C0FFEE' }), { role: 'solid', colour: '#c0ffee', outline: false });
assert.deepEqual(standInLook({ rest: 'ghost', rgb: null }), { role: 'solid', colour: 'part', outline: false });
assert.deepEqual(standInLook({ rgb: 'xyz' }), { role: 'solid', colour: 'part', outline: false });
assert.deepEqual(standInLook({ rest: 'colour', rgb: 'xyz' }), { role: 'solid', colour: 'part', outline: true });
assert.deepEqual(standInLook({ rgb: '' }), { role: 'solid', colour: 'part', outline: false });
assert.deepEqual(standInLook({ rgb: '#C0FFEE' }), { role: 'solid', colour: 'part', outline: false });

console.log('model3d steps runtime ok');
