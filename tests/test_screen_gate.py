"""Throwaway (#1778): the speed measurement on the CI runner; never merged."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def test_measure():
    out = ROOT / 'build' / 'screen-gate'
    out.mkdir(parents=True, exist_ok=True)
    assert subprocess.run([sys.executable, 'scripts/speed_measure.py', '--out', str(out)], cwd=ROOT).returncode == 0
