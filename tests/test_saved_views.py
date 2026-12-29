"""#2016: saved views core CRUD, Undo, target tracking, counts, CSV parity and read batching (real store4)."""
from contextlib import closing
import csv
import io
from pathlib import Path
import subprocess
import sys
import uuid

import pytest

from brickwork.core import collection, errors, list_exports, saved_views
from brickwork.core.connect import connect
from tests.app4 import Coll, STAMP, coll, pair  # noqa: F401 (fixtures)


def _csv_rows(text):
    return list(csv.reader(io.StringIO(text)))


def _assert_counts(db, vid, expected):
    listed = {v['id']: v for v in saved_views.listing(db)}
    assert vid in listed
    assert listed[vid]['count'] == expected
    matched = saved_views.sets(db, vid)
    assert matched['count'] == expected
    assert len(matched['rows']) == expected
    export_rows = list_exports.view(db, vid)
    assert len(export_rows) == expected
    parsed = _csv_rows(list_exports.to_csv('view', export_rows, secrets=()))
    assert parsed[0] == list(list_exports.VIEW)
    data_rows = parsed[1:]
    assert len(data_rows) == expected
    return matched, export_rows, data_rows


def _add_custom_copy(coll, name, *, year=2024, condition='used', completeness='complete', storage=None, place=None):
    item_id = coll.local('set', name, year=year)
    cols = {r[1] for r in coll.db.execute('PRAGMA main.table_xinfo("copy")') if r[6] == 0}
    values = dict(
        id=uuid.uuid4().hex,
        item_id=item_id,
        inventory_source='none',
        inventory_version=None,
        inventory_digest='none',
        condition=condition,
        completeness=completeness,
        storage_id=storage,
        place_id=place,
        created_at=coll.tick(),
        updated_at=STAMP,
        archived_at=None,
    )
    values = {k: v for k, v in values.items() if k in cols}
    placeholders = ','.join('?' for _ in values)
    coll.sql(f'INSERT INTO main.copy({",".join(values)}) VALUES({placeholders})', tuple(values.values()))
    return item_id, values['id']


def _row_state(db, vid):
    cols = ','.join(saved_views.COLUMNS)
    row = db.execute(f'SELECT {cols} FROM main.saved_view WHERE id=?', (vid,)).fetchone()
    return dict(row) if row is not None else None


def test_create_and_undo(coll):
    tag = coll.flag('vintage', 'tag')
    copy_id = coll.add_copy('1000-1', condition='used', completeness='complete')
    coll.tag('copy', copy_id, tag)

    created = saved_views.create(
        coll.db,
        '  Castle finds  ',
        query='  Castle ',
        filters={'tag': 'vintage', 'condition': 'used'},
        sort='year',
        direction='desc',
    )
    vid = created['id']
    assert created['event_id'] is not None

    view = saved_views.get(coll.db, vid)
    assert view['name'] == 'Castle finds'
    assert view['query'] == 'Castle'
    assert view['stored_filters'] == {'condition': 'used', 'tag': tag}
    assert view['filters'] == {'condition': 'used', 'tag': 'vintage'}
    assert view['sort'] == 'year'
    assert view['direction'] == 'desc'
    assert view['has_gone'] is False
    assert [v['id'] for v in saved_views.listing(coll.db)] == [vid]

    saved_views.undo(coll.db, created['event_id'])
    assert saved_views.listing(coll.db) == []
    with pytest.raises(errors.NotFound):
        saved_views.get(coll.db, vid)
    archived = saved_views.get(coll.db, vid, include_archived=True)
    assert archived['archived_at'] is not None


def test_rename_and_undo(coll):
    vid = saved_views.create(coll.db, 'Äpfel')['id']
    before = _row_state(coll.db, vid)

    noop = saved_views.rename(coll.db, vid, '  Äpfel  ')
    assert noop['event_id'] is None

    renamed = saved_views.rename(coll.db, vid, 'Birnen')
    assert renamed['event_id'] is not None
    assert saved_views.get(coll.db, vid)['name'] == 'Birnen'

    # Case-only rename on the same view is allowed.
    case_only = saved_views.rename(coll.db, vid, 'birnen')
    assert case_only['event_id'] is not None
    assert saved_views.get(coll.db, vid)['name'] == 'birnen'
    saved_views.undo(coll.db, case_only['event_id'])
    assert saved_views.get(coll.db, vid)['name'] == 'Birnen'

    saved_views.undo(coll.db, renamed['event_id'])
    assert _row_state(coll.db, vid) == before


