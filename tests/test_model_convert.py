"""#1168 slice 6 part A: the `convert` step (LDraw-to-GLB child conversion, limits, dedup)."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import inspect
import json
import logging
import os
from pathlib import Path
import resource
import runpy
import shutil
import signal
import sqlite3
import subprocess
import sys
import time

import pytest

from brickwork import ldraw3d
import brickwork.ldraw3d.__main__ as ldraw3d_main
from brickwork.ldraw3d import write as ldraw_write
from brickwork.core import drainer, instruction_thumbnails, model_convert, model_convert_child, model_fetch, models3d, omr_list, omr_source, part_shape, pipeline
from brickwork.core.media import media_root
from brickwork.core.transaction import transaction
from brickwork.store4 import omr
from tests.api2 import secret, stored_token, v2, write  # noqa: F401
from tests.app4 import Coll, app4, coll, pair  # noqa: F401
from tests.model3d_helpers import add_model

NUMBER = '1000-1'
RELEASE = '2025-01'
FIXTURE_LDRAW = Path(__file__).resolve().parent / 'fixtures' / 'model3d' / 'ldraw'


@pytest.fixture
def db(coll):
    return coll.db


def _set(db, number=NUMBER):
    c = Coll(db)
    return c.project(c.item('sets', number))


def _install_library(pair, release=RELEASE):
    release_dir = pair.parent / 'catalogue-src' / 'ldraw' / release
    release_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(FIXTURE_LDRAW, release_dir / 'ldraw')
    (release_dir / 'manifest.json').write_text(
        json.dumps({'release': release, 'downloaded_at': '2025-01-01T00:00:00+00:00'}),
        encoding='utf-8',
    )
    return release_dir / 'ldraw'


def _queue(db, model_id, batch=None):
    with transaction(db):
        return model_convert.queue(db, model_id, batch=batch)


def _run(db, job):
    status = pipeline.Pipeline(db).run(job)
    [step] = status['steps']
    return status, step


def test_pending_model_converts_to_ready(db, pair):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    job = _queue(db, model['id'])
    status, step = _run(db, job)
    assert status['state'] == 'done'
    assert step['state'] == 'done'

    updated = models3d.get(db, model['id'])
    assert updated['state'] == 'ready'
    assert updated['glb_path'] == f"data/models/{model['id']}.glb"
    assert isinstance(updated['triangles'], int) and updated['triangles'] > 0
    assert str(updated['converter_version']) == str(ldraw3d.CONVERTER_VERSION)
    assert updated['library_version'] == RELEASE
    assert updated['converted_at'] is not None

    models_dir = Path(media_root(db)) / 'data' / 'models'
    assert {p.name for p in models_dir.iterdir()} == {
        f"{model['id']}.mpd",
        f"{model['id']}.glb",
        f"{model['id']}.glb.gz",
        f"{model['id']}.bw.json",
        f".{model['id']}.lock",
    }


def test_broken_model_fails_without_output_files(db, pair):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    (Path(media_root(db)) / model['source_path']).write_text(
        '0 FILE a.ldr\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 a.ldr\n',
        encoding='utf-8',
    )
    job = _queue(db, model['id'])
    status, step = _run(db, job)
    assert status['state'] == 'failed'
    assert step['state'] == 'failed'
    assert step['error_code'] == 'invalid_reply'
    assert step['error']
    assert models3d.get(db, model['id'])['state'] == 'failed'

    models_dir = Path(media_root(db)) / 'data' / 'models'
    assert [p.name for p in models_dir.iterdir()] == [f"{model['id']}.mpd"]


def test_missing_library_waits_for_budget(db):
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    job = _queue(db, model['id'])
    before = datetime.now(timezone.utc)
    status, step = _run(db, job)
    after = datetime.now(timezone.utc)

    assert status['state'] == 'waiting_for_budget'
    assert step['state'] == 'waiting_for_budget'
    assert step['error'] == 'Waiting for the LDraw parts library'
    assert step['error_code'] is None
    retry_at = datetime.fromisoformat(step['retry_at'].replace('Z', '+00:00'))
    assert timedelta(minutes=9, seconds=30) <= retry_at - before
    assert retry_at - after <= timedelta(minutes=10, seconds=30)
    assert models3d.get(db, model['id'])['state'] == 'pending'


def test_timeout_fails_without_partial_files(db, pair, monkeypatch):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    monkeypatch.setattr(model_convert, 'TIMEOUT', 0.001)
    job = _queue(db, model['id'])
    status, step = _run(db, job)
    assert status['state'] == 'failed'
    assert step['state'] == 'failed'
    assert step['error_code'] == 'invalid_reply'
    assert step['error'] == 'The 3D model conversion timed out'
    assert models3d.get(db, model['id'])['state'] == 'failed'

    models_dir = Path(media_root(db)) / 'data' / 'models'
    assert [p.name for p in models_dir.iterdir()] == [f"{model['id']}.mpd"]


def test_converter_and_thumbnail_child_limits(monkeypatch):
    sig = inspect.signature(instruction_thumbnails.limit_child)
    assert sig.parameters['memory'].default == instruction_thumbnails.MEMORY_LIMIT
    assert sig.parameters['cpu'].default == instruction_thumbnails.CPU_LIMIT

    calls = []
    alarms = []
    with monkeypatch.context() as mp:
        mp.setattr(signal, 'alarm', alarms.append)
        mp.setattr(instruction_thumbnails, 'limit_child', lambda **kw: calls.append(kw))
        mp.setattr(ldraw3d_main, 'main', lambda argv: 0)
        mp.setattr(sys, 'argv', ['model_convert_child', 'm.mpd', 'lib', 'out', '1'])
        with pytest.raises(SystemExit) as convert_exit:
            runpy.run_module('brickwork.core.model_convert_child', run_name='__main__')
    assert convert_exit.value.code == 0
    assert calls == [{'memory': ldraw3d.MEMORY_LIMIT, 'cpu': ldraw3d.CPU_LIMIT}]
    assert alarms == [model_convert_child.WALL_LIMIT]
    assert model_convert.TIMEOUT < model_convert_child.WALL_LIMIT <= model_convert.TIMEOUT + 60

    rlimits = []
    monkeypatch.setattr(resource, 'setrlimit', lambda kind, limits: rlimits.append((kind, limits)))
    monkeypatch.setattr(sys, 'argv', ['instruction_thumbnails', 'missing.pdf', 'out.png'])
    with pytest.raises(SystemExit) as thumb_exit:
        runpy.run_module('brickwork.core.instruction_thumbnails', run_name='__main__')
    assert thumb_exit.value.code == 1
    assert rlimits == [
        (resource.RLIMIT_AS, (instruction_thumbnails.MEMORY_LIMIT, instruction_thumbnails.MEMORY_LIMIT)),
        (resource.RLIMIT_CPU, (instruction_thumbnails.CPU_LIMIT, instruction_thumbnails.CPU_LIMIT)),
    ]


def test_duplicate_queue_for_live_job_queues_nothing(db):
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    first = _queue(db, model['id'])
    assert first is not None
    before = db.execute('SELECT count(*) FROM main.job').fetchone()[0]
    second = _queue(db, model['id'])
    after = db.execute('SELECT count(*) FROM main.job').fetchone()[0]
    assert second is None
    assert after == before


OMR_MODEL_URL = 'https://library.ldraw.org/media/omr_models/123/10294-1.mpd'
OMR_MODEL_BYTES = (
    b'0 Titanic\n0 Name: 10294-1.mpd\n0 Author: Jane Doe [jdoe]\n'
    b'0 !LICENSE Redistributable under CCAL version 2.0 : see CAreadme.txt\n'
    b'1 16 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n'
)
OMR_LIST = (
    ','.join(omr.LIST_HEADER) + '\n'
    f'{NUMBER},"A set","Main Model",{OMR_MODEL_URL}?v=1758937603,false,false,false\n'
).encode()


class _FakeOmr:
    def __init__(self, replies):
        self.replies = dict(replies)

    def fetch_list(self, url, limit, *, etag=None, last_modified=None):
        return {'body': self.fetch(url, limit), 'etag': None, 'last_modified': None}

    def fetch(self, url, limit):
        reply = self.replies[url]
        if len(reply) > limit:
            raise ValueError('Response exceeds the download limit')
        return reply


def _adapter(monkeypatch, replies):
    fake = _FakeOmr(replies)
    omr_list.reset()
    monkeypatch.setattr(omr, 'MIN_ROWS', 1)
    monkeypatch.setattr(omr_source, 'ADAPTER', fake)
    monkeypatch.setattr(model_fetch, '_LAST_REQUEST', {})
    monkeypatch.setattr(model_fetch, 'sleep', lambda _: None)
    return fake


def _convert_jobs(db, model_id):
    return db.execute(
        "SELECT j.id, j.state, j.payload FROM main.job j "
        "JOIN main.job_step s ON s.job_id=j.id "
        "WHERE j.kind=? AND json_valid(j.payload) AND json_extract(j.payload, '$.model')=? AND s.name=? "
        "ORDER BY j.id",
        (pipeline.KIND, model_id, model_convert.STEP),
    ).fetchall()


def test_startup_requeues_missing_glb_only_once(db, pair, monkeypatch):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(
            db,
            item_id,
            state='ready',
            fixture='model3d',
            converter_version=ldraw3d.CONVERTER_VERSION,
            library_version=RELEASE,
        )
    (Path(media_root(db)) / model['glb_path']).unlink()

    monkeypatch.setattr(drainer.reconcile_job, 'queue_if_due', lambda *_args, **_kwargs: None)
    drainer.queue_startup_work(pair)
    jobs = _convert_jobs(db, model['id'])
    assert len(jobs) == 1
    assert jobs[0]['state'] == 'queued'
    assert drainer.pending(db)                       # what the web app's start asks before it starts the worker

    drainer.queue_startup_work(pair)
    assert len(_convert_jobs(db, model['id'])) == 1


def test_startup_requeues_stale_versions_only(db, pair):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        ready_current = add_model(
            db, item_id, state='ready', position=0,
            converter_version=ldraw3d.CONVERTER_VERSION, library_version=RELEASE,
        )
        ready_old_conv = add_model(
            db, item_id, state='ready', position=1,
            converter_version='0', library_version=RELEASE,
        )
        ready_old_lib = add_model(
            db, item_id, state='ready', position=2,
            converter_version=ldraw3d.CONVERTER_VERSION, library_version='2024-01',
        )
        failed_current = add_model(
            db, item_id, state='failed', position=3,
            converter_version=ldraw3d.CONVERTER_VERSION, library_version=RELEASE,
        )
        failed_old_conv = add_model(
            db, item_id, state='failed', position=4,
            converter_version='0', library_version=RELEASE,
        )
        failed_old_lib = add_model(
            db, item_id, state='failed', position=5,
            converter_version=ldraw3d.CONVERTER_VERSION, library_version='2024-01',
        )

    assert drainer.queue_startup_work(pair) is not None
    assert _convert_jobs(db, ready_current['id']) == []
    assert len(_convert_jobs(db, ready_old_conv['id'])) == 1
    assert len(_convert_jobs(db, ready_old_lib['id'])) == 1
    assert _convert_jobs(db, failed_current['id']) == []
    assert len(_convert_jobs(db, failed_old_conv['id'])) == 1
    assert len(_convert_jobs(db, failed_old_lib['id'])) == 1


def test_queue_stale_skips_failed_without_source_path(db, pair):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        no_source = add_model(
            db, item_id, state='failed', position=0, source_path=None,
            converter_version='0', library_version='2024-01',
        )
    assert model_convert.queue_stale(db) == 0
    assert _convert_jobs(db, no_source['id']) == []

    with transaction(db):
        with_source = add_model(
            db, item_id, state='failed', position=1, fixture='model3d',
            converter_version='0', library_version='2024-01',
        )
    assert model_convert.queue_stale(db) == 1
    assert _convert_jobs(db, no_source['id']) == []
    assert len(_convert_jobs(db, with_source['id'])) == 1


def test_retry_route_requeues_failed_convert_job(db, pair, v2):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    source_file = Path(media_root(db)) / model['source_path']
    source_file.write_text('0 FILE a.ldr\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 a.ldr\n', encoding='utf-8')
    job = _queue(db, model['id'])
    status, step = _run(db, job)
    assert status['state'] == 'failed'
    assert step['state'] == 'failed'
    assert models3d.get(db, model['id'])['state'] == 'failed'

    retried = write(v2, f'/jobs/{job}/retry', body={'step': 'convert'}, key='retry-convert')
    assert retried.status_code == 202, retried.text
    assert retried.headers['Location'] == f'/api/v2/jobs/{job}'
    assert retried.json['data']['state'] == 'queued'
    assert retried.json['data']['steps'][0]['state'] == 'queued'
    status = pipeline.Pipeline(db).status(job)
    assert status['state'] == 'queued'
    assert status['steps'][0]['state'] == 'queued'

    shutil.copyfile(FIXTURE_LDRAW.parent / 'fixture.mpd', source_file)
    status, step = _run(db, job)
    assert status['state'] == 'done'
    assert step['state'] == 'done'
    assert models3d.get(db, model['id'])['state'] == 'ready'


def test_omr_download_queues_convert_in_omr_batch(db, monkeypatch):
    _adapter(monkeypatch, {omr.LIST_URL: OMR_LIST, OMR_MODEL_URL: OMR_MODEL_BYTES})
    item_id = _set(db)
    with transaction(db):
        [omr_job] = model_fetch.queue(db, [item_id], download=True, batch='bulk-1', via='app')
    status, step = _run(db, omr_job)
    assert status['state'] == 'done'
    assert step['state'] == 'done'

    [row] = models3d.for_item(db, item_id)
    assert row['state'] == 'pending'
    [conv] = _convert_jobs(db, row['id'])
    assert conv['state'] == 'queued'
    assert json.loads(conv['payload'])['batch'] == 'bulk-1'


def test_omr_download_without_batch_uses_models_batch(db, monkeypatch):
    _adapter(monkeypatch, {omr.LIST_URL: OMR_LIST, OMR_MODEL_URL: OMR_MODEL_BYTES})
    item_id = _set(db)
    with transaction(db):
        [omr_job] = model_fetch.queue(db, [item_id], download=True, batch=None, via='app')
    status, step = _run(db, omr_job)
    assert status['state'] == 'done'
    assert step['state'] == 'done'

    [row] = models3d.for_item(db, item_id)
    assert row['state'] == 'pending'
    [conv] = _convert_jobs(db, row['id'])
    assert conv['state'] == 'queued'
    batch = json.loads(conv['payload']).get('batch')
    assert isinstance(batch, str) and batch.startswith('models-')


def test_broken_model_step_error_carries_and_logs_child_first_line(db, pair, monkeypatch, caplog):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    (Path(media_root(db)) / model['source_path']).write_text(
        '0 FILE a.ldr\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 a.ldr\n',
        encoding='utf-8',
    )
    captured = []
    real_run = subprocess.run

    def _recording_run(*args, **kwargs):
        proc = real_run(*args, **kwargs)
        captured.append(proc)
        return proc

    monkeypatch.setattr(model_convert.subprocess, 'run', _recording_run)
    job = _queue(db, model['id'])
    with caplog.at_level(logging.WARNING, logger='brickwork.core.model_convert'):
        status, step = _run(db, job)

    assert status['state'] == 'failed'
    assert step['state'] == 'failed'
    assert len(captured) == 1
    stderr_lines = [line.strip() for line in captured[0].stderr.decode('utf-8', errors='replace').splitlines() if line.strip()]
    assert stderr_lines
    expected = stderr_lines[0][:model_convert.ERROR_LIMIT]
    assert step['error'] == expected
    assert step['error'] != model_convert.FAILED_MESSAGE
    assert expected in caplog.text


def test_long_child_stderr_line_is_cut_to_error_limit(db, pair, monkeypatch, caplog):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    long_line = 'x' * (model_convert.ERROR_LIMIT + 50)
    monkeypatch.setattr(
        model_convert.subprocess,
        'run',
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0],
            1,
            stdout=b'',
            stderr=f'\n  \n  {long_line}  \nsecond line\n'.encode('utf-8'),
        ),
    )
    job = _queue(db, model['id'])
    with caplog.at_level(logging.WARNING, logger='brickwork.core.model_convert'):
        status, step = _run(db, job)

    assert status['state'] == 'failed'
    assert step['state'] == 'failed'
    assert step['error'] == 'x' * model_convert.ERROR_LIMIT
    assert len(step['error']) == model_convert.ERROR_LIMIT
    assert step['error'] in caplog.text
    assert model_convert._first_line(b'  \n\t\n') == ''
    assert model_convert._first_line(None) == ''


def test_failed_reconvert_of_ready_model_keeps_its_old_versions(db, pair):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(
            db,
            item_id,
            state='ready',
            fixture='model3d',
            converter_version='0',
            library_version='2024-01',
        )
    original_converted_at = model['converted_at']
    (Path(media_root(db)) / model['source_path']).write_text(
        '0 FILE a.ldr\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 a.ldr\n',
        encoding='utf-8',
    )

    assert model_convert.queue_stale(db) == 1
    [conv] = _convert_jobs(db, model['id'])
    status, step = _run(db, conv['id'])
    assert status['state'] == 'failed'
    assert step['state'] == 'failed'

    updated = models3d.get(db, model['id'])
    assert updated['state'] == 'ready'
    assert updated['converted_at'] == original_converted_at
    assert str(updated['converter_version']) == '0'
    assert updated['library_version'] == '2024-01'
    assert model_convert.queue_stale(db) == 1

    with transaction(db):
        pending = add_model(db, item_id, state='pending', position=1)
    with pytest.raises(ValueError), transaction(db):
        models3d.set_ready_versions(db, pending['id'], converter_version=ldraw3d.CONVERTER_VERSION, library_version=RELEASE)


def test_failed_reconvert_of_ready_model_keeps_live_files(db, pair, monkeypatch):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(
            db,
            item_id,
            state='ready',
            fixture='model3d',
            converter_version='0',
            library_version=RELEASE,
        )
    monkeypatch.setattr(models3d, 'set_ready', lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError('boom')))
    job = _queue(db, model['id'])
    status, step = _run(db, job)

    assert status['state'] == 'failed'
    assert step['state'] == 'failed'
    assert models3d.get(db, model['id'])['state'] == 'ready'
    models_dir = Path(media_root(db)) / 'data' / 'models'
    assert {p.name for p in models_dir.iterdir()} == {
        f"{model['id']}.mpd",
        f"{model['id']}.glb",
        f"{model['id']}.glb.gz",
        f"{model['id']}.bw.json",
        f".{model['id']}.lock",
    }


def test_a_timed_out_reconvert_of_ready_model_keeps_its_old_versions_and_is_queued_again(db, pair, monkeypatch):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(
            db,
            item_id,
            state='ready',
            fixture='model3d',
            converter_version='0',
            library_version=RELEASE,
        )
    monkeypatch.setattr(model_convert, 'TIMEOUT', 0.001)
    job = _queue(db, model['id'])
    status, step = _run(db, job)

    assert status['state'] == 'failed'
    assert step['state'] == 'failed'
    assert step['error'] == 'The 3D model conversion timed out'
    updated = models3d.get(db, model['id'])
    assert updated['state'] == 'ready'
    assert str(updated['converter_version']) == '0'
    assert updated['library_version'] == RELEASE
    assert model_convert.queue_stale(db) == 1


@pytest.mark.parametrize(
    ('target', 'attr', 'error_factory'),
    [
        (os, 'replace', lambda: OSError('No space left on device')),
        (models3d, 'set_ready', lambda: sqlite3.OperationalError('database is locked')),
    ],
)
def test_storage_errors_wait_for_budget_then_fail_after_three_attempts(db, pair, monkeypatch, target, attr, error_factory):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')

    def _fail(*_args, **_kwargs):
        raise error_factory()

    monkeypatch.setattr(target, attr, _fail)
    job = _queue(db, model['id'])
    before = datetime.now(timezone.utc)
    status, step = _run(db, job)
    after = datetime.now(timezone.utc)

    assert status['state'] == 'waiting_for_budget'
    assert step['state'] == 'waiting_for_budget'
    assert step['error'] == 'The 3D model could not be saved yet'
    assert step['error_code'] is None
    retry_at = datetime.fromisoformat(step['retry_at'].replace('Z', '+00:00'))
    assert timedelta(minutes=9, seconds=30) <= retry_at - before
    assert retry_at - after <= timedelta(minutes=10, seconds=30)
    assert models3d.get(db, model['id'])['state'] == 'pending'

    payload = json.dumps({'model': model['id']})
    for attempts in (0, 1, 2):
        state, message, code, retry = model_convert.run_step(db, {'payload': payload, 'attempts': attempts})
        assert state == 'waiting_for_budget'
        assert message == 'The 3D model could not be saved yet'
        assert code is None
        assert retry is not None
        assert models3d.get(db, model['id'])['state'] == 'pending'

    state, message, code, retry = model_convert.run_step(db, {'payload': payload, 'attempts': 3})
    assert state == 'failed'
    assert message == str(error_factory())
    assert code == 'invalid_reply'
    assert retry is None
    assert models3d.get(db, model['id'])['state'] == 'failed'


def test_a_ready_model_that_cannot_be_saved_three_times_is_tried_again_at_the_next_start(db, pair, monkeypatch):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='ready', fixture='model3d', converter_version=0, library_version=RELEASE)

    def refuse(*_args, **_kwargs):
        raise OSError('No space left on device')

    monkeypatch.setattr(model_convert.tempfile, 'mkdtemp', refuse)
    job = {'payload': json.dumps({'steps': ['convert'], 'model': model['id']}), 'attempts': 3}
    assert model_convert.run_step(db, job)[0] == 'failed'
    row = models3d.get(db, model['id'])
    assert (row['state'], str(row['converter_version'])) == ('ready', '0')
    assert model_convert.queue_stale(db) == 1


def _make_due(db, job):
    past = '2000-01-01T00:00:00.000Z'
    with transaction(db):
        db.execute('UPDATE main.job SET retry_at=? WHERE id=?', (past, job))
        db.execute('UPDATE main.job_step SET retry_at=? WHERE job_id=?', (past, job))


def test_waits_for_the_parts_library_are_not_tries(db, pair, monkeypatch):
    """#1497: waiting for the LDraw parts library leaves the try count alone, so a later disk error still gets its three tries."""
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    job = _queue(db, model['id'])
    for _ in range(model_convert.MAX_ATTEMPTS + 1):
        status, step = _run(db, job)
        assert (status['state'], step['error']) == ('waiting_for_budget', model_convert.MISSING_LIBRARY_MESSAGE)
        assert status['attempts'] == 0
        _make_due(db, job)

    _install_library(pair)

    def refuse(*_args, **_kwargs):
        raise OSError('No space left on device')

    monkeypatch.setattr(model_convert.os, 'replace', refuse)
    status, step = _run(db, job)
    assert (status['state'], step['error']) == ('waiting_for_budget', model_convert.SAVE_WAIT_MESSAGE)
    assert status['attempts'] == 1
    assert models3d.get(db, model['id'])['state'] == 'pending'


