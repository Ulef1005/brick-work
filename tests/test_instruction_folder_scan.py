"""The scan of the instruction folder (#1458) and the user's actions on its files. The folder is only read."""
from contextlib import closing, nullcontext
import json
import os
from pathlib import Path
import stat
from types import SimpleNamespace

import pytest

from tests.app4 import coll, pair, world  # noqa: F401
from tests.test_instruction_folder_serve import folder, snapshot  # noqa: F401
from tests.test_instruction_thumbnails import attach, pdf
from brickwork.core import collection, custom_items, drainer, instruction_folder, instruction_scan as scans, instruction_thumbnails as thumbs
from brickwork.core import instruction_folder_page
from brickwork.core.connect import connect
from brickwork.core.media import media_root
from brickwork.core.transaction import transaction

CONTENT = b'%PDF-1.4\nsynthetic\n'
STAMP = 1_700_000_000_000_000_000


def put(folder, name, content=CONTENT, mtime=STAMP):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.utime(path, ns=(mtime, mtime))
    return path


def move(folder, old, new):
    (folder / new).parent.mkdir(parents=True, exist_ok=True)
    (folder / old).rename(folder / new)


def own(coll, key='1000-1'):
    item = coll.item('sets', key)
    coll.add_wish(item)
    return item


def rows(coll):
    return {r['path']: dict(r) for r in coll.db.execute('SELECT * FROM instruction_folder_file')}


def files(coll):
    return [dict(r) for r in coll.db.execute('SELECT * FROM instruction_file ORDER BY id')]


def count(coll, table):
    return coll.db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]


def preview_jobs(coll):
    return coll.db.execute('SELECT count(*) FROM job WHERE kind=?', (thumbs.KIND,)).fetchone()[0]


def finish_jobs(coll):
    coll.sql("UPDATE job SET state='done'")
    coll.sql("UPDATE job_step SET state='done'")


def run_scan(coll):
    job = scans.queue_scan(coll.db)
    scans.Scans(coll.db).drain()
    return scans.Scans(coll.db).status(job)


def foreign_keys_hold(coll):
    return not coll.db.execute('PRAGMA foreign_key_check').fetchall()


# ---------- linking ----------

def test_owned_set_is_linked(coll, folder):
    coll.add_copy('1000-1')
    put(folder, 'Castle 1000-1.pdf')
    result = scans.scan(coll.db)
    assert result['linked'] == 1 and result['new'] == 1 and result['to_assign'] == 0
    [file] = files(coll)
    assert file['item_id'] == coll.item('sets', '1000-1') and file['label'] == 'Castle 1000-1'
    assert rows(coll)['Castle 1000-1.pdf']['file_id'] == file['id']


def test_wished_set_is_linked(coll, folder):
    item = own(coll)
    put(folder, '1000-1.pdf')
    assert scans.scan(coll.db)['linked'] == 1
    assert files(coll)[0]['item_id'] == item


def test_linking_writes_no_pdf_and_queues_the_preview(coll, folder):
    own(coll)
    put(folder, '1000-1.pdf')
    scans.scan(coll.db)
    [file] = files(coll)
    assert file['path'].startswith(instruction_folder.LINKED_PREFIX)
    assert not (media_root(coll.db) / file['path']).exists()
    assert preview_jobs(coll) == 1


def test_unowned_set_is_listed_and_no_item_is_made(coll, folder):
    item = coll.item('sets', '1000-2')
    put(folder, '1000-2.pdf')
    result = scans.scan(coll.db)
    assert result['linked'] == 0 and result['to_assign'] == 1
    assert coll.db.execute('SELECT 1 FROM main.item WHERE id=?', (item,)).fetchone() is None


def test_a_set_without_a_catalogue_number_is_not_matched(coll, folder):
    coll.add_wish(coll.local('set', 'Own build', born_key='9999-1', namespace='S'))
    put(folder, '9999-1.pdf')
    assert scans.scan(coll.db)['linked'] == 0


def test_a_local_set_with_a_catalogue_number_is_not_matched(coll, folder):
    coll.add_wish(coll.local('set', 'Own build', born_key='1000-2', namespace='S'))
    put(folder, '1000-2.pdf')
    result = scans.scan(coll.db)
    assert result['linked'] == 0 and result['to_assign'] == 1
    assert not scans.suggested(scans.to_assign(coll.db)) and not files(coll)


def test_a_custom_set_is_never_matched(coll, folder):
    custom_items.add(coll.db, name='Harbour', number='MOC-100', via='cli', actor=None)
    put(folder, 'MOC-100.pdf')
    result = scans.scan(coll.db)
    assert result['linked'] == 0 and result['to_assign'] == 1
    assert list(rows(coll)) == ['MOC-100.pdf'] and not files(coll)


def test_an_archived_copy_does_not_count(coll, folder):
    copy = coll.add_copy('1000-1')
    coll.sql('UPDATE copy SET archived_at=? WHERE id=?', ('2026-10-27T00:00:00.000Z', copy))
    put(folder, '1000-1.pdf')
    assert scans.scan(coll.db)['linked'] == 0


def test_a_set_added_later_is_linked(coll, folder):
    put(folder, '1000-1.pdf')
    assert scans.scan(coll.db)['linked'] == 0
    own(coll)
    result = scans.scan(coll.db)
    assert result['linked'] == 1 and result['new'] == 0


def test_the_same_content_twice_gives_two_links(coll, folder):
    own(coll)
    put(folder, '1000-1.pdf')
    put(folder, 'again/1000-1.pdf')
    assert scans.scan(coll.db)['linked'] == 2
    assert len({f['path'] for f in files(coll)}) == 2


