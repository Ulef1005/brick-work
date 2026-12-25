"""Tests for `set_model` schema and `brickwork/core/models3d.py` (rules 1 to 9)."""
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile

import pytest

from brickwork.core import models3d
from brickwork.core.media import media_root
from brickwork.store4.connect import HERE, connect
from brickwork.store4.errors import Store4Error
from tests.model3d_helpers import FIXTURE_DIR, _require_temp_media_root, add_model

TS = '2026-12-06T10:00:00.000Z'
NOW = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)


def _at(text):
    return datetime.strptime(text, '%Y-%m-%dT%H:%M:%S.%fZ').replace(tzinfo=timezone.utc)


def _add_set_item(db, item_id=1000000001, name='Test Set'):
    db.execute(
        "INSERT INTO item(id,origin,kind,born_provider,born_namespace,born_key,name,kind_source,created_at,updated_at)"
        " VALUES(?,'local','set',NULL,NULL,NULL,?,'manual',?,?)",
        (item_id, name, TS, TS),
    )
    return item_id


def _open_db(tmp_path):
    db = connect(tmp_path / 'brickwork.db', tmp_path / 'catalogue.db')
    _add_set_item(db, 1000000001, 'Set One')
    _add_set_item(db, 1000000002, 'Set Two')
    db.commit()
    return db


def _open_upgraded_49_db(tmp_path):
    path = tmp_path / 'brickwork.db'
    pre_410 = re.sub(
        r'-- 3D set models[^\n]*\n.*\Z',
        '',
        (HERE / 'brickwork.sql').read_text(),
        flags=re.S,
    )
    with closing(sqlite3.connect(path)) as raw:
        raw.executescript(pre_410)
        raw.executemany('INSERT INTO meta(key,value) VALUES(?,?)', [('schema_version', '4.9'), ('install_id', 'x'), ('created_at', TS)])
        raw.commit()
    db = connect(path, tmp_path / 'catalogue.db')
    _add_set_item(db, 1000000001, 'Set One')
    _add_set_item(db, 1000000002, 'Set Two')
    db.commit()
    return db


@contextmanager
def _tx(db):
    with db:
        db.execute('BEGIN')
        yield


def test_rule1_upgrade_from_49_adds_set_model_and_indexes(tmp_path):
    path = tmp_path / 'brickwork.db'
    pre_410 = re.sub(
        r'-- 3D set models[^\n]*\n.*\Z',
        '',
        (HERE / 'brickwork.sql').read_text(),
        flags=re.S,
    )
    with closing(sqlite3.connect(path)) as raw:
        raw.executescript(pre_410)
        raw.executemany('INSERT INTO meta(key,value) VALUES(?,?)', [('schema_version', '4.9'), ('install_id', 'x'), ('created_at', TS)])
        assert raw.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='set_model'").fetchone() is None
        raw.commit()

    with closing(connect(path, tmp_path / 'catalogue.db')) as db:
        assert db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == '4.14'
        assert db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='set_model'").fetchone() is not None
        indexes = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='set_model'").fetchall()}
        assert {'set_model_omr', 'set_model_none', 'set_model_item'} <= indexes


