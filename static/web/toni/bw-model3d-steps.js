export const FILM_DURATION_MS = 15000;
export const DROP_DURATION_MS = 250;

/**
 * Return the clamped item or index count visible through step `s` from a `stepEnd` table.
 */
export function stepLimit(stepEnd, s, maxCount = Infinity) {
  if (s < 0) return 0;
  if (!Array.isArray(stepEnd) || stepEnd.length === 0) {
    return Number.isFinite(maxCount) ? Math.max(0, maxCount) : 0;
  }
  const idx = Math.min(s, stepEnd.length - 1);
  const raw = Number(stepEnd[idx]);
  const count = Number.isFinite(raw) ? Math.max(0, raw) : 0;
  return Math.min(count, maxCount);
}

/**
 * Partition a batch's instances shown through step `s` into `solid` and `ghost` instance IDs.
 */
export function stepCounts(inst, stepEnd, s, isMissing) {
  const count = Array.isArray(inst) ? stepLimit(stepEnd, s, inst.length) : 0;
  const shown = Array.isArray(inst) ? inst.slice(0, count) : [];
  const checkMissing = typeof isMissing === 'function' ? isMissing : pos => Boolean(isMissing?.has?.(pos));
  const solid = [];
  const ghost = [];
  for (const pos of shown) {
    if (checkMissing(pos)) ghost.push(pos);
    else solid.push(pos);
  }
  return { solid, ghost };
}

/**
 * Compute the active step index, step fraction, and drop fraction at `elapsedMs` for `T` steps.
 */
export function stepAt(elapsedMs, T, durationMs = FILM_DURATION_MS, dropMs = DROP_DURATION_MS) {
  if (!Number.isFinite(T) || T <= 0) {
    return { step: 0, stepFrac: 0, dropFrac: 1, done: true };
  }
  const totalSteps = Math.floor(T);
  const rawElapsed = Number.isFinite(elapsedMs) ? elapsedMs : 0;
  const elapsed = Math.max(0, Math.min(durationMs, rawElapsed));
  if (elapsed >= durationMs) {
    return { step: totalSteps - 1, stepFrac: 1, dropFrac: 1, done: true };
  }
  const stepMs = durationMs / totalSteps;
  const step = Math.min(totalSteps - 1, Math.floor(elapsed / stepMs));
  const inStepMs = elapsed - step * stepMs;
  const stepFrac = Math.max(0, Math.min(1, inStepMs / stepMs));
  const effectiveDropMs = Math.min(dropMs, stepMs);
  const dropFrac = effectiveDropMs > 0 ? Math.max(0, Math.min(1, inStepMs / effectiveDropMs)) : 1;
  return { step, stepFrac, dropFrac, done: false };
}

/**
 * Return the 0..1 progress bar fraction for `elapsedMs`.
 */
export function progressFraction(elapsedMs, durationMs = FILM_DURATION_MS) {
  if (!Number.isFinite(durationMs) || durationMs <= 0) return 0;
  const rawElapsed = Number.isFinite(elapsedMs) ? elapsedMs : 0;
  return Math.max(0, Math.min(1, rawElapsed / durationMs));
}
