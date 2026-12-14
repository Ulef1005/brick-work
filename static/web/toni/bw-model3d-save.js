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
