"""#2045: after a move file was taken in, missing pictures and 3D models are fetched again and the user's own missing files are listed."""
from contextlib import closing
import errno
import json
import logging
import os
from pathlib import Path
import subprocess
import sys

import pytest

from brickwork.core import drainer, media, model_convert, models3d, move_files, omr_source, pictures, pipeline
from brickwork.core.connect import connect
from brickwork.core.sources import images
from brickwork.core.transaction import transaction
from tests.app4 import coll, pair  # noqa: F401
from tests.model3d_helpers import add_model
from tests.sources4 import Pictures, add_picture_url, png, unkeyed
from tests.test_model_fetch import LIST, MAIN, MODEL, NUMBER, FakeOmr, _list, clock  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
RED_URL = 'https://cdn.rebrickable.com/media/parts/elements/red.png'
WHITE_URL = 'https://cdn.rebrickable.com/media/parts/elements/white.png'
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


def _picture(db, item, colour=None, *, shade, source='rebrickable_dump', kind='part'):
    """A stored picture; `shade` makes its bytes, and so its file, its own."""
    relative = images.store(db, media.media_root(db), source, item, kind, png(shade), color_id=colour)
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


def test_without_a_model_source_and_for_items_without_one(coll, db, pair, monkeypatch, tmp_path):
    monkeypatch.setattr(omr_source, 'ADAPTER', None)
    item = coll.project(coll.item('sets', NUMBER))
    model = add_model(db, item, tmp_path=tmp_path)
    db.commit()
    root = media.media_root(db)
    (root / model['source_path']).unlink()
    (root / model['glb_path']).unlink()
    mystery = coll.local('gear', 'Mystery thing')
    custom = coll.project(coll.item('sets', '1000-2'))
    _picture(db, mystery, shade='blue', kind='gear').unlink()
    _picture(db, custom, shade='green', kind='set').unlink()
    monkeypatch.setattr(move_files.custom_items, 'without', lambda db, ids: [i for i in ids if i != custom])
    _taken_in(db)
    _start(pair)
    assert models3d.stored_row(db, model['id'])['state'] == 'found'
    assert _jobs(db, 'omr') == [] and _jobs(db) == []


def test_a_dead_row_of_another_source_goes_when_the_picture_is_back(coll, db, pair):
    brick, red = coll.project(coll.item('parts', '3001')), coll.colour('4')
    add_picture_url(pair, brick, red, RED_URL)
    _picture(db, brick, red, shade='blue', source='bricklink').unlink()
    _taken_in(db)
    _start(pair)
    [row] = db.execute('SELECT source, local_path FROM main.picture WHERE item_id=?', (brick,)).fetchall()
    assert row['source'] == 'rebrickable_dump'
    assert (media.media_root(db) / row['local_path']).is_file()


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


def test_a_dead_row_is_removed_with_the_new_row_and_named_in_the_audit(coll, db, pair, fake_pictures, monkeypatch):
    brick, red, _ = _dead_row(coll, db, pair)
    events = []
    monkeypatch.setattr('brickwork.core.admin.audit', lambda *args: events.append(args))
    _fetch(db, brick, fake_pictures, {'missing': [red]})
    assert _sources(db, brick) == ['rebrickable_dump']
    [(_, _, action, old, _)] = events
    assert action == 'stored' and [row['source'] for row in old] == ['bricklink']


@pytest.mark.parametrize('case', ['unknown_source', 'own_folder', 'unreadable', 'dangling_link'])
def test_a_row_that_may_not_be_dead_stays(coll, db, pair, fake_pictures, monkeypatch, tmp_path, case):
    brick, red, path = _dead_row(coll, db, pair)
    kept = 'bricklink'
    if case == 'unknown_source':
        kept = 'own_test'
        db.execute("INSERT INTO source(id, name, kind) VALUES('own_test', 'Own test', 'file')")
        db.execute("UPDATE main.picture SET source='own_test' WHERE item_id=?", (brick,))
    elif case == 'own_folder':
        db.execute("UPDATE main.picture SET local_path='data/images/own/gone.png' WHERE item_id=?", (brick,))
    elif case == 'unreadable':
        real = os.lstat

        def lstat(name, *args, **kwargs):
            if os.fspath(name) == os.fspath(path):
                raise PermissionError(13, 'denied')
            return real(name, *args, **kwargs)

        monkeypatch.setattr(images.os, 'lstat', lstat)
    else:
        path.symlink_to(tmp_path / 'nowhere')
    db.commit()
    _fetch(db, brick, fake_pictures, {'missing': [red]})
    assert _sources(db, brick) == sorted([kept, 'rebrickable_dump'])


