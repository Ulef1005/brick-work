"""#2045: after a move file was taken in, missing pictures and 3D models are fetched again and the user's own missing files are listed."""
from contextlib import closing, suppress
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

import pytest

from brickwork.core import add, admin, collection, drainer, instruction_thumbnails, media, model_convert, models3d, move_files, omr_source
from brickwork.core import pictures, pipeline
from brickwork.core.connect import connect
from brickwork.core.sources import images
from brickwork.core.transaction import transaction
from brickwork.store4 import custom_items as store_custom_items
from brickwork.store4.connect import now
from tests.app4 import coll, pair  # noqa: F401
from tests.model3d_helpers import add_model
from tests.sources4 import Pictures, add_picture_url, png, unkeyed
from tests.test_model_fetch import LIST, MAIN, MODEL, NUMBER, FakeOmr, _list, clock  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
RED_URL = 'https://cdn.rebrickable.com/media/parts/elements/red.png'
WHITE_URL = 'https://cdn.rebrickable.com/media/parts/elements/white.png'
SET_URL = 'https://cdn.rebrickable.com/media/sets/set.png'
MAIN_2 = 'https://library.ldraw.org/media/omr_models/125/1000-2.mpd'


@pytest.fixture(autouse=True)
def fake_pictures(monkeypatch):
    for name in ('BW_READ_ONLY', 'BW_MEDIA_PATH', 'BW_OMR_FETCH'):
        monkeypatch.delenv(name, raising=False)
    unkeyed(monkeypatch)
    fake = Pictures()
    for key, function in pictures.handlers(image_http=fake).items():
        monkeypatch.setitem(pipeline.HANDLERS, key, function)
    return fake


@pytest.fixture
def db(coll):
    (media.media_root(coll.db) / 'data').mkdir(exist_ok=True)
    return coll.db


def _taken_in(db, name='move.bwmove', at='2027-01-01T00:00:00Z'):
    db.execute("INSERT OR REPLACE INTO main.meta(key, value) VALUES('taken_in', ?)", (json.dumps({'at': at, 'file': name}),))
    db.commit()


def _picture(db, item, colour=None, *, shade, source='rebrickable_dump', kind='part', image_kind='photo', fetched_at=None):
    """A stored picture; `shade` makes its bytes, and so its file, its own."""
    relative = images.store(db, media.media_root(db), source, item, kind, png(shade), color_id=colour, image_kind=image_kind,
                            fetched_at=fetched_at)
    db.commit()
    return media.media_root(db) / relative


def _two_parts(coll):
    """Two parts with one picture each, both files gone."""
    brick, plate = coll.project(coll.item('parts', '3001')), coll.project(coll.item('parts', '3023'))
    _picture(coll.db, brick, coll.colour('4'), shade='red').unlink()
    _picture(coll.db, plate, coll.colour('15'), shade='white').unlink()
    return brick, plate


def _lost_own_model(db, item, tmp_path):
    """An own model (stored under `own/<hash>`, with no address) whose file is gone."""
    model = add_model(db, item, state='pending', tmp_path=tmp_path)
    db.execute("UPDATE main.set_model SET origin='own', omr_file=?, omr_url=NULL, file_name='own.mpd' WHERE id=?",
               ('own/' + '0' * 64, model['id']))
    db.commit()
    (media.media_root(db) / model['source_path']).unlink()


def _start(pair):
    drainer.queue_startup_work(pair)
    drainer.drain_once(pair, prepare=False)


def _jobs(db, step='pictures'):
    return db.execute('SELECT j.id, j.item_id, j.payload FROM main.job j JOIN main.job_step s ON s.job_id=j.id WHERE s.name=? ORDER BY j.id',
                      (step,)).fetchall()


def _dump(db, table):
    return [tuple(row) for row in db.execute(f'SELECT * FROM main.{table} ORDER BY 1')]


def _own_rows(db):
    """The rows of the user's own files."""
    return [_dump(db, table) for table in ('photo', 'instruction_file', 'set_model')]


def _spy_file_work(monkeypatch):
    """The names of the functions `queue_file_work` calls, one entry per call."""
    called = []
    for module, name in ((drainer.instruction_thumbnails, 'queue_missing'), (drainer.models3d, 'queue_due'),
                         (drainer.model_convert, 'queue_stale')):
        def spy(db, real=getattr(module, name), name=name):
            called.append(name)
            return real(db)
        monkeypatch.setattr(module, name, spy)
    return called


FILE_WORK = ['queue_due', 'queue_missing', 'queue_stale']


def _dead_row(coll, db, pair, source='bricklink'):
    """A red brick with one picture row of `source` whose file is gone; the dump can serve it again."""
    brick, red = coll.project(coll.item('parts', '3001')), coll.colour('4')
    add_picture_url(pair, brick, red, RED_URL)
    path = _picture(db, brick, red, shade='blue', source=source)
    path.unlink()
    return brick, red, path


def _fetch(db, item, fake, payload):
    job = dict(item_id=item, payload=json.dumps(payload), id=None, via='app', actor=None)
    return pictures.fetch(db, job, 'rebrickable_dump', image_http=fake)


def _sources(db, item):
    return sorted(row[0] for row in db.execute('SELECT source FROM main.picture WHERE item_id=?', (item,)))


