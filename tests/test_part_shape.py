"""#1985: one part as a 3D shape, its store and the one conversion lock. Invented parts written into the small library; no network."""
from contextlib import closing
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import threading

import pytest

import brickwork.ldraw3d.__main__ as ldraw3d_main
from brickwork.core import model_convert, part_shape
from brickwork.core.connect import connect
from brickwork.core.media import media_root
from brickwork.core.transaction import transaction
from tests.app4 import coll, make_pair, pair  # noqa: F401 (fixtures)
from tests.model3d_helpers import add_model
from tests.test_model_convert import _install_library, _queue, _run

KEYS = {'state', 'shape', 'number', 'credit', 'file', 'gz', 'info', 'size', 'message'}
AUTHOR = '0 Author: Jane Doe [jdoe]\n'
LICENCE = '0 !LICENSE Licensed under CC BY 4.0 : see CAreadme.txt\n'
PART = '0 !LDRAW_ORG Part\n'                          # what makes a file a part, not a submodel, to the converter
BOX = '4 16 0 0 0 20 0 0 20 0 20 0 0 20\n2 24 0 0 0 20 0 0\n'


def _part(library, number, body=BOX, header=AUTHOR + LICENCE):
    (library / 'parts' / f'{number}.dat').write_text(f'0 Syn {number}\n{PART}{header}{body}', encoding='utf-8')


def _library(path, release='2025-01'):
    library = _install_library(path, release)
    for number in ('3001', '3023'):
        _part(library, number)
    return library


@pytest.fixture
def lib(pair):
    return _library(pair)


def _map(path, item, *rows):
    """Replace the part's `catalogue.ldraw_part` rows with `(ldraw_id, is_export)` rows."""
    with closing(sqlite3.connect(path.parent / 'catalogue.db')) as catalogue:
        build = catalogue.execute('SELECT min(id) FROM build').fetchone()[0]
        catalogue.execute('DELETE FROM ldraw_part WHERE item_id=?', (item,))
        catalogue.executemany('INSERT INTO ldraw_part(ldraw_id, item_id, is_import, is_export, build_id) VALUES(?, ?, 1, ?, ?)',
                              [(ldraw_id, item, is_export, build) for ldraw_id, is_export in rows])
        catalogue.commit()


