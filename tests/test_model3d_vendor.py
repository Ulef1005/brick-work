"""Checks for the vendored three.js 0.181.2 assets and importmap macro."""
import json
from pathlib import Path
import re

from flask import Flask, render_template_string
from jinja2 import FileSystemLoader

from brickwork.web.ui import bw_static

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / 'static'
VENDOR_DIR = STATIC_DIR / 'brickwork/vendor/three-0.181.2'

_REGEX_PREFIX_WORDS = frozenset({
    'return', 'case', 'throw', 'typeof', 'void', 'delete',
    'in', 'instanceof', 'new', 'yield', 'await', 'else', 'do',
    'export', 'default',
})
_REGEX_PREFIX_CHARS = set('(=,[;:!&|?{~^+-*%<>\n')

_IMPORT_FROM_RE = re.compile(
    r'(?:^|[;{}\n])\s*import(?:\s*\*\s*as\s+[\w$]+'
    r'|\s+[\w$]+(?:\s*,\s*(?:\*\s*as\s+[\w$]+|\{[^;{}]*\}))?'
    r'|\s*\{[^;{}]*\})\s*from\s*([\'"])([^\'"]+)\1',
)
_EXPORT_FROM_RE = re.compile(
    r'(?:^|[;{}\n])\s*export(?:\s*\*(?:\s*as\s+[\w$]+)?|\s*\{[^;{}]*\})\s*from\s*([\'"])([^\'"]+)\1',
)
_SIDE_EFFECT_IMPORT_RE = re.compile(
    r'(?:^|[;{}\n])\s*import\s*([\'"])([^\'"]+)\1',
)
_DYNAMIC_IMPORT_RE = re.compile(
    r'(?:^|[^\w$.])import\s*\(\s*([\'"])([^\'"]+)\1\s*\)',
)


def _strip_js_comments(source):
    """Remove // and /* */ comments while keeping string, template, and regex literals intact."""
    out = []
    i = 0
    n = len(source)
    can_start_regex = True
    while i < n:
        ch = source[i]
        if source.startswith('//', i):
            end = source.find('\n', i + 2)
            i = n if end == -1 else end
            continue
        if source.startswith('/*', i):
            end = source.find('*/', i + 2)
            if end == -1:
                break
            out.append('\n' if '\n' in source[i:end] else ' ')
            i = end + 2
            continue
        if ch in ("'", '"', '`'):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                c = source[i]
                out.append(c)
                i += 1
                if c == '\\' and i < n:
                    out.append(source[i])
                    i += 1
                elif c == quote:
                    break
            can_start_regex = False
            continue
        if ch == '/' and can_start_regex:
            j = i + 1
            in_class = False
            closed = False
            while j < n:
                c = source[j]
                if c == '\n':
                    break
                if c == '\\':
                    j += 2
                    continue
                if c == '[':
                    in_class = True
                elif c == ']' and in_class:
                    in_class = False
                elif c == '/' and not in_class:
                    closed = True
                    j += 1
                    break
                j += 1
            if closed:
                out.append(source[i:j])
                i = j
                can_start_regex = False
                continue
        if ch.isalnum() or ch in ('_', '$'):
            j = i + 1
            while j < n and (source[j].isalnum() or source[j] in ('_', '$')):
                j += 1
            word = source[i:j]
            out.append(word)
            i = j
            can_start_regex = word in _REGEX_PREFIX_WORDS
            continue
        out.append(ch)
        i += 1
        if ch not in (' ', '\t', '\r'):
            can_start_regex = ch in _REGEX_PREFIX_CHARS
    return ''.join(out)


VENDORED = {
    'LICENSE',
    'build/three.core.min.js',
    'build/three.module.min.js',
    'examples/jsm/controls/OrbitControls.js',
    'examples/jsm/environments/RoomEnvironment.js',
    'examples/jsm/libs/meshopt_decoder.module.js',
    'examples/jsm/loaders/GLTFLoader.js',
    'examples/jsm/utils/BufferGeometryUtils.js',
}


def test_the_vendor_folder_holds_exactly_the_pinned_files():
    """The brand asset check skips vendor/, so a stray or missing file is caught here."""
    root = STATIC_DIR / 'brickwork/vendor'
    found = {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}
    assert found == {f'three-0.181.2/{name}' for name in VENDORED}


def test_vendored_files_are_served():
    """Every file under static/brickwork/vendor/three-0.181.2/ is served with HTTP 200 and non-empty."""
    files = sorted(p for p in VENDOR_DIR.rglob('*') if p.is_file())
    assert files
    app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path='/static')
    with app.test_client() as client:
        for path in files:
            rel = path.relative_to(STATIC_DIR).as_posix()
            with client.get(f'/static/{rel}') as response:
                assert response.status_code == 200, f'Failed to serve /static/{rel}'
                assert len(response.data) > 0, f'Empty vendored file: /static/{rel}'


