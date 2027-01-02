"""Tests for scripts/hosted_start_check.py without Docker and without external network."""
from datetime import datetime, timezone
import gzip
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
import signal
import subprocess
import sys
import tarfile
import threading
import time

from flask import Flask
import pytest
from werkzeug.serving import make_server
import yaml

from brickwork.app import setup_app
from brickwork.store4 import cli
from brickwork.store4.dump import HEADERS
from brickwork.web import catalogue_jobs
from scripts import hosted_start_check as check
from tests.web_fixtures import ROOT


@pytest.fixture(autouse=True)
def _utc_local_time():
    """Match container UTC so the app's date.today() agrees with the seeded UTC day."""
    try:
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv('TZ', 'UTC')
            if hasattr(time, 'tzset'):
                time.tzset()
            yield
    finally:
        if hasattr(time, 'tzset'):
            time.tzset()


class FakeDocker:
    """In-memory docker CLI double that tracks labelled objects and records every invocation."""

    def __init__(self, *, missing=False, info_fail=False, fail_rm=(), on_create=None):
        self.missing = missing
        self.info_fail = info_fail
        self.fail_rm = set(fail_rm)
        self.on_create = on_create
        self.calls = []
        self.objects = {}  # (kind, name) -> label

    def _result(self, args, code=0, stdout='', stderr=''):
        return subprocess.CompletedProcess(['docker', *args], code, stdout, stderr)

    def _extract_label(self, args):
        for i, arg in enumerate(args):
            if arg == '--label' and i + 1 < len(args):
                val = args[i + 1]
                return val.split('=', 1)[1] if '=' in val else val
        return ''

    def _extract_name(self, args):
        for i, arg in enumerate(args):
            if arg == '--name' and i + 1 < len(args):
                return args[i + 1]
        return args[-1]

    def run(self, *args, input=None, env=None, check=True, timeout=120):
        self.calls.append((tuple(args), input, env))
        if self.missing:
            raise check_error('docker command not found')
        if args[0] == 'info':
            if self.info_fail:
                if check:
                    raise check_error('cannot connect to docker daemon')
                return self._result(args, 1, '', 'cannot connect to docker daemon')
            payload = {
                'Architecture': 'x86_64',
                'NCPU': 4,
                'MemTotal': 8 * 1024 ** 3,
                'CgroupVersion': '2',
                'Name': 'should-never-appear',
                'ID': 'secret-host-id',
            }
            return self._result(args, 0, json.dumps(payload))
        if args[:2] == ('image', 'inspect'):
            return self._result(args, 0, 'sha256:1234567890abcdef1234567890\n')
        if args[:2] == ('network', 'create'):
            name = args[-1]
            self.objects[('network', name)] = self._extract_label(args)
            if self.on_create:
                self.on_create('network', name)
            return self._result(args, 0, name + '\n')
        if args[:2] == ('volume', 'create'):
            name = args[-1]
            self.objects[('volume', name)] = self._extract_label(args)
            if self.on_create:
                self.on_create('volume', name)
            return self._result(args, 0, name + '\n')
        if args[0] == 'run':
            name = self._extract_name(args)
            self.objects[('container', name)] = self._extract_label(args)
            if self.on_create:
                self.on_create('container', name)
            return self._result(args, 0, 'cid123\n')
        if len(args) >= 2 and args[1] == 'inspect' and args[0] in ('container', 'network', 'volume'):
            kind, name = args[0], args[-1]
            if (kind, name) not in self.objects:
                return self._result(args, 1, '', f'Error: No such {kind}: {name}')
            return self._result(args, 0, self.objects[(kind, name)] + '\n')
        if args[:2] == ('container', 'rm'):
            name = args[-1]
            if ('container', name) in self.fail_rm:
                return self._result(args, 1, '', 'device or resource busy')
            self.objects.pop(('container', name), None)
            return self._result(args, 0, name + '\n')
        if args[:2] == ('network', 'rm'):
            name = args[-1]
            if ('network', name) in self.fail_rm:
                return self._result(args, 1, '', 'network has active endpoints')
            self.objects.pop(('network', name), None)
            return self._result(args, 0, name + '\n')
        if args[:2] == ('volume', 'rm'):
            name = args[-1]
            if ('volume', name) in self.fail_rm:
                return self._result(args, 1, '', 'volume is in use')
            self.objects.pop(('volume', name), None)
            return self._result(args, 0, name + '\n')
        return self._result(args, 0, '')


def check_error(msg):
    return check.DockerError(msg)


# ---------- 1. arguments ----------

def test_parse_args_memory_order_duplicates_and_defaults():
    args = check.parse_args(['brickwork:test', '--memory', '256m,1g,512m,1g'])
    assert args.memory == [1024 ** 3, 512 * 1024 ** 2, 256 * 1024 ** 2]
    assert args.real_download is False
    assert args.cpus == 2.0
    assert args.settle == 20.0
    assert args.timeout == 3600.0


@pytest.mark.parametrize('argv', [
    ['brickwork:test', '--memory', '5m'],
    ['brickwork:test', '--memory', '0m'],
    ['brickwork:test', '--memory', 'bogus'],
    ['brickwork:test', '--memory', '512m,'],
    ['brickwork:test', '--memory', '10.5'],
    ['brickwork:test', '--cpus', '4.1'],
    ['brickwork:test', '--cpus', '0'],
    ['brickwork:test', '--settle', '-1'],
    ['brickwork:test', '--timeout', '0'],
    ['--memory', '512m', '--', '-bad-image'],
    ['-bad-image'],
    [''],
    ['brickwork:test', '--cpus', 'nan'],
    ['brickwork:test', '--cpus', 'inf'],
    ['brickwork:test', '--settle', 'nan'],
    ['brickwork:test', '--settle', 'inf'],
    ['brickwork:test', '--timeout', 'nan'],
    ['brickwork:test', '--timeout', 'inf'],
    ['brickwork:test', '--memory', '9' * 400 + 'g'],
    ['brickwork:test', '--memory', str(2 ** 63)],
])
def test_parse_args_rejects_bad_values(argv):
    with pytest.raises(SystemExit) as exc:
        check.parse_args(argv)
    assert exc.value.code == 2


# ---------- 2. sizes, cgroup, Usage ----------

def test_parse_and_show_size():
    assert check.parse_size('1024') == 1024
    assert check.parse_size('64k') == 64 * 1024
    assert check.parse_size('512M') == 512 * 1024 ** 2
    assert check.parse_size('1.5g') == int(1.5 * 1024 ** 3)
    assert check.parse_size(str(2 ** 63 - 1)) == 2 ** 63 - 1
    with pytest.raises(ValueError):
        check.parse_size('1.5')
    with pytest.raises(ValueError):
        check.parse_size('9' * 400 + 'g')
    with pytest.raises(ValueError):
        check.parse_size(str(2 ** 63))
    assert check.show_size(512 * 1024 ** 2) == '512 MB'
    assert check.show_size(1024 ** 3) == '1 GB'
    assert check.show_size(int(1.5 * 1024 ** 3)) == '1.5 GB'
    assert check.show_size(None) == 'not measured'


def test_parse_cgroup_and_missing_peak():
    full = (
        '200000000\n'
        'low 0\n'
        'oom_kill 1\n'
        'anon 50000000\n'
        'file 30000000\n'
        'kernel 10000000\n'
        'shmem 2000000\n'
        'usage_usec 1500000\n'
    )
    parsed = check.parse_cgroup(full)
    assert parsed == {'peak': 200000000, 'working': 62000000, 'oom_kill': 1, 'usage_usec': 1500000}

    no_peak = (
        'cat: /sys/fs/cgroup/memory.peak: No such file or directory\n'
        'oom_kill 0\n'
        'anon 40000000\n'
        'kernel 5000000\n'
        'usage_usec 250000\n'
    )
    parsed_no_peak = check.parse_cgroup(no_peak)
    assert parsed_no_peak['peak'] is None
    assert parsed_no_peak['working'] == 45000000
    assert parsed_no_peak['oom_kill'] == 0
    assert parsed_no_peak['usage_usec'] == 250000


def test_usage_accumulates_across_restart_and_never_invents_zero():
    empty = check.Usage()
    assert empty.snapshot() == {'peak': None, 'working_peak': None, 'cpu_seconds': None, 'oom_kills': None, 'partial': []}

    usage = check.Usage()
    usage.add({'peak': 100, 'working': 50, 'usage_usec': 1_000_000, 'oom_kill': 0})
    usage.add({'peak': 200, 'working': 80, 'usage_usec': 2_500_000, 'oom_kill': 1})
    usage.new_start()
    usage.add({'peak': 150, 'working': 90, 'usage_usec': 500_000, 'oom_kill': 2})
    snap = usage.snapshot()
    assert snap['peak'] == 200
    assert snap['working_peak'] == 90
    assert snap['cpu_seconds'] == pytest.approx(3.0)
    assert snap['oom_kills'] == 3
    assert snap['partial'] == []


