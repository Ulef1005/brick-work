"""#1873: the photo and the PDF of a custom set."""
from contextlib import closing
import copy as copying
import io
import json
from pathlib import Path
import sqlite3

from PIL import Image
import pytest

from brickwork.core import admin, collection, custom_items, errors, items, undo
from brickwork.core.media import media_root
from brickwork.core.transaction import transaction
from brickwork.store4 import custom_items as store
from tests.test_custom_items_import import AS, CHANGED, Broken, db, _count, _create, _mixed, _undo  # noqa: F401
from tests.test_model_parts import world  # noqa: F401

PDF = b'%PDF-1.4 invented booklet'
PDF_2 = b'%PDF-1.4 another booklet'
TABLES = ('item', 'custom_item', 'custom_item_version', 'custom_item_line', 'copy', 'photo', 'instruction_file', 'job', 'job_step', 'event')
FIELDS = ('photo', 'instructions', 'remove_photo', 'remove_instructions')
KINDS = {'photo': 'photo', 'instructions': 'instruction_file'}
WRITE, ADMIN = {'scopes': ['write']}, {'scopes': ['admin']}


def _jpeg(colour='red'):
    buffer = io.BytesIO()
    Image.new('RGB', (40, 30), colour).save(buffer, 'JPEG')
    return buffer.getvalue()


def _content(kind, second=False):
    if kind == 'photo':
        return _jpeg('blue' if second else 'red')
    return PDF_2 if second else PDF


def _set(db, kind, item_id, content):
    return getattr(custom_items, f'set_{kind}')(db, item_id, content, **AS)


def _remove(db, kind, item_id):
    return getattr(custom_items, f'remove_{kind}')(db, item_id, **AS)


def _files(db):
    root = media_root(db)
    return sorted(path for folder in ('data/images/own', 'data/instructions') for path in (root / folder).glob('*'))


def _rows(db, table, item_id):
    return [dict(r) for r in db.execute(f'SELECT * FROM main.{table} WHERE item_id=? ORDER BY id', (item_id,))]


def _live(db, table, item_id):
    return [r['id'] for r in _rows(db, table, item_id) if r['archived_at'] is None and r.get('copy_id') is None]


def _counts(db):
    return [_count(db, table) for table in TABLES]


def _ordinary(db):
    return db.execute("SELECT id FROM catalogue.item WHERE born_key='6081-1'").fetchone()[0]


def _last_event(db):
    return db.execute('SELECT max(id) FROM main.event').fetchone()[0]


def test_a_creation_keeps_photo_and_pdf_under_one_event_and_one_undo(db):
    events = _count(db, 'event')
    made = _create(db, parts=_mixed(db), photo=_jpeg(), instructions=PDF)
    assert _count(db, 'event') == events + 1
    [photo] = _rows(db, 'photo', made['item_id'])
    [pdf] = _rows(db, 'instruction_file', made['item_id'])
    assert (photo['copy_id'], photo['stock_id'], photo['color_id']) == (None, None, None)
    root = media_root(db)
    assert photo['local_path'].startswith('data/images/own/') and (root / photo['local_path']).is_file()
    assert pdf['path'].startswith('data/instructions/') and (root / pdf['path']).read_bytes() == PDF
    assert 'thumbs' not in photo['local_path'] + pdf['path']
    with transaction(db):                                       # what the thumbnail job writes is no change of the user's
        db.execute("UPDATE main.instruction_file SET thumbnail_state='ready', thumbnail_path='data/instructions/x.thumb.png' WHERE id=?",
                   (pdf['id'],))
    _undo(db, made['event_id'])
    assert _count(db, 'event') == events + 2
    for table in ('copy', 'custom_item', 'photo', 'instruction_file'):
        [archived] = db.execute(f'SELECT archived_at FROM main.{table} WHERE item_id=?', (made['item_id'],)).fetchall()
        assert archived[0] is not None
    assert (root / photo['local_path']).is_file() and (root / pdf['path']).is_file()


@pytest.mark.parametrize('stored_before', [False, True])
def test_a_failure_in_the_last_step_leaves_no_row_and_no_new_file(db, monkeypatch, stored_before):
    def broken(*args, **kwargs):
        raise Broken

    if stored_before:
        admin.attach_instruction(db, media_root(db), _ordinary(db), 'Booklet', PDF)
    parts, counts, files = _mixed(db), _counts(db), _files(db)
    with monkeypatch.context() as patched:
        patched.setattr(custom_items, '_write_receipt', broken)
        with pytest.raises(Broken):
            _create(db, parts=parts, photo=_jpeg(), instructions=PDF)
    assert (_counts(db), _files(db)) == (counts, files)
    if stored_before:
        [path] = [r[0] for r in db.execute('SELECT path FROM main.instruction_file')]
        assert (media_root(db) / path).read_bytes() == PDF


