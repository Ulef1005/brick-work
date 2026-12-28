"""#1586 slice 3, #1981: Add > Search links to sets, keeps the search on the way back, and takes a set from the address."""
from pathlib import Path
import subprocess

import pytest

from tests import rendered

RUNTIME = Path(__file__).resolve().parent / 'toni_add_open_set_runtime.cjs'


@pytest.mark.parametrize('scenario', [
    'links',
    'click_saves_search',
    'click_new_tab_does_not_save',
    'back_search_restores',
    'back_search_rubbish',
    'open_item_fresh',
    'open_item_merges_kept',
    'open_item_duplicate_check',
    'open_item_sent_and_refused',
    'open_item_blocked_storage',
])
def test_add_open_set_runtime_scenario(scenario):
    result = subprocess.run([rendered.need_node(), str(RUNTIME), scenario],
                            capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert result.returncode == 0, result.stderr or result.stdout
