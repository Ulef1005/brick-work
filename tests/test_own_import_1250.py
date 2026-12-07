"""#1250: an own-file import refuses a row with a list or object where an id or reference part goes, refuses JSON nested too deep for
the parser, and a rerun of an applied import queues the pictures its first run may not have reached. Invented data."""
import json
import os
import secrets
import time
from contextlib import closing

import pytest

from brickwork.core import errors, own_export, own_import, pictures
from brickwork.core.connect import connect
from tests.app4 import app4, coll, make_pair, pair, read, world  # noqa: F401
from tests.test_own_import import _edit_jsonl, _fresh_db, _receipt, _repack


REASONS = {'storage_id': 'Parent storage not found', 'item_key': "Item ['1000-1'] not found in this catalogue", 'id': 'Missing row id'}


@pytest.mark.parametrize('where', ['storage_id', 'item_key', 'colour_key', 'id'])
def test_a_list_where_an_id_goes_is_an_unresolved_row_not_a_crash(coll, world, tmp_path, where):
    content = own_export.build(coll.db)['content']

    def mutate(name, data):
        if name != 'data/copy.jsonl':
            return data

        def edit(rows):
            row = next(r for r in rows if r['id'] == world.copy_a)
            if where == 'storage_id':
                row['storage_id'] = ['shelf']
            elif where == 'item_key':
                row['item']['key'] = ['1000-1']
            elif where == 'id':
                row['id'] = {'nested': 1}
            else:
                for line in row['lines']['parts']:
                    line['color']['key'] = [4]
        return _edit_jsonl(data, edit)

    patched = _repack(content, mutate=mutate)
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, patched, store=False)          # never a TypeError
        if where == 'colour_key':
            assert planned['counts']['copy']['lines_unmatched'] > 0        # the lines find no colour; the copy still comes
        else:
            assert [(r['status'], r['reason']) for r in planned['rows']['copy']] == [('unresolved', REASONS[where])]


@pytest.mark.parametrize('member', ['manifest.json', 'data/copy.jsonl'])
def test_json_nested_too_deep_is_refused_as_a_bad_file(coll, world, tmp_path, member):
    content = own_export.build(coll.db)['content']
    depth = 200_000                                                  # past the parser's limit; random text keeps it under MAX_RATIO
    deep = (''.join(f'["{secrets.token_hex(4)}",' for _ in range(depth)) + '0' + ']' * depth).encode()
    patched = _repack(content, mutate=lambda name, data: deep if name == member else data, keep_counts=True)
    with closing(connect(_fresh_db(tmp_path))) as db:
        with pytest.raises(errors.ValidationFailed, match='This is not a Brick Work export file' if member == 'manifest.json' else 'line 1: not a JSON object'):
            own_import.plan(db, patched, store=False)


def test_a_rerun_of_an_applied_import_queues_the_pictures_of_its_items(coll, world, tmp_path, monkeypatch):
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        saved = own_import.plan(db, content)
        first = own_import.apply(db, saved['id'], queue=False)       # a stop after the commit, before the picture queue
        items = _receipt(db, first['event_id'])['items']
        assert items
        asked = []
        monkeypatch.setattr(pictures, 'queue_missing', lambda db, item_ids, **kw: asked.append(sorted(item_ids)) or [])
        again = own_import.apply(db, saved['id'])
        assert again['already_applied'] is True and asked == [sorted(items)]
        own_import.apply(db, saved['id'], queue=False)
        assert asked == [sorted(items)]                               # no queue asked, none made


def test_a_storage_parent_that_is_a_list_and_lines_that_are_a_number_do_not_stop_the_plan(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']

    def mutate(name, data):
        if name == 'data/storage.jsonl':
            return _edit_jsonl(data, lambda rows: rows.append({**rows[0], 'id': 'storage-bad-parent', 'name': 'Odd Shelf', 'parent_id': ['x']}))
        if name == 'data/copy.jsonl':
            return _edit_jsonl(data, lambda rows: next(r for r in rows if r['id'] == world.copy_a)['lines'].update(parts=5))
        return data

    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, _repack(content, mutate=mutate), store=False)
        storage = {r['id']: r for r in planned['rows']['storage']}
        assert storage['storage-bad-parent']['status'] == 'unresolved'
        assert planned['counts']['copy']['lines_unmatched'] >= 1


def test_a_rerun_leaves_an_item_alone_that_had_a_pictures_job_since_the_import(coll, world, tmp_path, monkeypatch):
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        saved = own_import.plan(db, content)
        first = own_import.apply(db, saved['id'], queue=False)
        items = _receipt(db, first['event_id'])['items']
        pictures.queue_missing(db, items[:1])                          # a pictures job for the first item, done or failed later
        fetched = {r[0] for r in db.execute("SELECT j.item_id FROM main.job j JOIN main.job_step s ON s.job_id=j.id WHERE s.name='pictures'")}
        assert fetched == {items[0]}                                   # the case under test: one item had its job
        asked = []
        monkeypatch.setattr(pictures, 'queue_missing', lambda db, item_ids, **kw: asked.append(sorted(item_ids)) or [])
        own_import.apply(db, saved['id'])
        assert asked == ([sorted(set(items) - fetched)] if set(items) - fetched else [])


