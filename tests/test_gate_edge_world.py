"""The screen gate's `edge` worlds (#268, decision 595): synthetic data for the approved states that were untested for want of data or a seam.

The approved baselines are Linux renders that cannot be re-made here, so the three older worlds must not change by a single row: the first test
fingerprints their built databases (every table's rows, ids and build-time stamps masked, rows sorted) and compares them with the fingerprints taken
on origin/main before the edge worlds existed. The module is in the `rendered` group: the gate's world folder is shared."""
import datetime as dt
import hashlib
import http.cookiejar
import io
import json
import os
import sys
import re
import sqlite3
import tempfile
import urllib.request
import uuid
from contextlib import closing
from pathlib import Path

import pytest

from PIL import Image

from brickwork.core import saved_views
from brickwork.core.admin import database
from brickwork.demo import gate_edge, showcase
from brickwork.demo.clock import FIXED_NOW
from scripts import screen_gate as gate
from tests import rendered

pytestmark = rendered.group

HEX = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{32}|[0-9a-f]{64}')
STAMP = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z')
CEILING = FIXED_NOW + dt.timedelta(days=7)
SKIPPED = {('catalogue.db', 'build')}     # the build row holds the byte sizes of the dump files, which depend on the zlib in use


def mask(value):
    if isinstance(value, bytes):
        return value.hex()
    if not isinstance(value, str):
        return repr(value)
    def late(m):
        return '#T' if dt.datetime.fromisoformat(m.group(0).replace('Z', '+00:00')) > CEILING else m.group(0)   # the build moment: a stamp the demo clock never gives
    return STAMP.sub(late, HEX.sub('#', value))


