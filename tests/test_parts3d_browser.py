"""#1969: real-Chrome tests of "3D parts" with its script: results while typing. Invented parts only, no network."""
from contextlib import contextmanager
import json
import threading
import time
from urllib.parse import parse_qs, urlsplit

from werkzeug.serving import make_server
from werkzeug.wrappers import Request, Response

from brickwork.core import part_misses as pm, part_search as ps
from tests import rendered
from tests.test_custom_set_browser import HELPERS_JS, Quiet, _draw, _job
from tests.test_parts3d_page import URL, _get, app4, client, coll, pair  # noqa: F401  (the fixtures)

pytestmark = rendered.group


@contextmanager
def _serve(client, delay=lambda target: 0):
    """Serve the logged-in test client. `delay(target)` seconds pass before the lock is taken, so a later request can be answered first."""
    lock = threading.Lock()
    seen = []

    @Request.application
    def serve(request):
        target = request.path
        if request.query_string:
            target = f"{target}?{request.query_string.decode('latin-1')}"
        seen.append(target)
        time.sleep(delay(target))
        with lock:
            answer = client.open(target, method=request.method, data=request.get_data(), content_type=request.content_type)
            headers = [(name, value) for name, value in answer.headers if name.lower() not in ('content-length', 'set-cookie')]
            return Response(answer.get_data(), status=answer.status_code, headers=headers)

    server = make_server('127.0.0.1', 0, serve, threaded=True, request_handler=Quiet)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f'http://127.0.0.1:{server.server_port}', seen
    finally:
        server.shutdown()
        server.server_close()


PAGE_JS = r"""
await waitFor(() => $('bw-p3d-form')?.dataset.ready, 'the script of the page');
const form = $('bw-p3d-form'), field = $('bw-p3d-q'), said = $('bw-p3d-status');
const clear = document.querySelector('[data-p3d-clear]');
const region = () => $('bw-p3d-region');
const tiles = () => [...region().querySelectorAll('.bw-p3d-c')].filter(t => !t.closest('.bw-p3d-near')).map(t => t.id);
const shown = () => new URL(region().dataset.address, location.href).searchParams;
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const asked = [];
let deaf = false;
const realFetch = window.fetch.bind(window);
window.fetch = (url, init = {}) => {
  asked.push({query: new URL(url, location.href).searchParams, signal: init.signal});
  return realFetch(url, deaf ? {...init, signal: undefined} : init);
};
const idle = () => waitFor(() => !region().hasAttribute('aria-busy'), 'the answer');
const type = async words => {
  setText('bw-p3d-q', words);
  await pause(320);
  await idle();
};
const local = () => {
  const far = performance.getEntriesByType('resource').map(e => e.name).filter(name => new URL(name).origin !== location.origin);
  must(!far.length, `requests left the test server: ${far.join(', ')}`);
};
"""


def _script(body, **config):
    return HELPERS_JS + f'\nconst D = {json.dumps(config)};\n' + PAGE_JS + body


def _page_job(base, tmp_path, index, script, *, path=URL, width=1280):
    return _job(base, tmp_path, index, path=path, width=width, wait='#bw-p3d-region', script=script)


def _run(client, tmp_path, script, *, path=URL, width=1280, delay=lambda target: 0):
    with _serve(client, delay) as (base, seen):
        _draw(tmp_path, [_page_job(base, tmp_path, 0, script, path=path, width=width)])
    return seen


def _words(target):
    return parse_qs(urlsplit(target).query).get('q', [''])[0]


