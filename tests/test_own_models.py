"""#1862 (slice 2 of #1554): the writes of models from the user's own files, in the core and over the API."""
from contextlib import closing
import hashlib
import io
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
from types import SimpleNamespace
import zipfile

import pytest

from brickwork.api2 import items
from brickwork.core import errors, io_file, models3d, own_models, undo
from brickwork.core.connect import connect
from brickwork.core.media import media_root
from brickwork.store4 import merge as moves
from brickwork.store4.errors import MergeRefused
from tests.api2 import BOOTSTRAP, events, row, rows, stored_token, upload, v2, validate, write  # noqa: F401
from tests.app4 import app4, coll, pair  # noqa: F401
from tests.model3d_helpers import _require_temp_media_root
from tests.test_model_parts import _library, _place, _set_flag_bit, _text, world  # noqa: F401
from tests.test_own_model_store import OTHER, SET, _insert, _open_db, _second_set

MB = 1024 * 1024
FOLDER = 'data/models/own'
CASTLE = _text('0 Castle', '0 Name: castle.ldr', '0 Author: Anna', '0 !LICENSE CC BY 4.0', _place(0), '0 STEP', _place(100)).encode()
LINK = 'https://example.test/castle'
AS = {'via': 'app', 'actor': None}


def _io(content=CASTLE):
    """A Studio file that holds `content` as its model."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as zf:
        zf.writestr('model.ldr', content)
    return buffer.getvalue()


def _digest(content):
    return hashlib.sha256(content).hexdigest()


# ---------- core ----------

@pytest.fixture
def own(world):  # noqa: F811
    """A store with the set SET beside the small parts library, and its media root."""
    with closing(_open_db(world.tmp)) as db:
        root = Path(media_root(db))
        _require_temp_media_root(root, tmp_path=world.tmp)
        yield SimpleNamespace(db=db, root=root)


def _add(own, content=CASTLE, file_name='castle.ldr', item_id=SET, **details):
    return own_models.add(own.db, own.root, item_id, content, file_name, **details, **AS)


def _act(own, action, model_id, item_id=SET):
    """Change, remove or restore a model; gives the event id."""
    details = {'name': 'Tower'} if action == 'change' else {}
    return getattr(own_models, action)(own.db, item_id, model_id, **details, **AS)


def _undo(own, event_id):
    result = undo.undo_event(own.db, event_id, **AS)
    assert result['already_undone'] is False
    return result


def _row(own, model_id):
    """The whole row of a model, all columns."""
    return dict(own.db.execute('SELECT * FROM main.set_model WHERE id=?', (model_id,)).fetchone())


def _count(own, table):
    return own.db.execute(f'SELECT count(*) FROM main.{table}').fetchone()[0]


def _files(own):
    """Every file under the media root, without the side files of the databases."""
    return {path.relative_to(own.root).as_posix() for path in own.root.rglob('*')
            if path.is_file() and not path.name.endswith(('-shm', '-wal', '-journal'))}


def _stored(own):
    """The names and bytes of the files in the folder of the own models."""
    return {path.name: path.read_bytes() for path in (own.root / FOLDER).iterdir()}


def _state(own):
    return _count(own, 'set_model'), _count(own, 'event'), _files(own)


def _is_removed_copy_of(removed, live):
    """True when `removed` is the row `live` with only a removal date added."""
    return removed['removed_at'] is not None and {**removed, 'removed_at': None} == live


@pytest.mark.parametrize('content, file_name, stored_ending, endings', [
    (CASTLE, 'castle.ldr', '.ldr', ['.ldr']),
    (CASTLE, 'castle.mpd', '.mpd', ['.mpd']),
    (_io(), 'castle.io', '.ldr', ['.io', '.ldr']),
], ids=['ldr', 'mpd', 'io'])
def test_add_makes_a_pending_own_row_and_stores_the_file(own, content, file_name, stored_ending, endings):
    before = _files(own)
    model_id, event_id = _add(own, content, file_name)
    digest = _digest(content)
    found = _row(own, model_id)
    expected = {
        'item_id': SET, 'origin': 'own', 'omr_file': 'own/' + digest, 'state': 'pending', 'flags': '["alternate"]',
        'file_name': file_name, 'title': 'Castle', 'author': 'Anna', 'licence': 'CC BY 4.0', 'link': None, 'removed_at': None,
        'source_path': f'{FOLDER}/{digest}{stored_ending}',
    }
    assert {name: found[name] for name in expected} == expected
    assert event_id is not None
    assert _files(own) - before == {f'{FOLDER}/{digest}{ending}' for ending in endings}
    assert (own.root / FOLDER / (digest + endings[0])).read_bytes() == content


@pytest.mark.parametrize('content, file_name, details, message', [
    pytest.param(CASTLE, 'castle.txt', {}, 'This is not a model file. Choose an .ldr, .mpd or .io file.', id='text file'),
    pytest.param(b' ' * (5 * MB + 1), 'castle.ldr', {}, 'This file is larger than 5 MB. Choose a smaller one.', id='over 5 MB'),
    pytest.param(_set_flag_bit(_io()), 'castle.io', {}, io_file.LOCKED, id='locked'),
    pytest.param(b'0 Castle\n0 // only comments\n', 'castle.ldr', {}, 'No parts were found in this file. Nothing was added.', id='no parts'),
    pytest.param(CASTLE, 'castle.ldr', {'link': 'ftp://x'}, own_models.BAD_LINK, id='ftp link'),
    pytest.param(CASTLE, 'castle.ldr', {'link': 'https://user@x'}, own_models.BAD_LINK, id='link with a user'),
    pytest.param(CASTLE, 'castle.ldr', {'link': 'https://x y'}, own_models.BAD_LINK, id='link with a blank'),
    pytest.param(CASTLE, 'castle.ldr', {'link': 'https://x/'.ljust(2001, 'a')}, own_models.BAD_LINK, id='long link'),
    pytest.param(CASTLE, 'castle.ldr', {'name': 'n' * 121}, 'Enter a name of up to 120 characters.', id='long name'),
])
def test_a_refused_add_leaves_no_row_no_event_and_no_file(own, content, file_name, details, message):
    before = _state(own)
    with pytest.raises(ValueError) as refused:
        _add(own, content, file_name, **details)
    assert str(refused.value) == message
    assert _state(own) == before


def test_a_studio_file_over_100_mb_unpacked_is_refused(own):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('model.ldr', CASTLE)
        with zf.open('large.bin', 'w') as member:
            for _ in range(100):
                member.write(bytes(MB))
            member.write(b'\0')
    before = _state(own)
    with pytest.raises(ValueError) as refused:
        _add(own, buffer.getvalue(), 'castle.io')
    assert str(refused.value) == 'This Studio file is too large when unpacked.'
    assert _state(own) == before


def test_a_stored_model_over_5_mb_is_refused_by_the_read_limit():
    """Read directly: `add` refuses an upload of this size before it opens the archive."""
    with pytest.raises(ValueError) as refused:
        io_file.model_text(_io(b' ' * (5 * MB + 1)))
    assert str(refused.value) == 'Model file exceeds the 5 MB size limit'


def test_a_packed_model_over_5_mb_is_refused_by_the_read_limit(own):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('model.ldr', b' ' * (5 * MB + 1))
    before = _state(own)
    with pytest.raises(ValueError) as refused:
        _add(own, buffer.getvalue(), 'castle.io')
    assert str(refused.value) == 'Model file exceeds the 5 MB size limit'
    assert _state(own) == before


def test_an_archive_that_states_a_smaller_size_is_refused(own):
    """zipfile reads no more than the stated size, so the checksum is wrong and the file counts as damaged."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('model.ldr', b' ' * (5 * MB + 1))
    lying = bytearray(buffer.getvalue())
    struct.pack_into('<I', lying, lying.rfind(b'PK\x01\x02') + 24, 100)      # the unpacked size in the archive's directory
    before = _state(own)
    with pytest.raises(ValueError) as refused:
        _add(own, bytes(lying), 'castle.io')
    assert str(refused.value) == 'This file is not a BrickLink Studio file.'
    assert _state(own) == before


