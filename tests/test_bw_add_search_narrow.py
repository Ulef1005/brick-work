"""#1716: long names in the Add search results neither scroll the page sideways nor push Select off screen."""
import json
from pathlib import Path
import subprocess

import pytest

from scripts import screen_gate
from tests import rendered

ROOT = Path(__file__).resolve().parents[1]

SCRIPT = """
const wait=ms=>new Promise(r=>setTimeout(r,ms));
document.querySelector('#bw-add input[name=type][value=part]').click();
const input=document.querySelector('#bw-add [data-search]');
input.value='30'; input.dispatchEvent(new Event('input',{bubbles:true}));
for(let i=0;i<50&&!document.querySelector('#bw-add .bw-add-select');i++)await wait(100);
const rows=[...document.querySelectorAll('#bw-add [data-results] .bw-add-item')];
if(!rows.length)throw new Error('no search results');
rows.forEach(r=>{r.querySelector('.mono').textContent='973pb1234c01-a-very-long-number-9999999999';
  r.querySelector('strong').textContent='Torso with Jacket\\u00a0and\\u00a0Pockets Pattern01234567890123456789012345678901234567890';});
if(document.documentElement.scrollWidth>document.documentElement.clientWidth)throw new Error('sideways: '+document.documentElement.scrollWidth+' vs '+document.documentElement.clientWidth);
rows.forEach(r=>{const right=r.querySelector('.bw-add-select').getBoundingClientRect().right;if(right>document.documentElement.clientWidth)throw new Error('Select off screen: '+right);});
"""


@rendered.group
@pytest.mark.parametrize('width', [320, 390])
def test_long_results_stay_on_screen(tmp_path, width):
    chrome = rendered.chrome()
    with screen_gate.world('frames') as base:
        jobs = {'jobs': [{'url': base + '/manage/add', 'out': str(tmp_path / 'add.png'), 'width': width, 'theme': 'light', 'wait': '#bw-add', 'script': SCRIPT}]}
        (tmp_path / 'jobs.json').write_text(json.dumps(jobs))
        result = subprocess.run(['node', str(ROOT / 'scripts' / 'capture_screens.cjs'), chrome, str(tmp_path / 'jobs.json')], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
