"""#523 Export page, slice 2 part A: the stateless GET flow for Wishlist (frames 76 and 77). Invented data.

Every step is a GET and the choices live in the query string, so the checks are of the rendered screens, the
download's bytes and the collection's row counts: an export leaves no state behind.
"""
import re

import pytest

from brickwork.core import export_page, wishlists
from tests.api2 import call, v2  # noqa: F401 (fixtures)
from tests.app4 import app4, client, coll, pair  # noqa: F401 (fixtures)


@pytest.fixture
def made(coll):
    """One live wishlist with a set wish and a part wish, made through core.wishlists."""
    part = coll.add_wish(coll.item('parts', '3001'), colour=coll.colour('4'), quantity=3)
    kit = coll.add_wish(coll.item('sets', '1000-2'), quantity=2)
    ident, _event = wishlists.save(coll.db, data={'name': 'Gifts'})
    wishlists.transfer(coll.db, [part, kit], ident)
    return ident


def totals(coll):
    return {table: coll.db.execute(f'SELECT count(*) FROM main.{table}').fetchone()[0] for table in ('wish', 'event')}


def api_file(v2, made, suffix):
    """The bytes the wishlist API really serves for this list (the API switched on by the `v2` fixture)."""
    response = call(v2, f'/wishlists/{made}/{suffix}')
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.data


def test_names_are_defaults_and_safe():
    assert export_page.default_name('wishlist', 'bricklink_xml', 'default', '2026-11-30') == 'wanted-2026-11-30.xml'
    assert export_page.default_name('wishlist', 'csv', 'default', '2026-11-30') == 'wanted-2026-11-30.csv'
    assert export_page.safe_name('../evil name.exe', 'bricklink_xml') == 'evil-name.xml'
    assert '/' not in export_page.safe_name('a/b\\c.xml', 'csv')
    assert export_page.safe_name('...', 'csv').endswith('.csv')
    with pytest.raises(ValueError):
        export_page.build(None, 'no-such-kind', 'default', 'bricklink_xml')
    with pytest.raises(ValueError):
        export_page.safe_name('ok', 'pdf')


def test_picker_lists_every_kind(client):
    page = client.get('/workbench/sync/export')
    assert page.status_code == 200
    assert page.headers['Cache-Control'] == 'no-store'
    text = page.get_data(as_text=True)
    assert 'data-screen="pick"' in text and 'data-export-step="1"' in text
    assert 'name="kind"' in text and 'action="/workbench/sync/export/go"' in text
    assert '>Next</button>' in text and '‹ Back' in text
    for key, info in export_page.KINDS.items():
        assert info['label'] in text
        assert f'value="{key}"' in text


def test_go_sends_a_kind_to_its_first_step(client, coll):
    page = client.get('/workbench/sync/export/go', query_string={'kind': 'wishlist'})
    assert page.status_code == 302
    assert page.location.endswith('/workbench/sync/export/wishlist')
    assert page.headers['Cache-Control'] == 'no-store'


def test_go_with_an_unknown_kind_shows_the_picker_again(client, coll):
    page = client.get('/workbench/sync/export/go', query_string={'kind': 'nope'})
    assert page.status_code == 400
    assert page.headers['Cache-Control'] == 'no-store'
    text = page.get_data(as_text=True)
    assert 'data-screen="pick"' in text and 'role="alert"' in text
    for key, info in export_page.KINDS.items():
        assert info['label'] in text and f'value="{key}"' in text


def test_choose_screen_lists_live_wishlists_counts_and_default_name(client, made):
    page = client.get('/workbench/sync/export/wishlist')
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert 'data-screen="choose"' in text and 'data-export-step="1"' in text
    assert 'Export · Wishlist' in text and 'What to export' in text and 'The format' in text
    assert 'Gifts' in text and '1 sets · 1 parts' in text
    assert 'BrickLink XML' in text and 'CSV' in text
    assert re.search(r'value="wanted-\d{4}-\d{2}-\d{2}\.xml"', text)
    assert 'About ' in text and ' KB' in text
    assert 'Preview what is included' in text and 'name="list"' in text and 'name="format"' in text and 'name="name"' in text


def test_the_file_bytes_match_the_wishlist_api(client, v2, made):
    xml = client.get('/workbench/sync/export/wishlist/file', query_string={'list': made, 'format': 'bricklink_xml'})
    assert xml.status_code == 200
    assert xml.data == api_file(v2, made, 'export.xml')
    assert xml.mimetype == 'application/xml' and 'attachment; filename=' in xml.headers['Content-Disposition']
    csv = client.get('/workbench/sync/export/wishlist/file', query_string={'list': made, 'format': 'csv'})
    assert csv.status_code == 200
    assert csv.data == api_file(v2, made, 'export.csv?kind=parts')
    assert csv.mimetype == 'text/csv'


def test_a_naughty_file_name_is_sanitized(client, made):
    page = client.get('/workbench/sync/export/wishlist/file',
                      query_string={'list': made, 'format': 'bricklink_xml', 'name': '../evil name.exe'})
    assert page.status_code == 200
    disposition = page.headers['Content-Disposition']
    assert '/' not in disposition and '\\' not in disposition and '.exe' not in disposition
    assert disposition == 'attachment; filename=evil-name.xml'


