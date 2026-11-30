"""#470 sub-brief C: the "Export these" link on the Sets, Minifigures and Parts lists."""
from pathlib import Path
import subprocess
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup
import pytest

from tests import rendered
from tests.app4 import world, coll, pair, read, app4, client  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parent.parent


def page(client, route):
    response = client.get(route)
    assert response.status_code == 200, route
    return BeautifulSoup(response.data, 'html.parser')


@pytest.mark.parametrize('route,table,letter', [
    ('/collection/S', 'set', 'S'),
    ('/collection/M', 'minifigure', 'M'),
    ('/collection/P', 'part', 'P'),
])
def test_export_these_sits_in_the_toolbar_with_the_list_scope(client, world, route, table, letter):
    soup = page(client, route)
    link = soup.select_one('a[data-bc-export-these]')
    assert link is not None, route
    assert link.get_text(' ', strip=True) == 'Export these'
    assert link.find_parent(class_='bc-toolbar') is not None, 'the link uses the list toolbar'
    url = urlparse(link['href'])
    assert url.path == '/workbench/sync/export/formats'
    query = parse_qs(url.query)
    assert query['table'] == [table]
    assert query['from'] == [letter]
    # The search and filters are appended in JS on every render, not baked into the server's href.
    assert 'q' not in query and not any(key.startswith('f_') for key in query)
    assert link.get('data-bc-export-base') == link['href']
    assert soup.select_one('#bw-collection')['data-bc-export-base'] == link['href']


@pytest.mark.parametrize('route', ['/workbench/lot-sorter', '/collection/I', '/collection/O', '/collection/G'])
def test_no_export_these_on_other_lists(client, world, route):
    soup = page(client, route)
    assert soup.select_one('a[data-bc-export-these]') is None, route
    root = soup.select_one('#bw-collection')
    assert root is None or not root.has_attr('data-bc-export-base'), route


def test_export_these_script_builds_the_href_and_hides_under_in_sets():
    js = (ROOT / 'static/web/toni/bw-collection.js').read_text()
    assert "root.querySelector('[data-bc-export-these]')" in js
    assert "params.set('q',search.value.trim())" in js
    assert "params.set('f_'+key,value)" in js
    assert "exportThese.hidden=f.stock==='sets'" in js


def test_export_these_runtime_harness():
    node = rendered.need_node()
    done = subprocess.run([node, str(ROOT / 'tests/toni_bw_export_these_runtime.cjs')],
                          check=True, capture_output=True, text=True, cwd=ROOT)
    assert 'export these runtime ok' in done.stdout
