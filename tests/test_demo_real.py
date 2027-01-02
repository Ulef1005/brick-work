"""The real-sets demo world (brickwork/demo/real.py, #332): seven real sets, their Rebrickable part lists, the pictures of the not-MIT folder."""
import json
import sqlite3

import pytest

from brickwork.demo import dataset, real
from tests import rendered

SETS = ['10210-1', '10254-1', '21028-1', '31120-1', '6085-1', '7213-1', '7938-1', '8043-1']


def build(tmp_path, name='w', **options):
    (tmp_path / name).mkdir()
    counts = dataset.build(tmp_path / name / 'x.db', layer=real.layer(**options))
    return counts, sqlite3.connect(tmp_path / name / 'x.db'), sqlite3.connect(tmp_path / name / 'catalogue.db')


def test_the_world_holds_the_eight_real_sets_and_four_wished_ones(tmp_path):
    counts, db, catalogue = build(tmp_path, demo=True)
    assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok' and not db.execute('PRAGMA foreign_key_check').fetchall()
    keys = {k for (k,) in catalogue.execute("SELECT born_key FROM item WHERE born_namespace='sets'")}
    assert keys == set(SETS) | {'6382-1', '6985-1', '6270-1', '6542-1'}                           # no invented 99xxx set
    owned = {k for (k,) in db.execute("SELECT i.born_key FROM copy c JOIN item i ON i.id = c.item_id WHERE c.archived_at IS NULL")}
    assert owned == set(SETS) and counts['copy'] == 9 and counts['wish'] >= 13
    assert db.execute("SELECT count(*) FROM copy WHERE completeness='incomplete'").fetchone()[0] >= 3
    assert db.execute('SELECT count(*) FROM wishlist').fetchone()[0] >= 3 and db.execute('SELECT count(*) FROM purchase_order').fetchone()[0] >= 3
    assert db.execute('SELECT count(*) FROM lot').fetchone()[0] == 1
    figures = [k for (k,) in catalogue.execute("SELECT born_key FROM item WHERE born_namespace='minifigs'")]
    assert figures and not [k for k in figures if k.startswith('fig-99')]                           # the sets' own figures


def test_the_part_lists_are_rebrickables_and_deterministic(tmp_path):
    data = {e['set']: e for e in real.snapshot()['sets']}
    assert sorted(data) == SETS
    first, db, _ = build(tmp_path, 'a', demo=True)
    second, other, _ = build(tmp_path, 'b', demo=True)
    assert {k: v for k, v in first.items() if k != 'ids'} == {k: v for k, v in second.items() if k != 'ids'}
    assert first['ids'] == second['ids']
    lines = db.execute("SELECT count(*) FROM copy_part cp JOIN copy c ON c.id = cp.copy_id WHERE cp.copy_figure_id IS NULL AND cp.retired_at IS NULL").fetchone()[0]
    assert lines >= sum(len([r for r in e['parts_list']]) for n, e in data.items() if n != '10254-1') * 0.9   # one line per catalogue line (the sealed copy keeps its list too)
    ids = "SELECT id FROM stock WHERE storage_id IS NOT 'storage-parts-drawer-unit'"
    assert {r[0] for r in db.execute(ids)} == {r[0] for r in other.execute(ids)}


