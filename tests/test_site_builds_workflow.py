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
    token_steps = []
    for job_name, job in jobs().items():
        assert not any('secrets.' in text or 'SITE_BUILDS_EXCLUDE' in text for text in _strings(job.get('env', {})))
        assert not any('github.token' in text or 'GH_TOKEN' in text for text in _strings(job.get('env', {})))
        for item in job['steps']:
            text = '\n'.join(_strings(item))
            if 'secrets.' in text or 'SITE_BUILDS_EXCLUDE' in text:
                secret_steps.append((job_name, item.get('name')))
            if 'github.token' in text or 'GH_TOKEN' in text:
                token_steps.append((job_name, item.get('name')))
    assert secret_steps == [('read', 'Read the site')]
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


@pytest.mark.parametrize('branch_exists', [False, True])
def test_publish_step_calls_api_in_order(tmp_path, branch_exists):
    if shutil.which('jq') is None:
        pytest.skip('jq is not installed')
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
