"""#1874: real-Chrome tests of the Add screens for a custom set (/manage/add/custom). All data invented."""
import base64
from contextlib import contextmanager
import json
import threading

from werkzeug.serving import WSGIRequestHandler, make_server
from werkzeug.wrappers import Request, Response

from tests import rendered
from tests.api2 import app4, call, coll, pair, v2, world  # noqa: F401
from tests.test_custom_set_add_page import AS, CSV, PAGE, PDF, _created, _png, _rows, _state, env  # noqa: F401
from tests.test_next_steps_1782 import capture
from tests.test_own_model_view import web  # noqa: F401

pytestmark = rendered.group

ADD_PAGE = '/manage/add'
LONG_NAME = 'a' * 120
LONG_PHOTO = 'p' * 150 + '.png'
LONG_CSV = 'l' * 150 + '.csv'
LONG_PDF = 'b' * 150 + '.pdf'


class Quiet(WSGIRequestHandler):
    """No line per request: a failure shows its message, not the server's log."""
    def log(self, type, message, *args):
        pass


@contextmanager
def _serve(client):
    """Serve the logged-in Flask test client to Chrome, passing all headers except Content-Length and Set-Cookie."""
    lock = threading.Lock()
    seen = []

    @Request.application
    def serve(request):
        target = request.path
        if request.query_string:
            target = f"{target}?{request.query_string.decode('latin-1')}"
        with lock:
            seen.append((request.method, request.path))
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


def _b64(data):
    return base64.b64encode(data).decode('ascii')


def _job(base, tmp_path, index, *, path=PAGE, width=1280, wait='#bw-custom-set', script=''):
    return dict(url=base + path, out=str(tmp_path / f'{index}.png'), width=width, theme='light', wait=wait, script=script)


def _draw(tmp_path, jobs):
    """Run jobs sequentially in Chrome; a thrown Error fails the test with its message."""
    jobs_file = tmp_path / 'jobs.json'
    jobs_file.write_text(json.dumps({'jobs': jobs}))
    code, output = capture(rendered.chrome(), jobs_file, 180)
    assert code == 0, f'{code}: {output}'


