"""Tests of the measuring fields of scripts/capture_screens.cjs and of the two tools on them, axe_states.py (#1773) and speed_measure.py (#1776)."""
import hashlib
import http.server
import json
from pathlib import Path
import subprocess
import threading

import pytest

from scripts import axe_states, speed_measure
from tests import rendered

ROOT = Path(__file__).resolve().parents[1]
PAGES = {
    '/tap': '<h1>Measured page</h1><button class="go" style="display:none">hidden</button><button class="go">first</button><button class="go">second</button>'
            '<script>document.querySelectorAll(".go").forEach(b=>b.addEventListener("click",()=>{const t=performance.now();while(performance.now()-t<60);'
            'document.body.dataset.clicked=(document.body.dataset.clicked||"")+b.textContent;}));</script>',
    '/still': '<h1>Still page</h1><div class="plain">Nothing happens here</div>',
    '/image': '<h1>Picture</h1><img src="/none.png" width="50" height="50">',
}


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        page = PAGES.get(self.path)
        body = f'<!doctype html><html lang="en"><head><title>t</title></head><body>{page}</body></html>'.encode() if page else b''
        self.send_response(200 if page else 404)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def server_url():
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f'http://127.0.0.1:{srv.server_address[1]}'
    finally:
        srv.shutdown()
        srv.server_close()


def _run(chrome: str, tmp_path: Path, *jobs: dict) -> subprocess.CompletedProcess:
    """Run the jobs in one session; job n writes n.png and, with a report, reports/n.json."""
    full = [{'out': str(tmp_path / f'{n}.png'), 'width': 800, 'height': 600, 'theme': 'light', **({'report_out': str(tmp_path / 'reports' / f'{n}.json')} if 'report' in job else {}), **job}
            for n, job in enumerate(jobs)]
    jobs_file = tmp_path / 'jobs.json'
    jobs_file.write_text(json.dumps({'jobs': full}), encoding='utf-8')
    return subprocess.run(['node', str(ROOT / 'scripts' / 'capture_screens.cjs'), chrome, str(jobs_file)], capture_output=True, text=True, timeout=180)


def _report(tmp_path: Path, n: int = 0):
    return json.loads((tmp_path / 'reports' / f'{n}.json').read_text(encoding='utf-8'))


@rendered.group
def test_report_is_written_and_screenshot_false_writes_no_png(server_url, tmp_path):
    job = {'url': server_url + '/tap', 'report': "return {title:document.querySelector('h1').textContent};"}
    res = _run(rendered.chrome(), tmp_path, {**job, 'screenshot': False}, job)
    assert res.returncode == 0, res.stderr
    assert _report(tmp_path) == _report(tmp_path, 1) == {'title': 'Measured page'}
    assert not (tmp_path / '0.png').exists() and (tmp_path / '1.png').exists()
    assert str(tmp_path / '0.png') in res.stdout


@rendered.group
def test_tap_clicks_the_first_visible_match_and_measures(server_url, tmp_path):
    res = _run(rendered.chrome(), tmp_path, {'url': server_url + '/tap', 'screenshot': False, 'tap': '.go',
                                             'report': 'return {...window.__bwVitals,clicked:document.body.dataset.clicked};'})
    assert res.returncode == 0, res.stderr
    report = _report(tmp_path)
    assert report['clicked'] == 'first'
    assert report['lcpBeforeTap'] > 0
    assert report['inp'] >= 50   # the handler is busy for 60 ms; event durations are rounded to 8 ms


@rendered.group
def test_tap_that_changes_nothing_is_not_measured_to_the_end_of_the_wait(server_url, tmp_path):
    res = _run(rendered.chrome(), tmp_path, {'url': server_url + '/still', 'screenshot': False, 'tap': '.plain',
                                             'report': "return {...window.__bwVitals,left:document.querySelectorAll('html>div').length};"})
    assert res.returncode == 0, res.stderr
    report = _report(tmp_path)
    assert isinstance(report['inp'], (int, float))
    assert report['inp'] < 500   # about 1000, the wait after the tap, when no frame is presented
    assert report['left'] == 0   # the painting element is gone before the report


