"""Check how Brick Work starts and runs in a hosted container across memory limits.

Takes a Docker image tag, runs it the way a host would (empty volume, one bound port, a reverse proxy in front, settings only
through the environment), walks the first-start flow over HTTP, restarts it, and verifies that everything survives. Repeats
at each memory limit from largest to smallest and stops at the first failure. The script itself uses `docker exec` only to
read numbers (cgroup files, `du`, and one file test), never to set anything up, because a host gives no shell."""
import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
from html.parser import HTMLParser
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import math
import os
import re
import secrets
import signal
import subprocess
import sys
import tarfile
import threading
import time
from urllib.parse import urlencode, urlsplit

DEFAULT_MEMORY = '2g,1g,768m,512m,384m,256m'
MIN_MEMORY = 6 * 1024 * 1024                                # Docker's own floor
MAX_CPUS = 4.0                                              # shared machine guard
CONTAINER_PORT = 3333
PROXY_HOST = 'brickwork.example'
PROXY_ORIGIN = f'https://{PROXY_HOST}'
LABEL_KEY = 'app.brickwork.hosted-check'
DOCKER_INFO_FIELDS = ('Architecture', 'NCPU', 'MemTotal', 'CgroupVersion')
BLOCKED_HOSTS = (
    'cdn.rebrickable.com', 'rebrickable.com', 'library.ldraw.org', 'www.ldraw.org',
    'img.bricklink.com', 'api.bricklink.com', 'raw.githubusercontent.com', 'github.com',
)
LABEL_TEMPLATES = {
    'container': '{{ if .Config.Labels }}{{ index .Config.Labels "' + LABEL_KEY + '" }}{{ end }}',
    'network': '{{ if .Labels }}{{ index .Labels "' + LABEL_KEY + '" }}{{ end }}',
    'volume': '{{ if .Labels }}{{ index .Labels "' + LABEL_KEY + '" }}{{ end }}',
}
REMOVE_COMMANDS = {
    'container': ('container', 'rm', '-f', '-v'),
    'network': ('network', 'rm'),
    'volume': ('volume', 'rm'),
}
HOP_BY_HOP = frozenset((
    'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization',
    'te', 'trailers', 'transfer-encoding', 'upgrade',
))
MADE_UP_HEADERS = {
    'colors': 'id,name,rgb,is_trans,num_parts,num_sets,y1,y2',
    'elements': 'element_id,part_num,color_id,design_id',
    'inventories': 'id,version,set_num',
    'inventory_minifigs': 'inventory_id,fig_num,quantity',
    'inventory_parts': 'inventory_id,part_num,color_id,quantity,is_spare,img_url',
    'inventory_sets': 'inventory_id,set_num,quantity',
    'minifigs': 'fig_num,name,num_parts,img_url',
    'part_categories': 'id,name',
    'part_relationships': 'rel_type,child_part_num,parent_part_num',
    'parts': 'part_num,name,part_cat_id,part_material',
    'sets': 'set_num,name,year,theme_id,num_parts,img_url',
    'themes': 'id,name,parent_id',
}
MADE_UP_SET = '9101-1'
REAL_SET = '6080-1'
REAL_CUTOFF_HOURS = 2
REQUEST_TIMEOUT = 60
HEALTH_TIMEOUT = 180
HEALTH_INTERVAL = 0.5
POLL_INTERVAL = 2.0
POLL_NONE_TIMEOUT = 30.0
POLL_RETRY_TIMEOUT = 60.0
SAMPLE_INTERVAL = 1.0
RESTART_TIME = 30
INTERRUPT_GRACE = 15
HELPER_TIMEOUT = 1800
REDIRECTS = frozenset((301, 302, 303, 307, 308))
_SIZE_RE = re.compile(r'^(\d+(?:\.\d+)?)([kmg]?)$', re.IGNORECASE)
_UNITS = {'': 1, 'k': 1024, 'm': 1024 ** 2, 'g': 1024 ** 3}
_CGROUP_FILES = (
    '/sys/fs/cgroup/memory.peak',
    '/sys/fs/cgroup/memory.events',
    '/sys/fs/cgroup/memory.stat',
    '/sys/fs/cgroup/cpu.stat',
)
_EXTRACT_CMD = "import sys, tarfile; tarfile.open(fileobj=sys.stdin.buffer, mode='r|').extractall('/app/data', filter='data')"
_COPY_CMD = "import shutil; shutil.copytree('/from/catalogue-src', '/app/data/catalogue-src', symlinks=True)"
_HANDLED_SIGNALS = tuple(
    sig for sig in (signal.SIGINT, signal.SIGTERM, getattr(signal, 'SIGHUP', None))
    if sig is not None
)


class Interrupted(BaseException):
    """Raised on SIGINT, SIGTERM or SIGHUP so clean-up runs in finally."""

    def __init__(self, signum):
        super().__init__(f'interrupted by signal {signum}')
        self.signum = signum


class DockerError(RuntimeError):
    """Raised when docker is missing or a docker command fails."""


class StepFailed(Exception):
    """Raised when a check step does not satisfy its contract."""

    def __init__(self, step, reason):
        super().__init__(f'{step}: {reason}')
        self.step = step
        self.reason = reason


# ---------- pure helpers ----------

def parse_size(text):
    """Parse a binary byte size such as '512m', '1.5g', '65536k' or bare bytes."""
    raw = str(text).strip()
    match = _SIZE_RE.fullmatch(raw)
    if not match:
        raise ValueError(f'bad size {text!r}: use bare bytes or a k/m/g suffix')
    number, unit = match.group(1), match.group(2).lower()
    if unit == '':
        if '.' in number:
            raise ValueError(f'bad size {text!r}: bare bytes must be a whole number')
        value = int(number)
    else:
        try:
            scaled = float(number) * _UNITS[unit]
            if not math.isfinite(scaled):
                raise ValueError(f'bad size {text!r}: too large')
            value = int(round(scaled))
        except OverflowError as exc:
            raise ValueError(f'bad size {text!r}: too large') from exc
    if value <= 0:
        raise ValueError(f'bad size {text!r}: must be greater than zero')
    if value > 2 ** 63 - 1:
        raise ValueError(f'bad size {text!r}: too large')
    return value


def parse_memory_list(text):
    """Parse a comma list of memory limits, remove duplicates and order largest first."""
    parts = [p.strip() for p in text.split(',')]
    if not parts or any(not p for p in parts):
        raise ValueError(f'bad memory list {text!r}')
    values = []
    for part in parts:
        size = parse_size(part)
        if size < MIN_MEMORY:
            raise ValueError(f'memory limit {part!r} is below 6m (Docker minimum)')
        values.append(size)
    return sorted(set(values), reverse=True)


def show_size(value):
    """Format a byte count in binary units like '512 MB', '1 GB', '1.5 GB'."""
    if value is None:
        return 'not measured'
    for divisor, label in ((1024 ** 3, 'GB'), (1024 ** 2, 'MB'), (1024, 'KB')):
        if value >= divisor:
            scaled = value / divisor
            text = f'{scaled:.2f}'.rstrip('0').rstrip('.')
            return f'{text} {label}'
    return f'{value} B'


