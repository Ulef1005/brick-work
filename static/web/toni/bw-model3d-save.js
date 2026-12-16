/**
 * Share-or-download helper for saving rendered model3d share cards.
 */

/**
 * Return true only when `nav` can share `file` via Web Share.
 */
export function canShareFile(nav, file) {
  try {
    if (!nav || typeof nav.canShare !== 'function' || typeof nav.share !== 'function') {
      return false;
    }
    return Boolean(nav.canShare({ files: [file] }));
  } catch {
    return false;
  }
}

/**
 * Share `blob` as `filename` via `nav.share`, or fall back to an anchor download.
 */
export async function shareOrDownload({
  blob,
  filename,
  nav,
  doc,
  urlApi,
  revokeMs = 60000,
  FileCtor = globalThis.File,
}) {
  const file = new FileCtor([blob], filename, { type: blob.type || 'image/png' });
  if (canShareFile(nav, file)) {
    try {
      await nav.share({ files: [file] });
      return 'shared';
    } catch (err) {
      if (err?.name === 'AbortError') {
        return 'cancelled';
      }
      // Any other share failure (iOS drops the tap's activation after a slow capture: NotAllowedError)
      // falls back to the download, so Save always saves.
    }
  }
  const url = urlApi.createObjectURL(blob);
  setTimeout(() => urlApi.revokeObjectURL(url), revokeMs); // iOS asks before it reads the blob
  const link = doc.createElement('a');
  try {
    link.href = url;
    link.download = filename;
    link.style.display = 'none';
    doc.body.appendChild(link);
    link.click();
  } finally {
    link.remove();
  }
  return 'downloaded';
}

const SHARE_STEP_LABELS = new Map([
  ['card', 'card read'],
  ['picture', 'picture capture'],
  ['image', 'card drawing'],
  ['window', 'share window'],
]);

/**
 * Return a short, user-safe failure label for a share step without leaking error details.
 */
export function describeShareFailure(step, error) {
  if (typeof step !== 'string') {
    return 'Saving failed: unknown';
  }
  const label = SHARE_STEP_LABELS.get(step);
  if (!label) {
    return `Saving failed: ${step.slice(0, 20)}`;
  }
  if (step === 'card') {
    try {
      const msg = error && typeof error.message === 'string' ? error.message : '';
      const match = msg.length === 8 ? /^HTTP (\d{3})$/.exec(msg) : null;
      if (match) {
        return `Saving failed: ${label} (HTTP ${match[1]})`;
      }
    } catch {
      // Ignore unreadable error objects so failure reporting never throws.
    }
  }
  return `Saving failed: ${label}`;
}
