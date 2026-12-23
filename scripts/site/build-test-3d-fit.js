// The display fit of a build test run, as the one place of its math: where the 3D view puts a run's model so that it faces like the run's front picture.
// The scorer gives p_display = Ry(turn) * p + shift in LDraw units and axes (y down), with Ry(90) = [[0,0,-1],[0,1,0],[1,0,0]] on column vectors.
// The GLB of brickwork.ldraw3d is q = 0.05 * (x, -y, -z) of the LDraw point, so in GLB space the same move is
//   q_display = Rotation_y(turn) * q + 0.05 * (sx, -sy, -sz)      (F * Ry(turn) * F with F = diag(1, -1, -1) is three.js's rotation about y by +turn)
// and one three.js group with `rotation.y` and `position` set from this holds the run's model and its see-through pieces.
export const LDU = 0.05;

export function displayTransform(fit) {
  return { rotationY: (fit.turn * Math.PI) / 180, position: [LDU * fit.shift[0], -LDU * fit.shift[1], -LDU * fit.shift[2]] };
}

// How the window of a button starts, from the button's dataset: whether the mistakes are shown (data-3d-mistakes="off" keeps them back) and the
// camera's angle above the horizon in radians (data-3d-elevation, whole degrees 0 to 85; anything else gives the default).
export const ELEVATION = 0.42;

export function startOf(data) {
  const degrees = /^\d{1,2}$/.test(data['3dElevation']) ? Number(data['3dElevation']) : NaN;
  return { mistakes: data['3dMistakes'] !== 'off', elevation: degrees <= 85 ? (degrees * Math.PI) / 180 : ELEVATION };
}
