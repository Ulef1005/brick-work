"""RED real-browser tests for 3D viewer controls and pictures (#1699)."""
import base64
from contextlib import closing
import gzip
import io
import json
from pathlib import Path
import struct
import subprocess

from PIL import Image

from brickwork.core import models3d
from brickwork.core.connect import connect
from brickwork.core.media import media_root
from tests import rendered
from tests.app4 import app4, coll, pair, world  # noqa: F401
from tests.test_model3d_standin_browser import (
    _Proxy,
    _brick_line,
    _paint_white_blue,  # noqa: F401
    _setup_model,
    _shots_dir,
)
from tests.web_fixtures import logged_in

pytestmark = rendered.group
SCRIPT = Path(__file__).resolve().parent / 'toni_model3d_controls_browser.cjs'

_IMPORT_VIEWER_JS = """
const _bwSrc = (document.querySelector('script[src*="bw-model3d.js"]') || {}).src
  || (performance.getEntriesByType('resource').find(e => e.name.includes('bw-model3d.js?')) || {}).name
  || (performance.getEntriesByType('resource').find(e => e.name.includes('bw-model3d.js')) || {}).name;
if (!_bwSrc) throw new Error('bw-model3d.js URL not found');
const m = await import(_bwSrc);
if (!m || !m.viewer || !m.viewer.camera) throw new Error('viewer camera not ready');
"""

_VIEWER_READY_JS = """(async () => {
  const src = (document.querySelector('script[src*="bw-model3d.js"]') || {}).src
    || (performance.getEntriesByType('resource').find(e => e.name.includes('bw-model3d.js?')) || {}).name
    || (performance.getEntriesByType('resource').find(e => e.name.includes('bw-model3d.js')) || {}).name;
  if (!src) return false;
  const m = await import(src);
  return Boolean(m && m.viewer && m.viewer.camera && m.viewer.scene && m.viewer.target);
})()"""

_DISTANCE_JS = f"""(async () => {{
  {_IMPORT_VIEWER_JS}
  return m.viewer.camera.position.distanceTo(m.viewer.target);
}})()"""

_CAMERA_POS_JS = f"""(async () => {{
  {_IMPORT_VIEWER_JS}
  const p = m.viewer.camera.position;
  return [p.x, p.y, p.z];
}})()"""

_SAVE_CAM_JS = f"""(async () => {{
  {_IMPORT_VIEWER_JS}
  const p = m.viewer.camera.position;
  window.__bwCam0 = [p.x, p.y, p.z];
  return window.__bwCam0;
}})()"""

_CAMERA_MOVED_JS = f"""(async () => {{
  {_IMPORT_VIEWER_JS}
  const p = m.viewer.camera.position;
  const p0 = window.__bwCam0;
  if (!p0) return false;
  const d = Math.max(1e-6, p.distanceTo(m.viewer.target));
  return Math.hypot(p.x - p0[0], p.y - p0[1], p.z - p0[2]) > d * 1e-4;
}})()"""

_PLAY_STATE_JS = """(() => {
  const isVisible = el => {
    if (!el || el.hidden || el.closest('[hidden]')) return false;
    const st = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return st.display !== 'none' && st.visibility !== 'hidden' && Number(st.opacity) !== 0 && r.width > 0 && r.height > 0;
  };
  const play = document.querySelector('[data-bm-play]');
  const label = document.querySelector('[data-bm-stage-label]');
  const playAgain = document.querySelector('[data-bm-play-again]');
  const saves = Array.from(document.querySelectorAll('[data-bm-save]'));
  return {
    playExists: Boolean(play),
    playHidden: play ? play.hidden : null,
    playVisible: isVisible(play),
    playAgainVisible: isVisible(playAgain),
    saveVisibleCount: saves.filter(isVisible).length,
    labelHidden: label ? label.hidden : null,
    labelText: label ? label.textContent.trim() : '',
  };
})()"""

_BLOB_TO_B64_JS = """const _blobToB64 = blob => new Promise((resolve, reject) => {
  const reader = new FileReader();
  reader.onload = () => {
    const s = String(reader.result || '');
    const i = s.indexOf(',');
    resolve(i >= 0 ? s.slice(i + 1) : s);
  };
  reader.onerror = () => reject(reader.error || new Error('FileReader failed'));
  reader.readAsDataURL(blob);
});"""

_CAPTURE_MISSING_JS = f"""(async () => {{
  {_IMPORT_VIEWER_JS}
  {_BLOB_TO_B64_JS}
  const blob = await m.capturePicture({{width: 600, height: 600, look: 'missing', card: null}});
  return await _blobToB64(blob);
}})()"""


def _capture_js(look):
    return f"""(async () => {{
  {_IMPORT_VIEWER_JS}
  {_BLOB_TO_B64_JS}
  const blob = await m.capturePicture({{width: 600, height: 600, look: {json.dumps(look)}, card: null}});
  return await _blobToB64(blob);
}})()"""

_COUNT_APART_JS = fr"""(async () => {{
  {_IMPORT_VIEWER_JS}
  const scene = m.viewer.scene;
  const isVisible = node => {{
    let cur = node;
    while (cur) {{
      if (cur.visible === false) return false;
      if (cur === scene) break;
      cur = cur.parent;
    }}
    return true;
  }};
  let edgeCount = 0;
  let looseMeshes = 0;
  scene.traverse(obj => {{
    if (/^edge-\d+$/.test(obj.name)) {{
      obj.traverse(child => {{
        if (!child.geometry || !isVisible(child)) return;
        const dr = child.geometry.drawRange ? child.geometry.drawRange.count : Infinity;
        if (dr === 0) return;
        if (Number.isFinite(dr)) {{
          edgeCount += dr;
        }} else {{
          const idx = child.geometry.index;
          const pos = child.geometry.attributes && child.geometry.attributes.position;
          edgeCount += idx ? idx.count : (pos ? pos.count : 0);
        }}
      }});
    }}
    if (/^loose-\d+$/.test(obj.name)) {{
      obj.traverse(child => {{
        if (!child.isMesh || !isVisible(child)) return;
        const dr = child.geometry && child.geometry.drawRange ? child.geometry.drawRange.count : Infinity;
        if (dr === 0) return;
        looseMeshes += 1;
      }});
    }}
  }});
  return {{edgeCount, looseMeshes}};
}})()"""

