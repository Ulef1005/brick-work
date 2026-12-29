"""#1969: real-Chrome tests of the page of one part in 3D. Invented parts only; the shape is converted here, no network."""
from PIL import Image
import pytest

from brickwork.core import part_inventory
from brickwork.web import part_views
from tests import rendered
from tests.app4 import app4, client, coll  # noqa: F401  (the fixtures)
from tests.test_custom_set_browser import HELPERS_JS, _draw, _job
from tests.test_model3d_controls_browser import _diff_fraction, _run_jobs
from tests.test_part_shape import _part
from tests.test_parts3d_browser import _serve
from tests.test_parts3d_one import URL, _colour, _get, boulder, lib  # noqa: F401  (the fixtures)
from tests.test_parts3d_page import pair  # noqa: F401  (the fixture)

pytestmark = rendered.group

# A box, so that faces are seen from every side, and a printed square just above its top (LDraw: -y is up).
CUBE = ''.join(f'4 16 {corners}\n' for corners in (
    '-20 0 -20 20 0 -20 20 0 20 -20 0 20', '-20 24 -20 -20 24 20 20 24 20 20 24 -20', '-20 0 -20 -20 24 -20 20 24 -20 20 0 -20',
    '-20 0 20 20 0 20 20 24 20 -20 24 20', '-20 0 -20 -20 0 20 -20 24 20 -20 24 -20', '20 0 -20 20 24 -20 20 24 20 20 0 20'))
CUBE += ''.join(f'2 24 {ends}\n' for ends in ('-20 0 -20 20 0 -20', '20 0 -20 20 0 20', '20 0 20 -20 0 20', '-20 0 20 -20 0 -20',
                                              '-20 0 -20 -20 24 -20', '20 0 -20 20 24 -20', '20 0 20 20 24 20', '-20 0 20 -20 24 20'))
PRINT = '4 900 -12 -1 -12 12 -1 -12 12 -1 12 -12 -1 12\n'

COMMON = r"""
Element.prototype.setPointerCapture = function () {};
Element.prototype.releasePointerCapture = function () {};
window.__sent = [];
window.__real = window.fetch.bind(window);
window.__stub = () => null;
window.fetch = (url, init = {}) => {
  const sent = {url: String(url), method: init.method || 'GET', body: init.body || ''};
  window.__sent.push(sent);
  return window.__stub(sent, url, init) || window.__real(url, init);
};
window.__json = data => Promise.resolve(new Response(JSON.stringify(data), {headers: {'Content-Type': 'application/json'}}));
"""
HELD = r"""
const gate = new Promise(resolve => { window.__release = resolve; });
window.__stub = (sent, url, init) => (sent.method === 'POST' ? gate.then(() => window.__real(url, init)) : null);
"""
BUSY = r"""
window.__busy = 2;
window.__stub = sent => (sent.method === 'POST' && window.__busy-- > 0 ? window.__json({state: 'busy', shape: 'own'}) : null);
"""

READY = 'Boolean(window.bwPart3d && window.bwPart3d.ready)'
STAGE = "(() => { const r = document.querySelector('[data-p3d-stage]').getBoundingClientRect(); return [r.width, r.height]; })()"
STATE = """(() => {
  const at = name => document.querySelector(`[data-p3d-${name}]`);
  return {flat: getComputedStyle(at('flat')).display !== 'none', src: at('flat').getAttribute('src'),
    canvas: document.querySelectorAll('.bw-p3d-stage canvas').length, tools: getComputedStyle(at('tools')).display !== 'none',
    credit: getComputedStyle(at('credit')).display === 'none' ? '' : at('credit').textContent.replace(/\\s+/g, ' ').trim(),
    said: [...document.querySelectorAll('[data-p3d-say]:not([hidden])')].map(n => n.dataset.p3dSay),
    posts: window.__sent.filter(s => s.method === 'POST').length, sent: window.__sent.length};
})()"""


def _visible(key):
    return f"""Boolean(document.querySelector('[data-p3d-say="{key}"]:not([hidden])'))"""


def _click(selector):
    return f'document.querySelector({selector!r}).click()'


