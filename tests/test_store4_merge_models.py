"""3D set models (`set_model`) in the merge, the unmerge, the kind move and the guards (#1336): the rules product placed on 2026-12-06.
Invented data only, no network."""
from contextlib import closing
from pathlib import Path
import sqlite3

import pytest

from brickwork.core.media import media_root
from brickwork.store4 import merge as moves
from brickwork.store4.connect import upgrade
from brickwork.store4.errors import MergeRefused
from tests.app4 import STAMP, app4, client, coll, csrf, pair, read, table_digest, world  # noqa: F401  (the fixtures)
from tests.model3d_helpers import add_model
from tests.test_stand_ins_upgrade_1547 import DROP_413

GUARD = 'set_model.item_id: unmerged item of the right kind needed'
MODEL_LINES = ('\n OR EXISTS(SELECT 1 FROM set_model WHERE item_id=old.id)',
               "\n OR EXISTS(SELECT 1 FROM set_model AS t WHERE t.item_id=old.id AND new.kind != 'set')")
SUBSTITUTE_LINES = ('\n OR EXISTS(SELECT 1 FROM copy_part_substitute WHERE item_id=old.id)',
                    "\n OR EXISTS(SELECT 1 FROM copy_part_substitute AS t WHERE t.item_id=old.id AND new.kind != 'part')")


def model(coll, item, state='found', **fields):
    """A `set_model` row through the shared helper (files under `data/models/` for the states that have them); returns its id."""
    add_model(coll.db, item, state, **fields)
    coll.db.commit()
    return coll.db.execute('SELECT max(id) FROM main.set_model').fetchone()[0]


def rows(db):
    return [tuple(r) for r in db.execute('SELECT * FROM main.set_model ORDER BY id')]


def on(db, item):
    return [(r['omr_file'], r['state'], r['position']) for r in db.execute('SELECT * FROM main.set_model WHERE item_id=? ORDER BY position, id', (item,))]


def model_files(db):
    root = media_root(db) / 'data' / 'models'
    if not root.exists():
        return {}
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob('*')) if p.is_file()}


def local_set(coll, key='9999-1'):
    return coll.local('set', 'Local set', born_key=key)


# ---------- the merge (rules 1 to 3) ----------

def test_two_models_merge_onto_a_set_without_and_unmerge_puts_them_back_exactly(coll, world):
    db = coll.db
    local = local_set(coll)
    model(coll, local, 'found', omr_file='a.mpd', position=0)
    model(coll, local, 'found', omr_file='b.mpd', position=1)
    before, digest = rows(db), table_digest(db)
    result = moves.merge(db, local, world.gate, via='cli')
    assert on(db, world.gate) == [('a.mpd', 'found', 0), ('b.mpd', 'found', 1)] and on(db, local) == []
    assert db.execute('PRAGMA foreign_key_check').fetchall() == []
    moves.unmerge(db, result['merge_id'], via='cli')
    assert rows(db) == before and table_digest(db) == digest


def test_the_losers_models_are_numbered_on_after_the_survivors(coll, world):
    db = coll.db
    local = local_set(coll)
    model(coll, world.gate, 'found', omr_file='s.mpd', position=4)
    model(coll, local, 'found', omr_file='a.mpd', position=0)
    model(coll, local, 'found', omr_file='b.mpd', position=1)
    before = rows(db)
    result = moves.merge(db, local, world.gate, via='cli')
    assert on(db, world.gate) == [('s.mpd', 'found', 4), ('a.mpd', 'found', 5), ('b.mpd', 'found', 6)]
    moves.unmerge(db, result['merge_id'], via='cli')
    assert rows(db) == before


@pytest.mark.parametrize('survivor_state, loser_state, kept', [('ready', 'found', 'survivor'), ('found', 'ready', 'loser'), ('ready', 'ready', 'survivor')])
def test_the_same_omr_file_on_both_keeps_the_row_the_rules_name(coll, world, survivor_state, loser_state, kept):
    db = coll.db
    local = local_set(coll)
    ids = dict(survivor=model(coll, world.gate, survivor_state, omr_file='shared.mpd', position=3),
               loser=model(coll, local, loser_state, omr_file='shared.mpd', position=0))
    before = rows(db)
    result = moves.merge(db, local, world.gate, via='cli')
    assert [tuple(r) for r in db.execute('SELECT id, item_id, position FROM main.set_model')] == [(ids[kept], world.gate, 3)]
    assert db.execute('PRAGMA foreign_key_check').fetchall() == []
    moves.unmerge(db, result['merge_id'], via='cli')
    assert rows(db) == before


