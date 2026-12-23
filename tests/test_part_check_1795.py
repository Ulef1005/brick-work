"""#1795: the Set Inspector after Start over, Undo on a new check, the size of the card's three small buttons, and a search without a match.

The script's own behaviour on a mounted screen is in tests/toni_bw_checker_runtime.cjs (run by tests/test_bw_checker.py)."""
import json
from pathlib import Path
import subprocess

from brickwork.core import checker
from scripts import screen_gate
from tests import rendered
from tests.app4 import app4, client, coll, csrf, pair, read  # noqa: F401 (fixtures)
from tests.test_bw_checker import copy, json_state, mutate, page, start  # noqa: F401 (copy is a fixture)
from tests.test_next_steps_1782 import capture, shortest_check

ROOT = Path(__file__).resolve().parents[1]
LINE = 'Your earlier answers are kept. Undo brings them back.'
pytestmark = rendered.group


def run_js(function, *arguments):
    """The result of one function of window.BrickChecker, called with the given values."""
    script = """
const fs=require('node:fs'),vm=require('node:vm');
const [formatting,checker,name,values]=process.argv.slice(1);
const context={window:{},document:{addEventListener(){}}};
vm.runInNewContext(fs.readFileSync(formatting,'utf8')+fs.readFileSync(checker,'utf8'),context);
console.log(JSON.stringify(context.window.BrickChecker[name](...JSON.parse(values))));
"""
    static = ROOT / 'static/web/toni'
    done = subprocess.run([rendered.need_node(), '-e', script, str(static / 'formatting.js'), str(static / 'bw-checker.js'), function, json.dumps(arguments)],
                          check=True, capture_output=True, text=True, timeout=30)
    return json.loads(done.stdout)


def start_over(client, db, copy_id):  # noqa: F811
    """The Start over form of the start screen."""
    done = client.post(f'/workbench/check-parts/{copy_id}',
                       data={'csrf_token': csrf(client), 'action': 'restart', 'session': checker.session(db, copy_id)['id'], 'order': 'inventory'})
    assert done.status_code == 302


def note(client, copy_id):  # noqa: F811
    """The visible line after Start over in the running check, or None."""
    found = page(client, f'/workbench/check-parts/{copy_id}?run=1').select_one('[data-check-body]:not([hidden]) [data-restart-note]:not([hidden])')
    return found.text if found else None


def test_the_line_after_start_over_stays_until_the_first_answer(coll, copy, client):  # noqa: F811
    db = coll.db
    first = start(db, copy)['session']['order'][0]
    assert note(client, copy) is None                                       # a first check replaced nothing
    mutate(db, copy, 'answer', token=first, found=1)
    start_over(client, db, copy)
    assert note(client, copy) == LINE
    assert note(client, copy) == LINE                                       # a reload keeps it
    landing = page(client, f'/workbench/check-parts/{copy}')
    assert LINE not in landing.select_one('[data-start]').text and landing.select_one('[data-check-body]').has_attr('hidden')
    mutate(db, copy, 'answer', token=first, found=1)
    assert note(client, copy) is None
    assert LINE not in client.get(f'/workbench/check-parts/{copy}?run=1').text
    mutate(db, copy, 'undo')
    assert note(client, copy) == LINE                                       # the new answer is taken back: Undo reaches the earlier ones again


def test_starting_over_an_unanswered_check_promises_no_answers(coll, copy, client):  # noqa: F811
    db = coll.db
    first = start(db, copy)['session']['order'][0]
    start_over(client, db, copy)
    assert note(client, copy) is None
    mutate(db, copy, 'answer', token=first, found=1)
    start_over(client, db, copy)
    assert note(client, copy) == LINE
    start_over(client, db, copy)
    assert note(client, copy) is None                                       # this start replaced an unanswered check; Undo of it shows the line again
    mutate(db, copy, 'undo')
    assert note(client, copy) == LINE


def test_a_check_after_a_finished_one_has_no_start_over_line(coll, copy, client):  # noqa: F811
    db = coll.db
    start(db, copy)
    mutate(db, copy, 'finish', checked=False)
    assert start(db, copy)['session']['replaced'] == 'finished'
    assert note(client, copy) is None


