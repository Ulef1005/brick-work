from pathlib import Path
import subprocess

from tests import rendered

ROOT = Path(__file__).resolve().parents[1]


def test_model3d_sections_js_runtime():
    rendered.need_node()
    result = subprocess.run(
        ["node", "tests/toni_model3d_sections_runtime.mjs"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "model3d sections runtime ok" in result.stdout