def test_vendored_js_imports_resolve():
    """Strip JS comments, then check all real import/export from clauses, side-effect imports, and static dynamic import() calls."""
    js_files = sorted(VENDOR_DIR.rglob('*.js'))
    assert js_files
    vendor_root = VENDOR_DIR.resolve()
    for js_file in js_files:
        stripped = _strip_js_comments(js_file.read_text(encoding='utf-8'))
        specifiers = []
        for pattern in (_IMPORT_FROM_RE, _EXPORT_FROM_RE, _SIDE_EFFECT_IMPORT_RE, _DYNAMIC_IMPORT_RE):
            for match in pattern.finditer(stripped):
                specifiers.append(match.group(2))
        for spec in specifiers:
            if spec.startswith('./') or spec.startswith('../'):
                target = (js_file.parent / spec).resolve()
                assert target.is_relative_to(vendor_root), f'{js_file}: {spec} escapes vendor directory'
                assert target.is_file(), f'{js_file}: missing relative import {spec}'
            else:
                assert spec == 'three' or spec.startswith('three/addons/'), (
                    f'{js_file}: unexpected bare specifier {spec!r}'
                )


def test_model3d_assets_macro_and_set_page_has_no_importmap():
    """Render model3d_assets() in a Flask request context and check all HTML templates under templates/ (including the set page templates) so importmap appears only in the macro definition and model3d_assets appears only there and in bw_collection_detail.html, bw_model_full.html, bw_parts3d.html, and bw_parts3d_one.html."""
    app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path='/static')
    app.jinja_loader = FileSystemLoader(str(ROOT / 'templates'))
    app.jinja_env.globals['bw_static'] = bw_static
    with app.test_request_context():
        rendered = render_template_string(
            "{% from 'web/toni/brickwork/collection_modules.html' import model3d_assets %}{{ model3d_assets() }}"
        )
    match = re.fullmatch(r'<script\s+type="importmap">\s*(.*?)\s*</script>', rendered.strip(), re.DOTALL)
    assert match is not None, f'Unexpected macro output: {rendered!r}'
    payload = json.loads(match.group(1))
    assert list(payload.keys()) == ['imports']
    imports = payload['imports']
    assert set(imports.keys()) == {'three', 'three/addons/'}
    assert imports['three'].startswith('/static/brickwork/vendor/three-0.181.2/build/three.module.min.js')
    assert '?v=' in imports['three']
    assert imports['three/addons/'] == '/static/brickwork/vendor/three-0.181.2/examples/jsm/'
    assert imports['three/addons/'].endswith('/')
    assert '?' not in imports['three/addons/']

    modules_path = ROOT / 'templates/web/toni/brickwork/collection_modules.html'
    detail_path = ROOT / 'templates/web/toni/web/bw_collection_detail.html'
    full_path = ROOT / 'templates/web/toni/web/bw_model_full.html'
    parts3d_path = ROOT / 'templates/web/toni/web/bw_parts3d.html'
    parts3d_one_path = ROOT / 'templates/web/toni/web/bw_parts3d_one.html'
    for html_file in sorted((ROOT / 'templates').rglob('*.html')):
        text = html_file.read_text(encoding='utf-8')
        if html_file == modules_path:
            without_macro = re.sub(r'\{%\s*macro\s+model3d_assets\(\)\s*%\}.*?\{%\s*endmacro\s*%\}', '', text, flags=re.DOTALL)
            assert 'importmap' not in without_macro
        else:
            assert 'importmap' not in text, f'{html_file} unexpectedly contains importmap'
            if html_file not in (detail_path, full_path, parts3d_path, parts3d_one_path):
                assert 'model3d_assets' not in text, f'{html_file} unexpectedly references model3d_assets'


def test_vendored_files_excluded_from_service_worker_assets():
    """None of the vendored files under three-0.181.2/ appears in static/web/toni/sw.js ASSETS."""
    sw_text = (STATIC_DIR / 'web/toni/sw.js').read_text(encoding='utf-8')
    match = re.search(r'const\s+ASSETS\s*=\s*(\[.*?\])\s*;', sw_text, re.DOTALL)
    assert match is not None, 'ASSETS array not found in static/web/toni/sw.js'
    assets = json.loads(re.sub(r',\s*\]', ']', match.group(1)))
    assert isinstance(assets, list) and assets
    files = sorted(p for p in VENDOR_DIR.rglob('*') if p.is_file())
    assert files
    for path in files:
        rel = path.relative_to(ROOT).as_posix()
        assert f'/{rel}' not in assets
        assert rel not in assets