def _drag(kind, pointer):
    return f"""(() => {{
  const c = document.querySelector('.bw-p3d-stage canvas'), r = c.getBoundingClientRect(), before = bwPart3d.azimuth();
  const fire = (name, x, buttons) => c.dispatchEvent(new PointerEvent(name, {{bubbles: true, cancelable: true, pointerId: {pointer},
    pointerType: '{kind}', isPrimary: true, button: name === 'pointermove' ? -1 : 0, buttons, clientX: x, clientY: r.top + r.height / 2}}));
  fire('pointerdown', r.left + 40, 1);
  fire('pointermove', r.left + 110, 1);
  fire('pointerup', r.left + 110, 0);
  return Math.abs(bwPart3d.azimuth() - before);
}})()"""


def _key(key):
    return f"""(() => {{
  const before = [bwPart3d.azimuth(), bwPart3d.distance()];
  document.querySelector('.bw-p3d-stage canvas').dispatchEvent(new KeyboardEvent('keydown', {{key: '{key}', bubbles: true, cancelable: true}}));
  return {{turned: Math.abs(bwPart3d.azimuth() - before[0]), from: before[1], to: bwPart3d.distance()}};
}})()"""


def _wheel():
    return """(() => {
  const c = document.querySelector('.bw-p3d-stage canvas'), before = bwPart3d.distance();
  const event = new WheelEvent('wheel', {bubbles: true, cancelable: true, deltaY: -240});
  c.dispatchEvent(event);
  return {taken: event.defaultPrevented, moved: Math.abs(bwPart3d.distance() - before)};
})()"""


@pytest.fixture
def printed(lib):
    config = lib / 'LDConfig.ldr'
    lines = [line for line in config.read_text(encoding='utf-8').splitlines() if ' CODE 900 ' not in ' '.join(line.split()) + ' ']
    lines.append('0 !COLOUR Syn_Print CODE 900 VALUE #00FF00 EDGE #333333')
    config.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    _part(lib, '99301', CUBE + PRINT)
    return lib


@pytest.fixture
def three_colours(monkeypatch):
    colours = [{**_colour('Red', 9001), 'rgb': 'C91A09'}, {**_colour('Clear Blue', 9002), 'rgb': '0020A0', 'is_trans': True},
               {**_colour('Black', 9003), 'rgb': '05131D'}]
    monkeypatch.setattr(part_inventory, 'offered_colours', lambda db, item: colours)
    monkeypatch.setattr(part_views.add, 'decorate_rows', lambda db, rows: [dict(r, image=r['color_id'] or 1) for r in rows])


def _play(client, tmp_path, item, jobs):
    """`jobs` is a list of `(preload, steps)`; every step list runs on a fresh load of the page."""
    chrome = rendered.chrome()
    with _serve(client) as (base, seen):
        results = _run_jobs(chrome, [{'url': f'{base}{URL}{item}', 'preload': COMMON + preload, 'waitViewer': False, 'steps': steps}
                                     for preload, steps in jobs], tmp_path)
    return [r['values'] for r in results], seen