HELPERS_JS = r"""
const $ = id => document.getElementById(id);
const pause = ms => new Promise(done => setTimeout(done, ms));
const visibleErrors = () => [...document.querySelectorAll('#bw-custom-set .k-err')]
  .filter(node => !node.hidden && node.textContent.trim())
  .map(node => `${node.id}: ${node.textContent.trim()}`);
const waitFor = async (check, what, timeout = 10000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    if (check()) return;
    await pause(25);
  }
  const found = visibleErrors();
  throw new Error(`Timed out waiting for ${what}` + (found.length ? ` (errors: ${found.join(' | ')})` : ''));
};
const must = (ok, message) => {
  if (!ok) throw new Error(message);
};
const textOf = id => ($(id)?.textContent || '').replace(/\s+/g, ' ').trim();
const isVisible = el => {
  if (!el) return false;
  if (typeof el.checkVisibility === 'function') return el.checkVisibility();
  return Boolean(el.offsetParent || el.getClientRects().length);
};
const setText = (id, value) => {
  const input = $(id);
  must(input, `Missing input #${id}`);
  input.value = value;
  input.dispatchEvent(new Event('input', {bubbles: true}));
};
const chooseFile = (id, b64, name, type) => {
  const input = $(id);
  must(input, `Missing file input #${id}`);
  const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
  const transfer = new DataTransfer();
  transfer.items.add(new File([bytes], name, {type}));
  input.files = transfer.files;
  input.dispatchEvent(new Event('change'));
};
const checkFocus = id => {
  const active = document.activeElement;
  const got = active ? `${active.tagName}#${active.id}` : 'none';
  must(active && active.id === id, `Expected focus on #${id}, got ${got}`);
};
const checkFooterRight = (label, width) => {
  let checked = 0;
  for (const foot of document.querySelectorAll('#bw-custom-set .nfoot')) {
    if (!isVisible(foot)) continue;
    const primary = foot.querySelector('button.primary, a.button.primary');
    if (!primary || !isVisible(primary)) continue;
    const fr = foot.getBoundingClientRect();
    const pr = primary.getBoundingClientRect();
    must(Math.abs(fr.right - pr.right) <= 1,
         `${label} at ${width}px footer primary #${primary.id} ends at ${pr.right.toFixed(1)}px, footer right is ${fr.right.toFixed(1)}px`);
    checked += 1;
  }
  return checked;
};
const checkLayout = (label, width) => {
  must(matchMedia(`(width: ${width}px)`).matches, `Expected viewport width ${width}px, got innerWidth=${innerWidth}`);
  const doc = document.documentElement;
  if (doc.scrollWidth > doc.clientWidth) {
    const wide = [...document.querySelectorAll('body *')]
      .map(e => [e, e.getBoundingClientRect()])
      .filter(([, r]) => r.width && r.right > doc.clientWidth + 0.5)
      .map(([e, r]) => `${e.tagName}#${e.id || ''}.${e.getAttribute('class') || ''} ${Math.round(r.left)}..${Math.round(r.right)}`);
    throw new Error(`${label} at ${width}px overflows: scrollWidth=${doc.scrollWidth} > clientWidth=${doc.clientWidth} (${wide.slice(0, 12).join(' | ')})`);
  }
  const small = [];
  for (const el of document.querySelectorAll('#bw-custom-set button, #bw-custom-set a, #bw-custom-set input')) {
    if (el.tagName === 'INPUT' && el.type === 'file') continue;
    const target = el.tagName === 'INPUT' && el.type === 'radio'
      ? (el.closest('label') && el.closest('label').querySelector('span')) || el
      : el;
    if (!isVisible(target)) continue;
    const rect = target.getBoundingClientRect();
    if (rect.height < 44 - 0.01) {
      const name = target.id || el.id || target.getAttribute('aria-label') || target.textContent.trim().slice(0, 40) || target.tagName;
      small.push(`${name}: ${rect.height.toFixed(1)}px`);
    }
  }
  must(!small.length, `${label} at ${width}px has controls under 44px: ${small.join(', ')}`);
  checkFooterRight(label, width);
};
const waitPhoto = async () => {
  await waitFor(() => {
    const img = $('cs-photo-image');
    return img && !img.hidden && img.complete && img.naturalWidth > 0;
  }, 'photo preview (#cs-photo-image) to draw');
  const img = $('cs-photo-image');
  must($('cs-photo-none').hidden, 'Expected #cs-photo-none to be hidden after photo preview draws');
  must(img.naturalWidth === 40 && img.naturalHeight === 30, `Expected 40x30 photo preview, got ${img.naturalWidth}x${img.naturalHeight}`);
};
const checkGroups = () => {
  const expected = {
    'cs-matched': 'Matched · 1 line · 2 parts',
    'cs-check': 'Check these · 2 lines · 4 parts',
    'cs-unmatched': 'Not matched · 1 line · 5 parts',
  };
  for (const [id, want] of Object.entries(expected)) {
    must(!$(id).hidden, `Expected #${id} to be visible`);
    const got = textOf(`${id}-title`);
    must(got === want, `Expected #${id}-title to be "${want}", got "${got}"`);
  }
};
const checkSums = () => {
  must(!$('cs-sum-parts-row').hidden, 'Expected #cs-sum-parts-row to be visible');
  must(textOf('cs-sum-parts') === '2 lines · 5 parts', `Expected #cs-sum-parts to be "2 lines · 5 parts", got "${textOf('cs-sum-parts')}"`);
  must(!$('cs-sum-unmatched-row').hidden, 'Expected #cs-sum-unmatched-row to be visible');
  must(textOf('cs-sum-unmatched') === '2 lines', `Expected #cs-sum-unmatched to be "2 lines", got "${textOf('cs-sum-unmatched')}"`);
  must(textOf('cs-sum-copies') === '1 owned', `Expected #cs-sum-copies to be "1 owned", got "${textOf('cs-sum-copies')}"`);
};
"""


def _script(config, body):
    return HELPERS_JS + f'\nconst D = {json.dumps(config)};\n' + body


def _full_config(*, name='Harbour Pier', number='MOC-401', photo_name='harbour.png', csv_name='harbour.csv',
                 pdf_name='harbour.pdf', width=None, finish='add'):
    return dict(
        name=name, number=number, designer='M. Brick', link='https://example.invalid/moc-401', licence='Free to build',
        photo=_b64(_png()), photoName=photo_name, csv=_b64(CSV), csvName=csv_name, pdf=_b64(PDF), pdfName=pdf_name,
        width=width, finish=finish,
    )


