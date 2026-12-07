"""#898 Wanted-list inventories: an INVENTORY with NOTIFY or WANTEDLISTID imports as wishes, and one with MINQTY too unless every item is filled. Invented data.

Our own wishlist export writes an INVENTORY root; a QTY-only inventory stays loose stock.
"""
from contextlib import closing

import pytest
from xml.etree import ElementTree as ET

from brickwork.core import add, collection_export, export_page, gaps, import_page, orders, wish_progress, wishlists
from brickwork.core.transaction import transaction
from brickwork.core.connect import connect
from tests.app4 import app4, coll, make_pair, pair, world  # noqa: F401


def _fresh_db(tmp_path):
    """An empty activated collection beside the fixture one, so an import starts from no stock and no wishes."""
    path = tmp_path / 'fresh'
    path.mkdir()
    return make_pair(path, rich=True)


def _import(db, xml, name='wanted.xml'):
    meta = import_page.create(db, 'bricklink_xml', name, data=xml)
    preview = import_page.preview(db, meta['id'])
    result = import_page.run(db, meta['id'])
    return meta, preview, result


def _wishes(db):
    where = "FROM main.wish WHERE archived_at IS NULL AND added_via='bricklink_xml'"
    return (db.execute('SELECT count(*) ' + where).fetchone()[0],
            db.execute('SELECT coalesce(sum(quantity), 0) ' + where).fetchone()[0])


def _stock(db):
    return (db.execute('SELECT count(*) FROM main.stock').fetchone()[0],
            db.execute('SELECT coalesce(sum(quantity), 0) FROM main.stock').fetchone()[0])


def _own_item(coll, world):
    """The BrickLink number, colour key and item type our own export writes for a part the catalogue resolves.

    A literal Rebrickable colour number is not a BrickLink colour key: taking these from the export keeps the
    hand-written files below about where, not about a colour the catalogue cannot match.
    """
    part = coll.add_wish(coll.item('parts', '3001'), colour=world.red, condition='new', quantity=4)
    ident, _event = wishlists.save(coll.db, data={'name': 'IDs'})
    wishlists.transfer(coll.db, [part], ident)
    xml = export_page.build(coll.db, 'wishlist', ident, 'bricklink_xml')['content']
    item = ET.fromstring(xml).find('ITEM')
    assert item is not None
    return {tag: item.findtext(tag) for tag in ('ITEMTYPE', 'ITEMID', 'COLOR')}


def _xml(item, quantity, wanted):
    """An ITEM with no XML declaration: WANTEDLISTID (with MINQTY) means a wanted list, QTY alone means loose stock."""
    fields = [('ITEMTYPE', item['ITEMTYPE']), ('ITEMID', item['ITEMID']), ('COLOR', item['COLOR']),
              ('MINQTY' if wanted else 'QTY', str(quantity)), ('CONDITION', 'N')]
    if wanted:
        fields.append(('WANTEDLISTID', '9898'))
    body = ''.join(f'<{tag}>{value}</{tag}>' for tag, value in fields)
    return ('<INVENTORY><ITEM>' + body + '</ITEM></INVENTORY>').encode('utf-8')


def test_our_export_round_trips_as_a_wishlist(coll, world, tmp_path):
    """An export of a real wishlist has an INVENTORY root but MINQTY, and must not become loose stock."""
    # Quantity exceeds what `coll` already owns of 3001 in red so the exported wish is not already filled (QTYFILLED >= MINQTY).
    part = coll.add_wish(coll.item('parts', '3001'), colour=world.red, condition='new', quantity=50)
    ident, _event = wishlists.save(coll.db, data={'name': 'Gifts'})
    wishlists.transfer(coll.db, [part], ident)
    xml = export_page.build(coll.db, 'wishlist', ident, 'bricklink_xml')['content']
    root = ET.fromstring(xml)
    assert root.tag == 'INVENTORY'
    assert root.find('ITEM/MINQTY') is not None

    with closing(connect(_fresh_db(tmp_path))) as db:
        before_stock = _stock(db)
        assert _wishes(db) == (0, 0)
        meta, preview, result = _import(db, xml)
        assert meta['kind'] == 'wanted list'
        counts = dict(read=1, new=1, changed=0, same=0, not_matched=0)
        assert preview['counts'] == counts
        assert result['stage'] == 'done'
        assert result['counts'] == counts
        assert _wishes(db) == (1, 50)
        assert _stock(db) == before_stock