_CANVAS_AND_SHARE_JS = """(() => {
  if (document.readyState !== 'complete') return false;
  const c = document.querySelector('canvas[data-bw-model3d]');
  const b = document.querySelector('[data-bm-share]');
  if (!c || !b) return false;
  const r = c.getBoundingClientRect();
  const st = getComputedStyle(c);
  return st.display !== 'none' && st.visibility !== 'hidden' && Number(st.opacity) !== 0 && r.width >= 10 && r.height >= 10;
})()"""

_BM_STATE_FAILED_JS = "((document.getElementById('bw-collection') || {}).dataset || {}).bmState === 'failed'"

_SHARE_OUTCOME_JS = """(() => {
  const dialogOpen = Boolean(document.querySelector('dialog.bm-share-dialog[open]'));
  const labelEl = document.querySelector('[data-bm-share] span[data-bm-label]');
  const label = labelEl ? labelEl.textContent.trim() : '';
  if (dialogOpen || label.startsWith('Saving failed')) {
    window.__bwShareOutcome = {dialogOpen, label};
    return true;
  }
  return false;
})()"""

_SHARE_IMG_READY_JS = """(() => {
  const img = document.querySelector('dialog.bm-share-dialog[open] .bm-share-dialog-pictures img');
  return Boolean(img && img.src && img.src.startsWith('blob:') && img.complete && img.naturalWidth > 0);
})()"""

_FETCH_SHARE_IMG_B64_JS = f"""(async () => {{
  {_BLOB_TO_B64_JS}
  const img = document.querySelector('dialog.bm-share-dialog[open] .bm-share-dialog-pictures img');
  if (!img || !img.src) throw new Error('share dialog image missing');
  const blob = await (await fetch(img.src)).blob();
  return await _blobToB64(blob);
}})()"""

_INSTALL_SAVE_HOOK_JS = """(() => {
  for (const name of ['canShare', 'share']) {
    Object.defineProperty(navigator, name, {value: undefined, configurable: true, writable: true});
  }
  window.__bwSavedBlob = null;
  const origCreate = URL.__bwOrigCreateObjectURL || URL.createObjectURL.bind(URL);
  URL.__bwOrigCreateObjectURL = origCreate;
  URL.createObjectURL = function(blob) {
    if (blob instanceof Blob && (!blob.type || blob.type.startsWith('image/'))) {
      window.__bwSavedBlob = blob;
    }
    return origCreate(blob);
  };
})()"""

_READ_SAVED_BLOB_JS = f"""(async () => {{
  {_BLOB_TO_B64_JS}
  if (!window.__bwSavedBlob) throw new Error('saved blob missing');
  return await _blobToB64(window.__bwSavedBlob);
}})()"""

_LIVE_VIEW_STATE_JS = f"""(async () => {{
  {_IMPORT_VIEWER_JS}
  const slider = document.querySelector('input[data-bm-apart]');
  const seeThrough = document.querySelector('[data-bm-see-through]');
  const pos = m.viewer.camera.position;
  const target = m.viewer.target;
  return {{
    slider: slider ? slider.value : null,
    seeThroughPressed: seeThrough ? seeThrough.getAttribute('aria-pressed') : null,
    dy: pos.y - target.y,
    distance: pos.distanceTo(target),
  }};
}})()"""


def _save_visible_js(selector):
    return f"""(() => {{
      const el = document.querySelector({json.dumps(selector)});
      if (!el || el.disabled || el.hidden || el.getAttribute('aria-disabled') === 'true' || el.closest('[hidden]')) return false;
      const st = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      return st.display !== 'none' && st.visibility !== 'hidden' && Number(st.opacity) !== 0 && r.width > 0 && r.height > 0;
    }})()"""


def _stub_sections(monkeypatch):
    monkeypatch.setattr(
        models3d,
        'sections',
        lambda db, model_id, copy_id=None: {
            'model_id': model_id,
            'copy_id': copy_id,
            'sections': [
                {'sub': 1, 'status': 'missing', 'missing': 2, 'damaged': 0, 'label': 'Tower: 2 missing'},
                {'sub': 2, 'status': 'complete', 'missing': 0, 'damaged': 0, 'label': 'Gate: complete'},
            ],
            # Indexed by sub-model index (the fixture has 2 sub-models), not by instance.
            'section_of': [0, 1],
        },
    )


def _run_jobs(chrome, jobs, tmp_path, *, timeout=600):
    node = rendered.need_node()
    jobs_path = tmp_path / 'model3d_controls_jobs.json'
    jobs_path.write_text(json.dumps(jobs), encoding='utf-8')
    result = subprocess.run(
        [node, str(SCRIPT), chrome, str(jobs_path)],
        capture_output=True, text=True, timeout=timeout,
    )
    assert result.returncode == 0, (result.stdout or '') + (result.stderr or '')
    lines = [line for line in (result.stdout or '').splitlines() if line.strip()]
    assert lines, f'runner produced no stdout; stderr={result.stderr}'
    return json.loads(lines[-1])


def _decode_png(b64_data):
    return Image.open(io.BytesIO(base64.b64decode(b64_data))).convert('RGB')


def _diff_fraction(img_a, img_b, threshold=16):
    a = img_a.convert('RGB')
    b = img_b.convert('RGB')
    assert a.size == b.size, f'image sizes differ: {a.size} vs {b.size}'
    px_a = a.get_flattened_data() if hasattr(a, 'get_flattened_data') else a.getdata()
    px_b = b.get_flattened_data() if hasattr(b, 'get_flattened_data') else b.getdata()
    total = a.size[0] * a.size[1]
    assert total > 0
    differing = sum(
        1
        for (r1, g1, b1), (r2, g2, b2) in zip(px_a, px_b)
        if abs(r1 - r2) > threshold or abs(g1 - g2) > threshold or abs(b1 - b2) > threshold
    )
    return differing / total