def test_shape_colours_and_turning(client, boulder, printed, three_colours, tmp_path):
    first_shot, second_shot = str(tmp_path / 'red.png'), str(tmp_path / 'blue.png')
    steps = [
        {'waitFor': 'window.__sent.some(s => s.method === "POST")'},
        {'eval': STATE, 'as': 'waiting'},
        {'eval': STAGE, 'as': 'stage0'},
        {'eval': 'window.__release()'},
        {'waitFor': READY, 'timeoutMs': 90000},
        {'sleep': 800},
        {'eval': STATE, 'as': 'shown'},
        {'eval': STAGE, 'as': 'stage1'},
        {'eval': 'bwPart3d.colours()', 'as': 'red'},
        {'shot': '.bw-p3d-stage canvas', 'out': first_shot},
        {'eval': 'performance.getEntriesByType("resource").length', 'as': 'loaded0'},
        {'eval': _click('[data-colour="9002"]')},
        {'sleep': 600},
        {'shot': '.bw-p3d-stage canvas', 'out': second_shot},
        {'eval': STATE, 'as': 'painted'},
        {'eval': 'performance.getEntriesByType("resource").length', 'as': 'loaded1'},
        {'eval': 'bwPart3d.colours()', 'as': 'blue'},
        {'eval': """({search: location.search, sentence: document.querySelector('[data-p3d-sentence]').textContent,
          part: document.querySelector('[data-p3d-part]').getAttribute('href'),
          checked: document.querySelector('[role="radio"][aria-checked="true"]').dataset.colour,
          label: document.querySelector('.bw-p3d-stage canvas').getAttribute('aria-label')})""", 'as': 'page'},
        {'eval': _click('[data-colour="9003"]')},
        {'eval': 'bwPart3d.colours()', 'as': 'black'},
        {'eval': _drag('mouse', 1), 'as': 'mouse'},
        {'eval': 'document.activeElement.blur()'},
        {'eval': _wheel(), 'as': 'wheel_away'},
        {'eval': _drag('touch', 7), 'as': 'touch'},
        {'eval': _wheel(), 'as': 'wheel_focused'},
        {'eval': _key('ArrowLeft'), 'as': 'arrow'},
        {'eval': _key('+'), 'as': 'plus'},
        {'eval': _key('-'), 'as': 'minus'},
        {'eval': _key('0'), 'as': 'zero'},
        {'eval': 'bwPart3d.azimuth()', 'as': 'still0'},
        {'sleep': 500},
        {'eval': 'window.__still = bwPart3d.azimuth()', 'as': 'still1'},
        {'eval': _click('[data-p3d-spin]')},
        # A step per frame is capped, so a slow machine turns the part slowly: wait for the turn, not for a time.
        {'waitFor': 'Math.abs(bwPart3d.azimuth() - window.__still) > 0.02', 'timeoutMs': 30000},
        {'eval': 'bwPart3d.azimuth()', 'as': 'spun'},
        {'eval': _drag('mouse', 1)},
        {'eval': 'document.querySelector("[data-p3d-spin]").getAttribute("aria-pressed")', 'as': 'after_drag'},
        {'eval': 'performance.getEntriesByType("resource").map(e => e.name).filter(n => new URL(n).origin !== location.origin)', 'as': 'far'},
    ]
    (v,), _ = _play(client, tmp_path, boulder, [(HELD, steps)])

    assert v['waiting']['flat'] and not v['waiting']['canvas'] and not v['waiting']['tools'] and not v['waiting']['credit']
    assert v['waiting']['said'] == ['making']
    assert not v['shown']['flat'] and v['shown']['canvas'] == 1 and v['shown']['tools'] and v['shown']['said'] == []
    assert v['shown']['credit'] == 'Shape: Jane Doe · CC BY 4.0 · LDraw.org · converted'
    assert v['stage0'] == v['stage1'] and v['stage0'][1] > 0

    def part(name, **wanted):
        return [m for m in v[name] if all(m[k] == value for k, value in wanted.items())]

    assert part('red', neutral=True)[0]['hex'] == 'c91a09' and part('red', neutral=True)[0]['opacity'] == 1
    assert part('blue', neutral=True)[0]['hex'] == '0020a0' and part('blue', neutral=True)[0]['opacity'] < 1
    assert part('black', neutral=True)[0]['opacity'] == 1
    assert part('red', code='900', edge=False) and part('red', code='900', edge=False) == part('blue', code='900', edge=False)
    assert part('red', edge=True)[0]['hex'] != part('blue', edge=True)[0]['hex']
    assert _diff_fraction(Image.open(first_shot), Image.open(second_shot)) > 0.02
    assert v['painted']['sent'] == v['shown']['sent'] and v['loaded0'] == v['loaded1'] and v['painted']['src'] == v['shown']['src']
    assert 'colour=9002' in v['page']['search'] and v['page']['sentence'].startswith('Clear Blue.') and v['page']['checked'] == '9002'
    assert v['page']['part'].endswith('colour=9002')
    assert v['page']['label'] == '3D shape of part 99301 in Clear Blue. Turn it with the arrow keys.'

    assert v['mouse'] > 0.05 and v['touch'] > 0.05 and v['arrow']['turned'] > 0.05
    assert not v['wheel_away']['taken'] and v['wheel_away']['moved'] < 1e-6 and v['wheel_focused']['moved'] > 0
    assert v['plus']['to'] < v['plus']['from'] and v['minus']['to'] > v['minus']['from']
    assert abs(v['still0'] - v['still1']) < 1e-9 and abs(v['spun'] - v['still1']) > 0.02 and v['after_drag'] == 'false'
    assert v['far'] == []