def test_results_follow_the_typing_and_are_said_once(client, tmp_path):
    ids = [a['id'] for a in _get(client, q='bould', unfinished='1').select('.bw-p3d-c')]
    assert len(ids) == 9
    address = URL + '?q=bould&unfinished=1'
    typing = _script(r"""
await pause(900);
must(said.textContent === '', `announced on load: ${said.textContent}`);
must(clear.hidden && !isVisible(clear), 'Clear is shown without words');
const texts = [];
new MutationObserver(() => { if (said.textContent.trim()) texts.push(said.textContent.trim()); })
  .observe(said, {childList: true, characterData: true, subtree: true});
const length = history.length;
for (const words of ['b', 'bo', 'bou', 'boul', 'bould']) {
  setText('bw-p3d-q', words);
  await pause(40);
}
await pause(320);
await idle();
must(asked.length === 1, `five quick letters gave ${asked.length} requests`);
must(same(tiles(), D.tiles), `tiles after typing: ${tiles().join()}`);
must(location.pathname + location.search === D.address, `address is ${location.pathname + location.search}`);
must(history.length === length, 'typing added to the history');
must(isVisible(clear), 'Clear is not shown with words');
await pause(1200);
must(same(texts, ['9 results']), `announced: ${texts.join(' | ')}`);
texts.length = 0;
for (const words of ['w', 'wu', 'wub', 'wubb', 'wubba']) {
  setText('bw-p3d-q', words);
  await pause(300);
}
must(asked.length > 3, `slow letters gave only ${asked.length} requests`);
await idle();
await pause(1200);
must(texts.length === 1, `one search, ${texts.length} announcements: ${texts.join(' | ')}`);
local();
""", tiles=ids, address=address)
    again = _script(r"""
must(same(tiles(), D.tiles), `tiles after a reload: ${tiles().join()}`);
""", tiles=ids)
    with _serve(client) as (base, _):
        _draw(tmp_path, [_page_job(base, tmp_path, 0, typing), _page_job(base, tmp_path, 1, again, path=address)])


def test_late_answers_and_the_cursor(client, tmp_path):
    slow = {'wubba': 1.2, 'mivbrick': 1.2, 'boulder lump': 0.6}
    script = _script(r"""
const late = async (older, newer) => {
  setText('bw-p3d-q', older);
  await pause(320);
  const first = asked[asked.length - 1];
  await type(newer);
  const wanted = tiles();
  must(wanted.length, `no tiles for ${newer}`);
  await pause(1500);
  must(same(tiles(), wanted), `a late answer for ${older} replaced ${newer}`);
  must(shown().get('q') === newer && new URLSearchParams(location.search).get('q') === newer, `address is ${location.search}`);
  return first;
};
const first = await late('wubba', 'boulder');
must(first.signal.aborted, 'the older request was not aborted');
deaf = true;
await late('mivbrick', 'quorl');
deaf = false;

field.focus();
setText('bw-p3d-q', 'boulder lump');
await pause(320);
must(region().getAttribute('aria-busy') === 'true', 'no request is running');
const old = region();
field.setSelectionRange(3, 3);
await idle();
must(region() !== old, 'the region was not replaced');
must(document.activeElement === field && field.selectionStart === 3 && field.selectionEnd === 3, `cursor at ${field.selectionStart}`);

await type('boulder');
setText('bw-p3d-q', 'boulder lump');
await pause(320);
must(region().getAttribute('aria-busy') === 'true', 'no request is running');
field.setSelectionRange(field.value.length, field.value.length);
document.execCommand('insertText', false, ' syn');
await pause(1000);
await idle();
must(field.value === 'boulder lump syn' && document.activeElement === field, `the field holds "${field.value}"`);
""")
    seen = _run(client, tmp_path, script, delay=lambda target: slow.get(_words(target), 0) if 'fragment=1' in target else 0)
    words = [_words(t) for t in seen if 'fragment=1' in t]
    assert words.index('wubba') < words.index('boulder') and words.index('mivbrick') < words.index('quorl'), words


def test_words_narrow_and_finished_words_are_asked_at_once(client, tmp_path):
    script = _script(r"""
const total = () => Number(region().dataset.total);
let last = Infinity;
for (const words of ['quorl', 'quorl zib', 'quorl zib fleep', 'quorl zib fleep qqqqz']) {
  await type(words);
  must(total() <= last || region().dataset.say.includes('without'), `${words} raised the total from ${last} to ${total()}`);
  last = total();
}
await type('quorl zib fleep');
const narrow = total();
await type('quorl zib');
const wider = total();
await type('quorl');
must(narrow < wider && wider < total(), `taking words away gave ${narrow}, ${wider}, ${total()}`);

const note = () => region().textContent.replace(/\s+/g, ' ');
const lastQuery = () => asked[asked.length - 1].query;
await type('Boulderr');
must(lastQuery().get('unfinished') === '1', 'the typed word was not unfinished');
must(!note().includes('Showing results'), 'an unfinished word was corrected');
await type('Boulderr ');
must(!lastQuery().has('unfinished'), 'a word with a space after it was unfinished');

await type('lump');
field.focus();
setText('bw-p3d-q', 'Boulderr');
let count = asked.length;
form.requestSubmit();
must(asked.length === count + 1 && !lastQuery().has('unfinished'), 'Enter did not ask at once for finished words');
must(document.activeElement === field, 'Enter moved the focus');
await idle();
must(note().includes('Showing results for boulder'), `no correction: ${note().slice(0, 200)}`);
await pause(400);
must(asked.length === count + 1, 'Enter was followed by a second request');

setText('bw-p3d-q', 'lump');
count = asked.length;
form.querySelector('.bw-p3d-find button').click();
must(asked.length === count + 1 && !lastQuery().has('unfinished'), 'Find did not ask at once for finished words');
await idle();
""")
    _run(client, tmp_path, script)