def test_an_interrupted_wait_for_the_parts_library_is_not_a_try(db, pair, monkeypatch):
    """#1497 review: the claim decides before it counts, so a run cut short on its way to the library wait keeps no try on disk."""
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    job = _queue(db, model['id'])
    in_flight = []
    real_step = model_convert.run_step

    def killed(conn, snapshot):
        in_flight.append(conn.execute('SELECT attempts FROM main.job WHERE id=?', (job,)).fetchone()[0])
        raise KeyboardInterrupt

    monkeypatch.setattr(model_convert, 'run_step', killed)
    with pytest.raises(KeyboardInterrupt):
        pipeline.Pipeline(db).run(job)
    assert in_flight == [0]                                         # what a kill at this point leaves in the database
    status = pipeline.Pipeline(db).status(job)
    assert (status['state'], status['attempts']) == ('queued', 0)

    monkeypatch.setattr(model_convert, 'run_step', real_step)
    status, step = _run(db, job)
    assert (status['state'], step['error'], status['attempts']) == ('waiting_for_budget', model_convert.MISSING_LIBRARY_MESSAGE, 0)

    _install_library(pair)
    _make_due(db, job)

    def refuse(*_args, **_kwargs):
        raise OSError('No space left on device')

    monkeypatch.setattr(model_convert.os, 'replace', refuse)
    status, step = _run(db, job)
    assert (status['state'], step['error'], status['attempts']) == ('waiting_for_budget', model_convert.SAVE_WAIT_MESSAGE, 1)


