"""Checks for the monthly site-builds workflow and its shell steps (#1975)."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.parse import urlsplit

import pytest
import yaml

from brickwork.core.site_builds import LIST_URL

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / '.github' / 'workflows'
WORKFLOW_NAME = 'site-builds.yml'
PIN_RE = re.compile(r'^[^@]+@[0-9a-f]{40}$')
REPO_REF_IF = "github.repository == 'Ulef1005/brick-work' && github.ref == 'refs/heads/main'"
CHECK_PACKAGES = ('beautifulsoup4', 'pillow', 'soupsieve', 'typing_extensions')
EXPR_RE = re.compile(r'\$\{\{\s*([^}]+?)\s*\}\}')
STEP_IF_RE = re.compile(r"^steps\.([A-Za-z0-9_-]+)\.outputs\.changed == 'true'$")
SITE = 'https://www.backoftheboxbuilds.com'
WRITE_METHODS = frozenset(('POST', 'PATCH', 'PUT', 'DELETE'))


def source(name=WORKFLOW_NAME):
    return (WORKFLOWS / name).read_text(encoding='utf-8')


def load_workflow(name=WORKFLOW_NAME):
    return yaml.safe_load(source(name))


def jobs(name=WORKFLOW_NAME):
    return load_workflow(name)['jobs']


def step_index(job_name, step_name):
    for index, step in enumerate(jobs()[job_name]['steps']):
        if step.get('name') == step_name:
            return index
    raise AssertionError((job_name, step_name))


def step(job_name, step_name):
    return jobs()[job_name]['steps'][step_index(job_name, step_name)]


def url_parts():
    parts = urlsplit(LIST_URL)
    empty, owner, repo, branch, filename = parts.path.split('/')
    assert empty == ''
    return f'{owner}/{repo}', branch, filename


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(key)
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _write_exe(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding='utf-8')
    path.chmod(0o755)


def _fake_tool(tmp_path, name, python_body):
    fake_bin = tmp_path / 'bin'
    helper = tmp_path / f'{name}_helper.py'
    helper.write_text(python_body, encoding='utf-8')
    _write_exe(fake_bin / name, f'#!/bin/sh\nexec "{sys.executable}" "{helper}" "$@"\n')
    return fake_bin


def _bash_env(tmp_path, fake_bin, **extra):
    env = {
        'PATH': f'{fake_bin}{os.pathsep}{os.environ.get("PATH", "")}',
        'HOME': str(tmp_path),
    }
    env.update(extra)
    return env


def _need_jq():
    if shutil.which('jq') is not None:
        return
    if os.environ.get('CI'):
        pytest.fail('jq is not installed')
    pytest.skip('jq is not installed')


def test_need_jq_fails_in_ci_and_skips_otherwise(monkeypatch):
    monkeypatch.setattr(shutil, 'which', lambda _name: None)
    monkeypatch.setenv('CI', 'true')
    with pytest.raises(pytest.fail.Exception):
        _need_jq()
    monkeypatch.delenv('CI', raising=False)
    with pytest.raises(pytest.skip.Exception):
        _need_jq()
    monkeypatch.setenv('CI', '')
    with pytest.raises(pytest.skip.Exception):
        _need_jq()
    monkeypatch.setattr(shutil, 'which', lambda _name: '/usr/bin/jq')
    _need_jq()


def test_triggers_are_monthly_schedule_and_manual_without_inputs():
    workflow = load_workflow()
    triggers = workflow[True]  # PyYAML reads the key `on` as True.
    assert set(triggers) == {'schedule', 'workflow_dispatch'}
    assert triggers['workflow_dispatch'] is None
    schedule = triggers['schedule']
    assert len(schedule) == 1
    assert set(schedule[0]) == {'cron'}
    minute, hour, day, month, weekday = schedule[0]['cron'].split()
    assert minute.isdigit() and 0 <= int(minute) <= 59
    assert hour.isdigit() and 0 <= int(hour) <= 23
    assert day.isdigit() and 1 <= int(day) <= 28
    assert month == '*'
    assert weekday == '*'


def test_permissions_concurrency_needs_and_timeouts():
    workflow = load_workflow()
    assert workflow['permissions'] == {'contents': 'read'}
    assert workflow['concurrency'] == {'group': 'site-builds', 'cancel-in-progress': False}
    all_jobs = workflow['jobs']
    assert set(all_jobs) == {'read', 'publish'}
    with_permissions = {name: job['permissions'] for name, job in all_jobs.items() if 'permissions' in job}
    assert with_permissions == {'publish': {'contents': 'write'}}
    assert 'needs' not in all_jobs['read']
    assert all_jobs['publish']['needs'] == 'read'
    assert all_jobs['read']['timeout-minutes'] == 300
    assert all_jobs['publish']['timeout-minutes'] == 10


def test_both_jobs_guard_repo_branch_and_changed_output():
    all_jobs = jobs()
    assert all_jobs['read']['runs-on'] == 'ubuntu-latest'
    assert all_jobs['publish']['runs-on'] == 'ubuntu-latest'
    assert all_jobs['read']['if'] == REPO_REF_IF
    assert REPO_REF_IF in all_jobs['publish']['if']
    assert "needs.read.outputs.changed == 'true'" in all_jobs['publish']['if']
    assert all_jobs['read']['outputs']['changed'] == '${{ steps.check.outputs.changed }}'
    assert step('read', 'Upload the list')['if'] == "steps.check.outputs.changed == 'true'"
    assert step('publish', 'Publish')['if'] == "steps.check.outputs.changed == 'true'"


def test_actions_are_pinned_and_match_other_workflows():
    other_pins = {}
    for path in sorted(WORKFLOWS.iterdir()):
        if path.suffix not in ('.yml', '.yaml') or path.name == WORKFLOW_NAME:
            continue
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        for job in data.get('jobs', {}).values():
            for item in job.get('steps', []):
                uses = item.get('uses', '')
                if '@' in uses and not uses.startswith(('./', 'docker://')):
                    action, pin = uses.split('@', 1)
                    other_pins.setdefault(action, []).append((path.name, pin))

    found = []
    for job in jobs().values():
        for item in job['steps']:
            if 'uses' in item:
                uses = item['uses']
                found.append(uses)
                assert PIN_RE.fullmatch(uses), uses
                action, pin = uses.split('@', 1)
                for other_name, other_pin in other_pins.get(action, ()):
                    assert pin == other_pin, (action, pin, other_name, other_pin)
    assert found


def test_both_jobs_check_out_without_credentials():
    for name, job in jobs().items():
        checkouts = [item for item in job['steps'] if item.get('uses', '').startswith('actions/checkout@')]
        assert len(checkouts) == 1, name
        assert checkouts[0]['with'] == {'persist-credentials': False}, name


def test_secret_and_token_are_scoped_to_their_steps():
    secret_steps = []
    secret_values = []
    token_steps = []
    for job_name, job in jobs().items():
        assert not any('secrets.' in text or 'SITE_BUILDS_EXCLUDE' in text for text in _strings(job.get('env', {})))
        assert not any('github.token' in text or 'GH_TOKEN' in text for text in _strings(job.get('env', {})))
        for item in job['steps']:
            text = '\n'.join(_strings(item))
            if 'secrets.' in text or 'SITE_BUILDS_EXCLUDE' in text:
                secret_steps.append((job_name, item.get('name')))
                secret_values.append(item['env']['SITE_BUILDS_EXCLUDE'])
            if 'github.token' in text or 'GH_TOKEN' in text:
                token_steps.append((job_name, item.get('name')))
    assert secret_steps == [('read', 'Read the site'), ('read', 'Check the list'), ('publish', 'Check the list')]
    assert secret_values == ['${{ secrets.SITE_BUILDS_EXCLUDE }}'] * 3
    assert token_steps == [
        ('read', 'Get the published list'),
        ('publish', 'Get the published list'),
        ('publish', 'Publish'),
    ]


def test_no_expression_in_run_and_multi_line_runs_use_strict_bash():
    for job_name, job in jobs().items():
        for item in job['steps']:
            run = item.get('run')
            if run is None:
                continue
            assert '${{' not in run, (job_name, item.get('name'))
            lines = [line for line in run.splitlines() if line.strip()]
            if len(lines) > 1:
                assert item.get('shell') == 'bash', (job_name, item.get('name'))
                assert lines[0].strip() == 'set -euo pipefail', (job_name, item.get('name'))


def test_check_runs_before_upload_and_before_publish():
    assert step_index('read', 'Check the list') < step_index('read', 'Upload the list')
    assert step_index('publish', 'Check the list') < step_index('publish', 'Publish')
    read_check = step('read', 'Check the list')['run'].replace('list/site-builds.json', 'LIST_FILE')
    publish_check = step('publish', 'Check the list')['run'].replace('list/new/site-builds.json', 'LIST_FILE')
    assert read_check == publish_check


def test_publish_replaces_branch_with_parentless_single_file_commit_and_matches_list_url():
    repo, branch, filename = url_parts()
    assert f"github.repository == '{repo}'" in jobs()['read']['if']
    assert f"github.repository == '{repo}'" in jobs()['publish']['if']

    text = source()
    assert 'git push' not in text
    assert 'gh release' not in text

    publish_run = step('publish', 'Publish')['run']
    assert 'parents: []' in publish_run
    assert f'path: "{filename}"' in publish_run
    assert publish_run.count('path:') == 1
    refs = re.findall(r'refs/[^\s"\']+', publish_run)
    assert refs and set(refs) == {f'refs/heads/{branch}'}

    for job_name in ('read', 'publish'):
        get_run = step(job_name, 'Get the published list')['run']
        assert f'matching-refs/heads/{branch}' in get_run
        assert f'refs/heads/{branch}' in get_run
        assert f'contents/{filename}?ref={branch}' in get_run

    assert f'list/{filename}' in step('read', 'Read the site')['run']
    assert step('read', 'Upload the list')['with']['path'] == f'list/{filename}'
    assert f'list/new/{filename}' in step('publish', 'Check the list')['run']
    assert f'list/new/{filename}' in publish_run


def test_get_published_list_without_branch_leaves_no_previous_file(tmp_path):
    log = tmp_path / 'gh.log'
    fake_bin = _fake_tool(tmp_path, 'gh', f"""