def test_show_more_reaches_every_result_in_place(client, tmp_path, monkeypatch):
    from brickwork.web import part_views
    monkeypatch.setattr(part_views, 'PAGE', 2)
    script = _script(r"""
window.mark = 1;
let clicks = 0;
const modified = region().querySelector('[data-p3d-more]');
let prevented = null;
window.addEventListener('click', event => { prevented = event.defaultPrevented; event.preventDefault(); }, {once: true});
modified.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true, ctrlKey: true}));
must(prevented === false && !asked.length, 'a click with a modifier key was taken over');
for (let more; (more = region().querySelector('[data-p3d-more]'));) {
  must(++clicks < 9, 'Show more does not end');
  more.scrollIntoView({block: 'center'});
  const top = () => region().querySelector('.bw-p3d-c').getBoundingClientRect().top;
  const before = tiles(), was = top();
  more.click();
  await idle();
  const fresh = tiles().find(id => !before.includes(id));
  must(fresh && document.activeElement.id === fresh, `focus is on ${document.activeElement.id}, not on ${fresh}`);
  must(Math.abs(top() - was) <= 1, `the page moved by ${top() - was}px`);
  must(new URLSearchParams(location.search).get('show') === String(2 + 2 * clicks), `address is ${location.search}`);
  must(said.textContent === `Showing ${tiles().length} of 9`, `announced: ${said.textContent}`);
}
must(new Set(tiles()).size === 9 && window.mark === 1, `${tiles().length} tiles after ${clicks} clicks`);
""")
    _run(client, tmp_path, script, path=URL + '?q=boulder', width=375)


def test_switch_clear_and_a_failed_request(client, tmp_path):
    script = _script(r"""
window.mark = 1;
const toggle = document.querySelector('[data-p3d-prints]');
toggle.click();
await idle();
must(toggle.getAttribute('aria-checked') === 'true' && toggle.value === '0' && form.elements.namedItem('prints'), 'the switch is not on');
must(shown().get('prints') === '1' && tiles().length === 10, `with prints: ${location.search}, ${tiles().length} tiles`);
toggle.click();
await idle();
must(toggle.getAttribute('aria-checked') === 'false' && !form.elements.namedItem('prints') && tiles().length === 9, 'the switch is not off');
clear.click();
must(field.value === '' && document.activeElement === field && clear.hidden, 'Clear did not empty and focus the field');
await idle();
must(!shown().has('q') && region().querySelector('.bw-p3d-g'), 'Clear did not show the groups');
await type('boulder');
must(!clear.hidden && window.mark === 1, 'the page was loaded again');

const good = window.fetch, kept = tiles();
const line = () => document.querySelector('.bw-p3d [role="alert"]');
window.fetch = () => Promise.resolve(new Response('', {status: 500}));
await type('wubba');
must(line() && line().textContent.includes('Something went wrong on the server. Try again.'), 'no line for a server error');
must(line().nextElementSibling === region() && same(tiles(), kept), 'the old results did not stay');
const first = line();
window.fetch = () => Promise.reject(new TypeError('offline'));
await type('wubb');
must(line() === first && line().textContent.includes('No connection.'), 'the line was not reused');
must(document.querySelectorAll('.bw-p3d [role="alert"]').length === 1, 'more than one line');
window.fetch = good;
line().querySelector('button').click();
await idle();
must(!line() && shown().get('q') === 'wubb' && !same(tiles(), kept), 'Try again did not repair the page');
""")
    _run(client, tmp_path, script, path=URL + '?q=boulder')


