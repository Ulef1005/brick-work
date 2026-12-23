"""#1782, #1627: an empty Workbench page, a finished check and a new set each offer the next step as a link."""
from collections import Counter
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import time
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

from bs4 import BeautifulSoup
from flask import url_for
import pytest

from scripts import screen_gate
from tests import rendered
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parents[1]
COPY = '0123456789abcdef0123456789abcdef'


def path_of(client, endpoint, **values):  # noqa: F811
    with client.application.test_request_context():
        return urlsplit(url_for(endpoint, **values)).path


def page(client, url):  # noqa: F811
    response = client.get(url)
    assert response.status_code == 200, url
    return BeautifulSoup(response.data, 'html.parser')


def words(soup):
    return ' '.join(soup.get_text(' ').split())


def link(soup, text):
    return next((a for a in soup.select('a[href]') if ' '.join(a.get_text(' ').split()) == text), None)


def make_read_only(monkeypatch):
    """The views import the switch from brickwork.api on every call."""
    import brickwork.api
    monkeypatch.setattr(brickwork.api, 'read_only', lambda: True)


def no_gaps(monkeypatch):
    from brickwork.core import workbench
    for name in ('gaps', 'picker', 'matches'):
        monkeypatch.setattr(workbench, name, lambda *a, **k: [])


@pytest.fixture
def set_copy(client, coll):  # noqa: F811
    """(copy id, item id) of a set copy that Check parts offers."""
    from brickwork.web.admin_ops import open_collection
    from tests.test_bw_planning import evidence
    evidence(coll)
    offered = client.get('/workbench/check-parts').get_data(as_text=True)
    with client.application.test_request_context():
        with open_collection(read_only=True) as db:
            rows = db.execute("SELECT c.id, c.item_id FROM main.copy c JOIN main.item i ON i.id=c.item_id "
                              "WHERE i.kind='set' ORDER BY c.id").fetchall()
    found = next(((r[0], r[1]) for r in rows if '/workbench/check-parts/' + r[0] in offered), None)
    assert found, 'Check parts offers no set copy'
    return found


def test_part_runner_without_gaps_links_to_the_check(client, monkeypatch):  # noqa: F811
    no_gaps(monkeypatch)
    soup = page(client, '/workbench/part-picker')
    assert 'No recorded missing parts.' in words(soup)
    assert 'Check a set to record its gaps.' not in words(soup)
    check = link(soup, 'Check a set')
    assert check and urlsplit(check['href']).path == path_of(client, 'web.bw_check_parts')


def test_matchmaker_without_matches_links_to_add_and_the_check(client, monkeypatch):  # noqa: F811
    no_gaps(monkeypatch)
    soup = page(client, '/workbench/matcher')
    assert 'No exact matches in loose stock.' in words(soup)
    add, check = link(soup, 'Add parts'), link(soup, 'Check a set')
    assert add and urlsplit(add['href']).path == path_of(client, 'web.bw_add')
    assert check and urlsplit(check['href']).path == path_of(client, 'web.bw_check_parts')


def test_matchmaker_on_a_read_only_instance_has_no_add_link(client, monkeypatch):  # noqa: F811
    no_gaps(monkeypatch)
    make_read_only(monkeypatch)
    soup = page(client, '/workbench/matcher')
    assert link(soup, 'Add parts') is None
    assert link(soup, 'Check a set')


def test_picker_with_copies_but_no_parts_keeps_its_line(client, coll, monkeypatch):  # noqa: F811
    from brickwork.core import workbench
    from tests.test_bw_planning import evidence
    evidence(coll)
    seen, real = [], workbench.gaps

    def gaps(*args, **kwargs):
        rows = real(*args, **kwargs)
        seen.extend(r['copy_id'] for r in rows if r['target'] == 'part')
        return rows

    monkeypatch.setattr(workbench, 'gaps', gaps)
    monkeypatch.setattr(workbench, 'picker', lambda *a, **k: [])
    page(client, '/workbench/part-picker')
    assert seen, 'the test data has no copy with a missing part'
    assert 'No missing parts for these copies.' in words(page(client, '/workbench/part-picker?copy=' + seen[0]))


