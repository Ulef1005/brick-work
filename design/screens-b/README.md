# Screens, direction B′ Drawer Tag

The approved frames of commission U, built by `../sources/b/b_frames.py` (`build`, `check`), and of commission N (below). One folder per screen, `<theme>-<width>.html` and `.png` (device scale 2). Light and dark: Ulf approved light, one phone and one desktop view per screen, and then, at his request, every frame in dark (the dark round, #512). The dark frames are the light ones with the dark token values, the on-dark lockup and, for catalogue pictures, a light grey tile with the picture multiplied. The other widths are built from them (App Design Standard, review scope).

| Folder | Item | Approved |
|---|---|---|
| `00-components/` | R2-04 components: buttons, focus, tabs, label tape, status, the two Xs, progress per copy, cells, field | round 2 |
| `01-tools-and-admin/` | R2-05 Tools & Admin, with R2-01 the four-tab shell and R2-02 the lockup in the app bar | round 2 |
| `02-settings/` | R2-06 Settings | round 2 |
| `03-find-instructions/` | R2-07 Find instructions (#465) | round 2 |
| `04-sets/` | R3-01 Sets: label tape per storage, the bar per copy (#489), the storage index (#490), Drawers and Ledger | round 3 |
| `05-sets-without-storage/` | R3-01 Sets when no storage is set: no tape, no storage index | round 3 |
| `06-set-inspector/` | R3-02 Set Inspector | round 3 |
| `07-part-runner/` | R3-03 Part Runner | round 3 |
| `08-sets-empty/` | R3-04 Sets, empty | round 3 |
| `09-matchmaker/` | R4-01 Matchmaker: coverage bars, completable first | round 4 |
| `10-build-scout/` | R4-02 Build Scout: coverage bars, list with detail panel | round 4 |
| `11-storage/` | R4-03 Storage: short code first, detail under its label tape | round 4 |
| `12-set-detail/` | R6-02 Set detail: copy bar under the hero, Sell this copy and Value first | round 6 |
| `13-part-spotter/` | R6-05 Part Spotter: panels side by side, colour swatches | round 6 |
| `14-lot-sorter/` | R6-03 Lot Sorter: Set detection, ink score bar, Make a copy sheet | round 6 |
| `15-order-missing-parts/` | R6-01 Order missing parts: missing bars, order list, source choice | round 6 |
| `16-orders/` | R6-04 Orders: Count what arrived, status by shape | round 6 |
| `17-sync-hub/` | N1-01 Workbench · Sync, the hub (#518) | N round 1 |
| `18-rebrickable/` | N1-02 Rebrickable, the page at rest (#519) | N round 1 |
| `19-rebrickable-connect/` | N1-03 Rebrickable step 1, Connect, with the step bar | N round 1 |
| `20-rebrickable-choose-what/` | N1-04 Rebrickable step 2, Choose what, with the Lost Parts rule moved from Settings | N round 1 |
| `21-rebrickable-pick-sets/` | N1-05 Rebrickable step 3, Pick sets | N round 1 |
| `22-rebrickable-preview/` | N1-06 Rebrickable step 4, Preview, with the three-way conflict choice | N round 1 |
| `23-rebrickable-run/` | N1-07 Rebrickable step 5, Run | N round 1 |
| `24-rebrickable-result/` | N1-08 Rebrickable step 6, Result | N round 1 |
| `25-brickset/` | N2-01 Brickset, the page at rest | N round 2 |
| `26-brickset-choose-what/` | N2-02 Brickset, choose what | N round 2 |
| `27-bricklink/` | N2-03 BrickLink, the page at rest | N round 2 |
| `28-bricklink-connect/` | N2-04 BrickLink, connect (IP-bound token) | N round 2 |
| `29-bricklink-choose-what/` | N2-05 BrickLink, choose what | N round 2 |
| `30-bricklink-wanted-file/` | N2-06 BrickLink, wanted list by file | N round 2 |
| `31-brickowl/` | N2-07 Brick Owl, the page at rest | N round 2 |
| `32-brickowl-choose-what/` | N2-08 Brick Owl, choose what | N round 2 |
| `33-brickowl-run/` | N2-09 Brick Owl, run with a daily budget | N round 2 |
| `34-import-export/` | N2-10 Import & export | N round 2 |
| `35-own-export/` | N2-11 The complete export | N round 2 |
| `36-re-import-preview/` | N2-12 Re-import, preview | N round 2 |
| `41-bricklink-pick-lots/` | N2-17 BrickLink, pick orders and lots | N round 2 |
| `42-bricklink-preview/` | N2-18 BrickLink, preview | N round 2 |
| `43-sync-errors/` | N2-19 When a run stops | N round 2 |
| `44-source-chip/` | N2-20 Set detail with the source of a copy: Added via, Last synced from, Checked on Rebrickable (#551, #489); early landing for U, the rest of N round 2 is on `design/sync-n` | N round 2 |
| `45-sets-source-filter/` | N2-21 Sets with the Source filter: Added via and Last synced from (#551) | N round 2 |
| `46-rebrickable-pick-sources/` | N2-22 Rebrickable step 3, Pick sets, the list names as source detail (#531, #551) | N round 2 |
| `47-rebrickable-preview-sources/` | N2-23 Rebrickable step 4, Preview of list names (#531, #551) | N round 2 |
| `48-sets-pulled-copy/` | N2-24 Sets with the label of a pulled copy, "Checked on Rebrickable" (#489); early landing for U | N round 2 |
| `49-storage-select-mode/` | N2-25 Storage, Select mode: a checkbox beside each copy's bar, "2 copies picked" with Move to another storage (#500) | N round 2 |
| `50-404-missing-piece/`, `50-404-drawer/`, `50-404-everywhere/` | System pages: three funny 404 pages (A, B, C) the app rotates, light and dark, 1440 and 390 (#503, Ulf 23.11.) | #503 |
| `51-500-drawer-stuck/` | The 500 page in the drawer tone ("This drawer is stuck") | #503 |
| `52-order-allocation-line/` | Review allocation, an item line on the phone: "6 available · 0 allocated" on its own line below the name and colour | #503 |
| `53-offline/` | The offline page in the drawer tone: "Your drawers are out of reach" with a Try again button (#503) | #503 |
| `54-sync-rate-limit/` | R3-01 A site asks us to wait: the run pauses and goes on by itself | N round 3 |
| `55-sync-budget-used/` | R3-02 The day's budget is used up: what is done, what waits, when the budget is back | N round 3 |
| `56-sync-conflicts-waiting/` | R3-03 Rows that differ on both sides wait for your choice | N round 3 |
| `57-sync-long-run/` | R3-04 A long run: closing the page is safe (restart copy as of round 6) | N round 3 |
| `58-sync-nothing-to-sync/` | R3-05 Nothing to sync: both sides match, what was compared and when | N round 3 |
| `59-wishlist/` | Wishlist, all lists, with the price states (#654) | #654, redrawn to the build |
| `60-wishlist-list/` | One wishlist | #654, redrawn to the build |
| `61-wishlist-empty/` | Wishlist, empty | #654, redrawn to the build |
| `62-wishlist-detail/` | Wishlist set detail (#655) | #655, redrawn to the build |
| `63-edit-set/` | E-01 Edit set, with a rating per copy | N round 5 review |
| `64-edit-wish/` | E-02 Edit wish, with priority | N round 5 review |
| `65-build-scout-idle/` | E-03 Build Scout before a scan | N round 5 review |
| `66-sync-run-busy/` | Preview while the run is applied | N round 4 |
| `67-brickset-pick/` to `69-brickset-result/` | Brickset: pick, preview, result (#520) | N round 4 |
| `70-bricklink-result/` | BrickLink result (#521) | N round 4 |
| `71-brickowl-pick/` to `73-brickowl-result/` | Brick Owl: pick, preview, result (#522) | N round 4 |
| `74-import-choose-file/` to `77-export-result/` | Import and Export: choose and result (#523) | N round 4 |
| `78-stock-added-via/`, `79-wishes-added-via/` | Added via on loose stock and on the wishlist (#551) | N round 5 |
| `80-bricklink-prices-preview/`, `81-bricklink-prices-result/` | BrickLink price guide: preview and result (#521) | N round 5 |
| `82-import-bricklink-xml/` to `86-import-brickwork-csv/` | Import, choose file, for five formats (#523) | N round 5 |
| `87-export-database/` to `92-export-other-formats/` | Export, six kinds (#523, #470) | N round 5 |
| `93-re-import-result/` | Re-import result (#524) | N round 5 |
| `94-rebrickable-run-applying/` | A run while the pull is applied (#685); the greyed Stop is dashed (picture check PC-3) | N round 5, picture check |
| `95-sync-long-run-applying/` | A long run during the sends (#685) | N round 5, copy in round 6 |
| `96-sync-run-interrupted/` | The run after a restart (#685); the states it does not draw are in `../APPROVALS.md` | N rounds 6 to 8 |
| `97-set-3d-hero/` | D3-01 Set page with the 3D model (#1101) | X stage D |
| `98-set-3d-missing-line/` | D3-02 Set page, one missing line tapped (#1101) | X stage D |
| `99-set-3d-states/` | D3-03 Set page, the model's other states (#1101) | X stage D |
| `100-build-film/` | D3-04 The build film and its end card (#1259) | X stage D |
| `101-3d-view/` | D3-05 Full 3D view, Model tab, with the controls (#1101) | X stage D |
| `102-3d-missing-parts/`, `103-3d-missing-line/` | D3-06, D3-07 Missing parts tab, and one line tapped (#1102) | X stage D |
| `104-3d-part/` | D3-08 Tapping a part (#1109) | X stage D |
| `105-3d-building-instructions/` | D3-09 Building instructions tab (#1104) | X stage D |
| `106-3d-view-states/` | D3-10 Full 3D view, the other states, See through, the views and the keys | X stage D |
| `107-check-3d-models/`, `108-jobs-3d-models/` | D3-11, D3-12 Check for 3D models in Tools & Admin, and its Jobs card (#1099) | X stage D |
| `109-set-3d-status/`, `110-set-3d-status-states/` | D4-01, D4-02 Set page, what the model says about the copy, and its other states (#1106, #1107, #1346) | X stage D4 |
| `111-3d-missing-switch/` | D4-03 Missing parts tab with the Missing / Damaged / Both switch (#1108) and Share picture (#1260) | X stage D4 |
| `112-3d-build-until-stuck/` | D4-04 Building instructions at the last step the copy can complete (#1106) | X stage D4 |
| `113-3d-sections/` | D4-05 Model tab with the Sections list and Colour by section (#1107) | X stage D4 |
| `114-3d-model-picker/` | D4-06 Full 3D view, the Model field (#1346) | X stage D4 |
| `115-3d-show-in-the-set/` | D4-07 One part shown at its step (#1262) | X stage D4 |
| `116-3d-view-more-states/` | D4-08 Full 3D view, the other states of `111` to `115` | X stage D4 |
| `117-share-picture/`, `118-share-picture-files/` | D4-09, D4-10 Share picture: button, window and the files (#1260) | X stage D4 |
| `119-matchmaker-show-in-the-set/`, `120-part-show-in-the-set/` | D4-11, D4-12 Show in the set in the Matchmaker and on the part page (#1262) | X stage D4 |
| `121-3d-alternatives/`, `122-3d-alternative-preview/`, `123-3d-stand-in/` | D4-17 to D4-19 Missing parts tab: a part's alternatives from loose stock, the preview, the stand-in (#1103) | X stage D4 |
| `124-3d-stand-ins-states/` | D4-20 Stand-ins, the other states (#1103) | X stage D4 |
| `125-can-i-build-it/`, `126-3d-can-i-build-it/` | D4-21, D4-22 Can I build it? on the set page and in the full 3D view (#1110) | X stage D4 |
| `127-can-i-build-it-states/` | D4-23 Can I build it?, the other states, with Build Scout's panel and the share picture (#1110, #1260) | X stage D4 |
| `128-3d-apart/`, `129-3d-apart-states/` | D4-24, D4-25 The model pulled apart, and its other states (#1263) | X stage D4 |
| `130-set-pictures-3d/`, `131-set-pictures-photo/`, `132-set-pictures-no-photos/`, `133-set-pictures-no-model/`, `134-set-pictures-many/`, `135-set-pictures-states/` | P-01 to P-06 Set page: the row of previews to switch between the 3D model, the set picture and own photos (#1437) | X, #1437 |
| `136-set-missing-colour/`, `137-set-missing-colour-open/`, `138-3d-missing-colour/`, `139-3d-missing-colour-open/`, `140-missing-colour-states/` | C-01 to C-05 Set page and Missing parts tab: the colour the missing pieces are shown in (#1440) | X, #1440 |
| `141-3d-model-missing-off/`, `142-3d-model-missing-on/`, `143-3d-model-rest-in-colour/`, `144-set-rest-in-colour/`, `145-3d-missing-rest-in-colour/`, `146-set-rest-in-colour-open/`, `147-rest-in-colour-states/` | R-01 to R-07 Missing in the full view's Model tab, and the rest of the model pale or in colour (#1449) | X, #1449 |
| `249-3d-parts/`, `250-3d-parts-results/`, `251-3d-parts-tree/`, `252-3d-parts-one/`, `253-3d-parts-search-states/`, `254-3d-parts-one-states/` | Workbench · 3D parts: the start page, results, the tree, one part in 3D with its colours, and the other states of the search and of one part (#1969) | X, #1969 |
| `255-instruction-folder/`, `256-instruction-folder-states/`, `257-set-booklets-from-folder/` | The user's own folder of instruction files: the list with suggestions, its other states, and the booklets on a set's page (#1458) | X, #1458 |
| `258-scan-before-first/`, `259-scan-list/`, `260-scan-finds-nothing/`, `261-scan-camera/` | Add · Scan: before the first barcode, the list of scanned sets, a barcode without a set, and the camera (#8) | X, #8 |
| `262-views-on-sets/`, `263-saving-a-view/`, `264-view-filters-and-empty/` | Sets: saved views, saving one, and a view's filters and empty state (#545) | X, #545 |

Commission N (Sync and files, #517) adds `17` to `24` (round 1), built by `../sources/n/n_frames.py` (`build`, `check`, `narrow`), which imports `b_frames.py`, and `25` to `36` and `41` to `48` (round 2: Brickset, BrickLink, Brick Owl, Import & export, the complete export, the source of a row and the list names as its detail, #551 and #531, and the label of a pulled copy, #489; `37` to `40` were the first form of the list names, as tags on the copy, replaced by `44` to `47` on 2026-11-20), built by `../sources/n/n2_frames.py` (same commands, default folder `screens-b`); its review artifact is https://claude.ai/artifact/1sWRRsfiYxkEgHXxKxrsUn. Round 1 also changed approved frames: Sync is the last Workbench entry in `06`, `07`, `09`, `10`, `11`, `13`, `14` and `16` (C-01), Tools & Admin drops Collection sync (C-02, `01`) and Settings points to Sync (C-03, `02`). Its new components NC-01 to NC-06 (step bar, radio row, select field, filter chip, three-way choice, info box) are drawn inside the frames; `BUILD-NOTES.md` describes them.

Commission X stage D (3D set models, #1097) adds `97` to `108`, built by `../sources/x/x_frames.py` (`build`, `check`, `narrow`), which imports `b_frames.py`; its review artifact is https://claude.ai/artifact/XzymnsKstFcFrEoEmbS5hd. Stage D4 adds `109` to `120`, built by `../sources/x/x2_frames.py`, and `121` to `129`, built by `../sources/x/x3_frames.py` (same commands); its review artifact is https://claude.ai/artifact/CCC3HDehd6x8GcPATyaGba. #1437 adds `130` to `135`, built by `../sources/x/x4_frames.py`; its review artifact is https://claude.ai/artifact/BAE4Bu6et618uwQqLFBL3Q. The photos in `photos/` are stand-ins for a user's own photos: an invented castle of plain bricks, rendered by `../sources/x/photo_shots.py`. #1440 adds `136` to `140`, built by `../sources/x/x5_frames.py`; its review artifact is https://claude.ai/artifact/5o2HRr9EGva58zsWHigFWB. #1449 adds `141` to `147`, built by `../sources/x/x6_frames.py`; its review artifact is https://claude.ai/artifact/Tz5myjRp9DaRFjLNKDHBFQ. The model pictures in `model-6085-1/` are made by `../sources/x/model_shots.py` from a converted model file that is not in this repo. Model: Stefan Frenz, [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/), [LDraw Official Model Repository](https://library.ldraw.org/media/omr_models/1619/6085-1.mpd), converted and rendered; parts: [LDraw.org](https://www.ldraw.org/).

Frames `249` to `254` (3D parts, #1969) are built by `../sources/x/x30_frames.py` (`build`, `check`); the review artifact is https://claude.ai/artifact/H9io5LpwcqsxijAAzfDpvR. Their part pictures lie in `parts-1969/`: Brick Work drew them with `../sources/x/ldraw_parts.py` from the LDraw.org Parts Library (CC BY 4.0, see `../../not-mit/NOTICE.md`).

These frames replace the earlier v1.3 frames screen by screen as each is approved; for a screen without a frame of its own, the record is its row in `BUILD-NOTES.md`, then the built app with its approved baselines in `../screens/approval/baselines/`. Set pictures are empty white tiles with their alt text, because this public repo carries no catalogue pictures; the review showed the real pictures (https://claude.ai/artifact/FX8PAj3J9cgVkY42oPGc8a, version 3).
