"""#2052: duplicate sets and the choice to keep them (`core/duplicates.py`). Invented data."""
import json

import pytest

from brickwork.core import build_state, collection, duplicates
from brickwork.core import undo as undoing
from brickwork.store4 import merge
from tests.app4 import STAMP, coll, pair, table_digest, world  # noqa: F401  (the fixtures)


def copy_row(coll, copy_id):
    return dict(coll.db.execute('SELECT * FROM main.copy WHERE id=?', (copy_id,)).fetchone())


def events(coll):
    return coll.db.execute('SELECT count(*) FROM main.event').fetchone()[0]


def written(coll):
    """Everything a refused request must leave alone: every table's rows and the number of events."""
    return table_digest(coll.db), events(coll)


def marks(coll, ids):
    return [copy_row(coll, i)['kept_copies'] for i in ids]


def found(coll, **options):
    return [s['item_id'] for s in duplicates.find(coll.db, **options)]


def archive(coll, copy_id):
    coll.sql('UPDATE copy SET archived_at=? WHERE id=?', (STAMP, copy_id))


def bare_copy(coll, item, copy_id):
    """A copy without a part list, by SQL."""
    created = coll.tick()
    coll.sql("INSERT INTO copy(id,item_id,inventory_source,created_at,updated_at) VALUES(?,?,'none',?,?)", (copy_id, item, created, created))
    return copy_id


def two(coll, set_key='1000-1'):
    return [coll.add_copy(set_key), coll.add_copy(set_key)]


def as_old_receipt(coll, event_id):
    """Take `kept_copies` out of the rows of a receipt, as a version before the column wrote it. The log is append-only, so the triggers
    of the event table step aside for this one write."""
    db = coll.db
    guards = db.execute("SELECT name, sql FROM main.sqlite_master WHERE type='trigger' AND tbl_name='event'").fetchall()
    for guard in guards:
        db.execute(f'DROP TRIGGER main.{guard["name"]}')
    event = db.execute('SELECT old_value, new_value FROM main.event WHERE id=?', (event_id,)).fetchone()
    sides = []
    for text in (event['old_value'], event['new_value']):
        changes = json.loads(text)
        for change in changes:
            for row in change['rows']:
                del row['kept_copies']
        sides.append(json.dumps(changes))
    db.execute('UPDATE main.event SET old_value=?, new_value=? WHERE id=?', (*sides, event_id))
    for guard in guards:
        db.execute(guard['sql'])
    db.commit()


# ---------- is_kept ----------

@pytest.mark.parametrize('numbers,expected', [
    ([], False), ([2], False), ([None, None], False), ([2, None], False), ([2, 2], True), ([3, 3], False), ([2, 2, 2], False), ([3, 3, 3], True)])
def test_is_kept(numbers, expected):
    assert duplicates.is_kept([dict(kept_copies=n) for n in numbers]) is expected


# ---------- find ----------

def test_single_copies_are_no_duplicates(coll):
    assert duplicates.find(coll.db) == []
    coll.add_copy('1000-1')
    coll.add_copy('2070-1')
    assert duplicates.find(coll.db) == []


def test_a_set_with_two_copies(coll):
    first, second = two(coll)
    coll.add_copy('2070-1')
    [entry] = duplicates.find(coll.db)
    item = coll.item('sets', '1000-1')
    assert (entry['item_id'], entry['name'], entry['year'], entry['live_copies'], entry['kept']) == (item, 'Syn Castle Keep', 1990, 2, False)
    assert set(entry) == {'item_id', 'number', 'number_text', 'name', 'year', 'image', 'live_copies', 'kept', 'copies'}
    assert [(c['id'], c['label']) for c in entry['copies']] == [(first, 'Set 1'), (second, 'Set 2')]


def test_archived_copies_do_not_count(coll):
    first, second = two(coll)
    archive(coll, second)
    assert duplicates.find(coll.db) == [] and duplicates.find(coll.db, include_kept=True) == []