def test_a_failed_download_leaves_all_rows(coll, db, pair, fake_pictures):
    brick, red, _ = _dead_row(coll, db, pair)
    before = _dump(db, 'picture')
    fake_pictures.by_url[RED_URL] = OSError('down')
    with pytest.raises(pipeline.StepFailed):
        _fetch(db, brick, fake_pictures, {'missing': [red]})
    assert _dump(db, 'picture') == before


def test_an_error_before_the_commit_leaves_the_old_rows(coll, db, pair, fake_pictures, monkeypatch):
    brick, red, _ = _dead_row(coll, db, pair)
    _picture(db, brick, red, shade='green').unlink()
    before = _dump(db, 'picture')
    assert len(before) == 2

    def broken(*args):
        raise RuntimeError('no audit')

    monkeypatch.setattr('brickwork.core.admin.audit', broken)
    with pytest.raises(RuntimeError):
        _fetch(db, brick, fake_pictures, {'missing': [red]})
    assert _dump(db, 'picture') == before


def test_the_new_file_is_durable_before_a_row_is_removed(coll, db, pair, fake_pictures, monkeypatch):
    brick, red, _ = _dead_row(coll, db, pair)
    seen = []
    real = os.replace

    def replace(old, new):
        seen.append(('replace', Path(old)))
        real(old, new)

    monkeypatch.setattr(images.swap, 'fsync', lambda path, directory=False: seen.append(('folder' if directory else 'file', Path(path))))
    monkeypatch.setattr(images.os, 'replace', replace)
    db.set_trace_callback(lambda sql: seen.append(('delete', None)) if sql.startswith('DELETE FROM picture WHERE id=') else None)
    _fetch(db, brick, fake_pictures, {'missing': [red]})
    db.set_trace_callback(None)
    new = media.media_root(db) / db.execute('SELECT local_path FROM main.picture WHERE item_id=?', (brick,)).fetchone()[0]
    assert [kind for kind, _ in seen] == ['file', 'replace', *['folder'] * 5, 'delete']
    assert seen[0][1] == seen[1][1]
    assert [path for kind, path in seen if kind == 'folder'] == list(new.parents)[:5]


@pytest.mark.parametrize('refused', ['file', 'folder'])
def test_a_disk_that_refuses_fsync_still_gets_the_picture(coll, db, pair, fake_pictures, monkeypatch, refused):
    brick, red, _ = _dead_row(coll, db, pair)

    def fsync(path, directory=False):
        if directory == (refused == 'folder'):
            raise OSError(errno.EINVAL, 'Invalid argument')

    monkeypatch.setattr(images.swap, 'fsync', fsync)
    _fetch(db, brick, fake_pictures, {'missing': [red]})
    assert _sources(db, brick) == ['bricklink', 'rebrickable_dump']
    new = db.execute("SELECT local_path FROM main.picture WHERE item_id=? AND source='rebrickable_dump'", (brick,)).fetchone()[0]
    assert (media.media_root(db) / new).is_file()


def test_an_ordinary_download_keeps_other_rows_and_does_not_fsync(coll, db, pair, fake_pictures, monkeypatch):
    brick, red, _ = _dead_row(coll, db, pair)
    coll.add_stock('part', brick, colour=red)
    synced = []
    monkeypatch.setattr(images.swap, 'fsync', lambda *args, **kwargs: synced.append(args))
    _fetch(db, brick, fake_pictures, {'refresh': True})
    assert fake_pictures.asked == [RED_URL]
    assert _sources(db, brick) == ['bricklink', 'rebrickable_dump']
    assert synced == []
