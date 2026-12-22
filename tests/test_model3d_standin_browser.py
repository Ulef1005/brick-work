"""RED real-browser tests for stand-in rendering bugs in the 3D viewer (#1698)."""
from contextlib import closing
import copy
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sqlite3
import struct
import subprocess
import threading
import time
from urllib.parse import urlsplit

from PIL import Image

from brickwork.core import models3d, workbench
from brickwork.core.connect import connect
from brickwork.core.media import media_root
from tests import rendered
from tests.app4 import app4, coll, pair, world  # noqa: F401
from tests.model3d_helpers import add_model
from tests.web_fixtures import logged_in

pytestmark = rendered.group
SCRIPT = Path(__file__).resolve().parent / 'toni_model3d_standin_browser.cjs'


def _is_model_path(path):
    if '/copy-state/' in path or path.endswith('/still') or path == '/__still_count':
        return False
    return path.endswith(('.glb', '.gz')) or ('/models/' in path and not path.endswith('.json'))


def _brick_line(coll, world, *, missing=None):
    line_id = coll.db.execute(
        'SELECT id FROM main.copy_part WHERE copy_id=? AND item_id=? AND color_id=? '
        'AND copy_figure_id IS NULL AND is_spare=0 AND retired_at IS NULL',
        (world.copy_a, world.brick, world.red),
    ).fetchone()[0]
    if missing is not None:
        coll.sql('UPDATE main.copy_part SET missing=? WHERE id=?', (missing, line_id))
    return line_id


def _setup_model(pair, tmp_path, world, monkeypatch):
    with closing(connect(pair)) as db, db:
        model = add_model(db, world.keep, state='ready', tmp_path=tmp_path)
    mapping = [None] * 8
    for pos in (0, 1, 6):
        mapping[pos] = (world.brick, world.red)
    monkeypatch.setattr(models3d, 'placements', lambda db, model_id: list(mapping))
    monkeypatch.setattr(models3d, 'unplaced_lines', lambda db, model_id: [])
    return model['id']


def _paint_white_blue(pair, coll, white_id):
    with closing(sqlite3.connect(pair.parent / 'catalogue.db')) as db:
        cols = [row[1] for row in db.execute('PRAGMA table_info(color)')]
        col = 'rgb' if 'rgb' in cols else next(c for c in cols if 'rgb' in c or 'hex' in c)
        current = db.execute(f'SELECT {col} FROM color WHERE id=?', (white_id,)).fetchone()[0]
        value = '#0055BF' if isinstance(current, str) and current.startswith('#') else '0055BF'
        db.execute(f'UPDATE color SET {col}=?, name=? WHERE id=?', (value, 'Blue', white_id))
        db.commit()
    main_type = coll.db.execute("SELECT type FROM main.sqlite_master WHERE name='color'").fetchone()
    if main_type and main_type[0] == 'table':
        mcols = [row[1] for row in coll.db.execute('PRAGMA main.table_info(color)')]
        mcol = next((c for c in mcols if c == 'rgb' or 'rgb' in c or 'hex' in c), None)
        if mcol:
            if 'name' in mcols:
                coll.sql(f'UPDATE main.color SET {mcol}=?, name=? WHERE id=?', (value, 'Blue', white_id))
            else:
                coll.sql(f'UPDATE main.color SET {mcol}=? WHERE id=?', (value, white_id))


def _clear_colour_rgb(pair, coll, color_id):
    with closing(sqlite3.connect(pair.parent / 'catalogue.db')) as db:
        rows = db.execute('PRAGMA table_info(color)').fetchall()
        row = next((r for r in rows if r[1] == 'rgb'), None) or next(r for r in rows if 'rgb' in r[1] or 'hex' in r[1])
        col, value = row[1], ('' if row[3] else None)
        db.execute(f'UPDATE color SET {col}=? WHERE id=?', (value, color_id))
        db.commit()
    main_type = coll.db.execute("SELECT type FROM main.sqlite_master WHERE name='color'").fetchone()
    if main_type and main_type[0] == 'table':
        mrows = coll.db.execute('PRAGMA main.table_info(color)').fetchall()
        mrow = next((r for r in mrows if r[1] == 'rgb'), None) or next((r for r in mrows if 'rgb' in r[1] or 'hex' in r[1]), None)
        if mrow:
            mcol, mval = mrow[1], ('' if mrow[3] else None)
            coll.sql(f'UPDATE main.color SET {mcol}=? WHERE id=?', (mval, color_id))


