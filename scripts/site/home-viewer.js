// One part in 3D: load a small GLB, light it, turn it on demand, change its colour, and dispose cleanly.
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { MeshoptDecoder } from 'three/addons/libs/meshopt_decoder.module.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';

const loader = new GLTFLoader().setMeshoptDecoder(MeshoptDecoder);
const KEY_STEP = (15 * Math.PI) / 180;
const MIN_PHI = 0.15;
const MAX_PHI = Math.PI - 0.15;
const DAMPING = 0.88;
const VEL_EPS = 0.0002;
const SPIN_MS = 4500;
const SPIN_SPEED = 0.36; // rad/s (same as 0.006 rad per frame at 60 Hz)
const RADIUS = 4.75;
const START_POS = new THREE.Vector3(2.6, 2.2, 3.7).setLength(RADIUS);
const START_SPHERICAL = new THREE.Spherical().setFromVector3(START_POS);

function disposeMaterial(material) {
  if (!material) return;
  for (const value of Object.values(material)) {
    if (value && value.isTexture) value.dispose();
  }
  material.dispose?.();
}

function disposeObject(root) {
  root.traverse((obj) => {
    if (obj.geometry) obj.geometry.dispose();
    if (Array.isArray(obj.material)) {
      obj.material.forEach(disposeMaterial);
    } else if (obj.material) {
      disposeMaterial(obj.material);
    }
  });
}

function applyColour(root, hex) {
  root.traverse((obj) => {
    for (const material of [].concat(obj.material || [])) {
      material.color?.set(hex);
      material.vertexColors = false;
      material.needsUpdate = true;
    }
    if (obj.instanceColor) {
      obj.instanceColor.array.fill(1);
      obj.instanceColor.needsUpdate = true;
    }
  });
}

