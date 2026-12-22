import assert from 'node:assert/strict';

import * as THREE from '../static/brickwork/vendor/three-0.181.2/build/three.module.min.js';
import { FULL_VIEW_MARGIN, fitCameraToBox, projectedMargins, stillCamera, zoomedPosition } from '../static/web/toni/bw-model3d-fit.js';

// The full view's camera (#1580). Product's numbers: the projected box sits inside the canvas with at least 4 % margin on every side;
// left and right margins differ by at most 10 % of the width, top and bottom by at most 10 % of the height.
const FOV = 30;
const ANGLED = { azimuth: 0.75, elevation: 0.42 };   // DEFAULT_CAMERA in bw-model3d.js
const TOP = { azimuth: 0, elevation: Math.PI / 2 - 0.02 };
const MARGIN = FULL_VIEW_MARGIN;
assert.ok(MARGIN >= 0.04 && MARGIN <= 0.1, 'the full view margin keeps product\'s 4 % with room to spare');

// 6085-1's real extent: Box3.setFromObject of not-mit/models/6085-1.glb loaded with GLTFLoader (three 0.181.2), as the viewer does.
const CASTLE = { min: [-10.6214, -0.2002, -18.0002], max: [35.4, 31.75, 19.7743] };
// Step 1 of the castle: a flat, baseplate-only extent on the castle's footprint (one plate high).
const BASEPLATE = { min: [-10.6214, -0.2002, -18.0002], max: [35.4, 0.12, 19.7743] };
// A tall, narrow model: a tower 8 x 40 x 8 studs (0.8 units a stud, as in the model files).
const TOWER = { min: [0, 0, 0], max: [6.4, 32, 6.4] };

// Stage boxes (bw-model3d-full.css): a phone at 390 px wide with a 60vh stage, and the 1440 desktop with and without the 360 px panel.
const BOXES = {
  'portrait 390x400': 390 / 400,
  'portrait 390x560': 390 / 560,
  'landscape 1440, panel 990x640': 990 / 640,
  'landscape 1440, no panel 1376x640': 1376 / 640,
};

// Margins measured with three.js itself: a real PerspectiveCamera, lookAt and Vector3.project, independent of the module's maths.
function threeMargins(bounds, cam, aspect) {
  const camera = new THREE.PerspectiveCamera(FOV, aspect, cam.distance / 50, cam.distance * 4);
  camera.position.set(...cam.position);
  camera.lookAt(new THREE.Vector3(...cam.target));
  camera.updateMatrixWorld();
  camera.updateProjectionMatrix();
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  const v = new THREE.Vector3();
  for (const x of [bounds.min[0], bounds.max[0]]) for (const y of [bounds.min[1], bounds.max[1]]) for (const z of [bounds.min[2], bounds.max[2]]) {
    v.set(x, y, z).project(camera);
    assert.ok(v.z > -1 && v.z < 1, 'every corner lies between the near and far planes');
    minX = Math.min(minX, v.x); maxX = Math.max(maxX, v.x);
    minY = Math.min(minY, v.y); maxY = Math.max(maxY, v.y);
  }
  return { left: (minX + 1) / 2, right: (1 - maxX) / 2, top: (1 - maxY) / 2, bottom: (minY + 1) / 2 };
}

function assertFramed(m, label) {
  for (const side of ['left', 'right', 'top', 'bottom']) assert.ok(m[side] >= 0.04, `${label}: ${side} margin ${m[side].toFixed(4)} < 4 %`);
  assert.ok(Math.abs(m.left - m.right) <= 0.10, `${label}: left ${m.left.toFixed(4)} and right ${m.right.toFixed(4)} differ by more than 10 %`);
  assert.ok(Math.abs(m.top - m.bottom) <= 0.10, `${label}: top ${m.top.toFixed(4)} and bottom ${m.bottom.toFixed(4)} differ by more than 10 %`);
}

for (const [boxName, aspect] of Object.entries(BOXES)) {
  for (const [viewName, view] of Object.entries({ angled: ANGLED, top: TOP })) {
    for (const [modelName, bounds] of Object.entries({ castle: CASTLE, baseplate: BASEPLATE, tower: TOWER })) {
      const label = `${modelName}, ${viewName}, ${boxName}`;
      const cam = fitCameraToBox(bounds, aspect, { fov: FOV, ...view, margin: MARGIN });
      assert.ok(cam.distance > 0 && Number.isFinite(cam.distance), `${label}: distance`);
      const m = threeMargins(bounds, cam, aspect);
      assertFramed(m, label);
      // The fit is tight: one axis meets the margin it was given, and both axes are centred.
      assert.ok(Math.abs(Math.min(m.left, m.right, m.top, m.bottom) - MARGIN) < 1e-6, `${label}: tight fit`);
      assert.ok(Math.abs(m.left - m.right) < 1e-6 && Math.abs(m.top - m.bottom) < 1e-6, `${label}: centred`);
      // The module's own projection agrees with three.js.
      const own = projectedMargins(bounds, cam, aspect, FOV);
      for (const side of ['left', 'right', 'top', 'bottom']) assert.ok(Math.abs(own[side] - m[side]) < 1e-6, `${label}: projectedMargins ${side}`);
    }
    // The Steps tab keeps the camera fitted to the final model: step 1 (the baseplate) stays inside the canvas through the castle's camera.
    const castleCam = fitCameraToBox(CASTLE, aspect, { fov: FOV, ...view, margin: MARGIN });
    const plate = threeMargins(BASEPLATE, castleCam, aspect);
    for (const side of ['left', 'right', 'top', 'bottom']) assert.ok(plate[side] >= 0.04, `steps, ${viewName}, ${boxName}: baseplate ${side} margin`);
  }
}

