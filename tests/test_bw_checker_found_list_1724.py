"""#1724: a long part name in "Checked so far" wraps on a phone and never widens the page. #1575: the found row names its damaged pieces."""
import json
from pathlib import Path
import re
import subprocess
from urllib.request import urlopen

import pytest

from scripts import screen_gate
from tests import rendered

ROOT = Path(__file__).resolve().parents[1]

# The page asks first: a new check has Start, an open one Resume check.
START = """
setTimeout(()=>{const b=[...document.querySelectorAll('#bw-checker button,#bw-checker a')].find(b=>b.offsetParent&&/^Start( over)?$/.test(b.textContent.trim()));if(b)b.click();},100);
"""
MEASURE = """
const nap=ms=>new Promise(r=>setTimeout(r,ms));
const shown=q=>[...document.querySelectorAll(q)].find(b=>b.offsetParent&&!b.disabled);
await nap(1500);
const resume=[...document.querySelectorAll('#bw-checker button,#bw-checker a')].find(b=>b.offsetParent&&b.textContent.trim().startsWith('Resume check'));if(resume){resume.click();await nap(1500);}
const toggle=shown('[data-action=toggle_damaged]');if(!toggle)throw new Error('no damaged control: '+document.querySelector('#bw-checker').innerText.replace(/\\n+/g,' ~ ').slice(0,250));
toggle.click();await nap(500);
shown('[data-action=set_damaged][data-delta="1"]').click();await nap(1500);
shown('[data-action=answer]').click();await nap(2000);
const row=document.querySelector('.chk-found-row');if(!row)throw new Error('no found row');
if(!row.querySelector('.chk-fs').textContent.endsWith(' · 1 damaged'))throw new Error('no damaged label: '+row.textContent);
for(const e of document.querySelectorAll('.chk-fn'))e.textContent='Flag Triangular 5 x 8 with Crowned Eagle Shield Black and Yellow Pattern on Both Sides of Cloth';
await nap(300);
const page=document.documentElement;
const long=document.querySelector('.chk-fn');if(long.scrollWidth>long.clientWidth+1)throw new Error('name cut off: '+long.scrollWidth+' vs '+long.clientWidth);
if(page.scrollWidth>page.clientWidth)throw new Error('sideways scroll: '+page.scrollWidth+' vs '+page.clientWidth);
"""


@rendered.group
@pytest.mark.parametrize('width', [320, 390, 844])
def test_a_long_name_wraps_and_the_found_row_names_the_damaged_pieces(tmp_path, width):
    chrome = rendered.chrome()
    with screen_gate.world('demo') as base:
        choices = urlopen(base + '/workbench/check-parts', timeout=60).read().decode()
        url = base + re.search(r'/workbench/check-parts/[0-9a-f-]{36}', choices).group(0)
        job = {'url': url, 'width': width, 'theme': 'light', 'wait': '#bw-checker'}
        jobs = {'jobs': [dict(job, out=str(tmp_path / 'start.png'), script=START), dict(job, out=str(tmp_path / 'found.png'), script=MEASURE)]}
        (tmp_path / 'jobs.json').write_text(json.dumps(jobs))
        result = subprocess.run(['node', str(ROOT / 'scripts' / 'capture_screens.cjs'), chrome, str(tmp_path / 'jobs.json')], capture_output=True, text=True, timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr
