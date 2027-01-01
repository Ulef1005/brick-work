"""Brick Work #1099 slice 3: the LDraw parts library in the catalogue run and on the catalogue page (rules 1 to 5 of the slice).

The Rebrickable download, the build and the reconcile are replaced by fakes of the run's own core calls; the library step runs the real
`store4.ldraw_library.download` with fake fetchers through the `catalogue_jobs.LDRAW_TEXT` and `LDRAW_FILE` hooks, so nothing goes to the
network. The page is rendered from its template with plain Jinja."""
import ast
from contextlib import closing
from datetime import date
import email.message
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
import urllib.error
import zipfile

import flask
import jinja2
from markupsafe import escape
import pytest

from brickwork.core import model_convert, model_fetch, omr_source
from brickwork.store4 import build_child, cli, ldraw_library, reconcile_job
from brickwork.store4 import jobs as fetch_jobs
from brickwork.store4.cli import Paths
from brickwork.store4.errors import Store4Error
from brickwork.web import admin_ops, catalogue_jobs, models_setup, setup_state, views
from brickwork.web.formatting import short_stamp
from tests.app4 import app4, client, coll, csrf, pair, world  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
STEP = 'Downloading the LDraw parts library'
RELEASE = '2026-11'


@pytest.fixture(autouse=True)
def in_process(monkeypatch):
    """The heavy steps run here, so the fakes on `cli` are seen."""
    monkeypatch.setattr(catalogue_jobs, 'STEP_RUNNER', lambda step, request, **_: build_child.perform(step, request))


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


def test_redownload_with_a_404_on_the_release_list_names_the_address_and_status(paths, monkeypatch):
    _fake_catalogue(monkeypatch, [])

    def not_found(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 404, 'Not Found', email.message.Message(), None)

    monkeypatch.setattr(catalogue_jobs, 'LDRAW_TEXT', None)
    monkeypatch.setattr(ldraw_library, '_urlopen', not_found)
    state = catalogue_jobs.start(paths, 'redownload', background=False)
    assert state['state'] == 'done' and state['error'] is None
    words = state['result']['ldraw']['error']
    assert 'library.ldraw.org/ptreleases/tab' in words
    assert '404' in words
    assert str(paths.data) not in words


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
    assert f'release {RELEASE}, downloaded {stamp}' in html      # a <time> element, not its code as text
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
                                    'lists': 'Load BrickLink item lists', 'ldraw': 'Download LDraw parts library', 'setup3d': 'Set up 3D models'}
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


@pytest.mark.parametrize('kind', ['first', 'redownload'])
def test_an_interrupted_library_step_says_the_catalogue_is_updated(paths, kind):
    catalogue_jobs._write(paths, dict(kind=kind, state='running', pid=2 ** 22 + 12345, started_at='2026-12-07T08:00:00Z',
                                      finished_at=None, step=len(catalogue_jobs.STEPS[kind]), ldraw_step=True, folder=None, error=None, result=None))
    state = catalogue_jobs.read(paths)
    assert state['state'] == 'interrupted'
    assert state['error'] == 'Brick Work stopped while this was running. The catalogue is updated. Run Download LDraw parts library to get the parts library.'

    catalogue_jobs._write(paths, dict(kind=kind, state='running', pid=2 ** 22 + 12345, started_at='2026-12-07T08:00:00Z',
                                      finished_at=None, step=len(catalogue_jobs.STEPS[kind]) - 1, ldraw_step=True, folder=None, error=None, result=None))
    state = catalogue_jobs.read(paths)
    assert state['state'] == 'interrupted'
    assert state['error'] == ('Brick Work stopped while this was running. The catalogue is updated. The reconcile did not finish. '
                              'Run Reconcile to finish it. Then run Download LDraw parts library to get the parts library.')

    catalogue_jobs._write(paths, dict(kind=kind, state='running', pid=2 ** 22 + 12345, started_at='2026-12-07T08:00:00Z',
                                      finished_at=None, step=len(catalogue_jobs.STEPS[kind]) - 2, ldraw_step=True, folder=None, error=None, result=None))
    state = catalogue_jobs.read(paths)
    assert state['state'] == 'interrupted'
    assert state['error'] == 'Brick Work stopped while this was running. Nothing was half written: the old catalogue is still in place.'

    catalogue_jobs._write(paths, dict(kind=kind, state='running', pid=2 ** 22 + 12345, started_at='2026-12-07T08:00:00Z',
                                      finished_at=None, step=len(catalogue_jobs.STEPS[kind]), folder=None, error=None, result=None))
    state = catalogue_jobs.read(paths)
    assert state['state'] == 'interrupted'
    assert state['error'] == 'Brick Work stopped while this was running. The catalogue is updated.'