def test_usage_marks_partial_and_report_shows_it():
    one_sided = check.Usage()
    one_sided.add({'peak': 100, 'working': 50, 'usage_usec': 12_300_000, 'oom_kill': 1})
    one_sided.new_start()
    snap = one_sided.snapshot()
    assert snap['cpu_seconds'] == pytest.approx(12.3)
    assert snap['oom_kills'] == 1
    assert snap['partial'] == ['cpu_seconds', 'oom_kills']

    only_cpu_missing = check.Usage()
    only_cpu_missing.add({'oom_kill': 0})
    only_cpu_missing.new_start()
    only_cpu_missing.add({'usage_usec': 4_000_000, 'oom_kill': 0})
    assert only_cpu_missing.snapshot()['partial'] == ['cpu_seconds']

    meta = {
        'date': '2027-01-02', 'image': 'bw:test', 'image_id': 'sha256:abc', 'machine': 'm',
        'docker_info': {}, 'cpus': 1.0, 'mode': 'made-up catalogue',
    }
    row_partial = {'limit': 512 * 1024 ** 2, 'passed': True, 'peak': 100, 'working_peak': 50,
                   'cpu_seconds': 12.3, 'partial': ['cpu_seconds'], 'storage': 10, 'seconds': 5.0}
    row_legacy = {'limit': 256 * 1024 ** 2, 'passed': True, 'peak': 100, 'working_peak': 50,
                  'cpu_seconds': 4.0, 'storage': 10, 'seconds': 2.0}
    report = check.format_report(meta, [row_partial, row_legacy], [])
    assert '12.3 s (partial)' in report
    assert '4.0 s' in report and '4.0 s (partial)' not in report


# ---------- 3. cause() and exit_code() ----------

def test_cause_classification():
    kind, text = check.cause('took longer than 60 s', True, 0, False, 137)
    assert kind == 'memory' and 'ran out of memory' in text and 'took longer than 60 s' in text

    kind, text = check.cause('health failed', False, 2, True, 0)
    assert kind == 'memory' and 'ran out of memory' in text

    kind, text = check.cause('connection closed', False, 0, False, 137)
    assert kind == 'stopped' and 'signal 9' in text and 'ran out of memory' not in text

    kind, text = check.cause('connection closed', False, 0, None, 137)
    assert kind == 'step' and text == 'connection closed' and 'signal 9' not in text

    kind, text = check.cause('bad status 500', False, 0, True, 0)
    assert kind == 'step' and text == 'bad status 500'


def test_exit_code_rules():
    assert check.exit_code([{'passed': True}]) == 0
    assert check.exit_code([{'passed': True}, {'passed': False, 'kind': 'memory'}]) == 3
    assert check.exit_code([{'passed': False, 'kind': 'memory'}]) == 1
    assert check.exit_code([{'passed': True}, {'passed': False, 'kind': 'step'}]) == 1
    assert check.exit_code([{'passed': True}, {'passed': False, 'kind': 'stopped'}]) == 1
    assert check.exit_code([]) == 1


# ---------- 4. Owned clean-up ----------

def test_owned_cleanup_respects_labels_unrecorded_and_failures(capsys):
    docker = FakeDocker()
    owned = check.Owned(docker, run_id='aaa111')
    docker.objects[('container', 'unrecorded-app')] = 'other'
    docker.objects[('volume', 'same-name-other-label')] = 'bbb222'

    net = owned.name('net')
    vol = owned.name('vol')
    app = owned.name('app')
    owned.create('network', net, 'network', 'create', '--label', owned.label_arg, net)
    owned.create('volume', vol, 'volume', 'create', '--label', owned.label_arg, vol)
    owned.create('container', app, 'run', '-d', '--name', app, '--label', owned.label_arg, 'img')

    # Record a name that actually belongs to another run id
    owned.items.append(('volume', 'same-name-other-label'))
    # Make network removal fail to prove it does not stop volume removal
    docker.fail_rm.add(('network', net))

    leftovers = owned.remove_all()
    assert ('container', app) not in docker.objects
    assert ('volume', vol) not in docker.objects
    assert ('volume', 'same-name-other-label') in docker.objects
    assert ('container', 'unrecorded-app') in docker.objects
    assert len(leftovers) == 1 and leftovers[0][1] == net
    err = capsys.readouterr().err
    assert f'docker network rm {net}' in err
    assert 'label is' in err

    for args, _inp, _env in docker.calls:
        assert 'prune' not in args
        assert '--filter' not in args
        assert 'unrecorded-app' not in args


def test_owned_cleanup_after_interrupted_create():
    def interrupt(kind, name):
        if kind == 'container':
            raise check.Interrupted(signal.SIGINT)

    docker = FakeDocker(on_create=interrupt)
    owned = check.Owned(docker, run_id='ccc333')
    app = owned.name('app')
    with pytest.raises(check.Interrupted):
        owned.create('container', app, 'run', '-d', '--name', app, '--label', owned.label_arg, 'img')
    assert ('container', app) in docker.objects
    assert owned.remove_all() == []
    assert ('container', app) not in docker.objects


# ---------- 5. docker run args & published port ----------

def test_container_run_args_and_port_parsing():
    args_made = check.container_run_args(
        'app1', 'app.brickwork.hosted-check=abc', 'net1', 'vol1', 512 * 1024 ** 2, 2.0, 'bw:1', real_download=False,
    )
    assert '--pull' in args_made and args_made[args_made.index('--pull') + 1] == 'never'
    assert '127.0.0.1::3333' in args_made
    mem_i = args_made.index('--memory')
    swap_i = args_made.index('--memory-swap')
    assert args_made[mem_i + 1] == args_made[swap_i + 1] == str(512 * 1024 ** 2)
    assert 'app.brickwork.hosted-check=abc' in args_made
    assert 'BW_AUTHENTICATION_PASSWORD' in args_made
    assert not any(a.startswith('BW_AUTHENTICATION_PASSWORD=') for a in args_made)
    assert 'BW_OMR_FETCH=0' in args_made
    assert 'cdn.rebrickable.com:127.0.0.1' in args_made

    args_real = check.container_run_args(
        'app1', 'app.brickwork.hosted-check=abc', 'net1', 'vol1', 512 * 1024 ** 2, 2.0, 'bw:1', real_download=True,
    )
    assert 'BW_OMR_FETCH=0' not in args_real
    assert '--add-host' not in args_real

    assert check.parse_published_port('127.0.0.1:49153\n') == 49153
    with pytest.raises(check.DockerError):
        check.parse_published_port('0.0.0.0:49153\n')
    with pytest.raises(check.DockerError):
        check.parse_published_port('[::]:49153\n')


# ---------- 6. redact and too_late ----------

def test_redact_and_too_late():
    assert check.redact('pass=secret123! and secret123!', 'secret123!') == 'pass=<redacted> and <redacted>'
    assert check.redact(None, 'pw') == ''
    assert check.redact('ok', '') == 'ok'
    assert check.too_late(datetime(2027, 1, 2, 22, 30, tzinfo=timezone.utc)) is True
    assert check.too_late(datetime(2027, 1, 2, 20, 0, tzinfo=timezone.utc)) is False


# ---------- 7 & 8. made-up catalogue ----------

def test_made_up_files_headers_manifest_and_download_reuse(tmp_path):
    files = check.made_up_files()
    assert files == check.made_up_files()  # deterministic bytes
    assert {n.removesuffix('.csv.gz') for n in files} == set(HEADERS)
    for name, expected in HEADERS.items():
        first_line = gzip.decompress(files[f'{name}.csv.gz']).decode('utf-8').splitlines()[0]
        assert first_line == expected

    day = '2027-01-02'
    raw_tar = check.made_up_tar(day)
    data = tmp_path / 'data'
    data.mkdir()
    with tarfile.open(fileobj=io.BytesIO(raw_tar), mode='r:') as tar:
        for member in tar.getmembers():
            assert member.uid == 1000 and member.gid == 1000
        tar.extractall(data, filter='data')

    src = data / 'catalogue-src' / 'rebrickable' / day
    manifest = cli.check_download(src, verify=True)
    assert manifest['date'] == day

    def fail_fetch(_url):
        raise AssertionError('must not fetch')

    got = cli.download(cli.Paths(data), day=day, fetch=fail_fetch, say=lambda *_: None)
    assert got['downloaded'] is False

    imported = cli.do_import(cli.Paths(data), src)
    assert (data / 'catalogue.db').is_file()
    assert imported['build']['counts']['sets'] >= 2


# ---------- 9. reverse proxy ----------

def test_proxy_headers_multiple_cookies_and_502():
    seen = {}

    class EchoHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            seen['headers'] = {k.lower(): v for k, v in self.headers.items()}
            body = b'hello'
            self.send_response(200)
            self.send_header('Set-Cookie', 'a=1; Secure; Path=/')
            self.send_header('Set-Cookie', 'b=2; HttpOnly; Path=/')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    upstream = ThreadingHTTPServer(('127.0.0.1', 0), EchoHandler)
    thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    thread.start()
    try:
        with check.Proxy(None) as proxy:
            client = check.Client(proxy.port)
            assert client.get('/ping', follow=False).status == 502

            proxy.set_upstream(upstream.server_port)
            resp = client.request('GET', '/echo', headers={'X-Forwarded-For': '9.8.7.6', 'X-Forwarded-Proto': 'http'})
            assert resp.status == 200 and resp.body == b'hello'
            assert seen['headers']['x-forwarded-for'] == '127.0.0.1'
            assert seen['headers']['x-forwarded-proto'] == 'https'
            assert seen['headers']['x-forwarded-host'] == 'brickwork.example'
            assert seen['headers']['x-forwarded-port'] == '443'
            assert seen['headers']['host'] == 'brickwork.example'
            set_cookies = [v for k, v in resp.headers if k.lower() == 'set-cookie']
            assert len(set_cookies) == 2
            assert client.cookies == {'a': '1', 'b': '2'}
            assert client.cookie_secure == {'a': True, 'b': False}
    finally:
        upstream.shutdown()
        upstream.server_close()
        thread.join(timeout=5)


