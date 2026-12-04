"""#690 part 2: pull Brickset set notes and flags into Brick Work."""
from contextlib import closing
import json

import pytest

from brickwork.core import undo
from brickwork.core.admin import audit
from brickwork.core.connect import connect
from brickwork.core.sync import set_fields
from tests.app4 import Coll
from tests.test_bw_sync import EXTRA


@pytest.fixture
def pair(tmp_path):
    from tests.app4 import make_pair
    return make_pair(tmp_path, rich=True, extra_dump=EXTRA)


def db_of(pair):
    return closing(connect(pair))


def _copies(db, number):
    return db.execute(
        'SELECT c.id, c.note FROM copy c JOIN item i ON i.id=c.item_id WHERE i.born_key=? AND c.archived_at IS NULL ORDER BY c.id',
        (number,),
    ).fetchall()


def _wishes(db, number, wish_list='default'):
    return db.execute(
        'SELECT w.id, w.note FROM wish w JOIN item i ON i.id=w.item_id '
        'WHERE w.wishlist_id=? AND i.born_key=? AND w.color_key=0 AND w.archived_at IS NULL ORDER BY w.id',
        (wish_list, number),
    ).fetchall()


def _copy_tags(db, copy_id):
    return db.execute(
        "SELECT f.id, f.name, f.kind, f.shown_on_grid FROM copy_flag cf JOIN flag f ON f.id=cf.flag_id WHERE cf.copy_id=? ORDER BY f.id",
        (copy_id,),
    ).fetchall()


def _wish_tags(db, wish_id):
    return db.execute(
        "SELECT f.id, f.name FROM wish_flag wf JOIN flag f ON f.id=wf.flag_id WHERE wf.wish_id=? ORDER BY f.id",
        (wish_id,),
    ).fetchall()


def _copy_ratings(db, number):
    return db.execute(
        'SELECT c.id, c.rating FROM copy c JOIN item i ON i.id=c.item_id WHERE i.born_key=? AND c.archived_at IS NULL ORDER BY c.id',
        (number,),
    ).fetchall()


def _wish_priorities(db, number, wish_list='default'):
    return db.execute(
        'SELECT w.id, w.priority FROM wish w JOIN item i ON i.id=w.item_id '
        'WHERE w.wishlist_id=? AND i.born_key=? AND w.color_key=0 AND w.archived_at IS NULL ORDER BY w.id',
        (wish_list, number),
    ).fetchall()


def test_note_add_on_one_copy_and_two_copies_without_truncation(pair):
    long_note = 'x' * 1200
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_copy('1000-1')
        coll.add_copy('2070-1')
        p = set_fields.plan(db, {'1000-1': {'notes': 'boxed', 'flags': []}, '2070-1': {'notes': long_note, 'flags': []}}, {})
        assert len(p['rows']) == 3
        assert all(r['state'] == 'add' and r['tickable'] for r in p['rows'])
        res = set_fields.apply(db, p['id'])
        assert res['already_applied'] is False
        assert res['counts'] == {'notes': 3, 'flags': 0, 'tags_created': 0, 'renamed': 0}
        assert [r[1] for r in _copies(db, '1000-1')] == ['boxed', 'boxed']
        assert [r[1] for r in _copies(db, '2070-1')] == [long_note]


