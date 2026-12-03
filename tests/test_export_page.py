"""#523 Export page, slice 2 part A: the stateless GET flow for Wishlist (frames 76 and 77). Invented data.

Every step is a GET and the choices live in the query string, so the checks are of the rendered screens, the
download's bytes and the collection's row counts: an export changes nothing in the collection; a download records
only its receipt (#518).
"""
import csv
import io
import json
import re
import sqlite3

import pytest
from flask import url_for

from brickwork.core import collection_export, export_page, gaps, list_exports, order_exports, orders, planning, undo, valuation, wishlists
from tests.api2 import call, v2  # noqa: F401 (fixtures)
from tests.app4 import app4, client, coll, pair, world  # noqa: F401 (fixtures)
from tests.test_bw_orders_storage import inventory, line_of, saved


@pytest.fixture
def made(coll):
    """One live wishlist with a set wish and a part wish, made through core.wishlists."""
    part = coll.add_wish(coll.item('parts', '3001'), colour=coll.colour('4'), quantity=3)
    kit = coll.add_wish(coll.item('sets', '1000-2'), quantity=2)
    ident, _event = wishlists.save(coll.db, data={'name': 'Gifts'})
    wishlists.transfer(coll.db, [part, kit], ident)
    return ident


@pytest.fixture
def order(coll, world):
    """One saved order with a part line and a figure line, made through core.orders (the catalogue fixture places them)."""
    return saved(coll.db, inventory(line_of('P', '3001', colour=5, qty=3),
                                    line_of('M', 'syn-fig-0004', qty=2, condition='N')))[0]


def order_label(db, oid):
    return orders.get(db, oid)['bricklink_order_id'] or 'O-' + str(oid)


def totals(coll):
    return {table: coll.db.execute(f'SELECT count(*) FROM main.{table}').fetchone()[0] for table in ('wish', 'event')}


def csv_rows(text):
    return list(csv.reader(io.StringIO(text.lstrip('\ufeff'))))


def api_file(v2, made, suffix):
    """The bytes the wishlist API really serves for this list (the API switched on by the `v2` fixture)."""
    response = call(v2, f'/wishlists/{made}/{suffix}')
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.data


def test_names_are_defaults_and_safe():
    assert export_page.default_name('wishlist', 'bricklink_xml', 'default', '2026-11-30') == 'wanted-2026-11-30.xml'
    assert export_page.default_name('wishlist', 'csv', 'default', '2026-11-30') == 'wanted-2026-11-30.csv'
    assert export_page.default_name('database', 'sqlite', None, '2026-11-30') == 'brick-work-2026-11-30.sqlite'
    assert export_page.safe_name('../evil name.sqlite', 'sqlite', 'database') == 'evil-name.sqlite'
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
    assert 'data-screen="pick"' in text and 'data-export-step' not in text      # frame 76 draws no step bar
    assert 'name="kind"' in text and 'action="/workbench/sync/export/go"' in text
    assert 'Database file' in text and 'value="database"' in text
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
    assert 'data-screen="choose"' in text and 'data-export-step' not in text      # frame 76 draws no step bar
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


def test_database_file_is_a_sqlite_snapshot(client, coll):
    page = client.get('/workbench/sync/export/database/file')
    assert page.status_code == 200, page.get_data(as_text=True)
    assert page.data.startswith(b'SQLite format 3')
    assert page.mimetype == 'application/vnd.sqlite3'
    disposition = page.headers['Content-Disposition']
    assert disposition.startswith('attachment; filename=brick-work-') and disposition.endswith('.sqlite')
    assert page.headers['Cache-Control'] == 'no-store'


def test_database_file_never_carries_a_stored_key(client, coll):
    from brickwork.core import keys
    secret = 'BW-523-DO-NOT-EXPORT-9f4b2c'
    keys.save(coll.db, 'bricklink', dict(zip(
        ('consumer_key', 'consumer_secret', 'token_value', 'token_secret'),
        (secret, 'consumer-secret', 'token-value', 'token-secret'),
    )))
    coll.db.commit()
    page = client.get('/workbench/sync/export/database/file')
    assert page.status_code == 200, page.get_data(as_text=True)
    assert secret.encode() not in page.data


def test_database_choose_reads_only_a_summary(client, coll, monkeypatch):
    import brickwork.web.admin_ops as admin_ops

    def must_not_export():
        raise AssertionError('a screen must not build the database file')

    monkeypatch.setattr(admin_ops, 'tools_export', must_not_export)
    page = client.get('/workbench/sync/export/database')
    assert page.status_code == 200
    assert page.headers['Cache-Control'] == 'no-store'
    text = page.get_data(as_text=True)
    assert 'data-screen="choose"' in text and 'data-export-step="1"' in text       # frames 87 to 92 draw the step bar
    assert 'Export · Database file' in text
    assert '<dt>Sets and copies</dt>' in text and '<dt>Loose stock</dt>' in text
    assert '<dt>Everything else</dt><dd>included</dd>' in text
    assert 'Keys are not included.' in text
    assert 'About ' in text and ' MB' in text
    assert 'name="list"' not in text and '<table' not in text
    assert 'Preview what is included' in text


def test_database_preview_shows_facts_without_a_row_table(client, coll):
    coll.add_copy()
    page = client.get('/workbench/sync/export/database/preview')
    assert page.status_code == 200
    assert page.headers['Cache-Control'] == 'no-store'
    text = page.get_data(as_text=True)
    assert 'data-screen="preview"' in text and 'data-export-step="3"' in text
    copies = coll.db.execute('SELECT count(*) FROM main.copy').fetchone()[0]
    assert f'Sets and copies: {copies}' in text
    assert 'Loose stock:' in text and 'Everything else: included' in text
    assert 'Keys are not included.' in text
    assert '<th>Number</th>' not in text and 'data-export-omitted' not in text


def test_database_result_offers_the_download(client, coll):
    page = client.get('/workbench/sync/export/database/result')
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert 'data-screen="result"' in text and 'data-export-step="5"' in text
    assert 'as SQLite. Nothing was changed in Brick Work.' in text
    assert '/workbench/sync/export/database/file' in text and '>Download</a>' in text
    assert 'Keys are not included.' in text
    assert page.headers['Cache-Control'] == 'no-store'


def test_database_routes_need_login(app4, coll):
    anonymous = app4.test_client()
    for path in ('/workbench/sync/export/database', '/workbench/sync/export/database/preview',
                 '/workbench/sync/export/database/result', '/workbench/sync/export/database/file'):
        assert anonymous.get(path).status_code in (301, 302, 401), path


def test_picker_lists_the_insurance_report(client):
    page = client.get('/workbench/sync/export')
    text = page.get_data(as_text=True)
    assert export_page.KINDS['insurance']['label'] == 'Insurance report'
    assert 'Insurance report' in text and 'value="insurance"' in text


def test_insurance_default_name_and_formats():
    info = export_page.KINDS['insurance']
    assert info['formats'] == {'pdf': 'PDF', 'csv': 'CSV'}
    assert info['link_formats'] == ['pdf'] and info['choice_param'] is None
    assert export_page.default_name('insurance', 'csv', None, '2026-11-30') == 'insurance-2026-11-30.csv'
    assert export_page.safe_name('../Insurance 2026.csv', 'csv', 'insurance') == 'Insurance-2026.csv'


def test_insurance_csv_carries_the_report_columns_and_the_copy(client, coll):
    coll.add_copy()
    page = client.get('/workbench/sync/export/insurance/file', query_string={'format': 'csv'})
    assert page.status_code == 200, page.get_data(as_text=True)
    assert page.mimetype == 'text/csv' and page.headers['Cache-Control'] == 'no-store'
    assert 'attachment; filename=insurance-' in page.headers['Content-Disposition']
    rows = csv_rows(page.get_data(as_text=True))
    assert rows[0] == valuation.COLUMNS
    assert 'Price paid' in rows[0] and 'Price paid currency' in rows[0]
    number = valuation.report(coll.db)['rows'][0]['number']
    assert any(number in row for row in rows[1:])


