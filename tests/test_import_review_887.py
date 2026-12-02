"""#887 own import undo of a system status flag. Invented data."""
from contextlib import closing
from copy import deepcopy
import json
import sqlite3
from xml.etree import ElementTree as ET

import pytest

from brickwork.core import export_page, import_page, own_export, own_import, undo, wishlists
from brickwork.core.connect import connect
from brickwork.core.importer import bricktracker_upgrade
from tests.app4 import app4, coll, make_pair, pair, world  # noqa: F401
from tests.importer.test_bricktracker_import import put


def _fresh_db(tmp_path):
    empty_dir = tmp_path / 'empty'
    empty_dir.mkdir()
    return make_pair(empty_dir, rich=True)


def test_undo_after_import_with_a_system_status_flag(coll, world, tmp_path):
    """Undo may archive an imported system flag: the flag check forbids system=1 with archived_at."""
    flag_id = 'flag-system-887'
    flag_name = 'Review status 887'
    coll.db.execute(
        'INSERT INTO main.flag(id,name,kind,shown_on_grid,system,created_at) VALUES(?,?,?,?,?,?)',
        (flag_id, flag_name, 'status', 1, 1, '2026-10-26T12:00:00Z'),
    )
    coll.db.execute('INSERT INTO main.copy_flag(copy_id, flag_id) VALUES(?, ?)', (world.copy_a, flag_id))
    coll.db.commit()
    content = own_export.build(coll.db)['content']

    with closing(connect(_fresh_db(tmp_path))) as db:
        copies_before = {r[0] for r in db.execute('SELECT id FROM main.copy WHERE archived_at IS NULL')}
        planned = own_import.plan(db, content)
        applied = own_import.apply(db, planned['id'], queue=False)
        assert applied['already_applied'] is False
        receipt = json.loads(db.execute('SELECT new_value FROM main.event WHERE id=?', (applied['event_id'],)).fetchone()[0])
        assert len(receipt['copies']) > 0

        imported_flag = db.execute(
            "SELECT id, system, archived_at FROM main.flag WHERE name=? AND kind='status'", (flag_name,)
        ).fetchone()
        assert imported_flag is not None
        assert imported_flag['id'] in receipt['flags']
        assert imported_flag['system'] == 1 and imported_flag['archived_at'] is None
        assert db.execute('SELECT 1 FROM main.copy_flag WHERE flag_id=? LIMIT 1', (imported_flag['id'],)).fetchone() is not None
        assert {r[0] for r in db.execute('SELECT id FROM main.copy WHERE archived_at IS NULL')} > copies_before

        undo.undo_event(db, applied['event_id'])

        archived = db.execute('SELECT system, archived_at FROM main.flag WHERE id=?', (imported_flag['id'],)).fetchone()
        assert archived['archived_at'] is not None
        assert archived['system'] == 0
        assert db.execute('SELECT 1 FROM main.copy_flag WHERE flag_id=? LIMIT 1', (imported_flag['id'],)).fetchone() is None
        assert {r[0] for r in db.execute('SELECT id FROM main.copy WHERE archived_at IS NULL')} == copies_before
        assert all(db.execute('SELECT archived_at FROM main.copy WHERE id=?', (copy_id,)).fetchone()[0] is not None
                   for copy_id in receipt['copies'])
        assert db.execute('SELECT 1 FROM main.event_undo WHERE event_id=?', (applied['event_id'],)).fetchone() is not None
        # The source flag was never system=0 or archived by the target's Undo.
        source_flag = coll.db.execute('SELECT system, archived_at FROM main.flag WHERE id=?', (flag_id,)).fetchone()
        assert source_flag['system'] == 1 and source_flag['archived_at'] is None


