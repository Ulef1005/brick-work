"""scripts/vale.py: the pinned Vale download is verified, and a seeded bad page fails the gate (App Docs Standard: User Docs, Vale)."""
import importlib.util
import io
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("vale_script", ROOT / "scripts/vale.py")
vale = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vale)


class Response:
    def __init__(self, data):
        self.data = data

    def read(self):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def archive(content=b'#!/bin/sh\necho vale\n'):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w:gz') as tar:
        info = tarfile.TarInfo('vale')
        info.size = len(content)
        tar.addfile(info, io.BytesIO(content))
    return out.getvalue()


def test_an_archive_with_another_checksum_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv('BW_VALE_CACHE', str(tmp_path))
    monkeypatch.delenv('VALE', raising=False)
    monkeypatch.setattr(vale, 'build_key', lambda: 'linux-x86_64')
    monkeypatch.setattr(vale.urllib.request, 'urlopen', lambda *args, **kwargs: Response(archive()))
    with pytest.raises(SystemExit, match='does not match the pinned SHA-256'):
        vale.binary()
    assert not list(tmp_path.rglob('vale'))


def test_an_archive_with_the_pinned_checksum_is_extracted_and_cached(tmp_path, monkeypatch):
    data = archive()
    monkeypatch.setenv('BW_VALE_CACHE', str(tmp_path))
    monkeypatch.delenv('VALE', raising=False)
    monkeypatch.setattr(vale, 'build_key', lambda: 'linux-x86_64')
    monkeypatch.setitem(vale.BUILDS, 'linux-x86_64', ('Linux_64-bit', vale.hashlib.sha256(data).hexdigest()))
    monkeypatch.setattr(vale.urllib.request, 'urlopen', lambda *args, **kwargs: Response(data))
    path = Path(vale.binary())
    assert path == tmp_path / vale.VERSION / 'vale' and path.stat().st_mode & 0o111
    monkeypatch.setattr(vale.urllib.request, 'urlopen', lambda *args, **kwargs: pytest.fail('cached: no second download'))
    assert vale.binary() == str(path)


def test_an_unpinned_platform_asks_for_VALE(monkeypatch):
    monkeypatch.delenv('VALE', raising=False)
    monkeypatch.setattr(vale, 'build_key', lambda: 'windows-amd64')
    with pytest.raises(SystemExit, match='set VALE'):
        vale.binary()


def test_a_partial_cache_file_is_repaired_on_next_run(tmp_path, monkeypatch):
    data = archive()
    monkeypatch.setenv('BW_VALE_CACHE', str(tmp_path))
    monkeypatch.delenv('VALE', raising=False)
    monkeypatch.setattr(vale, 'build_key', lambda: 'linux-x86_64')
    monkeypatch.setitem(vale.BUILDS, 'linux-x86_64', ('Linux_64-bit', vale.hashlib.sha256(data).hexdigest()))
    monkeypatch.setattr(vale.urllib.request, 'urlopen', lambda *args, **kwargs: Response(data))
    target = tmp_path / vale.VERSION / 'vale'
    target.parent.mkdir(parents=True)
    target.write_bytes(b'partial')
    target.chmod(0o644)
    assert vale.binary() == str(target)
    assert target.stat().st_mode & 0o111 and target.read_bytes() == b'#!/bin/sh\necho vale\n'
    target.write_bytes(b'')
    target.chmod(0o755)
    assert vale.binary() == str(target)
    assert target.read_bytes() == b'#!/bin/sh\necho vale\n'


def test_a_broken_executable_in_cache_fails_check_naming_cache_folder(tmp_path, monkeypatch):
    monkeypatch.setenv('BW_VALE_CACHE', str(tmp_path))
    monkeypatch.delenv('VALE', raising=False)
    monkeypatch.setattr(vale, 'build_key', lambda: 'linux-x86_64')
    target = tmp_path / vale.VERSION / 'vale'
    target.parent.mkdir(parents=True)
    target.write_bytes(b'#!/nonexistent-vale-interpreter\n')
    target.chmod(0o755)
    with pytest.raises(SystemExit) as exc:
        vale.check(gate=True)
    assert str(tmp_path / vale.VERSION) in str(exc.value)


def test_a_broken_executable_in_cache_named_by_VALE_still_hints_remove(tmp_path, monkeypatch):
    monkeypatch.setenv('BW_VALE_CACHE', str(tmp_path))
    target = tmp_path / vale.VERSION / 'vale'
    target.parent.mkdir(parents=True)
    target.write_bytes(b'#!/nonexistent-vale-interpreter\n')
    target.chmod(0o755)
    monkeypatch.setenv('VALE', str(target))
    with pytest.raises(SystemExit) as exc:
        vale.check(gate=True)
    assert 'Remove' in str(exc.value) and str(tmp_path / vale.VERSION) in str(exc.value)