def _add_instance_colours_to_glb(data):
    magic, version, _total = struct.unpack_from('<III', data, 0)
    assert magic == 0x46546C67 and version == 2, f'unexpected GLB header: {magic:#x} v{version}'
    offset = 12
    gltf = None
    bin_data = bytearray()
    extra_chunks = []
    while offset < len(data):
        chunk_len, chunk_type = struct.unpack_from('<II', data, offset)
        offset += 8
        chunk = data[offset:offset + chunk_len]
        offset += chunk_len
        if chunk_type == 0x4E4F534A:
            gltf = json.loads(chunk.decode('utf-8'))
        elif chunk_type == 0x004E4942:
            bin_data = bytearray(chunk)
        else:
            extra_chunks.append((chunk_type, chunk))
    assert gltf is not None, 'GLB missing JSON chunk'
    nodes = gltf.get('nodes', [])
    meshes = gltf.get('meshes', [])
    materials = gltf.get('materials', [])
    accessors = gltf.setdefault('accessors', [])
    buffer_views = gltf.setdefault('bufferViews', [])
    mesh_refs = {}
    for n in nodes:
        if 'mesh' in n:
            mesh_refs[n['mesh']] = mesh_refs.get(n['mesh'], 0) + 1
    mat_refs = {}
    for m in meshes:
        for p in m.get('primitives', []):
            if 'material' in p:
                mat_refs[p['material']] = mat_refs.get(p['material'], 0) + 1
    changed = 0
    for node in nodes:
        inst = (node.get('extensions') or {}).get('EXT_mesh_gpu_instancing')
        attrs = inst.get('attributes') if isinstance(inst, dict) else None
        if not attrs or '_COLOR_0' in attrs or 'mesh' not in node:
            continue
        count = accessors[next(iter(attrs.values()))]['count']
        assert count > 0
        mesh_idx = node['mesh']
        if mesh_refs.get(mesh_idx, 0) > 1:
            mesh_refs[mesh_idx] -= 1
            mesh = copy.deepcopy(meshes[mesh_idx])
            mesh_idx = len(meshes)
            meshes.append(mesh)
            node['mesh'] = mesh_idx
            for p in mesh.get('primitives', []):
                if 'material' in p:
                    mat_refs[p['material']] = mat_refs.get(p['material'], 0) + 1
        else:
            mesh = meshes[mesh_idx]
        first_rgb = None
        for prim in mesh.get('primitives', []):
            mat_idx = prim.get('material')
            if mat_idx is None:
                continue
            src_mat = materials[mat_idx]
            src_pbr = src_mat.get('pbrMetallicRoughness') or {}
            factor = src_pbr.get('baseColorFactor', [1.0, 1.0, 1.0, 1.0])
            if first_rgb is None:
                first_rgb = [float(factor[0]), float(factor[1]), float(factor[2])]
            alpha = float(factor[3]) if len(factor) > 3 else 1.0
            if mat_refs.get(mat_idx, 0) > 1:
                mat_refs[mat_idx] -= 1
                mat = copy.deepcopy(src_mat)
                mat_idx = len(materials)
                materials.append(mat)
                mat_refs[mat_idx] = 1
                prim['material'] = mat_idx
            else:
                mat = src_mat
            if not isinstance(mat.get('pbrMetallicRoughness'), dict):
                mat['pbrMetallicRoughness'] = {}
            mat['pbrMetallicRoughness']['baseColorFactor'] = [1.0, 1.0, 1.0, alpha]
        if first_rgb is None:
            continue
        while len(bin_data) % 4:
            bin_data.append(0)
        byte_offset = len(bin_data)
        payload = struct.pack('<fff', *first_rgb) * count
        bin_data.extend(payload)
        bv_idx = len(buffer_views)
        buffer_views.append({'buffer': 0, 'byteOffset': byte_offset, 'byteLength': len(payload)})
        acc_idx = len(accessors)
        accessors.append({
            'bufferView': bv_idx,
            'componentType': 5126,
            'count': count,
            'type': 'VEC3',
            'min': list(first_rgb),
            'max': list(first_rgb),
        })
        attrs['_COLOR_0'] = acc_idx
        changed += 1
    while len(bin_data) % 4:
        bin_data.append(0)
    gltf.setdefault('buffers', [{'byteLength': 0}])[0]['byteLength'] = len(bin_data)
    json_bytes = json.dumps(gltf, separators=(',', ':')).encode('utf-8')
    while len(json_bytes) % 4:
        json_bytes += b' '
    chunks = [(0x4E4F534A, json_bytes), (0x004E4942, bytes(bin_data)), *extra_chunks]
    total = 12 + sum(8 + len(c) for _, c in chunks)
    out = bytearray(struct.pack('<III', 0x46546C67, 2, total))
    for chunk_type, chunk_bytes in chunks:
        out.extend(struct.pack('<II', len(chunk_bytes), chunk_type))
        out.extend(chunk_bytes)
    return bytes(out), changed


