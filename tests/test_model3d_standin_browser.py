"""RED real-browser tests for stand-in rendering bugs in the 3D viewer (#1698)."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import threading
import time
from urllib.parse import urlsplit

from PIL import Image

from brickwork.core import models3d, workbench
from brickwork.core.connect import connect
from tests import rendered
from tests.app4 import app4, coll, pair, world  # noqa: F401
from tests.model3d_helpers import add_model
from tests.web_fixtures import logged_in

pytestmark = rendered.group
SCRIPT = Path(__file__).resolve().parent / 'toni_model3d_standin_browser.cjs'
MODEL_DELAY = 1.5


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
    def __init__(self, client, *, model_delay=0.0):
        self.client = client
        self.lock = threading.Lock()
        self.stills = []
        self.model_delay = model_delay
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
                length = int(self.headers.get('Content-Length') or 0)
                req_body = self.rfile.read(length) if length > 0 else b''
                if method == 'POST' and re.fullmatch(r'/models/[^/]+/still', path):
                    with proxy.lock:
                        proxy.stills.append(req_body)
                    self._send(204, b'')
                    return
                if method == 'GET' and proxy.model_delay > 0 and _is_model_path(path):
                    time.sleep(proxy.model_delay)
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
    with _Proxy(client, model_delay=MODEL_DELAY) as proxy:
        url = proxy.url + path
        _run_jobs(chrome, [{'url': url, 'waitStill': True}], tmp_path)
        assert proxy.stills, 'no still posted before stand-in'
        plain_path.write_bytes(proxy.stills[-1])
        workbench.take_substitute(coll.db, world.copy_a, line_id, stock_id, 2)
        coll.db.commit()
        _run_jobs(chrome, [{'url': url, 'waitStill': True}], tmp_path)
        assert len(proxy.stills) >= 2, 'no still posted after stand-in'
        standin_path.write_bytes(proxy.stills[-1])
    blue_plain, red_plain = _count_pixels(plain_path)
    blue_standin, red_standin = _count_pixels(standin_path)
    assert abs(blue_standin - blue_plain) < 200, f'plain=({blue_plain},{red_plain}) standin=({blue_standin},{red_standin})'
    assert abs(red_standin - red_plain) < 0.05 * red_plain, f'plain=({blue_plain},{red_plain}) standin=({blue_standin},{red_standin})'
