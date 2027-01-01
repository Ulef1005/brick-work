"""#524 own import apply and undo tests. Invented data."""
from contextlib import closing
import io
import json
import zipfile

import pytest

from brickwork.core import build_state, duplicates, errors, own_export, own_import, undo
from brickwork.core.connect import connect
from brickwork.store4 import bricklink_api
from tests.app4 import Coll, app4, coll, make_pair, pair, undo_trail, world  # noqa: F401


def _fresh_db(tmp_path):
    empty_dir = tmp_path / 'empty'
    empty_dir.mkdir()
    return make_pair(empty_dir, rich=True)


def _receipt(db, event_id):
    row = db.execute('SELECT new_value FROM main.event WHERE id=?', (event_id,)).fetchone()
    return json.loads(row[0])


def _live_counts(db):
    return {
        t: db.execute(f'SELECT count(*) FROM main.{t} WHERE archived_at IS NULL').fetchone()[0]
        for t in own_import.WRITE_ORDER
    }


def test_apply_into_fresh_install_keeps_marks_and_origin(coll, world, tmp_path):
    part = coll.db.execute(
        'SELECT id FROM main.copy_part WHERE copy_id=? AND copy_figure_id IS NULL AND retired_at IS NULL ORDER BY id LIMIT 1',
        (world.copy_a,),
    ).fetchone()
    assert part is not None
    coll.sql('UPDATE copy_part SET checked=1, missing=1 WHERE id=?', (part['id'],))
    coll.sql("UPDATE copy SET checked_by='rebrickable' WHERE id=?", (world.copy_a,))
    content = own_export.build(coll.db)['content']

    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, content)
        applied = own_import.apply(db, planned['id'], queue=False)
        assert applied['already_applied'] is False
        assert applied['event_id'] > 0
        counts = applied['counts']
        assert counts['storages'] == planned['counts']['storage']['new'] == 1
        assert counts['places'] == planned['counts']['place']['new'] == 1
        assert counts['lots'] == planned['counts']['lot']['new'] == 1
        assert counts['copies'] == planned['counts']['copy']['new'] == 3
        assert counts['stock_lines'] == planned['counts']['stock']['new'] == 4
        assert counts['wishes'] == planned['counts']['wish']['new'] == 2
        assert counts['differences'] == 0
        assert counts['unresolved'] == sum(c['unresolved'] for c in planned['counts'].values())

        copies = db.execute('SELECT * FROM main.copy WHERE archived_at IS NULL').fetchall()
        stocks = db.execute('SELECT * FROM main.stock WHERE archived_at IS NULL').fetchall()
        wishes = db.execute('SELECT * FROM main.wish WHERE archived_at IS NULL').fetchall()
        assert len(copies) == 3
        assert len(stocks) == 4
        assert len(wishes) == 2
        assert all(r['added_via'] == 'brickwork_export' for r in copies)
        assert all(r['added_via'] == 'brickwork_export' for r in stocks)
        assert all(r['added_via'] == 'brickwork_export' for r in wishes)

        receipt = _receipt(db, applied['event_id'])
        assert receipt['source'] == 'brickwork_export'
        new_copy_a = receipt['origin'][world.copy_a]
        copy_a_row = db.execute('SELECT * FROM main.copy WHERE id=?', (new_copy_a,)).fetchone()
        assert copy_a_row['checked_by'] == 'rebrickable'
        marked = db.execute(
            'SELECT count(*) FROM main.copy_part WHERE copy_id=? AND checked=1 AND missing=1 AND retired_at IS NULL',
            (new_copy_a,),
        ).fetchone()[0]
        assert marked == 1


def test_second_apply_returns_already_applied(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, content)
        first = own_import.apply(db, planned['id'], queue=False)
        before = _live_counts(db)
        events_before = db.execute('SELECT count(*) FROM main.event').fetchone()[0]

        second = own_import.apply(db, planned['id'], queue=False)
        assert second['already_applied'] is True
        assert second['event_id'] == first['event_id']
        assert second['counts'] == first['counts']
        assert _live_counts(db) == before
        assert db.execute('SELECT count(*) FROM main.event').fetchone()[0] == events_before