def test_conflict_keeps_by_default_takes_when_chosen_and_equal_note_gives_no_row(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_copy('2070-1')
        c1 = _copies(db, '1000-1')[0][0]
        c2 = _copies(db, '2070-1')[0][0]
        db.execute('UPDATE copy SET note=? WHERE id=?', ('local note', c1))
        db.execute('UPDATE copy SET note=? WHERE id=?', ('same note', c2))
        db.commit()
        remote = {'1000-1': {'notes': 'remote note', 'flags': []}, '2070-1': {'notes': 'same note', 'flags': []}}
        p = set_fields.plan(db, remote, {})
        assert len(p['rows']) == 1
        row = p['rows'][0]
        assert row['key'] == f'note:copy:{c1}' and row['state'] == 'conflict'
        assert row['options'] == ['keep', 'take'] and row['default'] == 'keep'
        assert row['here'] == 'local note' and row['remote'] == 'remote note'
        res1 = set_fields.apply(db, p['id'])
        assert res1['counts']['notes'] == 0
        assert _copies(db, '1000-1')[0][1] == 'local note'
        p2 = set_fields.plan(db, remote, {})
        res2 = set_fields.apply(db, p2['id'], choices={row['key']: 'take'})
        assert res2['counts']['notes'] == 1
        assert _copies(db, '1000-1')[0][1] == 'remote note'


def test_wanted_only_set_uses_wish_and_untargeted_set_counts_in_not_kept(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_wish(coll.item('sets', '1000-2'), quantity=1)
        p = set_fields.plan(db, {
            '1000-2': {'notes': 'wish note', 'flags': [3]},
            '1000-3': {'notes': 'no target', 'flags': [1, 2]},
            '9999-1': {'notes': 'unknown set', 'flags': [1]},
        }, {3: 'Wanted'})
        assert p['unmatched'] == ['9999-1']
        assert p['not_kept'] == {'notes': 1, 'flags': 2, 'ratings': 0, 'priorities': 0, 'counts': 0}
        assert [r['table'] for r in p['rows']] == ['wish', 'wish']
        res = set_fields.apply(db, p['id'])
        assert res['counts'] == {'notes': 1, 'flags': 1, 'tags_created': 1, 'renamed': 0}
        w = _wishes(db, '1000-2')[0]
        assert w[1] == 'wish note'
        assert [t[1] for t in _wish_tags(db, w[0])] == ['Wanted']


def test_flags_fallback_and_label_two_flags_existing_skipped_and_apply_idempotent(pair):
    with db_of(pair) as db:
        Coll(db).add_copy('1000-1')
        cid = _copies(db, '1000-1')[0][0]
        remote = {'1000-1': {'notes': 'kept', 'flags': [2, 5]}}
        p = set_fields.plan(db, remote, {2: 'Display'})
        res = set_fields.apply(db, p['id'])
        assert res['already_applied'] is False
        assert res['counts'] == {'notes': 1, 'flags': 2, 'tags_created': 2, 'renamed': 0}
        tags = _copy_tags(db, cid)
        assert sorted((t[1], t[2], t[3]) for t in tags) == [('Brickset flag 5', 'tag', 0), ('Display', 'tag', 0)]
        events = db.execute('SELECT id, new_value FROM event WHERE field=?', (set_fields.FIELD,)).fetchall()
        assert len(events) == 1
        receipt = json.loads(events[0][1])
        assert receipt['plan'] == p['id']
        assert len(receipt['notes']) == 1 and len(receipt['links']) == 2 and len(receipt['tags_created']) == 2
        again = set_fields.apply(db, p['id'])
        assert again == {'event_id': res['event_id'], 'already_applied': True, 'counts': res['counts']}
        assert db.execute('SELECT count(*) FROM event WHERE field=?', (set_fields.FIELD,)).fetchone()[0] == 1
        p_next = set_fields.plan(db, remote, {2: 'Display'})
        assert p_next['rows'] == []


def test_undo_restores_notes_links_and_created_tags_and_blocks_if_note_changed(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_copy('2070-1')
        c_empty = _copies(db, '1000-1')[0][0]
        c_orig = _copies(db, '2070-1')[0][0]
        db.execute('UPDATE copy SET note=? WHERE id=?', ('orig', c_orig))
        db.commit()
        p = set_fields.plan(db, {'1000-1': {'notes': 'added', 'flags': [1]}, '2070-1': {'notes': 'new', 'flags': []}}, {})
        res = set_fields.apply(db, p['id'], choices={f'note:copy:{c_orig}': 'take'})
        assert _copies(db, '1000-1')[0][1] == 'added' and _copies(db, '2070-1')[0][1] == 'new'
        undo_res = undo.undo_event(db, res['event_id'])
        assert _copies(db, '1000-1')[0][1] is None and _copies(db, '2070-1')[0][1] == 'orig'
        assert _copy_tags(db, c_empty) == []
        assert db.execute("SELECT 1 FROM flag WHERE kind='tag'").fetchone() is None
        assert db.execute('SELECT 1 FROM setting WHERE key=?', (set_fields.MAP_KEY,)).fetchone() is None
        undo_ev = db.execute('SELECT field, new_value FROM event WHERE id=?', (undo_res['undo_event_id'],)).fetchone()
        assert undo_ev[0] == 'undo' and json.loads(undo_ev[1]) == {'undoes': res['event_id']}

        p2 = set_fields.plan(db, {'1000-1': {'notes': 'pulled', 'flags': [2]}}, {})
        res2 = set_fields.apply(db, p2['id'])
        db.execute('UPDATE copy SET note=? WHERE id=?', ('edited later', c_empty))
        db.commit()
        with pytest.raises(ValueError, match='changed since'):
            undo.undo_event(db, res2['event_id'])
        assert _copies(db, '1000-1')[0][1] == 'edited later'
        assert [t[1] for t in _copy_tags(db, c_empty)] == ['Brickset flag 2']


def test_tag_reused_and_late_label_renames_fallback_once_leaving_user_renamed_alone(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_copy('2070-1')
        coll.add_copy('1000-3')
        c1 = _copies(db, '1000-1')[0][0]
        c2 = _copies(db, '2070-1')[0][0]
        c3 = _copies(db, '1000-3')[0][0]

        p1 = set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [4]}}, {})
        r1 = set_fields.apply(db, p1['id'])
        assert r1['counts'] == {'notes': 0, 'flags': 1, 'tags_created': 1, 'renamed': 0}

        p2 = set_fields.plan(db, {'2070-1': {'notes': '', 'flags': [4]}}, {})
        r2 = set_fields.apply(db, p2['id'])
        assert r2['counts'] == {'notes': 0, 'flags': 1, 'tags_created': 0, 'renamed': 0}
        assert _copy_tags(db, c1) == _copy_tags(db, c2)

        p3 = set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [4]}}, {4: 'Built'})
        r3 = set_fields.apply(db, p3['id'])
        assert r3['counts']['renamed'] == 1
        assert [t[1] for t in _copy_tags(db, c1)] == ['Built']

        p4 = set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [4]}}, {4: 'Renamed Again'})
        r4 = set_fields.apply(db, p4['id'])
        assert r4['counts']['renamed'] == 0
        assert [t[1] for t in _copy_tags(db, c1)] == ['Built']

        p5 = set_fields.plan(db, {'1000-3': {'notes': '', 'flags': [7]}}, {})
        set_fields.apply(db, p5['id'])
        fid7 = _copy_tags(db, c3)[0][0]
        db.execute('UPDATE flag SET name=? WHERE id=?', ('My Shelf', fid7))
        db.commit()
        p6 = set_fields.plan(db, {'1000-3': {'notes': '', 'flags': [7]}}, {7: 'Brickset Name'})
        r6 = set_fields.apply(db, p6['id'])
        assert r6['counts']['renamed'] == 0
        assert [t[1] for t in _copy_tags(db, c3)] == ['My Shelf']


