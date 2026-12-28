// One part's shape in 3D (#1969): the drawing without any page logic, so that small pictures of parts can use it too.
// The node test cuts the import lines out, so each import stays on one line.
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { MeshoptDecoder } from 'three/addons/libs/meshopt_decoder.module.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import { fitCameraToBox } from './bw-model3d-fit.js';

const GREY = 'A0A5A9';
const VIEW = { fov: 30, azimuth: -0.75, elevation: 0.6, margin: 0.1 };

export function setUp(renderer) {
  renderer.setClearColor(0xffffff, 0);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.NoToneMapping;
}

// Six hex digits for the edge lines: darker than the colour, and lighter for a very dark one, so that the edges stay visible.
export function edgeColour(rgb) {
  const channels = [0, 2, 4].map(i => parseInt((rgb || GREY).slice(i, i + 2), 16));
  const dark = (0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]) / 255 < 0.18;
  const tone = c => Math.round(dark ? c + (255 - c) * 0.35 : c * 0.45);
  return channels.map(c => tone(c).toString(16).padStart(2, '0')).join('').toUpperCase();
}

const fetchFault = () => Object.assign(new Error('The shape file did not arrive'), { name: 'ShapeFetchError' });

export async function loadShape(url, { signal } = {}) {
  let data;
  try {
    const response = await fetch(url, { signal });
    if (!response.ok) throw fetchFault();
    data = await response.arrayBuffer();
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw fetchFault();
  }
  const loader = new GLTFLoader();
  loader.setMeshoptDecoder(MeshoptDecoder);
  const root = (await loader.parseAsync(data, '')).scene;
  const clones = new Map();
  const own = material => {
    if (!clones.has(material)) clones.set(material, material.clone());
    return clones.get(material);
  };
  root.traverse(node => {
    if (node.material) node.material = Array.isArray(node.material) ? node.material.map(own) : own(node.material);
  });
  const materials = [...clones.values()];
  const edges = materials.filter(m => m.name.endsWith(' - Edge'));
  const neutral = materials.filter(m => String(m.userData.code) === '16' && !edges.includes(m));
  root.bwPart = { materials, neutral, edges, environment: null };
  return root;
}

export function paint(shape, { rgb, transparent }) {
  for (const material of shape.bwPart.neutral) {
    material.color.setHex(parseInt(rgb || GREY, 16), THREE.SRGBColorSpace);
    material.transparent = Boolean(transparent);
    material.opacity = transparent ? 0.55 : 1;
    material.depthWrite = !transparent;
    material.needsUpdate = true;
  }
  const edge = parseInt(edgeColour(rgb), 16);
  for (const material of shape.bwPart.edges) material.color.setHex(edge, THREE.SRGBColorSpace);
}

export function buildScene(renderer, shape) {
  const scene = new THREE.Scene();
  const pmrem = new THREE.PMREMGenerator(renderer);
  const room = new RoomEnvironment();
  const target = pmrem.fromScene(room, 0.04);
  room.dispose();
  pmrem.dispose();
  shape.bwPart.environment = target;
  scene.environment = target.texture;
  scene.environmentIntensity = 0.4;
  for (const material of shape.bwPart.edges) material.opacity = 1;
  const sphere = new THREE.Box3().setFromObject(shape).getBoundingSphere(new THREE.Sphere());
  const { center, radius } = sphere;
  const light = new THREE.DirectionalLight(0xffffff, 1.2);
  light.position.set(center.x + radius * 0.5, center.y + radius * 2.4, center.z + radius * 0.7);
  light.target.position.copy(center);
  scene.add(shape, light, light.target);
  return scene;
}

export function frame(shape, aspect) {
  const box = new THREE.Box3().setFromObject(shape);
  return fitCameraToBox({ min: box.min.toArray(), max: box.max.toArray() }, aspect, VIEW);
}

export function dispose(shape) {
  shape.traverse(node => node.geometry?.dispose());
  for (const material of shape.bwPart.materials) {
    for (const value of Object.values(material)) if (value?.isTexture) value.dispose();
    material.dispose();
  }
  shape.bwPart.environment?.dispose();
}
