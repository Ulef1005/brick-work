import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { MeshoptDecoder } from 'three/addons/libs/meshopt_decoder.module.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { FILM_DURATION_MS, MISSING_COLOURS, normaliseMissingChoice, readMissingChoice, writeMissingChoice, stepLimit, splitShown, stepAt, progressFraction, chooseFilmLook, resolveLook, pieceRole, isLooseGhost, missingPieceLook, standInLook, damagedPieceLook, previewStandInData, effectiveStandIn } from './bw-model3d-steps.js';
import { sectionTints, parseSections, tintPlan } from './bw-model3d-sections.js';
import { APART_LABEL_T, apartOffsets, placeLabels } from './bw-model3d-apart.js';
import { outlineWidths, outlinePiece } from './bw-model3d-outline.js';
import { BAND_PADDING, SHARE_CARD_WIDTH, shareCardFormats, shareCardFileName, shareCardLines, shareCardNotMatchedLines, shareCardMoreText, shareCardLayout } from './bw-model3d-share.js';
import { canShareFile, shareOrDownload, describeShareFailure } from './bw-model3d-save.js';
import { stillPlan, postStill, createStillScheduler, STILL_IDLE_FALLBACK_MS } from './bw-model3d-still.js';
import { clampIndex, stripStates, holdSets, stepFromKey, holdRole, highlightPositions } from './bw-model3d-stepper.js';
import { FULL_VIEW_MARGIN, fitCameraToBox, zoomedPosition, stillCamera } from './bw-model3d-fit.js';

export const DEFAULT_CAMERA = { fov: 30, azimuth: 0.75, elevation: 0.42 };
// No Front or Side: model files do not agree on which way they face (#1101).
const FULL_VIEW_DIRECTIONS = {
  top: { azimuth: 0, elevation: Math.PI / 2 - 0.02 },
  angled: { azimuth: DEFAULT_CAMERA.azimuth, elevation: DEFAULT_CAMERA.elevation },
};
export const viewer = { stage: null, canvas: null, renderer: null, scene: null, camera: null, target: null, batches: [], instMap: new Map() };
let activeCapture = null;
let stepHold = null;          // the steps tab's hold ({ built, focus }) or null; kept until a viewer is shown
let setViewerStepHold = null; // the running viewer's setStepHold, set in start()

const TURN_SPEED = (Math.PI * 2) / 30;
const FULL_SPIN_SPEED = 0.6;
const GHOST_COLOUR = 0xe4e5e7;

// Pale and opaque: with Missing on, a piece behind a ghost stays hidden (build notes, stage D).
function makeGhostMaterial(mat) {
  if (mat.isLineBasicMaterial) return mat;
  return new THREE.MeshStandardMaterial({ color: GHOST_COLOUR, roughness: 0.75, metalness: 0, side: mat.side,
    polygonOffset: mat.polygonOffset, polygonOffsetFactor: mat.polygonOffsetFactor, polygonOffsetUnits: mat.polygonOffsetUnits });
}

function makeSeeThroughMaterial(mat) {
  if (mat.isLineBasicMaterial) return mat;
  return new THREE.MeshStandardMaterial({ color: GHOST_COLOUR, roughness: 0.75, metalness: 0, transparent: true, opacity: 0.08, depthWrite: false, side: mat.side,
    polygonOffset: mat.polygonOffset, polygonOffsetFactor: mat.polygonOffsetFactor, polygonOffsetUnits: mat.polygonOffsetUnits });
}

function makeFocusMaterial(mat) {
  const f = mat.clone();
  f.transparent = true;       // sorts it after the ghosts (renderOrder), so nothing is drawn over it
  f.needsUpdate = true;
  return f;
}

function makeMarkedMaterial(hex) {
  return new THREE.MeshStandardMaterial({ color: hex, roughness: 0.75, metalness: 0, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 });
}

// 12 LDraw units dot period in object space.
function makeDamagedMaterial() {
  const mat = new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.75, metalness: 0, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 });
  mat.customProgramCacheKey = () => 'bw-damaged-dots';
  mat.onBeforeCompile = shader => {
    shader.vertexShader = shader.vertexShader
      .replace('#include <common>', '#include <common>\nvarying vec3 vBwDamagedPos;')
      .replace('#include <begin_vertex>', '#include <begin_vertex>\nvBwDamagedPos = position;');
    shader.fragmentShader = shader.fragmentShader
      .replace('#include <common>', '#include <common>\nvarying vec3 vBwDamagedPos;')
      .replace(
        '#include <color_fragment>',
        '#include <color_fragment>\nvec3 q = fract(vBwDamagedPos / 12.0) - 0.5;\nfloat ink = 1.0 - step(0.2, length(q));\ndiffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.1), ink);',
      );
  };
  return mat;
}

// A section with missing parts: pale with ink stripes in screen space, as the section list's swatch (#1725).
function makeStripedMaterial() {
  const mat = new THREE.MeshStandardMaterial({ color: 0xE4E6E2, roughness: 0.7, metalness: 0, side: THREE.DoubleSide });
  const pitch = { value: 10 };
  mat.onBeforeRender = renderer => { pitch.value = 10 * renderer.getPixelRatio(); };   // a still is captured at its own pixel ratio
  mat.customProgramCacheKey = () => 'bw-section-stripes';
  mat.onBeforeCompile = shader => {
    shader.uniforms.bwPitch = pitch;
    shader.fragmentShader = 'uniform float bwPitch;\n' + shader.fragmentShader.replace(
      '#include <color_fragment>',
      '#include <color_fragment>\nif (mod(gl_FragCoord.x + gl_FragCoord.y, bwPitch) < bwPitch * 0.3) diffuseColor.rgb = vec3(0.01);',
    );
  };
  return mat;
}

function safeLocalStorage() {
  try {
    return window.localStorage;
  } catch (_) {
    return null;
  }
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

function parseShownPositions(raw) {
  if (raw == null || raw === '') return null;
  try {
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? new Set(parsed.filter(Number.isFinite)) : null;
  } catch (_) {
    return null;
  }
}

function computeShownBox(batchRecords, shownSet) {
  const shownBox = new THREE.Box3();
  const instBox = new THREE.Box3();
  const worldMat = new THREE.Matrix4();
  for (const rec of batchRecords) {
    if (rec.kind === 'instanced') {
      if (!rec.mesh.geometry.boundingBox) rec.mesh.geometry.computeBoundingBox();
      const geomBox = rec.mesh.geometry.boundingBox;
      if (!geomBox || geomBox.isEmpty()) continue;
      for (let i = 0; i < rec.inst.length && i < rec.matrices.length; i++) {
        if (!shownSet.has(rec.inst[i])) continue;
        worldMat.multiplyMatrices(rec.mesh.matrixWorld, rec.matrices[i]);
        instBox.copy(geomBox).applyMatrix4(worldMat);
        shownBox.union(instBox);
      }
    } else if (rec.inst[0] !== undefined && shownSet.has(rec.inst[0])) {
      instBox.setFromObject(rec.mesh);
      shownBox.union(instBox);
    }
  }
  return shownBox;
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

function loadLogo(url) {
  if (!url) return Promise.resolve(null);
  return new Promise(resolve => {
    const img = new Image();
    img.crossOrigin = 'anonymous';
    let settled = false;
    const done = ok => {
      if (settled) return;
      settled = true;
      resolve(ok ? img : null);
    };
    img.onload = () => {
      if (typeof img.decode === 'function') img.decode().then(() => done(true), () => done(true));
      else done(true);
    };
    img.onerror = () => done(false);
    setTimeout(() => done(false), 5000);
    img.src = url;
  });
}

function wrapText(ctx, text, font, maxWidth) {
  if (!text) return [];
  ctx.font = font;
  const words = text.split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  const lines = [];
  let line = '';
  const pushBrokenWord = word => {
    let chunk = '';
    for (const ch of word) {
      const next = chunk + ch;
      if (chunk && ctx.measureText(next).width > maxWidth) {
        lines.push(chunk);
        chunk = ch;
      } else {
        chunk = next;
      }
    }
    return chunk;
  };
  for (const word of words) {
    const candidate = line ? `${line} ${word}` : word;
    if (ctx.measureText(candidate).width <= maxWidth) {
      line = candidate;
    } else {
      if (line) {
        lines.push(line);
        line = '';
      }
      line = ctx.measureText(word).width <= maxWidth ? word : pushBrokenWord(word);
    }
  }
  if (line) lines.push(line);
  return lines;
}

function measureEndCardStrip(ctx, width, card, logoImg) {
  const scale = width / 1440;
  const padX = Math.round(18 * scale);
  const padY = Math.round(14 * scale);
  const gapX = Math.round(20 * scale);
  const gapY = Math.round(8 * scale);
  const countGap = Math.round(4 * scale);
  const sansFont = 'system-ui, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif';
  const monoFont = 'ui-monospace, "SFMono-Regular", Menlo, Monaco, Consolas, monospace';
  const nameSize = 20 * scale, nameLineH = 25 * scale;
  const countSize = 14 * scale, countLineH = 19 * scale;
  const creditSize = 12.5 * scale, creditLineH = 18 * scale;
  const nameFont = `600 ${nameSize}px ${sansFont}`;
  const countFont = `${countSize}px ${monoFont}`;
  const creditFont = `${creditSize}px ${sansFont}`;
  const innerW = Math.max(1, width - padX * 2);
  const logoAspect = (logoImg && logoImg.naturalWidth > 0 && logoImg.naturalHeight > 0)
    ? (logoImg.naturalWidth / logoImg.naturalHeight) : (137 / 34);
  const maxLogoW = Math.min(137 * scale, innerW * 0.28);
  const initialLogoH = Math.min(34 * scale, maxLogoW / logoAspect);
  const headTextW = logoImg ? Math.max(1, innerW - initialLogoH * logoAspect - gapX) : innerW;
  const nameLines = wrapText(ctx, card.name ? String(card.name).trim() : '', nameFont, headTextW);
  // `countExtra` starts its own line under `count` (the share card's part counts, #1619).
  const countLines = [card.count, card.countExtra].flatMap(text => wrapText(ctx, text ? String(text).trim() : '', countFont, headTextW));
  const creditLines = wrapText(ctx, card.credit ? String(card.credit).trim() : '', creditFont, innerW);
  const headTextH = (nameLines.length * nameLineH)
    + (nameLines.length && countLines.length ? countGap : 0)
    + (countLines.length * countLineH);
  const creditH = creditLines.length * creditLineH;
  const textBlockH = headTextH + (headTextH && creditH ? gapY : 0) + creditH;
  const logoH = logoImg ? Math.max(1, Math.min(initialLogoH, Math.max(textBlockH / 3, 18 * scale))) : 0;
  const logoW = logoH * logoAspect;
  const headH = Math.max(headTextH, logoH);
  const contentH = headH + (headH && creditH ? gapY : 0) + creditH;
  return {
    padX, padY, gapY, countGap, nameFont, countFont, creditFont,
    nameLineH, countLineH, creditLineH, nameLines, countLines, creditLines,
    headTextH, headH, creditH, logoW, logoH, height: Math.max(1, Math.round(padY * 2 + contentH)),
  };
}

function drawEndCardStrip(ctx, width, height, layout, logoImg) {
  const top = height - layout.height;
  ctx.save();
  ctx.fillStyle = '#1A1E1E';
  ctx.fillRect(0, top, width, layout.height);
  ctx.textBaseline = 'top';
  ctx.textAlign = 'left';
  let y = top + layout.padY;
  let headY = y + (layout.headH - layout.headTextH) / 2;
  ctx.fillStyle = '#E3E6E2';
  ctx.font = layout.nameFont;
  for (const line of layout.nameLines) { ctx.fillText(line, layout.padX, headY); headY += layout.nameLineH; }
  if (layout.nameLines.length && layout.countLines.length) headY += layout.countGap;
  ctx.font = layout.countFont;
  for (const line of layout.countLines) { ctx.fillText(line, layout.padX, headY); headY += layout.countLineH; }
  if (logoImg && layout.logoW > 0 && layout.logoH > 0) {
    ctx.drawImage(logoImg, width - layout.padX - layout.logoW, y + (layout.headH - layout.logoH) / 2, layout.logoW, layout.logoH);
  }
  y += layout.headH + (layout.headH && layout.creditH ? layout.gapY : 0);
  ctx.fillStyle = '#BAC1BD';
  ctx.font = layout.creditFont;
  for (const line of layout.creditLines) { ctx.fillText(line, layout.padX, y); y += layout.creditLineH; }
  ctx.restore();
}

function readEndCardData(section) {
  const nameEl = section.querySelector('.bm-endcard-name');
  const countEl = section.querySelector('.bm-endcard-count');
  const creditEl = section.querySelector('.bm-endcard-credit');
  const logoEl = section.querySelector('.bm-endcard-logo');
  return {
    name: nameEl ? nameEl.textContent.trim() : '',
    count: countEl ? countEl.textContent.trim() : null,
    credit: creditEl ? creditEl.textContent.trim() : '',
    logoUrl: logoEl?.getAttribute('src') ? logoEl.src : null,
  };
}

export async function capturePicture({ width, height, look = 'whole', card = null, standIns = true } = {}) {
  if (!Number.isFinite(width) || width <= 0 || !Number.isFinite(height) || height <= 0) {
    throw new Error('Invalid capture dimensions');
  }
  if (look !== 'whole' && look !== 'copy' && look !== 'missing') {
    throw new Error(`Invalid capture look: ${look}`);
  }
  if (!activeCapture || !viewer.renderer || !viewer.scene || !viewer.camera) {
    throw new Error('Model viewer is not ready');
  }
  if (look === 'missing' && activeCapture.stateSettled) {
    let timer = null;
    let timedOut = false;
    const deadline = new Promise(resolve => {
      timer = setTimeout(() => { timedOut = true; resolve(); }, SHARE_FETCH_TIMEOUT_MS);
    });
    try {
      let last = null;
      while (!timedOut && activeCapture?.stateSettled) {
        const current = activeCapture.stateSettled();
        if (current === last) break;
        last = current;
        await Promise.race([Promise.resolve(current).catch(() => {}), deadline]);
      }
    } finally {
      clearTimeout(timer);
    }
  }
  const logoImg = card?.logoUrl ? await loadLogo(card.logoUrl) : null;
  if (!activeCapture || !viewer.renderer || !viewer.scene || !viewer.camera) {
    throw new Error('Model viewer was disposed');
  }
  const out = activeCapture.renderStill(Math.round(width), Math.round(height), look, card, logoImg, standIns);
  return new Promise((resolve, reject) => {
    out.toBlob(blob => {
      if (blob) resolve(blob);
      else reject(new Error('Failed to encode PNG'));
    }, 'image/png');
  });
}

const SHARE_FAIL_RESET_MS = 4000;
// the share card must answer within this time, or the button is released
const SHARE_FETCH_TIMEOUT_MS = 20000;
const SHARE_MIN_OVERFLOW_ROWS = 2;
const SHARE_SANS_FONT = 'system-ui, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif';
const SHARE_NAME_SIZE = 18;
const SHARE_TEXT_SIZE = 15;
const SHARE_TEXT_GAP = 4;
const SHARE_PIC_TEXT_GAP = 12;
const SHARE_PLACEHOLDER_SIZE = 11;
const SHARE_MORE_SIZE = 16;

let sharing = false;
let shareDialog = null;
let shareDialogUrls = [];

function showTemporaryError(btn, text = 'Saving failed') {
  let label = btn.querySelector('[data-bm-label]');
  if (!label) {
    label = document.createElement('span');
    label.setAttribute('data-bm-label', '');
    let origText = '';
    for (const node of Array.from(btn.childNodes)) {
      if (node.nodeType === 3) {
        origText += node.nodeValue ?? '';
        btn.removeChild(node);
      }
    }
    label.textContent = origText.trim();
    btn.appendChild(label);
  }
  if (btn.dataset.bmOrigLabel === undefined) {
    btn.dataset.bmOrigLabel = label.textContent;
  }
  const orig = btn.dataset.bmOrigLabel;
  label.textContent = text;
  clearTimeout(Number(btn.dataset.bmFailTimer || 0));
  btn.dataset.bmFailTimer = String(setTimeout(() => {
    label.textContent = orig;
    delete btn.dataset.bmOrigLabel;
    delete btn.dataset.bmFailTimer;
  }, SHARE_FAIL_RESET_MS));
}

function truncateText(ctx, text, font, maxWidth) {
  if (!text) return '';
  ctx.font = font;
  const str = String(text);
  if (ctx.measureText(str).width <= maxWidth) return str;
  const ellipsis = '\u2026';
  let end = str.length;
  while (end > 0 && ctx.measureText(`${str.slice(0, end)}${ellipsis}`).width > maxWidth) {
    end--;
  }
  return end > 0 ? `${str.slice(0, end)}${ellipsis}` : '';
}

function drawContainedImage(ctx, img, x, y, w, h) {
  if (!img || img.naturalWidth <= 0 || img.naturalHeight <= 0) return false;
  const scale = Math.min(w / img.naturalWidth, h / img.naturalHeight);
  const drawW = img.naturalWidth * scale;
  const drawH = img.naturalHeight * scale;
  ctx.drawImage(img, x + (w - drawW) / 2, y + (h - drawH) / 2, drawW, drawH);
  return true;
}

function loadBlobImage(blob) {
  const objUrl = URL.createObjectURL(blob);
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(objUrl);
      resolve(img);
    };
    img.onerror = () => {
      URL.revokeObjectURL(objUrl);
      reject(new Error('Failed to decode model image'));
    };
    img.src = objUrl;
  });
}