@pytest.mark.parametrize('kind, swap', [('first', 2), ('redownload', 2), ('rebuild', 1), ('lists', 1)])
def test_an_interrupted_catalogue_job_reports_whether_the_swap_finished(paths, kind, swap):
    catalogue_jobs._write(paths, dict(kind=kind, state='running', pid=2 ** 22 + 12345, started_at='2026-12-07T08:00:00Z',
                                      finished_at=None, step=swap - 1, folder=None, error=None, result=None))
    state = catalogue_jobs.read(paths)
    assert state['state'] == 'interrupted'
    if kind == 'rebuild':
        assert state['error'] == ('Brick Work stopped while this was running. The catalogue that was moved aside is put back unless the new one '
                                  'was finished. Run Rebuild again.')
    else:
        assert state['error'] == 'Brick Work stopped while this was running. Nothing was half written: the old catalogue is still in place.'

    catalogue_jobs._write(paths, dict(kind=kind, state='running', pid=2 ** 22 + 12345, started_at='2026-12-07T08:00:00Z',
                                      finished_at=None, step=swap, folder=None, error=None, result=None))
    state = catalogue_jobs.read(paths)
    assert state['state'] == 'interrupted'
    assert state['error'] == 'Brick Work stopped while this was running. The catalogue is updated. The reconcile did not finish. Run Reconcile to finish it.'

    catalogue_jobs._write(paths, dict(kind=kind, state='running', pid=2 ** 22 + 12345, started_at='2026-12-07T08:00:00Z',
                                      finished_at=None, step=len(catalogue_jobs.STEPS[kind]), folder=None, error=None, result=None))
    state = catalogue_jobs.read(paths)
    assert state['state'] == 'interrupted'
    assert state['error'] == 'Brick Work stopped while this was running. The catalogue is updated.'


def test_rebuild_records_step_before_reconcile(paths, monkeypatch):
    steps = []

    def fake_build(*_, **__):
        steps.append(('build', catalogue_jobs.read(paths)['step']))
        return dict(counts=dict(items=3, live_items=3, colours=2))

    def fake_activate_and_reconcile(p, operation_key=None):
        steps.append(('reconcile', catalogue_jobs.read(p)['step']))
        return {}, dict(changes={})

    monkeypatch.setattr(cli, 'newest_download', lambda *_: (paths.downloads, {}))
    monkeypatch.setattr(cli, 'pick_source', lambda *_: paths.downloads)
    monkeypatch.setattr(cli, 'build', fake_build)
    monkeypatch.setattr(cli, 'app_version', lambda: 'test')
    monkeypatch.setattr(cli, 'activate_and_reconcile', fake_activate_and_reconcile)
    state = catalogue_jobs.start(paths, 'rebuild', background=False)
    assert state['state'] == 'done', state['error']
    assert steps == [('build', 0), ('reconcile', 1)]


