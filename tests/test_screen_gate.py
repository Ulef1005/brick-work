"""Throwaway (#1776): accessibility in every combination, then speed, one after the other on the CI runner; never merged."""
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('script', ['speed_measure', 'axe_states'])
def test_measure(script):
    out = ROOT / 'build' / 'screen-gate' / script
    out.mkdir(parents=True, exist_ok=True)
    assert subprocess.run([sys.executable, f'scripts/{script}.py', '--out', str(out)], cwd=ROOT).returncode == 0
