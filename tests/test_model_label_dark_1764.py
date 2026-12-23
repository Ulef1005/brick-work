"""#1764: the step label over the 3D model can be read in light and dark, on the set page and in the full view."""
import json
from pathlib import Path
import subprocess

import pytest

from tests import rendered

ROOT = Path(__file__).resolve().parents[1]
SHEETS = ('tokens-v2.css', 'toni.css', 'bw-collection.css', 'bw-model3d.css')
LABEL = '<div class="bm-stage" style="position:relative;height:200px"><div class="bm-stage-label" data-bm-stage-label>Step 12 of 43</div></div>'

# The ground must be solid: the model turns behind the label, so a see-through ground has no fixed contrast.
SCRIPT = """
const rgb=c=>(c.match(/[\\d.]+/g)||[]).map(Number);
const lum=c=>{const [r,g,b]=rgb(c).slice(0,3).map(v=>{v/=255;return v<=0.04045?v/12.92:((v+0.055)/1.055)**2.4;});return 0.2126*r+0.7152*g+0.0722*b;};
const labels=[...document.querySelectorAll('.bm-stage-label')];
if(labels.length!==2)throw new Error('labels: '+labels.length);
for(const e of labels){const s=getComputedStyle(e),ground=s.backgroundColor;
  if(!ground.startsWith('rgb('))throw new Error('the ground is not solid: '+ground);
  const a=lum(s.color),b=lum(ground),ratio=(Math.max(a,b)+0.05)/(Math.min(a,b)+0.05);
  if(ratio<7)throw new Error('unreadable '+ratio.toFixed(2)+': '+s.color+' on '+ground);}
"""


@rendered.group
@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_the_step_label_is_readable(tmp_path, theme):
    chrome = rendered.chrome()
    sheets = ''.join(f'<link rel="stylesheet" href="{(ROOT / "static/web/toni" / name).as_uri()}">' for name in SHEETS)
    page = tmp_path / 'label.html'
    page.write_text(f'<!doctype html><html data-web-ui="toni"><meta name="viewport" content="width=device-width">{sheets}'
                    f'<body><main id="bw-collection" data-type="S">{LABEL}</main>{LABEL}</body></html>')
    jobs = {'jobs': [{'url': page.as_uri(), 'out': str(tmp_path / f'{theme}.png'), 'width': 390, 'theme': theme, 'wait': '.bm-stage-label', 'script': SCRIPT}]}
    (tmp_path / 'jobs.json').write_text(json.dumps(jobs))
    result = subprocess.run(['node', str(ROOT / 'scripts' / 'capture_screens.cjs'), chrome, str(tmp_path / 'jobs.json')], capture_output=True, text=True, timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr
