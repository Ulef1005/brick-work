import assert from 'node:assert/strict';

import { STILL_IDLE_FALLBACK_MS, stillPlan, postStill, createStillScheduler } from '../static/web/toni/bw-model3d-still.js';

function fakeResponse(status) {
  return { ok: status >= 200 && status < 300, status };
}

function makeFetchSpy(handler) {
  const calls = [];
  const fetchFn = async (url, options) => {
    calls.push({ url, options });
    return handler(url, options);
  };
  return { calls, fetchFn };
}

assert.equal(STILL_IDLE_FALLBACK_MS, 2000);

// stillPlan checks
assert.deepEqual(
  stillPlan({ stillUrl: '', firstFrameDrawn: true, idleSupported: true, disposed: false }),
  { run: false, wait: null },
);
assert.deepEqual(
  stillPlan({ stillUrl: null, firstFrameDrawn: true, idleSupported: true, disposed: false }),
  { run: false, wait: null },
);
assert.deepEqual(
  stillPlan({ stillUrl: '/still.png', firstFrameDrawn: false, idleSupported: true, disposed: false }),
  { run: false, wait: null },
);
assert.deepEqual(
  stillPlan({ stillUrl: '/still.png', firstFrameDrawn: true, idleSupported: true, disposed: true }),
  { run: false, wait: null },
);
assert.deepEqual(
  stillPlan({ stillUrl: '/still.png', firstFrameDrawn: true, idleSupported: true, disposed: false }),
  { run: true, wait: 'idle' },
);
assert.deepEqual(
  stillPlan({ stillUrl: '/still.png', firstFrameDrawn: true, idleSupported: false, disposed: false }),
  { run: true, wait: 'timer' },
);

// postStill request shape and 204/409 success statuses
for (const status of [204, 409]) {
  const blob = new Blob(['png'], { type: 'image/png' });
  const { calls, fetchFn } = makeFetchSpy(() => fakeResponse(status));
  const ok = await postStill({
    blob,
    url: '/api/sets/6085-1/still',
    token: 'csrf-token-123',
    fetchFn,
  });
  assert.equal(ok, true);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/sets/6085-1/still');
  assert.equal(calls[0].options.method, 'POST');
  assert.deepEqual(calls[0].options.headers, {
    'Content-Type': 'image/png',
    'X-CSRF-Token': 'csrf-token-123',
  });
  assert.equal(calls[0].options.body, blob);
  assert.equal(calls[0].options.credentials, 'same-origin');
}

// Failures are ignored and resolve to false without throwing
{
  const blob = new Blob(['png'], { type: 'image/png' });
  const { calls, fetchFn } = makeFetchSpy(() => Promise.reject(new Error('network down')));
  const ok = await postStill({
    blob,
    url: '/api/sets/6085-1/still',
    token: 'csrf-token-123',
    fetchFn,
  });
  assert.equal(ok, false);
  assert.equal(calls.length, 1);
}

for (const status of [500, 403]) {
  const blob = new Blob(['png'], { type: 'image/png' });
  const { calls, fetchFn } = makeFetchSpy(() => fakeResponse(status));
  const ok = await postStill({
    blob,
    url: '/api/sets/6085-1/still',
    token: 'csrf-token-123',
    fetchFn,
  });
  assert.equal(ok, false);
  assert.equal(calls.length, 1);
}

// No POST without a url or blob
{
  const blob = new Blob(['png'], { type: 'image/png' });
  const { calls, fetchFn } = makeFetchSpy(() => fakeResponse(204));
  const ok = await postStill({
    blob,
    url: '',
    token: 'csrf-token-123',
    fetchFn,
  });
  assert.equal(ok, false);
  assert.equal(calls.length, 0);
}

{
  const { calls, fetchFn } = makeFetchSpy(() => fakeResponse(204));
  const ok = await postStill({
    blob: null,
    url: '/api/sets/6085-1/still',
    token: 'csrf-token-123',
    fetchFn,
  });
  assert.equal(ok, false);
  assert.equal(calls.length, 0);
}

// The once-per-page guard lives in the caller, not in postStill:
// calling postStill twice with the same arguments calls fetchFn twice.
{
  const blob = new Blob(['png'], { type: 'image/png' });
  const { calls, fetchFn } = makeFetchSpy(() => fakeResponse(204));
  const args = {
    blob,
    url: '/api/sets/6085-1/still',
    token: 'csrf-token-123',
    fetchFn,
  };
  assert.equal(await postStill(args), true);
  assert.equal(await postStill(args), true);
  assert.equal(calls.length, 2);
}

// createStillScheduler: load hidden, then visible
{
  let visible = false;
  let disposed = false;
  let posts = 0;
  const queued = [];
  const scheduler = createStillScheduler({
    getPlan: () => ({ run: true, wait: 'idle' }),
    isVisible: () => visible,
    isDisposed: () => disposed,
    capture: async () => new Blob(['png'], { type: 'image/png' }),
    post: async () => { posts++; },
    defer: (wait, fn) => {
      assert.equal(wait, 'idle');
      queued.push(fn);
    },
  });
  const drain = async () => {
    while (queued.length) await queued.shift()();
  };
  scheduler.schedule();
  await drain();
  assert.equal(posts, 0);
  assert.equal(scheduler.tried, false);

  visible = true;
  scheduler.schedule();
  await drain();
  assert.equal(posts, 1);
  assert.equal(scheduler.tried, true);

  scheduler.schedule();
  await drain();
  assert.equal(posts, 1);
}

// createStillScheduler: two schedule() calls before the deferred fn runs
{
  let posts = 0;
  const queued = [];
  const scheduler = createStillScheduler({
    getPlan: () => ({ run: true, wait: 'timer' }),
    isVisible: () => true,
    isDisposed: () => false,
    capture: async () => new Blob(['png'], { type: 'image/png' }),
    post: async () => { posts++; },
    defer: (_wait, fn) => { queued.push(fn); },
  });
  scheduler.schedule();
  scheduler.schedule();
  assert.equal(queued.length, 1);
  while (queued.length) await queued.shift()();
  assert.equal(posts, 1);
}

// createStillScheduler: plan.run false defers nothing
{
  let deferred = 0;
  const scheduler = createStillScheduler({
    getPlan: () => ({ run: false, wait: null }),
    isVisible: () => true,
    isDisposed: () => false,
    capture: async () => new Blob(['png'], { type: 'image/png' }),
    post: async () => {},
    defer: () => { deferred++; },
  });
  scheduler.schedule();
  assert.equal(deferred, 0);
  assert.equal(scheduler.tried, false);
}

// createStillScheduler: disposed after capture skips post
{
  let disposed = false;
  let posts = 0;
  const queued = [];
  const scheduler = createStillScheduler({
    getPlan: () => ({ run: true, wait: 'idle' }),
    isVisible: () => true,
    isDisposed: () => disposed,
    capture: async () => {
      disposed = true;
      return new Blob(['png'], { type: 'image/png' });
    },
    post: async () => { posts++; },
    defer: (_wait, fn) => { queued.push(fn); },
  });
  scheduler.schedule();
  while (queued.length) await queued.shift()();
  assert.equal(posts, 0);
}

console.log('model3d still runtime ok');