@pytest.mark.parametrize('survivor_state, loser_state, kept', [('none', 'none', 'survivor'), ('none', 'found', 'loser'), ('found', 'none', 'survivor')])
def test_a_none_row_stays_only_where_no_model_is_left_and_then_the_survivors(coll, world, survivor_state, loser_state, kept):
    db = coll.db
    local = local_set(coll)
    ids = dict(survivor=model(coll, world.gate, survivor_state), loser=model(coll, local, loser_state))
    before = rows(db)
    result = moves.merge(db, local, world.gate, via='cli')
    state = 'none' if survivor_state == loser_state == 'none' else 'found'
    assert [tuple(r) for r in db.execute('SELECT id, item_id, state FROM main.set_model')] == [(ids[kept], world.gate, state)]
    moves.unmerge(db, result['merge_id'], via='cli')
    assert rows(db) == before


# ---------- the guards (rules 4, 5 and 7) ----------

def test_the_merge_guard_refuses_while_a_model_row_is_left_on_the_loser(coll, world):
    db = coll.db
    local = coll.local('set', 'Lonely set')
    model(coll, local, 'found')
    db.execute('BEGIN IMMEDIATE')
    with pytest.raises(sqlite3.DatabaseError, match='after every reference moved'):
        db.execute('UPDATE main.item SET merged_into=? WHERE id=?', (world.gate, local))
    db.rollback()
    coll.sql('DELETE FROM set_model WHERE item_id=?', (local,))
    db.execute('BEGIN IMMEDIATE')
    db.execute('UPDATE main.item SET merged_into=? WHERE id=?', (world.gate, local))          # nothing left on it: the guard lets it pass
    assert db.execute('SELECT merged_into FROM main.item WHERE id=?', (local,)).fetchone()[0] == world.gate
    db.rollback()


@pytest.mark.parametrize('target', ['merged', 'part'])
def test_a_model_row_for_a_merged_item_or_a_part_is_refused(coll, world, target):
    db = coll.db
    if target == 'merged':
        item = local_set(coll, 'gone-1')
        moves.merge(db, item, world.gate, via='cli')
    else:
        item = world.brick
    with pytest.raises(sqlite3.DatabaseError, match=GUARD):
        db.execute("INSERT INTO main.set_model(item_id, state, fetched_at) VALUES(?, 'none', ?)", (item, STAMP))
    db.rollback()
    kept = model(coll, world.gate, 'found')
    with pytest.raises(sqlite3.DatabaseError, match=GUARD):
        db.execute('UPDATE main.set_model SET item_id=? WHERE id=?', (item, kept))
    db.rollback()
    assert rows(db) and db.execute('SELECT item_id FROM main.set_model WHERE id=?', (kept,)).fetchone()[0] == world.gate


def triggers(path):
    with closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT name, tbl_name, sql FROM sqlite_master WHERE type='trigger' ORDER BY name").fetchall()


def test_an_upgraded_database_has_the_triggers_of_a_fresh_one(tmp_path):
    """The 4.10 to 4.11 step recreates the two guards with the text of `brickwork.sql` (the 4.9 to 4.10 step has none of the stand-in lines), so both files end alike."""
    ddl = (Path(moves.__file__).parent / 'brickwork.sql').read_text()
    fresh, old = tmp_path / 'fresh.db', tmp_path / 'old.db'
    for path in (fresh, old):
        with closing(sqlite3.connect(path)) as db:
            db.executescript(ddl)
    with closing(sqlite3.connect(old)) as db:
        for statement in DROP_413:
            db.execute(statement)
        guards = dict(db.execute("SELECT name, sql FROM sqlite_master WHERE type='trigger' AND name IN ('item_merge_guard', 'item_kind_guard')").fetchall())
        assert sorted(guards) == ['item_kind_guard', 'item_merge_guard'] and all('set_model' in text for text in guards.values())
        for name, text in guards.items():                               # the two guards as a 4.9 file has them
            for line in MODEL_LINES + SUBSTITUTE_LINES:
                text = text.replace(line, '')
            assert 'set_model' not in text
            assert 'copy_part_substitute' not in text
            db.execute(f'DROP TRIGGER {name}')
            db.execute(text)
        db.execute('DROP TABLE set_model')
        db.execute('DROP TABLE copy_part_substitute')
        db.execute("INSERT INTO meta(key, value) VALUES('schema_version', '4.9')")
        db.commit()
    assert triggers(old) != triggers(fresh)
    assert upgrade(old) == '4.15'
    assert triggers(old) == triggers(fresh)


