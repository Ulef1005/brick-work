"""Characterisation of the two fetch loaders: one recorded reply each, the whole LoadResult and the rows it writes, as literals."""
from contextlib import closing

from brickwork.store4 import bricklink_subsets as bs, rebrickable_api as ra
from brickwork.store4.audit import Events
from brickwork.store4.connect import connect
from tests.store4_fixtures import pair
from tests.test_store4_bricklink_subsets import entry, opened, reply
from tests.test_store4_rebrickable_api import Fake, SET, figure, part

BL_SET = 10
HEADERS = {'Authorization': 'key test-key', 'Accept': 'application/json'}


def rows(db, sql):
    return [tuple(r) for r in db.execute(sql)]


def written(db):
    """The rows a load leaves, without timestamps and payload text."""
    return {
        'fetched_inventory': rows(db, 'SELECT id, item_id, source, seq, is_latest, part_lines, figure_lines, digest FROM main.fetched_inventory ORDER BY id'),
        'parts': rows(db, 'SELECT fetched_inventory_id, item_id, color_id, is_spare, quantity FROM main.fetched_inventory_part ORDER BY 1, 2, 3, 4'),
        'figures': rows(db, 'SELECT fetched_inventory_id, item_id, quantity FROM main.fetched_inventory_figure ORDER BY 1, 2'),
        'source_record': rows(db, 'SELECT id, source, kind, key FROM main.source_record ORDER BY id'),
        'event': rows(db, 'SELECT entity_kind, entity_id, field FROM main.event ORDER BY id'),
    }


def test_bricklink_subsets_load_is_characterised(tmp_path):
    item = ("INSERT INTO item(id, kind, kind_source, name, name_key, size_key, year, num_parts, category_id, born_provider, born_namespace,"
            " born_key, build_id, digest) VALUES(21, 'part', 'namespace', 'Tech figure', 'tech figure', '', 1993, 1, 14, 'rebrickable', 'parts', 'techfig', 1, 'd21')")
    link = ("INSERT INTO item_link(item_id, color_id, provider, provider_kind, provider_key, status, method, origin, evidence_digest, build_id)"
            " VALUES(21, NULL, 'bricklink', 'P', 'figpart', 'matched', 'external_ids', 'shipped', 'e', 2)")
    body = reply(entry('3023', 5, 4, 1), entry('3626', 999, 2), entry('312.3stk01', 5, 2, name='Sheet'), entry('figpart', None, 3, type='MINIFIG'),
                 entry('cas001', None, 2, 1, type='MINIFIG'), entry('3023', 11, 1, 1), entry('zz-9', 5, 1, 1, is_alternate=True))
    with opened(tmp_path, item, link) as db:
        r = bs.load_subsets(db, BL_SET, '6081-1', body, events=Events(db, 'api', 'tester'))
        assert r.as_dict() == {
            'fetched_id': 1, 'seq': 1, 'digest': '36eb8286e239376d1ab3043bf083eabba0eca67d71d9d3de76aa982bdcf42d46',
            'required_lines': 3, 'spare_lines': 2, 'figure_lines': 2, 'required_total': 7, 'spare_total': 2, 'figure_total': 4,
            'local_items_created': {'part': 1, 'minifigure': 0}, 'local_items_reused': {'part': 0, 'minifigure': 0},
            'local_colours_created': 1, 'ambiguous_by_context': 0, 'ambiguous_made_local': 1, 'skipped': {'alternate': 1},
            'figure_extras_dropped': 1, 'bl_digest': '1c2b2a26d239901354966e75f7cb93813389da0ff45292ca0482680cd99457c9',
            'bl_digest_matches': False, 'matches_version': None}
        assert written(db) == {
            'fetched_inventory': [(1, 10, 'bricklink', 1, 1, 6, 1, '36eb8286e239376d1ab3043bf083eabba0eca67d71d9d3de76aa982bdcf42d46')],
            'parts': [(1, 11, 3, 0, 3), (1, 11, 3, 1, 1), (1, 11, 4, 1, 1), (1, 16, 1000000000, 0, 2), (1, 21, 1, 0, 3), (1, 1000000000, 3, 0, 2)],
            'figures': [(1, 20, 1)],
            'source_record': [(1, 'bricklink', 'subsets', '6081-1')],
            'event': [('item', '1000000000', 'created'), ('item_link', '3', 'created'), ('item_link', '4', 'created'),
                      ('item_link', '5', 'created'), ('color', '1000000000', 'created'), ('fetched_inventory', '1', 'created')]}


def test_rebrickable_set_load_is_characterised(tmp_path):
    col, cat = pair(tmp_path)
    http = Fake(set_parts=[part('3023', 4, 2), part('newpart', 4, 3, name='A New Part'), part('3626', 0, 1, spare=True), part('3023', 4, 1)],
                minifigs=[figure('fig-new', 2, 'New Fig'), figure('fig-two')],
                figure_parts={'fig-new': [part('3626', 0, 1), part('newpart', 0, 2)], 'fig-two': [part('3023', 4, 1)]})
    with closing(connect(col, cat)) as db:
        db.commit()
        replies = ra.fetch_set_replies(SET, http=http, catalogue_has_figure=ra.catalogue_figure_check(db), headers=HEADERS)
        r = ra.load_rebrickable_set(db, SET, replies, events=Events(db, 'api', 'tester'))
        assert r.as_dict() == {
            'set_item_id': 1000000000, 'fetched_id': 1, 'seq': 1, 'digest': 'b2a0280a27fa64ec9fc1744c79bb539b787cc9809c8540a48b2ec0210d196329',
            'provider_version': None, 'part_lines': 2, 'spare_lines': 1, 'part_total': 6, 'spare_total': 1, 'figure_lines': 2,
            'figure_total': 3, 'duplicates_summed': 1,
            'figure_lists': [
                {'fig_num': 'fig-new', 'item_id': 1000000002, 'fetched_id': 2, 'seq': 1, 'part_lines': 2, 'matches_version': None,
                 'digest': '3519fb6ccceb350389b05c32ef97c92a4ec9f94441d3d21d2fc015af7f6c1a9c'},
                {'fig_num': 'fig-two', 'item_id': 1000000003, 'fetched_id': 3, 'seq': 1, 'part_lines': 1, 'matches_version': None,
                 'digest': '270bb52ecbf6e8249254f118756811737efc30c7b2dffc33f5cf306cfb446917'}],
            'local_items_created': {'set': 1, 'part': 1, 'minifigure': 2}, 'local_items_reused': {'set': 0, 'part': 0, 'minifigure': 0},
            'items_projected': 2, 'colours_projected': 2, 'calls': 5, 'matches_version': None}
        assert written(db) == {
            'fetched_inventory': [(1, 1000000000, 'rebrickable_api', 1, 1, 3, 2, 'b2a0280a27fa64ec9fc1744c79bb539b787cc9809c8540a48b2ec0210d196329'),
                                  (2, 1000000002, 'rebrickable_api', 1, 1, 2, 0, '3519fb6ccceb350389b05c32ef97c92a4ec9f94441d3d21d2fc015af7f6c1a9c'),
                                  (3, 1000000003, 'rebrickable_api', 1, 1, 1, 0, '270bb52ecbf6e8249254f118756811737efc30c7b2dffc33f5cf306cfb446917')],
            'parts': [(1, 11, 3, 0, 3), (1, 16, 4, 1, 1), (1, 1000000001, 3, 0, 3), (2, 16, 4, 0, 1), (2, 1000000001, 4, 0, 2), (3, 11, 3, 0, 1)],
            'figures': [(1, 1000000002, 2), (1, 1000000003, 1)],
            'source_record': [(1, 'rebrickable', 'set', 'NEW-1'), (2, 'rebrickable', 'set_parts', 'NEW-1'), (3, 'rebrickable', 'set_minifigs', 'NEW-1'),
                              (4, 'rebrickable', 'minifig_parts', 'fig-new'), (5, 'rebrickable', 'minifig_parts', 'fig-two')],
            'event': [('item', '1000000000', 'created'), ('item', '1000000001', 'created'), ('item', '1000000002', 'created'),
                      ('item', '1000000003', 'created'), ('fetched_inventory', '1', 'created'), ('fetched_inventory', '2', 'created'),
                      ('fetched_inventory', '3', 'created')]}
