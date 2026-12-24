"""Headings, landmarks and picture buttons a screen reader can use (#1845): axe-core finds none of its five rules on the screens that had them."""
import pytest

from scripts import axe_states
from tests import rendered

pytestmark = rendered.group
RULES = {'heading-order', 'landmark-unique', 'page-has-heading-one', 'presentation-role-conflict', 'aria-allowed-role'}
STATES = (('10-Set-detail', None), ('15-Part-lot', 'pull-list'), ('17-Item-lists', None), ('43-Complete-sets', 'order-missing-parts-review'))


@pytest.mark.parametrize('screen, state', STATES)
def test_a_screen_reader_finds_its_way(screen, state):
    entries = [{**e, 'sizes': [390]} for e in axe_states.chosen([screen]) if (e.get('state') or None) == state]
    assert entries
    findings, captures = axe_states.measure(entries, rendered.chrome(pinned=True))
    assert captures == 2 * len(entries)
    assert not [(f['rule'], f['element'], f['html'][:120]) for f in findings if f['rule'] in RULES]