function formatShareCredit(credit) {
  if (!credit) return '';
  const parts = [credit.author, credit.licence, credit.source].filter(Boolean);
  return parts.length ? `Model: ${parts.join(' . ')}` : '';
}

async function drawShareCardBlob(format, data, setImage, dataLogo) {
  const canvas = document.createElement('canvas');
  canvas.width = format.width;
  canvas.height = format.height;
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('2D canvas context unavailable');

  ctx.fillStyle = '#ffffff';
  ctx.fillRect(0, 0, format.width, format.height);

  const logoEl = document.querySelector('.bm-endcard-logo');
  const logoUrl = dataLogo || (logoEl?.getAttribute('src') ? logoEl.src : null);
  const card = {
    name: data.title || '',
    count: [data.number, data.line].filter(Boolean).join(' . '),
    countExtra: data.not_matched ? data.count_line : '',
    credit: formatShareCredit(data.credit),
    logoUrl,
  };
  const logoImg = await loadLogo(logoUrl);
  const stripLayout = measureEndCardStrip(ctx, format.width, card, logoImg);
  const lines = [...shareCardLines(data.lines), ...shareCardNotMatchedLines(data.not_matched_lines)];
  const layout = shareCardLayout(format.width, format.height, lines.length, stripLayout.height);

  let pictured = false;
  let captureErr = null;
  if (activeCapture) {
    try {
      const modelBlob = await capturePicture({ width: layout.model.w, height: layout.model.h, look: 'missing', card: null });
      const modelImg = await loadBlobImage(modelBlob);
      ctx.drawImage(modelImg, layout.model.x, layout.model.y, layout.model.w, layout.model.h);
      pictured = true;
    } catch (err) {
      console.warn('bw-model3d: picture', err);
      captureErr = err;
    }
  }
  if (!pictured && setImage) {
    const setImg = await loadLogo(setImage);
    pictured = drawContainedImage(ctx, setImg, layout.model.x, layout.model.y, layout.model.w, layout.model.h);
  }
  if (!pictured) {
    // no live picture and no set picture: name the step instead of sharing an empty card
    const failure = new Error('Picture capture failed');
    failure.shareStep = 'picture';
    throw failure;
  }

  // Draw all lines when everything fits and data.more is 0; otherwise reserve slot rowsFit - 1 for the overflow count (or skip lines if fewer than 2 slots fit).
  const fitsAll = lines.length <= layout.rowsFit && !(data.more > 0);
  const drawn = fitsAll
    ? lines.length
    : (layout.rowsFit < SHARE_MIN_OVERFLOW_ROWS ? 0 : Math.min(lines.length, layout.rowsFit - 1));
  const hidden = (data.more || 0) + (lines.length - drawn);
  const visibleLines = lines.slice(0, drawn);

  const lineImgs = await Promise.all(visibleLines.map(line => loadLogo(line.pictureUrl)));

  const scale = format.width / SHARE_CARD_WIDTH;
  const nameSize = SHARE_NAME_SIZE * scale;
  const textSize = SHARE_TEXT_SIZE * scale;
  const textGap = SHARE_TEXT_GAP * scale;
  const picTextGap = SHARE_PIC_TEXT_GAP * scale;
  const nameFont = `600 ${nameSize}px ${SHARE_SANS_FONT}`;
  const textFont = `${textSize}px ${SHARE_SANS_FONT}`;
  const placeholderFont = `600 ${SHARE_PLACEHOLDER_SIZE * scale}px ${SHARE_SANS_FONT}`;
  const moreFont = `500 ${SHARE_MORE_SIZE * scale}px ${SHARE_SANS_FONT}`;
  const picSize = layout.row.pictureSize;
  const textBlockH = nameSize + textGap + textSize;

  for (let i = 0; i < visibleLines.length; i++) {
    const line = visibleLines[i];
    const col = layout.columns[i % layout.columns.length];
    const r = Math.floor(i / layout.columns.length);
    const rowY = layout.band.y + BAND_PADDING + r * layout.row.h;
    const picX = col.x;
    const picY = rowY + Math.round((layout.row.h - picSize) / 2);
    if (!drawContainedImage(ctx, lineImgs[i], picX, picY, picSize, picSize)) {
      ctx.fillStyle = '#D9DDDA';
      ctx.fillRect(picX, picY, picSize, picSize);
      ctx.fillStyle = '#5A625E';
      ctx.font = placeholderFont;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText('Part', picX + picSize / 2, picY + picSize / 2);
    }
    const textX = picX + picSize + picTextGap;
    const textMaxW = Math.max(1, col.x + col.w - textX);
    const textY = rowY + Math.round((layout.row.h - textBlockH) / 2);
    ctx.textAlign = 'left';
    ctx.textBaseline = 'top';
    ctx.fillStyle = '#1A1E1E';
    ctx.font = nameFont;
    ctx.fillText(truncateText(ctx, line.name, nameFont, textMaxW), textX, textY);
    if (line.text) {
      ctx.fillStyle = '#5A625E';
      ctx.font = textFont;
      ctx.fillText(truncateText(ctx, line.text, textFont, textMaxW), textX, textY + nameSize + textGap);
    }
  }

  const moreText = shareCardMoreText(hidden);
  if (moreText) {
    const fullRow = layout.rowsFit < SHARE_MIN_OVERFLOW_ROWS;
    const slotIdx = Math.max(0, layout.rowsFit - 1);
    const slotCol = fullRow ? null : layout.columns[slotIdx % layout.columns.length];
    const slotR = fullRow ? 0 : Math.floor(slotIdx / layout.columns.length);
    const slotX = slotCol ? slotCol.x : BAND_PADDING;
    const slotW = slotCol ? slotCol.w : Math.max(1, layout.band.w - BAND_PADDING * 2);
    const slotY = layout.band.y + BAND_PADDING + slotR * layout.row.h;
    ctx.fillStyle = '#5A625E';
    ctx.font = moreFont;
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.fillText(truncateText(ctx, moreText, moreFont, slotW), slotX, slotY + layout.row.h / 2);
  }

  drawEndCardStrip(ctx, format.width, format.height, stripLayout, logoImg);

  return new Promise((resolve, reject) => {
    canvas.toBlob(blob => {
      if (blob) resolve(blob);
      else reject(new Error('Failed to encode PNG'));
    }, 'image/png');
  });
}

function clearShareDialogPictures(picturesEl) {
  for (const url of shareDialogUrls) URL.revokeObjectURL(url);
  shareDialogUrls = [];
  picturesEl.replaceChildren();
}

function ensureShareDialog() {
  if (shareDialog) return shareDialog;
  const dialog = document.createElement('dialog');
  dialog.className = 'bm-share-dialog';
  dialog.setAttribute('aria-labelledby', 'bm-share-dialog-title');

  const title = document.createElement('h2');
  title.id = 'bm-share-dialog-title';
  title.className = 'bm-share-dialog-title';
  title.textContent = 'Share picture';

  const closeBtn = document.createElement('button');
  closeBtn.type = 'button';
  closeBtn.className = 'bm-share-dialog-close';
  closeBtn.textContent = 'Close';
  closeBtn.setAttribute('aria-label', 'Close');
  closeBtn.addEventListener('click', () => {
    if (typeof dialog.close === 'function') dialog.close();
    else {
      dialog.open = false;
      dialog.dispatchEvent(new Event('close'));
    }
  });

  const pictures = document.createElement('div');
  pictures.className = 'bm-share-dialog-pictures';

  const note = document.createElement('p');
  note.className = 'bm-share-dialog-note';
  note.textContent = 'The picture shows the set and what is missing. No copy name, storage place, price or note is on it.';

  dialog.append(title, closeBtn, pictures, note);
  dialog.addEventListener('close', () => clearShareDialogPictures(pictures));
  document.body.appendChild(dialog);
  shareDialog = dialog;
  return dialog;
}

function openShareDialog(data, cards) {
  const dialog = ensureShareDialog();
  const pictures = dialog.querySelector('.bm-share-dialog-pictures');
  clearShareDialogPictures(pictures);

  let built = false;
  try {
    for (const { format, blob } of cards) {
      const objUrl = URL.createObjectURL(blob);
      shareDialogUrls.push(objUrl);

      const figure = document.createElement('figure');
      figure.className = 'bm-share-dialog-figure';

      const img = document.createElement('img');
      img.src = objUrl;
      img.alt = `Share picture, ${format.key}`;

      const fileName = shareCardFileName(data.number, format.key);
      const file = new File([blob], fileName, { type: 'image/png' });
      const canShare = canShareFile(navigator, file);

      const actionBtn = document.createElement('button');
      actionBtn.type = 'button';
      actionBtn.className = 'bm-share-dialog-button';
      actionBtn.textContent = canShare ? format.shareLabel : format.saveLabel;
      actionBtn.addEventListener('click', async () => {
        try {
          await shareOrDownload({ blob, filename: fileName, nav: navigator, doc: document, urlApi: URL });
        } catch (err) {
          console.warn('bw-model3d:', 'window', err);
          showTemporaryError(actionBtn, describeShareFailure('window', err));
        }
      });

      figure.append(img, actionBtn);
      pictures.appendChild(figure);
    }
    built = true;
  } finally {
    if (!built) clearShareDialogPictures(pictures);
  }

  if (typeof dialog.showModal === 'function') {
    if (!dialog.open) dialog.showModal();
  } else {
    dialog.open = true;
    const onEscape = e => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      dialog.open = false;
      dialog.dispatchEvent(new Event('close'));
    };
    document.addEventListener('keydown', onEscape);
    dialog.addEventListener('close', () => document.removeEventListener('keydown', onEscape), { once: true });
  }
}

async function onShareClick(btn) {
  if (sharing) return;
  sharing = true;
  btn.disabled = true;
  let timer = null;
  let step = 'card';
  try {
    const url = btn.dataset.shareCard;
    if (!url) throw new Error('Missing share card URL');
    const controller = new AbortController();
    timer = setTimeout(() => controller.abort(), SHARE_FETCH_TIMEOUT_MS);
    const res = await fetch(url, { cache: 'no-store', credentials: 'same-origin', signal: controller.signal });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const payload = await res.json();
    const data = payload?.data;
    if (!data) throw new Error('Invalid share card payload');
    const cards = [];
    step = 'image';
    activeCapture?.retryFailedState();   // once per click, not once per card
    for (const format of shareCardFormats()) {
      const blob = await drawShareCardBlob(format, data, btn.dataset.setImage || null, btn.dataset.logoUrl || null);
      cards.push({ format, blob });
    }
    step = 'window';
    openShareDialog(data, cards);
  } catch (err) {
    const failedStep = err?.shareStep || step;
    console.warn('bw-model3d:', failedStep, err);
    showTemporaryError(btn, describeShareFailure(failedStep, err));
  } finally {
    clearTimeout(timer);
    sharing = false;
    btn.disabled = false;
  }
}

