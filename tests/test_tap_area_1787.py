"""#1787: small controls take a tap in an invisible 44 px area, and Add's colour choice opens in the shared sheet."""
import json
import re
from urllib.parse import urljoin
from urllib.request import urlopen

from bs4 import BeautifulSoup
import pytest

from scripts import screen_gate
from tests import rendered
from tests.test_next_steps_1782 import capture

HELPERS = """
const nap=ms=>new Promise(r=>setTimeout(r,ms));
const check=(ok,what,seen)=>{if(!ok)throw new Error(what+': '+JSON.stringify(seen));};
"""

TAPS = HELPERS + """
const NAMED='button,.button,.btn,.bk-btn,summary,.bw-back,.order-back,.crumb a,.oo-crumb,.bc-section-actions a,.bw-sec-tools a,.bf-tabs a,.oo-tab,.order-tab,.psub a,.bc-search,.brand,.bc-external-links a,.st-name,.st-open,.bw-tk-quiet,.bw-find-ext,.bc-used-identity>a,.order-import-card>a,.bw-ledger-row>a,.bw-toolbar [data-filters]';
const OWN='.chk-link,.inv-tabs button,.run-link,[data-filters]:not(.bw-toolbar *),[class*=kit-disclosure],[class*=kit-disclosure]>summary,.bw-set,.bw-set>summary,[class*=hub-row],.bc-multi>summary,.bc-switch,.bc-page-step,.bc-options-menu button';
// In these strips the area ends at the control's lower edge: below it, it would give the strip a vertical scrollbar.
const STRIP='.psub a,.bc-status-chips button,.bc-quick-chips button,.bc-scope-chips button,.bc-inventory-tabs button,.bp-tabwrap button';
await nap(300);
// A switch that clips would cut the areas of its parts away, and the points below would be skipped as clipped.
for(const e of document.querySelectorAll('.bc-flat-switch,.bc-view-switch,.theme-segments,.bw-add-continuous'))check(getComputedStyle(e).overflow==='visible','the switch clips its tap areas',e.className);
const page=document.scrollingElement;
check(page.scrollWidth<=page.clientWidth,'the page is wider than the screen',[page.scrollWidth,page.clientWidth]);
const box=e=>e.getClientRects()[0];
const seen=e=>box(e)&&box(e).width>2&&box(e).height>2&&e.checkVisibility({visibilityProperty:true})&&getComputedStyle(e).pointerEvents!=='none';
const find=what=>[...document.querySelectorAll('main,.psub')].flatMap(p=>[...p.querySelectorAll(what)]).filter(seen);
const controls=find(NAMED).filter(e=>!e.matches(OWN)),neighbours=find(NAMED+',a,input,select,textarea,label');
check(controls.length,'no control on the page',location.pathname);
const name=e=>e&&e.outerHTML.slice(0,120);
const strip=document.querySelector('.psub'),off=document.createElement('style'),tall=strip.scrollHeight;
off.textContent='.psub a::after{display:none!important}';document.head.append(off);
const plain=strip.scrollHeight;off.remove();
check(tall===plain,'the areas make the strip scroll up and down',[tall,plain]);
const away=(e,x,y)=>{const r=box(e);return Math.hypot(Math.max(r.left-x,0,x-r.right),Math.max(r.top-y,0,y-r.bottom));};
const inView=(x,y)=>x>=0&&y>=0&&x<window.innerWidth&&y<window.innerHeight;
// What clips its content (a strip that scrolls, a label cut short) clips the area too.
const clipped=(e,x,y)=>{for(let p=e;p&&p!==document.body;p=p.parentElement){const r=p.getBoundingClientRect();if(getComputedStyle(p).overflow!=='visible'&&(x<r.left||x>r.right||y<r.top||y>r.bottom))return true;}return false;};
// A bar that floats over the page (the tab bar, a sticky bar) takes the taps on what scrolls under it.
const covered=(e,x,y)=>{for(let p=document.elementFromPoint(x,y);p&&!p.contains(e);p=p.parentElement)if(['fixed','sticky'].includes(getComputedStyle(p).position))return true;return false;};
const beside=e=>e&&e.matches('button,a,summary');
for(const control of controls){
  control.scrollIntoView({block:'center',inline:'center',behavior:'instant'});
  const r=box(control),x=r.left+r.width/2,y=r.top+r.height/2,hits=(px,py)=>control.contains(document.elementFromPoint(px,py));
  const skip=(px,py)=>!inView(px,py)||clipped(control,px,py)||covered(control,px,py);
  for(const [px,py] of [[x,y],[x,r.top+2],[x,r.bottom-2],[r.left+2,y],[r.right-2,y]])
    if(!skip(px,py))check(hits(px,py),'the drawn part belongs to another element',[name(control),name(document.elementFromPoint(px,py))]);
  // Halfway into the area on each side; towards a control right beside it the area is cut to half the gap, so there 3 px at most.
  const up=(44-r.height)/4,side=(44-r.width)/4,points=[];
  if(up>.5){points.push(['above',x,r.top-up]);if(!control.matches(STRIP))points.push(['below',x,r.bottom+up]);}
  if(side>.5)points.push(['left',r.left-(beside(control.previousElementSibling)?Math.min(side,3):side),y],['right',r.right+(beside(control.nextElementSibling)?Math.min(side,3):side),y]);
  for(const [where,px,py] of points){
    if(skip(px,py)||hits(px,py))continue;
    const closer=neighbours.some(other=>other!==control&&!other.contains(control)&&!control.contains(other)&&away(other,px,py)<=away(control,px,py)+.5);
    check(closer,'the tap area is missing',[where,[r.width,r.height],name(control),name(document.elementFromPoint(px,py))]);
  }
}
"""