def test_bricklink_wanted_list_inventory_has_minqty_and_wantedlistid(coll, world, tmp_path):
    """A BrickLink-shaped INVENTORY whose items carry wanted-list tags is a wishlist, not an inventory."""
    xml = _xml(_own_item(coll, world), 4, wanted=True)
    assert not xml.startswith(b'<?xml')
    assert b'<MINQTY>4</MINQTY>' in xml and b'<WANTEDLISTID>9898</WANTEDLISTID>' in xml
    assert b'<QTY>' not in xml
    with closing(connect(_fresh_db(tmp_path))) as db:
        before_stock = _stock(db)
        assert _wishes(db) == (0, 0)
        meta, preview, result = _import(db, xml)
        assert meta['kind'] == 'wanted list'
        counts = dict(read=1, new=1, changed=0, same=0, not_matched=0)
        assert preview['counts'] == counts
        assert result['stage'] == 'done'
        assert result['counts'] == counts
        assert _wishes(db) == (1, 4)
        assert _stock(db) == before_stock


def test_inventory_with_qty_only_stays_loose_stock(coll, world, tmp_path):
    """An INVENTORY with QTY alone is unchanged: those rows are still loose stock."""
    xml = _xml(_own_item(coll, world), 2, wanted=False)
    assert not xml.startswith(b'<?xml')
    assert b'<QTY>2</QTY>' in xml and b'<MINQTY>' not in xml and b'<WANTEDLISTID>' not in xml
    with closing(connect(_fresh_db(tmp_path))) as db:
        before_stock = _stock(db)
        assert _wishes(db) == (0, 0)
        meta, preview, result = _import(db, xml)
        assert meta['kind'] == 'inventory'
        counts = dict(read=1, new=1, changed=0, same=0, not_matched=0)
        assert preview['counts'] == counts
        assert result['stage'] == 'done'
        assert result['counts'] == counts
        assert _wishes(db) == (0, 0)
        assert _stock(db) == (before_stock[0] + 1, before_stock[1] + 2)
        assert db.execute("SELECT count(*) FROM main.stock WHERE added_via='bricklink_xml' AND quantity=2").fetchone()[0] == 1


def _line_of(item_type, item_no, *, colour=None, qty=1, condition='U'):
    fields = [f'<ITEMTYPE>{item_type}</ITEMTYPE>', f'<ITEMID>{item_no}</ITEMID>']
    if colour is not None:
        fields.append(f'<COLOR>{colour}</COLOR>')
    fields.extend([f'<QTY>{qty}</QTY>', f'<CONDITION>{condition}</CONDITION>'])
    return '<ITEM>' + ''.join(fields) + '</ITEM>'


def _inventory(*items):
    return '<INVENTORY>' + ''.join(items) + '</INVENTORY>'


def _saved(db, xml_text):
    imported = orders.import_document(db, 'xml', xml_text)
    assert imported['unplaced'] == 0
    order_id, doc_id = imported['order_id'], imported['document_id']
    orders.phase(db, order_id, doc_id, 'review')
    orders.phase(db, order_id, doc_id, 'save')
    return order_id, doc_id


def test_gaps_export_reimports_as_wishes(coll, world, tmp_path):
    """A gaps export writes INVENTORY with MINQTY and must re-import as wishes, not loose stock."""
    exported = gaps.export(coll.db, [world.copy_a])
    xml = exported['xml']
    assert isinstance(xml, bytes)
    assert exported['skipped'] == []
    root = ET.fromstring(xml)
    assert root.tag == 'INVENTORY'
    items = root.findall('ITEM')
    assert len(items) == 1
    assert items[0].find('MINQTY') is not None
    assert all(item.find('QTYFILLED') is None for item in items)
    gap_qty = sum(int(item.findtext('MINQTY')) for item in items)
    assert gap_qty == 1

    with closing(connect(_fresh_db(tmp_path))) as db:
        before_stock = _stock(db)
        assert _wishes(db) == (0, 0)
        meta, preview, result = _import(db, xml, name='gaps.xml')
        assert meta['kind'] == 'wanted list'
        counts = dict(read=1, new=1, changed=0, same=0, not_matched=0)
        assert preview['counts'] == counts
        assert result['stage'] == 'done'
        assert result['counts'] == counts
        wish_count, wish_qty = _wishes(db)
        assert wish_count > 0
        assert wish_qty == gap_qty
        assert _stock(db) == before_stock


