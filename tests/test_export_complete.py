"""#523 Export page, slice 4: Complete export (frame 35, #524). Invented data."""
import io
import json
import re
import zipfile

from brickwork.core import collection, export_page, own_export, wishlists
from tests.app4 import app4, client, coll, pair, world  # noqa: F401 (fixtures)


def _open(content):
    return zipfile.ZipFile(io.BytesIO(content))


def test_picker_lists_complete_export(client):
    page = client.get('/workbench/sync/export')
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    order = re.findall(r'data-export-kind="([^"]+)"', text)
    assert order.index('complete') > order.index('formats')
    assert 'Complete export' in text
    assert 'A complete, readable copy of your Brick Work data that you can bring back in.' in text
    assert 'value="complete"' in text

    go = client.get('/workbench/sync/export/go', query_string={'kind': 'complete'})
    assert go.status_code == 302
    assert go.location.endswith('/workbench/sync/export/complete')


def test_complete_default_name():
    assert export_page.default_name('complete', 'zip', None, '2026-11-30') == 'brick-work-2026-11-30.zip'
    assert export_page.safe_name('../My backup.tar', 'zip', 'complete') == 'My-backup.zip'


def test_choose_shows_four_ticked_rows_counts_locked_rows_and_note(client, coll, world):
    wish = coll.add_wish(coll.item('parts', '3001'), colour=coll.colour('4'), quantity=2)
    extra_list, _event = wishlists.save(coll.db, data={'name': 'Ideas'})
    wishlists.transfer(coll.db, [wish], extra_list)

    copies = len(collection.instances(coll.db, 'set'))
    parts = sum(1 if r.get('quantity') is None else int(r['quantity']) for r in collection.instances(coll.db, 'part'))
    figures = sum(1 if r.get('quantity') is None else int(r['quantity']) for r in collection.instances(coll.db, 'minifigure'))
    places = (
        coll.db.execute('SELECT count(*) FROM main.storage WHERE archived_at IS NULL').fetchone()[0]
        + coll.db.execute('SELECT count(*) FROM main.place WHERE archived_at IS NULL').fetchone()[0]
    )
    flags = own_export.build(coll.db, sections=['flags'])['counts']['flag']
    wishes = coll.db.execute('SELECT count(*) FROM main.wishlist WHERE archived_at IS NULL').fetchone()[0]
    assert copies and parts and figures and places and flags and wishes

    page = client.get('/workbench/sync/export/complete')
    assert page.status_code == 200, page.get_data(as_text=True)
    assert page.headers['Cache-Control'] == 'no-store'
    text = page.get_data(as_text=True)
    assert 'data-screen="choose"' in text and 'data-export-step="1"' in text
    assert 'Export · Complete export' in text

    grid = re.search(r'<div class="sr-grid si-grid">(.*?)</section>\s*</div>', text, re.S)
    assert grid
    inside = grid.group(1)
    assert inside.count('<section class="sr-card si-card"') == 2
    assert 'data-export-card="what"' in inside and 'data-export-card="format"' in inside
    assert '<h2>1 · What to include</h2>' in inside and '<h2>2 · The file</h2>' in inside

    for section, label in (
        ('collection', 'Sets, loose stock and minifigures'),
        ('places', 'Storage · places'),
        ('flags', 'Tags and flags'),
        ('wishes', 'Wishes'),
    ):
        assert f'name="sections" value="{section}" checked' in inside
        assert label in inside

    expected_collection = (
        f"{copies:,} {'copy' if copies == 1 else 'copies'} · "
        f"{parts:,} {'part' if parts == 1 else 'parts'} · "
        f"{figures:,} {'figure' if figures == 1 else 'figures'}"
    )
    assert expected_collection in inside
    assert f'<span class="si-count">{places:,}</span>' in inside
    assert f'<span class="si-count">{flags:,}</span>' in inside
    assert f"{wishes:,} {'list' if wishes == 1 else 'lists'}" in inside

    for locked in ('Orders', 'Prices and history', 'Settings · never includes keys'):
        assert re.search(
            r'<label class="si-carry sr-check se-row se-locked"><input type="checkbox" disabled aria-disabled="true">'
            + r'<span>' + re.escape(locked) + r'</span>\s*<span class="sr-note">not built yet</span></label>',
            inside,
        )

    assert 'Catalogue data is fetched again on import. Keys and passwords never leave Brick Work.' in inside
    assert 'One zip: a manifest and one JSON Lines file per table.' in inside
    assert 'name="format" value="zip" checked' in inside and '<span>Zip</span>' in inside
    assert re.search(r'name="name" value="brick-work-\d{4}-\d{2}-\d{2}\.zip"', inside)
    assert '<dt>Size</dt><dd>About ' in inside
    assert '<dt>Format version</dt><dd>Set in the manifest</dd>' in inside


def test_unticked_section_is_absent_from_zip(client, coll, world):
    page = client.get('/workbench/sync/export/complete/file',
                      query_string={'sections': ['collection', 'places', 'flags']})
    assert page.status_code == 200, page.get_data(as_text=True)
    assert page.mimetype == 'application/zip'
    with _open(page.data) as zf:
        manifest = json.loads(zf.read('manifest.json'))
        assert 'wishes' not in manifest['sections']
        assert manifest['sections'] == ['places', 'flags', 'collection']
        assert 'data/wish.jsonl' not in zf.namelist()
        assert 'data/wishlist.jsonl' not in zf.namelist()
        assert 'data/copy.jsonl' in zf.namelist()