def test_import_same_file_into_same_install_writes_nothing(coll, world):
    content = own_export.build(coll.db)['content']
    before = _live_counts(coll.db)
    planned = own_import.plan(coll.db, content)
    applied = own_import.apply(coll.db, planned['id'], queue=False)

    assert applied['already_applied'] is False
    counts = applied['counts']
    for key in ('storages', 'places', 'flags', 'lots', 'wishlists', 'copies', 'stock_lines', 'stock', 'wishes', 'differences', 'unresolved'):
        assert counts[key] == 0
    assert counts['skipped'] == sum(c['here'] for c in planned['counts'].values())
    assert counts['skipped'] > 0
    assert _live_counts(coll.db) == before


def test_undo_reverses_only_imported_rows_and_refuses_after_edit(coll, world, tmp_path):
    coll.sql(
        "INSERT INTO main.wishlist(id, name, note, sort, created_at) VALUES('wl-extra', 'Holiday', 'Gifts', 1, '2026-10-26T12:00:00Z')"
    )
    content = own_export.build(coll.db)['content']

    with closing(connect(_fresh_db(tmp_path))) as db:
        db.execute("INSERT INTO main.storage(id, name, created_at) VALUES('keep-storage', 'Keep Shelf', '2026-10-26T12:00:00Z')")
        db.execute("INSERT INTO main.place(id, name, created_at) VALUES('keep-place', 'Keep Shop', '2026-10-26T12:00:00Z')")
        db.execute("INSERT INTO main.wishlist(id, name, created_at) VALUES('keep-wl', 'Keep List', '2026-10-26T12:00:00Z')")
        db.commit()
        before = _live_counts(db)

        planned = own_import.plan(db, content)
        applied = own_import.apply(db, planned['id'], queue=False)
        assert applied['counts']['wishlists'] == 1
        receipt = _receipt(db, applied['event_id'])
        copy_id = receipt['copies'][0]
        original_note = db.execute('SELECT note FROM main.copy WHERE id=?', (copy_id,)).fetchone()[0]

        db.execute("UPDATE main.copy SET note='Edited later' WHERE id=?", (copy_id,))
        db.commit()
        after_import = _live_counts(db)
        with pytest.raises(ValueError, match='Something from this import has changed since · undo the later change first'):
            undo.undo_event(db, applied['event_id'])
        assert _live_counts(db) == after_import
        assert db.execute('SELECT 1 FROM main.event_undo WHERE event_id=?', (applied['event_id'],)).fetchone() is None

        db.execute('UPDATE main.copy SET note=? WHERE id=?', (original_note, copy_id))
        db.commit()
        undo.undo_event(db, applied['event_id'])
        assert _live_counts(db) == before
        assert db.execute("SELECT archived_at FROM main.storage WHERE id='keep-storage'").fetchone()[0] is None
        assert db.execute("SELECT archived_at FROM main.place WHERE id='keep-place'").fetchone()[0] is None
        assert db.execute("SELECT archived_at FROM main.wishlist WHERE id='keep-wl'").fetchone()[0] is None
        assert db.execute("SELECT archived_at FROM main.wishlist WHERE id='wl-extra'").fetchone()[0] is not None
        assert db.execute('SELECT 1 FROM main.event_undo WHERE event_id=?', (applied['event_id'],)).fetchone() is not None


def test_an_undo_reverses_wishes_copies_and_stock_in_a_fixed_order_977(coll, world, tmp_path, monkeypatch):
    for name in bricklink_api.KEY_ENVS:
        monkeypatch.setenv(name, 'x')
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        Coll(db).setting('prefer_bricklink_inventory', 'true')              # a copy waits for BrickLink's list: Undo cancels that first
        applied = own_import.apply(db, own_import.plan(db, content)['id'], queue=False)
        receipt = _receipt(db, applied['event_id'])
        assert len(receipt['wishes']) == 2 and all(w['created'] for w in receipt['wishes'])
        assert len(receipt['stock']) == 4 and len(receipt['copies']) == 3 and len(receipt['pending']) == 3
        last = db.execute('SELECT max(id) FROM main.event').fetchone()[0]
        undone = undo.undo_event(db, applied['event_id'])
        events, wishes, copies, final, linked = undo_trail(db, last)
        assert events == [('wish', 'undo_import')] * 2 + [('copy', 'pending_cancel'), ('copy', 'archived_at')] * 3 + [('import', 'undo')]
        stamp = wishes[0][2]
        assert len(wishes) == 2 and all(archived == stamp and updated == stamp for archived, _, updated in wishes)
        assert copies == [(stamp, None, stamp)] * 3
        assert db.execute('SELECT count(*) FROM main.stock WHERE archived_at IS NULL').fetchone()[0] == 0
        assert final[0] == undone['undo_event_id'] and json.loads(final[1]) == {'undoes': applied['event_id']} and linked == [(applied['event_id'], final[0])]


