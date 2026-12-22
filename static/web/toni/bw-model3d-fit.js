// Camera fit for the full view (#1580): place the camera so the model's bounding box, seen from a fixed direction, sits inside the
// canvas with an even margin on every side. Pure maths on plain arrays (no three.js), so the node test checks it without a GPU.
//
// The camera looks from target + distance * dir, dir = (cos el * sin az, sin el, cos el * cos az), with up = +y (three.js lookAt).
// Its right axis is (cos az, 0, -sin az), its up axis is right x forward. The target moves within that plane, never along the view line.

export const FULL_VIEW_MARGIN = 0.06;   // the full view's gap on every side, a fraction of the canvas (product: at least 4 %)

function sub(a, b) { return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]; }
function dot(a, b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }
function cross(a, b) { return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]; }
function along(p, v, s) { return [p[0] + v[0] * s, p[1] + v[1] * s, p[2] + v[2] * s]; }

export function viewBasis(azimuth, elevation) {
  const cosEl = Math.cos(elevation);
  const dir = [cosEl * Math.sin(azimuth), Math.sin(elevation), cosEl * Math.cos(azimuth)];
  const forward = [-dir[0], -dir[1], -dir[2]];
  const right = [Math.cos(azimuth), 0, -Math.sin(azimuth)];
  const up = cross(right, forward);
  return { dir, forward, right, up };
}

export function boxCorners(bounds) {
  const { min, max } = bounds;
  const out = [];
  for (const x of [min[0], max[0]]) for (const y of [min[1], max[1]]) for (const z of [min[2], max[2]]) out.push([x, y, z]);
  return out;
}

// Margins of the projected box as fractions of the canvas width (left, right) and height (top, bottom); negative means cut off.
export function projectedMargins(bounds, cam, aspect, fov) {
  const tanV = Math.tan((fov * Math.PI) / 360);
  const tanH = tanV * aspect;
  const forward = sub(cam.target, cam.position);
  const len = Math.hypot(...forward);
  const f = forward.map(v => v / len);
  const rawRight = cross(f, [0, 1, 0]);
  const rl = Math.hypot(...rawRight);
  const r = rawRight.map(v => v / rl);
  const u = cross(r, f);
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  for (const p of boxCorners(bounds)) {
    const v = sub(p, cam.position);
    const z = dot(v, f);
    if (!(z > 0)) return { left: -Infinity, right: -Infinity, top: -Infinity, bottom: -Infinity };
    const nx = dot(v, r) / (z * tanH), ny = dot(v, u) / (z * tanV);
    minX = Math.min(minX, nx); maxX = Math.max(maxX, nx);
    minY = Math.min(minY, ny); maxY = Math.max(maxY, ny);
  }
  return { left: (minX + 1) / 2, right: (1 - maxX) / 2, top: (1 - maxY) / 2, bottom: (minY + 1) / 2 };
}

// The shift o along one screen axis that makes the projected extent symmetric: max((a - o) / z) + min((a - o) / z) = 0.
// The sum falls as o grows, so bisection finds it.
function centreShift(a, z) {
  const sum = o => {
    let lo = Infinity, hi = -Infinity;
    for (let i = 0; i < a.length; i++) { const n = (a[i] - o) / z[i]; lo = Math.min(lo, n); hi = Math.max(hi, n); }
    return lo + hi;
  };
  let lo = Math.min(...a), hi = Math.max(...a);
  if (sum(lo) < 0) return lo;
  if (sum(hi) > 0) return hi;
  for (let k = 0; k < 80; k++) {
    const mid = (lo + hi) / 2;
    if (sum(mid) > 0) lo = mid; else hi = mid;
  }
  return (lo + hi) / 2;
}

// bounds { min: [x, y, z], max: [x, y, z] }; aspect = width / height; opts { fov (vertical, degrees), azimuth, elevation, margin }.
// margin is the gap on each side as a fraction of the canvas width (left, right) and height (top, bottom).
// Returns { position, target, distance }: the nearest camera on that direction that keeps the margin, centred on both axes.
export function fitCameraToBox(bounds, aspect, opts) {
  const { fov, azimuth, elevation } = opts;
  const margin = Math.min(Math.max(opts.margin ?? 0, 0), 0.45);
  const { dir, right, up, forward } = viewBasis(azimuth, elevation);
  const centre = [0, 1, 2].map(i => (bounds.min[i] + bounds.max[i]) / 2);
  const corners = boxCorners(bounds).map(p => sub(p, centre));
  const a = corners.map(c => dot(c, right));
  const b = corners.map(c => dot(c, up));
  const e = corners.map(c => dot(c, forward));
  const tanV = Math.tan((fov * Math.PI) / 360);
  const kx = tanV * Math.max(aspect, 1e-6) * (1 - 2 * margin);
  const ky = tanV * (1 - 2 * margin);
  // Every pair of corners must fit: a_i - a_j <= (2d + e_i + e_j) k, so d >= ((a_i - a_j) / k - e_i - e_j) / 2.
  const size = Math.max(Math.hypot(...sub(bounds.max, bounds.min)), 1e-6);
  let distance = Math.max(...e.map(v => -v)) + size * 1e-3;   // in front of every corner
  for (let i = 0; i < 8; i++) {
    for (let j = 0; j < 8; j++) {
      distance = Math.max(distance, ((a[i] - a[j]) / kx - e[i] - e[j]) / 2, ((b[i] - b[j]) / ky - e[i] - e[j]) / 2);
    }
  }
  const z = e.map(v => v + distance);
  const ox = centreShift(a, z), oy = centreShift(b, z);
  const target = along(along(centre, right, ox), up, oy);
  return { position: along(target, dir, distance), target, distance };
}

// Move position along the target->position line so its distance is scaled by factor (< 1 moves closer), clamped to [minDistance, maxDistance].
export function zoomedPosition(position, target, factor, minDistance, maxDistance) {
  const offset = sub(position, target);
  const dist = Math.hypot(...offset);
  if (!(dist > 0)) return [...position];
  const clamped = Math.min(Math.max(dist * factor, minDistance), maxDistance);
  const next = factor < 1 ? Math.min(clamped, dist) : (factor > 1 ? Math.max(clamped, dist) : clamped);
  if (next === dist) return [...position];
  return along(target, offset, next / dist);
}

// Camera for a square still capture (#1699): return null to keep current when every margin clears opts.margin, else refit.
export function stillCamera(bounds, current, aspect, opts) {
  const margin = Math.min(Math.max(opts.margin ?? 0, 0), 0.45);
  const m = projectedMargins(bounds, current, aspect, opts.fov);
  const need = margin - 1e-9;
  if (m.left >= need && m.right >= need && m.top >= need && m.bottom >= need) return null;
  return fitCameraToBox(bounds, aspect, opts);
}