def test_a_set_check_knows_its_next_pages(client, set_copy):  # noqa: F811
    copy_id, item_id = set_copy
    root = page(client, path_of(client, 'web.bw_check_copy', copy_id=copy_id)).select_one('#bw-checker')
    back, order = urlsplit(root['data-copy-url']), urlsplit(root['data-order-url'])
    assert back.path == path_of(client, 'web.bw_collection_item', item_id=item_id)
    assert copy_id in back.query
    assert order.path == path_of(client, 'web.bw_planning_order')
    query = parse_qs(order.query)
    assert query['sel'] == ['1'] and query['copy'] == [copy_id]


def receipt_view(client, receipt):  # noqa: F811
    from brickwork.web import views
    with client.application.test_request_context():
        return views._add_receipt_view(receipt)


def test_a_set_receipt_links_to_the_check_and_the_storage(client, monkeypatch):  # noqa: F811
    from brickwork.web import views
    monkeypatch.setattr(views, 'bw_collection_editable', lambda: True)       # no signed-in session in a bare request context
    view = receipt_view(client, dict(kind='set', item_id=7, copies=[COPY, 'f' * 32]))
    assert view['check_url'] == path_of(client, 'web.bw_check_copy', copy_id=COPY)
    storage = urlsplit(view['storage_url'])
    assert storage.path == path_of(client, 'web.bw_collection_item', item_id=7)
    assert parse_qs(storage.query) == {'copy': [COPY], 'edit': ['storage']}


def test_a_part_receipt_has_no_next_links(client, monkeypatch):  # noqa: F811
    from brickwork.web import views
    monkeypatch.setattr(views, 'bw_collection_editable', lambda: True)
    view = receipt_view(client, dict(kind='part', item_id=7, stock=dict(id='s1')))
    assert not view.get('check_url') and not view.get('storage_url')


def test_a_read_only_receipt_has_no_next_links(client, monkeypatch):  # noqa: F811
    make_read_only(monkeypatch)
    view = receipt_view(client, dict(kind='set', item_id=7, copies=[COPY]))
    assert view['check_url'] is None and view['storage_url'] is None


def poll(client, monkeypatch, job_state, outcome):  # noqa: F811
    """The poll answer of job 1; the job row and its fetch outcome are stand-ins, the route and its view are real."""
    from brickwork.core import add
    from brickwork.web import views

    @contextmanager
    def database(read_only=False):
        db = sqlite3.connect(':memory:')
        db.row_factory = sqlite3.Row
        db.execute('CREATE TABLE job (id INTEGER PRIMARY KEY, state TEXT)')
        db.execute('CREATE TABLE job_step (job_id INTEGER, position INTEGER, name TEXT, state TEXT, count INTEGER, total INTEGER, error TEXT)')
        db.execute('INSERT INTO job VALUES (1, ?)', (job_state,))
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(views, '_add_database', database)
    monkeypatch.setattr(add, 'fetch_outcome', lambda db, job, receipt=None: dict(dict(wish_id=None), **outcome))
    response = client.get('/manage/add/jobs/1')
    assert response.status_code == 200
    data = response.get_json()
    assert set(data) >= {'events', 'fetch'}
    return data['fetch']


def test_a_waiting_fetch_has_no_links(client, monkeypatch):  # noqa: F811
    fetch = poll(client, monkeypatch, 'queued', dict(state='waiting', item_id=None, copy_ids=[], message='Waiting'))
    assert fetch['state'] == 'waiting' and not fetch.get('check_url') and not fetch.get('storage_url')


def test_an_added_fetch_links_to_the_check_and_the_storage(client, monkeypatch):  # noqa: F811
    fetch = poll(client, monkeypatch, 'done', dict(state='added', item_id=7, copy_ids=[COPY], message='Added'))
    assert fetch['state'] == 'added' and fetch['copy_ids'] == [COPY]
    assert fetch['check_url'] == path_of(client, 'web.bw_check_copy', copy_id=COPY)
    assert parse_qs(urlsplit(fetch['storage_url']).query) == {'copy': [COPY], 'edit': ['storage']}


