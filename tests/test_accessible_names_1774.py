"""Names and roles a screen reader needs, on the spots of #1774 (axe-core found them; the pages look the same)."""
import re

from bs4 import BeautifulSoup
from pathlib import Path

from tests.app4 import *  # noqa: F401,F403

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


def test_no_link_or_picture_button_sits_in_a_matchmaker_row(world, client):
    soup = page(client, '/workbench/matcher')
    groups = soup.select('.bw-copy-group')
    assert groups
    for group in groups:
        assert not group.select('summary a, summary button, summary [tabindex]')
        link = group.select_one('details > summary + .bp-match-open > a')
        assert re.match(r'Open (set|figure|item) \S', link.get_text(strip=True)) and link['href'].startswith('/collection/item/')


def test_a_picture_in_a_summary_gets_no_button_role():
    assert "img.closest('a,button,summary')" in (ROOT / 'static/web/toni/images.js').read_text()