def test_a_missing_picture_is_fetched_once_and_a_present_one_is_not_asked_for(coll, db, pair, fake_pictures):
    brick = coll.project(coll.item('parts', '3001'))
    red, white = coll.colour('4'), coll.colour('15')
    add_picture_url(pair, brick, red, RED_URL)
    add_picture_url(pair, brick, white, WHITE_URL)
    lost = _picture(db, brick, red, shade='red')
    _picture(db, brick, white, shade='white')
    lost.unlink()
    fake_pictures.by_url[RED_URL] = png('red')
    _taken_in(db)
    _start(pair)
    [job] = _jobs(db)
    assert json.loads(job['payload'])['missing'] == [red]
    assert fake_pictures.asked == [RED_URL]
    assert lost.is_file()


def test_missing_models_are_downloaded_again(coll, db, pair, monkeypatch, tmp_path):
    seen = []

    class Spy(FakeOmr):
        def fetch(self, url, limit):
            seen.append((url, len(_jobs(db, 'convert')), models3d.stored_row(db, gone['id'])['state']))
            return super().fetch(url, limit)

    listed = _list((NUMBER, 123, '10294-1', 'Main Model'), ('1000-2', 125, '1000-2', 'Main Model'))
    monkeypatch.setattr(omr_source, 'ADAPTER', Spy({LIST: listed, MAIN: MODEL, MAIN_2: MODEL}))
    first, second, third = (coll.project(coll.item('sets', n)) for n in (NUMBER, '1000-2', '2070-1'))
    gone = add_model(db, first, tmp_path=tmp_path, omr_file='10294-1.mpd', omr_url=MAIN)
    kept = add_model(db, second, tmp_path=tmp_path, omr_file='1000-2.mpd', omr_url=MAIN_2)
    add_model(db, third, tmp_path=tmp_path)
    db.commit()
    root = media.media_root(db)
    (root / gone['source_path']).unlink()
    (root / gone['glb_path']).unlink()
    (root / kept['source_path']).unlink()
    _taken_in(db)
    _start(pair)
    assert sorted(url for url, _, _ in seen) == sorted([MAIN, MAIN_2])
    assert seen[0][1] == 0
    assert (MAIN, 0, 'found') in seen
    assert (root / gone['source_path']).read_bytes() == MODEL
    assert (root / kept['source_path']).read_bytes() == MODEL
    assert models3d.stored_row(db, gone['id'])['state'] == 'pending'
    assert models3d.stored_row(db, kept['id'])['state'] == 'ready'
    assert [json.loads(job['payload'])['model'] for job in _jobs(db, 'convert')] == [gone['id']]
    assert sorted(job['item_id'] for job in _jobs(db, 'omr')) == sorted([first, second])


def test_own_files_are_listed_and_their_rows_stay(coll, db, pair, tmp_path, caplog):
    item = coll.project(coll.item('sets', NUMBER))
    for number in range(1, 26):
        db.execute('INSERT INTO main.photo(id, item_id, local_path, created_at) VALUES(?, ?, ?, ?)',
                   (number, item, f'data/images/own/p{number:02}.jpg', '2027-01-01T00:00:00Z'))
    db.execute('INSERT INTO main.instruction_file(id, item_id, path, label, added_at, thumbnail_state) VALUES(1, ?, ?, ?, ?, NULL)',
               (item, 'data/instructions/book.pdf', 'Book', '2027-01-01T00:00:00Z'))
    _lost_own_model(db, item, tmp_path)
    before = _own_rows(db)
    _taken_in(db)
    with caplog.at_level(logging.WARNING, logger=move_files.__name__):
        _start(pair)
    assert _own_rows(db) == before
    [message] = [r.getMessage() for r in caplog.records if r.name == move_files.__name__]
    assert '27 of your own files' in message
    assert 'own photos: 25' in message and 'instruction PDFs: 1' in message and 'own models: 1' in message
    assert 'p20.jpg' in message and 'p21.jpg' not in message
    assert _jobs(db, 'convert') == []


def test_a_second_start_queues_nothing_again(coll, db, pair, tmp_path):
    _two_parts(coll)
    _lost_own_model(db, coll.project(coll.item('sets', NUMBER)), tmp_path)
    _taken_in(db)
    _start(pair)
    first = [row[0] for row in db.execute('SELECT id FROM main.job ORDER BY id')]
    assert len(_jobs(db)) == 2 and _jobs(db, 'convert') == []
    _start(pair)
    assert [row[0] for row in db.execute('SELECT id FROM main.job ORDER BY id')] == first


CHILD = '''
import os, sys
from brickwork.core import drainer, move_files
move_files.BATCH = 1
name, calls = sys.argv[2], []
real = getattr(move_files, name)
def killed(*args):
    calls.append(1)
    if len(calls) == 2:
        if name == '_store':
            real(*args)
        os._exit(9)
    return real(*args)
setattr(move_files, name, killed)
drainer.queue_startup_work(sys.argv[1])
drainer.drain_once(sys.argv[1], prepare=False)
'''


@pytest.mark.parametrize('name', ['_save', '_store'])          # between two batches, and just before a commit
def test_a_killed_look_goes_on_without_skipping_or_doubling(coll, db, pair, monkeypatch, name):
    wanted = list(_two_parts(coll))
    for number, shade in ((NUMBER, 'blue'), ('1000-2', 'green')):
        item = coll.project(coll.item('sets', number))
        _picture(db, item, shade=shade, kind='set').unlink()
        wanted.append(item)
    _taken_in(db)
    child = subprocess.run([sys.executable, '-c', CHILD, str(pair), name], cwd=ROOT, env=dict(os.environ), capture_output=True, check=False)
    assert child.returncode == 9, child.stderr
    assert len(_jobs(db)) == 1
    monkeypatch.setattr(move_files, 'BATCH', 1)
    _start(pair)
    assert sorted(job['item_id'] for job in _jobs(db)) == sorted(wanted)
    assert len({json.loads(job['payload'])['batch'] for job in _jobs(db)}) == 1


