"""The active rail entry of every endpoint the navigation knows, with the view arguments of the dynamic branches (P148 #1087)."""
from types import SimpleNamespace

import pytest

from tests.app4 import app4, client, coll, pair  # noqa: F401

CASES = [
    ('web.bw_admin', {'page': 'appearance'}, None, 'Appearance'),
    ('web.bw_admin', {'page': 'other'}, None, 'Tools & Admin'),
    ('web.bw_admin', None, None, 'Tools & Admin'),
    ('web.bw_planning_order', None, None, 'Order missing parts'),
    ('web.bw_planning_order_file', None, None, 'Order missing parts'),
    ('web.bw_planning', {'screen': 'wishlist'}, None, 'Wishlist'),
    ('web.bw_planning', {'screen': 'prices'}, None, 'Prices'),
    ('web.bw_planning', {'screen': 'complete-sets'}, None, 'Complete sets'),
    ('web.bw_planning', {'screen': 'nonsense'}, None, 'Wishlist'),
    ('web.bw_planning', None, None, 'Wishlist'),
    ('web.bw_collection_wish', None, None, 'Wishlist'),
    ('web.bw_collection_wish_add', None, None, 'Wishlist'),
    ('web.bw_collection', {'kind': 'S'}, None, 'Sets'),
    ('web.bw_collection', {'kind': 'm'}, None, 'Minifigures'),
    ('web.bw_collection', {'kind': 'P'}, None, 'Parts'),
    ('web.bw_collection', {'kind': 'I'}, None, 'Instructions'),
    ('web.bw_collection', {'kind': 'O'}, None, 'Boxes'),
    ('web.bw_collection', {'kind': 'G'}, None, 'Gear'),
    ('web.bw_collection', {'kind': 'B'}, None, 'Books'),
    ('web.bw_collection', {'kind': 'C'}, None, 'Catalogs'),
    ('web.bw_collection', {'kind': 'Z'}, None, 'Sets'),
    ('web.bw_collection', None, 'P', 'Parts'),
    ('web.bw_collection', None, None, 'Sets'),
    ('web.bw_collection_item', {'kind': 'O'}, None, 'Boxes'),
    ('web.bw_collection_item', None, 'M', 'Minifigures'),
    ('web.bw_sets', None, None, 'Sets'),
    ('index.index', None, None, 'Sets'),
    ('web.bw_lot_sorter', None, None, 'Lot Sorter'),
    ('web.bw_collection_lot', None, None, 'Lot Sorter'),
    ('web.bw_lot_sticker', None, None, 'Lot Sorter'),
    ('web.bw_pull_list', None, None, 'Lot Sorter'),
    ('web.bw_pull_confirm', None, None, 'Lot Sorter'),
    ('web.bw_collection_places', None, None, 'Storage'),
    ('web.bw_add', None, None, 'Add'),
    ('web.bw_add_set', None, None, 'Add'),
    ('web.bw_inventory', None, None, 'Part Spotter'),
    ('web.bw_what_is_this', None, None, 'Part Spotter'),
    ('web.bw_parts3d', None, None, '3D parts'),
    ('web.bw_parts3d_one', None, None, '3D parts'),
    ('web.bw_parts3d_searches', None, None, 'Tools & Admin'),
    ('web.bw_parts3d_searches_clear', None, None, 'Tools & Admin'),
    ('web.bw_check_parts', None, None, 'Set Inspector'),
    ('web.bw_check_copy', None, None, 'Set Inspector'),
    ('web.bw_check_write', None, None, 'Set Inspector'),
    ('web.bw_picker', None, None, 'Part Runner'),
    ('web.bw_matcher', None, None, 'Matchmaker'),
    ('web.bw_build_scout', None, None, 'Build Scout'),
    ('web.bw_build_scout_set', None, None, 'Build Scout'),
    ('web.bw_orders', None, None, 'Orders'),
    ('web.bw_orders_import', None, None, 'Orders'),
    ('web.bw_order_detail', None, None, 'Orders'),
    ('web.bw_storages', None, None, 'Storage'),
    ('web.bw_storage_detail', None, None, 'Storage'),
    ('web.bw_sync_hub', None, None, 'Sync'),
    ('web.bw_sync', None, None, 'Sync'),
    ('web.bw_sync_site', None, None, 'Sync'),
    ('web.bw_sync_link', None, None, 'Sync'),
    ('web.bw_sync_plan', None, None, 'Sync'),
    ('web.bw_sync_write', None, None, 'Sync'),
    ('web.bw_import_page', None, None, 'Sync'),
    ('web.bw_import_file', None, None, 'Sync'),
    ('web.bw_import_choose', None, None, 'Sync'),
    ('web.bw_import_preview', None, None, 'Sync'),
    ('web.bw_import_run', None, None, 'Sync'),
    ('web.bw_import_result', None, None, 'Sync'),
    ('web.bw_import_undo_run', None, None, 'Sync'),
    ('web.bw_export_page', None, None, 'Sync'),
    ('web.bw_export_choose', None, None, 'Sync'),
    ('web.bw_export_preview', None, None, 'Sync'),
    ('web.bw_export_result', None, None, 'Sync'),
    ('web.bw_export_file', None, None, 'Sync'),
    ('web.bw_sync_rb_x', None, None, 'Sync'),
    ('web.bw_sync_bs_x', None, None, 'Sync'),
    ('web.bw_sync_bo_x', None, None, 'Sync'),
    ('web.bw_sync_bl_x', None, None, 'Sync'),
    ('web.bw_tools', None, None, 'Tools & Admin'),
    ('other.x', None, None, 'Tools & Admin'),
    (None, None, None, 'Tools & Admin'),
]


@pytest.mark.parametrize('endpoint,view_args,nav_type,expected', CASES)
def test_active_rail_entry(app4, endpoint, view_args, nav_type, expected):
    from flask import g, request
    from brickwork.web.ui import navigation
    with app4.test_request_context('/'):
        request.url_rule = SimpleNamespace(endpoint=endpoint) if endpoint else None
        request.view_args = view_args
        if nav_type:
            g.bw_nav_type = nav_type
        active = [l['title'] for _, links in navigation() for l in links if l['active']]
    assert active == [expected]