def test_insurance_csv_without_price_keeps_only_the_other_columns(client, coll):
    coll.add_copy()
    page = client.get('/workbench/sync/export/insurance/file', query_string={'format': 'csv', 'price': '0'})
    assert page.status_code == 200, page.get_data(as_text=True)
    rows = csv_rows(page.get_data(as_text=True))
    assert rows[0] == [column for column in valuation.COLUMNS
                       if column not in ('Price paid', 'Price paid currency')]
    assert len(rows) > 1 and all(len(row) == len(rows[0]) for row in rows)


def test_insurance_pdf_file_redirects_to_the_print_page(client, coll, app4):
    with app4.test_request_context():
        expected = url_for('web.bw_insurance_report', print=1)
    page = client.get('/workbench/sync/export/insurance/file', query_string={'format': 'pdf'})
    assert page.status_code == 302
    assert page.location.endswith(expected)
    assert expected.endswith('/manage/insurance-report?print=1')
    assert page.headers['Cache-Control'] == 'no-store'


def test_insurance_choose_shows_what_is_included(client, coll):
    coll.add_copy()
    page = client.get('/workbench/sync/export/insurance')
    assert page.status_code == 200, page.get_data(as_text=True)
    assert page.headers['Cache-Control'] == 'no-store'
    text = page.get_data(as_text=True)
    assert 'What to include' in text and 'Sets and copies' in text
    assert 'Purchase price where known' in text and 'name="price" value="1" checked' in text
    assert 'Loose stock' in text and 'Minifigures' in text and 'not in the report yet' in text
    assert 'Values are used averages from BrickLink, not what you paid.' in text
    assert f"Currency: {valuation.report(coll.db)['header']['currency']}" in text
    assert 'Print or save as PDF' in text and '/manage/insurance-report?print=1' in text
    assert 'name="name"' not in text                             # a link format has no file to name
    unpriced = client.get('/workbench/sync/export/insurance', query_string={'price': '0'}).get_data(as_text=True)
    assert 'name="price" value="1" checked' not in unpriced
    csv_page = client.get('/workbench/sync/export/insurance', query_string={'format': 'csv'}).get_data(as_text=True)
    assert 'name="name"' in csv_page and re.search(r'value="insurance-\d{4}-\d{2}-\d{2}\.csv"', csv_page)


def test_database_and_insurance_choose_lay_out_two_cards_in_a_grid(client, coll):
    coll.add_copy()
    for kind, headings in (('database', ('1 · What to export', '2 · The file')),
                           ('insurance', ('1 · What to include', '2 · The report'))):
        page = client.get(f'/workbench/sync/export/{kind}')
        assert page.status_code == 200, page.get_data(as_text=True)
        text = page.get_data(as_text=True)
        grid = re.search(r'<div class="sr-grid si-grid">(.*?)</section>\s*</div>', text, re.S)
        assert grid, kind
        inside = grid.group(1)
        assert inside.count('<section class="sr-card si-card"') == 2, kind
        assert 'data-export-card="what"' in inside and 'data-export-card="format"' in inside
        for heading in headings:
            assert f'<h2>{heading}</h2>' in inside, (kind, heading)
        if kind == 'database':
            assert re.search(r'<p class="sr-info">.*Keys are not included\..*</p>', inside, re.S)


def test_insurance_csv_preview_shows_the_report_table(client, coll):
    coll.add_copy()
    page = client.get('/workbench/sync/export/insurance/preview', query_string={'format': 'csv'})
    assert page.status_code == 200, page.get_data(as_text=True)
    text = page.get_data(as_text=True)
    assert 'copies in all' in text
    assert '<th>Set number</th>' in text and '<th>Price paid</th>' in text
    assert 'data-export-step="3"' in text and 'Make the file' in text


def test_an_unknown_kind_shows_the_picker(client, coll):
    page = client.get('/workbench/sync/export/no-such-kind')
    assert page.status_code == 400
    text = page.get_data(as_text=True)
    assert 'data-screen="pick"' in text and 'Database file' in text and 'Insurance report' in text


def test_a_csv_of_a_sets_only_list_says_why_it_is_empty(client, coll):
    kit = coll.add_wish(coll.item('sets', '1000-2'), quantity=1)
    ident, _event = wishlists.save(coll.db, data={'name': 'Only sets'})
    wishlists.transfer(coll.db, [kit], ident)
    text = client.get('/workbench/sync/export/wishlist/preview', query_string={'list': ident, 'format': 'csv'}).get_data(as_text=True)
    assert '0 items in all' in text and 'A CSV carries parts only' in text
    assert 'Make the file' not in text


def _copy_part_lines(coll, copy_id):
    rows = coll.db.execute(
        '''SELECT cp.id, cp.item_id, cp.color_id, i.born_key
           FROM main.copy_part cp JOIN main.item i ON i.id=cp.item_id
           WHERE cp.copy_id=? AND cp.retired_at IS NULL AND cp.copy_figure_id IS NULL AND cp.is_spare=0
           ORDER BY cp.id''',
        (copy_id,),
    ).fetchall()
    assert rows
    return rows


def _mark_missing_line(coll, copy_id, *, missing, index=0):
    row = _copy_part_lines(coll, copy_id)[index]
    coll.db.execute('UPDATE main.copy_part SET quantity=MAX(quantity, ?), missing=? WHERE id=?', (missing, missing, row['id']))
    coll.db.commit()
    return row


def test_missing_choose_renders_two_cards_and_scope_controls(client, coll):
    c1 = coll.add_copy()
    _mark_missing_line(coll, c1, missing=3)
    page = client.get('/workbench/sync/export/missing')
    assert page.status_code == 200, page.get_data(as_text=True)
    assert page.headers['Cache-Control'] == 'no-store'
    text = page.get_data(as_text=True)
    assert 'data-screen="choose"' in text and 'data-export-step="1"' in text
    grid = re.search(r'<div class="sr-grid si-grid">(.*?)</section>\s*</div>', text, re.S)
    assert grid
    inside = grid.group(1)
    assert inside.count('<section class="sr-card si-card"') == 2
    assert 'data-export-card="what"' in inside and 'data-export-card="format"' in inside
    assert '<h2>1 · Which missing parts</h2>' in inside and '<h2>2 · The format</h2>' in inside
    assert 'name="scope" value="all" checked' in inside and '1 set · 3 parts' in inside
    assert 'name="scope" value="one"' in inside and 'name="copy"' in inside
    assert re.search(r'<input[^>]*disabled[^>]*>\s*<span>One storage', inside)
    assert 'not in the file yet' in inside
    assert re.search(r'<input type="checkbox" disabled data-export-loose-stock>\s*<span>Take the parts in loose stock off first', inside)   # follows the Repair setting, off by default
    assert '<dt>Lines</dt>' in inside and '<dt>Pieces</dt>' in inside
    assert re.search(r'value="missing-\d{4}-\d{2}-\d{2}\.csv"', inside)


