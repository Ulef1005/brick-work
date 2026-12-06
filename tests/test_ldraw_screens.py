"""Where the LDraw mapping shows (#1098): Tools & Admin > Maintenance > Catalogue and Mappings, and the second builder of the
catalogue status body (`api2.sources.catalogue_status`). Invented LDraw rows on the fixture catalogue."""
from bs4 import BeautifulSoup
import pytest

from brickwork.api2 import sources
from brickwork.store4.cli import Paths
from tests.app4 import app4, client, coll, make_pair, world  # noqa: F401  (the fixtures)

PART_MAPPINGS = [['3001', 'LD', '3001', 'True', 'True'], ['3023', 'LD', '3023a', 'True', 'True']]
COLOUR_MAPPINGS = [['4', 'LD', '4', '["Red"]', 'True', 'True']]


@pytest.fixture
def pair(tmp_path):
    """The rich fixture catalogue, built with Rebrickable's two optional LDraw files."""
    return make_pair(tmp_path, rich=True, extra_dump={'part_mappings': PART_MAPPINGS, 'color_mappings': COLOUR_MAPPINGS})


def page(client, name):
    response = client.get('/manage/' + name)
    assert response.status_code == 200, response.get_data(as_text=True)[:300]
    return ' '.join(BeautifulSoup(response.get_data(as_text=True), 'html.parser').get_text(' ').split())


def test_the_catalogue_page_names_the_counts_and_where_the_ldraw_ids_come_from(client, world):
    body = page(client, 'catalogue')
    assert 'LDraw ids' in body and '2 parts, 1 colours' in body and "from Rebrickable's download, built" in body
    assert 'not in this catalogue' not in body


def test_the_mappings_page_lists_the_two_files_with_their_rows(client, world):
    body = page(client, 'catalogue-mappings')
    assert 'LDraw ids, from the Rebrickable download' in body
    assert 'part_mappings.csv.gz' in body and 'color_mappings.csv.gz' in body
    assert '2 parts and 1 colours carry an LDraw number' in body


def test_the_status_body_of_the_import_carries_the_same_block(pair):
    body = sources.catalogue_status(Paths(pair.parent))
    assert body['ldraw']['available'] is True and body['ldraw']['part_rows'] == 2 and body['ldraw']['colour_codes'] == 1
    assert [f['name'] for f in body['ldraw']['files']] == ['part_mappings.csv.gz', 'color_mappings.csv.gz']


def test_a_catalogue_built_without_the_files_says_so_on_both_pages_and_in_the_body(tmp_path, monkeypatch):
    from brickwork.web import admin_ops
    plain = make_pair(tmp_path, rich=True)
    paths = Paths(plain.parent)
    assert sources.catalogue_status(paths)['ldraw'] is None
    monkeypatch.setattr(admin_ops, 'store4_paths', lambda: paths)
    assert admin_ops.catalogue_pages('catalogue')['build']['ldraw'] is None
    assert admin_ops.catalogue_pages('catalogue-mappings')['layers']['ldraw'] is None


def test_an_ldraw_error_shows_on_both_pages_and_parts_count_uses_distinct_ids(client, world, tmp_path, monkeypatch):
    from brickwork.web import admin_ops
    sub = tmp_path / 'broken'
    sub.mkdir()
    broken = make_pair(sub, rich=True, extra_dump={
        'part_mappings': [['3001', 'LD', '3001', 'True', 'True'], ['3023', 'LD', '3001', 'True', 'False']],
        'color_mappings': [['4', 'LD', '99999999999999999999', '["Red"]', 'True', 'True'], ['0', 'LD', '0', '["Black"]', 'True', 'True']],
    })
    monkeypatch.setattr(admin_ops, 'store4_paths', lambda: Paths(broken.parent))
    for name, count_text in (('catalogue', '1 parts, 1 colours'), ('catalogue-mappings', '1 parts and 1 colours carry an LDraw number')):
        response = client.get('/manage/' + name)
        assert response.status_code == 200
        soup = BeautifulSoup(response.get_data(as_text=True), 'html.parser')
        text = ' '.join(soup.get_text(' ').split())
        assert count_text in text
        box = soup.select_one('[data-ldraw-error]')
        assert box is not None and 'LDraw ids were skipped in this build:' in box.get_text() and 'out of range' in box.get_text()
