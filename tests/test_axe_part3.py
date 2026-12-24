"""Throwaway (#1776): part 3 of the accessibility check; never merged."""
from tests import axe_pr_set, rendered

pytestmark = rendered.group


def test_part():
    axe_pr_set.run(3)
