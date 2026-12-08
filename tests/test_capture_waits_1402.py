"""Tests that scripts/capture_screens.cjs waits for visible pictures to finish loading (#1402)."""
import http.server
import json
from pathlib import Path
import struct
import subprocess
import threading
import time
import zlib

from PIL import Image
import pytest

from tests import rendered

ROOT = Path(__file__).resolve().parents[1]


def _png_bytes(w: int, h: int, rgb: tuple[int, int, int]) -> bytes:
    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    ihdr = chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
    idat = chunk(b'IDAT', zlib.compress((b'\x00' + bytes(rgb) * w) * h))
    return b'\x89PNG\r\n\x1a\n' + ihdr + idat + chunk(b'IEND', b'')


PNG_DATA = _png_bytes(200, 200, (200, 30, 90))


def _page(src: str) -> bytes:
    return (f'<!doctype html><html><body style="margin:0;background:#fff"><script>window.addEventListener("load",()=>{{'
            f'const i=document.createElement("img");i.src="{src}";i.width=200;i.height=200;'
            f'i.style.cssText="position:absolute;left:0;top:0";document.body.appendChild(i);}});</script></body></html>').encode('utf-8')


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code: int, ctype: str, body: bytes):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ('/', '/missing-page'):
            self._send(200, 'text/html; charset=utf-8', _page('/slow.png' if self.path == '/' else '/missing.png'))
        elif self.path == '/slow.png':
            time.sleep(1.5)
            self._send(200, 'image/png', PNG_DATA)
        else:
            self.send_response(404)
            self.end_headers()


@pytest.fixture
def server_url():
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f'http://127.0.0.1:{srv.server_address[1]}'
    finally:
        srv.shutdown()
        srv.server_close()


def _run(chrome: str, tmp_path: Path, job: dict) -> subprocess.CompletedProcess:
    jobs_file = tmp_path / 'jobs.json'
    jobs_file.write_text(json.dumps({'jobs': [job]}), encoding='utf-8')
    return subprocess.run(['node', str(ROOT / 'scripts' / 'capture_screens.cjs'), chrome, str(jobs_file)], capture_output=True, text=True)


@rendered.group
def test_waits_for_late_picture(server_url, tmp_path):
    """Late-inserted picture finishes loading before capture (must fail without the change)."""
    chrome = rendered.chrome()
    out = tmp_path / 'late.png'
    res = _run(chrome, tmp_path, {'url': server_url + '/', 'out': str(out), 'width': 800, 'height': 600, 'theme': 'light'})
    assert res.returncode == 0, res.stderr
    with Image.open(out) as im:
        r, g, b = im.convert('RGB').getpixel((100, 100))
    assert abs(r - 200) <= 6 and abs(g - 30) <= 6 and abs(b - 90) <= 6


@rendered.group
def test_picture_wait_timeout_fails(server_url, tmp_path):
    """Timed-out picture fails with src, url, and out in output and writes no PNG."""
    chrome = rendered.chrome()
    out = tmp_path / 'timeout.png'
    res = _run(chrome, tmp_path, {'url': server_url + '/', 'out': str(out), 'width': 800, 'height': 600, 'theme': 'light', 'picture_wait': 200})
    msg = res.stdout + res.stderr
    assert res.returncode != 0
    assert '/slow.png' in msg and (server_url + '/') in msg and str(out) in msg
    assert not out.exists()


@rendered.group
def test_missing_picture_404_passes(server_url, tmp_path):
    """404 picture is complete and does not block capture."""
    chrome = rendered.chrome()
    out = tmp_path / 'missing.png'
    res = _run(chrome, tmp_path, {'url': server_url + '/missing-page', 'out': str(out), 'width': 800, 'height': 600, 'theme': 'light'})
    assert res.returncode == 0, res.stderr
    assert out.exists()
    with Image.open(out) as im:
        assert im.format == 'PNG'