@pytest.mark.parametrize('content, file_name, endings', [
    (CASTLE, 'castle.ldr', ['.ldr']),
    (_io(), 'castle.io', ['.io', '.ldr']),
], ids=['ldr', 'io'])
def test_the_same_file_on_two_sets_is_stored_once(own, content, file_name, endings):
    _second_set(own.db)
    own.db.commit()
    first, _ = _add(own, content, file_name)
    second, _ = _add(own, content, file_name, item_id=OTHER)
    assert first != second
    assert (_row(own, first)['item_id'], _row(own, second)['item_id']) == (SET, OTHER)
    assert sorted(_stored(own)) == [_digest(content) + ending for ending in endings]


def test_the_same_file_twice_on_one_set_is_refused(own):
    _add(own)
    before = _state(own)
    with pytest.raises(ValueError) as refused:
        _add(own, file_name='other.ldr')
    assert str(refused.value) == 'This file is already on this set as "Castle". Nothing was added.'
    assert _state(own) == before


def test_change_sets_name_builder_licence_and_link(own):
    model_id, _ = _add(own)
    before = _row(own, model_id)
    event_id = own_models.change(own.db, SET, model_id, name='Tower', builder='Ben', licence='Own words', link=LINK, **AS)
    assert event_id is not None
    assert _row(own, model_id) == {**before, 'title': 'Tower', 'author': 'Ben', 'licence': 'Own words', 'link': LINK}