def _spy(monkeypatch, run=None):
    calls, real = [], run or subprocess.run

    def spy(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(model_convert.subprocess, 'run', spy)
    return calls


def _store(db):
    return Path(media_root(db)) / part_shape.STORE


def _folder(db, answer):
    assert answer['state'] == 'ready', answer
    return (Path(media_root(db)) / answer['file']).parent


def _size(folder):
    return sum(f.stat().st_size for f in folder.iterdir())


def _no_staging(db):
    return not list(_store(db).glob('.new-*'))


def test_the_choice_of_the_file(coll, pair, lib):
    db, brick = coll.db, coll.item('parts', '3001')
    library = model_convert.library(db)
    assert part_shape._choose(db, brick, library) == ('3001', 'own')                # the Rebrickable number
    for number in ('aa-import', 'zz-export'):
        _part(lib, number)
    (lib / 'parts' / 'n').mkdir()
    _part(lib, 'n/k')                                                               # there, but never a path
    _map(pair, brick, ('aa-import', 0), ('aa-gone', 1), ('n/k', 1), ('zz-export', 1))
    assert part_shape._choose(db, brick, library) == ('zz-export', 'own')
    (lib / 'parts' / 'zz-export.dat').unlink()
    assert part_shape._choose(db, brick, library) == ('aa-import', 'own')
    (lib / 'parts' / 'aa-import.dat').unlink()
    assert part_shape._choose(db, brick, library) == ('3001', 'own')
    (lib / 'parts' / '3001.dat').unlink()
    assert part_shape._choose(db, brick, library) is None
    assert part_shape.state(db, brick)['state'] == 'none' and part_shape.state(db, brick)['shape'] == 'none'


def test_a_print_without_a_file_shows_its_base_part(tmp_path):
    names = ('syn-p1', 'syn-p2', 'syn-c1', 'syn-c2', 'syn-lone')
    path = make_pair(tmp_path, extra_dump={
        'part_categories': [['700', 'Syn Category']],
        'parts': [[n, f'Syn {n}', '700', 'Plastic'] for n in names],
        'part_relationships': [['P', 'syn-p1', '3001'], ['T', 'syn-p2', 'syn-p1'], ['P', 'syn-c1', 'syn-c2'], ['P', 'syn-c2', 'syn-c1']]})
    library = _library(path)
    _part(library, 'syn-c2')
    with closing(connect(path)) as db:
        ids = {r[1]: r[0] for r in db.execute("SELECT id, born_key FROM catalogue.item WHERE born_namespace='parts'")}
        found = {n: part_shape._choose(db, ids[n], model_convert.library(db)) for n in ('syn-p1', 'syn-p2', 'syn-c1', 'syn-lone')}
    assert found == {'syn-p1': ('3001', 'plain'), 'syn-p2': ('3001', 'plain'), 'syn-c1': ('syn-c2', 'plain'), 'syn-lone': None}


def test_the_glb_tells_the_neutral_colour_the_edges_and_the_printed_colours_apart(coll, pair, lib):
    config = lib / 'LDConfig.ldr'
    lines = [line for line in config.read_text(encoding='utf-8').splitlines() if not re.search(r'CODE\s+(16|900)\b', line)]
    lines += [f'0 !COLOUR {name} CODE {code} VALUE #808080 EDGE #333333' for name, code in (('Main_Colour', 16), ('Syn_Twin', 900))]
    config.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    wedge = lib / 'parts' / 'bwt-wedge.dat'                                         # its printed face has colour 383
    wedge.write_text(wedge.read_text(encoding='utf-8') + '\n3 16 0 50 0 20 50 0 0 50 20\n2 24 0 50 0 20 50 0\n3 900 0 40 0 20 40 0 0 40 20\n',
                     encoding='utf-8')
    brick = coll.item('parts', '3001')
    _map(pair, brick, ('bwt-wedge', 1))
    answer = part_shape.convert(coll.db, brick)
    assert answer['state'] == 'ready', answer
    data = (Path(media_root(coll.db)) / answer['file']).read_bytes()
    materials = json.loads(data[20:20 + int.from_bytes(data[12:16], 'little')])['materials']
    edges = [m for m in materials if m['name'].endswith(' - Edge')]
    faces = [m for m in materials if m not in edges]
    codes = [m['extras']['code'] for m in faces]
    assert edges and codes.count('16') == 1 and {'383', '900'} <= set(codes)
    colour = {m['extras']['code']: m['pbrMetallicRoughness']['baseColorFactor'] for m in faces}
    assert colour['900'] == colour['16']                                            # the same value, told apart by its code


def test_a_shape_is_converted_once_and_state_never_converts(coll, lib, monkeypatch):
    db, brick = coll.db, coll.item('parts', '3001')
    calls = _spy(monkeypatch)
    before = part_shape.state(db, brick)
    assert set(before) == KEYS and (before['state'], before['shape'], before['file']) == ('not_made', 'own', None) and calls == []
    (_store(db) / '.new-left').mkdir(parents=True)                                  # of a killed run
    made = part_shape.convert(db, brick)
    assert set(made) == KEYS and (made['state'], made['number']) == ('ready', '3001'), made
    assert made['file'] == f'data/part-shapes/3001-2025-01-v{part_shape.CONVERTER_VERSION}/shape.glb'
    assert made['size'] == (Path(media_root(db)) / made['file']).stat().st_size
    assert {p.name for p in _folder(db, made).iterdir()} == {'shape.glb', 'shape.glb.gz', 'shape.bw.json'}
    assert part_shape.convert(db, brick) == made == part_shape.state(db, brick) and len(calls) == 1 and _no_staging(db)
    (Path(media_root(db)) / made['gz']).unlink()                                    # an incomplete folder counts as not made
    assert part_shape.state(db, brick)['state'] == 'not_made'
    assert part_shape.convert(db, brick)['state'] == 'ready' and len(calls) == 2


def test_the_size_limit_removes_the_least_recently_used_only(coll, pair, lib, tmp_path, monkeypatch):
    db, brick, plate = coll.db, coll.item('parts', '3001'), coll.item('parts', '3023')
    first, second = (_folder(db, part_shape.convert(db, item)) for item in (brick, plate))
    os.utime(first, (1000, 1000))
    os.utime(second, (2000, 2000))
    assert part_shape.state(db, brick)['state'] == 'ready'                          # asked for: kept alive
    store, outside = _store(db), tmp_path / 'outside'
    outside.mkdir()
    (outside / 'keep.txt').write_text('keep')
    (store / 'notes.txt').write_text('mine')
    (store / 'other').mkdir()
    (store / 'link-2025-01-v1').symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(part_shape, 'STORE_LIMIT', _size(first) + _size(second) + _size(second) // 2)
    _part(lib, 'syn-third')
    _map(pair, brick, ('syn-third', 1))
    third = _folder(db, part_shape.convert(db, brick))
    assert first.is_dir() and third.is_dir() and not second.exists()
    monkeypatch.setattr(part_shape, 'STORE_LIMIT', 0)
    made = _folder(db, part_shape.convert(db, plate))
    assert made.is_dir() and not first.exists() and not third.exists()
    assert {p.name for p in store.iterdir()} == {made.name, 'notes.txt', 'other', 'link-2025-01-v1', part_shape._ASKED}
    assert (outside / 'keep.txt').read_text() == 'keep'


def test_a_new_release_and_a_new_converter_version_make_a_new_folder(coll, pair, lib, monkeypatch):
    db, brick = coll.db, coll.item('parts', '3001')
    first = part_shape.convert(db, brick)
    _library(pair, '2025-02')
    assert part_shape.state(db, brick)['state'] == 'not_made'
    second = part_shape.convert(db, brick)
    monkeypatch.setattr(part_shape, 'CONVERTER_VERSION', 999)
    third = part_shape.convert(db, brick)
    assert len({first['file'], second['file'], third['file']}) == 3 and third['file'].endswith('3001-2025-02-v999/shape.glb')


def test_while_the_lock_is_held_a_part_is_busy_at_once(coll, lib, monkeypatch):
    db, brick = coll.db, coll.item('parts', '3001')
    calls = _spy(monkeypatch)
    with model_convert.conversion_lock(media_root(db)) as ours:
        assert ours
        assert part_shape.state(db, brick)['state'] == 'not_made'
        assert part_shape.convert(db, brick)['state'] == 'busy'
    assert calls == [] and part_shape.state(db, brick)['state'] == 'not_made'
    monkeypatch.setattr(model_convert.fcntl, 'flock', lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError('state took the lock')))
    assert part_shape.state(db, brick)['state'] == 'not_made'


def test_a_part_and_a_set_are_never_converted_together(coll, pair, lib, monkeypatch):
    db, brick = coll.db, coll.item('parts', '3001')
    item_id = coll.project(coll.item('sets', '1000-1'))
    with transaction(db):
        model = add_model(db, item_id, state='pending', fixture='model3d')
    job = _queue(db, model['id'])
    entered, go, answers = threading.Event(), threading.Event(), []
    real = subprocess.run

    def slow(*args, **kwargs):
        entered.set()
        assert go.wait(30)
        return real(*args, **kwargs)

    calls = _spy(monkeypatch, slow)

    def work():
        with closing(connect(pair)) as other:
            answers.append(part_shape.convert(other, brick)['state'])

    thread = threading.Thread(target=work)
    thread.start()
    try:
        assert entered.wait(30)
        status, step = _run(db, job)
        assert (status['state'], step['error'], len(calls)) == ('waiting_for_budget', model_convert.BUSY_MESSAGE, 1)
    finally:
        go.set()
        thread.join(60)
    assert answers == ['ready']


def test_a_failure_is_remembered_until_retry_or_a_new_release(coll, pair, lib, monkeypatch):
    db, brick = coll.db, coll.item('parts', '3001')
    real = subprocess.run
    calls = _spy(monkeypatch, lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 1, stdout=b'', stderr=b'broken part\nmore\n'))
    failed = part_shape.convert(db, brick)
    assert (failed['state'], failed['message'], failed['number']) == ('failed', 'broken part', '3001') and failed['credit']
    assert part_shape.convert(db, brick) == failed == part_shape.state(db, brick) and len(calls) == 1 and _no_staging(db)
    calls = _spy(monkeypatch, real)
    assert part_shape.convert(db, brick, retry=True)['state'] == 'ready' and len(calls) == 1
    plate = coll.item('parts', '3023')
    _part(lib, '3023', '2 24 0 0 0 20 0 0\n')                                       # no surface
    assert part_shape.convert(db, plate)['state'] == 'failed'
    _library(pair, '2025-02')
    assert part_shape.state(db, plate)['state'] == 'not_made'


