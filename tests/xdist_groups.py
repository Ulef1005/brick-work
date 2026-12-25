"""Makes `pytest -n auto --dist loadgroup` keep the tests of one `xdist_group` on one worker (#254, ADR 0024).

pytest-xdist 3.8.0 tags a grouped test by assigning its group to `item._nodeid`; pytest 9.2 builds `item.nodeid` from `item._id` and no longer reads
`_nodeid`, so with that pair the groups were silently ignored and the Chrome tests ran beside each other. This hook does the same through `_id`.
It does nothing when the group is already in the node id (a pytest or xdist where the original works), so it is safe to keep.
`tests/test_xdist_groups.py` fails if a future combination loses the grouping again."""
import json
import os
from pathlib import Path

from _pytest.nodeid import coerce_node_id

# --shard I/N (scripts/check.sh runs the suite as N parallel CI jobs, #364 item 1): a shard keeps whole units, so every xdist group stays on one
# job (the site and demo builds share a folder or a lock) and every test file that is in no group stays whole too. The Chrome tests are the one
# exception: they share Chrome and a folder only within one machine, so each file of them is a unit of its own and the jobs share them out; on
# each job they still run on one worker, one at a time (on one job they had grown past 20 of its 30 minutes, 2026-12-23). Units are
# dealt largest first to the lightest shard. A unit costs what tests/shard_costs.json says (seconds measured with a BW_NO_CHROME=1 run,
# scripts/shard_costs.py rewrites it), else COST_PER_TEST seconds a test; the cost only balances the shards, nothing depends on it being right.
COST_PER_TEST = 0.1
CHROME = 'rendered'                    # the group of tests/rendered.py
CHROME_COST_PER_TEST = 2.0             # a Chrome test of a file that is not named below; they really run wherever BW_NO_CHROME is not 1, pull requests included
# Seconds of the Chrome files that take 20 seconds or more, from the four CI jobs of 2026-12-25 (#1904). To measure again: add up the durations that
# each `check shard` log lists at its end, by file, for the tests that end in `@rendered`.
CHROME_FILE_COSTS = {
    'tests/test_axe_part2.py': 417,
    'tests/test_tap_area_1787.py': 381,
    'tests/test_gate_edge_world.py': 365,
    'tests/test_axe_part1.py': 356,
    'tests/test_axe_part4.py': 311,
    'tests/test_model3d_standin_browser.py': 272,
    'tests/test_axe_part3.py': 254,
    'tests/test_model3d_controls_browser.py': 247,
    'tests/test_setdetail_frame.py': 207,
    'tests/test_popups_1787.py': 158,
    'tests/test_headings_1845.py': 94,
    'tests/test_bw_checker_found_list_1724.py': 70,
    'tests/test_part_runner_b_prime.py': 66,
    'tests/test_build_state_screens_1820.py': 60,
    'tests/test_gate_world_clock.py': 59,
    'tests/test_set_inspector_b_prime.py': 55,
    'tests/test_sets_b_prime.py': 53,
    'tests/test_accessible_names_1774.py': 43,
    'tests/test_part_check_1797.py': 41,
    'tests/test_audit_faults_1780.py': 40,
    'tests/test_capture_measure_1773.py': 39,
    'tests/test_next_steps_1782.py': 39,
    'tests/test_add_booklets_web_1788.py': 32,
    'tests/test_demo_real.py': 28,
    'tests/test_matchmaker_b_prime.py': 28,
    'tests/test_add_page_1796.py': 27,
    'tests/test_axe_gate.py': 27,
    'tests/test_bw_set_tile_counts_narrow.py': 23,
    'tests/test_bw_add_search_narrow.py': 23,
    'tests/test_stock_source_filter.py': 21,
}
SHARD_ONE_EXTRA = 60.0  # seconds of the non-pytest steps that shard 1 alone runs (names, tokens, docs, secrets, API checks)


def unit_costs():
    return json.loads((Path(__file__).with_name('shard_costs.json')).read_text())


def unit_cost(key, tests, known):
    if key.startswith(f'{CHROME} ') and os.environ.get('BW_NO_CHROME') != '1':
        return CHROME_FILE_COSTS.get(key.removeprefix(f'{CHROME} '), CHROME_COST_PER_TEST * tests)
    return known.get(key, COST_PER_TEST * tests)


def pytest_addoption(parser):
    parser.addoption('--shard', default='', metavar='I/N', help='run only the I-th of N balanced shards of the collected tests (I from 1)')


def shard_of(units, count):
    """{unit key: shard number from 1} for `units` ({key: number of tests}) dealt over `count` shards, deterministic."""
    known = unit_costs()
    cost = {key: unit_cost(key, tests, known) for key, tests in units.items()}
    # Chrome files and the rest are dealt apart: a job's Chrome tests run one after another on one worker, the rest beside them on the others, so the
    # job lasts about as long as its Chrome files and one sum of both would hide that (#1904).
    loads = {chrome: [SHARD_ONE_EXTRA] + [0.0] * (count - 1) for chrome in (True, False)}     # shard 1 also runs the steps that are not pytest
    placed = {}
    for key in sorted(units, key=lambda k: (-cost[k], k)):
        load = loads[key.startswith(f'{CHROME} ')]
        lightest = min(range(count), key=lambda i: (load[i], i))
        load[lightest] += cost[key]
        placed[key] = lightest + 1
    return placed


def unit_key(item):
    names = sorted({str(m.args[0] if m.args else m.kwargs.get('name', 'default')) for m in item.iter_markers('xdist_group')})
    file = item.nodeid.split('::', 1)[0]
    if names == [CHROME]:
        return f'{CHROME} {file}'
    return '_'.join(names) if names else file


def parse_shard(text):
    try:
        number, count = (int(part) for part in text.split('/'))
    except ValueError:
        raise SystemExit(f'--shard must look like 2/3, not {text!r}')
    if not 1 <= number <= count:
        raise SystemExit(f'--shard {text}: the shard number runs from 1 to {count}')
    return number, count


def select_shard(config, items):
    """Keep this shard's tests in `items`; report the rest as deselected. A shard with no test is an error: it would pass without checking anything."""
    number, count = parse_shard(config.getoption('--shard'))
    units = {}
    for item in items:
        key = unit_key(item)
        units[key] = units.get(key, 0) + 1
    placed = shard_of(units, count)
    kept = [item for item in items if placed[unit_key(item)] == number]
    if not kept:
        raise SystemExit(f'--shard {number}/{count} holds no test')
    dropped = [item for item in items if placed[unit_key(item)] != number]
    config.hook.pytest_deselected(items=dropped)
    items[:] = kept


def pytest_collection_modifyitems(config, items):
    if config.getoption('--shard'):
        select_shard(config, items)    # first: the group suffix that follows is added only to the tests that stay
    if not getattr(config.option, 'loadgroup', False):     # set on the workers by pytest-xdist when `--dist loadgroup` is given
        return
    for item in items:
        names = {str(m.args[0] if m.args else m.kwargs.get('name', 'default')) for m in item.iter_markers('xdist_group')}
        if names and '@' not in item.nodeid.rsplit(']', 1)[-1]:
            item._id = coerce_node_id(f'{item.nodeid}@{"_".join(sorted(names))}')