def test_not_a_pdf_inside_is_linked_once_it_is_one(coll, folder):
    own(coll)
    put(folder, '1000-1.pdf', b'hello')
    result = scans.scan(coll.db)
    assert result['not_pdf'] == 1 and result['linked'] == 0 and result['to_assign'] == 1
    put(folder, '1000-1.pdf')
    assert scans.scan(coll.db)['linked'] == 1


# ---------- the walk ----------

def test_only_plain_pdfs_are_read(coll, folder, tmp_path):
    outside = put(tmp_path, 'outside/x.pdf')
    put(folder, 'a.pdf')
    put(folder, 'B.PDF')
    put(folder, 'sub/deeper/c.pdf')
    put(folder, 'notes.txt')
    put(folder, '._a.pdf')
    put(folder, '.Trash/d.pdf')
    (folder / 'link.pdf').symlink_to(outside)
    (folder / 'linked').symlink_to(outside.parent)
    os.mkfifo(folder / 'pipe.pdf')
    found = scans.read_folder(coll.db)
    assert list(found.files) == ['B.PDF', 'a.pdf', 'sub/deeper/c.pdf']
    assert found.complete and not found.limited and found.files['a.pdf'] == (len(CONTENT), STAMP)


def test_no_descriptor_stays_open(coll, folder, monkeypatch):
    put(folder, 'a/b/c.pdf')
    put(folder, 'd/e.pdf')
    opened, most = set(), []
    real_open, real_close = os.open, os.close

    def noting_open(*args, **kwargs):
        descriptor = real_open(*args, **kwargs)
        opened.add(descriptor)
        most.append(len(opened))
        return descriptor

    def noting_close(descriptor):
        opened.discard(descriptor)
        real_close(descriptor)

    with monkeypatch.context() as watched:
        watched.setattr(os, 'open', noting_open)
        watched.setattr(os, 'close', noting_close)
        scans.read_folder(coll.db)
    assert most and not opened and max(most) <= 2      # a parent and its child while walking down


def test_names_that_are_not_utf8_are_counted(coll, folder):
    try:
        with open(os.fsencode(folder) + b'/bad\xff.pdf', 'wb') as file:
            file.write(CONTENT)
    except OSError:
        pytest.skip('this file system (APFS for example) refuses names that are not UTF-8, '
                    'and test_surrogate_names_are_counted covers the counting there')
    found = scans.read_folder(coll.db)
    assert found.not_utf8 == 1 and not found.files and found.complete


def test_surrogate_names_are_counted(coll, folder, monkeypatch):
    info = SimpleNamespace(st_size=4, st_mtime_ns=2 ** 70)
    entries = [SimpleNamespace(name=name, is_symlink=lambda: False, is_dir=lambda follow_symlinks: False,
                               is_file=lambda follow_symlinks: True, stat=lambda follow_symlinks: info)
               for name in ('bad\udcff.pdf', 'good.pdf')]
    with monkeypatch.context() as patched:
        patched.setattr(scans.os, 'scandir', lambda descriptor: nullcontext(entries))
        found = scans.read_folder(coll.db)
    assert found.not_utf8 == 1 and found.files == {'good.pdf': (4, 0)}


def test_the_limit_stops_the_scan(coll, folder, monkeypatch):
    monkeypatch.setattr(scans, 'LIMIT', 3)
    for name in ('a', 'b', 'c'):
        put(folder, f'{name}.pdf')
    assert not scans.read_folder(coll.db).limited
    put(folder, 'd.pdf')
    found = scans.read_folder(coll.db)
    assert found.limited and not found.complete and list(found.files) == ['a.pdf', 'b.pdf', 'c.pdf']