def _rewrite_model_glb_with_instance_colours(pair, model_id):
    with closing(connect(pair)) as db:
        root = media_root(db)
    glb_path = root / 'data' / 'models' / f'{model_id}.glb'
    gz_path = root / 'data' / 'models' / f'{model_id}.glb.gz'
    rewritten, changed = _add_instance_colours_to_glb(glb_path.read_bytes())
    assert changed > 0, 'fixture GLB has no EXT_mesh_gpu_instancing nodes to rewrite'
    glb_path.write_bytes(rewritten)
    gz_path.write_bytes(gzip.compress(rewritten))
    return changed


def _shots_dir(tmp_path):
    env = os.environ.get('BW_SHOTS_DIR')
    if env:
        out = Path(env)
        out.mkdir(parents=True, exist_ok=True)
        return out
    return tmp_path


def _count_pixels(path):
    with Image.open(path) as img:
        rgb = img.convert('RGB')
        pixels = rgb.get_flattened_data() if hasattr(rgb, 'get_flattened_data') else rgb.getdata()
        blue = sum(1 for r, g, b in pixels if b > 90 and b > r * 1.7 and b > g * 1.25)
        red = sum(1 for r, g, b in pixels if r > 90 and r > g * 1.7 and r > b * 1.7)
    return blue, red


class _Proxy:
    def __init__(self, client, *, hold_models=False):
        self.client = client
        self.lock = threading.Lock()
        self.stills = []
        self.hold_models = hold_models
        self.state_ready = threading.Event()
        self.state_served = 0
        self.model_wait_timed_out = False
        self.server = None
        self.thread = None

    @property
    def url(self):
        host, port = self.server.server_address
        return f'http://{host}:{port}'

    def __enter__(self):
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def _send(self, status, body, headers=()):
                try:
                    self.send_response(status)
                    for key, value in headers:
                        self.send_header(key, value)
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def _forward(self, method):
                path = urlsplit(self.path).path
                if method == 'GET' and path == '/__still_count':
                    with proxy.lock:
                        count = len(proxy.stills)
                    self._send(200, str(count).encode('ascii'), [('Content-Type', 'text/plain')])
                    return
                if method == 'GET' and re.fullmatch(r'/collection/item/[^/]+(?:/3d)?', path):
                    proxy.state_ready.clear()
                length = int(self.headers.get('Content-Length') or 0)
                req_body = self.rfile.read(length) if length > 0 else b''
                if method == 'POST' and re.fullmatch(r'/models/[^/]+/still', path):
                    with proxy.lock:
                        proxy.stills.append(req_body)
                    self._send(204, b'')
                    return
                if method == 'GET' and proxy.hold_models and _is_model_path(path):
                    if not proxy.state_ready.wait(timeout=20.0):
                        with proxy.lock:
                            proxy.model_wait_timed_out = True
                    else:
                        time.sleep(0.5)
                kwargs = {'follow_redirects': True}
                content_type = self.headers.get('Content-Type')
                if method == 'POST':
                    kwargs['data'] = req_body
                    if content_type:
                        kwargs['content_type'] = content_type
                fwd_headers = {}
                for name in ('X-CSRF-Token', 'X-CSRFToken', 'Accept'):
                    value = self.headers.get(name)
                    if value:
                        fwd_headers[name] = value
                if fwd_headers:
                    kwargs['headers'] = fwd_headers
                with proxy.lock:
                    resp = proxy.client.open(self.path, method=method, **kwargs)
                    status = resp.status_code
                    body = resp.get_data()
                    resp_headers = []
                    if resp.headers.get('Content-Type'):
                        resp_headers.append(('Content-Type', resp.headers['Content-Type']))
                    if resp.headers.get('Content-Encoding'):
                        resp_headers.append(('Content-Encoding', resp.headers['Content-Encoding']))
                self._send(status, body, resp_headers)
                if method == 'GET' and '/models/copy-state/' in path and 200 <= status < 300:
                    with proxy.lock:
                        proxy.state_served += 1
                    proxy.state_ready.set()

            def do_GET(self):
                self._forward('GET')

            def do_POST(self):
                self._forward('POST')

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()