def test_each_set_has_its_picture_and_every_picture_has_a_file(tmp_path):
    manifest = real.pictures_manifest()
    models = real.models_manifest()
    assert {k for k in manifest if k.startswith('sets/')} == {'sets/' + n for n in SETS if n != '6085-1'}
    assert {k for k in models if k.startswith('sets/')} == {'sets/6085-1'}
    assert {k for k in manifest if not k.startswith('sets/')} >= {'parts/33299a/71', 'parts/62462/25', 'parts/87619/15', 'parts/91968c01/0', 'parts/2527/4', 'parts/3665/71', 'parts/4865b/19', 'parts/48336/14', 'parts/6091/14', 'parts/3633/72', 'parts/3010/72', 'parts/2456/4', 'parts/2465/0', 'parts/3001/0', 'parts/3001/2', 'parts/3002/0', 'parts/3004/0', 'parts/3004/4', 'parts/3005/0', 'parts/3005/4', 'parts/3008/4', 'parts/3009/71', 'parts/2540/0', 'parts/3004/73', 'parts/3008/308', 'parts/30099/308', 'parts/32039/0', 'parts/42135/0', 'minifigs/fig-004770'}
    assert all((real.FOLDER / 'images' / f).is_file() for f in manifest.values())
    assert all((real.MODELS_FOLDER / 'images' / f).is_file() for f in models.values())
    entries = real.picture_entries()
    assert models.keys() == {'sets/6085-1', *(k for k in models if k.startswith(('parts/', 'minifigs/')))} and len(models) == 27 and {'minifigs/fig-006565', 'minifigs/fig-006583', 'minifigs/fig-006584', 'minifigs/fig-006592', 'minifigs/fig-006730', 'minifigs/fig-006737'} <= models.keys() and all(entries[k][0] == real.MODELS_FOLDER / 'images' for k in models) and not (models.keys() & manifest.keys())
    _, db, _ = build(tmp_path, demo=True)
    assert db.execute("SELECT count(*) FROM picture WHERE source='ldraw_renders' AND kind='render'").fetchone()[0] == len(models)   # our renders are not credited to Rebrickable
    assert db.execute('SELECT count(*) FROM picture').fetchone()[0] == len(manifest) + len(models) + len(real.COLOURLESS)   # every manifest entry matched an item; the Change variant pair also has a colourless row
    assert db.execute("SELECT name FROM source WHERE id='rebrickable_images'").fetchone()[0] == 'Rebrickable'
    for (path,) in db.execute('SELECT local_path FROM picture'):
        assert (tmp_path / 'w' / path).is_file()
    for (width, height) in db.execute('SELECT width, height FROM picture'):
        assert width and height


def test_duplicate_keys_across_manifests_raise(tmp_path):
    for name in ('a', 'b'):
        (tmp_path / name / 'images').mkdir(parents=True)
        (tmp_path / name / 'images' / 'manifest.json').write_text(json.dumps({'sets/6085-1': 'sets/6085-1.png'}))
    with pytest.raises(ValueError):
        real.picture_entries(tmp_path / 'a', tmp_path / 'b')


def test_without_pictures_the_world_is_the_same(tmp_path):
    with_pictures, _, _ = build(tmp_path, 'a')
    without, db, _ = build(tmp_path, 'b', pictures=False)
    assert db.execute('SELECT count(*) FROM picture').fetchone()[0] == 0
    assert {k: v for k, v in with_pictures.items() if k != 'ids'} == {k: v for k, v in without.items() if k != 'ids'}


def test_the_not_mit_folder_carries_its_notice_and_stays_out_of_the_image():
    root = real.FOLDER.parents[1]
    notice = (root / 'not-mit' / 'NOTICE.md').read_text()
    assert 'not' in notice.splitlines()[0].lower() and 'Rebrickable' in notice and 'LEGO' in notice
    assert 'not-mit/' in (root / '.dockerignore').read_text().splitlines()
    assert 'not-mit/NOTICE.md' in (root / 'THIRD_PARTY_NOTICES.md').read_text() and 'not-mit/NOTICE.md' in (root / 'README.md').read_text()
    assert 'sets' in json.loads((real.FOLDER / 'sets.json').read_text())