def _live_tags(db):
    return db.execute("SELECT id, name FROM flag WHERE kind='tag' AND archived_at IS NULL ORDER BY name").fetchall()


def test_a_note_changed_after_the_plan_is_not_overwritten_and_is_counted(pair):
    with db_of(pair) as db:
        Coll(db).add_copy('1000-1')
        cid = _copies(db, '1000-1')[0][0]
        p = set_fields.plan(db, {'1000-1': {'notes': 'from Brickset', 'flags': []}}, {})
        db.execute('UPDATE copy SET note=? WHERE id=?', ('written meanwhile', cid))
        db.commit()
        res = set_fields.apply(db, p['id'])
        assert res['counts'] == {'notes': 0, 'flags': 0, 'tags_created': 0, 'renamed': 0, 'skipped': 1}
        assert _copies(db, '1000-1')[0][1] == 'written meanwhile'


def test_an_archived_tag_is_not_reused(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_copy('2070-1')
        first = set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {})
        set_fields.apply(db, first['id'])
        old = _live_tags(db)[0][0]
        db.execute("UPDATE flag SET archived_at='2026-11-24T00:00:00Z' WHERE id=?", (old,))
        db.commit()
        second = set_fields.plan(db, {'2070-1': {'notes': '', 'flags': [2]}}, {})
        res = set_fields.apply(db, second['id'])
        assert res['counts']['tags_created'] == 1
        live = _live_tags(db)
        assert len(live) == 1 and live[0][0] != old and live[0][1] == 'Brickset flag 2'
        cid = _copies(db, '2070-1')[0][0]
        assert [t[0] for t in _copy_tags(db, cid)] == [live[0][0]]


def test_the_preview_names_the_tag_apply_will_link_after_a_label_change(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_copy('2070-1')
        set_fields.apply(db, set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {2: 'Display'})['id'])
        later = set_fields.plan(db, {'2070-1': {'notes': '', 'flags': [2]}}, {2: 'Shelf'})
        assert [r['remote'] for r in later['rows']] == ['Display']
        set_fields.apply(db, later['id'])
        cid = _copies(db, '2070-1')[0][0]
        assert [t[1] for t in _copy_tags(db, cid)] == ['Display']


def test_a_rename_that_would_make_two_live_tags_share_a_name_is_skipped(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_copy('2070-1')
        set_fields.apply(db, set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {})['id'])
        db.execute("INSERT INTO flag(id, name, kind, shown_on_grid, created_at) VALUES('mine', 'Display', 'tag', 0, '2026-11-24T00:00:00Z')")
        db.commit()
        later = set_fields.plan(db, {'2070-1': {'notes': '', 'flags': [2]}}, {2: 'Display'})
        res = set_fields.apply(db, later['id'])
        assert res['counts']['renamed'] == 0
        assert [t[1] for t in _live_tags(db)] == ['Brickset flag 2', 'Display']


def test_a_label_renames_the_fallback_tag_even_when_the_pull_ticks_nothing(pair):
    with db_of(pair) as db:
        Coll(db).add_copy('1000-1')
        set_fields.apply(db, set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {})['id'])
        later = set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {2: 'Display'})
        res = set_fields.apply(db, later['id'], ticked=[])
        assert res['counts']['renamed'] == 1
        assert [t[1] for t in _live_tags(db)] == ['Display']


