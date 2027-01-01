"""#1554 slice 1: the store for models from the user's own files. The database refuses a wrong row, and no reader gets an own row by accident."""
from contextlib import closing
from datetime import datetime, timezone
import sqlite3

from PIL import Image, PngImagePlugin
import pytest

from brickwork.core import model_convert, model_fetch, models3d
from brickwork.core.media import media_root
from brickwork.demo import export
from brickwork.store4 import merge as moves
from brickwork.store4.connect import connect, create_catalogue
from brickwork.store4.errors import MergeRefused
from tests.model3d_helpers import _require_temp_media_root, add_model

TS = '2026-12-06T10:00:00.000Z'
NOW = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
SET = 1000000001
KEY = 'own/' + 'a' * 64
URL = 'https://example.test/a.mpd'
PAGE = 'https://library.ldraw.org/omr/sets'


def _open_db(tmp_path):
    db = connect(tmp_path / 'brickwork.db', tmp_path / 'catalogue.db')
    db.execute(
        "INSERT INTO item(id,origin,kind,born_provider,born_namespace,born_key,name,kind_source,created_at,updated_at)"
        " VALUES(?,'local','set',NULL,NULL,NULL,'Set One','manual',?,?)",
        (SET, TS, TS),
    )
    db.execute("INSERT INTO copy(id,item_id,inventory_source,created_at,updated_at) VALUES('c1',?,'none',?,?)", (SET, TS, TS))
    db.commit()
    return db


def _insert(db, **values):
    row = {'item_id': SET, 'state': 'found', 'fetched_at': TS, **values}
    return db.execute(
        f"INSERT INTO set_model({', '.join(row)}) VALUES({', '.join('?' * len(row))})", tuple(row.values()),
    ).lastrowid


def _own(db, digit='a', **values):
    row = {'origin': 'own', 'omr_file': 'own/' + digit * 64, 'file_name': 'mine.ldr', 'flags': '["alternate"]', **values}
    return _insert(db, **row)


def _own_ready(db, digit='a', **values):
    return _own(db, digit, state='ready', source_path=f'data/models/own/{digit}.ldr', glb_path=f'data/models/own/{digit}.glb',
                converted_at=TS, **values)


def _own_rows(db):
    return [tuple(row) for row in db.execute("SELECT * FROM set_model WHERE origin='own' ORDER BY id")]


BAD_OWN = [
    {'omr_file': 'mine.ldr'},
    {'omr_file': 'own/' + 'a' * 63},
    {'omr_file': 'own/' + 'a' * 65},
    {'omr_file': 'own/' + 'A' * 64},
    {'omr_file': 'own/' + 'g' * 64},
    {'omr_file': 'OWN/' + 'a' * 64},
    {'omr_file': KEY + '\0x'},
    {'omr_file': 'own/' + 'a' * 62 + '\0g'},          # 68 bytes, but the text ends at the zero byte
    {'omr_file': None, 'state': 'none'},
    {'file_name': None},
    {'file_name': ''},
    {'file_name': ' \t\r\n '},
    {'omr_url': URL},
    {'origin': 'other'},
    {'origin': None},
]
BAD_REPOSITORY = [
    {'link': URL},
    {'file_name': 'a.mpd'},
    {'removed_at': TS},
    {'omr_file': KEY},
    {'omr_file': 'own/short'},
]


@pytest.mark.parametrize('bad', BAD_OWN)
def test_a_wrong_own_row_is_refused_on_insert_and_update(tmp_path, bad):
    with closing(_open_db(tmp_path)) as db:
        with pytest.raises(sqlite3.IntegrityError):
            _own(db, **bad)
        row = _own(db, 'b')
        before = _own_rows(db)
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(f"UPDATE set_model SET {', '.join(f'{name}=?' for name in bad)} WHERE id=?", (*bad.values(), row))
        assert _own_rows(db) == before


@pytest.mark.parametrize('bad', BAD_REPOSITORY)
def test_a_wrong_repository_row_is_refused_on_insert_and_update(tmp_path, bad):
    with closing(_open_db(tmp_path)) as db:
        with pytest.raises(sqlite3.IntegrityError):
            _insert(db, **{'omr_file': 'a.mpd', **bad})
        row = _insert(db, omr_file='b.mpd')
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(f"UPDATE set_model SET {', '.join(f'{name}=?' for name in bad)} WHERE id=?", (*bad.values(), row))