@pytest.mark.parametrize('broken', ['root', 'data', 'images'])
def test_storage_that_is_not_there_changes_nothing(coll, db, pair, monkeypatch, tmp_path, caplog, broken):
    _two_parts(coll)
    _taken_in(db)
    root = media.media_root(db)
    away = tmp_path / 'away'
    if broken == 'root':
        monkeypatch.setenv('BW_MEDIA_PATH', str(tmp_path / 'gone'))
    elif broken == 'data':
        (root / 'data').rename(away)
    else:
        (root / 'data' / 'images').rename(away)
        (root / 'data' / 'images').symlink_to(tmp_path / 'nowhere')
    before = _dump(db, 'picture')
    with caplog.at_level(logging.WARNING, logger=move_files.__name__):
        _start(pair)
    assert _jobs(db) == [] and _dump(db, 'picture') == before
    assert db.execute("SELECT 1 FROM main.meta WHERE key='move_files'").fetchone() is None
    assert 'cannot be read' in caplog.text
    assert not move_files.due(db) and move_files.unfinished(db)
    if broken == 'root':
        monkeypatch.delenv('BW_MEDIA_PATH')
    elif broken == 'data':
        away.rename(root / 'data')
    else:
        (root / 'data' / 'images').unlink()
        away.rename(root / 'data' / 'images')
    _start(pair)
    assert len(_jobs(db)) == 2


def test_storage_that_goes_away_between_batches_stops_the_look(coll, db, pair, monkeypatch, tmp_path):
    _two_parts(coll)
    _taken_in(db)
    root, away = media.media_root(db), tmp_path / 'away'
    real = move_files._save

    def save(*args):
        done = real(*args)
        if not away.exists():
            (root / 'data').rename(away)
        return done

    monkeypatch.setattr(move_files, 'BATCH', 1)
    monkeypatch.setattr(move_files, '_save', save)
    assert move_files.look(db) is False
    assert len(_jobs(db)) == 1
    away.rename(root / 'data')
    _start(pair)
    assert len(_jobs(db)) == 2


def test_a_file_that_cannot_be_read_is_named_and_left(coll, db, pair, monkeypatch, caplog):
    brick, plate = _two_parts(coll)
    locked = db.execute('SELECT local_path FROM main.picture WHERE item_id=?', (brick,)).fetchone()[0]
    real = media.is_missing

    def is_missing(path):
        if str(path).endswith(locked):
            raise PermissionError(13, 'denied')
        return real(path)

    monkeypatch.setattr(media, 'is_missing', is_missing)
    before = [row for row in _dump(db, 'picture') if locked in row]
    _taken_in(db)
    with caplog.at_level(logging.INFO, logger=move_files.__name__):
        _start(pair)
    assert [job['item_id'] for job in _jobs(db)] == [plate]
    assert [row for row in _dump(db, 'picture') if locked in row] == before
    assert '1 files could not be read' in caplog.text and locked in caplog.text


def test_read_only_and_no_move_do_nothing(coll, db, monkeypatch):
    _two_parts(coll)
    seen = []
    db.set_trace_callback(seen.append)
    assert move_files.due(db) is False
    assert len(seen) == 1
    seen.clear()
    assert move_files.look(db) is True
    assert len(seen) == 1
    db.set_trace_callback(None)
    assert _jobs(db) == []
    _taken_in(db)
    monkeypatch.setenv('BW_READ_ONLY', '1')
    assert not move_files.unfinished(db) and not move_files.due(db)
    assert move_files.look(db) is True
    assert _jobs(db) == []


def test_each_take_in_is_looked_at(coll, db, pair):
    brick = coll.project(coll.item('parts', '3001'))
    path = _picture(db, brick, coll.colour('4'), shade='red')
    db.execute("INSERT OR REPLACE INTO main.meta(key, value) VALUES('move_files', ?)", (json.dumps({'mark': 'older', 'stage': 'done'}),))
    _taken_in(db)
    assert move_files.unfinished(db)                         # progress that came along in the file counts for nothing
    _start(pair)
    assert not move_files.unfinished(db) and _jobs(db) == []
    path.unlink()
    _taken_in(db, at='2027-02-01T00:00:00Z')
    _start(pair)
    assert len(_jobs(db)) == 1


def test_the_start_reads_no_collection_file(coll, db, pair, monkeypatch):
    _two_parts(coll)
    _taken_in(db)
    called = []
    monkeypatch.setattr(media, 'is_missing', lambda path: called.append('stat'))
    monkeypatch.setattr(drainer.instruction_thumbnails, 'queue_missing', lambda db: called.append('thumbnails'))
    monkeypatch.setattr(drainer.models3d, 'queue_due', lambda db: called.append('due'))
    monkeypatch.setattr(drainer.model_convert, 'queue_stale', lambda db: called.append('stale'))
    drainer.queue_startup_work(pair)
    assert called == []
    with closing(connect(pair, read_only=True)) as reader:
        assert drainer.pending(reader)


def test_without_a_model_source_and_for_an_item_without_a_number(coll, db, pair, monkeypatch, tmp_path):
    monkeypatch.setattr(omr_source, 'ADAPTER', None)
    item = coll.project(coll.item('sets', NUMBER))
    model = add_model(db, item, tmp_path=tmp_path)
    db.commit()
    root = media.media_root(db)
    (root / model['source_path']).unlink()
    (root / model['glb_path']).unlink()
    mystery = coll.local('gear', 'Mystery thing')
    _picture(db, mystery, shade='blue', kind='gear').unlink()
    _taken_in(db)
    _start(pair)
    assert models3d.stored_row(db, model['id'])['state'] == 'found'
    assert _jobs(db, 'omr') == [] and _jobs(db) == []


