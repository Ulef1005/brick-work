"""#1907: the set page when browser storage is full or blocked.

The Node harness of test_parting_out_screens_1824 runs the real scripts; here the storage the page sees is a parameter:
'full' refuses every write and still reads and removes, 'blocked' throws already when `sessionStorage` itself is read."""
import json
import subprocess

import pytest

from tests import rendered
from tests import test_parting_out_screens_1824 as screens
from tests.app4 import world, coll, pair, read, app4, client  # noqa: F401  (fixtures)

GIVEN = '{tree,steps,search,stored,path}'
CONTEXT = '{window,document,location,sessionStorage,URLSearchParams,FormData:FormData_,setTimeout}'
RUN = 'vm.runInNewContext('
STORAGE = r"""const context={window,document,location,URLSearchParams,FormData:FormData_,setTimeout};
const refuse=()=>{throw new Error('storage refused');};
if(mode==='blocked')Object.defineProperty(context,'sessionStorage',{configurable:true,enumerable:true,get:refuse});
else context.sessionStorage=mode==='full'?{...sessionStorage,setItem:refuse}:sessionStorage;
"""
assert all(screens.SCRIPT.count(part) == 1 for part in (GIVEN, CONTEXT, RUN))
SCRIPT = (screens.SCRIPT.replace(GIVEN, '{tree,steps,search,stored,path,mode}')
          .replace(CONTEXT, 'context').replace(RUN, STORAGE + RUN))

REFUSING = ['full', 'blocked']
SEARCH = '?copy=copy-1'
OLD = json.dumps(dict(message='Old message', event_id='event-1', screen='/collection/item/7?copy=copy-1'))
MESSAGE = "out.message=$('[data-bc-message]').textContent;"


def play(root, steps, mode, stored=None):
    """As `screens.play`, on the set page of copy-1, with storage in `mode`: 'works', 'full' or 'blocked'."""
    given = json.dumps({'tree': screens.tree(root), 'steps': steps, 'stored': stored or {}, 'search': SEARCH,
                        'path': '/collection/item/7', 'mode': mode})
    done = subprocess.run([rendered.need_node(), '-e', SCRIPT], input=given, capture_output=True, text=True, cwd=screens.ROOT)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


# ---------- the message of the set page ----------

@pytest.mark.parametrize('mode', REFUSING)
def test_a_newer_save_that_cannot_be_stored_leaves_no_older_message(client, mode):
    root = screens.screen(client)
    seen = play(root, screens.OPEN + "await press(go);" + MESSAGE, mode, {'bw-collection-receipt': OLD})
    assert seen['message'] == screens.DONOR and seen['went'] == ['reload']
    if mode == 'full':                                    # blocked storage cannot be changed, and cannot be read either
        assert 'bw-collection-receipt' not in seen['stored']
    after = play(root, MESSAGE, mode, seen['stored'])
    assert after['message'] == ''


@pytest.mark.parametrize('mode', ['works', 'full'])
def test_a_finished_undo_reloads_and_the_stored_message_stays_away(client, mode):
    root = screens.screen(client)
    seen = play(root, MESSAGE + "await press('[data-bc-undo]');", mode, {'bw-collection-receipt': OLD})
    assert seen['message'] == 'Old message'
    assert seen['sent'] == [['/collection/save/undo', {'event_id': 'event-1'}]] and seen['went'] == ['reload']
    assert 'bw-collection-receipt' not in seen['stored']
    assert play(root, MESSAGE, mode, seen['stored'])['message'] == ''


@pytest.mark.parametrize('mode', REFUSING)
def test_undo_of_a_save_that_could_not_be_stored_reloads_without_a_message(client, mode):
    root = screens.screen(client)
    seen = play(root, screens.OPEN + "await press(go);await press('[data-bc-undo]');", mode)
    assert seen['sent'] == [screens.part_out('keep'), screens.UNDO] and seen['went'] == ['reload', 'reload']
    assert play(root, MESSAGE, mode, seen['stored'])['message'] == ''


# ---------- the donor box ----------

STATE = ("out.message=$('[data-bc-donor-message]').textContent;out.undo=[$('[data-bc-donor-undo]').hidden,$('[data-bc-donor-undo]').disabled];"
         "out.off=Object.fromEntries($('#bc-donor').querySelectorAll('[data-lending]').map(l=>[l.dataset.lending,l.querySelectorAll('button').map(b=>b.disabled)]));"
         "out.rest=[$('[data-bc-donor-return-all]').disabled,$('[data-bc-donor-dissolve]').disabled];")
ANOTHER = {'bw-donor-receipt': json.dumps(dict(copy='copy-2', message='Before', event_id='event-1', refused=[]))}


