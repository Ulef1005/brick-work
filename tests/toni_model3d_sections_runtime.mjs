import assert from 'node:assert/strict';

import {
  SECTION_TINTS,
  parseSections,
  sectionTints,
} from '../static/web/toni/bw-model3d-sections.js';

assert.deepEqual(SECTION_TINTS, {
  complete: 0x7334cf,
  missing: 0x1a1e1e,
  damaged: 0x59615f,
  untied: 0xe4e6e2,
});

const valid = parseSections(JSON.stringify({
  sections: [{ status: 'missing' }, { status: 'complete' }],
  section_of: [null, 0, 1],
}));
assert.deepEqual(valid, {
  sections: [{ status: 'missing' }, { status: 'complete' }],
  section_of: [null, 0, 1],
});

for (const bad of [
  null,
  undefined,
  '',
  '{bad json',
  'null',
  '[]',
  '{}',
  '{"sections": []}',
  '{"section_of": []}',
  '{"sections": {}, "section_of": []}',
  '{"sections": [], "section_of": {}}',
]) {
  assert.equal(parseSections(bad), null);
}

assert.deepEqual(sectionTints(valid, [0, 1, 2, 1, 5]), [null, 0x1a1e1e, 0x7334cf, 0x1a1e1e, null]);
assert.deepEqual(sectionTints(valid, [0, 1, 2, 2, 5]), [null, 0x1a1e1e, 0x7334cf, 0x7334cf, null]);

const allStatuses = parseSections(JSON.stringify({
  sections: [
    { status: 'complete' },
    { status: 'missing' },
    { status: 'damaged' },
    { status: 'untied' },
    { status: 'other' },
    { status: 'toString' },
  ],
  section_of: [0, 1, 2, 3, 4, 5, 99, null],
}));
assert.deepEqual(sectionTints(allStatuses, [0, 1, 2, 3, 4, 5, 6, 7, 8]), [
  0x7334cf,
  0x1a1e1e,
  0x59615f,
  0xe4e6e2,
  null,
  null,
  null,
  null,
  null,
]);

assert.deepEqual(sectionTints(null, [0, 1, 2]), [null, null, null]);
assert.deepEqual(sectionTints(null, []), []);

console.log('model3d sections runtime ok');