def test_a_custom_set_is_not_asked_for(coll, db, monkeypatch, tmp_path):
    monkeypatch.setattr(omr_source, 'ADAPTER', FakeOmr({}))
    monkeypatch.setattr(move_files.items, 'identified', lambda db, item_id: True)     # so that only the custom set rule keeps it out
    ordinary = coll.project(coll.item('sets', NUMBER))
    with transaction(db):
        custom = store_custom_items.create(db, name='My build', number='MOC-1', is_own=True, designer=None, link=None, licence=None,
                                           stamp=now())
    models = {}
    for item, shade in ((ordinary, 'red'), (custom, 'green')):
        models[item] = add_model(db, item, tmp_path=tmp_path)
        db.commit()
        _picture(db, item, shade=shade, kind='set').unlink()
        (media.media_root(db) / models[item]['source_path']).unlink()
        (media.media_root(db) / models[item]['glb_path']).unlink()
    before = models3d.stored_row(db, models[custom]['id'])
    _taken_in(db)
    assert move_files.look(db) is True
    assert [job['item_id'] for job in _jobs(db)] == [ordinary]
    assert [job['item_id'] for job in _jobs(db, 'omr')] == [ordinary]
    assert models3d.stored_row(db, models[custom]['id']) == before
    assert not move_files.unfinished(db)


def test_a_dead_row_of_another_source_stays_when_the_picture_is_back(coll, db, pair):
    brick, red = coll.project(coll.item('parts', '3001')), coll.colour('4')
    add_picture_url(pair, brick, red, RED_URL)
    _picture(db, brick, red, shade='blue', source='bricklink').unlink()
    _taken_in(db)
    _start(pair)
    assert _sources(db, brick) == ['bricklink', 'rebrickable_dump']
    new = db.execute("SELECT local_path FROM main.picture WHERE item_id=? AND source='rebrickable_dump'", (brick,)).fetchone()[0]
    assert (media.media_root(db) / new).is_file()


def test_a_write_that_fails_costs_no_row(coll, db, pair):
    brick, red, _ = _dead_row(coll, db, pair)
    _picture(db, brick, red, shade='green', source='rebrickable_api')
    _taken_in(db)
    assert move_files.look(db)
    [job] = _jobs(db)
    before = _dump(db, 'picture')
    folder = media.media_root(db) / 'data/images/rebrickable_dump'
    if folder.exists():
        shutil.rmtree(folder)
    folder.write_bytes(b'not a folder')
    with suppress(Exception):
        drainer.drain_once(pair, prepare=False)
    assert _dump(db, 'picture') == before
    assert db.execute('SELECT attempts FROM main.job WHERE id=?', (job['id'],)).fetchone()[0]            # it ran
    assert db.execute('SELECT state FROM main.job WHERE id=?', (job['id'],)).fetchone()[0] != 'done'


def _dead_set(coll, db, pair, fake, number=NUMBER):
    """A set whose `bricklink` picture is gone: BrickLink fails now, and the dump, which ranks below, serves the set."""
    item = coll.project(coll.item('sets', number))
    with closing(sqlite3.connect(pair.with_name('catalogue.db'))) as catalogue, catalogue:
        catalogue.execute('UPDATE item SET img_url=? WHERE id=?', (SET_URL, item))
    fake.by_url[pictures.bricklink_url(db, item, None)] = OSError('down')
    fake.by_url[SET_URL] = png('red')
    path = _picture(db, item, shade='blue', source='bricklink', kind='set')
    path.unlink()
    return item, path


def _row_ids(db, item):
    return {row['source']: row['id'] for row in db.execute('SELECT id, source FROM main.picture WHERE item_id=?', (item,))}