def _patch_model_glb(pair, model_id, edit):
    with closing(connect(pair)) as db:
        root = media_root(db)
    glb_path = root / 'data' / 'models' / f'{model_id}.glb'
    gz_path = root / 'data' / 'models' / f'{model_id}.glb.gz'
    data = glb_path.read_bytes()
    magic, version, _total = struct.unpack_from('<III', data, 0)
    assert magic == 0x46546C67 and version == 2, f'unexpected GLB header: {magic:#x} v{version}'
    offset = 12
    chunks = []
    json_idx = None
    while offset < len(data):
        chunk_len, chunk_type = struct.unpack_from('<II', data, offset)
        offset += 8
        chunk = data[offset:offset + chunk_len]
        offset += chunk_len
        if chunk_type == 0x4E4F534A and json_idx is None:
            json_idx = len(chunks)
        chunks.append((chunk_type, chunk))
    assert json_idx is not None, 'GLB missing JSON chunk'
    gltf = json.loads(chunks[json_idx][1].decode('utf-8'))
    scenes = gltf.get('scenes', [])
    scene_idx = gltf.get('scene', 0)
    assert 0 <= scene_idx < len(scenes), 'GLB missing default scene'
    edit(gltf, scenes[scene_idx])
    json_bytes = json.dumps(gltf, separators=(',', ':')).encode('utf-8')
    while len(json_bytes) % 4:
        json_bytes += b' '
    chunks[json_idx] = (0x4E4F534A, json_bytes)
    total = 12 + sum(8 + len(c) for _, c in chunks)
    out = bytearray(struct.pack('<III', 0x46546C67, 2, total))
    for chunk_type, chunk_bytes in chunks:
        out.extend(struct.pack('<II', len(chunk_bytes), chunk_type))
        out.extend(chunk_bytes)
    rewritten = bytes(out)
    glb_path.write_bytes(rewritten)
    gz_path.write_bytes(gzip.compress(rewritten))


def _widen_model_glb(pair, model_id, factor=8.0):
    def edit(gltf, scene):
        roots = list(scene.get('nodes', []))
        assert roots, 'GLB default scene has no root nodes'
        nodes = gltf.setdefault('nodes', [])
        # Rotate 0.75 rad about Y (default camera azimuth) so the stretched x axis runs horizontally across the screen.
        nodes.append({'name': 'test-widen', 'rotation': [0, 0.366273, 0, 0.930508], 'scale': [factor, 1, 1], 'children': roots})
        scene['nodes'] = [len(nodes) - 1]
    _patch_model_glb(pair, model_id, edit)


def _collapse_model_to_one_step(pair, model_id):
    """Rewrite a 4-step fixture GLB to a single step containing everything."""
    def edit(_gltf, scene):
        extras = scene.get('extras')
        bw = extras.get('bw') if isinstance(extras, dict) else None
        assert isinstance(bw, dict), f'GLB default scene missing extras.bw: {list(scene.keys())}'
        assert bw.get('maxStep') == 3, f"expected fixture maxStep 3, got {bw.get('maxStep')!r}"
        bw['maxStep'] = 0
        for key in ('batches', 'lines', 'loose'):
            for entry in bw.get(key) or ():
                step_end = entry.get('stepEnd') if isinstance(entry, dict) else None
                if isinstance(step_end, list) and step_end:
                    entry['stepEnd'] = [step_end[-1]]
    _patch_model_glb(pair, model_id, edit)


def _saturated_bbox(img):
    rgb = img.convert('RGB')
    width, height = rgb.size
    crop = rgb.crop((0, 0, width, int(height * 0.75)))
    pixels = crop.get_flattened_data() if hasattr(crop, 'get_flattened_data') else crop.getdata()
    min_x, min_y = width, crop.size[1]
    max_x, max_y = -1, -1
    for idx, (r, g, b) in enumerate(pixels):
        if max(r, g, b) - min(r, g, b) > 80:
            y, x = divmod(idx, width)
            if x < min_x:
                min_x = x
            if x > max_x:
                max_x = x
            if y < min_y:
                min_y = y
            if y > max_y:
                max_y = y
    if max_x < 0:
        return None
    return (min_x, min_y, max_x, max_y)


def test_zoom_buttons_and_keys_move_the_camera(app4, pair, coll, world, tmp_path, monkeypatch):
    rendered.need_node()
    chrome = rendered.chrome()
    _setup_model(pair, tmp_path, world, monkeypatch)
    shots = _shots_dir(tmp_path)
    client = logged_in(app4)
    with _Proxy(client) as proxy:
        url = f'{proxy.url}/collection/item/{world.keep}/3d?tab=model&copy={world.copy_a}'
        results = _run_jobs(chrome, [{
            'url': url,
            'steps': [
                {'waitFor': _VIEWER_READY_JS},
                {'eval': _DISTANCE_JS, 'as': 'd0'},
                {'eval': "document.querySelector('[data-bm-zoom=\"in\"]').click()"},
                {'sleep': 400},
                {'shot': 'canvas[data-bw-model3d]', 'out': str(shots / 'zoom-after-click.png')},
                {'eval': _DISTANCE_JS, 'as': 'd_in'},
                {'eval': "document.querySelector('[data-bm-zoom=\"out\"]').click()"},
                {'sleep': 400},
                {'eval': _DISTANCE_JS, 'as': 'd_out'},
                {'eval': "document.body.dispatchEvent(new KeyboardEvent('keydown', {key: '+', bubbles: true}))"},
                {'sleep': 400},
                {'eval': _DISTANCE_JS, 'as': 'd_key'},
            ],
        }], tmp_path)
    res = results[0]
    v = res['values']
    assert not res['errors'], f"page errors: {res['errors']}"
    assert v['d_in'] < v['d0'], v
    assert v['d_out'] > v['d_in'], v
    assert v['d_key'] < v['d_out'], v