def test_swatch_colours_on_the_canvas(client, boulder, lib, monkeypatch, tmp_path):
    _part(lib, '99301', CUBE)
    # Not C91A09: its blue channel (9) lifts past +16 from dielectric specular reflection on the top face.
    swatches = [('Medium Azure', 9011, '36AEBF'), ('White', 9012, 'FFFFFF'), ('Red', 9013, 'CC3333')]
    monkeypatch.setattr(part_inventory, 'offered_colours', lambda db, item: [{**_colour(n, i), 'rgb': rgb} for n, i, rgb in swatches])
    steps = [{'waitFor': READY, 'timeoutMs': 90000}, {'sleep': 500}]
    for _, code, _ in swatches:
        steps += [{'eval': _click(f'[data-colour="{code}"]')}, {'sleep': 400},
                  {'shot': '.bw-p3d-stage canvas', 'out': str(tmp_path / f'{code}.png')}]
    _play(client, tmp_path, boulder, [('', steps)])
    for name, code, rgb in swatches:
        image = Image.open(tmp_path / f'{code}.png').convert('RGB')
        ground = image.getpixel((0, 0))
        most = max((count, colour) for count, colour in image.getcolors(image.width * image.height) if colour != ground)[1]
        wanted = tuple(int(rgb[i:i + 2], 16) for i in (0, 2, 4))
        assert all(abs(a - b) <= 16 for a, b in zip(most, wanted)), f'{name}: {most} vs {wanted} (ground {ground})'


def test_busy_then_ready(client, boulder, printed, tmp_path):
    then_ready = [
        {'waitFor': _visible('making')},
        {'waitFor': READY, 'timeoutMs': 90000},
        {'eval': STATE, 'as': 'state'},
    ]
    (first,), _ = _play(client, tmp_path, boulder, [(BUSY, then_ready)])
    assert first['state']['posts'] == 3 and first['state']['said'] == []


def test_busy_for_too_long(client, boulder, printed, tmp_path):
    too_long = [
        {'waitFor': "Boolean(document.querySelector('[data-p3d-one]'))"},        # the page may still be loading
        {'eval': "document.querySelector('[data-p3d-one]').dataset.p3dGive = '100'"},
        {'waitFor': _visible('busy'), 'timeoutMs': 30000},
        {'eval': STATE, 'as': 'busy'},
        {'eval': 'window.__busy = 0'},
        {'eval': _click('[data-p3d-say="busy"] [data-p3d-retry]')},
        {'waitFor': READY, 'timeoutMs': 90000},
    ]
    (second,), _ = _play(client, tmp_path, boulder, [(BUSY + 'window.__busy = 1000;', too_long)])
    assert second['busy']['said'] == ['busy'] and not second['busy']['canvas']


def test_failed_and_try_again(client, boulder, lib, three_colours, tmp_path):
    _part(lib, '99301', '2 24 0 0 0 20 0 0\n')                      # no surface
    # The first POST is answered by the test, "Try again" reaches the server.
    failing = r"""
window.__fail = true;
window.__stub = sent => (sent.method === 'POST' && window.__fail ? window.__json({state: 'failed', shape: 'own'}) : null);
"""
    failed = [
        {'waitFor': _visible('failed')},
        {'eval': STATE, 'as': 'failed'},
        {'eval': 'window.__fail = false'},
        {'eval': """(() => {
          const button = document.querySelector('[data-p3d-say="failed"] [data-p3d-retry]');
          button.focus();
          button.click();
          return document.activeElement.hasAttribute('data-p3d-says');
        })()""", 'as': 'focused'},
        {'waitFor': _visible('failed') + ' && window.__sent.filter(s => s.method === "POST").length === 2', 'timeoutMs': 90000},
        {'eval': 'window.__sent.filter(s => s.method === "POST").map(s => JSON.parse(s.body).retry === true)', 'as': 'retries'},
    ]
    (v,), _ = _play(client, tmp_path, boulder, [(failing, failed)])
    assert v['failed']['flat'] and not v['failed']['canvas'] and v['failed']['said'] == ['failed'] and v['retries'] == [False, True]
    assert v['focused'] is True