def test_a_library_that_comes_after_the_claim_makes_the_run_a_try(db, pair, monkeypatch):
    """#1497 review: the claim saw no library and did not count; the step finds one and converts, so it counts the try then."""
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    job = _queue(db, model['id'])
    _install_library(pair)
    monkeypatch.setattr(model_convert, 'waits_for_library', lambda _db: True)    # the library was missing at the claim

    def refuse(*_args, **_kwargs):
        raise OSError('No space left on device')

    monkeypatch.setattr(model_convert.os, 'replace', refuse)
    for tries in range(1, model_convert.MAX_ATTEMPTS):
        status, step = _run(db, job)
        assert (status['state'], step['error'], status['attempts']) == ('waiting_for_budget', model_convert.SAVE_WAIT_MESSAGE, tries)
        _make_due(db, job)
    status, step = _run(db, job)
    assert (status['state'], status['attempts']) == ('failed', model_convert.MAX_ATTEMPTS)


def test_a_library_gone_after_the_claim_leaves_the_wait_uncounted(db, pair, monkeypatch):
    """#1497 review: the claim saw a library and counted; the step finds none and waits, so the count is undone with the wait."""
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    job = _queue(db, model['id'])
    monkeypatch.setattr(model_convert, 'waits_for_library', lambda _db: False)   # the library was there at the claim
    status, step = _run(db, job)
    assert (status['state'], step['error'], status['attempts']) == ('waiting_for_budget', model_convert.MISSING_LIBRARY_MESSAGE, 0)


