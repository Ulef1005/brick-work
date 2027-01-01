// 3D parts (#1969): draws the tiles without a stored picture from the part's own shape, only those in sight and one at a time.
const form = document.getElementById('bw-p3d-form');
const root = form?.closest('.bw-p3d');

if (root) {
  const WIDTH = 320, HEIGHT = 280, KEPT = 300, BUSY_TRIES = 4, BUSY_WAIT = 1500, FAULTS = 3, OPENED = 30000;
  const NEVER = ['none', 'failed', 'unavailable', 'no_library'];
  const credit = root.querySelector('[data-p3d-shapes-credit]');
  const csrf = form.dataset.csrf;
  const cache = new Map();                 // item and colour: object URL, the oldest first
  const refused = new Set();               // item ids that are not asked for again
  const visible = new Set();
  const skipped = new WeakSet();           // tiles that stay neutral in these results
  let running = false, current = null, control = null, timer = 0, changed = performance.now(), until = 0, faults = 0;
  let halted = false, dead = false, supported = null, modules = null, renderer = null;

  const region = () => document.getElementById('bw-p3d-region');
  const tiles = () => [...region().querySelectorAll('.bw-p3d-c[data-p3d-draw]')];
  const settle = () => Number(root.dataset.p3dSettleTiles) || 1000;
  const kept = () => Number(root.dataset.p3dKeptTiles) || KEPT;
  const item = tile => tile.id.slice(2);
  const colour = () => ({ rgb: region().dataset.rgb || null, transparent: region().dataset.transparent === '1' });
  const key = tile => `${item(tile)} ${colour().rgb} ${colour().transparent}`;
  const waiting = () => tiles().filter(tile => visible.has(tile) && !skipped.has(tile) && !refused.has(item(tile)) && !tile.querySelector('img')
    && (tile.dataset.shape || (tile.dataset.post && csrf)));

  const webgl = () => {
    try {
      const context = document.createElement('canvas').getContext('webgl2');
      context?.getExtension('WEBGL_lose_context')?.loseContext();
      return Boolean(context);
    } catch {
      return false;
    }
  };

  const pause = (time, signal) => new Promise((resolve, reject) => {
    const stop = () => {
      clearTimeout(wait);
      reject(new DOMException('Stopped', 'AbortError'));
    };
    const wait = setTimeout(() => {
      signal.removeEventListener('abort', stop);
      resolve();
    }, time);
    signal.addEventListener('abort', stop, { once: true });
  });

  // --- drawing ----------------------------------------------------------------------------------------------------

  const lost = () => {
    dead = true;
    control?.abort();
  };

  const drop = () => {
    if (!renderer) return;
    renderer.domElement.removeEventListener('webglcontextlost', lost);
    renderer.dispose();
    renderer.forceContextLoss();
    renderer = null;
  };

  // The PNG of one shape; the one canvas is never in the document.
  const picture = (THREE, draw, shape, look) => {
    if (!renderer) {
      const canvas = document.createElement('canvas');
      renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
      canvas.addEventListener('webglcontextlost', lost);
      renderer.setPixelRatio(1);
      renderer.setSize(WIDTH, HEIGHT, false);
      draw.setUp(renderer);
    }
    draw.paint(shape, look);
    const scene = draw.buildScene(renderer, shape);
    const view = draw.frame(shape, WIDTH / HEIGHT);
    const camera = new THREE.PerspectiveCamera(30, WIDTH / HEIGHT, view.distance * 0.02, view.distance * 20);
    camera.position.fromArray(view.position);
    camera.lookAt(...view.target);
    renderer.render(scene, camera);
    return new Promise(resolve => renderer.domElement.toBlob(resolve, 'image/png'));
  };

  const show = async (tile, url) => {
    const img = document.createElement('img');
    img.alt = '';
    img.dataset.p3dDrawn = '1';
    img.dataset.noLightbox = '';   // a click on the picture opens the part, not the picture viewer (images.js)
    img.src = url;
    try {
      await img.decode();
    } catch {
      return;
    }
    const blank = tile.querySelector('.bw-p3d-nopic');
    if (!blank) return;
    blank.replaceWith(img);
    if (credit) credit.hidden = false;
  };

  const keep = (name, blob) => {
    const url = URL.createObjectURL(blob);
    cache.set(name, url);
    if (cache.size > kept()) {
      const used = new Set(tiles().map(key));              // by key, not by img: a picture being decoded is not in the document yet
      for (const [other, old] of cache) {
        if (cache.size <= kept()) break;
        if (other === name || used.has(other)) continue;
        URL.revokeObjectURL(old);
        cache.delete(other);
      }
    }
    return url;
  };

  // --- one part ---------------------------------------------------------------------------------------------------

  // The address of the shape once it is made, or null when the tile stays as it is.
  const make = async (tile, signal) => {
    for (let tries = 0; ; tries += 1) {
      const options = { csrf, headers: { 'X-CSRF-Token': csrf }, signal, task: 'read' };
      const answer = await window.BrickRequest.send(tile.dataset.post, { own: true }, options);
      faults = 0;
      if (answer.state === 'ready') return answer.url;
      if (NEVER.includes(answer.state)) {
        refused.add(item(tile));
        return null;
      }
      if (answer.state !== 'busy' || tries >= BUSY_TRIES) {
        skipped.add(tile);
        return null;
      }
      await pause(BUSY_WAIT, signal);
      if (document.hidden || !visible.has(tile)) return null;
    }
  };

  const one = async (tile, signal) => {
    const name = key(tile), look = colour();
    if (cache.has(name)) {
      await show(tile, cache.get(name));
      skipped.add(tile);                                   // done with it, also when the picture could not be shown
      return;
    }
    if (!tile.dataset.shape) {
      const made = await make(tile, signal);
      if (!made) return;
      tile.dataset.shape = made;
    }
    modules = modules || Promise.all([import('./bw-part3d-draw.js'), import('three')]);
    let draw, THREE;
    try {
      [draw, THREE] = await modules;
    } catch (error) {
      dead = true;
      throw error;
    }
    const shape = await draw.loadShape(tile.dataset.shape, { signal });
    let blob;
    try {
      signal.throwIfAborted();
      blob = picture(THREE, draw, shape, look);
    } catch (error) {
      if (!signal.aborted && !renderer) dead = true;      // no renderer can be made
      throw error;
    } finally {
      draw.dispose(shape);
    }
    blob = await blob;
    signal.throwIfAborted();
    faults = 0;
    if (blob) await show(tile, keep(name, blob));
    skipped.add(tile);
  };

  // --- the queue --------------------------------------------------------------------------------------------------

  const wake = time => {
    clearTimeout(timer);
    timer = setTimeout(pump, time);
  };

  // Shapes made already come at once; making new ones waits until the results have stood for a moment.
  const pump = async () => {
    clearTimeout(timer);
    if (running) return;
    running = true;
    try {
      while (!dead && !halted && !document.hidden) {
        const now = performance.now();
        if (now < until) {
          if (until !== Infinity) wake(until - now);
          break;
        }
        if (region().hasAttribute('aria-busy')) {
          wake(500);
          break;
        }
        const list = waiting();
        if (!list.length) break;
        supported = supported ?? webgl();
        if (!supported) {
          dead = true;
          break;
        }
        let tile = list.find(t => t.dataset.shape);
        if (!tile) {
          const left = changed + settle() - now;
          if (left > 0) {
            wake(left);
            break;
          }
          tile = list[0];
        }
        current = tile;
        control = new AbortController();
        const { signal } = control;
        try {
          await one(tile, signal);
        } catch (error) {
          if (signal.aborted) continue;
          skipped.add(tile);
          if (error.login) halted = true;
          else if (error.name === 'ShapeFetchError' || error.kind === 'offline' || error.kind === 'server') halted = ++faults >= FAULTS;
        }
      }
    } finally {
      running = false;
      current = null;
    }
  };

  // Nothing starts for `time`, and what runs is aborted.
  const hold = time => {
    until = performance.now() + time;
    control?.abort();
    if (time !== Infinity) wake(time);
    else clearTimeout(timer);
  };

  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (entry.isIntersecting) visible.add(entry.target);
      else visible.delete(entry.target);
    }
    pump();
  }, { rootMargin: '80px' });

  const results = () => {
    control?.abort();
    observer.disconnect();
    visible.clear();
    changed = performance.now();
    until = 0;
    faults = 0;
    halted = false;
    for (const tile of tiles()) {
      const url = cache.get(key(tile));
      if (url) show(tile, url);
      else observer.observe(tile);
    }
  };

  // A part that is opened goes first: its page shall find the converter free.
  const opening = event => {
    if (!event.target.closest('.bw-p3d-c')) return;
    const opened = event.type === 'click' && !(event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey);
    hold(opened ? OPENED : settle());
  };

  root.addEventListener('pointerdown', opening, true);
  root.addEventListener('click', opening, true);
  root.addEventListener('bw-p3d:results', results);
  root.addEventListener('bw-p3d:leaving', () => hold(settle() + 500));
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) pump();
  });
  window.addEventListener('pagehide', () => {
    hold(Infinity);
    drop();
  });
  window.addEventListener('pageshow', event => {
    if (!event.persisted) return;
    changed = performance.now();
    until = 0;
    pump();
  });

  window.bwPart3dTiles = Object.freeze({
    drawn: () => root.querySelectorAll('img[data-p3d-drawn]').length,
    queued: () => (dead || halted || performance.now() < until ? 0 : waiting().filter(tile => tile !== current).length),
  });

  results();
}