def test_preparing_looks_again_by_itself(client, pair, tmp_path, monkeypatch):
    real, ready, polls = ps.status, threading.Event(), []
    ps.index_path(pair).unlink()
    monkeypatch.setattr(ps, 'status', lambda *a, **k: real(*a, **k) if ready.is_set() else {'state': 'preparing', 'keywords': False})

    def build(target):
        """The index appears while the page waits: just before its second look is answered."""
        if 'fragment=1' in target:
            polls.append(target)
            if len(polls) == 2:
                ps.build(pair.parent / 'catalogue.db', ps.index_path(pair))
                ready.set()
        return 0

    script = _script(r"""
window.mark = 1;
must(region().hasAttribute('data-p3d-wait'), 'the page does not wait');
document.querySelector('.bw-p3d').dataset.p3dEvery = '150';
dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}));
await waitFor(() => region().querySelector('.bw-p3d-g'), 'the groups');
await waitFor(() => said.textContent === 'The search is ready.', 'the announcement');
const count = asked.length;
await pause(500);
must(count >= 2 && asked.length === count && window.mark === 1, `${count} looks, then ${asked.length}`);
""")
    _run(client, tmp_path, script, delay=build)


def test_geometry_and_only_local_requests(client, tmp_path):
    script = r"""
const wide = D.width > 900;
must(matchMedia(`(width: ${D.width}px)`).matches, `viewport is ${innerWidth}px, not ${D.width}px`);
const layout = label => {
  const doc = document.documentElement;
  must(doc.scrollWidth <= doc.clientWidth, `${label} at ${D.width}px scrolls sideways: ${doc.scrollWidth} > ${doc.clientWidth}`);
  const small = [...document.querySelectorAll('.bw-p3d a, .bw-p3d button, .bw-p3d input:not([type=hidden])')]
    .filter(e => isVisible(e) && !e.closest('.bw-p3d-note, .bw-p3d-sub span') && e.getBoundingClientRect().height < 43.99)
    .map(e => `${e.textContent.trim().slice(0, 30) || e.tagName}: ${e.getBoundingClientRect().height}`);
  must(!small.length, `${label} at ${D.width}px has targets under 44px: ${small.join(', ')}`);
};
const at = () => {
  const r = field.getBoundingClientRect();
  return [r.left + scrollX, r.top + scrollY, r.height].map(Math.round);
};
layout(D.label);
const pad = (el, side = '') => getComputedStyle(el)[side ? `padding${side}` : 'padding'];
const hasPad = (el, want) => ['Top', 'Right', 'Bottom', 'Left'].every(side => pad(el, side) === want);
const wantH = D.width > 600 ? 52 : 48;
const box = form.querySelector('.bw-p3d-in'), find = form.querySelector('.bw-p3d-find .btn');
const bh = box.getBoundingClientRect().height, fh = find.getBoundingClientRect().height;
must(Math.abs(bh - wantH) <= 0.5 && Math.abs(fh - wantH) <= 0.5,
     `${D.label} at ${D.width}px field box is ${bh}px and Find is ${fh}px, expected ${wantH}px`);
if (D.label === 'results' && D.width === 1440) {
  const head = document.querySelector('.bw-p3d-head');
  must(head && pad(head, 'Bottom') === '12px', `header bottom padding is ${head && pad(head, 'Bottom')}, not 12px`);
  must(pad(box, 'Left') === '14px', `field box left padding is ${pad(box, 'Left')}, not 14px`);
  const tile = region().querySelector('.bw-p3d-c');
  must(tile && hasPad(tile, '9px'), `tile padding is ${tile ? pad(tile) : 'missing'}, not 9px`);
  const pic = tile && tile.querySelector('.bw-p3d-t'), ratio = pic && getComputedStyle(pic).aspectRatio;
  must(ratio === '8 / 7', `tile picture aspect-ratio is ${ratio}, not 8 / 7`);
  const tog = form.querySelector('[data-p3d-prints]'), sw = tog && tog.querySelector('.bw-p3d-sw');
  const ink = tog && getComputedStyle(tog).color;
  const swBorder = sw && getComputedStyle(sw).borderTopColor, knobBg = sw && getComputedStyle(sw, '::after').backgroundColor;
  must(tog && tog.getAttribute('aria-checked') === 'false' && swBorder === ink && knobBg === ink,
       `off switch border is ${swBorder} and knob is ${knobBg}, expected ${ink}`);
  const row = region().querySelector('.bw-p3d-h'), note = row && row.querySelector('.bw-p3d-r');
  must(row && note && Math.abs(row.getBoundingClientRect().right - note.getBoundingClientRect().right) <= 1,
       `results note ends at ${note && note.getBoundingClientRect().right}, row right is ${row && row.getBoundingClientRect().right}`);
}
if (D.label === 'start') {
  const wantG = D.width > 600 ? '10px' : '8px';
  const group = region().querySelector('.bw-p3d-g');
  must(group && hasPad(group, wantG), `start at ${D.width}px group card padding is ${group ? pad(group) : 'missing'}, not ${wantG}`);
}
if (D.label === 'node' && wide) {
  const line = region().querySelector('.bw-p3d-nav .bw-p3d-l:not(.bw-p3d-inner)');
  must(line && pad(line, 'Left') === '8px', `left list line left padding is ${line ? pad(line, 'Left') : 'missing'}, not 8px`);
}
const nav = region().querySelector('.bw-p3d-nav'), chips = region().querySelector('.bw-p3d-chips');
if (D.label === 'node') {
  must(nav && isVisible(nav) === wide, 'the left nav belongs to the wide page only');
  must(chips && isVisible(chips) !== wide, 'the category chips belong to the narrow page only');
}
const was = at();
await type(D.words);
must(same(at(), was), `the field moved from ${was} to ${at()}`);
layout(`${D.label} after typing`);
local();
"""
    pages = (('start', '', 'boulder'), ('results', '?q=boulder', 'boulder lump'), ('node', '?node=g-nature-and-creatures', 'boulder'))
    with _serve(client) as (base, _):
        jobs = [_page_job(base, tmp_path, f'{width}-{label}', _script(script, width=width, label=label, words=words), path=URL + query, width=width)
                for width in (375, 390, 1440) for label, query, words in pages]
        _draw(tmp_path, jobs)