def test_a_claim_with_no_step_to_run_is_not_a_try(db, pair):
    """#1497 review: a run cut off after the wait was saved but before `_finish` leaves the step waiting; the next claim runs no step, so it counts nothing."""
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    job = _queue(db, model['id'])
    status, step = _run(db, job)
    assert (step['state'], status['attempts']) == ('waiting_for_budget', 0)
    with transaction(db):                                           # the job as the cut-off run left it: its step waits ahead
        db.execute("UPDATE main.job SET state='queued', retry_at=NULL WHERE id=?", (job,))
    _install_library(pair)
    status = pipeline.Pipeline(db).run(job)
    assert (status['state'], status['attempts']) == ('waiting_for_budget', 0)


def test_only_a_library_wait_gives_the_try_back(db, pair, monkeypatch):
    """#1497 review: the undo needs the wait itself; a failure that carries the same words keeps its try."""
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    job = _queue(db, model['id'])
    monkeypatch.setattr(model_convert, 'run_step',
                        lambda *_args: ('failed', model_convert.MISSING_LIBRARY_MESSAGE, 'invalid_reply', None))
    status, step = _run(db, job)
    assert (step['state'], status['attempts']) == ('failed', 1)


def test_a_cancelled_conversion_batch_is_not_queued_again_at_start(db, pair, monkeypatch):
    """#1499: a conversion cancelled in Jobs stays cancelled at the next start; the explicit setup step and Retry queue it again."""
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        pending = add_model(db, item_id, state='pending', fixture='model3d', position=0)
        outdated = add_model(db, item_id, state='ready', fixture='model3d', position=1, converter_version='0', library_version=RELEASE)
    batch = pipeline.new_batch('models')
    jobs = [_queue(db, pending['id'], batch=batch), _queue(db, outdated['id'], batch=batch)]
    assert pipeline.cancel_batch(db, batch) == 2

    monkeypatch.setattr(drainer.reconcile_job, 'queue_if_due', lambda *_args, **_kwargs: None)
    drainer.queue_startup_work(pair)
    assert [j['id'] for j in _convert_jobs(db, pending['id'])] == [jobs[0]]
    assert [j['id'] for j in _convert_jobs(db, outdated['id'])] == [jobs[1]]
    assert model_convert.queue_stale(db) == 0

    pipeline.Pipeline(db).queue_retry(jobs[1])                      # Retry: the job is no longer cancelled, and runs
    assert model_convert.queue_stale(db, include_cancelled=True) == 1   # Set up 3D models' step queues the rest
    assert len(_convert_jobs(db, pending['id'])) == 2
    assert [j['id'] for j in _convert_jobs(db, outdated['id'])] == [jobs[1]]