FULL_FLOW_JS = r"""
if (D.width) checkLayout('step 1 (empty)', D.width);
setText('cs-name', D.name);
setText('cs-number', D.number);
setText('cs-designer', D.designer);
setText('cs-link', D.link);
setText('cs-licence', D.licence);
chooseFile('cs-photo-file', D.photo, D.photoName, 'image/png');
await waitPhoto();
if (D.width) checkLayout('step 1 (filled)', D.width);

$('cs-next-1').click();
await waitFor(() => !$('cs-step-2').hidden, 'step 2 to open');
checkFocus('cs-title-2');
if (D.width) checkLayout('step 2 (empty)', D.width);

chooseFile('cs-parts-file', D.csv, D.csvName, 'text/csv');
await waitFor(() => !$('cs-next-2').hidden && !$('cs-parts-facts').hidden, 'parts preview to load');
checkGroups();
const confirm = document.querySelector('#cs-check-rows button[aria-label="Confirm 2456x"]');
must(confirm, 'Missing Confirm button for 2456x');
confirm.click();
must(confirm.getAttribute('aria-pressed') === 'true',
     `Expected Confirm 2456x aria-pressed="true", got ${confirm.getAttribute('aria-pressed')}`);
if (D.width) checkLayout('step 2 (preview)', D.width);

$('cs-next-2').click();
await waitFor(() => !$('cs-step-3').hidden, 'step 3 to open');
checkFocus('cs-title-3');
checkSums();
if (D.width) checkLayout('step 3 (no pdf)', D.width);

chooseFile('cs-pdf-file', D.pdf, D.pdfName, 'application/pdf');
await waitFor(() => !$('cs-pdf-chosen').hidden, 'PDF to be accepted');
if (D.width) checkLayout('step 3 (with pdf)', D.width);

if (D.finish === 'leave') {
  location.href = '/manage/add';
} else {
  $('cs-add').click();
  await waitFor(() => !$('cs-done').hidden, 'receipt (#cs-done) to appear');
  const heading = textOf('cs-title-done');
  must(heading === `${D.name} was added.`, `Expected receipt "${D.name} was added.", got "${heading}"`);
  must(isVisible($('cs-open')) && $('cs-open').getAttribute('href') !== '#', 'Expected visible #cs-open link on receipt');
  if (D.width) checkLayout('receipt', D.width);
  if (D.finish === 'undo') {
    $('cs-undo').click();
    await waitFor(() => !$('cs-undone').hidden, 'undo message (#cs-undone) to appear');
    must(textOf('cs-undone') === 'This add was undone.', `Expected "This add was undone.", got "${textOf('cs-undone')}"`);
    must($('cs-undo').hidden && $('cs-open').hidden, 'Expected #cs-undo and #cs-open to be hidden after undo');
  }
}
"""


def _add_full_set(env, tmp_path, *, undo=False):
    finish = 'undo' if undo else 'add'
    with _serve(env['client']) as (base, _):
        _draw(tmp_path, [_job(base, tmp_path, 0, script=_script(_full_config(finish=finish), FULL_FLOW_JS))])
    created = _created(env)
    assert len(created) == 1, created
    items = _rows(env, 'SELECT item_id, archived_at FROM custom_item')
    assert len(items) == 1, items
    item_id = items[0]['item_id']
    assert len(_rows(env, 'SELECT * FROM copy WHERE item_id=?', item_id)) == 1
    assert len(_rows(env, 'SELECT * FROM photo WHERE item_id=?', item_id)) == 1
    assert len(_rows(env, 'SELECT * FROM instruction_file WHERE item_id=?', item_id)) == 1
    versions = _rows(env, 'SELECT id FROM custom_item_version WHERE item_id=?', item_id)
    assert len(versions) == 1, versions
    lines = _rows(env, 'SELECT state FROM custom_item_line WHERE version_id=? ORDER BY position', versions[0]['id'])
    assert [line['state'] for line in lines] == ['matched', 'matched', 'inferred', 'unmatched'], lines
    return item_id


def test_add_set_with_file_photo_and_pdf(env, tmp_path):  # noqa: F811
    item_id = _add_full_set(env, tmp_path, undo=False)
    for table in ('custom_item', 'copy', 'photo', 'instruction_file'):
        [row] = _rows(env, f'SELECT archived_at FROM {table} WHERE item_id=?', item_id)
        assert row['archived_at'] is None, (table, row)