def test_a_change_without_a_difference_writes_no_event(own):
    model_id, _ = _add(own, link=LINK)
    before, count = _row(own, model_id), _count(own, 'event')
    assert own_models.change(own.db, SET, model_id, name='Castle', builder='Anna', licence='CC BY 4.0', link=LINK, **AS) is None
    assert own_models.change(own.db, SET, model_id, **AS) is None
    assert (_row(own, model_id), _count(own, 'event')) == (before, count)


@pytest.mark.parametrize('action', ['change', 'remove', 'restore'])
def test_a_repository_model_is_not_found(own, action):
    model_id = _insert(own.db, omr_file='a.mpd')
    own.db.commit()
    before, count = _row(own, model_id), _count(own, 'event')
    with pytest.raises(errors.NotFound):
        _act(own, action, model_id)
    assert (_row(own, model_id), _count(own, 'event')) == (before, count)


@pytest.mark.parametrize('action', ['change', 'remove', 'restore'])
def test_a_model_of_another_set_is_not_found(own, action):
    _second_set(own.db)
    own.db.commit()
    model_id, _ = _add(own)
    if action == 'restore':
        _act(own, 'remove', model_id)
    before, count = _row(own, model_id), _count(own, 'event')
    with pytest.raises(errors.NotFound):
        _act(own, action, model_id, item_id=OTHER)
    assert (_row(own, model_id), _count(own, 'event')) == (before, count)


def test_undo_of_add_removes_the_model(own):
    model_id, event_id = _add(own)
    added = _row(own, model_id)
    _undo(own, event_id)
    assert _is_removed_copy_of(_row(own, model_id), added)


def test_undo_of_change_puts_the_old_values_back(own):
    model_id, _ = _add(own)
    before = _row(own, model_id)
    event_id = own_models.change(own.db, SET, model_id, name='Tower', builder='', licence='Own words', link=LINK, **AS)
    assert _row(own, model_id) == {**before, 'title': 'Tower', 'author': None, 'licence': 'Own words', 'link': LINK}
    _undo(own, event_id)
    assert _row(own, model_id) == before


def test_undo_of_remove_puts_the_model_back(own):
    model_id, _ = _add(own)
    before = _row(own, model_id)
    event_id = _act(own, 'remove', model_id)
    assert _is_removed_copy_of(_row(own, model_id), before)
    _undo(own, event_id)
    assert _row(own, model_id) == before


def test_undo_of_restore_removes_the_model_again(own):
    model_id, _ = _add(own)
    live = _row(own, model_id)
    _act(own, 'remove', model_id)
    removed = _row(own, model_id)
    event_id = _act(own, 'restore', model_id)
    assert _row(own, model_id) == live
    _undo(own, event_id)
    assert _row(own, model_id) == removed


def test_add_again_after_remove_brings_the_same_row_back_and_undo_removes_it(own):
    model_id, _ = _add(own)
    live = _row(own, model_id)
    _act(own, 'remove', model_id)
    removed = _row(own, model_id)
    again, event_id = _add(own)
    assert again == model_id and _count(own, 'set_model') == 1
    assert _row(own, model_id) == live
    _undo(own, event_id)
    assert _row(own, model_id) == removed


