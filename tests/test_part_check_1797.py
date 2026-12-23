"""#1797: every page says the same about whether a copy is checked: the switch "Set is checked" or a Rebrickable pull (`copy.checked_by`).
The set page's progress, the list of checks, the sell box and the listing text are read for the same copy. The rendered tests at the end draw
the set page and a check on a phone; the words of the set page's line are in tests/test_collection_item_page.py."""
import html
import json
import re
import time
from urllib.request import urlopen

from bs4 import BeautifulSoup
import pytest

from brickwork.core import checker, collection, selling
from scripts import screen_gate
from tests import rendered
from tests.test_bw_sync import pair, store  # noqa: F401
from tests.test_bw_sync_lost_parts import copy_of


def derived_copy(db):
    copy_id = copy_of(db, '2070-1')
    db.execute("UPDATE copy SET completeness_source='derived' WHERE id=?", (copy_id,))
    db.commit()
    return copy_id


def progress_of(db, copy_id):
    item = db.execute('SELECT item_id FROM copy WHERE id=?', (copy_id,)).fetchone()[0]
    return collection.detail(db, item, copy_id=copy_id)['progress']


def places(db, copy_id):
    """What each of the four places says: True where the copy counts as checked."""
    card = selling.card(db, copy_id)
    listed = next(r['copy'] for r in checker.choices(db) if r['copy']['id'] == copy_id)
    return dict(set_page=progress_of(db, copy_id)['counts_checked'], checks=listed['set_checked'],
                sell_box='Not checked' not in [p['text'] for p in card['pills']],
                listing='Completeness: not checked' not in card['text'].splitlines())


def switch_on(db, copy_id):
    checker.set_checked(db, copy_id, True)


def switch_off(db, copy_id):
    checker.set_checked(db, copy_id, True)
    checker.set_checked(db, copy_id, False)


def pulled(db, copy_id):
    checker.mark_pulled(db, copy_id, [], 'rebrickable')
    assert db.execute('SELECT checked_by FROM copy WHERE id=?', (copy_id,)).fetchone()[0] == 'rebrickable'


@pytest.mark.parametrize('change,counts,flag', [(switch_on, True, True), (switch_off, False, False), (pulled, True, False)])
def test_the_four_places_agree(store, change, counts, flag):  # noqa: F811
    copy_id = derived_copy(store)
    change(store, copy_id)
    assert places(store, copy_id) == dict(set_page=counts, checks=counts, sell_box=counts, listing=counts)
    assert checker.checked(store, copy_id) is flag                       # the API's `checked` stays the switch alone


def test_answering_every_line_does_not_count_as_checked_until_the_switch_is_on(store):  # noqa: F811
    copy_id = derived_copy(store)
    lines = [r['token'] for r in checker.rows(store, copy_id, decorate=False) if r['kind'] == 'part']
    checker.mark(store, copy_id, [(token, dict(checked=True)) for token in lines])
    progress = progress_of(store, copy_id)
    assert progress['checked_lines'] == progress['lines'] > 0 and progress['counts_checked'] is False
    switch_on(store, copy_id)
    assert progress_of(store, copy_id)['counts_checked'] is True


def test_the_list_of_checks_puts_a_pulled_copy_after_one_still_to_check(store):  # noqa: F811
    first, second = sorted(derived_copy(store) for _ in range(2))        # equal copies are listed by id, so only the label can move the first one down
    pulled(store, first)
    assert [r['copy']['id'] for r in checker.choices(store) if r['copy']['id'] in (first, second)] == [second, first]


# ---------- rendered: the set page and a check on a phone ----------

NAP = 'const nap=ms=>new Promise(r=>setTimeout(r,ms));await nap(1000);\n'

# Answers the first LIMIT lines of the running check as found, over the page's own endpoint; LIMIT 0 answers all and ends the check unmarked.
ANSWER = NAP + """
const root=document.querySelector('#bw-checker'),state=JSON.parse(root.querySelector('[data-check-state]').textContent),limit=LIMIT;
const need=new Map(state.rows.map(r=>[r.token,r.quantity]));
const send=async data=>{const r=await fetch(root.dataset.endpoint,{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({...data,operation:crypto.randomUUID(),session:state.session.id,csrf_token:root.dataset.csrf})});
  if(!r.ok)throw new Error(data.action+' was refused: '+(await r.text()).slice(0,300));};
for(const token of limit?state.session.order.slice(0,limit):state.session.order)await send({action:'answer',token,found:need.get(token)});
if(!limit)await send({action:'finish',checked:false});
"""

SHOW_ALL = NAP + """
const link=[...document.querySelectorAll('#bw-checker button')].find(b=>b.textContent.startsWith('Show all '));
if(!link||!link.offsetParent)throw new Error('no Show all link: '+document.querySelector('#bw-checker').innerText.slice(0,300));
const h=link.getBoundingClientRect().height,style=getComputedStyle(link);
if(h<44)throw new Error(link.textContent+' is '+h+' px high: display '+style.display+', min-height '+style.minHeight+', height '+style.height);
"""