# ---------- 10. real Flask journey behind Proxy ----------

def _make_app(data, password, monkeypatch, *, secret_key='synthetic-hosted-session'):
    for key in list(os.environ):
        if key.startswith('BW_') and key != 'BW_SECRET_KEY':
            monkeypatch.delenv(key)

    def forbid_network(*_args, **_kwargs):
        raise AssertionError('unexpected outside download')

    monkeypatch.setattr(catalogue_jobs, 'FETCH', forbid_network)
    monkeypatch.setattr(catalogue_jobs, 'LDRAW_TEXT', forbid_network)
    monkeypatch.setattr(catalogue_jobs, 'LDRAW_FILE', forbid_network)
    monkeypatch.setenv('BW_DB_PATH', str(data / 'brickwork.db'))
    monkeypatch.setenv('BW_EMBEDDED_WORKER', '0')
    monkeypatch.setenv('BW_AUTHENTICATION_PASSWORD', password)
    monkeypatch.setenv('BW_TRUSTED_PROXIES', '1')
    monkeypatch.setenv('BW_SECURE_COOKIES', '1')

    app = Flask('hosted-check-test', template_folder=str(ROOT / 'templates'), static_folder=str(ROOT / 'static'))
    setup_app(app)
    app.config.update(TESTING=True, SECRET_KEY=secret_key)
    return app


