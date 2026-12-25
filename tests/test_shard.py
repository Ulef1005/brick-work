"""`--shard I/N` (tests/xdist_groups.py, #364 item 1): the CI jobs together run every test once, and a group is never split."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from tests import xdist_groups

ROOT = Path(__file__).resolve().parents[1]
COUNT = 4          # as in check.yml


def seconds(units, placed, count):
    known = xdist_groups.unit_costs()
    load = [sum(xdist_groups.unit_cost(k, n, known) for k, n in units.items() if placed[k] == shard) for shard in range(1, count + 1)]
    load[0] += xdist_groups.SHARD_ONE_EXTRA                                              # shard 1 also runs the steps that are not pytest
    return load


def test_the_deal_is_deterministic_complete_and_balanced(monkeypatch):
    monkeypatch.delenv('BW_NO_CHROME', raising=False)
    units = {f'tests/test_{i}.py': 100 + i for i in range(40)} | {'site-pages': 12, 'demo': 20} | {f'rendered tests/test_c{i}.py': 5 for i in range(12)}
    first = xdist_groups.shard_of(units, COUNT)
    assert first == xdist_groups.shard_of(dict(reversed(list(units.items()))), COUNT)     # the order of collection does not matter
    assert set(first) == set(units) and set(first.values()) == {1, 2, 3, 4}
    cost = seconds(units, first, COUNT)
    assert max(cost) < 1.5 * min(cost), cost


def test_the_chrome_tests_are_shared_out_over_the_four_jobs(monkeypatch):
    """On one job they had grown past 20 minutes of its limit of 30 (2026-12-23)."""
    monkeypatch.delenv('BW_NO_CHROME', raising=False)
    units = {f'tests/test_{i}.py': 300 for i in range(120)} | {f'rendered tests/test_c{i}.py': 1 + i % 13 for i in range(45)}
    placed = xdist_groups.shard_of(units, 4)
    assert {placed[key] for key in units if key.startswith('rendered ')} == {1, 2, 3, 4}
    assert xdist_groups.unit_cost('rendered tests/test_c1.py', 40, {}) == 80               # seconds, by the number of tests in the file
    load = seconds(units, placed, 4)
    assert max(load) < 1.1 * min(load), load
    monkeypatch.setenv('BW_NO_CHROME', '1')
    assert xdist_groups.unit_cost('rendered tests/test_c1.py', 40, {}) == 40 * xdist_groups.COST_PER_TEST   # without Chrome they cost next to nothing


def test_the_chrome_time_is_even_whatever_the_other_tests_cost(monkeypatch):
    """A job lasts about as long as its Chrome files, which run one after another (#1904): the jobs' measured Chrome times had been 594, 1509, 1375 and 506 s."""
    monkeypatch.delenv('BW_NO_CHROME', raising=False)
    chrome = {f'rendered {file}': 5 for file in xdist_groups.CHROME_FILE_COSTS}
    units = chrome | {'site-pages': 113, 'demo': 21} | {f'tests/test_{i}.py': 10 + 7 * i for i in range(60)}
    load = seconds(chrome, xdist_groups.shard_of(units, COUNT), COUNT)
    assert max(load) < 1.15 * min(load), load


def test_every_chrome_file_with_a_measured_time_exists():
    assert [file for file in xdist_groups.CHROME_FILE_COSTS if not (ROOT / file).is_file()] == []


@pytest.mark.parametrize('text', ['', '3', '0/3', '4/3', 'a/b', '1/2/3'])
def test_a_bad_shard_is_refused(text):
    with pytest.raises(SystemExit):
        xdist_groups.parse_shard(text)


REPORT = """
import json, sys
import pytest
from tests.xdist_groups import unit_key

class Report:
    seen = {}

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, items):
        self.seen = {item.nodeid.split('@')[0]: unit_key(item) for item in items}

report = Report()
code = pytest.main(['--collect-only', '-q', '-p', 'no:cacheprovider', 'tests/', *sys.argv[2:]], plugins=[report])
json.dump(report.seen, open(sys.argv[1], 'w'))
sys.exit(int(code))
"""


def collected(tmp_path, name, *args):
    """{node id: unit key} of the tests a collection holds, from a child pytest (a collection inside this one would share its plugins)."""
    out = tmp_path / f'{name}.json'
    run = subprocess.run([sys.executable, '-c', REPORT, str(out), *args], cwd=ROOT, capture_output=True, text=True)
    assert run.returncode == 0, run.stdout[-1500:] + run.stderr[-1500:]
    return json.loads(out.read_text())


def test_the_shards_together_hold_every_test_once_and_keep_each_unit_whole(tmp_path):
    everything = collected(tmp_path, 'all')
    shards = [collected(tmp_path, f's{number}', '--shard', f'{number}/{COUNT}') for number in range(1, COUNT + 1)]
    flat = [test for shard in shards for test in shard]
    assert len(flat) == len(set(flat)) == len(everything) and set(flat) == set(everything)
    assert all(shards), [len(shard) for shard in shards]
    homes = {}
    for number, shard in enumerate(shards):
        for unit in shard.values():
            homes.setdefault(unit, set()).add(number)
    assert [unit for unit, where in homes.items() if len(where) > 1] == []             # a group, or a file in no group, is never split
    assert {'site-pages', 'demo'} <= set(homes)
    chrome = {number for unit, where in homes.items() if unit.startswith('rendered ') for number in where}
    assert chrome == set(range(COUNT)) and 'rendered' not in homes                 # the Chrome tests go to every job, file by file
    assert {'site-pages_site-pages-apex', 'demo_demo-base'} <= set(homes)                  # the two builds that run beside the shared ones (#364, item 2): a lost mark would put them back on one worker