def test_missing_all_xml_and_csv_match_planning_and_list_exports(client, coll):
    c1 = coll.add_copy()
    c2 = coll.add_copy()
    coll.add_copy()                                                      # complete copy: ignored by scope all
    _mark_missing_line(coll, c1, missing=3, index=0)
    _mark_missing_line(coll, c2, missing=2, index=-1)

    ids = [r['id'] for r in planning.ranking(coll.db)['rows'] if sum(i['missing'] for i in r['items'])]
    assert set(ids) == {c1, c2}
    xml_page = client.get('/workbench/sync/export/missing/file', query_string={'scope': 'all', 'format': 'bricklink_xml'})
    assert xml_page.status_code == 200
    assert xml_page.mimetype == 'application/xml'
    assert xml_page.data == planning.export(coll.db, ids)['xml']

    total = planning.repair_totals(coll.db, ids)
    named, skipped = gaps.named_lines(coll.db, total)
    raw = [dict(item_id=line['item_id'], color_id=line['color_id'],
                condition='new' if line['condition'] == 'N' else 'used',
                quantity=line['quantity'], _skipped=line in skipped) for line in named + skipped]
    expected_rows = list_exports._shown(coll.db, raw)
    for row in expected_rows:
        row['colour'] = row['color_name']
        if row.pop('_skipped', False):
            row['unresolved'] = True
    expected_rows.sort(key=lambda r: ((r['number_text'] or r['name'] or '').lower(), r['color_id'] or 0, r['condition']))

    csv_page = client.get('/workbench/sync/export/missing/file', query_string={'scope': 'all', 'format': 'csv'})
    assert csv_page.status_code == 200
    assert csv_page.mimetype == 'text/csv'
    assert csv_page.data == list_exports.to_csv('missing', expected_rows, secrets=()).encode('utf-8')


def test_missing_scope_one_exports_only_that_copy_and_refuses_bad_copy(client, coll):
    c1 = coll.add_copy()
    c2 = coll.add_copy()
    gapless = coll.add_copy()
    _mark_missing_line(coll, c1, missing=3, index=0)
    _mark_missing_line(coll, c2, missing=2, index=-1)

    one_xml = client.get('/workbench/sync/export/missing/file',
                         query_string={'scope': 'one', 'copy': c1, 'format': 'bricklink_xml'})
    assert one_xml.status_code == 200
    assert one_xml.data == planning.export(coll.db, [c1])['xml']
    assert b'<MINQTY>3</MINQTY>' in one_xml.data
    assert b'<MINQTY>2</MINQTY>' not in one_xml.data and b'<MINQTY>5</MINQTY>' not in one_xml.data

    one_csv = client.get('/workbench/sync/export/missing/file',
                         query_string={'scope': 'one', 'copy': c1, 'format': 'csv'})
    assert one_csv.status_code == 200
    rows = csv_rows(one_csv.get_data(as_text=True))
    assert len(rows) == 2
    assert rows[1][list(list_exports.MISSING).index('Quantity')] == '3'

    for bad_copy in (gapless, 'no-such-copy'):
        page = client.get('/workbench/sync/export/missing', query_string={'scope': 'one', 'copy': bad_copy})
        assert page.status_code == 400
        text = page.get_data(as_text=True)
        assert 'data-screen="choose"' in text and 'role="alert"' in text
        assert 'Choose a set with missing parts' in text
        file_page = client.get('/workbench/sync/export/missing/file', query_string={'scope': 'one', 'copy': bad_copy})
        assert file_page.status_code == 400


def test_missing_empty_collection_is_ok_and_shows_zero_lines(client, coll):
    choose = client.get('/workbench/sync/export/missing')
    assert choose.status_code == 200
    choose_text = choose.get_data(as_text=True)
    assert '0 sets · 0 parts' in choose_text
    assert '<dt>Lines</dt><dd class="mono">0</dd>' in choose_text
    assert '<dt>Pieces</dt><dd class="mono">0</dd>' in choose_text

    preview = client.get('/workbench/sync/export/missing/preview')
    assert preview.status_code == 200
    preview_text = preview.get_data(as_text=True)
    assert '0 items in all' in preview_text and 'data-export-empty' in preview_text

    csv_file = client.get('/workbench/sync/export/missing/file')
    assert csv_file.status_code == 200
    assert csv_rows(csv_file.get_data(as_text=True)) == [list(list_exports.MISSING)]


def test_missing_unmatched_part_is_in_csv_and_omitted_from_xml(client, coll):
    c1 = coll.add_copy()
    c2 = coll.add_copy()
    _mark_missing_line(coll, c1, missing=1)
    line2 = _mark_missing_line(coll, c2, missing=2)
    mystery = coll.local('part', 'Mystery brick')
    coll.db.execute('UPDATE main.copy_part SET item_id=? WHERE id=?', (mystery, line2['id']))
    coll.db.commit()

    csv_file = client.get('/workbench/sync/export/missing/file', query_string={'scope': 'all', 'format': 'csv'})
    assert csv_file.status_code == 200
    rows = csv_rows(csv_file.get_data(as_text=True))
    mystery_rows = [row for row in rows if 'Mystery brick' in row]
    assert len(mystery_rows) == 1
    assert mystery_rows[0][-1] == 'Not matched yet'

    xml_file = client.get('/workbench/sync/export/missing/file', query_string={'scope': 'all', 'format': 'bricklink_xml'})
    assert xml_file.status_code == 200
    assert b'<MINQTY>1</MINQTY>' in xml_file.data and b'Mystery brick' not in xml_file.data

    preview = client.get('/workbench/sync/export/missing/preview',
                         query_string={'scope': 'all', 'format': 'bricklink_xml'})
    assert preview.status_code == 200
    text = preview.get_data(as_text=True)
    assert 'data-export-omitted' in text and 'No BrickLink number' in text


def test_missing_result_page_shows_scope_and_copy_xml(client, coll):
    c1 = coll.add_copy()
    _mark_missing_line(coll, c1, missing=2)

    csv_res = client.get('/workbench/sync/export/missing/result', query_string={'scope': 'all', 'format': 'csv'})
    assert csv_res.status_code == 200
    assert '1 items from every set, as CSV. Nothing was changed in Brick Work.' in csv_res.get_data(as_text=True)

    xml_res = client.get('/workbench/sync/export/missing/result',
                         query_string={'scope': 'one', 'copy': c1, 'format': 'bricklink_xml'})
    assert xml_res.status_code == 200
    text = xml_res.get_data(as_text=True)
    assert 'data-export-copy' in text and '&lt;INVENTORY&gt;' in text


def test_orders_choices_and_default_names(coll, world, order):
    entries = export_page.choices(coll.db, 'orders')
    assert entries and entries[0]['id'] == order
    assert {'id', 'name', 'sets', 'parts'} <= set(entries[0])
    assert entries[0]['name'] == 'Order O-' + str(order)
    assert (entries[0]['sets'], entries[0]['parts']) == (2, 5)
    assert export_page.default_name('orders', 'csv', 'O-9', '2026-11-30') == 'order-O-9.csv'
    assert export_page.default_name('orders', 'bricklink_xml', 'O-9', '2026-11-30') == 'order-O-9.xml'
    assert export_page.default_name('orders', 'csv', 'runner', '2026-11-30') == 'part-runner-2026-11-30.csv'
    assert export_page.safe_name('../evil.csv', 'csv', 'orders') == 'evil.csv'