@pytest.mark.parametrize(('outcome', 'message'), [
    (lambda args: subprocess.CompletedProcess(args, -9, stdout=b'', stderr=b''), model_convert.STOPPED_MESSAGE),
    (lambda args: (_ for _ in ()).throw(subprocess.TimeoutExpired(args, 1)), model_convert.TIMEOUT_MESSAGE),
    (lambda args: subprocess.CompletedProcess(args, ldraw3d_main.PASSING_ERROR, stdout=b'', stderr=b'disk full\n'),
     part_shape.SAVE_FAILED_MESSAGE),
])
def test_a_killed_child_a_timeout_and_a_passing_error_are_remembered_after_three_tries(coll, lib, monkeypatch, outcome, message):
    db, brick = coll.db, coll.item('parts', '3001')
    calls = _spy(monkeypatch, lambda *args, **kwargs: outcome(args[0]))
    for tries in range(1, model_convert.MAX_ATTEMPTS):
        failed = part_shape.convert(db, brick)
        assert (failed['state'], failed['message']) == ('failed', message)
        assert part_shape.state(db, brick)['state'] == 'not_made'
        assert len(calls) == tries and _no_staging(db)
    failed = part_shape.convert(db, brick)
    assert (failed['state'], failed['message']) == ('failed', message)
    assert (part_shape.state(db, brick)['state'], part_shape.state(db, brick)['message']) == ('failed', message)
    assert len(calls) == model_convert.MAX_ATTEMPTS and _no_staging(db)
    assert part_shape.convert(db, brick)['message'] == message
    assert len(calls) == model_convert.MAX_ATTEMPTS
    assert part_shape.convert(db, brick, retry=True)['message'] == message
    assert len(calls) == model_convert.MAX_ATTEMPTS + 1
    stored = json.loads((_store(db) / f'3001-2025-01-v{part_shape.CONVERTER_VERSION}' / 'failed.json').read_text(encoding='utf-8'))
    assert stored == {'message': message, 'tries': model_convert.MAX_ATTEMPTS + 1}