def test_a_missing_file_and_a_lost_context(client, boulder, printed, three_colours, tmp_path):
    missing = r"""
window.__gone = true;
window.__stub = sent => (window.__gone && sent.url.includes('shape.glb') ? Promise.resolve(new Response('', {status: 404})) : null);
"""
    steps = [
        {'waitFor': _visible('failed'), 'timeoutMs': 90000},
        {'eval': STATE, 'as': 'gone'},
        {'eval': 'window.__gone = false'},
        {'eval': _click('[data-p3d-say="failed"] [data-p3d-retry]')},
        {'waitFor': READY, 'timeoutMs': 90000},
        {'eval': "document.querySelector('.bw-p3d-stage canvas').getContext('webgl2').getExtension('WEBGL_lose_context').loseContext()"},
        {'waitFor': _visible('no_webgl')},
        {'eval': STATE, 'as': 'lost'},
    ]
    (v,), _ = _play(client, tmp_path, boulder, [(missing, steps)])
    for name in ('gone', 'lost'):
        assert v[name]['flat'] and not v[name]['canvas'] and not v[name]['tools'] and not v[name]['credit'], name


def test_without_webgl_the_flat_picture_follows_the_colour(client, boulder, lib, three_colours, tmp_path):
    blind = 'HTMLCanvasElement.prototype.getContext = () => null;'
    steps = [
        {'waitFor': _visible('no_webgl')},
        {'eval': STATE, 'as': 'before'},
        {'eval': _click('[data-colour="9002"]')},
        {'sleep': 500},
        {'eval': STATE, 'as': 'after'},
        {'eval': "document.querySelector('[data-colour=\"9002\"]').dataset.picture", 'as': 'picture'},
        {'eval': 'location.search', 'as': 'search'},
    ]
    (v,), seen = _play(client, tmp_path, boulder, [(blind, steps)])
    assert v['before']['flat'] and not v['before']['canvas'] and v['after']['posts'] == 0
    assert v['after']['src'] == v['picture'] != v['before']['src'] and 'colour=9002' in v['search']
    assert not [t for t in seen if '/shape' in t]


def test_a_broken_shape_file_says_failed(client, boulder, printed, three_colours, tmp_path):
    broken = r"""
window.__stub = sent => (sent.url.includes('shape.glb')
  ? Promise.resolve(new Response(new Uint8Array([1, 2, 3, 4]), {status: 200, headers: {'Content-Type': 'model/gltf-binary'}})) : null);
"""
    steps = [
        {'waitFor': _visible('failed'), 'timeoutMs': 90000},
        {'eval': STATE, 'as': 'broken'},
    ]
    (v,), _ = _play(client, tmp_path, boulder, [(broken, steps)])
    assert v['broken']['said'] == ['failed'] and v['broken']['canvas'] == 0 and v['broken']['flat'] and not v['broken']['tools']


def test_error_after_renderer_loses_context_and_says_failed(client, boulder, printed, three_colours, tmp_path):
    preload = r"""
window.__contexts = [];
const context = HTMLCanvasElement.prototype.getContext;
HTMLCanvasElement.prototype.getContext = function (kind, ...rest) {
  const found = context.call(this, kind, ...rest);
  if (found && String(kind).startsWith('webgl') && !window.__contexts.includes(found)) window.__contexts.push(found);
  return found;
};
window.ResizeObserver = class { constructor() { throw new Error('observer boom'); } };
"""
    steps = [
        {'waitFor': _visible('failed'), 'timeoutMs': 90000},
        {'eval': STATE, 'as': 'failed'},
        {'eval': '({count: window.__contexts.length, alive: window.__contexts.filter(c => !c.isContextLost()).length})', 'as': 'contexts'},
    ]
    (v,), _ = _play(client, tmp_path, boulder, [(preload, steps)])
    assert v['failed']['said'] == ['failed'] and v['failed']['canvas'] == 0 and v['failed']['flat'] and not v['failed']['tools']
    assert v['contexts']['count'] >= 2 and v['contexts']['alive'] == 0