def test_undo_is_offered_after_start_over_and_not_on_a_new_check(coll, copy, client):  # noqa: F811
    db = coll.db
    url = f'/workbench/check-parts/{copy}?run=1'

    def steps():
        soup = page(client, url)
        assert all(b.has_attr('hidden') for b in soup.select('[data-action=undo]'))      # the script alone shows an Undo
        return run_js('undoSteps', json_state(soup)['session'])

    token = start(db, copy)['session']['order'][0]
    assert steps() == 0
    saved = mutate(db, copy, 'answer', token=token, found=1)
    assert steps() == 1 and run_js('undoSteps', saved['session']) == 1
    earlier = checker.session(db, copy)
    start_over(client, db, copy)
    assert checker.session(db, copy)['answers'] == {}
    assert steps() == 1
    restored = mutate(db, copy, 'undo')
    assert checker.session(db, copy) == earlier and restored['session']['answers'] == {token: 'answered'}


def test_a_search_without_a_match_names_the_text(coll, copy, client):  # noqa: F811
    line = page(client, '/workbench/check-parts').select_one('#bw-check-choices [data-no-match]')
    assert line.has_attr('hidden') and line.text == ''
    assert run_js('noMatch', 'castle <b>', 0) == 'Nothing matches \u201ccastle <b>\u201d.'
    assert run_js('noMatch', 'castle', 1) == '' and run_js('noMatch', '', 0) == ''


def test_the_resume_line_has_the_count_the_script_rewrites(coll, copy, client):  # noqa: F811
    db = coll.db
    token = start(db, copy)['session']['order'][0]
    mutate(db, copy, 'answer', token=token, found=1)
    soup = page(client, f'/workbench/check-parts/{copy}')
    count = soup.select_one('.check-saved [data-entries-done]').text
    assert count == '1 of 3 entries done' == run_js('entriesDone', json_state(soup))


# Back on the first line changes no answer and is a step of its own, so Undo shows on the same card.
MEASURE = """
const nap=ms=>new Promise(r=>setTimeout(r,ms));
// Nobody answers a browser dialog here: an open one would stop the page for good.
window.confirm=()=>true;window.alert=()=>{};
window.addEventListener('beforeunload',e=>e.stopImmediatePropagation(),true);
const root=document.querySelector('#bw-checker');
const until=async(find,what)=>{const end=Date.now()+5000;let found=find();while(!found&&Date.now()<end){await nap(50);found=find();}if(!found)throw new Error('no '+what+': '+root.innerText.slice(0,300));return found;};
await nap(500);
const resume=root.querySelector('[data-resume]');
if(resume&&resume.offsetParent)resume.click();
const named=name=>[...root.querySelectorAll('.chk-nav button')].find(b=>b.offsetParent&&b.textContent.trim()===name);
(await until(()=>named('Back'),'Back')).click();
await until(()=>named('Undo'),'Undo');
await until(()=>root.querySelector('[data-save-status]').textContent!=='Saving','saved step');
const box=b=>{const r=b.getBoundingClientRect();return {name:b.textContent.trim(),left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height};};
for(const name of ['Back','Skip for later','Undo']){
  const b=box(await until(()=>named(name),name));
  if(b.width<44||b.height<44)throw new Error(innerWidth+' px wide: '+name+' is '+b.width+' x '+b.height+' px');
}
const boxes=[...root.querySelectorAll('.chk-card button')].filter(b=>b.offsetParent).map(box);
boxes.forEach((a,i)=>boxes.slice(i+1).forEach(b=>{
  if(a.left<b.right&&b.left<a.right&&a.top<b.bottom&&b.top<a.bottom)throw new Error(innerWidth+' px wide: '+a.name+' overlaps '+b.name);
}));
"""


def test_back_skip_and_undo_are_44_px_and_do_not_overlap(tmp_path):
    """Both widths in one demo world and one capture run: building the world is the slow part."""
    from tests.test_bw_checker_found_list_1724 import START
    chrome = rendered.chrome()
    widths = (390, 768)
    with screen_gate.world('demo') as base:
        job = {'url': shortest_check(base), 'theme': 'light', 'wait': '#bw-checker'}
        jobs = [dict(job, width=widths[0], out=str(tmp_path / 'start.png'), script=START)]
        jobs += [dict(job, width=width, out=str(tmp_path / f'card-{width}.png'), script=MEASURE) for width in widths]
        (tmp_path / 'jobs.json').write_text(json.dumps({'jobs': jobs}))
        code, output = capture(chrome, tmp_path / 'jobs.json', 90)
    assert code == 0, f'{code}: {output}'
    assert all((tmp_path / f'card-{width}.png').stat().st_size > 0 for width in widths)