def test_an_interrupted_rebuild_during_lists_reload_says_to_load_lists(paths):
    catalogue_jobs._write(paths, dict(kind='rebuild', state='running', pid=2 ** 22 + 12345, started_at='2026-12-07T08:00:00Z',
                                      finished_at=None, step=1, lists_pending=True, folder=None, error=None, result=None))
    state = catalogue_jobs.read(paths)
    assert state['state'] == 'interrupted'
    assert state['error'] == ('Brick Work stopped while this was running. The catalogue is updated, but the BrickLink item lists were not reloaded. '
                              'Run Load BrickLink item lists.')

    catalogue_jobs._write(paths, dict(kind='rebuild', state='running', pid=2 ** 22 + 12345, started_at='2026-12-07T08:00:00Z',
                                      finished_at=None, step=1, lists_pending=False, folder=None, error=None, result=None))
    state = catalogue_jobs.read(paths)
    assert state['state'] == 'interrupted'
    assert state['error'] == 'Brick Work stopped while this was running. The catalogue is updated. The reconcile did not finish. Run Reconcile to finish it.'


def test_rebuild_records_lists_pending_around_lists_reload(paths, monkeypatch):
    (paths.lists / '2026-12-01').mkdir(parents=True)
    seen = []

    def fake_build(*_, **__):
        state = catalogue_jobs.read(paths)
        seen.append(('build', state['step'], state.get('lists_pending')))
        return dict(counts=dict(items=3, live_items=3, colours=2))

    def fake_import_bricklink(*_, **__):
        state = catalogue_jobs.read(paths)
        seen.append(('lists', state['step'], state.get('lists_pending')))
        return dict(seconds=0.1, bytes=10)

    def fake_activate_and_reconcile(p, operation_key=None):
        state = catalogue_jobs.read(p)
        seen.append(('reconcile', state['step'], state.get('lists_pending')))
        return {}, dict(changes={})

    monkeypatch.setattr(cli, 'newest_download', lambda *_: (paths.downloads, {}))
    monkeypatch.setattr(cli, 'pick_source', lambda *_: paths.downloads)
    monkeypatch.setattr(cli, 'build', fake_build)
    monkeypatch.setattr(cli, 'app_version', lambda: 'test')
    monkeypatch.setattr(cli, 'import_bricklink', fake_import_bricklink)
    monkeypatch.setattr(cli, 'activate_and_reconcile', fake_activate_and_reconcile)
    state = catalogue_jobs.start(paths, 'rebuild', background=False)
    assert state['state'] == 'done', state['error']
    assert seen == [('build', 0, None), ('lists', 1, True), ('reconcile', 1, False)]
    assert state['steps'] == list(catalogue_jobs.STEPS['rebuild'])


def test_do_rebuild_continues_when_callbacks_raise(paths, monkeypatch, caplog):
    (paths.lists / '2026-12-01').mkdir(parents=True)
    calls = []

    monkeypatch.setattr(cli, 'pick_source', lambda *_: paths.downloads)
    monkeypatch.setattr(cli, 'build', lambda *_, **__: (calls.append('build'), dict(counts=dict(items=3)))[1])
    monkeypatch.setattr(cli, 'app_version', lambda: 'test')
    monkeypatch.setattr(cli, 'import_bricklink', lambda *_, **__: (calls.append('lists'), dict(seconds=0.1, bytes=10))[1])
    monkeypatch.setattr(cli, 'activate_and_reconcile', lambda *_, **__: (calls.append('reconcile'), ({}, dict(changes={})))[1])

    def boom_built():
        calls.append('on_built')
        raise RuntimeError('on_built failed')

    def boom_lists():
        calls.append('on_lists')
        raise RuntimeError('on_lists failed')

    with caplog.at_level('WARNING', logger=cli.__name__):
        out = cli.do_rebuild(paths, on_built=boom_built, on_lists=boom_lists)
    assert calls == ['build', 'on_built', 'lists', 'on_lists', 'reconcile']
    assert out['bricklink'] == {'seconds': 0.1, 'bytes': 10}
    assert out['reconcile'] == {'changes': {}}
    assert len(caplog.records) == 2
    assert all(r.exc_info for r in caplog.records)