def test_change_and_undo(coll):
    shelf = coll.storage('Shelf A')
    vid = saved_views.create(coll.db, 'Sets', query='Castle', filters={'storage': shelf, 'condition': 'used'}, sort='number', direction='asc')['id']
    before = _row_state(coll.db, vid)

    noop = saved_views.change(coll.db, vid, query='Castle', filters={'condition': 'used', 'storage': shelf}, sort='number', direction='asc')
    assert noop['event_id'] is None

    changed = saved_views.change(coll.db, vid, query='2070-1', filters={'condition': 'new'}, sort='year', direction='desc')
    assert changed['event_id'] is not None
    view = saved_views.get(coll.db, vid)
    assert (view['query'], view['stored_filters'], view['sort'], view['direction']) == ('2070-1', {'condition': 'new'}, 'year', 'desc')

    saved_views.undo(coll.db, changed['event_id'])
    assert _row_state(coll.db, vid) == before


def test_delete_and_undo(coll):
    vid = saved_views.create(coll.db, 'Keep me')['id']
    before = _row_state(coll.db, vid)

    deleted = saved_views.delete(coll.db, vid)
    assert deleted['event_id'] is not None
    assert saved_views.listing(coll.db) == []
    assert saved_views.get(coll.db, vid, include_archived=True)['archived_at'] is not None

    saved_views.undo(coll.db, deleted['event_id'])
    assert _row_state(coll.db, vid) == before
    assert [v['id'] for v in saved_views.listing(coll.db)] == [vid]


def test_restore_and_undo(coll):
    vid = saved_views.create(coll.db, 'Return me')['id']
    saved_views.delete(coll.db, vid)
    before = _row_state(coll.db, vid)
    assert before['archived_at'] is not None

    restored = saved_views.restore(coll.db, vid)
    assert restored['event_id'] is not None
    assert saved_views.get(coll.db, vid)['archived_at'] is None
    assert [v['id'] for v in saved_views.listing(coll.db)] == [vid]

    saved_views.undo(coll.db, restored['event_id'])
    assert _row_state(coll.db, vid) == before
    assert saved_views.listing(coll.db) == []


@pytest.mark.parametrize('sequence', ['create_rename', 'rename_change', 'change_delete', 'delete_restore', 'restore_rename'])
def test_undo_refused_after_later_change(coll, sequence):
    if sequence == 'create_rename':
        first = saved_views.create(coll.db, 'One')
        vid = first['id']
        saved_views.rename(coll.db, vid, 'Two')
    elif sequence == 'rename_change':
        vid = saved_views.create(coll.db, 'One')['id']
        first = saved_views.rename(coll.db, vid, 'Two')
        saved_views.change(coll.db, vid, query='Castle')
    elif sequence == 'change_delete':
        vid = saved_views.create(coll.db, 'One')['id']
        first = saved_views.change(coll.db, vid, query='Castle')
        saved_views.delete(coll.db, vid)
    elif sequence == 'delete_restore':
        vid = saved_views.create(coll.db, 'One')['id']
        first = saved_views.delete(coll.db, vid)
        saved_views.restore(coll.db, vid)
    else:
        vid = saved_views.create(coll.db, 'One')['id']
        saved_views.delete(coll.db, vid)
        first = saved_views.restore(coll.db, vid)
        saved_views.rename(coll.db, vid, 'Two')

    after_later = _row_state(coll.db, vid)
    with pytest.raises(ValueError) as exc:
        saved_views.undo(coll.db, first['event_id'])
    assert str(exc.value) == 'View changed · undo the later change first'
    assert _row_state(coll.db, vid) == after_later


