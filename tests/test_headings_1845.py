"""Headings, landmarks and picture buttons a screen reader can use (#1845): axe-core finds none of its five rules on the screens that had them."""
import pytest

from scripts import axe_states, screen_gate
from tests import rendered

pytestmark = rendered.group
RULES = {'heading-order', 'landmark-unique', 'page-has-heading-one', 'presentation-role-conflict', 'aria-allowed-role'}
STATES = (('10-Set-detail', None), ('15-Part-lot', 'pull-list'), ('17-Item-lists', None), ('25-Sets-filters-where-select-and-group-go', 'filters-sheet'), ('43-Complete-sets', 'order-missing-parts-review'))


@pytest.mark.parametrize('screen, state', STATES)
def test_a_screen_reader_finds_its_way(screen, state):
    entries = [{**e, 'sizes': [width for width in (390, 1440) if width in screen_gate.widths(e)]} for e in axe_states.chosen([screen]) if (e.get('state') or None) == state]
    assert entries and all(e['sizes'] for e in entries)
    findings, captures = axe_states.measure(entries, rendered.chrome(pinned=True))
    assert captures == sum(2 * len(e['sizes']) for e in entries)
    assert not [(f['rule'], f['element'], f['html'][:120]) for f in findings if f['rule'] in RULES]