def redact(text, password):
    """Replace any occurrence of the run password so secrets never reach output or JSON."""
    out = '' if text is None else str(text)
    return out.replace(password, '<redacted>') if password else out


def too_late(now=None):
    """True when less than 2 hours remain in the current UTC day (real mode refuses to start)."""
    current = datetime.now(timezone.utc) if now is None else now.astimezone(timezone.utc)
    next_day = datetime(current.year, current.month, current.day, tzinfo=timezone.utc) + timedelta(days=1)
    return (next_day - current) < timedelta(hours=REAL_CUTOFF_HOURS)


def utc_today(now=None):
    current = datetime.now(timezone.utc) if now is None else now.astimezone(timezone.utc)
    return current.date().isoformat()


def exit_code(results):
    """0 all passed; 3 at least one passed and the next smaller ran out of memory; 1 otherwise."""
    if not results:
        return 1
    if all(r['passed'] for r in results):
        return 0
    first_fail = next(r for r in results if not r['passed'])
    if any(r['passed'] for r in results) and first_fail.get('kind') == 'memory':
        return 3
    return 1


def cause(reason, oom_killed, oom_kills, running, container_exit):
    """Classify a failure as ('memory'|'stopped'|'step', text) without mislabelling signal 9."""
    if oom_killed or (oom_kills is not None and oom_kills > 0):
        detail = f' ({reason})' if reason else ' (the system stopped a process)'
        return 'memory', f'ran out of memory{detail}'
    if running is False and container_exit == 137:
        detail = f' ({reason})' if reason else ''
        return 'stopped', f'the container was stopped with signal 9{detail}'
    return 'step', reason


def parse_cgroup(text):
    """Parse concatenated cgroup v2 files; missing files leave their fields as None."""
    peak = None
    oom_kill = None
    usage_usec = None
    stat_parts = {}
    for line in (text or '').splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith('cat:'):
            continue
        fields = stripped.split()
        if len(fields) == 1 and fields[0].isdigit():
            value = int(fields[0])
            peak = value if peak is None else max(peak, value)
        elif len(fields) == 2 and fields[1].isdigit():
            key, value = fields[0], int(fields[1])
            if key == 'oom_kill':
                oom_kill = value
            elif key == 'usage_usec':
                usage_usec = value
            elif key in ('anon', 'kernel', 'shmem'):
                stat_parts[key] = value
    working = sum(stat_parts.values()) if stat_parts else None
    return {'peak': peak, 'working': working, 'oom_kill': oom_kill, 'usage_usec': usage_usec}


class Usage:
    """Accumulates cgroup v2 memory peaks, CPU seconds and OOM kills across a container restart."""

    def __init__(self):
        self.peak = None
        self.working_peak = None
        self._cpu_done = 0
        self._cpu_cur = None
        self._cpu_starts = []
        self._oom_done = 0
        self._oom_cur = None
        self._oom_starts = []

    def add(self, parsed):
        if parsed.get('peak') is not None:
            self.peak = parsed['peak'] if self.peak is None else max(self.peak, parsed['peak'])
        if parsed.get('working') is not None:
            self.working_peak = parsed['working'] if self.working_peak is None else max(self.working_peak, parsed['working'])
        if parsed.get('usage_usec') is not None:
            self._cpu_cur = parsed['usage_usec'] if self._cpu_cur is None else max(self._cpu_cur, parsed['usage_usec'])
        if parsed.get('oom_kill') is not None:
            self._oom_cur = parsed['oom_kill'] if self._oom_cur is None else max(self._oom_cur, parsed['oom_kill'])

    def new_start(self):
        """Fold the current start's counters before a restart resets them to zero."""
        self._cpu_starts.append(self._cpu_cur is not None)
        if self._cpu_cur is not None:
            self._cpu_done += self._cpu_cur
            self._cpu_cur = None
        self._oom_starts.append(self._oom_cur is not None)
        if self._oom_cur is not None:
            self._oom_done += self._oom_cur
            self._oom_cur = None

    @property
    def _cpu_seen(self):
        return (self._cpu_cur is not None) or any(self._cpu_starts)

    @property
    def _oom_seen(self):
        return (self._oom_cur is not None) or any(self._oom_starts)

    @property
    def cpu_seconds(self):
        if not self._cpu_seen:
            return None
        return (self._cpu_done + (self._cpu_cur or 0)) / 1_000_000

    @property
    def oom_kills(self):
        if not self._oom_seen:
            return None
        return self._oom_done + (self._oom_cur or 0)

    def snapshot(self):
        partial = []
        cpu_all = [*self._cpu_starts, self._cpu_cur is not None]
        oom_all = [*self._oom_starts, self._oom_cur is not None]
        if any(cpu_all) and not all(cpu_all):
            partial.append('cpu_seconds')
        if any(oom_all) and not all(oom_all):
            partial.append('oom_kills')
        return {
            'peak': self.peak,
            'working_peak': self.working_peak,
            'cpu_seconds': self.cpu_seconds,
            'oom_kills': self.oom_kills,
            'partial': partial,
        }


# ---------- made-up catalogue ----------

def _csv_gz(header, rows):
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator='\n')
    writer.writerow(header.split(','))
    writer.writerows(rows)
    return gzip.compress(buf.getvalue().encode('utf-8'), mtime=0)


def made_up_files():
    """Return 12 deterministic gzip CSVs using invented rows and exact Rebrickable headers."""
    rows = {
        'colors': [
            ('9999', '[No Color/Any Color]', '05131D', 'False', '', '', '', ''),
            ('-1', '[Unknown]', '0033B2', 'False', '', '', '', ''),
            ('0', 'Black', '05131D', 'False', '', '', '', ''),
            ('4', 'Red', 'C91A09', 'False', '', '', '', ''),
            ('15', 'White', 'FFFFFF', 'False', '', '', '', ''),
        ],
        'themes': [('1', 'Example Theme', '')],
        'part_categories': [('1', 'Bricks'), ('2', 'Plates')],
        'sets': [
            (MADE_UP_SET, 'Example Castle', '2020', '1', '5', ''),
            ('9102-1', 'Example Cottage', '2021', '1', '2', ''),
        ],
        'parts': [
            ('3001', 'Brick 2 x 4', '1', 'Plastic'),
            ('3023', 'Plate 1 x 2', '2', 'Plastic'),
            ('970c03', 'Hips and Legs', '1', 'Plastic'),
        ],
        'minifigs': [('fig-000001', 'Example Guard', '1', '')],
        'inventories': [('1', '1', MADE_UP_SET), ('2', '1', '9102-1'), ('3', '1', 'fig-000001')],
        'inventory_parts': [
            ('1', '3001', '4', '3', 'False', ''),
            ('1', '3023', '15', '2', 'False', ''),
            ('1', '3023', '15', '1', 'True', ''),
            ('2', '3001', '0', '2', 'False', ''),
            ('3', '970c03', '0', '1', 'False', ''),
        ],
        'inventory_minifigs': [('1', 'fig-000001', '1')],
        'inventory_sets': [('2', MADE_UP_SET, '1')],
        'elements': [('910001', '3001', '4', '3001'), ('910002', '3023', '15', '3023')],
        'part_relationships': [('A', '3023', '3001')],
    }
    return {f'{name}.csv.gz': _csv_gz(header, rows[name]) for name, header in MADE_UP_HEADERS.items()}