export function stage(canvas, { zoom = 1, onLost, still = matchMedia('(prefers-reduced-motion: reduce)') } = {}) {
  const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true });
  renderer.toneMapping = THREE.NeutralToneMapping;
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(26, 1, 0.001, 100);
  const pmrem = new THREE.PMREMGenerator(renderer);
  const envTarget = pmrem.fromScene(new RoomEnvironment(), 0.04);
  scene.environment = envTarget.texture;
  scene.environmentIntensity = 0.75;
  pmrem.dispose();
  const sun = new THREE.DirectionalLight(0xffffff, 1.9);
  sun.position.set(2, 4, 3);
  scene.add(sun);

  let part = null;
  let chosenColour = null;
  let autoSpin = false;
  let spinElapsed = 0;
  let lastTime = null;
  let theta = START_SPHERICAL.theta;
  let phi = START_SPHERICAL.phi;
  let velTheta = 0;
  let velPhi = 0;
  let pointer = null;
  let inView = true;
  let tabVisible = !document.hidden;
  let alive = true;
  let dirty = false;
  let rafId = 0;
  let loadToken = 0;

  const updateCamera = () => {
    const sinPhi = Math.sin(phi);
    camera.position.set(
      RADIUS * sinPhi * Math.sin(theta),
      RADIUS * Math.cos(phi),
      RADIUS * sinPhi * Math.cos(theta),
    );
    camera.lookAt(0, 0, 0);
  };

  const size = () => {
    const w = canvas.clientWidth || canvas.width;
    const h = canvas.clientHeight || canvas.height;
    if (!w || !h) return;
    renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2));
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
  };

  const isDamping = () => !still.matches && (!pointer || pointer.mode !== 'drag') && (Math.abs(velTheta) > VEL_EPS || Math.abs(velPhi) > VEL_EPS);
  const shouldRun = () => alive && part !== null && inView && tabVisible && (dirty || (autoSpin && !still.matches) || isDamping());

  const clearPart = () => {
    if (!part) return;
    scene.remove(part);
    disposeObject(part);
    part = null;
  };

  const stopLoop = () => {
    if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = 0;
    }
    lastTime = null;
  };

  const drawNow = () => {
    if (!alive || !part) return;
    updateCamera();
    renderer.render(scene, camera);
    dirty = false;
  };

  const tick = (now) => {
    rafId = 0;
    if (!alive || !part || !inView || !tabVisible) {
      lastTime = null;
      return;
    }
    const dt = typeof now === 'number' && lastTime !== null ? Math.max(0, now - lastTime) : 0;
    lastTime = typeof now === 'number' ? now : null;
    if (autoSpin && !still.matches) {
      const step = Math.min(dt, Math.max(0, SPIN_MS - spinElapsed));
      spinElapsed += step;
      part.rotation.y += (SPIN_SPEED * step) / 1000;
      if (spinElapsed >= SPIN_MS) autoSpin = false;
    }
    if (isDamping()) {
      theta += velTheta;
      phi = Math.min(MAX_PHI, Math.max(MIN_PHI, phi + velPhi));
      velTheta *= DAMPING;
      velPhi *= DAMPING;
      if (Math.abs(velTheta) <= VEL_EPS) velTheta = 0;
      if (Math.abs(velPhi) <= VEL_EPS) velPhi = 0;
    }
    drawNow();
    if (shouldRun()) rafId = requestAnimationFrame(tick);
    else lastTime = null;
  };

  const kick = () => {
    if (!rafId && shouldRun()) rafId = requestAnimationFrame(tick);
  };

  const stopSpin = () => {
    autoSpin = false;
    if (!dirty && !isDamping()) stopLoop();
  };

  // Custom pointer handling keeps vertical touch swipes scrolling the page without wheel or zoom capture.
  const onPointerDown = (event) => {
    if (pointer || (event.pointerType === 'mouse' && event.button !== 0)) return;
    velTheta = 0;
    velPhi = 0;
    pointer = {
      id: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      lastX: event.clientX,
      lastY: event.clientY,
      mode: event.pointerType === 'touch' ? 'decide' : 'drag',
    };
    if (pointer.mode === 'drag') {
      stopSpin();
      canvas.setPointerCapture(event.pointerId);
    } else if (!shouldRun()) {
      stopLoop();
    }
  };

  const onPointerMove = (event) => {
    if (!pointer || event.pointerId !== pointer.id) return;
    if (pointer.mode === 'scroll') return;
    if (pointer.mode === 'decide') {
      const totalX = event.clientX - pointer.startX;
      const totalY = event.clientY - pointer.startY;
      if (Math.hypot(totalX, totalY) < 6) return;
      if (Math.abs(totalX) > Math.abs(totalY)) {
        pointer.mode = 'drag';
        stopSpin();
        velTheta = 0;
        velPhi = 0;
        canvas.setPointerCapture(event.pointerId);
      } else {
        pointer.mode = 'scroll';
        return;
      }
    }
    const dx = event.clientX - pointer.lastX;
    const dy = event.clientY - pointer.lastY;
    pointer.lastX = event.clientX;
    pointer.lastY = event.clientY;
    const dTheta = -dx * 0.008;
    const dPhi = -dy * 0.008;
    theta += dTheta;
    phi = Math.min(MAX_PHI, Math.max(MIN_PHI, phi + dPhi));
    if (!still.matches) {
      velTheta = dTheta;
      velPhi = dPhi;
    }
    dirty = true;
    kick();
  };

  const endPointer = (event, cancelled) => {
    if (!pointer || event.pointerId !== pointer.id) return;
    if (pointer.mode === 'drag' && canvas.hasPointerCapture(event.pointerId)) {
      canvas.releasePointerCapture(event.pointerId);
    } else if (!cancelled && pointer.mode === 'decide') {
      stopSpin();
    }
    pointer = null;
    kick();
  };

  const onPointerUp = (event) => endPointer(event, false);
  const onPointerCancel = (event) => endPointer(event, true);

  const onKeyDown = (event) => {
    if (event.key === 'ArrowLeft') theta += KEY_STEP;
    else if (event.key === 'ArrowRight') theta -= KEY_STEP;
    else if (event.key === 'ArrowUp') phi = Math.min(MAX_PHI, Math.max(MIN_PHI, phi - KEY_STEP));
    else if (event.key === 'ArrowDown') phi = Math.min(MAX_PHI, Math.max(MIN_PHI, phi + KEY_STEP));
    else return;
    event.preventDefault();
    stopSpin();
    velTheta = 0;
    velPhi = 0;
    dirty = true;
    kick();
  };

  const onVisibilityChange = () => {
    tabVisible = !document.hidden;
    if (tabVisible) kick();
    else stopLoop();
  };

  const onMotionChange = () => {
    if (!still.matches) return;
    autoSpin = false;
    velTheta = 0;
    velPhi = 0;
    if (!dirty) stopLoop();
  };

  const onContextLost = (event) => {
    event.preventDefault();
    alive = false;
    stopLoop();
    onLost?.();
  };

  const viewObserver = new IntersectionObserver((entries) => {
    inView = entries.some((entry) => entry.isIntersecting);
    if (inView) kick();
    else stopLoop();
  });
  viewObserver.observe(canvas);

  const resizeObserver = new ResizeObserver(() => {
    size();
    dirty = true;
    kick();
  });
  resizeObserver.observe(canvas);

  canvas.style.touchAction = 'pan-y';
  canvas.addEventListener('pointerdown', onPointerDown);
  canvas.addEventListener('pointermove', onPointerMove);
  canvas.addEventListener('pointerup', onPointerUp);
  canvas.addEventListener('pointercancel', onPointerCancel);
  canvas.addEventListener('keydown', onKeyDown);
  canvas.addEventListener('webglcontextlost', onContextLost);
  document.addEventListener('visibilitychange', onVisibilityChange);
  still.addEventListener('change', onMotionChange);

  async function show(url) {
    const token = ++loadToken;
    clearPart();
    autoSpin = false;
    velTheta = 0;
    velPhi = 0;
    dirty = false;
    stopLoop();
    const { scene: next } = await loader.loadAsync(url);
    if (!alive || token !== loadToken) {
      disposeObject(next);
      return 'stale';
    }
    const box = new THREE.Box3().setFromObject(next);
    const center = box.getCenter(new THREE.Vector3());
    const radius = box.getSize(new THREE.Vector3()).length() / 2 || 1;
    next.position.sub(center);
    const group = new THREE.Group();
    group.add(next);
    group.scale.setScalar(zoom / radius);
    if (chosenColour) applyColour(group, chosenColour);
    part = group;
    scene.add(part);
    theta = START_SPHERICAL.theta;
    phi = START_SPHERICAL.phi;
    velTheta = 0;
    velPhi = 0;
    autoSpin = !still.matches;
    spinElapsed = 0;
    lastTime = null;
    size();
    drawNow();
    kick();
    return 'shown';
  }

  function colour(hex) {
    chosenColour = hex;
    if (!part) return;
    applyColour(part, hex);
    dirty = true;
    kick();
  }

  function dispose() {
    alive = false;
    stopLoop();
    viewObserver.disconnect();
    resizeObserver.disconnect();
    canvas.removeEventListener('pointerdown', onPointerDown);
    canvas.removeEventListener('pointermove', onPointerMove);
    canvas.removeEventListener('pointerup', onPointerUp);
    canvas.removeEventListener('pointercancel', onPointerCancel);
    canvas.removeEventListener('keydown', onKeyDown);
    canvas.removeEventListener('webglcontextlost', onContextLost);
    document.removeEventListener('visibilitychange', onVisibilityChange);
    still.removeEventListener('change', onMotionChange);
    clearPart();
    envTarget.dispose();
    renderer.dispose();
  }

  return { show, colour, dispose };
}