@pytest.mark.parametrize('stored_before', [False, True])
def test_a_taken_number_leaves_no_row_and_no_new_file(db, stored_before):
    if stored_before:
        admin.attach_instruction(db, media_root(db), _ordinary(db), 'Booklet', PDF)
    _create(db)
    counts, files = _counts(db), _files(db)
    with pytest.raises(errors.Conflict):
        _create(db, photo=_jpeg(), instructions=PDF)
    assert (_counts(db), _files(db)) == (counts, files)
    if stored_before:
        [path] = [r[0] for r in db.execute('SELECT path FROM main.instruction_file')]
        assert (media_root(db) / path).read_bytes() == PDF


def test_the_upload_form_replaces_the_pdf_of_a_custom_set(db):
    """The form of Manage names a set by its number: a custom set still has one live PDF, and Undo puts the first back."""
    made = _create(db, instructions=PDF)
    [first] = _live(db, 'instruction_file', made['item_id'])
    number = db.execute('SELECT number FROM main.custom_item WHERE item_id=?', (made['item_id'],)).fetchone()[0]
    second = admin.instruction_upload(db, media_root(db), 'S', number, 'Second booklet', PDF_2)
    assert _live(db, 'instruction_file', made['item_id']) == [second] != [first]
    assert db.execute('SELECT label FROM main.instruction_file WHERE id=?', (second,)).fetchone()[0] == 'Second booklet'
    _undo(db, _last_event(db))
    assert _live(db, 'instruction_file', made['item_id']) == [first]


def _taken_away_once(monkeypatch):
    """The first stored PDF is gone again, as after another upload of the same bytes that placed it, failed and removed it."""
    store_file, calls = admin.store_instruction_file, []

    def stored(root, label, content, **kw):
        relative, created = store_file(root, label, content, **kw)
        calls.append(relative)
        if len(calls) == 1:
            (Path(root) / relative).unlink()
            created = False
        return relative, created
    monkeypatch.setattr(admin, 'store_instruction_file', stored)
    return calls


@pytest.mark.parametrize('way', ['create', 'add later', 'ordinary set'])
def test_a_pdf_that_another_upload_took_away_is_stored_again(db, monkeypatch, way):
    item_id = None if way == 'create' else _ordinary(db) if way == 'ordinary set' else _create(db)['item_id']
    calls = _taken_away_once(monkeypatch)
    if way == 'create':
        item_id = _create(db, instructions=PDF)['item_id']
    elif way == 'add later':
        _set(db, 'instructions', item_id, PDF)
    else:
        admin.attach_instruction(db, media_root(db), item_id, 'Booklet', PDF)
    [pdf] = _rows(db, 'instruction_file', item_id)
    assert (media_root(db) / pdf['path']).read_bytes() == PDF and len(calls) == 2