def test_the_real_world_exports_with_jpeg_pictures(tmp_path, monkeypatch):
    """The export keeps each picture's own extension: the real sets' JPEGs are `<id>.jpg`, listed in the manifest for the shim; the showcase's PNGs stay `.png`.
    The researched facts of the collection `BW_DB_PATH` names (#2115) are in no exported file."""
    import re
    from brickwork.demo import export
    base = '/brick-work/demo/'
    secret = 'Syn invented lantern fact'
    (tmp_path / 'mine' / 'trivia').mkdir(parents=True)
    (tmp_path / 'mine' / 'trivia' / 'facts.jsonl').write_text(''.join(
        json.dumps({'set': number, 'text': secret, 'source': 'https://example.org/lantern', 'date': '2026-11-30'}) + '\n' for number in SETS))
    monkeypatch.setenv('BW_DB_PATH', str(tmp_path / 'mine' / 'brickwork.db'))
    manifest = export.export(tmp_path / 'site', base, world='real')
    out = tmp_path / 'site'
    pictures = real.picture_entries()
    assert manifest['counts']['pictures'] == len(pictures) + len(real.COLOURLESS) and manifest['counts']['copy'] == 9      # every picture of the folder, plus the 2 colourless rows
    files = {f.stem: f for f in (out / 'manage' / 'images').iterdir()}
    assert len(files) == manifest['counts']['pictures']
    jpegs = {i for i, f in files.items() if f.suffix == '.jpg'}
    assert len(jpegs) > 8 and all(files[i].read_bytes()[:2] == b'\xff\xd8' for i in jpegs)             # the sets, the figures and most part renders
    assert all(f.suffix == '.png' and f.read_bytes()[:8] == b'\x89PNG\r\n\x1a\n' for i, f in files.items() if i not in jpegs)   # the PNG renders
    assert manifest['pictures'] == {i: 'jpg' for i in jpegs}                                            # only the non-PNG ones are listed for the shim
    assert 'kindOf' in (out / 'demo-shim.js').read_text() and '"pictures"' in (out / 'demo-shim.js').read_text()
    pages = list((out / 'collection').rglob('index.html'))
    assert any(re.search(r'src="' + re.escape(base) + r'manage/images/[1-9][0-9]*\.jpg"', p.read_text()) for p in pages)
    named = set()
    for page in pages:   # every picture a page names has the extension of its file
        for number, extension in re.findall(r'manage/images/([1-9][0-9]*)\.(png|jpg)', page.read_text()):
            assert files[number].suffix == '.' + extension, (page, number)
            named.add(extension)
    assert named == {'png', 'jpg'}   # a part render and a set picture are both shown
    assert any('data-module="trivia"' in p.read_text() for p in pages)   # #2114: a set page shows its facts
    assert not [f for f in out.rglob('*') if f.is_file() and secret.encode() in f.read_bytes()]


@rendered.group
def test_a_capture_fails_on_a_missing_picture_tile(tmp_path):
    """#332: no capture shows a placeholder. `no_tiles` passes a page whose pictures are all there (the sets) and fails one that shows the app's tile (the
    loose parts have no picture yet)."""
    import subprocess
    from scripts import screen_gate
    chrome = rendered.chrome()
    with screen_gate.world('real') as base:
        def capture(path):
            jobs = {'jobs': [{'url': base + path, 'out': str(tmp_path / 'x.png'), 'width': 1440, 'height': 900, 'theme': 'light', 'no_tiles': True}]}
            (tmp_path / 'jobs.json').write_text(json.dumps(jobs))
            return subprocess.run(['node', str(real.FOLDER.parents[1] / 'scripts' / 'capture_screens.cjs'), chrome, str(tmp_path / 'jobs.json')], capture_output=True, text=True)
        assert capture('/collection/sets').returncode == 0
        failed = capture('/planning/wishlist')
        assert failed.returncode != 0 and 'no_tiles' in (failed.stderr + failed.stdout)