def test_apart_hides_edges_and_loose_geometry(app4, pair, coll, world, tmp_path, monkeypatch):
    rendered.need_node()
    chrome = rendered.chrome()
    _setup_model(pair, tmp_path, world, monkeypatch)
    _stub_sections(monkeypatch)
    shots = _shots_dir(tmp_path)
    client = logged_in(app4)
    with _Proxy(client) as proxy:
        url = f'{proxy.url}/collection/item/{world.keep}/3d?tab=model&copy={world.copy_a}'
        results = _run_jobs(chrome, [{
            'url': url,
            'steps': [
                {'waitFor': _VIEWER_READY_JS},
                {'eval': _COUNT_APART_JS, 'as': 'before'},
                {'eval': "(() => { const el = document.querySelector('input[data-bm-apart]'); if (!el) throw new Error('missing input[data-bm-apart]'); el.value = '1'; el.dispatchEvent(new Event('input', {bubbles: true})); })()"},
                {'sleep': 400},
                {'shot': 'canvas[data-bw-model3d]', 'out': str(shots / 'apart.png')},
                {'eval': _COUNT_APART_JS, 'as': 'apart'},
                {'eval': "(() => { const el = document.querySelector('input[data-bm-apart]'); if (!el) throw new Error('missing input[data-bm-apart]'); el.value = '0'; el.dispatchEvent(new Event('input', {bubbles: true})); })()"},
                {'sleep': 400},
                {'eval': _COUNT_APART_JS, 'as': 'restored'},
            ],
        }], tmp_path)
    v = results[0]['values']
    before, apart, restored = v['before'], v['apart'], v['restored']
    assert before['edgeCount'] > 0, before
    assert before['looseMeshes'] > 0, before
    assert apart['edgeCount'] == 0, apart
    assert apart['looseMeshes'] == 0, apart
    assert restored == before, f'before={before} restored={restored}'


def test_share_picture_waits_for_or_fails_without_state(app4, pair, coll, world, tmp_path, monkeypatch):
    rendered.need_node()
    chrome = rendered.chrome()
    _setup_model(pair, tmp_path, world, monkeypatch)
    _brick_line(coll, world, missing=2)
    shots = _shots_dir(tmp_path)
    delay_preload = """(() => {
      const orig = window.fetch.bind(window);
      window.fetch = function(input, init) {
        const url = typeof input === 'string' ? input : (input && input.url ? input.url : String(input));
        if (url.includes('/models/copy-state/')) {
          return new Promise(resolve => setTimeout(resolve, 6000)).then(() => orig(input, init));
        }
        return orig(input, init);
      };
    })()"""
    fail_preload = """(() => {
      const orig = window.fetch.bind(window);
      window.__bwStateCalls = 0;
      window.fetch = function(input, init) {
        const url = typeof input === 'string' ? input : (input && input.url ? input.url : String(input));
        if (url.includes('/models/copy-state/')) {
          window.__bwStateCalls += 1;
          return Promise.resolve(new Response('', {status: 500}));
        }
        return orig(input, init);
      };
    })()"""
    client = logged_in(app4)
    with _Proxy(client) as proxy:
        url = f'{proxy.url}/collection/item/{world.keep}?copy={world.copy_a}'
        results = _run_jobs(chrome, [
            {
                'url': url,
                'preload': delay_preload,
                'waitViewer': False,
                'steps': [
                    {'waitFor': _CANVAS_AND_SHARE_JS, 'timeoutMs': 90000},
                    {'eval': "document.querySelector('[data-bm-share]').click()"},
                    {'waitFor': _SHARE_IMG_READY_JS, 'timeoutMs': 90000},
                    {'eval': _FETCH_SHARE_IMG_B64_JS, 'as': 'img'},
                ],
            },
            {
                'url': url,
                'steps': [
                    {'waitFor': "Boolean(document.querySelector('[data-bm-share]'))", 'timeoutMs': 90000},
                    {'eval': "document.querySelector('[data-bm-share]').click()"},
                    {'waitFor': _SHARE_IMG_READY_JS, 'timeoutMs': 90000},
                    {'eval': _FETCH_SHARE_IMG_B64_JS, 'as': 'img'},
                ],
            },
            {
                'url': url,
                'preload': fail_preload,
                'waitViewer': False,
                'steps': [
                    {'waitFor': _CANVAS_AND_SHARE_JS, 'timeoutMs': 90000},
                    {'waitFor': _BM_STATE_FAILED_JS, 'timeoutMs': 90000},
                    {'eval': "document.querySelector('[data-bm-share]').click()"},
                    {'waitFor': _SHARE_OUTCOME_JS, 'timeoutMs': 90000},
                    {'eval': 'window.__bwShareOutcome', 'as': 'outcome'},
                    {'eval': 'window.__bwStateCalls', 'as': 'calls'},
                    {'shot': '.bm-share', 'out': str(shots / 'share-500.png')},
                ],
            },
        ], tmp_path, timeout=600)
    delayed_img = _decode_png(results[0]['values']['img'])
    normal_img = _decode_png(results[1]['values']['img'])
    diff = _diff_fraction(delayed_img, normal_img)
    assert diff < 0.005, f'delayed share picture differed from normal: diff={diff:.5f}'
    fail_v = results[2]['values']
    outcome = fail_v['outcome']
    assert outcome['dialogOpen'] is False, f'share dialog opened after copy-state HTTP 500: {fail_v}'
    assert outcome['label'].startswith('Saving failed'), f'expected Saving failed label after copy-state HTTP 500: {fail_v}'
    assert fail_v['calls'] == 2, f'expected initial + one retry copy-state call: {fail_v}'


