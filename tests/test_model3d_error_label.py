"""Run the Node check for the 3D viewer share error label (#1581 review round 2, F6)."""
import subprocess

from scripts import screen_gate
from tests import rendered


def test_the_share_error_label_keeps_its_icon_and_restores_the_label():
    """#1581 review round 1 share-label fix (F4): showTemporaryError keeps the icon and restores the button label."""
    node = rendered.need_node()
    result = subprocess.run([node, 'tests/toni_model3d_error_label.cjs'],
                            cwd=screen_gate.ROOT, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'toni_model3d_error_label: ok' in result.stdout
