"""#1868: the store for custom sets, their versions and lines. Triggers, CHECKs, unique indexes, merges and undo receipts."""
from contextlib import closing
import sqlite3

import pytest

from brickwork.core import collection, undo
from brickwork.store4 import merge as moves
from brickwork.store4.connect import bring_up_to_date, connect
from tests.test_schema_415_custom_sets import file_414

TS = '2026-12-26T01:30:00.000Z'
COLOR = 1000000001
SET_A = 1000000001
SET_B = 1000000002
PART_A = 1000000011
PART_B = 1000000012
PART_C = 1000000013


def _open_db(tmp_path):
    db = connect(tmp_path / 'brickwork.db', tmp_path / 'catalogue.db')
    assert db.execute('PRAGMA foreign_keys').fetchone()[0] == 1
    db.execute(
        'INSERT OR IGNORE INTO color(id,origin,name,rgb,is_trans,born_provider,born_key,created_at,updated_at)'
        " VALUES(?,'local','Test Red','FF0000',0,'bricklink','5',?,?)",
        (COLOR, TS, TS),
    )
    db.commit()
    return db


def _add_item(db, item_id, kind='set', *, origin='local', kind_source='manual', name=None,
              born_provider=None, born_namespace=None, born_key=None, merged_into=None):
    db.execute(
        'INSERT INTO item(id,origin,kind,kind_source,name,born_provider,born_namespace,born_key,merged_into,created_at,updated_at)'
        ' VALUES(?,?,?,?,?,?,?,?,?,?,?)',
        (item_id, origin, kind, kind_source, name or f'Item {item_id}',
         born_provider, born_namespace, born_key, merged_into, TS, TS),
    )
    return item_id


def _add_custom(db, item_id, number='BW-1', **values):
    row = {'item_id': item_id, 'number': number, 'is_own': 0, 'designer': None, 'link': None, 'licence': None,
           'created_at': TS, 'updated_at': TS, 'archived_at': None, **values}
    return db.execute(
        f"INSERT INTO custom_item({', '.join(row)}) VALUES({', '.join('?' * len(row))})",
        tuple(row.values()),
    ).lastrowid


def _add_version(db, item_id, seq=1, **values):
    row = {'item_id': item_id, 'seq': seq, 'is_latest': 1, 'made_from': 'file', 'format': 'xml',
           'file_name': 'parts.xml', 'digest': f'digest-{seq}', 'created_at': TS, **values}
    return db.execute(
        f"INSERT INTO custom_item_version({', '.join(row)}) VALUES({', '.join('?' * len(row))})",
        tuple(row.values()),
    ).lastrowid


def _add_line(db, version_id, position=0, **values):
    row = {'version_id': version_id, 'position': position, 'raw_provider': 'bricklink', 'raw_type': 'PART',
           'raw_no': '3001', 'raw_color': '5', 'raw_name': 'Brick 2 x 4', 'quantity': 2, 'is_spare': 0,
           'item_id': None, 'color_id': None, 'state': 'unmatched', **values}
    return db.execute(
        f"INSERT INTO custom_item_line({', '.join(row)}) VALUES({', '.join('?' * len(row))})",
        tuple(row.values()),
    ).lastrowid


def _add_copy(db, copy_id, item_id, **values):
    row = {'id': copy_id, 'item_id': item_id, 'inventory_source': 'none', 'inventory_version': None,
           'inventory_digest': None, 'custom_version_id': None, 'created_at': TS, 'updated_at': TS, **values}
    db.execute(
        f"INSERT INTO copy({', '.join(row)}) VALUES({', '.join('?' * len(row))})",
        tuple(row.values()),
    )
    return copy_id


def _all_lines(db):
    return [dict(r) for r in db.execute('SELECT * FROM custom_item_line ORDER BY id')]