@pytest.mark.parametrize('state', ['failed', 'ready'])
def test_add_again_converts_a_model_whose_conversion_failed_or_whose_files_cannot_be_read(own, state):
    model_id, _ = _add(own)
    own.db.execute("UPDATE main.job SET state='done'")
    own.db.execute("UPDATE main.set_model SET state=?, glb_path=? WHERE id=?",
                   (state, f'data/models/{model_id}.glb' if state == 'ready' else None, model_id))
    own.db.commit()
    _act(own, 'remove', model_id)
    removed = _row(own, model_id)
    again, event_id = _add(own)
    assert again == model_id and _row(own, model_id)['state'] == 'pending'
    assert _count(own, 'job') == 2                       # the first one is done, this one converts again
    _undo(own, event_id)
    assert _row(own, model_id) == dict(removed, state='pending')   # an undo leaves the state of the conversion alone


def test_add_again_leaves_a_converted_model_as_it_is(own):
    model_id, _ = _add(own)
    own.db.execute("UPDATE main.job SET state='done'")
    own.db.execute("UPDATE main.set_model SET state='ready', glb_path=? WHERE id=?", (f'data/models/{model_id}.glb', model_id))
    own.db.commit()
    folder = models3d._models_dir(own.db)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f'{model_id}.bw.json').write_text(json.dumps({'parts': ['3001.dat'], 'inst': [[0, 4, 1, 0]]}), encoding='utf-8')
    assert models3d.sidecar(own.db, model_id) is not None
    live = _row(own, model_id)
    _act(own, 'remove', model_id)
    _add(own)
    assert _row(own, model_id) == live and _count(own, 'job') == 1


@pytest.mark.parametrize('action', ['add', 'change', 'remove', 'restore'])
def test_undo_is_refused_when_the_row_changed_since(own, action):
    model_id, event_id = _add(own)
    if action == 'restore':
        _act(own, 'remove', model_id)
    if action != 'add':
        event_id = _act(own, action, model_id)
    own.db.execute("UPDATE main.set_model SET title='Later' WHERE id=?", (model_id,))
    own.db.commit()
    before, count = _row(own, model_id), _count(own, 'event')
    with pytest.raises(errors.UndoBlocked, match=re.escape(own_models.CHANGED)):
        undo.undo_event(own.db, event_id, **AS)
    assert (_row(own, model_id), _count(own, 'event')) == (before, count)


def test_undo_is_refused_while_a_later_step_stands_though_the_row_looks_the_same(own):
    model_id, added = _add(own)
    live = _row(own, model_id)
    removed, restored = _act(own, 'remove', model_id), _act(own, 'restore', model_id)
    assert _row(own, model_id) == live
    for event_id in (added, removed):
        with pytest.raises(errors.UndoBlocked, match=re.escape(own_models.CHANGED)):
            undo.undo_event(own.db, event_id, **AS)
    for event_id in (restored, removed, added):
        _undo(own, event_id)
    assert _row(own, model_id)['removed_at'] is not None


def test_undo_knows_the_steps_in_a_process_that_loads_only_undo():
    code = "from brickwork.core import undo; print(sorted(f for k, f in undo.REGISTRY if k == 'set_model'))"
    done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, cwd=Path(__file__).parent.parent, timeout=60)
    assert done.stdout.strip() == "['add', 'change', 'remove', 'restore']", done.stderr


def test_record_checks_again_what_changed_while_the_file_was_read(own):
    _second_set(own.db)
    own.db.commit()
    first, second = (own_models.prepare(own.db, own.root, SET, CASTLE, 'castle.ldr') for _ in range(2))
    own_models.record(own.db, first, **AS)
    with pytest.raises(ValueError, match='already on this set'):
        own_models.record(own.db, second, **AS)
    late = own_models.prepare(own.db, own.root, OTHER, CASTLE, 'castle.ldr')
    own.db.execute("UPDATE main.job SET state='done'")      # the conversion has run: a merge waits for a live job
    own.db.commit()
    moves.merge(own.db, OTHER, SET, via='cli')
    before = _state(own)
    with pytest.raises(errors.NotFound):
        own_models.record(own.db, late, **AS)
    assert _state(own) == before


def test_undo_is_refused_when_the_row_moved_to_another_set(own):
    _second_set(own.db)
    own.db.commit()
    model_id, event_id = _add(own)
    own.db.execute('UPDATE main.set_model SET item_id=? WHERE id=?', (OTHER, model_id))
    own.db.commit()
    before = _row(own, model_id)
    with pytest.raises(errors.UndoBlocked, match=re.escape(own_models.GONE)):
        undo.undo_event(own.db, event_id, **AS)
    assert _row(own, model_id) == before


