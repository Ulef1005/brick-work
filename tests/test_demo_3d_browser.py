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
    several = False   # some model has more than one distinct tied fragment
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
        tied = set()
        for position, index in enumerate(saved['at']):
            line = re.search(r'<div class="bm-part"[^>]*?\sdata-instances="([^"]*)"', saved['html'][index])
            if not line:
                continue   # an untied piece
            covered = json.loads(html.unescape(line[1]))
            assert position in covered, (route, position, covered)
            assert all(saved['at'][other] == index for other in covered), (route, position, covered)
            tied.add(index)
        several = several or len(tied) > 1
        for fragment in saved['html']:
            assert 'class="bm-part' in fragment, route
            for src in re.findall(r'<img[^>]*?\ssrc="([^"]*)"', fragment):
                src = html.unescape(src).split('?')[0]
                assert src.startswith(BASE) and (out / src[len(BASE):]).is_file(), (route, src)
    assert several


class _Reply:
    def __init__(self, status_code, text=''):
        self.status_code, self.text = status_code, text

    def get_data(self, as_text=False):
        return self.text


def test_parts_of_saves_one_fragment_per_line_and_untied_piece():
    tied = '<div class="bm-part" data-instances="[0, 2]">tied</div>'
    first, second = '<div class="bm-part">first</div>', '<div class="bm-part">second</div>'
    replies = {0: _Reply(200, tied), 1: _Reply(200, first), 3: _Reply(200, second), 4: _Reply(404)}
    asked = []

    class Client:
        def get(self, url, base_url=None):
            asked.append(int(url.rsplit('inst=', 1)[1]))
            return replies[asked[-1]]

    pages = {'/x': '<div data-bm-part-url="/brick-work/demo/collection/item/5/3d/part?model=1">'}
    assert export.parts_of(Client(), BASE, pages) == {'/collection/item/5/3d/part?model=1': {'at': [0, 1, 0, 2], 'html': [tied, first, second]}}
    assert asked == [0, 1, 3, 4]


# Run once the page is ready, so the fetch wrapped here is the shim's: keeps each asked piece and counts the taps. The click comes after pointerup, where the viewer asks.
WATCH_TAPS_JS = f"""(() => {{
  window.__bwAsked = [];
  window.__bwTaps = 0;
  const shimFetch = window.fetch;
  window.fetch = (input, init) => {{
    const url = new URL(typeof input === 'string' ? input : input.url, location.href);
    if (url.pathname.endsWith('/3d/part')) window.__bwAsked.push(Number(url.searchParams.get('inst')));
    return shimFetch(input, init);
  }};
  document.addEventListener('click', event => {{ if (event.target.matches('{CANVAS}')) window.__bwTaps += 1; }}, true);
}})()"""
BEFORE_TAP_JS = "(() => { document.querySelector('[data-bm-part-body]').replaceChildren(); window.__bwBefore = window.__bwAsked.length; })()"


def test_a_tapped_piece_shows_its_panel_and_back_leaves(site, tmp_path):
    chrome = rendered.chrome()
    root, manifest = site
    route = next(r for r in manifest['pages'] if r.startswith('/collection/item/5/3d?') and 'tab=model' in r)
    # The middle of the canvas may hit nothing, so a few points are tapped and what the panel said after each is kept.
    points = [(0.5, 0.5), (0.45, 0.55), (0.55, 0.45), (0.5, 0.62), (0.4, 0.5), (0.6, 0.55)]
    steps = [{'waitFor': "Boolean(document.querySelector('[data-bm-controls]:not([hidden])'))"}, {'eval': WATCH_TAPS_JS}]
    for index, point in enumerate(points):
        done = f"window.__bwTaps === {index + 1} && (window.__bwAsked.length === window.__bwBefore || {PANEL_NAME_JS} !== '')"
        steps += [{'eval': BEFORE_TAP_JS}, {'click': CANVAS, 'at': point}, {'waitFor': done, 'timeoutMs': 15000},
                  {'eval': f'({{asked: window.__bwAsked.slice(window.__bwBefore), name: {PANEL_NAME_JS}}})', 'as': f'tap{index}'}]
    steps += [{'click': '.bc-detail-back'},
              {'waitFor': f"location.pathname === '{BASE}collection/item/5/'", 'timeoutMs': 15000},
              {'eval': 'location.pathname', 'as': 'path'}]
    with _served(root) as server:
        result = _run_jobs(chrome, [{'url': server + BASE + manifest['pages'][route], 'steps': steps}], tmp_path)[0]
    values = result['values']
    out = root / 'brick-work' / 'demo'
    page = (out / manifest['pages'][route] / 'index.html').read_text(encoding='utf-8')
    key = export.key_of(re.search(r'data-bm-part-url="([^"]+)"', page)[1], BASE)
    saved = json.loads((out / manifest['parts'][key]).read_text(encoding='utf-8'))
    hits = [tap for tap in (values[f'tap{i}'] for i in range(len(points))) if tap['asked']]
    assert hits, values
    for tap in hits:
        fragment = saved['html'][saved['at'][tap['asked'][-1]]]
        name = re.search(r'<h3 class="bm-part-name">(.*?)</h3>', fragment, re.S)[1]
        assert tap['name'].strip() == html.unescape(name).strip(), (tap, values)
    assert values['path'] == f'{BASE}collection/item/5/'


def test_a_failed_load_of_the_saved_pieces_is_tried_again(site, tmp_path):
    chrome = rendered.chrome()
    root, manifest = site
    route = next(r for r in manifest['pages'] if r.startswith('/collection/item/5/3d?') and 'tab=model' in r)
    # Before the shim: the first load of a part file answers 500, the second rejects, later ones pass.
    preload = """(() => {
      const real = window.fetch.bind(window);
      window.__bwPartLoads = 0;
      window.fetch = (input, init) => {
        const url = typeof input === 'string' ? input : input.url;
        if (!url.includes('/data/parts-')) return real(input, init);
        const load = ++window.__bwPartLoads;
        if (load === 1) return Promise.resolve(new Response('', {status: 500}));
        if (load === 2) return Promise.reject(new TypeError('offline'));
        return real(input, init);
      };
    })()"""
    ask = """(async () => {
      const url = new URL(document.querySelector('[data-bm-part-url]').dataset.bmPartUrl, location.href);
      url.searchParams.set('inst', '0');
      const statuses = [];
      for (let i = 0; i < 4; i++) statuses.push((await fetch(url.href)).status);
      return statuses;
    })()"""
    steps = [{'waitFor': "Boolean(window.BrickWorkDemo && document.querySelector('[data-bm-part-url]'))"},
             {'eval': ask, 'as': 'statuses'}, {'eval': 'window.__bwPartLoads', 'as': 'loads'}]
    with _served(root) as server:
        job = {'url': server + BASE + manifest['pages'][route], 'preload': preload, 'waitViewer': False, 'steps': steps}
        values = _run_jobs(chrome, [job], tmp_path)[0]['values']
    assert values == {'statuses': [404, 404, 200, 200], 'loads': 3}
