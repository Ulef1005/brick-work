"""copy_part_list (issue #1071, P126): the whole dict it returns, and a 0 rather than None for an empty side. Invented data."""
from brickwork.store4 import part_list_read
from tests.test_store4_changes import FIG_A_NEW, V2, world   # noqa: F401  (fixture)
from tests.test_store4_copies import add
from tests.sources4 import unkeyed


def test_copy_part_list_says_everything_for_a_copy_with_a_changed_set_list_and_a_changed_figure_list(world, monkeypatch):
    unkeyed(monkeypatch)                                              # 'bricklink': None below needs no BrickLink key in the environment
    cid = add(world.db)['copy']['id']
    world.redownload(2, V2, [])
    world.redownload(3, FIG_A_NEW)
    own = {'catalogue_digest': 'ea0d29a1e6543b00dee302ad59f71619a4d8fb31ceba87a60dc912a883339b53',
           'choice': {'source': 'rebrickable', 'version': 2}, 'choice_key': 'rebrickable:2', 'copy_id': cid,
           'current_digest': '0a4cd0fae36d74003a61af2f9b6114d358d184e1d239100af1004452c89ff42e', 'differ': 1,
           'fetched_inventory_id': None, 'figure_id': None, 'figure_item_id': None, 'item_id': 10, 'kind': 'changed',
           'needs_key': False, 'pending': None, 'source': 'rebrickable',
           'title': 'Rebrickable changed version 2 of 2 since this copy was built · 1 line differs', 'version': 2}
    figure = {'catalogue_digest': '8024c10286fd54f8cf48eb2c78be312066afec2650972f7e90b79efbc854448f',
              'choice': {'source': 'rebrickable', 'version': 2}, 'choice_key': 'rebrickable:2', 'copy_id': cid,
              'current_digest': '384770021e2de9904a6be2aa89a863f2344d5a67608cb80ecb6b1ed17a9b95dc', 'differ': 3,
              'fetched_inventory_id': None, 'figure_id': 1, 'figure_item_id': 30, 'item_id': 10, 'kind': 'changed',
              'needs_key': False, 'pending': None, 'source': 'rebrickable',
              'title': "Rebrickable changed this figure's list, version 1 of 1 since this copy was built · 3 lines differ", 'version': 1}
    assert part_list_read.copy_part_list(world.db, cid) == {
        'changed': own,
        'choices': {'bricklink': None, 'needs_choice': True, 'preselected': {'source': 'rebrickable', 'version': 2},
                    'rebrickable': [{'is_latest': False, 'label': 'Version 1 of 2', 'of': 2, 'ordinal': 1, 'version': 1},
                                    {'is_latest': True, 'label': 'Version 2 of 2, latest', 'of': 2, 'ordinal': 2, 'version': 2}],
                    'rebrickable_api': None, 'set_item_id': 10},
        'control': True, 'copy_id': cid, 'figure_changes': {1: figure}, 'figures': 2, 'item_id': 10,
        'label': 'Rebrickable · version 2 of 2', 'latest': True, 'lines': 2, 'pending': None,
        'retired': {'lines': 0, 'marked': 0}, 'source': 'rebrickable', 'spare': 1, 'version': 2}


def test_a_copy_with_required_lines_but_no_spare_lines_counts_spare_as_0(world):
    world.redownload(2, [(11, 3, 0, 5), (12, 4, 0, 2)], [])
    plist = part_list_read.copy_part_list(world.db, add(world.db)['copy']['id'])
    assert (plist['lines'], plist['spare']) == (2, 0)


def test_a_copy_with_spare_lines_but_no_required_lines_counts_lines_as_0(world):
    world.redownload(2, [(11, 3, 1, 5), (12, 4, 1, 2)], [])
    plist = part_list_read.copy_part_list(world.db, add(world.db)['copy']['id'])
    assert (plist['lines'], plist['spare']) == (0, 2)


def test_a_copy_whose_set_list_has_no_lines_counts_both_sides_as_0(world):
    world.redownload(2, [], [])
    plist = part_list_read.copy_part_list(world.db, add(world.db)['copy']['id'])
    assert (plist['lines'], plist['spare']) == (0, 0)
