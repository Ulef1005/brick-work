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
)


def _load_seed_module() -> dict:
    script = (
        f"const s=require({json.dumps(str(SEED_CJS))});"
        "console.log(JSON.stringify({"
        "STORAGE_KEY:s.STORAGE_KEY,"
        "SEEDS:s.SEEDS,"
        "unrelated:s.seedScriptFor({url:'http://127.0.0.1:5000/manage/add',out:'/tmp/other/other-1440-light.png'}),"
        "scripts:Object.fromEntries(Object.keys(s.SEEDS).map(k=>[k,s.seedScriptFor({url:'http://127.0.0.1:5000/manage/add',out:'/tmp/'+k+'/'+k+'-1440-light.png'})]))"
        "}));"
    )
    result = subprocess.run(['node', '-e', script], check=True, capture_output=True, text=True)
    return json.loads(result.stdout)


def test_scan_states_present_and_unapproved() -> None:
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
        assert entry['approved'] is False
        assert entry['path'] == '/manage/add'
        assert entry['world'] in data['worlds'] or entry['world'] == 'frames-brickset'
        assert 'input[name=mode][value=scan]' in entry.get('script', '')


def test_seed_storage_key_matches_scan_script() -> None:
    match = re.search(r"const STORAGE_KEY = '([^']+)'", SCAN_JS.read_text(encoding='utf-8'))
    assert match is not None
    seed = _load_seed_module()
    assert seed['STORAGE_KEY'] == match.group(1)


def test_seed_contains_only_invented_rows_for_frames_258_to_260() -> None:
    seed = _load_seed_module()
    seeds = seed['SEEDS']
    assert set(seeds) == set(EXPECTED_STATES)

    assert seeds['b258-scan-before-first']['rows'] == []

    list_rows = seeds['b259-scan-list']['rows']
    assert len(list_rows) == 5
    for row in list_rows:
        assert row['code'].startswith('000000099')
        assert row['item_id'] is None
        assert row['picture'] is None
        if row['number'] is not None:
            assert row['number'].startswith('99')

    assert any(not r['pending'] and r['problem'] is None and r['owned'] == 0 and not r['unknown'] and r['quantity'] == 1 for r in list_rows)
    assert any(r['pending'] is True for r in list_rows)
    assert any(r['quantity'] == 2 and r['notice'] == 'Scanned again, now 2' for r in list_rows)
    assert any(r['owned'] == 1 for r in list_rows)
    assert any(r['unknown'] is True for r in list_rows)

    problem_rows = seeds['b260-scan-finds-nothing']['rows']
    assert {r['problem']['state'] for r in problem_rows} == {
        'none', 'several', 'check', 'unreachable', 'key', 'limit',
    }
    for row in problem_rows:
        assert row['code'].startswith('000000099')
        assert row['pending'] is False
        assert row['item_id'] is None
        assert row['picture'] is None
        for option in row['problem']['sets']:
            assert option['number'].startswith('99')
            assert option['image'] is None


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
