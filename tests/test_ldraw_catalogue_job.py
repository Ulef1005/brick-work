"""Brick Work #1099 slice 3: the LDraw parts library in the catalogue run and on the catalogue page (rules 1 to 5 of the slice).

The Rebrickable download, the build and the reconcile are replaced by fakes of the run's own core calls; the library step runs the real
`store4.ldraw_library.download` with fake fetchers through the `catalogue_jobs.LDRAW_TEXT` and `LDRAW_FILE` hooks, so nothing goes to the
network. The page is rendered from its template with plain Jinja."""
import hashlib
import io
import json
import os
from pathlib import Path
import time
import zipfile

import jinja2
from markupsafe import escape
import pytest

from brickwork.store4 import cli, ldraw_library
from brickwork.store4 import jobs as fetch_jobs
from brickwork.store4.cli import Paths
from brickwork.web import admin_ops, catalogue_jobs, setup_state
from brickwork.web.formatting import short_stamp
from tests.app4 import app4, client, coll, csrf, pair, world  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
STEP = 'Downloading the LDraw parts library'
RELEASE = '2026-11'


@pytest.fixture
def paths(tmp_path):
    return Paths(tmp_path)


def _archive():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as zf:
        zf.writestr('ldraw/LDConfig.ldr', '0 LDraw.org Configuration File\n')
        zf.writestr('ldraw/parts/3001.dat', '0 Brick  2 x  4\n')
    return buffer.getvalue()


def _library(monkeypatch, release=RELEASE):
    """Fake LDraw fetchers that serve one valid COMPLETE archive of RELEASE."""
    data = _archive()
    md5 = hashlib.md5(data).hexdigest()

    def fetch_text(url):
        if url == ldraw_library.LATEST_URL:
            return json.dumps({'data': {'name': release}})
        return f'COMPLETE\t{release}\t2026-11-30\tZIP\thttps://library.ldraw.org/library/updates/complete.zip\t{len(data)}\t{md5}\n'

    def fetch_file(url, target, *, limit):
        Path(target).write_bytes(data)

    monkeypatch.setattr(catalogue_jobs, 'LDRAW_TEXT', fetch_text)
    monkeypatch.setattr(catalogue_jobs, 'LDRAW_FILE', fetch_file)


def _fake_catalogue(monkeypatch, calls):
    """The Rebrickable download, the build and the reconcile of a First import or Re-download, each recorded in CALLS."""
    def download(paths, **_):
        calls.append('download')
        return dict(downloaded=True, files=12)

    def build(*_, **__):
        calls.append('build')
        return dict(counts=dict(items=3, live_items=3, colours=2))

    def reconcile(paths, operation_key=None):
        calls.append('reconcile')
        return dict(changes={})

    monkeypatch.setattr(cli, 'download', download)
    monkeypatch.setattr(cli, 'pick_source', lambda *_: None)
    monkeypatch.setattr(cli, 'build', build)
    monkeypatch.setattr(cli, 'app_version', lambda: 'test')
    monkeypatch.setattr(catalogue_jobs.admin, 'ensure_collection', lambda *_: calls.append('collection'))
    monkeypatch.setattr(catalogue_jobs, '_reconcile', reconcile)


def _installed(paths, release=RELEASE, at='2026-12-01T10:00:00+00:00'):
    folder = paths.ldraw / release
    (folder / 'ldraw').mkdir(parents=True)
    (folder / 'ldraw' / 'LDConfig.ldr').write_text('0 LDraw.org Configuration File\n', encoding='utf-8')
    (folder / 'manifest.json').write_text(json.dumps({'release': release, 'downloaded_at': at}), encoding='utf-8')


def _render(data, *, can_edit=True):
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(ROOT / 'templates' / 'web' / 'toni' / 'web')), autoescape=True)
    return env.get_template('bw_catalogue.html').render(page=data['page'], data=data, can_edit=can_edit, csrf_token='token',
                                                        url_for=lambda *_, **__: '/x')


def _page(paths, monkeypatch):
    monkeypatch.setattr(admin_ops, 'store4_paths', lambda: paths)
    return admin_ops.catalogue_pages('catalogue')


