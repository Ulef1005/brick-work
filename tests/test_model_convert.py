"""#1168 slice 6 part A: the `convert` step (LDraw-to-GLB child conversion, limits, dedup)."""
from datetime import datetime, timedelta, timezone
import inspect
import json
from pathlib import Path
import resource
import runpy
import shutil
import sys

import pytest

from brickwork import ldraw3d
import brickwork.ldraw3d.__main__ as ldraw3d_main
from brickwork.core import instruction_thumbnails, model_convert, models3d, pipeline
from brickwork.core.media import media_root
from brickwork.core.transaction import transaction
from tests.app4 import Coll, coll, pair  # noqa: F401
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
    with monkeypatch.context() as mp:
        mp.setattr(instruction_thumbnails, 'limit_child', lambda **kw: calls.append(kw))
        mp.setattr(ldraw3d_main, 'main', lambda argv: 0)
        mp.setattr(sys, 'argv', ['model_convert_child', 'm.mpd', 'lib', 'out', '1'])
        with pytest.raises(SystemExit) as convert_exit:
            runpy.run_module('brickwork.core.model_convert_child', run_name='__main__')
    assert convert_exit.value.code == 0
    assert calls == [{'memory': ldraw3d.MEMORY_LIMIT, 'cpu': ldraw3d.CPU_LIMIT}]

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
