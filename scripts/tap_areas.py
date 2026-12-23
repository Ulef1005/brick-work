"""Controls that react on less than 44 px, over every built screen state at 390 px (#1787): a measurement, run by hand; it gates nothing.

    python3 scripts/tap_areas.py OUT.json [SCREEN ...]"""
import json, sys, tempfile
from pathlib import Path
R = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(R)); sys.path.insert(0, str(R / 'scripts'))
import venv_python
if __name__ == '__main__':
    venv_python.ensure()   # the app's venv, as check.sh picks it
from scripts import screen_gate, axe_states
JS = r"""
const out=[];const seen=new Set();
for(const e of document.querySelectorAll('a[href],button,summary,select,input:not([type=hidden]),textarea,[role=button],[role=tab],label:has(input)')){
  if(!e.checkVisibility({visibilityProperty:true,opacityProperty:true})||e.disabled)continue;
  if(e.matches('input')&&e.closest('label'))continue;
  const r=e.getBoundingClientRect();if(!r.width||!r.height)continue;
  e.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
  const b=e.getBoundingClientRect(),x=b.left+b.width/2,y=b.top+b.height/2;
  const hit=(px,py)=>{const t=document.elementFromPoint(px,py);return !!t&&(e===t||e.contains(t)||(e.matches('input,select,textarea')&&t.closest('label')?.contains(e)));};
  if(!hit(x,y)){continue;}
  let u=0,d=0,l=0,g=0;while(u<30&&hit(x,y-u-1))u++;while(d<30&&hit(x,y+d+1))d++;while(l<30&&hit(x-l-1,y))l++;while(g<30&&hit(x+g+1,y))g++;
  const h=u+d+1,w=l+g+1;
  if(h>=43&&w>=43)continue;   // whole pixels are probed, so a 44 px area can count 43
  const p=e.parentElement,inText=e.matches('a')&&getComputedStyle(e).display==='inline'&&[...p.childNodes].some(n=>n.nodeType===3&&n.textContent.trim().length>2);
  const path=[];for(let n=e;n&&n!==document.body&&path.length<4;n=n.parentElement)path.unshift(n.tagName.toLowerCase()+(n.id?'#'+n.id:'')+[...n.classList].slice(0,3).map(c=>'.'+c).join(''));
  out.push({sel:path.join(' > '),text:(e.getAttribute('aria-label')||e.textContent||e.name||'').trim().replace(/\s+/g,' ').slice(0,40),h,w,box:[Math.round(b.width),Math.round(b.height)],inText});
}
return out;
"""


def main():
    if len(sys.argv) < 2 or not sys.argv[1]:
        sys.exit('usage: python3 scripts/tap_areas.py OUT.json [SCREEN ...]')
    sel = sys.argv[2:]
    entries = axe_states.chosen(sel)
    if not entries:
        sys.exit('no built state for: ' + ' '.join(sel))
    chrome = axe_states.pinned_chrome(); res = {}
    worlds = {}
    for e in entries: worlds.setdefault(e['world'], []).append(e)
    for name, group in worlds.items():
        with screen_gate.world(name, sorted({e['path'] for e in group})) as base, tempfile.TemporaryDirectory(prefix='bw-tap-') as scratch:
            jobs, places = [], []
            for e in group:
                w = 390 if 390 in screen_gate.widths(e) else None
                if not w: continue
                t = Path(scratch) / f'r{len(jobs)}.json'; places.append((screen_gate.label(e), t))
                jobs.append({'url': base + e['path'], 'out': str(t.with_suffix('.png')), 'width': w, 'theme': 'light', 'max': screen_gate.MAX_HEIGHT,
                             **{k: e[k] for k in axe_states.JOB_KEYS if k in e}, 'screenshot': False, 'report_files': [], 'report': JS, 'report_out': str(t)})
            if jobs: screen_gate.run_jobs(jobs, scratch, chrome)
            for s, t in places: res[s] = json.loads(t.read_text())
    Path(sys.argv[1]).write_text(json.dumps(res, indent=1, ensure_ascii=False))
    agg = {}
    for s, xs in res.items():
        for x in xs:
            if x['inText']: continue
            a = agg.setdefault((x['sel'], x['h'] < 43), {'n': 0, 's': set(), 'h': x['h'], 'w': x['w'], 't': x['text']}); a['n'] += 1; a['s'].add(s.split(' ')[0])
    print(len(res), 'states;', sum(1 for k in agg if k[1]), 'kinds too low,', sum(1 for k in agg if not k[1]), 'kinds only too narrow')
    for (k, low), a in sorted(agg.items(), key=lambda i: (not i[0][1], -len(i[1]['s']))): print(('LOW ' if low else 'NARROW'), f"{a['h']}x{a['w']} n={a['n']} [{', '.join(sorted(a['s'])[:3])}{' +%d' % (len(a['s'])-3) if len(a['s'])>3 else ''}] {k} | {a['t']}")


if __name__ == '__main__':
    main()
