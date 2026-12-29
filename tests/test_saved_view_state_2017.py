"""#2017: the Sets page keeps a saved view's filters, names its source filters and restores its own state on the way back."""
from pathlib import Path
import subprocess

import pytest

from tests import rendered

RUNTIME = Path(__file__).resolve().parent / 'toni_saved_view_state_runtime.cjs'


@pytest.mark.parametrize('scenario', [
    'filter_without_control',
    'source_chips',
    'same_view_restores',
    'removed_gone_filter_stays_removed',
    'other_view_uses_its_own_state',
    'grouping_none_stays_none',
])
def test_saved_view_state_runtime_scenario(scenario):
    result = subprocess.run([rendered.need_node(), str(RUNTIME), scenario],
                            capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert result.returncode == 0, result.stderr or result.stdout
