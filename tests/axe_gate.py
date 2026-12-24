"""The accessibility check of the pull request run (#1626): axe-core over the approved screen states, in PARTS parts.

Each part has its own file, tests/test_axe_part1.py and so on, because tests/xdist_groups.py deals the Chrome tests over the CI jobs by file."""
import pytest

from scripts import axe_states
from tests import rendered

PARTS = 4   # one test file for each; tests/xdist_groups.py holds their cost


def approved() -> list[dict]:
    """The approved states that axe-core can run on."""
    return axe_states.chosen([], approved=True)


def run(number: int) -> None:
    """Measure one part at the pairs of the pull request run; a critical or serious finding fails the test."""
    chrome = rendered.chrome(pinned=True)
    entries = axe_states.part(approved(), number, PARTS)
    assert entries, f'part {number} of {PARTS} holds no state'
    findings, captures = axe_states.measure(entries, chrome, axe_states.PR_PAIRS)
    assert captures == 3 * len(entries), f'{captures} captures of {len(entries)} states'
    failed = axe_states.lines(axe_states.blocking(findings))
    if failed:
        pytest.fail(f'{len(failed)} critical or serious findings:\n' + '\n'.join(failed), pytrace=False)
