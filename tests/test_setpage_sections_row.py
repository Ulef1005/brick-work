import json
import subprocess

from brickwork.web import model_views
from scripts import screen_gate
from tests import rendered
from tests.test_setdetail_frame import _world_with_models


@rendered.group
def test_sections_row_follows_the_model_in_the_picture_picker(monkeypatch):
    """Runs at 390 px, the non-split page, where Sections sits in .bm-hero-right and only the CSS rule hides it on a photo (#1581 review round 2)."""
    node = rendered.need_node()
    chrome = rendered.chrome()
    with _world_with_models(monkeypatch, '7213-1', photo=True) as base:
        monkeypatch.setattr(
            model_views.models3d,
            'sections',
            lambda *_args, **_kwargs: {
                'model_id': 'm1',
                'copy_id': None,
                'sections': [
                    {
                        'id': 's1',
                        'name': 'Section 1',
                        'state': 'complete',
                        'parts': 10,
                        'missing': 0,
                    }
                ],
                'section_of': {},
            },
        )
        run = subprocess.run(
            [node, 'tests/toni_bw_hero_photo.cjs', chrome, base + '/collection/item/set/7213-1', '390'],
            cwd=screen_gate.ROOT,
            capture_output=True,
            text=True,
            timeout=240,
        )
    assert run.returncode == 0, run.stderr or run.stdout
    data = json.loads(run.stdout)
    assert data['sections_after_photo'] is False
    assert data['sections_after_3d'] is True
    if data['sections_after_picture'] is not None:
        assert data['sections_after_picture'] is False


@rendered.group
def test_sections_row_hides_on_a_photo_without_a_local_model(monkeypatch):
    """At 390 px, a ready model with full_url and sections but no local url renders Sections in the picture group and hides it on a photo (#1581 review round 2)."""
    node = rendered.need_node()
    chrome = rendered.chrome()
    script = r"""
const assert=require('node:assert/strict');
const {launch}=require('./scripts/chrome_launch.cjs');
const [chrome,url,width='390']=process.argv.slice(1);
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
let child=null,socket=null;
(async()=>{
 const browser=await launch(chrome);child=browser.child;
 let target;
 for(let i=0;i<100&&!target;i++){target=(await (await fetch('http://127.0.0.1:'+browser.port+'/json/list')).json()).find(t=>t.type==='page');if(!target)await delay(50);}
 assert.ok(target,'no page target');
 socket=new WebSocket(target.webSocketDebuggerUrl);
 await new Promise(resolve=>socket.addEventListener('open',resolve));
 let id=0;const pending=new Map();
 socket.addEventListener('message',event=>{const data=JSON.parse(event.data);if(pending.has(data.id)){const {resolve,reject}=pending.get(data.id);pending.delete(data.id);data.error?reject(data.error):resolve(data.result);}});
 const call=(method,params={})=>new Promise((resolve,reject)=>{const n=++id;pending.set(n,{resolve,reject});socket.send(JSON.stringify({id:n,method,params}));});
 const w=Number(width);
 await call('Emulation.setDeviceMetricsOverride',{width:w,height:900,deviceScaleFactor:1,mobile:false});
 await call('Emulation.setEmulatedMedia',{features:[{name:'prefers-color-scheme',value:'light'}]});
 await call('Page.navigate',{url});
 let ready=false;
 for(let i=0;i<500&&!ready;i++){
  await delay(40);
  try{ready=(await call('Runtime.evaluate',{returnByValue:true,expression:`document.readyState==='complete'&&innerWidth===${w}&&Boolean(document.querySelector('.bm-stage[data-bm-media]'))`})).result.value;}catch{ready=false;}
 }
 assert.ok(ready,'the set page did not load with a stage');
 const out=(await call('Runtime.evaluate',{returnByValue:true,expression:`({
  media: document.querySelector('.bm-stage')?.dataset.bmMedia ?? null,
  has_model_group: Boolean(document.querySelector('[data-bm-group="model"]')),
  sections_total: document.querySelectorAll('.bm-section-row').length,
  sections_visible: [...document.querySelectorAll('.bm-section-row')].some(el=>el.getBoundingClientRect().height>0)
 })`})).result.value;
 process.stdout.write(JSON.stringify(out)+'\n');
})().catch(error=>{console.error(error);process.exitCode=1;}).finally(()=>{socket?.close();child?.kill();});
"""
    with _world_with_models(monkeypatch, '7213-1', photo=True) as base:
        # Over the hero's triangle cap: no local url, the full-view link stays.
        monkeypatch.setattr(model_views.models3d, 'HERO_MAX_TRIANGLES', 0)
        monkeypatch.setattr(
            model_views.models3d,
            'sections',
            lambda *_args, **_kwargs: {
                'model_id': 'm1',
                'copy_id': None,
                'sections': [
                    {
                        'id': 's1',
                        'name': 'Section 1',
                        'state': 'complete',
                        'parts': 10,
                        'missing': 0,
                    }
                ],
                'section_of': {},
            },
        )
        run = subprocess.run(
            [node, '-e', script, chrome, base + '/collection/item/set/7213-1', '390'],
            cwd=screen_gate.ROOT,
            capture_output=True,
            text=True,
            timeout=240,
        )
    assert run.returncode == 0, run.stderr or run.stdout
    data = json.loads(run.stdout)
    assert data['media'] == 'photo', data
    assert data['has_model_group'] is False
    assert data['sections_total'] > 0
    assert data['sections_visible'] is False
