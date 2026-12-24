"""#1819: the build state in the lists: the packed field, the filter, the sort and the cursor (`core/list_records.py`, `core/listing.py`).
Invented data, no network."""
from functools import cmp_to_key
import json

import pytest

from brickwork.core import build_state, collection, list_records, listing
from brickwork.core.errors import BadRequest, UnknownFilter
from tests.app4 import RICH, coll, make_pair  # noqa: F401  (the fixture)

KEY = str(list_records.FIELDS.index('build_state'))
MORE = {'sets': [['1000-3', 'Syn Castle Tower', 1992, 600, 1, '']], 'inventories': [[9003, 1, '1000-3']],
        'inventory_parts': [[9003, '3001', 4, 1, 'False', '']]}           # a fourth set beside the three of the shared fixtures

# One copy's own record, as the API has it: `build_state` is one value, and sealed is said by completeness.
RECORDS = [
    dict(id='c1', number='10', completeness='complete', build_state='built'),
    dict(id='c2', number='11', completeness='sealed', build_state=None),
    dict(id='c3', number='12', completeness=None, build_state=None),
    dict(id='c4', number='13', completeness='incomplete', build_state='disassembled'),
    dict(id='c5', number='14', completeness='sealed', build_state=None),
    dict(id='c6', number='15', completeness='complete', build_state='in_progress'),
    dict(id='c7', number='16', completeness='complete', build_state='parted_out'),
    dict(id='c8', number='17'),
]


@pytest.fixture
def pair(tmp_path):
    """The pair of tests/app4.py with one more set; `coll` opens this one."""
    return make_pair(tmp_path, rich=True, extra_dump={table: rows + MORE.get(table, []) for table, rows in RICH.items()})


@pytest.fixture
def owned(coll):
    """1000-1: a sealed and a built copy; 1000-2: a disassembled one and one in progress; 1000-3: a copy without a state; 2070-1: parted out."""
    coll.add_copy('1000-1', completeness='sealed')
    built = coll.add_copy('1000-1')
    apart = coll.add_copy('1000-2')
    started = coll.add_copy('1000-2')
    coll.add_copy('1000-3')
    coll.add_copy('2070-1', build_state='parted_out')                       # a person cannot set this one
    for copy_id, state in ((built, 'built'), (apart, 'disassembled'), (started, 'in_progress')):
        assert build_state.set_many(coll.db, [copy_id], state)['changed'] == [copy_id]
    return coll


def packed(coll, **view):
    return json.loads(list_records.payload(collection.listing(coll.db, 'S'), **view))['rows']


def rows_of(coll):
    return list_records.decode(packed(coll))


def numbers(rows):
    return [r['number'] for r in rows]


# ---------- the packed field ----------

def test_the_field_is_the_last_one_with_one_entry_per_copy(owned):
    assert KEY == '46' and list_records.FIELDS[-1] == 'build_state' and list_records.DEFAULTS[46] == ['']
    rows = {r['number']: r for r in rows_of(owned)}
    assert {number: r['build_state'] for number, r in rows.items()} == {
        '1000-1': ['sealed', 'built'], '1000-2': ['disassembled', 'in_progress'], '1000-3': [''], '2070-1': ['parted_out']}
    assert rows['1000-1']['status'] == ['sealed', '']                        # the same order


def test_the_field_is_left_out_without_a_state(coll):
    coll.add_copy('1000-1', completeness='complete')
    coll.add_copy('1000-2')
    records = packed(coll)
    assert len(records) == 2 and all(KEY not in record for record in records)
    assert [r['build_state'] for r in list_records.decode(records)] == [[''], ['']]


# ---------- the filter ----------

FILTERED = [('sealed', ['1000-1']), ('built', ['1000-1']), ('in_progress', ['1000-2']), ('disassembled', ['1000-2']), ('parted_out', ['2070-1']),
            ('backlog', ['1000-1', '1000-2']), ('not_set', ['1000-3'])]


