"""#470 sub-brief D: every filter the Export-these link carries filters the same rows on the server and in the browser list.

One test: build invented rows in the shape ``collection.listing`` returns, pack and decode them exactly as
``list_records.payload`` does, then run ``brickwork.core.listing.filter_rows`` and the browser's own
``window.BrickCollection.filterRows`` (loaded from node with the helper from tests/test_collection_lists_ui.py)
over those same rows and compare the row ids.
"""
import json
import subprocess
from pathlib import Path

import pytest

from brickwork.core.errors import UnknownFilter
from brickwork.core.listing import filter_rows
from brickwork.core.list_records import DEFAULTS, FIELDS, KEYS, payload
from tests import rendered
from tests.test_export_page import app4, client, coll, pair, world  # noqa: F401 (fixtures)

ROOT = Path(__file__).resolve().parent.parent
RUNNER = ROOT / 'tests/toni_bw_export_these_parity_runtime.cjs'
STAMP = '2026-11-30T00:00:00Z'
STORAGE = 'e4700000000000000000000000000001'   # tests/test_export_these.py:60
FLAG = 'e4700000000000000000000000000002'      # tests/test_export_these.py:95

# Every filter the link can carry, except subtheme: list_records.payload carries subtheme only as a display
# field, it is not in listing.FILTERS, and filter_rows rejects it with UnknownFilter (asserted below).
# Then the "2x1" size search and a plain text search. The label is the link's key; `filters` is what is
# handed to both filters unchanged.
CASES = [
    ('type', '', {'type': 'S'}),
    ('theme', '', {'theme': 'Castle'}),
    ('year', '', {'year': '2025'}),
    ('category', '', {'category': 'Building'}),
    ('colour', '', {'colour': 'Red'}),
    ('color_id', '', {'color_id': '5'}),
    ('item_no', '', {'item_no': '3001'}),
    ('inventory', '', {'inventory': 'parts'}),
    ('condition', '', {'condition': 'used'}),
    ('storage', '', {'storage': STORAGE}),
    ('place', '', {'place': 'pl1'}),
    ('lot', '', {'lot': 'any'}),
    ('status', '', {'status': 'complete'}),
    ('flag', '', {'flag': FLAG}),
    ('tag', '', {'tag': 'Keep assembled'}),
    ('has', '', {'has': 'Keep assembled'}),
    ('problem', '', {'problem': 'damaged'}),
    ('duplicates', '', {'duplicates': 'true'}),
    ('stock', '', {'stock': 'loose'}),
    ('size', '2x1', {}),
    ('text', 'castle', {}),
]


def invented_rows(storage, keep):
    """Six rows with an invented value for every field a list filter reads, as collection.listing returns them."""
    return [
        dict(item_type='S', item_no='2070-1', name='Castle 2x1 Tower', color_name='Red', color_id='5',
             rgb='ff0000', ink='ffffff', category='Building', theme='Castle', year=2025, quantity=2,
             damaged=1, in_sets=0, entity='set', ids=['s0'], condition='used', completeness='complete',
             storage_id=storage, place_id='pl1', flag_names=['Keep assembled'], lot_id='lot-1',
             item_id=keep, also='2070', added='2026-11-01T00:00:00Z',
             instances=[{'lot_id': 'lot-1', 'flags': [{'name': 'collection', 'kind': 'tag', 'shown_on_grid': True}]}],
             properties={'subtheme': {'value': 'Lion Knights'}}),
        dict(item_type='P', item_no='3001', name='Blue 2x4 Brick', color_name='Blue', color_id='7',
             rgb='0000ff', ink='ffffff', category='Bricks', theme='Space', year=1984, quantity=1,
             missing=1, in_sets=3, entity='part', ids=['p1'], condition='new', storage_id='st2',
             place_id='pl2', flag_names=['To build'], item_id='i1', also='3001',
             instances=[{'lot_id': None}]),
        dict(item_type='M', item_no='fig-1', name='Knight', color_name='Yellow', color_id='3',
             category='Minifigures', theme='Castle', year=2025, in_sets=1, entity='minifigure',
             ids=['m1'], condition='used', completeness='sealed', lot_id='lot-2', item_id='i2',
             in_sets_missing=2, in_sets_damaged=1, instances=[{'lot_id': 'lot-2'}]),
        dict(item_type='I', item_no='instr-1', name='Castle Guide', category='Instructions', theme='Castle',
             year=2020, quantity=1, entity='instruction', ids=['i3'], condition='used',
             completeness='unknown', item_id='i3', instances=[]),
        dict(item_type='O', item_no='box-1', name='Sealed Box', category='Boxes', theme='City', year=2025,
             quantity=1, entity='box', ids=['o4'], condition='new', storage_id='st2', item_id='i4',
             instances=[]),
        dict(item_type='?', name='Mystery thing', unresolved=True, entity='unresolved', ids=['x5'],
             item_id='i5', instances=[]),
    ]