import json, sys
with open({str(log)!r}, 'a', encoding='utf-8') as f:
    f.write(json.dumps(sys.argv[1:]) + '\\n')
if 'matching-refs/' in ' '.join(sys.argv[1:]):
    print('0')
    raise SystemExit(0)
raise SystemExit('unexpected call')
""")
    result = subprocess.run(
        ['bash', '-c', step('read', 'Get the published list')['run']],
        cwd=tmp_path,
        env=_bash_env(tmp_path, fake_bin, GH_TOKEN='tok', REPO='Ulef1005/brick-work'),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / 'list' / 'previous.json').exists()
    calls = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()]
    assert len(calls) == 1
    assert 'matching-refs/heads/site-builds' in calls[0][1]


def test_get_published_list_downloads_when_branch_exists(tmp_path):
    log = tmp_path / 'gh.log'
    payload = '{"format":1,"builds":[]}\n'
    fake_bin = _fake_tool(tmp_path, 'gh', f"""
import json, sys
with open({str(log)!r}, 'a', encoding='utf-8') as f:
    f.write(json.dumps(sys.argv[1:]) + '\\n')
joined = ' '.join(sys.argv[1:])
if 'matching-refs/' in joined:
    print('1')
elif 'contents/site-builds.json?ref=site-builds' in joined:
    sys.stdout.write({payload!r})
