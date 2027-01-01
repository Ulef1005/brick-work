"""Checks for the Scan tab screen states, local seed script, and service worker entry (#2005)."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / 'design' / 'screens' / 'states.json'
SW = ROOT / 'static' / 'web' / 'toni' / 'sw.js'
SCAN_JS = ROOT / 'static' / 'web' / 'toni' / 'bw-add-scan.js'
SEED_CJS = ROOT / 'scripts' / 'bw_scan_seed.cjs'
CAPTURE_CJS = ROOT / 'scripts' / 'capture_screens.cjs'
EXPECTED_STATES = (
    'b258-scan-before-first',
    'b259-scan-list',
    'b260-scan-finds-nothing',
    'b261-scan-camera',
)


def _load_seed_module() -> dict:
    script = (
        f"const s=require({json.dumps(str(SEED_CJS))});"
        "console.log(JSON.stringify({"
        "STORAGE_KEY:s.STORAGE_KEY,"
        "SEEDS:s.SEEDS,"
        "unrelated:s.seedScriptFor({url:'http://127.0.0.1:5000/manage/add',state:'b1-other'}),"
        "scripts:Object.fromEntries(Object.keys(s.SEEDS).map(k=>[k,s.seedScriptFor({url:'http://127.0.0.1:5000/manage/add',state:k})]))"
        "}));"
    )
    result = subprocess.run(['node', '-e', script], check=True, capture_output=True, text=True)
    return json.loads(result.stdout)


def test_scan_states_present_and_approved() -> None:
    data = json.loads(STATES.read_text(encoding='utf-8'))
    by_screen: dict[str, list[dict]] = {}
    for entry in data['states']:
        if entry['screen'] in EXPECTED_STATES:
            by_screen.setdefault(entry['screen'], []).append(entry)

    assert set(by_screen) == set(EXPECTED_STATES)
    for name in EXPECTED_STATES:
        assert len(by_screen[name]) == 1
        entry = by_screen[name][0]
        assert entry['state'] == ''
        assert entry['built'] is True
        assert entry['approved'] is True   # 2026-12-30, design/APPROVALS.md
        assert entry['path'] == '/manage/add'
        assert entry['world'] in data['worlds'] or entry['world'] == 'frames-brickset'
        assert 'input[name=mode][value=scan]' in entry.get('script', '')


def test_seed_storage_key_matches_scan_script() -> None:
    match = re.search(r"const STORAGE_KEY = '([^']+)'", SCAN_JS.read_text(encoding='utf-8'))
    assert match is not None
    seed = _load_seed_module()
    assert seed['STORAGE_KEY'] == match.group(1)


def test_seed_contains_only_invented_rows_for_frames_258_to_261() -> None:
    seed = _load_seed_module()
    seeds = seed['SEEDS']
    assert set(seeds) == set(EXPECTED_STATES)

    assert seeds['b258-scan-before-first']['rows'] == []

    list_rows = seeds['b259-scan-list']['rows']
    assert [r['number'] for r in list_rows] == [None, '99102-1', '99112-1', '99101-1', '99190-1']
    assert list_rows[0]['pending'] is True and not any(r['pending'] for r in list_rows[1:])
    assert sum(r['quantity'] for r in list_rows) == 6                    # frame 259: "6 sets scanned"
    assert list_rows[1]['notice'] == 'Scanned again, now 2'
    assert list_rows[3]['owned'] == 1 and list_rows[4]['unknown'] is True

    # A cut-off code and a missing key are notices without a row, so a stored list never holds them.
    problem_rows = seeds['b260-scan-finds-nothing']['rows']
    assert [r['problem']['state'] for r in problem_rows] == ['none', 'several', 'unreachable', 'limit']
    assert [o['number'] for o in problem_rows[1]['problem']['sets']] == ['99103-1', '99106-1']
    camera_rows = seeds['b261-scan-camera']['rows']
    assert sum(r['quantity'] for r in camera_rows) == 2                  # the state scans one more: "Done · 3 sets"
    for row in list_rows + problem_rows + camera_rows:
        assert row['item_id'] is None and row['picture'] is None


def test_seed_and_capture_make_no_external_requests() -> None:
    seed_source = SEED_CJS.read_text(encoding='utf-8')
    assert re.search(r'https?://', seed_source) is None
    for host in ('brickset.com', 'bricklink.com', 'brickowl.com', 'rebrickable.com', 'lego.com'):
        assert host not in seed_source.lower()

    seed = _load_seed_module()
    assert seed['unrelated'] is None
    for name in EXPECTED_STATES:
        snippet = seed['scripts'][name]
        assert snippet is not None
        assert f"sessionStorage.setItem({json.dumps(seed['STORAGE_KEY'])}" in snippet
        assert 'http://127.0.0.1:5000' in snippet
    assert "'/review'" in seed['scripts']['b259-scan-list']
    assert 'new Promise(()=>{})' in seed['scripts']['b259-scan-list']

    capture_source = CAPTURE_CJS.read_text(encoding='utf-8')
    assert "require('./bw_scan_seed.cjs')" in capture_source
    assert 'sessionStorage.clear();localStorage.clear();' in capture_source
    assert 'seedScriptFor(job)' in capture_source
    assert 'removeScriptToEvaluateOnNewDocument' in capture_source


def test_sw_assets_lists_bw_add_scan_js() -> None:
    source = SW.read_text(encoding='utf-8')
    match = re.search(r'const ASSETS = \[(.*?)\];', source, flags=re.DOTALL)
    assert match is not None
    assets = re.findall(r'"([^"]+)"', match.group(1))
    assert '/static/web/toni/bw-add.js' in assets
    assert '/static/web/toni/bw-add-scan.js' in assets
    assert assets.index('/static/web/toni/bw-add-scan.js') == assets.index('/static/web/toni/bw-add.js') + 1