def test_apply_skips_id_created_meanwhile(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, content)
        place_row = planned['tables']['place'][0]
        storage_row = planned['tables']['storage'][0]
        db.execute(
            'INSERT INTO main.place(id, name, kind, created_at) VALUES(?, ?, ?, ?)',
            (place_row['id'], place_row['name'], place_row['kind'], '2026-10-26T12:00:00Z'),
        )
        db.execute(
            'INSERT INTO main.storage(id, name, type, parent_id, note, created_at) VALUES(?, ?, ?, ?, ?, ?)',
            (storage_row['id'], 'Renamed meanwhile', storage_row['type'], storage_row['parent_id'], storage_row['note'], '2026-10-26T12:00:00Z'),
        )
        db.commit()

        applied = own_import.apply(db, planned['id'], queue=False)
        counts = applied['counts']
        assert counts['places'] == 0
        assert counts['storages'] == 0
        assert counts['skipped'] >= 2
        assert counts['differences'] == 1
        assert counts['copies'] == 3
        assert db.execute('SELECT name FROM main.storage WHERE id=?', (storage_row['id'],)).fetchone()[0] == 'Renamed meanwhile'

        with pytest.raises(errors.ValidationFailed):
            own_import.apply(db, '0' * 32, queue=False)


def test_cli_import_file_apply_adds_the_new_copy_and_prints_the_undo(app4, coll, world, pair, tmp_path, capsys):
    from brickwork.web.cli import main
    from tests.test_own_import import _repack

    def mutate(name, data):
        if name != 'data/copy.jsonl':
            return data
        lines = data.splitlines()
        lines[0] = json.dumps(dict(json.loads(lines[0]), id='ffffffff-0000-4000-8000-000000000002')).encode()
        return b'\n'.join(lines) + b'\n'
    target = tmp_path / 'export.zip'
    target.write_bytes(_repack(own_export.build(coll.db)['content'], mutate=mutate))
    before = coll.db.execute('SELECT count(*) FROM main.copy WHERE archived_at IS NULL').fetchone()[0]

    assert main(['import-file', str(target), '--apply', '--json']) == 0
    done = json.loads(capsys.readouterr().out)
    assert done['counts']['copies'] == 1 and done['event_id']
    assert coll.db.execute('SELECT count(*) FROM main.copy WHERE archived_at IS NULL').fetchone()[0] == before + 1

    assert main(['import-file', str(target), '--apply']) == 0
    assert 'copies' not in capsys.readouterr().out


def test_a_zero_stock_row_is_unresolved_and_a_wish_already_wished_is_skipped(coll, world, tmp_path):
    from tests.test_own_import import _repack
    content = own_export.build(coll.db)['content']
    assert own_import._value_problem('stock', {'kind': 'part', 'quantity': 0, 'color': {'key': 1}}) == 'Quantity must be a whole number'

    def fresh_ids(name, data):
        if name != 'data/wish.jsonl':
            return data
        return b'\n'.join(json.dumps(dict(json.loads(l), id=f'ffffffff-0000-4000-8000-0000000000{i:02d}')).encode()
                          for i, l in enumerate(data.splitlines())) + b'\n'
    again = _repack(content, mutate=fresh_ids)
    before = coll.db.execute('SELECT count(*), sum(quantity) FROM main.wish WHERE archived_at IS NULL').fetchone()
    assert before[0] > 0
    planned = own_import.plan(coll.db, again)
    assert planned['counts']['wish']['new'] == 0 and planned['counts']['wish']['here'] == before[0]
    done = own_import.apply(coll.db, planned['id'], via='cli', actor='test')
    after = coll.db.execute('SELECT count(*), sum(quantity) FROM main.wish WHERE archived_at IS NULL').fetchone()
    assert tuple(after) == tuple(before) and done['counts']['wishes'] == 0