function start(stage) {
  const url = stage.dataset.modelUrl;
  if (!url || document.querySelector('canvas[data-bw-model3d]')) return;
  const fullView = stage.dataset.bmView === 'full';
  const gapSet = fullView ? parseShownPositions(stage.dataset.bmGaps) : null;
  const damagedSet = gapSet ? (parseShownPositions(stage.dataset.bmDamaged) || new Set()) : new Set();
  const gapOrDamaged = gapSet ? new Set([...gapSet, ...damagedSet]) : null;
  const shownSet = fullView ? parseShownPositions(stage.dataset.bmShown) : null;   // a sub-model alone, on every tab
  let stateUrl = stage.dataset.stateUrl || '';
  const rootEl = document.getElementById('bw-collection');
  const controlsEl = document.querySelector('[data-bm-controls]');
  const playBtn = document.querySelector('[data-bm-play]');
  const missingSwitch = document.querySelector('[data-bm-missing-switch]');
  const sectionsSwitch = document.querySelector('[data-bm-sections-switch]');
  const sectionsData = fullView ? parseSections(stage.dataset.sections) : null;
  let sectionsOn = false;
  const apartRange = fullView ? document.querySelector('[data-bm-apart]') : null;
  let apartT = 0;
  let apartMoved = false;
  let apartGroups = [];
  let apartLabels = new Map();
  if (apartRange) apartRange.value = '0';
  const choiceNote = document.querySelector('[data-bm-choice-note]');
  const buildSwitch = fullView ? null : document.querySelector('[data-bm-build-switch]');
  const buildNote = document.querySelector('[data-bm-build-note]');
  const stageLabel = stage.querySelector('[data-bm-stage-label]');
  const endCardEl = document.querySelector('[data-bm-endcard]');
  const playAgainBtn = document.querySelector('[data-bm-play-again]');
  const resetBtn = fullView ? document.querySelector('[data-bm-reset]') : null;
  const fullscreenBtn = fullView ? document.querySelector('[data-bm-fullscreen]') : null;
  const fullscreenEl = stage.closest('[data-bm-full-view]') || stage;   // with its buttons, so full screen has an exit
  const fullViewEl = fullView ? stage.closest('[data-bm-full-view]') : null;
  const fullControlsEl = fullView ? (fullViewEl?.querySelector('[data-bm-controls]') || controlsEl) : null;
  const zoomInBtn = fullViewEl?.querySelector('[data-bm-zoom="in"]') || null;
  const zoomOutBtn = fullViewEl?.querySelector('[data-bm-zoom="out"]') || null;
  const spinBtn = fullViewEl?.querySelector('[data-bm-spin]') || null;
  const panBtn = fullViewEl?.querySelector('[data-bm-pan]') || null;
  const seeThroughBtn = fullViewEl?.querySelector('[data-bm-see-through]') || null;
  const keysBtn = fullViewEl?.querySelector('[data-bm-keys]') || null;
  const keysListEl = fullViewEl?.querySelector('[data-bm-keys-list]') || null;
  const cameraBtns = fullViewEl ? Array.from(fullViewEl.querySelectorAll('[data-bm-camera]')) : [];
  const partUrlBase = fullViewEl?.dataset.bmPartUrl || '';
  const partPanelEl = fullViewEl?.querySelector('[data-bm-part-panel]') || null;
  const partBodyEl = partPanelEl?.querySelector('[data-bm-part-body]') || null;
  const partCloseBtn = partPanelEl?.querySelector('[data-bm-part-close]') || null;
  const setId = fullViewEl?.dataset.bmSetId || stage.dataset.bmSetId || '';
  const colourChoiceEl = document.querySelector('[data-bm-colour-choice]');   // the full view's Missing panel sits beside .bm-full-view and the set page's line sits in the model group
  const colourToggleBtn = colourChoiceEl?.querySelector('[data-bm-colour-toggle]') || null;
  const colourOptionsEl = colourChoiceEl?.querySelector('[data-bm-colour-options]') || null;
  const colourOptionBtns = colourChoiceEl ? Array.from(colourChoiceEl.querySelectorAll('[data-bm-colour-option]')) : [];
  const restRadios = colourChoiceEl ? Array.from(colourChoiceEl.querySelectorAll('[data-bm-rest]')) : [];
  const canFullscreen = Boolean(fullView && fullscreenEl.requestFullscreen && (document.fullscreenEnabled ?? true));
  const saveButtons = Array.from(document.querySelectorAll('[data-bm-save]'));
  const motionQuery = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
  let disposed = false, shown = false, rafId = 0, pauseTimer = 0, lastTs = 0, needsDraw = false;
  let holdBuilt = null, holdFocus = null;   // Sets of positions while a steps hold is set, else null
  let holdHighlight = null;
  let dragging = false, activePointerId = null, lastX = 0, pauseUntil = 0;
  let tapPointerId = null, tapStartX = 0, tapStartY = 0;
  let azimuth = DEFAULT_CAMERA.azimuth, elevation = DEFAULT_CAMERA.elevation, tabVisible = document.visibilityState !== 'hidden', inView = true;
  let reducedMotion = Boolean(motionQuery && motionQuery.matches);
  let controls = null, viewFitted = false, inTick = false, spinOn = false, panOn = false, seeThroughOn = false;
  let envTex = null, resizeObs = null, viewObs = null, domObs = null, refreshTimer = 0, fetchSeq = 0;
  let renderer = null, canvas = null, scene = null, camera = null, target = null, centre = null, radius = 1, fitBounds = null, fittedView = null;
  let outlineMeshes = [], outlineThrough = [], outlineGpu = null;
  let stateStatus = (!gapSet && stateUrl) ? 'loading' : 'none', viewMode = gapSet ? 'missing' : 'default';
  let statePromise = Promise.resolve();
  let activeLineKey = '', activeLineInstances = new Set(), activeLineInfo = null;
  let buildOn = false;
  let partLineKey = '', partFetchSeq = 0;
  let totalSteps = 0, playing = false, filmElapsedMs = 0, filmStep = 0, filmDropFrac = 1, filmDropY = 0, dropHeight = 0;
  let ended = false, saving = false, captureLook = null, captureStandIns = true, filmLook = null;
  let suspended = stage.dataset.bmMedia === 'picture' || stage.dataset.bmMedia === 'photo';
  let missingColour = readMissingChoice(safeLocalStorage(), setId);
  const markedMaterials = new Map();
  let damagedMaterial = null;
  let stripedMaterial = null;
  const missingSet = new Set(), standInMap = new Map(), previewMap = new Map(), batchRecords = [], looseMeshes = [], edgeLines = [];
  const scratchMatrix = new THREE.Matrix4(), scratchDrop = new THREE.Vector3();
  const raycaster = fullView ? new THREE.Raycaster() : null;
  const pointerNdc = fullView ? new THREE.Vector2() : null;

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

  function getMarkedMaterial(colourId) {
    if (markedMaterials.has(colourId)) return markedMaterials.get(colourId);
    const entry = MISSING_COLOURS.find(c => c.id === colourId);
    if (!entry) return null;
    const hex = colourId === 'part' ? GHOST_COLOUR : entry.hex;
    if (!hex) return null;
    const mat = makeMarkedMaterial(hex);
    markedMaterials.set(colourId, mat);
    return mat;
  }

  function getDamagedMaterial() {
    if (!damagedMaterial) damagedMaterial = makeDamagedMaterial();
    return damagedMaterial;
  }

  function getStripedMaterial() {
    if (!stripedMaterial) stripedMaterial = makeStripedMaterial();
    return stripedMaterial;
  }

  // The material of a section tint on a single piece: a pattern, or the piece's own material in the tint (its sides and transparency kept).
  function getSectionMaterial(rec, tint) {
    if (tint === 'stripes' || tint === 'dots') {
      const shared = tint === 'stripes' ? getStripedMaterial() : getDamagedMaterial();
      return cloneMaterialVariant(rec.origMaterial, () => shared);
    }
    rec.sectionMaterials ||= new Map();
    if (!rec.sectionMaterials.has(tint)) rec.sectionMaterials.set(tint, cloneMaterialVariant(rec.origMaterial, m => { const c = m.clone(); c.color.set(tint); return c; }));
    return rec.sectionMaterials.get(tint);
  }

  function currentLook() {
    const look = resolveLook({
      captureLook,
      playing,
      ended,
      filmLook,
      partFocus: !captureLook && viewMode === 'line' && Boolean(partLineKey) && activeLineKey === partLineKey,
      viewMode: captureLook && viewMode === 'line' ? (gapSet ? 'missing' : 'default') : viewMode,
      colour: missingColour.colour,
    });
    if (look.rest === 'ghost' && look.missing !== 'line' && look.missing !== 'focus') {
      return { ...look, missingOn: true };
    }
    return look;
  }

  // the stand-in of a position: a real stand-in (dropped when captureStandIns is false, as for the shared still upload), or a previewed missing piece while the missing or line view is shown, not during the film or in a saved picture; the preview lives until its toggle is pressed again (#1560)
  function standInFor(pos) {
    if (captureStandIns === false) return null;
    return effectiveStandIn(standInMap, (viewMode === 'missing' || viewMode === 'line') && !playing && !ended && !captureLook && (gapSet || missingSet).has(pos) ? previewMap : null, pos);
  }
  function classifyInstance(pos, look = currentLook()) {
    if (holdFocus) {
      const held = holdRole(pos, { focus: holdFocus, built: holdBuilt, highlight: holdHighlight });
      if (held) return held;
    }
    if (standInFor(pos)) return 'solid';
    // damaged pieces: only in the gap view, never in a 'whole' picture, and in line view only the tapped line stays marked (the rest follows the rest rules)
    if (gapSet && damagedSet.size > 0 && captureLook !== 'whole'
        && !(!captureLook && viewMode === 'line' && activeLineInstances.size > 0 && !activeLineInstances.has(pos))
        && damagedPieceLook({ missing: gapSet.has(pos), damaged: damagedSet.has(pos) }).role === 'damaged') return 'damaged';
    const activeGaps = gapSet || missingSet;
    const isMissing = activeGaps.has(pos);
    if (look.missingOn) {
      if (!(Boolean(gapSet) || stateStatus === 'ready')) return 'solid';
      const r = missingPieceLook({ missing: true, rest: missingColour.rest, colour: missingColour.colour, seeThrough: seeThroughOn, marked: isMissing }).role;
      return r === 'see' ? 'ghost' : r;
    }
    const role = pieceRole(isMissing ? look.missing : look.rest, {
      stateReady: Boolean(gapSet) || stateStatus === 'ready',
      inLine: !captureLook && activeLineInstances.has(pos),
    });
    if (role === 'focus' && !captureLook && viewMode === 'line' && isMissing && missingColour.colour !== 'part') {
      return 'marked';
    }
    return role;
  }

  function activeShown() {
    // what is drawn: the hold (focus and built) while a steps hold is set, else the sub-model's own set
    if (!holdFocus) return shownSet;
    const hold = new Set([...holdFocus, ...holdBuilt]);
    if (!shownSet) return hold;
    return new Set([...hold].filter(pos => shownSet.has(pos)));
  }

  function setStepHold(builtPositions, focusPositions, highlightList) {
    if (disposed) return;
    if (builtPositions == null || focusPositions == null) {
      holdBuilt = null;
      holdFocus = null;
      holdHighlight = null;
    } else {
      holdBuilt = new Set(builtPositions);
      holdFocus = new Set(focusPositions);
      holdHighlight = highlightList == null ? null : new Set(highlightList);
    }
    if (shown) { applyBatchVisuals(); requestDraw(); }
  }

  // Rewrites a batch's slots: after this, a slot is no longer the index of `instMap`; `batchRecords[].matrices` keeps that order.
  function writeInstances(targetMesh, matrices, colors, indices, copyColors, dropFrom = Infinity, localUp = null, dropY = 0) {
    targetMesh.count = indices.length;
    targetMesh.userData.bwSlots = indices;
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
      clone.userData.bwRec = rec;
      // a tap tests this sphere; computed lazily it would cover only the slots filled at the first tap
      if (rec.mesh.boundingSphere) clone.boundingSphere = rec.mesh.boundingSphere.clone();
      rec.mesh.parent?.add(clone);
      rec[meshKey] = clone;
    }
    return rec[meshKey];
  }

  function applyBatchVisuals() {
    outlineMeshes = []; outlineThrough = [];
    const sub = activeShown();
    const seeOn = seeThroughOn && !holdFocus;   // the hold draws its own pale look: no see-through conversion while it is set
    const outlineFlag = missingPieceLook({ missing: true, rest: missingColour.rest, colour: missingColour.colour, seeThrough: seeOn, marked: true }).outline;
    const standOutline = standInLook({ rest: missingColour.rest }).outline;
    const isPlaying = !captureLook && playing;
    const look = currentLook();
    const markedMat = getMarkedMaterial(missingColour.colour);
    const damagedMat = gapSet && damagedSet.size > 0 ? getDamagedMaterial() : null;
    const restRole = look.missingOn ? missingPieceLook({ missing: true, rest: missingColour.rest, colour: missingColour.colour, seeThrough: seeOn, marked: false }).role : null;
    const ghostLoose = look.missingOn ? (restRole === 'ghost' || restRole === 'see') : isLooseGhost(look.rest, Boolean(gapSet) || stateStatus === 'ready');
    let seeAll = false;
    if (seeOn && activeLineInstances.size === 0 && !look.missingOn) {
      let hasGhost = false;
      for (const rec of batchRecords) {
        if (rec.kind === 'instanced') {
          const limit = isPlaying && rec.stepEnd ? stepLimit(rec.stepEnd, filmStep, rec.origCount) : rec.origCount;
          for (let i = 0; i < limit; i++) {
            if (sub && !sub.has(rec.inst[i])) continue;
            const role = i < rec.inst.length ? classifyInstance(rec.inst[i], look) : (ghostLoose ? 'ghost' : 'solid');
            if (role === 'ghost') { hasGhost = true; break; }
          }
        } else {
          const limit = isPlaying && rec.stepEnd ? stepLimit(rec.stepEnd, filmStep, 1) : 1;
          const pos = rec.inst[0];
          if (limit > 0 && (!sub || (pos !== undefined && sub.has(pos)))) {
            const role = pos !== undefined ? classifyInstance(pos, look) : (ghostLoose ? 'ghost' : 'solid');
            if (role === 'ghost') hasGhost = true;
          }
        }
        if (hasGhost) break;
      }
      seeAll = !hasGhost;
    }
    for (const rec of batchRecords) {
      if (rec.kind === 'instanced') {
        const limit = isPlaying && rec.stepEnd ? stepLimit(rec.stepEnd, filmStep, rec.origCount) : rec.origCount;
        const prevLimit = isPlaying && rec.stepEnd ? (filmStep > 0 ? stepLimit(rec.stepEnd, filmStep - 1, rec.origCount) : 0) : rec.origCount;
        let { solid: solidIdx, ghost: ghostIdx, focus: focusIdx, marked: markedIdx, damaged: damagedIdx = [] } = splitShown(limit, i =>
          i < rec.inst.length ? classifyInstance(rec.inst[i], look) : (ghostLoose ? 'ghost' : 'solid'));
        let standIdx = solidIdx.filter(i => standInFor(rec.inst[i]));
        solidIdx = solidIdx.filter(i => !standInFor(rec.inst[i]));
        if (sub) {
          // a sub-model alone: the same split, only its own pieces
          const inSub = i => sub.has(rec.inst[i]);
          solidIdx = solidIdx.filter(inSub);
          standIdx = standIdx.filter(inSub);
          ghostIdx = ghostIdx.filter(inSub);
          focusIdx = focusIdx.filter(inSub);
          markedIdx = markedIdx.filter(inSub);
          damagedIdx = damagedIdx.filter(inSub);
        }
        let seeIdx = [];
        if (seeOn) {
          if (seeAll) {
            seeIdx = solidIdx.concat(ghostIdx, focusIdx);
            solidIdx = [];
            ghostIdx = [];
            focusIdx = [];
          } else {
            seeIdx = ghostIdx;
            ghostIdx = [];
          }
        }
        const tints = sectionsOn && sectionsData ? sectionTints(sectionsData, rec.inst) : null;
        // #1725: missing and damaged sections are patterns, each drawn by its own white-based mesh
        const stripedIdx = tints ? solidIdx.filter(i => tints[i] === 'stripes') : [];
        const dottedIdx = tints ? solidIdx.filter(i => tints[i] === 'dots') : [];
        if (tints) solidIdx = solidIdx.filter(i => typeof tints[i] !== 'string');
        for (const [kind, idx, material] of [['striped', stripedIdx, getStripedMaterial], ['dotted', dottedIdx, getDamagedMaterial]]) {
          if (idx.length) {
            const shared = material();
            const pm = ensureCloneMesh(rec, kind, () => shared, 0);
            writeInstances(pm, rec.shownMatrices, null, idx, false, prevLimit, rec.localUp, filmDropY);
            pm.castShadow = true;
            pm.receiveShadow = true;
            pm.visible = true;
          } else if (rec[`${kind}Mesh`]) {
            rec[`${kind}Mesh`].visible = false;
          }
        }
        const tintSolid = solidIdx.length > 0 && !Array.isArray(rec.origMaterial) && tintPlan(tints, Boolean(rec.mesh.instanceColor)).needsWhiteBase;
        if (tintSolid) {
          const tm = ensureCloneMesh(rec, 'tint', m => { const w = m.clone(); w.color.set(0xffffff); return w; }, 0);
          // setColorAt copies the components, so one Color per tint value (and one for the part) is shared by every slot
          const partColour = new THREE.Color().copy(rec.origMaterial.color);
          const byTint = new Map();
          const tintColours = new Array(rec.origCount);
          for (const i of solidIdx) {
            const t = tints[i];
            if (t == null) { tintColours[i] = partColour; continue; }
            if (!byTint.has(t)) byTint.set(t, new THREE.Color(t));
            tintColours[i] = byTint.get(t);
          }
          writeInstances(tm, rec.shownMatrices, tintColours, solidIdx, true, prevLimit, rec.localUp, filmDropY);
          tm.castShadow = true;
          tm.receiveShadow = true;
          tm.visible = true;
          rec.mesh.visible = false;
        } else if (solidIdx.length) {
          let tinted = rec.colors;
          if (tints && rec.mesh.instanceColor) {
            tinted = rec.colors ? Array.prototype.slice.call(rec.colors) : [];
            rec.inst.forEach((_, i) => { if (typeof tints[i] === 'number') tinted[i] = new THREE.Color(tints[i]); });
          }
          writeInstances(rec.mesh, rec.shownMatrices, tinted, solidIdx, true, prevLimit, rec.localUp, filmDropY);
          rec.mesh.material = rec.origMaterial;
          rec.mesh.castShadow = true;
          rec.mesh.receiveShadow = true;
          rec.mesh.renderOrder = 0;
          rec.mesh.visible = true;
        } else {
          rec.mesh.visible = false;
        }
        if (!tintSolid && rec.tintMesh) rec.tintMesh.visible = false;
        if (standIdx.length) {
          const singleMat = !Array.isArray(rec.origMaterial);
          const whiteBase = !rec.colors && singleMat && Boolean(rec.origMaterial?.color);
          const sm = ensureCloneMesh(rec, 'stood', whiteBase ? m => { const w = m.clone(); w.color.set(0xffffff); return w; } : m => m.clone(), 0);
          let standColors = rec.colors;
          if (whiteBase || (rec.colors && singleMat)) {
            // setColorAt copies the components, so one Color per stand-in colour (and one for the part) is shared by every slot
            const partColour = whiteBase ? new THREE.Color().copy(rec.origMaterial.color) : null;
            const byStand = new Map();
            standColors = whiteBase ? new Array(rec.origCount) : rec.colors.slice();
            for (const i of standIdx) {
              const c = standInLook({ rest: missingColour.rest, rgb: standInFor(rec.inst[i]).rgb }).colour;
              if (c !== 'part') {
                if (!byStand.has(c)) byStand.set(c, new THREE.Color(c));
                standColors[i] = byStand.get(c);
              } else if (whiteBase) {
                standColors[i] = partColour;
              }
            }
          }
          writeInstances(sm, rec.shownMatrices, standColors, standIdx, true, prevLimit, rec.localUp, filmDropY);
          sm.castShadow = true;
          sm.receiveShadow = true;
          sm.visible = true;
          // outlinePiece only outlines role 'marked', so 'marked' here means "outlined", not the marked look.
          const o = outlinePiece({ role: 'marked', outline: standOutline });
          if (o.outlined) (o.depthTest ? outlineMeshes : outlineThrough).push(sm);
        } else if (rec.stoodMesh) {
          rec.stoodMesh.visible = false;
        }
        if (ghostIdx.length) {
          const gm = ensureCloneMesh(rec, 'ghost', makeGhostMaterial, 1);
          writeInstances(gm, rec.shownMatrices, rec.colors, ghostIdx, false, prevLimit, rec.localUp, filmDropY);
          gm.visible = true;
        } else if (rec.ghostMesh) {
          rec.ghostMesh.visible = false;
        }
        if (seeIdx.length) {
          const sm = ensureCloneMesh(rec, 'see', makeSeeThroughMaterial, 1);
          writeInstances(sm, rec.shownMatrices, rec.colors, seeIdx, false, prevLimit, rec.localUp, filmDropY);
          sm.visible = true;
        } else if (rec.seeMesh) {
          rec.seeMesh.visible = false;
        }
        if (focusIdx.length) {
          const fm = ensureCloneMesh(rec, 'focus', makeFocusMaterial, 2);
          writeInstances(fm, rec.shownMatrices, rec.colors, focusIdx, true, prevLimit, rec.localUp, filmDropY);
          fm.visible = true;
        } else if (rec.focusMesh) {
          rec.focusMesh.visible = false;
        }
        if (markedIdx.length && markedMat) {
          const lineMarked = !captureLook && viewMode === 'line';
          const mm = ensureCloneMesh(rec, 'marked', () => markedMat, lineMarked ? 2 : 0);
          if (rec.markedColour !== missingColour.colour) {
            rec.markedColour = missingColour.colour;
            rec.markedMaterial = Array.isArray(rec.origMaterial) ? rec.origMaterial.map(() => markedMat) : markedMat;
            mm.material = rec.markedMaterial;
          }
          mm.castShadow = !lineMarked;
          mm.receiveShadow = !lineMarked;
          mm.renderOrder = lineMarked ? 2 : 0;
          mm.onBeforeRender = lineMarked ? drawThrough : noop;
          writeInstances(mm, rec.shownMatrices, rec.colors, markedIdx, false, prevLimit, rec.localUp, filmDropY);
          mm.visible = true;
          const o = outlinePiece({ role: 'marked', outline: outlineFlag, tapped: lineMarked });
          if (o.outlined) (o.depthTest ? outlineMeshes : outlineThrough).push(mm);
        } else if (rec.markedMesh) {
          rec.markedMesh.visible = false;
        }
        if (damagedIdx.length && damagedMat) {
          const lineMarked = !captureLook && viewMode === 'line';
          const dm = ensureCloneMesh(rec, 'damaged', () => damagedMat, lineMarked ? 2 : 0);
          dm.castShadow = !lineMarked;
          dm.receiveShadow = !lineMarked;
          dm.renderOrder = lineMarked ? 2 : 0;
          dm.onBeforeRender = lineMarked ? drawThrough : noop;
          writeInstances(dm, rec.shownMatrices, rec.colors, damagedIdx, false, prevLimit, rec.localUp, filmDropY);
          dm.visible = true;
        } else if (rec.damagedMesh) {
          rec.damagedMesh.visible = false;
        }
      } else {
        const limit = isPlaying && rec.stepEnd ? stepLimit(rec.stepEnd, filmStep, 1) : 1;
        const prevLimit = isPlaying && rec.stepEnd ? (filmStep > 0 ? stepLimit(rec.stepEnd, filmStep - 1, 1) : 0) : 1;
        if (limit === 0) {
          rec.mesh.visible = false;
          continue;
        }
        const pos = rec.inst[0];
        if (sub && (pos === undefined || !sub.has(pos))) {
          rec.mesh.visible = false;
          continue;
        }
        rec.mesh.visible = true;
        if (isPlaying && prevLimit === 0 && filmDropY > 0 && rec.localUp) {
          rec.mesh.position.copy(rec.origPos).addScaledVector(rec.localUp, filmDropY);
        } else {
          rec.mesh.position.copy(rec.origPos);
        }
        const role = pos !== undefined ? classifyInstance(pos, look) : (ghostLoose ? 'ghost' : 'solid');
        rec.mesh.onBeforeRender = noop;
        if (pos !== undefined && standInFor(pos)) {
          const { colour } = standInLook({ rest: missingColour.rest, rgb: standInFor(pos).rgb });
          if (colour !== 'part') {
            if (!rec.stoodMaterial) rec.stoodMaterial = cloneMaterialVariant(rec.origMaterial, m => m.clone());
            const mats = Array.isArray(rec.stoodMaterial) ? rec.stoodMaterial : [rec.stoodMaterial];
            for (const m of mats) m?.color?.set(colour);
            rec.mesh.material = rec.stoodMaterial;
          } else {
            rec.mesh.material = rec.origMaterial;
          }
          rec.mesh.castShadow = true;
          rec.mesh.receiveShadow = true;
          rec.mesh.renderOrder = 0;
          // outlinePiece only outlines role 'marked', so 'marked' here means "outlined", not the marked look.
          const o = outlinePiece({ role: 'marked', outline: standOutline });
          if (o.outlined) (o.depthTest ? outlineMeshes : outlineThrough).push(rec.mesh);
        } else if (role === 'marked' && markedMat) {
          const lineMarked = !captureLook && viewMode === 'line';
          if (rec.markedColour !== missingColour.colour) {
            rec.markedColour = missingColour.colour;
            rec.markedMaterial = Array.isArray(rec.origMaterial) ? rec.origMaterial.map(() => markedMat) : markedMat;
          }
          rec.mesh.material = rec.markedMaterial;
          rec.mesh.castShadow = !lineMarked;
          rec.mesh.receiveShadow = !lineMarked;
          rec.mesh.renderOrder = lineMarked ? 2 : 0;
          if (lineMarked) rec.mesh.onBeforeRender = drawThrough;
          const o = outlinePiece({ role: 'marked', outline: outlineFlag, tapped: lineMarked });
          if (o.outlined) (o.depthTest ? outlineMeshes : outlineThrough).push(rec.mesh);
        } else if (role === 'damaged' && damagedMat) {
          const lineMarked = !captureLook && viewMode === 'line';
          if (!rec.damagedMaterial) rec.damagedMaterial = cloneMaterialVariant(rec.origMaterial, () => damagedMat);
          rec.mesh.material = rec.damagedMaterial;
          rec.mesh.castShadow = !lineMarked;
          rec.mesh.receiveShadow = !lineMarked;
          rec.mesh.renderOrder = lineMarked ? 2 : 0;
          if (lineMarked) rec.mesh.onBeforeRender = drawThrough;
        } else if (seeOn && (role === 'ghost' || seeAll)) {
          if (!rec.seeMaterial) rec.seeMaterial = cloneMaterialVariant(rec.origMaterial, makeSeeThroughMaterial);
          rec.mesh.material = rec.seeMaterial;
          rec.mesh.castShadow = false;
          rec.mesh.receiveShadow = false;
          rec.mesh.renderOrder = 1;
        } else if (role === 'focus') {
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
          const tint = sectionsOn && sectionsData && pos !== undefined ? sectionTints(sectionsData, [pos])[0] : null;
          rec.mesh.material = tint === null ? rec.origMaterial : getSectionMaterial(rec, tint);
          rec.mesh.castShadow = true;
          rec.mesh.receiveShadow = true;
          rec.mesh.renderOrder = 0;
        }
      }
    }
    // Lines and loose triangles wait until the current step's instances have landed.
    const landedStep = (!isPlaying || reducedMotion || filmDropFrac >= 1) ? filmStep : filmStep - 1;
    const hideExtras = Boolean(sub) || apartMoved;
    for (const el of edgeLines) {
      const count = hideExtras ? 0 : (isPlaying && el.stepEnd ? stepLimit(el.stepEnd, landedStep, el.origCount) : el.origCount);
      el.geometry.setDrawRange(isPlaying || hideExtras ? 0 : el.origStart, count);
    }
    for (const lm of looseMeshes) {
      if (hideExtras) {
        lm.mesh.visible = false;
        lm.mesh.geometry.setDrawRange(0, 0);
        continue;
      }
      lm.mesh.visible = true;
      const count = isPlaying && lm.stepEnd ? stepLimit(lm.stepEnd, landedStep, lm.origCount) : lm.origCount;
      lm.mesh.geometry.setDrawRange(isPlaying ? 0 : lm.origStart, count);
      if (seeOn && (ghostLoose || seeAll)) {
        if (!lm.seeMaterial) lm.seeMaterial = cloneMaterialVariant(lm.origMaterial, makeSeeThroughMaterial);
        lm.mesh.material = lm.seeMaterial;
        lm.mesh.castShadow = false;
        lm.mesh.receiveShadow = false;
        lm.mesh.renderOrder = 1;
      } else if (ghostLoose) {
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

  function missingColourName(entry) {
    return entry.id === 'part' && missingColour.rest === 'colour' ? 'Pale' : entry.name;
  }

  function setSwatchButtonLabel(btn, name) {
    const label = Array.from(btn.childNodes).find((n) => n.nodeType === 3 && n.textContent.trim());
    if (label) label.textContent = name;
  }

  function syncColourUI() {
    for (const btn of colourOptionBtns) {
      const id = btn.dataset.bmColour;
      const on = id === missingColour.colour;
      btn.setAttribute('aria-checked', on ? 'true' : 'false');
      btn.classList.toggle('on', on);
      if (id === 'part') {
        const entry = MISSING_COLOURS.find(c => c.id === 'part') || MISSING_COLOURS[0];
        setSwatchButtonLabel(btn, missingColourName(entry));
      }
    }
    for (const radio of restRadios) {
      radio.checked = missingColour.rest === radio.value;
    }
    if (colourToggleBtn) {
      const entry = MISSING_COLOURS.find(c => c.id === missingColour.colour) || MISSING_COLOURS[0];
      const name = missingColourName(entry);
      colourToggleBtn.setAttribute('aria-label', `Missing pieces shown in: ${name}`);
      const sw = colourToggleBtn.querySelector('.c-sw');
      const chosenSw = colourOptionBtns.find((b) => b.dataset.bmColour === entry.id)?.querySelector('.c-sw');
      if (sw && chosenSw) sw.style.background = chosenSw.style.background;
      setSwatchButtonLabel(colourToggleBtn, name);
    }
  }

  function setMissingChoice(patch) {
    if (disposed) return;
    missingColour = normaliseMissingChoice({ ...missingColour, ...patch });
    writeMissingChoice(safeLocalStorage(), setId, missingColour);
    applyBatchVisuals();
    syncUI();
    requestDraw();
  }

  function setMissingColour(colourId) {
    setMissingChoice({ colour: colourId });
  }

  function setMissingRest(restId) {
    setMissingChoice({ rest: restId });
  }

  const hasFilm = () => totalSteps >= 2;

  function syncUI() {
    if (rootEl && stateStatus !== 'none') rootEl.dataset.bmState = stateStatus;
    const ready = stateStatus === 'ready' && missingSet.size > 0;
    const modelReady = shown && !disposed && !suspended;
    if (canvas) canvas.hidden = suspended;
    const isEnded = modelReady && ended && Boolean(endCardEl);
    if (endCardEl) endCardEl.hidden = !isEnded;
    for (const b of [playAgainBtn, ...saveButtons]) if (b) b.hidden = !isEnded;
    const canPlay = modelReady && hasFilm() && !isEnded;
    const showMissing = modelReady && !playing && ready;
    if (playBtn) {
      playBtn.hidden = !canPlay;
      setPlayLabel(playBtn, playing ? 'Stop' : 'Play build');
      playBtn.setAttribute('aria-pressed', playing ? 'true' : 'false');
      playBtn.classList.toggle('bm-playing', playing);
    }
    if (missingSwitch) missingSwitch.hidden = !showMissing;
    if (controlsEl && !fullView) controlsEl.hidden = !(canPlay || isEnded || (modelReady && showMissing));

    let matchedActive = false;
    if (gapSet) {
      for (const row of document.querySelectorAll('[data-bm-gap-line]')) {
        const insts = parseInstances(row.dataset.instances);
        const hasGaps = insts.some(pos => gapOrDamaged.has(pos));
        const key = hasGaps ? `${row.dataset.instances}|${row.dataset.bmLine || ''}` : '';
        const isActive = hasGaps && viewMode === 'line' && activeLineKey === key;
        if (isActive) {
          matchedActive = true;
          activeLineInstances = new Set(insts.filter(pos => gapOrDamaged.has(pos)));
        }
        row.classList.toggle('bm-line-active', isActive);
        row.setAttribute('aria-pressed', isActive ? 'true' : 'false');
      }
    } else {
      for (const btn of document.querySelectorAll('[data-bm-show-line]')) {
        const card = btn.closest('[data-instances]');
        const insts = parseInstances(card?.dataset.instances);
        const hasMissing = ready && insts.some(pos => missingSet.has(pos));
        btn.hidden = !hasMissing || isEnded;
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
    }

    if (partLineKey && (viewMode !== 'line' || activeLineKey !== partLineKey)) partLineKey = '';
    const isPartLine = Boolean(partLineKey) && activeLineKey === partLineKey;
    if (viewMode === 'line' && !isPartLine && (gapSet ? !matchedActive : (!ready || !matchedActive))) {
      viewMode = gapSet ? 'missing' : 'default';
      activeLineKey = '';
      activeLineInstances.clear();
      activeLineInfo = null;
    }
    if (missingSwitch) missingSwitch.setAttribute('aria-pressed', ready && viewMode !== 'default' ? 'true' : 'false');
    if (choiceNote) choiceNote.hidden = !(!playing && !isEnded && ready && viewMode !== 'default');
    if (colourChoiceEl) {
      const colourOff = gapSet ? false : (!ready || viewMode === 'default');     // the Missing parts tab always shows it; the set page and the Model tab only while Missing is on
      const hideColour = !modelReady || playing || isEnded || colourOff;
      colourChoiceEl.hidden = hideColour;
      if (hideColour && colourOptionsEl && !colourOptionsEl.hidden) {
        colourOptionsEl.hidden = true;
        colourToggleBtn?.setAttribute('aria-expanded', 'false');
      }
    }
    syncColourUI();
    if (stageLabel) {
      if (suspended) {
        stageLabel.hidden = true;
        stageLabel.textContent = '';
      } else if (playing && totalSteps > 0) {
        const label = `Step ${filmStep + 1} of ${totalSteps}`;
        if (stageLabel.textContent !== label) stageLabel.textContent = label;
        stageLabel.hidden = false;
      } else if (!playing && !isEnded && gapSet && viewMode === 'line' && activeLineInfo?.label) {
        if (stageLabel.textContent !== activeLineInfo.label) stageLabel.textContent = activeLineInfo.label;
        stageLabel.hidden = false;
      } else if (!playing && !isEnded && !gapSet && ready && viewMode === 'line' && activeLineInfo) {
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

  function startFilm({ keepLook = false } = {}) {
    if (disposed || !shown || suspended || playing || !hasFilm()) return;
    if (!keepLook || !filmLook) {
      filmLook = chooseFilmLook({ stateReady: Boolean(gapSet) || stateStatus === 'ready', viewMode });
    }
    ended = false;
    playing = true;
    filmElapsedMs = 0;
    progressEl.hidden = false;
    updateFilmFrame();
    syncUI();
    drawFrame();
    syncLoop();
  }

  function stopFilm({ redraw = true, sync = true, naturalEnd = false } = {}) {
    if (!playing) return;
    playing = false;
    if (naturalEnd && endCardEl) {
      ended = true;
    }
    filmElapsedMs = 0;
    filmStep = totalSteps > 0 ? totalSteps - 1 : 0;
    filmDropFrac = 1;
    filmDropY = 0;
    progressEl.hidden = true;
    progressFill.style.width = '0%';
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

  function onPlayAgainClick() {
    if (disposed || !shown) return;
    ended = false;
    startFilm({ keepLook: true });
  }

  async function onSaveClick(e) {
    const btn = e.currentTarget;
    if (saving || disposed || !shown || !endCardEl) return;
    const variant = btn.dataset.bmSave === 'square' ? 'square' : 'wide';
    const size = variant === 'square' ? { width: 1080, height: 1080 } : { width: 1920, height: 1080 };
    const rawSet = (endCardEl.dataset.setNumber || 'model').trim();
    const safeSet = rawSet.replace(/[^A-Za-z0-9._-]/g, '-') || 'model';
    const filename = `${safeSet}-build-${variant}.png`;
    const card = readEndCardData(endCardEl);
    saving = true;
    for (const b of saveButtons) b.disabled = true;
    try {
      const blob = await capturePicture({ width: size.width, height: size.height, look: filmLook || 'whole', card });
      await shareOrDownload({ blob, filename, nav: navigator, doc: document, urlApi: URL });
    } catch (err) {
      console.warn('bw-model3d:', err);
      showTemporaryError(btn);
    } finally {
      saving = false;
      for (const b of saveButtons) b.disabled = false;
    }
  }

  function refreshState() {
    if (!stateUrl || gapSet || disposed) {
      statePromise = Promise.resolve();
      return statePromise;
    }
    const seq = ++fetchSeq;
    const controller = new AbortController();
    const abortTimer = setTimeout(() => controller.abort(), window.__bwStateTimeoutMs || SHARE_FETCH_TIMEOUT_MS);
    statePromise = fetch(stateUrl, { cache: 'no-store', signal: controller.signal })
      .then(res => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then(data => {
        if (disposed || seq !== fetchSeq) return;
        if (!data || !Array.isArray(data.missing)) throw new Error('Invalid state payload');
        missingSet.clear();
        standInMap.clear();
        for (const pos of data.missing) {
          if (Number.isFinite(pos)) missingSet.add(pos);
        }
        if (Array.isArray(data.substituted)) {
          for (const entry of data.substituted) {
            if (!entry || !Array.isArray(entry.at)) continue;
            const rgb = typeof entry.rgb === 'string' ? entry.rgb : null;
            for (const pos of entry.at) {
              if (Number.isFinite(pos)) standInMap.set(pos, rgb);
            }
          }
        }
        stateStatus = missingSet.size > 0 ? 'ready' : 'empty';
        if (stateStatus !== 'ready') {
          standInMap.clear();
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
        standInMap.clear();
        stateStatus = 'failed';
        viewMode = 'default';
        activeLineKey = '';
        activeLineInstances.clear();
        activeLineInfo = null;
        syncUI();
        applyBatchVisuals();
        if (shown) requestDraw();
      })
      .finally(() => clearTimeout(abortTimer));
    return statePromise;
  }

  function scheduleRefresh() {
    if (!stateUrl || gapSet || disposed) return;
    if (refreshTimer) clearTimeout(refreshTimer);
    refreshTimer = setTimeout(() => { refreshTimer = 0; refreshState(); }, 150);
  }

  function toggleLineView(key, matching, info, forceOn = false) {
    if (!forceOn && viewMode === 'line' && activeLineKey === key) {
      viewMode = gapSet ? 'missing' : 'default';
      activeLineKey = '';
      activeLineInstances.clear();
      activeLineInfo = null;
    } else {
      viewMode = 'line';
      activeLineKey = key;
      activeLineInstances = new Set(matching);
      activeLineInfo = info;
      stage.scrollIntoView({ behavior: reducedMotion ? 'auto' : 'smooth', block: 'nearest' });
    }
    syncUI();
    applyBatchVisuals();
    if (shown) requestDraw();
  }

  function toggleGapRow(row, insts = parseInstances(row.dataset.instances)) {
    const matching = insts.filter(pos => gapOrDamaged.has(pos));
    if (!matching.length) return;
    const key = `${row.dataset.instances}|${row.dataset.bmLine || ''}`;
    const countEl = row.querySelector('.bm-gap-count');
    toggleLineView(key, matching, { label: countEl ? countEl.textContent.trim() : '' });
  }

  function onDocClick(e) {
    if (disposed) return;
    const colourToggle = e.target.closest?.('[data-bm-colour-toggle]');
    if (colourToggle && (!colourChoiceEl || colourChoiceEl.contains(colourToggle))) {
      if (colourOptionsEl) {
        const open = colourOptionsEl.hidden;
        colourOptionsEl.hidden = !open;
        colourToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
      }
      return;
    }
    const colourOpt = e.target.closest?.('[data-bm-colour-option]');
    if (colourOpt && (!colourChoiceEl || colourChoiceEl.contains(colourOpt))) {
      const colourId = colourOpt.dataset.bmColour;
      if (colourId) setMissingColour(colourId);
      return;
    }
    if (gapSet) {
      const row = e.target.closest?.('[data-bm-gap-line]');
      if (row) toggleGapRow(row);
      return;
    }
    const btn = e.target.closest?.('[data-bm-show-line]');
    if (!btn || stateStatus !== 'ready' || missingSet.size === 0) return;
    const card = btn.closest('[data-instances]');
    const insts = parseInstances(card?.dataset.instances);
    const matching = insts.filter(pos => missingSet.has(pos));
    if (!matching.length) return;
    if (playing) stopFilm({ redraw: false, sync: false });
    ended = false;
    const wasSuspended = suspended;
    if (wasSuspended) stage.dispatchEvent(new CustomEvent('bm-media-request', { bubbles: true }));
    const key = `${card.dataset.instances}|${btn.dataset.bmLine || ''}`;
    let info = null;
    try { info = JSON.parse(btn.dataset.bmLine || 'null'); } catch (_) {}
    toggleLineView(key, matching, info || { name: 'Part', missing: matching.length, quantity: insts.length }, wasSuspended);
  }

  const canDraw = () => !disposed && shown && tabVisible && inView && !suspended;
  const shouldSpin = () => canDraw() && (fullView ? spinOn : (!reducedMotion && !dragging && performance.now() >= pauseUntil));

  function updateCamera(viewWidth = window.innerWidth) {
    if (!camera || !target) return;
    const distFactor = fullView ? 0.9 : (viewWidth <= 760 ? 0.84 : 0.74);
    // A canvas taller than it is wide (the full view on a phone) is limited by its width, not by the vertical field of view.
    const halfV = THREE.MathUtils.degToRad(DEFAULT_CAMERA.fov * 0.5);
    const half = Math.min(halfV, Math.atan(Math.tan(halfV) * camera.aspect));
    const d = (radius / Math.sin(half)) * distFactor;
    const cosEl = Math.cos(elevation);
    camera.position.set(centre.x + d * cosEl * Math.sin(azimuth), centre.y + d * Math.sin(elevation), centre.z + d * cosEl * Math.cos(azimuth));
    camera.near = d / 50;
    camera.far = d * 4;
    if (fullView && controls) controls.maxDistance = d * 2.5;   // zoomed further out, the model leaves the far plane
    camera.lookAt(target);
    camera.updateProjectionMatrix();
  }
  // The full view (Model and Steps tabs) fits its camera to the model's box, not its sphere: the box sits centred in the canvas with
  // FULL_VIEW_MARGIN on every side, whatever the canvas's aspect (#1580). The Steps tab fits the final model, so the box never moves.
  function fitFullCamera(view = 'angled') {
    if (!controls || !camera || !target || !centre) return;
    const name = Object.hasOwn(FULL_VIEW_DIRECTIONS, view) ? view : 'angled';
    const dir = FULL_VIEW_DIRECTIONS[name];
    azimuth = dir.azimuth;
    elevation = dir.elevation;
    if (fitBounds) {
      const fit = fitCameraToBox(fitBounds, camera.aspect, { fov: DEFAULT_CAMERA.fov, azimuth, elevation, margin: FULL_VIEW_MARGIN });
      target.set(...fit.target);
      camera.position.set(...fit.position);
      camera.near = fit.distance / 50;
      camera.far = fit.distance * 4;
      controls.maxDistance = fit.distance * 2.5;   // zoomed further out, the model leaves the far plane
      camera.lookAt(target);
      camera.updateProjectionMatrix();
    } else {
      target.copy(centre);
      updateCamera();
    }
    controls.target.copy(target);
    controls.update();
    viewFitted = true;
    fittedView = name;
  }
  function drawFrame() {
    if (fullView && controls) {
      if (!viewFitted) fitFullCamera();
      else controls.update();
    } else {
      updateCamera();
    }
    renderer.render(scene, camera);
    renderOutline(renderer.getPixelRatio(), window.innerWidth);
    if (apartGroups.length) updateApartLabels();
    needsDraw = false;
  }
  let outlineBroken = false;     // one failed pass switches the outline off; the picture itself never depends on it
  function renderOutline(pixelRatio, windowWidth) {
    if (outlineBroken) return;
    try { renderOutlinePasses(pixelRatio, windowWidth); } catch (error) { outlineBroken = true; console.error('Outline off:', error); }
  }
  function renderOutlinePasses(pixelRatio, windowWidth) {
    if ((outlineMeshes.length === 0 && outlineThrough.length === 0) || !renderer || !scene || !camera) return;
    const size = renderer.getDrawingBufferSize(new THREE.Vector2());
    if (size.x <= 0 || size.y <= 0) return;
    if (!outlineGpu) {
      const composite = new THREE.ShaderMaterial({
        uniforms: {
          tMask: { value: null },
          res: { value: new THREE.Vector2() },
          ink: { value: 0 },
          white: { value: 0 },
          dark: { value: new THREE.Color(0x1A1E1E).convertLinearToSRGB() },     // the shader writes the canvas value as it is
        },
        depthTest: false,
        depthWrite: false,
        vertexShader: 'void main(){ gl_Position = vec4(position.xy, 0., 1.); }',
        fragmentShader: [
          'uniform sampler2D tMask;',
          'uniform vec2 res;',
          'uniform float ink;',
          'uniform float white;',
          'uniform vec3 dark;',
          'void main(){',
          '  vec2 uv = gl_FragCoord.xy / res;',
          '  if (texture2D(tMask, uv).r > 0.5) discard;',
          '  float hit = 0.;',
          '  for (int a = 0; a < 16; a++) {',
          '    vec2 dir = vec2(cos(float(a) * 0.39269908), sin(float(a) * 0.39269908));',
          '    for (int r = 1; r <= 16; r++) {',
          '      float d = float(r);',
          '      if (d > white) break;',
          '      if (texture2D(tMask, uv + dir * d / res).r > 0.5) {',
          '        if (d <= ink) hit = 2.; else hit = max(hit, 1.);',
          '        break;',
          '      }',
          '    }',
          '  }',
          '  if (hit == 0.) discard;',
          '  gl_FragColor = hit > 1.5 ? vec4(dark, 1.) : vec4(1., 1., 1., 1.);',
          '}',
        ].join('\n'),
      });
      const quadScene = new THREE.Scene();
      const quad = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), composite);
      quadScene.add(quad);
      outlineGpu = {
        target: new THREE.WebGLRenderTarget(size.x, size.y, { depthBuffer: true }),
        depthMat: new THREE.MeshDepthMaterial(),
        maskMat: new THREE.MeshBasicMaterial({ color: 0xffffff }),
        throughMat: new THREE.MeshBasicMaterial({ color: 0xffffff, depthTest: false, depthWrite: false }),
        composite,
        quadScene,
        quadCamera: new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1),
        quad,
      };
    } else if (outlineGpu.target.width !== size.x || outlineGpu.target.height !== size.y) {
      outlineGpu.target.setSize(size.x, size.y);
    }
    const prevTarget = renderer.getRenderTarget();
    const prevAuto = renderer.autoClear;
    const prevClear = renderer.getClearColor(new THREE.Color());
    const prevAlpha = renderer.getClearAlpha();
    const prevShadow = renderer.shadowMap.autoUpdate;
    const prevOverride = scene.overrideMaterial;
    const prevVisible = new Map();
    scene.traverse(o => { if (o.isMesh || o.isLine || o.isPoints) prevVisible.set(o, o.visible); });     // edge lines stay out of every pass
    try {
      renderer.shadowMap.autoUpdate = false;
      renderer.autoClear = false;
      renderer.setClearColor(0x000000, 0);
      for (const [o, flag] of prevVisible) o.visible = o.isMesh && flag && o.renderOrder === 0;
      scene.overrideMaterial = outlineGpu.depthMat;
      renderer.setRenderTarget(outlineGpu.target);
      renderer.clear(true, true, false);
      renderer.render(scene, camera);
      for (const o of prevVisible.keys()) o.visible = outlineMeshes.includes(o);
      scene.overrideMaterial = outlineGpu.maskMat;
      renderer.clear(true, false, false);
      renderer.render(scene, camera);
      for (const o of prevVisible.keys()) o.visible = outlineThrough.includes(o);
      scene.overrideMaterial = outlineGpu.throughMat;
      renderer.render(scene, camera);
      const { ink, white } = outlineWidths({ pixelRatio, windowWidth });
      outlineGpu.composite.uniforms.tMask.value = outlineGpu.target.texture;
      outlineGpu.composite.uniforms.res.value.set(size.x, size.y);
      outlineGpu.composite.uniforms.ink.value = ink;
      outlineGpu.composite.uniforms.white.value = white;
      renderer.setRenderTarget(null);
      renderer.render(outlineGpu.quadScene, outlineGpu.quadCamera);
    } finally {
      for (const [o, flag] of prevVisible) o.visible = flag;
      scene.overrideMaterial = prevOverride;
      renderer.setRenderTarget(prevTarget || null);
      renderer.autoClear = prevAuto;
      renderer.setClearColor(prevClear, prevAlpha);
      renderer.shadowMap.autoUpdate = prevShadow;
    }
  }
  function disposeOutline() {
    if (outlineGpu) {
      outlineGpu.target.dispose();
      outlineGpu.depthMat.dispose();
      outlineGpu.maskMat.dispose();
      outlineGpu.throughMat.dispose();
      outlineGpu.composite.dispose();
      outlineGpu.quad.geometry.dispose();
      outlineGpu = null;
    }
    outlineMeshes = [];
    outlineThrough = [];
  }
  function stageClearColor() {
    const styles = typeof getComputedStyle === 'function' ? getComputedStyle(stage) : null;
    const raw = (styles?.getPropertyValue('--bw-tile') || '').trim()
      || (styles?.getPropertyValue('--tw-tile') || '').trim();
    return new THREE.Color(raw || '#ffffff');
  }
  function renderStill(width, height, look, card, logoImg, standIns = true) {
    if (disposed || !shown) throw new Error('Model viewer is not ready');
    if (look === 'missing' && !gapSet && (stateStatus === 'loading' || stateStatus === 'failed')) {
      throw new Error(`Model state is ${stateStatus}`);
    }
    const out = document.createElement('canvas');
    out.width = width;
    out.height = height;
    const ctx = out.getContext('2d');
    if (!ctx) throw new Error('2D canvas context unavailable');
    const stripLayout = card ? measureEndCardStrip(ctx, width, card, logoImg) : null;
    const renderHeight = stripLayout ? Math.max(1, height - stripLayout.height) : height;
    const savedAzimuth = azimuth;
    const savedElevation = elevation;
    const savedSeeThroughOn = seeThroughOn;
    const savedSectionsOn = sectionsOn;
    const savedApartMoved = apartMoved;
    const savedShownMatrices = new Map();
    for (const rec of batchRecords) {
      if (rec.kind === 'instanced') savedShownMatrices.set(rec, rec.shownMatrices);
    }
    const savedAspect = camera.aspect;
    const savedSize = renderer.getSize(new THREE.Vector2());
    const savedPixelRatio = renderer.getPixelRatio();
    const savedClearColor = renderer.getClearColor(new THREE.Color());
    const savedClearAlpha = renderer.getClearAlpha();
    const savedCamera = {
      position: camera.position.clone(),
      quaternion: camera.quaternion.clone(),
      target: target.clone(),
      near: camera.near,
      far: camera.far,
      maxDistance: controls?.maxDistance,
    };
    try {
      captureLook = look;
      captureStandIns = standIns;
      azimuth = DEFAULT_CAMERA.azimuth;
      elevation = DEFAULT_CAMERA.elevation;
      seeThroughOn = false;
      sectionsOn = false;
      apartMoved = false;
      for (const rec of batchRecords) {
        if (rec.kind === 'instanced') rec.shownMatrices = rec.matrices;
      }
      applyBatchVisuals();
      renderer.setPixelRatio(1);
      renderer.setSize(width, renderHeight, false);
      renderer.setClearColor(stageClearColor(), 1);
      camera.aspect = width / renderHeight;
      if (fullView) target.copy(centre);
      updateCamera(width);
      if (fitBounds) {
        const fit = stillCamera(
          fitBounds,
          { position: camera.position.toArray(), target: target.toArray() },
          camera.aspect,
          { fov: camera.fov, azimuth, elevation, margin: FULL_VIEW_MARGIN },
        );
        if (fit) {
          target.set(...fit.target);
          camera.position.set(...fit.position);
          if (fit.distance * 4 > camera.far) camera.far = fit.distance * 4;
          camera.lookAt(target);
          camera.updateProjectionMatrix();
          camera.updateMatrixWorld();
        }
      }
      renderer.render(scene, camera);
      renderOutline(1, width);
      ctx.fillStyle = '#ffffff';
      ctx.fillRect(0, 0, width, height);
      ctx.drawImage(renderer.domElement, 0, 0, width, renderHeight);
      if (stripLayout) drawEndCardStrip(ctx, width, height, stripLayout, logoImg);
    } finally {
      captureLook = null;
      captureStandIns = true;
      azimuth = savedAzimuth;
      elevation = savedElevation;
      seeThroughOn = savedSeeThroughOn;
      sectionsOn = savedSectionsOn;
      apartMoved = savedApartMoved;
      for (const [rec, matrices] of savedShownMatrices) rec.shownMatrices = matrices;
      camera.aspect = savedAspect;
      target.copy(savedCamera.target);
      camera.position.copy(savedCamera.position);
      camera.quaternion.copy(savedCamera.quaternion);
      camera.near = savedCamera.near;
      camera.far = savedCamera.far;
      if (controls && savedCamera.maxDistance !== undefined) controls.maxDistance = savedCamera.maxDistance;
      camera.updateProjectionMatrix();
      camera.updateMatrixWorld();
      renderer.setPixelRatio(savedPixelRatio);
      renderer.setSize(savedSize.x, savedSize.y, false);
      renderer.setClearColor(savedClearColor, savedClearAlpha);
      applyBatchVisuals();
      drawFrame();
    }
    return out;
  }
  function tick(ts) {
    rafId = 0;
    if (!canDraw()) return;
    inTick = true;
    try {
      if (shouldSpin() || playing) {
        const dtMs = lastTs ? Math.min(Math.max(ts - lastTs, 0), 100) : 0;
        lastTs = ts;
        if (dtMs && !fullView && shouldSpin()) azimuth += (dtMs / 1000) * TURN_SPEED;
        if (playing) {
          filmElapsedMs += dtMs;
          // no syncLoop from here: this tick asks for the next frame itself, a second request would run a second loop
          if (filmElapsedMs >= FILM_DURATION_MS) { stopFilm({ redraw: false, sync: false, naturalEnd: true }); syncUI(); }
          else updateFilmFrame();
        }
        drawFrame();
      } else {
        lastTs = 0;
        if (needsDraw) drawFrame();
      }
    } finally {
      inTick = false;
    }
    if (canDraw() && (shouldSpin() || playing || needsDraw)) {
      if (!rafId) rafId = requestAnimationFrame(tick);
    } else {
      lastTs = 0;
    }
  }
  function syncLoop() {
    if (inTick) return;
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
  const stillScheduler = createStillScheduler({
    getPlan: () => stillPlan({
      stillUrl: stage.dataset.stillUrl,
      firstFrameDrawn: shown,
      idleSupported: typeof window.requestIdleCallback === 'function',
      disposed,
    }),
    isVisible: () => tabVisible,
    isDisposed: () => disposed,
    capture: () => capturePicture({ width: 1024, height: 1024, look: 'whole', card: null, standIns: false }).catch(() => null),
    post: blob => postStill({ blob, url: stage.dataset.stillUrl, token: stage.dataset.stillToken, fetchFn: (u, o) => fetch(u, o) }),
    defer: (wait, fn) => {
      if (wait === 'idle') window.requestIdleCallback(fn);
      else setTimeout(fn, STILL_IDLE_FALLBACK_MS);
    },
  });
  function scheduleStill() {
    stillScheduler.schedule();
  }
  function onVisibility() { tabVisible = document.visibilityState !== 'hidden'; syncLoop(); if (tabVisible) scheduleStill(); }
  function onMotionChange(e) {
    reducedMotion = e.matches;
    if (playing) {
      updateFilmFrame();
      requestDraw();
    }
    syncLoop();
  }
  function onResize() {
    if (!shown || disposed || suspended) return;
    const w = stage.clientWidth, h = stage.clientHeight;
    if (!w || !h) return;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    if (fullView) camera.updateProjectionMatrix();
    if (fullView && fittedView) fitFullCamera(fittedView);   // a new box keeps the fit until the user moves the camera
    drawFrame();
    syncLoop();
  }
  function setViewButtons(view) {
    for (const btn of cameraBtns) {
      btn.setAttribute('aria-pressed', view && btn.dataset.bmCamera === view ? 'true' : 'false');
    }
  }
  function selectCameraView(view) {
    if (disposed || !shown || !fullView) return;
    if (!Object.hasOwn(FULL_VIEW_DIRECTIONS, view)) return;
    fitFullCamera(view);
    setViewButtons(view);
    drawFrame();
  }
  function onCameraClick(e) {
    selectCameraView(e.currentTarget.dataset.bmCamera);
  }
  function zoomBy(direction) {
    if (disposed || !shown || !fullView || !controls) return;
    fittedView = null;
    const factor = direction === 'in' ? 1 / 1.25 : 1.25;
    const minDistance = Math.max(controls.minDistance || 0, radius * 0.1);
    const next = zoomedPosition(camera.position.toArray(), controls.target.toArray(), factor, minDistance, controls.maxDistance);
    camera.position.set(...next);
    controls.update();
    requestDraw();
  }
  function onZoomClick(e) {
    zoomBy(e.currentTarget.dataset.bmZoom);
  }
  function applyPanMode() {
    if (controls) {
      controls.mouseButtons.LEFT = panOn ? THREE.MOUSE.PAN : THREE.MOUSE.ROTATE;
      controls.touches.ONE = panOn ? THREE.TOUCH.PAN : THREE.TOUCH.ROTATE;
    }
    panBtn?.setAttribute('aria-pressed', panOn ? 'true' : 'false');
  }
  function onSpinClick() {
    if (disposed || !shown || !fullView || !controls) return;
    spinOn = !spinOn;
    if (spinOn) fittedView = null;
    controls.autoRotate = spinOn;
    spinBtn?.setAttribute('aria-pressed', spinOn ? 'true' : 'false');
    syncLoop();
  }
  function onPanClick() {
    if (disposed || !shown || !fullView || !controls) return;
    panOn = !panOn;
    applyPanMode();
  }
  function onSeeThroughClick() {
    if (disposed || !shown || !fullView) return;
    seeThroughOn = !seeThroughOn;
    seeThroughBtn?.setAttribute('aria-pressed', seeThroughOn ? 'true' : 'false');
    applyBatchVisuals();
    requestDraw();
  }
  function onKeysClick() {
    if (disposed || !shown || !fullView || !keysBtn || !keysListEl) return;
    const open = keysListEl.hidden;
    keysListEl.hidden = !open;
    keysBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
  }
  function onControlsStart() {
    if (disposed) return;
    fittedView = null;
    setViewButtons(null);
    const wasSpinning = spinOn;
    spinOn = false;
    if (controls) controls.autoRotate = false;
    spinBtn?.setAttribute('aria-pressed', 'false');
    if (wasSpinning) syncLoop();
  }
  function onResetClick() {
    if (disposed || !shown || !fullView) return;
    closePartPanel();
    panOn = false;
    applyPanMode();
    if (gapSet) {
      viewMode = 'missing';
      activeLineKey = '';
      activeLineInstances.clear();
      activeLineInfo = null;
      syncUI();
      applyBatchVisuals();
    }
    fitFullCamera('angled');
    setViewButtons('angled');
    drawFrame();
  }
  const fullKeyActions = fullView ? {
    '+': () => zoomBy('in'),
    '=': () => zoomBy('in'),
    '-': () => zoomBy('out'),
    '\u2212': () => zoomBy('out'),
    '1': () => selectCameraView('top'),
    '2': () => selectCameraView('angled'),
    '0': onResetClick,
    s: onSpinClick,
    p: onPanClick,
    t: onSeeThroughClick,
  } : null;
  function onFullKeydown(event) {
    if (!shown || disposed || event.defaultPrevented || event.repeat || typeof event.key !== 'string') return;
    if (event.ctrlKey || event.altKey || event.metaKey) return;
    if (isEditableTarget(event.target) || isEditableTarget(document.activeElement)) return;
    const radioGroup = colourChoiceEl?.matches('[role="radiogroup"]')
      ? colourChoiceEl
      : colourChoiceEl?.querySelector('[role="radiogroup"]');
    if (radioGroup && colourOptionBtns.length > 0 && (radioGroup.contains(event.target) || radioGroup.contains(document.activeElement))) {
      const isNext = event.key === 'ArrowRight' || event.key === 'ArrowDown';
      const isPrev = event.key === 'ArrowLeft' || event.key === 'ArrowUp';
      if (isNext || isPrev) {
        const focused = event.target.closest?.('[data-bm-colour-option]') || document.activeElement?.closest?.('[data-bm-colour-option]');
        let idx = focused ? colourOptionBtns.indexOf(focused) : -1;
        if (idx < 0) idx = colourOptionBtns.findIndex(b => b.dataset.bmColour === missingColour.colour);
        if (idx < 0) idx = 0;
        const delta = isNext ? 1 : -1;
        const nextBtn = colourOptionBtns[(idx + delta + colourOptionBtns.length) % colourOptionBtns.length];
        const nextColour = nextBtn?.dataset.bmColour;
        if (nextColour) {
          event.preventDefault();
          setMissingColour(nextColour);
          nextBtn.focus();
        }
        return;
      }
    }
    const key = event.key.toLowerCase();
    const action = fullKeyActions && Object.hasOwn(fullKeyActions, key) ? fullKeyActions[key] : null;
    if (!action) return;
    event.preventDefault();
    action();
  }
  function onFullscreenClick() {
    if (disposed || !shown || !fullView) return;
    if (document.fullscreenElement) {
      Promise.resolve(document.exitFullscreen?.()).then(() => { if (!disposed && shown) requestDraw(); }, () => {});
    } else if (fullscreenEl.requestFullscreen) {
      Promise.resolve(fullscreenEl.requestFullscreen()).then(() => { if (!disposed && shown) requestDraw(); }, () => {});
    }
    requestDraw();
  }
  function onFullscreenChange() {
    if (disposed) return;
    if (fullscreenBtn) {
      fullscreenBtn.setAttribute('aria-pressed', document.fullscreenElement ? 'true' : 'false');
      fullscreenBtn.textContent = document.fullscreenElement ? 'Exit full screen' : 'Full screen';
    }
    if (shown) requestDraw();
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
  function resolvePickedPos(hit) {
    const rec = hit?.object?.userData?.bwRec;
    if (!rec) return null;
    if (rec.kind === 'instanced') {
      if (!Number.isInteger(hit.instanceId) || hit.instanceId < 0 || hit.instanceId >= hit.object.count) return null;
      const slots = hit.object.userData.bwSlots;
      const origIdx = slots ? slots[hit.instanceId] : hit.instanceId;
      const pos = rec.inst[origIdx];
      return Number.isInteger(pos) ? pos : null;
    }
    const pos = rec.inst[0];
    return Number.isInteger(pos) ? pos : null;
  }
  function closePartPanel() {
    partFetchSeq++;
    if (partPanelEl) partPanelEl.hidden = true;
    if (partBodyEl) partBodyEl.innerHTML = '';
    const key = partLineKey;
    partLineKey = '';
    if (key && viewMode === 'line' && activeLineKey === key) {
      toggleLineView(key, [], null);
    }
  }
  function onCanvasTap(e) {
    if (disposed || !shown || !fullView || !raycaster || !camera) return;
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    pointerNdc.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
    pointerNdc.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
    camera.updateMatrixWorld();
    raycaster.setFromCamera(pointerNdc, camera);
    const targets = [];
    for (const rec of batchRecords) {
      if (rec.kind === 'instanced') {
        if (rec.mesh.visible && rec.mesh.count > 0) targets.push(rec.mesh);
        if (rec.ghostMesh?.visible && rec.ghostMesh.count > 0) targets.push(rec.ghostMesh);
        if (rec.seeMesh?.visible && rec.seeMesh.count > 0) targets.push(rec.seeMesh);
        if (rec.focusMesh?.visible && rec.focusMesh.count > 0) targets.push(rec.focusMesh);
        if (rec.markedMesh?.visible && rec.markedMesh.count > 0) targets.push(rec.markedMesh);
        if (rec.damagedMesh?.visible && rec.damagedMesh.count > 0) targets.push(rec.damagedMesh);
        if (rec.stoodMesh?.visible && rec.stoodMesh.count > 0) targets.push(rec.stoodMesh);
        if (rec.tintMesh?.visible && rec.tintMesh.count > 0) targets.push(rec.tintMesh);
        if (rec.stripedMesh?.visible && rec.stripedMesh.count > 0) targets.push(rec.stripedMesh);
        if (rec.dottedMesh?.visible && rec.dottedMesh.count > 0) targets.push(rec.dottedMesh);
      } else if (rec.mesh.visible) {
        targets.push(rec.mesh);
      }
    }
    for (const lm of looseMeshes) {
      if (lm.mesh.visible && lm.mesh.geometry.drawRange.count > 0) targets.push(lm.mesh);
    }
    const hits = raycaster.intersectObjects(targets, false);
    if (!hits.length) {
      closePartPanel();
      return;
    }
    const pos = resolvePickedPos(hits[0]);
    if (pos === null) return;
    if (gapSet && damagedSet.has(pos) && !gapSet.has(pos)) {
      for (const row of document.querySelectorAll('[data-bm-gap-line][data-bm-kind="damaged"]')) {
        const insts = parseInstances(row.dataset.instances);
        if (insts.includes(pos)) {
          toggleGapRow(row, insts);
          return;
        }
      }
    }
    if (!partUrlBase || !partPanelEl || !partBodyEl) return;
    let reqUrl;
    try {
      reqUrl = new URL(partUrlBase, window.location.href);
    } catch (_) {
      return;
    }
    if (reqUrl.origin !== window.location.origin) return;
    reqUrl.searchParams.set('inst', String(pos));
    const seq = ++partFetchSeq;
    fetch(reqUrl.toString(), { credentials: 'same-origin' })
      .then(res => {
        if (!res.ok || res.redirected) throw new Error(`HTTP ${res.status}`);   // a redirect is the login page
        if (res.url) {
          const resUrl = new URL(res.url, window.location.href);
          if (resUrl.origin !== window.location.origin) throw new Error('Cross-origin response');
        }
        return res.text();
      })
      .then(html => {
        if (disposed || seq !== partFetchSeq) return;
        partBodyEl.innerHTML = html;
        partPanelEl.hidden = false;
        const partRoot = partBodyEl.querySelector('.bm-part');
        const key = partRoot?.dataset.bmLine || '';
        if (key) {
          const matching = parseInstances(partRoot.dataset.instances);
          partLineKey = key;
          if (viewMode !== 'line' || activeLineKey !== key) {
            toggleLineView(key, matching, null);
          }
        } else {
          const prevKey = partLineKey;
          partLineKey = '';
          if (prevKey && viewMode === 'line' && activeLineKey === prevKey) {
            toggleLineView(prevKey, [], null);
          }
        }
      })
      .catch(() => { if (!disposed && seq === partFetchSeq) closePartPanel(); });
  }
  function onCanvasPointerDown(e) {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    if (tapPointerId !== null) { tapPointerId = null; onControlsStart(); return; }   // a second finger
    tapPointerId = e.pointerId;
    tapStartX = e.clientX;
    tapStartY = e.clientY;
  }
  function onCanvasPointerMove(e) {
    if (e.pointerId !== tapPointerId) return;
    if (Math.hypot(e.clientX - tapStartX, e.clientY - tapStartY) >= 6) { tapPointerId = null; onControlsStart(); }
  }
  function onCanvasPointerUp(e) {
    if (e.pointerId !== tapPointerId) return;
    const ok = Math.hypot(e.clientX - tapStartX, e.clientY - tapStartY) < 6;
    tapPointerId = null;
    if (ok) onCanvasTap(e);
  }
  function onCanvasPointerCancel(e) {
    if (e.pointerId === tapPointerId) tapPointerId = null;
  }
  function onContextLost(e) { e.preventDefault(); fallback(new Error('WebGL context lost')); }
  function fallback(err) {
    if (disposed) return;
    disposed = true;
    partFetchSeq++;
    if (partPanelEl) partPanelEl.hidden = true;
    playing = false;
    ended = false;
    saving = false;
    spinOn = false;
    seeThroughOn = false;
    captureLook = null;
    captureStandIns = true;
    filmLook = null;
    if (activeCapture?.stage === stage) activeCapture = null;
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
    for (const radio of restRadios) radio.removeEventListener('change', onRestChange);
    stage.removeEventListener('bm-media', onMediaChange);
    missingSwitch?.removeEventListener('click', onMissingClick);
    sectionsSwitch?.removeEventListener('click', onSectionsClick);
    apartRange?.removeEventListener('input', onApartInput);
    apartLabels.forEach(el => el.remove());
    apartLabels.clear();
    buildSwitch?.removeEventListener('click', onBuildClick);
    playBtn?.removeEventListener('click', onPlayClick);
    playAgainBtn?.removeEventListener('click', onPlayAgainClick);
    resetBtn?.removeEventListener('click', onResetClick);
    zoomInBtn?.removeEventListener('click', onZoomClick);
    zoomOutBtn?.removeEventListener('click', onZoomClick);
    spinBtn?.removeEventListener('click', onSpinClick);
    panBtn?.removeEventListener('click', onPanClick);
    seeThroughBtn?.removeEventListener('click', onSeeThroughClick);
    keysBtn?.removeEventListener('click', onKeysClick);
    for (const btn of cameraBtns) btn.removeEventListener('click', onCameraClick);
    fullscreenBtn?.removeEventListener('click', onFullscreenClick);
    document.removeEventListener('fullscreenchange', onFullscreenChange);
    document.removeEventListener('keydown', onFullKeydown);
    partCloseBtn?.removeEventListener('click', closePartPanel);
    if (fullView && err) {
      for (const b of [fullControlsEl, resetBtn, fullscreenBtn]) if (b) b.hidden = true;
      stage.textContent = 'The model cannot be shown.';
    }
    for (const btn of saveButtons) btn.removeEventListener('click', onSaveClick);
    motionQuery?.removeEventListener?.('change', onMotionChange);
    canvas?.removeEventListener('webglcontextlost', onContextLost, false);
    canvas?.removeEventListener('pointerdown', onCanvasPointerDown);
    canvas?.removeEventListener('pointermove', onCanvasPointerMove);
    canvas?.removeEventListener('pointerup', onCanvasPointerUp);
    canvas?.removeEventListener('pointercancel', onCanvasPointerCancel);
    if (canvas && canvas.parentNode) canvas.parentNode.removeChild(canvas);
    if (progressEl.parentNode) progressEl.parentNode.removeChild(progressEl);
    stateStatus = (!gapSet && stateUrl) ? 'failed' : 'none';
    viewMode = gapSet ? 'missing' : 'default';
    syncUI();
    for (const rec of batchRecords) {
      disposeMaterialVariant(rec.ghostMaterial);
      disposeMaterialVariant(rec.seeMaterial);
      disposeMaterialVariant(rec.focusMaterial);
      disposeMaterialVariant(rec.tintMaterial);
      disposeMaterialVariant(rec.stoodMaterial);
      for (const mat of rec.sectionMaterials?.values() || []) disposeMaterialVariant(mat);
    }
    for (const mat of markedMaterials.values()) disposeMaterialVariant(mat);
    markedMaterials.clear();
    if (damagedMaterial) {
      disposeMaterialVariant(damagedMaterial);
      damagedMaterial = null;
    }
    disposeMaterialVariant(stripedMaterial);
    stripedMaterial = null;
    for (const lm of looseMeshes) {
      disposeMaterialVariant(lm.ghostMaterial);
      disposeMaterialVariant(lm.seeMaterial);
    }
    if (controls) controls.autoRotate = false;
    controls?.removeEventListener('change', requestDraw);
    canvas?.removeEventListener('wheel', onControlsStart);
    controls?.dispose();
    controls = null;
    envTex?.dispose();
    disposeOutline();
    renderer?.dispose();
    Object.assign(viewer, { stage: null, canvas: null, renderer: null, scene: null, camera: null, target: null, batches: [], instMap: new Map() });
    if (!fullView) {
      if (!stage.dataset.bmMedia) stage.querySelector(':scope > .bc-hero-picture')?.removeAttribute('hidden');
      stage.dispatchEvent(new CustomEvent('bm-model-failed', { bubbles: true }));
    }
  }

  try {
    if (!window.WebGLRenderingContext) throw new Error('WebGL unavailable');
    const w = stage.clientWidth || 320;
    const h = stage.clientHeight || Math.round((w * 11) / 16);
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(w, h, false);
    renderer.setClearColor(stageClearColor(), 1);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.NeutralToneMapping;
    renderer.toneMappingExposure = 1;
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    canvas = renderer.domElement;
    canvas.dataset.bwModel3d = '1';
    canvas.style.cssText = fullView
      ? 'display:block;width:100%;height:100%;touch-action:none;background:#fff;'
      : 'display:block;width:100%;height:auto;aspect-ratio:16/11;touch-action:pan-y;background:#fff;';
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
    if (fullView) {
      controls = new OrbitControls(camera, canvas);
      controls.enableDamping = false;
      controls.autoRotate = false;
      controls.autoRotateSpeed = FULL_SPIN_SPEED;
      controls.addEventListener('change', requestDraw);
      controls.addEventListener('start', () => { fittedView = null; });   // any drag, pan or dolly: a resize no longer refits
      renderer.domElement.addEventListener('wheel', onControlsStart, { passive: true });
    }
  } catch (err) {
    fallback(err);
    return;
  }

  function setSuspended(next) {
    if (disposed || next === suspended) return;
    suspended = next;
    if (suspended) {
      stopFilm({ redraw: false, sync: false });
      ended = false;
      syncUI();
      syncLoop();
    } else {
      onResize();
      syncUI();
      syncLoop();
    }
  }
  function onMediaChange(e) {
    if (disposed) return;
    setSuspended(e.detail?.media !== '3d');
  }
  function setBuild(on) {
    buildOn = on;
    ended = false;
    buildSwitch.setAttribute('aria-pressed', on ? 'true' : 'false');
    buildSwitch.setAttribute('aria-checked', on ? 'true' : 'false');
    if (buildNote) buildNote.hidden = !on;
    for (const shareBtn of document.querySelectorAll('[data-bm-build-share]')) shareBtn.hidden = !on;
    stateUrl = on ? buildSwitch.dataset.buildStateUrl || '' : stage.dataset.stateUrl || '';
    fetchSeq++;
    missingSet.clear();
    standInMap.clear();
    viewMode = 'default';
    activeLineKey = '';
    activeLineInstances.clear();
    activeLineInfo = null;
    stateStatus = stateUrl ? 'loading' : 'none';
    syncUI();
    applyBatchVisuals();
    if (shown) requestDraw();
    return refreshState().then(() => {
      if (disposed || buildOn !== on || !on || stateStatus !== 'ready') return;
      viewMode = 'missing';
      syncUI();
      applyBatchVisuals();
      if (shown) requestDraw();
    });
  }
  function onBuildClick() {
    if (suspended || playing) return;
    setBuild(!buildOn);
  }
  function onMissingClick() {
    if (buildOn) { setBuild(false).then(onMissingClick); return; }
    if (suspended || playing || stateStatus !== 'ready' || missingSet.size === 0) return;
    ended = false;
    viewMode = viewMode === 'default' ? 'missing' : 'default';      // a tapped line has the model pale too: the switch is on
    activeLineKey = '';
    activeLineInstances.clear();
    activeLineInfo = null;
    syncUI();
    applyBatchVisuals();
    if (shown) requestDraw();
  }
  function onSectionsClick() {
    if (!sectionsData || !sectionsSwitch) return;
    sectionsOn = !sectionsOn;
    sectionsSwitch.setAttribute('aria-checked', sectionsOn ? 'true' : 'false');
    sectionsSwitch.setAttribute('aria-pressed', sectionsOn ? 'true' : 'false');
    applyBatchVisuals();
    if (shown) requestDraw();
  }
  function getApartLabel(pos) {
    let el = apartLabels.get(pos);
    if (!el) {
      el = document.createElement('div');
      el.className = 'bm-apart-label';
      el.textContent = sectionsData.sections[pos]?.label || '';
      el.hidden = true;
      el.style.cssText = 'position:absolute;transform:translate(-50%,-100%);pointer-events:none;';
      stage.appendChild(el);
      apartLabels.set(pos, el);
    }
    return el;
  }
  function updateApartLabels() {
    if (!apartGroups.length || !camera) return;
    if (apartT < APART_LABEL_T) {      // no label shows below the threshold: skip the projecting and measuring
      for (const el of apartLabels.values()) if (!el.hidden) el.hidden = true;
      return;
    }
    const width = stage.clientWidth;
    const height = stage.clientHeight;
    if (!width || !height) return;
    const candidates = [];
    const proj = new THREE.Vector3();
    for (const g of apartGroups) {
      const el = getApartLabel(g.pos);
      const [ox, oy, oz] = g.offset;
      proj.set((g.min[0] + g.max[0]) / 2 + ox, (g.min[1] + g.max[1]) / 2 + oy, (g.min[2] + g.max[2]) / 2 + oz).project(camera);
      if (!Number.isFinite(proj.x) || !Number.isFinite(proj.y) || !Number.isFinite(proj.z) || proj.z > 1) {
        el.hidden = true;
        continue;
      }
      const x = ((proj.x + 1) / 2) * width;
      const y = ((1 - proj.y) / 2) * height;
      el.style.visibility = 'hidden';
      el.hidden = false;
      const w = el.offsetWidth;
      const h = el.offsetHeight;
      candidates.push({
        id: g.pos,
        el,
        x,
        y,
        label: { id: g.pos, x, y: y - h / 2, w, h, gap: sectionsData.sections[g.pos]?.status !== 'complete' },
      });
    }
    const shownIds = new Set(placeLabels({ labels: candidates.map(c => c.label), t: apartT }));
    for (const c of candidates) {
      if (shownIds.has(c.id)) {
        c.el.style.left = `${c.x}px`;
        c.el.style.top = `${c.y}px`;
        c.el.style.visibility = '';
        c.el.hidden = false;
      } else {
        c.el.hidden = true;
        c.el.style.visibility = '';
      }
    }
  }
  // a tap tests each mesh's bounding sphere first: grow it by the largest move so a moved section stays tappable
  function growApartSpheres(rec, extra) {
    const meshes = [rec.mesh];
    rec.mesh.parent?.children.forEach((c) => { if (c !== rec.mesh && c.userData?.bwRec === rec) meshes.push(c); });
    for (const mesh of meshes) {
      const sphere = mesh.boundingSphere;
      if (!sphere) continue;
      if (sphere.bwBaseRadius === undefined) sphere.bwBaseRadius = sphere.radius;
      sphere.radius = sphere.bwBaseRadius + extra;
    }
  }
  function applyApart() {
    if (!apartGroups.length) return;
    const offsets = apartOffsets({
      sections: apartGroups.map(g => ({ count: g.count, min: g.min, max: g.max })),
      radius,
      groundY: apartGroups[0].groundY,
      t: apartT,
    });
    const offsetByPos = new Map();
    let anyNonZero = false;
    for (let k = 0; k < apartGroups.length; k++) {
      const o = offsets[k] || [0, 0, 0];
      apartGroups[k].offset = o;
      offsetByPos.set(apartGroups[k].pos, o);
      if (o[0] !== 0 || o[1] !== 0 || o[2] !== 0) anyNonZero = true;
    }
    apartMoved = !(apartT === 0 || !anyNonZero);
    if (!apartMoved) {
      for (const rec of batchRecords) {
        if (rec.kind !== 'instanced') continue;
        rec.shownMatrices = rec.matrices;
        growApartSpheres(rec, 0);
      }
    } else {
      const p0 = new THREE.Vector3();
      const p1 = new THREE.Vector3();
      for (const rec of batchRecords) {
        if (rec.kind !== 'instanced') continue;
        const localByPos = new Map();
        let extra = 0;
        rec.shownMatrices = rec.matrices.map((m, i) => {
          const pos = i < rec.inst.length ? sectionsData.section_of[rec.inst[i]] : null;
          const o = offsetByPos.get(pos);
          if (!o || (o[0] === 0 && o[1] === 0 && o[2] === 0)) return m;
          let local = localByPos.get(pos);
          if (!local) {
            p0.set(0, 0, 0).applyMatrix4(rec.apartLocal);
            p1.set(o[0], o[1], o[2]).applyMatrix4(rec.apartLocal);
            local = p1.clone().sub(p0);
            localByPos.set(pos, local);
            extra = Math.max(extra, local.length());
          }
          const d = m.clone();
          d.elements[12] += local.x;
          d.elements[13] += local.y;
          d.elements[14] += local.z;
          return d;
        });
        growApartSpheres(rec, extra);
      }
    }
    updateApartLabels();
    applyBatchVisuals();
  }
  function onApartInput() {
    apartT = Number(apartRange.value) || 0;
    applyApart();
    if (shown) requestDraw();
  }
  function onRestChange(e) {
    const restId = e.currentTarget?.value;
    if (restId) setMissingRest(restId);
  }
  const previewToggles = Array.from(document.querySelectorAll('[data-bm-preview-toggle]'));
  const previewStage = document.querySelector('.bm-full-stage');
  previewStage?.removeAttribute('data-bm-preview');
  for (const toggle of previewToggles) {
    toggle.addEventListener('click', () => {
      const row = toggle.closest('[data-bm-preview-alt]');
      if (!row) return;
      if (toggle.getAttribute('aria-pressed') === 'true') {
        toggle.setAttribute('aria-pressed', 'false');
        previewStage?.removeAttribute('data-bm-preview');
        previewMap.clear();
        applyBatchVisuals();
        if (shown) requestDraw();
        return;
      }
      for (const other of previewToggles) other.setAttribute('aria-pressed', 'false');
      toggle.setAttribute('aria-pressed', 'true');
      const preview = previewStandInData(row.dataset.bmPreviewAlt);
      previewStage?.setAttribute('data-bm-preview', JSON.stringify(preview));
      previewMap.clear();
      for (const pos of preview.positions) previewMap.set(pos, preview.rgb);
      applyBatchVisuals();
      if (shown) requestDraw();
    });
  }
  missingSwitch?.addEventListener('click', onMissingClick, { once: false });
  sectionsSwitch?.addEventListener('click', onSectionsClick);
  buildSwitch?.addEventListener('click', onBuildClick);
  playBtn?.addEventListener('click', onPlayClick, { once: false });
  playAgainBtn?.addEventListener('click', onPlayAgainClick, { once: false });
  resetBtn?.addEventListener('click', onResetClick);
  zoomInBtn?.addEventListener('click', onZoomClick);
  zoomOutBtn?.addEventListener('click', onZoomClick);
  spinBtn?.addEventListener('click', onSpinClick);
  panBtn?.addEventListener('click', onPanClick);
  seeThroughBtn?.addEventListener('click', onSeeThroughClick);
  keysBtn?.addEventListener('click', onKeysClick);
  for (const btn of cameraBtns) btn.addEventListener('click', onCameraClick);
  if (fullscreenBtn && canFullscreen) {
    fullscreenBtn.hidden = false;
    fullscreenBtn.addEventListener('click', onFullscreenClick);
    document.addEventListener('fullscreenchange', onFullscreenChange);
  }
  for (const btn of saveButtons) btn.addEventListener('click', onSaveClick, { once: false });
  document.addEventListener('click', onDocClick);
  for (const radio of restRadios) radio.addEventListener('change', onRestChange);
  stage.addEventListener('bm-media', onMediaChange);
  if (fullView) document.addEventListener('keydown', onFullKeydown);
  syncColourUI();
  const initialStatePromise = (!gapSet && stateUrl) ? refreshState() : Promise.resolve();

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
            const rec = {
              kind: 'instanced', inst, mesh: obj, origMaterial: obj.material, origCount: obj.count,
              stepEnd, localUp: null, matrices, colors, ghostMesh: null, ghostMaterial: null, seeMesh: null, seeMaterial: null, focusMesh: null, focusMaterial: null, markedMesh: null, markedMaterial: null, markedColour: '', damagedMesh: null, damagedMaterial: null, stoodMesh: null, stoodMaterial: null, tintMesh: null, tintMaterial: null,
            };
            obj.userData.bwRec = rec;
            batchRecords.push(rec);
          } else {
            const rec = {
              kind: 'single', inst, mesh: obj, origMaterial: obj.material, origPos: obj.position.clone(),
              stepEnd, localUp: null, ghostMaterial: null, seeMaterial: null, focusMaterial: null, markedMaterial: null, markedColour: '', damagedMaterial: null, stoodMaterial: null,
            };
            obj.userData.bwRec = rec;
            batchRecords.push(rec);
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
              mesh: child, origMaterial: child.material, ghostMaterial: null, seeMaterial: null, stepEnd,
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
      let fitBox = box;
      if (shownSet) {
        const shownBox = computeShownBox(batchRecords, shownSet);
        if (!shownBox.isEmpty() && [...shownBox.min.toArray(), ...shownBox.max.toArray()].every(Number.isFinite)) {
          fitBox = shownBox;
        }
      }
      const center = fitBox.getCenter(new THREE.Vector3());
      radius = Math.max(fitBox.getBoundingSphere(new THREE.Sphere()).radius, 0.001);
      dropHeight = radius * 0.35;
      centre = center;
      fitBounds = { min: fitBox.min.toArray(), max: fitBox.max.toArray() };
      target = fullView ? center.clone() : new THREE.Vector3(center.x, center.y - radius * 0.06, center.z);
      for (const rec of batchRecords) {
        if (rec.kind === 'instanced') rec.shownMatrices = rec.matrices;
      }
      if (apartRange && sectionsData && sectionsData.sections.length > 0) {
        const secBoxes = sectionsData.sections.map(() => ({ count: 0, box: new THREE.Box3() }));
        const instBox = new THREE.Box3();
        const worldMat = new THREE.Matrix4();
        for (const rec of batchRecords) {
          // Single records do not move.
          if (rec.kind !== 'instanced') continue;
          rec.apartLocal = rec.mesh.matrixWorld.clone().invert();
          if (!rec.mesh.geometry.boundingBox) rec.mesh.geometry.computeBoundingBox();
          const geomBox = rec.mesh.geometry.boundingBox;
          if (!geomBox || geomBox.isEmpty()) continue;
          for (let i = 0; i < rec.inst.length && i < rec.matrices.length; i++) {
            const pos = sectionsData.section_of[rec.inst[i]];
            if (!Number.isInteger(pos) || pos < 0 || pos >= secBoxes.length) continue;
            worldMat.multiplyMatrices(rec.mesh.matrixWorld, rec.matrices[i]);
            instBox.copy(geomBox).applyMatrix4(worldMat);
            secBoxes[pos].box.union(instBox);
            secBoxes[pos].count++;
          }
        }
        apartGroups = secBoxes
          .map((s, pos) => (s.count > 0 ? { pos, count: s.count, min: s.box.min.toArray(), max: s.box.max.toArray(), offset: [0, 0, 0], groundY: fitBox.min.y } : null))
          .filter(Boolean);
      }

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
      ground.position.set(center.x, fitBox.min.y - radius * 0.002, center.z);
      ground.receiveShadow = true;
      scene.add(ground);

      setViewerStepHold = setStepHold;
      if (stepHold) setStepHold(stepHold.built, stepHold.focus, stepHold.highlight);
      applyBatchVisuals();
      drawFrame();
      shown = true;
      scheduleStill();
      if (fullControlsEl) fullControlsEl.hidden = false;
      tabVisible = document.visibilityState !== 'hidden';
      reducedMotion = Boolean(motionQuery && motionQuery.matches);
      stage.appendChild(canvas);
      stage.appendChild(progressEl);
      if (!fullView) {
        if (stage.dataset.bmMedia) stage.dispatchEvent(new CustomEvent('bm-model-ready', { bubbles: true }));
        else stage.querySelector(':scope > .bc-hero-picture')?.setAttribute('hidden', '');
      }
      syncUI();
      Object.assign(viewer, { stage, canvas, renderer, scene, camera, target, batches, instMap });
      activeCapture = { stage, renderStill, stateSettled: () => { if (refreshTimer) { clearTimeout(refreshTimer); refreshTimer = 0; return refreshState(); } return statePromise; }, retryFailedState: () => { if (stateStatus === 'failed') { clearTimeout(refreshTimer); refreshTimer = 0; refreshState(); } } };

      if (!fullView) {
        canvas.addEventListener('pointerdown', onPointerDown);
        canvas.addEventListener('pointermove', onPointerMove);
        canvas.addEventListener('pointerup', onPointerEnd);
        canvas.addEventListener('pointercancel', onPointerEnd);
      } else {
        canvas.addEventListener('pointerdown', onCanvasPointerDown);
        canvas.addEventListener('pointermove', onCanvasPointerMove);
        canvas.addEventListener('pointerup', onCanvasPointerUp);
        canvas.addEventListener('pointercancel', onCanvasPointerCancel);
        partCloseBtn?.addEventListener('click', closePartPanel);
        apartRange?.addEventListener('input', onApartInput);
        if (apartGroups.length && Number(apartRange?.value)) {      // the slider was moved while the model loaded
          apartT = Number(apartRange.value) || 0;
          applyApart();
        }
      }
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
      if (!gapSet && stateUrl && rootEl && window.MutationObserver) {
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

function isEditableTarget(el) {
  return Boolean(el && ((el.tagName && /^(INPUT|TEXTAREA|SELECT)$/i.test(el.tagName)) || el.isContentEditable));
}

function initStepsTab(stage) {
  const rawSteps = stage.dataset.bmSteps;
  if (!rawSteps) return;
  let steps;
  try {
    steps = JSON.parse(rawSteps);
  } catch (_) {
    return;
  }
  if (!Array.isArray(steps) || steps.length === 0) return;
  const panel = document.querySelector('.bm-steps-panel');
  if (!panel) return;

  const total = steps.length;
  const controls = panel.querySelector('.bm-steps-controls');
  const form = panel.querySelector('.bm-steps-form');
  const input = form?.querySelector('input[name="step"]') || null;
  const sectionEls = Array.from(panel.querySelectorAll('[data-bm-step-panel]'));
  const cellEls = Array.from(panel.querySelectorAll('[data-bm-strip-cell]'));
  let current = clampIndex(Number(stage.dataset.bmStepCurrent), total);
  const highlight = highlightPositions(stage.dataset.highlight);

  function stepUrl(index) {
    const u = new URL(window.location.href);
    u.searchParams.set('step', String(index + 1));
    return u.pathname + u.search + u.hash;
  }

  function applyStepHold(hold) {
    stepHold = hold;
    setViewerStepHold?.(hold.built, hold.focus, hold.highlight);
  }

  function syncNavLink(attr, wanted, label, targetIndex, insertRef) {
    if (!controls) return;
    let link = controls.querySelector(`[${attr}]`);
    if (wanted) {
      if (!link) {
        link = document.createElement('a');
        link.className = 'bm-steps-nav';
        link.setAttribute(attr, '');
        link.textContent = label;
        controls.insertBefore(link, insertRef);
      }
      link.href = stepUrl(targetIndex);
    } else if (link) {
      link.remove();
    }
  }

  function syncNav() {
    syncNavLink('data-bm-step-prev', current > 0, 'Back', current - 1, form || null);
    syncNavLink('data-bm-step-next', current < total - 1, 'Next', current + 1, form ? form.nextSibling : null);
    const showAll = controls?.querySelector('[data-bm-show-all]');
    if (showAll) {
      const target = new URL(showAll.href, location.href);
      target.searchParams.set('step', String(current + 1));
      showAll.href = target.pathname + target.search;
    }
  }

  function render() {
    stage.dataset.bmStepCurrent = String(current);
    for (const el of sectionEls) {
      const idx = el.dataset.bmStepIndex;
      el.hidden = idx == null || idx === '' || Number(idx) !== current;
    }
    const states = stripStates(steps, current);
    for (let i = 0; i < cellEls.length; i++) {
      const cell = cellEls[i];
      if (states[i] !== undefined) cell.dataset.state = states[i];
      if (i === current) cell.setAttribute('aria-current', 'step');
      else cell.removeAttribute('aria-current');
    }
    if (input) input.value = String(current + 1);
    syncNav();
    applyStepHold({ ...holdSets(steps, current), highlight });
  }

  function go(index) {
    current = clampIndex(index, total);
    render();
    history.replaceState(history.state, '', stepUrl(current));
  }

  panel.addEventListener('click', e => {
    if (e.button !== 0 || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return;
    const prev = e.target.closest?.('[data-bm-step-prev]');
    if (prev && panel.contains(prev)) {
      e.preventDefault();
      go(current - 1);
      return;
    }
    const next = e.target.closest?.('[data-bm-step-next]');
    if (next && panel.contains(next)) {
      e.preventDefault();
      go(current + 1);
      return;
    }
    const cell = e.target.closest?.('[data-bm-strip-cell]');
    if (cell && panel.contains(cell)) {
      const idx = cellEls.indexOf(cell);
      if (idx >= 0) {
        e.preventDefault();
        go(idx);
      }
    }
  });

  form?.addEventListener('submit', e => {
    e.preventDefault();
    if (!input) return;
    go(clampIndex(Number(input.value) - 1, total));
  });

  document.addEventListener('keydown', event => {
    if (event.defaultPrevented || event.ctrlKey || event.altKey || event.metaKey || typeof event.key !== 'string') return;
    if (isEditableTarget(event.target) || isEditableTarget(document.activeElement)) return;
    const delta = stepFromKey(event.key);
    if (delta === 0) return;
    event.preventDefault();
    go(current + delta);
  });

  render();
}

function init() {
  const stage = document.querySelector('.bm-stage[data-model-url]');
  if (!stage) return;
  initStepsTab(stage);
  if (document.readyState === 'complete') start(stage);
  else window.addEventListener('load', () => start(stage), { once: true });
}

document.addEventListener('click', e => {
  const btn = e.target.closest?.('[data-bm-share]');
  if (!btn || sharing) return;
  onShareClick(btn);
});

init();