def _rewrite_same(db, table, row_id):
    names = [r['name'] for r in db.execute(f'PRAGMA main.table_xinfo({table})') if r['hidden'] == 0]
    row = dict(db.execute(f"SELECT {', '.join(names)} FROM {table} WHERE id=?", (row_id,)).fetchone())
    db.execute(f"UPDATE {table} SET {', '.join(f'{c}=?' for c in names)} WHERE id=?", (*row.values(), row_id))
    assert dict(db.execute(f"SELECT {', '.join(names)} FROM {table} WHERE id=?", (row_id,)).fetchone()) == row


# ---------- triggers ----------

@pytest.mark.parametrize('case, message', [
    ('catalogue', 'custom_item.item_id: unmerged local item without a provider number needed'),
    ('born_provider', 'custom_item.item_id: unmerged local item without a provider number needed'),
    ('merged', 'custom_item.item_id: unmerged local item without a provider number needed'),
    ('part', 'custom_item.item_id: set needed'),
])
def test_custom_item_insert_guards(tmp_path, case, message):
    with closing(_open_db(tmp_path)) as db:
        if case == 'catalogue':
            target = _add_item(db, 500, 'set', origin='catalogue', kind_source='namespace',
                               born_provider='rebrickable', born_namespace='sets', born_key='500-1')
        elif case == 'born_provider':
            target = _add_item(db, SET_A, 'set', kind_source='bricklink',
                               born_provider='bricklink', born_namespace='S', born_key='100-1')
        elif case == 'merged':
            other = _add_item(db, SET_B, 'set')
            target = _add_item(db, SET_A, 'set', merged_into=other)
        else:
            target = _add_item(db, PART_A, 'part')
        with pytest.raises(sqlite3.IntegrityError) as exc:
            _add_custom(db, target)
        assert str(exc.value) == message