def test_name_in_use_casefold_across_create_rename_restore_and_undo(coll):
    vid_a = saved_views.create(coll.db, 'Äpfel')['id']
    vid_b = saved_views.create(coll.db, 'Birnen')['id']

    # Create
    with pytest.raises(errors.Conflict) as exc:
        saved_views.create(coll.db, 'äpfel')
    assert str(exc.value) == 'You already have a view with this name.'

    # Rename
    with pytest.raises(errors.Conflict) as exc:
        saved_views.rename(coll.db, vid_b, 'äpfel')
    assert str(exc.value) == 'You already have a view with this name.'
    assert saved_views.get(coll.db, vid_b)['name'] == 'Birnen'

    # Deleting frees the name for a new live view, then blocks restore and Undo of delete.
    del_ev = saved_views.delete(coll.db, vid_a)['event_id']
    vid_lower = saved_views.create(coll.db, 'äpfel')['id']

    with pytest.raises(errors.Conflict) as exc:
        saved_views.restore(coll.db, vid_a)
    assert str(exc.value) == 'You already have a view with this name.'
    assert saved_views.get(coll.db, vid_a, include_archived=True)['archived_at'] is not None

    with pytest.raises(errors.UndoBlocked) as exc:
        saved_views.undo(coll.db, del_ev)
    assert str(exc.value) == 'You already have a view with this name.'
    assert saved_views.get(coll.db, vid_a, include_archived=True)['archived_at'] is not None
    assert saved_views.get(coll.db, vid_lower)['name'] == 'äpfel'

    # Undo of rename is blocked when another live view took the casefolded old name.
    ren_ev = saved_views.rename(coll.db, vid_b, 'Kirschen')['event_id']
    saved_views.create(coll.db, 'bIrNeN')
    with pytest.raises(errors.UndoBlocked) as exc:
        saved_views.undo(coll.db, ren_ev)
    assert str(exc.value) == 'You already have a view with this name.'
    assert saved_views.get(coll.db, vid_b)['name'] == 'Kirschen'

    # Check Undo of rename with Ä / ä as well.
    saved_views.delete(coll.db, vid_lower)
    vid_upper = saved_views.create(coll.db, 'Ä')['id']
    ren_umlaut = saved_views.rename(coll.db, vid_upper, 'Ü')['event_id']
    saved_views.create(coll.db, 'ä')
    with pytest.raises(errors.UndoBlocked) as exc:
        saved_views.undo(coll.db, ren_umlaut)
    assert str(exc.value) == 'You already have a view with this name.'
    assert saved_views.get(coll.db, vid_upper)['name'] == 'Ü'


def test_refusal_texts(coll):
    for bad in (None, '', '   ', 123):
        with pytest.raises(errors.ValidationFailed) as exc:
            saved_views.create(coll.db, bad)
        assert str(exc.value) == 'Enter a name.'

    with pytest.raises(errors.ValidationFailed) as exc:
        saved_views.create(coll.db, 'a' * 61)
    assert str(exc.value) == 'Use at most 60 characters.'

    vid = saved_views.create(coll.db, 'a' * 60)['id']
    for bad in (None, '', '   ', 123):
        with pytest.raises(errors.ValidationFailed) as exc:
            saved_views.rename(coll.db, vid, bad)
        assert str(exc.value) == 'Enter a name.'
    with pytest.raises(errors.ValidationFailed) as exc:
        saved_views.rename(coll.db, vid, 'b' * 61)
    assert str(exc.value) == 'Use at most 60 characters.'

    with pytest.raises(errors.NotFound) as exc:
        saved_views.get(coll.db, 'missing-id')
    assert str(exc.value) == 'View not found'
    with pytest.raises(errors.NotFound) as exc:
        saved_views.rename(coll.db, 'missing-id', 'X')
    assert str(exc.value) == 'View not found'
    with pytest.raises(errors.NotFound) as exc:
        saved_views.change(coll.db, 'missing-id', query='X')
    assert str(exc.value) == 'View not found'
    with pytest.raises(errors.NotFound) as exc:
        saved_views.delete(coll.db, 'missing-id')
    assert str(exc.value) == 'View not found'
    with pytest.raises(errors.NotFound) as exc:
        saved_views.restore(coll.db, 'missing-id')
    assert str(exc.value) == 'View not found'

    with pytest.raises(errors.Conflict) as exc:
        saved_views.restore(coll.db, vid)
    assert str(exc.value) == 'View is already active'

    saved_views.delete(coll.db, vid)
    with pytest.raises(errors.Archived) as exc:
        saved_views.rename(coll.db, vid, 'New')
    assert str(exc.value) == 'View is deleted'
    with pytest.raises(errors.Archived) as exc:
        saved_views.change(coll.db, vid, query='Castle')
    assert str(exc.value) == 'View is deleted'
    with pytest.raises(errors.Archived) as exc:
        saved_views.delete(coll.db, vid)
    assert str(exc.value) == 'View is already deleted'

    with pytest.raises(errors.UnknownFilter) as exc:
        saved_views.create(coll.db, 'Bad filter key', filters={'nope': 'x'})
    assert str(exc.value) == 'Unknown filter'
    with pytest.raises(errors.UnknownFilter) as exc:
        saved_views.create(coll.db, 'Bad filters type', filters=['x'])
    assert str(exc.value) == 'Filters must be an object'
    with pytest.raises(errors.UnknownFilter) as exc:
        saved_views.create(coll.db, 'Bad filter value', filters={'duplicates': 'maybe'})
    assert str(exc.value) == 'Unknown filter value'
    with pytest.raises(errors.UnknownFilter) as exc:
        saved_views.create(coll.db, 'Bad sort', sort='colour')
    assert str(exc.value) == 'Unknown sort'
    with pytest.raises(errors.UnknownFilter) as exc:
        saved_views.create(coll.db, 'Bad dir', direction='sideways')
    assert str(exc.value) == 'Unknown direction'
    with pytest.raises(errors.UnknownFilter) as exc:
        saved_views.create(coll.db, 'Bad query type', query=123)
    assert str(exc.value) == 'Search text must be text'
    with pytest.raises(errors.UnknownFilter) as exc:
        saved_views.create(coll.db, 'Long query', query='x' * 201)
    assert str(exc.value) == 'Search text is too long'

    for key, expected in (
        ('storage', 'Unknown storage'),
        ('place', 'Unknown place'),
        ('lot', 'Unknown lot'),
        ('flag', 'Unknown flag'),
        ('flags', 'Unknown flag'),
        ('tag', 'Unknown tag'),
    ):
        with pytest.raises(errors.ValidationFailed) as exc:
            saved_views.create(coll.db, f'Missing {key}', filters={key: 'does-not-exist'})
        assert str(exc.value) == expected


