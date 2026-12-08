import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { MeshoptDecoder } from 'three/addons/libs/meshopt_decoder.module.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import { FILM_DURATION_MS, stepLimit, stepAt, progressFraction } from './bw-model3d-steps.js';

export const DEFAULT_CAMERA = { fov: 30, azimuth: 0.75, elevation: 0.42 };
export const viewer = { stage: null, canvas: null, renderer: null, scene: null, camera: null, target: null, batches: [], instMap: new Map() };

const TURN_SPEED = (Math.PI * 2) / 30;
const GHOST_COLOUR = 0xe4e5e7;

// Pale and opaque: with Missing on, a piece behind a ghost stays hidden (build notes, stage D).
function makeGhostMaterial(mat) {
  if (mat.isLineBasicMaterial) return mat;
  return new THREE.MeshStandardMaterial({ color: GHOST_COLOUR, roughness: 0.75, metalness: 0, side: mat.side,
    polygonOffset: mat.polygonOffset, polygonOffsetFactor: mat.polygonOffsetFactor, polygonOffsetUnits: mat.polygonOffsetUnits });
}

function makeFocusMaterial(mat) {
  const f = mat.clone();
  f.transparent = true;       // sorts it after the ghosts (renderOrder), so nothing is drawn over it
  f.needsUpdate = true;
  return f;
}

function cloneMaterialVariant(orig, transform) {
  return Array.isArray(orig) ? orig.map(transform) : transform(orig);
}

function disposeMaterialVariant(mat) {
  if (!mat) return;
  const mats = Array.isArray(mat) ? mat : [mat];
  for (const m of mats) m?.dispose?.();
}

// A marked piece shows through whatever stands in front of it: the depth is cleared once a frame, before the first one.
const drawThrough = gl => {
  if (gl.userData_bwCleared === gl.info.render.frame) return;
  gl.userData_bwCleared = gl.info.render.frame;
  gl.clearDepth();
};
const noop = () => {};

function parseInstances(raw) {
  if (!raw) return [];
  try {
    const parsed = raw.startsWith('[') ? JSON.parse(raw) : raw.split(',').map(s => Number(s.trim()));
    return Array.isArray(parsed) ? parsed.filter(Number.isFinite) : [];
  } catch (_) {
    return [];
  }
}

function setPlayLabel(btn, label) {
  const span = btn.querySelector('[data-bm-play-label], span');
  if (span && !span.children.length) {
    if (span.textContent !== label) span.textContent = label;
    return;
  }
  for (const node of btn.childNodes) {
    if (node.nodeType === 3 && node.nodeValue.trim()) {
      if (node.nodeValue.trim() !== label) node.nodeValue = label;
      return;
    }
  }
  if (btn.textContent !== label) btn.textContent = label;
}