def test_a_set_whose_copy_has_another_parts_list_cannot_become_a_custom_set(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_copy(db, 'c1', SET_A, inventory_source='rebrickable', inventory_version=1, inventory_digest='d')
        with pytest.raises(sqlite3.IntegrityError) as exc:
            _add_custom(db, SET_A)
        assert str(exc.value) == 'custom_item.item_id: a copy of this set has another parts list'
        db.execute("UPDATE copy SET archived_at=? WHERE id='c1'", (TS,))
        with pytest.raises(sqlite3.IntegrityError):                       # an archived copy can come back
            _add_custom(db, SET_A)


def test_a_set_whose_copy_has_no_parts_list_can_become_a_custom_set(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_copy(db, 'c1', SET_A)
        assert _add_custom(db, SET_A)


@pytest.mark.parametrize('column', ['format', 'file_name'])
def test_a_version_column_does_not_change_from_or_to_null(tmp_path, column):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_custom(db, SET_A)
        filled = _add_version(db, SET_A, seq=1)
        empty = _add_version(db, SET_A, seq=2, is_latest=0, made_from='edit', format=None, file_name=None)
        for vid, value in ((filled, None), (empty, 'xml')):
            with pytest.raises(sqlite3.IntegrityError, match='only is_latest changes'):
                db.execute(f'UPDATE custom_item_version SET {column}=? WHERE id=?', (value, vid))


def test_undo_puts_the_version_of_a_copy_back(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_custom(db, SET_A)
        v1 = _add_version(db, SET_A, seq=1, is_latest=0)
        v2 = _add_version(db, SET_A, seq=2)
        _add_copy(db, 'c1', SET_A, custom_version_id=v1)
        before = collection.snapshot(db, 'copy', ['c1'])
        db.execute("UPDATE copy SET custom_version_id=? WHERE id='c1'", (v2,))
        event_id = collection.receipt(db, [('copy', before, collection.snapshot(db, 'copy', ['c1']))], 'save')
        db.commit()
        undo.undo_event(db, event_id, via='app', actor=None)
        assert db.execute("SELECT custom_version_id FROM copy WHERE id='c1'").fetchone()[0] == v1


def test_custom_item_item_id_cannot_change(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_item(db, SET_B, 'set')
        cid = _add_custom(db, SET_A)
        with pytest.raises(sqlite3.IntegrityError) as exc:
            db.execute('UPDATE custom_item SET item_id=? WHERE id=?', (SET_B, cid))
        assert str(exc.value) == 'custom_item.item_id: never changes'


def test_custom_set_cannot_change_kind(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_custom(db, SET_A)
        with pytest.raises(sqlite3.IntegrityError) as exc:
            db.execute("UPDATE item SET kind='gear' WHERE id=?", (SET_A,))
        assert str(exc.value) == 'kind change refused: a custom item is a set'


@pytest.mark.parametrize('column, value', [
    ('item_id', SET_B),
    ('seq', 2),
    ('made_from', 'edit'),
    ('digest', 'other-digest'),
    ('format', 'csv'),
    ('file_name', 'other.xml'),
    ('created_at', '2026-12-27T00:00:00.000Z'),
])
def test_custom_item_version_fixed_columns_refuse_change(tmp_path, column, value):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_item(db, SET_B, 'set')
        _add_custom(db, SET_A, 'BW-1')
        _add_custom(db, SET_B, 'BW-2')
        vid = _add_version(db, SET_A, seq=1, made_from='file', digest='d1')
        with pytest.raises(sqlite3.IntegrityError) as exc:
            db.execute(f'UPDATE custom_item_version SET {column}=? WHERE id=?', (value, vid))
        assert str(exc.value) == 'custom_item_version: only is_latest changes'


@pytest.mark.parametrize('column, value', [
    ('version_id', 'other_version'),
    ('position', 1),
    ('raw_provider', 'rebrickable'),
    ('raw_type', 'MINIFIG'),
    ('raw_no', '3002'),
    ('raw_color', '4'),
    ('raw_name', 'Other Brick'),
    ('quantity', 3),
    ('is_spare', 1),
])
def test_custom_item_line_fixed_columns_refuse_change(tmp_path, column, value):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_custom(db, SET_A)
        v1 = _add_version(db, SET_A, seq=1, is_latest=0)
        v2 = _add_version(db, SET_A, seq=2, is_latest=1)
        lid = _add_line(db, v1, position=0)
        target = v2 if value == 'other_version' else value
        with pytest.raises(sqlite3.IntegrityError) as exc:
            db.execute(f'UPDATE custom_item_line SET {column}=? WHERE id=?', (target, lid))
        assert str(exc.value) == 'custom_item_line: only the match changes, a new quantity is a new version'


@pytest.mark.parametrize('kind', ['set', 'merged_part'])
def test_custom_item_line_rejects_set_or_merged_part_on_insert_and_update(tmp_path, kind):
    message = 'custom_item_line.item_id: unmerged part or minifigure needed'
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_item(db, PART_A, 'part')
        _add_item(db, PART_B, 'part')
        _add_item(db, PART_C, 'part', merged_into=PART_B)
        _add_custom(db, SET_A)
        vid = _add_version(db, SET_A)
        bad_item = SET_A if kind == 'set' else PART_C
        with pytest.raises(sqlite3.IntegrityError) as exc:
            _add_line(db, vid, position=0, item_id=bad_item, color_id=COLOR, state='matched')
        assert str(exc.value) == message
        lid = _add_line(db, vid, position=1, item_id=PART_A, color_id=COLOR, state='matched')
        with pytest.raises(sqlite3.IntegrityError) as exc:
            db.execute('UPDATE custom_item_line SET item_id=? WHERE id=?', (bad_item, lid))
        assert str(exc.value) == message


@pytest.mark.parametrize('case', ['other_set_version', 'version_with_source', 'custom_set_with_source'])
def test_copy_custom_version_guards_on_insert_and_update(tmp_path, case):
    message = 'copy.custom_version_id: a version of this custom item and no other parts list needed'
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_item(db, SET_B, 'set')
        _add_custom(db, SET_A, 'BW-1')
        _add_custom(db, SET_B, 'BW-2')
        ver_a = _add_version(db, SET_A)
        ver_b = _add_version(db, SET_B)
        if case == 'other_set_version':
            bad = {'custom_version_id': ver_b}
            start_ver = ver_a
        elif case == 'version_with_source':
            bad = {'custom_version_id': ver_a, 'inventory_source': 'rebrickable', 'inventory_version': 1, 'inventory_digest': 'd'}
            start_ver = ver_a
        else:
            bad = {'custom_version_id': None, 'inventory_source': 'rebrickable', 'inventory_version': 1, 'inventory_digest': 'd'}
            start_ver = None
        with pytest.raises(sqlite3.IntegrityError) as exc:
            _add_copy(db, 'bad', SET_A, **bad)
        assert str(exc.value) == message
        _add_copy(db, 'good', SET_A, custom_version_id=start_ver)
        with pytest.raises(sqlite3.IntegrityError) as exc:
            db.execute(f"UPDATE copy SET {', '.join(f'{k}=?' for k in bad)} WHERE id='good'", tuple(bad.values()))
        assert str(exc.value) == message


@pytest.mark.parametrize('case', ['merge_custom_away', 'merge_into_custom', 'merge_part_with_lines'])
def test_item_custom_merge_guard(tmp_path, case):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_item(db, SET_B, 'set')
        _add_item(db, PART_A, 'part')
        _add_item(db, PART_B, 'part')
        _add_custom(db, SET_A)
        vid = _add_version(db, SET_A)
        _add_line(db, vid, position=0, item_id=PART_A, color_id=COLOR, state='matched')
        if case == 'merge_custom_away':
            loser, survivor = SET_A, SET_B
        elif case == 'merge_into_custom':
            loser, survivor = SET_B, SET_A
        else:
            loser, survivor = PART_A, PART_B
        with pytest.raises(sqlite3.IntegrityError) as exc:
            db.execute('UPDATE item SET merged_into=? WHERE id=?', (survivor, loser))
        assert str(exc.value) == 'merge: not with a custom item, and its lines must move first'


def test_part_used_in_custom_line_cannot_change_kind(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_item(db, PART_A, 'part')
        _add_custom(db, SET_A)
        vid = _add_version(db, SET_A)
        _add_line(db, vid, position=0, item_id=PART_A, color_id=COLOR, state='matched')
        with pytest.raises(sqlite3.IntegrityError) as exc:
            db.execute("UPDATE item SET kind='set' WHERE id=?", (PART_A,))
        assert str(exc.value) == 'kind change refused: a custom parts list uses the item'


def test_custom_item_cannot_receive_a_provider_number(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_custom(db, SET_A)
        with pytest.raises(sqlite3.IntegrityError) as exc:
            db.execute("UPDATE item SET born_provider='bricklink', born_namespace='S', born_key='999-1' WHERE id=?", (SET_A,))
        assert str(exc.value) == 'a custom item gets no provider number'


# ---------- CHECKs and unique indexes ----------

@pytest.mark.parametrize('number', [' BW-1', 'BW-1 ', 'BW-1\n', 'BW-1\r', 'BW-1\x0b', 'BW-1\x0c', '\tBW-1', 'BW-1\u00a0', '', 'A' * 41])
def test_custom_item_number_checks(tmp_path, number):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        with pytest.raises(sqlite3.IntegrityError):
            _add_custom(db, SET_A, number=number)


def test_custom_item_number_unique_only_while_live_and_case_insensitive(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_item(db, SET_B, 'set')
        cid = _add_custom(db, SET_A, number='BW-1')
        for duplicate in ('BW-1', 'bw-1'):
            with pytest.raises(sqlite3.IntegrityError):
                _add_custom(db, SET_B, number=duplicate)
        db.execute('UPDATE custom_item SET archived_at=? WHERE id=?', (TS, cid))
        _add_custom(db, SET_B, number='bw-1')


def test_only_one_latest_version_per_custom_item(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_custom(db, SET_A)
        _add_version(db, SET_A, seq=1, is_latest=1)
        with pytest.raises(sqlite3.IntegrityError):
            _add_version(db, SET_A, seq=2, is_latest=1)
        _add_version(db, SET_A, seq=2, is_latest=0)


@pytest.mark.parametrize('values', [
    {'quantity': 0},
    {'item_id': PART_A, 'color_id': None, 'state': 'matched'},
    {'item_id': PART_A, 'color_id': COLOR, 'state': 'unmatched'},
    {'item_id': None, 'color_id': None, 'state': 'matched'},
])
def test_custom_item_line_checks(tmp_path, values):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_item(db, PART_A, 'part')
        _add_custom(db, SET_A)
        vid = _add_version(db, SET_A)
        with pytest.raises(sqlite3.IntegrityError):
            _add_line(db, vid, **values)


# ---------- no-op updates ----------

def test_updating_every_column_with_its_own_value_passes(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_item(db, PART_A, 'part')
        cid = _add_custom(db, SET_A, designer='Ada', link='https://example.test/m', licence='CC BY')
        vid = _add_version(db, SET_A)
        lid = _add_line(db, vid, item_id=PART_A, color_id=COLOR, state='matched')
        _add_copy(db, 'c1', SET_A, custom_version_id=vid)
        _rewrite_same(db, 'custom_item', cid)
        _rewrite_same(db, 'custom_item_version', vid)
        _rewrite_same(db, 'custom_item_line', lid)
        _rewrite_same(db, 'copy', 'c1')
        _rewrite_same(db, 'item', SET_A)


# ---------- merge and unmerge ----------

def _table_rows(db, table):
    return [dict(r) for r in db.execute(f'SELECT * FROM {table} ORDER BY 1')]


def test_merge_moves_custom_item_lines_and_unmerge_restores_every_row(tmp_path):
    tables = ('item', 'item_redirect', 'custom_item', 'custom_item_version', 'custom_item_line')
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_item(db, PART_A, 'part', name='Survivor')
        _add_item(db, PART_B, 'part', name='Loser')
        _add_custom(db, SET_A)
        v1 = _add_version(db, SET_A, seq=1, is_latest=0)
        v2 = _add_version(db, SET_A, seq=2, is_latest=1)
        line_a = _add_line(db, v1, position=0, raw_no='3001', raw_color='5', raw_name='Brick A',
                           quantity=2, is_spare=0, item_id=PART_A, color_id=COLOR, state='matched')
        line_b1 = _add_line(db, v1, position=1, raw_no='3002', raw_color='4', raw_name='Brick B',
                            quantity=3, is_spare=0, item_id=PART_B, color_id=COLOR, state='inferred')
        line_b2 = _add_line(db, v2, position=0, raw_no='3003', raw_color='11', raw_name='Brick C',
                            quantity=5, is_spare=1, item_id=PART_B, color_id=COLOR, state='matched')
        db.commit()
        before = {table: _table_rows(db, table) for table in tables}
        lines_before = _all_lines(db)

        with moves.transaction(db, 'merge'):
            merged = moves.merge_in(db, PART_B, PART_A, via='cli')

        assert merged['counts'] == {'custom_item_line': {'moved': 2}}
        lines_after = _all_lines(db)
        assert len(lines_after) == len(lines_before)
        for old, new in zip(lines_before, lines_after):
            assert new['item_id'] == PART_A
            assert {k: v for k, v in new.items() if k != 'item_id'} == {k: v for k, v in old.items() if k != 'item_id'}
        assert {r['id']: r['state'] for r in lines_after} == {line_a: 'matched', line_b1: 'inferred', line_b2: 'matched'}
        assert db.execute('SELECT merged_into FROM item WHERE id=?', (PART_B,)).fetchone()[0] == PART_A

        with moves.transaction(db, 'unmerge'):
            moves.unmerge_in(db, merged['merge_id'], via='cli')

        assert {table: _table_rows(db, table) for table in tables} == before


# ---------- receipts and undo ----------

def test_undo_switching_latest_custom_item_version(tmp_path):
    """Undo replays receipt entries in reverse order and rows inside an entry in snapshot order (by id).
    When the old latest has the lower id, putting both versions in one entry fails on the unique index
    custom_item_version_latest; recording the old latest entry before the new latest entry works because
    reversed(pairs) clears is_latest on the new row before setting it on the old row."""
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_custom(db, SET_A)
        v1 = _add_version(db, SET_A, seq=1, is_latest=1)
        v2 = _add_version(db, SET_A, seq=2, is_latest=0)
        before_all = collection.snapshot(db, 'custom_item_version', [v1, v2])
        before_v1 = collection.snapshot(db, 'custom_item_version', [v1])
        before_v2 = collection.snapshot(db, 'custom_item_version', [v2])
        db.execute('UPDATE custom_item_version SET is_latest=0 WHERE id=?', (v1,))
        db.execute('UPDATE custom_item_version SET is_latest=1 WHERE id=?', (v2,))
        after_v1 = collection.snapshot(db, 'custom_item_version', [v1])
        after_v2 = collection.snapshot(db, 'custom_item_version', [v2])
        event_id = collection.receipt(
            db,
            [
                ('custom_item_version', before_v1, after_v1),
                ('custom_item_version', before_v2, after_v2),
            ],
            'save',
        )
        db.commit()
        assert [(r['id'], r['is_latest']) for r in collection.snapshot(db, 'custom_item_version', [v1, v2])] == [(v1, 0), (v2, 1)]
        undo.undo_event(db, event_id, via='app', actor=None)
        assert collection.snapshot(db, 'custom_item_version', [v1, v2]) == before_all


def test_undo_custom_item_line_match_from_inferred_to_matched(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_item(db, PART_A, 'part')
        _add_custom(db, SET_A)
        vid = _add_version(db, SET_A)
        lid = _add_line(db, vid, position=0, item_id=PART_A, color_id=COLOR, state='inferred')
        before = collection.snapshot(db, 'custom_item_line', [lid])
        db.execute("UPDATE custom_item_line SET state='matched' WHERE id=?", (lid,))
        after = collection.snapshot(db, 'custom_item_line', [lid])
        event_id = collection.receipt(db, [('custom_item_line', before, after)], 'save')
        db.commit()
        assert after[0]['state'] == 'matched'
        undo.undo_event(db, event_id, via='app', actor=None)
        assert collection.snapshot(db, 'custom_item_line', [lid]) == before


def test_undo_custom_item_line_match_from_matched_to_unmatched(tmp_path):
    with closing(_open_db(tmp_path)) as db:
        _add_item(db, SET_A, 'set')
        _add_item(db, PART_A, 'part')
        _add_custom(db, SET_A)
        vid = _add_version(db, SET_A)
        lid = _add_line(db, vid, position=0, item_id=PART_A, color_id=COLOR, state='matched')
        before = collection.snapshot(db, 'custom_item_line', [lid])
        db.execute("UPDATE custom_item_line SET item_id=NULL, color_id=NULL, state='unmatched' WHERE id=?", (lid,))
        after = collection.snapshot(db, 'custom_item_line', [lid])
        event_id = collection.receipt(db, [('custom_item_line', before, after)], 'save')
        db.commit()
        assert (after[0]['item_id'], after[0]['color_id'], after[0]['state']) == (None, None, 'unmatched')
        undo.undo_event(db, event_id, via='app', actor=None)
        assert collection.snapshot(db, 'custom_item_line', [lid]) == before


def test_a_copy_change_recorded_before_the_upgrade_is_undone_after_it(tmp_path):
    path = file_414(tmp_path)
    with closing(sqlite3.connect(path)) as old:
        old.row_factory = sqlite3.Row
        _add_item(old, SET_A, 'set')
        old.execute("INSERT INTO copy(id,item_id,inventory_source,note,created_at,updated_at) VALUES('c1',?,'none','before',?,?)", (SET_A, TS, TS))
        before = collection.snapshot(old, 'copy', ['c1'])
        old.execute("UPDATE copy SET note='after' WHERE id='c1'")
        after = collection.snapshot(old, 'copy', ['c1'])
        assert 'custom_version_id' not in after[0]
        event_id = collection.receipt(old, [('copy', before, after)], 'save')
        old.commit()
    assert bring_up_to_date(path) == '4.15'
    with closing(connect(path, tmp_path / 'catalogue.db')) as db:
        undo.undo_event(db, event_id, via='app', actor=None)
        assert tuple(db.execute("SELECT note, custom_version_id FROM copy WHERE id='c1'").fetchone()) == ('before', None)
