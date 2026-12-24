"""The release runs the accessibility and speed checks on the tagged commit before any image is built (#1626)."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / '.github' / 'workflows'
READ_ONLY = {'contents': 'read'}


def source(name):
    return (WORKFLOWS / name).read_text(encoding='utf-8')


def jobs(name):
    return yaml.safe_load(source(name))['jobs']


def command(job, script):
    """The one command of a release-checks job that runs the script."""
    found = [step['run'] for step in jobs('release-checks.yml')[job]['steps'] if script in step.get('run', '')]
    assert len(found) == 1, (job, found)
    return found[0]


def test_build_waits_for_the_checks():
    assert set(jobs('release.yml')['build']['needs']) == {'version', 'quality'}


def test_quality_checks_the_tagged_commit():
    quality = jobs('release.yml')['quality']
    assert quality['needs'] == 'version'
    assert quality['uses'] == './.github/workflows/release-checks.yml'
    assert quality['with']['ref'] == '${{ needs.version.outputs.revision }}'


def test_the_build_takes_the_checked_commit():
    checkout = next(step for step in jobs('release.yml')['build']['steps'] if step.get('uses', '').startswith('actions/checkout@'))
    assert checkout['with']['ref'] == '${{ needs.version.outputs.revision }}'


def test_both_jobs_check_out_the_given_commit():
    for name, job in jobs('release-checks.yml').items():
        checkouts = [step for step in job['steps'] if step.get('uses', '').startswith('actions/checkout@')]
        assert len(checkouts) == 1, name
        assert checkouts[0]['with'] == {'ref': '${{ inputs.ref || github.sha }}', 'persist-credentials': False}, name


def test_both_commands_are_gates():
    accessibility = command('accessibility', 'scripts/axe_states.py')
    assert '--gate' in accessibility
    assert '--pairs all' in accessibility
    assert '--gate' in command('speed', 'scripts/speed_measure.py')


def test_all_four_parts_run():
    assert jobs('release-checks.yml')['accessibility']['strategy']['matrix']['part'] == [1, 2, 3, 4]
    assert '--part ${{ matrix.part }}/4' in command('accessibility', 'scripts/axe_states.py')


def test_no_failure_is_ignored():
    text = source('release-checks.yml')
    assert 'continue-on-error' not in text and '|| true' not in text and '||:' not in text
    for name, job in jobs('release-checks.yml').items():
        upload = next(step for step in job['steps'] if step.get('uses', '').startswith('actions/upload-artifact@'))
        assert upload['with']['if-no-files-found'] == 'error', name


def test_permissions_are_read_only():
    workflow = yaml.safe_load(source('release-checks.yml'))
    assert workflow['permissions'] == READ_ONLY
    for name, job in workflow['jobs'].items():
        assert job.get('permissions', workflow['permissions']) == READ_ONLY, name   # a job without its own inherits the top level
    assert jobs('release.yml')['quality']['permissions'] == READ_ONLY


def test_the_website_waits_for_the_checks_on_a_tag_and_not_by_hand():
    site = jobs('pages.yml')
    assert site['quality']['if'] == "${{ github.event_name == 'push' }}"
    assert site['quality']['uses'] == './.github/workflows/release-checks.yml'
    assert site['quality']['with']['ref'] == '${{ github.sha }}'
    assert site['build']['needs'] == 'quality' and site['deploy']['needs'] == 'build'
    # Without a status function GitHub skips a job behind a skipped one, so a hand run would build nothing.
    assert site['build']['if'] == ("${{ !cancelled() && (needs.quality.result == 'success' || "
                                   "(github.event_name == 'workflow_dispatch' && needs.quality.result == 'skipped')) }}")
    assert site['deploy']['if'] == "${{ !cancelled() && needs.build.result == 'success' && !github.event.repository.private }}"
    checkout = next(step for step in site['build']['steps'] if step.get('uses', '').startswith('actions/checkout@'))
    assert checkout['with']['ref'] == '${{ inputs.ref || github.sha }}'
    # Only the deployment is locked: a lock on the workflow would hold a hand run behind a tag's checks.
    assert 'concurrency' not in yaml.safe_load(source('pages.yml'))
    assert site['deploy']['concurrency'] == {'group': 'pages', 'cancel-in-progress': False, 'queue': 'max'}