def test_export_these_filters_match_between_browser_and_server(coll, world):
    coll.db.execute('INSERT INTO main.storage(id, short_id, name, created_at) VALUES (?, ?, ?, ?)',
                    (STORAGE, '470', 'High shelf', STAMP))
    coll.db.execute('INSERT INTO main.flag(id, name, kind, shown_on_grid, system, created_at) VALUES (?, ?, ?, 1, 0, ?)',
                    (FLAG, 'Keep assembled', 'tag', STAMP))
    coll.db.commit()

    # The same decode expression list_records.payload uses before it calls filter_rows (list_records.py:61).
    data = json.loads(payload(invented_rows(STORAGE, world.keep)))
    decoded = [dict(zip(FIELDS, [record.get(KEYS[i], DEFAULTS.get(i)) for i in range(len(FIELDS))]),
                   id=str(i), index=i) for i, record in enumerate(data['rows'])]
    assert len(decoded) == 6

    # The link's item_no/flag are server aliases for the packed number/flag ids; the browser list script reads
    # them under their own names and computes `stock` in its decoder (bw-collection.js decodeRecords). Fill
    # those aliases from the same packed values so both filters are compared on the same data, not on names.
    for row in decoded:
        row['item_no'] = row['number']
        row['flag'] = row['flag_ids'] = [FLAG] if row['id'] == '0' else []
        row['stock'] = [name for name, on in (('loose', row['quantity']), ('sets', row['in_sets'])) if on]

    # subtheme travels only as a display field, never as one of the filters compared below.
    assert decoded[0]['subtheme'] == 'Lion Knights'
    with pytest.raises(UnknownFilter):
        filter_rows(decoded, '', {'subtheme': 'Lion Knights'})

    node = rendered.need_node()                     # the helper test_collection_lists_ui.py:171 uses
    cases = [{'query': query, 'filters': filters} for _, query, filters in CASES]
    done = subprocess.run([node, str(RUNNER), json.dumps(decoded), json.dumps(cases)],
                          check=True, capture_output=True, text=True, cwd=ROOT)
    browser = json.loads(done.stdout)
    assert len(browser) == len(CASES)
    results = {}
    for (label, query, filters), browser_ids in zip(CASES, browser):
        server_ids = sorted(row['id'] for row in filter_rows(decoded, query, filters))
        results[label] = server_ids
        assert sorted(browser_ids) == server_ids, f'{label}: browser {sorted(browser_ids)} != server {server_ids}'

    # The invented data really exercises the filters, not just the empty set.
    assert results['type'] == ['0'] and results['theme'] == ['0', '2', '3']
    assert results['item_no'] == ['1'] and results['flag'] == ['0']
    assert results['tag'] == ['0'] and results['has'] == ['0'] and results['problem'] == ['0']
    assert results['duplicates'] == ['0'] and results['stock'] == ['0', '1', '3', '4']
    assert results['inventory'] == ['0', '1'] and results['status'] == ['0']
    assert results['size'] == ['0'] and results['text'] == ['0', '2', '3']