def test_short_order_export_reimports_as_wishes(coll, tmp_path):
    """A short-order export writes INVENTORY with MINQTY and must re-import as wishes, not loose stock."""
    order_id = _saved(coll.db, _inventory(_line_of('P', '3001', colour=5, qty=3),
                                         _line_of('M', 'syn-fig-0004', qty=2, condition='N')))[0]
    exported = orders.short_export(coll.db, order_id)
    assert exported['skipped'] == []
    xml = exported['xml'].encode('utf-8') if isinstance(exported['xml'], str) else exported['xml']
    root = ET.fromstring(xml)
    assert root.tag == 'INVENTORY'
    items = root.findall('ITEM')
    item_count = len(items)
    assert item_count == 2
    assert all(item.find('MINQTY') is not None for item in items)
    assert all(item.find('QTYFILLED') is None for item in items)
    short_qty = sum(int(item.findtext('MINQTY')) for item in items)
    assert short_qty == 5

    with closing(connect(_fresh_db(tmp_path))) as db:
        before_stock = _stock(db)
        assert _wishes(db) == (0, 0)
        meta, preview, result = _import(db, xml, name='short-order.xml')
        assert meta['kind'] == 'wanted list'
        counts = dict(read=item_count, new=item_count, changed=0, same=0, not_matched=0)
        assert preview['counts'] == counts
        assert result['stage'] == 'done'
        assert result['counts'] == counts
        wish_count, wish_qty = _wishes(db)
        assert wish_count == item_count
        assert wish_qty == short_qty
        assert _stock(db) == before_stock


def test_collection_export_round_trip(coll, world, tmp_path):
    """Collection XML exports write QTYFILLED == MINQTY right after MINQTY and re-import as copies and loose stock."""
    proposal = add.resolve(coll.db, [dict(item_id=coll.item('parts', '3001'), color_id=world.red, quantity=3, condition='new')], 'loose')
    assert proposal['unresolved'] == []
    add.confirm(coll.db, [{**row, 'decision': 'another'} for row in proposal['items']], batch='898-collection-loose')

    sets_xml = collection_export.to_xml(coll.db, 'set')
    parts_xml = collection_export.to_xml(coll.db, 'part')
    set_items = ET.fromstring(sets_xml['content']).findall('ITEM')
    part_items = ET.fromstring(parts_xml['content']).findall('ITEM')
    assert sets_xml['rows'] >= 1 and len(set_items) == sets_xml['rows']
    assert parts_xml['rows'] >= 1 and len(part_items) == parts_xml['rows']
    for item in set_items + part_items:
        tags = [child.tag for child in item]
        assert tags.index('QTYFILLED') == tags.index('MINQTY') + 1
        assert tags.index('CONDITION') == tags.index('QTYFILLED') + 1
        assert item.findtext('QTYFILLED') == item.findtext('MINQTY')
    set_qty = sum(int(item.findtext('MINQTY')) for item in set_items)
    part_qty = sum(int(item.findtext('MINQTY')) for item in part_items)
    assert set_qty >= 1 and part_qty >= 3

    with closing(connect(_fresh_db(tmp_path))) as db:
        before_copies = db.execute('SELECT count(*) FROM main.copy WHERE archived_at IS NULL').fetchone()[0]
        before_stock = _stock(db)
        assert _wishes(db) == (0, 0)

        meta_s, preview_s, result_s = _import(db, sets_xml['content'], name='collection-sets.xml')
        assert meta_s['kind'] == 'inventory'
        assert preview_s['counts']['read'] == len(set_items)
        assert all(item['where'] == 'loose' for item in preview_s['items'])
        assert result_s['stage'] == 'done'
        assert _wishes(db) == (0, 0)
        after_copies = db.execute('SELECT count(*) FROM main.copy WHERE archived_at IS NULL').fetchone()[0]
        assert after_copies == before_copies + set_qty
        assert _stock(db) == before_stock

        meta_p, preview_p, result_p = _import(db, parts_xml['content'], name='collection-parts.xml')
        assert meta_p['kind'] == 'inventory'
        assert preview_p['counts']['read'] == len(part_items)
        assert all(item['where'] == 'loose' for item in preview_p['items'])
        assert result_p['stage'] == 'done'
        assert result_p['counts']['new'] >= 1
        assert _wishes(db) == (0, 0)
        assert db.execute('SELECT count(*) FROM main.copy WHERE archived_at IS NULL').fetchone()[0] == after_copies
        after_stock = _stock(db)
        assert after_stock[0] >= before_stock[0] + result_p['counts']['new']
        assert after_stock[1] >= before_stock[1] + 3
        if preview_p['counts']['not_matched'] == 0:
            assert after_stock[1] == before_stock[1] + part_qty