def test_undo_is_refused_when_a_merge_dropped_the_row(own):
    _second_set(own.db)
    own.db.commit()
    kept, _ = _add(own)
    dropped, event_id = _add(own, item_id=OTHER)
    with pytest.raises(MergeRefused, match='in flight'):       # its conversion is queued
        moves.merge(own.db, OTHER, SET, via='cli')
    own.db.execute("UPDATE main.job SET state='done'")      # the conversion has run: a merge waits for a live job
    own.db.commit()
    moves.merge(own.db, OTHER, SET, via='cli')
    assert dropped != kept
    assert [r['id'] for r in own.db.execute('SELECT id FROM main.set_model')] == [kept]
    before = _row(own, kept)
    with pytest.raises(errors.UndoBlocked, match=re.escape(own_models.GONE)):
        undo.undo_event(own.db, event_id, **AS)
    assert _row(own, kept) == before


@pytest.mark.parametrize('given, kept, ending', [
    pytest.param('../../evil/x.ldr', 'x.ldr', '.ldr', id='slashes'),
    pytest.param('a\\b.mpd', 'b.mpd', '.mpd', id='backslash'),
    pytest.param('x\x00y.ldr', 'xy.ldr', '.ldr', id='zero byte'),
    pytest.param('n' * 300 + '.ldr', 'n' * 251 + '.ldr', '.ldr', id='long'),
    pytest.param('....ldr', '....ldr', '.ldr', id='dots'),
])
def test_the_given_file_name_never_reaches_a_path(own, given, kept, ending):
    before = _files(own)
    model_id, _ = _add(own, file_name=given)
    file_name = _row(own, model_id)['file_name']
    assert file_name == kept
    assert len(file_name) <= 255 and not set(file_name) & {'/', '\\', '\0'}
    assert _files(own) - before == {f'{FOLDER}/{_digest(CASTLE)}{ending}'}


def test_the_upload_lies_in_the_own_folder_of_the_media_root(own):
    model_id, _ = _add(own)
    stored = (own.root / _row(own, model_id)['source_path']).resolve()
    assert stored.is_file()
    assert stored.parent == (own.root / 'data' / 'models' / 'own').resolve()


def test_no_step_deletes_or_changes_a_stored_file(own):
    content = _io()
    before = _files(own)
    model_id, _ = _add(own, content, 'castle.io')
    files, stored = _files(own), _stored(own)
    assert before < files and len(stored) == 2
    for action in ('change', 'remove', 'restore'):
        event_id = _act(own, action, model_id)
        assert (_files(own), _stored(own)) == (files, stored)
        _undo(own, event_id)
        assert (_files(own), _stored(own)) == (files, stored)
        if action == 'remove':
            _act(own, 'remove', model_id)          # so that there is something to restore
    _add(own, content, 'castle.io')
    _act(own, 'remove', model_id)
    assert (_files(own), _stored(own)) == (files, stored)


def test_a_damaged_stored_file_is_written_again(own):
    (own.root / FOLDER).mkdir(parents=True)
    (own.root / FOLDER / (_digest(CASTLE) + '.ldr')).write_bytes(b'')
    _add(own)
    assert _stored(own) == {_digest(CASTLE) + '.ldr': CASTLE}


def test_undo_of_add_keeps_the_stored_file(own):
    _, event_id = _add(own)
    stored = _stored(own)
    _undo(own, event_id)
    assert _stored(own) == stored == {_digest(CASTLE) + '.ldr': CASTLE}


def test_a_set_known_only_to_the_catalogue_gets_its_row_and_the_model(coll, pair):  # noqa: F811
    root = Path(pair).parent
    _library(root)
    item_id = coll.item('sets', '1000-1')
    assert rows(pair, 'SELECT id FROM main.item WHERE id=?', (item_id,)) == []
    model_id, _ = own_models.add(coll.db, root, item_id, CASTLE, 'castle.ldr', **AS)
    assert row(pair, 'SELECT item_id FROM main.set_model WHERE id=?', (model_id,))['item_id'] == item_id
    assert row(pair, 'SELECT kind FROM main.item WHERE id=?', (item_id,))['kind'] == 'set'


