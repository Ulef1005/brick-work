// Home page enhancements: mobile menu closing, hero castle animation after load, and progressive 3D part encyclopedia.
const still = matchMedia('(prefers-reduced-motion: reduce)');  // read when it matters: it can change while the page is open

// ---------------------------------------------------------------- mobile menu
const menu = document.querySelector('.hm-menu');
if (menu) {
  const summary = menu.querySelector('summary');
  menu.addEventListener('click', (event) => {
    if (event.target.closest('a')) menu.open = false;
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && menu.open) {
      const inside = menu.contains(document.activeElement);
      menu.open = false;
      if (inside) summary?.focus();
    }
  });
}

// ---------------------------------------------------------------- hero castle animation
const castle = document.querySelector('.hm-castle');
const firstCastle = castle?.querySelector('img');
const FRAME_NAMES = ['s02.webp', 's04.webp', 's06.webp', 's08.webp', 's10.webp', 's12.webp', 's14.webp'];

function loadCastleFrames() {
  if (!castle || !firstCastle || still.matches) return;
  const added = FRAME_NAMES.map((name) => {
    const img = document.createElement('img');
    img.src = new URL(name, firstCastle.src).href;
    img.width = 1152;
    img.height = 880;
    img.alt = '';
    img.setAttribute('aria-hidden', 'true');
    img.decoding = 'async';
    return img;
  });
  Promise.all(added.map((img) => img.decode())).then(() => {
    if (still.matches) return;
    castle.append(...added);
    const frames = [firstCastle, ...added];
    let i = frames.length - 1;
    const step = () => {
      if (still.matches) i = 0;
      frames.forEach((img, k) => { img.style.opacity = k === i ? '1' : '0'; });
      if (i-- > 0) setTimeout(step, i > frames.length - 3 ? 260 : 110);
    };
    step();
  }).catch(() => {
    // Keep only the finished castle when any frame fails to load or decode.
  });
}

if (document.readyState === 'complete') {
  loadCastleFrames();
} else {
  addEventListener('load', loadCastleFrames, { once: true });
}

// ---------------------------------------------------------------- part encyclopedia
const partsSection = document.getElementById('parts');
const stageEl = partsSection?.querySelector('.hm-stage');
const stillImg = document.getElementById('hm-part-still');
const ptEl = document.getElementById('hm-pt');
const pnEl = document.getElementById('hm-pn');
const liveEl = document.getElementById('hm-part-live');
const swatches = partsSection?.querySelector('.hm-sw');
const wall = partsSection?.querySelector('.hm-wall');

if (partsSection && stageEl && stillImg && ptEl && pnEl && swatches && wall) {
  const basePartUrl = new URL('./', stillImg.src).href;
  const initialNumber = pnEl.textContent.trim();
  const initialName = ptEl.textContent.trim();

  let current = { number: initialNumber, name: initialName };
  let selectedColour = null;
  let viewer = null;
  let viewerStarted = false;
  let viewerFailed = false;
  let canvas = null;
  let helpEl = null;
  let pickSeq = 0;

  const partUrl = (number, ext) => new URL(`${encodeURIComponent(number)}.${ext}`, basePartUrl).href;

  function failViewer() {
    viewerFailed = true;
    if (viewer) {
      viewer.dispose();
      viewer = null;
    }
    stageEl.classList.remove('hm-3d-ready');
    if (canvas) {
      canvas.remove();
      canvas = null;
    }
    if (helpEl) {
      helpEl.remove();
      helpEl = null;
    }
    swatches.hidden = true;
    tileButtons.forEach((btn) => {
      btn.setAttribute('aria-label', `Show ${btn.dataset.t}`);
    });
  }

  // Upgrade tiles from plain elements to buttons.
  const tileButtons = [];
  for (const el of [...wall.querySelectorAll('.hm-t')]) {
    const number = el.dataset.n;
    const name = el.dataset.t;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'hm-t';
    btn.dataset.n = number;
    btn.dataset.t = name;
    btn.setAttribute('aria-label', `Show ${name} in 3D`);
    btn.setAttribute('aria-pressed', number === initialNumber ? 'true' : 'false');
    const img = el.querySelector('img');
    if (img) {
      img.alt = '';
      btn.append(img);
    }
    btn.addEventListener('click', () => pick(btn, true));
    el.replaceWith(btn);
    tileButtons.push(btn);
  }

  // Upgrade colour dots from plain elements to buttons; keep wrapper hidden until 3D is active.
  const dotButtons = [];
  for (const el of [...swatches.querySelectorAll('.hm-s')]) {
    const hex = el.dataset.c;
    const label = el.dataset.label || hex;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'hm-s';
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

  async function showCurrentInViewer(seq) {
    if (!viewer || viewerFailed) return;
    stageEl.classList.remove('hm-3d-ready');
    if (canvas) canvas.tabIndex = -1;
    try {
      const result = await viewer.show(partUrl(current.number, 'glb'));
      if (viewerFailed || seq !== pickSeq) return;
      if (result === 'shown') {
        if (selectedColour) viewer.colour(selectedColour);
        if (canvas) canvas.tabIndex = 0;
        swatches.hidden = false;
        stageEl.classList.add('hm-3d-ready');
      }
    } catch {
      if (viewerFailed || seq !== pickSeq) return;
      if (canvas) canvas.tabIndex = -1;
      swatches.hidden = true;
    }
  }

  function pick(btn, announce) {
    const number = btn.dataset.n;
    const name = btn.dataset.t;
    current = { number, name };
    pickSeq += 1;
    const seq = pickSeq;
    tileButtons.forEach((b) => b.setAttribute('aria-pressed', b === btn ? 'true' : 'false'));
    stillImg.src = partUrl(number, 'webp');
    stillImg.alt = name;
    ptEl.textContent = name;
    pnEl.textContent = number;
    if (announce && liveEl) liveEl.textContent = name;
    if (viewer && !viewerFailed) showCurrentInViewer(seq);
  }

  async function startViewer() {
    if (viewerStarted || viewerFailed) return;
    viewerStarted = true;
    try {
      const viewerUrl = new URL('./home-viewer.js', import.meta.url).href;
      const mod = await import(viewerUrl);
      if (viewerFailed) return;
      canvas = document.createElement('canvas');
      canvas.id = 'hm-part';
      canvas.tabIndex = -1;
      canvas.setAttribute('role', 'application');
      canvas.setAttribute('aria-label', 'A part in 3D. Drag to turn it.');
      canvas.setAttribute('aria-describedby', 'hm-part-help');
      helpEl = document.createElement('span');
      helpEl.id = 'hm-part-help';
      helpEl.className = 'hm-sr';
      helpEl.textContent = 'Use the arrow keys to turn the part.';
      stageEl.append(canvas);
      stageEl.after(helpEl);
      viewer = mod.stage(canvas, { onLost: failViewer, still });
      pickSeq += 1;
      await showCurrentInViewer(pickSeq);
    } catch {
      failViewer();
    }
  }

  function observeParts() {
    if ('IntersectionObserver' in window) {
      const partsObserver = new IntersectionObserver((entries) => {
        if (entries.some((entry) => entry.isIntersecting && entry.intersectionRatio > 0)) {
          partsObserver.disconnect();
          startViewer();
        }
      }, { threshold: 0.01 });
      partsObserver.observe(partsSection);
    } else {
      startViewer();
    }
  }

  if (document.readyState === 'complete') {
    observeParts();
  } else {
    addEventListener('load', observeParts, { once: true });
  }
}
