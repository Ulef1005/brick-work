import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { MeshoptDecoder } from 'three/addons/libs/meshopt_decoder.module.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';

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

function start(stage) {
  const url = stage.dataset.modelUrl;
  if (!url || document.querySelector('canvas[data-bw-model3d]')) return;
  const stateUrl = stage.dataset.stateUrl || '';
  const picture = stage.querySelector(':scope > .bc-hero-picture');
  const rootEl = document.getElementById('bw-collection');
  const controlsEl = document.querySelector('[data-bm-controls]');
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
  const missingSet = new Set(), batchRecords = [], looseMeshes = [];

  function classifyInstance(pos) {
    if (stateStatus !== 'ready') return 'solid';
    if (viewMode === 'default') return missingSet.has(pos) ? 'ghost' : 'solid';
    if (viewMode === 'missing') return missingSet.has(pos) ? 'solid' : 'ghost';
    return (missingSet.has(pos) && activeLineInstances.has(pos)) ? 'focus' : 'ghost';
  }

  // Rewrites a batch's slots: after this, a slot is no longer the index of `instMap`; `batchRecords[].matrices` keeps that order.
  function writeInstances(targetMesh, matrices, colors, indices, copyColors) {
    targetMesh.count = indices.length;
    for (let k = 0; k < indices.length; k++) {
      const src = indices[k];
      targetMesh.setMatrixAt(k, matrices[src]);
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
    for (const rec of batchRecords) {
      if (rec.kind === 'instanced') {
        const solidIdx = [], ghostIdx = [], focusIdx = [];
        for (let i = 0; i < rec.origCount; i++) {
          const role = i < rec.inst.length ? classifyInstance(rec.inst[i]) : (stateStatus === 'ready' && viewMode !== 'default' ? 'ghost' : 'solid');
          if (role === 'focus') focusIdx.push(i);
          else if (role === 'ghost') ghostIdx.push(i);
          else solidIdx.push(i);
        }
        if (solidIdx.length) {
          writeInstances(rec.mesh, rec.matrices, rec.colors, solidIdx, true);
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
          writeInstances(gm, rec.matrices, rec.colors, ghostIdx, false);
          gm.visible = true;
        } else if (rec.ghostMesh) {
          rec.ghostMesh.visible = false;
        }
        if (focusIdx.length) {
          const fm = ensureCloneMesh(rec, 'focus', makeFocusMaterial, 2);
          writeInstances(fm, rec.matrices, rec.colors, focusIdx, true);
          fm.visible = true;
        } else if (rec.focusMesh) {
          rec.focusMesh.visible = false;
        }
      } else {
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
    const ghostLoose = stateStatus === 'ready' && viewMode !== 'default';
    for (const lm of looseMeshes) {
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
    if (controlsEl) controlsEl.hidden = !ready;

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
    if (choiceNote) choiceNote.hidden = !(ready && viewMode !== 'default');
    if (stageLabel) {
      if (ready && viewMode === 'line' && activeLineInfo) {
        stageLabel.textContent = `${activeLineInfo.name} · ${activeLineInfo.missing} of ${activeLineInfo.quantity} missing`;
        stageLabel.hidden = false;
      } else {
        stageLabel.hidden = true;
        stageLabel.textContent = '';
      }
    }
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
    if (shouldSpin()) {
      if (lastTs) azimuth += Math.min((ts - lastTs) / 1000, 0.1) * TURN_SPEED;
      lastTs = ts;
      drawFrame();
      rafId = requestAnimationFrame(tick);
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
    if (shouldSpin() || needsDraw) {
      if (!rafId) { lastTs = 0; rafId = requestAnimationFrame(tick); }
    } else if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = 0;
      lastTs = 0;
    }
  }
  function requestDraw() { needsDraw = true; syncLoop(); }
  function onVisibility() { tabVisible = document.visibilityState !== 'hidden'; syncLoop(); }
  function onMotionChange(e) { reducedMotion = e.matches; syncLoop(); }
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
    motionQuery?.removeEventListener?.('change', onMotionChange);
    canvas?.removeEventListener('webglcontextlost', onContextLost, false);
    if (canvas && canvas.parentNode) canvas.parentNode.removeChild(canvas);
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
    if (stateStatus !== 'ready' || missingSet.size === 0) return;
    viewMode = viewMode === 'default' ? 'missing' : 'default';      // a tapped line has the model pale too: the switch is on
    activeLineKey = '';
    activeLineInstances.clear();
    activeLineInfo = null;
    syncUI();
    applyBatchVisuals();
    if (shown) requestDraw();
  });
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
      const instMap = new Map();
      const batches = [];
      for (let b = 0; b < bwBatches.length; b++) {
        const inst = Array.isArray(bwBatches[b]?.inst) ? bwBatches[b].inst : [];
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
              matrices, colors, ghostMesh: null, ghostMaterial: null, focusMesh: null, focusMaterial: null,
            });
          } else {
            batchRecords.push({ kind: 'single', inst, mesh: obj, origMaterial: obj.material, ghostMaterial: null, focusMaterial: null });
          }
          meshes.push(obj);
        });
        batches.push({ node: node || null, meshes, inst });
      }
      root.traverse(obj => {
        if (!obj.name || !obj.name.startsWith('edge-')) return;
        obj.traverse(child => {
          if (!child.material) return;
          const mats = Array.isArray(child.material) ? child.material : [child.material];
          for (const m of mats) { m.transparent = true; m.opacity = 0.55; }
          child.frustumCulled = false;
          child.castShadow = false;
          child.receiveShadow = false;
        });
      });
      root.traverse(obj => {
        if (!obj.name || !obj.name.startsWith('loose-')) return;        // primitives placed directly in a model
        obj.traverse(child => {
          if (child.isMesh) {
            child.frustumCulled = false;
            child.castShadow = true;
            child.receiveShadow = true;
            looseMeshes.push({ mesh: child, origMaterial: child.material, ghostMaterial: null });
          }
        });
      });
      scene.add(root);
      const box = new THREE.Box3().setFromObject(root);
      if (box.isEmpty() || ![...box.min.toArray(), ...box.max.toArray()].every(Number.isFinite)) throw new Error('No usable model bounds');
      const center = box.getCenter(new THREE.Vector3());
      radius = Math.max(box.getBoundingSphere(new THREE.Sphere()).radius, 0.001);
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
      syncUI();
      drawFrame();
      shown = true;
      tabVisible = document.visibilityState !== 'hidden';
      reducedMotion = Boolean(motionQuery && motionQuery.matches);
      if (picture) { picture.hidden = true; picture.style.display = 'none'; }
      stage.appendChild(canvas);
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