def test_rebrickable_parts_csv_with_duplicate_spare_row(tmp_path):
    csv_data = b'part_num,color_id,quantity,is_spare\n3023,15,4,False\n3023,15,1,True\n'
    with closing(connect(_fresh_db(tmp_path))) as db:
        meta = import_page.create(db, 'rebrickable_csv', 'parts.csv', data=csv_data)
        preview = import_page.preview(db, meta['id'])
        assert preview['counts']['new'] == 2
        result = import_page.run(db, meta['id'])
        assert result['stage'] == 'done'
        assert result['counts'] == {'read': 2, 'new': 2, 'changed': 0, 'same': 0, 'not_matched': 0}
        stock_total = db.execute(
            "SELECT coalesce(sum(quantity), 0) FROM main.stock WHERE archived_at IS NULL AND added_via='rebrickable_csv'"
        ).fetchone()[0]
        assert stock_total == 5


def test_rebrickable_sets_csv_with_duplicate_set_adds_two_copies(tmp_path):
    csv_data = b'set_num,quantity\n1000-2,1\n1000-2,1\n'
    with closing(connect(_fresh_db(tmp_path))) as db:
        before = db.execute('SELECT count(*) FROM main.copy WHERE archived_at IS NULL').fetchone()[0]
        meta = import_page.create(db, 'rebrickable_csv', 'sets.csv', data=csv_data)
        preview = import_page.preview(db, meta['id'])
        assert preview['counts']['new'] == 2
        result = import_page.run(db, meta['id'])
        assert result['stage'] == 'done'
        assert result['counts'] == {'read': 2, 'new': 2, 'changed': 0, 'same': 0, 'not_matched': 0}
        assert db.execute("SELECT count(*) FROM main.copy WHERE archived_at IS NULL AND added_via='rebrickable_csv'").fetchone()[0] == 2
        assert db.execute('SELECT count(*) FROM main.copy WHERE archived_at IS NULL').fetchone()[0] == before + 2


def test_bricklink_wanted_xml_with_duplicate_set_adds_wish_quantities(tmp_path):
    xml_data = (
        b'<WANTEDLIST>'
        b'<ITEM><ITEMTYPE>S</ITEMTYPE><ITEMID>1000-2</ITEMID><MINQTY>2</MINQTY><CONDITION>N</CONDITION></ITEM>'
        b'<ITEM><ITEMTYPE>S</ITEMTYPE><ITEMID>1000-2</ITEMID><MINQTY>3</MINQTY><CONDITION>U</CONDITION></ITEM>'
        b'</WANTEDLIST>'
    )
    with closing(connect(_fresh_db(tmp_path))) as db:
        before = db.execute('SELECT coalesce(sum(quantity), 0) FROM main.wish WHERE archived_at IS NULL').fetchone()[0]
        meta = import_page.create(db, 'bricklink_xml', 'wanted.xml', data=xml_data)
        preview = import_page.preview(db, meta['id'])
        assert preview['counts']['new'] == 2
        result = import_page.run(db, meta['id'])
        assert result['stage'] == 'done'
        assert result['counts'] == {'read': 2, 'new': 2, 'changed': 0, 'same': 0, 'not_matched': 0}
        assert db.execute("SELECT coalesce(sum(quantity), 0) FROM main.wish WHERE archived_at IS NULL AND added_via='bricklink_xml'").fetchone()[0] == 5
        assert db.execute('SELECT coalesce(sum(quantity), 0) FROM main.wish WHERE archived_at IS NULL').fetchone()[0] == before + 5


def test_rebrickable_parts_duplicate_across_chunk_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr(import_page, 'MAX_REVIEW', 1)
    csv_data = b'part_num,color_id,quantity,is_spare\n3023,15,4,False\n3023,15,1,True\n'
    with closing(connect(_fresh_db(tmp_path))) as db:
        meta = import_page.create(db, 'rebrickable_csv', 'parts.csv', data=csv_data)
        preview = import_page.preview(db, meta['id'])
        assert preview['counts']['new'] == 2
        result = import_page.run(db, meta['id'])
        assert result['stage'] == 'done'
        assert result['counts'] == {'read': 2, 'new': 2, 'changed': 0, 'same': 0, 'not_matched': 0}
        assert len(result['batches']) == 2
        stock_total = db.execute(
            "SELECT coalesce(sum(quantity), 0) FROM main.stock WHERE archived_at IS NULL AND added_via='rebrickable_csv'"
        ).fetchone()[0]
        assert stock_total == 5