def test_find_works_without_the_script(client):
    form = _get(client).select_one('#bw-p3d-form')
    assert form['method'] == 'get' and form.select_one('.bw-p3d-find button')['type'] == 'submit'
    response = client.get(form['action'], query_string={form.select_one('#bw-p3d-q')['name']: 'boulder'})
    assert response.status_code == 200 and 'Results · 9' in response.text


def test_missed_searches_are_sent_when_finished(client, pair, tmp_path):
    script = _script(r"""
const posted = [];
const prevFetch = window.fetch;
window.fetch = (url, init = {}) => {
  if ((init.method || 'GET').toUpperCase() === 'POST' && String(url).includes('/workbench/3d-parts/missed')) {
    posted.push(JSON.parse(init.body || '{}').q);
  }
  return prevFetch(url, init);
};
must(form.dataset.p3dMissed, 'no data-p3d-missed on the form');
document.querySelector('.bw-p3d').dataset.p3dSettle = '400';

for (const words of ['q', 'qq', 'qqq', 'qqqq', 'qqqqz']) {
  setText('bw-p3d-q', words);
  await pause(40);
}
must(posted.length === 0, `letter by letter sent ${posted.join(', ')}`);
await pause(320);
await idle();
must(region().hasAttribute('data-p3d-lacks'), 'no data-p3d-lacks for qqqqz');
must(posted.length === 0, `sent before settle time: ${posted.join(', ')}`);

await pause(150);
setText('bw-p3d-q', 'qqqqzb');
await pause(320);
await idle();
await pause(650);
must(same(posted, ['qqqqzb']), `expected only qqqqzb after settle, got: ${posted.join(', ')}`);

await type('boulder');
await pause(650);
must(same(posted, ['qqqqzb']), `words that fit sent a POST: ${posted.join(', ')}`);

setText('bw-p3d-q', 'qqqqx');
form.requestSubmit();
await idle();
await pause(150);
must(same(posted, ['qqqqzb', 'qqqqx']), `Enter did not send at once: ${posted.join(', ')}`);
await pause(600);
must(same(posted, ['qqqqzb', 'qqqqx']), `Enter sent twice after settle: ${posted.join(', ')}`);
form.requestSubmit();
await pause(200);
must(same(posted, ['qqqqzb', 'qqqqx']), `second Enter sent twice: ${posted.join(', ')}`);

await type('qqqqk');
setText('bw-p3d-q', 'qqqqka');
await pause(40);
setText('bw-p3d-q', 'qqqqk');
await pause(320);
await idle();
must(same(posted, ['qqqqzb', 'qqqqx']), `sent before settle after delete: ${posted.join(', ')}`);
await pause(650);
must(same(posted, ['qqqqzb', 'qqqqx', 'qqqqk']), `letter typed and removed sent: ${posted.join(', ')}`);
local();
""")
    _run(client, tmp_path, script)
    assert {row['words'] for row in pm.listing(pair)} == {'qqqqzb', 'qqqqx', 'qqqqk'}


