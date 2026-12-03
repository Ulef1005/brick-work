"""The XML guard, the Brickset header test and the column key, as the three callers (Add file, origin guess, Import page) answer them."""
from xml.etree import ElementTree as ET

import pytest

from brickwork.core import add, import_page

BOTH = b'SetID,Number,MinifigNumber,Variant,Own,QtyOwned,QtyOwnedNew,QtyOwnedUsed,Want,QtyWanted,QtyOwnedLoose\n1,75192,fig001,1,1,1,0,0,,,2\n'
REBRICKABLE = b'Part Num,Quantity,Color ID\n3001,4,5\n'


def test_the_three_callers_answer_a_doctype_and_a_broken_xml_each_their_own_way():
    doctype = b'<!DOCTYPE x><INVENTORY></INVENTORY>'
    with pytest.raises(ValueError, match='Choose XML without document declarations'):
        add.file_rows(doctype, 'a.xml', 'set')
    assert add.file_origin(doctype, 'a.xml') is None
    with pytest.raises(ValueError, match='Choose XML without document declarations'):
        import_page._xml_root(doctype.decode())
    broken = b'<INVENTORY><ITEM></INVENTORY>'
    with pytest.raises(ET.ParseError):
        add.file_rows(broken, 'a.xml', 'set')
    assert add.file_origin(broken, 'a.xml') is None
    with pytest.raises(ValueError, match='The XML could not be read'):
        import_page._xml_root(broken.decode())


def test_a_brickset_header_with_both_kinds_is_a_set_file_to_add_and_a_minifigure_file_to_the_import_page():
    # The Import page tests MinifigNumber first, so it asks for a minifigure file and Add's set reader then refuses it.
    assert [row['kind'] for row in add.file_rows(BOTH, 'b.csv', 'set')] == ['set']
    with pytest.raises(ValueError, match='A Brickset file lists sets'):
        import_page._inspect_brickset(BOTH, 'b.csv')
    assert add.file_origin(BOTH, 'b.csv') == 'brickset_csv'


def test_a_rebrickable_header_with_spaces_and_capitals_is_read_by_its_column_key():
    assert add.file_rows(REBRICKABLE, 'r.csv', 'set') == [dict(kind='part', number='3001', quantity=4, rb_color='5')]
    assert add.file_origin(REBRICKABLE, 'r.csv') == 'rebrickable_csv'
    assert import_page._inspect_rebrickable(REBRICKABLE, 'r.csv')['kind'] == 'parts'