def _add_tar_dir(tar, path):
    info = tarfile.TarInfo(path)
    info.type = tarfile.DIRTYPE
    info.mode = 0o755
    info.uid = info.gid = 1000
    info.mtime = 0
    tar.addfile(info)


def _add_tar_file(tar, path, data):
    info = tarfile.TarInfo(path)
    info.size = len(data)
    info.mode = 0o644
    info.uid = info.gid = 1000
    info.mtime = 0
    tar.addfile(info, io.BytesIO(data))


def made_up_tar(day):
    """Build tar bytes placing today's complete made-up download under catalogue-src/rebrickable/<day>/."""
    files = made_up_files()
    entries = [
        {'name': name, 'bytes': len(body), 'sha256': hashlib.sha256(body).hexdigest(), 'last_modified': None}
        for name, body in files.items()
    ]
    manifest = json.dumps(
        {'date': day, 'downloaded_at': f'{day}T00:00:00Z', 'files': entries},
        indent=1,
    ).encode('utf-8')
    base = f'catalogue-src/rebrickable/{day}'
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w') as tar:
        for directory in ('catalogue-src', 'catalogue-src/rebrickable', base):
            _add_tar_dir(tar, directory)
        for name, body in files.items():
            _add_tar_file(tar, f'{base}/{name}', body)
        _add_tar_file(tar, f'{base}/manifest.json', manifest)
    return buf.getvalue()


# ---------- Docker and ownership ----------