def test_the_comparison_data_of_each_copy(coll, world):
    first = world.copy_a
    sealed = world.copy_b
    coll.mark(first, '3023', '15', damaged=1)
    coll.sql('UPDATE copy_part SET checked=1 WHERE copy_id=?', (first,))
    built = coll.add_copy('1000-1', condition='used', build_state='built')
    bare = bare_copy(coll, world.keep, 'bare-copy')
    coll.sql("""INSERT INTO part_check(copy_id,session_id,order_mode,session_json,finished,started_at,updated_at)
                VALUES(?,'s1','inventory','{}',0,?,?)""", (built, STAMP, STAMP))
    [entry] = duplicates.find(coll.db)
    assert entry['live_copies'] == 4
    by_id = {c['id']: c for c in entry['copies']}
    assert [c['id'] for c in entry['copies']] == [first, sealed, built, bare]

    a = by_id[first]
    assert {k: a[k] for k in ('condition', 'storage_id', 'storage_name', 'place_id', 'place_name', 'purchase_price', 'purchase_currency',
                              'purchase_date', 'note', 'kept_copies', 'build_state')} == dict(
        condition='used', storage_id=world.shelf, storage_name='Shelf A', place_id=world.shop, place_name='Shop', purchase_price='12.50',
        purchase_currency='EUR', purchase_date='2024-05-01', note='Flea market', kept_copies=None, build_state=None)
    assert a['created_at'] == copy_row(coll, first)['created_at']
    check = a['parts_check']
    assert (check['completeness'], check['checked'], check['unfinished']) == ('incomplete', True, False)
    assert (check['missing_parts'], check['missing_figures'], check['damaged']) == (1, 0, 1)
    assert not check['lent']
    bar = collection._copy_bars(coll.db, [first])[first]
    assert (check['found'], check['total']) == (bar[0], bar[2]) and check['found'] < check['total']

    b = by_id[sealed]
    assert (b['condition'], b['build_state'], b['storage_id'], b['purchase_price'], b['note']) == ('new', 'sealed', None, None, None)
    assert b['parts_check']['completeness'] == 'sealed' and b['parts_check']['checked'] is False

    c = by_id[built]
    assert c['build_state'] == 'built' and c['parts_check']['unfinished'] is True and c['parts_check']['checked'] is False

    d = by_id[bare]
    assert (d['parts_check']['found'], d['parts_check']['total'], d['parts_check']['unfinished']) == (None, None, False)


def test_sets_are_sorted_by_name_without_case(coll):
    two(coll, '1000-1')
    two(coll, '1000-2')
    for number, name in enumerate(('Zebra', 'alpha')):
        item = coll.local('set', name)
        bare_copy(coll, item, f'local-{number}-1')
        bare_copy(coll, item, f'local-{number}-2')
    assert [s['name'] for s in duplicates.find(coll.db)] == ['alpha', 'Syn Castle Gate', 'Syn Castle Keep', 'Zebra']


def test_include_kept(coll):
    two(coll, '1000-1')
    two(coll, '1000-2')
    keep, gate = coll.item('sets', '1000-1'), coll.item('sets', '1000-2')
    duplicates.keep(coll.db, keep)
    assert found(coll) == [gate]
    assert found(coll, include_kept=True) == [gate, keep]


def test_the_number_of_queries_does_not_grow_with_the_duplicates(coll):
    def queries():
        seen = []
        coll.db.set_trace_callback(seen.append)
        duplicates.find(coll.db)
        coll.db.set_trace_callback(None)
        return len(seen)

    two(coll, '1000-1')
    one = queries()
    two(coll, '1000-2')
    two(coll, '2070-1')
    assert len(duplicates.find(coll.db)) == 3
    assert queries() == one


# ---------- get ----------

def test_get_gives_a_set_kept_or_not_and_with_one_copy(coll):
    two(coll)
    single = coll.add_copy('2070-1')
    item = coll.item('sets', '1000-1')
    assert duplicates.get(coll.db, item) == duplicates.find(coll.db)[0]
    duplicates.keep(coll.db, item)
    assert duplicates.get(coll.db, item)['kept'] is True
    one = duplicates.get(coll.db, coll.item('sets', '2070-1'))
    assert (one['live_copies'], one['kept'], [c['id'] for c in one['copies']]) == (1, False, [single])
    assert duplicates.get(coll.db, coll.item('sets', '1000-2')) is None
    assert duplicates.get(coll.db, 999999999) is None


# ---------- keep ----------

def test_keep_marks_every_copy_in_one_event_and_undo_restores_it(coll):
    ids = two(coll)
    item = coll.item('sets', '1000-1')
    was, count = written(coll)
    result = duplicates.keep(coll.db, item)
    newest = coll.db.execute('SELECT max(id) FROM main.event').fetchone()[0]
    assert result == dict(event_id=newest, item_id=item, live_copies=2, changed=ids)
    assert events(coll) == count + 1 and marks(coll, ids) == [2, 2]
    assert duplicates.find(coll.db) == []
    [entry] = duplicates.find(coll.db, include_kept=True)
    assert entry['kept'] is True and [c['kept_copies'] for c in entry['copies']] == [2, 2]

    kept = written(coll)
    assert duplicates.keep(coll.db, item) == dict(event_id=None, item_id=item, live_copies=2, changed=[])
    assert written(coll) == kept

    undoing.undo_event(coll.db, newest)
    assert table_digest(coll.db) == was
    assert found(coll) == [item]