def test_sets_page_filters_save_and_read_back(coll):
    for key, value in (
        ('has', 'Box present'),
        ('has', 'Instructions present'),
        ('type', 'S'),
        ('type', 'M'),
        ('type', 'P'),
        ('type', 'I'),
        ('type', 'O'),
        ('type', 'G'),
        ('type', 'B'),
        ('type', 'C'),
        ('colour', 'Red'),
        ('stock', 'loose'),
        ('category', 'Castle'),
    ):
        vid = saved_views.create(coll.db, f'{key} {value}', filters={key: value})['id']
        view = saved_views.get(coll.db, vid)
        assert view['stored_filters'] == {key: value}
        assert view['filters'] == {key: value}
        assert view['has_gone'] is False


def test_sets_page_filter_refusal_values(coll):
    # Follows test_refusal_texts: values not offered by the Sets page are refused with UnknownFilter.
    for key, bad in (
        ('has', 'Stickers'),
        ('has', 'box present'),
        ('type', 'set'),
        ('type', 'X'),
        ('stock', 'all'),
        ('stock', 'sets'),
        ('stock', 'boxed'),
    ):
        with pytest.raises(errors.UnknownFilter) as exc:
            saved_views.create(coll.db, f'Bad {key} {bad}', filters={key: bad})
        assert str(exc.value) == 'Unknown filter value'


def test_tag_renamed_and_deleted(coll):
    tag = coll.flag('Vintage', 'tag')
    copy_id = coll.add_copy('1000-1', condition='used', completeness='complete')
    coll.tag('copy', copy_id, tag)
    coll.add_copy('2070-1', condition='used', completeness='complete')

    vid = saved_views.create(coll.db, 'Tagged', filters={'tag': 'Vintage'})['id']
    assert saved_views.get(coll.db, vid)['stored_filters'] == {'tag': tag}
    _assert_counts(coll.db, vid, 1)

    coll.sql('UPDATE main.flag SET name=? WHERE id=?', ('Classic', tag))
    view = saved_views.get(coll.db, vid)
    assert view['filters'] == {'tag': 'Classic'}
    assert view['stored_filters'] == {'tag': tag}
    assert view['gone'] == {'tag': False}
    assert view['has_gone'] is False
    matched, _, _ = _assert_counts(coll.db, vid, 1)
    assert matched['rows'][0]['matching_ids'] == [copy_id]

    coll.sql('UPDATE main.flag SET archived_at=? WHERE id=?', (STAMP, tag))
    view = saved_views.get(coll.db, vid)
    assert view['gone'] == {'tag': True}
    assert view['has_gone'] is True
    _assert_counts(coll.db, vid, 0)


def test_storage_renamed_and_deleted(coll):
    shelf = coll.storage('Shelf A')
    copy_id = coll.add_copy('1000-1', condition='used', completeness='complete', storage=shelf)
    coll.add_copy('2070-1', condition='used', completeness='complete')

    vid = saved_views.create(coll.db, 'On shelf', filters={'storage': shelf})['id']
    _assert_counts(coll.db, vid, 1)

    coll.sql('UPDATE main.storage SET name=? WHERE id=?', ('Top Shelf', shelf))
    view = saved_views.get(coll.db, vid)
    assert view['stored_filters'] == {'storage': shelf}
    assert view['gone'] == {'storage': False}
    assert view['gone_names'] == {}
    assert view['has_gone'] is False
    matched, _, data_rows = _assert_counts(coll.db, vid, 1)
    assert matched['rows'][0]['matching_ids'] == [copy_id]
    assert data_rows[0][list_exports.VIEW.index('Storage')] == 'Top Shelf'

    coll.sql('UPDATE main.storage SET archived_at=? WHERE id=?', (STAMP, shelf))
    view = saved_views.get(coll.db, vid)
    assert view['gone'] == {'storage': True}
    assert view['gone_names'] == {'storage': 'Top Shelf'}
    assert view['has_gone'] is True
    _assert_counts(coll.db, vid, 0)