class Docker:
    """Subprocess wrapper around docker so tests can replace it with a fake."""

    def __init__(self, program='docker'):
        self.program = [program] if isinstance(program, str) else list(program)

    def _kill(self, proc):
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.communicate(timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass

    def run(self, *args, input=None, env=None, check=True, timeout=120):
        cmd = [*self.program, *args]
        try:
            proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, start_new_session=True,
            )
        except FileNotFoundError as exc:
            raise DockerError('docker command not found') from exc
        except OSError as exc:
            raise DockerError(f'docker could not be started: {exc}') from exc
        try:
            raw_out, raw_err = proc.communicate(input=input, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            self._kill(proc)
            raise DockerError(f'docker {args[0]} timed out after {timeout} s') from exc
        except Interrupted:
            try:
                proc.communicate(timeout=INTERRUPT_GRACE)
            except subprocess.TimeoutExpired:
                self._kill(proc)
            except (OSError, ValueError):
                try:
                    proc.wait(timeout=INTERRUPT_GRACE)
                except subprocess.TimeoutExpired:
                    self._kill(proc)
                except OSError:
                    pass
            raise
        except OSError as exc:
            self._kill(proc)
            raise DockerError(f'docker {args[0]} failed: {exc}') from exc
        stdout = raw_out.decode('utf-8', errors='replace') if isinstance(raw_out, bytes) else (raw_out or '')
        stderr = raw_err.decode('utf-8', errors='replace') if isinstance(raw_err, bytes) else (raw_err or '')
        if check and proc.returncode != 0:
            detail = stderr.strip() or stdout.strip() or f'exit {proc.returncode}'
            raise DockerError(f'docker {" ".join(args[:2])} failed: {detail}')
        return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


def _not_found(text):
    low = (text or '').lower()
    return 'no such' in low or 'not found' in low


class Owned:
    """Tracks every docker object this run creates and removes only objects carrying this run's label."""

    def __init__(self, docker, run_id=None):
        self.docker = docker
        self.run_id = run_id or secrets.token_hex(6)
        self.label_arg = f'{LABEL_KEY}={self.run_id}'
        self.items = []
        self.failed = False
        self._counter = 0

    def name(self, what):
        self._counter += 1
        return f'bw-hosted-check-{self.run_id}-{what}-{self._counter}'

    def create(self, kind, name, *args, input=None, env=None, timeout=120):
        """Record (kind, name) before calling docker so an interruption mid-create still cleans up."""
        self.items.append((kind, name))
        return self.docker.run(*args, input=input, env=env, timeout=timeout)

    def _remove_one(self, kind, name):
        cmd = REMOVE_COMMANDS[kind]
        rm_cmd = f'docker {" ".join(cmd)} {name}'
        try:
            res = self.docker.run(kind, 'inspect', '--format', LABEL_TEMPLATES[kind], name, check=False)
        except DockerError as exc:
            return (kind, name, rm_cmd, str(exc))
        if res.returncode != 0:
            if _not_found(res.stderr + res.stdout):
                return None
            detail = res.stderr.strip() or res.stdout.strip() or f'exit {res.returncode}'
            return (kind, name, rm_cmd, detail)
        label = res.stdout.strip()
        if label != self.run_id:
            print(f'Leaving {kind} {name}: label is {label!r}, not {self.run_id!r}', file=sys.stderr)
            return None
        try:
            rm = self.docker.run(*cmd, name, check=False)
        except DockerError as exc:
            return (kind, name, rm_cmd, str(exc))
        if rm.returncode != 0 and not _not_found(rm.stderr + rm.stdout):
            detail = rm.stderr.strip() or rm.stdout.strip() or f'exit {rm.returncode}'
            return (kind, name, rm_cmd, detail)
        return None

    def remove_all(self, *, keep=()):
        """Remove recorded objects newest first: containers, then networks, then volumes."""
        keep_set = set(keep)
        leftovers = []
        kept = []
        for kind in ('container', 'network', 'volume'):
            for item_kind, name in reversed(self.items):
                if item_kind != kind:
                    continue
                if (item_kind, name) in keep_set:
                    kept.append((item_kind, name))
                    continue
                problem = self._remove_one(item_kind, name)
                if problem is not None:
                    leftovers.append(problem)
                    kept.append((item_kind, name))
        self.items = list(reversed(kept))
        if leftovers:
            self.failed = True
        for kind, name, cmd, detail in leftovers:
            print(f'Could not remove {kind} {name} ({detail}). Run: {cmd}', file=sys.stderr)
        return leftovers


def parse_published_port(text):
    """Parse `docker port NAME 3333/tcp` output and refuse anything not bound to 127.0.0.1."""
    for line in (text or '').splitlines():
        entry = line.strip()
        if not entry:
            continue
        host, sep, port = entry.rpartition(':')
        if not sep or not port.isdigit():
            raise DockerError(f'unexpected published port {entry!r}')
        if host != '127.0.0.1':
            raise DockerError(f'refusing published port bound to {host!r}; expected 127.0.0.1')
        return int(port)
    raise DockerError('container has no published port for 3333/tcp')


def container_run_args(name, label_arg, network, volume, memory, cpus, image, *, real_download):
    """Build `docker run` arguments; the password is passed by name only so it never appears in argv."""
    mem = str(memory)
    args = [
        'run', '-d', '--pull', 'never',
        '--name', name,
        '--label', label_arg,
        '--network', network,
        '--publish', f'127.0.0.1::{CONTAINER_PORT}',
        '--memory', mem,
        '--memory-swap', mem,
        '--cpus', f'{cpus:g}',
        '--volume', f'{volume}:/app/data',
        '--env', 'BW_TRUSTED_PROXIES=1',
        '--env', 'BW_SECURE_COOKIES=1',
        '--env', 'TZ=UTC',
        '--env', 'BW_AUTHENTICATION_PASSWORD',
    ]
    if not real_download:
        args.extend(['--env', 'BW_OMR_FETCH=0'])
        for host in BLOCKED_HOSTS:
            args.extend(['--add-host', f'{host}:127.0.0.1'])
    args.append(image)
    return args


def inspect_state(docker, name):
    """Return {'running': True|False|None, 'exit_code': int|None, 'oom_killed': bool} from docker inspect."""
    unknown = {'running': None, 'exit_code': None, 'oom_killed': False}
    try:
        res = docker.run(
            'inspect', '--format',
            '{{.State.Running}}|{{.State.ExitCode}}|{{.State.OOMKilled}}',
            name, check=False,
        )
    except DockerError:
        return unknown
    if res.returncode != 0:
        if _not_found(res.stderr + res.stdout):
            return {'running': False, 'exit_code': None, 'oom_killed': False}
        return unknown
    parts = res.stdout.strip().split('|')
    if len(parts) != 3:
        return unknown
    low_running = parts[0].lower()
    if low_running == 'true':
        running = True
    elif low_running == 'false':
        running = False
    else:
        running = None
    return {
        'running': running,
        'exit_code': int(parts[1]) if parts[1].lstrip('-').isdigit() else None,
        'oom_killed': parts[2].lower() == 'true',
    }


def filter_docker_info(raw):
    """Extract only Architecture, NCPU, MemTotal and CgroupVersion from docker info JSON."""
    data = json.loads(raw) if isinstance(raw, str) else raw
    return {key: data.get(key) for key in DOCKER_INFO_FIELDS}


# ---------- reverse proxy and HTTP client ----------

class Proxy:
    """Local reverse proxy simulating HTTPS termination at https://brickwork.example."""

    def __init__(self, upstream_port=None):
        self._lock = threading.Lock()
        self._upstream_port = upstream_port
        self._server = ThreadingHTTPServer(('127.0.0.1', 0), self._make_handler())
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def set_upstream(self, port):
        with self._lock:
            self._upstream_port = port

    def _get_upstream(self):
        with self._lock:
            return self._upstream_port

    def close(self):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _make_handler(self):
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, format, *args):
                return

            def do_GET(self):
                self._forward('GET')

            def do_POST(self):
                self._forward('POST')

            def _send_bytes(self, status, headers, body):
                self.send_response(status)
                for key, value in headers:
                    self.send_header(key, value)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _forward(self, method):
                port = proxy._get_upstream()
                length = int(self.headers.get('Content-Length') or '0')
                body = self.rfile.read(length) if length > 0 else None
                if port is None:
                    self._send_bytes(502, [('Content-Type', 'text/plain')], b'no upstream')
                    return
                conn_tokens = {t.strip().lower() for t in self.headers.get('Connection', '').split(',') if t.strip()}
                out_headers = {}
                for key, value in self.headers.items():
                    low = key.lower()
                    if low in HOP_BY_HOP or low in conn_tokens or low.startswith('x-forwarded-') or low == 'host':
                        continue
                    out_headers[key] = value
                out_headers['Host'] = PROXY_HOST
                out_headers['X-Forwarded-For'] = '127.0.0.1'
                out_headers['X-Forwarded-Proto'] = 'https'
                out_headers['X-Forwarded-Host'] = PROXY_HOST
                out_headers['X-Forwarded-Port'] = '443'
                conn = http.client.HTTPConnection('127.0.0.1', port, timeout=REQUEST_TIMEOUT)
                try:
                    conn.request(method, self.path, body=body, headers=out_headers)
                    resp = conn.getresponse()
                    resp_body = resp.read()
                    resp_conn = {t.strip().lower() for t in resp.getheader('Connection', '').split(',') if t.strip()}
                    resp_headers = [
                        (k, v) for k, v in resp.getheaders()
                        if k.lower() not in HOP_BY_HOP and k.lower() not in resp_conn and k.lower() != 'content-length'
                    ]
                    status = resp.status
                except (OSError, http.client.HTTPException):
                    self._send_bytes(502, [('Content-Type', 'text/plain')], b'upstream unavailable')
                    return
                finally:
                    conn.close()
                self._send_bytes(status, resp_headers, resp_body)

        return Handler


@dataclass
class Response:
    status: int
    headers: list
    body: bytes
    path: str = ''

    @property
    def text(self):
        return self.body.decode('utf-8', errors='replace')

    @property
    def location(self):
        return self.header('Location')

    def header(self, name):
        target = name.lower()
        for key, value in self.headers:
            if key.lower() == target:
                return value
        return None

    def json(self):
        return json.loads(self.text)