def test_copy_lines_that_are_a_number_apply_without_their_marks(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']

    def mutate(name, data):
        if name == 'data/copy.jsonl':
            return _edit_jsonl(data, lambda rows: next(r for r in rows if r['id'] == world.copy_a)['lines'].update(figures=5))
        return data

    with closing(connect(_fresh_db(tmp_path))) as db:
        saved = own_import.plan(db, _repack(content, mutate=mutate))
        applied = own_import.apply(db, saved['id'], queue=False)         # never a TypeError inside the apply
        assert applied['counts']['copies'] >= 1


def test_an_item_key_too_big_for_sqlite_finds_nothing(coll, world, tmp_path):
    content = own_export.build(coll.db)['content']

    def mutate(name, data):
        if name == 'data/copy.jsonl':
            return _edit_jsonl(data, lambda rows: next(r for r in rows if r['id'] == world.copy_a)['item'].update(key=10**20))
        return data

    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, _repack(content, mutate=mutate), store=False)      # never an OverflowError
        assert [r['status'] for r in planned['rows']['copy']] == ['unresolved']


def test_a_rerun_of_an_undone_import_queues_no_pictures(coll, world, tmp_path, monkeypatch):
    from brickwork.core import undo as undoing
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        saved = own_import.plan(db, content)
        first = own_import.apply(db, saved['id'], queue=False)
        undoing.undo_event(db, first['event_id'])
        asked = []
        monkeypatch.setattr(pictures, 'queue_missing', lambda db, item_ids, **kw: asked.append(sorted(item_ids)) or [])
        assert own_import.apply(db, saved['id'])['already_applied'] is True and asked == []


def test_each_line_list_is_checked_on_its_own():
    assert own_import._line_lists({'figures': [{'x': 1}], 'parts': 5}) == ([{'x': 1}], [], 1)
    assert own_import._line_lists({'figures': 'x', 'parts': 5}) == ([], [], 2)
    assert own_import._line_lists({}) == ([], [], 0)


def test_a_lone_surrogate_is_not_an_id():
    assert own_import._scalar('\ud800') is False and own_import._scalar('3001') is True


def test_an_applied_plan_answers_after_its_file_is_gone(coll, world, tmp_path):
    from brickwork.core import sync
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        saved = own_import.plan(db, content)
        first = own_import.apply(db, saved['id'], queue=False)
        (sync._root(db) / (saved['id'] + '.json')).unlink()
        again = own_import.apply(db, saved['id'], queue=False)
        assert again['already_applied'] is True and again['event_id'] == first['event_id']


def test_a_rerun_of_a_receipt_without_items_queues_the_pictures_of_its_rows(coll, world, tmp_path, monkeypatch):
    """#1300: a receipt from before #1250 names its copies, stock and wishes but has no `items` list."""
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        saved = own_import.plan(db, content)
        first = own_import.apply(db, saved['id'], queue=False)
        receipt = _receipt(db, first['event_id'])
        items = receipt.pop('items')
        stamp = db.execute('SELECT created_at FROM main.job ORDER BY created_at DESC LIMIT 1').fetchone()
        stamp = stamp[0] if stamp else '2000-01-01'
        assert receipt['copies'] and receipt['stock'] and receipt['wishes']
        asked = []
        monkeypatch.setattr(pictures, 'queue_missing', lambda db, item_ids, **kw: asked.append(sorted(item_ids)) or [])

        def rerun_with(changed):
            asked.clear()
            row = dict(db.execute('SELECT * FROM main.event WHERE id=?', (first['event_id'],)).fetchone())      # events are append-only: add one
            del row['id']
            row['new_value'] = json.dumps(changed)
            event = db.execute(f"INSERT INTO main.event ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values())).lastrowid
            db.commit()
            own_import.applied_again(db, dict(event_id=event, counts={}, at=stamp))
            return asked

        assert rerun_with(receipt) == [sorted(items)]
        for kept in ('copies', 'stock', 'wishes'):                    # each kind of row is read on its own
            only = {**receipt, **{k: [] for k in ('copies', 'stock', 'wishes') if k != kept}}
            assert rerun_with(only) and set(asked[0]) <= set(items)
        assert rerun_with({**receipt, 'items': []}) == []             # an empty list stays empty


def test_a_rerun_long_after_the_plan_file_expired_still_queues(coll, world, tmp_path, monkeypatch):
    """#1300: the 24-hour expiry of the plan file does not stop the requeue."""
    from brickwork.core import sync
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        saved = own_import.plan(db, content)
        first = own_import.apply(db, saved['id'], queue=False)
        old = time.time() - 48 * 3600
        for path in sync._root(db).glob(saved['id'] + '*'):
            data = json.loads(path.read_text())
            data['created_at'] = '2000-01-01T00:00:00+00:00'
            path.write_text(json.dumps(data))
            os.utime(path, (old, old))
        asked = []
        monkeypatch.setattr(pictures, 'queue_missing', lambda db, item_ids, **kw: asked.append(sorted(item_ids)) or [])
        own_import.apply(db, saved['id'])
        assert asked == [sorted(_receipt(db, first['event_id'])['items'])]