def test_skip_parts_list_and_undo(env, tmp_path):  # noqa: F811
    script = _script(dict(name='Signal Box'), r"""
const own = $('cs-kind-own');
own.checked = true;
own.dispatchEvent(new Event('change', {bubbles: true}));
setText('cs-name', D.name);
$('cs-next-1').click();
await waitFor(() => !$('cs-step-2').hidden, 'step 2 to open');
checkFocus('cs-title-2');
$('cs-skip').click();
await waitFor(() => !$('cs-step-3').hidden, 'step 3 to open');
checkFocus('cs-title-3');
must($('cs-sum-parts-row').hidden, 'Expected #cs-sum-parts-row to be hidden when parts list is skipped');
must($('cs-sum-unmatched-row').hidden, 'Expected #cs-sum-unmatched-row to be hidden when parts list is skipped');
$('cs-add').click();
await waitFor(() => !$('cs-done').hidden, 'receipt (#cs-done) to appear');
must(textOf('cs-title-done') === `${D.name} was added.`, `Expected "${D.name} was added.", got "${textOf('cs-title-done')}"`);
$('cs-undo').click();
await waitFor(() => !$('cs-undone').hidden, 'undo message (#cs-undone) to appear');
must(textOf('cs-undone') === 'This add was undone.', `Expected "This add was undone.", got "${textOf('cs-undone')}"`);
must($('cs-undo').hidden && $('cs-open').hidden, 'Expected #cs-undo and #cs-open to be hidden after undo');
""")
    with _serve(env['client']) as (base, _):
        _draw(tmp_path, [_job(base, tmp_path, 0, script=script)])
    assert len(_created(env)) == 1
    [item] = _rows(env, 'SELECT item_id, archived_at FROM custom_item')
    assert item['archived_at'], item
    [copy] = _rows(env, 'SELECT archived_at FROM copy WHERE item_id=?', item['item_id'])
    assert copy['archived_at'], copy
    assert _rows(env, 'SELECT * FROM custom_item_version WHERE item_id=?', item['item_id']) == []


def test_leaving_before_add_writes_nothing(env, tmp_path):  # noqa: F811
    before = _state(env)
    with _serve(env['client']) as (base, seen):
        _draw(tmp_path, [_job(base, tmp_path, 0, script=_script(_full_config(finish='leave'), FULL_FLOW_JS))])
    assert ('POST', PAGE + '/details') in seen, seen
    assert ('POST', PAGE + '/parts') in seen, seen
    assert ('POST', PAGE) not in seen, seen
    assert _state(env) == before


def test_undo_full_add_archives_everything(env, tmp_path):  # noqa: F811
    item_id = _add_full_set(env, tmp_path, undo=True)
    for table in ('photo', 'instruction_file', 'copy', 'custom_item'):
        [row] = _rows(env, f'SELECT archived_at FROM {table} WHERE item_id=?', item_id)
        assert row['archived_at'], (table, row)


def test_narrow_widths_and_touch_targets(env, tmp_path):  # noqa: F811
    with _serve(env['client']) as (base, _):
        jobs = [
            _job(base, tmp_path, index, width=width, script=_script(
                _full_config(
                    name=LONG_NAME, number=f'MOC-{width}',
                    photo_name=LONG_PHOTO, csv_name=LONG_CSV, pdf_name=LONG_PDF, width=width, finish='add',
                ),
                FULL_FLOW_JS,
            ))
            for index, width in enumerate((390, 320))
        ]
        _draw(tmp_path, jobs)


def test_footer_primary_right_edge(env, tmp_path):  # noqa: F811
    script = _script(dict(width=1440), r"""
must(matchMedia(`(width: ${D.width}px)`).matches, `Expected viewport width ${D.width}px, got innerWidth=${innerWidth}`);
must(isVisible($('cs-next-1')), 'Expected #cs-next-1 to be visible on step 1');
must(checkFooterRight('step 1 (empty)', D.width) > 0, 'Expected a visible footer with a primary button');
""")
    with _serve(env['client']) as (base, _):
        _draw(tmp_path, [_job(base, tmp_path, 0, width=1440, script=script)])


def test_way_in_on_add_page(env, tmp_path):  # noqa: F811
    script = _script(dict(page=PAGE), r"""
const row = document.querySelector(`a.bw-add-custom[href="${D.page}"]`);
must(row, `Missing way-in link a.bw-add-custom[href="${D.page}"]`);
must(isVisible(row), 'Way-in row on /manage/add is not visible');
row.scrollIntoView({block: 'center'});
const rect = row.getBoundingClientRect();
must(rect.height >= 56 - 0.01, `Way-in row is ${rect.height.toFixed(1)}px high, expected at least 56px`);
const hit = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2);
must(hit && row.contains(hit), `Way-in row is covered by ${hit ? hit.tagName + '#' + hit.id : 'nothing'}`);
const response = await fetch(row.href, {credentials: 'same-origin'});
must(response.ok, `GET ${row.href} returned ${response.status}`);
const html = await response.text();
must(html.includes('id="bw-custom-set"'), `GET ${row.href} did not return the custom set Add page`);
let prevented = false;
row.addEventListener('click', event => { prevented = event.defaultPrevented; }, {once: true});
row.click();
must(!prevented, 'Click on the way-in row was prevented');
""")
    with _serve(env['client']) as (base, _):
        _draw(tmp_path, [_job(base, tmp_path, 0, path=ADD_PAGE, width=390, wait='.bw-add-custom', script=script)])