def test_without_webgl_picture_kind_text_and_alt(client, boulder, lib, monkeypatch, tmp_path):
    blind = 'HTMLCanvasElement.prototype.getContext = () => null;'
    colours = [{**_colour('Red', 9001), 'rgb': 'C91A09'}, {**_colour('Blue', 9002), 'rgb': '0020A0'}]
    monkeypatch.setattr(part_inventory, 'offered_colours', lambda db, item: colours)
    read = """(() => {
      const flat = document.querySelector('[data-p3d-flat]'), nopic = document.querySelector('[data-p3d-nopic]');
      return {flat: getComputedStyle(flat).display !== 'none', src: flat.getAttribute('src'), alt: flat.alt,
        nopic: getComputedStyle(nopic).display !== 'none',
        noWebgl: document.querySelector('[data-p3d-say="no_webgl"] p').textContent,
        none: document.querySelector('[data-p3d-say="none"] p').textContent};
    })()"""
    steps = [
        {'waitFor': _visible('no_webgl')},
        {'eval': read, 'as': 'first'},
        {'eval': _click('[data-colour="9002"]')},
        {'eval': read, 'as': 'second'},
    ]
    monkeypatch.setattr(part_views.add, 'decorate_rows', lambda db, rows: [
        dict(r, image=9001 if r['color_id'] == 9001 else 1) for r in rows])
    (own_plain,), _ = _play(client, tmp_path, boulder, [(blind, steps)])
    assert own_plain['first']['flat'] and not own_plain['first']['nopic'] and own_plain['first']['alt'] == 'Part 99301 in Red'
    assert own_plain['first']['noWebgl'] == 'This browser cannot show 3D. You see the catalogue’s picture in the chosen colour.'
    assert own_plain['first']['none'] == 'LDraw.org has no 3D shape for this part. You see the catalogue’s picture.'
    assert own_plain['second']['flat'] and not own_plain['second']['nopic'] and own_plain['second']['alt'] == 'Part 99301'
    assert own_plain['second']['noWebgl'] == 'This browser cannot show 3D. You see the catalogue’s picture.'
    assert own_plain['second']['none'] == 'LDraw.org has no 3D shape for this part. You see the catalogue’s picture.'
    assert own_plain['second']['src'] != own_plain['first']['src']

    monkeypatch.setattr(part_views.add, 'decorate_rows', lambda db, rows: [
        dict(r, image=9001 if r['color_id'] == 9001 else None) for r in rows])
    (own_none,), _ = _play(client, tmp_path, boulder, [(blind, steps)])
    assert own_none['first']['flat'] and not own_none['first']['nopic'] and own_none['first']['alt'] == 'Part 99301 in Red'
    assert own_none['first']['noWebgl'] == 'This browser cannot show 3D. You see the catalogue’s picture in the chosen colour.'
    assert not own_none['second']['flat'] and own_none['second']['src'] is None and own_none['second']['nopic']
    assert own_none['second']['alt'] == 'Part 99301'
    assert own_none['second']['noWebgl'] == 'This browser cannot show 3D.'
    assert own_none['second']['none'] == 'LDraw.org has no 3D shape for this part.'


@pytest.mark.parametrize('case', ['no_library', 'none'])
def test_states_without_a_shape_ask_for_nothing(client, coll, pair, tmp_path, request, case):
    if case == 'none':
        request.getfixturevalue('lib')
    item = coll.item('parts', '99302' if case == 'none' else '99301')
    steps = [{'waitFor': 'Boolean(window.bwPart3d)'}, {'sleep': 500}, {'eval': STATE, 'as': 'state'}]
    (v,), _ = _play(client, tmp_path, item, [('', steps)])
    assert v['state']['said'] == [case] and not v['state']['canvas'] and not v['state']['posts'] and not v['state']['tools']


