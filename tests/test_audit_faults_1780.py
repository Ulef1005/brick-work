"""#1780: a long minifigure name stays on a phone screen, Add speaks to the user, and Complete sets counts one part as one."""
import json
from pathlib import Path
import subprocess

from bs4 import BeautifulSoup
import pytest

from scripts import screen_gate
from tests import rendered
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parents[1]
FIGURE = '/collection/item/minifigure/fig-001714'

SCRIPT = """
const D=document.documentElement,h=document.querySelector('#bw-collection .bc-detail-hero h1');
const check=what=>{if(D.scrollWidth>D.clientWidth)throw new Error(what+' sideways: '+D.scrollWidth+' vs '+D.clientWidth);
  if(h.scrollWidth>h.clientWidth)throw new Error(what+' runs out of the title: '+h.scrollWidth+' vs '+h.clientWidth);};
if(h.textContent.includes('\\u00a0'))throw new Error('the last two words are glued');
check('the name');
const buttons=[...document.querySelectorAll('.bc-used-sets .bc-check-figure')].filter(e=>e.offsetParent);
if(!buttons.length)throw new Error('no Check figure parts button');
buttons.forEach(b=>{const r=document.createRange();r.selectNodeContents(b);const t=r.getBoundingClientRect(),o=b.getBoundingClientRect(),row=b.closest('.bc-row').getBoundingClientRect();
  if(t.left<o.left||t.right>o.right||o.right>row.right+1)throw new Error('button text '+t.left+'-'+t.right+' in '+o.left+'-'+o.right+', row to '+row.right);});
h.textContent='Statue of Liberty Dark-Bluish-Gray/Pearl-Light-Gray Torso01234567890123456789012345678901234567890';
check('a long word');
"""


@rendered.group
@pytest.mark.parametrize('width', [320, 390, 1440])
def test_a_long_figure_name_stays_on_screen(tmp_path, width):
    chrome = rendered.chrome()
    with screen_gate.world('demo') as base:
        jobs = {'jobs': [{'url': base + FIGURE, 'out': str(tmp_path / 'figure.png'), 'width': width, 'theme': 'light', 'wait': '#bw-collection h1', 'script': SCRIPT}]}
        (tmp_path / 'jobs.json').write_text(json.dumps(jobs))
        result = subprocess.run(['node', str(ROOT / 'scripts' / 'capture_screens.cjs'), chrome, str(tmp_path / 'jobs.json')], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_unresolved_on_add_speaks_to_the_user(client, world):  # noqa: F811
    text = BeautifulSoup(client.get('/manage/add').data, 'html.parser').select_one('[data-unresolved] p').get_text()
    assert text == 'These lines are kept here for you to resolve. They are left out of this add.'


@pytest.mark.parametrize('parts, figures, expected', [
    (1, 0, '1 part missing · repair'), (2, 0, '2 parts missing · repair'),
    (1, 1, '1 part missing · 1 fig missing · repair'), (0, 2, '0 parts missing · 2 figs missing · repair')])
def test_complete_sets_counts_one_part_as_one(client, coll, monkeypatch, parts, figures, expected):  # noqa: F811
    from brickwork.core import planning
    from tests.test_bw_planning import evidence
    evidence(coll)
    real = planning.ranking
    monkeypatch.setattr(planning, 'ranking', lambda *a, **k: _with_counts(real(*a, **k), parts, figures))
    soup = BeautifulSoup(client.get('/planning/complete-sets').data, 'html.parser')
    numbers = [n.get_text() for n in soup.select('.bp-repair-numbers')]
    assert numbers and all(n.startswith(expected) for n in numbers), numbers


def _with_counts(result, parts, figures):
    for row in result['rows'] if isinstance(result, dict) else result:
        row.update(missing_parts=parts, missing_figures=figures)
    return result
