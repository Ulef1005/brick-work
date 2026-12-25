# 0049. Set 3D models: `set_model` table, files under `data/models/`, five states, one module

Amended by [ADR 0054](0054-own-models-in-the-set-model-table.md) (own models, #1554): set_model gets origin, link, file_name and removed_at.

- **Status:** accepted
- **Date:** 2026-12-06
- **Decided by:** brick-work session, #1099

## Context

Brick Work converts LDraw OMR models for a set into an instanced GLB (ADR 0047). Each set may have zero, one, or multiple OMR models, downloaded on demand and converted asynchronously to GLB alongside metadata. These records are fetched reference data per item that must survive catalogue rebuilds, while the downloaded `.mpd` sources and converted `.glb` / `.glb.gz` / `.bw.json` files must live in the media folder alongside pictures and instructions.

## Decision

- **One collection-store table, `set_model`.** Kept in `brickwork.db` beside `fetched_inventory` (schema 4.10), with `item_id REFERENCES item(id)`. Partial unique indexes enforce one row per `(item_id, omr_file)` when `omr_file IS NOT NULL` and at most one `none` row per `item_id` (`WHERE state='none'`), together with `CHECK((state='none') = (omr_file IS NULL))`.
- **Five explicit states.** `state` is constrained to `none` (no OMR model found), `found` (listed at OMR, file not downloaded), `pending` (source `.mpd` downloaded, awaiting conversion), `ready` (converted `.glb` ready), and `failed` (conversion failed; the table keeps both the `converter_version` and the `library_version` of the attempt). The rule that a failed model is retried only after one of those versions changes is applied by the conversion job (#1168 slice 6), not by `set_pending`, which accepts `failed` to `pending` as is. Sets never looked up have no row.
- **Files under `data/models/`.** Downloaded sources (`data/models/<id>.mpd`) and converted outputs (`data/models/<id>.glb`, plus sidecars `<id>.glb.gz` and `<id>.bw.json`) are stored relative to `media_root(db)`. Both `source_path` and `glb_path` are checked to be `NULL` or under `data/models/` without `..` and with a non-blank file name (`pending` requires `source_path`; `ready` requires both `source_path` and `glb_path`).
- **Single writer and reader module.** `brickwork/core/models3d.py` is the only application code that reads or writes `set_model` (`for_item`, `get`, `main`, `put_lookup`, `set_pending`, `set_ready`, `set_failed`); tests and their helper (`tests/model3d_helpers.py`) may write rows directly. All writers execute inside the caller's transaction and reject invalid state transitions with `ValueError`.

## Alternatives

- **Store model rows in `catalogue.db`.** Rejected because `catalogue.db` is rebuilt from scratch on catalogue updates, whereas downloaded OMR files, conversion states, and per-item lookup history belong to the collection.
- **Separate table for lookup/conversion runs.** Rejected because the shared `job` table and pipeline steps already track runs, retries, and failure reasons.
- **Separate `none` sentinel table.** Rejected in favour of keeping the `none` outcome in `set_model` via partial unique indexes so `for_item` returns a single ordered view of what is known for a set.

## Consequences

- Moving media means moving `data/models/` inside `media_root` without updating database rows.
- Later slices (OMR lookup/download, conversion jobs, API endpoints, and UI) call `brickwork/core/models3d.py` and never query or write `set_model` directly.
- Tests: `tests/test_models3d.py`, `tests/test_store4_upgrade.py`.

## Amendment of 2026-12-07

A model is an alternate build by its `alternate` flag, not by its position.

## Amendment of 2026-12-15

`failed` now also means a model file that answered 404 on download: no `source_path`, a `converter_version`, and no `library_version`. `queue_stale` does not queue such rows, and no step looks at them again: a later lookup does not restore them (#1099 slice R1, reversible).