# The review answer is a stand-in with one part, so the sheet does not depend on the demo catalogue.
SHEET = HELPERS + """
const root=document.querySelector('#bw-add'),dialog=root.querySelector('[data-colour-dialog]'),paste=root.querySelector('[data-paste]');
check(dialog,'no colour dialog on the page',null);
const row={item_id:1,kind:'part',number:'3001',label:'3001',name:'Synthetic brick',type_name:'Part',color_id:null,quantity:1,where:'owned',condition:'used',decision:''};
const real=window.fetch;
window.fetch=(url,options)=>String(url).endsWith('/review')?Promise.resolve(new Response(JSON.stringify({token:'t',items:[row],unresolved:[]}))):real(url,options);
await nap(300);
root.querySelector('input[name=mode][value=paste]').click();
paste.value='3001';paste.dispatchEvent(new Event('input',{bubbles:true}));
root.querySelector('[data-review]').click();
const find=()=>root.querySelector('[data-review-rows] button.bw-add-colour');
for(let i=0;i<100&&!find();i++)await nap(50);
const opener=find();
check(opener,'no colour button',root.querySelector('[data-message]').textContent);
const open=async()=>{opener.focus();opener.click();await nap(50);dialog.getAnimations().forEach(a=>a.finish());check(dialog.open,'the sheet does not open',null);};
const closed=async how=>{await nap(100);check(!dialog.open,how+' does not close the sheet',null);check(document.activeElement===opener,how+' does not return the focus',document.activeElement.outerHTML.slice(0,120));};
await open();
const r=dialog.getBoundingClientRect(),handle=getComputedStyle(dialog,'::before'),width=document.documentElement.clientWidth;
const seen={left:r.left,right:r.right,top:r.top,bottom:r.bottom,width,height:window.innerHeight,handle:[handle.display,handle.width,handle.height]};
if(phone){
  check(Math.abs(r.bottom-window.innerHeight)<=1&&r.left<=1&&Math.abs(r.right-width)<=1,'the sheet is not at the bottom',seen);
  check(handle.display!=='none'&&handle.width==='40px'&&handle.height==='4px','no handle',seen);
}else{
  check(Math.abs(r.right-width)<=1&&r.top<=1&&Math.abs(r.bottom-window.innerHeight)<=1&&r.left>1,'the sheet is not docked right',seen);
  check(handle.display==='none','a handle on a wide page',seen);
}
// #1888: a row that shrinks below its content lets the field cover the words under it, with the full list and with a short one.
const over=()=>{const rows=[...dialog.querySelector('.stack').children].filter(e=>e.getClientRects().length);
  return rows.slice(1,-1).map((e,i)=>[e.textContent.trim().slice(0,30),Math.max(e.getBoundingClientRect().bottom,...[...e.querySelectorAll('*')].filter(x=>!x.closest('option')&&x.getClientRects().length).map(x=>x.getBoundingClientRect().bottom))-rows[i+2].getBoundingClientRect().top]).filter(([,by])=>by>0.5);};
const search=dialog.querySelector('[data-colour-search]'),swatches=()=>[...dialog.querySelectorAll('.bw-add-palette button')].filter(e=>e.getClientRects().length).length,full=swatches();
check(full>30,'the list is not longer than the sheet',full);
check(!over().length,'a row of the sheet covers the next one',over());
search.value='red';search.dispatchEvent(new Event('input',{bubbles:true}));await nap(100);
check(swatches()&&swatches()<full,'the search does not shorten the list',[swatches(),full]);
check(!over().length,'a row of the sheet covers the next one with a short list',over());
search.value='';search.dispatchEvent(new Event('input',{bubbles:true}));await nap(100);
root.querySelector('[data-colour-close]').click();await closed('Close');
await open();
// A script cannot press the real Escape key: requestClose() takes the same way (cancel, then close).
if(dialog.requestClose)dialog.requestClose();else if(dialog.dispatchEvent(new Event('cancel',{cancelable:true})))dialog.close();
await closed('Escape');
"""