def test_partly_filled_wanted_list_imports_as_wishes(coll, world, tmp_path):
    """An INVENTORY with at least one unfilled item (QTYFILLED < MINQTY) imports as wishes."""
    part = _own_item(coll, world)
    xml = _inventory(
        f"<ITEM><ITEMTYPE>{part['ITEMTYPE']}</ITEMTYPE><ITEMID>{part['ITEMID']}</ITEMID><COLOR>{part['COLOR']}</COLOR>"
        '<MINQTY>4</MINQTY><QTYFILLED>1</QTYFILLED><CONDITION>N</CONDITION><WANTEDLISTID>9898</WANTEDLISTID></ITEM>',
        '<ITEM><ITEMTYPE>M</ITEMTYPE><ITEMID>syn-fig-0004</ITEMID>'
        '<MINQTY>2</MINQTY><QTYFILLED>2</QTYFILLED><CONDITION>N</CONDITION><WANTEDLISTID>9898</WANTEDLISTID></ITEM>',
    ).encode('utf-8')

    with closing(connect(_fresh_db(tmp_path))) as db:
        before_stock = _stock(db)
        assert _wishes(db) == (0, 0)
        meta, preview, result = _import(db, xml)
        assert meta['kind'] == 'wanted list'
        counts = dict(read=2, new=2, changed=0, same=0, not_matched=0)
        assert preview['counts'] == counts
        assert preview['items'][0]['where'] == 'wishlist'
        assert preview['items'][1]['where'] == 'wishlist'
        assert result['stage'] == 'done'
        assert result['counts'] == counts
        assert _wishes(db) == (2, 6)
        assert _stock(db) == before_stock


def test_fully_filled_inventory_without_wanted_tags_imports_as_items(coll, world, tmp_path):
    """An INVENTORY with neither NOTIFY nor WANTEDLISTID whose every item has QTYFILLED >= MINQTY imports as items (product, 02.12., option a)."""
    # The remaining edge: a fully filled BrickLink list that carries neither tag imports as items (named in the how-to).
    part = _own_item(coll, world)
    xml = _inventory(
        f"<ITEM><ITEMTYPE>{part['ITEMTYPE']}</ITEMTYPE><ITEMID>{part['ITEMID']}</ITEMID><COLOR>{part['COLOR']}</COLOR>"
        '<MINQTY>2</MINQTY><QTYFILLED>2</QTYFILLED><CONDITION>N</CONDITION></ITEM>',
        '<ITEM><ITEMTYPE>M</ITEMTYPE><ITEMID>syn-fig-0004</ITEMID>'
        '<MINQTY>1</MINQTY><QTYFILLED>3</QTYFILLED><CONDITION>U</CONDITION></ITEM>',
    ).encode('utf-8')

    with closing(connect(_fresh_db(tmp_path))) as db:
        before_stock = _stock(db)
        assert _wishes(db) == (0, 0)
        meta, preview, result = _import(db, xml)
        assert meta['kind'] == 'inventory'
        counts = dict(read=2, new=2, changed=0, same=0, not_matched=0)
        assert preview['counts'] == counts
        assert preview['items'][0]['where'] == 'loose'
        assert preview['items'][1]['where'] == 'loose'
        assert result['stage'] == 'done'
        assert result['counts'] == counts
        assert _wishes(db) == (0, 0)
        assert _stock(db) == (before_stock[0] + 2, before_stock[1] + 3)