def test_a_part_or_an_unknown_item_is_not_found(coll, pair):  # noqa: F811
    part = coll.db.execute("SELECT id FROM catalogue.item WHERE kind='part' ORDER BY id").fetchone()[0]
    for item_id in (part, 999_999_999):
        with pytest.raises(errors.NotFound):
            own_models.add(coll.db, Path(pair).parent, item_id, CASTLE, 'castle.ldr', **AS)
    assert rows(pair, 'SELECT id FROM main.item WHERE id=?', (part,)) == []


# ---------- API ----------

# A write takes no query, so the number is one of the provider the API uses when none is named.
BY_BRICKLINK = items.DEFAULT_PROVIDER == 'bricklink'
NUMBER = '75192-1' if BY_BRICKLINK else '1000-1'
MODELS = f'/sets/by-number/{NUMBER}/models'
POST = 'post_sets_by_number_by_no_models'
PATCH = 'patch_sets_by_number_by_no_models_by_id'
DELETE = 'delete_sets_by_number_by_no_models_by_id'
RESTORE = 'post_sets_by_number_by_no_models_by_id_restore'
OWN_EVENTS = "entity_kind='set_model'"


@pytest.fixture
def api_set(coll, pair):  # noqa: F811
    """The item id of the set with the number NUMBER, beside the small parts library."""
    root = Path(pair).parent
    _require_temp_media_root(root)
    _library(root)
    if not BY_BRICKLINK:
        return coll.item('sets', NUMBER)
    item = coll.local('set', 'Castle set')
    coll.link(item, NUMBER, kind='S')
    return item


def _post(client, content=CASTLE, name='castle.ldr', key='own-model-add', token=BOOTSTRAP, details=None):
    """The upload of a model; `details` holds the form fields beside the file."""
    return upload(client, MODELS, content, name=name, mimetype='application/octet-stream', key=key, token=token, extra=details)


def _four_calls(client, model_id, token=BOOTSTRAP):
    """The answers of the four writes, by operation id."""
    path = f'{MODELS}/{model_id}'
    return {
        POST: _post(client, CASTLE + b'0 // another file\n', key='own-model-other', token=token),
        PATCH: write(client, path, 'patch', body={'name': 'Tower'}, token=token),
        DELETE: write(client, path, 'delete', token=token),
        RESTORE: write(client, path + '/restore', token=token),
    }


def _member(node, name):
    """The first member called `name` anywhere in an answer, or None."""
    if isinstance(node, dict):
        if name in node:
            return node[name]
        node = list(node.values())
    if isinstance(node, list):
        for child in node:
            found = _member(child, name)
            if found is not None:
                return found
    return None


def _check(response, pair, expected):  # noqa: F811
    """The answer holds the expected entry and the id of the newest own-model event; gives that id."""
    data = response.json['data']
    assert {name: data[name] for name in expected} == expected
    event_id = _member(response.json, 'event_id')
    assert event_id == events(pair, OWN_EVENTS)[-1]['id']
    return event_id


def test_the_four_writes_answer_with_the_entry_and_an_event_undo_takes(v2, api_set, pair):  # noqa: F811
    details = {'name': 'Tower', 'builder': 'Ben', 'licence': 'Own words', 'link': LINK}
    response = validate(_post(v2, details=details), POST, '201')
    model_id = response.json['data']['id']
    entry = {'id': model_id, **details, 'file_name': 'castle.ldr', 'state': 'pending', 'removed': False}
    event_ids = [_check(response, pair, entry)]
    path = f'{MODELS}/{model_id}'

    response = validate(write(v2, path, 'patch', body={'name': 'Gate'}), PATCH)
    event_ids.append(_check(response, pair, {**entry, 'name': 'Gate'}))
    response = validate(write(v2, path, 'delete'), DELETE)
    event_ids.append(_check(response, pair, {**entry, 'name': 'Gate', 'removed': True}))
    response = validate(write(v2, path + '/restore'), RESTORE)
    event_ids.append(_check(response, pair, {**entry, 'name': 'Gate'}))

    with closing(connect(pair)) as db:
        for event_id in reversed(event_ids):
            assert undo.undo_event(db, event_id, **AS)['already_undone'] is False
    found = row(pair, 'SELECT item_id, title, removed_at FROM main.set_model WHERE id=?', (model_id,))
    assert (found['item_id'], found['title']) == (api_set, 'Tower')
    assert found['removed_at'] is not None