def test_do_rebuild_skips_on_lists_without_lists_folder(paths, monkeypatch):
    calls = []
    monkeypatch.setattr(cli, 'pick_source', lambda *_: paths.downloads)
    monkeypatch.setattr(cli, 'build', lambda *_, **__: (calls.append('build'), dict(counts=dict(items=3)))[1])
    monkeypatch.setattr(cli, 'app_version', lambda: 'test')
    monkeypatch.setattr(cli, 'activate_and_reconcile', lambda *_, **__: (calls.append('reconcile'), ({}, dict(changes={})))[1])
    cli.do_rebuild(paths, on_built=lambda: calls.append('on_built'), on_lists=lambda: calls.append('on_lists'))
    assert calls == ['build', 'on_built', 'reconcile']


# Issue #1447: models_setup.missing and models_setup.show.

def test_missing_lists_catalogue_and_library_when_there_are_no_tables_and_no_library(paths):
    paths.catalogue.parent.mkdir(parents=True, exist_ok=True)
    sqlite3.connect(paths.catalogue).close()
    assert models_setup.missing(paths) == ['catalogue', 'library']


def test_missing_lists_catalogue_when_the_tables_are_empty(paths, monkeypatch):
    paths.catalogue.parent.mkdir(parents=True, exist_ok=True)
    sqlite3.connect(paths.catalogue).close()
    _installed(paths)
    monkeypatch.setattr(models_setup.ldraw, 'has_rows', lambda db, schema='catalogue': False)
    assert models_setup.missing(paths) == ['catalogue']


def test_missing_is_empty_when_everything_is_there(paths, monkeypatch):
    paths.catalogue.parent.mkdir(parents=True, exist_ok=True)
    sqlite3.connect(paths.catalogue).close()
    _installed(paths)
    monkeypatch.setattr(models_setup.ldraw, 'has_rows', lambda db, schema='catalogue': True)
    assert models_setup.missing(paths) == []


def test_missing_without_a_catalogue_file_means_catalogue(paths):
    assert not paths.catalogue.exists()
    assert models_setup.missing(paths) == ['catalogue', 'library']
    assert not paths.catalogue.exists()
    assert not paths.collection.exists()


def test_show_is_false_with_fetching_off_and_true_otherwise(paths, monkeypatch):
    monkeypatch.setattr(models_setup, 'read_only', lambda: False)
    monkeypatch.setattr(omr_source, 'adapter', lambda: None)
    assert models_setup.show(paths) is False
    monkeypatch.setattr(omr_source, 'adapter', lambda: object())
    assert models_setup.show(paths) is True


def test_show_is_false_when_read_only(paths, monkeypatch):
    monkeypatch.setattr(omr_source, 'adapter', lambda: object())
    monkeypatch.setattr(models_setup, 'read_only', lambda: True)
    assert models_setup.show(paths) is False


def _stub_setup3d(monkeypatch, calls, *, missing=(), reconcile_due=False):
    """Stub setup3d step functions and DB hooks, recording each executed step label in CALLS."""
    def record(label, result):
        def fn(*_, **__):
            calls.append(label)
            return result
        return fn

    monkeypatch.setattr(models_setup, 'missing', lambda *_: list(missing))
    monkeypatch.setattr(reconcile_job, 'reconcile_due', lambda *_: reconcile_due)
    monkeypatch.setattr(catalogue_jobs, 'connect', lambda *_, **__: sqlite3.connect(':memory:'))
    monkeypatch.setattr(catalogue_jobs.ldraw, 'has_rows', lambda *_: True)
    monkeypatch.setattr(catalogue_jobs.admin, 'ensure_collection', lambda *_: None)
    monkeypatch.setattr(cli, 'app_version', lambda: 'test')
    monkeypatch.setattr(cli, 'download', record('Downloading the Rebrickable files', dict(downloaded=True, files=12, directory='.')))
    monkeypatch.setattr(cli, 'build', record('Building the catalogue', dict(counts=dict(items=3, live_items=3, colours=2))))
    monkeypatch.setattr(catalogue_jobs, '_reconcile', record('Reconciling the collection', dict(changes={})))
    monkeypatch.setattr(catalogue_jobs, '_ldraw', record(STEP, dict(release=RELEASE, downloaded=True)))
    monkeypatch.setattr(catalogue_jobs.model_fetch, 'queue_missing', record('Queueing the 3D models', (None, [])))
    monkeypatch.setattr(catalogue_jobs.model_convert, 'queue_stale', lambda *_, **__: 0)