// The old fit (bounding sphere, distance * 0.9, aimed at the box centre) cuts the castle off on a phone: the cause of #1580.
{
  const aspect = BOXES['portrait 390x400'];
  const centre = [0, 1, 2].map(i => (CASTLE.min[i] + CASTLE.max[i]) / 2);
  const radius = Math.hypot(...[0, 1, 2].map(i => CASTLE.max[i] - CASTLE.min[i])) / 2;
  const halfV = (FOV * Math.PI) / 360;
  const half = Math.min(halfV, Math.atan(Math.tan(halfV) * aspect));
  const d = (radius / Math.sin(half)) * 0.9;
  const cosEl = Math.cos(ANGLED.elevation);
  const old = {
    position: [centre[0] + d * cosEl * Math.sin(ANGLED.azimuth), centre[1] + d * Math.sin(ANGLED.elevation), centre[2] + d * cosEl * Math.cos(ANGLED.azimuth)],
    target: centre,
    distance: d,
  };
  const m = threeMargins(CASTLE, old, aspect);
  assert.throws(() => assertFramed(m, 'old fit'), /old fit/);
  console.log(`old fit, castle, portrait 390x400: left ${m.left.toFixed(3)} right ${m.right.toFixed(3)} top ${m.top.toFixed(3)} bottom ${m.bottom.toFixed(3)}`);
}

// Odd input stays finite: a point-sized box and a very narrow canvas.
{
  const point = { min: [1, 1, 1], max: [1, 1, 1] };
  const cam = fitCameraToBox(point, 0.2, { fov: FOV, ...ANGLED, margin: MARGIN });
  assert.ok([...cam.position, ...cam.target, cam.distance].every(Number.isFinite));
  assert.ok(cam.distance > 0, 'a point-sized box keeps a positive distance');
  assert.ok(cam.position.some((v, i) => v !== cam.target[i]), 'the camera does not sit on its target');
  const near = cam.distance / 50, far = cam.distance * 4;   // as the viewer sets them
  assert.ok(Number.isFinite(near) && Number.isFinite(far) && near > 0 && far > near, 'positive, finite near and far');
  const narrow = fitCameraToBox(CASTLE, 0.2, { fov: FOV, ...ANGLED, margin: MARGIN });
  assertFramed(threeMargins(CASTLE, narrow, 0.2), 'castle, 0.2 aspect');
}

// Zooming along the camera-target line (#1699): halves/doubles, clamps at both ends, keeps the direction, copies at zero distance.
{
  const target = [1, 2, 3];
  const position = [4, 6, 3];   // offset [3, 4, 0], distance 5, direction [0.6, 0.8, 0]
  const check = (got, dist, label) => {
    const off = got.map((v, i) => v - target[i]);
    const len = Math.hypot(...off);
    assert.ok(Math.abs(len - dist) < 1e-12, `${label}: distance ${len} != ${dist}`);
    assert.ok(Math.abs(off[0] / len - 0.6) < 1e-12 && Math.abs(off[1] / len - 0.8) < 1e-12 && Math.abs(off[2] / len) < 1e-12, `${label}: direction`);
  };
  check(zoomedPosition(position, target, 0.5, 1, 20), 2.5, 'half');
  check(zoomedPosition(position, target, 2, 1, 20), 10, 'double');
  check(zoomedPosition(position, target, 0.1, 2, 20), 2, 'clamp min');
  check(zoomedPosition(position, target, 10, 2, 8), 8, 'clamp max');
  check(zoomedPosition(position, target, 0.8, 8, 20), 5, 'zoom in below min stays');
  check(zoomedPosition(position, target, 1.25, 1, 4), 5, 'zoom out above max stays');
  const same = zoomedPosition(target, target, 0.5, 2, 8);
  assert.deepEqual(same, target, 'equal position and target unchanged');
  assert.notEqual(same, target, 'equal position and target returns a copy');
}

// Square still capture (#1699): a wide box cropped by a too-near camera is refitted; a far enough camera is kept (null).
{
  const wide = { min: [-10, -1, -2], max: [10, 1, 2] };
  const opts = { fov: FOV, ...ANGLED, margin: MARGIN };
  const tooNear = { position: [0, 0, 20], target: [0, 0, 0] };
  const nearMargins = projectedMargins(wide, tooNear, 1, FOV);
  assert.ok(Math.min(nearMargins.left, nearMargins.right, nearMargins.top, nearMargins.bottom) < MARGIN, 'test camera starts too near');
  const refit = stillCamera(wide, tooNear, 1, opts);
  assert.ok(refit !== null, 'too-near camera is refitted');
  const m = projectedMargins(wide, refit, 1, FOV);
  for (const side of ['left', 'right', 'top', 'bottom']) {
    assert.ok(m[side] >= MARGIN - 1e-6, `refit ${side} margin ${m[side].toFixed(6)} < ${MARGIN}`);
  }
  const mThree = threeMargins(wide, refit, 1);
  for (const side of ['left', 'right', 'top', 'bottom']) {
    assert.ok(mThree[side] >= MARGIN - 1e-6, `refit three ${side} margin ${mThree[side].toFixed(6)} < ${MARGIN}`);
  }
  const farEnough = { position: [0, 0, 200], target: [0, 0, 0] };
  assert.equal(stillCamera(wide, farEnough, 1, opts), null, 'far enough camera is kept');
}

console.log('model3d fit runtime ok');
