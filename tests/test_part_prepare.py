"""Background preparation of the 3D shapes of common parts (`core.part_prepare`). Uses small synthetic libraries; no network or sleeping."""
from contextlib import closing
import json
import logging
import os
import sqlite3
import subprocess

import pytest

from brickwork.core import drainer, model_convert, part_prepare, part_search, part_shape
from brickwork.core.connect import connect
from brickwork.core.transaction import transaction
from brickwork.web import views
from tests.app4 import RICH, app4, coll, make_pair, pair  # noqa: F401 (fixtures)
from tests.model3d_helpers import add_model
from tests.test_model_convert import _install_library, _queue
from tests.test_part_shape import _library, _map, _part, _size, _spy


@pytest.fixture(autouse=True)
def _clean_state():
    part_prepare._states.clear()
    part_search._looked.clear()
    yield
    part_prepare._states.clear()
    part_search._looked.clear()


class _Clock:
    def __init__(self, start=1000.0):
        self.mono = start
        self.wall = 1700000000.0

    def advance(self, seconds):
        self.mono += seconds
        self.wall += seconds

    def install(self, monkeypatch):
        monkeypatch.setattr(part_prepare.time, 'monotonic', lambda: self.mono)
        monkeypatch.setattr(part_prepare.time, 'time', lambda: self.wall)
        return self


def _store(path):
    return path.parent / part_shape.STORE


def _folder_for(path, number, release='2025-01'):
    return _store(path) / f'{number}-{release}-v{part_shape.CONVERTER_VERSION}'


def _ids(path):
    with closing(connect(path, read_only=True)) as db:
        return {r[1]: r[0] for r in db.execute("SELECT id, born_key FROM catalogue.item WHERE born_namespace='parts'")}


def _rich_with_third(tmp_path):
    path = make_pair(tmp_path, rich=True, extra_dump={
        'part_categories': [['700', 'Syn Category']],
        'parts': [['syn-third', 'Syn third', '700', 'Plastic']],
        'inventory_parts': [*RICH['inventory_parts'], [9001, 'syn-third', 4, 1, 'False', '']],
    })
    library = _library(path)
    _part(library, 'syn-third')
    return path


def test_choice_picks_most_sets_without_variants_retired_missing_or_duplicates(tmp_path, monkeypatch):
    names = ('syn-most', 'syn-print', 'syn-pattern', 'syn-sticker', 'syn-retired', 'syn-nofile', 'syn-dup-a', 'syn-dup-b', 'syn-mid', 'syn-low',
             'syn-plain')
    sets = [[f'syn-s{n}', f'Syn Set {n}', 2020, 600, 1, ''] for n in range(1, 6)]
    inventories = [[9100 + n, 1, f'syn-s{n}'] for n in range(1, 6)]
    inv_parts = []
    for n in range(1, 6):
        for key in ('syn-most', 'syn-print', 'syn-pattern', 'syn-sticker', 'syn-retired', 'syn-nofile', 'syn-plain'):
            inv_parts.append([9100 + n, key, 4, 1, 'False', ''])
    for n in range(1, 5):
        inv_parts.append([9100 + n, 'syn-dup-a', 4, 1, 'False', ''])
    for n in range(1, 4):
        inv_parts.append([9100 + n, 'syn-dup-b', 4, 1, 'False', ''])
        inv_parts.append([9100 + n, 'syn-mid', 4, 1, 'False', ''])
    for n in range(1, 3):
        inv_parts.append([9100 + n, 'syn-low', 4, 1, 'False', ''])
    path = make_pair(tmp_path, extra_dump={
        'themes': [[600, 'Syn Theme', '']],
        'part_categories': [['700', 'Syn Category'], ['701', 'Stickers']],
        'parts': [[n, f'Syn {n}', '701' if n == 'syn-sticker' else '700', 'Plastic'] for n in names],
        'part_relationships': [['P', 'syn-print', 'syn-most'], ['T', 'syn-pattern', 'syn-most'], ['P', 'syn-plain', 'syn-most']],
        'sets': sets,
        'inventories': inventories,
        'inventory_parts': inv_parts,
    })
    library = _install_library(path, '2025-01')
    for key in ('syn-most', 'syn-print', 'syn-pattern', 'syn-sticker', 'syn-retired', 'syn-shared', 'syn-mid', 'syn-low'):
        _part(library, key)
    ids = _ids(path)
    _map(path, ids['syn-dup-a'], ('syn-shared', 1))
    _map(path, ids['syn-dup-b'], ('syn-shared', 1))
    with closing(sqlite3.connect(path.parent / 'catalogue.db')) as cat:
        cat.execute("UPDATE item SET retired_at='2025-01-01T00:00:00Z' WHERE born_key='syn-retired'")
        cat.commit()

    calls, real_numbers = [], part_shape._numbers_of

    def spy_numbers(db, item_ids):
        calls.append(list(item_ids))
        return real_numbers(db, item_ids)

    monkeypatch.setattr(part_shape, '_numbers_of', spy_numbers)
    lib = {'dir': str(library), 'release': '2025-01'}
    found = part_prepare._load_parts(path, lib, 3)
    assert [num for _, num in found] == ['syn-most', 'syn-shared', 'syn-mid']
    assert len(calls) == 1                                                         # batched, not one query per part
    assert len(part_prepare._load_parts(path, lib, 4)) == 4