class Client:
    """Minimal HTTP client behaving as a browser at https://brickwork.example behind Proxy.

    Stores cookies itself because the app marks them Secure while the proxy hop is plain HTTP."""

    def __init__(self, proxy_port, timeout=REQUEST_TIMEOUT):
        self.proxy_port = proxy_port
        self.timeout = timeout
        self.cookies = {}
        self.cookie_secure = {}

    def _store_cookies(self, headers):
        for key, value in headers:
            if key.lower() != 'set-cookie':
                continue
            parts = [p.strip() for p in value.split(';')]
            if '=' not in parts[0]:
                continue
            name, cookie_val = parts[0].split('=', 1)
            name = name.strip()
            attrs = [p.lower() for p in parts[1:]]
            expired = cookie_val == ''
            for attr in attrs:
                if attr.startswith('max-age='):
                    raw = attr.split('=', 1)[1].strip()
                    if raw.lstrip('-').isdigit() and int(raw) <= 0:
                        expired = True
            if expired:
                self.cookies.pop(name, None)
                self.cookie_secure.pop(name, None)
            else:
                self.cookies[name] = cookie_val
                self.cookie_secure[name] = 'secure' in attrs

    def request(self, method, path, *, body=None, headers=None):
        req_headers = dict(headers or {})
        if self.cookies:
            req_headers['Cookie'] = '; '.join(f'{k}={v}' for k, v in self.cookies.items())
        if method == 'POST':
            req_headers.setdefault('Origin', PROXY_ORIGIN)
            req_headers.setdefault('Sec-Fetch-Site', 'same-origin')
        conn = http.client.HTTPConnection('127.0.0.1', self.proxy_port, timeout=self.timeout)
        try:
            conn.request(method, path, body=body, headers=req_headers)
            resp = conn.getresponse()
            data = resp.read()
            resp_headers = list(resp.getheaders())
            status = resp.status
        finally:
            conn.close()
        self._store_cookies(resp_headers)
        return Response(status, resp_headers, data, urlsplit(path).path)

    def _same_site_path(self, location):
        parsed = urlsplit(location)
        if parsed.scheme or parsed.netloc:
            if parsed.scheme.lower() == 'http':
                raise StepFailed('follow redirect', f'redirect leaves HTTPS: {location}')
            if parsed.netloc != PROXY_HOST or parsed.scheme.lower() != 'https':
                raise StepFailed('follow redirect', f'redirect left {PROXY_HOST}: {location}')
        path = parsed.path or '/'
        if parsed.query:
            path = f'{path}?{parsed.query}'
        return path

    def get(self, path, *, follow=True, max_redirects=5):
        current = path
        for _ in range(max_redirects + 1):
            resp = self.request('GET', current)
            if not follow or resp.status not in REDIRECTS or not resp.location:
                return resp
            current = self._same_site_path(resp.location)
        raise StepFailed('follow redirect', f'too many redirects from {path}')

    def post_form(self, path, fields):
        data = urlencode(fields).encode('utf-8')
        return self.request('POST', path, body=data, headers={'Content-Type': 'application/x-www-form-urlencoded'})

    def post_json(self, path, payload):
        data = json.dumps(payload).encode('utf-8')
        return self.request('POST', path, body=data, headers={'Content-Type': 'application/json'})


class _CatalogueFormParser(HTMLParser):
    """Find the form whose action ends with /manage/first-run/catalogue and collect its fields."""

    def __init__(self):
        super().__init__()
        self._in_form = False
        self.fields = None

    def handle_starttag(self, tag, attrs):
        attr = {k.lower(): (v if v is not None else '') for k, v in attrs}
        if tag == 'form':
            action_path = urlsplit(attr.get('action', '')).path
            if self.fields is None and action_path.endswith('/manage/first-run/catalogue'):
                self._in_form = True
                self.fields = {}
        elif self._in_form and tag == 'input':
            itype = attr.get('type', '').lower()
            name = attr.get('name', '')
            if name and itype in ('hidden', 'submit'):
                self.fields[name] = attr.get('value', '')
        elif self._in_form and tag == 'button':
            btype = (attr.get('type', 'submit') or 'submit').lower()
            name = attr.get('name', '')
            if name and btype == 'submit':
                self.fields[name] = attr.get('value', '')

    def handle_endtag(self, tag):
        if tag == 'form' and self._in_form:
            self._in_form = False


def find_catalogue_form(html):
    parser = _CatalogueFormParser()
    parser.feed(html)
    return parser.fields


# ---------- HTTP journey steps ----------

def _page(client, path, step):
    resp = client.get(path)
    if resp.path == '/login':
        raise StepFailed(step, f'GET {path} redirected to /login')
    if resp.status != 200:
        raise StepFailed(step, f'GET {path} returned {resp.status}')
    return resp


def step_health(client, *, timeout=None, check_alive=None, sleep=time.sleep, clock=time.monotonic):
    timeout = HEALTH_TIMEOUT if timeout is None else timeout
    step = 'answer the health check'
    deadline = clock() + timeout
    while True:
        if check_alive is not None and not check_alive():
            raise StepFailed(step, 'the container stopped before answering the health check')
        try:
            resp = client.get('/api/v1/health', follow=False)
            if resp.status == 200:
                return
        except (OSError, http.client.HTTPException):
            pass
        if clock() >= deadline:
            raise StepFailed(step, f'health check did not answer 200 within {timeout:g} s')
        sleep(HEALTH_INTERVAL)


def step_sign_in(client, password):
    step = 'sign in'
    anon = client.get('/manage/get-started', follow=False)
    if anon.status == 200:
        raise StepFailed(step, '/manage/get-started returned 200 without signing in')
    resp = client.post_form('/login', {'password': password})
    if resp.status not in REDIRECTS:
        raise StepFailed(step, f'POST /login returned {resp.status}, expected redirect')
    if 'wrong_password' in (resp.location or ''):
        raise StepFailed(step, 'POST /login redirected with wrong_password')
    if not any(client.cookie_secure.values()):
        raise StepFailed(step, 'session cookie did not carry the Secure attribute')
    _page(client, '/manage/get-started', step)


def step_build_catalogue(
    client,
    *,
    timeout,
    expect_reused,
    check_alive=None,
    before_post=None,
    sleep=time.sleep,
    clock=time.monotonic,
    poll_interval=None,
    none_timeout=None,
    retry_timeout=None,
):
    poll_interval = POLL_INTERVAL if poll_interval is None else poll_interval
    none_timeout = POLL_NONE_TIMEOUT if none_timeout is None else none_timeout
    retry_timeout = POLL_RETRY_TIMEOUT if retry_timeout is None else retry_timeout
    step = 'build the catalogue'
    page = _page(client, '/manage/get-started', step)
    fields = find_catalogue_form(page.text)
    if not fields:
        raise StepFailed(step, 'no /manage/first-run/catalogue form found')
    csrf = fields.get('csrf_token', '')
    if not csrf:
        raise StepFailed(step, 'catalogue form has no csrf_token')
    if fields.get('action') != 'first':
        raise StepFailed(step, f"catalogue form action is {fields.get('action')!r}, expected 'first'")
    if before_post is not None:
        before_post()
    started = client.post_form('/manage/first-run/catalogue', fields)
    if started.status not in REDIRECTS:
        raise StepFailed(step, f'POST /manage/first-run/catalogue returned {started.status}, expected redirect')
    start_time = clock()
    error_since = None
    while True:
        if check_alive is not None and not check_alive():
            raise StepFailed(step, 'the container stopped during catalogue build')
        try:
            poll = client.get('/manage/catalogue/job', follow=False)
            if poll.status == 502:
                raise OSError('upstream returned 502')
            error_since = None
        except (OSError, http.client.HTTPException) as exc:
            if error_since is None:
                error_since = clock()
            if clock() - error_since > retry_timeout:
                raise StepFailed(step, f'polling /manage/catalogue/job failed for over {retry_timeout:g} s ({exc})') from exc
            if clock() - start_time > timeout:
                raise StepFailed(step, f'took longer than {timeout:g} s') from exc
            sleep(poll_interval)
            continue
        if poll.status != 200:
            raise StepFailed(step, f'GET /manage/catalogue/job returned {poll.status}')
        data = poll.json()
        state = data.get('state') if isinstance(data, dict) else 'none'
        if state == 'done':
            result = data.get('result') or {}
            downloaded = (result.get('download') or {}).get('downloaded')
            if expect_reused and downloaded is not False:
                raise StepFailed(step, 'the app downloaded the files again')
            if not expect_reused and downloaded is not True:
                raise StepFailed(step, 'the app did not download the files')
            return csrf, result
        if state in ('failed', 'interrupted'):
            raise StepFailed(step, data.get('error') or f'catalogue job {state}')
        if state == 'none':
            if clock() - start_time > none_timeout:
                raise StepFailed(step, f'catalogue job stayed none for more than {none_timeout:g} s')
        elif state != 'running':
            raise StepFailed(step, f'unexpected catalogue job state {state!r}')
        if clock() - start_time > timeout:
            raise StepFailed(step, f'took longer than {timeout:g} s')
        sleep(poll_interval)


