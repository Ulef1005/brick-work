"""Names and roles a screen reader needs, on the spots of #1774 (axe-core found them; the pages look the same)."""
import json
from pathlib import Path
import re

from bs4 import BeautifulSoup
import pytest

from scripts import screen_gate
from tests import rendered
from tests.app4 import app4, client, coll, pair, world  # noqa: F401  (fixtures)
from tests.test_next_steps_1782 import capture

ROOT = Path(__file__).resolve().parent.parent


def page(client, address):
    response = client.get(address)
    assert response.status_code == 200, address
    return BeautifulSoup(response.data, 'html.parser')


def name_holds_the_visible_text(node):
    """A control with its own name keeps the words it shows, so that a person who speaks them reaches it."""
    for hidden in node.select('[aria-hidden=true]'):
        hidden.extract()
    seen = ' '.join(node.get_text(' ', strip=True).split())
    return not node.get('aria-label') or seen.lower() in node['aria-label'].lower()


def test_the_jump_button_is_named_by_its_text(client):
    button = page(client, '/workbench/storage').select_one('button.search.jump-trigger')
    assert name_holds_the_visible_text(button) and button.get_text(strip=True) == 'Jump to a set, copy, figure or part'


def test_storage_rows_are_rows_of_cells(world, client):
    table = page(client, '/workbench/storage').select_one('.st-table[role=table]')
    rows = table.select('[role=rowgroup] > [role=row]')
    assert rows
    for row in rows:
        assert all(cell.get('role') == 'cell' for cell in row.find_all(recursive=False))
        assert row.select_one('[role=cell] > a.st-name')                 # the link stays a link
        shown = [cell for cell in row.find_all(recursive=False) if not cell.select_one(':scope > .lb-pick[hidden]')]
        assert len(shown) == len(table.select('[role=columnheader]'))    # the cell for choosing labels counts only while it is shown


@rendered.group
def test_purchase_locations_keep_their_column_headings_on_a_phone(tmp_path):
    script = """const t=document.querySelector('.pl-table'),heads=[...t.querySelectorAll('[role=columnheader]')],rows=[...t.querySelectorAll('[role=rowgroup]>[role=row]')];
if(!rows.length||!heads.length)throw new Error('no table');
if(heads.some(h=>!h.checkVisibility()))throw new Error('a heading is not in the accessibility tree');
if(rows.some(r=>[...r.children].filter(c=>c.getAttribute('role')==='cell').length!==heads.length))throw new Error('cells and headings differ');"""
    with screen_gate.world('demo') as base:
        jobs = tmp_path / 'jobs.json'
        jobs.write_text(json.dumps(dict(jobs=[dict(url=base + '/collection/purchase-places', width=390, height=700, max=700, theme='light', wait='.pl-table',
                                                   out=str(tmp_path / 'places.png'), script=script)])))
        code, log = capture(rendered.chrome(), jobs, 120)
    assert code == 0, log


def test_no_link_or_picture_button_sits_in_a_matchmaker_row(world, client):
    soup = page(client, '/workbench/matcher')
    groups = soup.select('.bw-copy-group')
    assert groups
    for group in groups:
        assert not group.select('summary a, summary button, summary [tabindex]')
        link = group.select_one('details > summary + .bp-match-open > a')
        assert re.match(r'Open (set|minifigure|item) \S', link.get_text(strip=True)) and link['href'].startswith('/collection/item/')


def test_a_picture_in_a_summary_gets_no_button_role():
    assert "img.closest('a,button,summary')" in (ROOT / 'static/web/toni/images.js').read_text()


@rendered.group
@pytest.mark.parametrize('width', [390, 1440])
def test_open_set_is_reached_by_keyboard_and_big_enough_on_a_phone(tmp_path, width):
    script = """const d=document.querySelector('.bw-match-details'),s=d.querySelector('summary'),a=d.querySelector('.bp-match-open>a');
if(s.contains(a))throw new Error('inside the summary');d.open=true;await new Promise(r=>setTimeout(r,200));
a.focus();if(document.activeElement!==a||a.tabIndex!==0)throw new Error('not in the tab order');
const h=a.getBoundingClientRect().height;if(innerWidth<768&&h<44)throw new Error('only '+h+' px high');"""
    with screen_gate.world('frames-matcher') as base:
        jobs = tmp_path / 'jobs.json'
        jobs.write_text(json.dumps(dict(jobs=[dict(url=base + '/workbench/matcher', width=width, height=700, max=700, theme='light', wait='body',
                                                   out=str(tmp_path / 'row.png'), script=script)])))
        code, log = capture(rendered.chrome(), jobs, 120)
    assert code == 0, log
