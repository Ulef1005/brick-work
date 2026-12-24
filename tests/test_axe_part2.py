"""Part 2 of the accessibility check on approved states (#1626)."""
from tests import axe_gate, rendered

pytestmark = rendered.group


def test_part():
    axe_gate.run(2)