def test_orders_choose_renders_two_cards_the_picks_and_the_runner_copies(client, coll, world, order):
    page = client.get('/workbench/sync/export/orders', query_string={'order': order})
    assert page.status_code == 200, page.get_data(as_text=True)
    assert page.headers['Cache-Control'] == 'no-store'
    text = page.get_data(as_text=True)
    assert 'data-screen="choose"' in text and 'data-export-step="1"' in text
    assert 'Export · Part Runner and order files' in text
    grid = re.search(r'<div class="sr-grid si-grid">(.*?)</section>\s*</div>', text, re.S)
    assert grid
    inside = grid.group(1)
    assert inside.count('<section class="sr-card si-card"') == 2
    assert 'data-export-card="what"' in inside and 'data-export-card="format"' in inside
    assert '<h2>1 · Which one</h2>' in inside and '<h2>2 · The file</h2>' in inside   # frame 90
    assert f'name="order" value="{order}" checked' in inside and 'name="order" value="runner"' in inside
    assert '<select' not in inside                                 # one radio per order, as frame 90 draws it
    assert f'value="{order}"' in inside and 'Order O-' in inside and ' lines' in inside
    assert 'Part Runner list for chosen sets' in inside and 'name="order"' in inside
    assert 'name="copy"' not in inside                             # the tick list belongs to the runner pick
    assert 'BrickLink XML' in inside and 'CSV' in inside
    assert '<dt>Lines</dt>' in inside and '<dt>Pieces</dt>' in inside
    assert re.search(r'value="order-O-\d+\.csv"', inside)

    c1 = coll.add_copy()
    _mark_missing_line(coll, c1, missing=3)
    runner = client.get('/workbench/sync/export/orders', query_string={'pick': 'runner', 'copy': c1})
    assert runner.status_code == 200, runner.get_data(as_text=True)
    rtext = runner.get_data(as_text=True)
    assert f'name="copy" value="{c1}" checked' in rtext
    assert 'name="order" value="runner" checked' in rtext and f'name="order" value="{order}" checked' not in rtext
    by_order = client.get('/workbench/sync/export/orders', query_string={'order': 'runner', 'copy': c1})
    assert by_order.status_code == 200 and f'name="copy" value="{c1}" checked' in by_order.get_data(as_text=True)
    rgrid = re.search(r'<div class="sr-grid si-grid">(.*?)</section>\s*</div>', rtext, re.S)
    assert rgrid and 'value="csv"' in rgrid.group(1) and 'value="bricklink_xml"' not in rgrid.group(1)

    preview = client.get('/workbench/sync/export/orders/preview', query_string={'order': order, 'format': 'csv'})
    assert preview.status_code == 200
    assert f'order={order}' in preview.get_data(as_text=True) and 'pick=order' in preview.get_data(as_text=True)
    rpreview = client.get('/workbench/sync/export/orders/preview',
                          query_string={'pick': 'runner', 'copy': c1, 'format': 'csv'})
    assert rpreview.status_code == 200
    assert 'pick=runner' in rpreview.get_data(as_text=True) and f'copy={c1}' in rpreview.get_data(as_text=True)


def test_order_csv_bytes_are_the_lines_of_that_order_only(client, coll, world, order):
    other = saved(coll.db, inventory(line_of('M', 'syn-fig-0004', qty=1)))[0]
    expected = [r for r in order_exports.rows(coll.db, 'lines') if r['order_id'] == order]
    assert len(expected) == 2
    page = client.get('/workbench/sync/export/orders/file', query_string={'order': order, 'format': 'csv'})
    assert page.status_code == 200, page.get_data(as_text=True)
    assert page.mimetype == 'text/csv'
    assert page.data == order_exports.to_csv('lines', expected, secrets=()).encode('utf-8')
    assert ('O-' + str(other)).encode('utf-8') not in page.data


def test_order_xml_bytes_are_the_short_export(client, coll, world, order):
    result = orders.short_export(coll.db, order)
    page = client.get('/workbench/sync/export/orders/file',
                      query_string={'order': order, 'format': 'bricklink_xml'})
    assert page.status_code == 200, page.get_data(as_text=True)
    assert page.mimetype == 'application/xml'
    assert page.data == result['xml'].encode('utf-8')
    assert page.data.count(b'<ITEM>') == 2


def test_runner_csv_bytes_are_the_picker_list(client, coll, world, order):
    c1 = coll.add_copy()
    c2 = coll.add_copy()
    _mark_missing_line(coll, c1, missing=3)
    _mark_missing_line(coll, c2, missing=2)
    copies = [c1, c2]
    page = client.get('/workbench/sync/export/orders/file',
                      query_string={'pick': 'runner', 'copy': [c1, c2], 'format': 'csv'})
    assert page.status_code == 200, page.get_data(as_text=True)
    assert page.mimetype == 'text/csv'
    assert page.data == list_exports.to_csv('picker', list_exports.picker(coll.db, copies), secrets=()).encode('utf-8')


def test_orders_refuse_unknown_order_bad_pick_and_runner_without_copies(client, coll, world, order):
    frozen = totals(coll)
    for path in ('', '/preview', '/result', '/file'):
        page = client.get('/workbench/sync/export/orders' + path, query_string={'order': 'no-such-order'})
        assert page.status_code == 400, path
        if path != '/file':
            text = page.get_data(as_text=True)
            assert 'data-screen="choose"' in text and 'role="alert"' in text and 'Choose an order' in text
    bad_pick = client.get('/workbench/sync/export/orders', query_string={'order': order, 'pick': 'nope'})
    assert bad_pick.status_code == 400
    assert 'role="alert"' in bad_pick.get_data(as_text=True)
    for path in ('/preview', '/result', '/file'):
        page = client.get('/workbench/sync/export/orders' + path, query_string={'pick': 'runner'})
        assert page.status_code == 400, path
        if path != '/file':
            assert 'Choose at least one set' in page.get_data(as_text=True)
    choose = client.get('/workbench/sync/export/orders', query_string={'pick': 'runner'})
    assert choose.status_code == 200                               # an unticked runner is a valid choose screen
    text = choose.get_data(as_text=True)
    assert 'data-screen="choose"' in text and 'name="order" value="runner" checked' in text
    assert 'role="alert"' not in text and 'Choose at least one set' not in text
    assert totals(coll) == frozen                                  # a refused export wrote nothing


def test_orders_xml_runner_is_refused(client, coll, world, order):
    c1 = coll.add_copy()
    _mark_missing_line(coll, c1, missing=3)
    for path in ('', '/preview', '/result', '/file'):
        page = client.get('/workbench/sync/export/orders' + path,
                          query_string={'pick': 'runner', 'copy': c1, 'format': 'bricklink_xml'})
        assert page.status_code == 400, path
        if path == '/file':
            assert 'The part runner list is a CSV' in page.get_data(as_text=True)


def test_orders_download_name_and_result_line(client, coll, world, order):
    label = order_label(coll.db, order)
    page = client.get('/workbench/sync/export/orders/file', query_string={'order': order, 'format': 'csv'})
    assert page.status_code == 200
    assert page.headers['Content-Disposition'] == 'attachment; filename=order-' + label + '.csv'
    assert page.headers['Cache-Control'] == 'no-store'
    xml = client.get('/workbench/sync/export/orders/file', query_string={'order': order, 'format': 'bricklink_xml'})
    assert xml.headers['Content-Disposition'] == 'attachment; filename=order-' + label + '.xml'
    count = len([r for r in order_exports.rows(coll.db, 'lines') if r['order_id'] == order])
    result = client.get('/workbench/sync/export/orders/result', query_string={'order': order, 'format': 'csv'})
    assert result.status_code == 200
    assert f'{count} items from Order {label}, as CSV. Nothing was changed in Brick Work.' in result.get_data(as_text=True)

    c1 = coll.add_copy()
    _mark_missing_line(coll, c1, missing=2)
    runner = client.get('/workbench/sync/export/orders/result',
                        query_string={'pick': 'runner', 'copy': c1, 'format': 'csv'})
    assert runner.status_code == 200
    rtext = runner.get_data(as_text=True)
    assert 'items from Part Runner list, as CSV.' in rtext and 'part-runner-' in rtext


