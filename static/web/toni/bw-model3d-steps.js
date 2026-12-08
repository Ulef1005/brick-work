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
 * Split a batch's first `limit` slots (those placed so far) by `roleOf(slot)`: 'solid', 'ghost' or 'focus'.
 */
export function splitShown(limit, roleOf) {
  const split = { solid: [], ghost: [], focus: [] };
  for (let slot = 0; slot < limit; slot++) split[roleOf(slot)].push(slot);
  return split;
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

/**
 * Choose the film look ('copy' or 'whole') from the copy's state and view mode when playback starts.
 */
export function chooseFilmLook({ stateReady = false, viewMode = 'default' } = {}) {
  return stateReady && viewMode && viewMode !== 'default' ? 'copy' : 'whole';
}

/**
 * Resolve the active visual look as `{ missing, rest }`, keeping how missing pieces
 * look ('solid' | 'ghost' | 'line' | 'focus') separate from the rest ('solid' | 'ghost' | 'focus').
 */
export function resolveLook({
  captureLook = null,
  playing = false,
  ended = false,
  filmLook = 'whole',
  partFocus = false,
  viewMode = 'default',
} = {}) {
  if (captureLook) {
    if (captureLook === 'copy') return { missing: 'ghost', rest: 'solid' };
    if (captureLook === 'missing') return { missing: 'solid', rest: 'ghost' };
    return { missing: 'solid', rest: 'solid' };
  }
  if (playing || ended) {
    return filmLook === 'copy'
      ? { missing: 'ghost', rest: 'solid' }
      : { missing: 'solid', rest: 'solid' };
  }
  if (partFocus) return { missing: 'focus', rest: 'focus' };
  if (viewMode === 'missing') return { missing: 'solid', rest: 'ghost' };
  if (viewMode === 'line') return { missing: 'line', rest: 'ghost' };
  return { missing: 'solid', rest: 'solid' };
}

/**
 * Return the role ('solid', 'ghost', or 'focus') of a piece for its resolved look.
 */
export function pieceRole(pieceLook, { stateReady = false, inLine = false } = {}) {
  if (pieceLook === 'focus') return inLine ? 'focus' : 'ghost';
  if (!stateReady || pieceLook === 'solid') return 'solid';
  if (pieceLook === 'ghost') return 'ghost';
  if (pieceLook === 'line') return inLine ? 'focus' : 'ghost';
  return 'solid';
}

/**
 * Return whether untagged or loose geometry is drawn as a ghost for the rest look.
 */
export function isLooseGhost(restLook, stateReady = false) {
  if (restLook === 'focus') return true;
  if (!stateReady) return false;
  return restLook === 'ghost';
}
