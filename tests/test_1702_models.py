"""#1702 findings 1-6 and the #1695 staging folders: the app side of 3D model handling."""
from contextlib import closing
from datetime import timedelta
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import time
from urllib.error import URLError

import pytest

from brickwork.core import model_convert, model_fetch, model_parts, models3d, pipeline
from brickwork.core.connect import connect
from brickwork.core.instruction_sources import RetryAfter
from brickwork.core.media import media_root
from brickwork.core.transaction import transaction
from tests.app4 import app4, coll, pair  # noqa: F401
from tests.model3d_helpers import add_model
from tests.test_model_convert import _install_library
from tests.test_model_convert import _queue as _queue_convert
from tests.test_model_fetch import (  # noqa: F401
    LIST, MAIN, MODEL, ONE, _adapter, _due, _models_folder, _queue, _run, _set, clock, db,
)
from tests.test_model_parts import world  # noqa: F401
from tests.test_model_placements import ties_env  # noqa: F401
from tests.test_model_still import _make_png, _seed_item

PLACE = '0 0 0 1 0 0 0 1 0 0 0 1'


def _nested(*fans):
    """An MPD: each level references the next one `fans[level]` times; the last level references the box."""
    lines = []
    for level, fan in enumerate(fans):
        name = 'main.ldr' if level == 0 else f'level{level}.ldr'
        child = 'bwt-box.dat' if level == len(fans) - 1 else f'level{level + 1}.ldr'
        colour = 4 if level == 0 else 16
        lines.append(f'0 FILE {name}')
        lines.extend([f'1 {colour} {PLACE} {child}'] * fan)
    return '\n'.join(lines) + '\n'


# ---- 1: the upload is parsed in a bounded child ----

def test_an_upload_with_too_many_nodes_is_refused(world, monkeypatch):
    codes = []
    run = subprocess.run

    def record(args, **kwargs):
        proc = run(args, **kwargs)
        codes.append(proc.returncode)
        return proc

    monkeypatch.setattr(model_parts.subprocess, 'run', record)
    monkeypatch.setattr(model_parts, 'CHILD_TIMEOUT', 900)
    with pytest.raises(ValueError):
        model_parts.read(world.db, _nested(100, 100, 100), 'bomb.mpd')
    assert codes == [2]             # the parser's own refusal (MAX_NODES), not a time or memory limit; its wording is the parser's


def test_a_parsing_child_over_its_time_is_too_large(world, monkeypatch):
    monkeypatch.setattr(model_parts, 'CHILD_TIMEOUT', 0.001)
    with pytest.raises(ValueError, match=model_parts.TOO_LARGE_MESSAGE):
        model_parts.read(world.db, _nested(1), 'box.mpd')


def test_a_killed_parsing_child_is_too_large(world, monkeypatch):
    monkeypatch.setattr(model_parts.subprocess, 'run',
                        lambda args, **_kwargs: subprocess.CompletedProcess(args, -9, stdout=b'', stderr=b''))
    with pytest.raises(ValueError, match=model_parts.TOO_LARGE_MESSAGE):
        model_parts.read(world.db, _nested(1), 'box.mpd')


