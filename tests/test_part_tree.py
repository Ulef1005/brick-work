"""The tree of part groups built on the part search index: completeness of GROUPS, counts, folding, shapes, node round trips and states."""
from contextlib import closing
from pathlib import Path
import sqlite3

import pytest

from brickwork.core import part_groups, part_search as ps, part_tree as pt
from tests.app4 import make_pair

CATEGORIES_FILE = Path(__file__).parent / 'fixtures' / 'part_categories.txt'
COLOURS = {9101: 'Red', 9102: 'Blue', 9103: 'Green', 9104: 'Yellow'}
CATS = [
    [9001, 'Bricks'],
    [9002, 'Plates'],
    [9003, 'Minifig Accessories'],
    [9004, 'Stickers'],
    [9005, 'Tiles'],
    [9006, 'Syn Weird Things'],
    [9007, 'Mechanical'],
    [9008, 'Other'],
    [9009, 'Rock'],
]
PARTS = [
    ('99001', 'Syn Brick 2 x 4', 9001),
    ('99002', 'Syn Brick 1 x 2', 9001),
    ('99003', 'Syn Brick 1 x 10', 9001),
    ('99004', 'Syn Brick Plain A', 9001),
    ('99005', 'Syn Brick Plain B', 9001),
    ('99006', 'Syn Brick Plain C', 9001),
    ('99007', 'Syn Brick 2 x 4 Print One', 9001),
    ('99008', 'Syn Brick 2 x 4 Print Two', 9001),
    ('99009', 'Syn Brick 1 x 2 Print Cross Cat', 9002),
    ('99010', 'Syn Brick 2 x 4 Extra', 9001),
    ('99011', 'Syn Brick 1 x 1 x 2', 9001),
    ('99020', 'Syn Plate 1 x 2', 9002),
    ('99021', 'Syn Plate Print Orphan', 9002),
    ('99030', 'Syn Mug', 9003),
    ('99031', 'Syn Hat', 9003),
    ('99032', 'Syn Cup', 9003),
    ('99040', 'Syn Sticker A', 9004),
    ('99041', 'Syn Sticker B', 9004),
    ('99060', 'Syn Weird', 9006),
    ('99070', 'Syn Gear Thing', 9007),
    ('99080', 'Syn Other Thing', 9008),
    ('99090', 'Syn Boulder 2 x 2', 9009),
]
# (set index, part, colour) so popularity and colour counts are distinct and checkable
ROWS = [
    (0, '99001', 9101), (0, '99001', 9102), (0, '99001', 9103), (1, '99001', 9101), (2, '99001', 9101),
    (0, '99002', 9101), (0, '99002', 9102), (1, '99002', 9101),
    (0, '99003', 9101),
    (0, '99020', 9101),
    (0, '99021', 9101), (0, '99021', 9102), (0, '99021', 9103), (0, '99021', 9104),
    (0, '99030', 9101), (1, '99030', 9101),
    (0, '99031', 9101), (0, '99031', 9102), (0, '99031', 9103),
    (0, '99032', 9101),
]
RELATIONS = [
    ['P', '99007', '99001'],
    ['P', '99008', '99007'],   # chain of two prints: both fold under 99001
    ['P', '99009', '99002'],   # cross-category print: row is Plates, base is Bricks 1x2
    ['P', '99021', '99021'],   # self-loop: variant with no base part (orphan print)
]


def _dump():
    return {
        'themes': [[9600, 'Syn Theme', '']],
        'sets': [[f'99{n}-1', f'Syn Tree Set {n}', 2000, 9600, 1, ''] for n in range(3)],
        'inventories': [[9901 + n, 1, f'99{n}-1'] for n in range(3)],
        'inventory_parts': [[9901 + idx, part, colour, 1, 'False', ''] for idx, part, colour in ROWS],
        'colors': [[cid, name, '112233', 'False', 0, 0, 2000, 2020] for cid, name in COLOURS.items()],
        'part_categories': CATS,
        'parts': [[number, name, category, 'Plastic'] for number, name, category in PARTS],
        'part_relationships': RELATIONS,
    }


@pytest.fixture(scope='module')
def world(tmp_path_factory):
    folder = tmp_path_factory.mktemp('tree')
    path = make_pair(folder, extra_dump=_dump())
    ps.build(folder / 'catalogue.db', ps.index_path(path))
    return path


@pytest.fixture
def pair(tmp_path):
    return make_pair(tmp_path, extra_dump=_dump())


def _find_group(data, name):
    return next(g for g in data['groups'] if g['name'] == name)


def _find_category(data, cat_id):
    for g in data['groups']:
        for c in g['categories']:
            if c['id'] == cat_id:
                return c
    raise AssertionError(cat_id)