def test_place_renamed_and_deleted(coll):
    shop = coll.place('Shop', kind='Shop')
    copy_id = coll.add_copy('1000-1', condition='used', completeness='complete', place=shop)
    coll.add_copy('2070-1', condition='used', completeness='complete')

    vid = saved_views.create(coll.db, 'From shop', filters={'place': shop})['id']
    _assert_counts(coll.db, vid, 1)

    coll.sql('UPDATE main.place SET name=? WHERE id=?', ('Corner Shop', shop))
    view = saved_views.get(coll.db, vid)
    assert view['stored_filters'] == {'place': shop}
    assert view['gone'] == {'place': False}
    assert view['has_gone'] is False
    matched, _, _ = _assert_counts(coll.db, vid, 1)
    assert matched['rows'][0]['matching_ids'] == [copy_id]

    coll.sql('UPDATE main.place SET archived_at=? WHERE id=?', (STAMP, shop))
    view = saved_views.get(coll.db, vid)
    assert view['gone'] == {'place': True}
    assert view['has_gone'] is True
    _assert_counts(coll.db, vid, 0)


def test_theme_no_set_has(coll):
    copy_id = coll.add_copy('1000-1', condition='used', completeness='complete')
    missing_theme = saved_views.create(coll.db, 'Missing theme', filters={'theme': 'NoSuchTheme'})['id']
    view = saved_views.get(coll.db, missing_theme)
    assert view['gone'] == {'theme': True}
    assert view['has_gone'] is True
    _assert_counts(coll.db, missing_theme, 0)

    castle_view = saved_views.create(coll.db, 'Castle', filters={'theme': 'Castle'})['id']
    view = saved_views.get(coll.db, castle_view)
    assert view['gone'] == {'theme': False}
    assert view['has_gone'] is False
    _assert_counts(coll.db, castle_view, 1)

    coll.sql('UPDATE main.copy SET archived_at=? WHERE id=?', (STAMP, copy_id))
    view = saved_views.get(coll.db, castle_view)
    assert view['gone'] == {'theme': True}
    assert view['has_gone'] is True
    _assert_counts(coll.db, castle_view, 0)