def _run_jobs(chrome, jobs, tmp_path):
    node = rendered.need_node()
    jobs_path = tmp_path / 'model3d_jobs.json'
    jobs_path.write_text(json.dumps(jobs), encoding='utf-8')
    result = subprocess.run(
        [node, str(SCRIPT), chrome, str(jobs_path)],
        capture_output=True, text=True, timeout=180,
    )
    assert result.returncode == 0, (result.stdout or '') + (result.stderr or '')
    return result


def test_stand_in_is_drawn_in_its_own_colour(app4, pair, coll, world, tmp_path, monkeypatch):
    rendered.need_node()
    chrome = rendered.chrome()
    _setup_model(pair, tmp_path, world, monkeypatch)
    _paint_white_blue(pair, coll, world.white)
    line_id = _brick_line(coll, world, missing=2)
    stock_id = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    shots = _shots_dir(tmp_path)
    before_path = tmp_path / 'standin-baseline.png'
    after_path = shots / 'standin-model.png'
    client = logged_in(app4)
    with _Proxy(client) as proxy:
        url = f'{proxy.url}/collection/item/{world.keep}/3d?tab=model&copy={world.copy_a}'
        _run_jobs(chrome, [{'url': url, 'out': str(before_path)}], tmp_path)
        workbench.take_substitute(coll.db, world.copy_a, line_id, stock_id, 2)
        coll.db.commit()
        _run_jobs(chrome, [{'url': url, 'out': str(after_path)}], tmp_path)
    blue_before, red_before = _count_pixels(before_path)
    blue_after, red_after = _count_pixels(after_path)
    assert blue_after - blue_before > 0.3 * (red_before - red_after), f'before=({blue_before},{red_before}) after=({blue_after},{red_after})'
    assert red_before - red_after > 500, f'before=({blue_before},{red_before}) after=({blue_after},{red_after})'


def test_preview_shows_the_stand_in_on_the_missing_tab(app4, pair, coll, world, tmp_path, monkeypatch):
    rendered.need_node()
    chrome = rendered.chrome()
    _setup_model(pair, tmp_path, world, monkeypatch)
    _paint_white_blue(pair, coll, world.white)
    line_id = _brick_line(coll, world, missing=2)
    coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    shots = _shots_dir(tmp_path)
    off_path = shots / 'preview-off.png'
    on_path = shots / 'preview-on.png'
    panel_path = shots / 'preview-panel.png'
    result_path = tmp_path / 'preview-result.json'
    client = logged_in(app4)
    with _Proxy(client) as proxy:
        url = f'{proxy.url}/collection/item/{world.keep}/3d?tab=missing&copy={world.copy_a}&stand_in={line_id}'
        _run_jobs(chrome, [{
            'url': url,
            'out': str(off_path),
            'click': '[data-bm-preview-toggle]',
            'clickOut': str(on_path),
            'extraSelector': '.bm-missing-panel',
            'extraOut': str(panel_path),
            'resultFile': str(result_path),
        }], tmp_path)
    result = json.loads(result_path.read_text(encoding='utf-8'))
    assert result.get('ariaPressed') == 'true', result
    blue_off, _ = _count_pixels(off_path)
    blue_on, _ = _count_pixels(on_path)
    assert blue_on - blue_off > 500, f'blue_off={blue_off} blue_on={blue_on}'


