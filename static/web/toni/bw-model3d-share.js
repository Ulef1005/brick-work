/**
 * Share-card canvas formats, filenames, line formatting, and layout geometry.
 */
export const SHARE_CARD_WIDTH = 1080;
export const SHARE_CARD_SQUARE_HEIGHT = 1080;
export const SHARE_CARD_PORTRAIT_HEIGHT = 1350;

/**
 * Fixed vertical proportions for the model snapshot and bottom branding strip.
 * Square cards allocate 56% of height to the model; portrait cards allocate 52%.
 */
export const MODEL_HEIGHT_RATIO_SQUARE = 0.56;
export const MODEL_HEIGHT_RATIO_PORTRAIT = 0.52;
export const STRIP_HEIGHT_RATIO = 0.15;

export const BAND_PADDING = 28;
export const COLUMN_GAP = 24;
export const COLUMN_COUNT = 2;
export const ROW_HEIGHT = 64;
export const PICTURE_SIZE = 48;

/**
 * Return the supported share-card canvas formats and button labels.
 */
export function shareCardFormats() {
  return [
    {
      key: 'square',
      width: SHARE_CARD_WIDTH,
      height: SHARE_CARD_SQUARE_HEIGHT,
      saveLabel: 'Save square',
      shareLabel: 'Share square',
    },
    {
      key: 'portrait',
      width: SHARE_CARD_WIDTH,
      height: SHARE_CARD_PORTRAIT_HEIGHT,
      saveLabel: 'Save portrait',
      shareLabel: 'Share portrait',
    },
  ];
}

/**
 * Return the safe PNG download filename for `setNumber` and format `key`.
 */
export function shareCardFileName(setNumber, key) {
  const safe = String(setNumber || '').trim().replace(/[^A-Za-z0-9._-]/g, '-') || 'model';
  const variant = key === 'portrait' ? 'portrait' : 'square';
  return `${safe}-missing-${variant}.png`;
}

/**
 * Convert missing-part read `lines` into `{ name, text, pictureUrl }` entries in order.
 */
export function shareCardLines(lines) {
  if (!Array.isArray(lines)) return [];
  return lines.map((raw) => {
    const line = raw || {};
    const name = line.name || line.number || 'Part';
    const missing = line.missing ?? 0;
    const damaged = line.damaged ?? 0;
    const parts = [line.colour, line.number];
    if (missing > 0) parts.push(`${missing} missing`);
    if (damaged > 0) parts.push(`${damaged} damaged`);
    const text = parts.filter(Boolean).join(' . ');
    const pictureUrl = line.picture_url || null;
    return { name, text, pictureUrl };
  });
}

/**
 * Convert not matched `lines` into `{ name, text, pictureUrl }` entries in order.
 */
export function shareCardNotMatchedLines(lines) {
  if (!Array.isArray(lines)) return [];
  return lines.map((raw) => {
    const line = raw || {};
    const name = line.name || line.number || 'Part';
    const parts = [line.colour, line.number, `${line.quantity ?? 0} not matched`];
    const text = parts.filter(Boolean).join(' . ');
    return { name, text, pictureUrl: line.picture_url || null };
  });
}

/**
 * Return the overflow summary label when `more > 0`, otherwise `null`.
 */
export function shareCardMoreText(more) {
  return more > 0 ? `and ${more} more line${more === 1 ? '' : 's'}` : null;
}

/**
 * Compute integer pixel geometry for a share card of `width` x `height`.
 *
 * The strip height is the measured `stripHeight` when given, or the fixed
 * `STRIP_HEIGHT_RATIO` of `height` otherwise.
 * The white band fills the exact vertical space between the model area and the
 * bottom strip (`band.h = height - model.h - strip.h`) so the card always fits.
 * `rowsFit` reports how many two-column lines fit inside the padded band, so
 * the caller draws at most `min(rowsFit, lineCount)` entries and appends the
 * overflow text when `lineCount` exceeds `rowsFit`.
 */
export function shareCardLayout(width, height, lineCount = 0, stripHeight = null) {
  const w = Math.max(0, Math.round(Number(width) || 0));
  const h = Math.max(0, Math.round(Number(height) || 0));
  const modelRatio = h > w ? MODEL_HEIGHT_RATIO_PORTRAIT : MODEL_HEIGHT_RATIO_SQUARE;
  const stripH = Number.isFinite(stripHeight)
    ? Math.min(h, Math.max(0, Math.round(stripHeight)))
    : Math.min(h, Math.round(h * STRIP_HEIGHT_RATIO));
  const modelH = Math.min(h - stripH, Math.round(h * modelRatio));
  const bandH = Math.max(0, h - modelH - stripH);

  const colW = Math.max(0, Math.floor((w - BAND_PADDING * 2 - COLUMN_GAP) / COLUMN_COUNT));
  const columns = [
    { x: BAND_PADDING, w: colW },
    { x: BAND_PADDING + colW + COLUMN_GAP, w: colW },
  ];

  const rowsFit = Math.max(0, Math.floor((bandH - BAND_PADDING * 2) / ROW_HEIGHT) * COLUMN_COUNT);
  void lineCount;

  return {
    model: { x: 0, y: 0, w, h: modelH },
    band: { x: 0, y: modelH, w, h: bandH },
    columns,
    row: { h: ROW_HEIGHT, pictureSize: PICTURE_SIZE },
    strip: { x: 0, y: h - stripH, w, h: stripH },
    rowsFit,
  };
}