@pytest.mark.parametrize('target_obj,attr', [(vale.tarfile.TarFile, 'extractfile'), (vale.os, 'replace')])
def test_a_failure_during_write_leaves_no_vale_file(tmp_path, monkeypatch, target_obj, attr):
    data = archive()
    monkeypatch.setenv('BW_VALE_CACHE', str(tmp_path))
    monkeypatch.delenv('VALE', raising=False)
    monkeypatch.setattr(vale, 'build_key', lambda: 'linux-x86_64')
    monkeypatch.setitem(vale.BUILDS, 'linux-x86_64', ('Linux_64-bit', vale.hashlib.sha256(data).hexdigest()))
    monkeypatch.setattr(vale.urllib.request, 'urlopen', lambda *args, **kwargs: Response(data))
    monkeypatch.setattr(target_obj, attr, lambda *args, **kwargs: (_ for _ in ()).throw(OSError('write failed')))
    with pytest.raises(OSError, match='write failed'):
        vale.binary()
    assert list((tmp_path / vale.VERSION).iterdir()) == []


@pytest.mark.skipif(shutil.which('vale') is None and not os.environ.get('VALE') and not (Path.home() / '.cache/brickwork/vale').exists(), reason='no Vale binary available offline')
def test_a_seeded_bad_page_fails_the_gate(tmp_path, monkeypatch):
    binary = os.environ.get('VALE') or shutil.which('vale') or vale.binary()
    root = tmp_path / 'repo'
    (root / 'docs/how-to').mkdir(parents=True)
    shutil.copytree(ROOT / '.vale', root / '.vale')
    shutil.copy(ROOT / '.vale.ini', root / '.vale.ini')
    (root / 'docs/how-to/x.md').write_text('# Do it\n\nYou cannot do this and I think it is not great and it goes on and on and on and on and on and on and on '
                                           'and on and on and on and on and on and on and on and on and on and on forever.\n')
    monkeypatch.setattr(vale, 'ROOT', root)
    monkeypatch.setenv('VALE', binary)
    assert vale.check(gate=False) == 0
    assert vale.check(gate=True) == 1


# The docs step of scripts/check.sh: a missing Vale fails it, naming the fix, and never skips silently (#710).
def vale_gate(tmp_path, **extra):
    """Run check.sh's vale_gate function alone, with a throw-away HOME and cache, and any fetch pointed at a dead proxy."""
    function = subprocess.run(['sed', '-n', '/^vale_gate() {/,/^}/p', 'scripts/check.sh'], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    assert function.startswith('vale_gate()')
    env = {k: v for k, v in os.environ.items() if k not in ('CI', 'VALE', 'BW_SKIP_VALE', 'GITHUB_ACTIONS', 'no_proxy', 'NO_PROXY')}
    env.update(BW_VALE_CACHE=str(tmp_path / 'cache'), https_proxy='http://127.0.0.1:9', HTTPS_PROXY='http://127.0.0.1:9')
    env.update(extra)
    return subprocess.run(['bash', '-c', function + '\nvale_gate'], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)


def test_the_docs_step_fails_naming_the_fix_when_vale_cannot_be_fetched(tmp_path):
    result = vale_gate(tmp_path)
    assert result.returncode != 0
    assert 'Run `python3 scripts/vale.py path` once with network to fetch and cache it.' in result.stdout and 'FAILED' in result.stdout
    assert 'set VALE to its path' in result.stdout
    assert 'skipped' not in result.stdout.lower()


def test_the_docs_step_runs_a_cached_vale(tmp_path):
    key = vale.build_key()
    if key not in vale.BUILDS:
        pytest.skip(f'unpinned platform {key}: vale.py has no pinned Vale build here, so the cache is not read')
    binary = tmp_path / 'cache' / vale.VERSION / 'vale'
    binary.parent.mkdir(parents=True)
    binary.write_text('#!/bin/sh\necho "docs/x.md:1:1:Google.Test:something"\n')
    binary.chmod(0o755)
    result = vale_gate(tmp_path)
    assert result.returncode == 1 and 'docs/x.md:1:1' in result.stdout   # Vale ran, and its finding fails the gate
    binary.write_text('#!/bin/sh\n')
    result = vale_gate(tmp_path)
    assert result.returncode == 0 and 'Vale: 0 finding(s)' in result.stdout


def test_the_opt_out_is_loud_and_refused_in_ci(tmp_path):
    result = vale_gate(tmp_path, BW_SKIP_VALE='1')
    assert result.returncode == 0 and 'BW_SKIP_VALE=1' in result.stdout and 'SKIPPED' in result.stdout
    result = vale_gate(tmp_path, BW_SKIP_VALE='1', CI='true')
    assert result.returncode == 1 and 'FAILED: BW_SKIP_VALE=1 is set in CI' in result.stdout


def test_ci_never_sets_the_opt_out():
    workflows = [path for pattern in ('*.yml', '*.yaml') for path in (ROOT / '.github').rglob(pattern)]
    assert workflows or not (ROOT / '.github').exists()
    for workflow in workflows:
        assert 'BW_SKIP_VALE' not in workflow.read_text(), workflow