# ---------- the kind move (rule 6) ----------

def test_a_kind_move_deletes_models_without_a_file_and_undo_restores_them(coll, world):
    db = coll.db
    item = local_set(coll, 'promo-1')
    model(coll, item, 'none')
    model(coll, item, 'found', position=1)
    before, digest = rows(db), table_digest(db)
    result = moves.move_kind(db, item, 'gear', via='app')
    assert on(db, item) == [] and db.execute('SELECT kind FROM main.item WHERE id=?', (item,)).fetchone()[0] == 'gear'
    assert result['counts']['set_model'] == {'deleted': 2}
    db.execute('BEGIN IMMEDIATE')
    moves.undo_kind_move_in(db, result['event_id'], via='app')
    db.commit()
    assert rows(db) == before and table_digest(db) == digest


def test_a_kind_move_is_refused_by_a_model_with_a_file_and_names_the_3d_models(coll, world):
    db = coll.db
    item = local_set(coll, 'promo-1')
    model(coll, item, 'found')
    model(coll, item, 'pending', omr_file='other.mpd')
    before = table_digest(db)
    with pytest.raises(MergeRefused, match='3D models'):
        moves.move_kind(db, item, 'gear', via='app')
    assert table_digest(db) == before and not db.in_transaction


# ---------- the files (rule 8) ----------

def test_merge_and_unmerge_leave_the_model_files_alone(coll, world):
    db = coll.db
    local = local_set(coll)
    model(coll, local, 'ready', omr_file='a.mpd')
    model(coll, world.gate, 'ready', omr_file='a.mpd')                  # the survivor's twin: its row stays, the loser's goes
    model(coll, local, 'ready', omr_file='b.mpd')
    files = model_files(db)
    assert len(files) >= 3
    result = moves.merge(db, local, world.gate, via='cli')
    assert model_files(db) == files
    moves.unmerge(db, result['merge_id'], via='cli')
    assert model_files(db) == files


# ---------- ids are never handed out again (#1336 review: set_model is AUTOINCREMENT) ----------

def test_an_id_the_merge_deleted_is_not_handed_to_a_new_row_and_unmerge_restores_it(coll, world):
    db = coll.db
    local = local_set(coll)
    model(coll, world.gate, 'ready', omr_file='shared.mpd', position=3)
    deleted = model(coll, local, 'ready', omr_file='shared.mpd', position=0)    # the loser's twin, the highest id: the merge deletes it
    before, files = rows(db), model_files(db)
    result = moves.merge(db, local, world.gate, via='cli')
    assert db.execute('SELECT count(*) FROM main.set_model WHERE id=?', (deleted,)).fetchone()[0] == 0
    third = local_set(coll, 'third-1')
    new = model(coll, third, 'ready', omr_file='third.mpd')
    assert new > deleted
    assert {k: v for k, v in model_files(db).items() if k in files} == files   # the deleted row's files are not overwritten
    moves.unmerge(db, result['merge_id'], via='cli')
    assert [r for r in rows(db) if r[0] != new] == before


def test_an_id_the_kind_move_deleted_is_not_handed_to_a_new_row_and_undo_restores_it(coll, world):
    db = coll.db
    item = local_set(coll, 'promo-1')
    deleted = model(coll, item, 'none')
    before = rows(db)
    result = moves.move_kind(db, item, 'gear', via='app')
    assert result['counts']['set_model'] == {'deleted': 1}
    third = local_set(coll, 'third-1')
    new = model(coll, third, 'ready', omr_file='third.mpd')
    assert new > deleted
    db.execute('BEGIN IMMEDIATE')
    moves.undo_kind_move_in(db, result['event_id'], via='app')
    db.commit()
    assert [r for r in rows(db) if r[0] != new] == before