def test_insurance_preview_without_price_drops_paid_cells(client, coll, monkeypatch):
    coll.add_copy()
    orig_csv = valuation.report_csv

    def fake_csv(db, data=None, with_paid=True):
        rows = csv_rows(orig_csv(db, data))
        rows[1][rows[0].index('Price paid')] = '432.10'
        rows[1][rows[0].index('Price paid currency')] = 'ZZZ'
        out = io.StringIO(newline='')
        csv.writer(out).writerows(rows)
        return out.getvalue()

    monkeypatch.setattr(valuation, 'report_csv', fake_csv)
    built = export_page.summary(coll.db, 'insurance', None, 'csv', price=False)
    assert built['rows'] and all(len(row) == len(built['columns']) for row in built['rows'])
    assert 'Price paid' not in built['columns'] and 'Price paid currency' not in built['columns']

    page = client.get('/workbench/sync/export/insurance/preview', query_string={'format': 'csv', 'price': '0'})
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert '432.10' not in text and 'ZZZ' not in text
    headers = re.findall(r'<th>.*?</th>', text)
    assert len(headers) == len(built['columns'])
    body = re.search(r'<tbody>(.*?)</tbody>', text, re.S)
    assert body
    for tr in re.findall(r'<tr>(.*?)</tr>', body.group(1), re.S):
        assert len(re.findall(r'<td>.*?</td>', tr)) == len(built['columns'])


def test_choose_resets_auto_name_on_switch_and_keeps_hand_typed_name(client, coll, world, order):
    order_b = saved(coll.db, inventory(line_of('M', 'syn-fig-0004', qty=1)))[0]
    label_a = order_label(coll.db, order)
    label_b = order_label(coll.db, order_b)

    switched = client.get('/workbench/sync/export/orders', query_string={
        'order': order_b,
        'name': f'order-{label_a}.csv',
        'auto_name': f'order-{label_a}.csv',
    })
    assert switched.status_code == 200
    stext = switched.get_data(as_text=True)
    assert f'name="name" value="order-{label_b}.csv"' in stext
    assert f'name="auto_name" value="order-{label_b}.csv"' in stext

    kept = client.get('/workbench/sync/export/orders', query_string={
        'order': order_b,
        'name': 'my-custom.csv',
        'auto_name': f'order-{label_a}.csv',
    })
    assert kept.status_code == 200
    ktext = kept.get_data(as_text=True)
    assert 'name="name" value="my-custom.csv"' in ktext
    assert f'name="auto_name" value="order-{label_b}.csv"' in ktext

    c1 = coll.add_copy()
    _mark_missing_line(coll, c1, missing=1)
    to_runner = client.get('/workbench/sync/export/orders', query_string={
        'pick': 'runner',
        'copy': c1,
        'name': f'order-{label_a}.csv',
        'auto_name': f'order-{label_a}.csv',
    })
    assert to_runner.status_code == 200
    rtext = to_runner.get_data(as_text=True)
    assert re.search(r'name="name" value="part-runner-\d{4}-\d{2}-\d{2}\.csv"', rtext)
    assert re.search(r'name="auto_name" value="part-runner-\d{4}-\d{2}-\d{2}\.csv"', rtext)

    to_runner_no_copies = client.get('/workbench/sync/export/orders', query_string={
        'order': 'runner',
        'name': f'order-{label_a}.csv',
        'auto_name': f'order-{label_a}.csv',
    })
    assert to_runner_no_copies.status_code == 200
    btext = to_runner_no_copies.get_data(as_text=True)
    assert re.search(r'name="name" value="part-runner-\d{4}-\d{2}-\d{2}\.csv"', btext)
    assert re.search(r'name="auto_name" value="part-runner-\d{4}-\d{2}-\d{2}\.csv"', btext)


def test_orders_without_saved_orders_preview_button_and_empty_xml(client, coll):
    choose_empty = client.get('/workbench/sync/export/orders')
    assert choose_empty.status_code == 200
    empty_text = choose_empty.get_data(as_text=True)
    assert re.search(r'<button[^>]*disabled[^>]*>Preview what is included</button>', empty_text)
    assert 'name="order" value="runner" checked' in empty_text and 'order=None' not in empty_text

    choose_runner_pick = client.get('/workbench/sync/export/orders', query_string={'pick': 'runner'})
    assert choose_runner_pick.status_code == 200
    pick_text = choose_runner_pick.get_data(as_text=True)
    assert re.search(r'<button[^>]*disabled[^>]*>Preview what is included</button>', pick_text)
    assert 'role="alert"' not in pick_text and 'Choose at least one set' not in pick_text

    refused = client.get('/workbench/sync/export/orders/file', query_string={'pick': 'runner'})
    assert refused.status_code == 400 and 'Choose at least one set' in refused.get_data(as_text=True)
    xml_empty = client.get('/workbench/sync/export/orders/file',
                           query_string={'pick': 'order', 'format': 'bricklink_xml'})
    assert xml_empty.status_code == 200
    assert xml_empty.mimetype == 'application/xml'
    assert xml_empty.data == b'<INVENTORY />'

    c1 = coll.add_copy()
    _mark_missing_line(coll, c1, missing=2)
    choose_runner = client.get('/workbench/sync/export/orders', query_string={'copy': c1})
    assert choose_runner.status_code == 200
    runner_text = choose_runner.get_data(as_text=True)
    assert not re.search(r'<button[^>]*disabled[^>]*>Preview what is included</button>', runner_text)
    assert '>Preview what is included</button>' in runner_text


def test_orders_with_no_saved_orders_choose_the_runner_and_offer_gap_copies(client, coll):
    copy = coll.add_copy()
    _mark_missing_line(coll, copy, missing=4)

    page = client.get('/workbench/sync/export/orders')
    assert page.status_code == 200, page.get_data(as_text=True)
    text = page.get_data(as_text=True)
    assert 'data-screen="choose"' in text and 'name="order" value="runner" checked' in text
    assert 'Part Runner list for chosen sets' in text
    assert f'name="copy" value="{copy}"' in text
    assert 'order=None' not in text and 'role="alert"' not in text


def test_orders_xml_preview_with_multiple_documents_matches_xml(client, coll, world, order):
    doc1 = coll.db.execute('SELECT id FROM main.order_document WHERE order_id=?', (order,)).fetchone()['id']
    doc2 = orders.import_document(
        coll.db, 'xml', inventory(line_of('P', '3001', colour=5, qty=4)), choice=order,
    )['document_id']
    orders.phase(coll.db, order, doc2, 'review')
    orders.phase(coll.db, order, doc2, 'save')

    mystery = coll.local('part', 'Mystery brick')
    coll.db.execute('UPDATE main.order_line SET item_id=? WHERE document_id=? AND line_no=1', (mystery, doc1))
    coll.db.commit()

    built = export_page.build(coll.db, 'orders', order, 'bricklink_xml')
    item_count = built['content'].count(b'<ITEM>')
    minqtys = [int(m) for m in re.findall(rb'<MINQTY>(\d+)</MINQTY>', built['content'])]
    assert item_count == 2
    assert built['count'] == item_count
    assert len(built['rows']) == item_count
    assert built['pieces'] == sum(minqtys)

    preview = client.get('/workbench/sync/export/orders/preview',
                         query_string={'order': order, 'format': 'bricklink_xml'})
    assert preview.status_code == 200
    text = preview.get_data(as_text=True)
    assert f'{item_count} items in all' in text
    assert 'data-export-omitted' in text and 'No BrickLink number' in text


def test_database_bad_format_returns_400_without_blank_facts(client, coll):
    page = client.get('/workbench/sync/export/database', query_string={'format': 'nope'})
    assert page.status_code == 400
    text = page.get_data(as_text=True)
    assert 'role="alert"' in text
    assert 'About  MB' not in text
    assert '<dt>Size</dt>' not in text and '<dt>Sets and copies</dt>' not in text