@pytest.mark.parametrize('stored', [
    {'message': 'old failure'},
    {'message': 'bad tries', 'tries': '2'},
    {'message': 'bad tries', 'tries': 1.5},
    {'message': 'bad tries', 'tries': True},
])
def test_a_failure_without_whole_tries_counts_as_remembered(coll, lib, monkeypatch, stored):
    db, brick = coll.db, coll.item('parts', '3001')
    folder = _store(db) / f'3001-2025-01-v{part_shape.CONVERTER_VERSION}'
    folder.mkdir(parents=True)
    (folder / 'failed.json').write_text(json.dumps(stored), encoding='utf-8')
    calls = _spy(monkeypatch)
    found = part_shape.state(db, brick)
    assert (found['state'], found['message']) == ('failed', stored['message'])
    assert part_shape.convert(db, brick) == found and calls == []


def test_a_passing_error_on_a_retry_keeps_the_failure_of_the_part(coll, lib, monkeypatch):
    db, plate = coll.db, coll.item('parts', '3023')
    _part(lib, '3023', '2 24 0 0 0 20 0 0\n')                                       # no surface
    failed = part_shape.convert(db, plate)
    assert failed['message'] == part_shape.NO_SURFACE_MESSAGE
    _spy(monkeypatch, lambda *args, **kwargs: (_ for _ in ()).throw(subprocess.TimeoutExpired(args[0], 1)))
    assert part_shape.convert(db, plate, retry=True)['message'] == model_convert.TIMEOUT_MESSAGE
    assert part_shape.state(db, plate) == failed and _no_staging(db)


