"""The demo's full 3D view (#1765): Back leads to the set's page, and a tapped piece shows its panel."""
from contextlib import contextmanager
from functools import partial
import html
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import threading

import pytest

from brickwork.demo import export
from tests import rendered
from tests.test_model3d_controls_browser import _run_jobs

pytestmark = rendered.group
BASE = '/brick-work/demo/'
VIEW = re.compile(r'^/collection/item/([0-9]+)/3d\?')
CANVAS = 'canvas[data-bw-model3d]'
PANEL_NAME_JS = """(() => {
  const panel = document.querySelector('[data-bm-part-panel]');
  const name = panel && panel.querySelector('[data-bm-part-body] .bm-part-name');
  return panel && !panel.hidden && panel.getBoundingClientRect().width > 0 && name ? name.textContent.trim() : '';
})()"""


@pytest.fixture(scope='module')
def site(tmp_path_factory):
    root = tmp_path_factory.mktemp('demo3d')
    return root, export.export(root / 'brick-work' / 'demo', BASE, world='real')


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


@contextmanager
def _served(root):
    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(_Quiet, directory=str(root)))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield 'http://127.0.0.1:%d' % server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def _views(root, manifest):
    """(route, set id, page text) of every exported full 3D view."""
    out = root / 'brick-work' / 'demo'
    return [(route, found[1], (out / folder / 'index.html').read_text(encoding='utf-8'))
            for route, folder in manifest['pages'].items() if (found := VIEW.match(route))]


def test_back_and_the_saved_pieces(site):
    root, manifest = site
    out = root / 'brick-work' / 'demo'
    views = _views(root, manifest)
    assert views
    pieces = {}   # set id -> pieces in its model, as its Model tab says
    for _, set_id, text in views:
        found = re.search(r'<dt>Pieces in the model</dt><dd class="mono">([0-9]+)</dd>', text)
        if found:
            pieces[set_id] = int(found[1])
    for route, set_id, text in views:
        back = re.search(r'class="bc-detail-back" href="([^"]*)"', text)
        assert back and back[1] == BASE + manifest['pages'][f'/collection/item/{set_id}'] == f'{BASE}collection/item/{set_id}/', (route, back and back[1])
        url = re.search(r'data-bm-part-url="([^"]+)"', text)
        assert url, route
        key = export.key_of(url[1], BASE)
        assert key in manifest.get('parts', {}), (route, key)
        saved = json.loads((out / manifest['parts'][key]).read_text(encoding='utf-8'))
        assert len(saved['at']) == pieces[set_id], (route, len(saved['at']), pieces[set_id])
        assert all(0 <= index < len(saved['html']) for index in saved['at']), route
        for fragment in saved['html']:
            assert 'class="bm-part' in fragment, route
            for src in re.findall(r'<img[^>]*?\ssrc="([^"]*)"', fragment):
                src = html.unescape(src).split('?')[0]
                assert src.startswith(BASE) and (out / src[len(BASE):]).is_file(), (route, src)


def test_a_tapped_piece_shows_its_panel_and_back_leaves(site, tmp_path):
    chrome = rendered.chrome()
    root, manifest = site
    route = next(r for r in manifest['pages'] if r.startswith('/collection/item/5/3d?') and 'tab=model' in r)
    # The middle of the canvas may hit nothing, so a few points are tapped and what the panel said after each is kept.
    points = [(0.5, 0.5), (0.45, 0.55), (0.55, 0.45), (0.5, 0.62), (0.4, 0.5), (0.6, 0.55)]
    steps = [{'waitFor': "Boolean(document.querySelector('[data-bm-controls]:not([hidden])'))"}]
    for index, point in enumerate(points):
        steps += [{'click': CANVAS, 'at': point}, {'sleep': 700}, {'eval': PANEL_NAME_JS, 'as': f'name{index}'}]
    steps += [{'click': '.bc-detail-back'}, {'sleep': 1000},
              {'waitFor': f"location.pathname === '{BASE}collection/item/5/'", 'timeoutMs': 15000},
              {'eval': 'location.pathname', 'as': 'path'}]
    with _served(root) as server:
        result = _run_jobs(chrome, [{'url': server + BASE + manifest['pages'][route], 'steps': steps}], tmp_path)[0]
    values = result['values']
    shown = [values[f'name{i}'] for i in range(len(points)) if values[f'name{i}']]
    assert shown, values
    saved = set()
    for file in manifest['parts'].values():
        for fragment in json.loads((root / 'brick-work' / 'demo' / file).read_text(encoding='utf-8'))['html']:
            saved.update(html.unescape(n).strip() for n in re.findall(r'<h3 class="bm-part-name">(.*?)</h3>', fragment, re.S))
    assert set(shown) <= saved, (shown, sorted(saved)[:20])
    assert values['path'] == f'{BASE}collection/item/5/'
