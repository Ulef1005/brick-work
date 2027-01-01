"""#1969: real-Chrome tests of the drawn pictures of the tiles of "3D parts". Invented parts only; shapes are converted here, no network."""
import re

import pytest

from brickwork.core import part_shape
from brickwork.web import part_views
from tests import rendered
from tests.test_custom_set_browser import HELPERS_JS, _draw, _job
from tests.test_model3d_controls_browser import _run_jobs
from tests.test_part_shape import _library, _part
from tests.test_parts3d_browser import _serve
from tests.test_parts3d_one_browser import COMMON, CUBE
from tests.test_parts3d_page import BOULDERS, URL, app4, client, coll, pair  # noqa: F401  (the fixtures)

pytestmark = rendered.group

# Counts the POSTs that run at once and the WebGL contexts.
TRACK = r"""
window.__active = 0;
window.__most = 0;
window.__stub = (sent, url, init) => {
  if (sent.method !== 'POST') return null;
  window.__most = Math.max(window.__most, ++window.__active);
  return window.__real(url, init).finally(() => { window.__active -= 1; });
};
window.__contexts = [];
const context = HTMLCanvasElement.prototype.getContext;
HTMLCanvasElement.prototype.getContext = function (kind, ...rest) {
  const found = context.call(this, kind, ...rest);
  if (found && String(kind).startsWith('webgl') && !window.__contexts.includes(found)) window.__contexts.push(found);
  return found;
};
"""
# Every POST hangs until it is aborted, while `__hold` is true.
HANG = r"""
window.__hold = true;
window.__aborted = 0;
window.__stub = (sent, url, init) => (sent.method !== 'POST' || !window.__hold ? null : new Promise((resolve, reject) => {
  init.signal.addEventListener('abort', () => {
    window.__aborted += 1;
    reject(new DOMException('Stopped', 'AbortError'));
  });
}));
"""
BUSY = r"""
window.__busy = %d;
window.__stub = sent => (sent.method === 'POST' && window.__busy-- > 0 ? window.__json({state: 'busy', shape: 'own'}) : null);
"""


def _style(css):
    return f"""
document.addEventListener('DOMContentLoaded', () => document.head.append(Object.assign(document.createElement('style'), {{textContent: {css!r}}})));
"""


SMALL = _style('.bw-p3d-c{height:70px!important;overflow:hidden}')                  # every tile is in sight
TALL = _style('.bw-p3d-c{width:200px!important;margin-bottom:3000px!important}.bw-p3d-cards{grid-template-columns:minmax(0,1fr)!important}')


def _settle(time):
    return f"""
document.addEventListener('DOMContentLoaded', () => {{ document.querySelector('.bw-p3d').dataset.p3dSettleTiles = '{time}'; }});
"""


POSTS = "window.__sent.filter(s => s.method === 'POST').map(s => s.url)"
FILES = "window.__sent.filter(s => s.url.includes('shape.glb')).map(s => s.url)"
IDS = "[...document.querySelectorAll('.bw-p3d-c')].map(t => t.id)"
DRAWN = 'window.bwPart3dTiles && window.bwPart3dTiles.drawn()'
QUEUED = 'window.bwPart3dTiles.queued()'
CREDIT = "getComputedStyle(document.querySelector('[data-p3d-shapes-credit]')).display !== 'none'"
FAR = "performance.getEntriesByType('resource').map(e => e.name).filter(n => new URL(n).origin !== location.origin)"


def _posted(count):
    return f'{POSTS}.length >= {count}'


def _type(words):
    return f"""(() => {{
  const field = document.getElementById('bw-p3d-q');
  field.value = '{words}';
  field.dispatchEvent(new Event('input', {{bubbles: true}}));
}})()"""


def _items(urls):
    return ['p-' + re.search(r'/part/(\d+)/', url)[1] for url in urls]


@pytest.fixture
def shapes(pair):
    library = _library(pair)
    for number, _, _ in BOULDERS:
        _part(library, number, CUBE)
    return library


def _play(client, tmp_path, query, preload, steps):
    chrome = rendered.chrome()
    with _serve(client) as (base, _):
        results = _run_jobs(chrome, [{'url': f'{base}{URL}{query}', 'preload': COMMON + preload, 'waitViewer': False, 'steps': steps}], tmp_path)
    return results[0]['values']


# Whether a click on the picture in `box` reaches the link around it; the picture viewer of images.js stops it when it takes the picture for its own.
PRESS = """(() => {
  const img = document.querySelector('%s img'), link = img.closest('a');
  let reached = false;
  link.addEventListener('click', e => { reached = true; e.preventDefault(); });
  img.click();
  return [reached, !!document.querySelector('dialog[open]')];
})()"""


