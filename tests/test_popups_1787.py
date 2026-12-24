"""#1787: the pop-ups that had not taken over the shared sheet, opened from their own buttons, and the words in them."""
import json
from pathlib import Path

from bs4 import BeautifulSoup
import pytest

from scripts import screen_gate
from tests import rendered
from tests.app4 import app4, client, coll, pair  # noqa: F401  (fixtures)
from tests.test_next_steps_1782 import capture
from tests.test_tap_area_1787 import HELPERS, LOOK, TOKENS, run

COPY = '56325b99-16bc-549b-bb98-f7be2ab38829'   # the demo world's copy of 7286-1
SET = f'/collection/item/set/7286-1?copy={COPY}'

OPEN = HELPERS + """
const seen=e=>e.getClientRects().length&&e.checkVisibility({visibilityProperty:true});
const press=async what=>{const b=[...document.querySelectorAll(what)].find(seen);check(b,'no button to press',what);b.click();await nap(400);document.getAnimations().forEach(a=>{try{a.finish();}catch{}});};
const head=(dialog,close)=>{const h=dialog.querySelector('h2').getBoundingClientRect(),c=close.getBoundingClientRect(),d=dialog.getBoundingClientRect();
  check(c.top<h.bottom&&h.top<c.bottom&&c.left>=h.right-1&&d.right-c.right<=26,'Close is not at the right end of the heading row',[h.toJSON(),c.toJSON(),d.toJSON()]);};
await nap(300);
"""

PICTURES = OPEN + """
const dialog=document.querySelector('[data-picture-dialog]');
await press('[data-picture-open]');
check(dialog.open,'the sheet does not open',null);
const r=dialog.getBoundingClientRect(),handle=getComputedStyle(dialog,'::before').display,corner=getComputedStyle(dialog).borderTopLeftRadius,width=document.documentElement.clientWidth;
check(phone?Math.abs(r.bottom-innerHeight)<=1&&r.left<=1&&handle!=='none':Math.abs(r.right-width)<=1&&r.top<=1&&r.left>1&&handle==='none','not the shared sheet',[r.toJSON(),handle]);
check(corner!=='16px','the old corners',corner);
const [close,cancel]=dialog.querySelectorAll('[data-picture-close]'),main=dialog.querySelector('[data-picture-submit]');
head(dialog,close);
check(!main.disabled,'the main button is off although pictures are missing',dialog.querySelector('[data-picture-count]').textContent);
const sent=new FormData(dialog.querySelector('form'));
check(sent.get('csrf_token')&&sent.get('action')==='pictures'&&sent.get('scope')==='missing'&&sent.getAll('types').length&&Number(sent.get('expected_count'))>0,'a field is missing',[...sent.keys()]);
const probe=document.createElement('i');probe.style.color='var(--tw-accent)';dialog.append(probe);
check(getComputedStyle(main).backgroundColor===getComputedStyle(probe).color,'the main button is not violet',getComputedStyle(main).backgroundColor);
check(getComputedStyle(cancel).backgroundColor==='rgba(0, 0, 0, 0)','Cancel is not outlined',getComputedStyle(cancel).backgroundColor);
const body=dialog.querySelector('.stack');check(body.scrollWidth<=body.clientWidth,'the sheet moves sideways',[body.scrollWidth,body.clientWidth]);
for(const button of [close,cancel]){if(!dialog.open)await press('[data-picture-open]');button.click();await nap(100);
  check(!dialog.open&&document.activeElement.matches('[data-picture-open]'),'it does not close and return the focus',button.textContent);}
"""