FIND_MARK = NAP + """
document.querySelector('[aria-controls="bw-box-status"][aria-expanded="false"]')?.click();
const mark=document.querySelector('[data-bc-mark-checked]');
if(!mark||!mark.offsetParent)throw new Error('no Mark as checked: '+document.querySelector('[data-bc-copy-head]')?.innerText);
"""

MARK_HEIGHT = FIND_MARK + """
const h=mark.getBoundingClientRect().height;
if(h<44)throw new Error('Mark as checked is '+h+' px high');
"""

# A phone zooms out to fit a page that is too wide, so innerWidth follows the overflow: the media query gives the width the page is laid out for.
FITS = NAP + """
if(!matchMedia('(width: 320px)').matches)throw new Error('the page is not laid out for 320 px: '+innerWidth);
const D=document.documentElement;
if(D.scrollWidth>320){
  const wide=[...document.querySelectorAll('body *')].map(e=>[e,e.getBoundingClientRect()]).filter(([,r])=>r.width&&r.right>320.5)
    .map(([e,r])=>e.tagName+'.'+(e.getAttribute('class')||e.id)+' '+Math.round(r.left)+' to '+Math.round(r.right));
  throw new Error('sideways scroll: '+D.scrollWidth+' · '+wide.slice(0,25).join(' | '));
}
"""

# The write is real; its answer is held back from the page, so the page does not reload under this script.
TAP_MARK = FIND_MARK + """
const real=window.fetch;let sent=null;
window.fetch=async(url,options)=>{const r=await real(url,options);sent={url:String(url),body:JSON.parse(options.body),ok:r.ok};return new Promise(()=>{});};
mark.click();
for(let i=0;i<250&&!sent;i++)await nap(20);
if(!sent||!sent.ok||!sent.url.endsWith('/set-checked')||sent.body.wanted!==true)throw new Error('Mark as checked sent '+JSON.stringify(sent));
"""

MARKED = NAP + """
const line=document.querySelector('.bc-progress-subline')?.textContent||'';
if(!line.endsWith('all checked'))throw new Error('the line says: '+line);
if(document.querySelector('[data-bc-mark-checked]'))throw new Error('Mark as checked is still there');
if(document.querySelector('[data-bc-pl-checked]').getAttribute('aria-checked')!=='true')throw new Error('the switch is off');
"""


def short_check(base):
    """(check page, set page) of the copy with the fewest lines that has at least seven to answer and is not sealed."""
    choices = urlopen(base + '/workbench/check-parts', timeout=30).read().decode()
    found, end = [], time.monotonic() + 20
    for path in dict.fromkeys(re.findall(r'/workbench/check-parts/[0-9a-f-]{32,36}', choices)):
        body = urlopen(base + path, timeout=20).read().decode()
        state = json.loads(BeautifulSoup(body, 'html.parser').select_one('[data-check-state]').string)
        lines = [r['kind'] for r in state['rows'] if r['kind'] != 'spare']
        if len(lines) >= 7 and lines.count('part') >= 2 and state['copy']['completeness'] != 'sealed':
            found.append((len(lines), base + path, base + html.unescape(re.search(r'data-copy-url="([^"]+)"', body)[1])))
        if found and time.monotonic() > end:
            break
    assert found, 'the demo world has no copy with seven lines to check'
    return min(found)[1:]


def draw(tmp_path, steps):
    """Run `steps`, (url, width, script) each, one after the other in Chrome; a script that throws fails the test with its message."""
    from tests.test_next_steps_1782 import capture
    jobs = [dict(url=url, width=width, theme='light', wait='#bw-checker' if '/check-parts/' in url else '#bw-collection',
                 out=str(tmp_path / f'{n}.png'), script=script) for n, (url, width, script) in enumerate(steps)]
    (tmp_path / 'jobs.json').write_text(json.dumps(dict(jobs=jobs)))
    code, output = capture(rendered.chrome(), tmp_path / 'jobs.json', 180)
    assert code == 0, f'{code}: {output}'


@rendered.group
def test_show_all_checked_lines_is_a_full_touch_target_on_a_phone(tmp_path):
    from tests.test_bw_checker_found_list_1724 import START
    rendered.chrome()
    with screen_gate.world('demo') as base:
        check, _ = short_check(base)
        draw(tmp_path, [(check, 390, START), (check, 390, ANSWER.replace('LIMIT', '5')), (check + '?run=1', 390, SHOW_ALL)])


@rendered.group
def test_mark_as_checked_on_a_phone_and_the_set_page_at_320(tmp_path):
    from tests.test_bw_checker_found_list_1724 import START
    rendered.chrome()
    with screen_gate.world('demo') as base:
        check, page = short_check(base)
        draw(tmp_path, [(check, 390, START), (check, 390, ANSWER.replace('LIMIT', '0')), (page, 390, MARK_HEIGHT), (page, 320, FITS),
                        (page, 390, TAP_MARK), (page, 390, MARKED), (page, 320, FITS)])
