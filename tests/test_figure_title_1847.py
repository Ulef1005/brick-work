"""#1847: on a phone a minifigure's title sits at 22 px beside a 96 px picture without breaking words."""
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import tempfile
from urllib.request import urlopen

from bs4 import BeautifulSoup

from scripts import screen_gate
from tests import rendered
from tests.test_next_steps_1782 import capture

PHONE = r"""
await document.fonts.ready;
const h1 = document.querySelector('.bc-detail-hero h1');
if (!h1 || !h1.textContent.trim()) throw new Error('empty h1');
const fs = getComputedStyle(h1).fontSize;
if (fs !== '22px') throw new Error('h1 fontSize is ' + fs + ', expected 22px');
const pic = document.querySelector('.bc-hero-picture');
if (!pic) throw new Error('no .bc-hero-picture');
const pw = pic.getBoundingClientRect().width;
if (Math.abs(pw - 96) > 1) throw new Error('picture width is ' + pw + ', expected 96');
const walker = document.createTreeWalker(h1, NodeFilter.SHOW_TEXT);
let node;
while ((node = walker.nextNode())) {
  const re = /[^\s\/\-]+/g;
  let m;
  while ((m = re.exec(node.textContent))) {
    const range = document.createRange();
    range.setStart(node, m.index);
    range.setEnd(node, m.index + m[0].length);
    const tops = new Set([...range.getClientRects()].filter(r => r.width > 0).map(r => Math.round(r.top)));
    if (tops.size > 1) throw new Error('broken word: ' + m[0] + ' (' + [...tops].join(', ') + ')');
  }
}
if (document.documentElement.scrollWidth > window.innerWidth) throw new Error('sideways scroll: ' + document.documentElement.scrollWidth + ' > ' + window.innerWidth);
"""

LONG_WORD = """
await document.fonts.ready;
const h1 = document.querySelector('.bc-detail-hero h1');
if (!h1) throw new Error('no h1');
h1.textContent = 'W'.repeat(60);
if (h1.scrollWidth > h1.clientWidth + 1) throw new Error('h1 overflow: ' + h1.scrollWidth + ' > ' + h1.clientWidth);
if (document.documentElement.scrollWidth > window.innerWidth) throw new Error('sideways scroll: ' + document.documentElement.scrollWidth + ' > ' + window.innerWidth);
const range = document.createRange();
range.selectNodeContents(h1);
const lines = new Set([...range.getClientRects()].filter(r => r.width > 0).map(r => Math.round(r.top)));
if (lines.size < 2) throw new Error('60-letter word stayed on ' + lines.size + ' line');
"""

WIDE = """
await document.fonts.ready;
const h1 = document.querySelector('.bc-detail-hero h1');
if (!h1 || !h1.textContent.trim()) throw new Error('empty h1');
const fs = getComputedStyle(h1).fontSize;
if (fs === '22px') throw new Error('h1 fontSize is 22px at ' + window.innerWidth + 'px');
const pic = document.querySelector('.bc-hero-picture');
if (!pic) throw new Error('no .bc-hero-picture');
const pw = pic.getBoundingClientRect().width;
if (pw <= 96) throw new Error('picture width is ' + pw + ' at ' + window.innerWidth + 'px');
"""


WISH = """
document.getElementById('bw-collection').setAttribute('data-b-wish', '');      // the demo has no wished minifigure: the marker of the wish page
const w = document.querySelector('.bc-hero-picture').getBoundingClientRect().width;
if (Math.abs(w - 110) > 1) throw new Error('the wish page keeps its 110 px picture, not ' + w);
if (getComputedStyle(document.querySelector('.bc-detail-hero h1')).fontSize === '22px') throw new Error('the wish page took the small title');
"""


def longest_word(name):
    return max((len(word) for word in re.findall(r'[^\s/\-]+', name)), default=0)


def sample_figures(base):
    """The demo minifigures with the five longest names and the five longest words that have a page of their own (a wish has the wish page)."""
    path = Path(tempfile.gettempdir()) / 'bw-gate-world' / 'brickwork.db'
    with closing(sqlite3.connect(f'file:{path}?mode=ro', uri=True)) as db:
        rows = db.execute("SELECT id,name FROM item WHERE kind='minifigure' AND name<>''").fetchall()

    def own_page(row):
        root = BeautifulSoup(urlopen(f'{base}/collection/item/{row[0]}', timeout=20).read(), 'html.parser').select_one('#bw-collection')
        return root.get('data-type') == 'M' and not root.has_attr('data-b-wish')
    figures = [row for row in rows if own_page(row)]
    assert len(figures) >= 5
    by_name = sorted(figures, key=lambda r: (-len(r[1]), r[0]))[:5]
    by_word = sorted(figures, key=lambda r: (-longest_word(r[1]), r[0]))[:5]
    return sorted({*by_name, *by_word})


@rendered.group
def test_minifigure_title_on_phone(tmp_path):
    chrome = rendered.chrome()
    with screen_gate.world('demo') as base:
        figures = sample_figures(base)
        jobs = []
        for item_id, _ in figures:
            url = f'{base}/collection/item/{item_id}'
            for width in (390, 320):
                jobs.append(dict(url=url, width=width, theme='light', wait='.bc-detail-hero h1', out=str(tmp_path / f'fig-{item_id}-{width}.png'), script=PHONE))
        first = f'{base}/collection/item/{figures[0][0]}'
        jobs.append(dict(url=first, width=320, theme='light', wait='.bc-detail-hero h1', out=str(tmp_path / 'long-320.png'), script=LONG_WORD))
        jobs.append(dict(url=first, width=390, theme='light', wait='.bc-detail-hero h1', out=str(tmp_path / 'wish-390.png'), script=WISH))
        for width in (768, 1440):
            jobs.append(dict(url=first, width=width, theme='light', wait='.bc-detail-hero h1', out=str(tmp_path / f'wide-{width}.png'), script=WIDE))
        jobs_file = tmp_path / 'jobs.json'
        jobs_file.write_text(json.dumps({'jobs': jobs}))
        code, output = capture(chrome, jobs_file, 180)
    assert code == 0, f'{code}: {output}'
