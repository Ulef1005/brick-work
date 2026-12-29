"""Checks for the vendored zxing-wasm 3.1.9 reader and static/web/toni/bw-barcode.js."""
import hashlib
import json
from pathlib import Path
import re
import subprocess

from flask import Flask

from brickwork.demo.export import HOST_PATH, pattern
from brickwork.web.ui import bw_static
from tests import rendered

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / 'static'
VENDOR_DIR = STATIC_DIR / 'brickwork/vendor/zxing-wasm-3.1.9'
WASM = 'dist/reader/zxing_reader.wasm'
READER = 'dist/es/reader/index.js'
SHARE = 'dist/es/share.js'
LICENCES = {
    'LICENSE': 'MIT',
    'LICENSE-ZXingWasm-cpp': 'Apache',
    'LICENSE-zxing-cpp': 'Apache',
    'LICENSE-libzueci': 'Redistribution and use',
}

VENDORED = {
    'LICENSE': 'fb506e4ade12d7a9efa67c9d76a9a28c8e15d347ca49a69e48e29b40b34ad2ab',
    'LICENSE-ZXingWasm-cpp': '80caa1dd3fca8e626335ca3b936c97b71463241718f77d51589727a8cfd9b41b',
    'LICENSE-zxing-cpp': 'c6596eb7be8581c18be736c846fb9173b69eccf6ef94c5135893ec56bd92ba08',
    'LICENSE-libzueci': '2ebfa17b44ca4e33c3a0eaf5b12c589ccc9651a4e07dba9391b320aeac751292',
    READER: 'c22e2ef77f107112c4859cd08eeaa00a8df755dbc5c18ce09822372dd6a5f103',
    SHARE: '3fda73084acfcc32c2c8f70553744b9445735f5187b60332ea256a462a148824',
    WASM: '98354cd653ca45dd875673c34ab4b0e995672f3eda758d6ab79a1ed8b77811f1',
}


def _files():
    return {p.relative_to(VENDOR_DIR).as_posix(): p for p in VENDOR_DIR.rglob('*') if p.is_file()}


def _app():
    return Flask(__name__, static_folder=str(STATIC_DIR), static_url_path='/static')


def test_the_vendor_folder_holds_exactly_the_pinned_files():
    found = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in _files().items()}
    assert found == VENDORED


def test_the_vendor_root_holds_only_the_two_library_folders():
    """The brand asset check skips vendor/, so a stray folder or loose file is caught here."""
    entries = list((STATIC_DIR / 'brickwork/vendor').iterdir())
    assert {p.name for p in entries} == {'three-0.181.2', 'zxing-wasm-3.1.9'}
    assert all(p.is_dir() for p in entries)


def test_the_adr_states_the_sizes():
    sizes = {name: path.stat().st_size for name, path in _files().items()}
    total = sum(sizes.values())
    assert total == 1_047_365
    adr = (ROOT / 'docs/adr/0062-read-codes-with-zxing-wasm.md').read_text(encoding='utf-8')
    for size in (sizes[WASM], sizes[READER], sizes[SHARE], total):
        assert f'{size:,}' in adr


def test_the_files_are_served_from_the_app():
    app = _app()
    base = f'/static/{VENDOR_DIR.relative_to(STATIC_DIR).as_posix()}'
    with app.test_client() as client:
        with client.get(f'{base}/{WASM}') as response:
            assert response.status_code == 200
            assert response.mimetype == 'application/wasm'
        for script in (READER, SHARE):
            with client.get(f'{base}/{script}') as response:
                assert response.status_code == 200
                assert response.mimetype in ('text/javascript', 'application/javascript')
    with app.test_request_context():
        address = bw_static(f'brickwork/vendor/zxing-wasm-3.1.9/{WASM}')
    assert address.startswith(f'{base}/{WASM}?v=')


def test_the_service_worker_lists_the_module_and_no_vendored_file():
    sw_text = (STATIC_DIR / 'web/toni/sw.js').read_text(encoding='utf-8')
    match = re.search(r'const\s+ASSETS\s*=\s*(\[.*?\])\s*;', sw_text, re.DOTALL)
    assert match is not None, 'ASSETS array not found in static/web/toni/sw.js'
    assets = json.loads(re.sub(r',\s*\]', ']', match.group(1)))
    assert '/static/web/toni/bw-barcode.js' in assets
    for path in _files().values():
        assert f'/{path.relative_to(ROOT).as_posix()}' not in assets


def test_gitignore_keeps_the_dist_folder():
    lines = (ROOT / '.gitignore').read_text(encoding='utf-8').splitlines()
    assert '!static/brickwork/vendor/*/dist/' in lines


def test_the_notices_and_licences():
    notices = (ROOT / 'THIRD_PARTY_NOTICES.md').read_text(encoding='utf-8')
    for words in ('zxing-wasm 3.1.9', 'zxing-cpp', 'libzueci', 'stb_image'):
        assert words in notices
    for name, words in LICENCES.items():
        assert f'static/brickwork/vendor/zxing-wasm-3.1.9/{name}' in notices
        assert words in (VENDOR_DIR / name).read_text(encoding='utf-8')


def test_the_text_files_pass_the_demo_export_check():
    private = pattern()
    paths = [
        VENDOR_DIR / READER,
        VENDOR_DIR / SHARE,
        *(VENDOR_DIR / name for name in LICENCES),
        STATIC_DIR / 'web/toni/bw-barcode.js',
    ]
    for path in paths:
        for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
            assert not private.search(line), f'{path.name}:{number}: private pattern'
            assert not HOST_PATH.search(line), f'{path.name}:{number}: host path'


def test_bw_barcode_js_runtime():
    rendered.need_node()
    result = subprocess.run(
        ["node", "tests/toni_bw_barcode_runtime.cjs"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "bw-barcode runtime ok" in result.stdout