def test_only_matched_files_are_opened_among_many(coll, folder, monkeypatch):
    own(coll)
    matched = ['one/1000-1.pdf', 'two/1000-1.pdf', 'three/deep/1000-1.pdf']
    for name in matched:
        put(folder, name)
    for part in ('one', 'two'):
        for number in range((scans.LIMIT - len(matched)) // 2):
            os.close(os.open(folder / part / f'doc{number}.pdf', os.O_CREAT | os.O_WRONLY, 0o644))
    os.close(os.open(folder / 'two' / 'last.pdf', os.O_CREAT | os.O_WRONLY, 0o644))
    opened, real = [], scans.open_file

    def note(path, folder=None):
        opened.append(path)
        return real(path, folder)

    monkeypatch.setattr(scans, 'open_file', note)
    result = scans.scan(coll.db)
    assert result['found'] == scans.LIMIT and not result['limited'] and result['linked'] == 3
    assert sorted(opened) == sorted(matched)


# ---------- missing, returned, changed ----------

def test_complete_scan_marks_missing(coll, folder):
    put(folder, 'a.pdf').unlink()
    put(folder, 'b.pdf')
    scans.scan(coll.db)
    (folder / 'notes.txt').write_text('kept')
    (folder / 'b.pdf').unlink()
    assert scans.scan(coll.db)['missing'] == 1
    assert rows(coll)['b.pdf']['missing_at']
    assert scans.scan(coll.db)['missing'] == 0


def test_incomplete_scan_marks_nothing_missing(coll, folder):
    if os.geteuid() == 0:
        pytest.skip("root ignores the folder's permissions, so nothing would be unreadable")
    put(folder, 'locked/a.pdf')
    scans.scan(coll.db)
    (folder / 'locked').chmod(0)
    try:
        result = scans.scan(coll.db)
    finally:
        (folder / 'locked').chmod(0o755)
    assert not result['complete'] and result['missing'] == 0
    assert rows(coll)['locked/a.pdf']['missing_at'] is None


def test_unreachable_folder_fails_and_changes_nothing(coll, folder, tmp_path):
    put(folder, 'a.pdf')
    scans.scan(coll.db)
    before = rows(coll)
    folder.rename(tmp_path / 'aside')
    job = run_scan(coll)
    assert job['state'] == 'failed' and job['error'] == scans.NO_FOLDER
    assert rows(coll) == before


@pytest.mark.parametrize('only_dot', [False, True])
def test_empty_folder_fails_when_files_were_known(coll, folder, only_dot):
    own(coll)
    linked = put(folder, '1000-1.pdf')
    listed = put(folder, 'other.pdf')
    scans.scan(coll.db)
    linked.unlink()
    listed.unlink()
    if only_dot:
        (folder / '.DS_Store').write_bytes(b'finder')
    before = rows(coll), files(coll)
    with pytest.raises(instruction_folder.FolderError) as refused:
        scans.scan(coll.db)
    assert refused.value.reason == 'empty'
    job = run_scan(coll)
    assert job['state'] == 'failed' and job['error_code'] == 'source_error' and job['error'] == scans.EMPTY_FOLDER
    assert (rows(coll), files(coll)) == before


def test_empty_folder_fails_with_only_an_ignored_row(coll, folder):
    path = put(folder, 'a.pdf')
    scans.scan(coll.db)
    scans.ignore(coll.db, rows(coll)['a.pdf']['id'], True)
    path.unlink()
    before = rows(coll)
    with pytest.raises(instruction_folder.FolderError) as refused:
        scans.scan(coll.db)
    assert refused.value.reason == 'empty'
    job = run_scan(coll)
    assert job['state'] == 'failed' and job['error'] == scans.EMPTY_FOLDER
    assert rows(coll) == before


def test_empty_folder_succeeds_without_live_rows(coll, folder):
    job = run_scan(coll)
    assert job['state'] == 'done'
    assert [s['error'] for s in job['steps']] == ['No PDFs found']
    path = put(folder, 'a.pdf')
    scans.scan(coll.db)
    path.unlink()
    (folder / 'notes.txt').write_text('still here')
    assert scans.scan(coll.db)['missing'] == 1
    assert rows(coll)['a.pdf']['missing_at']
    (folder / 'notes.txt').unlink()
    job = run_scan(coll)
    assert job['state'] == 'done'
    assert [s['error'] for s in job['steps']] == ['No PDFs found']


def test_one_file_left_marks_the_others_missing(coll, folder):
    put(folder, 'a.pdf')
    put(folder, 'b.pdf')
    scans.scan(coll.db)
    (folder / 'a.pdf').unlink()
    assert scans.scan(coll.db)['missing'] == 1
    assert rows(coll)['a.pdf']['missing_at'] and rows(coll)['b.pdf']['missing_at'] is None


def test_returned_file_queues_its_preview_again(coll, folder, tmp_path):
    own(coll)
    path = put(folder, '1000-1.pdf')
    scans.scan(coll.db)
    finish_jobs(coll)
    (folder / 'notes.txt').write_text('kept')
    path.rename(tmp_path / 'aside.pdf')
    scans.scan(coll.db)
    (tmp_path / 'aside.pdf').rename(path)
    result = scans.scan(coll.db)
    assert result['returned'] == 1 and result['linked'] == 0
    assert rows(coll)['1000-1.pdf']['missing_at'] is None and preview_jobs(coll) == 2


def test_changed_file_queues_its_preview_once(coll, folder, monkeypatch):
    own(coll)
    path = put(folder, '1000-1.pdf')
    scans.scan(coll.db)
    (folder / 'notes.txt').write_text('kept')
    path.unlink()
    scans.scan(coll.db)
    put(folder, '1000-1.pdf', CONTENT + b'more', STAMP + 10 ** 9)
    queued = []
    monkeypatch.setattr(thumbs, 'queue', lambda db, identifier: queued.append(identifier))
    result = scans.scan(coll.db)
    row = rows(coll)['1000-1.pdf']
    assert result['changed'] == 1 and result['returned'] == 1 and queued == [row['file_id']]
    assert (row['size'], row['mtime_ns']) == (len(CONTENT) + 4, STAMP + 10 ** 9)


# ---------- moves ----------

@pytest.mark.parametrize('state', ['linked', 'ignored', 'open'])
def test_a_move_is_followed(coll, folder, state):
    if state == 'linked':
        own(coll)
    put(folder, '1000-1.pdf')
    scans.scan(coll.db)
    if state == 'ignored':
        scans.ignore(coll.db, rows(coll)['1000-1.pdf']['id'], True)
    before = rows(coll)['1000-1.pdf']
    move(folder, '1000-1.pdf', 'sorted/1000-1.pdf')
    result = scans.scan(coll.db)
    assert result['moved'] == 1 and result['new'] == 0 and result['missing'] == 0
    assert rows(coll) == {'sorted/1000-1.pdf': dict(before, path='sorted/1000-1.pdf')}


def test_two_files_that_fit_are_not_followed(coll, folder):
    put(folder, 'a/x.pdf')
    scans.scan(coll.db)
    (folder / 'a/x.pdf').unlink()
    put(folder, 'b/x.pdf')
    put(folder, 'c/x.pdf')
    result = scans.scan(coll.db)
    assert result['moved'] == 0 and result['new'] == 2 and result['missing'] == 1


def test_two_rows_that_fit_are_not_followed(coll, folder):
    put(folder, 'a/x.pdf')
    put(folder, 'b/x.pdf')
    scans.scan(coll.db)
    (folder / 'a/x.pdf').unlink()
    (folder / 'b/x.pdf').unlink()
    put(folder, 'c/x.pdf')
    result = scans.scan(coll.db)
    assert result['moved'] == 0 and result['new'] == 1 and result['missing'] == 2


def test_incomplete_scan_holds_a_possible_move_back(coll, folder, monkeypatch):
    own(coll)
    put(folder, '1000-1.pdf')
    scans.scan(coll.db)
    move(folder, '1000-1.pdf', 'sorted/1000-1.pdf')
    real = scans.read_folder
    with monkeypatch.context() as patched:
        patched.setattr(scans, 'read_folder', lambda db, folder=None: real(db, folder)._replace(complete=False))
        result = scans.scan(coll.db)
    assert result['held'] == 1 and result['new'] == 0 and result['linked'] == 0
    assert list(rows(coll)) == ['1000-1.pdf'] and len(files(coll)) == 1
    assert scans.scan(coll.db)['moved'] == 1
    assert list(rows(coll)) == ['sorted/1000-1.pdf'] and len(files(coll)) == 1


# ---------- what stays as it is ----------

def test_ignored_stays_ignored(coll, folder):
    put(folder, '1000-1.pdf')
    scans.scan(coll.db)
    scans.ignore(coll.db, rows(coll)['1000-1.pdf']['id'], True)
    own(coll)
    result = scans.scan(coll.db)
    assert result['linked'] == 0 and result['to_assign'] == 0 and not files(coll)


def test_a_removed_file_is_not_linked_again(coll, folder):
    own(coll)
    put(folder, '1000-1.pdf')
    scans.scan(coll.db)
    coll.sql('UPDATE instruction_file SET archived_at=?', ('2026-10-27T00:00:00.000Z',))
    before = rows(coll)
    assert scans.scan(coll.db)['linked'] == 0
    assert rows(coll) == before and len(files(coll)) == 1 and files(coll)[0]['archived_at']


@pytest.mark.parametrize('action', ['ignore', 'assign'])
def test_a_row_changed_during_the_scan_is_not_overwritten(coll, folder, monkeypatch, action):
    put(folder, '1000-1.pdf')
    scans.scan(coll.db)
    own(coll)
    other = own(coll, '1000-2')
    identifier = rows(coll)['1000-1.pdf']['id']
    real = scans.open_file

    def meanwhile(path, folder=None):
        monkeypatch.setattr(scans, 'open_file', real)
        if action == 'ignore':
            scans.ignore(coll.db, identifier, True)
        else:
            scans.assign(coll.db, identifier, other)
        return real(path, folder)

    monkeypatch.setattr(scans, 'open_file', meanwhile)
    assert scans.scan(coll.db)['linked'] == 0
    row = rows(coll)['1000-1.pdf']
    if action == 'ignore':
        assert row['ignored_at'] and not files(coll)
    else:
        assert [(f['id'], f['item_id']) for f in files(coll)] == [(row['file_id'], other)]


def test_no_transaction_while_reading_or_opening(coll, folder, monkeypatch):
    own(coll)
    put(folder, 'sub/1000-1.pdf')
    seen = []

    def outside(real):
        def checked(*args, **kwargs):
            assert not coll.db.in_transaction
            seen.append(real.__name__)
            return real(*args, **kwargs)
        return checked

    for name in ('read_folder', 'open_directory', 'open_file'):
        monkeypatch.setattr(scans, name, outside(getattr(scans, name)))
    assert scans.scan(coll.db)['linked'] == 1
    assert set(seen) == {'read_folder', 'open_directory', 'open_file'}


def test_a_read_only_folder_is_scanned_and_left_alone(coll, folder):
    own(coll)
    put(folder, 'sub/1000-1.pdf').chmod(0o444)
    put(folder, 'other.pdf').chmod(0o444)
    before = snapshot(folder)
    (folder / 'sub').chmod(0o555)
    folder.chmod(0o555)
    try:
        assert scans.scan(coll.db)['linked'] == 1
        assert snapshot(folder) == before and stat.S_IMODE(folder.stat().st_mode) == 0o555
    finally:
        folder.chmod(0o755)
        (folder / 'sub').chmod(0o755)


# ---------- the job ----------

def test_no_catalogue_fails_and_changes_nothing(coll, folder, pair):
    put(folder, 'a.pdf')
    job = scans.queue_scan(coll.db)
    (pair.parent / 'catalogue.db').rename(pair.parent / 'aside.db')
    with closing(connect(pair, require_catalogue=False)) as db:
        scans.Scans(db).drain()
        found = scans.Scans(db).status(job)
    assert found['state'] == 'failed' and found['error'] == scans.NO_CATALOGUE
    assert found['error_code'] == 'source_not_configured' and not rows(coll)


def test_queue_scan_gives_one_job_and_the_drainer_runs_it(coll, folder, pair):
    put(folder, 'a.pdf')
    job = scans.queue_scan(coll.db)
    assert scans.queue_scan(coll.db) == job
    assert drainer.poll_delay(coll.db) == 1
    drainer.drain_once(pair)
    found = scans.Scans(coll.db).status(job)
    assert found['state'] == 'done' and json.loads(found['payload'])['result']['found'] == 1
    assert [(s['state'], s['count'], s['error']) for s in found['steps']] == [('done', 1, '1 PDF found · 1 to assign')]


@pytest.mark.parametrize('how', ['queue_retry', 'runner_for'])
def test_a_failed_scan_runs_again(coll, folder, tmp_path, how):
    folder.rename(tmp_path / 'aside')
    job = run_scan(coll)['id']
    (tmp_path / 'aside').rename(folder)
    if how == 'queue_retry':
        scans.Scans(coll.db).queue_retry(job)
        scans.Scans(coll.db).drain()
    else:
        runner = thumbs.runner_for(coll.db, scans.KIND)
        assert isinstance(runner, scans.Scans)
        runner.retry(job)
    assert scans.Scans(coll.db).status(job)['state'] == 'done'


@pytest.mark.parametrize('step', ['queued', 'running'])
def test_a_failed_job_reads_as_failed_before_its_step_does(coll, folder, step):
    job = scans.queue_scan(coll.db)
    coll.sql("UPDATE job SET state='failed' WHERE id=?", (job,))
    coll.sql('UPDATE job_step SET state=? WHERE job_id=?', (step, job))
    found = instruction_folder_page.state(coll.db)
    assert found['status'] == 'failed' and found['message'] == scans.STOPPED


# ---------- the user's actions ----------

def test_assign_undo_and_assign_again(coll, folder):
    item = own(coll)
    put(folder, 'castle.pdf')
    scans.scan(coll.db)
    identifier = rows(coll)['castle.pdf']['id']
    event = scans.assign(coll.db, identifier, item)
    assert rows(coll)['castle.pdf']['file_id'] == files(coll)[0]['id']
    collection.undo(coll.db, event)
    assert rows(coll)['castle.pdf']['file_id'] is None and not files(coll) and foreign_keys_hold(coll)
    assert [r['path'] for r in scans.to_assign(coll.db)] == ['castle.pdf']
    scans.assign(coll.db, identifier, item)
    assert len(files(coll)) == 1


def test_assign_suggested_is_one_event_and_one_undo(coll, folder):
    put(folder, '1000.pdf')
    put(folder, 'more/1000.pdf')
    put(folder, 'broken/1000.pdf', b'nope')
    put(folder, 'nothing.pdf')
    own(coll)
    scans.scan(coll.db)
    assert [r['match'].kind for r in scans.to_assign(coll.db) if r['path'] == '1000.pdf'] == ['suggested']
    events = count(coll, "event WHERE entity_kind='collection'")
    result = scans.assign_suggested(coll.db)
    assert (result.linked, result.not_pdf, result.left_out, result.left) == (2, 1, 0, 0) and len(files(coll)) == 2
    assert count(coll, "event WHERE entity_kind='collection'") == events + 1
    collection.undo(coll.db, result.event_id)
    assert not files(coll) and len(scans.to_assign(coll.db)) == 4 and foreign_keys_hold(coll)


def test_suggested_skips_unclear_versions(coll, folder):
    own(coll)
    for name in ('1000.pdf', '1000-2a.pdf', '1000-02.pdf', '1000-2-1.pdf'):
        put(folder, name)
    scans.scan(coll.db)
    waiting = scans.to_assign(coll.db)
    assert [r['path'] for r in waiting] == ['1000-02.pdf', '1000-2-1.pdf', '1000-2a.pdf', '1000.pdf']
    clear = scans.suggested(waiting)
    assert [r['path'] for r in clear] == ['1000.pdf']
    result = scans.assign_suggested(coll.db)
    assert (result.linked, result.not_pdf, result.left_out, result.left) == (len(clear), 0, 0, 0)
    assert [rows(coll)['1000.pdf']['file_id']] == [f['id'] for f in files(coll)]
    assert not scans.suggested(scans.to_assign(coll.db))
    before = files(coll), count(coll, 'event')
    with pytest.raises(ValueError) as refused:
        scans.assign_suggested(coll.db)
    assert str(refused.value) == scans.NO_SUGGESTION
    assert (files(coll), count(coll, 'event')) == before


def test_assign_suggested_limit_and_undo(coll, folder, monkeypatch):
    own(coll)
    put(folder, '0/1000.pdf', b'nope')
    for name in ('a', 'b', 'c', 'd', 'e'):
        put(folder, f'{name}/1000.pdf')
    scans.scan(coll.db)
    monkeypatch.setattr(scans, 'ASSIGN_LIMIT', 3)
    events = count(coll, "event WHERE entity_kind='collection'")
    first = scans.assign_suggested(coll.db)
    assert (first.linked, first.not_pdf, first.left_out, first.left) == (3, 1, 0, 2)
    assert count(coll, "event WHERE entity_kind='collection'") == events + 1
    second = scans.assign_suggested(coll.db)
    assert (second.linked, second.not_pdf, second.left_out, second.left) == (2, 1, 0, 0)
    assert second.event_id != first.event_id
    assert count(coll, "event WHERE entity_kind='collection'") == events + 2
    collection.undo(coll.db, second.event_id)
    assert len(files(coll)) == 3
    collection.undo(coll.db, first.event_id)
    assert not files(coll)


def test_assign_suggested_time_limit(coll, folder, monkeypatch):
    own(coll)
    for name in ('a', 'b', 'c', 'd', 'e'):
        put(folder, f'{name}/1000.pdf')
    scans.scan(coll.db)
    clock, step, opened, real = [0], [4], [], scans.open_file
    monkeypatch.setattr(scans, 'monotonic', lambda: clock[0])

    def timed(path, folder=None):
        assert not coll.db.in_transaction
        opened.append(path)
        clock[0] += step[0]
        return real(path, folder)

    monkeypatch.setattr(scans, 'open_file', timed)
    first = scans.assign_suggested(coll.db)
    assert len(opened) == 3 and (first.linked, first.left) == (3, 2)
    opened.clear()
    clock[0], step[0] = 0, 60
    second = scans.assign_suggested(coll.db)
    assert len(opened) == 1 and (second.linked, second.left) == (1, 1)


@pytest.mark.parametrize('what', ['ignore', 'merge'])
def test_assign_suggested_reads_the_matcher_once_and_leaves_out_changes(coll, folder, monkeypatch, what):
    item = own(coll)
    put(folder, 'a/1000.pdf')
    put(folder, 'b/1000.pdf')
    scans.scan(coll.db)
    first_id = rows(coll)['a/1000.pdf']['id']
    calls, real_matcher, real_open = 0, scans._matcher, scans.open_file

    def counted_matcher(db):
        nonlocal calls
        calls += 1
        return real_matcher(db)

    def meanwhile(path, folder=None):
        monkeypatch.setattr(scans, 'open_file', real_open)
        if what == 'ignore':
            scans.ignore(coll.db, first_id, True)
        else:
            monkeypatch.setattr(scans, '_unmerged', lambda db, target: target != item)
        return real_open(path, folder)

    monkeypatch.setattr(scans, '_matcher', counted_matcher)
    monkeypatch.setattr(scans, 'open_file', meanwhile)
    if what == 'ignore':
        result = scans.assign_suggested(coll.db)
        assert (result.linked, result.not_pdf, result.left_out, result.left) == (1, 0, 1, 0)
    else:
        with pytest.raises(ValueError) as refused:
            scans.assign_suggested(coll.db)
        assert str(refused.value) == scans.assigned_text(scans.Assigned(None, 0, 0, 2, 0))
        assert not files(coll)
    assert calls == 1


@pytest.mark.parametrize('how', ['one', 'all'])
def test_a_file_moved_by_a_scan_during_the_tap_is_not_linked(coll, folder, monkeypatch, how):
    item = own(coll)
    path = put(folder, 'a/1000.pdf')
    scans.scan(coll.db)
    identifier, real_open = rows(coll)['a/1000.pdf']['id'], scans.open_file

    def meanwhile(name, root=None):
        descriptor = real_open(name, root)
        monkeypatch.setattr(scans, 'open_file', real_open)
        (folder / 'b').mkdir()
        path.rename(folder / 'b' / '1000.pdf')
        assert scans.scan(coll.db)['moved'] == 1
        return descriptor

    monkeypatch.setattr(scans, 'open_file', meanwhile)
    with pytest.raises(ValueError) as refused:
        scans.assign(coll.db, identifier, item) if how == 'one' else scans.assign_suggested(coll.db)
    assert str(refused.value) == (scans.NOT_THERE if how == 'one' else scans.assigned_text(scans.Assigned(None, 0, 0, 1, 0)))
    row = rows(coll)['b/1000.pdf']
    assert row['id'] == identifier and row['file_id'] is None and not files(coll)


def test_assign_suggested_counts_each_outcome_and_writes_nothing_when_none_linked(coll, folder, monkeypatch):
    own(coll)
    put(folder, 'a/1000.pdf', b'nope')
    gone = put(folder, 'b/1000.pdf')
    put(folder, 'c/1000.pdf')
    put(folder, 'd/1000.pdf')
    scans.scan(coll.db)
    gone.unlink()
    changed_id = rows(coll)['c/1000.pdf']['id']
    good_id = rows(coll)['d/1000.pdf']['id']
    scans.ignore(coll.db, good_id, True)
    real_open = scans.open_file

    def meanwhile(path, folder=None):
        if path == 'c/1000.pdf':
            scans.ignore(coll.db, changed_id, True)
        return real_open(path, folder)

    monkeypatch.setattr(scans, 'open_file', meanwhile)
    events_before = count(coll, 'event')
    with pytest.raises(ValueError) as refused:
        scans.assign_suggested(coll.db)
    assert str(refused.value) == scans.assigned_text(scans.Assigned(None, 0, 1, 2, 0))
    assert not files(coll) and count(coll, 'event') == events_before + 1      # only the ignore of c/1000.pdf
    scans.ignore(coll.db, changed_id, False)
    scans.ignore(coll.db, good_id, False)
    result = scans.assign_suggested(coll.db)
    assert (result.linked, result.not_pdf, result.left_out, result.left) == (1, 1, 2, 0)


def test_folder_gone_on_assign_and_assign_suggested(coll, folder, tmp_path):
    item = own(coll)
    put(folder, '1000.pdf')
    scans.scan(coll.db)
    identifier = rows(coll)['1000.pdf']['id']
    folder.rename(tmp_path / 'aside')
    for call in (lambda: scans.assign(coll.db, identifier, item), lambda: scans.assign_suggested(coll.db)):
        with pytest.raises(ValueError) as refused:
            call()
        assert str(refused.value) == scans.NO_FOLDER


def test_nothing_to_suggest(coll, folder):
    put(folder, 'nothing.pdf')
    scans.scan(coll.db)
    with pytest.raises(ValueError, match=scans.NO_SUGGESTION):
        scans.assign_suggested(coll.db)


def test_undo_of_an_uploaded_pdf_still_archives(coll, world):
    identifier = attach(coll, world.keep, pdf())
    with transaction(coll.db):
        event = collection.receipt(coll.db, [('instruction_file', [], collection.snapshot(coll.db, 'instruction_file', [identifier]))], 'save')
    collection.undo(coll.db, event)
    assert coll.db.execute('SELECT archived_at FROM instruction_file WHERE id=?', (identifier,)).fetchone()[0]


def test_undo_after_a_move_and_a_change(coll, folder):
    item = own(coll)
    put(folder, 'castle.pdf')
    scans.scan(coll.db)
    event = scans.assign(coll.db, rows(coll)['castle.pdf']['id'], item)
    move(folder, 'castle.pdf', 'sorted/castle.pdf')
    assert scans.scan(coll.db)['moved'] == 1
    put(folder, 'sorted/castle.pdf', CONTENT + b'more', STAMP + 10 ** 9)
    assert scans.scan(coll.db)['changed'] == 1
    collection.undo(coll.db, event)
    row = rows(coll)['sorted/castle.pdf']
    assert row['file_id'] is None and (row['size'], row['mtime_ns']) == (len(CONTENT) + 4, STAMP + 10 ** 9)
    assert list(rows(coll)) == ['sorted/castle.pdf'] and not files(coll)


def test_assign_adds_a_set_that_is_only_in_the_catalogue(coll, folder):
    item = coll.item('sets', '1000-2')
    put(folder, 'castle.pdf')
    scans.scan(coll.db)
    scans.assign(coll.db, rows(coll)['castle.pdf']['id'], item)
    assert coll.db.execute('SELECT 1 FROM main.item WHERE id=?', (item,)).fetchone()
    assert files(coll)[0]['item_id'] == item


@pytest.mark.parametrize('case', ['no_row', 'linked', 'ignored', 'not_a_set', 'custom', 'not_a_pdf', 'gone'])
def test_assign_refusals(coll, folder, case):
    item = own(coll)
    path = put(folder, 'castle.pdf', b'nope' if case == 'not_a_pdf' else CONTENT)
    scans.scan(coll.db)
    identifier = rows(coll)['castle.pdf']['id']
    if case == 'no_row':
        identifier += 1000
    elif case == 'linked':
        scans.assign(coll.db, identifier, item)
    elif case == 'ignored':
        scans.ignore(coll.db, identifier, True)
    elif case == 'not_a_set':
        item = coll.item('parts', '3001')
    elif case == 'custom':
        item = custom_items.add(coll.db, name='Harbour', number='MOC-100', via='cli', actor=None)['item_id']
    elif case == 'gone':
        path.unlink()
    text = dict(no_row=scans.GONE, linked=scans.LINKED, ignored=scans.IGNORED, not_a_set=scans.NOT_A_SET, custom=scans.CUSTOM_SET,
                not_a_pdf=scans.NOT_A_PDF, gone=scans.NOT_THERE)[case]
    before = rows(coll), count(coll, 'instruction_file'), count(coll, 'event')
    with pytest.raises(ValueError) as refused:
        scans.assign(coll.db, identifier, item)
    assert str(refused.value) == text
    assert (rows(coll), count(coll, 'instruction_file'), count(coll, 'event')) == before


def test_preview_does_not_overwrite_a_reused_row_id(coll, folder, monkeypatch):
    item = own(coll)
    put(folder, 'first.pdf')
    put(folder, 'second.pdf')
    scans.scan(coll.db)
    event = scans.assign(coll.db, rows(coll)['first.pdf']['id'], item)
    [old] = files(coll)
    root = media_root(coll.db).resolve()
    old_preview = (root / old['path']).with_suffix('.thumb.png')
    seen = []

    def render(command, **kwargs):
        seen.append(command[-1])
        if len(seen) == 1:
            collection.undo(coll.db, event)
            scans.assign(coll.db, rows(coll)['second.pdf']['id'], item)
            [new] = files(coll)
            assert new['id'] == old['id'] and new['path'] != old['path']
            Path(command[-1]).write_bytes(b'old-preview')
            return
        Path(command[-1]).write_bytes(b'new-preview')

    monkeypatch.setattr(thumbs.subprocess, 'run', render)
    runner = thumbs.Thumbnails(coll.db)
    while runner.drain():
        pass
    jobs = coll.db.execute('SELECT state FROM job WHERE kind=? ORDER BY id', (thumbs.KIND,)).fetchall()
    assert [r['state'] for r in jobs] == ['done', 'done']
    assert len(seen) == 2
    [new] = files(coll)
    assert new['id'] == old['id'] and new['path'] != old['path']
    new_preview = (root / new['path']).with_suffix('.thumb.png')
    assert new['thumbnail_state'] == 'ready'
    assert new['thumbnail_path'] == new_preview.relative_to(root).as_posix()
    assert new_preview.read_bytes() == b'new-preview'
    assert not old_preview.exists()


def test_oversized_file_on_reused_row_id_fails_without_a_job(coll, folder, monkeypatch):
    item = own(coll)
    small = put(folder, 'first.pdf', CONTENT)
    large = put(folder, 'second.pdf', CONTENT + b'x' * 100)
    monkeypatch.setattr(thumbs, 'MAX_BYTES', len(CONTENT) + 10)
    scans.scan(coll.db)
    event = scans.assign(coll.db, rows(coll)['first.pdf']['id'], item)
    [old] = files(coll)
    assert small.stat().st_size < thumbs.MAX_BYTES < large.stat().st_size
    seen = []

    def render(command, **kwargs):
        seen.append(command[-1])
        collection.undo(coll.db, event)
        scans.assign(coll.db, rows(coll)['second.pdf']['id'], item)
        [new] = files(coll)
        assert new['id'] == old['id'] and new['path'] != old['path']
        Path(command[-1]).write_bytes(b'old-preview')

    monkeypatch.setattr(thumbs.subprocess, 'run', render)
    runner = thumbs.Thumbnails(coll.db)
    while runner.drain():
        pass
    assert len(seen) == 1 and preview_jobs(coll) == 1
    [new] = files(coll)
    assert new['id'] == old['id'] and new['path'] != old['path']
    assert new['thumbnail_state'] == 'failed' and new['thumbnail_path'] is None


def test_retry_of_an_old_preview_job_leaves_a_reused_row_alone(coll, folder, monkeypatch):
    item = own(coll)
    put(folder, 'first.pdf', b'%PDF corrupt')
    put(folder, 'second.pdf')
    scans.scan(coll.db)
    event = scans.assign(coll.db, rows(coll)['first.pdf']['id'], item)
    [old] = files(coll)
    runner = thumbs.Thumbnails(coll.db)
    [failed] = runner.drain()
    assert failed['state'] == 'failed'
    collection.undo(coll.db, event)
    scans.assign(coll.db, rows(coll)['second.pdf']['id'], item)
    [new] = files(coll)
    assert new['id'] == old['id'] and new['path'] != old['path']
    coll.sql("UPDATE instruction_file SET thumbnail_state='ready',thumbnail_path='data/instructions/folder/kept.thumb.png' WHERE id=?",
             (new['id'],))
    coll.sql("UPDATE job SET state='done' WHERE kind=? AND id!=?", (thumbs.KIND, failed['id']))
    coll.sql("UPDATE job_step SET state='done' WHERE job_id!=?", (failed['id'],))
    before = files(coll)
    runner.queue_retry(failed['id'])
    assert files(coll) == before
    monkeypatch.setattr(thumbs.subprocess, 'run', lambda *a, **kw: pytest.fail('old job must not render'))
    drained = runner.drain()
    assert [j['id'] for j in drained] == [failed['id']] and drained[0]['state'] == 'done'
    assert files(coll) == before
    assert [(s['state'], s['count']) for s in runner.status(failed['id'])['steps']] == [('done', 0)]


def test_old_preview_payload_renders_and_blocks_a_duplicate_job(coll, folder, monkeypatch):
    item = own(coll)
    put(folder, 'first.pdf')
    scans.scan(coll.db)
    scans.assign(coll.db, rows(coll)['first.pdf']['id'], item)
    [file] = files(coll)
    coll.sql('UPDATE job SET payload=? WHERE kind=?', (json.dumps({'file_id': file['id']}), thumbs.KIND))
    with transaction(coll.db):
        thumbs.queue(coll.db, file['id'])
    assert preview_jobs(coll) == 1
    seen = []

    def render(command, **kwargs):
        seen.append(command[-1])
        Path(command[-1]).write_bytes(b'old-form-preview')

    monkeypatch.setattr(thumbs.subprocess, 'run', render)
    [job] = thumbs.Thumbnails(coll.db).drain()
    assert job['state'] == 'done' and len(seen) == 1
    [updated] = files(coll)
    assert updated['thumbnail_state'] == 'ready'
    assert (media_root(coll.db) / updated['thumbnail_path']).read_bytes() == b'old-form-preview'


def test_ignore_and_stop_ignoring_with_undo(coll, folder):
    put(folder, 'a.pdf')
    scans.scan(coll.db)
    identifier = rows(coll)['a.pdf']['id']
    with pytest.raises(ValueError, match='This file is not ignored'):
        scans.ignore(coll.db, identifier, False)
    event = scans.ignore(coll.db, identifier, True)
    with pytest.raises(ValueError, match='This file is already ignored'):
        scans.ignore(coll.db, identifier, True)
    collection.undo(coll.db, event)
    assert rows(coll)['a.pdf']['ignored_at'] is None
    scans.ignore(coll.db, identifier, True)
    event = scans.ignore(coll.db, identifier, False)
    assert rows(coll)['a.pdf']['ignored_at'] is None
    collection.undo(coll.db, event)
    assert rows(coll)['a.pdf']['ignored_at']


def test_a_merge_keeps_the_link(coll, folder):
    from brickwork.store4 import merge
    survivor = coll.project(coll.item('sets', '1000-1'))
    loser = coll.local('set', 'Local castle', born_key='1000-1', namespace='S')
    put(folder, 'castle.pdf')
    scans.scan(coll.db)
    scans.assign(coll.db, rows(coll)['castle.pdf']['id'], loser)
    finish_jobs(coll)
    identifier = rows(coll)['castle.pdf']['file_id']
    merge.merge(coll.db, loser, survivor, via='cli')
    assert rows(coll)['castle.pdf']['file_id'] == identifier
    assert [(f['id'], f['item_id']) for f in files(coll)] == [(identifier, survivor)]
    assert scans.scan(coll.db)['linked'] == 0 and len(files(coll)) == 1


# ---------- the summary ----------

def counts(**given):
    return dict(dict(found=0, linked=0, to_assign=0, moved=0, missing=0, not_pdf=0, not_utf8=0, complete=True, limited=False), **given)


@pytest.mark.parametrize('result,text', [
    (counts(), 'No PDFs found'),
    (counts(found=1, not_pdf=1), '1 PDF found · 1 is not a PDF inside'),
    (counts(found=1204, linked=35, to_assign=12, moved=3, missing=2, not_pdf=4, not_utf8=2),
     '1,204 PDFs found · 35 linked to a set · 12 to assign · 3 moved · 2 missing · 4 are not PDFs inside · 2 with an unreadable name'),
    (counts(found=50000, limited=True, complete=False), '50,000 PDFs found · only the first 50,000 PDFs were read'),
    (counts(found=2, complete=False), '2 PDFs found · part of the folder could not be read'),
])
def test_summary(result, text):
    assert scans.summary(result) == text


@pytest.mark.parametrize('result,text', [
    (scans.Assigned(1, 500, 0, 0, 704), '500 files linked to their sets · 704 left, tap again'),
    (scans.Assigned(1, 1, 0, 0, 0), '1 file linked to its set'),
    (scans.Assigned(1, 2, 1, 0, 0), '2 files linked to their sets · 1 is not a PDF inside'),
    (scans.Assigned(1, 3, 2, 1, 4),
     '3 files linked to their sets · 2 are not PDFs inside · 1 was left out: scan the folder again · 4 left, tap again'),
    (scans.Assigned(1, 1, 0, 2, 0), '1 file linked to its set · 2 were left out: scan the folder again'),
    (scans.Assigned(None, 0, 1, 0, 0), 'No file was linked · 1 is not a PDF inside'),
    (scans.Assigned(None, 0, 0, 1, 2), 'No file was linked · 1 was left out: scan the folder again · 2 left, tap again'),
    (scans.Assigned(None, 0, 2, 3, 0), 'No file was linked · 2 are not PDFs inside · 3 were left out: scan the folder again'),
])
def test_assigned_text(result, text):
    assert scans.assigned_text(result) == text