def test_a_pdf_stored_again_goes_when_the_write_fails(db, monkeypatch):
    item_id = _create(db)['item_id']
    calls = _taken_away_once(monkeypatch)
    monkeypatch.setattr('brickwork.core.instruction_thumbnails.queue', lambda *_: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        _set(db, 'instructions', item_id, PDF)
    assert len(calls) == 2 and not (media_root(db) / calls[0]).exists() and not _rows(db, 'instruction_file', item_id)


def test_a_pdf_is_read_once_when_its_file_is_there(db, monkeypatch):
    """The write lock is not held while a large file is hashed."""
    store_file, calls = admin.store_instruction_file, []
    monkeypatch.setattr(admin, 'store_instruction_file', lambda *a, **kw: (calls.append(db.in_transaction), store_file(*a, **kw))[1])
    _create(db, instructions=PDF)
    assert calls == [False]


def test_a_failed_upload_keeps_a_file_that_a_row_names(db):
    made = _create(db, instructions=PDF)
    [pdf] = _rows(db, 'instruction_file', made['item_id'])
    admin.discard_instruction_file(db, media_root(db), pdf['path'], True)
    assert (media_root(db) / pdf['path']).read_bytes() == PDF


def test_a_failed_upload_keeps_a_file_that_another_write_is_recording(db):
    """The clean-up decides under the write lock: while another connection holds it, with its row not committed yet, the file stays."""
    root, item_id = media_root(db), _create(db)['item_id']
    relative, created = admin.store_instruction_file(root, 'Booklet', PDF)
    assert created
    path = next(row[2] for row in db.execute('PRAGMA database_list') if row[1] == 'main')
    db.execute('PRAGMA busy_timeout=50')
    with closing(sqlite3.connect(path, isolation_level=None)) as other:
        other.execute('BEGIN IMMEDIATE')
        other.execute("INSERT INTO instruction_file(item_id,path,label,added_at) VALUES(?,?,'Booklet','2026-12-26T00:00:00Z')", (item_id, relative))
        admin.discard_instruction_file(db, root, relative, True)
        other.execute('COMMIT')
    assert (root / relative).read_bytes() == PDF


@pytest.mark.parametrize('photo, instructions', [
    (b'no photo', PDF),
    (_jpeg(), b'no booklet'),
    (bytes(15 * 1024 * 1024 + 1), PDF),
    (_jpeg(), b'%PDF' + bytes(20 * 1024 * 1024 - 3)),
], ids=['bad photo', 'bad pdf', 'large photo', 'large pdf'])
def test_a_refused_file_leaves_no_row_and_no_file(db, photo, instructions):
    counts, files = _counts(db), _files(db)
    with pytest.raises(ValueError):
        _create(db, photo=photo, instructions=instructions)
    assert (_counts(db), _files(db)) == (counts, files)


@pytest.mark.parametrize('kind', KINDS)
def test_add_replace_and_remove_are_one_event_each_and_undo_in_reverse(db, kind):
    item_id, table = _create(db)['item_id'], KINDS[kind]
    steps = (lambda: _set(db, kind, item_id, _content(kind)), lambda: _set(db, kind, item_id, _content(kind, True)),
             lambda: _remove(db, kind, item_id))
    states, done = [_live(db, table, item_id)], []
    for step in steps:
        events = _count(db, 'event')
        done.append(step())
        assert _count(db, 'event') == events + 1
        assert done[-1]['item_id'] == item_id and len(_live(db, table, item_id)) <= 1
        states.append(_live(db, table, item_id))
    for made, state in zip(reversed(done), reversed(states[:-1])):
        _undo(db, made['event_id'])
        assert _live(db, table, item_id) == state
    assert _live(db, table, item_id) == []


@pytest.mark.parametrize('kind', KINDS)
@pytest.mark.parametrize('action', ['add', 'replace', 'remove'])
def test_the_creation_is_not_undone_over_a_later_change_of_a_file(db, kind, action):
    given = {} if action == 'add' else {kind: _content(kind)}
    made = _create(db, **given)
    later = _remove(db, kind, made['item_id']) if action == 'remove' else _set(db, kind, made['item_id'], _content(kind, True))
    with pytest.raises(errors.UndoBlocked) as refused:
        _undo(db, made['event_id'])
    assert str(refused.value) == CHANGED
    assert not store.taken_back(db, made['item_id'])
    _undo(db, later['event_id'])
    _undo(db, made['event_id'])
    assert store.taken_back(db, made['item_id'])
    assert _live(db, KINDS[kind], made['item_id']) == []


@pytest.mark.parametrize('kind', KINDS)
def test_a_removal_is_not_undone_when_another_file_was_added_since(db, kind):
    item_id = _create(db, **{kind: _content(kind)})['item_id']
    removed = _remove(db, kind, item_id)
    _set(db, kind, item_id, _content(kind, True))
    live = _live(db, KINDS[kind], item_id)
    with pytest.raises(errors.UndoBlocked) as refused:
        _undo(db, removed['event_id'])
    assert str(refused.value) == CHANGED
    assert _live(db, KINDS[kind], item_id) == live


@pytest.mark.parametrize('kind', KINDS)
def test_only_a_live_custom_set_takes_a_file(db, kind):
    ordinary = _ordinary(db)
    with transaction(db):
        items.ensure(db, ordinary)
    made = _create(db)
    _undo(db, made['event_id'])
    counts, files = _counts(db), _files(db)
    for item_id in (ordinary, 999999999, made['item_id']):
        with pytest.raises(errors.NotFound):
            _set(db, kind, item_id, _content(kind))
        with pytest.raises(errors.NotFound):
            _remove(db, kind, item_id)
    empty = _create(db, number='MOC-101')['item_id']
    with pytest.raises(errors.NotFound) as refused:
        _remove(db, kind, empty)
    assert str(refused.value) == f'This custom set has no {kind}.'
    assert _files(db) == files
    assert _count(db, KINDS[kind]) == counts[TABLES.index(KINDS[kind])]


def test_a_restored_set_does_not_get_its_undone_files_back(db):
    made = _create(db, photo=_jpeg(), instructions=PDF)
    _undo(db, made['event_id'])
    collection.restore(db, 'copy', made['copy_id'])
    assert not store.taken_back(db, made['item_id'])
    assert (_live(db, 'photo', made['item_id']), _live(db, 'instruction_file', made['item_id'])) == ([], [])


def test_the_file_undoers_need_the_admin_scope(monkeypatch):
    calls = {}
    monkeypatch.setattr(undo, 'register', lambda kind, field, function, **more: calls.update({(kind, field): more.get('admin')}))
    custom_items.register_undoers()
    assert [calls[('custom_set', field)] for field in FIELDS] == [True] * len(FIELDS)


def test_only_an_admin_token_reads_the_files_of_a_custom_set(db):
    root, ordinary = media_root(db), _ordinary(db)
    assert custom_items.readable_events_sql(db, 'e', WRITE) == '1'
    made = _create(db, photo=_jpeg(), instructions=PDF)
    item_id = made['item_id']
    collection.photo(db, root, 'copy', made['copy_id'], _jpeg('green'), None)
    copy_event = _last_event(db)
    other = admin.attach_instruction(db, root, ordinary, 'Booklet', PDF_2)
    attach_event = _last_event(db)
    [own_photo] = _live(db, 'photo', item_id)
    [copy_photo] = [r['id'] for r in _rows(db, 'photo', item_id) if r['copy_id'] is not None]
    [pdf] = _live(db, 'instruction_file', item_id)
    jobs = {r['item_id']: r['id'] for r in db.execute("SELECT id, item_id FROM main.job WHERE kind='instruction_thumbnail'")}
    with transaction(db):
        loose = db.execute("""INSERT INTO main.job(source,kind,item_id,state,payload,via,created_at,updated_at)
            VALUES('import','instruction_thumbnail',NULL,'queued','{"file_id": 0}','app','x','x')""").lastrowid
    photo_event = custom_items.set_photo(db, item_id, _jpeg('blue'), **AS)['event_id']
    _undo(db, photo_event)
    undo_event = _last_event(db)
    admin.instruction_rename(db, pdf, 'Manual')
    rename_event = _last_event(db)
    with transaction(db):
        admin.audit(db, f'job:{jobs[item_id]}', 'cancel')
    job_event = _last_event(db)
    admin.instruction_archive(db, pdf)
    own_archive = _last_event(db)
    admin.instruction_archive(db, other)
    other_archive = _last_event(db)
    with transaction(db):
        admin.audit(db, 'collection', 'save', 'not { json', '[1, "x", {"table": "photo", "rows": "bad"}]')
    broken_event = _last_event(db)

    def seen(table, sql):
        assert db.execute(f'SELECT count(*) FROM main.{table} t WHERE ({sql}) IS NULL').fetchone()[0] == 0
        return {r[0] for r in db.execute(f'SELECT t.id FROM main.{table} t WHERE {sql}')}

    photos = seen('photo', custom_items.readable_sql('photo', 't', WRITE))
    assert copy_photo in photos and own_photo not in photos
    pdfs = seen('instruction_file', custom_items.readable_sql('instruction_file', 't', WRITE))
    assert other in pdfs and pdf not in pdfs
    shown_jobs = seen('job', custom_items.readable_jobs_sql('t', WRITE))
    assert {jobs[ordinary], loose} <= shown_jobs and jobs[item_id] not in shown_jobs
    events = seen('event', custom_items.readable_events_sql(db, 't', WRITE))
    assert {made['event_id'], copy_event, attach_event, other_archive, broken_event} <= events
    assert not {photo_event, undo_event, rename_event, job_event, own_archive} & events

    assert own_photo in seen('photo', custom_items.readable_sql('photo', 't', ADMIN))
    assert pdf in seen('instruction_file', custom_items.readable_sql('instruction_file', 't', ADMIN))
    assert jobs[item_id] in seen('job', custom_items.readable_jobs_sql('t', ADMIN))
    assert {photo_event, undo_event, own_archive} <= seen('event', custom_items.readable_events_sql(db, 't', ADMIN))
    with pytest.raises(KeyError):
        custom_items.readable_sql('job', 't', ADMIN)

    value = json.loads(db.execute('SELECT new_value FROM main.event WHERE id=?', (made['event_id'],)).fetchone()[0])
    given = copying.deepcopy(value)
    shown = custom_items.readable_value(db, 'custom_set', 'create', value, WRITE)
    assert {entry['table'] for entry in shown} == {'custom_item', 'copy', 'item'}
    assert value == given and custom_items.readable_value(db, 'custom_set', 'create', value, ADMIN) == given
    listed = {'jobs': [jobs[ordinary], jobs[item_id], loose]}
    assert custom_items.readable_value(db, 'jobs', 'cancel', listed, WRITE) == {'jobs': [jobs[ordinary], loose]}
    assert listed == {'jobs': [jobs[ordinary], jobs[item_id], loose]}
    assert custom_items.readable_job_ids(db, listed['jobs'], ADMIN) == listed['jobs']