def _all_parts_count(path):
    with closing(sqlite3.connect(ps.index_path(path))) as db:
        return db.execute('SELECT COUNT(*) FROM part WHERE variant=0').fetchone()[0], db.execute(
            'SELECT COUNT(*) FROM part WHERE variant=1'
        ).fetchone()[0]


def test_groups_table_complete_without_doubles_and_keeps_part_groups():
    names = [line.strip() for line in CATEGORIES_FILE.read_text(encoding='utf-8').splitlines() if line.strip()]
    seen = []
    for group_name, categories in pt.GROUPS.items():
        seen.extend(categories)
    assert len(pt.GROUPS) == 14
    assert list(pt.GROUPS)[-3:] == ['Duplo and other systems', 'Gear', 'Other']
    assert len(seen) == len(set(seen)), 'duplicate category in GROUPS'
    assert set(names) == set(seen), (set(names) - set(seen), set(seen) - set(names))
    first_eleven = list(part_groups.GROUPS)[:11]
    assert list(pt.GROUPS)[:11] == first_eleven
    for group_name in first_eleven:
        assert set(part_groups.GROUPS[group_name]) <= set(pt.GROUPS[group_name])


def test_group_of_and_unknown_category_under_other(world):
    assert pt.group_of('Rock') == 'Nature and creatures'
    assert pt.group_of('Technic Panels') == 'Technic'
    assert pt.group_of('Gear Parts') == 'Gear'
    assert pt.group_of('Modulex') == 'Duplo and other systems'
    assert pt.group_of('Mechanical') == 'Other'
    assert pt.group_of('Syn Weird Things') == 'Other'
    assert pt.group_of('') == 'Other'
    assert pt.group_of(None) == 'Other'

    data = pt.groups(world)
    other = _find_group(data, 'Other')
    assert [c['name'] for c in other['categories'] if c['id'] in (9006, 9007, 9008)] == [
        'Other', 'Mechanical', 'Syn Weird Things',
    ]


def test_index_has_shelf_and_base_indexes(world):
    with closing(sqlite3.connect(ps.index_path(world))) as db:
        indexes = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {'part_shelf', 'part_base'} <= indexes


@pytest.mark.parametrize('prints', [False, True])
def test_counts_add_up_at_every_level_and_empty_category_is_omitted(world, prints):
    base_total, print_total = _all_parts_count(world)
    data = pt.groups(world, prints=prints)
    assert data['state'] == 'ready'
    assert data['parts'] == base_total
    assert data['prints'] == print_total
    assert data['total'] == data['count'] == (base_total + print_total if prints else base_total)
    assert data['total'] == sum(g['count'] for g in data['groups'])
    assert data['parts'] == sum(g['parts'] for g in data['groups'])
    assert data['prints'] == sum(g['prints'] for g in data['groups'])

    cat_ids = {c['id'] for g in data['groups'] for c in g['categories']}
    assert 9005 not in cat_ids
    assert 9004 in cat_ids

    for g in data['groups']:
        assert g['count'] == (g['parts'] + g['prints'] if prints else g['parts'])
        assert g['parts'] == sum(c['parts'] for c in g['categories'])
        assert g['prints'] == sum(c['prints'] for c in g['categories'])
        assert g['count'] == sum(c['count'] for c in g['categories'])
        for c in g['categories']:
            assert c['count'] == (c['parts'] + c['prints'] if prints else c['parts'])
            detail = pt.category(world, c['key'], prints=prints)
            assert detail['state'] == 'ready'
            assert detail['parts'] == c['parts'] and detail['prints'] == c['prints'] and detail['count'] == c['count']
            if detail['by'] == 'size':
                assert detail['shapes'] == []
                assert sum(s['parts'] for s in detail['sizes']) == c['parts']
                assert sum(s['prints'] for s in detail['sizes']) == c['prints']
                assert sum(s['count'] for s in detail['sizes']) == c['count']
            else:
                assert detail['sizes'] == []


def test_cross_category_print_and_chain_fold_under_base(world):
    bricks = pt.category(world, 'c9001', prints=True)
    plates = pt.category(world, 'c9002', prints=True)
    sizes_b = {s['size']: s for s in bricks['sizes']}
    assert sizes_b['1x2']['parts'] == 1 and sizes_b['1x2']['prints'] == 1
    assert sizes_b['2x4']['parts'] == 2 and sizes_b['2x4']['prints'] == 2
    assert plates['parts'] == 1 and plates['prints'] == 1

    brick_shapes = pt.shapes(world, 'c9001', prints=True, limit=50)
    by_number = {row['number']: row for row in brick_shapes['shapes']}
    assert by_number['99001']['prints'] == 2 and by_number['99001']['print'] is False
    assert by_number['99002']['prints'] == 1 and by_number['99002']['print'] is False
    assert '99007' not in by_number and '99008' not in by_number and '99009' not in by_number