def test_a_malformed_ticked_list_is_a_validation_error(pair):
    from brickwork.core import errors
    with db_of(pair) as db:
        Coll(db).add_copy('1000-1')
        p = set_fields.plan(db, {'1000-1': {'notes': 'x', 'flags': []}}, {})
        for bad in ([{'a': 1}], [['k']], 'note:copy:x', 5):
            with pytest.raises(errors.ValidationFailed):
                set_fields.apply(db, p['id'], ticked=bad)


def test_undo_is_refused_when_a_renamed_tag_was_renamed_again_since(pair):
    with db_of(pair) as db:
        Coll(db).add_copy('1000-1')
        set_fields.apply(db, set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {})['id'])
        later = set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {2: 'Display'})
        res = set_fields.apply(db, later['id'], ticked=[])
        assert res['counts']['renamed'] == 1
        tag = _live_tags(db)[0][0]
        db.execute('UPDATE flag SET name=? WHERE id=?', ('Shelf', tag))
        db.commit()
        with pytest.raises(ValueError, match='changed since'):
            undo.undo_event(db, res['event_id'])
        assert [t[1] for t in _live_tags(db)] == ['Shelf']


def test_a_copy_archived_after_the_plan_is_skipped_and_the_rest_still_applies(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_copy('2070-1')
        gone = _copies(db, '2070-1')[0][0]
        p = set_fields.plan(db, {'1000-1': {'notes': 'kept', 'flags': [2]}, '2070-1': {'notes': 'lost', 'flags': [2]}}, {})
        db.execute("UPDATE copy SET archived_at='2026-11-24T00:00:00Z' WHERE id=?", (gone,))
        db.commit()
        res = set_fields.apply(db, p['id'])
        assert res['counts'] == {'notes': 1, 'flags': 1, 'tags_created': 1, 'renamed': 0, 'skipped': 2}
        assert _copies(db, '1000-1')[0][1] == 'kept'


def test_a_tag_is_found_whatever_the_case_of_its_name(pair):
    with db_of(pair) as db:
        Coll(db).add_copy('1000-1')
        db.execute("INSERT INTO flag(id, name, kind, shown_on_grid, created_at) VALUES('mine', 'display', 'tag', 0, '2026-11-24T00:00:00Z')")
        db.commit()
        res = set_fields.apply(db, set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {2: 'Display'})['id'])
        assert res['counts']['tags_created'] == 0 and [t[1] for t in _live_tags(db)] == ['display']


def test_undo_does_not_rename_a_tag_back_onto_a_name_another_live_tag_has_now(pair):
    with db_of(pair) as db:
        Coll(db).add_copy('1000-1')
        set_fields.apply(db, set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {})['id'])
        res = set_fields.apply(db, set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {2: 'Display'})['id'], ticked=[])
        assert res['counts']['renamed'] == 1
        db.execute("INSERT INTO flag(id, name, kind, shown_on_grid, created_at) VALUES('later', 'Brickset flag 2', 'tag', 0, '2026-11-24T00:00:00Z')")
        db.commit()
        with pytest.raises(ValueError, match='changed since'):
            undo.undo_event(db, res['event_id'])
        assert sorted(t[1] for t in _live_tags(db)) == ['Brickset flag 2', 'Display']


def test_undo_takes_back_the_map_entries_the_pull_added_even_for_a_reused_tag(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_copy('2070-1')
        db.execute("INSERT INTO flag(id, name, kind, shown_on_grid, created_at) VALUES('mine', 'display', 'tag', 0, '2026-11-24T00:00:00Z')")
        db.commit()
        first = set_fields.apply(db, set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {2: 'Display'})['id'])
        assert first['counts']['tags_created'] == 0
        undo.undo_event(db, first['event_id'])
        assert db.execute('SELECT 1 FROM setting WHERE key=?', (set_fields.MAP_KEY,)).fetchone() is None
        db.execute("UPDATE flag SET name='Shelf' WHERE id='mine'")
        db.commit()
        set_fields.apply(db, set_fields.plan(db, {'2070-1': {'notes': '', 'flags': [2]}}, {2: 'Display'})['id'])
        cid = _copies(db, '2070-1')[0][0]
        assert [t[1] for t in _copy_tags(db, cid)] == ['Display']


def test_the_plan_lists_the_renames_apply_will_make(pair):
    with db_of(pair) as db:
        Coll(db).add_copy('1000-1')
        set_fields.apply(db, set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {})['id'])
        later = set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {2: 'Display'})
        assert later['rows'] == [] and later['summary']['renames'] == 1
        assert [(r['flag'], r['before'], r['after']) for r in later['renames']] == [(2, 'Brickset flag 2', 'Display')]
        db.execute("INSERT INTO flag(id, name, kind, shown_on_grid, created_at) VALUES('mine', 'Display', 'tag', 0, '2026-11-24T00:00:00Z')")
        db.commit()
        taken = set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {2: 'Display'})
        assert taken['renames'] == [] and taken['summary']['renames'] == 0       # the name is taken: no rename is promised


