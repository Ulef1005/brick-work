"""#1730: the "Missing shown in" panel follows the theme, and every label and choice is readable in light and dark, and each radio
stands beside its label under the set page's own rules."""
import json
from pathlib import Path
import subprocess

from jinja2 import Environment, FileSystemLoader
import pytest

from tests import rendered

ROOT = Path(__file__).resolve().parents[1]

# Every text of the panel against the first opaque background behind it: WCAG contrast 4.5:1.
SCRIPT = """
const rgb=c=>(c.match(/[\\d.]+/g)||[]).map(Number);
const lum=c=>{const [r,g,b]=rgb(c).slice(0,3).map(v=>{v/=255;return v<=0.04045?v/12.92:((v+0.055)/1.055)**2.4;});return 0.2126*r+0.7152*g+0.0722*b;};
const behind=e=>{for(;e;e=e.parentElement){const b=getComputedStyle(e).backgroundColor,v=rgb(b);if(v.length<4||v[3]>0)return b;}return 'rgb(255,255,255)';};
const texts=[...document.querySelectorAll('.bm-colour-choice :is(.c-head>span,.c-btn,.c-o,legend,label)')];
if(texts.length<8)throw new Error('panel not rendered: '+texts.length);
for(const l of document.querySelectorAll('.bm-rest-choice label')){const r=l.querySelector('input').getBoundingClientRect(),t=document.createRange();t.selectNodeContents(l.lastChild);const w=t.getBoundingClientRect();
  if(w.left<r.right||Math.abs((w.top+w.bottom)-(r.top+r.bottom))>6)throw new Error('radio not beside its label: '+l.textContent.trim());}
for(const e of texts){const a=lum(getComputedStyle(e).color),b=lum(behind(e)),ratio=(Math.max(a,b)+0.05)/(Math.min(a,b)+0.05);
  if(ratio<4.5)throw new Error('unreadable '+ratio.toFixed(2)+': '+e.textContent.trim());}
"""


@rendered.group
@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_the_missing_colour_panel_is_readable(tmp_path, theme):
    chrome = rendered.chrome()
    templates = Environment(loader=FileSystemLoader(ROOT / 'templates'), autoescape=True)
    panel = str(templates.get_template('web/toni/brickwork/missing_colour_choice.html').module.missing_colour_choice())
    sheets = ''.join(f'<link rel="stylesheet" href="{(ROOT / "static/web/toni" / name).as_uri()}">' for name in ('tokens-v2.css', 'bw-collection.css', 'bw-model3d.css'))
    page = tmp_path / 'panel.html'
    page.write_text(f'<!doctype html><meta name="viewport" content="width=device-width">{sheets}'
                    f'<body style="margin:0;padding:12px;background:var(--tw-bg);color:var(--tw-text);font-family:var(--tw-font)"><main id="bw-collection">{panel.replace(" hidden>", ">")}</main></body>')
    jobs = {'jobs': [{'url': page.as_uri(), 'out': str(tmp_path / f'{theme}.png'), 'width': 390, 'theme': theme, 'wait': '.bm-colour-choice', 'script': SCRIPT}]}
    (tmp_path / 'jobs.json').write_text(json.dumps(jobs))
    result = subprocess.run(['node', str(ROOT / 'scripts' / 'capture_screens.cjs'), chrome, str(tmp_path / 'jobs.json')], capture_output=True, text=True, timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr
