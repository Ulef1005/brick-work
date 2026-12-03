"""Characterisation of `add.search` listings (empty query, size query) and of the picture choice in `add.decorate_rows` (P049, #1018)."""
import json

from brickwork.core import add
from tests.app4 import coll, pair, world  # noqa: F401 (fixtures)


def _listing(db, kind, query, sort):
    result = add.search(db, kind, query, sort)
    return [r['number'] for r in result['items']], result['count']


def test_the_empty_query_and_a_size_query_list_in_both_sorts(world, coll):
    db = coll.db
    parts = ['003402', '2071pr0001', '3001', '3023', '3626apr0001', '3901', '970c03', '970c22', '973c27h01', 'dupupn0105c01', 'dupupn0123', 'dupupn0123a', 'dupupn0123b']
    by_name = ['3001', '2071pr0001', 'dupupn0123a', 'dupupn0123', 'dupupn0105c01', '3901', '970c03', '970c22', '3626apr0001', '3023', '003402', 'dupupn0123b', '973c27h01']
    assert _listing(db, 'part', '', 'number') == (parts, 13) and _listing(db, 'part', '', 'name') == (by_name, 13)      # the local part x999 is not listed
    assert _listing(db, 'set', '', 'number') == (['1000-1', '1000-2', '2070-1'], 3)
    assert _listing(db, 'set', '', 'name') == (['2070-1', '1000-2', '1000-1'], 3)
    for query in ('x2', '2x'):
        assert _listing(db, 'part', query, 'number') == (['2071pr0001', '3001', '3023'], 3)
        assert _listing(db, 'part', query, 'name') == (['3001', '2071pr0001', '3023'], 3)
    for sort in ('number', 'name'):
        assert _listing(db, 'part', 'brick 2 x 4', sort) == (['3001'], 1) and _listing(db, 'part', 'plate x2', sort) == (['3023'], 1)
        assert _listing(db, 'gear', '', sort) == (['10018247-1'], 1)


def test_the_best_picture_follows_the_source_order_and_the_colour(world, coll):
    def picture(source, colour, fetched):
        return coll.sql("INSERT INTO picture(item_id,color_id,source,kind,local_path,fetched_at) VALUES(?,?,?,'photo','data/images/x.png',?)",
                        (world.brick, colour, source, fetched)).lastrowid
    dump_any = picture('rebrickable_dump', None, '2026-01-01')
    bricklink_any = picture('bricklink', None, '2026-02-01')
    bricklink_red = picture('bricklink', world.red, '2026-03-01')
    dump_white = picture('rebrickable_dump', world.white, '2026-04-01')
    image = lambda color_id: add.decorate_rows(coll.db, [dict(item_id=world.brick, color_id=color_id)])[0]['image']
    assert (image(world.red), image(None), image(world.white)) == (dump_any, dump_any, dump_white)          # the default order, then the newest of a source
    coll.setting('source_priority', json.dumps({'pictures': {'part': ['bricklink', 'rebrickable_dump']}}))
    assert (image(world.red), image(None), image(world.white)) == (bricklink_red, bricklink_any, bricklink_any)
