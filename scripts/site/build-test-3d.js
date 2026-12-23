// The "Turn in 3D" dialog of the build test's AI model pages. Loaded by the first click on a "Turn in 3D" button, never on page load.
// It shows a GLB made by brickwork/ldraw3d with the three.js that Brick Work vendors (copied next to this file by scripts/build_test_site.py).
// A run's GLB may carry marks: the instance table of the GLB (scene extras `bw`) lists the type-1 lines of the model's .ldr in file order, so
// the instance with `bw.batches[n].inst[k] = i` is line i, and `piece_marks[i]` says how right it is. Pieces the scorer matched to nothing
// (`left_out_pieces`, lines of the instructions model) are drawn see-through from the instructions GLB, in the same frame.
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { MeshoptDecoder } from 'three/addons/libs/meshopt_decoder.module.js';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import { displayTransform, startOf } from './build-test-3d-fit.js';

const FOV = 30;
const AZIMUTH = (130 * Math.PI) / 180;     // the side of the front pictures: their camera stands at +x, +z of the LDraw model (az 40), which is +x, -z here
const ZOOM_STEP = 1.25;
// The mark colours: the pale model, Orange and Pink of the approved design (as static/web/toni/bw-model3d-steps.js, and --bt-3d-* in marketing.css).
const MARK_COLOURS = { F: 0xE4E5E7, C: 0xB00D6B, X: 0xDA4E08 };
const WRONG = 0xDA4E08;

const $ = id => document.getElementById(id);
let dialog = null;
let ui = null;
let three = null;         // { renderer, scene, camera, controls, stage }
let current = null;       // { button, showInst, showMistakes, elevation }
let shownRoot = null;     // the group that holds the model and its see-through pieces
let shownScene = null;    // the loaded scene of the model shown (shared with the cache: never keep a change on it)
let ghosts = null;
let fit = { centre: new THREE.Vector3(), distance: 1 };
let moved = false;        // the visitor turned or zoomed since the last fit
let wanted = 0;           // counts loads: an answer to an old load is dropped
const cache = new Map();  // url -> { promise of the loaded scene, listeners of its progress }
const edgeCache = new WeakMap();
let markMaterial = null;
let ghostMaterials = null;

function init() {
  if (dialog) return;
  dialog = $('bt-3d');
  ui = {
    eyebrow: $('bt-3d-eyebrow'), title: $('bt-3d-title'), caption: $('bt-3d-caption'), files: $('bt-3d-files'), stage: $('bt-3d-stage'),
    loading: $('bt-3d-loading'), fill: $('bt-3d-fill'), error: $('bt-3d-error'), retry: $('bt-3d-retry'),
    switchLabel: $('bt-3d-switch'), switchInput: $('bt-3d-inst'),
    mistakesLabel: $('bt-3d-mswitch'), mistakesInput: $('bt-3d-mistakes'), key: $('bt-3d-key'),
  };
  dialog.querySelector('[data-3d-close]').addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });
  dialog.addEventListener('close', () => { wanted++; clear(); });
  ui.retry.addEventListener('click', () => show());
  ui.switchInput.addEventListener('change', () => { current.showInst = ui.switchInput.checked; show(); });
  if (ui.mistakesInput) ui.mistakesInput.addEventListener('change', () => { current.showMistakes = ui.mistakesInput.checked; relook(); });
  $('bt-3d-in').addEventListener('click', () => zoom(1 / ZOOM_STEP));
  $('bt-3d-out').addEventListener('click', () => zoom(ZOOM_STEP));
  $('bt-3d-reset').addEventListener('click', () => { if (three && shownRoot) place(); });
}

function startThree() {
  if (three) return;
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  try {
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.domElement.className = 'bt-3d-canvas';
    renderer.domElement.setAttribute('aria-label', 'The 3D model. Drag to turn.');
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
    controls.addEventListener('start', () => { moved = true; });     // drag, wheel or pinch; 'change' also fires from our own controls.update()
    ui.stage.prepend(renderer.domElement);     // only a complete set-up reaches the page, so a retry never meets a second canvas
    three = { renderer, scene, camera, controls, stage: ui.stage };
    new ResizeObserver(resize).observe(ui.stage);
  } catch (error) {
    renderer.dispose();
    throw error;
  }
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
  unmark();
  if (three && shownRoot) three.scene.remove(shownRoot);
  shownRoot = null;
  shownScene = null;
  ghosts = null;
  render();
}

function zoom(factor) {
  if (!three || !shownRoot) return;
  moved = true;
  const { camera, controls } = three;
  const offset = camera.position.clone().sub(controls.target);
  const length = Math.min(Math.max(offset.length() * factor, fit.distance * 0.35), fit.distance * 3);
  camera.position.copy(controls.target).add(offset.setLength(length));
  controls.update();
  render();
}