def _one_set_tracker(path, version=30):
    with closing(sqlite3.connect(path)) as db:
        bricktracker_upgrade.apply(db, 0, version)
        db.execute('PRAGMA foreign_keys=OFF')
        put(db, 'bricktracker_sets', id='copy-1', set='1000-1')
        db.commit()
    return path


def test_bricktracker_duplicate_set_stays_one_copy_and_counts_as_same(tmp_path):
    """R5-3: a BrickTracker row the preview marks 'already here' must not be added by the run."""
    data = _one_set_tracker(tmp_path / 'app.db').read_bytes()

    with closing(connect(_fresh_db(tmp_path))) as db:
        probe = import_page.create(db, 'bricktracker', 'probe.db', data=data)
        _work, probe_plan = import_page.bricktracker.load_plan(db, probe['plan_id'])
        copies = [row for row in probe_plan.get('rows') or [] if row.get('kind') == 'copy']
        assert len(copies) == 1 and copies[0]['number'] == '1000-1'

        owned = import_page.create(db, 'rebrickable_csv', 'sets.csv', data=b'set_num,quantity\n1000-1,1\n')
        assert import_page.run(db, owned['id'])['counts']['new'] == 1
        before = db.execute('SELECT count(*) FROM main.copy WHERE archived_at IS NULL').fetchone()[0]

        meta = import_page.create(db, 'bricktracker', 'app.db', data=data)
        preview = import_page.preview(db, meta['id'])
        assert preview['counts'] == {'read': 1, 'new': 0, 'changed': 0, 'same': 1, 'not_matched': 0}
        assert [row['state'] for row in preview['items']] == ['same']

        result = import_page.run(db, meta['id'])
        assert result['stage'] == 'done' and result['duplicate'] is False
        assert result['counts'] == preview['counts']
        assert result['counts']['new'] == 0
        assert db.execute('SELECT count(*) FROM main.copy WHERE archived_at IS NULL').fetchone()[0] == before


def test_wished_sets_are_new_when_imported_as_owned(tmp_path):
    xml_data = (
        b'<WANTEDLIST>'
        b'<ITEM><ITEMTYPE>S</ITEMTYPE><ITEMID>1000-1</ITEMID><MINQTY>1</MINQTY><CONDITION>N</CONDITION></ITEM>'
        b'<ITEM><ITEMTYPE>S</ITEMTYPE><ITEMID>1000-2</ITEMID><MINQTY>1</MINQTY><CONDITION>U</CONDITION></ITEM>'
        b'</WANTEDLIST>'
    )
    csv_data = b'set_num,quantity\n1000-1,1\n1000-2,1\n'
    with closing(connect(_fresh_db(tmp_path))) as db:
        wished = import_page.create(db, 'bricklink_xml', 'wanted.xml', data=xml_data)
        assert import_page.run(db, wished['id'])['counts']['new'] == 2
        before = db.execute('SELECT count(*) FROM main.copy WHERE archived_at IS NULL').fetchone()[0]

        meta = import_page.create(db, 'rebrickable_csv', 'sets.csv', data=csv_data)
        preview = import_page.preview(db, meta['id'])
        assert preview['counts'] == {'read': 2, 'new': 2, 'changed': 0, 'same': 0, 'not_matched': 0}
        assert [row['state'] for row in preview['items']] == ['new', 'new']

        result = import_page.run(db, meta['id'])
        assert result['stage'] == 'done'
        assert result['counts'] == preview['counts']
        assert db.execute("SELECT count(*) FROM main.copy WHERE archived_at IS NULL AND added_via='rebrickable_csv'").fetchone()[0] == 2
        assert db.execute('SELECT count(*) FROM main.copy WHERE archived_at IS NULL').fetchone()[0] == before + 2


