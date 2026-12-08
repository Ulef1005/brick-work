import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { MeshoptDecoder } from 'three/addons/libs/meshopt_decoder.module.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';

export const DEFAULT_CAMERA = { fov: 30, azimuth: 0.75, elevation: 0.42 };
export const viewer = { stage: null, canvas: null, renderer: null, scene: null, camera: null, target: null, batches: [], instMap: new Map() };

const TURN_SPEED = (Math.PI * 2) / 30;

function start(stage) {
  const url = stage.dataset.modelUrl;
  if (!url || document.querySelector('canvas[data-bw-model3d]')) return;
  const picture = stage.querySelector(':scope > .bc-hero-picture');
  const motionQuery = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
  let disposed = false, shown = false, rafId = 0, pauseTimer = 0, lastTs = 0, needsDraw = false;
  let dragging = false, activePointerId = null, lastX = 0, pauseUntil = 0;
  let azimuth = DEFAULT_CAMERA.azimuth, tabVisible = document.visibilityState !== 'hidden', inView = true;
  let reducedMotion = Boolean(motionQuery && motionQuery.matches);
  let envTex = null, resizeObs = null, viewObs = null, renderer = null, canvas = null, scene = null, camera = null, target = null, centre = null, radius = 1;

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
    rafId = 0; pauseTimer = 0;
    resizeObs?.disconnect();
    viewObs?.disconnect();
    document.removeEventListener('visibilitychange', onVisibility);
    motionQuery?.removeEventListener?.('change', onMotionChange);
    canvas?.removeEventListener('webglcontextlost', onContextLost, false);
    if (canvas && canvas.parentNode) canvas.parentNode.removeChild(canvas);
    if (picture) { picture.hidden = false; picture.style.display = ''; }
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
          if (obj.isInstancedMesh) { obj.computeBoundingBox(); obj.computeBoundingSphere(); }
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
        obj.traverse(child => { if (child.isMesh) { child.frustumCulled = false; child.castShadow = true; child.receiveShadow = true; } });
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