function start(stage) {
  const url = stage.dataset.modelUrl;
  if (!url || document.querySelector('canvas[data-bw-model3d]')) return;
  const stateUrl = stage.dataset.stateUrl || '';
  const picture = stage.querySelector(':scope > .bc-hero-picture');
  const rootEl = document.getElementById('bw-collection');
  const controlsEl = document.querySelector('[data-bm-controls]');
  const playBtn = document.querySelector('[data-bm-play]');
  const missingSwitch = document.querySelector('[data-bm-missing-switch]');
  const choiceNote = document.querySelector('[data-bm-choice-note]');
  const stageLabel = stage.querySelector('[data-bm-stage-label]');
  const motionQuery = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
  let disposed = false, shown = false, rafId = 0, pauseTimer = 0, lastTs = 0, needsDraw = false;
  let dragging = false, activePointerId = null, lastX = 0, pauseUntil = 0;
  let azimuth = DEFAULT_CAMERA.azimuth, tabVisible = document.visibilityState !== 'hidden', inView = true;
  let reducedMotion = Boolean(motionQuery && motionQuery.matches);
  let envTex = null, resizeObs = null, viewObs = null, domObs = null, refreshTimer = 0, fetchSeq = 0;
  let renderer = null, canvas = null, scene = null, camera = null, target = null, centre = null, radius = 1;
  let stateStatus = stateUrl ? 'loading' : 'none', viewMode = 'default';
  let activeLineKey = '', activeLineInstances = new Set(), activeLineInfo = null;
  let totalSteps = 0, playing = false, filmElapsedMs = 0, filmStep = 0, filmDropFrac = 1, filmDropY = 0, dropHeight = 0;
  const missingSet = new Set(), batchRecords = [], looseMeshes = [], edgeLines = [];
  const scratchMatrix = new THREE.Matrix4(), scratchDrop = new THREE.Vector3();

  const progressEl = document.createElement('div');
  progressEl.className = 'bm-play-progress';
  progressEl.hidden = true;
  progressEl.setAttribute('aria-hidden', 'true');
  const progressFill = document.createElement('i');
  progressEl.appendChild(progressFill);

  function computeLocalUp(obj) {
    const inv = (obj ? obj.matrixWorld : new THREE.Matrix4()).clone().invert();
    const p0 = new THREE.Vector3(0, 0, 0).applyMatrix4(inv);
    const p1 = new THREE.Vector3(0, 1, 0).applyMatrix4(inv);
    return p1.sub(p0);
  }

  function classifyInstance(pos) {
    if (stateStatus !== 'ready') return 'solid';
    if (playing || viewMode === 'default') return missingSet.has(pos) ? 'ghost' : 'solid';
    if (viewMode === 'missing') return missingSet.has(pos) ? 'solid' : 'ghost';
    return (missingSet.has(pos) && activeLineInstances.has(pos)) ? 'focus' : 'ghost';
  }

  // Rewrites a batch's slots: after this, a slot is no longer the index of `instMap`; `batchRecords[].matrices` keeps that order.
  function writeInstances(targetMesh, matrices, colors, indices, copyColors, dropFrom = Infinity, localUp = null, dropY = 0) {
    targetMesh.count = indices.length;
    const hasDrop = dropY > 0 && localUp !== null;
    if (hasDrop) scratchDrop.copy(localUp).multiplyScalar(dropY);
    for (let k = 0; k < indices.length; k++) {
      const src = indices[k];
      if (hasDrop && src >= dropFrom) {
        scratchMatrix.copy(matrices[src]);
        scratchMatrix.elements[12] += scratchDrop.x;
        scratchMatrix.elements[13] += scratchDrop.y;
        scratchMatrix.elements[14] += scratchDrop.z;
        targetMesh.setMatrixAt(k, scratchMatrix);
      } else {
        targetMesh.setMatrixAt(k, matrices[src]);
      }
      if (copyColors && colors) targetMesh.setColorAt(k, colors[src]);
    }
    targetMesh.instanceMatrix.needsUpdate = true;
    if (copyColors && colors && targetMesh.instanceColor) targetMesh.instanceColor.needsUpdate = true;
  }

  function ensureCloneMesh(rec, kind, matTransform, renderOrder) {
    const matKey = `${kind}Material`, meshKey = `${kind}Mesh`;
    if (!rec[matKey]) rec[matKey] = cloneMaterialVariant(rec.origMaterial, matTransform);
    if (!rec[meshKey]) {
      const clone = new THREE.InstancedMesh(rec.mesh.geometry, rec[matKey], rec.origCount);
      clone.position.copy(rec.mesh.position);
      clone.quaternion.copy(rec.mesh.quaternion);
      clone.scale.copy(rec.mesh.scale);
      clone.frustumCulled = false;
      clone.castShadow = false;
      clone.receiveShadow = false;
      clone.renderOrder = renderOrder;
      if (kind === 'focus') clone.onBeforeRender = drawThrough;
      clone.visible = false;
      rec.mesh.parent?.add(clone);
      rec[meshKey] = clone;
    }
    return rec[meshKey];
  }

  function applyBatchVisuals() {
    const ghostLoose = !playing && stateStatus === 'ready' && viewMode !== 'default';
    for (const rec of batchRecords) {
      if (rec.kind === 'instanced') {
        const solidIdx = [], ghostIdx = [], focusIdx = [];
        const limit = playing && rec.stepEnd ? stepLimit(rec.stepEnd, filmStep, rec.origCount) : rec.origCount;
        const prevLimit = playing && rec.stepEnd ? (filmStep > 0 ? stepLimit(rec.stepEnd, filmStep - 1, rec.origCount) : 0) : rec.origCount;
        for (let i = 0; i < rec.origCount; i++) {
          if (i >= limit) break;
          const role = i < rec.inst.length ? classifyInstance(rec.inst[i]) : (stateStatus === 'ready' && viewMode !== 'default' ? 'ghost' : 'solid');
          if (role === 'focus') focusIdx.push(i);
          else if (role === 'ghost') ghostIdx.push(i);
          else solidIdx.push(i);
        }
        if (solidIdx.length) {
          writeInstances(rec.mesh, rec.matrices, rec.colors, solidIdx, true, prevLimit, rec.localUp, filmDropY);
          rec.mesh.material = rec.origMaterial;
          rec.mesh.castShadow = true;
          rec.mesh.receiveShadow = true;
          rec.mesh.renderOrder = 0;
          rec.mesh.visible = true;
        } else {
          rec.mesh.visible = false;
        }
        if (ghostIdx.length) {
          const gm = ensureCloneMesh(rec, 'ghost', makeGhostMaterial, 1);
          writeInstances(gm, rec.matrices, rec.colors, ghostIdx, false, prevLimit, rec.localUp, filmDropY);
          gm.visible = true;
        } else if (rec.ghostMesh) {
          rec.ghostMesh.visible = false;
        }
        if (focusIdx.length) {
          const fm = ensureCloneMesh(rec, 'focus', makeFocusMaterial, 2);
          writeInstances(fm, rec.matrices, rec.colors, focusIdx, true, prevLimit, rec.localUp, filmDropY);
          fm.visible = true;
        } else if (rec.focusMesh) {
          rec.focusMesh.visible = false;
        }
      } else {
        const limit = playing && rec.stepEnd ? stepLimit(rec.stepEnd, filmStep, 1) : 1;
        const prevLimit = playing && rec.stepEnd ? (filmStep > 0 ? stepLimit(rec.stepEnd, filmStep - 1, 1) : 0) : 1;
        if (limit === 0) {
          rec.mesh.visible = false;
          continue;
        }
        rec.mesh.visible = true;
        if (playing && prevLimit === 0 && filmDropY > 0 && rec.localUp) {
          rec.mesh.position.copy(rec.origPos).addScaledVector(rec.localUp, filmDropY);
        } else {
          rec.mesh.position.copy(rec.origPos);
        }
        const pos = rec.inst[0];
        const role = pos !== undefined ? classifyInstance(pos) : (stateStatus === 'ready' && viewMode !== 'default' ? 'ghost' : 'solid');
        rec.mesh.onBeforeRender = noop;
        if (role === 'focus') {
          if (!rec.focusMaterial) rec.focusMaterial = cloneMaterialVariant(rec.origMaterial, makeFocusMaterial);
          rec.mesh.material = rec.focusMaterial;
          rec.mesh.castShadow = false;
          rec.mesh.receiveShadow = false;
          rec.mesh.renderOrder = 2;
          rec.mesh.onBeforeRender = drawThrough;
        } else if (role === 'ghost') {
          if (!rec.ghostMaterial) rec.ghostMaterial = cloneMaterialVariant(rec.origMaterial, makeGhostMaterial);
          rec.mesh.material = rec.ghostMaterial;
          rec.mesh.castShadow = false;
          rec.mesh.receiveShadow = false;
          rec.mesh.renderOrder = 1;
        } else {
          rec.mesh.material = rec.origMaterial;
          rec.mesh.castShadow = true;
          rec.mesh.receiveShadow = true;
          rec.mesh.renderOrder = 0;
        }
      }
    }
    // Lines and loose triangles wait until the current step's instances have landed.
    const landedStep = (!playing || reducedMotion || filmDropFrac >= 1) ? filmStep : filmStep - 1;
    for (const el of edgeLines) {
      const count = playing && el.stepEnd ? stepLimit(el.stepEnd, landedStep, el.origCount) : el.origCount;
      el.geometry.setDrawRange(playing ? 0 : el.origStart, count);
    }
    for (const lm of looseMeshes) {
      const count = playing && lm.stepEnd ? stepLimit(lm.stepEnd, landedStep, lm.origCount) : lm.origCount;
      lm.mesh.geometry.setDrawRange(playing ? 0 : lm.origStart, count);
      if (ghostLoose) {
        if (!lm.ghostMaterial) lm.ghostMaterial = cloneMaterialVariant(lm.origMaterial, makeGhostMaterial);
        lm.mesh.material = lm.ghostMaterial;
        lm.mesh.castShadow = false;
        lm.mesh.receiveShadow = false;
        lm.mesh.renderOrder = 1;
      } else {
        lm.mesh.material = lm.origMaterial;
        lm.mesh.castShadow = true;
        lm.mesh.receiveShadow = true;
        lm.mesh.renderOrder = 0;
      }
    }
  }

  function syncUI() {
    if (rootEl && stateStatus !== 'none') rootEl.dataset.bmState = stateStatus;
    const ready = stateStatus === 'ready' && missingSet.size > 0;
    const modelReady = shown && !disposed;
    const canPlay = modelReady && totalSteps > 0;
    const showMissing = !playing && ready;
    if (playBtn) {
      playBtn.hidden = !canPlay;
      setPlayLabel(playBtn, playing ? 'Stop' : 'Play build');
      playBtn.setAttribute('aria-pressed', playing ? 'true' : 'false');
      playBtn.classList.toggle('bm-playing', playing);
    }
    if (missingSwitch) missingSwitch.hidden = !showMissing;
    if (controlsEl) controlsEl.hidden = !(canPlay || (modelReady && showMissing));

    let matchedActive = false;
    for (const btn of document.querySelectorAll('[data-bm-show-line]')) {
      const card = btn.closest('[data-instances]');
      const insts = parseInstances(card?.dataset.instances);
      const hasMissing = ready && insts.some(pos => missingSet.has(pos));
      btn.hidden = !hasMissing;
      const key = hasMissing ? `${card.dataset.instances}|${btn.dataset.bmLine || ''}` : '';
      const isActive = hasMissing && viewMode === 'line' && activeLineKey === key;
      if (isActive) {
        matchedActive = true;
        activeLineInstances = new Set(insts.filter(pos => missingSet.has(pos)));
      }
      btn.setAttribute('aria-pressed', isActive ? 'true' : 'false');
      const words = isActive ? 'Shown in the model' : 'Show in the model';
      if (btn.textContent !== words) btn.textContent = words;       // the DOM observer below would answer a rewrite with another
      card?.classList.toggle('bm-line-active', isActive);
    }

    if (viewMode === 'line' && (!ready || !matchedActive)) {
      viewMode = 'default';
      activeLineKey = '';
      activeLineInstances.clear();
      activeLineInfo = null;
    }
    if (missingSwitch) missingSwitch.setAttribute('aria-pressed', ready && viewMode !== 'default' ? 'true' : 'false');
    if (choiceNote) choiceNote.hidden = !(!playing && ready && viewMode !== 'default');
    if (stageLabel) {
      if (playing && totalSteps > 0) {
        const label = `Step ${filmStep + 1} of ${totalSteps}`;
        if (stageLabel.textContent !== label) stageLabel.textContent = label;
        stageLabel.hidden = false;
      } else if (!playing && ready && viewMode === 'line' && activeLineInfo) {
        stageLabel.textContent = `${activeLineInfo.name} · ${activeLineInfo.missing} of ${activeLineInfo.quantity} missing`;
        stageLabel.hidden = false;
      } else {
        stageLabel.hidden = true;
        stageLabel.textContent = '';
      }
    }
  }

  function updateFilmFrame() {
    const info = stepAt(filmElapsedMs, totalSteps);
    filmStep = info.step;
    filmDropFrac = reducedMotion ? 1 : info.dropFrac;
    const ease = 1 - filmDropFrac;
    filmDropY = reducedMotion ? 0 : ease * ease * ease * dropHeight;
    if (stageLabel) {
      const label = `Step ${filmStep + 1} of ${totalSteps}`;
      if (stageLabel.textContent !== label) stageLabel.textContent = label;
      stageLabel.hidden = false;
    }
    progressFill.style.width = `${(progressFraction(filmElapsedMs) * 100).toFixed(2)}%`;
    applyBatchVisuals();
  }

  function startFilm() {
    if (disposed || !shown || playing || totalSteps <= 0) return;
    playing = true;
    // Freeze the directional shadow map at the whole model so steps and drops do not shift it.
    filmStep = totalSteps - 1;
    filmDropFrac = 1;
    filmDropY = 0;
    applyBatchVisuals();
    renderer.shadowMap.autoUpdate = true;
    renderer.shadowMap.needsUpdate = true;
    renderer.render(scene, camera);
    renderer.shadowMap.autoUpdate = false;
    filmElapsedMs = 0;
    progressEl.hidden = false;
    updateFilmFrame();
    syncUI();
    drawFrame();
    syncLoop();
  }

  function stopFilm({ redraw = true, sync = true } = {}) {
    if (!playing) return;
    playing = false;
    filmElapsedMs = 0;
    filmStep = totalSteps > 0 ? totalSteps - 1 : 0;
    filmDropFrac = 1;
    filmDropY = 0;
    progressEl.hidden = true;
    progressFill.style.width = '0%';
    if (renderer) {
      renderer.shadowMap.autoUpdate = true;
      renderer.shadowMap.needsUpdate = true;
    }
    if (sync) syncUI();
    applyBatchVisuals();
    if (redraw && shown) requestDraw();
    if (sync) syncLoop();
  }

  function onPlayClick() {
    if (disposed || !shown) return;
    if (playing) stopFilm();
    else startFilm();
  }

  function refreshState() {
    if (!stateUrl || disposed) return Promise.resolve();
    const seq = ++fetchSeq;
    return fetch(stateUrl, { cache: 'no-store' })
      .then(res => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then(data => {
        if (disposed || seq !== fetchSeq) return;
        if (!data || !Array.isArray(data.missing)) throw new Error('Invalid state payload');
        missingSet.clear();
        for (const pos of data.missing) {
          if (Number.isFinite(pos)) missingSet.add(pos);
        }
        stateStatus = missingSet.size > 0 ? 'ready' : 'empty';
        if (stateStatus !== 'ready') {
          viewMode = 'default';
          activeLineKey = '';
          activeLineInstances.clear();
          activeLineInfo = null;
        }
        syncUI();
        applyBatchVisuals();
        if (shown) requestDraw();
      })
      .catch(() => {
        if (disposed || seq !== fetchSeq) return;
        missingSet.clear();
        stateStatus = 'failed';
        viewMode = 'default';
        activeLineKey = '';
        activeLineInstances.clear();
        activeLineInfo = null;
        syncUI();
        applyBatchVisuals();
        if (shown) requestDraw();
      });
  }

  function scheduleRefresh() {
    if (!stateUrl || disposed) return;
    if (refreshTimer) clearTimeout(refreshTimer);
    refreshTimer = setTimeout(() => { refreshTimer = 0; refreshState(); }, 150);
  }

  function onDocClick(e) {
    const btn = e.target.closest?.('[data-bm-show-line]');
    if (!btn || stateStatus !== 'ready' || missingSet.size === 0) return;
    const card = btn.closest('[data-instances]');
    const insts = parseInstances(card?.dataset.instances);
    const matching = insts.filter(pos => missingSet.has(pos));
    if (!matching.length) return;
    if (playing) stopFilm({ redraw: false, sync: false });
    const key = `${card.dataset.instances}|${btn.dataset.bmLine || ''}`;
    if (viewMode === 'line' && activeLineKey === key) {
      viewMode = 'default';
      activeLineKey = '';
      activeLineInstances.clear();
      activeLineInfo = null;
    } else {
      let info = null;
      try { info = JSON.parse(btn.dataset.bmLine || 'null'); } catch (_) {}
      viewMode = 'line';
      activeLineKey = key;
      activeLineInstances = new Set(matching);
      activeLineInfo = info || { name: 'Part', missing: matching.length, quantity: insts.length };
      stage.scrollIntoView({ behavior: reducedMotion ? 'auto' : 'smooth', block: 'nearest' });
    }
    syncUI();
    applyBatchVisuals();
    if (shown) requestDraw();
  }

  const canDraw = () => !disposed && shown && tabVisible && inView;
  const shouldSpin = () => canDraw() && !reducedMotion && !dragging && performance.now() >= pauseUntil;

  function updateCamera() {
    if (!camera || !target) return;
    const distFactor = window.innerWidth <= 760 ? 0.84 : 0.74;
    const d = (radius / Math.sin(THREE.MathUtils.degToRad(DEFAULT_CAMERA.fov * 0.5))) * distFactor;
    const cosEl = Math.cos(DEFAULT_CAMERA.elevation);
    camera.position.set(centre.x + d * cosEl * Math.sin(azimuth), centre.y + d * Math.sin(DEFAULT_CAMERA.elevation), centre.z + d * cosEl * Math.cos(azimuth));
    camera.near = d / 50;
    camera.far = d * 4;
    camera.lookAt(target);
    camera.updateProjectionMatrix();
  }
  function drawFrame() {
    updateCamera();
    renderer.render(scene, camera);
    needsDraw = false;
  }
  function tick(ts) {
    rafId = 0;
    if (!canDraw()) return;
    if (shouldSpin() || playing) {
      const dtMs = lastTs ? Math.min(Math.max(ts - lastTs, 0), 100) : 0;
      lastTs = ts;
      if (dtMs && shouldSpin()) azimuth += (dtMs / 1000) * TURN_SPEED;
      if (playing) {
        filmElapsedMs += dtMs;
        if (filmElapsedMs >= FILM_DURATION_MS) stopFilm({ redraw: false });
        else updateFilmFrame();
      }
      drawFrame();
      if (shouldSpin() || playing) rafId = requestAnimationFrame(tick);
      else lastTs = 0;
    } else {
      lastTs = 0;
      if (needsDraw) drawFrame();
    }
  }
  function syncLoop() {
    if (!canDraw()) {
      if (rafId) cancelAnimationFrame(rafId);
      rafId = 0;
      lastTs = 0;
      return;
    }
    if (shouldSpin() || playing || needsDraw) {
      if (!rafId) { lastTs = 0; rafId = requestAnimationFrame(tick); }
    } else if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = 0;
      lastTs = 0;
    }
  }
  function requestDraw() { needsDraw = true; syncLoop(); }
  function onVisibility() { tabVisible = document.visibilityState !== 'hidden'; syncLoop(); }
  function onMotionChange(e) {
    reducedMotion = e.matches;
    if (playing) {
      updateFilmFrame();
      requestDraw();
    }
    syncLoop();
  }
  function onResize() {
    if (!shown || disposed) return;
    const w = stage.clientWidth, h = stage.clientHeight;
    if (!w || !h) return;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    drawFrame();
    syncLoop();
  }
  function onPointerDown(e) {
    if (dragging || (e.pointerType === 'mouse' && e.button !== 0)) return;
    dragging = true;
    activePointerId = e.pointerId;
    lastX = e.clientX;
    pauseUntil = Infinity;
    if (pauseTimer) { clearTimeout(pauseTimer); pauseTimer = 0; }
    try { canvas.setPointerCapture(e.pointerId); } catch (_) {}
    syncLoop();
  }
  function onPointerMove(e) {
    if (!dragging || e.pointerId !== activePointerId) return;
    const dx = e.clientX - lastX;
    lastX = e.clientX;
    if (dx) { azimuth -= dx * 0.008; requestDraw(); }
  }
  function onPointerEnd(e) {
    if (!dragging || e.pointerId !== activePointerId) return;
    dragging = false;
    activePointerId = null;
    pauseUntil = performance.now() + 2500;
    if (pauseTimer) clearTimeout(pauseTimer);
    pauseTimer = setTimeout(() => { pauseTimer = 0; pauseUntil = 0; syncLoop(); }, 2500);
    syncLoop();
  }
  function onContextLost(e) { e.preventDefault(); fallback(new Error('WebGL context lost')); }
  function fallback(err) {
    if (disposed) return;
    disposed = true;
    playing = false;
    if (err) console.warn('bw-model3d:', err);
    if (rafId) cancelAnimationFrame(rafId);
    if (pauseTimer) clearTimeout(pauseTimer);
    if (refreshTimer) clearTimeout(refreshTimer);
    rafId = 0; pauseTimer = 0; refreshTimer = 0;
    resizeObs?.disconnect();
    viewObs?.disconnect();
    domObs?.disconnect();
    document.removeEventListener('visibilitychange', onVisibility);
    document.removeEventListener('click', onDocClick);
    playBtn?.removeEventListener('click', onPlayClick);
    motionQuery?.removeEventListener?.('change', onMotionChange);
    canvas?.removeEventListener('webglcontextlost', onContextLost, false);
    if (canvas && canvas.parentNode) canvas.parentNode.removeChild(canvas);
    if (progressEl.parentNode) progressEl.parentNode.removeChild(progressEl);
    if (picture) { picture.hidden = false; picture.style.display = ''; }
    stateStatus = stateUrl ? 'failed' : 'none';
    viewMode = 'default';
    syncUI();
    for (const rec of batchRecords) {
      disposeMaterialVariant(rec.ghostMaterial);
      disposeMaterialVariant(rec.focusMaterial);
    }
    for (const lm of looseMeshes) disposeMaterialVariant(lm.ghostMaterial);
    envTex?.dispose();
    renderer?.dispose();
    Object.assign(viewer, { stage: null, canvas: null, renderer: null, scene: null, camera: null, target: null, batches: [], instMap: new Map() });
  }

  try {
    if (!window.WebGLRenderingContext) throw new Error('WebGL unavailable');
    const w = stage.clientWidth || picture?.clientWidth || 320;
    const h = stage.clientHeight || picture?.clientHeight || Math.round((w * 11) / 16);
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(w, h, false);
    renderer.setClearColor(0xffffff, 1);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.NeutralToneMapping;
    renderer.toneMappingExposure = 1;
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    canvas = renderer.domElement;
    canvas.dataset.bwModel3d = '1';
    canvas.style.cssText = 'display:block;width:100%;height:auto;aspect-ratio:16/11;touch-action:pan-y;background:#fff;';
    canvas.addEventListener('webglcontextlost', onContextLost, false);
    scene = new THREE.Scene();
    const pmrem = new THREE.PMREMGenerator(renderer);
    const room = new RoomEnvironment();
    envTex = pmrem.fromScene(room, 0.04).texture;
    room.dispose();
    scene.environment = envTex;
    scene.environmentIntensity = 0.85;
    pmrem.dispose();
    camera = new THREE.PerspectiveCamera(DEFAULT_CAMERA.fov, w / h, 0.1, 1000);
  } catch (err) {
    fallback(err);
    return;
  }

  missingSwitch?.addEventListener('click', () => {
    if (playing || stateStatus !== 'ready' || missingSet.size === 0) return;
    viewMode = viewMode === 'default' ? 'missing' : 'default';      // a tapped line has the model pale too: the switch is on
    activeLineKey = '';
    activeLineInstances.clear();
    activeLineInfo = null;
    syncUI();
    applyBatchVisuals();
    if (shown) requestDraw();
  });
  playBtn?.addEventListener('click', onPlayClick);
  document.addEventListener('click', onDocClick);
  const initialStatePromise = stateUrl ? refreshState() : Promise.resolve();

  const loader = new GLTFLoader();
  loader.setMeshoptDecoder(MeshoptDecoder);
  loader.load(url, gltf => {
    if (disposed) return;
    try {
      const root = gltf.scene;
      const bw = root.userData?.bw || {};
      const bwBatches = Array.isArray(bw.batches) ? bw.batches : [];
      const bwLines = Array.isArray(bw.lines) ? bw.lines : [];
      const bwLoose = Array.isArray(bw.loose) ? bw.loose : [];
      totalSteps = Number.isInteger(bw.maxStep) && bw.maxStep >= 0 ? bw.maxStep + 1 : 0;
      const instMap = new Map();
      const batches = [];
      for (let b = 0; b < bwBatches.length; b++) {
        const inst = Array.isArray(bwBatches[b]?.inst) ? bwBatches[b].inst : [];
        const stepEnd = Array.isArray(bwBatches[b]?.stepEnd) ? bwBatches[b].stepEnd : null;
        for (let i = 0; i < inst.length; i++) instMap.set(inst[i], { batch: b, index: i });
        const node = root.getObjectByName(`batch-${b}`);
        const meshes = [];
        node?.traverse(obj => {
          if (!obj.isMesh) return;
          obj.frustumCulled = false;
          obj.castShadow = true;
          obj.receiveShadow = true;
          if (obj.isInstancedMesh) {
            obj.computeBoundingBox();
            obj.computeBoundingSphere();
            const matrices = [], m = new THREE.Matrix4();
            for (let i = 0; i < obj.count; i++) { obj.getMatrixAt(i, m); matrices.push(m.clone()); }
            let colors = null;
            if (obj.instanceColor) {
              colors = [];
              const c = new THREE.Color();
              for (let i = 0; i < obj.count; i++) { obj.getColorAt(i, c); colors.push(c.clone()); }
            }
            batchRecords.push({
              kind: 'instanced', inst, mesh: obj, origMaterial: obj.material, origCount: obj.count,
              stepEnd, localUp: null, matrices, colors, ghostMesh: null, ghostMaterial: null, focusMesh: null, focusMaterial: null,
            });
          } else {
            batchRecords.push({
              kind: 'single', inst, mesh: obj, origMaterial: obj.material, origPos: obj.position.clone(),
              stepEnd, localUp: null, ghostMaterial: null, focusMaterial: null,
            });
          }
          meshes.push(obj);
        });
        batches.push({ node: node || null, meshes, inst });
      }
      root.traverse(obj => {
        if (!obj.name || !obj.name.startsWith('edge-')) return;
        const idx = Number(obj.name.slice(5));
        const stepEnd = Number.isInteger(idx) && Array.isArray(bwLines[idx]?.stepEnd) ? bwLines[idx].stepEnd : null;
        obj.traverse(child => {
          if (!child.material) return;
          const mats = Array.isArray(child.material) ? child.material : [child.material];
          for (const m of mats) { m.transparent = true; m.opacity = 0.55; }
          child.frustumCulled = false;
          child.castShadow = false;
          child.receiveShadow = false;
          if (child.geometry) {
            edgeLines.push({
              geometry: child.geometry, stepEnd,
              origStart: child.geometry.drawRange.start, origCount: child.geometry.drawRange.count,
            });
          }
        });
      });
      root.traverse(obj => {
        if (!obj.name || !obj.name.startsWith('loose-')) return;        // primitives placed directly in a model
        const idx = Number(obj.name.slice(6));
        const stepEnd = Number.isInteger(idx) && Array.isArray(bwLoose[idx]?.stepEnd) ? bwLoose[idx].stepEnd : null;
        obj.traverse(child => {
          if (child.isMesh) {
            child.frustumCulled = false;
            child.castShadow = true;
            child.receiveShadow = true;
            looseMeshes.push({
              mesh: child, origMaterial: child.material, ghostMaterial: null, stepEnd,
              origStart: child.geometry.drawRange.start, origCount: child.geometry.drawRange.count,
            });
          }
        });
      });
      scene.add(root);
      root.updateMatrixWorld(true);
      for (const rec of batchRecords) {
        rec.localUp = computeLocalUp(rec.kind === 'instanced' ? rec.mesh : rec.mesh.parent);
      }
      const box = new THREE.Box3().setFromObject(root);
      if (box.isEmpty() || ![...box.min.toArray(), ...box.max.toArray()].every(Number.isFinite)) throw new Error('No usable model bounds');
      const center = box.getCenter(new THREE.Vector3());
      radius = Math.max(box.getBoundingSphere(new THREE.Sphere()).radius, 0.001);
      dropHeight = radius * 0.35;
      centre = center;
      target = new THREE.Vector3(center.x, center.y - radius * 0.06, center.z);

      const light = new THREE.DirectionalLight(0xffffff, 1.6);
      light.position.set(center.x - radius * 1.2, center.y + radius * 2.4, center.z + radius * 1.4);
      light.target.position.copy(center);
      light.castShadow = true;
      light.shadow.mapSize.set(2048, 2048);
      light.shadow.bias = -0.0004;
      light.shadow.radius = 5;
      light.shadow.normalBias = radius * 0.004;
      const s = radius * 1.3;
      light.shadow.camera.left = -s; light.shadow.camera.right = s;
      light.shadow.camera.top = s; light.shadow.camera.bottom = -s;
      light.shadow.camera.near = radius * 0.2;
      light.shadow.camera.far = radius * 6;
      light.shadow.camera.updateProjectionMatrix();
      scene.add(light, light.target);

      const ground = new THREE.Mesh(new THREE.CircleGeometry(radius * 3, 48), new THREE.ShadowMaterial({ opacity: 0.16 }));
      ground.rotation.x = -Math.PI / 2;
      ground.position.set(center.x, box.min.y - radius * 0.002, center.z);
      ground.receiveShadow = true;
      scene.add(ground);

      applyBatchVisuals();
      drawFrame();
      shown = true;
      tabVisible = document.visibilityState !== 'hidden';
      reducedMotion = Boolean(motionQuery && motionQuery.matches);
      if (picture) { picture.hidden = true; picture.style.display = 'none'; }
      stage.appendChild(canvas);
      stage.appendChild(progressEl);
      syncUI();
      Object.assign(viewer, { stage, canvas, renderer, scene, camera, target, batches, instMap });

      canvas.addEventListener('pointerdown', onPointerDown);
      canvas.addEventListener('pointermove', onPointerMove);
      canvas.addEventListener('pointerup', onPointerEnd);
      canvas.addEventListener('pointercancel', onPointerEnd);
      document.addEventListener('visibilitychange', onVisibility);
      motionQuery?.addEventListener?.('change', onMotionChange);
      if (window.ResizeObserver) { resizeObs = new ResizeObserver(onResize); resizeObs.observe(stage); }
      if (window.IntersectionObserver) {
        viewObs = new IntersectionObserver(entries => {
          inView = Boolean(entries[entries.length - 1]?.isIntersecting);
          syncLoop();
        });
        viewObs.observe(canvas);
      }
      if (stateUrl && rootEl && window.MutationObserver) {
        domObs = new MutationObserver(mutations => {
          let shouldSync = false, shouldRefetch = false;
          for (const m of mutations) {
            if (m.type === 'attributes') {
              shouldRefetch = true;
            } else if (m.target.closest?.('[data-bc-pl-progress], [data-bc-pl-receipt], [data-bc-found-message], [data-bc-take-message], [data-bc-message]')) {
              shouldRefetch = true;
            } else if (m.target.closest?.('[data-bc-missing-rows], [data-bc-tab-inventory]')) {
              shouldSync = true;
            }
          }
          if (shouldSync) { syncUI(); applyBatchVisuals(); if (shown) requestDraw(); }
          if (shouldRefetch) scheduleRefresh();
        });
        domObs.observe(rootEl, { childList: true, subtree: true, attributes: true, attributeFilter: ['data-bc-pl-missing', 'data-record'] });
      }
      initialStatePromise.then(() => { if (!disposed && shown) requestDraw(); });
      syncLoop();
    } catch (err) {
      fallback(err);
    }
  }, undefined, err => fallback(err));
}

function init() {
  const stage = document.querySelector('.bm-stage[data-model-url]');
  if (!stage) return;
  if (document.readyState === 'complete') start(stage);
  else window.addEventListener('load', () => start(stage), { once: true });
}

init();