@pytest.mark.parametrize('edit', ['storage', 'nope'])
def test_the_item_page_takes_the_edit_parameter(client, set_copy, edit):  # noqa: F811
    copy_id, item_id = set_copy
    soup = page(client, f'/collection/item/{item_id}?copy={copy_id}&edit={edit}')
    assert soup.select_one('[data-bw-open="bc-edit"]')
    if edit == 'storage':
        assert soup.select_one('#bc-edit [name="storage_id"]')


def test_the_scripts_carry_the_next_steps():
    static = ROOT / 'static/web/toni'
    collection = (static / 'bw-collection.js').read_text()
    assert re.search(r"""['"]edit['"]\)\s*[!=]==?\s*['"]storage['"]""", collection)
    assert 'replaceState(' in collection
    add = (static / 'bw-add.js').read_text()
    assert 'Check parts' in add and 'Put in storage' in add


# One part is marked missing, then the check is finished. The page gives up after 45 s and names the buttons on the screen.
FINISH = """
const nap=ms=>new Promise(r=>setTimeout(r,ms));
const deadline=Date.now()+45000;
// Nobody answers a browser dialog here: an open one would stop the page for good.
window.confirm=()=>true;window.alert=()=>{};
window.addEventListener('beforeunload',e=>e.stopImmediatePropagation(),true);
const root=document.querySelector('#bw-checker');
const text=e=>(e.textContent.trim()||e.getAttribute('aria-label')||'').replace(/\\s+/g,' ');
const buttons=()=>[...document.querySelectorAll('#bw-checker button,dialog[open] button')].filter(b=>b.offsetParent&&!b.disabled);
const link=name=>[...root.querySelectorAll('a[href]')].find(a=>a.offsetParent&&text(a)===name);
const answer=()=>buttons().find(b=>b.dataset.action==='answer');
let clicks=0;
const stuck=what=>{throw new Error(what+' after '+clicks+' clicks: '+buttons().map(b=>(b.dataset.action||'')+'='+text(b)).join(' | ').slice(0,500)+' ~ '+root.innerText.replace(/\\s+/g,' ').slice(0,300));};
const until=async(find,ms)=>{const end=Math.min(Date.now()+ms,deadline);let found=find();while(!found&&Date.now()<end){await nap(20);found=find();}return found;};
// A click counts as handled when the text on the screen is another one. The first nap always runs, so the page can send its saves.
const screen=()=>root.textContent+[...document.querySelectorAll('dialog[open]')].map(d=>d.textContent).join();
const press=async b=>{const before=screen();clicks++;b.click();await nap(20);await until(()=>screen()!==before,1500);};
await nap(1500);
const resume=[...root.querySelectorAll('button,a')].find(b=>b.offsetParent&&text(b).startsWith('Resume check'));
if(resume){resume.click();await nap(1000);}
if(!await until(answer,5000))stuck('the check does not open');
const less=buttons().find(b=>b.dataset.delta==='-1'&&b.dataset.action!=='set_damaged')
  ||buttons().find(b=>/^[\\u2212\\u2013-]( ?1)?$|minus|one less|fewer|decrease/i.test(text(b))||/minus|one less|fewer|decrease/i.test(b.getAttribute('aria-label')||''));
// "Done · 0 still missing" ends the check; it does not record a missing part.
const missing=less||buttons().find(b=>!/^finish/.test(b.dataset.action||'')&&/missing|\\bnone\\b|not found|not here/i.test(text(b))&&!/\\ball\\b|undo|order/i.test(text(b)));
if(!missing)stuck('no control for a missing part');
await press(missing);
if(less){const save=await until(answer,3000);if(!save)stuck('no answer button');await press(save);}
// Every line gets its answer first, then the spare parts question gets a no. Only then Done opens the summary, and Save there ends the check.
const ordered=()=>link('Order missing parts');
const spares=()=>buttons().find(b=>b.dataset.action==='spares_no');
const save=()=>buttons().find(b=>b.dataset.action==='finish')||buttons().find(b=>b.dataset.action!=='answer'&&/^save$/i.test(text(b)));
const done=()=>buttons().find(b=>b.dataset.action==='finish_view'||/^(finish|end check|complete check|done)\\b/i.test(text(b)));
let finishes=0;
while(!ordered()){
  if(Date.now()>deadline)stuck('the check is not finished in time');
  // Between two lines the answer button can be away for a moment, so Done waits until nothing else is left.
  const next=await until(()=>ordered()||spares()||answer()||save(),1500)||await until(done,2500);
  if(!next)stuck('the check does not finish');
  if(next.matches('a'))break;
  const ends=next===save();
  if(ends&&++finishes>4)stuck('Save does not end the check');
  await press(next);
  if(ends)await until(()=>ordered()||spares(),3000);
}
await nap(500);
const order=link('Order missing parts'),back=link('Back to the set');
if(!order||!back)stuck('no next-step links');
if(order.href!==new URL(root.dataset.orderUrl,location.href).href)throw new Error('order link: '+order.href);
if(back.href!==new URL(root.dataset.copyUrl,location.href).href)throw new Error('back link: '+back.href);
const own=e=>[...e.childNodes].filter(n=>n.nodeType===3).map(n=>n.textContent).join(' ');
if(![...root.querySelectorAll('*')].some(e=>e.offsetParent&&!e.closest('a,button,script,style')&&/missing/.test(own(e))))throw new Error('no gap line: '+root.innerText.slice(0,300));
for(const a of [order,back]){const h=a.getBoundingClientRect().height;if(h<44)throw new Error(text(a)+' is '+h+' px high');}
const D=document.documentElement;
if(D.scrollWidth>D.clientWidth)throw new Error('sideways scroll: '+D.scrollWidth+' vs '+D.clientWidth);
"""