def test_setup3d_runs_only_the_missing_steps_in_order(paths, monkeypatch):
    calls = []
    _stub_setup3d(monkeypatch, calls, missing=['library'], reconcile_due=False)
    state = catalogue_jobs.start(paths, 'setup3d', background=False)
    assert state['plan'] == [STEP, 'Queueing the 3D models']
    assert calls == state['plan']
    assert state['state'] == 'done' and state['error'] is None


def test_a_failing_step_is_named_and_the_next_start_runs_the_rest(paths, monkeypatch):
    calls = []
    _stub_setup3d(monkeypatch, calls, missing=['catalogue', 'library'])

    def broken_ldraw(*_):
        raise Store4Error('library archive unreadable')

    monkeypatch.setattr(catalogue_jobs, '_ldraw', broken_ldraw)
    failed = catalogue_jobs.start(paths, 'setup3d', background=False)
    assert failed['state'] == 'failed'
    assert failed['steps'][failed['step']] == STEP
    assert 'library archive unreadable' in failed['error']
    assert calls == ['Downloading the Rebrickable files', 'Building the catalogue', 'Reconciling the collection']

    calls.clear()
    _stub_setup3d(monkeypatch, calls, missing=['library'])
    done = catalogue_jobs.start(paths, 'setup3d', background=False)
    assert done['state'] == 'done' and done['error'] is None
    assert done['plan'] == [STEP, 'Queueing the 3D models']
    assert calls == done['plan']


def test_a_failed_reconcile_is_run_again_by_the_next_start(paths, monkeypatch):
    paths.collection.parent.mkdir(parents=True, exist_ok=True)
    paths.collection.touch()
    paths.catalogue.parent.mkdir(parents=True, exist_ok=True)
    paths.catalogue.touch()
    calls = []
    _stub_setup3d(monkeypatch, calls, missing=[], reconcile_due=True)

    def broken_reconcile(*_):
        raise Store4Error('reconcile failed')

    monkeypatch.setattr(catalogue_jobs, '_reconcile', broken_reconcile)
    failed = catalogue_jobs.start(paths, 'setup3d', background=False)
    assert failed['state'] == 'failed'
    assert failed['steps'][failed['step']] == 'Reconciling the collection'
    assert 'reconcile failed' in failed['error']
    assert calls == []

    calls.clear()
    _stub_setup3d(monkeypatch, calls, missing=[], reconcile_due=True)
    done = catalogue_jobs.start(paths, 'setup3d', background=False)
    assert done['state'] == 'done' and done['error'] is None
    assert done['plan'] == ['Reconciling the collection', 'Queueing the 3D models']
    assert calls == done['plan']


def test_a_download_of_today_without_the_mapping_files_is_fetched_again(paths, monkeypatch):
    today = date.today().isoformat()
    (paths.downloads / today).mkdir(parents=True, exist_ok=True)
    calls, checked, forces = [], [], []
    _stub_setup3d(monkeypatch, calls, missing=['catalogue'])
    monkeypatch.setattr(cli, 'build', lambda *_, **__: (calls.append('build'), dict(counts=dict(items=3, live_items=3, colours=2)))[1])

    def fake_download(p, *, force=False, **_):
        forces.append(force)
        return dict(downloaded=True, files=14, directory=str(paths.downloads / today))

    monkeypatch.setattr(cli, 'download', fake_download)
    manifest = {'files': [{'name': 'themes.csv.gz'}]}

    def fake_check(directory):
        checked.append(Path(directory))
        return manifest

    monkeypatch.setattr(cli, 'check_download', fake_check)
    state = catalogue_jobs.start(paths, 'setup3d', background=False)
    assert state['state'] == 'done', state['error']
    assert checked == [paths.downloads / today]
    assert forces == [True]

    manifest = {'files': [{'name': 'themes.csv.gz'}, {'name': 'part_mappings.csv.gz'}, {'name': 'color_mappings.csv.gz'}]}
    state = catalogue_jobs.start(paths, 'setup3d', background=False)
    assert state['state'] == 'done', state['error']
    assert forces == [True, False]


