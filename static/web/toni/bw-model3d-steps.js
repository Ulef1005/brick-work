export const FILM_DURATION_MS = 15000;
export const DROP_DURATION_MS = 250;
export const MISSING_COLOURS = [
  { id: 'part', name: 'Part colour', hex: null },
  { id: 'orange', name: 'Orange', hex: '#DA4E08' },
  { id: 'blue', name: 'Blue', hex: '#0B5FC0' },
  { id: 'pink', name: 'Pink', hex: '#B00D6B' },
];
export const MISSING_RESTS = ['pale', 'colour'];
export const MISSING_COLOUR_DEFAULT = { colour: 'part', rest: 'pale' };
export const MISSING_COLOUR_STORAGE_KEY = 'bw-missing-colour';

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
 * Split a batch's first `limit` slots (those placed so far) by `roleOf(slot)`: 'solid', 'ghost', 'focus', 'marked', or an extra bucket such as 'damaged' that exists only when used.
 */
export function splitShown(limit, roleOf) {
  const split = { solid: [], ghost: [], focus: [], marked: [] };
  for (let slot = 0; slot < limit; slot++) {
    const r = roleOf(slot);
    split[r] = split[r] || [];
    split[r].push(slot);
  }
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
 * look ('solid' | 'ghost' | 'line' | 'focus' | 'marked') separate from the rest ('solid' | 'ghost' | 'focus').
 */
export function resolveLook({
  captureLook = null,
  playing = false,
  ended = false,
  filmLook = 'whole',
  partFocus = false,
  viewMode = 'default',
  colour = 'part',
} = {}) {
  const missingLook = colour && colour !== 'part' ? 'marked' : 'solid';
  if (captureLook) {
    if (captureLook === 'copy') return { missing: 'ghost', rest: 'solid' };
    if (captureLook === 'missing') return { missing: missingLook, rest: 'ghost' };
    return { missing: 'solid', rest: 'solid' };
  }
  if (playing || ended) {
    return filmLook === 'copy'
      ? { missing: 'ghost', rest: 'solid' }
      : { missing: 'solid', rest: 'solid' };
  }
  if (partFocus) return { missing: 'focus', rest: 'focus' };
  if (viewMode === 'missing') return { missing: missingLook, rest: 'ghost' };
  if (viewMode === 'line') return { missing: 'line', rest: 'ghost' };
  return { missing: 'solid', rest: 'solid' };
}

/**
 * Return the role ('solid', 'ghost', 'focus', or 'marked') of a piece for its resolved look.
 */
export function pieceRole(pieceLook, { stateReady = false, inLine = false } = {}) {
  if (pieceLook === 'focus') return inLine ? 'focus' : 'ghost';
  if (!stateReady || pieceLook === 'solid') return 'solid';
  if (pieceLook === 'ghost') return 'ghost';
  if (pieceLook === 'marked') return 'marked';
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

/**
 * Return `{ role, colour, outline }` for a piece under the Missing look table (issue #1449 slice 2).
 */
export function missingPieceLook({ missing = false, rest = 'pale', colour = 'part', seeThrough = false, marked = false } = {}) {
  if (!missing) return { role: 'solid', colour: 'part', outline: false };
  const restInColour = rest === 'colour';
  if (!marked) {
    return {
      role: seeThrough ? 'see' : (restInColour ? 'solid' : 'ghost'),
      colour: 'part',
      outline: false,
    };
  }
  if (colour && colour !== 'part') return { role: 'marked', colour, outline: restInColour };
  return restInColour
    ? { role: 'marked', colour: 'part', outline: true }
    : { role: 'solid', colour: 'part', outline: false };
}

/**
 * Return `{ role, colour, outline }` for a piece under the "stood in" look-table row (issue #1510).
 * Valid 6-digit hex `rgb` yields `'#' + rgb.toLowerCase()`; otherwise falls back to `'part'` (solid in its own colour).
 */
export function standInLook({ rest = 'pale', rgb = null } = {}) {
  const { outline } = missingPieceLook({ missing: true, rest, marked: true });
  const colour = typeof rgb === 'string' && /^[0-9a-fA-F]{6}$/.test(rgb)
    ? '#' + rgb.toLowerCase()
    : 'part';
  return { role: 'solid', colour, outline };
}

/**
 * Parse an offered alternative's preview data (a JSON string or an object) into `{ positions, rgb }`.
 * `positions` keeps only finite integers; `rgb` is kept only as six hex digits. Never throws.
 */
export function previewStandInData(raw) {
  let data = raw;
  if (typeof raw === 'string') {
    try {
      data = JSON.parse(raw);
    } catch {
      data = null;
    }
  }
  if (!data || typeof data !== 'object') return { positions: [], rgb: null };
  const positions = Array.isArray(data.positions)
    ? data.positions.filter(p => Number.isInteger(p))
    : [];
  const rgb = typeof data.rgb === 'string' && /^[0-9a-fA-F]{6}$/.test(data.rgb) ? data.rgb : null;
  return { positions, rgb };
}

/**
 * The stand-in of a position for drawing (#1560 slice 3): `{ rgb }` for a real stand-in (rgb may be null, the piece's own colour),
 * else `{ rgb }` for a previewed position, else null. A real stand-in always wins over a preview.
 */
export function effectiveStandIn(standInMap, previewMap, pos) {
  if (standInMap && standInMap.has(pos)) return { rgb: standInMap.get(pos) };
  if (previewMap && previewMap.has(pos)) return { rgb: previewMap.get(pos) };
  return null;
}

/**
 * Return `{ role, colour, outline }` for a piece under the Damaged look table (issue #1484).
 * Role table:
 * - missing = true (a marked missing piece, damaged or not) -> missingPieceLook({ missing: true, rest, colour, seeThrough, marked: true }) (missing wins)
 * - missing = false, damaged = true (a marked damaged piece) -> { role: 'damaged', colour: 'part', outline: false } (solid, always visible)
 * - missing = false, damaged = false (an ordinary rest piece, also a damaged piece that is not marked because the kind is hidden) -> missingPieceLook({ missing: true, rest, colour, seeThrough, marked: false })
 */
export function damagedPieceLook({ missing = false, damaged = false, rest = 'pale', colour = 'part', seeThrough = false } = {}) {
  if (missing) return missingPieceLook({ missing: true, rest, colour, seeThrough, marked: true });
  if (damaged) return { role: 'damaged', colour: 'part', outline: false };
  return missingPieceLook({ missing: true, rest, colour, seeThrough, marked: false });
}

const MISSING_COLOUR_IDS = new Set(MISSING_COLOURS.map(c => c.id));
const MISSING_REST_IDS = new Set(MISSING_RESTS);

/**
 * Normalise a stored or selected missing-piece choice into `{ colour, rest }`.
 */
export function normaliseMissingChoice(raw) {
  if (typeof raw === 'string' && MISSING_COLOUR_IDS.has(raw)) {
    return { colour: raw, rest: MISSING_COLOUR_DEFAULT.rest };
  }
  if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
    const colour = typeof raw.colour === 'string' && MISSING_COLOUR_IDS.has(raw.colour)
      ? raw.colour
      : MISSING_COLOUR_DEFAULT.colour;
    const rest = typeof raw.rest === 'string' && MISSING_REST_IDS.has(raw.rest)
      ? raw.rest
      : MISSING_COLOUR_DEFAULT.rest;
    return { colour, rest };
  }
  return { colour: MISSING_COLOUR_DEFAULT.colour, rest: MISSING_COLOUR_DEFAULT.rest };
}

function parseMissingMap(raw) {
  if (typeof raw !== 'string' || !raw) return {};
  try {
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return {};
    return parsed;
  } catch {
    return {};
  }
}

/**
 * Read the saved missing-piece colour choice for `setId` from `storage`.
 */
export function readMissingChoice(storage, setId) {
  if (!storage || typeof storage.getItem !== 'function') {
    return { ...MISSING_COLOUR_DEFAULT };
  }
  let raw;
  try {
    raw = storage.getItem(MISSING_COLOUR_STORAGE_KEY);
  } catch {
    return { ...MISSING_COLOUR_DEFAULT };
  }
  const map = parseMissingMap(raw);
  const key = String(setId);
  const entry = Object.prototype.hasOwnProperty.call(map, key) ? map[key] : undefined;
  return normaliseMissingChoice(entry);
}

/**
 * Save the normalised missing-piece colour choice for `setId` into `storage`.
 */
export function writeMissingChoice(storage, setId, choice) {
  if (!storage || typeof storage.setItem !== 'function') return false;
  try {
    const raw = typeof storage.getItem === 'function'
      ? storage.getItem(MISSING_COLOUR_STORAGE_KEY)
      : null;
    const map = parseMissingMap(raw);
    const next = { ...map, [String(setId)]: normaliseMissingChoice(choice) };
    storage.setItem(MISSING_COLOUR_STORAGE_KEY, JSON.stringify(next));
    return true;
  } catch {
    return false;
  }
}
