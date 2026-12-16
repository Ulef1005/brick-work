// The "Turn in 3D" dialog of the build test's AI model pages. Loaded by the first click on a "Turn in 3D" button, never on page load.
// It shows a GLB made by brickwork/ldraw3d with the three.js that Brick Work vendors (copied next to this file by scripts/build_test_site.py).
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { MeshoptDecoder } from 'three/addons/libs/meshopt_decoder.module.js';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';

const FOV = 30;
const AZIMUTH = 0.75;     // the angle of the app's 3D view (static/web/toni/bw-model3d.js DEFAULT_CAMERA)
const ELEVATION = 0.42;
const ZOOM_STEP = 1.25;

const $ = id => document.getElementById(id);
let dialog = null;
let ui = null;
let three = null;         // { renderer, scene, camera, controls, stage }
let current = null;       // { button, showInst }
let shownRoot = null;
let fit = { centre: new THREE.Vector3(), distance: 1 };
let wanted = 0;           // counts loads: an answer to an old load is dropped
const cache = new Map();  // url -> Promise of the loaded scene

function init() {
  if (dialog) return;
  dialog = $('bt-3d');
  ui = {
    eyebrow: $('bt-3d-eyebrow'), title: $('bt-3d-title'), caption: $('bt-3d-caption'), stage: $('bt-3d-stage'),
    loading: $('bt-3d-loading'), fill: $('bt-3d-fill'), error: $('bt-3d-error'), retry: $('bt-3d-retry'),
    switchLabel: $('bt-3d-switch'), switchInput: $('bt-3d-inst'),
  };
  dialog.querySelector('[data-3d-close]').addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });
  dialog.addEventListener('close', () => { wanted++; clear(); });
  ui.retry.addEventListener('click', () => show());
  ui.switchInput.addEventListener('change', () => { current.showInst = ui.switchInput.checked; show(); });
  $('bt-3d-in').addEventListener('click', () => zoom(1 / ZOOM_STEP));
  $('bt-3d-out').addEventListener('click', () => zoom(ZOOM_STEP));
  $('bt-3d-reset').addEventListener('click', () => { if (three && shownRoot) place(); });
}

function startThree() {
  if (three) return;
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.domElement.className = 'bt-3d-canvas';
  renderer.domElement.setAttribute('aria-label', 'The 3D model. Drag to turn.');
  ui.stage.prepend(renderer.domElement);
  const scene = new THREE.Scene();
  const pmrem = new THREE.PMREMGenerator(renderer);
  scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
  const sun = new THREE.DirectionalLight(0xffffff, 1.2);
  sun.position.set(-2, 4, 3);
  scene.add(sun);
  const camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 1000);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enablePan = false;
  controls.addEventListener('change', render);
  three = { renderer, scene, camera, controls, stage: ui.stage };
  new ResizeObserver(resize).observe(ui.stage);
}

function resize() {
  if (!three) return;
  const width = Math.max(ui.stage.clientWidth, 1), height = Math.max(ui.stage.clientHeight, 1);
  three.renderer.setSize(width, height, false);
  three.camera.aspect = width / height;
  three.camera.updateProjectionMatrix();
  render();
}

function render() {
  if (three) three.renderer.render(three.scene, three.camera);
}

function clear() {
  if (three && shownRoot) three.scene.remove(shownRoot);
  shownRoot = null;
  render();
}

function zoom(factor) {
  if (!three || !shownRoot) return;
  const { camera, controls } = three;
  const offset = camera.position.clone().sub(controls.target);
  const length = Math.min(Math.max(offset.length() * factor, fit.distance * 0.35), fit.distance * 3);
  camera.position.copy(controls.target).add(offset.setLength(length));
  controls.update();
  render();
}

// The whole model in view, from the angle of the app's 3D view.
function place() {
  const { camera, controls } = three;
  const box = new THREE.Box3().setFromObject(shownRoot);
  const centre = box.getCenter(new THREE.Vector3());
  const radius = Math.max(box.getBoundingSphere(new THREE.Sphere()).radius, 0.001);
  const distance = radius / Math.sin((FOV * Math.PI) / 360) * 1.05;
  fit = { centre, distance };
  camera.near = distance / 100;
  camera.far = distance * 20;
  camera.position.set(
    centre.x + distance * Math.cos(ELEVATION) * Math.sin(AZIMUTH),
    centre.y + distance * Math.sin(ELEVATION),
    centre.z + distance * Math.cos(ELEVATION) * Math.cos(AZIMUTH),
  );
  controls.target.copy(centre);
  controls.minDistance = distance * 0.35;
  controls.maxDistance = distance * 3;
  camera.updateProjectionMatrix();
  controls.update();
  render();
}

function load(url, onProgress) {
  if (!cache.has(url)) {
    const loader = new GLTFLoader();
    loader.setMeshoptDecoder(MeshoptDecoder);
    const promise = new Promise((resolve, reject) => {
      loader.load(url, gltf => {
        gltf.scene.traverse(obj => {
          if (obj.isMesh) obj.frustumCulled = false;
          if (obj.isLine || obj.isLineSegments) {
            for (const m of Array.isArray(obj.material) ? obj.material : [obj.material]) { m.transparent = true; m.opacity = 0.55; }
          }
        });
        resolve(gltf.scene);
      }, event => onProgress(event.lengthComputable ? event.loaded / event.total : 0.3), reject);
    });
    promise.catch(() => cache.delete(url));
    cache.set(url, promise);
  }
  return cache.get(url);
}

function show() {
  const b = current.button.dataset;
  const inst = current.showInst && b['3dInst'];
  ui.eyebrow.textContent = b['3dEyebrow'];
  ui.title.textContent = inst ? b['3dInstTitle'] : b['3dTitle'];
  ui.caption.textContent = inst ? b['3dInstCaption'] : b['3dCaption'];
  const url = inst || b['3d'];
  const ticket = ++wanted;
  ui.error.hidden = true;
  ui.loading.hidden = false;
  ui.fill.style.width = '20%';
  clear();
  try { startThree(); } catch (error) {   // no WebGL: the same message as a file that did not load
    ui.loading.hidden = true;
    ui.error.hidden = false;
    return;
  }
  load(url, fraction => { if (ticket === wanted) ui.fill.style.width = `${Math.round(20 + 80 * fraction)}%`; }).then(scene => {
    if (ticket !== wanted) return;
    shownRoot = scene;
    three.scene.add(scene);
    ui.loading.hidden = true;
    resize();
    place();
  }).catch(() => {
    if (ticket !== wanted) return;
    ui.loading.hidden = true;
    ui.error.hidden = false;
  });
}

export function open(button) {
  init();
  const only = button.hasAttribute('data-3d-only');
  current = { button, showInst: only };
  ui.switchLabel.hidden = !button.dataset['3dInst'] && !only;
  ui.switchInput.checked = only;
  ui.switchInput.disabled = only;
  if (!dialog.open) dialog.showModal();
  show();
}