def test_failed_missed_search_is_sent_again(client, pair, tmp_path):
    """A failed report is dropped from sentMissed, not retried by timer, and sent on the next search."""
    script = _script(r"""
const posted = [], seen = {};
let release;
const held = new Promise(resolve => { release = resolve; });
const prevFetch = window.fetch;
window.fetch = (url, init = {}) => {
  if ((init.method || 'GET').toUpperCase() === 'POST' && String(url).includes('/workbench/3d-parts/missed')) {
    const words = JSON.parse(init.body || '{}').q;
    posted.push(words);
    seen[words] = (seen[words] || 0) + 1;
    if (words === 'qqqqr' && seen[words] === 1) return held.then(() => Promise.reject(new TypeError('offline')));
    if (words === 'qqqqs' && seen[words] === 1) return Promise.resolve(new Response('', {status: 500}));
    if (words === 'qqqqt' && seen[words] === 1) return Promise.resolve(new Response('{"kept": false}', {status: 200, headers: {'Content-Type': 'application/json'}}));
  }
  return prevFetch(url, init);
};
document.querySelector('.bw-p3d').dataset.p3dSettle = '400';

setText('bw-p3d-q', 'qqqqr');
form.requestSubmit();
await idle();
must(same(posted, ['qqqqr']), `first POST for qqqqr: ${posted.join(', ')}`);
form.requestSubmit();
await pause(100);
must(same(posted, ['qqqqr']), `sent twice while in flight: ${posted.join(', ')}`);
release();
await pause(650);
must(same(posted, ['qqqqr']), `rejected fetch retried by itself: ${posted.join(', ')}`);
form.requestSubmit();
await pause(200);
must(same(posted, ['qqqqr', 'qqqqr']), `Enter did not send qqqqr again: ${posted.join(', ')}`);
form.requestSubmit();
await pause(600);
must(same(posted, ['qqqqr', 'qqqqr']), `sent qqqqr a third time: ${posted.join(', ')}`);

setText('bw-p3d-q', 'qqqqs');
form.requestSubmit();
await idle();
await pause(650);
must(same(posted, ['qqqqr', 'qqqqr', 'qqqqs']), `500 answer retried by itself: ${posted.join(', ')}`);
await type('boulder');
await type('qqqqs');
await pause(650);
must(same(posted, ['qqqqr', 'qqqqr', 'qqqqs', 'qqqqs']), `new search did not send qqqqs again: ${posted.join(', ')}`);
await type('boulder');
await type('qqqqs');
await pause(650);
must(same(posted, ['qqqqr', 'qqqqr', 'qqqqs', 'qqqqs']), `sent qqqqs a third time: ${posted.join(', ')}`);

setText('bw-p3d-q', 'qqqqt');
form.requestSubmit();
await idle();
await pause(650);
must(posted.filter(w => w === 'qqqqt').length === 1, `an answer that kept nothing is retried by itself: ${posted.join(', ')}`);
form.requestSubmit();
await pause(200);
must(posted.filter(w => w === 'qqqqt').length === 2, `Enter did not send qqqqt again: ${posted.join(', ')}`);
form.requestSubmit();
await pause(600);
must(posted.filter(w => w === 'qqqqt').length === 2, `sent qqqqt a third time: ${posted.join(', ')}`);
local();
""")
    _run(client, tmp_path, script)
    assert {(row['words'], row['count']) for row in pm.listing(pair)} == {('qqqqr', 1), ('qqqqs', 1), ('qqqqt', 1)}


