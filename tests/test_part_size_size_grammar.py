"""Pins the size grammar shared by core.part_size.volume and formatting.nowrap_tail (#971)."""
import pytest

from brickwork.core.part_size import volume
from brickwork.web.formatting import nowrap_tail

NB = ' '


@pytest.mark.parametrize('name,category,expected', [
    ('Plate 1 1/2 x 2', 'Plate', 1.0), ('Brick 2.5 x 4', 'Brick', 10.0), ('Brick 2 × 4', 'Brick', 8.0),
    ('Brick 2*4', 'Brick', 2.0),  # '*' is no separator here: the family rule answers
    ('Wheel 30.4mm D. x 20mm', 'Wheel', 1.5),
    ('Plate 2,5 x 4', 'Plate', 20 / 3),  # a decimal comma reads as "5 x 4"
])
def test_volume_reads_the_size_grammar(name, category, expected):
    assert volume(name, category) == pytest.approx(expected)


@pytest.mark.parametrize('name,category,expected', [
    ('Wheel 24 x 43 mm', 'Wheel', 1.5),          # a size followed by mm is no stud size: the family rule answers
    ('Plate 2 X 4', 'Plate', 8 / 3),             # an upper-case X separates like x and ×
])
def test_volume_skips_mm_sizes_and_reads_an_upper_case_x(name, category, expected):
    assert volume(name, category) == pytest.approx(expected)


@pytest.mark.parametrize('name,expected', [
    ('Plate 1 1/2 x 2', f'Plate 1{NB}1/2{NB}×{NB}2'),
    ('Brick 2.5 x 4', f'Brick 2.5{NB}×{NB}4'),
    ('Brick 2 × 4', f'Brick 2{NB}×{NB}4'),
    ('Brick 2*4', f'Brick{NB}2*4'),
    ('Wheel 30.4mm D. x 20mm', f'Wheel 30.4mm D. x{NB}20mm'),
    ('Plate 2,5 x 4', f'Plate 2,5{NB}×{NB}4'),
    ('Tile 1,5 × 2 x 3', f'Tile 1,5{NB}×{NB}2{NB}×{NB}3'),
])
def test_nowrap_tail_reads_the_size_grammar(name, expected):
    assert nowrap_tail(name) == expected