def _assert_refused_without_a_write(v2, pair, model_id, token=BOOTSTRAP):  # noqa: F811
    sql = 'SELECT * FROM main.set_model ORDER BY id'
    before = rows(pair, sql), events(pair, OWN_EVENTS)
    for operation, response in _four_calls(v2, model_id, token).items():
        validate(response, operation, '403')
    assert (rows(pair, sql), events(pair, OWN_EVENTS)) == before


def test_a_read_token_gets_403_for_the_four_writes(v2, api_set, pair):  # noqa: F811
    model_id = validate(_post(v2), POST, '201').json['data']['id']
    _assert_refused_without_a_write(v2, pair, model_id, stored_token(pair, ['read']))


def test_a_read_only_instance_refuses_the_four_writes(v2, api_set, pair, monkeypatch):  # noqa: F811
    model_id = validate(_post(v2), POST, '201').json['data']['id']
    monkeypatch.setenv('BW_READ_ONLY', '1')
    _assert_refused_without_a_write(v2, pair, model_id)


def test_the_file_is_read_outside_any_transaction(v2, api_set, pair, monkeypatch):  # noqa: F811
    """Reading takes up to 90 seconds; every other write would wait for it."""
    seen, read = [], own_models.model_parts.read
    monkeypatch.setattr(own_models.model_parts, 'read', lambda db, *rest: (seen.append(db.in_transaction), read(db, *rest))[1])
    validate(_post(v2), POST, '201')
    assert seen == [False]


def test_the_set_can_be_named_by_its_rebrickable_number(v2, coll, pair):  # noqa: F811
    _library(Path(pair).parent)
    path = '/sets/by-number/1000-1/models'
    response = validate(upload(v2, path + '?provider=rebrickable', CASTLE, name='castle.ldr', mimetype='application/octet-stream', key='by-rebrickable'), POST, '201')
    model_id = response.json['data']['id']
    assert row(pair, 'SELECT item_id FROM main.set_model WHERE id=?', (model_id,))['item_id'] == coll.item('sets', '1000-1')
    validate(write(v2, f'{path}/{model_id}?provider=rebrickable', 'delete'), DELETE)


def test_a_file_over_5_mb_gets_413(v2, api_set, pair):  # noqa: F811
    validate(_post(v2, b' ' * (5 * MB + 1)), POST, '413')
    assert rows(pair, 'SELECT id FROM main.set_model') == []


def test_the_same_key_sent_twice_adds_once(v2, api_set, pair):  # noqa: F811
    first = validate(_post(v2, key='same-key'), POST, '201')
    second = validate(_post(v2, key='same-key'), POST, '201')
    assert _member(second.json, 'idempotent_replay') is True
    assert second.json['data']['id'] == first.json['data']['id']
    assert len(rows(pair, 'SELECT id FROM main.set_model')) == 1
    assert len(events(pair, OWN_EVENTS)) == 1


def test_the_same_key_with_another_file_name_is_a_conflict(v2, api_set, pair):  # noqa: F811
    validate(_post(v2, key='same-key'), POST, '201')
    for name in ('other.ldr', 'castle.io'):
        validate(_post(v2, name=name, key='same-key'), POST, '409')
    assert len(rows(pair, 'SELECT id FROM main.set_model')) == 1


@pytest.mark.parametrize('body', [{}, {'name': 'Castle'}])
def test_a_change_that_changes_nothing_answers_200_without_an_event(v2, api_set, pair, body):  # noqa: F811
    model_id = validate(_post(v2), POST, '201').json['data']['id']
    response = validate(write(v2, f'{MODELS}/{model_id}', 'patch', body=body), PATCH)
    assert response.json['event_id'] is None and response.json['undo_url'] is None
    assert response.json['data']['name'] == 'Castle'
    assert len(events(pair, OWN_EVENTS)) == 1


def test_a_missing_file_gets_422(v2, api_set, pair):  # noqa: F811
    response = write(v2, MODELS, data={'name': 'Castle'}, content_type='multipart/form-data')
    validate(response, POST, '422')
    assert 'Choose an .ldr, .mpd or .io file' in response.get_data(as_text=True)
    assert rows(pair, 'SELECT id FROM main.set_model') == []