@rendered.group
def test_tap_without_a_visible_match_fails(server_url, tmp_path):
    res = _run(rendered.chrome(), tmp_path, {'url': server_url + '/tap', 'screenshot': False, 'settle': 0, 'tap': '.go[style]'})
    assert res.returncode != 0
    assert '.go[style]' in res.stderr and server_url + '/tap' in res.stderr


@rendered.group
def test_throttle_applies_to_its_own_job_only(server_url, tmp_path):
    job = {'url': server_url + '/tap', 'screenshot': False, 'report': "const n=performance.getEntriesByType('navigation')[0];return n.responseEnd-n.startTime;"}
    res = _run(rendered.chrome(), tmp_path, {**job, 'throttle': {'cpu': 1, 'latency': 800, 'download': 200000, 'upload': 93750}}, job)
    assert res.returncode == 0, res.stderr
    assert _report(tmp_path) >= 700
    assert _report(tmp_path, 1) < 400


@rendered.group
def test_vendored_axe_finds_a_picture_without_alt(server_url, tmp_path):
    res = _run(rendered.chrome(), tmp_path, {'url': server_url + '/image', 'screenshot': False, 'report_files': [str(axe_states.AXE)], 'report': axe_states.REPORT})
    assert res.returncode == 0, res.stderr
    report = _report(tmp_path)
    assert report['version'] == axe_states.AXE_VERSION
    found = {v['rule']: v for v in report['violations']}
    assert found['image-alt']['nodes'][0]['target'] == 'img'


def test_vendored_axe_is_the_pinned_file_and_is_credited():
    assert hashlib.sha256(axe_states.AXE.read_bytes()).hexdigest() == axe_states.AXE_SHA256
    rows = [line for line in (ROOT / 'THIRD_PARTY_NOTICES.md').read_text(encoding='utf-8').splitlines() if f'axe-core {axe_states.AXE_VERSION}' in line]
    assert any('MPL-2.0' in row for row in rows)


def test_aggregate_counts_distinct_and_raw():
    def finding(state, width, theme, rule, impact, element):
        return {'state': state, 'width': width, 'theme': theme, 'rule': rule, 'impact': impact, 'element': element, 'html': ''}
    result = axe_states.aggregate([
        finding('A', 1440, 'light', 'region', 'moderate', 'p'), finding('A', 1440, 'light', 'image-alt', 'critical', 'img'),
        finding('A', 1440, 'dark', 'image-alt', 'critical', 'img'), finding('B', 390, 'light', 'image-alt', 'critical', 'img')])
    assert result['impacts']['critical'] == {'distinct': 2, 'raw': 3}
    assert result['impacts']['moderate'] == {'distinct': 1, 'raw': 1}
    assert result['impacts']['minor'] == {'distinct': 0, 'raw': 0}
    assert result['rules'][0] == {'rule': 'image-alt', 'impact': 'critical', 'elements': 2, 'states': 2, 'example': 'img'}
    assert [r['rule'] for r in result['rules']] == ['image-alt', 'region']
    assert result['distinct'][0]['where'] == [(1440, 'light'), (1440, 'dark')]
    assert axe_states.aggregate([])['rules'] == []
    mixed = axe_states.aggregate([finding('A', 1440, 'light', 'contrast', 'moderate', 'p'), finding('A', 390, 'light', 'contrast', 'critical', 'p')])
    assert mixed['distinct'][0]['impact'] == mixed['rules'][0]['impact'] == 'critical'   # the worst one seen, not the first
    assert '| contrast | critical | 1 | 1 |' in axe_states.summary({'version': '1', 'seconds': 1, 'states': 1, 'captures': 2, 'findings': [
        finding('A', 1440, 'light', 'contrast', 'moderate', 'p'), finding('A', 390, 'light', 'contrast', 'critical', 'p')]})


def test_spread_leaves_missing_values_out():
    assert speed_measure.spread([30, None, 10, 20]) == (20, 10, 30)
    assert speed_measure.spread([None, None]) is None
    assert speed_measure.cells([None]) == 'n/a | n/a'