def _view(**changes):
    data = dict(page='catalogue', build=None, job=None, result=None, running=False, running_label=None, can_rebuild=True, ldraw_library=None)
    data.update(changes)
    return data


def _running(paths, kind):
    boot_id, start_ticks = fetch_jobs.owner_identity()
    catalogue_jobs._write(paths, dict(kind=kind, state='running', pid=os.getpid(), boot_id=boot_id, start_ticks=start_ticks,
                                      started_at='2026-12-07T08:00:00Z', finished_at=None, step=0, folder=None, error=None, result=None))


# Rule 1: a redownload run with a failing library step ends as a success and names the library failure.

def test_redownload_with_a_failing_library_step_succeeds_and_names_the_failure(paths, monkeypatch):
    calls, steps = [], []
    _fake_catalogue(monkeypatch, calls)

    def broken(url):
        steps.append(catalogue_jobs.read(paths)['step'])
        raise ldraw_library.LdrawError('Failed to fetch the release list (OSError)')

    monkeypatch.setattr(catalogue_jobs, 'LDRAW_TEXT', broken)
    state = catalogue_jobs.start(paths, 'redownload', background=False)
    assert state['state'] == 'done' and state['error'] is None
    assert calls == ['download', 'collection', 'build', 'reconcile']
    assert steps == [3] and state['steps'][3] == STEP
    assert state['result']['build'] == {'items': 3, 'live_items': 3, 'colours': 2}
    words = state['result']['ldraw']['error']
    assert words and str(paths.data) not in words


@pytest.mark.parametrize('failure', ['busy', 'unexpected'])
def test_any_failure_of_the_library_step_leaves_the_run_done(paths, monkeypatch, failure):
    _fake_catalogue(monkeypatch, [])

    def boom(*_, **__):
        if failure == 'busy':
            raise cli.BuildBusy('a catalogue build is running')
        raise RuntimeError(f'cannot write {paths.ldraw / RELEASE / "ldraw"}')

    monkeypatch.setattr(ldraw_library, 'download', boom)
    state = catalogue_jobs.start(paths, 'redownload', background=False)
    assert state['state'] == 'done'
    words = state['result']['ldraw']['error']
    assert words and str(paths.data) not in words and str(paths.ldraw) not in words


@pytest.mark.parametrize('kind', ['first', 'redownload'])
def test_the_run_fetches_the_library_as_its_last_step(paths, monkeypatch, kind):
    _fake_catalogue(monkeypatch, [])
    _library(monkeypatch)
    state = catalogue_jobs.start(paths, kind, background=False)
    assert state['state'] == 'done', state['error']
    assert state['steps'][-1] == STEP and len(state['steps']) == 4
    assert state['result']['ldraw'] == {'release': RELEASE, 'downloaded': True}
    assert ldraw_library.current(paths)['release'] == RELEASE


# Rule 2: kind ldraw runs only the library step.

def test_the_ldraw_kind_runs_only_the_library_step_on_a_fresh_install(paths, monkeypatch):
    def refuse(*_, **__):
        raise AssertionError('the ldraw kind touches no catalogue and no collection')

    for name in ('download', 'build', 'do_rebuild', 'import_bricklink', 'activate_and_reconcile'):
        monkeypatch.setattr(cli, name, refuse)
    monkeypatch.setattr(catalogue_jobs.admin, 'ensure_collection', refuse)
    _library(monkeypatch)
    state = catalogue_jobs.start(paths, 'ldraw', background=False)
    assert state['state'] == 'done', state['error']
    assert state['label'] == 'Download LDraw parts library' and state['steps'] == [STEP]
    assert state['result'] == {'ldraw': {'release': RELEASE, 'downloaded': True}}
    assert not paths.catalogue.exists() and not paths.collection.exists()
    again = catalogue_jobs.start(paths, 'ldraw', background=False)
    assert again['result'] == {'ldraw': {'release': RELEASE, 'downloaded': False}}
    assert catalogue_jobs.result_view(paths, again) == {'ldraw': {'release': RELEASE, 'downloaded': False}}


