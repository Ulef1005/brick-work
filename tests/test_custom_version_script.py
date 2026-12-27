"""#1877: the script of the page "New version" of a custom set's parts list (node runtime)."""
from pathlib import Path
import subprocess

from tests import rendered

ROOT = Path(__file__).resolve().parents[1]


def test_the_new_version_script():
    subprocess.run([rendered.need_node(), str(ROOT / "tests/toni_bw_custom_version_runtime.cjs")], cwd=ROOT, check=True, capture_output=True, text=True)