EDIT = OPEN + """
await press('[data-bw-open=bc-edit]');
const edit=document.getElementById('bc-edit');check(edit.open,'the edit sheet does not open',null);
for(const part of [edit,...edit.querySelectorAll('*')])if(getComputedStyle(part).overflowX!=='visible'&&!part.matches('input,select,textarea,.bc-visually-hidden'))
  check(part.scrollWidth<=part.clientWidth+1||getComputedStyle(part).overflowX==='hidden','it moves sideways',[part.className,part.scrollWidth,part.clientWidth]);
const file=document.getElementById('bc-photo-file').getBoundingClientRect();check(file.width<=1&&file.height<=1,'the hidden field takes up space',file.toJSON());
await press('#bc-edit [data-bw-open=bc-delete]');
const gone=document.getElementById('bc-delete');check(gone.open,'the delete pop-up does not open',null);
const text=gone.querySelector('p').getBoundingClientRect(),button=gone.querySelector('button').getBoundingClientRect();
check(button.top-text.bottom>=15.5,'the text sits on the button',[text.bottom,button.top]);
"""

# The demo world has no item with several entries of loose stock, so the pop-up of the set page stands in: the same dialog and rules.
ROW = OPEN + """
const dialog=document.getElementById('bc-copies');dialog.showModal();await nap(400);check(dialog.open,'the pop-up does not open',null);
head(dialog,dialog.querySelector('[data-bw-close]'));
"""


@rendered.group
@pytest.mark.parametrize('width', [390, 1440])
def test_refresh_pictures_is_the_shared_sheet(tmp_path, width):
    with screen_gate.world('demo') as base:
        run(rendered.chrome(), tmp_path, base + '/manage/tools', width, '[data-picture-open]', f'const phone={json.dumps(width < 1024)};\n' + PICTURES)


@rendered.group
@pytest.mark.parametrize('width', [390, 1440])
def test_the_edit_sheet_stays_in_place_and_delete_has_room(tmp_path, width):
    with screen_gate.world('demo') as base:
        run(rendered.chrome(), tmp_path, base + SET, width, '#bc-edit', EDIT)


@rendered.group
@pytest.mark.parametrize('width', [390, 1440])
def test_close_stands_in_the_heading_row_of_the_entries(tmp_path, width):
    with screen_gate.world('demo') as base:
        run(rendered.chrome(), tmp_path, base + SET, width, '#bc-copies', ROW)


@rendered.group
@pytest.mark.parametrize('width', [390, 1440])
def test_upload_in_a_row_of_find_instructions_is_outlined(tmp_path, width):
    chrome = rendered.chrome()
    with screen_gate.world('demo') as base:
        run(chrome, tmp_path, base + '/manage/instructions/find', width, '.bw-find', HELPERS + """
const buttons=[...document.querySelectorAll('.bw-find-upload')].filter(b=>b.getClientRects().length);
check(buttons.length,'no Upload a PDF on the page');
for(const b of buttons){const look=getComputedStyle(b),beside=getComputedStyle(b.parentElement.querySelector('.bw-find-ext'));
 check(look.backgroundColor==='rgba(0, 0, 0, 0)'&&look.boxShadow!=='none'&&look.boxShadow===beside.boxShadow&&look.color===beside.color,'it is not outlined',look.backgroundColor+' '+look.boxShadow);}
""")


@rendered.group
@pytest.mark.parametrize('world,path,opened,link', [('demo', '/manage/add', "document.querySelector('.jump-trigger').click()", '.jump-whatis'),
                                                    ('showcase', '/workbench/storage', "document.getElementById('st-labels').showModal()", '#st-labels .st-link')])
def test_the_links_in_pop_ups_show_that_they_are_pressed(tmp_path, world, path, opened, link):
    chrome, report = rendered.chrome(), tmp_path / 'report.json'
    with screen_gate.world(world) as base:
        job = {'url': base + path, 'width': 390, 'theme': 'light', 'wait': link, 'out': str(tmp_path / 'page.png'), 'screenshot': False,
               'script': opened + ';await new Promise(r=>setTimeout(r,500));', 'press': [link], 'report': TOKENS, 'report_out': str(report)}
        (tmp_path / 'jobs.json').write_text(json.dumps({'jobs': [job]}))
        code, output = capture(chrome, tmp_path / 'jobs.json', 90)
    assert code == 0, f'{code}: {output}'
    seen = json.loads(report.read_text())
    look, (ground, text) = seen['pressed'][0]['pressed'], (seen['tokens'][name] for name in LOOK['control'])
    assert (look['background'], look['color']) == (ground, text) != (seen['pressed'][0]['before']['background'], seen['pressed'][0]['before']['color'])


