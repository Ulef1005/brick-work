"""Which browser screens run on the 4.0 store (M.8a, issue #110).

From M.8a the app opens only a 4.0 collection. Screens are ported piece by piece (M.8b to M.8j); until a screen is ported it
answers 503 with a plain page instead of a database error. A piece lists its endpoints in `PORTED` when its tests are green on 4.0
fixtures; the quarantine list (`tests/quarantine.py`) shrinks in the same commit."""
from flask import render_template, request

# Endpoints that need no ported module: the install files and the login page.
PORTED = {'web.web_manifest', 'web.shell_worker'}
# M.8b: the collection's read side. The jump search is a read.
PORTED |= {'index.index', 'web.bw_sets', 'web.bw_collection', 'web.bw_collection_item', 'web.bw_collection_item_by_number',
           'web.bw_collection_wishes', 'web.bw_collection_wish', 'web.bw_collection_lot', 'web.bw_collection_places', 'web.bw_collection_jump', 'web.bw_item_supersets'}
# M.8c: Add (search, review, confirm, undo) and the progress of the jobs it queues.
PORTED |= {'web.bw_add', 'web.bw_add_search', 'web.bw_add_review', 'web.bw_add_confirm', 'web.bw_add_undo', 'web.bw_add_job', 'web.bw_add_retry'}
PORTED |= {'web.bw_lot_sticker', 'web.bw_lot_sticker_write', 'web.bw_lot_sticker_undo'}   # #201: the sticker chooser of a lot's part line and its writes
PORTED |= {'web.bw_pull_list', 'web.bw_pull_confirm', 'web.bw_pull_found', 'web.bw_pull_make_copy', 'web.bw_pull_undo'}   # #202: the pull list of a set for a lot, its counters, Make it a copy and Undo
PORTED |= {'web.bw_add_picture'}                                     # #217: the Add review's picture, fetched when shown
# M.10 B: merge, unmerge and the preferred link, from the item page.
PORTED |= {'web.bw_item_merge', 'web.bw_item_identity', 'web.bw_item_change_variant'}   # + #151: change variant
# M.8d: Set Inspector (chooser, copy, figure line; each with its write), the collection's writes (save, archive, Undo, photo, caption, lot,
# wish) and the media handlers for own photos, pictures and instruction PDFs.
PORTED |= {'web.bw_check_parts', 'web.bw_check_copy', 'web.bw_check_figure', 'web.bw_check_write', 'web.bw_check_figure_write',
           'web.bw_collection_write', 'web.bw_image', 'web.bw_instruction_download'}
# M.8e: the Workbench (Part Runner, Matchmaker, Found it, booklets, Take and Give, Undo), Storage with its history, Part Spotter (the page, its
# save and Undo; the photo recognition behind it is Identify, M.8h) and the printable lists and their CSV.
PORTED |= {'web.bw_lot_sorter', 'web.bw_picker', 'web.bw_matcher', 'web.bw_workbench_save', 'web.bw_storages', 'web.bw_storage_action',
           'web.bw_inventory', 'web.bw_inventory_save', 'web.bw_inventory_undo', 'web.bw_inventory_lookup', 'web.bw_list_print', 'web.bw_list_csv'}
# #9: Build Scout (the list, a set, Build it, Add to wishlist, Undo, the missing-parts XML).
PORTED |= {'web.bw_build_scout', 'web.bw_build_scout_set', 'web.bw_build_scout_write', 'web.bw_build_scout_undo', 'web.bw_build_scout_xml'}
# M.8f: the Prices screen (shell, records, details, the price refresh behind its Update buttons and the item page's).
PORTED |= {'web.bw_planning', 'web.bw_prices_records', 'web.bw_prices_details', 'web.bw_planning_write'}
# M.8g: the Wishlist and Complete sets screens (they share `web.bw_planning`) with their writes (pin, repair settings, export, Undo) and the
# wishlist management and exports.
PORTED |= {'web.bw_wishlists_write', 'web.bw_wishlists_export'}
# #225: Order missing parts (a page under Complete sets and its XML download, both reads).
PORTED |= {'web.bw_planning_order', 'web.bw_planning_order_file', 'web.bw_planning_order_pab_file'}   # #54: the Pick a Brick file
# M.8h: Orders (import, review, count, allocate, reconcile, the short list, the CSV export) and Identify (the photo recognition of Part Spotter
# and What is this?; Add's photo mode runs through Add's own endpoints).
PORTED |= {'web.bw_orders', 'web.bw_orders_import', 'web.bw_order', 'web.bw_orders_action', 'web.bw_order_short', 'web.bw_orders_export', 'web.bw_inventory_detect',
           'web.bw_what_is_this'}