def _cancel_blocked(conn):
    """A second connection cannot start a write (a Cancel's BEGIN IMMEDIATE) while `conn` holds the write lock."""
    other = sqlite3.connect(conn.execute('PRAGMA database_list').fetchone()[2], timeout=0)
    try:
        other.execute('BEGIN IMMEDIATE')
    except sqlite3.OperationalError as error:
        return 'locked' in str(error)
    else:
        other.rollback()
        return False
    finally:
        other.close()


def test_queue_stale_reads_the_cancels_in_its_write_transaction(db, pair, monkeypatch):
    """#1499 review: a Cancel between the read of the cancels and the queueing cannot slip through: both run in one transaction."""
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        add_model(db, item_id, state='pending', fixture='model3d')
    seen = []
    real = pipeline.cancelled_last

    def spy(conn, *args, **kwargs):
        result = real(conn, *args, **kwargs)
        seen.append(_cancel_blocked(conn))                          # a Cancel from another connection right after the read
        return result

    monkeypatch.setattr(model_convert.pipeline, 'cancelled_last', spy)
    assert model_convert.queue_stale(db) == 1
    assert seen == [True]


def test_a_retried_older_conversion_wins_over_a_newer_cancel(db, pair):
    """#1499 review: Retry puts an older job back in place, so the latest job is the one changed last, not the highest id."""
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='ready', fixture='model3d', converter_version='0', library_version=RELEASE)
    older = _queue(db, model['id'])
    with transaction(db):
        db.execute("UPDATE main.job SET state='failed', error='The 3D model could not be converted', updated_at=? WHERE id=?",
                   ('2000-01-01T00:00:00.000Z', older))
        db.execute("UPDATE main.job_step SET state='failed', updated_at='2000-01-01T00:00:00.000Z' WHERE job_id=?", (older,))
    batch = pipeline.new_batch('models')
    newer = _queue(db, model['id'], batch=batch)
    assert pipeline.cancel_batch(db, batch) == 1
    assert model['id'] in pipeline.cancelled_last(db, model_convert.STEP, model_convert._MODEL_SQL)

    pipeline.Pipeline(db).queue_retry(older)
    assert model['id'] not in pipeline.cancelled_last(db, model_convert.STEP, model_convert._MODEL_SQL)
    with transaction(db):                                           # the same millisecond: the step that is not cancelled wins
        db.execute("UPDATE main.job_step SET updated_at='2001-01-01T00:00:00.000Z' WHERE job_id IN (?, ?)", (older, newer))
    assert model['id'] not in pipeline.cancelled_last(db, model_convert.STEP, model_convert._MODEL_SQL)
    with transaction(db):                                           # the retried job failed again: the model is still outdated
        db.execute("UPDATE main.job SET state='failed', error='The 3D model could not be converted' WHERE id=?", (older,))
    assert model_convert.queue_stale(db) == 1
    assert [j['id'] for j in _convert_jobs(db, model['id'])][:2] == [older, newer]


