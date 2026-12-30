// Progressive 3D component for set models and parts on any page ([data-v3]).
const still = matchMedia('(prefers-reduced-motion: reduce)');
const saveData = Boolean(globalThis.navigator?.connection?.saveData);
let viewerModPromise = null;

function loadViewerMod() {
  if (!viewerModPromise) {
    viewerModPromise = import(new URL('./home-viewer.js', import.meta.url).href);
    viewerModPromise.catch(() => { viewerModPromise = null; });      // the next stage on the page tries again
  }
  return viewerModPromise;
}

function initComponent(root) {
  const isModel = root.dataset.v3 === 'model';
  const stageEl = root.querySelector('.v3-st');
  const stillImg = stageEl?.querySelector('img');
  const capEl = root.querySelector('.v3-cap');
  const nameEl = capEl?.querySelector('b');
  const numEl = capEl?.querySelector('span');
  const liveEl = root.querySelector('.v3-sr');
  const swatches = isModel ? null : root.querySelector('.v3-sw');
  if (!stageEl || !stillImg || !nameEl || !numEl) return;

  const baseUrl = new URL('./', stillImg.src).href;
  const initialNumber = root.dataset.n || numEl.textContent.trim();
  const initialName = nameEl.textContent.trim();

  let current = { number: initialNumber, name: initialName };
  let selectedColour = null;
  let viewer = null;
  let viewerStarted = false;
  let viewerFailed = false;
  let canvas = null;
  let loadBtn = null;
  let observer = null;
  let pickSeq = 0;

  const glbUrl = (number) => new URL(`${encodeURIComponent(number)}.glb`, baseUrl).href;
  const stillUrl = (number) => new URL(`${encodeURIComponent(number)}${isModel ? '-still' : ''}.webp`, baseUrl).href;
  const stillAlt = (number, name) => (isModel ? `${name}, set ${number}` : name);
  const canvasLabel = (name) => `${name} in 3D. Drag or use the arrow keys to turn it.`;

  function failViewer() {
    viewerFailed = true;
    if (observer) {
      observer.disconnect();
      observer = null;
    }
    if (viewer) {
      viewer.dispose();
      viewer = null;
    }
    stageEl.classList.remove('v3-on');
    if (canvas) {
      canvas.remove();
      canvas = null;
    }
    if (loadBtn) {
      loadBtn.remove();
      loadBtn = null;
    }
    if (swatches) swatches.hidden = true;
    tileButtons.forEach((btn) => {
      btn.setAttribute('aria-label', `Show ${btn.dataset.t}`);
    });
  }

  // Upgrade tiles from plain elements to buttons.
  const tileButtons = [];
  for (const el of [...root.querySelectorAll('.v3-t')]) {
    const number = el.dataset.n;
    const name = el.dataset.t;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'v3-t';
    btn.dataset.n = number;
    btn.dataset.t = name;
    btn.setAttribute('aria-label', `Show ${name} in 3D`);
    btn.setAttribute('aria-pressed', number === initialNumber ? 'true' : 'false');
    const img = el.querySelector('img');
    if (img) {
      img.alt = '';
      btn.append(img);
    }
    const label = el.querySelector('span');
    if (label) btn.append(label);
    btn.addEventListener('click', () => pick(btn, true));
    el.replaceWith(btn);
    tileButtons.push(btn);
  }

  // Upgrade colour dots from plain elements to buttons (parts only); keep hidden until 3D is active.
  const dotButtons = [];
  if (swatches) {
    swatches.hidden = true;
    for (const el of [...swatches.querySelectorAll('.v3-s')]) {
      const hex = el.dataset.c;
      const label = el.dataset.label || hex;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'v3-s';
      btn.dataset.c = hex;
      btn.style.setProperty('--c', hex);
      btn.setAttribute('aria-label', label);
      btn.setAttribute('title', label);
      btn.setAttribute('aria-pressed', 'false');
      btn.addEventListener('click', () => {
        selectedColour = hex;
        dotButtons.forEach((d) => d.setAttribute('aria-pressed', d === btn ? 'true' : 'false'));
        if (viewer && !viewerFailed) viewer.colour(hex);
      });
      el.replaceWith(btn);
      dotButtons.push(btn);
    }
  }

  async function showCurrentInViewer(seq) {
    if (!viewer || viewerFailed) return;
    stageEl.classList.remove('v3-on');
    if (canvas) {
      canvas.tabIndex = -1;
      canvas.setAttribute('aria-label', canvasLabel(current.name));
    }
    if (swatches) swatches.hidden = true;
    try {
      const result = await viewer.show(glbUrl(current.number));
      if (viewerFailed || seq !== pickSeq) return;
      if (result === 'shown') {
        if (swatches && selectedColour) viewer.colour(selectedColour);
        if (canvas) {
          canvas.tabIndex = 0;
          canvas.setAttribute('aria-label', canvasLabel(current.name));
        }
        if (swatches) swatches.hidden = false;
        stageEl.classList.add('v3-on');
      }
    } catch {
      if (viewerFailed || seq !== pickSeq) return;
      if (canvas) canvas.tabIndex = -1;
      if (swatches) swatches.hidden = true;
      stageEl.classList.remove('v3-on');
    }
  }

  function pick(btn, announce) {
    const number = btn.dataset.n;
    const name = btn.dataset.t;
    current = { number, name };
    pickSeq += 1;
    const seq = pickSeq;
    tileButtons.forEach((b) => b.setAttribute('aria-pressed', b === btn ? 'true' : 'false'));
    stillImg.src = stillUrl(number);
    stillImg.alt = stillAlt(number, name);
    nameEl.textContent = name;
    numEl.textContent = number;
    if (canvas) canvas.setAttribute('aria-label', canvasLabel(name));
    if (announce && liveEl) liveEl.textContent = name;
    if (viewerFailed) return;
    if (viewer) {
      showCurrentInViewer(seq);
    } else if (!viewerStarted) {
      startViewer();
    }
  }

  async function startViewer() {
    if (viewerStarted || viewerFailed) return;
    viewerStarted = true;
    if (observer) {
      observer.disconnect();
      observer = null;
    }
    if (loadBtn) {
      loadBtn.remove();
      loadBtn = null;
    }
    try {
      const mod = await loadViewerMod();
      if (viewerFailed) return;
      canvas = document.createElement('canvas');
      canvas.tabIndex = -1;
      canvas.setAttribute('role', 'application');
      canvas.setAttribute('aria-label', canvasLabel(current.name));
      stageEl.append(canvas);
      viewer = mod.stage(canvas, { zoom: isModel ? 1.05 : 1, onLost: failViewer, still });
      pickSeq += 1;
      await showCurrentInViewer(pickSeq);
    } catch {
      failViewer();
    }
  }

  function observeStage() {
    if (viewerStarted || viewerFailed || saveData) return;
    if ('IntersectionObserver' in window) {
      observer = new IntersectionObserver((entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          observer?.disconnect();
          observer = null;
          startViewer();
        }
      }, { rootMargin: '200px' });
      observer.observe(stageEl);
    } else {
      startViewer();
    }
  }

  if (saveData) {
    loadBtn = document.createElement('button');
    loadBtn.type = 'button';
    loadBtn.className = 'v3-load';
    loadBtn.textContent = 'Show in 3D';
    loadBtn.addEventListener('click', () => startViewer());
    stageEl.append(loadBtn);
  } else if (document.readyState === 'complete') {
    observeStage();
  } else {
    addEventListener('load', observeStage, { once: true });
  }
}

for (const root of document.querySelectorAll('[data-v3]')) {
  initComponent(root);
}