def shortest_check(base):
    """The check page with the fewest lines, but not an empty one: a big set has hundreds of lines to answer, and a set without a parts
    list ("0 of 0 parts") has none. The lines in the page data repeat their keys, an empty check does not. When the pages do not show
    their lines this way, the first set is the one, as in the found-list test (#1724)."""
    choices = urlopen(base + '/workbench/check-parts', timeout=30).read().decode()
    paths = list(dict.fromkeys(re.findall(r'/workbench/check-parts/[0-9a-f-]{36}', choices)))
    assert paths, 'Check parts offers no set copy'
    repeats, end = {}, time.monotonic() + 10
    for path in paths:
        body = urlopen(base + path, timeout=20).read().decode()
        if 'data-order-url' in body:
            keys = Counter(re.findall(r'(?:"|&#34;|&quot;)(\w+)(?:"|&#34;|&quot;)\s*:', body))
            repeats[path] = max(keys.values(), default=0)
        if time.monotonic() > end:
            break
    assert repeats, 'no check page carries data-order-url'
    empty = min(repeats.values())
    filled = {path: count for path, count in repeats.items() if count > empty + 2}
    return base + (min(filled, key=filled.get) if filled else next(iter(repeats)))


def capture(chrome, jobs_file, seconds):
    """Run the capture script for at most `seconds`; returns (exit code, output). The output goes to a file, not a pipe: Chrome inherits
    a pipe from node, and reading it would wait for a Chrome that outlives a stopped node. A timeout ends the whole process group."""
    log = jobs_file.with_suffix('.log')
    with log.open('wb') as out:
        process = subprocess.Popen(['node', str(ROOT / 'scripts' / 'capture_screens.cjs'), chrome, str(jobs_file)],
                                   stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code = process.wait(timeout=seconds)
        except BaseException as exc:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=10)
            if not isinstance(exc, subprocess.TimeoutExpired):
                raise
            code = f'stopped after {seconds} s'
    return code, log.read_text(errors='replace')


@rendered.group
@pytest.mark.parametrize('width', [390, 1440])
def test_a_finished_check_offers_the_order_and_the_set(tmp_path, width):
    from tests.test_bw_checker_found_list_1724 import START
    chrome = rendered.chrome()
    with screen_gate.world('demo') as base:
        job = {'url': shortest_check(base), 'width': width, 'theme': 'light', 'wait': '#bw-checker'}
        jobs = {'jobs': [dict(job, out=str(tmp_path / 'start.png'), script=START), dict(job, out=str(tmp_path / 'finished.png'), script=FINISH)]}
        (tmp_path / 'jobs.json').write_text(json.dumps(jobs))
        code, output = capture(chrome, tmp_path / 'jobs.json', 90)
    assert code == 0, f'{code}: {output}'
    assert (tmp_path / 'finished.png').stat().st_size > 0