def test_preview_shows_the_first_rows_and_the_total(client, made):
    page = client.get('/workbench/sync/export/wishlist/preview', query_string={'list': made, 'format': 'bricklink_xml'})
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert 'data-screen="preview"' in text and 'data-export-step="3"' in text
    assert '2 items in all' in text
    assert '<th>Number</th><th>Name</th><th>Colour</th><th>Quantity</th>' in text
    assert '3001' in text and '1000-2' in text
    assert 'Make the file' in text and '‹ Back' in text


def test_preview_leaves_out_what_the_file_cannot_name_and_says_why(client, coll, made):
    mystery = coll.add_wish(coll.local('gear', 'Mystery thing'), quantity=1)
    wishlists.transfer(coll.db, [mystery], made)
    text = client.get('/workbench/sync/export/wishlist/preview',
                      query_string={'list': made, 'format': 'bricklink_xml'}).get_data(as_text=True)
    assert '2 items in all' in text                                       # the file still carries two
    assert '<td>Mystery thing</td>' not in text                            # not a row of the file
    assert 'data-export-omitted' in text and 'No BrickLink number' in text


def test_csv_preview_shows_only_the_parts_the_csv_carries(client, made):
    text = client.get('/workbench/sync/export/wishlist/preview',
                      query_string={'list': made, 'format': 'csv'}).get_data(as_text=True)
    assert '3001' in text and '1000-2' not in text                     # Rebrickable's parts CSV has no set rows


def test_a_bad_link_still_offers_the_live_wishlists(client, made):
    page = client.get('/workbench/sync/export/wishlist', query_string={'list': 'no-such-list'})
    assert page.status_code == 400
    text = page.get_data(as_text=True)
    assert 'role="alert"' in text and 'Gifts' in text and 'Add a wishlist' not in text


def test_archived_unknown_and_bad_format_are_refused_without_writing(client, coll, made):
    frozen = totals(coll)
    for path in ('', '/preview', '/result', '/file'):
        unknown = client.get('/workbench/sync/export/wishlist' + path, query_string={'list': 'no-such-list'})
        assert unknown.status_code == 400, path
    bad_format = client.get('/workbench/sync/export/wishlist', query_string={'list': made, 'format': 'pdf'})
    assert bad_format.status_code == 400
    assert 'role="alert"' in bad_format.get_data(as_text=True)
    assert totals(coll) == frozen                       # a refused export wrote nothing

    wishlists.save(coll.db, made, action='archive')
    frozen = totals(coll)
    for path in ('', '/preview', '/result', '/file'):
        refused = client.get('/workbench/sync/export/wishlist' + path, query_string={'list': made, 'format': 'csv'})
        assert refused.status_code == 400, path
    assert totals(coll) == frozen                       # not a single row was written


def test_result_page_says_nothing_changed_and_offers_the_download(client, made):
    page = client.get('/workbench/sync/export/wishlist/result',
                      query_string={'list': made, 'format': 'bricklink_xml', 'name': 'Gifts.xml'})
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert 'data-screen="result"' in text and 'data-export-step="5"' in text
    assert 'Finished ' in text
    assert 'Gifts.xml' in text and 'READY' in text
    assert '2 items from Gifts, as BrickLink XML. Nothing was changed in Brick Work.' in text
    assert '/workbench/sync/export/wishlist/file' in text and '>Download</a>' in text
    assert 'data-export-copy' in text and 'data-export-text' in text and '&lt;INVENTORY&gt;' in text
    assert 'it has no Undo' in text
    assert 'Export another' in text and 'Done' in text
    assert page.headers['Cache-Control'] == 'no-store'


def test_csv_result_has_no_copy_button(client, made):
    text = client.get('/workbench/sync/export/wishlist/result', query_string={'list': made, 'format': 'csv'}).get_data(as_text=True)
    assert 'as CSV.' in text and 'data-export-copy' not in text


def test_export_routes_need_login(app4, made):
    anonymous = app4.test_client()
    for path in ('/workbench/sync/export', '/workbench/sync/export/wishlist',
                 '/workbench/sync/export/wishlist/preview', '/workbench/sync/export/wishlist/result',
                 '/workbench/sync/export/wishlist/file'):
        assert anonymous.get(path).status_code in (301, 302, 401), path


def test_csv_preview_numbers_are_the_numbers_the_csv_writes(coll, made):
    odd = coll.local('part', 'Odd hinge', born_key='x1718c01')              # BrickLink-born, linked to a Rebrickable number
    coll.link(odd, 'dupupn0105c01', provider='rebrickable')
    wishlists.transfer(coll.db, [coll.add_wish(odd, colour=coll.colour('4'), quantity=1)], made)
    built = export_page.build(coll.db, 'wishlist', made, 'csv')
    written = [line.split(',')[0] for line in built['content'].decode('utf-8').splitlines()[1:]]
    assert [row['number'] for row in built['rows']] == written[:len(built['rows'])]
    assert 'dupupn0105c01' in written and 'x1718c01' not in [row['number'] for row in built['rows']]


def test_a_long_omitted_list_is_cut_after_twenty(client, coll, made):
    extra = [coll.add_wish(coll.local('gear', f'Mystery {n}'), quantity=1) for n in range(23)]
    wishlists.transfer(coll.db, extra, made)
    text = client.get('/workbench/sync/export/wishlist/preview',
                      query_string={'list': made, 'format': 'bricklink_xml'}).get_data(as_text=True)
    assert '23 left out' in text and 'and 3 more' in text