def test_a_full_disk_is_not_remembered(coll, lib, monkeypatch, caplog):
    if os.geteuid() == 0:
        pytest.skip('root ignores read-only folders')
    db, brick = coll.db, coll.item('parts', '3001')
    real = subprocess.run

    def read_only_staging(*args, **kwargs):
        staging = Path(args[0][5])
        mode = staging.stat().st_mode
        staging.chmod(0o500)
        try:
            return real(*args, **kwargs)
        finally:
            staging.chmod(mode)

    monkeypatch.setattr(model_convert.subprocess, 'run', read_only_staging)
    with caplog.at_level(logging.WARNING, logger='brickwork.core.part_shape'):
        failed = part_shape.convert(db, brick)
    assert (failed['state'], failed['message']) == ('failed', part_shape.SAVE_FAILED_MESSAGE)
    assert part_shape.state(db, brick)['state'] == 'not_made' and _no_staging(db)
    assert 'PermissionError' in caplog.text
    monkeypatch.setattr(model_convert.subprocess, 'run', real)
    assert part_shape.convert(db, brick)['state'] == 'ready'


def test_a_parent_os_error_is_not_remembered_and_keeps_the_count(coll, lib, monkeypatch):
    db, brick = coll.db, coll.item('parts', '3001')
    folder = _store(db) / f'3001-2025-01-v{part_shape.CONVERTER_VERSION}'
    folder.mkdir(parents=True)
    saved = {'message': model_convert.STOPPED_MESSAGE, 'tries': 2}
    (folder / 'failed.json').write_text(json.dumps(saved), encoding='utf-8')
    _spy(monkeypatch, lambda *args, **kwargs: (_ for _ in ()).throw(OSError('No space left on device')))
    failed = part_shape.convert(db, brick)
    assert (failed['state'], failed['message']) == ('failed', part_shape.SAVE_FAILED_MESSAGE)
    assert part_shape.state(db, brick)['state'] == 'not_made' and _no_staging(db)
    assert json.loads((folder / 'failed.json').read_text(encoding='utf-8')) == saved


def test_a_read_only_installation_shows_what_is_there_and_writes_nothing(coll, lib, monkeypatch):
    db, brick, plate = coll.db, coll.item('parts', '3001'), coll.item('parts', '3023')
    folder = _folder(db, part_shape.convert(db, brick))
    os.utime(folder, (1000, 1000))
    before = sorted(_store(db).rglob('*'))
    monkeypatch.setenv('BW_READ_ONLY', '1')
    calls = _spy(monkeypatch)
    assert part_shape.state(db, brick)['state'] == 'ready' == part_shape.convert(db, brick)['state']
    assert part_shape.state(db, plate)['state'] == 'unavailable' == part_shape.convert(db, plate, retry=True)['state']
    assert calls == [] and sorted(_store(db).rglob('*')) == before and folder.stat().st_mtime == 1000


@pytest.mark.parametrize(('header', 'author', 'licence', 'text'), [
    (AUTHOR + LICENCE, 'Jane Doe [jdoe]', 'CC BY 4.0', 'Shape: Jane Doe [jdoe] · CC BY 4.0 · LDraw.org · converted'),
    (AUTHOR, 'Jane Doe [jdoe]', None, 'Shape: Jane Doe [jdoe] · no licence given · LDraw.org · converted'),
    (LICENCE, None, 'CC BY 4.0', 'Shape: Unknown · CC BY 4.0 · LDraw.org · converted'),
])
def test_the_credit_comes_from_the_header(coll, lib, header, author, licence, text):
    _part(lib, '3001', header=header)
    assert part_shape.state(coll.db, coll.item('parts', '3001'))['credit'] == {'author': author, 'licence': licence, 'text': text}