def test_stored_search_is_not_counted_again(client, pair, tmp_path):
    old = '2026-01-01T00:00:00Z'
    assert pm.keep(pair, 'qqqqz', now=old)
    watch = _script(r"""
document.querySelector('.bw-p3d').dataset.p3dSettle = '300';
const posted = [];
const prevFetch = window.fetch;
window.fetch = (url, init = {}) => {
  if ((init.method || 'GET').toUpperCase() === 'POST' && String(url).includes('/workbench/3d-parts/missed')) {
    posted.push(JSON.parse(init.body || '{}').q);
  }
  return prevFetch(url, init);
};
must(region().hasAttribute('data-p3d-lacks'), 'no data-p3d-lacks for qqqqz');
await pause(600);
must(posted.length === 0, `opening a stored search sent ${posted.join(', ')}`);
document.querySelector('[data-p3d-prints]').click();
await idle();
await pause(600);
must(posted.length === 0, `prints switch on a stored search sent ${posted.join(', ')}`);
local();
""")
    _run(client, tmp_path, watch, path=URL + '?q=qqqqz')
    assert [(row['words'], row['count'], row['last']) for row in pm.listing(pair)] == [('qqqqz', 1, old)]

    submit = _script(r"""
document.querySelector('.bw-p3d').dataset.p3dSettle = '300';
const posted = [];
const prevFetch = window.fetch;
window.fetch = (url, init = {}) => {
  if ((init.method || 'GET').toUpperCase() === 'POST' && String(url).includes('/workbench/3d-parts/missed')) {
    posted.push(JSON.parse(init.body || '{}').q);
  }
  return prevFetch(url, init);
};
await pause(600);
must(posted.length === 0, `opening a stored search sent ${posted.join(', ')}`);
form.requestSubmit();
await idle();
await pause(150);
must(same(posted, ['qqqqz']), `sending the form did not count: ${posted.join(', ')}`);
local();
""")
    _run(client, tmp_path, submit, path=URL + '?q=qqqqz')
    rows = pm.listing(pair)
    assert len(rows) == 1 and rows[0]['words'] == 'qqqqz' and rows[0]['count'] == 2 and rows[0]['last'] != old


def test_missed_searches_page_geometry(client, pair, tmp_path):
    assert pm.keep(pair, 'qqqqz wwwwz')
    assert pm.keep(pair, 'x' * 200)
    assert pm.keep(pair, '<script>alert(1)</script> qqqqz')
    assert pm.keep(pair, 'boulder qqqqz')
    script = HELPERS_JS + r"""
const D = __CONFIG__;
must(matchMedia(`(width: ${D.width}px)`).matches, `viewport is ${innerWidth}px, not ${D.width}px`);
const doc = document.documentElement;
must(doc.scrollWidth <= doc.clientWidth, `part searches at ${D.width}px scrolls sideways: ${doc.scrollWidth} > ${doc.clientWidth}`);
const button = document.querySelector('.bw-p3d-misses button');
must(button && button.getBoundingClientRect().height >= 43.99, `Clear button too small at ${D.width}px`);
const card = document.querySelector('.bw-p3d-miss-card'), firstLink = document.querySelector('.bw-p3d-miss-table tbody a');
must(card && firstLink, `card or first link missing at ${D.width}px`);
const cr = card.getBoundingClientRect(), lr = firstLink.getBoundingClientRect(), br = button.getBoundingClientRect();
must(lr.left - cr.left >= 11, `first link starts ${lr.left - cr.left}px from card left at ${D.width}px`);
must(br.left - cr.left >= 11, `Clear button starts ${br.left - cr.left}px from card left at ${D.width}px`);
must(cr.bottom - br.bottom >= 11, `Clear button ends ${cr.bottom - br.bottom}px from card bottom at ${D.width}px`);
const rows = [...document.querySelectorAll('.bw-p3d-miss-table tbody tr')];
for (const tr of rows) {
  const bg = getComputedStyle(tr).backgroundColor;
  must(bg === 'rgba(0, 0, 0, 0)' || bg === 'transparent', `row at ${D.width}px has background ${bg}`);
}
const shortRow = rows.find(tr => tr.querySelector('.bw-p3d-miss-words a')?.textContent.trim() === 'boulder qqqqz');
must(shortRow, 'short row missing');
if (D.width > 600) {
  const h = shortRow.getBoundingClientRect().height;
  must(h <= 50, `desktop one-line row is ${h}px high`);
} else {
  for (const sel of ['.bw-p3d-miss-missing', '.bw-p3d-miss-count', '.bw-p3d-miss-last']) {
    const h = shortRow.querySelector(sel).getBoundingClientRect().height;
    must(h <= 28, `${sel} at ${D.width}px is ${h}px high`);
  }
}
must(!document.querySelector('main script'), 'script element rendered inside main');
"""
    with _serve(client) as (base, _):
        jobs = [_job(base, tmp_path, width, path='/manage/part-searches', width=width, wait='.bw-p3d-misses',
                     script=script.replace('__CONFIG__', json.dumps({'width': width})))
                for width in (375, 390, 1440)]
        _draw(tmp_path, jobs)