def test_insurance_pdf_without_price_hides_what_you_paid(client, coll):
    coll.add_copy()
    choose = client.get('/workbench/sync/export/insurance', query_string={'price': '0'}).get_data(as_text=True)
    assert '/manage/insurance-report?print=1&amp;price=0' in choose
    page = client.get('/workbench/sync/export/insurance/file', query_string={'format': 'pdf', 'price': '0'})
    assert page.status_code == 302 and page.location.endswith('/manage/insurance-report?print=1&price=0')
    hidden = client.get('/manage/insurance-report', query_string={'print': '1', 'price': '0'}).get_data(as_text=True)
    assert 'Total paid' not in hidden and 'Price paid' not in hidden and 'br-paid' not in hidden
    assert 'colspan="7"' in hidden
    shown = client.get('/manage/insurance-report', query_string={'print': '1'}).get_data(as_text=True)
    assert 'Total paid' in shown and 'Price paid' in shown and 'colspan="8"' in shown


def test_database_card_names_token_digests(client, coll):
    text = client.get('/workbench/sync/export/database').get_data(as_text=True)
    assert 'never a key or a password; API tokens only as one-way digests.' in text


def test_database_choose_with_no_catalogue_shows_its_facts(client, coll, tmp_path, monkeypatch):
    import sqlite3
    from brickwork.web import admin_ops

    bare = tmp_path / 'collection.sqlite'
    snapshot = sqlite3.connect(bare)
    try:
        coll.db.backup(snapshot)                              # a whole collection, with no catalogue beside it
    finally:
        snapshot.close()
    monkeypatch.setattr(admin_ops, 'brickwork_path', lambda: bare)

    page = client.get('/workbench/sync/export/database')
    assert page.status_code == 200, page.get_data(as_text=True)
    text = page.get_data(as_text=True)
    assert 'data-screen="choose"' in text and 'Export · Database file' in text
    assert '<dt>Sets and copies</dt>' in text and '<dt>Loose stock</dt>' in text
    assert 'Everything else' in text and 'Keys are not included.' in text


def test_print_page_csv_with_price_off_has_no_paid_columns(client, coll):
    coll.add_copy()
    page = client.get('/manage/insurance-report', query_string={'print': '1', 'price': '0'})
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert 'Download CSV' in text and 'href="/manage/insurance-report.csv?price=0"' in text
    assert 'Totals count the' not in text and 'Price paid' not in text

    csv_page = client.get('/manage/insurance-report.csv', query_string={'price': '0'})
    assert csv_page.status_code == 200
    rows = csv_rows(csv_page.get_data(as_text=True))
    assert rows[0] == [column for column in valuation.COLUMNS
                       if column not in ('Price paid', 'Price paid currency')]
    assert all(len(row) == len(rows[0]) for row in rows)

    plain = client.get('/manage/insurance-report.csv')
    assert 'Price paid' in csv_rows(plain.get_data(as_text=True))[0]
    assert 'Totals count the' in client.get('/manage/insurance-report', query_string={'print': '1'}).get_data(as_text=True)


def test_missing_loose_stock_tick_follows_the_repair_setting(client, coll):
    from brickwork.core import price_settings
    c1 = coll.add_copy()
    _mark_missing_line(coll, c1, missing=2)
    off = client.get('/workbench/sync/export/missing').get_data(as_text=True)
    assert 'disabled data-export-loose-stock' in off and 'checked disabled data-export-loose-stock' not in off
    assert 'set under Repair settings' in off and '/planning/complete-sets' in off
    price_settings.save(coll.db, {'repair_use_loose_stock': True})
    coll.db.commit()
    on = client.get('/workbench/sync/export/missing').get_data(as_text=True)
    assert 'checked disabled data-export-loose-stock' in on


def test_insurance_without_price_keeps_paid_amounts_out_of_the_remarks():
    row = dict(paid_reason='no_rate', paid_original=dict(currency='USD', amount='100'), paid=None,
               worth_reason=None, worth=dict(converted=False), worth_stale=False, worth_discount_pct=0)
    assert 'USD 100' in valuation._remarks(row)
    assert valuation._remarks(row, with_paid=False) == ''
    converted = dict(row, paid_reason=None, paid=dict(converted=True, original=dict(currency='USD', amount='25.00'),
                                                       rate='0.8000', rate_as_of='2026-10-20'))
    assert 'Paid USD 25.00' in valuation._remarks(converted) and 'Paid' not in valuation._remarks(converted, with_paid=False)


def test_orders_runner_with_no_copies_cannot_preview_while_orders_exist(client, coll, world, order):
    text = client.get('/workbench/sync/export/orders', query_string={'pick': 'runner'}).get_data(as_text=True)
    button = re.search(r'<button class="bk-btn bk-outline" type="submit"([^>]*)>Preview what is included', text)
    assert button and 'disabled' in button.group(1)
    chosen = client.get('/workbench/sync/export/orders', query_string={'order': order}).get_data(as_text=True)
    button = re.search(r'<button class="bk-btn bk-outline" type="submit"([^>]*)>Preview what is included', chosen)
    assert button and 'disabled' not in button.group(1)


def test_missing_links_never_carry_copy_none(client, coll):
    coll.add_copy()                                               # no gaps: no copy to choose, so choice is None
    assert export_page.choices(coll.db, 'missing') == []
    text = client.get('/workbench/sync/export/missing/preview', query_string={'scope': 'all', 'format': 'csv'}).get_data(as_text=True)
    assert 'copy=None' not in text and 'copy=' not in text


def core_file_bytes(content):
    """The core writes CSVs as text and BrickLink XML as bytes; downloads are always bytes."""
    return content.encode('utf-8') if isinstance(content, str) else content


def test_own_csv_choose_shows_the_tables_counts_and_the_wishes_link(client, coll, monkeypatch):
    original = export_page.choices
    wish_count = len(original(coll.db, 'wishlist'))               # the real count, before the table swap
    tables = [dict(id='part', name='Loose stock', count=1, unit='part'),
              dict(id='set', name='Sets and copies', count=2, unit='copy'),
              dict(id='minifigure', name='Minifigures', count=3, unit='figure')]

    def with_tables(db, kind):
        return tables if kind == 'own_csv' else original(db, kind)

    monkeypatch.setattr(export_page, 'choices', with_tables)
    page = client.get('/workbench/sync/export/own_csv')
    assert page.status_code == 200, page.get_data(as_text=True)
    text = page.get_data(as_text=True)
    assert 'data-screen="choose"' in text and 'data-export-step="1"' in text
    grid = re.search(r'<div class="sr-grid si-grid">(.*?)</section>\s*</div>', text, re.S)
    assert grid
    inside = grid.group(1)
    assert inside.count('<section class="sr-card si-card"') == 2
    assert 'data-export-card="what"' in inside and 'data-export-card="format"' in inside
    assert '<h2>1 · Which table</h2>' in inside and '<h2>2 · The file</h2>' in inside
    for value, label in (('part', 'Loose stock'), ('set', 'Sets and copies'), ('minifigure', 'Minifigures')):
        assert f'name="table" value="{value}"' in inside and label in inside
    assert 'name="table" value="part" checked' in inside
    assert '1 part' in inside and '2 copies' in inside and '3 figures' in inside
    assert '1 parts' not in inside and '2 copys' not in inside
    assert 'href="/workbench/sync/export/wishlist"' in text
    unit = 'list' if wish_count == 1 else 'lists'
    assert 'Wishes' in text and 'in Wishlist' in text and f'{wish_count} {unit}' in text
    assert 'Brick Work’s own columns.' in inside and 'name="format" value="csv" checked' in inside
    assert re.search(r'name="name" value="loose-stock-\d{4}-\d{2}-\d{2}\.csv"', inside)
    assert '<dt>Rows</dt>' in inside and '<dt>Size</dt>' in inside and 'About ' in inside


