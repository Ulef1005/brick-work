"""Pure helpers kept by the standalone checker and formatting."""
import pytest

from brickwork.web.formatting import plural


@pytest.mark.parametrize('count,expected', [(0, '0 copies'), (1, '1 copy'), (2, '2 copies')])
def test_plurals(count, expected):
    assert plural(count, 'copy', 'copies') == expected
    assert plural(count, 'part') == f'{count} {"part" if count == 1 else "parts"}'