def test_an_archived_only_target_makes_no_tag_and_is_counted(pair):
    with db_of(pair) as db:
        Coll(db).add_copy('1000-1')
        cid = _copies(db, '1000-1')[0][0]
        p = set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {})
        db.execute("UPDATE copy SET archived_at='2026-11-24T00:00:00Z' WHERE id=?", (cid,))
        db.commit()
        res = set_fields.apply(db, p['id'])
        assert res['counts'] == {'notes': 0, 'flags': 0, 'tags_created': 0, 'renamed': 0, 'skipped': 1}
        assert _live_tags(db) == []


def test_undo_keeps_the_map_entry_of_a_tag_the_pull_made_when_it_is_still_in_use(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_copy('2070-1')
        coll.add_copy('1000-3')
        first = set_fields.apply(db, set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {})['id'])
        tag = _live_tags(db)[0][0]
        other = _copies(db, '2070-1')[0][0]
        db.execute('INSERT INTO copy_flag(copy_id, flag_id) VALUES(?, ?)', (other, tag))   # the tag is in use elsewhere
        db.commit()
        undo.undo_event(db, first['event_id'])
        assert [t[0] for t in _live_tags(db)] == [tag]
        set_fields.apply(db, set_fields.plan(db, {'1000-3': {'notes': '', 'flags': [2]}}, {2: 'Display'})['id'])
        assert [t[1] for t in _live_tags(db)] == ['Display']          # the surviving tag was found through its map entry and renamed


def test_undo_puts_back_a_map_entry_the_pull_re_pointed(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_copy('2070-1')
        first = set_fields.apply(db, set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {})['id'])
        old = _live_tags(db)[0][0]
        db.execute("UPDATE flag SET archived_at='2026-11-24T00:00:00Z' WHERE id=?", (old,))
        db.execute("INSERT INTO flag(id, name, kind, shown_on_grid, created_at) VALUES('mine', 'Display', 'tag', 0, '2026-11-24T00:00:00Z')")
        db.commit()
        second = set_fields.apply(db, set_fields.plan(db, {'2070-1': {'notes': '', 'flags': [2]}}, {2: 'Display'})['id'])
        assert json.loads(db.execute('SELECT value FROM setting WHERE key=?', (set_fields.MAP_KEY,)).fetchone()[0]) == {'2': 'mine'}
        undo.undo_event(db, second['event_id'])
        assert json.loads(db.execute('SELECT value FROM setting WHERE key=?', (set_fields.MAP_KEY,)).fetchone()[0]) == {'2': old}
        assert first['event_id']


def test_the_plan_promises_no_rename_that_a_tag_it_creates_would_block(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_copy('2070-1')
        set_fields.apply(db, set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [2]}}, {})['id'])
        later = set_fields.plan(db, {'2070-1': {'notes': '', 'flags': [5]}}, {2: 'Display', 5: 'Display'})
        assert later['renames'] == [] and later['summary']['renames'] == 0
        res = set_fields.apply(db, later['id'])
        assert res['counts']['renamed'] == 0 and res['counts']['tags_created'] == 1


def test_rating_add_on_two_copies_and_equal_rating_gives_no_row(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_copy('1000-1')
        coll.add_copy('2070-1')
        c_eq = _copy_ratings(db, '2070-1')[0][0]
        db.execute('UPDATE copy SET rating=? WHERE id=?', (4, c_eq))
        db.commit()
        p = set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [], 'rating': 5}, '2070-1': {'notes': '', 'flags': [], 'rating': 4}}, {})
        assert len(p['rows']) == 2
        assert all(r['kind'] == 'rating' and r['table'] == 'copy' and r['state'] == 'add' and r['tickable'] and r['here'] is None and r['remote'] == 5 for r in p['rows'])
        assert p['summary'] == {'add': 2, 'conflict': 0, 'notes': 0, 'flags': 0, 'ratings': 2, 'priorities': 0, 'counts': 0, 'unmatched': 0, 'renames': 0}
        res = set_fields.apply(db, p['id'])
        assert res['counts'] == {'notes': 0, 'flags': 0, 'tags_created': 0, 'renamed': 0, 'ratings': 2}
        assert [r[1] for r in _copy_ratings(db, '1000-1')] == [5, 5]
        assert _copy_ratings(db, '2070-1')[0][1] == 4


