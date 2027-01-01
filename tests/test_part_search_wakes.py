"""Tests for what wakes the drainer for part search work: start-up, drainer.start re-check, and catalogue_jobs.WAKES."""
from contextlib import closing
import os

import flask
import pytest

from brickwork.core import drainer, part_search as ps
from brickwork.core.connect import connect
from brickwork.store4 import build_child, cli
from brickwork.store4.cli import Paths
from brickwork.store4.errors import Store4Error
from brickwork.web import catalogue_jobs, views
from tests.app4 import app4, pair  # noqa: F401


@pytest.fixture(autouse=True)
def in_process(monkeypatch):
    """The heavy steps run here, so the fakes on `cli` are seen."""
    monkeypatch.setattr(catalogue_jobs, 'STEP_RUNNER', lambda step, request, **_: build_child.perform(step, request))


def test_startup_starts_worker_when_index_is_missing(app4, pair, monkeypatch):
    ps._looked.clear()
    with closing(connect(pair)) as db:
        assert not drainer.pending(db)
    assert not ps.index_path(pair).exists()
    assert ps.due(pair) is True
    monkeypatch.setenv('BW_EMBEDDED_WORKER', '1')
    monkeypatch.setattr(drainer, 'queue_startup_work', lambda path: None)
    started = []
    monkeypatch.setattr(drainer, 'spawn', started.append)
    with app4.app_context():
        views.bw_resume_imports(app4)
    assert len(started) == 1


def test_startup_skips_worker_when_index_is_up_to_date(app4, pair, monkeypatch):
    ps._looked.clear()
    assert ps.refresh_if_due(pair) is True
    assert ps.due(pair) is False
    with closing(connect(pair)) as db:
        assert not drainer.pending(db)
    monkeypatch.setenv('BW_EMBEDDED_WORKER', '1')
    monkeypatch.setattr(drainer, 'queue_startup_work', lambda path: None)
    started = []
    monkeypatch.setattr(drainer, 'spawn', started.append)
    with app4.app_context():
        views.bw_resume_imports(app4)
    assert started == []


def test_drainer_start_runs_again_when_index_becomes_due(app4, pair, monkeypatch):
    ps._looked.clear()
    assert ps.refresh_if_due(pair) is True
    assert ps.due(pair) is False
    monkeypatch.setenv('BW_EMBEDDED_WORKER', '1')
    monkeypatch.setattr(drainer.source_ops, 'register_handlers', lambda: None)
    calls = []

    def fake_loop(path, sleep, *, stop=None, run=None):
        calls.append(len(calls) + 1)
        if len(calls) == 1:
            ps.index_path(path).unlink()
        else:
            ps.refresh_if_due(path)

    monkeypatch.setattr(drainer, 'loop', fake_loop)
    assert drainer.start(app4, pair, fallback=lambda fn: fn()) is True
    assert calls == [1, 2]
    assert not app4.extensions['bw_import_worker_active']


@pytest.mark.parametrize('kind', ('first', 'redownload', 'rebuild', 'ldraw', 'setup3d', 'reconcile', 'lists'))
@pytest.mark.parametrize('outcome', ('done', 'failed'))
def test_catalogue_jobs_wake_drainer_only_for_wakes_kinds(tmp_path, monkeypatch, kind, outcome):
    assert set(catalogue_jobs.WAKES) == {'first', 'redownload', 'rebuild', 'ldraw', 'setup3d'}
    paths = Paths(tmp_path)
    app = flask.Flask(__name__)
    woken = []
    monkeypatch.setattr(catalogue_jobs, '_wake_drainer', woken.append)
    monkeypatch.setattr(cli, 'app_version', lambda: 'test')

    def result(value):
        def fn(*args, **kwargs):
            if outcome == 'failed':
                raise Store4Error('boom')
            return value
        return fn

    monkeypatch.setattr(cli, 'download', result(dict(downloaded=True, files=1)))
    monkeypatch.setattr(cli, 'pick_source', lambda *args, **kwargs: None)
    monkeypatch.setattr(cli, 'build', result(dict(counts=dict(items=1))))
    monkeypatch.setattr(cli, 'do_rebuild', result(dict(build=dict(counts=dict(items=1)), moved_aside=None, reconcile=None)))
    monkeypatch.setattr(cli, 'import_bricklink', result(dict(counts=dict(rows=1), files=[])))
    monkeypatch.setattr(catalogue_jobs.admin, 'ensure_collection', result(None))
    monkeypatch.setattr(catalogue_jobs, '_reconcile', result(dict(changes={})))
    monkeypatch.setattr(catalogue_jobs, '_ldraw', result(dict(release='2026-11', downloaded=True)))
    monkeypatch.setattr(catalogue_jobs, '_ldraw_optional', lambda *args, **kwargs: dict(release='2026-11', downloaded=True))
    monkeypatch.setattr(catalogue_jobs, '_setup3d', result(dict(models=dict(queued=0, converted=0))))

    state = dict(kind=kind, state='running', pid=os.getpid(), started_at='2026-12-01T00:00:00Z', finished_at=None,
                 step=0, folder=None, error=None, result=None)
    if kind in ('first', 'redownload'):
        state['ldraw_step'] = True
    if kind == 'setup3d':
        state['plan'] = []
    directory = paths.lists / '2026-12-01' if kind == 'lists' else None
    finished = catalogue_jobs._run(paths, state, directory, app=app)
    assert finished['state'] == outcome
    assert woken == ([app] if kind in catalogue_jobs.WAKES else [])