def test_minqty_minus_one_with_wantedlistid_imports_as_wish_qty_one(coll, world, tmp_path):
    """MINQTY -1 (BrickLink's sentinel for unset) imports as quantity 1 instead of raising."""
    part = _own_item(coll, world)
    xml = _inventory(
        f"<ITEM><ITEMTYPE>{part['ITEMTYPE']}</ITEMTYPE><ITEMID>{part['ITEMID']}</ITEMID><COLOR>{part['COLOR']}</COLOR>"
        '<MINQTY>-1</MINQTY><CONDITION>N</CONDITION><WANTEDLISTID>9898</WANTEDLISTID></ITEM>',
    ).encode('utf-8')

    with closing(connect(_fresh_db(tmp_path))) as db:
        before_stock = _stock(db)
        assert _wishes(db) == (0, 0)
        meta, preview, result = _import(db, xml)
        assert meta['kind'] == 'wanted list'
        counts = dict(read=1, new=1, changed=0, same=0, not_matched=0)
        assert preview['counts'] == counts
        assert preview['items'][0]['where'] == 'wishlist'
        assert preview['items'][0]['quantity'] == 1
        assert result['stage'] == 'done'
        assert result['counts'] == counts
        assert _wishes(db) == (1, 1)
        assert _stock(db) == before_stock


def test_empty_minqty_or_wantedlistid_with_qty_stays_loose_stock(coll, world, tmp_path):
    """Empty MINQTY or WANTEDLISTID elements count as absent, so QTY stays loose stock."""
    part = _own_item(coll, world)
    xml = _inventory(
        f"<ITEM><ITEMTYPE>{part['ITEMTYPE']}</ITEMTYPE><ITEMID>{part['ITEMID']}</ITEMID><COLOR>{part['COLOR']}</COLOR>"
        '<MINQTY/><QTY>3</QTY><CONDITION>N</CONDITION></ITEM>',
        '<ITEM><ITEMTYPE>M</ITEMTYPE><ITEMID>syn-fig-0004</ITEMID>'
        '<WANTEDLISTID>  </WANTEDLISTID><QTY>2</QTY><CONDITION>U</CONDITION></ITEM>',
    ).encode('utf-8')

    with closing(connect(_fresh_db(tmp_path))) as db:
        before_stock = _stock(db)
        assert _wishes(db) == (0, 0)
        meta, preview, result = _import(db, xml)
        assert meta['kind'] == 'inventory'
        counts = dict(read=2, new=2, changed=0, same=0, not_matched=0)
        assert preview['counts'] == counts
        assert preview['items'][0]['where'] == 'loose'
        assert preview['items'][1]['where'] == 'loose'
        assert result['stage'] == 'done'
        assert result['counts'] == counts
        assert _wishes(db) == (0, 0)
        assert _stock(db) == (before_stock[0] + 2, before_stock[1] + 5)
        assert db.execute("SELECT coalesce(sum(quantity), 0) FROM main.stock WHERE added_via='bricklink_xml'").fetchone()[0] == 5


def test_minqty_zero_with_nothing_filled_is_still_a_wanted_list(coll, world, tmp_path):
    """MINQTY 0 counts as 1 when deciding filled too, so QTYFILLED 0 leaves the file a wanted list."""
    part = _own_item(coll, world)
    xml = _inventory(
        f"<ITEM><ITEMTYPE>{part['ITEMTYPE']}</ITEMTYPE><ITEMID>{part['ITEMID']}</ITEMID><COLOR>{part['COLOR']}</COLOR>"
        '<MINQTY>0</MINQTY><QTYFILLED>0</QTYFILLED><CONDITION>N</CONDITION></ITEM>',
    ).encode('utf-8')
    assert add.bricklink_where(ET.fromstring(xml)) == 'wishlist'


def test_a_non_numeric_minqty_is_refused_not_read_as_one():
    """Only -1 and 0 count as 1; any other value that is not a quantity still refuses the row, as before #898."""
    import pytest
    item = ET.fromstring('<ITEM><ITEMTYPE>P</ITEMTYPE><ITEMID>3001</ITEMID><MINQTY>1O</MINQTY></ITEM>')
    with pytest.raises(ValueError):
        add._bricklink_quantity(item)
    assert add._bricklink_quantity(ET.fromstring('<ITEM><MINQTY>0</MINQTY></ITEM>')) == 1


@pytest.mark.parametrize('tag', ['NOTIFY', 'WANTEDLISTID'])
def test_notify_or_wantedlistid_keeps_a_fully_filled_file_a_wanted_list(tag):
    """Product, 02.12. (option a): NOTIFY or WANTEDLISTID on any item makes the file a wanted list, filled or not; empty counts as absent."""
    filled = '<ITEM><ITEMTYPE>P</ITEMTYPE><ITEMID>3001</ITEMID><MINQTY>2</MINQTY><QTYFILLED>2</QTYFILLED>{}</ITEM>'
    assert add.bricklink_where(ET.fromstring(_inventory(filled.format(f'<{tag}>N</{tag}>')))) == 'wishlist'
    assert add.bricklink_where(ET.fromstring(_inventory(filled.format(f'<{tag}> </{tag}>')))) == 'loose'
    assert add.bricklink_where(ET.fromstring(_inventory(filled.format('')))) == 'loose'


