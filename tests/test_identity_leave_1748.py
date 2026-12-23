"""Leaving with unsaved changes that all save writes no after-save notice (issue #1748). Invented fixture data only."""
import json
from pathlib import Path
import re

from bs4 import BeautifulSoup

from tests import rendered
from tests.app4 import app4, client, coll, pair, world  # noqa: F401  (the fixtures)
from tests.test_identity_colour import _part_colours

pytestmark = rendered.group
TONI = Path(__file__).resolve().parents[1] / 'static' / 'web' / 'toni'
JS = ''.join((TONI / name).read_text(encoding='utf-8') for name in ('bw-request.js', 'bw-identity.js'))


def test_leave_save_all_saved_writes_no_after_save_record(coll, client, world, tmp_path):
    chrome = rendered.chrome()
    known, unknown = _part_colours(coll.db, world.brick)
    stock = coll.add_stock('part', world.brick, colour=unknown, quantity=2, condition='used')
    response = client.get('/manage/unresolved')
    assert response.status_code == 200
    html, count = re.subn(r'<script\b[^>]*\bsrc=["\'][^"\']*bw-identity\.js[^"\']*["\'][^>]*>\s*</script>', '', response.get_data(as_text=True), flags=re.I)
    assert count == 1, f'expected one bw-identity.js script tag, found {count}'
    assert '</body>' in html
    script = f"""(() => {{
try {{
 const probeKey = 'bu-probe';
 sessionStorage.setItem(probeKey, 'ok');
 document.body.dataset.probe = sessionStorage.getItem(probeKey) || 'missing';
 sessionStorage.removeItem(probeKey);
 let fetchCalled = false;
 window.fetch = (url, init) => {{
  if (init?.body instanceof FormData && init.body.get('action') === 'save_batch') {{
   fetchCalled = true;
   return Promise.resolve({{
    ok: true,
    status: 200,
    json: () => Promise.resolve({{saved: [{{index: 0, event_id: 1}}], refused: [], event_id: 1}}),
   }});
  }}
  return Promise.resolve({{ok: false, status: 404, json: () => Promise.resolve({{}})}});
 }};
 const form = [...document.querySelectorAll('form')].find(f =>
  f.querySelector('[data-bu-colour-select]') && f.querySelector('input[name="stock"]')?.value === {json.dumps(str(stock))});
 if (!form) throw new Error('missing form for stock');
 const select = form.querySelector('[data-bu-colour-select]');
 const option = [...select.options].find(o => o.value === {json.dumps(str(known))}) || [...select.options].find(o => o.value);
 if (!option) throw new Error('missing colour option');
 select.value = option.value;
 select.dispatchEvent(new Event('change', {{bubbles: true}}));
 const button = form.querySelector('[data-bu-colour-apply]');
 if (!button || button.disabled) throw new Error('colour button unavailable');
 button.click();
 const link = document.createElement('a');
 link.href = location.href.split('#')[0] + '#gone';
 link.textContent = 'Leave';
 document.body.appendChild(link);
 link.click();
 const leaveDim = document.querySelector('[data-bu-leave-dim]');
 const leaveSave = document.querySelector('[data-bu-leave-save]');
 if (!leaveDim || leaveDim.hidden || !leaveSave) throw new Error('leave dialog did not open');
 leaveSave.click();
 setTimeout(() => {{
  try {{
   document.body.dataset.fetchCalled = String(fetchCalled);
   document.body.dataset.hash = location.hash;
   const raw = sessionStorage.getItem('bu-after-save' + location.pathname);
   document.body.dataset.afterSave = raw === null ? 'none' : raw;
  }} catch (error) {{
   document.body.dataset.error = String(error);
  }}
 }}, 100);
}} catch (error) {{
 document.body.dataset.error = String(error);
}}
}})();"""
    page = tmp_path / 'unresolved.html'
    page.write_text(html.replace('</body>', f'<script>{JS}</script>\n<script>{script}</script>\n</body>', 1), encoding='utf-8')
    body = BeautifulSoup(rendered.dump_dom(chrome, page.as_uri()), 'html.parser').body
    assert body is not None
    assert not body.get('data-error'), body.get('data-error')
    assert body.get('data-probe') == 'ok'
    assert body.get('data-fetch-called') == 'true'
    assert body.get('data-hash') == '#gone'
    assert body.get('data-after-save') == 'none', body.get('data-after-save')


def test_a_lost_save_says_so_and_offers_the_reload(coll, client, world, tmp_path):
    """#1792: no reply or a server error: the page cannot know what was saved, keeps the choices visible and offers Reload page."""
    chrome = rendered.chrome()
    known, unknown = _part_colours(coll.db, world.brick)
    stock = coll.add_stock('part', world.brick, colour=unknown, quantity=2, condition='used')
    html, count = re.subn(r'<script\b[^>]*\bsrc=["\'][^"\']*bw-identity\.js[^"\']*["\'][^>]*>\s*</script>', '',
                          client.get('/manage/unresolved').get_data(as_text=True), flags=re.I)
    assert count == 1
    for name, reply, cause in (('offline', "Promise.reject(new TypeError('Failed to fetch'))", 'No connection.'),
                               ('fault', 'Promise.resolve({ok: false, status: 500})', 'Something went wrong on the server.')):
        script = """(() => { try {
 window.fetch = () => REPLY;
 const form = [...document.querySelectorAll('form')].find(f => f.querySelector('[data-bu-colour-select]') && f.querySelector('input[name="stock"]')?.value === STOCK);
 const select = form.querySelector('[data-bu-colour-select]');
 select.value = KNOWN; select.dispatchEvent(new Event('change', {bubbles: true}));
 form.querySelector('[data-bu-colour-apply]').click();
 document.querySelector('[data-bu-save]').click();
 setTimeout(() => {
  const error = document.querySelector('[data-bu-bar-error]');
  document.body.dataset.words = error?.firstChild.textContent || '';
  document.body.dataset.button = error?.querySelector('button')?.textContent || '';
  document.body.dataset.states = [...document.querySelectorAll('[data-bu-state]')].map(el => el.textContent).join('|');
 }, 100);
} catch (error) { document.body.dataset.error = String(error); } })();"""
        script = script.replace('REPLY', reply).replace('STOCK', json.dumps(str(stock))).replace('KNOWN', json.dumps(str(known)))
        page = tmp_path / f'lost-{name}.html'
        page.write_text(html.replace('</body>', f'<script>{JS}</script>\n<script>{script}</script>\n</body>', 1), encoding='utf-8')
        body = BeautifulSoup(rendered.dump_dom(chrome, page.as_uri()), 'html.parser').body
        assert not body.get('data-error'), body.get('data-error')
        assert body.get('data-words') == (cause + ' It is not certain whether this was saved. Open this page in a new tab to see what was saved; '
                                          'your choices stay visible here until you reload.')
        assert body.get('data-button') == 'Reload page' and 'To save' in body.get('data-states')