def test_real_flask_journey_behind_proxy(tmp_path, monkeypatch):
    password = 'synthetic-hosted-password'
    data = tmp_path / 'data'
    data.mkdir()
    day = check.utc_today()
    with tarfile.open(fileobj=io.BytesIO(check.made_up_tar(day)), mode='r:') as tar:
        tar.extractall(data, filter='data')

    app = _make_app(data, password, monkeypatch)

    server = make_server('127.0.0.1', 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with check.Proxy(server.server_port) as proxy:
            client = check.Client(proxy.port)
            check.step_sign_in(client, password)
            csrf, result = check.step_build_catalogue(client, timeout=60, expect_reused=True, poll_interval=0.05)
            assert result['download']['downloaded'] is False
            check.step_open_set(client, check.MADE_UP_SET)
            receipt_url = check.step_add_set(client, csrf, check.MADE_UP_SET)
            check.step_find_again(client, check.Client(proxy.port), password, check.MADE_UP_SET, receipt_url)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_unauthenticated_client_fails_open_set_and_old_session(tmp_path, monkeypatch):
    password = 'synthetic-hosted-password'
    data = tmp_path / 'data'
    data.mkdir()
    app = _make_app(data, password, monkeypatch)
    server = make_server('127.0.0.1', 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with check.Proxy(server.server_port) as proxy:
            anon = check.Client(proxy.port)
            with pytest.raises(check.StepFailed) as open_exc:
                check.step_open_set(anon, check.MADE_UP_SET)
            assert open_exc.value.step == 'open a set page'
            assert '/login' in open_exc.value.reason

            with pytest.raises(check.StepFailed) as find_exc:
                check.step_find_again(anon, check.Client(proxy.port), password, check.MADE_UP_SET, '/manage/receipt/1')
            assert find_exc.value.step == 'find everything again'
            assert '/login' in find_exc.value.reason
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# ---------- 10b. review fixes: _run_step, Sampler, Owned, Docker, day checks ----------

@pytest.mark.parametrize('exc', [
    check.DockerError('boom'),
    OSError('disk full'),
    http.client.HTTPException('bad http'),
    ValueError('bad json'),
    subprocess.SubprocessError('sub failed'),
])
def test_run_step_wraps_exceptions(exc):
    steps = []

    def fail():
        raise exc

    with pytest.raises(check.StepFailed) as info:
        check._run_step(512 * 1024 ** 2, 'restart', steps, fail)
    assert info.value.step == 'restart'
    assert str(exc) in info.value.reason
    assert len(steps) == 1 and steps[0]['name'] == 'restart'


def test_run_step_overrides_inner_step_name_and_lets_interrupted_through():
    steps = []

    def inner_fail():
        raise check.StepFailed('follow redirect', 'too many redirects')

    with pytest.raises(check.StepFailed) as info:
        check._run_step(512 * 1024 ** 2, 'restart', steps, inner_fail)
    assert info.value.step == 'restart'
    assert info.value.reason == 'too many redirects'

    def interrupt():
        raise check.Interrupted(signal.SIGINT)

    with pytest.raises(check.Interrupted):
        check._run_step(512 * 1024 ** 2, 'restart', steps, interrupt)


def test_sampler_pause_and_resume_avoid_double_count():
    class CounterDocker:
        def __init__(self):
            self.lock = threading.Lock()
            self.usec = 1_500_000
            self.calls = 0
            self.in_exec = threading.Event()
            self.release_exec = threading.Event()
            self.block_first = True

        def run(self, *args, check=False, timeout=10):
            with self.lock:
                self.calls += 1
                usec = self.usec
                block = self.block_first
                self.block_first = False
            if block:
                self.in_exec.set()
                self.release_exec.wait(timeout=5)
            stdout = f'100000\noom_kill 0\nanon 50000\nusage_usec {usec}\n'
            return subprocess.CompletedProcess(['docker', *args], 0, stdout, '')

    dk = CounterDocker()
    sampler = check.Sampler(dk, 'app1', interval=0.01)
    sampler.start()
    assert dk.in_exec.wait(timeout=5)

    pause_done = threading.Event()

    def do_pause():
        sampler.pause()
        pause_done.set()

    t = threading.Thread(target=do_pause)
    t.start()
    assert not pause_done.wait(timeout=0.05)
    dk.release_exec.set()
    assert pause_done.wait(timeout=5)
    t.join(timeout=5)

    calls_at_pause = dk.calls
    sampler.sample()
    time.sleep(0.05)
    assert dk.calls == calls_at_pause
    assert sampler.snapshot()['cpu_seconds'] == pytest.approx(1.5)

    with dk.lock:
        dk.usec = 500_000
    sampler.resume()
    sampler.stop()
    assert sampler.snapshot()['cpu_seconds'] == pytest.approx(2.0)


def test_owned_cleanup_continues_after_docker_error(capsys):
    class ErrDocker(FakeDocker):
        def __init__(self, inspect_err, rm_err):
            super().__init__()
            self.inspect_err = inspect_err
            self.rm_err = rm_err

        def run(self, *args, input=None, env=None, check=True, timeout=120):
            if len(args) >= 3 and args[1] == 'inspect' and (args[0], args[-1]) == self.inspect_err:
                raise check_error('inspect timed out')
            if len(args) >= 3 and args[1] == 'rm' and (args[0], args[-1]) == self.rm_err:
                raise check_error('rm timed out')
            return super().run(*args, input=input, env=env, check=check, timeout=timeout)

    owned = check.Owned(FakeDocker(), run_id='eee555')
    net = owned.name('net')
    vol = owned.name('vol')
    app = owned.name('app')
    docker = ErrDocker(inspect_err=('network', net), rm_err=('container', app))
    owned.docker = docker
    owned.create('network', net, 'network', 'create', '--label', owned.label_arg, net)
    owned.create('volume', vol, 'volume', 'create', '--label', owned.label_arg, vol)
    owned.create('container', app, 'run', '-d', '--name', app, '--label', owned.label_arg, 'img')

    leftovers = owned.remove_all()
    assert ('volume', vol) not in docker.objects
    assert ('container', app) in docker.objects
    assert ('network', net) in docker.objects
    assert {(k, n) for k, n, _c, _d in leftovers} == {('container', app), ('network', net)}
    err = capsys.readouterr().err
    assert 'rm timed out' in err and 'inspect timed out' in err


def test_docker_run_lets_child_finish_on_interrupt_and_ignores_signals(tmp_path):
    started = tmp_path / 'started'
    done = tmp_path / 'done'
    child = (
        'import pathlib, time; '
        f'pathlib.Path({str(started)!r}).write_text("1"); '
        'time.sleep(0.4); '
        f'pathlib.Path({str(done)!r}).write_text("ok"); '
        'print("finished")'
    )
    dk = check.Docker(program=[sys.executable, '-c', child])

    def send_sigint():
        deadline = time.monotonic() + 5
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        os.kill(os.getpid(), signal.SIGINT)

    prev = check._install_signals()
    sender = threading.Thread(target=send_sigint, daemon=True)
    try:
        sender.start()
        with pytest.raises(check.Interrupted) as exc:
            dk.run('create')
        assert exc.value.signum == signal.SIGINT
        assert done.read_text() == 'ok'
        for sig in check._HANDLED_SIGNALS:
            assert signal.getsignal(sig) == signal.SIG_IGN
    finally:
        sender.join(timeout=5)
        check._restore_signals(prev)


def test_made_up_seed_uses_current_utc_day_and_real_checks_day_before_press(monkeypatch):
    captured = {}

    class SeedDocker(FakeDocker):
        def run(self, *args, input=None, env=None, check=True, timeout=120):
            if args[0] == 'run' and '--rm' in args:
                captured['input'] = input
                captured['timeout'] = timeout
                raise check_error('stop after seed')
            return super().run(*args, input=input, env=env, check=check, timeout=timeout)

    monkeypatch.setattr(check, 'utc_today', lambda: '2027-01-03')
    dk = SeedDocker()
    owned = check.Owned(dk, run_id='day001')
    with check.Proxy(None) as proxy:
        entry, _kept = check.run_limit(
            dk, owned, proxy, 'bw:test', 'pw', 512 * 1024 ** 2,
            cpus=1.0, real_download=False, settle=0, timeout=10,
            index=0, first_volume=None, first_day='2027-01-02',
        )
    assert entry['passed'] is False
    assert captured['timeout'] == 1800
    with tarfile.open(fileobj=io.BytesIO(captured['input']), mode='r:') as tar:
        assert 'catalogue-src/rebrickable/2027-01-03/manifest.json' in tar.getnames()

    # Real mode at a later limit checks utc_today() again directly before POST /manage/first-run/catalogue
    posts = []
    days = iter(['2027-01-02', '2027-01-03'])

    class MiniHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _empty(self, status, headers=()):
            self.send_response(status)
            for key, value in headers:
                self.send_header(key, value)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def do_GET(self):
            if self.path == '/api/v1/health':
                self._empty(200)
                return
            if self.path == '/manage/get-started':
                if 's=1' not in (self.headers.get('Cookie') or ''):
                    self._empty(302, [('Location', '/login')])
                    return
                body = (
                    b'<form action="/manage/first-run/catalogue" method="post">'
                    b'<input type="hidden" name="csrf_token" value="tok">'
                    b'<button type="submit" name="action" value="first">Go</button></form>'
                )
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self._empty(404)

        def do_POST(self):
            length = int(self.headers.get('Content-Length') or '0')
            if length > 0:
                self.rfile.read(length)
            if self.path == '/login':
                self._empty(302, [('Set-Cookie', 's=1; Secure; Path=/'), ('Location', '/manage/get-started')])
                return
            posts.append(self.path)
            self._empty(500)

    server = ThreadingHTTPServer(('127.0.0.1', 0), MiniHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    copy_timeouts = []

    class MiniDocker(FakeDocker):
        def run(self, *args, input=None, env=None, check=True, timeout=120):
            if args[0] == 'run' and '--rm' in args:
                copy_timeouts.append(timeout)
                return self._result(args, 0, '')
            if args[0] == 'port':
                return self._result(args, 0, f'127.0.0.1:{server.server_port}\n')
            if args[0] == 'inspect':
                return self._result(args, 0, 'true|0|false\n')
            if args[0] == 'exec' and args[2] == 'cat':
                return self._result(args, 0, '100\noom_kill 0\nanon 50\nusage_usec 1000\n')
            if args[0] == 'exec' and args[2:4] == ('du', '-sk'):
                return self._result(args, 0, '12\t/app/data\n')
            return super().run(*args, input=input, env=env, check=check, timeout=timeout)

    try:
        monkeypatch.setattr(check, 'utc_today', lambda: next(days))
        monkeypatch.setattr(check, 'SAMPLE_INTERVAL', 0.05)
        monkeypatch.setattr(check, 'HEALTH_INTERVAL', 0.05)
        monkeypatch.setattr(check, 'HEALTH_TIMEOUT', 10.0)
        dk2 = MiniDocker()
        owned2 = check.Owned(dk2, run_id='day002')
        with check.Proxy(None) as proxy:
            entry2, _kept = check.run_limit(
                dk2, owned2, proxy, 'bw:test', 'pw', 512 * 1024 ** 2,
                cpus=1.0, real_download=True, settle=0, timeout=10,
                index=1, first_volume='v0', first_day='2027-01-02',
            )
        assert copy_timeouts == [1800]
        assert entry2['passed'] is False, entry2
        assert entry2['failed_step'] == 'build the catalogue', entry2
        assert 'UTC day changed' in entry2['reason'], entry2
        assert posts == []
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# ---------- 11. whole main() ----------

def test_main_stops_on_oom_and_returns_3(tmp_path, capsys):
    docker = FakeDocker()
    seen_limits = []
    seen_passwords = []
    json_file = tmp_path / 'report.json'

    def fake_runner(dk, owned, proxy, image, password, limit, **_kw):
        seen_limits.append(limit)
        seen_passwords.append(password)
        if limit == 1024 ** 3:
            return {
                'limit': limit, 'passed': True, 'failed_step': None, 'kind': None, 'reason': None,
                'peak': 400 * 1024 ** 2, 'working_peak': 200 * 1024 ** 2, 'cpu_seconds': 5.0,
                'oom_kills': 0, 'storage': 10 * 1024 ** 2, 'seconds': 10.0,
                'steps': [{'name': 'sign in', 'seconds': 0.5}], 'built': {'sets': 2}, 'download_reused': True,
            }, None
        print(f'FAILED at {check.show_size(limit)} in step "build the catalogue": ran out of memory (the system stopped a process)',
              file=sys.stderr)
        return {
            'limit': limit, 'passed': False, 'failed_step': 'build the catalogue', 'kind': 'memory',
            'reason': 'ran out of memory (the system stopped a process)',
            'peak': limit, 'working_peak': limit, 'cpu_seconds': 3.0,
            'oom_kills': 1, 'storage': None, 'seconds': 4.0,
            'steps': [], 'built': {}, 'download_reused': True,
        }, None

    code = check.main(['bw:test', '--memory', '1g,512m,256m', '--json', str(json_file)], docker=docker, limit_runner=fake_runner)
    assert code == 3
    assert seen_limits == [1024 ** 3, 512 * 1024 ** 2]  # 256m never started
    out = capsys.readouterr()
    raw_json = json_file.read_text(encoding='utf-8')
    assert '512 MB' in out.err and 'build the catalogue' in out.err
    assert '256 MB' in out.out
    assert 'should-never-appear' not in out.out
    assert 'secret-host-id' not in out.out
    for pw in seen_passwords:
        assert pw not in out.out
        assert pw not in out.err
        assert pw not in raw_json
    saved = json.loads(raw_json)
    assert saved['meta']['docker_info'] == {'Architecture': 'x86_64', 'NCPU': 4, 'MemTotal': 8 * 1024 ** 3, 'CgroupVersion': '2'}
    assert saved['not_tried'] == [256 * 1024 ** 2]
    assert saved['interrupted'] is False
    assert saved['clean_up_failed'] is False
    assert docker.objects == {}


def test_main_interrupted_cleans_up_and_returns_130(tmp_path, capsys):
    docker = FakeDocker()
    json_file = tmp_path / 'interrupted.json'

    def interrupting_runner(dk, owned, proxy, image, password, limit, **_kw):
        net = owned.name('net')
        owned.create('network', net, 'network', 'create', '--label', owned.label_arg, net)
        raise check.Interrupted(signal.SIGINT)

    code = check.main(['bw:test', '--memory', '1g,512m,256m', '--json', str(json_file)], docker=docker, limit_runner=interrupting_runner)
    assert code == 130
    assert docker.objects == {}
    out = capsys.readouterr()
    assert 'INTERRUPTED: this run did not finish.' in out.out
    saved = json.loads(json_file.read_text(encoding='utf-8'))
    assert saved['interrupted'] is True
    assert saved['clean_up_failed'] is False
    assert saved['not_tried'] == [1024 ** 3, 512 * 1024 ** 2, 256 * 1024 ** 2]


def test_main_missing_docker_returns_1_without_creating_anything(capsys):
    docker = FakeDocker(missing=True)
    code = check.main(['bw:test', '--memory', '512m'], docker=docker)
    assert code == 1
    assert 'docker command not found' in capsys.readouterr().err
    assert len(docker.calls) == 1
    assert docker.objects == {}


# ---------- 12. end-to-end main() with real Flask app behind AppDocker ----------

class AppDocker:
    """Docker double whose container runs the real Flask app on a tmp_path volume."""

    def __init__(self, tmp_path, monkeypatch, *, oom_memory=None, restart_error_memory=None, storage_kb=12345):
        self.tmp_path = tmp_path
        self.monkeypatch = monkeypatch
        self.oom_memory = oom_memory
        self.restart_error_memory = restart_error_memory
        self.storage_kb = storage_kb
        self.calls = []
        self.objects = {}       # (kind, name) -> label
        self.volumes = {}       # vol_name -> Path
        self.containers = {}    # container_name -> info dict
        self.passwords = []
        self.ports = []

    def _result(self, args, code=0, stdout='', stderr=''):
        return subprocess.CompletedProcess(['docker', *args], code, stdout, stderr)

    def _opt(self, args, flag):
        for i, arg in enumerate(args):
            if arg == flag and i + 1 < len(args):
                return args[i + 1]
        return None

    def _stop_container(self, name):
        info = self.containers.pop(name, None)
        if info is None:
            return
        info['server'].shutdown()
        info['server'].server_close()
        info['thread'].join(timeout=5)

    def close_all(self):
        for name in list(self.containers):
            self._stop_container(name)

    def _run_setup(self, data, password):
        env = {k: v for k, v in os.environ.items() if not k.startswith('BW_')}
        env['BW_DB_PATH'] = str(data / 'brickwork.db')
        env['BW_AUTHENTICATION_PASSWORD'] = password
        subprocess.run(
            [sys.executable, '-m', 'brickwork.web.cli', 'setup', '--if-missing'],
            cwd=ROOT, env=env, capture_output=True, check=True,
        )

    def _start_server(self, data, password):
        self._run_setup(data, password)
        app = _make_app(data, password, self.monkeypatch)
        server = make_server('127.0.0.1', 0, app, threaded=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server, thread

    def run(self, *args, input=None, env=None, check=True, timeout=120):
        self.calls.append((tuple(args), input, env, timeout))
        if args[0] == 'info':
            payload = {
                'Architecture': 'x86_64', 'NCPU': 4, 'MemTotal': 8 * 1024 ** 3,
                'CgroupVersion': '2', 'Name': 'should-never-appear', 'ID': 'secret-host-id',
            }
            return self._result(args, 0, json.dumps(payload))
        if args[:2] == ('image', 'inspect'):
            return self._result(args, 0, 'sha256:1234567890abcdef1234567890\n')
        if args[:2] == ('network', 'create'):
            name = args[-1]
            self.objects[('network', name)] = self._opt(args, '--label').split('=', 1)[1]
            return self._result(args, 0, name + '\n')
        if args[:2] == ('volume', 'create'):
            name = args[-1]
            folder = self.tmp_path / name
            folder.mkdir()
            self.volumes[name] = folder
            self.objects[('volume', name)] = self._opt(args, '--label').split('=', 1)[1]
            return self._result(args, 0, name + '\n')
        if args[0] == 'run' and '--rm' in args:
            vol_spec = self._opt(args, '--volume')
            vol_name = vol_spec.split(':', 1)[0]
            if input is not None:
                with tarfile.open(fileobj=io.BytesIO(input), mode='r:') as tar:
                    tar.extractall(self.volumes[vol_name], filter='data')
            return self._result(args, 0, '')
        if args[0] == 'run' and '-d' in args:
            name = self._opt(args, '--name')
            label = self._opt(args, '--label').split('=', 1)[1]
            vol_name = self._opt(args, '--volume').split(':', 1)[0]
            memory = int(self._opt(args, '--memory'))
            assert env is not None and 'BW_AUTHENTICATION_PASSWORD' in env
            password = env['BW_AUTHENTICATION_PASSWORD']
            assert not any(password in str(a) for a in args)
            self.passwords.append(password)
            server, thread = self._start_server(self.volumes[vol_name], password)
            self.ports.append(server.server_port)
            self.objects[('container', name)] = label
            self.containers[name] = {
                'server': server, 'thread': thread, 'port': server.server_port,
                'data': self.volumes[vol_name], 'password': password, 'memory': memory,
                'restarted': False,
            }
            return self._result(args, 0, 'cid123\n')
        if args[0] == 'port':
            name = args[1]
            return self._result(args, 0, f"127.0.0.1:{self.containers[name]['port']}\n")
        if args[0] == 'restart':
            assert args[1] == '-t'
            name = args[-1]
            info = self.containers[name]
            if self.restart_error_memory is not None and info['memory'] == self.restart_error_memory:
                raise check_error('restart boom')
            old_server, old_thread = info['server'], info['thread']
            old_server.shutdown()
            # Bind the new server before closing the old socket so the OS picks another port
            new_server, new_thread = self._start_server(info['data'], info['password'])
            old_server.server_close()
            old_thread.join(timeout=5)
            info['server'], info['thread'], info['port'] = new_server, new_thread, new_server.server_port
            info['restarted'] = True
            self.ports.append(new_server.server_port)
            return self._result(args, 0, name + '\n')
        if args[0] == 'exec':
            name = args[1]
            info = self.containers[name]
            if args[2] == 'cat':
                if self.oom_memory is not None and info['memory'] == self.oom_memory:
                    mem = info['memory']
                    return self._result(args, 0, f'{mem}\noom_kill 1\nanon {mem}\nusage_usec 1500000\n')
                usec = 500000 if info['restarted'] else 1500000
                return self._result(args, 0, f'200000000\noom_kill 0\nanon 50000000\nkernel 10000000\nusage_usec {usec}\n')
            if args[2:4] == ('du', '-sk'):
                return self._result(args, 0, f'{self.storage_kb}\t/app/data\n')
            return self._result(args, 0, '')
        if args[0] == 'inspect':
            name = args[-1]
            if name not in self.containers:
                return self._result(args, 1, '', f'Error: No such container: {name}')
            info = self.containers[name]
            if self.oom_memory is not None and info['memory'] == self.oom_memory:
                return self._result(args, 0, 'false|137|true\n')
            return self._result(args, 0, 'true|0|false\n')
        if args[0] == 'logs':
            name = args[-1]
            info = self.containers[name]
            return self._result(args, 0, f"starting with password={info['password']}\nline two\n")
        if len(args) >= 2 and args[1] == 'inspect' and args[0] in ('container', 'network', 'volume'):
            kind, name = args[0], args[-1]
            if (kind, name) not in self.objects:
                return self._result(args, 1, '', f'Error: No such {kind}: {name}')
            return self._result(args, 0, self.objects[(kind, name)] + '\n')
        if args[:2] == ('container', 'rm'):
            name = args[-1]
            self._stop_container(name)
            self.objects.pop(('container', name), None)
            return self._result(args, 0, name + '\n')
        if args[:2] in (('network', 'rm'), ('volume', 'rm')):
            self.objects.pop((args[0], args[-1]), None)
            return self._result(args, 0, args[-1] + '\n')
        return self._result(args, 0, '')


def _shorten_waits(monkeypatch):
    monkeypatch.setattr(check, 'POLL_INTERVAL', 0.05)
    monkeypatch.setattr(check, 'SAMPLE_INTERVAL', 0.05)
    monkeypatch.setattr(check, 'HEALTH_INTERVAL', 0.05)
    monkeypatch.setattr(check, 'HEALTH_TIMEOUT', 15.0)


def test_main_end_to_end_pass(tmp_path, monkeypatch, capsys):
    _shorten_waits(monkeypatch)
    docker = AppDocker(tmp_path, monkeypatch)
    json_file = tmp_path / 'report.json'
    try:
        code = check.main(['bw:test', '--memory', '1g', '--settle', '0', '--json', str(json_file)], docker=docker)
    finally:
        docker.close_all()
    assert code == 0
    out = capsys.readouterr()
    raw_json = json_file.read_text(encoding='utf-8')
    saved = json.loads(raw_json)
    entry = saved['results'][0]
    assert entry['passed'] is True
    assert entry['download_reused'] is True
    assert [s['name'] for s in entry['steps']] == [
        'start the container',
        'answer the health check',
        'sign in',
        'build the catalogue',
        'let the background work run',
        'open a set page',
        'add the set',
        'restart',
        'find everything again',
    ]
    assert '| Memory limit | Result | Peak memory | Working memory | Processor time | Storage | Duration |' in out.out
    assert entry['peak'] == 200_000_000
    assert entry['working_peak'] == 60_000_000
    assert entry['cpu_seconds'] == pytest.approx(2.0)
    assert entry['oom_kills'] == 0
    assert entry['storage'] == 12345 * 1024
    assert len(docker.ports) == 2 and docker.ports[0] != docker.ports[1]
    assert docker.objects == {}
    assert len(docker.passwords) == 1
    pw = docker.passwords[0]
    assert pw not in out.out and pw not in out.err and pw not in raw_json
    for args, _inp, _env, _timeout in docker.calls:
        assert all(pw not in str(a) for a in args)
    seed_calls = [t for args, _inp, _env, t in docker.calls if args[0] == 'run' and '--rm' in args]
    assert seed_calls == [1800]


def test_main_end_to_end_oom_exit_3(tmp_path, monkeypatch, capsys):
    _shorten_waits(monkeypatch)
    docker = AppDocker(tmp_path, monkeypatch, oom_memory=512 * 1024 ** 2)
    try:
        code = check.main(['bw:test', '--memory', '1g,512m', '--settle', '0'], docker=docker)
    finally:
        docker.close_all()
    assert code == 3
    out = capsys.readouterr()
    assert '512 MB' in out.err
    assert 'answer the health check' in out.err
    assert 'ran out of memory' in out.err
    assert '<redacted>' in out.err
    for pw in docker.passwords:
        assert pw not in out.out and pw not in out.err
    assert docker.objects == {}


def test_main_end_to_end_restart_error_exit_1(tmp_path, monkeypatch, capsys):
    _shorten_waits(monkeypatch)
    docker = AppDocker(tmp_path, monkeypatch, restart_error_memory=512 * 1024 ** 2)
    json_file = tmp_path / 'restart.json'
    try:
        code = check.main(['bw:test', '--memory', '1g,512m', '--settle', '0', '--json', str(json_file)], docker=docker)
    finally:
        docker.close_all()
    assert code == 1
    out = capsys.readouterr()
    assert '512 MB' in out.err
    assert 'restart' in out.err
    saved = json.loads(json_file.read_text(encoding='utf-8'))
    assert saved['results'][1]['failed_step'] == 'restart'
    assert saved['results'][1]['storage'] == 12345 * 1024
    assert docker.objects == {}


def test_run_limit_final_check_fails_when_oom_killed_true(tmp_path, monkeypatch, capsys):
    _shorten_waits(monkeypatch)

    class FinalOomDocker(AppDocker):
        def run(self, *args, input=None, env=None, check=True, timeout=120):
            if args[0] == 'inspect' and '--format' in args and 'OOMKilled' in args[2]:
                info = self.containers.get(args[-1])
                if info is not None and info['restarted']:
                    return self._result(args, 0, 'true|0|true\n')
            return super().run(*args, input=input, env=env, check=check, timeout=timeout)

    docker = FinalOomDocker(tmp_path, monkeypatch)
    json_file = tmp_path / 'final-oom.json'
    try:
        code = check.main(['bw:test', '--memory', '1g', '--settle', '0', '--json', str(json_file)], docker=docker)
    finally:
        docker.close_all()
    assert code == 1
    out = capsys.readouterr()
    assert 'find everything again' in out.err
    saved = json.loads(json_file.read_text(encoding='utf-8'))
    entry = saved['results'][0]
    assert entry['passed'] is False
    assert entry['kind'] == 'memory'
    assert entry['failed_step'] == 'find everything again'
    assert entry['oom_kills'] == 0
    assert entry['download_reused'] is True
    assert docker.objects == {}


def test_run_limit_step_failed_with_inspect_timeout(capsys):
    class TimeoutInspectDocker(FakeDocker):
        def run(self, *args, input=None, env=None, check=True, timeout=120):
            if args[0] == 'run' and '--rm' in args:
                raise check_error('seed boom')
            if args[0] == 'inspect':
                raise check_error('docker inspect timed out after 120 s')
            return super().run(*args, input=input, env=env, check=check, timeout=timeout)

    dk = TimeoutInspectDocker()
    assert check.inspect_state(dk, 'any-container') == {'running': None, 'exit_code': None, 'oom_killed': False}

    owned = check.Owned(dk, run_id='ins001')
    with check.Proxy(None) as proxy:
        entry, kept = check.run_limit(
            dk, owned, proxy, 'bw:test', 'pw', 512 * 1024 ** 2,
            cpus=1.0, real_download=False, settle=0, timeout=10,
            index=0, first_volume=None, first_day='2027-01-02',
        )
    assert kept is None
    assert entry['passed'] is False
    assert entry['failed_step'] == 'start the container'
    assert entry['kind'] == 'step'
    assert 'seed boom' in entry['reason']
    assert entry['download_reused'] is None
    assert 'start the container' in capsys.readouterr().err
    assert dk.objects == {}


def test_run_limit_final_check_fails_when_state_unknown(monkeypatch, capsys):
    job_state = {'state': 'done', 'result': {'download': {'downloaded': False}, 'build': {'sets': 1}}, 'added': False}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _empty(self, status, headers=()):
            self.send_response(status)
            for key, value in headers:
                self.send_header(key, value)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def _json(self, payload):
            body = json.dumps(payload).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == '/api/v1/health':
                self._empty(200)
                return
            if self.path == '/manage/get-started':
                if 's=1' not in (self.headers.get('Cookie') or ''):
                    self._empty(302, [('Location', '/login')])
                    return
                body = (
                    b'<form action="/manage/first-run/catalogue" method="post">'
                    b'<input type="hidden" name="csrf_token" value="tok">'
                    b'<button type="submit" name="action" value="first">Go</button></form>'
                )
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == '/manage/catalogue/job':
                self._json(job_state)
                return
            if self.path == '/collection/sets':
                body = check.MADE_UP_SET.encode('utf-8') if job_state['added'] else b'empty'
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path in (f'/collection/item/set/{check.MADE_UP_SET}', '/manage/receipt/1'):
                body = check.MADE_UP_SET.encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self._empty(404)

        def do_POST(self):
            length = int(self.headers.get('Content-Length') or '0')
            if length > 0:
                self.rfile.read(length)
            if self.path == '/login':
                self._empty(302, [('Set-Cookie', 's=1; Secure; Path=/'), ('Location', '/manage/get-started')])
                return
            if self.path == '/manage/first-run/catalogue':
                self._empty(302, [('Location', '/manage/get-started')])
                return
            if self.path == '/manage/add/review':
                self._json({'token': 't', 'items': [{'set_num': check.MADE_UP_SET}], 'unresolved': []})
                return
            if self.path == '/manage/add/confirm':
                job_state['added'] = True
                self._json({'receipts': [{'url': '/manage/receipt/1', 'copies': 1}]})
                return
            self._empty(404)

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    class FinalUnknownDocker(FakeDocker):
        def __init__(self):
            super().__init__()
            self.saw_du = False

        def run(self, *args, input=None, env=None, check=True, timeout=120):
            if args[0] == 'port':
                return self._result(args, 0, f'127.0.0.1:{server.server_port}\n')
            if args[0] == 'exec' and args[2] == 'cat':
                return self._result(args, 0, '100\noom_kill 0\nanon 50\nusage_usec 1000\n')
            if args[0] == 'exec' and args[2:4] == ('du', '-sk'):
                self.saw_du = True
                return self._result(args, 0, '12\t/app/data\n')
            if args[0] == 'inspect':
                if self.saw_du:
                    return self._result(args, 1, '', 'permission denied')
                return self._result(args, 0, 'true|0|false\n')
            return super().run(*args, input=input, env=env, check=check, timeout=timeout)

    try:
        monkeypatch.setattr(check, 'SAMPLE_INTERVAL', 0.05)
        monkeypatch.setattr(check, 'HEALTH_INTERVAL', 0.05)
        monkeypatch.setattr(check, 'HEALTH_TIMEOUT', 10.0)
        monkeypatch.setattr(check, 'POLL_INTERVAL', 0.05)
        dk = FinalUnknownDocker()
        owned = check.Owned(dk, run_id='unk001')
        with check.Proxy(None) as proxy:
            entry, kept = check.run_limit(
                dk, owned, proxy, 'bw:test', 'pw', 512 * 1024 ** 2,
                cpus=1.0, real_download=False, settle=0, timeout=10,
                index=0, first_volume=None, first_day='2027-01-02',
            )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    assert kept is None
    assert entry['passed'] is False
    assert entry['kind'] == 'step'
    assert entry['failed_step'] == 'read the container state'
    assert 'state unknown' in entry['reason']
    assert 'read the container state' in capsys.readouterr().err
    assert dk.objects == {}


# ---------- 13. extra review fixes ----------

def test_main_cleanup_failure_stops_and_returns_1(tmp_path, capsys):
    for scenario in ('pass', 'interrupted'):
        docker = FakeDocker()
        seen = []
        json_file = tmp_path / f'{scenario}.json'

        def fake_runner(dk, owned, proxy, image, password, limit, **_kw):
            seen.append(limit)
            vol = owned.name('vol')
            owned.create('volume', vol, 'volume', 'create', '--label', owned.label_arg, vol)
            if limit == 1024 ** 3:
                docker.fail_rm.add(('volume', vol))
                owned.remove_all()
                docker.fail_rm.discard(('volume', vol))  # final remove_all in main succeeds
                if scenario == 'interrupted':
                    raise check.Interrupted(signal.SIGTERM)
                return {
                    'limit': limit, 'passed': True, 'failed_step': None, 'kind': None, 'reason': None,
                    'peak': 100, 'working_peak': 50, 'cpu_seconds': 1.0, 'oom_kills': 0, 'partial': [],
                    'storage': 10, 'seconds': 1.0, 'steps': [], 'built': {}, 'download_reused': True,
                }, None
            return {
                'limit': limit, 'passed': False, 'failed_step': 'build', 'kind': 'memory', 'reason': 'oom',
                'peak': limit, 'working_peak': limit, 'cpu_seconds': 1.0, 'oom_kills': 1, 'partial': [],
                'storage': None, 'seconds': 1.0, 'steps': [], 'built': {}, 'download_reused': True,
            }, None

        code = check.main(['bw:test', '--memory', '1g,512m,256m', '--json', str(json_file)], docker=docker, limit_runner=fake_runner)
        err = capsys.readouterr().err
        saved = json.loads(json_file.read_text(encoding='utf-8'))
        assert seen == [1024 ** 3]
        assert saved['clean_up_failed'] is True
        assert 'could not be removed' in err
        if scenario == 'interrupted':
            assert code == 128 + signal.SIGTERM
            assert saved['interrupted'] is True
            assert saved['not_tried'] == [1024 ** 3, 512 * 1024 ** 2, 256 * 1024 ** 2]
        else:
            assert code == 1
            assert saved['interrupted'] is False
            assert saved['not_tried'] == [512 * 1024 ** 2, 256 * 1024 ** 2]


def test_main_cleanup_failure_overrides_exit_3(tmp_path, capsys):
    docker = FakeDocker()
    json_file = tmp_path / 'oom-cleanup.json'

    def fake_runner(dk, owned, proxy, image, password, limit, **_kw):
        if limit == 1024 ** 3:
            return {
                'limit': limit, 'passed': True, 'failed_step': None, 'kind': None, 'reason': None,
                'peak': 100, 'working_peak': 50, 'cpu_seconds': 1.0, 'oom_kills': 0, 'partial': [],
                'storage': 10, 'seconds': 1.0, 'steps': [], 'built': {}, 'download_reused': True,
            }, None
        vol = owned.name('vol')
        owned.create('volume', vol, 'volume', 'create', '--label', owned.label_arg, vol)
        docker.fail_rm.add(('volume', vol))
        owned.remove_all()
        docker.fail_rm.discard(('volume', vol))
        return {
            'limit': limit, 'passed': False, 'failed_step': 'build', 'kind': 'memory', 'reason': 'oom',
            'peak': limit, 'working_peak': limit, 'cpu_seconds': 1.0, 'oom_kills': 1, 'partial': [],
            'storage': None, 'seconds': 1.0, 'steps': [], 'built': {}, 'download_reused': True,
        }, None

    code = check.main(['bw:test', '--memory', '1g,512m,256m', '--json', str(json_file)], docker=docker, limit_runner=fake_runner)
    assert code == 1
    assert 'could not be removed' in capsys.readouterr().err
    saved = json.loads(json_file.read_text(encoding='utf-8'))
    assert saved['clean_up_failed'] is True
    assert saved['not_tried'] == [256 * 1024 ** 2]


@pytest.mark.parametrize('scenario', ['pass', 'oom'])
def test_main_unwritable_json_returns_1(tmp_path, capsys, scenario):
    docker = FakeDocker()
    bad_json = tmp_path / 'no-such-dir' / 'report.json'

    def fake_runner(dk, owned, proxy, image, password, limit, **_kw):
        if scenario == 'oom' and limit == 512 * 1024 ** 2:
            return {
                'limit': limit, 'passed': False, 'failed_step': 'build', 'kind': 'memory', 'reason': 'oom',
                'peak': limit, 'working_peak': limit, 'cpu_seconds': 1.0, 'oom_kills': 1, 'partial': [],
                'storage': None, 'seconds': 1.0, 'steps': [], 'built': {}, 'download_reused': True,
            }, None
        return {
            'limit': limit, 'passed': True, 'failed_step': None, 'kind': None, 'reason': None,
            'peak': 100, 'working_peak': 50, 'cpu_seconds': 1.0, 'oom_kills': 0, 'partial': [],
            'storage': 10, 'seconds': 1.0, 'steps': [], 'built': {}, 'download_reused': True,
        }, None

    memory = '1g' if scenario == 'pass' else '1g,512m'
    code = check.main(['bw:test', '--memory', memory, '--json', str(bad_json)], docker=docker, limit_runner=fake_runner)
    assert code == 1
    assert 'Could not write JSON report' in capsys.readouterr().err


def test_main_redacts_password_in_report_and_json(tmp_path, capsys):
    docker = FakeDocker()
    json_file = tmp_path / 'redact.json'
    seen_passwords = []

    def leaky_runner(dk, owned, proxy, image, password, limit, **_kw):
        seen_passwords.append(password)
        return {
            'limit': limit, 'passed': False, 'failed_step': f'step-{password}', 'kind': 'step',
            'reason': f'boom-{password}', 'peak': 100, 'working_peak': 50, 'cpu_seconds': 1.0,
            'oom_kills': 0, 'partial': [], 'storage': None, 'seconds': 1.0, 'steps': [],
            'built': {}, 'download_reused': None,
        }, None

    code = check.main(['bw:test', '--memory', '512m', '--json', str(json_file)], docker=docker, limit_runner=leaky_runner)
    assert code == 1
    out = capsys.readouterr().out
    raw_json = json_file.read_text(encoding='utf-8')
    pw = seen_passwords[0]
    assert pw not in out and '<redacted>' in out
    assert pw not in raw_json and '<redacted>' in raw_json


def test_same_site_path_refuses_http_and_allows_https_and_relative():
    client = check.Client(8080)
    assert client._same_site_path('/manage/get-started?x=1') == '/manage/get-started?x=1'
    assert client._same_site_path('https://brickwork.example/login?next=/') == '/login?next=/'
    with pytest.raises(check.StepFailed) as exc:
        client._same_site_path('http://brickwork.example/login')
    assert exc.value.reason == 'redirect leaves HTTPS: http://brickwork.example/login'
    with pytest.raises(check.StepFailed) as other:
        client._same_site_path('https://other.example/login')
    assert 'redirect left brickwork.example' in other.value.reason


def test_step_find_again_requires_fresh_sign_in(tmp_path, monkeypatch):
    password = 'synthetic-hosted-password'
    data = tmp_path / 'data'
    data.mkdir()
    day = check.utc_today()
    with tarfile.open(fileobj=io.BytesIO(check.made_up_tar(day)), mode='r:') as tar:
        tar.extractall(data, filter='data')
    app = _make_app(data, password, monkeypatch)
    server = make_server('127.0.0.1', 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with check.Proxy(server.server_port) as proxy:
            client = check.Client(proxy.port)
            check.step_sign_in(client, password)
            csrf, _result = check.step_build_catalogue(client, timeout=60, expect_reused=True, poll_interval=0.05)
            receipt_url = check.step_add_set(client, csrf, check.MADE_UP_SET)
            with pytest.raises(check.StepFailed) as exc:
                check.step_find_again(client, check.Client(proxy.port), 'wrong-password', check.MADE_UP_SET, receipt_url)
            assert exc.value.step == 'sign in'
            assert 'wrong_password' in exc.value.reason
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_inspect_state_and_docker_run_oserror(monkeypatch):
    class StateDocker(FakeDocker):
        def __init__(self, reply):
            super().__init__()
            self.reply = reply

        def run(self, *args, input=None, env=None, check=True, timeout=120):
            if callable(self.reply):
                return self.reply(args)
            return self._result(args, *self.reply)

    assert check.inspect_state(StateDocker((1, '', 'Error: No such container: c1')), 'c1')['running'] is False
    assert check.inspect_state(StateDocker((1, '', 'permission denied')), 'c1')['running'] is None
    assert check.inspect_state(StateDocker((0, 'malformed', '')), 'c1')['running'] is None
    assert check.inspect_state(StateDocker((0, 'maybe|0|false', '')), 'c1')['running'] is None

    def fail_popen(*_a, **_kw):
        raise PermissionError('not allowed')

    monkeypatch.setattr(subprocess, 'Popen', fail_popen)
    with pytest.raises(check.DockerError) as exc:
        check.Docker().run('info')
    assert str(exc.value).startswith('docker could not be started:')

    killed = []

    class BadCommProc:
        returncode = None

        def communicate(self, input=None, timeout=None):
            if timeout == 5:
                return b'', b''
            raise OSError('broken pipe')

        def kill(self):
            killed.append(True)

    monkeypatch.setattr(subprocess, 'Popen', lambda *_a, **_kw: BadCommProc())
    with pytest.raises(check.DockerError) as comm_exc:
        check.Docker().run('info')
    assert killed == [True]
    assert 'broken pipe' in str(comm_exc.value)


def test_first_real_limit_and_day_change_on_build_failure(monkeypatch):
    def make_server_handler(job_state, *, fail_post=False):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def _empty(self, status, headers=()):
                self.send_response(status)
                for key, value in headers:
                    self.send_header(key, value)
                self.send_header('Content-Length', '0')
                self.end_headers()

            def _json(self, payload):
                body = json.dumps(payload).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == '/api/v1/health':
                    self._empty(200)
                    return
                if self.path == '/manage/get-started':
                    if 's=1' not in (self.headers.get('Cookie') or ''):
                        self._empty(302, [('Location', '/login')])
                        return
                    body = (
                        b'<form action="/manage/first-run/catalogue" method="post">'
                        b'<input type="hidden" name="csrf_token" value="tok">'
                        b'<button type="submit" name="action" value="first">Go</button></form>'
                    )
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == '/manage/catalogue/job':
                    self._json(job_state)
                    return
                if self.path == '/collection/sets':
                    body = b'added 6080-1' if job_state.get('added') else b'empty'
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == f'/collection/item/set/{check.REAL_SET}':
                    body = check.REAL_SET.encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == '/manage/receipt/1':
                    body = check.REAL_SET.encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self._empty(404)

            def do_POST(self):
                length = int(self.headers.get('Content-Length') or '0')
                if length > 0:
                    self.rfile.read(length)
                if self.path == '/login':
                    self._empty(302, [('Set-Cookie', 's=1; Secure; Path=/'), ('Location', '/manage/get-started')])
                    return
                if self.path == '/manage/first-run/catalogue':
                    if fail_post:
                        self._empty(500)
                    else:
                        self._empty(302, [('Location', '/manage/get-started')])
                    return
                if self.path == '/manage/add/review':
                    self._json({'token': 't', 'items': [{'set_num': check.REAL_SET}], 'unresolved': []})
                    return
                if self.path == '/manage/add/confirm':
                    job_state['added'] = True
                    self._json({'receipts': [{'url': '/manage/receipt/1', 'copies': 1}]})
                    return
                self._empty(404)

        return Handler

    class StandInDocker(FakeDocker):
        def __init__(self, port, manifest_rc=0):
            super().__init__()
            self.port = port
            self.manifest_rc = manifest_rc

        def run(self, *args, input=None, env=None, check=True, timeout=120):
            if args[0] == 'port':
                return self._result(args, 0, f'127.0.0.1:{self.port}\n')
            if args[0] == 'inspect':
                return self._result(args, 0, 'true|0|false\n')
            if args[0] == 'exec' and args[2] == 'cat':
                return self._result(args, 0, '100\noom_kill 0\nanon 50\nusage_usec 1000\n')
            if args[0] == 'exec' and args[2:4] == ('du', '-sk'):
                return self._result(args, 0, '12\t/app/data\n')
            if args[0] == 'exec' and args[2:4] == ('test', '-f'):
                return self._result(args, self.manifest_rc, '')
            return super().run(*args, input=input, env=env, check=check, timeout=timeout)

    monkeypatch.setattr(check, 'SAMPLE_INTERVAL', 0.05)
    monkeypatch.setattr(check, 'HEALTH_INTERVAL', 0.05)
    monkeypatch.setattr(check, 'HEALTH_TIMEOUT', 10.0)
    monkeypatch.setattr(check, 'POLL_INTERVAL', 0.05)

    for downloaded, expect_pass, manifest_rc, flip_day in (
        (True, True, 0, False),
        (False, False, 0, False),
        (None, False, 0, False),
        (True, False, 1, True),
    ):
        state = {'state': 'done', 'result': {'download': {'downloaded': downloaded}, 'build': {'sets': 1}}}
        server = ThreadingHTTPServer(('127.0.0.1', 0), make_server_handler(state))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            if flip_day:
                days = iter(['2027-01-02', '2027-01-03'])
                monkeypatch.setattr(check, 'utc_today', lambda d=days: next(d))
            else:
                monkeypatch.setattr(check, 'utc_today', lambda: '2027-01-02')
            dk = StandInDocker(server.server_port, manifest_rc=manifest_rc)
            owned = check.Owned(dk, run_id='real01')
            with check.Proxy(None) as proxy:
                entry, kept = check.run_limit(
                    dk, owned, proxy, 'bw:test', 'pw', 512 * 1024 ** 2,
                    cpus=1.0, real_download=True, settle=0, timeout=10,
                    index=0, first_volume=None, first_day='2027-01-02',
                )
            if expect_pass:
                assert entry['passed'] is True
                assert entry['download_reused'] is False
                assert kept is not None
            elif flip_day:
                assert entry['passed'] is False
                assert entry['reason'] == (
                    'the UTC day changed from 2027-01-02 while this limit ran; run the check again '
                    '(manifest not found at /app/data/catalogue-src/rebrickable/2027-01-02/manifest.json)'
                )
                assert kept is None
            else:
                assert entry['passed'] is False
                assert entry['reason'] == 'the app did not download the files'
                assert kept is None
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


def test_made_up_day_change_before_post(monkeypatch):
    posts = []
    days = iter(['2027-01-02', '2027-01-03'])

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _empty(self, status, headers=()):
            self.send_response(status)
            for key, value in headers:
                self.send_header(key, value)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def do_GET(self):
            if self.path == '/api/v1/health':
                self._empty(200)
                return
            if self.path == '/manage/get-started':
                if 's=1' not in (self.headers.get('Cookie') or ''):
                    self._empty(302, [('Location', '/login')])
                    return
                body = (
                    b'<form action="/manage/first-run/catalogue" method="post">'
                    b'<input type="hidden" name="csrf_token" value="tok">'
                    b'<button type="submit" name="action" value="first">Go</button></form>'
                )
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self._empty(404)

        def do_POST(self):
            length = int(self.headers.get('Content-Length') or '0')
            if length > 0:
                self.rfile.read(length)
            if self.path == '/login':
                self._empty(302, [('Set-Cookie', 's=1; Secure; Path=/'), ('Location', '/manage/get-started')])
                return
            posts.append(self.path)
            self._empty(500)

    class StandInDocker(FakeDocker):
        def run(self, *args, input=None, env=None, check=True, timeout=120):
            if args[0] == 'port':
                return self._result(args, 0, f'127.0.0.1:{server.server_port}\n')
            if args[0] == 'inspect':
                return self._result(args, 0, 'true|0|false\n')
            if args[0] == 'exec' and args[2] == 'cat':
                return self._result(args, 0, '100\noom_kill 0\nanon 50\nusage_usec 1000\n')
            if args[0] == 'exec' and args[2:4] == ('du', '-sk'):
                return self._result(args, 0, '12\t/app/data\n')
            return super().run(*args, input=input, env=env, check=check, timeout=timeout)

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setattr(check, 'utc_today', lambda: next(days))
        monkeypatch.setattr(check, 'SAMPLE_INTERVAL', 0.05)
        monkeypatch.setattr(check, 'HEALTH_INTERVAL', 0.05)
        monkeypatch.setattr(check, 'HEALTH_TIMEOUT', 10.0)
        dk = StandInDocker()
        owned = check.Owned(dk, run_id='mday01')
        with check.Proxy(None) as proxy:
            entry, _kept = check.run_limit(
                dk, owned, proxy, 'bw:test', 'pw', 512 * 1024 ** 2,
                cpus=1.0, real_download=False, settle=0, timeout=10,
                index=0, first_volume=None, first_day='2027-01-01',
            )
        assert entry['passed'] is False
        assert entry['reason'] == 'the UTC day changed from 2027-01-02 while this limit ran; run the check again'
        assert posts == []
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# ---------- 14. hosted-start workflow ----------

def test_hosted_start_workflow_permissions_and_expressions():
    text = (ROOT / '.github' / 'workflows' / 'hosted-start.yml').read_text(encoding='utf-8')
    workflow = yaml.safe_load(text)
    assert workflow['permissions'] == {'contents': 'read'}
    for job_name, job in workflow['jobs'].items():
        assert 'permissions' not in job, job_name
        for item in job['steps']:
            run = item.get('run')
            if run is not None:
                assert '${{' not in run, (job_name, item.get('name'))


@pytest.mark.parametrize(
    ('script_code', 'expected_code', 'real_download', 'memory'),
    [
        (0, 0, 'false', '1g,512m'),
        (3, 0, 'true', ''),
        (1, 1, '', '512m'),
        (2, 2, 'false', ''),
    ],
)
def test_hosted_start_workflow_check_step(tmp_path, script_code, expected_code, real_download, memory):
    workflow = yaml.safe_load((ROOT / '.github' / 'workflows' / 'hosted-start.yml').read_text(encoding='utf-8'))
    steps = workflow['jobs']['hosted-start']['steps']
    build_step = next(s for s in steps if s.get('name') == 'Build image')
    step = next(s for s in steps if s.get('name') == 'Check hosted start')
    upload_step = next(s for s in steps if s.get('name') == 'Upload report')
    args_log = tmp_path / 'args.json'
    summary = tmp_path / 'summary.md'
    summary.write_text('', encoding='utf-8')
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    helper = tmp_path / 'fake_py.py'
    helper.write_text(
        f'import json, sys\n'
        f'with open({str(args_log)!r}, "w", encoding="utf-8") as f:\n'
        f'    json.dump(sys.argv[1:], f)\n'
        f'print("| Memory limit | Result |")\n'
        f'raise SystemExit({script_code})\n',
        encoding='utf-8',
    )
    py_exe = bin_dir / 'python3'
    py_exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{helper}" "$@"\n', encoding='utf-8')
    py_exe.chmod(0o755)
    env = {
        'PATH': f'{bin_dir}{os.pathsep}{os.environ.get("PATH", "")}',
        'HOME': str(tmp_path),
        'GITHUB_STEP_SUMMARY': str(summary),
        'REAL_DOWNLOAD': real_download,
        'MEMORY': memory,
    }
    res = subprocess.run(['bash', '-c', step['run']], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert res.returncode == expected_code, res.stderr
    assert '| Memory limit | Result |' in summary.read_text(encoding='utf-8')
    if script_code == 3:
        assert '::notice::' in res.stdout
    called = json.loads(args_log.read_text(encoding='utf-8'))
    assert called[0] == 'scripts/hosted_start_check.py'
    assert called[1] == 'brick-work:hosted-start'
    build_tokens = build_step['run'].split()
    assert build_tokens[build_tokens.index('--tag') + 1] == called[1]
    assert '--json' in called
    json_arg = called[called.index('--json') + 1]
    assert json_arg == 'hosted-start.json'
    assert json_arg == upload_step['with']['path']
    assert ('--real-download' in called) is (real_download == 'true')
    if real_download == 'true':
        assert '--settle' in called and called[called.index('--settle') + 1] == '300'
    if memory:
        assert f'--memory={memory}' in called
    else:
        assert not any(a.startswith('--memory') for a in called)
