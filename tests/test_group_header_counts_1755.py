"""#1755: the part group header of a set copy keeps each count on one line; with no room beside the name the counts move below it together.
A real render, offline, invented data. Each width is an iframe of that width (media queries follow it); the outer page measures them on load."""
import json
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from tests import rendered
from tests.app4 import app4, client, coll, pair, read  # noqa: F401  (fixtures)
from tests.test_collection_group_label_1493 import add_line, clear_lines, item_page, parts

ROOT = Path(__file__).resolve().parents[1]
NAME = 'Hinges, bars and connectors'
WIDTHS = (620, 700, 1024, 1100, 1440)
MODES = {'view': '.bc-group-view', 'edit': '.bc-group-full'}

MEASURE = """
window.addEventListener('load', () => {
  const box = el => { const r = el.getBoundingClientRect(); return {left: r.left, right: r.right, top: r.top, bottom: r.bottom, height: r.height}; };
  const found = [...document.querySelectorAll('iframe')].map(frame => {
    const button = frame.contentDocument.querySelector('.bc-part-group-toggle');
    const block = button.querySelector(frame.dataset.block);
    return {width: Number(frame.dataset.width), block: frame.dataset.block, button: box(button), name: box(button.querySelector('strong')),
            counts: [...block.querySelectorAll('.bc-part-group-count')].map(box)};
  });
  document.getElementById('out').textContent = JSON.stringify(found);
});
"""


def page_html(soup, block):
    """The set page with its CSS inline, no script, and the header in view mode or Edit parts mode."""
    soup = BeautifulSoup(str(soup), 'html.parser')
    for link in soup.select('link[rel=stylesheet]'):
        style = soup.new_tag('style')
        style.string = (ROOT / urlsplit(link['href']).path.lstrip('/')).read_text(encoding='utf-8')
        link.replace_with(style)
    for script in soup.select('script'):
        script.decompose()
    assert soup.select_one('#bw-collection[data-b-copy]')
    button = soup.select_one('.bc-part-group-toggle')
    button.select_one('strong').string = NAME
    for selector in MODES.values():
        shown = button.select_one(selector)
        if selector == block:
            shown.attrs.pop('hidden', None)
        else:
            shown['hidden'] = ''
    return str(soup)


@rendered.group
def test_group_header_counts_stay_whole(coll, client, tmp_path):
    chrome = rendered.chrome()
    cid = coll.add_copy('1000-1')
    clear_lines(coll, cid)
    for item, quantity in zip(parts(coll, 6), (4, 4, 2, 2, 2, 2)):
        add_line(coll, cid, item, coll.colour('4'), quantity)
    soup = item_page(client, coll.item('sets', '1000-1'), copy=cid)

    outer = BeautifulSoup('<!doctype html><html><body><pre id="out"></pre></body></html>', 'html.parser')
    for width in WIDTHS:
        for block in MODES.values():
            frame = outer.new_tag('iframe', attrs={'data-width': str(width), 'data-block': block, 'srcdoc': page_html(soup, block),
                                                   'style': f'width:{width}px;height:900px;border:0'})
            outer.body.append(frame)
    script = outer.new_tag('script')
    script.string = MEASURE
    outer.body.insert(0, script)
    page = tmp_path / 'group-header.html'
    page.write_text(str(outer), encoding='utf-8')

    dom = rendered.dump_dom(chrome, page.as_uri())
    measured = json.loads(BeautifulSoup(dom, 'html.parser').select_one('#out').get_text())
    assert len(measured) == len(WIDTHS) * len(MODES)
    for found in measured:
        where = f"{found['width']} px, {found['block']}: {found}"
        name, counts = found['name'], found['counts']
        assert len(counts) == 2, where
        assert all(0 < c['height'] < 24 for c in counts), where   # one line of 12 px text, not two
        assert abs(counts[0]['top'] - counts[1]['top']) < 2, where
        assert all(c['right'] <= found['button']['right'] + 0.5 for c in counts), where
        below = all(c['top'] >= name['bottom'] - 0.5 for c in counts)
        beside = all(c['left'] >= name['right'] and c['top'] < name['bottom'] and c['bottom'] > name['top'] for c in counts)
        assert below or beside, where
        if found['width'] == 1440:
            assert beside, where
