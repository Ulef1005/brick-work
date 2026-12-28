"""#2004: real-Chrome test of bw-barcode.js loading the vendored zxing-wasm reader, share.js and wasm file from the app."""
import json
from pathlib import Path
import threading
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from werkzeug.serving import make_server

from brickwork.web.ui import bw_static
from tests import rendered
from tests.test_parts3d_page import app4, coll, pair  # noqa: F401  (the fixtures)

pytestmark = rendered.group

ROOT = Path(__file__).resolve().parents[1]
PAGE_PATH = '/__barcode_test__'
IMAGE_PATH = '/__barcode_test__/ean13.png'
FIXTURE = ROOT / 'tests/fixtures/barcodes/ean13.png'


def test_bw_barcode_reads_ean13_from_local_vendor_files(app4):
    chrome = rendered.chrome()
    with app4.test_request_context():
        module_url = bw_static('web/toni/bw-barcode.js')
        reader_url = bw_static('brickwork/vendor/zxing-wasm-3.1.9/dist/es/reader/index.js')
        wasm_url = bw_static('brickwork/vendor/zxing-wasm-3.1.9/dist/reader/zxing_reader.wasm')

    html = (
        '<!doctype html>\n'
        '<meta charset="utf-8">\n'
        '<pre id="result"></pre>\n'
        '<script type="module">\n'
        f'import {{ readBarcode }} from {json.dumps(module_url)};\n'
        "const out = { result: null, error: '', resources: [] };\n"
        'try {\n'
        f'  const response = await fetch({json.dumps(IMAGE_PATH)});\n'
        '  if (!response.ok) throw new Error(`fetch failed: ${response.status}`);\n'
        '  const blob = await response.blob();\n'
        "  out.result = await readBarcode(blob, ['EAN13', 'UPCA', 'DataMatrix'], {\n"
        f'    reader: {json.dumps(reader_url)},\n'
        f'    wasm: {json.dumps(wasm_url)},\n'
        '  });\n'
        '} catch (error) {\n'
        '  out.error = String(error && error.stack ? error.stack : error);\n'
        '}\n'
        "out.resources = performance.getEntriesByType('resource').map((entry) => entry.name);\n"
        "document.getElementById('result').textContent = JSON.stringify(out);\n"
        '</script>\n'
    ).encode('utf-8')
    png = FIXTURE.read_bytes()

    def wsgi(environ, start_response):
        path = environ.get('PATH_INFO', '')
        if path == PAGE_PATH:
            start_response('200 OK', [('Content-Type', 'text/html; charset=utf-8'), ('Content-Length', str(len(html)))])
            return [html]
        if path == IMAGE_PATH:
            start_response('200 OK', [('Content-Type', 'image/png'), ('Content-Length', str(len(png)))])
            return [png]
        return app4(environ, start_response)

    server = make_server('127.0.0.1', 0, wsgi, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f'http://127.0.0.1:{server.server_port}'
    try:
        dom = rendered.dump_dom(chrome, f'{origin}{PAGE_PATH}', budget_ms=20000)
    finally:
        server.shutdown()
        server.server_close()

    node = BeautifulSoup(dom, 'html.parser').find('pre', id='result')
    assert node is not None and node.text, 'missing #result JSON in DOM'
    data = json.loads(node.text)
    assert data['error'] == '', data['error']
    assert data['result'] == {'format': 'EAN13', 'text': '4006381333931'}
    resources = data['resources']
    assert resources, 'no resources recorded'
    assert all(url.startswith(origin + '/') for url in resources), resources
    paths = [urlsplit(url).path for url in resources]
    assert any(p.endswith('/dist/es/reader/index.js') for p in paths), resources
    assert any(p.endswith('/dist/es/share.js') for p in paths), resources
    assert any(p.endswith('/dist/reader/zxing_reader.wasm') for p in paths), resources
