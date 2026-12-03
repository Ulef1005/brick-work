"""The kind / BrickLink type / Rebrickable namespace maps written out as literals: the derived aliases must equal them (#952)."""
from brickwork.core import collection, items
from brickwork.store4 import bricklink_list, bricklink_subsets, builder, mint


def test_derived_kind_maps_equal_the_old_literals():
    assert bricklink_list.TYPE_OF_KIND == {'set': 'S', 'gear': 'G', 'book': 'B', 'catalog': 'C', 'instructions': 'I', 'box': 'O',
                                           'part': 'P', 'minifigure': 'M'}
    assert bricklink_list.KIND_OF_TYPE == {'S': 'set', 'G': 'gear', 'B': 'book', 'C': 'catalog', 'I': 'instructions', 'O': 'box'}
    assert builder.NAMESPACE_KIND == {'sets': 'set', 'parts': 'part', 'minifigs': 'minifigure'}
    assert bricklink_subsets.KINDS == {'P': 'part', 'M': 'minifigure'}
    old_type_kind = {'S': 'set', 'M': 'minifigure', 'P': 'part', 'I': 'instructions', 'O': 'box', 'G': 'gear', 'B': 'book', 'C': 'catalog'}
    assert collection.TYPE_KIND == mint.TYPE_KIND == old_type_kind     # collection's own literal before #952, not mint compared with itself
    assert collection.KIND_TYPE == items.KIND_TYPE == {kind: letter for letter, kind in old_type_kind.items()}