def test_a_build_without_numbers_fails_the_job(paths, monkeypatch):
    calls, builds = [], []
    _stub_setup3d(monkeypatch, calls, missing=['catalogue'])
    monkeypatch.setattr(cli, 'check_download', lambda *_: {'files': []})
    monkeypatch.setattr(cli, 'download', lambda *_, **__: (calls.append('download'), dict(downloaded=True, files=12, directory='.'))[1])

    def fake_build(*args, **kwargs):
        builds.append((args, kwargs))
        return dict(counts=dict(items=3, live_items=3, colours=2))

    monkeypatch.setattr(cli, 'build', fake_build)
    monkeypatch.setattr(catalogue_jobs.ldraw, 'has_rows', lambda *_: False)
    monkeypatch.setattr(catalogue_jobs.ldraw, 'last_error', lambda *_: None)

    state = catalogue_jobs.start(paths, 'setup3d', background=False)
    assert state['state'] == 'failed' and state['result'] is None
    assert 'the build has no LDraw numbers' in state['error']
    assert len(builds) == 1
    assert 'Queueing the 3D models' not in calls

    monkeypatch.setattr(catalogue_jobs.ldraw, 'last_error', lambda *_: 'no mapping files in the download')
    state = catalogue_jobs.start(paths, 'setup3d', background=False)
    assert state['state'] == 'failed' and state['result'] is None
    assert 'no mapping files in the download' in state['error']


def test_a_setup3d_start_is_refused_while_another_catalogue_job_or_a_command_line_download_runs(paths, monkeypatch):
    _running(paths, 'redownload')
    with pytest.raises(catalogue_jobs.Busy):
        catalogue_jobs.start(paths, 'setup3d', background=False)
    assert catalogue_jobs.read(paths)['kind'] == 'redownload'
    assert catalogue_jobs.read(paths)['state'] == 'running'

    catalogue_jobs._path(paths).unlink()
    monkeypatch.setattr(catalogue_jobs, 'FETCH', lambda *_: (_ for _ in ()).throw(AssertionError('network')))
    with cli.download_lock(paths):
        with pytest.raises(cli.BuildBusy):
            cli.download(paths)
        try:
            state = catalogue_jobs.start(paths, 'setup3d', background=False)
        except (catalogue_jobs.Busy, cli.BuildBusy):
            state = None
    if state is not None:
        assert state['state'] == 'failed' and state['error'] and str(paths.data) not in state['error']
    assert (catalogue_jobs.read(paths) or {}).get('state') != 'running'