def run(chrome, folder, url, width, wait, script, theme='light'):
    job = {'url': url, 'width': width, 'theme': theme, 'wait': wait, 'out': str(folder / 'page.png'), 'script': script}
    (folder / 'jobs.json').write_text(json.dumps({'jobs': [job]}))
    code, output = capture(chrome, folder / 'jobs.json', 90)
    assert code == 0, f'{code}: {output}'


def page_url(base, title):
    """The page's address, read from the navigation: each group's first page lists the pages of its group."""
    def links(url, where):
        with urlopen(url, timeout=30) as response:
            soup = BeautifulSoup(response.read(), 'html.parser')
        return [(a.get_text(strip=True).casefold(), urljoin(url, a['href'])) for a in soup.select(where)]

    for _, group in links(base + '/manage/add', 'nav.tabs a[href]'):
        for text, url in links(group, 'nav.sub a[href]'):
            if text == title.casefold():
                return url
    return None


@rendered.group
@pytest.mark.parametrize('title', ['Add', 'Complete sets', 'Orders', 'Part Runner', '/collection/P', '/manage/appearance', '/workbench/storage', '/workbench/orders/import'])
def test_a_tap_beside_a_small_control_hits_it_and_never_its_neighbour(tmp_path, title):
    chrome = rendered.chrome()
    with screen_gate.world('demo') as base:
        url = base + title if title.startswith('/') else base + '/manage/add' if title == 'Add' else page_url(base, title)
        if url is None:
            pytest.fail(f'the navigation of the demo world has no page called "{title}"')
        run(chrome, tmp_path, url, 390, 'main', TAPS)


@rendered.group
@pytest.mark.parametrize('width', [390, 1280])
def test_the_colour_choice_is_a_sheet_that_returns_the_focus(tmp_path, width):
    chrome = rendered.chrome()
    with screen_gate.world('demo') as base:
        run(chrome, tmp_path, base + '/manage/add', width, '#bw-add', f'const phone={json.dumps(width < 1024)};\n' + SHEET)