def test_share_retries_after_failed_copy_state(app4, pair, coll, world, tmp_path, monkeypatch):
    rendered.need_node()
    chrome = rendered.chrome()
    _setup_model(pair, tmp_path, world, monkeypatch)
    _brick_line(coll, world, missing=2)
    retry_preload = """(() => {
      const orig = window.fetch.bind(window);
      window.__bwStateCalls = 0;
      window.fetch = function(input, init) {
        const url = typeof input === 'string' ? input : (input && input.url ? input.url : String(input));
        if (url.includes('/models/copy-state/')) {
          window.__bwStateCalls += 1;
          if (window.__bwStateCalls === 1) {
            return Promise.resolve(new Response('', {status: 500}));
          }
        }
        return orig(input, init);
      };
    })()"""
    client = logged_in(app4)
    with _Proxy(client) as proxy:
        url = f'{proxy.url}/collection/item/{world.keep}?copy={world.copy_a}'
        results = _run_jobs(chrome, [
            {
                'url': url,
                'preload': retry_preload,
                'waitViewer': False,
                'steps': [
                    {'waitFor': _CANVAS_AND_SHARE_JS, 'timeoutMs': 90000},
                    {'waitFor': _BM_STATE_FAILED_JS, 'timeoutMs': 90000},
                    {'eval': "document.querySelector('[data-bm-share]').click()"},
                    {'waitFor': _SHARE_IMG_READY_JS, 'timeoutMs': 90000},
                    {'eval': _FETCH_SHARE_IMG_B64_JS, 'as': 'img'},
                    {'eval': 'window.__bwStateCalls', 'as': 'calls'},
                ],
            },
            {
                'url': url,
                'waitViewer': False,
                'steps': [
                    {'waitFor': _CANVAS_AND_SHARE_JS, 'timeoutMs': 90000},
                    {'eval': "document.querySelector('[data-bm-share]').click()"},
                    {'waitFor': _SHARE_IMG_READY_JS, 'timeoutMs': 90000},
                    {'eval': _FETCH_SHARE_IMG_B64_JS, 'as': 'img'},
                ],
            },
        ], tmp_path, timeout=600)
    retried_v = results[0]['values']
    retried_img = _decode_png(retried_v['img'])
    normal_img = _decode_png(results[1]['values']['img'])
    diff = _diff_fraction(retried_img, normal_img)
    assert diff < 0.005, f'retried share picture differed from normal: diff={diff:.5f}'
    assert retried_v['calls'] == 2, f'expected initial + one retry copy-state call: {retried_v["calls"]}'


def test_share_aborts_hung_copy_state_fetch(app4, pair, coll, world, tmp_path, monkeypatch):
    rendered.need_node()
    chrome = rendered.chrome()
    _setup_model(pair, tmp_path, world, monkeypatch)
    _brick_line(coll, world, missing=2)
    hang_preload = """(() => {
      window.__bwStateTimeoutMs = 10000;
      window.__bwAborts = 0;
      const orig = window.fetch.bind(window);
      window.fetch = function(input, init) {
        const url = typeof input === 'string' ? input : (input && input.url ? input.url : String(input));
        if (url.includes('/models/copy-state/')) {
          return new Promise((_resolve, reject) => {
            const sig = init && init.signal;
            if (!sig) return;
            const onAbort = () => {
              window.__bwAborts += 1;
              reject(new DOMException('The operation was aborted.', 'AbortError'));
            };
            if (sig.aborted) {
              onAbort();
              return;
            }
            sig.addEventListener('abort', onAbort, {once: true});
          });
        }
        return orig(input, init);
      };
    })()"""
    client = logged_in(app4)
    with _Proxy(client) as proxy:
        url = f'{proxy.url}/collection/item/{world.keep}?copy={world.copy_a}'
        results = _run_jobs(chrome, [{
            'url': url,
            'preload': hang_preload,
            'waitViewer': False,
            'steps': [
                {'waitFor': _CANVAS_AND_SHARE_JS, 'timeoutMs': 90000},
                {'eval': 'window.__bwStartMs = performance.now()'},
                {'eval': "document.querySelector('[data-bm-share]').click()"},
                {'waitFor': _SHARE_OUTCOME_JS, 'timeoutMs': 90000},
                {'eval': 'performance.now() - window.__bwStartMs', 'as': 'elapsedMs'},
                {'eval': 'window.__bwAborts', 'as': 'aborts'},
                {'eval': 'window.__bwShareOutcome', 'as': 'outcome'},
            ],
        }], tmp_path, timeout=600)
    v = results[0]['values']
    outcome = v['outcome']
    assert v['elapsedMs'] < 30000, f"hung copy-state took too long: {v['elapsedMs']:.0f} ms ({v})"
    assert v['aborts'] >= 1, f'expected hung copy-state fetch to be aborted: {v}'
    assert outcome['dialogOpen'] is False, f'share dialog opened after hung copy-state: {v}'
    assert outcome['label'].startswith('Saving failed'), f'expected Saving failed label after hung copy-state: {v}'