def test_owned_sets_are_new_when_imported_as_wished(tmp_path):
    csv_data = b'set_num,quantity\n1000-1,1\n1000-2,1\n'
    xml_data = (
        b'<WANTEDLIST>'
        b'<ITEM><ITEMTYPE>S</ITEMTYPE><ITEMID>1000-1</ITEMID><MINQTY>1</MINQTY><CONDITION>N</CONDITION></ITEM>'
        b'<ITEM><ITEMTYPE>S</ITEMTYPE><ITEMID>1000-2</ITEMID><MINQTY>1</MINQTY><CONDITION>U</CONDITION></ITEM>'
        b'</WANTEDLIST>'
    )
    with closing(connect(_fresh_db(tmp_path))) as db:
        owned = import_page.create(db, 'rebrickable_csv', 'sets.csv', data=csv_data)
        assert import_page.run(db, owned['id'])['counts']['new'] == 2
        before = db.execute('SELECT count(*) FROM main.wish WHERE archived_at IS NULL').fetchone()[0]

        meta = import_page.create(db, 'bricklink_xml', 'wanted.xml', data=xml_data)
        preview = import_page.preview(db, meta['id'])
        assert preview['counts'] == {'read': 2, 'new': 2, 'changed': 0, 'same': 0, 'not_matched': 0}
        assert [row['state'] for row in preview['items']] == ['new', 'new']

        result = import_page.run(db, meta['id'])
        assert result['stage'] == 'done'
        assert result['counts'] == preview['counts']
        assert db.execute("SELECT count(*) FROM main.wish WHERE archived_at IS NULL AND added_via='bricklink_xml'").fetchone()[0] == 2
        assert db.execute('SELECT count(*) FROM main.wish WHERE archived_at IS NULL').fetchone()[0] == before + 2


def test_brickset_multi_batch_undo_refusal_keeps_all_rows_and_undone_false(tmp_path):
    csv_data = (
        b'SetID,Number,Variant,Own,QtyOwned,QtyOwnedNew,QtyOwnedUsed,Want,QtyWanted\n'
        b'"1","1000","1","X","1","0","1","","0"\n'
        b'"2","1000","2","","0","0","0","X","1"\n'
    )
    with closing(connect(_fresh_db(tmp_path))) as db:
        copies_before = {r[0] for r in db.execute('SELECT id FROM main.copy WHERE archived_at IS NULL')}
        wishes_before = {r[0] for r in db.execute('SELECT id FROM main.wish WHERE archived_at IS NULL')}

        meta = import_page.create(db, 'brickset_csv', 'sets.csv', data=csv_data)
        result = import_page.run(db, meta['id'])
        assert result['stage'] == 'done'
        assert result['counts'] == {'read': 2, 'new': 2, 'changed': 0, 'same': 0, 'not_matched': 0}
        assert len(result['batches']) == 2

        new_copies = {r[0] for r in db.execute('SELECT id FROM main.copy WHERE archived_at IS NULL')} - copies_before
        new_wishes = {r[0] for r in db.execute('SELECT id FROM main.wish WHERE archived_at IS NULL')} - wishes_before
        assert len(new_copies) == 1 and len(new_wishes) == 1
        copy_id = next(iter(new_copies))
        wish_id = next(iter(new_wishes))

        qty = db.execute('SELECT quantity FROM main.wish WHERE id=?', (wish_id,)).fetchone()[0]
        db.execute('UPDATE main.wish SET quantity=? WHERE id=?', (qty + 1, wish_id))
        db.commit()

        with pytest.raises(ValueError, match='Item changed'):
            import_page.undo(db, meta['id'])

        assert db.execute('SELECT archived_at FROM main.copy WHERE id=?', (copy_id,)).fetchone()[0] is None
        assert db.execute('SELECT archived_at FROM main.wish WHERE id=?', (wish_id,)).fetchone()[0] is None
        assert import_page.load(db, meta['id'])['undone'] is False