# (world, address): the controls pressed there, each with the kind of its pressed look.
PRESSED = {
    ('demo', '/manage/add'): {'.bw-add-continuous label:has(:checked)>span': 'segment', '.bw-add-continuous label:not(:has(:checked))>span': 'control',
                               'main button:disabled': 'off'},
    ('demo', '/manage/appearance'): {'.theme-segments>button[aria-pressed=true]': 'segment', '.theme-segments>button[aria-pressed=false]': 'control'},
    ('demo', '/collection/P'): {'.bc-flat-switch>button[aria-pressed=true]': 'segment', '.bc-view-switch>button[aria-pressed=false]': 'control'},
    ('demo', '/planning/complete-sets'): {'main a.bw-primary': 'main', '.bf-tabs a': 'control', '#bw-planning .bw-secondary': 'control', '.psub a': 'control',
                                         '.tabbar a:not([aria-current])': 'control', '.add-icon': 'control'},
    ('demo', '/workbench/check-parts'): {'a.check-copy:has(.check-pill)': 'control'},
    ('demo', '/manage/tokens'): {'a.bw-tk-primary': 'main'},
    ('demo', '/manage/tools'): {'.tabs .tab:not(.on)': 'control', 'nav.sub a:not(.on)': 'control', 'a.bw-hub-card': 'control', 'a.bw-hub-row:not(.bw-hub-card)': 'control'},
    ('demo', '/manage/settings'): {'.bw-set-groups a.bw-hub-row': 'control'},
    ('demo', '/workbench/orders/import'): {'.order-import-card>a': 'control'},
    ('showcase', '/workbench/storage'): {'a.st-name': 'control'},
    ('showcase', '/workbench/orders/2'): {'.order-tab': 'control', '.order-back': 'control'},
}
WIDE = {('demo', '/manage/tools')}      # pressed at 1440 px, where the navigation stands at the top
ROWS = ('a.check-copy:has(.check-pill)', '.order-back', '.psub a', 'a.bw-hub-card', '.bw-set-groups a.bw-hub-row')      # controls with text in another colour inside
LOOK = {'main': ('--tw-text', '--tw-bg'), 'control': ('--tw-divider', '--tw-text'), 'segment': ('--tw-text-2', '--tw-bg')}
TOKENS = """
const probe=document.createElement('i');document.body.append(probe);
const token=name=>{probe.style.color='var('+name+')';return getComputedStyle(probe).color;};
return {pressed:window.__bwPressed,tokens:Object.fromEntries(['--tw-text','--tw-bg','--tw-divider','--tw-text-2'].map(n=>[n,token(n)]))};
"""


def contrast(one, other):
    def light(colour):
        parts = [int(x) / 255 for x in re.findall(r'\d+', colour)[:3]]
        return sum(w * (x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4) for w, x in zip((.2126, .7152, .0722), parts))
    low, high = sorted((light(one), light(other)))
    return (high + .05) / (low + .05)


@rendered.group
@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_a_pressed_control_changes_its_look_in_the_next_frame(tmp_path, theme):
    chrome, reports = rendered.chrome(), {}
    for world in sorted({world for world, _ in PRESSED}):
        with screen_gate.world(world) as base:
            jobs = []
            for path in [path for name, path in PRESSED if name == world]:
                target = tmp_path / f'{world}-{len(jobs)}.json'
                reports[world, path] = target
                jobs.append({'url': base + path, 'width': 1440 if (world, path) in WIDE else 390, 'theme': theme, 'wait': 'main', 'out': str(target.with_suffix('.png')), 'screenshot': False,
                             'press': list(PRESSED[world, path]), 'report': TOKENS, 'report_out': str(target)})
            (tmp_path / 'jobs.json').write_text(json.dumps({'jobs': jobs}))
            code, output = capture(chrome, tmp_path / 'jobs.json', 120)
        assert code == 0, f'{code}: {output}'
    for page, target in reports.items():
        report = json.loads(target.read_text())
        assert len(report['pressed']) == len(PRESSED[page])
        for seen in report['pressed']:
            if PRESSED[page][seen['selector']] == 'off':
                assert seen['pressed'] == seen['before'], (page, seen)      # a disabled control does not answer
                continue
            ground, text = (report['tokens'][name] for name in LOOK[PRESSED[page][seen['selector']]])
            look = seen['pressed']
            assert (look['background'], look['color']) == (ground, text), (page, seen)
            assert (look['background'], look['color']) != (seen['before']['background'], seen['before']['color']), (page, seen)
            # A tag or a status pill keeps its colours; every other text takes the control's colour.
            if seen['selector'] in ROWS:
                turned = [after for before, after in zip(seen['before']['inner'], look['inner']) if before['color'] != after['color']]
                assert turned and all(after['color'] == text for after in turned), (page, seen)
            for before, after in zip(seen['before']['inner'], look['inner']):
                own_ground = before['name'].startswith(('check-pill', 'bw-hub-eyebrow'))
                assert not own_ground or before == after, (page, seen)
            assert contrast(ground, text) >= 4.5, (page, seen)
            if seen['selector'] == 'a.check-copy:has(.check-pill)':
                assert any(row['name'].startswith('check-pill') for row in look['inner']), (page, seen)