def test_every_filter_value_finds_the_sets_with_such_a_copy(owned):
    rows = rows_of(owned)
    for value, expected in FILTERED:
        assert numbers(listing.filter_rows(rows, '', {'build_state': value})) == expected, value
        assert numbers(list_records.decode(packed(owned, filters={'build_state': value}, sort='number'))) == expected, value


def test_the_backlog_takes_a_set_for_one_sealed_or_disassembled_copy():
    for states, expected in ((['built', 'sealed'], True), (['', 'disassembled'], True), (['built', 'in_progress'], False), (['parted_out', ''], False), ([''], False)):
        assert bool(listing.filter_rows([dict(id='1', number='1', build_state=states)], '', {'build_state': 'backlog'})) is expected, states


def test_not_set_takes_a_set_with_one_copy_without_a_state():
    for states, expected in ((['built', ''], True), ([''], True), (['built', 'sealed'], False)):
        assert bool(listing.filter_rows([dict(id='1', number='1', build_state=states)], '', {'build_state': 'not_set'})) is expected, states


@pytest.mark.parametrize('value', ['unknown', 'Built', 'null', 1, True])
def test_an_unknown_value_is_refused(value):
    with pytest.raises(UnknownFilter, match='Unknown filter value'):
        listing.filter_rows(RECORDS, '', {'build_state': value})


def test_a_single_copys_record_is_filtered_by_what_a_screen_says():
    found = {value: [r['id'] for r in listing.filter_rows(RECORDS, '', {'build_state': value})] for value, _ in FILTERED}
    assert found == dict(sealed=['c2', 'c5'], built=['c1'], in_progress=['c6'], disassembled=['c4'], parted_out=['c7'],
                         backlog=['c2', 'c4', 'c5'], not_set=['c3', 'c8'])


# ---------- the sort and the cursor ----------

def test_the_sort_goes_by_the_first_state_of_a_set(owned):
    rows = rows_of(owned)
    ascending = ['1000-1', '1000-2', '2070-1', '1000-3']                      # sealed, in progress, parted out, not set
    assert numbers(listing.filter_rows(rows, sort='build_state')) == ascending
    assert numbers(listing.filter_rows(rows, sort='build_state', direction='desc')) == ascending[::-1]
    assert numbers(list_records.decode(packed(owned, sort='build_state'))) == ascending


def test_the_sort_of_single_records_breaks_ties_by_number():
    assert [r['id'] for r in listing.filter_rows(RECORDS, sort='build_state')] == ['c2', 'c5', 'c6', 'c1', 'c4', 'c7', 'c3', 'c8']
    assert [r['id'] for r in listing.filter_rows(RECORDS, sort='build_state', direction='desc')] == ['c3', 'c8', 'c7', 'c4', 'c1', 'c6', 'c2', 'c5']


@pytest.mark.parametrize('direction', ['asc', 'desc'])
def test_the_comparator_agrees_with_the_keys(owned, direction):
    for rows in (RECORDS, rows_of(owned)):
        assert listing.ordered(rows, 'build_state', direction) == sorted(rows, key=cmp_to_key(listing.comparator('build_state', direction)))


@pytest.mark.parametrize('direction', ['asc', 'desc'])
@pytest.mark.parametrize('limit', [1, 2, 3])
def test_a_cursor_walks_every_row_once(owned, direction, limit):
    for source in (RECORDS, rows_of(owned)):
        rows = listing.filter_rows(source, sort='build_state', direction=direction)
        seen, cursor = [], None
        for _ in range(len(rows) + 1):
            page = listing.paginate(rows, cursor=cursor, limit=limit, sort='build_state', direction=direction)
            seen += [r['id'] for r in page['data']]
            cursor = page['page']['next_cursor']
            if cursor is None:
                break
        assert cursor is None and seen == [r['id'] for r in rows]


def test_a_cursor_of_another_sort_is_refused():
    rows = listing.filter_rows(RECORDS, sort='build_state')
    cursor = listing.paginate(rows, limit=2, sort='build_state')['page']['next_cursor']
    with pytest.raises(BadRequest, match='Invalid cursor'):
        listing.paginate(rows, cursor=cursor, limit=2, sort='number')