def test_a_fully_filled_wish_in_our_wishlist_export_round_trips_as_a_wish(coll, world, tmp_path):
    """The wishlist export writes QTYFILLED (#35) and NOTIFY; a wish that stock already fills still comes back as a wish, not as stock."""
    part = coll.add_wish(coll.item('parts', '3001'), colour=world.red, condition='new', quantity=1)
    ident, _event = wishlists.save(coll.db, data={'name': 'Gifts'})
    wishlists.transfer(coll.db, [part], ident)
    xml = export_page.build(coll.db, 'wishlist', ident, 'bricklink_xml')['content']
    item = ET.fromstring(xml).find('ITEM')
    assert item.findtext('QTYFILLED') == item.findtext('MINQTY') == '1'
    assert item.findtext('NOTIFY') == 'N'

    with closing(connect(_fresh_db(tmp_path))) as db:
        before_stock = _stock(db)
        meta, preview, result = _import(db, xml)
        assert meta['kind'] == 'wanted list'
        assert preview['items'][0]['where'] == 'wishlist'
        assert result['stage'] == 'done'
        assert _wishes(db) == (1, 1)
        assert _stock(db) == before_stock



def test_a_qtyfilled_of_odd_digits_is_ignored_not_an_error(coll, world, tmp_path):
    """QTYFILLED is read only as plain digits: a superscript digit passes isdigit() but int() refuses it (#898 review round 2)."""
    part = _own_item(coll, world)
    xml = _inventory(
        f"<ITEM><ITEMTYPE>{part['ITEMTYPE']}</ITEMTYPE><ITEMID>{part['ITEMID']}</ITEMID><COLOR>{part['COLOR']}</COLOR>"
        '<MINQTY>2</MINQTY><QTYFILLED>\u00b2</QTYFILLED><NOTIFY>N</NOTIFY></ITEM>').encode('utf-8')
    with closing(connect(_fresh_db(tmp_path))) as db:
        meta, preview, result = _import(db, xml)
        assert meta['kind'] == 'wanted list'
        assert result['stage'] == 'done'
        assert _wishes(db) == (1, 2)


def test_wanted_list_import_writes_no_manual_fill_and_follows_stock(coll, world, tmp_path):
    """A wanted-list import writes no manual fill, so the wish follows stock from the start."""
    part = _own_item(coll, world)
    xml = _inventory(
        f"<ITEM><ITEMTYPE>{part['ITEMTYPE']}</ITEMTYPE><ITEMID>{part['ITEMID']}</ITEMID><COLOR>{part['COLOR']}</COLOR>"
        '<MINQTY>4</MINQTY><QTYFILLED>2</QTYFILLED><CONDITION>N</CONDITION><NOTIFY>N</NOTIFY></ITEM>'
    ).encode('utf-8')
    with closing(connect(_fresh_db(tmp_path))) as db:
        _meta, preview, result = _import(db, xml)
        line = '1 row had a fill in the file that was not taken over.'
        assert line in preview['notes']
        assert line in result['not_imported']
        wish = dict(db.execute("SELECT * FROM main.wish WHERE archived_at IS NULL AND added_via='bricklink_xml'").fetchone())
        assert wish['qty_filled_manual'] is None
        before = wish_progress.annotate(db, [dict(wish)])[0]
        assert before['qty_filled_manual'] is None
        assert before['qty_filled_source'] == 'derived'
        assert before['qty_filled'] == 0

        proposal = add.resolve(db, [dict(item_id=wish['item_id'], color_id=wish['color_id'], quantity=2, condition='new')], 'loose')
        assert proposal['unresolved'] == []
        add.confirm(db, [{**row, 'decision': 'another'} for row in proposal['items']], batch='898-add-stock')
        after = wish_progress.annotate(db, [dict(wish)])[0]
        assert after['qty_filled_source'] == 'derived'
        assert after['qty_filled'] == 2