def test_stickers_and_orphan_prints_follow_switch(world):
    off = pt.groups(world, prints=False)
    on = pt.groups(world, prints=True)
    stickers_off = _find_category(off, 9004)
    stickers_on = _find_category(on, 9004)
    assert stickers_off['parts'] == 0 and stickers_off['prints'] == 2 and stickers_off['count'] == 0
    assert stickers_on['parts'] == 0 and stickers_on['prints'] == 2 and stickers_on['count'] == 2

    assert pt.shapes(world, 'c9004', prints=False)['total'] == 0
    st_shapes = pt.shapes(world, 'c9004', prints=True)
    assert st_shapes['total'] == 2 and all(row['print'] is True and row['prints'] == 0 for row in st_shapes['shapes'])

    plate_off = pt.shapes(world, 'c9002', prints=False)
    plate_on = pt.shapes(world, 'c9002', prints=True)
    assert [r['number'] for r in plate_off['shapes']] == ['99020']
    assert [r['number'] for r in plate_on['shapes']] == ['99020', '99021']
    assert [r['print'] for r in plate_on['shapes']] == [False, True]


def test_size_ordering_and_shape_level_with_paging(world):
    bricks_off = pt.category(world, 'c9001', prints=False)
    assert bricks_off['by'] == 'size' and bricks_off['shapes'] == []
    assert [s['size'] for s in bricks_off['sizes']] == ['2x4', '1x2', '1x10', '1x1x2', '']
    assert bricks_off['sizes'][-1]['key'] == 'c9001-none' and bricks_off['sizes'][-1]['parts'] == 3

    accessories = pt.category(world, 'c9003', prints=False)
    assert accessories['by'] == 'shape' and accessories['sizes'] == []
    assert [r['number'] for r in accessories['shapes']] == ['99031', '99030', '99032']

    paged = [r['number'] for offset in range(3) for r in pt.shapes(world, 'c9003', limit=1, offset=offset)['shapes']]
    assert paged == ['99031', '99030', '99032']


@pytest.mark.parametrize('prints', [False, True])
def test_node_keys_round_trip_with_part_search(world, prints):
    data = pt.groups(world, prints=prints)
    for g in data['groups']:
        g_node = pt.node(world, g['key'])
        assert g_node is not None
        assert ps.search(world, '', within=g_node, prints=prints, limit=0)['total'] == g['count']
        for c in g['categories']:
            c_node = pt.node(world, c['key'])
            assert c_node is not None
            assert ps.search(world, '', within=c_node, prints=prints, limit=0)['total'] == c['count']
            detail = pt.category(world, c['key'], prints=prints)
            for s in detail['sizes']:
                s_node = pt.node(world, s['key'])
                assert s_node is not None
                assert ps.search(world, '', within=s_node, prints=prints, limit=0)['total'] == s['count']


def test_states(tmp_path, pair, monkeypatch):
    missing = tmp_path / 'empty' / 'brickwork.db'
    assert pt.groups(missing) == dict(state='no_catalogue', groups=[], total=0, parts=0, prints=0, count=0)
    assert pt.category(missing, 'c9001')['state'] == 'no_catalogue'
    assert pt.shapes(missing, 'c9001') == dict(state='no_catalogue', total=0, shapes=[])
    assert pt.node(missing, 'c9001') is None

    monkeypatch.delenv('BW_READ_ONLY', raising=False)
    assert pt.groups(pair)['state'] == 'preparing' and pt.groups(pair)['groups'] == []
    assert pt.category(pair, 'c9001')['state'] == 'preparing' and pt.category(pair, 'c9001')['sizes'] == []
    assert pt.shapes(pair, 'c9001') == dict(state='preparing', total=0, shapes=[])
    assert pt.node(pair, 'g-bricks') is None

    monkeypatch.setenv('BW_READ_ONLY', '1')
    assert pt.groups(pair)['state'] == 'unavailable' and pt.groups(pair)['groups'] == []
    assert pt.category(pair, 'c9001')['state'] == 'unavailable'
    assert pt.shapes(pair, 'c9001') == dict(state='unavailable', total=0, shapes=[])
    assert pt.node(pair, 'g-bricks') is None