def test_still_keeps_the_part_colour(app4, pair, coll, world, tmp_path, monkeypatch):
    rendered.need_node()
    chrome = rendered.chrome()
    _setup_model(pair, tmp_path, world, monkeypatch)
    _paint_white_blue(pair, coll, world.white)
    line_id = _brick_line(coll, world, missing=2)
    stock_id = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    shots = _shots_dir(tmp_path)
    plain_path = shots / 'still-plain.png'
    standin_path = shots / 'still-standin.png'
    client = logged_in(app4)
    path = f'/collection/item/{world.keep}?copy={world.copy_a}'
    html_body = client.get(path).get_data(as_text=True)
    stage = re.search(r'<[^>]*class=["\'][^"\']*\bbm-stage\b[^"\']*["\'][^>]*>', html_body)
    assert stage, 'missing .bm-stage on set page'
    assert 'data-still-url' in stage.group(0), stage.group(0)
    assert 'data-state-url' in stage.group(0), stage.group(0)
    with _Proxy(client, hold_models=True) as proxy:
        url = proxy.url + path
        served_before = proxy.state_served
        _run_jobs(chrome, [{'url': url, 'waitStill': True}], tmp_path)
        assert proxy.state_served > served_before, 'copy-state was not served before stand-in'
        assert not proxy.model_wait_timed_out, 'model request timed out waiting for copy-state'
        assert proxy.stills, 'no still posted before stand-in'
        plain_path.write_bytes(proxy.stills[-1])
        workbench.take_substitute(coll.db, world.copy_a, line_id, stock_id, 2)
        coll.db.commit()
        served_before = proxy.state_served
        _run_jobs(chrome, [{'url': url, 'waitStill': True}], tmp_path)
        assert proxy.state_served > served_before, 'copy-state was not served after stand-in'
        assert not proxy.model_wait_timed_out, 'model request timed out waiting for copy-state'
        assert len(proxy.stills) >= 2, 'no still posted after stand-in'
        standin_path.write_bytes(proxy.stills[-1])
    blue_plain, red_plain = _count_pixels(plain_path)
    blue_standin, red_standin = _count_pixels(standin_path)
    assert abs(blue_standin - blue_plain) < 200, f'plain=({blue_plain},{red_plain}) standin=({blue_standin},{red_standin})'
    assert abs(red_standin - red_plain) < 0.05 * red_plain, f'plain=({blue_plain},{red_plain}) standin=({blue_standin},{red_standin})'


def test_saved_picture_keeps_the_stand_in(app4, pair, coll, world, tmp_path, monkeypatch):
    rendered.need_node()
    chrome = rendered.chrome()
    _setup_model(pair, tmp_path, world, monkeypatch)
    _paint_white_blue(pair, coll, world.white)
    line_id = _brick_line(coll, world, missing=2)
    stock_id = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    shots = _shots_dir(tmp_path)
    before_path = tmp_path / 'save-wide-baseline.png'
    save_path = shots / 'save-wide.png'
    client = logged_in(app4)
    candidates = (
        f'/collection/item/{world.keep}?copy={world.copy_a}',
        f'/collection/item/{world.keep}/3d?tab=model&copy={world.copy_a}',
    )
    path = next(
        (
            p for p in candidates
            if (resp := client.get(p)).status_code == 200
            and 'data-bm-play' in (html := resp.get_data(as_text=True))
            and re.search(r'data-bm-save=["\']wide["\']', html)
        ),
        None,
    )
    assert path, 'missing [data-bm-play] and [data-bm-save="wide"] on set/3d pages'
    with _Proxy(client, hold_models=True) as proxy:
        url = proxy.url + path
        served_before = proxy.state_served
        _run_jobs(chrome, [{'url': url, 'saveOut': str(before_path)}], tmp_path)
        assert proxy.state_served > served_before, 'copy-state was not served before stand-in'
        assert not proxy.model_wait_timed_out, 'model request timed out waiting for copy-state'
        workbench.take_substitute(coll.db, world.copy_a, line_id, stock_id, 2)
        coll.db.commit()
        served_before = proxy.state_served
        _run_jobs(chrome, [{'url': url, 'saveOut': str(save_path)}], tmp_path)
        assert proxy.state_served > served_before, 'copy-state was not served after stand-in'
        assert not proxy.model_wait_timed_out, 'model request timed out waiting for copy-state'
    blue_before, red_before = _count_pixels(before_path)
    blue_after, red_after = _count_pixels(save_path)
    assert red_before - red_after > 500, f'before=({blue_before},{red_before}) after=({blue_after},{red_after})'
    assert blue_after - blue_before > 0.3 * (red_before - red_after), f'before=({blue_before},{red_before}) after=({blue_after},{red_after})'