else:
    raise SystemExit('unexpected call')
""")
    result = subprocess.run(
        ['bash', '-c', step('read', 'Get the published list')['run']],
        cwd=tmp_path,
        env=_bash_env(tmp_path, fake_bin, GH_TOKEN='tok', REPO='Ulef1005/brick-work'),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / 'list' / 'previous.json').read_text(encoding='utf-8') == payload
    calls = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()]
    assert len(calls) == 2


@pytest.mark.parametrize('mode', ['refs_fail', 'contents_fail', 'bad_count'])
def test_get_published_list_fails_when_gh_fails(tmp_path, mode):
    fake_bin = _fake_tool(tmp_path, 'gh', f"""
import sys
joined = ' '.join(sys.argv[1:])
mode = {mode!r}
if 'matching-refs/' in joined:
    if mode == 'refs_fail':
        print('boom', file=sys.stderr)
        raise SystemExit(1)
    print('2' if mode == 'bad_count' else '1')
elif 'contents/' in joined:
    print('boom', file=sys.stderr)
    raise SystemExit(1)
""")
    result = subprocess.run(
        ['bash', '-c', step('read', 'Get the published list')['run']],
        cwd=tmp_path,
        env=_bash_env(tmp_path, fake_bin, GH_TOKEN='tok', REPO='Ulef1005/brick-work'),
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0


@pytest.mark.parametrize(
    ('output', 'code', 'expected_output', 'with_previous'),
    [
        ('checked 1\nchanged\n', 0, 'changed=true\n', False),
        ('checked 1\nunchanged\n', 0, 'changed=false\n', True),
        ('changed\n', 1, '', True),
        ('maybe\n', 0, '', False),
    ],
)
def test_check_step_handles_output_and_exit_status(tmp_path, output, code, expected_output, with_previous):
    args_log = tmp_path / 'args.json'
    (tmp_path / 'list').mkdir()
    (tmp_path / 'list' / 'site-builds.json').write_text('{}', encoding='utf-8')
    if with_previous:
        (tmp_path / 'list' / 'previous.json').write_text('{}', encoding='utf-8')
    gh_out = tmp_path / 'github_output'
    gh_out.write_text('', encoding='utf-8')

    helper = tmp_path / 'fake_python.py'
    helper.write_text(f"""
import json, sys
with open({str(args_log)!r}, 'w', encoding='utf-8') as f:
    json.dump(sys.argv[1:], f)
sys.stdout.write({output!r})
raise SystemExit({code})
""", encoding='utf-8')
    _write_exe(tmp_path / '.venv' / 'bin' / 'python', f'#!/bin/sh\nexec "{sys.executable}" "{helper}" "$@"\n')

    result = subprocess.run(
        ['bash', '-c', step('read', 'Check the list')['run']],
        cwd=tmp_path,
        env=_bash_env(tmp_path, tmp_path / 'bin', GITHUB_OUTPUT=str(gh_out)),
        capture_output=True,
        text=True,
    )
    expected_args = ['scripts/site_builds.py', 'check', 'list/site-builds.json']
    if with_previous:
        expected_args += ['--previous', 'list/previous.json']
    assert json.loads(args_log.read_text(encoding='utf-8')) == expected_args
    if code == 0 and expected_output:
        assert result.returncode == 0, result.stderr
        assert output.strip() in result.stdout
        assert gh_out.read_text(encoding='utf-8') == expected_output
    else:
        assert result.returncode != 0
        assert gh_out.read_text(encoding='utf-8') == ''


def test_dropped_output_wiring():
    assert step('read', 'Read the site')['id'] == 'read'
    assert jobs()['read']['outputs']['dropped'] == '${{ steps.read.outputs.dropped }}'
    assert step('read', 'Check the list')['env']['DROPPED'] == '${{ steps.read.outputs.dropped }}'
    assert step('publish', 'Check the list')['env']['DROPPED'] == '${{ needs.read.outputs.dropped }}'


@pytest.mark.parametrize(
    ('content', 'expected_output', 'expected_ok'),
    [
        pytest.param('7\n', 'dropped=7\n', True, id='seven'),
        pytest.param('x', '', False, id='not-a-number'),
        pytest.param(None, '', True, id='no-file'),
    ],
)
def test_read_step_writes_dropped_output(tmp_path, content, expected_output, expected_ok):
    args_log = tmp_path / 'args.json'
    gh_out = tmp_path / 'github_output'
    gh_out.write_text('', encoding='utf-8')
    fake_bin = _fake_tool(tmp_path, 'python', f"""