def test_brickset_multi_batch_undo_archives_both_copy_and_wish(tmp_path):
    csv_data = (
        b'SetID,Number,Variant,Own,QtyOwned,QtyOwnedNew,QtyOwnedUsed,Want,QtyWanted\n'
        b'"1","1000","1","X","1","0","1","","0"\n'
        b'"2","1000","2","","0","0","0","X","1"\n'
    )
    with closing(connect(_fresh_db(tmp_path))) as db:
        copies_before = {r[0] for r in db.execute('SELECT id FROM main.copy WHERE archived_at IS NULL')}
        wishes_before = {r[0] for r in db.execute('SELECT id FROM main.wish WHERE archived_at IS NULL')}

        meta = import_page.create(db, 'brickset_csv', 'sets.csv', data=csv_data)
        result = import_page.run(db, meta['id'])
        assert result['stage'] == 'done'
        assert len(result['batches']) == 2

        new_copies = {r[0] for r in db.execute('SELECT id FROM main.copy WHERE archived_at IS NULL')} - copies_before
        new_wishes = {r[0] for r in db.execute('SELECT id FROM main.wish WHERE archived_at IS NULL')} - wishes_before
        assert len(new_copies) == 1 and len(new_wishes) == 1
        copy_id = next(iter(new_copies))
        wish_id = next(iter(new_wishes))


def test_bricklink_wanted_list_round_trip_keeps_both_conditions(coll, world, tmp_path):
    """A wishlist file with both conditions imports as one live wish, and its import undoes it."""
    wish_id = coll.add_wish(world.brick, colour=world.red, condition='new', quantity=2)
    ident, _event = wishlists.save(coll.db, data={'name': 'Round trip 887'})
    wishlists.transfer(coll.db, [wish_id], ident)
    built = export_page.build(coll.db, 'wishlist', ident, 'bricklink_xml')
    xml_bytes = built['content']

    root = ET.fromstring(xml_bytes)
    items = root.findall('ITEM')
    assert len(items) == 1                          # one live wish per part and colour in the exported list
    used = deepcopy(items[0])
    used.find('CONDITION').text = 'U'
    used.find('MINQTY').text = '3'
    root.append(used)
    root.tag = 'WANTEDLIST'                         # the importer reads this root as wishes, not loose stock
    spliced = ET.tostring(root, encoding='utf-8', xml_declaration=True)

    items = ET.fromstring(spliced).findall('ITEM')
    assert len(items) == 2
    assert sorted(item.findtext('CONDITION') for item in items) == ['N', 'U']
    assert sorted(item.findtext('MINQTY') for item in items) == ['2', '3']

    with closing(connect(_fresh_db(tmp_path))) as db:
        before = db.execute('SELECT coalesce(sum(quantity), 0) FROM main.wish WHERE archived_at IS NULL').fetchone()[0]
        meta = import_page.create(db, 'bricklink_xml', 'wanted.xml', data=spliced)
        preview = import_page.preview(db, meta['id'])
        assert preview['counts']['new'] == 2
        result = import_page.run(db, meta['id'])
        assert result['stage'] == 'done'
        assert result['counts'] == {'read': 2, 'new': 2, 'changed': 0, 'same': 0, 'not_matched': 0}
        assert result['undone'] is False
        # Both rows are new, but the live key keeps one wish for the part and colour: their quantities add up.
        assert db.execute(
            "SELECT coalesce(sum(quantity), 0) FROM main.wish WHERE archived_at IS NULL AND added_via='bricklink_xml'"
        ).fetchone()[0] == 5
        assert db.execute('SELECT coalesce(sum(quantity), 0) FROM main.wish WHERE archived_at IS NULL').fetchone()[0] == before + 5

        import_page.undo(db, meta['id'])            # a plain add import undoes its batches, not one event
        assert db.execute("SELECT count(*) FROM main.wish WHERE archived_at IS NULL AND added_via='bricklink_xml'").fetchone()[0] == 0
        assert db.execute('SELECT coalesce(sum(quantity), 0) FROM main.wish WHERE archived_at IS NULL').fetchone()[0] == before