def test_capture_ignores_live_view_state(app4, pair, coll, world, tmp_path, monkeypatch):
    rendered.need_node()
    chrome = rendered.chrome()
    _setup_model(pair, tmp_path, world, monkeypatch)
    _brick_line(coll, world, missing=2)
    _stub_sections(monkeypatch)
    shots = _shots_dir(tmp_path)
    live_a_path = shots / 'live-0-off.png'
    live_b_path = shots / 'live-1-sec.png'
    live_c_path = shots / 'live-2-apart.png'
    live_d_path = shots / 'live-3-after-sec-apart.png'
    live_e_path = shots / 'live-4-see.png'
    live_f_path = shots / 'live-5-after-see.png'
    client = logged_in(app4)
    with _Proxy(client) as proxy:
        url = f'{proxy.url}/collection/item/{world.keep}/3d?tab=model&copy={world.copy_a}'
        results = _run_jobs(chrome, [{
            'url': url,
            'steps': [
                {'waitFor': _VIEWER_READY_JS},
                {'eval': _CAPTURE_MISSING_JS, 'as': 'base'},
                {'eval': """(() => {
                    const top = document.querySelector('[data-bm-camera="top"]');
                    if (!top) throw new Error('missing top camera button');
                    top.click();
                })()"""},
                {'sleep': 400},
                {'shot': 'canvas[data-bw-model3d]', 'out': str(live_a_path)},
                {'eval': """(() => {
                    const sec = document.querySelector('[data-bm-sections-switch]');
                    if (!sec) throw new Error('missing sections switch');
                    sec.click();
                })()"""},
                {'sleep': 500},
                {'shot': 'canvas[data-bw-model3d]', 'out': str(live_b_path)},
                {'eval': """(() => {
                    const slider = document.querySelector('input[data-bm-apart]');
                    if (!slider) throw new Error('missing apart slider');
                    slider.value = '1';
                    slider.dispatchEvent(new Event('input', {bubbles: true}));
                })()"""},
                {'sleep': 500},
                {'shot': 'canvas[data-bw-model3d]', 'out': str(live_c_path)},
                {'eval': _CAPTURE_MISSING_JS, 'as': 'again'},
                {'sleep': 500},
                {'shot': 'canvas[data-bw-model3d]', 'out': str(live_d_path)},
                {'eval': """(() => {
                    const see = document.querySelector('[data-bm-see-through]');
                    if (!see) throw new Error('missing see-through button');
                    see.click();
                })()"""},
                {'sleep': 500},
                {'shot': 'canvas[data-bw-model3d]', 'out': str(live_e_path)},
                {'eval': _CAPTURE_MISSING_JS, 'as': 'again2'},
                {'sleep': 500},
                {'shot': 'canvas[data-bw-model3d]', 'out': str(live_f_path)},
                {'eval': _LIVE_VIEW_STATE_JS, 'as': 'state'},
            ],
        }], tmp_path)
    v = results[0]['values']
    again_bytes = base64.b64decode(v['again'])
    (shots / 'capture-after-view-change.png').write_bytes(again_bytes)
    again2_bytes = base64.b64decode(v['again2'])
    (shots / 'capture-after-see-through.png').write_bytes(again2_bytes)
    base_img = _decode_png(v['base'])
    diff = _diff_fraction(base_img, Image.open(io.BytesIO(again_bytes)).convert('RGB'))
    assert diff < 0.005, f'capturePicture changed with live view state: diff={diff:.5f}'
    diff2 = _diff_fraction(base_img, Image.open(io.BytesIO(again2_bytes)).convert('RGB'))
    assert diff2 < 0.005, f'capturePicture changed with see-through on: diff={diff2:.5f}'
    live_a = Image.open(live_a_path).convert('RGB')
    live_b = Image.open(live_b_path).convert('RGB')
    live_c = Image.open(live_c_path).convert('RGB')
    live_d = Image.open(live_d_path).convert('RGB')
    live_e = Image.open(live_e_path).convert('RGB')
    live_f = Image.open(live_f_path).convert('RGB')
    sec_diff = _diff_fraction(live_a, live_b)
    apart_diff = _diff_fraction(live_b, live_c)
    restore_diff = _diff_fraction(live_c, live_d)
    see_diff = _diff_fraction(live_d, live_e)
    restore2_diff = _diff_fraction(live_e, live_f)
    assert sec_diff > 0.001, f'sections click did not change live canvas: diff={sec_diff:.5f}'
    assert apart_diff > 0.001, f'apart slider did not change live canvas: diff={apart_diff:.5f}'
    assert restore_diff < 0.001, f'live canvas changed after capture restore (sections/apart): diff={restore_diff:.5f}'
    assert see_diff > 0.001, f'see-through click did not change live canvas: diff={see_diff:.5f}'
    assert restore2_diff < 0.001, f'live canvas changed after capture restore (see-through): diff={restore2_diff:.5f}'
    st = v['state']
    assert st['slider'] == '1', st
    assert st['seeThroughPressed'] == 'true', st
    assert st['dy'] > 0.9 * st['distance'], st


def test_capture_ignores_tapped_line_on_gap_page(app4, pair, coll, world, tmp_path, monkeypatch):
    rendered.need_node()
    chrome = rendered.chrome()
    _setup_model(pair, tmp_path, world, monkeypatch)
    monkeypatch.setattr(
        'brickwork.core.collection.detail',
        lambda db, item_id, copy_id=None: {
            'item_id': item_id,
            'item_type': 'S',
            'wish': False,
            'item_no': '1000-1',
            'name': 'Gap Capture Set',
            'selected': {'entity': 'copy', 'id': copy_id, 'completeness': None} if copy_id else None,
            'consists': [
                {'item_id': world.brick, 'color_id': world.red, 'name': 'Brick 2x4', 'item_no': '3001', 'missing': 1, 'damaged': 0, 'quantity': 1, 'spare': False, 'minifig_no': None},
                {'item_id': 102, 'color_id': world.red, 'name': 'Brick 2x3', 'item_no': '3002', 'missing': 0, 'damaged': 7, 'quantity': 7, 'spare': False, 'minifig_no': None},
            ],
        },
    )
    mapping = [(102, world.red)] * 8
    mapping[0] = (world.brick, world.red)
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: list(mapping))
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])
    shots = _shots_dir(tmp_path)
    live_before_path = shots / 'tapped-line-live-before.png'
    live_tapped_path = shots / 'tapped-line-live-tapped.png'
    live_after_path = shots / 'tapped-line-live-after.png'
    btn_sel = '[data-bm-gap-line][data-bm-kind="missing"]'
    client = logged_in(app4)
    with _Proxy(client) as proxy:
        url = f'{proxy.url}/collection/item/{world.keep}/3d?tab=missing&copy={world.copy_a}'
        results = _run_jobs(chrome, [{
            'url': url,
            'steps': [
                {'waitFor': _VIEWER_READY_JS},
                {'waitFor': f"Boolean(document.querySelector({json.dumps(btn_sel)}))"},
                {'sleep': 300},
                {'shot': 'canvas[data-bw-model3d]', 'out': str(live_before_path)},
                {'eval': _capture_js('missing'), 'as': 'baseMissing'},
                {'eval': _capture_js('whole'), 'as': 'baseWhole'},
                {'eval': f"(() => {{ const b = document.querySelector({json.dumps(btn_sel)}); if (!b) throw new Error('missing gap line button'); b.click(); }})()"},
                {'sleep': 400},
                {'shot': 'canvas[data-bw-model3d]', 'out': str(live_tapped_path)},
                {'eval': _capture_js('missing'), 'as': 'tappedMissing'},
                {'eval': _capture_js('whole'), 'as': 'tappedWhole'},
                {'sleep': 400},
                {'shot': 'canvas[data-bw-model3d]', 'out': str(live_after_path)},
                {'eval': f"document.querySelector({json.dumps(btn_sel)}).getAttribute('aria-pressed')", 'as': 'pressed'},
            ],
        }], tmp_path)
    res = results[0]
    v = res['values']
    assert not res['errors'], f"page errors: {res['errors']}"
    base_missing_bytes = base64.b64decode(v['baseMissing'])
    tapped_missing_bytes = base64.b64decode(v['tappedMissing'])
    (shots / 'tapped-line-base.png').write_bytes(base_missing_bytes)
    (shots / 'tapped-line-capture.png').write_bytes(tapped_missing_bytes)
    missing_diff = _diff_fraction(
        Image.open(io.BytesIO(base_missing_bytes)).convert('RGB'),
        Image.open(io.BytesIO(tapped_missing_bytes)).convert('RGB'),
    )
    whole_diff = _diff_fraction(_decode_png(v['baseWhole']), _decode_png(v['tappedWhole']))
    live_before = Image.open(live_before_path).convert('RGB')
    live_tapped = Image.open(live_tapped_path).convert('RGB')
    live_after = Image.open(live_after_path).convert('RGB')
    tap_live_diff = _diff_fraction(live_before, live_tapped)
    after_live_diff = _diff_fraction(live_tapped, live_after)
    assert v['pressed'] == 'true', v
    assert tap_live_diff > 0.005, f'tapping missing line did not change live canvas: diff={tap_live_diff:.5f}'
    assert after_live_diff < 0.001, f'capturing changed live canvas after line tap: diff={after_live_diff:.5f}'
    assert missing_diff < 0.005, f'missing capture changed with tapped line: diff={missing_diff:.5f}'
    assert whole_diff < 0.005, f'whole capture changed with tapped line: diff={whole_diff:.5f}'


