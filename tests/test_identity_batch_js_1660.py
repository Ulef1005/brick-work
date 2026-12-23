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
TONI = Path(__file__).resolve().parents[1] / 'static' / 'web' / 'toni'
JS = ''.join((TONI / name).read_text(encoding='utf-8') for name in ('bw-request.js', 'bw-identity.js'))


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
    page.write_text(html.replace('</body>', f'<script>{JS}</script>\n<script>{script}</script>\n</body>', 1), encoding='utf-8')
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


def test_choose_and_link_replace_each_other(coll, client, world, tmp_path):
    """Choosing a guess and linking a BrickLink number replace each other in Chrome (issue #1748)."""
    chrome = rendered.chrome()
    coll.link(world.brick, '3001x', kind='P', status='to_check')
    response = client.get('/manage/unresolved')
    assert response.status_code == 200
    html, count = re.subn(r'<script\b[^>]*\bsrc=["\'][^"\']*bw-identity\.js[^"\']*["\'][^>]*>\s*</script>', '', response.get_data(as_text=True), flags=re.I)
    assert count == 1, f'expected one bw-identity.js script tag, found {count}'
    assert '</body>' in html
    script = f"""(() => {{
try {{
 const row = [...document.querySelectorAll('[data-bu-row]')].find(r => r.dataset.itemId === {json.dumps(str(world.brick))});
 if (!row) throw new Error('missing row for item');
 const chooseBtn = row.querySelector('form.bu-guess button[value="choose"]');
 if (!chooseBtn || chooseBtn.disabled) throw new Error('missing choose button');
 const guess = chooseBtn.closest('.bu-guess');
 const linkForm = row.querySelector('.bu-link-form');
 if (!linkForm) throw new Error('missing link form');
 const numberInput = linkForm.querySelector('input[name="number"]');
 const linkBtn = linkForm.querySelector('button[value="link"]');
 if (!numberInput || !linkBtn) throw new Error('missing link controls');
 const bar = () => document.querySelector('[data-bu-bar-count]')?.textContent || '';
 const states = () => [...row.querySelectorAll('[data-bu-state]')].map(el => el.textContent).join('|');
 chooseBtn.click();
 document.body.dataset.barFirst = bar();
 document.body.dataset.chosenFirst = String(guess.classList.contains('p-chosen'));
 document.body.dataset.statesFirst = states();
 const details = linkForm.closest('details');
 if (details) details.open = true;
 numberInput.value = '4711';
 linkBtn.click();
 document.body.dataset.barLink = bar();
 document.body.dataset.chosenAfterLink = String(guess.classList.contains('p-chosen'));
 document.body.dataset.pressedAfterLink = chooseBtn.getAttribute('aria-pressed') || '';
 document.body.dataset.linkChosen = String(linkBtn.classList.contains('p-chosen-btn'));
 document.body.dataset.statesLink = states();
 chooseBtn.click();
 document.body.dataset.barSecond = bar();
 document.body.dataset.chosenSecond = String(guess.classList.contains('p-chosen'));
 document.body.dataset.pressedSecond = chooseBtn.getAttribute('aria-pressed') || '';
 document.body.dataset.linkChosenSecond = String(linkBtn.classList.contains('p-chosen-btn'));
 document.body.dataset.statesSecond = states();
}} catch (error) {{
 document.body.dataset.error = String(error);
}}
}})();"""
    page = tmp_path / 'unresolved-choose-link.html'
    page.write_text(html.replace('</body>', f'<script>{JS}</script>\n<script>{script}</script>\n</body>', 1), encoding='utf-8')
    body = BeautifulSoup(rendered.dump_dom(chrome, page.as_uri()), 'html.parser').body
    assert body is not None
    assert not body.get('data-error'), body.get('data-error')
    assert body.get('data-bar-first') == '1 change to save'
    assert body.get('data-chosen-first') == 'true'
    assert body.get('data-states-first') == 'To save · this one, 3001xClear'
    assert body.get('data-bar-link') == '1 change to save'
    assert body.get('data-chosen-after-link') == 'false'
    assert body.get('data-pressed-after-link') == 'false'
    assert body.get('data-link-chosen') == 'true'
    assert body.get('data-states-link') == 'To save · link 4711Clear'
    assert body.get('data-bar-second') == '1 change to save'
    assert body.get('data-chosen-second') == 'true'
    assert body.get('data-pressed-second') == 'true'
    assert body.get('data-link-chosen-second') == 'false'
    assert body.get('data-states-second') == 'To save · this one, 3001xClear'
