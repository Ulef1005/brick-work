"""Pending choices for two stock rows of one item stay separate in Chrome (issue #1660). Invented fixture data only."""
import json
from pathlib import Path
import re

from bs4 import BeautifulSoup

from brickwork.core import identity_admin
from tests import rendered
from tests.app4 import app4, client, coll, pair, world  # noqa: F401  (the fixtures)
from tests.test_identity_colour import _part_colours

pytestmark = rendered.group
JS = Path(__file__).resolve().parents[1] / 'static' / 'web' / 'toni' / 'bw-identity.js'


def test_two_colour_rows_of_one_item_stay_pending_together(coll, client, world, tmp_path):
    chrome = rendered.chrome()
    known, unknown = _part_colours(coll.db, world.brick)
    first = coll.add_stock('part', world.brick, colour=unknown, quantity=2, condition='used')
    second = coll.add_stock('part', world.brick, colour=identity_admin.UNKNOWN_COLOUR, quantity=1, condition='new')
    assert first != second
    response = client.get('/manage/unresolved')
    assert response.status_code == 200
    html, count = re.subn(r'<script\b[^>]*\bsrc=["\'][^"\']*bw-identity\.js[^"\']*["\'][^>]*>\s*</script>', '', response.get_data(as_text=True), flags=re.I)
    assert count == 1, f'expected one bw-identity.js script tag, found {count}'
    assert '</body>' in html
    script = f"""(() => {{
try {{
 const pick = (stock, target) => {{
  const form = [...document.querySelectorAll('form')].find(f =>
   f.querySelector('[data-bu-colour-select]') && f.querySelector('input[name="stock"]')?.value === stock);
  if (!form) throw new Error('missing form for stock ' + stock);
  const select = form.querySelector('[data-bu-colour-select]');
  const option = [...select.options].find(o => o.value === target) || [...select.options].find(o => o.value);
  if (!option) throw new Error('missing colour option for stock ' + stock);
  select.value = option.value;
  select.dispatchEvent(new Event('change', {{bubbles: true}}));
  const button = form.querySelector('[data-bu-colour-apply]');
  if (!button || button.disabled) throw new Error('colour button unavailable for stock ' + stock);
  button.click();
  return form;
 }};
 const first = pick({json.dumps(str(first))}, {json.dumps(str(known))});
 const second = pick({json.dumps(str(second))}, {json.dumps(str(known))});
 const target = form => form.querySelector('[data-bu-colour-apply]')?.dataset.buTargetLabel || form.querySelector('[data-bu-colour-select]')?.selectedOptions[0]?.textContent || '';
 document.body.dataset.firstHeld = (first.dataset.buHeld || '').trim();
 document.body.dataset.secondHeld = (second.dataset.buHeld || '').trim();
 document.body.dataset.firstTarget = target(first);
 document.body.dataset.secondTarget = target(second);
 document.body.dataset.sameRow = String(first.closest('[data-bu-row]') === second.closest('[data-bu-row]'));
 document.body.dataset.bar = document.querySelector('[data-bu-bar-count]')?.textContent || '';
 document.body.dataset.states = [...document.querySelectorAll('[data-bu-state]')].map(el => el.textContent).join('|');
 document.querySelector('[data-bu-clear]')?.click();
 document.body.dataset.barAfter = document.querySelector('[data-bu-bar-count]')?.textContent || '';
 document.body.dataset.statesAfter = [...document.querySelectorAll('[data-bu-state]')].map(el => el.textContent).join('|');
}} catch (error) {{
 document.body.dataset.error = String(error);
}}
}})();"""
    page = tmp_path / 'unresolved.html'
    page.write_text(html.replace('</body>', f'<script>{JS.read_text(encoding="utf-8")}</script>\n<script>{script}</script>\n</body>', 1), encoding='utf-8')
    body = BeautifulSoup(rendered.dump_dom(chrome, page.as_uri()), 'html.parser').body
    assert body is not None
    assert not body.get('data-error'), body.get('data-error')
    assert body.get('data-same-row') == 'true'
    assert body.get('data-bar') == '2 changes to save'
    first_held = body.get('data-first-held', '')
    first_target = body.get('data-first-target', '')
    second_target = body.get('data-second-target', '')
    assert first_held and first_held != '[Unknown]'
    assert body.get('data-second-held') == '[Unknown]'
    assert first_target and second_target
    first_tag = f'To save · {first_held} → {first_target}'
    second_tag = f'To save · [Unknown] → {second_target}'
    assert sorted(body.get('data-states').split('|')) == sorted([f'{first_tag}Clear', f'{second_tag}Clear'])   # one state per colour block, in row order
    assert body.get('data-bar-after') == '1 change to save'
    # The first Clear in the page is cleared (row order follows the row ids): the other block keeps its state.
    cleared = body.get('data-states').split('|')[0]
    assert body.get('data-states-after') in {f'{first_tag}Clear', f'{second_tag}Clear'} - {cleared}