def test_capture_awaits_refresh_started_while_waiting(app4, pair, coll, world, tmp_path, monkeypatch):
    rendered.need_node()
    chrome = rendered.chrome()
    _setup_model(pair, tmp_path, world, monkeypatch)
    _brick_line(coll, world, missing=2)
    hold_preload = """(() => {
      const orig = window.fetch.bind(window);
      const held = [];
      window.__bwHeld = held;
      window.__bwRelease = i => {
        const fn = held[i];
        if (!fn) throw new Error(`no held copy-state fetch at index ${i}`);
        held[i] = null;
        fn();
      };
      window.fetch = function(input, init) {
        const url = typeof input === 'string' ? input : (input && input.url ? input.url : String(input));
        if (url.includes('/models/copy-state/')) {
          return new Promise((resolve, reject) => {
            held.push(() => orig(input, init).then(resolve, reject));
          });
        }
        return orig(input, init);
      };
    })()"""
    start_capture_js = f"""(async () => {{
  {_IMPORT_VIEWER_JS}
  {_BLOB_TO_B64_JS}
  window.__bwCapPromise = m.capturePicture({{width: 600, height: 600, look: 'missing', card: null}})
    .then(blob => _blobToB64(blob))
    .then(
      img => ({{ok: true, img}}),
      err => ({{ok: false, error: String(err && err.message ? err.message : err)}}),
    );
}})()"""
    trigger_refresh_js = """(() => {
      const el = document.getElementById('bw-collection');
      if (!el) throw new Error('bw-collection element not found');
      el.setAttribute('data-record', 'bw-test-refresh');
    })()"""
    client = logged_in(app4)
    with _Proxy(client) as proxy:
        url = f'{proxy.url}/collection/item/{world.keep}?copy={world.copy_a}'
        results = _run_jobs(chrome, [{
            'url': url,
            'preload': hold_preload,
            'waitViewer': False,
            'steps': [
                {'waitFor': _CANVAS_AND_SHARE_JS, 'timeoutMs': 90000},
                {'waitFor': _VIEWER_READY_JS, 'timeoutMs': 90000},
                {'waitFor': 'window.__bwHeld.length >= 1', 'timeoutMs': 15000},
                {'eval': start_capture_js},
                {'eval': trigger_refresh_js},
                {'waitFor': 'window.__bwHeld.length >= 2', 'timeoutMs': 15000},
                {'eval': 'window.__bwRelease(0)'},
                {'sleep': 500},
                {'eval': 'window.__bwRelease(1)'},
                {'eval': 'window.__bwCapPromise', 'as': 'first'},
                {'sleep': 300},
                {'eval': _CAPTURE_MISSING_JS, 'as': 'settled'},
            ],
        }], tmp_path)
    v = results[0]['values']
    assert v['first']['ok'], f"capture failed before second refresh settled: {v['first']}"
    diff = _diff_fraction(_decode_png(v['first']['img']), _decode_png(v['settled']))
    assert diff < 0.005, f'capture did not match settled state after superseded refresh: diff={diff:.5f}'


def test_saving_failed_label_recovers(app4, pair, coll, world, tmp_path, monkeypatch):
    rendered.need_node()
    chrome = rendered.chrome()
    _setup_model(pair, tmp_path, world, monkeypatch)
    shots = _shots_dir(tmp_path)
    client = logged_in(app4)
    with _Proxy(client) as proxy:
        url = f'{proxy.url}/collection/item/{world.keep}?copy={world.copy_a}'
        results = _run_jobs(chrome, [{
            'url': url,
            'steps': [
                {'eval': "document.querySelector('[data-bm-play]').click()"},
                {'waitFor': _save_visible_js('[data-bm-save="wide"]'), 'timeoutMs': 90000},
                {'eval': 'HTMLCanvasElement.prototype.toBlob = function(cb){ cb(null); };'},
                {'eval': """document.querySelector('[data-bm-save="wide"]').click()"""},
                {'sleep': 500},
                {'eval': """document.querySelector('[data-bm-save="wide"]').click()"""},
                {'sleep': 5000},
                {'shot': '[data-bm-controls]', 'out': str(shots / 'save-failed-label.png')},
                {'eval': """document.querySelector('[data-bm-save="wide"]').textContent.trim()""", 'as': 'label'},
            ],
        }], tmp_path)
    assert results[0]['values']['label'] == 'Save wide picture', results[0]['values']