def test_a_stock_row_with_a_pile_already_here_is_here_and_apply_leaves_the_pile(coll, world):
    from tests.test_own_import import _repack

    def fresh_ids(name, data):
        if name != 'data/stock.jsonl':
            return data
        return b'\n'.join(json.dumps(dict(json.loads(l), id=f'ffffffff-0000-4000-8000-0000000001{i:02d}')).encode()
                          for i, l in enumerate(data.splitlines())) + b'\n'
    again = _repack(own_export.build(coll.db)['content'], mutate=fresh_ids)
    before = coll.db.execute('SELECT count(*), sum(quantity) FROM main.stock WHERE archived_at IS NULL AND kind!=\'minifigure\'').fetchone()
    assert before[0] > 0
    planned = own_import.plan(coll.db, again)
    assert planned['counts']['stock']['new'] == 1                  # the minifigure row: the store keeps no merge key for it
    own_import.apply(coll.db, planned['id'], via='cli', actor='test')
    after = coll.db.execute('SELECT count(*), sum(quantity) FROM main.stock WHERE archived_at IS NULL AND kind!=\'minifigure\'').fetchone()
    assert tuple(after) == tuple(before)


def test_a_nameless_row_and_an_unknown_condition_are_unresolved_not_new():
    assert own_import._value_problem('storage', {'id': 's1'}) == 'It has no name'
    assert own_import._value_problem('copy', {'id': 'c1', 'condition': 'sealed'}) == 'This condition is not one this install knows'
    assert own_import._value_problem('copy', {'id': 'c1', 'condition': 'used'}) is None


# ---------- the build state of a copy (#1819) ----------

BAD_STATE = 'Build state must be built, in_progress, disassembled or parted_out'


def _exported_copies(content):
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return {r['id']: r for r in map(json.loads, archive.read('data/copy.jsonl').decode('utf-8').splitlines())}


def _with_copies(content, change):
    """The export file with `change(row)` in place of every copy row."""
    from tests.test_own_import import _repack

    def mutate(name, data):
        if name != 'data/copy.jsonl':
            return data
        return b'\n'.join(json.dumps(change(json.loads(line))).encode() for line in data.splitlines()) + b'\n'
    return _repack(content, mutate=mutate)


def test_every_build_state_survives_export_import_and_a_second_export(coll, world, tmp_path):
    states = {coll.add_copy('1000-1', build_state=state): state for state in build_state.STATES}
    states.update({world.copy_a: None, world.copy_b: None})                     # copy B is sealed
    content = own_export.build(coll.db)['content']
    first = _exported_copies(content)
    assert {i: first[i]['build_state'] for i in states} == states
    with closing(connect(_fresh_db(tmp_path))) as db:
        before = _live_counts(db)
        applied = own_import.apply(db, own_import.plan(db, content)['id'], queue=False)
        assert applied['counts']['copies'] == 7
        placed = _receipt(db, applied['event_id'])['origin']
        rows = {r['id']: r for r in db.execute('SELECT id, completeness, build_state FROM main.copy')}
        assert {i: rows[placed[i]]['build_state'] for i in states} == states
        assert rows[placed[world.copy_b]]['completeness'] == 'sealed' and build_state.shown(rows[placed[world.copy_b]]) == 'sealed'
        second = _exported_copies(own_export.build(db)['content'])
        assert {i: second[placed[i]]['build_state'] for i in states} == states
        assert second[placed[world.copy_b]]['completeness'] == 'sealed'

        undo.undo_event(db, applied['event_id'])
        assert _live_counts(db) == before


def test_a_file_without_the_build_state_imports_with_none(coll, world, tmp_path):
    coll.add_copy('1000-1', build_state='built')
    old = _with_copies(own_export.build(coll.db)['content'], lambda row: {k: v for k, v in row.items() if k != 'build_state'})
    assert all('build_state' not in row for row in _exported_copies(old).values())
    with closing(connect(_fresh_db(tmp_path))) as db:
        applied = own_import.apply(db, own_import.plan(db, old)['id'], queue=False)
        assert applied['counts']['copies'] == 4
        assert [r[0] for r in db.execute('SELECT build_state FROM main.copy WHERE archived_at IS NULL')] == [None] * 4


@pytest.mark.parametrize('state', ['sealed', 'x', '', 1, 1.5, True, False, ['built'], {'built': 1}])
def test_an_unknown_build_state_is_a_problem_not_a_crash(state):
    assert own_import._value_problem('copy', {'id': 'c1', 'build_state': state}) == BAD_STATE


def test_a_sealed_copy_with_a_build_state_is_a_problem():
    for state in build_state.STATES:
        assert own_import._value_problem('copy', {'id': 'c1', 'completeness': 'sealed', 'build_state': state}) == 'A sealed copy has no build state'
        assert own_import._value_problem('copy', {'id': 'c1', 'completeness': 'complete', 'build_state': state}) is None
    assert own_import._value_problem('copy', {'id': 'c1', 'completeness': 'sealed', 'build_state': None}) is None