def test_one_part_per_step_releases_lock_and_wait_gives_pause(pair, monkeypatch):
    _library(pair)
    clock = _Clock().install(monkeypatch)
    monkeypatch.setattr(part_prepare, 'COMMON_PARTS', 2)
    calls = _spy(monkeypatch)
    assert part_prepare.due(pair) is True
    assert part_prepare.step(pair) is True
    assert len(calls) == 1
    with model_convert.conversion_lock(pair.parent) as ours:
        assert ours is not None                                                    # lock is free after step
    assert part_prepare.wait(pair) == part_prepare.PAUSE
    assert part_prepare.step(pair) is False                                        # paused
    clock.advance(part_prepare.PAUSE)
    assert part_prepare.wait(pair) == 0
    assert part_prepare.step(pair) is True
    assert len(calls) == 2
    assert part_prepare.due(pair) is False and part_prepare.wait(pair) is None


def test_queued_job_goes_first_and_later_retry_does_not_block(coll, pair, monkeypatch):
    _library(pair)
    _Clock().install(monkeypatch)
    monkeypatch.setattr(part_prepare, 'COMMON_PARTS', 2)
    item_id = coll.project(coll.item('sets', '1000-1'))
    with transaction(coll.db):
        model = add_model(coll.db, item_id, state='pending', fixture='model3d')
    job = _queue(coll.db, model['id'])
    monkeypatch.setattr(drainer.pipeline, 'drain', lambda db: [])
    monkeypatch.setattr(drainer.site_builds, 'refresh_if_due', lambda db: None)
    calls = _spy(monkeypatch)
    drainer.drain_once(pair)
    assert calls == []                                                             # queued job goes first
    with transaction(coll.db):
        coll.db.execute("UPDATE job SET state='waiting_for_budget', retry_at='2099-01-01T00:00:00.000Z' WHERE id=?", (job,))
    drainer.drain_once(pair)
    assert len(calls) == 1                                                         # waiting retry does not block


def test_resumes_after_clear_and_skips_ready_and_failed_without_touching_mtime(tmp_path, monkeypatch):
    path = _rich_with_third(tmp_path)
    ids = _ids(path)
    with closing(connect(path)) as db:
        assert part_shape.convert(db, ids['3001'])['state'] == 'ready'
    ready_folder = _folder_for(path, '3001')
    os.utime(ready_folder, (1234, 1234))
    failed_folder = _folder_for(path, '3023')
    failed_folder.mkdir(parents=True)
    (failed_folder / 'failed.json').write_text(json.dumps({'message': 'broken'}), encoding='utf-8')
    os.utime(failed_folder, (2345, 2345))
    part_prepare._states.clear()
    _Clock().install(monkeypatch)
    monkeypatch.setattr(part_prepare, 'COMMON_PARTS', 3)
    calls = _spy(monkeypatch)
    assert part_prepare.step(path) is True
    assert len(calls) == 1                                                         # skipped ready and failed in same step
    assert ready_folder.stat().st_mtime == 1234
    assert failed_folder.stat().st_mtime == 2345


def test_counted_failure_is_tried_once_per_run(pair, monkeypatch):
    _library(pair)
    clock = _Clock().install(monkeypatch)
    monkeypatch.setattr(part_prepare, 'COMMON_PARTS', 1)
    calls = _spy(monkeypatch, lambda *args, **kwargs: (_ for _ in ()).throw(model_convert.ConverterStopped))
    for attempt in range(1, model_convert.MAX_ATTEMPTS + 1):
        assert part_prepare.step(pair) is True
        assert len(calls) == attempt
        clock.advance(part_prepare.PAUSE)
        assert part_prepare.due(pair) is False and part_prepare.wait(pair) is None
        part_prepare._states.clear()
    assert part_prepare.step(pair) is False
    assert len(calls) == model_convert.MAX_ATTEMPTS                                # remembered after MAX_ATTEMPTS
    assert part_prepare.due(pair) is False


