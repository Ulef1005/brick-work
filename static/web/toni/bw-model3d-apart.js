/*
 * Pure apart-offset and label-placement helpers for the 3D viewer.
 * Inputs use the viewer's three.js world space (y-up; ground sits at the
 * lowest y of the model's bounding box). Straight up is +y, and below
 * ground means y < groundY. Sections are in the order returned by sections(),
 * and each section's centre is the centre of its instances' bounding box.
 */

export const APART_REACH = 0.6;
export const APART_UP_RATIO = 0.05;
export const APART_LABEL_T = 0.5;

function clampT(t) {
  if (!Number.isFinite(t)) return 0;
  if (t <= 0) return 0;
  if (t >= 1) return 1;
  return t;
}

function cleanZero(n) {
  return n === 0 ? 0 : n;
}

function sectionCentre(section) {
  return [
    (section.min[0] + section.max[0]) / 2,
    (section.min[1] + section.max[1]) / 2,
    (section.min[2] + section.max[2]) / 2,
  ];
}

function rectsOverlap(a, b) {
  return a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
}

/**
 * Return per-section `[x, y, z]` world-space offsets for slider value `t` in `[0, 1]`.
 */
export function apartOffsets({ sections, radius, groundY, t } = {}) {
  if (!Array.isArray(sections) || sections.length === 0) return [];
  const clampedT = clampT(t);
  if (clampedT === 0) return sections.map(() => [0, 0, 0]);

  let largestIdx = 0;
  for (let i = 1; i < sections.length; i++) {
    if (sections[i].count > sections[largestIdx].count) {
      largestIdx = i;
    }
  }

  const largestCentre = sectionCentre(sections[largestIdx]);
  const upThreshold = APART_UP_RATIO * radius;
  const move = clampedT * APART_REACH * radius;

  return sections.map((section, idx) => {
    if (idx === largestIdx) return [0, 0, 0];
    const centre = sectionCentre(section);
    const dx = centre[0] - largestCentre[0];
    const dy = centre[1] - largestCentre[1];
    const dz = centre[2] - largestCentre[2];
    const dist = Math.hypot(dx, dy, dz);

    let dirX = 0;
    let dirY = 1;
    let dirZ = 0;
    if (dist > 0 && dist >= upThreshold) {
      dirX = dx / dist;
      dirY = dy / dist;
      dirZ = dz / dist;
    }

    const ox = dirX * move;
    let oy = dirY * move;
    const oz = dirZ * move;
    if (oy < 0) {
      oy = Math.max(oy, groundY - section.min[1]);
    }
    return [cleanZero(ox), cleanZero(oy), cleanZero(oz)];
  });
}

/**
 * Return the ids of non-overlapping labels to show at slider value `t`, preserving input order.
 */
export function placeLabels({ labels, t } = {}) {
  if (clampT(t) < APART_LABEL_T) return [];
  if (!Array.isArray(labels) || labels.length === 0) return [];

  const gapItems = [];
  const restItems = [];
  for (let idx = 0; idx < labels.length; idx++) {
    const label = labels[idx];
    if (!label) continue;
    const { id, x, y, w, h, gap } = label;
    if (
      !Number.isFinite(x) ||
      !Number.isFinite(y) ||
      !Number.isFinite(w) ||
      !Number.isFinite(h) ||
      w <= 0 ||
      h <= 0
    ) {
      continue;
    }
    const item = {
      idx,
      id,
      left: x - w / 2,
      right: x + w / 2,
      top: y - h / 2,
      bottom: y + h / 2,
    };
    if (gap === true) gapItems.push(item);
    else restItems.push(item);
  }

  const placed = [];
  for (const item of gapItems.concat(restItems)) {
    let overlaps = false;
    for (const prev of placed) {
      if (rectsOverlap(item, prev)) {
        overlaps = true;
        break;
      }
    }
    if (!overlaps) placed.push(item);
  }

  placed.sort((a, b) => a.idx - b.idx);
  return placed.map((item) => item.id);
}
