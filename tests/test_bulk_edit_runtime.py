"""#1957: select mode, the Edit sheet and the result line of the collection lists, run in node with the real scripts."""
from pathlib import Path
import subprocess

from tests import rendered

ROOT = Path(__file__).resolve().parent.parent


def test_bulk_edit_runtime():
    subprocess.run([rendered.need_node(), 'tests/toni_bulk_edit_runtime.cjs'], check=True, cwd=ROOT)
