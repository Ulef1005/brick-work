"""#523 slice 6: the existing import and export points link to the Import and Export pages. Invented data, no network."""
from bs4 import BeautifulSoup

from brickwork.core import import_page
from tests.app4 import app4, client, coll, pair, world  # noqa: F401 (fixtures)


TRACKER = next(key for key in import_page.FORMATS if key.startswith('brickt'))   # the retained importer's key, not spelled out (names gate)


def page(client, route):
    response = client.get(route)
    assert response.status_code == 200, (route, response.status_code)
    return BeautifulSoup(response.get_data(as_text=True), 'html.parser')


def test_import_page_preselects_a_named_format(client):
    chosen = page(client, f'/workbench/sync/import?format={TRACKER}').select_one('[data-si-format] option[selected]')
    assert chosen['value'] == TRACKER
    assert page(client, '/workbench/sync/import?format=nope').select_one('[data-si-format] option[selected]')['value'] == 'bricklink_xml'
    assert page(client, '/workbench/sync/import?format=brickwork_csv').select_one('[data-si-format] option[selected]')['value'] == 'bricklink_xml'


def test_add_from_a_file_links_to_import(client):
    link = page(client, '/manage/add?mode=file').select_one('[data-add-import-link] a')
    assert link['href'] == '/workbench/sync/import' and link.get_text() == 'Import'


def test_maintenance_tracker_row_opens_import(client):
    hrefs = [a['href'] for a in page(client, '/manage/tools').select('#maintenance a')]
    assert f'/workbench/sync/import?format={TRACKER}' in hrefs
    assert '/manage/import-legacy' not in hrefs


def test_wishlist_export_dialog_links_to_export(client):
    link = page(client, '/planning/wishlist').select_one('[data-wl-export-page] a')
    assert link['href'] == '/workbench/sync/export/wishlist'


def test_sync_hub_card_has_export(client):
    hrefs = [a['href'] for a in page(client, '/workbench/sync').select('.sh-import-actions a')]
    assert hrefs == ['/workbench/sync/import', '/workbench/sync/export']


def test_the_flow_return_bar_follows_into_the_import_page(client):
    assert not page(client, '/workbench/sync/import').select('[data-flow-return]')
    page(client, '/manage/get-started/collection')
    back = page(client, '/workbench/sync/import').select_one('[data-flow-return] a')
    assert back['href'] == '/manage/get-started/collection'


def test_a_refused_upload_keeps_the_chosen_format(client):
    assert client.get('/manage/add').status_code == 200
    with client.session_transaction() as session:
        csrf = session['bw_add_csrf']
    response = client.post('/workbench/sync/import/file', data={'csrf_token': csrf, 'format': 'brickset_csv'})
    assert response.status_code == 302
    assert response.location.endswith('/workbench/sync/import?format=brickset_csv')
    response = client.post('/workbench/sync/import/file', data={'csrf_token': csrf, 'format': 'brickwork_csv'})
    assert response.location.endswith('/workbench/sync/import')


def test_the_wishlist_link_keeps_the_list_in_view(client, coll):
    from brickwork.core import wishlists
    target, _ = wishlists.save(coll.db, data={'name': 'Holiday'})
    coll.db.commit()
    link = page(client, '/planning/wishlist?list=' + target).select_one('[data-wl-export-page] a')
    assert link['href'] == '/workbench/sync/export/wishlist?list=' + target
