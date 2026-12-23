"""#1796: Add on the iPhone: a picture from the library, what is chosen above the button, and the results above the keyboard."""
import json
from pathlib import Path
import subprocess

from bs4 import BeautifulSoup
import pytest

from scripts import screen_gate
from tests import rendered
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401  (fixtures)
from tests.test_next_steps_1782 import capture

ROOT = Path(__file__).resolve().parents[1]
LONG = 'a-very-long-set-name-of-a-big-castle-final.xml'
CUT = 'a-very-long-set-name…final.xml'


def test_the_photo_field_offers_the_camera_and_the_library(world, client):  # noqa: F811
    response = client.get('/manage/add')
    assert response.status_code == 200
    photo = BeautifulSoup(response.data, 'html.parser').select_one('input[data-photo]')
    assert photo['type'] == 'file' and photo['accept'] == 'image/*'
    assert not photo.has_attr('capture')



def test_the_search_field_is_not_taken_for_a_contact_field(world, client):  # noqa: F811
    """iPhone Safari offers "AutoFill Contact" on a field whose visible words hold "name"; the line below says that a number works."""
    soup = BeautifulSoup(client.get('/manage/add').data, 'html.parser')
    field = soup.select_one('input#catalogue-query')
    assert field['placeholder'] == field['aria-label'] == 'Search the catalogue'
    assert soup.select_one('[data-result-count]').get_text() == 'Search the catalogue by number or name'


def bar(mode, *names):
    """The status line and the review button after these files are chosen in this mode (bw-add.js in the node runtime)."""
    result = subprocess.run([rendered.need_node(), str(ROOT / 'tests/toni_bw_add_runtime.cjs'), mode, *names],
                            capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize('mode, names, line, button, disabled', [
    ('photo', [], 'No photo chosen yet', 'Review the photo', True),
    ('photo', ['a.jpg'], '1 photo chosen', 'Review the photo', False),
    ('file', [], 'No file chosen yet', 'Review the file', True),
    ('file', ['castle.xml'], 'castle.xml', 'Review the file', False)])
def test_the_bar_says_what_is_chosen(mode, names, line, button, disabled):
    assert bar(mode, *names) == {'line': line, 'parts': [], 'button': button, 'disabled': disabled}


def test_a_long_file_name_is_cut_in_the_middle_and_read_in_full():
    shown = bar('file', LONG)
    assert shown['line'] == '' and shown['disabled'] is False
    assert [p['text'] for p in shown['parts'] if p['hidden']] == [CUT]
    assert [p['text'] for p in shown['parts'] if not p['hidden']] == [LONG]     # a screen reader reads it once


# The search answer is a stand-in with enough rows to fill the screen, so the test does not depend on the demo catalogue.
MEASURE = """
const nap=ms=>new Promise(r=>setTimeout(r,ms));
const check=(ok,what,seen)=>{if(!ok)throw new Error(what+': '+JSON.stringify(seen));};
const root=document.querySelector('#bw-add'),search=root.querySelector('[data-search]'),results=root.querySelector('[data-results]');
const tabs=document.querySelector('.bp-tabbar'),nav=tabs.querySelector('.tabbar'),bar=root.querySelector('[data-intake] .bw-add-bar');
const items=[...Array(40)].map((_,i)=>({item_id:i+1,kind:'set',number:`${1000+i}-1`,label:`${1000+i}-1`,name:'Synthetic castle',type_name:'Set',color_id:null}));
const real=window.fetch;
window.fetch=(url,options)=>String(url).includes('/search?')?Promise.resolve(new Response(JSON.stringify({count:items.length,items}))):real(url,options);
await nap(300);
search.value='castle';search.dispatchEvent(new Event('input',{bubbles:true}));
for(let i=0;i<100&&results.children.length<items.length;i++)await nap(50);
check(results.children.length===items.length,'no results',results.children.length);
const state=async()=>{
  window.scrollTo(0,0);await nap(100);
  const last=results.lastElementChild.getBoundingClientRect(),own=bar.getBoundingClientRect();
  return {tabs:getComputedStyle(tabs).display,shown:nav.getClientRects().length>0,position:getComputedStyle(bar).position,over:own.top<last.bottom-1,searching:root.classList.contains('bw-add-searching')};
};
// A headless page that is not the focused one moves activeElement but fires no focus or blur event: then the test sends the event itself.
const move=async name=>{
  let heard=false;const hear=()=>{heard=true;};
  search.addEventListener(name,hear);search[name]();await nap(50);search.removeEventListener(name,hear);
  if(!heard)search.dispatchEvent(new FocusEvent(name));
};
await move('blur');
const before=await state();
await move('focus');
check(document.activeElement===search,'the search does not take the focus',document.activeElement.outerHTML.slice(0,200));
const during=await state();
await move('blur');
await nap(600);   // the bars wait for the keyboard to close
const after=await state();
const seen={before,during,after,width:window.innerWidth,focused:document.hasFocus()};
check(before.position==='sticky'&&before.over&&!before.searching,'the bar does not stick over the results',seen);
if(phone){
  check(before.shown,'no tab bar before the search',seen);
  check(during.searching,'no class on the page',seen);
  check(during.tabs==='none'&&!during.shown,'the tab bar stays',seen);
  check(during.position==='static'&&!during.over,'the review bar stays over the results',seen);
}else check(JSON.stringify(during)===JSON.stringify(before),'the focus changes a wide page',seen);
check(JSON.stringify(after)===JSON.stringify(before),'the bars do not come back',seen);
// The cut name fits on one line and its full name takes no room.
root.querySelector('input[name=mode][value=file]').click();
const review=root.querySelector('[data-review]'),line=root.querySelector('[data-queued]');
check(review.disabled&&line.textContent==='No file chosen yet','nothing chosen',line.textContent);
const chosen=new DataTransfer(),input=root.querySelector('[data-file]');
chosen.items.add(new File(['x'],LONG));input.files=chosen.files;input.dispatchEvent(new Event('change',{bubbles:true}));
const [cut,full]=line.children;
check(cut&&cut.textContent===CUT&&cut.getAttribute('aria-hidden')==='true','the cut name',line.innerHTML);
check(cut.getClientRects().length===1,'the cut name wraps',cut.getClientRects().length);
check(full&&full.textContent===LONG&&!full.hasAttribute('aria-hidden')&&full.getBoundingClientRect().width<=1,'the full name',line.innerHTML);
check(!review.disabled,'the button waits',review.textContent);
"""


@rendered.group
@pytest.mark.parametrize('width', [390, 1280])
def test_the_bars_make_way_for_the_results_on_a_phone_only(tmp_path, width):
    chrome = rendered.chrome()
    names = f'const phone={json.dumps(width < 768)},LONG={json.dumps(LONG)},CUT={json.dumps(CUT)};\n'
    with screen_gate.world('demo') as base:
        job = {'url': base + '/manage/add', 'width': width, 'theme': 'light', 'wait': '#bw-add', 'out': str(tmp_path / 'add.png'), 'script': names + MEASURE}
        (tmp_path / 'jobs.json').write_text(json.dumps({'jobs': [job]}))
        code, output = capture(chrome, tmp_path / 'jobs.json', 90)
    assert code == 0, f'{code}: {output}'