def donor_root(client, monkeypatch):
    """The box with the six lendings. A page with lent parts has no Dissolve button: one is added to see what the script does with it."""
    root = screens.donor_screen(client, screens.donor_data(monkeypatch))
    button = screens.BeautifulSoup('<button type="button" data-bc-donor-dissolve>Dissolve copy</button>', 'html.parser').button
    root.select_one('#bc-donor').append(button)
    return root


def off(*ended):
    return {str(i): [i in ended] * 2 for i in range(1, 7)}


def refusal(lending_id):
    line = f'[data-lending="{lending_id}"] [data-bc-donor-refused]'
    return f"out.line=[$('{line}').textContent,$('{line}').hidden];"


@pytest.mark.parametrize('mode', REFUSING)
@pytest.mark.parametrize('button,text', [
    ('[data-bc-donor-return="1"]', '4 × Plate 1 × 6 is back in Copy 1.'),
    ('[data-bc-donor-not-back="1"]', '4 × Plate 1 × 6 is not coming back. It counts as missing in Copy 1.')], ids=['Return', 'Not coming back'])
def test_an_ended_line_is_said_on_the_same_page_with_undo(client, monkeypatch, mode, button, text):
    steps = f"answer=async()=>({{event_id:'event-9',ended:[1],refused:[]}});await press('{button}');" + STATE
    seen = play(donor_root(client, monkeypatch), steps, mode, ANOTHER)
    assert seen['went'] == [] and seen['message'] == text and seen['undo'] == [False, False]
    assert seen['off'] == off(1) and seen['rest'] == [False, False]
    if mode == 'full':
        assert 'bw-donor-receipt' not in seen['stored']
    undone = play(donor_root(client, monkeypatch), steps + "await press('[data-bc-donor-undo]');", mode)
    assert undone['sent'][-1] == screens.UNDO and undone['went'] == ['reload']


@pytest.mark.parametrize('mode', REFUSING)
def test_a_later_refusal_or_failure_keeps_the_ended_line_off(client, monkeypatch, mode):
    refused = json.dumps([dict(id=3, reason=screens.NO_STOCK)])
    seen = play(donor_root(client, monkeypatch),
                "answer=async()=>({event_id:'event-9',ended:[1],refused:[]});await press('[data-bc-donor-return=\"1\"]');"
                f"answer=async()=>({{event_id:null,ended:[],refused:{refused}}});await press('[data-bc-donor-return=\"3\"]');"
                + refusal(3) + STATE + "out.first=out.off;answer=async()=>{throw new Error('Refused');};await press('[data-bc-donor-return=\"2\"]');"
                "out.again=$('[data-lending=\"1\"] [data-bc-donor-not-back]').disabled;", mode)
    assert seen['line'] == [screens.NO_STOCK, False]
    assert seen['first'] == off(1) and seen['again'] is True and seen['went'] == []


@pytest.mark.parametrize('mode', REFUSING)
def test_return_all_of_every_line_turns_return_all_and_dissolve_off(client, monkeypatch, mode):
    ids = (1, 2, 3, 4, 5, 6)
    seen = play(donor_root(client, monkeypatch),
                "answer=async()=>({event_id:'event-9',ended:[1,2,3,4,5,6],refused:[],returned:" + screens.returned(*ids) + "});"
                "await press('[data-bc-donor-return-all]');" + STATE, mode)
    assert seen['went'] == [] and seen['undo'] == [False, False]
    assert seen['message'] == 'All 12 parts are back in Copy 1. 6 parts are missing in Highway Diner again, 4 in Harbour Crane.'
    assert seen['off'] == off(*ids) and seen['rest'] == [True, True]


@pytest.mark.parametrize('mode', REFUSING)
def test_return_all_with_a_refused_line_shows_its_reason_and_leaves_it_on(client, monkeypatch, mode):
    ids = (1, 2, 3, 4, 6)
    refused = json.dumps([dict(id=5, reason=screens.NO_STOCK)])
    seen = play(donor_root(client, monkeypatch),
                "answer=async()=>({event_id:'event-9',ended:[1,2,3,4,6],refused:" + refused + ",returned:" + screens.returned(*ids) + "});"
                "await press('[data-bc-donor-return-all]');" + refusal(5) + STATE, mode)
    assert seen['went'] == [] and seen['undo'] == [False, False]
    assert seen['message'] == '11 parts are back in Copy 1. 6 parts are missing in Highway Diner again, 4 in Harbour Crane.'
    assert seen['line'] == [screens.NO_STOCK, False]
    assert seen['off'] == off(*ids) and seen['rest'] == [False, False]
