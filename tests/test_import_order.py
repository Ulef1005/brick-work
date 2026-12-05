"""#907, #924: each module the sync_site cycle touched imports alone in a fresh interpreter, sync_views and export_page included."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('module', [
    'brickwork.web.sync_bricklink_steps',
    'brickwork.web.sync_bricklink',
    'brickwork.web.import_page',
    'brickwork.web.sync_site',
    'brickwork.web.sync_common',
    'brickwork.web.sync_views',
    'brickwork.web.export_page',
])
def test_import_alone(module):
    result = subprocess.run([sys.executable, '-c', f'import {module}'], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