def test_rule2_for_item_returns_rows_in_position_order_including_none(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        add_model(db, 1000000001, state='found', position=2, omr_file='c.mpd', title='Third', flags=['stickers'])
        add_model(db, 1000000001, state='found', position=0, omr_file='a.mpd', title='First', flags=['alternate'])
        add_model(db, 1000000001, state='found', position=1, omr_file='b.mpd', title='Second')
        none_row = add_model(db, 1000000002, state='none')

        rows = models3d.for_item(db, 1000000001)
        assert [r['position'] for r in rows] == [0, 1, 2]
        assert [r['omr_file'] for r in rows] == ['a.mpd', 'b.mpd', 'c.mpd']
        assert rows[0]['flags'] == ['alternate']
        assert models3d.get(db, rows[1]['id']) == rows[1]
        assert models3d.get(db, 999999) is None

        none_list = models3d.for_item(db, 1000000002)
        assert len(none_list) == 1 and none_list[0]['id'] == none_row['id'] and none_list[0]['state'] == 'none'


def test_rule3_main_returns_first_ready_or_none(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        add_model(db, 1000000002, state='none')
        assert models3d.main(db, 1000000002) is None

        add_model(db, 1000000001, state='found', position=0, omr_file='0.mpd')
        add_model(db, 1000000001, state='pending', position=1, omr_file='1.mpd')
        add_model(db, 1000000001, state='failed', position=2, omr_file='2.mpd')
        assert models3d.main(db, 1000000001) is None

        r4 = add_model(db, 1000000001, state='ready', position=4, omr_file='4.mpd')
        r3 = add_model(db, 1000000001, state='ready', position=3, omr_file='3.mpd')
        chosen = models3d.main(db, 1000000001)
        assert chosen is not None and chosen['id'] == r3['id'] and chosen['id'] != r4['id']
        root = media_root(db)
        assert (root / chosen['glb_path']).is_file()
        assert (root / chosen['source_path']).is_file()
        assert (root / f"{chosen['glb_path']}.gz").is_file()
        assert (root / f"data/models/{chosen['id']}.bw.json").is_file()


def test_rule4_put_lookup_two_models_idempotent_and_refreshes_title(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        answer1 = {
            'models': [
                {'omr_file': '164-1_Coach.mpd', 'url': 'https://library.ldraw.org/omr/download/164-1_Coach.mpd', 'title': 'Coach', 'flags': ['patterns']},
                {'omr_file': '164-1_Alt.mpd', 'url': 'https://library.ldraw.org/omr/download/164-1_Alt.mpd', 'title': 'Alternate', 'flags': ['alternate', 'missing_parts']},
            ]
        }
        with _tx(db):
            models3d.put_lookup(db, 1000000001, answer1, now=_at('2026-12-01T10:00:00.000Z'))
        first = models3d.for_item(db, 1000000001)
        assert len(first) == 2
        assert [r['state'] for r in first] == ['found', 'found']
        assert [r['position'] for r in first] == [0, 1]
        assert first[0]['fetched_at'] == '2026-12-01T10:00:00.000Z'

        with _tx(db):
            models3d.put_lookup(db, 1000000001, answer1, now=_at('2026-12-02T10:00:00.000Z'))
        second = models3d.for_item(db, 1000000001)
        assert len(second) == 2
        for before, after in zip(first, second):
            assert {k: v for k, v in after.items() if k != 'fetched_at'} == {k: v for k, v in before.items() if k != 'fetched_at'}
            assert after['fetched_at'] == '2026-12-02T10:00:00.000Z'

        answer2 = {
            'models': [
                {'omr_file': '164-1_Coach.mpd', 'url': 'https://library.ldraw.org/omr/download/164-1_Coach.mpd', 'title': 'Coach Updated', 'flags': ['patterns']},
                {'omr_file': '164-1_Alt.mpd', 'url': 'https://library.ldraw.org/omr/download/164-1_Alt.mpd', 'title': 'Alternate', 'flags': ['alternate', 'missing_parts']},
            ]
        }
        with _tx(db):
            models3d.put_lookup(db, 1000000001, answer2, now=_at('2026-12-03T10:00:00.000Z'))
        third = models3d.for_item(db, 1000000001)
        assert [r['id'] for r in third] == [r['id'] for r in first]
        assert third[0]['title'] == 'Coach Updated'


def test_rule5_put_lookup_no_model_keeps_files_drops_refused_adds_none_when_empty(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        with _tx(db):
            models3d.put_lookup(
                db,
                1000000001,
                {
                    'models': [
                        {'omr_file': 'with_file.mpd', 'url': 'https://example.test/with.mpd', 'title': 'With File', 'flags': []},
                        {'omr_file': 'no_file.mpd', 'url': 'https://example.test/no.mpd', 'title': 'No File', 'flags': []},
                    ]
                },
                now=_at('2026-12-01T10:00:00.000Z'),
            )
            rows = models3d.for_item(db, 1000000001)
            models3d.set_pending(db, rows[0]['id'], source_path=f"data/models/{rows[0]['id']}.mpd", author='A', licence='CC-BY-4.0')
            models3d.set_failed(db, rows[1]['id'], converter_version='1', library_version=None)

            models3d.put_lookup(db, 1000000001, {'models': [], 'omr_page': 'https://library.ldraw.org/omr/set/1000-1'}, now=_at('2026-12-02T10:00:00.000Z'))
        remaining = models3d.for_item(db, 1000000001)
        assert len(remaining) == 1
        assert remaining[0]['omr_file'] == 'with_file.mpd' and remaining[0]['state'] == 'pending'

        with _tx(db):
            models3d.put_lookup(
                db,
                1000000002,
                {'models': [{'omr_file': 'only_refused.mpd', 'url': 'https://example.test/f.mpd', 'title': 'Only', 'flags': []}]},
                now=_at('2026-12-01T10:00:00.000Z'),
            )
            models3d.set_failed(db, models3d.for_item(db, 1000000002)[0]['id'], converter_version='1', library_version=None)
            models3d.put_lookup(db, 1000000002, {'models': [], 'omr_page': 'https://library.ldraw.org/omr/set/1001-1'}, now=_at('2026-12-02T10:00:00.000Z'))
        none_rows = models3d.for_item(db, 1000000002)
        assert len(none_rows) == 1
        assert none_rows[0]['state'] == 'none'
        assert none_rows[0]['omr_url'] == 'https://library.ldraw.org/omr/set/1001-1'
        assert none_rows[0]['fetched_at'] == '2026-12-02T10:00:00.000Z'

        with _tx(db):
            models3d.put_lookup(db, 1000000002, {'models': [], 'omr_page': 'https://library.ldraw.org/omr/set/1001-1'}, now=_at('2026-12-03T10:00:00.000Z'))
        again = models3d.for_item(db, 1000000002)
        assert len(again) == 1 and again[0]['id'] == none_rows[0]['id'] and again[0]['fetched_at'] == '2026-12-03T10:00:00.000Z'


def test_rule6_put_lookup_models_after_none_deletes_none(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        with _tx(db):
            models3d.put_lookup(db, 1000000001, {'models': [], 'omr_page': 'https://library.ldraw.org/omr/set/1000-1'}, now=_at('2026-12-01T10:00:00.000Z'))
        assert [r['state'] for r in models3d.for_item(db, 1000000001)] == ['none']

        with _tx(db):
            models3d.put_lookup(
                db,
                1000000001,
                {'models': [{'omr_file': 'new.mpd', 'url': 'https://example.test/new.mpd', 'title': 'New', 'flags': []}]},
                now=_at('2026-12-02T10:00:00.000Z'),
            )
        rows = models3d.for_item(db, 1000000001)
        assert len(rows) == 1 and rows[0]['state'] == 'found' and rows[0]['omr_file'] == 'new.mpd'


def test_rule7_put_lookup_unlisted_model_stays_unless_its_file_was_refused(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        with _tx(db):
            models3d.put_lookup(
                db,
                1000000001,
                {
                    'models': [
                        {'omr_file': 'kept.mpd', 'url': 'https://example.test/kept.mpd', 'title': 'Kept', 'flags': []},
                        {'omr_file': 'refused.mpd', 'url': 'https://example.test/refused.mpd', 'title': 'Refused', 'flags': []},
                        {'omr_file': 'found.mpd', 'url': 'https://example.test/found.mpd', 'title': 'Found', 'flags': []},
                    ]
                },
                now=_at('2026-12-01T10:00:00.000Z'),
            )
            initial = models3d.for_item(db, 1000000001)
            models3d.set_pending(db, initial[0]['id'], source_path=f"data/models/{initial[0]['id']}.mpd", author='A', licence='CC-BY-4.0')
            models3d.set_failed(db, initial[1]['id'], converter_version='1', library_version=None)

            models3d.put_lookup(
                db,
                1000000001,
                {'models': [{'omr_file': 'added.mpd', 'url': 'https://example.test/added.mpd', 'title': 'Added', 'flags': []}]},
                now=_at('2026-12-02T10:00:00.000Z'),
            )
        after = models3d.for_item(db, 1000000001)
        by_file = {r['omr_file']: r for r in after}
        assert set(by_file) == {'kept.mpd', 'found.mpd', 'added.mpd'}
        assert by_file['found.mpd']['state'] == 'found' and by_file['found.mpd']['title'] == 'Found'
        assert by_file['kept.mpd']['state'] == 'pending' and by_file['kept.mpd']['fetched_at'] == '2026-12-01T10:00:00.000Z'
        assert by_file['added.mpd']['state'] == 'found'
        with _tx(db):
            models3d.put_lookup(db, 1000000001, {'models': [], 'omr_page': 'https://library.ldraw.org/omr/sets'}, now=_at('2026-12-03T10:00:00.000Z'))
        assert {r['omr_file'] for r in models3d.for_item(db, 1000000001)} == {'kept.mpd', 'found.mpd', 'added.mpd'}     # no `none` row beside them


def test_rule8_table_constraints_refuse_bad_paths_states_and_duplicate_none(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO set_model(item_id,omr_file,source_path,state,fetched_at) VALUES(1000000001,'a.mpd','outside/a.mpd','pending',?)",
                (TS,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO set_model(item_id,omr_file,source_path,state,fetched_at) VALUES(1000000001,'a.mpd','data/models/../x.mpd','pending',?)",
                (TS,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO set_model(item_id,omr_file,source_path,glb_path,state,fetched_at) VALUES(1000000001,'a.mpd','data/models/a.mpd','other/a.glb','ready',?)",
                (TS,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO set_model(item_id,omr_file,source_path,glb_path,state,fetched_at) VALUES(1000000001,'a.mpd','data/models/a.mpd','data/models/../x.glb','ready',?)",
                (TS,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO set_model(item_id,omr_file,state,fetched_at) VALUES(1000000001,'a.mpd','invalid',?)",
                (TS,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO set_model(item_id,omr_file,state,fetched_at) VALUES(1000000001,'a.mpd','none',?)",
                (TS,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO set_model(item_id,omr_file,state,fetched_at) VALUES(1000000001,NULL,'found',?)",
                (TS,),
            )
        db.execute("INSERT INTO set_model(item_id,omr_file,state,fetched_at) VALUES(1000000001,NULL,'none',?)", (TS,))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO set_model(item_id,omr_file,state,fetched_at) VALUES(1000000001,NULL,'none',?)", (TS,))


def test_set_model_item_guards_refuse_merged_and_part_items(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        merged = _add_set_item(db, 1000000003, 'Merged Set')
        db.execute('UPDATE item SET merged_into=1000000002 WHERE id=?', (merged,))
        db.execute(
            "INSERT INTO item(id,origin,kind,born_provider,born_namespace,born_key,name,kind_source,created_at,updated_at)"
            " VALUES(1000000004,'local','part',NULL,NULL,NULL,'Test Part','manual',?,?)",
            (TS, TS),
        )
        db.commit()
        insert = "INSERT INTO set_model(item_id,omr_file,state,fetched_at) VALUES(?,'a.mpd','found',?)"
        for refused in (merged, 1000000004):
            with pytest.raises(sqlite3.IntegrityError, match='set_model.item_id'):
                db.execute(insert, (refused, TS))
        row = db.execute(insert, (1000000001, TS)).lastrowid
        for refused in (merged, 1000000004):
            with pytest.raises(sqlite3.IntegrityError, match='set_model.item_id'):
                db.execute('UPDATE set_model SET item_id=? WHERE id=?', (refused, row))
        assert db.execute('SELECT item_id FROM set_model WHERE id=?', (row,)).fetchone()[0] == 1000000001
        db.commit()


def test_rule9_state_transitions_and_refusals(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        none_row = add_model(db, 1000000002, state='none')
        found_row = add_model(db, 1000000001, state='found', omr_file='a.mpd')
        found_missing = add_model(db, 1000000001, state='found', omr_file='missing.mpd')
        ready_row = add_model(db, 1000000001, state='ready', omr_file='ready.mpd')
        db.commit()

        with _tx(db):
            with pytest.raises(ValueError):
                models3d.set_pending(db, none_row['id'], source_path='data/models/x.mpd', author='A', licence='L')
            with pytest.raises(ValueError):
                models3d.set_pending(db, ready_row['id'], source_path='data/models/x.mpd', author='A', licence='L')
            with pytest.raises(ValueError):
                models3d.set_ready(db, found_row['id'], glb_path='data/models/x.glb', triangles=10, converter_version='1', library_version='1')
            with pytest.raises(ValueError):
                models3d.set_failed(db, ready_row['id'], converter_version='1', library_version='1')
            failed_found = models3d.set_failed(db, found_missing['id'], converter_version='1', library_version=None)
            assert (
                failed_found['state'],
                failed_found['converter_version'],
                failed_found['library_version'],
                failed_found['source_path'],
            ) == ('failed', '1', None, None)

            pending = models3d.set_pending(db, found_row['id'], source_path=f"data/models/{found_row['id']}.mpd", author='Auth', licence='CC-BY-4.0')
            assert pending['state'] == 'pending' and pending['author'] == 'Auth'
            pending = models3d.set_pending(db, pending['id'], source_path=f"data/models/{found_row['id']}.mpd", author='Auth2', licence='CC-BY-4.0')
            assert pending['state'] == 'pending' and pending['author'] == 'Auth2'

            failed = models3d.set_failed(db, pending['id'], converter_version='1.0', library_version='2025-01')
            assert failed['state'] == 'failed' and failed['converter_version'] == '1.0' and failed['library_version'] == '2025-01'
            failed = models3d.set_failed(db, failed['id'], converter_version='1.1', library_version='2025-01')
            assert failed['state'] == 'failed' and failed['converter_version'] == '1.1'

            re_pending = models3d.set_pending(db, failed['id'], source_path=f"data/models/{failed['id']}.mpd", author='Auth3', licence='CC-BY-4.0')
            assert re_pending['state'] == 'pending'

            dest_dir = media_root(db) / 'data' / 'models'
            dest_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(FIXTURE_DIR / 'fixture.glb', dest_dir / f"{re_pending['id']}.glb")
            ready = models3d.set_ready(
                db, re_pending['id'],
                glb_path=f"data/models/{re_pending['id']}.glb",
                triangles=42, converter_version='1.2', library_version='2025-02',
                now=_at('2026-12-06T12:00:00.000Z'),
            )
            assert ready['state'] == 'ready' and ready['triangles'] == 42 and ready['converted_at'] == '2026-12-06T12:00:00.000Z'
            ready_again = models3d.set_ready(
                db, ready['id'],
                glb_path=ready['glb_path'],
                triangles=48, converter_version='1.3', library_version='2025-03',
                now=_at('2026-12-06T13:00:00.000Z'),
            )
            assert ready_again['state'] == 'ready' and ready_again['triangles'] == 48

        no_source = add_model(db, 1000000001, state='failed', omr_file='nosrc.mpd', source_path=None)
        db.commit()
        with _tx(db):
            with pytest.raises(ValueError, match='source_path'):
                models3d.set_ready(db, no_source['id'], glb_path='data/models/nosrc.glb', triangles=1, converter_version='1', library_version='1')


def test_put_lookup_rejects_invalid_answer_shapes_without_touching_rows(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        with _tx(db):
            models3d.put_lookup(
                db,
                1000000001,
                {'models': [{'omr_file': 'keep.mpd', 'url': 'https://example.test/keep.mpd', 'title': 'Keep', 'flags': []}]},
                now=NOW,
            )
        before = models3d.for_item(db, 1000000001)

        for bad in (None, {}, {'models': None}, {'models': 'x'}):
            with _tx(db):
                with pytest.raises(ValueError, match='models'):
                    models3d.put_lookup(db, 1000000001, bad, now=NOW)
            assert not db.in_transaction
            assert models3d.for_item(db, 1000000001) == before


def test_put_lookup_validates_all_models_and_duplicates_before_writing(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        none_row = add_model(db, 1000000001, state='none')
        db.commit()
        before = models3d.for_item(db, 1000000001)
        assert len(before) == 1 and before[0]['id'] == none_row['id']

        bad_answers = [
            {
                'models': [
                    {'omr_file': 'first.mpd', 'url': 'https://example.test/1.mpd', 'title': 'First', 'flags': []},
                    {'omr_file': '', 'url': 'https://example.test/2.mpd', 'title': 'Second', 'flags': []},
                ]
            },
            {
                'models': [
                    {'omr_file': 'dup.mpd', 'url': 'https://example.test/1.mpd', 'title': 'One', 'flags': []},
                    {'omr_file': 'dup.mpd', 'url': 'https://example.test/2.mpd', 'title': 'Two', 'flags': []},
                ]
            },
            {'models': [{'omr_file': 'a.mpd', 'url': '', 'title': 'No URL', 'flags': []}]},
            {'models': [{'omr_file': 'a.mpd', 'url': 'javascript:alert(1)', 'title': 'Script', 'flags': []}]},
            {'models': [{'omr_file': 'a.mpd', 'url': 'http://example.test/a.mpd', 'title': 'Plain HTTP', 'flags': []}]},
        ]
        for answer in bad_answers:
            with _tx(db):
                with pytest.raises(ValueError):
                    models3d.put_lookup(db, 1000000001, answer, now=NOW)
            assert models3d.for_item(db, 1000000001) == before


def test_writers_require_open_transaction(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        found_row = add_model(db, 1000000001, state='found', omr_file='a.mpd')
        pending_row = add_model(db, 1000000001, state='pending', omr_file='b.mpd')
        db.commit()
        assert not db.in_transaction
        before = models3d.for_item(db, 1000000001)

        with pytest.raises(Store4Error, match='transaction'):
            models3d.put_lookup(db, 1000000001, {'models': [], 'omr_page': 'https://library.ldraw.org/omr/set/1000-1'}, now=NOW)
        with pytest.raises(Store4Error, match='transaction'):
            models3d.set_pending(db, found_row['id'], source_path='data/models/a.mpd', author='A', licence='CC-BY-4.0')
        with pytest.raises(Store4Error, match='transaction'):
            models3d.set_ready(db, pending_row['id'], glb_path='data/models/b.glb', triangles=1, converter_version='1', library_version='1')
        with pytest.raises(Store4Error, match='transaction'):
            models3d.set_failed(db, pending_row['id'], converter_version='1', library_version='1')
        # No transaction is open, so a write made before the check would already be visible here.
        assert not db.in_transaction
        assert models3d.for_item(db, 1000000001) == before


def test_put_lookup_rejects_invalid_flags(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        for bad_flags in ('alternate', ['unknown_flag'], [123], None):
            answer = {'models': [{'omr_file': 'a.mpd', 'url': 'https://example.test/a.mpd', 'title': 'A', 'flags': bad_flags}]}
            with _tx(db):
                with pytest.raises(ValueError, match='flags'):
                    models3d.put_lookup(db, 1000000001, answer, now=NOW)
            assert models3d.for_item(db, 1000000001) == []


def test_naive_datetime_rejected_and_aware_datetime_accepted(tmp_path):
    naive = datetime(2026, 12, 6, 10, 0)
    aware = datetime(2026, 12, 6, 12, 0, tzinfo=timezone(timedelta(hours=2)))
    with closing(_open_db(tmp_path)) as db:
        pending_row = add_model(db, 1000000001, state='pending', omr_file='p.mpd')
        db.commit()

        page = {'models': [], 'omr_page': 'https://library.ldraw.org/omr/set/1001-1'}
        with _tx(db):
            with pytest.raises(ValueError, match='timezone-aware'):
                models3d.put_lookup(db, 1000000002, page, now=naive)
            with pytest.raises(ValueError, match='timezone-aware'):
                models3d.set_ready(db, pending_row['id'], glb_path='data/models/p.glb', triangles=5, converter_version='1', library_version='1', now=naive)
        assert models3d.for_item(db, 1000000002) == []
        assert models3d.get(db, pending_row['id'])['state'] == 'pending'
        with pytest.raises(ValueError, match='timezone-aware'):
            add_model(db, 1000000002, state='none', fetched_at=naive)

        with _tx(db):
            rows = models3d.put_lookup(db, 1000000002, page, now=aware)
        assert rows[0]['fetched_at'] == '2026-12-06T10:00:00.000Z'


def _non_temp_target(tmp_path):
    bases = {Path(tempfile.gettempdir()).resolve(), Path('/tmp').resolve(), tmp_path.resolve().parent}
    for candidate in (
        Path('/bw-unsafe-media-test-never-created'),
        Path('/var/bw-unsafe-media-test-never-created'),
        Path.home() / 'bw-unsafe-media-test-never-created',
    ):
        resolved = candidate.resolve()
        if not any(resolved.is_relative_to(base) for base in bases) and not candidate.exists():
            return candidate
    pytest.skip('no non-temp path available')


def test_helper_refuses_media_root_outside_temp_area(tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path))
    target = _non_temp_target(tmp_path)
    assert not target.exists()
    monkeypatch.setenv('BW_MEDIA_PATH', str(target))
    with closing(_open_db(tmp_path)) as db:
        with pytest.raises(RuntimeError, match='outside temp area'):
            add_model(db, 1000000001, state='ready')
    assert not target.exists()


def test_helper_accepts_pytest_basetemp_and_still_refuses_real_data_folder(tmp_path, monkeypatch):
    custom_base = _non_temp_target(tmp_path)
    real_data = Path('/bw-real-data-folder-never-created')
    _require_temp_media_root(custom_base / 'test_0', tmp_path=custom_base / 'test_0')
    with pytest.raises(RuntimeError, match='outside temp area'):
        _require_temp_media_root(real_data, tmp_path=custom_base / 'test_0')
    monkeypatch.setattr(sys, 'argv', ['pytest', f'--basetemp={custom_base}'])
    _require_temp_media_root(custom_base / 'test_0')
    with pytest.raises(RuntimeError, match='outside temp area'):
        _require_temp_media_root(real_data)


def test_put_lookup_renumbers_kept_unlisted_rows_after_listed(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        a = add_model(db, 1000000001, state='ready', position=0, omr_file='a.mpd')
        b = add_model(db, 1000000001, state='ready', position=1, omr_file='b.mpd')
        db.commit()
        assert a['id'] < b['id']
        assert models3d.main(db, 1000000001)['id'] == a['id']

        with _tx(db):
            models3d.put_lookup(
                db,
                1000000001,
                {'models': [{'omr_file': 'b.mpd', 'url': 'https://example.test/b.mpd', 'title': 'B', 'flags': []}]},
                now=NOW,
            )
        assert models3d.main(db, 1000000001)['id'] == b['id']
        rows = models3d.for_item(db, 1000000001)
        assert [r['id'] for r in rows] == [b['id'], a['id']]
        assert [r['position'] for r in rows] == [0, 1]
        assert [r['state'] for r in rows] == ['ready', 'ready']


def test_put_lookup_no_model_renumbers_kept_rows_from_zero(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        late = add_model(db, 1000000001, state='ready', position=5, omr_file='late.mpd')
        early = add_model(db, 1000000001, state='ready', position=2, omr_file='early.mpd')
        db.commit()

        with _tx(db):
            models3d.put_lookup(db, 1000000001, {'models': [], 'omr_page': 'https://library.ldraw.org/omr/set/1000-1'}, now=NOW)
        rows = models3d.for_item(db, 1000000001)
        assert [r['id'] for r in rows] == [early['id'], late['id']]
        assert [r['position'] for r in rows] == [0, 1]
        assert models3d.main(db, 1000000001)['id'] == early['id']


def test_put_lookup_validates_omr_page_and_urls_before_writing(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        with _tx(db):
            models3d.put_lookup(
                db,
                1000000001,
                {'models': [{'omr_file': 'found.mpd', 'url': 'https://example.test/found.mpd', 'title': 'Found', 'flags': []}]},
                now=NOW,
            )
        before = models3d.for_item(db, 1000000001)
        assert len(before) == 1 and before[0]['state'] == 'found'

        model = {'omr_file': 'other.mpd', 'url': 'https://example.test/other.mpd', 'title': 'Other', 'flags': []}
        bad_answers = [
            {'models': [], 'omr_page': {'url': 'https://library.ldraw.org/omr/set/1000-1'}},
            {'models': []},
            {'models': [], 'omr_page': ''},
            {'models': [], 'omr_page': 'http://x'},
            {'models': [model], 'omr_page': 'http://x'},
            {'models': [dict(model, url='javascript:alert(1)')]},
        ]
        for answer in bad_answers:
            with _tx(db):
                with pytest.raises(ValueError):
                    models3d.put_lookup(db, 1000000001, answer, now=NOW)
            assert not db.in_transaction
            assert models3d.for_item(db, 1000000001) == before

        with _tx(db):
            models3d.put_lookup(db, 1000000001, {'models': [model], 'omr_page': 'https://library.ldraw.org/omr/set/1000-1'}, now=NOW)
        assert [r['omr_file'] for r in models3d.for_item(db, 1000000001)] == ['other.mpd', 'found.mpd']


@pytest.mark.parametrize('bad_now', ['2026-12-06T10:00:00', '', date(2026, 12, 6)])
def test_now_must_be_a_timezone_aware_datetime(tmp_path, bad_now):
    with closing(_open_db(tmp_path)) as db:
        pending_row = add_model(db, 1000000001, state='pending', omr_file='p.mpd')
        db.commit()
        page = {'models': [], 'omr_page': 'https://library.ldraw.org/omr/set/1001-1'}

        with _tx(db):
            with pytest.raises(ValueError, match='must be a timezone-aware datetime'):
                models3d.put_lookup(db, 1000000002, page, now=bad_now)
            with pytest.raises(ValueError, match='must be a timezone-aware datetime'):
                models3d.set_ready(db, pending_row['id'], glb_path='data/models/p.glb', triangles=5, converter_version='1', library_version='1', now=bad_now)
        assert models3d.for_item(db, 1000000002) == []
        assert models3d.get(db, pending_row['id'])['state'] == 'pending'


def test_put_lookup_stores_blank_title_as_null(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        with _tx(db):
            models3d.put_lookup(
                db,
                1000000001,
                {
                    'models': [
                        {'omr_file': 'blank.mpd', 'url': 'https://example.test/blank.mpd', 'title': '   ', 'flags': []},
                        {'omr_file': 'missing.mpd', 'url': 'https://example.test/missing.mpd', 'flags': []},
                        {'omr_file': 'named.mpd', 'url': 'https://example.test/named.mpd', 'title': 'Named', 'flags': []},
                    ]
                },
                now=NOW,
            )
        rows = models3d.for_item(db, 1000000001)
        assert [(r['omr_file'], r['title']) for r in rows] == [('blank.mpd', None), ('missing.mpd', None), ('named.mpd', 'Named')]

        with _tx(db):
            with pytest.raises(ValueError, match='title'):
                models3d.put_lookup(db, 1000000001, {'models': [{'omr_file': 'x.mpd', 'url': 'https://example.test/x.mpd', 'title': 42, 'flags': []}]}, now=NOW)
        assert models3d.for_item(db, 1000000001) == rows


@pytest.mark.parametrize('upgraded', [False, True])
def test_table_checks_flags_state_paths_and_blank_filenames(tmp_path, upgraded):
    opener = _open_upgraded_49_db if upgraded else _open_db
    with closing(opener(tmp_path)) as db:
        for bad_flags in ('not-json', '[unclosed', 'null', '5', '{"a":1}'):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(
                    "INSERT INTO set_model(item_id,omr_file,flags,state,fetched_at) VALUES(1000000001,'a.mpd',?,'found',?)",
                    (bad_flags, TS),
                )
        db.execute("INSERT INTO set_model(item_id,omr_file,flags,state,fetched_at) VALUES(1000000001,'null.mpd',NULL,'found',?)", (TS,))
        db.execute("INSERT INTO set_model(item_id,omr_file,flags,state,fetched_at) VALUES(1000000001,'ok.mpd','[\"alternate\"]','found',?)", (TS,))

        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO set_model(item_id,omr_file,source_path,state,fetched_at) VALUES(1000000001,'p0.mpd',NULL,'pending',?)",
                (TS,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO set_model(item_id,omr_file,source_path,glb_path,state,fetched_at) VALUES(1000000001,'r0.mpd',NULL,'data/models/r0.glb','ready',?)",
                (TS,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO set_model(item_id,omr_file,source_path,glb_path,state,fetched_at) VALUES(1000000001,'r1.mpd','data/models/r1.mpd',NULL,'ready',?)",
                (TS,),
            )
        for blank_path in ('data/models/', 'data/models/   ', 'data/models/\t', 'data/models/sub/   '):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(
                    "INSERT INTO set_model(item_id,omr_file,source_path,state,fetched_at) VALUES(1000000001,'p1.mpd',?,'pending',?)",
                    (blank_path, TS),
                )
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(
                    "INSERT INTO set_model(item_id,omr_file,source_path,glb_path,state,fetched_at) VALUES(1000000001,'r2.mpd','data/models/r2.mpd',?,'ready',?)",
                    (blank_path, TS),
                )
        db.execute(
            "INSERT INTO set_model(item_id,omr_file,source_path,state,fetched_at) VALUES(1000000001,'pok.mpd','data/models/pok.mpd','pending',?)",
            (TS,),
        )
        db.execute(
            "INSERT INTO set_model(item_id,omr_file,source_path,glb_path,state,fetched_at) VALUES(1000000001,'rok.mpd','data/models/rok.mpd','data/models/rok.glb','ready',?)",
            (TS,),
        )


@pytest.mark.parametrize(
    'bad_url',
    [
        'https://   ',
        'https://',
        'https:///a.mpd',
        'https://:443/x',
        'https://user@/x',
        ' https://example.test/a.mpd',
        'https://example.test/a.mpd ',
        'https://example.test/a.mpd\n',
        'https://example.test/a b.mpd',
        'https://example.test/a\nb.mpd',
    ],
)
def test_check_https_rejects_blank_host_and_whitespace(tmp_path, bad_url):
    with closing(_open_db(tmp_path)) as db:
        for answer in (
            {'models': [], 'omr_page': bad_url},
            {'models': [{'omr_file': 'a.mpd', 'url': bad_url, 'title': 'A', 'flags': []}]},
            {'models': [{'omr_file': 'a.mpd', 'url': 'https://example.test/a.mpd', 'title': 'A', 'flags': []}], 'omr_page': bad_url},
        ):
            with _tx(db):
                with pytest.raises(ValueError):
                    models3d.put_lookup(db, 1000000001, answer, now=NOW)
            assert models3d.for_item(db, 1000000001) == []


def test_put_lookup_accepts_none_omr_page_with_models_but_not_empty(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        with _tx(db):
            rows = models3d.put_lookup(
                db,
                1000000001,
                {'models': [{'omr_file': 'a.mpd', 'url': 'https://example.test/a.mpd', 'title': 'A', 'flags': []}], 'omr_page': None},
                now=NOW,
            )
        assert len(rows) == 1 and rows[0]['omr_file'] == 'a.mpd'
        with _tx(db):
            with pytest.raises(ValueError, match='omr_page'):
                models3d.put_lookup(db, 1000000002, {'models': [], 'omr_page': None}, now=NOW)
        assert models3d.for_item(db, 1000000002) == []


@pytest.mark.parametrize('bad_path', [None, '', 'outside/a.mpd', '/data/models/a.mpd', 'data/models/../x.mpd', 'data/models/', 'data/models/   ', 'data/models/\t'])
def test_set_pending_and_set_ready_raise_value_error_for_bad_paths(tmp_path, bad_path):
    with closing(_open_db(tmp_path)) as db:
        found_row = add_model(db, 1000000001, state='found', omr_file='a.mpd')
        pending_row = add_model(db, 1000000001, state='pending', omr_file='b.mpd')
        db.commit()
        with _tx(db):
            with pytest.raises(ValueError):
                models3d.set_pending(db, found_row['id'], source_path=bad_path, author='A', licence='CC-BY-4.0')
            with pytest.raises(ValueError):
                models3d.set_ready(db, pending_row['id'], glb_path=bad_path, triangles=1, converter_version='1', library_version='1')
        assert models3d.get(db, found_row['id'])['state'] == 'found'
        assert models3d.get(db, pending_row['id'])['state'] == 'pending'