SIDE_EFFECTS = HELPERS + """
// #1888: a tap area is invisible. A control that draws with its own ::after gets the mark moved to the area's edge, and a picture that blends with
// the tile behind its control is cut off from it by the control's stacking context.
for(let i=0;i<100&&!SEEN.every(what=>document.querySelector(what));i++)await nap(50);
const controls=[...document.querySelectorAll('button,.button,.btn,.bk-btn,summary,a')].filter(e=>e.getClientRects().length);
const px=v=>parseFloat(v)||0;
const drawn=controls.filter(e=>{const s=getComputedStyle(e,'::after');
  return s.content!=='none'&&s.position==='absolute'&&s.zIndex==='-1'&&(!['none','normal','""'].includes(s.content)||s.backgroundColor!=='rgba(0, 0, 0, 0)'||s.maskImage!=='none'||px(s.borderTopWidth)+px(s.borderRightWidth)+px(s.borderBottomWidth)+px(s.borderLeftWidth)>0);});
check(!drawn.length,'a tap area carries a mark of its control',drawn.map(e=>e.className||e.outerHTML.slice(0,80)));
const cut=[...document.querySelectorAll('img')].filter(e=>getComputedStyle(e).mixBlendMode!=='normal'&&[...controls].some(c=>c.contains(e)&&getComputedStyle(c).isolation==='isolate'));
check(!cut.length,'a control cuts a picture off from the tile it blends with',cut.length);
// The area of a control with a small picture still takes the tap beside the picture.
for(const c of controls.filter(e=>e.matches('button,a:not(.brand)')&&e.querySelector('img')&&e.getBoundingClientRect().height<43).slice(0,5)){
  c.scrollIntoView({block:'center'});const r=c.getBoundingClientRect(),x=r.left+r.width/2;
  for(const y of [r.top-3,r.bottom+2])check(c.contains(document.elementFromPoint(x,y)),'a tap beside a small picture misses its button',[y-r.top,document.elementFromPoint(x,y)?.className]);
}
const bar=document.querySelector('.bm-t[aria-checked=true]');
if(bar){const s=getComputedStyle(bar,'::before');check(s.content!=='none'&&s.height==='5px'&&s.bottom==='0px'&&s.backgroundColor!=='rgba(0, 0, 0, 0)','the bar of the chosen picture stands under it',[s.content,s.height,s.bottom]);}
for(const what of SEEN)check([...document.querySelectorAll(what)].some(e=>e.getClientRects().length),'the page does not show',what);
"""


def pull_list(base):
    from scripts import site_shots
    return site_shots.first_pull(site_shots.R_LOT_PAGE, '?show=all')(base)


@rendered.group
@pytest.mark.parametrize('world,path,seen', [
    ('real', pull_list, ['.bp-cb.on']),
    ('real-demo', '/collection/item/set/6085-1', ['.bc-picture button img', '.bm-t[aria-checked=true]']),
    ('showcase', '/collection/sets', ['.tile img']),
    ('edge-value', '/collection/item/set/99104-1?copy=02a8e1f2-1a00-591a-93b8-9647f7f03d14', ['.bc-picture button img']),
], ids=['pull list', 'set page with a 3D model', 'sets', 'small part pictures'])
@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_a_tap_area_leaves_the_look_of_its_control_alone(tmp_path, world, path, seen, theme):
    chrome = rendered.chrome()
    with screen_gate.world(world) as base:
        run(chrome, tmp_path, base + (path if isinstance(path, str) else path(base)), 390, 'main', SIDE_EFFECTS.replace('SEEN', json.dumps(seen)), theme)
