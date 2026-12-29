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
RUNNER = ROOT / 'tests/toni_bw_export_these_parity.cjs'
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


# ---------- #2015: one rule for the Sets page and Export these ----------

HERE, THERE = STORAGE, 'e4700000000000000000000000000003'
GIFT = [{'id': FLAG, 'name': 'Gift', 'kind': 'tag', 'shown_on_grid': True}]


def one_copy(storage, **values):
    return dict(dict(storage_id=storage, completeness='complete', condition='used', flags=[], added_via='hand',
                     missing=0, damaged=0, missing_parts=0, build_state=None, lent=0), **values)


def set_row(number, name, copies, **values):
    """A Sets list row as `collection.listing` shapes it: the row holds what ANY of its copies has."""
    for i, copy in enumerate(copies):
        copy['id'] = f'{number}#{i}'
    return dict(dict(item_type='S', item_no=number, name=name, item_id=number, entity='copy', quantity=len(copies),
                     ids=[c['id'] for c in copies], instances=copies,
                     statuses=['incomplete' if c['lent'] else c['completeness'] for c in copies],
                     storages=[c['storage_id'] for c in copies], conditions=[c['condition'] for c in copies],
                     build_states=[c['build_state'] or '' for c in copies],
                     flag_names=sorted({f['name'] for c in copies for f in c['flags']}), via=['hand'],
                     missing_parts=sum(c['missing_parts'] for c in copies), missing=sum(c['missing'] for c in copies)), **values)


def split_rows():
    return [
        set_row('100-1', 'Status split', [one_copy(THERE, completeness='incomplete'), one_copy(HERE)]),
        set_row('200-1', 'Tag split', [one_copy(THERE, flags=GIFT), one_copy(HERE)]),
        set_row('300-1', 'Build split', [one_copy(THERE, build_state='built'), one_copy(HERE)]),
        set_row('400-1', 'Missing split', [one_copy(THERE, missing=20, missing_parts=20), one_copy(HERE)]),
        set_row('500-1', 'One copy has all', [one_copy(HERE, completeness='incomplete', flags=GIFT, build_state='built', missing=20,
                                                       missing_parts=20), one_copy(THERE)]),
        set_row('600-1', 'Lent copy', [one_copy(HERE, lent=2), one_copy(THERE, completeness='sealed')]),
        set_row('MOC-1', 'Own design', [one_copy(HERE, completeness='incomplete', missing=11, missing_parts=11)], number_source='custom'),
        set_row('800-1', 'Ærø Fähre', [one_copy(HERE, missing=2)], missing_figures=2),        # a missing figure is not a missing part
    ]


ONE_RULE = [
    ('', {'status': 'incomplete', 'storage': HERE}, ['500-1', '600-1', 'MOC-1']),
    ('', {'tag': 'Gift', 'storage': HERE}, ['500-1']),
    ('', {'build_state': 'built', 'storage': HERE}, ['500-1']),
    ('', {'missing_over': '10', 'storage': HERE}, ['500-1', 'MOC-1']),
    ('', {'status': 'incomplete', 'storage': HERE, 'tag': 'Gift', 'build_state': 'built', 'missing_over': '10'}, ['500-1']),
    ('', {'status': 'complete', 'storage': HERE}, ['100-1', '200-1', '300-1', '400-1', '800-1']),       # the lent copy is not complete
    ('', {'missing_over': '10'}, ['400-1', '500-1', 'MOC-1']),
    ('', {'missing_over': '11'}, ['400-1', '500-1']),
    ('', {'missing_over': '19'}, ['400-1', '500-1']),                                                   # an own number
    ('', {'missing_over': '0'}, ['400-1', '500-1', 'MOC-1']),
    ('', {'missing_over': '1000000'}, []),
    ('fähre', {'storage': HERE}, ['800-1']),
]


def test_the_page_and_export_these_give_the_same_sets(coll, monkeypatch):
    from brickwork.core import export_page
    rows = split_rows()
    monkeypatch.setattr(export_page.collection, 'listing', lambda db, kind: rows)
    monkeypatch.setattr(export_page.collection, 'instances', lambda db, table: [c for row in rows for c in row['instances']])

    cases = [{'query': query, 'filters': filters} for query, filters, _ in ONE_RULE]
    done = subprocess.run([rendered.need_node(), str(RUNNER), str(payload(rows)), json.dumps(cases)],
                          check=True, capture_output=True, text=True, cwd=ROOT)
    browser = json.loads(done.stdout)
    assert len(browser) == len(ONE_RULE)
    for (query, filters, expected), found in zip(ONE_RULE, browser):
        ids, scope = export_page.collection_scope(coll.db, 'set', 'S', query, filters)
        assert sorted({ident.split('#')[0] for ident in ids}) == expected, filters
        assert sorted(rows[int(i)]['item_no'] for i in found) == expected, filters
        assert scope['count'] == len(expected)

    scope = export_page.collection_scope(coll.db, 'set', 'S', '', {'missing_over': '10'})[1]
    assert scope['labels'] == ['More than 10']