def test_size_of_reads_png_and_jpeg_headers_and_refuses_the_rest(tmp_path):
    import struct
    png = tmp_path / 'a.png'
    png.write_bytes(b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR' + struct.pack('>II', 30, 20))
    assert real.size_of(png) == (30, 20)
    frame = b'\xff\xc2' + struct.pack('>HBHHB', 11, 8, 40, 60, 1) + b'\0\0\0'                   # a progressive frame header: 60 wide, 40 high
    jpeg = tmp_path / 'a.jpg'
    jpeg.write_bytes(b'\xff\xd8\xff\xff\xe0' + struct.pack('>H', 4) + b'\0\0' + b'\xff\xd0' + frame)   # a fill byte, an APP0 segment, a standalone marker
    assert real.size_of(jpeg) == (60, 40)
    for name, body in (('empty.jpg', b''), ('cut.jpg', b'\xff\xd8\xff\xe0\x00'), ('text.png', b'not a picture at all, long enough to pass any length check')):
        (tmp_path / name).write_bytes(body)
        with pytest.raises(ValueError):
            real.size_of(tmp_path / name)
    assert real.size_of(real.FOLDER / 'images' / 'sets' / '31120-1.jpg') == (900, 668)


def test_the_real_demo_reaches_lot_sorter_build_scout_and_order_missing_parts(tmp_path):
    """#643: the three workbench features the README shows are exported with data, not a 'Not part of the demo' toast: Build Scout lists sets from the
    loose stock, the lot page shows Set detection with a pull list behind it, Order missing parts has an order list."""
    import re
    from brickwork.demo import export
    out = tmp_path / 'site'
    manifest = export.export(out, '/demo/', world='real')

    def text(path):
        return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', re.sub(r'<(script|style)[^>]*>.*?</\1>', '', (out / path / 'index.html').read_text(), flags=re.S)))
    assert 'Start scan' in text('workbench/build-scout') and 'of 8 sets' not in text('workbench/build-scout')      # opening starts nothing (#668)
    assert re.search(r'[1-9] of 8 sets', text('workbench/build-scout/_scan-1')) and 'No set reaches' not in text('workbench/build-scout/_scan-1')
    lots = list((out / 'collection' / 'lots').glob('*/_detect-1/index.html'))
    assert lots and 'candidate sets' in lots[0].read_text() and 'Pull list' in lots[0].read_text()
    assert list(lots[0].parent.parent.glob('pull/*/index.html'))
    assert re.search(r'Order list [1-9]\d* lines', text('planning/order-missing-parts'))
    assert manifest['skipped'] == {}


def test_the_real_sets_carry_rebrickables_element_ids_and_the_demo_still_builds_from_the_repo_alone(tmp_path):
    """#676: the element ids of the seven sets' part lines (elements.csv, ids only) reach the demo's catalogue; nothing else of that file does."""
    _, db, catalogue = build(tmp_path, demo=True)
    data = json.loads((real.FOLDER / 'sets.json').read_text())
    lines = [l for e in data['sets'] for l in e['parts_list'] + [x for ls in e['minifigure_parts'].values() for x in ls]]
    wanted = {str(l['element']) for l in lines if l['element']}
    assert len(wanted) > 1000
    stored = {str(r[0]) for r in catalogue.execute('SELECT element_id FROM element')} if catalogue.execute(
        "SELECT 1 FROM sqlite_master WHERE name='element'").fetchone() else set()
    assert stored == wanted
    parts = {str(l['element']): l['part'] for l in lines if l['element']}
    kept = {r[0]: (r[1], r[2]) for r in catalogue.execute(
        "SELECT e.element_id, i.born_key, e.design_id FROM element e JOIN item i ON i.id = e.item_id")}
    assert {k: v[0] for k, v in kept.items()} == parts                       # each element id belongs to its part
    assert {v[1] for v in kept.values()} == {None}                             # ids only: no design id comes with them


def test_the_invented_worlds_keep_an_empty_element_table(tmp_path):
    (tmp_path / 'plain').mkdir()
    sets = dataset.load('sets.json', dataset.DATA)
    assert any(r.get('element') for inventory in dataset.inventories_of(sets).values() for r in inventory['parts'])     # the fixtures do carry ids, so this test can fail
    dataset.build(tmp_path / 'plain' / 'x.db')
    catalogue = sqlite3.connect(tmp_path / 'plain' / 'catalogue.db')
    assert catalogue.execute('SELECT count(*) FROM element').fetchone()[0] == 0


def test_the_design_frames_worlds_keep_the_lines_without_element_ids():
    from brickwork.demo import frames
    assert real.Layer.element_ids is True and frames.Layer.element_ids is False


def test_the_real_world_exports_3d_models_and_copy_state(tmp_path):
    """The static export copies each ready set model's `.glb` to `models/<id>.glb`, rewrites `data-model-url`, and saves the copy-state GET."""
    import re
    from brickwork.demo import export
    base = '/brick-work/demo/'
    out = tmp_path / 'site'
    manifest = export.export(out, base, world='real')
    assert manifest['counts']['models'] == 2
    model_pages = []
    for route, folder in manifest['pages'].items():
        if route.startswith('/collection/item/') and '/3d' not in route:
            html_text = (out / folder / 'index.html').read_text(encoding='utf-8')
            if 'data-model-url=' in html_text:
                model_pages.append(html_text)
    assert model_pages
    castle_pages = [t for t in model_pages if 'Stefan Frenz' in t]
    assert len(castle_pages) == 1
    text = castle_pages[0]
    assert text == (out / manifest['pages']['/collection/item/5'] / 'index.html').read_text(encoding='utf-8')      # /build-test/ links to the castle by this address (scripts/build_test_site.py own_set)
    assert 'CC BY 2.0' in text
    match = re.search(r'data-model-url="([^"]+)"', text)
    assert match
    model_url = match.group(1)
    assert re.fullmatch(re.escape(base) + r'models/[1-9][0-9]*\.glb', model_url)
    glb_file = out / model_url.removeprefix(base)
    assert glb_file.is_file() and glb_file.read_bytes()[:4] == b'glTF'
    state_match = re.search(r'data-state-url="([^"]+)"', text)
    assert state_match
    state_key = export.key_of(state_match.group(1), base)
    assert state_key in manifest['gets']
    assert json.loads((out / manifest['gets'][state_key]).read_text(encoding='utf-8'))


def test_the_real_world_exports_the_full_3d_view_of_both_models(tmp_path):
    import re
    from urllib.parse import parse_qs, urlsplit
    from brickwork.demo import export
    base = '/brick-work/demo/'
    out = tmp_path / 'site'
    manifest = export.export(out, base, world='real')
    view_routes = []
    for route in manifest['pages']:
        if route.startswith('/collection/item/') and '/3d' in route:
            params = parse_qs(urlsplit(route).query)
            if 'model' in params and params.get('tab', [None])[0] in ('model', 'missing'):
                view_routes.append((route, params['model'][0], params['tab'][0]))
    assert len(view_routes) >= 4
    assert {(model_id, tab) for _, model_id, tab in view_routes} >= {('1', 'model'), ('1', 'missing'), ('2', 'model'), ('2', 'missing')}
    for route, _, _ in view_routes:
        text = (out / manifest['pages'][route] / 'index.html').read_text(encoding='utf-8')
        match = re.search(r'data-model-url="([^"]+)"', text)
        assert match, route
        model_url = match.group(1)
        assert re.fullmatch(re.escape(base) + r'models/[1-9][0-9]*\.glb', model_url), (route, model_url)
        assert (out / model_url.removeprefix(base)).is_file(), (route, model_url)
        state_match = re.search(r'data-state-url="([^"]+)"', text)
        assert state_match, route
        state_key = export.key_of(state_match.group(1), base)
        assert state_key in manifest['gets'], (route, state_key)
        assert json.loads((out / manifest['gets'][state_key]).read_text(encoding='utf-8')), (route, state_key)
    for page in sorted(out.rglob('*.html')):
        assert not re.search(r'(?:src|data-model-url|data-state-url)="https?://', page.read_text(encoding='utf-8')), page


def test_each_exported_display_file_stays_under_the_size_limits(tmp_path):
    import gzip
    from brickwork.demo import export
    base = '/brick-work/demo/'
    out = tmp_path / 'site'
    export.export(out, base, world='real')
    files = sorted((out / 'models').glob('*.glb'))
    assert len(files) == 2
    for glb_file in files:
        data = glb_file.read_bytes()
        assert len(data) <= 3_000_000, glb_file
        assert len(gzip.compress(data)) <= 1_000_000, glb_file


def test_without_models_folder_the_export_has_no_models(tmp_path, monkeypatch):
    from brickwork.demo import export
    monkeypatch.setattr(real, 'MODELS_FOLDER', tmp_path / 'no-models')
    out = tmp_path / 'site'
    manifest = export.export(out, '/brick-work/demo/', world='real')
    assert manifest['counts']['models'] == 0
    assert not (out / 'models').exists()
    assert not any('data-model-url' in (out / folder / 'index.html').read_text(encoding='utf-8') for folder in manifest['pages'].values())
    assert not any(key.startswith('/models/copy-state/') for key in manifest['gets'])
    _, db, _ = build(tmp_path, 'db', demo=True)
    assert db.execute('SELECT count(*) FROM set_model').fetchone()[0] == 0


def test_the_worlds_that_pin_seven_sets_keep_the_castle_as_a_wish(tmp_path):
    _, db, _ = build(tmp_path)
    owned = {k for (k,) in db.execute("SELECT i.born_key FROM copy c JOIN item i ON i.id = c.item_id WHERE c.archived_at IS NULL")}
    assert owned == set(SETS) - {'6085-1'}
    assert db.execute("SELECT count(*) FROM wish w JOIN item i ON i.id = w.item_id WHERE i.born_key='6085-1'").fetchone()[0] == 1
    assert db.execute('SELECT count(*) FROM set_model').fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM picture WHERE source<>'rebrickable_images'").fetchone()[0] == 0


def _load_extract_script():
    import importlib.util
    path = real.FOLDER.parents[1] / 'scripts' / 'extract_ldraw_mappings.py'
    spec = importlib.util.spec_from_file_location('extract_ldraw_mappings', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _ldraw_count(catalogue, table):
    if not catalogue.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
        return 0
    return catalogue.execute(f'SELECT count(*) FROM {table}').fetchone()[0]


def test_ldraw_mapping_extract_holds_only_needed_catalogue_rows():
    extract = _load_extract_script()
    needed_parts = extract.needed_part_ids(real.MODELS_FOLDER)
    needed_colours = extract.needed_colour_codes(real.MODELS_FOLDER)
    data = real.snapshot()
    rows = [r for s in data['sets'] for r in s['parts_list'] + [x for ls in s['minifigure_parts'].values() for x in ls]]
    cat_parts = {r['part'] for r in rows}
    cat_colours = {str(r['color']['id']) for r in rows}
    mapped = real.mappings()
    part_rows, color_rows = mapped['part_mappings'], mapped['color_mappings']
    assert part_rows and color_rows
    assert all(r[1] == 'LD' and r[2] in needed_parts and r[0] in cat_parts for r in part_rows)
    assert len({(r[0], r[2]) for r in part_rows}) == len(part_rows)
    assert all(r[1] == 'LD' and int(r[2]) in needed_colours and r[0] in cat_colours for r in color_rows)
    assert {int(r[2]) for r in color_rows} == needed_colours


def test_demo_world_carries_ldraw_mappings(tmp_path):
    mapped = real.mappings()
    _, _, catalogue = build(tmp_path, demo=True)
    assert catalogue.execute('SELECT count(*) FROM ldraw_part').fetchone()[0] == len(mapped['part_mappings'])
    assert catalogue.execute('SELECT count(*) FROM ldraw_color').fetchone()[0] == len(mapped['color_mappings'])


def test_worlds_without_mappings_or_non_demo_have_no_ldraw_rows(tmp_path):
    import shutil
    _, demo_db, demo_cat = build(tmp_path, 'demo', demo=True)
    without = tmp_path / 'rebrickable'
    shutil.copytree(real.FOLDER, without, ignore=shutil.ignore_patterns('*_mappings.csv'))
    _, no_map_db, no_map_cat = build(tmp_path, 'no-map', folder=without, demo=True)
    assert _ldraw_count(no_map_cat, 'ldraw_part') == 0 and _ldraw_count(no_map_cat, 'ldraw_color') == 0
    assert no_map_cat.execute('SELECT count(*) FROM item').fetchone()[0] == demo_cat.execute('SELECT count(*) FROM item').fetchone()[0]
    assert no_map_db.execute('SELECT count(*) FROM picture').fetchone()[0] == demo_db.execute('SELECT count(*) FROM picture').fetchone()[0]
    _, _, non_demo_cat = build(tmp_path, 'non-demo')
    assert _ldraw_count(non_demo_cat, 'ldraw_part') == 0 and _ldraw_count(non_demo_cat, 'ldraw_color') == 0


def test_the_exported_demo_enables_missing_parts_3d_switch(tmp_path):
    from brickwork.demo import export
    out = tmp_path / 'site'
    manifest = export.export(out, '/brick-work/demo/', world='real')
    castle_pages = [t for r, f in manifest['pages'].items() if r.startswith('/collection/item/') and '/3d' not in r and 'Stefan Frenz' in (t := (out / f / 'index.html').read_text(encoding='utf-8'))]
    assert len(castle_pages) == 1
    assert 'data-bm-missing-switch' in castle_pages[0]
    assert 'Missing parts cannot be shown in 3D yet' not in castle_pages[0]


def test_castle_missing_parts_map_in_ldraw_extract(tmp_path):
    from brickwork.demo import showcase
    _, db, _ = build(tmp_path, demo=True)
    copy_id = db.execute("SELECT c.id FROM copy c JOIN item i ON i.id = c.item_id WHERE i.born_namespace='sets' AND i.born_key='6085-1' AND c.archived_at IS NULL").fetchone()[0]
    missing = db.execute('SELECT item_id, color_id FROM copy_part WHERE copy_id=? AND missing > 0 AND retired_at IS NULL', (copy_id,)).fetchall()
    assert len(missing) == 4
    db.row_factory = sqlite3.Row
    targets = {(r['item_id'], r['color_id']): (r['born_key'], r['colour_key']) for r in showcase.picture_targets(db)}
    mapped = real.mappings()
    mapped_parts = {r[0] for r in mapped['part_mappings']}
    mapped_colours = {r[0] for r in mapped['color_mappings']}
    for item_id, color_id in missing:
        part, colour = targets[(item_id, color_id)]
        assert part in mapped_parts and colour in mapped_colours


def test_castle_prices_fit_together_in_demo_world(tmp_path):
    _, db, _ = build(tmp_path, demo=True)
    item_id, purchase_price = db.execute(
        "SELECT i.id, c.purchase_price FROM copy c JOIN item i ON i.id = c.item_id WHERE i.born_namespace='sets' AND i.born_key='6085-1' AND c.archived_at IS NULL"
    ).fetchone()
    used = [float(p) for (p,) in db.execute("SELECT price FROM price_observation WHERE item_id=? AND condition='used' ORDER BY observed_at", (item_id,))]
    new = [float(p) for (p,) in db.execute("SELECT price FROM price_observation WHERE item_id=? AND condition='new' ORDER BY observed_at", (item_id,))]
    assert len(used) >= 2 and new
    assert all(abs(b - a) / a <= 0.10 for a, b in zip(used, used[1:]))
    assert used[-1] == round(float(purchase_price) * 1.35, 2)
    assert new[-1] > used[-1]


def test_demo_shim_names_both_picture_sources():
    text = (real.FOLDER.parents[1] / 'brickwork' / 'demo' / 'shim.js').read_text(encoding='utf-8')
    assert 'our own renders from the LDraw model of 6085-1' in text and 'Set pictures: Rebrickable' in text