def test_rating_conflict_keeps_by_default_and_takes_when_chosen(pair):
    with db_of(pair) as db:
        Coll(db).add_copy('1000-1')
        c1 = _copy_ratings(db, '1000-1')[0][0]
        db.execute('UPDATE copy SET rating=? WHERE id=?', (2, c1))
        db.commit()
        remote = {'1000-1': {'notes': '', 'flags': [], 'rating': 5}}
        p = set_fields.plan(db, remote, {})
        assert len(p['rows']) == 1
        row = p['rows'][0]
        assert row['key'] == f'rating:copy:{c1}' and row['kind'] == 'rating' and row['table'] == 'copy'
        assert row['state'] == 'conflict' and row['options'] == ['keep', 'take'] and row['default'] == 'keep' and row['tickable'] is False
        assert row['here'] == 2 and row['remote'] == 5
        res1 = set_fields.apply(db, p['id'])
        assert res1['counts'] == {'notes': 0, 'flags': 0, 'tags_created': 0, 'renamed': 0}
        assert _copy_ratings(db, '1000-1')[0][1] == 2
        p2 = set_fields.plan(db, remote, {})
        res2 = set_fields.apply(db, p2['id'], choices={row['key']: 'take'})
        assert res2['counts'] == {'notes': 0, 'flags': 0, 'tags_created': 0, 'renamed': 0, 'ratings': 1}
        assert _copy_ratings(db, '1000-1')[0][1] == 5


