"""Geometry check for the missing-part card buttons on set detail (#1495)."""
import json
import subprocess

from scripts import screen_gate
from tests import rendered


@rendered.group
def test_missing_card_buttons_end_at_the_card_edge():
    """#1495: each missing-part card's action buttons end flush with the card's inner right edge at 390 and 1440 px."""
    node, chrome = rendered.need_node(), rendered.chrome()
    with screen_gate.world('frames-setdetail') as base:
        result = subprocess.run([node, 'tests/toni_set_buttons_geometry.cjs', str(chrome), base + '/collection/item/set/7213-1', '390', '1440'],
                                capture_output=True, text=True, timeout=180, cwd=screen_gate.ROOT)
    assert result.returncode == 0, result.stdout + result.stderr
    shown = json.loads(result.stdout.splitlines()[0])
    for width in ('390', '1440'):
        page = shown[width]
        assert page['candidates'] >= 1, f"{width}px: the world has no card with Found 1 and Take and no Found all"
        # The no-Take branch of the fix: Found buttons alone also end at the edge (the world has Found-1-only cards).
        assert any(c['hasFoundOne'] and not c['hasTake'] for c in page['cards']), f"{width}px: the world has no card with Found 1 and no Take"
        assert page['scroll'] <= page['innerWidth'], f"{width}px: the page scrolls sideways ({page['scroll']} px)"
        for card in page['cards']:
            assert card['buttons'], f"{width}px: {card['name']!r} shows no action button"
            assert abs(card['gap']) <= 1, (
                f"{width}px: {card['name']!r} buttons end {card['gap']}px from the card inner edge ({card['buttons']})"
            )