from pathlib import Path
import json, sys
with open({str(args_log)!r}, 'w', encoding='utf-8') as f:
    json.dump(sys.argv[1:], f)
content = {content!r}
if content is not None:
    target = Path('list/dropped.txt')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding='utf-8')
""")
    result = subprocess.run(
        ['bash', '-c', step('read', 'Read the site')['run']],
        cwd=tmp_path,
        env=_bash_env(tmp_path, fake_bin, GITHUB_OUTPUT=str(gh_out)),
        capture_output=True,
        text=True,
    )
    args = json.loads(args_log.read_text(encoding='utf-8'))
    assert '--dropped' in args
    assert args[args.index('--dropped') + 1] == 'list/dropped.txt'
    if expected_ok:
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode != 0
    assert gh_out.read_text(encoding='utf-8') == expected_output


@pytest.mark.parametrize(
    ('dropped_env', 'with_previous'),
    [
        pytest.param('7', False, id='seven'),
        pytest.param('7', True, id='seven-with-previous'),
        pytest.param('', False, id='empty'),
        pytest.param(None, False, id='unset'),
    ],
)
def test_check_step_passes_dropped_only_when_set(tmp_path, dropped_env, with_previous):
    args_log = tmp_path / 'args.json'
    (tmp_path / 'list').mkdir()
    (tmp_path / 'list' / 'site-builds.json').write_text('{}', encoding='utf-8')
    if with_previous:
        (tmp_path / 'list' / 'previous.json').write_text('{}', encoding='utf-8')
    gh_out = tmp_path / 'github_output'
    gh_out.write_text('', encoding='utf-8')

    helper = tmp_path / 'fake_python.py'
    helper.write_text(f"""
import json, sys
with open({str(args_log)!r}, 'w', encoding='utf-8') as f:
    json.dump(sys.argv[1:], f)
sys.stdout.write('changed\\n')
""", encoding='utf-8')
    _write_exe(tmp_path / '.venv' / 'bin' / 'python', f'#!/bin/sh\nexec "{sys.executable}" "{helper}" "$@"\n')

    extra = {'GITHUB_OUTPUT': str(gh_out)}
    if dropped_env is not None:
        extra['DROPPED'] = dropped_env
    result = subprocess.run(
        ['bash', '-c', step('read', 'Check the list')['run']],
        cwd=tmp_path,
        env=_bash_env(tmp_path, tmp_path / 'bin', **extra),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    expected_args = ['scripts/site_builds.py', 'check', 'list/site-builds.json']
    if with_previous:
        expected_args += ['--previous', 'list/previous.json']
    if dropped_env:
        expected_args += ['--dropped', dropped_env]
    assert json.loads(args_log.read_text(encoding='utf-8')) == expected_args


@pytest.mark.parametrize('branch_exists', [False, True])
def test_publish_step_calls_api_in_order(tmp_path, branch_exists):
    _need_jq()
    log = tmp_path / 'gh.log'
    content = '{"format":1,"published":"2026-12-28T00:00:00Z","builds":[]}\n'
    (tmp_path / 'list' / 'new').mkdir(parents=True)
    (tmp_path / 'list' / 'new' / 'site-builds.json').write_text(content, encoding='utf-8')
    count = '1' if branch_exists else '0'
    fake_bin = _fake_tool(tmp_path, 'gh', f"""
import json, sys
args = sys.argv[1:]
stdin = sys.stdin.read() if '--input' in args else ''
with open({str(log)!r}, 'a', encoding='utf-8') as f:
    f.write(json.dumps({{'args': args, 'stdin': stdin}}) + '\\n')
joined = ' '.join(args)
if 'matching-refs/' in joined:
    print({count!r})
elif 'git/blobs' in joined:
    print('blob-sha')
elif 'git/trees' in joined:
    print('tree-sha')
elif 'git/commits' in joined:
    print('commit-sha')
elif 'git/refs' in joined:
    print('{{"ref":"refs/heads/site-builds"}}')
else:
    raise SystemExit('unexpected call')
