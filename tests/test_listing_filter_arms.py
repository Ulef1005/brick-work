"""Characterisation of listing.filter_rows (#1033): every filter arm the shared fixtures do not reach, over one small row set."""
import pytest

from brickwork.core.errors import UnknownFilter
from brickwork.core.listing import filter_rows

ROWS = [
    {'id': 'r1', 'number': '1', 'updated_at': '2026-03-01', 'max_state': 'under', 'completes': True, 'has_file': True, 'spare': True,
     'failed': True, 'entity': 'set:10', 'lot': ['null', '7'], 'colour': 'Red', '_api_colour_id': '5', 'flag_ids': ['f1'], 'status': '',
     'build_state': ['sealed', 'built']},
    {'id': 'r2', 'number': '2', 'created_at': '2026-01-01', 'max_state': 'over', 'owned': True, 'undoable': True, 'entity': 'part:2',
     'lot': 'null', 'colour': 'Red', 'status': 'wanted', 'type': 'I', 'missing': 2, 'price': ['USD', '1.5'], 'max_price': '2',
     'build_state': ['', 'in_progress']},
    {'id': 'r3', 'number': '3', 'at': '2026-02-01', 'added_at': '2020-01-01', 'price': ['EUR', '3'], 'max_price': '2', 'max_price_currency': 'EUR',
     'archived_at': '2026-01-05', 'lot': '9', 'type': 'O', 'build_state': 'built'},
    {'id': 'r4', 'number': '4', 'added_at': '2025-12-01', 'price': ['EUR', '1'], 'max_price': '2', 'max_price_currency': 'EUR', 'colour': 'Blue', '_api_colour_id': '6',
     'completeness': 'sealed', 'build_state': None},
    {'id': 'r5', 'number': '5', 'price': ['EUR', '1'], 'completeness': 'complete', 'build_state': 'disassembled'},
    {'id': 'r6', 'number': '6', 'max_price': '2', 'lot': '4', 'build_state': ['parted_out']},
    {'id': 'r7', 'number': '7', 'archived_at': '2026-01-05'},
    {'id': 'r8', 'number': '8', 'failed': True, 'owned': True, 'spare': False, 'stock': 'sets', 'missing': 0, 'in_sets_missing': 3},
]

CASES = [
    ({}, ['r1', 'r2', 'r4', 'r5', 'r6', 'r8']),
    ({'archived': 'include'}, ['r1', 'r2', 'r3', 'r4', 'r5', 'r6', 'r7', 'r8']),
    ({'archived': 'only'}, ['r3', 'r7']),
    ({'archived': ''}, ['r1', 'r2', 'r4', 'r5', 'r6', 'r8']),
    ({'archived': None, 'tag': ''}, ['r1', 'r2', 'r4', 'r5', 'r6', 'r8']),
    ({'since': '2026-02-15', 'archived': 'include'}, ['r1']),
    ({'since': '2026-01-15', 'archived': 'include'}, ['r1', 'r3']),
    ({'since': '2025-12-31', 'archived': 'include'}, ['r1', 'r2', 'r3']),
    ({'since': '2025-01-01', 'archived': 'include'}, ['r1', 'r2', 'r3', 'r4']),
    ({'under_max': 'true'}, ['r1', 'r4']),
    ({'under_max': 'false'}, ['r2']),
    ({'under_max': 'false', 'archived': 'include'}, ['r2', 'r3']),
    ({'completes': 'true'}, ['r1']),
    ({'completes': 'false'}, ['r2', 'r4', 'r5', 'r6', 'r8']),
    ({'has_file': 'true'}, ['r1']),
    ({'has_file': 'false'}, ['r2', 'r4', 'r5', 'r6', 'r8']),
    ({'owned': 'true'}, ['r2', 'r8']),
    ({'owned': 'false'}, ['r1', 'r4', 'r5', 'r6']),
    ({'spare': 'true'}, ['r1']),
    ({'spare': 'false'}, ['r2', 'r4', 'r5', 'r6', 'r8']),
    ({'undoable': 'true'}, ['r2']),
    ({'undoable': 'false'}, ['r1', 'r4', 'r5', 'r6', 'r8']),
    ({'failed': 'true'}, ['r1', 'r8']),
    ({'failed': 'false'}, ['r2', 'r4', 'r5', 'r6']),
    ({'entity': 'set'}, ['r1']),
    ({'entity': 'part:'}, ['r2']),
    ({'entity': 'x'}, []),
    ({'lot': 'any'}, ['r1', 'r6']),
    ({'lot': 'any', 'archived': 'include'}, ['r1', 'r3', 'r6']),
    ({'lot': '7'}, ['r1']),
    ({'colour': '5'}, ['r1']),
    ({'colour': 'Red'}, ['r2']),
    ({'colour': 'Blue'}, []),
    ({'flag': 'f1'}, ['r1']),
    ({'status': 'unknown'}, ['r1', 'r4', 'r5', 'r6', 'r8']),
    ({'status': 'wanted'}, ['r2']),
    ({'item_type': 'I'}, ['r2']),
    ({'item_type': 'O', 'archived': 'include'}, ['r3']),
    ({'problem': 'missing'}, ['r2']),
    ({'problem': 'missing', 'stock': 'sets'}, ['r8']),
    ({'inventory': 'figures'}, []),
    ({'build_state': 'sealed'}, ['r1', 'r4']),
    ({'build_state': 'built'}, ['r1']),
    ({'build_state': 'built', 'archived': 'include'}, ['r1', 'r3']),
    ({'build_state': 'in_progress'}, ['r2']),
    ({'build_state': 'disassembled'}, ['r5']),
    ({'build_state': 'parted_out'}, ['r6']),
    ({'build_state': 'backlog'}, ['r1', 'r4', 'r5']),
    ({'build_state': 'not_set'}, ['r2', 'r8']),
    ({'build_state': ''}, ['r1', 'r2', 'r4', 'r5', 'r6', 'r8']),
]


@pytest.mark.parametrize('filters, ids', CASES, ids=[str(f) for f, _ in CASES])
def test_filter_rows_arms(filters, ids):
    assert [r['id'] for r in filter_rows(ROWS, filters=filters)] == ids


@pytest.mark.parametrize('filters', [{'archived': 'bogus'}, {'under_max': 'maybe'}, {'completes': 'yes'}, {'build_state': 'unknown'}, {'nope': '1'}])
def test_filter_rows_rejects_a_bad_value(filters):
    with pytest.raises(UnknownFilter):
        filter_rows(ROWS, filters=filters)
