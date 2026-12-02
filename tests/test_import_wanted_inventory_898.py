"""#898 Wanted-list inventories: an INVENTORY with MINQTY or WANTEDLISTID imports as wishes. Invented data.

Our own wishlist export writes an INVENTORY root; a QTY-only inventory stays loose stock.
"""
from contextlib import closing
from xml.etree import ElementTree as ET

from brickwork.core import export_page, gaps, import_page, orders, wishlists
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
    """An ITEM with no XML declaration: MINQTY and WANTEDLISTID mean a wanted list, QTY alone means loose stock."""
    fields = [('ITEMTYPE', item['ITEMTYPE']), ('ITEMID', item['ITEMID']), ('COLOR', item['COLOR']),
              ('MINQTY' if wanted else 'QTY', str(quantity)), ('CONDITION', 'N')]
    if wanted:
        fields.append(('WANTEDLISTID', '9898'))
    body = ''.join(f'<{tag}>{value}</{tag}>' for tag, value in fields)
    return ('<INVENTORY><ITEM>' + body + '</ITEM></INVENTORY>').encode('utf-8')


def test_our_export_round_trips_as_a_wishlist(coll, world, tmp_path):
    """An export of a real wishlist has an INVENTORY root but MINQTY, and must not become loose stock."""
    part = coll.add_wish(coll.item('parts', '3001'), colour=world.red, condition='new', quantity=2)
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
        assert _wishes(db) == (1, 2)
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