def fingerprint(name):
    """{database file: {table: sha256 of its sorted, masked rows}} of the world `name` built by the gate's own build_store."""
    result = {}
    with tempfile.TemporaryDirectory() as scratch:
        store = Path(scratch) / 'brickwork.db'
        gate.build_store(name, store)
        for file in ('brickwork.db', 'catalogue.db'):
            with closing(sqlite3.connect(Path(scratch) / file)) as db:
                tables = sorted(r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"))
                result[file] = {}
                for table in tables:
                    if (file, table) in SKIPPED:
                        continue
                    rows = sorted('|'.join(mask(v) for v in row) for row in db.execute(f'SELECT * FROM "{table}"'))
                    result[file][table] = hashlib.sha256('\n'.join(rows).encode()).hexdigest()
    return result


def digest(name):
    prints = fingerprint(name)
    return hashlib.sha256(repr(sorted((f, sorted(t.items())) for f, t in prints.items())).encode()).hexdigest()


# Refreshed for schema 4.5 (#25): the 4.5 step adds only triggers; only the schema version row and the two empty instruction tables differ from 4.3.
# Verified against the previous fingerprints after removing those empty tables and restoring the version to 4.3.
# Refreshed for schema 4.6 (#25 slice 2): the 4.6 step adds two nullable columns to instruction_file; compared table by table with main at 4.5, only `meta` (the version row) differs in each world.
# Refreshed for schema 4.7 (#489): `copy.checked_by` is a new NULL column and a check receipt names it; compared table by table with main at 4.6, only `meta`, `copy` and `event` differ in each world, catalogue.db not at all.
# Refreshed for #503 (23.11.): the extras world seeds a new collection's freshness rules (admin.seed_freshness) so a price can be stale; with that call
# switched off the digest is the 4.7 value below unchanged, so the 15 source_freshness rows are the only difference.
# Refreshed for schema 4.8 (#551): `added_via` on copy, stock and wish ('hand' for every row the worlds make through the app's routes), the
# `origin` and `synced_from` tables, and receipts that carry the column; compared table by table with main at 4.7, only `meta`, `copy`, `stock`,
# `wish`, `event`, `origin` and `synced_from` differ in each world, catalogue.db not at all. Refreshed again when the channels (`api`, `cli`,
# `mcp`) joined `origin`: only the three `origin` rows are new.
# Refreshed for schema 4.9 (#690): `copy.rating` and `wish.priority` are new NULL columns; compared table by table with main at 4.8, only `meta`,
# `copy` and `wish` differ in each world, catalogue.db not at all. Refreshed again when the 4.9 step added the `brickowl` source row (#522): with that
# one row left out of the `source` table the digests are the ones above, so the row is the only difference.
# Refreshed for #525 (01.12.): the showcase world saves BrickLink's step 2 with store lots read (`showcase.Layer.bricklink_choices`); with that
# call switched off the showcase and extras digests are the previous ones, so the one `setting` row is the only difference.
# Refreshed for #1098 (03.12.): catalogue.db gains the empty tables `ldraw_part` and `ldraw_color` (the worlds' dumps carry no LDraw files), and
# the build's counts, which the collection's `catalogue_build` copies, gain an `ldraw` entry; compared table by table with main, only those three
# tables differ in each of the three worlds.
# Refreshed for #1099 (06.12.): the collection database gains the empty table `set_model`; compared table by table with the branch's base commit, only that table and the schema version row in `meta` differ in each of the three worlds.
# Refreshed for #1508 (14.12.): the collection database gains the empty table `copy_part_substitute` (stand-ins); with that table left out of
# the fingerprint the digests are the ones above, so the new table is the only difference in each of the three worlds.
# Refreshed for schema 4.11 (#1547): the stand-ins table moved to its own step; compared table by table with main, only the schema version row in
# `meta` differs in each of the three worlds.
# Refreshed for #1575 (16.12.): a check answer that lowers a line's found count below its stored damaged count now lowers damaged too; the showcase
# and extras worlds hold such a line, so compared table by table with main, only `copy_part` (the damaged column) and `event` (its receipt) differ in
# those two worlds, the demo world and catalogue.db not at all.
# Refreshed for schema 4.12 (#1649): the 4.12 step adds `source_stock_id` to copy_part_substitute and its index; compared table by table with main,
# only the schema version row in `meta` differs in each of the three worlds (the worlds hold no stand-ins).
# Refreshed for #1671: an automatically queued picture job carries `auto` in its payload; compared row by row with main, that flag on the
# 7 such jobs of the showcase and extras worlds is the only difference.
# Refreshed for #1757: every new collection gets the `meta` row `price_trim` = `done`; that row is the only difference from main in each world.
# Refreshed for schema 4.13 (#1819): `copy.build_state` is a new NULL column and `copy_lending` a new empty table; compared table by table with
# main, only `meta` (the version row), `copy` (that column) and the new table differ in each world, catalogue.db not at all.
# Refreshed for schema 4.14 (#1554): four new columns on `set_model`, which is empty in these worlds; compared table by table with the commit before,
# only the schema version row in `meta` differs in each world, catalogue.db not at all.
# Refreshed for schema 4.15 (#13): `copy.custom_version_id` is a new NULL column and the three `custom_item` tables are new and empty; compared table
# by table with main, only `meta` (the version row), `copy` (that column) and the new tables differ in each world, catalogue.db not at all.
# Refreshed for schema 4.16 (#1458): the table instruction_folder_file is new and empty; compared table by table with main, only meta (the version row) and the new table differ in each world, catalogue.db not at all.
# Refreshed for schema 4.17 (#2016): the table saved_view is new and empty; compared table by table with main, only meta (the version row) and the new table differ in each world, catalogue.db not at all.
# Refreshed for schema 4.18 (#2052): copy.kept_copies is a new NULL column; compared table by table with main, only meta (the version row) and copy (that column) differ in each world, catalogue.db not at all.
# Refreshed for #2112 (01.01.): catalogue.db gains the table set_fact, which the build fills; with that table left out of the fingerprint the digests are the ones above, so it is the only difference in each world.
BEFORE = {
    'demo': '19376c5dd490835b91b1a9967377c0d127827c59fb8cee5e3c8da9ac2fe0c8b9',
    'showcase': '8e8441e7fd3ef5a545017872abf1c571d44413a89872cae8ff4a9632f2092874',
    'extras': 'ef80c87ee6ae63675c07d919fb35dca6bf54d827222dffe5c7f013be1380a3c1',
}


@pytest.mark.parametrize('name', ['demo', 'showcase', 'extras'])
def test_the_older_worlds_are_unchanged(name):
    assert digest(name) == BEFORE[name]




# ---------- the edge worlds' data ----------

@pytest.fixture(scope='module')
def stores(tmp_path_factory):
    """The built databases of the edge worlds (built once)."""
    built = {}
    for name in ('edge', 'edge-empty'):
        folder = tmp_path_factory.mktemp(name)
        gate.build_store(name, folder / 'brickwork.db')
        db = sqlite3.connect(folder / 'brickwork.db')
        db.row_factory = sqlite3.Row
        db.execute('ATTACH DATABASE ? AS catalogue', (str(folder / 'catalogue.db'),))
        built[name] = db
    yield built
    for db in built.values():
        db.close()


def count(db, sql, *args):
    return db.execute(sql, args).fetchone()[0]


def test_the_edge_world_holds_the_extras_world_and_its_additions(stores):
    db = stores['edge']
    assert count(db, "SELECT count(*) FROM wish WHERE id='wish-usd-pier'") == 1           # the extras layer's dollar wish
    assert count(db, 'SELECT count(*) FROM copy') == 26                                  # the showcase's 25 copies and the spare copy
    for number in gate_edge.KINDS:
        assert count(db, 'SELECT count(*) FROM stock s JOIN catalogue.item i ON i.id=s.item_id WHERE i.born_key=?', number) == 1


def test_the_spare_copy_has_spare_lines_and_a_check_that_said_yes_to_them(stores):
    db = stores['edge']
    assert count(db, 'SELECT count(*) FROM copy_part WHERE copy_id=? AND is_spare=1', gate_edge.SPARE_COPY) == 3
    assert count(db, 'SELECT count(*) FROM copy_part WHERE copy_id=? AND is_spare=0', gate_edge.SPARE_COPY) == 14
    check = db.execute('SELECT spares, finished, session_json FROM part_check WHERE copy_id=?', (gate_edge.SPARE_COPY,)).fetchone()
    session = json.loads(check['session_json'])
    assert check['spares'] == 'yes' and not check['finished']
    assert len(session['order']) == 17 and session['cursor'] == 14                        # the fourteen required lines answered, the first spare line is next
    assert sum(1 for t in session['order'] if session['answers'].get(t) == 'answered') == 14


def test_two_incomplete_copies_are_pinned(stores):
    db = stores['edge']
    pinned = {r[0] for r in db.execute('SELECT id FROM copy WHERE pinned=1')}
    assert pinned == {showcase.uid('copy', number, letter) for number, letter in gate_edge.PINNED}


def test_the_listing_box_has_a_listing_and_no_sale_and_the_booklet_has_no_price(stores):
    db = stores['edge']
    box = db.execute('SELECT item_id FROM stock s JOIN catalogue.item i ON i.id=s.item_id WHERE i.born_key=?', (gate_edge.LISTING_BOX[0],)).fetchone()[0]
    rows = db.execute('SELECT o.guide, o.sold FROM price_observation o WHERE o.item_id=?', (box,)).fetchall()
    assert [(r['guide'], r['sold']) for r in rows] == [('stock', 0)]
    bare = db.execute('SELECT item_id FROM stock s JOIN catalogue.item i ON i.id=s.item_id WHERE i.born_key=?', (gate_edge.BARE_BOOKLET[0],)).fetchone()[0]
    assert count(db, 'SELECT count(*) FROM price_observation WHERE item_id=?', bare) == 0


def test_the_import_sets_are_in_the_catalogue_and_nobody_owns_or_wishes_for_them(stores):
    db = stores['edge']
    for number, *_ in gate_edge.IMPORT_SETS:
        item = db.execute("SELECT id FROM catalogue.item WHERE born_namespace='sets' AND born_key=?", (number,)).fetchone()
        assert item
        assert count(db, 'SELECT count(*) FROM copy WHERE item_id=?', item[0]) == 0
        assert count(db, 'SELECT count(*) FROM wish WHERE item_id=?', item[0]) == 0
        assert count(db, 'SELECT count(*) FROM stock WHERE item_id=?', item[0]) == 0


def test_the_empty_world_owns_nothing_and_keeps_the_catalogue(stores):
    db = stores['edge-empty']
    for table in ('copy', 'copy_part', 'stock', 'wish', 'part_check'):
        assert count(db, f'SELECT count(*) FROM {table}') == 0, table
    assert count(db, "SELECT count(*) FROM catalogue.item WHERE born_key='99101-1'") == 1          # the sets are in the catalogue, nobody owns one


# ---------- the seams ----------

def test_the_staged_transport_answers_the_recognition_and_nothing_else():
    class Request:
        full_url = 'https://api.brickognize.com/predict/parts/'
    reply = gate_edge.transport(Request())
    assert [(i['id'], i['score']) for i in reply['items']] == list(gate_edge.RECOGNISED) and {i['type'] for i in reply['items']} == {'part'}
    Request.full_url = 'https://api.bricklink.com/api/store/v1/items'
    with pytest.raises(OSError):
        gate_edge.transport(Request)


def test_the_edge_seams_switch_on_for_the_edge_worlds_only_and_are_put_back():
    import os
    from brickwork.core.sources import base
    original = base.transport
    key = next(iter(gate_edge.KEYS))
    before = os.environ.get(key)
    for name in ('demo', 'showcase', 'extras'):
        with gate.edge_seams(name):
            assert base.transport is original and os.environ.get(key) == before
    for name in ('edge', 'edge-read-only', 'edge-empty'):
        with gate.edge_seams(name):
            assert base.transport is gate_edge.transport and os.environ[key] == gate_edge.KEYS[key]
        assert base.transport is original and os.environ.get(key) == before
    with pytest.raises(RuntimeError):
        with gate.edge_seams('edge'):
            raise RuntimeError('a world that fails to build')
    assert base.transport is original and os.environ.get(key) == before


def fetch(opener, url, data=None, headers=None):
    request = urllib.request.Request(url, data=data, headers=headers or {})
    with opener.open(request) as reply:
        return reply.read().decode()


def test_the_edge_world_is_served_with_its_seams_and_only_there():
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    with gate.world('edge') as base_url:
        item = fetch(opener, base_url + '/collection/item/instructions/99872-1')
        assert 'data-bc-fetch-prices' in item and 'Needs a BrickLink key' not in item              # Update price is offered, as it is with a key
        assert 'Read only' not in fetch(opener, base_url + '/collection/P')
        page = fetch(opener, base_url + '/workbench/part-to-inventory')
        csrf = re.search(r'data-csrf="([^"]+)"', page).group(1)
        picture = io.BytesIO()
        Image.new('RGB', (24, 24), 'gray').save(picture, format='PNG')
        boundary = 'gate' + uuid.uuid4().hex
        body = b''.join([f'--{boundary}\r\nContent-Disposition: form-data; name="csrf_token"\r\n\r\n{csrf}\r\n'.encode(),
                         f'--{boundary}\r\nContent-Disposition: form-data; name="endpoint"\r\n\r\nparts\r\n'.encode(),
                         f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="p.png"\r\nContent-Type: image/png\r\n\r\n'.encode(),
                         picture.getvalue(), f'\r\n--{boundary}--\r\n'.encode()])
        reply = json.loads(fetch(opener, base_url + '/workbench/part-to-inventory/detect', body, {'Content-Type': 'multipart/form-data; boundary=' + boundary}))
        assert [c['item_no'] for c in reply['candidates']] == [n for n, _ in gate_edge.RECOGNISED] and reply['unresolved'] == []
    with gate.world('extras') as base_url:
        assert 'data-bc-fetch-prices' not in fetch(opener, base_url + '/collection/item/instructions/99801-1')   # no key in the older worlds: Update price stays disabled


def test_the_read_only_world_says_so_and_the_empty_world_has_no_copies():
    opener = urllib.request.build_opener()
    with gate.world('edge-read-only') as base_url:
        assert 'Read only' in fetch(opener, base_url + '/collection/P')
    with gate.world('edge-empty') as base_url:
        assert 'No copies to check yet.' in fetch(opener, base_url + '/workbench/check-parts')


# ---------- the states ----------

NEW = {('16-Module-states', 'loading'), ('16-Module-states', 'error'), ('16-Module-states', 'listings-only'), ('19-Item-lists', 'read-only'),
       ('20-Add-into-a-lot', 'import-progress'), ('31-Part-to-inventory', 'has-a-sticker'), ('35-Orders-capabilities', 'xml-link'),
       ('36-Check-this-copy', 'no-copies'), ('36-Check-this-copy', 'save-error'), ('36-Check-this-copy', 'javascript-off'),
       ('39-Include-spare-parts', 'spare-pass'), ('44-Complete-sets', 'pins')}


# #57: the Value module and Paid vs value states, in their own world (`edge-value`: the edge world plus gate_edge.ValueLayer), added as candidates, approved on 13.11.
VALUE = {('10-Set-detail', s) for s in ('value-loss', 'value-no-price', 'value-no-quote', 'value-override', 'value-stale', 'value-other-currency')} | {
    ('49-Statistics', 'paid-vs-value'), ('49-Statistics', 'insurance-report'), ('49-Statistics', 'insurance-report-empty')}


def test_the_value_states_use_the_edge_value_world_or_the_empty_one_and_are_built():
    states = {(e['screen'], e['state']): e for e in gate.load()['states']}
    assert VALUE <= set(states)
    for key in VALUE:
        assert states[key]['world'] in ('edge-value', 'edge-empty') and states[key]['built'] is True and isinstance(states[key]['approved'], bool), key   # approved by Ulf on 13.11. (decision 602); a state that moves is approved again by him


def test_the_new_states_are_built_in_a_known_world():
    states = {(e['screen'], e['state']): e for e in gate.load()['states']}
    assert NEW <= set(states)
    for key in NEW:
        entry = states[key]
        assert entry['built'] is True and isinstance(entry['approved'], bool), key         # approved by the maintainer on 12.11. (decision 600); a state that moves is approved again by him
        assert entry['world'] in gate.WORLDS and entry['path'].startswith('/'), key
    assert {k for k in NEW if states[k].get('javascript') is False} == {('36-Check-this-copy', 'javascript-off')}
    assert {k for k in NEW if not states[k]['world'].startswith('edge')} == {('35-Orders-capabilities', 'xml-link'), ('36-Check-this-copy', 'save-error'),
                                                                               ('36-Check-this-copy', 'javascript-off')}     # script-only states add no data, so they use the showcase


# #25 slice 2: the booklet preview states, each on its own set of the edge-instructions world.
BOOKLETS = {('10-Set-detail', f'booklet-thumbnails-{k}') for k in ('ready', 'pending', 'failed', 'single', 'archived')}


# #303: parts into one lot, and sets bought together. 'add-part-lot' was listed as not built before.
BOUGHT = {('20-Add-into-a-lot', 'add-part-lot'), ('47-Add', 'sets-bought-together')}


FOLDER = {('b255-instruction-folder', ''), ('b256-instruction-folder-states', 'choose-a-set'), ('b257-set-booklets-from-folder', '')}


def test_the_folder_world_holds_linked_open_ignored_and_missing_files():
    """The world of the instruction folder screens (#1995): what the app's own two scans made of the invented PDFs."""
    with tempfile.TemporaryDirectory() as scratch:
        store = Path(scratch) / 'brickwork.db'
        gate.build_store('edge-folder', store)
        with closing(sqlite3.connect(store)) as db:
            rows = {path: (file_id is not None, ignored is not None, missing is not None) for path, file_id, ignored, missing in
                    db.execute('SELECT path, file_id, ignored_at, missing_at FROM instruction_folder_file')}
    linked, ignored, missing = ({path for path, row in rows.items() if row[n]} for n in range(3))
    files = gate_edge.FOLDER_FILES
    assert set(rows) == set(files)
    assert linked == set(files[:4])                      # three booklets of one set and one of another
    assert ignored == {files[6]} and missing == {files[2], files[7]}


def test_the_views_world_holds_a_view_with_sets_and_an_empty_one():
    """The saved view pictures (#545) read their views from the world; a picture that made its own changed the pictures after it."""
    with tempfile.TemporaryDirectory() as scratch:
        store = Path(scratch) / 'brickwork.db'
        gate.build_store('showcase-views', store)
        with database(store) as db:
            views = saved_views.listing(db)
    counts = {view['name']: view['count'] for view in views}
    assert counts['Incomplete in Shelf A2'] > 0 and counts['Missing more than 50'] == 0
    assert {e['path'].partition('?view=')[2] for e in gate.load()['states'] if e.get('world') == 'showcase-views'} == {view['id'] for view in views}
    assert not [e['screen'] for e in gate.load()['states'] if '/collection/views/create' in e.get('script', '')]


def test_only_the_new_states_use_an_edge_world():
    """No state approved before the edge worlds existed was moved into one: its baseline would then depend on the edge data."""
    assert {(e['screen'], e['state']) for e in gate.load()['states'] if e.get('world', '').startswith('edge')} <= NEW | VALUE | SOURCE | FIGURES | LABELS | {('48-Tools-and-admin', 'find-instructions-read-only')} | BOOKLETS | BOUGHT | FOLDER


def test_the_states_of_303_are_built_in_the_edge_world():
    states = {(e['screen'], e['state']): e for e in gate.load()['states']}
    for key in BOUGHT:
        entry = states[key]
        assert entry['built'] is True and entry['world'] == 'edge' and isinstance(entry['approved'], bool), key
        assert 'reason' not in entry, key                                  # the reason said what was missing while the state was not built


# Two captures of one state agree to 0.01 % of the pixels in CI (the limit stays strict there). On a Mac a picture is sometimes rasterised differently from one
# capture to the next, measured at 0.02 % (the Set Inspector's set picture, a sticker part), in a different state each run; a Mac run may differ by 0.05 %.
# The push run on main is the judge if the local value ever hides a real regression (wiki-agent, 2026-11-20).
SAME_TWICE_LOCAL = 0.0005   # 0.05 % of the pixels


def same_twice_limit():
    """Strict (0.01 %) in CI, on Linux and when BW_GATE_STRICT=1; the wider limit only on a developer Mac (the noise was measured there)."""
    in_ci = os.environ.get('CI', '').lower() not in ('', '0', 'false', 'no')
    if in_ci or not sys.platform.startswith('darwin') or os.environ.get('BW_GATE_STRICT') == '1':
        return gate.TOLERANCE['pixels'] / 5
    return SAME_TWICE_LOCAL


def test_the_edge_states_render_the_same_twice(tmp_path, monkeypatch):
    """Each new state is captured twice at one size (the scripts, the staged recognition and the staged progress included): the two captures agree
    (0.01 % in CI and on Linux, 0.05 % on a developer Mac, SAME_TWICE_LOCAL)."""
    chrome = rendered.chrome(pinned=True)
    monkeypatch.setattr(gate, 'WIDTHS', (1440,))
    monkeypatch.setattr(gate, 'THEMES', ('light',))
    entries = [e for e in gate.load()['states'] if (e['screen'], e['state']) in NEW]
    assert len(entries) == len(NEW)
    first = gate.render(entries, lambda e, w, t: tmp_path / '1' / gate.filename(e['screen'], e['state'], w, t), chrome)
    second = gate.render(entries, lambda e, w, t: tmp_path / '2' / gate.filename(e['screen'], e['state'], w, t), chrome)
    for one, two in zip(first, second):
        result = gate.compare_images(one, two)
        limit = same_twice_limit()
        assert not result['size_differs'] and result['share'] <= limit, (one.name, result)


def test_a_capture_without_javascript_does_not_leak_into_the_next_one(tmp_path):
    """One Chrome session, three jobs of the same page: scripts off, on, off. The first and third show the no-script page, the second the scripted one."""
    chrome = rendered.chrome(pinned=True)
    path = '/workbench/check-parts/60b6e39e-1532-5baf-a0df-08566d2328a2'
    with gate.world('showcase', [path]) as base_url:
        jobs = [{'url': base_url + path, 'out': str(tmp_path / f'{n}.png'), 'width': 1024, 'theme': 'light', 'max': 1600, **extra}
                for n, extra in enumerate(({'javascript': False}, {}, {'javascript': False}))]
        gate.run_jobs(jobs, str(tmp_path), chrome)
    off1, on, off2 = (tmp_path / f'{n}.png' for n in range(3))
    assert gate.compare_images(off1, off2)['share'] <= gate.TOLERANCE['pixels']
    assert gate.compare_images(off1, on)['share'] > gate.TOLERANCE['pixels'] or gate.compare_images(off1, on)['size_differs']


# #54: the order list's source states, in the `edge-order` world (the edge world plus element ids in the catalogue), added as candidates.
SOURCE = {('43-Complete-sets', 'order-missing-parts-source'), ('43-Complete-sets', 'order-missing-parts-pick-a-brick')}


def test_the_source_states_use_the_edge_order_world_and_are_built():
    states = {(e['screen'], e['state']): e for e in gate.load()['states']}
    assert SOURCE <= set(states)
    for key in SOURCE:
        assert states[key]['world'] == 'edge-order' and states[key]['built'] is True and isinstance(states[key]['approved'], bool), key


def test_the_edge_order_world_adds_element_ids_to_the_catalogue_and_nothing_else():
    plain, order = fingerprint('edge'), fingerprint('edge-order')
    assert plain['brickwork.db'] == order['brickwork.db']
    assert {t for t in order['catalogue.db'] if order['catalogue.db'][t] != plain['catalogue.db'].get(t)} == {'element'}


FIGURES = {('12-Minifigure-detail', state) for state in ('comparison-filled', 'comparison-whole-figure', 'comparison-partly-priced')} | {
    ('43-Complete-sets', state) for state in ('figures-filled', 'figures-empty', 'figures-all-complete', 'figures-needs-evidence')}


LABELS = {('34-Storage', 'labels-' + state) for state in ('ready', 'two-sheets', 'error')}


def test_the_instruction_world_has_each_preview_state(tmp_path):
    """#25 slice 2: the sets of edge-instructions carry booklets as ready, pending (no job has run), failed (a corrupt PDF), one alone, and one archived."""
    store = tmp_path / 'brickwork.db'
    gate.build_store('edge-instructions', store)
    with closing(sqlite3.connect(store)) as db:
        db.row_factory = sqlite3.Row
        with closing(sqlite3.connect(tmp_path / 'catalogue.db')) as cat:
            ids = {number: item for number, item in cat.execute("SELECT born_key, id FROM item WHERE born_namespace='sets'")}
        seen = {number: sorted((r['thumbnail_state'], bool(r['archived_at'])) for r in db.execute('SELECT * FROM instruction_file WHERE item_id=?', (ids[number],)))
                for number in ('99101-1', '99102-1', '99103-1', '99104-1', '99105-1')}
    assert seen == {'99101-1': [('ready', False)] * 3, '99102-1': [('pending', False)] * 2, '99103-1': [('failed', False), ('ready', False)],
                    '99104-1': [('ready', False)], '99105-1': [('ready', False), ('ready', False), ('ready', True)]}