def test_a_row_cannot_change_its_origin_without_the_fields_of_the_other(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        repository = _insert(db, omr_file='a.mpd')
        own = _own(db)
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE set_model SET origin='own' WHERE id=?", (repository,))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE set_model SET origin='omr' WHERE id=?", (own,))


def test_a_right_own_row_takes_a_link_and_a_removal_date(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        row = _own(db, link=URL)
        db.execute('UPDATE set_model SET removed_at=? WHERE id=?', (TS, row))
        db.execute('UPDATE set_model SET removed_at=NULL WHERE id=?', (row,))
        assert models3d.get(db, row, include_own=True)['link'] == URL


ANSWERS = {
    'with models': [{'models': [{'omr_file': 'a.mpd', 'url': URL, 'title': 'A', 'flags': []}]}],
    'without models': [{'models': [], 'omr_page': PAGE}],
    'changed list': [
        {'models': [{'omr_file': 'a.mpd', 'url': URL, 'title': 'A', 'flags': []}]},
        {'models': [{'omr_file': 'b.mpd', 'url': URL, 'title': 'B', 'flags': []}]},
        {'models': [], 'omr_page': PAGE},
    ],
}


@pytest.mark.parametrize('kind', ANSWERS)
def test_a_lookup_leaves_own_rows_as_they_are(tmp_path, kind):
    with closing(_open_db(tmp_path)) as db:
        _own(db, 'a', position=0)
        _own_ready(db, 'b', position=7, removed_at=TS)
        db.commit()
        before = _own_rows(db)
        for answer in ANSWERS[kind]:
            with db:
                db.execute('BEGIN')
                returned = models3d.put_lookup(db, SET, answer, now=NOW)
            assert all(row['origin'] == 'omr' for row in returned)
            assert _own_rows(db) == before


def test_a_no_model_answer_stands_beside_own_rows(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _own(db)
        db.commit()
        with db:
            db.execute('BEGIN')
            models3d.put_lookup(db, SET, {'models': [], 'omr_page': PAGE}, now=NOW)
        assert [(r['state'], r['position']) for r in models3d.for_item(db, SET)] == [('none', 0)]
        assert [r['origin'] for r in models3d.for_item(db, SET, include_own=True)] == ['own', 'omr']      # both at 0, the older id first
        assert models3d.sets_without_repository_model(db) == [SET]


def test_a_set_with_only_own_rows_is_still_looked_up_and_counted(tmp_path, monkeypatch):
    with closing(_open_db(tmp_path)) as db:
        _own_ready(db, 'a')
        _own(db, 'b')                                        # state `found`: nothing to download
        db.commit()
        assert models3d.unchecked_sets(db, now=NOW) == [SET]
        assert models3d.sets_without_model(db) == [SET]
        assert models3d.sets_without_repository_model(db) == []      # never looked up: nothing is known
        queued = []
        monkeypatch.setattr(model_fetch, 'queue', lambda db, ids, **kwargs: queued.append(list(ids)) or [])
        model_fetch.queue_missing(db, via='app')
        assert queued == [[SET]]
        assert model_fetch.download_found(db, None, via='app')[1] == []
        assert queued == [[SET]]
        assert model_fetch._check_ids(db, True) == [SET]     # as an unchecked set, once


def test_an_own_found_row_is_not_a_download_of_a_looked_up_set(tmp_path, monkeypatch):
    with closing(_open_db(tmp_path)) as db:
        _insert(db, omr_file=None, state='none')
        _own(db)
        db.commit()
        queued = []
        monkeypatch.setattr(model_fetch, 'queue', lambda db, ids, **kwargs: queued.append(list(ids)) or [])
        model_fetch.queue_missing(db, via='app')
        model_fetch.download_found(db, None, via='app')
        assert queued == []
        assert models3d.sets_without_repository_model(db) == [SET]


def test_the_conversion_queue_takes_live_own_rows(tmp_path, monkeypatch):
    with closing(_open_db(tmp_path)) as db:
        root = media_root(db)
        _require_temp_media_root(root, tmp_path=tmp_path)
        (root / 'data' / 'models' / 'own').mkdir(parents=True, exist_ok=True)
        for name in ('own/a.ldr', 'own/b.ldr', 'own/c.ldr', 'a.mpd'):
            (root / 'data' / 'models' / name).write_bytes(name.encode())
        pending = _own(db, 'a', state='pending', source_path='data/models/own/a.ldr')
        lost = _own_ready(db, 'b')                           # the source is there, the GLB is not on disk
        _own(db, 'c', state='pending', source_path='data/models/own/c.ldr', removed_at=TS)      # only `removed_at` keeps it out
        _own(db, 'd', state='pending', source_path='data/models/own/d.ldr')                     # no source file: nothing to convert
        _own_ready(db, 'e')                                  # neither the source nor the GLB is on disk
        db.commit()
        queued = []
        monkeypatch.setattr(model_convert, '_library', lambda db: {'release': 'x'})
        monkeypatch.setattr(model_convert, 'queue', lambda db, model_id, **kwargs: queued.append(model_id) or 1)
        repository = _insert(db, omr_file='a.mpd', state='pending', source_path='data/models/a.mpd')
        db.commit()
        assert model_convert.queue_stale(db) == 3
        assert queued == [pending, lost, repository]


def test_no_reader_returns_an_own_row_by_default_and_a_removed_one_never(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        live = _own_ready(db, 'a')
        removed = _own_ready(db, 'b', removed_at=TS)
        db.commit()

        assert models3d.for_item(db, SET) == []
        assert models3d.get(db, live) is None
        assert models3d.get(db, removed) is None
        assert models3d.main(db, SET) is None
        assert models3d.ready_items(db, [SET]) == set()
        assert models3d.other_models(db, SET) == []
        assert models3d.sidecar(db, live) is None

        rows = models3d.for_item(db, SET, include_own=True)
        assert [r['id'] for r in rows] == [live]
        assert (rows[0]['origin'], rows[0]['file_name'], rows[0]['link'], rows[0]['removed_at']) == ('own', 'mine.ldr', None, None)
        assert models3d.get(db, live, include_own=True) == rows[0]
        assert models3d.get(db, removed, include_own=True) is None
        assert models3d.ready_items(db, [SET], include_own=True) == {SET}

        db.execute('UPDATE set_model SET removed_at=? WHERE id=?', (TS, live))
        assert models3d.for_item(db, SET, include_own=True) == []
        assert models3d.ready_items(db, [SET], include_own=True) == set()


def test_an_own_model_has_no_still(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        root = media_root(db)
        _require_temp_media_root(root, tmp_path=tmp_path)
        own = _own_ready(db, 'a')
        db.commit()
        info = PngImagePlugin.PngInfo()
        info.add_text('bw-key', models3d.converted_digits({'converted_at': TS}))
        (root / 'data' / 'models').mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (1024, 1024)).save(root / 'data' / 'models' / f'{own}.still.png', pnginfo=info)
        assert models3d.still_path(db, own) is None
        assert models3d.stills(db, [SET]) == {}


def test_a_repository_row_is_the_main_model_beside_an_own_row_before_it(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _own_ready(db, 'a', position=0)
        repository = add_model(db, SET, state='ready', position=1, omr_file='a.mpd')
        db.commit()
        assert models3d.main(db, SET)['id'] == repository['id']
        assert models3d.main(db, SET)['origin'] == 'omr'


# ---------- merge, kind change, demo export ----------

OTHER = 1000000002
EARLIER = '2026-12-01T10:00:00.000Z'


def _second_set(db):
    db.execute(
        "INSERT INTO item(id,origin,kind,born_provider,born_namespace,born_key,name,kind_source,created_at,updated_at)"
        " VALUES(?,'local','set',NULL,NULL,NULL,'Set Two','manual',?,?)",
        (OTHER, TS, TS),
    )


def _all_rows(db):
    return [tuple(row) for row in db.execute('SELECT * FROM set_model ORDER BY id')]


@pytest.mark.parametrize('survivor_removed, loser_removed, removed_after', [
    (None, None, None),
    (TS, None, None),
    (None, TS, None),
    (EARLIER, TS, EARLIER),
])
def test_merge_of_the_same_own_file_keeps_the_survivors_row_and_unmerge_restores_both(tmp_path, survivor_removed, loser_removed, removed_after):
    with closing(_open_db(tmp_path)) as db:
        _second_set(db)
        survivor = _own(db, 'a', item_id=SET, position=3, removed_at=survivor_removed, file_name='kept.ldr')
        _own_ready(db, 'a', item_id=OTHER, position=0, removed_at=loser_removed, file_name='gone.ldr')     # also with its file, the row goes
        db.commit()
        before = _all_rows(db)
        result = moves.merge(db, OTHER, SET, via='cli')
        rows = db.execute('SELECT id, item_id, position, file_name, removed_at FROM set_model').fetchall()
        assert [tuple(r) for r in rows] == [(survivor, SET, 3, 'kept.ldr', removed_after)]
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
        moves.unmerge(db, result['merge_id'], via='cli')
        assert _all_rows(db) == before


def test_merge_numbers_own_rows_on_after_the_survivors(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _second_set(db)
        _insert(db, omr_file='s.mpd', position=4)
        live = _own(db, 'a', item_id=OTHER, position=0)
        removed = _own(db, 'b', item_id=OTHER, position=1, removed_at=TS)
        db.commit()
        before = _all_rows(db)
        result = moves.merge(db, OTHER, SET, via='cli')
        moved = db.execute("SELECT id, item_id, position, removed_at FROM set_model WHERE origin='own' ORDER BY position").fetchall()
        assert [tuple(r) for r in moved] == [(live, SET, 5, None), (removed, SET, 6, TS)]
        moves.unmerge(db, result['merge_id'], via='cli')
        assert _all_rows(db) == before


@pytest.mark.parametrize('none_on, own_on', [(SET, OTHER), (OTHER, SET)])
def test_an_own_row_does_not_remove_the_no_model_answer_in_a_merge(tmp_path, none_on, own_on):
    with closing(_open_db(tmp_path)) as db:
        _second_set(db)
        none = _insert(db, item_id=none_on, omr_file=None, state='none')
        own = _own(db, item_id=own_on)
        db.commit()
        before = _all_rows(db)
        result = moves.merge(db, OTHER, SET, via='cli')
        rows = db.execute('SELECT id, item_id FROM set_model ORDER BY id').fetchall()
        assert [tuple(r) for r in rows] == [(none, SET), (own, SET)]
        moves.unmerge(db, result['merge_id'], via='cli')
        assert _all_rows(db) == before


@pytest.mark.parametrize('removed_at', [None, TS])
def test_a_set_with_an_own_model_cannot_change_its_kind(tmp_path, removed_at):
    with closing(_open_db(tmp_path)) as db:
        _second_set(db)
        _own(db, item_id=OTHER, removed_at=removed_at)        # `found` without a file: a repository row like this would go with the move
        db.commit()
        before = _all_rows(db)
        with pytest.raises(MergeRefused, match='model from your own files'):
            moves.move_kind(db, OTHER, 'gear', via='app')
        assert _all_rows(db) == before and not db.in_transaction
        assert db.execute('SELECT kind FROM item WHERE id=?', (OTHER,)).fetchone()[0] == 'set'


def test_the_demo_export_leaves_own_rows_and_their_files_out(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        root = media_root(db)
        _require_temp_media_root(root, tmp_path=tmp_path)
        repository = _insert(db, omr_file='a.mpd', state='ready', source_path='data/models/a.mpd', glb_path='data/models/a.glb', converted_at=TS)
        _own_ready(db, 'b')
        _own_ready(db, 'c', removed_at=TS)
        db.commit()
        (root / 'data' / 'models' / 'own').mkdir(parents=True, exist_ok=True)
        for name in ('a.glb', 'own/b.glb', 'own/c.glb'):
            (root / 'data' / 'models' / name).write_bytes(name.encode())
    create_catalogue(tmp_path / 'catalogue.db').close()       # the export opens the store as the app does, which needs a catalogue
    assert export.models_of(tmp_path / 'brickwork.db') == {repository: b'a.glb'}