def test_reduced_motion_has_no_spin(client, boulder, printed, tmp_path):
    reduced = r"""
const media = window.matchMedia.bind(window);
window.matchMedia = query => (query.includes('reduced-motion') ? {matches: true, addEventListener() {}} : media(query));
"""
    steps = [
        {'waitFor': READY, 'timeoutMs': 90000},
        {'eval': _key('s')},
        {'eval': """[getComputedStyle(document.querySelector("[data-p3d-spin]")).display,
          document.querySelector("[data-p3d-spin]").getAttribute("aria-pressed")]""", 'as': 'spin'},
    ]
    (v,), _ = _play(client, tmp_path, boulder, [(reduced, steps)])
    assert v['spin'] == ['none', 'false']


def test_without_the_script_the_flat_picture_stays(client, boulder, lib, three_colours):
    soup = _get(client, boulder)
    assert not soup.select_one('[data-p3d-flat]').has_attr('hidden') and soup.select_one('[data-p3d-flat]').get('src')
    assert soup.select_one('[data-p3d-tools]').has_attr('hidden') and soup.select_one('[data-p3d-credit]').has_attr('hidden')
    assert 'The 3D view needs JavaScript.' in soup.select_one('noscript').get_text()


def test_geometry(client, coll, boulder, tmp_path):
    for name in ('9101', '9102'):
        coll.add_stock('part', boulder, colour=coll.colour(name), quantity=1)
    script = r"""
must(matchMedia(`(width: ${D}px)`).matches, `viewport is ${innerWidth}px, not ${D}px`);
for (const name of ['tools', 'full']) document.querySelector(`[data-p3d-${name}]`).hidden = false;
const doc = document.documentElement;
must(doc.scrollWidth <= doc.clientWidth, `scrolls sideways at ${D}px: ${doc.scrollWidth} > ${doc.clientWidth}`);
const stage = document.querySelector('[data-p3d-stage]').getBoundingClientRect();
must(stage.height > 200, `the stage is ${stage.height}px high`);
must(Math.abs(stage.left) <= 0.5, `the stage starts at ${stage.left}px`);
const columns = getComputedStyle(document.querySelector('.bw-p3d-cols')).gridTemplateColumns.split(' ').length;
must(columns === 2, `${columns} colour columns`);
const targets = [...document.querySelectorAll('.bw-p3d a, .bw-p3d button')].filter(e => isVisible(e) && !e.closest('.bw-p3d-credit'));
if (D < 600) {
  const small = targets.filter(e => e.getBoundingClientRect().height < 43.99).map(e => e.textContent.trim() || e.getAttribute('aria-label'));
  must(!small.length, `targets under 44px: ${small.join(', ')}`);
  const zooms = [...document.querySelectorAll('[data-p3d-zoom-in], [data-p3d-zoom-out]')].filter(isVisible);
  must(!zooms.length, `${zooms.length} zoom buttons visible at ${D}px`);
} else {
  const rightBox = document.querySelector('.bw-p3d-right').getBoundingClientRect();
  must(Math.abs(rightBox.width - 440) <= 0.5, `the right column is ${rightBox.width}px`);
  must(Math.abs(rightBox.right - doc.clientWidth) <= 0.5, `the right column ends at ${rightBox.right}px, window is ${doc.clientWidth}px`);
  const low = [...document.querySelectorAll('.bw-p3d-tools button')].filter(e => e.getBoundingClientRect().height < 39.99);
  must(!low.length, `${low.length} tools are under 40px`);
}
for (const say of document.querySelectorAll('[data-p3d-say]')) say.hidden = true;
const gap = document.querySelector('[data-p3d-sentence]').getBoundingClientRect().top
  - document.querySelector('.bw-p3d-right .bw-p3d-m').getBoundingClientRect().bottom;
must(Math.abs(gap - 16) <= 1, `gap between number and sentence is ${gap}px`);
"""
    with _serve(client) as (base, _):
        _draw(tmp_path, [_job(base, tmp_path, width, path=f'{URL}{boulder}', width=width, wait='[data-p3d-one]',
                              script=HELPERS_JS + f'\nconst D = {width};\n' + script) for width in (375, 390, 1440)])