def test_rating_without_copy_counts_in_not_kept_including_wanted_only_set(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_wish(coll.item('sets', '1000-2'), quantity=1)
        p = set_fields.plan(db, {'1000-2': {'notes': '', 'flags': [], 'rating': 4}, '1000-3': {'notes': '', 'flags': [], 'rating': 3}}, {})
        assert p['rows'] == []
        assert p['not_kept'] == {'notes': 0, 'flags': 0, 'ratings': 2, 'priorities': 0, 'counts': 0}


def test_priority_one_gives_no_row_and_seven_adds_to_null_wish_and_missing_wish_counts(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_wish(coll.item('sets', '1000-1'), quantity=1)
        coll.add_wish(coll.item('sets', '1000-2'), quantity=1)
        coll.add_copy('1000-3')
        w2 = _wish_priorities(db, '1000-2')[0][0]
        p = set_fields.plan(db, {
            '1000-1': {'notes': '', 'flags': [], 'priority': 1},
            '1000-2': {'notes': '', 'flags': [], 'priority': 7},
            '1000-3': {'notes': '', 'flags': [], 'priority': 7},
        }, {})
        assert len(p['rows']) == 1
        row = p['rows'][0]
        assert row['key'] == f'priority:wish:{w2}' and row['kind'] == 'priority' and row['table'] == 'wish'
        assert row['state'] == 'add' and row['tickable'] is True and row['here'] is None and row['remote'] == 7
        assert p['not_kept'] == {'notes': 0, 'flags': 0, 'ratings': 0, 'priorities': 1, 'counts': 0}
        assert p['summary']['priorities'] == 1
        res = set_fields.apply(db, p['id'])
        assert res['counts'] == {'notes': 0, 'flags': 0, 'tags_created': 0, 'renamed': 0, 'priorities': 1}
        assert _wish_priorities(db, '1000-2')[0][1] == 7
        assert _wish_priorities(db, '1000-1')[0][1] is None


def test_priority_conflict_keeps_by_default_and_takes_when_chosen(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_wish(coll.item('sets', '1000-1'), quantity=1)
        w1 = _wish_priorities(db, '1000-1')[0][0]
        db.execute('UPDATE wish SET priority=? WHERE id=?', (3, w1))
        db.commit()
        remote = {'1000-1': {'notes': '', 'flags': [], 'priority': 7}}
        p = set_fields.plan(db, remote, {})
        assert len(p['rows']) == 1
        row = p['rows'][0]
        assert row['key'] == f'priority:wish:{w1}' and row['state'] == 'conflict'
        assert row['options'] == ['keep', 'take'] and row['default'] == 'keep' and row['tickable'] is False
        assert row['here'] == 3 and row['remote'] == 7
        res1 = set_fields.apply(db, p['id'])
        assert res1['counts'] == {'notes': 0, 'flags': 0, 'tags_created': 0, 'renamed': 0}
        assert _wish_priorities(db, '1000-1')[0][1] == 3
        p2 = set_fields.plan(db, remote, {})
        res2 = set_fields.apply(db, p2['id'], choices={row['key']: 'take'})
        assert res2['counts'] == {'notes': 0, 'flags': 0, 'tags_created': 0, 'renamed': 0, 'priorities': 1}
        assert _wish_priorities(db, '1000-1')[0][1] == 7


def test_apply_writes_ratings_and_priorities_idempotently_and_undo_restores_and_blocks(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_copy('2070-1')
        coll.add_wish(coll.item('sets', '1000-2'), quantity=1)
        c1 = _copy_ratings(db, '1000-1')[0][0]
        c2 = _copy_ratings(db, '2070-1')[0][0]
        w2 = _wish_priorities(db, '1000-2')[0][0]
        db.execute('UPDATE copy SET rating=? WHERE id=?', (2, c2))
        db.commit()
        p = set_fields.plan(db, {
            '1000-1': {'notes': '', 'flags': [], 'rating': 5},
            '2070-1': {'notes': '', 'flags': [], 'rating': 4},
            '1000-2': {'notes': '', 'flags': [], 'priority': 7},
        }, {})
        res = set_fields.apply(db, p['id'], choices={f'rating:copy:{c2}': 'take'})
        assert res['already_applied'] is False
        assert res['counts'] == {'notes': 0, 'flags': 0, 'tags_created': 0, 'renamed': 0, 'ratings': 2, 'priorities': 1}
        ev = db.execute('SELECT new_value FROM event WHERE id=?', (res['event_id'],)).fetchone()
        receipt = json.loads(ev[0])
        assert receipt['ratings'] == [{'id': c1, 'before': None, 'after': 5}, {'id': c2, 'before': 2, 'after': 4}]
        assert receipt['priorities'] == [{'id': w2, 'before': None, 'after': 7}]
        assert set_fields.apply(db, p['id']) == {'event_id': res['event_id'], 'already_applied': True, 'counts': res['counts']}

        undo.undo_event(db, res['event_id'])
        assert _copy_ratings(db, '1000-1')[0][1] is None
        assert _copy_ratings(db, '2070-1')[0][1] == 2
        assert _wish_priorities(db, '1000-2')[0][1] is None

        p2 = set_fields.plan(db, {
            '1000-1': {'notes': '', 'flags': [], 'rating': 5},
            '1000-2': {'notes': '', 'flags': [], 'priority': 7},
        }, {})
        res2 = set_fields.apply(db, p2['id'])
        db.execute('UPDATE copy SET rating=? WHERE id=?', (1, c1))
        db.commit()
        with pytest.raises(ValueError, match='changed since'):
            undo.undo_event(db, res2['event_id'])
        assert _copy_ratings(db, '1000-1')[0][1] == 1
        assert _wish_priorities(db, '1000-2')[0][1] == 7


def test_rating_or_priority_changed_after_plan_is_skipped_and_counted(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_wish(coll.item('sets', '1000-2'), quantity=1)
        c1 = _copy_ratings(db, '1000-1')[0][0]
        w2 = _wish_priorities(db, '1000-2')[0][0]
        p = set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [], 'rating': 5}, '1000-2': {'notes': '', 'flags': [], 'priority': 7}}, {})
        db.execute('UPDATE copy SET rating=? WHERE id=?', (3, c1))
        db.execute('UPDATE wish SET priority=? WHERE id=?', (2, w2))
        db.commit()
        res = set_fields.apply(db, p['id'])
        assert res['counts'] == {'notes': 0, 'flags': 0, 'tags_created': 0, 'renamed': 0, 'skipped': 2}
        assert _copy_ratings(db, '1000-1')[0][1] == 3
        assert _wish_priorities(db, '1000-2')[0][1] == 2


def test_older_receipt_without_ratings_and_priorities_keys_still_undoes(pair):
    with db_of(pair) as db:
        Coll(db).add_copy('1000-1')
        p = set_fields.plan(db, {'1000-1': {'notes': 'old note', 'flags': []}}, {})
        res = set_fields.apply(db, p['id'])
        ev = db.execute('SELECT id, new_value FROM event WHERE id=?', (res['event_id'],)).fetchone()
        receipt = json.loads(ev[1])
        receipt.pop('ratings', None)
        receipt.pop('priorities', None)
        audit(db, 'sync:' + p['id'], set_fields.FIELD, None, receipt, via='app', actor=None)    # events are append-only: a second event with the older shape
        older = db.execute('SELECT last_insert_rowid()').fetchone()[0]
        db.commit()
        undo.undo_event(db, older)
        assert _copies(db, '1000-1')[0][1] is None


def test_values_outside_the_stores_ranges_are_not_planned_and_do_not_crash(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_wish(coll.item('sets', '1000-2'), quantity=1)
        for rating, priority in ((9, 10 ** 6), ('x', 'y'), (True, True), (0, 1), (2.5, 7.0)):
            p = set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [], 'rating': rating, 'priority': priority},
                                     '1000-2': {'notes': '', 'flags': [], 'rating': rating, 'priority': priority}}, {})
            assert [r for r in p['rows'] if r['kind'] in ('rating', 'priority')] == [], (rating, priority)
            assert p['not_kept']['ratings'] == 0 and p['not_kept']['priorities'] == 0


