"""#1788, #1794 on the real database and in a real browser: booklets through Add's Paste, the source switch, and the review after a reload."""
import json

from bs4 import BeautifulSoup
import pytest

from brickwork.web import views
from scripts import screen_gate
from tests import rendered
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401  (fixtures)
from tests.test_add_repeat_presses_1786 import answer, csrf, rows  # noqa: F401  (csrf is a fixture)
from tests.test_bw_workbench import listed_booklets
from tests.test_next_steps_1782 import capture

ADDRESS = '/manage/add?mode=paste&type=instructions&where=loose'


@pytest.fixture(autouse=True)
def no_worker(monkeypatch):
    monkeypatch.setattr(views, 'bw_start_worker', lambda *args, **kwargs: None)


def test_booklets_are_added_once_and_undone(world, coll, pair, client, csrf):  # noqa: F811
    listed_booklets(pair, '6081-1', '6080-1', '6080-2')
    coll.db.close()
    before = rows(client)
    review = answer(client.post('/manage/add/review', json=dict(type='instructions', where='loose', mode='paste', csrf_token=csrf,
                                                               text='6081, 2\n6081-1\n6080\n6081-1, 6080-1')))
    assert rows(client) == before                                       # the review writes nothing
    assert [(r['booklet'], r['quantity']) for r in review['items']] == [('6081-1', 2), ('6081-1', 1)]
    said = json.dumps(review['unresolved'])
    assert len(review['unresolved']) == 2 and '6080-1, 6080-2' in said and '6081-1, 6080-1' in said
    press = dict(token=review['token'], items=[dict(r, decision=r['decision'] or 'another') for r in review['items']], candidate=None, csrf_token=csrf)
    added = answer(client.post('/manage/add/confirm', json=press))
    assert answer(client.post('/manage/add/confirm', json=press)) == added      # pressed again after a lost reply

    def held():
        with client.application.app_context(), views._add_database(read_only=True) as db:
            items = db.execute("SELECT id,origin,born_provider,born_namespace,name FROM main.item WHERE born_key='6081-1' AND kind='instructions'").fetchall()
            links = db.execute("SELECT status,method,origin FROM main.item_link WHERE provider_key='6081-1' AND provider_kind='I'").fetchall()
            number = db.execute('SELECT coalesce(sum(quantity),0) FROM main.stock WHERE item_id=? AND archived_at IS NULL', (items[0]['id'],)).fetchone()[0]
            return [tuple(i)[1:] for i in items], [tuple(link) for link in links], number
    assert held() == ([('local', 'bricklink', 'I', 'Booklet 6081-1')], [('matched', 'bricklink_list', 'bricklink_list')], 3)
    answer(client.post('/manage/add/undo', json=dict(batch=added['batch'], csrf_token=csrf)))
    assert held()[2] == 0


def test_the_address_chooses_and_ignores_unknown_values(client, csrf):  # noqa: F811
    def chosen(query):
        page = BeautifulSoup(client.get('/manage/add' + query).data, 'html.parser')
        return [page.select_one(f'input[name={name}][checked]')['value'] for name in ('mode', 'type', 'where')]
    assert chosen('?mode=paste&type=instructions&where=loose') == ['paste', 'instructions', 'loose']
    assert chosen('?mode=x&type=y&where=z') == chosen('') == ['search', 'set', 'owned']


HELP = """
const nap=ms=>new Promise(r=>setTimeout(r,ms)),seen=e=>Boolean(e&&e.checkVisibility()),need=(ok,what)=>{if(!ok)throw new Error(what);};
const until=async(test,what)=>{for(let i=0;i<200;i++){if(test())return;await nap(50);}throw new Error('never: '+what);};
need(document.documentElement.scrollWidth<=innerWidth,'scrolls sideways');
"""
MATCHER = HELP + """
const row=document.querySelector('a.bp-match-booklets');row.scrollIntoView({block:'center'});
need(seen(row)&&row.getAttribute('href')===ADDRESS,'row '+row.getAttribute('href'));
need(row.previousElementSibling.matches('details.bp-match-how')&&row.getBoundingClientRect().height>=44,'place or height');
"""
HINT = HELP + """
const field=document.querySelector('[data-paste]'),hint=document.querySelector('[data-booklet-hint]');
need(seen(field)&&seen(hint)&&field.getAttribute('aria-describedby')===hint.id,'hint for instructions');
document.querySelector('input[name=type][value=set]').click();
need(!seen(hint)&&!field.hasAttribute('aria-describedby'),'hint for sets');
document.querySelector('input[name=type][value=instructions]').click();
"""
KEPT = HELP + """
document.querySelector('[data-paste]').value='99999-9';document.querySelector('[data-paste]').dispatchEvent(new Event('input',{bubbles:true}));
document.querySelector('[data-review]').click();
await until(()=>seen(document.querySelector('[data-review-panel]')),'review');
need(!seen(document.querySelector('[data-kept]')),'kept line on a new review');
const frame=document.createElement('iframe');frame.width=innerWidth;frame.height=900;frame.src=location.href;document.body.append(frame);
const inner=s=>frame.contentDocument?.querySelector(s);
await until(()=>seen(inner('[data-kept]')),'kept review after a reload');
need(inner('[data-kept-line]').textContent==='This review was kept. Nothing has been added yet.',inner('[data-kept-line]').textContent);
inner('[data-kept-discard]').click();
await until(()=>seen(inner('[data-intake]')),'start after Discard');
need(!sessionStorage.length||!sessionStorage.getItem('bw-add-review'),'still kept');
"""
SWITCH = HELP + """
const form=document.querySelector('[data-source-switch]'),box=form.querySelector('[name=enabled]'),word=form.querySelector('[data-source-word]'),was=box.checked;
need(!form.querySelector('button.bk-quiet'),'Save is still there');
box.click();await until(()=>word.textContent==='Saved','Saved');
const again=await (await fetch(location.href)).text(),row=new DOMParser().parseFromString(again,'text/html').querySelector('[data-source-switch] [name=enabled]');
need(row.hasAttribute('checked')===!was,'the server holds the old position');
box.click();await until(()=>word.textContent==='','the word goes');await until(()=>word.textContent==='Saved','Saved again');
const real=window.fetch;window.fetch=()=>Promise.reject(new TypeError('Failed to fetch'));box.click();
const fail=form.querySelector('[data-source-failure]');await until(()=>seen(fail),'failure line');
need(fail.querySelector('[data-source-error]').textContent==='No connection. It is not certain whether this was saved.',fail.textContent);
need(document.documentElement.scrollWidth<=innerWidth,'failure scrolls sideways');
window.fetch=real;form.scrollIntoView({block:'center'});
"""


@rendered.group
@pytest.mark.parametrize('width', [390, 1440])
def test_the_new_parts_in_the_browser(tmp_path, width):
    chrome = rendered.chrome()
    with screen_gate.world('demo') as base:
        jobs = [dict(url=base + path, width=width, theme='light', wait=wait, out=str(tmp_path / f'{name}.png'), script=f'const ADDRESS={json.dumps(ADDRESS)};' + script)
                for name, path, wait, script in (('matcher', '/workbench/matcher', '#bw-workbench', MATCHER), ('hint', ADDRESS, '#bw-add', HINT),
                                                 ('kept', ADDRESS, '#bw-add', KEPT), ('switch', '/manage/catalogues', '[data-source-switch]', SWITCH))]
        (tmp_path / 'jobs.json').write_text(json.dumps({'jobs': jobs}))
        code, output = capture(chrome, tmp_path / 'jobs.json', 120)
    assert code == 0, f'{code}: {output}'
