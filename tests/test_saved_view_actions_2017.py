"""#2017: saved view actions on the Sets page (delete resets the page, All sets clears state, Save as a new view drops gone filters)."""
from pathlib import Path
import subprocess

import pytest

from tests import rendered

RUNTIME = Path(__file__).resolve().parent / 'toni_saved_view_actions_runtime.cjs'


@pytest.mark.parametrize('scenario', [
    'delete_resets_page_and_keeps_undo',
    'all_sets_clears_state_and_chips',
    'save_new_view_leaves_out_gone_filters',
])
def test_saved_view_actions_runtime_scenario(scenario):
    result = subprocess.run([rendered.need_node(), str(RUNTIME), scenario],
                            capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert result.returncode == 0, result.stderr or result.stdout
