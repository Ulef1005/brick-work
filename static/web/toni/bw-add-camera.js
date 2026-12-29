/* Scan with the camera (#2006): reads barcodes live or from a photo. The picture never leaves the browser; only the digits
   go to the list, through window.BrickAdd.scan.session (bw-add-scan.js), which exists only where scanning is allowed.
   All server text is inserted with textContent. */
(() => {
 'use strict';
 const api = window.BrickAdd?.scan;
 const session = api?.session;
 const req = window.BrickRequest;
 if (!session || !req) return;
 const {root} = api;
 const {el} = req;
 const slot = root.querySelector('[data-scan-camera-slot]');
 if (!slot) return;
 const addresses = {module: slot.dataset.camModule, reader: slot.dataset.camReader, wasm: slot.dataset.camWasm};

 const FORMATS = ['EAN13', 'UPCA'];
 // One read misses a code that the next one finds, so each picture gets several, until one succeeds. `most`: longest side in pixels;
 // `middle`: only the half with the guide, in full sharpness; `diagonal`: turned by 45°, which the reader cannot do itself.
 const LIVE_TRIES = [{most: 1280, middle: true}, {most: 1280}, {most: 1280, binarizer: 'FixedThreshold'}];
 const PHOTO_TRIES = [{most: 2000}, {most: 1280}, {most: 4032}, {most: 2000, binarizer: 'FixedThreshold'}, {most: 2000, diagonal: true}, {most: 1280, diagonal: true}];
 const NEXT_FRAME_MS = 150;
 const LEFT_VIEW_MS = 1500;
 const DENIED = 'The camera is not allowed for this page. Allow it in your browser, or take a photo.';
 const INSECURE = 'Your browser allows the live camera only on a secure address (https). Take a photo of the barcode instead.';
 const NO_CAMERA = 'No camera found. Take a photo of the barcode instead.';
 const NO_CODE = 'No barcode found in the photo. Try again closer and with more light.';
 const NO_READER = 'The barcode reader could not be loaded. Check your connection and try again.';
 const ICONS = {
  camera: 'M4 8h3l2-3h6l2 3h3v11H4zM12 10a3.5 3.5 0 1 0 0 7a3.5 3.5 0 0 0 0-7z',
  close: 'M6 6l12 12M18 6L6 18',
  info: 'M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18zM12 11v5M12 8h.01',
  warn: 'M12 3L2 20h20zM12 9v5M12 17h.01',
  guide: 'M68 90V64h26M252 90V64h-26M68 150v26h26M252 150v26h-26',
 };

 const icon = (name, className = 'bw-scan-icon', box = '0 0 24 24') => {
  if (!document.createElementNS) return el('span', undefined, className);
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('class', className);
  svg.setAttribute('viewBox', box);
  svg.setAttribute('aria-hidden', 'true');
  const line = document.createElementNS(ns, 'path');
  line.setAttribute('d', ICONS[name]);
  svg.append(line);
  return svg;
 };

 const button = (label, className, onClick) => {
  const node = el('button', label, className);
  node.type = 'button';
  node.addEventListener('click', onClick);
  return node;
 };

 let open = false;
 let run = 0;          // goes up whenever the camera stops: what was started before is ignored
 let live = false;
 let stream = null;
 let timer = null;
 let notice = null;    // {text, action, again} of the box shown without a live view
 let base = null;      // the box to return to after a photo was read
 let line = null;      // {id, alert} of the last counted code
 let counted = false;
 let picking = false;  // the phone's photo picker is open: it hides the page
 const seen = new Map();      // code -> time of its last read

 const openButton = button(undefined, 'button bw-cam-use', () => openPanel());
 openButton.append(icon('camera'), el('span', 'Use the camera'));
 const openRow = el('div', undefined, 'bw-cam-open');
 openRow.append(openButton);

 const panel = el('section', undefined, 'bw-cam');
 panel.hidden = true;
 const head = el('div', undefined, 'bw-cam-head');
 const closeButton = button(undefined, 'bw-cam-close', () => close(true));
 closeButton.setAttribute('aria-label', 'Close');
 closeButton.append(icon('close'));
 head.append(el('h2', 'Scan with the camera'), closeButton);

 const finder = el('div', undefined, 'bw-cam-finder');
 const video = document.createElement('video');
 ['playsinline', 'muted', 'autoplay'].forEach(name => video.setAttribute(name, ''));
 video.playsInline = true;
 video.muted = true;
 video.autoplay = true;
 const guide = icon('guide', 'bw-cam-guide', '0 0 320 240');
 guide.setAttribute('aria-hidden', 'true');
 finder.append(video, guide);
 const hint = el('p', 'Hold the barcode inside the frame');

 const box = el('div', undefined, 'bw-cam-msg');
 const boxText = el('p');
 boxText.setAttribute('role', 'status');
 const boxIcons = {info: icon('info'), warn: icon('warn')};      // a photo without a code is no fault (frame 261 d)
 box.append(boxIcons.warn, boxText);

 // The line is never display:none, so that a screen reader notices its first text.
 const last = el('div', undefined, 'bw-cam-last bw-cam-none');
 const pictureSlot = el('span', undefined, 'bw-cam-pic');
 const text = el('span', undefined, 'bw-cam-text');
 text.setAttribute('role', 'status');
 text.setAttribute('aria-live', 'polite');
 const undoButton = button('Undo', 'button bw-cam-undo', () => {
  if (!line) return;
  const {id} = line;
  line = null;      // before the list is drawn again
  session.undo(id);
  draw();
  (done.hidden ? closeButton : done).focus();
 });
 last.append(pictureSlot, text, undoButton);

 const action = button('Take a photo', 'button bw-cam-action', () => notice?.again ? notice.again() : takePhoto());
 const actions = el('div', undefined, 'bw-cam-act');
 actions.append(action);
 const done = button('Done', 'button primary bw-cam-done', () => close(true));
 const file = el('input');
 file.type = 'file';
 file.setAttribute('accept', 'image/*');
 file.setAttribute('capture', 'environment');
 file.setAttribute('data-cam-file', '');
 file.hidden = true;
 panel.append(head, finder, hint, box, last, actions, done, el('p', 'The picture stays on your device.', 'bw-cam-priv'), file);
 slot.append(openRow, panel);
 slot.hidden = false;

 let pictureKey = '';
 const drawPicture = row => {
  const key = row ? JSON.stringify([row.pending, row.picture, row.item_id, row.number]) : '';
  if (key === pictureKey) return;
  pictureKey = key;
  if (!row) { pictureSlot.replaceChildren(); return; }
  let node;
  if (row.pending) node = el('span', 'No image', 'bw-add-picture bw-add-no-image');
  else {
   node = api.picture({image: row.picture, item_id: row.item_id, name: row.name, label: row.number, number: row.number, unknown: row.unknown});
   if (!row.picture) node.textContent = 'No image';
  }
  pictureSlot.replaceChildren(node);
 };

 const lineText = row => {
  if (line.alert) return line.alert;
  if (row.pending) return `Looking up ${row.lookup || row.code}`;
  if (row.sentence) return row.sentence;
  const title = [row.number, row.name !== row.number ? row.name : ''].filter(Boolean).join(' ');
  return `${title} · ${row.notice || 'added to the list'}`;
 };

 const draw = () => {
  if (!open) return;
  finder.hidden = !live;
  hint.hidden = !live;
  box.hidden = live || !notice;
  actions.hidden = live || !notice;
  const message = !live && notice ? notice.text : '';
  if (boxText.textContent !== message) boxText.textContent = message;
  // Only the icon is changed: a text put in again would be announced again.
  const boxIcon = message === NO_CODE ? boxIcons.info : boxIcons.warn;
  if (message && box.children[0] !== boxIcon) box.children[0].replaceWith(boxIcon);
  action.textContent = notice?.action || 'Take a photo';
  const n = session.count();
  done.textContent = n ? `Done · ${n} ${n === 1 ? 'set' : 'sets'}` : 'Done';
  done.hidden = !(live || counted);
  const row = line ? session.row(line.id) : null;
  if (line && !row && !line.alert) line = null;
  const words = line ? lineText(row) : '';
  if (text.textContent !== words) text.textContent = words;      // the same words are not announced again
  last.classList.toggle('bw-cam-none', !line);
  const shown = line?.alert ? null : row;      // an alert is about the key or the code, not about a row
  undoButton.hidden = !shown;
  pictureSlot.hidden = !shown;
  drawPicture(shown);
 };

 const show = next => {
  notice = next;
  draw();
 };

 // Only digits go on; a UPC comes from the reader as 13 digits with a 0 in front.
 const digits = found => {
  const code = String(found?.text || '');
  if (!/^[0-9]+$/.test(code)) return '';
  return /^0[0-9]{12}$/.test(code) ? code.slice(1) : code;
 };

 const count = code => {
  const id = session.scan(code);
  if (id == null) return;
  counted = true;
  line = {id, alert: ''};
  draw();
 };

 // A code counts once while it is held in view.
 const held = code => {
  const now = Date.now(), before = seen.get(code);
  seen.set(code, now);
  if (before === undefined || now - before >= LEFT_VIEW_MS) count(code);
 };

 let tries = 0;        // a failed import() of one address can stay failed, so each new try has its own
 let library = null;
 let loaded = false;
 const address = url => tries ? `${url}${url.includes('?') ? '&' : '?'}retry=${tries}` : url;
 const notLoaded = () => {
  tries += 1;
  library = null;
  return {load: true};
 };

 const canvas = document.createElement('canvas');
 const readImage = async (source, fullWidth, fullHeight, {most, middle = false, diagonal = false, binarizer}) => {
  if (!library) {
   const importer = api.importModule || (url => import(url));
   try { library = await importer(address(addresses.module)); } catch (_) { throw notLoaded(); }
  }
  const width = middle ? fullWidth / 2 : fullWidth, height = middle ? fullHeight / 2 : fullHeight;
  const scale = Math.min(1, most / Math.max(width, height));
  const w = Math.max(1, Math.round(width * scale)), h = Math.max(1, Math.round(height * scale));
  canvas.width = diagonal ? Math.ceil((w + h) * Math.SQRT1_2) : w;      // sets the canvas back, its turn too
  canvas.height = diagonal ? canvas.width : h;
  const pen = canvas.getContext('2d');
  if (diagonal) {
   pen.translate(canvas.width / 2, canvas.height / 2);
   pen.rotate(Math.PI / 4);
   pen.translate(-w / 2, -h / 2);
  }
  pen.drawImage(source, (fullWidth - width) / 2, (fullHeight - height) / 2, width, height, 0, 0, w, h);
  let found;
  try {
   found = await library.readBarcode(canvas, FORMATS, {reader: address(addresses.reader), wasm: address(addresses.wasm), binarizer});
  } catch (error) {
   throw loaded ? error : notLoaded();
  }
  loaded = true;
  return found;
 };

 // The first code that one of the tries finds. Never two pictures at once: they share the canvas.
 let previous = Promise.resolve();
 const inTurn = job => {
  const next = previous.then(job);
  previous = next.catch(() => {});
  return next;
 };

 const readCode = (mine, tries, source, width, height) => inTurn(async () => {
  for (const one of tries) {
   if (mine !== run) return '';
   let code = '';
   try { code = digits(await readImage(source, width, height, one)); }
   catch (error) { if (error?.load) throw error; }      // too large for this phone's memory: the next try is smaller
   if (code) return code;
  }
  return '';
 });

 const stopCamera = () => {
  run += 1;
  live = false;
  clearTimeout(timer);
  timer = null;
  stream?.getTracks().forEach(track => track.stop());
  stream = null;
  video.srcObject = null;
 };

 const schedule = mine => {
  timer = setTimeout(() => readFrame(mine), NEXT_FRAME_MS);
 };

 const readFrame = async mine => {
  if (mine !== run) return;
  if (!video.videoWidth) { schedule(mine); return; }
  let code = '';
  try {
   code = await readCode(mine, LIVE_TRIES, video, video.videoWidth, video.videoHeight);
  } catch (error) {
   if (mine !== run) return;
   if (error?.load) {
    stopCamera();
    show({text: NO_READER, action: 'Try again', again: startLive});
    return;
   }
  }
  if (mine !== run) return;
  if (code) held(code);
  schedule(mine);
 };

 const startLive = async () => {
  stopCamera();
  const mine = run;
  if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
   base = {text: INSECURE};
   show(base);
   return;
  }
  live = true;
  show(null);
  let got;
  try {
   got = await navigator.mediaDevices.getUserMedia({video: {facingMode: 'environment', width: {ideal: 1920}}, audio: false});
  } catch (error) {
   if (mine !== run) return;
   live = false;
   base = {text: error?.name === 'NotAllowedError' || error?.name === 'SecurityError' ? DENIED : NO_CAMERA};
   show(base);
   return;
  }
  if (mine !== run) {      // allowed after the panel was closed
   got.getTracks().forEach(track => track.stop());
   return;
  }
  stream = got;
  video.srcObject = got;
  video.play?.()?.catch?.(() => {});
  schedule(mine);
 };

 const decode = async blob => {
  if (window.createImageBitmap) {
   try {
    const bitmap = await window.createImageBitmap(blob, {imageOrientation: 'from-image'});
    return {source: bitmap, width: bitmap.width, height: bitmap.height, release: () => bitmap.close?.()};
   } catch (_) {}      // the Image below may still read it
  }
  const url = window.URL.createObjectURL(blob);
  const release = () => window.URL.revokeObjectURL(url);
  try {
   const image = new window.Image();
   await new Promise((resolve, reject) => {
    image.onload = resolve;
    image.onerror = reject;
    image.src = url;
   });
   return {source: image, width: image.naturalWidth, height: image.naturalHeight, release};
  } catch (error) {
   release();
   throw error;
  }
 };

 const readPhoto = async blob => {
  const mine = run;
  let picture = null, code = '';
  try {
   picture = await decode(blob);
   if (mine === run && picture.width && picture.height) {
    code = await readCode(mine, PHOTO_TRIES, picture.source, picture.width, picture.height);
   }
  } catch (error) {
   if (mine === run && error?.load) {
    show({text: NO_READER, action: 'Try again', again: () => { show(base); readPhoto(blob); }});
    return;
   }
  } finally {
   picture?.release();
  }
  if (mine !== run) return;
  if (!code) { show({text: NO_CODE}); return; }
  notice = base;
  count(code);      // a photo always counts
 };

 const takePhoto = () => {
  picking = true;
  file.value = '';
  file.click();
 };
 file.addEventListener('change', () => {
  picking = false;
  const chosen = file.files?.[0];
  file.value = '';      // the same photo can be chosen again
  if (chosen && open) readPhoto(chosen);
 });
 file.addEventListener('cancel', () => { picking = false; });

 const openPanel = () => {
  open = true;
  line = null;
  notice = null;
  base = null;
  counted = false;
  openRow.hidden = true;
  panel.hidden = false;
  closeButton.focus();
  startLive();
 };

 const close = refocus => {
  if (!open) return;
  open = false;
  picking = false;
  line = null;
  stopCamera();
  panel.hidden = true;
  openRow.hidden = false;
  if (refocus) openButton.focus();
 };

 session.onChange((alert, id) => {
  if (alert && line && line.id === id) line.alert = alert;
  draw();
 });
 session.onReview(() => close(false));
 // What the line says is not said a second time by the list.
 session.setSpoken(id => open && line?.id === id);
 root.querySelectorAll('input[name="mode"]').forEach(radio => radio.addEventListener('change', () => {
  if (radio.checked && radio.value !== 'scan') close(false);
 }));
 window.addEventListener('pagehide', () => close(false));
 document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'hidden' && !picking) close(false);
 });
})();