def step_open_set(client, set_number):
    step = 'open a set page'
    resp = _page(client, f'/collection/item/set/{set_number}', step)
    if set_number not in resp.text:
        raise StepFailed(step, f'set number {set_number} not found in set page')


def step_add_set(client, csrf_token, set_number):
    step = 'add the set'
    before = _page(client, '/collection/sets', step)
    if set_number in before.text:
        raise StepFailed(step, f'set number {set_number} already listed in /collection/sets before adding')
    review = client.post_json('/manage/add/review', {
        'csrf_token': csrf_token, 'type': 'set', 'where': 'owned', 'mode': 'paste', 'text': set_number,
    })
    if review.status != 200:
        raise StepFailed(step, f'POST /manage/add/review returned {review.status}')
    proposal = review.json()
    items = proposal.get('items') or []
    unresolved = proposal.get('unresolved') or []
    token = proposal.get('token')
    if not token or len(items) != 1 or unresolved:
        raise StepFailed(step, f'unexpected review response (items={len(items)}, unresolved={len(unresolved)})')
    confirm = client.post_json('/manage/add/confirm', {'csrf_token': csrf_token, 'token': token, 'items': items})
    if confirm.status != 200:
        raise StepFailed(step, f'POST /manage/add/confirm returned {confirm.status}')
    receipts = confirm.json().get('receipts') or []
    if not receipts or not receipts[0].get('url') or not receipts[0].get('copies'):
        raise StepFailed(step, 'confirm response lacked receipt url or copies')
    url = receipts[0]['url']
    _page(client, url, step)
    after = _page(client, '/collection/sets', step)
    if set_number not in after.text:
        raise StepFailed(step, f'set number {set_number} not listed in /collection/sets after adding')
    return url


def step_find_again(client, new_client, password, set_number, receipt_url):
    step = 'find everything again'
    _page(client, '/manage/get-started', step)
    step_sign_in(new_client, password)
    job = client.get('/manage/catalogue/job', follow=False)
    if job.status != 200 or (job.json() or {}).get('state') != 'done':
        raise StepFailed(step, 'catalogue job no longer reports done after restart')
    sets_page = _page(client, '/collection/sets', step)
    if set_number not in sets_page.text:
        raise StepFailed(step, f'set number {set_number} not listed in /collection/sets after restart')
    step_open_set(client, set_number)
    receipt = _page(client, receipt_url, step)
    if set_number not in receipt.text:
        raise StepFailed(step, f'receipt page {receipt_url} did not contain {set_number}')


# ---------- sampler ----------

class Sampler:
    """Samples cgroup v2 memory and CPU counters about once a second in a background thread."""

    def __init__(self, docker, container, interval=None):
        self.docker = docker
        self.container = container
        self.interval = SAMPLE_INTERVAL if interval is None else interval
        self._usage = Usage()
        self._lock = threading.Lock()
        self._sample_lock = threading.Lock()
        self._paused = False
        self._stop = threading.Event()
        self._thread = None

    def _collect(self):
        try:
            res = self.docker.run('exec', self.container, 'cat', *_CGROUP_FILES, check=False, timeout=10)
        except (DockerError, OSError, subprocess.SubprocessError):
            return
        parsed = parse_cgroup(res.stdout)
        with self._lock:
            self._usage.add(parsed)

    def sample(self):
        with self._sample_lock:
            if self._paused:
                return
            self._collect()

    def pause(self):
        """Take a final sample, fold the counters, and sample nothing until resume()."""
        with self._sample_lock:
            if self._paused:
                return
            self._collect()
            with self._lock:
                self._usage.new_start()
            self._paused = True

    def resume(self):
        """Resume sampling after restart and take an immediate sample of the new counters."""
        with self._sample_lock:
            self._paused = False
            self._collect()

    def start(self):
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self):
        self.sample()
        while not self._stop.wait(self.interval):
            self.sample()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
        self.sample()

    def snapshot(self):
        with self._lock:
            return self._usage.snapshot()


# ---------- one-limit runner ----------

