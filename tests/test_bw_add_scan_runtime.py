"""#2005: run the Scan tab runtime test under node."""
from pathlib import Path
import subprocess

from tests import rendered

ROOT = Path(__file__).resolve().parents[1]


def test_bw_add_scan_runtime():
    result = subprocess.run([rendered.need_node(), str(ROOT / 'tests/toni_bw_add_scan_runtime.cjs')],
                            capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert result.returncode == 0, result.stderr or result.stdout
