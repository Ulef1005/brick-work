"""#1299: values the plan did not check made every Apply of that plan fail (a TypeError, a binding error or an overflow).
Each is now a plan problem that names the field, and Apply of the rest of the file goes through. Invented data."""
from contextlib import closing

import pytest

from brickwork.core import own_export, own_import
from brickwork.core.connect import connect
from tests.app4 import app4, coll, make_pair, pair, read, world  # noqa: F401
from tests.test_own_import import _edit_jsonl, _fresh_db, _repack


NOTE = 'Note must be text'
CASES = [
    # (table, how the row is changed, the reason the plan gives)
    ('flag', {'kind': ['tag']}, 'Flag kind must be status, tag or owner'),
    ('flag', {'kind': {'k': 'tag'}}, 'Flag kind must be status, tag or owner'),
    ('storage', {'note': ['a']}, NOTE),
    ('lot', {'note': {'a': 1}}, NOTE),
    ('copy', {'note': 5}, NOTE),
    ('wish', {'note': ['a']}, NOTE),
    ('wishlist', {'note': '\ud800'}, NOTE),
    ('place', {'kind': ['Shop']}, 'This kind of place is not one this install knows'),
    ('storage', {'type': {'t': 'Box'}}, 'This storage type is not one this install knows'),
    ('wishlist', {'sort': 'first'}, 'Sort must be a whole number'),
    ('wishlist', {'sort': 10**20}, 'Sort must be a whole number'),
    ('wish', {'qty_filled_manual': '2'}, 'Filled by hand must be a whole number, zero or more'),
    ('wish', {'qty_filled_manual': -1}, 'Filled by hand must be a whole number, zero or more'),
    ('copy', {'part_missing': 'two'}, 'Missing and damaged on a line must be whole numbers'),
    ('copy', {'part_damaged': [1]}, 'Missing and damaged on a line must be whole numbers'),
]
APPENDED = ('storage', 'place', 'flag', 'lot', 'wishlist')          # one row of each, appended under a new id so it is new here


def _bad_file(content, table, change):
    def mutate(name, data):
        if name != f'data/{table}.jsonl':
            return data

        def edit(rows):
            if table in APPENDED:
                rows.append({**rows[0], 'id': 'bad-1299', 'name': 'Invented 1299', **change})
                return
            row = rows[0]
            row['id'] = 'bad-1299'
            for key, value in change.items():
                if key.startswith('part_'):
                    parts = row['lines']['parts']
                    assert parts, 'the sample copy has part lines'
                    parts[0][key[len('part_'):]] = value
                else:
                    row[key] = value
        return _edit_jsonl(data, edit)
    return _repack(content, mutate=mutate)


@pytest.mark.parametrize(('table', 'change', 'reason'), CASES, ids=[f'{t}-{next(iter(c))}-{i}' for i, (t, c, _r) in enumerate(CASES)])
def test_a_value_apply_cannot_write_is_a_plan_problem_and_the_rest_applies(coll, world, tmp_path, table, change, reason):
    content = own_export.build(coll.db)['content']
    with closing(connect(_fresh_db(tmp_path))) as db:
        planned = own_import.plan(db, _bad_file(content, table, change))
        row = next(r for r in planned['rows'][table] if r.get('id') == 'bad-1299')
        assert (row['status'], row['reason']) == ('unresolved', reason)
        done = own_import.apply(db, planned['id'], queue=False)     # before #1299: TypeError, binding error or OverflowError
        assert done['event_id']


@pytest.mark.parametrize('line', [{'missing': 'x'}, {'damaged': [2]}, {'missing': 2**70}])
def test_a_stock_part_line_count_apply_cannot_read_is_a_plan_problem(line):
    row = {'kind': 'minifigure', 'quantity': 1, 'lines': [{'item': {'key': 'x'}, 'color': {'key': 1}, **line}]}
    assert own_import._value_problem('stock', row) == 'Missing and damaged on a line must be whole numbers'


def test_good_values_stay_accepted():
    assert own_import._field_problem('flag', {'kind': 'tag', 'note': None}) is None
    assert own_import._field_problem('place', {'kind': None}) is None
    assert own_import._field_problem('storage', {'type': 'Box', 'note': 'top shelf'}) is None
    assert own_import._field_problem('wishlist', {'sort': -3}) is None
    assert own_import._field_problem('wish', {'qty_filled_manual': 0}) is None
    assert own_import._field_problem('copy', {'lines': {'figures': [{'missing': 1}], 'parts': [{'missing': None, 'damaged': 0}, 'odd']}}) is None
    assert own_import._field_problem('flag', {'kind': True}) == 'Flag kind must be status, tag or owner'