def test_a_set_waits_while_another_conversion_runs_and_that_is_no_try(db, pair):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    job = _queue(db, model['id'])
    with model_convert.conversion_lock(media_root(db)) as ours:
        assert ours
        for _ in range(model_convert.MAX_ATTEMPTS + 2):
            before = datetime.now(timezone.utc)
            status, step = _run(db, job)
            retry_at = datetime.fromisoformat(step['retry_at'].replace('Z', '+00:00'))
            assert (status['state'], step['error'], step['error_code']) == ('waiting_for_budget', model_convert.BUSY_MESSAGE, None)
            assert status['attempts'] == 0 and retry_at - before < timedelta(seconds=30)
            _make_due(db, job)
    status, step = _run(db, job)
    assert (status['state'], status['attempts']) == ('done', 1)


def test_child_exit_75_waits_then_fails_with_its_text(db, pair, monkeypatch):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    monkeypatch.setattr(
        model_convert.subprocess,
        'run',
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], ldraw3d_main.PASSING_ERROR, stdout=b'', stderr=b'OSError: No space left on device\nmore\n'
        ),
    )
    job = _queue(db, model['id'])
    for tries in range(1, model_convert.MAX_ATTEMPTS):
        status, step = _run(db, job)
        assert (status['state'], step['error'], status['attempts']) == ('waiting_for_budget', model_convert.SAVE_WAIT_MESSAGE, tries)
        assert step['error_code'] is None
        assert models3d.get(db, model['id'])['state'] == 'pending'
        _make_due(db, job)
    status, step = _run(db, job)
    assert (status['state'], step['error'], step['error_code'], status['attempts']) == (
        'failed', 'OSError: No space left on device', 'invalid_reply', model_convert.MAX_ATTEMPTS
    )
    assert models3d.get(db, model['id'])['state'] == 'failed'


