"""#1717: on a phone a Drawers tile of the Sets page shows its tag and counts whole, wrapping instead of cutting them off."""
import json
from pathlib import Path
import subprocess

import pytest

from scripts import screen_gate
from tests import rendered

ROOT = Path(__file__).resolve().parents[1]

SCRIPT = """
const lines=[...document.querySelectorAll('.bp-sets .bp-groups:not([data-view=list]) .bartxt')].filter(e=>e.offsetParent);
if(!lines.some(e=>e.querySelector('.xchip')))throw new Error('no tile with a tag');
lines.forEach(e=>{if(e.scrollWidth>e.clientWidth)throw new Error('cut off: '+e.textContent.trim()+' '+e.scrollWidth+' vs '+e.clientWidth);});
"""


@rendered.group
@pytest.mark.parametrize('width', [320, 390])
def test_tile_tags_and_counts_are_not_cut_off(tmp_path, width):
    chrome = rendered.chrome()
    with screen_gate.world('frames') as base:
        jobs = {'jobs': [{'url': base + '/collection/sets', 'out': str(tmp_path / 'sets.png'), 'width': width, 'theme': 'light', 'wait': '.bp-sets', 'script': SCRIPT}]}
        (tmp_path / 'jobs.json').write_text(json.dumps(jobs))
        result = subprocess.run(['node', str(ROOT / 'scripts' / 'capture_screens.cjs'), chrome, str(tmp_path / 'jobs.json')], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
