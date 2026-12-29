"""#2006: the camera scan of the Scan tab: its runtime test under node, and how the page and the service worker load it."""
from pathlib import Path
import subprocess

from tests import rendered

ROOT = Path(__file__).resolve().parents[1]


def test_bw_add_camera_runtime():
    result = subprocess.run([rendered.need_node(), str(ROOT / 'tests/toni_bw_add_camera_runtime.cjs')],
                            capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert result.returncode == 0, result.stderr or result.stdout


def test_bw_add_camera_is_loaded_after_the_scan_script_and_kept_by_the_service_worker():
    page = (ROOT / 'templates/web/toni/web/bw_add.html').read_text(encoding='utf-8')
    assert page.index("web/toni/bw-add-scan.js") < page.index("web/toni/bw-add-camera.js")
    for address in ('web/toni/bw-barcode.js', 'brickwork/vendor/zxing-wasm-3.1.9/dist/es/reader/index.js',
                    'brickwork/vendor/zxing-wasm-3.1.9/dist/reader/zxing_reader.wasm'):
        assert f"bw_static('{address}')" in page
    assert '"/static/web/toni/bw-add-camera.js"' in (ROOT / 'static/web/toni/sw.js').read_text(encoding='utf-8')