def test_new_library_release_starts_over(pair, monkeypatch):
    _library(pair, '2025-01')
    clock = _Clock().install(monkeypatch)
    monkeypatch.setattr(part_prepare, 'COMMON_PARTS', 1)
    assert part_prepare.step(pair) is True
    assert part_prepare.due(pair) is False and part_prepare.wait(pair) is None
    _library(pair, '2025-02')
    assert part_prepare.due(pair) is True
    clock.advance(part_prepare.PAUSE)
    assert part_prepare.step(pair) is True
    assert part_prepare.due(pair) is False and part_prepare.wait(pair) is None


def test_nothing_when_read_only_no_library_or_no_catalogue(pair, monkeypatch):
    assert part_prepare.due(pair) is False and part_prepare.wait(pair) is None and part_prepare.step(pair) is False
    _library(pair)
    monkeypatch.setenv('BW_READ_ONLY', '1')
    assert part_prepare.due(pair) is False and part_prepare.wait(pair) is None and part_prepare.step(pair) is False
    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    (pair.parent / 'catalogue.db').unlink()
    assert part_prepare.due(pair) is False and part_prepare.wait(pair) is None and part_prepare.step(pair) is False


def test_held_lock_tries_again_later_and_user_marker_holds_back(tmp_path, monkeypatch):
    path = _rich_with_third(tmp_path)
    clock = _Clock().install(monkeypatch)
    monkeypatch.setattr(part_prepare, 'COMMON_PARTS', 3)
    calls = _spy(monkeypatch)
    with model_convert.conversion_lock(path.parent) as ours:
        assert ours is not None
        assert part_prepare.step(path) is False
    assert calls == [] and part_prepare.wait(path) == part_prepare.HOLD_BACK
    clock.advance(part_prepare.HOLD_BACK)
    assert part_prepare.step(path) is True and len(calls) == 1
    clock.advance(part_prepare.PAUSE)
    marker = _store(path) / part_shape._ASKED
    marker.write_text('')
    os.utime(marker, (clock.wall - 2, clock.wall - 2))                             # fresh marker
    assert part_prepare.step(path) is False and part_prepare.wait(path) == pytest.approx(part_prepare.HOLD_BACK - 2)
    os.utime(marker, (clock.wall - part_prepare.HOLD_BACK - 1, clock.wall - part_prepare.HOLD_BACK - 1))  # old marker
    assert part_prepare.wait(path) == 0 and part_prepare.step(path) is True and len(calls) == 2
    clock.advance(part_prepare.PAUSE)
    os.utime(marker, (clock.wall + 60, clock.wall + 60))                           # future marker counts as old
    assert part_prepare.wait(path) == 0 and part_prepare.step(path) is True and len(calls) == 3