@pytest.mark.parametrize('folder_gone', [False, True])          # True: only the database came along
def test_a_dead_row_that_would_hide_the_new_picture_is_removed(coll, db, pair, fake_pictures, folder_gone):
    item, _ = _dead_set(coll, db, pair, fake_pictures)
    dead = _row_ids(db, item)['bricklink']
    if folder_gone:
        shutil.rmtree(media.media_root(db) / 'data/images')
    _taken_in(db)
    _start(pair)
    assert _sources(db, item) == ['rebrickable_dump']
    new = _row_ids(db, item)['rebrickable_dump']
    best = collection._best_pictures(db, json.dumps([item]), {item: 'set'}, collection._priority(db, 'pictures', None))
    assert best[item, None][-1] == new
    rows = db.execute('SELECT id, color_id, source FROM main.picture WHERE item_id=? ORDER BY fetched_at DESC, id DESC', (item,)).fetchall()
    assert add._best_picture(pictures.order(db, 'set'), rows, None) == new
    local = db.execute('SELECT local_path FROM main.picture WHERE id=?', (new,)).fetchone()[0]
    assert (media.media_root(db) / local).is_file()
    old = db.execute("SELECT old_value FROM event WHERE entity_kind='picture' AND field='stored' ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert [(row['id'], row['source']) for row in json.loads(old)] == [(dead, 'bricklink')]


def _replace_images(db, away, taken='data/images'):
    """The picture folder, or the whole data folder, is taken away and an empty one takes its place."""
    root = media.media_root(db)
    (root / taken).rename(away)
    (root / 'data/images').mkdir(parents=True)


@pytest.mark.parametrize('taken', ['data/images', 'data'])
def test_a_folder_replaced_after_the_look_costs_no_row(coll, db, pair, fake_pictures, tmp_path, taken):
    item, _ = _dead_set(coll, db, pair, fake_pictures)
    _taken_in(db)
    assert move_files.look(db)
    _replace_images(db, tmp_path / 'away', taken)
    drainer.drain_once(pair, prepare=False)
    assert _sources(db, item) == ['bricklink', 'rebrickable_dump']


def test_a_folder_replaced_during_the_download_costs_no_row(coll, db, pair, monkeypatch, fake_pictures, tmp_path):
    item, _ = _dead_set(coll, db, pair, fake_pictures)
    away, real = tmp_path / 'away', Pictures.__call__

    def download(self, request):
        if request.full_url == SET_URL and not away.exists():
            _replace_images(db, away)
        return real(self, request)

    monkeypatch.setattr(Pictures, '__call__', download)
    _taken_in(db)
    _start(pair)
    assert away.exists()
    assert _sources(db, item) == ['bricklink', 'rebrickable_dump']


def test_a_folder_replaced_while_the_old_file_is_looked_for_costs_no_row(coll, db, pair, monkeypatch, fake_pictures, tmp_path):
    item, path = _dead_set(coll, db, pair, fake_pictures)
    away, real = tmp_path / 'away', os.lstat

    def lstat(name, *args, **kwargs):
        if str(name) == str(path) and not away.exists():
            _replace_images(db, away)
        return real(name, *args, **kwargs)

    _taken_in(db)
    assert move_files.look(db)
    monkeypatch.setattr(os, 'lstat', lstat)
    drainer.drain_once(pair, prepare=False)
    assert away.exists()
    assert _sources(db, item) == ['bricklink', 'rebrickable_dump']


def test_a_folder_replaced_between_two_batches_costs_no_row(coll, db, pair, monkeypatch, fake_pictures, tmp_path):
    other = coll.project(coll.item('sets', NUMBER))
    _picture(db, other, shade='green', source='bricklink', kind='set').unlink()
    item, _ = _dead_set(coll, db, pair, fake_pictures, '1000-2')
    assert other < item                                     # its batch is the first one
    monkeypatch.setattr(move_files, 'BATCH', 1)
    away, real = tmp_path / 'away', move_files._save

    def save(*args):
        saved = real(*args)
        if not away.exists():
            _replace_images(db, away)
        return saved

    monkeypatch.setattr(move_files, '_save', save)
    _taken_in(db)
    _start(pair)
    assert json.loads(next(job['payload'] for job in _jobs(db) if job['item_id'] == item))['images'] is None
    assert _sources(db, item) == ['bricklink', 'rebrickable_dump']


@pytest.mark.parametrize('case', ['own', 'unreadable', 'link', 'unknown', 'refused'])
def test_a_dead_row_that_may_not_be_removed_stays(coll, db, pair, monkeypatch, fake_pictures, tmp_path, case):
    item, path = _dead_set(coll, db, pair, fake_pictures)
    if case == 'own':
        db.execute("UPDATE main.picture SET local_path='data/images/own/gone.png' WHERE item_id=?", (item,))
    elif case == 'unreadable':
        real = os.lstat

        def lstat(name, *args, **kwargs):
            if str(name) == str(path):
                raise PermissionError(13, 'denied')
            return real(name, *args, **kwargs)

        monkeypatch.setattr(os, 'lstat', lstat)
    elif case == 'link':
        path.symlink_to(tmp_path / 'nowhere')
    elif case == 'unknown':
        # Both rows rank last and the dead one is newer, so only its unknown source keeps it.
        coll.setting('source_priority', json.dumps({'pictures': {'*': ['bricklink']}}))
        db.execute("INSERT INTO main.source(id, name, kind) VALUES('elsewhere', 'Elsewhere', 'api')")
        db.execute("UPDATE main.picture SET source='elsewhere', fetched_at='2099-01-01T00:00:00Z' WHERE item_id=?", (item,))
    else:
        # Refused as a picture path only: a path with '..' is never called gone, so no fetch would reach the guard.
        db.execute('PRAGMA ignore_check_constraints=ON')
        db.execute("UPDATE main.picture SET local_path='data/nowhere/gone.png' WHERE item_id=?", (item,))
    db.commit()
    before = _dump(db, 'picture')
    payload = {'missing': [0], 'images': media.images_identity(media.media_root(db))}
    assert _fetch(db, item, fake_pictures, payload) == 1
    after = _dump(db, 'picture')
    assert len(after) == 2 and set(before) <= set(after)


def test_a_failed_event_keeps_the_dead_row_and_drops_the_new_one(coll, db, pair, monkeypatch, fake_pictures):
    item, _ = _dead_set(coll, db, pair, fake_pictures)
    before = _dump(db, 'picture')

    def broken(*args, **kwargs):
        raise RuntimeError('no event')

    monkeypatch.setattr(admin, 'audit', broken)
    with pytest.raises(RuntimeError):
        _fetch(db, item, fake_pictures, {'missing': [0], 'images': media.images_identity(media.media_root(db))})
    assert _dump(db, 'picture') == before


@pytest.mark.parametrize('payload, with_images', [({'refresh': True}, False), ({'refresh': True}, True), ({'missing': [0]}, False)])
def test_only_a_missing_job_that_knows_the_folder_removes_a_row(coll, db, pair, fake_pictures, payload, with_images):
    item, _ = _dead_set(coll, db, pair, fake_pictures)
    if with_images:
        payload = {**payload, 'images': media.images_identity(media.media_root(db))}
    assert _fetch(db, item, fake_pictures, payload) == 1
    assert _sources(db, item) == ['bricklink', 'rebrickable_dump']


def test_a_model_path_outside_the_media_folder_is_not_queued(coll, db, tmp_path):
    model = add_model(db, coll.project(coll.item('sets', NUMBER)), state='pending', tmp_path=tmp_path)
    db.commit()
    outside = tmp_path / 'outside.mpd'
    outside.write_bytes(MODEL)
    db.execute('PRAGMA ignore_check_constraints=ON')
    db.execute('UPDATE main.set_model SET source_path=? WHERE id=?', (str(outside), model['id']))
    db.commit()
    assert model_convert.queue_stale(db) == 0
    assert _jobs(db, 'convert') == []


def test_a_pdf_path_outside_the_media_folder_is_not_queued(coll, db, tmp_path):
    item = coll.project(coll.item('sets', NUMBER))
    outside = tmp_path / 'outside.pdf'
    outside.write_bytes(b'%PDF-1.4')
    db.execute('PRAGMA ignore_check_constraints=ON')
    db.execute('INSERT INTO main.instruction_file(id, item_id, path, label, added_at, thumbnail_state) VALUES(1, ?, ?, ?, ?, NULL)',
               (item, str(outside), 'Book', '2027-01-01T00:00:00Z'))
    db.commit()
    instruction_thumbnails.queue_missing(db)
    assert _jobs(db, 'thumbnail') == []


def test_a_conversion_of_a_found_model_ends_done(coll, db):
    model = add_model(db, coll.project(coll.item('sets', NUMBER)), state='found')
    db.commit()
    result = model_convert.run_step(db, {'id': None, 'payload': json.dumps({'model': model['id']}), 'attempts': 1})
    assert result[0] == 'done'
    assert models3d.stored_row(db, model['id'])['state'] == 'found'


def test_set_found_takes_repository_rows_only(coll, db, tmp_path):
    item = coll.project(coll.item('sets', NUMBER))
    model = add_model(db, item, tmp_path=tmp_path)
    db.commit()
    with transaction(db):
        row = models3d.set_found(db, model['id'])
    assert (row['state'], row['source_path'], row['glb_path'], row['converted_at']) == ('found', None, None, None)
    own = add_model(db, item, tmp_path=tmp_path)
    db.execute("UPDATE main.set_model SET origin='own', omr_file=?, omr_url=NULL, file_name='own.mpd' WHERE id=?",
               ('own/' + '0' * 64, own['id']))
    db.commit()
    with pytest.raises(ValueError), transaction(db):
        models3d.set_found(db, own['id'])


def test_two_processes_looking_at_once_queue_nothing_twice(coll, db, pair, monkeypatch):
    wanted = _two_parts(coll)
    _taken_in(db)
    real, raced = move_files._save, []

    def save(*args):
        if not raced:
            raced.append(True)
            with closing(connect(pair)) as other:
                assert move_files.look(other)
        return real(*args)

    monkeypatch.setattr(move_files, '_save', save)
    assert move_files.look(db)
    assert sorted(job['item_id'] for job in _jobs(db)) == sorted(wanted)


def test_a_missing_pdf_keeps_its_preview_columns_until_it_is_back(coll, db, pair):
    item = coll.project(coll.item('sets', NUMBER))
    db.execute('''INSERT INTO main.instruction_file(id, item_id, path, label, added_at, thumbnail_state, thumbnail_path)
                  VALUES(1, ?, 'data/instructions/book.pdf', 'Book', '2027-01-01T00:00:00Z', 'ready', 'data/instructions/book.thumb.png')''',
               (item,))
    db.commit()
    before = _dump(db, 'instruction_file')
    _taken_in(db)
    _start(pair)
    assert _dump(db, 'instruction_file') == before and _jobs(db, 'thumbnail') == []
    pdf = media.media_root(db) / 'data/instructions/book.pdf'
    pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf.write_bytes(b'%PDF-1.4')
    drainer.queue_startup_work(pair)
    assert len(_jobs(db, 'thumbnail')) == 1


@pytest.mark.parametrize('problem', ['storage', 'error'])
def test_a_look_that_gives_up_does_not_hold_other_work_back(coll, db, pair, monkeypatch, tmp_path, problem):
    monkeypatch.setattr(omr_source, 'ADAPTER', None)
    there, gone = [add_model(db, coll.project(coll.item('sets', number)), state='pending', tmp_path=tmp_path)
                   for number in (NUMBER, '1000-2')]
    db.commit()
    root = media.media_root(db)
    (root / gone['source_path']).unlink()
    if problem == 'storage':
        (root / 'data' / 'images').symlink_to(tmp_path / 'nowhere')
    else:
        def broken(*args):
            raise RuntimeError('broken stage')

        monkeypatch.setitem(move_files.STAGES, 'pictures', broken)
    called = _spy_file_work(monkeypatch)
    _taken_in(db)
    _start(pair)
    drainer.drain_once(pair, prepare=False)
    assert sorted(called) == FILE_WORK
    assert move_files.unfinished(db) and not move_files.due(db)
    assert [json.loads(job['payload'])['model'] for job in _jobs(db, 'convert')] == [there['id']]


def test_without_a_catalogue_the_start_queues_the_file_work(coll, db, pair, monkeypatch):
    _taken_in(db)
    monkeypatch.setattr(move_files, 'has_catalogue', lambda db: False)
    called = _spy_file_work(monkeypatch)
    drainer.queue_startup_work(pair)
    assert sorted(called) == FILE_WORK
    assert move_files.unfinished(db)


OLDER, NEWER = '2026-01-01T00:00:00.000Z', '2027-01-01T00:00:00.000Z'


def _red_brick(coll, pair):
    """A red brick the dump can serve."""
    brick, red = coll.project(coll.item('parts', '3001')), coll.colour('4')
    add_picture_url(pair, brick, red, RED_URL)
    return brick, red


@pytest.mark.parametrize('dead, live', [
    (('bricklink', 'photo'), ('rebrickable_dump', 'photo')),                # the live one ranks higher
    (('rebrickable_dump', 'photo'), ('rebrickable_dump', 'render')),        # equal rank, newer
    (('rebrickable_api', 'photo'), ('bricklink', 'photo')),
])
def test_a_dead_row_below_a_live_shown_one_asks_nothing(coll, db, pair, fake_pictures, dead, live):
    brick, red = _red_brick(coll, pair)
    _picture(db, brick, red, shade='blue', source=dead[0], image_kind=dead[1], fetched_at=OLDER).unlink()
    _picture(db, brick, red, shade='green', source=live[0], image_kind=live[1], fetched_at=NEWER)
    _taken_in(db)
    _start(pair)
    assert _jobs(db) == [] and fake_pictures.asked == []


@pytest.mark.parametrize('dead, live', [
    (('rebrickable_dump', 'photo'), ('rebrickable_dump', 'render')),        # the dead one is newer
    (('rebrickable_dump', 'photo'), ('bricklink', 'photo')),                # the rank comes before the date
])
def test_a_dead_shown_row_is_fetched_beside_a_live_one(coll, db, pair, fake_pictures, dead, live):
    brick, red = _red_brick(coll, pair)
    dead_date, live_date = (NEWER, OLDER) if dead[0] == live[0] else (OLDER, NEWER)
    _picture(db, brick, red, shade='green', source=live[0], image_kind=live[1], fetched_at=live_date)
    path = _picture(db, brick, red, shade='blue', source=dead[0], image_kind=dead[1], fetched_at=dead_date)
    path.unlink()
    _taken_in(db)
    _start(pair)
    [job] = _jobs(db)
    assert json.loads(job['payload'])['missing'] == [red]
    assert fake_pictures.asked == [RED_URL]


def test_a_live_colourless_row_that_is_shown_covers_the_colour(coll, db, pair, fake_pictures):
    brick, red = _red_brick(coll, pair)
    _picture(db, brick, red, shade='blue', source='bricklink').unlink()
    _picture(db, brick, shade='green')
    _taken_in(db)
    _start(pair)
    assert _jobs(db) == [] and fake_pictures.asked == []


def test_a_job_whose_colour_got_a_live_picture_meanwhile_asks_nothing(coll, db, pair, fake_pictures):
    brick, red, _ = _dead_row(coll, db, pair)
    _picture(db, brick, red, shade='green')
    assert _fetch(db, brick, fake_pictures, {'missing': [red]}) == 0
    assert fake_pictures.asked == []


def test_a_failed_download_leaves_all_rows(coll, db, pair, fake_pictures):
    brick, red, _ = _dead_row(coll, db, pair)
    before = _dump(db, 'picture')
    fake_pictures.by_url[RED_URL] = OSError('down')
    with pytest.raises(pipeline.StepFailed):
        _fetch(db, brick, fake_pictures, {'missing': [red]})
    assert _dump(db, 'picture') == before


def _found_job(coll, db):
    """A queued conversion of a model that is `found`, as a move file brings it."""
    model = add_model(db, coll.project(coll.item('sets', NUMBER)), state='found')
    db.commit()
    with transaction(db):
        job = model_convert.queue(db, model['id'])
    return model['id'], job


def _download(pair, model_id):
    """What the model download does, on another connection: the source file, the row `pending` and the queueing."""
    with closing(connect(pair)) as other:
        source = media.media_root(other) / 'data/models/again.mpd'
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(MODEL)
        with transaction(other):
            models3d.set_pending(other, model_id, source_path='data/models/again.mpd', author='Author', licence='CC0')
            return model_convert.queue(other, model_id)


def _attempts(db, job):
    return db.execute('SELECT attempts FROM main.job WHERE id=?', (job,)).fetchone()[0]


def test_a_download_before_the_step_ends_is_converted_by_the_same_job(coll, db, pair, monkeypatch, tmp_path):
    monkeypatch.setattr(model_convert, '_library', lambda db: {'release': 'x', 'dir': str(tmp_path)})     # so that the claim counts a try
    model_id, job = _found_job(coll, db)
    real, queued = model_convert.run_step, []

    def run_step(step_db, claimed):
        result = real(step_db, claimed)
        if not queued:
            queued.append(_download(pair, model_id))
        return result

    monkeypatch.setattr(model_convert, 'run_step', run_step)
    status = pipeline.Pipeline(db).run(job)
    assert queued == [None]
    assert status['state'] == 'waiting_for_budget' and status['retry_at'] <= now()
    assert _attempts(db, job) == 0
    converted = []
    monkeypatch.setattr(model_convert, '_run_converter', lambda db, model, *args, **kwargs: converted.append(model))
    assert pipeline.Pipeline(db).run(job)['state'] == 'done'
    assert converted == [model_id]


def test_a_download_after_the_step_ended_queues_a_new_job(coll, db, pair, monkeypatch):
    model_id, job = _found_job(coll, db)
    real, queued = pipeline.Pipeline._finish, []

    def finish(self, finished):
        queued.append(_download(pair, model_id))
        real(self, finished)

    monkeypatch.setattr(pipeline.Pipeline, '_finish', finish)
    assert pipeline.Pipeline(db).run(job)['state'] == 'done'
    [new] = queued
    assert new is not None and new != job


def test_a_conversion_without_a_download_meanwhile_ends_done(coll, db):
    _, job = _found_job(coll, db)
    assert pipeline.Pipeline(db).run(job)['state'] == 'done'


def test_a_look_finished_elsewhere_still_queues_the_file_work_once(coll, db, pair, monkeypatch):
    _taken_in(db)
    called = _spy_file_work(monkeypatch)
    drainer.queue_startup_work(pair)
    assert called == []
    with closing(connect(pair)) as other:
        assert move_files.look(other)
    assert drainer.pending(db)
    drainer.drain_once(pair, prepare=False)
    assert sorted(called) == FILE_WORK
    drainer.drain_once(pair, prepare=False)
    assert sorted(called) == FILE_WORK


def _locked():
    error = sqlite3.OperationalError('database is locked')
    error.sqlite_errorcode = sqlite3.SQLITE_BUSY
    return error


def test_a_short_lock_is_waited_out(coll, db, monkeypatch):
    wanted = _two_parts(coll)
    _taken_in(db)
    slept, failures = [], [_locked(), _locked()]
    monkeypatch.setattr(move_files.time, 'sleep', slept.append)
    real = move_files._store

    def store(*args):
        if failures:
            raise failures.pop()                    # inside the transaction, after the jobs of the batch
        real(*args)

    monkeypatch.setattr(move_files, '_store', store)
    assert move_files.look(db) is True
    assert slept == list(move_files.BUSY_WAITS[:2])
    assert sorted(job['item_id'] for job in _jobs(db)) == sorted(wanted)
    assert not move_files.unfinished(db)


def test_a_lock_that_stays_gives_up(coll, db, monkeypatch):
    _two_parts(coll)
    _taken_in(db)
    slept = []
    monkeypatch.setattr(move_files.time, 'sleep', slept.append)

    def store(*args):
        raise _locked()

    monkeypatch.setattr(move_files, '_store', store)
    assert move_files.look(db) is False
    assert slept == list(move_files.BUSY_WAITS)
    assert _jobs(db) == []
    assert move_files.unfinished(db) and not move_files.due(db)


def test_a_refused_stored_path_is_not_looked_at(coll, db, pair, monkeypatch, tmp_path, caplog):
    red = coll.colour('4')
    bad = ['data/images/a\0b.png', str(tmp_path / 'outside.png'), 'data/images/../../outside.png']
    items = [coll.project(coll.item('parts', number)) for number in ('3001', '3023')]
    items.append(coll.project(coll.item('sets', NUMBER)))
    db.execute('PRAGMA ignore_check_constraints=ON')
    for item, path, shade in zip(items, bad, ('red', 'white', 'blue')):
        _picture(db, item, red, shade=shade)
        db.execute('UPDATE main.picture SET local_path=? WHERE item_id=?', (path, item))
    good = coll.project(coll.item('sets', '1000-2'))
    _picture(db, good, shade='green', kind='set').unlink()
    db.execute('INSERT INTO main.photo(id, item_id, local_path, created_at) VALUES(1, ?, ?, ?)',
               (good, 'data/images/own/a\nb.jpg', '2027-01-01T00:00:00Z'))
    db.commit()
    seen, real = [], media.is_missing

    def is_missing(path):
        seen.append(str(path))
        return real(path)

    monkeypatch.setattr(media, 'is_missing', is_missing)
    _taken_in(db)
    with caplog.at_level(logging.WARNING, logger=move_files.__name__):
        assert move_files.look(db) is True
    assert seen and not [path for path in seen if 'outside' in path or '\0' in path]
    assert [job['item_id'] for job in _jobs(db)] == [good]
    state = json.loads(db.execute("SELECT value FROM main.meta WHERE key='move_files'").fetchone()[0])
    assert state['no_fetch'] == 3
    [message] = [r.getMessage() for r in caplog.records if r.name == move_files.__name__]
    assert '\n' not in message and 'a\\nb.jpg' in message


@pytest.mark.parametrize('case', ['moved_on', 'storage'])
def test_own_files_are_not_listed_without_a_saved_end(coll, db, monkeypatch, tmp_path, caplog, case):
    item = coll.project(coll.item('sets', NUMBER))
    db.execute('INSERT INTO main.photo(id, item_id, local_path, created_at) VALUES(1, ?, ?, ?)',
               (item, 'data/images/own/p.jpg', '2027-01-01T00:00:00Z'))
    db.commit()
    _taken_in(db)
    real = move_files._save

    def save(save_db, mark, raw, state, work=None):
        if state['stage'] != 'done':
            return real(save_db, mark, raw, state, work)
        if case == 'storage':
            (media.media_root(db) / 'data').rename(tmp_path / 'away')
            return real(save_db, mark, raw, state, work)
        with transaction(save_db):                          # another process finished first
            move_files._store(save_db, state)
        return False

    monkeypatch.setattr(move_files, '_save', save)
    with caplog.at_level(logging.WARNING, logger=move_files.__name__):
        assert move_files.look(db) is (case == 'moved_on')
    assert 'of your own files' not in caplog.text


def test_a_later_take_in_does_not_queue_a_colour_twice(coll, db):
    brick = coll.project(coll.item('parts', '3001'))
    _picture(db, brick, coll.colour('4'), shade='red').unlink()
    white = _picture(db, brick, coll.colour('15'), shade='white')
    _taken_in(db)
    assert move_files.look(db)
    _taken_in(db, at='2027-02-01T00:00:00Z')
    assert move_files.look(db)
    assert len(_jobs(db)) == 1
    white.unlink()
    _taken_in(db, at='2027-03-01T00:00:00Z')
    assert move_files.look(db)
    _, second = _jobs(db)
    assert json.loads(second['payload'])['missing'] == [coll.colour('15')]