def test_a_failing_ldraw_kind_fails_the_job(paths):
    state = catalogue_jobs.start(paths, 'ldraw', background=False)        # the autouse fetchers of tests/conftest.py refuse at once
    assert state['state'] == 'failed' and state['error'] and state['result'] is None
    assert str(paths.data) not in state['error']
    assert catalogue_jobs.result_view(paths, state) is None


# Rule 3: the page shows the release and stamp from `current`, "not downloaded" without one, also on a fresh install with no catalogue.

def test_the_page_shows_the_library_from_current_on_a_fresh_install(paths, monkeypatch):
    _installed(paths)
    data = _page(paths, monkeypatch)
    stamp = short_stamp('2026-12-01T10:00:00Z', True)
    assert data['build'] is None
    assert data['ldraw_library'] == {'release': RELEASE, 'downloaded_at': '2026-12-01T10:00:00+00:00', 'downloaded_text': stamp}
    html = _render(data)
    assert str(escape(f'release {RELEASE}, downloaded {stamp}')) in html
    assert 'Download LDraw parts library' in html
    assert str(paths.ldraw) not in html


def test_the_page_says_not_downloaded_without_a_library(paths, monkeypatch):
    data = _page(paths, monkeypatch)
    assert data['ldraw_library'] is None
    assert '<span class="mono">not downloaded</span>' in _render(data)


@pytest.mark.parametrize('library', [None, {'release': RELEASE, 'downloaded_text': '1 Dec 2026'}])
def test_the_line_is_in_the_current_build_facts_with_a_catalogue(library):
    build = dict(built_text='1 Dec', items=10, colours=5, retired_items=0, reconciled=True, reconciled_at='x', reconciled_text='1 Dec', megabytes=1.5)
    section = _render(_view(build=build, ldraw_library=library)).split('id="current-build"')[1].split('</section>')[0]
    assert 'LDraw parts library' in section
    assert (f'release {RELEASE}, downloaded 1 Dec 2026' if library else 'not downloaded') in section


def test_the_button_is_disabled_while_a_job_runs_or_without_edit_rights():
    def form(html):
        return html.split('value="ldraw"')[1].split('</form>')[0]

    assert 'disabled' not in form(_render(_view()))
    assert 'disabled' in form(_render(_view(), can_edit=False))
    assert 'disabled' in form(_render(_view(running=True, running_label='Re-download')))


def test_the_outcome_names_a_failed_optional_step_and_the_release():
    job = dict(kind='redownload', state='done', label='Re-download', finished_at_text='7 Dec', steps=list(catalogue_jobs.STEPS['redownload']) + [STEP], step=3)
    html = _render(_view(job=job, result={'download': {'downloaded': True, 'files': 12}, 'ldraw': {'error': 'the library site did not answer'}}))
    assert 'The LDraw parts library was not downloaded: the library site did not answer' in html
    job = dict(job, kind='ldraw', label='Download LDraw parts library', steps=[STEP], step=0)
    html = _render(_view(job=job, result={'ldraw': {'release': RELEASE, 'downloaded': True}}))
    assert f'release <span class="mono">{RELEASE}</span>' in html
    assert 'Copies whose part list changed' not in html


def test_a_finished_library_run_shows_on_the_catalogue_page(paths, monkeypatch):
    _library(monkeypatch)
    catalogue_jobs.start(paths, 'ldraw', background=False)
    data = _page(paths, monkeypatch)
    assert data['job']['kind'] == 'ldraw' and data['result'] == {'ldraw': {'release': RELEASE, 'downloaded': True}}
    assert data['ldraw_library']['release'] == RELEASE
    assert 'Downloaded the LDraw parts library' in _render(data)


# Rule 4: a run is refused while another runs, as today.

@pytest.mark.parametrize('running, wanted', [('redownload', 'ldraw'), ('ldraw', 'redownload'), ('ldraw', 'ldraw')])
def test_a_run_is_refused_while_another_runs(paths, running, wanted):
    _running(paths, running)
    with pytest.raises(catalogue_jobs.Busy):
        catalogue_jobs.start(paths, wanted, background=False)
    assert catalogue_jobs.read(paths)['kind'] == running
    assert not paths.ldraw.exists()


# Rule 5: the kinds and the steps; First import and Re-download get the library step when they start, a state written before it keeps three.