def test_a_click_on_a_picture_follows_the_link_of_its_tile(client, shapes, tmp_path):
    drawn = _play(client, tmp_path, '?q=boulder', TRACK, [
        {'waitFor': DRAWN + ' >= 1', 'timeoutMs': 90000},
        {'eval': PRESS % '.bw-p3d-c', 'as': 'pressed'},
    ])
    group = _play(client, tmp_path, '', TRACK, [
        {'waitFor': "document.querySelector('.bw-p3d-g img')", 'timeoutMs': 90000},
        {'eval': PRESS % '.bw-p3d-g', 'as': 'pressed'},
    ])
    assert drawn['pressed'] == group['pressed'] == [True, False]


def test_only_tiles_in_sight_are_asked_for(client, shapes, tmp_path):
    v = _play(client, tmp_path, '?q=boulder', TRACK + TALL, [
        {'waitFor': DRAWN + ' === 1', 'timeoutMs': 90000},
        {'sleep': 1000},
        {'eval': POSTS, 'as': 'first'},
        {'eval': "document.querySelectorAll('.bw-p3d-c')[3].scrollIntoView()"},
        {'waitFor': DRAWN + ' === 2', 'timeoutMs': 90000},
        {'eval': POSTS, 'as': 'second'},
        {'eval': IDS, 'as': 'ids'},
    ])
    assert _items(v['first']) == v['ids'][:1] and _items(v['second']) == [v['ids'][0], v['ids'][3]]


def test_list_order_one_at_a_time_and_one_context(client, coll, shapes, monkeypatch, tmp_path):
    stored = coll.item('parts', '99303')
    monkeypatch.setattr(part_views.add, 'decorate_rows', lambda db, rows: [dict(r, image=1 if r['item_id'] == stored else None) for r in rows])
    v = _play(client, tmp_path, '?q=boulder', TRACK + SMALL + _settle(8000), [
        {'sleep': 1500},
        {'eval': POSTS, 'as': 'early'},
        {'eval': CREDIT, 'as': 'hidden'},
        {'waitFor': DRAWN + ' === 8', 'timeoutMs': 180000},
        {'eval': POSTS, 'as': 'posts'},
        {'eval': IDS, 'as': 'ids'},
        {'eval': CREDIT, 'as': 'shown'},
        {'eval': 'window.__most', 'as': 'most'},
        {'eval': 'window.__contexts.filter(c => !c.isContextLost()).length', 'as': 'contexts'},
        {'eval': FAR, 'as': 'far'},
    ])
    assert v['early'] == [] and not v['hidden'] and v['shown']
    assert _items(v['posts']) == [i for i in v['ids'] if i != f'p-{stored}'] and len(v['posts']) == 8
    assert v['most'] == 1 and v['contexts'] == 1 and v['far'] == []


@pytest.mark.parametrize('read_only', [False, True])
def test_made_shapes_come_first_without_a_post(client, coll, shapes, monkeypatch, tmp_path, read_only):
    made = [coll.item('parts', number) for number in ('99305', '99308')]
    for item in made:
        assert part_shape.convert(coll.db, item)['state'] == 'ready'
    if read_only:
        monkeypatch.setattr(part_views, '_is_read_only', lambda: True)
    v = _play(client, tmp_path, '?q=boulder', TRACK + SMALL + _settle(100 if read_only else 60000), [
        {'waitFor': DRAWN + ' === 2', 'timeoutMs': 30000},
        {'sleep': 1000},
        {'eval': POSTS, 'as': 'posts'},
        {'eval': FILES, 'as': 'files'},
        {'eval': IDS, 'as': 'ids'},
    ])
    assert v['posts'] == []
    assert _items(v['files']) == [i for i in v['ids'] if i in {f'p-{item}' for item in made}]


def test_new_words_empty_the_queue(client, shapes, tmp_path):
    v = _play(client, tmp_path, '?q=boulder', HANG + SMALL, [
        {'waitFor': _posted(1), 'timeoutMs': 30000},
        {'eval': IDS, 'as': 'boulders'},
        {'eval': 'window.__hold = false'},
        {'eval': _type('quorl')},
        {'eval': QUEUED, 'as': 'queued'},
        {'waitFor': "new URLSearchParams(location.search).get('q') === 'quorl'"},
        {'sleep': 3000},
        {'eval': POSTS, 'as': 'posts'},
        {'eval': 'window.__aborted', 'as': 'aborted'},
    ])
    assert v['queued'] == 0 and v['aborted'] == 1
    assert len([i for i in _items(v['posts']) if i in v['boulders']]) == 1