def test_counts_match_sets_and_csv(coll):
    shelf = coll.storage('Shelf A')
    # Live + archived copy of 1000-1.
    coll.add_copy('1000-1', condition='used', completeness='complete', storage=shelf)
    archived_keep = coll.add_copy('1000-1', condition='new', completeness='sealed')
    coll.sql('UPDATE main.copy SET archived_at=? WHERE id=?', (STAMP, archived_keep))
    # Only archived copy of 1000-2.
    archived_gate = coll.add_copy('1000-2', condition='used', completeness='complete', storage=shelf)
    coll.sql('UPDATE main.copy SET archived_at=? WHERE id=?', (STAMP, archived_gate))
    # Custom set with a live copy.
    _add_custom_copy(coll, 'My Custom Castle', year=2024, condition='used', completeness='complete')
    # Set 2070-1 with two copies where no single copy meets both filters.
    copy_new_shelf = coll.add_copy('2070-1', condition='new', completeness='sealed', storage=shelf)
    copy_used_none = coll.add_copy('2070-1', condition='used', completeness='complete', storage=None)

    zero_query = saved_views.create(coll.db, 'Zero', query='zzz-no-match')['id']
    _assert_counts(coll.db, zero_query, 0)

    zero_gone = saved_views.create(coll.db, 'Gone theme', filters={'theme': 'NoSuchTheme'})['id']
    _assert_counts(coll.db, zero_gone, 0)

    # Archived copy must not match condition='new' for 1000-1 (only 2070-1 is live and new).
    new_only = saved_views.create(coll.db, 'New only', filters={'condition': 'new'})['id']
    matched_new, _, _ = _assert_counts(coll.db, new_only, 1)
    assert matched_new['rows'][0]['matching_ids'] == [copy_new_shelf]

    # Unfiltered view counts 1000-1 (1 live copy, not 2), custom set, and 2070-1 (2 live copies), excluding 1000-2.
    all_sets = saved_views.create(coll.db, 'All')['id']
    matched_all, export_all, _ = _assert_counts(coll.db, all_sets, 3)
    by_name = {r['name']: r for r in export_all}
    assert by_name['Syn Castle Keep']['copies'] == 1
    assert by_name['My Custom Castle']['copies'] == 1
    assert 'Syn Castle Gate' not in by_name
    assert len(matched_all['rows']) == 3

    # Custom set query matches only the custom set.
    custom = saved_views.create(coll.db, 'Custom', query='My Custom Castle')['id']
    _, _, custom_csv = _assert_counts(coll.db, custom, 1)
    assert custom_csv[0][list_exports.VIEW.index('Name')] == 'My Custom Castle'
    assert custom_csv[0][list_exports.VIEW.index('Copies')] == '1'

    # No single copy of 2070-1 is both used and on Shelf A, or both new and without storage.
    split_zero_a = saved_views.create(coll.db, 'Split A', query='2070-1', filters={'condition': 'used', 'storage': shelf})['id']
    _assert_counts(coll.db, split_zero_a, 0)
    split_zero_b = saved_views.create(coll.db, 'Split B', query='2070-1', filters={'condition': 'new', 'storage': 'null'})['id']
    _assert_counts(coll.db, split_zero_b, 0)

    # Single-copy intersections match only that copy.
    split_used_null = saved_views.create(coll.db, 'Used unstored', query='2070-1', filters={'condition': 'used', 'storage': 'null'})['id']
    matched_un, export_un, _ = _assert_counts(coll.db, split_used_null, 1)
    assert matched_un['rows'][0]['matching_ids'] == [copy_used_none]
    assert export_un[0]['copies'] == 1

    # Renamed, then deleted, storage, place and tag keep count, sets and CSV together.
    shop = coll.place('Shop', kind='Shop')
    tag = coll.flag('counted', 'tag')
    coll.sql('UPDATE main.copy SET place_id=? WHERE id=?', (shop, copy_new_shelf))
    coll.tag('copy', copy_new_shelf, tag)
    for table, key, ident in (('storage', 'storage', shelf), ('place', 'place', shop), ('flag', 'tag', tag)):
        vid = saved_views.create(coll.db, f'Target {key}', query='2070-1', filters={key: ident})['id']
        _assert_counts(coll.db, vid, 1)
        coll.sql(f'UPDATE main.{table} SET name=? WHERE id=?', (f'Renamed {key}', ident))
        _assert_counts(coll.db, vid, 1)
        coll.sql(f'UPDATE main.{table} SET archived_at=? WHERE id=?', (STAMP, ident))
        _assert_counts(coll.db, vid, 0)


def test_saved_filters_change_the_sets(coll):
    coll.add_copy('1000-1', condition='used', completeness='complete')
    coll.add_copy('2070-1', condition='new', completeness='sealed')
    everything = saved_views.create(coll.db, 'All')['id']
    assert saved_views.sets(coll.db, everything)['count'] == 2

    for key, value in (('colour', 'No such colour'), ('category', 'No such category')):
        vid = saved_views.create(coll.db, key, filters={key: value})['id']
        assert saved_views.sets(coll.db, vid)['count'] == 0

    # Loose stock keeps the rows with a quantity.
    loose = saved_views.create(coll.db, 'Loose', filters={'stock': 'loose'})['id']
    rows = collection.listing(coll.db, 'S')
    rows[0]['quantity'] = 0
    assert saved_views.sets(coll.db, everything, rows=rows)['count'] == 2
    assert saved_views.sets(coll.db, loose, rows=rows)['count'] == 1
    assert len(saved_views.listing(coll.db)) == 4


def test_view_sets_follow_the_view_order(coll):
    for name, year in (('Order B', 2001), ('Order C', 2003), ('Order A', 2002)):
        _add_custom_copy(coll, name, year=year)
    for sort, direction, expected in (
        ('name', 'asc', ['Order A', 'Order B', 'Order C']),
        ('name', 'desc', ['Order C', 'Order B', 'Order A']),
        ('year', 'asc', ['Order B', 'Order A', 'Order C']),
    ):
        vid = saved_views.create(coll.db, f'{sort} {direction}', query='Order', sort=sort, direction=direction)['id']
        assert [r['name'] for r in saved_views.sets(coll.db, vid)['rows']] == expected
        assert [r['name'] for r in list_exports.view(coll.db, vid)] == expected