def test_sets_are_queued_once_with_download_and_a_set_known_to_have_no_model_is_not(paths, monkeypatch, tmp_path):
    db_file = tmp_path / 'models.sqlite'
    with closing(sqlite3.connect(db_file)) as init_db:
        init_db.executescript("""
            CREATE TABLE item (id INTEGER PRIMARY KEY, kind TEXT, merged_into INTEGER);
            CREATE TABLE custom_item (id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL UNIQUE, number TEXT);
            CREATE TABLE set_model (id INTEGER PRIMARY KEY, item_id INTEGER, state TEXT, origin TEXT NOT NULL DEFAULT 'omr');
            CREATE TABLE job (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, item_id INTEGER, state TEXT, payload TEXT, updated_at TEXT);
            CREATE TABLE job_step (job_id INTEGER, name TEXT);
            INSERT INTO item (id, kind, merged_into) VALUES (1, 'set', NULL), (2, 'set', NULL), (3, 'set', NULL);
            INSERT INTO set_model (id, item_id, state) VALUES (10, 1, 'found'), (11, 3, 'none');
        """)
        init_db.commit()

    live_state = (ast.literal_eval(model_fetch.LIVE_STATES)[0]
                  if isinstance(model_fetch.LIVE_STATES, str)
                  else next(iter(model_fetch.LIVE_STATES)))

    class FakePipeline:
        def __init__(self, db):
            self.db = db

        def queue_steps(self, item_id, steps, *, via, actor=None, batch=None):
            cur = self.db.execute(
                'INSERT INTO job (kind, item_id, state, payload) VALUES (?, ?, ?, ?)',
                (model_fetch.KIND, item_id, live_state, '{}'),
            )
            job_id = cur.lastrowid
            for step in steps:
                self.db.execute('INSERT INTO job_step (job_id, name) VALUES (?, ?)', (job_id, step))
            return job_id

    def open_db(*_, **__):
        db = sqlite3.connect(db_file)
        db.row_factory = sqlite3.Row
        return db

    _library(monkeypatch)
    monkeypatch.setattr(models_setup, 'missing', lambda *_: ['library'])
    monkeypatch.setattr(catalogue_jobs, 'connect', open_db)
    monkeypatch.setattr(model_convert, 'queue_stale', lambda *_, **__: 0)
    monkeypatch.setattr(omr_source, 'adapter', lambda: object())
    monkeypatch.setattr(model_fetch.models3d, 'collection_sets', lambda *_, **__: {1, 2, 3})
    monkeypatch.setattr(model_fetch, 'Pipeline', FakePipeline)

    first = catalogue_jobs.start(paths, 'setup3d', background=False)
    assert first['state'] == 'done' and first['error'] is None
    assert first['result']['setup3d']['models'] == {'queued': 2, 'converted': 0}

    with closing(open_db()) as check_db:
        rows = check_db.execute('SELECT item_id, payload FROM job ORDER BY item_id').fetchall()
    assert [(r['item_id'], json.loads(r['payload'])['download']) for r in rows] == [(1, True), (2, True)]

    second = catalogue_jobs.start(paths, 'setup3d', background=False)
    assert second['state'] == 'done' and second['error'] is None
    assert second['result']['setup3d']['models'] == {'queued': 0, 'converted': 0}

    with closing(open_db()) as check_db:
        assert check_db.execute('SELECT COUNT(*) FROM job').fetchone()[0] == 2


def test_a_model_that_waited_for_the_library_is_converted(paths, monkeypatch):
    assert ldraw_library.current(paths) is None
    _library(monkeypatch)
    monkeypatch.setattr(models_setup, 'missing', lambda *_: ['library'])
    monkeypatch.setattr(catalogue_jobs, 'connect', lambda *_, **__: sqlite3.connect(':memory:'))
    monkeypatch.setattr(catalogue_jobs.model_fetch, 'queue_missing', lambda *_, **__: (None, []))

    stale_calls = []

    def fake_queue_stale(db, *, include_cancelled=False):
        assert include_cancelled
        stale_calls.append(ldraw_library.current(paths))
        return 1

    monkeypatch.setattr(catalogue_jobs.model_convert, 'queue_stale', fake_queue_stale)

    state = catalogue_jobs.start(paths, 'setup3d', background=False)
    assert state['state'] == 'done' and state['error'] is None
    assert state['plan'] == [STEP, 'Queueing the 3D models']
    assert len(stale_calls) == 1 and stale_calls[0]['release'] == RELEASE
    assert state['result']['setup3d']['models'] == {'queued': 0, 'converted': 1}


def test_no_collection_file_means_nothing_is_queued_and_no_error(paths, monkeypatch):
    assert not paths.collection.exists()
    _library(monkeypatch)
    monkeypatch.setattr(models_setup, 'missing', lambda *_: ['library'])

    def open_db(*_, **__):
        db = sqlite3.connect(':memory:')
        db.execute("CREATE TABLE set_model (id INTEGER PRIMARY KEY, item_id INTEGER, state TEXT, origin TEXT NOT NULL DEFAULT 'omr')")
        return db

    queued = []
    converted = []
    monkeypatch.setattr(catalogue_jobs, 'connect', open_db)
    monkeypatch.setattr(model_fetch.models3d, 'collection_sets', lambda *_, **__: set())
    monkeypatch.setattr(model_fetch, 'queue', lambda *args, **kwargs: (queued.append((args, kwargs)), [])[1])
    monkeypatch.setattr(catalogue_jobs.model_convert, 'queue_stale', lambda *_, **__: (converted.append(True), 0)[1])

    state = catalogue_jobs.start(paths, 'setup3d', background=False)
    assert state['state'] == 'done' and state['error'] is None
    assert not paths.collection.exists()
    assert queued == [] and converted == [True]
    assert state['result']['setup3d']['models'] == {'queued': 0, 'converted': 0}