def test_a_moved_part_is_credited_to_the_part_it_points_to(coll, lib):
    brick = coll.item('parts', '3001')
    moved = '0 ~Moved to syn-new\n0 Author: Nobody\n1 16 0 0 0 1 0 0 0 1 0 0 0 1 syn-new.dat\n'
    (lib / 'parts' / '3001.dat').write_text(moved, encoding='utf-8')
    assert part_shape.state(coll.db, brick)['credit']['author'] == 'Nobody'          # the target is missing
    _part(lib, 'syn-new')
    answer = part_shape.state(coll.db, brick)
    assert (answer['number'], answer['credit']['author']) == ('3001', 'Jane Doe [jdoe]')


def test_without_a_library_nothing_is_known(coll, monkeypatch):
    brick = coll.item('parts', '3001')
    answer = part_shape.convert(coll.db, brick)
    assert set(answer) == KEYS and (answer['state'], answer['shape'], answer['number']) == ('no_library', 'none', None)
    monkeypatch.setenv('BW_READ_ONLY', '1')
    assert part_shape.state(coll.db, brick)['state'] == 'unavailable'


def test_ready_folders_agrees_with_state(coll, pair, lib):
    db, brick, plate = coll.db, coll.item('parts', '3001'), coll.item('parts', '3023')
    assert part_shape.ready_folders(db, [brick, plate]) == {}                       # no store yet
    made = part_shape.convert(db, brick)
    ready = {brick: _folder(db, made).name}
    assert part_shape.ready_folders(db, [brick, plate]) == ready and part_shape.state(db, plate)['state'] == 'not_made'
    assert part_shape.ready_folders(db, []) == {}
    _part(lib, 'zz-export')
    _map(pair, brick, ('zz-export', 1))                                             # another file is chosen now, not made yet
    assert part_shape.ready_folders(db, [brick]) == {} and part_shape.state(db, brick)['state'] == 'not_made'
    (lib / 'parts' / 'zz-export.dat').unlink()
    assert part_shape.ready_folders(db, [brick]) == ready and part_shape.state(db, brick)['state'] == 'ready'
    (Path(media_root(db)) / made['gz']).unlink()
    assert part_shape.ready_folders(db, [brick]) == {} and part_shape.state(db, brick)['state'] == 'not_made'


def test_ready_folders_leaves_the_shape_of_a_base_part_out(tmp_path):
    path = make_pair(tmp_path, extra_dump={'part_categories': [['700', 'Syn Category']], 'parts': [['syn-p1', 'Syn p1', '700', 'Plastic']],
                                           'part_relationships': [['P', 'syn-p1', '3001']]})
    _library(path)
    with closing(connect(path)) as db:
        ids = {r[1]: r[0] for r in db.execute("SELECT id, born_key FROM catalogue.item WHERE born_namespace='parts'")}
        assert part_shape.convert(db, ids['3001'])['state'] == 'ready'
        found = part_shape.state(db, ids['syn-p1'])
        assert (found['state'], found['shape']) == ('ready', 'plain')
        assert list(part_shape.ready_folders(db, [ids['syn-p1'], ids['3001']])) == [ids['3001']]


def test_ready_folders_without_a_library_is_empty(coll):
    assert part_shape.ready_folders(coll.db, [coll.item('parts', '3001')]) == {}


def test_a_part_the_catalogue_does_not_know_has_no_shape(coll, lib):
    local = coll.local('part', 'Only on BrickLink', born_key='3001')
    assert part_shape.convert(coll.db, local)['state'] == 'none'


def test_prepare_sets_oldest_mtime_and_never_marks_used(coll, lib):
    db, brick = coll.db, coll.item('parts', '3001')
    library = model_convert.library(db)
    assert part_shape.prepare(db, brick, library) == 'made'
    folder = _store(db) / f'3001-2025-01-v{part_shape.CONVERTER_VERSION}'
    assert folder.is_dir() and folder.stat().st_mtime == 0
    assert part_shape.prepare(db, brick, library) == 'already' and folder.stat().st_mtime == 0
    assert part_shape.state(db, brick)['state'] == 'ready' and folder.stat().st_mtime > 0