def test_change_keeps_a_gone_filter_and_checks_a_new_one(coll):
    shelf = coll.storage('Shelf A')
    tag = coll.flag('Vintage', 'tag')
    vid = saved_views.create(coll.db, 'Gone', filters={'storage': shelf, 'tag': tag})['id']
    coll.sql('UPDATE main.storage SET archived_at=? WHERE id=?', (STAMP, shelf))
    coll.sql('UPDATE main.flag SET archived_at=? WHERE id=?', (STAMP, tag))

    for sent, direction in ((tag, 'desc'), ('Vintage', 'asc')):
        saved_views.change(coll.db, vid, filters={'storage': shelf, 'tag': sent}, direction=direction)
        view = saved_views.get(coll.db, vid)
        assert view['stored_filters'] == {'storage': shelf, 'tag': tag}
        assert view['direction'] == direction
    with pytest.raises(errors.ValidationFailed) as exc:
        saved_views.change(coll.db, vid, filters={'storage': 'does-not-exist', 'tag': tag})
    assert str(exc.value) == 'Unknown storage'


def test_nul_in_a_name_is_refused_with_its_own_message(coll):
    with pytest.raises(errors.ValidationFailed) as exc:
        saved_views.create(coll.db, 'a\x00b')
    assert str(exc.value) == 'A name cannot contain a NUL character.'
    vid = saved_views.create(coll.db, 'Fine')['id']
    with pytest.raises(errors.ValidationFailed) as exc:
        saved_views.rename(coll.db, vid, 'a\x00b')
    assert str(exc.value) == 'A name cannot contain a NUL character.'


