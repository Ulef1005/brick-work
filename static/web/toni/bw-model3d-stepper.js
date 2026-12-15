/**
 * Pure step-index, strip-state, hold-set, and key-mapping helpers for the 3D stepper.
 */

/**
 * Clamp a step index `i` to `[0, total - 1]`, or `0` when inputs are invalid.
 */
export function clampIndex(i, total) {
  if (!Number.isFinite(total) || total <= 0) {
    return 0;
  }
  if (!Number.isFinite(i)) {
    return 0;
  }
  const truncated = Math.trunc(i) || 0;
  return Math.max(0, Math.min(total - 1, truncated));
}

/**
 * Return the per-step strip state ('this', 'missing', 'built', or 'todo').
 */
export function stripStates(steps, currentIndex) {
  if (!Array.isArray(steps) || steps.length === 0) {
    return [];
  }
  const current = clampIndex(currentIndex, steps.length);
  return steps.map((entry, i) => {
    if (i === current) {
      return 'this';
    }
    if (entry && entry.missing) {
      return 'missing';
    }
    if (i < current) {
      return 'built';
    }
    return 'todo';
  });
}

/**
 * Return unique prior `built` positions and a copy of the current `focus` positions.
 */
export function holdSets(steps, currentIndex) {
  if (!Array.isArray(steps) || steps.length === 0) {
    return { built: [], focus: [] };
  }
  const current = clampIndex(currentIndex, steps.length);
  const seen = new Set();
  const built = [];
  for (let i = 0; i < current; i += 1) {
    const entry = steps[i];
    const positions = entry && Array.isArray(entry.positions) ? entry.positions : [];
    for (const pos of positions) {
      if (!seen.has(pos)) {
        seen.add(pos);
        built.push(pos);
      }
    }
  }
  const currentEntry = steps[current];
  const focus = currentEntry && Array.isArray(currentEntry.positions)
    ? currentEntry.positions.slice()
    : [];
  return { built, focus };
}

/**
 * Map a keyboard event key to a step delta (-1, 1, or 0).
 */
export function stepFromKey(key) {
  if (key === 'ArrowLeft' || key === 'PageUp') {
    return -1;
  }
  if (key === 'ArrowRight' || key === 'PageDown') {
    return 1;
  }
  return 0;
}

/**
 * Return the steps-hold role ('solid' or 'ghost') for `pos`, or `null` when not in the hold.
 */
export function holdRole(pos, options) {
  const { focus, built, highlight } = options || {};
  const inFocus = focus instanceof Set && focus.has(pos);
  const inBuilt = built instanceof Set && built.has(pos);
  if (!inFocus && !inBuilt) {
    return null;
  }
  if (highlight instanceof Set) {
    return highlight.has(pos) ? 'solid' : 'ghost';
  }
  return inFocus ? 'solid' : 'ghost';
}

/**
 * Parse a JSON array of finite integers from a dataset string, or return `null`.
 */
export function highlightPositions(raw) {
  if (typeof raw !== 'string' || raw === '') {
    return null;
  }
  try {
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed) || !parsed.every(Number.isInteger)) {
      return null;
    }
    return parsed;
  } catch (_) {
    return null;
  }
}