def test_a_lock_file_that_cannot_be_opened_is_a_save_wait(db, pair):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    (Path(media_root(db)) / model_convert.CONVERT_LOCK).mkdir(parents=True)
    status, step = _run(db, _queue(db, model['id']))
    assert (status['state'], step['error']) == ('waiting_for_budget', model_convert.SAVE_WAIT_MESSAGE)


def test_a_lock_that_cannot_be_opened_on_every_try_fails_with_library_version(db, pair):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    (Path(media_root(db)) / model_convert.CONVERT_LOCK).mkdir(parents=True)
    job = _queue(db, model['id'])
    for tries in range(1, model_convert.MAX_ATTEMPTS):
        status, step = _run(db, job)
        assert (status['state'], step['error'], status['attempts']) == ('waiting_for_budget', model_convert.SAVE_WAIT_MESSAGE, tries)
        _make_due(db, job)
    status, step = _run(db, job)
    assert (status['state'], status['attempts']) == ('failed', model_convert.MAX_ATTEMPTS)
    updated = models3d.get(db, model['id'])
    assert updated['state'] == 'failed'
    assert str(updated['converter_version']) == str(ldraw3d.CONVERTER_VERSION)
    assert updated['library_version'] == RELEASE
    assert model_convert.queue_stale(db) == 0


def test_run_child_and_callers_pass_the_conversion_lock(db, pair, monkeypatch, tmp_path):
    seen = []
    locked = []
    real_run = subprocess.run
    real_lock = model_convert.conversion_lock

    def recording_run(*args, **kwargs):
        seen.append(kwargs.get('pass_fds'))
        return real_run(*args, **kwargs)

    @contextmanager
    def recording_lock(root):
        with real_lock(root) as lock:
            locked.append(lock.fileno() if lock is not None else None)
            yield lock

    with model_convert.conversion_lock(tmp_path) as lock:
        assert lock is not None
        monkeypatch.setattr(
            model_convert.subprocess,
            'run',
            lambda *args, **kwargs: (seen.append(kwargs.get('pass_fds')), subprocess.CompletedProcess(args[0], 1, stdout=b'', stderr=b''))[1],
        )
        with pytest.raises(ValueError):
            model_convert.run_child(tmp_path / 'm.mpd', tmp_path, tmp_path, '1', RELEASE, what='test', lock=lock)
        assert seen == [(lock.fileno(),)]

    seen.clear()
    monkeypatch.setattr(model_convert.subprocess, 'run', recording_run)
    monkeypatch.setattr(model_convert, 'conversion_lock', recording_lock)
    library = _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    status, _step = _run(db, _queue(db, model['id']))
    assert status['state'] == 'done'
    assert seen == [(locked[-1],)] and isinstance(locked[-1], int)

    (library / 'parts' / '3001.dat').write_text('0 Syn 3001\n0 !LDRAW_ORG Part\n4 16 0 0 0 20 0 0 20 0 20 0 0 20\n', encoding='utf-8')
    seen.clear()
    brick = Coll(db).item('parts', '3001')
    assert part_shape.convert(db, brick)['state'] == 'ready'
    assert seen == [(locked[-1],)] and isinstance(locked[-1], int)