def test_nothing_ticked_gives_400(client, coll, world):
    for path in ('', '/preview', '/result'):
        page = client.get('/workbench/sync/export/complete' + path, query_string={'sections': ''})
        assert page.status_code == 400, path
        text = page.get_data(as_text=True)
        assert 'data-screen="choose"' in text and 'role="alert"' in text
        assert 'name="sections" value="collection" checked' not in text
        assert 'name="sections" value="places" checked' not in text
        assert 'name="sections" value="flags" checked' not in text
        assert 'name="sections" value="wishes" checked' not in text
    file_page = client.get('/workbench/sync/export/complete/file', query_string={'sections': ''})
    assert file_page.status_code == 400
    bad_section = client.get('/workbench/sync/export/complete/preview', query_string={'sections': 'nope'})
    assert bad_section.status_code == 400 and 'role="alert"' in bad_section.get_data(as_text=True)
    bad_format = client.get('/workbench/sync/export/complete', query_string={'format': 'csv'})
    assert bad_format.status_code == 400 and 'role="alert"' in bad_format.get_data(as_text=True)


def test_preview_lists_zip_files_with_counts(client, coll, world):
    expected = own_export.build(coll.db)
    page = client.get('/workbench/sync/export/complete/preview')
    assert page.status_code == 200, page.get_data(as_text=True)
    text = page.get_data(as_text=True)
    assert 'data-screen="preview"' in text and 'data-export-step="3"' in text
    assert '<th>File</th><th>Rows</th>' in text
    assert 'manifest.json' in text
    for table, count in expected['counts'].items():
        assert re.search(rf'<td[^>]*>data/{re.escape(table)}\.jsonl</td>\s*<td[^>]*>{count:,}</td>', text)
    total = sum(expected['counts'].values())
    assert f"{total:,} {'row' if total == 1 else 'rows'} in all" in text

    subset = client.get('/workbench/sync/export/complete/preview',
                        query_string={'sections': ['collection', 'places']})
    assert subset.status_code == 200
    stext = subset.get_data(as_text=True)
    assert 'data/copy.jsonl' in stext and 'data/storage.jsonl' in stext
    assert 'data/wish.jsonl' not in stext and 'data/flag.jsonl' not in stext
    assert 'sections=collection&amp;sections=places' in stext


def test_file_route_returns_zip_with_brickwork_export_manifest_and_result_line(client, coll, world):
    page = client.get('/workbench/sync/export/complete/file')
    assert page.status_code == 200, page.get_data(as_text=True)
    assert page.mimetype == 'application/zip'
    assert page.headers['Cache-Control'] == 'no-store'
    assert re.fullmatch(r'attachment; filename=brick-work-\d{4}-\d{2}-\d{2}\.zip',
                        page.headers['Content-Disposition'])
    with _open(page.data) as zf:
        manifest = json.loads(zf.read('manifest.json'))
        assert manifest['format'] == 'brickwork-export'
        assert manifest['format_version'] == 1
        assert manifest['sections'] == ['places', 'flags', 'collection', 'wishes']

    result = client.get('/workbench/sync/export/complete/result',
                        query_string={'sections': ['collection', 'places'], 'name': 'backup.zip'})
    assert result.status_code == 200, result.get_data(as_text=True)
    rtext = result.get_data(as_text=True)
    assert 'data-screen="result"' in rtext and 'data-export-step="5"' in rtext
    assert 'backup.zip' in rtext and 'READY' in rtext
    expected = own_export.build(coll.db, sections=['collection', 'places'])
    total = sum(expected['counts'].values())
    assert (
        f"{total:,} {'row' if total == 1 else 'rows'} from "
        "Sets, loose stock and minifigures, Storage · places as a zip. Nothing was changed in Brick Work."
    ) in rtext
    assert '/workbench/sync/export/complete/file' in rtext and '>Download</a>' in rtext


def test_complete_export_read_only_and_login_required(app4, client, coll, world, monkeypatch):
    monkeypatch.setenv('BW_READ_ONLY', '1')
    page = client.get('/workbench/sync/export/complete/file')
    assert page.status_code == 200 and page.mimetype == 'application/zip'

    anonymous = app4.test_client()
    for path in ('/workbench/sync/export/complete', '/workbench/sync/export/complete/preview',
                 '/workbench/sync/export/complete/result', '/workbench/sync/export/complete/file'):
        assert anonymous.get(path).status_code in (301, 302, 401), path


def test_complete_export_reads_one_snapshot(pair, coll, monkeypatch):
    """The zip's tables come from one read transaction (#523 slice 4 review), and none is left open."""
    from contextlib import closing
    from brickwork.core.connect import connect
    seen = []
    real = own_export.build

    def build(db, sections=None):
        seen.append(db.in_transaction)
        return real(db, sections=sections)

    monkeypatch.setattr(own_export, 'build', build)
    with closing(connect(pair, read_only=True)) as db:
        export_page.build(db, 'complete', ['collection'], 'zip')
        assert seen == [True]
        assert not db.in_transaction
