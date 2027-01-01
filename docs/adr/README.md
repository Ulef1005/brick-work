# Architecture Decision Records

One file per decision that binds future work: the API contract, the data model, licence, scope, a dependency or a security rule. UI details and bug fixes do not get an ADR.

- **Write one** when a decision issue (label `decision`) is answered: copy [`0000-template.md`](0000-template.md) to `NNNN-kebab-title.md` with the next number, link the issue, then close the issue with a link to the ADR.
- **Never edit an accepted ADR's decision.** To change it, write a new ADR and set the old one's status to "superseded by NNNN".

| # | Decision | Status | Date |
|---|---|---|---|
| [0001](0001-standalone-app.md) | Standalone app | accepted | 2026-10-15 |
| [0002](0002-one-name.md) | One name: brickwork | accepted | 2026-10-15 |
| [0003](0003-api-authentication.md) | API v1 authentication | accepted | 2026-10-15 |
| [0004](0004-api-writes-and-audit.md) | API v1 writes and audit | accepted | 2026-10-15 |
| [0005](0005-source-keys-stored-encrypted.md) | Source keys stored encrypted in the app | accepted | 2026-10-15 |
| [0006](0006-api-scope-and-conventions.md) | API v1 scope and conventions | accepted | 2026-10-15 |
| [0007](0007-mcp-thin-layer.md) | MCP is a thin layer over the API | accepted | 2026-10-15 |
| [0008](0008-legacy-removed.md) | Legacy screens and stores removed | accepted | 2026-10-15 |
| [0009](0009-login-on-every-page.md) | With a password set, every web page requires login | accepted | 2026-10-16 |
| [0010](0010-import-progress-polls.md) | Live import progress polls over HTTP | accepted | 2026-10-16 |
| [0011](0011-part-list-rule.md) | Part-list rule | accepted | 2026-10-15 |
| [0012](0012-licence-mit.md) | Licence: MIT | accepted | 2026-10-16 |
| [0013](0013-item-detail-pages.md) | Item detail pages | accepted | 2026-10-16 |
| [0014](0014-github-canonical.md) | GitHub is the canonical repository, starting from a snapshot | accepted | 2026-10-18 |
| [0015](0015-post-go-live-plan-on-github.md) | The post-go-live plan lives in GitHub milestones | accepted | 2026-10-22 |
| [0016](0016-data-model-4.md) | Data model 4.0: Brick Work ids, a catalogue from the Rebrickable dump, one migration | accepted | 2026-10-23 |
| [0017](0017-api-v2.md) | API v2: v1's resources with the 4.0 identity, an MCP that takes numbers | accepted | 2026-10-27 |
| [0018](0018-schema-cutover.md) | A schema cutover: one pinned catalogue, a rehearsal from a prod backup, the clients in the window | accepted | 2026-10-28 |
| [0019](0019-first-run-flow.md) | The first run is one resumable flow; a step is done only when its data says so | accepted | 2026-11-03 |
| [0020](0020-bulk-actions-as-batches.md) | A bulk action is one batch that interactive work overtakes, tagged in the job payload | accepted | 2026-11-03 |
| [0021](0021-bricklink-only-order-items.md) | An order line for an item only BrickLink has becomes a local BrickLink-born item from the loaded BrickLink list | accepted | 2026-11-04 |
| [0022](0022-design-roll-out.md) | Brick Work leaves Toni's World and takes the App Design Standard layout; the screenshot gate compares the built app with approved captures | accepted | 2026-11-04 |
| [0023](0023-schema-4.2.md) | Schema 4.2: a job owner is a pid on one boot with one start time; an order line keeps why it is unplaced | accepted | 2026-11-04 |
| [0024](0024-parallel-check.md) | The check runs its tests in parallel, its screen gate on several Chrome processes, and a docs-only change skips the app | accepted | 2026-11-09 |
| [0025](0025-first-start-setup.md) | Containers set up a missing collection before starting the server | accepted | 2026-11-10 |
| [0026](0026-set-scoring-weights.md) | Set scoring: inverse-frequency weight, swaps never in the score | accepted | 2026-11-11 |
| [0027](0027-build-scout-percent.md) | Build Scout: percent available counts a set's own parts, figures apart | accepted | 2026-11-12 |
| [0028](0028-sticker-evidence.md) | Stickers: a flag, a choice kept as an undoable event, and a documented evidence rule | accepted | 2026-11-12 |
| [0029](0029-pull-list-progress.md) | Pull list: found counts kept in a setting row, Make it a copy as the one event | accepted | 2026-11-12 |
| [0030](0030-docs-reference-pages.md) | Docs site: generated reference pages, and the hand-built /api/, /mcp/ and /design/ pages retired | accepted | 2026-11-13 |

| [0032](0032-instruction-downloads.md) | Confirmed instruction downloads use the existing job queue | accepted; backup proposal withdrawn by 0057 | 2026-11-16 |