def _read_storage(docker, container):
    try:
        res = docker.run('exec', container, 'du', '-sk', '/app/data', check=False, timeout=30)
    except (DockerError, OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    first = (res.stdout or '').split()
    return int(first[0]) * 1024 if first and first[0].isdigit() else None


def _print_tail_logs(docker, container, password):
    try:
        res = docker.run('logs', '--tail', '20', container, check=False, timeout=15)
    except (DockerError, OSError, subprocess.SubprocessError):
        return
    if res.returncode != 0:
        return
    text = redact((res.stdout or '') + (res.stderr or ''), password).strip()
    if text:
        print(f'--- last 20 log lines of {container} ---', file=sys.stderr)
        print(text, file=sys.stderr)


def _run_step(limit, name, steps, fn):
    t0 = time.monotonic()
    try:
        return fn()
    except StepFailed as exc:
        raise StepFailed(name, exc.reason) from exc
    except Exception as exc:
        raise StepFailed(name, str(exc) or type(exc).__name__) from exc
    finally:
        elapsed = time.monotonic() - t0
        steps.append({'name': name, 'seconds': round(elapsed, 2)})
        print(f'{show_size(limit)}: {name} ... {elapsed:.1f} s', flush=True)


def run_limit(
    docker, owned, proxy, image, password, limit, *,
    cpus, real_download, settle, timeout, index, first_volume, first_day,
    sleep=time.sleep, clock=time.monotonic,
):
    """Run all 9 steps for a single memory limit and return its report entry plus any volume kept."""
    set_number = REAL_SET if real_download else MADE_UP_SET
    expect_reused = (not real_download) or (index > 0)
    steps = []
    start_time = clock()
    network = owned.name('net')
    volume = owned.name('vol')
    container = owned.name('app')
    sampler = None
    built = {}
    download_reused = None
    storage = None
    kept_volume = None
    volume_day = first_day
    limit_items = [('container', container), ('network', network), ('volume', volume)]

    def result_entry(passed, *, failed_step=None, kind=None, reason=None, usage):
        return {
            'limit': limit, 'passed': passed, 'failed_step': failed_step,
            'kind': kind, 'reason': reason, **usage, 'storage': storage,
            'seconds': round(clock() - start_time, 2), 'steps': steps,
            'built': built, 'download_reused': download_reused,
        }

    def day_changed_msg():
        return f'the UTC day changed from {volume_day} while this limit ran; run the check again'

    try:
        if real_download and index > 0 and utc_today() != first_day:
            raise StepFailed('start the container', f'UTC day changed from {first_day}; refusing a second real download')

        def start_container():
            nonlocal volume_day
            owned.create('network', network, 'network', 'create', '--label', owned.label_arg, network)
            owned.create('volume', volume, 'volume', 'create', '--label', owned.label_arg, volume)
            if not real_download:
                volume_day = utc_today()
                helper = owned.name('seed')
                limit_items.append(('container', helper))
                owned.create(
                    'container', helper,
                    'run', '--rm', '-i', '--pull', 'never', '--name', helper, '--label', owned.label_arg,
                    '--network', 'none', '--volume', f'{volume}:/app/data', '--entrypoint', 'python',
                    image, '-c', _EXTRACT_CMD,
                    input=made_up_tar(volume_day),
                    timeout=HELPER_TIMEOUT,
                )
            elif index > 0:
                helper = owned.name('copy')
                limit_items.append(('container', helper))
                owned.create(
                    'container', helper,
                    'run', '--rm', '--pull', 'never', '--name', helper, '--label', owned.label_arg,
                    '--network', 'none', '--volume', f'{first_volume}:/from:ro', '--volume', f'{volume}:/app/data',
                    '--entrypoint', 'python', image, '-c', _COPY_CMD,
                    timeout=HELPER_TIMEOUT,
                )
            env = dict(os.environ)
            env['BW_AUTHENTICATION_PASSWORD'] = password
            args = container_run_args(container, owned.label_arg, network, volume, limit, cpus, image, real_download=real_download)
            owned.create('container', container, *args, env=env)
            port_res = docker.run('port', container, f'{CONTAINER_PORT}/tcp')
            proxy.set_upstream(parse_published_port(port_res.stdout))

        _run_step(limit, 'start the container', steps, start_container)
        sampler = Sampler(docker, container)
        sampler.start()
        client = Client(proxy.port)
        alive = lambda: inspect_state(docker, container)['running'] is not False  # noqa: E731

        _run_step(limit, 'answer the health check', steps, lambda: step_health(client, check_alive=alive, sleep=sleep, clock=clock))
        _run_step(limit, 'sign in', steps, lambda: step_sign_in(client, password))

        def check_day():
            if utc_today() != volume_day:
                raise StepFailed('build the catalogue', day_changed_msg())

        def do_build():
            try:
                csrf_token, result = step_build_catalogue(
                    client, timeout=timeout, expect_reused=expect_reused, check_alive=alive,
                    before_post=check_day, sleep=sleep, clock=clock,
                )
                if real_download and index == 0:
                    manifest = f'/app/data/catalogue-src/rebrickable/{volume_day}/manifest.json'
                    if docker.run('exec', container, 'test', '-f', manifest, check=False).returncode != 0:
                        raise StepFailed('build the catalogue', f'manifest not found at {manifest}')
                return csrf_token, result
            except StepFailed as exc:
                msg = day_changed_msg()
                if exc.reason != msg and utc_today() != volume_day:
                    raise StepFailed('build the catalogue', f'{msg} ({exc.reason})') from exc
                raise
            except Exception as exc:
                if utc_today() != volume_day:
                    reason = str(exc) or type(exc).__name__
                    raise StepFailed('build the catalogue', f'{day_changed_msg()} ({reason})') from exc
                raise

        csrf, job_result = _run_step(limit, 'build the catalogue', steps, do_build)
        built = job_result.get('build') or {}
        downloaded = (job_result.get('download') or {}).get('downloaded')
        if downloaded is False:
            download_reused = True
        elif downloaded is True:
            download_reused = False

        def do_settle():
            if settle > 0:
                sleep(settle)
            if client.get('/api/v1/health', follow=False).status != 200:
                raise StepFailed('let the background work run', 'health check stopped returning 200')

        _run_step(limit, 'let the background work run', steps, do_settle)
        _run_step(limit, 'open a set page', steps, lambda: step_open_set(client, set_number))
        receipt_url = _run_step(limit, 'add the set', steps, lambda: step_add_set(client, csrf, set_number))

        def do_restart():
            sampler.pause()
            docker.run('restart', '-t', str(RESTART_TIME), container, timeout=RESTART_TIME + 60)
            sampler.resume()
            port_res = docker.run('port', container, f'{CONTAINER_PORT}/tcp')
            proxy.set_upstream(parse_published_port(port_res.stdout))
            step_health(client, check_alive=alive, sleep=sleep, clock=clock)

        _run_step(limit, 'restart', steps, do_restart)
        _run_step(limit, 'find everything again', steps, lambda: step_find_again(client, Client(proxy.port), password, set_number, receipt_url))
        storage = _read_storage(docker, container)
        sampler.stop()
        usage = sampler.snapshot()
        sampler = None
        state = inspect_state(docker, container)
        if (usage['oom_kills'] is not None and usage['oom_kills'] > 0) or state['oom_killed']:
            kind, text = 'memory', 'a process was stopped although every step passed'
            print(f'FAILED at {show_size(limit)} in step "find everything again": {text}', file=sys.stderr)
            return result_entry(False, failed_step='find everything again', kind=kind, reason=text, usage=usage), kept_volume
        if state['running'] is None:
            text = 'state unknown'
            print(f'FAILED at {show_size(limit)} in step "read the container state": {text}', file=sys.stderr)
            return result_entry(False, failed_step='read the container state', kind='step', reason=text, usage=usage), kept_volume
        if real_download and index == 0:
            kept_volume = volume
        return result_entry(True, usage=usage), kept_volume
    except StepFailed as exc:
        if sampler is not None:
            sampler.stop()
            usage = sampler.snapshot()
            sampler = None
        else:
            usage = Usage().snapshot()
        state = inspect_state(docker, container)
        if state['running'] is not False:
            storage = _read_storage(docker, container)
        kind, text = cause(redact(exc.reason, password), state['oom_killed'], usage['oom_kills'], state['running'], state['exit_code'])
        print(f'FAILED at {show_size(limit)} in step "{exc.step}": {text}', file=sys.stderr)
        _print_tail_logs(docker, container, password)
        return result_entry(False, failed_step=exc.step, kind=kind, reason=text, usage=usage), None
    finally:
        if sampler is not None:
            sampler.stop()
        proxy.set_upstream(None)
        keep = {('volume', kept_volume)} if kept_volume else set()
        owned.remove_all(keep=set(owned.items) - set(limit_items) | keep)


# ---------- report ----------

def format_report(meta, results, not_tried, *, interrupted=False):
    info = meta.get('docker_info') or {}
    mem_total = show_size(info['MemTotal']) if isinstance(info.get('MemTotal'), int) else 'unknown'
    lines = [
        (
            f"Date (UTC): {meta['date']}. Image: {meta['image']} ({meta['image_id']}). "
            f"Machine: {meta['machine'] or 'not given'}. "
            f"Docker host: {info.get('Architecture') or 'unknown'}, {info.get('NCPU') or 'unknown'} CPUs, "
            f"{mem_total}, cgroup v{info.get('CgroupVersion') or 'unknown'}. "
            f"CPU limit: {meta['cpus']:g}. Mode: {meta['mode']}."
        ),
        '',
    ]
    if interrupted:
        lines.append('INTERRUPTED: this run did not finish.')
        lines.append('')
    lines.extend([
        '| Memory limit | Result | Peak memory | Working memory | Processor time | Storage | Duration |',
        '| --- | --- | --- | --- | --- | --- | --- |',
    ])
    for r in results:
        result_text = 'pass' if r['passed'] else f"fail ({r['kind']}: {r['failed_step']})"
        partial = r.get('partial') or ()
        if r['cpu_seconds'] is not None:
            cpu_text = f"{r['cpu_seconds']:.1f} s (partial)" if 'cpu_seconds' in partial else f"{r['cpu_seconds']:.1f} s"
        else:
            cpu_text = 'not measured'
        lines.append(
            f"| {show_size(r['limit'])} | {result_text} | {show_size(r['peak'])} | {show_size(r['working_peak'])} "
            f"| {cpu_text} | {show_size(r['storage'])} | {r['seconds']:.1f} s |"
        )
    passed = [r['limit'] for r in results if r['passed']]
    failed = [r['limit'] for r in results if not r['passed']]
    smallest = show_size(min(passed)) if passed else 'none'
    largest_fail = show_size(max(failed)) if failed else 'none failed'
    lines.append('')
    lines.append(f'Smallest limit that passed: {smallest}. Largest limit that failed: {largest_fail}.')
    if not_tried:
        lines.append(f"Limits not tried: {', '.join(show_size(m) for m in not_tried)}.")
    return '\n'.join(lines)


# ---------- CLI ----------

def _memory_arg(value):
    try:
        return parse_memory_list(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description='Verify Brick Work first start across Docker memory limits.')
    parser.add_argument('image', help='Docker image tag to check.')
    parser.add_argument('--memory', type=_memory_arg, default=DEFAULT_MEMORY, help='Comma list of memory limits (default: 2g..256m).')
    parser.add_argument('--cpus', type=float, default=2.0, help='CPU limit per container (0 < cpus <= 4).')
    parser.add_argument('--real-download', action='store_true', help='Let the app download real Rebrickable files once.')
    parser.add_argument('--settle', type=float, default=20.0, help='Seconds to wait for background work after build.')
    parser.add_argument('--timeout', type=float, default=3600.0, help='Timeout in seconds for the catalogue job.')
    parser.add_argument('--machine', default='', help='General description of the machine for the report.')
    parser.add_argument('--json', dest='json_path', default=None, help='Write the report data as JSON to this file.')
    args = parser.parse_args(argv)
    if not args.image or not args.image.strip() or args.image.startswith('-'):
        parser.error('IMAGE must not be empty or start with -')
    if not (math.isfinite(args.cpus) and 0 < args.cpus <= MAX_CPUS):
        parser.error('--cpus must be > 0 and <= 4')
    if not (math.isfinite(args.settle) and args.settle >= 0):
        parser.error('--settle must be >= 0')
    if not (math.isfinite(args.timeout) and args.timeout > 0):
        parser.error('--timeout must be > 0')
    return args


def _install_signals():
    previous = {}

    def handle(signum, _frame):
        _ignore_signals()
        raise Interrupted(signum)

    for sig in _HANDLED_SIGNALS:
        previous[sig] = signal.getsignal(sig)
        signal.signal(sig, handle)
    return previous


def _ignore_signals():
    for sig in _HANDLED_SIGNALS:
        signal.signal(sig, signal.SIG_IGN)


def _restore_signals(previous):
    for sig, handler in previous.items():
        signal.signal(sig, handler)


def main(argv=None, *, docker=None, limit_runner=None):
    args = parse_args(argv)
    docker = docker or Docker()
    runner = limit_runner or run_limit
    password = secrets.token_urlsafe(24)
    if args.real_download and too_late():
        print('Too late in the UTC day to start a real download (less than 2 hours left).', file=sys.stderr)
        return 1
    try:
        info_res = docker.run('info', '--format', '{{json .}}')
        docker_info = filter_docker_info(info_res.stdout)
        img_res = docker.run('image', 'inspect', '--format', '{{.Id}}', args.image)
        image_id = img_res.stdout.strip()[:19]
    except (DockerError, ValueError) as exc:
        print(redact(str(exc), password), file=sys.stderr)
        return 1

    owned = Owned(docker)
    print(f'Run label: {owned.label_arg}', flush=True)
    if args.real_download:
        print("Real mode: the real files are loaded once from Rebrickable's public download address.", flush=True)
    first_day = utc_today()
    meta = {
        'date': first_day,
        'image': args.image,
        'image_id': image_id,
        'machine': args.machine,
        'docker_info': docker_info,
        'cpus': args.cpus,
        'mode': 'real download' if args.real_download else 'made-up catalogue',
    }
    results = []
    not_tried = []
    first_volume = None
    interrupted_code = None
    previous_signals = _install_signals()
    try:
        with Proxy() as proxy:
            for index, limit in enumerate(args.memory):
                entry, kept = runner(
                    docker, owned, proxy, args.image, password, limit,
                    cpus=args.cpus, real_download=args.real_download, settle=args.settle,
                    timeout=args.timeout, index=index, first_volume=first_volume, first_day=first_day,
                )
                if kept and first_volume is None:
                    first_volume = kept
                results.append(entry)
                if not entry['passed'] or owned.failed:
                    not_tried = list(args.memory[index + 1:])
                    break
    except Interrupted as exc:
        interrupted_code = 128 + exc.signum
        not_tried = list(args.memory[len(results):])
        print(f'Interrupted by signal {exc.signum}; cleaning up.', file=sys.stderr)
    finally:
        _ignore_signals()
        try:
            owned.remove_all()
        finally:
            _restore_signals(previous_signals)

    if owned.failed:
        print('Run failed because something could not be removed.', file=sys.stderr)
    interrupted = interrupted_code is not None
    report = format_report(meta, results, not_tried, interrupted=interrupted)
    print(redact(report, password))
    write_failed = False
    if args.json_path:
        payload = json.dumps({
            'meta': meta,
            'results': results,
            'not_tried': not_tried,
            'interrupted': interrupted,
            'clean_up_failed': owned.failed,
        }, indent=2)
        try:
            with open(args.json_path, 'w', encoding='utf-8') as f:
                f.write(redact(payload, password))
        except OSError as exc:
            print(f'Could not write JSON report {args.json_path}: {exc}', file=sys.stderr)
            write_failed = True
    if interrupted_code is not None:
        return interrupted_code
    if owned.failed:
        return 1
    code = exit_code(results)
    return 1 if write_failed else code


if __name__ == '__main__':
    sys.exit(main())