def test_a_child_keeps_the_conversion_lock_when_its_parent_is_killed(tmp_path):
    parent_code = (
        'import subprocess, sys\n'
        'from pathlib import Path\n'
        'from brickwork.core import model_convert\n'
        'def stand_in(cmd, **kwargs):\n'
        '    proc = subprocess.Popen([sys.executable, "-c", \'import time; print("up", flush=True); time.sleep(60)\'], '
        'pass_fds=kwargs.get("pass_fds", ()))\n'
        '    print(f"pid {proc.pid}", flush=True)\n'
        '    proc.wait()\n'
        '    return subprocess.CompletedProcess(cmd, proc.returncode, stdout=b"", stderr=b"")\n'
        'model_convert.subprocess.run = stand_in\n'
        'root = Path(sys.argv[1])\n'
        'with model_convert.conversion_lock(root) as lock:\n'
        '    assert lock is not None\n'
        '    model_convert.run_child(root / "m.mpd", root, root, "1", "2025-01", what="test", lock=lock)\n'
    )
    parent = subprocess.Popen(
        [sys.executable, '-c', parent_code, str(tmp_path)],
        cwd=Path(__file__).resolve().parents[1],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    seen_up = False
    child_pid = None
    try:
        while not (seen_up and child_pid is not None):
            line = parent.stdout.readline().decode('utf-8', errors='replace').strip()
            assert line, parent.stderr.read().decode('utf-8', errors='replace')
            if line == 'up':
                seen_up = True
            elif line.startswith('pid '):
                child_pid = int(line.split()[1])
        parent.kill()
        parent.wait()
        with model_convert.conversion_lock(tmp_path) as lock:
            assert lock is None
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait()
        parent.stdout.close()
        parent.stderr.close()
        if child_pid is not None:
            try:
                os.kill(child_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                with model_convert.conversion_lock(tmp_path) as lock:
                    if lock is not None:
                        break
                time.sleep(0.05)
    with model_convert.conversion_lock(tmp_path) as lock:
        assert lock is not None


def test_hung_child_ends_on_wall_alarm_and_releases_lock(tmp_path):
    code = (
        'import runpy, signal, sys, time\n'
        'from brickwork.core import model_convert, model_convert_child\n'
        'import brickwork.ldraw3d.__main__ as ldraw3d_main\n'
        'real_alarm = signal.alarm\n'
        'def short_alarm(seconds):\n'
        '    assert seconds == model_convert_child.WALL_LIMIT\n'
        '    return real_alarm(2)\n'
        'signal.alarm = short_alarm\n'
        'ldraw3d_main.main = lambda argv: (print("hung", flush=True), time.sleep(60))[1]\n'
        'with model_convert.conversion_lock(sys.argv[1]) as lock:\n'
        '    assert lock is not None\n'
        '    sys.argv = ["model_convert_child", "m.mpd", "lib", "out", "1"]\n'
        '    runpy.run_module("brickwork.core.model_convert_child", run_name="__main__")\n'
    )
    child = subprocess.Popen(
        [sys.executable, '-c', code, str(tmp_path)],
        cwd=Path(__file__).resolve().parents[1],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        line = child.stdout.readline().decode('utf-8', errors='replace').strip()
        assert line == 'hung', child.stderr.read().decode('utf-8', errors='replace')
        with model_convert.conversion_lock(tmp_path) as lock:
            assert lock is None
        assert child.wait(timeout=5) == -signal.SIGALRM
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
        child.stdout.close()
        child.stderr.close()
    with model_convert.conversion_lock(tmp_path) as lock:
        assert lock is not None


def test_a_killed_process_frees_the_conversion_lock(tmp_path):
    with model_convert.conversion_lock(tmp_path) as ours:
        assert ours is not None
    code = ('import sys, time\nfrom brickwork.core.model_convert import conversion_lock\n'
            'with conversion_lock(sys.argv[1]) as ours:\n    print(bool(ours), flush=True)\n    time.sleep(60)\n')
    child = subprocess.Popen([sys.executable, '-c', code, str(tmp_path)], cwd=Path(__file__).resolve().parents[1], stdout=subprocess.PIPE)
    try:
        assert child.stdout.readline().strip() == b'True'
        with model_convert.conversion_lock(tmp_path) as ours:
            assert ours is None
    finally:
        child.kill()
        child.wait()
        child.stdout.close()
    with model_convert.conversion_lock(tmp_path) as ours:
        assert ours is not None


def test_a_killed_install_is_recovered_by_the_next_run(db, pair, monkeypatch):
    _install_library(pair, RELEASE)
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    first_job = _queue(db, model['id'])
    status, step = _run(db, first_job)
    assert status['state'] == 'done'
    assert step['state'] == 'done'

    stem = str(model['id'])
    root = Path(media_root(db)).resolve()
    models_dir = (root / model_convert.MODELS_DIR).resolve()
    source_path = (root / model['source_path']).resolve()
    glb_path = models_dir / f'{stem}.glb'
    gz_path = models_dir / f'{stem}.glb.gz'
    json_path = models_dir / f'{stem}.bw.json'
    first_glb = glb_path.read_bytes()
    first_json = json.loads(json_path.read_text(encoding='utf-8'))
    assert first_json['credit']['library_release'] == RELEASE

    updated_source = source_path.read_bytes() + b'\n0 second generation\n'
    source_path.write_bytes(updated_source)
    second_sha = hashlib.sha256(updated_source).hexdigest()
    assert second_sha != first_json['source_sha256']

    class Killed(BaseException):
        pass

    targets = {glb_path, gz_path, json_path}
    real_replace = ldraw_write.os.replace
    hit_target = False

    def kill_after_first_live_replace(src, dst, *args, **kwargs):
        nonlocal hit_target
        if hit_target:
            raise Killed('killed mid-install')
        result = real_replace(src, dst, *args, **kwargs)
        if Path(dst) in targets:
            hit_target = True
        return result

    second_job = _queue(db, model['id'])
    with monkeypatch.context() as mp:
        mp.setattr(ldraw_write.os, 'replace', kill_after_first_live_replace)
        mp.setattr(ldraw_write, '_unlink_quiet', lambda _path: None)
        with pytest.raises(Killed):
            pipeline.Pipeline(db).run(second_job)

    assert hit_target
    assert list(models_dir.glob(f'.{stem}.*.bak.tmp'))
    assert glb_path.read_bytes() != first_glb
    assert gzip.decompress(gz_path.read_bytes()) != glb_path.read_bytes()

    status, step = _run(db, second_job)
    assert status['state'] == 'done'
    assert step['state'] == 'done'
    assert models3d.get(db, model['id'])['state'] == 'ready'

    second_glb = glb_path.read_bytes()
    second_gz = gz_path.read_bytes()
    second_json = json.loads(json_path.read_text(encoding='utf-8'))
    assert second_glb != first_glb
    assert gzip.decompress(second_gz) == second_glb
    assert second_json['source_sha256'] == second_sha
    assert second_json['credit']['library_release'] == RELEASE

    related = {
        p.name for p in models_dir.iterdir()
        if (p.name.startswith(f'{stem}.') or p.name.startswith(f'.{stem}.')) and p.name != source_path.name
    }
    assert related == {
        f'{stem}.glb',
        f'{stem}.glb.gz',
        f'{stem}.bw.json',
        f'.{stem}.lock',
    }
