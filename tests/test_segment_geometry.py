"""The bordered segmented controls outside Add (#1491, slice 3 of #1462): each part fills its control to the border, top and bottom.
Real renders of the pages that carry them (not fixtures), offline, no screenshots; Add has its own test (test_add_segment_geometry.py).
Includes `.bc-copy-seg` (the set page, #1406)."""
import json
from pathlib import Path
import subprocess
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from tests import rendered
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]

# Each page: its route, the controls on it, what to show first (the script that would show it is removed), the phone view to open
# (`#bw-inventory[data-view]`), and at 390, 1024 and 1440 the parts of each shown control in page order, so that a control or a part that
# drops out fails.
PAGES = [
    dict(name='sets', route='/collection/sets', selector='.bp-sets .seg', parts=[[2]] * 3),           # Drawers / Ledger (b-prime.css, bw-collection.css)
    # Part Spotter (bw-inventory-b.css): the phone's views, Recognition, Identify, the queue's Filter and Sort, the batch sheet's Add to and
    # Condition. The phone shows one view at a time: capture (views, Recognition, Identify) and queue (views, Filter, Sort); the sheet is open in both.
    dict(name='inventory', route='/workbench/part-to-inventory', selector='#bw-inventory .seg', reveal='[data-toolbar],dialog[data-batch]',
         parts=[[4, 2, 2, 2, 2], [2, 2, 4, 2, 2, 2], [2, 2, 4, 2, 2, 2]]),
    dict(name='inventory-queue', route='/workbench/part-to-inventory', selector='#bw-inventory .seg', reveal='[data-toolbar],dialog[data-batch]',
         view='queue', parts=[[4, 4, 2, 2, 2], [2, 2, 4, 2, 2, 2], [2, 2, 4, 2, 2, 2]]),
    dict(name='parts', route='/collection/P', selector=':is(.bc-flat-switch,.bc-view-switch)', parts=[[2, 2]] * 3),   # Flat / By lot, Drawers / Ledger (bw-list-b.css)
    dict(name='minifigures', route='/collection/M', selector='.bc-view-switch', parts=[[2]] * 3),
    dict(name='wishlist', route='/planning/wishlist', selector='.bc-view-switch', parts=[[2]] * 3),
    dict(name='appearance', route='/manage/appearance', selector='#content .theme-segments', parts=[[3]] * 3),      # bw-admin-b.css
    dict(name='order', route='/planning/order-missing-parts?sel=1&copy={copy_a}&step=review', selector='.oo-tabs',     # All / BrickLink / Pick a Brick
         parts=[[3]] * 3),                                                                                           # (bw-order-b.css)
    dict(name='set-copy', route='/collection/item/{keep}?copy={copy_a}', selector='nav.bc-copy-seg', parts=[[2]] * 3),   # copy tabs
]


@rendered.group
def test_segmented_parts_reach_the_border(client, world, tmp_path):
    chrome = rendered.chrome()
    for page in PAGES:
        response = client.get(page['route'].format(copy_a=world.copy_a, keep=world.keep))
        assert response.status_code == 200, page['route']
        soup = BeautifulSoup(response.data, 'html.parser')
        for link in soup.select('link[rel=stylesheet]'):
            style = soup.new_tag('style')
            style.string = (ROOT / urlsplit(link['href']).path.lstrip('/')).read_text(encoding='utf-8')
            link.replace_with(style)
        for script in soup.select('script'):
            script.decompose()
        for shown in soup.select(page['reveal']) if page.get('reveal') else []:
            if shown.has_attr('hidden'):
                del shown['hidden']
            if shown.name == 'dialog':
                shown['open'] = ''
        if page.get('view'):
            soup.select_one('#bw-inventory')['data-view'] = page['view']
        base_classes = [c for c in soup.html.get('class', []) if c not in ('tw-light', 'tw-dark')]
        for mode in ('light', 'dark'):
            soup.html['class'] = base_classes + [f'tw-{mode}']   # theme.js puts tw-light / tw-dark on <html>
            (tmp_path / f"{page['name']}-{mode}.html").write_text(str(soup), encoding='utf-8')
    (tmp_path / 'manifest.json').write_text(json.dumps([{k: page[k] for k in ('name', 'selector', 'parts')} for page in PAGES]))
    result = subprocess.run(['node', 'tests/toni_segment_geometry.cjs', chrome, str(tmp_path)],
                            capture_output=True, text=True, timeout=300, cwd=ROOT)
    print(result.stdout)
    assert result.returncode == 0, result.stdout + result.stderr