def test_a_file_with_a_bad_build_state_leaves_those_copies_unresolved(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, _with_copies(content, lambda row: dict(row, build_state=['built'])))
        assert planned['counts']['copy']['new'] == 0 and planned['counts']['copy']['unresolved'] == 3
        assert {r['reason'] for r in planned['rows']['copy']} == {BAD_STATE}
        planned = own_import.plan(db, _with_copies(content, lambda row: dict(row, build_state='built')))
        assert planned['counts']['copy']['new'] == 2                              # the sealed one stays behind
        assert [(r['id'], r['reason']) for r in planned['rows']['copy']] == [(world.copy_b, 'A sealed copy has no build state')]


# ---------- the choice to keep all copies of a set (#2052) ----------

BAD_KEPT = 'Kept copies must be a whole number of at least 2'


def _kept_pair(coll):
    """Two kept copies of 1000-1; returns their ids and the set's item id."""
    ids = [coll.add_copy('1000-1'), coll.add_copy('1000-1')]
    item = coll.item('sets', '1000-1')
    duplicates.keep(coll.db, item)
    return ids, item


def test_a_kept_pair_survives_export_import_and_a_second_export(coll, tmp_path):
    ids, item = _kept_pair(coll)
    plain = coll.add_copy('2070-1')
    content = own_export.build(coll.db)['content']
    first = _exported_copies(content)
    assert [first[i]['kept_copies'] for i in ids] == [2, 2]
    assert 'kept_copies' not in first[plain]
    with closing(connect(_fresh_db(tmp_path))) as db:
        before = _live_counts(db)
        applied = own_import.apply(db, own_import.plan(db, content)['id'], queue=False)
        assert applied['counts']['copies'] == 3
        placed = _receipt(db, applied['event_id'])['origin']
        assert duplicates.get(db, item)['kept'] is True
        second = _exported_copies(own_export.build(db)['content'])
        assert [second[placed[i]]['kept_copies'] for i in ids] == [2, 2]
        assert 'kept_copies' not in second[placed[plain]]

        undo.undo_event(db, applied['event_id'])
        assert _live_counts(db) == before


def test_a_file_without_the_kept_number_imports_with_none(coll, tmp_path):
    _, item = _kept_pair(coll)
    old = _with_copies(own_export.build(coll.db)['content'], lambda row: {k: v for k, v in row.items() if k != 'kept_copies'})
    assert all('kept_copies' not in row for row in _exported_copies(old).values())
    with closing(connect(_fresh_db(tmp_path))) as db:
        applied = own_import.apply(db, own_import.plan(db, old)['id'], queue=False)
        assert applied['counts']['copies'] == 2
        assert [r[0] for r in db.execute('SELECT kept_copies FROM main.copy WHERE archived_at IS NULL')] == [None] * 2
        assert [s['item_id'] for s in duplicates.find(db)] == [item]


def test_a_kept_pair_beside_a_copy_already_here_is_a_duplicate_again(coll, tmp_path):
    _, item = _kept_pair(coll)
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        Coll(db).add_copy('1000-1')
        own_import.apply(db, own_import.plan(db, content)['id'], queue=False)
        found = duplicates.get(db, item)
        assert len(found['copies']) == 3 and found['kept'] is False
        assert [s['item_id'] for s in duplicates.find(db)] == [item]


@pytest.mark.parametrize('value', [1, 0, -2, True, False, 2.0, '2', [2], {'a': 2}, 2**63])
def test_a_bad_kept_number_is_a_problem_not_a_crash(value):
    assert own_import._value_problem('copy', {'id': 'c1', 'kept_copies': value}) == BAD_KEPT


def test_a_kept_number_of_at_least_two_or_none_is_fine():
    for value in (None, 2, 3, 2**63 - 1):
        assert own_import._value_problem('copy', {'id': 'c1', 'kept_copies': value}) is None
    assert own_import._value_problem('copy', {'id': 'c1'}) is None


def test_a_file_with_a_bad_kept_number_leaves_those_copies_unresolved(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, _with_copies(content, lambda row: dict(row, kept_copies=1)))
        assert planned['counts']['copy']['new'] == 0 and planned['counts']['copy']['unresolved'] == 3
        assert {r['reason'] for r in planned['rows']['copy']} == {BAD_KEPT}