def test_importing_onto_existing_wish_preserves_hand_set_qty_filled_manual(coll, world, tmp_path):
    """Importing onto an existing wish leaves a hand-set qty_filled_manual value unchanged."""
    part = _own_item(coll, world)
    with closing(connect(_fresh_db(tmp_path))) as db:
        first_prop = add.resolve(
            db,
            [dict(kind='part', number=part['ITEMID'], bl_color=part['COLOR'], quantity=3, condition='new')],
            'wishlist',
        )
        assert first_prop['unresolved'] == []
        first_res = add.confirm(db, [{**row, 'decision': ''} for row in first_prop['items']], batch='898-hand-wish')
        wish_id = first_res[0]['wish']['id']
        with transaction(db):
            db.execute('UPDATE main.wish SET qty_filled_manual=2 WHERE id=?', (wish_id,))

        xml = _inventory(
            f"<ITEM><ITEMTYPE>{part['ITEMTYPE']}</ITEMTYPE><ITEMID>{part['ITEMID']}</ITEMID><COLOR>{part['COLOR']}</COLOR>"
            '<MINQTY>4</MINQTY><QTYFILLED>1</QTYFILLED><CONDITION>N</CONDITION><NOTIFY>N</NOTIFY></ITEM>'
        ).encode('utf-8')
        rows = add.file_rows(xml, 'wanted.xml', 'set', 'wishlist')
        second_prop = add.resolve(db, rows, 'wishlist')
        assert second_prop['unresolved'] == []
        assert any('not taken over' in note for note in second_prop['items'][0]['import_notes'])
        add.confirm(db, [{**row, 'decision': 'another'} for row in second_prop['items']], batch='898-import-onto-wish')
        updated = dict(db.execute('SELECT * FROM main.wish WHERE id=?', (wish_id,)).fetchone())
        assert updated['quantity'] == 7
        assert updated['qty_filled_manual'] == 2


def test_fill_count_line_in_preview_and_result(coll, world, tmp_path):
    """Preview and result report how many rows had a fill that was not taken over."""
    part = _own_item(coll, world)
    xml = _inventory(
        f"<ITEM><ITEMTYPE>{part['ITEMTYPE']}</ITEMTYPE><ITEMID>{part['ITEMID']}</ITEMID><COLOR>{part['COLOR']}</COLOR>"
        '<MINQTY>4</MINQTY><QTYFILLED>1</QTYFILLED><CONDITION>N</CONDITION><NOTIFY>N</NOTIFY></ITEM>',
        '<ITEM><ITEMTYPE>M</ITEMTYPE><ITEMID>syn-fig-0004</ITEMID>'
        '<MINQTY>3</MINQTY><QTYFILLED>2</QTYFILLED><CONDITION>N</CONDITION><NOTIFY>N</NOTIFY></ITEM>',
        '<ITEM><ITEMTYPE>S</ITEMTYPE><ITEMID>1000-1</ITEMID>'
        '<MINQTY>1</MINQTY><QTYFILLED>0</QTYFILLED><CONDITION>U</CONDITION><NOTIFY>N</NOTIFY></ITEM>',
    ).encode('utf-8')
    with closing(connect(_fresh_db(tmp_path))) as db:
        meta, preview, result = _import(db, xml)
        assert next(c for c in meta['carries'] if c['key'] == 'qty_filled')['count'] == 'none taken over (2 in file)'
        line = '2 rows had a fill in the file that was not taken over.'
        assert line in preview['notes']
        assert line in result['not_imported']


def test_zero_fill_count_shows_no_line_in_preview_or_result(coll, world, tmp_path):
    """When no row has a positive fill, neither preview nor result carries a fill line."""
    part = _own_item(coll, world)
    xml = _inventory(
        f"<ITEM><ITEMTYPE>{part['ITEMTYPE']}</ITEMTYPE><ITEMID>{part['ITEMID']}</ITEMID><COLOR>{part['COLOR']}</COLOR>"
        '<MINQTY>3</MINQTY><QTYFILLED>0</QTYFILLED><CONDITION>N</CONDITION><NOTIFY>N</NOTIFY></ITEM>'
    ).encode('utf-8')
    with closing(connect(_fresh_db(tmp_path))) as db:
        meta, preview, result = _import(db, xml)
        assert not [c for c in meta['carries'] if c['key'] == 'qty_filled']
        assert not any('not taken over' in line for line in preview['notes'])
        assert not any('not taken over' in line for line in result['not_imported'])
