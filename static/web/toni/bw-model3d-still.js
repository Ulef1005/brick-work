/**
 * Decision and upload helper for posting a set page's hero still image.
 */

export const STILL_IDLE_FALLBACK_MS = 2000;

/**
 * Decide whether to schedule a hero still upload and which wait strategy to use.
 */
export function stillPlan({ stillUrl, firstFrameDrawn, idleSupported, disposed } = {}) {
  const run = typeof stillUrl === 'string' && stillUrl.length > 0 && Boolean(firstFrameDrawn) && !disposed;
  if (!run) {
    return { run: false, wait: null };
  }
  return { run: true, wait: idleSupported ? 'idle' : 'timer' };
}

/**
 * POST the captured PNG still `blob` to `url`; never throws.
 */
export async function postStill({ blob, url, token, fetchFn = globalThis.fetch } = {}) {
  try {
    if (!blob || typeof url !== 'string' || url.length === 0 || typeof fetchFn !== 'function') {
      return false;
    }
    const response = await fetchFn(url, {
      method: 'POST',
      headers: {
        'Content-Type': 'image/png',
        'X-CSRF-Token': token,
      },
      body: blob,
      credentials: 'same-origin',
    });
    if (!response) {
      return false;
    }
    if (response.status === 204 || response.status === 409) {
      return true;
    }
    return Boolean(response.ok);
  } catch {
    return false;
  }
}