@pytest.mark.parametrize('value', ['-1', '1.5', '1000001', 'ten', ' 5', '1e3'])
def test_missing_over_refuses_what_is_not_a_whole_number_in_range(value):
    with pytest.raises(UnknownFilter, match='Unknown filter value'):
        filter_rows([], filters={'missing_over': value})


def test_real_copies_carry_what_the_copy_filters_read(coll):
    from brickwork.core import collection, list_records
    for condition in ('used', 'new'):
        coll.add_copy(condition=condition)
    coll.db.commit()
    rows = collection.listing(coll.db, 'S')
    assert all('missing_parts' in instance for row in rows for instance in row['instances'])
    row, = list_records.decode(json.loads(payload(rows))['rows'])
    assert sorted(copy['condition'] for copy in row['copies']) == ['new', 'used']


def test_list_and_storage_split_between_real_copies(coll):
    from brickwork.core import collection, export_page
    from brickwork.store4 import origins
    first, second = coll.add_copy(condition='used'), coll.add_copy(condition='new')
    coll.db.execute('INSERT INTO main.storage(id, short_id, name, created_at) VALUES (?, ?, ?, ?)',
                    (HERE, '470', 'High shelf', STAMP))
    coll.db.execute('INSERT INTO main.storage(id, short_id, name, created_at) VALUES (?, ?, ?, ?)',
                    (THERE, '471', 'Low shelf', STAMP))
    coll.db.executemany('UPDATE main.copy SET storage_id=? WHERE id=?', [(THERE, first), (HERE, second)])
    origins.touch(coll.db, 'copy', first, 'rebrickable', at=STAMP, list_key='main', list_name='Main')
    coll.db.commit()

    rows = collection.listing(coll.db, 'S')
    row, = rows
    assert row['copy_lists'][first] == ['rebrickable|main']
    assert row['copy_lists'][second] == []

    cases = [
        {'query': '', 'filters': {'list': 'rebrickable|main', 'storage': HERE}},
        {'query': '', 'filters': {'list': 'rebrickable|main', 'storage': THERE}},
        {'query': '', 'filters': {'list': 'rebrickable|main'}},
    ]
    done = subprocess.run([rendered.need_node(), str(RUNNER), str(payload(rows)), json.dumps(cases)],
                          check=True, capture_output=True, text=True, cwd=ROOT)
    browser = json.loads(done.stdout)
    for case, expected in zip(cases, ([], [first], [first])):
        ids, scope = export_page.collection_scope(coll.db, 'set', 'S', case['query'], case['filters'])
        assert ids == expected, case['filters']
        assert scope['count'] == len(expected), case['filters']
    assert [sorted(found) for found in browser] == [[], ['0'], ['0']]


def test_real_missing_parts_reach_the_page_and_the_export(coll):
    """Both read a copy's own count from the database: 3 parts missing in one copy, none in the other."""
    from brickwork.core import collection, export_page
    short, _ = coll.add_copy('1000-1', condition='used'), coll.add_copy('1000-1', condition='new')
    line = coll.db.execute('SELECT id FROM copy_part WHERE copy_id=? AND is_spare=0 AND copy_figure_id IS NULL AND quantity>=3 LIMIT 1',
                           (short,)).fetchone()
    coll.db.execute('UPDATE copy_part SET missing=3 WHERE id=?', (line[0],))
    coll.db.commit()
    rows = collection.listing(coll.db, 'S')
    cases = [{'query': '', 'filters': filters} for filters in (
        {'missing_over': '2'}, {'missing_over': '3'}, {'missing_over': '2', 'condition': 'used'}, {'missing_over': '2', 'condition': 'new'})]
    done = subprocess.run([rendered.need_node(), str(RUNNER), str(payload(rows)), json.dumps(cases)],
                          check=True, capture_output=True, text=True, cwd=ROOT)
    for case, shown, expected in zip(cases, json.loads(done.stdout), ([short], [], [short], [])):
        ids, _ = export_page.collection_scope(coll.db, 'set', 'S', case['query'], case['filters'])
        assert ids == expected and bool(shown) == bool(expected), case['filters']