def test_preview_shows_while_a_missing_line_is_selected(app4, pair, coll, world, tmp_path, monkeypatch):
    rendered.need_node()
    chrome = rendered.chrome()
    _setup_model(pair, tmp_path, world, monkeypatch)
    _paint_white_blue(pair, coll, world.white)
    line_id = _brick_line(coll, world, missing=2)
    coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    shots = _shots_dir(tmp_path)
    off_path = shots / 'line-preview-off.png'
    on_path = shots / 'line-preview-on.png'
    result_path = tmp_path / 'line-preview-result.json'
    client = logged_in(app4)
    with _Proxy(client) as proxy:
        url = f'{proxy.url}/collection/item/{world.keep}/3d?tab=missing&copy={world.copy_a}&stand_in={line_id}'
        _run_jobs(chrome, [{
            'url': url,
            'preClick': '[data-bm-gap-line][data-bm-kind="missing"]',
            'out': str(off_path),
            'click': '[data-bm-preview-toggle]',
            'clickOut': str(on_path),
            'resultFile': str(result_path),
        }], tmp_path)
    result = json.loads(result_path.read_text(encoding='utf-8'))
    assert result.get('ariaPressed') == 'true', result
    blue_off, _ = _count_pixels(off_path)
    blue_on, _ = _count_pixels(on_path)
    assert blue_on - blue_off > 500, f'blue_off={blue_off} blue_on={blue_on}'


def test_stand_in_part_colour_with_instance_colours(app4, pair, coll, world, tmp_path, monkeypatch):
    rendered.need_node()
    chrome = rendered.chrome()
    model_id = _setup_model(pair, tmp_path, world, monkeypatch)
    _rewrite_model_glb_with_instance_colours(pair, model_id)
    _clear_colour_rgb(pair, coll, world.white)
    line_id = _brick_line(coll, world, missing=2)
    stock_id = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    shots = _shots_dir(tmp_path)
    before_path = shots / 'instance-before.png'
    after_path = shots / 'instance-after.png'
    client = logged_in(app4)
    with _Proxy(client) as proxy:
        url = f'{proxy.url}/collection/item/{world.keep}/3d?tab=model&copy={world.copy_a}'
        _run_jobs(chrome, [{'url': url, 'out': str(before_path)}], tmp_path)
        workbench.take_substitute(coll.db, world.copy_a, line_id, stock_id, 2)
        coll.db.commit()
        _run_jobs(chrome, [{'url': url, 'out': str(after_path)}], tmp_path)
    _, red_before = _count_pixels(before_path)
    _, red_after = _count_pixels(after_path)
    assert red_before > 1000, f'rewritten model did not render red pieces: red_before={red_before}'
    assert abs(red_after - red_before) < 0.05 * red_before, f'red_before={red_before} red_after={red_after}'


def test_coloured_stand_in_with_instance_colours(app4, pair, coll, world, tmp_path, monkeypatch):
    rendered.need_node()
    chrome = rendered.chrome()
    model_id = _setup_model(pair, tmp_path, world, monkeypatch)
    _rewrite_model_glb_with_instance_colours(pair, model_id)
    _paint_white_blue(pair, coll, world.white)
    line_id = _brick_line(coll, world, missing=2)
    stock_id = coll.add_stock('part', world.brick, colour=world.white, quantity=2, condition='used')
    shots = _shots_dir(tmp_path)
    before_path = shots / 'instance-blue-before.png'
    after_path = shots / 'instance-blue-after.png'
    client = logged_in(app4)
    with _Proxy(client) as proxy:
        url = f'{proxy.url}/collection/item/{world.keep}/3d?tab=model&copy={world.copy_a}'
        _run_jobs(chrome, [{'url': url, 'out': str(before_path)}], tmp_path)
        workbench.take_substitute(coll.db, world.copy_a, line_id, stock_id, 2)
        coll.db.commit()
        _run_jobs(chrome, [{'url': url, 'out': str(after_path)}], tmp_path)
    blue_before, red_before = _count_pixels(before_path)
    blue_after, red_after = _count_pixels(after_path)
    assert red_before - red_after > 500, f'before=({blue_before},{red_before}) after=({blue_after},{red_after})'
    assert blue_after - blue_before > 0.3 * (red_before - red_after), f'before=({blue_before},{red_before}) after=({blue_after},{red_after})'