@pytest.mark.parametrize('first', ['undo', 'saved_views', 'export_page'])
def test_a_fresh_process_has_the_view_undoers(first):
    code = (f'from brickwork.core import {first}; from brickwork.core import undo; '
            "assert ('saved_view', 'create') in undo.REGISTRY")
    done = subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_five_views_read_collection_once(coll, monkeypatch):
    coll.add_copy('1000-1', condition='used', completeness='complete')
    coll.add_copy('2070-1', condition='new', completeness='sealed')

    calls = 0
    real_listing = collection.listing

    def counting_listing(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_listing(*args, **kwargs)

    monkeypatch.setattr(collection, 'listing', counting_listing)

    assert saved_views.listing(coll.db) == []
    assert calls == 0

    for idx, (query, filters, sort, direction) in enumerate([
        ('', {}, 'number', 'asc'),
        ('Castle', {}, 'name', 'desc'),
        ('', {'condition': 'used'}, 'year', 'asc'),
        ('', {'theme': 'Castle'}, 'quantity', 'desc'),
        ('2070-1', {'condition': 'new'}, 'number', 'asc'),
    ], 1):
        saved_views.create(coll.db, f'View {idx}', query=query, filters=filters, sort=sort, direction=direction)

    views = saved_views.listing(coll.db)
    assert len(views) == 5
    assert calls == 1
    assert [v['name'] for v in views] == [f'View {i}' for i in range(1, 6)]


def test_view_survives_reopen(pair):
    with closing(connect(pair)) as db1:
        c1 = Coll(db1)
        shelf = c1.storage('Shelf A')
        tag = c1.flag('favorites', 'tag')
        copy_id = c1.add_copy('1000-1', condition='used', completeness='complete', storage=shelf)
        c1.tag('copy', copy_id, tag)
        vid = saved_views.create(
            db1,
            'Shelf favorites',
            query='Castle',
            filters={'storage': shelf, 'tag': 'favorites', 'condition': 'used'},
            sort='year',
            direction='desc',
        )['id']

    with closing(connect(pair)) as db2:
        listed = saved_views.listing(db2)
        assert len(listed) == 1
        view = saved_views.get(db2, vid)
        assert view['name'] == 'Shelf favorites'
        assert view['query'] == 'Castle'
        assert view['stored_filters'] == {'condition': 'used', 'storage': shelf, 'tag': tag}
        assert view['filters'] == {'condition': 'used', 'storage': shelf, 'tag': 'favorites'}
        assert view['sort'] == 'year'
        assert view['direction'] == 'desc'
        assert view['has_gone'] is False
        assert listed[0]['count'] == 1
        matched = saved_views.sets(db2, vid)
        assert matched['count'] == 1
        assert len(matched['rows']) == 1


def test_view_sorted_by_price_follows_the_price(coll):
    """2070-1 is priced below 1000-1, against the number order, so a fall back to the numbers fails."""
    coll.add_copy('1000-1')
    coll.add_copy('2070-1')
    coll.price(coll.item('sets', '1000-1'), '30', condition='used', observed='2026-10-08')
    coll.price(coll.item('sets', '2070-1'), '12', condition='used', observed='2026-10-08')
    for direction, expected in (('asc', ['2070-1', '1000-1']), ('desc', ['1000-1', '2070-1'])):
        vid = saved_views.create(coll.db, f'Price {direction}', sort='used_price', direction=direction)['id']
        assert [r['item_no'] for r in saved_views.sets(coll.db, vid)['rows']] == expected
        assert [r['item_no'] for r in list_exports.view(coll.db, vid)] == expected


def test_two_flag_filters_with_same_name_require_both_ids(coll):
    status_id = coll.flag('Rare', 'status')
    tag_id = coll.flag('Rare', 'tag')

    # Copy with only status Rare: must not match.
    only_status = coll.add_copy('1000-1', condition='used', completeness='complete')
    coll.tag('copy', only_status, status_id)

    # Copy with only tag Rare: must not match.
    only_tag = coll.add_copy('1000-2', condition='used', completeness='complete')
    coll.tag('copy', only_tag, tag_id)

    # Set with two copies where neither single copy has both ids: must not match.
    split_status = coll.add_copy('2070-1', condition='used', completeness='complete')
    split_tag = coll.add_copy('2070-1', condition='new', completeness='sealed')
    coll.tag('copy', split_status, status_id)
    coll.tag('copy', split_tag, tag_id)

    # Custom set with one copy carrying both ids: must match.
    _, both_copy = _add_custom_copy(coll, 'Both Rare')
    coll.tag('copy', both_copy, status_id)
    coll.tag('copy', both_copy, tag_id)

    vid = saved_views.create(coll.db, 'Both rare', filters={'flag': status_id, 'tag': tag_id})['id']
    matched, _, _ = _assert_counts(coll.db, vid, 1)
    assert matched['rows'][0]['name'] == 'Both Rare'
    assert matched['rows'][0]['matching_ids'] == [both_copy]


def test_change_re_resolves_tag_name_to_new_live_tag(coll):
    old_tag = coll.flag('Vintage', 'tag')
    vid = saved_views.create(coll.db, 'Tagged', filters={'tag': 'Vintage'})['id']
    assert saved_views.get(coll.db, vid)['stored_filters'] == {'tag': old_tag}

    coll.sql('UPDATE main.flag SET archived_at=? WHERE id=?', (STAMP, old_tag))
    # Insert a new live tag row directly because Coll.flag reuses existing (name, kind) rows.
    old_row = dict(coll.db.execute('SELECT * FROM main.flag WHERE id=?', (old_tag,)).fetchone())
    live_tag = uuid.uuid4().hex
    old_row['id'] = live_tag
    old_row['archived_at'] = None
    cols = ','.join(old_row)
    marks = ','.join('?' for _ in old_row)
    coll.sql(f'INSERT INTO main.flag({cols}) VALUES({marks})', tuple(old_row.values()))
    assert live_tag != old_tag

    saved_views.change(coll.db, vid, filters={'tag': 'Vintage'})
    assert saved_views.get(coll.db, vid)['stored_filters'] == {'tag': live_tag}

    # Same resolution when the sent name has trailing spaces.
    coll.sql('UPDATE main.saved_view SET filters=? WHERE id=?', (saved_views._dump_filters({'tag': old_tag}), vid))
    saved_views.change(coll.db, vid, filters={'tag': 'Vintage   '})
    assert saved_views.get(coll.db, vid)['stored_filters'] == {'tag': live_tag}


def test_listing_with_rows_reuses_rows_and_matches_sets(coll, monkeypatch):
    coll.add_copy('1000-1', condition='used', completeness='complete')
    _, custom_copy = _add_custom_copy(coll, 'Custom Keep', year=2024)
    status_id = coll.flag('Rare', 'status')
    tag_id = coll.flag('Rare', 'tag')
    coll.tag('copy', custom_copy, status_id)
    coll.tag('copy', custom_copy, tag_id)
    shelf = coll.storage('Gone shelf')

    v_all = saved_views.create(coll.db, 'All')['id']
    v_gone = saved_views.create(coll.db, 'Gone', filters={'storage': shelf})['id']
    coll.sql('UPDATE main.storage SET archived_at=? WHERE id=?', (STAMP, shelf))
    v_two = saved_views.create(coll.db, 'Both rare', filters={'flag': status_id, 'tag': tag_id})['id']
    v_custom = saved_views.create(coll.db, 'Custom', query='Custom Keep')['id']

    rows = collection.listing(coll.db, 'S')
    expected = {vid: saved_views.sets(coll.db, vid, rows=rows)['count'] for vid in (v_all, v_gone, v_two, v_custom)}
    assert expected == {v_all: 2, v_gone: 0, v_two: 1, v_custom: 1}

    calls = 0

    def fail_listing(*args, **kwargs):
        nonlocal calls
        calls += 1
        raise AssertionError('collection.listing should not be called when rows are given')

    monkeypatch.setattr(collection, 'listing', fail_listing)
    listed = saved_views.listing(coll.db, rows=rows)
    assert calls == 0
    assert {v['id']: v['count'] for v in listed} == expected