@pytest.mark.parametrize('table,stem', [('part', 'loose-stock'), ('set', 'sets'), ('minifigure', 'minifigures')])
def test_own_csv_file_is_the_core_csv_with_a_table_name(client, coll, table, stem):
    expected = collection_export.to_csv(coll.db, table)['content'].encode('utf-8')
    page = client.get('/workbench/sync/export/own_csv/file', query_string={'table': table})
    assert page.status_code == 200, page.get_data(as_text=True)
    assert page.data == expected and page.mimetype == 'text/csv'
    assert page.headers['Cache-Control'] == 'no-store'
    assert re.fullmatch(r'attachment; filename=' + stem + r'-\d{4}-\d{2}-\d{2}\.csv',
                        page.headers['Content-Disposition'])
    choose = client.get('/workbench/sync/export/own_csv', query_string={'table': table}).get_data(as_text=True)
    assert f'name="table" value="{table}" checked' in choose
    assert re.search(r'value="' + stem + r'-\d{4}-\d{2}-\d{2}\.csv"', choose)


def test_own_csv_preview_shows_the_core_header_and_rows(client, coll, monkeypatch):
    original = collection_export.to_csv

    def with_a_row(db, kind, ids=None):
        result = original(db, kind, ids)
        stream = io.StringIO(newline='')
        csv.writer(stream).writerow(['part', '3001', 'Brick', 'Blue', '4', '2'] + [''] * 11)
        result['content'] += stream.getvalue()
        result['rows'] += 1
        return result

    monkeypatch.setattr(collection_export, 'to_csv', with_a_row)
    page = client.get('/workbench/sync/export/own_csv/preview', query_string={'table': 'part'})
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert 'data-export-step="3"' in text and ' in all' in text
    assert '<th>Kind</th>' in text and '<th>Item number</th>' in text and '<th>Quantity</th>' in text
    assert '<td>part</td>' in text and '<td>3001</td>' in text


def test_formats_choose_locks_brickset_and_the_combined_file(client, coll):
    page = client.get('/workbench/sync/export/formats')
    assert page.status_code == 200, page.get_data(as_text=True)
    text = page.get_data(as_text=True)
    assert 'data-screen="choose"' in text and 'data-export-step="1"' in text
    grid = re.search(r'<div class="sr-grid si-grid">(.*?)</section>\s*</div>', text, re.S)
    assert grid
    inside = grid.group(1)
    assert inside.count('<section class="sr-card si-card"') == 2
    assert '<h2>1 · What to export</h2>' in inside
    assert '<h2>2 · Another tool’s format</h2>' in inside
    for value, label in (('set', 'Sets owned'), ('minifigure', 'Minifigures'), ('part', 'Loose stock')):
        assert f'name="table" value="{value}"' in inside and label in inside
    assert 'name="table" value="set" checked' in inside
    assert re.search(r'<input[^>]*disabled[^>]*>\s*<span>Several in one file', inside)
    assert 'not built yet' in inside
    assert 'href="/workbench/sync/export/wishlist"' in text
    assert 'Sets wanted' in text and 'in Wishlist' in text
    assert 'name="format" value="rebrickable_csv" checked' in inside
    assert 'name="format" value="bricklink_xml"' in inside
    assert 'Brickset CSV' in inside and 'aria-disabled="true"' in inside
    assert 'title="Not built yet (#824)"' in inside and 'name="format" value="brickset_csv"' not in inside
    assert 'Unverified' not in text and 'Brickset’s import columns' not in text
    assert '<dt>Rows</dt>' in inside and '<dt>Left out</dt><dd>notes, storage, checks</dd>' in inside
    assert re.search(r'value="sets-rebrickable-\d{4}-\d{2}-\d{2}\.csv"', inside)


def test_formats_files_are_the_core_outputs(client, coll):
    csv_page = client.get('/workbench/sync/export/formats/file',
                          query_string={'table': 'set', 'format': 'rebrickable_csv'})
    assert csv_page.status_code == 200, csv_page.get_data(as_text=True)
    assert csv_page.data == core_file_bytes(collection_export.to_rebrickable_csv(coll.db, 'set')['content'])
    assert csv_page.mimetype == 'text/csv'
    assert re.search(r'filename=sets-rebrickable-\d{4}-\d{2}-\d{2}\.csv', csv_page.headers['Content-Disposition'])

    xml_page = client.get('/workbench/sync/export/formats/file',
                          query_string={'table': 'set', 'format': 'bricklink_xml'})
    assert xml_page.status_code == 200, xml_page.get_data(as_text=True)
    assert xml_page.data == core_file_bytes(collection_export.to_xml(coll.db, 'set')['content'])
    assert xml_page.mimetype == 'application/xml'
    assert re.search(r'filename=sets-bricklink-\d{4}-\d{2}-\d{2}\.xml', xml_page.headers['Content-Disposition'])


def test_formats_xml_preview_has_one_row_per_item(client, coll, monkeypatch):
    original = collection_export.to_xml

    def with_an_item(db, kind, ids=None):
        result = original(db, kind, ids)
        result['content'] = ('<INVENTORY><ITEM><ITEMTYPE>P</ITEMTYPE><ITEMID>3001</ITEMID>'
                             '<COLOR>5</COLOR><QTY>2</QTY><CONDITION>N</CONDITION></ITEM></INVENTORY>')
        result['rows'] = 1
        return result

    monkeypatch.setattr(collection_export, 'to_xml', with_an_item)
    text = client.get('/workbench/sync/export/formats/preview',
                      query_string={'table': 'set', 'format': 'bricklink_xml'}).get_data(as_text=True)
    assert 'data-export-step="3"' in text and ' in all' in text
    assert '<th>ITEMTYPE</th>' in text and '<th>ITEMID</th>' in text
    assert '<td>3001</td>' in text
    built = export_page.build(coll.db, 'formats', 'set', 'bricklink_xml')
    assert built['content'].count(b'<ITEM>') == len(built['rows'])


def test_formats_skipped_rows_are_facts_and_are_listed_on_preview(client, coll, monkeypatch):
    original = collection_export.to_rebrickable_csv

    def with_a_skipped_part(db, kind, ids=None):
        result = original(db, kind, ids)
        if kind == 'part':
            result['skipped'].append({'name': 'Mystery brick', 'why': 'no Rebrickable colour'})
        return result

    monkeypatch.setattr(collection_export, 'to_rebrickable_csv', with_a_skipped_part)
    query = {'table': 'part', 'format': 'rebrickable_csv'}
    choose = client.get('/workbench/sync/export/formats', query_string=query).get_data(as_text=True)
    assert '<dt>Not written</dt><dd>1 row</dd>' in choose
    preview = client.get('/workbench/sync/export/formats/preview', query_string=query).get_data(as_text=True)
    assert 'data-export-omitted' in preview and '1 row not written' in preview
    assert 'Mystery brick' in preview and 'No Rebrickable colour' in preview


def test_new_kinds_refuse_a_bad_table_and_brickset_csv(client, coll):
    frozen = totals(coll)
    for kind in ('own_csv', 'formats'):
        for path in ('', '/preview', '/result', '/file'):
            page = client.get(f'/workbench/sync/export/{kind}{path}', query_string={'table': 'nope'})
            assert page.status_code == 400, (kind, path)
            if path != '/file':
                assert 'Choose what to export' in page.get_data(as_text=True)
    bad = client.get('/workbench/sync/export/formats', query_string={'format': 'brickset_csv'})
    assert bad.status_code == 400
    assert 'role="alert"' in bad.get_data(as_text=True)
    assert 'name="format" value="brickset_csv"' not in bad.get_data(as_text=True)
    assert totals(coll) == frozen


