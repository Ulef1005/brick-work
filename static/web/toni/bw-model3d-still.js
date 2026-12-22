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
    return false;
  } catch {
    return false;
  }
}

/**
 * Create a once-per-page hero still scheduler that retries after a hidden tab becomes visible.
 */
export function createStillScheduler({ getPlan, isVisible, isDisposed, capture, post, defer }) {
  let tried = false;
  let queued = false;

  const go = async () => {
    queued = false;
    if (tried || isDisposed() || !isVisible()) return; // hidden: tried stays false, the next schedule() tries again
    tried = true;
    const blob = await capture();
    if (isDisposed()) return;
    await post(blob);
  };

  function schedule() {
    if (tried || queued) return;
    const plan = getPlan();
    if (!plan.run) return;
    queued = true;
    defer(plan.wait, go);
  }

  return {
    schedule,
    get tried() {
      return tried;
    },
  };
}