def test_several_entries_of_a_part_are_loose_stock_and_a_set_has_copies(coll, client):  # noqa: F811
    red, part = coll.colour('4'), coll.local('part', 'BrickLink-only part', born_key='x999')
    for condition in ('used', 'new'):
        coll.add_stock('part', part, colour=red, quantity=1, condition=condition)
    page = BeautifulSoup(client.get(f'/collection/item/{part}?colour={red}').data, 'html.parser')
    assert page.select_one('.bc-copy-details').get_text() == 'Choose loose stock'
    assert page.select_one('#bc-copies h2').get_text() == 'Loose stock' and len(page.select('#bc-copies [data-bc-row]')) == 2
    assert 'Loose stock · original lines' in [h.get_text() for h in page.select('#bc-edit h3')]
    copy = coll.add_copy('1000-1')
    page = BeautifulSoup(client.get(f'/collection/item/{coll.item("sets", "1000-1")}?copy={copy}').data, 'html.parser')
    assert page.select_one('#bc-copies h2').get_text() == 'Copies'
    assert 'Copies · original lines' in [h.get_text() for h in page.select('#bc-edit h3')]
    assert page.select_one('#bc-delete p').get_text().endswith('Undo restores it.')


@rendered.group
@pytest.mark.parametrize('world, page', [('demo', '/workbench/storage'), ('real', '/workbench/orders'), ('real', '/workbench/orders/2?view=history')])
def test_a_sort_button_with_only_an_icon_shows_no_text_on_a_phone(tmp_path, world, page):
    """#1888: on a touch screen every select has 16 px text (bw-touch-fields.css), so a text hidden by its size alone shows again over the icon."""
    with screen_gate.world(world) as base:
        run(rendered.chrome(), tmp_path, base + page, 390, '#bw-ledger', HELPERS + """
document.head.insertAdjacentHTML('beforeend','<style>select{font-size:16px!important}</style>');document.querySelectorAll('details').forEach(d=>{d.open=true;});await nap(300);
const narrow=e=>e.getClientRects().length&&e.getBoundingClientRect().width<=48,clear=e=>{for(let n=e;n;n=n.parentElement)if(getComputedStyle(n).opacity==='0')return true;const c=getComputedStyle(e).color.match(/[\\d.]+/g);return c.length===4&&Number(c[3])===0;};
const sorts=[...document.querySelectorAll('#bw-ledger select')].filter(narrow),buttons=[...document.querySelectorAll('#bw-ledger .order-select>button')].filter(narrow);
check(sorts.length+buttons.length,'no icon-only sort button on the page',null);
for(const e of sorts){check(clear(e),'the text of the select shows over the icon',[e.getBoundingClientRect().width,getComputedStyle(e).color]);check(e.labels.length||e.getAttribute('aria-label'),'no name',e.outerHTML.slice(0,80));}
for(const e of sorts)for(const o of e.options)check(getComputedStyle(o).color!=='rgba(0, 0, 0, 0)','the choices cannot be read',o.textContent);
for(const e of buttons)check(getComputedStyle(e).fontSize==='0px'&&e.getAttribute('aria-label'),'the text of the button shows over the icon',e.textContent);
""")


def test_instance_means_the_installation_only():
    """design/BRAND.md: a set you own is a copy, everything else is loose stock."""
    for name in ('web/bw_collection.html', 'web/bw_collection_detail.html', 'brickwork/collection_modules.html'):
        text = Path('templates/web/toni', name).read_text()
        for old in ('Instances', 'Choose instance', 'these instances', 'restores this instance', "'instances'", 'consolidated instances'):
            assert old not in text, (name, old)