def test_keep_refuses_and_writes_nothing(coll):
    coll.add_copy('1000-1')
    single = coll.item('sets', '1000-1')
    was = written(coll)
    for dry_run in (False, True):
        with pytest.raises(ValueError, match='This set has only one copy'):
            duplicates.keep(coll.db, single, dry_run=dry_run)
        with pytest.raises(ValueError, match='Set is unavailable'):
            duplicates.keep(coll.db, 999999999, dry_run=dry_run)
        for value in (True, '1', None, 0, -1, 2**63):
            with pytest.raises(ValueError, match='Choose a set'):
                duplicates.keep(coll.db, value, dry_run=dry_run)
    assert written(coll) == was


def test_a_dry_run_names_the_copies_and_writes_nothing(coll):
    ids = two(coll)
    item = coll.item('sets', '1000-1')
    was = written(coll)
    assert duplicates.keep(coll.db, item, dry_run=True) == dict(event_id=None, item_id=item, live_copies=2, changed=ids)
    assert written(coll) == was


def test_three_copies_are_kept_as_three(coll):
    ids = [*two(coll), coll.add_copy('1000-1')]
    assert duplicates.keep(coll.db, coll.item('sets', '1000-1'))['live_copies'] == 3
    assert marks(coll, ids) == [3, 3, 3]
    assert duplicates.find(coll.db) == []


# ---------- the choice ends ----------

def test_the_choice_ends_when_a_copy_is_added(coll):
    ids = two(coll)
    item = coll.item('sets', '1000-1')
    duplicates.keep(coll.db, item)
    ids.append(coll.add_copy('1000-1'))
    assert found(coll) == [item]
    assert duplicates.keep(coll.db, item)['changed'] == ids
    assert marks(coll, ids) == [3, 3, 3] and found(coll) == []


def test_the_choice_ends_when_one_of_three_is_removed(coll):
    ids = [*two(coll), coll.add_copy('1000-1')]
    item = coll.item('sets', '1000-1')
    duplicates.keep(coll.db, item)
    archive(coll, ids[2])
    assert found(coll) == [item]
    assert duplicates.keep(coll.db, item)['changed'] == ids[:2]
    assert marks(coll, ids) == [2, 2, 3] and found(coll) == []


def test_the_choice_ends_when_a_copy_is_replaced(coll):
    first, second = two(coll)
    item = coll.item('sets', '1000-1')
    duplicates.keep(coll.db, item)
    archive(coll, second)
    third = coll.add_copy('1000-1')
    assert found(coll) == [item]
    assert duplicates.keep(coll.db, item)['changed'] == [first, third]
    assert marks(coll, [first, third]) == [2, 2] and found(coll) == []


# ---------- merge ----------

def test_a_merge_ends_both_choices_and_unmerge_restores_them(coll):
    ids = two(coll)
    survivor = coll.item('sets', '1000-1')
    loser = coll.local('set', 'My set')
    moved = [bare_copy(coll, loser, 'mine-1'), bare_copy(coll, loser, 'mine-2')]
    duplicates.keep(coll.db, survivor)
    duplicates.keep(coll.db, loser)
    assert found(coll) == []
    was = table_digest(coll.db)
    merge_id = merge.merge(coll.db, loser, survivor, via='cli')['merge_id']
    coll.db.commit()
    [entry] = duplicates.find(coll.db)
    assert (entry['item_id'], entry['live_copies'], entry['kept']) == (survivor, 4, False)
    assert marks(coll, ids + moved) == [2, 2, 2, 2]
    merge.unmerge(coll.db, merge_id)
    coll.db.commit()
    assert table_digest(coll.db) == was
    assert found(coll) == []


# ---------- receipts from before the column ----------

def test_undo_of_a_receipt_written_before_the_column(coll, world):
    event = build_state.set_one(coll.db, world.copy_a, 'built')
    as_old_receipt(coll, event)
    undoing.undo_event(coll.db, event)
    row = copy_row(coll, world.copy_a)
    assert row['build_state'] is None and row['kept_copies'] is None