| [0033](0033-instruction-thumbnails.md) | Instruction thumbnails use PDFium in bounded jobs | accepted; amended by 0061 | 2026-11-16 |
| [0034](0034-parts-and-minifigures-lists-show-loose-stock.md) | Parts and Minifigures list loose stock by default, with an In sets scope | accepted | 2026-11-17 |
| [0035](0035-instructions-link-out.md) | Find instructions links out instead of fetching | accepted | 2026-11-19 |
| [0036](0036-b-prime-tokens-and-type.md) | B′ tokens and type: the layer takes the frames' values, IBM Plex is served | accepted; amends 0022 | 2026-11-19 |
| [0037](0037-b-prime-shell-and-scoping.md) | The B′ shell: scoped component CSS, guarded legacy rules, four groups on top | accepted; builds on 0036 | 2026-11-20 |
| [0038](0038-checked-by.md) | A copy records who checked it: a nullable `copy.checked_by`, schema 4.7 | accepted | 2026-11-20 |
| [0039](0039-added-via-and-synced-from.md) | Where a row came from: `added_via` on copy, stock and wish, and `synced_from`, schema 4.8 | accepted | 2026-11-22 |
| [0041](0041-rating-and-priority.md) | Your rating and priority: `copy.rating` and `wish.priority`, schema 4.9 | accepted | 2026-11-24 |
| [0042](0042-sync-run-as-a-job.md) | A sync run is a durable job in the shared job table, no schema change | accepted | 2026-11-24 |
| [0043](0043-tests-on-github-land-tier-on-the-mac.md) | Tests run on GitHub; the Mac runs the land tier and the private patterns check | accepted; replaces the 2026-11-13 no-Chrome-on-PRs rule | 2026-11-26 |
| [0044](0044-sync-run-undo-frozen.md) | Sync-run Undo is kept but frozen: no new Undo scope after v1.2.1 | accepted | 2026-12-02 |
| [0045](0045-bricklink-inventory-wanted-list-or-items.md) | A BrickLink `<INVENTORY>` file is read as a wanted list or as items, no question on the page | accepted | 2026-12-02 |
| [0046](0046-no-rc2-v1-2-1-after-gate.md) | No rc.2: v1.2.1 is tagged on main after gate #525 | accepted | 2026-12-02 |
| [0047](0047-3d-set-models-omr-python-glb.md) | 3D set models: LDraw OMR by set number, converted in Python to an instanced GLB | accepted | 2026-12-03 |
| [0048](0048-ldraw-mapping-own-tables.md) | LDraw ids live in their own catalogue tables, resolved by one module | accepted | 2026-12-03 |
| [0049](0049-set-model-table-and-files.md) | Set 3D models: `set_model` table, files under `data/models/`, five states, one module `models3d.py` | accepted | 2026-12-06 |
| [0050](0050-three-js-importmap.md) | Three.js for the 3D viewer, loaded through an importmap | accepted | 2026-12-07 |
| [0051](0051-stand-ins-on-a-copys-line.md) | Stand-ins on a copy's line: `copy_part_substitute` table, coverage, Take/give-back, export/import | accepted | 2026-12-14 |
| [0052](0052-price-replies-are-trimmed.md) | BrickLink price replies are stored without the single sales, only the newest successful one per price query | accepted | 2026-12-22 |
| [0053](0053-build-state-and-lending.md) | Build state and lending: `copy.build_state`, sealed derived from completeness, one `copy_lending` row per take, guarded by triggers | accepted | 2026-12-24 |
| [0054](0054-own-models-in-the-set-model-table.md) | Own models are rows of `set_model`: an `origin` column, keyed by the file's sha256 | accepted; amends 0049 | 2026-12-25 |
| [0055](0055-model-files-stay-in-the-backup.md) | The model folder stays in the backup, because it holds the user's own model files | accepted; amends 0032 | 2026-12-25 |
| [0056](0056-custom-sets-are-local-items-with-versions.md) | Custom sets are local items with their own number; their parts list lives in versions | accepted | 2026-12-26 |
| [0057](0057-uploaded-files-stay-in-the-backup.md) | Uploaded PDFs and photos stay in the backup | accepted; amends 0032; amended by 0061 | 2026-12-26 |
| [0058](0058-builds-from-one-published-list.md) | Site builds come from one published list, fetched only on request; a loaded build is an own model with a fixed credit | accepted; amends 0054 | 2026-12-28 |
| [0059](0059-look-for-a-model-of-a-set-nobody-owns-on-a-tap.md) | The 3D model of a set nobody owns is looked for only on a tap | accepted | 2026-12-28 |
| [0060](0060-the-part-search-index-is-a-derived-file.md) | The part search index is a derived file beside `brickwork.db`, built in the background with bitmaps in order of popularity | accepted | 2026-12-28 |
| [0061](0061-instruction-pdfs-read-from-a-mounted-folder.md) | Instruction PDFs read from a mounted folder | accepted; amends 0033 and 0057 | 2026-12-28 |
| [0062](0062-read-codes-with-zxing-wasm.md) | Barcodes and Data Matrix codes are read with a vendored zxing-wasm, the same in every browser | accepted | 2026-12-28 |
| [0063](0063-saved-views-keep-filters-by-id.md) | Saved views keep filters by id | accepted | 2026-12-29 |
| [0064](0064-browser-sessions-end-after-30-days.md) | Browser sessions end after 30 days | accepted | 2027-01-01 |
| [0065](0065-a-copy-before-every-upgrade.md) | A copy before every upgrade | accepted | 2027-01-01 |
| [0067](0067-second-factor-in-the-sign-in-file.md) | A second factor in the sign-in file | accepted; amends 0064 | 2027-01-01 |
| [0068](0068-move-files-are-taken-in-at-the-start.md) | Move files are taken in at the start | accepted | 2027-01-01 |
| [0069](0069-translations-with-gettext.md) | Translations use gettext with the English sentence as the key; English reads no catalogue | accepted | 2027-01-01 |
| [0070](0070-set-facts-at-the-build.md) | Facts about sets are worked out when the catalogue is built | accepted | 2027-01-01 |