""")
    result = subprocess.run(
        ['bash', '-c', step('publish', 'Publish')['run']],
        cwd=tmp_path,
        env=_bash_env(tmp_path, fake_bin, GH_TOKEN='tok', REPO='Ulef1005/brick-work'),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == ''

    calls = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()]
    assert len(calls) == 5
    assert 'repos/Ulef1005/brick-work/git/matching-refs/heads/site-builds' in calls[0]['args']
    assert 'repos/Ulef1005/brick-work/git/blobs' in calls[1]['args']
    assert json.loads(calls[1]['stdin']) == {'content': content, 'encoding': 'utf-8'}
    assert 'repos/Ulef1005/brick-work/git/trees' in calls[2]['args']
    assert json.loads(calls[2]['stdin']) == {
        'tree': [{'path': 'site-builds.json', 'mode': '100644', 'type': 'blob', 'sha': 'blob-sha'}]
    }
    assert 'repos/Ulef1005/brick-work/git/commits' in calls[3]['args']
    assert json.loads(calls[3]['stdin']) == {
        'message': 'The list of builds',
        'tree': 'tree-sha',
        'parents': [],
    }
    if branch_exists:
        assert calls[4]['args'] == [
            'api', '-X', 'PATCH', 'repos/Ulef1005/brick-work/git/refs/heads/site-builds',
            '-f', 'sha=commit-sha', '-F', 'force=true',
        ]
    else:
        assert calls[4]['args'] == [
            'api', 'repos/Ulef1005/brick-work/git/refs',
            '-f', 'ref=refs/heads/site-builds', '-f', 'sha=commit-sha',
        ]


def _entry(n, builder='Testa'):
    return {
        'page': f'{SITE}/b{n}/',
        'lastmod': '2026-05-01',
        'sets': ['9001-1'],
        'name': f'Build {n}',
        'builder': builder,
        'io_url': None,
        'pdf': False,
    }


def _list_payload(builds, *, published='2026-12-28T12:00:00Z'):
    return json.dumps({'format': 1, 'published': published, 'builds': builds})


def _make_install_fakes(tmp_path):
    pip_log = tmp_path / 'pip.json'
    pip_body = (
        'import json, sys\n'
        'args = sys.argv[1:]\n'
        "req_text = ''\n"
        "if '-r' in args:\n"
        "    with open(args[args.index('-r') + 1], encoding='utf-8') as f:\n"
        '        req_text = f.read()\n'
        f'with open({str(pip_log)!r}, "w", encoding="utf-8") as f:\n'
        "    json.dump({'args': args, 'requirements': req_text}, f)\n"
    )
    pip_helper = tmp_path / 'pip_helper.py'
    pip_helper.write_text(pip_body, encoding='utf-8')
    pip_script = f'#!/bin/sh\nexec "{sys.executable}" "{pip_helper}" "$@"\n'
    python_body = (
        'from pathlib import Path\n'
        'import sys\n'
        "if sys.argv[1:3] != ['-m', 'venv']:\n"
        "    raise SystemExit(f'unexpected python args: {sys.argv[1:]}')\n"
        "pip_path = Path(sys.argv[3]) / 'bin' / 'pip'\n"
        'pip_path.parent.mkdir(parents=True, exist_ok=True)\n'
        f'pip_path.write_text({pip_script!r}, encoding="utf-8")\n'
        'pip_path.chmod(0o755)\n'
    )
    fake_bin = _fake_tool(tmp_path, 'python', python_body)
    return fake_bin, pip_log


def test_both_jobs_install_only_what_the_check_loads():
    read_install = step('read', 'Install')['run']
    publish_install = step('publish', 'Install')['run']
    assert read_install == publish_install
    assert 'requirements-dev' not in source()
    for job_name in ('read', 'publish'):
        setups = [item for item in jobs()[job_name]['steps'] if item.get('uses', '').startswith('actions/setup-python@')]
        assert len(setups) == 1, job_name
        assert setups[0]['with']['cache-dependency-path'] == 'requirements.txt', job_name
    assert '--no-deps' in read_install
    assert '--only-binary :all:' in read_install
    loop = re.search(r'\bfor\s+\w+\s+in\s+([^;]+);\s*do\b', read_install)
    assert loop is not None
    assert tuple(loop.group(1).split()) == CHECK_PACKAGES
    req_lines = (ROOT / 'requirements.txt').read_text(encoding='utf-8').splitlines()
    for pkg in CHECK_PACKAGES:
        matches = [line for line in req_lines if line.startswith(f'{pkg}==')]
        assert len(matches) == 1, (pkg, matches)


def test_install_step_takes_the_four_pinned_lines(tmp_path):
    fake_bin, pip_log = _make_install_fakes(tmp_path)
    (tmp_path / 'requirements.txt').write_text(
        '\n'.join([
            '# comment',
            'beautifulsoup4==1.0.0',
            'beautifulsoup4-extra==9.0.0',
            'Flask==3.1.3',
            'pillow==2.0.0',
            'pillow-extra==1.0',
            'types-pillow==1.0',
            'soupsieve==3.0.0',
            'typing_extensions==4.0.0',
            'typing_extensions>=0.1',
            '',
        ]),
        encoding='utf-8',
    )
    result = subprocess.run(
        ['bash', '-c', step('read', 'Install')['run']],
        cwd=tmp_path,
        env=_bash_env(tmp_path, fake_bin),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    recorded = json.loads(pip_log.read_text(encoding='utf-8'))
    assert recorded['args'] == ['install', '--no-deps', '--only-binary', ':all:', '-r', '.venv/check-requirements.txt']
    assert recorded['requirements'].splitlines() == [
        'beautifulsoup4==1.0.0',
        'pillow==2.0.0',
        'soupsieve==3.0.0',
        'typing_extensions==4.0.0',
    ]


@pytest.mark.parametrize(
    ('lines', 'bad_package'),
    [
        pytest.param(['beautifulsoup4==1.0.0', 'pillow==2.0.0', 'typing_extensions==4.0.0'], 'soupsieve', id='missing'),
        pytest.param(
            ['beautifulsoup4==1.0.0', 'pillow==2.0.0', 'pillow==2.1.0', 'soupsieve==3.0.0', 'typing_extensions==4.0.0'],
            'pillow',
            id='twice',
        ),
        pytest.param(['beautifulsoup4==1.0.0', 'pillow>=1', 'soupsieve==3.0.0', 'typing_extensions==4.0.0'], 'pillow', id='unpinned'),
    ],
)
def test_install_step_stops_without_a_single_pinned_line(tmp_path, lines, bad_package):
    fake_bin, pip_log = _make_install_fakes(tmp_path)
    (tmp_path / 'requirements.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    result = subprocess.run(
        ['bash', '-c', step('read', 'Install')['run']],
        cwd=tmp_path,
        env=_bash_env(tmp_path, fake_bin),
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert not pip_log.exists()
    assert bad_package in result.stderr


@pytest.mark.parametrize('drop_bs4', [False, True])
def test_check_needs_no_other_package(tmp_path, drop_bs4):
    list_file = tmp_path / 'list.json'
    list_file.write_text(_list_payload([_entry(1)]), encoding='utf-8')
    allowed = {'brickwork', 'PIL', 'soupsieve', 'typing_extensions'}
    if not drop_bs4:
        allowed.add('bs4')
    runner = tmp_path / 'run_check.py'
    runner.write_text(
        'import importlib.util, sys\n'
        f'ALLOWED = {frozenset(allowed)!r}\n'
        'class OnlyAllowed:\n'
        '    def find_spec(self, fullname, path, target=None):\n'
        "        top = fullname.split('.', 1)[0]\n"
        "        if top in sys.stdlib_module_names or top.startswith('_sysconfigdata') or top in ALLOWED:\n"
        '            return None\n'
        "        raise ImportError(f'blocked import: {fullname}')\n"
        'sys.meta_path.insert(0, OnlyAllowed())\n'
        f'spec = importlib.util.spec_from_file_location("site_builds_script", {str(ROOT / "scripts" / "site_builds.py")!r})\n'
        'mod = importlib.util.module_from_spec(spec)\n'
        'spec.loader.exec_module(mod)\n'
        f'raise SystemExit(mod.main(["check", {str(list_file)!r}]))\n',
        encoding='utf-8',
    )
    result = subprocess.run([sys.executable, str(runner)], cwd=ROOT, capture_output=True, text=True)
    if drop_bs4:
        assert result.returncode != 0
        assert 'blocked import: bs4' in result.stderr
    else:
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip().splitlines()[-1] == 'changed'


def _resolve_env(step_env, context):
    resolved = {}
    for key, raw in (step_env or {}).items():
        text = str(raw)

        def replace(match):
            expr = match.group(1)
            if expr not in context:
                raise AssertionError(f'unknown workflow expression: {expr}')
            return context[expr]

        resolved[key] = EXPR_RE.sub(replace, text)
    return resolved


def _step_runs(item, step_outputs):
    condition = item.get('if')
    if condition is None:
        return True
    match = STEP_IF_RE.fullmatch(condition)
    if match is None:
        raise AssertionError(f'unsupported step condition: {condition}')
    return step_outputs.get(match.group(1), {}).get('changed') == 'true'


def _parse_github_output(path):
    values = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        if '=' in line:
            key, value = line.split('=', 1)
            values[key] = value
    return values


def _prepare_job_dir(job_dir):
    job_dir.mkdir(parents=True, exist_ok=True)
    scripts_link = job_dir / 'scripts'
    if not scripts_link.exists():
        scripts_link.symlink_to(ROOT / 'scripts')
    _write_exe(job_dir / '.venv' / 'bin' / 'python', f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')


def _fake_gh_body(log_path, published_path):
    return (
        'import json, sys\n'
        'args = sys.argv[1:]\n'
        'method = None\n'
        'has_body = False\n'
        'i = 0\n'
        'while i < len(args):\n'
        '    arg = args[i]\n'
        "    if arg in ('-X', '--method') and i + 1 < len(args):\n"
        '        method = args[i + 1].upper()\n'
        '        i += 2\n'
        '        continue\n'
        "    if arg.startswith('--method='):\n"
        "        method = arg.split('=', 1)[1].upper()\n"
        '        i += 1\n'
        '        continue\n'
        "    if arg.startswith('-X') and len(arg) > 2:\n"
        '        method = arg[2:].upper()\n'
        '        i += 1\n'
        '        continue\n'
        "    if arg in ('--input', '-f', '-F', '--field', '--raw-field') or arg.startswith(('--input=', '--field=', '--raw-field=')):\n"
        '        has_body = True\n'
        '    i += 1\n'
        'if method is None:\n'
        "    method = 'POST' if has_body else 'GET'\n"
        "stdin = sys.stdin.read() if ('--input' in args or any(a.startswith('--input=') for a in args)) else ''\n"
        f'with open({str(log_path)!r}, "a", encoding="utf-8") as f:\n'
        "    f.write(json.dumps({'args': args, 'method': method, 'stdin': stdin}) + '\\n')\n"
        "joined = ' '.join(args)\n"
        "if 'matching-refs/' in joined:\n"
        "    print('1')\n"
        "elif 'contents/site-builds.json?ref=site-builds' in joined:\n"
        f'    with open({str(published_path)!r}, encoding="utf-8") as f:\n'
        '        sys.stdout.write(f.read())\n'
        "elif 'git/blobs' in joined:\n"
        "    print('blob-sha')\n"
        "elif 'git/trees' in joined:\n"
        "    print('tree-sha')\n"
        "elif 'git/commits' in joined:\n"
        "    print('commit-sha')\n"
        "elif 'git/refs' in joined:\n"
        '    print(\'{"ref":"refs/heads/site-builds"}\')\n'
        'else:\n'
        "    raise SystemExit(f'unexpected gh call: {args}')\n"
    )


def _run_workflow(tmp_path, published_text, new_text, *, read_exit_code=0, downloaded_text=None, secret='', dropped=None):
    """Run the read job and, when changed, the publish job with fake gh and fake read."""
    _need_jq()
    all_jobs = jobs()
    assert all_jobs['publish']['needs'] == 'read'
    assert "needs.read.outputs.changed == 'true'" in all_jobs['publish']['if']

    tmp_path.mkdir(parents=True, exist_ok=True)
    published_path = tmp_path / 'published.json'
    published_path.write_text(published_text, encoding='utf-8')
    log_path = tmp_path / 'gh.log'
    artifact_path = tmp_path / 'artifact' / 'site-builds.json'
    base_context = {
        'github.token': 'tok',
        'github.repository': 'Ulef1005/brick-work',
        'secrets.SITE_BUILDS_EXCLUDE': secret,
    }

    fake_bin = _fake_tool(tmp_path, 'gh', _fake_gh_body(log_path, published_path))
    read_body = (
        'from pathlib import Path\n'
        'import sys\n'
        'args = sys.argv[1:]\n'
        "if args[:2] != ['scripts/site_builds.py', 'read']:\n"
        "    raise SystemExit(f'unexpected python call: {args}')\n"
        f'if {read_exit_code!r} != 0:\n'
        "    print('read failed', file=sys.stderr)\n"
        f'    raise SystemExit({read_exit_code!r})\n'
        "out_path = Path(args[args.index('--out') + 1])\n"
        'out_path.parent.mkdir(parents=True, exist_ok=True)\n'
        f'out_path.write_text({new_text!r}, encoding="utf-8")\n'
        f'dropped = {dropped!r}\n'
        "if dropped is not None and '--dropped' in args:\n"
        "    dropped_path = Path(args[args.index('--dropped') + 1])\n"
        '    dropped_path.parent.mkdir(parents=True, exist_ok=True)\n'
        "    dropped_path.write_text(f'{dropped}\\n', encoding='utf-8')\n"
    )
    _fake_tool(tmp_path, 'python', read_body)

    outputs = {}

    def read_calls():
        if not log_path.exists():
            return []
        return [json.loads(line) for line in log_path.read_text(encoding='utf-8').splitlines()]

    def resolve_job_outputs(job_name, step_outputs):
        resolved = {}
        for key, raw in all_jobs[job_name].get('outputs', {}).items():
            match = EXPR_RE.fullmatch(str(raw).strip())
            if match is not None:
                parts = match.group(1).split('.')
                if len(parts) == 4 and parts[0] == 'steps' and parts[2] == 'outputs':
                    resolved[key] = step_outputs.get(parts[1], {}).get(parts[3], '')
        return resolved

    def run_job(job_name, needs_outputs=None):
        job_dir = tmp_path / f'job_{job_name}'
        step_outputs = {}
        for index, item in enumerate(all_jobs[job_name]['steps']):
            if not _step_runs(item, step_outputs):
                continue
            name = item.get('name')
            uses = item.get('uses', '')
            if uses.startswith('actions/checkout@'):
                _prepare_job_dir(job_dir)
            elif uses.startswith('actions/setup-python@') or name == 'Install':
                continue
            elif name == 'Upload the list' and uses.startswith('actions/upload-artifact@'):
                artifact_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(job_dir / item['with']['path'], artifact_path)
            elif name == 'Download the list' and uses.startswith('actions/download-artifact@'):
                target = job_dir / item['with']['path'] / 'site-builds.json'
                target.parent.mkdir(parents=True, exist_ok=True)
                if downloaded_text is not None:
                    target.write_text(downloaded_text, encoding='utf-8')
                else:
                    shutil.copyfile(artifact_path, target)
            elif 'run' in item:
                assert item.get('shell') == 'bash', (job_name, name)
                out_file = tmp_path / f'{job_name}_{index}.output'
                out_file.write_text('', encoding='utf-8')
                context = dict(base_context)
                context['steps.read.outputs.dropped'] = step_outputs.get('read', {}).get('dropped', '')
                context['needs.read.outputs.dropped'] = (needs_outputs or {}).get('read', {}).get('dropped', '')
                env = _bash_env(tmp_path, fake_bin, GITHUB_OUTPUT=str(out_file), **_resolve_env(item.get('env'), context))
                result = subprocess.run(['bash', '-c', item['run']], cwd=job_dir, env=env, capture_output=True, text=True)
                outputs[(job_name, name)] = (result.stdout, result.stderr)
                if result.returncode != 0:
                    return False, name, step_outputs
                if item.get('id'):
                    step_outputs[item['id']] = _parse_github_output(out_file)
            else:
                raise AssertionError(f'unknown step in {job_name}: {item}')
        return True, None, step_outputs

    read_ok, failed_step, read_step_outputs = run_job('read')
    if not read_ok:
        return {'ok': False, 'failed_job': 'read', 'failed_step': failed_step, 'calls': read_calls(), 'outputs': outputs}
    if read_step_outputs.get('check', {}).get('changed') != 'true':
        return {'ok': True, 'published': False, 'calls': read_calls(), 'outputs': outputs}
    read_job_outputs = resolve_job_outputs('read', read_step_outputs)
    pub_ok, failed_step, _pub_step_outputs = run_job('publish', needs_outputs={'read': read_job_outputs})
    if not pub_ok:
        return {'ok': False, 'failed_job': 'publish', 'failed_step': failed_step, 'calls': read_calls(), 'outputs': outputs}
    return {'ok': True, 'published': True, 'calls': read_calls(), 'outputs': outputs}


def _assert_no_writes(run):
    methods = [call['method'] for call in run['calls']]
    assert 'GET' in methods
    assert not (set(methods) & WRITE_METHODS), methods


def _assert_published_new_list(run, new_text):
    methods = [call['method'] for call in run['calls']]
    first_write = next(i for i, method in enumerate(methods) if method != 'GET')
    assert all(method == 'GET' for method in methods[:first_write])
    assert methods[first_write:] == ['POST', 'POST', 'POST', 'PATCH']
    blob_call = run['calls'][first_write]
    assert 'git/blobs' in ' '.join(blob_call['args'])
    assert json.loads(blob_call['stdin'])['content'] == new_text


@pytest.mark.parametrize(
    ('new_text', 'read_exit_code', 'expected_step'),
    [
        pytest.param(_list_payload([_entry(i) for i in range(89)]), 0, 'Check the list', id='89-builds'),
        pytest.param(_list_payload([]), 0, 'Check the list', id='0-builds'),
        pytest.param('{"format":1,"published":"2026-12-28T12:00:00Z","builds":[', 0, 'Check the list', id='broken-json'),
        pytest.param('', 1, 'Read the site', id='read-fails'),
    ],
)
def test_a_failed_or_shrunk_read_leaves_the_branch_alone(tmp_path, new_text, read_exit_code, expected_step):
    published = _list_payload([_entry(i) for i in range(100)])
    run = _run_workflow(tmp_path, published, new_text, read_exit_code=read_exit_code)
    assert not run['ok']
    assert run['failed_job'] == 'read'
    assert run['failed_step'] == expected_step
    _assert_no_writes(run)


def test_a_91_build_read_publishes(tmp_path):
    published = _list_payload([_entry(i) for i in range(100)])
    new_text = _list_payload([_entry(i) for i in range(91)])
    run = _run_workflow(tmp_path, published, new_text)
    assert run['ok'] and run['published']
    _assert_published_new_list(run, new_text)


@pytest.mark.parametrize(
    'downloaded_text',
    [
        pytest.param('{"format":1,"published":"2026-12-28T12:00:00Z","builds":[', id='broken-json'),
        pytest.param(_list_payload([_entry(i) for i in range(89)]), id='89-builds'),
    ],
)
def test_a_list_that_shrinks_on_the_way_is_not_published(tmp_path, downloaded_text):
    published = _list_payload([_entry(i) for i in range(100)])
    new_text = _list_payload([_entry(i) for i in range(91)])
    run = _run_workflow(tmp_path, published, new_text, downloaded_text=downloaded_text)
    assert not run['ok']
    assert run['failed_job'] == 'publish'
    assert run['failed_step'] == 'Check the list'
    _assert_no_writes(run)


def test_a_run_without_the_secret_publishes(tmp_path):
    published = _list_payload([_entry(i) for i in range(100)])
    new_text = _list_payload([_entry(i) for i in range(91)])
    run = _run_workflow(tmp_path / 'empty', published, new_text, secret='')
    assert run['ok'] and run['published']
    assert run['outputs'][('read', 'Check the list')][0].startswith('Left out by name: 0')
    assert run['outputs'][('publish', 'Check the list')][0].startswith('Left out by name: 0')
    _assert_published_new_list(run, new_text)

    secret_name = 'Hidden Maker'
    with_excluded = _list_payload([_entry(0, builder=secret_name), *(_entry(i) for i in range(1, 100))])
    blocked = _run_workflow(tmp_path / 'excluded', published, with_excluded, secret=secret_name)
    assert not blocked['ok']
    assert blocked['failed_job'] == 'read'
    assert blocked['failed_step'] == 'Check the list'
    _assert_no_writes(blocked)
    assert blocked['outputs'][('read', 'Check the list')][0].startswith('Left out by name: 1')
    for stdout, stderr in blocked['outputs'].values():
        assert secret_name not in stdout
        assert secret_name not in stderr


def test_dropped_count_flows_through_both_jobs(tmp_path):
    published = _list_payload([_entry(i) for i in range(100)])
    new_80 = _list_payload([_entry(i) for i in range(80)])

    ok_run = _run_workflow(tmp_path / 'ok', published, new_80, secret='Hidden Maker', dropped=15)
    assert ok_run['ok'] and ok_run['published']
    _assert_published_new_list(ok_run, new_80)

    read_stop = _run_workflow(tmp_path / 'read_stop', published, new_80, secret='Hidden Maker', dropped=5)
    assert not read_stop['ok']
    assert read_stop['failed_job'] == 'read'
    assert read_stop['failed_step'] == 'Check the list'
    _assert_no_writes(read_stop)

    new_70 = _list_payload([_entry(i) for i in range(70)])
    pub_stop = _run_workflow(
        tmp_path / 'pub_stop', published, new_80, downloaded_text=new_70, secret='Hidden Maker', dropped=15
    )
    assert not pub_stop['ok']
    assert pub_stop['failed_job'] == 'publish'
    assert pub_stop['failed_step'] == 'Check the list'
    _assert_no_writes(pub_stop)