def test_new_kind_file_routes_work_in_a_read_only_instance(client, coll, monkeypatch):
    monkeypatch.setenv('BW_READ_ONLY', '1')
    snapshot = {table: coll.db.execute(f'SELECT count(*) FROM main.{table}').fetchone()[0]
                for table in ('wish', 'event', 'stock', 'copy')}
    routes = (('own_csv', {'table': 'part'}),
              ('formats', {'table': 'set', 'format': 'rebrickable_csv'}),
              ('formats', {'table': 'part', 'format': 'bricklink_xml'}))
    for kind, query in routes:
        page = client.get(f'/workbench/sync/export/{kind}/file', query_string=query)
        assert page.status_code == 200, (kind, query, page.get_data(as_text=True))
    assert {table: coll.db.execute(f'SELECT count(*) FROM main.{table}').fetchone()[0]
            for table in snapshot} == snapshot


def test_picker_lists_both_new_kinds_after_the_orders(client):
    text = client.get('/workbench/sync/export').get_data(as_text=True)
    order = [key for key in re.findall(r'data-export-kind="([^"]+)"', text)]
    assert order.index('own_csv') > order.index('orders')
    assert order.index('formats') > order.index('own_csv')
    assert 'Brick Work CSV' in text and 'Collection in another format' in text
    assert 'One table in Brick Work’s own columns.' in text
    assert 'Take your collection to another tool.' in text


def test_formats_xml_preview_names_the_tag_the_file_carries():
    columns, rows = export_page._xml_preview(b'<INVENTORY><ITEM><ITEMTYPE>S</ITEMTYPE><ITEMID>1000-1</ITEMID>'
                                             b'<MINQTY>2</MINQTY></ITEM></INVENTORY>')
    assert columns == ['ITEMTYPE', 'ITEMID', 'MINQTY'] and rows == [['S', '1000-1', '2']]


def test_formats_sets_owned_counts_sets_not_copies(client, coll):
    first = coll.add_copy()
    coll.add_copy(item_id=coll.sql('SELECT item_id FROM copy WHERE id=?', (first,)).fetchone()[0])
    choices = {c['id']: c['count'] for c in export_page.choices(coll.db, 'formats')}
    own = {c['id']: c['count'] for c in export_page.choices(coll.db, 'own_csv')}
    assert own['set'] - choices['set'] == 1


def test_formats_note_names_bricklink_xml_as_a_wanted_list(client, coll):
    text = client.get('/workbench/sync/export/formats').get_data(as_text=True)
    assert 'BrickLink opens it as a wanted list' in text and 'those sites read' not in text


def test_file_download_records_one_export_receipt_and_is_not_undoable(client, coll, made):
    before = coll.db.execute("SELECT count(*) FROM main.event WHERE entity_kind='export'").fetchone()[0]
    page = client.get('/workbench/sync/export/wishlist/file', query_string={'list': made, 'format': 'csv'})
    assert page.status_code == 200
    rows = coll.db.execute(
        "SELECT id, entity_kind, entity_id, field, new_value FROM main.event WHERE entity_kind='export' ORDER BY id"
    ).fetchall()
    assert len(rows) == before + 1
    row = rows[-1]
    assert (row['entity_kind'], row['entity_id'], row['field']) == ('export', 'wishlist', 'receipt')
    assert json.loads(row['new_value']) == {'format': 'csv'}
    assert (row['entity_kind'], row['field']) not in undo.REGISTRY


def test_head_cross_site_and_bad_format_record_no_export_event(client, coll, made):
    count = lambda: coll.db.execute("SELECT count(*) FROM main.event WHERE entity_kind='export'").fetchone()[0]
    before = count()
    query = {'list': made, 'format': 'csv'}
    assert client.head('/workbench/sync/export/wishlist/file', query_string=query).status_code == 200
    assert client.get('/workbench/sync/export/wishlist/file', query_string=query, headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 200
    assert client.get('/workbench/sync/export/wishlist/file', query_string={'list': made, 'format': 'nope'}).status_code == 400
    assert count() == before


def test_failed_build_and_link_redirect_record_no_export_event(client, coll, made):
    coll.add_copy()
    frozen = totals(coll)
    assert client.get('/workbench/sync/export/wishlist/file', query_string={'list': 'no-such-list'}).status_code == 400
    assert client.get('/workbench/sync/export/no-such-kind/file').status_code == 400
    assert client.get('/workbench/sync/export/insurance/file', query_string={'format': 'pdf'}).status_code == 302
    assert totals(coll) == frozen


def test_audit_write_failure_still_returns_the_file(client, coll, made, monkeypatch, caplog):
    from brickwork.core import admin

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError('attempt to write a readonly database')

    monkeypatch.setattr(admin, 'audit', fail)
    page = client.get('/workbench/sync/export/wishlist/file', query_string={'list': made, 'format': 'csv'})
    assert page.status_code == 200
    assert page.mimetype == 'text/csv'
    assert 'Failed to record export receipt' in caplog.text


def _choose_marks(page):
    """What the choose screen shows of the format and the name: the checked format, the Name and the auto name."""
    text = page.get_data(as_text=True)
    return tuple(getattr(re.search(pattern, text), 'group', lambda _n: None)(1) for pattern in (
        r'<input type="radio" name="format" value="([^"]*)" checked',
        r'name="name" value="([^"]*)"',
        r'name="auto_name" value="([^"]*)"'))


@pytest.mark.parametrize('kind', ['wishlist', 'database', 'insurance', 'missing', 'orders', 'own_csv', 'formats', 'complete'])
@pytest.mark.parametrize('typed', [{}, {'name': 'mine.txt', 'auto_name': 'other.txt'}])
def test_a_bad_link_and_the_choose_state_agree_on_format_and_name(client, coll, made, kind, typed):
    extra = {'list': made} if kind == 'wishlist' else {}
    path = '/workbench/sync/export/' + kind
    chosen = client.get(path, query_string={**extra, **typed})
    assert chosen.status_code == 200
    marks = _choose_marks(chosen)                            # every mark is found, so the comparison below compares something
    assert marks[0] is not None
    assert marks[0] in export_page.KINDS[kind]['link_formats'] or None not in marks
    for fmt in export_page.KINDS[kind]['formats']:
        explicit = client.get(path, query_string={**extra, **typed, 'format': fmt})
        assert explicit.status_code == 200
        assert kind == 'orders' or _choose_marks(explicit)[0] == fmt    # the runner offers only CSV
    bad = client.get(path, query_string={**extra, **typed, 'format': 'no-such-format'})
    assert bad.status_code == 400
    assert _choose_marks(bad) == _choose_marks(chosen)       # a bad format falls back to the first one, name and all
    if typed and _choose_marks(chosen)[0] not in export_page.KINDS[kind]['link_formats']:
        assert _choose_marks(bad)[1] == 'mine.txt'          # a hand-typed name survives on both screens


def test_summary_reads_in_one_snapshot_1210(coll, monkeypatch):
    """#1210: `summary` called `build` outside a transaction, so lines and totals could come from two states."""
    seen = []
    monkeypatch.setattr(export_page, 'build', lambda db, *a, **k: seen.append(db.in_transaction) or dict(rows=[], count=0, omitted=[]))
    export_page.summary(coll.db, 'insurance', None, 'csv')
    assert seen == [True] and not coll.db.in_transaction


def test_the_file_download_reads_in_one_snapshot_1210(client, coll, monkeypatch):
    from brickwork.web import export_page as web_export
    seen = []
    real = web_export.service.build
    monkeypatch.setattr(web_export.service, 'build', lambda db, *a, **k: seen.append(db.in_transaction) or real(db, *a, **k))
    made, _ = wishlists.save(coll.db, data={'name': 'Snap'})
    assert client.get('/workbench/sync/export/wishlist/file', query_string={'list': made, 'format': 'csv'}).status_code == 200
    assert seen == [True]