def test_prepare_reports_not_own_busy_failed_and_save_failed(tmp_path, monkeypatch):
    path = make_pair(tmp_path, extra_dump={'part_categories': [['700', 'Syn Category']], 'parts': [['syn-p1', 'Syn p1', '700', 'Plastic']],
                                           'part_relationships': [['P', 'syn-p1', '3001']]})
    _library(path)
    with closing(connect(path)) as db:
        library = model_convert.library(db)
        ids = {r[1]: r[0] for r in db.execute("SELECT id, born_key FROM catalogue.item WHERE born_namespace='parts'")}
        assert part_shape.prepare(db, ids['syn-p1'], library) == 'not_own'
        with model_convert.conversion_lock(media_root(db)) as ours:
            assert ours
            assert part_shape.prepare(db, ids['3001'], library) == 'busy'
        _spy(monkeypatch, lambda *args, **kwargs: (_ for _ in ()).throw(OSError('No space left on device')))
        assert part_shape.prepare(db, ids['3001'], library) == 'save_failed'
        _spy(monkeypatch, lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 1, stdout=b'', stderr=b'broken part\n'))
        assert part_shape.prepare(db, ids['3001'], library) == 'failed'


def test_prune_removes_old_release_and_converter_version_before_used_shapes(coll, pair, lib, monkeypatch):
    db, brick, plate = coll.db, coll.item('parts', '3001'), coll.item('parts', '3023')
    library = model_convert.library(db)
    user_folder = _folder(db, part_shape.convert(db, brick))
    os.utime(user_folder, (5000, 5000))
    assert part_shape.prepare(db, plate, library) == 'made'
    prepared_folder = _store(db) / f'3023-2025-01-v{part_shape.CONVERTER_VERSION}'
    assert prepared_folder.stat().st_mtime == 0
    old_release = _store(db) / f'3001-2024-01-v{part_shape.CONVERTER_VERSION}'
    old_converter = _store(db) / f'3001-2025-01-v{part_shape.CONVERTER_VERSION + 1}'
    for old in (old_release, old_converter):
        old.mkdir(parents=True)
        (old / 'shape.glb').write_bytes(b'x' * _size(user_folder))
        os.utime(old, (999999, 999999))                                          # newer mtime than user_folder, still removed first
    _part(lib, 'syn-third')
    _map(pair, brick, ('syn-third', 1))
    third_size = _size(user_folder)
    monkeypatch.setattr(part_shape, 'STORE_LIMIT', _size(user_folder) + third_size + third_size // 2)
    third = _folder(db, part_shape.convert(db, brick))
    assert not old_release.exists() and not old_converter.exists()
    assert not prepared_folder.exists()
    assert user_folder.is_dir() and third.is_dir()


def test_convert_touches_asked_marker_only_when_making(coll, lib, monkeypatch):
    db, brick, plate = coll.db, coll.item('parts', '3001'), coll.item('parts', '3023')
    root = Path(media_root(db))
    marker = _store(db) / part_shape._ASKED
    assert part_shape.asked_at(root) is None
    monkeypatch.setenv('BW_READ_ONLY', '1')
    assert part_shape.convert(db, brick)['state'] == 'unavailable'
    assert part_shape.asked_at(root) is None
    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    with model_convert.conversion_lock(root) as ours:
        assert ours
        assert part_shape.convert(db, brick)['state'] == 'busy'
    assert marker.is_file() and part_shape.asked_at(root) is not None
    assert part_shape.convert(db, brick)['state'] == 'ready'
    marker.unlink()
    assert part_shape.convert(db, brick)['state'] == 'ready'
    assert not marker.exists()
    assert part_shape.ready_folders(db, [brick]) == {brick: f'3001-2025-01-v{part_shape.CONVERTER_VERSION}'}
    marker.mkdir()                                                                # touch() raises IsADirectoryError: ignored
    assert part_shape.convert(db, plate)['state'] == 'ready'
    marker.rmdir()
    marker.write_text('')
    (_store(db) / '.new-left').mkdir(parents=True)
    part_shape._remove_leftovers(_store(db))
    assert marker.is_file() and not (_store(db) / '.new-left').exists()