def test_square_build_picture_shows_the_whole_model(app4, pair, coll, world, tmp_path, monkeypatch):
    rendered.need_node()
    chrome = rendered.chrome()
    model_id = _setup_model(pair, tmp_path, world, monkeypatch)
    _widen_model_glb(pair, model_id, factor=8.0)
    shots = _shots_dir(tmp_path)
    client = logged_in(app4)
    with _Proxy(client) as proxy:
        url = f'{proxy.url}/collection/item/{world.keep}?copy={world.copy_a}'
        results = _run_jobs(chrome, [{
            'url': url,
            'steps': [
                {'eval': "document.querySelector('[data-bm-play]').click()"},
                {'waitFor': _save_visible_js('[data-bm-save="square"]'), 'timeoutMs': 90000},
                {'eval': _INSTALL_SAVE_HOOK_JS},
                {'eval': """document.querySelector('[data-bm-save="square"]').click()"""},
                {'waitFor': 'Boolean(window.__bwSavedBlob)', 'timeoutMs': 90000},
                {'eval': _READ_SAVED_BLOB_JS, 'as': 'square'},
                {'eval': 'window.__bwSavedBlob = null'},
                {'waitFor': _save_visible_js('[data-bm-save="wide"]'), 'timeoutMs': 90000},
                {'eval': """document.querySelector('[data-bm-save="wide"]').click()"""},
                {'waitFor': 'Boolean(window.__bwSavedBlob)', 'timeoutMs': 90000},
                {'eval': _READ_SAVED_BLOB_JS, 'as': 'wide'},
            ],
        }], tmp_path)
    v = results[0]['values']
    square_bytes = base64.b64decode(v['square'])
    wide_bytes = base64.b64decode(v['wide'])
    (shots / 'square.png').write_bytes(square_bytes)
    (shots / 'wide.png').write_bytes(wide_bytes)
    for name, raw in (('square', square_bytes), ('wide', wide_bytes)):
        img = Image.open(io.BytesIO(raw)).convert('RGB')
        w, h = img.size
        bbox = _saturated_bbox(img)
        assert bbox is not None, f'{name}: no saturated pixels found in upper 75%'
        left, top, right, _bottom = bbox
        assert left >= 0.03 * w, f'{name}: clipped on left: bbox={bbox} size={(w, h)}'
        assert right <= 0.97 * w, f'{name}: clipped on right: bbox={bbox} size={(w, h)}'
        assert top >= 0.02 * h, f'{name}: clipped on top: bbox={bbox} size={(w, h)}'


def test_apart_control_font(app4, pair, coll, world, tmp_path, monkeypatch):
    rendered.need_node()
    chrome = rendered.chrome()
    _setup_model(pair, tmp_path, world, monkeypatch)
    _stub_sections(monkeypatch)
    shots = _shots_dir(tmp_path)
    client = logged_in(app4)
    with _Proxy(client) as proxy:
        url = f'{proxy.url}/collection/item/{world.keep}/3d?tab=model&copy={world.copy_a}'
        results = _run_jobs(chrome, [{
            'url': url,
            'steps': [
                {'waitFor': "Boolean(document.querySelector('.bm-apart'))"},
                {'shot': '.bm-apart', 'out': str(shots / 'apart-control.png')},
                {'eval': """(() => {
                    const el = document.querySelector('.bm-apart');
                    if (!el) return null;
                    const st = getComputedStyle(el);
                    return {fontSize: st.fontSize, fontWeight: st.fontWeight};
                })()""", 'as': 'font'},
            ],
        }], tmp_path)
    font = results[0]['values']['font']
    assert font is not None, 'missing .bm-apart element'
    assert font['fontSize'] == '14px', font
    assert font['fontWeight'] == '500', font


def test_play_build_needs_two_steps(app4, pair, coll, world, tmp_path, monkeypatch):
    """Play build stays hidden and refuses to start for a one-step model (#2030)."""
    rendered.need_node()
    chrome = rendered.chrome()
    model_id = _setup_model(pair, tmp_path, world, monkeypatch)
    client = logged_in(app4)
    with _Proxy(client) as proxy:
        pages = {
            'set': f'{proxy.url}/collection/item/{world.keep}?copy={world.copy_a}',
            'full': f'{proxy.url}/collection/item/{world.keep}/3d?tab=model&copy={world.copy_a}',
        }
        control = _run_jobs(chrome, [
            {'url': url, 'steps': [{'waitFor': _VIEWER_READY_JS}, {'eval': _PLAY_STATE_JS, 'as': 'state'}]}
            for url in pages.values()
        ], tmp_path)
        _collapse_model_to_one_step(pair, model_id)
        one_step = _run_jobs(chrome, [
            {'url': url, 'steps': [
                {'waitFor': _VIEWER_READY_JS},
                {'eval': _PLAY_STATE_JS, 'as': 'before'},
                {'eval': "document.querySelector('[data-bm-play]').click()"},
                {'eval': 'new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))'},
                {'eval': _PLAY_STATE_JS, 'as': 'after'},
                {'eval': _SAVE_CAM_JS, 'as': 'cam0'},
                *([{'eval': "document.querySelector('[data-bm-spin]').click()"}] if name == 'full' else []),
                {'waitFor': _CAMERA_MOVED_JS},
                {'eval': _CAMERA_POS_JS, 'as': 'cam1'},
            ]}
            for name, url in pages.items()
        ], tmp_path)
    for name, res in zip(pages, control):
        assert not res['errors'], f"{name} control page errors: {res['errors']}"
        st = res['values']['state']
        assert st['playExists'] and st['playHidden'] is False and st['playVisible'], f'{name} control: {st}'
    for name, res in zip(pages, one_step):
        assert not res['errors'], f"{name} one-step page errors: {res['errors']}"
        v = res['values']
        before, after = v['before'], v['after']
        assert before['playExists'] and before['playHidden'] is True and not before['playVisible'], f'{name}: {before}'
        assert not before['playAgainVisible'] and before['saveVisibleCount'] == 0, f'{name}: {before}'
        assert after['playHidden'] is True and not after['playAgainVisible'] and after['saveVisibleCount'] == 0, f'{name}: {after}'
        assert after['labelHidden'] is not False and 'step' not in after['labelText'].lower(), f'{name}: {after}'
        assert v['cam1'] != v['cam0'], f'{name}: camera did not move: {v["cam0"]} -> {v["cam1"]}'