def test_the_result_page_works_for_a_run_without_a_build(paths, monkeypatch):
    catalogue_jobs._write(paths, dict(
        kind='setup3d', state='done', pid=os.getpid(), started_at='2026-12-08T08:00:00Z', finished_at='2026-12-08T08:01:00Z',
        plan=['Queueing the 3D models'], step=1, folder=None, error=None,
        result={'setup3d': {'models': {'queued': 2, 'converted': 1}}},
    ))
    state = catalogue_jobs.read(paths)
    assert catalogue_jobs.result_view(paths, state) == {'setup3d': {'models': {'queued': 2, 'converted': 1}}}
    data = _page(paths, monkeypatch)


def test_with_nothing_missing_a_run_still_queues_the_models(paths, monkeypatch):
    """A run that failed or was killed while queueing leaves nothing missing; the next one must still queue."""
    monkeypatch.setattr(models_setup, 'missing', lambda _paths: [])
    state = catalogue_jobs.start(paths, 'setup3d', background=False)
    assert state['state'] == 'done', state['error']
    assert state['plan'][-1] == 'Queueing the 3D models'
    assert 'Downloading the Rebrickable files' not in state['plan']


def test_an_interrupted_setup3d_job_says_finished_steps_are_kept(paths):
    catalogue_jobs._write(paths, dict(kind='setup3d', state='running', pid=2 ** 22 + 12345, started_at='2026-12-07T08:00:00Z',
                                      finished_at=None, plan=[STEP, 'Queueing the 3D models'], step=1, folder=None, error=None, result=None))
    state = catalogue_jobs.read(paths)
    assert state['state'] == 'interrupted'
    assert state['error'] == 'Brick Work stopped while this was running. The steps that finished are kept. Run Set up 3D models again to continue.'


def test_setup3d_background_wakes_the_drainer_after_queueing(paths, monkeypatch):
    calls = []
    seen = []
    _stub_setup3d(monkeypatch, calls)
    app = flask.Flask(__name__)

    def start_worker():
        seen.append((flask.current_app._get_current_object(), list(calls)))
        return True

    monkeypatch.setattr(views, 'bw_start_worker', start_worker, raising=True)
    with app.app_context():
        catalogue_jobs.start(paths, 'setup3d', background=True)
    for thread in threading.enumerate():
        if thread.name == 'catalogue-job':
            thread.join(timeout=5)
    assert catalogue_jobs.read(paths)['state'] == 'done'
    assert len(seen) == 1
    assert seen[0][0] is app
    assert seen[0][1] == ['Queueing the 3D models']


def test_setup3d_background_wakes_the_drainer_after_failure(paths, monkeypatch):
    calls = []
    seen = []
    _stub_setup3d(monkeypatch, calls)

    def broken_stale(*_, **__):
        raise Store4Error('convert queue failed')

    monkeypatch.setattr(catalogue_jobs.model_convert, 'queue_stale', broken_stale)
    app = flask.Flask(__name__)

    def start_worker():
        seen.append((flask.current_app._get_current_object(), list(calls)))
        return True

    monkeypatch.setattr(views, 'bw_start_worker', start_worker, raising=True)
    with app.app_context():
        catalogue_jobs.start(paths, 'setup3d', background=True)
    for thread in threading.enumerate():
        if thread.name == 'catalogue-job':
            thread.join(timeout=5)
    state = catalogue_jobs.read(paths)
    assert state['state'] == 'failed'
    assert 'convert queue failed' in state['error']
    assert len(seen) == 1
    assert seen[0][0] is app
    assert seen[0][1] == ['Queueing the 3D models']