def test_undo_skips_a_target_archived_since_and_still_restores_the_rest(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_copy('2070-1')
        a, b = _copies(db, '1000-1')[0][0], _copies(db, '2070-1')[0][0]
        res = set_fields.apply(db, set_fields.plan(db, {'1000-1': {'notes': 'one', 'flags': [], 'rating': 4},
                                                         '2070-1': {'notes': 'two', 'flags': [], 'rating': 3}}, {})['id'])
        assert res['counts']['notes'] == 2 and res['counts']['ratings'] == 2
        db.execute("UPDATE copy SET archived_at='2026-11-24T00:00:00Z' WHERE id=?", (b,))
        db.commit()
        undo.undo_event(db, res['event_id'])
        assert tuple(db.execute('SELECT note, rating FROM copy WHERE id=?', (a,)).fetchone()) == (None, None)
        assert tuple(db.execute('SELECT note, rating FROM copy WHERE id=?', (b,)).fetchone()) == ('two', 3)      # the archived copy is left as it is


def test_undo_records_how_many_archived_targets_it_left_and_handles_a_wish(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_wish(coll.item('sets', '1000-2'), quantity=1)
        wish = _wishes(db, '1000-2')[0][0]
        res = set_fields.apply(db, set_fields.plan(db, {'1000-1': {'notes': '', 'flags': [], 'rating': 4},
                                                         '1000-2': {'notes': 'wish note', 'flags': [], 'priority': 7}}, {})['id'])
        assert res['counts']['ratings'] == 1 and res['counts']['priorities'] == 1
        db.execute("UPDATE wish SET archived_at='2026-11-24T00:00:00Z' WHERE id=?", (wish,))
        db.commit()
        undone = undo.undo_event(db, res['event_id'])
        assert tuple(db.execute('SELECT rating FROM copy WHERE archived_at IS NULL').fetchone()) == (None,)
        assert tuple(db.execute('SELECT note, priority FROM wish WHERE id=?', (wish,)).fetchone()) == ('wish note', 7)
        payload = json.loads(db.execute('SELECT new_value FROM event WHERE id=?', (undone['undo_event_id'],)).fetchone()[0])
        assert payload == {'undoes': res['event_id'], 'skipped': 2}                                  # the wish's note and priority


def test_the_receipt_counts_keep_their_order_when_every_kind_of_row_is_applied(pair):
    with db_of(pair) as db:
        coll = Coll(db)
        coll.add_copy('1000-1')
        coll.add_copy('2070-1', condition='used')
        coll.add_wish(coll.item('sets', '1000-2'), quantity=1)
        merged = coll.local('minifigure', 'Merged', born_key='fig-merged')
        restored = coll.local('minifigure', 'Restored', born_key='fig-restored')
        removed = coll.local('minifigure', 'Removed', born_key='fig-removed')
        coll.local('minifigure', 'Added', born_key='fig-added')
        coll.local('minifigure', 'Wanted', born_key='fig-wanted')
        coll.add_stock('minifigure', merged, quantity=1, condition=None)
        old = coll.add_stock('minifigure', restored, quantity=1, condition=None)
        db.execute("UPDATE main.stock SET archived_at='2026-01-01T00:00:00.000Z' WHERE id=?", (old,))
        coll.add_wish(removed, quantity=1)
        db.commit()
        c1 = _copy_ratings(db, '1000-1')[0][0]
        p = set_fields.plan(db, {
            '1000-1': {'notes': 'one', 'flags': [3], 'rating': 5},
            '2070-1': {'notes': '', 'flags': [], 'rating': 4, 'counts': {'new': 1, 'used': 0}},
            '1000-2': {'notes': '', 'flags': [], 'priority': 7},
        }, {}, minifigs={
            'fig-added': {'name': 'Added', 'loose': 2, 'wanted': False},
            'fig-merged': {'name': 'Merged', 'loose': 3, 'wanted': False},
            'fig-restored': {'name': 'Restored', 'loose': 2, 'wanted': False},
            'fig-wanted': {'name': 'Wanted', 'loose': 0, 'wanted': True},
            'fig-removed': {'name': 'Removed', 'loose': 0, 'wanted': False},
        })
        db.execute('UPDATE copy SET note=?, rating=? WHERE id=?', ('later', 3, c1))      # changed after the plan: skipped
        db.commit()
        ticked = [r['key'] for r in p['rows'] if r.get('tickable')]
        choices = {r['key']: 'take' for r in p['rows'] if r['state'] == 'conflict'}
        res = set_fields.apply(db, p['id'], ticked, choices=choices)
        assert list(res['counts']) == ['notes', 'flags', 'tags_created', 'renamed', 'ratings', 'priorities', 'conditions', 'stock_added',
                                       'stock_merged', 'stock_restored', 'wishes_added', 'wishes_archived', 'skipped']
