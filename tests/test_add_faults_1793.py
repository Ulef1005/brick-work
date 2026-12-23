"""The Add page's messages for a file without readable lines and for an unreadable photo (#1793, items 2 and 3), and the choice buttons of a
number not in the catalogue, measured in Chrome (item 4). Invented data."""
import io
import os
import shutil
import subprocess
import threading

import pytest
from werkzeug.serving import WSGIRequestHandler, make_server
from werkzeug.wrappers import Request, Response

from brickwork.core.sources.brickognize import photo_bytes
from brickwork.store4 import rebrickable_api
from tests.app4 import app4, client, coll, csrf, pair, read, world  # noqa: F401 (fixtures)

NO_LINES = 'No lines could be read in this file. Choose a BrickLink XML, Brick Owl XML, Rebrickable CSV or Brickset CSV file.'
BAD_PHOTO = 'This photo could not be read. Choose a JPEG, PNG or WebP photo.'


def review(client, mode, content=None, name='list.csv', **fields):
    data = dict(csrf_token=csrf(client), mode=mode, type='set', **fields)
    if content is not None:
        data['file'] = (io.BytesIO(content), name)
    return client.post('/manage/add/review', data=data, content_type='multipart/form-data')


@pytest.mark.parametrize('content', [b'', b'\xff\xfe\x00\x01\x80', b'\x00\n\x01\n'], ids=['empty', 'binary', 'control characters'])
def test_a_file_without_a_readable_line_says_which_files_to_choose(world, client, content):
    response = review(client, 'file', content)
    assert response.status_code == 400 and response.json['error'] == NO_LINES


def test_a_file_with_an_unresolved_line_keeps_its_proposal(world, client):
    response = review(client, 'file', b'Part Num,Quantity,Color ID\nnowhere,4,5\n', where='loose')
    assert response.status_code == 200, response.json
    assert response.json['unresolved'] and 'error' not in response.json
    assert NO_LINES not in response.get_data(as_text=True)


def test_an_unreadable_photo_says_which_photos_to_choose(world, client):
    with pytest.raises(ValueError) as caught:
        photo_bytes(b'not a picture')
    assert str(caught.value) == BAD_PHOTO
    response = review(client, 'photo', b'not a picture', 'photo.png')
    assert response.status_code == 400 and response.json['error'] == BAD_PHOTO


def test_no_photo_still_asks_for_one(world, client):
    with pytest.raises(ValueError) as caught:
        photo_bytes(None)
    assert str(caught.value) == 'Choose a photo smaller than 8 MB'
    response = review(client, 'photo')
    assert response.status_code == 400 and response.json['error'] == 'Choose a photo'


# ---------- the choice buttons of an unknown number (item 4) ----------

MAC_CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
# The page stands in a frame of the wanted width: a Chrome window cannot be as narrow as 390 px, a frame can, and its media queries follow it.
PROBE = '''<!doctype html><iframe style="border:0;width:%dpx;height:900px" src="/manage/add?type=set&amp;where=owned&amp;number=99999-9"></iframe>
<script>
const frame = document.querySelector('iframe');
const box = e => { const r = e.getBoundingClientRect(); return {left: r.left, top: r.top, right: r.right, bottom: r.bottom}; };
const text = e => (e?.textContent || '').replace(/\\s+/g, ' ').trim();
const send = data => fetch('/probe/result', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)});
frame.addEventListener('load', async () => {
 try {
  const page = frame.contentDocument, view = frame.contentWindow;
  page.querySelector('#bw-add [data-review]').click();
  for (let i = 0; i < 100 && !page.querySelector('.bw-add-choice'); i++) await new Promise(done => setTimeout(done, 100));
  await page.fonts.ready;
  const buttons = [...page.querySelectorAll('.bw-add-choice')].map(b => ({label: text(b.querySelector('span')), disabled: b.disabled,
   hint: text(b.querySelector('small')), visible: b.checkVisibility(), box: box(b), cell: box(b.closest('td')), row: box(b.closest('tr'))}));
  const styles = ['tr', 'td', '.bw-add-choice-chips', '.bw-add-choice'].map(s => page.querySelector('.bw-add-choice')?.closest(s)).filter(Boolean).map(e => {
   const s = view.getComputedStyle(e); return `${e.localName}: ${s.display} ${s.width} x ${s.height} (min ${s.minHeight}, max ${s.maxHeight}) ${s.position} ${s.overflow}`; });
  await send({buttons, styles, message: text(page.querySelector('[data-message]')), inner: view.innerWidth, scroll: page.documentElement.scrollWidth});
 } catch (error) { await send({error: String(error)}); }
}, {once: true});
</script>'''


class Quiet(WSGIRequestHandler):
    """No line per request: a failure shows its measurements, not the server's log."""
    def log(self, type, message, *args):
        pass


def measured(client, width, profile):
    """The review of an unknown number at this width, as Chrome lays it out. The logged-in test client answers Chrome's requests."""
    chrome = os.environ.get('CHROME') or next((p for p in map(shutil.which, ('google-chrome', 'chromium', 'chrome')) if p), MAC_CHROME)
    if not os.path.exists(chrome):
        pytest.skip('Chrome is not installed')
    result, done, lock = {}, threading.Event(), threading.Lock()

    @Request.application
    def serve(request):
        if request.path == '/probe':
            return Response(PROBE % width, content_type='text/html; charset=utf-8')
        if request.path == '/probe/result':
            result.update(request.get_json())
            done.set()
            return Response('')
        with lock:
            answer = client.open(request.full_path, method=request.method, data=request.get_data(), content_type=request.content_type)
            return Response(answer.get_data(), answer.status_code, content_type=answer.content_type)

    server = make_server('127.0.0.1', 0, serve, threaded=True, request_handler=Quiet)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    browser = subprocess.Popen([chrome, '--headless=new', '--disable-gpu', '--hide-scrollbars', '--no-first-run', '--window-size=1600,1000',
                                f'--user-data-dir={profile}', f'http://127.0.0.1:{server.server_port}/probe'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert done.wait(60), 'Chrome sent no measurement'
    finally:
        browser.terminate()
        browser.wait(20)
        server.shutdown()
    return result


@pytest.mark.parametrize('width', [1440, 390], ids=['1440', '390'])
def test_unknown_number_choices_stay_in_their_row(world, client, monkeypatch, tmp_path, width):
    monkeypatch.delenv(rebrickable_api.KEY_ENV, raising=False)                    # without a key Fetch carries its hint: the largest button
    page = measured(client, width, tmp_path / 'chrome')
    assert 'error' not in page, page
    buttons = {b['label']: b for b in page['buttons']}
    assert set(buttons) == {'Fetch from Rebrickable', 'Add as unidentified', 'Skip'}, page
    fetch = buttons['Fetch from Rebrickable']
    assert fetch['disabled'] and fetch['hint'] == 'needs a Rebrickable key' and not buttons['Skip']['disabled'], page
    faults = []
    for label, button in buttons.items():
        inner = button['box']
        if not button['visible'] or inner['bottom'] - inner['top'] < 44 - .01:
            faults.append(f'{label}: hidden or below 44 px: {inner}')
        for name in ('cell', 'row'):
            outer = button[name]
            if any(inner[side] < outer[side] - .5 for side in ('left', 'top')) or any(inner[side] > outer[side] + .5 for side in ('right', 'bottom')):
                faults.append(f'{label}: outside its {name}: {inner} in {outer}')
    if page['inner'] != width or page['scroll'] > page['inner']:
        faults.append(f"the page is {page['scroll']} px wide in {page['inner']} px")
    assert not faults, '\n'.join(faults + page['styles'])