# M.8i: Tools & Admin (the hub, Catalogues & keys, Jobs, Bulk refresh, Statistics, Values, Database, Settings, Appearance, About, Identify
# history, Instruction files, Unresolved items), API tokens and the database export.
PORTED |= {'web.bw_tools', 'web.bw_admin', 'web.bw_admin_write', 'web.bw_tokens', 'web.bw_tokens_write', 'web.bw_export', 'web.bw_catalogue_job', 'web.bw_migration_file'}
# M.8j: Collection sync (sources, link, pull and send plans, their writes) and Import from BrickTracker (upload, plan, apply, Undo).
PORTED |= {'web.bw_sync', 'web.bw_sync_hub', 'web.bw_sync_site', 'web.bw_sync_link', 'web.bw_sync_plan', 'web.bw_sync_write', 'web.bw_import_legacy', 'web.bw_import_upload',
           'web.bw_import_plan', 'web.bw_import_apply', 'web.bw_import_undo'}
# #523: the Import page.
PORTED |= {'web.bw_import_page', 'web.bw_import_file', 'web.bw_import_choose', 'web.bw_import_preview', 'web.bw_import_run', 'web.bw_import_result', 'web.bw_import_undo_run'}
# #523 slice 2: the Export page (its five screens are reads; a download writes only its receipt, #518).
PORTED |= {'web.bw_export_page', 'web.bw_export_go', 'web.bw_export_choose', 'web.bw_export_preview', 'web.bw_export_result', 'web.bw_export_file'}
# #519, #520, #522: the Rebrickable, Brickset and Brick Owl pages' steps (connect and its key, choose what, pick, preview, apply, result, undo, start, retry).
PORTED |= {f'web.bw_sync_{site}_{step}' for site in ('rb', 'bs', 'bo') for step in ('connect', 'key', 'choose', 'choose_save', 'start', 'pick', 'pick_save', 'preview',
                                                                          'apply', 'result', 'undo', 'retry', 'progress', 'stop')}
# #521: the BrickLink page's steps (its own module, the same step names; no retry, nothing is sent).
PORTED |= {f'web.bw_sync_bl_{step}' for step in ('site', 'connect', 'key', 'choose', 'choose_save', 'start', 'pick', 'pick_save', 'preview', 'apply', 'result', 'undo', 'wanted', 'wanted_file')}
# M.10 A: the copy page's Part list (the Switch sheet's body; its writes are `web.bw_collection_write`).
PORTED |= {'web.bw_copy_part_list', 'web.bw_add_picture_known'}
# M.12: onboarding step 1, the first-run page's catalogue button.
PORTED |= {'web.bw_first_run_catalogue'}
# #83 (milestone A): the first-run flow on its own page, and skipping a step for now.
PORTED |= {'web.bw_get_started', 'web.bw_get_started_write', 'web.bw_get_started_collection', 'web.bw_get_started_guide'}
# #57: the insurance report (the page, its print view and its CSV).
PORTED |= {'web.bw_insurance_report', 'web.bw_insurance_csv'}
PORTED |= {'web.bw_guess_picture', 'web.bw_guess_picture_fetch'}      # #459: the cached pictures of the guesses on Unresolved items, and the fetch behind a card
PORTED |= {'web.bw_instruction_find', 'web.bw_instruction_find_write', 'web.bw_instruction_status', 'web.bw_instruction_added'}
PIECE = 'M.11'


def holding(what=None, piece=None):
    response = render_template('web/toni/web/ported_hold.html', piece=piece or PIECE, what=what or request.path)
    return response, 503


def install(app):
    @app.before_request
    def hold_unported_screens():
        endpoint = request.endpoint
        if endpoint is None or endpoint in PORTED:
            return None
        if not (endpoint.startswith('web.') or endpoint == 'index.index'):
            return None
        from .auth import LoginManager
        if not LoginManager.is_authenticated():
            return None                                   # the screen's own login redirect comes first
        return holding()

