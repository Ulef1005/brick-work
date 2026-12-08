"""#1432: a dropdown that switches the browser's arrow off draws one of its own."""
import re
from pathlib import Path

import pytest

CSS = Path(__file__).resolve().parents[1] / 'static' / 'web' / 'toni'
WRAPPED = {'.si-field select': '.si-select::after'}      # the arrow is drawn by the span around the select


def _rules(path):
    text = re.sub(r'/\*.*?\*/', '', path.read_text(), flags=re.S)
    return [(selector.strip(), body) for selector, body in re.findall(r'([^{}]+)\{([^{}]*)\}', text)]


def test_every_select_without_the_native_arrow_draws_one():
    bare = []
    for path in sorted(CSS.glob('*.css')):
        rules = _rules(path)
        for selector, body in rules:
            if not re.search(r'(?<![-\w])appearance\s*:\s*none', body) or not re.search(r'\bselect\b(?![-\w])', selector):
                continue
            if 'background-image' in body:
                continue
            if selector in WRAPPED and any(other == WRAPPED[selector] for other, _ in rules):
                continue
            bare.append(f'{path.name}: {selector}')
    assert not bare


@pytest.mark.parametrize('name', ('bw-order-b.css', 'bw-pull-b.css', 'bw-find.css'))
def test_the_three_dropdowns_of_the_issue_draw_an_arrow(name):
    assert any(re.search(r'\bselect\b', selector) and 'background-image:linear-gradient' in body for selector, body in _rules(CSS / name))
