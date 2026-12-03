"""The order line readers pinned (#978): which lines the short XML carries, and which lines count as saved and unpaired."""
from brickwork.core import export_page, orders
from tests.app4 import app4, client, coll, pair, world  # noqa: F401 (fixtures)
from tests.test_bw_orders_storage import inventory, line_of


def test_short_list_and_saved_lines_skip_paired_received_unnamed_and_unsaved_lines(coll, world):
    db = coll.db
    first = orders.import_document(db, 'xml', inventory(
        line_of('P', '3001', colour=5, qty=3), line_of('P', '3001', colour=5, qty=2, condition='N'), line_of('P', '3001', colour=11, qty=4),
        line_of('P', '3001', colour=5, qty=6, condition='N'), line_of('M', 'syn-fig-0004', qty=2, condition='N')))
    oid, doc1 = first['order_id'], first['document_id']
    orders.phase(db, oid, doc1, 'review')
    orders.phase(db, oid, doc1, 'save')
    ids = [r['id'] for r in orders.detail(db, oid)['saved']]
    print('ids', ids)
    second = orders.import_document(db, 'xml', inventory(line_of('P', '3001', colour=5, qty=5)), choice=oid)['document_id']
    orders.phase(db, oid, second, 'review')
    new = [r['id'] for r in orders.lines(db, oid) if r['document_id'] == second][0]
    orders.phase(db, oid, second, 'save', {new: ids[0]})
    orders.import_document(db, 'xml', inventory(line_of('P', '3001', colour=5, qty=9)), choice=oid)
    orders.received(db, oid, {ids[1]: 2})
    db.execute("DELETE FROM main.color_link WHERE provider='bricklink' AND provider_key='11'")
    mystery = coll.local('part', 'Mystery brick')
    db.execute('UPDATE main.order_line SET item_id=? WHERE id=?', (mystery, ids[3]))
    db.commit()
    result = orders.short_export(db, oid)
    assert result == {'xml': ('<INVENTORY><ITEM><ITEMTYPE>P</ITEMTYPE><ITEMID>3001</ITEMID><COLOR>5</COLOR><MINQTY>3</MINQTY><CONDITION>U</CONDITION></ITEM>'
                              '<ITEM><ITEMTYPE>M</ITEMTYPE><ITEMID>syn-fig-0004</ITEMID><MINQTY>2</MINQTY><CONDITION>N</CONDITION></ITEM></INVENTORY>'),
                      'skipped': [{'line_no': 3, 'raw_item_no': '3001', 'why': 'no BrickLink colour'},
                                  {'line_no': 4, 'raw_item_no': '3001', 'why': 'no BrickLink number'}]}
    built = export_page.build(db, 'orders', oid, 'bricklink_xml')
    assert built['content'].decode() == result['xml']
    assert built['rows'] == [{'number': '3001', 'name': 'Brick 2 x 4', 'colour': 'Red', 'quantity': 3},
                             {'number': 'syn-fig-0004', 'name': 'Man, White Torso, Black Legs, Brown Hair', 'colour': '', 'quantity': 2}]
    assert (built['count'], built['pieces']) == (2, 5)
    assert built['omitted'] == [{'item_no': '3001', 'reason': 'No BrickLink colour'}, {'item_no': '3001', 'reason': 'No BrickLink number'}]
    assert [(r['phase'], r['paired_line_id']) for r in orders.lines(db, oid) if r['id'] in (6, 7)] == [('saved', 1), ('draft', None)]
    assert [r['id'] for r in orders.detail(db, oid)['saved']] == ids == [1, 2, 3, 4, 5]