PORTED |= {'web.bw_storage_labels'}
# #1101 slice 1: the 3D model file of a set, served to the set page's viewer (brickwork/web/model_views.py)
PORTED |= {'web.bw_model_file', 'web.bw_model_copy_state'}   # + slice 4: the selected copy's state in that model
PORTED |= {'web.bw_model_buildable_state'}   # #1486: a set's state against all loose stock, for Can I build it?
PORTED |= {'web.bw_copy_share_card'}   # #1675: a copy's share card for the Share picture button (model_views.py)
PORTED |= {'web.bw_set_share_card'}   # #1675: a set's buildability share card for the Share picture button (model_views.py)
PORTED |= {'web.bw_model_full_view'}   # #1101 slice 5: the full 3D view of a set's model
PORTED |= {'web.bw_model_part'}   # #1109: the part a tap on a 3D instance names
PORTED |= {'web.bw_model_still_save', 'web.bw_model_still'}   # #1488 slice 1: a set model's still picture (POST it, GET it)
PORTED |= {'web.bw_model_convert_again'}   # #1633: Convert again on a set page whose conversion was cancelled
PORTED |= {'web.bw_model_look_up'}   # #1979: look up the 3D model of a set nobody owns, on a tap (POST)
PORTED |= {'web.bw_model_stand_in'}   # #1560 slice 2: the Missing parts tab's take and give-back (POST)
PORTED |= {'web.bw_model_own_read', 'web.bw_model_own_add', 'web.bw_model_own_edit', 'web.bw_model_own_remove', 'web.bw_model_own_undo'}   # #1865: a set's own models
PORTED |= {'web.bw_model_site_load'}   # #1974: load a build of Back of the Box Builds onto a set
# #1874: the Add screens of a custom set: the page, its two checks, the write and its Undo (custom_set_views.py).
PORTED |= {'web.bw_custom_set', 'web.bw_custom_set_details', 'web.bw_custom_set_parts', 'web.bw_custom_set_add', 'web.bw_custom_set_undo'}
# #1877: the New version page of a custom set: the page, the comparison and the import (custom_version_views.py).
PORTED |= {'web.bw_custom_version', 'web.bw_custom_version_compare', 'web.bw_custom_version_import'}
# #1458: the writes of the instruction folder: scan, assign, assign the suggested, ignore and stop ignoring (instruction_folder_views.py).
PORTED |= {'web.bw_instruction_folder_scan', 'web.bw_instruction_folder_assign', 'web.bw_instruction_folder_assign_suggested',
           'web.bw_instruction_folder_ignore', 'web.bw_instruction_folder_stop_ignoring',
           'web.bw_instruction_folder_state', 'web.bw_instruction_folder_files', 'web.bw_instruction_folder_sets'}
PORTED |= {'web.bw_parts3d', 'web.bw_parts3d_one', 'web.bw_parts3d_shape', 'web.bw_parts3d_file',
           'web.bw_parts3d_missed', 'web.bw_parts3d_searches', 'web.bw_parts3d_searches_clear'}   # #1969: the page "3D parts": search and tree (part_views.py)
# #2017: the saved views' writes (create, rename, change, delete, restore, undo) and the view's CSV (saved_view_views.py).
PORTED |= {'web.bw_saved_view_action', 'web.bw_saved_view_export'}
# #2039: "Sign-in and devices", the set-up of the second factor and "Confirm it is you" (second_factor_views.py).
PORTED |= {'web.bw_sign_in', 'web.bw_sign_in_change', 'web.bw_second_factor_start', 'web.bw_second_factor_set_up',
           'web.bw_second_factor_turn_on', 'web.bw_sign_out_everywhere', 'web.bw_confirm', 'web.bw_confirm_check'}

from . import model_views  # noqa: E402,F401 — the 3D model file of a set (#1101 slice 1)
from . import custom_set_views  # noqa: E402,F401 — the Add screens of a custom set (#1874)
from . import custom_version_views  # noqa: E402,F401 — the New version page of a custom set (#1877)
from . import instruction_folder_views  # noqa: E402,F401 — the writes of the instruction folder (#1458)
from . import part_views  # noqa: E402,F401 — the page "3D parts" (#1969)
from . import second_factor_views  # noqa: E402,F401 — the second factor in the browser (#2039)
