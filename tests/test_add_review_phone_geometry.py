"""Add, Review and add at 390 and 1440 (#1585): the real /manage/add render with the real bw-add.js, offline, its /review answer stubbed;
a row's notes (the part-list line, a check note) stand on their own line and the set's number and name keep their width beside the picture.
No screenshots. PRs run no Chrome: the rule itself is pinned without it too."""
import re
import json
from pathlib import Path
import subprocess
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from tests import rendered
from tests.app4 import app4, client, coll, pair, read, world  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]

# A review answer as brickwork/core/add.py gives it: an owned set with a part-list choice (design 4.3), a wished set, an owned set switched to
# Wishlist in the review (its part-list note, written for owned, then shows), a long name and an owned box with a check note.
_SET = {'kind': 'set', 'item_id': 1, 'number': '31203-1', 'label': '31203-1', 'name': 'World Map', 'type_name': 'Set', 'image': None,
        'quantity': 1, 'condition': 'used', 'completeness': '', 'decision': '', 'color_id': None, 'note': None, 'check_note': None,
        'import_notes': ['Part list: Rebrickable version 1 of 1, latest'], 'no_picture': False,
        'where': 'owned', 'list_id': 'default',
        'part_list': {'options': [{'key': 'rebrickable:1', 'label': 'Version 1 of 1, latest', 'note': None},
                                  {'key': 'bricklink', 'label': "BrickLink's list",
                                   'note': "Fetched after you add · the copy uses Rebrickable's list meanwhile"}],
                      'preselected': 'rebrickable:1', 'why': 'the latest Rebrickable list'}}
PROPOSAL = {'token': 'synthetic', 'unresolved': [], 'candidates': False,
            'items': [_SET, {**_SET, 'item_id': 2, 'number': '10294-1', 'label': '10294-1', 'name': 'Titanic', 'where': 'wishlist',
                             'part_list': None, 'import_notes': []},
                      {**_SET, 'item_id': 4, 'number': '31203-2', 'label': '31203-2', 'name': 'World Map', 'where': 'wishlist'},
                      {**_SET, 'item_id': 3, 'number': '75313-1', 'label': '75313-1', 'name': 'AT-AT Ultimate Collector Series Walker'},
                      {**_SET, 'item_id': None, 'kind': 'box', 'type_name': 'Box', 'number': '6020-1', 'label': '6020-1', 'name': 'Magic Shop',
                       'part_list': None, 'import_notes': ['The box of set 6020-1 is created when you add it'],
                       'check_note': 'BrickLink does not list a box for set 6020-1 · check the number before adding'}]}
STUB = ("(()=>{const proposal=%s;const answer=body=>Promise.resolve(new Response(JSON.stringify(body),"
        "{status:200,headers:{'Content-Type':'application/json'}}));"
        "window.fetch=url=>{url=String(url);if(url.endsWith('/review'))return answer(proposal);"
        "if(url.endsWith('/picture'))return answer({image:null});return answer({});};})();")


@rendered.group
def test_review_notes_do_not_run_into_the_number_and_name(client, tmp_path):
    node, chrome = rendered.need_node(), rendered.chrome()
    response = client.get('/manage/add')
    assert response.status_code == 200
    soup = BeautifulSoup(response.data, 'html.parser')
    for link in soup.select('link[rel=stylesheet]'):
        style = soup.new_tag('style')
        style.string = (ROOT / urlsplit(link['href']).path.lstrip('/')).read_text(encoding='utf-8')
        link.replace_with(style)
    for script in soup.select('script'):
        script.decompose()
    # Only the page's own controller and the formatting it reads, after a fetch stub; the shell's scripts would reach for the network.
    for source in (STUB % json.dumps(PROPOSAL),
                   (ROOT / 'static/web/toni/formatting.js').read_text(encoding='utf-8'),
                   (ROOT / 'static/web/toni/bw-add.js').read_text(encoding='utf-8')):
        script = soup.new_tag('script')
        script.string = source
        soup.body.append(script)
    base_classes = [c for c in soup.html.get('class', []) if c not in ('tw-light', 'tw-dark')]
    for mode in ('light', 'dark'):
        soup.html['class'] = base_classes + [f'tw-{mode}']
        (tmp_path / f'review-{mode}.html').write_text(str(soup), encoding='utf-8')
    result = subprocess.run([node, 'tests/toni_add_review_geometry.cjs', str(chrome), str(tmp_path)],
                            capture_output=True, text=True, timeout=300, cwd=ROOT)
    print(result.stdout)
    assert result.returncode == 0, result.stdout + result.stderr


def test_review_notes_wrap_below_the_identity():
    """#1585 without Chrome: the review row wraps and each note takes a full line on the identity's text edge (56 px picture + 12 px gap)."""
    css = (ROOT / 'static/web/toni/bw-add.css').read_text(encoding='utf-8')
    rule = lambda selector: re.search(re.escape(selector) + r'\{([^}]*)\}', css).group(1)
    assert 'flex-wrap:wrap' in rule('#bw-add .bw-add-table .bw-add-item')
    note = rule('#bw-add .bw-add-table .bw-add-item>p')
    assert 'flex:1 1 100%' in note and 'margin:0 0 0 68px' in note
    # The 68 px follow the picture and the gap: change one, change the margin.
    assert 'width:56px' in rule('.bw-add-picture ') and 'gap:12px' in rule('.bw-add-item ')