// The whole model in view, from the side its front picture shows, at the start angle of the button.
function place() {
  const { camera, controls } = three;
  const { elevation } = current;
  const box = new THREE.Box3().setFromObject(shownRoot);
  if (box.isEmpty()) throw new Error('nothing to show');
  const centre = box.getCenter(new THREE.Vector3());
  const radius = Math.max(box.getBoundingSphere(new THREE.Sphere()).radius, 0.001);
  const distance = radius / Math.sin((FOV * Math.PI) / 360) * 1.05;
  fit = { centre, distance };
  moved = false;
  camera.near = distance / 100;
  camera.far = distance * 20;
  camera.position.set(
    centre.x + distance * Math.cos(elevation) * Math.sin(AZIMUTH),
    centre.y + distance * Math.sin(elevation),
    centre.z + distance * Math.cos(elevation) * Math.cos(AZIMUTH),
  );
  controls.target.copy(centre);
  controls.minDistance = distance * 0.35;
  controls.maxDistance = distance * 3;
  camera.updateProjectionMatrix();
  controls.update();
  render();
}

function load(url, onProgress) {
  let entry = cache.get(url);
  if (!entry) {
    entry = { listeners: new Set() };
    const loader = new GLTFLoader();
    loader.setMeshoptDecoder(MeshoptDecoder);
    entry.promise = new Promise((resolve, reject) => {
      loader.load(url, gltf => {
        gltf.scene.traverse(obj => {
          if (obj.isMesh) obj.frustumCulled = false;
          if (obj.isLine || obj.isLineSegments) {
            for (const m of Array.isArray(obj.material) ? obj.material : [obj.material]) { m.transparent = true; m.opacity = 0.55; }
          }
        });
        resolve(gltf.scene);
      }, event => { const f = event.lengthComputable ? event.loaded / event.total : 0.3; for (const listen of entry.listeners) listen(f); }, reject);
    });
    entry.promise.then(() => entry.listeners.clear(), () => { entry.listeners.clear(); cache.delete(url); });
    cache.set(url, entry);
  }
  if (onProgress) entry.listeners.add(onProgress);
  return entry.promise;
}

// ---- marks

function bwOf(scene) {
  const bw = scene && scene.userData && scene.userData.bw;
  return bw && Array.isArray(bw.batches) && Array.isArray(bw.inst) ? bw : null;
}

// The instanced meshes of each batch node of a loaded GLB ("batch-<n>"): one mesh per colour group of the part, all with the same instance order.
function batchMeshes(scene) {
  const byBatch = new Map();
  scene.traverse(obj => {
    if (!obj.isInstancedMesh) return;
    for (let up = obj; up && up !== scene; up = up.parent) {
      const hit = /^batch-(\d+)$/.exec(up.name || '');
      if (hit) { const n = Number(hit[1]); (byBatch.get(n) || byBatch.set(n, []).get(n)).push(obj); return; }
    }
  });
  return byBatch;
}

// Instance k of batch n is the line bw.batches[n].inst[k] of the .ldr; the number of lines must equal the number of marks, or no line is certain.
function mark(scene, marks) {
  const bw = bwOf(scene);
  if (!bw || bw.inst.length !== marks.length) return false;
  markMaterial = markMaterial || new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.6, metalness: 0 });
  const byBatch = batchMeshes(scene);
  let coloured = 0;
  for (const [n, meshes] of byBatch) {
    const lines = bw.batches[n] && bw.batches[n].inst;
    if (!Array.isArray(lines)) continue;
    for (const mesh of meshes) {
      if (mesh.count !== lines.length) continue;
      mesh.userData.plain = mesh.material;
      mesh.material = markMaterial;
      for (let k = 0; k < lines.length; k++) mesh.setColorAt(k, new THREE.Color(MARK_COLOURS[marks[lines[k]]] ?? MARK_COLOURS.F));
      mesh.instanceColor.needsUpdate = true;
      coloured++;
    }
  }
  return coloured > 0;
}

function unmark() {
  if (!shownScene) return;
  shownScene.traverse(obj => {
    if (obj.isInstancedMesh && obj.userData.plain) {
      obj.material = obj.userData.plain;
      obj.instanceColor = null;
      delete obj.userData.plain;
    }
  });
}

function edgesOf(geometry) {
  if (!edgeCache.has(geometry)) edgeCache.set(geometry, new THREE.EdgesGeometry(geometry, 40));
  return edgeCache.get(geometry);
}

// The left-out pieces: lines of the instructions model, drawn see-through where the instructions have them.
function makeGhosts(instScene, left) {
  const bw = bwOf(instScene);
  if (!bw || left.some(i => i >= bw.inst.length)) return null;
  ghostMaterials = ghostMaterials || {
    fill: new THREE.MeshStandardMaterial({ color: WRONG, transparent: true, opacity: 0.32, depthWrite: false, roughness: 0.6 }),
    edge: new THREE.LineBasicMaterial({ color: WRONG, transparent: true, opacity: 0.9 }),
  };
  const byBatch = batchMeshes(instScene);
  const where = new Map();
  for (const [n, batch] of bw.batches.entries()) if (batch && Array.isArray(batch.inst)) batch.inst.forEach((line, k) => where.set(line, { n, k }));
  instScene.updateWorldMatrix(true, true);
  const group = new THREE.Group();
  const matrix = new THREE.Matrix4();
  for (const line of left) {
    const spot = where.get(line);
    if (!spot) continue;
    for (const mesh of byBatch.get(spot.n) || []) {
      mesh.getMatrixAt(spot.k, matrix);
      matrix.premultiply(mesh.matrixWorld);       // the mesh's own place in the loaded scene (its ancestors' transforms) as well as the instance's
      for (const part of [new THREE.Mesh(mesh.geometry, ghostMaterials.fill), new THREE.LineSegments(edgesOf(mesh.geometry), ghostMaterials.edge)]) {
        part.matrixAutoUpdate = false;
        part.matrix.copy(matrix);
        part.frustumCulled = false;
        group.add(part);
      }
    }
  }
  return group;
}