def test_prints_of_retired_circles_and_stickers_stand_in_own_category(tmp_path):
    dump = _dump()
    dump['parts'].extend([
        ['99200', 'Syn Retired Brick 2 x 4', 9001, 'Plastic'],
        ['99201', 'Syn Print Of Retired', 9002, 'Plastic'],
        ['99202', 'Syn Print Of Print Of Retired', 9003, 'Plastic'],
        ['99203', 'Syn Circle Print A 1 x 2', 9001, 'Plastic'],
        ['99204', 'Syn Circle Print B 1 x 2', 9002, 'Plastic'],
        ['99205', 'Syn Print Of Sticker', 9003, 'Plastic'],
    ])
    dump['part_relationships'].extend([
        ['P', '99201', '99200'],
        ['P', '99202', '99201'],
        ['P', '99203', '99204'],
        ['P', '99204', '99203'],
        ['P', '99205', '99040'],
    ])
    pair_path = make_pair(tmp_path, extra_dump=dump)
    catalogue = tmp_path / 'catalogue.db'
    with closing(sqlite3.connect(catalogue)) as db, db:
        db.execute("UPDATE item SET retired_at='2026-01-01' WHERE born_namespace='parts' AND born_key='99200'")
    index_file = ps.index_path(pair_path)
    ps.build(catalogue, index_file)

    with closing(sqlite3.connect(index_file)) as db:
        rows = {
            r[0]: r[1:]
            for r in db.execute('SELECT number, item_id, category_id, variant, base_item_id, shelf_category_id FROM part')
        }
        assert '99200' not in rows
        for number in ('99201', '99202', '99203', '99204', '99205'):
            _item_id, cat_id, variant, base_id, shelf_cat_id = rows[number]
            assert variant == 1, number
            assert base_id is None, number
            assert shelf_cat_id == cat_id, number
        all_ids = {r[0] for r in db.execute('SELECT item_id FROM part')}
        base_ids = {r[0] for r in db.execute('SELECT item_id FROM part WHERE variant=0')}
        children_of = {}
        for item_id, base_id in db.execute('SELECT item_id, base_item_id FROM part WHERE variant=1 AND base_item_id IS NOT NULL'):
            children_of.setdefault(base_id, []).append(item_id)

    for prints in (False, True):
        data = pt.groups(pair_path, prints=prints)
        assert data['state'] == 'ready'
        assert data['total'] == data['count'] == sum(g['count'] for g in data['groups'])
        assert data['parts'] == sum(g['parts'] for g in data['groups'])
        assert data['prints'] == sum(g['prints'] for g in data['groups'])
        reached = []
        for g in data['groups']:
            assert g['parts'] == sum(c['parts'] for c in g['categories'])
            assert g['prints'] == sum(c['prints'] for c in g['categories'])
            assert g['count'] == sum(c['count'] for c in g['categories'])
            for c in g['categories']:
                detail = pt.category(pair_path, c['key'], prints=prints)
                assert detail['parts'] == c['parts'] and detail['prints'] == c['prints'] and detail['count'] == c['count']
                if detail['by'] == 'size':
                    assert sum(s['parts'] for s in detail['sizes']) == c['parts']
                    assert sum(s['prints'] for s in detail['sizes']) == c['prints']
                    assert sum(s['count'] for s in detail['sizes']) == c['count']
                    leaves = detail['sizes']
                else:
                    leaves = [c]
                for leaf in leaves:
                    listed, offset = [], 0
                    while True:
                        page = pt.shapes(pair_path, leaf['key'], prints=prints, limit=2, offset=offset)
                        listed.extend(page['shapes'])
                        if not page['shapes']:
                            break
                        offset += len(page['shapes'])
                    assert len(listed) == page['total']
                    extra = sum(row['prints'] for row in listed) if prints else 0
                    assert len(listed) + extra == leaf['count'], (prints, leaf['key'])
                    for row in listed:
                        reached.append(row['item_id'])
                        if prints:
                            kids = children_of.get(row['item_id'], [])
                            assert len(kids) == row['prints']
                            reached.extend(kids)
        expected = all_ids if prints else base_ids
        assert len(reached) == len(expected) and set(reached) == expected


def test_bad_keys(world):
    bad = [None, '', 'bad', 'g-', 'g-unknown', 'g-bricks-extra', 'c', 'c01', 'c-1', 'cabc', 'c9001-', 'c01-2x4',
           'c999999', 'c99999999999999999999', 'c99999999999999999999-2x4', 'c9001-9x9', 'c9009-none', 'c9005']
    present_groups = {g['key'] for g in pt.groups(world)['groups']}
    for candidate in ('g-tiles', 'g-gear', 'g-duplo-and-other-systems'):
        if candidate not in present_groups:
            bad.append(candidate)
    for key in bad:
        assert pt.node(world, key) is None, key
        assert pt.shapes(world, key) == dict(state='ready', total=0, shapes=[]), key
        assert pt.category(world, key) is None, key
    assert pt.category(world, 'g-bricks') is None
    assert pt.category(world, 'c9001-2x4') is None