def test_a_parsing_child_that_cannot_start_is_too_large(world, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise OSError('Cannot allocate memory')

    monkeypatch.setattr(model_parts.subprocess, 'run', refuse)
    with pytest.raises(ValueError, match=model_parts.TOO_LARGE_MESSAGE):
        model_parts.read(world.db, _nested(1), 'box.mpd')


def test_125000_pieces_still_parse(world, monkeypatch):
    monkeypatch.setattr(model_parts, 'CHILD_TIMEOUT', 900)
    result = model_parts.read(world.db, _nested(500, 250), 'large.mpd')
    assert [(line['ldraw_part'], line['ldraw_colour'], line['quantity']) for line in result['lines']] == [('bwt-box.dat', 4, 125_000)]


# ---- 2 and 5: a locked database or a failed local write waits, then fails ----

def _refuse_database(monkeypatch):
    def refuse(*_args, **_kwargs):
        error = sqlite3.OperationalError('database is locked')
        error.sqlite_errorcode = 5      # SQLITE_BUSY, as SQLite's own error carries it
        raise error

    monkeypatch.setattr(models3d, 'put_lookup', refuse)


def _refuse_disk(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise OSError('No space left on device')

    monkeypatch.setattr(model_fetch.os, 'replace', refuse)


@pytest.mark.parametrize('refuse', [_refuse_database, _refuse_disk])
def test_a_save_error_waits_then_fails(db, monkeypatch, refuse):
    _adapter(monkeypatch, {LIST: ONE, MAIN: MODEL})
    refuse(monkeypatch)
    item = _set(db)
    [job] = _queue(db, [item])
    for _ in range(model_fetch.MAX_ATTEMPTS - 1):
        status, step = _run(db, job)
        assert (status['state'], step['error']) == ('waiting_for_budget', model_convert.SAVE_WAIT_MESSAGE)
        _due(db, job)
    status, step = _run(db, job)
    assert (status['state'], step['error'], step['error_code']) == ('failed', 'The 3D model could not be saved', 'source_error')
    folder = _models_folder(db)
    assert not folder.exists() or not any(folder.iterdir())


# ---- 3: a killed converter child ----

def test_a_killed_converter_waits_then_fails(db, pair, monkeypatch):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    monkeypatch.setattr(model_convert.subprocess, 'run',
                        lambda args, **_kwargs: subprocess.CompletedProcess(args, -9, stdout=b'', stderr=b''))
    payload = json.dumps({'model': model['id']})
    for attempts in range(1, model_convert.MAX_ATTEMPTS):
        state, message, code, retry_at = model_convert.run_step(db, {'payload': payload, 'attempts': attempts})
        assert (state, message, code) == ('waiting_for_budget', 'The 3D model conversion was stopped', None)
        assert retry_at is not None
        assert models3d.get(db, model['id'])['state'] == 'pending'
    result = model_convert.run_step(db, {'payload': payload, 'attempts': model_convert.MAX_ATTEMPTS})
    assert result == ('failed', 'The 3D model conversion was stopped', 'invalid_reply', None)
    assert models3d.get(db, model['id'])['state'] == 'failed'


# ---- 4: files installed but not recorded ----

def test_a_replaced_sidecar_gives_new_placements(ties_env):
    database, model_id = ties_env['db'], ties_env['model_id']
    converted_at = models3d.get(database, model_id)['converted_at']
    first = models3d.placements(database, model_id)

    path = Path(media_root(database)) / 'data' / 'models' / f'{model_id}.bw.json'
    before = path.stat().st_mtime_ns
    data = json.loads(path.read_text(encoding='utf-8'))
    data['inst'][0], data['inst'][7] = data['inst'][7], data['inst'][0]
    path.write_text(json.dumps(data), encoding='utf-8')
    os.utime(path, ns=(before + 1_000_000_000, before + 1_000_000_000))

    second = models3d.placements(database, model_id)
    assert models3d.get(database, model_id)['converted_at'] == converted_at
    assert (second[0], second[7]) == (first[7], first[0])
    assert second[0] != first[0]


@pytest.mark.parametrize('suffix', ['.bw.json', '.glb'])
def test_a_still_older_than_the_installed_files_is_not_current(app4, pair, tmp_path, suffix):
    with closing(connect(pair)) as database, database:
        item_id = _seed_item(database)
        model = add_model(database, item_id, state='ready', tmp_path=tmp_path)
        still = models3d.store_still(database, model['id'], _make_png())
        installed = still.with_name(f"{model['id']}{suffix}").stat().st_mtime_ns
        os.utime(still, ns=(installed - 1_000_000_000, installed - 1_000_000_000))

        assert models3d.still_path(database, model['id']) is None
        assert models3d.store_still(database, model['id'], _make_png(color=(4, 5, 6, 255))) == still
        assert models3d.still_path(database, model['id']) == still


# ---- 6: Retry-After waits are not tries ----

def test_retry_after_waits_do_not_use_up_the_network_tries(db, monkeypatch, clock):
    wait = RetryAfter('1')
    _adapter(monkeypatch, {LIST: [wait, wait, wait, URLError('the OMR is down')]})
    item = _set(db)
    [job] = _queue(db, [item])
    for _ in range(3):
        status, step = _run(db, job)
        assert (status['state'], step['error'], status['attempts']) == ('waiting_for_budget', model_fetch.ASKED_TO_WAIT, 0)
        _due(db, job)
        clock['utc'] += timedelta(seconds=2)
    status, step = _run(db, job)
    assert (status['state'], status['attempts']) == ('waiting_for_budget', 1)
    assert step['error'].startswith('The OMR did not answer')


def test_retry_after_waits_are_capped(db, monkeypatch, clock):
    monkeypatch.setattr(model_fetch, 'MAX_WAITS', 3)
    _adapter(monkeypatch, {LIST: [RetryAfter('1')] * (model_fetch.MAX_WAITS + 1)})
    item = _set(db)
    [job] = _queue(db, [item])
    for _ in range(model_fetch.MAX_WAITS):
        status, step = _run(db, job)
        assert (status['state'], step['error'], status['attempts']) == ('waiting_for_budget', model_fetch.ASKED_TO_WAIT, 0)
        _due(db, job)
        clock['utc'] += timedelta(seconds=2)
    status, step = _run(db, job)
    assert (status['state'], step['error'], step['error_code']) == ('failed', 'The OMR did not answer', 'source_error')


def test_queue_retry_resets_retry_after_waits(db, monkeypatch, clock):
    monkeypatch.setattr(model_fetch, 'MAX_WAITS', 3)
    _adapter(monkeypatch, {LIST: [RetryAfter('1')] * (model_fetch.MAX_WAITS + 2)})
    item = _set(db)
    [job] = _queue(db, [item])
    for _ in range(model_fetch.MAX_WAITS):
        status, step = _run(db, job)
        assert (status['state'], step['error'], status['attempts']) == ('waiting_for_budget', model_fetch.ASKED_TO_WAIT, 0)
        _due(db, job)
        clock['utc'] += timedelta(seconds=2)
    status, step = _run(db, job)
    assert (status['state'], step['error'], step['error_code']) == ('failed', 'The OMR did not answer', 'source_error')

    pipeline.Pipeline(db).queue_retry(job, 'omr')
    status, step = _run(db, job)
    assert (status['state'], step['error']) == ('waiting_for_budget', model_fetch.ASKED_TO_WAIT)


# ---- 7: staging folders left by a killed conversion ----

def test_stale_staging_folders_are_removed_before_a_conversion(db, pair):
    _install_library(pair)
    item_id = _set(db)
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    folder = Path(media_root(db)) / 'data' / 'models'
    stale, fresh, other = folder / '7-abc_1234', folder / '8-abcd5678', folder / 'keep-abcd5678'
    for path in (stale, fresh, other):
        path.mkdir()
        (path / 'part.glb').write_bytes(b'x')
    old = time.time() - model_convert.STALE_STAGING - 60
    for path in (stale, other):
        os.utime(path, (old, old))

    job = _queue_convert(db, model['id'])
    status, _step = _run(db, job)
    assert status['state'] == 'done'
    assert not stale.exists()
    assert fresh.is_dir()
    assert other.is_dir()