@pytest.mark.parametrize('opening', [
    "document.querySelectorAll('.bw-p3d-c')[2].dispatchEvent(new PointerEvent('pointerdown', {bubbles: true}))",
    "(() => { addEventListener('click', e => e.preventDefault(), {once: true}); document.querySelectorAll('.bw-p3d-c')[2].click(); })()",
], ids=['pointerdown', 'click'])
def test_opening_a_part_stops_the_queue(client, shapes, tmp_path, opening):
    v = _play(client, tmp_path, '?q=boulder', HANG + SMALL + _settle(3000), [
        {'waitFor': _posted(1), 'timeoutMs': 30000},
        {'eval': opening},
        {'eval': QUEUED, 'as': 'queued'},
        {'sleep': 800},
        {'eval': POSTS, 'as': 'posts'},
        {'eval': 'window.__aborted', 'as': 'aborted'},
    ])
    assert v['queued'] == 0 and v['aborted'] == 1 and len(v['posts']) == 1


def test_a_print_keeps_the_neutral_tile(client, coll, shapes, tmp_path):
    v = _play(client, tmp_path, '?q=glyph&prints=1', TRACK, [
        {'waitFor': _posted(1), 'timeoutMs': 30000},
        {'sleep': 1500},
        {'eval': POSTS, 'as': 'posts'},
        {'eval': FILES, 'as': 'files'},
        {'eval': "document.querySelectorAll('.bw-p3d-nopic').length", 'as': 'neutral'},
    ])
    assert len(v['posts']) == 1 and v['files'] == [] and v['neutral'] == 1
    assert part_shape.state(coll.db, coll.item('parts', '99320'))['state'] == 'not_made'


def test_busy_then_ready(client, shapes, tmp_path):
    number = next(n for n, *rest in BOULDERS if any('lump' in str(x).lower() for x in rest))
    v = _play(client, tmp_path, f'?q={number}', BUSY % 2, [
        {'waitFor': DRAWN + ' === 1', 'timeoutMs': 90000},
        {'eval': POSTS, 'as': 'posts'},
    ])
    assert len(v['posts']) == 3


def test_busy_for_ever_ends(client, shapes, tmp_path):
    number = next(n for n, *rest in BOULDERS if any('lump' in str(x).lower() for x in rest))
    v = _play(client, tmp_path, f'?q={number}', BUSY % 1000, [
        {'waitFor': _posted(5), 'timeoutMs': 30000},
        {'sleep': 2500},
        {'eval': POSTS, 'as': 'posts'},
        {'eval': DRAWN, 'as': 'drawn'},
        {'eval': "document.querySelectorAll('.bw-p3d-nopic').length", 'as': 'neutral'},
    ])
    assert len(v['posts']) == 5 and v['drawn'] == 0 and v['neutral'] == 1


def test_a_part_without_a_shape_is_asked_once(client, pair, tmp_path):
    _library(pair)
    v = _play(client, tmp_path, '?q=quorl', TRACK + SMALL, [
        {'waitFor': 'window.bwPart3dTiles && ' + _posted(1) + ' && ' + QUEUED + ' === 0 && window.__active === 0', 'timeoutMs': 60000},
        {'sleep': 500},
        {'eval': POSTS, 'as': 'first'},
        {'eval': IDS, 'as': 'ids'},
        {'eval': _type('quorl zib')},
        {'waitFor': "new URLSearchParams(location.search).get('q') === 'quorl zib'"},
        {'sleep': 2500},
        {'eval': POSTS, 'as': 'second'},
    ])
    assert _items(v['first']) == v['ids'] and v['second'] == v['first']


def test_without_webgl_nothing_is_asked_for(client, coll, shapes, tmp_path):
    assert part_shape.convert(coll.db, coll.item('parts', '99301'))['state'] == 'ready'
    v = _play(client, tmp_path, '?q=boulder', 'HTMLCanvasElement.prototype.getContext = () => null;', [
        {'sleep': 2500},
        {'eval': POSTS, 'as': 'posts'},
        {'eval': FILES, 'as': 'files'},
    ])
    assert v['posts'] == [] and v['files'] == []