def test_budget_stops_it_and_user_shape_survives_prune(coll, pair, monkeypatch):
    library = _library(pair)
    clock = _Clock().install(monkeypatch)
    monkeypatch.setattr(part_prepare, 'COMMON_PARTS', 2)
    brick = coll.item('parts', '3001')
    user_folder = _folder_for(pair, '3001')
    assert part_shape.convert(coll.db, brick)['state'] == 'ready'
    os.utime(user_folder, (5000, 5000))
    unit = _size(user_folder)
    old_release = _folder_for(pair, '3023', release='2024-01')
    old_release.mkdir(parents=True)
    (old_release / 'shape.glb').write_bytes(b'x' * unit)
    os.utime(old_release, (999999, 999999))
    monkeypatch.setattr(part_shape, 'STORE_LIMIT', unit * 2 + unit // 2)
    monkeypatch.setattr(part_prepare, 'BUDGET', unit)
    calls = _spy(monkeypatch)
    assert part_prepare.step(pair) is False                                        # budget already reached
    assert calls == [] and part_prepare.due(pair) is False and part_prepare.wait(pair) is None
    clock.advance(part_prepare.PAUSE)
    part_prepare._states.clear()
    monkeypatch.setattr(part_prepare, 'BUDGET', unit * 4)
    assert part_prepare.step(pair) is True                                         # makes 3023; prunes old_release, keeps user_folder
    prepared_folder = _folder_for(pair, '3023')
    assert user_folder.is_dir() and not old_release.exists()
    assert prepared_folder.is_dir() and prepared_folder.stat().st_mtime == 0
    _part(library, 'syn-third')
    _map(pair, brick, ('syn-third', 1))
    assert part_shape.convert(coll.db, brick)['state'] == 'ready'                  # pushes over limit: prepared shape goes before user_folder
    assert user_folder.is_dir() and not prepared_folder.exists()


def test_save_error_stops_for_an_hour(pair, monkeypatch, caplog):
    _library(pair)
    clock = _Clock().install(monkeypatch)
    monkeypatch.setattr(part_prepare, 'COMMON_PARTS', 1)
    _spy(monkeypatch, lambda *args, **kwargs: (_ for _ in ()).throw(OSError('No space left on device')))
    with caplog.at_level(logging.WARNING, logger='brickwork.core.part_shape'):
        assert part_prepare.step(pair) is False
    assert caplog.text.count('could not be saved') == 1
    assert part_prepare.due(pair) is False and part_prepare.wait(pair) is None
    clock.advance(part_prepare.RETRY_SECONDS - 1)
    assert part_prepare.due(pair) is False
    clock.advance(1)
    assert part_prepare.due(pair) is True and part_prepare.wait(pair) == 0


def test_logs_start_and_end_once_and_none_when_nothing_to_do(coll, pair, monkeypatch, caplog):
    _library(pair)
    clock = _Clock().install(monkeypatch)
    monkeypatch.setattr(part_prepare, 'COMMON_PARTS', 2)
    assert part_shape.convert(coll.db, coll.item('parts', '3001'))['state'] == 'ready'
    with caplog.at_level(logging.INFO, logger='brickwork.core.part_prepare'):
        assert part_prepare.step(pair) is True
    messages = [r.message for r in caplog.records if r.name == 'brickwork.core.part_prepare']
    assert len(messages) == 2
    assert messages[0] == 'Preparing the 3D shapes of 2 common parts, 1 are there already'
    assert '1 made, 0 failed, 2 shapes total' in messages[1] and 'MB' in messages[1] and 'min' in messages[1]
    caplog.clear()
    part_prepare._states.clear()
    clock.advance(part_prepare.PAUSE)
    with caplog.at_level(logging.INFO, logger='brickwork.core.part_prepare'):
        assert part_prepare.step(pair) is False
    assert [r for r in caplog.records if r.name == 'brickwork.core.part_prepare'] == []


def test_loop_ends_when_all_prepared_and_startup_starts_worker(app4, pair, monkeypatch):
    _library(pair)
    part_search.refresh_if_due(pair)
    assert part_search.due(pair) is False
    clock = _Clock().install(monkeypatch)
    monkeypatch.setattr(part_prepare, 'COMMON_PARTS', 2)
    monkeypatch.setattr(drainer.site_builds, 'refresh_if_due', lambda db: None)
    monkeypatch.setenv('BW_EMBEDDED_WORKER', '1')
    monkeypatch.setattr(drainer, 'queue_startup_work', lambda path: None)
    started = []
    monkeypatch.setattr(drainer, 'spawn', started.append)
    with app4.app_context():
        views.bw_resume_imports(app4)
    assert len(started) == 1
    sleeps = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        clock.advance(seconds)

    drainer.loop(pair, fake_sleep)
    assert sleeps == [part_prepare.PAUSE]
    assert part_prepare.due(pair) is False and part_prepare.wait(pair) is None
    started.clear()
    with app4.app_context():
        views.bw_resume_imports(app4)
    assert started == []


def test_bw_media_path_is_used_for_store_marker_and_budget(tmp_path, monkeypatch, caplog):
    path = _rich_with_third(tmp_path)
    media = tmp_path / 'media'
    monkeypatch.setenv('BW_MEDIA_PATH', str(media))
    clock = _Clock().install(monkeypatch)
    monkeypatch.setattr(part_prepare, 'COMMON_PARTS', 3)
    calls = _spy(monkeypatch)
    assert part_prepare.step(path) is True
    assert len(calls) == 1
    assert (media / part_shape.STORE).is_dir() and not _store(path).exists()
    clock.advance(part_prepare.PAUSE)
    marker = media / part_shape.STORE / part_shape._ASKED
    marker.write_text('')
    os.utime(marker, (clock.wall - 2, clock.wall - 2))
    assert part_prepare.wait(path) == pytest.approx(part_prepare.HOLD_BACK - 2)
    assert part_prepare.step(path) is False and len(calls) == 1
    marker.unlink()
    part_prepare._states.clear()
    _, used = part_shape.store_usage(media, {'release': '2025-01'})
    assert used > 0
    monkeypatch.setattr(part_prepare, 'BUDGET', used)
    assert part_prepare.step(path) is False
    assert len(calls) == 1 and part_prepare.due(path) is False and part_prepare.wait(path) is None
    monkeypatch.setattr(part_prepare, 'BUDGET', part_shape.STORE_LIMIT // 2)
    part_prepare._states.clear()
    assert part_prepare.step(path) is True
    clock.advance(part_prepare.PAUSE)
    assert part_prepare.step(path) is True
    assert len(calls) == 3
    caplog.clear()
    part_prepare._states.clear()
    clock.advance(part_prepare.PAUSE)
    with caplog.at_level(logging.INFO, logger='brickwork.core.part_prepare'):
        assert part_prepare.step(path) is False
    assert len(calls) == 3
    assert [r for r in caplog.records if r.name == 'brickwork.core.part_prepare'] == []
    assert not _store(path).exists()


@pytest.mark.parametrize(('where', 'error'), [
    ('load', sqlite3.OperationalError),
    ('prepare', RuntimeError),
])
def test_unexpected_error_pauses_instead_of_spinning(pair, monkeypatch, caplog, where, error):
    _library(pair)
    part_search.refresh_if_due(pair)
    clock = _Clock().install(monkeypatch)
    monkeypatch.setattr(part_prepare, 'COMMON_PARTS', 2)
    monkeypatch.setattr(drainer.site_builds, 'refresh_if_due', lambda db: None)
    calls = []

    def boom(*args, **kwargs):
        calls.append(args)
        raise error('boom')

    if where == 'load':
        monkeypatch.setattr(part_prepare, '_load_parts', boom)
    else:
        monkeypatch.setattr(part_shape, 'prepare', boom)
    with pytest.raises(error, match='boom'):
        part_prepare.step(pair)
    assert len(calls) == 1
    assert part_prepare.wait(pair) is None and part_prepare.due(pair) is False
    assert part_prepare.step(pair) is False and len(calls) == 1
    clock.advance(part_prepare.RETRY_SECONDS - 1)
    assert part_prepare.wait(pair) is None and part_prepare.due(pair) is False
    assert part_prepare.step(pair) is False and len(calls) == 1
    clock.advance(1)
    assert part_prepare.wait(pair) == 0 and part_prepare.due(pair) is True
    with pytest.raises(error, match='boom'):
        part_prepare.step(pair)
    assert len(calls) == 2

    part_prepare._states.clear()
    calls.clear()
    sleeps = []
    with caplog.at_level(logging.WARNING, logger='brickwork.core.drainer'):
        drainer.loop(pair, sleeps.append)
    assert len(calls) == 1 and sleeps == []
    assert caplog.text.count('Could not prepare a 3D part shape') == 1


def test_a_part_that_raises_does_not_hold_up_the_next(pair, monkeypatch):
    _library(pair)
    clock = _Clock().install(monkeypatch)
    monkeypatch.setattr(part_prepare, 'COMMON_PARTS', 2)
    asked = []

    def prepare(db, item_id, library):
        asked.append(item_id)
        if len(asked) == 1:
            raise RuntimeError('boom')
        return 'made'

    monkeypatch.setattr(part_shape, 'prepare', prepare)
    with pytest.raises(RuntimeError, match='boom'):
        part_prepare.step(pair)
    clock.advance(part_prepare.RETRY_SECONDS)
    assert part_prepare.step(pair) is True
    assert len(set(asked)) == 2


def test_a_background_conversion_gets_less_time_and_its_limit_is_not_remembered(pair, monkeypatch):
    _library(pair)
    _Clock().install(monkeypatch)
    limits = []

    def slow(*args, timeout=None, **kwargs):
        limits.append(timeout)
        raise part_shape.subprocess.TimeoutExpired('child', timeout or 0)

    monkeypatch.setattr(model_convert, 'run_child', slow)
    assert part_prepare.step(pair) is True
    assert limits == [part_shape.PREPARE_TIMEOUT] and part_shape.PREPARE_TIMEOUT < 60       # the page asks again for 60 s
    store = pair.parent / part_shape.STORE
    assert not list(store.rglob('failed.json')) and not [p for p in store.iterdir() if p.is_dir()]


def test_a_worker_that_is_waited_for_prepares_nothing(pair, monkeypatch):
    _library(pair)
    calls = _spy(monkeypatch)
    monkeypatch.setattr(drainer.site_builds, 'refresh_if_due', lambda db: None)
    monkeypatch.setattr(drainer, 'sleep', lambda seconds: pytest.fail(f'slept {seconds}'))
    monkeypatch.setattr(drainer, 'queue_startup_work', lambda path: None)
    drainer.worker(path=pair)
    assert calls == []