// ---- what the button says

function setKey(on) { if (ui.key) ui.key.hidden = !on; }

function marksOf(b) { return b['3dMarks'] || null; }

function leftOf(b) {
  return (b['3dLeft'] || '').split(',').filter(Boolean).map(Number);
}

function fitOf(b) {
  try { const f = JSON.parse(b['3dFit']); return f && Array.isArray(f.shift) ? f : null; } catch (error) { return null; }
}

// Marks and see-through pieces on the model shown, by the switch. `instScene` is the loaded instructions model, or null.
function look(instScene) {
  unmark();
  if (ghosts) { shownRoot.remove(ghosts); ghosts = null; }
  const b = current.button.dataset;
  const marks = marksOf(b);
  const on = marks && !current.showInst && current.showMistakes;
  setKey(on);
  if (!on) return;
  if (!mark(shownScene, marks)) { setKey(false); return; }
  const left = leftOf(b);
  if (instScene && left.length) {
    ghosts = makeGhosts(instScene, left);
    if (ghosts) shownRoot.add(ghosts);
  }
}

function syncSwitches() {
  const wantInst = current.showInst && !!current.button.dataset['3dInst'];
  if (ui.mistakesInput) {
    ui.mistakesInput.checked = !wantInst && current.showMistakes;
    ui.mistakesInput.disabled = wantInst;
  }
}

// The marks switch changed: the same model. The camera fits again when see-through pieces came in and the visitor has not turned or zoomed since the
// last fit; else it stays. While the model still loads, the load starts again, now with or without the see-through pieces.
function relook() {
  if (!shownRoot) { if (!ui.loading.hidden) show(); return; }
  const b = current.button.dataset;
  const ticket = wanted;
  const needGhosts = current.showMistakes && b['3dInst'] && leftOf(b).length;
  (needGhosts ? load(b['3dInst']).catch(() => null) : Promise.resolve(null)).then(instScene => {
    if (ticket !== wanted || !shownRoot) return;
    look(instScene);
    if (ghosts && !moved) place(); else render();
  });
}

function show() {
  const b = current.button.dataset;
  const inst = current.showInst && b['3dInst'];
  ui.eyebrow.textContent = b['3dEyebrow'];
  ui.title.textContent = inst ? b['3dInstTitle'] : b['3dTitle'];
  ui.caption.textContent = inst ? b['3dInstCaption'] : b['3dCaption'];
  ui.files.textContent = b['3dFiles'] || '';
  const url = inst || b['3d'];
  const ticket = ++wanted;
  ui.error.hidden = true;
  ui.loading.hidden = false;
  ui.fill.style.width = '20%';
  setKey(false);
  syncSwitches();
  clear();
  try { startThree(); } catch (error) {   // no WebGL: the same message as a file that did not load
    ui.loading.hidden = true;
    ui.error.hidden = false;
    return;
  }
  const withGhosts = !inst && marksOf(b) && current.showMistakes && b['3dInst'] && leftOf(b).length;
  Promise.all([
    load(url, fraction => { if (ticket === wanted) ui.fill.style.width = `${Math.round(20 + 80 * fraction)}%`; }),
    withGhosts ? load(b['3dInst']).catch(() => null) : null,      // without the instructions model the run still shows, only the left-out pieces are missing
  ]).then(([scene, instScene]) => {
    if (ticket !== wanted) return;
    shownScene = scene;
    shownRoot = new THREE.Group();
    const f = inst ? null : fitOf(b);      // the instructions model faces as it is
    if (f) {
      const t = displayTransform(f);
      shownRoot.rotation.y = t.rotationY;
      shownRoot.position.set(...t.position);
    }
    shownRoot.add(scene);
    look(instScene);
    three.scene.add(shownRoot);
    ui.loading.hidden = true;
    resize();
    place();
  }).catch(() => {
    if (ticket !== wanted) return;
    clear();
    ui.loading.hidden = true;
    ui.error.hidden = false;
  });
}

export function open(button) {
  init();
  const only = button.hasAttribute('data-3d-only');
  const start = startOf(button.dataset);
  current = { button, showInst: only, showMistakes: start.mistakes, elevation: start.elevation };
  ui.switchLabel.hidden = !button.dataset['3dInst'] && !only;
  ui.switchInput.checked = only;
  ui.switchInput.disabled = only;
  if (ui.mistakesLabel) ui.mistakesLabel.hidden = !marksOf(button.dataset);
  if (!dialog.open) dialog.showModal();
  show();
}