def test_the_drawn_picture_has_the_colour_of_the_search(client, shapes, tmp_path):
    pixels = """(() => {
  const img = document.querySelector('.bw-p3d-c img'), canvas = document.createElement('canvas');
  canvas.width = img.naturalWidth;
  canvas.height = img.naturalHeight;
  const paint = canvas.getContext('2d');
  paint.drawImage(img, 0, 0);
  const data = paint.getImageData(0, 0, canvas.width, canvas.height).data, found = new Map();
  let opaque = 0;
  for (let i = 0; i < data.length; i += 4) {
    if (data[i + 3] < 250) continue;
    opaque += 1;
    const colour = `${data[i]},${data[i + 1]},${data[i + 2]}`;
    found.set(colour, (found.get(colour) || 0) + 1);
  }
  const most = [...found].sort((a, b) => b[1] - a[1])[0][0].split(',').map(Number);
  return {size: [canvas.width, canvas.height], corner: data[3], opaque, most};
})()"""
    v = _play(client, tmp_path, '?q=boulder+zorv', '', [
        {'waitFor': DRAWN + ' === 1', 'timeoutMs': 90000},
        {'eval': pixels, 'as': 'picture'},
    ])
    picture = v['picture']
    assert picture['size'] == [320, 280] and picture['corner'] == 0 and picture['opaque'] > 3000
    assert all(abs(a - b) <= 40 for a, b in zip(picture['most'], (0x44, 0x55, 0x66))), picture


def test_a_picture_on_the_page_is_never_freed(client, coll, shapes, tmp_path):
    for number, _, _ in BOULDERS:      # made before: a tile whose shape takes too long on a slow computer stays without a picture
        assert part_shape.convert(coll.db, coll.item('parts', number))['state'] == 'ready'
    record = r"""
window.__made = [];
window.__freed = [];
const create = URL.createObjectURL.bind(URL), revoke = URL.revokeObjectURL.bind(URL);
URL.createObjectURL = blob => {
  const url = create(blob);
  window.__made.push(url);
  return url;
};
URL.revokeObjectURL = url => {
  window.__freed.push(url);
  revoke(url);
};
"""
    one_kept = r"""
document.addEventListener('DOMContentLoaded', () => { document.querySelector('.bw-p3d').dataset.p3dKeptTiles = '1'; });
"""
    shown = "[...document.querySelectorAll('img[data-p3d-drawn]')].map(img => img.src)"
    v = _play(client, tmp_path, '?q=boulder', SMALL + record + one_kept, [
        {'waitFor': DRAWN + ' >= 9', 'timeoutMs': 90000},
        {'eval': shown, 'as': 'first'},
        {'eval': 'window.__freed', 'as': 'early'},
        {'eval': _type('boulder zorv')},
        {'waitFor': "document.getElementById('bw-p3d-region').dataset.rgb && " + DRAWN + ' === 1', 'timeoutMs': 90000},
        {'eval': 'window.__made', 'as': 'made'},
        {'eval': 'window.__freed', 'as': 'freed'},
        {'eval': shown, 'as': 'second'},
    ])
    assert len(v['first']) >= 9 and not set(v['first']) & set(v['early'])
    assert [url for url in v['made'] if url not in v['freed']] == v['second']


def test_the_tiles_keep_their_size(client, coll, shapes, tmp_path):
    for number, _, _ in BOULDERS:
        assert part_shape.convert(coll.db, coll.item('parts', number))['state'] == 'ready'
    script = r"""
must(matchMedia(`(width: ${D}px)`).matches, `viewport is ${innerWidth}px, not ${D}px`);
await waitFor(() => window.bwPart3dTiles && window.bwPart3dTiles.drawn() > 0, 'a drawn picture', 50000);
const boxes = () => JSON.stringify([...document.querySelectorAll('.bw-p3d-c, .bw-p3d-c .bw-p3d-t')].map(e => {
  const r = e.getBoundingClientRect();
  return [r.left, r.top + scrollY, r.width, r.height].map(Math.round);
}));
const drawn = boxes();
for (const img of document.querySelectorAll('.bw-p3d-c img')) {
  img.replaceWith(Object.assign(document.createElement('span'), {className: 'bw-p3d-nopic', textContent: 'No picture'}));
}
must(drawn === boxes(), `the tiles changed at ${D}px: ${drawn} and ${boxes()}`);
"""
    with _serve(client) as (base, _):
        _draw(tmp_path, [_job(base, tmp_path, width, path=f'{URL}?q=boulder', width=width, wait='#bw-p3d-region',
                              script=HELPERS_JS + f'\nconst D = {width};\n' + script) for width in (375, 390, 1440)])