def test_the_kinds_and_steps_name_the_library(paths):
    assert catalogue_jobs.KINDS == {'first': 'First import', 'redownload': 'Re-download', 'rebuild': 'Rebuild', 'reconcile': 'Reconcile',
                                    'lists': 'Load BrickLink item lists', 'ldraw': 'Download LDraw parts library'}
    assert catalogue_jobs.LDRAW_STEP == STEP and catalogue_jobs.STEPS == {
        'first': ('Downloading the Rebrickable files', 'Building the catalogue', 'Setting up your collection'),
        'redownload': ('Downloading the Rebrickable files', 'Building the catalogue', 'Reconciling the collection'),
        'rebuild': ('Rebuilding the catalogue from the downloaded files', 'Reconciling the collection'),
        'reconcile': ('Reconciling the collection',),
        'lists': ('Building the catalogue with the lists', 'Reconciling the collection'),
        'ldraw': (STEP,)}
    _running(paths, 'redownload')
    assert catalogue_jobs.read(paths)['steps'] == list(catalogue_jobs.STEPS['redownload'])


# Review fixes: HTTP route for ldraw, first-run job filtering, and interrupted ldraw wording.

def test_post_ldraw_starts_the_job_and_checks_page_and_editing(app4, client, pair, world, monkeypatch):
    app_paths = Paths(pair.parent)
    token = csrf(client)
    assert client.post('/manage/catalogue-lists', data={'csrf_token': token, 'action': 'ldraw'}).status_code == 400
    app4.config['BW_READ_ONLY'] = True
    try:
        assert client.post('/manage/catalogue', data={'csrf_token': token, 'action': 'ldraw'}).status_code == 403
    finally:
        app4.config['BW_READ_ONLY'] = False
    assert catalogue_jobs.read(app_paths) is None
    _library(monkeypatch)
    r = client.post('/manage/catalogue', data={'csrf_token': token, 'action': 'ldraw'})
    assert r.status_code == 302 and r.headers['Location'].endswith('/manage/catalogue')
    state = None
    for _ in range(200):
        state = catalogue_jobs.read(app_paths)
        if state and state['state'] != 'running':
            break
        time.sleep(0.05)
    assert state and state['state'] == 'done' and state['kind'] == 'ldraw'
    assert state['result'] == {'ldraw': {'release': RELEASE, 'downloaded': True}}
    assert ldraw_library.current(app_paths)['release'] == RELEASE


def test_first_run_leaves_out_failed_and_interrupted_ldraw_jobs_but_shows_running(app4, pair):
    app_paths = Paths(pair.parent)
    app_paths.catalogue.unlink()
    with app4.test_request_context():
        catalogue_jobs.start(app_paths, 'ldraw', background=False)
        assert catalogue_jobs.read(app_paths)['state'] == 'failed'
        assert setup_state.first_run(True)['job'] is None
        catalogue_jobs._write(app_paths, dict(kind='ldraw', state='running', pid=2 ** 22 + 12345, started_at='2026-12-07T08:00:00Z',
                                              finished_at=None, step=0, folder=None, error=None, result=None))
        assert setup_state.first_run(True)['job'] is None
        _running(app_paths, 'ldraw')
        assert setup_state.first_run(True)['job']['kind'] == 'ldraw'
        assert setup_state.first_run(True)['job']['state'] == 'running'
        catalogue_jobs._write(app_paths, dict(kind='first', state='failed', pid=os.getpid(), started_at='2026-12-07T08:00:00Z',
                                              finished_at='2026-12-07T08:01:00Z', step=0, folder=None, error='boom', result=None))
        assert setup_state.first_run(True)['job']['kind'] == 'first'
        assert setup_state.first_run(True)['job']['state'] == 'failed'


def test_an_interrupted_ldraw_job_says_to_run_the_library_download_again(paths):
    catalogue_jobs._write(paths, dict(kind='ldraw', state='running', pid=2 ** 22 + 12345, started_at='2026-12-07T08:00:00Z',
                                      finished_at=None, step=0, folder=None, error=None, result=None))
    state = catalogue_jobs.read(paths)
    assert state['state'] == 'interrupted'
    assert state['error'] == 'Brick Work stopped while this was running. Run Download LDraw parts library again.'
